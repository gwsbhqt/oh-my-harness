# Python REPL

Route Python, path resolution, multi-file search/read, data analysis, git, tests, and builds to `mcp_repl_py_run`. Use native `read_file`/`edit_file`/`write_file` for single-file edits, and `run_command` only for `IsDaemon=True`, interactive TTY/sudo, `AGY_ACCOUNT=...`, or `# host-shell`.

## Prebound Bindings

- **Async tools**: `read(path, offset=1, limit=2000)` (`.lines`, `.text`), `write(path, content)`, `edit(path, old, new)` (or `edits=[...]`, `.diff`), `bash(cmd, description=None, *, workdir=None, timeoutMs=None, env=None)` (`.ok`, `.summary()`, `.errors()`, `.tail()`, `.exitCode`, `.stdout.text`, `.stderr.text`), `glob(pattern, path=None, *, scope="normal", limit=1000)` (`.paths`, `.iter_paths()`), `grep(pattern, path=None, *, include=None, scope="normal", limit=250)` (`.matches`, `.paths`), `ToolCallError`, `asyncio`.
- **Stdlib**: `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta`, `timezone`.
- **Helpers**: `await repl.outline(target)`, `await repl.read_many(paths, limit=200)`, `repl.profile(value)`, `repl.vars(query='')`, `repl.helpers(query='')`, `repl.preview(v)`, `repl.size(v, details=False)`, `repl.prune(*names, keep=None, prefix=None)`, `repl.help(topic='')`.

## Output & State Hygiene

- Assign intermediate results and `r = await bash(...)` silently; filter or aggregate in Python before printing. For tests/builds, omit `-v`, pass `timeout_seconds=180` when needed, print `"ok"` on `r.ok` or `r.summary()`/`r.errors()` on failure, and call `await repl.require_complete(r)` if spilled.
- Prefix unpicklable handles with `_` (e.g. `_con`), reuse named variables across turns, and call `repl.help("recovery")` or `repl.help("skills")` when needed.
