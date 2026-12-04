[中文](README.md) | English

# python-repl-core

[← oh-my-harness](../README.en.md)

Shared Python core for [dsh-python-repl](../archive/dsh-python-repl/README.en.md) (archived) and [agy-python-repl](../agy-python-repl/README.en.md): async kernel client, atomic snapshots with CPython 3.14 annotation support, bounded previews, spill formatting, and the `skills.*` runtime.

## Why a shared core

Both hosts drive the same unmodified upstream Prime kernel ([`vendor/prime/rlm/repl.py`](vendor/prime/rlm/repl.py), protocol 3) behind different host tool bridges. Centralizing protocol framing, snapshot safety, output bounding, and skill loading keeps both runtimes consistent:

- **Predictable cell prelude**: `prelude` pre-binds `json`, `os`, `re`, `sys`, `time`, `asyncio`, `Path`, `Counter`, `defaultdict`, `timedelta`, and `timezone` so cells do not fail on missing stdlib imports after a `bash` step or kernel restart.
- **Atomic snapshot publication**: `snapshot_store` commits the pickle payload and manifest together behind a POSIX symlink so open readers keep a consistent generation across concurrent saves. `snapshot_names` preserves shared container identity and explicit bindings; `snapshot_annotations` pickles CPython 3.14 deferred annotations (`__annotate__`) without evaluating type-checking-only symbols at runtime.
- **Bounded display and safe introspection**: `output_budget` truncates oversized output at head/tail and spills full text to disk; `preview` and `introspect` summarize values and signatures without running arbitrary `__repr__` hooks.
- **Dependency-aware skills**: `skill_discovery` scans trusted and workspace roots, `skill_dependencies` installs declared requirements into the host kernel venv via `uv`, and `skills_runtime` binds the `skills.<import_name>` namespace with source-mtime `stale` detection and in-session `await skills.reload(...)` hot reload.

## Module layout

| Area | Modules | Responsibility |
|---|---|---|
| Kernel & protocol | `kernel_client` | Async stdio JSONL client (protocol 3) for `rlm/repl.py` |
| | `prelude`, `idle` | Preloaded stdlib names; live task/thread/subprocess checks for idle reclaim |
| | `compat.rlm` | Minimal `bash` and `factory` shims expected by `rlm.repl` |
| Snapshots & recovery | `snapshot_store` | Atomic data + manifest commits and generation-safe snapshot reads |
| | `snapshot_names`, `snapshot_annotations` | User binding preservation, shared references, and CPython 3.14 deferred annotations |
| | `snapshot_errors`, `snapshot_resources` | Custom exception fields and openpyxl workbook/worksheet/cell graph restoration |
| | `recovery_copies` | Explicit per-session copies of live variables when partial restore protects an older snapshot |
| Display & introspection | `output_budget`, `preview` | Head/tail truncation with overflow spill; read-only bounded object previews |
| | `introspect`, `panel_preview`, `panel_state` | O(1) size reporting, 3.14-safe signatures, and side-pane metadata |
| | `search_results`, `figures` | Read-only `glob`/`grep` result views and repeated pixel-counting detection |
| Skills & packages | `skill_discovery`, `skill_dependencies` | Skill discovery and `pyproject.toml` dependency provisioning in the kernel venv |
| | `skills_runtime`, `skill_listing`, `packages` | `skills.*` loader, paginated catalog display, and `repl.install` |

## Requirements and packaging

- **Python**: `>=3.11` (both hosts default to uv-managed Python 3.14).
- **Optional `skills` extra**: `ruamel.yaml>=0.18.6,<0.20`, `packaging>=24.2` (see [`pyproject.toml`](pyproject.toml)).

Both hosts bundle `python-repl-core/src/python_repl_core` during their build or packaging step:

- `dsh-python-repl`: copied into plugin build output by `scripts/build.mjs` (declared in [`dsh-python-repl/package.json`](../archive/dsh-python-repl/package.json)).
- `agy-python-repl`: copied into `_bundled/python_repl_core` by [`agy-python-repl/scripts/bundle.sh`](../agy-python-repl/scripts/bundle.sh).

## Tests

```sh
cd python-repl-core
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --with "packaging>=24.2" \
  python -m unittest discover -s tests -p 'test_*.py' -v
```

Unit tests cover idle blockers (`test_idle.py`), introspection (`test_introspect.py`), recovery copies (`test_recovery_copies.py`), skill dependencies and runtime loading (`test_skill_dependencies.py`, `test_skills_runtime.py`), and atomic snapshot store/error/resource handling (`test_snapshot_store.py`, `test_snapshot_errors.py`, `test_snapshot_resources.py`).

## License

MIT. See [LICENSE](../LICENSE).
