#!/usr/bin/env python3
"""CNS notice pump (CNS issue #63): deliver background results into chat.

Designed to run as a Hermes cron job with ``no_agent: true`` and
``deliver: origin`` — stdout is delivered verbatim to the originating room,
with zero LLM tokens spent on polling:

    hermes cron add --name cns-notices --schedule "every 2m" \
        --script "python3 plugins/memory/cns/notice_pump.py" \
        --no-agent --deliver origin

Behavior: fetches pending CNS notices from the companion MCP, prints them
formatted (failures marked clearly — issue #56 semantics), and acknowledges
exactly what it printed so nothing is delivered twice. Prints nothing when
there is nothing to say, which suppresses delivery entirely.

Env: CNS_COMPANION_MCP_URL (default http://127.0.0.1:8012/mcp),
CNS_COMPANION_MCP_TOKEN.
"""

from __future__ import annotations

import asyncio
import os
import sys

URL = os.environ.get("CNS_COMPANION_MCP_URL", "http://127.0.0.1:8012/mcp")
TOKEN = os.environ.get("CNS_COMPANION_MCP_TOKEN")


async def pump() -> int:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else None
    async with streamablehttp_client(URL, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("notices_pending", {"limit": 10})
            payload = result.structuredContent or {}
            notices = payload.get("notices") or []
            if not notices:
                return 0
            lines = []
            for notice in notices:
                failed = notice.get("kind") == "failure"
                icon = "❌" if failed else "📬"
                summary = " ".join(str(notice.get("summary") or "").split())
                action = notice.get("action_id")
                suffix = f" (action #{action} — fetch with get_result)" if action else ""
                lines.append(f"{icon} {notice.get('title')}{suffix}")
                if summary:
                    lines.append(f"   {summary}")
            print("CNS update:")
            print("\n".join(lines))
            await session.call_tool(
                "notice_ack", {"notice_ids": [n["id"] for n in notices if n.get("id")]}
            )
            return 0


def main() -> int:
    try:
        return asyncio.run(pump())
    except Exception as exc:  # noqa: BLE001 - cron script: fail quiet, log to stderr
        print(f"cns notice pump: CNS unreachable ({exc})", file=sys.stderr)
        return 0  # empty stdout -> no delivery; never spam rooms with errors


if __name__ == "__main__":
    raise SystemExit(main())
