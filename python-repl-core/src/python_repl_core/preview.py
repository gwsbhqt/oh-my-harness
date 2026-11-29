"""Explicit, read-only previews of live values; never certify upstream completeness."""

from __future__ import annotations

from types import MemberDescriptorType
from typing import Any

from .packages import InstallResult
from .skill_listing import storage_type as skill_storage_type

_MAX_CHARS = 50_000
_MAX_ITEMS = 100
_MAX_DEPTH = 32
_MAX_NODES = 1_024
_MAX_SCALAR_CHARS = 50_000
_MAX_INT_BITS = 4_096
_NAME_CHARS = 128


LINE_PREVIEW_CHARS = 300


def clip_line(line: str, span: tuple[int, int] | None = None, *, show_length: bool = True) -> str:
    """Clip around decoded character offsets. Omit the length when the host supplied partial text."""
    length = len(line)
    if length <= LINE_PREVIEW_CHARS:
        return line
    start = 0
    if span is not None:
        match_start = min(length, max(0, span[0]))
        match_end = min(length, max(match_start, span[1]))
        if match_end > LINE_PREVIEW_CHARS:
            margin = max(0, LINE_PREVIEW_CHARS - (match_end - match_start)) // 2
            start = min(max(0, match_start - margin), length - LINE_PREVIEW_CHARS)
    end = start + LINE_PREVIEW_CHARS
    prefix = "…" if start else ""
    suffix = "…" if end < length else ""
    size = f" ({length} chars)" if show_length else ""
    return f"{prefix}{line[start:end]}{suffix}{size}"


class _StopPreview(Exception):
    pass


def _type_name(value: Any) -> str:
    # A metaclass may override both attribute access and the __name__ property.
    name = type.__dict__["__name__"].__get__(type(value))
    # __name__ itself may be a str subclass with a hostile __getitem__.
    return str.__getitem__(name, slice(_NAME_CHARS))


def _partial_search_field(key: Any, value: Any, list_types: tuple[type[list], ...]) -> bool:
    if type(key) is not str:
        return False
    if key == "unreadable":
        known_list = type(value) is list or any(type(value) is cls for cls in list_types)
        return known_list and list.__len__(value) > 0
    return value is True and key in ("outputCapped", "truncated", "clippedLines", "unreadableIncomplete")


