#!/usr/bin/env python3
"""Tell each conversation how to find its Python REPL and resume its data."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

SERVER_NAME = "repl_py"


START_GUIDANCE = (
    f"Python REPL ready: use mcp_{SERVER_NAME}_run / mcp_{SERVER_NAME}_kernel_state "
    f"(or call_mcp_tool(ServerName={SERVER_NAME}, ...)); see repl.help() for helpers."
)


def _data_dir() -> Path:
    env_dir = os.environ.get("PLUGIN_DATA") or os.environ.get("AGY_PYTHON_REPL_DATA")
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".gemini" / "antigravity" / "plugin_data" / "repl"


def _skills_guidance(work_dir: str | None) -> str:
    try:
        from agy_python_repl.skill_guards import discover_pyskill_commands

        commands = discover_pyskill_commands(work_dir)
    except Exception:
        return ""
    if not commands:
        return ""
    names = ", ".join(sorted(set(commands.values())))
    return (
        "Python skills available (prefer PYSKILL.md / await skills.describe(name); "
        f"call skills.<name> directly, never shell out to CLI): {names}."
    )


def _guidance_key(conversation: str, skills_msg: str = "") -> str:
    body = START_GUIDANCE if not skills_msg else f"{START_GUIDANCE}\0{skills_msg}"
    return hashlib.sha256((conversation + "\0" + body).encode()).hexdigest()


def _claim_guidance(data: Path, conversation: str, skills_msg: str = "") -> bool:
    # A changed instruction must also reach conversations opened before the update.
    key = _guidance_key(conversation, skills_msg)
    directory = data / "routing-guidance"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        (directory / key).touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        return False
    return True


def _snapshot_hint(data: Path, conversation: str) -> str:
    from agy_python_repl.builtin_tools import BUILTIN_TOOL_NAMES
    from agy_python_repl.snapshot_paths import kernel_identity, snapshot_paths
    from python_repl_core.snapshot_store import open_snapshot, read_manifest

    try:
        _, storage = kernel_identity(data, conversation)
        with open_snapshot(*snapshot_paths(data, storage), wait=False) as pair:
            if pair is None:
                return ""
            manifest = read_manifest(pair)
    except BlockingIOError:
        # Keep the hook within its deadline. The first cell waits for the snapshot.
        return ""
    except (OSError, ValueError):
        return "The saved Python REPL snapshot could not be read. The first cell will report its restore status."

    msg = "Saved Python REPL snapshot ready. The first run cell will restore it."
    saved_names = manifest.get("savedNames")
    if isinstance(saved_names, list) and saved_names:
        preview_names = ", ".join(str(n) for n in saved_names[:12])
        more = f" (+{len(saved_names) - 12} more)" if len(saved_names) > 12 else ""
        msg += f" Saved variables include {preview_names}{more}."
        if len(saved_names) >= 40:
            msg += " Use repl.prune(keep=[...]) to drop unneeded scratch variables."
        shadowed = sorted(name for name in saved_names if isinstance(name, str) and name in BUILTIN_TOOL_NAMES)
        if shadowed:
            msg += (f" Saved names match built-in helpers ({', '.join(shadowed)}). The first restore receipt will"
                    " report which user values took precedence. Keep an alias for any value you need before using"
                    f" await repl.restore_binding({shadowed[0]!r}).")
    return msg


def _fast_workspace(payload: dict) -> str | None:
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
        return paths[0]
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else None


def _pre_invocation_noop(data: Path, conversation: str, work_dir: str | None, skills_msg: str = "") -> bool:
    try:
        if not (data / "routing-guidance" / _guidance_key(conversation, skills_msg)).is_file():
            return False
        if not work_dir:
            return True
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
    from agy_python_repl.monitor.inbox import drain_inbox, has_inbox

    inbox_entries: list[dict] = []
    try:
        if has_inbox(data, conv_id):
            inbox_entries = drain_inbox(data, conv_id)
    except OSError:
        inbox_entries = []

    fast_ws = _fast_workspace(payload)
    skills_msg = _skills_guidance(fast_ws)
    if not starting and not inbox_entries and _pre_invocation_noop(data, conv_id, fast_ws, skills_msg):
        print("{}")
        return

    from agy_python_repl.session_routing import record_workspace, resolve_workspace

    try:
        record_workspace(data, conv_id, resolve_workspace(payload))
    except OSError:
        pass
    try:
        first = _claim_guidance(data, conv_id, skills_msg)
    except OSError:
        # Without a receipt only SessionStart is known to run once.
        first = starting
    hint = _snapshot_hint(data, conv_id) if starting or first else ""
    msg = " ".join(filter(None, (START_GUIDANCE if first else "", hint)))
    inject_steps: list[dict] = []
    if msg:
        inject_steps.append({"systemMessage": {"systemMessage": msg}})
    if first and skills_msg:
        inject_steps.append({"systemMessage": {"systemMessage": skills_msg}})
    for entry in inbox_entries:
        if isinstance(entry, dict):
            text = entry.get("text")
            if isinstance(text, str) and text:
                inject_steps.append({"systemMessage": {"systemMessage": text}})
    print(json.dumps({"injectSteps": inject_steps} if inject_steps else {}))


if __name__ == "__main__":
    main()
