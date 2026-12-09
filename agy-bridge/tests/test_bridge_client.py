"""Unit tests for the pure-stdlib AGY App Bridge Unix socket client."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agy_bridge.client import (
    call_monitor_bridge_async,
    call_monitor_bridge_sync,
    default_bridge_socket_path,
)


class BridgeClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_socket_path_async_sync_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            env_clean = {k: v for k, v in os.environ.items() if k != "AGY_USE_SOCKET"}
            env_clean["XDG_STATE_HOME"] = str(tmp_path / "state")
            with patch.dict(os.environ, env_clean, clear=True):
                self.assertEqual(
                    default_bridge_socket_path(), tmp_path / "state" / "agy-use" / "bridge.sock",
                )
            with patch.dict(os.environ, {"AGY_USE_SOCKET": str(tmp_path / "custom.sock")}, clear=False):
                self.assertEqual(default_bridge_socket_path(), tmp_path / "custom.sock")

        with tempfile.TemporaryDirectory(dir="/tmp", prefix="agy-mon-") as short_dir:
            sock_path = Path(short_dir) / "bridge.sock"

            missing = await call_monitor_bridge_async("health", socket_path=sock_path, timeout=1.0)
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["error_code"], "sidecar-unavailable")

            async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                try:
                    raw = await reader.readline()
                    req = json.loads(raw.decode("utf-8"))
                    op = req.get("op")
                    if op == "echo":
                        resp = {"ok": True, "echo": req.get("params")}
                        writer.write((json.dumps(resp) + "\n").encode("utf-8"))
                        await writer.drain()
                    elif op == "slow":
                        await asyncio.sleep(0.5)
                        writer.write(b"{}\n")
                        await writer.drain()
                    else:
                        writer.write(b"not-json\n")
                        await writer.drain()
                finally:
                    writer.close()
                    await writer.wait_closed()

            server = await asyncio.start_unix_server(handle, path=str(sock_path))
            try:
                async_res = await call_monitor_bridge_async(
                    "echo", {"x": 1}, socket_path=sock_path, timeout=2.0,
                )
                self.assertTrue(async_res["ok"])
                self.assertEqual(async_res["echo"]["x"], 1)

                sync_res = await asyncio.to_thread(
                    call_monitor_bridge_sync,
                    "echo",
                    {"y": 2},
                    socket_path=sock_path,
                    timeout=2.0,
                )
                self.assertTrue(sync_res["ok"])
                self.assertEqual(sync_res["echo"]["y"], 2)

                timeout_res = await call_monitor_bridge_async("slow", socket_path=sock_path, timeout=0.1)
                self.assertFalse(timeout_res["ok"])
                self.assertEqual(timeout_res["error_code"], "bridge-timeout")
                self.assertTrue(timeout_res["timed_out"])

                bad_json = await call_monitor_bridge_async("bad", socket_path=sock_path, timeout=1.0)
                self.assertFalse(bad_json["ok"])
                self.assertEqual(bad_json["error_code"], "bridge-invalid-json")
            finally:
                server.close()
                await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
