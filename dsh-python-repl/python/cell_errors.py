"""Short cell errors: the model's own lines, one line for frames elsewhere, the message once.

A cell's error reaches the model as `Ename: evalue` followed by the traceback,
whose last line repeats that message. Bridge, asyncio and thread-pool frames
can obscure the cell code that needs attention. Keep every frame in the
session's own code (cells and functions defined in them), and collapse frames
elsewhere to one marker line. Preserve the frame that raised a non-business
error inside a library or skill, where the underlying bug can be fixed.
"""
from __future__ import annotations

import re
import traceback

_CARET = re.compile(r"^\s*[\^~]+\s*$")
_SOURCE_CHARS = 300
_KEPT_FRAMES = 24
_CHAIN = 3


def _where(filename: str) -> tuple[str, str]:
    """(kind, label) of a frame outside the session's cells."""
    path = filename.replace("\\", "/")
    if "/dsh-python-repl/python/" in path or "/vendor/prime/" in path or ("/kernel-sources/" in path and "/python/" in path):
        return "bridge", "the DSH bridge"
    match = re.search(r"/skills/([^/]+)/", path) or re.search(r"/src/([^/]+)/", path)
    if match:
        return "library", f"skill {match.group(1).replace('_', '-')}"
    match = re.search(r"/site-packages/([^/]+)", path)
    if match:
        return "library", match.group(1).split(".")[0]
    match = re.search(r"/lib/python3\.\d+/(?:([^/.]+)/|([^/]+)\.py$)", path)
    if match:
        return "stdlib", match.group(1) or match.group(2)
    return "library", path.rsplit("/", 1)[-1]


def _frame(summary: traceback.FrameSummary) -> str:
    text = traceback.StackSummary.from_list([summary]).format()[0]
    kept = []
    for line in text.splitlines():
        if _CARET.match(line) and len(line) > 80:
            continue
        if line.startswith("    ") and len(line) > _SOURCE_CHARS + 4:
            line = line[: _SOURCE_CHARS + 4] + " …"
        kept.append(line)
    return "\n".join(kept) + "\n"


def _marker(labels: list[str], count: int) -> str:
    names = ", ".join(dict.fromkeys(labels))
    return f"  [{count} frame{'s' if count != 1 else ''} inside {names} not shown]\n"


def _stack_lines(stack, business: bool) -> list[str]:
    frames = list(stack)
    out: list[str] = []
    run: list[tuple[str, str]] = []
    for index, summary in enumerate(frames):
        if summary.filename.startswith("<cell-"):
            if run:
                out.append(_marker([label for _, label in run], len(run)))
                run = []
            out.append(_frame(summary))
            continue
        kind, label = _where(summary.filename)
        last = index == len(frames) - 1
        if last and not business and kind == "library":
            if run:
                out.append(_marker([lbl for _, lbl in run], len(run)))
                run = []
            out.append(_frame(summary))
        else:
            run.append((kind, label))
    if run:
        out.append(_marker([label for _, label in run], len(run)))
    if len(out) > _KEPT_FRAMES:
        half = _KEPT_FRAMES // 2
        out = out[:half] + [f"  [{len(out) - _KEPT_FRAMES} more lines not shown]\n"] + out[-half:]
    return out


