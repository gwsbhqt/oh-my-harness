"""FastMCP server for Antigravity Python REPL."""

from __future__ import annotations

import argparse
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from agy_python_repl.display import render_kernel_state, render_run_code
from agy_python_repl.health import write_server_health
from agy_python_repl.manager import KernelManager, _STARTUP_SOURCE_MTIME
from agy_python_repl.monitor import (
    MonitorManager,
    call_monitor_bridge_async,
    default_bridge_socket_path,
    render_monitor_config,
    render_monitor_control,
    render_monitor_kill,
    render_monitor_list,
    cap_monitor_output_receipt,
    render_monitor_output,
    render_monitor_start,
)
from agy_python_repl.session_routing import (
    mark_conversation_service,
    require_standalone_directory,
    resolve_execution_context,
    resolve_monitor_context,
)

ToolReply = Annotated[CallToolResult, dict[str, Any]]

APP_URI = "ui://agy-python-repl/panel.html"

PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Python REPL"},
        ]
    },
}

APP_ONLY_META = {
    "ui": {"visibility": ["app"]},
}

_manager = KernelManager()
_inprocess_monitors: MonitorManager | None = None
_conversation_service = False


def _use_inprocess_monitors() -> bool:
    if os.environ.get("AGY_MONITOR_INPROCESS", "").strip() == "1":
        return True
    if _conversation_service:
        return False
    return not default_bridge_socket_path().exists()


def _get_inprocess_monitors() -> MonitorManager:
    global _inprocess_monitors
    if _inprocess_monitors is None or _inprocess_monitors.data_dir != _manager.data_dir:
        _inprocess_monitors = MonitorManager(_manager.data_dir)
    return _inprocess_monitors


async def _dispatch_inprocess_monitor(op: str, params: dict[str, Any]) -> dict[str, Any]:
    mgr = _get_inprocess_monitors()
    if op == "monitor_start":
        return await mgr.start(
            conversation_id=params.get("conversation_id") or "default",
            command=params.get("command") or "",
            description=params.get("description"),
            workdir=params.get("workdir"),
            persistent=params["persistent"] if params.get("persistent") is not None else True,
            timeout_ms=params.get("timeout_ms"),
            restart=params.get("restart"),
            delivery=params.get("delivery"),
            ignore_stdout_lines=params.get("ignore_stdout_lines"),
            ignore_stdout_patterns=params.get("ignore_stdout_patterns"),
            match_stdout_patterns=params.get("match_stdout_patterns"),
            coalesce_ms=params.get("coalesce_ms"),
            notify_on_exit=params.get("notify_on_exit"),
            quiet=params["quiet"] if params.get("quiet") is not None else False,
            host=params.get("host"),
            allow_duplicate=params["allow_duplicate"] if params.get("allow_duplicate") is not None else True,
        )
    if op == "monitor_list":
        include_finished = params.get("include_finished")
        return await mgr.list(
            conversation_id=params.get("conversation_id"),
            include_finished=True if include_finished is None else bool(include_finished),
        )
    if op == "monitor_output":
        return await mgr.output(
            params.get("monitor_id") or "",
            conversation_id=params.get("conversation_id"),
            tail=params["tail"] if params.get("tail") is not None else 100,
            since_seq=params.get("since_seq"),
            include_stderr=bool(params.get("include_stderr", False)),
            stderr_tail=params["stderr_tail"] if params.get("stderr_tail") is not None else 20,
            filter_pattern=params.get("filter_pattern"),
        )
    if op == "monitor_kill":
        return await mgr.kill(
            params.get("monitor_id") or "",
            conversation_id=params.get("conversation_id"),
            reason=params.get("reason"),
        )
    if op == "monitor_control":
        return await mgr.control(
            params.get("monitor_id") or "",
            conversation_id=params.get("conversation_id"),
            action=params.get("action") or "",
            delivery=params.get("delivery"),
            quiet=params.get("quiet"),
            restart=params.get("restart"),
            ignore_stdout_lines=params.get("ignore_stdout_lines"),
            ignore_stdout_patterns=params.get("ignore_stdout_patterns"),
            match_stdout_patterns=params.get("match_stdout_patterns"),
            coalesce_ms=params.get("coalesce_ms"),
        )
    if op == "monitor_config":
        action = params.get("action") or "get"
        if action == "get":
            return await mgr.get_config()
        if action == "set":
            return await mgr.update_config(params.get("settings") or {})
        if action == "reset":
            return await mgr.reset_config()
        return {"ok": False, "error_code": "invalid-argument", "error": f"Unsupported action: {action!r}"}
    return {"ok": False, "error_code": "unknown-op", "error": f"Unknown monitor operation: {op}"}


