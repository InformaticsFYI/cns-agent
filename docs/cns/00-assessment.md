# CNS-first Hermes: feasibility assessment

*2026-07-06 — written by Claude (Fable) after a full architectural survey of this
repo and the CNS codebase at `/Users/chris/Code/cns`.*

## The question

Fork Hermes, strip it down, and make CNS the first-class driver of context,
memory, and skills — removing the tool/context bloat because CNS handles those
concerns better and more cheaply.

## The verdict

**The goal is right. The plan needs one inversion: integrate first, strip
later (possibly never).**

The instinct behind this fork is exactly the thesis CNS is built on — identity,
memory, policy, and commitments belong in durable infrastructure, not
re-sprawled into every transcript. Hermes agrees more than you might expect:
it already ships first-class sockets for external ownership of memory
(`agent/memory_provider.py::MemoryProvider`, with nine reference plugins),
context (`agent/context_engine.py::ContextEngine`), tools (MCP client via
`mcp_servers` config), and skills (`skills.external_dirs`). CNS can become the
driver **without touching the core loop** — as a plugin pack plus
configuration.

Stripping, by contrast, is the expensive and low-value half of the plan:

- This repo is ~2.3M LOC, but the bulk is *optional surface* (tests 709k,
  Electron desktop 146k, TUI 74k, web 44k, ~20 gateway platforms, 174 bundled
  skills). None of it costs tokens at runtime unless enabled. **Repo LOC is a
  maintenance cost only if you touch it; prompt content is the token cost —
  and prompt content is config-controlled.**
- The fork is currently at **zero divergence** from an upstream that commits
  daily (14.6k commits). Every line you delete is a permanent rebase conflict.
  Deleting 1.5M LOC of optional surface wired through a 16k-line `cli.py` is a
  de-wiring project measured in weeks, and it buys you nothing that
  `toolsets` config and uninstalled extras don't already buy.

