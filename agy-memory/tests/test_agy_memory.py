"""Comprehensive tests for agy-memory store, dreaming engine, CLI, and AGY hooks."""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PLUGIN_ROOT / "src"
BIN_PATH = PLUGIN_ROOT / "bin" / "agy-memory"
HOOKS_DIR = PLUGIN_ROOT / "hooks"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agy_memory import (  # noqa: E402
    MAX_INDEX_BYTES,
    MAX_INDEX_LINES,
    ConcurrencyConflictError,
    DreamVerificationError,
    IndexBloatError,
    InvalidPathError,
    MemoryStore,
    PermissionDeniedError,
    VersionNotFoundError,
    extract_transcript_signals,
    promote_stage,
    stage_dream,
    verify_stage,
)


# ---------------------------------------------------------------------------
# Plugin manifest, hooks.json, and rules/AGENTS.md checks
# ---------------------------------------------------------------------------


def test_plugin_manifest_and_rules():
    manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "memory"
    assert manifest["displayName"] == "Agent Memory & Dreaming"
    assert manifest["license"] == "MIT"
    assert isinstance(manifest["suggestedPrompts"], list) and manifest["suggestedPrompts"]

    hooks_cfg = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
    assert "agy-memory" in hooks_cfg
    assert "SessionStart" in hooks_cfg["agy-memory"]
    assert "PostToolUse" in hooks_cfg["agy-memory"]
    assert "Stop" in hooks_cfg["agy-memory"]

    rules_text = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    lines = rules_text.splitlines()
    assert len(lines) <= 12, f"rules/AGENTS.md too long: {len(lines)} lines"
    assert len(rules_text.split()) <= 160, "rules/AGENTS.md should stay under ~200 tokens"
    for keyword in ("index.md", "conventions/", "notes/", "wiki/", "agy-memory"):
        assert keyword in rules_text


# ---------------------------------------------------------------------------
# 4-layer store operations & production guardrails
# ---------------------------------------------------------------------------


def test_store_init_read_write_edit_search(tmp_path: Path):
    store = MemoryStore(tmp_path / "mem")
    st = store.init()
    assert st["initialized"] is True
    assert st["index"]["exists"] is True

    rec1 = store.write(
        "notes/build-trap.md",
        "# Build Trap\n\nAlways pass `--locked` to avoid stale lockfile drift.\n",
        actor="worker",
        expected_sha256="",
        reason="Verified CI failure fix",
        session_id="sess-1",
    )
    assert rec1.prev_sha256 == ""
    assert rec1.new_sha256

    read1 = store.read("notes/build-trap.md")
    assert read1["sha256"] == rec1.new_sha256
    assert "--locked" in read1["content"]

    rec2 = store.edit(
        "notes/build-trap.md",
        "--locked",
        "--frozen",
        actor="worker",
        expected_sha256=rec1.new_sha256,
        reason="Updated flag name",
    )
    assert rec2.prev_sha256 == rec1.new_sha256
    assert "--frozen" in store.read("notes/build-trap.md")["content"]

    matches = store.search("frozen", scope="notes")
    assert len(matches) == 1
    assert matches[0].path == "notes/build-trap.md"
    assert matches[0].line == 3

    regex_matches = store.search(r"lockfile\s+drift", regex=True)
    assert len(regex_matches) == 1


def test_store_optimistic_concurrency_guard(tmp_path: Path):
    store = MemoryStore(tmp_path / "mem")
    store.init()
    rec = store.write("notes/a.md", "v1\n", expected_sha256="")

    # Create-only fails if file already exists.
    with pytest.raises(ConcurrencyConflictError):
        store.write("notes/a.md", "v2\n", expected_sha256="")

    # Stale hash fails on write and edit.
    with pytest.raises(ConcurrencyConflictError):
        store.write("notes/a.md", "v2\n", expected_sha256="deadbeef")

    with pytest.raises(ConcurrencyConflictError):
        store.edit("notes/a.md", "v1", "v2", expected_sha256="deadbeef")

    # Correct hash succeeds.
    rec2 = store.write("notes/a.md", "v2\n", expected_sha256=rec.new_sha256)
    assert store.read("notes/a.md")["sha256"] == rec2.new_sha256


def test_store_rbac_conventions_guard(tmp_path: Path):
    store = MemoryStore(tmp_path / "mem")
    store.init()

    with pytest.raises(PermissionDeniedError):
        store.write("conventions/style.md", "# Style\n", actor="worker")

    rec_d = store.write("conventions/style.md", "# Style\n", actor="dreamer")
    assert rec_d.actor == "dreamer"

    with pytest.raises(PermissionDeniedError):
        store.edit("conventions/style.md", "Style", "Code Style", actor="worker")

    rec_h = store.edit("conventions/style.md", "Style", "Code Style", actor="human")
    assert rec_h.actor == "human"