def compact(exc: BaseException, cell_stack, business) -> list[str] | None:
    """Traceback lines for the host to append after `Ename: evalue`, or None to keep Prime's.

    `cell_stack` is Prime's _cell_stack; `business(exc)` says whether the
    exception is an expected outcome (a tool or skill reporting failure) whose
    frames outside the cell never help.
    """
    te = traceback.TracebackException.from_exception(exc)
    if cell_stack(te.stack) is None:
        return None
    chain: list[tuple[traceback.TracebackException, str | None]] = []
    current, seen = te, set()
    while current is not None and id(current) not in seen and len(chain) < _CHAIN:
        seen.add(id(current))
        if current.__cause__ is not None:
            chain.append((current, "\nThe above exception was the direct cause of the following exception:\n\n"))
            current = current.__cause__
        elif current.__context__ is not None and not current.__suppress_context__:
            chain.append((current, "\nDuring handling of the above exception, another exception occurred:\n\n"))
            current = current.__context__
        else:
            chain.append((current, None))
            current = None
    lines: list[str] = []
    for position, (entry, _) in enumerate(reversed(chain)):
        outermost = position == len(chain) - 1
        stack = cell_stack(entry.stack) if outermost else entry.stack
        if stack:
            lines.append("Traceback (most recent call last):\n")
            lines.extend(_stack_lines(stack, business(exc) if outermost else False))
        only = list(entry.format_exception_only())
        # The host already printed `Ename: evalue` for the outermost exception; keep only its notes.
        lines.extend(only[1:] if outermost else only)
        if not outermost:
            lines.append(chain[len(chain) - 2 - position][1] or "")
    return lines


_SCAN_BYTES = 2_000_000
_OLD_LINES = 60
_SHOWN_LINES = 12
_QUOTED_PATH = re.compile(r'"(/[^"]+)"')


def _near_paths(path: str) -> str | None:
    """Close names next to a path that does not exist, or the deepest directory that does."""
    import difflib
    import os

    parent, name = os.path.split(os.path.normpath(path))
    probe = parent
    while probe and not os.path.isdir(probe):
        probe = os.path.dirname(probe) if os.path.dirname(probe) != probe else ""
    if not probe:
        return None
    if probe != parent:
        return f"{parent} does not exist either; the deepest existing directory is {probe}."
    try:
        entries = os.listdir(parent)
    except OSError:
        return None
    close = difflib.get_close_matches(name, entries, n=3, cutoff=0.6)
    if not close:
        return f"Nothing in {parent} is named like {name!r}."
    return "Similar names in that directory: " + ", ".join(os.path.join(parent, c) for c in close) + "."


def _closest_text(path: str, old: str) -> str | None:
    """The lines of `path` most like `old`, numbered, when they are close enough to be the intended text."""
    import difflib

    try:
        with open(path, "rb") as fh:
            raw = fh.read(_SCAN_BYTES + 1)
    except OSError:
        return None
    if len(raw) > _SCAN_BYTES:
        return None
    try:
        lines = raw.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return None
    want = old.strip("\n").split("\n")
    if not want or len(want) > _OLD_LINES:
        return None
    k = len(want)
    head = want[0].strip()
    # Rank start lines by their first line, then compare whole windows for the best few.
    starts = sorted(range(max(1, len(lines) - k + 1)),
                    key=lambda i: -difflib.SequenceMatcher(None, lines[i].strip(), head).quick_ratio())[:8]
    target = "\n".join(want)
    best, score = None, 0.0
    for i in starts:
        ratio = difflib.SequenceMatcher(None, "\n".join(lines[i:i + k]), target).ratio()
        if ratio > score:
            best, score = i, ratio
    if best is None or score < 0.6:
        return None
    shown = lines[best:best + min(k, _SHOWN_LINES)]
    body = "\n".join(f"{best + 1 + j}: {line[:200]}" for j, line in enumerate(shown))
    more = f"\n… {k - len(shown)} more lines" if k > len(shown) else ""
    return f"Closest text in the file (lines {best + 1}-{best + k}, {score:.0%} alike); copy old_string from it:\n{body}{more}"


def _edit_target(message: str, args) -> tuple[str, str] | None:
    """(path, old_string) of the change an edit error is about."""
    if not isinstance(args, dict) or not isinstance(args.get("file_path"), str):
        return None
    edits = args.get("edits")
    if isinstance(edits, list):
        which = re.search(r"change (\d+)", message)
        index = int(which.group(1)) - 1 if which else 0
        change = edits[index] if 0 <= index < len(edits) and isinstance(edits[index], dict) else None
        old = change.get("old_string") if change else None
    else:
        old = args.get("old_string")
    return (args["file_path"], old) if isinstance(old, str) and old else None


