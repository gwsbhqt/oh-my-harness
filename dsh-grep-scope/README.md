中文 | [English](README.en.md)

# dsh-grep-scope

[← oh-my-harness](../README.md)

给 DSH 文件搜索增加 `scope: all` 范围，让模型在需要时连同隐藏目录与 `.gitignore` 忽略的文件一起搜（VCS 元数据除外），并支持直接搜索和读取 Electron `app.asar` 打包文件。

DSH 自带的 `grep` 默认跳过隐藏路径与被忽略文件。排查 dotfiles、`.config`、`.agents` 技能或构建产物时，模型经常拿到空结果后误判“仓库里没有”；而一旦打开全局搜，又很容易在 `node_modules` 或超长压缩文件里撞穿输出上限导致整次调用失败。

## 它做什么

插件不修改宿主安装包，而是在每个 Agent 的工具层装饰覆盖 `@deepseek-ai/dsh-tool-fs-search` 提供的 `grep` 与 `glob`：

- **双范围 `grep`**：
  - `scope: "normal"`（默认）：遵守 `.gitignore` 并跳过隐藏路径。
  - `scope: "all"`：传 `--hidden --no-ignore` 给 ripgrep，覆盖隐藏目录与被忽略路径，同时始终排除 `.git`、`.hg`、`.svn`、`.jj` 元数据目录。
- **跳过依赖与缓存目录**：默认跳过 `node_modules`、`.venv`、`site-packages`、`__pycache__`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`.tox`，并在结果中通过 `skippedDirectories` 明示；只有当 `path`、`pattern` 或 `include` 显式点名其中某目录时才搜进去。
- **可控截断而非报错**：ripgrep 原始输出超过 `10 MB`（`EARLY_STOP_BYTES = 10_000_000`）时提前终止，保留已找到的完整记录并标 `outputCapped: true`，同时提示命中数最多的前 5 个目录；单行超过 `2000` 字节截短并标 `clippedLines: true`；部分路径不可读（如权限拒绝）时不让整次搜索失败，而是在 `unreadable` 中列明缺口。
- **支持 `app.asar` 搜索与读重定向**：`grep` 与 `glob` 遇到 `.asar` 路径时，自动解出只读副本与 `app.asar.unpacked` 一并搜索；若模型随后用宿主 `read` 读取 `.asar` 内路径，前置拦截会直接给出可读副本路径。

## 安装

需要兼容的 DeepSeek Harness（测试基线 `0.2.2-rc.5`）、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 profile 的 `package.json` 中接入：

```json
{
  "dependencies": {
    "dsh-grep-scope": "link:../../path/to/oh-my-harness/dsh-grep-scope"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-grep-scope"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入 `id: grep-scope`，不要重复手写 `insert`。没有运行时配置项。

## 依赖与升级注意

无外部服务依赖，依赖宿主 `@deepseek-ai/dsh-tool-fs-search`、`dsh-subprocess`、`@vscode/ripgrep` 与结果保存接口。返回 `matches: []` 仅表示当前 `scope`（及可读路径）内无命中，不代表全库不存在。

因为依赖宿主搜索服务的子进程参数、输出解析和结果保存接口，DSH 升级后应重跑 `pnpm run check`，并在真实工作区用 `scope: "all"` 验证隐藏与被忽略文件的检索。

## 许可

MIT。见 [LICENSE](LICENSE)。
