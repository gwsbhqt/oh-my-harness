#!/usr/bin/env python3
"""Stop hook: salience-gated reflection reminder only when >=2 tool failures occurred."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _state import load_state, read_stdin_json, save_state, session_id_from_payload, state_path_for  # noqa: E402

FAILURE_SALIENCE_THRESHOLD = 2


def main() -> int:
    try:
        payload = read_stdin_json()
        if not payload:
            print("{}")
            return 0

        # Never re-nudge during a Stop-triggered continuation.
        if payload.get("continuationActive") is True:
            print("{}")
            return 0

        term_reason = payload.get("terminationReason")
        if term_reason and term_reason != "NO_TOOL_CALL":
            print("{}")
            return 0

        sid = session_id_from_payload(payload)
        if not state_path_for(sid).is_file():
            print("{}")
            return 0

        state = load_state(sid)
        total_errors = int(state.get("total_errors", 0))
        if total_errors < FAILURE_SALIENCE_THRESHOLD or state.get("stop_nudged") is True:
            print("{}")
            return 0

        state["stop_nudged"] = True
        save_state(sid, state)
        reason = (
            f"Salience check: this session hit {total_errors} tool failures. "
            "If you uncovered a durable trap warning or verified fix worth preserving, "
            "record a concise note via `agy-memory write notes/<topic>.md`; otherwise conclude."
        )
        print(json.dumps({"decision": "continue", "reason": reason}, ensure_ascii=False))
        return 0
    except Exception:
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
