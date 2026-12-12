"""One Cra browser session via its official stdio MCP bridge."""
from __future__ import annotations

import asyncio
import difflib
from contextlib import AsyncExitStack
from copy import deepcopy
from functools import partial

from .mcp_client import StdioMcp, cra_command as make_cra_command
from .protocol import BrowserError, native_value, validate


FILE_TOOLS = {
    "compare_screenshots": {
        "description": "在本机比较两张 PNG 的像素，可将变化区域标红并保存。",
        "inputSchema": {
            "type": "object", "additionalProperties": False, "required": ["baseline", "current"],
            "properties": {name: {"type": "string", "minLength": 1, "description": description}
                           for name, description in {
                               "baseline": "本机基准 PNG 路径。", "current": "本机待比较 PNG 路径。",
                               "output": "可选的新 PNG 路径，仅在同尺寸画面有差异时写入。",
                           }.items()},
        },
    },
}

_REF_KEYS = ("ref", "sourceRef", "targetRef")

_TOOL_ALIASES = {
    "page_text": ("page_snapshot", "page_read"),
    "get_text": ("page_snapshot", "page_read"),
    "text": ("page_snapshot", "page_read"),
    "page_eval": ("page_evaluate",),
    "eval": ("page_evaluate",),
    "evaluate": ("page_evaluate",),
    "click": ("page_click",),
    "fill": ("page_fill",),
    "type": ("page_fill",),
    "screenshot": ("page_screenshot",),
    "open": ("tab_open", "page_navigate"),
    "goto": ("tab_open", "page_navigate"),
    "navigate": ("tab_open", "page_navigate"),
    "tabs": ("tabs_list",),
}


def _suggest_tools(name: str, known: set[str]) -> list[str]:
    """Return up to 4 valid tool suggestions for an unknown tool name."""
    candidates: list[str] = []
    for alias in _TOOL_ALIASES.get(name, ()):
        if alias in known and alias not in candidates:
            candidates.append(alias)
    for match in difflib.get_close_matches(name, sorted(known), n=4, cutoff=0.5):
        if match not in candidates:
            candidates.append(match)
    return candidates[:4]


def _normalize_ref_args(arguments: dict) -> dict:
    changed = False
    for key in _REF_KEYS:
        val = arguments.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            if not changed:
                arguments = dict(arguments)
                changed = True
            arguments[key] = str(val)
    return arguments


def _file_tool_entries():
    return [
        {"name": name, "description": entry["description"], "inputSchema": deepcopy(entry["inputSchema"])}
        for name, entry in FILE_TOOLS.items()
    ]


class Browser:
    """Bind a task to one Cra session. Hold the object while using its tab IDs and refs."""

    def __init__(self, *, cra_executable=None, cra_socket=None, cra_command=None):
        self._cra_argv = cra_command
        self._cra_executable = cra_executable
        self._cra_socket = cra_socket
        self._cra_client = None
        self._cra_tools = None
        self._cra_tools_epoch = None
        self._cra_tools_lock = asyncio.Lock()
        self._closed = False
        self._locks = {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(f"{type(self).__name__} has no attribute {name!r}")
        if self._cra_tools is not None:
            known = set(self._cra_tools) | set(FILE_TOOLS)
            if name not in known:
                suggestions = _suggest_tools(name, known)
                hint = f". Did you mean: {', '.join(suggestions)}?" if suggestions else ""
                raise AttributeError(f"Browser has no tool {name!r}{hint}")
        return partial(self.call, name)

    def __dir__(self):
        known = set(FILE_TOOLS) | (set(self._cra_tools) if self._cra_tools is not None else set())
        return sorted(set(super().__dir__()) | known)

    def tools(self):
        """Return discovered live Cra tools once connected, or file tools offline."""
        if self._cra_tools is None:
            return _file_tool_entries()
        items = [
            {"name": name, "description": entry["description"], "inputSchema": deepcopy(entry["inputSchema"])}
            for name, entry in self._cra_tools.items()
            if name not in FILE_TOOLS
        ]
        return items + _file_tool_entries()

    async def list_tools(self):
        """Connect to Cra if needed and return all live tools plus local file tools."""
        await self._ensure_cra_tools()
        return self.tools()

    def capabilities(self):
        """Report connected Cra tools and local file tools."""
        return {"browser": "cra", "tools": sorted(self._cra_tools or ()), "files": sorted(FILE_TOOLS)}

    async def _ensure_cra_tools(self):
        async with self._cra_tools_lock:
            if self._closed:
                raise BrowserError("session_closed", "This browser session is closed")
            if self._cra_client is None:
                argv = self._cra_argv or make_cra_command(socket=self._cra_socket, executable=self._cra_executable)
                self._cra_client = StdioMcp(argv)
            epoch = getattr(self._cra_client, "tools_epoch", 0)
            if self._cra_tools is not None and self._cra_tools_epoch == epoch:
                return self._cra_tools
            raw_tools = await self._cra_client.list_tools()
            discovered = {}
            for item in raw_tools:
                name = item["name"]
                schema = item.get("inputSchema")
                if schema is None:
                    schema = {"type": "object"}
                elif not isinstance(schema, dict):
                    raise BrowserError("protocol_error", f"Cra tool {name} has an invalid inputSchema")
                description = item.get("description")
                discovered[name] = {"description": description if isinstance(description, str) else "",
                                    "inputSchema": deepcopy(schema)}
            self._cra_tools = discovered
            self._cra_tools_epoch = epoch
            return self._cra_tools

    async def call(self, name, /, **arguments):
        """Run one tool against Cra or local PNG utilities. Submitted operations are never replayed."""
        if self._closed:
            raise BrowserError("session_closed", "This browser session is closed")
        arguments = _normalize_ref_args(arguments)
        if name in FILE_TOOLS:
            validate(arguments, FILE_TOOLS[name]["inputSchema"], name)
            from .visual import compare_screenshots
            return await asyncio.to_thread(compare_screenshots, **arguments)
        cra_tools = await self._ensure_cra_tools()
        if name not in cra_tools:
            suggestions = _suggest_tools(name, set(cra_tools) | set(FILE_TOOLS))
            hint = f". Did you mean: {', '.join(suggestions)}?" if suggestions else ""
            raise BrowserError("unknown_tool", f"Unknown browser tool {name}{hint}")
        validate(arguments, cra_tools[name]["inputSchema"], name)
        tab = arguments.get("tabId")
        if not isinstance(tab, str):
            return await self._cra(name, arguments)
        lock = self._locks.setdefault(tab, asyncio.Lock())
        async with lock:
            if self._closed:
                raise BrowserError("session_closed", "This browser session is closed")
            return await self._cra(name, arguments)

    async def _cra(self, name, arguments):
        reply = await self._cra_client.call(name, arguments)
        return native_value(name, reply)

    async def aclose(self):
        """Disconnect the active Cra MCP client. Close task tabs explicitly with tab_close."""
        if not self._closed:
            self._closed = True
            async with AsyncExitStack() as pending:
                for lock in tuple(self._locks.values()):
                    await pending.enter_async_context(lock)
                if self._cra_client is not None:
                    await self._cra_client.aclose()

    async def __aenter__(self):
        if self._closed:
            raise BrowserError("session_closed", "This browser session is closed")
        return self

    async def __aexit__(self, *_):
        await self.aclose()
