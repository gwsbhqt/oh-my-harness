"""Command-line interface for agy-memory."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from .dream import (
    DEFAULT_MAX_WIKI_TO_NOTES_RATIO,
    DEFAULT_MIN_BLOAT_CHECK_BYTES,
    DreamVerificationError,
    extract_transcript_signals,
    promote_stage,
    stage_dream,
    verify_stage,
)
from .store import MemoryError, MemoryStore


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agy-memory",
        description="4-layer filesystem-as-memory store and dreaming CLI for Antigravity.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Override memory store root (default: $AGY_MEMORY_DIR or ~/.agents/memory).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Initialize the 4-layer memory store.")
    sub.add_parser("status", help="Show memory store health and layer statistics.")

    p_read = sub.add_parser("read", help="Read a memory file with its sha256.")
    p_read.add_argument("path", help="Relative path inside the memory store.")
    p_read.add_argument("--raw", action="store_true", help="Print raw file content without JSON wrapper.")

    p_write = sub.add_parser("write", help="Write a memory file with RBAC and sha256 guards.")
    p_write.add_argument("path", help="Relative path inside the memory store.")
    p_write.add_argument("--content", default=None, help="File content string (or omit to read stdin).")
    p_write.add_argument("--file", dest="content_file", default=None, help="Read content from a local file.")
    p_write.add_argument("--actor", default="worker", choices=("worker", "dreamer", "human"))
    p_write.add_argument(
        "--expected-sha256",
        default=None,
        help="Optimistic concurrency precondition ('' for create-only).",
    )
    p_write.add_argument("--reason", default="", help="Reason recorded in provenance.")
    p_write.add_argument("--session-id", default="", help="Session ID recorded in provenance.")
    p_write.add_argument("--source-transcript", default="", help="Source transcript path/ID.")

    p_edit = sub.add_parser("edit", help="Replace text in an existing memory file.")
    p_edit.add_argument("path", help="Relative path inside the memory store.")
    p_edit.add_argument("--old", required=True, help="Exact text to replace.")
    p_edit.add_argument("--new", required=True, help="Replacement text.")
    p_edit.add_argument("--actor", default="worker", choices=("worker", "dreamer", "human"))
    p_edit.add_argument("--expected-sha256", default=None, help="Optimistic concurrency precondition.")
    p_edit.add_argument("--reason", default="", help="Reason recorded in provenance.")
    p_edit.add_argument("--session-id", default="", help="Session ID recorded in provenance.")
    p_edit.add_argument("--source-transcript", default="", help="Source transcript path/ID.")
    p_edit.add_argument("--replace-all", action="store_true", help="Replace all occurrences.")

    p_search = sub.add_parser("search", help="Search markdown files across the memory store.")
    p_search.add_argument("query", help="Substring or regex query.")
    p_search.add_argument("--scope", default=None, help="Optional layer or subpath (index, conventions, notes, wiki).")
    p_search.add_argument("--regex", action="store_true", help="Interpret query as a regular expression.")
    p_search.add_argument("--case-sensitive", action="store_true", help="Case-sensitive matching.")

    p_hist = sub.add_parser("history", help="Show provenance history (newest first).")
    p_hist.add_argument("--limit", type=int, default=20, help="Maximum entries to return.")
    p_hist.add_argument("--path", default=None, help="Filter by store path.")

    p_rb = sub.add_parser("rollback", help="Restore the immutable pre-change snapshot of a version.")
    p_rb.add_argument("version_id", help="Version ID from provenance history.")
    p_rb.add_argument("--actor", default="human", choices=("worker", "dreamer", "human"))
    p_rb.add_argument("--reason", default="", help="Reason recorded in provenance.")
    p_rb.add_argument("--session-id", default="", help="Session ID recorded in provenance.")

    p_dream = sub.add_parser("dream", help="Out-of-band dreaming pipeline commands.")
    dream_sub = p_dream.add_subparsers(dest="dream_command", required=True)

    p_stage = dream_sub.add_parser("stage", help="Clone live store ($MEM) to a staging directory ($MEM_OUT).")
    p_stage.add_argument("--stage-dir", required=True, help="Target staging directory.")

    p_extract = dream_sub.add_parser("extract", help="Extract failure/correction signals from JSONL transcripts.")
    p_extract.add_argument("transcripts", nargs="+", help="One or more JSONL transcript paths.")

    p_verify = dream_sub.add_parser("verify", help="Run verification gates and produce unified diff report.")
    p_verify.add_argument("--stage-dir", required=True, help="Staging directory to verify.")
    p_verify.add_argument("--max-ratio", type=float, default=DEFAULT_MAX_WIKI_TO_NOTES_RATIO)
    p_verify.add_argument("--min-bloat-bytes", type=int, default=DEFAULT_MIN_BLOAT_CHECK_BYTES)

    p_promote = dream_sub.add_parser("promote", help="Verify gates, snapshot live store, and atomically promote.")
    p_promote.add_argument("--stage-dir", required=True, help="Verified staging directory to promote.")
    p_promote.add_argument("--actor", default="dreamer", choices=("worker", "dreamer", "human"))
    p_promote.add_argument("--evidence", default="", help="Evidence summary recorded in provenance.")
    p_promote.add_argument("--session-id", default="", help="Session ID recorded in provenance.")
    p_promote.add_argument("--source-transcript", default="", help="Source transcript path/ID.")
    p_promote.add_argument("--max-ratio", type=float, default=DEFAULT_MAX_WIKI_TO_NOTES_RATIO)
    p_promote.add_argument("--min-bloat-bytes", type=int, default=DEFAULT_MIN_BLOAT_CHECK_BYTES)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    store = MemoryStore(args.root)

    try:
        if args.command == "init":
            _print_json(store.init())
            return 0

        if args.command == "status":
            _print_json(store.status())
            return 0

        if args.command == "read":
            res = store.read(args.path)
            if args.raw:
                sys.stdout.write(res["content"])
            else:
                _print_json(res)
            return 0

        if args.command == "write":
            if args.content is not None:
                content = args.content
            elif args.content_file is not None:
                content = Path(args.content_file).read_text(encoding="utf-8")
            else:
                content = sys.stdin.read()
            rec = store.write(
                args.path,
                content,
                actor=args.actor,
                expected_sha256=args.expected_sha256,
                reason=args.reason,
                session_id=args.session_id,
                source_transcript=args.source_transcript,
            )
            _print_json(asdict(rec))
            return 0

        if args.command == "edit":
            rec = store.edit(
                args.path,
                args.old,
                args.new,
                actor=args.actor,
                expected_sha256=args.expected_sha256,
                reason=args.reason,
                session_id=args.session_id,
                source_transcript=args.source_transcript,
                replace_all=args.replace_all,
            )
            _print_json(asdict(rec))
            return 0

        if args.command == "search":
            matches = store.search(
                args.query,
                scope=args.scope,
                regex=args.regex,
                case_sensitive=args.case_sensitive,
            )
            _print_json([asdict(m) for m in matches])
            return 0

        if args.command == "history":
            _print_json(store.history(limit=args.limit, path=args.path))
            return 0

        if args.command == "rollback":
            rec = store.rollback(
                args.version_id,
                actor=args.actor,
                reason=args.reason,
                session_id=args.session_id,
            )
            _print_json(asdict(rec))
            return 0

        if args.command == "dream":
            if args.dream_command == "stage":
                _print_json(stage_dream(store.root, args.stage_dir))
                return 0
            if args.dream_command == "extract":
                _print_json(extract_transcript_signals(args.transcripts))
                return 0
            if args.dream_command == "verify":
                report = verify_stage(
                    store.root,
                    args.stage_dir,
                    max_wiki_to_notes_ratio=args.max_ratio,
                    min_bloat_check_bytes=args.min_bloat_bytes,
                )
                _print_json(report)
                return 0 if report["passed"] else 1
            if args.dream_command == "promote":
                result = promote_stage(
                    store.root,
                    args.stage_dir,
                    actor=args.actor,
                    evidence=args.evidence or None,
                    session_id=args.session_id,
                    source_transcript=args.source_transcript,
                    max_wiki_to_notes_ratio=args.max_ratio,
                    min_bloat_check_bytes=args.min_bloat_bytes,
                )
                _print_json(result)
                return 0

        parser.error(f"Unknown command: {args.command}")
        return 2
    except DreamVerificationError as exc:
        _print_json({"error": str(exc), "report": exc.report})
        return 1
    except (MemoryError, FileNotFoundError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
