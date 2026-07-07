# Phase 3: toolset diet, governed skills, and the metrics loop

*CNS issues #59/#60. Config lives in `docs/cns/examples/cns-first-config.yaml`;
invariants in the CNS repo's `docs/cns-hermes-integration/guardrails.md`.*

## What the profile changes

| Prompt category | Stock Hermes | CNS-first profile |
| --- | --- | --- |
| `tool_definitions` | full active toolset per call (up to ~94 tools available) | 5 toolsets: web, file, terminal, skills, delegation |
| `mcp` | every configured server's schemas | one server: the CNS **companion** profile (~17 lean tools on :8012) |
| `memory` | MEMORY.md + USER.md injected wholesale, growing forever | capped CNS orientation rollup (≤ ~800 tokens) from `plugins/memory/cns` |
| `skills` | index over 174 bundled skills | `$CNS_SUPPORT_PATH/skills` + reviewed `skills.disabled` allowlist |

Builtin file memory is disabled by omitting the `memory` toolset from
`platform_toolsets` — the CNS provider replaces it (and mirrors any residual
builtin writes via `on_memory_write` during the transition).

## One-time migration of MEMORY.md / USER.md

Run once at cutover, per file section/bullet:

1. For each durable fact in `~/.hermes/memories/MEMORY.md` and `USER.md`,
   call the companion MCP `memory_add` with sensible `tags` (and `role:
   "principal"` for user facts). A quick loop with `mcp` CLI tooling or a few
   minutes with the model itself ("migrate these to CNS memory") both work.
2. Archive the files (`mv MEMORY.md MEMORY.md.migrated`) — do not delete
   until a week of daily use confirms recall parity.
3. Invariant check thereafter: both files' mtimes stop advancing.

## Measuring (the point of all this)

Baseline → after, using Hermes's own ledger:

```python
from agent.context_breakdown import compute_session_context_breakdown
breakdown = compute_session_context_breakdown(agent, messages)
# record: system_prompt, tool_definitions, rules, skills, mcp,
#         subagent_definitions, memory, conversation
```

or `/context` in a live REPL session. Record both runs here:

| Category | Phase 0 baseline | CNS-first profile | Δ |
| --- | --- | --- | --- |
| tool_definitions | *(capture on first configured run)* | | |
| mcp | | | |
| memory | | | |
| skills | | | |

Target (guardrails): combined `tool_definitions` + `mcp` + `memory` down
**> 50%** from baseline. If a run misses the target, the first suspects are
un-dieted `platform_toolsets` entries and MCP servers beyond `cns`.

## Thread-recommended skills (Phase 3.5 hand-off)

CNS threads now carry procedural hints: `thread_current` (available on the
companion surface) returns `recommended_skills` — compact handles with
required/advisory status and a reason, never bodies. Agent guidance, which
belongs in SOUL.md or the skills guidance block:

> When the active CNS thread recommends a skill, load it (`skill_view` by
> handle) before acting in that domain. `required: true` skills are not
> optional.

Recommendations are managed on the CNS side (`thread_skill_recommend` /
`thread_skill_remove` on the internal MCP) and ride the thread's own
visibility boundary — a private thread's skills never surface in contexts
where the thread itself would not.
