#!/usr/bin/env python3
"""PostToolUse hook: track consecutive tool errors and inject a loop-breaker nudge at streak >= 3."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _state import load_state, read_stdin_json, save_state, session_id_from_payload  # noqa: E402

STREAK_THRESHOLD = 3


def _is_error(payload: dict[str, Any]) -> bool:
    if payload.get("error"):
        return True
    if payload.get("isError") is True or payload.get("is_error") is True:
        return True
    if str(payload.get("status", "")).lower() == "error":
        return True
    return False


def _call_signature(payload: dict[str, Any]) -> tuple[str, str]:
    call = payload.get("toolCall")
    if not isinstance(call, dict):
        return ("unknown", "")
    name = str(call.get("name") or "unknown")
    args = call.get("args")
    try:
        serialized = json.dumps(args, sort_keys=True, ensure_ascii=False)
    except TypeError:
        serialized = str(args)
    digest = hashlib.sha256(f"{name}:{serialized}".encode("utf-8")).hexdigest()[:16]
    return (name, digest)


def main() -> int:
    try:
        payload = read_stdin_json()
        if not payload:
            print("{}")
            return 0

        sid = session_id_from_payload(payload)
        state = load_state(sid)

        if _is_error(payload):
            tool_name, sig = _call_signature(payload)
            state["streak"] = int(state.get("streak", 0)) + 1
            state["total_errors"] = int(state.get("total_errors", 0)) + 1
            if sig and sig == state.get("last_fail_sig"):
                state["identical_fail_streak"] = int(state.get("identical_fail_streak", 0)) + 1
            else:
                state["identical_fail_streak"] = 1
                state["last_fail_sig"] = sig
            save_state(sid, state)

            streak = state["streak"]
            if streak >= STREAK_THRESHOLD:
                repeat_note = (
                    " (identical failing call repeated)"
                    if state["identical_fail_streak"] >= STREAK_THRESHOLD
                    else ""
                )
                nudge = (
                    f"<SYSTEM_MESSAGE>Loop-breaker: {streak} consecutive tool errors "
                    f"(latest: {tool_name}){repeat_note}. Pause and step back: inspect the root cause, "
                    f"check `agy-memory search` for known traps, and change strategy instead of retrying "
                    f"the same failing approach.</SYSTEM_MESSAGE>"
                )
                print(
                    json.dumps(
                        {"injectSteps": [{"systemMessage": {"systemMessage": nudge}}]},
                        ensure_ascii=False,
                    )
                )
                return 0
        else:
            if state.get("streak", 0) != 0 or state.get("last_fail_sig"):
                state["streak"] = 0
                state["identical_fail_streak"] = 0
                state["last_fail_sig"] = ""
                save_state(sid, state)

        print("{}")
        return 0
    except Exception:
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