def _line_count(path: str) -> int | None:
    """Lines as the host's read counts them: a final line break does not start another line."""
    try:
        with open(path, "rb") as fh:
            breaks, last = 0, b""
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                breaks += chunk.count(b"\n")
                last = chunk[-1:]
    except OSError:
        return None
    return breaks + (1 if last not in (b"", b"\n") else 0)


def tool_hint(message: str, args=None, *, tool_name: str | None = None) -> str | None:
    """Suggest a next step for tool argument and file-access failures.

    Where the file system can say more (a near path, the closest text, the
    line count), include that evidence. Return None when the host already
    says what to do.
    """
    try:
        extra = _next_step(message, args, tool_name)
    except Exception:  # noqa: BLE001 - a hint must never break error reporting
        extra = None
    if extra is not None:
        return extra
    cap = re.search(r"background job limit reached.*?\(limit: (\d+)\)", message)
    if cap:
        # Parallel bash calls can each become a job and exhaust the shared job limit.
        return (
            f"A bash call still running after a few seconds becomes a background job, each call in an asyncio.gather included, "
            f"and at most {cap.group(1)} run at once; this call waited for a free slot as long as a cell waits and none came. Run the batch as one command (a shell loop, or xargs -P 4) so it is one job; "
            "jobs left running by earlier cells count too: tools.job_list({}) lists them."
        )
    if re.fullmatch(r"unknown job [\w-]+", message.strip()):
        # Job records are ephemeral; a missing record does not prove the external action failed.
        return ("DSH keeps job records in memory only: a DSH restart, the end of a subagent's turn (its jobs are stopped) "
                "and a bash call that already returned its result all remove them, so this id can no longer be read or stopped. "
                "Check what the command left behind (files, git status, logs) before deciding to run it again.")
    if re.search(r"replace_all|provide a more specific|read it again|use glob", message, re.I):
        return None
    if re.search(r"old_string (?:matched|matches) \d+", message):
        return "Make old_string longer so it matches exactly one place, or pass replace_all=True to change every match."
    if "must differ" in message:
        return "old_string and new_string are the same, so nothing would change; the file may already have the new text — read it to check."
    if "limit must be less than or equal to" in message:
        return "read returns at most 2000 lines per call: continue at r['lines'][-1]['number'] + 1 (await repl.read_window(r) gives next_offset)."
    if re.search(r"old_string (?:was )?not found", message):
        return "The file does not contain that exact text (spaces, quotes and line breaks count): read those lines again and copy old_string from them."
    if re.search(r"cannot read .*not found|no such file", message, re.I):
        return "Check the path: await glob('**/<name>', path=<dir>) finds a file; a relative path starts at the session's working directory."
    return None


_NAMES_SHOWN = 10


def _source_range(tb):
    """Instruction start and end in the same UTF-8 byte offsets as the AST, when available."""
    frame = traceback.extract_tb(tb, limit=1)[0]
    start, end = (frame.lineno, frame.colno), (frame.end_lineno, frame.end_colno)
    return None if None in start or None in end else (start, end)


def _target_names(target):
    import ast

    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
        for child in ast.iter_child_nodes(target):
            yield from _target_names(child)


def _defined(stmt) -> list[str]:
    """Top-level names a statement would bind: def, class, import, plain assignment."""
    import ast

    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt.name]
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        return [(alias.asname or alias.name).split(".")[0] for alias in stmt.names if alias.name != "*"]
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        targets = [stmt.target]
    else:
        return []
    return [name for target in targets for name in _target_names(target)]


