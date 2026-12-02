"""Shared lightweight state and stdin helpers for agy-memory hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = Path("/tmp/agy-memory-hooks")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def read_stdin_json() -> dict[str, Any]:
    """Read a JSON object from stdin, failing open to {} on any error."""
    try:
        raw = sys.stdin.read()
        if not raw or not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def state_dir() -> Path:
    env_dir = os.environ.get("AGY_MEMORY_HOOK_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return DEFAULT_STATE_DIR


def session_id_from_payload(payload: dict[str, Any]) -> str:
    raw = payload.get("conversationId") or payload.get("sessionId") or ""
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if _SAFE_ID_RE.match(s) and ".." not in s:
            return s
        return hashlib.sha256(s.encode("utf-8")).hexdigest()[:32]
    return "default"


def state_path_for(session_id: str) -> Path:
    return state_dir() / f"{session_id}.json"


def load_state(session_id: str) -> dict[str, Any]:
    path = state_path_for(session_id)
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {
        "streak": 0,
        "total_errors": 0,
        "identical_fail_streak": 0,
        "last_fail_sig": "",
        "stop_nudged": False,
    }


def save_state(session_id: str, state: dict[str, Any]) -> None:
    sdir = state_dir()
    try:
        sdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = sdir / f"{session_id}.json"
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(sdir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except Exception:
        pass
