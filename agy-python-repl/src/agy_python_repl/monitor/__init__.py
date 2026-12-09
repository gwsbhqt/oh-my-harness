"""Pure-stdlib AGY Monitor runtime package."""

from __future__ import annotations

from agy_python_repl.monitor.client import (
    call_monitor_bridge_async,
    call_monitor_bridge_sync,
    default_bridge_socket_path,
)
from agy_python_repl.monitor.config import (
    MonitorConfig,
    config_path,
    config_to_dict,
    load_config,
    reset_config,
    save_config,
    update_config_dict,
)
from agy_python_repl.monitor.formatting import (
    UNTRUSTED_DATA_NOTE,
    format_exit_notice,
    format_idle_stopped_notice,
    format_output_notice,
    format_resumed_notice,
    format_throttled_notice,
    make_inbox_entry,
    render_monitor_config,
    render_monitor_control,
    render_monitor_kill,
    render_monitor_list,
    cap_monitor_output_receipt,
    render_monitor_output,
    render_monitor_start,
)
from agy_python_repl.monitor.inbox import (
    append_inbox,
    drain_inbox,
    has_inbox,
    inbox_path,
)
from agy_python_repl.monitor.manager import MonitorManager
from agy_python_repl.monitor.models import (
    ACTIVE_STATUSES,
    DELIVERY_MODES,
    MonitorSpec,
    MonitorState,
    NOTIFY_ON_EXIT_MODES,
    OutputLine,
    RESTART_POLICIES,
    TERMINAL_STATUSES,
)
from agy_python_repl.monitor.stream import (
    IncrementalLineReader,
    TRUNCATED_SUFFIX,
    build_remote_ssh_argv,
    truncate_line,
    truncate_utf8_bytes,
)

__all__ = [
    "ACTIVE_STATUSES",
    "DELIVERY_MODES",
    "IncrementalLineReader",
    "MonitorConfig",
    "MonitorManager",
    "MonitorSpec",
    "MonitorState",
    "NOTIFY_ON_EXIT_MODES",
    "OutputLine",
    "RESTART_POLICIES",
    "TERMINAL_STATUSES",
    "TRUNCATED_SUFFIX",
    "UNTRUSTED_DATA_NOTE",
    "append_inbox",
    "build_remote_ssh_argv",
    "call_monitor_bridge_async",
    "call_monitor_bridge_sync",
    "config_path",
    "config_to_dict",
    "default_bridge_socket_path",
    "drain_inbox",
    "format_exit_notice",
    "format_idle_stopped_notice",
    "format_output_notice",
    "format_resumed_notice",
    "format_throttled_notice",
    "has_inbox",
    "inbox_path",
    "load_config",
    "make_inbox_entry",
    "render_monitor_config",
    "render_monitor_control",
    "render_monitor_kill",
    "render_monitor_list",
    "render_monitor_output",
    "render_monitor_start",
    "reset_config",
    "save_config",
    "truncate_line",
    "truncate_utf8_bytes",
    "update_config_dict",
]
