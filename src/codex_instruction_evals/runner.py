"""通过 Codex CLI 运行只读任务，保留可离线复算的独立进程记录"""

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from pydantic import Field

from .environment import Profile
from .scoring import Receipt, Trial, score
from .suite import Arm, Case, Contract, Snapshot, Text, digest

EVENTS_FILE = "events.jsonl"
ANSWER_FILE = "answer.json"


class Settings(Contract):
    """配对双方共享的命令行参数与单进程等待上限"""

    model: Text
    effort: Text
    repeats: int = Field(gt=0)
    timeout: int = Field(gt=0)


def codex_version() -> tuple[str, str]:
    """定位当前 CLI 并读取版本，缺少执行文件时在首题前停止"""
    binary = shutil.which("codex")
    if not binary:
        raise FileNotFoundError("找不到 codex，请检查 PATH")
    executable = str(Path(binary).absolute())
    result = subprocess.run(
        [executable, "--version"], capture_output=True, check=True, text=True, timeout=15
    )
    return executable, result.stdout.strip()


def _execute(
    cmd: list[str], work: Path, raw: Path, prompt: str, timeout: int, profile: Profile
) -> int | None:
    """等待独立进程组，超时或中断时同时清理仍在运行的子进程"""
    with (
        (raw / EVENTS_FILE).open("xb") as stdout,
        (raw / "stderr.log").open("xb") as stderr,
        profile.process_environment(work) as env,
        subprocess.Popen(
            cmd,
            cwd=work,
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            env=env,
            start_new_session=True,
        ) as process,
    ):
        try:
            process.communicate(prompt.encode(), timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            if isinstance(exc, KeyboardInterrupt):
                raise
            return None
        return process.returncode


def _capture(
    binary: str, settings: Settings, work: Path, case: Case, raw: Path, profile: Profile
) -> None:
    """通过标准输入传题，在工作区外写入事件、末条消息和计时回执"""
    schema = work.parent / "schema.json"
    schema.write_text(case.schema_text(), encoding="utf-8")
    answer = work.parent / ANSWER_FILE
    cmd = [
        binary,
        "exec",
        "--ephemeral",
        *([] if profile.mode == "personal" else ["--ignore-user-config"]),
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--json",
        "--model",
        settings.model,
        "-c",
        f"model_reasoning_effort={json.dumps(settings.effort)}",
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(answer),
        "-",
    ]
    start = time.monotonic_ns()
    code = _execute(cmd, work, raw, case.prompt, settings.timeout, profile)
    elapsed_ms = (time.monotonic_ns() - start) // 1_000_000
    content = answer.read_bytes() if answer.is_file() else None
    if content is not None:
        (raw / ANSWER_FILE).write_bytes(content)
    receipt = Receipt(
        exit_code=code,
        elapsed_ms=elapsed_ms,
        events_sha256=digest((raw / EVENTS_FILE).read_bytes()),
        answer_sha256=digest(content) if content is not None else None,
    )
    (raw / "receipt.json").write_text(receipt.model_dump_json(indent=2), encoding="utf-8")


def read_trial(raw: Path, case: Case, repeat: int, arm: Arm) -> Trial:
    """校验评分输入与执行回执一致后复算结果"""
    receipt = Receipt.model_validate_json((raw / "receipt.json").read_bytes())
    events = (raw / EVENTS_FILE).read_bytes()
    file = raw / ANSWER_FILE
    answer = file.read_bytes() if file.is_file() else None
    if (
        digest(events) != receipt.events_sha256
        or (digest(answer) if answer is not None else None) != receipt.answer_sha256
    ):
        raise ValueError(f"原始记录摘要不符 {raw.name}")
    return Trial(
        case=case.id,
        repeat=repeat,
        arm=arm,
        receipt=receipt,
        score=score(case, receipt, events, answer),
    )


def run_trial(
    binary: str,
    settings: Settings,
    snapshot: Snapshot,
    raw: Path,
    case: Case,
    repeat: int,
    arm: Arm,
    profile: Profile,
) -> Trial:
    """为单次运行创建独立的临时工作区，并在进程结束后清除材料"""
    raw.mkdir(parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="instruction-eval-") as temporary:
        work = Path(temporary) / "project"
        snapshot.materialize(work, arm)
        _capture(binary, settings, work, case, raw, profile)
    return read_trial(raw, case, repeat, arm)
