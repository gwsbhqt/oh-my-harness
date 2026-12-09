"""Local async file/search/shell helpers for Antigravity Python REPL cells."""

from __future__ import annotations

import asyncio
import base64
import copyreg
import difflib
import fcntl
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import tempfile
import threading
from collections import defaultdict
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from reprlib import recursive_repr
from typing import Any, BinaryIO

from python_repl_core.preview import LINE_PREVIEW_CHARS as _LINE_SHOW, clip_line as _clip_line
from python_repl_core.search_results import GlobPaths, GrepLocation, restore_search_list, upgrade_match_rows

from .command_guards import check_all_command_guards

_IGNORED_DIRS = frozenset({".git", "node_modules", ".venv", "site-packages", "__pycache__",
                           ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
                           "build", "dist", "target", ".next", ".nuxt"})
_IGNORED_GREP_GLOBS = (
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "uv.lock", "Cargo.lock",
    "poetry.lock", "composer.lock", "Gemfile.lock", "bun.lock", "bun.lockb",
    "*.min.js", "*.min.css", "*.min.mjs", "*.map",
)
_GREP_IGNORE_MARKERS = frozenset({".git", ".gitignore", ".ignore", ".rgignore"})


def _is_ignored_grep_file(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, pat) for pat in _IGNORED_GREP_GLOBS)
_GREP_NEEDS_RG = "Applying ignore files requires ripgrep (rg); use scope='all' to include ignored files"
_GREP_SHOW = 250
_GREP_MAX_BYTES = 10 * 1024 * 1024
_GLOB_SHOW = 100
_READ_LINE_SHOW = 250
_MAX_READ_LIMIT = 2000
_READ_FAST_PATH_BYTES = 1024 * 1024
_EDIT_MAX_BYTES = 4 * 1024 * 1024
_BASH_MAX_BYTES = 4 * 1024 * 1024

_POSITIONAL: dict[str, tuple[str, ...]] = {
    "read": ("file_path", "offset", "limit"),
    "write": ("file_path", "content"),
    "edit": ("file_path", "old_string", "new_string"),
    "bash": ("command", "description"),
    "glob": ("pattern", "path"),
    "grep": ("pattern", "path"),
}

_OPTIONS = {
    "read": {"offset", "limit", "allow_cli_doc"},
    "write": set(),
    "edit": {"replace_all", "edits"},
    "bash": {"workdir", "stdin", "timeoutMs", "env", "run_in_background", "allow_skill_cli"},
    "glob": {"limit", "scope"},
    "grep": {"scope", "include", "case_sensitive", "fixed_strings", "limit"},
}


class ToolCallError(RuntimeError):
    """Raised when a built-in REPL tool call fails validation or execution."""

    __snapshot_exception_fields__ = {"toolName": str}

    def __init__(self, tool_name: str, message: str) -> None:
        super().__init__(message)
        self.toolName = tool_name

    def __reduce__(self):
        return copyreg.__newobj__, (type(self), *self.args), self.__dict__


class _ToolResult(dict):
    """Plain dict with attribute access and a compact human/model-readable view."""

    __slots__ = ()

    def __repr__(self) -> str:
        try:
            return self._render()
        except Exception:  # noqa: BLE001
            return dict.__repr__(self)

    __str__ = __repr__

    def __missing__(self, key: Any) -> Any:
        keys = ", ".join(repr(k) for k in self)
        if isinstance(key, slice):
            raise KeyError(f"this tool result is a dict, not text or a list, so it cannot be sliced; its keys are {keys}")
        raise KeyError(f"{key!r} is not a key of this tool result; its keys are {keys}")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(exc.args[0] if exc.args else name) from None

    def _render(self) -> str:
        return dict.__repr__(self)


class _NestedResult(_ToolResult):
    """Nested dict with attribute access."""

    __slots__ = ()

    @recursive_repr("{...}")
    def _render(self) -> str:
        shown = dict.copy(self)
        for key in ("line", "text", "before", "after"):
            value = shown.get(key)
            if isinstance(value, str) and len(value) > _LINE_SHOW:
                if key in ("before", "after"):
                    shown[key] = f"… ({len(value)} chars in .{key})"
                else:
                    shown[key] = _clip_line(value)
        return repr(shown)


class _NestedList(list):
    """Nested list whose dict elements are wrapped recursively."""

    __slots__ = ()


def _wrap_nested(value: Any) -> Any:
    if type(value) is dict:
        wrapped = _NestedResult()
        for key, item in value.items():
            dict.__setitem__(wrapped, key, _wrap_nested(item))
        return wrapped
    if type(value) is list:
        return _NestedList(_wrap_nested(item) for item in value)
    return value


def _clip_match_item(item: Any) -> Any:
    if isinstance(item, dict) and isinstance(item.get("line"), str):
        return {**item, "line": _clip_line(item["line"], getattr(item, "_match_span", None))}
    return item


class _GrepMatch(_NestedResult, GrepLocation):
    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_") and name not in self:
            if name == "text":
                raise AttributeError(
                    "'text' is not a key of grep().matches item; "
                    "use .line for line text and .lineNumber for line number (keys: 'path', 'lineNumber', 'line')"
                )
            if name in ("line_number", "lineno"):
                raise AttributeError(
                    f"{name!r} is not a key of grep().matches item; "
                    "use .lineNumber (keys: 'path', 'lineNumber', 'line')"
                )
            if hasattr(str, name):
                raise AttributeError(
                    f"{name!r} is not a key of grep().matches item (keys: 'path', 'lineNumber', 'line'); "
                    f"use item.line.{name}(...)"
                )
        return super().__getattr__(name)


