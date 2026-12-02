"""Agent Memory & Dreaming: 4-layer filesystem-as-memory store and dreaming engine."""

from .store import (
    DEFAULT_MEMORY_DIR,
    MAX_INDEX_BYTES,
    MAX_INDEX_LINES,
    VALID_ACTORS,
    ConcurrencyConflictError,
    IndexBloatError,
    InvalidPathError,
    MemoryError,
    MemoryStore,
    PermissionDeniedError,
    VersionNotFoundError,
    default_memory_root,
)
from .dream import (
    DreamVerificationError,
    extract_transcript_signals,
    promote_stage,
    stage_dream,
    verify_stage,
)

__all__ = [
    "DEFAULT_MEMORY_DIR",
    "MAX_INDEX_BYTES",
    "MAX_INDEX_LINES",
    "VALID_ACTORS",
    "MemoryError",
    "ConcurrencyConflictError",
    "PermissionDeniedError",
    "IndexBloatError",
    "InvalidPathError",
    "VersionNotFoundError",
    "DreamVerificationError",
    "MemoryStore",
    "default_memory_root",
    "stage_dream",
    "extract_transcript_signals",
    "verify_stage",
    "promote_stage",
]
