"""Integration tests for App Bridge monitor ops, stdio MCP routing, hooks, and Panel UI."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shlex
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

from agy_bridge import server as bridge_server
from agy_bridge.client import call_monitor_bridge_async
from monitor_core import has_inbox
SERVER_NAME = "agy-bridge_bridge"

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_PATH = ROOT / "sidecars" / "app-bridge" / "bridge.py"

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
        self.hooks = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))["agy-bridge-session"]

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
                    args=["-m", "agy_bridge.server", "--conversation"],
                    cwd=self.root,
                    env=mcp_env,
                )
                async with stdio_client(params) as streams, ClientSession(*streams) as client:
                    await client.initialize()
                    tools = {t.name: t for t in (await client.list_tools()).tools}
                    for name in ("monitor", "monitor_output", "monitor_kill", "monitor_list", "monitor_control", "monitor_config"):
                        self.assertIn(name, tools)
                    # Tool and parameter descriptions must warn against persistent=False deadlocks.
                    self.assertIn("persistent=True", tools["monitor"].description or "")
                    self.assertIn("NEVER", tools["monitor"].description or "")
                    pers_desc = tools["monitor"].inputSchema["properties"]["persistent"]["description"]
                    self.assertIn("NEVER", pers_desc)
                    # Hidden routing/conversation fields must stay out of advertised schemas.
                    self.assertNotIn("conversation_id", tools["monitor"].inputSchema["properties"])
                    for name in ("monitor_output", "monitor_kill", "monitor_list", "monitor_control", "monitor_config"):
                        self.assertNotIn("cwd", tools[name].inputSchema["properties"])
                        self.assertNotIn("conversation_id", tools[name].inputSchema["properties"])

                    # 1. SessionStart claims guidance once.
                    start_hook = self._run_hook("SessionStart", {"conversationId": CONV_A, "workspacePaths": [str(self.ws_a)]})
                    self.assertEqual(start_hook, {})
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
                    self.assertTrue(pre_lb["overwrite"]["Arguments"]["cwd"].startswith("agy-bridge-call:"))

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

                    # idle_stopped notice appears in inbox on next PreInvocation and stderr log.
                    self.assertTrue(has_inbox(self.data, CONV_A))
                    idle_inv = self._run_hook("PreInvocation", {"conversationId": CONV_A})
                    self.assertIn("idle_stopped", idle_inv["injectSteps"][0]["systemMessage"]["systemMessage"])
                    idle_out = await call_monitor_bridge_async(
                        "monitor_output", {"monitor_id": mon_id, "include_stderr": True}, socket_path=self.sock_path,
                    )
                    self.assertEqual(idle_out["monitor"]["stop_reason"], "idle_stopped")
                    self.assertTrue(any("idle_stopped:" in s for s in idle_out["stderr"]))

                    # 5. PreToolUse + MCP + Sidecar reject persistent=False with waking delivery or explicit notify_on_exit='always'.
                    for bad_args in (
                        {"command": "sleep 10", "persistent": False},
                        {"command": "sleep 10", "persistent": False, "delivery": "steer", "notify_on_exit": "always"},
                        {"command": "sleep 10", "persistent": False, "delivery": "followup"},
                        {"command": "sleep 10", "persistent": False, "delivery": "inject", "notify_on_exit": "always"},
                    ):
                        bad_call = {"id": f"bad-{len(bad_args)}", "name": f"mcp_{SERVER_NAME}_monitor", "args": bad_args}
                        pre_bad = self._run_hook("PreToolUse", {
                            "conversationId": CONV_A,
                            "stepIdx": 4,
                            "workspacePaths": [str(self.ws_a)],
                            "toolCall": bad_call,
                        })
                        self.assertEqual(pre_bad["decision"], "deny", bad_args)
                        self.assertIn("persistent=True", pre_bad["reason"])

                    # Sidecar monitor_start directly rejects invalid persistent=False combinations too.
                    bad_sidecar = await call_monitor_bridge_async(
                        "monitor_start",
                        {"conversation_id": CONV_A, "command": "sleep 10", "persistent": False, "delivery": "steer", "notify_on_exit": "always"},
                        socket_path=self.sock_path,
                    )
                    self.assertFalse(bad_sidecar["ok"])
                    self.assertEqual(bad_sidecar["error_code"], "invalid-argument")

                    # Updating an active non-persistent monitor to steer/followup is rejected, and idle_stopped wakes if waking.
                    ephem_args = {"command": "sleep 10", "persistent": False, "delivery": "inject"}
                    ephem_call = {"id": "ephem-2", "name": f"mcp_{SERVER_NAME}_monitor", "args": ephem_args}
                    self.assertEqual(
                        self._run_hook("PreToolUse", {"conversationId": CONV_A, "stepIdx": 5, "workspacePaths": [str(self.ws_a)], "toolCall": ephem_call}),
                        {"decision": "allow"},
                    )
                    ephem_2 = await client.call_tool("monitor", ephem_args)
                    self.assertTrue(ephem_2.structuredContent["ok"], ephem_2.content)
                    self._run_hook("PostToolUse", {"conversationId": CONV_A, "stepIdx": 5, "toolCall": ephem_call})
                    ephem_2_id = ephem_2.structuredContent["id"]

                    ctrl_args = {"monitor_id": ephem_2_id, "action": "update", "delivery": "steer"}
                    ctrl_call = {"id": "ctrl-bad", "name": f"mcp_{SERVER_NAME}_monitor_control", "args": ctrl_args}
                    self.assertEqual(
                        self._run_hook("PreToolUse", {"conversationId": CONV_A, "stepIdx": 6, "toolCall": ctrl_call}),
                        {"decision": "allow"},
                    )
                    bad_ctrl = await client.call_tool("monitor_control", ctrl_args)
                    self.assertFalse(bad_ctrl.structuredContent["ok"])
                    self.assertEqual(bad_ctrl.structuredContent["error_code"], "invalid-argument")
                    self._run_hook("PostToolUse", {"conversationId": CONV_A, "stepIdx": 6, "toolCall": ctrl_call})

                    # Defense-in-depth: if a waking non-persistent monitor hits Stop, sidecar sends waking idle_stopped notice.
                    srv.monitors._runtimes[ephem_2_id].state.spec.delivery = "steer"
                    await asyncio.to_thread(self._run_hook, "Stop", {"conversationId": CONV_A, "fullyIdle": True})
                    await _wait_until(lambda: any("event=idle_stopped" in d["prompt"] for d in self._read_deliveries()))
            finally:
                await self._stop_bridge(srv, task)

    async def test_inprocess_monitor_fallback_without_sidecar(self) -> None:
        standalone = self.root / "standalone-data"
        with patch.dict(os.environ, {"HOME": str(self.root), "PATH": os.environ.get("PATH", os.defpath), "PLUGIN_DATA": str(standalone), "AGY_MONITOR_INPROCESS": "1"}, clear=True), patch.object(bridge_server, "_conversation_service", False), patch.object(bridge_server, "_inprocess_monitors", None):
            async with create_connected_server_and_client_session(bridge_server.mcp) as client:
                started = await client.call_tool("monitor", {"command": "echo 'inproc-1'; sleep 20", "description": "inproc", "delivery": "inject"})
                self.assertFalse(started.isError, started.content)
                mon_id = started.structuredContent["id"]
                await _wait_until(lambda: has_inbox(standalone, 'default'))
                out = await client.call_tool("monitor_output", {"monitor_id": mon_id})
                self.assertFalse(out.isError, out.content)
                self.assertEqual([r["text"] for r in out.structuredContent["lines"]], ["inproc-1"])
                bad_inproc = await client.call_tool(
                    "monitor", {"command": "sleep 10", "persistent": False, "delivery": "steer", "notify_on_exit": "always"},
                )
                self.assertFalse(bad_inproc.structuredContent["ok"])
                self.assertEqual(bad_inproc.structuredContent["error_code"], "invalid-argument")
                killed = await client.call_tool("monitor_kill", {"monitor_id": mon_id})
                self.assertEqual(killed.structuredContent["monitor"]["status"], "killed")

if __name__ == "__main__":
    unittest.main()
