[中文](maintenance.md) | English

# Maintenance and Verification

[← Docs](README.en.md) · [Contributing](../CONTRIBUTING.en.md)

## Match Checks to Changes

| Change scope | Required verification |
| --- | --- |
| Docs, links, or public metadata | `pnpm run check:public`; visually inspect rendered PNGs/SVGs for graphic edits |
| Individual `dsh-*` plugin | `pnpm run check` inside the plugin directory; run `dsh-doctor` isolated probe when host loading changes |
| `agy-python-repl` | `uv run --frozen --python 3.14 python -m unittest discover -s tests -v` and `skills/agy-use/tests`, plus `bundle.sh` + `agy plugin validate --strict` |
| Python skills (`skills/*`) | Run `pytest` in each skill's environment (e.g. `uv run --no-project --with pytest --with pillow pytest`) and verify CLI + wheel/sdist build |
| `tooling/` or `skills/_shared/` | `pnpm run test:tooling`, plus checks on every affected consumer |
| Benchmarks or measured source | `python3 benchmarks/run.py --check benchmarks/results.json`; audit changed inputs and source hashes |

`pnpm run check:public` runs with zero component dependencies installed, validating local markdown/HTML links, heading anchors, MIT license manifests, and sensitive-pattern rules. Human privacy review and live host checks remain separate steps.

## Pinned-Commit Build, Checksum Verification, and Rollback

GitHub Source code archives lack `.git`, compiled `lib/` bundles, and the self-contained `agy-python-repl` layout. The macOS-verified workflow below produces checksummed artifacts from a clean checkout (substitute any reviewed commit for `REV`):

```sh
set -eu
REV=57cfccb03b4f39121facc575a91bcff055d59fed
test -z "$(git status --porcelain)"
git checkout --detach "$REV"
test "$(git rev-parse HEAD)" = "$REV"
OUT="$(mktemp -d)"

pnpm --dir dsh-python-repl install --frozen-lockfile
uv python install 3.14
UV314="$(uv python find --managed-python 3.14)"
export PATH="$(dirname "$UV314"):$PATH"

pnpm --dir dsh-python-repl run check
pnpm --dir dsh-python-repl pack --pack-destination "$OUT"

AGY_DIR="$OUT/agy-python-repl"
sh agy-python-repl/scripts/bundle.sh "$AGY_DIR"
agy plugin validate "$AGY_DIR" --strict

git rev-parse HEAD > "$OUT/SOURCE_COMMIT"
set -- "$OUT"/*.tgz
test -f "$1"
tar -tzf "$1" package/lib/index.js package/lib/dsh-build.json package/vendor/PROVENANCE.md package/vendor/prime/LICENSE package/LICENSE
test -f "$AGY_DIR/_bundled/vendor/PROVENANCE.md"
test -f "$AGY_DIR/_bundled/vendor/prime/LICENSE"
test -f "$AGY_DIR/LICENSE"
test -x "$AGY_DIR/scripts/start_mcp.sh"
test -x "$AGY_DIR/skills/agy-use/scripts/agy-use"

(cd "$OUT" && shasum -a 256 ./*.tgz > DSH-SHA256SUMS)
(
  AGY_UNSORTED=$(mktemp "$OUT/.AGY-SHA256SUMS.XXXXXX")
  AGY_SORTED="$AGY_UNSORTED.sorted"
  trap 'rm -f "$AGY_UNSORTED" "$AGY_SORTED"' EXIT
  trap 'exit 1' HUP INT TERM
  (cd "$AGY_DIR" && find . -type f -exec shasum -a 256 {} + > "$AGY_UNSORTED")
  LC_ALL=C sort "$AGY_UNSORTED" > "$AGY_SORTED"
  mv "$AGY_SORTED" "$OUT/AGY-SHA256SUMS"
)
```

> If `agy-python-repl` Python tests hit `AF_UNIX path too long` on macOS, re-run with a shorter `TMPDIR` (for example `TMPDIR=/tmp`).

### Offline Receipt Verification

Extract a delivery archive into a fresh empty directory and run from the directory containing `SOURCE_COMMIT` (normalizing optional leading `./` on `shasum` filenames before sorted comparison):

```sh
set -e
OUT="$PWD"
AGY_DIR="$OUT/agy-python-repl"
REV=57cfccb03b4f39121facc575a91bcff055d59fed
test "$(cat "$OUT/SOURCE_COMMIT")" = "$REV"
(cd "$OUT" && shasum -a 256 -c DSH-SHA256SUMS)
test -x "$AGY_DIR/scripts/start_mcp.sh"
test -x "$AGY_DIR/skills/agy-use/scripts/agy-use"
(
  AGY_TMP=$(mktemp -d "${TMPDIR:-/tmp}/agy-verify.XXXXXX")
  trap 'rm -rf "$AGY_TMP"' EXIT
  trap 'exit 1' HUP INT TERM
  AGY_NORMALIZE='s/^([0-9a-f]{64} [ *])\.\//\1/'
  sed -E "$AGY_NORMALIZE" "$OUT/AGY-SHA256SUMS" > "$AGY_TMP/expected.unsorted"
  LC_ALL=C sort "$AGY_TMP/expected.unsorted" > "$AGY_TMP/expected"
  (cd "$AGY_DIR" && find . -type f -exec shasum -a 256 {} + > "$AGY_TMP/current.raw")
  sed -E "$AGY_NORMALIZE" "$AGY_TMP/current.raw" > "$AGY_TMP/current.unsorted"
  LC_ALL=C sort "$AGY_TMP/current.unsorted" > "$AGY_TMP/current"
  diff -u "$AGY_TMP/expected" "$AGY_TMP/current"
)
```

### Installing Artifacts and Rollback

Host artifacts are not interchangeable: **DSH** requires the verified `.tgz` referenced by an absolute `file:` spec in your profile (installed with DSH's bundled `pnpm` and verified with `dsh-doctor` before restart); **Antigravity** requires the verified `$AGY_DIR` directory (`agy plugin validate "$AGY_DIR" --strict && agy plugin install "$AGY_DIR"`, followed by reloading the MCP server and opening a new conversation).

To roll back, keep the previous verified artifact set: repoint DSH's `file:` dependency back to the previous `.tgz` and reinstall, or re-run `agy plugin validate` and `agy plugin install` on `$PREVIOUS_AGY_DIR` and confirm zero diff against the installed path from `agy plugin list --json`.

## Pre-Release Checklist

1. Review the diff for scope, bilingual parity, and zero dependency on private configuration.
2. Run all affected checks plus `pnpm run check:public`, separating live host verification from unit tests.
3. Audit the working tree, packaged archives, and commit author emails for leaked credentials, private IPs, hostnames, or personal paths.
4. Update [CHANGELOG.en.md](../CHANGELOG.en.md) before tagging the verified commit.
