"""对照实验命令行入口，区分清单预检、实际调用和离线复算"""

import argparse
import json
import shlex
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from .doctor import diagnose
from .environment import Profile
from .report import Manifest, write_report
from .runner import Settings, codex_version, read_trial, run_trial
from .scoring import Trial
from .starter import TEMPLATES, create_suite
from .suite import Arm, Case, Snapshot, digest, load_suite


def _positive(value: str) -> int:
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("请提供正整数")
    return result


def _parser() -> argparse.ArgumentParser:
    """只有 run 子命令发起模型请求"""
    parser = argparse.ArgumentParser(prog="instruction-evals", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('codex-instruction-evals')}"
    )
    commands = parser.add_subparsers(dest="action", required=True)
    doctor = commands.add_parser("doctor", help="检查安装、内置模板和 Codex CLI，不调用模型")
    doctor.add_argument("--offline", action="store_true", help="仅检查本地安装和模板，不启动 Codex")
    init = commands.add_parser("init", help="在新目录创建独立题集，不覆盖已有文件")
    init.add_argument("directory", type=Path, help="尚不存在的题集目录")
    init.add_argument(
        "--template", choices=TEMPLATES, default="example", help="默认创建 example 题集"
    )
    check = commands.add_parser("check", help="校验输入并打印计划，不调用模型")
    run = commands.add_parser("run", help="逐题执行真实 A/B 对照，会消耗模型额度")
    replay = commands.add_parser("replay", help="用原始事件与答案离线复算，不调用模型")
    for sub in (check, run, replay):
        sub.add_argument("suite", type=Path, help="评测 TOML 文件")
    for sub in (check, run):
        sub.add_argument("--repeats", default=1, type=_positive, help="每题每组执行次数")
        sub.add_argument("--with-control", action="store_true", help="每题增设无项目规则的 C 组")
    for sub in (run, doctor):
        sub.add_argument(
            "--environment",
            choices=("standard", "personal", "isolated"),
            help="standard 跳过用户配置（默认），personal 使用本机配置，isolated 使用临时用户目录",
        )
        sub.add_argument(
            "--link-login", action="store_true", help="隔离模式显式临时链接已有文件登录态"
        )
        sub.add_argument("--global-rules", type=Path, help="隔离模式中受控加载的全局 Markdown 规则")
    run.set_defaults(environment="standard")
    for sub in (run, replay):
        sub.add_argument("--out", required=True, type=Path, help="尚不存在的输出目录")
    run.add_argument("--model", required=True, help="当前账户可用的 Codex 模型标识")
    run.add_argument("--effort", default="medium", help="推理强度，默认 medium")
    run.add_argument("--timeout", type=_positive, default=180, help="单次执行的秒数上限")
    replay.add_argument("--from-run", required=True, type=Path, help="含原始记录的运行目录")
    return parser


def _schedule(
    snapshot: Snapshot, repeats: int, with_control: bool
) -> Iterator[tuple[Case, int, Arm]]:
    """按题目和轮次交替首发组，使同一题在相邻轮次交换执行顺序"""
    arms: tuple[Arm, ...] = ("A", "B", "C") if with_control else ("A", "B")
    for index in range(repeats):
        for offset, case in enumerate(snapshot.suite.cases):
            start = (index + offset) % len(arms)
            order = arms[start:] + arms[:start]
            for arm in order:
                yield case, index + 1, arm


def _prepare(
    args: argparse.Namespace, snapshot: Snapshot
) -> tuple[Manifest, str | None, Profile | None]:
    """校验复算环境或冻结真实执行所需参数"""
    if args.action == "replay":
        manifest = Manifest.model_validate_json((args.from_run / "manifest.json").read_bytes())
        if manifest.hashes != snapshot.hashes or manifest.name != snapshot.suite.name:
            raise ValueError("清单、规则或材料与运行快照不一致，无法配对复算")
        return manifest, None, None
    settings = Settings(
        model=args.model, effort=args.effort, repeats=args.repeats, timeout=args.timeout
    )
    profile = Profile.prepare(args.environment, args.link_login, args.global_rules)
    binary, cli = codex_version()
    return (
        Manifest(
            version=2,
            environment=profile.fingerprint(),
            with_control=args.with_control,
            name=snapshot.suite.name,
            started_utc=datetime.now(UTC).isoformat(),
            evaluator=version("codex-instruction-evals"),
            codex=cli,
            settings=settings,
            hashes=snapshot.hashes,
        ),
        binary,
        profile,
    )


