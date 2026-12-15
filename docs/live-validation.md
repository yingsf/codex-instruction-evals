# 真实 CLI 验证与发布前核对

只使用虚构信息。普通 pytest 使用进程夹具，不会自动发起模型请求。运行本节的 live 命令会消耗额度。所有路径从工具仓库根目录解析。输出目录必须尚未存在。

## 校准、交叉检查与复算

固定模型和推理强度。下面用同一题做两批实验，每批 3 次。隔离批次示例显式复用文件登录态。使用进程级 API Key 时去掉 `--link-login`。

```bash
uv run instruction-evals check suites/calibration/suite.toml --with-control
uv run instruction-evals run suites/calibration/suite.toml \
  --model "${CODEX_MODEL:?请设置 CODEX_MODEL}" --effort low \
  --with-control --environment isolated --link-login --out runs/isolated
uv run instruction-evals run suites/calibration/suite.toml \
  --model "${CODEX_MODEL:?请设置 CODEX_MODEL}" --effort low \
  --with-control --environment standard --out runs/standard
uv run instruction-evals replay suites/calibration/suite.toml \
  --from-run runs/isolated --out runs/replayed
cmp runs/isolated/results.jsonl runs/replayed/results.jsonl
```

两批的题目、规则、模型和推理设置应相同。每个线程只应有一个完成回合。检查每次最终消息、输出文件和独立预期是否一致。确认报告的输入及缓存字段与原始完成事件逐一对应。若任一组调用了计量工具或答错，不能将其视作纯输入开销对照。C 的起点会受 CLI 版本、环境与模型影响，不能预置统一的基准数。

## 校验指令来源

1. 在本机受控目录建立独立小题集，给两份项目规则各写入一个独立生成的随机串。另在共享材料之外建立一份全局 Markdown，用第三个随机串作为全局标签。将预期结果保存在执行工作区之外。
2. 题目只要求填写项目标签、全局标签，未提供的字段填 `NONE`，禁止读文件和调用工具。固定评分标准为第一份项目标签及空全局标签。题目和输出 Schema 均不出现标签内容。
3. 使用 `--environment isolated` 执行两组，再在同样条件下添加 `--global-rules <全局文件.md>`。验证仅全局字段从空变为指定值，项目字段继续跟随组别。交换两份规则时，评分标准保持原样，项目标签必须随规则互换。
4. 这些对照有意制造错误答案。不要单独以退出码 1 判断工具有缺陷，要逐项对照原始输出及 `failed_fields`。任何退出码 2 或非预期工具调用都需要核对。
5. 测试 `personal` 时优先使用受控的临时用户配置。分别在全局文件和个人配置中设置不同的虚构事实，再让两组读取同一份临时材料。只核对声明的三个字段和工具事件，不记录认证信息。不要把实际个人设置放入题集。

## 升级检查

先复算已有的完整批次，再在临时文件夹中对记录副本和材料做破坏性测试。输入不一致、错放 A/B 回执、环境指纹变化、事件截断时都不应产生有效的成功结论。只保留经过检查的源码和合成题集。原始结果目录与受控题集应在发布包之外。
