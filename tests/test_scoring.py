"""验证答案协议、计量缺失和运行异常的分类"""

import pytest

from codex_instruction_evals.scoring import Receipt, score
from codex_instruction_evals.suite import Case

CASE = Case(id="check", prompt="核对结果", expected={"ok": True})
RECEIPT = Receipt(exit_code=0, elapsed_ms=100, events_sha256="", answer_sha256=None)
TRACE = b'{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":0}}'
ANSWER = b'{"ok":true}'


@pytest.mark.parametrize(
    "answer",
    [
        b'{"ok":1}',
        b'{"ok":"true"}',
        b'{"ok":false}',
        b'{"ok":true,"extra":true}',
        b'{"ok":false,"ok":true}',
        b"{}",
        b"null",
        b"not-json",
    ],
)
def test_only_exact_typed_fields_pass(answer: bytes) -> None:
    assert score(CASE, RECEIPT, TRACE, answer).status == "fail"


@pytest.mark.parametrize(
    "trace",
    [
        b"",
        b"broken",
        b"[]",
        b'{"type":"turn.started"}',
        b'{"type":"turn.failed"}\n' + TRACE,
        TRACE + b"\n" + TRACE,
        b'{"type":"turn.completed","usage":{"input_tokens":-1}}',
    ],
)
def test_incomplete_or_invalid_traces(trace: bytes) -> None:
    assert score(CASE, RECEIPT, trace, ANSWER).status == "error"


def test_missing_counts_are_unknown() -> None:
    result = score(CASE, RECEIPT, TRACE, ANSWER)
    assert result.status == "pass"
    assert result.usage is not None
    assert result.usage.input_tokens == 100
    assert result.usage.cached_input_tokens == 0
    assert result.usage.reasoning_output_tokens is None
    assert score(CASE, RECEIPT, TRACE, None).reason == "missing_answer"


def test_tool_counts_use_only_completed_events() -> None:
    trace = b"\n".join(
        [
            b'{"type":"item.started","item":{"type":"command_execution"}}',
            b'{"type":"item.completed","item":{"type":"command_execution"}}',
            b'{"type":"item.completed","item":{"type":"agent_message"}}',
            b'{"type":"item.completed","item":{"type":"mcp_tool_call"}}',
            TRACE,
        ]
    )
    assert score(CASE, RECEIPT, trace, ANSWER).tool_calls == 2
