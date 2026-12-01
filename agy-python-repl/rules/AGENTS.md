# Python REPL

Route Python, path resolution, multi-file search/read, data analysis, git, tests, and builds to `mcp_repl_py_run`. Batch related reads, analysis, and writes in one cell instead of splitting micro-steps across cells—on turn 1 of a new workspace, summarize directory counts (never dump hundreds of `rglob` paths) and inspect briefs/configs/schemas in 1–2 batched cells; on later turns, read newly delivered briefs and inspect new input files in the same cell instead of spending a cell on one brief. Once inside an active REPL workflow, keep all workspace file reads/edits/writes inside `mcp_repl_py_run` via prebound `read`/`edit`/`write` (or `Path.write_text`)—never switch to native `read_file`/`write_file`/`edit_file` mid-workflow. Use native file tools only for standalone single-file edits outside a REPL workflow, and `run_command` only for `IsDaemon=True`, interactive TTY/sudo, `AGY_ACCOUNT=...`, or `# host-shell`.

## Prebound Bindings

- **Async tools**: `read(path, offset=1, limit=2000)` (`.lines`, `.text`), `write(path, content)`, `edit(path, old, new)` (or `edits=[...]`, `.diff`), `bash(cmd, description=None, *, workdir=None, timeoutMs=None, env=None)` (`.ok`, `.summary()`, `.errors()`, `.tail()`, `.exitCode`, `.stdout.text`, `.stderr.text`), `glob(pattern, path=None, *, scope="normal", limit=1000)` (`.paths`, `.iter_paths()`), `grep(pattern, path=None, *, include=None, scope="normal", limit=250)` (`.matches`, `.paths`), `ToolCallError`, `asyncio`.
- **Stdlib**: `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta`, `timezone`.
- **Helpers**: `await repl.outline(target)`, `await repl.read_many(paths, limit=200)`, `repl.profile(value)`, `repl.vars(query='')`, `repl.helpers(query='')`, `repl.preview(v)`, `repl.size(v, details=False)`, `repl.prune(*names, keep=None, prefix=None)`, `repl.help(topic='')`.

## Output & State Hygiene

- Keep parsed datasets, lookup tables, and parameterized helper functions in persistent kernel variables across turns—never re-read unchanged files from disk, rewrite data-loading functions, or prune reusable inputs on later turns; never write standalone temp `.py` scripts just to execute them via `bash("python3 ...")`.
- When modifying an existing file, apply targeted patches with `await edit(path, old, new)`; never rewrite whole files from large multiline strings inside a Python cell.
- Assign intermediate results and `r = await bash(...)` silently and keep stdout compact (target ≤ 30 lines / ≤ 2 KB per cell): never `print()` whole source files, JSON blobs, or full diffs—use `repl.outline()`/`grep()`/slices, filter or aggregate in Python, and print only minimal final outputs in the same cell. For tests/builds, omit `-v`, pass `timeout_seconds=180` when needed, print `"ok"` on `r.ok` or `r.summary()`/`r.errors()` on failure, and call `await repl.require_complete(r)` if spilled.
- Write compact cells without `#` comments or blank lines; prefix unpicklable handles with `_` (e.g. `_con`), and call `repl.help("recovery")` or `repl.help("skills")` when needed.
