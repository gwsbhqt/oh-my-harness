# agy-python-repl

Use a persistent Python session in Antigravity to review related source files and documents, analyze data, compare results across turns, and run Python skills. The workbench shares `python-repl-core` and the vendored Prime kernel with `dsh-python-repl`.

## Features

- **Stateful Python kernels (`mcp_repl_py_run`, tool `run`)** support top-level `await` and preserve variables and functions in the current conversation. The desktop hook supplies the conversation identity. A missing or conflicting registration stops a call before it can use a different kernel. One server at a time can own a kernel. To load an updated plugin, let existing calls finish and restart the Python REPL (`repl` / `py`) under **Customizations → Installed → MCP Servers**. A new conversation can still be using the earlier server process until it restarts.
- **Output previews & surgical bash summaries** keep complete objects in the kernel. `_BashResult` provides `r.ok`, `r.errors()`, and `r.summary()` (returning `"ok"` on success and extracted failure blocks on failure) so tests/builds never flood context with passing logs. When a stream or the final value exceeds the display budget, the reply labels its capture path. Short streams stay in the result card. Use `await repl.require_complete(r)` on a saved `bash` result to read its complete stdout. For a large stream the helper checks the saved file’s byte count and SHA-256 digest before returning the text. For a failed command, `await repl.require_complete(r, "stderr", check_exit=False)` reads the captured diagnostics. An interrupted command or a missing or damaged capture raises an error. The file for a Python expression contains its displayed representation. When reopening an older search that stored plain lists, rebind saved list names before adding or removing entries. For example, use `paths = files.paths` for a glob result or `rows = hits.matches` for grep. Both names then share subsequent list edits.
- **Analysis libraries (`repl.install`)** install on request into the plugin's Python environment. For example, `await repl.install("openpyxl")` makes the library available to import in the same cell and in later sessions using the same plugin data. uv keeps the versions pinned for the workbench and reports a conflict when a library requires a different version. Use `upgrade=True` for an upgrade. If the result lists `stale` modules, call `kernel_state` with `action="restart"` for the current kernel to load the updated library.
- **Trusted Python skills** prepare the runtime requirements declared in their `pyproject.toml` before the first user cell. Call a documented `skills.<name>` function directly. The launcher installs missing packages in `PLUGIN_DATA/venv` using the workbench constraints. A kernel started outside that environment can use already installed requirements. Older skills without a manifest keep their existing source import.
- **Snapshot persistence (`kernel_state`)**: save and restore serializable Python variables across restarts, including single-underscore names. A list referenced by two names or by a dictionary remains one list after recovery. New snapshots also keep a named openpyxl workbook, worksheet and cell connected. After a restart or a recovery copy containing all three, edits through the cell appear in the workbook. If recovery reports a ZIP archive backed by a closed file, reopen its source file to continue reading. When a variable cannot be saved, the cell reports the number skipped and sample names. The latest snapshot manifest lists every skipped name and its reason. Each save publishes the values and the list of skipped names together. If saving stops before publication, the previous snapshot remains available. If the service exits before replying, start the workbench MCP server again and return to the same conversation and kernel name to check the saved state. A failed or partial restore protects the previous snapshot and reports what happened. To back up or move saved kernels and explicit recovery copies, include `PLUGIN_DATA/snapshots` and `PLUGIN_DATA/recovery` with their hidden directories.
- **Kernel Inspector** shows live variables and cell history in Antigravity’s side pane. From a conversation, `kernel_state(action="history")` shows its recent cells with execution status, output notices, and both execution and total time. Choose **Restart** on the active kernel to save its variables and open them in a fresh Python process. The tool and panel report success after the new process restores them. If a value cannot be saved or restored, the original process stays available and the response identifies the affected variable. **Reset** clears the kernel and deletes its saved snapshot.

Package installation reads your user-level `uv.toml` or the file selected by `UV_CONFIG_FILE`. You can use a private index or local wheel directory from that file. If the file sets `[pip].target`, select a configuration that contains your package sources and leaves the install location to the workbench.

## Keep selected variables after a partial restore

