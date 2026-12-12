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
from agy_python_repl.session_routing import (
    mark_conversation_service,
    require_standalone_directory,
    resolve_execution_context,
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

_MAX_CELL_TIMEOUT_SECONDS = 150.0
_manager = KernelManager()
_conversation_service = False


@asynccontextmanager
async def _lifespan(_app: FastMCP):
    if _conversation_service:
        mark_conversation_service(_manager.data_dir)
    _manager.start_maintenance()
    try:
        yield
    finally:
        await _manager.shutdown_all()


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
    clamped_from = timeout_seconds if timeout_seconds is not None and timeout_seconds > _MAX_CELL_TIMEOUT_SECONDS else None
    effective_timeout = _MAX_CELL_TIMEOUT_SECONDS if clamped_from is not None else timeout_seconds
    receipt = await _manager.run_code(
        code,
        kernel=effective_kernel,
        timeout_seconds=effective_timeout,
        cwd=work_dir,
    )
    if clamped_from is not None:
        receipt["timeout_clamped_from"] = clamped_from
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


@mcp.tool(
    name="open_kernel_panel",
    title="Python REPL",
    description="Open the Python REPL panel.",
    meta=PANE_META,
)
async def open_kernel_panel() -> ToolReply:
    return _reply(_panel_manager().get_overview(), "Python REPL")


@mcp.tool(name="app_kernel_overview", meta=APP_ONLY_META)
async def app_kernel_overview(kernel: str | None = None) -> dict[str, Any]:
    return _panel_manager().get_overview(kernel=kernel)


@mcp.tool(name="app_kernel_action", meta=APP_ONLY_META)
async def app_kernel_action(
    action: Literal["vars", "snapshot", "restore", "restart", "reset"],
    kernel: str = "default",
) -> dict[str, Any]:
    return await _panel_manager().kernel_state(action, kernel=kernel)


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
