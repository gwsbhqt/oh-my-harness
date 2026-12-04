[中文](README.md) | English

# dsh-image-cap

[← oh-my-harness](../README.en.md)

Cap per-image long-edge dimensions and total images per model request so multi-screenshot sessions do not trigger provider rejections or blow up request payloads.

Providers enforce strict multi-image limits (for example, Anthropic's `2000px` long-edge cap when a request carries more than 20 images). Without capping, a `4800×800` screenshot target fails server validation, and accumulating dozens of screenshots repeatedly invalidates prefixes or inflates transfer size.

## How it works

The plugin layers two policies onto DSH's existing attachment and LLM adapter pipelines without touching pixels or adding native image dependencies:

- **Long-edge tightening (`patchAttachments`)**: Wraps `attachments.readImageRequest`. When both the source image and the host's chosen target exceed `maxLongEdge`, it computes a tighter target via DSH's `longEdgeDimensions()` (e.g., `4800×800` becomes `2000×333`). Targets that are already smaller and existing byte budgets stay intact.
- **Batched oldest-image offloading (`patchLlm`)**: Wraps `llm.adapterStream`, covering both `llm.stream()` and `preparedCall.stream()`. When retained image blocks exceed the active provider budget, it marks the oldest batch in the **per-request copy** as `offloaded` and delegates placeholder generation (`projectOffloadedImages()` / `offloadedImageText()`) to DSH, including a read-only file path so the model can re-read omitted images via file tools.

Offloading in batches (default `8`) rather than one image at a time keeps the prompt prefix stable for KV cache reuse:

```text
Example with route budget = 30, imageCountQuantum = 8:
- 31 images -> omits oldest 8, keeps newest 23
- 38 images -> omits the same oldest 8 (prefix stays unchanged)
- 39 images -> omission grows to oldest 16
- budget = 1, quantum = 8 -> effective batch is min(8, 1) = 1, keeping the newest image
```

Original session messages and stored attachments are never mutated. If policy resolution or placeholder projection fails, the original request passes through untouched. External tools making their own HTTP requests are outside this hook.

## Requirements and installation

Requires a compatible DeepSeek Harness installation (providing `attachments` and `llm`), Node.js `^22.19.0 || >=24.0.0`, and pnpm, with the shared `tooling/` directory kept alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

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

Install profile dependencies with DSH's supported pnpm, validate the profile, and restart DSH. The bundle registers `id: image-cap`; do not add a duplicate `insert` entry.

## Configuration

All four fields are `volatile` and apply to subsequent calls immediately via the DSH Web UI settings card or a profile override:

```yaml
- id: image-cap
  config:
    maxLongEdge: 2000
    maxImagesPerRequest: 16
    imageCountQuantum: 8
    providerMaxImages:
      example-provider: 20
```

| Key | Schema default | Bundle value | Meaning |
| --- | --- | --- | --- |
| `maxLongEdge` | `2000` | `2000` | Max target long edge in pixels (`>= 1`); tightens only |
| `maxImagesPerRequest` | `30` | `16` | Global per-request image cap (`>= 1`); bundle uses a tighter default |
| `imageCountQuantum` | `8` | `8` | Offload batch size (`>= 1`, capped at the active route limit); set `1` to minimize extra omissions |
| `providerMaxImages` | `{}` | `{}` | Per-provider count overrides keyed by actual provider ID (`>= 1` each) |

Set `disabled: true` on `id: image-cap` to disable the plugin.

## Development and verification

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check
```

Tests exercise DSH's real `longEdgeDimensions()` and `projectOffloadedImages()` functions and verify prototype method patching, hot reload, unload restoration, and both `stream()` and `preparedCall.stream()` entry points against real Cordis services and a recording adapter. Because `adapterStream` is a host internal, re-run `pnpm run check` after upgrading DSH, and retire this plugin once DSH ships both limits natively.

## License

MIT. See [LICENSE](LICENSE).
