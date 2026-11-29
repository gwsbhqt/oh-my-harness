"""Shared safe kernel introspection: bounded display sizing and Python 3.14-safe signatures."""

from __future__ import annotations

import inspect
import sys
from types import MemberDescriptorType
from typing import Any

from .packages import InstallResult
from .recovery_copies import ReadCopyResult, SaveCopyResult
from .skill_listing import SkillList, SkillPage

#: Conservative default sizing/work budget, not a guarantee about the host's
#: display threshold or its rich-formatting behavior.
DISPLAY_BUDGET_CHARS = 50_000

#: Types whose len()/repr() are C-level and cannot run user code.
#: Always match by exact type (`cls is candidate`), never `cls in set` or `isinstance`.
SAFE_SIZED_EXACT = (str, bytes, bytearray, list, tuple, dict, set, frozenset)
SAFE_SCALAR_EXACT = (int, float, complex, bool, type(None))
_SIG_SAFE_SCALARS = (bool, float, complex, type(None))


class _TypeTag:
    """Display placeholder `<TypeName>` for unformatted signature defaults."""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return f"<{self._name}>"


def safe_type_name(value: Any, *, max_chars: int = 128) -> str:
    """Read a value's class name directly via type descriptors without running user hooks."""
    name = type.__dict__["__name__"].__get__(type(value))
    return str.__getitem__(name, slice(max_chars))


def _is_exact(cls: type, candidates: tuple[type, ...]) -> bool:
    return any(cls is candidate for candidate in candidates)


def _safe_sig_default(default: Any, *, default_mode: str) -> Any:
    cls = type(default)
    if _is_exact(cls, _SIG_SAFE_SCALARS) or (cls is int and default.bit_length() <= 64):
        return default
    if default_mode == "type":
        return _TypeTag(safe_type_name(default))
    return Ellipsis


def format_signature(name: str, value: Any, *, default_mode: str = "ellipsis") -> str | None:
    """Format `name(...)` safely without evaluating PEP 649 annotations or user default repr hooks."""
    signature_options: dict[str, Any] = {}
    if sys.version_info >= (3, 14):
        from annotationlib import Format

        signature_options["annotation_format"] = Format.STRING
    try:
        signature = inspect.signature(value, **signature_options)
        parameters = [
            p.replace(
                annotation=p.empty,
                default=p.empty if p.default is p.empty else _safe_sig_default(p.default, default_mode=default_mode),
            )
            for p in signature.parameters.values()
        ]
        rendered = str(signature.replace(parameters=parameters, return_annotation=signature.empty))
    except (TypeError, ValueError, NameError):
        return None
    if default_mode == "ellipsis":
        rendered = rendered.replace("=Ellipsis", "=...")
    return f"{name}{rendered}"


def measure_size(
    value: Any,
    budget: int = DISPLAY_BUDGET_CHARS,
    *,
    list_view: tuple[type[list], MemberDescriptorType] | None = None,
    list_types: tuple[type[list], ...] = (),
    dict_types: tuple[type[dict], ...] = (),
    _repr: Any = repr,
) -> dict[str, Any]:
    """Return bounded container length, builtin repr char count, and budget status without running user hooks."""
    if type(budget) is not int:
        raise TypeError("budget must be an exact int")
    if budget < 0:
        raise ValueError("budget must be non-negative")
    limit = budget
    cls_root = type(value)
    type_name = safe_type_name(value)
    unknown_advice = "cannot determine within safe sizing limits; show a computed summary instead"

    host_length: int | None = None
    if list_view is not None and cls_root is list_view[0]:
        host_length = list.__len__(value)
        if list_view[1].__get__(value) is True:
            unknown_advice = "length counts retained items from an incomplete search"
    elif cls_root is SkillList or (list_types and _is_exact(cls_root, list_types)):
        host_length = list.__len__(value)
    elif cls_root is SkillPage or cls_root is InstallResult or (dict_types and _is_exact(cls_root, dict_types)):
        host_length = dict.__len__(value)
    if host_length is not None:
        return {
            "type": type_name,
            "length": host_length,
            "chars": None,
            "over_budget": None,
            "budget": limit,
            "status": "unknown",
            "advice": unknown_advice,
        }

    length = len(value) if _is_exact(cls_root, SAFE_SIZED_EXACT) else None
    if cls_root is ReadCopyResult or cls_root is SaveCopyResult:
        length = dict.__len__(value)
    chars = 0
    nodes = 0

    class UnknownSize(Exception):
        pass

    class OverBudget(Exception):
        pass

    def add(count: int) -> None:
        nonlocal chars
        chars += count
        if chars > limit:
            raise OverBudget
        if chars > DISPLAY_BUDGET_CHARS:
            raise UnknownSize

    def count(item: Any, ancestors: tuple[int, ...] = ()) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > DISPLAY_BUDGET_CHARS or len(ancestors) > 64:
            raise UnknownSize
        cls = type(item)
        if cls is ReadCopyResult or cls is SaveCopyResult:
            add(len(cls._display_text(item)))
        elif cls is str or cls is bytes or cls is bytearray:
            if len(item) > limit - chars:
                raise OverBudget
            if len(item) > DISPLAY_BUDGET_CHARS:
                raise UnknownSize
            add(len(_repr(item)))
        elif _is_exact(cls, SAFE_SCALAR_EXACT):
            if cls is int and item.bit_length() > 4096:
                raise UnknownSize
            add(len(_repr(item)))
        elif cls is list or cls is tuple or cls is dict or cls is set or cls is frozenset:
            if id(item) in ancestors:
                raise UnknownSize
            ancestors = (*ancestors, id(item))
            size = len(item)
            if cls is set and not size:
                add(5)
            elif cls is frozenset:
                add(13 if size else 11)
            else:
                add(3 if cls is tuple and size == 1 else 2)
            # The built-in separators alone can prove the representation exceeds the budget.
            if size and 2 * (size - 1) > limit - chars:
                raise OverBudget
            for index, child in enumerate(item.items() if cls is dict else item):
                if index:
                    add(2)
                if cls is dict:
                    count(child[0], ancestors)
                    add(2)
                    count(child[1], ancestors)
                else:
                    count(child, ancestors)
        else:
            raise UnknownSize

    status = "exact"
    over_budget: bool | None = False
    advice = "builtin repr fits the budget; rich display may differ"
    try:
        count(value)
    except OverBudget:
        status, over_budget = "over_budget", True
        advice = (
            "larger than the display budget — do NOT end a cell with it. "
            "Show len()/a count, a few sample items, or a computed conclusion."
        )
    except (UnknownSize, ValueError, RuntimeError):
        status, over_budget = "unknown", None
        advice = unknown_advice

    return {
        "type": type_name,
        "length": length,
        "chars": chars if status == "exact" else None,
        "over_budget": over_budget,
        "budget": limit,
        "status": status,
        "advice": advice,
    }
