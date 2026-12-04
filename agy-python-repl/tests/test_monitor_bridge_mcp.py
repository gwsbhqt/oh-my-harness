"""Integration tests for App Bridge monitor ops, stdio MCP routing, hooks, and Panel UI."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from agy_python_repl import server as repl_server
from agy_python_repl.manager import KernelManager
from agy_python_repl.monitor import call_monitor_bridge_async, has_inbox
from agy_python_repl.session_routing import SERVER_NAME

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_PATH = ROOT / "sidecars" / "app-bridge" / "bridge.py"
PANEL_PATH = ROOT / "ui" / "panel.html"

CONV_A = "10000000-0000-4000-8000-0000000000aa"
CONV_B = "20000000-0000-4000-8000-0000000000bb"


def _load_bridge_module():
    spec = importlib.util.spec_from_file_location("app_bridge_monitor_test", BRIDGE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _MockLSState:
    def __init__(self) -> None:
        self.conversations: dict[str, dict] = {
            CONV_A: {
                "id": CONV_A,
                "annotations": {"title": "Conv A", "archived": False},
                "state": {"runState": "RUN_STATE_IDLE"},
            },
            CONV_B: {
                "id": CONV_B,
                "annotations": {"title": "Conv B", "archived": False},
                "state": {"runState": "RUN_STATE_RUNNING"},
            },
        }


def _start_mock_ls(state: _MockLSState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            del format, args

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            body = json.loads(raw)
            method = self.path.rsplit("/", 1)[-1]
            if method == "ListConversations":
                payload = {"conversations": list(state.conversations.values())}
                code = 200
            elif method == "GetConversation":
                cid = body.get("conversationId")
                conv = state.conversations.get(cid)
                if conv is None:
                    payload = {"message": "not found"}
                    code = 404
                else:
                    payload = conv
                    code = 200
            else:
                payload = {"message": f"unexpected method {method}"}
                code = 400
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address
    return srv, f"{host}:{port}"


def _write_stub_agentapi(bin_dir: Path, deliveries_path: Path) -> None:
    script = bin_dir / "agentapi"
    script.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path

args = sys.argv[1:]
if args and args[0] == "send-message":
    title = ""
    rest = []
    for item in args[1:]:
        if item.startswith("--title="):
            title = item[len("--title="):]
        elif item == "--":
            continue
        else:
            rest.append(item)
    cid, prompt = rest[0], rest[1]
    with Path({str(deliveries_path)!r}).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"conversation_id": cid, "title": title, "prompt": prompt}}) + "\\n")
    print(json.dumps({{"response": {{"sendMessage": {{"recipientId": cid, "content": prompt}}}}}}))
    sys.exit(0)
print(json.dumps({{"ok": True}}))
""",
        encoding="utf-8",
    )
    script.chmod(0o755)


async def _wait_until(predicate, *, timeout: float = 5.0, interval: float = 0.03):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        await asyncio.sleep(interval)
    raise AssertionError("Timed out waiting for condition")


class MonitorBridgeAndMCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        # Use /tmp so Unix domain sockets stay well below macOS sun_path limits.
        self._tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="agy-mon-")
        self.root = Path(self._tmp.name).resolve()
        self.data = self.root / "plugin-data"
        self.app_data = self.root / "app-data"
        self.ws_a = self.root / "ws-a"
        self.ws_b = self.root / "ws-b"
        self.ws_a.mkdir()
        self.ws_b.mkdir()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.deliveries = self.root / "deliveries.jsonl"
        _write_stub_agentapi(self.bin_dir, self.deliveries)
        self.sock_path = self.root / "bridge.sock"
        self.ls_state = _MockLSState()
        self.ls_server, self.ls_addr = _start_mock_ls(self.ls_state)
        self.hooks = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))["agy-python-repl-session"]

    def tearDown(self) -> None:
        self.ls_server.shutdown()
        self.ls_server.server_close()
        self._tmp.cleanup()

    def _bridge_env(self) -> dict[str, str]:
        return {
            "HOME": str(self.root),
            "PATH": f"{self.bin_dir}:{os.defpath}",
            "AGY_USE_SOCKET": str(self.sock_path),
            "AGY_MONITOR_DATA": str(self.data),
            "PLUGIN_DATA": str(self.data),
            "ANTIGRAVITY_APP_DATA_DIR": str(self.app_data),
            "ANTIGRAVITY_LS_ADDRESS": self.ls_addr,
            "ANTIGRAVITY_CSRF_TOKEN": "test-csrf",
        }

    def _read_deliveries(self) -> list[dict]:
        if not self.deliveries.is_file():
            return []
        return [
            json.loads(line)
            for line in self.deliveries.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _run_hook(self, event: str, payload: dict) -> dict:
        group = self.hooks[event][0]
        handler = group["hooks"][0] if "hooks" in group else group
        env = {
            **self._bridge_env(),
            "PATH": f"{Path(sys.executable).parent}:{self.bin_dir}:{os.defpath}",
        }
        res = subprocess.run(
            shlex.split(handler["command"]),
            cwd=ROOT,
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
            timeout=handler["timeout"],
            env=env,
        )
        return json.loads(res.stdout)

    async def _start_bridge(self):
        bridge_mod = _load_bridge_module()
        srv = bridge_mod.AppBridgeServer(self.sock_path)
        task = asyncio.create_task(srv.serve())
        await _wait_until(lambda: self.sock_path.exists() and self._socket_ready())
        return srv, task

    def _socket_ready(self) -> bool:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                s.connect(str(self.sock_path))
            return True
        except OSError:
            return False

    async def _stop_bridge(self, srv, task) -> None:
        if srv._stop_event is not None:
            srv._stop_event.set()
        await asyncio.wait_for(task, timeout=5.0)

    async def test_bridge_socket_monitor_ops_restart_resume_and_owner_check(self) -> None:
        bridge_env = self._bridge_env()
        with patch.dict(os.environ, bridge_env, clear=False):
            srv, task = await self._start_bridge()
            try:
                health = await call_monitor_bridge_async("health", socket_path=self.sock_path)
                self.assertTrue(health["ok"], health)
                self.assertTrue(health["monitor_available"])
                self.assertEqual(health["monitors_active"], 0)
                self.assertEqual(health["monitors_total"], 0)

                started = await call_monitor_bridge_async(
                    "monitor_start",
                    {
                        "conversation_id": CONV_A,
                        "command": "echo 'hello-steer'; sleep 30",
                        "description": "steer-watcher",
                        "workdir": str(self.ws_a),
                        "persistent": True,
                        "delivery": "steer",
                        "coalesce_ms": 20,
                    },
                    socket_path=self.sock_path,
                )
                self.assertTrue(started["ok"], started)
                mon_id = started["id"]

                await _wait_until(lambda: any("hello-steer" in d["prompt"] for d in self._read_deliveries()))
                deliveries = self._read_deliveries()
                self.assertEqual(deliveries[0]["conversation_id"], CONV_A)
                self.assertIn("--- BEGIN MONITOR OUTPUT ---", deliveries[0]["prompt"])

                health2 = await call_monitor_bridge_async("health", socket_path=self.sock_path)
                self.assertEqual(health2["monitors_active"], 1)
                self.assertEqual(health2["monitors_total"], 1)

                out = await call_monitor_bridge_async(
                    "monitor_output", {"monitor_id": mon_id, "tail": 10}, socket_path=self.sock_path,
                )
                self.assertTrue(out["ok"])
                self.assertEqual([line["text"] for line in out["lines"]], ["hello-steer"])

                paused = await call_monitor_bridge_async(
                    "monitor_control",
                    {"monitor_id": mon_id, "action": "pause"},
                    socket_path=self.sock_path,
                )
                self.assertTrue(paused["ok"])
                self.assertTrue(paused["monitor"]["paused"])

                resumed = await call_monitor_bridge_async(
                    "monitor_control",
                    {"monitor_id": mon_id, "action": "resume"},
                    socket_path=self.sock_path,
                )
                self.assertTrue(resumed["ok"])
                self.assertFalse(resumed["monitor"]["paused"])

                cfg = await call_monitor_bridge_async(
                    "monitor_config", {"action": "set", "settings": {"coalesce_ms": 50}}, socket_path=self.sock_path,
                )
                self.assertTrue(cfg["ok"])
                self.assertEqual(cfg["config"]["coalesce_ms"], 50)
                reset_cfg = await call_monitor_bridge_async(
                    "monitor_config", {"action": "reset"}, socket_path=self.sock_path,
                )
                self.assertEqual(reset_cfg["config"]["coalesce_ms"], 200)

                survivors = await call_monitor_bridge_async("monitor_restart_survivors", socket_path=self.sock_path)
                self.assertEqual([m["id"] for m in survivors["monitors"]], [mon_id])

                prepared = await call_monitor_bridge_async("monitor_restart_prepare", socket_path=self.sock_path)
                self.assertTrue(prepared["ok"])
                self.assertEqual(prepared["suspended"], [mon_id])
                susp_file = Path(prepared["file"])
                self.assertTrue(susp_file.is_file())
                self.assertEqual(stat.S_IMODE(susp_file.stat().st_mode), 0o600)

                aborted = await call_monitor_bridge_async("monitor_restart_abort", socket_path=self.sock_path)
                self.assertTrue(aborted["ok"])
                self.assertEqual(aborted["revived"], [mon_id])
                self.assertFalse(susp_file.exists())

                # Prepare again and hand over to a fresh AppBridgeServer to test resume_suspended.
                prepared2 = await call_monitor_bridge_async("monitor_restart_prepare", socket_path=self.sock_path)
                self.assertEqual(prepared2["suspended"], [mon_id])
            finally:
                await self._stop_bridge(srv, task)

            srv2, task2 = await self._start_bridge()
            try:
                listed = await _wait_until(
                    lambda: None,
                    timeout=0.05,
                ) if False else None
                del listed

                async def _revived():
                    res = await call_monitor_bridge_async("monitor_list", socket_path=self.sock_path)
                    rows = res.get("monitors") or []
                    return rows if any(r["id"] == mon_id and r["status"] == "running" for r in rows) else None

                deadline = time.monotonic() + 5.0
                rows = None
                while time.monotonic() < deadline:
                    rows = await _revived()
                    if rows is not None:
                        break
                    await asyncio.sleep(0.05)
                self.assertIsNotNone(rows)
                self.assertTrue(has_inbox(self.data, CONV_A))

                killed = await call_monitor_bridge_async(
                    "monitor_kill", {"monitor_id": mon_id, "reason": "done"}, socket_path=self.sock_path,
                )
                self.assertTrue(killed["ok"])
                self.assertEqual(killed["monitor"]["status"], "killed")

                # Archived owner auto-kills steer monitor on delivery attempt.
                self.ls_state.conversations[CONV_B]["annotations"]["archived"] = True
                started_b = await call_monitor_bridge_async(
                    "monitor_start",
                    {
                        "conversation_id": CONV_B,
                        "command": "echo 'trigger-owner-check'; sleep 30",
                        "delivery": "steer",
                        "coalesce_ms": 10,
                    },
                    socket_path=self.sock_path,
                )
                self.assertTrue(started_b["ok"])
                mon_b = started_b["id"]

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    res = await call_monitor_bridge_async(
                        "monitor_list", {"conversation_id": CONV_B}, socket_path=self.sock_path,
                    )
                    match = [r for r in res["monitors"] if r["id"] == mon_b]
                    if match and match[0]["status"] == "owner_archived":
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(match[0]["status"], "owner_archived")
            finally:
                await self._stop_bridge(srv2, task2)

    async def test_stdio_mcp_hooks_skip_json_schema_overwrite_inbox_and_idle_sweep(self) -> None:
        bridge_env = self._bridge_env()
        with patch.dict(os.environ, bridge_env, clear=False):
            srv, task = await self._start_bridge()
            try:
                mcp_env = {
                    **bridge_env,
                    "PLUGIN_ROOT": str(ROOT),
                    "PYTHONPATH": str(ROOT / "src"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "agy_python_repl.server", "--conversation"],
                    cwd=self.root,
                    env=mcp_env,
                )
                async with stdio_client(params) as streams, ClientSession(*streams) as client:
                    await client.initialize()
                    tools = {t.name: t for t in (await client.list_tools()).tools}
                    for name in ("monitor", "monitor_output", "monitor_kill", "monitor_list", "monitor_control", "monitor_config"):
                        self.assertIn(name, tools)
                    # Hidden routing/conversation fields must stay out of advertised schemas.
                    self.assertNotIn("conversation_id", tools["monitor"].inputSchema["properties"])
                    for name in ("monitor_output", "monitor_kill", "monitor_list", "monitor_control", "monitor_config"):
                        self.assertNotIn("cwd", tools[name].inputSchema["properties"])
                        self.assertNotIn("conversation_id", tools[name].inputSchema["properties"])

                    # 1. SessionStart claims guidance once.
                    start_hook = self._run_hook("SessionStart", {"conversationId": CONV_A, "workspacePaths": [str(self.ws_a)]})
                    self.assertIn("injectSteps", start_hook)
                    self.assertEqual(
                        self._run_hook("PreInvocation", {"conversationId": CONV_A, "workspacePaths": [str(self.ws_a)]}),
                        {},
                    )

                    # 2. Ordinary plain=True monitor call + inject delivery + PreInvocation drain.
                    call_start = {
                        "id": "call-mon-1",
                        "name": f"mcp_{SERVER_NAME}_monitor",
                        "args": {
                            "command": "echo 'inject-event-1'; sleep 30",
                            "description": "ephemeral-watcher",
                            "persistent": False,
                            "delivery": "inject",
                            "coalesce_ms": 10,
                        },
                    }
                    pre_1 = self._run_hook("PreToolUse", {
                        "conversationId": CONV_A,
                        "stepIdx": 1,
                        "workspacePaths": [str(self.ws_a)],
                        "toolCall": call_start,
                    })
                    self.assertEqual(pre_1, {"decision": "allow"})
                    reply_1 = await client.call_tool("monitor", call_start["args"])
                    self.assertFalse(reply_1.isError, reply_1.content)
                    mon_id = reply_1.structuredContent["id"]
                    self.assertEqual(reply_1.structuredContent["monitor"]["cwd"], str(self.ws_a))
                    self.assertEqual(
                        self._run_hook("PostToolUse", {"conversationId": CONV_A, "stepIdx": 1, "toolCall": call_start}),
                        {},
                    )

                    await _wait_until(lambda: has_inbox(self.data, CONV_A))
                    pre_inv = self._run_hook("PreInvocation", {"conversationId": CONV_A, "workspacePaths": [str(self.ws_a)]})
                    self.assertIn("injectSteps", pre_inv)
                    joined_msgs = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_inv["injectSteps"])
                    self.assertIn("inject-event-1", joined_msgs)
                    self.assertEqual(
                        self._run_hook("PreInvocation", {"conversationId": CONV_A, "workspacePaths": [str(self.ws_a)]}),
                        {},
                    )

                    # 3. Verify tagged (plain=False) PreToolUse overwrite works on both `monitor` (workdir)
                    #    and `monitor_list` (SkipJsonSchema `cwd`) over real stdio MCP.
                    list_call_a = {"id": "list-1", "name": f"mcp_{SERVER_NAME}_monitor_list", "args": {}}
                    list_call_b = {
                        "id": "list-2",
                        "name": "call_mcp_tool",
                        "args": {"ServerName": SERVER_NAME, "ToolName": "monitor_list", "Arguments": {}},
                    }
                    pre_la = self._run_hook("PreToolUse", {"conversationId": CONV_A, "stepIdx": 2, "toolCall": list_call_a})
                    pre_lb = self._run_hook("PreToolUse", {"conversationId": CONV_B, "stepIdx": 2, "toolCall": list_call_b})
                    self.assertEqual(pre_la, {"decision": "allow"})
                    self.assertIn("overwrite", pre_lb)
                    self.assertIn("cwd", pre_lb["overwrite"]["Arguments"])
                    self.assertTrue(pre_lb["overwrite"]["Arguments"]["cwd"].startswith("agy-repl-call:"))

                    res_lb = await client.call_tool("monitor_list", pre_lb["overwrite"]["Arguments"])
                    self.assertFalse(res_lb.isError, res_lb.content)
                    self.assertEqual(res_lb.structuredContent["monitors"], [])
                    res_la = await client.call_tool("monitor_list", {})
                    self.assertFalse(res_la.isError, res_la.content)
                    self.assertEqual([m["id"] for m in res_la.structuredContent["monitors"]], [mon_id])

                    # Concurrent identical `monitor` calls -> second uses workdir overwrite.
                    dup_args = {"command": "echo 'hi'; sleep 10", "delivery": "inject"}
                    mon_a = {"id": "dup-1", "name": f"mcp_{SERVER_NAME}_monitor", "args": dup_args}
                    mon_b = {"id": "dup-2", "name": f"mcp_{SERVER_NAME}_monitor", "args": dup_args}
                    pre_ma = self._run_hook("PreToolUse", {"conversationId": CONV_A, "stepIdx": 3, "workspacePaths": [str(self.ws_a)], "toolCall": mon_a})
                    pre_mb = self._run_hook("PreToolUse", {"conversationId": CONV_B, "stepIdx": 3, "workspacePaths": [str(self.ws_b)], "toolCall": mon_b})
                    self.assertEqual(pre_ma, {"decision": "allow"})
                    self.assertIn("workdir", pre_mb.get("overwrite", {}))
                    reply_mb = await client.call_tool("monitor", {**dup_args, **pre_mb["overwrite"]})
                    self.assertFalse(reply_mb.isError, reply_mb.content)
                    self.assertEqual(reply_mb.structuredContent["monitor"]["conversation_id"], CONV_B)
                    self.assertEqual(reply_mb.structuredContent["monitor"]["cwd"], str(self.ws_b))
                    reply_ma = await client.call_tool("monitor", dup_args)
                    self.assertFalse(reply_ma.isError, reply_ma.content)
                    self.assertEqual(reply_ma.structuredContent["monitor"]["conversation_id"], CONV_A)

                    # 4. Stop --sweep-conversation: fullyIdle=False keeps monitor, fullyIdle=True stops persistent=False.
                    await asyncio.to_thread(self._run_hook, "Stop", {"conversationId": CONV_A, "fullyIdle": False})
                    check_still = await call_monitor_bridge_async(
                        "monitor_list", {"conversation_id": CONV_A, "include_finished": False}, socket_path=self.sock_path,
                    )
                    self.assertIn(mon_id, [m["id"] for m in check_still["monitors"]])

                    await asyncio.to_thread(self._run_hook, "Stop", {"conversationId": CONV_A, "fullyIdle": True})
                    check_after = await call_monitor_bridge_async(
                        "monitor_list", {"conversation_id": CONV_A}, socket_path=self.sock_path,
                    )
                    by_id = {m["id"]: m for m in check_after["monitors"]}
                    self.assertEqual(by_id[mon_id]["status"], "idle_stopped")
                    self.assertEqual(by_id[reply_ma.structuredContent["id"]]["status"], "running")

                    # idle_stopped notice appears in inbox on next PreInvocation.
                    self.assertTrue(has_inbox(self.data, CONV_A))
                    idle_inv = self._run_hook("PreInvocation", {"conversationId": CONV_A})
                    self.assertIn("idle_stopped", idle_inv["injectSteps"][0]["systemMessage"]["systemMessage"])
            finally:
                await self._stop_bridge(srv, task)

    async def test_panel_overview_and_app_monitor_actions(self) -> None:
        manager = KernelManager(data_dir=self.data, skill_roots=[], project_skill_roots=[])
        env = {
            "HOME": str(self.root),
            "PATH": os.environ.get("PATH", os.defpath),
            "PLUGIN_DATA": str(self.data),
            "AGY_MONITOR_INPROCESS": "1",
        }
        try:
            with patch.object(repl_server, "_manager", manager), patch.object(
                repl_server, "_inprocess_monitors", None
            ), patch.dict(os.environ, env, clear=True):
                async with create_connected_server_and_client_session(repl_server.mcp) as client:
                    tools = {t.name: t for t in (await client.list_tools()).tools}
                    self.assertEqual(tools["app_monitor_action"].meta["ui"]["visibility"], ["app"])

                    started = await client.call_tool(
                        "monitor",
                        {"command": "echo 'panel-line-1'; sleep 30", "description": "panel-mon", "delivery": "inject"},
                    )
                    self.assertFalse(started.isError, started.content)
                    mon_id = started.structuredContent["id"]

                    await _wait_until(lambda: True)
                    # Wait briefly for stdout capture.
                    for _ in range(40):
                        ov = await client.call_tool("app_kernel_overview", {})
                        self.assertFalse(ov.isError, ov.content)
                        mons = ov.structuredContent["monitors"]
                        if mons and mons[0]["lines"] >= 1:
                            break
                        await asyncio.sleep(0.05)
                    self.assertEqual(mons[0]["id"], mon_id)
                    self.assertGreaterEqual(mons[0]["lines"], 1)

                    out = await client.call_tool("app_monitor_action", {"action": "output", "monitor_id": mon_id})
                    self.assertFalse(out.isError, out.content)
                    self.assertEqual([row["text"] for row in out.structuredContent["lines"]], ["panel-line-1"])

                    paused = await client.call_tool("app_monitor_action", {"action": "pause", "monitor_id": mon_id})
                    self.assertTrue(paused.structuredContent["monitor"]["paused"])

                    resumed = await client.call_tool("app_monitor_action", {"action": "resume", "monitor_id": mon_id})
                    self.assertFalse(resumed.structuredContent["monitor"]["paused"])

                    killed = await client.call_tool("app_monitor_action", {"action": "kill", "monitor_id": mon_id})
                    self.assertEqual(killed.structuredContent["monitor"]["status"], "killed")
        finally:
            await manager.shutdown_all()

    @unittest.skipUnless(shutil.which("node"), "Node.js runs the panel's monitor UI renderer")
    def test_panel_html_monitor_controls(self) -> None:
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", PANEL_PATH.read_text(encoding="utf-8"), re.S)
        harness = f"""
const assert = require('node:assert/strict');
const nodes = new Map();
function makeNode(tag, id) {{
  const n = {{tagName: tag.toUpperCase(), id, textContent: '', hidden: false, disabled: false, value: '', dataset: {{}},
    children: [], listeners: {{}}, style: {{setProperty(){{}}}},
    append(...xs) {{
      for (const x of xs) this.children.push(typeof x === 'string' ? {{textContent: x, children: []}} : x);
      if (this.tagName === 'SELECT' && this.children.length && !this.children.some(c => c.value === this.value)) this.value = this.children[0].value;
    }},
    replaceChildren(...xs) {{ this.children = []; this.append(...xs); }},
    addEventListener(ev, fn) {{ (this.listeners[ev] ||= []).push(fn); }},
    setAttribute() {{}}, querySelector() {{}}, getBoundingClientRect() {{ return {{height: 100}}; }}}};
  if (id) nodes.set(id, n);
  return n;
}}
for (const id of ['refresh','attach','filter','filter-label','filter-text','history-title','status','error','kernels','monitors','history']) makeNode(id === 'filter' ? 'select' : 'div', id);
let receiveFn;
const calls = [];
const parent = {{postMessage(msg) {{
  if (msg.method === 'ui/initialize') setTimeout(() => receiveFn({{source: parent, origin: 'https://h.invalid',
    data: {{jsonrpc: '2.0', id: msg.id, result: {{protocolVersion: '2026-01-26', hostCapabilities: {{serverTools: {{}}}}}}}}}}), 0);
  else if (msg.method === 'tools/call') calls.push(msg);
}}}};
const window = {{parent, addEventListener(ev, fn) {{ if (ev === 'message') receiveFn = fn; }}}};
const document = {{documentElement: nodes.get('status'), body: nodes.get('status'), getElementById: id => nodes.get(id), createElement: t => makeNode(t)}};
function Option(t, v) {{ const o = makeNode('option'); o.textContent = t; o.value = v ?? t; return o; }}
const deliver = (id, sc) => receiveFn({{source: parent, origin: 'https://h.invalid', data: {{jsonrpc: '2.0', id, result: {{structuredContent: sc}}}}}});
{scripts[0]}
{scripts[1]}
async function run() {{
  const tick = () => new Promise(r => setTimeout(r, 15));
  await tick();
  const initReq = calls.shift();
  const sampleMon = {{id: 'mon_1', label: 'watcher', command: 'tail -f x', status: 'running', lines: 3, delivery: 'steer', paused: false, throttled: false}};
  deliver(initReq.id, {{kernels: [], history: [], monitors: [sampleMon]}});
  await tick();
  const cards = nodes.get('monitors').children;
  assert.equal(cards.length, 1);
  const actions = cards[0].children[3].children;
  assert.deepEqual(actions.map(b => b.textContent), ['Output', 'Pause', 'Kill']);

  actions[0].listeners.click[0]();
  const outCall = calls.shift();
  assert.equal(outCall.params.name, 'app_monitor_action');
  assert.deepEqual(outCall.params.arguments, {{action: 'output', monitor_id: 'mon_1'}});
  deliver(outCall.id, {{ok: true, lines: [{{seq: 1, text: 'line-a'}}]}});
  await tick();
  assert.equal(cards[0].children[4].textContent, 'line-a');

  actions[1].listeners.click[0]();
  const pauseCall = calls.shift();
  assert.deepEqual(pauseCall.params.arguments, {{action: 'pause', monitor_id: 'mon_1'}});
  deliver(pauseCall.id, {{ok: true, monitor: {{...sampleMon, paused: true}}}});
  await tick();
  const refreshCall = calls.shift();
  deliver(refreshCall.id, {{kernels: [], history: [], monitors: [{{...sampleMon, paused: true}}]}});
  await tick();
  const updatedActions = nodes.get('monitors').children[0].children[3].children;
  assert.deepEqual(updatedActions.map(b => b.textContent), ['Output', 'Resume', 'Kill']);
}}
run().catch(e => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
