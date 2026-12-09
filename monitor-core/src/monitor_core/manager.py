"""Runtime manager for supervised background process monitors."""

from __future__ import annotations

import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from typing import Any, Awaitable, Callable
import uuid

from monitor_core.config import (
    MonitorConfig,
    config_to_dict,
    load_config,
    reset_config as reset_monitor_config,
    update_config_dict,
)
from monitor_core.formatting import (
    DEFAULT_NOTICE_PREFIX,
    format_exit_notice,
    format_idle_stopped_notice,
    format_output_notice,
    format_resumed_notice,
    format_throttled_notice,
    make_inbox_entry,
)
from monitor_core.inbox import append_inbox
from monitor_core.models import (
    ACTIVE_STATUSES,
    DELIVERY_MODES,
    MonitorSpec,
    MonitorState,
    NOTIFY_ON_EXIT_MODES,
    OutputLine,
    RESTART_POLICIES,
    WAKING_DELIVERY_MODES,
    validate_monitor_persistence,
)
from monitor_core.stream import (
    IncrementalLineReader,
    build_remote_ssh_argv,
    open_monitor_log,
    read_log_tail,
    terminate_process_group,
    truncate_line,
)


DeliverFn = Callable[[str, str, str, str], Awaitable[dict[str, Any]]]
CheckOwnerFn = Callable[[str], Awaitable[dict[str, Any]]]


class _MonitorRuntime:
    """Internal async runtime bindings for a single MonitorState."""

    def __init__(self, state: MonitorState) -> None:
        self.state = state
        self.proc: asyncio.subprocess.Process | None = None
        self.run_task: asyncio.Task[None] | None = None
        self.delivery_task: asyncio.Task[None] | None = None
        self.queue_event = asyncio.Event()
        self.wake_event = asyncio.Event()
        self.respawn_event = asyncio.Event()
        self.delivery_lock = asyncio.Lock()
        self.manual_restart_requested = False
        self.force_inbox_flush = False


