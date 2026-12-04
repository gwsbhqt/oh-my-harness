"""Async completion notification watcher for agy-use send/new --notify."""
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

from ._remote import maybe_run_remote


def _default_watch_dir() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local/state"
    return base / "agy-use/notify-watches"


def _watch_dir(state_dir: str | Path | None) -> Path:
    return Path(state_dir).expanduser() / "notify-watches" if state_dir is not None else _default_watch_dir()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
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


def resolve_notify_target(spec: str, *, env: dict[str, str] | None = None) -> tuple[str, str]:
    """Parse --notify target into (kind, target_id) where kind is 'agy' or 'dsh'."""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("notify 目标不能为空")
    raw = spec.strip()
    environ = env if env is not None else os.environ
    if raw == "self":
        agy_cid = (environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
        if agy_cid:
            return ("agy", agy_cid)
        dsh_sid = (environ.get("DSH_SESSION_ID") or "").strip()
        if dsh_sid:
            return ("dsh", dsh_sid)
        raise ValueError(
            "notify='self' 需要 ANTIGRAVITY_CONVERSATION_ID 或 DSH_SESSION_ID 环境变量；"
            "在 REPL 内核或会话外请显式传入 agy:<UUID> 或 dsh:<会话ID>"
        )
    if raw.startswith("agy:"):
        target = raw[4:].strip()
        if not target:
            raise ValueError("notify='agy:' 缺少会话编号")
        return ("agy", target)
    if raw.startswith("dsh:"):
        target = raw[4:].strip()
        if not target:
            raise ValueError("notify='dsh:' 缺少会话编号")
        return ("dsh", target)
    return ("agy", raw)


def _format_notice(watch_id: str, source_cid: str, waited: dict[str, Any], *, source_host: str | None = None) -> str:
    ok = bool(waited.get("ok"))
    status = str(waited.get("status") or ("completed" if ok else "failed"))
    timed_out = bool(waited.get("timed_out"))
    host_tag = f"（host={source_host}）" if source_host else ""
    header = f"[agy-use notify] 会话 {source_cid}{host_tag} 已结束（status={status}, ok={ok}, timed_out={timed_out}, watch_id={watch_id}）"
    lines = [header]
    reply = waited.get("reply")
    if isinstance(reply, str) and reply.strip():
        snippet = reply.strip()
        if len(snippet) > 400:
            snippet = snippet[:400] + "…"
        lines.append(f"回复摘要：{snippet}")
    err = waited.get("error") or waited.get("error_code")
    if err and not ok:
        lines.append(f"错误：{err}")
    diag = waited.get("diagnosis")
    if isinstance(diag, dict) and diag.get("reason"):
        lines.append(f"诊断：{diag.get('reason')}")
    return "\n".join(lines)


async def _deliver_agy(target_id: str, message: str, *, socket_path: str | Path | None = None) -> dict[str, Any]:
    from . import send as agy_send

    return await agy_send(
        target_id,
        message,
        wait_receipt=True,
        timeout=30,
        socket_path=socket_path,
        local=True,
    )


async def _deliver_dsh(target_id: str, message: str) -> dict[str, Any]:
    dsh_bin = shutil.which("dsh-use") or str(Path.home() / ".local/bin/dsh-use")
    proc = await asyncio.create_subprocess_exec(
        dsh_bin,
        "--local",
        "send",
        target_id,
        message,
        "--json",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=30)
    out = out_b.decode("utf-8", "ignore").strip()
    err = err_b.decode("utf-8", "ignore").strip()
    if out:
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"ok": proc.returncode == 0, "exit_code": proc.returncode, "stdout": out[-400:], "stderr": err[-400:]}


