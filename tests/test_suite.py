"""检查输入隔离、材料路径与快照的一致性"""

import json
import shutil
from pathlib import Path

import pytest

from codex_instruction_evals.suite import load_suite

EXAMPLE = Path(__file__).resolve().parents[1] / "suites" / "example"


@pytest.fixture
def suite(tmp_path: Path) -> Path:
    """复制独立的公开示例，以便检验异常输入"""
    return shutil.copytree(EXAMPLE, tmp_path / "suite") / "suite.toml"


def test_frozen_inputs_and_blind_schema(suite: Path, tmp_path: Path) -> None:
    snapshot = load_suite(suite)
    case = snapshot.suite.cases[1]
    schema = json.loads(case.schema_text())
    assert schema["properties"] == {
        "weekday": {"type": "string"},
        "counts_closed_day": {"type": "boolean"},
    }
    assert str(case.expected["weekday"]) not in case.schema_text()
    name = snapshot.suite.files[0]
    (suite.parent / name).write_text("unrelated")
    a, b = tmp_path / "a", tmp_path / "b"
    snapshot.materialize(a, "A")
    snapshot.materialize(b, "B")
    assert (a / name).read_bytes() == (b / name).read_bytes() == snapshot.files[name]
    assert (a / "AGENTS.md").read_bytes() != (b / "AGENTS.md").read_bytes()
    assert {f.relative_to(a).as_posix() for f in a.rglob("*") if f.is_file()} == {
        "AGENTS.md",
        *snapshot.suite.files,
    }
    assert load_suite(suite).hashes != snapshot.hashes


@pytest.mark.parametrize(
    "bad",
    [
        "../outside",
        "/etc/hosts",
        "suite.toml",
        "rules/baseline.md",
        "docs/./calendar.md",
        "docs/reservations.md",
    ],
)
def test_invalid_shared_file(suite: Path, bad: str) -> None:
    suite.write_text(suite.read_text().replace("docs/loans.md", bad))
    with pytest.raises(ValueError):
        load_suite(suite)


def test_symlink_and_hardlink(suite: Path) -> None:
    material = suite.parent / "docs" / "loans.md"
    material.unlink()
    material.symlink_to(suite)
    with pytest.raises(ValueError, match="软链接"):
        load_suite(suite)
    material.unlink()
    material.hardlink_to(suite)
    with pytest.raises(ValueError, match="泄漏"):
        load_suite(suite)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("deadline", "Loan"),
        ("limit = 7", "limit = 3.2"),
        ("rules/candidate.md", "rules/baseline.md"),
        ("baseline =", "base ="),
        ('id = "loan"', 'id = "../unsafe"'),
        ("limit = 7", ""),
    ],
)
def test_invalid_suite(suite: Path, before: str, after: str) -> None:
    suite.write_text(suite.read_text().replace(before, after))
    with pytest.raises(ValueError):
        load_suite(suite)
