"""Cra-shaped page controls backed by Chrome DevTools MCP v1.13.0."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
from dataclasses import dataclass, field
from functools import partial
from urllib.parse import urlsplit
from uuid import uuid4

from .input_actions import INPUT_TOOLS, _match_uid, _selector_uid, perform, redacted_url
from .protocol import BrowserError


CHROME_TOOLS = (frozenset(INPUT_TOOLS) - {"page_scroll"}) | {
    "tabs_list", "tab_open", "tab_close", "tab_show", "page_read", "page_snapshot",
    "page_wait", "page_navigate", "page_history", "page_dialog", "page_screenshot",
    "page_network", "page_console", "page_styles", "page_evaluate",
}
_PAGE = {"type": "string", "minLength": 1, "description": "The tabId returned by the control backend."}
_PATH = {"type": "string", "minLength": 1}


def _debug_schema(description, properties, *required):
    return {
        "type": "object", "description": description,
        "properties": {"tabId": _PAGE, **properties},
        "required": ["tabId", *required], "additionalProperties": False,
    }


CHROME_DEBUG_SCHEMAS = {
    "debug_trace_start": _debug_schema("Start the browser-wide performance recorder from this tab. Only one recording can run.", {
        "reload": {"type": "boolean", "default": False},
        "autoStop": {"type": "boolean", "default": False, "description": "Stop after about five seconds and return the trace summary."},
        "ignoreCache": {"type": "boolean", "description": "Requires reload=true."},
        "filePath": {**_PATH, "description": "Save the recording on the Google MCP host. Requires autoStop=true here."},
    }),
    "debug_trace_stop": _debug_schema("Stop the active recording started on this tab and return its summary.", {"filePath": _PATH}),
    "debug_heap_snapshot": _debug_schema("Save a heap snapshot for this tab on the Google MCP host.", {"filePath": _PATH}, "filePath"),
}
_CHROME_DEBUG_GOOGLE = {
    "debug_trace_start": "performance_start_trace",
    "debug_trace_stop": "performance_stop_trace",
    "debug_heap_snapshot": "take_heapsnapshot",
}
_INTERACTIVE = {
    "button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch",
    "slider", "spinbutton", "menuitem", "menuitemcheckbox", "menuitemradio", "tab",
    "option", "listbox", "treeitem", "heading", "Iframe",
}
_STATES = ("checked", "selected", "expanded", "disabled", "focused", "required", "level")
_EDITABLE = {"textbox", "searchbox", "combobox", "spinbutton"}
_TRANSIENT_FRAME_ERRORS = (
    "Execution context was destroyed", "Cannot find context", "Cannot find frame",
    "Cannot find default execution context", "Main document unavailable",
)
_HISTORY_ENTRY = "() => [location.href, performance.timeOrigin, window.navigation?.currentEntry?.key ?? null]"
_VIEWPORT = """() => ({width: innerWidth, height: innerHeight, dpr: devicePixelRatio,
    url: location.href, document: performance.timeOrigin, scrollX, scrollY,
    scale: visualViewport?.scale ?? 1, left: visualViewport?.offsetLeft ?? 0,
    top: visualViewport?.offsetTop ?? 0})"""

# Each read slices in the browser's UTF-16 coordinate system.
_READ = r"""(offset) => {
    const text = document.body?.innerText ?? '';
    function boundary(s, i) {
        return i > 0 && i < s.length && s.charCodeAt(i - 1) >= 0xd800 &&
            s.charCodeAt(i - 1) <= 0xdbff && s.charCodeAt(i) >= 0xdc00 && s.charCodeAt(i) <= 0xdfff;
    }
    function cut(s, length) { return s.slice(0, boundary(s, length) ? length - 1 : length); }
    let start = Math.min(offset, text.length);
    if (boundary(text, start)) start++;
    let end = Math.min(start + 20000, text.length);
    if (boundary(text, end)) end--;
    const links = [];
    for (const a of document.querySelectorAll('a[href]')) {
        if (a instanceof HTMLAnchorElement) links.push({text: cut(a.innerText, 150), url: cut(a.href, 1000)});
        if (links.length === 50) break;
    }
    return {title: cut(document.title, 500), url: location.href, text: text.slice(start, end),
        nextOffset: end < text.length ? end : null, links, contentTrust: 'untrusted'};
}"""
_WAIT = """(a) => {
    let target;
    if (a.selector) {
        try { target = document.querySelector(a.selector); }
        catch { return {invalidSelector: true}; }
    }
    if (document.readyState !== 'complete' || ('url' in a && location.href !== a.url) ||
        (a.text && !document.body?.innerText.includes(a.text))) return false;
    if (!a.selector) return true;
    if (a.state === 'attached') return !!target;
    if (a.state === 'detached') return !target;
    let visible = !!target?.getClientRects().length;
    for (let parent = target; parent && visible; parent = parent.parentElement) {
        const style = getComputedStyle(parent);
        visible = style.visibility === 'visible' && Number(style.opacity) !== 0;
    }
    return a.state === 'hidden' ? !visible : visible;
}"""


def _js_call(function, arg):
    return f"() => ({function})({json.dumps(arg, ensure_ascii=True, allow_nan=False)})"


def _unsupported(message):
    return BrowserError("unsupported", message)


def _bad_reply(tool, message):
    return BrowserError("protocol_error", f"{tool}: {message}", outcome="unknown")


def _structured(tool, reply):
    data = reply.get("structuredContent")
    if not isinstance(data, dict):
        if tool in {"new_page", "select_page", "close_page"}:
            raise _bad_reply(tool, "The action was sent but its structured page list is unavailable.")
        raise _unsupported(f"{tool} requires Chrome DevTools MCP --experimental-structured-content.")
    return data


def _text(reply):
    message = (reply.get("structuredContent") or {}).get("message")
    if isinstance(message, str):
        return message
    return "\n".join(block["text"] for block in reply["content"] if block.get("type") == "text")


def _evaluation_value(reply):
    # evaluate_script puts JSON.stringify's output inside a fenced block in message/text.
    marker = "Script ran on page and returned:\n```json\n"
    _, found, rest = _text(reply).partition(marker)
    payload, fence, _ = rest.partition("\n```")
    if not found or not fence:
        raise _bad_reply("evaluate_script", "Missing fenced JavaScript result.")
    if payload == "undefined":
        raise BrowserError("unsupported_result", "The JavaScript result has no JSON representation.", outcome="unknown")
    try:
        return json.loads(payload)
    except ValueError as exc:
        raise _bad_reply("evaluate_script", "Invalid JSON in the JavaScript result.") from exc


async def _evaluate(google, page_id, function, uid=None):
    # An empty dialogAction interrupts evaluation and leaves a newly opened dialog pending.
    params = {"pageId": page_id, "function": function, "waitForStableDom": False, "dialogAction": ""}
    if uid is not None:
        params["args"] = [uid] if isinstance(uid, str) else list(uid)
    return _evaluation_value(await google("evaluate_script", params))


async def _snapshot_root(google, page_id):
    reply = await google("take_snapshot", {"pageId": page_id})
    root = _structured("take_snapshot", reply).get("snapshot")
    if not isinstance(root, dict) or not root.get("role"):
        raise _bad_reply("take_snapshot", "Missing accessibility tree.")
    return root


def _snapshot_children(node):
    children = node.get("children", [])
    if not isinstance(children, list) or any(not isinstance(child, dict) for child in children):
        raise _bad_reply("take_snapshot", "Invalid accessibility children.")
    return children


_SCOPED_ELEMENT = """(steps) => {
    const frames = [];
    const failure = (code, message) => ({error: {code, message}});
    let root;
    try { root = window.top.document; }
    catch { return failure('unsupported_target', 'Cannot access the main document from this frame.'); }
    for (const [index, step] of steps.entries()) {
        const final = index === steps.length - 1;
        const label = final ? 'Target selector' : `Scope step ${index + 1}`;
        let matches;
        try { matches = root.querySelectorAll(step.selector); }
        catch { return failure('invalid_target', `${label} requires a valid CSS selector.`); }
        if (matches.length !== 1) {
            return failure('invalid_target', `${label} matched ${matches.length} elements. Expected exactly one.`);
        }
        const element = matches[0];
        if (final) return {element, frames};
        if (step.kind === 'frame') {
            const owner = element.ownerDocument.defaultView;
            if (!(element instanceof owner.HTMLIFrameElement)) {
                return failure('unsupported_target', `${label} must select an iframe.`);
            }
            root = element.contentDocument;
            if (!root || root.defaultView?.origin !== owner.origin) {
                return failure('unsupported_target', `${label} requires an accessible same-origin iframe.`);
            }
            frames.push(element);
        } else if (step.kind === 'shadow') {
            root = element.shadowRoot;
            if (root?.mode !== 'open') return failure('unsupported_target', `${label} requires an open shadow root.`);
        } else {
            return failure('invalid_target', `${label} must have kind frame or shadow.`);
        }
    }
}"""


def _document_nodes(roots):
    pending = list(reversed(roots))
    nodes = {}
    while pending:
        node = pending.pop()
        uid = node.get("id")
        if isinstance(uid, str) and uid and node.get("role") != "RootWebArea":
            nodes[uid] = node
        if node.get("role") != "Iframe":
            pending.extend(reversed(_snapshot_children(node)))
    return nodes


async def snapshot_selector_uid(google, page_id, selector, scope=None):
    """Resolve the selector from Google's snapshot without changing the task's page refs."""
    nodes = _document_nodes([await _snapshot_root(google, page_id)])
    evaluate = partial(_evaluate, google)
    if not scope:
        return await _selector_uid(evaluate, page_id, list(nodes), selector)

    steps = [*scope, {"selector": selector}]
    lookup = f"({_SCOPED_ELEMENT})({json.dumps(steps)})"
    error = await evaluate(page_id, f"() => {lookup}.error ?? null")
    if error is not None:
        if (not isinstance(error, dict) or error.get("code") not in ("invalid_target", "unsupported_target")
                or not isinstance(error.get("message"), str)):
            raise _bad_reply("evaluate_script", "Invalid scoped selector result.")
        raise BrowserError(error["code"], error["message"])

    # A snapshot embeds each child document below its iframe. Enter only the proven iframe's subtree.
    for index in range(sum(step["kind"] == "frame" for step in scope)):
        frames = {uid: node for uid, node in nodes.items() if node.get("role") == "Iframe"}
        uid = await _match_uid(evaluate, page_id, list(frames), f"{lookup}.frames?.[{index}]")
        nodes = _document_nodes(_snapshot_children(frames[uid]))
    return await _match_uid(evaluate, page_id, list(nodes), f"{lookup}.element")


def _http_url(value):
    try:
        url = urlsplit(value)
        return url.scheme in {"http", "https"} and bool(url.hostname)
    except ValueError:
        return False


def _png_size(encoded):
    try:
        data = base64.b64decode(encoded, validate=True)
    except (TypeError, ValueError, binascii.Error) as exc:
        raise _bad_reply("take_screenshot", "Invalid image encoding.") from exc
    if len(data) >= 24 and data[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        if width and height:
            return width, height
    raise _bad_reply("take_screenshot", "PNG dimensions unavailable.")


def _jpeg_size(encoded):
    try:
        data = base64.b64decode(encoded, validate=True)
    except (TypeError, ValueError, binascii.Error) as exc:
        raise _bad_reply("take_screenshot", "Invalid image encoding.") from exc
    if data[:2] == b"\xff\xd8":
        offset = 2
        while offset + 4 <= len(data) and data[offset] == 255:
            offset += 1
            while offset < len(data) and data[offset] == 255:
                offset += 1
            if offset + 3 > len(data):
                break
            marker = data[offset]
            length = int.from_bytes(data[offset + 1:offset + 3], "big")
            if length < 2 or offset + 1 + length > len(data):
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF} and length >= 8:
                height = int.from_bytes(data[offset + 4:offset + 6], "big")
                width = int.from_bytes(data[offset + 6:offset + 8], "big")
                if width and height:
                    return width, height
            if marker in {0xDA, 0xD9}:
                break
            offset += length + 1
    raise _bad_reply("take_screenshot", "JPEG dimensions unavailable.")


@dataclass
class _Tab:
    id: str = field(default_factory=lambda: str(uuid4()))
    owned: bool = False
    url: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    refs: dict[str, str] = field(default_factory=dict)
    screenshot: tuple | None = None
    network_cursor: int | None = None
    console_cursor: dict[int, int] = field(default_factory=dict)


class ChromeControl:
    def __init__(self, google, *, local_files=False):
        self.google = google
        self.local_files = local_files
        self._pages: dict[int, _Tab] = {}
        self._handles: dict[str, int] = {}
        self._catalog_lock = asyncio.Lock()

    def _tab(self, page_id, *, web=False):
        if type(page_id) is not int or page_id not in self._pages:
            raise BrowserError("stale_tab", "The page is not bound to this session. List tabs again.")
        tab = self._pages[page_id]
        if web and not _http_url(tab.url):
            raise _unsupported("Page operations require an HTTP(S) tab.")
        return tab

    def _bound_id(self, tab_id):
        if not isinstance(tab_id, str) or tab_id not in self._handles:
            raise BrowserError("stale_tab", "Unknown or closed tabId in this session. List tabs again.")
        return self._handles[tab_id]

    def _sync_pages(self, tool, reply):
        data = _structured(tool, reply)
        rows = data.get("pages", [])
        if not isinstance(rows, list):
            raise _bad_reply(tool, "Invalid pages list.")
        ids = set()
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0
                    or row["id"] in ids or not isinstance(row.get("url"), str)
                    or type(row.get("selected")) is not bool):
                raise _bad_reply(tool, "Invalid page identity in the pages list.")
            ids.add(row["id"])
        if data.get("reconnected"):
            self._pages.clear()
            self._handles.clear()
        for old in self._pages.keys() - ids:
            del self._handles[self._pages.pop(old).id]
        for row in rows:
            page_id = row["id"]
            if page_id not in self._pages:
                tab = self._pages[page_id] = _Tab()
                self._handles[tab.id] = page_id
            self._pages[page_id].url = row["url"]
        return rows

    async def _refresh(self):
        return self._sync_pages("list_pages", await self.google("list_pages", {}))

    async def _resolve(self, tab_id, *, web):
        async with self._catalog_lock:
            self._bound_id(tab_id)
            await self._refresh()
            page_id = self._bound_id(tab_id)
            self._tab(page_id, web=web)
            return page_id

    async def page_id(self, tab_id: str) -> int:
        return await self._resolve(tab_id, web=True)

    async def _tabs_list(self):
        async with self._catalog_lock:
            rows = await self._refresh()
            result = []
            for row in rows:
                tab = self._tab(row["id"])
                item = {"id": tab.id, "url": row["url"], "title": row.get("title", ""), "owned": tab.owned}
                if not _http_url(row["url"]):
                    item["webPage"] = False
                # Google's 'selected' denotes its input context, not Chrome's visible tab.
                result.append(item)
            return result

    async def _open(self, args):
        url = args["url"]
        if not _http_url(url):
            raise BrowserError("invalid_arguments", "Only HTTP(S) URLs can be opened.")
        if "space" in args or "splitWith" in args or args.get("windowless"):
            raise _unsupported("Chrome DevTools MCP cannot open Cra spaces, split views, or windowless tabs.")
        selected = args.get("select", False)
        if selected != args.get("activate", False):
            raise _unsupported("Chrome can open a background or foreground tab. It cannot separate select and activate.")
        async with self._catalog_lock:
            before = {row["id"] for row in await self._refresh()}
            reply = await self.google("new_page", {"url": url, "background": not selected})
            rows = self._sync_pages("new_page", reply)
            new = [row["id"] for row in rows if row["selected"] and row["id"] not in before]
            # A self-closing page may cause Google to report a different selected page.
            # v1.13 emits its selection-fallback notice only in text, before the page list.
            preamble = "\n".join(b["text"] for b in reply["content"] if b.get("type") == "text").split("## Pages", 1)[0]
            fallback = any(line.startswith("Note: the previously selected page ") for line in preamble.splitlines())
            if len(new) != 1 or fallback or reply["structuredContent"].get("reconnected"):
                raise _bad_reply("new_page", "The created page could not be identified. Inspect tabs before opening another.")
            tab = self._tab(new[0])
            tab.owned = True
            return {"tabId": tab.id, "status": "opened", "selected": selected}

    async def _close(self, page_id):
        if not self._tab(page_id).owned:
            raise _unsupported("Only a tab opened by this Chrome session can be closed.")
        async with self._catalog_lock:
            reply = await self.google("close_page", {"pageId": page_id})
            data = _structured("close_page", reply)
            if str(data.get("message", "")).startswith("The last open page cannot be closed."):
                raise BrowserError("close_refused", data["message"], outcome="unknown")
            rows = self._sync_pages("close_page", reply) if "pages" in data else await self._refresh()
            if any(row["id"] == page_id for row in rows):
                raise BrowserError("close_refused", _text(reply) or "Chrome kept the tab open.", outcome="unknown")
            return {"status": "closed"}

    async def _show(self, page_id, activate):
        if not activate:
            raise _unsupported("Chrome cannot show a tab in its window without bringing it forward. Set activate=true.")
        async with self._catalog_lock:
            reply = await self.google("select_page", {"pageId": page_id, "bringToFront": True})
            rows = self._sync_pages("select_page", reply)
            if not any(row["id"] == page_id and row["selected"] for row in rows):
                raise _bad_reply("select_page", "The selected page was not confirmed.")
            return {"status": "shown"}

    async def evaluate(self, page_id: int, function: str, uid: str | list[str] | None = None):
        self._tab(page_id, web=True)
        return await _evaluate(self.google, page_id, function, uid)

    async def uid_for(self, page_id: int, ref: str) -> str:
        uid = self._tab(page_id, web=True).refs.get(ref)
        if uid is None:
            raise BrowserError("stale_ref", "This ref is not current on this page. Take a fresh snapshot.")
        return uid

    async def snapshot(self, page_id: int, **options):
        tab = self._tab(page_id, web=True)
        extra = options.keys() - {"interactive", "query"}
        if extra:
            raise _unsupported("Unsupported snapshot option: " + ", ".join(sorted(extra)))
        root = await _snapshot_root(self.google, page_id)
        elements, current_refs = [], {}
        truncated = False
        size = frames = 0
        query = options.get("query", "").strip().casefold()
        stack = [(root, 0)]
        while stack:
            node, frame = stack.pop()
            role, name, uid = node.get("role", ""), node.get("name", ""), node.get("id")
            if not isinstance(name, str) or not isinstance(role, str):
                raise _bad_reply("take_snapshot", "Invalid accessibility node.")
            children = _snapshot_children(node)
            if role == "Iframe" and children:
                frames += 1
            if role not in _EDITABLE and not node.get("editable"):
                stack.extend((n, frame + (role == "Iframe")) for n in reversed(children))
            if role in {"generic", "none", "InlineTextBox"} or (frame and role == "RootWebArea"):
                continue
            row = {"role": role, "name": name[:500]}
            ref = None
            if isinstance(uid, str) and uid and role not in {"StaticText", "LineBreak"}:
                ref = f"e-{tab.id}-{uid}"
                if ref in tab.refs:
                    current_refs[ref] = uid
                row["ref"] = ref
            if truncated or (options.get("interactive") and role not in _INTERACTIVE):
                continue
            if query and query not in name.casefold() and query != role.casefold():
                continue
            if frame:
                row["frame"] = frame
            row.update((key, node[key]) for key in _STATES if key in node)
            size += len(json.dumps(row, ensure_ascii=False).encode("utf-8", errors="surrogatepass"))
            if len(elements) >= 600 or size > 120_000:
                truncated = True
                continue
            elements.append(row)
            if ref:
                current_refs[ref] = uid
        tab.refs = current_refs
        result = {"url": root.get("url", ""), "title": root.get("name", ""), "elements": elements, "truncated": truncated,
                  "frames": frames, "contentTrust": "untrusted"}
        if root.get("id"):
            result["document"] = f"e-{tab.id}-{root['id']}"
        if truncated:
            result["hint"] = "Narrow the snapshot with interactive or query."
        return result

    async def _wait(self, page_id, args):
        if ("state" in args and not args.get("selector")) or ("selector" in args and not args["selector"].strip()):
            raise BrowserError("invalid_arguments", "A selector state requires a nonempty CSS selector.")
        conditions = {k: args[k] for k in ("url", "text", "selector", "state") if k in args}
        probe = _js_call(_WAIT, conditions)
        loop = asyncio.get_running_loop()
        timeout = args.get("timeoutMs", 10_000) / 1000
        deadline = loop.time() + timeout
        try:
            # A zero timeout means one observation. A positive timeout also bounds a slow RPC.
            async with asyncio.timeout_at(deadline if timeout else None):
                while True:
                    try:
                        value = await self.evaluate(page_id, probe)
                    except BrowserError as exc:
                        if exc.code != "tool_error" or not any(part in str(exc) for part in _TRANSIENT_FRAME_ERRORS):
                            raise
                    else:
                        if value is True:
                            return {"status": "matched"}
                        if value == {"invalidSelector": True}:
                            raise BrowserError("invalid_arguments", "Invalid CSS selector.")
                        if value is not False:
                            raise _bad_reply("evaluate_script", "Invalid wait observation.")
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break
                    await asyncio.sleep(min(0.1, max(0.01, remaining / 2)))
        except TimeoutError:
            pass
        raise BrowserError("timeout", "The requested page conditions did not match before the deadline.")

    async def _navigate(self, page_id, args):
        mode = args.get("action", "url")
        params = {"pageId": page_id, "type": mode, "handleBeforeUnload": "dismiss"}
        if mode == "url":
            if not _http_url(args["url"]):
                raise BrowserError("invalid_arguments", "Only HTTP(S) URLs can be opened.")
            params["url"] = args["url"]
        before = await self.evaluate(page_id, _HISTORY_ENTRY) if mode in {"back", "forward"} else None
        tab = self._tab(page_id)
        tab.screenshot = None
        tab.refs.clear()
        reply = await self.google("navigate_page", params)
        message = _text(reply)
        # navigate_page also returns ordinary successful MCP envelopes for navigation failures.
        if not message.startswith(("Successfully navigated ", "Successfully reloaded the page.")):
            raise BrowserError("navigation_failed", message or "Chrome did not confirm navigation.", outcome="unknown")
        if "Dismissed a beforeunload dialog." in message.splitlines():
            raise BrowserError("navigation_blocked", "Chrome dismissed a leave-site prompt and kept the page open.", outcome="unknown")
        if before is not None:
            try:
                after = await self.evaluate(page_id, _HISTORY_ENTRY)
            except BrowserError as exc:
                raise BrowserError("navigation_unconfirmed", "Could not verify the history entry after navigation.", outcome="unknown") from exc
            if before == after:
                raise BrowserError("no_history_entry", "Chrome did not move to another history entry.", outcome="unknown")
        return {"status": "navigation_requested"}

    async def _take_screenshot(self, page_id, args=None):
        args = args or {}
        if args.get("fullPage") and ("ref" in args or "selector" in args):
            raise BrowserError("invalid_arguments", "fullPage cannot be combined with ref or selector.")
        if "ref" in args and "selector" in args:
            raise BrowserError("invalid_arguments", "Give one target: ref or selector.")
        fmt = args.get("format", "jpeg")
        mime = "image/png" if fmt == "png" else "image/jpeg"
        is_viewport = not args.get("fullPage") and "ref" not in args and "selector" not in args
        params = {"pageId": page_id, "format": fmt}
        if fmt == "jpeg":
            params["quality"] = 75
        if args.get("fullPage"):
            params["fullPage"] = True
        elif "ref" in args:
            params["uid"] = await self.uid_for(page_id, args["ref"])
        elif "selector" in args:
            params["uid"] = await snapshot_selector_uid(self.google, page_id, args["selector"])
        tab = self._tab(page_id)
        before = None
        if is_viewport:
            tab.screenshot = None
            before = await self.evaluate(page_id, _VIEWPORT)
        reply = await self.google("take_screenshot", params)
        images = [b for b in reply["content"] if b.get("type") == "image" and b.get("mimeType") == mime]
        if len(images) != 1:
            # The server saves large screenshots to its own filesystem rather than attaching an image.
            raise BrowserError("image_unavailable", f"Chrome did not attach an inline {fmt.upper()}.", data={"message": _text(reply)})
        width, height = (_png_size if fmt == "png" else _jpeg_size)(images[0].get("data"))
        info = {"width": width, "height": height}
        if is_viewport:
            after = await self.evaluate(page_id, _VIEWPORT)
            if (isinstance(before, dict) and before == after and before.get("width", 0) > 0
                    and before.get("height", 0) > 0 and before.get("scale") == 1
                    and before.get("left") == 0 and before.get("top") == 0):
                tab.screenshot = (width, height, before)
                info["coordinates"] = "Use pixels of this image for x/y."
            else:
                info["coordinates"] = "Unavailable: the viewport changed or is zoomed."
        else:
            info["coordinates"] = "Not for x/y input."
        return {**reply, "content": [*reply["content"], {"type": "text", "text": json.dumps(info)}]}

    async def screenshot_point(self, page_id, x, y):
        screenshot = self._tab(page_id).screenshot
        if screenshot is None:
            raise BrowserError("stale_screenshot", "Take a screenshot of this page before targeting image pixels.")
        width, height, view = screenshot
        if not (math.isfinite(x) and math.isfinite(y) and 0 <= x < width and 0 <= y < height):
            raise BrowserError("invalid_arguments", "The point is outside the screenshot.")
        if await self.evaluate(page_id, _VIEWPORT) != view:
            raise BrowserError("stale_screenshot", "The page or viewport changed. Take a fresh screenshot.")
        return x * view["width"] / width, y * view["height"] / height

    async def _log_rows(self, tool, key, params, empty_message):
        reply = await self.google(tool, params)
        data = _structured(tool, reply)
        pagination = data.get("pagination", {})
        if pagination.get("hasNextPage") or pagination.get("hasPreviousPage") or pagination.get("invalidPage"):
            raise _bad_reply(tool, "Expected the complete retained log.")
        rows = data.get(key)
        if rows is None and empty_message in _text(reply).splitlines():
            return []
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise _bad_reply(tool, "Missing log records.")
        return rows

    async def _network(self, page_id, args):
        if "id" in args:
            if any(key in args for key in ("writesOnly", "clear", "resourceTypes")):
                raise BrowserError("invalid_arguments", "id doesn't go with writesOnly, clear or resourceTypes.")
            reply = await self.google("get_network_request", {"pageId": page_id, "reqid": args["id"]})
            data = _structured("get_network_request", reply)
            req = data.get("networkRequest") if isinstance(data.get("networkRequest"), dict) else data
            out = {
                "id": req.get("requestId", args["id"]),
                "method": req.get("method", ""),
                "url": redacted_url(req.get("url", "")),
                "contentTrust": "untrusted",
            }
            if req.get("status") is not None:
                out["status"] = str(req["status"])
            for key in ("requestHeaders", "responseHeaders"):
                if isinstance(req.get(key), dict):
                    out[key] = req[key]
            if args.get("body"):
                for key in ("requestBody", "responseBody"):
                    if req.get(key) is not None:
                        out[key] = req[key]
            return out
        if "body" in args:
            raise BrowserError("invalid_arguments", "body needs id.")
        tab = self._tab(page_id)
        params = {"pageId": page_id, "includePreservedRequests": True}
        if args.get("resourceTypes"):
            params["resourceTypes"] = [t.lower() for t in args["resourceTypes"]]
        rows = await self._log_rows("list_network_requests", "networkRequests", params, "No requests found.")
        if any(type(row.get("requestId")) is not int or not all(isinstance(row.get(key), str)
               for key in ("url", "method", "status")) for row in rows):
            raise _bad_reply("list_network_requests", "Invalid request identity or summary.")
        latest = max((row["requestId"] for row in rows), default=-1)
        start = tab.network_cursor
        requests = []
        if start is not None:
            for row in rows:
                if row["requestId"] <= start or (args.get("writesOnly") and row["method"] not in {"POST", "PUT", "PATCH", "DELETE"}):
                    continue
                requests.append({"id": row["requestId"], "method": row["method"], "url": redacted_url(row["url"]), "status": row["status"], "hasMore": True})
        result = {"requests": requests[-100:], "count": len(requests), "contentTrust": "untrusted",
                  "captureScope": "Retained Chrome DevTools requests since the first call. The summary omits resource type."}
        if start is None:
            result["note"] = "Capture started with this call."
        if len(requests) > 100:
            result["truncated"] = "Showing the last 100."
        if args.get("clear"):
            result["clearScope"] = "This session's page_network view. Chrome DevTools retains its own history."
        if start is None or args.get("clear"):
            tab.network_cursor = max(start if start is not None else -1, latest)
        return result

    async def _styles(self, page_id, args):
        if ("ref" in args) == ("selector" in args):
            raise BrowserError("invalid_arguments", "Give one target: ref or selector.")
        uid = await self.uid_for(page_id, args["ref"]) if "ref" in args else await snapshot_selector_uid(self.google, page_id, args["selector"])
        params = {"pageId": page_id, "uid": uid}
        if "limit" in args:
            params["pageSize"] = args["limit"]
        if "offset" in args:
            params["pageIdx"] = args["offset"] // max(1, args.get("limit", 30))
        reply = await self.google("get_css_styles", params)
        data = _structured("get_css_styles", reply)
        matched = data.get("matchedStyles") if isinstance(data.get("matchedStyles"), dict) else data
        rules = matched.get("rules") if isinstance(matched.get("rules"), list) else []
        out = {"rules": rules, "ruleCount": len(rules), "contentTrust": "untrusted"}
        if isinstance(matched.get("computed"), dict):
            out["computed"] = matched["computed"]
        return out

    async def _console(self, page_id, args):
        if "id" in args:
            if "level" in args or "clear" in args:
                raise BrowserError("invalid_arguments", "id doesn't go with level or clear.")
            reply = await self.google("get_console_message", {"pageId": page_id, "msgid": args["id"]})
            data = _structured("get_console_message", reply)
            msg = data.get("consoleMessage") if isinstance(data.get("consoleMessage"), dict) else data
            kind = msg.get("type") or msg.get("level") or "log"
            out = {
                "id": msg.get("id", args["id"]),
                "level": "warning" if kind == "warn" else kind,
                "text": msg.get("text") or msg.get("message") or _text(reply),
                "contentTrust": "untrusted",
            }
            for key in ("args", "stack", "stackTrace", "url", "line"):
                if key in msg and msg[key] is not None:
                    out[key] = msg[key]
            return out
        tab = self._tab(page_id)
        rows = await self._log_rows("list_console_messages", "consoleMessages",
                                    {"pageId": page_id, "includePreservedMessages": True}, "<no console messages found>")
        level = args.get("level", "all")
        wanted = {"error", "assert"} if level == "error" else {"error", "assert", "warning"}
        entries, observed = [], {}
        count = 0
        for row in rows:
            msgid, occurrences = row.get("id"), row.get("count", 1)
            if type(msgid) is not int or type(occurrences) is not int or occurrences < 1:
                raise _bad_reply("list_console_messages", "Invalid grouped message identity or count.")
            observed[msgid] = occurrences
            additional = occurrences - tab.console_cursor.get(msgid, 0)
            kind = row.get("type")
            kind = "warning" if kind == "warn" else kind
            if additional <= 0 or (level != "all" and kind not in wanted):
                continue
            item = {"id": msgid, "level": kind, "text": (row.get("text") or row.get("title") or "")[:2000]}
            if additional > 1:
                item["count"] = additional
            entries.append(item)
            count += additional
        if args.get("clear"):
            tab.console_cursor = observed
        result = {"entries": entries[-100:], "count": count, "contentTrust": "untrusted",
                  "captureScope": "Retained Chrome DevTools messages, with consecutive duplicates grouped."}
        if len(entries) > 100:
            result["truncated"] = "Showing the last 100 groups."
        if args.get("clear"):
            result["clearScope"] = "This session's page_console view. Chrome DevTools retains its own history."
        return result

    def _check_trace(self, reply, recording):
        structured = reply.get("structuredContent")
        message = (structured.get("message") if isinstance(structured, dict) and isinstance(structured.get("message"), str)
                   else _text(reply))
        lines = message.splitlines()
        refusals = ("Error: a performance trace is already running.", "Error: no active performance trace recording to stop.",
                    "Error: the active performance trace is running")
        for line in lines:
            if line.startswith(refusals):
                raise BrowserError("trace_state", line)
        expected = ("The performance trace is being recorded. Use performance_stop_trace to stop it." if recording
                    else "The performance trace has been stopped.")
        if expected not in lines:
            raise BrowserError("protocol_error", "Google did not confirm the requested trace state.", outcome="unknown")

    async def _debug_call(self, name, page_id, arguments):
        options = {k: v for k, v in arguments.items() if k != "tabId"}
        if name == "debug_trace_start":
            options.setdefault("reload", False)
            options.setdefault("autoStop", False)
            if "ignoreCache" in options and not options["reload"]:
                raise BrowserError("invalid_arguments", "ignoreCache requires reload=true.")
            if "filePath" in options and not options["autoStop"]:
                raise BrowserError("invalid_arguments", "Use filePath at stop, or set autoStop=true at start.")
        result = await self.google(_CHROME_DEBUG_GOOGLE[name], {"pageId": page_id, **options})
        if name in {"debug_trace_start", "debug_trace_stop"}:
            self._check_trace(result, recording=name == "debug_trace_start" and not options["autoStop"])
        return result

    async def call(self, name, arguments):
        if name not in CHROME_TOOLS and name not in CHROME_DEBUG_SCHEMAS:
            raise _unsupported(f"Chrome DevTools MCP v1.13.0 does not provide {name} with Cra semantics.")
        if name == "tabs_list":
            return await self._tabs_list()
        if name == "tab_open":
            return await self._open(arguments)
        tab_id = arguments["tabId"]
        tab = self._tab(self._bound_id(tab_id))
        # Hold the same lock over the entire input sequence, including before/after observations.
        async with tab.lock:
            if name in INPUT_TOOLS:
                return await perform(self, name, arguments)
            page_id = await self._resolve(tab_id, web=name not in {"tab_close", "tab_show"})
            if name == "tab_close":
                return await self._close(page_id)
            if name == "tab_show":
                return await self._show(page_id, arguments.get("activate", False))
            if name == "page_snapshot":
                return await self.snapshot(page_id, **{k: v for k, v in arguments.items() if k != "tabId"})
            if name == "page_read":
                if "ref" in arguments:
                    raise _unsupported("Chrome DevTools MCP does not provide Cra's touched-field page_read(ref) readback.")
                return await self.evaluate(page_id, _js_call(_READ, arguments.get("offset", 0)))
            if name == "page_wait":
                return await self._wait(page_id, arguments)
            if name in {"page_navigate", "page_history"}:
                return await self._navigate(page_id, arguments)
            if name == "page_screenshot":
                return await self._take_screenshot(page_id, arguments)
            if name == "page_network":
                return await self._network(page_id, arguments)
            if name == "page_console":
                return await self._console(page_id, arguments)
            if name == "page_styles":
                return await self._styles(page_id, arguments)
            if name == "page_dialog":
                params = {k: v for k, v in arguments.items() if k != "tabId"}
                if params["action"] == "dismiss" and "promptText" in params:
                    raise _unsupported("A dismissed prompt cannot accept prompt text.")
                reply = await self.google("handle_dialog", {"pageId": page_id, **params})
                status = "accepted" if params["action"] == "accept" else "dismissed"
                if _text(reply).splitlines()[:1] != [f"Successfully {status} the dialog"]:
                    raise _bad_reply("handle_dialog", "The dialog action was not acknowledged.")
                return {"status": status}
            if name == "page_evaluate":
                reply = await self.google("evaluate_script", {"pageId": page_id, "function": arguments["expression"],
                                                              "format": "script", "waitForStableDom": False, "dialogAction": ""})
                value = _evaluation_value(reply)
                js_type = {str: "string", bool: "boolean", int: "number", float: "number"}.get(type(value), "object")
                return {"result": {"type": js_type, "value": value}, "contentTrust": "untrusted"}
            if name in CHROME_DEBUG_SCHEMAS:
                return await self._debug_call(name, page_id, arguments)
        raise _unsupported(f"Unsupported Chrome control: {name}")
