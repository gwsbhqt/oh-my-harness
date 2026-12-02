import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agy_use import doctor, restart_status
from agy_use._lifecycle import _run_restart_flow


class LifecycleTest(unittest.TestCase):
    def _setup_home(self, root: Path) -> Path:
        home = root / "home"
        cfg_dir = home / ".gemini/config"
        (cfg_dir / "plugins/demo/hooks").mkdir(parents=True)
        (cfg_dir / "skills").mkdir(parents=True)
        (home / ".agents/skills").mkdir(parents=True)
        (cfg_dir / "config.json").write_text(json.dumps({"plugins": {"demo": {"enabled": True}}}))
        (cfg_dir / "mcp_config.json").write_text("")
        (cfg_dir / "plugins/demo/plugin.json").write_text(json.dumps({"name": "demo"}))
        return home

    def test_doctor_offline_ok(self):
        with tempfile.TemporaryDirectory() as td:
            home = self._setup_home(Path(td))
            res = asyncio.run(doctor(home=home, offline=True))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["failed"], [])

    def test_doctor_detects_bad_config_and_broken_links(self):
        with tempfile.TemporaryDirectory() as td:
            home = self._setup_home(Path(td))
            (home / ".gemini/config/config.json").write_text("{broken json")
            os.symlink("/nonexistent/plugin", home / ".gemini/config/plugins/bad")
            os.symlink("/nonexistent/skill", home / ".gemini/config/skills/bad-skill")
            res = asyncio.run(doctor(home=home, offline=True))
            self.assertFalse(res["ok"])
            self.assertIn("config-json", res["failed"])
            self.assertIn("plugins", res["failed"])
            self.assertIn("skill-roots", res["failed"])

    def test_restart_flow_happy_path_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = self._setup_home(root)
            app = root / "Antigravity.app"
            app.mkdir()
            state_dir = root / "state"
            status_file = state_dir / "restart-status.json"
            marker = root / "before.txt"

            running = [True]
            launched = []
            health_calls = [0]

            def is_running(_p):
                return running[0]

            def do_quit():
                running[0] = False
                return True, ""

            def do_launch(p):
                launched.append(str(p))
                running[0] = True
                return True, ""

            async def fake_health():
                health_calls[0] += 1
                if health_calls[0] < 2:
                    return {"ok": False, "error_code": "sidecar-unavailable"}
                return {"ok": True, "transport": "sidecar"}

            res = asyncio.run(
                _run_restart_flow(
                    request_id="req-001",
                    status_path=status_file,
                    app_path=app,
                    before=f"echo ran > '{marker}'",
                    timeout=5,
                    quit_timeout=5,
                    socket_path=None,
                    home=home,
                    skip_doctor=False,
                    is_running_fn=is_running,
                    quit_fn=do_quit,
                    launch_fn=do_launch,
                    health_fn=fake_health,
                    poll_interval=0.01,
                )
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["phase"], "succeeded")
            self.assertEqual(marker.read_text().strip(), "ran")
            self.assertEqual(launched, [str(app)])

            st = asyncio.run(restart_status(request_id="req-001", state_dir=state_dir))
            self.assertTrue(st["ok"])
            self.assertEqual(st["phase"], "succeeded")

            miss = asyncio.run(restart_status(request_id="req-999", state_dir=state_dir))
            self.assertFalse(miss["ok"])
            self.assertEqual(miss["error_code"], "target-not-found")

    def test_restart_blocked_by_failed_doctor(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = self._setup_home(root)
            (home / ".gemini/config/config.json").write_text("not-json")
            app = root / "Antigravity.app"
            app.mkdir()
            status_file = root / "state/restart-status.json"
            quit_called = []

            res = asyncio.run(
                _run_restart_flow(
                    request_id="req-002",
                    status_path=status_file,
                    app_path=app,
                    before=None,
                    timeout=5,
                    quit_timeout=5,
                    socket_path=None,
                    home=home,
                    skip_doctor=False,
                    is_running_fn=lambda _p: True,
                    quit_fn=lambda: (quit_called.append(1) or True, ""),
                    launch_fn=lambda _p: (True, ""),
                    poll_interval=0.01,
                )
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["phase"], "doctor_failed")
            self.assertEqual(quit_called, [])

    def test_restart_before_hook_failure_stops_before_launch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = self._setup_home(root)
            app = root / "Antigravity.app"
            app.mkdir()
            status_file = root / "state/restart-status.json"
            launched = []

            res = asyncio.run(
                _run_restart_flow(
                    request_id="req-003",
                    status_path=status_file,
                    app_path=app,
                    before="exit 7",
                    timeout=5,
                    quit_timeout=5,
                    socket_path=None,
                    home=home,
                    skip_doctor=False,
                    is_running_fn=lambda _p: False,
                    quit_fn=lambda: (True, ""),
                    launch_fn=lambda _p: (launched.append(1) or True, ""),
                    poll_interval=0.01,
                )
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["phase"], "before_hook_failed")
            self.assertEqual(res["before_exit_code"], 7)
            self.assertEqual(launched, [])


    def test_launcher_local_and_hosts(self):
        import subprocess
        launcher = Path(__file__).resolve().parents[1] / "scripts/agy-use"
        with tempfile.TemporaryDirectory() as td:
            home = self._setup_home(Path(td))
            res = subprocess.run(
                [sys.executable, str(launcher), "--local", "doctor", "--offline", "--home", str(home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            cap = subprocess.run(
                [sys.executable, str(launcher), "--local", "--capabilities", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(cap.returncode, 0, cap.stderr + cap.stdout)
            cap_data = json.loads(cap.stdout)
            self.assertTrue(cap_data["ok"])
            self.assertEqual(cap_data["tool"], "agy-use")


if __name__ == "__main__":
    unittest.main()
