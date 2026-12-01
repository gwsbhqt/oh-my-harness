[中文](README.md) | English

# dsh-doctor

[← oh-my-harness](../README.en.md)

Offline pre-flight checks and isolated dry-run startup for DeepSeek Harness. Before restarting the desktop app after plugin or profile edits, verify against the real App composer and an isolated temporary `DSH_HOME` that every enabled plugin activates and every `link:` build is fresh.

```sh
cd dsh-doctor
pnpm run check
node bin/doctor.mjs --json --sanitize-env
node bin/doctor.mjs --full --json --sanitize-env
```

Both the CLI and the host plugin share the core implementation in [tooling/doctor.mjs](../tooling/doctor.mjs), which relies only on Node.js built-ins.

## CLI options and host entry points

| Interface | Details |
| --- | --- |
| CLI flags | `--home`, `--profile` (default `desktop`), `--app`, `--json`, `--full`, `--repair-credentials`, `--sanitize-env`, `--timeout-ms` (default `120000`, plus up to 3s for cleanup), `-h` / `--help` |
| Exit codes | `0` passed; `1` failed; `2` CLI usage error. Items in `unverified` are reported separately and do not count as passes |
| Host tool `doctor` | Same camelCase arguments; forces `sanitizeEnv: true` and `repairCredentials: false` |
| Typert endpoint `doctor/getReport` | Read-only invocation accepting `{ "options": { "profile": "desktop" } }` and returning `{ ok, checks: [{ id, ok, message, fix? }], unverified, ... }` |

Credential permission repair is never enabled by default; only passing `--repair-credentials` on the CLI sets real credential file modes to `0600` without modifying file contents. Reports redact credential and subscription secret strings.

## Isolation and verification boundaries

- **Read-only on live config, writes confined to temp**: Copies config to a short-path temporary `DSH_HOME`, links dependencies read-only per package, disables the desktop window, and binds web services to an ephemeral loopback port without opening a browser.
- **Per-plugin activation**: Verifies every `enabled` host plugin activates cleanly (throwing `apply()` or missing services fails the check). Profiles mounting `dsh-doctor` also exercise `doctor/getReport` over a real `typertGateway`.
- **Store and client scope**: Checks `~/Library/pnpm/store/<App store version>` by exact string match (respecting `PNPM_HOME` / `XDG_DATA_HOME`, disallowing global `storeDir` overrides). Client checks verify bundle files and packaging shells only; verify React UI rendering in the live GUI.
- **Online `--full` mode**: Checks App pnpm frozen-lockfile and `minimumReleaseAge` compliance online and sends one live default-model request through the official headless runner while preserving active bundles, models, and proxy settings. Only a genuine `final` JSON response and exit `0` pass.

## Link build freshness (`link-build-freshness`)

Linked bundles can declare `dsh.build` in `package.json`:

```json
{
  "manifest": "./lib/dsh-build.json",
  "inputs": ["src", "python", "vendor", "package.json", "pnpm-lock.yaml", "cordis.patch.yml", "tsconfig.json", "tsdown.config.ts"],
  "outputs": ["lib"]
}
```

Build scripts snapshot input SHA-256 digests before compiling via `snapshotInputs()` in [tooling/build-manifest.mjs](../tooling/build-manifest.mjs), verify inputs remain unchanged after compilation, and atomically write `{ schemaVersion: 1, algorithm: "sha256", inputs, outputs }` inside the output directory (excluding the manifest itself).

`link-build-freshness` verifies full file lists and per-file hashes (up to `20000` files / `128 MiB` per package, skipping `node_modules`, `.git`, `.cache`, `__pycache__`, `.pyc`/`.pyo`): missing or corrupted manifests fail with `ok: false, status: "unverified"`; content mismatches fail with `status: "stale"`; full matches report `status: "verified"`; undeclared legacy link packages appear in `unverified`.

## Installation and tests

Add `dsh-doctor` as a `link:` dependency in your profile's `package.json` and include `"dsh-doctor"` in `dsh.profile.bundles` (bundle entry ID: `doctor`).

`pnpm run check` runs syntax checks, builds the manifest, and runs `node --test test/*.test.mjs`. App fixture tests skip automatically if the DSH Desktop app is not installed on the machine.

## License

MIT. See [LICENSE](LICENSE).
