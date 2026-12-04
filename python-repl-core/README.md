中文 | [English](README.en.md)

# python-repl-core

[← 返回首页](../README.md)

为 [dsh-python-repl](../archive/dsh-python-repl/README.md)（已归档） 和 [agy-python-repl](../agy-python-repl/README.md) 提供共用的 Prime Python 内核底座：协议客户端、原子快照与 3.14 注解兼容、有界预览、溢出落盘和 `skills.*` 运行时。

## 为什么拆成公共核心

两个宿主都要直接驱动同一份未修改的上游内核（[`vendor/prime/rlm/repl.py`](vendor/prime/rlm/repl.py)，protocol 3），区别只在于外层的工具桥和宿主框架。把协议收发、快照发布、对象裁剪和技能加载收进 `python-repl-core`，两边的行为边界和修复只需改一处：

- **预加载只留标准库**：`prelude` 在每个内核启动时注入 `json`、`os`、`re`、`sys`、`time`、`asyncio`、`Path`、`Counter`、`defaultdict`、`timedelta`、`timezone`，避免模型在 `bash` 子进程导入后下一格忘写 `import` 而白白报错重跑。
- **快照发布不破坏旧状态**：`snapshot_store` 通过 POSIX 符号链接把数据文件与清单一起切换，读取方跨保存持有旧代快照也不受影响；`snapshot_names` 保住共享引用、显式覆盖的内置名以及函数闭包绑定；`snapshot_annotations` 处理 CPython 3.14 延迟注解（`__annotate__`）在运行期缺类型名时的序列化问题。
- **输出和预览严格封顶**：`output_budget` 按字节/字符上限做首尾截断并把全文写进溢出文件；`preview` 和 `introspect` 在不触发任意 `__repr__` 副作用的前提下测算形状与大小。
- **技能按声明独立准备**：`skill_discovery` 扫描可信目录和项目目录，`skill_dependencies` 在导入前用 `uv` 为缺依赖的技能准备环境，`skills_runtime` 挂载 `skills.<import_name>` 命名空间并提供源码变更探测（`stale: True`）与 `await skills.reload(...)` 会话内热重载。

## 模块结构

| 分组 | 模块 | 职责 |
|---|---|---|
| 内核与协议 | `kernel_client` | 驱动 `rlm/repl.py` 的异步 stdio JSONL 客户端（protocol 3） |
| | `prelude`、`idle` | 预置标准库绑定；检测阻碍空闲回收的存活任务、线程与子进程 |
| | `compat.rlm` | 为 `rlm.repl` 提供最小 `bash` 与 `factory` 兼容垫片 |
| 快照与恢复 | `snapshot_store` | 原子提交快照数据与 manifest，校验路径并支持代数隔离读取 |
| | `snapshot_names`、`snapshot_annotations` | 保留用户变量名、共享容器引用及 CPython 3.14 延迟类型注解 |
| | `snapshot_errors`、`snapshot_resources` | 恢复带自定义字段的异常及 openpyxl 工作簿/工作表/单元格引用 |
| | `recovery_copies` | 在部分恢复保护旧快照期间，把指定活变量另存为会话内本地副本 |
| 显示与内省 | `output_budget`、`preview` | 首尾截断与溢出落盘；只读、有界的对象预览 |
| | `introspect`、`panel_preview`、`panel_state` | O(1) 尺寸估算、3.14 安全签名提取与内核面板只读状态 |
| | `search_results`、`figures` | `glob`/`grep` 搜索结果只读视图与图表像素循环检测 |
| 技能与包管理 | `skill_discovery`、`skill_dependencies` | 发现可信技能，按 `pyproject.toml` 在宿主内核 venv 中准备运行依赖 |
| | `skills_runtime`、`skill_listing`、`packages` | 挂载 `skills.*` 命名空间、分页目录展示与 `repl.install` 实现 |

## 运行要求与使用方式

- **Python**：`>=3.11`（两个宿主默认使用 `uv` 管理的 Python 3.14）。
- **可选依赖组 `skills`**：`ruamel.yaml>=0.18.6,<0.20`、`packaging>=24.2`（见 [`pyproject.toml`](pyproject.toml)）。

两个宿主通过各自的构建或打包脚本将 `python-repl-core/src/python_repl_core` 打入交付物：

- `dsh-python-repl`：构建时由 `scripts/build.mjs` 复制到插件输出目录（详见 [`dsh-python-repl/package.json`](../archive/dsh-python-repl/package.json)）。
- `agy-python-repl`：独立打包时由 [`agy-python-repl/scripts/bundle.sh`](../agy-python-repl/scripts/bundle.sh) 复制进 `_bundled/python_repl_core`。

## 测试

```sh
cd python-repl-core
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --with "packaging>=24.2" \
  python -m unittest discover -s tests -p 'test_*.py' -v
```

测试覆盖空闲判定（`test_idle.py`）、内省与签名（`test_introspect.py`）、恢复副本（`test_recovery_copies.py`）、技能依赖与加载（`test_skill_dependencies.py`、`test_skills_runtime.py`），以及快照原子发布、异常和资源恢复（`test_snapshot_store.py`、`test_snapshot_errors.py`、`test_snapshot_resources.py`）。

## 许可

按仓库根目录 [LICENSE](../LICENSE) 的 MIT 许可发布。
