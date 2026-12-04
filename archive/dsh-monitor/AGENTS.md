# dsh-monitor

长驻命令 stdout 逐行实时送入 DSH 会话（条目 id 与命名空间 `monitor`）。详细原理与完整选项表见 [docs/architecture.md](docs/architecture.md)，公开用法见 [README.md](README.md)。

## 关键约束（容易踩坑的硬规则）

- **流处理三原则**：必须走 `ctx.subprocess.spawn` 分离 `stdout`/`stderr`（`ctx.shell` 会混入 `[stderr]` 导致报错变事件）；必须用 `StringDecoder` 防多字节中文跨 chunk 乱码；必须用 `bash -c` 而非 `bash -lc`（避免 `.profile` 诊断污染 stderr）。stderr 写 `$DSH_HOME/monitor-logs/<id>-<uuid>.log`。
- **无隐式超时**：默认 `timeout_ms: 0` 表示不设寿命上限，长驻监听勿随手传 `timeout_ms`；配合 `restart: "on-failure"` 做崩溃自愈，被手动 kill/超时/销毁永不重拉。
- **跨插件契约**：重启接回依赖 `src/index.ts` 的 `RESTART_*_EVENT` 事件名与 `$DSH_HOME/monitor/suspended.json`；`ctx.jobs` 必须声明在 `inject` 中，遗漏会导致插件启动报 `cannot get property "jobs" without inject`。
- **配置界面**：全字段 `volatile`，修改由 `src/client/index.tsx` 自注册的插件卡片生效，不由宿主自动生成表单。

## 验证与停用

```bash
pnpm run check   # typecheck + build + 单测（含真实 LocalJobRegistry + LocalSubprocessRuntime 集成测试）
```

停用可在 profile 补丁写 `- id: monitor` + `disabled: true`。
