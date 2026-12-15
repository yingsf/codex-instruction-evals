"""校验评测定义并冻结规则、试题和工作区文件"""

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

type Arm = Literal["A", "B", "C"]
type Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
type Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type Answer = str | int | bool


class Contract(BaseModel):
    """拒绝未声明字段以及字符串与数值间的隐式转换"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Case(Contract):
    """约定单题输出字段及留在评测端的期望值"""

    id: Identifier
    prompt: Text
    expected: dict[Identifier, Answer] = Field(min_length=1)

    def schema_text(self) -> str:
        """只向执行端提供字段名与类型，不携带分值或参考答案"""
        types = {str: "string", int: "integer", bool: "boolean"}
        fields = {k: {"type": types[type(v)]} for k, v in self.expected.items()}
        return json.dumps(
            {
                "type": "object",
                "properties": fields,
                "required": list(fields),
                "additionalProperties": False,
            }
        )


class Suite(Contract):
    """一份配对实验共用的问题与输入清单，文件路径相对清单目录"""

    version: Literal[1]
    name: Identifier
    baseline: Text
    candidate: Text
    files: list[Text] = Field(default_factory=list)
    cases: list[Case] = Field(min_length=1)


def digest(data: bytes) -> str:
    """计算原始字节的 SHA-256 指纹"""
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    """冻结后的输入使同一批执行不受源文件后续变化影响"""

    suite: Suite
    rules: dict[Arm, bytes]
    files: dict[str, bytes]
    hashes: dict[str, str]

    def materialize(self, target: Path, arm: Arm) -> None:
        """在新目录中写入共享文件，C 组不提供项目指令"""
        target.mkdir(mode=0o700)
        if arm != "C":
            (target / "AGENTS.md").write_bytes(self.rules[arm])
        for name, data in self.files.items():
            dest = target / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as handle:
                handle.write(data)


def _source(root: Path, name: str) -> Path:
    """限定来源为清单目录下无软链接的普通文件"""
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != name:
        raise ValueError(f"输入必须为规范相对路径 {name}")
    path = root
    for part in relative.parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"输入路径含软链接 {name}")
    if not path.is_file():
        raise ValueError(f"输入文件不可用 {name}")
    return path


def _shared_files(manifest: Path, suite: Suite, blocked: list[Path]) -> dict[str, bytes]:
    """仅复制显式列出的材料，排除规则、答案和客户端配置"""
    files: dict[str, bytes] = {}
    seen: set[str] = set()
    for name in suite.files:
        path = _source(manifest.parent, name)
        parts = {part.casefold() for part in Path(name).parts}
        if parts & {"agents.md", "agents.override.md", ".git", ".codex", ".agents"}:
            raise ValueError(f"共享输入不能包含指令或执行配置 {name}")
        if name.casefold() in seen or any(path.samefile(p) for p in blocked):
            raise ValueError(f"共享输入重复或泄漏规则与答案 {name}")
        seen.add(name.casefold())
        files[name] = path.read_bytes()
    return files


def load_suite(path: Path) -> Snapshot:
    """在启动任何实验前统一校验题号、两组规则和材料

    Args:
        path: UTF-8 编码的 TOML 评测清单。

    Returns:
        包含文件内容和输入指纹的内存快照。

    Raises:
        ValueError: 配置无效、存在重复标识或输入冲突。
        OSError: 清单或材料读取失败。
    """
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    suite = Suite.model_validate(tomllib.loads(raw.decode()))
    if len({c.id.casefold() for c in suite.cases}) != len(suite.cases):
        raise ValueError("题号重复")
    sources = [_source(path.parent, n) for n in (suite.baseline, suite.candidate)]
    rules: dict[Arm, bytes] = {"A": sources[0].read_bytes(), "B": sources[1].read_bytes()}
    if any(p.samefile(path) for p in sources) or not all(
        b.decode().strip() for b in rules.values()
    ):
        raise ValueError("规则必须使用独立的非空文本文件")
    if rules["A"] == rules["B"]:
        raise ValueError("两组规则完全相同")
    files = _shared_files(path, suite, [path, *sources])
    hashes = {"suite": digest(raw), "A": digest(rules["A"]), "B": digest(rules["B"])}
    hashes.update({f"files/{k}": digest(v) for k, v in files.items()})
    return Snapshot(suite, rules, files, hashes)
