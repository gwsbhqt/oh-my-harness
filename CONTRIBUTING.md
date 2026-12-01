中文 | [English](CONTRIBUTING.en.md)

# 参与贡献

修改前先明确一个可复现的具体问题、观测结果与改动思路；涉及整体结构、新增独立部件或引入外部依赖时，先在 issue 中对齐再动手。

提交前请先阅读[首页](README.md)、对应部件的 `README` 与[安全说明](SECURITY.md)，并遵守[行为准则](CODE_OF_CONDUCT.md)。漏洞请走 GitHub 私密报告，不要把真实账号或会话原文贴到公开 issue。

## 在归属目录修改

- **DSH 插件**位于根目录 `dsh-*`（与 `tooling/` 同层）；**Antigravity 插件**位于 `agy-python-repl/`；**共享 Python 内核层**位于 `python-repl-core/`。
- **独立设备与媒体技能**位于 `skills/`，共享传输与选机逻辑位于 `skills/_shared/`。
- **结构指南**位于 `docs/`，**设计文章**位于 `docs/design/`；参数表只保留在各部件自己的 `README` 中，不在多处复制。

引入第三方或上游源码时，完整保留原始许可证与来源记录（参照 `dsh-python-repl/vendor/PROVENANCE.md`）。测试夹具和演示输入一律使用虚构数据（保留网段 `192.0.2.0/24`、`example.com` 等），严禁提交真实邮箱、密钥、私有 IP、主机名或真实工作目录快照。

## 本地检查与验证

先运行零依赖的公开仓校验：

```sh
pnpm run check:public
```

如需运行全仓 `tooling/` 契约与构建检查：

```sh
pnpm run test:tooling
```

各部件保持独立依赖环境，不要在仓库根目录新增统一 workspace；按需检查单个插件或技能：

```sh
# DSH 插件示例
pnpm --dir dsh-monitor install --frozen-lockfile
pnpm --dir dsh-monitor run check

# 技能测试示例
uv run --no-project --with pytest --with pillow pytest skills/shot-sheet/tests -q
```

- 修 bug 时用原始故障输入形状写最小虚构复现，覆盖错误传播、取消与所有权边界。
- 涉及 `tooling/`、`python-repl-core/` 或 `skills/_shared/` 的修改，需同步验证真正依赖它的下游部件。
- 涉及桌面权限或 Swift 编译的改动必须在 macOS 上实测；不要拿运行中的个人会话当自动化夹具。

若修改了测量脚本或被测源码（`dsh-compaction-bound` 等），运行离线校验核对哈希与结果：

```sh
python3 benchmarks/run.py --check benchmarks/results.json
```

## 提交 Pull Request

使用 [PR 模板](.github/pull_request_template.md)，保持补丁聚焦：

1. 说明解决的问题、改动前后行为对比与实际运行过的命令及输出。
2. 明确区分单元测试覆盖与实机宿主验收结果。
3. 视觉或文档改动附渲染前后检查记录；涉及公共仓库红线与许可证时先行自检。