async def _run_notify_worker(
    watch_file: Path,
    *,
    wait_fn: Callable[..., Any] | None = None,
    deliver_agy_fn: Callable[..., Any] | None = None,
    deliver_dsh_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    state = json.loads(watch_file.read_text(encoding="utf-8"))
    state["phase"] = "waiting"
    _write_json_atomic(watch_file, state)

    source_host = state.get("source_host")
    if wait_fn is None:
        from . import wait as agy_wait

        async def _default_wait() -> dict[str, Any]:
            return await agy_wait(
                state["source_conversation_id"],
                since_step=state.get("since_step"),
                since_time=state.get("since_time"),
                expected_prompt=state.get("prompt"),
                allow_user_input=bool(state.get("allow_user_input")),
                timeout=float(state.get("notify_timeout", 1800)),
                poll_interval=float(state.get("poll_interval", 1.0)),
                socket_path=state.get("socket_path"),
                host=source_host,
                local=(source_host is None),
            )

        wait_call = _default_wait
    else:
        wait_call = lambda: wait_fn(state)

    try:
        waited = await wait_call()
    except Exception as exc:
        waited = {"ok": False, "status": "wait-error", "error": str(exc)}

    state["phase"] = "delivering"
    state["wait_outcome"] = {
        "ok": waited.get("ok"),
        "status": waited.get("status"),
        "timed_out": waited.get("timed_out"),
        "error_code": waited.get("error_code"),
    }
    _write_json_atomic(watch_file, state)

    notice = _format_notice(state["watch_id"], state["source_conversation_id"], waited, source_host=source_host)
    kind = state["notify_kind"]
    target = state["notify_target"]
    local_socket = None if source_host else state.get("socket_path")
    try:
        if kind == "dsh":
            dsh_fn = deliver_dsh_fn or _deliver_dsh
            delivery = await dsh_fn(target, notice)
        else:
            agy_fn = deliver_agy_fn or (lambda tid, msg: _deliver_agy(tid, msg, socket_path=local_socket))
            delivery = await agy_fn(target, notice)
    except Exception as exc:
        delivery = {"ok": False, "error": str(exc)}

    delivered = bool(isinstance(delivery, dict) and delivery.get("ok"))
    state["phase"] = "delivered" if delivered else "delivery_failed"
    state["ok"] = delivered
    state["finished_at"] = time.time()
    state["delivery"] = delivery
    _write_json_atomic(watch_file, state)
    return state


def _spawn_watch_process(wfile: Path) -> None:
    env = dict(os.environ)
    pkg_src = str(Path(__file__).resolve().parents[1])
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_src}:{existing_pp}" if existing_pp else pkg_src
    subprocess.Popen(
        [sys.executable, "-m", "agy_use._notify", "--watch-file", str(wfile)],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )


def schedule_notify_watch(
    *,
    source_conversation_id: str,
    since_step: int | None,
    since_time: str | None,
    prompt: str,
    allow_user_input: bool,
    notify_kind: str,
    notify_target: str,
    notify_timeout: float = 1800,
    poll_interval: float = 1.0,
    socket_path: str | Path | None = None,
    state_dir: str | Path | None = None,
    source_host: str | None = None,
) -> dict[str, Any]:
    watch_id = str(uuid.uuid4())
    wfile = _watch_dir(state_dir) / f"{watch_id}.json"
    record = {
        "ok": False,
        "watch_id": watch_id,
        "phase": "scheduled",
        "source_conversation_id": source_conversation_id,
        "source_host": source_host,
        "since_step": since_step,
        "since_time": since_time,
        "prompt": prompt,
        "allow_user_input": allow_user_input,
        "notify_kind": notify_kind,
        "notify_target": notify_target,
        "notify_timeout": notify_timeout,
        "poll_interval": poll_interval,
        "socket_path": str(socket_path) if socket_path is not None else None,
        "created_at": time.time(),
        "finished_at": None,
        "watch_file": str(wfile),
    }
    _write_json_atomic(wfile, record)
    _spawn_watch_process(wfile)
    out = {
        "scheduled": True,
        "watch_id": watch_id,
        "kind": notify_kind,
        "target": notify_target,
        "watch_file": str(wfile),
    }
    if source_host is not None:
        out["source_host"] = source_host
    return out


async def notify_status(
    watch_id: str | None = None,
    *,
    state_dir: str | Path | None = None,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    """查询指定或最近一次异步完成回调（--notify）的等待与投递状态。"""
    pos = (watch_id,) if watch_id else ()
    remote = await maybe_run_remote(
        "notify-status",
        *pos,
        host=host,
        local=local,
        flags={"--state-dir": state_dir},
    )
    if remote is not None:
        return remote
    wdir = _watch_dir(state_dir)
    if watch_id:
        path = wdir / f"{watch_id}.json"
        if not path.is_file():
            return {"ok": False, "error_code": "target-not-found", "error": f"watch {watch_id} not found"}
        return json.loads(path.read_text(encoding="utf-8"))
    if not wdir.is_dir():
        return {"ok": False, "error_code": "target-not-found", "error": "no notify watches recorded"}
    files = sorted(wdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return {"ok": False, "error_code": "target-not-found", "error": "no notify watches recorded"}
    return json.loads(files[0].read_text(encoding="utf-8"))


def _worker_main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--watch-file", required=True)
    a = p.parse_args(argv)
    res = asyncio.run(_run_notify_worker(Path(a.watch_file)))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_worker_main())
