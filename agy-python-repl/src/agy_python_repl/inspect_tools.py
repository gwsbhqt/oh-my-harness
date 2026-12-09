"""High-density inspection primitives for Antigravity Python REPL cells."""

from __future__ import annotations

import ast
import asyncio
from collections import Counter
from collections.abc import Iterable
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import tomllib
from typing import Any

from .builtin_tools import (
    ToolCallError,
    _GlobResult,
    _GrepResult,
    _MAX_READ_LIMIT,
    _NestedResult,
    _READ_FAST_PATH_BYTES,
    _ReadLine,
    _ReadLineList,
    _ReadResult,
    _ToolResult,
    _glob_impl,
    _read_impl,
    _resolve_path,
    _wrap_nested,
)

_MAX_OUTLINE_FILE_BYTES = 1024 * 1024
_JS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)(?:\s+extends\s+([^\s{]+))?"),
    re.compile(r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*\([^)]*\))"),
    re.compile(r"^(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*="),
    re.compile(r"^(?:export\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)"),
    re.compile(
        r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*"
        r"(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^={]+?)?=>"
    ),
    re.compile(
        r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?function\*?\s*\("
    ),
)
_SHELL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{"),
    re.compile(r"^function\s+([A-Za-z_][\w-]*)\s*\{"),
)
_CODE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "js": _JS_PATTERNS,
    "vue": (
        re.compile(r"^<(template|script|style)(?:\s[^>]*)?>"),
        *_JS_PATTERNS,
    ),
    "go": (
        re.compile(r"^type\s+([A-Za-z_]\w*\s+(?:struct|interface))\b"),
        re.compile(r"^func\s+((?:\([^)]+\)\s*)?[A-Za-z_]\w*\([^)]*\))"),
    ),
    "rs": (
        re.compile(r"^(?:pub(?:\([^)]+\))?\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)"),
        re.compile(r"^impl(?:<[^>]+>)?\s+([A-Za-z_]\w*(?:\s+for\s+[A-Za-z_]\w*)?)"),
        re.compile(r"^(?:pub(?:\([^)]+\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*\([^)]*\))"),
    ),
    "sh": _SHELL_PATTERNS,
    "fish": (
        re.compile(r"^function\s+([A-Za-z_][\w.-]*)"),
    ),
    "yaml": (
        re.compile(r"^([A-Za-z0-9_.-]+)\s*:"),
    ),
    "css": (
        re.compile(r"^(@(?:media|keyframes|layer|mixin|function|supports|container)\s+[^{;]+)"),
        re.compile(r"^((?:[.#:\[]|[a-zA-Z])[^{;/@]*?)\s*\{"),
    ),
    "jvm": (
        re.compile(
            r"^(?:(?:public|private|protected|internal|abstract|final|sealed|open|data|enum|static)\s+)*"
            r"(?:class|interface|enum|record|object)\s+([A-Za-z_]\w*)"
        ),
        re.compile(
            r"^(?:(?:public|private|internal|inline|suspend|override)\s+)*"
            r"fun\s+(?:<[^>]+>\s+)?([A-Za-z_][\w.]*\([^)]*\))"
        ),
    ),
    "swift": (
        re.compile(
            r"^(?:(?:public|private|fileprivate|internal|open|final)\s+)*"
            r"(?:class|struct|enum|protocol|actor|extension)\s+([A-Za-z_]\w*)"
        ),
        re.compile(
            r"^(?:(?:public|private|fileprivate|internal|open|static|class|async)\s+)*"
            r"func\s+([A-Za-z_]\w*\([^)]*\))"
        ),
    ),
}
_EXT_TO_LANG: dict[str, str] = {
    ".ts": "js", ".tsx": "js", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
    ".vue": "vue",
    ".go": "go",
    ".rs": "rs",
    ".sh": "sh", ".bash": "sh", ".zsh": "sh",
    ".fish": "fish",
    ".yml": "yaml", ".yaml": "yaml",
    ".css": "css", ".scss": "css", ".less": "css",
    ".java": "jvm", ".kt": "jvm", ".kts": "jvm",
    ".swift": "swift",
}


def _short_text(text: str, limit: int = 80) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _short_val(value: Any, limit: int = 40) -> str:
    try:
        rendered = repr(value)
    except Exception:
        rendered = f"<{type(value).__name__}>"
    return rendered if len(rendered) <= limit else rendered[: limit - 1] + "…"


