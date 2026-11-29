[中文](README.md) | English

# dsh-image-cap

[← oh-my-harness](../README.en.md#components) · [Tutorial](../docs/dsh-image-cap.en.md)

**In short:** Limits the size and number of images sent to the model.

Apply a long-edge limit and an image-count budget to model requests in DeepSeek Harness (DSH). This complements the host's image area, byte, encoding, and cache policies. It does not process pixels itself or add a native image dependency.

## Requirements and installation

Requires a compatible DeepSeek Harness (DSH) installation with the attachment service and LLM adapter runtime, Node.js `^22.19.0 || >=24.0.0`, and pnpm. The package manifest records the host dependency versions used by the offline tests. Keep the shared `tooling/` directory alongside this plugin in the containing repository. This source directory is not a standalone build project.

From this plugin directory:

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Merge a linked dependency and bundle into your DSH profile's package manifest:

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

Replace the example link with a path relative to your profile directory. Install the profile's dependencies using the pnpm version supported by DSH, validate the profile if a startup checker is available, and restart DSH. The bundle registers its entry; do not insert a duplicate entry.

## Behavior and relationship to DSH

For an image whose request target exceeds `maxLongEdge`, the plugin asks the host's `longEdgeDimensions()` function for a smaller target, then forwards it to the host attachment service. DSH still performs the resize and encoding. Existing smaller targets and byte budgets stay intact. A synthetic 4800-by-800 image with a 2000-pixel edge limit becomes a 2000-by-333 target.

For requests through `llm.stream()` or `preparedCall.stream()`, the plugin counts retained image blocks before adapter invocation. If the count exceeds the provider's configured budget, it marks the oldest images as offloaded and uses DSH's own projection to produce text placeholders with attachment information. The original session messages and attachments remain unchanged. Omitted images are absent from that model request; viewing them again requires the host's attachment-reading tools.

The batch size is the smaller of the configured quantum and the route’s image limit. With a limit of 1 and a configured quantum of 8, a two-image request omits the first image and passes the newest image to the host. With a limit of 30 and a quantum of 8, requests with 31 and 38 images both omit the oldest 8. At 39 images they omit the oldest 16. Appending images within one batch preserves the history prefix.

The host still applies model capabilities and route budgets to the remaining images. Text-only models receive attachment descriptions. The pi-ai and DeepSeek adapters check their own image count and byte limits and can request further omissions. When the host's image offload recovery plugin is active, it records those omissions in the session before retrying. External tools handle their own requests. The plugin passes the original request through if resolving settings or projecting images fails. It logs a warning if the host method for the count limit is missing.

This is a configurable policy, not a universal provider limit or a guarantee that a provider accepts a request. Choose limits that fit your provider and quality needs. Lower long-edge limits reduce image detail; lower count limits remove older visual context from each request.

## Configuration

Override the existing entry in your profile patch, or use its settings card in the DSH Web UI:

```yaml
- id: image-cap
  config:
    maxLongEdge: 2000
    maxImagesPerRequest: 16
    imageCountQuantum: 8
    providerMaxImages: {}
```

All four fields are volatile and apply to subsequent calls without remounting. The bundle's count budget is deliberately lower than the schema default; existing defaults are not changed by this documentation.

| Setting | Schema default | Shipped bundle value | Meaning |
| --- | --- | --- | --- |
| `maxLongEdge` | `2000` | `2000` | Maximum target long edge in pixels, minimum 1. Applies through the attachment service. |
| `maxImagesPerRequest` | `30` | `16` | Global request image count budget, minimum 1. The lower bundle value reduces repeated image transfer. |
| `imageCountQuantum` | `8` | `8` | Offloading batch size, at least 1 and capped at the current route’s image limit. |
| `providerMaxImages` | `{}` | `{}` | Count budget by actual provider ID; each value is at least 1. Missing IDs use the global count budget. |

Profile overrides take precedence over the bundle. To disable the entire plugin, set `disabled: true` on `id: image-cap`. Code changes require rebuilding and restarting DSH.

## Development and verification

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# All three:
pnpm run check
```

Image sizes, provider IDs, and attachment references in tests are synthetic. The tests call the host's real dimension and offloaded-image projection functions. Real Cordis services check wrapper ownership, prototype methods, hot reload, and unloading. A recording adapter attached to the real LLM runtime verifies both request entry points without calling an external model. These checks do not measure live provider limits, upload savings, or GUI rendering.

The source depends on host internal method shapes. Run the contract tests after upgrading DSH. Remove the plugin when host policies provide both equivalent limits.

## License

MIT. See [LICENSE](LICENSE).