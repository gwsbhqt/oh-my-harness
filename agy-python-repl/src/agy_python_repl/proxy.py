"""Thin stdlib-only stdio MCP proxy with transparent worker hot-reload."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import signal
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

BUFFER_LIMIT = 64 * 1024 * 1024
_HANDSHAKE_ID = "__agy_proxy_init__"


def _default_watch_dirs() -> list[Path]:
    env_dirs = os.environ.get("AGY_REPL_PROXY_WATCH_DIRS", "").strip()
    if env_dirs:
        return [Path(p).expanduser() for p in env_dirs.split(os.pathsep) if p.strip()]

    candidates: list[Path] = [Path(__file__).resolve().parent]
    with suppress(Exception):
        spec = importlib.util.find_spec("python_repl_core")
        if spec and spec.submodule_search_locations:
            candidates.extend(Path(p) for p in spec.submodule_search_locations)
    pkg_root = Path(__file__).resolve().parents[2]
    candidates.append(pkg_root / "_bundled" / "python_repl_core")
    candidates.append(pkg_root.parent / "python-repl-core" / "src" / "python_repl_core")

    seen: set[Path] = set()
    resolved: list[Path] = []
    for cand in candidates:
        try:
            real = cand.resolve()
        except OSError:
            continue
        if real.is_dir() and real not in seen:
            seen.add(real)
            resolved.append(real)
    return resolved


def compute_source_fingerprint(watch_dirs: list[Path]) -> str:
    """Compute a deterministic fingerprint over Python source files in watch_dirs."""
    hasher = hashlib.sha256()
    for base in sorted(watch_dirs):
        if not base.is_dir():
            continue
        entries: list[tuple[str, int, int]] = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            for name in sorted(filenames):
                if not name.endswith(".py"):
                    continue
                full = Path(dirpath) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                rel = str(full.relative_to(base))
                entries.append((rel, st.st_mtime_ns, st.st_size))
        entries.sort()
        hasher.update(str(base).encode("utf-8"))
        for rel, mtime_ns, size in entries:
            hasher.update(f"{rel}:{mtime_ns}:{size}\n".encode("utf-8"))
    return hasher.hexdigest()


class StdioMcpProxy:
    """Forwards stdio MCP JSON-RPC to a hot-reloadable worker subprocess."""

    def __init__(
        self,
        *,
        worker_args: list[str] | None = None,
        watch_dirs: list[Path] | None = None,
        check_interval_s: float | None = None,
        shutdown_timeout_s: float = 10.0,
        handshake_timeout_s: float = 30.0,
    ) -> None:
        self.worker_args = list(worker_args or [])
        self.watch_dirs = list(watch_dirs) if watch_dirs is not None else _default_watch_dirs()
        if check_interval_s is None:
            raw_interval = os.environ.get("AGY_REPL_PROXY_CHECK_INTERVAL_S", "").strip()
            try:
                self.check_interval_s = max(0.0, float(raw_interval)) if raw_interval else 0.5
            except ValueError:
                self.check_interval_s = 0.5
        else:
            self.check_interval_s = max(0.0, check_interval_s)
        self.shutdown_timeout_s = shutdown_timeout_s
        self.handshake_timeout_s = handshake_timeout_s

        self._worker: asyncio.subprocess.Process | None = None
        self._worker_reader_task: asyncio.Task[None] | None = None
        self._worker_fingerprint: str = ""
        self._last_check_ts: float = 0.0
        self._reload_pending: bool = False

        self._init_params: dict[str, Any] | None = None
        self._client_init_id: Any = None
        self._initialized_seen: bool = False
        self._tools_list_changed_supported: bool = False

        self._in_flight: set[Any] = set()
        self._handshake_future: asyncio.Future[dict[str, Any]] | None = None
        self._lifecycle_lock = asyncio.Lock()
        self._stdout_lock = asyncio.Lock()
        self._stopping = False

    async def _write_client_line(self, data: bytes) -> None:
        if not data.endswith(b"\n"):
            data += b"\n"
        async with self._stdout_lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    async def _write_worker_line(self, proc: asyncio.subprocess.Process, data: bytes) -> None:
        if proc.stdin is None or proc.stdin.is_closing():
            raise BrokenPipeError("worker stdin is closed")
        if not data.endswith(b"\n"):
            data += b"\n"
        proc.stdin.write(data)
        await proc.stdin.drain()

    async def _start_worker(self) -> asyncio.subprocess.Process:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agy_python_repl.server",
            *self.worker_args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,
            limit=BUFFER_LIMIT,
        )
        self._worker = proc
        self._worker_fingerprint = compute_source_fingerprint(self.watch_dirs)
        self._last_check_ts = time.monotonic()
        self._reload_pending = False
        self._worker_reader_task = asyncio.create_task(self._read_worker_stdout(proc))
        return proc

    async def _stop_worker(self) -> None:
        proc = self._worker
        reader_task = self._worker_reader_task
        self._worker = None
        self._worker_reader_task = None
        if proc is None:
            return
        if proc.stdin is not None and not proc.stdin.is_closing():
            with suppress(OSError):
                proc.stdin.close()
                await proc.stdin.wait_closed()
        if proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=self.shutdown_timeout_s)
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        if reader_task is not None and not reader_task.done():
            reader_task.cancel()
            with suppress(asyncio.CancelledError):
                await reader_task

    async def _replay_handshake(self, proc: asyncio.subprocess.Process) -> None:
        if self._init_params is None:
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._handshake_future = fut
        try:
            init_msg = json.dumps({
                "jsonrpc": "2.0",
                "id": _HANDSHAKE_ID,
                "method": "initialize",
                "params": self._init_params,
            }).encode("utf-8")
            await self._write_worker_line(proc, init_msg)
            resp = await asyncio.wait_for(fut, timeout=self.handshake_timeout_s)
            if "error" in resp:
                raise RuntimeError(f"Worker handshake failed: {resp['error']}")
            if self._initialized_seen:
                notif = json.dumps({
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                }).encode("utf-8")
                await self._write_worker_line(proc, notif)
        finally:
            if self._handshake_future is fut:
                self._handshake_future = None

    async def _restart_worker(self, *, emit_tools_changed: bool) -> asyncio.subprocess.Process:
        await self._stop_worker()
        proc = await self._start_worker()
        await self._replay_handshake(proc)
        if emit_tools_changed and self._initialized_seen and self._tools_list_changed_supported:
            notif = json.dumps({
                "jsonrpc": "2.0",
                "method": "notifications/tools/list_changed",
            }).encode("utf-8")
            await self._write_client_line(notif)
        return proc

    def _source_changed(self) -> bool:
        now = time.monotonic()
        if now - self._last_check_ts < self.check_interval_s:
            return self._reload_pending
        self._last_check_ts = now
        if compute_source_fingerprint(self.watch_dirs) != self._worker_fingerprint:
            self._reload_pending = True
        return self._reload_pending

    async def _fail_in_flight(self, message: str) -> None:
        pending = list(self._in_flight)
        self._in_flight.clear()
        for req_id in pending:
            err = json.dumps({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": message},
            }).encode("utf-8")
            await self._write_client_line(err)

    async def _read_worker_stdout(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                stripped = line.rstrip(b"\r\n")
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except ValueError:
                    await self._write_client_line(stripped)
                    continue
                if not isinstance(msg, dict):
                    await self._write_client_line(stripped)
                    continue

                if msg.get("id") == _HANDSHAKE_ID and "method" not in msg:
                    fut = self._handshake_future
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                    continue

                if "id" in msg and "method" not in msg:
                    msg_id = msg["id"]
                    if msg_id == self._client_init_id and isinstance(msg.get("result"), dict):
                        caps = msg["result"].get("capabilities")
                        tools_cap = caps.get("tools") if isinstance(caps, dict) else None
                        if isinstance(tools_cap, dict):
                            self._tools_list_changed_supported = bool(tools_cap.get("listChanged"))
                    self._in_flight.discard(msg_id)

                await self._write_client_line(stripped)
        finally:
            if proc is self._worker and not self._stopping:
                fut = self._handshake_future
                if fut is not None and not fut.done():
                    fut.set_exception(RuntimeError("Worker exited during handshake"))
                if self._in_flight:
                    await self._fail_in_flight("MCP worker exited unexpectedly")

    async def _handle_client_line(self, raw_line: bytes) -> None:
        stripped = raw_line.rstrip(b"\r\n")
        if not stripped:
            return
        try:
            msg = json.loads(stripped)
        except ValueError:
            async with self._lifecycle_lock:
                if self._worker is not None and self._worker.returncode is None:
                    await self._write_worker_line(self._worker, stripped)
            return

        if not isinstance(msg, dict):
            async with self._lifecycle_lock:
                if self._worker is not None and self._worker.returncode is None:
                    await self._write_worker_line(self._worker, stripped)
            return

        method = msg.get("method")
        has_id = "id" in msg
        if method == "initialize" and has_id:
            self._init_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            self._client_init_id = msg["id"]
            async with self._lifecycle_lock:
                proc = self._worker
                if proc is None or proc.returncode is not None:
                    proc = await self._start_worker()
                self._in_flight.add(msg["id"])
                await self._write_worker_line(proc, stripped)
            return

        if method == "notifications/initialized":
            self._initialized_seen = True
            async with self._lifecycle_lock:
                if self._worker is not None and self._worker.returncode is None:
                    await self._write_worker_line(self._worker, stripped)
            return

        if has_id and method is not None:
            async with self._lifecycle_lock:
                proc = self._worker
                dead = proc is None or proc.returncode is not None
                changed = self._source_changed()
                if dead:
                    proc = await self._restart_worker(emit_tools_changed=False)
                elif changed and not self._in_flight:
                    proc = await self._restart_worker(emit_tools_changed=True)
                assert proc is not None
                self._in_flight.add(msg["id"])
                try:
                    await self._write_worker_line(proc, stripped)
                except BrokenPipeError:
                    self._in_flight.discard(msg["id"])
                    proc = await self._restart_worker(emit_tools_changed=False)
                    self._in_flight.add(msg["id"])
                    await self._write_worker_line(proc, stripped)
            return

        async with self._lifecycle_lock:
            if self._worker is not None and self._worker.returncode is None:
                with suppress(BrokenPipeError):
                    await self._write_worker_line(self._worker, stripped)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader(limit=BUFFER_LIMIT)
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await loop.connect_read_pipe(lambda: protocol, sys.stdin.buffer)

        def _request_stop() -> None:
            self._stopping = True
            transport.close()

        for sig in (signal.SIGTERM, signal.SIGINT):
            with suppress(NotImplementedError, ValueError):
                loop.add_signal_handler(sig, _request_stop)

        try:
            while not self._stopping:
                line = await reader.readline()
                if not line:
                    break
                await self._handle_client_line(line)
        finally:
            self._stopping = True
            with suppress(Exception):
                transport.close()
            async with self._lifecycle_lock:
                await self._stop_worker()


def main() -> None:
    proxy = StdioMcpProxy(worker_args=sys.argv[1:])
    with suppress(KeyboardInterrupt):
        asyncio.run(proxy.run())


if __name__ == "__main__":
    main()
