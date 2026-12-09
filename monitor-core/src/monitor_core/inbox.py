"""File-locked JSONL inbox for zero-wakeup inject notices."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any


def inbox_path(data_dir: Path, conv_id: str) -> Path:
    if not isinstance(conv_id, str) or not conv_id.strip():
        raise ValueError("conversation_id must be a non-empty string")
    digest = hashlib.sha256(conv_id.encode("utf-8")).hexdigest()
    return Path(data_dir) / "monitor" / "inbox" / f"{digest}.jsonl"


def has_inbox(data_dir: Path, conv_id: str) -> bool:
    """Fast stat/isfile check returning True when non-empty inbox entries exist."""
    path = inbox_path(data_dir, conv_id)
    try:
        st = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size > 0


def append_inbox(data_dir: Path, conv_id: str, entry: dict[str, Any]) -> None:
    """Append a single JSONL entry atomically under flock with 0o600 permissions."""
    if not isinstance(entry, dict):
        raise ValueError("Inbox entry must be a dict")
    path = inbox_path(data_dir, conv_id)
    monitor_dir = path.parent.parent
    monitor_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")

    while True:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                st_path = os.stat(path)
                st_fd = os.fstat(fd)
                if st_path.st_ino != st_fd.st_ino or st_path.st_dev != st_fd.st_dev:
                    continue
            except FileNotFoundError:
                continue
            os.fchmod(fd, 0o600)
            view = memoryview(payload)
            written = 0
            while written < len(payload):
                written += os.write(fd, view[written:])
            os.fsync(fd)
            return
        finally:
            os.close(fd)


def drain_inbox(data_dir: Path, conv_id: str, *, max_bytes: int = 32768) -> list[dict[str, Any]]:
    """Drain up to max_bytes of JSONL entries under flock, keeping overflow or unlinking when empty."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    path = inbox_path(data_dir, conv_id)

    while True:
        try:
            fd = os.open(path, os.O_RDWR)
        except FileNotFoundError:
            return []
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                st_path = os.stat(path)
                st_fd = os.fstat(fd)
                if st_path.st_ino != st_fd.st_ino or st_path.st_dev != st_fd.st_dev:
                    continue
            except FileNotFoundError:
                return []

            chunks: list[bytes] = []
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
            raw = b"".join(chunks)
            if not raw:
                path.unlink(missing_ok=True)
                return []

            raw_lines = raw.splitlines(keepends=True)
            entries: list[dict[str, Any]] = []
            used_bytes = 0
            consumed_idx = 0

            for idx, raw_line in enumerate(raw_lines):
                stripped = raw_line.strip()
                if not stripped:
                    consumed_idx = idx + 1
                    continue
                line_bytes = len(raw_line)
                if entries and used_bytes + line_bytes > max_bytes:
                    break
                try:
                    parsed = json.loads(stripped.decode("utf-8", errors="replace"))
                except ValueError:
                    consumed_idx = idx + 1
                    continue
                if isinstance(parsed, dict):
                    entries.append(parsed)
                    used_bytes += line_bytes
                consumed_idx = idx + 1

            remaining = b"".join(raw_lines[consumed_idx:])
            if remaining:
                os.lseek(fd, 0, os.SEEK_SET)
                view = memoryview(remaining)
                written = 0
                while written < len(remaining):
                    written += os.write(fd, view[written:])
                os.ftruncate(fd, len(remaining))
                os.fsync(fd)
            else:
                path.unlink(missing_ok=True)
            return entries
        finally:
            os.close(fd)
