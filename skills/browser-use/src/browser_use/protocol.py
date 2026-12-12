"""MCP contract validation and error normalization for Cra."""
from __future__ import annotations

import copyreg
import json
import math


class BrowserError(Exception):
    """A rejected call or an operation whose result could not be confirmed."""

    __snapshot_exception_fields__ = {"code": str, "outcome": str, "data": object}

    def __init__(self, code: str, message: str, *, outcome: str = "not_sent", data=None):
        super().__init__(message)
        self.code = code
        self.outcome = outcome
        self.data = data

    def __reduce__(self):
        # Use __new__ because args may hold only the display message.
        return copyreg.__newobj__, (type(self), *self.args), self.__getstate__()

    def __setstate__(self, state):
        if isinstance(state, tuple):
            # object.__getstate__ keeps slot values separate for subclasses that define slots.
            attrs, slots = state
            self.__dict__.update(attrs or {})
            super().__setstate__(slots)
        else:
            super().__setstate__(state)

    def as_dict(self):
        result = {"code": self.code, "message": str(self), "outcome": self.outcome}
        if self.data is not None:
            result["data"] = self.data
        return result


def validate(value, schema, path):
    """Validate the schema features used by the published and live MCP tools."""
    if schema is False:
        raise BrowserError("invalid_arguments", f"{path} is not allowed")
    if not isinstance(schema, dict):
        return
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else ([kind] if isinstance(kind, str) else [])
    valid = {
        "null": value is None,
        "object": isinstance(value, dict), "array": isinstance(value, list),
        "string": isinstance(value, str), "boolean": type(value) is bool,
        "integer": type(value) is int,
        "number": type(value) is int or (type(value) is float and math.isfinite(value)),
    }
    if kinds and all(item in valid for item in kinds) and not any(valid[item] for item in kinds):
        raise BrowserError("invalid_arguments", f"{path} expects {' or '.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        raise BrowserError("invalid_arguments", f"{path} must be one of {schema['enum']}")
    composite = any(keyword in schema for keyword in ("anyOf", "oneOf", "allOf", "patternProperties", "$ref"))
    if isinstance(value, dict) and ("object" in kinds or (not kinds and ("properties" in schema or "required" in schema))):
        if not any(keyword in schema for keyword in ("anyOf", "oneOf", "$ref")):
            missing = set(schema.get("required", ())) - value.keys()
            if missing:
                raise BrowserError("invalid_arguments", f"{path} requires {', '.join(sorted(missing))}")
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        extra_schema = schema.get("additionalProperties")
        for key, item in value.items():
            if key in props:
                validate(item, props[key], f"{path}.{key}")
            elif extra_schema is False and not composite:
                raise BrowserError("invalid_arguments", f"Unknown option {path}.{key}")
            elif isinstance(extra_schema, dict) and not composite:
                validate(item, extra_schema, f"{path}.{key}")
    elif isinstance(value, list) and ("array" in kinds or (not kinds and "items" in schema)):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", math.inf):
            raise BrowserError("invalid_arguments", f"Invalid number of items in {path}")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for idx, item in enumerate(value):
                validate(item, items_schema, f"{path}[{idx}]")
    elif isinstance(value, str) and ("string" in kinds or not kinds):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", math.inf):
            raise BrowserError("invalid_arguments", f"Invalid length for {path}")
    elif (type(value) is int or (type(value) is float and math.isfinite(value))) and (
        not kinds or "integer" in kinds or "number" in kinds
    ):
        if not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            raise BrowserError("invalid_arguments", f"{path} is outside the permitted range")


def mcp_result(value):
    if isinstance(value, dict) and isinstance(value.get("content"), list):
        return value
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}]}


def checked_reply(name, reply):
    if not isinstance(reply, dict) or not isinstance(reply.get("content"), list):
        raise BrowserError("protocol_error", f"{name} returned an invalid MCP result", outcome="unknown")
    if reply.get("isError"):
        message = "\n".join(block.get("text", "") for block in reply["content"] if block.get("type") == "text")
        raise BrowserError("tool_error", message or f"{name} failed", outcome="unknown", data=reply)
    return reply


def native_value(name, reply):
    blocks = checked_reply(name, reply)["content"]
    if len(blocks) == 1 and blocks[0].get("type") == "text":
        text = blocks[0].get("text", "")
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return text
    return reply