def test_store_index_caps_and_path_traversal(tmp_path: Path):
    store = MemoryStore(tmp_path / "mem")
    store.init()

    too_many_lines = "\n".join(f"- line {i}" for i in range(MAX_INDEX_LINES + 1))
    with pytest.raises(IndexBloatError):
        store.write("index.md", too_many_lines, actor="dreamer")

    too_many_bytes = "x" * (MAX_INDEX_BYTES + 10)
    with pytest.raises(IndexBloatError):
        store.write("index.md", too_many_bytes, actor="dreamer")

    for bad_path in (
        "../escape.md",
        "notes/../../escape.md",
        "/etc/passwd",
        ".meta/provenance.jsonl",
        "unknown/file.md",
        "notes/",
    ):
        with pytest.raises(InvalidPathError):
            store.write(bad_path, "nope", actor="human")


def test_store_rollback_and_provenance(tmp_path: Path):
    store = MemoryStore(tmp_path / "mem")
    store.init()

    rec_create = store.write("notes/trap.md", "initial\n", actor="worker", reason="create")
    rec_update = store.write(
        "notes/trap.md",
        "updated\n",
        actor="worker",
        expected_sha256=rec_create.new_sha256,
        reason="update",
    )
    assert store.read("notes/trap.md")["content"] == "updated\n"

    # Rollback update -> restores "initial\n"
    rb1 = store.rollback(rec_update.version_id, actor="human")
    assert store.read("notes/trap.md")["content"] == "initial\n"
    assert rb1.new_sha256 == rec_create.new_sha256

    # Rollback creation -> removes file
    rb2 = store.rollback(rec_create.version_id, actor="human")
    assert rb2.new_sha256 == ""
    with pytest.raises(FileNotFoundError):
        store.read("notes/trap.md")

    hist = store.history(limit=10)
    assert len(hist) == 4
    assert hist[0]["kind"] == "rollback"
    assert hist[-1]["version_id"] == rec_create.version_id

    with pytest.raises(VersionNotFoundError):
        store.rollback("nonexistent-version")


# ---------------------------------------------------------------------------
# Out-of-band dreaming engine
# ---------------------------------------------------------------------------


def test_dream_extract_transcript_signals(tmp_path: Path):
    # Transcript 1: AGY-style records with a 3-error streak and a user correction.
    t1 = tmp_path / "session-alpha.jsonl"
    t1_records = [
        {"type": "user_input", "userInput": "Run the test suite"},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}, "error": "ModuleNotFoundError: foo"},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}, "error": "ModuleNotFoundError: foo"},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}, "error": "exit status 2"},
        {"type": "user_input", "userInput": "No, don't run bare pytest; use uv run pytest instead."},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "uv run pytest"}}, "error": ""},
    ]
    t1.write_text("\n".join(json.dumps(r) for r in t1_records) + "\n", encoding="utf-8")

    # Transcript 2: Generic {role, content, tool_calls, error} format.
    t2 = tmp_path / "session-beta.jsonl"
    t2_records = [
        {"role": "user", "content": "Actually, never edit generated files directly."},
        {
            "role": "assistant",
            "tool_calls": [
                {"name": "run_command", "args": {"CommandLine": "pytest tests/"}, "error": "ModuleNotFoundError: foo"}
            ],
        },
    ]
    t2.write_text("\n".join(json.dumps(r) for r in t2_records) + "\n", encoding="utf-8")

    signals = extract_transcript_signals([t1, t2])
    assert signals["transcripts_scanned"] == 2
    assert signals["total_tool_errors"] == 4
    assert len(signals["failure_streaks"]) == 1
    assert signals["failure_streaks"][0]["length"] == 3
    assert signals["failure_streaks"][0]["transcript_id"] == "session-alpha"

    assert len(signals["repeated_tool_errors"]) == 1
    top_err = signals["repeated_tool_errors"][0]
    assert top_err["count"] == 3
    assert top_err["prevalence"] == 2
    assert top_err["transcript_ids"] == ["session-alpha", "session-beta"]

    assert len(signals["user_corrections"]) == 2
    assert signals["failing_targets"][0]["target"] == "pytest tests/"
    assert signals["failing_targets"][0]["count"] == 4