def skipped_note(exc: BaseException) -> str | None:
    """Which later statements of the failed cell never ran, and what they would have defined.

    A cell that fails on line 3 never reaches the `def helper` on line 10, and
    a later NameError does not identify that earlier failure. Inspect only
    top-level statements, including completed statements sharing the failed line.
    """
    import ast
    import linecache

    tb = exc.__traceback__
    while tb is not None and not tb.tb_frame.f_code.co_filename.startswith("<cell-"):
        tb = tb.tb_next
    if tb is None:
        return None
    filename = tb.tb_frame.f_code.co_filename
    namespace = tb.tb_frame.f_globals
    line = tb.tb_lineno
    try:
        tree = ast.parse("".join(linecache.getlines(filename)))
    except SyntaxError:
        return None
    body = tree.body
    position = _source_range(tb)
    at = None
    completed = 0
    for i, stmt in enumerate(body):
        if stmt.lineno <= line <= (stmt.end_lineno or stmt.lineno):
            # Without a matching instruction range, only statements after the last candidate are certain.
            at = i
            if (position is not None and (stmt.lineno, stmt.col_offset) <= position[0]
                    and position[1] <= (stmt.end_lineno, stmt.end_col_offset)):
                completed = sum(previous.end_lineno == line for previous in body[:i])
                break
    if at is None:
        return None
    stopped = f"The cell stopped at line {line}"
    if completed:
        prefix = "the first statement" if completed == 1 else f"the first {completed} statements"
        stopped += f" after {prefix} completed"
    later = body[at + 1:]
    if not later:
        return f"{stopped}.\n" if completed else None
    names = list(dict.fromkeys(name for stmt in later for name in _defined(stmt)))
    first, last = later[0].lineno, later[-1].end_lineno or later[-1].lineno
    spans = []
    if first == body[at].end_lineno:
        count = sum(stmt.lineno == first for stmt in later)
        suffix = "the last statement" if count == 1 else f"the last {count} statements"
        spans.append(f"{suffix} on line {first}")
        first += 1
    if first <= last:
        spans.append(f"line {first}" if first == last else f"lines {first}-{last}")
    span = " and ".join(spans)
    if not names:
        return f"{stopped}; {span} did not run.\n"
    missing = [n for n in names if n not in namespace]
    kept = [n for n in names if n in namespace]
    parts = []
    if missing:
        parts.append(f"not defined: {', '.join(missing[:_NAMES_SHOWN])}" + (f" (+{len(missing) - _NAMES_SHOWN} more)" if len(missing) > _NAMES_SHOWN else ""))
    if kept:
        parts.append(f"previous values kept: {', '.join(kept[:_NAMES_SHOWN])}" + (f" (+{len(kept) - _NAMES_SHOWN} more)" if len(kept) > _NAMES_SHOWN else ""))
    return f"{stopped}; {span} did not run, so {'; '.join(parts)}.\n"


def _next_step(message: str, args, tool_name: str | None) -> str | None:
    """Use the session catalog for missing skill references and file evidence for read/edit errors."""
    if tool_name == "grep":
        path = args.get("path") if isinstance(args, dict) else None
        # The bridge carries the rendered root error with grep's own working directory.
        diagnostic, end, _ = message.rpartition(" 解析）。")
        if not end or not isinstance(path, str):
            return None
        prefix = f"grep 路径不存在：{path}（相对路径按工作区 "
        if diagnostic.startswith(prefix):
            from skills import missing_resource_hint

            return missing_resource_hint(path, grep_workdir=diagnostic[len(prefix):])
        return None
    if re.search(r"old_string (?:was )?not found", message):
        target = _edit_target(message, args)
        return None if target is None else _closest_text(*target)
    if re.search(r"cannot read .*not found|no such file", message, re.I):
        quoted = _QUOTED_PATH.search(message)
        if quoted is None:
            return None
        path = quoted[1]
        if isinstance(args, dict) and "file_path" in args and message == f'cannot read "{path}": not found':
            from skills import missing_resource_hint

            skill_hint = missing_resource_hint(path)
            if skill_hint is not None:
                return skill_hint
        near = _near_paths(path)
        return None if near is None else f"{near} await glob('**/<name>', path=<dir>) searches deeper."
    found = re.search(r"offset (\d+) is out of range", message)
    if found:
        # Prefer the host's line count so the hint uses the same trailing-newline convention.
        stated = re.search(r"\((\d+) lines?\)", message)
        quoted = _QUOTED_PATH.search(message)
        total = int(stated.group(1)) if stated else None if quoted is None else _line_count(quoted.group(1))
        if total is None:
            return None
        if total == 0:
            return "The file is empty: there is nothing to read past line 1."
        return f"The file has {total} line{'s' if total != 1 else ''}; pass an offset from 1 to {total}."
    return None