class _SearchMatch(_GrepMatch):
    """Single grep match dict that previews long lines around the matched span."""

    __slots__ = ("_match_span",)

    def __init__(self, *args: Any, span: tuple[int, int] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._match_span = span

    @recursive_repr("{...}")
    def _render(self) -> str:
        item = dict(self)
        if isinstance(item.get("line"), str):
            item["line"] = _clip_line(item["line"], getattr(self, "_match_span", None))
        return dict.__repr__(item)


def _clip_read_line(item: Any) -> Any:
    if isinstance(item, dict) and isinstance(item.get("text"), str):
        return {**item, "text": _clip_line(item["text"])}
    return item


class _ReadLine(_NestedResult):
    """Single read line dict that clips only displayed text while preserving full stored text."""

    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_") and name not in self and hasattr(str, name):
            raise AttributeError(
                f"{name!r} is not a key of read().lines item (keys: 'number', 'text'); "
                f"use item.text.{name}(...) or page.text.splitlines()"
            )
        return super().__getattr__(name)

    @recursive_repr("{...}")
    def _render(self) -> str:
        return dict.__repr__(_clip_read_line(self))


_NESTED_DICT_TYPES = (_NestedResult, _ReadLine, _GrepMatch, _SearchMatch)


class _ReadLineList(_NestedList):
    """Read lines list that preserves full line dicts while clipping long text on display."""

    __slots__ = ()

    def __getitem__(self, index):
        value = super().__getitem__(index)
        if isinstance(index, slice):
            return _ReadLineList(value)
        return value

    @recursive_repr("[...]")
    def __repr__(self) -> str:
        shown = [_clip_read_line(item) for item in list.__getitem__(self, slice(_READ_LINE_SHOW))]
        if len(shown) < len(self):
            return f"(showing {len(shown)} of {len(self)} retained lines) " + repr(shown)
        return repr(shown)

    __str__ = __repr__


def _upgrade_read_lines(lines: Any) -> _ReadLineList:
    if type(lines) is _ReadLineList:
        return lines
    if type(lines) is _NestedList:
        lines.__class__ = _ReadLineList
    else:
        lines = _ReadLineList(_wrap_nested(lines) if type(lines) is list else lines)
    for index, item in enumerate(lines):
        if type(item) is _NestedResult:
            item.__class__ = _ReadLine
        elif type(item) is dict:
            lines[index] = _ReadLine(_wrap_nested(item))
    return lines


class _ReadResult(_ToolResult):
    __slots__ = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "lines" in self:
            self._line_list()

    def _line_list(self) -> _ReadLineList:
        raw = dict.__getitem__(self, "lines")
        upgraded = _upgrade_read_lines(raw)
        if upgraded is not raw:
            dict.__setitem__(self, "lines", upgraded)
        return upgraded

    def __getitem__(self, key: Any) -> Any:
        # Restored snapshots may hold plain lists or _NestedList; upgrade on access.
        if key == "lines":
            return self._line_list()
        return super().__getitem__(key)

    @property
    def text(self) -> str:
        """This window's lines joined with newlines, without line numbers."""
        return "\n".join(line["text"] for line in self["lines"])

    def __missing__(self, key: Any) -> Any:
        if key == "text":
            return self.text
        return super().__missing__(key)

    def _render(self) -> str:
        lines = self["lines"]
        total = self["totalLines"]
        if lines:
            span = f"lines {lines[0]['number']}-{lines[-1]['number']} of {total}"
        else:
            span = f"no lines at offset {self.get('offset')} of {total}"
        out = [f"── read {self['path']} · {span} (view of a dict) ──"]
        out += [f"{line['number']}: {_clip_line(line['text'])}" for line in lines]
        if lines and lines[-1]["number"] < total:
            out.append(f"── more below: offset={lines[-1]['number'] + 1} ──")
        elif lines or total == 0:
            out.append(f"── end of file ({total} lines) ──")
        return "\n".join(out)


class _WriteResult(_ToolResult):
    __slots__ = ()

    def _render(self) -> str:
        return f"── write {self['path']} · operation={self['operation']} · {self['bytes']} UTF-8 bytes ──"


class _EditResult(_ToolResult):
    __slots__ = ()

    @property
    def diff(self) -> str:
        """Unified diff from the initial file text to the final edited text."""
        results = self["results"]
        if not results:
            return ""
        before = results[0]["before"].splitlines(keepends=True)
        after = results[-1]["after"].splitlines(keepends=True)
        path = results[0]["path"]
        return "".join(difflib.unified_diff(before, after, fromfile=f"a/{path}", tofile=f"b/{path}", n=3))

    def __missing__(self, key: Any) -> Any:
        if key == "diff":
            return self.diff
        return super().__missing__(key)

    def _render(self) -> str:
        results = self["results"]
        replacements = sum(step["replacements"] for step in results)
        return f"── edit {results[0]['path']} · applied={len(results)} · {replacements} replacements ──"


class _EditManyResult(_ToolResult):
    __slots__ = ()

    @property
    def diff(self) -> str:
        """Concatenated unified diffs across all edited files."""
        return "".join(res.diff for res in self["files"].values() if isinstance(res, _EditResult))

    def __missing__(self, key: Any) -> Any:
        if key == "diff":
            return self.diff
        return super().__missing__(key)

    def _render(self) -> str:
        files = self["files"]
        errors = self["errors"]
        lines = [
            f"── edit_many · {self['totalFiles']} files · {self['applied']} hunks · "
            f"{self['totalReplacements']} replacements · {len(errors)} errors (view of a dict) ──"
        ]
        for index, (path, res) in enumerate(files.items()):
            if index >= 50:
                lines.append(f"  … {len(files) - 50} more in r.files")
                break
            reps = sum(step["replacements"] for step in res["results"])
            lines.append(f"  {path}: applied={res['applied']} · {reps} replacements")
        for index, (path, message) in enumerate(errors.items()):
            if index >= 10:
                lines.append(f"  … {len(errors) - 10} more in r.errors")
                break
            lines.append(f"  error {path}: {_clip_line(message)}")
        return "\n".join(lines)


_UNITTEST_FAIL_RE = re.compile(r"^={20,}\n(?:FAIL|ERROR):", re.M)
_PYTEST_FAIL_RE = re.compile(r"^={3,}\s*(?:FAILURES|ERRORS|short test summary info)\s*={3,}", re.M)
_PYTEST_SUMMARY_RE = re.compile(r"^={3,}\s*short test summary info\s*={3,}", re.M)
_DIAGNOSTIC_LINE_RE = re.compile(
    r"(?:^|\s)(?:FAIL(?:ED)?|ERROR|ERR!|✖|not ok|error TS\d+|error\[E\d+\]|--- FAIL:|panicked at|"
    r"AssertionError|TypeError|ValueError|SyntaxError|ReferenceError|RuntimeError|ImportError|ModuleNotFoundError)[:\s\b]"
)


def _cap_error_text(text: str, max_chars: int) -> str:
    text = text.strip()
    limit = max(64, int(max_chars))
    if len(text) <= limit:
        return text
    # Keep the end where exception messages and summary counts live.
    return "…\n" + text[-(limit - 2) :].lstrip("\n")


def _extract_bash_errors(stdout: str, stderr: str, max_chars: int = 1500) -> str:
    """Extract only precise failure blocks or diagnostic error lines from command output."""
    combined = "\n".join(part for part in (stdout, stderr) if part).strip()
    if not combined:
        return ""

    # 1. unittest FAIL / ERROR blocks
    m_unit = _UNITTEST_FAIL_RE.search(combined)
    if m_unit:
        return _cap_error_text(combined[m_unit.start() :], max_chars)

    # 2. pytest FAILURES / ERRORS / short test summary info
    m_pytest = _PYTEST_FAIL_RE.search(combined)
    if m_pytest:
        block = combined[m_pytest.start() :]
        if len(block) > max_chars:
            m_sum = _PYTEST_SUMMARY_RE.search(block)
            if m_sum:
                block = block[m_sum.start() :]
        return _cap_error_text(block, max_chars)

    # 3. Python Traceback
    for stream in (stderr, stdout):
        idx = stream.rfind("Traceback (most recent call last):")
        if idx != -1:
            return _cap_error_text(stream[idx:], max_chars)

    # 4. Generic error lines + 1 line of context each
    lines = combined.splitlines()
    picked: list[str] = []
    seen_idx: set[int] = set()
    for i, line in enumerate(lines):
        if _DIAGNOSTIC_LINE_RE.search(line):
            for j in (i, i + 1):
                if j < len(lines) and j not in seen_idx and lines[j].strip():
                    seen_idx.add(j)
                    picked.append(lines[j])
    if picked:
        return _cap_error_text("\n".join(picked), max_chars)

    # 5. Fallback: tail of stderr, else tail of stdout
    tail_src = stderr if stderr.strip() else stdout
    tail_lines = [ln for ln in tail_src.splitlines() if ln.strip()][-20:]
    return _cap_error_text("\n".join(tail_lines), max_chars)


class _BashResult(_ToolResult):
    __slots__ = ()

    @property
    def ok(self) -> bool:
        return self.get("exitCode") == 0 and not self.get("timedOut") and not self.get("signal")

    def tail(self, lines: int = 40, stream: str = "stdout") -> str:
        """Return the last `lines` lines from 'stdout', 'stderr', or 'both'."""
        count = max(0, int(lines))
        if stream not in ("stdout", "stderr", "both"):
            raise ValueError(f"stream must be 'stdout', 'stderr', or 'both', got {stream!r}")
        if count == 0:
            return ""
        if stream != "both":
            raw = (self.get(stream) or {}).get("text", "")
            return "\n".join(raw.splitlines()[-count:]) if raw else ""

        parts: list[tuple[str, str]] = []
        for label in ("stdout", "stderr"):
            raw = (self.get(label) or {}).get("text", "")
            if raw:
                parts.append((label, "\n".join(raw.splitlines()[-count:])))
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0][1]
        return "\n".join(f"[{label}]\n{chunk}" for label, chunk in parts)

    def errors(self, max_chars: int = 1500) -> str:
        """Return only precise failure diagnostics when non-ok, else empty string."""
        if self.ok:
            return ""
        return _extract_bash_errors(
            (self.get("stdout") or {}).get("text", ""),
            (self.get("stderr") or {}).get("text", ""),
            max_chars=max_chars,
        )

    def summary(self, max_chars: int = 1500) -> str:
        """Return 'ok' on success or compact status + precise error block on failure."""
        if self.ok:
            return "ok"
        status = [f"exit={self.get('exitCode')}"]
        if self.get("signal"):
            status.append(f"signal={self['signal']}")
        if self.get("timedOut"):
            status.append(f"TIMED OUT after {self.get('timeoutMs')}ms")
        header = " ".join(status)
        err = self.errors(max_chars=max_chars)
        return f"{header}\n{err}" if err else header

    def _render(self) -> str:
        status = [f"exitCode={self['exitCode']}"]
        if self.get("signal"):
            status.append(f"signal={self['signal']}")
        if self.get("timedOut"):
            status.append(f"TIMED OUT after {self.get('timeoutMs')}ms")
        body: list[str] = []
        notices: list[str] = []
        streams: list[tuple[str, dict[str, Any]]] = [
            (label, stream)
            for label in ("stdout", "stderr")
            if isinstance((stream := self.get(label)), dict)
        ]
        total_untruncated_len = sum(len(s["text"]) for _label, s in streams if not s["truncated"])
        any_truncated = any(s["truncated"] for _label, s in streams)

        for label, stream in streams:
            truncated = stream["truncated"]
            if truncated:
                kept = stream.get("keptBytes", _BASH_MAX_BYTES)
                total = stream.get("totalBytes")
                prefix = (f"in-memory text holds prefix {kept} of {total} bytes" if isinstance(total, int)
                          else f"in-memory text holds prefix capped at {_BASH_MAX_BYTES} bytes")
                capture = stream.get("spillPath")
                detail = (f"capture: {capture}" if capture else
                          f"full output unavailable: {stream.get('spillError', 'no capture was recorded')}")
                notices.append(f"[{label} truncated · {prefix} · {detail}]")
                if capture and stream.get("spillSha256") and not (self.get("timedOut") or self.get("signal")):
                    stream_arg = "" if label == "stdout" else ', "stderr"'
                    exit_arg = ", check_exit=False" if self["exitCode"] else ""
                    notices.append(f"After returning this result, read complete {label} with "
                                   f"await repl.require_complete(_{stream_arg}{exit_arg})")
            text = stream["text"]
            if text:
                if truncated:
                    limit = _LINE_SHOW
                    excerpt = text[:limit].removesuffix("\n")
                    if len(text) > limit:
                        excerpt += "…"
                    body.extend([f"[{label}]", excerpt])
                    if len(text) > limit:
                        body.append(f"[… {len(text) - limit} more prefix characters in .{label}.text]")
                elif any_truncated or total_untruncated_len <= 600:
                    body.extend([f"[{label}]", text.removesuffix("\n")])
                elif self.ok:
                    non_empty = [ln for ln in text.splitlines() if ln.strip()]
                    tail_lines = non_empty[-5:]
                    tail_chunk = "\n".join(tail_lines)
                    if len(tail_chunk) > 360:
                        tail_chunk = "…\n" + tail_chunk[-358:].lstrip("\n")
                    line_count = len(text.splitlines())
                    body.extend([
                        f"[{label}]",
                        tail_chunk,
                        f"[ok · {line_count} lines ({len(text)} chars) in .{label}.text — inspect in Python only if needed]",
                    ])
        if not any_truncated and total_untruncated_len > 600 and not self.ok:
            err = self.errors(max_chars=1500)
            if err:
                body.extend(["[errors]", err, "[full output in .stdout.text / .stderr.text]"])
        if not body and not notices:
            body.append("(no output on stdout or stderr)")
        return "\n".join([f"── bash · {' · '.join(status)} (view of a dict) ──", *notices, *body])


def _relative_search_path(path: str, root: str | None) -> str | None:
    """Strip the recorded prefix without consulting the current working directory."""
    if root is None:
        return None
    try:
        suffix = Path(path).relative_to(root)
    except ValueError:
        return None
    return None if ".." in suffix.parts else str(suffix)


def _search_preview_path(result: dict, path: str, fallback_root: str | None = None) -> str:
    root = result.get("searchPath", result.get("root", fallback_root))
    return _relative_search_path(path, root) or path


