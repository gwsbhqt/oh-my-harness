"""4-layer filesystem-as-memory store with production harness guardrails."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MEMORY_DIR = Path("~/.agents/memory")
MAX_INDEX_LINES = 200
MAX_INDEX_BYTES = 25600
VALID_ACTORS = frozenset({"worker", "dreamer", "human"})
CONVENTIONS_WRITERS = frozenset({"dreamer", "human"})
LAYER_DIRS = ("conventions", "notes", "wiki")
META_DIR = ".meta"
VERSIONS_DIR = ".meta/versions"
PROVENANCE_FILE = ".meta/provenance.jsonl"


class MemoryError(Exception):
    """Base error for agy-memory store operations."""


class ConcurrencyConflictError(MemoryError):
    """Raised when expected_sha256 does not match the current file content."""


class PermissionDeniedError(MemoryError):
    """Raised when an actor lacks RBAC permission to write a memory layer."""


class IndexBloatError(MemoryError):
    """Raised when index.md exceeds MAX_INDEX_LINES or MAX_INDEX_BYTES."""


class InvalidPathError(MemoryError):
    """Raised on path traversal, absolute paths, or disallowed store locations."""


class VersionNotFoundError(MemoryError):
    """Raised when a requested version_id cannot be found for rollback."""


@dataclass(frozen=True)
class ProvenanceRecord:
    timestamp: str
    version_id: str
    actor: str
    session_id: str
    source_transcript: str
    path: str
    prev_sha256: str
    new_sha256: str
    reason: str
    kind: str = "file"


@dataclass(frozen=True)
class SearchMatch:
    path: str
    line: int
    text: str


def default_memory_root() -> Path:
    """Resolve store root from AGY_MEMORY_DIR or ~/.agents/memory."""
    env_dir = os.environ.get("AGY_MEMORY_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return DEFAULT_MEMORY_DIR.expanduser().resolve()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _new_version_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def validate_index_content(content: str) -> None:
    """Enforce strict index.md line and byte caps."""
    raw = content.encode("utf-8")
    if len(raw) > MAX_INDEX_BYTES:
        raise IndexBloatError(
            f"index.md exceeds byte cap ({len(raw)} > {MAX_INDEX_BYTES} bytes)"
        )
    lines = content.splitlines()
    if len(lines) > MAX_INDEX_LINES:
        raise IndexBloatError(
            f"index.md exceeds line cap ({len(lines)} > {MAX_INDEX_LINES} lines)"
        )


def compute_tree_sha256(root: Path) -> str:
    """Deterministic digest of all files in the 4 memory layers."""
    h = hashlib.sha256()
    candidates: list[Path] = []
    idx = root / "index.md"
    if idx.is_file():
        candidates.append(idx)
    for layer in LAYER_DIRS:
        layer_dir = root / layer
        if layer_dir.is_dir():
            for path in sorted(layer_dir.rglob("*")):
                if path.is_file():
                    candidates.append(path)
    for path in sorted(candidates, key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix().encode("utf-8")
        data = path.read_bytes()
        h.update(rel + b"\0" + hashlib.sha256(data).digest() + b"\n")
    return h.hexdigest()


class MemoryStore:
    """4-layer filesystem-as-memory store."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser().resolve() if root is not None else default_memory_root()

    @property
    def meta_dir(self) -> Path:
        return self.root / META_DIR

    @property
    def versions_dir(self) -> Path:
        return self.root / VERSIONS_DIR

    @property
    def provenance_path(self) -> Path:
        return self.root / PROVENANCE_FILE

    def init(self) -> dict[str, Any]:
        """Initialize the 4-layer directory layout and metadata directories."""
        self.root.mkdir(parents=True, exist_ok=True)
        for layer in LAYER_DIRS:
            (self.root / layer).mkdir(parents=True, exist_ok=True)
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        index_path = self.root / "index.md"
        if not index_path.exists():
            default_index = (
                "# Agent Memory Index\n\n"
                "## Conventions\n"
                "- Read-only curated rules in `conventions/`.\n\n"
                "## Notes\n"
                "- Verified lessons and trap warnings in `notes/`.\n\n"
                "## Wiki\n"
                "- Synthesized topic pages in `wiki/`.\n"
            )
            _atomic_write_bytes(index_path, default_index.encode("utf-8"))
        if not self.provenance_path.exists():
            self.provenance_path.touch()
        return self.status()

    def _validate_actor(self, actor: str) -> str:
        if actor not in VALID_ACTORS:
            raise PermissionDeniedError(
                f"Unknown actor {actor!r}; expected one of {sorted(VALID_ACTORS)}"
            )
        return actor

    def resolve_rel_path(self, rel_path: str, *, allow_dir: bool = False) -> tuple[str, Path]:
        """Validate and resolve a relative path inside the 4 memory layers."""
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise InvalidPathError("Path must be a non-empty relative path")
        norm = rel_path.strip().replace("\\", "/")
        if norm.startswith("/") or "\x00" in norm:
            raise InvalidPathError(f"Absolute or null-byte path not allowed: {rel_path!r}")
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if not parts or any(p == ".." for p in parts):
            raise InvalidPathError(f"Path traversal not allowed: {rel_path!r}")

        top = parts[0]
        if top == META_DIR or top.startswith("."):
            raise InvalidPathError(f"Direct access to hidden/meta path not allowed: {rel_path!r}")
        if top == "index.md":
            if len(parts) != 1:
                raise InvalidPathError(f"Invalid path under index.md: {rel_path!r}")
        elif top in LAYER_DIRS:
            if len(parts) < 2 and not allow_dir:
                raise InvalidPathError(f"Must specify a file inside {top}/: {rel_path!r}")
        else:
            raise InvalidPathError(
                f"Path must target index.md or one of {LAYER_DIRS}: {rel_path!r}"
            )

        canonical_rel = "/".join(parts)
        target = (self.root / canonical_rel).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise InvalidPathError(f"Path escapes store root: {rel_path!r}") from exc
        return canonical_rel, target

    def _check_rbac(self, canonical_rel: str, actor: str) -> None:
        self._validate_actor(actor)
        if canonical_rel.startswith("conventions/") and actor not in CONVENTIONS_WRITERS:
            raise PermissionDeniedError(
                f"Actor {actor!r} cannot write to read-only layer 'conventions/' "
                f"(allowed: {sorted(CONVENTIONS_WRITERS)})"
            )

    def read(self, rel_path: str) -> dict[str, Any]:
        """Read a file from the store and return its content and sha256."""
        canonical_rel, target = self.resolve_rel_path(rel_path)
        if not target.is_file():
            raise FileNotFoundError(f"Memory file not found: {canonical_rel}")
        raw = target.read_bytes()
        text = raw.decode("utf-8")
        return {
            "path": canonical_rel,
            "sha256": sha256_bytes(raw),
            "bytes": len(raw),
            "lines": len(text.splitlines()),
            "content": text,
        }

    def _append_provenance(self, record: ProvenanceRecord) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(asdict(record), ensure_ascii=False) + "\n"
        with self.provenance_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def _save_file_snapshot(
        self,
        version_id: str,
        canonical_rel: str,
        prev_bytes: bytes | None,
        new_bytes: bytes | None,
        record: ProvenanceRecord,
    ) -> None:
        vdir = self.versions_dir / version_id
        vdir.mkdir(parents=True, exist_ok=False)
        meta = {
            **asdict(record),
            "prev_existed": prev_bytes is not None,
            "new_existed": new_bytes is not None,
        }
        _atomic_write_bytes(vdir / "meta.json", json.dumps(meta, indent=2).encode("utf-8"))
        if prev_bytes is not None:
            _atomic_write_bytes(vdir / "prev.bin", prev_bytes)
        if new_bytes is not None:
            _atomic_write_bytes(vdir / "new.bin", new_bytes)

    def write(
        self,
        rel_path: str,
        content: str,
        *,
        actor: str = "worker",
        expected_sha256: str | None = None,
        reason: str = "",
        session_id: str = "",
        source_transcript: str = "",
    ) -> ProvenanceRecord:
        """Write a file with RBAC, index cap, optimistic concurrency, and immutable versioning."""
        canonical_rel, target = self.resolve_rel_path(rel_path)
        self._check_rbac(canonical_rel, actor)
        if canonical_rel == "index.md":
            validate_index_content(content)

        prev_bytes = target.read_bytes() if target.is_file() else None
        prev_sha = sha256_bytes(prev_bytes) if prev_bytes is not None else ""

        if expected_sha256 is not None:
            if expected_sha256 == "":
                if prev_bytes is not None:
                    raise ConcurrencyConflictError(
                        f"Create-only write failed: {canonical_rel} already exists (sha256={prev_sha})"
                    )
            elif expected_sha256 != prev_sha:
                raise ConcurrencyConflictError(
                    f"Concurrency conflict on {canonical_rel}: "
                    f"expected {expected_sha256}, actual {prev_sha or '<absent>'}"
                )

        new_bytes = content.encode("utf-8")
        new_sha = sha256_bytes(new_bytes)
        version_id = _new_version_id()
        record = ProvenanceRecord(
            timestamp=_utc_now(),
            version_id=version_id,
            actor=actor,
            session_id=session_id,
            source_transcript=source_transcript,
            path=canonical_rel,
            prev_sha256=prev_sha,
            new_sha256=new_sha,
            reason=reason,
            kind="file",
        )
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self._save_file_snapshot(version_id, canonical_rel, prev_bytes, new_bytes, record)
        _atomic_write_bytes(target, new_bytes)
        self._append_provenance(record)
        return record

    def edit(
        self,
        rel_path: str,
        old_text: str,
        new_text: str,
        *,
        actor: str = "worker",
        expected_sha256: str | None = None,
        reason: str = "",
        session_id: str = "",
        source_transcript: str = "",
        replace_all: bool = False,
    ) -> ProvenanceRecord:
        """Edit an existing file by replacing old_text with new_text safely."""
        canonical_rel, target = self.resolve_rel_path(rel_path)
        self._check_rbac(canonical_rel, actor)
        if not target.is_file():
            raise FileNotFoundError(f"Cannot edit missing file: {canonical_rel}")
        current_bytes = target.read_bytes()
        current_sha = sha256_bytes(current_bytes)
        if expected_sha256 is not None and expected_sha256 != current_sha:
            raise ConcurrencyConflictError(
                f"Concurrency conflict on {canonical_rel}: "
                f"expected {expected_sha256}, actual {current_sha}"
            )
        current_text = current_bytes.decode("utf-8")
        count = current_text.count(old_text)
        if count == 0:
            raise ValueError(f"Target text not found in {canonical_rel}")
        if count > 1 and not replace_all:
            raise ValueError(
                f"Target text appears {count} times in {canonical_rel}; pass replace_all=True or narrow target"
            )
        updated = current_text.replace(old_text, new_text) if replace_all else current_text.replace(old_text, new_text, 1)
        return self.write(
            canonical_rel,
            updated,
            actor=actor,
            expected_sha256=current_sha,
            reason=reason,
            session_id=session_id,
            source_transcript=source_transcript,
        )

    def snapshot_live_tree(
        self,
        *,
        actor: str = "dreamer",
        reason: str = "pre-promote snapshot",
        session_id: str = "",
        source_transcript: str = "",
        new_tree_sha256: str = "",
    ) -> ProvenanceRecord:
        """Capture an immutable full-store snapshot of the 4 layers for rollback."""
        self._validate_actor(actor)
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        prev_sha = compute_tree_sha256(self.root)
        version_id = _new_version_id()
        vdir = self.versions_dir / version_id
        prev_tree = vdir / "prev_tree"
        prev_tree.mkdir(parents=True, exist_ok=False)

        idx = self.root / "index.md"
        if idx.is_file():
            shutil.copy2(idx, prev_tree / "index.md")
        for layer in LAYER_DIRS:
            src_layer = self.root / layer
            dst_layer = prev_tree / layer
            if src_layer.is_dir():
                shutil.copytree(src_layer, dst_layer)
            else:
                dst_layer.mkdir(parents=True, exist_ok=True)

        record = ProvenanceRecord(
            timestamp=_utc_now(),
            version_id=version_id,
            actor=actor,
            session_id=session_id,
            source_transcript=source_transcript,
            path="*",
            prev_sha256=prev_sha,
            new_sha256=new_tree_sha256 or prev_sha,
            reason=reason,
            kind="promote",
        )
        _atomic_write_bytes(vdir / "meta.json", json.dumps(asdict(record), indent=2).encode("utf-8"))
        return record

    def record_provenance(self, record: ProvenanceRecord) -> None:
        """Append a pre-constructed ProvenanceRecord to the audit log."""
        self._append_provenance(record)

    def rollback(
        self,
        version_id: str,
        *,
        actor: str = "human",
        reason: str = "",
        session_id: str = "",
    ) -> ProvenanceRecord:
        """Restore the immutable pre-change snapshot of version_id and record provenance."""
        self._validate_actor(actor)
        if not version_id or "/" in version_id or "\\" in version_id or ".." in version_id:
            raise VersionNotFoundError(f"Invalid version_id: {version_id!r}")
        vdir = self.versions_dir / version_id
        meta_path = vdir / "meta.json"
        if not meta_path.is_file():
            raise VersionNotFoundError(f"Version not found: {version_id}")

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        kind = meta.get("kind", "file")
        rb_reason = reason or f"rollback {version_id}"

        if kind == "promote":
            if actor not in CONVENTIONS_WRITERS:
                raise PermissionDeniedError(
                    f"Actor {actor!r} cannot roll back full-store promotion {version_id}"
                )
            prev_tree = vdir / "prev_tree"
            if not prev_tree.is_dir():
                raise VersionNotFoundError(f"Missing prev_tree snapshot for {version_id}")
            current_tree_sha = compute_tree_sha256(self.root)
            # Replace live 4 layers with prev_tree snapshot.
            prev_idx = prev_tree / "index.md"
            live_idx = self.root / "index.md"
            if prev_idx.is_file():
                _atomic_write_bytes(live_idx, prev_idx.read_bytes())
            elif live_idx.exists():
                live_idx.unlink()
            for layer in LAYER_DIRS:
                live_layer = self.root / layer
                snap_layer = prev_tree / layer
                tmp_layer = self.root / f".tmp-rb-{layer}-{uuid.uuid4().hex[:6]}"
                if snap_layer.is_dir():
                    shutil.copytree(snap_layer, tmp_layer)
                else:
                    tmp_layer.mkdir(parents=True, exist_ok=True)
                old_layer = self.root / f".old-rb-{layer}-{uuid.uuid4().hex[:6]}"
                if live_layer.exists():
                    os.replace(live_layer, old_layer)
                os.replace(tmp_layer, live_layer)
                if old_layer.exists():
                    shutil.rmtree(old_layer, ignore_errors=True)
            restored_sha = compute_tree_sha256(self.root)
            rb_record = ProvenanceRecord(
                timestamp=_utc_now(),
                version_id=_new_version_id(),
                actor=actor,
                session_id=session_id,
                source_transcript="",
                path="*",
                prev_sha256=current_tree_sha,
                new_sha256=restored_sha,
                reason=rb_reason,
                kind="rollback",
            )
            self._append_provenance(rb_record)
            return rb_record

        rel_path = meta["path"]
        canonical_rel, target = self.resolve_rel_path(rel_path)
        self._check_rbac(canonical_rel, actor)
        current_bytes = target.read_bytes() if target.is_file() else None
        current_sha = sha256_bytes(current_bytes) if current_bytes is not None else ""

        prev_existed = bool(meta.get("prev_existed"))
        prev_bin = vdir / "prev.bin"
        if prev_existed:
            if not prev_bin.is_file():
                raise VersionNotFoundError(f"Missing prev.bin snapshot for {version_id}")
            restored_bytes = prev_bin.read_bytes()
            if canonical_rel == "index.md":
                validate_index_content(restored_bytes.decode("utf-8"))
            restored_sha = sha256_bytes(restored_bytes)
            rb_vid = _new_version_id()
            rb_record = ProvenanceRecord(
                timestamp=_utc_now(),
                version_id=rb_vid,
                actor=actor,
                session_id=session_id,
                source_transcript="",
                path=canonical_rel,
                prev_sha256=current_sha,
                new_sha256=restored_sha,
                reason=rb_reason,
                kind="rollback",
            )
            self._save_file_snapshot(rb_vid, canonical_rel, current_bytes, restored_bytes, rb_record)
            _atomic_write_bytes(target, restored_bytes)
            self._append_provenance(rb_record)
            return rb_record

        # File did not exist before version_id: remove it.
        rb_vid = _new_version_id()
        rb_record = ProvenanceRecord(
            timestamp=_utc_now(),
            version_id=rb_vid,
            actor=actor,
            session_id=session_id,
            source_transcript="",
            path=canonical_rel,
            prev_sha256=current_sha,
            new_sha256="",
            reason=rb_reason,
            kind="rollback",
        )
        self._save_file_snapshot(rb_vid, canonical_rel, current_bytes, None, rb_record)
        if target.is_file():
            target.unlink()
        self._append_provenance(rb_record)
        return rb_record

    def history(self, *, limit: int = 50, path: str | None = None) -> list[dict[str, Any]]:
        """Read append-only provenance records (newest first)."""
        if not self.provenance_path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for raw_line in self.provenance_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if path and item.get("path") != path:
                continue
            entries.append(item)
        entries.reverse()
        return entries[:limit] if limit > 0 else entries

    def search(
        self,
        query: str,
        *,
        scope: str | None = None,
        regex: bool = False,
        case_sensitive: bool = False,
    ) -> list[SearchMatch]:
        """Fast substring or regex search across markdown files with line numbers."""
        if not query:
            return []
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern = re.compile(query if regex else re.escape(query), flags)

        files: list[Path] = []
        if scope is None or scope == "":
            idx = self.root / "index.md"
            if idx.is_file():
                files.append(idx)
            for layer in LAYER_DIRS:
                ldir = self.root / layer
                if ldir.is_dir():
                    files.extend(sorted(p for p in ldir.rglob("*.md") if p.is_file()))
        elif scope in ("index", "index.md"):
            idx = self.root / "index.md"
            if idx.is_file():
                files.append(idx)
        else:
            canonical_rel, target = self.resolve_rel_path(scope, allow_dir=True)
            if target.is_file():
                files.append(target)
            elif target.is_dir():
                files.extend(sorted(p for p in target.rglob("*.md") if p.is_file()))

        matches: list[SearchMatch] = []
        for file_path in files:
            rel = file_path.relative_to(self.root).as_posix()
            try:
                text = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(SearchMatch(path=rel, line=lineno, text=line))
        return matches

    def status(self) -> dict[str, Any]:
        """Summarize store health, layer counts, index cap usage, and version count."""
        idx_path = self.root / "index.md"
        idx_exists = idx_path.is_file()
        idx_bytes = idx_path.stat().st_size if idx_exists else 0
        idx_lines = len(idx_path.read_text(encoding="utf-8").splitlines()) if idx_exists else 0
        idx_sha = sha256_bytes(idx_path.read_bytes()) if idx_exists else ""

        layers: dict[str, dict[str, int]] = {}
        for layer in LAYER_DIRS:
            ldir = self.root / layer
            if ldir.is_dir():
                md_files = [p for p in ldir.rglob("*.md") if p.is_file()]
                total_bytes = sum(p.stat().st_size for p in md_files)
                layers[layer] = {"files": len(md_files), "bytes": total_bytes}
            else:
                layers[layer] = {"files": 0, "bytes": 0}

        prov_count = 0
        if self.provenance_path.is_file():
            prov_count = sum(
                1 for ln in self.provenance_path.read_text(encoding="utf-8").splitlines() if ln.strip()
            )
        return {
            "root": str(self.root),
            "initialized": idx_exists and all((self.root / d).is_dir() for d in LAYER_DIRS),
            "index": {
                "exists": idx_exists,
                "lines": idx_lines,
                "max_lines": MAX_INDEX_LINES,
                "bytes": idx_bytes,
                "max_bytes": MAX_INDEX_BYTES,
                "sha256": idx_sha,
            },
            "layers": layers,
            "provenance_entries": prov_count,
        }