def _coerce_paths(target: Any, tool_name: str) -> tuple[list[str], str | None]:
    if isinstance(target, (str, os.PathLike)):
        return [os.fspath(target)], None
    if isinstance(target, _GlobResult):
        return [os.fspath(p) for p in target["paths"]], target.get("searchPath") or target.get("root")
    if isinstance(target, _GrepResult):
        return [os.fspath(p) for p in target.paths], target.get("searchPath") or target.get("root")
    if isinstance(target, dict):
        if isinstance(target.get("paths"), list):
            return [os.fspath(p) for p in target["paths"]], target.get("searchPath") or target.get("root")
        if isinstance(target.get("matches"), list):
            seen = list(dict.fromkeys(m["path"] for m in target["matches"] if isinstance(m, dict) and "path" in m))
            return [os.fspath(p) for p in seen], target.get("searchPath") or target.get("root")
    if isinstance(target, Iterable) and not isinstance(target, (bytes, bytearray)):
        return [os.fspath(p) for p in target], None
    raise ToolCallError(tool_name, "Expected a path, glob/grep result, or iterable of paths")


def _display_path(raw: str, root: str | None) -> str:
    if root:
        try:
            rel = Path(raw).relative_to(root)
            if ".." not in rel.parts:
                return str(rel)
        except ValueError:
            try:
                rel = Path(raw).resolve().relative_to(Path(root).resolve())
                if ".." not in rel.parts:
                    return str(rel)
            except ValueError:
                pass
    return raw


class _ReadManyFiles(_NestedResult):
    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_") and name not in self and name in ("lines", "text", "totalLines"):
            raise AttributeError(
                f"read_many().files is a {{path: read_result}} dict, not a single read result; "
                f"access r.files[path].{name} or iterate r.files.items()"
            )
        return super().__getattr__(name)


class _ReadManyResult(_ToolResult):
    __slots__ = ()

    def __missing__(self, key: Any) -> Any:
        if isinstance(key, str) and (key in self.get("files", {}) or key in self.get("errors", {}) or "/" in key):
            raise KeyError(
                f"{key!r} is not a top-level key of read_many(); access r.files[{key!r}] "
                "(top-level keys: 'files', 'errors', 'totalFiles', 'totalLines', 'totalBytes')"
            )
        return super().__missing__(key)

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_") and name not in self and name in ("lines", "text"):
            raise AttributeError(
                f"{name!r} is not a top-level attribute of read_many(); access r.files[path].{name}"
            )
        return super().__getattr__(name)

    def _render(self) -> str:
        files = self["files"]
        errors = self["errors"]
        kb = self["totalBytes"] / 1024.0
        lines = [
            f"── read_many · {self['totalFiles']} files · {self['totalLines']} lines · "
            f"{kb:.1f} KB · {len(errors)} errors (view of a dict) ──"
        ]
        for index, (path, page) in enumerate(files.items()):
            if index >= 50:
                lines.append(f"  … {len(files) - 50} more in r.files")
                break
            lines.append(f"  {path}: {len(page['lines'])}/{page['totalLines']} lines ({len(page.text)} chars)")
        for index, (path, message) in enumerate(errors.items()):
            if index >= 10:
                lines.append(f"  … {len(errors) - 10} more in r.errors")
                break
            lines.append(f"  error {path}: {_short_text(message, 120)}")
        return "\n".join(lines)


class _ReadSymbolResult(_ToolResult):
    __slots__ = ()

    def _render(self) -> str:
        syms = self["symbols"]
        lines = self["lines"]
        header = (
            f"── read_symbol · {self['path']} · {len(syms)} match(es) · "
            f"{len(lines)}/{self['totalLines']} lines (view of a dict) ──"
        )
        out = [header]
        for entry in lines[:120]:
            out.append(f"  L{entry['number']}: {entry['text']}")
        if len(lines) > 120:
            out.append(f"  … +{len(lines) - 120} more lines in r.text")
        return "\n".join(out)


class _OutlineResult(_ToolResult):
    __slots__ = ()

    def _render(self) -> str:
        files = self["files"]
        errors = self["errors"]
        trunc = " · truncated" if self.get("truncated") else ""
        lines = [
            f"── outline · {self['totalFiles']} files · {self['totalSymbols']} symbols{trunc} (view of a dict) ──"
        ]
        shown_lines = 0
        for file_idx, (path, symbols) in enumerate(files.items()):
            if file_idx >= 60 or shown_lines >= 220:
                lines.append(f"  … {len(files) - file_idx} more files in r.files")
                break
            if not symbols and len(files) > 1:
                continue
            lines.append(f"{path}:" if symbols else f"{path}: (no top-level symbols)")
            shown_lines += 1
            for sym in symbols:
                if shown_lines >= 220:
                    lines.append("  … output capped; inspect r.files for remaining symbols")
                    break
                span = f"L{sym['line']}-L{sym['endLine']}" if sym.get("endLine", sym["line"]) > sym["line"] else f"L{sym['line']}"
                doc = f"  # {sym['doc']}" if sym.get("doc") else ""
                lines.append(f"  {span} {sym['kind']} {sym['signature']}{doc}")
                shown_lines += 1
                for child in sym.get("children", ()):
                    if shown_lines >= 220:
                        break
                    cspan = f"L{child['line']}-L{child['endLine']}" if child.get("endLine", child["line"]) > child["line"] else f"L{child['line']}"
                    cdoc = f"  # {child['doc']}" if child.get("doc") else ""
                    lines.append(f"    {cspan} {child['signature']}{cdoc}")
                    shown_lines += 1
        for index, (path, message) in enumerate(errors.items()):
            if index >= 10:
                lines.append(f"  … {len(errors) - 10} more in r.errors")
                break
            lines.append(f"  error {path}: {_short_text(message, 120)}")
        return "\n".join(lines)


