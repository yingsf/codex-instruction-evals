"""从非交互执行记录提取用量，区分基础设施错误与业务断言失败"""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .suite import Arm, Case, Contract

type Count = Annotated[int, Field(ge=0)]


class Usage(BaseModel):
    """仅报告事件明确给出的计数，空值表示未采集"""

    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)
    input_tokens: Count | None = None
    cached_input_tokens: Count | None = None
    output_tokens: Count | None = None
    reasoning_output_tokens: Count | None = None


class Receipt(Contract):
    """单次进程结果，超时没有正常退出码"""

    exit_code: int | None
    elapsed_ms: Count
    events_sha256: str
    answer_sha256: str | None


class Score(Contract):
    """记录判定与未通过的字段，排除题目和原始答案"""

    status: Literal["pass", "fail", "error"]
    reason: str = ""
    failed_fields: list[str] = Field(default_factory=list)
    usage: Usage | None = None
    tool_calls: Count | None = None


class Trial(Contract):
    """以题号和轮次确定配对关系，顺序记录在结果列表中"""

    case: str
    repeat: int
    arm: Arm
    receipt: Receipt
    score: Score


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """防止重复字段静默覆盖前值"""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段重复")
    return obj


def _decode(data: bytes) -> dict[str, object]:
    """只接收 UTF-8 JSON 对象"""
    payload: object = json.loads(data.decode(), object_pairs_hook=_object)
    if not isinstance(payload, dict):
        raise ValueError("预期 JSON 对象")
    return payload


def _is_call(event: dict[str, object]) -> bool:
    """按完成事件计数，同一次工具调用的开始事件不重复统计"""
    item = event.get("item")
    return (
        event["type"] == "item.completed"
        and isinstance(item, dict)
        and item.get("type") in ("command_execution", "mcp_tool_call", "web_search")
    )


def _trace(events: bytes) -> tuple[Usage, int]:
    """每次进程只允许一个完成回合，拒绝截断和失败的事件流"""
    usage = None
    calls = 0
    for line in events.splitlines():
        if not line.strip():
            continue
        event = _decode(line)
        kind = event.get("type")
        if not isinstance(kind, str) or kind in ("error", "turn.failed"):
            raise ValueError("事件流失败")
        if usage is not None and kind == "turn.started":
            raise ValueError("完成后出现新回合")
        if kind == "turn.completed":
            if usage is not None:
                raise ValueError("单次任务包含多个完成事件")
            usage = Usage.model_validate(event.get("usage", {}))
        calls += _is_call(event)
    if usage is None:
        raise ValueError("缺少完成事件")
    return usage, calls


def score(case: Case, receipt: Receipt, events: bytes, answer: bytes | None) -> Score:
    """按精确字段集、类型与取值评分，异常进程与不完整记录独立标记"""
    if receipt.exit_code is None:
        return Score(status="error", reason="timeout")
    if receipt.exit_code != 0:
        return Score(status="error", reason=f"exit_{receipt.exit_code}")
    try:
        usage, calls = _trace(events)
    except ValueError:
        return Score(status="error", reason="invalid_trace")
    if not answer:
        return Score(status="error", reason="missing_answer", usage=usage, tool_calls=calls)
    try:
        actual = _decode(answer)
    except ValueError:
        return Score(status="fail", reason="invalid_answer", usage=usage, tool_calls=calls)
    failed = sorted(
        key
        for key in case.expected
        if key not in actual
        or type(actual[key]) is not type(case.expected[key])
        or actual[key] != case.expected[key]
    )
    extra = bool(actual.keys() - case.expected.keys())
    return Score(
        status="fail" if failed or extra else "pass",
        reason="extra_fields" if extra else "",
        failed_fields=failed,
        usage=usage,
        tool_calls=calls,
    )
