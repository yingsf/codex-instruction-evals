"""检查安装、模板和本地 Codex 命令能力，不发送任务或输出凭据"""

import platform
import re
import subprocess
import tempfile
from importlib.metadata import version
from pathlib import Path

from .environment import Mode, Profile
from .runner import codex_version
from .starter import TEMPLATES, template_files

_REQUIRED = {
    "--ephemeral",
    "--sandbox",
    "--skip-git-repo-check",
    "--json",
    "--model",
    "-c",
    "--output-schema",
    "--output-last-message",
}


def _probe(binary: str, args: list[str], work: Path, env: dict[str, str]) -> bytes:
    """只运行本地查询，屏蔽子进程的错误细节和登录状态正文"""
    result = subprocess.run(
        [binary, *args],
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if args[0] == "exec" else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
        check=True,
    )
    return result.stdout or b""


def _check_options(help_text: bytes, mode: Mode) -> None:
    """核对完整参数名，避免前缀相同的选项被误判为可用"""
    options = set(re.findall(r"(?<![\w-])--?[\w-]+", help_text.decode(errors="replace")))
    required = _REQUIRED if mode == "personal" else _REQUIRED | {"--ignore-user-config"}
    missing = sorted(required - options)
    if missing:
        raise ValueError(f"请更新 Codex CLI，exec 缺少参数 {' '.join(missing)}")
    print(f"[通过] codex exec 支持 {mode} 模式所需参数")


def _check_cli(profile: Profile) -> None:
    """在与实际执行相同的配置环境中检查参数和本地认证来源"""
    binary, cli = codex_version()
    release = re.search(r"\b\d+\.\d+\.\d+(?:-[\w.-]+)?", cli)
    print(f"[通过] Codex CLI {release.group() if release else '可执行'}")
    with tempfile.TemporaryDirectory(prefix="eval-doctor-") as temporary:
        work = Path(temporary)
        with profile.process_environment(work) as env:
            _check_options(_probe(binary, ["exec", "--help"], work, env), profile.mode)
            if env.get("CODEX_API_KEY", "").strip():
                print("[通过] 已提供 CODEX_API_KEY，未验证密钥有效性")
                return
            try:
                _probe(binary, ["login", "status"], work, env)
            except subprocess.CalledProcessError as exc:
                raise ValueError("未确认登录状态，请运行 codex login 后重试") from exc
            print("[通过] codex login status 已确认本地登录状态")


def diagnose(offline: bool, mode: Mode | None, login_link: bool, global_rules: Path | None) -> None:
    """逐层检查本地安装和指定运行模式

    Args:
        offline: 只检查安装和模板，不启动 Codex 或读取用户配置。
        mode: 与 run 相同的环境选择，省略时使用标准环境。
        login_link: 在隔离环境中使用已有文件登录态。
        global_rules: 隔离模式下显式指定的全局规则。

    Raises:
        ValueError: 模板、模式、命令能力或认证条件不满足要求。
        OSError: 无法读取模板、创建临时环境或启动 Codex。
    """
    if offline and (mode or login_link or global_rules):
        raise ValueError("--offline 不能与真实评测的环境选项同时使用")
    print(
        f"instruction-evals {version('codex-instruction-evals')} · "
        f"Python {platform.python_version()} · {platform.system()}"
    )
    for name in TEMPLATES:
        template_files(name)
    print(f"[通过] 内置题集 {'、'.join(TEMPLATES)} 可用，可离线执行 init、check 和 replay")
    if offline:
        return
    if platform.system() not in {"Darwin", "Linux"}:
        raise ValueError("真实评测需要 macOS 或 Linux")
    profile = Profile.prepare(mode or "standard", login_link, global_rules)
    try:
        _check_cli(profile)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Codex CLI 检查超时，请检查 codex --version 和登录状态") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError("Codex CLI 无法报告版本或参数，请检查安装") from exc
    print("本地诊断完成，未调用模型。模型权限、网络和额度仍需实际运行确认。")
