[中文](README.md) | English

# monitor-core

[← Back to Home](../README.en.md)

Pure-stdlib, harness-agnostic background process monitor runtime: process-group supervision, incremental UTF-8 line streaming, line filtering & flood throttling, flock-backed JSONL inbox, and notice formatting.

## Scope

- **100% harness-agnostic**: zero third-party dependencies and zero host-specific imports or paths; host delivery and owner checks plug in via `deliver_fn` and `check_owner_fn` callbacks (used by [`agy-bridge`](../agy-bridge/README.en.md)).
- **Modules**: `models`, `config`, `stream`, `formatting`, `inbox`, `manager`.

## Run tests

```sh
uv run --python 3.14 python -m unittest discover -s tests -v
```
