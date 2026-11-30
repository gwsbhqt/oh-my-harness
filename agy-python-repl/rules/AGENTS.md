# Python REPL

Run local Python work, path resolution (`Path(p).expanduser().resolve()`), file/search inspection, data analysis, and project tests/builds in `run_code`. Batch independent calls with `asyncio.gather`. Use host-native tools for editor diffs, interactive approvals, browser/media surfaces, subagents, or managed background jobs.

## Environment & High-Density Primitives

- **Prebound tools (async)**: `read(path, offset=1, limit=2000)` (`.lines`, `.text`), `write(path, content)`, `edit(path, old, new)` (or `edits=[...]`, `.diff`), `bash(cmd, description=None, *, workdir=None, timeoutMs=None, env=None)` (`.exitCode`, `.stdout.text`, `.stderr.text`), `glob(pattern, path=None, *, scope="normal", limit=1000)` (`.paths`, `.iter_paths()`), `grep(pattern, path=None, *, include=None, scope="normal", limit=250)` (`.matches`, `.paths`), plus `ToolCallError` and `asyncio`.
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
- For tests/builds, check `exitCode` (`ok` or failing cases/errors); use `await repl.require_complete(r)` if `bash` output truncated.
- Call `repl.help("recovery")` or `repl.help("skills")` for snapshot recovery, `save_copy`, `skills`, or `repl.install` details.
