# 在新环境安装和迁移

本指南适用于包含 `doctor` 和 `init` 的版本。早期的 v0.1.0 未提供这两个命令。需要 macOS 或 Linux、Python 3.12 及以上版本。先[安装 uv](https://docs.astral.sh/uv/getting-started/installation/)，首次安装需要访问依赖源。

## 选择一种安装方式

**已有源码。** 在包含 `pyproject.toml` 和 `uv.lock` 的目录中执行。uv 会按需下载 Python 并创建独立的虚拟环境。

```bash
uv sync --locked --python 3.12
uv run --locked instruction-evals --version
uv run --locked instruction-evals doctor --offline
```

**只有 Wheel。** 将下载的 Wheel 路径设置为 `WHEEL`，安装一次。按 uv 的提示确保工具目录在 PATH 中。这里使用的 Wheel 随包提供了两套模板，在任意目录都可以使用。下文的源码命令在此安装方式下去掉 `uv run --locked` 即可。

```bash
uv tool install --python 3.12 "${WHEEL:?请指定本地 Wheel 文件路径}"
instruction-evals --version
instruction-evals doctor --offline
```

`doctor --offline` 显示工具、Python 和系统版本，并用正式评测清单的解析器检查两套模板。它不启动 Codex 或读取个人配置。若要同时禁止 uv 联网，在已完成同步的环境中使用 `uv run --locked --offline instruction-evals doctor --offline`。

## 创建第一份题集

```bash
uv run --locked instruction-evals init local/my-suite
uv run --locked instruction-evals check local/my-suite/suite.toml
uv run --locked instruction-evals init local/calibration --template calibration
uv run --locked instruction-evals check local/calibration/suite.toml --with-control
```

| 模板 | 默认内容 | 预检结果 |
| --- | --- | --- |
| `example`（默认） | 两份阅读规则、三份材料、两道可核对答案的问题 | 2 题 × 2 组，共 4 次 |
| `calibration` | 一道无需工具的题和两份长度不同的规则 | 加上 `--with-control` 后共 3 次 |

目录可以在仓库外。已有文件、目录或同名软链接都会阻止创建。新目录内的 `.gitignore` 默认忽略整个题集，使用个人数据时请另行做好备份。模板名称及内容保持原样，开始自定义前先编辑 `suite.toml` 的 `name`。材料路径相对于清单所在目录，运行时只提供显式列出的文件。

## 诊断真实评测环境

确认终端可以运行 [Codex CLI](https://learn.chatgpt.com/docs/codex/cli)。按下表选择与 `run` 相同的参数。除离线模式外，诊断会查询 `codex --version`、`codex exec --help`，在未提供 API 密钥的情况下还会查询 `codex login status`。工具不打印登录状态正文或凭据，不提交题目。

| 想检查什么 | 传给 `instruction-evals` 的命令 |
| --- | --- |
| 当前环境，跳过个人配置文件 | `doctor` |
| 带当前个人配置的环境 | `doctor --environment personal` |
| 隔离环境，显式复用本机文件登录态 | `doctor --environment isolated --link-login` |
| 隔离环境，仅为本次进程提供 `CODEX_API_KEY` | `doctor --environment isolated` |

对指定的全局指令做实验时，给隔离模式的诊断和执行命令同时加上 `--global-rules 文件.md`。离线检查与真实环境参数互斥。诊断成功会返回 0，失败返回 2。

| 遇到的问题 | 处理方式 |
| --- | --- |
| 没有 `doctor` 或 `init` | 用 `instruction-evals --version` 或 `uv run --locked instruction-evals --version` 核对所用安装，确保选中包含这两个命令的版本 |
| 找不到 codex 或缺少参数 | 检查终端的 PATH、`codex --version` 和 `codex exec --help`，按需更新 CLI |
| 本机未登录 | 运行 `codex login`，然后用 `codex login status` 确认 |
| 已登录但无法使用 `--link-login` | [登录态可能保存在系统钥匙串](https://learn.chatgpt.com/docs/auth)。可在可信配置下使用 `personal`，或继续隔离并移除 `--link-login`，仅为评测进程提供 [`CODEX_API_KEY`](https://learn.chatgpt.com/docs/non-interactive-mode) |
| 内置模板丢失或校验失败 | 核对源码目录下的 `suites/` 是否完整，或重新安装对应版本的完整 Wheel |

## 自选的在线校准

下面的 `run` 会消耗额度，发送 3 次任务。先设置 `CODEX_MODEL` 为账号可用且支持所选推理强度的模型 ID。此处使用文件登录态，其他认证渠道请按上表调整。每次运行选择新的输出目录。

```bash
uv run --locked instruction-evals doctor --environment isolated --link-login
uv run --locked instruction-evals run local/calibration/suite.toml \
  --model "${CODEX_MODEL:?请设置可用的模型 ID}" --effort low \
  --environment isolated --link-login --with-control --out runs/first
```

查看 `runs/first/report.md`。三组应答出 42。只有结果正确、用量齐全且无计量工具调用时才比较三组的输入差额。诊断无法预先确认网络、服务端权限或额度。详见[评测方法](method.md)。

## 从旧机器复算

从可信渠道带来原版题集（清单、规则、全部材料）和完整原始运行目录（含 `manifest.json`、`checksums.json` 和 `raw/`）。仅有 Markdown 报告不足以复算。若使用未经改动的内置题集，可用相同版本的模板恢复。无需迁移虚拟环境或登录文件。

下例假设原始记录放在 `runs/first`，原版题集位于 `local/calibration`。完成依赖安装后，复算无需 Codex 和网络。

```bash
uv run --locked --offline instruction-evals replay local/calibration/suite.toml \
  --from-run runs/first --out runs/replayed
cmp runs/first/results.jsonl runs/replayed/results.jsonl
```

`cmp` 无输出且返回 0 表示两份评分明细逐字节相同。重新调用模型时，请另行记录运行环境、CLI 版本与模型设置。模型输出仍可能波动。
