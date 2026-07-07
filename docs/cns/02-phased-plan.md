# CNS-first Hermes: phased plan

*Companion to `00-assessment.md` (verdict) and `01-architecture.md` (design).
Phases are ordered so every phase ships a usable agent and none blocks on the
strip.*

## Phase 0 — Baseline & guardrails (half a day)

- Pin the upstream SHA this work builds on (`7426c09b`) and record the rebase
  policy: **additive files only** (`plugins/memory/cns/`,
  `plugins/context_engine/cns/`, `docs/cns/`, config examples) until evidence
  demands otherwise. `git rev-list upstream/main..HEAD` should list only CNS
  commits touching those paths.
- Capture the before picture: run a representative session and save
  `compute_session_context_breakdown` output (per-category tokens). This is
  the number the whole project exists to shrink — keep it honest.
- Read `AGENTS.md` (upstream's design rubric, 71KB) before writing plugin
  code; the plugins must feel native.

## Phase 1 — CNS companion MCP (CNS-side, ~1 day)

- New `src/agent/companion_mcp_server.py` in the CNS repo, cloned from the
  `intake_mcp_server.py` pattern: ~12–15 curated tools (list in
  `01-architecture.md` §Seam 3), own port (suggest 8012) + token, supervisor-
  managed like the other three servers.
- Acceptance: an MCP client sees lean schemas; memory add/query, work
  submit/check/get, canvas create/update, orientation fetch all round-trip.

## Phase 2 — `CNSMemoryProvider` plugin (~2–3 days)

- `plugins/memory/cns/` (`plugin.yaml` + provider class). Implement the
  lifecycle mapping from `01-architecture.md` §Seam 1. Crib structure from the
  closest existing provider in `plugins/memory/`.
- Config cutover: enable provider, disable the builtin `memory` toolset;
  one-time migration script folds MEMORY.md/USER.md into CNS memory items.
- Acceptance: fresh session shows the CNS rollup block (≤ ~800 tokens); the
  model can add/query structured memories; session end promotes the
  transcript; **MEMORY.md no longer grows.**

## Phase 3 — Toolset diet + skills pointer (config-mostly, ~1 day)

- Minimal default toolset (web/file/terminal/skills/delegation + `mcp_servers.cns`).
- `skills.external_dirs` → `$CNS_SUPPORT_PATH/skills/`; disable unused bundled
  categories.
- Re-run the context breakdown; record before/after in this doc. Target:
  `tool_definitions` + `mcp` + `memory` categories cut by well over half.

## Phase 4 — `CNSContextEngine` + notice deltas (~3–4 days)

- `plugins/context_engine/cns/`: orientation at session start; `on_turn_start`
  pending-notice deltas via the steer/tool-result channel; compression handoff
  writing `thread_state_update` before truncation (`01-architecture.md`
  §Seam 2). Never rebuild the system prompt mid-session.
- Acceptance: a CNS background action completing (or failing — the #56
  cascade) surfaces in the next Hermes turn without the user asking; killing
  CNS mid-session degrades to a one-line notice, no crash.

## Phase 5 — Async work spine in daily use (~2 days)

- Guidance block + delivery hook: long requests route through
  `submit_work`; a cron/gateway poll delivers results and failure notices to
  the originating room; media via the existing export/delivery-ref path.
- Acceptance: the Sunday-portrait scenario end-to-end — request in chat,
  conversation stays live, result (or a clear failure notice) arrives in-room,
  acknowledgement clears it.

## Phase 6 — CNS skill registry (CNS-side greenfield, ~1–2 weeks, optional order)

- Build what `cns/src/agent/core/skills.py` stubs: DB-backed skills with
  boundary metadata, `skill_list`/`skill_view`/`skill_upsert` on the companion
  MCP, Hermes index sourced from CNS, curator moved under CNS maintenance with
  provenance. Ship only after Phases 1–5 prove the pattern.

## Phase 7 — The strip (only with evidence, possibly never)

Trigger conditions — do not start without at least one:
- a needed change lands inside `cli.py`/`run_agent.py` and upstream won't take
  it; or upstream rebases start costing real time; or deployment size/attack
  surface becomes a genuine constraint.

If triggered, strip by **extraction, not deletion**: a new slim entrypoint
(`cns-agent` console script) importing `agent/` + `gateway/` cores with only
the platforms you use, leaving upstream files untouched on disk. Deleting
through the 16k-line `cli.py` is the highest-effort, lowest-value path — treat
it as last resort.

## Effort summary

| Phase | Effort | Divergence added |
| --- | --- | --- |
| 0 baseline | 0.5 d | none |
| 1 companion MCP | 1 d | none (CNS repo) |
| 2 memory provider | 2–3 d | additive plugin |
| 3 toolset/skills config | 1 d | config only |
| 4 context engine | 3–4 d | additive plugin |
| 5 async spine | 2 d | config + small hook |
| 6 CNS skills | 1–2 w | none (CNS repo) |
| 7 strip | weeks | large — needs evidence |

**Phases 0–5 ≈ two focused weeks to a daily-drivable CNS-first agent at
near-zero fork divergence.**

## Success metrics

1. Per-turn prompt tokens (context-breakdown categories) vs the Phase 0
   baseline — the headline number.
2. MEMORY.md/USER.md byte growth after cutover = 0.
3. Background work survives session end and failures surface as notices
   (no silent `waiting`).
4. `git rev-list upstream/main..HEAD -- ':!plugins' ':!docs/cns'` stays empty
   through Phase 5.
5. CNS-down session: degraded but functional.