def _err(error_code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error_code": error_code, "error": message, **extra}


def _validate_patterns(patterns: list[str] | None, field_name: str) -> list[str]:
    if patterns is None:
        return []
    if not isinstance(patterns, list):
        raise ValueError(f"{field_name} must be a list of regex strings")
    validated: list[str] = []
    for raw in patterns:
        if not isinstance(raw, str):
            raise ValueError(f"{field_name} entries must be strings")
        try:
            re.compile(raw)
        except re.error as exc:
            raise ValueError(f"Invalid regex in {field_name} ({raw!r}): {exc}") from exc
        validated.append(raw)
    return validated


def _validate_lines(lines: list[str] | None, field_name: str) -> list[str]:
    if lines is None:
        return []
    if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
        raise ValueError(f"{field_name} must be a list of strings")
    return list(lines)


def _derive_label(description: str | None, command: str) -> str:
    if isinstance(description, str) and description.strip():
        return description.strip()
    first_line = command.strip().splitlines()[0] if command.strip() else "monitor"
    return first_line if len(first_line) <= 80 else first_line[:77] + "..."


class MonitorManager:
    """Manage background stdout-monitored commands across conversations."""

    def __init__(
        self,
        data_dir: Path,
        *,
        deliver_fn: DeliverFn | None = None,
        check_owner_fn: CheckOwnerFn | None = None,
        notice_prefix: str = DEFAULT_NOTICE_PREFIX,
        host_label: str = "host",
    ) -> None:
        self.data_dir = Path(data_dir)
        self._deliver_fn = deliver_fn
        self._check_owner_fn = check_owner_fn
        self._notice_prefix = notice_prefix
        self._host_label = host_label
        self._config: MonitorConfig = load_config(self.data_dir)
        self._runtimes: dict[str, _MonitorRuntime] = {}
        self._shutting_down = False
        self._followup_poll_seconds = 0.05

    def _suspended_path(self) -> Path:
        return self.data_dir / "monitor" / "suspended.json"

    def _resolve_log_dir(self) -> Path:
        if self._config.log_dir.strip():
            return Path(self._config.log_dir).expanduser()
        return self.data_dir / "monitor" / "logs"

    def _get_runtime(self, monitor_id: str, conversation_id: str | None = None) -> _MonitorRuntime | None:
        rt = self._runtimes.get(monitor_id)
        if rt is None:
            return None
        if conversation_id is not None and rt.state.spec.conversation_id != conversation_id:
            return None
        return rt

    async def start(
        self,
        *,
        conversation_id: str,
        command: str,
        description: str | None = None,
        workdir: str | None = None,
        persistent: bool = True,
        timeout_ms: int | None = None,
        restart: str | None = None,
        delivery: str | None = None,
        ignore_stdout_lines: list[str] | None = None,
        ignore_stdout_patterns: list[str] | None = None,
        match_stdout_patterns: list[str] | None = None,
        coalesce_ms: int | None = None,
        notify_on_exit: str | None = None,
        quiet: bool = False,
        host: str | None = None,
        allow_duplicate: bool = True,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if self._shutting_down:
            return _err("shutting-down", "MonitorManager is shutting down")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            return _err("invalid-argument", "conversation_id is required")
        if not isinstance(command, str) or not command.strip():
            return _err("invalid-argument", "command is required")

        conv_id = conversation_id.strip()
        eff_host = host.strip() if isinstance(host, str) and host.strip() else None
        eff_workdir = workdir.strip() if isinstance(workdir, str) and workdir.strip() else None
        eff_delivery = self._config.delivery if delivery is None else delivery
        eff_restart = self._config.restart if restart is None else restart
        eff_notify = self._config.notify_on_exit if notify_on_exit is None else notify_on_exit
        eff_coalesce = self._config.coalesce_ms if coalesce_ms is None else coalesce_ms
        eff_timeout = self._config.default_timeout_ms if timeout_ms is None else timeout_ms

        if eff_delivery not in DELIVERY_MODES:
            return _err("invalid-argument", f"delivery must be one of {DELIVERY_MODES}")
        if eff_restart not in RESTART_POLICIES:
            return _err("invalid-argument", f"restart must be one of {RESTART_POLICIES}")
        if eff_notify not in NOTIFY_ON_EXIT_MODES:
            return _err("invalid-argument", f"notify_on_exit must be one of {NOTIFY_ON_EXIT_MODES}")
        if type(eff_coalesce) is not int or eff_coalesce < 0:
            return _err("invalid-argument", "coalesce_ms must be a non-negative integer")
        if type(eff_timeout) is not int or eff_timeout < 0 or eff_timeout > self._config.max_timeout_ms:
            return _err(
                "invalid-argument",
                f"timeout_ms must be between 0 and {self._config.max_timeout_ms}",
            )
        if not isinstance(persistent, bool) or not isinstance(quiet, bool) or not isinstance(allow_duplicate, bool):
            return _err("invalid-argument", "persistent, quiet, and allow_duplicate must be booleans")
        persistence_err = validate_monitor_persistence(
            persistent=persistent,
            delivery=eff_delivery,
            notify_on_exit=notify_on_exit,
            default_delivery=self._config.delivery,
        )
        if persistence_err:
            return _err("invalid-argument", persistence_err)

        if env is not None:
            if not isinstance(env, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and "=" not in k and "\0" not in k and "\0" not in v
                for k, v in env.items()
            ):
                return _err("invalid-argument", "env must be a dict of valid string key/value pairs")
            env_copy = dict(env)
        else:
            env_copy = None

        try:
            ign_lines = _validate_lines(ignore_stdout_lines, "ignore_stdout_lines")
            ign_patterns = _validate_patterns(ignore_stdout_patterns, "ignore_stdout_patterns")
            mat_patterns = _validate_patterns(match_stdout_patterns, "match_stdout_patterns")
        except ValueError as exc:
            code = "invalid-regex" if "regex" in str(exc).lower() else "invalid-argument"
            return _err(code, str(exc))

        if eff_workdir and not eff_host and not Path(eff_workdir).is_dir():
            return _err("invalid-workdir", f"Working directory does not exist: {eff_workdir}")

        active_for_conv = [
            rt for rt in self._runtimes.values()
            if rt.state.spec.conversation_id == conv_id and rt.state.status in ACTIVE_STATUSES
        ]
        if len(active_for_conv) >= self._config.max_monitors_per_conversation:
            return _err(
                "too-many-monitors",
                f"Conversation {conv_id} reached limit of {self._config.max_monitors_per_conversation} active monitors",
            )

        if not allow_duplicate:
            for existing in active_for_conv:
                es = existing.state.spec
                if es.command == command and es.workdir == eff_workdir and es.host == eff_host:
                    return _err(
                        "duplicate-monitor",
                        f"Active monitor {es.id} already runs the same command",
                        existing_monitor_id=es.id,
                    )

        monitor_id = f"mon_{secrets.token_hex(6)}"
        log_path = self._resolve_log_dir() / f"{monitor_id}-{uuid.uuid4().hex}.log"
        spec = MonitorSpec(
            id=monitor_id,
            conversation_id=conv_id,
            label=_derive_label(description, command),
            command=command,
            workdir=eff_workdir,
            host=eff_host,
            persistent=persistent,
            timeout_ms=eff_timeout,
            restart=eff_restart,
            delivery=eff_delivery,
            ignore_stdout_lines=ign_lines,
            ignore_stdout_patterns=ign_patterns,
            match_stdout_patterns=mat_patterns,
            coalesce_ms=eff_coalesce,
            notify_on_exit=eff_notify,
            quiet=quiet,
            env=env_copy,
            log_path=str(log_path),
        )
        return await self._start_from_spec(spec)

    async def _start_from_spec(self, spec: MonitorSpec, *, restarts: int = 0) -> dict[str, Any]:
        log_path = Path(spec.log_path)
        state = MonitorState(
            spec=spec,
            log_path=log_path,
            history=deque(maxlen=self._config.history_lines),
            status="starting",
            restarts=restarts,
            started_at=time.time(),
        )
        state.compile_filters()
        rt = _MonitorRuntime(state)
        try:
            proc = await self._spawn_process(spec, log_path)
        except Exception as exc:
            return _err("spawn-failed", f"Failed to start monitor command: {exc}")

        rt.proc = proc
        state.pid = proc.pid
        state.status = "running"
        state.run_started_at = time.monotonic()
        self._runtimes[spec.id] = rt
        rt.delivery_task = asyncio.create_task(self._delivery_loop(rt), name=f"monitor-deliver-{spec.id}")
        rt.run_task = asyncio.create_task(self._run_loop(rt), name=f"monitor-run-{spec.id}")
        return {"ok": True, "id": spec.id, "monitor": state.to_summary_dict()}

    async def _spawn_process(self, spec: MonitorSpec, log_path: Path) -> asyncio.subprocess.Process:
        log_fd = open_monitor_log(log_path)
        try:
            if spec.host:
                argv = build_remote_ssh_argv(
                    spec.command,
                    spec.host,
                    workdir=spec.workdir,
                    env=spec.env,
                )
                return await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=log_fd,
                    start_new_session=True,
                )
            spawn_env = os.environ.copy()
            if spec.env:
                spawn_env.update(spec.env)
            return await asyncio.create_subprocess_exec(
                "bash",
                "-c",
                spec.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=log_fd,
                cwd=spec.workdir,
                env=spawn_env,
                start_new_session=True,
            )
        finally:
            os.close(log_fd)

    def _line_matches(self, state: MonitorState, raw_line: str) -> bool:
        if raw_line in state.ignore_lines_set:
            return False
        if any(rx.search(raw_line) for rx in state.ignore_regexes):
            return False
        if state.match_regexes and not any(rx.search(raw_line) for rx in state.match_regexes):
            return False
        return True

    def _record_line(self, rt: _MonitorRuntime, raw_line: str) -> None:
        state = rt.state
        state.total_lines += 1
        now = time.time()
        state.last_line_at = now
        matched = self._line_matches(state, raw_line)
        text = truncate_line(raw_line, self._config.max_line_bytes)
        state.history.append(OutputLine(seq=state.total_lines, text=text, timestamp=now, matched=matched))
        if matched and not state.spec.quiet and not state.paused and not state.throttled:
            state.pending_lines.append((state.total_lines, text))
            rt.queue_event.set()

    async def _read_stdout_until_eof(self, rt: _MonitorRuntime, proc: asyncio.subprocess.Process) -> None:
        reader = IncrementalLineReader()
        stdout = proc.stdout
        if stdout is None:
            return
        while True:
            chunk = await stdout.read(65536)
            if not chunk:
                break
            for line in reader.feed(chunk):
                self._record_line(rt, line)
        for line in reader.flush():
            self._record_line(rt, line)

    async def _check_owner_state(self, conv_id: str) -> dict[str, Any]:
        if self._check_owner_fn is None:
            return {"exists": True, "archived": False, "run_state": "RUN_STATE_IDLE"}
        try:
            res = await self._check_owner_fn(conv_id)
        except Exception:
            return {"exists": True, "archived": False, "run_state": "RUN_STATE_RUNNING"}
        if not isinstance(res, dict):
            return {"exists": True, "archived": False, "run_state": "RUN_STATE_IDLE"}
        return res

    async def _deliver_notice(
        self,
        rt: _MonitorRuntime,
        event: str,
        title: str,
        body: str,
        mode: str,
        *,
        force_inbox: bool = False,
    ) -> bool:
        state = rt.state
        conv_id = state.spec.conversation_id
        if force_inbox or mode == "inject" or self._deliver_fn is None:
            entry = make_inbox_entry(state.spec.id, state.spec.label, event, title, body)
            await asyncio.to_thread(append_inbox, self.data_dir, conv_id, entry)
            return True

        owner = await self._check_owner_state(conv_id)
        if not owner.get("exists") or owner.get("archived"):
            await self._auto_kill_owner_gone(rt)
            return False

        try:
            await self._deliver_fn(conv_id, title, body, mode)
            return True
        except Exception:
            return False

    async def _auto_kill_owner_gone(self, rt: _MonitorRuntime) -> None:
        state = rt.state
        if state.suppress_restart and state.stop_reason == "owner_archived":
            return
        state.suppress_restart = True
        state.suppress_exit_notice = True
        state.stop_reason = "owner_archived"
        state.pending_lines.clear()
        rt.wake_event.set()
        if rt.proc is not None and rt.proc.returncode is None:
            await terminate_process_group(rt.proc, self._config.grace_ms)

    def _pop_notice_batch(self, state: MonitorState) -> list[tuple[int, str]]:
        batch: list[tuple[int, str]] = []
        used_bytes = 0
        max_lines = self._config.max_lines_per_notice
        max_bytes = self._config.max_bytes_per_notice
        while state.pending_lines and len(batch) < max_lines:
            seq, text = state.pending_lines[0]
            line_bytes = len(text.encode("utf-8")) + (1 if batch else 0)
            if batch and used_bytes + line_bytes > max_bytes:
                break
            state.pending_lines.popleft()
            batch.append((seq, text))
            used_bytes += line_bytes
        return batch

    def _check_flood_and_record(self, state: MonitorState) -> bool:
        """Return True if delivery is allowed, or transition to throttled and return False."""
        if self._config.flood_max_notices <= 0 or self._config.flood_window_ms <= 0:
            return True
        now = time.monotonic()
        window_sec = self._config.flood_window_ms / 1000.0
        cutoff = now - window_sec
        while state.notice_timestamps and state.notice_timestamps[0] < cutoff:
            state.notice_timestamps.popleft()
        if len(state.notice_timestamps) >= self._config.flood_max_notices:
            state.throttled = True
            return False
        state.notice_timestamps.append(now)
        return True

    async def _drain_pending_batches(self, rt: _MonitorRuntime, *, force_inbox: bool = False) -> None:
        state = rt.state
        async with rt.delivery_lock:
            while state.pending_lines:
                if state.stop_reason == "owner_archived":
                    state.pending_lines.clear()
                    return
                if not force_inbox and (state.paused or state.throttled or state.spec.quiet):
                    return

                if not force_inbox and state.spec.delivery == "followup" and self._check_owner_fn is not None:
                    while state.pending_lines:
                        if state.paused or state.throttled or state.spec.quiet:
                            return
                        if rt.force_inbox_flush:
                            force_inbox = True
                            break
                        owner = await self._check_owner_state(state.spec.conversation_id)
                        if not owner.get("exists") or owner.get("archived"):
                            await self._auto_kill_owner_gone(rt)
                            return
                        if owner.get("idle") is True or owner.get("run_state") == "RUN_STATE_IDLE":
                            break
                        await asyncio.sleep(self._followup_poll_seconds)

                if not state.pending_lines:
                    return

                if not force_inbox and not self._check_flood_and_record(state):
                    state.pending_lines.clear()
                    title, body = format_throttled_notice(
                        state.spec.id,
                        state.spec.label,
                        flood_max_notices=self._config.flood_max_notices,
                        flood_window_ms=self._config.flood_window_ms,
                        log_path=str(state.log_path),
                        notice_prefix=self._notice_prefix,
                    )
                    await self._deliver_notice(rt, "throttled", title, body, state.spec.delivery)
                    return

                batch = self._pop_notice_batch(state)
                if not batch:
                    return
                title, body = format_output_notice(
                    state.spec.id,
                    state.spec.label,
                    batch,
                    host=state.spec.host,
                    cwd=state.spec.workdir,
                    remaining_queued=len(state.pending_lines),
                    notice_prefix=self._notice_prefix,
                )
                ok = await self._deliver_notice(
                    rt,
                    "output",
                    title,
                    body,
                    state.spec.delivery,
                    force_inbox=force_inbox,
                )
                if not ok and state.stop_reason == "owner_archived":
                    return

    async def _delivery_loop(self, rt: _MonitorRuntime) -> None:
        state = rt.state
        try:
            while state.status in ACTIVE_STATUSES or state.pending_lines:
                await rt.queue_event.wait()
                rt.queue_event.clear()
                if state.status not in ACTIVE_STATUSES and not state.pending_lines:
                    break
                if state.spec.coalesce_ms > 0 and not rt.force_inbox_flush:
                    await asyncio.sleep(state.spec.coalesce_ms / 1000.0)
                if state.status not in ACTIVE_STATUSES:
                    # Exit handler drains remaining lines before emitting exit notice.
                    break
                await self._drain_pending_batches(rt, force_inbox=rt.force_inbox_flush)
        except asyncio.CancelledError:
            return

    def _should_notify_exit(self, state: MonitorState, final_status: str) -> bool:
        if state.suppress_exit_notice:
            return False
        policy = state.spec.notify_on_exit
        if policy == "never":
            return False
        if policy == "always":
            return True
        # "abnormal"
        return final_status in ("failed", "timed_out") or (
            state.exit_code is not None and state.exit_code != 0 and final_status not in ("killed", "idle_stopped")
        )

    async def _emit_exit_notice(self, rt: _MonitorRuntime, final_status: str) -> None:
        state = rt.state
        if not self._should_notify_exit(state, final_status):
            return
        stderr_tail: list[str] = []
        if final_status in ("failed", "timed_out") or (state.exit_code is not None and state.exit_code != 0):
            stderr_tail = read_log_tail(
                state.log_path,
                max_lines=self._config.stderr_tail_lines,
                max_line_bytes=self._config.max_line_bytes,
            )
        reason = state.kill_reason if final_status == "killed" else None
        title, body = format_exit_notice(
            state.spec.id,
            state.spec.label,
            final_status,
            exit_code=state.exit_code,
            lines_total=state.total_lines,
            restarts=state.restarts,
            log_path=str(state.log_path),
            stderr_tail=stderr_tail,
            reason=reason,
            notice_prefix=self._notice_prefix,
        )
        if state.spec.delivery == "followup" and self._check_owner_fn is not None:
            while True:
                owner = await self._check_owner_state(state.spec.conversation_id)
                if not owner.get("exists") or owner.get("archived"):
                    return
                if owner.get("idle") is True or owner.get("run_state") == "RUN_STATE_IDLE" or self._shutting_down:
                    break
                await asyncio.sleep(self._followup_poll_seconds)
        await self._deliver_notice(rt, "exit", title, body, state.spec.delivery)

    def _should_auto_restart(self, state: MonitorState, exit_code: int | None) -> bool:
        if state.suppress_restart or self._shutting_down:
            return False
        if state.spec.restart == "never":
            return False
        if state.spec.restart == "on-failure" and exit_code == 0:
            return False
        run_duration_ms = (time.monotonic() - state.run_started_at) * 1000.0
        if self._config.restart_reset_ms > 0 and run_duration_ms >= self._config.restart_reset_ms:
            state.consecutive_restarts = 0
        if self._config.restart_limit > 0 and state.consecutive_restarts >= self._config.restart_limit:
            return False
        return True

    async def _respawn_in_loop(self, rt: _MonitorRuntime, *, reset_backoff: bool) -> bool:
        """Attempt to spawn a replacement process; return False if spawning raised OSError."""
        state = rt.state
        if reset_backoff:
            state.consecutive_restarts = 0
            state.notice_timestamps.clear()
        try:
            new_proc = await self._spawn_process(state.spec, state.log_path)
        except OSError as exc:
            rt.proc = None
            state.pid = None
            state.exit_code = -1
            state.run_started_at = time.monotonic()
            state.kill_reason = str(exc)
            return False
        rt.proc = new_proc
        state.pid = new_proc.pid
        state.exit_code = None
        state.status = "running"
        state.run_started_at = time.monotonic()
        return True

    async def _run_loop(self, rt: _MonitorRuntime) -> None:
        state = rt.state
        deadline: float | None = (
            time.monotonic() + (state.spec.timeout_ms / 1000.0)
            if state.spec.timeout_ms > 0
            else None
        )
        try:
            while True:
                proc = rt.proc
                if proc is not None:
                    if deadline is not None and time.monotonic() >= deadline and not rt.manual_restart_requested:
                        state.suppress_restart = True
                        state.stop_reason = "timed_out"
                        await terminate_process_group(proc, self._config.grace_ms)
                        state.exit_code = proc.returncode
                        break

                    stdout_task = asyncio.create_task(self._read_stdout_until_eof(rt, proc))
                    timeout_task: asyncio.Task[None] | None = None
                    if deadline is not None:
                        remaining = max(0.0, deadline - time.monotonic())

                        async def _timeout_watcher(target: asyncio.subprocess.Process, wait_sec: float) -> None:
                            await asyncio.sleep(wait_sec)
                            if target.returncode is None and not rt.manual_restart_requested:
                                state.suppress_restart = True
                                state.stop_reason = "timed_out"
                                await terminate_process_group(target, self._config.grace_ms)

                        timeout_task = asyncio.create_task(_timeout_watcher(proc, remaining))

                    try:
                        await stdout_task
                        state.exit_code = await proc.wait()
                    finally:
                        if timeout_task is not None and not timeout_task.done():
                            timeout_task.cancel()
                            await asyncio.gather(timeout_task, return_exceptions=True)

                if rt.manual_restart_requested:
                    rt.manual_restart_requested = False
                    await self._drain_pending_batches(rt)
                    state.status = "restarting"
                    state.restarts += 1
                    spawned = await self._respawn_in_loop(rt, reset_backoff=True)
                    rt.respawn_event.set()
                    if spawned or self._should_auto_restart(state, state.exit_code):
                        continue
                    break

                if not self._should_auto_restart(state, state.exit_code):
                    break

                if deadline is not None and time.monotonic() >= deadline:
                    state.suppress_restart = True
                    state.stop_reason = "timed_out"
                    break

                await self._drain_pending_batches(rt)
                delay_ms = min(
                    self._config.restart_max_delay_ms,
                    self._config.restart_delay_ms * (2 ** state.consecutive_restarts),
                )
                state.restarts += 1
                state.consecutive_restarts += 1
                state.status = "restarting"
                rt.wake_event.clear()
                wait_sec = delay_ms / 1000.0
                if deadline is not None:
                    wait_sec = min(wait_sec, max(0.0, deadline - time.monotonic()))
                if wait_sec > 0:
                    try:
                        await asyncio.wait_for(rt.wake_event.wait(), timeout=wait_sec)
                    except asyncio.TimeoutError:
                        pass

                if rt.manual_restart_requested:
                    rt.manual_restart_requested = False
                    spawned = await self._respawn_in_loop(rt, reset_backoff=True)
                    rt.respawn_event.set()
                    if spawned or self._should_auto_restart(state, state.exit_code):
                        continue
                    break
                if state.suppress_restart or self._shutting_down:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    state.suppress_restart = True
                    state.stop_reason = "timed_out"
                    break
                await self._respawn_in_loop(rt, reset_backoff=False)
                continue

            final_status = state.stop_reason or ("exited" if state.exit_code == 0 else "failed")
            state.finished_at = time.time()
            state.status = final_status
            if not rt.force_inbox_flush:
                await self._drain_pending_batches(rt)
            await self._emit_exit_notice(rt, final_status)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state.finished_at = time.time()
            state.status = state.stop_reason or "failed"
            state.kill_reason = state.kill_reason or str(exc)
            if not rt.force_inbox_flush:
                await self._drain_pending_batches(rt)
            await self._emit_exit_notice(rt, state.status)
        finally:
            rt.queue_event.set()
            if rt.delivery_task is not None and not rt.delivery_task.done():
                rt.delivery_task.cancel()
                await asyncio.gather(rt.delivery_task, return_exceptions=True)

    async def list(self, conversation_id: str | None = None, *, include_finished: bool = True) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for rt in self._runtimes.values():
            st = rt.state
            if conversation_id is not None and st.spec.conversation_id != conversation_id:
                continue
            if not include_finished and st.status not in ACTIVE_STATUSES:
                continue
            rows.append(st.to_summary_dict())
        rows.sort(key=lambda r: (0 if r["status"] in ACTIVE_STATUSES else 1, -float(r["started_at"])))
        return {"ok": True, "monitors": rows}

    async def output(
        self,
        monitor_id: str,
        *,
        conversation_id: str | None = None,
        tail: int = 100,
        since_seq: int | None = None,
        include_stderr: bool = False,
        stderr_tail: int = 20,
        filter_pattern: str | None = None,
    ) -> dict[str, Any]:
        rt = self._get_runtime(monitor_id, conversation_id)
        if rt is None:
            return _err("monitor-not-found", f"Monitor {monitor_id} not found")
        if type(tail) is not int or tail < 0:
            return _err("invalid-argument", "tail must be a non-negative integer")
        if since_seq is not None and (type(since_seq) is not int or since_seq < 0):
            return _err("invalid-argument", "since_seq must be a non-negative integer")
        if type(stderr_tail) is not int or stderr_tail < 0:
            return _err("invalid-argument", "stderr_tail must be a non-negative integer")

        regex: re.Pattern[str] | None = None
        if filter_pattern is not None:
            if not isinstance(filter_pattern, str):
                return _err("invalid-argument", "filter_pattern must be a string")
            try:
                regex = re.compile(filter_pattern)
            except re.error as exc:
                return _err("invalid-regex", f"Invalid filter_pattern regex: {exc}")

        state = rt.state
        selected: list[OutputLine] = []
        for item in state.history:
            if since_seq is not None and item.seq <= since_seq:
                continue
            if regex is not None and not regex.search(item.text):
                continue
            selected.append(item)
        if tail > 0 and len(selected) > tail:
            selected = selected[-tail:]

        stderr_lines = (
            read_log_tail(state.log_path, max_lines=stderr_tail, max_line_bytes=self._config.max_line_bytes)
            if include_stderr
            else []
        )
        return {
            "ok": True,
            "monitor": state.to_summary_dict(),
            "lines": [item.to_dict() for item in selected],
            "total_lines": state.total_lines,
            "next_seq": state.total_lines,
            "stderr": stderr_lines,
            "log_path": str(state.log_path),
        }

    async def kill(
        self,
        monitor_id: str,
        *,
        conversation_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        rt = self._get_runtime(monitor_id, conversation_id)
        if rt is None:
            return _err("monitor-not-found", f"Monitor {monitor_id} not found")
        state = rt.state
        if state.status not in ACTIVE_STATUSES:
            return {"ok": True, "already_finished": True, "monitor": state.to_summary_dict()}

        state.suppress_restart = True
        state.stop_reason = "killed"
        state.kill_reason = reason
        rt.wake_event.set()
        if rt.proc is not None and rt.proc.returncode is None:
            await terminate_process_group(rt.proc, self._config.grace_ms)
        if rt.run_task is not None:
            await asyncio.gather(rt.run_task, return_exceptions=True)
        return {"ok": True, "monitor": state.to_summary_dict()}

    async def control(
        self,
        monitor_id: str,
        *,
        conversation_id: str | None = None,
        action: str,
        delivery: str | None = None,
        quiet: bool | None = None,
        restart: str | None = None,
        ignore_stdout_lines: list[str] | None = None,
        ignore_stdout_patterns: list[str] | None = None,
        match_stdout_patterns: list[str] | None = None,
        coalesce_ms: int | None = None,
    ) -> dict[str, Any]:
        if action not in ("pause", "resume", "update", "restart_now"):
            return _err("invalid-argument", f"Unsupported control action: {action!r}")
        rt = self._get_runtime(monitor_id, conversation_id)
        if rt is None:
            return _err("monitor-not-found", f"Monitor {monitor_id} not found")
        state = rt.state

        # Validate update fields upfront before mutating anything.
        if delivery is not None and delivery not in DELIVERY_MODES:
            return _err("invalid-argument", f"delivery must be one of {DELIVERY_MODES}")
        if restart is not None and restart not in RESTART_POLICIES:
            return _err("invalid-argument", f"restart must be one of {RESTART_POLICIES}")
        if quiet is not None and not isinstance(quiet, bool):
            return _err("invalid-argument", "quiet must be a boolean")
        if coalesce_ms is not None and (type(coalesce_ms) is not int or coalesce_ms < 0):
            return _err("invalid-argument", "coalesce_ms must be a non-negative integer")
        try:
            ign_lines = _validate_lines(ignore_stdout_lines, "ignore_stdout_lines") if ignore_stdout_lines is not None else None
            ign_patterns = _validate_patterns(ignore_stdout_patterns, "ignore_stdout_patterns") if ignore_stdout_patterns is not None else None
            mat_patterns = _validate_patterns(match_stdout_patterns, "match_stdout_patterns") if match_stdout_patterns is not None else None
        except ValueError as exc:
            code = "invalid-regex" if "regex" in str(exc).lower() else "invalid-argument"
            return _err(code, str(exc))

        if delivery is not None and not state.spec.persistent and delivery in WAKING_DELIVERY_MODES:
            return _err(
                "invalid-argument",
                f"Cannot set delivery={delivery!r} on non-persistent monitor {monitor_id} (persistent=False): "
                "the Stop hook terminates it on idle before cross-turn wakeup.",
            )
        if action in ("pause", "resume") and state.status not in ACTIVE_STATUSES:
            return _err("monitor-not-active", f"Monitor {monitor_id} is not active (status={state.status})")

        if delivery is not None:
            state.spec.delivery = delivery
        if quiet is not None:
            state.spec.quiet = quiet
        if restart is not None:
            state.spec.restart = restart
        if ignore_stdout_lines is not None and ign_lines is not None:
            state.spec.ignore_stdout_lines = ign_lines
        if ignore_stdout_patterns is not None and ign_patterns is not None:
            state.spec.ignore_stdout_patterns = ign_patterns
        if match_stdout_patterns is not None and mat_patterns is not None:
            state.spec.match_stdout_patterns = mat_patterns
        if coalesce_ms is not None:
            state.spec.coalesce_ms = coalesce_ms
        state.compile_filters()

        if action == "pause":
            state.paused = True
        elif action == "resume":
            state.paused = False
            state.throttled = False
            state.notice_timestamps.clear()
            if state.pending_lines:
                rt.queue_event.set()
        elif action == "restart_now":
            if state.status in ACTIVE_STATUSES and rt.run_task is not None and not rt.run_task.done():
                rt.respawn_event.clear()
                rt.manual_restart_requested = True
                rt.wake_event.set()
                if rt.proc is not None and rt.proc.returncode is None:
                    await terminate_process_group(rt.proc, self._config.grace_ms)
                try:
                    await asyncio.wait_for(rt.respawn_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    return _err("restart-timeout", f"Timed out waiting for monitor {monitor_id} to restart")
            else:
                state.suppress_restart = False
                state.suppress_exit_notice = False
                state.stop_reason = None
                state.kill_reason = None
                state.finished_at = None
                state.exit_code = None
                state.consecutive_restarts = 0
                state.notice_timestamps.clear()
                res = await self._start_from_spec(state.spec, restarts=state.restarts + 1)
                if not res.get("ok"):
                    return res
                return {"ok": True, "action": action, "monitor": res["monitor"]}

        return {"ok": True, "action": action, "monitor": state.to_summary_dict()}

    async def get_config(self) -> dict[str, Any]:
        return {"ok": True, "config": config_to_dict(self._config)}

    async def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        try:
            self._config = update_config_dict(self.data_dir, patch)
        except ValueError as exc:
            return _err("invalid-config", str(exc))
        return {"ok": True, "config": config_to_dict(self._config)}

    async def reset_config(self) -> dict[str, Any]:
        self._config = reset_monitor_config(self.data_dir)
        return {"ok": True, "config": config_to_dict(self._config)}

    def _append_idle_stopped_log(self, state: MonitorState) -> None:
        line = (
            f"{self._notice_prefix} idle_stopped: terminated non-persistent monitor {state.spec.id} "
            f"on conversation idle (delivery={state.spec.delivery}, exit_code={state.exit_code}). "
            "Use persistent=True (default) for tasks awaiting cross-turn wakeup.\n"
        )
        try:
            state.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(state.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        except OSError:
            pass

    async def on_conversation_idle(self, conversation_id: str) -> dict[str, Any]:
        targets = [
            rt for rt in self._runtimes.values()
            if rt.state.spec.conversation_id == conversation_id
            and not rt.state.spec.persistent
            and rt.state.status in ACTIVE_STATUSES
        ]
        stopped: list[str] = []
        for rt in targets:
            state = rt.state
            was_running = state.status in ACTIVE_STATUSES
            waking_delivery = state.spec.delivery in WAKING_DELIVERY_MODES and self._deliver_fn is not None
            drain_force_inbox = not (state.spec.delivery == "steer" and self._deliver_fn is not None)
            state.suppress_restart = True
            state.suppress_exit_notice = True
            state.stop_reason = "idle_stopped"
            state.kill_reason = "Stopped non-persistent monitor on conversation idle (persistent=False)"
            rt.force_inbox_flush = drain_force_inbox
            rt.wake_event.set()
            rt.queue_event.set()
            if rt.proc is not None and rt.proc.returncode is None:
                await terminate_process_group(rt.proc, self._config.grace_ms)
            if rt.run_task is not None:
                await asyncio.gather(rt.run_task, return_exceptions=True)
            await self._drain_pending_batches(rt, force_inbox=drain_force_inbox)
            if was_running:
                self._append_idle_stopped_log(state)
                title, body = format_idle_stopped_notice(
                    state.spec.id,
                    state.spec.label,
                    exit_code=state.exit_code,
                    delivery=state.spec.delivery,
                    lines_total=state.total_lines,
                    log_path=str(state.log_path),
                    notice_prefix=self._notice_prefix,
                )
                delivered = False
                if waking_delivery:
                    delivered = await self._deliver_notice(
                        rt, "idle_stopped", title, body, "steer", force_inbox=False,
                    )
                if not delivered:
                    await self._deliver_notice(rt, "idle_stopped", title, body, "inject", force_inbox=True)
            state.status = "idle_stopped"
            if state.finished_at is None:
                state.finished_at = time.time()
            stopped.append(state.spec.id)
        return {"ok": True, "stopped": stopped, "count": len(stopped)}

    async def restart_survivors(self) -> dict[str, Any]:
        survivors = [
            rt.state.to_summary_dict()
            for rt in self._runtimes.values()
            if rt.state.spec.persistent and rt.state.status in ACTIVE_STATUSES
        ]
        survivors.sort(key=lambda r: -float(r["started_at"]))
        return {"ok": True, "monitors": survivors}

    def _write_suspended_file(self, payload: dict[str, Any]) -> Path:
        path = self._suspended_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-suspended-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, path)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        return path

    async def restart_prepare(self) -> dict[str, Any]:
        active = [rt for rt in self._runtimes.values() if rt.state.status in ACTIVE_STATUSES]
        suspended_specs: list[dict[str, Any]] = []
        suspended_ids: list[str] = []

        for rt in active:
            state = rt.state
            state.suppress_restart = True
            state.suppress_exit_notice = True
            state.stop_reason = "suspended"
            rt.force_inbox_flush = True
            rt.wake_event.set()
            rt.queue_event.set()
            if rt.proc is not None and rt.proc.returncode is None:
                await terminate_process_group(rt.proc, self._config.grace_ms)
            if rt.run_task is not None:
                await asyncio.gather(rt.run_task, return_exceptions=True)
            await self._drain_pending_batches(rt, force_inbox=True)
            state.status = "suspended"
            if state.spec.persistent:
                spec_dict = state.spec.to_dict()
                spec_dict["restarts"] = state.restarts
                suspended_specs.append(spec_dict)
                suspended_ids.append(state.spec.id)

        payload = {"created_at": time.time(), "monitors": suspended_specs}
        path = await asyncio.to_thread(self._write_suspended_file, payload)
        return {"ok": True, "suspended": suspended_ids, "file": str(path)}

    async def restart_abort(self) -> dict[str, Any]:
        path = self._suspended_path()
        if not path.is_file():
            return {"ok": True, "revived": [], "failed": []}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            path.unlink(missing_ok=True)
            return _err("invalid-suspended", f"Failed to read suspended monitors: {exc}")
        path.unlink(missing_ok=True)

        revived: list[str] = []
        failed: list[dict[str, Any]] = []
        for raw_spec in data.get("monitors") or []:
            try:
                spec = MonitorSpec.from_dict(raw_spec)
                restarts = int(raw_spec.get("restarts", 0))
            except Exception as exc:
                failed.append({"id": raw_spec.get("id") if isinstance(raw_spec, dict) else None, "error": str(exc)})
                continue
            res = await self._start_from_spec(spec, restarts=restarts)
            if res.get("ok"):
                revived.append(spec.id)
            else:
                failed.append({"id": spec.id, "error": res.get("error")})
        return {"ok": True, "revived": revived, "failed": failed}

    async def resume_suspended(self, max_age_seconds: float = 1800.0) -> dict[str, Any]:
        path = self._suspended_path()
        if not path.is_file():
            return {"ok": True, "revived": [], "skipped": [], "failed": []}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            path.unlink(missing_ok=True)
            return _err("invalid-suspended", f"Failed to read suspended monitors: {exc}")
        path.unlink(missing_ok=True)

        now = time.time()
        created_at = data.get("created_at")
        revived: list[str] = []
        skipped: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []

        too_old = isinstance(created_at, (int, float)) and (now - float(created_at)) > max_age_seconds
        for raw_spec in data.get("monitors") or []:
            if not isinstance(raw_spec, dict):
                continue
            mon_id = raw_spec.get("id")
            if too_old:
                skipped.append({"id": mon_id, "reason": "expired"})
                continue
            try:
                spec = MonitorSpec.from_dict(raw_spec)
                restarts = int(raw_spec.get("restarts", 0))
            except Exception as exc:
                failed.append({"id": mon_id, "error": str(exc)})
                continue
            if not spec.persistent:
                skipped.append({"id": spec.id, "reason": "not-persistent"})
                continue
            if self._check_owner_fn is not None:
                owner = await self._check_owner_state(spec.conversation_id)
                if not owner.get("exists") or owner.get("archived"):
                    skipped.append({"id": spec.id, "reason": "owner-unavailable"})
                    continue
            res = await self._start_from_spec(spec, restarts=restarts)
            if res.get("ok"):
                title, body = format_resumed_notice(
                    spec.id,
                    spec.label,
                    log_path=spec.log_path,
                    notice_prefix=self._notice_prefix,
                    host_label=self._host_label,
                )
                entry = make_inbox_entry(spec.id, spec.label, "resumed", title, body)
                await asyncio.to_thread(append_inbox, self.data_dir, spec.conversation_id, entry)
                revived.append(spec.id)
            else:
                failed.append({"id": spec.id, "error": res.get("error")})
        return {"ok": True, "revived": revived, "skipped": skipped, "failed": failed}

    async def shutdown(self) -> None:
        self._shutting_down = True
        active = [rt for rt in self._runtimes.values() if rt.state.status in ACTIVE_STATUSES]
        for rt in active:
            rt.state.suppress_restart = True
            rt.state.suppress_exit_notice = True
            rt.state.stop_reason = "stopped"
            rt.wake_event.set()
            rt.queue_event.set()
            if rt.proc is not None and rt.proc.returncode is None:
                await terminate_process_group(rt.proc, self._config.grace_ms)
        tasks: list[asyncio.Task[None]] = []
        for rt in self._runtimes.values():
            if rt.run_task is not None and not rt.run_task.done():
                tasks.append(rt.run_task)
            if rt.delivery_task is not None and not rt.delivery_task.done():
                rt.delivery_task.cancel()
                tasks.append(rt.delivery_task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
