中文 | [English](README.en.md)

# dsh-python-repl

[← 返回首页](../README.md#由哪几块组成) · [教程](../docs/dsh-python-repl.md)

**一句话：** 让助手写 Python 来做事。一次可以调用很多工具，大块数据留在程序里，只把算好的结论放进对话。

给 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 使用的 Python 代码执行插件。每个会话都有一个持续运行的 Python 进程，多次调用可以接着用前面的变量。它把 `run_code` 原来的 TypeScript 程序化工具调用（PTC）运行环境换成 Python。


## 实际效果

下面都是真实录屏，用的是虚构数据和本地示例网页，没有登录任何账号。

**同一份日志，两种回法。** 左边把 1 万条日志整段交给模型；右边在 Python 里先算好，只回结论。

![完整虚构日志的终端录像与 DSH 内核筛选回看的对比](../docs/assets/python-data-locality.gif)

**长输出只显示首尾。** 一次打印 6000 行时，对话里只显示开头和结尾，完整内容仍留在 Python 里。

![对话显示首尾，Python 变量和落盘全文仍可复核](../docs/assets/bounded-display.png)

## 能做什么

- 直接使用顶层 `await`，显示表达式的结果。变量和函数可以跨代码格复用。
- 把能保存的状态写成命名空间快照。Python 内核或 DSH 重启后可以恢复。文件、连接、进程和正在运行的任务不能恢复成原来的活资源；缺了什么会明确报告。
- 通过 `tools` 调用 DSH 工具。`read`、`write`、`edit`、`bash`、`glob`、`grep` 也有固定的快捷入口。每次工具调用都使用当前代码格的 DSH 权限。
- `files = await glob("*.py")` 返回的 `files.paths` 保留原始路径字符串。要取文件名可写 `[p.name for p in files.iter_paths()]`。这批 `Path` 沿用回执里的相对或绝对路径，打开相对路径时使用原工作目录。`grep` 的每条匹配 `m` 都可用 `m.location` 打印文件和行号，`m.lineNumber` 是数字行号，`m.line` 是匹配的正文。
- 第一个用户代码格运行前，内核为选中的可信 Python 技能准备声明的依赖，再导入可用技能。某个技能准备失败时，其他技能照常使用。
- 安装 Python 库时沿用个人的 `uv.toml`，也可用 `UV_CONFIG_FILE` 指定软件源配置。若选中的配置里有 `[pip].target`，请另选只指定软件源的配置，库、命令和数据都会装进内核环境。
- 在内核标签页查看名字，明确控制当前会话的 Python 内核。输出显示有上限，但可以取回完整文本。需要后台执行的 Python 工作可用 `repl.background`。

## 和 DSH 自带的代码模式、Prime Agent 有什么不同

想看为什么选这条路线，可以跟着同一份数据跑两格代码。[设计取舍与实测](../docs/design/python-data-locality.md)

这三样东西做的是同一类事：让模型写一段代码，在代码里调工具。不同在于代码用什么语言写、跑完以后东西还在不在、由谁来管。

- **DSH 自带的代码模式**，官方叫 PTC（程序化工具调用）。模型写一段 TypeScript，在里面调工具。默认每次都开一个新的 Node 进程，跑完就关，上一次算出来的东西下一次拿不到。DSH 也能开「保留内存」的模式，但 DSH 一重启就没了。
- **[Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent)** 是 Prime Intellect 开源的一个独立 AI 助手。它的核心设计是给模型一个一直开着的 Python 环境，变量能存成快照，重启后接回来。读文件、跑命令、开子代理都在这个 Python 环境里写代码完成，还能接 MCP 服务。但它是一个完整的助手，有自己的对话循环，没法直接装进 DSH。
- **dsh-python-repl** 把 Prime 的那个 Python 内核拿过来，装进 DSH，换掉自带的 TypeScript 代码模式。对话怎么跑、工具要不要审批、子代理怎么开，都还是 DSH 说了算。Prime 只贡献「一直开着的 Python 环境」这一块。

| | DSH 自带代码模式 | Prime Agent | dsh-python-repl |
| --- | --- | --- | --- |
| 是什么 | DSH 内置功能 | 独立的 AI 助手 | DSH 插件 |
| 模型写什么 | TypeScript | Python | Python |
| 上一步的变量，下一步还在吗 | 默认每次新开进程。可选择按 Agent 保留顶层变量，宿主重启时清空 | 顶层变量跨次保留，可保存的值能从快照恢复 | 同一会话的下一格可继续用，重启后从快照恢复可保存的值 |
| 对话、权限、审批归谁管 | DSH | Prime 自己 | DSH |
| 能调哪些工具 | DSH 的工具 | Prime 自己的文件、命令、子代理和 MCP 连接，都在 Python 里调用 | DSH 的工具，再加上可信的 Python 技能，比如本仓库的浏览器、桌面、远程三个工具 |

**从 Prime 拿了什么。** 只拿了 Prime 运行时里的 Python 内核，也就是 `rlm/repl.py` 和它的说明文件。两个文件原样放在 [`vendor/prime/`](vendor/prime/)，一个字节没改，来源和哈希记在 [PROVENANCE.md](vendor/PROVENANCE.md)。Prime 的对话循环、工具和安装包都没装。

**为什么复用上游内核。** 持久执行和快照恢复已经由 Prime 核心提供。复用它可以把维护重点放在 DSH 工具授权、取消、后台任务、恢复报告和技能集成上。上游原件保留不改；兼容代码单独放置，并通过来源哈希与集成测试检查边界。

**装上以后会关掉什么。** 组合包会关掉 DSH 自带的 TypeScript 代码模式，以及依赖它的工作流功能，标准模式和创造模式里对应的条目也一起关掉。想在 Python 里同时派几个子代理，用 `repl.agent`。

## 使用条件和支持平台

目前**只在 macOS 上支持并测试过**。其他平台尚未验证。运行环境使用 POSIX 进程组和信号来清理内核。

- DeepSeek Harness 已启用 PTC 工具。0.2.2-rc.5 使用宿主的 PTC 执行器，0.2.3-alpha.3 的 PTC 模式使用本插件提供的 Python 工具注册表。
- Node.js `^22.19.0 || >=24.0.0`、pnpm 和 [uv](https://docs.astral.sh/uv/)。
- Python `>=3.11`，默认使用 uv 管理的 **3.14**。当前固定的快照依赖在 Python 3.15 上无法完整保存函数和类。

首次启动内核时可能下载对应的 Python，并把依赖装进专用虚拟环境。后续启动时，解释器和依赖清单一致就会复用。

## 从本仓库安装

用 Git 克隆 oh-my-harness，然后在仓库根目录运行下面的命令。保留根目录的 `.git`，以及并列的 `dsh-python-repl/`、`tooling/` 和 `python-repl-core/`。构建脚本通过 `.git` 定位仓库，用 `tooling/` 生成构建清单，并把 `python-repl-core/` 中的共享内核代码打进插件。

```sh
cd dsh-python-repl
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH 的 profile 配置里添加本地链接依赖，并登记组合包。下面的相对路径需要按你的源码位置调整：

```json
{
  "dependencies": {
    "dsh-python-repl": "link:../../plugins/dsh-python-repl"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-python-repl"]
    }
  }
}
```

把这些条目合进现有 profile，不要整份替换。使用 DSH 安装所配的 pnpm 安装 profile 依赖，再重启 DSH。不要再插入一条 `python-repl`：组合包已经提供了。覆盖选项时使用现有的加载条目 id：

```yaml
- id: python-repl
  config:
    skillRoots:
      - "~/trusted-skills"
    skillRenames:
      old_reader: demo_reader
```

移除时禁用 `python-repl`，重新启用 `ptc-runtime`。如果还需要 TypeScript 工作流，也要重新启用宿主的工作流条目。

## 升级已有源码副本

在完整仓库副本拉取需要的版本，再重跑锁定依赖安装和组件检查：

```sh
git pull --ff-only
pnpm --dir dsh-python-repl install --frozen-lockfile
pnpm --dir dsh-python-repl run check
```

继续使用原 profile 的本地链接。若改过它的依赖清单，先安装 profile 依赖。通过宿主启动检查后重启 DSH，在新会话用两格验证变量复用。若要恢复旧会话的数据，须事先启用快照并成功保存需要的变量。Prime 内核随仓库锁定到具体提交。[更新记录](../CHANGELOG.md)

## 配置

选项放在 `python-repl` 加载条目下。插件设置卡片提供下表中的选项，但 `skillRenames` 需要在 profile 中编辑。大多数改动只影响**新建的会话内核**；已有内核保留原解释器、导入内容和状态。`maxCellTimeoutMs` 每次调用时读取；`residentTools` 决定哪些工具的完整说明常驻在提示中。

| 选项 | 默认值 | 含义 |
| --- | --- | --- |
| `python` | `"3.14"` | uv 管理的版本号、宿主 PATH 上的命令名，或解释器路径。会展开 `~`。 |
| `ptcCreativeMode` | `false` | 把 DSH 自带的创造模式（内置 id `cordis`）改造成 PTC 创造模式：从 PTC 模式现取工具呈现条目，模型只看到 `run_code`，并补上 PTC 有、创造模式没有的通用工具（rc.5 使用 `tool-office`，alpha.3 使用 `tool-document`）；同时把网页上这个模式的名字和介绍换成「PTC 创造模式」。关闭时创造模式保持官方样子。这是对官方模式的运行时改写，和按工作区选默认模式互不相干。 |
| `skillRoots` | `[]` | 可信 Python 技能目录。相对路径以宿主启动目录为准。 |
| `projectSkillRoots` | `[".agents/skills"]` | 相对于最近仓库根目录的技能目录；不在仓库中时，相对于会话目录。同名时项目技能优先于配置中的技能。设为 `[]` 可关闭项目技能发现。 |
| `skillRenames` | `{}` | 旧导入名到当前导入名的对应关系，只用于缺失名字时的建议。不创建别名，也只建议可用技能。 |
| `residentTools` | 见下文 | 除六个固定快捷工具外，完整调用说明也常驻的 DSH 工具。其他工具只显示摘要，需要时再查详细说明。 |
| `maxFrameBytes` | `67108864` | 内核通信中单帧的最大大小。超限会停用该内核。 |
| `startupTimeoutMs` | `30000` | 握手和技能模块导入共用的等待上限。准备声明的依赖另行计时。 |
| `teardownGraceMs` | `5000` | 宿主等待代码格结束清理的时间上限。 |
| `interruptGraceMs` | `5000` | 已取消的代码格在下一格到来时仍未停止，可再等多久；超过就结束内核。 |
| `toolCallTimeoutMs` | `0` | 可选的工具桥回复等待上限。零表示跟随 DSH 工具的生命周期，包括等待用户。 |
| `maxCellOutputTokens` | `8000` | 每格输出的估算展示额度。超出部分的全文存入 DSH 溢出存储；零表示不限制。 |
| `maxCellTimeoutMs` | `86400000` | 单格最长执行时间，包含工具和审批等待。调用时传入更小的 `timeoutMs`，以更小值为准。 |
| `cellWaitMs` | `5000` | 前台等待 Bash 命令或任务的最长时间，之后转后台继续。零表示关闭这个上限。子代理会话至少等 10 分钟：子代理一结束这一轮，DSH 就停掉它的后台任务，也不发通知，所以它要在格里等到结果。 |
| `archiveAfterCells` | `100` | 未固定的名字连续多少格没使用后归档。直接引用同一对象或经内建容器共享对象的名字会暂缓归档。同属一本普通 openpyxl 工作簿的多个名字（工作簿、工作表或单元格）也会暂缓归档。再次使用已归档的名字会自动恢复。零表示不归档。 |
| `deleteAfterCells` | `200` | 名字连续多少格没使用后删除。零表示不删除。 |
| `idleKernelMinutes` | `60` | 状态可完整恢复后，内核须等任务、线程和子程序结束才回收。直接子程序另建进程组仍会阻止回收。通过 `start_new_session=True` 分离的程序由调用方管理。零表示关闭回收。 |

`ptcCreativeMode` 默认关闭。只有把它设为 `true` 时才把官方创造模式改造成 PTC 创造模式（工具呈现、该版本的文档工具和网页文案一起变），改回 `false` 立即还原成官方样子，插件其他功能（代码格、技能、工具桥）不受影响。设置卡里是一个拨动开关，不用手填 true/false。

默认常驻的额外工具是 `job_output`、`job_kill`、`ask_user_question`、`read_image`、`web_search`、`present`、`todo_write`、`interrupt_agent` 和 `update_goal`。

在两个 Python 工作台都可以用 `await repl.helpers("load")` 按名字查函数，大小写均可。`await repl.preview(result)` 可以直接预览工具回执，也可以预览包含它的副本。文本来自回执中已经保存的字段。对工具回执调用 `await repl.size(result, details=True)`，`length` 是顶层字段数，`chars` 为 `None` 表示展示字符数未知。对 `result.matches` 查大小，`length` 才是已返回的匹配条数。

开启快照后，内核会在代码格成功结束时自动保存。跳过变量时，下一格和内核页会显示一个变量名和原因。如果回执缺少原因，且能核对到对应的磁盘清单，就给出清单位置。同一个问题只提醒一次。写盘失败以及恢复时也会提示。

每次保存都会一起发布变量值和名字清单。如果写入在发布前中断，重开后仍能读到上一次成功保存的快照。宿主在发回结果前退出时，重开会话可以确认实际保存了哪一份。

手动重启或从内核页关闭前会先保存当前进度。保存失败时原内核继续运行。保存成功但个别变量无法序列化时，提示会列出这些名字。

上一次快照只恢复了一部分时，代码格和内核页会提示保存已暂停。旧快照和归档仍在磁盘上。新建、修改或钉住的值只在当前内核里。关闭或重启前，可以把要保留的变量另存为本机副本。

```python
receipt = await repl.save_copy("rows", "summary")
print(receipt)
```

这里的 `rows` 和 `summary` 是当前内核里已有的变量名。系统生成副本编号。回执列出已写入的名字、跳过的名字和副本编号。如果所有名字都被跳过，`copy_id` 为 `None`。副本的顶层条目来自选中的名字。函数或容器所引用的数据可能一起写入。按名称引用的模块和技能在读取时仍需可用。

在同一会话运行 `copy = await repl.read_copy(receipt["copy_id"])`，再用 `copy.value("rows")` 取回当时的值。`copy["values"]` 包含所有读回的变量。即使变量本身叫 `values`，也能用 `copy.value("values")` 取回。回执上的 `failed` 和 `skipped` 分别记录读取失败与保存时跳过的名字。重启后可用 `await repl.list_copies()` 找到以前的编号，`copy.source_copy_id` 则标明这次实际读取的编号。

旧快照如果无法确认某个副本函数引用哪份数据，恢复提示会列出函数名。请先核对它当前使用的数据，再调用函数。如果还留着对应的保存回执，可用 `await repl.read_copy(receipt["copy_id"])` 读回当时写入的原件，再补上此后的修改。

运行状态保存在 `DSH_HOME/plugins/python-repl/` 下。每个会话各有自己的快照和执行历史。备份或迁移时请复制整个会话状态目录，包括其中的隐藏目录。内核环境按 Python 小版本共享；项目依赖仍应放在项目自己的环境里。

## Python 技能

项目技能在会话第一次启动 Python 内核时确定。之后切换工作目录会改变代码的运行位置，同一会话重启内核仍会使用起初工程的技能。要使用另一个仓库的技能，请在那个仓库的目录新开会话。运行时提示中的 `Project Python skill roots` 列出该会话的项目技能目录。

每个可信技能都有标准的 `SKILL.md` 身份说明，以及 `src/<import_name>/` 下的 Python 包。如果存在 `PYSKILL.md`，就用它提供 Python 使用说明；否则使用 `SKILL.md`。Python 说明无效时会报告错误，不会悄悄改读另一个文件。导入名中的连字符会换成下划线。通过 `skills.<import_name>` 使用技能。`await skills.list()` 简要显示本页的失败原因和技能名称，返回值里的 `items` 保留完整记录，`next_cursor` 可取下一页。用 `await skills.describe("demo_reader")` 查函数和说明。

技能目录中的 `pyproject.toml` 可用 `project.dependencies` 声明运行依赖。内核按当前 Python 检查版本和环境标记，需要时用 uv 把缺少的包安装到专用虚拟环境。没有这份清单的技能沿用原来的导入方式。内核页和 `await skills.list()` 会显示准备或导入失败的原因。

运行 `receipt = await skills.ensure("demo_reader")` 可以重新检查一项技能，包括已经导入的技能。返回的 `status` 为 `ready` 时，可通过 `skills.demo_reader` 调用它。`failed` 时查看 `reason`，`restart_required` 时执行 `await repl.restart()`，在下一格使用新内核。`changed` 列出本次安装更改的包，`stale` 列出需要重启才能更新的模块。准备过程保留已加载的技能对象，业务函数只在显式调用时执行。

可重试的失败仍支持 `await skills.retry("demo_reader")`。修好失败原因后，用内核页显示的「内核名称」重试即可，面板和后续模型提示会同步结果。

用返回条目中的 `directory` 解析技能说明里的相对路径。用 `dsh-grep-scope` 搜索参考文件时，如果搜错技能目录并收到路径不存在的报错，内核会从本会话的清单里查找同名技能。找到唯一可用的目录时，提示会给出可以替换的 `path`。

不要执行 `import skills.demo_reader`，也不要安装名叫 `skills` 的包。`skills` 已经是绑定好的命名空间，不用导入；写了 `import skills` 拿到的也是同一个命名空间。只有文档、没有 Python 入口的技能，仍通过 DSH 的 `skill` 工具使用。

## 信任和取消

**这是运行可信 Python 的环境，不是沙箱。** Python 可以独立于 DSH 工具访问宿主文件、网络和进程。导入技能时会执行它的顶层代码。配置的每个技能目录，以及启用项目技能发现后打开的每个仓库，都必须可信。

DSH 工具调用仍经过 DSH 的审批和规则检查。代码格失去工具授权，不会收回 Python 本身的系统能力。取消时传入 `asyncio.CancelledError`，并在可能时保留内核。已发生的外部动作不会撤销，也不会自动重放；线程和脱离内核的进程可能继续运行。需要比内核活得更久的服务，应使用 DSH 管理的后台任务。

## 输出完整性

搜索提前停止时，显示的是已取回的匹配数。可以缩小搜索范围再统计。命令转入后台后，先用 `job_output` 或命令回执的 `peek()` 查看进度，再等待该回执，先前已读取的输出也会纳入最终结果。

`await repl.require_complete(result)` 只返回已完成、成功且能确认未截断的 Bash 标准输出。命令退出成功，不代表日志完整。已知缺口会标记为截断；后台接口未提供结构化完整性信息时，结果会明确标为未知，检查会拒绝通过。

上游提供的完整日志文件可能合并了标准输出和错误输出，不能把同一路径当成两路各自的全文。需要完整日志时，读取实际给出的文件；接口没有提供文件时，不能从尾部片段还原缺失内容。

## 开发和来源

同一个模型可以在三种模式下先统计日志，再追问同一批数据。每轮记录正确性、模型用量、耗时和重新下载次数。[运行两轮评测](scripts/benchmark.md#两轮追问)

`pnpm run check` 会跑 TypeScript 检查、构建、TypeScript 测试和 Python 测试。`pnpm run test:py` 可单独跑 Python 测试。测试使用隔离的 DSH 状态；快照集成测试需要时会创建专用的 uv 测试环境。

本项目代码按 [LICENSE](LICENSE) 中的 MIT 许可发布。未改动的 Prime Agent 文件保留 [vendor/prime/LICENSE](vendor/prime/LICENSE) 中的原许可和署名。上游来源和精确哈希记录在 [vendor/PROVENANCE.md](vendor/PROVENANCE.md)。不要修改 vendor 文件。
