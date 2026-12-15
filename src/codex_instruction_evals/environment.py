"""控制 CLI 配置来源，记录环境指纹，不把个人路径和规则正文写入运行清单"""

import os
import platform
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

from .suite import Contract, digest

type Mode = Literal["standard", "personal", "isolated"]

_PROFILE = "CODEX_HOME"
_LOGIN_FILE = "auth.json"
_GLOBAL = "AGENTS.md"
# 仅继承命令查找、终端、网络与证书设置，避免带入项目和会话环境。
_PASSTHROUGH = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "TMPDIR",
    "USER",
    "LOGNAME",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


class Environment(Contract):
    """记录实际选用的用户配置来源及其摘要，不包含认证值"""

    mode: Mode
    auth: Literal["ambient", "login-link", "api-key"]
    system: str
    machine: str
    python: str
    global_source: str | None
    global_sha256: str | None
    config_sha256: str | None
    evaluator_sha256: str


def _implementation_hash() -> str:
    """区分包版本相同但源码不同的本地构建"""
    files = sorted(Path(__file__).parent.glob("*.py"))
    entries = [f"{p.name}={digest(p.read_bytes())}" for p in files]
    return digest("\n".join(entries).encode())


def _codex_home() -> Path:
    value = os.environ.get(_PROFILE)
    return Path(value).resolve() if value else Path.home() / ".codex"


def _global_rule(home: Path) -> tuple[str | None, str | None]:
    """按覆盖文件优先级取首份非空用户指令"""
    for name in ("AGENTS.override.md", _GLOBAL):
        path = home / name
        if path.is_file() and (raw := path.read_bytes()).strip():
            return name, digest(raw)
    return None, None


@dataclass(frozen=True)
class Profile:
    """管理单批次的配置选择和可选全局规则快照，临时目录按单次进程分配"""

    mode: Mode
    login_link: bool
    global_text: bytes | None = field(repr=False)
    home: Path = field(repr=False)

    @classmethod
    def prepare(cls, mode: Mode, login_link: bool, global_rules: Path | None) -> Self:
        """在启动客户端前校验配置组合与认证渠道，不读取登录文件的内容"""
        if mode != "isolated" and (login_link or global_rules is not None):
            raise ValueError("--link-login 和 --global-rules 只能与 isolated 配合使用")
        home = _codex_home()
        data = None
        if global_rules is not None:
            if global_rules.suffix.lower() != ".md" or not global_rules.is_file():
                raise ValueError("显式全局规则必须是 Markdown 文件")
            data = global_rules.read_bytes()
            if not data.decode().strip():
                raise ValueError("显式全局规则不能为空")
        if login_link and not (home / _LOGIN_FILE).is_file():
            raise ValueError(
                "没有可链接的本机 Codex 文件登录态。请检查 codex login status，"
                "仅使用钥匙串时可去掉 --link-login 并为本次执行提供 CODEX_API_KEY"
            )
        if (
            mode == "isolated"
            and not login_link
            and not os.environ.get("CODEX_API_KEY", "").strip()
        ):
            raise ValueError("isolated 需显式使用 --link-login 或为子进程提供 CODEX_API_KEY")
        return cls(mode, login_link, data, home)

    def fingerprint(self) -> Environment:
        """仅对当前模式采用的配置做摘要，隔离组不采集宿主规则"""
        source, sha, config = None, None, None
        auth: Literal["ambient", "login-link", "api-key"] = "ambient"
        if self.mode == "isolated":
            auth = "login-link" if self.login_link else "api-key"
            if self.global_text is not None:
                source, sha = "explicit", digest(self.global_text)
        else:
            source, sha = _global_rule(self.home)
            path = self.home / "config.toml"
            if self.mode == "personal" and path.is_file():
                config = digest(path.read_bytes())
        return Environment(
            mode=self.mode,
            auth=auth,
            system=platform.system(),
            machine=platform.machine(),
            python=platform.python_version(),
            global_source=source,
            global_sha256=sha,
            config_sha256=config,
            evaluator_sha256=_implementation_hash(),
        )

    @contextmanager
    def process_environment(self, work: Path) -> Iterator[dict[str, str]]:
        """准备进程环境，隔离模式的登录链接与临时目录均在进程退出后移除

        Args:
            work: 已创建的独立工作目录。

        Yields:
            只用于本次子进程的环境变量映射，调用方不得持久化。
        """
        if self.mode != "isolated":
            yield {**os.environ, _PROFILE: str(self.home), "PWD": str(work)}
            return
        with tempfile.TemporaryDirectory(prefix="eval-home-") as home:
            root = Path(home) / ".codex"
            root.mkdir(mode=0o700)
            env = {k: os.environ[k] for k in _PASSTHROUGH if k in os.environ}
            env.update(HOME=home, CODEX_HOME=str(root), PWD=str(work))
            if self.login_link:
                (root / _LOGIN_FILE).symlink_to(self.home / _LOGIN_FILE)
            else:
                env["CODEX_API_KEY"] = os.environ["CODEX_API_KEY"]
            if self.global_text is not None:
                (root / _GLOBAL).write_bytes(self.global_text)
            yield env
