"""Shared SSH remote routing helper for agy_use Python entry points."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import sys
from typing import Any

_SOURCE_LAUNCHER = Path(__file__).resolve().parents[2] / "scripts" / "agy-use"
_LAUNCHER: str | Path | None = _SOURCE_LAUNCHER if _SOURCE_LAUNCHER.is_file() else None


def _launcher_cmd() -> list[str]:
    if _LAUNCHER is not None:
        path = Path(_LAUNCHER)
        if path == _SOURCE_LAUNCHER:
            return [sys.executable, str(path)]
        return [str(path)]
    found = shutil.which("agy-use")
    return [found or "agy-use"]


def validate_target_args(host: str | None, local: bool) -> None:
    if not isinstance(local, bool):
        raise ValueError("local 必须是布尔值")
    if host is not None and (not isinstance(host, str) or not host.strip()):
        raise ValueError("host 不能为空")
    if local and host is not None:
        raise ValueError("host 与 local 不能同时指定")


def _pin_file() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local/state"
    return base / "agy-use/pin.json"


def _read_pin_host() -> tuple[str | None, dict[str, Any] | None]:
    path = _pin_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ("local", None)
    except OSError as exc:
        return (None, {"ok": False, "timed_out": False, "error_code": "invalid-pin", "error": str(exc)})
    try:
        pin = json.loads(text)
    except ValueError as exc:
        return (None, {"ok": False, "timed_out": False, "error_code": "invalid-pin", "error": f"agy-use: invalid target settings in {path}: {exc}"})
    if not isinstance(pin, dict):
        return (None, {"ok": False, "timed_out": False, "error_code": "invalid-pin", "error": f"agy-use: target settings must be an object: {path}"})
    host = pin.get("host")
    if "host" in pin and (not isinstance(host, str) or not host.strip()):
        return (None, {"ok": False, "timed_out": False, "error_code": "invalid-pin", "error": f"agy-use: invalid default host in {path}"})
    hosts = pin.get("hosts", {})
    if not isinstance(hosts, dict) or any(
        not isinstance(name, str) or not name.strip() or not isinstance(settings, dict)
        for name, settings in hosts.items()
    ):
        return (None, {"ok": False, "timed_out": False, "error_code": "invalid-pin", "error": f"agy-use: invalid per-host settings in {path}"})
    return ((host.strip() if isinstance(host, str) else "local"), None)


def resolve_route_target(host: str | None = None, local: bool = False) -> tuple[str | None, dict[str, Any] | None]:
    validate_target_args(host, local)
    if local:
        return ("local", None)
    if host is not None:
        cleaned = host.strip()
        return ("local", None) if cleaned == "local" else (cleaned, None)
    return _read_pin_host()


def build_cli_argv(command: str, *positionals: str, flags: dict[str, Any] | None = None) -> list[str]:
    argv = [command]
    for flag, value in (flags or {}).items():
        if value is None or value is False:
            continue
        if value is True:
            argv.append(flag)
        elif isinstance(value, (list, tuple)):
            for item in value:
                argv.extend([flag, str(item)])
        else:
            argv.extend([flag, str(value)])
    if positionals:
        argv.append("--")
        argv.extend(str(p) for p in positionals)
    return argv


def _normalize_payload(payload: dict[str, Any], *, target: str | None = None) -> dict[str, Any]:
    out = dict(payload)
    if out.get("ok") is False and isinstance(out.get("error"), dict):
        err_obj = out["error"]
        code = str(err_obj.get("code") or "")
        msg = str(err_obj.get("message") or "")
        if "error_code" not in out:
            out["error_code"] = "invalid-argument" if code == "2" else (code or "transport-failed")
        out["error"] = msg or out["error_code"]
        out.setdefault("timed_out", False)
    if target and target != "local":
        out.setdefault("host", target)
    return out


def _parse_launcher_output(
    out_bytes: bytes,
    err_bytes: bytes,
    returncode: int | None,
    *,
    target: str | None = None,
) -> dict[str, Any]:
    out = out_bytes.decode("utf-8", errors="replace")
    err = err_bytes.decode("utf-8", errors="replace")
    try:
        payload = json.loads(out)
        if isinstance(payload, dict) and isinstance(payload.get("ok"), bool):
            return _normalize_payload(payload, target=target)
    except (ValueError, json.JSONDecodeError):
        pass
    error_code = "invalid-argument" if returncode == 2 else "transport-failed"
    message = err.strip() or out.strip() or f"远端命令退出码 {returncode}"
    res: dict[str, Any] = {
        "ok": False,
        "timed_out": False,
        "error_code": error_code,
        "error": message,
        "exit_code": returncode,
        "stderr": err,
    }
    if target and target != "local":
        res["host"] = target
    return res


async def _launch(argv: list[str]) -> tuple[asyncio.subprocess.Process | None, OSError | None]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *_launcher_cmd(),
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        return proc, None
    except OSError as exc:
        return None, exc


async def invoke_launcher(argv: list[str], *, target: str | None = None) -> dict[str, Any]:
    process = None
    spawning = asyncio.create_task(_launch(argv))
    collecting = None
    try:
        process, launch_error = await asyncio.shield(spawning)
        if launch_error is not None:
            res: dict[str, Any] = {
                "ok": False,
                "timed_out": False,
                "error_code": "launcher-unavailable",
                "error": str(launch_error),
                "exit_code": None,
                "stderr": str(launch_error),
            }
            if target and target != "local":
                res["host"] = target
            return res
        assert process is not None
        collecting = asyncio.create_task(process.communicate())
        out, err = await asyncio.shield(collecting)
        return _parse_launcher_output(out, err, process.returncode, target=target)
    except asyncio.CancelledError as cancelled:
        if process is None:
            process, launch_error = await spawning
            if launch_error is not None:
                receipt: dict[str, Any] = {
                    "ok": False,
                    "cancelled": True,
                    "timed_out": False,
                    "status": "cancelled",
                    "error_code": "launcher-unavailable",
                    "error": str(launch_error),
                }
                if target and target != "local":
                    receipt["host"] = target
                cancelled.receipt = receipt  # type: ignore[attr-defined]
                raise
        assert process is not None
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if collecting is None:
            collecting = asyncio.create_task(process.communicate())
        out, err = await collecting
        parsed = _parse_launcher_output(out, err, process.returncode, target=target)
        parsed["ok"] = False
        parsed["cancelled"] = True
        parsed.setdefault("status", "cancelled")
        cancelled.receipt = parsed  # type: ignore[attr-defined]
        raise
    except OSError as exc:
        res = {
            "ok": False,
            "timed_out": False,
            "error_code": "launcher-unavailable",
            "error": str(exc),
            "exit_code": None,
            "stderr": str(exc),
        }
        if target and target != "local":
            res["host"] = target
        return res


async def maybe_run_remote(
    command: str,
    *positionals: str,
    host: str | None = None,
    local: bool = False,
    flags: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    target, pin_error = resolve_route_target(host, local)
    if pin_error is not None:
        return pin_error
    if target == "local":
        return None
    assert target is not None
    argv = ["-H", target, *build_cli_argv(command, *positionals, flags=flags)]
    return await invoke_launcher(argv, target=target)
