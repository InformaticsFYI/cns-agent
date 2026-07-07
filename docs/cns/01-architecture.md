# CNS-first Hermes: integration architecture

*Companion to `00-assessment.md`. File/line references are to this repo at
upstream commit `7426c09b` and to CNS at `/Users/chris/Code/cns`.*

## Principle

CNS is the **mind** (identity, memory, policy, commitments, background work);
Hermes is the **body** (transports, chat platforms, streaming, sessions, local
tools). Every integration below moves state *out of the Hermes prompt/files
and into CNS*, and pulls it back in the cheapest cache-respecting channel.

```
chat platform ──▶ Hermes gateway ──▶ conversation loop
                                        │
                     session start ─────┼── CNSMemoryProvider.system_prompt_block()
                                        │     └─ CNS orientation rollup (compact)
                     each turn ─────────┼── on_turn_start: pending CNS notices → steer delta
                                        │
                     model tools ───────┼── cns companion MCP (curated ~12 tools)
                                        │     memory · recall · submit/check/get work
                                        │     canvas · agenda peek · context_packet
                                        │
                     session end ───────┴── transcript promotion + thread freeze
```

## Seam 1 — Memory: `CNSMemoryProvider`

**Socket:** `agent/memory_provider.py::MemoryProvider` (ABC), orchestrated by
`agent/memory_manager.py::MemoryManager`. Register via
`ctx.register_memory_provider(...)` from `plugins/memory/cns/`. Nine reference
implementations exist in `plugins/memory/`.

**Mapping (Hermes lifecycle → CNS surface):**

| MemoryProvider hook | CNS call | Notes |
| --- | --- | --- |
| `initialize` | `ping` / `memory_storage_upgrade` | verify reachability; degrade gracefully |
| `system_prompt_block` | orientation memory rollup (`get_oriented` profile or `memory_query` pinned/salient) | compact, capped (~500–800 tokens); replaces MEMORY.md+USER.md injection |
| `prefetch(query)` / `queue_prefetch` | `memory_query` / `recall_records` | on-demand recall — this is where CNS's diligence beats always-on markdown |
| `get_tool_schemas` / `handle_tool_call` | `memory_add`, `memory_update`, `memory_query`, `memory_pin_recall` | native tools so the model writes *structured* memory items (role, tags, protection) instead of appending markdown |
| `sync_turn` / `on_memory_write` | `transcript_add` | durable transcript trail in wagl |
| `on_session_end` / `on_session_switch` | `memory_promote_transcript` + `thread_freeze` | promote what mattered; freeze the active-context thread with a state packet |
| `on_pre_compress` | `thread_state_update` | before Hermes compresses history, bank the encounter note in CNS — compression stops being lossy |
| `backup_paths` | none (CNS owns durability) | return `[]` |

**Decommission at cutover:** builtin `memory` toolset (MEMORY.md/USER.md,
`tools/memory_tool.py`) and optionally `session_search` (CNS transcripts +
recall subsume it). One-time migration: chunk existing MEMORY.md/USER.md into
`memory_add` items with sensible `memory_access_role`s.

## Seam 2 — Context: `CNSContextEngine` + delta channel

**Socket:** `agent/context_engine.py::ContextEngine` (ABC; empty
`plugins/context_engine/` scaffold exists).

**Session start (slow context, cache-friendly):** the provider prompt block
(Seam 1) carries orientation: identity line, active thread summary, top
pending notices, today's agenda peek, boundary/policy note. Source: CNS
`get_oriented`/`orientation_markdown` with a purpose-built compact profile.

**Per turn (fast context, cache-preserving):** an `on_turn_start` hook queries
CNS for *deltas only* — pending notices (`ContextNotice` status=pending),
newly completed/failed actions — and injects them as a steer/tool-result
message, never by rebuilding the system prompt. Failure notices from CNS's
failure cascade surface here, so background failures interrupt politely
instead of vanishing.

**On demand:** the model can pull a full fresh `context_packet` (signed,
compact) via the companion MCP when it judges the moment warrants
re-orientation — the CNS "wake" gesture, model-initiated.