def preview(value: Any, *, chars: int = 4000, items: int = 20, depth: int = 8,
            _list_view: tuple[type[list], MemberDescriptorType] | None = None,
            _list_types: tuple[type[list], ...] = (),
            _dict_types: tuple[type[dict], ...] = (),
            _search_dict_types: tuple[type[dict], ...] = ()) -> dict[str, Any]:
    """Return a bounded JSON-compatible preview, without changing the value.

    ``chars`` bounds ``text`` including placeholders and ellipses, not metadata.
    Each container exposes at most ``items`` entries. ``depth`` is the number
    of nonempty container levels to expand. All budgets must be exact, nonnegative
    ints within the hard caps (50,000 / 100 / 32); bool is not an integer budget.
    A separate fixed work budget applies regardless of the requested budgets.
    A host can supply an exact list view type and its upstream-incomplete slot,
    or an exact dict view type. Only built-in descriptors read their contents.

    ``unsupported`` describes only encountered values, not unvisited portions.
    An opted-in search list or an observed partial-result field on a registered
    search receipt can report incomplete source data. Other coverage is unchecked.
    """
    for name, budget, maximum in (("chars", chars, _MAX_CHARS),
                                  ("items", items, _MAX_ITEMS),
                                  ("depth", depth, _MAX_DEPTH)):
        if type(budget) is not int:
            raise TypeError(f"{name} must be an exact int")
        if budget < 0 or budget > maximum:
            raise ValueError(f"{name} must be between 0 and {maximum}")

    parts: list[str] = []
    used = 0
    nodes = 0
    scalar_chars = 0
    unsupported = False
    incomplete_source = False
    reasons: list[str] = []

    def mark(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)

    def add(text: str) -> None:
        nonlocal used
        remaining = chars - used
        if len(text) > remaining:
            parts.append(text[:remaining])
            used = chars
            mark("chars_limit")
            raise _StopPreview
        parts.append(text)
        used += len(text)

    def walk(item: Any, ancestors: tuple[int, ...] = ()) -> None:
        nonlocal nodes, scalar_chars, unsupported, incomplete_source
        if nodes >= _MAX_NODES:
            mark("work_limit")
            raise _StopPreview
        nodes += 1
        cls = skill_storage_type(type(item))
        search_receipt = any(cls is receipt_type for receipt_type in _search_dict_types)
        if cls is InstallResult or search_receipt:
            cls = dict
        elif _list_view is not None and cls is _list_view[0]:
            cls = list
            if _list_view[1].__get__(item) is True:
                incomplete_source = True
        elif _list_types and any(cls is list_type for list_type in _list_types):
            cls = list
        elif _dict_types and any(cls is dict_type for dict_type in _dict_types):
            cls = dict

        if cls is str or cls is bytes or cls is bytearray:
            size = len(item)
            work_left = _MAX_SCALAR_CHARS - scalar_chars
            take = min(size, chars - used, work_left)
            scalar_chars += take
            # Slice BEFORE repr: escaping can amplify text but never sees the
            # whole giant input, even if the requested output budget is large.
            add(repr(item[:take]))
            if take < size:
                mark("work_limit" if take == work_left else "chars_limit")
                add("…")
        elif cls is int:
            bits = item.bit_length()
            if bits > _MAX_INT_BITS:
                mark("integer_limit")
                add(f"<int bit_length={bits}>")
            else:
                try:
                    text = repr(item)
                except ValueError:
                    # Python's process-wide decimal conversion cap can be
                    # stricter than ours. Do not change it or retry conversion.
                    mark("integer_limit")
                    text = f"<int bit_length={bits}>"
                add(text)
        elif cls is float or cls is complex or cls is bool or cls is type(None):
            add(repr(item))
        elif cls is list or cls is tuple or cls is dict or cls is set or cls is frozenset:
            identity = id(item)
            if identity in ancestors:
                mark("cycle")
                add(f"<cycle {_type_name(item)}>")
                return
            size = cls.__len__(item)
            if size and len(ancestors) >= depth:
                mark("depth_limit")
                add(f"<depth {_type_name(item)}>")
                return
            if cls is list:
                opening, closing = "[", "]"
            elif cls is tuple:
                opening, closing = "(", ")"
            elif cls is frozenset:
                opening, closing = ("frozenset({", "})") if size else ("frozenset(", ")")
            elif cls is set and not size:
                opening, closing = "set(", ")"
            else:
                opening, closing = "{", "}"
            add(opening)
            ancestors = (*ancestors, identity)
            iterator = iter(dict.items(item)) if cls is dict else cls.__iter__(item)
            count = min(size, items)
            for index in range(count):
                if used == chars:
                    mark("chars_limit")
                    raise _StopPreview
                if index:
                    add(", ")
                try:
                    child = next(iterator)
                except StopIteration:
                    mark("concurrent_mutation")
                    raise _StopPreview
                if cls is dict:
                    key, child_value = child
                    if search_receipt and _partial_search_field(key, child_value, _list_types):
                        incomplete_source = True
                    walk(key, ancestors)
                    add(": ")
                    walk(child_value, ancestors)
                else:
                    walk(child, ancestors)
            if size > count:
                mark("items_limit")
                if count:
                    add(", ")
                add("…")
            elif cls is tuple and size == 1:
                add(",")
            add(closing)
        else:
            unsupported = True
            mark("unsupported_type")
            add(f"<unsupported {_type_name(item)}>")

    try:
        walk(value)
    except RuntimeError:
        # Exact dict/set iterators can detect concurrent mutation. Never catch
        # BaseException: cancellation, KeyboardInterrupt and SystemExit escape.
        mark("concurrent_mutation")
    except _StopPreview:
        pass

    text = "".join(parts)
    if reasons and ("chars_limit" in reasons or "work_limit" in reasons
                    or "concurrent_mutation" in reasons):
        if chars:
            text = text[:chars - 1] + "…"
    return {
        "text": text,
        "truncated": bool(reasons),
        "unsupported": unsupported,
        "reasons": reasons,
        "type": _type_name(value),
        "budget": {"chars": chars, "items": items, "depth": depth},
        "scope": "in_memory_value",
        "upstream_completeness": "incomplete" if incomplete_source else "not_checked",
        "note": "In-memory value preview only; does not prove upstream data completeness. "
                "Unsupported reports only values encountered within the preview budgets.",
    }
