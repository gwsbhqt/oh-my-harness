[中文](README.md) | English

# computer-use

[← oh-my-harness](../../README.en.md)

Inspect and control explicitly bound macOS native applications, browser chrome, and OS dialogs without stealing foreground focus. For DOM interactions inside web pages, use [browser-use](../browser-use/README.en.md).

Native operations run through a locally compiled Swift executor using Accessibility, CoreGraphics, and targeted events; the Python layer provides async app/window handles, snapshot element queries, task-ownership checks, and a matching CLI.

## See it work

Writing a fictional checklist in TextEdit, editing two lines, and reading the window contents back after every step:

![computer-use writing and editing a fictional checklist in a real TextEdit window, reading it back at each step](../../docs/assets/computer-use.gif)

## Requirements and installation

macOS only. Requires Python 3.12+ and Xcode Command Line Tools with a working `swift` compiler. The Swift executor compiles locally on first use and caches at `${XDG_CACHE_HOME:-~/.cache}/computer-use/build`; do not copy cached binaries across machines or architectures.

- **CLI install**: `uv tool install ./skills/computer-use` (the wheel bundles the Swift source, launcher, and shared routing code). Running directly from source requires the sibling `skills/_shared` directory and `scripts/computer-use` on `PATH`.
- **Agent discovery**: Place this directory on the host's skill search path. Python skill kernels read [PYSKILL.md](PYSKILL.md) (`skills.computer_use`); CLI agents read [SKILL.md](SKILL.md).

```sh
computer-use --local version --json
computer-use --local capabilities --json
computer-use --local perms --json
```

## Bind, inspect, act, inspect again

Check Accessibility (native tree & actions) and Screen Recording (screenshots) permissions on the target host before acting (`version` succeeding does not imply either grant), and bind a unique task `scope` and stable window reference:

```python
permissions = await skills.computer_use.perms(host="local")
windows = await skills.computer_use.windows("Calculator", host="local")
```

Standard loop:

1. **Bind & inspect**: Use the stable window ref (`id` / `pid` / `startedAt`) returned by `windows()`, then `snap`. Window titles alone cannot disambiguate multi-window browsers.
2. **Locate & act**: Prefer developer `id` or unique `label`. Re-inspect whenever the UI changes or a snapshot is truncated/timed out; never reuse stale indices.
3. **Verify**: Re-read the same window or resulting document after input; an input receipt proves only delivery, not the application outcome.

See [shared operating rules](references/common.md), [Python interface](references/interfaces.md), [CLI reference](references/cli.md), and [maintenance guide](references/maintenance.md) for full details.

## Boundaries, configuration, and remote hosts

- **Targeted input & private APIs**: Targeted input never silently falls back to global foreground events; explicit global input (`--system` / `key(..., system=True)`) or coordinate mode (`--coord`) affects the active foreground app. Selected targeted mouse and synthetic-focus actions use **private SkyLight interfaces** that may break on macOS updates and fail explicitly instead of switching to global mouse paths.
- **Environment variables**: `COMPUTER_USE_CONTEXT_ID` sets default task scope; `COMPUTER_USE_NO_AUTOLAUNCH=1` prevents `snap` from launching closed apps; `COMPUTER_USE_SKILL` points to this source tree; `COMPUTER_USE_NO_SERVE=1` disables the persistent `serve` worker.
- **Remote hosts**: Uses `skills/_shared/agentkit` over real SSH aliases, requiring `computer-use` and OS permissions on the destination. Missing tools or permissions fail immediately with no local fallback or auto-install. Neither the executor nor Python kernel is a sandbox.

## Tests and license

Run unit tests from `skills/` (live GUI tests require explicit opt-in and OS permissions):

```sh
uv run --project computer-use --extra test python -m unittest discover -s computer-use/tests -q
```

MIT. See [LICENSE](LICENSE). Targeted input adapts upstream work; keep [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [VENDORED.md](VENDORED.md) on redistribution.
