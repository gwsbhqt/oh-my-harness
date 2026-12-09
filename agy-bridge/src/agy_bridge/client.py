"""Pure-stdlib Unix socket client for AGY App Bridge monitor operations."""

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import socket
import time
from typing import Any


_MAX_RESPONSE_BYTES = 32 * 1024 * 1024


def default_bridge_socket_path(socket_path: str | Path | None = None) -> Path:
    if socket_path is not None:
        raw = str(socket_path).strip()
        if not raw:
            raise ValueError("socket_path cannot be empty")
        return Path(raw).expanduser()
    env_sock = os.environ.get("AGY_USE_SOCKET", "").strip()
    if env_sock:
        return Path(env_sock).expanduser()
    state_home = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "state"
    return base / "agy-use" / "bridge.sock"


def _validate_timeout(timeout: float) -> float:
    if (
        isinstance(timeout, (int, float))
        and not isinstance(timeout, bool)
        and math.isfinite(timeout)
        and timeout > 0
    ):
        return float(timeout)
    raise ValueError("timeout must be a positive finite number")


def _parse_bridge_response(raw: bytes, sock: Path, op: str) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "bridge-empty-response",
            "error": f"App Bridge closed connection without response for {op}",
        }
    try:
        parsed = json.loads(text)
    except ValueError as err:
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "bridge-invalid-json",
            "error": f"App Bridge returned invalid JSON for {op}: {err}",
        }
    if not isinstance(parsed, dict):
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "bridge-invalid-response",
            "error": f"App Bridge returned non-object response for {op}",
        }
    return parsed


async def call_monitor_bridge_async(
    op: str,
    params: dict[str, Any] | None = None,
    *,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Send one JSON-line request asynchronously to the App Sidecar Unix socket."""
    seconds = _validate_timeout(timeout)
    sock = default_bridge_socket_path(socket_path)
    payload = (
        json.dumps({"op": op, "params": {**(params or {}), "timeout": seconds}}, ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    writer: asyncio.StreamWriter | None = None
    wrote = False
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(sock), limit=_MAX_RESPONSE_BYTES),
            timeout=min(seconds, 5.0),
        )
        writer.write(payload)
        wrote = True
        await asyncio.wait_for(writer.drain(), timeout=min(seconds, 5.0))
        raw = await asyncio.wait_for(reader.readline(), timeout=seconds)
    except asyncio.LimitOverrunError as err:
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "bridge-response-too-large",
            "error": f"App Bridge response exceeded limit: {err}",
        }
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "timed_out": True,
            "socket": str(sock),
            "error_code": "bridge-timeout",
            "error": f"Timed out waiting for App Bridge ({op}) after {seconds:g}s",
        }
    except (FileNotFoundError, ConnectionRefusedError, OSError) as err:
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "sidecar-unavailable" if not wrote else "bridge-disconnected",
            "error": f"Failed to reach App Bridge ({sock}): {err}",
        }
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
    return _parse_bridge_response(raw, sock, op)


def call_monitor_bridge_sync(
    op: str,
    params: dict[str, Any] | None = None,
    *,
    socket_path: str | Path | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Send one JSON-line request synchronously to the App Sidecar Unix socket."""
    seconds = _validate_timeout(timeout)
    sock = default_bridge_socket_path(socket_path)
    payload = (
        json.dumps({"op": op, "params": {**(params or {}), "timeout": seconds}}, ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    deadline = time.monotonic() + seconds
    wrote = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(min(seconds, 5.0))
            conn.connect(str(sock))
            conn.sendall(payload)
            wrote = True
            chunks: list[bytes] = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("bridge timeout")
                conn.settimeout(remaining)
                chunk = conn.recv(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_RESPONSE_BYTES:
                    return {
                        "ok": False,
                        "timed_out": False,
                        "socket": str(sock),
                        "error_code": "bridge-response-too-large",
                        "error": "App Bridge response exceeded limit",
                    }
                newline_idx = chunk.find(b"\n")
                if newline_idx != -1:
                    chunks.append(chunk[: newline_idx + 1])
                    break
                chunks.append(chunk)
            raw = b"".join(chunks)
    except (TimeoutError, socket.timeout):
        return {
            "ok": False,
            "timed_out": True,
            "socket": str(sock),
            "error_code": "bridge-timeout",
            "error": f"Timed out waiting for App Bridge ({op}) after {seconds:g}s",
        }
    except (FileNotFoundError, ConnectionRefusedError, OSError) as err:
        return {
            "ok": False,
            "timed_out": False,
            "socket": str(sock),
            "error_code": "sidecar-unavailable" if not wrote else "bridge-disconnected",
            "error": f"Failed to reach App Bridge ({sock}): {err}",
        }
    return _parse_bridge_response(raw, sock, op)
