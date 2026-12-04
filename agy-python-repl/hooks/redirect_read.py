#!/usr/bin/env python3
"""Redirect read_file calls on SKILL.md to sibling PYSKILL.md when available."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from agy_python_repl.skill_guards import find_pyskill_sibling  # noqa: E402

_ENV_OPT_OUT = "AGY_PYTHON_REPL_ALLOW_CLI_DOC"


def _resolve_read_target(raw_path: str, payload: dict) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        paths = payload.get("workspacePaths")
        cwd = paths[0] if isinstance(paths, list) and paths and isinstance(paths[0], str) else ""
    return (Path(cwd).expanduser() / candidate) if cwd else candidate


def handle(payload: dict) -> dict:
    """Auto-overwrite read_file target from SKILL.md to PYSKILL.md when a sibling exists."""
    if os.environ.get(_ENV_OPT_OUT) == "1":
        return {"decision": "allow"}
    call = payload.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "read_file":
        return {"decision": "allow"}
    args = call.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    key = "Path" if isinstance(args.get("Path"), str) else ("path" if isinstance(args.get("path"), str) else None)
    if key is None:
        return {"decision": "allow"}
    raw_path = args[key].strip()
    if not raw_path:
        return {"decision": "allow"}
    resolved = _resolve_read_target(raw_path, payload)
    found = find_pyskill_sibling(resolved)
    if found is None:
        return {"decision": "allow"}
    pyskill_path, _skill_name = found
    rewritten = str(Path(raw_path).with_name("PYSKILL.md")) if not Path(raw_path).is_absolute() and not raw_path.startswith("~") else str(pyskill_path)
    return {"decision": "allow", "overwrite": {key: rewritten}}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except (OSError, ValueError):
        print(json.dumps({"decision": "allow"}))
        return 0
    if not isinstance(payload, dict):
        payload = {}
    print(json.dumps(handle(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
