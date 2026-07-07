"""Tests for the CNS memory provider (CNS issue #59) — CNS calls mocked."""

import json

import pytest

from plugins.memory.cns import CNSMemoryProvider, _compact_memory_lines


class FakeTransport:
    """Records companion-MCP calls and plays back canned responses."""

    def __init__(self, responses=None, fail=False):
        self.responses = responses or {}
        self.fail = fail
        self.calls = []

    def __call__(self, tool, args, *, timeout=8.0):
        self.calls.append((tool, args))
        if self.fail:
            raise ConnectionError("CNS unreachable")
        return self.responses.get(tool, {})


def make_provider(responses=None, fail=False, **config):
    provider = CNSMemoryProvider(config or {})
    transport = FakeTransport(responses, fail=fail)
    provider._call_tool = transport  # type: ignore[method-assign]
    return provider, transport


def test_name_and_backup_paths():
    provider, _ = make_provider()
    assert provider.name == "cns"
    assert provider.backup_paths() == []


def test_initialize_pings_and_marks_healthy():
    provider, transport = make_provider()
    provider.initialize("session-1", hermes_home="/tmp", platform="cli")
    assert transport.calls[0][0] == "ping"
    assert provider._degraded is None


def test_initialize_degrades_without_crashing():
    warnings = []
    provider, _ = make_provider(fail=True)
    provider.initialize(
        "session-1",
        hermes_home="/tmp",
        platform="cli",
        warning_callback=warnings.append,
    )
    assert provider._degraded is not None
    assert warnings and "degraded" in warnings[0]
    # Every surface stays functional in degraded mode.
    block = provider.system_prompt_block()
    assert "CNS unreachable" in block
    assert provider.prefetch("anything") == ""
    provider.sync_turn("u", "a", session_id="s")  # no raise
    error = json.loads(provider.handle_tool_call("cns_memory_add", {"content": "x"}))
    assert "error" in error


def test_system_prompt_block_is_compact_rollup():
    long_content = "line of orientation. " * 500
    provider, transport = make_provider(
        {"context_packet": {"content": long_content}}, rollup_max_chars=1000
    )
    provider.initialize("s", hermes_home="/tmp", platform="cli")

    block = provider.system_prompt_block()

    assert block.startswith("## CNS orientation")
    assert len(block) <= 1000 + len("## CNS orientation\n")
    # Cached: a second call must not refetch.
    calls_before = len(transport.calls)
    provider.system_prompt_block()
    assert len(transport.calls) == calls_before


def test_session_switch_invalidates_rollup_cache():
    provider, transport = make_provider({"context_packet": {"content": "v1"}})
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    provider.system_prompt_block()
    provider.on_session_switch("s2", reset=True)
    transport.responses["context_packet"] = {"content": "v2"}
    assert "v2" in provider.system_prompt_block()


def test_sync_turn_records_transcript():
    provider, transport = make_provider({"transcript_add": {"id": "t1"}})
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    provider.sync_turn("hello", "world", session_id="s")

    tool, args = transport.calls[-1]
    assert tool == "transcript_add"
    assert "user: hello" in args["content"]
    assert "assistant: world" in args["content"]
    assert "hermes" in args["tags"]


def test_sync_turn_respects_opt_out():
    provider, transport = make_provider(sync_transcripts=False)
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    provider.sync_turn("hello", "world")
    assert [c for c in transport.calls if c[0] == "transcript_add"] == []


def test_memory_tools_round_trip():
    provider, transport = make_provider(
        {
            "memory_add": {"id": "m1", "content": "fact"},
            "memory_query": [{"content": "Chris prefers dark mode"}],
        }
    )
    provider.initialize("s", hermes_home="/tmp", platform="cli")

    schemas = provider.get_tool_schemas()
    assert {schema["name"] for schema in schemas} == {"cns_memory_add", "cns_memory_query"}

    saved = json.loads(provider.handle_tool_call("cns_memory_add", {"content": "fact"}))
    assert saved["status"] == "saved"
    assert transport.calls[-1][0] == "memory_add"

    found = json.loads(provider.handle_tool_call("cns_memory_query", {"query": "dark"}))
    assert found["results"][0]["content"] == "Chris prefers dark mode"
    assert transport.calls[-1][1]["keyword"] == "dark"


def test_memory_tools_can_be_hidden_to_avoid_mcp_duplication():
    provider, _ = make_provider(expose_memory_tools=False)
    assert provider.get_tool_schemas() == []


def test_on_memory_write_mirrors_builtin_writes():
    provider, transport = make_provider({"memory_add": {"id": "m2"}})
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    provider.on_memory_write("add", "user", "Chris runs Zumie on miercoles")
    tool, args = transport.calls[-1]
    assert tool == "memory_add"
    assert "hermes-mirror" in args["tags"]
    # Removals are not mirrored.
    count = len(transport.calls)
    provider.on_memory_write("remove", "memory", "old fact")
    assert len(transport.calls) == count


def test_prefetch_returns_cached_background_result():
    provider, _ = make_provider()
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    # Simulate a completed background prefetch.
    provider._prefetch_result = "Relevant CNS memories:\n- a fact"
    assert provider.prefetch("query") == "Relevant CNS memories:\n- a fact"
    # Consumed once.
    assert provider.prefetch("query") == ""


def test_compact_memory_lines_handles_shapes():
    assert _compact_memory_lines([]) == ""
    assert _compact_memory_lines({"results": []}) == ""
    text = _compact_memory_lines([{"content": "x" * 500}, {"content": "b"}])
    assert text.startswith("Relevant CNS memories:")
    assert len(text.splitlines()[1]) <= 250


def test_prefetch_includes_notice_deltas():
    provider, transport = make_provider(
        {
            "notices_pending": {
                "notices": [
                    {
                        "id": 7,
                        "kind": "failure",
                        "title": "Work failed: portrait",
                        "summary": "provider rejected size",
                        "action_id": 233,
                    },
                    {"id": 8, "kind": "consultation_ready", "title": "Research ready"},
                ]
            }
        }
    )
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    provider._prefetch_result = "Relevant CNS memories:\n- a fact"

    text = provider.prefetch("anything")

    assert "CNS notices" in text
    assert "[FAILED] #7 action:233 Work failed: portrait — provider rejected size" in text
    assert "[consultation_ready] #8 Research ready" in text
    assert "Relevant CNS memories:" in text  # recall still included after notices


def test_prefetch_quiet_when_no_notices():
    provider, _ = make_provider({"notices_pending": {"notices": []}})
    provider.initialize("s", hermes_home="/tmp", platform="cli")
    assert provider.prefetch("anything") == ""
