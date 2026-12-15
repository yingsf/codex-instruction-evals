# codex-instruction-evals

用同一组只读问题比较两份 Codex 项目规则。先找出候选规则下答错的题，再看两组都答对时的 Token 和耗时变化。

适合有唯一可核对答案的文档查证、参数推算和跨章节判断。当前版本只执行只读任务，按结构化字段精确评分。自由文本质量、改码、部署和真实服务操作不在评分范围内。

## 新机器快速开始

使用 macOS 或 Linux，在源码根目录执行下列命令。先[安装 uv](https://docs.astral.sh/uv/getting-started/installation/)，首次同步需要下载 Python 3.12 和依赖。以下步骤不需要 Codex CLI 或登录态，不发送模型请求。

```bash
uv sync --locked --python 3.12
uv run --locked instruction-evals doctor --offline
uv run --locked instruction-evals init local/my-suite
uv run --locked instruction-evals check local/my-suite/suite.toml --repeats 3
```

默认模板使用虚构的图书馆规则。预检应显示 2 题 × 2 组 × 3 轮，共 12 次计划执行。`init` 只接受新目录。再次预检直接运行 `check`，无需重新创建。

准备真实运行时，先[安装 Codex CLI](https://learn.chatgpt.com/docs/codex/cli)。使用 ChatGPT 账户时在新机器执行 `codex login`。按计划使用的环境运行诊断，以下示例复用文件登录态。

```bash
uv run --locked instruction-evals doctor --environment isolated --link-login
```

诊断只检查本地命令、必需参数和认证来源，不验证模型权限、网络或剩余额度。只执行 `doctor` 时按默认的 `standard` 环境检查。详见[独立安装、换机复算与故障排查](docs/getting-started.md)。

## 选择执行环境

| `run --environment` | 使用场景 | 载入的个人设置 |
| --- | --- | --- |
| `standard`（默认） | 与历史 A/B 运行保持一致 | 使用原用户目录，忽略 `config.toml`，仍可能加载全局指令 |
| `isolated` | 单独评估项目规则 | 每次建立独立的临时 HOME 和 CODEX_HOME，默认不带全局规则 |
| `personal` | 检查指定个人配置下的实际行为 | 允许读取当前用户配置及全局指令，运行前核对供应商、工具和钩子 |

三种模式均使用新的临时工作目录、独立 CLI 进程和只读沙箱。隔离模式只隔开配置来源，宿主文件系统与网络仍受 CLI 和操作系统控制。请仅运行可信题集。

## 执行一次真实对照

先检查 [评测清单](suites/example/suite.toml)、[基线](suites/example/rules/baseline.md) 和 [候选](suites/example/rules/candidate.md)。确认本机已登录的 Codex CLI 支持所用参数，并将 `CODEX_MODEL` 设置为当前账户可用的模型 ID。以下命令会将任务和读取的材料发送给模型，消耗额度。默认每题每组各执行一次，本例共 4 次。

```bash
uv run instruction-evals run suites/example/suite.toml \
  --model "${CODEX_MODEL:?请先设置 CODEX_MODEL}" --effort medium \
  --timeout 180 --out runs/library
```

打开 `runs/library/report.md` 查看结果。每次输出必须使用新目录，重复运行可指定 `--repeats 3`。设置单次超时时间时，要包括 CLI 启动和工具调用。执行失败会记录并继续下一项，可按 Ctrl+C 停止余下任务。

## 测量额外输入开销

[校准题集](suites/calibration/suite.toml)使用一个不需要工具的固定问题。加上 `--with-control` 后，同一题由 A、B 和不写入项目规则的 C 组各执行一次。预检不调用模型，随后一条 `run` 会发起 3 次任务。

```bash
uv run instruction-evals check suites/calibration/suite.toml --with-control
uv run instruction-evals run suites/calibration/suite.toml \
  --model "${CODEX_MODEL:?请先设置 CODEX_MODEL}" --effort low \
  --environment isolated --link-login --with-control --out runs/calibration
```

`--link-login` 显式允许 CLI 在私有临时目录中通过符号链接使用已有的文件登录态。链接在子进程结束后移除。仅使用系统钥匙串时不一定有文件登录态。也可省略该参数，向评测进程提供 `CODEX_API_KEY`。请勿将凭据写入题集或仓库。

在隔离模式下加 `--global-rules <文件.md>` 可以引入一份受控全局规则。比较两次实验时，保持其他设置相同，用不同输出目录保留证据。参阅[环境与指标说明](docs/method.md)。

## 复算与核对

```bash
uv run instruction-evals replay suites/example/suite.toml \
  --from-run runs/library --out runs/library-replay
```

复算直接读取原始记录，重新校验输入和回执，再评分。它不会调用 Codex，也不依赖已有的汇总分数。清单、材料、规则或关键记录变动时，复算会拒绝输出有效报告。请保留原始输入版本，输出目录中仅保存它们的指纹。

| 退出码 | 含义 |
| --- | --- |
| 0 | 诊断、初始化或预检通过，或 A、B 全部答对且没有运行错误 |
| 1 | A 或 B 有答案未通过，且无执行异常 |
| 2 | 诊断、初始化、输入、环境漂移、复算或执行异常，包括 C 组执行错误 |
| 130 | 用户中断 |

## 自定义评测

编辑 `init` 生成的 `local/my-suite/`。在 `rules/baseline.md` 和 `rules/candidate.md` 分别填写当前规则与候选规则，在 `docs/` 放入两组共享的材料。在 `suite.toml` 设置名称、文件列表、问题和标准答案。先用 `check` 核对题数和轮次，再将 `run` 的清单路径换成 `local/my-suite/suite.toml`。字段约束、执行隔离、指标定义和异常处理见[评测方法](docs/method.md)。

原始事件、错误流和回答可能包含被读取的内容。本仓库忽略 `runs/`、`local/` 和 JSONL 文件。每个输出目录另带忽略文件。业务资料、答案、原始记录和凭据应放在受控位置，分享报告前检查其内容。

## 开发检查

```bash
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy src tests
uv run pytest -q
```

真实 CLI 调用、标签对照与旧数据回归见[发布前验证](docs/live-validation.md)。

[MIT License](LICENSE)