def test_dream_stage_verify_promote_and_rollback(tmp_path: Path):
    live = tmp_path / "live"
    stage = tmp_path / "stage"
    store = MemoryStore(live)
    store.init()
    store.write("notes/uv-pytest.md", "# UV Pytest\n\nAlways run `uv run pytest`.\n", actor="worker")

    staged = stage_dream(live, stage)
    assert staged["files_copied"] >= 2

    # Mutate staged copy cleanly: add wiki page and link it from index.md.
    (stage / "wiki" / "testing.md").write_text(
        "# Testing\n\nSee [uv-pytest](../notes/uv-pytest.md).\n", encoding="utf-8"
    )
    (stage / "index.md").write_text(
        "# Agent Memory Index\n\n- [Testing Wiki](wiki/testing.md)\n", encoding="utf-8"
    )

    report = verify_stage(live, stage)
    assert report["passed"] is True
    assert "wiki/testing.md" in report["stats"]["files_added"]
    assert "index.md" in report["stats"]["files_modified"]
    assert "+# Testing" in report["diff"]

    # Promote fails closed for worker actor.
    with pytest.raises(PermissionDeniedError):
        promote_stage(live, stage, actor="worker")

    promo = promote_stage(live, stage, actor="dreamer", evidence="Consolidated testing wiki")
    assert promo["promoted"] is True
    assert (live / "wiki" / "testing.md").is_file()
    assert "Testing Wiki" in (live / "index.md").read_text(encoding="utf-8")

    # Full-store rollback restores pre-promotion state.
    store.rollback(promo["version_id"], actor="human")
    assert not (live / "wiki" / "testing.md").exists()
    assert "Testing Wiki" not in (live / "index.md").read_text(encoding="utf-8")


def test_dream_verify_gates_broken_links_cap_and_bloat(tmp_path: Path):
    live = tmp_path / "live"
    stage = tmp_path / "stage"
    store = MemoryStore(live)
    store.init()
    store.write("notes/small.md", "Small note.\n", actor="worker")
    stage_dream(live, stage)

    # 1. Broken relative link in index.md -> fail closed on promote.
    (stage / "index.md").write_text("# Index\n\n- [Missing](wiki/does-not-exist.md)\n", encoding="utf-8")
    rep_link = verify_stage(live, stage)
    assert rep_link["passed"] is False
    assert any(i["gate"] == "broken_link" for i in rep_link["issues"])
    with pytest.raises(DreamVerificationError):
        promote_stage(live, stage, actor="dreamer")

    # 2. Borges-map bloat guard: wiki >> notes.
    (stage / "index.md").write_text("# Index\n\n- [Huge](wiki/huge.md)\n", encoding="utf-8")
    (stage / "wiki" / "huge.md").write_text("verbose " * 600, encoding="utf-8")
    rep_bloat = verify_stage(live, stage)
    assert rep_bloat["passed"] is False
    assert any(i["gate"] == "borges_map_bloat" for i in rep_bloat["issues"])

    # 3. Index cap overflow.
    (stage / "wiki" / "huge.md").unlink()
    (stage / "index.md").write_text("\n".join(f"line {i}" for i in range(205)), encoding="utf-8")
    rep_cap = verify_stage(live, stage)
    assert rep_cap["passed"] is False
    assert any(i["gate"] == "index_cap" for i in rep_cap["issues"])


# ---------------------------------------------------------------------------
# CLI smoke test (including symlink invocation from another CWD)
# ---------------------------------------------------------------------------


def test_cli_smoke_via_symlink(tmp_path: Path):
    mem_dir = tmp_path / "mem"
    link_path = tmp_path / "agy-memory-link"
    link_path.symlink_to(BIN_PATH)
    env = {**os.environ, "AGY_MEMORY_DIR": str(mem_dir)}

    def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(link_path), *args],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    r_init = run_cli("init")
    assert r_init.returncode == 0, r_init.stderr
    assert json.loads(r_init.stdout)["initialized"] is True

    r_write = run_cli(
        "write",
        "notes/cli-test.md",
        "--content",
        "# CLI Test\nRule verified.\n",
        "--expected-sha256",
        "",
        "--reason",
        "smoke",
    )
    assert r_write.returncode == 0, r_write.stderr
    rec = json.loads(r_write.stdout)

    r_search = run_cli("search", "Rule verified", "--scope", "notes")
    assert r_search.returncode == 0
    assert len(json.loads(r_search.stdout)) == 1

    r_hist = run_cli("history", "--limit", "5")
    assert r_hist.returncode == 0
    assert json.loads(r_hist.stdout)[0]["version_id"] == rec["version_id"]

    r_rb = run_cli("rollback", rec["version_id"], "--actor", "human")
    assert r_rb.returncode == 0


# ---------------------------------------------------------------------------
# In-band AGY Hooks (behavior, fail-open, and <50ms latency)
# ---------------------------------------------------------------------------


def _run_hook(script: str, payload: str | dict, env: dict[str, str]) -> tuple[dict, float]:
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(HOOKS_DIR / script)],
        input=raw_in,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert proc.returncode == 0, f"{script} failed: {proc.stderr}"
    return json.loads(proc.stdout), elapsed_ms


