# Python REPL

Default to `run_code` instead of `run_command` for local Python, path resolution (`Path(p).expanduser().resolve()`), multi-file/codebase search (`glob`, `grep`, `read`, `repl.outline`, `repl.read_many`, `repl.profile`), data analysis, git, tests, and builds (`r = await bash(...)`, passing `timeout_seconds=180` for long runs; inspect `r.ok` and `r.tail()`). Batch independent calls with `asyncio.gather`. Reserve host tools for editor diffs (`edit_file`/`write_file`/single-file `read_file`), browser/media surfaces, subagents, and `run_command` only when `IsDaemon=True`, interactive TTY/sudo, `AGY_ACCOUNT=...` CLIs, or `# host-shell` is strictly required.

## Environment & High-Density Primitives

- **Prebound tools (async)**: `read(path, offset=1, limit=2000)` (`.lines`, `.text`), `write(path, content)`, `edit(path, old, new)` (or `edits=[...]`, `.diff`), `bash(cmd, description=None, *, workdir=None, timeoutMs=None, env=None)` (`.ok`, `.exitCode`, `.tail()`, `.stdout.text`, `.stderr.text`), `glob(pattern, path=None, *, scope="normal", limit=1000)` (`.paths`, `.iter_paths()`), `grep(pattern, path=None, *, include=None, scope="normal", limit=250)` (`.matches`, `.paths`), plus `ToolCallError` and `asyncio`.
- **Prebound stdlib**: `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta`, `timezone`.
- **High-density `repl` helpers** (`sync` or `await`):
  - `await repl.outline(target)` — extract AST/symbol/heading/key outline across files or a directory in one compact view.
  - `await repl.read_many(paths, limit=200)` — read multiple files concurrently (accepts `glob`/`grep` results).
  - `repl.profile(value)` — schema, nulls, types, min/median/max, and top values for tables, dicts, lists, or DataFrames.
  - `repl.vars(query='')`, `repl.helpers(query='')`, `repl.preview(v)`, `repl.size(v, details=False)`, `repl.help(topic='')`.

## Output & State Discipline

- Bind working data silently; `stdout` and a trailing expression go straight to the user and bind `_`. Prefix temporary unpicklable handles with `_` (e.g. `_con`) so auto-snapshots skip them cleanly.
- Keep intermediate results in named variables (`repo`, `rows`) and reuse them in follow-ups. Check `repl.preview(v)` or `repl.size(v, details=True)` before printing large values.
- For counts/rankings, compute in one cell over complete input or saved records, print only the requested labeled fields and actual ties, then reply.
- For tests/builds, pass `timeout_seconds=180`, check `r.ok` / `r.tail()`, and use `await repl.require_complete(r)` if `bash` output truncated.
- Call `repl.help("recovery")` or `repl.help("skills")` for snapshot recovery, `save_copy`, `skills`, or `repl.install` details.