To keep new work while the previous snapshot is protected, pass the names of variables already in the active kernel. For example, `saved = await repl.save_copy("rows", "summary")` saves `rows` and `summary`. The workbench assigns the copy its ID. Check `saved["saved"]` and `saved["skipped"]`. A successful copy has a `copy_id`.

When you return to the same conversation and kernel, `await repl.list_copies()` lists its copies. Use the ID from `saved["copy_id"]` or select an ID from that list. Read `copy = await repl.read_copy(copy_id)`, then `copy.value("rows")` for the saved object. `copy["values"]` holds all the saved objects, including variables named `values`, `failed` or `skipped`. Read `copy.source_copy_id` to get the ID used by that read. Older receipts may have no recorded ID. The `failed` and `skipped` lists explain which names could not be restored or saved.

After a kernel restart, functions in a recovery copy keep using that copy’s data, including edits made in memory. A warning on an older snapshot names functions whose saved inputs could not be linked. They use the current kernel’s globals. Verify their inputs before calling them. If you retained the matching save receipt, `await repl.read_copy(receipt["copy_id"])` reads the original on-disk values. Reapply any later edits separately.

## Requirements

- The launcher uses [uv](https://docs.astral.sh/uv/) to provision Python 3.14 and the locked kernel dependencies. It stores the environment in the plugin data directory.

## Install

### From a pre-built bundle

Open a terminal in the unpacked bundle directory that contains `plugin.json`.

```sh
agy plugin validate . --strict &&
agy plugin install . &&
agy plugin list --json
```

### From the source checkout

From the repository root, build and install a standalone copy for Antigravity. The bundle includes the shared kernel, the skill and the plugin’s rules and hooks.

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir" &&
agy plugin list --json
```

For an update, let active calls finish. Open **Customizations → Installed → MCP Servers** in the desktop app and reload the Python REPL conversation server. A linked checkout uses its updated source when the launcher starts. For a standalone copy, install the rebuilt bundle first. Open a fresh conversation in the target workspace and verify the operation that needed the dependency. For example, in a workspace with the trusted `shot-sheet` skill and two sample images, call `skills.shot_sheet.sheet([("a.png", "A"), ("b.png", "B")], "sample-sheet.png")` once in the first cell. Open the generated PNG and check that both panels appear and its dimensions match the receipt. Use a fresh output path.

To check persistence, set `samples = [3, 5, 8]` in one cell. In the next cell enter `sum(samples)`. The assignment produces no Python output and the sum displays `16`. The MCP also returns structured execution data for programmatic callers. Errors, incomplete output and recovery notices appear alongside the relevant cell.

The first cell binds `read`, `write`, `edit`, `bash`, `glob` and `grep`. With `timeout_seconds` omitted, each selected skill gets up to 900 seconds for dependency preparation and user code gets 60 seconds after startup. An explicit `timeout_seconds` covers waiting for the kernel, preparation and the cell together. Set `repo = Path("sample-project").resolve()` once so that saved paths still identify the same files after a working directory change. `await glob("src/**/*.py", repo)` searches its source tree. Search previews show paths relative to the search directory. When the search root is absolute, each match keeps its absolute `path` so later cells can read the file even after changing directory. `glob` returns the original strings in `result.paths`. Use `[p.name for p in result.iter_paths()]` for filenames. These `Path` objects retain the relative or absolute paths returned by the search. A `grep` hit `m` has a printable `m.location`, a numeric `m.lineNumber`, and the matched source text in `m.line`. `m.path` can be passed to `read` in a later cell.

`await skills.list()` shows unavailable skills first. Inspect the row for its full reason. `await skills.ensure("skill-name")` rechecks the selected skill’s declaration even when its module is already loaded. The result includes `status`, `changed` and `stale`. `ready` means the module can be used. `failed` includes the reason. For `restart_required`, use the returned `kernel_state` action for that kernel, then check the result. A failed skill stays visible in its kernel’s list and Inspector while other skills remain usable. `await skills.retry("skill-name")` is also available to retry a previously failed import.

Use synchronous `repl.vars("repo")` (no `await`; display capped past 20 names) to locate a variable. `repl.preview(result)` and `await repl.preview(result)` show a bounded view of the stored fields of a tool receipt, including a receipt inside a recovery copy. In `await repl.size(result, details=True)`, `length` counts the top-level fields and `chars=None` means the formatted display length is unknown. For the count of retained grep matches, size `result.matches`. Other `repl` helpers (`await repl.helpers(...)`, `await repl.size(value)` / `await repl.size(value, details=True)` for structured `length`/`chars`/`status`, `await repl.require_complete(...)`, `await repl.install(...)`, `await repl.restore_binding(...)`, and copy helpers) use `await`; inspect `repl` or `help(repl)` to see all methods. `entries = await repl.helpers("test")` returns a list of dictionaries with `name`, `signature` and `doc`. Enter `entries` to view the signatures or `entries[0]["name"]` to use one. An explicit query beginning with `_` includes matching user-defined helpers. Keep scratch names inside the function that uses them. Python's `del` removes an individual name you have finished using.

Module names and their aliases are imported again on restart. Keep data added to a module at runtime in its own variable so it survives. A failed save or restore during restart leaves the original kernel available.

When a restored variable shadows a built-in tool, the first cell identifies the affected name. For example, `glob_module = glob` keeps an imported module before `await repl.restore_binding("glob")` restores the file search tool. `print` displays text with the line breaks you supply.

These helpers run locally inside the Python workbench. A `PreToolUse` hook (`agy-python-repl-shell-redirect` in `hooks.json`) redirects ordinary non-daemon `run_command` calls back to `mcp_repl_py_run` (`await bash(...)`, `glob`, `grep`, `read`, `repl.outline`, `repl.read_many`, or direct Python) so large outputs stay out of context and intermediate state persists across turns. Pass `IsDaemon=True` for background daemons, prefix `AGY_HOST_SHELL=1` or `AGY_ACCOUNT=...`, include `# host-shell` in `CommandLine`, run interactive/privileged commands (`sudo`, `vim`, `less`, `tmux`, etc.), or set `AGY_PYTHON_REPL_ALLOW_RUN_COMMAND=1` (or `"enabled": false` on `agy-python-repl-shell-redirect` in `hooks.json`) to run directly on the host shell. Single-file edits and reads continue to use native `read_file`/`edit_file`/`write_file`. Existing conversations receive updated guidance after the host loads the new hooks. A kernel can resume the variables listed in its snapshot after a restart.

See the [agy-use skill](skills/agy-use/SKILL.md) to send messages to an existing desktop conversation and read its replies. Antigravity handles Python tool permissions. For a headless CLI run with an empty answer, inspect `result.denied_actions` and the tool events. The CLI can exit successfully after a tool was denied. [Headless mode](https://antigravity.google/docs/cli/headless/) · [Permissions](https://antigravity.google/docs/permissions/)

Enable `repl/app-bridge` in Antigravity’s Sidecars settings for desktop control. Its default Unix socket lives under the current user’s state directory. For a custom `AGY_USE_SOCKET`, choose a directory owned by and writable only by that user. [Sidecar configuration](https://antigravity.google/docs/sidecars.md)

After binding its socket, the bridge watches its direct launching parent and shuts down normally if that parent disappears, allowing the configured restart policy to start a replacement. Client disconnects and duplicate starts do not interrupt a healthy bridge. A bridge already parented to PID 1 at startup, or owned by a long-lived supervisor, must be terminated normally by that supervisor.

For cross-host handoffs from Antigravity to DSH with a single settled completion notice back to the originating Antigravity conversation, pass `--notify self` in Antigravity shell commands (`ANTIGRAVITY_CONVERSATION_ID`) or `notify="agy:<conversation_id>"` in Python REPL (`skills.dsh_use.send` / `new`), which sends a minimal status-only notice via `agy-use send --wait-receipt` over `bridge.sock` without reading secrets or renaming the target conversation.

## Testing

```sh
cd agy-python-repl
uv run --frozen --python 3.14 python -m unittest discover -s tests -v
uv run --frozen --python 3.14 python -m unittest discover -s skills/agy-use/tests -v
```
