中文 | [English](README.en.md)

# dsh-runtime

[← oh-my-harness](../README.md)

DSH 启动即生效的宿主钩子：把系统账户登录 shell 的完整环境补进宿主进程并重装网络代理；保存凭据与 profile 时顺着软链接写，并将 `cordis.patch.*.yml` 写入归一为仓库标准格式。

从 Dock、启动器或脚本拉起 DSH 时，进程往往只继承到 `/usr/bin:/bin:/usr/sbin:/sbin`，导致命令工具找不到 CLI 和代理变量；同时 DSH 用临时文件原子改名保存配置时，会把 dotfiles 管理的软链接（如 `.credentials.yaml -> .credentials.main.yaml`）直接覆盖成真文件，断开仓库同步。

## 它做什么

1. **同步登录 shell 环境（`applyLoginEnvironment`，`win32` 跳过）**：
   - 加载时用系统账户登记的登录 shell（`os.userInfo().shell`）跑一次 `-l -c 'env -0'`，只传入干净的基础变量及 `launchctl getenv` 中的代理名，避免依赖启动方环境。
   - 将缺失或不同的变量写回 `process.env`，剔除登录 shell 中不存在的启动方代理变量，接管宿主的 `launchEnvironment` 启动快照，并用 `@deepseek-ai/dsh-http-proxy` 按登录 shell 的代理策略重新安装宿主代理。`DSH_*`、`ELECTRON_*` 与探测 shell 自身变量保持不变。
2. **顺链接写与补丁文件归一化（`applyConfigWrite` + `applyPatchWatcher`）**：
   - 包装 `node:fs/promises` 的 `rename` 并调用 `syncBuiltinESMExports()`。仅当同类临时文件（`<目标名>.*.tmp` 或 `.<目标名>.*.tmp`）覆盖软链接时，解析全部层级的链接目标（跨磁盘先复制到目标旁再改名），把写入落进真实目标文件而保留软链接本身。
   - 落盘前对 `cordis.patch.*.yml` 执行幂等的逐行归一化（去掉多余双引号、统一行内数组空格、展开 `\U` emoji 转义，保留注释、标签与块标量），并在启动及运行中通过目录监听补齐外部进程直接改写的补丁文件。

## 边界与取舍

- 登录环境只在插件加载时探测一次；读取失败记一条警告并沿用启动方环境。
- 顺链接写仅拦截 `node:fs/promises.rename`，不改同步与回调版 API。
- 归一化规则只在本插件内维护，没有配套 git filter；插件未运行期间的外部手动编辑需等到下次加载或由作者自行整理。

## 安装与配置

需要兼容的 DeepSeek Harness、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 profile 的 `package.json` 中接入：

```json
{
  "dependencies": {
    "dsh-runtime": "link:../../path/to/oh-my-harness/dsh-runtime"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-runtime"]
    }
  }
}
```

bundle 条目 ID 为 `runtime`，无运行时配置项。禁用时在 profile 补丁写入：

```yaml
- id: runtime
  disabled: true
```

## 验证

`pnpm run check` 运行类型检查、构建与单测，覆盖登录环境解析、启动快照与代理优先级、两类临时文件命名下的顺链接写（多层链接、悬空链接、循环链接、卸载恢复），以及补丁 YAML 的幂等归一化与监听器重试逻辑。

## 许可

MIT。见 [LICENSE](LICENSE)。
