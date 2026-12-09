import asyncio
import json
import pickle
from unittest.mock import AsyncMock

import pytest

import browser_use
from browser_use import Browser, BrowserError
from browser_use.protocol import CONTROL_SCHEMAS, checked_reply, mcp_result, native_value, validate


class _SlottedBrowserError(BrowserError):
    __slots__ = ("receipt",)

    def __init__(self, receipt):
        super().__init__("fixture_failure", "partial result", outcome="unknown", data=receipt)
        self.receipt = receipt


def test_saved_errors_keep_original_type_args_state_and_shared_receipt():
    with pytest.raises(BrowserError) as raised:
        Browser("not-a-browser")
    actual = raised.value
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


@pytest.mark.parametrize("name", ["cra", "chrome"])
def test_browser_shorthand_creates_independent_sessions(name, monkeypatch):
    endpoint = "http://127.0.0.1:9222"
    monkeypatch.setenv(f"BROWSER_USE_{name.upper()}_ENDPOINT", endpoint)

    async def check():
        async with Browser(name) as explicit, getattr(browser_use, name) as first:
            async with getattr(browser_use, name) as second:
                assert first is not second
                assert type(first) is type(second) is Browser
                assert first.endpoint == second.endpoint == explicit.endpoint == endpoint
                assert first.capabilities() == second.capabilities() == explicit.capabilities()
            with pytest.raises(BrowserError) as closed:
                await second.tabs_list()
            assert closed.value.code == "session_closed"
            first._dispatch = AsyncMock(return_value=[])
            assert await first.tabs_list() == []
            first._dispatch.assert_awaited_once_with("tabs_list", {})

    asyncio.run(check())


def test_shorthand_names_are_discoverable_and_unknown_names_are_rejected():
    assert {"cra", "chrome"} <= set(dir(browser_use))
    assert {"cra", "chrome"} <= set(browser_use.__all__)
    with pytest.raises(AttributeError):
        getattr(browser_use, "unknown_browser")
    for unknown in ("unknown_browser", []):
        with pytest.raises(BrowserError) as invalid:
            Browser(unknown)
        assert invalid.value.code == "invalid_arguments"


def test_viewport_refuses_an_existing_tab_before_connecting():
    with pytest.raises(BrowserError) as failure:
        asyncio.run(Browser("cra").debug_viewport(tabId="existing", viewport="390x844x2,mobile,touch"))
    assert failure.value.code == "unsupported_target"


def test_two_browsers_offer_identical_control_and_debug_schemas():
    cra, chrome = Browser("cra"), Browser("chrome")
    assert Browser.tools() == cra.tools() == chrome.tools()
    assert len(CONTROL_SCHEMAS) == 35
    assert set(CONTROL_SCHEMAS) <= set(dir(cra))
    assert {"debug_trace_start", "debug_heap_snapshot"} <= set(dir(chrome))
    assert {"folder_create", "tabs_search"} <= set(chrome.capabilities()["unsupported"])
    assert {"folder_create", "tabs_search"} <= set(cra.capabilities()["control"])
    schema = next(tool for tool in cra.tools() if tool["name"] == "page_fill")
    assert set(schema["inputSchema"]["required"]) == {"tabId", "text"}


def test_cra_v0165_control_schemas_accept_new_options_and_reject_export():
    validate({"query": "docs", "limit": 20, "section": "pinned"}, CONTROL_SCHEMAS["tabs_search"], "tabs_search")
    validate({"url": "https://example.com/", "splitWith": "00000000-0000-0000-0000-000000000001"}, CONTROL_SCHEMAS["tab_open"], "tab_open")
    validate({"tabId": "a", "ref": "e-1"}, CONTROL_SCHEMAS["page_read"], "page_read")
    validate({"tabId": "a", "path": [{"x": 10, "y": 20}, {"x": 30, "y": 40}]}, CONTROL_SCHEMAS["page_drag"], "page_drag")
    validate({"tabId": "a", "fullPage": True, "format": "png"}, CONTROL_SCHEMAS["page_screenshot"], "page_screenshot")
    validate({"tabId": "a", "ref": "e-1", "format": "jpeg"}, CONTROL_SCHEMAS["page_screenshot"], "page_screenshot")
    validate({"tabId": "a", "selector": "#btn"}, CONTROL_SCHEMAS["page_screenshot"], "page_screenshot")
    validate({"tabId": "a", "id": 1}, CONTROL_SCHEMAS["page_console"], "page_console")
    with pytest.raises(BrowserError, match="Unknown option page_screenshot.export"):
        validate({"tabId": "a", "export": True}, CONTROL_SCHEMAS["page_screenshot"], "page_screenshot")
    with pytest.raises(BrowserError, match="outside the permitted range"):
        validate({"tabId": "a", "id": 0}, CONTROL_SCHEMAS["page_console"], "page_console")


