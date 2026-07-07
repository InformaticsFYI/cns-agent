"""CNS context engine (CNS issue #62).

Wraps the builtin ContextCompressor — compression behavior is unchanged — and
adds the CNS lifecycle around it:

- **Before compression**, the working state is banked into the active CNS
  thread (``thread_state_update``) so compaction stops being lossy: the
  encounter note survives in CNS even after Hermes truncates the transcript.
- **On session end**, a final state note lands in CNS.
- Per-turn notice deltas are NOT handled here — they ride the CNS memory
  provider's ``prefetch`` channel (``plugins/memory/cns``), the supported
  cache-safe injection point. The system prompt is never rebuilt mid-session.

The inner compressor is constructed lazily on the host's ``update_model``
call (which supplies model/credentials); until then every hook no-ops safely.
Degradation: CNS being unreachable turns every side-effect into a logged
no-op; compression itself always proceeds.

Enable with ``context.engine: cns`` in ~/.hermes/config.yaml; endpoint/token
settings are shared with the memory provider under ``memory.cns``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from agent.context_engine import ContextEngine

logger = logging.getLogger(__name__)

_STATE_EXCERPT_CHARS = 400
_SYNCED_ATTRS = (
    "last_prompt_tokens",
    "last_completion_tokens",
    "last_total_tokens",
    "threshold_tokens",
    "context_length",
    "compression_count",
)


def _cns_transport():
    """Share transport + config with the CNS memory provider plugin."""
    from plugins.memory.cns import CNSMemoryProvider

    return CNSMemoryProvider()


class CNSContextEngine(ContextEngine):
    """Builtin compression + CNS thread-state banking."""

    def __init__(self, transport: Optional[Any] = None) -> None:
        self._inner: Any = None
        self._cns = transport if transport is not None else _cns_transport()
        self._session_id = ""

    def __deepcopy__(self, memo: Dict[int, Any]) -> "CNSContextEngine":
        # agent_init deep-copies plugin engines per agent; a fresh instance is
        # safer than copying an inner compressor holding client handles.
        return CNSContextEngine()

    def _sync_state(self) -> None:
        if self._inner is None:
            return
        for attr in _SYNCED_ATTRS:
            setattr(self, attr, getattr(self._inner, attr, 0))

    # -- identity ---------------------------------------------------------------

    @property
    def name(self) -> str:
        return "cns"

    # -- delegated compression lifecycle ---------------------------------------

    def update_model(
        self,
        model: str,
        context_length: int,
        base_url: str = "",
        api_key: str = "",
        provider: str = "",
        api_mode: str = "",
    ) -> None:
        if self._inner is None:
            from agent.context_compressor import ContextCompressor

            self._inner = ContextCompressor(
                model=model,
                quiet_mode=True,
                base_url=base_url,
                api_key=api_key,
                config_context_length=context_length or None,
                provider=provider,
                api_mode=api_mode,
            )
        else:
            self._inner.update_model(
                model,
                context_length,
                base_url=base_url,
                api_key=api_key,
                provider=provider,
                api_mode=api_mode,
            )
        self._sync_state()

    def update_from_response(self, usage: Dict[str, Any]) -> None:
        if self._inner is not None:
            self._inner.update_from_response(usage)
            self._sync_state()

    def should_compress(self, prompt_tokens: int = None) -> bool:  # noqa: RUF013 - ABC signature
        return self._inner.should_compress(prompt_tokens) if self._inner is not None else False

    def should_compress_preflight(self, messages: List[Dict[str, Any]]) -> bool:
        if self._inner is None:
            return False
        return self._inner.should_compress_preflight(messages)

    def has_content_to_compress(self, messages: List[Dict[str, Any]]) -> bool:
        if self._inner is None:
            return False
        return self._inner.has_content_to_compress(messages)

    def compress(
        self,
        messages: List[Dict[str, Any]],
        current_tokens: int = None,  # noqa: RUF013 - ABC signature
        focus_topic: str = None,  # noqa: RUF013 - ABC signature
    ) -> List[Dict[str, Any]]:
        self._bank_thread_state(messages, reason="pre-compression")
        if self._inner is None:
            return messages
        compressed = self._inner.compress(
            messages, current_tokens=current_tokens, focus_topic=focus_topic
        )
        self._sync_state()
        return compressed

    def bind_session_state(self, **kwargs: Any) -> None:
        binder = getattr(self._inner, "bind_session_state", None)
        if callable(binder):
            binder(**kwargs)

    def get_status(self) -> Dict[str, Any]:
        status = self._inner.get_status() if self._inner is not None else super().get_status()
        status["cns"] = "degraded" if getattr(self._cns, "_degraded", None) else "connected"
        return status

    # -- CNS lifecycle -----------------------------------------------------------

    def on_session_start(self, session_id: str, **kwargs: Any) -> None:
        self._session_id = session_id
        if self._inner is not None:
            self._inner.on_session_start(session_id, **kwargs)

    def on_session_end(self, session_id: str, messages: List[Dict[str, Any]]) -> None:
        self._bank_thread_state(messages, reason="session-end")
        if self._inner is not None:
            self._inner.on_session_end(session_id, messages)

    def on_session_reset(self) -> None:
        if self._inner is not None:
            self._inner.on_session_reset()
            self._sync_state()

    def _bank_thread_state(self, messages: List[Dict[str, Any]], *, reason: str) -> None:
        """Write the encounter note to the active CNS thread; never raise."""
        try:
            excerpts = _recent_user_lines(messages)
            self._cns._call_tool(
                "thread_state_update",
                {
                    "state_packet": {
                        "summary": (
                            f"Hermes session {self._session_id or 'unknown'}: {reason} "
                            f"({len(messages)} messages in context)"
                        ),
                        "now": excerpts[-1] if excerpts else "",
                        "recent_user_messages": excerpts,
                        "source": "hermes.cns-context-engine",
                    },
                    "merge": True,
                },
            )
        except Exception as exc:  # noqa: BLE001 - side-effect only, compression must proceed
            logger.debug("CNS thread-state banking skipped (%s): %s", reason, exc)


def _recent_user_lines(messages: List[Dict[str, Any]], count: int = 3) -> List[str]:
    lines: List[str] = []
    for message in reversed(messages):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            text = " ".join(message["content"].split())[:_STATE_EXCERPT_CHARS]
            if text:
                lines.append(text)
        if len(lines) >= count:
            break
    return list(reversed(lines))


def register(ctx: Any) -> None:
    ctx.register_context_engine(CNSContextEngine())
