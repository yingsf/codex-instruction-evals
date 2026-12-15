"""本地进程夹具，仅在测试目录中模拟命令行协议"""

import json
import os
import sys
import time
from pathlib import Path


def main() -> None:
    """验证调用约束，用独立的合成数据模拟响应、失败和超时"""
    args = sys.argv[1:]
    if args == ["--version"]:
        print("simulated-cli")
        return
    assert args[0] == "exec" and args[-1] == "-"
    mode = os.environ.get("TEST_BEHAVIOR", "normal")
    assert all(flag in args for flag in ("--json", "--ephemeral"))
    assert ("--ignore-user-config" in args) == (mode != "personal")
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert sys.stdin.read() == "返回材料中的数字"
    assert not Path("previous").exists()
    assert {p.name for p in Path.cwd().iterdir()} in ({"AGENTS.md", "data.txt"}, {"data.txt"})
    schema = Path(args[args.index("--output-schema") + 1])
    assert "12345" not in schema.read_text()
    assert json.loads(schema.read_text())["properties"] == {"value": {"type": "integer"}}
    arm = Path("AGENTS.md").read_text() if Path("AGENTS.md").exists() else "C"
    if mode == "drift":
        (Path(os.environ["CODEX_HOME"]) / "AGENTS.md").write_text("fixture drift")
    if arm == "B" and mode == "timeout":
        time.sleep(15)
    if arm == "B" and mode == "error":
        sys.exit(7)
    data = int(Path("data.txt").read_text())
    if (arm == "B" and mode == "fail") or (arm == "C" and mode == "control_fail"):
        data += 1
    output = Path(args[args.index("--output-last-message") + 1])
    output.write_text(json.dumps({"value": data}))
    print(json.dumps({"type": "turn.started"}))
    if arm == "C" and mode == "tool":
        print(json.dumps({"type": "item.completed", "item": {"type": "command_execution"}}))
    print(
        json.dumps(
            {"type": "turn.completed", "usage": {"input_tokens": {"A": 100, "B": 60, "C": 55}[arm]}}
        )
    )


if __name__ == "__main__":
    main()
