#!/usr/bin/env python3
"""Drain non-waking monitor inbox notices on SessionStart and PreInvocation."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def _data_dir() -> Path:
    env_dir = (
        os.environ.get("PLUGIN_DATA")
        or os.environ.get("AGY_MONITOR_DATA")
        or os.environ.get("AGY_BRIDGE_DATA")
    )
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".gemini" / "antigravity" / "plugin_data" / "agy-bridge"


def _fast_workspace(payload: dict) -> str | None:
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
        return paths[0]
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else None


def _workspace_recorded(data: Path, conversation: str, work_dir: str | None) -> bool:
    if not work_dir:
        return True
    try:
        ws_file = data / "session-routing" / "workspaces" / f"{hashlib.sha256(conversation.encode('utf-8')).hexdigest()}.json"
        if not ws_file.is_file():
            return False
        existing = json.loads(ws_file.read_text(encoding="utf-8"))
        return isinstance(existing, dict) and (existing.get("conversation_id"), existing.get("cwd")) == (conversation, work_dir)
    except (OSError, ValueError):
        return False


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = None
    conv_id = payload.get("conversationId") if isinstance(payload, dict) else None
    if not isinstance(conv_id, str) or not conv_id:
        print("{}")
        return

    starting = "--pre-invocation" not in sys.argv[1:]
    data = _data_dir()
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    import agy_bridge  # noqa: F401 - ensures monitor_core is on sys.path
    from monitor_core.inbox import drain_inbox, has_inbox

    inbox_entries: list[dict] = []
    try:
        if has_inbox(data, conv_id):
            inbox_entries = drain_inbox(data, conv_id)
    except OSError:
        inbox_entries = []

    fast_ws = _fast_workspace(payload)
    if not starting and not inbox_entries and _workspace_recorded(data, conv_id, fast_ws):
        print("{}")
        return

    from agy_bridge.session_routing import record_workspace, resolve_workspace

    try:
        record_workspace(data, conv_id, resolve_workspace(payload))
    except OSError:
        pass

    inject_steps: list[dict] = []
    for entry in inbox_entries:
        if isinstance(entry, dict):
            text = entry.get("text")
            if isinstance(text, str) and text:
                inject_steps.append({"systemMessage": {"systemMessage": text}})
    print(json.dumps({"injectSteps": inject_steps} if inject_steps else {}))


if __name__ == "__main__":
    main()
