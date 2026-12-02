import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agy_use import notify_status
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


if __name__ == "__main__":
    unittest.main()
