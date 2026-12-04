中文 | [English](README.en.md)

# dsh-history-cap

[← oh-my-harness](../README.md)

限制单次传给 DSH 界面的历史记录条数，避免单轮包含成千上万条工具事件的会话在打开时一次性吐出超大响应、卡住界面。只改变发往前端的历史投递，不影响模型上下文或会话落盘文件。

## 它做什么

DSH 的历史控制器默认按整轮返回记录；哪怕只有几轮，只要某一轮触发了海量工具调用，初次打开或 `follow` 的首帧快照就会一次性加载整轮事件。

插件在 `sessionController` 实例上包装 `page`、`events` 和 `follow` 三个方法：

- 任何响应记录数超过 `DEFAULT_MAX_HISTORY_RECORDS`（源码常量 `1000`）时，只保留最新的 `1000` 条，并把 `hasMore` 设为 `true`。
- 界面原有的 **Load earlier** 操作可继续按倒序分页拉取更早的记录，逐条计数且无缺口。
- `follow` 流只限制第一帧 `snapshot`，之后的实时增量帧原样透传，保证进行中的会话持续刷新。
- 卸载时若实例属性仍归本插件所有，即清理还原原型链上的原始方法。

本插件不修改会话存储，也不按事件类型过滤。

## 安装与配置

需要兼容的 DeepSeek Harness（提供 `sessionController` 服务）、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合入依赖与 bundle：

```json
{
  "dependencies": {
    "dsh-history-cap": "link:../../path/to/oh-my-harness/dsh-history-cap"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-history-cap"]
    }
  }
}
```

用 DSH 支持的 pnpm 安装依赖，校验 profile 后重启 DSH。bundle 条目 ID 为 `history-cap`，**没有运行时配置项**（`1000` 条上限为源码常量）。禁用插件时在 profile 补丁中添加：

```yaml
- id: history-cap
  disabled: true
```

修改源码后需重新构建并重启 DSH；仅刷新前端页面不会重载宿主插件。

## 验证与维护

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check
```

大历史单测在单轮内构造 `24000` 条合成记录，校验首帧截断、连续向后分页无缺口、原始流取消信号传播、后续实时帧透传以及卸载恢复。

部署后在真实界面切换普通会话与大历史会话，实际点击 **Load earlier** 确认旧记录按顺序无缺口加载（仅出现按钮本身不足以说明生效，普通分页也会展示该按钮）。插件依赖宿主控制器方法形制，DSH 升级后应重跑测试；当宿主原生提供等价的原始记录分页上限时移除本插件。

## 许可

MIT。见 [LICENSE](LICENSE)。
