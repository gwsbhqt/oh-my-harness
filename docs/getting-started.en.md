[中文](getting-started.md) | English

# Getting Started

[← Docs](README.en.md) · [Component Catalog](components.en.md)

Pick the track that fits your host. No maintainer dotfiles or full-repo install is required.

---

## Track A: Standalone CLI Skills (Any Shell or Agent)

All four device and media skills install independently via [uv](https://docs.astral.sh/uv/) (Python 3.12+ for `browser-use` / `computer-use`, Python 3.10+ for `remote-host` / `shot-sheet`):

```sh
git clone https://github.com/gwsbhqt/oh-my-harness.git
cd oh-my-harness

uv tool install ./skills/shot-sheet
uv tool install ./skills/browser-use
uv tool install ./skills/computer-use   # macOS only, requires Xcode Command Line Tools
uv tool install ./skills/remote-host
```

Verify the installed entry points offline:

```sh
shot-sheet --help
browser-use --browser chrome tools
computer-use --local capabilities --json
remote-host hosts
```

See [shot-sheet README](../skills/shot-sheet/README.en.md) for local contact-sheet, before/after diff, and frame-extraction flags.

---

## Track B: Antigravity Desktop Workbench (`agy-python-repl`)

`agy-python-repl` provides a persistent Prime Python kernel, the Kernel Inspector side pane, a `PreToolUse` hook redirecting shell commands into the kernel, and `agy-use` for cross-session messaging.

### 1. Bundle, validate, and install

From the repository root:

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir" &&
agy plugin list --json
```

`bundle.sh` copies `python-repl-core` and `dsh-python-repl/vendor/prime` into `_bundled/`, producing a self-contained plugin directory with no checkout dependency. On first launch, `scripts/start_mcp.sh` uses `uv` to provision Python 3.14 and locked dependencies under `PLUGIN_DATA`; subsequent launches work with `UV_OFFLINE=1`.

### 2. Verify cross-turn persistence

Open a new conversation in Antigravity and run two cells:

1. Cell 1: `samples = [3, 5, 8]; len(samples)` (returns `3`).
2. Cell 2: `sum(samples)` (returns `16`).

To discover project-local Python skills under `.agents/skills/`, set `cwd` to that project directory in the first cell; run `await skills.describe("skill-name")` to inspect a skill's API.

### 3. Upgrade

Let active Python calls finish, then re-run `bundle.sh`, `agy plugin validate --strict`, and `agy plugin install`. Reload the Python REPL MCP server under **Customizations → Installed → MCP Servers** and open a new conversation to verify. (**Restart** in the Kernel Inspector restarts only the current conversation's Python process, not the MCP server holding older code.)

---

## Track C: DeepSeek Harness Plugins (`dsh-*`)

The steps below use `dsh-python-repl` as the example. Every other `dsh-*` plugin follows the same workflow.

### 1. Prerequisites

- **Host**: macOS with [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and PTC enabled.
- **Toolchain**: Node.js `^22.19.0 || >=24.0.0`, pnpm, and [uv](https://docs.astral.sh/uv/) (provisions Python 3.14 by default; minimum 3.11).
- **Trust boundaries**: Read [SECURITY.en.md](../SECURITY.en.md) before installing. `dsh-python-repl` replaces DSH's TypeScript PTC engine with Python and disables workflow entries that depend on the TS backend.

### 2. Clone, check, and build

Keep the full repository layout (builds depend on adjacent `tooling/`, `.git`, and `python-repl-core/`):

```sh
git clone https://github.com/gwsbhqt/oh-my-harness.git
cd oh-my-harness
REV="$(git rev-parse HEAD)"
git checkout --detach "$REV"

pnpm run check:public
pnpm --dir dsh-python-repl install --frozen-lockfile
pnpm --dir dsh-python-repl run check
```

You can also inspect or check multiple plugins at once via `node tooling/cli.mjs list` or `node tooling/cli.mjs check dsh-python-repl dsh-use`.

### 3. Link into your DSH profile

Merge the plugin dependency and bundle entry into your DSH profile's `package.json`, adjusting the relative `link:` path to match your checkout:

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

If `dsh` is not in your shell `PATH` on macOS, add the desktop app's bundled CLI:

```sh
export PATH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin:$PATH"
dsh --version
```

Install the profile dependencies and restart DSH (replace `workbench` with your profile name):

```sh
dsh plugin --profile workbench install
```

The bundle already registers its loader entry; do not add a duplicate `insert`. When combining multiple plugins, consider adding [dsh-doctor](../archive/dsh-doctor/README.en.md) to run offline build checks and isolated startup probes before restarting.

### 4. Verify kernel state

In a fresh DSH session, ask the agent to run two cells:

> In cell 1, define `samples = [3, 5, 8]` and return `len(samples)`. In cell 2, run `sum(samples)` without reassigning `samples`.

Seeing `3` then `16` confirms in-session variable reuse. Serializable objects survive kernel or DSH restarts via automatic snapshots; each new conversation gets its own isolated kernel and snapshot store.

---

## Layer on More Capabilities

| Next goal | Start here |
| --- | --- |
| Control a running DSH, dispatch tasks, wait on receipts | [dsh-use](../archive/dsh-use/README.en.md) |
| Wake a session from background logs or builds | [dsh-monitor](../archive/dsh-monitor/README.en.md) |
| Bounded compaction, output guards, image & prompt hygiene | [Component Catalog · Context Hygiene](components.en.md#3-context-hygiene) |
| Pinned-commit builds, checksums, and rollback | [Maintenance](maintenance.en.md) |

## Troubleshooting

- **Build manifest or missing-file errors**: Confirm `.git`, `tooling/`, and `python-repl-core/` are present beside the plugin directory and re-run `pnpm run check`.
- **Changes not visible in DSH**: Rebuild the linked plugin and restart DSH; editing profile metadata alone does not reload cached Node modules.
- **Missing variable in cell 2**: Confirm both cells ran in the same session, or check cell 1's restore summary for any unserializable variables skipped across a restart.
- **Public issues**: Attach only fictional reproductions; report security findings privately via [SECURITY.en.md](../SECURITY.en.md).
