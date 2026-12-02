"""Out-of-band dreaming engine: stage, extract transcript signals, verify, and promote."""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from .store import (
    CONVENTIONS_WRITERS,
    LAYER_DIRS,
    MAX_INDEX_BYTES,
    MAX_INDEX_LINES,
    MemoryError,
    MemoryStore,
    PermissionDeniedError,
    ProvenanceRecord,
    _atomic_write_bytes,
    compute_tree_sha256,
)

DEFAULT_MAX_WIKI_TO_NOTES_RATIO = 5.0
DEFAULT_MIN_BLOAT_CHECK_BYTES = 2048

_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
_CORRECTION_RE = re.compile(
    r"(?i)(?:^|\b)(?:"
    r"no[,.!\s]+(?:don'?t|do not|use|that'?s|it'?s|wrong|stop|never)|"
    r"actually[,\s]+|"
    r"instead[,\s]+|"
    r"don'?t\s+(?:do|use|run|edit|touch|call)|"
    r"do not\s+(?:do|use|run|edit|touch|call)|"
    r"that'?s wrong|you(?:'re| are) wrong|"
    r"stop doing|correction:|not that|"
    r"never\s+(?:do|use|run|modify)"
    r")|(?:不对|不要这样|错了|别这样|改用|改为)"
)


class DreamVerificationError(MemoryError):
    """Raised when verify_stage fails any gate during promote_stage."""

    def __init__(self, message: str, report: dict[str, Any]) -> None:
        super().__init__(message)
        self.report = report


def _ensure_disjoint(a: Path, b: Path) -> None:
    ra, rb = a.resolve(), b.resolve()
    if ra == rb or ra in rb.parents or rb in ra.parents:
        raise ValueError(f"live_root ({ra}) and stage_dir ({rb}) must be disjoint directories")


def _collect_layer_files(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    idx = root / "index.md"
    if idx.is_file():
        files["index.md"] = idx
    for layer in LAYER_DIRS:
        ldir = root / layer
        if ldir.is_dir():
            for path in sorted(ldir.rglob("*")):
                if path.is_file():
                    files[path.relative_to(root).as_posix()] = path
    return files


def stage_dream(live_root: str | Path, stage_dir: str | Path) -> dict[str, Any]:
    """Clone the 4 memory layers from live_root ($MEM) to stage_dir ($MEM_OUT)."""
    live = Path(live_root).expanduser().resolve()
    stage = Path(stage_dir).expanduser().resolve()
    _ensure_disjoint(live, stage)

    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)

    copied = 0
    idx = live / "index.md"
    if idx.is_file():
        shutil.copy2(idx, stage / "index.md")
        copied += 1

    for layer in LAYER_DIRS:
        src = live / layer
        dst = stage / layer
        if src.is_dir():
            shutil.copytree(src, dst)
            copied += sum(1 for p in dst.rglob("*") if p.is_file())
        else:
            dst.mkdir(parents=True, exist_ok=True)

    return {
        "live_root": str(live),
        "stage_dir": str(stage),
        "base_tree_sha256": compute_tree_sha256(stage),
        "files_copied": copied,
    }


