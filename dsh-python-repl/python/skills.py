"""Vet and import the Python skills the host found into the `skills` namespace.

The host discovers them (src/skill-discovery.ts: SKILL.md frontmatter, Prime's
import-name rule) and passes the entries in; this module never rescans.

Deliberate limits, all from AGENTS.md:

- Only explicitly configured trusted roots are scanned. Never the whole
  workspace.
- Only a selected Python skill's declared dependencies may be prepared in the kernel venv.
- A skill that fails to import is reported and EXCLUDED; the others still load.
- Two skills claiming the same import name: NEITHER loads. No scan-order winner.
- Import failures are never swallowed silently.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.machinery
import importlib.util
import inspect
import keyword
import types
import sys
import traceback
from pathlib import Path
from typing import Any

from dsh_kernel import _Namespace, _page
from python_repl_core.skill_listing import SkillPage

#: Appended to lookups that name a skill the kernel never discovered. A DSH kernel
#: discovers project skills (.agents/skills) only when its session starts in that
#: project's workspace, so the recovery step is to start a fresh session there —
#: switching cwd inside a running kernel does not rediscover anything.
_SKILL_RECOVERY_HINT = (
    "Call `await skills.list()` to see the names this kernel discovered. "
    "If you expected a project skill, start a new DSH session in the project directory."
)

#: Static markers that a module wants Prime's host, which this deployment has
#: no intention of providing. Detection is a diagnostic, never a security gate:
#: a dynamic import inside a function body will only surface when it runs.
_PRIME_IMPORT_MARKERS = (
    "from rlm import",
    "import rlm",
    "from rlm.",
)


def _static_prime_dependency(package_dir: Path) -> str | None:
    """Report the first obvious Prime-host import, with its location."""
    for py in sorted(package_dir.rglob("*.py")):
        try:
            text = py.read_text(encoding="utf-8")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            for marker in _PRIME_IMPORT_MARKERS:
                if stripped.startswith(marker):
                    return f"{py}:{lineno}: {stripped}"
    return None


class _CallableSkill:
    """Wraps a skill module so `await skills.name(...)` works.

    Prime's convention: a module exposing `run` is itself callable, the call
    is awaited, and an awaitable result is awaited too, so a sync `run` works
    the same way. Attribute access still reaches the real module.
    """

    __slots__ = ("_module", "_name")

    def __init__(self, module: Any, name: str) -> None:
        self._module = module
        self._name = name

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        run = getattr(self._module, "run", None)
        if not callable(run):
            raise TypeError(
                f"skill {self._name!r} is not callable: it defines no run(); "
                f"call one of its functions directly, e.g. skills.{self._name}.some_function(...)"
            )
        result = run(*args, **kwargs)
        return await result if inspect.isawaitable(result) else result

    def __getattr__(self, attribute: str) -> Any:
        return getattr(self._module, attribute)

    def __dir__(self) -> list:
        return dir(self._module)

    def __repr__(self) -> str:
        return f"<skill {self._name!r}>"

    def __reduce__(self):
        # Snapshots keep `reader = skills.demo_reader` as a name, not the module's state (python/snapshot_refs.py).
        import snapshot_refs

        return (snapshot_refs.skill, (self._name,))


def _callable_module(module: Any, name: str) -> Any:
    """Expose a skill as callable when it follows the `run` convention."""
    if callable(getattr(module, "run", None)):
        return _CallableSkill(module, name)
    return module


def _candidate(entry: dict[str, Any]) -> dict[str, Any]:
    if entry.get("document_error"):
        return {**entry, "status": "unavailable", "reason": entry["document_error"]}
    if entry.get("instructions_file") not in {"SKILL.md", "PYSKILL.md"}:
        return {**entry, "status": "unavailable", "reason": "host did not select a valid skill instruction document"}
    # Older discovery entries carry the host-selected import name and document but omit status.
    status = entry.get("status", "discovered" if entry.get("import_name") else "docs-only")
    if status == "discovered" and entry.get("import_name") and not entry.get("reason"):
        return {**entry, "status": "candidate"}
    if status == "docs-only":
        return {**entry, "status": "docs-only",
                "reason": entry.get("reason") or "no Python package under src/; this skill is instructions only"}
    return {**entry, "status": "unavailable", "reason": entry.get("reason") or "no selected Python skill source"}


def _source_error(record: dict[str, Any]) -> str | None:
    """Check the selected package without importing it or making an ineligible source importable."""
    name = record["import_name"]
    if not name.isidentifier():
        return f"{name!r} is not a valid Python module name"
    src = Path(record["src"])
    package = src / name
    expected = package / "__init__.py"
    if not expected.is_file() or not expected.resolve().is_relative_to(src):
        return f"no Python package at the selected source {expected}"
    prime_dep = _static_prime_dependency(package)
    if prime_dep is not None:
        return (f"depends on Prime's own host runtime ({prime_dep}); this deployment provides DSH "
                "capabilities through `from dsh_kernel import tools` instead")

    if name in sys.modules:
        origin = getattr(sys.modules[name], "__file__", None)
        if origin and Path(origin).resolve() == expected.resolve():
            return None
        return (f"import name {name!r} is already taken by another module ({origin or 'a built-in'}); "
                "rename the skill package so it cannot shadow or be shadowed by it")

    # Simulate appending src, the source order used by the actual import. A sibling or site package wins.
    spec = importlib.util.find_spec(name)
    if spec is None or (spec.origin is None and spec.submodule_search_locations is not None):
        spec = importlib.machinery.PathFinder.find_spec(name, [*sys.path, str(src)])
    origin = spec.origin if spec and spec.has_location else None
    if origin and Path(origin).resolve() == expected.resolve():
        return None
    return (f"{name!r} resolved to {origin or 'no source file'}, which is outside the skill directory "
            f"{package}; refusing to bind an unrelated module")


def _bind_skill(record: dict[str, Any], namespace: Any) -> str | None:
    """Bind only the selected module, including if its dependencies changed import resolution."""
    reason = _source_error(record)
    if reason:
        return reason
    name, src = record["import_name"], record["src"]
    if src not in sys.path:
        sys.path.append(src)
    module = importlib.import_module(name)
    origin = getattr(module, "__file__", None)
    if not origin or Path(origin).resolve() != (Path(src) / name / "__init__.py").resolve():
        return f"{name!r} resolved to {origin or 'no source file'} outside the selected skill package"
    bound = _callable_module(module, name)
    record["entry"] = "run" if isinstance(bound, _CallableSkill) else None
    namespace._put(name, bound)
    return None


def _import_record(record: dict[str, Any], namespace: Any, *, retry: bool = False) -> BaseException | None:
    try:
        reason = _bind_skill(record, namespace)
    except BaseException as exc:  # Startup isolates module failures. A cancelled retry leaves its prior result intact.
        if isinstance(exc, asyncio.CancelledError) or (retry and not isinstance(exc, Exception)):
            raise
        record.update(status="unavailable", reason=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=5))
        if isinstance(exc, Exception):
            record["retryable"] = True
        return exc
    record.pop("traceback", None)
    if retry:
        record["retryable"] = False
    if reason is not None:
        record.update(status="unavailable", reason=reason)
        return ImportError(reason)
    record.pop("reason", None)
    record["status"] = "available"
    return None


def _load_report(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "loaded": sorted(r["import_name"] for r in records if r["status"] == "available"),
        "skills": records,
        "failed": [r for r in records if r["status"] == "unavailable"],
    }


def _failure(reason: str) -> dict[str, Any]:
    return {"status": "failed", "changed": [], "stale": [], "reason": reason}


async def _prepare_record(record: dict[str, Any]) -> dict[str, Any]:
    """Validate the source first. Only a selected Python skill can request packages."""
    try:
        record.pop("restart_required", None)
        reason = _source_error(record)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
    if reason:
        record.update(status="unavailable", reason=reason)
        if "retryable" in record:
            record["retryable"] = False
        return _failure(reason)

    try:
        directory = Path(record["src"]).parent
        # Preserve manifest-free skills even in legacy kernels without the PEP 508 parser.
        try:
            (directory / "pyproject.toml").lstat()
        except FileNotFoundError:
            return {"status": "ready", "changed": [], "stale": []}
        from python_repl_core.skill_dependencies import prepare_skill_dependencies

        result = await prepare_skill_dependencies(directory, environment=sys.prefix)
    except Exception as exc:
        result = _failure(f"{type(exc).__name__}: {exc}")
    if result["status"] != "ready":
        if result["status"] == "restart_required":
            record["restart_required"] = True
            result = {**result, "next_step": "Call await repl.restart() and use the skill in the next cell."}
        record.update(status="unavailable", retryable=True,
                      reason=" ".join(filter(None, (result["reason"], result.get("next_step")))))
    return result


async def prepare(entries: list[dict[str, Any]], disabled: list[str] | tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Select sources and prepare their declarations without executing skill code."""
    candidates = [_candidate(entry) for entry in entries if entry["skill"] not in disabled]
    candidates.extend(
        {"skill": name, "import_name": None, "status": "disabled", "reason": "turned off in the skill exposure settings"}
        for name in disabled
    )
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in candidates:
        if record["status"] == "candidate":
            for label, name in (("skill name", record["skill"]), ("import name", record["import_name"])):
                groups.setdefault((label, name), []).append(record)
    for (label, name), group in groups.items():
        if len(group) > 1:
            where = ", ".join(str(r.get("path") or "unknown source") for r in group)
            for record in group:
                record.update(status="unavailable", reason=(f"ambiguous {label} {name!r} is claimed by {len(group)} skills "
                              f"({where}); none is loaded — resolve the collision explicitly"))

    for record in candidates:
        if record["status"] != "candidate":
            continue
        try:
            directory = Path(record.get("path")).resolve(strict=True)
            src = Path(record.get("src")).resolve(strict=True)
            if src != directory / "src":
                raise ValueError(f"{src} is not the src directory of the selected skill {directory}")
            record["src"] = str(src)
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            record.update(status="unavailable", reason=f"Invalid skill source: {exc}")
            continue
        await _prepare_record(record)
    return candidates


