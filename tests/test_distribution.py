"""构建含有额外文件的临时工程，验证两种发行包只包含声明的模板"""

import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from codex_instruction_evals.starter import TEMPLATES, template_files


def test_template_distribution(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    package = "codex_instruction_evals"
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copyfile(root / name, tmp_path / name)
    module = tmp_path / "src" / package
    module.mkdir(parents=True)
    for source in (root / "src" / package).glob("*.py"):
        shutil.copyfile(source, module / source.name)

    expected = {}
    for template in TEMPLATES:
        for name, data in template_files(template).items():
            relative = f"{template}/{name}"
            expected[relative] = data
            path = tmp_path / "suites" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    for extra in (
        "suites/private/suite.toml",
        "suites/example/docs/unused.md",
        "local/suite.toml",
        "runs/answer.json",
    ):
        path = tmp_path / extra
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("unlisted")

    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-t", "sdist"],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
    dist = tmp_path / "dist"
    with zipfile.ZipFile(next(dist.glob("*.whl"))) as wheel:
        contents = {name for name in wheel.namelist() if ".dist-info/" not in name}
        assert contents == {
            *(f"{package}/{p.name}" for p in module.glob("*.py")),
            *(f"{package}/templates/{name}" for name in expected),
        }
        for name, data in expected.items():
            assert wheel.read(f"{package}/templates/{name}") == data

    with tarfile.open(next(dist.glob("*.tar.gz"))) as archive:
        paths = {entry.name.split("/", 1)[1] for entry in archive if entry.isfile()}
        inputs = {path for path in paths if path.startswith(("suites/", "local/", "runs/"))}
        assert inputs == {f"suites/{name}" for name in expected}