# Hints for interface mistakes: awaiting a synchronous result, using an un-awaited
# coroutine, treating text or a list as a dict, passing unsupported parameters,
# guessing a key, or importing from `skills`.
# Each hint names the failing expression, found by the exact source position Python 3.11+ records;
# values are looked up without running user code (no properties, no __getattr__ on user objects), and
# anything that cannot be confirmed gets the generic sentence or no hint at all.

_EXPR_CHARS = 80
_KEYS_SHOWN = 12


def exception_hint(exc: BaseException) -> str | None:
    """One line on how to write the failing expression correctly, or None when unsure."""
    try:
        return _exception_hint(exc)
    except Exception:  # noqa: BLE001 - a hint must never break error reporting
        return None


def _site(exc: BaseException):
    """(frame, node) where the exception was raised: the innermost frame and the AST node at its exact position."""
    import ast
    import linecache

    tb = exc.__traceback__
    if tb is None:
        return None, None
    while tb.tb_next is not None:
        tb = tb.tb_next
    frame = tb.tb_frame
    position = _source_range(tb)
    if position is None:
        return frame, None
    try:
        tree = ast.parse("".join(linecache.getlines(frame.f_code.co_filename)))
    except (SyntaxError, ValueError):
        return frame, None
    for node in ast.walk(tree):
        if isinstance(node, ast.expr) and ((node.lineno, node.col_offset), (node.end_lineno, node.end_col_offset)) == position:
            return frame, node
    return frame, None


def _code(node) -> str:
    import ast

    text = ast.unparse(node)
    return text if len(text) <= _EXPR_CHARS else text[: _EXPR_CHARS - 1] + "…"


_MISSING = object()


def _lookup(node, frame):
    """The value of a name, attribute or constant-key subscript expression, read without running user code.

    Attributes are read normally only on modules, classes and the skills namespace; on any
    other object statically, so a property or __getattr__ never runs. _MISSING when unsure.
    """
    import ast
    import builtins
    import inspect
    import types

    if isinstance(node, ast.Name):
        for scope in (frame.f_locals, frame.f_globals, vars(builtins)):
            if node.id in scope:
                return scope[node.id]
        return _MISSING
    if isinstance(node, ast.Attribute):
        base = _lookup(node.value, frame)
        if base is _MISSING:
            return _MISSING
        if isinstance(base, (types.ModuleType, type)) or type(base).__name__ == "_SkillsNamespace":
            return getattr(base, node.attr, _MISSING)
        try:
            found = inspect.getattr_static(base, node.attr)
        except AttributeError:
            return _MISSING
        if isinstance(found, (types.FunctionType, staticmethod, classmethod)):
            return found.__get__(base, type(base)) if not isinstance(found, staticmethod) else found.__func__
        return found if type(found).__module__ == "builtins" and not isinstance(found, (property, types.MemberDescriptorType, types.GetSetDescriptorType)) else _MISSING
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        base = _lookup(node.value, frame)
        if isinstance(base, dict) and type(base).__module__ in ("builtins", "dsh_kernel"):
            return dict.get(base, node.slice.value, _MISSING) if isinstance(node.slice.value, (str, int)) else _MISSING
        if isinstance(base, list) and type(base).__module__ in ("builtins", "dsh_kernel") and type(node.slice.value) is int:
            try:
                return list.__getitem__(base, node.slice.value)
            except IndexError:
                return _MISSING
    return _MISSING


