[中文](README.md) | English

# dsh-history-cap

[← oh-my-harness](../README.en.md)

Cap the number of raw history records delivered to the DSH UI in a single response so opening a session with a massive tool-heavy turn does not freeze the interface. This bounds UI history delivery only; it does not alter stored session files or model context.

## How it works

DSH's history controller can return an entire turn as a single page. Even in a short conversation, one turn packed with thousands of tool events produces an oversized initial `follow` snapshot when opened.

The plugin patches `page`, `events`, and `follow` on the `sessionController` instance:

- Any response exceeding `DEFAULT_MAX_HISTORY_RECORDS` (`1000`, defined in source) keeps only the newest `1000` records and sets `hasMore: true`.
- The UI's existing **Load earlier** action walks backward through older records without gaps (counted per record, not per turn or chat bubble).
- For `follow` streams, only the initial `snapshot` frame is capped; subsequent live event frames pass through untouched.
- On unload, instance wrappers are removed if still owned by this plugin, restoring inherited controller methods.

## Requirements and installation

Requires a compatible DeepSeek Harness installation (providing `sessionController`), Node.js `^22.19.0 || >=24.0.0`, and pnpm, with the shared `tooling/` directory kept alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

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

Install profile dependencies using DSH's supported pnpm, validate the profile, and restart DSH. The bundle entry ID is `history-cap`. There are **no runtime configuration fields** (the `1000`-record cap is a source constant). Disable the plugin via profile patch:

```yaml
- id: history-cap
  disabled: true
```

Code edits require rebuilding and restarting DSH; refreshing the UI alone does not reload host plugins.

## Development and verification

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check
```

Tests construct a `24000`-record synthetic turn and verify initial capping, gap-free backward pagination, stream cancellation propagation, live frame pass-through, and unload restoration.

After deployment, switch between a normal session and a large session in the UI and actively page backward with **Load earlier** (the button's presence alone is not proof, as ordinary pagination also renders it). Re-run checks after any DSH upgrade, and retire this plugin once DSH caps raw history responses natively.

## License

MIT. See [LICENSE](LICENSE).
