中文 | [English](README.en.md)

# dsh-guard

[← 返回首页](../README.md)

> 在流式输出阶段拦住死循环、大段空白、超大工具参数和假完成，只带纠正提示重试一次；同时把目标的暂停、收口和空转刹车交给模型和会话记录。

模型在长程任务里有两种常见失控，单靠提示词拦不住：

1. **流式输出坏掉**：一直重复同一句解释、往 JSON 工具参数里吐出几万个转义空白，或者思考了半天却在没有正文也没有可用工具调用时直接结束——这一步耗完限额还会被当成正常回合。
2. **目标空转**：宿主原生的 `update_goal` 一旦由模型点下 `pause`，只有用户能恢复；宿主重启后的通知轮没有修改/完成目标的权限；而模型遇到外部阻塞或内核启动失败时，往往会在续跑轮里一轮接一轮空转。

`dsh-guard` 在一个 bundle 里提供两个独立加载的条目（分别指向包的默认导出与 `./goal-guard` 导出）：`output-guard` 与 `goal-guard`。

## 输出护栏（`output-guard`）

安装启用后自动拦截主 Agent 与子 Agent 的 `llm/stream`；非 Agent 的模型请求原样放行。一旦命中规则，插件立即关闭上游流并把本次尝试标为失败；开启 `autoRetry` 时，往会话写入来源为 `output-guard`（正文标有 `dsh-guard`）的纠正提示，然后对同一 Agent 的这一步**最多重试一次**。失控内容不会重新喂给模型，第二次仍失败则交由宿主正常报错。

四项流式检查：

- **文字死循环**：检查思考和正文中的连续重复片段（默认连续 `8` 次、`4–160` 字符单元、至少覆盖 `64` 字符，窗口 `1000` 字符）。比较前归一化空白与常见 Markdown 强调符号，排除纯数字和纯标点结构；**不对工具参数做重复检查**，避免合法的重复代码行误伤。
- **连续大量空白**：同时检查思考、正文和工具参数（含 JSON 中的 `\n` / `\t` 等转义空白），默认上限 `2000`。
- **超大工具参数**：对每次工具调用单独统计参数总长度（默认上限 `50000` 字符）。写入超大文件时应拆成骨架加分段追加，不要把被拦停的调用当成已落盘。
- **无结果空完成（`reasoningOnlyGuard`）**：拒绝正常结束或触及 token 上限结束、但既无正文又无可用工具调用的回复；因截断被丢弃的工具调用不算可用结果。

> [!NOTE]
> `output-guard` 是基于流式特征的启发式保护：重试后得出简洁回复只说明输出流恢复，实际产物与任务结果仍需单独核对。合理但本身重复度高或载荷很大的场景，调整前先对比预期输出与当前阈值。

## 目标护栏（`goal-guard`）

- **工具层遮蔽 `update_goal`（`modelControl`）**：在每个 Agent 的工具层包住宿主 `update_goal`。模型调用 `pause` 时改记成代码为 `model-paused` 的 `blocked`（界面同样显示停下原因，模型后续可自己恢复）；在宿主不放行目标权限的「继续 / 结束」通知轮，顶层会话直接调用目标服务补上 `edit`、`complete`、`blocked`、`resume`。用户手动触发的 `paused` 不会被模型恢复，子代理也不参与补位。
- **收口规则（`wrapUpGuidance`）**：在具备目标工具的会话里注入收口说明，明确何时该完成、暂停或调整终点，避免把「等用户或等外部动作」当成可继续推进的剩余工作。
- **续跑空转刹车（`stallRounds`）**：直接根据 `session/event` 统计自动续跑轮次。连续 `N` 轮（默认 `3`）没有任何一次成功工具调用，即以 `no-progress` 替模型把活跃目标停在 `blocked` 并附上最后一次工具报错；一旦出现成功工具调用或用户新消息，计数立即清零。

## 运行要求与安装

- **环境**：Node.js `^22.19.0 || >=24.0.0`，pnpm。
- **宿主服务**：DSH 提供 `llm`、`agents`、`tools`、`systemPrompt`（devDependencies 面向 `0.2.2-rc.5`）。

保留仓库中并列的 `tooling/` 目录，在插件目录构建并跑测试：

```sh
cd dsh-guard
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合并链接依赖与 bundle：

```json
{
  "dependencies": {
    "dsh-guard": "link:../../path/to/oh-my-harness/dsh-guard"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-guard"]
    }
  }
}
```

用 DSH 所配的 pnpm 安装 profile 依赖并重启 DSH。bundle 已登记 `output-guard` 与 `goal-guard` 两个条目，不要重复添加。

## 配置

两套配置均为 volatile，在 DSH 设置面板或 profile 补丁中修改后于下一次请求/下一步即时生效：

```yaml
- id: output-guard
  config:
    enabled: true
    autoRetry: true
    maxBlankRun: 2000
    maxToolArgsChars: 50000
- id: goal-guard
  config:
    enabled: true
    modelControl: true
    wrapUpGuidance: true
    stallRounds: 3
```

**`output-guard` 选项**

| 选项 | 默认值 | 说明 |
|---|---|---|
| `enabled` | `true` | 启用流式检查与自动重试；设为 `false` 绕过检查。 |
| `reasoningOnlyGuard` | `true` | 拒绝既无正文也无可用工具调用的结束状态。 |
| `autoRetry` | `true` | 每个 Agent 每轮每步最多带纠正提示重试一次。 |
| `repeatCount` | `8` | 判定循环所需的连续重复次数（`4–20`）。 |
| `minCycleChars` | `4` | 归一化后重复单元的最短长度（`4–128`）。 |
| `maxCycleChars` | `160` | 归一化后重复单元的最长长度（`16–512`）。 |
| `minRepeatedChars` | `64` | 重复段本身的最短总长度（`32–1024`）。 |
| `windowChars` | `1000` | 滑动检查窗口长度（`256–8192`）。 |
| `maxBlankRun` | `2000` | 允许的最大连续空白长度（`500–100000`）。 |
| `maxToolArgsChars` | `50000` | 单次工具调用允许的最大参数字符数（`5000–1000000`）。 |

**`goal-guard` 选项**

| 选项 | 默认值 | 说明 |
|---|---|---|
| `enabled` | `true` | 总开关；关闭时同时停用工具包装、收口提示与空转刹车，关闭期间不累计空转，重开后从零计。 |
| `modelControl` | `true` | `pause` 转为可恢复的 `blocked`，并在无权限通知轮补位 `edit`/`complete`/`blocked`/`resume`。 |
| `wrapUpGuidance` | `true` | 在带目标工具的会话中注入收口指导。 |
| `stallRounds` | `3` | 自动续跑连续多少轮无成功工具调用即停止目标；`0` 表示关闭。 |

如需彻底卸载某个条目，在 profile 补丁里对应 `id` 下设置 `disabled: true`。

## 开发与验证

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# 或一次跑全套：
pnpm run check
```

单元测试使用模拟流片、假宿主与合成载荷验证循环检测、分片边界、空白/参数限制、只重试一次、目标状态补位及空转计数；真实 DSH Session 测试校验被拦下的失败尝试不会写进整理后的会话历史，纠正提示会被保留。

## 许可

MIT。见 [LICENSE](LICENSE)。
