"""Unit, CLI, and remote-routing tests for agy-use external monitor control."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
SRC = SKILL_DIR / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import agy_use  # noqa: E402
from agy_use import _remote, cli  # noqa: E402


class _FakeMonitorBridge:
    """Minimal Unix-socket bridge recording monitor ops and serving test conversations."""

    def __init__(self, sock_path: Path) -> None:
        self.sock_path = sock_path
        self.calls: list[tuple[str, dict]] = []
        self.server: asyncio.AbstractServer | None = None
        self.conversations = {
            "11111111-aaaa-0000-0000-000000000001": {
                "id": "11111111-aaaa-0000-0000-000000000001",
                "annotations": {"title": "Active One", "archived": False},
                "state": {"runState": "RUN_STATE_IDLE"},
            },
            "22222222-bbbb-0000-0000-000000000002": {
                "id": "22222222-bbbb-0000-0000-000000000002",
                "annotations": {"title": "Archived One", "archived": True},
                "state": {"runState": "RUN_STATE_IDLE"},
            },
        }

    async def start(self) -> None:
        self.server = await asyncio.start_unix_server(self._handle, path=str(self.sock_path))

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw = await reader.readline()
            req = json.loads(raw.decode("utf-8"))
            op = req["op"]
            params = req.get("params") or {}
            self.calls.append((op, params))
            resp = self._dispatch(op, params)
            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    def _dispatch(self, op: str, params: dict) -> dict:
        if op == "list_conversations":
            inc = bool(params.get("include_archived", False))
            convs = [
                c for c in self.conversations.values()
                if inc or not c.get("annotations", {}).get("archived")
            ]
            return {"ok": True, "conversations": convs, "next_page_token": None}
        if op == "get_conversation":
            cid = params.get("conversation_id")
            conv = self.conversations.get(cid)
            if conv is None:
                return {"ok": False, "error_code": "target-not-found", "error": "not found"}
            return {"ok": True, "conversation": conv}
        if op == "monitor_start":
            return {
                "ok": True,
                "id": "mon-1",
                "conversation_id": params["conversation_id"],
                "label": params.get("label") or params["command"],
                "command": params["command"],
                "status": "running",
            }
        if op == "monitor_list":
            return {
                "ok": True,
                "monitors": [{"id": "mon-1", "conversation_id": params.get("conversation_id"), "status": "running"}],
            }
        if op == "monitor_output":
            return {
                "ok": True,
                "monitor_id": params["monitor_id"],
                "lines": [{"seq": 1, "text": "hello"}],
                "stderr": ["err1"] if params.get("include_stderr") else [],
            }
        if op == "monitor_kill":
            return {"ok": True, "monitor_id": params["monitor_id"], "status": "killed", "reason": params.get("reason")}
        if op == "monitor_control":
            return {"ok": True, "monitor_id": params["monitor_id"], "action": params["action"]}
        if op == "monitor_config":
            return {"ok": True, "action": params.get("action"), "config": params.get("settings") or {"delivery": "steer"}}
        return {"ok": False, "error_code": "unknown-op", "error": op}


class MonitorValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_validation_rejects_invalid_inputs_cleanly(self) -> None:
        bad_calls = [
            agy_use.monitor_start("11111111", command=""),
            agy_use.monitor_start("11111111", command="   "),
            agy_use.monitor_start("11111111", command="echo ok", workdir="relative/dir"),
            agy_use.monitor_start("11111111", command="echo ok", workdir="~/relative"),
            agy_use.monitor_start("11111111", command="echo ok", workdir=""),
            agy_use.monitor_start("11111111", command="echo ok", restart="bogus"),
            agy_use.monitor_start("11111111", command="echo ok", delivery="bogus"),
            agy_use.monitor_start("11111111", command="echo ok", notify_on_exit="bogus"),
            agy_use.monitor_start("11111111", command="echo ok", timeout_ms=-1),
            agy_use.monitor_start("11111111", command="echo ok", persistent="yes"),  # type: ignore[arg-type]
            agy_use.monitor_start("11111111", command="echo ok", persistent=False, delivery="steer"),
            agy_use.monitor_start("11111111", command="echo ok", persistent=False, delivery="followup"),
            agy_use.monitor_start("11111111", command="echo ok", persistent=False, delivery="inject", notify_on_exit="always"),
            agy_use.monitor_start("11111111", command="echo ok", host=""),
            agy_use.monitor_start("11111111", command="echo ok", host="alpha", local=True),
            agy_use.monitor_list(conversation_id=""),
            agy_use.monitor_output(""),
            agy_use.monitor_output("mon-1", tail=-1),
            agy_use.monitor_kill(""),
            agy_use.monitor_pause(""),
            agy_use.monitor_resume(""),
            agy_use.monitor_control("mon-1", action="bogus"),
            agy_use.monitor_config("set"),
            agy_use.monitor_config("get", settings={"quiet": True}),
            agy_use.monitor_config("bogus"),
        ]
        for coro in bad_calls:
            with self.assertRaises(ValueError):
                await coro


class MonitorBridgeAndCliTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="agymon-")
        self.root = Path(self.tmp.name)
        self.sock = self.root / "bridge.sock"
        self.bridge = _FakeMonitorBridge(self.sock)
        await self.bridge.start()

    async def asyncTearDown(self) -> None:
        await self.bridge.stop()
        self.tmp.cleanup()

    async def test_monitor_start_resolves_prefix_and_rejects_missing_or_archived(self) -> None:
        missing = await agy_use.monitor_start("99999999", command="sleep 1", socket_path=self.sock, local=True)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error_code"], "target-not-found")
        self.assertFalse(any(op == "monitor_start" for op, _ in self.bridge.calls))

        arch_prefix = await agy_use.monitor_start("22222222", command="sleep 1", socket_path=self.sock, local=True)
        self.assertFalse(arch_prefix["ok"])
        self.assertEqual(arch_prefix["error_code"], "conversation-archived")
        self.assertFalse(any(op == "monitor_start" for op, _ in self.bridge.calls))

        arch_uuid = await agy_use.monitor_start(
            "22222222-bbbb-0000-0000-000000000002", command="sleep 1", socket_path=self.sock, local=True
        )
        self.assertFalse(arch_uuid["ok"])
        self.assertEqual(arch_uuid["error_code"], "conversation-archived")
        self.assertFalse(any(op == "monitor_start" for op, _ in self.bridge.calls))

        started = await agy_use.monitor_start(
            "11111111",
            command="echo hi",
            workdir="/tmp",
            label="watcher",
            persistent=False,
            timeout_ms=5000,
            restart="on-failure",
            delivery="inject",
            ignore_stdout_lines=["ping"],
            ignore_stdout_patterns=["^debug:"],
            match_stdout_patterns=["ERROR"],
            coalesce_ms=300,
            notify_on_exit="abnormal",
            quiet=True,
            exec_host="worker-box",
            allow_duplicate=False,
            socket_path=self.sock,
            local=True,
        )
        self.assertTrue(started["ok"], started)
        self.assertEqual(started["conversation_id"], "11111111-aaaa-0000-0000-000000000001")
        op, params = self.bridge.calls[-1]
        self.assertEqual(op, "monitor_start")
        self.assertEqual(params["conversation_id"], "11111111-aaaa-0000-0000-000000000001")
        self.assertEqual(params["workdir"], "/tmp")
        self.assertEqual(params["label"], "watcher")
        self.assertEqual(params["description"], "watcher")
        self.assertFalse(params["persistent"])
        self.assertEqual(params["exec_host"], "worker-box")
        self.assertFalse(params["allow_duplicate"])

    async def test_monitor_list_output_control_kill_and_config(self) -> None:
        listed = await agy_use.monitor_list("11111111", include_finished=False, socket_path=self.sock, local=True)
        self.assertTrue(listed["ok"])
        op, params = self.bridge.calls[-1]
        self.assertEqual(op, "monitor_list")
        self.assertEqual(params["conversation_id"], "11111111-aaaa-0000-0000-000000000001")
        self.assertFalse(params["include_finished"])

        out = await agy_use.monitor_output(
            "mon-1", tail=50, since_seq=2, include_stderr=True, stderr_tail=10, filter_pattern="hello",
            socket_path=self.sock, local=True,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["stderr"], ["err1"])
        op, params = self.bridge.calls[-1]
        self.assertEqual(op, "monitor_output")
        self.assertEqual(params["tail"], 50)
        self.assertEqual(params["since_seq"], 2)
        self.assertTrue(params["include_stderr"])
        self.assertEqual(params["stderr_tail"], 10)
        self.assertEqual(params["filter_pattern"], "hello")

        paused = await agy_use.monitor_pause("mon-1", socket_path=self.sock, local=True)
        self.assertEqual(paused["action"], "pause")
        resumed = await agy_use.monitor_resume("mon-1", socket_path=self.sock, local=True)
        self.assertEqual(resumed["action"], "resume")
        updated = await agy_use.monitor_control(
            "mon-1", action="update", delivery="followup", quiet=False, coalesce_ms=150,
            socket_path=self.sock, local=True,
        )
        self.assertEqual(updated["action"], "update")
        killed = await agy_use.monitor_kill("mon-1", reason="cleanup", socket_path=self.sock, local=True)
        self.assertEqual(killed["reason"], "cleanup")

        cfg_get = await agy_use.monitor_config("get", socket_path=self.sock, local=True)
        self.assertTrue(cfg_get["ok"])
        cfg_set = await agy_use.monitor_config("set", settings={"coalesce_ms": 500}, socket_path=self.sock, local=True)
        self.assertEqual(cfg_set["config"], {"coalesce_ms": 500})
        cfg_reset = await agy_use.monitor_config("reset", socket_path=self.sock, local=True)
        self.assertEqual(cfg_reset["action"], "reset")

    async def test_cli_monitor_subcommands_via_launcher(self) -> None:
        launcher = str(SKILL_DIR / "scripts/agy-use")

        async def run_cli(*args: str) -> tuple[int, str, str]:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, launcher, "--local", "monitor", *args, "--socket", str(self.sock), "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await proc.communicate()
            return proc.returncode or 0, out_b.decode("utf-8"), err_b.decode("utf-8")

        rc, out, err = await run_cli(
            "start", "11111111", "--command", "tail -f /tmp/x", "--workdir", "/tmp",
            "--label", "t", "--no-persistent", "--quiet", "--ignore-line", "noise",
        )
        self.assertEqual(rc, 0, err + out)
        self.assertEqual(json.loads(out)["id"], "mon-1")

        rc, _, _ = await run_cli("start", "11111111", "--command", "echo x", "--workdir", "rel/dir")
        self.assertEqual(rc, 2)

        rc, out, _ = await run_cli("start", "22222222", "--command", "echo x")
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(out)["error_code"], "conversation-archived")

        rc, out, err = await run_cli("list", "11111111", "--active-only")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(json.loads(out)["monitors"]), 1)

        rc, out, err = await run_cli("output", "mon-1", "--tail", "25", "--stderr")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["stderr"], ["err1"])

        rc, _, _ = await run_cli("pause", "mon-1")
        self.assertEqual(rc, 0)
        rc, _, _ = await run_cli("resume", "mon-1")
        self.assertEqual(rc, 0)
        rc, _, _ = await run_cli("kill", "mon-1", "--reason", "done")
        self.assertEqual(rc, 0)
        rc, out, _ = await run_cli("config", "set", "--json-patch", '{"coalesce_ms": 250}')
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["config"], {"coalesce_ms": 250})


class MonitorRemoteRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="agymon-remote-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.launcher = self.root / "agy-use"
        self.launcher.write_text(
            "#!" + sys.executable + "\n"
            + "import json, sys; print(json.dumps({'ok': True, 'argv': sys.argv[1:]}))\n",
            encoding="utf-8",
        )
        self.launcher.chmod(0o700)
        self.env_patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state)})
        self.env_patch.start()
        self.launcher_patch = mock.patch.object(_remote, "_LAUNCHER", self.launcher)
        self.launcher_patch.start()

    async def asyncTearDown(self) -> None:
        self.launcher_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    async def test_monitor_remote_host_forwarding(self) -> None:
        cases = [
            (
                agy_use.monitor_start("11112222", command="echo hi", workdir="/tmp", persistent=False, quiet=True, host="alpha"),
                ["monitor", "start", "--command", "echo hi", "--workdir", "/tmp", "--no-persistent", "--quiet", "--timeout", "15.0", "--", "11112222"],
            ),
            (
                agy_use.monitor_list("11112222", include_finished=False, host="alpha"),
                ["monitor", "list", "--active-only", "--timeout", "15.0", "--", "11112222"],
            ),
            (
                agy_use.monitor_output("mon-1", tail=20, since_seq=3, include_stderr=True, filter_pattern="err", host="alpha"),
                ["monitor", "output", "--tail", "20", "--since-seq", "3", "--stderr", "--stderr-tail", "20", "--filter", "err", "--timeout", "15.0", "--", "mon-1"],
            ),
            (
                agy_use.monitor_kill("mon-1", reason="stop", host="alpha"),
                ["monitor", "kill", "--reason", "stop", "--timeout", "15.0", "--", "mon-1"],
            ),
            (
                agy_use.monitor_pause("mon-1", host="alpha"),
                ["monitor", "pause", "--timeout", "15.0", "--", "mon-1"],
            ),
            (
                agy_use.monitor_resume("mon-1", host="alpha"),
                ["monitor", "resume", "--timeout", "15.0", "--", "mon-1"],
            ),
            (
                agy_use.monitor_control("mon-1", action="update", delivery="inject", quiet=False, host="alpha"),
                ["monitor", "control", "--action", "update", "--delivery", "inject", "--no-quiet", "--timeout", "15.0", "--", "mon-1"],
            ),
            (
                agy_use.monitor_config("set", settings={"coalesce_ms": 400}, host="alpha"),
                ["monitor", "config", "--json-patch", '{"coalesce_ms": 400}', "--timeout", "15.0", "--", "set"],
            ),
        ]
        for coro, expected_tail in cases:
            res = await coro
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["host"], "alpha")
            self.assertEqual(res["argv"], ["-H", "alpha", *expected_tail])

    def test_cli_subcommand_trailing_host_routes_remotely(self) -> None:
        buf_out = tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8", delete=False)
        buf_out.close()
        try:
            with mock.patch("sys.stdout", open(buf_out.name, "w", encoding="utf-8")) as fake_out:
                code = cli.main(["monitor", "list", "--active-only", "-H", "alpha"])
                fake_out.flush()
            self.assertEqual(code, 0)
            payload = json.loads(Path(buf_out.name).read_text(encoding="utf-8"))
            self.assertEqual(payload["host"], "alpha")
            self.assertEqual(payload["argv"][:4], ["-H", "alpha", "monitor", "list"])
        finally:
            Path(buf_out.name).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
