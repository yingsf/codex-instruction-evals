"""按同题同轮对比两组成绩，只用完整的成功配对计算效率"""

from collections.abc import Callable
from pathlib import Path
from statistics import median
from typing import Literal, Self

from pydantic import model_validator

from .environment import Environment
from .runner import Settings
from .scoring import Trial
from .suite import Contract, digest

type Metric = Callable[[Trial], int | None]
type Pair = tuple[Trial, Trial]


class Manifest(Contract):
    """保存复算所需的执行条件与所有输入指纹"""

    version: Literal[1, 2]
    name: str
    started_utc: str
    evaluator: str
    codex: str
    settings: Settings
    hashes: dict[str, str]
    environment: Environment | None = None
    with_control: bool = False

    @model_validator(mode="after")
    def check_version(self) -> Self:
        """禁止静默替旧记录推断环境，也不允许新版记录缺少指纹"""
        if self.version == 1 and (self.environment is not None or self.with_control):
            raise ValueError("旧清单不支持环境与空白对照")
        if self.version == 2 and (
            self.environment is None or "with_control" not in self.model_fields_set
        ):
            raise ValueError("清单缺少环境或对照信息")
        return self

    def serialized(self, indent: int | None = None) -> str:
        """旧版回执使用原字段集校验，避免默认值改变摘要"""
        exclude = {"environment", "with_control"} if self.version == 1 else set()
        return self.model_dump_json(exclude=exclude, indent=indent)


def _metric_line(name: str, metric: Metric, passed: list[Pair]) -> str:
    """仅比较两侧均观测到的数值，按配对差值计算变化中位数"""
    pairs = [(metric(a), metric(b)) for a, b in passed]
    valid = [(x, y) for x, y in pairs if x is not None and y is not None]
    if not valid:
        return f"| {name} | 0 | — | — | — |"
    baseline = median(a for a, _ in valid)
    candidate = median(b for _, b in valid)
    delta = median(b - a for a, b in valid)
    return f"| {name} | {len(valid)} | {baseline:g} | {candidate:g} | {delta:+g} |"


def _metrics(passed: list[Pair]) -> list[str]:
    metrics: dict[str, Metric] = {
        "输入 Token": lambda t: t.score.usage.input_tokens if t.score.usage else None,
        "缓存输入": lambda t: t.score.usage.cached_input_tokens if t.score.usage else None,
        "输出 Token": lambda t: t.score.usage.output_tokens if t.score.usage else None,
        "推理输出": lambda t: t.score.usage.reasoning_output_tokens if t.score.usage else None,
        "工具调用": lambda t: t.score.tool_calls,
        "耗时（毫秒）": lambda t: t.receipt.elapsed_ms,
    }
    return [_metric_line(label, metric, passed) for label, metric in metrics.items()]


def _result(t: Trial) -> str:
    score = t.score
    if score.reason:
        return f"{score.status} ({score.reason})"
    if score.failed_fields:
        return "fail (" + ", ".join(score.failed_fields) + ")"
    return "pass"


def _comparison(pair: Pair) -> str:
    a, b = (t.score for t in pair)
    if "error" in (a.status, b.status):
        return "缺少有效结果"
    if a.status == b.status:
        return "均通过" if a.status == "pass" else "均有错误"
    return "回退" if a.status == "pass" else "改善"


def _md(text: str) -> str:
    return text.replace("|", "／").replace("\n", " ").replace("\r", " ").replace("`", "'")


def _pair_line(pair: Pair) -> str:
    a, b = pair
    return (
        f"| {a.case} | {a.repeat} | {_md(_result(a))} | {_md(_result(b))} | {_comparison(pair)} |"
    )


def _environment_lines(manifest: Manifest) -> list[str]:
    """展示可复核的关键设置，复算使用当时记录的环境"""
    env = manifest.environment
    if env is None:
        return []
    sha = digest(env.model_dump_json().encode())
    return [
        f"运行模式 `{env.mode}` · 全局指令 `{env.global_source or '无'}` · "
        f"环境摘要 `{sha[:16]}` · 评测器 {_md(manifest.evaluator)}",
        "",
    ]


def _single_input(trial: Trial) -> int | None:
    """仅对通过且未调用计量工具的回答计算规则差值"""
    score = trial.score
    if score.status != "pass" or score.tool_calls != 0 or score.usage is None:
        return None
    return score.usage.input_tokens


