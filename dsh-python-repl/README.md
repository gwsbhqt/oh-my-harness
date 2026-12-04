中文 | [English](README.en.md)

# dsh-python-repl

[← 返回首页](../README.md) · [设计取舍：Python 数据留在本地](../docs/design/python-data-locality.md)

> 让 DeepSeek Harness（DSH）的 `run_code` 运行在持久 Python 内核之上：变量、函数和工具回执跨格保留，大块中间数据留在内存里算完，只把精简结论送进对话上下文。

传统的工具调用循环或无状态代码模式每步都要把原始结果重新塞进模型上下文。在 10,000 条日志的本地对比（[`benchmarks/results.json`](../benchmarks/results.json)）中，整段送回模型需要 `494,025` 估算 token，而在 Python 内核里筛完只回摘要仅需 `87` 估算 token（`-99.98%`）。在 DSH 三项 16 轮连续交付基准（[`round-002`](../benchmarks/python-repl/results/round-002/README.md)）中，同一模型从标准模式的 `42/48` 提升到 `48/48`，输出 token 从 `158K` 降到 `109K`（`-31%`），输入 token 从 `24.5M` 降到 `21.1M`（`-14%`）。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/python-loop-dark.svg">
  <img alt="传统工具调用循环与带快照恢复的持久 Python 内核对比" src="../docs/assets/python-loop-light.svg">
</picture>

## 两格示例：数据留在内核，对话只看证据

第一格收集或定义完整数据，赋值本身不刷屏，只在末尾表达式返回决策所需的最小证据：

```python
records = [
    {"item": "sample-a", "passed": True},
    {"item": "sample-b", "passed": False},
]
failed = [r for r in records if not r["passed"]]
{"total": len(records), "failed": len(failed)}
```

下一格直接复用 `failed` 与 `records`，无需重新读取或重放。对象较大时用 `await repl.preview(records)` 做有界预览，长输出在对话里只保留首尾并自动溢出落盘：

![同一份日志在内核筛选回看对比](../docs/assets/python-data-locality.gif)

![对话显示首尾，Python 变量和落盘全文仍可复核](../docs/assets/bounded-display.png)

## 核心能力

- **持久会话内核与顶层 `await`**：每个 DSH 会话拥有独立 Python 进程，预绑 `json`、`os`、`re`、`sys`、`time`、`asyncio`、`Path`、`Counter`、`defaultdict`、`timedelta`、`timezone`，变量和自定义函数跨代码格复用（顶层禁止 `return`，用末尾表达式或 `print` 输出）。
- **原子快照与跨重启恢复**：代码格成功结束后自动保存可序列化状态，内核或 DSH 重启后恢复变量并给出恢复报告；`save_copy` / `read_copy` / `list_copies` 在部分恢复保护旧快照期间另存当前活变量。文件句柄、连接、进程和运行中任务不会恢复成活资源，缺失情况会明确报告。
- **DSH 工具桥与快捷入口**：通过 `tools.<name>` 调用 DSH 全部工具，另有六个固定顶层异步快捷函数 `read`、`write`、`edit`、`bash`、`glob`、`grep`。每次调用仍受当前代码格的 DSH 权限与审批策略约束。
- **搜索与输出完整性核验**：`files = await glob("*.py")` 的 `files.paths` 保留原始路径字符串，`files.iter_paths()` 沿用搜索工作目录基准；`grep` 匹配项 `m` 提供 `m.location`、`m.lineNumber` 和 `m.line`。`await repl.require_complete(result)` 只在确认 Bash 命令成功结束且 stdout 未截断时返回全文。
- **可信 Python 技能与按需装包**：首个用户代码格前为已发现的技能准备 `pyproject.toml` 声明的依赖并挂载 `skills.<import_name>`；支持 `await repl.install("openpyxl")` 往内核 venv 装分析库（读取 `UV_CONFIG_FILE` 或用户 `uv.toml`，注意不要在配置里写死 `[pip].target`）。
- **内核页签、后台任务与子代理**：在 DSH 内核标签页查看活跃变量、执行历史、重启或清理内核；耗时 Python 工作使用 `await repl.background(work)`，多子代理聚合使用 `await repl.agent(...)`。

## 与 DSH 内置代码模式、Prime Agent 的区别

| 维度 | DSH 内置代码模式（PTC） | Prime Agent | `dsh-python-repl` |
|---|---|---|---|
| 形态 | DSH 内置能力 | 独立开源 AI 助手 | DSH 插件（`ptcRuntime`） |
| 代码语言 | TypeScript | Python | Python |
| 状态持久性 | 默认每次新开 Node 进程；可选进程内记忆，宿主重启清空 | 顶层变量跨格保留，支持快照恢复 | 同一会话跨格保留，重启从快照恢复可序列化状态 |
| 对话、审批与权限 | DSH | Prime 自身 | DSH |
| 工具与技能 | DSH 工具 | Prime 自有工具与 MCP | DSH 工具 + 可信 `skills.*`（如浏览器、桌面、远程技能） |

