[中文](README.md) | English

# dsh-python-repl

[← oh-my-harness](../README.en.md) · [Design essay: Python data locality](../docs/design/python-data-locality.en.md)

> Give DeepSeek Harness (DSH) a persistent Python kernel behind `run_code`: variables, functions, and tool receipts stay alive across cells, raw payloads stay out of chat, and only verified conclusions enter the context window.

Stateless tool loops and per-call scripts keep pushing raw payloads back through the prompt. On a 10,000-row log fixture ([`benchmarks/results.json`](../benchmarks/results.json)), dumping raw logs consumes `494,025` estimated tokens versus `87` tokens for a Python-filtered summary (`-99.98%`). Across three 16-turn workflows in DSH ([`round-002`](../benchmarks/python-repl/results/round-002/README.md)), the same model moved from `42/48` to `48/48` full passes while cutting output tokens from `158K` to `109K` (`-31%`) and input tokens from `24.5M` to `21.1M` (`-14%`).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/python-loop-dark.en.svg">
  <img alt="Traditional tool loop vs persistent Python kernel with snapshot recovery" src="../docs/assets/python-loop-light.en.svg">
</picture>

## Two cells in practice: keep data in the kernel, print only evidence

Keep full data in variables—assignments print nothing—and let a small trailing expression return only what the next decision needs:

```python
records = [
    {"item": "sample-a", "passed": True},
    {"item": "sample-b", "passed": False},
]
failed = [r for r in records if not r["passed"]]
{"total": len(records), "failed": len(failed)}
```

Later cells inspect `failed` and `records` directly without re-fetching. Use `await repl.preview(records)` for bounded inspection; oversized output shows only head and tail in chat while spilling the full text to disk:

![Terminal recording comparing raw log dump vs Python kernel filtering](../docs/assets/python-data-locality.gif)

![Bounded head/tail chat display with full values retained in kernel and spill file](../docs/assets/bounded-display.png)

## What it provides

- **Persistent Python cells & top-level `await`**: one Python process per session with `json`, `os`, `re`, `sys`, `time`, `asyncio`, `Path`, `Counter`, `defaultdict`, `timedelta`, and `timezone` prebound. Variables and functions survive across cells (top-level `return` is a `SyntaxError`; end with an expression or `print`).
- **Atomic snapshots & restart recovery**: serializable state saves automatically after successful cells and restores across kernel or DSH restarts with a restoration report. `save_copy`, `read_copy`, and `list_copies` preserve live variables when a partial restore protects an earlier snapshot. Open handles, connections, processes, and running tasks do not come back live and are explicitly reported.
- **DSH tool bridge & fixed helpers**: call any host tool via `tools.<name>`, plus six fixed top-level async helpers (`read`, `write`, `edit`, `bash`, `glob`, `grep`), all enforcing the active cell's Harness permissions and approvals.
- **Search paths & completeness checks**: `files = await glob("*.py")` keeps raw strings in `files.paths` and workspace-relative/absolute `Path` objects in `files.iter_paths()`; `grep` matches expose `m.location`, `m.lineNumber`, and `m.line`. `await repl.require_complete(result)` returns Bash stdout only after verifying exit status and untruncated completeness.
- **Trusted Python skills & `repl.install`**: prepares declared `pyproject.toml` dependencies before the first user cell and mounts `skills.<import_name>`. `await repl.install("openpyxl")` installs into the kernel venv (reading `UV_CONFIG_FILE` or user `uv.toml`; avoid source configs that set `[pip].target`).
- **Kernel tab, background jobs & subagents**: inspect live bindings, cell history, or restart/reset the kernel from the UI tab; run long Python tasks via `await repl.background(work)` and fan out structured subagents via `await repl.agent(...)`.

## How it compares to DSH PTC and Prime Agent

| Aspect | DSH built-in PTC | Prime Agent | `dsh-python-repl` |
|---|---|---|---|
| Form | Built into DSH | Standalone AI assistant | DSH plugin (`ptcRuntime`) |
| Language | TypeScript | Python | Python |
| State across turns | Fresh Node process by default; optional in-memory mode clears on host restart | Top-level variables persist across cells with snapshot recovery | Variables persist across cells; snapshots restore serializable state across restarts |
| Loop, approvals & policy | DSH | Prime itself | DSH |
| Tooling & skills | DSH tools | Prime's tools & MCP | DSH tools + trusted `skills.*` (browser, desktop, remote, etc.) |

