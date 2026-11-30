[中文](README.md) | English

# dsh-python-repl

[← oh-my-harness](../README.en.md#components) · [Tutorial](../docs/dsh-python-repl.en.md)

**In short:** Lets the assistant do its work in Python. One step can call many tools; large data stays in the program and only the checked conclusion goes into the chat.

Persistent Python cells for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness). The plugin replaces the built-in TypeScript PTC runtime behind `run_code` with a Python process for each session.


## See it work

These are real recordings using fictional data and local example pages. No accounts are signed in.

**One log, two ways to answer.** Left: all 10,000 log records go to the model. Right: Python computes first and returns only the conclusion.

![Terminal recording of the full fictional log compared with filtering inside the DSH kernel](../docs/assets/python-data-locality.gif)

**Long output shows only the head and tail**, while the full text stays in Python. A single print contains 6000 lines.

![The chat shows head and tail; the Python value and saved full text remain checkable](../docs/assets/bounded-display.png)

## What it provides

- Top-level `await`, expression results, and variables and functions shared across cells.
- Namespace snapshots that can restore serializable state after a kernel or Harness restart. Files, connections, processes, and running tasks are not restored as live resources; missing state is reported.
- Harness tools through `tools`, with `read`, `write`, `edit`, `bash`, `glob`, and `grep` also available as fixed helpers. Tool calls use the current cell's Harness permissions.
- Before the first user cell, the kernel prepares the declared dependencies of selected, trusted Python skills and imports the available skills. A failure is reported for that skill alone.
- Package installations use your user-level `uv.toml` or the file selected by `UV_CONFIG_FILE`. If that file sets `[pip].target`, select a source-only configuration so modules, commands and data are installed in the kernel environment.
- A kernel tab for inspecting names and explicitly controlling the session kernel, bounded output with retrievable full text, and background Python work through `repl.background`.

## How this differs from DSH's built-in code mode and Prime Agent

Follow one dataset through two cells to see why this project chose the Python backend. [Design decisions and a worked example](../docs/design/python-data-locality.en.md)

All three do the same kind of thing: the model writes a piece of code and calls tools from it. They differ in the language, in whether anything survives after the code runs, and in who is in charge.

- **DSH's built-in code mode** is officially called PTC (programmatic tool calling). The model writes TypeScript and calls tools from it. By default every call starts a new Node process and closes it afterwards, so whatever one call computed is gone for the next. DSH can also keep memory between calls, but that is lost when DSH restarts.
- **[Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent)** is a standalone open-source AI assistant from Prime Intellect. Its core idea is to give the model a Python environment that stays open, with variables saved as snapshots and restored after a restart. Reading files, running commands and starting subagents are all done by writing code in that Python environment, and it can connect to MCP servers. But it is a complete assistant with its own conversation loop, so it cannot be dropped into DSH.
- **dsh-python-repl** takes Prime's Python kernel, puts it inside DSH, and replaces the built-in TypeScript code mode. DSH still runs the conversation, decides which tool calls need approval, and starts subagents. Prime contributes only the always-open Python environment.

| | DSH built-in code mode | Prime Agent | dsh-python-repl |
| --- | --- | --- | --- |
| What it is | Built into DSH | A standalone AI assistant | A DSH plugin |
| What the model writes | TypeScript | Python | Python |
| Can the next call reuse a variable? | A fresh process by default. Optional per-agent memory retains top-level variables until the host restarts | Top-level variables persist across cells. A snapshot can restore savable values | The next cell in the session can reuse its variables. A snapshot can restore savable values after restart |
| Who owns the conversation, permissions and approvals | DSH | Prime itself | DSH |
| Which tools it can call | DSH's tools | Prime's own files, commands, subagents and MCP connections, all called from Python | DSH's tools plus trusted Python skills, such as the browser, desktop and remote tools in this repository |

**What it takes from Prime.** Only the Python kernel from Prime's runtime: `rlm/repl.py` and its instructions. Both files sit unchanged in [`vendor/prime/`](vendor/prime/); their source and hashes are recorded in [PROVENANCE.md](vendor/PROVENANCE.md). Prime's conversation loop, tools and installer are not installed.

**Why reuse an upstream kernel.** Prime already provides persistent execution and snapshot recovery. Reusing it lets this project focus on DSH tool authority, cancellation, background work, recovery reports, and skill integration. Upstream files remain unchanged; compatibility code lives separately, with source hashes and integration tests checking the boundary.

**What it turns off.** The bundle turns off DSH's built-in TypeScript code mode and the workflow feature that depends on it, including the matching entries in the standard and creation presets. To run several subagents from Python, use `repl.agent`.

## Requirements and supported platforms

Supported and tested on **macOS only**. Other platforms are not validated. The runtime uses POSIX process groups and signals for kernel cleanup.

