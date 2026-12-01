[中文](README.md) | English

# Shared Python support (`agentkit`)

[← oh-my-harness](../../README.en.md)

Shared Python support library providing CLI adaptation, per-tool target selection, and SSH transport for sibling skills (`computer-use`, `remote-host`, and `shot-sheet`). Keep this internal library out of the callable agent skill list and avoid global compatibility aliases.

## Layout and dependencies

Keep `_shared` alongside `computer-use`, `remote-host`, and `shot-sheet` for source execution; each skill's wheel/sdist build bundles the modules it uses so installed packages do not require a separate global `agentkit` install.

- **`agentkit.cli`**: Exposes Python functions as CLI actions (`agentkit.cli.main(module, prog=..., actions=...)`), validating signatures, awaiting coroutines, and preserving nonzero exits and structured output.
- **`agentkit.remote`**: Implements per-tool target pins, SSH transport and config parsing, reachability diagnostics, reverse proxy tunneling, verified transfers, and notifications.
- **`agentkit.deps`**: Resolves the `computer_use` companion from the sibling source directory or an installed package (overridable via `COMPUTER_USE_SKILL`).

Implemented with the Python standard library only. Calling host support targets macOS; SSH payloads run on compatible Unix destinations; native UI adaptation requires macOS and OS permissions.

## Configuration and boundaries

- **Per-tool pins & SSH config**: Tool defaults persist in `${XDG_STATE_HOME:-~/.local/state}/<tool>/pin.json`. SSH authentication, ports, and jumps come directly from the user's SSH config rather than any compiled inventory. Optional diagnostic network labels come from `${XDG_CONFIG_HOME:-~/.config}/remote-host/networks.json`.
- **Fail loudly**: Missing libraries, remote commands, or permissions raise errors rather than falling back to another host or provisioning destinations automatically.
- **Execution scope**: Payloads run with the authenticated user's real permissions; this is not a sandbox. Preserve the distinction between recorded, scheduled, and completed work in notifications.

## Tests and license

From this directory:

```sh
python3 -m unittest discover -s tests -q
```

MIT. See [LICENSE](LICENSE).
