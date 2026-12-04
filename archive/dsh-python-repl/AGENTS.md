# dsh-python-repl

薄桥插件：官方 `run_code`/PTC + vendor Prime 核心 REPL + DSH 外部能力（package 名 `dsh-python-repl`，loader id 与配置命名空间 `python-repl`）。详细实现机制见 [docs/architecture.md](docs/architecture.md)，公开说明见 [README.md](README.md)。

## 关键约束（容易踩坑的硬规则）

- **REPL 语义**：支持持久变量、顶层 `await` 与末表达式展示；**不支持顶层 `return`**，不做 AST return 仿真。六工具（`read`/`write`/`edit`/`bash`/`glob`/`grep`）签名常驻顶层，其余 DSH 工具走 `tools.*`，Python 技能走 `skills.*`（`import skills` 受保护，禁止绕开；`PYSKILL.md` 优先于 `SKILL.md`）。
- **Python 版本与取消**：要求 Python ≥ 3.11（默认 `3.14`，因 `dill` 0.4.1 在 3.15 无法快照函数/类）。取消必须以 `CancelledError`（`BaseException`）直达 Python，**绝不包装成 `ToolCallError`**。
- **内部代码与状态不变量**：宿主发往内核的内部代码必须用 `__import__(...)`，禁止在 `__main__` 落临时名字；只保留「生成文件要调 `present`」，不为 `open()` 加拦截。预览禁止触发用户 `repr`/属性 getter。
- **宿主与模式钩子**：`ptcCreativeMode` 与禁用 `dsh-workflow-ptc` 依赖模式注册表内部成员 `definitions`/`activate`/`collect`；DSH 升级后若接口变化必须显式报错。
- **自动披露边界**：暂未实现；若实现，摘要清单仅在冷边界（会话启动、恢复、压缩后）更新，避免破坏前缀缓存。

## 工程边界

- **`vendor/` 绝对只读**：`vendor/prime/` 只放上游原件（一个字节不改），`python/compat/` 放兼容垫片；`rlm` 为 PEP 420 命名空间包，**两边均禁止放 `__init__.py`**。`test/python/test_vendor_integration.py` 会校验 `vendor/PROVENANCE.md` 哈希。
- **源码与环境隔离**：宿主从 `$DSH_HOME/plugins/python-repl/kernel-sources/<hash>/` 副本启动内核；分析库用 `repl.install` 装进内核专用 venv，项目自身代码/测试仍走项目环境执行。`lib/` 为构建产物，不入库。
- **合规边界**：运行状态归 `$DSH_HOME`，公开文档与代码禁止硬编码私人路径；真实 Python + PTC 集成不可用 stub 替代。

## 验证与构建

```bash
pnpm run check   # typecheck + build + TS 测试 + Python 测试（勿用 | tail 吞退出码）
```

变更 `python/habits.py` 阈值或特征后，须重跑 `scripts/habits/` 的 `evaluate.py exact` 并更新注释依据。