def test_reject_invalid_arguments_before_opening_browser():
    chrome = Browser("chrome")
    chrome._dispatch = AsyncMock()
    for args in [{"tabId": 3}, {"tabId": "a", "extra": True}, {"tabId": "a", "clickCount": 4}]:
        with pytest.raises(BrowserError, match="page_click") as failure:
            asyncio.run(chrome.page_click(**args))
        assert failure.value.outcome == "not_sent"
    chrome._dispatch.assert_not_awaited()

    for target in ("chrome", "cra"):
        browser = Browser(target)
        browser._dispatch = AsyncMock()
        with pytest.raises(BrowserError, match="ignoreCache") as failure:
            asyncio.run(browser.debug_trace_start(tabId="a", ignoreCache="yes"))
        assert failure.value.outcome == "not_sent"
        with pytest.raises(BrowserError, match="compare_screenshots") as failure:
            asyncio.run(browser.compare_screenshots(baseline="", current="b.png"))
        assert failure.value.outcome == "not_sent"
        browser._dispatch.assert_not_awaited()


def test_cra_discovers_live_tools_list_caches_and_validates(tmp_path):
    import sys

    journal = tmp_path / "cra.jsonl"
    server = """
import json, sys
from pathlib import Path

journal = Path(sys.argv[1])
tools = [
    {"name": "tabs_list", "description": "Live tabs", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {
        "name": "page_click",
        "description": "Live click",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tabId": {"type": "string"},
                "ref": {"type": "string"},
                "delayMs": {"type": "integer", "minimum": 0},
            },
            "required": ["tabId"],
            "additionalProperties": False,
        },
    },
    {
        "name": "brand_new_cra_tool",
        "description": "Added in a newer Cra release",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "tag": {"type": ["string", "null"]},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]
changed = False
for line in sys.stdin:
    pkt = json.loads(line)
    method = pkt.get("method")
    rid = pkt.get("id")
    params = pkt.get("params", {})
    with journal.open("a") as fh:
        print(json.dumps({"method": method, "name": params.get("name"), "arguments": params.get("arguments")}), file=fh)
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"serverInfo": {"name": "cra", "version": "9.9.9"}, "protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}}}), flush=True)
    elif method == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}), flush=True)
    elif method == "tools/call":
        name = params["name"]
        args = params["arguments"]
        if name == "brand_new_cra_tool" and not changed and args["query"] == "refresh":
            changed = True
            tools.append({"name": "second_new_tool", "description": "Hot added", "inputSchema": {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}})
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": True, "tool": name, "args": args})}]}}), flush=True)
"""

    async def exercise():
        async with Browser("cra", cra_command=[sys.executable, "-u", "-c", server, str(journal)]) as browser:
            assert browser.tools() == Browser.tools()
            assert browser.capabilities()["control"] == sorted(CONTROL_SCHEMAS)
            assert not hasattr(browser, "brand_new_cra_tool")

            first = await browser.call("brand_new_cra_tool", query="hello", tag=None)
            assert first == {"ok": True, "tool": "brand_new_cra_tool", "args": {"query": "hello", "tag": None}}
            clicked = await browser.page_click(tabId="t1", ref="e1", delayMs=25)
            assert clicked == {"ok": True, "tool": "page_click", "args": {"tabId": "t1", "ref": "e1", "delayMs": 25}}
            via_attr = await browser.brand_new_cra_tool(query="attr")
            assert via_attr["args"] == {"query": "attr"}

            assert hasattr(browser, "brand_new_cra_tool")
            assert "brand_new_cra_tool" in dir(browser)
            assert not hasattr(browser, "page_pdf")
            caps = browser.capabilities()
            assert caps["control"] == ["brand_new_cra_tool", "page_click", "tabs_list"]
            assert "page_pdf" in caps["unsupported"]
            live_names = [t["name"] for t in browser.tools()]
            assert "brand_new_cra_tool" in live_names
            assert "page_pdf" not in live_names
            assert "debug_viewport" in live_names and "compare_screenshots" in live_names
            assert len(Browser.tools()) == len(CONTROL_SCHEMAS) + 9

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


def test_call_coerces_integer_refs_to_strings():
    from browser_use.browser import Browser, _normalize_ref_args

    assert _normalize_ref_args({"ref": 12, "sourceRef": 3, "targetRef": 4}) == {
        "ref": "12", "sourceRef": "3", "targetRef": "4",
    }
    assert _normalize_ref_args({"ref": True}) == {"ref": True}

    seen = []

    class FakeChrome:
        async def call(self, name, args):
            seen.append((name, args))
            return {"content": [{"type": "text", "text": "ok"}]}

        async def aclose(self):
            return None

    async def run():
        b = Browser("chrome")
        b._chrome = FakeChrome()
        await b.call("page_click", tabId="t1", ref=12)
        with pytest.raises(BrowserError, match="expects string"):
            await b.call("page_click", tabId="t1", ref=True)

    asyncio.run(run())
    assert seen == [("page_click", {"tabId": "t1", "ref": "12"})]


