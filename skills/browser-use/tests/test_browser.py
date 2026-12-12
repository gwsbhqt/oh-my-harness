import asyncio
import json
import pickle
import sys
from unittest.mock import AsyncMock

import pytest

import browser_use
from browser_use import Browser, BrowserError
from browser_use.browser import _normalize_ref_args
from browser_use.protocol import checked_reply, mcp_result, native_value, validate


class _SlottedBrowserError(BrowserError):
    __slots__ = ("receipt",)

    def __init__(self, receipt):
        super().__init__("fixture_failure", "partial result", outcome="unknown", data=receipt)
        self.receipt = receipt


def test_saved_errors_keep_original_type_args_state_and_shared_receipt():
    actual = BrowserError("invalid_arguments", "bad target")
    receipt = {"events": []}
    actual.extra = receipt
    detail = _SlottedBrowserError(receipt)
    detail.args = ("custom message", 7)
    actual.add_note("fixture note")

    restored, restored_detail, shared = pickle.loads(pickle.dumps((actual, detail, receipt)))
    assert type(restored) is BrowserError
    assert restored.args == actual.args
    assert str(restored) == str(actual)
    assert restored.as_dict() == {"code": "invalid_arguments", "message": str(actual), "outcome": "not_sent"}
    assert restored.__notes__ == actual.__notes__
    assert restored.extra is shared
    assert type(restored_detail) is _SlottedBrowserError
    assert restored_detail.args == detail.args
    assert restored_detail.outcome == "unknown"
    assert restored_detail.receipt is restored_detail.data is shared


def test_browser_shorthand_creates_independent_cra_sessions():
    async def check():
        async with browser_use.cra as first, browser_use.cra as second:
            assert first is not second
            assert type(first) is type(second) is Browser
            assert first.capabilities() == second.capabilities() == {"browser": "cra", "tools": [], "files": ["compare_screenshots"]}
            await second.aclose()
            with pytest.raises(BrowserError) as closed:
                await second.tabs_list()
            assert closed.value.code == "session_closed"

    asyncio.run(check())


def test_shorthand_names_and_positional_args_reject_chrome():
    assert set(browser_use.__all__) == {"Browser", "BrowserError", "cra"}
    assert "cra" in dir(browser_use)
    assert "chrome" not in dir(browser_use)
    with pytest.raises(AttributeError):
        getattr(browser_use, "chrome")
    with pytest.raises(TypeError):
        Browser("chrome")


def test_offline_file_tool_validates_before_connecting():
    browser = Browser()
    with pytest.raises(BrowserError, match="compare_screenshots") as failure:
        asyncio.run(browser.compare_screenshots(baseline="", current="b.png"))
    assert failure.value.outcome == "not_sent"
    assert browser._cra_client is None
    assert [t["name"] for t in browser.tools()] == ["compare_screenshots"]


def test_cra_discovers_live_tools_list_caches_and_validates(tmp_path):
    journal = tmp_path / "cra.jsonl"
    server = """
import json, sys
journal = open(sys.argv[1], "a", encoding="utf-8")
calls = 0
for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    rid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"serverInfo": {"name": "cra", "version": "9.9.9"}, "protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}}}), flush=True)
    elif method == "tools/list":
        journal.write(json.dumps({"method": "tools/list"}) + chr(10))
        journal.flush()
        tools = [
            {"name": "tabs_list", "description": "List tabs", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
            {"name": "page_click", "inputSchema": {"type": "object", "required": ["tabId"], "properties": {"tabId": {"type": "string"}, "ref": {"type": "string"}, "delayMs": {"type": "integer", "minimum": 0}}, "additionalProperties": False}},
            {"name": "page_evaluate", "inputSchema": {"type": "object", "required": ["tabId", "expression"], "properties": {"tabId": {"type": "string"}, "expression": {"type": "string"}}, "additionalProperties": False}},
            {"name": "brand_new_cra_tool", "description": "Brand new", "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}, "tag": {"type": ["string", "null"]}}, "additionalProperties": False}},
        ]
        if calls >= 3:
            tools.append({"name": "second_new_tool", "inputSchema": {"type": "object", "properties": {"x": {"type": "integer"}}, "additionalProperties": False}})
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}), flush=True)
    elif method == "tools/call":
        calls += 1
        name = params["name"]
        args = params.get("arguments") or {}
        journal.write(json.dumps({"method": "tools/call", "name": name, "arguments": args}) + chr(10))
        journal.flush()
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": True, "tool": name, "args": args})}]}}), flush=True)
        if calls == 3:
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}), flush=True)
"""

    async def exercise():
        async with Browser(cra_command=[sys.executable, "-u", "-c", server, str(journal)]) as browser:
            assert [t["name"] for t in browser.tools()] == ["compare_screenshots"]
            assert browser.capabilities() == {"browser": "cra", "tools": [], "files": ["compare_screenshots"]}

            first = await browser.call("brand_new_cra_tool", query="hello", tag=None)
            assert first == {"ok": True, "tool": "brand_new_cra_tool", "args": {"query": "hello", "tag": None}}
            clicked = await browser.page_click(tabId="t1", ref=12, delayMs=25)
            assert clicked == {"ok": True, "tool": "page_click", "args": {"tabId": "t1", "ref": "12", "delayMs": 25}}
            via_attr = await browser.brand_new_cra_tool(query="attr")
            assert via_attr["args"] == {"query": "attr"}

            assert hasattr(browser, "brand_new_cra_tool")
            assert "brand_new_cra_tool" in dir(browser)
            assert not hasattr(browser, "page_pdf")
            caps = browser.capabilities()
            assert caps["tools"] == ["brand_new_cra_tool", "page_click", "page_evaluate", "tabs_list"]
            live_names = [t["name"] for t in browser.tools()]
            assert "brand_new_cra_tool" in live_names and "compare_screenshots" in live_names
            assert "page_pdf" not in live_names

            with pytest.raises(AttributeError, match="Did you mean:.*page_evaluate"):
                getattr(browser, "page_eval")
            with pytest.raises(BrowserError, match="Did you mean:.*page_evaluate") as suggestion_err:
                await browser.call("page_eval")
            assert suggestion_err.value.code == "unknown_tool" and suggestion_err.value.outcome == "not_sent"

            for call_coro in (
                browser.page_click(tabId="t1", delayMs=-1),
                browser.brand_new_cra_tool(query="bad", bogus=True),
                browser.call("page_pdf", tabId="t1"),
            ):
                with pytest.raises(BrowserError) as failure:
                    await call_coro
                assert failure.value.outcome == "not_sent"

            await browser.brand_new_cra_tool(query="refresh")
            second = await browser.call("second_new_tool", x=7)
            assert second == {"ok": True, "tool": "second_new_tool", "args": {"x": 7}}
            assert hasattr(browser, "second_new_tool")

    asyncio.run(exercise())
    entries = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [e["method"] for e in entries].count("tools/list") == 2
    assert [e["name"] for e in entries if e["method"] == "tools/call"] == [
        "brand_new_cra_tool", "page_click", "brand_new_cra_tool", "brand_new_cra_tool", "second_new_tool",
    ]


