import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import agy_use
from agy_use import _remote, notify_status
from agy_use._notify import _run_notify_worker, resolve_notify_target


class NotifyTest(unittest.TestCase):
    def test_resolve_notify_target(self):
        self.assertEqual(resolve_notify_target("self", env={"ANTIGRAVITY_CONVERSATION_ID": "cid-1"}), ("agy", "cid-1"))
        self.assertEqual(resolve_notify_target("self", env={"DSH_SESSION_ID": "sid-1"}), ("dsh", "sid-1"))
        self.assertEqual(resolve_notify_target("agy:cid-2", env={}), ("agy", "cid-2"))
        self.assertEqual(resolve_notify_target("dsh:sid-2", env={}), ("dsh", "sid-2"))
        self.assertEqual(resolve_notify_target("cid-3", env={}), ("agy", "cid-3"))
        with self.assertRaises(ValueError):
            resolve_notify_target("self", env={})
        with self.assertRaises(ValueError):
            resolve_notify_target("agy:", env={})

    def test_worker_delivers_to_agy_and_updates_status(self):
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            wfile = state_dir / "notify-watches/w-001.json"
            wfile.parent.mkdir(parents=True)
            wfile.write_text(json.dumps({
                "ok": False,
                "watch_id": "w-001",
                "phase": "scheduled",
                "source_conversation_id": "src-cid",
                "since_step": 3,
                "prompt": "do work",
                "allow_user_input": False,
                "notify_kind": "agy",
                "notify_target": "dst-cid",
            }))
            delivered = []

            async def fake_wait(_st):
                return {"ok": True, "status": "completed", "timed_out": False, "reply": "All done!"}

            async def fake_deliver_agy(tid, msg):
                delivered.append((tid, msg))
                return {"ok": True, "receipt_confirmed": True}

            res = asyncio.run(_run_notify_worker(wfile, wait_fn=fake_wait, deliver_agy_fn=fake_deliver_agy))
            self.assertTrue(res["ok"])
            self.assertEqual(res["phase"], "delivered")
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0][0], "dst-cid")
            self.assertIn("All done!", delivered[0][1])
            self.assertIn("w-001", delivered[0][1])

            st = asyncio.run(notify_status("w-001", state_dir=state_dir))
            self.assertTrue(st["ok"])
            self.assertEqual(st["phase"], "delivered")

    def test_worker_delivers_to_dsh_on_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            wfile = state_dir / "notify-watches/w-002.json"
            wfile.parent.mkdir(parents=True)
            wfile.write_text(json.dumps({
                "ok": False,
                "watch_id": "w-002",
                "phase": "scheduled",
                "source_conversation_id": "src-cid",
                "since_step": 0,
                "prompt": "slow work",
                "allow_user_input": True,
                "notify_kind": "dsh",
                "notify_target": "dsh-sess-1",
            }))
            delivered = []

            async def fake_wait(_st):
                return {"ok": False, "status": "timed_out", "timed_out": True, "error_code": "wait-timeout"}

            async def fake_deliver_dsh(tid, msg):
                delivered.append((tid, msg))
                return {"ok": True}

            res = asyncio.run(_run_notify_worker(wfile, wait_fn=fake_wait, deliver_dsh_fn=fake_deliver_dsh))
            self.assertTrue(res["ok"])
            self.assertEqual(res["phase"], "delivered")
            self.assertEqual(delivered[0][0], "dsh-sess-1")
            self.assertIn("timed_out=True", delivered[0][1])

    def test_cross_host_send_and_new_resolve_notify_locally_and_spawn_with_source_host(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state = root / "state"
            state.mkdir()
            launcher = root / "agy-use"
            launcher.write_text(
                "#!" + sys.executable + "\n"
                + r'''
import json, os, sys
args = sys.argv[1:]
if os.environ.get("AGY_TEST_FAIL") == "1":
    print(json.dumps({"ok": False, "error_code": "target-not-found", "error": "missing"}))
    sys.exit(2)
if "new" in args:
    print(json.dumps({
        "ok": True,
        "argv": args,
        "conversation_id": "remote-new-cid",
        "receipt": {"conversation_id": "remote-new-cid", "created": True, "sent": True, "since_step": -1, "prompt": "boot"},
    }))
    sys.exit(0)
print(json.dumps({
    "ok": True,
    "argv": args,
    "conversation_id": "remote-full-cid",
    "sent": True,
    "baseline": {"last_step_index": 7, "update_time": "2026-01-01T00:00:00Z"},
    "receipt": {"conversation_id": "remote-full-cid", "sent": True, "since_step": 7, "prompt": "go"},
}))
''',
                encoding="utf-8",
            )
            launcher.chmod(0o700)

            spawned = []

            def fake_spawn(wfile):
                spawned.append(wfile)

            env = {
                "XDG_STATE_HOME": str(state),
                "ANTIGRAVITY_CONVERSATION_ID": "local-self-cid",
            }
            with (
                mock.patch.dict(os.environ, env),
                mock.patch.object(_remote, "_LAUNCHER", launcher),
                mock.patch("agy_use._notify._spawn_watch_process", side_effect=fake_spawn),
            ):
                sent = asyncio.run(agy_use.send("11112222", "go", host="alpha", notify="self"))
                self.assertTrue(sent["ok"], sent)
                self.assertNotIn("--notify", sent["argv"])
                self.assertNotIn("--notify-timeout", sent["argv"])
                self.assertEqual(sent["notify"]["kind"], "agy")
                self.assertEqual(sent["notify"]["target"], "local-self-cid")
                self.assertEqual(sent["notify"]["source_host"], "alpha")

                st = asyncio.run(notify_status(sent["notify"]["watch_id"], state_dir=state / "agy-use"))
                self.assertEqual(st["source_host"], "alpha")
                self.assertEqual(st["source_conversation_id"], "remote-full-cid")
                self.assertEqual(st["since_step"], 7)

                created = asyncio.run(agy_use.new("boot", host="alpha", notify="agy:local-target"))
                self.assertTrue(created["ok"], created)
                self.assertNotIn("--notify", created["argv"])
                self.assertEqual(created["notify"]["source_host"], "alpha")

                with mock.patch.dict(os.environ, {"AGY_TEST_FAIL": "1"}):
                    failed = asyncio.run(agy_use.send("missing", "go", host="alpha", notify="self"))
                self.assertFalse(failed["ok"])
                self.assertNotIn("notify", failed)
                self.assertEqual(len(spawned), 2)

    def test_worker_default_wait_passes_source_host_and_local_flag(self):
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            wfile = state_dir / "notify-watches/w-remote.json"
            wfile.parent.mkdir(parents=True)
            wfile.write_text(json.dumps({
                "ok": False,
                "watch_id": "w-remote",
                "phase": "scheduled",
                "source_conversation_id": "remote-cid",
                "source_host": "alpha",
                "since_step": 4,
                "prompt": "run remote",
                "allow_user_input": False,
                "notify_kind": "agy",
                "notify_target": "local-cid",
                "socket_path": "/remote/bridge.sock",
            }))
            wait_calls = []
            send_calls = []

            async def fake_wait(cid, **kwargs):
                wait_calls.append((cid, kwargs))
                return {"ok": True, "status": "completed", "timed_out": False, "reply": "Remote done"}

            async def fake_send(cid, msg, **kwargs):
                send_calls.append((cid, msg, kwargs))
                return {"ok": True, "receipt_confirmed": True}

            with (
                mock.patch("agy_use.wait", side_effect=fake_wait),
                mock.patch("agy_use.send", side_effect=fake_send),
            ):
                res = asyncio.run(_run_notify_worker(wfile))
            self.assertTrue(res["ok"], res)
            self.assertEqual(wait_calls[0][0], "remote-cid")
            self.assertEqual(wait_calls[0][1]["host"], "alpha")
            self.assertFalse(wait_calls[0][1]["local"])
            self.assertEqual(send_calls[0][0], "local-cid")
            self.assertTrue(send_calls[0][2]["local"])
            self.assertIsNone(send_calls[0][2]["socket_path"])


if __name__ == "__main__":
    unittest.main()
