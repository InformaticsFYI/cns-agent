# Phase 5: durable async work through the CNS action spine

*CNS issue #63. Requires the companion MCP (Phase 1) and the CNS-first
profile (Phase 3).*

## The model

Long-running or background work routes through **CNS actions**, not local
background tools: the conversation stays alive, CNS carries the action, and
notices bring results — *and failures* (issue #56 cascade) — back.

```
user asks → agent: submit_work (cns MCP) → keep chatting
CNS continuity loop: wake → operations → consult → notice
delivery: notice pump (cron, deliver: origin) → originating room
agent/user: get_result → action_acknowledge (clears the notice trail)
```

## Agent guidance (add to SOUL.md or the platform guidance block)

> For work that outlasts the current exchange — image/media generation,
> research packets, scheduled follow-ups, anything the user should not wait
> on — call `submit_work` on the `cns` MCP server and tell the user it's
> underway. Never busy-wait. New results and failures arrive as CNS notices;
> when one arrives, deliver it, fetch details with `get_result(action_id)`
> if needed, then clear it with `action_acknowledge` (or `notice_ack`).
> A failure notice is an answer, not an embarrassment — deliver it plainly.

## Delivery: two complementary paths

1. **Per-turn (already live, Phase 4):** the CNS memory provider's
   `prefetch` injects pending notices into the next turn — so if the user is
   actively chatting, results surface immediately with no polling.
2. **Idle rooms (this phase):** the **notice pump** cron job pushes updates
   when nobody is talking. Zero LLM tokens — `no_agent` script, stdout
   delivered verbatim, empty stdout suppresses delivery:

   ```bash
   hermes cron add --name cns-notices --schedule "every 2m" \
       --script "python3 plugins/memory/cns/notice_pump.py" \
       --no-agent --deliver origin
   ```

   The pump acknowledges exactly what it prints (nothing delivers twice) and
   marks failures with ❌ so they read as clearly as successes. It stays
   silent (stderr only) when CNS is unreachable.

   Note the pump and the prefetch channel share the ack contract, so
   whichever surfaces a notice first clears it for both.

## Media results

Media never travels through notices. The notice carries the action handle;
`get_result(action_id)` on the companion surface returns pointer-only
`media_refs`, and the full `action_result` contract (internal MCP / CNS side)
exports files when `CNS_MEDIA_EXPORT_DIR` is set, returning
`local_path`/`delivery_ref` for gateway delivery — the existing
"Hermes MEDIA delivery" contract on the CNS side. The persona-image flow is
the reference scenario: submit → notice (ready or failed) → get_result →
send image file to the room.

## How this differs from Hermes cron

| | Hermes cron | CNS action spine |
| --- | --- | --- |
| What it is | schedule for *prompts/scripts* | durable commitment with lifecycle |
| State | job JSON + output files | action → operation → consultation rows, auditable |
| Failure | `last_delivery_error` on the job | failure cascade: terminal states, blockers, acknowledgeable failure notices |
| Results | delivered text | result contract + media refs + provenance, queryable forever |

Hermes cron remains the right tool for *schedules* (including running the
notice pump itself); CNS actions are the right tool for *work*.

## Verification checklist (live runtime required)

- [ ] `submit_work` from chat; conversation continues immediately.
- [ ] Result notice arrives in the originating room via the pump (idle) or
      prefetch (active).
- [ ] Persona-image request delivers an image file end-to-end.
- [ ] A provider-rejected request (issue-#56 scenario) delivers an ❌ failure
      notice — no silent `waiting`.
- [ ] `action_acknowledge` clears the notice; the pump stays silent after.
