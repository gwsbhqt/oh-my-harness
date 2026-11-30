# dsh-use

统一使用完整名称 `dsh-use`（Python 包 `dsh_use`）。四层入口：DSH 插件（`src/index.ts`）、CLI（`src/cli/dsh-use.ts` → `lib/dsh-use.js`）、Python API（`skills/dsh-use/src/dsh_use/__init__.py`）与技能文档（`skills/dsh-use/`、`skills/dsh-supervise/`）。详细原理与长流程见 [docs/architecture.md](docs/architecture.md)，公开用法见 [README.md](README.md)。

## 关键约束（代码之外的硬规矩）

- **本地同步**：`dsh-use` 命令行携带一份构建内嵌的 `COMMANDS` 副本，DSH 未运行时 `help` 也可列全；新增纯 CLI 命令必须同步加入 `src/cli/dsh-use.ts` 的 `LOCAL`。CLI 对外契约包含 `--capabilities --json` 与 `/v1/health` 能力字段，写前核对在线服务版本。
- **SSH 下启动桌面端**：宿主继承非空 `SSH_CONNECTION`/`SSH_TTY` 会退回网页选目录模式，因此 `start`/`restart` 在 SSH 中改从 `launchctl print gui/<uid>` 读取图形会话环境并剔除 SSH 变量；读不到桌面登录会话时拒绝启动。
- **DSH 会话内重启必须 `--detach`**：前台进程是 DSH 子进程，App 退出会被连带杀掉。`DSH_SESSION_ID`/`DSH_SHELL=1` 环境自动启用 `--detach` 并清掉会话变量，日志写 `$DSH_HOME/dsh-use/restart-logs/`；无该变量的环境必须显式传 `--notify`。
- **退出码契约**：外部 agent 靠退出码判断成败——参数/规则拒绝抛 `UsageError`（HTTP 400 / exit 2），执行失败抛 `CommandFailure`（HTTP 500 / exit 1），`status`/`wait` 约定 `waiting-input`=10、`idle`=11、`running`=124。
- **不碰真 App**：单测禁止退出、启动或强杀本机正在跑的 DSH，统一使用 `test/cli-fixture.ts` 与 `test/restart.test.ts` 的替身 `AppControl`。
- **JSON 输出不截断**：`doctor` 报告等大 JSON 必须用 `process.exitCode` 等待 stdout 刷完，禁用 `process.exit()`；子进程流用 `utf8` 编码读取。
- **热重载与禁用**：改插件 TS 源码后不会随 `bundles` 热重载生效，必须跑完 `doctor` 后执行 `dsh-use restart --detach`；禁止在不带 `--force` 时通过在线接口禁用 `dsh-use` 自身（会切断通信口）。
- **包边界与能力缺口**：`lib/` 不入库；`npm pack` 发布清单受 `test/package-boundary.test.ts` 约束（禁止带入 `__pycache__`/`.venv`/`.egg-info`）。当前尚未提供远程审批与远程发送图片/文件。

## 验证与构建

```bash
CI=true pnpm run check   # 类型检查 + 构建 + 单测（含真实 socket 与包边界检查）
```

真实端到端验证仅在明确授权后运行 `scripts/acceptance.sh`。
