"""用隔离的命令行进程检查编排、超时清理和离线复算"""

import json
import sys
from pathlib import Path

import pytest

from codex_instruction_evals.cli import main

SPEC = """
version = 1
name = "test"
baseline = "left.md"
candidate = "right.md"
files = ["data.txt"]

[[cases]]
id = "amount"
prompt = "返回材料中的数字"
[cases.expected]
value = 12345
"""
RESULT = "results.jsonl"
REPORT = "report.md"


@pytest.fixture
def setup_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """用测试专有 PATH 防止执行真实客户端"""
    binary = tmp_path / "codex"
    source = Path(__file__).with_name("fixture_cli.py").read_text()
    binary.write_text(f"#!{sys.executable}\n{source}")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEST_BEHAVIOR", "normal")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    suite = tmp_path / "cases.toml"
    suite.write_text(SPEC)
    for name, data in [("left.md", "A"), ("right.md", "B"), ("data.txt", "12345")]:
        (tmp_path / name).write_text(data)
    return suite


def _run(suite: Path) -> list[str]:
    return ["run", str(suite), "--out", str(suite.parent / "run"), "--model", "fixture"]


def _replay(suite: Path) -> list[str]:
    return [
        "replay",
        str(suite),
        "--out",
        str(suite.parent / "replay"),
        "--from-run",
        str(suite.parent / "run"),
    ]


def test_pipeline_and_offline_replay(setup_cli: Path, tmp_path: Path) -> None:
    args = [*_run(setup_cli), "--repeats", "2"]
    assert main(args) == 0
    run = tmp_path / "run"
    original = (run / RESULT).read_bytes()
    rows = [json.loads(line) for line in original.splitlines()]
    assert [row["arm"] for row in rows] == ["A", "B", "B", "A"]
    assert "| 输入 Token | 2 | 100 | 60 | -40 |" in (run / REPORT).read_text()
    assert main(args) == 2
    assert original == (run / RESULT).read_bytes()
    (tmp_path / "codex").unlink()
    assert main(["check", str(setup_cli)]) == 0
    assert main(_replay(setup_cli)) == 0
    assert original == (tmp_path / "replay" / RESULT).read_bytes()


@pytest.mark.parametrize(
    ("mode", "code", "reason"),
    [("fail", 1, "回退"), ("timeout", 2, "timeout"), ("error", 2, "exit_7")],
)
def test_failure_is_not_a_saving(
    setup_cli: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    code: int,
    reason: str,
) -> None:
    monkeypatch.setenv("TEST_BEHAVIOR", mode)
    assert main([*_run(setup_cli), "--timeout", "1"]) == code
    report = (tmp_path / "run" / REPORT).read_text()
    assert reason in report
    assert "| 输入 Token | 0 | — | — | — |" in report
    assert main(_replay(setup_cli)) == code


@pytest.mark.parametrize(
    "target",
    [
        "left.md",
        "data.txt",
        "cases.toml",
        "run/raw/1-amount-A/answer.json",
        "run/raw/1-amount-B/events.jsonl",
    ],
)
def test_replay_rejects_drift(setup_cli: Path, tmp_path: Path, target: str) -> None:
    assert main(_run(setup_cli)) == 0
    with (tmp_path / target).open("a") as handle:
        handle.write("\n")
    assert main(_replay(setup_cli)) == 2
    assert not (tmp_path / "replay" / REPORT).exists()


def test_replay_rejects_swapped_arms(setup_cli: Path, tmp_path: Path) -> None:
    assert main(_run(setup_cli)) == 0
    raw = tmp_path / "run" / "raw"
    a, b = raw / "1-amount-A", raw / "1-amount-B"
    intermediate = a.rename(raw / "swap")
    b.rename(a)
    intermediate.rename(b)
    assert main(_replay(setup_cli)) == 2
    assert not (tmp_path / "replay" / REPORT).exists()


def test_control_rounds_and_clean_replay(
    setup_cli: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_API_KEY", "synthetic")
    assert (
        main([*_run(setup_cli), "--environment", "isolated", "--with-control", "--repeats", "3"])
        == 0
    )
    run = tmp_path / "run"
    rows = [json.loads(row) for row in (run / RESULT).read_bytes().splitlines()]
    assert "".join(row["arm"] for row in rows) == "ABCBCACAB"
    assert "| 中位数 | 3 组 | 有效对照 | 55 | +45 | +5 |" in (run / REPORT).read_text()
    monkeypatch.delenv("CODEX_API_KEY")
    (tmp_path / "codex").unlink()
    assert main(_replay(setup_cli)) == 0
    assert (run / RESULT).read_bytes() == (tmp_path / "replay" / RESULT).read_bytes()


@pytest.mark.parametrize("mode", ["control_fail", "tool"])
def test_invalid_control_does_not_distort_comparison(
    setup_cli: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("TEST_BEHAVIOR", mode)
    assert main([*_run(setup_cli), "--with-control"]) == 0
    report = (tmp_path / "run" / REPORT).read_text()
    assert "| 55 | — | — |" in report
    assert "| 输入 Token | 1 | 100 | 60 | -40 |" in report


def test_personal_mode_and_offline_replay(
    setup_cli: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEST_BEHAVIOR", "personal")
    cfg = tmp_path / "config.toml"
    cfg.write_text("model='another-model'")
    assert main([*_run(setup_cli), "--environment", "personal"]) == 0
    record = (tmp_path / "run" / "manifest.json").read_text()
    assert "another-model" not in record
    assert json.loads(record)["environment"]["config_sha256"]
    cfg.unlink()
    assert main(_replay(setup_cli)) == 0


def test_drift_stops_before_second_call(
    setup_cli: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEST_BEHAVIOR", "drift")
    assert main(_run(setup_cli)) == 2
    root = tmp_path / "run"
    assert len(list((root / "raw").iterdir())) == 1
    assert not (root / REPORT).exists()


def test_replay_rejects_environment_drift_in_manifest(setup_cli: Path, tmp_path: Path) -> None:
    assert main(_run(setup_cli)) == 0
    path = tmp_path / "run" / "manifest.json"
    data = json.loads(path.read_text())
    data["environment"]["system"] = "Tampered"
    path.write_text(json.dumps(data))
    assert main(_replay(setup_cli)) == 2