**上游复用边界**：只原封不动引入 Prime 运行时的 Python 内核 [`vendor/prime/`](vendor/prime/)（`rlm/repl.py` 及说明，来源与精确哈希记在 [PROVENANCE.md](vendor/PROVENANCE.md)），不引入 Prime 的对话循环和安装包。

**安装后会停用什么**：`cordis.patch.yml` 会关闭 DSH 自带的 TypeScript 后端（`ptc-runtime`）及依赖它的工作流条目（`workflow-ptc`、`tool-workflow` 及标准/创造模式里的对应声明），子代理编排改由 Python 代码格中的 `tools.subagent` 与 `repl.agent` 承担。

## 使用条件与安装

**仅支持并测试于 macOS**（进程组清理依赖 POSIX 信号）。需要启用 PTC 工具的 DSH（`0.2.2-rc.5` 走宿主 PTC 执行器；`0.2.3-alpha.3` 使用本插件提供的 Python 工具注册表）、Node.js `^22.19.0 || >=24.0.0`、pnpm、[uv](https://docs.astral.sh/uv/)，以及 Python `>=3.11`（默认由 `uv` 管理 **3.14**；当前 `dill` 快照依赖在 3.15 上无法完整序列化函数与类）。

保留仓库根目录的 `.git` 以及并列的 `dsh-python-repl/`、`tooling/`、`python-repl-core/`：

```sh
cd dsh-python-repl
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合并链接依赖与 bundle（按实际路径调整相对链接）：

```json
{
  "dependencies": {
    "dsh-python-repl": "link:../../path/to/oh-my-harness/dsh-python-repl"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-python-repl"]
    }
  }
}
```

用 DSH 所配的 pnpm 安装 profile 依赖并重启 DSH。bundle 已包含 `id: python-repl`，不要重复插入；如需覆盖配置，直接对 `id: python-repl` 添加补丁：

```yaml
- id: python-repl
  config:
    skillRoots:
      - "~/trusted-skills"
    skillRenames:
      old_reader: demo_reader
