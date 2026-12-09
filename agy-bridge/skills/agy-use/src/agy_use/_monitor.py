"""External monitor control plane client talking to the App Sidecar bridge."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ._client import (
    call_bridge,
    normalize_conversation,
    resolve_conversation,
    validate_seconds,
)
from ._remote import build_cli_argv, invoke_launcher, resolve_route_target

_RESTART_POLICIES = ("never", "on-failure", "always")
_DELIVERY_MODES = ("steer", "inject", "followup")
_NOTIFY_ON_EXIT_MODES = ("always", "abnormal", "never")
_CONTROL_ACTIONS = ("pause", "resume", "update", "restart_now")
_CONFIG_ACTIONS = ("get", "set", "reset")


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 不能为空")
    return value.strip()


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} 必须是布尔值")
    return value


def _optional_nonneg_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} 必须是非负整数")
    return value


def _optional_str_list(value: Any, name: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{name} 必须是字符串列表")
    return list(value)


def _optional_enum(value: Any, allowed: tuple[str, ...], name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} 必须是 {' / '.join(allowed)} 之一")
    return value


def _require_enum(value: Any, allowed: tuple[str, ...], name: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} 必须是 {' / '.join(allowed)} 之一")
    return value


def _validate_workdir(workdir: str | Path | None) -> str | None:
    if workdir is None:
        return None
    if isinstance(workdir, bool) or not isinstance(workdir, (str, Path)):
        raise ValueError("workdir 必须是绝对路径")
    raw = str(workdir).strip()
    if not raw:
        raise ValueError("workdir 不能为空")
    if not os.path.isabs(raw):
        raise ValueError(f"workdir 必须是绝对路径: {raw!r}")
    return raw


def _is_archived_conversation(conv: dict[str, Any]) -> bool:
    norm = normalize_conversation(conv)
    if norm.get("archived"):
        return True
    state = conv.get("state")
    if isinstance(state, dict):
        if bool(state.get("archived", False)):
            return True
        if str(state.get("status") or "").upper() == "ARCHIVED":
            return True
    return False


async def _maybe_run_remote_monitor(
    subcommand: str,
    *positionals: str,
    host: str | None = None,
    local: bool = False,
    flags: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    target, pin_error = resolve_route_target(host, local)
    if pin_error is not None:
        return pin_error
    if target == "local":
        return None
    assert target is not None
    argv = ["-H", target, "monitor", *build_cli_argv(subcommand, *positionals, flags=flags)]
    return await invoke_launcher(argv, target=target)


async def monitor_start(
    conversation_id: str,
    *,
    command: str,
    workdir: str | Path | None = None,
    label: str | None = None,
    persistent: bool = True,
    timeout_ms: int | None = None,
    restart: str | None = None,
    delivery: str | None = None,
    ignore_stdout_lines: list[str] | None = None,
    ignore_stdout_patterns: list[str] | None = None,
    match_stdout_patterns: list[str] | None = None,
    coalesce_ms: int | None = None,
    notify_on_exit: str | None = None,
    quiet: bool = False,
    exec_host: str | None = None,
    allow_duplicate: bool = False,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """在指定 Antigravity 会话下启动后台命令监听（monitor）。"""
    _require_non_empty_str(conversation_id, "conversation_id")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command 不能为空")
    wd = _validate_workdir(workdir)
    if label is not None and not isinstance(label, str):
        raise ValueError("label 必须是字符串")
    clean_label = label.strip() if isinstance(label, str) and label.strip() else None
    _require_bool(persistent, "persistent")
    _optional_nonneg_int(timeout_ms, "timeout_ms")
    _optional_enum(restart, _RESTART_POLICIES, "restart")
    _optional_enum(delivery, _DELIVERY_MODES, "delivery")
    ignore_lines = _optional_str_list(ignore_stdout_lines, "ignore_stdout_lines")
    ignore_patterns = _optional_str_list(ignore_stdout_patterns, "ignore_stdout_patterns")
    match_patterns = _optional_str_list(match_stdout_patterns, "match_stdout_patterns")
    _optional_nonneg_int(coalesce_ms, "coalesce_ms")
    _optional_enum(notify_on_exit, _NOTIFY_ON_EXIT_MODES, "notify_on_exit")
    if not persistent:
        if delivery in ("steer", "followup"):
            raise ValueError(
                f"persistent=False 不能与 delivery={delivery!r} 同时使用：回合空闲后 Stop 钩子会终止进程导致死锁；请保持 persistent=True"
            )
        if notify_on_exit == "always":
            raise ValueError(
                "persistent=False 不能与 notify_on_exit='always' 同时使用：回合空闲后 Stop 钩子会终止进程并抑制普通退出通知；请保持 persistent=True"
            )
    _require_bool(quiet, "quiet")
    clean_exec_host = _require_non_empty_str(exec_host, "exec_host") if exec_host is not None else None
    _require_bool(allow_duplicate, "allow_duplicate")
    seconds = validate_seconds(timeout)

    remote = await _maybe_run_remote_monitor(
        "start",
        conversation_id,
        host=host,
        local=local,
        flags={
            "--command": command,
            "--workdir": wd,
            "--label": clean_label,
            "--no-persistent": not persistent,
            "--timeout-ms": timeout_ms,
            "--restart": restart,
            "--delivery": delivery,
            "--ignore-line": ignore_lines,
            "--ignore-pattern": ignore_patterns,
            "--match-pattern": match_patterns,
            "--coalesce-ms": coalesce_ms,
            "--notify-on-exit": notify_on_exit,
            "--quiet": quiet,
            "--exec-host": clean_exec_host,
            "--allow-duplicate": allow_duplicate,
            "--socket": socket_path,
            "--timeout": seconds,
        },
    )
    if remote is not None:
        return remote

    resolved = await resolve_conversation(
        conversation_id,
        include_archived=True,
        include_metadata=False,
        socket_path=socket_path,
        timeout=seconds,
    )
    if not resolved.get("ok"):
        return resolved

    exact_id = resolved["conversation_id"]
    if _is_archived_conversation(resolved["conversation"]):
        return {
            "ok": False,
            "timed_out": False,
            "socket": resolved.get("socket"),
            "conversation_id": exact_id,
            "error_code": "conversation-archived",
            "error": f"不能给已归档会话 {exact_id} 启动 monitor；请先明确取消归档",
        }

    params: dict[str, Any] = {
        "conversation_id": exact_id,
        "command": command,
        "persistent": persistent,
        "quiet": quiet,
        "allow_duplicate": allow_duplicate,
    }
    if wd is not None:
        params["workdir"] = wd
    if clean_label is not None:
        params["label"] = clean_label
        params["description"] = clean_label
    if timeout_ms is not None:
        params["timeout_ms"] = timeout_ms
    if restart is not None:
        params["restart"] = restart
    if delivery is not None:
        params["delivery"] = delivery
    if ignore_lines is not None:
        params["ignore_stdout_lines"] = ignore_lines
    if ignore_patterns is not None:
        params["ignore_stdout_patterns"] = ignore_patterns
    if match_patterns is not None:
        params["match_stdout_patterns"] = match_patterns
    if coalesce_ms is not None:
        params["coalesce_ms"] = coalesce_ms
    if notify_on_exit is not None:
        params["notify_on_exit"] = notify_on_exit
    if clean_exec_host is not None:
        params["exec_host"] = clean_exec_host

    resp = await call_bridge("monitor_start", params, socket_path=socket_path, timeout=seconds)
    if resp.get("ok"):
        resp.setdefault("conversation_id", exact_id)
    return resp


async def monitor_list(
    conversation_id: str | None = None,
    *,
    include_finished: bool = True,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """列出当前或指定会话下的后台 monitor。"""
    if conversation_id is not None:
        _require_non_empty_str(conversation_id, "conversation_id")
    _require_bool(include_finished, "include_finished")
    seconds = validate_seconds(timeout)

    pos = (conversation_id,) if conversation_id is not None else ()
    remote = await _maybe_run_remote_monitor(
        "list",
        *pos,
        host=host,
        local=local,
        flags={
            "--active-only": not include_finished,
            "--socket": socket_path,
            "--timeout": seconds,
        },
    )
    if remote is not None:
        return remote

    params: dict[str, Any] = {"include_finished": include_finished}
    if conversation_id is not None:
        resolved = await resolve_conversation(
            conversation_id,
            include_archived=True,
            include_metadata=False,
            socket_path=socket_path,
            timeout=seconds,
        )
        if not resolved.get("ok"):
            return resolved
        params["conversation_id"] = resolved["conversation_id"]

    return await call_bridge("monitor_list", params, socket_path=socket_path, timeout=seconds)


async def monitor_output(
    monitor_id: str,
    *,
    tail: int = 100,
    since_seq: int | None = None,
    include_stderr: bool = False,
    stderr_tail: int = 20,
    filter_pattern: str | None = None,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """只读查看指定 monitor 的 stdout/stderr 输出，不消费投递队列。"""
    mid = _require_non_empty_str(monitor_id, "monitor_id")
    _optional_nonneg_int(tail, "tail")
    _optional_nonneg_int(since_seq, "since_seq")
    _require_bool(include_stderr, "include_stderr")
    _optional_nonneg_int(stderr_tail, "stderr_tail")
    if filter_pattern is not None and not isinstance(filter_pattern, str):
        raise ValueError("filter_pattern 必须是字符串")
    seconds = validate_seconds(timeout)

    remote = await _maybe_run_remote_monitor(
        "output",
        mid,
        host=host,
        local=local,
        flags={
            "--tail": tail,
            "--since-seq": since_seq,
            "--stderr": include_stderr,
            "--stderr-tail": stderr_tail,
            "--filter": filter_pattern,
            "--socket": socket_path,
            "--timeout": seconds,
        },
    )
    if remote is not None:
        return remote

    params: dict[str, Any] = {
        "monitor_id": mid,
        "tail": tail,
        "include_stderr": include_stderr,
        "stderr_tail": stderr_tail,
    }
    if since_seq is not None:
        params["since_seq"] = since_seq
    if filter_pattern is not None:
        params["filter_pattern"] = filter_pattern

    return await call_bridge("monitor_output", params, socket_path=socket_path, timeout=seconds)


async def monitor_kill(
    monitor_id: str,
    *,
    reason: str | None = None,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """终止指定的 monitor 进程组并取消其自动重拉。"""
    mid = _require_non_empty_str(monitor_id, "monitor_id")
    if reason is not None and not isinstance(reason, str):
        raise ValueError("reason 必须是字符串")
    seconds = validate_seconds(timeout)

    remote = await _maybe_run_remote_monitor(
        "kill",
        mid,
        host=host,
        local=local,
        flags={
            "--reason": reason,
            "--socket": socket_path,
            "--timeout": seconds,
        },
    )
    if remote is not None:
        return remote

    params: dict[str, Any] = {"monitor_id": mid}
    if reason is not None:
        params["reason"] = reason
    return await call_bridge("monitor_kill", params, socket_path=socket_path, timeout=seconds)


async def monitor_control(
    monitor_id: str,
    *,
    action: str,
    delivery: str | None = None,
    quiet: bool | None = None,
    restart: str | None = None,
    ignore_stdout_lines: list[str] | None = None,
    ignore_stdout_patterns: list[str] | None = None,
    match_stdout_patterns: list[str] | None = None,
    coalesce_ms: int | None = None,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """动态控制指定 monitor（pause / resume / update / restart_now）。"""
    mid = _require_non_empty_str(monitor_id, "monitor_id")
    _require_enum(action, _CONTROL_ACTIONS, "action")
    _optional_enum(delivery, _DELIVERY_MODES, "delivery")
    if quiet is not None:
        _require_bool(quiet, "quiet")
    _optional_enum(restart, _RESTART_POLICIES, "restart")
    ignore_lines = _optional_str_list(ignore_stdout_lines, "ignore_stdout_lines")
    ignore_patterns = _optional_str_list(ignore_stdout_patterns, "ignore_stdout_patterns")
    match_patterns = _optional_str_list(match_stdout_patterns, "match_stdout_patterns")
    _optional_nonneg_int(coalesce_ms, "coalesce_ms")
    seconds = validate_seconds(timeout)

    has_updates = any(
        val is not None
        for val in (delivery, quiet, restart, ignore_lines, ignore_patterns, match_patterns, coalesce_ms)
    )
    if action in ("pause", "resume") and not has_updates:
        remote = await _maybe_run_remote_monitor(
            action,
            mid,
            host=host,
            local=local,
            flags={"--socket": socket_path, "--timeout": seconds},
        )
    else:
        remote = await _maybe_run_remote_monitor(
            "control",
            mid,
            host=host,
            local=local,
            flags={
                "--action": action,
                "--delivery": delivery,
                "--quiet": True if quiet is True else None,
                "--no-quiet": True if quiet is False else None,
                "--restart": restart,
                "--ignore-line": ignore_lines,
                "--ignore-pattern": ignore_patterns,
                "--match-pattern": match_patterns,
                "--coalesce-ms": coalesce_ms,
                "--socket": socket_path,
                "--timeout": seconds,
            },
        )
    if remote is not None:
        return remote

    params: dict[str, Any] = {"monitor_id": mid, "action": action}
    if delivery is not None:
        params["delivery"] = delivery
    if quiet is not None:
        params["quiet"] = quiet
    if restart is not None:
        params["restart"] = restart
    if ignore_lines is not None:
        params["ignore_stdout_lines"] = ignore_lines
    if ignore_patterns is not None:
        params["ignore_stdout_patterns"] = ignore_patterns
    if match_patterns is not None:
        params["match_stdout_patterns"] = match_patterns
    if coalesce_ms is not None:
        params["coalesce_ms"] = coalesce_ms
    return await call_bridge("monitor_control", params, socket_path=socket_path, timeout=seconds)


async def monitor_pause(
    monitor_id: str,
    *,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """暂停指定 monitor 的自动事件投递（进程继续运行并记录历史）。"""
    return await monitor_control(
        monitor_id,
        action="pause",
        socket_path=socket_path,
        timeout=timeout,
        host=host,
        local=local,
    )


async def monitor_resume(
    monitor_id: str,
    *,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """恢复指定 monitor 的自动事件投递（同时解除流控暂停）。"""
    return await monitor_control(
        monitor_id,
        action="resume",
        socket_path=socket_path,
        timeout=timeout,
        host=host,
        local=local,
    )


async def monitor_config(
    action: str = "get",
    *,
    settings: dict[str, Any] | None = None,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """读取、局部更新或重置 monitor 运行时配置。"""
    _require_enum(action, _CONFIG_ACTIONS, "action")
    if action == "set":
        if not isinstance(settings, dict):
            raise ValueError("action='set' 时必须提供 settings 字典")
    elif settings is not None:
        raise ValueError(f"action={action!r} 不接受 settings 参数")
    seconds = validate_seconds(timeout)

    remote = await _maybe_run_remote_monitor(
        "config",
        action,
        host=host,
        local=local,
        flags={
            "--json-patch": json.dumps(settings, ensure_ascii=False) if settings is not None else None,
            "--socket": socket_path,
            "--timeout": seconds,
        },
    )
    if remote is not None:
        return remote

    params: dict[str, Any] = {"action": action}
    if settings is not None:
        params["settings"] = settings
    return await call_bridge("monitor_config", params, socket_path=socket_path, timeout=seconds)