def _search_errors(result: dict) -> list[str]:
    errors = result.get("unreadable", [])
    lines = []
    for item in errors[:10]:
        path = _search_preview_path(result, item["path"])
        message = item["error"].replace(item["path"], path)
        lines.append(f"  unreadable {path}: {message}")
    if len(errors) > 10:
        lines.append(f"  … {len(errors) - 10} more in r.unreadable")
    return lines


class _SearchList(_NestedList):
    """A list of unchanged paths or match rows, with the same display context on slices."""

    __slots__ = ("_root", "_incomplete", "_search_path")

    def __init__(self, values, root, incomplete, search_path=None):
        super().__init__(values)
        self._root = root
        self._incomplete = incomplete
        self._search_path = search_path

    def __setstate__(self, state):
        restore_search_list(self, state, _NestedResult, _GrepMatch)

    def _with_items(self, values):
        return _SearchList(values, self._root, self._incomplete, getattr(self, "_search_path", None))

    def __getitem__(self, index):
        value = super().__getitem__(index)
        if isinstance(index, slice):
            return self._with_items(value)
        return value

    @recursive_repr("[...]")
    def __repr__(self) -> str:
        limit = _GREP_SHOW if self and isinstance(self[0], dict) else _GLOB_SHOW
        shown = [_clip_match_item(item) for item in list.__getitem__(self, slice(limit))]
        notes = []
        if self._incomplete:
            notes.append("INCOMPLETE search")
        if len(shown) < len(self):
            notes.append(f"showing {len(shown)} of {len(self)} retained items")
        search_path = getattr(self, "_search_path", None) or self._root
        if shown and self._root and search_path != ".":
            relative = []
            for item in shown:
                path = item.get("path") if isinstance(item, dict) else item
                if not isinstance(path, str):
                    break
                short = _relative_search_path(path, search_path)
                if short is None:
                    break
                relative.append({**item, "path": short} if isinstance(item, dict) else short)
            else:
                shown = relative
                notes.append(f"paths relative to {self._root!r}")
        prefix = f"({', '.join(notes)}) " if notes else ""
        return prefix + repr(shown)

    __str__ = __repr__


class _SearchResult(_ToolResult):
    __slots__ = ()
    _list_field: str

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self._list_field in self:
            self._search_list()

    def _search_list(self) -> _SearchList:
        values = dict.__getitem__(self, self._list_field)
        if not isinstance(values, _SearchList):
            root = self.get("root")
            # Older grep snapshots have match paths but no recorded search directory.
            if root is None and values:
                paths = [v["path"] if isinstance(v, dict) else v for v in values]
                if all(isinstance(path, str) and os.path.isabs(path) for path in paths):
                    root = os.path.commonpath(os.path.dirname(path) for path in paths)
            incomplete = bool(self.get("truncated") or self.get("outputCapped") or self.get("unreadable"))
            values = _SearchList(values, root, incomplete, self.get("searchPath"))
            dict.__setitem__(self, self._list_field, values)
        elif not hasattr(values, "_search_path") and "searchPath" in self:
            values._search_path = self["searchPath"]
        return values

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        # Unpickling fills dict subclasses one key at a time. Restore legacy aliases in place.
        if key in (self._list_field, "searchPath") and isinstance(self.get(self._list_field), _SearchList):
            self._search_list()

    def __getitem__(self, key):
        # Restored dict subclasses can contain the original plain lists without calling __init__.
        if key == self._list_field:
            return self._search_list()
        return super().__getitem__(key)


class _GrepResult(_SearchResult):
    __slots__ = ()
    _list_field = "matches"

    def __setitem__(self, key, value):
        if key == "matches" and type(value) in (list, _NestedList):
            upgrade_match_rows(value, _NestedResult, _GrepMatch)
        super().__setitem__(key, value)

    @property
    def paths(self) -> _SearchList:
        """Files among the retained matches, once each in first-match order."""
        matches = self["matches"]
        return matches._with_items(dict.fromkeys(row["path"] for row in matches))

    def __missing__(self, key: Any) -> Any:
        if key == "paths":
            return self.paths
        return super().__missing__(key)

    def _render(self) -> str:
        matches = self["matches"]
        files = len(self.paths)
        count = f"{len(matches)} retained matches" if matches and self["outputCapped"] else f"{len(matches)} matches"
        label = f" · scope={self['scope']}" if self.get("scope") else ""
        root = f" under {self['root']}" if self.get("root") else ""
        if not root and matches._root:
            root = f" (paths relative to {matches._root!r})"
        coverage = f" in {files} matching file{'s' if files != 1 else ''}" if files else ""
        out = [f"── grep{label} · {count}{coverage}{root} (view of a dict) ──"]
        if self["outputCapped"]:
            out.append("INCOMPLETE: search output was capped")
        if self.get("unreadable"):
            out.extend(["INCOMPLETE: some paths could not be read", *_search_errors(self)])
        out.extend(f"{_search_preview_path(self, m['path'], matches._root)}:{m['lineNumber']}: "
                   f"{_clip_line(m['line'], getattr(m, '_match_span', None))}"
                   for m in matches[:_GREP_SHOW])
        if len(matches) > _GREP_SHOW:
            out.append(f"… {len(matches) - _GREP_SHOW} more in r.matches[{_GREP_SHOW}:]")
        if not matches:
            hint = "; hidden/ignored files skipped—use scope='all' to include .* dirs" if self.get("scope") == "normal" else ""
            out.append(f"(no matches returned from the readable part of the selected scope{hint})")
        return "\n".join(out)


class _GlobResult(_SearchResult, GlobPaths):
    __slots__ = ()
    _list_field = "paths"

    def _render(self) -> str:
        paths = self["paths"]
        out = [f"── glob · {len(paths)} paths under {self['root']} (view of a dict) ──"]
        if self["truncated"]:
            out.append(f"INCOMPLETE: returning {len(paths)} of {self['total']} matching paths found")
        if self.get("unreadable"):
            out.extend(["INCOMPLETE: some paths could not be read", *_search_errors(self)])
        out.extend(_search_preview_path(self, path) for path in paths[:_GLOB_SHOW])
        if len(paths) > _GLOB_SHOW:
            out.append(f"… {len(paths) - _GLOB_SHOW} more in r.paths[{_GLOB_SHOW}:]")
        pattern = self.get("pattern", "")
        if not paths and "/" in pattern and not pattern.startswith("**/"):
            out.append("(patterns with / match from the search root; use **/ to search below any directory)")
        return "\n".join(out)


_SEARCH_DICT_TYPES = (_GrepResult, _GlobResult)

_RESULT_DICT_TYPES = (
    *_NESTED_DICT_TYPES,
    _ReadResult,
    _WriteResult,
    _EditResult,
    _EditManyResult,
    _BashResult,
    *_SEARCH_DICT_TYPES,
)


