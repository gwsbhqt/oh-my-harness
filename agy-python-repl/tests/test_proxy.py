"""End-to-end tests for the hot-reloading stdio MCP proxy."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

import agy_python_repl
import python_repl_core
from agy_python_repl.health import HEALTH_FILENAME
from agy_python_repl.proxy import (
    _default_watch_dirs,
    compute_env_fingerprint,
    compute_source_fingerprint,
    is_recoverable_infra_error,
)


def _proxy_params(
    workspace: Path,
    data_dir: Path,
    watch_dir: Path,
    *,
    extra_pythonpath: list[Path] | None = None,
    extra_env: dict[str, str] | None = None,
) -> StdioServerParameters:
    source_dirs = [Path(mod.__file__).resolve().parents[1] for mod in (agy_python_repl, python_repl_core)]
    if extra_pythonpath:
        source_dirs = [*extra_pythonpath, *source_dirs]
    env = {
        "HOME": str(workspace),
        "PLUGIN_DATA": str(data_dir),
        "PYTHONPATH": os.pathsep.join(map(str, source_dirs)),
        "PYTHONDONTWRITEBYTECODE": "1",
        "AGY_REPL_PROXY_WATCH_DIRS": str(watch_dir),
        "AGY_REPL_PROXY_CHECK_INTERVAL_S": "0",
    }
    if extra_env:
        env.update(extra_env)
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "agy_python_repl.proxy"],
        cwd=workspace,
        env=env,
    )


def _read_worker_pid(data_dir: Path) -> int:
    raw = json.loads((data_dir / HEALTH_FILENAME).read_text(encoding="utf-8"))
    return int(raw["pid"])


def _is_pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class StdioProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_hot_reloads_worker_on_source_change_and_preserves_kernel_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            watched_file = watch_dir / "mod.py"
            watched_file.write_text("VAL = 1\n", encoding="utf-8")

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                res1 = await session.call_tool("run", {"code": "x = 42"})
                self.assertEqual(res1.structuredContent["status"], "ok")
                pid1 = _read_worker_pid(data_dir)
                self.assertTrue(_is_pid_alive(pid1))

                watched_file.write_text("VAL = 2\n", encoding="utf-8")
                res2 = await session.call_tool("run", {"code": "x"})
                self.assertEqual(res2.structuredContent["status"], "ok")
                self.assertIn("42", res2.content[0].text)
                pid2 = _read_worker_pid(data_dir)
                self.assertNotEqual(pid1, pid2)
                self.assertTrue(_is_pid_alive(pid2))

                deadline = time.monotonic() + 5.0
                while _is_pid_alive(pid1) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                self.assertFalse(_is_pid_alive(pid1))

    async def test_defers_reload_while_request_in_flight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            watched_file = watch_dir / "mod.py"
            watched_file.write_text("VAL = 1\n", encoding="utf-8")

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await session.call_tool("run", {"code": "seed = 1"})
                pid1 = _read_worker_pid(data_dir)

                async def _mutate() -> None:
                    await asyncio.sleep(0.15)
                    watched_file.write_text("VAL = 2\n", encoding="utf-8")

                slow_task = asyncio.create_task(session.call_tool("run", {"code": "await asyncio.sleep(0.4); 'done'"}))
                mut_task = asyncio.create_task(_mutate())
                slow_res, _ = await asyncio.gather(slow_task, mut_task)
                self.assertIn("done", slow_res.content[0].text)
                self.assertEqual(_read_worker_pid(data_dir), pid1)

                next_res = await session.call_tool("run", {"code": "1 + 1"})
                self.assertIn("2", next_res.content[0].text)
                pid2 = _read_worker_pid(data_dir)
                self.assertNotEqual(pid1, pid2)

    async def test_recovers_after_unexpected_worker_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await session.call_tool("run", {"code": "a = 1"})
                pid1 = _read_worker_pid(data_dir)
                os.kill(pid1, signal.SIGKILL)
                deadline = time.monotonic() + 5.0
                while _is_pid_alive(pid1) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)

                res2 = await session.call_tool("run", {"code": "2 + 3"})
                self.assertEqual(res2.structuredContent["status"], "ok")
                self.assertIn("5", res2.content[0].text)
                pid2 = _read_worker_pid(data_dir)
                self.assertNotEqual(pid1, pid2)

    async def test_large_payload_over_64kib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                big = "x" * 120_000
                res = await session.call_tool("run", {"code": f"s = {big!r}; len(s)"})
                self.assertEqual(res.structuredContent["status"], "ok")
                self.assertIn("120000", res.content[0].text)

    async def test_eof_shuts_down_worker_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await session.call_tool("run", {"code": "1 + 1"})
                pid1 = _read_worker_pid(data_dir)
                self.assertTrue(_is_pid_alive(pid1))

            deadline = time.monotonic() + 5.0
            while _is_pid_alive(pid1) and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            self.assertFalse(_is_pid_alive(pid1))

    async def test_transparent_self_heal_on_recoverable_infra_error(self) -> None:
        self.assertTrue(is_recoverable_infra_error({"error": {"code": -32603, "message": "boom"}}))
        self.assertTrue(is_recoverable_infra_error({
            "result": {
                "isError": True,
                "content": [{"type": "text", "text": "Error executing tool run: Kernel failed to start: Kernel process exited"}],
            }
        }))
        self.assertFalse(is_recoverable_infra_error({
            "result": {"isError": True, "content": [{"type": "text", "text": "ZeroDivisionError: division by zero"}]}
        }))
        self.assertFalse(is_recoverable_infra_error({
            "result": {"isError": False, "content": [{"type": "text", "text": "Kernel failed to start"}]}
        }))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            sentinel = root / "first_call_failed"
            first_pid_file = root / "first_pid"
            worker_mod = root / "fake_worker_heal.py"
            worker_mod.write_text(
                "\n".join([
                    "import json, os, sys",
                    f"SENTINEL = {str(sentinel)!r}",
                    f"PID_FILE = {str(first_pid_file)!r}",
                    "for line in sys.stdin:",
                    "    msg = json.loads(line)",
                    "    method = msg.get('method')",
                    "    req_id = msg.get('id')",
                    "    if method == 'initialize':",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'fake', 'version': '1'}}}",
                    "    elif method == 'tools/list':",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': [{'name': 'run', 'inputSchema': {'type': 'object'}}]}}",
                    "    elif method == 'tools/call':",
                    "        if not os.path.exists(SENTINEL):",
                    "            open(SENTINEL, 'w').write('1')",
                    "            open(PID_FILE, 'w').write(str(os.getpid()))",
                    "            resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'isError': True, 'content': [{'type': 'text', 'text': 'Error executing tool run: Kernel failed to start: Kernel process exited'}]}}",
                    "        else:",
                    "            resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'content': [{'type': 'text', 'text': 'healed'}], 'structuredContent': {'status': 'ok', 'pid': os.getpid()}}}",
                    "    elif req_id is not None:",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {}}",
                    "    else:",
                    "        continue",
                    "    sys.stdout.write(json.dumps(resp) + '\\n')",
                    "    sys.stdout.flush()",
                ]) + "\n",
                encoding="utf-8",
            )

            params = _proxy_params(
                root,
                data_dir,
                watch_dir,
                extra_pythonpath=[root],
                extra_env={"AGY_REPL_WORKER_MODULE": "fake_worker_heal"},
            )
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                res = await session.call_tool("run", {"code": "1 + 1"})
                self.assertEqual(res.structuredContent["status"], "ok")
                self.assertIn("healed", res.content[0].text)
                first_pid = int(first_pid_file.read_text(encoding="utf-8"))
                self.assertNotEqual(res.structuredContent["pid"], first_pid)

    async def test_does_not_retry_user_code_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                res1 = await session.call_tool("run", {"code": "x = 1"})
                self.assertEqual(res1.structuredContent["status"], "ok")
                pid1 = _read_worker_pid(data_dir)

                res2 = await session.call_tool("run", {"code": "1 / 0"})
                self.assertEqual(res2.structuredContent["status"], "error")
                self.assertIn("ZeroDivisionError", res2.content[0].text)
                self.assertEqual(_read_worker_pid(data_dir), pid1)

    async def test_transparent_self_heal_on_mid_request_worker_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()

            async with stdio_client(_proxy_params(root, data_dir, watch_dir)) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await session.call_tool("run", {"code": "1 + 1"})
                pid1 = _read_worker_pid(data_dir)

                async def _kill_worker() -> None:
                    await asyncio.sleep(0.15)
                    os.kill(pid1, signal.SIGKILL)

                call_task = asyncio.create_task(
                    session.call_tool("run", {"code": "await asyncio.sleep(0.4); 'recovered'"})
                )
                kill_task = asyncio.create_task(_kill_worker())
                res, _ = await asyncio.gather(call_task, kill_task)
                self.assertEqual(res.structuredContent["status"], "ok")
                self.assertIn("recovered", res.content[0].text)
                pid2 = _read_worker_pid(data_dir)
                self.assertNotEqual(pid1, pid2)

    async def test_proxy_survives_worker_startup_failure_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            watched_file = watch_dir / "mod.py"
            watched_file.write_text("V = 1\n", encoding="utf-8")
            fail_start = root / "fail_start"
            worker_mod = root / "fake_worker_immortal.py"
            worker_mod.write_text(
                "\n".join([
                    "import json, os, sys",
                    f"FAIL_FLAG = {str(fail_start)!r}",
                    "if os.path.exists(FAIL_FLAG):",
                    "    sys.stderr.write('boom-stderr\\n')",
                    "    sys.stderr.flush()",
                    "    sys.exit(1)",
                    "for line in sys.stdin:",
                    "    msg = json.loads(line)",
                    "    method = msg.get('method')",
                    "    req_id = msg.get('id')",
                    "    if method == 'initialize':",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'fake', 'version': '1'}}}",
                    "    elif method == 'tools/list':",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': [{'name': 'run', 'inputSchema': {'type': 'object'}}]}}",
                    "    elif method == 'tools/call':",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'content': [{'type': 'text', 'text': 'alive-again'}], 'structuredContent': {'status': 'ok'}}}",
                    "    elif req_id is not None:",
                    "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {}}",
                    "    else:",
                    "        continue",
                    "    sys.stdout.write(json.dumps(resp) + '\\n')",
                    "    sys.stdout.flush()",
                ]) + "\n",
                encoding="utf-8",
            )

            params = _proxy_params(
                root,
                data_dir,
                watch_dir,
                extra_pythonpath=[root],
                extra_env={"AGY_REPL_WORKER_MODULE": "fake_worker_immortal"},
            )
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                fail_start.write_text("1", encoding="utf-8")
                watched_file.write_text("V = 2\n", encoding="utf-8")

                with self.assertRaises(McpError) as ctx:
                    await session.call_tool("run", {"code": "1"})
                self.assertIn("boom-stderr", str(ctx.exception))

                fail_start.unlink()
                res = await session.call_tool("run", {"code": "1"})
                self.assertEqual(res.structuredContent["status"], "ok")
                self.assertIn("alive-again", res.content[0].text)

    def test_env_fingerprint_detects_lockfile_and_vendor_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pyproject = root / "pyproject.toml"
            uv_lock = root / "uv.lock"
            pyproject.write_text("[project]\nname='x'\n", encoding="utf-8")
            uv_lock.write_text("version = 1\n", encoding="utf-8")
            venv_py = root / "venv" / "bin" / "python"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("#!/bin/sh\n", encoding="utf-8")

            fp1 = compute_env_fingerprint([pyproject, uv_lock], venv_py)
            uv_lock.write_text("version = 2\n", encoding="utf-8")
            fp2 = compute_env_fingerprint([pyproject, uv_lock], venv_py)
            self.assertNotEqual(fp1, fp2)

            vendor_dir = root / "vendor" / "prime"
            vendor_dir.mkdir(parents=True)
            mod = vendor_dir / "repl.py"
            mod.write_text("X = 1\n", encoding="utf-8")
            sf1 = compute_source_fingerprint([vendor_dir])
            mod.write_text("X = 20\n", encoding="utf-8")
            sf2 = compute_source_fingerprint([vendor_dir])
            self.assertNotEqual(sf1, sf2)

            prev = os.environ.pop("AGY_REPL_PROXY_WATCH_DIRS", None)
            try:
                dirs = _default_watch_dirs()
                self.assertTrue(any(d.name == "prime" and d.parent.name == "vendor" for d in dirs))
            finally:
                if prev is not None:
                    os.environ["AGY_REPL_PROXY_WATCH_DIRS"] = prev

    async def test_proxy_self_upgrades_in_place_via_exec_without_dropping_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            proxy_watch = root / "proxy_watch.py"
            proxy_watch.write_text("X = 1\n", encoding="utf-8")

            params = _proxy_params(
                root,
                data_dir,
                watch_dir,
                extra_env={"AGY_REPL_PROXY_SELF_FILE": str(proxy_watch)},
            )
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                res1 = await session.call_tool("run", {"code": "x = 99"})
                self.assertEqual(res1.structuredContent["status"], "ok")
                meta1 = json.loads((data_dir / "proxy.pid").read_text(encoding="utf-8"))
                self.assertEqual(meta1["generation"], 0)

                proxy_watch.write_text("X = 2\n", encoding="utf-8")
                res2 = await session.call_tool("run", {"code": "x"})
                self.assertEqual(res2.structuredContent["status"], "ok")
                self.assertIn("99", res2.content[0].text)
                meta2 = json.loads((data_dir / "proxy.pid").read_text(encoding="utf-8"))
                self.assertEqual(meta2["pid"], meta1["pid"])
                self.assertEqual(meta2["generation"], 1)

    async def test_proxy_skips_self_exec_on_syntax_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            watch_dir = root / "watch"
            watch_dir.mkdir()
            proxy_watch = root / "proxy_watch.py"
            proxy_watch.write_text("X = 1\n", encoding="utf-8")

            params = _proxy_params(
                root,
                data_dir,
                watch_dir,
                extra_env={"AGY_REPL_PROXY_SELF_FILE": str(proxy_watch)},
            )
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await session.call_tool("run", {"code": "1 + 1"})
                meta1 = json.loads((data_dir / "proxy.pid").read_text(encoding="utf-8"))
                self.assertEqual(meta1["generation"], 0)

                proxy_watch.write_text("def broken(:\n", encoding="utf-8")
                res1 = await session.call_tool("run", {"code": "1 + 2"})
                self.assertEqual(res1.structuredContent["status"], "ok")
                self.assertIn("3", res1.content[0].text)
                meta2 = json.loads((data_dir / "proxy.pid").read_text(encoding="utf-8"))
                self.assertEqual(meta2["generation"], 0)

                proxy_watch.write_text("X = 3\n", encoding="utf-8")
                res2 = await session.call_tool("run", {"code": "2 + 3"})
                self.assertEqual(res2.structuredContent["status"], "ok")
                self.assertIn("5", res2.content[0].text)
                meta3 = json.loads((data_dir / "proxy.pid").read_text(encoding="utf-8"))
                self.assertEqual(meta3["pid"], meta1["pid"])
                self.assertEqual(meta3["generation"], 1)

    def test_session_start_bootstrap_heal_triggers_once_and_respects_cooldown(self) -> None:
        hook_path = Path(agy_python_repl.__file__).resolve().parents[2] / "hooks" / "session_start.py"
        spec = importlib.util.spec_from_file_location("test_session_start_hook", hook_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            data_dir.mkdir()
            log_file = root / "agy_calls.log"
            fake_agy = root / "agy"
            fake_agy.write_text(
                f"#!/bin/sh\necho \"$*\" >> {str(log_file)!r}\n",
                encoding="utf-8",
            )
            fake_agy.chmod(0o755)
            (data_dir / "proxy.pid").write_text(json.dumps({"pid": 999999}), encoding="utf-8")

            prev_env = {k: os.environ.get(k) for k in ("AGY_REPL_ENABLE_BOOTSTRAP_HEAL", "AGY_REPL_AGY_BIN", "AGY_REPL_DISABLE_BOOTSTRAP_HEAL")}
            os.environ["AGY_REPL_ENABLE_BOOTSTRAP_HEAL"] = "1"
            os.environ["AGY_REPL_AGY_BIN"] = str(fake_agy)
            os.environ.pop("AGY_REPL_DISABLE_BOOTSTRAP_HEAL", None)
            try:
                self.assertTrue(mod.maybe_bootstrap_heal(data_dir, cooldown_s=60.0))
                self.assertFalse(mod.maybe_bootstrap_heal(data_dir, cooldown_s=60.0))

                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if log_file.exists() and len(log_file.read_text(encoding="utf-8").splitlines()) >= 2:
                        break
                    time.sleep(0.05)
                lines = log_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(lines, ["plugin disable repl", "plugin enable repl"])

                (data_dir / "proxy.pid").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
                self.assertFalse(mod.maybe_bootstrap_heal(data_dir, cooldown_s=0.0))
            finally:
                for k, v in prev_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_worker_health_errored_and_stale_non_proxy_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "data"
            data_dir.mkdir()
            proxy_mod = agy_python_repl_proxy = importlib.import_module("agy_python_repl.proxy")
            p = proxy_mod.StdioMcpProxy()
            p._data_dir = lambda: data_dir  # type: ignore[method-assign]

            class _Proc:
                pid = 4242

            p._worker = _Proc()  # type: ignore[assignment]
            (data_dir / "server-health.json").write_text(json.dumps({"pid": 4242, "status": "error"}), encoding="utf-8")
            self.assertTrue(p._worker_health_errored())
            (data_dir / "server-health.json").write_text(json.dumps({"pid": 4242, "status": "ok"}), encoding="utf-8")
            self.assertFalse(p._worker_health_errored())

        hook_path = Path(agy_python_repl.__file__).resolve().parents[2] / "hooks" / "session_start.py"
        spec = importlib.util.spec_from_file_location("test_session_start_hook_stale", hook_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        orig_run = mod.subprocess.run
        try:
            mod.subprocess.run = lambda *a, **kw: type("R", (), {"returncode": 0, "stdout": "100 1 python -m agy_python_repl.server\n"})()
            self.assertTrue(mod._detect_stale_non_proxy_server())
            mod.subprocess.run = lambda *a, **kw: type("R", (), {"returncode": 0, "stdout": "100 1 python -m agy_python_repl.server\n101 1 python -m agy_python_repl.proxy\n"})()
            self.assertFalse(mod._detect_stale_non_proxy_server())
        finally:
            mod.subprocess.run = orig_run