def _keys(value) -> str:
    keys = list(dict.keys(value))
    shown = ", ".join(repr(k) for k in keys[:_KEYS_SHOWN])
    return shown + (f" (+{len(keys) - _KEYS_SHOWN} more)" if len(keys) > _KEYS_SHOWN else "")


def _close_key(key: str, keys) -> str | None:
    """The key the model probably meant: same letters ignoring case and _/-, a unique *Id for id, or a close spelling."""
    import difflib

    names = [k for k in keys if isinstance(k, str)]
    flat = re.sub(r"[_\-]", "", key).lower()
    same = [k for k in names if re.sub(r"[_\-]", "", k).lower() == flat]
    if len(same) == 1:
        return same[0]
    if key.lower() == "id":
        ids = [k for k in names if k.endswith("Id") or k.endswith("_id")]
        if len(ids) == 1:
            return ids[0]
    close = difflib.get_close_matches(key, names, n=1, cutoff=0.75)
    return close[0] if close else None


def _list_shape(value) -> str:
    count = list.__len__(value)
    first = list.__getitem__(value, 0) if count else None
    inner = f"; its items are dicts with keys {_keys(first)}" if isinstance(first, dict) and type(first).__module__ in ("builtins", "dsh_kernel") else ""
    return f"a list of {count} item{'s' if count != 1 else ''}{inner}"


def _cell_line(tb) -> str | None:
    """`<cell-N> line L: source` of the innermost cell frame in a traceback."""
    import linecache

    found = None
    for summary in traceback.extract_tb(tb):
        if summary.filename.startswith("<cell-"):
            found = summary
    if found is None:
        return None
    source = (linecache.getline(found.filename, found.lineno) or "").strip()
    return f"{found.filename} line {found.lineno}" + (f": `{source[:_EXPR_CHARS]}`" if source else "")


def _json_hint(exc) -> str | None:
    """Why json.loads failed, read from the error's own doc and pos (what the text looks like there)."""
    doc, pos, msg = getattr(exc, "doc", None), getattr(exc, "pos", None), getattr(exc, "msg", "")
    if not isinstance(doc, str) or not isinstance(pos, int):
        return None
    if not doc.strip():
        return "The text given to json.loads is empty. If it came from bash, the command printed nothing on stdout: check exitCode and stderr.\n"
    if msg == "Extra data":
        return (f"The text holds more than one JSON value: one ends at char {pos} and more follows ({doc[pos:pos + 40]!r}). "
                "For one JSON value per line parse each line; otherwise cut the text down to the value you want.\n")
    cut = ("The text stops in the middle of a JSON value (it is {} characters long), so it was cut off before it reached you. "
           "Get the complete output (write it to a file, or ask for less) instead of parsing a partial one.\n").format(len(doc))
    if msg.startswith("Unterminated"):
        return cut
    if pos <= len(doc) - len(doc.lstrip()):
        return (f"The text is not JSON from its first character: it starts {doc.lstrip()[:60]!r}. "
                "If it came from bash: when stdout.truncated is True, the collected output may be incomplete; "
                "check an explicitly reported stdout.spillPath or shared spillPaths for available files, without assuming a stream mapping. "
                "If stdout.truncated is None, completeness is unknown, not confirmed; "
                "and a CLI may print a message before or instead of JSON, so check exitCode and stderr.\n")
    if pos >= len(doc.rstrip()):
        return cut
    return f"The JSON breaks at char {pos}; the text there is {doc[max(0, pos - 30):pos + 30]!r}.\n"


