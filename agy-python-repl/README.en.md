[中文](README.md) | English

# agy-python-repl

[← oh-my-harness](../README.en.md) · [Shared kernel core](../python-repl-core/README.en.md)

> Persistent Prime Python kernel and side-pane inspector for Antigravity: variables and helpers persist across turns, multi-file search and test runs stay inside local Python, and only compact evidence enters chat.

In Antigravity's 48-turn long-horizon benchmark (latest [`round-005`](../benchmarks/python-repl/results/round-005/README.md), vs [`round-001`](../benchmarks/python-repl/results/round-001/README.md)), both standard tools and Python REPL scored `48/48`. Across iterations (`714e9ff → d3e2068`), `agy-python-repl` cut top-level tool calls from `273` to **`120` (`-56.0%`)**, model steps from `236` to **`168` (`-28.8%`)**, cache-read tokens from `18.0M` to **`7.98M` (`-55.6%`)**, output tokens from `173.3k` to **`121.8k` (`-29.7%`)**, and tool errors from `8` to **`0` (`-100%`)**, while lowering total wall time to **`906s`** (**`-22.9%`** faster than standard tools, **`-45.1%`** vs the initial baseline).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/repl-evolution-dark.en.svg">
  <img alt="AGY Python REPL evolution across commits" src="../docs/assets/repl-evolution-light.en.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/python-loop-dark.en.svg">
  <img alt="Traditional tool loop vs persistent Python kernel with snapshot recovery" src="../docs/assets/python-loop-light.en.svg">
</picture>

## Key capabilities

### 1. Stateful kernels & conversation routing

- **MCP server (`mcpServers.py` in `mcp_config.json`, tools `run` / `kernel_state` / `monitor` / `monitor_output` / `monitor_kill` / `monitor_list` / `monitor_control` / `monitor_config` / `open_kernel_panel`, server module `src/agy_python_repl/server.py`)**: launched via `scripts/start_mcp.sh --conversation`, provisioning a dedicated Python `3.14` environment in `PLUGIN_DATA/venv` (defaults to `~/.gemini/antigravity/plugin_data/repl`) via `uv`, and hosting the worker under a thin stdio proxy (`agy_python_repl.proxy`) that transparently hot-restarts on idle boundaries when source files change (preserving kernel state via snapshots).
- **Session binding (`hooks.json`)**: `agy-python-repl-session` supplies conversation identity and workspace root; missing or conflicting registrations are rejected before touching any kernel.
- **Shell redirection & command guards (`agy-python-repl-shell-redirect` + `command_guards.py`)**: intercepts ordinary non-daemon `run_command` calls and routes them to `mcp_repl_py_run`, while enforcing three hard guards across both the hook and REPL `bash()`:
  - Raw `ssh` / `scp` bypasses are blocked and redirected to `skills.remote_host`.
  - Destructive commands targeting `protected_paths`, `protected_files`, or `protected_packages` configured in `~/.config/agy-guard/policy.json` are blocked.
  - In `scoped_commit_repos` (or when `AGY_SCOPED_COMMIT_ONLY=1`), blanket staging and bare `git commit` are blocked; inspect `git diff --cached --name-only` and commit explicitly with `git commit --only <files>`.
  - Bypass shell redirection when host terminal execution is genuinely needed: pass `IsDaemon=True`, prefix `AGY_HOST_SHELL=1` or `AGY_ACCOUNT=...`, append `# host-shell` for >150s builds/tests (trivial/inspect commands stay redirected unless the REPL server reports an error), run interactive/privileged tools (`sudo`, `vim`, `less`, `tmux`), set `AGY_PYTHON_REPL_ALLOW_RUN_COMMAND=1`, or disable the hook in `hooks.json`.

### 2. Data locality & high-density inspection

Full objects stay in kernel memory; oversized streams truncate cleanly at head/tail and spill full captures to disk:

![Bounded head/tail chat display with full values retained in kernel and spill file](../docs/assets/bounded-display.png)

- **Prebound tools & stdlib**: `read`, `write`, `edit`, `bash`, `glob`, `grep`, `ToolCallError`, `asyncio`, plus `Path`, `json`, `os`, `re`, `sys`, `time`, `Counter`, `defaultdict`, `timedelta`, and `timezone`.
- **Surgical Bash receipts (`_BashResult`)**: `r = await bash(...)` exposes `r.ok`, `r.summary()`, `r.errors()`, `r.tail()`, `r.exitCode`, `r.stdout.text`, and `r.stderr.text`—print `"ok"` on green runs and extract failure blocks on red runs. For spilled captures, `await repl.require_complete(r)` verifies byte count and SHA-256 before returning full stdout (pass `"stderr", check_exit=False` for failed command diagnostics).
- **Inspection primitives**: `await repl.outline(target)` for AST/symbol/heading/key structure, `await repl.read_many(paths, limit=200)` for concurrent multi-file reads, `repl.profile(value)` for schema/nulls/quantiles/top values, and `repl.vars()`, `repl.helpers()`, `repl.preview()`, `repl.size()`, `repl.prune()`, and `repl.help()`.

### 3. Snapshots, side-pane inspector & recovery copies

