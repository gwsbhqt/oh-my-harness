中文 | [English](README.en.md)

# dsh-doctor

[← oh-my-harness](../README.md)

DSH 启动前离线检查与隔离试启动工具。在修改或升级插件后、重启桌面端之前，用真实 App 的组合器与临时 `DSH_HOME` 验证所有启用插件能否激活、依赖链接与构建产物是否一致，避免把配置错误直接带进正在运行的宿主。

```sh
cd dsh-doctor
pnpm run check
node bin/doctor.mjs --json --sanitize-env
node bin/doctor.mjs --full --json --sanitize-env
```

CLI 与宿主工具共用相邻 [tooling/doctor.mjs](../tooling/doctor.mjs) 中只依赖 Node 内置模块的核心实现。

## 命令参数与宿主入口

| 参数 / 入口 | 默认值 / 说明 |
| --- | --- |
| CLI 参数 | `--home`、`--profile`（默认 `desktop`）、`--app`、`--json`、`--full`、`--repair-credentials`、`--sanitize-env`、`--timeout-ms`（默认 `120000`，退出清理另留最多 3s）、`-h` / `--help` |
| CLI 退出码 | `0` 检查通过；`1` 检查失败；`2` CLI 参数错误。未验证项独立列在 `unverified`，不算通过 |
| 宿主工具 `doctor` | 参数同名 camelCase；强制开启 `sanitizeEnv: true`、`repairCredentials: false` |
| typert 接口 `doctor/getReport` | 只读接口，请求 `{ "options": { "profile": "desktop" } }`，直接返回 Report `{ ok, checks: [{ id, ok, message, fix? }], unverified, ... }` |

凭据文件权限修复永不默认开启；仅 CLI 显式传 `--repair-credentials` 时才会将真实凭据权限设为 `0600`（不改内容）。报告输出会用凭据与订阅设置中的字符串做脱敏，不泄露原始密钥或插件日志。

## 安全与隔离边界

- **只读真实配置，写入隔离在临时目录**：默认调用本机真实 App 的版本、组合器与 CLI，把配置复制到短路径临时 `DSH_HOME`，依赖逐包只读链接，禁用桌面窗口并让已有网页服务监听本机随机端口，不打开浏览器。
- **逐插件激活检查**：不只是检查核心启动通过，而是校验所有 `enabled` 宿主插件均成功激活（`apply` 抛错或服务缺失直接判失败）；挂载 `dsh-doctor` 时会通过真实 `typertGateway` 调用 `doctor/getReport`。
- **store 与客户端检查范围**：store 检查按仓库 macOS 约定校验 `~/Library/pnpm/store/<App store version>`（字符串比较，按 `PNPM_HOME`、`XDG_DATA_HOME` 优先级，不支持覆盖全局 `storeDir`）；客户端检查只校验文件存在性与打包外壳，不执行 React/factory，需在真实 GUI 补验。
- **`--full` 联机验证**：显式传 `--full` 时才联网校验 App pnpm 冻结锁文件与 `minimumReleaseAge` 策略，并使用官方 headless runner 保留当前 bundle、模型、代理与合规设置发送一次真实默认模型请求，仅以官方 JSON `final` 真实回答及退出码 `0` 判通过。

## link 插件的构建新鲜度检查（`link-build-freshness`）

profile 中的 `link:` bundle 可在 `package.json` 声明 `dsh.build`：

```json
{
  "manifest": "./lib/dsh-build.json",
  "inputs": ["src", "python", "vendor", "package.json", "pnpm-lock.yaml", "cordis.patch.yml", "tsconfig.json", "tsdown.config.ts"],
  "outputs": ["lib"]
}
```

构建脚本应在编译前用 [tooling/build-manifest.mjs](../tooling/build-manifest.mjs) 的 `snapshotInputs()` 记录输入 SHA256，编译成功后核对输入未变再原子写出清单 `{ schemaVersion: 1, algorithm: "sha256", inputs, outputs }`（清单自身放输出目录内并排除于哈希）。

`link-build-freshness` 按内容哈希逐文件比对（每包上限 `20000` 文件 / `128 MiB`，跳过 `node_modules`、`.git`、`.cache`、`__pycache__`、`.pyc`/`.pyo`）：缺少清单、输入遗漏或损坏判为 `ok: false, status: "unverified"`；内容变动判为 `status: "stale"`；全部一致为 `status: "verified"`；未声明协议的旧包进 `unverified` 但不计入通过。

## 安装与测试

在 profile `package.json` 的 `dependencies` 中加入 `link:` 指向本目录，并在 `dsh.profile.bundles` 添加 `dsh-doctor`（bundle 条目 ID 为 `doctor`）。重启运行中的 DSH 建议通过 `dsh-use restart` 执行。

`pnpm run check` 依次执行 JS 语法检查、构建与 `node --test test/*.test.mjs`；若本机未安装 DSH Desktop App，对应 App 夹具测试会明确标记 skipped。

## 许可

MIT。见 [LICENSE](LICENSE)。