class _ProfileResult(_ToolResult):
    __slots__ = ()

    def __await__(self):
        async def _identity() -> _ProfileResult:
            return self

        return _identity().__await__()

    def _render(self) -> str:
        kind = self["kind"]
        if kind in ("table", "dataframe"):
            shape_str = f"{self['rows']} rows × {self['totalColumns']} cols"
            if self.get("truncatedColumns"):
                shape_str += f" (showing {len(self['columns'])})"
            lines = [f"── profile · {kind} · {shape_str} (view of a dict) ──"]
            for col in self["columns"]:
                types = "/".join(f"{t}:{c}" for t, c in col["types"].items())
                parts = [f"  {col['name']} [{types}]", f"nulls={col['nulls']}", f"distinct={col['distinct']}"]
                if "min" in col:
                    parts.append(f"range=[{col['min']} .. {col['median']} .. {col['max']}]")
                elif col.get("top"):
                    top_str = ", ".join(f"{item['value']}({item['count']})" for item in col["top"][:3])
                    parts.append(f"top=[{top_str}]")
                lines.append(" · ".join(parts))
            return "\n".join(lines)

        if kind == "dict":
            lines = [f"── profile · dict · {self['count']} keys (view of a dict) ──"]
            if self.get("valueTypes"):
                lines.append("  value_types: " + ", ".join(f"{k}={v}" for k, v in self["valueTypes"].items()))
            for row in self.get("fields", ()):
                size = f" len={row['length']}" if row.get("length") is not None else ""
                lines.append(f"  {row['key']}: {row['type']}{size} = {row['sample']}")
            if self.get("truncatedFields"):
                lines.append(f"  … {self['count'] - len(self.get('fields', ()))} more keys")
            return "\n".join(lines)

        if kind in ("sequence", "series"):
            lines = [f"── profile · {self.get('type', kind)} · len={self['count']} (view of a dict) ──"]
            if self.get("nulls") is not None:
                lines.append(f"  nulls={self['nulls']} · distinct={self.get('distinct', '?')}")
            if self.get("types"):
                lines.append("  types: " + ", ".join(f"{k}={v}" for k, v in self["types"].items()))
            if "min" in self:
                lines.append(f"  numeric: min={self['min']} · median={self['median']} · max={self['max']}")
            if self.get("top"):
                lines.append("  top: " + ", ".join(f"{item['value']}({item['count']})" for item in self["top"]))
            return "\n".join(lines)

        return f"── profile · {self.get('type', kind)} · {self.get('sample', '')} ──"


def _normalize_slice_ranges(spec: Any, raw_path: str) -> list[tuple[int, int]]:
    if isinstance(spec, tuple) and len(spec) == 2 and all(type(x) is int for x in spec):
        raw_ranges = [spec]
    elif isinstance(spec, list) and len(spec) == 2 and all(type(x) is int for x in spec):
        raw_ranges = [(spec[0], spec[1])]
    elif isinstance(spec, (list, tuple)) and spec:
        raw_ranges = []
        for item in spec:
            if not isinstance(item, (list, tuple)) or len(item) != 2 or not all(type(x) is int for x in item):
                raise ToolCallError("read_many", f"invalid line range {item!r} for {raw_path!r}; expected (start, end)")
            raw_ranges.append((item[0], item[1]))
    else:
        raise ToolCallError("read_many", f"invalid line ranges for {raw_path!r}; expected (start, end) or [(start, end), ...]")

    for start, end in raw_ranges:
        if start < 1 or end < start:
            raise ToolCallError("read_many", f"invalid line range ({start}, {end}) for {raw_path!r}; expected 1 <= start <= end")

    raw_ranges.sort()
    merged: list[tuple[int, int]] = []
    for start, end in raw_ranges:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    requested = sum(end - start + 1 for start, end in merged)
    if requested > _MAX_READ_LIMIT:
        raise ToolCallError(
            "read_many",
            f"requested {requested} lines across slices for {raw_path!r} (max {_MAX_READ_LIMIT})",
        )
    return merged


