[中文](README.md) | English

# dsh-runtime

[← oh-my-harness](../README.en.md)

Startup host hook for DeepSeek Harness: hydrates the host process with the user's login-shell environment and proxy settings, redirects atomic saves through symlinks so dotfiles links stay intact, and normalizes `cordis.patch.*.yml` formatting.

When DSH is launched from Dock or a launcher, it often inherits only `/usr/bin:/bin:/usr/sbin:/sbin`, breaking CLI lookups and proxy routing. Meanwhile, DSH saves config via temp-file atomic `rename`, replacing dotfiles symlinks (such as `.credentials.yaml -> .credentials.main.yaml`) with plain files and leaving cosmetic YAML diffs in the GUI.

## How it works

1. **Login-shell environment & proxy sync (`applyLoginEnvironment`, skipped on `win32`)**:
   - Runs the account's registered login shell (`os.userInfo().shell`) once with `-l -c 'env -0'` from a clean base plus `launchctl getenv` proxy variables.
   - Merges missing or updated variables into `process.env`, drops launcher-only proxy vars, patches the host `launchEnvironment` snapshot, and reinstalls `@deepseek-ai/dsh-http-proxy` from login-shell proxy settings. `DSH_*`, `ELECTRON_*`, and transient shell vars are left untouched.
2. **Symlink write-through & patch normalization (`applyConfigWrite` + `applyPatchWatcher`)**:
   - Wraps `node:fs/promises.rename` (calling `syncBuiltinESMExports()`). When a DSH temp save (`<name>.*.tmp` or `.<name>.*.tmp`) targets a symlink, resolves the link chain (copying across filesystems if `EXDEV`) and renames onto the underlying target file so the symlink stays intact.
   - Before writing `cordis.patch.*.yml` — and on startup / directory watch for out-of-band writes — runs an idempotent line-level normalizer (`dshVolatile`) that strips redundant quotes, normalizes flow-sequence spacing, and expands `\U` emoji escapes while preserving comments, tags, and block scalars.

## Boundaries

- Login environment is probed once at plugin load; on failure it logs a warning and keeps the launcher environment.
- Symlink write-through wraps `node:fs/promises.rename` only (not sync or callback variants).
- Normalization lives solely in this plugin with no accompanying git filter; manual edits while DSH is stopped are normalized on next startup.

## Installation and configuration

Requires a compatible DeepSeek Harness installation, Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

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

The bundle entry ID is `runtime`, with no runtime configuration options. To disable it:

```yaml
- id: runtime
  disabled: true
```

## Verification

`pnpm run check` runs typechecking, build, and unit tests covering login-env parsing, snapshot and proxy precedence, write-through across multi-level/dangling/cyclic symlinks and `EXDEV` fallbacks, unload restoration, and idempotent YAML normalization with watcher backoff.

## License

MIT. See [LICENSE](LICENSE).
