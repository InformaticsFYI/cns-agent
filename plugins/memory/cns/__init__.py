"""CNS memory provider — CNS is the durable memory substrate (CNS issue #59).

Backs Hermes memory with CNS: the system prompt block is a compact CNS
orientation/context rollup (replacing MEMORY.md/USER.md injection), recall is
on-demand against CNS memory, and completed turns sync into the CNS transcript
store. All CNS access goes through the curated *companion* MCP surface
(default port 8012) — never the ~90-tool internal control plane.

Degradation contract: if CNS is unreachable the provider reports a one-line
degraded status in its prompt block and every operation becomes a logged
no-op. The agent gets dumber, never broken.

Config (in ~/.hermes/config.yaml):

    memory:
      provider: cns
      cns:
        url: "http://127.0.0.1:8012/mcp"
        token_env: CNS_COMPANION_MCP_TOKEN
        rollup_profile: normal
        rollup_max_chars: 3200
        sync_transcripts: true
        expose_memory_tools: true   # set false when mcp_servers.cns is also
                                    # configured, to avoid duplicate schemas

Pair with an ``mcp_servers.cns`` entry pointing at the same companion surface
for the full CNS toolset (work submission, canvas, agenda); this provider only
owns memory/orientation/transcripts.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, List, Optional

from agent.memory_provider import MemoryProvider

logger = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:8012/mcp"
DEFAULT_TOKEN_ENV = "CNS_COMPANION_MCP_TOKEN"
DEFAULT_ROLLUP_MAX_CHARS = 3200  # ~800 tokens, per the CNS-first guardrails
CALL_TIMEOUT_SECONDS = 8.0
PREFETCH_TIMEOUT_SECONDS = 2.0


def _load_plugin_config() -> Dict[str, Any]:
    try:
        from hermes_cli.config import load_config

        memory_config = load_config().get("memory", {}) or {}
        return dict(memory_config.get("cns", {}) or {})
    except Exception:  # pragma: no cover - config loading is best-effort
        return {}


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off")
    return default


class CNSMemoryProvider(MemoryProvider):
    """Durable memory, orientation, and transcripts backed by CNS."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self._config = dict(config) if config is not None else _load_plugin_config()
        self._url = str(self._config.get("url") or DEFAULT_URL)
        self._token_env = str(self._config.get("token_env") or DEFAULT_TOKEN_ENV)
        self._rollup_profile = str(self._config.get("rollup_profile") or "normal")
        self._rollup_max_chars = int(
            self._config.get("rollup_max_chars") or DEFAULT_ROLLUP_MAX_CHARS
        )
        self._sync_transcripts = _coerce_bool(self._config.get("sync_transcripts"), True)
        self._expose_memory_tools = _coerce_bool(
            self._config.get("expose_memory_tools"), True
        )
        self._session_id = ""
        self._degraded: Optional[str] = None
        self._rollup_cache: Optional[str] = None
        self._prefetch_lock = threading.Lock()
        self._prefetch_result = ""

    # -- identity / availability -------------------------------------------

    @property
    def name(self) -> str:
        return "cns"

    def is_available(self) -> bool:
        # Config/dependency check only — no network (per the ABC contract).
        try:
            import mcp  # noqa: F401
        except ImportError:
            return False
        return bool(self._url)

    # -- transport -----------------------------------------------------------

    def _token(self) -> Optional[str]:
        return os.environ.get(self._token_env) or None

    def _call_tool(
        self, tool: str, args: Dict[str, Any], *, timeout: float = CALL_TIMEOUT_SECONDS
    ) -> Any:
        """One companion-MCP tool call over StreamableHTTP.

        Opens a short-lived session per call: provider methods are sync and
        may run on manager worker threads, so no loop or connection is shared.
        Raises on failure; callers decide whether to degrade or swallow.
        """
        import asyncio

        return asyncio.run(self._call_tool_async(tool, args, timeout))

    async def _call_tool_async(self, tool: str, args: Dict[str, Any], timeout: float) -> Any:
        import asyncio

        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        headers = {}
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        async def _invoke() -> Any:
            async with streamablehttp_client(self._url, headers=headers or None) as (
                read_stream,
                write_stream,
                _get_session_id,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, arguments=args)
                    if getattr(result, "isError", False):
                        raise RuntimeError(_result_text(result) or f"{tool} failed")
                    structured = getattr(result, "structuredContent", None)
                    if structured is not None:
                        return structured
                    return _result_text(result)

        return await asyncio.wait_for(_invoke(), timeout=timeout)

    # -- lifecycle -----------------------------------------------------------

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        self._session_id = session_id
        try:
            self._call_tool("ping", {}, timeout=PREFETCH_TIMEOUT_SECONDS)
            self._degraded = None
        except Exception as exc:  # noqa: BLE001 - degrade, never break the agent
            self._degraded = str(exc)
            logger.warning("CNS unreachable at %s: %s", self._url, exc)
            warn = kwargs.get("warning_callback")
            if callable(warn):
                warn(f"CNS memory degraded: {self._url} unreachable")

    def system_prompt_block(self) -> str:
        if self._degraded is not None:
            return (
                "## CNS orientation\n"
                f"- CNS unreachable ({self._url}) — operating without durable context. "
                "Memory writes and recall are unavailable this session."
            )
        if self._rollup_cache is None:
            self._rollup_cache = self._fetch_rollup()
        return self._rollup_cache

    def _fetch_rollup(self) -> str:
        try:
            payload = self._call_tool("context_packet", {"profile": self._rollup_profile})
        except Exception as exc:  # noqa: BLE001
            logger.warning("CNS rollup fetch failed: %s", exc)
            self._degraded = str(exc)
            return self.system_prompt_block()
        content = payload.get("content") if isinstance(payload, dict) else None
        if not isinstance(content, str) or not content.strip():
            content = json.dumps(payload)[: self._rollup_max_chars]
        if len(content) > self._rollup_max_chars:
            content = content[: self._rollup_max_chars - 1] + "…"
        return f"## CNS orientation\n{content}"

    # -- recall --------------------------------------------------------------

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        if self._degraded is not None or not query.strip():
            return

        def _worker() -> None:
            try:
                result = self._call_tool(
                    "memory_query", {"keyword": query, "limit": 5}, timeout=CALL_TIMEOUT_SECONDS
                )
                with self._prefetch_lock:
                    self._prefetch_result = _compact_memory_lines(result)
            except Exception as exc:  # noqa: BLE001
                logger.debug("CNS prefetch failed: %s", exc)

        threading.Thread(target=_worker, name="cns-prefetch", daemon=True).start()

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Per-turn injection: cached recall plus fresh CNS notice deltas.

        This is the cache-safe channel for CNS "fast context" (issue #62):
        completed/failed background work surfaces here as compact lines the
        moment the notice exists — the system prompt is never rebuilt.
        """
        with self._prefetch_lock:
            recall, self._prefetch_result = self._prefetch_result, ""
        notices = self._fetch_notice_deltas()
        parts = [part for part in (notices, recall) if part]
        return "\n\n".join(parts)

    def _fetch_notice_deltas(self) -> str:
        if self._degraded is not None:
            return ""
        try:
            payload = self._call_tool(
                "notices_pending", {"limit": 8}, timeout=PREFETCH_TIMEOUT_SECONDS
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("CNS notice fetch failed: %s", exc)
            return ""
        notices = payload.get("notices") if isinstance(payload, dict) else None
        if not notices:
            return ""
        lines = ["CNS notices (deliver/act, then clear with notice_ack or action_acknowledge):"]
        for notice in notices:
            marker = "FAILED" if notice.get("kind") == "failure" else notice.get("kind", "notice")
            summary = " ".join(str(notice.get("summary") or "").split())[:200]
            action = (
                f" action:{notice.get('action_id')}" if notice.get("action_id") is not None else ""
            )
            lines.append(
                f"- [{marker}] #{notice.get('id')}{action} {notice.get('title')}"
                + (f" — {summary}" if summary else "")
            )
        return "\n".join(lines)

    # -- writes ----------------------------------------------------------------

    def sync_turn(
        self,
        user_content: str,
        assistant_content: str,
        *,
        session_id: str = "",
    ) -> None:
        if self._degraded is not None or not self._sync_transcripts:
            return
        content = f"user: {user_content}\nassistant: {assistant_content}"
        try:
            self._call_tool(
                "transcript_add",
                {
                    "content": content,
                    "tags": ["hermes", session_id or self._session_id],
                    "context": "hermes turn sync",
                },
            )
        except Exception as exc:  # noqa: BLE001 - manager backgrounds this; stay quiet
            logger.debug("CNS transcript sync failed: %s", exc)

    def on_memory_write(self, action: str, target: str, content: str) -> None:
        # Mirror builtin MEMORY.md/USER.md writes during the migration window
        # so nothing recorded there is lost once the files stop being read.
        if self._degraded is not None or action == "remove":
            return
        try:
            self._call_tool(
                "memory_add",
                {"content": content, "tags": ["hermes-mirror", target]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("CNS memory mirror failed: %s", exc)

    def on_session_switch(
        self, new_session_id: str, *, parent_session_id: str = "", reset: bool = False, **kwargs
    ) -> None:
        self._session_id = new_session_id
        self._rollup_cache = None  # re-orient at the next prompt build
        with self._prefetch_lock:
            self._prefetch_result = ""

    # -- tools -----------------------------------------------------------------

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        if not self._expose_memory_tools:
            return []
        return [
            {
                "name": "cns_memory_add",
                "description": (
                    "Save a durable structured memory to CNS (facts, preferences, "
                    "project state). Use instead of file-based memory."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "The fact to remember."},
                        "tags": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional topic tags.",
                        },
                    },
                    "required": ["content"],
                },
            },
            {
                "name": "cns_memory_query",
                "description": "Recall durable CNS memories relevant to a query.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "default": 5},
                    },
                    "required": ["query"],
                },
            },
        ]

    def handle_tool_call(self, tool_name: str, args: Dict[str, Any], **kwargs: Any) -> str:
        if self._degraded is not None:
            return json.dumps({"error": f"CNS unreachable ({self._url}); try again later."})
        try:
            if tool_name == "cns_memory_add":
                payload = self._call_tool(
                    "memory_add",
                    {"content": args.get("content", ""), "tags": args.get("tags") or []},
                )
                return json.dumps({"status": "saved", "memory": payload})
            if tool_name == "cns_memory_query":
                payload = self._call_tool(
                    "memory_query",
                    {"keyword": args.get("query", ""), "limit": int(args.get("limit") or 5)},
                )
                return json.dumps({"results": payload})
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)})
        return json.dumps({"error": f"unknown tool {tool_name}"})

    # -- setup / misc -----------------------------------------------------------

    def get_config_schema(self) -> List[Dict[str, Any]]:
        return [
            {
                "key": "url",
                "description": "CNS companion MCP endpoint",
                "default": DEFAULT_URL,
            },
            {
                "key": "token",
                "description": "Bearer token for the companion MCP",
                "secret": True,
                "env_var": DEFAULT_TOKEN_ENV,
            },
            {
                "key": "rollup_profile",
                "description": "CNS orientation profile for the prompt block",
                "default": "normal",
            },
            {
                "key": "sync_transcripts",
                "description": "Record each turn into CNS transcripts",
                "default": "true",
                "choices": ["true", "false"],
            },
        ]

    def backup_paths(self) -> List[str]:
        return []  # CNS owns durability.

    def shutdown(self) -> None:
        return None


def _result_text(result: Any) -> str:
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return text
    return ""


def _compact_memory_lines(payload: Any) -> str:
    """Render a memory_query payload as short recall lines for the turn."""
    items: Any = payload
    if isinstance(payload, dict):
        items = payload.get("memories") or payload.get("items") or payload.get("results") or []
    if not isinstance(items, list) or not items:
        return ""
    lines = []
    for item in items[:5]:
        if isinstance(item, dict):
            content = item.get("content") or item.get("text") or ""
        else:
            content = str(item)
        content = " ".join(str(content).split())
        if content:
            lines.append(f"- {content[:240]}")
    if not lines:
        return ""
    return "Relevant CNS memories:\n" + "\n".join(lines)


def register(ctx: Any) -> None:
    ctx.register_memory_provider(CNSMemoryProvider())
