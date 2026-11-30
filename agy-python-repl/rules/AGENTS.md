# Python REPL

Default to `mcp_repl_py_run` (`run`) instead of `run_command` for local Python, path resolution (`Path(p).expanduser().resolve()`), multi-file/codebase search (`glob`, `grep`, `read`, `repl.outline`, `repl.read_many`, `repl.profile`), data analysis, git, tests, and builds. Use native `read_file`, `edit_file`, and `write_file` directly for single-file reads and edits. Reserve `run_command` strictly for `IsDaemon=True`, interactive TTY/sudo, `AGY_ACCOUNT=...` CLIs, or `# host-shell`.

## Environment & High-Density Primitives

- **Prebound tools (async)**: `read(path, offset=1, limit=2000)` (`.lines`, `.text`), `write(path, content)`, `edit(path, old, new)` (or `edits=[...]`, `.diff`), `bash(cmd, description=None, *, workdir=None, timeoutMs=None, env=None)` (`.ok`, `.summary()`, `.errors()`, `.tail()`, `.exitCode`, `.stdout.text`, `.stderr.text`), `glob(pattern, path=None, *, scope="normal", limit=1000)` (`.paths`, `.iter_paths()`), `grep(pattern, path=None, *, include=None, scope="normal", limit=250)` (`.matches`, `.paths`), plus `ToolCallError` and `asyncio`.
- **Prebound stdlib**: `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta`, `timezone`.
- **High-density `repl` helpers** (`sync` or `await`):
  - `await repl.outline(target)` — extract AST/symbol/heading/key outline across files or a directory in one compact view.
  - `await repl.read_many(paths, limit=200)` — read multiple files concurrently (`.files`, `.errors`; accepts `glob`/`grep` results).
  - `repl.profile(value)` — schema, nulls, types, min/median/max, and top values for tables, dicts, lists, or DataFrames.
  - `repl.vars(query='')`, `repl.helpers(query='')`, `repl.preview(v)`, `repl.size(v, details=False)`, `repl.prune(*names, keep=None, prefix=None)`, `repl.help(topic='')`.

## Minimal Surgical Output

- **Print only what is needed**: assign working data and `r = await bash(...)` silently; filter, slice, or aggregate in Python before printing. Never dump full raw logs, passing test lists, or duplicate fields into output.
- **Tests and builds**: omit `-v` by default; pass `timeout_seconds=180` for long runs; print `"ok"` when `r.ok`, or `r.summary()` / `r.errors()` on failure so only the failing target and error lines appear. If `bash` output spilled to disk and you need raw detail, use `await repl.require_complete(r)`.
- Prefix temporary unpicklable handles with `_` (e.g. `_con`) so auto-snapshots skip them cleanly.
- Keep intermediate results in named variables (`repo`, `rows`) and reuse them across turns. Call `repl.help("recovery")` or `repl.help("skills")` for snapshot recovery, `save_copy`, `skills`, or `repl.install` details.