**Upstream boundary**: only Prime's unmodified Python kernel files in [`vendor/prime/`](vendor/prime/) (`rlm/repl.py` and instructions; exact commit and SHA-256 hashes in [PROVENANCE.md](vendor/PROVENANCE.md)) are vendored—no Prime conversation loop or installer.

**What the bundle turns off**: `cordis.patch.yml` disables DSH's TypeScript backend (`ptc-runtime`) and workflow entries (`workflow-ptc`, `tool-workflow`, and preset workflow rows). Multi-agent orchestration moves to `tools.subagent` and `repl.agent` inside Python cells.

## Requirements and installation

**Supported and tested on macOS only** (process-group teardown uses POSIX signals). Requires DSH with PTC enabled (`0.2.2-rc.5` uses the host PTC executor; `0.2.3-alpha.3` uses this plugin's Python tool registry), Node.js `^22.19.0 || >=24.0.0`, pnpm, [uv](https://docs.astral.sh/uv/), and Python `>=3.11` (defaults to uv-managed **3.14**, as `dill` 0.4.1 cannot serialize functions/classes on 3.15).

Keep the repo root `.git` alongside `dsh-python-repl/`, `tooling/`, and `python-repl-core/`:

```sh
cd dsh-python-repl
pnpm install --frozen-lockfile
pnpm run check
```

Merge the linked dependency and bundle into your DSH profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-python-repl": "link:../../path/to/oh-my-harness/dsh-python-repl"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-python-repl"]
    }
  }
}
```

Install profile dependencies with DSH's pnpm and restart DSH. The bundle already registers `id: python-repl`; override options on that ID rather than inserting a duplicate row:

```yaml
- id: python-repl
  config:
    skillRoots:
      - "~/trusted-skills"
    skillRenames:
      old_reader: demo_reader
