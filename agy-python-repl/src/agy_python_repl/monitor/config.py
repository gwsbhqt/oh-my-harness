"""Configuration persistence and validation for the AGY Monitor runtime."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from agy_python_repl.monitor.models import DELIVERY_MODES, NOTIFY_ON_EXIT_MODES, RESTART_POLICIES


@dataclass
class MonitorConfig:
    """Global and per-monitor default settings."""

    delivery: str = "steer"
    coalesce_ms: int = 200
    max_lines_per_notice: int = 50
    max_bytes_per_notice: int = 32768
    max_line_bytes: int = 8192
    history_lines: int = 2000
    stderr_tail_lines: int = 20
    default_timeout_ms: int = 0
    max_timeout_ms: int = 86400000
    grace_ms: int = 3000
    restart: str = "never"
    restart_delay_ms: int = 1000
    restart_max_delay_ms: int = 60000
    restart_limit: int = 0
    restart_reset_ms: int = 60000
    notify_on_exit: str = "always"
    flood_window_ms: int = 60000
    flood_max_notices: int = 30
    log_dir: str = ""
    max_monitors_per_conversation: int = 20


_VALID_FIELDS = frozenset(f.name for f in fields(MonitorConfig))
_NON_NEGATIVE_INTS = frozenset({
    "coalesce_ms",
    "stderr_tail_lines",
    "default_timeout_ms",
    "grace_ms",
    "restart_delay_ms",
    "restart_max_delay_ms",
    "restart_limit",
    "restart_reset_ms",
    "flood_window_ms",
    "flood_max_notices",
})
_POSITIVE_INTS = frozenset({
    "max_lines_per_notice",
    "max_bytes_per_notice",
    "max_line_bytes",
    "history_lines",
    "max_timeout_ms",
    "max_monitors_per_conversation",
})


def config_path(data_dir: Path) -> Path:
    return Path(data_dir) / "monitor" / "config.json"


def config_to_dict(cfg: MonitorConfig) -> dict[str, Any]:
    return asdict(cfg)


def _validate_int(name: str, value: Any, *, min_value: int) -> int:
    if type(value) is not int or value < min_value:
        bound = "non-negative" if min_value == 0 else "positive"
        raise ValueError(f"{name} must be a {bound} integer")
    return value


def validate_config(cfg: MonitorConfig) -> MonitorConfig:
    if cfg.delivery not in DELIVERY_MODES:
        raise ValueError(f"delivery must be one of {DELIVERY_MODES}")
    if cfg.restart not in RESTART_POLICIES:
        raise ValueError(f"restart must be one of {RESTART_POLICIES}")
    if cfg.notify_on_exit not in NOTIFY_ON_EXIT_MODES:
        raise ValueError(f"notify_on_exit must be one of {NOTIFY_ON_EXIT_MODES}")
    if not isinstance(cfg.log_dir, str):
        raise ValueError("log_dir must be a string")
    for name in _NON_NEGATIVE_INTS:
        _validate_int(name, getattr(cfg, name), min_value=0)
    for name in _POSITIVE_INTS:
        _validate_int(name, getattr(cfg, name), min_value=1)
    if cfg.default_timeout_ms > cfg.max_timeout_ms:
        raise ValueError("default_timeout_ms cannot exceed max_timeout_ms")
    if cfg.restart_max_delay_ms < cfg.restart_delay_ms:
        raise ValueError("restart_max_delay_ms must be >= restart_delay_ms")
    return cfg


def load_config(data_dir: Path) -> MonitorConfig:
    path = config_path(data_dir)
    if not path.is_file():
        return MonitorConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Failed to read monitor config {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid monitor config object in {path}")
    defaults = config_to_dict(MonitorConfig())
    merged = {k: raw.get(k, defaults[k]) for k in _VALID_FIELDS}
    return validate_config(MonitorConfig(**merged))


def save_config(data_dir: Path, cfg: MonitorConfig) -> MonitorConfig:
    validated = validate_config(cfg)
    path = config_path(data_dir)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-config-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config_to_dict(validated), handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    return validated


def update_config_dict(data_dir: Path, patch: dict[str, Any]) -> MonitorConfig:
    if not isinstance(patch, dict):
        raise ValueError("Config patch must be a JSON object")
    unknown = sorted(k for k in patch if k not in _VALID_FIELDS)
    if unknown:
        raise ValueError(f"Unknown monitor config fields: {', '.join(unknown)}")
    current = config_to_dict(load_config(data_dir))
    current.update(patch)
    updated = validate_config(MonitorConfig(**current))
    return save_config(data_dir, updated)


def reset_config(data_dir: Path) -> MonitorConfig:
    return save_config(data_dir, MonitorConfig())