**Compression handoff:** `ContextEngine.should_compress`/`compress` delegates
the *meaning* to CNS: write `thread_state_update` (summary, decisions,
next_steps) before truncating; on resume, the thread state packet — not the
lost transcript — is the recovery surface. This converts Hermes compression
from information loss into a CNS thread lifecycle event.

## Seam 3 — Tools: the curated companion MCP

**Socket:** `mcp_servers.cns` entry in `~/.hermes/config.yaml`
(StreamableHTTP → CNS host). **Do not** point this at CNS's internal MCP
(~90 tools ≈ the bloat being removed) or the intake MCP (7 tools, no
memory/canvas).

**CNS-side work item — `companion_mcp_server.py`:** a third FastMCP profile
(clone of the `intake_mcp_server.py` pattern) exposing roughly:

```
ping · get_oriented · context_packet
memory_add · memory_query · memory_promote_transcript
submit_work · check_work · get_result · action_acknowledge
canvas_create · canvas_update_html · canvas_events_query
agenda_add (or agenda peek)
```

~12–15 tools, token-lean schemas, `MemoryAccessRole` scoped to the companion
trust level, own port + token. Everything reuses existing CNS service
functions — this is assembly, not construction.

**Hermes toolset diet:** define the default toolset as web + file + terminal +
skills + delegation + the CNS MCP entry. Everything else (browser 14 tools,
kanban 9, spotify 7, homeassistant, …) stays uninstalled/inactive. Measure
before/after with
`agent/context_breakdown.py::compute_session_context_breakdown` — it is the
authoritative per-category token ledger (`tool_definitions`, `mcp`, `memory`,
`skills`, …).

## Seam 4 — Skills: CNS-governed content, Hermes rendering (for now)

**Now (config-only):** point `skills.external_dirs` at
`$CNS_SUPPORT_PATH/skills/` — already the CNS support-repo convention — and
disable bundled skill categories you don't use. Hermes's index is already
lazy (names + one-liners in prompt; bodies via `skill_view` on request), so
the win here is *governance and provenance*, not tokens. Skills that need UI
artifacts should reference CNS canvas templates by handle
(`cns://canvas-template/…`) per the issue-#54 skill/memory boundary, instead
of embedding HTML.

**Later (CNS-side greenfield):** a real CNS skill registry. Be aware:
`cns/src/agent/core/skills.py` is a stub today. The natural design mirrors the
capability registry — DB-backed skill rows (name, description, body,
`CapabilityContext`/visibility, version, tags), MCP tools
(`skill_list`/`skill_view`/`skill_upsert`), and the Hermes skills index sourced
from a CNS query instead of directory scans. The curator loop
(`agent/curator.py`) then becomes a CNS maintenance-task concern, where skill
edits get provenance and review instead of silent self-modification.

## Seam 5 — Actions & notices: the async spine Hermes lacks

This is the largest net *gain*, not a replacement. Hermes has no durable
background-work model; CNS's whole reactionary pipeline exists for it:

- Long/async requests → `submit_work` (CNS action) → the conversation stays
  alive; the CNS continuity loop carries the work.
- Results *and failures* come back as acknowledgeable notices (the issue-#56
  cascade guarantees failure is as deliverable as success — no ghost work).
- Delivery: Hermes cron or a small gateway hook polls
  `check_work`/notices and pushes into the originating room; media flows via
  the existing `action_result` export path (`CNS_MEDIA_EXPORT_DIR` →
  local_path/delivery_ref — the "Hermes gateway delivery" contract already
  present on the CNS side).
- Live collaboration: the model shares canvas/meet links (`canvas_create` →
  URL) directly in chat.

## Identity

Generate `SOUL.md` from CNS identity seeds (`CNS_SUPPORT_PATH/identity/…`)
rather than hand-maintaining it — a small `cns identity render-soul` exporter
on the CNS side keeps one source of truth. Hermes's stable-tier caching of it
is then exactly right: identity *should* be byte-stable all day.

## Degradation contract

Every seam must answer "what if CNS is down?": provider block → empty +
one-line notice; on_turn_start delta → skip silently with a log; MCP tools →
Hermes already tolerates unavailable MCP servers; skills dir → local checkout
still readable. The agent gets dumber, never broken.