- Enable PTC tools in DeepSeek Harness. 0.2.2-rc.5 uses the host PTC executor. On 0.2.3-alpha.3 the PTC preset uses the Python tool registry shipped with this plugin.
- Node.js `^22.19.0 || >=24.0.0`, pnpm, and [uv](https://docs.astral.sh/uv/).
- Python `>=3.11`; the default is uv-managed **3.14**. The pinned snapshot dependency cannot fully serialize functions and classes on Python 3.15.

The first kernel startup may download its Python version and install dependencies into a dedicated virtual environment. Later startups reuse it when its interpreter and package list match.

## Install from this repository

Clone oh-my-harness with Git and run the commands below from the repository root. Keep the root `.git` entry and the sibling directories `dsh-python-repl/`, `tooling/`, and `python-repl-core/`. The build uses `.git` to locate the repository, generates its manifest with `tooling/`, and bundles the shared kernel code from `python-repl-core/`.

```sh
cd dsh-python-repl
pnpm install --frozen-lockfile
pnpm run check
```

In your Harness profile, add a local link dependency and register the bundle. Adapt the relative path to your checkout:

```json
{
  "dependencies": {
    "dsh-python-repl": "link:../../plugins/dsh-python-repl"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-python-repl"]
    }
  }
}
```

Merge these entries into the existing profile rather than replacing it. Install profile dependencies using your Harness installation's pnpm, then restart Harness. Do not also insert another `python-repl` row: the bundle already provides it. Override options with the existing loader id:

```yaml
- id: python-repl
  config:
    skillRoots:
      - "~/trusted-skills"
    skillRenames:
      old_reader: demo_reader
```

For removal, disable `python-repl` and re-enable `ptc-runtime`. Re-enable the host workflow entries if you want TypeScript workflows again.

## Upgrade an existing checkout

In the full checkout, fetch the version you want, then repeat the locked install and component checks:

```sh
git pull --ff-only
pnpm --dir dsh-python-repl install --frozen-lockfile
pnpm --dir dsh-python-repl run check
```

Keep the local link in your Harness profile. If you changed its dependency manifest, install the profile dependencies. Run the Harness startup checks, restart Harness, then verify variable reuse in two cells of a new conversation. Recovering variables from an older session requires an enabled snapshot and a successful save. This repository pins the Prime kernel to a specific commit. [Changelog](../CHANGELOG.en.md)

## Configuration

Options are stored under the `python-repl` loader id. The plugin settings card exposes the options below except `skillRenames`, which is edited in the profile. Most changes apply to **new session kernels**; existing kernels retain their interpreter, imports, and state. `maxCellTimeoutMs` is read per call; `residentTools` controls prompt disclosure.

| Option | Default | Meaning |
| --- | --- | --- |
| `python` | `"3.14"` | uv-managed version, command on the host PATH, or interpreter path; `~` expands. |
| `ptcCreativeMode` | `false` | Turns DSH's shipped Creator mode (built-in id `cordis`) into PTC Creator: it takes the tool presentation row from the current PTC mode so the model only sees `run_code`, adds the general tools PTC has but Creator lacks (`tool-office` on rc.5 or `tool-document` on alpha.3), and relabels the mode's name and description in the UI as "PTC Creator". When off, the Creator mode stays as shipped. This rewrites the shipped mode at runtime and is unrelated to picking a per-workspace default mode. |
| `skillRoots` | `[]` | Trusted Python skill directories; relative paths resolve against the host startup directory. |
| `projectSkillRoots` | `[".agents/skills"]` | Skill directories relative to the nearest repository root, or session directory outside a repository. A project skill wins over a configured one with the same name. Set `[]` to disable project skill discovery. |
| `skillRenames` | `{}` | Old import names mapped to current import names, only for missing-name suggestions. No aliases are created, and only available skills are suggested. |
| `residentTools` | See below | Extra Harness tools whose full contracts appear beside the six fixed helpers. Other tools have summaries and on-demand descriptions. |
| `maxFrameBytes` | `67108864` | Maximum size of one kernel protocol frame. Oversized frames retire the kernel. |
| `startupTimeoutMs` | `30000` | Time shared by the handshake and skill module imports. Preparing declared dependencies has a separate deadline. |
| `teardownGraceMs` | `5000` | Host-side deadline for end-of-cell cleanup. |
| `interruptGraceMs` | `5000` | Grace period when a cancelled cell still runs as the next cell arrives; expiry kills the kernel. |
| `toolCallTimeoutMs` | `0` | Optional bridge reply deadline. Zero follows Harness tool lifetimes, including human waits. |
| `maxCellOutputTokens` | `8000` | Estimated cell output budget. Full overflow output goes to the Harness spill store; zero disables the limit. |
| `maxCellTimeoutMs` | `86400000` | Maximum cell duration, including tool and approval waits. A smaller call-level `timeoutMs` wins. |
| `cellWaitMs` | `5000` | Maximum foreground wait for a bash command or job before it continues in the background. Zero disables this cap. A subagent session waits at least 10 minutes: when a subagent's turn ends, DSH stops its background jobs without a notice, so it has to wait for results in a cell. |
| `archiveAfterCells` | `100` | Archive unpinned names after this many unused cells. Names sharing an object through a direct reference or a built-in container stay in memory at the archive threshold. Separately named openpyxl workbooks, worksheets and cells that belong to the same in-memory workbook stay together, too. Using an archived name restores it. Zero disables archiving. |
| `deleteAfterCells` | `200` | Delete unpinned names after this many unused cells. Zero disables deletion. |
| `idleKernelMinutes` | `60` | Reclaim a fully recoverable kernel once its tasks, threads, and child processes finish. Direct children in a separate process group still keep it alive. The caller owns processes detached with `start_new_session=True`. Zero disables reclaim. |

`ptcCreativeMode` defaults to off. Only setting it to `true` rewrites the shipped Creator mode into PTC Creator (tool presentation, the document tools for that release, and the UI labels together), and setting it back to `false` restores the shipped appearance, with the rest of the plugin (cells, skills, tool bridge) unaffected. It is a toggle on the settings card, so users do not type true/false by hand.

The default resident tools are `job_output`, `job_kill`, `ask_user_question`, `read_image`, `web_search`, `present`, `todo_write`, `interrupt_agent`, and `update_goal`.

With snapshots enabled, a requested restart or a stop from the kernel tab saves the current state first. A failed save leaves the kernel running. A successful save reports any names that could not be serialized.

Runtime state lives below `DSH_HOME/plugins/python-repl/`. Each session has its own snapshot and execution history. Kernel environments are shared by Python minor version; project dependencies still belong in the project's own environment.

## Python skills

Project skills are selected when the session first starts its Python kernel. Changing the working directory moves where code runs. Restarting the kernel in the same session keeps the original project’s skills. To use skills from a different repository, start a new session in that repository’s directory. The `Project Python skill roots` line in the runtime context shows the directories selected for the session.

Each trusted skill has a standard `SKILL.md` identity and a Python package under `src/<import_name>/`. When present, `PYSKILL.md` supplies Python instructions; otherwise `SKILL.md` is used. Invalid Python instructions are reported without silently switching documents. Import names replace hyphens with underscores. Skills are available through `skills.<import_name>`; use `await skills.list()` and `await skills.describe("demo_reader")` to discover their functions and instructions.

A skill can declare runtime requirements in `project.dependencies` in its `pyproject.toml`. The kernel checks versions and environment markers and uses uv to install missing packages in its dedicated environment. Skills without a manifest follow the original import path. The kernel panel and `await skills.list()` show preparation and import failures.

Run `receipt = await skills.ensure("demo_reader")` to check a skill again, including one already imported. A `status` of `ready` means you can call `skills.demo_reader`. For `failed`, read `reason`. For `restart_required`, run `await repl.restart()` and use the new kernel in the next cell. `changed` lists packages changed by this check and `stale` lists modules that need a restart. Preparation preserves an already-loaded skill object. Its functions run only when called.

For a retryable failure, use `await skills.retry("demo_reader")` after resolving the cause. Pass the module name shown on the panel. The panel and subsequent model context show the result.

Use the returned skill entry’s `directory` to resolve relative references. When `dsh-grep-scope` reports a missing reference under the wrong skill root, the kernel suggests a new `path` if the session catalog identifies one available directory for that skill. Use that path to repeat the original search.

Do not use `import skills.demo_reader` or install a package named `skills`. `skills` is already a bound namespace and needs no import; `import skills` returns that same namespace. Documentation-only skills remain accessible through the Harness `skill` tool.

## Trust and cancellation

**This is a trusted Python environment, not a sandbox.** Python can access the host filesystem, network, and processes independently of Harness tools. Importing a skill executes its top-level code. Trust every configured skill directory and every repository opened with project skill discovery enabled.

Harness tool calls retain Harness approval and policy checks. A cell losing its tool authorization does not remove Python's host capabilities. Cancellation delivers `asyncio.CancelledError` and preserves the kernel when possible. Completed external effects are not undone or replayed; threads and detached processes may continue. Use managed Harness background jobs for services that must outlive a kernel.

## Output completeness

When a search stops early, its count covers the returned matches. Narrow the search before reporting a total. A background command receipt retains output already read through `job_output` or `peek()` when you later await the receipt.

`await repl.require_complete(result)` returns Bash stdout only after the command has finished successfully and its output is known to be complete. A successful exit does not prove that logs are complete. Known gaps are marked as truncation; when the background interface supplies no structured completeness information, the result is explicitly unknown and the check refuses it.

A full-log file supplied by the host may combine stdout and stderr. The same path must not be described as each stream’s separate full output. Read the actual supplied file when complete logs are needed; missing text cannot be recovered from a retained tail when no file is available.

## Development and attribution

Run the same model on a log summary and a follow-up question in three modes. Each turn records correctness, model usage, elapsed time and source downloads. [Two-turn benchmark](scripts/benchmark.md#两轮追问)

`pnpm run check` runs TypeScript checking, the build, TypeScript tests, and Python tests. `pnpm run test:py` runs the Python suite separately. Tests use isolated Harness state; the snapshot integration fixture creates a dedicated uv-managed test environment when needed.

Our code is MIT licensed under [LICENSE](LICENSE). Unmodified Prime Agent files retain their original license and attribution in [vendor/prime/LICENSE](vendor/prime/LICENSE). Exact upstream sources and hashes are recorded in [vendor/PROVENANCE.md](vendor/PROVENANCE.md). Do not edit vendored files.