def _control_lines(pairs: list[Pair], trials: list[Trial]) -> list[str]:
    """列出同轮无项目文件参照值，排除工具往返及未通过的三元组"""
    controls = {(t.case, t.repeat): t for t in trials if t.arm == "C"}
    if not controls:
        return []
    lines = [
        "## 无项目规则对照",
        "",
        "| 题目 | 轮次 | C 结果 | C 输入 Token | A − C | B − C |",
        "|---|---:|---|---:|---:|---:|",
    ]
    deltas: list[tuple[int, int, int]] = []
    for a, b in pairs:
        c = controls[a.case, a.repeat]
        x, y, z = _single_input(a), _single_input(b), _single_input(c)
        values = "— | —"
        if x is not None and y is not None and z is not None:
            deltas.append((z, x - z, y - z))
            values = f"{x - z:+d} | {y - z:+d}"
        observed = c.score.usage.input_tokens if c.score.usage else None
        value = "—" if observed is None else str(observed)
        lines.append(f"| {a.case} | {a.repeat} | {_md(_result(c))} | {value} | {values} |")
    if deltas:
        base, left, right = (median(column) for column in zip(*deltas, strict=True))
        lines.append(
            f"| 中位数 | {len(deltas)} 组 | 有效对照 | {base:g} | {left:+g} | {right:+g} |"
        )
    lines.extend(
        [
            "",
            "C 组保留相同题目、材料和输出格式，不写项目 AGENTS.md。"
            "三组均答对、没有计入的工具调用且输入用量完整时才计算差值。"
            "差值包含会话波动，不能直接当作规则文件的精确 Token 数。",
            "",
        ]
    )
    return lines


def _markdown(manifest: Manifest, pairs: list[Pair], trials: list[Trial], replay: bool) -> str:
    """将运行异常保留在分母中，防止仅按有效样本报告通过率"""
    passed = [(a, b) for a, b in pairs if a.score.status == b.score.status == "pass"]
    regressions = sum(_comparison(p) == "回退" for p in pairs)
    incomplete = sum(_comparison(p) == "缺少有效结果" for p in pairs)
    counts = [sum(p[i].score.status == "pass" for p in pairs) for i in (0, 1)]
    settings = manifest.settings
    title = "离线复算" if replay else "执行记录"
    return "\n".join(
        [
            f"# {manifest.name} · {title}",
            "",
            f"原始运行 {manifest.started_utc} · {_md(manifest.codex)} · "
            f"请求模型 {_md(settings.model)} · 推理强度 {_md(settings.effort)}",
            "",
            *_environment_lines(manifest),
            f"A 通过 **{counts[0]}/{len(pairs)}**，B 通过 **{counts[1]}/{len(pairs)}**。"
            f"回退 **{regressions}** 对，缺少有效结果 **{incomplete}** 对。",
            "",
            "## 逐题对照",
            "",
            "| 题目 | 轮次 | A 基线 | B 候选 | 判定 |",
            "|---|---:|---|---|---|",
            *[_pair_line(p) for p in pairs],
            "",
            *_control_lines(pairs, trials),
            "## 两侧均答对时的开销",
            "",
            "| 指标 | 有效对数 | A 中位数 | B 中位数 | 配对差值中位数（B − A） |",
            "|---|---:|---:|---:|---:|",
            *_metrics(passed),
            "",
            "缺失值用 — 表示。缓存输入属于输入的一部分。输入总量包含工具交互等开销，"
            "无法单独反映文档阅读量。工具调用统计已完成的命令、MCP 调用与网页搜索。",
            "",
            "评分只覆盖清单声明的答案字段，未核实推理过程、阅读范围和环境权限。",
            "",
        ]
    )


def write_report(out: Path, manifest: Manifest, trials: list[Trial], replay: bool) -> int:
    """按执行顺序输出结构化明细并生成按题号、轮次配对的报告"""
    indexed = {(t.case, t.repeat, t.arm): t for t in trials}
    pairs = [(t, indexed[t.case, t.repeat, "B"]) for t in trials if t.arm == "A"]
    with (out / "results.jsonl").open("x", encoding="utf-8") as stream:
        for trial in trials:
            print(trial.model_dump_json(), file=stream)
    (out / "report.md").write_text(_markdown(manifest, pairs, trials, replay), encoding="utf-8")
    statuses = {t.score.status for t in trials}
    if "error" in statuses:
        return 2
    return 1 if any(t.arm != "C" and t.score.status == "fail" for t in trials) else 0