async def _call_monitor(op: str, params: dict[str, Any], *, timeout: float = 15.0) -> dict[str, Any]:
    if _use_inprocess_monitors():
        return await _dispatch_inprocess_monitor(op, params)
    res = await call_monitor_bridge_async(op, params, timeout=timeout)
    if not _conversation_service and not res.get("ok") and res.get("error_code") == "sidecar-unavailable":
        return await _dispatch_inprocess_monitor(op, params)
    return res


@asynccontextmanager
async def _lifespan(_app: FastMCP):
    global _inprocess_monitors
    if _conversation_service:
        mark_conversation_service(_manager.data_dir)
    _manager.start_maintenance()
    try:
        yield
    finally:
        await _manager.shutdown_all()
        if _inprocess_monitors is not None:
            await _inprocess_monitors.shutdown()
            _inprocess_monitors = None


def _fastmcp_log_level() -> Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]:
    level = os.environ.get("AGY_REPL_LOG_LEVEL", "WARNING").strip().upper()
    if level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        return level  # type: ignore[return-value]
    return "WARNING"


mcp = FastMCP("agy-python-repl", lifespan=_lifespan, log_level=_fastmcp_log_level())


def _reply(receipt: dict[str, Any], text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=receipt)


@mcp.tool(
    name="run",
    title="Run Python Code",
    description=(
        "Execute a persistent Python cell (default for Python, multi-file search/read via prebound "
        "glob/grep(.matches[{path,lineNumber,line}])/read(.lines[{number,text}],.text)/repl.*, "
        "data analysis, and non-daemon bash tests/builds). State persists across turns; pass `timeout_seconds` above 60s for long runs."
    ),
)
async def run_code(
    code: Annotated[str, Field(description=(
        "Compact persistent Python with top-level await: batch related reads/analysis/writes in one cell, "
        "omit comments, blank lines, and multi-line pretty-printing for short lists/dicts/calls. "
        "Keep parsed datasets and helper functions in persistent kernel variables across turns—never re-read unchanged files, "
        "write temp .py scripts to run via bash, or rewrite whole files from multiline strings (use edit(...)). "
        "Assign working data silently and keep stdout concise (never print() whole files/diffs); stdout and a non-None trailing expression display."
    ))],
    timeout_seconds: Annotated[
        float | SkipJsonSchema[None],
        Field(description=("An explicit limit covers kernel startup and the cell, in seconds (AGY MCP calls cap at ~180s; keep <=150s). "
                           "If omitted, the cell gets 60 seconds after startup."), json_schema_extra={"default": 60.0}),
    ] = None,
    cwd: Annotated[str | None, Field(description="Optional working directory path; defaults to the conversation workspace.")] = None,
    kernel: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    effective_kernel, work_dir = resolve_execution_context(
        _manager.data_dir,
        "run",
        {"code": code, "timeout_seconds": timeout_seconds, "cwd": cwd, "kernel": kernel},
        managed=_conversation_service,
    )
    receipt = await _manager.run_code(
        code,
        kernel=effective_kernel,
        timeout_seconds=timeout_seconds,
        cwd=work_dir,
    )
    return _reply(receipt, render_run_code(receipt))


@mcp.tool(
    title="Manage Kernel State",
    description=(
        "Inspect this session's Python kernel or take a snapshot. Use history for recent cell timings and status. "
        "Restart saves variables "
        "and checks that they restore in a fresh process. Reset clears the kernel and deletes its snapshot."
    ),
)
async def kernel_state(
    action: Annotated[
        Literal["list", "vars", "history", "snapshot", "restore", "restart", "reset"],
        Field(description="Kernel management operation to run on this session's Python kernel."),
    ],
    cwd: Annotated[str | None, Field(description="Optional working directory path; defaults to the conversation workspace.")] = None,
    kernel: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    effective_kernel, work_dir = resolve_execution_context(
        _manager.data_dir,
        "kernel_state",
        {"action": action, "cwd": cwd, "kernel": kernel},
        managed=_conversation_service,
    )
    receipt = await _manager.kernel_state(action, kernel=effective_kernel, cwd=work_dir)
    return _reply(receipt, render_kernel_state(action, receipt))


def _panel_manager() -> KernelManager:
    if not _conversation_service:
        require_standalone_directory(_manager.data_dir)
    return _manager


async def _overview_with_monitors(kernel: str | None = None) -> dict[str, Any]:
    overview = _panel_manager().get_overview(kernel=kernel)
    monitors: list[dict[str, Any]] = []
    try:
        if _use_inprocess_monitors():
            if _inprocess_monitors is not None and _inprocess_monitors.data_dir == _manager.data_dir:
                res = await _inprocess_monitors.list(include_finished=True)
                if res.get("ok") and isinstance(res.get("monitors"), list):
                    monitors = res["monitors"]
        elif default_bridge_socket_path().exists():
            res = await call_monitor_bridge_async("monitor_list", {"include_finished": True}, timeout=2.0)
            if res.get("ok") and isinstance(res.get("monitors"), list):
                monitors = res["monitors"]
    except Exception:
        monitors = []
    overview["monitors"] = monitors
    return overview


@mcp.tool(
    name="monitor",
    title="Monitor Command",
    description=(
        "Start a long-running background command whose stdout lines are streamed into this conversation "
        "without polling loops. Stderr is captured to a separate log file."
    ),
)
async def monitor(
    command: Annotated[str, Field(description="Shell command executed with bash -c; stdout lines are streamed to this conversation.")],
    description: Annotated[str | SkipJsonSchema[None], Field(description="Short human-readable label for notices and monitor_list.")] = None,
    workdir: Annotated[str | SkipJsonSchema[None], Field(description="Optional working directory; defaults to the conversation workspace.")] = None,
    persistent: Annotated[bool | SkipJsonSchema[None], Field(description="Keep running after the turn goes idle; set false to stop on idle.", json_schema_extra={"default": True})] = None,
    timeout_ms: Annotated[int | SkipJsonSchema[None], Field(description="Optional maximum total lifetime in milliseconds (0 disables timeout).", json_schema_extra={"default": 0})] = None,
    restart: Annotated[Literal["never", "on-failure", "always"] | SkipJsonSchema[None], Field(description="Automatic restart policy on process exit.", json_schema_extra={"default": "never"})] = None,
    delivery: Annotated[Literal["steer", "inject", "followup"] | SkipJsonSchema[None], Field(description="Delivery mode: steer (wake), inject (non-waking inbox), or followup (wait until idle).", json_schema_extra={"default": "steer"})] = None,
    ignore_stdout_lines: Annotated[list[str] | SkipJsonSchema[None], Field(description="Exact stdout lines excluded from automatic notices (still retained in monitor_output).")] = None,
    ignore_stdout_patterns: Annotated[list[str] | SkipJsonSchema[None], Field(description="Regex patterns for stdout lines excluded from automatic notices.")] = None,
    match_stdout_patterns: Annotated[list[str] | SkipJsonSchema[None], Field(description="If provided, only stdout lines matching at least one regex trigger automatic notices.")] = None,
    coalesce_ms: Annotated[int | SkipJsonSchema[None], Field(description="Batching window in milliseconds before delivering queued lines.", json_schema_extra={"default": 200})] = None,
    notify_on_exit: Annotated[Literal["always", "abnormal", "never"] | SkipJsonSchema[None], Field(description="When to emit an exit notice.", json_schema_extra={"default": "always"})] = None,
    quiet: Annotated[bool | SkipJsonSchema[None], Field(description="Suppress automatic stdout line delivery while still recording history.", json_schema_extra={"default": False})] = None,
    host: Annotated[str | SkipJsonSchema[None], Field(description="Optional SSH host alias to run the command remotely.")] = None,
    allow_duplicate: Annotated[bool | SkipJsonSchema[None], Field(description="Allow starting even if an active monitor already runs the same command.", json_schema_extra={"default": True})] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    raw_args = {
        "command": command,
        "description": description,
        "workdir": workdir,
        "persistent": persistent,
        "timeout_ms": timeout_ms,
        "restart": restart,
        "delivery": delivery,
        "ignore_stdout_lines": ignore_stdout_lines,
        "ignore_stdout_patterns": ignore_stdout_patterns,
        "match_stdout_patterns": match_stdout_patterns,
        "coalesce_ms": coalesce_ms,
        "notify_on_exit": notify_on_exit,
        "quiet": quiet,
        "host": host,
        "allow_duplicate": allow_duplicate,
        "conversation_id": conversation_id,
    }
    conv_id, work_dir = resolve_monitor_context(
        _manager.data_dir,
        "monitor",
        raw_args,
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_start", {
        "conversation_id": conv_id,
        "command": command,
        "description": description,
        "workdir": str(work_dir) if work_dir is not None else None,
        "persistent": True if persistent is None else persistent,
        "timeout_ms": timeout_ms,
        "restart": restart,
        "delivery": delivery,
        "ignore_stdout_lines": ignore_stdout_lines,
        "ignore_stdout_patterns": ignore_stdout_patterns,
        "match_stdout_patterns": match_stdout_patterns,
        "coalesce_ms": coalesce_ms,
        "notify_on_exit": notify_on_exit,
        "quiet": False if quiet is None else quiet,
        "host": host,
        "allow_duplicate": True if allow_duplicate is None else allow_duplicate,
    })
    return _reply(receipt, render_monitor_start(receipt))


@mcp.tool(
    name="monitor_output",
    title="Monitor Output",
    description="Read retained stdout/stderr lines from a monitor without consuming its delivery queue.",
)
async def monitor_output(
    monitor_id: Annotated[str, Field(description="Monitor ID returned by monitor or monitor_list.")],
    tail: Annotated[int | SkipJsonSchema[None], Field(description="Maximum trailing stdout lines to return (0 for all retained lines).", json_schema_extra={"default": 100})] = None,
    since_seq: Annotated[int | SkipJsonSchema[None], Field(description="Only return lines with sequence number greater than since_seq.")] = None,
    include_stderr: Annotated[bool | SkipJsonSchema[None], Field(description="Include trailing lines from the monitor stderr log.", json_schema_extra={"default": False})] = None,
    stderr_tail: Annotated[int | SkipJsonSchema[None], Field(description="Maximum stderr lines to return when include_stderr is true.", json_schema_extra={"default": 20})] = None,
    filter_pattern: Annotated[str | SkipJsonSchema[None], Field(description="Optional regex filter applied to retained stdout lines.")] = None,
    cwd: SkipJsonSchema[str | None] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    conv_id, _ = resolve_monitor_context(
        _manager.data_dir,
        "monitor_output",
        {
            "monitor_id": monitor_id,
            "tail": tail,
            "since_seq": since_seq,
            "include_stderr": include_stderr,
            "stderr_tail": stderr_tail,
            "filter_pattern": filter_pattern,
            "cwd": cwd,
            "conversation_id": conversation_id,
        },
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_output", {
        "monitor_id": monitor_id,
        "conversation_id": conv_id,
        "tail": 100 if tail is None else tail,
        "since_seq": since_seq,
        "include_stderr": False if include_stderr is None else include_stderr,
        "stderr_tail": 20 if stderr_tail is None else stderr_tail,
        "filter_pattern": filter_pattern,
    })
    receipt = cap_monitor_output_receipt(receipt)
    return _reply(receipt, render_monitor_output(receipt))


@mcp.tool(
    name="monitor_kill",
    title="Kill Monitor",
    description="Stop a running monitor and terminate its process group.",
)
async def monitor_kill(
    monitor_id: Annotated[str, Field(description="Monitor ID to stop.")],
    reason: Annotated[str | SkipJsonSchema[None], Field(description="Optional reason recorded in exit diagnostics.")] = None,
    cwd: SkipJsonSchema[str | None] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    conv_id, _ = resolve_monitor_context(
        _manager.data_dir,
        "monitor_kill",
        {
            "monitor_id": monitor_id,
            "reason": reason,
            "cwd": cwd,
            "conversation_id": conversation_id,
        },
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_kill", {
        "monitor_id": monitor_id,
        "conversation_id": conv_id,
        "reason": reason,
    })
    return _reply(receipt, render_monitor_kill(receipt))


@mcp.tool(
    name="monitor_list",
    title="List Monitors",
    description="List monitors belonging to this conversation.",
)
async def monitor_list(
    include_finished: Annotated[bool | SkipJsonSchema[None], Field(description="Include finished monitors as well as active ones.", json_schema_extra={"default": True})] = None,
    cwd: SkipJsonSchema[str | None] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    conv_id, _ = resolve_monitor_context(
        _manager.data_dir,
        "monitor_list",
        {
            "include_finished": include_finished,
            "cwd": cwd,
            "conversation_id": conversation_id,
        },
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_list", {
        "conversation_id": conv_id,
        "include_finished": True if include_finished is None else include_finished,
    })
    return _reply(receipt, render_monitor_list(receipt))


@mcp.tool(
    name="monitor_control",
    title="Control Monitor",
    description="Pause, resume, update filters/delivery settings, or immediately restart a monitor.",
)
async def monitor_control(
    monitor_id: Annotated[str, Field(description="Monitor ID to control.")],
    action: Annotated[Literal["pause", "resume", "update", "restart_now"], Field(description="Control action to perform.")],
    delivery: Annotated[Literal["steer", "inject", "followup"] | SkipJsonSchema[None], Field(description="Updated notice delivery mode.")] = None,
    quiet: Annotated[bool | SkipJsonSchema[None], Field(description="Updated quiet setting.")] = None,
    restart: Annotated[Literal["never", "on-failure", "always"] | SkipJsonSchema[None], Field(description="Updated restart policy.")] = None,
    ignore_stdout_lines: Annotated[list[str] | SkipJsonSchema[None], Field(description="Updated exact stdout lines to ignore.")] = None,
    ignore_stdout_patterns: Annotated[list[str] | SkipJsonSchema[None], Field(description="Updated regex patterns to ignore.")] = None,
    match_stdout_patterns: Annotated[list[str] | SkipJsonSchema[None], Field(description="Updated regex patterns to match.")] = None,
    coalesce_ms: Annotated[int | SkipJsonSchema[None], Field(description="Updated coalesce window in milliseconds.")] = None,
    cwd: SkipJsonSchema[str | None] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    conv_id, _ = resolve_monitor_context(
        _manager.data_dir,
        "monitor_control",
        {
            "monitor_id": monitor_id,
            "action": action,
            "delivery": delivery,
            "quiet": quiet,
            "restart": restart,
            "ignore_stdout_lines": ignore_stdout_lines,
            "ignore_stdout_patterns": ignore_stdout_patterns,
            "match_stdout_patterns": match_stdout_patterns,
            "coalesce_ms": coalesce_ms,
            "cwd": cwd,
            "conversation_id": conversation_id,
        },
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_control", {
        "monitor_id": monitor_id,
        "conversation_id": conv_id,
        "action": action,
        "delivery": delivery,
        "quiet": quiet,
        "restart": restart,
        "ignore_stdout_lines": ignore_stdout_lines,
        "ignore_stdout_patterns": ignore_stdout_patterns,
        "match_stdout_patterns": match_stdout_patterns,
        "coalesce_ms": coalesce_ms,
    })
    return _reply(receipt, render_monitor_control(receipt))


@mcp.tool(
    name="monitor_config",
    title="Monitor Configuration",
    description="Read, update, or reset global monitor runtime defaults.",
)
async def monitor_config(
    action: Annotated[Literal["get", "set", "reset"] | SkipJsonSchema[None], Field(description="Configuration operation to perform.", json_schema_extra={"default": "get"})] = None,
    settings: Annotated[dict[str, Any] | SkipJsonSchema[None], Field(description="Configuration fields to update when action='set'.")] = None,
    cwd: SkipJsonSchema[str | None] = None,
    conversation_id: SkipJsonSchema[str | None] = None,
) -> ToolReply:
    resolve_monitor_context(
        _manager.data_dir,
        "monitor_config",
        {
            "action": action,
            "settings": settings,
            "cwd": cwd,
            "conversation_id": conversation_id,
        },
        managed=_conversation_service,
    )
    receipt = await _call_monitor("monitor_config", {
        "action": "get" if action is None else action,
        "settings": settings,
    })
    return _reply(receipt, render_monitor_config(receipt))


@mcp.tool(
    name="open_kernel_panel",
    title="Python REPL",
    description="Open the Python REPL panel.",
    meta=PANE_META,
)
async def open_kernel_panel() -> ToolReply:
    return _reply(await _overview_with_monitors(), "Python REPL")


@mcp.tool(name="app_kernel_overview", meta=APP_ONLY_META)
async def app_kernel_overview(kernel: str | None = None) -> dict[str, Any]:
    return await _overview_with_monitors(kernel=kernel)


@mcp.tool(name="app_kernel_action", meta=APP_ONLY_META)
async def app_kernel_action(
    action: Literal["vars", "snapshot", "restore", "restart", "reset"],
    kernel: str = "default",
) -> dict[str, Any]:
    return await _panel_manager().kernel_state(action, kernel=kernel)


@mcp.tool(name="app_monitor_action", meta=APP_ONLY_META)
async def app_monitor_action(
    action: Literal["output", "pause", "resume", "kill"],
    monitor_id: str,
    tail: int = 50,
) -> dict[str, Any]:
    _panel_manager()
    if action == "output":
        return await _call_monitor("monitor_output", {"monitor_id": monitor_id, "tail": tail})
    if action in ("pause", "resume"):
        return await _call_monitor("monitor_control", {"monitor_id": monitor_id, "action": action})
    if action == "kill":
        return await _call_monitor("monitor_kill", {"monitor_id": monitor_id})
    return {"ok": False, "error_code": "invalid-argument", "error": f"Unsupported action: {action!r}"}


@mcp.resource(
    APP_URI,
    name="Python REPL Panel",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def panel_html() -> str:
    html_path = Path(__file__).resolve().parents[2] / "ui" / "panel.html"
    return html_path.read_text(encoding="utf-8")


def main() -> None:
    global _conversation_service
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conversation", action="store_true", help="Receive calls from the desktop conversation hook.")
    _conversation_service = parser.parse_args().conversation
    _SERVER_STARTED_AT = time.time()
    write_server_health(_manager.data_dir, status="ready", started_at=_SERVER_STARTED_AT, source_mtime=_STARTUP_SOURCE_MTIME)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
