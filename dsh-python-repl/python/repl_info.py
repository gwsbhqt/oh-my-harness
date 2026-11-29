"""`repl`: read-only awareness of the live kernel.

Answers "what is actually bound right now", which the capability catalog
cannot: the catalog lists what the HOST offers, while this reads real Python
globals — including the user's own variables and any name they shadowed.

Safety rules (CAPABILITY-DISCOVERY §11.3), enforced here rather than left to
good intentions:

- Never call a user `__repr__`, `__str__`, `__len__`, property or `__getattr__`
  just to build a listing. Introspection must not run user code or trigger
  side effects.
- Only well-known builtin containers get a size; anything else reports its type
  and stops.
- `describe` accepts an exact top-level name, never an expression to evaluate.
"""

from __future__ import annotations

from pathlib import Path
import sys
import types
from typing import Any

import dsh_kernel as _bridge
import prelude as _prelude

_CORE_SRC = Path(__file__).resolve().parents[2] / "python-repl-core" / "src"
if _CORE_SRC.is_dir() and str(_CORE_SRC) not in sys.path:
    sys.path.insert(0, str(_CORE_SRC))

from python_repl_core.introspect import (  # noqa: E402
    DISPLAY_BUDGET_CHARS,
    SAFE_SCALAR_EXACT as _SAFE_SCALAR_EXACT,
    SAFE_SIZED_EXACT as _SAFE_SIZED_EXACT,
    format_signature as _format_signature,
    measure_size as _measure_size,
    safe_type_name as _safe_type_name,
)


def _actual_instance(value: Any, *classes: type) -> bool:
    """Compare real MRO identities without a user-controlled __class__ hook."""
    mro = type.__dict__["__mro__"].__get__(type(value))
    return any(base is target for base in mro for target in classes)


def _is_bridge_value(value: Any) -> bool:
    """Whether a bridge-owned name still holds something the bridge installed.

    Resolved against the bridge's real classes (and their subclasses, so a new
    container type like the MCP root is covered automatically) rather than a
    hand-maintained list of type names — that list was a standing source of
    false "you shadowed a system name" warnings every time a class was added.
    `ToolCallError` is bound to a class, which is why `isinstance(value, type)`
    counts.
    """
    if _actual_instance(value, type):
        return True
    try:
        import dsh_kernel as _bridge
    except ImportError:
        return False
    import bootstrap as _bootstrap

    return _actual_instance(value, _bridge._Namespace, _bridge._ToolProxy, _bootstrap._Repl)


def _origin(name: str, value: Any) -> str:
    if name in _bridge_names():
        return "system"
    if _prelude.is_preloaded(name, value):
        return "preloaded"
    if _actual_instance(value, types.ModuleType):
        return "import"
    if name.startswith("_"):
        return "internal"
    return "user"


def _kind(value: Any) -> str:
    if _is_bridge_value(value) and not _actual_instance(value, type):
        return "system"
    if _actual_instance(value, types.ModuleType):
        return "module"
    if _actual_instance(value, types.FunctionType, types.MethodType, types.BuiltinFunctionType):
        return "function"
    if _actual_instance(value, type):
        return "class"
    return "data"


def _summary(value: Any) -> str:
    """A cheap description that NEVER runs user code.

    Exact-type checks only. A `class Sneaky(list)` with a logging `__len__`
    must yield just its type name, not a length obtained by calling it.
    """
    cls = type(value)
    type_name = _safe_type_name(value)
    if any(cls is candidate for candidate in _SAFE_SIZED_EXACT):
        return f"{type_name}, len={len(value)}"
    if any(cls is candidate for candidate in _SAFE_SCALAR_EXACT):
        if cls is int and value.bit_length() > 4096:
            return type_name
        return f"{type_name}={value!r}"
    # Anything else — including a subclass of a builtin — gets its type only.
    return type_name


def _user_namespace() -> dict[str, Any]:
    return sys.modules["__main__"].__dict__


def _cwd_matches_workspace() -> bool | None:
    """Whether the kernel's cwd is the workspace the host told us about.

    Returns None when the host did not say — never a guess.
    """
    import os

    declared = os.environ.get("DSH_PYTHON_REPL_WORKSPACE")
    if not declared:
        return None
    try:
        return os.path.realpath(os.getcwd()) == os.path.realpath(declared)
    except OSError:
        return None


def info(epoch: int = 0, python_version: str | None = None) -> dict[str, Any]:
    """Kernel state: generation, interpreter, and how many names of each origin."""
    ns = _user_namespace()
    counts: dict[str, int] = {}
    for name, value in ns.items():
        if name.startswith("__") and name.endswith("__"):
            continue
        counts[_origin(name, value)] = counts.get(_origin(name, value), 0) + 1
    return {
        "epoch": epoch,
        "python": python_version or ".".join(str(p) for p in sys.version_info[:3]),
        "executable": sys.executable,
        "cwd": __import__("os").getcwd(),
        # Say outright whether a relative path here means the same thing it
        # means to `bash` and the file tools. They are aligned by default, but
        # a caller that overrides the working directory — or a fallback when no
        # session cwd is known — can separate them, and silently disagreeing
        # about where `open("out.csv")` lands is a nasty way to find out.
        "cwd_matches_workspace": _cwd_matches_workspace(),
        "bindings": counts,
        # The venv `repl.install` puts packages into; None when the kernel runs outside one.
        "packages": None if sys.prefix == sys.base_prefix else sys.prefix,
        # Reporting "idle" from inside a running cell would be a lie.
        "state": "running-this-cell",
    }


