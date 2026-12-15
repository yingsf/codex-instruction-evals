"""从随包分发的公开样例创建可独立校验的本地题集"""

from contextlib import ExitStack
from pathlib import Path

from .suite import load_suite

TEMPLATES = ("example", "calibration")
_MANIFEST = "suite.toml"


def _template_root() -> Path:
    """源码安装和 Wheel 共用一份模板，不从调用方的工作目录查找"""
    package = Path(__file__).resolve().parent
    if package.parent.name == "src":
        return package.parent.parent / "suites"
    return package / "templates"


def template_files(template: str) -> dict[str, bytes]:
    """只提取通过清单校验的规则与材料，保留原始字节以便复算"""
    if template not in TEMPLATES:
        raise ValueError("未知题集模板")
    manifest = _template_root() / template / _MANIFEST
    snapshot = load_suite(manifest)
    return {
        _MANIFEST: manifest.read_bytes(),
        snapshot.suite.baseline: snapshot.rules["A"],
        snapshot.suite.candidate: snapshot.rules["B"],
        **snapshot.files,
    }


def create_suite(directory: Path, template: str) -> Path:
    """在新建的私有目录中写入题集，失败时仅撤回本次创建的内容

    Args:
        directory: 尚不存在的目标目录，可以位于仓库外。
        template: 内置模板名称。

    Returns:
        经预检的题集清单路径。

    Raises:
        ValueError: 目标已存在、模板未知或清单无效。
        OSError: 读取模板或写入文件失败。
    """
    files = template_files(template)
    manifest = directory / _MANIFEST
    with ExitStack() as rollback:
        try:
            directory.mkdir(mode=0o700, parents=True)
        except FileExistsError as exc:
            raise ValueError(f"目标已存在，未覆盖 {directory}。请指定新目录") from exc
        rollback.callback(directory.rmdir)
        for name, content in {".gitignore": b"*\n", **files}.items():
            folder = directory
            for part in Path(name).parts[:-1]:
                folder /= part
                if not folder.exists():
                    folder.mkdir()
                    rollback.callback(folder.rmdir)
            path = directory / name
            with path.open("xb") as handle:
                rollback.callback(path.unlink)
                handle.write(content)
        load_suite(manifest)
        rollback.pop_all()
    return manifest
