"""Data models and constants for the monitor-core runtime."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any


DELIVERY_MODES = ("steer", "inject", "followup")
RESTART_POLICIES = ("never", "on-failure", "always")
NOTIFY_ON_EXIT_MODES = ("always", "abnormal", "never")

WAKING_DELIVERY_MODES = frozenset({"steer", "followup"})
ACTIVE_STATUSES = frozenset({"starting", "running", "restarting"})
TERMINAL_STATUSES = frozenset({
    "stopped",
    "exited",
    "killed",
    "timed_out",
    "failed",
    "idle_stopped",
    "suspended",
})


@dataclass
class OutputLine:
    """Single captured stdout line stored in the monitor ring buffer."""

    seq: int
    text: str
    timestamp: float
    matched: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "text": self.text,
            "ts": self.timestamp,
            "matched": self.matched,
        }


@dataclass
class MonitorSpec:
    """Normalized specification used to start, restart, or resume a monitor."""

    id: str
    conversation_id: str
    label: str
    command: str
    workdir: str | None
    host: str | None
    persistent: bool
    timeout_ms: int
    restart: str
    delivery: str
    ignore_stdout_lines: list[str]
    ignore_stdout_patterns: list[str]
    match_stdout_patterns: list[str]
    coalesce_ms: int
    notify_on_exit: str
    quiet: bool
    env: dict[str, str] | None
    log_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "label": self.label,
            "command": self.command,
            "workdir": self.workdir,
            "host": self.host,
            "persistent": self.persistent,
            "timeout_ms": self.timeout_ms,
            "restart": self.restart,
            "delivery": self.delivery,
            "ignore_stdout_lines": list(self.ignore_stdout_lines),
            "ignore_stdout_patterns": list(self.ignore_stdout_patterns),
            "match_stdout_patterns": list(self.match_stdout_patterns),
            "coalesce_ms": self.coalesce_ms,
            "notify_on_exit": self.notify_on_exit,
            "quiet": self.quiet,
            "env": dict(self.env) if self.env is not None else None,
            "log_path": self.log_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MonitorSpec:
        raw_env = data.get("env")
        env = {str(k): str(v) for k, v in raw_env.items()} if isinstance(raw_env, dict) else None
        return cls(
            id=str(data["id"]),
            conversation_id=str(data["conversation_id"]),
            label=str(data.get("label") or data["command"][:80]),
            command=str(data["command"]),
            workdir=data.get("workdir") if isinstance(data.get("workdir"), str) else None,
            host=data.get("host") if isinstance(data.get("host"), str) else None,
            persistent=bool(data.get("persistent", True)),
            timeout_ms=int(data.get("timeout_ms", 0)),
            restart=str(data.get("restart", "never")),
            delivery=str(data.get("delivery", "steer")),
            ignore_stdout_lines=[str(x) for x in (data.get("ignore_stdout_lines") or [])],
            ignore_stdout_patterns=[str(x) for x in (data.get("ignore_stdout_patterns") or [])],
            match_stdout_patterns=[str(x) for x in (data.get("match_stdout_patterns") or [])],
            coalesce_ms=int(data.get("coalesce_ms", 200)),
            notify_on_exit=str(data.get("notify_on_exit", "always")),
            quiet=bool(data.get("quiet", False)),
            env=env,
            log_path=str(data["log_path"]),
        )


@dataclass
class MonitorState:
    """Mutable runtime state for a single managed monitor."""

    spec: MonitorSpec
    log_path: Path
    history: deque[OutputLine]
    status: str = "starting"
    pid: int | None = None
    exit_code: int | None = None
    total_lines: int = 0
    restarts: int = 0
    consecutive_restarts: int = 0
    paused: bool = False
    throttled: bool = False
    started_at: float = 0.0
    run_started_at: float = 0.0
    finished_at: float | None = None
    last_line_at: float | None = None
    pending_lines: deque[tuple[int, str]] = field(default_factory=deque)
    notice_timestamps: deque[float] = field(default_factory=deque)
    ignore_lines_set: frozenset[str] = field(default_factory=frozenset)
    ignore_regexes: list[re.Pattern[str]] = field(default_factory=list)
    match_regexes: list[re.Pattern[str]] = field(default_factory=list)
    suppress_restart: bool = False
    suppress_exit_notice: bool = False
    stop_reason: str | None = None
    kill_reason: str | None = None

    def compile_filters(self) -> None:
        self.ignore_lines_set = frozenset(self.spec.ignore_stdout_lines)
        self.ignore_regexes = [re.compile(p) for p in self.spec.ignore_stdout_patterns]
        self.match_regexes = [re.compile(p) for p in self.spec.match_stdout_patterns]

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.spec.id,
            "conversation_id": self.spec.conversation_id,
            "label": self.spec.label,
            "command": self.spec.command,
            "cwd": self.spec.workdir,
            "host": self.spec.host,
            "status": self.status,
            "lines": self.total_lines,
            "restarts": self.restarts,
            "log_path": str(self.log_path),
            "pid": self.pid,
            "exit_code": self.exit_code,
            "persistent": self.spec.persistent,
            "restart": self.spec.restart,
            "delivery": self.spec.delivery,
            "quiet": self.spec.quiet,
            "paused": self.paused,
            "throttled": self.throttled,
            "delivery_paused": self.paused or self.throttled,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_line_at": self.last_line_at,
            "stop_reason": self.stop_reason,
            "kill_reason": self.kill_reason,
        }


def validate_monitor_persistence(
    *,
    persistent: bool,
    delivery: str | None,
    notify_on_exit: str | None,
    default_delivery: str = "steer",
) -> str | None:
    """Return an error message if persistent=False conflicts with waking or exit-notice options."""
    if persistent:
        return None
    eff_delivery = default_delivery if delivery is None else delivery
    if eff_delivery in WAKING_DELIVERY_MODES:
        return (
            f"persistent=False cannot be used with delivery={eff_delivery!r}: "
            "the Stop hook terminates non-persistent monitors on idle before cross-turn wakeup can occur. "
            "Keep persistent=True (default) for background tasks waiting for wakeup after the turn ends, "
            "or use delivery='inject' (with notify_on_exit='abnormal'/'never') for intra-turn watches."
        )
    if notify_on_exit == "always":
        return (
            "persistent=False cannot be used with notify_on_exit='always': "
            "the Stop hook terminates non-persistent monitors on idle and suppresses normal exit notices. "
            "Keep persistent=True (default) to receive exit notifications after the turn ends, "
            "or use delivery='inject' with notify_on_exit='abnormal'/'never'."
        )
    return None