def list_names(
    query: str | None = None,
    kind: str | None = None,
    origin: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """List real top-level bindings, filtered and paged.

    Preloaded standard-library names are left out of an unfiltered listing:
    they are in every kernel and would bury the user's own names. A query or
    `origin="preloaded"` still finds them.
    """
    from dsh_kernel import _page

    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be an exact int between 1 and 500")
    for label, value in (("query", query), ("kind", kind), ("origin", origin)):
        if value is not None and type(value) is not str:
            raise TypeError(f"{label} must be a string or None")
    matched = []
    for name, value in sorted(_user_namespace().copy().items()):
        if name.startswith("__") and name.endswith("__"):
            continue
        if query is not None and query.lower() not in name.lower():
            continue
        item_origin = _origin(name, value)
        if origin is not None and item_origin != origin:
            continue
        if origin is None and query is None and (item_origin == "preloaded" or name == "_"):
            continue
        item_kind = _kind(value)
        if kind is not None and item_kind != kind:
            continue
        matched.append((name, value, item_kind, item_origin))
    page, next_cursor = _page(matched, limit, cursor, "repl.list")
    return {
        "items": [{"name": name, "kind": item_kind, "origin": item_origin, "summary": _summary(value)}
                  for name, value, item_kind, item_origin in page],
        "total": len(matched),
        "next_cursor": next_cursor,
    }


def _public_methods(value: Any) -> list[dict[str, Any]]:
    """List the public methods on system helper objects and their first docstring line."""
    import inspect

    cls = type(value)
    if cls.__module__ not in ("bootstrap", "dsh_kernel"):
        return []
    methods: list[dict[str, Any]] = []
    for name, member in inspect.getmembers(cls, predicate=inspect.isfunction):
        if name.startswith("_"):
            continue
        try:
            signature = inspect.signature(member)
            parameters = list(signature.parameters.values())[1:]
            rendered = str(signature.replace(parameters=parameters))
        except (TypeError, ValueError):
            rendered = "(...)"
        doc = (inspect.getdoc(member) or "").splitlines()[0] if inspect.getdoc(member) else ""
        methods.append({"name": name, "signature": f"{name}{rendered}", "doc": doc})
    return sorted(methods, key=lambda item: item["name"])


def describe(name: str) -> dict[str, Any]:
    """Explain what ONE exact top-level name is currently bound to.

    Not an evaluator: `name` must be a binding, not an expression. Business
    contracts (what a tool does) belong to the capability catalog; this only
    answers "what is this name now".
    """
    ns = _user_namespace()
    if name not in ns:
        return {"name": name, "status": "unbound", "reason": "no such top-level name"}
    value = ns[name]
    record: dict[str, Any] = {
        "name": name,
        "status": "bound",
        "kind": _kind(value),
        "origin": _origin(name, value),
        "summary": _summary(value),
    }
    if type(value) is types.ModuleType:
        # Read __dict__ directly: dir() honours a module-level __dir__, and
        # getattr() can fire a module __getattr__ (PEP 562) — both user code.
        module_dict = getattr(value, "__dict__", {})
        record["module"] = module_dict.get("__name__")
        record["file"] = module_dict.get("__file__")
        record["members"] = sorted(k for k in module_dict if not k.startswith("_"))[:40]
    elif type(value).__module__ in ("bootstrap", "dsh_kernel"):
        methods = _public_methods(value)
        if methods:
            record["methods"] = methods
    elif type(value) in (types.FunctionType, types.MethodType):
        import inspect

        record["signature"] = _format_signature(name, value, default_mode="type")
        record["doc"] = (inspect.getdoc(value) or "").split("\n\n")[0] or None
        code = getattr(value, "__code__", None)
        if code is not None:
            record["defined_at"] = f"{code.co_filename}:{code.co_firstlineno}"
    if name in _bridge_names():
        originals = _installed_originals()
        record["shadowed"] = name in originals and value is not originals[name]
        if record["shadowed"]:
            advice = (
                'restore repl first: import bootstrap as _b; repl = _b._ORIGINAL_BINDINGS["repl"]'
                if ns.get("repl") is not originals.get("repl")
                else f"call await repl.restore_binding({name!r}) to put the original back"
            )
            record["reason"] = (
                f"{name!r} is a system binding but currently holds a {type(value).__name__}; {advice}"
            )
    return record


class _HelperView(dict):
    """`repl.helpers()` result: an ordinary dict that displays as a short list."""

    _MAX_ITEMS = 20
    _MAX_LINE_CHARS = 240

    def __init__(self, *, items: list[dict[str, Any]], total: int, _query: str = "") -> None:
        super().__init__(items=items, total=total)
        self._query = _query

    def __repr__(self) -> str:
        items = self["items"]
        if not items:
            if self._query:
                return f"── helpers · 0 matching {self._query!r} (view of a dict) ──"
            return "── helpers · none yet — define a function the second time you write the same code ──"
        lines = [f"── helpers · {len(items)} (view of a dict) ──"]
        for item in items[: self._MAX_ITEMS]:
            doc = " ".join((item["doc"] or "(no docstring — add one line saying what it returns)").splitlines())
            line = f"{item['signature'] or item['name']}  — {doc}"
            lines.append(line if len(line) <= self._MAX_LINE_CHARS else line[: self._MAX_LINE_CHARS - 1] + "…")
        if len(items) > self._MAX_ITEMS:
            lines.append(f"… +{len(items) - self._MAX_ITEMS} more; filter with await repl.helpers('name')")
        return "\n".join(lines)

    __str__ = __repr__


def helpers(query: str = "") -> dict[str, Any]:
    """The user's own top-level functions and classes, for finding what to reuse.

    Pass `query` to filter by name (case-insensitive substring; start with `_`
    to include private helpers). Signatures are rendered by `describe`, which
    never repr()s default values or evaluates deferred Python 3.14 annotations.
    """
    if query is None:
        query = ""
    elif type(query) is not str:
        raise TypeError("query must be a string")
    include_private = query.startswith("_")
    needle = query.lower()
    ns = _user_namespace()
    items = []
    for name in sorted(ns):
        if name.startswith("__") or needle not in name.lower():
            continue
        value = ns[name]
        origin = _origin(name, value)
        if origin != "user" and not (include_private and origin == "internal"):
            continue
        if _kind(value) not in ("function", "class"):
            continue
        record = describe(name)
        doc = record.get("doc")
        if doc is None and isinstance(value, type):
            import inspect

            doc = (inspect.getdoc(value) or "").split("\n\n")[0] or None
        items.append({"name": name, "kind": record["kind"], "signature": record.get("signature"), "doc": doc})
    return _HelperView(items=items, total=len(items), _query=query)


def shadowed_bindings(originals: dict | None = None) -> list[str]:
    """System names that no longer hold what the bridge installed.

    Compares by OBJECT IDENTITY against the recorded originals, not by type:
    `tools = int` passed a type-based check (a class is "bridge-like"), and a
    deleted name was skipped entirely because the loop `continue`d on absence.
    Both are now reported.

    Only names the bridge actually installed are considered, so a deployment
    that never granted `glob` does not report it as missing.
    """
    ns = _user_namespace()
    if originals is None:
        originals = _installed_originals()
    bad: list[str] = []
    for name in sorted(originals):
        if name not in ns:
            bad.append(name)  # deleted
            continue
        if ns[name] is not originals[name]:
            bad.append(name)  # replaced
    return bad


def _installed_originals() -> dict:
    """The bridge's recorded originals, or {} before bootstrap ran."""
    try:
        import bootstrap as _b

        return _b._ORIGINAL_BINDINGS
    except Exception:  # noqa: BLE001 - awareness must never break a cell
        return {}


def _bridge_names() -> set:
    """Names the bridge owns, as bootstrap recorded them; empty before it ran."""
    try:
        import bootstrap as _b

        return _b._BRIDGE_NAMES
    except Exception:  # noqa: BLE001 - awareness must never break a cell
        return set()


def restore_binding(name: str, originals: dict[str, Any]) -> dict[str, Any]:
    """Explicitly put a bridge-managed name back.

    Only restores names the bridge owns, only on request, and never touches
    user data. Not a reload, not a restart, not a snapshot rollback.
    """
    if name not in _bridge_names():
        return {"name": name, "restored": False, "reason": "not a bridge-managed binding"}
    if name not in originals:
        return {"name": name, "restored": False, "reason": "no original recorded for this kernel"}
    ns = _user_namespace()
    before = _summary(ns[name]) if name in ns else "unbound"
    ns[name] = originals[name]
    return {"name": name, "restored": True, "before": before, "after": _summary(ns[name])}


# Tool dispatch supplies the direct views. Collected jobs and REPL methods return further dict views.
_RESULT_DICT_TYPES = (
    *dict.fromkeys(_bridge._VIEWS.values()), *_bridge._NESTED_DICT_TYPES,
    _bridge._BashJobResult, _bridge._PreviewResult, _HelperView,
)
_RESULT_LIST_TYPES = (_bridge._NestedList,)
_GREP_LIST_VIEW = (_bridge._GrepMatches, _bridge._GrepMatches._incomplete)


def display_size(value: Any, budget: int = DISPLAY_BUDGET_CHARS) -> dict[str, Any]:
    """Measure builtin reprs and the stored field or item count of exact DSH result types."""
    return _measure_size(
        value, budget,
        list_view=_GREP_LIST_VIEW, list_types=_RESULT_LIST_TYPES, dict_types=_RESULT_DICT_TYPES,
        _repr=globals().get("repr", repr),
    )
