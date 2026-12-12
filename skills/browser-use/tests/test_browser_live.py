"""Live acceptance against a dedicated Cra profile and a synthetic loopback site.

Set BROWSER_USE_LIVE_CRA to an official Cra executable; leaving it unset skips
these tests. From the skill root:

    PYTHONPATH=src python -m unittest discover -s tests -p test_browser_live.py -v
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import AsyncExitStack, contextmanager
import errno
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.parse import urlsplit


HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Parcel lookup</title>
<style>
button { width: 90px; }
form button { box-sizing: border-box; width: __WIDTH__px; height: 36px; }
body { position: relative; min-height: 1650px; }
body::after { content: ''; position: absolute; left: 0; bottom: 0; width: 60px; height: 30px; background: #257; }
body.received::after { background: #fd3; }
</style>
<h1>Parcel lookup</h1><p>Desk __DESK__</p>
<form><label>Parcel name <input name="parcel" autocomplete="off"></label>
<button>Look up</button></form><output aria-live="polite"></output>
<button id="samples">Load samples</button><output id="sample-result"></output>
<script>
let sampleCount = 0;
document.querySelector('#samples').onclick = async function loadSamples() {
  const sequence = ++sampleCount;
  const reply = await fetch('/fixture/items');
  const data = await reply.json();
  const result = reply.ok ? (data.items.join(',') || 'empty') : `HTTP ${reply.status}`;
  document.querySelector('#sample-result').textContent = `Sample ${sequence}: ${result}`;
  if (!reply.ok) console.error('Sample lookup failed', reply.status);
};
const form = document.querySelector('form');
form.addEventListener('submit', async event => {
  event.preventDefault();
  const parcel = form.elements.parcel.value;
  const reply = await fetch('/lookup/' + encodeURIComponent(parcel), {
    method: 'POST', body: '__DESK__'
  });
  const receipt = await reply.text();
  window.fixtureReceipt = receipt;
  document.querySelector('output').textContent = receipt;
  console.info(receipt);
  document.body.classList.add('received');
  performance.mark(receipt);
  const oldButton = form.querySelector('button');
  oldButton.replaceWith(oldButton.cloneNode(true));
});
</script></html>"""


