import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
SRC = SKILL_DIR / "src"
SHARED = SKILL_DIR.parents[2] / "skills" / "_shared"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

import agy_use
from agy_use import _remote


class RemoteRoutingWrapperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="agy-use-remote-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.launcher = self.root / "agy-use"
        self.launcher.write_text(
            "#!" + sys.executable + "\n"
            + r'''
import json, os, sys, time
args = sys.argv[1:]
mode = os.environ.get("AGY_TEST_MODE", "ok")
if mode == "block":
    marker = os.environ["AGY_TEST_MARKER"]
    with open(marker, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    time.sleep(60)
    sys.exit(0)
if mode == "exit2_stderr":
    print("agy-use: unknown host 'missing' — add it to ~/.ssh/config", file=sys.stderr)
    sys.exit(2)
if mode == "ssh_255":
    print("remote-host: cannot reach alpha: connection refused", file=sys.stderr)
    sys.exit(255)
if mode == "target_error_json":
    print(json.dumps({"ok": False, "error": {"code": "2", "message": "agy-use: unknown host"}}, ensure_ascii=False))
    sys.exit(2)
if mode == "remote_sidecar_down":
    print(json.dumps({"ok": False, "timed_out": False, "error_code": "sidecar-unavailable", "error": "down"}, ensure_ascii=False))
    sys.exit(69)
if args[:1] == ["hosts"]:
    print(json.dumps({"ok": True, "tool": "agy-use", "target": "local", "hosts": ["local", "alpha", "beta"]}))
    sys.exit(0)
if args[:1] in (["use"], ["pin"]):
    target = "local" if "--clear" in args else (args[-1] if "--" in args else "local")
    print(json.dumps({"ok": True, "tool": "agy-use", "target": target}))
    sys.exit(0)
if args[-2:] == ["--capabilities", "--json"]:
    print(json.dumps({"ok": True, "tool": "agy-use", "protocol": 1, "features": ["local-routing"], "argv": args}))
    sys.exit(0)
print(json.dumps({"ok": True, "timed_out": False, "argv": args, "response": "ECHO_REPLY", "steps": [{"step_index": 7, "type": "PLANNER_RESPONSE", "content": "hi"}]}, ensure_ascii=False))
sys.exit(0)
''',
            encoding="utf-8",
        )
        self.launcher.chmod(0o700)
        self.env_patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state), "AGY_TEST_MODE": "ok"})
        self.env_patch.start()
        self.launcher_patch = mock.patch.object(_remote, "_LAUNCHER", self.launcher)
        self.launcher_patch.start()

    async def asyncTearDown(self) -> None:
        self.launcher_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    async def test_remote_host_forwarding_for_all_commands(self) -> None:
        cases = [
            (agy_use.health(socket_path="/tmp/b.sock", timeout=12, host="alpha"), ["health", "--socket", "/tmp/b.sock", "--timeout", "12.0"]),
            (agy_use.sessions(query="demo", project_id="p1", tags=["x", "y"], include_archived=True, limit=10, host="alpha"), ["sessions", "--query", "demo", "--project-id", "p1", "--tag", "x", "--tag", "y", "--include-archived", "--limit", "10", "--timeout", "15.0"]),
            (agy_use.get("11112222", include_archived=False, include_metadata=False, host="alpha"), ["get", "--active-only", "--no-metadata", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.new("say -H beta", title="t", model="flash", tags=["k"], wait=True, timeout=60, poll_interval=1.0, host="alpha"), ["new", "--title", "t", "--model", "flash", "--tag", "k", "--wait", "--poll-interval", "1.0", "--timeout", "60.0", "--", "say -H beta"]),
            (agy_use.send("11112222", "say --host beta", title="m", wait_receipt=True, timeout=20, poll_interval=0.5, host="alpha"), ["send", "--title", "m", "--wait-receipt", "--poll-interval", "0.5", "--timeout", "20.0", "--", "11112222", "say --host beta"]),
            (agy_use.wait("11112222", since_step=4, expected_prompt="hi", allow_user_input=True, receipt_only=True, timeout=30, poll_interval=0.5, host="alpha"), ["wait", "--since-step", "4", "--expected-prompt", "hi", "--allow-user-input", "--receipt-only", "--poll-interval", "0.5", "--timeout", "30.0", "--", "11112222"]),
            (agy_use.read("11112222", from_step=2, limit=10, full=True, host="alpha"), ["read", "--from-step", "2", "--limit", "10", "--full", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.last("11112222", chars=2000, host="alpha"), ["last", "--chars", "2000", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.rename("11112222", "new title", host="alpha"), ["rename", "--timeout", "15.0", "--", "11112222", "new title"]),
            (agy_use.archive("11112222", archived=False, host="alpha"), ["archive", "--unarchive", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.update("11112222", title="t", pinned=True, starred=False, tags=["t1"], group_id="", host="alpha"), ["update", "--title", "t", "--pinned", "--unstarred", "--tag", "t1", "--group-id", "", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.delete("11112222", host="alpha"), ["delete", "--timeout", "15.0", "--", "11112222"]),
            (agy_use.doctor(offline=True, home="/tmp/h", host="alpha"), ["doctor", "--offline", "--home", "/tmp/h", "--timeout", "10.0"]),
            (agy_use.restart(app_path="/Applications/Antigravity.app", before="echo hi", detach=True, timeout=90, quit_timeout=30, skip_doctor=True, host="alpha"), ["restart", "--app", "/Applications/Antigravity.app", "--before", "echo hi", "--detach", "--timeout", "90", "--quit-timeout", "30", "--skip-doctor"]),
            (agy_use.restart_status(request_id="req-1", state_dir="/tmp/s", host="alpha"), ["restart-status", "--request-id", "req-1", "--state-dir", "/tmp/s"]),
            (agy_use.notify_status("w-1", state_dir="/tmp/s", host="alpha"), ["notify-status", "--state-dir", "/tmp/s", "--", "w-1"]),
            (agy_use.capabilities(host="alpha"), ["--capabilities", "--json"]),
        ]
        for coro, expected_tail in cases:
            res = await coro
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["host"], "alpha")
            self.assertEqual(res["argv"], ["-H", "alpha", *expected_tail])

    async def test_hosts_use_and_pin_entries(self) -> None:
        h = await agy_use.hosts()
        self.assertTrue(h["ok"])
        self.assertEqual(h["hosts"], ["local", "alpha", "beta"])
        u1 = await agy_use.use("alpha")
        self.assertEqual(u1["target"], "alpha")
        u2 = await agy_use.use(clear=True)
        self.assertEqual(u2["target"], "local")
        p1 = await agy_use.pin("alpha")
        self.assertEqual(p1["target"], "alpha")

    async def test_validation_errors(self) -> None:
        for bad in (
            agy_use.sessions(host=""),
            agy_use.sessions(host="   "),
            agy_use.sessions(host="alpha", local=True),
            agy_use.sessions(local="yes"),  # type: ignore[arg-type]
            agy_use.update("11112222", tags=[], host="alpha"),
            agy_use.use(""),
        ):
            with self.assertRaises(ValueError):
                await bad

    async def test_pin_default_routing_and_local_override_and_invalid_pin(self) -> None:
        pin_path = self.state / "agy-use/pin.json"
        pin_path.parent.mkdir(parents=True)
        pin_path.write_text(json.dumps({"host": "alpha"}), encoding="utf-8")
        routed = await agy_use.sessions(limit=5)
        self.assertTrue(routed["ok"])
        self.assertEqual(routed["host"], "alpha")
        self.assertEqual(routed["argv"][:3], ["-H", "alpha", "sessions"])

        # local=True and host="local" ignore pin.json and never invoke launcher
        missing_sock = self.root / "missing.sock"
        local_res = await agy_use.health(socket_path=missing_sock, local=True, timeout=1)
        self.assertFalse(local_res["ok"])
        self.assertEqual(local_res["error_code"], "sidecar-unavailable")
        host_local_res = await agy_use.health(socket_path=missing_sock, host="local", timeout=1)
        self.assertFalse(host_local_res["ok"])
        self.assertEqual(host_local_res["error_code"], "sidecar-unavailable")

        # Malformed pin.json must fail closed and never fall back to local
        pin_path.write_text("{broken", encoding="utf-8")
        bad_pin = await agy_use.health(socket_path=missing_sock, timeout=1)
        self.assertFalse(bad_pin["ok"])
        self.assertEqual(bad_pin["error_code"], "invalid-pin")

    async def test_transport_and_remote_errors_stay_structured(self) -> None:
        with mock.patch.dict(os.environ, {"AGY_TEST_MODE": "exit2_stderr"}):
            res = await agy_use.sessions(host="missing")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "invalid-argument")
        self.assertEqual(res["host"], "missing")
        self.assertIn("unknown host", res["error"])

        with mock.patch.dict(os.environ, {"AGY_TEST_MODE": "ssh_255"}):
            res = await agy_use.health(host="alpha")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "transport-failed")
        self.assertEqual(res["exit_code"], 255)

        with mock.patch.dict(os.environ, {"AGY_TEST_MODE": "target_error_json"}):
            res = await agy_use.use("missing")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "invalid-argument")
        self.assertIsInstance(res["error"], str)

        with mock.patch.dict(os.environ, {"AGY_TEST_MODE": "remote_sidecar_down"}):
            res = await agy_use.health(host="alpha")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "sidecar-unavailable")
        self.assertEqual(res["host"], "alpha")

        with mock.patch.object(_remote, "_LAUNCHER", self.root / "missing-agy-use"):
            res = await agy_use.health(host="alpha")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "launcher-unavailable")

    async def test_cancel_kills_process_group_and_attaches_receipt(self) -> None:
        marker = self.root / "started.pid"
        with mock.patch.dict(os.environ, {"AGY_TEST_MODE": "block", "AGY_TEST_MARKER": str(marker)}):
            task = asyncio.create_task(agy_use.wait("11112222", host="alpha"))
            async with asyncio.timeout(5):
                while not marker.exists():
                    await asyncio.sleep(0.01)
            pid = int(marker.read_text(encoding="utf-8"))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError) as caught:
                await task
        receipt = getattr(caught.exception, "receipt", None)
        self.assertIsInstance(receipt, dict)
        assert receipt is not None
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["cancelled"])
        self.assertEqual(receipt["host"], "alpha")
        for _ in range(30):
            try:
                os.kill(pid, 0)
                await asyncio.sleep(0.02)
            except ProcessLookupError:
                break
        else:
            self.fail("remote launcher child process still alive after cancellation")


