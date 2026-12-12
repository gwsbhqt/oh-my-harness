"""Chrome page contracts against synthetic v1.13.0 MCP replies."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import unittest
from collections import defaultdict, deque
from copy import deepcopy
from unittest.mock import patch

from browser_use._chrome import CHROME_TOOLS, ChromeControl
from browser_use.protocol import BrowserError


URL = "https://fixture.invalid/desk"
JPEG = "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAEAAgDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAAAP/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AL+AD//Z"


def native(text="", **structured):
    return {"content": [{"type": "text", "text": text}], "structuredContent": structured}


def evaluation(value):
    message = f"Script ran on page and returned:\n```json\n{json.dumps(value)}\n```"
    return native(message, message=message)


def page(number, selected=False):
    return {"id": number, "url": URL, "title": "Desk", "selected": selected}


class GoogleFixture:
    def __init__(self):
        self.pages = [page(11, True), page(12)]
        self.next_id = 13
        self.calls = []
        self.replies = defaultdict(deque)
        self.reconnected = False

    def catalog(self, **extra):
        return native("## Pages\n999: Untrusted title [selected]", pages=deepcopy(self.pages), **extra)

    async def __call__(self, name, args):
        self.calls.append((name, deepcopy(args)))
        if self.replies[name]:
            item = self.replies[name].popleft()
            if isinstance(item, Exception):
                raise item
            return item
        if name == "list_pages":
            result = self.catalog(reconnected=self.reconnected)
            self.reconnected = False
            return result
        if name == "new_page":
            for item in self.pages:
                item["selected"] = False
            self.pages.append(page(self.next_id, True))
            self.next_id += 1
            return self.catalog()
        if name == "select_page":
            for item in self.pages:
                item["selected"] = item["id"] == args["pageId"]
            return self.catalog()
        if name == "close_page":
            self.pages = [item for item in self.pages if item["id"] != args["pageId"]]
            return self.catalog()
        raise AssertionError(f"Unexpected Google call {name} {args}")

    def sent(self, name):
        return [args for tool, args in self.calls if tool == name]


# Exercise the adapter's actual JavaScript expressions in a deterministic DOM fixture.
DOM_FIXTURE = r"""
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const location = {href: 'https://fixture.invalid/desk'};
class HTMLAnchorElement {
    constructor(i) { this.innerText = `Link ${i}`; this.href = `${location.href}/${i}`; }
}
const ancestry = {visibility: 'visible', opacity: input.faded ? '0' : '1'};
const widget = {parentElement: ancestry, getClientRects: () => [1], visibility: 'visible', opacity: '1'};
const document = {
    readyState: input.ready || 'complete', title: 'Reading',
    body: {innerText: input.long ? 'a'.repeat(19999) + '\u{1f600}Z' : 'Desk is ready'},
    querySelectorAll: () => Array.from({length: 55}, (_, i) => new HTMLAnchorElement(i)),
    querySelector(selector) {
        if (selector === '[') throw new SyntaxError();
        return selector === '.desk' ? widget : null;
    },
};
const context = {location, document, HTMLAnchorElement, getComputedStyle: element => element};
process.stdout.write(JSON.stringify(vm.runInNewContext(`(${input.fn})()`, context)));
"""


class PageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.google = GoogleFixture()
        self.control = ChromeControl(self.google)
        self.tab = (await self.control.call("tabs_list", {}))[0]["id"]

    async def page_call(self, name, **options):
        return await self.control.call(name, {"tabId": self.tab, **options})

    async def test_duplicate_pages_and_shared_browser_have_separate_session_handles(self):
        first, second = await self.control.call("tabs_list", {})
        self.assertFalse(first["owned"])
        self.assertNotIn("selected", first)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(await self.control.page_id(second["id"]), 12)
        other = ChromeControl(self.google)
        borrowed = await other.call("tabs_list", {})
        self.assertNotEqual(first["id"], borrowed[0]["id"])
        with self.assertRaises(BrowserError) as error:
            await other.page_id(first["id"])
        self.assertEqual(error.exception.code, "stale_tab")
        with self.assertRaises(BrowserError):
            await self.page_call("tab_close")
        self.assertEqual(self.google.sent("close_page"), [])

        opened = await self.control.call("tab_open", {"url": URL})
        self.assertEqual(self.google.sent("new_page"), [{"url": URL, "background": True}])
        owned_id = opened["tabId"]
        self.assertEqual(await self.control.page_id(owned_id), 13)
        self.assertTrue((await self.control.call("tabs_list", {}))[-1]["owned"])
        self.assertFalse((await other.call("tabs_list", {}))[-1]["owned"])
        self.assertEqual(await self.control.call("tab_close", {"tabId": owned_id}), {"status": "closed"})
        self.assertEqual(self.google.sent("close_page"), [{"pageId": 13}])
        with self.assertRaises(BrowserError):
            await self.control.page_id(owned_id)
        self.assertEqual(await self.control.page_id(second["id"]), 12)

    async def test_closed_and_reconnected_page_ids_do_not_retarget(self):
        self.google.pages.pop(0)
        with self.assertRaises(BrowserError) as closed:
            await self.page_call("page_snapshot")
        self.assertEqual(closed.exception.code, "stale_tab")
        replacement = (await self.control.call("tabs_list", {}))[0]["id"]
        self.google.reconnected = True
        with self.assertRaises(BrowserError):
            await self.control.page_id(replacement)
        self.assertNotEqual((await self.control.call("tabs_list", {}))[0]["id"], replacement)
        self.assertEqual(self.google.sent("take_snapshot"), [])

    async def test_non_web_tabs_are_listed_without_granting_page_control_or_debug_routing(self):
        self.google.pages[0]["url"] = "about:blank"
        row = (await self.control.call("tabs_list", {}))[0]
        self.assertEqual(row["id"], self.tab)
        self.assertFalse(row["webPage"])
        for action in (self.control.page_id(self.tab), self.page_call("page_read"), self.control.snapshot(11)):
            with self.assertRaises(BrowserError) as error:
                await action
            self.assertEqual(error.exception.code, "unsupported")
        self.assertEqual(self.google.sent("evaluate_script"), [])
        self.assertEqual(self.google.sent("take_snapshot"), [])
        self.assertEqual(await self.page_call("tab_show", activate=True), {"status": "shown"})

    async def test_only_native_selected_id_proves_open_and_partial_writes_are_never_replayed(self):
        self.google.replies["new_page"].append(native(pages=[page(11, True), page(12), page(13)]))
        with self.assertRaises(BrowserError) as ambiguous:
            await self.control.call("tab_open", {"url": URL})
        self.assertEqual(ambiguous.exception.outcome, "unknown")
        self.assertEqual(len(self.google.sent("new_page")), 1)
        self.google.replies["new_page"].append(BrowserError("disconnected", "Lost reply", outcome="unknown"))
        with self.assertRaises(BrowserError) as disconnected:
            await self.control.call("tab_open", {"url": URL})
        self.assertEqual(disconnected.exception.code, "disconnected")
        self.assertEqual(len(self.google.sent("new_page")), 2)

        text_only = {"content": [{"type": "text", "text": "## Pages\n13: Desk [selected]"}]}
        self.google.replies["list_pages"].append(text_only)
        with self.assertRaises(BrowserError) as unavailable:
            await self.control.call("tab_open", {"url": URL})
        self.assertEqual(unavailable.exception.code, "unsupported")
        self.assertEqual(len(self.google.sent("new_page")), 2)

    async def test_selection_fallback_cannot_assign_ownership_of_a_concurrent_new_page(self):
        # The created tab closed itself. The concurrent tab has the same title and URL.
        notice = "Note: the previously selected page was closed. Page 91 is now selected.\n## Pages"
        self.google.replies["new_page"].append(native(notice, pages=[page(91, True)]))
        with self.assertRaises(BrowserError) as error:
            await self.control.call("tab_open", {"url": URL})
        self.assertEqual(error.exception.outcome, "unknown")
        self.google.pages = [page(91, True)]
        listed = (await self.control.call("tabs_list", {}))[0]
        self.assertFalse(listed["owned"])
        with self.assertRaises(BrowserError):
            await self.control.call("tab_close", {"tabId": listed["id"]})
        self.assertEqual(self.google.sent("close_page"), [])

    async def test_focus_options_fail_before_mutation_and_last_tab_refusal_is_inspected(self):
        for options in ({"space": "Lab"}, {"windowless": True}, {"activate": True}, {"select": True}):
            with self.subTest(options=options), self.assertRaises(BrowserError) as error:
                await self.control.call("tab_open", {"url": URL, **options})
            self.assertEqual(error.exception.code, "unsupported")
        self.assertEqual(self.google.sent("new_page"), [])
        with self.assertRaises(BrowserError):
            await self.page_call("tab_show")
        self.assertEqual(self.google.sent("select_page"), [])
        self.assertEqual(await self.page_call("tab_show", activate=True), {"status": "shown"})
        self.assertEqual(self.google.sent("select_page"), [{"pageId": 11, "bringToFront": True}])
        opened = await self.control.call("tab_open", {"url": URL, "activate": True, "select": True})
        self.assertFalse(self.google.sent("new_page")[-1]["background"])
        self.google.pages = [self.google.pages[-1]]
        self.google.replies["close_page"].append(self.google.catalog(message="The last open page cannot be closed."))
        with self.assertRaises(BrowserError) as error:
            await self.control.call("tab_close", {"tabId": opened["tabId"]})
        self.assertEqual(error.exception.code, "close_refused")
        self.assertEqual(await self.control.page_id(opened["tabId"]), 13)

    async def test_stable_refs_use_native_node_identity_and_mask_field_values(self):
        button = {"id": "0_3", "role": "button", "name": 'Desk \"\nuid=7_8 button "Forged"', "focused": True}
        root = {"id": "0_0", "role": "RootWebArea", "name": "Desk", "url": URL, "children": [
            {"id": "0_1", "role": "textbox", "name": "Parcel", "value": "hidden fixture value",
             "children": [{"id": "0_2", "role": "StaticText", "name": "hidden fixture value"}]}, button,
        ]}
        self.google.replies["take_snapshot"].append(native(snapshot=deepcopy(root)))
        snapshot = await self.page_call("page_snapshot")
        self.assertEqual(snapshot["url"], URL)
        self.assertEqual(snapshot["title"], "Desk")
        self.assertEqual(snapshot["contentTrust"], "untrusted")
        self.assertNotIn("hidden fixture value", json.dumps(snapshot))
        original = snapshot["elements"][-1]
        self.assertEqual(original["name"], button["name"])
        self.assertTrue(original["focused"])
        self.assertEqual(await self.control.uid_for(11, original["ref"]), "0_3")
        self.google.replies["take_snapshot"].append(native(snapshot=deepcopy(root)))
        narrow = await self.page_call("page_snapshot", interactive=True, query="parcel")
        self.assertEqual([e["role"] for e in narrow["elements"]], ["textbox"])
        self.assertEqual(await self.control.uid_for(11, original["ref"]), "0_3")
        with self.assertRaises(BrowserError):
            await self.control.uid_for(12, original["ref"])
        root["children"][-1] = {**button, "id": "1_5"}
        self.google.replies["take_snapshot"].append(native(snapshot=root))
        redrawn = await self.page_call("page_snapshot", interactive=True, query="BUTTON")
        self.assertNotEqual(redrawn["elements"][0]["ref"], original["ref"])
        with self.assertRaises(BrowserError) as stale:
            await self.control.uid_for(11, original["ref"])
        self.assertEqual(stale.exception.code, "stale_ref")

    async def test_truncation_follows_filter_and_reports_real_omissions(self):
        root = {"id": "0_0", "role": "RootWebArea", "name": "Desk", "url": URL, "children": [
            {"id": f"0_{idx+1}", "role": "button", "name": str(idx)} for idx in range(650)]}
        self.google.replies["take_snapshot"].extend([native(snapshot=root), native(snapshot=root)])
        first = await self.page_call("page_snapshot")
        self.assertTrue(first["truncated"])
        self.assertLessEqual(len(first["elements"]), 600)
        filtered = await self.page_call("page_snapshot", query="649")
        self.assertFalse(filtered["truncated"])
        self.assertEqual(filtered["elements"][0]["name"], "649")

    async def test_evaluation_parses_fenced_json_and_routes_uid_arguments(self):
        value = {"quote": '\n```json\nnull\n```', "empty": None, "data": [1, False]}
        text = evaluation(value)["content"][0]["text"]
        self.google.replies["evaluate_script"].append({"content": [{"type": "text", "text": text + "\nPage navigated."}]})
        self.assertEqual(await self.control.evaluate(11, "(a,b) => a === b", ["0_1", "0_3"]), value)
        self.assertEqual(self.google.sent("evaluate_script")[-1], {"pageId": 11, "function": "(a,b) => a === b",
                                                                 "args": ["0_1", "0_3"], "waitForStableDom": False, "dialogAction": ""})
        self.google.replies["evaluate_script"].append(evaluation(False))
        self.assertEqual((await self.page_call("page_evaluate", expression="false"))["result"], {"type": "boolean", "value": False})
        self.assertEqual(self.google.sent("evaluate_script")[-1]["format"], "script")
        self.assertEqual(self.google.sent("evaluate_script")[-1]["dialogAction"], "")
        for invalid in ("not fenced", "Script ran on page and returned:\n```json\nundefined\n```",
                        "Script ran on page and returned:\n```json\n{broken}\n```"):
            self.google.replies["evaluate_script"].append(native(invalid))
            with self.assertRaises(BrowserError):
                await self.control.evaluate(11, "() => 0")

    def use_dom(self, **fixture):
        original = self.google
        async def call(name, args):
            if name != "evaluate_script":
                return await original(name, args)
            original.calls.append((name, args))
            proc = await asyncio.to_thread(subprocess.run, ["node", "-e", DOM_FIXTURE], text=True,
                                           capture_output=True, check=True, input=json.dumps({**fixture, "fn": args["function"]}))
            return evaluation(json.loads(proc.stdout))
        self.control.google = call

    @unittest.skipUnless(shutil.which("node"), "Node is required for the synthetic DOM fixture")
    async def test_read_offsets_do_not_split_utf16_surrogate_pairs(self):
        self.use_dom(long=True)
        first = await self.page_call("page_read")
        self.assertEqual(first["text"], "a" * 19999)
        self.assertEqual(first["nextOffset"], 19999)
        self.assertEqual(len(first["links"]), 50)
        second = await self.page_call("page_read", offset=first["nextOffset"])
        self.assertIsNone(second["nextOffset"])
        self.assertEqual(second["text"], "😀Z")
        self.assertEqual((await self.page_call("page_read", offset=20000))["text"], "Z")

    @unittest.skipUnless(shutil.which("node"), "Node is required for the synthetic DOM fixture")
    async def test_wait_requires_all_conditions_and_matches_all_four_selector_states(self):
        self.use_dom()
        for css, state in ((".desk", "attached"), (".desk", "visible"), (".missing", "hidden"), (".missing", "detached")):
            with self.subTest(css=css, state=state):
                match = await self.page_call("page_wait", timeoutMs=0, url=URL, text="ready", selector=css, state=state)
                self.assertEqual(match, {"status": "matched"})
        self.use_dom(faded=True)
        self.assertEqual(await self.page_call("page_wait", timeoutMs=0, selector=".desk", state="hidden"), {"status": "matched"})
        for args in ({"url": URL + "?other"}, {"text": "missing"}, {"selector": ".desk", "state": "visible"}):
            with self.subTest(args=args), self.assertRaises(BrowserError) as error:
                await self.page_call("page_wait", timeoutMs=0, **args)
            self.assertEqual(error.exception.code, "timeout")
        self.use_dom(ready="interactive")
        with self.assertRaises(BrowserError) as error:
            await self.page_call("page_wait", timeoutMs=0)
        self.assertEqual(error.exception.code, "timeout")
        for args in ({"state": "visible"}, {"selector": "["}):
            with self.assertRaises(BrowserError) as invalid:
                await self.page_call("page_wait", timeoutMs=0, **args)
            self.assertEqual(invalid.exception.code, "invalid_arguments")

    async def test_wait_only_retries_transient_frame_reads_and_leaves_open_dialogs_alone(self):
        replies = self.google.replies["evaluate_script"]
        replies.extend([BrowserError("tool_error", "Execution context was destroyed"), evaluation(True)])
        self.assertEqual(await self.page_call("page_wait", timeoutMs=800), {"status": "matched"})
        replies.append(BrowserError("tool_error", "Dialog is open"))
        with self.assertRaisesRegex(BrowserError, "Dialog is open"):
            await self.page_call("page_wait", timeoutMs=800)
        self.assertEqual(len(self.google.sent("evaluate_script")), 3)
        self.assertEqual(self.google.sent("handle_dialog"), [])

    async def test_short_wait_observes_changes_and_bounds_a_stalled_read(self):
        self.google.replies["evaluate_script"].extend([evaluation(False), evaluation(True)])
        self.assertEqual(await self.page_call("page_wait", timeoutMs=80), {"status": "matched"})
        received = []
        async def stalled(name, args):
            if name != "evaluate_script":
                return await self.google(name, args)
            received.append(name)
            await asyncio.Event().wait()
        self.control.google = stalled
        async with asyncio.timeout(1):
            with self.assertRaises(BrowserError) as error:
                await self.page_call("page_wait", timeoutMs=20)
        self.assertEqual(error.exception.code, "timeout")
        self.assertEqual(received, ["evaluate_script"])

    async def test_navigation_detects_native_soft_failure_and_history_noop(self):
        self.google.replies["navigate_page"].append(native(message="Unable to navigate in the selected page: sample failure."))
        with self.assertRaisesRegex(BrowserError, "sample failure"):
            await self.page_call("page_navigate", url=URL)
        self.assertEqual(len(self.google.sent("navigate_page")), 1)
        entry = [URL, 42, "fixture-entry"]
        self.google.replies["navigate_page"].append(native(message=f"Successfully navigated back to {URL}."))
        self.google.replies["evaluate_script"].extend([evaluation(entry), evaluation(entry)])
        with self.assertRaises(BrowserError) as noop:
            await self.page_call("page_history", action="back")
        self.assertEqual(noop.exception.code, "no_history_entry")
        self.google.replies["navigate_page"].append(native(message="Successfully reloaded the page.\nDismissed a beforeunload dialog."))
        with self.assertRaises(BrowserError) as blocked:
            await self.page_call("page_history", action="reload")
        self.assertEqual(blocked.exception.code, "navigation_blocked")
        self.assertTrue(all(a["handleBeforeUnload"] == "dismiss" for a in self.google.sent("navigate_page")))

    async def test_unsupported_operations_and_explicit_dialog(self):
        for name in ("page_pdf", "folder_create", "page_scroll", "tabs_search"):
            self.assertNotIn(name, CHROME_TOOLS)
            if name == "tabs_search":
                with self.assertRaises(BrowserError) as error:
                    await self.control.call(name, {"query": "example"})
            else:
                with self.assertRaises(BrowserError) as error:
                    await self.page_call(name)
            self.assertEqual(error.exception.code, "unsupported")
        for method, kwargs in (
            ("tab_open", {"url": URL, "splitWith": "00000000-0000-0000-0000-000000000001"}),
        ):
            with self.assertRaises(BrowserError) as error:
                await self.control.call(method, kwargs)
            self.assertEqual(error.exception.code, "unsupported")
        with self.assertRaises(BrowserError) as error:
            await self.page_call("page_read", ref="e-1")
        self.assertEqual(error.exception.code, "unsupported")
        with self.assertRaises(BrowserError):
            await self.page_call("page_dialog", action="dismiss", promptText="demo")
        self.google.replies["handle_dialog"].append(native(message="Successfully accepted the dialog"))
        self.assertEqual(await self.page_call("page_dialog", action="accept", promptText="demo"), {"status": "accepted"})
        self.assertEqual(self.google.sent("handle_dialog"), [{"pageId": 11, "action": "accept", "promptText": "demo"}])

    async def test_screenshot_keeps_original_image_and_coordinates_are_bound_to_view(self):
        viewport = {"width": 4, "height": 2, "url": URL, "document": 17, "scale": 1, "left": 0, "top": 0}
        image = {"type": "image", "mimeType": "image/jpeg", "data": JPEG}
        self.google.replies["take_screenshot"].append({"content": [image], "isError": False})
        self.google.replies["evaluate_script"].extend([evaluation(viewport)] * 3 + [evaluation({**viewport, "document": 18})])
        reply = await self.page_call("page_screenshot")
        self.assertIs(reply["content"][0], image)
        info = json.loads(reply["content"][-1]["text"])
        self.assertEqual((info["width"], info["height"]), (8, 4))
        self.assertEqual(await self.control.screenshot_point(11, 6, 2), (3, 1))
        with self.assertRaises(BrowserError) as error:
            await self.control.screenshot_point(11, 6, 2)
        self.assertEqual(error.exception.code, "stale_screenshot")
        with self.assertRaises(BrowserError):
            await self.control.screenshot_point(12, 1, 1)

    async def test_file_only_screenshot_does_not_claim_to_contain_an_image(self):
        self.google.replies["evaluate_script"].append(evaluation({"width": 80, "height": 60}))
        self.google.replies["take_screenshot"].append(native("Saved screenshot to fixture.jpeg."))
        with self.assertRaises(BrowserError) as error:
            await self.page_call("page_screenshot")
        self.assertEqual(error.exception.code, "image_unavailable")
        self.assertEqual(len(self.google.sent("take_screenshot")), 1)

    async def test_extended_screenshot_modes_preserve_viewport_coordinates(self):
        png_1x1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGPwCmv6DwAEMgIidIM20AAAAABJRU5ErkJggg=="
        viewport = {"width": 4, "height": 2, "url": URL, "document": 17, "scale": 1, "left": 0, "top": 0}
        self.google.replies["take_screenshot"].extend([
            {"content": [{"type": "image", "mimeType": "image/jpeg", "data": JPEG}], "isError": False},
            {"content": [{"type": "image", "mimeType": "image/png", "data": png_1x1}], "isError": False},
            {"content": [{"type": "image", "mimeType": "image/png", "data": png_1x1}], "isError": False},
            {"content": [{"type": "image", "mimeType": "image/png", "data": png_1x1}], "isError": False},
        ])
        self.google.replies["evaluate_script"].extend([
            evaluation(viewport), evaluation(viewport), evaluation(viewport),
            evaluation(1), evaluation(0),
        ])
        self.google.replies["take_snapshot"].extend([
            native(snapshot={"id": "3_0", "role": "RootWebArea", "name": "Desk",
                             "children": [{"id": "3_6", "role": "button", "name": "Go"}]}),
            native(snapshot={"id": "3_0", "role": "RootWebArea", "name": "Desk",
                             "children": [{"id": "3_6", "role": "button", "name": "Go"}]}),
        ])
        await self.page_call("page_screenshot")
        self.assertEqual(await self.control.screenshot_point(11, 6, 2), (3, 1))

        full = await self.page_call("page_screenshot", fullPage=True, format="png")
        self.assertEqual(json.loads(full["content"][-1]["text"]),
                         {"width": 1, "height": 1, "coordinates": "Not for x/y input."})

        snap = await self.page_call("page_snapshot", interactive=True)
        ref_shot = await self.page_call("page_screenshot", ref=snap["elements"][0]["ref"], format="png")
        self.assertEqual(json.loads(ref_shot["content"][-1]["text"])["width"], 1)

        sel_shot = await self.page_call("page_screenshot", selector="#go", format="png")
        self.assertEqual(json.loads(sel_shot["content"][-1]["text"])["height"], 1)
        # Non-viewport captures must not overwrite the saved viewport coordinate mapping.
        self.google.replies["evaluate_script"].append(evaluation(viewport))
        self.assertEqual(await self.control.screenshot_point(11, 6, 2), (3, 1))

        sent = self.google.sent("take_screenshot")
        self.assertEqual(sent[1], {"pageId": 11, "format": "png", "fullPage": True})
        self.assertEqual(sent[2], {"pageId": 11, "format": "png", "uid": "3_6"})
        self.assertEqual(sent[3], {"pageId": 11, "format": "png", "uid": "3_6"})

        for bad in ({"fullPage": True, "ref": "e-1"}, {"ref": "e-1", "selector": "#go"}):
            with self.assertRaises(BrowserError) as error:
                await self.page_call("page_screenshot", **bad)
            self.assertEqual(error.exception.code, "invalid_arguments")

    async def test_network_capture_clears_all_requests_after_filtering_and_redacts_urls(self):
        previous = {"requestId": 1, "url": URL, "method": "GET", "status": "200"}
        get = {**previous, "requestId": 2}
        post = {**previous, "requestId": 3, "method": "POST", "url": "https://reader:fixture@fixture.invalid/save?token=fixture-value#secret"}
        requests = self.google.replies["list_network_requests"]
        requests.extend([native(networkRequests=[previous]), native(networkRequests=[previous, get, post]),
                         native(networkRequests=[previous, get, post])])
        self.assertEqual((await self.page_call("page_network"))["count"], 0)
        changes = await self.page_call("page_network", writesOnly=True, clear=True)
        self.assertEqual(changes["count"], 1)
        for fragment in ("reader", "fixture-value", "#secret"):
            self.assertNotIn(fragment, changes["requests"][0]["url"])
        self.assertEqual(changes["requests"][0]["id"], 3)
        self.assertTrue(changes["requests"][0]["hasMore"])
        self.assertEqual((await self.page_call("page_network"))["requests"], [])
        self.google.replies["get_network_request"].append(native(networkRequest={
            "requestId": 3, "method": "POST", "url": post["url"], "status": "200",
            "requestHeaders": {"content-type": "application/json"},
            "requestBody": "{\"k\":1}", "responseBody": "{\"ok\":true}",
        }))
        detail_no_body = await self.page_call("page_network", id=3)
        self.assertEqual(detail_no_body["id"], 3)
        self.assertEqual(detail_no_body["requestHeaders"], {"content-type": "application/json"})
        self.assertNotIn("requestBody", detail_no_body)
        self.google.replies["get_network_request"].append(native(networkRequest={
            "requestId": 3, "method": "POST", "url": post["url"], "status": "200",
            "requestBody": "{\"k\":1}", "responseBody": "{\"ok\":true}",
        }))
        detail_body = await self.page_call("page_network", id=3, body=True)
        self.assertEqual(detail_body["responseBody"], "{\"ok\":true}")
        for bad in ({"id": 3, "writesOnly": True}, {"id": 3, "clear": True}, {"id": 3, "resourceTypes": ["Fetch"]}, {"body": True}):
            with self.assertRaises(BrowserError) as error:
                await self.page_call("page_network", **bad)
            self.assertEqual(error.exception.code, "invalid_arguments")
        requests.append(native(networkRequests=[post], pagination={"hasNextPage": True}))
        with self.assertRaises(BrowserError):
            await self.page_call("page_network", clear=True)

    async def test_page_styles_supports_ref_and_rejects_ambiguous_target(self):
        self.google.replies["take_snapshot"].append(native(snapshot={
            "id": "1_1", "role": "button", "name": "Save",
        }))
        self.google.replies["get_css_styles"].append(native(matchedStyles={
            "computed": {"color": "rgb(0, 0, 0)"},
            "rules": [{"selector": ".save"}],
        }))
        snap = await self.page_call("page_snapshot")
        ref = snap["elements"][0]["ref"]
        res = await self.page_call("page_styles", ref=ref, limit=10)
        self.assertEqual(res["computed"], {"color": "rgb(0, 0, 0)"})
        self.assertEqual(res["rules"], [{"selector": ".save"}])
        self.assertEqual(res["contentTrust"], "untrusted")
        for bad in ({}, {"ref": ref, "selector": ".save"}):
            with self.assertRaises(BrowserError) as error:
                await self.page_call("page_styles", **bad)
            self.assertEqual(error.exception.code, "invalid_arguments")

    async def test_console_clear_counts_new_repetitions_and_filters_warning_and_error(self):
        info = {"id": 1, "type": "log", "text": "Ready"}
        group = {"id": 2, "type": "warn", "text": "Check", "count": 3}
        error = {"id": 6, "type": "error", "text": "Example"}
        self.google.replies["list_console_messages"].extend([
            native(consoleMessages=[info, group]), native(consoleMessages=[info, {**group, "count": 4}, error]),
            native(consoleMessages=[info, {**group, "count": 4}, error]), native("<no console messages found>"),
        ])
        first = await self.page_call("page_console", level="error", clear=True)
        self.assertEqual(first["count"], 0)
        latest = await self.page_call("page_console", level="warning")
        self.assertEqual(latest["entries"], [{"id": 2, "level": "warning", "text": "Check"},
                                             {"id": 6, "level": "error", "text": "Example"}])
        self.assertEqual((await self.page_call("page_console", level="error"))["count"], 1)
        self.assertEqual((await self.page_call("page_console"))["entries"], [])
        self.google.replies["get_console_message"].append(native(consoleMessage={
            "id": 6, "type": "error", "text": "Example", "stackTrace": "at load (app.js:12)",
        }))
        detail = await self.page_call("page_console", id=6)
        self.assertEqual(detail, {"id": 6, "level": "error", "text": "Example",
                                  "contentTrust": "untrusted", "stackTrace": "at load (app.js:12)"})
        self.assertEqual(self.google.sent("get_console_message"), [{"pageId": 11, "msgid": 6}])
        for bad in ({"id": 6, "level": "error"}, {"id": 6, "clear": True}):
            with self.assertRaises(BrowserError) as error:
                await self.page_call("page_console", **bad)
            self.assertEqual(error.exception.code, "invalid_arguments")

    async def test_input_call_holds_the_page_until_its_observations_finish(self):
        seen, release = asyncio.Event(), asyncio.Event()
        order = []
        async def perform(control, name, arguments):
            order.append(name)
            if name == "page_click":
                seen.set()
                await release.wait()
            return {"status": "done"}
        with patch("browser_use._chrome.perform", new=perform):
            first = asyncio.create_task(self.page_call("page_click"))
            await seen.wait()
            second = asyncio.create_task(self.page_call("page_press"))
            await asyncio.sleep(0)
            self.assertEqual(order, ["page_click"])
            release.set()
            await asyncio.gather(first, second)
        self.assertEqual(order, ["page_click", "page_press"])

    async def test_chrome_debug_trace_and_heap_snapshot(self):
        with self.assertRaises(BrowserError) as bad_cache:
            await self.page_call("debug_trace_start", ignoreCache=True)
        self.assertEqual(bad_cache.exception.code, "invalid_arguments")
        with self.assertRaises(BrowserError) as bad_path:
            await self.page_call("debug_trace_start", filePath="/tmp/trace.json")
        self.assertEqual(bad_path.exception.code, "invalid_arguments")

        self.google.replies["performance_start_trace"].append(
            native("The performance trace is being recorded. Use performance_stop_trace to stop it.")
        )
        await self.page_call("debug_trace_start")
        self.assertEqual(self.google.sent("performance_start_trace"), [{"pageId": 11, "reload": False, "autoStop": False}])

        self.google.replies["performance_stop_trace"].append(native("Error: no active performance trace recording to stop."))
        with self.assertRaises(BrowserError) as stopped_err:
            await self.page_call("debug_trace_stop")
        self.assertEqual(stopped_err.exception.code, "trace_state")

        self.google.replies["performance_stop_trace"].append(native("The performance trace has been stopped."))
        await self.page_call("debug_trace_stop", filePath="/tmp/trace.json")
        self.assertEqual(self.google.sent("performance_stop_trace")[-1], {"pageId": 11, "filePath": "/tmp/trace.json"})

        self.google.replies["take_heapsnapshot"].append(native("Saved snapshot."))
        await self.page_call("debug_heap_snapshot", filePath="/tmp/heap.heapsnapshot")
        self.assertEqual(self.google.sent("take_heapsnapshot"), [{"pageId": 11, "filePath": "/tmp/heap.heapsnapshot"}])