```

停用时禁用 `python-repl` 并重新启用 `ptc-runtime`（以及工作流条目）。升级源码副本只需在仓库根目录 `git pull --ff-only`，重跑 `pnpm --dir dsh-python-repl install --frozen-lockfile && pnpm --dir dsh-python-repl run check` 并重启 DSH。

## 配置

所有配置挂载在 `python-repl` 下，除 `skillRenames` 需编辑 profile 外，其余均可在插件设置卡片修改。绝大多数选项对**新建会话内核**生效；`maxCellTimeoutMs`、`residentTools` 与 `ptcCreativeMode` 按当前配置即时读取：

| 选项 | 默认值 | 说明 |
|---|---|---|
| `python` | `"3.14"` | `uv` 管理的版本号、宿主 `PATH` 命令名或解释器路径（展开 `~`）。 |
| `ptcCreativeMode` | `false` | 开启后将官方创造模式（`cordis`）实时改造成「PTC 创造模式」（只暴露 `run_code` 并补齐 `tool-office` / `tool-document`），关闭立即还原。 |
| `skillRoots` | `[]` | 可信 Python 技能目录（相对路径按宿主启动 cwd 解析）。 |
| `projectSkillRoots` | `[".agents/skills"]` | 相对最近仓库根或会话目录的项目技能目录；同名时优先于 `skillRoots`，设为 `[]` 关闭。 |
| `skillRenames` | `{}` | 旧导入名到当前导入名的映射，仅用于缺失名字时的提示建议。 |
| `residentTools` | 见下文 | 除六个快捷函数外，完整声明常驻系统提示的 DSH 工具。 |
| `maxFrameBytes` | `67108864` | 内核单帧通信字节上限，超限会停用该内核。 |
| `startupTimeoutMs` | `30000` | 握手与技能模块导入的总超时（毫秒）；依赖安装另行计时。 |
| `teardownGraceMs` | `5000` | 格结束清理的宿主宽限期（毫秒），超时强杀内核。 |
| `interruptGraceMs` | `5000` | 已取消格在下一格到来时仍未停止的宽限期（毫秒），超时强杀内核。 |
| `toolCallTimeoutMs` | `0` | 工具桥回复超时（毫秒）；`0` 跟随 DSH 工具与审批生命周期。 |
| `maxCellOutputTokens` | `8000` | 正常格输出展示预算（估算 token），超出全文存入 DSH 溢出存储；`0` 不限制。 |
| `maxErrorOutputTokens` | `2000` | 失败格捕获输出的展示预算（估算 token）；`0` 回退到 `maxCellOutputTokens`。 |
| `maxCellTimeoutMs` | `86400000` | 单格最长运行时间（毫秒，含工具与审批等待）；调用传入更小 `timeoutMs` 时取更小值。 |
| `cellWaitMs` | `5000` | 前台等待单条 `bash` 命令或任务的上限（毫秒），超时转后台；`0` 关闭上限（子代理会话至少等 10 分钟）。 |
| `archiveAfterCells` | `100` | 未固定变量连续多少格未使用后归档到磁盘（共享引用或同一 openpyxl 工作簿对象会暂缓归档）；`0` 关闭。 |
| `deleteAfterCells` | `200` | 变量连续多少格未使用后删除；`0` 关闭。 |
| `idleKernelMinutes` | `60` | 状态可完整保存的空闲内核在任务/线程/子进程结束后回收的分钟数；`0` 关闭。 |

默认 `residentTools` 为 `job_output`、`job_kill`、`ask_user_question`、`read_image`、`web_search`、`present`、`todo_write`、`interrupt_agent`、`update_goal`。

## `repl.*` 辅助函数与部分恢复保护

内核预绑 `repl` 对象提供以下常用能力：

- **内省与裁剪**：`repl.info()`、`repl.list(query=...)`、`repl.describe("name")`、`await repl.helpers("load")`、`await repl.preview(value)`、`await repl.size(value, details=True)`（对 `result.matches` 查大小才是返回条数）、`await repl.read_window(result)`、`await repl.restore_binding("glob")`。
- **包与生命周期**：`await repl.install("pkg")`、`await repl.keep("name")` / `unkeep` / `unarchive`、`await repl.restart()`、`await repl.background(work)`、`repl.progress(...)`、`await repl.agent(...)`。
- **完整性检查**：`await repl.require_complete(result)` 验证前台/已完成 Bash 命令的完整 stdout。

当上一次快照只部分恢复时，系统会暂停自动覆盖保存，避免新写变量冲掉磁盘上的旧快照。此时可用局部副本把当前活变量另存下来：

```python
receipt = await repl.save_copy("rows", "summary")
```

之后在同一会话用 `await repl.list_copies()` 查看副本编号，用 `copy = await repl.read_copy(receipt["copy_id"])` 读回（`copy.value("rows")` 取单个值，`copy["values"]` 含全部变量，`failed` 与 `skipped` 记录缺失项）。运行状态保存在 `$DSH_HOME/plugins/python-repl/` 下，迁移或备份请复制整个会话目录（含隐藏目录）。

## Python 技能

项目技能在会话首次启动内核时按工程根目录固定；切换到另一仓库时需在该目录新开会话。每个可信技能包含 `SKILL.md`（存在 `PYSKILL.md` 时优先作为 Python 说明）、`src/<import_name>/`（连字符转下划线）及可选 `pyproject.toml` 依赖清单。

在格内使用 `await skills.list()`、`await skills.describe("demo_reader")`，通过 `skills.demo_reader` 直接调用（不要写 `import skills.demo_reader` 或安装名为 `skills` 的包）。支持用 `await skills.ensure("demo_reader")` 重新校验依赖（`restart_required` 时执行 `await repl.restart()`）、`await skills.retry("demo_reader")` 重试导入，以及在修改技能源码后用 `await skills.reload("demo_reader")` 热重载（`skills.list()` 会把已修改的加载模块标为 `stale: True`）。

## 信任边界与取消语义

> [!WARNING]
> 这是运行在宿主机上的可信 Python 环境，**不是沙箱**。Python 代码与导入的技能模块可以直接读写本地文件、发起网络请求并启动进程；DSH 审批策略只约束通过 `tools` 发起的宿主工具调用。只配置你信任的 `skillRoots`，只启用可信项目下的 `projectSkillRoots`。

取消代码格会注入 `asyncio.CancelledError` 并尽量保留内核，但**不会撤销已经发生的外部副作用**；线程或脱离内核的进程可能继续运行。需要比内核活得更久的服务应交给 DSH 管理的后台任务，项目自身测试应通过项目自己的环境执行而非把项目依赖装进内核。

## 开发与基准

```sh
pnpm run check
pnpm run test:py
```

`check` 依次运行 TypeScript 检查、构建、TypeScript 测试与 Python 单元测试。同题对照与两轮追问复盘入口见 [两轮评测说明](scripts/benchmark.md#两轮追问)。

代码按 [LICENSE](LICENSE) 的 MIT 许可发布；未修改的 Prime 文件遵循 [vendor/prime/LICENSE](vendor/prime/LICENSE)。
