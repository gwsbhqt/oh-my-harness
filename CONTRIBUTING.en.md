[中文](CONTRIBUTING.md) | English

# Contributing

Start with a concrete, reproducible problem, observed behavior, and a focused proposal. Open an issue before introducing new components, broad refactors, or external dependencies.

Read the [overview](README.en.md), the relevant component README, and [SECURITY.en.md](SECURITY.en.md), and follow the [Code of Conduct](CODE_OF_CONDUCT.en.md). Report vulnerabilities privately; never paste real credentials or session transcripts into public issues.

## Work Where the Code Lives

- **DSH plugins** live in root `dsh-*` directories alongside `tooling/`; the **Antigravity plugin** lives in `agy-python-repl/`; the **shared Python core** lives in `python-repl-core/`.
- **Standalone device and media skills** live in `skills/`, with shared transport and target selection in `skills/_shared/`.
- **Guides** live in `docs/` and **design essays** in `docs/design/`. Keep authoritative config tables in each component's own README instead of duplicating them.

Preserve upstream licenses and provenance whenever vendoring code (see `dsh-python-repl/vendor/PROVENANCE.md`). Use strictly fictional fixtures (`192.0.2.0/24`, `example.com`)—never commit real emails, keys, private IPs, machine hostnames, or live workspace snapshots.

## Local Checks and Verification

Run the zero-dependency public repository check first:

```sh
pnpm run check:public
```

Run the shared tooling test suite when touching `tooling/`:

```sh
pnpm run test:tooling
```

Keep component dependencies isolated per directory rather than adding a root workspace. Check the specific plugin or skill you changed:

```sh
# Example DSH plugin check
pnpm --dir dsh-monitor install --frozen-lockfile
pnpm --dir dsh-monitor run check

# Example Python skill check
uv run --no-project --with pytest --with pillow pytest skills/shot-sheet/tests -q
```

- Reproduce defects with minimal fictional fixtures matching the original failure shape, covering error propagation, cancellation, and ownership boundaries.
- When modifying `tooling/`, `python-repl-core/`, or `skills/_shared/`, run checks on affected downstream consumers.
- Validate macOS Accessibility and Swift changes on real macOS; do not run automated tests against another user's live desktop or active sessions.

When touching benchmark scripts or measured source (`dsh-compaction-bound`, etc.), verify hashes and outputs:

```sh
python3 benchmarks/run.py --check benchmarks/results.json
```

## Submitting a Pull Request

Use the [pull request template](.github/pull_request_template.md) and keep diffs focused:

1. State the problem, behavior delta, and exact commands executed with their outcomes.
2. Distinguish automated unit/contract tests from live host verification.
3. For visual or documentation edits, confirm rendered output and public-repo redline checks pass.