def _early_hint(exc: BaseException, message: str) -> str | None:
    """Hints that need the exception alone, not the expression that raised it."""
    if type(exc).__name__ == "JSONDecodeError" and isinstance(exc, ValueError):
        return _json_hint(exc)
    if isinstance(exc, RuntimeError) and re.fullmatch(r"(?:coroutine|generator|async generator) raised StopIteration", message):
        # A cell is a coroutine: PEP 479 turns a top-level next() that found nothing into this RuntimeError, without the cell line.
        cause = exc.__cause__
        where = _cell_line(cause.__traceback__) if isinstance(cause, StopIteration) else None
        return (("A `next(...)` with no default found no item" + (f" ({where})" if where else ""))
                + "; inside a cell Python reports that StopIteration as this RuntimeError. "
                "Write `next(iterator, None)` and check for None.\n")
    if isinstance(exc, OSError) and message in ("could not get source code", "source code not available"):
        # Restored functions can remain callable after their cell source cache is gone.
        return ("inspect cannot find this function's source. A function restored from the snapshot after the kernel was replaced "
                "keeps working but not its source, because the cell that defined it belongs to the old kernel. "
                "`await repl.describe(\"name\")` gives its signature and where it was defined; to read or change the code, define it again.\n")
    return None


def _exception_hint(exc: BaseException) -> str | None:
    import ast

    message = str(exc)
    early = _early_hint(exc, message)
    if early is not None:
        return early
    if isinstance(exc, ImportError) and not isinstance(exc, ModuleNotFoundError) and exc.name == "skills":
        wanted = getattr(exc, "name_from", None) or (re.search(r"cannot import name '(\w+)'", message) or [None, None])[1]
        use = f"skills.{wanted}" if wanted else "skills.<name>"
        return f"`skills` is already loaded in every cell, so no import is needed: use `{use}` directly, with no import line.\n"
    frame, node = _site(exc)
    if frame is None:
        return None

    if isinstance(exc, TypeError) and "unhashable type: '_BashResult'" in message:
        import asyncio
        from dsh_kernel import _BashResult

        if frame.f_code is asyncio.gather.__code__ and any(type(v) is _BashResult for v in frame.f_locals.values()):
            return ("asyncio.gather hashes its inputs. A bash receipt is a dict for a command already started. "
                    "Collect one with `await receipt`, or a list with `[await receipt for receipt in receipts]`.\n")

    if isinstance(exc, TypeError) and re.fullmatch(r"'[\w.]+' object can't be awaited|object [\w.]+ can't be used in 'await' expression", message):
        kind = re.search(r"'?([\w.]+)'? (?:object )?can't", message).group(1)
        kind = "dict" if kind in ("_ToolResult", "_NestedResult") else kind
        if isinstance(node, ast.Await):
            inner = node.value
            if isinstance(inner, (ast.Attribute, ast.Subscript)) and isinstance(inner.value, ast.Call):
                return (f"`await {_code(inner)}` takes the {'attribute' if isinstance(inner, ast.Attribute) else 'item'} before awaiting the call; "
                        f"if `{_code(inner.value.func)}` is async, write `(await {_code(inner.value)}){_code(inner)[len(_code(inner.value)):]}`.\n")
            if isinstance(inner, ast.Call):
                return (f"`{_code(inner.func)}` is a plain (synchronous) function: it already returned a {kind}, "
                        "so remove the `await` in front of it. Before repeating a call that writes data, "
                        "check its receipt or destination for an existing entry.\n")
            return f"`{_code(inner)}` is already a {kind}, not something to wait for: remove the `await`.\n"
        return f"The value after `await` is a {kind}: the function that produced it is synchronous, so remove the `await`.\n"

    if re.search(r"'coroutine' object|of type 'coroutine'", message):
        target = node.value if isinstance(node, (ast.Subscript, ast.Attribute)) else None
        if isinstance(target, ast.Call):
            rest = _code(node)[len(_code(target)):]
            return f"`{_code(target)}` is async and was not awaited yet: write `(await {_code(target)}){rest}`.\n"
        return "This value is a coroutine that has not run: put `await` before the call that made it, in parentheses before indexing: `(await f(...))['key']`.\n"

    if (isinstance(exc, AttributeError) and exc.name == "splitlines" and type(exc.obj) is dict
            and isinstance(node, ast.Attribute) and _lookup(node.value, frame) is exc.obj):
        receiver = _code(node.value)
        fields = [key for key, field in exc.obj.items()
                  if type(key) is str and key in ("content", "text") and type(field) is str]
        if fields and not receiver.endswith("…"):
            choices = " or ".join(f"`{receiver}[{key!r}].splitlines()`" for key in fields)
            return f"To split the text in this dict into lines, use {choices}.\n"

    if isinstance(exc, AttributeError) and isinstance(getattr(exc, "obj", None), (str, list)) and type(exc.obj).__module__ in ("builtins", "dsh_kernel"):
        value, name = exc.obj, exc.name
        where = f"`{_code(node.value)}`" if isinstance(node, ast.Attribute) else "This value"
        if isinstance(value, str):
            json_like = value.lstrip()[:1] in ("{", "[")
            start = value[:60]
            return (f"{where} is text (a str of {len(value)} characters starting {start!r}), not a dict or object, so it has no `.{name}`"
                    + (": it looks like JSON, parse it first with json.loads(...).\n" if json_like else ".\n"))
        return f"{where} is {_list_shape(value)}, not a dict, so it has no `.{name}`: pick an item (`[0]`) or loop over it.\n"

    if isinstance(exc, TypeError) and isinstance(node, ast.Subscript):
        if message.startswith("string indices must be integers"):
            return f"`{_code(node.value)}` is text (a str), not a dict, so it has no keys: if it holds JSON, parse it first with json.loads(...).\n"
        if message.startswith("list indices must be integers"):
            value = _lookup(node.value, frame)
            shape = _list_shape(value) if isinstance(value, list) and type(value).__module__ in ("builtins", "dsh_kernel") else "a list"
            return f"`{_code(node.value)}` is {shape}, not a dict: pick an item by position or loop over it, then use the key on the item.\n"

    called = re.match(r"([\w.<>]+)\(\) (?:got an unexpected keyword argument|got multiple values for|takes |missing \d+ required)", message)
    if isinstance(exc, TypeError) and called and isinstance(node, ast.Call):
        import inspect

        function = _lookup(node.func, frame)
        if function is _MISSING or getattr(function, "__qualname__", None) != called.group(1):
            return None
        try:
            signature = inspect.signature(function)
        except (TypeError, ValueError):
            return None
        return f"`{_code(node.func)}` takes {getattr(function, '__name__', 'it')}{signature}: pass only these parameters.\n"

    if isinstance(exc, KeyError) and len(exc.args) == 1 and isinstance(exc.args[0], slice) and isinstance(node, ast.Subscript):
        # A slice KeyError hides the distinction between a structured result and its text field.
        value = _lookup(node.value, frame)
        if not isinstance(value, dict) or type(value).__module__ not in ("builtins", "dsh_kernel"):
            return None
        name = _code(node.value)
        items = dict.get(value, "items")
        first = list.__getitem__(items, 0) if isinstance(items, list) and items else None
        if isinstance(first, dict) and isinstance(dict.get(first, "instructions"), str):
            example = f"`{name}['items'][0]['instructions'][:N]`"
        else:
            keys = list(dict.keys(value))
            example = f"`{name}[{keys[0]!r}]`" if keys else f"`{name}[key]`"
        return (f"`{name}` is a dict, not text or a list, so it cannot be sliced; its keys are {_keys(value)}. "
                f"Take a value first ({example}), or slice the text form: `json.dumps({name}, ensure_ascii=False)[:N]`.\n")

    if isinstance(exc, KeyError) and len(exc.args) == 1 and isinstance(exc.args[0], str) and isinstance(node, ast.Subscript):
        value = _lookup(node.value, frame)
        if type(value) is not dict:
            return None
        key = exc.args[0]
        guess = _close_key(key, list(dict.keys(value)))
        return (f"`{_code(node.value)}` has no key {key!r}; its keys are {_keys(value)}"
                + (f". Did you mean {guess!r}?\n" if guess else ".\n"))
    return None