def bind_prepared(records: list[dict[str, Any]], namespace: Any) -> dict[str, Any]:
    for record in records:
        if record["status"] == "candidate":
            _import_record(record, namespace)
    report = _load_report(records)
    if isinstance(namespace, _SkillsNamespace):
        namespace._report = report
    return report


def load(entries: list[dict[str, Any]], namespace: Any, disabled: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """Synchronous entry for callers outside the running kernel's event loop."""
    return bind_prepared(asyncio.run(prepare(entries, disabled)), namespace)


def _instructions(record: dict[str, Any]) -> str | None:
    """Read the host-selected document lazily; never switch variants after a read failure."""
    path = record.get("path")
    if not path:
        return None
    if record.get("document_error"):
        raise RuntimeError(record["document_error"])
    file = record.get("instructions_file")
    if file not in {"SKILL.md", "PYSKILL.md"}:
        raise ValueError("host did not select a valid skill instruction document")
    try:
        return (Path(path) / file).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as err:
        raise RuntimeError(f"{file} unreadable: {err}") from err


def _access(name: str) -> str:
    if name.isidentifier() and not keyword.iskeyword(name) and not name.startswith("_") and name not in {"list", "describe", "retry", "ensure"}:
        return f"skills.{name}"
    return f"skills[{name!r}]"


def _function_details(value: Any, access: str) -> dict[str, Any]:
    """Inspect only real Python functions, without user signature hooks/repr.

    A clean function copy removes __signature__, __wrapped__ and annotations;
    opaque defaults are shown as Ellipsis rather than evaluated for display.
    """
    if type(value) is not types.FunctionType:
        return {"signature": None, "description": None}
    import inspect

    def safe_default(default):
        return default if any(type(default) is cls for cls in (str, int, float, complex, bool, type(None))) else Ellipsis

    clean = types.FunctionType(value.__code__, {}, value.__name__,
                               tuple(safe_default(v) for v in value.__defaults__) if value.__defaults__ else None,
                               value.__closure__)
    clean.__kwdefaults__ = {k: safe_default(v) for k, v in (value.__kwdefaults__ or {}).items()}
    return {
        "signature": access + str(inspect.signature(clean)),
        "description": value.__doc__ if type(value.__doc__) is str else None,
        "async": bool(value.__code__.co_flags & inspect.CO_COROUTINE),
        "signature_note": "Annotations omitted; opaque defaults shown as Ellipsis.",
    }


class _SkillsNamespace(_Namespace):
    """Local metadata for skills already considered by the startup loader.

    Never scans, imports or calls a skill during discovery queries. This is not
    the host's text-skill registry (use tools.skill for that registry).
    """

    def __init__(self, renames=None, *, on_retry=None):
        super().__init__("skills")
        self._report = None
        self._on_retry = on_retry
        self._locks = {}
        self._hidden_bindings = {}
        self._renames = {key.lower(): value for key, value in (renames or {}).items()}

    def _records(self):
        return self._report["skills"] if self._report is not None else []

    def _named_records(self, target, *, for_retry=False):
        records = self._records()
        if for_retry:
            # A document can share a module's name, but contributes no Python import to retry.
            matches = [r for r in records if r.get("import_name") and r["import_name"] == target]
        else:
            matches = [r for r in records if (r.get("import_name") or r["skill"]) == target]
        return matches or [r for r in records if r["skill"] == target]

    def __dir__(self):
        return sorted({*super().__dir__(), "retry", "ensure"})

    def _select(self, target: str, *, retry: bool):
        if type(target) is not str:
            raise TypeError("target must be a skill name")
        if retry:
            matches = self._named_records(target, for_retry=True)
        else:
            matches = [r for r in self._records() if target in (r["skill"], r.get("import_name"))]
        if len(matches) != 1:
            if matches:
                raise KeyError(f"Ambiguous skill {target!r}")
            raise KeyError(f"Unknown skill {target!r}. {_SKILL_RECOVERY_HINT}")
        return matches[0]

    async def ensure(self, target: str) -> dict[str, Any]:
        """Prepare one selected skill without calling it. Only status='ready' permits use in this kernel."""
        try:
            record = self._select(target, retry=False)
        except KeyError as exc:
            return {"import_name": None, **_failure(exc.args[0])}
        name = record.get("import_name")
        async with self._locks.setdefault(name, asyncio.Lock()):
            if record["status"] != "available" and not record.get("retryable"):
                return {"import_name": name, **_failure(record.get("reason", record["status"]))}
            result, _ = await self._refresh(record)
            return {"import_name": name, **result}

    async def retry(self, target: str) -> dict[str, str]:
        """Retry a failed Python import using the trusted source selected for this kernel."""
        record = self._select(target, retry=True)
        name = record.get("import_name")
        async with self._locks.setdefault(name, asyncio.Lock()):
            if record["status"] == "available":
                return {"import_name": name, "status": "already_loaded"}
            if not record.get("retryable"):
                raise ValueError(f"Cannot retry {target!r}: {record.get('reason', record['status'])}")
            result, error = await self._refresh(record)
            if error is not None:
                raise error
            if result["status"] != "ready":
                raise ImportError(record["reason"])
            return {"import_name": name, "status": "loaded"}

    async def _refresh(self, record):
        name = record["import_name"]
        importlib.invalidate_caches()
        # A cancelled install or import must leave the last confirmed report and binding intact.
        updated = record.copy()
        result = await _prepare_record(updated)
        error = None
        if result["status"] != "ready":
            updated.pop("traceback", None)
            if name in self._members:
                self._hidden_bindings[name] = self._members.pop(name)
        elif name in self._members:
            return result, None
        elif name in self._hidden_bindings:
            self._put(name, self._hidden_bindings.pop(name))
            updated.update(status="available", retryable=False)
            updated.pop("reason", None)
        else:
            error = _import_record(updated, self, retry=True)
            if error is not None:
                result = {**result, "status": "failed", "reason": updated["reason"]}
        updated.setdefault("retryable", False)
        record.clear()
        record.update(updated)
        self._report = _load_report(self._records())
        if self._on_retry is not None:
            self._on_retry(record.copy())
        return result, error

    def __getattr__(self, name):
        try:
            return super().__getattr__(name)
        except AttributeError:
            # Like Prime's import-failure placeholder: say why, at the point of use.
            for record in self._records():
                if record.get("import_name") == name and record.get("reason"):
                    raise AttributeError(f"skill {name!r} is not available: {record['reason']}") from None
                # Text-only skills are listed in skills.list(), but are not
                # Python modules; point at the host skill tool instead.
                if record.get("status") == "docs-only" and record["skill"].replace("-", "_") == name:
                    raise AttributeError(
                        f"skill {name!r} is a text skill, not a Python module; "
                        f"use await tools.skill({{'name': {record['skill']!r}}})"
                    ) from None
            if name.startswith("__"):
                raise
            raise AttributeError(_missing_skill(name, sorted(self._members), self._renames)) from None

    def _item(self, record):
        name = record.get("import_name") or record["skill"]
        available = record["status"] == "available" and name in self._members
        status = record["status"] if record["status"] != "available" or available else "unavailable"
        return {
            "id": name, "name": record["skill"], "skill_name": record["skill"],
            "summary": record.get("description", "").split("\n")[0][:160],
            "status": status, "retryable": record.get("retryable", False),
            "instructions_file": record.get("instructions_file"),
            "reason": "loaded skill binding is missing" if record["status"] == "available" and not available else record.get("reason"),
            "access": _access(name) if available else None,
        }

    async def list(self, query=None, *, limit=20, cursor=None):
        if query is not None and type(query) is not str:
            raise TypeError("query must be a string or None")
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        query = (query or "").strip().lower()
        items = sorted((self._item(r) for r in self._records()), key=lambda r: (r["id"], r["name"]))
        items = [item for item in items if query in (item["id"] + " " + item["name"] + " " + item["summary"]).lower()]
        page, next_cursor = _page(items, limit, cursor, "skills.list")
        state = "ready" if self._report is not None else "not-initialized"
        return SkillPage({
            "items": page, "total": len(items), "next_cursor": next_cursor,
            "status": state,
            "reason": ("Python skills have not been initialized." if state == "not-initialized" else
                       "No Python skills found in the configured skillRoots." if not self._records() else None),
            "note": "Python instructions prefer PYSKILL.md; SKILL.md is selected only when it is absent. Other host text skills use tools.skill.",
        })

    async def describe(self, targets):
        if type(targets) is str:
            targets = [targets]
        if type(targets) is not list or any(type(t) is not str for t in targets):
            raise TypeError("targets must be a string or list of strings")
        catalog = self._records()
        items = []
        for target in targets:
            # Exact ids (including dotted document names) win over a formal name.
            # Only an unmatched target can refer to a single public module member.
            records = self._named_records(target)
            member = None
            if not records and target.count(".") == 1:
                name, member = target.split(".")
                if member.isidentifier() and not keyword.iskeyword(member) and not member.startswith("_"):
                    records = [r for r in catalog if r.get("import_name") == name]
            if len(records) != 1:
                if records:
                    reason = "; ".join(r.get("reason", "ambiguous skill id") for r in records)
                else:
                    reason = "no unique loaded skill or public member matches this target"
                    if target and "." not in target:
                        reason += f". {_SKILL_RECOVERY_HINT}"
                items.append({"id": target, "status": "unavailable" if records else "unknown", "reason": reason})
                continue
            record = records[0]
            item = self._item(record)
            item.update(id=target, description=record.get("description", ""),
                        parameters=None, returns=None)
            if member is None:
                item["instructions"] = _instructions(record)
                if record.get("path"):
                    # Without this a model resolves references/… against a skillRoot it saw elsewhere.
                    item["directory"] = record["path"]
                    item["links"] = "Relative links in instructions (references/…, src/…) resolve against directory."
            if item["status"] == "available":
                value = self._members[record["import_name"]]
                if type(value) is _CallableSkill:
                    value = object.__getattribute__(value, "_module")
                module = types.ModuleType.__getattribute__(value, "__dict__") if type(value) is types.ModuleType else {}
                if member is not None:
                    if member not in module:
                        item.update(status="unknown", access=None, reason="no such public module member")
                    else:
                        item["access"] += "." + member
                        item.update(_function_details(module[member], item["access"]))
                else:
                    item["members"] = sorted(k for k in module if type(k) is str and not k.startswith("_"))
                    item.update({k: v for k, v in _function_details(module.get("run"), item["access"]).items() if k != "description"})
            elif member is not None:
                item["access"] = None
            if "instructions" in item:
                # The guide is long and models print `str(result)[:N]`; keep directory and members
                # ahead of it so a cut print still shows where references/… live.
                item["instructions"] = item.pop("instructions")
            items.append(item)
        return {"items": items}


def missing_resource_hint(path: str, *, grep_workdir: str | None = None) -> str | None:
    """Resolve only the skill directory from this session's catalog, without probing either path."""
    from dsh_kernel import skills

    missing = Path(path)
    guessed = next((parent for parent in missing.parents if parent.parent.name == "skills"), None)
    if guessed is None:
        return None
    check = "Check the skill's base directory and relative reference in its instructions."
    if ".." in missing.parts or not isinstance(skills, _SkillsNamespace):
        return check
    matches = [record for record in skills._records() if record["skill"] == guessed.name]
    if len(matches) != 1:
        return check
    record = matches[0]
    if record["status"] not in {"available", "docs-only"} or not record.get("path"):
        return check
    directory = Path(record["path"])
    if Path(grep_workdir or ".") / guessed == directory:
        return f"This path already uses the discovered directory for {guessed.name!r}. Check the relative reference in its instructions."
    candidate = directory / missing.relative_to(guessed)
    location = f"The discovered directory for {guessed.name!r} is {directory}."
    if grep_workdir is not None:
        return f"{location} Retry the same grep with `path={str(candidate)!r}`."
    return f"{location} Try `await read({str(candidate)!r})`."


def _missing_skill(name: str, available: list[str], renames=None) -> str:
    """Say which skill was probably meant: a retired name's successor, or a close spelling."""
    import difflib

    guess = (renames or {}).get(name.lower())
    if guess not in available:
        close = difflib.get_close_matches(name, available, n=1, cutoff=0.6)
        guess = close[0] if close else None
    listed = ", ".join(available[:20]) + (" …" if len(available) > 20 else "")
    message = f"no skill named {name!r}"
    message += f"; did you mean skills.{guess}?" if guess is not None else "."
    if listed:
        message += f" Available: {listed}."
    return f"{message} {_SKILL_RECOVERY_HINT}"