```

To remove, disable `python-repl` and re-enable `ptc-runtime` (plus host workflow entries if needed). To upgrade, run `git pull --ff-only`, re-run `pnpm --dir dsh-python-repl install --frozen-lockfile && pnpm --dir dsh-python-repl run check`, and restart DSH.

## Configuration

Settings live under `python-repl` (all fields except `skillRenames` appear in the plugin settings card). Most changes apply to **new session kernels**; `maxCellTimeoutMs`, `residentTools`, and `ptcCreativeMode` take effect live:

| Option | Default | Meaning |
|---|---|---|
| `python` | `"3.14"` | uv-managed version, command on host `PATH`, or interpreter path (`~` expands). |
| `ptcCreativeMode` | `false` | Live-rewrites DSH's Creator mode (`cordis`) into "PTC Creator" (exposes `run_code` and adds `tool-office`/`tool-document`); toggling off restores stock Creator mode. |
| `skillRoots` | `[]` | Trusted Python skill directories (relative paths resolve against host startup cwd). |
| `projectSkillRoots` | `[".agents/skills"]` | Skill directories relative to the nearest repo root or session cwd; overrides `skillRoots` on name collisions (`[]` disables). |
| `skillRenames` | `{}` | Old-to-current import name hints for missing-skill diagnostics (creates no aliases). |
| `residentTools` | See below | Extra DSH tools whose full schemas appear alongside the six fixed helpers. |
| `maxFrameBytes` | `67108864` | Maximum kernel protocol frame size in bytes; oversized frames retire the kernel. |
| `startupTimeoutMs` | `30000` | Handshake and skill import deadline in ms (dependency prep has a separate budget). |
| `teardownGraceMs` | `5000` | Host grace deadline in ms for end-of-cell cleanup before SIGKILL. |
| `interruptGraceMs` | `5000` | Grace period in ms when a cancelled cell still runs as the next cell arrives. |
| `toolCallTimeoutMs` | `0` | Optional bridge reply timeout in ms (`0` follows DSH tool/approval lifetimes). |
| `maxCellOutputTokens` | `8000` | Estimated token budget for cell output before spilling full text to DSH spill storage (`0` disables). |
| `maxErrorOutputTokens` | `2000` | Estimated token budget for captured output on failed cells (`0` falls back to `maxCellOutputTokens`). |
| `maxCellTimeoutMs` | `86400000` | Maximum cell duration in ms including tool/approval waits; smaller per-call `timeoutMs` wins. |
| `cellWaitMs` | `5000` | Foreground wait cap in ms per `bash`/job before continuing in the background (`0` disables; subagents wait at least 10 minutes). |
| `archiveAfterCells` | `100` | Archive unpinned names unused for this many cells (shared objects and linked openpyxl workbooks stay in memory; `0` disables). |
| `deleteAfterCells` | `200` | Delete names unused for this many cells (`0` disables). |
| `idleKernelMinutes` | `60` | Reclaim idle recoverable kernels after tasks, threads, and child processes finish (`0` disables). |

Default `residentTools`: `job_output`, `job_kill`, `ask_user_question`, `read_image`, `web_search`, `present`, `todo_write`, `interrupt_agent`, and `update_goal`.

## `repl.*` helpers and partial-restore copies

Prebound `repl` helpers:

- **Inspection**: `repl.info()`, `repl.list(query=...)`, `repl.describe("name")`, `await repl.helpers("load")`, `await repl.preview(value)`, `await repl.size(value, details=True)` (check `result.matches` for returned match count), `await repl.read_window(result)`, `await repl.restore_binding("glob")`.
- **Packages & lifecycle**: `await repl.install("pkg")`, `await repl.keep("name")` / `unkeep` / `unarchive`, `await repl.restart()`, `await repl.background(work)`, `repl.progress(...)`, `await repl.agent(...)`.
- **Completeness**: `await repl.require_complete(result)` returns Bash stdout only when finished cleanly with verified untruncated output.

When a snapshot restores only partially, automatic snapshot writes pause to protect the prior on-disk snapshot. Save new live variables to a session-local copy before restarting:

```python
receipt = await repl.save_copy("rows", "summary")
```

Later in the same session, list saved IDs with `await repl.list_copies()` and load one with `copy = await repl.read_copy(receipt["copy_id"])` (`copy.value("rows")` retrieves one binding; `copy["values"]`, `copy["failed"]`, and `copy["skipped"]` cover the full copy). Runtime state lives under `$DSH_HOME/plugins/python-repl/`; copy the entire session directory (including hidden files) when backing up.

## Python skills

Project skills are fixed when a session starts its first kernel; open a new session in another repository to load that repo's skills. Each trusted skill has `SKILL.md` (with `PYSKILL.md` taking precedence for Python instructions), `src/<import_name>/` (hyphens become underscores), and optional `pyproject.toml` dependencies.

Inspect with `await skills.list()` and `await skills.describe("demo_reader")`, and call `skills.demo_reader` directly (do not run `import skills.demo_reader` or install a package named `skills`). Recheck dependencies with `await skills.ensure("demo_reader")` (run `await repl.restart()` if `status == "restart_required"`), retry failed imports with `await skills.retry("demo_reader")`, or hot-reload edited skill code with `await skills.reload("demo_reader")` (`skills.list()` marks modified loaded modules with `stale: True`).

## Trust boundary and cancellation

> [!WARNING]
> **This is trusted host Python, not a sandbox.** Python cells and imported skill modules have direct access to host files, network, and processes; DSH approvals constrain only `tools.*` calls. Configure only trusted `skillRoots` and open trusted repos when `projectSkillRoots` is enabled.

Cancelling a cell raises `asyncio.CancelledError` and keeps the kernel alive when possible, but **does not undo completed external effects**; threads and detached processes may continue running. Use managed DSH background jobs for services that must outlive a kernel, and run target-repo tests through that repo's own environment instead of installing repo dependencies into the kernel.

## Development and benchmarks

```sh
pnpm run check
pnpm run test:py
```

`check` runs TypeScript typechecking, build, Node tests, and Python unit tests. See [two-turn benchmark docs](scripts/benchmark.md#两轮追问) for the local comparison harness.

MIT licensed under [LICENSE](LICENSE). Unmodified Prime files retain [vendor/prime/LICENSE](vendor/prime/LICENSE).