def _coerce_slice_map(target: Any) -> list[tuple[str, list[tuple[int, int]]]] | None:
    if not isinstance(target, dict) or isinstance(target, (_GlobResult, _GrepResult)):
        return None
    if isinstance(target.get("paths"), list) and all(isinstance(p, (str, os.PathLike)) for p in target["paths"]):
        return None
    if isinstance(target.get("matches"), list) and all(isinstance(m, dict) and "path" in m for m in target["matches"]):
        return None
    out: list[tuple[str, list[tuple[int, int]]]] = []
    for raw_path, spec in target.items():
        path_str = os.fspath(raw_path) if isinstance(raw_path, os.PathLike) else raw_path
        if not isinstance(path_str, str) or not path_str.strip():
            raise ToolCallError("read_many", "slice map keys must be non-empty paths")
        out.append((path_str, _normalize_slice_ranges(spec, path_str)))
    return out


async def _read_slices_file(raw_path: str, ranges: list[tuple[int, int]]) -> _ReadResult:
    target = _resolve_path(raw_path, "read")
    if target.is_dir():
        raise ToolCallError("read", f"Path is a directory, not a file: {target}")

    def _load() -> _ReadResult:
        lines: list[dict[str, Any]] = []
        total = 0
        range_idx = 0
        num_ranges = len(ranges)
        max_end = ranges[-1][1]
        try:
            file_size = target.stat().st_size
            if file_size <= _READ_FAST_PATH_BYTES:
                with target.open(encoding="utf-8", newline="\n") as source:
                    for total, line in enumerate(source, 1):
                        if "\x00" in line:
                            raise ToolCallError("read", f"Cannot read binary file: {target}")
                        while range_idx < num_ranges and total > ranges[range_idx][1]:
                            range_idx += 1
                        if range_idx < num_ranges and ranges[range_idx][0] <= total <= ranges[range_idx][1]:
                            text = line.removesuffix("\n").removesuffix("\r") if line.endswith("\n") else line
                            lines.append({"number": total, "text": text})
            else:
                with target.open("rb") as source:
                    if b"\x00" in source.read(8192):
                        raise ToolCallError("read", f"Cannot read binary file: {target}")
                    source.seek(0)
                    last_ended_nl = False
                    for raw_line in source:
                        total += 1
                        if b"\x00" in raw_line:
                            raise ToolCallError("read", f"Cannot read binary file: {target}")
                        last_ended_nl = raw_line.endswith(b"\n")
                        while range_idx < num_ranges and total > ranges[range_idx][1]:
                            range_idx += 1
                        if range_idx < num_ranges and ranges[range_idx][0] <= total <= ranges[range_idx][1]:
                            decoded = raw_line.decode("utf-8")
                            text = decoded.removesuffix("\n").removesuffix("\r") if decoded.endswith("\n") else decoded
                            lines.append({"number": total, "text": text})
                        if total >= max_end:
                            break
                    if total >= max_end and last_ended_nl:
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
        first_start = ranges[0][0]
        if first_start > max(total, 1):
            raise ToolCallError("read", f"offset {first_start} is out of range for {target} ({total} lines)")
        return _ReadResult(
            path=str(target),
            offset=first_start,
            lines=_ReadLineList(_ReadLine(row) for row in lines),
            totalLines=total,
            truncated=len(lines) < total,
        )

    return await asyncio.to_thread(_load)


async def read_many(
    paths: Any,
    *,
    offset: int = 1,
    limit: int = 200,
    concurrency: int = 16,
) -> _ReadManyResult:
    """Read multiple files concurrently (paths, glob/grep result, or {path: (start, end) | [(start, end), ...]})."""
    if type(concurrency) is not int or concurrency < 1:
        raise ToolCallError("read_many", "concurrency must be a positive integer")
    slice_map = _coerce_slice_map(paths)
    sem = asyncio.Semaphore(concurrency)
    files: dict[str, Any] = {}
    errors: dict[str, str] = {}

    if slice_map is not None:
        unique_paths = [p for p, _ in slice_map]

        async def _one_slice(raw_path: str, ranges: list[tuple[int, int]]) -> None:
            async with sem:
                try:
                    files[raw_path] = await _read_slices_file(raw_path, ranges)
                except ToolCallError as exc:
                    errors[raw_path] = str(exc)

        await asyncio.gather(*(_one_slice(p, r) for p, r in slice_map))
    else:
        path_list, _ = _coerce_paths(paths, "read_many")
        unique_paths = list(dict.fromkeys(path_list))

        async def _one(raw_path: str) -> None:
            async with sem:
                try:
                    files[raw_path] = await _read_impl({"file_path": raw_path, "offset": offset, "limit": limit})
                except ToolCallError as exc:
                    errors[raw_path] = str(exc)

        await asyncio.gather(*(_one(p) for p in unique_paths))

    ordered_files = _ReadManyFiles((p, files[p]) for p in unique_paths if p in files)
    ordered_errors = _NestedResult((p, errors[p]) for p in unique_paths if p in errors)
    total_lines = sum(len(page["lines"]) for page in ordered_files.values())
    total_bytes = sum(len(page.text.encode("utf-8", errors="replace")) for page in ordered_files.values())
    return _ReadManyResult(
        files=ordered_files,
        errors=ordered_errors,
        totalFiles=len(ordered_files),
        totalLines=total_lines,
        totalBytes=total_bytes,
    )


