# dsh-python-repl 架构与实现细节

本文档收纳从 `AGENTS.md` 拆出的运行时设计、边界契约与历史实现细节，按需查阅。日常约束见 [AGENTS.md](../AGENTS.md)，公开说明见 [README.md](../README.md)。

## 分层架构与模式改造

- **渐进披露**：六个核心工具（`read` / `write` / `edit` / `bash` / `glob` / `grep`）完整签名常驻顶层；其余 DSH 工具在 `tools.*` 仅列摘要，按需 `await tools.describe("name")`；可信 Python 技能经 `src/skill-discovery.ts` 静态扫描发现，摘要进系统提示，正文在调用 `skills.describe` 时按选定文件（优先 `PYSKILL.md`，否则 `SKILL.md`）读取，且工具桥会在宿主 `skill` 调用成功后按目录匹配替换为选定文件。
- **设置模型（0.1.7 volatile）**：`Config` 全字段标 `volatile`，设置页卡片在 `src/client/settings.tsx` 半自注册；修改仅作用于新内核。
- **PTC 创造模式（`ptcCreativeMode`）**：`src/ptc-creator.ts`（复用 `preset-workflow.ts` 的 `remount`/`ownOrInherited`）在开启时将内置 `cordis` 模式改造为只暴露 `run_code` 并补齐文档工具，关闭时精确还原；网页标题由 `src/client/rename.ts` 随配置包住 locale `translate`。
- **工作流关闭**：官方 `dsh-workflow-ptc` 依赖 TypeScript 运行时，已在 `cordis.patch.yml` 及 `src/preset-workflow.ts` 中摘除，子代理编排统一走 Python 代码格。

## 会话隔离、工作目录与生命周期

- **会话与工作目录**：每个会话独立内核，无调用身份直接拒绝；每格开跑前对齐宿主 `workingDirectory`（切不进去则本格失败），格内 `os.chdir` 保持到下次宿主目录变化。
- **持久函数与权限边界**：格结束/失败/取消会立即撤销该格的 DSH 工具桥权限（不影响 Python 自身）；格内建的未结束 `asyncio` 任务无法继续调 DSH 工具，其输出攒至下格 `[background output (unattributed)]`（上限 64 KiB）。持久函数每次调用动态解析当前格有效绑定，不捕获建函数时的上下文。
- **取消与进程组**：中断后等待 1 秒即返回，内核与变量保留；若下格到来时仍未停下且超过 `interruptGraceMs` 则强杀换内核并从快照恢复。内核自成进程组，未显式 `start_new_session=True` 的子进程随内核销毁（SIGTERM → 1s → SIGKILL）。
- **闲置回收（`idleKernelMinutes`）**：每 5 分钟巡检 `ReplSession.reclaimIfIdle`，仅在无排队/启动/面板操作、无 `repl.background`、无活着的 `asyncio` 任务、无非守护线程与子进程时，先保存快照并确认无遗漏变量再回收内核。

## 工具执行、输出预算与报错提示

- **bash 并行化（`src/bash-jobs.ts`）**：因宿主 `bash` 标记独占，本插件将格内前台 `bash` 改走 `run_in_background` + `jobs.wait` 还原为前台返回形状，使 `asyncio.gather(bash(...), ...)` 真正并行；超 `cellWaitMs` 返回 `promoted` 收据并交还给通知合并器 `JobNotices`。`repl.require_complete(r)` 仅在通道输出连续无缺口时返回全文。
- **子代理等待例外（`src/subagent.ts`）**：子代理（`origin: 'subagent'` 或 `delegationDepth > 0`）在收件箱空且回合结束时即被 DSH 释放且不发完成通知，因此内核注入 `DSH_PYTHON_REPL_SUBAGENT=1`，将等待上限提高到 `SUBAGENT_WAIT_MS`（10 分钟），并把提示替换为格内 `await`。
- **后台长计算与原生编排**：
  - `repl.background(work)`（`python/background.py`、`src/background-tools.ts`）：立刻结束当前格并在 `ctx.jobs` 登记 `kind: 'python'`，经 `@deepseek-ai/dsh-tools/pipeline` 保留原格授权工具集（含审批与沙箱），通过 `repl.progress` 写进度栏与任务输出，格后图片最多随通知附带 8 张。
  - `repl.agent(prompt, schema=, ...)`（`python/agents.py`、`src/agent-runs.ts`）：经 `startActivation({ provider: 'spawn', delivery: 'caller' })` 派发并等待子代理完成，受树级 `maxActiveSubagents`（默认 8）上限约束。
- **输出截断与错误诊断**：超 `maxCellOutputTokens` 时全文交 `spillStore`，内核 `python/output_notes.py` 汇报 `_` 状态；`python/cell_errors.py` 折叠内部堆栈、保留用户代码 `<cell-N>` 栈帧，并对读/改路径相近匹配、行号越界、`__missing__` 键名与语法树表达式误用给出直接修正提示。`python/detours.py` 与 `python/habits.py` 的阈值与规则变更需同步用 `scripts/habits/` 跑 `evaluate.py exact` 验证。

## 快照、生命周期与内核面板

- **快照与恢复**：成功格结束 1.5 秒后及重启/关闭前保存快照至 `$DSH_HOME/plugins/python-repl/state/<hash>/kernel-state.{dill,json}`；内部注入代码用 `__import__(...)` 避免污染 `__main__`；`python/snapshot_refs.py` 使模块和 `skills` 绑定按引用重导入；单下划线 `_x` 在二进制头映射后恢复原名。压缩结束（`compaction/end`）时向内核提取名字清单并经 `listUnfinished` 附带未结束任务/子代理名至下次压缩。
- **变量去留（`python/lifecycle.py`）**：按模型代码格计数（忽略时间），默认 100 格未用归档至 `archive/`（访问时自动取回）、200 格删除，`repl.keep` 钉住豁免。
- **内核标签页与安全**：`/dsh-python-repl/control` 仅接受同源 POST，有格运行中拒绝控制操作；`src/cell-log.ts` 保留最近 200 格/20 代源码与返回预览（不含变量值）；预览只读内建类型与原始字段，限时 150ms 跳读快照头统计大小，绝不触发用户 `repr` 或动态属性。

## 上游兼容与产物隔离

- `vendor/prime/` 与 `python/compat/` 共同构成 PEP 420 命名空间包 `rlm`（两边均禁止放 `__init__.py`），`PYTHONPATH` 顺序 `vendor/prime` → `python/compat` → `python`。
- `src/kernel-sources.ts` 启动时按内容哈希将 `python/` 与 `vendor/` 复制到 `$DSH_HOME/plugins/python-repl/kernel-sources/<hash>/`（保留当前及最近两份），确保运行中内核不受源码树改动影响。
- 内核使用 `$DSH_HOME/plugins/python-repl/kernel-venv/<py-minor>` 专用 venv（Python >= 3.11，默认 3.14 以配合 `dill` 快照）；集成测试统一使用 `test/fixtures/test-kernel.ts` 缓存的测试 venv。
