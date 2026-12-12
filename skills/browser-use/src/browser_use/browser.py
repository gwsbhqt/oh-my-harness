"""One browser session, with native Cra MCP control and Chrome DevTools support."""
from __future__ import annotations

import asyncio
import difflib
import os
from contextlib import AsyncExitStack
from copy import deepcopy
from functools import partial

from ._chrome import CHROME_DEBUG_SCHEMAS, CHROME_TOOLS, ChromeControl
from .mcp_client import StdioMcp, cra_command as make_cra_command, google_command as make_google_command
from .protocol import BrowserError, CONTROL_SCHEMAS, TOOL_DESCRIPTIONS, checked_reply, mcp_result, native_value, validate


# Cra's native MCP already implements the control API directly.
_BROWSER_ADAPTERS = {"cra": None, "chrome": ChromeControl}


FILE_TOOLS = {
    "compare_screenshots": {
        "type": "object", "additionalProperties": False, "required": ["baseline", "current"],
        "properties": {name: {"type": "string", "minLength": 1, "description": description}
                       for name, description in {
                           "baseline": "本机基准 PNG 路径。", "current": "本机待比较 PNG 路径。",
                           "output": "可选的新 PNG 路径，仅在同尺寸画面有差异时写入。",
                       }.items()},
    },
}
SCHEMAS = {**CONTROL_SCHEMAS, **FILE_TOOLS}
CHROME_SCHEMAS = {**CONTROL_SCHEMAS, **CHROME_DEBUG_SCHEMAS, **FILE_TOOLS}


class _ToolsAccessor:
    """Return static baseline schemas on Browser.tools() and live schemas on connected Cra sessions."""

    def __get__(self, instance, owner=None):
        if instance is None:
            return owner._static_tools
        return instance._instance_tools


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
    """Return up to 4 valid browser tool suggestions for an unknown tool name."""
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