def _py_arg_text(arg: ast.arg, default: ast.expr | None = None) -> str:
    if default is None:
        return arg.arg
    try:
        rendered = ast.unparse(default)
    except Exception:
        rendered = "..."
    if len(rendered) > 20 or "\n" in rendered:
        rendered = "..."
    return f"{arg.arg}={rendered}"


def _py_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    parts: list[str] = []
    pos_all = [*args.posonlyargs, *args.args]
    pad = len(pos_all) - len(args.defaults)
    for idx, arg in enumerate(pos_all):
        default = args.defaults[idx - pad] if idx >= pad else None
        parts.append(_py_arg_text(arg, default))
        if args.posonlyargs and idx == len(args.posonlyargs) - 1:
            parts.append("/")
    if args.vararg:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(_py_arg_text(arg, default))
    if args.kwarg:
        parts.append(f"**{args.kwarg.arg}")
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({', '.join(parts)})"


def _outline_python(text: str, include_private: bool) -> list[dict[str, Any]]:
    tree = ast.parse(text)
    items: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if not include_private and node.name.startswith("_"):
                continue
            bases = ", ".join(_short_text(ast.unparse(b), 32) for b in node.bases)
            sig = f"{node.name}({bases})" if bases else node.name
            doc = _short_text(ast.get_docstring(node) or "", 72)
            children: list[dict[str, Any]] = []
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not include_private and child.name.startswith("_"):
                        continue
                    cdoc = _short_text(ast.get_docstring(child) or "", 64)
                    children.append({
                        "kind": "method",
                        "name": child.name,
                        "signature": _py_signature(child),
                        "line": child.lineno,
                        "endLine": child.end_lineno or child.lineno,
                        **({"doc": cdoc} if cdoc else {}),
                    })
                    if len(children) >= 30:
                        break
            items.append({
                "kind": "class",
                "name": node.name,
                "signature": sig,
                "line": node.lineno,
                "endLine": node.end_lineno or node.lineno,
                **({"doc": doc} if doc else {}),
                **({"children": children} if children else {}),
            })
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not include_private and node.name.startswith("_"):
                continue
            doc = _short_text(ast.get_docstring(node) or "", 72)
            items.append({
                "kind": "func",
                "name": node.name,
                "signature": _py_signature(node),
                "line": node.lineno,
                "endLine": node.end_lineno or node.lineno,
                **({"doc": doc} if doc else {}),
            })
    return items


