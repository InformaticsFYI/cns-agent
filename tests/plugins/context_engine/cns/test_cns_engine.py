"""Tests for the CNS context engine (CNS issue #62) — CNS + compressor mocked."""

import copy

from plugins.context_engine.cns import CNSContextEngine, _recent_user_lines


class FakeCNS:
    _degraded = None

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def _call_tool(self, tool, args, **kwargs):
        self.calls.append((tool, args))
        if self.fail:
            raise ConnectionError("CNS unreachable")
        return {}


class FakeInner:
    """Stands in for the builtin ContextCompressor."""

    last_prompt_tokens = 1000
    last_completion_tokens = 10
    last_total_tokens = 1010
    threshold_tokens = 5000
    context_length = 10000
    compression_count = 0

    def __init__(self):
        self.compress_calls = []

    def should_compress(self, prompt_tokens=None):
        return bool(prompt_tokens and prompt_tokens > self.threshold_tokens)

    def compress(self, messages, current_tokens=None, focus_topic=None):
        self.compress_calls.append(len(messages))
        self.compression_count += 1
        return messages[-2:]

    def on_session_start(self, session_id, **kwargs):
        pass

    def on_session_end(self, session_id, messages):
        pass

    def get_status(self):
        return {"compression_count": self.compression_count}


MESSAGES = [
    {"role": "system", "content": "system"},
    {"role": "user", "content": "first question about CNS"},
    {"role": "assistant", "content": "answer"},
    {"role": "user", "content": "please compress now"},
]


def make_engine(fail=False):
    engine = CNSContextEngine(transport=FakeCNS(fail=fail))
    engine._inner = FakeInner()
    engine._sync_state()
    engine.on_session_start("session-42")
    return engine


def test_compress_banks_thread_state_first_then_delegates():
    engine = make_engine()

    result = engine.compress(MESSAGES, current_tokens=9000)

    tool, args = engine._cns.calls[0]
    assert tool == "thread_state_update"
    packet = args["state_packet"]
    assert "session-42" in packet["summary"]
    assert "pre-compression" in packet["summary"]
    assert packet["now"] == "please compress now"
    assert packet["source"] == "hermes.cns-context-engine"
    # Delegation happened and state re-synced.
    assert engine._inner.compress_calls == [4]
    assert result == MESSAGES[-2:]
    assert engine.compression_count == 1


def test_cns_failure_never_blocks_compression():
    engine = make_engine(fail=True)

    result = engine.compress(MESSAGES, current_tokens=9000)

    assert result == MESSAGES[-2:]  # compression proceeded
    assert engine._inner.compress_calls == [4]


def test_session_end_banks_final_state():
    engine = make_engine()
    engine.on_session_end("session-42", MESSAGES)
    tool, args = engine._cns.calls[-1]
    assert tool == "thread_state_update"
    assert "session-end" in args["state_packet"]["summary"]


def test_safe_noops_before_update_model():
    engine = CNSContextEngine(transport=FakeCNS())
    assert engine.should_compress(999999) is False
    assert engine.has_content_to_compress(MESSAGES) is False
    # compress still banks state and returns messages unchanged.
    assert engine.compress(MESSAGES) == MESSAGES


def test_should_compress_delegates():
    engine = make_engine()
    assert engine.should_compress(6000) is True
    assert engine.should_compress(100) is False


def test_deepcopy_yields_fresh_engine():
    engine = make_engine()
    clone = copy.deepcopy(engine)
    assert isinstance(clone, CNSContextEngine)
    assert clone is not engine
    assert clone._inner is None  # fresh, will lazy-init via update_model


def test_status_reports_cns_health():
    engine = make_engine()
    assert engine.get_status()["cns"] == "connected"
    engine._cns._degraded = "down"
    assert engine.get_status()["cns"] == "degraded"


def test_recent_user_lines_order_and_truncation():
    lines = _recent_user_lines(MESSAGES)
    assert lines == ["first question about CNS", "please compress now"]