def test_entrypoint_tools_and_server_version(monkeypatch, capsys):
    from browser_use import entrypoint

    assert entrypoint.main(["--browser", "cra", "tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == len(Browser.tools())

    async def check_mcp():
        async with Browser("cra") as browser:
            lines = iter([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}).encode() + b"\n",
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode() + b"\n",
                b"",
            ])
            monkeypatch.setattr(entrypoint.sys.stdin.buffer, "readline", lambda: next(lines, b""))
            await entrypoint.serve(browser, mcp=True)
        out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert out[0]["result"]["serverInfo"]["version"] == entrypoint._server_version()
        assert len(out[1]["result"]["tools"]) == len(Browser.tools())

    asyncio.run(check_mcp())


def test_batch_binds_to_outer_tab_stops_and_preserves_first_result():
    browser = Browser("chrome")
    browser._chrome.call = AsyncMock(side_effect=[{"status": "completed"}, BrowserError("stale_ref", "stale")])
    steps = [{"tool":"page_click", "arguments":{"tabId":"other", "ref":"first"}},
             {"tool":"page_click", "arguments":{"ref":"gone"}}, {"tool":"page_read"}]
    with pytest.raises(BrowserError) as failure:
        asyncio.run(browser.page_batch(tabId="work", steps=steps))
    assert [call.args[1]["tabId"] for call in browser._chrome.call.await_args_list] == ["work", "work"]
    messages = [block["text"] for block in failure.value.data["content"]]
    assert "completed" in messages[0] and "stale" in messages[1] and "not run" in messages[2]


def test_events_and_multimodal_cra_receipts_are_preserved():
    result = {"content":[{"type":"image", "mimeType":"image/png", "data":"AA=="},
                         {"type":"text", "text":"viewport"}]}
    assert native_value("page_screenshot", result) is result
    assert mcp_result(result) is result
    assert native_value("tabs_list", mcp_result([{"id":"example"}])) == [{"id":"example"}]
    with pytest.raises(BrowserError) as error:
        checked_reply("page_click", {"content":[{"type":"text", "text":"Input may be partial"}], "isError":True})
    assert error.value.outcome == "unknown"


def test_same_tab_input_cannot_interleave_in_a_session():
    async def run():
        browser = Browser("cra")
        entered, resume = asyncio.Event(), asyncio.Event()
        log = []
        async def action(name, args):
            log.append(name)
            if name == "page_click":
                entered.set()
                await resume.wait()
        browser._dispatch = action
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


def test_dsh_uses_one_native_cra_call_and_retains_its_receipt(monkeypatch):
    import sys
    from types import SimpleNamespace

    click = AsyncMock(return_value=mcp_result({"status":"completed", "trustedEvents":{"click":1}}))
    native_tools = {"mcp__cra__page_click": click}
    monkeypatch.setitem(sys.modules, "dsh_kernel", SimpleNamespace(tools=native_tools))
    browser = Browser("cra")
    result = asyncio.run(browser.page_click(tabId="example-tab", ref="e1"))
    assert result["trustedEvents"]["click"] == 1
    click.assert_awaited_once_with({"tabId":"example-tab", "ref":"e1"})
    assert browser._cra_client is None and browser._google_client is None
    with pytest.raises(BrowserError) as failure:
        asyncio.run(browser.page_read(tabId="example-tab"))
    assert failure.value.outcome == "not_sent"


def test_dsh_discovers_new_tools_and_forwards_optional_params(monkeypatch):
    import sys
    from types import SimpleNamespace

    click = AsyncMock(return_value=mcp_result({"status": "completed"}))
    custom = AsyncMock(return_value=mcp_result({"items": ["a"]}))
    native_tools = {"mcp__cra__page_click": click, "mcp__cra__custom_dsh_tool": custom}
    monkeypatch.setitem(sys.modules, "dsh_kernel", SimpleNamespace(tools=native_tools))
    browser = Browser("cra")
    assert browser.capabilities()["control"] == ["custom_dsh_tool", "page_click"]
    assert "custom_dsh_tool" in dir(browser)
    assert "custom_dsh_tool" in {t["name"] for t in browser.tools()}
    assert asyncio.run(browser.page_click(tabId="t1", ref="e1", futureOpt="yes")) == {"status": "completed"}
    click.assert_awaited_once_with({"tabId": "t1", "ref": "e1", "futureOpt": "yes"})
    assert asyncio.run(browser.custom_dsh_tool(foo=123)) == {"items": ["a"]}
    custom.assert_awaited_once_with({"foo": 123})


def test_unknown_tool_suggestions():
    b = Browser("chrome")
    with pytest.raises(AttributeError, match="Did you mean:.*page_snapshot"):
        getattr(b, "page_text")
    with pytest.raises(AttributeError, match="Did you mean:.*page_evaluate"):
        getattr(b, "page_eval")
    with pytest.raises(BrowserError, match="Did you mean:.*page_evaluate"):
        asyncio.run(b.call("page_eval"))