def _extract_target_from_args(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    for key in (
        "CommandLine",
        "command",
        "cmd",
        "Path",
        "path",
        "file_path",
        "TargetFile",
        "AbsolutePath",
        "url",
    ):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().splitlines()[0][:160]
    return ""


def _normalize_error(err: Any) -> str:
    if isinstance(err, dict):
        err = err.get("message") or err.get("error") or json.dumps(err, sort_keys=True)
    text = str(err).strip()
    if not text:
        return ""
    first_line = text.splitlines()[0].strip()
    # Collapse hex addresses / line numbers for cleaner grouping.
    first_line = re.sub(r"0x[0-9a-fA-F]+", "0xADDR", first_line)
    return first_line[:200]


def _extract_events_from_record(rec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Normalize one JSONL record (AGY or generic) into (tool_events, user_texts)."""
    tool_events: list[dict[str, Any]] = []
    user_texts: list[str] = []

    # Unwrap nested AGY step wrapper if present.
    step = rec.get("step") if isinstance(rec.get("step"), dict) else rec

    role = str(step.get("role", "")).lower()
    step_type = str(step.get("type", "") or step.get("stepType", "")).lower()

    # User text extraction.
    if role == "user" or "user_input" in step_type or "usermessage" in step_type:
        content = step.get("content") or step.get("text") or step.get("userInput") or step.get("userMessage")
        if isinstance(content, str) and content.strip():
            user_texts.append(content.strip())
        elif isinstance(content, list):
            parts = [
                p.get("text", "") if isinstance(p, dict) else str(p)
                for p in content
            ]
            joined = " ".join(p.strip() for p in parts if p and p.strip())
            if joined:
                user_texts.append(joined)
        elif isinstance(content, dict):
            msg = content.get("userMessage") or content.get("text") or content.get("content")
            if isinstance(msg, str) and msg.strip():
                user_texts.append(msg.strip())

    # Single toolCall object (AGY hook/transcript style).
    tc = step.get("toolCall") or step.get("tool_call")
    if isinstance(tc, dict):
        err = _normalize_error(step.get("error") or tc.get("error") or "")
        is_err = bool(err) or step.get("isError") is True or step.get("status") == "error"
        tool_events.append(
            {
                "tool": str(tc.get("name") or step.get("tool") or "unknown"),
                "target": _extract_target_from_args(tc.get("args") or tc.get("arguments")),
                "error": err or ("tool_error" if is_err else ""),
                "is_error": is_err,
            }
        )

    # List of tool_calls (OpenAI / generic style).
    tcs = step.get("tool_calls") or step.get("toolCalls")
    if isinstance(tcs, list):
        rec_err = _normalize_error(step.get("error") or "")
        for item in tcs:
            if not isinstance(item, dict):
                continue
            fn = item.get("function") if isinstance(item.get("function"), dict) else item
            args = fn.get("arguments") or fn.get("args") or item.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"command": args}
            err = _normalize_error(item.get("error") or rec_err)
            is_err = bool(err) or item.get("is_error") is True or item.get("isError") is True
            tool_events.append(
                {
                    "tool": str(fn.get("name") or item.get("name") or "unknown"),
                    "target": _extract_target_from_args(args),
                    "error": err or ("tool_error" if is_err else ""),
                    "is_error": is_err,
                }
            )

    # Tool-role result record without nested toolCall.
    if not tool_events and (role == "tool" or "tool_result" in step_type or step.get("tool_name")):
        err = _normalize_error(step.get("error") or "")
        is_err = bool(err) or step.get("is_error") is True or step.get("isError") is True
        if not is_err and isinstance(step.get("exit_code"), int) and step["exit_code"] != 0:
            is_err = True
            err = f"exit status {step['exit_code']}"
        tool_events.append(
            {
                "tool": str(step.get("tool_name") or step.get("name") or "tool"),
                "target": _extract_target_from_args(step.get("args") or step),
                "error": err or ("tool_error" if is_err else ""),
                "is_error": is_err,
            }
        )

    return tool_events, user_texts


def extract_transcript_signals(transcript_paths: Iterable[str | Path]) -> dict[str, Any]:
    """Mine JSONL transcripts for repeated tool errors, failure streaks, corrections, and failing targets."""
    error_counts: Counter[tuple[str, str]] = Counter()
    error_transcripts: dict[tuple[str, str], set[str]] = defaultdict(set)
    error_sample_target: dict[tuple[str, str], str] = {}

    target_counts: Counter[str] = Counter()
    target_transcripts: dict[str, set[str]] = defaultdict(set)

    failure_streaks: list[dict[str, Any]] = []
    user_corrections: list[dict[str, Any]] = []

    transcripts_scanned = 0
    total_events = 0
    total_tool_errors = 0

    for raw_path in transcript_paths:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            continue
        transcripts_scanned += 1
        tid = path.stem if path.stem != "transcript" else path.parent.name or path.stem

        streak_tools: list[str] = []
        streak_errors: list[str] = []
        streak_start = 0
        event_idx = 0

        def _flush_streak() -> None:
            if len(streak_tools) >= 3:
                failure_streaks.append(
                    {
                        "transcript_id": tid,
                        "length": len(streak_tools),
                        "start_index": streak_start,
                        "tools": list(streak_tools),
                        "errors": list(streak_errors),
                    }
                )
            streak_tools.clear()
            streak_errors.clear()

        for lineno, raw_line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue

            tool_events, user_texts = _extract_events_from_record(rec)
            for utext in user_texts:
                if _CORRECTION_RE.search(utext):
                    user_corrections.append(
                        {
                            "transcript_id": tid,
                            "line": lineno,
                            "excerpt": utext[:240],
                        }
                    )

            for ev in tool_events:
                total_events += 1
                if ev["is_error"]:
                    total_tool_errors += 1
                    key = (ev["tool"], ev["error"])
                    error_counts[key] += 1
                    error_transcripts[key].add(tid)
                    if ev["target"] and key not in error_sample_target:
                        error_sample_target[key] = ev["target"]
                    if ev["target"]:
                        target_counts[ev["target"]] += 1
                        target_transcripts[ev["target"]].add(tid)
                    if not streak_tools:
                        streak_start = event_idx
                    streak_tools.append(ev["tool"])
                    streak_errors.append(ev["error"])
                else:
                    _flush_streak()
                event_idx += 1

        _flush_streak()

    repeated_tool_errors = [
        {
            "tool": tool,
            "error": err,
            "count": count,
            "prevalence": len(error_transcripts[(tool, err)]),
            "transcript_ids": sorted(error_transcripts[(tool, err)]),
            "sample_target": error_sample_target.get((tool, err), ""),
        }
        for (tool, err), count in error_counts.most_common()
        if count >= 2
    ]

    failing_targets = [
        {
            "target": tgt,
            "count": count,
            "prevalence": len(target_transcripts[tgt]),
            "transcript_ids": sorted(target_transcripts[tgt]),
        }
        for tgt, count in target_counts.most_common(20)
    ]

    return {
        "transcripts_scanned": transcripts_scanned,
        "total_events": total_events,
        "total_tool_errors": total_tool_errors,
        "repeated_tool_errors": repeated_tool_errors,
        "failure_streaks": failure_streaks,
        "user_corrections": user_corrections,
        "failing_targets": failing_targets,
    }


def _check_markdown_links(stage_root: Path) -> list[dict[str, str]]:
    """Verify all relative markdown links in index.md and wiki/ resolve inside stage_root."""
    issues: list[dict[str, str]] = []
    files_to_check: list[Path] = []
    idx = stage_root / "index.md"
    if idx.is_file():
        files_to_check.append(idx)
    wiki_dir = stage_root / "wiki"
    if wiki_dir.is_dir():
        files_to_check.extend(sorted(p for p in wiki_dir.rglob("*.md") if p.is_file()))

    for md_file in files_to_check:
        rel_src = md_file.relative_to(stage_root).as_posix()
        text = md_file.read_text(encoding="utf-8", errors="replace")
        for match in _MD_LINK_RE.finditer(text):
            raw_target = match.group(1).strip()
            if not raw_target:
                continue
            # Strip optional markdown title: (path "title")
            target_part = raw_target.split()[0].strip("<>")
            lower = target_part.lower()
            if lower.startswith(("http://", "https://", "mailto:", "file://", "#")):
                continue
            target_no_frag = target_part.split("#", 1)[0].split("?", 1)[0]
            if not target_no_frag:
                continue
            resolved = (md_file.parent / target_no_frag).resolve()
            try:
                resolved.relative_to(stage_root)
            except ValueError:
                issues.append(
                    {
                        "gate": "broken_link",
                        "path": rel_src,
                        "message": f"Link escapes store root: {target_part!r}",
                    }
                )
                continue
            if not resolved.exists():
                issues.append(
                    {
                        "gate": "broken_link",
                        "path": rel_src,
                        "message": f"Broken relative link: {target_part!r}",
                    }
                )
    return issues


def _layer_bytes(root: Path, layer: str) -> int:
    ldir = root / layer
    if not ldir.is_dir():
        return 0
    return sum(p.stat().st_size for p in ldir.rglob("*.md") if p.is_file())


def verify_stage(
    live_root: str | Path,
    stage_dir: str | Path,
    *,
    max_wiki_to_notes_ratio: float = DEFAULT_MAX_WIKI_TO_NOTES_RATIO,
    min_bloat_check_bytes: int = DEFAULT_MIN_BLOAT_CHECK_BYTES,
) -> dict[str, Any]:
    """Validate staged memory gates and produce an evidence-backed unified diff report."""
    live = Path(live_root).expanduser().resolve()
    stage = Path(stage_dir).expanduser().resolve()
    issues: list[dict[str, str]] = []

    idx_path = stage / "index.md"
    idx_lines = 0
    idx_bytes = 0
    if not idx_path.is_file():
        issues.append(
            {
                "gate": "index_exists",
                "path": "index.md",
                "message": "Staged index.md is missing",
            }
        )
    else:
        raw_idx = idx_path.read_bytes()
        idx_bytes = len(raw_idx)
        idx_lines = len(raw_idx.decode("utf-8", errors="replace").splitlines())
        if idx_lines > MAX_INDEX_LINES:
            issues.append(
                {
                    "gate": "index_cap",
                    "path": "index.md",
                    "message": f"index.md exceeds line cap ({idx_lines} > {MAX_INDEX_LINES})",
                }
            )
        if idx_bytes > MAX_INDEX_BYTES:
            issues.append(
                {
                    "gate": "index_cap",
                    "path": "index.md",
                    "message": f"index.md exceeds byte cap ({idx_bytes} > {MAX_INDEX_BYTES})",
                }
            )

    link_issues = _check_markdown_links(stage)
    issues.extend(link_issues)

    notes_bytes = _layer_bytes(stage, "notes")
    wiki_bytes = _layer_bytes(stage, "wiki")
    conventions_bytes = _layer_bytes(stage, "conventions")
    if (
        notes_bytes > 0
        and wiki_bytes > min_bloat_check_bytes
        and wiki_bytes > notes_bytes * max_wiki_to_notes_ratio
    ):
        issues.append(
            {
                "gate": "borges_map_bloat",
                "path": "wiki/",
                "message": (
                    f"Wiki bytes ({wiki_bytes}) exceed {max_wiki_to_notes_ratio:.1f}x "
                    f"source notes bytes ({notes_bytes})"
                ),
            }
        )

    live_files = _collect_layer_files(live)
    stage_files = _collect_layer_files(stage)
    all_keys = sorted(set(live_files) | set(stage_files))

    files_added: list[str] = []
    files_removed: list[str] = []
    files_modified: list[str] = []
    diff_chunks: list[str] = []

    for rel in all_keys:
        in_live = rel in live_files
        in_stage = rel in stage_files
        live_text = live_files[rel].read_text(encoding="utf-8", errors="replace") if in_live else ""
        stage_text = stage_files[rel].read_text(encoding="utf-8", errors="replace") if in_stage else ""
        if in_live and not in_stage:
            files_removed.append(rel)
        elif not in_live and in_stage:
            files_added.append(rel)
        elif live_text != stage_text:
            files_modified.append(rel)
        else:
            continue

        udiff = "".join(
            difflib.unified_diff(
                live_text.splitlines(keepends=True),
                stage_text.splitlines(keepends=True),
                fromfile=f"live/{rel}",
                tofile=f"stage/{rel}",
            )
        )
        if udiff:
            diff_chunks.append(udiff)

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "stats": {
            "index_lines": idx_lines,
            "index_bytes": idx_bytes,
            "notes_bytes": notes_bytes,
            "wiki_bytes": wiki_bytes,
            "conventions_bytes": conventions_bytes,
            "files_added": files_added,
            "files_removed": files_removed,
            "files_modified": files_modified,
            "broken_links_count": len(link_issues),
        },
        "diff": "\n".join(diff_chunks),
    }


def promote_stage(
    live_root: str | Path,
    stage_dir: str | Path,
    *,
    actor: str = "dreamer",
    evidence: str | dict[str, Any] | None = None,
    session_id: str = "",
    source_transcript: str = "",
    max_wiki_to_notes_ratio: float = DEFAULT_MAX_WIKI_TO_NOTES_RATIO,
    min_bloat_check_bytes: int = DEFAULT_MIN_BLOAT_CHECK_BYTES,
) -> dict[str, Any]:
    """Verify staged memory, snapshot live store for rollback, atomically promote, and log provenance."""
    if actor not in CONVENTIONS_WRITERS:
        raise PermissionDeniedError(
            f"Actor {actor!r} cannot promote dream stage (allowed: {sorted(CONVENTIONS_WRITERS)})"
        )

    live = Path(live_root).expanduser().resolve()
    stage = Path(stage_dir).expanduser().resolve()
    _ensure_disjoint(live, stage)

    report = verify_stage(
        live,
        stage,
        max_wiki_to_notes_ratio=max_wiki_to_notes_ratio,
        min_bloat_check_bytes=min_bloat_check_bytes,
    )
    if not report["passed"]:
        summary = "; ".join(f"{i['gate']}({i['path']}): {i['message']}" for i in report["issues"])
        raise DreamVerificationError(f"Dream verification failed: {summary}", report)

    store = MemoryStore(live)
    store.init()

    evidence_str = (
        json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        if isinstance(evidence, dict)
        else (str(evidence) if evidence else "dream promote")
    )
    new_tree_sha = compute_tree_sha256(stage)
    snap_record = store.snapshot_live_tree(
        actor=actor,
        reason=evidence_str,
        session_id=session_id,
        source_transcript=source_transcript,
        new_tree_sha256=new_tree_sha,
    )

    # Atomic promotion of index.md and the 3 layer directories.
    staged_idx = stage / "index.md"
    _atomic_write_bytes(live / "index.md", staged_idx.read_bytes())

    for layer in LAYER_DIRS:
        src_layer = stage / layer
        live_layer = live / layer
        tmp_layer = live / f".tmp-promote-{layer}-{uuid.uuid4().hex[:6]}"
        old_layer = live / f".old-promote-{layer}-{uuid.uuid4().hex[:6]}"
        if src_layer.is_dir():
            shutil.copytree(src_layer, tmp_layer)
        else:
            tmp_layer.mkdir(parents=True, exist_ok=True)
        if live_layer.exists():
            os.replace(live_layer, old_layer)
        os.replace(tmp_layer, live_layer)
        if old_layer.exists():
            shutil.rmtree(old_layer, ignore_errors=True)

    final_sha = compute_tree_sha256(live)
    final_record = ProvenanceRecord(
        timestamp=snap_record.timestamp,
        version_id=snap_record.version_id,
        actor=snap_record.actor,
        session_id=snap_record.session_id,
        source_transcript=snap_record.source_transcript,
        path="*",
        prev_sha256=snap_record.prev_sha256,
        new_sha256=final_sha,
        reason=snap_record.reason,
        kind="promote",
    )
    store.record_provenance(final_record)
    return {
        "promoted": True,
        "version_id": final_record.version_id,
        "prev_sha256": final_record.prev_sha256,
        "new_sha256": final_record.new_sha256,
        "report": report,
    }
