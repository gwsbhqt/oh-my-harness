"""End-to-end tests for the hot-reloading stdio MCP proxy."""

from __future__ import annotations

import asyncio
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


def _proxy_params(workspace: Path, data_dir: Path, watch_dir: Path) -> StdioServerParameters:
    source_dirs = [Path(mod.__file__).resolve().parents[1] for mod in (agy_python_repl, python_repl_core)]
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "agy_python_repl.proxy"],
        cwd=workspace,
        env={
            "HOME": str(workspace),
            "PLUGIN_DATA": str(data_dir),
            "PYTHONPATH": os.pathsep.join(map(str, source_dirs)),
            "PYTHONDONTWRITEBYTECODE": "1",
            "AGY_REPL_PROXY_WATCH_DIRS": str(watch_dir),
            "AGY_REPL_PROXY_CHECK_INTERVAL_S": "0",
        },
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