class LauncherAndDocContractTests(unittest.TestCase):
    def test_real_launcher_and_shared_dispatch_roundtrip(self) -> None:
        from agentkit.remote import ssh, target

        with tempfile.TemporaryDirectory(prefix="agy-use-dispatch-") as td:
            home = Path(td)
            (home / ".ssh").mkdir()
            (home / ".ssh/config").write_text("Host alpha beta\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "XDG_STATE_HOME": str(home / "state"),
                    "XDG_CACHE_HOME": str(home / "cache"),
                    "REMOTE_HOST_NO_LOG": "1",
                },
            ):
                ssh.PROXY["on"] = False
                res = asyncio.run(agy_use.hosts())
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["target"], "local")
                self.assertEqual(res["hosts"], ["local", "alpha", "beta"])

                pinned = asyncio.run(agy_use.use("alpha"))
                self.assertTrue(pinned["ok"], pinned)
                self.assertEqual(pinned["target"], "alpha")

                # Verify real dispatch builds command_script for agy-use -H alpha send --wait ...
                captured_scripts = []

                def fake_run_remote(host, script, capture=False):
                    captured_scripts.append((host, script, capture))
                    print(json.dumps({"ok": True, "timed_out": False, "status": "completed", "reply": "DONE"}))
                    return 0

                with mock.patch.object(ssh, "run_remote", side_effect=fake_run_remote):
                    _, code = target.dispatch("agy-use", ["-H", "alpha", "send", "--wait", "--", "11112222", "say -H beta"])
                self.assertEqual(code, 0)
                self.assertEqual(captured_scripts[0][0], "alpha")
                self.assertIn("--capabilities --json", captured_scripts[0][1])
                self.assertIn("--local send --wait -- 11112222 'say -H beta'", captured_scripts[0][1])

                cleared = asyncio.run(agy_use.use("local"))
                self.assertTrue(cleared["ok"])
                self.assertEqual(cleared["target"], "local")

    def test_cli_accepts_json_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="agy-use-cli-json-") as td:
            home = Path(td)
            cfg_dir = home / ".gemini/config"
            (cfg_dir / "plugins/demo/hooks").mkdir(parents=True)
            (cfg_dir / "skills").mkdir(parents=True)
            (home / ".agents/skills").mkdir(parents=True)
            (cfg_dir / "config.json").write_text(json.dumps({"plugins": {"demo": {"enabled": True}}}), encoding="utf-8")
            (cfg_dir / "mcp_config.json").write_text("", encoding="utf-8")
            (cfg_dir / "plugins/demo/plugin.json").write_text(json.dumps({"name": "demo"}), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(SKILL_DIR / "scripts/agy-use"), "--local", "doctor", "--offline", "--home", str(home), "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertTrue(json.loads(res.stdout)["ok"])

    def test_skill_and_pyskill_are_isomorphic(self) -> None:
        skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        pyskill_text = (SKILL_DIR / "PYSKILL.md").read_text(encoding="utf-8")
        strip = lambda text: re.sub(r"```[a-zA-Z0-9_-]*\n.*?\n```", "```CODE```", text, flags=re.S)
        self.assertEqual(strip(skill_text), strip(pyskill_text))
        self.assertIn("skills.agy_use.sessions", pyskill_text)
        self.assertIn("host=", pyskill_text)
        self.assertNotIn("await bash(", pyskill_text)


if __name__ == "__main__":
    unittest.main()
