#!/usr/bin/env python3
"""Route desktop AGY Bridge monitor calls and sweep ephemeral monitors on Stop."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_SERVERS = ("agy-bridge_bridge", "agy_bridge_bridge")
_SCOPED_TOOLS = (
    "monitor",
    "monitor_output",
    "monitor_kill",
    "monitor_list",
    "monitor_control",
    "monitor_config",
)
_DIRECT_NAMES = frozenset(f"mcp_{s}_{t}" for s in _SERVERS for t in _SCOPED_TOOLS)


def _might_be_bridge_call(payload: dict) -> bool:
    call = payload.get("toolCall")
    if not isinstance(call, dict):
        return False
    name = call.get("name")
    if name in _DIRECT_NAMES:
        return True
    if name == "call_mcp_tool":
        args = call.get("args")
        return isinstance(args, dict) and args.get("ServerName") in _SERVERS and args.get("ToolName") in _SCOPED_TOOLS
    return False


def handle(payload: dict, event: str) -> dict:
    if event == "--sweep-conversation" and payload.get("fullyIdle") is not True:
        return {}
    if event != "--sweep-conversation" and not _might_be_bridge_call(payload):
        return {"decision": "allow"} if not event else {}

    sys.dont_write_bytecode = True
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from agy_bridge.session_routing import (
        SessionRoutingError,
        data_dir_from_env,
        discard_conversation_calls,
        extract_bridge_call,
        finish_call,
        register_call,
        require_conversation_id,
        resolve_workspace,
    )

    if event == "--sweep-conversation":
        conv_id = require_conversation_id(payload.get("conversationId"))
        discard_conversation_calls(data_dir_from_env(), conv_id)
        try:
            from agy_bridge.client import call_monitor_bridge_sync

            call_monitor_bridge_sync("monitor_conversation_idle", {"conversation_id": conv_id}, timeout=4.0)
        except Exception:
            pass
        return {}
    extracted = extract_bridge_call(payload)
    if extracted is None:
        return {"decision": "allow"} if not event else {}
    tool, args, deferred, call_id = extracted
    conversation = require_conversation_id(payload.get("conversationId"))
    data_dir = data_dir_from_env()
    if event == "--post-tool-use":
        finish_call(data_dir, tool, args, conversation, call_id)
        return {}
    if tool == "monitor" and args.get("persistent") is False:
        from monitor_core import load_config, validate_monitor_persistence

        try:
            default_delivery = load_config(data_dir).delivery
        except (OSError, ValueError):
            default_delivery = "steer"
        persistence_err = validate_monitor_persistence(
            persistent=False,
            delivery=args.get("delivery"),
            notify_on_exit=args.get("notify_on_exit"),
            default_delivery=default_delivery,
        )
        if persistence_err:
            raise SessionRoutingError(persistence_err)
    updates = register_call(data_dir, tool, args, conversation, call_id, workspace=resolve_workspace(payload))
    if updates:
        return {"decision": "allow", "overwrite": {"Arguments": {**args, **updates}} if deferred else updates}
    return {"decision": "allow"}


def main() -> None:
    event = next(iter(sys.argv[1:]), "")
    if event not in ("", "--post-tool-use", "--sweep-conversation"):
        print("{}")
        return
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("Missing tool invocation")
        result = handle(payload, event)
    except Exception as exc:
        if type(exc).__name__ == "SessionRoutingError":
            result = {} if event else {"decision": "deny", "reason": str(exc)}
        elif isinstance(exc, (OSError, ValueError, TypeError, OverflowError, KeyError)):
            result = {} if event else {"decision": "deny", "reason": "Check the AGY Bridge arguments and plugin data directory, then retry."}
        else:
            raise
    print(json.dumps(result))


if __name__ == "__main__":
    main()
