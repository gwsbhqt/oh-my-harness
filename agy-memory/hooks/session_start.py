#!/usr/bin/env python3
"""SessionStart hook: preemptively inject bounded index.md with concise purpose framing."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

MAX_INDEX_LINES = 200
MAX_INDEX_BYTES = 25600

PURPOSE_HEADER = (
    "Agent Memory (`index.md`) is loaded below to preserve durable strategies, "
    "verified rules, and trap warnings across sessions.\n"
    "Use `agy-memory search/read/write/edit` for deeper lookup in `conventions/` "
    "(read-only), `notes/`, and `wiki/`."
)


def _memory_root() -> Path:
    env_dir = os.environ.get("AGY_MEMORY_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path("~/.agents/memory").expanduser()


def _cap_index(text: str) -> str:
    lines = text.splitlines()
    truncated = False
    if len(lines) > MAX_INDEX_LINES:
        lines = lines[:MAX_INDEX_LINES]
        truncated = True
    bounded = "\n".join(lines)
    raw = bounded.encode("utf-8")
    if len(raw) > MAX_INDEX_BYTES:
        bounded = raw[:MAX_INDEX_BYTES].decode("utf-8", errors="ignore")
        truncated = True
    if truncated:
        bounded = bounded.rstrip() + "\n... [truncated to 200L/25KB cap]"
    return bounded


def main() -> int:
    try:
        # Consume stdin cleanly (fail-open on malformed JSON).
        raw_in = sys.stdin.read()
        if raw_in and raw_in.strip():
            try:
                json.loads(raw_in)
            except ValueError:
                pass

        index_path = _memory_root() / "index.md"
        if not index_path.is_file():
            print("{}")
            return 0

        content = index_path.read_text(encoding="utf-8", errors="replace")
        if not content.strip():
            print("{}")
            return 0

        bounded = _cap_index(content)
        msg = f"{PURPOSE_HEADER}\n\n{bounded}"
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}, ensure_ascii=False))
        return 0
    except Exception:
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
