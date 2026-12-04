[中文](README.md) | English

# dsh-grep-scope

[← oh-my-harness](../README.en.md)

Add `scope: "all"` to DSH file search so agents can inspect hidden and `.gitignore`d files without modifying the host package, while keeping dependency trees, minified outputs, and `.asar` archives from breaking the call.

DSH's built-in `grep` skips hidden directories and ignored files. When inspecting dotfiles, `.config`, `.agents`, or build artifacts, agents either miss files and wrongly conclude they do not exist, or blow past raw-output limits inside `node_modules` and minified bundles.

## How it works

The plugin wraps the `grep` and `glob` tools provided by `@deepseek-ai/dsh-tool-fs-search` per agent via `decorateProviderTools`:

- **Explicit search scopes (`grep`)**:
  - `scope: "normal"` (default): honors ignore rules and skips hidden paths.
  - `scope: "all"`: passes `--hidden --no-ignore` to ripgrep, searching hidden and ignored paths while still excluding `.git`, `.hg`, `.svn`, and `.jj`.
- **Dependency and cache exclusions**: Automatically skips `node_modules`, `.venv`, `site-packages`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, and `.tox` unless `path`, `pattern`, or `include` explicitly names one, reporting omitted folders in `skippedDirectories`.
- **Graceful caps instead of hard failures**: Stops ripgrep at `10 MB` (`EARLY_STOP_BYTES = 10_000_000`) and returns complete matches collected so far with `outputCapped: true` and the top 5 busiest directories; clips matched lines at `2000` bytes (`clippedLines: true`); retains partial matches when some paths fail with `exit 2` permission/not-found errors and reports them in `unreadable`.
- **`app.asar` archive support**: Both `grep` and `glob` extract Electron `.asar` archives into read-only copies and search them alongside `app.asar.unpacked`. Subsequent `read` calls targeting an `.asar` path are intercepted and redirected to the readable copy path.

## Installation

Requires a compatible DeepSeek Harness installation (tested against `0.2.2-rc.5`), Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-grep-scope": "link:../../path/to/oh-my-harness/dsh-grep-scope"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-grep-scope"]
    }
  }
}
```

The bundle ships `cordis.patch.yml` registering `id: grep-scope`; do not add a duplicate `insert`. There are no runtime configuration options.

## Dependencies and upgrade notes

Requires no external services; depends on host `@deepseek-ai/dsh-tool-fs-search`, `dsh-subprocess`, `@vscode/ripgrep`, and result-saving hooks. An empty `matches: []` result scopes strictly to the selected `scope` and readable paths.

Re-run `pnpm run check` after any DSH upgrade and verify `scope: "all"` in a real workspace containing hidden and ignored files.

## License

MIT. See [LICENSE](LICENSE).