- **Kernel Inspector**: view live bindings and cell history in Antigravity's side pane, or restart (save + replay in a fresh Python process) and reset kernels; also accessible programmatically via `kernel_state(action=...)` (`list`, `vars`, `history`, `snapshot`, `restore`, `restart`, `reset`).
- **Atomic snapshots & object graphs**: commits data and manifest together, preserving single-underscore names, shared container identity, and linked openpyxl workbook/worksheet/cell graphs. Back up `PLUGIN_DATA/snapshots` and `PLUGIN_DATA/recovery` (including hidden directories) when moving state.
- **Partial-restore protection & `save_copy`**: when an earlier snapshot restores only partially, automatic snapshot writes pause to protect the prior snapshot. Save new live variables to a session-local copy:

```python
saved = await repl.save_copy("rows", "summary")
copies = await repl.list_copies()
cp = await repl.read_copy(saved["copy_id"])
rows = cp.value("rows")
```

### 4. Trusted Python skills & `repl.install`

- **On-demand packages (`repl.install`)**: `await repl.install("openpyxl")` installs into `PLUGIN_DATA/venv` (honoring `UV_CONFIG_FILE` or user `uv.toml`; avoid source configs setting `[pip].target`). Call `kernel_state(action="restart")` if `stale` modules are reported.
- **Trusted skills (`skills.*`) & PYSKILL guards**: prepares declared `pyproject.toml` dependencies before the first user cell. Use `await skills.list()`, `await skills.describe("name")`, `await skills.ensure("name")`, and `await skills.retry("name")`; after editing a skill's Python source mid-session, call `await skills.reload("name")` to hot-reload it (`skills.list()` marks edited modules as `stale: True`). `hooks/redirect_read.py` and `skill_guards.py` also redirect `SKILL.md` reads for Python skills to sibling `PYSKILL.md` and block CLI bypasses in shell/REPL `bash()` unless `allow_skill_cli=True` or `AGY_HOST_SHELL=1` is explicitly passed to test the CLI itself.

### 5. Desktop sidecar (`repl/app-bridge`) & AGY Monitor

Enable `repl/app-bridge` (`sidecars/app-bridge/bridge.py`) in Antigravity Sidecars settings to expose local desktop conversation control over a user-owned Unix socket (`AGY_USE_SOCKET`) for the bundled [`agy-use` skill](skills/agy-use/SKILL.md).

For cross-host handoffs to DSH, pass `--notify self` in shell commands (`ANTIGRAVITY_CONVERSATION_ID`) or `notify="agy:<conversation_id>"` in Python so settled DSH completion delivers a status-only notice back via `bridge.sock`.

**AGY Monitor background streaming**: `repl/app-bridge` also supervises background process monitors that push `stdout` lines from long-running commands (log tails, watchers, continuous builds, or remote SSH tails via `host`) back to the conversation without polling loops:

- **MCP tools**: `monitor` starts a supervised process (`persistent`, `timeout_ms`, `restart` policies `never`/`on-failure`/`always`, `coalesce_ms` batching, `notify_on_exit`, `quiet`, `host`); `monitor_output` reads retained `stdout`/`stderr` without consuming delivery queues; `monitor_list` lists conversation monitors; `monitor_control` performs `pause`, `resume`, `update`, or `restart_now`; `monitor_kill` terminates the process group; `monitor_config` reads, updates, or resets global defaults (`PLUGIN_DATA/monitor/config.json`).
- **Delivery modes (`delivery`)**: `steer` (default, wakes the conversation via the sidecar), `inject` (queues non-waking inbox notices flushed on the next `SessionStart`/`PreInvocation` hook), and `followup` (waits until `RUN_STATE_IDLE` before waking). All `[agy-monitor]` output payloads are wrapped as untrusted observed data.
- **Line filtering & flood throttling**: supports exact suppression (`ignore_stdout_lines`), regex suppression (`ignore_stdout_patterns`), and allowlist matching (`match_stdout_patterns`). By default, exceeding `flood_max_notices=30` notices within `flood_window_ms=60000` transitions the monitor to `throttled` to pause auto-delivery while continuing to capture full history and stderr logs (`PLUGIN_DATA/monitor/logs/`) for `monitor_output`.
- **Restart survival & `agy-use` integration**: pairs with [`agy-use`](skills/agy-use/SKILL.md) to expose `agy-use monitor <start|list|output|kill|pause|resume|control|config>` on the CLI and in Python; `agy-use doctor` validates `monitor_available`, active counts, and state files; `agy-use restart` suspends active monitors to `PLUGIN_DATA/monitor/suspended.json` before quitting (recovering immediately on abort) and automatically resumes them within 30 minutes after the sidecar relaunches.

## Requirements and install

Requires [uv](https://docs.astral.sh/uv/) to provision Python `3.14` and locked dependencies.

**Build and install a standalone bundle from source:**

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir" &&
agy plugin list --json
```

From a pre-built unpacked bundle directory containing `plugin.json`:

```sh
agy plugin validate . --strict &&
agy plugin install . &&
agy plugin list --json
```

After updating, let active calls finish, reload the Python REPL server under **Customizations → Installed → MCP Servers**, and verify persistence across two cells in a new conversation (`samples = [3, 5, 8]` then `sum(samples)` → `16`).

## Testing

```sh
cd agy-python-repl
uv run --frozen --python 3.14 python -m unittest discover -s tests -v
uv run --frozen --python 3.14 python -m unittest discover -s skills/agy-use/tests -v
```

## License

MIT. See [LICENSE](../LICENSE).
