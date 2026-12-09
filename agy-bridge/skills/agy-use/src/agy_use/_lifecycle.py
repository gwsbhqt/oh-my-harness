"""Antigravity App health diagnostics and safe restart lifecycle."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable
import uuid

from ._client import call_bridge, validate_seconds
from ._remote import maybe_run_remote

DEFAULT_BUNDLE_ID = "com.google.antigravity"
DEFAULT_APP_CANDIDATES = (
    Path("/Applications/Antigravity.app"),
    Path.home() / "Applications/Antigravity.app",
)


def _default_state_dir() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local/state"
    return base / "agy-use"


def _status_file(state_dir: str | Path | None) -> Path:
    root = Path(state_dir).expanduser() if state_dir is not None else _default_state_dir()
    return root / "restart-status.json"


def _write_status(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".restart-status.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _check_json_file(
    path: Path,
    *,
    allow_empty: bool = False,
    expected_types: tuple[type[Any], ...] = (dict,),
) -> tuple[bool, str]:
    if not path.exists():
        if path.is_symlink():
            return False, f"broken symlink: {path}"
        return True, "not present"
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        return False, f"unreadable: {exc}"
    if not raw:
        return (True, "empty") if allow_empty else (False, "empty file")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, f"invalid JSON: {exc}"
    if not isinstance(data, expected_types):
        expected_name = "/".join(t.__name__ for t in expected_types)
        return False, f"expected JSON {expected_name}, got {type(data).__name__}"
    size_label = f"{len(data)} top-level keys" if isinstance(data, dict) else f"{len(data)} items"
    return True, f"valid JSON ({size_label})"


def _resolve_monitor_data_dir(home: str | Path | None, home_dir: Path) -> Path:
    if home is None:
        env_dir = (
            os.environ.get("AGY_MONITOR_DATA")
            or os.environ.get("PLUGIN_DATA")
            or os.environ.get("AGY_BRIDGE_DATA")
        )
        if env_dir and env_dir.strip():
            return Path(env_dir).expanduser()
        app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
        if app_data:
            return Path(app_data).expanduser() / "plugin_data" / "agy-bridge"
    return home_dir / ".gemini" / "antigravity" / "plugin_data" / "agy-bridge"


def _check_plugins(plugins_dir: Path) -> tuple[bool, str]:
    if not plugins_dir.exists():
        if plugins_dir.is_symlink():
            return False, f"broken symlink: {plugins_dir}"
        return True, "no plugins directory"
    issues: list[str] = []
    count = 0
    for entry in sorted(plugins_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        count += 1
        if entry.is_symlink() and not entry.exists():
            issues.append(f"broken plugin symlink: {entry.name}")
            continue
        if not entry.is_dir():
            continue
        pj = entry / "plugin.json"
        if pj.exists() or pj.is_symlink():
            ok, msg = _check_json_file(pj)
            if not ok:
                issues.append(f"{entry.name}/plugin.json: {msg}")
        hooks_dir = entry / "hooks"
        if hooks_dir.is_dir():
            for hf in sorted(hooks_dir.iterdir()):
                if hf.is_symlink() and not hf.exists():
                    issues.append(f"broken hook symlink: {entry.name}/hooks/{hf.name}")
                elif hf.suffix == ".json":
                    ok, msg = _check_json_file(hf)
                    if not ok:
                        issues.append(f"{entry.name}/hooks/{hf.name}: {msg}")
    if issues:
        return False, "; ".join(issues)
    return True, f"{count} plugin(s) ok"


def _check_skill_roots(home: Path) -> tuple[bool, str]:
    roots = [home / ".gemini/config/skills", home / ".agents/skills"]
    broken: list[str] = []
    checked = 0
    for root in roots:
        if not root.exists():
            if root.is_symlink():
                broken.append(f"broken root symlink: {root}")
            continue
        if not root.is_dir():
            continue
        checked += 1
        for entry in sorted(root.iterdir()):
            if entry.name.startswith("."):
                continue
            if entry.is_symlink() and not entry.exists():
                broken.append(f"broken skill symlink: {root.name}/{entry.name}")
    if broken:
        return False, "; ".join(broken)
    return True, f"{checked} skill root(s) clean"


async def doctor(
    *,
    home: str | Path | None = None,
    socket_path: str | Path | None = None,
    timeout: float = 10,
    offline: bool = False,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """检查 Antigravity 配置目录、插件、钩子、技能链接及在线 Sidecar 健康状态。"""
    seconds = validate_seconds(timeout)
    if not isinstance(offline, bool):
        raise ValueError("offline 必须是布尔值")
    remote = await maybe_run_remote(
        "doctor",
        host=host,
        local=local,
        flags={"--offline": offline, "--home": home, "--socket": socket_path, "--timeout": seconds},
    )
    if remote is not None:
        return remote
    home_dir = Path(home).expanduser().resolve() if home is not None else Path.home().resolve()
    gemini_dir = home_dir / ".gemini"
    checks: list[dict[str, Any]] = []

    if gemini_dir.is_symlink() and not gemini_dir.exists():
        checks.append({"name": "gemini-home", "ok": False, "detail": f"broken symlink: {gemini_dir}"})
    elif not gemini_dir.exists():
        checks.append({"name": "gemini-home", "ok": False, "detail": f"missing directory: {gemini_dir}"})
    else:
        checks.append({"name": "gemini-home", "ok": True, "detail": f"realpath={gemini_dir.resolve()}"})

    ok_cfg, msg_cfg = _check_json_file(gemini_dir / "config/config.json")
    checks.append({"name": "config-json", "ok": ok_cfg, "detail": msg_cfg})

    ok_mcp, msg_mcp = _check_json_file(gemini_dir / "config/mcp_config.json", allow_empty=True)
    checks.append({"name": "mcp-config", "ok": ok_mcp, "detail": msg_mcp})

    ok_plg, msg_plg = _check_plugins(gemini_dir / "config/plugins")
    checks.append({"name": "plugins", "ok": ok_plg, "detail": msg_plg})

    ok_sk, msg_sk = _check_skill_roots(home_dir)
    checks.append({"name": "skill-roots", "ok": ok_sk, "detail": msg_sk})

    monitor_dir = _resolve_monitor_data_dir(home, home_dir) / "monitor"
    ok_mon_cfg, msg_mon_cfg = _check_json_file(monitor_dir / "config.json")
    checks.append({"name": "monitor-config", "ok": ok_mon_cfg, "detail": msg_mon_cfg})

    ok_mon_susp, msg_mon_susp = _check_json_file(monitor_dir / "suspended.json", expected_types=(dict, list))
    checks.append({"name": "monitor-suspended", "ok": ok_mon_susp, "detail": msg_mon_susp})

    bridge_health: dict[str, Any] | None = None
    if not offline:
        bridge_health = await call_bridge("health", socket_path=socket_path, timeout=seconds)
        if bridge_health.get("ok"):
            mon_avail = bool(bridge_health.get("monitor_available", False))
            mon_active = bridge_health.get("monitors_active", 0)
            checks.append({
                "name": "app-bridge",
                "ok": True,
                "detail": f"sidecar healthy (monitor_available={mon_avail}, monitors_active={mon_active})",
            })
        else:
            err = bridge_health.get("error") or bridge_health.get("error_code") or "unavailable"
            checks.append({"name": "app-bridge", "ok": False, "detail": str(err)})

    failed = [c["name"] for c in checks if not c["ok"]]
    out: dict[str, Any] = {
        "ok": not failed,
        "offline": offline,
        "checks": checks,
        "failed": failed,
    }
    if bridge_health is not None:
        out["health"] = bridge_health
        out["monitor_available"] = bool(bridge_health.get("monitor_available", False))
        out["monitors_active"] = bridge_health.get("monitors_active", 0) if bridge_health.get("ok") else None
    if failed:
        out["error_code"] = "doctor-failed"
        out["error"] = f"checks failed: {', '.join(failed)}"
    return out


def _resolve_app_path(app_path: str | Path | None) -> Path | None:
    if app_path is not None:
        p = Path(app_path).expanduser()
        return p if p.exists() else None
    for cand in DEFAULT_APP_CANDIDATES:
        if cand.exists():
            return cand
    return None


def _is_app_running(app_path: Path) -> bool:
    pattern = f"{app_path}/Contents/MacOS/Antigravity"
    res = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True)
    return res.returncode == 0 and bool(res.stdout.strip())


def _quit_app(bundle_id: str = DEFAULT_BUNDLE_ID) -> tuple[bool, str]:
    res = subprocess.run(
        ["osascript", "-e", f'tell application id "{bundle_id}" to quit'],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        return True, ""
    return False, (res.stderr or res.stdout).strip()


def _launch_app(app_path: Path) -> tuple[bool, str]:
    res = subprocess.run(["open", "-a", str(app_path)], capture_output=True, text=True)
    if res.returncode == 0:
        return True, ""
    return False, (res.stderr or res.stdout).strip()


async def _run_restart_flow(
    *,
    request_id: str,
    status_path: Path,
    app_path: Path,
    before: str | None,
    timeout: float,
    quit_timeout: float,
    socket_path: str | Path | None,
    home: str | Path | None,
    skip_doctor: bool,
    is_running_fn: Callable[[Path], bool] = _is_app_running,
    quit_fn: Callable[[], tuple[bool, str]] = _quit_app,
    launch_fn: Callable[[Path], tuple[bool, str]] = _launch_app,
    health_fn: Callable[..., Any] | None = None,
    bridge_fn: Callable[..., Any] | None = None,
    poll_interval: float = 0.5,
) -> dict[str, Any]:
    started = time.time()
    state: dict[str, Any] = {
        "ok": False,
        "request_id": request_id,
        "phase": "starting",
        "app_path": str(app_path),
        "started_at": started,
        "finished_at": None,
        "status_file": str(status_path),
    }

    def save(phase: str, **extra: Any) -> dict[str, Any]:
        state["phase"] = phase
        state.update(extra)
        _write_status(status_path, state)
        return state

    async def best_effort_bridge(op: str) -> dict[str, Any] | None:
        fn = bridge_fn
        if fn is None:
            # Skip touching the default user bridge socket when tests inject fake health hooks without socket_path.
            if socket_path is None and health_fn is not None:
                return None
            fn = call_bridge
        try:
            resp = await fn(op, {}, socket_path=socket_path, timeout=10.0)
        except Exception as exc:
            return {"ok": False, "error_code": "bridge-error", "error": str(exc)}
        return resp if isinstance(resp, dict) else {"ok": False, "error_code": "invalid-bridge-response"}

    save("starting")

    if not skip_doctor:
        save("doctor")
        doc = await doctor(home=home, offline=True)
        if not doc.get("ok"):
            return save(
                "doctor_failed",
                ok=False,
                finished_at=time.time(),
                error_code="doctor-failed",
                error=doc.get("error", "offline doctor failed"),
                doctor=doc,
            )

    monitors_prepared = False
    if is_running_fn(app_path):
        prep = await best_effort_bridge("monitor_restart_prepare")
        if prep is not None and prep.get("ok"):
            monitors_prepared = True
            suspended = prep.get("suspended")
            state["monitors_suspended"] = suspended if isinstance(suspended, list) else []
        else:
            state["monitors_suspended"] = []
        save("quitting")
        q_ok, q_err = quit_fn()
        if not q_ok:
            if monitors_prepared:
                state["monitors_abort_recovery"] = await best_effort_bridge("monitor_restart_abort")
            return save(
                "quit_failed",
                ok=False,
                finished_at=time.time(),
                error_code="quit-failed",
                error=q_err or "osascript quit failed",
            )
        save("waiting_exit")
        deadline = time.monotonic() + quit_timeout
        while is_running_fn(app_path):
            if time.monotonic() >= deadline:
                if monitors_prepared:
                    state["monitors_abort_recovery"] = await best_effort_bridge("monitor_restart_abort")
                return save(
                    "quit_timeout",
                    ok=False,
                    timed_out=True,
                    finished_at=time.time(),
                    error_code="quit-timeout",
                    error=f"Antigravity did not exit within {quit_timeout}s",
                )
            await asyncio.sleep(poll_interval)
    else:
        state["monitors_suspended"] = []

    if before:
        save("before_hook", before=before)
        shell = shutil.which("sh") or "/bin/sh"
        res = subprocess.run([shell, "-c", before], capture_output=True, text=True)
        if res.returncode != 0:
            if monitors_prepared:
                state["monitors_abort_recovery"] = await best_effort_bridge("monitor_restart_abort")
            return save(
                "before_hook_failed",
                ok=False,
                finished_at=time.time(),
                before_exit_code=res.returncode,
                before_stderr=res.stderr.strip()[-1000:],
                error_code="before-hook-failed",
                error=f"--before exited with code {res.returncode}",
            )
        state["before_exit_code"] = 0

    save("launching")
    l_ok, l_err = launch_fn(app_path)
    if not l_ok:
        return save(
            "launch_failed",
            ok=False,
            finished_at=time.time(),
            error_code="launch-failed",
            error=l_err or "open -a failed",
        )

    save("waiting_ready")
    check_health = health_fn or (lambda: call_bridge("health", socket_path=socket_path, timeout=5))
    deadline = time.monotonic() + timeout
    last_health: dict[str, Any] | None = None
    while True:
        try:
            last_health = await check_health()
        except Exception as exc:
            last_health = {"ok": False, "error": str(exc)}
        if isinstance(last_health, dict) and last_health.get("ok"):
            return save(
                "succeeded",
                ok=True,
                finished_at=time.time(),
                health=last_health,
                monitors_active_after=last_health.get("monitors_active"),
            )
        if time.monotonic() >= deadline:
            return save(
                "ready_timeout",
                ok=False,
                timed_out=True,
                finished_at=time.time(),
                error_code="ready-timeout",
                error=f"app-bridge did not become healthy within {timeout}s",
                health=last_health,
            )
        await asyncio.sleep(poll_interval)


async def restart(
    *,
    app_path: str | Path | None = None,
    before: str | None = None,
    detach: bool = False,
    timeout: float = 90,
    quit_timeout: float = 30,
    socket_path: str | Path | None = None,
    home: str | Path | None = None,
    state_dir: str | Path | None = None,
    skip_doctor: bool = False,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """安全重启 Antigravity 桌面 App：离线自检、优雅退出、可选前置命令、重新拉起并等待 Sidecar 就绪。"""
    if not isinstance(detach, bool):
        raise ValueError("detach 必须是布尔值")
    if not isinstance(skip_doctor, bool):
        raise ValueError("skip_doctor 必须是布尔值")
    remote = await maybe_run_remote(
        "restart",
        host=host,
        local=local,
        flags={
            "--app": app_path,
            "--before": before,
            "--detach": detach,
            "--timeout": timeout,
            "--quit-timeout": quit_timeout,
            "--socket": socket_path,
            "--home": home,
            "--state-dir": state_dir,
            "--skip-doctor": skip_doctor,
        },
    )
    if remote is not None:
        return remote
    if sys.platform != "darwin":
        return {"ok": False, "error_code": "unsupported-platform", "error": "restart is only supported on macOS"}
    if timeout <= 0 or quit_timeout <= 0:
        return {"ok": False, "error_code": "invalid-argument", "error": "timeout and quit_timeout must be > 0"}
    resolved_app = _resolve_app_path(app_path)
    if resolved_app is None:
        return {"ok": False, "error_code": "target-not-found", "error": "Antigravity.app not found"}

    request_id = str(uuid.uuid4())
    status_path = _status_file(state_dir)

    if detach:
        if not skip_doctor:
            doc = await doctor(home=home, offline=True, local=True)
            if not doc.get("ok"):
                return {
                    "ok": False,
                    "request_id": request_id,
                    "phase": "doctor_failed",
                    "error_code": "doctor-failed",
                    "error": doc.get("error", "offline doctor failed"),
                    "doctor": doc,
                }
        initial = {
            "ok": False,
            "detached": True,
            "request_id": request_id,
            "phase": "scheduled",
            "app_path": str(resolved_app),
            "started_at": time.time(),
            "finished_at": None,
            "status_file": str(status_path),
        }
        _write_status(status_path, initial)
        cmd = [
            sys.executable,
            "-m",
            "agy_use._lifecycle",
            "--request-id",
            request_id,
            "--app",
            str(resolved_app),
            "--timeout",
            str(timeout),
            "--quit-timeout",
            str(quit_timeout),
            "--skip-doctor",
        ]
        if before:
            cmd.extend(["--before", before])
        if socket_path is not None:
            cmd.extend(["--socket", str(socket_path)])
        if home is not None:
            cmd.extend(["--home", str(home)])
        if state_dir is not None:
            cmd.extend(["--state-dir", str(state_dir)])
        env = dict(os.environ)
        pkg_src = str(Path(__file__).resolve().parents[1])
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{pkg_src}:{existing_pp}" if existing_pp else pkg_src
        subprocess.Popen(
            cmd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        return {
            "ok": True,
            "detached": True,
            "request_id": request_id,
            "phase": "scheduled",
            "status_file": str(status_path),
        }

    return await _run_restart_flow(
        request_id=request_id,
        status_path=status_path,
        app_path=resolved_app,
        before=before,
        timeout=timeout,
        quit_timeout=quit_timeout,
        socket_path=socket_path,
        home=home,
        skip_doctor=skip_doctor,
    )


async def restart_status(
    *,
    request_id: str | None = None,
    state_dir: str | Path | None = None,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """读取最近一次 Antigravity 重启的阶段、结果与错误信息。"""
    remote = await maybe_run_remote(
        "restart-status",
        host=host,
        local=local,
        flags={"--request-id": request_id, "--state-dir": state_dir},
    )
    if remote is not None:
        return remote
    status_path = _status_file(state_dir)
    if not status_path.is_file():
        return {
            "ok": False,
            "error_code": "target-not-found",
            "error": f"no restart status recorded at {status_path}",
            "status_file": str(status_path),
        }
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error_code": "invalid-state", "error": str(exc), "status_file": str(status_path)}
    if request_id and data.get("request_id") != request_id:
        return {
            "ok": False,
            "error_code": "target-not-found",
            "error": f"latest restart is {data.get('request_id')}, not {request_id}",
            "latest": data,
        }
    return data


def _worker_main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--request-id", required=True)
    p.add_argument("--app", dest="app_path", required=True)
    p.add_argument("--before")
    p.add_argument("--timeout", type=float, default=90)
    p.add_argument("--quit-timeout", type=float, default=30)
    p.add_argument("--socket", dest="socket_path")
    p.add_argument("--home")
    p.add_argument("--state-dir")
    p.add_argument("--skip-doctor", action="store_true")
    a = p.parse_args(argv)
    res = asyncio.run(
        _run_restart_flow(
            request_id=a.request_id,
            status_path=_status_file(a.state_dir),
            app_path=Path(a.app_path),
            before=a.before,
            timeout=a.timeout,
            quit_timeout=a.quit_timeout,
            socket_path=a.socket_path,
            home=a.home,
            skip_doctor=a.skip_doctor,
        )
    )
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_worker_main())