def test_session_start_hook(tmp_path: Path):
    mem_dir = tmp_path / "mem"
    env = {**os.environ, "AGY_MEMORY_DIR": str(mem_dir)}

    # Absent index.md -> {}
    out, _ = _run_hook("session_start.py", {"conversationId": "c1"}, env)
    assert out == {}

    # Malformed stdin -> fail-open {}
    out_bad, _ = _run_hook("session_start.py", "{not-json", env)
    assert out_bad == {}

    # Present index.md -> injected with purpose framing
    store = MemoryStore(mem_dir)
    store.init()
    out_ok, _ = _run_hook("session_start.py", {"conversationId": "c1"}, env)
    msg = out_ok["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "durable strategies" in msg
    assert "# Agent Memory Index" in msg

    # Oversized index.md is hard-capped
    (mem_dir / "index.md").write_text("\n".join(f"row {i}" for i in range(250)), encoding="utf-8")
    out_cap, _ = _run_hook("session_start.py", {"conversationId": "c1"}, env)
    capped_msg = out_cap["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[truncated to 200L/25KB cap]" in capped_msg


def test_post_tool_use_and_stop_hooks(tmp_path: Path):
    state_dir = tmp_path / "hook-state"
    env = {**os.environ, "AGY_MEMORY_HOOK_STATE_DIR": str(state_dir)}
    cid = "conv-loop-test"

    # Malformed stdin -> fail-open
    out_bad, _ = _run_hook("post_tool_use.py", "not-json", env)
    assert out_bad == {}

    # 1st & 2nd error -> silent
    fail_payload = {
        "conversationId": cid,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "false"}},
        "error": "exit status 1",
    }
    out1, _ = _run_hook("post_tool_use.py", fail_payload, env)
    out2, _ = _run_hook("post_tool_use.py", fail_payload, env)
    assert out1 == {}
    assert out2 == {}

    # 3rd consecutive error -> loop-breaker nudge
    out3, _ = _run_hook("post_tool_use.py", fail_payload, env)
    nudge = out3["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "<SYSTEM_MESSAGE>" in nudge
    assert "3 consecutive tool errors" in nudge
    assert "identical failing call repeated" in nudge

    # Success resets streak
    ok_payload = {
        "conversationId": cid,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "true"}},
    }
    out_ok, _ = _run_hook("post_tool_use.py", ok_payload, env)
    assert out_ok == {}
    # Next single error should NOT fire nudge
    out4, _ = _run_hook("post_tool_use.py", fail_payload, env)
    assert out4 == {}

    # Stop hook: total_errors >= 2 -> nudges once
    stop_payload = {"conversationId": cid, "terminationReason": "NO_TOOL_CALL", "continuationActive": False}
    stop1, _ = _run_hook("stop.py", stop_payload, env)
    assert stop1["decision"] == "continue"
    assert "Salience check" in stop1["reason"]

    # Second Stop in same session -> silent
    stop2, _ = _run_hook("stop.py", stop_payload, env)
    assert stop2 == {}

    # Clean session (no errors) -> completely silent
    stop_clean, _ = _run_hook(
        "stop.py",
        {"conversationId": "clean-conv", "terminationReason": "NO_TOOL_CALL", "continuationActive": False},
        env,
    )
    assert stop_clean == {}

    # continuationActive=True -> always silent even with >=2 errors
    cid2 = "conv-cont"
    _run_hook("post_tool_use.py", {**fail_payload, "conversationId": cid2}, env)
    _run_hook("post_tool_use.py", {**fail_payload, "conversationId": cid2}, env)
    stop_cont, _ = _run_hook(
        "stop.py",
        {"conversationId": cid2, "terminationReason": "NO_TOOL_CALL", "continuationActive": True},
        env,
    )
    assert stop_cont == {}


def test_hooks_latency_under_50ms(tmp_path: Path):
    mem_dir = tmp_path / "mem"
    state_dir = tmp_path / "hook-state"
    MemoryStore(mem_dir).init()
    env = {
        **os.environ,
        "AGY_MEMORY_DIR": str(mem_dir),
        "AGY_MEMORY_HOOK_STATE_DIR": str(state_dir),
    }

    # Warm up OS page cache, then verify median execution time < 50ms for all 3 hooks.
    cases = [
        ("session_start.py", {"conversationId": "lat-1"}),
        ("post_tool_use.py", {"conversationId": "lat-1", "toolCall": {"name": "read_file", "args": {}}}),
        ("stop.py", {"conversationId": "lat-1", "terminationReason": "NO_TOOL_CALL"}),
    ]
    for script, payload in cases:
        _run_hook(script, payload, env)  # warmup
        samples = [_run_hook(script, payload, env)[1] for _ in range(5)]
        med = statistics.median(samples)
        assert med < 50.0, f"{script} median latency {med:.1f}ms exceeded 50ms (samples={samples})"