def _outline_markdown(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^(#{1,3})\s+(.+?)\s*#*$", line)
        if match:
            items.append({
                "kind": f"h{len(match[1])}",
                "name": _short_text(match[2], 80),
                "signature": f"{match[1]} {_short_text(match[2], 72)}",
                "line": lineno,
                "endLine": lineno,
            })
    return items


def _json_key_spans(text: str) -> dict[str, tuple[int, int]]:
    dec = json.JSONDecoder()
    spans: dict[str, tuple[int, int]] = {}
    i, n = 0, len(text)
    line_no, counted_to = 1, 0
    while i < n and text[i].isspace():
        i += 1
    if i >= n or text[i] != "{":
        return spans
    i += 1
    while i < n:
        while i < n and (text[i].isspace() or text[i] == ","):
            i += 1
        if i >= n or text[i] == "}":
            break
        key_pos = i
        key, i = dec.raw_decode(text, i)
        while i < n and text[i].isspace():
            i += 1
        if i < n and text[i] == ":":
            i += 1
        while i < n and text[i].isspace():
            i += 1
        _, end = dec.raw_decode(text, i)
        line_no += text.count("\n", counted_to, key_pos)
        start_line = line_no
        line_no += text.count("\n", key_pos, end)
        counted_to = end
        if isinstance(key, str):
            spans[key] = (start_line, line_no)
        i = end
    return spans


def _advance_toml_state(line: str, ml: str | None, depth: int) -> tuple[str | None, int]:
    i, n, q = 0, len(line), None
    while i < n:
        ch = line[i]
        if ml is not None:
            if line.startswith(ml, i):
                ml = None
                i += 3
                continue
            if ml == '"""' and ch == "\\":
                i += 2
                continue
        elif q is not None:
            if ch == q:
                q = None
            elif q == '"' and ch == "\\":
                i += 2
                continue
        else:
            if ch == "#":
                break
            if line.startswith(('"""', "'''"), i):
                ml = line[i : i + 3]
                i += 3
                continue
            if ch in ('"', "'"):
                q = ch
            elif ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
        i += 1
    return ml, depth


def _toml_key_lines(text: str) -> dict[str, int]:
    lines: dict[str, int] = {}
    in_table, ml, depth = False, None, 0
    for lineno, raw in enumerate(text.splitlines(), 1):
        if ml is None and depth == 0:
            s = raw.strip()
            if s and not s.startswith("#"):
                if m := re.match(r'^\[+\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_-]+))', s):
                    in_table = True
                    lines.setdefault(m[1] or m[2] or m[3], lineno)
                elif not in_table and (m := re.match(r'^(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_-]+))\s*=', s)):
                    lines.setdefault(m[1] or m[2] or m[3], lineno)
        ml, depth = _advance_toml_state(raw, ml, depth)
    return lines


def _outline_structured(text: str, suffix: str) -> list[dict[str, Any]]:
    data = json.loads(text) if suffix == ".json" else tomllib.loads(text)
    if isinstance(data, dict):
        json_spans = _json_key_spans(text) if suffix == ".json" else {}
        toml_lines = _toml_key_lines(text) if suffix == ".toml" else {}
        items: list[dict[str, Any]] = []
        for idx, (key, val) in enumerate(data.items(), 1):
            if idx > 40:
                break
            tname = type(val).__name__
            detail = f"{tname}({len(val)})" if isinstance(val, (dict, list, tuple, str)) else _short_val(val, 24)
            if suffix == ".json":
                line, end_line = json_spans.get(str(key), (1, 1))
            else:
                line = toml_lines.get(str(key), 1)
                end_line = line
            items.append({"kind": "key", "name": str(key), "signature": f"{key}: {detail}", "line": line, "endLine": end_line})
        return items
    if isinstance(data, list):
        return [{"kind": "root", "name": "root", "signature": f"list({len(data)})", "line": 1, "endLine": 1}]
    return [{"kind": "root", "name": "root", "signature": type(data).__name__, "line": 1, "endLine": 1}]


def _outline_regex(text: str, patterns: tuple[re.Pattern[str], ...], include_private: bool) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line or line[0].isspace():
            continue
        for pat in patterns:
            match = pat.match(line)
            if match:
                sig = _short_text(match[1], 72)
                parts = sig.split("(", 1)[0].split()
                name = parts[-1] if parts else sig
                if not include_private and name.startswith("_"):
                    break
                items.append({"kind": "decl", "name": name, "signature": sig, "line": lineno, "endLine": lineno})
                break
    return items


def _extract_outline_file(path: Path, include_private: bool) -> list[dict[str, Any]]:
    info = path.stat()
    if info.st_size > _MAX_OUTLINE_FILE_BYTES:
        raise ValueError(f"File exceeds outline limit ({_MAX_OUTLINE_FILE_BYTES} bytes)")
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        raise ValueError("Cannot outline binary file")
    text = raw.decode("utf-8")
    suffix = path.suffix.lower()
    if suffix in (".py", ".pyi"):
        return _outline_python(text, include_private)
    if suffix in (".md", ".markdown"):
        return _outline_markdown(text)
    if suffix in (".json", ".toml"):
        return _outline_structured(text, suffix)
    lang = _EXT_TO_LANG.get(suffix)
    if lang is not None:
        return _outline_regex(text, _CODE_PATTERNS[lang], include_private)
    return _outline_regex(text, (*_CODE_PATTERNS["js"], *_CODE_PATTERNS["sh"]), include_private)


async def outline(
    target: Any,
    *,
    include_private: bool = False,
    max_files: int = 100,
) -> _OutlineResult:
    """Extract compact AST/symbol/heading/key outlines for a file, directory, or glob/grep result."""
    if type(max_files) is not int or max_files < 1:
        raise ToolCallError("outline", "max_files must be a positive integer")
    root: str | None = None
    truncated = False
    if isinstance(target, (str, os.PathLike)):
        candidate = Path(os.fspath(target)).expanduser()
        if not candidate.exists():
            raise ToolCallError("outline", f"Path does not exist: {candidate}")
        if candidate.is_dir():
            globbed = await _glob_impl({"pattern": "**/*", "path": os.fspath(candidate), "limit": max_files})
            paths = list(globbed["paths"])
            root = globbed.get("searchPath") or str(candidate)
            truncated = bool(globbed.get("truncated"))
        else:
            paths = [os.fspath(candidate)]
    else:
        paths, root = _coerce_paths(target, "outline")
        if len(paths) > max_files:
            paths = paths[:max_files]
            truncated = True

    def _run() -> _OutlineResult:
        files: dict[str, list[dict[str, Any]]] = {}
        errors: dict[str, str] = {}
        total_symbols = 0
        for raw_path in paths:
            label = _display_path(raw_path, root)
            try:
                syms = _extract_outline_file(Path(raw_path), include_private)
            except Exception as exc:
                errors[label] = str(exc)
            else:
                files[label] = syms
                total_symbols += len(syms) + sum(len(s.get("children", ())) for s in syms)
        return _OutlineResult(
            files=_wrap_nested(files),
            errors=_wrap_nested(errors),
            totalFiles=len(files),
            totalSymbols=total_symbols,
            truncated=truncated,
        )

    return await asyncio.to_thread(_run)


def _flatten_outline(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str | None]]:
    flat: list[tuple[dict[str, Any], str | None]] = []
    for sym in items:
        flat.append((sym, None))
        for child in sym.get("children", ()):
            flat.append((child, sym["name"]))
    return flat


async def read_symbol(
    path: Any,
    name: str,
    *,
    include_private: bool = True,
    max_lines: int = 200,
) -> _ReadSymbolResult:
    """Outline a file, locate a symbol by name (or Class.method), and read its body slice."""
    if not isinstance(name, str) or not name.strip():
        raise ToolCallError("read_symbol", "name must be a non-empty string")
    if type(max_lines) is not int or max_lines < 1:
        raise ToolCallError("read_symbol", "max_lines must be a positive integer")
    capped_max = min(max_lines, _MAX_READ_LIMIT)
    target = _resolve_path(path, "read_symbol", absolute=False)
    if not target.is_file():
        raise ToolCallError("read_symbol", f"Not a file: {target}")
    try:
        items = await asyncio.to_thread(_extract_outline_file, target, include_private)
    except (OSError, ValueError) as exc:
        raise ToolCallError("read_symbol", str(exc)) from None

    flat = _flatten_outline(items)
    exact: list[tuple[int, dict[str, Any], str | None]] = []
    suffix: list[tuple[int, dict[str, Any], str | None]] = []
    available: list[str] = []
    for idx, (sym, parent) in enumerate(flat):
        full = f"{parent}.{sym['name']}" if parent else sym["name"]
        available.append(full)
        if full == name or (parent is None and sym["name"] == name):
            exact.append((idx, sym, parent))
        elif parent is not None and sym["name"] == name:
            suffix.append((idx, sym, parent))

    matched = exact or suffix
    if not matched:
        preview = ", ".join(available[:15])
        more = f" (+{len(available) - 15} more)" if len(available) > 15 else ""
        raise ToolCallError(
            "read_symbol",
            f"Symbol {name!r} not found in {target}; available: {preview or '(none)'}{more}",
        )

    ranges: list[tuple[int, int]] = []
    matched_meta: list[dict[str, Any]] = []
    for idx, sym, parent in matched:
        start = sym["line"]
        end = sym.get("endLine", start)
        if end <= start:
            next_line = None
            for next_sym, _ in flat[idx + 1:]:
                if next_sym["line"] > start:
                    next_line = next_sym["line"]
                    break
            end = (next_line - 1) if next_line is not None else (start + capped_max - 1)
        end = max(start, min(end, start + capped_max - 1))
        ranges.append((start, end))
        meta = dict(sym)
        meta.pop("children", None)
        if parent:
            meta["parent"] = parent
        meta["endLine"] = end
        matched_meta.append(meta)

    rm = await read_many({str(target): ranges})
    if rm["errors"]:
        raise ToolCallError("read_symbol", next(iter(rm["errors"].values())))
    page = rm["files"][str(target)]
    return _ReadSymbolResult(
        path=str(target),
        symbol=name,
        symbols=_wrap_nested(matched_meta),
        lines=page["lines"],
        text=page["text"],
        totalLines=page["totalLines"],
    )


def _value_stats(values: list[Any], *, top_k: int) -> dict[str, Any]:
    type_counts: Counter[str] = Counter()
    nulls = 0
    nums: list[float] = []
    freq: Counter[str] = Counter()
    sample_repr: dict[str, str] = {}

    for item in values:
        if item is None or (type(item) is float and math.isnan(item)):
            nulls += 1
            type_counts["null"] += 1
            continue
        type_counts[type(item).__name__] += 1
        if type(item) in (int, float) and math.isfinite(item):
            nums.append(float(item))
        key = f"{type(item).__name__}:{_short_val(item, 40)}"
        freq[key] += 1
        sample_repr.setdefault(key, _short_val(item, 40))

    summary: dict[str, Any] = {
        "types": dict(type_counts.most_common()),
        "nulls": nulls,
        "distinct": len(freq),
        "top": [{"value": sample_repr[k], "count": c} for k, c in freq.most_common(top_k)],
    }
    if nums and len(nums) == len(values) - nulls:
        summary["min"] = min(nums)
        summary["median"] = statistics.median(nums)
        summary["max"] = max(nums)
    return summary


def profile(value: Any, *, max_cols: int = 30, top_k: int = 5) -> _ProfileResult:
    """Sync or await: summarize schema, nulls, types, numeric range, and top values."""
    if type(max_cols) is not int or max_cols < 1:
        raise ToolCallError("profile", "max_cols must be a positive integer")
    if type(top_k) is not int or top_k < 1:
        raise ToolCallError("profile", "top_k must be a positive integer")

    cls = type(value)
    pd_mod = sys.modules.get("pandas")
    if pd_mod is not None:
        if cls is getattr(pd_mod, "DataFrame", None):
            cols = list(value.columns)
            col_profiles = []
            for col_name in cols[:max_cols]:
                series = value[col_name]
                nulls = int(series.isna().sum())
                distinct = int(series.nunique(dropna=True))
                non_null = series.dropna()
                vc = non_null.value_counts().head(top_k)
                entry: dict[str, Any] = {
                    "name": str(col_name),
                    "types": {str(series.dtype): len(series)},
                    "nulls": nulls,
                    "distinct": distinct,
                    "top": [{"value": _short_val(k, 40), "count": int(v)} for k, v in vc.items()],
                }
                if pd_mod.api.types.is_numeric_dtype(series.dtype) and not pd_mod.api.types.is_bool_dtype(series.dtype) and len(non_null):
                    entry["min"] = float(non_null.min())
                    entry["median"] = float(non_null.median())
                    entry["max"] = float(non_null.max())
                col_profiles.append(entry)
            return _ProfileResult(
                kind="dataframe",
                rows=int(len(value)),
                totalColumns=len(cols),
                truncatedColumns=len(cols) > max_cols,
                columns=_wrap_nested(col_profiles),
            )
        if cls is getattr(pd_mod, "Series", None):
            nulls = int(value.isna().sum())
            non_null = value.dropna()
            vc = non_null.value_counts().head(top_k)
            out: dict[str, Any] = {
                "kind": "series",
                "type": f"Series[{value.dtype}]",
                "count": int(len(value)),
                "nulls": nulls,
                "distinct": int(value.nunique(dropna=True)),
                "top": [{"value": _short_val(k, 40), "count": int(v)} for k, v in vc.items()],
            }
            if pd_mod.api.types.is_numeric_dtype(value.dtype) and not pd_mod.api.types.is_bool_dtype(value.dtype) and len(non_null):
                out["min"] = float(non_null.min())
                out["median"] = float(non_null.median())
                out["max"] = float(non_null.max())
            return _ProfileResult(**out)

    if isinstance(value, (list, tuple)) and value and all(isinstance(row, dict) for row in value):
        col_names: list[str] = list(dict.fromkeys(k for row in value for k in row.keys()))
        columns = []
        for col_name in col_names[:max_cols]:
            col_vals = [row.get(col_name) for row in value]
            columns.append({"name": str(col_name), **_value_stats(col_vals, top_k=top_k)})
        return _ProfileResult(
            kind="table",
            rows=len(value),
            totalColumns=len(col_names),
            truncatedColumns=len(col_names) > max_cols,
            columns=_wrap_nested(columns),
        )

    if isinstance(value, Counter):
        items_list = [{"value": _short_val(k, 40), "count": c} for k, c in value.most_common(top_k)]
        return _ProfileResult(
            kind="sequence",
            type="Counter",
            count=sum(value.values()),
            distinct=len(value),
            top=_wrap_nested(items_list),
        )

    if isinstance(value, dict):
        type_counts = Counter(type(v).__name__ for v in value.values())
        fields = []
        for idx, (k, v) in enumerate(value.items()):
            if idx >= max_cols:
                break
            length = len(v) if isinstance(v, (str, bytes, list, tuple, dict, set, frozenset)) else None
            fields.append({
                "key": _short_val(k, 40),
                "type": type(v).__name__,
                "length": length,
                "sample": _short_val(v, 48),
            })
        return _ProfileResult(
            kind="dict",
            count=len(value),
            valueTypes=dict(type_counts.most_common()),
            fields=_wrap_nested(fields),
            truncatedFields=len(value) > max_cols,
        )

    if isinstance(value, (list, tuple, set, frozenset)):
        seq = list(value)
        return _ProfileResult(
            kind="sequence",
            type=type(value).__name__,
            count=len(seq),
            **_value_stats(seq, top_k=top_k),
        )

    return _ProfileResult(kind="scalar", type=type(value).__name__, count=1, sample=_short_val(value, 120))


INSPECT_RESULT_DICT_TYPES = (_ReadManyFiles, _ReadManyResult, _ReadSymbolResult, _OutlineResult, _ProfileResult)
