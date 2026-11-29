# python-repl-core

Shared Python core for persistent Prime REPL kernel hosts (`dsh-python-repl`, `agy-python-repl`).

Provides:
- `python_repl_core.kernel_client`: Async stdio JSONL client (protocol 3) for `vendor/prime/rlm/repl.py`.
- `python_repl_core.snapshot_names` preserves user variable names and shared references between snapshot records. Using a built-in inside a function leaves the restored workspace list unchanged. Explicit assignments to built-in names are restored. On CPython 3.14, functions with deferred type annotations can be saved, copied, and restored even when the names used only for type checking are unavailable at runtime.
- `python_repl_core.snapshot_store` commits the data and manifest together. Existing snapshot paths stay readable as files. Readers can hold one generation across a later save.
- `python_repl_core.preview`: Bounded, read-only object previewer.
- `python_repl_core.output_budget`: Head/tail output truncation with overflow file spill.
- `python_repl_core.skill_discovery` & `skills_runtime`: Trusted Python skill discovery and `skills.*` namespace loader.
- `python_repl_core.skill_dependencies` checks declared runtime requirements before import and prepares missing packages in the host's kernel environment.
- `python_repl_core.compat.rlm`: Minimal `bash` and `factory` shims for `rlm.repl`.
