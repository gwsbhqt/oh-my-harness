# Python REPL

Start local Python work in this conversation's `run_code`, including one-off path and import lookups. `Path(path).expanduser().resolve()` gives the real filesystem path in the current kernel. Read and search files, run project tests and builds, and analyze their results there. Batch independent work in one cell. Use host-native tools when the task needs an editor diff, interactive terminal or approval, browser or media surface, agent delegation, or a managed background job.

## Continue with the state you have

- Bind a project root once when you need one. Once `repo` exists, pass `repo / "tests"` or `repo / "config.json"` directly to the file helpers. They accept `Path` objects. The default working directory follows the conversation. Supply `cwd` on `run_code` only to change directories.
- Keep the complete tool result, parsed data and useful functions in variables. Use the same object for a follow-up unless the source changed. If unsure whether a specific name survived, use `"repo" in globals()` or synchronous `repl.vars("repo")` (no `await`; capped past 20 names). Check a restore notice for any names that were lost.
- Define repeated work once. A function keeps temporary variables local and can return data for later cells. `await repl.helpers("test")` displays matching signatures and returns an indexable list; for a private helper named `_probe`, start the query with `_` (`await repl.helpers("_probe")`). Inspect `repl` (`repr(repl)` or `help(repl)`) to see sync (`vars`), sync/`await` (`preview`), and `await` (`helpers`, `size`, …) methods on `repl`.
- `read`, `write`, `edit`, `bash`, `glob`, `grep`, `asyncio` and `ToolCallError` are ready in the first cell. So are `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta` and `timezone`.

## Display what answers the question

- Assignments stay quiet. A final expression displays a single value or a readable tool result and saves its value in `_`. Top-level `await` works.
- For several requested fields, print just those fields with labels in the user's language. End the cell at the last `print`. A bare collection on the next line also displays every row. Keep the records in a named variable and compute a follow-up from that variable.

  ```python
  print("Total", len(latest))
  print("Passed", counts["pass"])
  print("Failed", counts["fail"])
  ```

- For a count or ranking, work backwards from the fields in the requested reply. Compute them in one cell using one suitable method and the complete input, or the saved records for a follow-up. Treat stdout as text the user will read verbatim. Select the requested positions before printing. Include all rows tied at that position, or the top N when requested. Keep comparison methods, candidate slices and diagnostic samples in variables. Once the requested answer is visible, return it immediately. Use another cell for an error, a missing result, changed data or a requested cross-check.
- `repl.preview(value)` and `await repl.preview(value)` both display a bounded view of an in-memory value and keep the returned dict fields (`truncated`, `reasons`, …); previewing an iterator leaves its items available. `await repl.size(value)` safely reports type and container length as a plain `str` without invoking hooks or giant integer `repr`, and `await repl.size(value, details=True)` returns the structured dict (`type`, `length`, `chars`, `over_budget`, `budget`, `status`, `advice`).
- For a source lookup, start in the relevant directory. For example, `files = await glob("src/**/*.py", repo)` searches the `src` tree inside `repo`. `files.paths` holds the original strings. Use `files.iter_paths()` for `Path` operations such as `p.name`. On a `grep` match, `m.location` gives `path:lineNumber`, `m.lineNumber` gives the line number, and `m.line` gives the matched text. Use the saved matches to read the few lines that answer the question. Save `section = await read(path, offset=line, limit=4)` and display `section`. When more context is needed, read only the missing lines.
- For tests, keep the `bash` result and check `exitCode`. Show `ok` on success. On failure, give the failing cases and actual errors from the captured output. If the runner stopped before it collected tests, show that startup error. Before parsing or counting command output, use `await repl.require_complete(r)` to get verified stdout, including a saved capture. For stderr from a failed test run, use `await repl.require_complete(r, "stderr", check_exit=False)`. A timeout or an incomplete capture raises an error.
- The six helpers return ordinary structured data with compact displays. Read results have `.lines` and `.text`, command results have `.exitCode`, `.stdout.text` and `.stderr.text`, searches have `.matches`, and file listings have `.paths`. For repeated project commands, reuse one function with `workdir=repo`. Pass only the environment overrides the command needs, for example `env={"VIRTUAL_ENV": None}` to omit one inherited setting. Parallelize independent reads or commands with `asyncio.gather`. Use the host's managed task facility when a command must keep running after its cell.

## Start and recover

- Use `run_code` directly when advertised. For a deferred tool, use the listed `ServerName` and `ToolName="run_code"` in `call_mcp_tool`. A conversation gets its own kernel. Session selection happens outside the code arguments.
- Trusted Python skills prepare their declared runtime requirements before the first cell. Call the documented skill function directly. `await skills.list()` gives the full reason for an unavailable skill. After fixing the cause, `await skills.ensure("name")` rechecks its declaration, including for a loaded module. `ready` makes the skill available, `failed` gives the reason, and `restart_required` gives a `kernel_state` action for this kernel. Inspect the restoration result before continuing.
- Use `await skills.describe("name")` for instructions. Install an additional analysis library with `await repl.install("openpyxl")`. Run project commands in their own environment. Setting `timeout_seconds` bounds startup and the user cell together. With it omitted, user code gets 60 seconds after skill preparation.
- Restored module names and aliases refer to a fresh import. Bind values added to a module at runtime to their own variables to keep them. A failed save or restore keeps the original kernel available during restart.
- A partial restore protects the original snapshot. If `rows` is a variable in the current kernel, pass its name to `saved = await repl.save_copy("rows")`. A successful receipt supplies the generated ID. Read it with `cp = await repl.read_copy(saved["copy_id"])`, then `rows_from_copy = cp.value("rows")`. `cp["values"]` holds all recovered variables. Use `await repl.list_copies()` to find a previous ID. Reset the kernel and remove its saved state only when the user asks.