What actually reduces per-turn tokens (the real bloat you're feeling):

1. **Trim the active toolset** — Hermes sends every tool schema in the active
   toolset on every API call (~94 tools exist; you choose which load).
2. **Replace MEMORY.md/USER.md always-on injection** with a CNS
   `MemoryProvider` whose prompt block is a compact orientation rollup and
   whose recall is on-demand.
3. **Point the skills index at CNS-governed content** instead of 174 bundled
   skills — the index is already lazy (names + one-liners; bodies load on
   request), so governance is the win, not tokens.
4. **Expose CNS through a curated MCP surface**, not the 90-tool internal
   control plane (see below — this is the one CNS-side gap).

## Difficulty, honestly

| Piece | Difficulty | Why |
| --- | --- | --- |
| CNS memory as the memory system | **Low–moderate** (days) | `MemoryProvider` ABC maps almost 1:1 onto CNS `memory_*`/`recall`/`transcript_*` tools; nine working examples to crib from. |
| CNS context/orientation driving each session | **Moderate** (days) | `ContextEngine` + provider prompt block gets orientation in at session start; per-turn deltas ride the tool-result channel. One real design tension to respect (below). |
| CNS actions/notices as the async spine | **Low** (days) | `submit_work`/`check_work`/`get_result` already exist on the CNS intake MCP; Hermes just needs the MCP entry + guidance. This is the biggest *capability gain* — Hermes has no durable background-work model. |
| Skills governed by CNS | **Low now, moderate later** | Now: `skills.external_dirs` → `$CNS_SUPPORT_PATH/skills/` (already the CNS convention). Later: a real CNS skill registry — **note that `cns/src/agent/core/skills.py` is a 3-line stub today**, so "CNS skill management" is greenfield on the CNS side, not the Hermes side. |
| Curated CNS MCP surface for companions | **Low** (a day, CNS-side) | The internal MCP has ~90 tools (would recreate the bloat); the intake MCP has 7 (too few — no memory/canvas). A third FastMCP profile reusing existing service functions is cheap and CNS already has the pattern (`intake_mcp_server.py`). |
| The strip | **High, and mostly unnecessary** | See above. Do it only as late-stage extraction if the fork thesis proves out. |

**Total for a working CNS-driven agent: roughly 1–2 focused weeks**, most of it
plugin code and CNS-side surface work, at near-zero divergence from upstream.

## The one real design tension

Hermes doctrine: the system prompt is assembled once per session in three
cache tiers and **never re-rendered mid-session** — prompt caching is sacred
(`agent/system_prompt.py`, `AGENTS.md`). CNS doctrine: *right mind, right
moment* — re-orient per encounter.

These reconcile cleanly if you put each kind of context where it belongs:

- **Slow context** (identity, policy, boundaries, memory rollup, skills index)
  → session-start, via the provider prompt block / stable tiers. Changes
  rarely; caching it is pure savings — which is also your stated goal.
- **Fast context** (notices, action results, agenda surfacing, thread state)
  → per-turn *deltas* through the tool-result and steer channels: an
  `on_turn_start` hook fetching pending CNS notices, and the model pulling
  `context_packet` when it needs a fresh orientation. CNS context packets were
  designed to be exactly this: compact, signed, injectable artifacts.

Fighting the cache (rebuilding the prompt every turn) would make the CNS
version *more* token-expensive than stock Hermes. Don't.

## Is the fork itself the right vehicle?

Three options, in order of recommendation:

1. **Plugins-only, zero divergence (recommended start).** The CNS plugin pack
   can live in this repo under `plugins/` and `docs/cns/` (additive files only,
   trivially rebased) — or even in a separate `cns-hermes-plugins` repo with
   upstream Hermes as a dependency. You get CNS-as-driver while tracking
   upstream for free. Decide about divergence only after living with it.
2. **Fork with a thin overlay.** If plugins prove insufficient (e.g. you want
   CNS notices pushed into the gateway heartbeat, or SOUL.md sourced from CNS
   identity), keep divergence to a named, small patch set — a handful of files,
   documented in `docs/cns/`, rebased deliberately.
3. **Bespoke CNS-native runtime (the north star, not the next step).** A
   ~3–5k-LOC harness — gateway adapter → CNS orientation → consultation loop →
   delivery — would be the purest expression of "CNS as the agent, the harness
   as limbs." You'd be rebuilding Hermes's genuinely hard parts (streaming
   transports, 20 platform bridges, session multiplexing, compression). Worth
   doing only after the plugin phase teaches you which parts you actually use.

## Risks to keep in view

- **Double-brain problem.** If Hermes's MEMORY.md and CNS memory both run,
  facts fork. Disable the builtin `memory` toolset the moment the CNS provider
  lands; migrate existing MEMORY.md/USER.md content into CNS memory items
  once.
- **Latency.** MCP round-trips per turn are real. Same-host deployment (as on
  miercoles), orientation-per-session rather than per-turn, and notice deltas
  keep it to one cheap call per turn in the common case.
- **CNS availability.** The agent must degrade gracefully when CNS is down:
  provider returns an empty block + a visible "CNS unreachable" line, never a
  hard failure. CNS's own failure-cascade philosophy applies to its consumers.
- **Token bloat, round two.** Pointing `mcp_servers` at CNS's *internal* MCP
  (~90 tools) would recreate the exact problem you're solving. The curated
  companion surface is not optional.
- **Upstream drift.** Daily upstream commits; the plugin ABCs are public
  surface and reasonably stable, but pin a known-good upstream SHA and rebase
  on your schedule, not theirs.

## Bottom line

Not a bad idea — a good idea pointed at the wrong first move. Don't strip a
2.3M-LOC codebase to make it CNS-shaped; occupy the sockets Hermes already
provides, starve the prompt of everything CNS does better, and let the
untouched bulk of the repo sit dormant and rebaseable. If after a month of
daily driving the plugin seams feel like a straitjacket, that's the evidence
you need to either deepen the fork (option 2) or start the bespoke runtime
(option 3) — with usage data instead of guesses.

See `01-architecture.md` for the integration design and `02-phased-plan.md`
for the concrete sequence.