def _fold_arguments(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    """Accept positional args, a single dict, or keyword args just like DSH's tool proxies."""
    if not args or (len(args) == 1 and args[0] is None):
        payload: dict[str, Any] = {}
    elif len(args) == 1 and isinstance(args[0], dict):
        payload = dict(args[0])
    else:
        order = _POSITIONAL[name]
        if any(isinstance(a, dict) for a in args):
            raise TypeError(f"{name}() takes one dict, keyword args, or positional {', '.join(order)}")
        if len(args) > len(order):
            raise TypeError(f"{name}() takes at most {len(order)} positional arguments ({', '.join(order)})")
        payload = dict(zip(order, args))
    if kwargs:
        both = sorted(set(payload) & set(kwargs))
        if both:
            raise TypeError(f"{name}() got {', '.join(both)} twice")
        payload.update(kwargs)
    aliases = {"path": "file_path"} if name in ("read", "write", "edit") else {}
    if name == "bash":
        aliases = {"cwd": "workdir", "timeout_ms": "timeoutMs"}
    for alias, key in aliases.items():
        if alias in payload:
            if key in payload:
                raise TypeError(f"{name}() got both {alias!r} and {key!r}")
            payload[key] = payload.pop(alias)
    extra = payload.keys() - _POSITIONAL[name] - _OPTIONS[name]
    if extra:
        raise ToolCallError(name, f"Unsupported argument(s): {', '.join(sorted(extra))}")
    return {k: os.fspath(v) if isinstance(v, os.PathLike) else v for k, v in payload.items()}


def _resolve_path(raw: Any, tool_name: str, *, allow_missing: bool = False, absolute: bool = True) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ToolCallError(tool_name, "file_path/path must be a non-empty string")
    try:
        candidate = Path(raw).expanduser()
        if absolute:
            candidate = candidate.resolve()
        if not allow_missing:
            candidate.stat()
    except FileNotFoundError:
        raise ToolCallError(tool_name, f"Path does not exist: {candidate}") from None
    except (OSError, RuntimeError, ValueError) as exc:
        raise ToolCallError(tool_name, f"Cannot access {raw}: {exc}") from None
    return candidate


async def _read_impl(payload: dict[str, Any]) -> _ReadResult:
    allow_cli_doc = payload.get("allow_cli_doc", False)
    if type(allow_cli_doc) is not bool:
        raise ToolCallError("read", "allow_cli_doc must be a bool")
    target = _resolve_path(payload.get("file_path"), "read")
    if target.is_dir():
        raise ToolCallError("read", f"Path is a directory, not a file: {target}")
    if not allow_cli_doc:
        from .skill_guards import find_pyskill_sibling

        found = find_pyskill_sibling(target)
        if found is not None:
            pyskill_path, skill_name = found
            raise ToolCallError(
                "read",
                f"Skill {skill_name!r} provides PYSKILL.md for Python kernels. "
                f"Call await skills.describe({skill_name!r}) or read {pyskill_path} instead of CLI SKILL.md "
                "(pass allow_cli_doc=True only when editing SKILL.md).",
            )
    offset = payload.get("offset", 1)
    limit = payload.get("limit", _MAX_READ_LIMIT)
    if type(offset) is not int or offset < 1:
        raise ToolCallError("read", "offset must be a positive integer (1-based)")
    if type(limit) is not int or not 1 <= limit <= _MAX_READ_LIMIT:
        raise ToolCallError("read", f"limit must be an integer between 1 and {_MAX_READ_LIMIT}")

    def _load() -> _ReadResult:
        lines = []
        total = 0
        try:
            file_size = target.stat().st_size
            if file_size <= _READ_FAST_PATH_BYTES:
                with target.open(encoding="utf-8", newline="\n") as source:
                    for total, line in enumerate(source, 1):
                        if "\x00" in line:
                            raise ToolCallError("read", f"Cannot read binary file: {target}")
                        if offset <= total < offset + limit:
                            text = line.removesuffix("\n").removesuffix("\r") if line.endswith("\n") else line
                            lines.append({"number": total, "text": text})
            else:
                with target.open("rb") as source:
                    if b"\x00" in source.read(8192):
                        raise ToolCallError("read", f"Cannot read binary file: {target}")
                    source.seek(0)
                    window_end = offset + limit
                    last_ended_nl = False
                    for raw_line in source:
                        total += 1
                        if b"\x00" in raw_line:
                            raise ToolCallError("read", f"Cannot read binary file: {target}")
                        last_ended_nl = raw_line.endswith(b"\n")
                        if offset <= total < window_end:
                            decoded = raw_line.decode("utf-8")
                            text = decoded.removesuffix("\n").removesuffix("\r") if decoded.endswith("\n") else decoded
                            lines.append({"number": total, "text": text})
                        if total >= window_end - 1:
                            break
                    if total >= window_end - 1 and last_ended_nl:
                        trailing_nonempty = False
                        last_chunk_nl = True
                        while chunk := source.read(_READ_FAST_PATH_BYTES):
                            if b"\x00" in chunk:
                                raise ToolCallError("read", f"Cannot read binary file: {target}")
                            total += chunk.count(b"\n")
                            last_chunk_nl = chunk.endswith(b"\n")
                            trailing_nonempty = True
                        if trailing_nonempty and not last_chunk_nl:
                            total += 1
        except (OSError, UnicodeError) as exc:
            raise ToolCallError("read", f"Failed to read {target} as UTF-8: {exc}") from None
        if offset > max(total, 1):
            raise ToolCallError("read", f"offset {offset} is out of range for {target} ({total} lines)")
        return _ReadResult(path=str(target), offset=offset,
                           lines=_ReadLineList(_ReadLine(row) for row in lines),
                           totalLines=total, truncated=offset - 1 + len(lines) < total)

    return await asyncio.to_thread(_load)


def _try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


async def _mutate_file(target: Path, tool: str, action, *, create: bool = False):
    cancelled = threading.Event()

    def attempt():
        if cancelled.is_set():
            return None
        if create:
            target.parent.mkdir(parents=True, exist_ok=True)
        # A newly created file must already be locked when another writer opens it.
        # Release the directory lock before doing any file content I/O.
        with ExitStack() as opening:
            directory = os.open(target.parent, getattr(os, "O_SEARCH", os.O_RDONLY) | os.O_DIRECTORY)
            opening.callback(os.close, directory)
            if not _try_lock(directory):
                return None
            created = False
            try:
                stream = target.open("r+b")
            except FileNotFoundError:
                if not create:
                    raise
                if cancelled.is_set():
                    return None
                try:
                    stream = target.open("x+b")
                except FileExistsError:
                    return None
                created = True
            with stream:
                if not _try_lock(stream.fileno()):
                    return None
                opening.close()
                if not created and cancelled.is_set():
                    return None
                return action(stream, created)

    try:
        while (result := await asyncio.to_thread(attempt)) is None:
            await asyncio.sleep(0.02)
        return result
    except (OSError, UnicodeError) as exc:
        raise ToolCallError(tool, f"Failed to {tool} {target}: {exc}") from None
    finally:
        cancelled.set()


def _replace_contents(stream: BinaryIO, data: bytes) -> None:
    stream.seek(0)
    stream.write(data)
    stream.truncate()


async def _write_impl(payload: dict[str, Any]) -> _ToolResult:
    target = _resolve_path(payload.get("file_path"), "write", allow_missing=True)
    content = payload.get("content")
    if not isinstance(content, str):
        raise ToolCallError("write", "content must be a string")
    if target.is_dir():
        raise ToolCallError("write", f"Path is a directory: {target}")

    try:
        encoded = content.encode("utf-8")
    except UnicodeError as exc:
        raise ToolCallError("write", f"Failed to encode content as UTF-8: {exc}") from None

    def _save(stream: BinaryIO, created: bool) -> _ToolResult:
        before = None if created else stream.read().decode("utf-8")
        _replace_contents(stream, encoded)
        lines = content.count("\n") + int(bool(content) and not content.endswith("\n"))
        return _WriteResult(path=str(target), operation="create" if before is None else "update",
                            before=before, after=content, bytes=len(encoded), lines=lines)

    return await _mutate_file(target, "write", _save, create=True)


def _validate_edit_hunks(
    raw_edits: list[dict[str, Any]],
    *,
    tool_name: str = "edit",
    accept_short_keys: bool = False,
) -> list[dict[str, Any]]:
    allowed = {"old_string", "new_string", "replace_all"}
    if accept_short_keys:
        allowed = allowed | {"old", "new"}
    normalized: list[dict[str, Any]] = []
    for i, change in enumerate(raw_edits):
        if not isinstance(change, dict):
            raise ToolCallError(tool_name, f"change {i + 1} must be a dict")
        if bad := sorted(set(change) - allowed):
            raise ToolCallError(
                tool_name,
                f"change {i + 1} has unsupported fields ({', '.join(bad)}); expected {{old_string, new_string[, replace_all]}}",
            )
        if accept_short_keys:
            if "old" in change and "old_string" in change:
                raise ToolCallError(tool_name, f"change {i + 1} got both 'old' and 'old_string'")
            if "new" in change and "new_string" in change:
                raise ToolCallError(tool_name, f"change {i + 1} got both 'new' and 'new_string'")
            old_val = change.get("old_string", change.get("old"))
            new_val = change.get("new_string", change.get("new"))
        else:
            old_val = change.get("old_string")
            new_val = change.get("new_string")
        if not isinstance(old_val, str) or not isinstance(new_val, str):
            raise ToolCallError(tool_name, f"change {i + 1} old_string and new_string must both be strings")
        if not old_val:
            raise ToolCallError(tool_name, f"change {i + 1} old_string must not be empty")
        if "replace_all" in change and type(change["replace_all"]) is not bool:
            raise ToolCallError(tool_name, f"change {i + 1} replace_all must be a bool")
        if old_val == new_val:
            raise ToolCallError(tool_name, f"change {i + 1} old_string and new_string are identical")
        if "\x00" in new_val:
            raise ToolCallError(tool_name, f"change {i + 1} new_string contains a NUL byte")
        normalized.append({
            "old_string": old_val,
            "new_string": new_val,
            "replace_all": change.get("replace_all", False),
        })
    return normalized


def _read_editable_text(raw_bytes: bytes, target: Path, *, tool_name: str = "edit") -> str:
    if len(raw_bytes) > _EDIT_MAX_BYTES:
        raise ToolCallError(tool_name, f"File exceeds edit limit ({_EDIT_MAX_BYTES} bytes): {target}")
    if b"\x00" in raw_bytes:
        raise ToolCallError(tool_name, f"Cannot edit binary file: {target}")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolCallError(tool_name, f"File is not valid UTF-8 ({target}): {exc}") from None


def _apply_edit_hunks(
    original: str,
    edits: list[dict[str, Any]],
    target: Path,
    *,
    tool_name: str = "edit",
) -> tuple[str, list[dict[str, Any]]]:
    text = original
    first_break = re.search(r"\r?\n", text)
    default_ending = first_break[0] if first_break else "\n"
    results = []
    for i, change in enumerate(edits, 1):
        old, new = change["old_string"], change["new_string"]
        explicit = "\r\n" in old or "\r\n" in new
        if explicit:
            # A literal LF must not match the second byte of a CRLF.
            pattern = re.compile(r"(?<!\r)\n".join(re.escape(part) for part in re.split(r"(?<!\r)\n", old)))
        else:
            pattern = re.compile(r"\r?\n".join(re.escape(part) for part in old.split("\n")))

        def replacement(match: re.Match[str]) -> str:
            if explicit:
                return new
            ending = re.search(r"\r?\n", match[0]) if "\n" in new else None
            return new.replace("\n", ending[0] if ending else default_ending)

        updated, count = pattern.subn(replacement, text)
        if not count or (count > 1 and not change.get("replace_all")):
            reason = "was not found" if not count else f"matches {count} places; add context or set replace_all=True"
            raise ToolCallError(
                tool_name,
                f"batch rejected (no change was applied): change {i} of {len(edits)} old_string {reason}",
            )
        results.append({"path": str(target), "before": text, "after": updated, "replacements": count})
        text = updated
    return text, results


async def _edit_impl(payload: dict[str, Any]) -> _ToolResult:
    target = _resolve_path(payload.get("file_path"), "edit")
    if target.is_dir():
        raise ToolCallError("edit", f"Path is a directory: {target}")

    raw_edits = payload.get("edits")
    if raw_edits is None:
        old_s = payload.get("old_string")
        new_s = payload.get("new_string")
        replace_all = payload.get("replace_all", False)
        if type(replace_all) is not bool:
            raise ToolCallError("edit", "replace_all must be a bool")
        edits = _validate_edit_hunks([{"old_string": old_s, "new_string": new_s, "replace_all": replace_all}])
    else:
        if {"old_string", "new_string", "replace_all"}.intersection(payload):
            raise ToolCallError("edit", "edits cannot be combined with single-edit arguments")
        if not isinstance(raw_edits, list) or not raw_edits or not all(isinstance(e, dict) for e in raw_edits):
            raise ToolCallError("edit", "edits must be a non-empty list of {old_string, new_string[, replace_all]}")
        edits = _validate_edit_hunks(raw_edits)

    def _apply(stream: BinaryIO, _created: bool) -> _ToolResult:
        original = _read_editable_text(stream.read(_EDIT_MAX_BYTES + 1), target)
        text, results = _apply_edit_hunks(original, edits, target)
        _replace_contents(stream, text.encode("utf-8"))
        result = _EditResult(applied=len(results), results=_wrap_nested(results))
        if raw_edits is None:
            result.update(results[0])
        return result

    return await _mutate_file(target, "edit", _apply)


def _normalize_hunk_entry(entry: Any, idx: int) -> dict[str, Any]:
    if isinstance(entry, dict):
        return _validate_edit_hunks([entry], tool_name="edit_many", accept_short_keys=True)[0]
    if isinstance(entry, tuple) and len(entry) in (2, 3):
        hunk: dict[str, Any] = {"old_string": entry[0], "new_string": entry[1]}
        if len(entry) == 3:
            hunk["replace_all"] = entry[2]
        return _validate_edit_hunks([hunk], tool_name="edit_many")[0]
    raise ToolCallError("edit_many", f"entry {idx} must be a {{old_string, new_string[, replace_all]}} dict or (old, new[, replace_all]) tuple")


def _normalize_edit_many_groups(edits: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    """Normalize dict or sequence edit specs into [(raw_path, [hunks...]), ...] preserving order."""
    raw_pairs: list[tuple[str, list[dict[str, Any]]]] = []
    if isinstance(edits, dict):
        if not edits:
            raise ToolCallError("edit_many", "edits must not be empty")
        for idx, (raw_path, spec) in enumerate(edits.items(), 1):
            path_str = os.fspath(raw_path) if isinstance(raw_path, os.PathLike) else raw_path
            if not isinstance(path_str, str) or not path_str.strip():
                raise ToolCallError("edit_many", f"entry {idx} path must be a non-empty string")
            if isinstance(spec, list):
                if not spec:
                    raise ToolCallError("edit_many", f"edits for {path_str!r} must not be empty")
                hunks = [_normalize_hunk_entry(item, j) for j, item in enumerate(spec, 1)]
            elif isinstance(spec, (dict, tuple)):
                hunks = [_normalize_hunk_entry(spec, idx)]
            else:
                raise ToolCallError("edit_many", f"edits for {path_str!r} must be a list of hunks, dict, or tuple")
            raw_pairs.append((path_str, hunks))
    elif isinstance(edits, (list, tuple)):
        if not edits:
            raise ToolCallError("edit_many", "edits must not be empty")
        for idx, item in enumerate(edits, 1):
            if isinstance(item, tuple) and len(item) in (3, 4):
                path_str = os.fspath(item[0]) if isinstance(item[0], os.PathLike) else item[0]
                if not isinstance(path_str, str) or not path_str.strip():
                    raise ToolCallError("edit_many", f"entry {idx} path must be a non-empty string")
                hunk = _normalize_hunk_entry(item[1:], idx)
                raw_pairs.append((path_str, [hunk]))
            elif isinstance(item, dict):
                if "path" in item and "file_path" in item:
                    raise ToolCallError("edit_many", f"entry {idx} got both 'path' and 'file_path'")
                raw_path = item.get("file_path", item.get("path"))
                path_str = os.fspath(raw_path) if isinstance(raw_path, os.PathLike) else raw_path
                if not isinstance(path_str, str) or not path_str.strip():
                    raise ToolCallError("edit_many", f"entry {idx} requires a non-empty 'path' or 'file_path'")
                rest = {k: v for k, v in item.items() if k not in ("path", "file_path")}
                if "edits" in rest:
                    if set(rest) != {"edits"}:
                        raise ToolCallError("edit_many", f"entry {idx} 'edits' cannot be combined with single-edit fields")
                    sub = rest["edits"]
                    if not isinstance(sub, list) or not sub:
                        raise ToolCallError("edit_many", f"entry {idx} 'edits' must be a non-empty list")
                    hunks = [_normalize_hunk_entry(h, j) for j, h in enumerate(sub, 1)]
                else:
                    hunks = [_normalize_hunk_entry(rest, idx)]
                raw_pairs.append((path_str, hunks))
            else:
                raise ToolCallError(
                    "edit_many",
                    f"entry {idx} must be a dict {{path, old_string, new_string[, replace_all]}} or (path, old, new[, replace_all]) tuple",
                )
    else:
        raise ToolCallError("edit_many", "edits must be a non-empty list of edit specs or a {path: edits} dict")

    # Group hunks targeting the same resolved path in first-seen order.
    grouped: dict[str, tuple[str, list[dict[str, Any]]]] = {}
    for raw_path, hunks in raw_pairs:
        try:
            key = str(Path(raw_path).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            key = raw_path
        if key in grouped:
            grouped[key][1].extend(hunks)
        else:
            grouped[key] = (raw_path, list(hunks))
    return list(grouped.values())


async def edit_many_impl(edits: Any, *, best_effort: bool = False) -> _EditManyResult:
    """Validate and apply multi-file edits atomically (all-or-nothing unless best_effort=True)."""
    if type(best_effort) is not bool:
        raise ToolCallError("edit_many", "best_effort must be a bool")
    groups = _normalize_edit_many_groups(edits)

    # Phase 1: pre-flight dry-run validation across every target file before touching disk.
    def _preflight() -> tuple[list[tuple[str, Path, list[dict[str, Any]]]], dict[str, str]]:
        ready: list[tuple[str, Path, list[dict[str, Any]]]] = []
        errs: dict[str, str] = {}
        for display_path, hunks in groups:
            try:
                target = _resolve_path(display_path, "edit_many")
                if target.is_dir():
                    raise ToolCallError("edit_many", f"Path is a directory: {target}")
                if not os.access(target, os.W_OK):
                    raise ToolCallError("edit_many", f"File is not writable: {target}")
                with target.open("rb") as src:
                    original = _read_editable_text(src.read(_EDIT_MAX_BYTES + 1), target, tool_name="edit_many")
                _apply_edit_hunks(original, hunks, target, tool_name="edit_many")
            except ToolCallError as exc:
                errs[display_path] = str(exc)
            except OSError as exc:
                errs[display_path] = f"Cannot read {display_path}: {exc}"
            else:
                ready.append((display_path, target, hunks))
        return ready, errs

    ready, errors = await asyncio.to_thread(_preflight)
    if errors and not best_effort:
        detail = "\n".join(f"  {path}: {msg}" for path, msg in errors.items())
        raise ToolCallError(
            "edit_many",
            f"batch rejected (no files were modified): {len(errors)} of {len(groups)} file(s) failed pre-flight:\n{detail}",
        )

    # Phase 2: commit each validated file under flock, re-checking hunks against live contents.
    applied_files: dict[str, _EditResult] = {}
    committed_targets: list[tuple[str, Path, str]] = []
    for display_path, target, hunks in ready:
        def _commit(stream: BinaryIO, _created: bool, *, _target: Path = target, _hunks: list[dict[str, Any]] = hunks) -> _EditResult:
            original = _read_editable_text(stream.read(_EDIT_MAX_BYTES + 1), _target, tool_name="edit_many")
            text, results = _apply_edit_hunks(original, _hunks, _target, tool_name="edit_many")
            _replace_contents(stream, text.encode("utf-8"))
            return _EditResult(applied=len(results), results=_wrap_nested(results))

        try:
            res = await _mutate_file(target, "edit_many", _commit)
            applied_files[display_path] = res
            committed_targets.append((display_path, target, res["results"][0]["before"]))
        except ToolCallError as exc:
            if not best_effort:
                rollback_errors: list[str] = []
                for prev_display, prev_target, prev_before in reversed(committed_targets):
                    def _restore(stream: BinaryIO, _created: bool, *, _data: bytes = prev_before.encode("utf-8")) -> bool:
                        _replace_contents(stream, _data)
                        return True
                    try:
                        await _mutate_file(prev_target, "edit_many", _restore)
                    except ToolCallError as rb_exc:
                        rollback_errors.append(f"{prev_display}: {rb_exc}")
                if rollback_errors:
                    raise ToolCallError(
                        "edit_many",
                        f"commit failed on {display_path}: {exc} (rollback failed for: {'; '.join(rollback_errors)})",
                    ) from None
                if committed_targets:
                    raise ToolCallError(
                        "edit_many",
                        f"commit failed on {display_path} (rolled back {len(committed_targets)} file(s)): {exc}",
                    ) from None
                raise
            errors[display_path] = str(exc)

    ordered_files = _NestedResult((p, applied_files[p]) for p, _ in groups if p in applied_files)
    ordered_errors = _NestedResult((p, errors[p]) for p, _ in groups if p in errors)
    total_applied = sum(res["applied"] for res in ordered_files.values())
    total_replacements = sum(step["replacements"] for res in ordered_files.values() for step in res["results"])
    return _EditManyResult(
        files=ordered_files,
        errors=ordered_errors,
        totalFiles=len(ordered_files),
        applied=total_applied,
        totalReplacements=total_replacements,
    )


async def _bash_stream(source: BinaryIO, label: str, capture_dir: Path | None) -> _NestedResult:
    source.seek(0)
    first = source.read(_BASH_MAX_BYTES + 1)
    truncated = len(first) > _BASH_MAX_BYTES
    kept_bytes = min(len(first), _BASH_MAX_BYTES)
    result = _NestedResult(
        text=first[:_BASH_MAX_BYTES].decode("utf-8", errors="replace"),
        truncated=truncated,
        keptBytes=kept_bytes,
    )
    if not truncated:
        result["totalBytes"] = len(first)
        return result
    if capture_dir is None:
        result["totalBytes"] = source.seek(0, os.SEEK_END)
        result["spillError"] = "no capture directory was configured"
        return result

    target = None
    digest = hashlib.sha256()
    total_bytes = 0
    try:
        capture_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="wb", dir=capture_dir, prefix=f"bash-{label}-",
                                         suffix=".bin", delete=False) as sink:
            target = Path(sink.name)
            chunk = first
            while chunk:
                sink.write(chunk)
                digest.update(chunk)
                total_bytes += len(chunk)
                # A large capture must let other foreground commands time out or be cancelled.
                await asyncio.sleep(0)
                chunk = source.read(256 * 1024)
    except OSError as exc:
        result["totalBytes"] = source.seek(0, os.SEEK_END)
        result["spillError"] = f"could not save full {label} in {capture_dir}: {exc}"
    else:
        result["totalBytes"] = total_bytes
        result["spillPath"] = str(target)
        result["spillSha256"] = digest.hexdigest()
    finally:
        if target is not None and "spillPath" not in result:
            try:
                target.unlink(missing_ok=True)
            except OSError as cleanup_error:
                reason = result.get("spillError", "capture cancelled")
                result["spillError"] = f"{reason}; could not remove partial file {target}: {cleanup_error}"
    return result


def _read_verified_spill(
    spill_path: str,
    stream: str,
    expected_total: int,
    expected_sha: str,
    expected_kept: int | None,
    expected_prefix: str,
) -> str:
    path = Path(spill_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"could not read full {stream} capture at {spill_path}: {exc}") from exc
    if len(raw) != expected_total:
        raise ValueError(
            f"capture size mismatch for {spill_path}: expected {expected_total} bytes, got {len(raw)} bytes"
        )
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(
            f"capture checksum mismatch for {spill_path}: expected {expected_sha}, got {actual_sha}"
        )
    if type(expected_kept) is int and raw[:expected_kept].decode("utf-8", errors="replace") != expected_prefix:
        raise ValueError(
            f"capture prefix mismatch for {spill_path}: file head does not match in-memory {stream}.text"
        )
    return raw.decode("utf-8", errors="replace")


async def require_complete_stream(receipt: Any, stream: str = "stdout", *, check_exit: bool = True) -> str:
    """Return the complete UTF-8 output for ``receipt[stream]``, verifying completeness and capture integrity."""
    if stream not in ("stdout", "stderr"):
        raise ValueError(f"stream must be 'stdout' or 'stderr', got {stream!r}")
    if not isinstance(receipt, dict):
        raise ValueError(f"receipt must be a bash result dict, got {type(receipt).__name__}")
    if receipt.get("kind") != "foreground":
        raise ValueError(f"command did not complete as a foreground run (kind={receipt.get('kind')!r})")
    if receipt.get("timedOut"):
        raise ValueError(f"command timed out after {receipt.get('timeoutMs')}ms; output may be incomplete")
    if receipt.get("signal"):
        raise ValueError(f"command exited with signal {receipt.get('signal')}; output may be incomplete")
    if receipt.get("stopped") or receipt.get("aborted"):
        raise ValueError("command was stopped or aborted; output may be incomplete")
    exit_code = receipt.get("exitCode")
    if type(exit_code) is not int:
        raise ValueError(f"command has invalid exitCode {exit_code!r}; output completeness cannot be verified")
    if check_exit and exit_code != 0:
        raise ValueError(
            f"command exited with exitCode={exit_code}; inspect r.stderr or pass check_exit=False if non-zero exit is expected"
        )

    output = receipt.get(stream)
    if not isinstance(output, dict) or not isinstance(output.get("text"), str):
        raise ValueError(f"receipt[{stream!r}] is missing or has no string 'text'")
    truncated = output.get("truncated")
    if type(truncated) is not bool:
        raise ValueError(f"receipt[{stream!r}]['truncated'] must be a bool, got {truncated!r}")

    if not truncated:
        total_bytes = output.get("totalBytes")
        kept_bytes = output.get("keptBytes")
        if total_bytes is not None and kept_bytes is not None and total_bytes != kept_bytes:
            raise ValueError(
                f"receipt[{stream!r}] claims truncated=False but totalBytes={total_bytes} != keptBytes={kept_bytes}"
            )
        return output["text"]

    spill_path = output.get("spillPath")
    if not isinstance(spill_path, str) or not spill_path:
        detail = output.get("spillError") or "no spillPath was recorded"
        raise ValueError(f"{stream} was truncated and cannot be verified complete ({detail})")

    expected_total = output.get("totalBytes")
    expected_sha = output.get("spillSha256")
    expected_kept = output.get("keptBytes")
    if type(expected_total) is not int or not isinstance(expected_sha, str) or not expected_sha:
        location = (
            f"existing unverified capture is at {spill_path}"
            if Path(spill_path).is_file()
            else f"referenced capture {spill_path} is missing"
        )
        raise ValueError(
            f"{stream} was truncated without integrity metadata (totalBytes/spillSha256), "
            f"so completeness cannot be verified; {location}"
        )

    return await asyncio.to_thread(
        _read_verified_spill,
        spill_path,
        stream,
        expected_total,
        expected_sha,
        expected_kept,
        output["text"],
    )


def _pyskill_commands_from_ns(skills_ns: Any) -> dict[str, str]:
    entries = getattr(skills_ns, "_entries", None)
    if not isinstance(entries, dict):
        return {}
    out: dict[str, str] = {}
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        doc_path = str(entry.get("doc_path") or "")
        if Path(doc_path).name != "PYSKILL.md":
            continue
        name = entry.get("name")
        if isinstance(name, str) and name:
            out[name] = str(key)
    return out


def _pyskill_exports_hint(skills_ns: Any, import_name: str) -> str:
    loaded = getattr(skills_ns, "_loaded", None)
    if not isinstance(loaded, dict):
        return ""
    mod = loaded.get(import_name)
    if mod is None:
        return ""
    names = [n for n in dir(mod) if not n.startswith("_") and callable(getattr(mod, n, None))]
    if not names:
        return ""
    shown = ", ".join(names[:12])
    more = f", +{len(names) - 12} more" if len(names) > 12 else ""
    return f" Exports: {shown}{more}."


async def _bash_impl(
    payload: dict[str, Any],
    *,
    capture_dir: Path | None = None,
    skills_ns: Any = None,
) -> _BashResult:
    command = payload.get("command")
    if not isinstance(command, str):
        raise ToolCallError("bash", f"command must be a non-empty string (got {type(command).__name__})")
    if not command.strip():
        raise ToolCallError("bash", "command must be a non-empty string")
    allow_skill_cli = payload.get("allow_skill_cli", False)
    if type(allow_skill_cli) is not bool:
        raise ToolCallError("bash", "allow_skill_cli must be a bool")
    if type(payload.get("run_in_background", False)) is not bool:
        raise ToolCallError("bash", "run_in_background must be a bool")
    if payload.get("run_in_background"):
        raise ToolCallError("bash", "run_in_background requires a host job queue; this helper runs in the foreground")
    if not allow_skill_cli and skills_ns is not None:
        from .skill_guards import detect_pyskill_cli_invocation

        hit = detect_pyskill_cli_invocation(command, _pyskill_commands_from_ns(skills_ns))
        if hit is not None:
            cli_name, import_name = hit
            hint = _pyskill_exports_hint(skills_ns, import_name)
            raise ToolCallError(
                "bash",
                f"{cli_name!r} is available as Python skill skills.{import_name}.{hint} "
                f"Call skills.{import_name} directly (await skills.describe({cli_name!r}) for docs, "
                f"await skills.reload({cli_name!r}) after editing source). "
                "Pass allow_skill_cli=True only when explicitly testing the CLI executable.",
            )
    raw_dir = payload.get("workdir")
    work_dir = _resolve_path(raw_dir, "bash") if raw_dir is not None else Path.cwd()
    if not work_dir.is_dir():
        raise ToolCallError("bash", f"workdir is not a directory: {work_dir}")
    stdin_text = payload.get("stdin")
    if stdin_text is not None and not isinstance(stdin_text, str):
        raise ToolCallError("bash", "stdin must be a string")
    timeout_ms = payload.get("timeoutMs")
    if timeout_ms is not None and (type(timeout_ms) not in (int, float) or not math.isfinite(timeout_ms) or timeout_ms <= 0):
        raise ToolCallError("bash", "timeoutMs must be a finite positive number")

    env = os.environ.copy()
    extra_env = payload.get("env")
    if extra_env is not None:
        if not isinstance(extra_env, dict):
            raise ToolCallError("bash", "env must be a dict of environment overrides")
        for k, v in extra_env.items():
            if v is None:
                env.pop(str(k), None)
            else:
                env[str(k)] = str(v)

    guard_err = check_all_command_guards(command, cwd=work_dir, env=env)
    if guard_err:
        raise ToolCallError("bash", guard_err)

    shell = shutil.which("bash")
    if not shell:
        raise ToolCallError("bash", "Bash executable not found on PATH")
    timed_out = False
    # Capture both streams independently even if the timeout interrupts communicate().
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            stdin_bytes = stdin_text.encode("utf-8") if stdin_text is not None else None
            proc = await asyncio.create_subprocess_exec(
                shell, "-c", command, cwd=work_dir, env=env, start_new_session=True,
                stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
                stdout=stdout, stderr=stderr,
            )
        except (OSError, ValueError) as exc:
            raise ToolCallError("bash", f"Cannot start bash: {exc}") from None
        try:
            await asyncio.wait_for(proc.communicate(stdin_bytes), None if timeout_ms is None else timeout_ms / 1000)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            timed_out = True
        streams = {}
        with ExitStack() as unfinished:
            for label, source in (("stdout", stdout), ("stderr", stderr)):
                stream = streams[label] = await _bash_stream(source, label, capture_dir)
                if "spillPath" in stream:
                    unfinished.callback(Path(stream.spillPath).unlink, missing_ok=True)
            unfinished.pop_all()
    rc = proc.returncode
    sig = signal.Signals(-rc).name if rc is not None and rc < 0 else None
    return _BashResult(
        kind="foreground", cwd=str(work_dir), command=command, description=payload.get("description"),
        exitCode=None if sig else rc, signal=sig, timedOut=timed_out, timeoutMs=timeout_ms,
        **streams,
    )


def _skipped_dirs(target: Path, pattern: str) -> set[str]:
    named = set(target.parts) | set(Path(pattern).parts)
    return {".git"} | (_IGNORED_DIRS - named)


def _skip_egg_info(target: Path, pattern: str) -> bool:
    return not any(part.endswith(".egg-info") for part in (*target.parts, *Path(pattern).parts))


def _has_ignore_markers(root: Path) -> bool:
    resolved = root.resolve()
    for directory in (resolved, *resolved.parents):
        if any((directory / marker).exists() for marker in _GREP_IGNORE_MARKERS):
            return True
    return False


def _path_matches(path: Path, pattern: str) -> bool:
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.name, pattern)
    if pattern.startswith("/"):
        return False
    names, parts = path.parts, Path(pattern).parts

    def match(i: int, j: int) -> bool:
        if j == len(parts):
            return i == len(names)
        if parts[j] == "**":
            return any(match(k, j + 1) for k in range(i, len(names) + 1))
        return i < len(names) and fnmatch.fnmatchcase(names[i], parts[j]) and match(i + 1, j + 1)

    return match(0, 0)


_IGNORE_FILE_ORDER = (".gitignore", ".ignore", ".rgignore")


def _parse_ignore_file(path: Path, base: Path) -> list[tuple[Path, str, bool, bool, bool]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rules: list[tuple[Path, str, bool, bool, bool]] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        while line.endswith(" ") and not line.endswith("\\ "):
            line = line[:-1]
        if not line or line.startswith("#"):
            continue
        if line.startswith(r"\#") or line.startswith(r"\!"):
            line = line[1:]
            negated = False
        elif line.startswith("!"):
            negated = True
            line = line[1:]
        else:
            negated = False
        if not line:
            continue
        dir_only = line.endswith("/")
        if dir_only:
            line = line.rstrip("/")
        if not line:
            continue
        anchored = line.startswith("/")
        if anchored:
            line = line.lstrip("/")
        if "/" in line:
            anchored = True
        rules.append((base, line, negated, dir_only, anchored))
    return rules


def _load_ignore_rules(directory: Path) -> list[tuple[Path, str, bool, bool, bool]]:
    rules: list[tuple[Path, str, bool, bool, bool]] = []
    for marker in _IGNORE_FILE_ORDER:
        candidate = directory / marker
        if candidate.is_file():
            rules.extend(_parse_ignore_file(candidate, directory))
    return rules


def _ancestor_ignore_rules(root: Path) -> list[tuple[Path, str, bool, bool, bool]]:
    ancestors: list[Path] = []
    for parent in root.parents:
        ancestors.append(parent)
        if (parent / ".git").exists():
            break
    rules: list[tuple[Path, str, bool, bool, bool]] = []
    for directory in reversed(ancestors):
        rules.extend(_load_ignore_rules(directory))
    return rules


def _is_ignored_by_rules(path: Path, *, is_dir: bool,
                         rules: list[tuple[Path, str, bool, bool, bool]]) -> bool:
    ignored = False
    for base, pattern, negated, dir_only, anchored in rules:
        if dir_only and not is_dir:
            continue
        try:
            rel = path.relative_to(base)
        except ValueError:
            continue
        matched = _path_matches(rel, pattern) if anchored else fnmatch.fnmatchcase(rel.name, pattern)
        if matched:
            ignored = not negated
    return ignored


def _walk_files(root: Path, skipped: set[str], errors: list[dict], *, normal_fallback: bool = False,
                skip_egg_info: bool = True, respect_ignore: bool = False):
    def record(exc: OSError) -> None:
        errors.append({"path": exc.filename or str(root), "error": str(exc)})

    root_resolved = root.resolve() if respect_ignore else None
    ancestor_rules = _ancestor_ignore_rules(root_resolved) if root_resolved is not None else []
    rules_by_dir: dict[Path, list[tuple[Path, str, bool, bool, bool]]] = {}

    for directory, subdirs, names in os.walk(root, onerror=record):
        if normal_fallback and (_GREP_IGNORE_MARKERS.intersection(names) or ".git" in subdirs):
            raise ToolCallError("grep", _GREP_NEEDS_RG)
        active_rules: list[tuple[Path, str, bool, bool, bool]] = []
        resolved_dir: Path | None = None
        if respect_ignore:
            resolved_dir = Path(directory).resolve()
            parent_rules = ancestor_rules if resolved_dir == root_resolved else rules_by_dir.get(resolved_dir.parent, ancestor_rules)
            local_rules = _load_ignore_rules(resolved_dir)
            active_rules = [*parent_rules, *local_rules] if local_rules else parent_rules
            rules_by_dir[resolved_dir] = active_rules
        subdirs[:] = sorted(
            d for d in subdirs
            if d not in skipped
            and not (skip_egg_info and d.endswith(".egg-info"))
            and not (normal_fallback and d.startswith("."))
            and not (active_rules and resolved_dir is not None
                     and _is_ignored_by_rules(resolved_dir / d, is_dir=True, rules=active_rules))
        )
        for name in sorted(names):
            if normal_fallback and name.startswith("."):
                continue
            if active_rules and resolved_dir is not None and _is_ignored_by_rules(resolved_dir / name, is_dir=False, rules=active_rules):
                continue
            yield Path(directory) / name


async def _glob_impl(payload: dict[str, Any]) -> _GlobResult:
    pattern = payload.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        raise ToolCallError("glob", "pattern must be a non-empty string")
    root = _resolve_path(payload.get("path") if payload.get("path") is not None else ".", "glob", absolute=False)
    if not root.is_dir():
        raise ToolCallError("glob", f"path is not a directory: {root}")
    scope = payload.get("scope", "normal")
    if scope not in ("normal", "all"):
        raise ToolCallError("glob", "scope must be 'normal' or 'all'")
    limit = payload.get("limit", 1000)
    if type(limit) is not int or limit < 1:
        raise ToolCallError("glob", "limit must be a positive integer")
    skipped = _skipped_dirs(root, pattern)
    skip_egg = _skip_egg_info(root, pattern)
    explicit_ignored = bool(_IGNORED_DIRS.intersection((*root.parts, *Path(pattern).parts))) or not skip_egg

    use_ignore = scope == "normal" and not explicit_ignored

    def _scan_walk() -> _GlobResult:
        matches = []
        errors = []
        for path in _walk_files(root, skipped, errors, skip_egg_info=skip_egg, respect_ignore=use_ignore):
            if not _path_matches(path.relative_to(root), pattern):
                continue
            try:
                info = path.stat()
            except OSError as exc:
                errors.append({"path": str(path), "error": str(exc)})
                continue
            if stat.S_ISREG(info.st_mode):
                matches.append((-info.st_mtime_ns, str(path)))
        matches.sort()
        return _GlobResult(root=str(root.absolute()), searchPath=str(root), pattern=pattern,
                           paths=[p for _, p in matches[:limit]], total=len(matches),
                           truncated=len(matches) > limit, unreadable=_wrap_nested(errors))

    rg = shutil.which("rg") if use_ignore else None
    if rg and await asyncio.to_thread(_has_ignore_markers, root):
        cmd = [rg, "--no-config", "--no-require-git", "--files", "--hidden", "--null"]
        for directory in sorted(skipped):
            cmd.extend(["--glob", f"!**/{directory}"])
        if skip_egg:
            cmd.extend(["--glob", "!**/*.egg-info"])
        operand = "./-" if str(root) == "-" else str(root)
        cmd.extend(["--", operand])
        errors: list[dict] = []
        candidates: list[Path] = []
        resolved_root: Path | None = None
        async with _rg_output(cmd, errors) as names:
            while True:
                try:
                    entry = await names.readuntil(b"\0")
                except asyncio.IncompleteReadError as exc:
                    if exc.partial:
                        raise ToolCallError("glob", "ripgrep returned an incomplete file name") from exc
                    break
                raw_path = Path(os.fsdecode(entry[:-1]))
                if root == Path("."):
                    rel = raw_path
                else:
                    try:
                        rel = raw_path.relative_to(root)
                    except ValueError:
                        if resolved_root is None:
                            resolved_root = root.resolve()
                        rel = raw_path.resolve().relative_to(resolved_root)
                if _path_matches(rel, pattern):
                    candidates.append(root / rel)

        def _stat_candidates() -> _GlobResult:
            matches = []
            for path in candidates:
                try:
                    info = path.stat()
                except OSError as exc:
                    errors.append({"path": str(path), "error": str(exc)})
                    continue
                if stat.S_ISREG(info.st_mode):
                    matches.append((-info.st_mtime_ns, str(path)))
            matches.sort()
            return _GlobResult(root=str(root.absolute()), searchPath=str(root), pattern=pattern,
                               paths=[p for _, p in matches[:limit]], total=len(matches),
                               truncated=len(matches) > limit, unreadable=_wrap_nested(errors))

        return await asyncio.to_thread(_stat_candidates)

    return await asyncio.to_thread(_scan_walk)


def _rg_text(field: dict, *, path: bool = False) -> str:
    if "text" in field:
        return field["text"]
    raw = base64.b64decode(field["bytes"])
    return os.fsdecode(raw) if path else raw.decode("utf-8", errors="replace")


def _rg_match_span(lines_field: dict, submatches: Any, line_len: int) -> tuple[int, int] | None:
    if not isinstance(submatches, list) or not submatches or not isinstance(submatches[0], dict):
        return None
    b_start, b_end = submatches[0].get("start"), submatches[0].get("end")
    if type(b_start) is not int or type(b_end) is not int or b_start < 0 or b_end < b_start:
        return None
    if "text" in lines_field:
        raw = lines_field["text"].encode("utf-8")
    elif "bytes" in lines_field:
        raw = base64.b64decode(lines_field["bytes"])
    else:
        return None
    raw = raw.removesuffix(b"\n").removesuffix(b"\r")
    b_start = min(b_start, len(raw))
    b_end = min(max(b_end, b_start), len(raw))
    c_start = len(raw[:b_start].decode("utf-8", errors="replace"))
    c_end = c_start + len(raw[b_start:b_end].decode("utf-8", errors="replace"))
    return min(c_start, line_len), min(c_end, line_len)


@asynccontextmanager
async def _rg_output(command: list[str], errors: list[dict]):
    # Stderr must drain even when stdout is capped or the caller stops reading file names.
    with tempfile.TemporaryFile() as diagnostics:
        try:
            proc = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                        stderr=diagnostics, limit=_GREP_MAX_BYTES)
        except (OSError, ValueError) as exc:
            raise ToolCallError("grep", f"Cannot start ripgrep: {exc}") from None
        try:
            yield proc.stdout
        finally:
            stopped_early = not proc.stdout.at_eof()
            if stopped_early and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.communicate()
        diagnostics.seek(0)
        message = diagnostics.read().decode("utf-8", errors="replace").strip()
    for line in message.splitlines():
        error = re.fullmatch(r"rg: (.+?): (.+\(os error \d+\).*)", line)
        if not error:
            raise ToolCallError("grep", message)
        errors.append({"path": error[1], "error": error[2]})
    if not stopped_early and proc.returncode not in (0, 1) and not message:
        raise ToolCallError("grep", f"ripgrep exited with status {proc.returncode}")


async def _matching_file_batches(names: asyncio.StreamReader, root: Path, include: str):
    batch = []
    size = 0
    while True:
        try:
            entry = await names.readuntil(b"\0")
        except asyncio.IncompleteReadError as exc:
            if exc.partial:
                raise ToolCallError("grep", "ripgrep returned an incomplete file name") from exc
            # rg still validates the regex when there are no eligible files.
            yield batch or [os.devnull]
            return
        path = os.fsdecode(entry[:-1])
        if not _path_matches(Path(path).relative_to(root), include):
            continue
        if batch and size + len(entry) > 32 * 1024:
            yield batch
            batch = []
            size = 0
        batch.append("./-" if path == "-" else path)
        size += len(entry)


async def _grep_impl(payload: dict[str, Any]) -> _GrepResult:
    pattern = payload.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        raise ToolCallError("grep", "pattern must be a non-empty string")
    target = _resolve_path(payload.get("path") if payload.get("path") is not None else ".", "grep", absolute=False)
    include = payload.get("include")
    if include is not None and (not isinstance(include, str) or not include):
        raise ToolCallError("grep", "include must be a non-empty glob string")
    scope = payload.get("scope", "normal")
    if scope not in ("normal", "all"):
        raise ToolCallError("grep", "scope must be 'normal' or 'all'")
    case_sensitive = payload.get("case_sensitive", True)
    fixed = payload.get("fixed_strings", False)
    if type(case_sensitive) is not bool or type(fixed) is not bool:
        raise ToolCallError("grep", "case_sensitive and fixed_strings must be bools")
    limit = payload.get("limit", _GREP_SHOW)
    if type(limit) is not int or limit < 1:
        raise ToolCallError("grep", "limit must be a positive integer")
    is_directory = target.is_dir()
    skipped = _skipped_dirs(target, include or "")
    errors: list[dict] = []
    matches: list[dict] = []

    def add(path: str, number: int, text: str, span: tuple[int, int] | None = None) -> bool:
        if len(matches) == limit:
            return False
        entry = {"path": path, "lineNumber": number, "line": text}
        if len(text) > _LINE_SHOW:
            kept_span = span if span is not None and span[1] > _LINE_SHOW else None
            matches.append(_SearchMatch(entry, span=kept_span))
        else:
            matches.append(_GrepMatch(entry))
        return True

    def python_search() -> bool:
        try:
            rx = re.compile(re.escape(pattern) if fixed else pattern, 0 if case_sensitive else re.IGNORECASE)
        except re.error as exc:
            raise ToolCallError("grep", f"Invalid regex: {exc}") from None
        normal = scope == "normal" and is_directory
        if normal and any((parent / marker).exists() for parent in target.resolve().parents
                          for marker in _GREP_IGNORE_MARKERS):
            raise ToolCallError("grep", _GREP_NEEDS_RG)
        files = _walk_files(target, skipped, errors, normal_fallback=normal) if is_directory else [target]
        retained_bytes = 0
        filter_noise = is_directory and scope == "normal" and include is None
        for path in files:
            if is_directory:
                if path.is_symlink() or (include and not _path_matches(path.relative_to(target), include)):
                    continue
                if filter_noise and _is_ignored_grep_file(path.name):
                    continue
            try:
                if not stat.S_ISREG(path.stat().st_mode):
                    continue
                with path.open("rb") as source:
                    if b"\x00" in source.read(4096):
                        continue
                    source.seek(0)
                    for number, raw in enumerate(source, 1):
                        line = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8", errors="replace")
                        if match := rx.search(line):
                            retained_bytes += len(raw) + len(os.fsencode(path))
                            span = match.span() if len(line) > _LINE_SHOW else None
                            if retained_bytes > _GREP_MAX_BYTES or not add(str(path), number, line, span):
                                return True
            except OSError as exc:
                errors.append({"path": str(path), "error": str(exc)})
        return False

    rg = shutil.which("rg")
    if not rg:
        capped = await asyncio.to_thread(python_search)
    else:
        traversal = [rg, "--no-config"]
        if scope == "all":
            traversal.extend(["--hidden", "--no-ignore"])
        for directory in sorted(skipped):
            traversal.extend(["--glob", f"!**/{directory}"])
        if is_directory and scope == "normal" and include is None:
            for glob_pat in _IGNORED_GREP_GLOBS:
                traversal.extend(["--glob", f"!{glob_pat}"])
        search = ["--json", "--max-count", str(limit + 1)]
        if not case_sensitive:
            search.append("--ignore-case")
        if fixed:
            search.append("--fixed-strings")
        search.extend(["--", pattern])
        size = 0

        async def search_paths(command: list[str], *, check_binary: bool = False) -> bool:
            nonlocal size
            pending = defaultdict(list)
            async with _rg_output(command, errors) as output:
                while True:
                    try:
                        raw = await output.readline()
                    except ValueError:  # A single event exceeded the stream limit.
                        return True
                    if not raw:
                        return False
                    size += len(raw)
                    if size > _GREP_MAX_BYTES:
                        return True
                    event = json.loads(raw)
                    data = event["data"]
                    if event["type"] == "match":
                        path = str(Path(_rg_text(data["path"], path=True)))
                        line = _rg_text(data["lines"]).removesuffix("\n").removesuffix("\r")
                        span = _rg_match_span(data["lines"], data.get("submatches"), len(line)) if len(line) > _LINE_SHOW else None
                        if check_binary:
                            pending[path].append((data["line_number"], line, span))
                        elif not add(path, data["line_number"], line, span):
                            return True
                    elif check_binary and event["type"] == "end":
                        # Explicit paths can emit matches before rg flags the file as binary.
                        path = str(Path(_rg_text(data["path"], path=True)))
                        rows = pending.pop(path, ())
                        if data.get("binary_offset") is None:
                            for number, line, span in rows:
                                if not add(path, number, line, span):
                                    return True

        operand = "./-" if str(target) == "-" else str(target)
        if include and is_directory:
            # A positive rg --glob overrides ignore files. Filter the eligible names instead.
            capped = False
            async with _rg_output([*traversal, "--files", "--null", "--", operand], errors) as names:
                async for batch in _matching_file_batches(names, target, include):
                    if await search_paths([rg, "--no-config", *search, *batch], check_binary=True):
                        capped = True
                        break
        else:
            capped = await search_paths([*traversal, *search, operand])
    root = target if is_directory else target.parent
    return _GrepResult(root=str(root.absolute()), searchPath=str(root), matches=_NestedList(matches), total=len(matches),
                       outputCapped=capped, scope=scope, unreadable=_wrap_nested(errors), skippedDirectories=sorted(skipped))


_IMPLS = {
    "read": _read_impl,
    "write": _write_impl,
    "edit": _edit_impl,
    "bash": _bash_impl,
    "glob": _glob_impl,
    "grep": _grep_impl,
}


BUILTIN_TOOL_NAMES = frozenset(_IMPLS)


class BuiltinTool:
    """Awaitable top-level helper matching DSH's positional/dict/keyword call contract."""

    __slots__ = ("_name", "__name__", "_doc", "_capture_dir", "_skills_ns")

    def __init__(
        self,
        name: str,
        doc: str,
        *,
        capture_dir: Path | None = None,
        skills_ns: Any = None,
    ) -> None:
        self._name = name
        self._capture_dir = capture_dir.absolute() if capture_dir is not None else None
        self._skills_ns = skills_ns
        self.__name__ = name
        self._doc = doc

    @property
    def __doc__(self) -> str:
        return self._doc

    def __call__(self, *args: Any, **kwargs: Any):
        payload = _fold_arguments(self._name, args, kwargs)
        if self._name == "bash":
            directory = getattr(self, "_capture_dir", None)
            skills_ns = getattr(self, "_skills_ns", None)
            if directory is not None or skills_ns is not None:
                return _bash_impl(payload, capture_dir=directory, skills_ns=skills_ns)
        return _IMPLS[self._name](payload)

    def __repr__(self) -> str:
        return f"<agy repl tool {self._name!r}>"


def create_builtin_tools(*, capture_dir: Path | None = None, skills_ns: Any = None) -> dict[str, Any]:
    """Build the six shortcuts with an optional session directory for complete Bash streams."""
    return {
        "read": BuiltinTool("read", "await read(path, *, offset=1, limit=2000, allow_cli_doc=False) -> numbered lines and .text for this page"),
        "write": BuiltinTool("write", "await write(path, content) -> UTF-8 create/update receipt with before and after"),
        "edit": BuiltinTool("edit", "await edit(path, old_string, new_string, *, replace_all=False) "
                                    "or await edit(path, edits=[{'old_string': ..., 'new_string': ...}]) -> literal changes, checked before writing"),
        "bash": BuiltinTool("bash", "await bash(command, description=None, *, workdir=None, stdin=None, "
                                    "timeoutMs=None, env=None, allow_skill_cli=False) -> foreground result; a timeout stops the local "
                                    "process group (cwd and timeout_ms are aliases)", capture_dir=capture_dir, skills_ns=skills_ns),
        "glob": BuiltinTool("glob", "await glob(pattern, path=None, *, scope='normal', limit=1000) -> files, newest first; patterns with / "
                                    "start at path (default: cwd), other patterns match basenames; scope='all' includes ignored files"),
        "grep": BuiltinTool("grep", "await grep(pattern, path=None, *, include=None, scope='normal', case_sensitive=True, "
                                    "fixed_strings=False, limit=250) -> matches and search completeness; scope='normal' skips hidden/ignored "
                                    "files (pass scope='all' for .* dirs like .agents); include filters eligible files by basename or, with /, "
                                    "relative to the search directory; .paths lists files from the retained matches in first-match order"),
        "ToolCallError": ToolCallError,
    }
