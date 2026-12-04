中文 | [English](maintenance.en.md)

# 维护与校验指南

[← 文档导航](README.md) · [参与贡献](../CONTRIBUTING.md)

## 按改动范围匹配检查

| 改动内容 | 必须运行的检查 |
| --- | --- |
| 文档、链接或公开元数据 | `pnpm run check:public`；涉及视觉素材时人工审阅渲染后的 PNG / SVG |
| `dsh-*` 插件与共享插件工具 | 已归档至 [`archive/`](../archive/README.md)，不再参与常规检查 |
| `agy-python-repl` | `uv run --frozen --python 3.14 python -m unittest discover -s tests -v` 与 `skills/agy-use/tests`，外加 `bundle.sh` + `agy plugin validate --strict` |
| Python 技能（`skills/*`） | 在各自技能环境跑 `pytest`（如 `uv run --no-project --with pytest --with pillow pytest`）并复核命令行入口与打包 |
| `tooling/` 或 `skills/_shared/` | `pnpm run test:tooling`，并运行受影响插件与技能的检查 |
| 测量指标或所测源码 | `python3 benchmarks/run.py --check benchmarks/results.json`，核对源码哈希与数据变化原因 |

`pnpm run check:public` 不依赖组件安装即可执行，覆盖本地文档链接、锚点有效性、MIT 许可声明与敏感信息模式检查；人工隐私审阅与端到端实机验证另行完成。

## 固定提交构建、校验与回退

GitHub 自动打包的 Source code ZIP 仅包含源码快照，不含 DSH 所需的 `.git` 和已编译 `lib/`，也不含 `agy-python-repl` 自包含目录。以下在 macOS 上验证过的流程可从干净克隆产出带 SHA-256 清单的可分发成品（示例中的 `REV` 可替换为任意已审核提交）：

```sh
set -eu
REV=57cfccb03b4f39121facc575a91bcff055d59fed
test -z "$(git status --porcelain)"
git checkout --detach "$REV"
test "$(git rev-parse HEAD)" = "$REV"
OUT="$(mktemp -d)"

pnpm --dir dsh-python-repl install --frozen-lockfile
uv python install 3.14
UV314="$(uv python find --managed-python 3.14)"
export PATH="$(dirname "$UV314"):$PATH"

pnpm --dir dsh-python-repl run check
pnpm --dir dsh-python-repl pack --pack-destination "$OUT"

AGY_DIR="$OUT/agy-python-repl"
sh agy-python-repl/scripts/bundle.sh "$AGY_DIR"
agy plugin validate "$AGY_DIR" --strict

git rev-parse HEAD > "$OUT/SOURCE_COMMIT"
set -- "$OUT"/*.tgz
test -f "$1"
tar -tzf "$1" package/lib/index.js package/lib/dsh-build.json package/vendor/PROVENANCE.md package/vendor/prime/LICENSE package/LICENSE
test -f "$AGY_DIR/_bundled/vendor/PROVENANCE.md"
test -f "$AGY_DIR/_bundled/vendor/prime/LICENSE"
test -f "$AGY_DIR/LICENSE"
test -x "$AGY_DIR/scripts/start_mcp.sh"
test -x "$AGY_DIR/skills/agy-use/scripts/agy-use"

(cd "$OUT" && shasum -a 256 ./*.tgz > DSH-SHA256SUMS)
(
  AGY_UNSORTED=$(mktemp "$OUT/.AGY-SHA256SUMS.XXXXXX")
  AGY_SORTED="$AGY_UNSORTED.sorted"
  trap 'rm -f "$AGY_UNSORTED" "$AGY_SORTED"' EXIT
  trap 'exit 1' HUP INT TERM
  (cd "$AGY_DIR" && find . -type f -exec shasum -a 256 {} + > "$AGY_UNSORTED")
  LC_ALL=C sort "$AGY_UNSORTED" > "$AGY_SORTED"
  mv "$AGY_SORTED" "$OUT/AGY-SHA256SUMS"
)
```

> 若在 macOS 上单独跑 `agy-python-repl` 的 Python 测试时遇到 `AF_UNIX path too long`，将 `TMPDIR` 设成较短的临时路径（如 `TMPDIR=/tmp`）后重跑即可。

### 离线接收校验

把产物包解压到新的空目录后进入包含 `SOURCE_COMMIT` 的目录，无需联网或源码即可校验完整性（注意对两端的 `shasum` 列表去掉可选 `./` 前缀后排序比对）：

```sh
set -e
OUT="$PWD"
AGY_DIR="$OUT/agy-python-repl"
REV=57cfccb03b4f39121facc575a91bcff055d59fed
test "$(cat "$OUT/SOURCE_COMMIT")" = "$REV"
(cd "$OUT" && shasum -a 256 -c DSH-SHA256SUMS)
test -x "$AGY_DIR/scripts/start_mcp.sh"
test -x "$AGY_DIR/skills/agy-use/scripts/agy-use"
(
  AGY_TMP=$(mktemp -d "${TMPDIR:-/tmp}/agy-verify.XXXXXX")
  trap 'rm -rf "$AGY_TMP"' EXIT
  trap 'exit 1' HUP INT TERM
  AGY_NORMALIZE='s/^([0-9a-f]{64} [ *])\.\//\1/'
  sed -E "$AGY_NORMALIZE" "$OUT/AGY-SHA256SUMS" > "$AGY_TMP/expected.unsorted"
  LC_ALL=C sort "$AGY_TMP/expected.unsorted" > "$AGY_TMP/expected"
  (cd "$AGY_DIR" && find . -type f -exec shasum -a 256 {} + > "$AGY_TMP/current.raw")
  sed -E "$AGY_NORMALIZE" "$AGY_TMP/current.raw" > "$AGY_TMP/current.unsorted"
  LC_ALL=C sort "$AGY_TMP/current.unsorted" > "$AGY_TMP/current"
  diff -u "$AGY_TMP/expected" "$AGY_TMP/current"
)
```

### 安装成品与回退

两端的成品格式不能混用：**DSH** 使用通过 `DSH-SHA256SUMS` 校验的 `.tgz`（在 profile 中把 `link:` 换成绝对 `file:` 路径，用 DSH 自带 `pnpm` 安装并运行 `dsh-doctor` 后重启）；**Antigravity** 使用通过清单校验的 `$AGY_DIR` 目录（`agy plugin validate "$AGY_DIR" --strict && agy plugin install "$AGY_DIR"`，升级或回退后重载 MCP 服务并开新对话）。

回退时只需保留上一批已校验产物：DSH 将 `file:` 指回旧 `.tgz` 重装重启；Antigravity 对 `PREVIOUS_AGY_DIR` 重新执行 `validate` + `install`，再用 `diff -r "$PREVIOUS_AGY_DIR" "$AGY_INSTALLED"` 确认安装目录内容完全还原。

## 发布前核对清单

1. 核对 diff 范围，确认中英文文档、链接和示例均能脱离私人配置运行。
2. 跑通对应部件检查与 `pnpm run check:public`，记录已实机验证与仅单元测试覆盖的边界。
3. 排查工作树、打包归档与 Git 提交身份，确保无真实邮箱、账号、内网地址或主机名泄露。
4. 更新 [更新记录](../CHANGELOG.md)，再在代码与产物最终确认后打标签发布。
