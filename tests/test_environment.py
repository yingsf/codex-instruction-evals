"""核对用户规则来源、临时配置生命周期与环境指纹"""

import json
from pathlib import Path

import pytest

from codex_instruction_evals.environment import Profile
from codex_instruction_evals.suite import digest

HOME_VAR = "CODEX_HOME"
KEY_VAR = "CODEX_API_KEY"
RULE = "AGENTS.md"
LOGIN = "auth.json"


@pytest.fixture
def profile_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """所有个人配置均来自临时目录中的自包含样本"""
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv(HOME_VAR, str(home))
    monkeypatch.delenv(KEY_VAR, raising=False)
    (home / RULE).write_text("ordinary")
    (home / "config.toml").write_text("model = 'fixture'")
    return home


def test_standard_and_personal_track_only_relevant_settings(profile_home: Path) -> None:
    standard = Profile.prepare("standard", False, None)
    personal = Profile.prepare("personal", False, None)
    before = standard.fingerprint()
    assert before.global_sha256 == digest(b"ordinary")
    assert before.config_sha256 is None
    assert personal.fingerprint().config_sha256 == digest(
        (profile_home / "config.toml").read_bytes()
    )
    (profile_home / "config.toml").write_text("model = 'different'")
    assert before == standard.fingerprint()
    override = profile_home / "AGENTS.override.md"
    override.write_text("  ")
    assert before == standard.fingerprint()
    override.write_text("preferred")
    assert before != standard.fingerprint()
    assert standard.fingerprint().global_sha256 == digest(b"preferred")


def test_isolated_drops_host_state_and_cleans_up(
    profile_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(KEY_VAR, "fake-value")
    monkeypatch.setenv("UNRELATED_HOST_VARIABLE", "unrelated")
    cfg = Profile.prepare("isolated", False, None)
    before = cfg.fingerprint()
    assert before.global_sha256 is None
    (profile_home / RULE).write_text("different host")
    assert cfg.fingerprint() == before
    homes = set()
    for _ in range(2):
        with cfg.process_environment(tmp_path) as env:
            path = Path(env[HOME_VAR])
            homes.add(path)
            assert path.parent == Path(env["HOME"])
            assert not list(path.iterdir())
            assert "UNRELATED_HOST_VARIABLE" not in env
            assert env[KEY_VAR] == "fake-value"
            assert (path.stat().st_mode & 0o077) == 0
        assert not path.parent.exists()
    assert len(homes) == 2


def test_controlled_profile_exception_cleanup(
    profile_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = tmp_path / "rule.md"
    reference.write_text("test rule")
    login = profile_home / LOGIN
    login.write_text("local test value")
    monkeypatch.setenv(KEY_VAR, "unused")
    profile = Profile.prepare("isolated", True, reference)
    reference.write_text("later")
    with profile.process_environment(tmp_path) as env:
        path = Path(env[HOME_VAR])
        assert (path / LOGIN).is_symlink()
        assert (path / LOGIN).resolve() == login
        assert KEY_VAR not in env
        assert (path / RULE).read_text() == "test rule"
    assert not path.parent.exists()

    def interrupt() -> None:
        with profile.process_environment(tmp_path) as context:
            paths.append(Path(context[HOME_VAR]))
            raise RuntimeError("interrupted")

    paths: list[Path] = []
    with pytest.raises(RuntimeError, match="interrupted"):
        interrupt()
    assert not paths[0].parent.exists()
    assert login.read_text() == "local test value"
    record = profile.fingerprint().model_dump_json()
    assert json.loads(record)["global_sha256"] == digest(b"test rule")
    for hidden in ("test rule", "local test value", str(profile_home)):
        assert hidden not in record


def test_no_implicit_profile_fallback(profile_home: Path) -> None:
    with pytest.raises(ValueError, match=KEY_VAR):
        Profile.prepare("isolated", False, None)
    with pytest.raises(ValueError, match="登录态"):
        Profile.prepare("isolated", True, None)
    with pytest.raises(ValueError, match="isolated"):
        Profile.prepare("personal", True, None)
    with pytest.raises(ValueError, match="isolated"):
        Profile.prepare("standard", False, profile_home / RULE)
    with pytest.raises(ValueError, match="Markdown"):
        Profile.prepare("isolated", False, profile_home / "config.toml")
