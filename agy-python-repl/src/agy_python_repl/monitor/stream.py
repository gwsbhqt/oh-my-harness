"""UTF-8 incremental line decoding, truncation, and subprocess helpers."""

from __future__ import annotations

import asyncio
import codecs
import os
from pathlib import Path
import re
import shlex
import signal


TRUNCATED_SUFFIX = " …[truncated]"
_TRUNCATED_SUFFIX_BYTES = TRUNCATED_SUFFIX.encode("utf-8")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def truncate_utf8_bytes(text: str, max_bytes: int, suffix: str = TRUNCATED_SUFFIX) -> str:
    """Truncate text so its UTF-8 encoding never exceeds max_bytes."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8") if suffix != TRUNCATED_SUFFIX else _TRUNCATED_SUFFIX_BYTES
    if max_bytes <= len(suffix_bytes):
        return suffix_bytes[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(suffix_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore")
    return prefix + suffix


def truncate_line(line: str, max_bytes: int = 8192) -> str:
    """Truncate a single line on a UTF-8 boundary, appending TRUNCATED_SUFFIX."""
    return truncate_utf8_bytes(line, max_bytes, TRUNCATED_SUFFIX)


class IncrementalLineReader:
    """Decode arbitrary UTF-8 byte chunks into lines, handling \\n and \\r\\n splits."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._buffer = ""

    def _extract_lines(self) -> list[str]:
        lines: list[str] = []
        while True:
            idx = self._buffer.find("\n")
            if idx == -1:
                break
            line = self._buffer[:idx]
            if line.endswith("\r"):
                line = line[:-1]
            lines.append(line)
            self._buffer = self._buffer[idx + 1 :]
        return lines

    def feed(self, chunk: bytes) -> list[str]:
        if not chunk:
            return []
        text = self._decoder.decode(chunk, final=False)
        if not text:
            return []
        self._buffer += text
        return self._extract_lines()

    def flush(self) -> list[str]:
        tail = self._decoder.decode(b"", final=True)
        if tail:
            self._buffer += tail
        lines = self._extract_lines()
        if self._buffer:
            rem = self._buffer
            if rem.endswith("\r"):
                rem = rem[:-1]
            self._buffer = ""
            if rem:
                lines.append(rem)
        return lines


def build_remote_ssh_argv(
    command: str,
    host: str,
    *,
    workdir: str | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Build the non-interactive SSH command vector for remote monitor execution."""
    cmd_parts: list[str] = []
    if env:
        assignments = []
        for k, v in env.items():
            if not _ENV_KEY_RE.fullmatch(k):
                raise ValueError(f"Invalid environment variable name for remote host: {k!r}")
            assignments.append(f"{k}={shlex.quote(v)}")
        if assignments:
            cmd_parts.append("export " + " ".join(assignments))
    if workdir:
        cmd_parts.append(f"cd {shlex.quote(workdir)}")
    cmd_parts.append(command)
    cmd_with_cd = " && ".join(cmd_parts)
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "--",
        host,
        f"bash -c {shlex.quote(cmd_with_cd)}",
    ]


def open_monitor_log(log_path: Path) -> int:
    """Create or open a monitor stderr log file with 0o700 dir and 0o600 file modes."""
    log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(log_path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        os.close(fd)
        raise
    return fd


def read_log_tail(log_path: Path, max_lines: int = 20, max_line_bytes: int = 8192) -> list[str]:
    """Read the last max_lines lines from a monitor stderr log file."""
    if max_lines <= 0 or not log_path.is_file():
        return []
    read_window = max(65536, max_lines * max_line_bytes)
    try:
        with log_path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size > read_window:
                handle.seek(size - read_window, os.SEEK_SET)
            else:
                handle.seek(0, os.SEEK_SET)
            raw = handle.read()
    except OSError:
        return []
    text = raw.decode("utf-8", errors="replace")
    if size > read_window and "\n" in text:
        # Drop partial leading line when we seeked mid-file.
        text = text.split("\n", 1)[1]
    lines = text.splitlines()
    return [truncate_line(line, max_line_bytes) for line in lines[-max_lines:]]


async def terminate_process_group(proc: asyncio.subprocess.Process, grace_ms: int = 3000) -> int | None:
    """Terminate a process group with SIGTERM -> grace_ms -> SIGKILL."""
    if proc.returncode is not None:
        return proc.returncode
    pid = proc.pid
    pgid: int | None = None
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        try:
            await proc.wait()
        except ProcessLookupError:
            pass
        return proc.returncode

    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except PermissionError:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass

    timeout_sec = max(0.0, grace_ms / 1000.0)
    try:
        await asyncio.wait_for(proc.wait(), timeout=timeout_sec)
        return proc.returncode
    except asyncio.TimeoutError:
        pass

    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass

    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except (asyncio.TimeoutError, ProcessLookupError):
        pass
    return proc.returncode
