# Agent Memory & Dreaming (`agy-memory`)

A self-contained, zero-external-dependency Python Antigravity (AGY) plugin implementing a **4-layer filesystem-as-memory** store, production harness guardrails, in-band lifecycle hooks, and an out-of-band **dreaming** consolidation pipeline.

## Architecture

### 4-Layer Filesystem Store (`$AGY_MEMORY_DIR`, default `~/.agents/memory`)

| Layer | Purpose | Access Control |
|---|---|---|
| `index.md` | Tiny, preemptively injected map loaded on `SessionStart` | Hard-capped at **200 lines** and **25,600 bytes** |
| `conventions/` | Durable norms and verified invariants | **Read-only** for `worker`; writable only by `dreamer` or `human` |
| `notes/` | In-band agent capture (verified rules, evidence, trap warnings) | Read-write (`worker`, `dreamer`, `human`) |
| `wiki/` | Synthesized cross-linked topic pages produced during dreaming | Read-write, guarded against Borges-map bloat |
| `.meta/` | Immutable snapshots (`.meta/versions/`) & append-only audit log (`.meta/provenance.jsonl`) | Managed by store engine |

### Production Guardrails

- **Optimistic concurrency (`sha256`)**: `write` and `edit` accept `expected_sha256` (`""` for create-only). Mismatches fail closed with `ConcurrencyConflictError`.
- **RBAC scope enforcement**: Workers cannot mutate `conventions/` (`PermissionDeniedError`).
- **Index bloat & path safety**: `index.md` is strictly bounded (`IndexBloatError`); path traversal outside the store root is rejected (`InvalidPathError`).
- **Immutable versions & rollback**: Every mutation snapshots the previous state into `.meta/versions/` and appends a structured record to `.meta/provenance.jsonl`. `rollback <version_id>` restores any prior snapshot and logs its own provenance entry.

### Out-of-Band Dreaming Pipeline

Consolidate noisy in-band notes and session transcripts offline without risking live memory corruption:

1. **Stage**: `agy-memory dream stage --stage-dir /tmp/dream-stage` clones `$MEM -> $MEM_OUT`.
2. **Extract**: `agy-memory dream extract transcript1.jsonl transcript2.jsonl` mines repeated tool errors, failure streaks (`>=3` consecutive errors), user corrections, and high-frequency failing commands/paths with prevalence counts.
3. **Verify**: `agy-memory dream verify --stage-dir /tmp/dream-stage` enforces `index.md` caps, checks all relative markdown links in `index.md` and `wiki/`, checks the Borges-map bloat guard, and emits an evidence-backed unified diff report.
4. **Promote**: `agy-memory dream promote --stage-dir /tmp/dream-stage` runs verification gates (failing closed on any error), snapshots the live store for rollback, atomically swaps `$MEM_OUT -> $MEM`, and appends provenance.

### In-Band Lifecycle Hooks (`hooks.json`)

- **`SessionStart`** (`hooks/session_start.py`): Injects `$AGY_MEMORY_DIR/index.md` (capped at 200 lines / 25KB) with concise purpose framing when present and non-empty.
- **`PostToolUse`** (`hooks/post_tool_use.py`): Tracks per-session consecutive tool failures under `/tmp/agy-memory-hooks/<session_id>.json`. At streak `>= 3` (or repeated identical failing calls), injects a reflection & loop-breaker nudge; resets on success.
- **`Stop`** (`hooks/stop.py`): Salience-gated reflection check—fires once per session only when `>= 2` tool failures occurred and `continuationActive` is false; completely silent on clean turns.

All hooks are pure stdlib Python, fail-open on malformed input, and execute in `<50ms`.

## CLI Quick Reference

```bash
agy-memory init
agy-memory status
agy-memory write notes/ci-trap.md --content "..." --expected-sha256 "" --reason "Capture verified CI trap"
agy-memory edit notes/ci-trap.md --old "old text" --new "new text" --expected-sha256 <sha>
agy-memory read index.md
agy-memory search "timeout" --scope notes
agy-memory history --limit 10
agy-memory rollback <version_id>
agy-memory dream stage --stage-dir /tmp/dream-stage
agy-memory dream extract path/to/transcript.jsonl
agy-memory dream verify --stage-dir /tmp/dream-stage
agy-memory dream promote --stage-dir /tmp/dream-stage --evidence "Consolidated 3 transcripts"
```

## Testing

```bash
uv run --with pytest pytest tests/test_agy_memory.py
```