LAYOUT = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<style>button { box-sizing: border-box; width: WIDTHpx; height: 30px; }</style>
<button id="probe">Sample</button><div id="widget"></div><output></output>
<script>
const root = document.querySelector('#widget').attachShadow({mode:'open'});
root.innerHTML = '<style>button { box-sizing: border-box; width: SHADOWpx; height: 30px; }</style><button id="probe">Sample</button>';
</script>FRAME"""


@contextmanager
def parcel_site():
    desks = []
    submissions = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/layout", "/panel"):
                inner = self.path == "/panel"
                frame = "" if inner else """<iframe id="panel" title="Panel" src="/panel"
                    onload="document.querySelector('output').textContent='Panel ready'"></iframe>"""
                page = LAYOUT.replace("WIDTH", "90" if inner else "60").replace("SHADOW", "150" if inner else "120")
                self.reply(page.replace("FRAME", frame).encode(), "text/html")
                return
            if self.path == "/fixture/items":
                self.reply(b'{"items":["original"]}', "application/json")
                return
            if self.path != "/parcels":
                self.send_error(404)
                return
            with lock:
                desk = str(len(desks) + 1)
                desks.append(desk)
            page = HTML.replace("__DESK__", desk).replace("__WIDTH__", str(120 + int(desk)))
            self.reply(page.encode(), "text/html")

        def do_POST(self):
            match = re.fullmatch(r"/lookup/([a-z-]+)", self.path)
            if not match:
                self.send_error(400)
                return
            desk = self.rfile.read(int(self.headers["Content-Length"])).decode()
            parcel = match[1]
            with lock:
                submissions.append((desk, parcel))
            self.reply(f"Receipt {parcel} at desk {desk}".encode(), "text/plain")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/parcels", submissions
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def dedicated_cra(executable, directory):
    profile = directory / "profile"
    profile.mkdir()
    env = os.environ.copy()
    command_file = directory / "commands"
    native_socket = profile / "mcp.sock"
    settings = {"hasSeenImportPrompt": True, "toolbarDefaultMigrated": True}
    (profile / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    command_file.touch()
    env.update(CRA_DATA_DIR=str(profile), CRA_TEST_BACKGROUND="1",
               CRA_COMMAND_FILE=str(command_file), CRA_AGENT_CONFIG_HOME=str(directory))
    args = [executable, "--no-first-run", "--no-default-browser-check", "--use-mock-keychain",
            "-mcpEnabled", "YES", "-mcpApprovesAgents", "YES", "-mcpAllowsScripts", "YES"]
    cra_command = [executable, "--mcp", str(native_socket)]

    with (directory / "startup.log").open("wb") as log:
        process = subprocess.Popen(args, env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"cra exited during startup ({process.returncode})")
                if native_socket.is_socket():
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("cra did not expose its MCP socket")
            yield cra_command
        finally:
            if process.poll() is None:
                with command_file.open("a", encoding="utf-8") as stream:
                    stream.write("cra://debug?quit=1\n")
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise RuntimeError("cra required a forced shutdown")


class LiveAcceptance(unittest.TestCase):
    def test_cra(self):
        executable = os.environ.get("BROWSER_USE_LIVE_CRA")
        if not executable:
            self.skipTest("Set BROWSER_USE_LIVE_CRA to run Cra with a temporary profile")
        with tempfile.TemporaryDirectory(prefix="bu-live-", dir="/tmp") as tmp:
            directory = Path(tmp)
            with dedicated_cra(executable, directory) as cra_argv:
                with parcel_site() as (url, submissions):
                    asyncio.run(self.check_session(cra_argv, directory, url, submissions))
            self.assertFalse((directory / "profile" / "mcp.sock").exists())

    async def element_ref(self, browser, tab, role, name):
        snapshot = await browser.page_snapshot(tabId=tab)
        self.assertFalse(snapshot["truncated"])
        matches = [e["ref"] for e in snapshot["elements"]
                   if e.get("role") == role and e.get("name") == name]
        self.assertEqual(len(matches), 1, (role, name, matches))
        return matches[0]

    async def check_test_responses(self, browser, first, second, url):
        api = url.removesuffix("/parcels") + "/fixture/items"

        async def load(tab, expected):
            button = await self.element_ref(browser, tab, "button", "Load samples")
            await browser.page_click(tabId=tab, ref=button)
            await browser.page_wait(tabId=tab, text=expected)

        for status, body, expected in [(200, {"items": []}, "Sample 1: empty"),
                                       (500, {"error": "fixture"}, "Sample 3: HTTP 500")]:
            await browser.page_mock(tabId=first, action="set", url=api, status=status, body=json.dumps(body))
            try:
                await load(first, expected)
                listed = await browser.page_mock(tabId=first, action="list")
                self.assertTrue(listed["mocks"])
                if status == 200:
                    await load(second, "Sample 1: original")
            finally:
                await browser.page_mock(tabId=first, action="clear", url=api)
            if status == 200:
                await load(first, "Sample 2: original")
        await load(first, "Sample 4: original")
        errors = await browser.page_console(tabId=first, level="error")
        error = next(m for m in errors["entries"] if "Sample lookup failed" in m["text"])
        detail = await browser.page_console(tabId=first, id=error["id"])
        self.assertIn("loadSamples", str(detail))

        localhost_url = url.replace("127.0.0.1", "localhost")
        temporary = (await browser.tab_open(url=localhost_url))["tabId"]
        try:
            await browser.page_wait(tabId=temporary, text="Parcel lookup")
            localhost_api = localhost_url.removesuffix("/parcels") + "/fixture/items"
            await browser.page_mock(tabId=temporary, action="set", url=localhost_api, status=200, body=json.dumps({"items": []}))
            await load(temporary, "Sample 1: empty")
            await browser.page_navigate(tabId=temporary, url=url)
            await browser.page_wait(tabId=temporary, text="Parcel lookup")
            await browser.page_mock(tabId=temporary, action="clear")
            await load(temporary, "Sample 1: original")
        finally:
            await browser.tab_close(tabId=temporary)

    async def check_layout(self, browser, url, sibling, directory):
        tab = (await browser.tab_open(url=url.removesuffix("/parcels") + "/layout"))["tabId"]
        frame = {"kind": "frame", "selector": "#panel"}
        shadow = {"kind": "shadow", "selector": "#widget"}

        async def viewport(page):
            reply = await browser.page_evaluate(tabId=page, expression="[innerWidth, innerHeight, devicePixelRatio]")
            return reply["result"]["value"]

        try:
            original, other = await viewport(tab), await viewport(sibling)
            await browser.page_viewport(tabId=tab, width=390, height=844, deviceScaleFactor=2, mobile=True)
            self.assertEqual(await viewport(tab), [390, 844, 2])
            image = await browser.page_screenshot(tabId=tab, fullPage=True, format="png", nativeResolution=True)
            data, = [b["data"] for b in image["content"] if b.get("type") == "image"]
            width, _ = struct.unpack(">II", base64.b64decode(data, validate=True)[16:24])
            self.assertEqual(width, 780)
            self.assertEqual(await viewport(sibling), other)
            await browser.page_wait(tabId=tab, text="Panel ready")
            styles = await browser.page_styles(tabId=tab, selector="#probe", box=True)
            self.assertIn("box", styles)
            await browser.page_viewport(tabId=tab, reset=True)
            self.assertEqual(await viewport(tab), original)
        finally:
            await browser.tab_close(tabId=tab)

    async def check_session(self, cra_argv, directory, url, submissions):
        from browser_use import Browser, BrowserError

        async with Browser(cra_command=cra_argv) as browser:
            before = {t["id"] for t in await browser.tabs_list()}
            tabs = []
            desks = {}
            parcels = ("amber-fox", "violet-hare")
            receipts = {}
            async with AsyncExitStack() as owned:
                for parcel in parcels:
                    tab = (await browser.tab_open(url=url))["tabId"]
                    owned.push_async_callback(browser.tab_close, tabId=tab)
                    self.assertNotIn(tab, before | set(tabs))
                    tabs.append(tab)
                    await browser.page_wait(tabId=tab, text="Parcel lookup")
                    page = await browser.page_read(tabId=tab)
                    desk = re.search(r"\bDesk (\d+)\b", page["text"])
                    self.assertIsNotNone(desk, page["text"])
                    desks[tab] = desk[1]
                    receipts[tab] = f"Receipt {parcel} at desk {desk[1]}"
                self.assertNotEqual(desks[tabs[0]], desks[tabs[1]])
                rows = {t["id"]: t for t in await browser.tabs_list()}
                self.assertEqual([rows[t]["url"] for t in tabs], [url, url])
                self.assertEqual([rows[t]["title"] for t in tabs], ["Parcel lookup"] * 2)

                for tab, parcel in zip(tabs, parcels):
                    box = await self.element_ref(browser, tab, "textbox", "Parcel name")
                    await browser.page_network(tabId=tab)
                    await browser.page_console(tabId=tab)
                    expected_width = 120 + int(desks[tab])
                    styles = await browser.page_styles(tabId=tab, selector="form button")
                    rules = styles["rules"]
                    widths = {(rule.get("line"), decl["value"], bool(decl.get("overridden")))
                              for rule in rules if rule.get("source") == "inline <style>"
                              for decl in rule["declarations"] if decl["name"] == "width"}
                    self.assertEqual(widths, {(4, "90px", True),
                                              (5, f"{expected_width}px", False)})
                    image = await browser.page_screenshot(tabId=tab, selector="form button", format="png")
                    blocks = [b for b in image["content"] if b.get("type") == "image"]
                    self.assertEqual(len(blocks), 1)
                    self.assertEqual(blocks[0]["mimeType"], "image/png")
                    png = base64.b64decode(blocks[0]["data"], validate=True)
                    self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                    width, height = struct.unpack(">II", png[16:24])
                    self.assertGreater(height, 0)
                    self.assertAlmostEqual(width / height, expected_width / 36, places=2)
                    await browser.page_fill(tabId=tab, ref=box, text=parcel)

                first, second = tabs
                await self.check_layout(browser, url, second, directory)
                await self.check_test_responses(browser, first, second, url)
                button = await self.element_ref(browser, first, "button", "Look up")
                await browser.page_click(tabId=first, ref=button)
                await browser.page_wait(tabId=first, text=receipts[first])

                # A successful lookup replaced the button with an identical new node.
                with self.assertRaises(BrowserError):
                    await browser.page_click(tabId=first, ref=button)
                fresh = await self.element_ref(browser, first, "button", "Look up")
                self.assertNotEqual(fresh, button)
                second_button = await self.element_ref(browser, second, "button", "Look up")
                await browser.page_click(tabId=second, ref=second_button)
                await browser.page_wait(tabId=second, text=receipts[second])

                for index, tab in enumerate(tabs):
                    receipt, other = receipts[tab], receipts[tabs[1 - index]]
                    text = (await browser.page_read(tabId=tab))["text"]
                    self.assertIn(receipt, text)
                    self.assertNotIn(other, text)
                    log = await browser.page_console(tabId=tab)
                    messages = [m["text"] for m in log["entries"]]
                    self.assertIn(receipt, messages)
                    self.assertNotIn(other, messages)
                    msgid = next(m["id"] for m in log["entries"] if m["text"] == receipt)
                    message = await browser.page_console(tabId=tab, id=msgid)
                    self.assertEqual(message["text"], receipt)
                    network = await browser.page_network(tabId=tab)
                    queries = [r for r in network["requests"] if r["method"] == "POST"]
                    expected_url = url.removesuffix("/parcels") + "/lookup/" + parcels[index]
                    self.assertEqual([r["url"] for r in queries], [expected_url])
                    self.assertEqual(queries[0]["status"], "200")
                    detail = await browser.page_network(tabId=tab, id=queries[0]["id"], body=True)
                    self.assertEqual(detail["url"], expected_url)
                    self.assertEqual(detail["requestBody"], desks[tab])
                    self.assertEqual(detail["responseBody"], receipt)


                self.assertCountEqual(submissions, [(desks[t], p) for t, p in zip(tabs, parcels)])

            after = {t["id"] for t in await browser.tabs_list()}
            self.assertTrue(before <= after)
            self.assertTrue(set(tabs).isdisjoint(after))

        with self.assertRaises(BrowserError) as closed:
            await browser.tabs_list()
        self.assertEqual(closed.exception.code, "session_closed")


if __name__ == "__main__":
    unittest.main()