def _verify_or_save(
    root: Path,
    manifest: Manifest,
    trials: list[Trial],
    replay: bool,
) -> None:
    """将回执与具体组别、题目和实验条件绑定，复算时拒绝错置的记录"""
    index = root / "checksums.json"
    hashes = {"manifest": digest(manifest.serialized().encode())}
    for trial in trials:
        key = f"{trial.repeat}-{trial.case}-{trial.arm}"
        hashes[key] = digest(trial.receipt.model_dump_json().encode())
    if replay:
        if hashes != json.loads(index.read_bytes()):
            raise ValueError("回执与实验索引不匹配")
    else:
        index.write_text(json.dumps(hashes, indent=2), encoding="utf-8")


def _check_environment(profile: Profile, manifest: Manifest) -> None:
    """检查运行前后的关键文件指纹，发现漂移时保留证据并中止比较"""
    if profile.fingerprint() != manifest.environment:
        raise ValueError("运行环境发生变化，已停止比较。请固定环境后重新执行")


def _experiment(args: argparse.Namespace, snapshot: Snapshot) -> int:
    """逐项保存证据，输出目录只创建一次，避免混入其他轮次的数据"""
    manifest, binary, profile = _prepare(args, snapshot)
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    (out / ".gitignore").write_text("*\n", encoding="utf-8")
    (out / "manifest.json").write_text(manifest.serialized(indent=2), encoding="utf-8")
    settings = manifest.settings
    trials = []
    for case, repeat, arm in _schedule(snapshot, settings.repeats, manifest.with_control):
        relative = Path("raw") / f"{repeat}-{case.id}-{arm}"
        if binary is None or profile is None:
            trial = read_trial(args.from_run / relative, case, repeat, arm)
        else:
            _check_environment(profile, manifest)
            trial = run_trial(
                binary, settings, snapshot, out / relative, case, repeat, arm, profile
            )
            _check_environment(profile, manifest)
        trials.append(trial)
        print(f"{repeat} {case.id} {arm} {trial.score.status}", flush=True)
    root = args.from_run if binary is None else out
    _verify_or_save(root, manifest, trials, binary is None)
    code = write_report(out, manifest, trials, binary is None)
    print(out / "report.md")
    return code


def main(argv: list[str] | None = None) -> int:
    """校验清单、启动实验或离线复算

    Args:
        argv: 不含程序名的命令行参数，缺省时解析进程参数。

    Returns:
        通过返回 0，存在错误答案返回 1，配置或执行异常返回 2，中断返回 130。

    Raises:
        SystemExit: 请求帮助或命令行参数不合法。
    """
    args = _parser().parse_args(argv)
    try:
        if args.action == "doctor":
            diagnose(args.offline, args.environment, args.link_login, args.global_rules)
            return 0
        if args.action == "init":
            manifest = create_suite(args.directory, args.template)
            print(f"已创建并校验 {manifest}，未调用模型")
            print(f"下一步可运行 instruction-evals check {shlex.quote(str(manifest))}")
            return 0
        snapshot = load_suite(args.suite)
        if args.action == "check":
            cases = len(snapshot.suite.cases)
            groups = 3 if args.with_control else 2
            count = cases * args.repeats * groups
            print(
                f"{snapshot.suite.name} · {cases} 题 × {groups} 组 × {args.repeats} 轮 = {count} 次"
            )
            print(f"共享材料 {len(snapshot.files)} 份，预检完成，未调用模型")
            return 0
        return _experiment(args, snapshot)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"{args.action} 失败 {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已中断，保留已完成记录", file=sys.stderr)
        return 130
