# Phase 7 evidence memo: extraction is NOT triggered

*CNS issue #65. Standing determination — revisit only when a trigger fires.*

## Trigger evaluation (as of Phases 0–6 completion, 2026-07-06)

| Trigger | Status | Evidence |
| --- | --- | --- |
| CNS-first behavior impossible without invasive patches | **Not met** | Every phase landed additively: memory (`plugins/memory/cns`), context engine (`plugins/context_engine/cns`, wraps the builtin compressor via lazy delegation), per-turn deltas (supported `prefetch` channel), skills (`skills.external_dirs` + registry sync), async delivery (cron `no_agent` script). Zero core files touched. |
| Upstream rebase cost significant and recurring | **Not met** | Divergence remains additive-only; `git rev-list upstream/main..HEAD -- ':!plugins' ':!docs' ':!tests'` is empty. No rebase has been needed yet. |
| Deployment size / attack surface constraint | **Not met** | Single-host deployment (miercoles); dormant code costs disk, not tokens or exposure — unused platforms/toolsets are not loaded. |
| Measured bloat unsolvable by configuration | **Unknown → capture** | The Phase 0/3 before/after context-breakdown table is still awaiting a live configured run. No evidence config is insufficient. |

**Determination: do not extract.** The plugin seams held through all six
phases — including the two we most expected to fight (cache-frozen prompt vs
per-turn context, and compression vs thread-state banking).

## Prepared for the day a trigger fires

- **Minimal module inventory** (what daily CNS-first operation actually
  imports): `agent/` core (conversation loop, transports, system prompt,
  context engine, memory manager), `gateway/` (run/session/delivery + the
  one or two platform adapters in use), `tools/` subset per the Phase 3
  toolset diet, `cron/`, `plugins/{memory,context_engine}/cns`. Everything
  else — desktop `apps/`, `ui-tui/`, `web/`, unused platforms/toolsets,
  `optional-skills/` — is dormant.
- **Method**: extraction, not deletion — a new `cns-agent` console script
  importing the inventory above; upstream files untouched; patch set (if any
  ever exists) documented in this folder.
- **Regression gate**: chat on the primary platform, CNS action delivery,
  persona image end-to-end, a coding task, thread/context handoff across
  compression — all green before and after.
- **Rebase strategy post-extraction**: pin upstream SHA per rebase; the slim
  entrypoint imports upstream modules rather than copying them, so rebases
  remain mostly automatic; re-run both repos' suites + the regression gate.

## What would change this determination fastest

Watch for: (1) needing to inject context anywhere other than the
user-message channel (would require core patches), (2) upstream reworking
the MemoryProvider/ContextEngine ABCs incompatibly, (3) the live metrics
table showing irreducible prompt cost after the Phase 3 diet.
