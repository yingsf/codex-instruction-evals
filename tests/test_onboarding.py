"""验证无模型调用的新机诊断、模板初始化和失败处理"""

import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from unittest.mock import Mock

import pytest

from codex_instruction_evals import doctor, starter
from codex_instruction_evals.cli import main
from codex_instruction_evals.suite import load_suite

_TEMPLATES = Path(__file__).resolve().parents[1] / "suites"
_KEY = "CODEX_API_KEY"
_LINK = ["--environment", "isolated", "--link-login"]
_OPTIONS = (
    "--model --output-schema --output-last-message --skip-git-repo-check --ephemeral "
    "--json --sandbox -c, --config --ignore-user-config"
)


@pytest.fixture
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离测试用的用户目录、命令查找路径和登录态"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "profile"))
    monkeypatch.delenv(_KEY, raising=False)
    return tmp_path


@pytest.fixture
def probe(clean: Path) -> Path:
    """仅记录查询类型，模拟版本、帮助输出和本地登录状态"""
    cli = clean / "codex"
    cli.write_text(
        f"#!{sys.executable}\n"
        """import json, os, sys
from pathlib import Path
root = Path(__file__).parent
args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])
with (root / "calls").open("a") as log:
    print(json.dumps(args), file=log)
print("private-output", file=sys.stderr)
if args == ["--version"]:
    print("codex-cli 1.2.3 private-output")
elif args == ["exec", "--help"]:
    print((root / "options").read_text())
elif args == ["login", "status"]:
    print("private-output")
    if (root / "linked").exists():
        assert home != root / "profile"
        assert (home / "auth.json").is_symlink()
        assert (home / "AGENTS.md").read_text() == "selected rule"
        assert "CODEX_API_KEY" not in os.environ
        (root / "temporary").write_text(str(home))
    sys.exit(0 if (home / "auth.json").is_file() else 1)
else:
    sys.exit(9)
"""
    )
    cli.chmod(0o700)
    (clean / "options").write_text(_OPTIONS)
    (clean / "profile").mkdir()
    return clean


def _calls(root: Path) -> list[list[str]]:
    """保留调用顺序以检查诊断过程不会执行任务"""
    return [json.loads(line) for line in (root / "calls").read_text().splitlines()]


def test_offline_and_version(probe: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as ex:
        main(["--version"])
    assert ex.value.code == 0
    assert version("codex-instruction-evals") in capsys.readouterr().out
    assert main(["doctor", "--offline"]) == 0
    assert "离线" in capsys.readouterr().out
    assert main(["doctor", "--offline", *_LINK]) == 2
    assert not (probe / "calls").exists()


def test_missing_cli_is_not_an_offline_failure(
    clean: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["doctor"]) == 2
    result = capsys.readouterr()
    assert "离线" in result.out
    assert "PATH" in result.err
    assert main(["doctor", "--offline"]) == 0
    assert not list(clean.iterdir())


def test_default_diagnosis_and_login_failure(
    probe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["doctor"]) == 2
    failure = capsys.readouterr()
    assert "codex login" in failure.err
    assert "private-output" not in failure.out + failure.err
    (probe / "profile" / "auth.json").touch()
    assert main(["doctor"]) == 0
    success = capsys.readouterr()
    assert "1.2.3" in success.out
    assert "standard" in success.out
    assert "private-output" not in success.out + success.err
    assert _calls(probe) == [["--version"], ["exec", "--help"], ["login", "status"]] * 2


def test_cli_capability_by_mode(probe: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (probe / "profile" / "auth.json").touch()
    options = probe / "options"
    options.write_text(_OPTIONS.replace("--ignore-user-config", "--ignore-user-config-file"))
    assert main(["doctor"]) == 2
    assert "--ignore-user-config" in capsys.readouterr().err
    assert main(["doctor", "--environment", "personal"]) == 0
    options.write_text(_OPTIONS.replace("--output-schema", ""))
    assert main(["doctor", "--environment", "personal"]) == 2
    assert "--output-schema" in capsys.readouterr().err


def test_isolated_login_rules_and_cleanup(probe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert main(["doctor", *_LINK]) == 2
    (probe / "profile" / "auth.json").touch()
    (probe / "linked").touch()
    monkeypatch.setenv(_KEY, "ignored")
    assert main(["doctor", *_LINK, "--global-rules", "missing.md"]) == 2
    assert not (probe / "calls").exists()
    (probe / "global.md").write_text("selected rule")
    assert main(["doctor", *_LINK, "--global-rules", "global.md"]) == 0
    assert not Path((probe / "temporary").read_text()).exists()
    assert (probe / "profile" / "auth.json").is_file()
    assert not (probe / "profile" / "AGENTS.md").exists()


def test_api_channel(
    probe: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["doctor", "--environment", "isolated"]
    monkeypatch.setenv(_KEY, " ")
    assert main(args) == 2
    monkeypatch.setenv(_KEY, "private-value")
    assert main(args) == 0
    output = capsys.readouterr()
    assert _KEY in output.out
    assert "private-value" not in output.out + output.err
    assert _calls(probe) == [["--version"], ["exec", "--help"]]


def test_timeout(
    clean: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    failure = subprocess.TimeoutExpired("codex", 15)
    monkeypatch.setattr(doctor, "codex_version", Mock(side_effect=failure))
    assert main(["doctor"]) == 2
    assert "超时" in capsys.readouterr().err


@pytest.mark.parametrize("template", starter.TEMPLATES)
def test_init_from_unrelated_directory(clean: Path, template: str) -> None:
    target = Path("我的题集") / "sample case"
    source = _TEMPLATES / template / "suite.toml"
    expected = load_suite(source)
    # 工作目录内即使存在同名模板也不能影响内置模板。
    (clean / "suites" / template).mkdir(parents=True)
    (clean / "suites" / template / "suite.toml").write_text("unrelated")
    assert main(["init", str(target), "--template", template]) == 0
    manifest = target / "suite.toml"
    assert load_suite(manifest).hashes == expected.hashes
    assert main(["check", str(manifest)]) == 0
    assert target.stat().st_mode & 0o077 == 0
    assert (target / ".gitignore").read_text() == "*\n"
    manifest.write_text("my edits")
    assert main(["init", str(target)]) == 2
    assert manifest.read_text() == "my edits"
    assert load_suite(source).hashes == expected.hashes


def test_default_template_and_existing_targets(clean: Path) -> None:
    target = clean / "suite"
    assert main(["init", str(target)]) == 0
    assert (
        load_suite(target / "suite.toml").hashes
        == load_suite(_TEMPLATES / "example/suite.toml").hashes
    )
    directory = clean / "existing"
    directory.mkdir()
    link = clean / "link"
    link.symlink_to(directory)
    for path in (directory, link, target / "suite.toml"):
        assert main(["init", str(path)]) == 2
    assert not list(directory.iterdir())
    assert link.is_symlink()


def test_faulty_template(clean: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(starter, "_template_root", lambda: clean)
    assert main(["doctor", "--offline"]) == 2
    assert main(["init", "sample"]) == 2
    assert not (clean / "sample").exists()


def test_write_failure_cleans_new_files(clean: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"rules/one.md": b"rule", "suite.toml": b"invalid TOML"}
    monkeypatch.setattr(starter, "template_files", lambda template: files)
    assert main(["init", "sample"]) == 2
    assert not (clean / "sample").exists()