class Browser:
    """Bind a task to one browser. Hold the object while using its tab IDs and refs."""

    def __init__(self, browser="cra", *, endpoint=None, local_files=False,
                 cra_executable=None, cra_socket=None, google_executable=None,
                 cra_command=None, google_command=None):
        if not isinstance(browser, str) or browser not in _BROWSER_ADAPTERS:
            raise BrowserError("invalid_arguments", f"browser must be {' or '.join(_BROWSER_ADAPTERS)}")
        if type(local_files) is not bool:
            raise BrowserError("invalid_arguments", "local_files must be a boolean")
        self.browser = browser
        self.endpoint = (endpoint or os.environ.get("BROWSER_USE_CHROME_ENDPOINT")) if browser == "chrome" else endpoint
        self._cra_argv = cra_command
        self._google_argv = google_command
        self._google_executable = google_executable
        self._cra_executable = cra_executable
        self._cra_socket = cra_socket
        self._cra_client = None
        self._cra_tools = None
        self._cra_tools_epoch = None
        self._cra_tools_lock = asyncio.Lock()
        self._google_client = None
        self._closed = False
        self._locks = {}
        adapter = _BROWSER_ADAPTERS[browser]
        self._chrome = adapter(self._google, local_files=local_files) if adapter is not None else None

    def _known_tool_names(self):
        if self._chrome is not None:
            return set(CHROME_SCHEMAS)
        if self._cra_tools is not None:
            return set(self._cra_tools) | set(FILE_TOOLS)
        return set(SCHEMAS)

    def __getattr__(self, name):
        known = self._known_tool_names()
        if name in known:
            return partial(self.call, name)
        suggestions = _suggest_tools(name, known)
        hint = f". Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise AttributeError(f"Browser has no tool {name!r}{hint}")

    def __dir__(self):
        return sorted(set(super().__dir__()) | self._known_tool_names())

    @staticmethod
    def _static_tools(schemas=SCHEMAS):
        """Return the static baseline input schemas without connecting."""
        return [{"name": name, "description": TOOL_DESCRIPTIONS.get(name, ""), "inputSchema": deepcopy(schema)}
                for name, schema in schemas.items()]

    @staticmethod
    def _merged_tools(control_tools):
        items = [
            {"name": name, "description": entry["description"], "inputSchema": deepcopy(entry["inputSchema"])}
            for name, entry in control_tools.items()
            if name not in FILE_TOOLS
        ]
        for name, schema in FILE_TOOLS.items():
            items.append({"name": name, "description": TOOL_DESCRIPTIONS[name], "inputSchema": deepcopy(schema)})
        return items

    def _instance_tools(self):
        """Return discovered live Cra tools once connected, or the static baseline offline."""
        if self._chrome is not None:
            return self._static_tools(CHROME_SCHEMAS)
        if self._cra_tools is not None:
            return self._merged_tools(self._cra_tools)
        return self._static_tools()

    tools = _ToolsAccessor()

    def capabilities(self):
        """Report implemented tools. The selected browser and its permissions are checked on use."""
        if self._chrome is not None:
            supported = set(CHROME_TOOLS) | {"page_batch"}
            debug = sorted(CHROME_DEBUG_SCHEMAS)
            debug_configured = bool(self.endpoint or self._google_argv)
        elif self._cra_tools is not None:
            supported = set(self._cra_tools) - set(FILE_TOOLS)
            debug = []
            debug_configured = False
        else:
            supported = set(CONTROL_SCHEMAS)
            debug = []
            debug_configured = False
        return {"browser": self.browser, "control": sorted(supported),
                "unsupported": sorted(set(CONTROL_SCHEMAS) - supported),
                "debug": debug, "files": sorted(FILE_TOOLS),
                "debugConfigured": debug_configured}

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
                if not isinstance(description, str):
                    description = TOOL_DESCRIPTIONS.get(name, "")
                discovered[name] = {"description": description, "inputSchema": deepcopy(schema)}
            self._cra_tools = discovered
            self._cra_tools_epoch = epoch
            return self._cra_tools

    async def _prepare_cra(self, name, arguments):
        cra_tools = await self._ensure_cra_tools()
        if name not in cra_tools:
            suggestions = _suggest_tools(name, set(cra_tools) | set(FILE_TOOLS))
            hint = f". Did you mean: {', '.join(suggestions)}?" if suggestions else ""
            raise BrowserError("unknown_tool", f"Unknown browser tool {name}{hint}")
        validate(arguments, cra_tools[name]["inputSchema"], name)

    async def _cra(self, name, arguments):
        if self._cra_client is None or self._cra_tools is None:
            await self._ensure_cra_tools()
        reply = await self._cra_client.call(name, arguments)
        return native_value(name, reply)

    def _google_command(self):
        if not self.endpoint and not self._google_argv:
            raise BrowserError("connection_failed", f"Set an explicit debugging endpoint for {self.browser}")
        return self._google_argv or make_google_command(self.endpoint, executable=self._google_executable)

    async def _google(self, name, arguments):
        if self._google_client is None:
            self._google_client = StdioMcp(self._google_command())
        return checked_reply(name, await self._google_client.call(name, arguments))

    async def call(self, name, /, **arguments):
        """Run one tool against this browser. Submitted operations are never replayed."""
        if self._closed:
            raise BrowserError("session_closed", "This browser session is closed")
        arguments = _normalize_ref_args(arguments)
        if self._chrome is not None:
            if name not in CHROME_SCHEMAS:
                suggestions = _suggest_tools(name, set(CHROME_SCHEMAS))
                hint = f". Did you mean: {', '.join(suggestions)}?" if suggestions else ""
                raise BrowserError("unknown_tool", f"Unknown browser tool {name}{hint}")
            validate(arguments, CHROME_SCHEMAS[name], name)
        elif name in FILE_TOOLS:
            validate(arguments, FILE_TOOLS[name], name)
        tab = arguments.get("tabId")
        if not isinstance(tab, str):
            return await self._dispatch(name, arguments)
        lock = self._locks.setdefault(tab, asyncio.Lock())
        async with lock:
            if self._closed:
                raise BrowserError("session_closed", "This browser session is closed")
            return await self._dispatch(name, arguments)

    async def _dispatch(self, name, arguments):
        if name == "compare_screenshots":
            from .visual import compare_screenshots
            return await asyncio.to_thread(compare_screenshots, **arguments)
        if self._chrome is None:
            await self._prepare_cra(name, arguments)
            return await self._cra(name, arguments)
        if name == "page_batch":
            return await self._chrome_batch(arguments["tabId"], arguments["steps"])
        return await self._chrome.call(name, arguments)

    async def _chrome_batch(self, tab, steps):
        output = []
        failed = False
        for index, step in enumerate(steps, 1):
            name = step["tool"]
            label = f"{index}. {name}"
            if failed:
                output.append({"type": "text", "text": f"{label}: not run"})
                continue
            try:
                if name not in CONTROL_SCHEMAS or not name.startswith("page_") or name == "page_batch":
                    raise BrowserError("invalid_arguments", f"Cannot run {name} in a page batch")
                args = _normalize_ref_args({**step.get("arguments", {}), "tabId": tab})
                validate(args, CONTROL_SCHEMAS[name], name)
                result = mcp_result(await self._chrome.call(name, args))
                for block in result["content"]:
                    if block.get("type") == "text":
                        block = {**block, "text": f"{label}: {block['text']}"}
                    output.append(block)
            except BrowserError as error:
                failed = True
                output.append({"type": "text", "text": f"{label} failed: {error}"})
        return checked_reply("page_batch", {"content": output, "isError": failed})

    async def aclose(self):
        """Disconnect active MCP clients. Close task tabs explicitly with tab_close."""
        if not self._closed:
            self._closed = True
            async with AsyncExitStack() as pending:
                for lock in tuple(self._locks.values()):
                    await pending.enter_async_context(lock)
                clients = (self._google_client, self._cra_client)
                await asyncio.gather(*(c.aclose() for c in clients if c is not None))

    async def __aenter__(self):
        if self._closed:
            raise BrowserError("session_closed", "This browser session is closed")
        return self

    async def __aexit__(self, *_):
        await self.aclose()
