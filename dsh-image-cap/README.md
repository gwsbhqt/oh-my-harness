中文 | [English](README.en.md)

# dsh-image-cap

[← oh-my-harness](../README.md)

限制发给模型的单张图片长边与单次请求携带的图片总数，避免多图会话因超过模型服务商单边像素或张数红线而被拒收。

例如 Anthropic 在单次请求超过 20 张图时会收紧单边像素上限（`2000px`）。长会话里不断累积截图时，原本 `4800×800` 的请求目标会触发服务端校验失败；同时每轮重传几十张历史截图也会持续抬高请求体积与缓存失效频率。

## 它做什么

插件在宿主的面积、字节与编码策略之上补两层约束，不处理像素本身，也不引入原生图片依赖：

- **长边收紧（`patchAttachments`）**：包装宿主 `attachments.readImageRequest`。当图片原始尺寸和路由选定的目标长边都超过 `maxLongEdge` 时，调用宿主 `longEdgeDimensions()` 计算更小目标（例如 `4800×800` 在 `2000` 上限下收紧为 `2000×333`）；原本更小的目标和字节预算保持不变。
- **按批次省略旧图（`patchLlm`）**：包装 `llm.adapterStream`，同时覆盖 `llm.stream()` 与 `preparedCall.stream()` 两条路径。保留图片块超过线路上限时，按实际步长 `min(imageCountQuantum, maxImages)` 将最旧的一批图片在**本次请求副本**中标为 `offloaded`，交给宿主 `projectOffloadedImages()` 生成带附件路径的文字占位。

按批次（默认 `8` 张）而不是逐张省略，是为了稳定请求前缀、保护 KV 缓存：

```text
假设线路上限 = 30，裁剪步长 = 8：
- 31 张图片 → 省略最旧 8 张，保留最新 23 张
- 38 张图片 → 仍省略同样的最旧 8 张（历史前缀不变）
- 39 张图片 → 省略扩展到最旧 16 张
- 上限 = 1、步长 = 8 → 实际步长取 min(8, 1) = 1，两张图时保留最新 1 张
```

会话历史中的原始消息与附件文件不受影响；模型需要回看已省略的旧图时，可通过占位提示里的只读路径用宿主文件工具读取。若读取配置或生成占位失败，插件透传原请求；外部工具自行发起的网络请求不由本插件拦截。

## 安装

需要兼容的 DeepSeek Harness（提供 `attachments` 与 `llm` 服务）、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合入依赖与 bundle：

```json
{
  "dependencies": {
    "dsh-image-cap": "link:../../path/to/oh-my-harness/dsh-image-cap"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-image-cap"]
    }
  }
}
```

用 DSH 支持的 pnpm 安装依赖，校验 profile 后重启 DSH。bundle 已登记 `id: image-cap`，不要在 profile 中重复手写 `insert`。

## 配置

四个字段均为 `volatile`，在 DSH 设置页卡片或 profile 补丁里修改后立即对后续请求生效：

```yaml
- id: image-cap
  config:
    maxLongEdge: 2000
    maxImagesPerRequest: 16
    imageCountQuantum: 8
    providerMaxImages:
      example-provider: 20
```

| 字段 | Schema 默认值 | Bundle 默认值 | 说明 |
| --- | --- | --- | --- |
| `maxLongEdge` | `2000` | `2000` | 目标长边上限（像素，最小 `1`）；仅收紧不放大 |
| `maxImagesPerRequest` | `30` | `16` | 全局单次请求图片张数上限（最小 `1`）；bundle 取较低值以减少重复传图 |
| `imageCountQuantum` | `8` | `8` | 每批省略张数（最小 `1`，不超过当前线路上限）；设为 `1` 可减少额外省略 |
| `providerMaxImages` | `{}` | `{}` | 按真实 provider ID 单独覆盖张数上限（各值最小 `1`） |

禁用整个插件时在 `id: image-cap` 上设 `disabled: true`。

## 验证与维护

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check
```

测试直接调用宿主的 `longEdgeDimensions()` 与 `projectOffloadedImages()`，并在真实 Cordis 服务与挂载在真实 LLM 运行时的记录适配器上校验原型方法遮蔽、热重载、卸载恢复以及 `stream()` / `preparedCall.stream()` 双入口。`adapterStream` 为宿主内部方法，DSH 升级后应重跑 `pnpm run check` 确认约定未变；宿主原生提供这两项限制时移除本插件。

## 许可

MIT。见 [LICENSE](LICENSE)。