def test_validate_supports_nullable_and_composite_live_schemas():
    nullable = {"type": ["string", "null"], "minLength": 2}
    validate(None, nullable, "field")
    validate("ok", nullable, "field")
    with pytest.raises(BrowserError, match="expects string or null"):
        validate(123, nullable, "field")

    composite = {
        "type": "object",
        "oneOf": [{"required": ["ref"]}, {"required": ["selector"]}],
        "additionalProperties": False,
    }
    validate({"ref": "e1"}, composite, "composite")
    validate({"x": [1, "a"]}, {"type": "object", "properties": {"x": {"type": "array", "items": True}}}, "loose")


def test_normalize_ref_args_coerces_integers_not_booleans():
    assert _normalize_ref_args({"ref": 12, "sourceRef": 3, "targetRef": 4}) == {
        "ref": "12", "sourceRef": "3", "targetRef": "4",
    }
    assert _normalize_ref_args({"ref": True}) == {"ref": True}


def test_entrypoint_tools_and_server_version(monkeypatch, capsys):
    from browser_use import entrypoint

    fake_tools = [{"name": "tabs_list", "description": "List", "inputSchema": {"type": "object"}},
                  {"name": "compare_screenshots", "description": "Diff", "inputSchema": {"type": "object"}}]

    async def fake_list_tools(self):
        return fake_tools

    monkeypatch.setattr(Browser, "list_tools", fake_list_tools)
    monkeypatch.setattr(Browser, "aclose", AsyncMock())
    assert entrypoint.main(["tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed == fake_tools

    async def check_mcp():
        async with Browser() as browser:
            lines = iter([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}).encode() + b"\n",
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode() + b"\n",
                b"",
            ])
            monkeypatch.setattr(entrypoint.sys.stdin.buffer, "readline", lambda: next(lines, b""))
            await entrypoint.serve(browser, mcp=True)
        out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert out[0]["result"]["serverInfo"]["version"] == entrypoint._server_version()
        assert out[1]["result"]["tools"] == fake_tools

    asyncio.run(check_mcp())


def test_events_and_multimodal_cra_receipts_are_preserved():
    result = {"content": [{"type": "image", "mimeType": "image/png", "data": "AA=="},
                          {"type": "text", "text": "viewport"}]}
    assert native_value("page_screenshot", result) is result
    assert mcp_result(result) is result
    assert native_value("tabs_list", mcp_result([{"id": "example"}])) == [{"id": "example"}]
    with pytest.raises(BrowserError) as error:
        checked_reply("page_click", {"content": [{"type": "text", "text": "Input may be partial"}], "isError": True})
    assert error.value.outcome == "unknown"


def test_same_tab_input_cannot_interleave_in_a_session():
    async def run():
        browser = Browser()
        browser._cra_tools = {
            "page_click": {"description": "", "inputSchema": {"type": "object", "properties": {"tabId": {"type": "string"}, "ref": {"type": "string"}}}},
            "page_read": {"description": "", "inputSchema": {"type": "object", "properties": {"tabId": {"type": "string"}}}},
            "tabs_list": {"description": "", "inputSchema": {"type": "object", "properties": {}}},
        }
        browser._cra_tools_epoch = 0
        browser._cra_client = type("C", (), {"tools_epoch": 0, "aclose": AsyncMock()})()
        entered, resume = asyncio.Event(), asyncio.Event()
        log = []

        async def action(name, args):
            log.append(name)
            if name == "page_click":
                entered.set()
                await resume.wait()

        browser._cra = action
        first = asyncio.create_task(browser.page_click(tabId="work", ref="one"))
        await entered.wait()
        second = asyncio.create_task(browser.page_read(tabId="work"))
        await asyncio.sleep(0)
        assert log == ["page_click"]
        resume.set()
        await asyncio.gather(first, second)
        assert log == ["page_click", "page_read"]
        await browser.aclose()
        with pytest.raises(BrowserError, match="closed"):
            await browser.tabs_list()

    asyncio.run(run())
