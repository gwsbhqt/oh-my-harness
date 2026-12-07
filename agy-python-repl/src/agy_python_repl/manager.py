"""Multi-kernel session manager for Antigravity Python REPL."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import io
import json
import tokenize
import os
import re
import sys
import tempfile
import time
from contextlib import AsyncExitStack, suppress
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, BinaryIO

import python_repl_core
from python_repl_core.kernel_client import CellResult, KernelClient, KernelProtocolError
from python_repl_core.output_budget import bound_text
from python_repl_core.skill_dependencies import PREPARE_TIMEOUT_SECONDS
from python_repl_core.skill_discovery import SkillEntry, discover_python_skills
from python_repl_core.snapshot_store import (
    SnapshotPair, compact_snapshot, filter_actionable_skipped, read_manifest, reset_snapshot, resolve_snapshot,
    try_publish_prepared_snapshot,
)

from .bootstrap import REUSE_HINT_MIME, SKILL_RETRY_MIME, SNAPSHOT_BUILTINS
from .display import OVERFLOW_TEXT_BYTES, SUMMARY_BYTES, render_run_code, summarize_restored_names
from .health import write_server_health
from .snapshot_paths import NAMED_DIR, flat_names, has_snapshot, kernel_identity, named_storage, snapshot_paths


_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_LEGACY_NAME_WARNING = (
    "This flat snapshot was opened by its exact disk spelling. Its original kernel name was not recorded."
)


def _name_warning(name: str, storage: Path) -> dict[str, str]:
    if storage.parent == Path(".") and name != "default" and not _UUID.fullmatch(name):
        return {"legacy_name_warning": _LEGACY_NAME_WARNING}
    return {}


_CONTROL_TIMEOUT_SECONDS = 30.0
_BOOTSTRAP_REPORT_MIME = "application/vnd.agy-python-repl.bootstrap+json"
_IDLE_BLOCKERS_MIME = "application/vnd.agy-python-repl.idle-blockers+json"
_BUILTIN_SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
_SNAPSHOT_PROTECTION_MESSAGE = (
    "Saving is paused because the previous snapshot could not be fully restored. "
    "Retry restore once its dependencies are available, or reset to discard that snapshot. "
    'Pass existing variable names to save_copy, e.g. await repl.save_copy("rows") if rows is in this kernel. The receipt gives the copy ID.'
)


# Keep inline tool replies compact so large file dumps stay local instead of inflating chat cache.
_HOST_TEXT_BYTES = 8 * 1024
_HISTORY_CAPACITY = 100
_OVERVIEW_HISTORY_LIMIT = 20


def _compact_cell_hint(code: str) -> str | None:
    comments = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.COMMENT:
                comments += 1
    except (tokenize.TokenError, IndentationError):
        return None
    lines = code.splitlines()
    blank_lines = sum(1 for line in lines if not line.strip())
    if comments >= 1 or blank_lines >= 2 or (blank_lines >= 1 and len(lines) < 20):
        return "Style: omit # comments and blank lines in run cells."
    return None


def _json_text(value: Any, *, indent: int | None = None) -> str:
    if indent is None:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False, indent=indent)


def _json_bytes(value: Any) -> int:
    return len(_json_text(value).encode("utf-8", errors="replace"))


def _fits_output(receipt: dict[str, Any], text_budget: int, json_budget: int | None = None) -> bool:
    j_budget = text_budget if json_budget is None else json_budget
    return (
        _json_bytes(receipt) <= j_budget
        and len(render_run_code(receipt).encode("utf-8", errors="replace")) <= text_budget
    )


def _summarize_clean_restore(report: Any) -> dict[str, Any] | None:
    if not isinstance(report, dict) or report.get("status") != "ok" or report.get("restored") is not True:
        return None
    ordinary = {"status", "restored", "restored_names", "saved_names", "timestamp", "snapshot_path"}
    if any(value for key, value in report.items() if key not in ordinary):
        return None
    names, saved = report.get("restored_names"), report.get("saved_names")
    if not isinstance(names, list) or not isinstance(saved, list) or len(names) != len(saved):
        return None
    if not all(isinstance(name, str) for group in (names, saved) for name in group):
        return None
    if names != saved and sorted(names) != sorted(saved):
        return None
    summary = {k: v for k, v in report.items() if k not in {"restored_names", "saved_names"}}
    return summary | summarize_restored_names(names)


def _output_receipt(
    metadata: dict[str, Any], res: CellResult, directory: Path, max_chars: int
) -> dict[str, Any]:
    channels = {name: text for name, text in (
        ("stdout", res.stdout), ("stderr", res.stderr), ("result", res.result)
    ) if text is not None and (text or name == "result")}
    limits = {"stdout": max_chars, "stderr": max(4000, max_chars // 2), "result": max_chars}
    raw = metadata | channels
    large_output = sum(map(len, channels.values())) > _HOST_TEXT_BYTES
    large_metadata = _json_bytes(metadata) > SUMMARY_BYTES
    over_budget = large_output or large_metadata or not _fits_output(raw, _HOST_TEXT_BYTES)
    if over_budget and (summary := _summarize_clean_restore(metadata.get("restored"))) is not None:
        metadata = {**metadata, "restored": summary}
        raw = metadata | channels
        large_metadata = _json_bytes(metadata) > SUMMARY_BYTES
        over_budget = large_output or large_metadata or not _fits_output(raw, _HOST_TEXT_BYTES)
    if not over_budget and not any(0 < limits[name] < len(text) for name, text in channels.items()):
        return raw

    captures: dict[str, tuple[str, str]] = {}
    if _json_bytes(metadata) > SUMMARY_BYTES // 2:
        captures["details"] = ("json", _json_text(metadata, indent=2))
        metadata = metadata.copy()
        for key, value in metadata.items():
            if key in {"snapshot_skipped_example", "snapshot_manifest"}:
                continue  # The bounded example and the usable manifest path belong in the inline receipt.
            if isinstance(value, dict):
                # Keep the error or restore outcome inline. The capture retains full diagnostics.
                metadata[key] = {
                    field: bound_text(item, max_chars=320).text if isinstance(item, str) else item
                    for field, item in value.items()
                    if field in {"ename", "evalue", "status", "restored", "reason", "shadowed_bindings", "binding_warning", "copy_scope_warning"}
                }
                if key == "restored" and isinstance(names := value.get("restored_names"), list):
                    metadata[key].update(summarize_restored_names(names))
            elif isinstance(value, str):
                metadata[key] = bound_text(value, max_chars=320).text
        metadata["details_truncated"] = True

    saved: dict[str, str] = {}
    errors: dict[str, str] = {}

    def _capture_path(name: str, extension: str) -> Path:
        return directory / f"{res.cell_id}_{name}.{extension}"

    def _spill(name: str, extension: str, text: str) -> None:
        if name in saved or name in errors:
            return
        path = _capture_path(name, extension)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            errors[name] = bound_text(str(exc), max_chars=320).text
        else:
            saved[name] = str(path)

    for name, (extension, text) in captures.items():
        _spill(name, extension, text)

    def _build_receipt(cap_val: int, *, simulate: bool) -> tuple[dict[str, Any], list[tuple[str, str]]]:
        previews: dict[str, str] = {}
        needed_spills: list[tuple[str, str]] = []
        sim_files: list[str] = list(saved.values())
        for name, text in channels.items():
            limit = min(cap_val, limits[name]) if limits[name] > 0 else cap_val
            preview = bound_text(text, max_chars=limit)
            previews[name] = preview.text
            if preview.truncated:
                needed_spills.append((name, text))
                if simulate and name not in saved and name not in errors:
                    sim_files.append(str(_capture_path(name, "txt")))

        header: dict[str, Any] = {}
        files = sim_files if simulate else list(saved.values())
        if files:
            if _json_bytes(files) <= SUMMARY_BYTES - 1024:
                header["overflow_files"] = files
            else:
                header["overflow_index"] = {"directory": str(directory), "files": [Path(f).name for f in files]}
        if errors:
            header["overflow_errors"] = errors
        header.update(metadata)
        header["truncated"] = True
        if metadata.get("details_truncated"):
            header["output_truncated"] = bool(needed_spills)
        if any(name == "result" for name, _ in needed_spills) and (simulate or "result" in saved):
            header["output_note"] = "The captured result contains the kernel's display text, which may itself be truncated."
        return header | previews, needed_spills

    def _fits_overflow(candidate: dict[str, Any]) -> bool:
        return _fits_output(candidate, OVERFLOW_TEXT_BYTES)

    def _find_cap(high: int) -> int:
        lo, hi = 1, max(1, high)
        best = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate, _ = _build_receipt(mid, simulate=True)
            if _fits_overflow(candidate):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    cap = _find_cap(OVERFLOW_TEXT_BYTES)
    while True:
        receipt, needed_spills = _build_receipt(cap, simulate=False)
        newly_spilled = False
        for name, text in needed_spills:
            if name not in saved and name not in errors:
                _spill(name, "txt", text)
                newly_spilled = True
        if newly_spilled:
            receipt, needed_spills = _build_receipt(cap, simulate=False)
        if _fits_overflow(receipt) or cap <= 1:
            return receipt
        cap = _find_cap(cap - 1)


async def _control_cell(client: KernelClient, code: str, operation: str, *, timeout_s: float | None = None) -> CellResult:
    result = await client.execute(code, timeout_s=_CONTROL_TIMEOUT_SECONDS if timeout_s is None else timeout_s)
    if result.timed_out:
        raise KernelProtocolError(f"{operation} timed out")
    if result.status != "ok":
        error = result.error or {}
        raise KernelProtocolError(f"{operation} failed: {error.get('ename', 'Error')}: {error.get('evalue', result.status)}")
    return result


def _display_value(result: CellResult, mime: str) -> Any:
    return next((frame[mime] for frame in reversed(result.displays) if mime in frame), None)


def _bootstrap_value(result: CellResult) -> Any:
    return _display_value(result, _BOOTSTRAP_REPORT_MIME)


async def _user_names(client: KernelClient) -> list[str]:
    reply = await client.list_names()
    names = reply.get("names")
    if reply.get("status") != "ok" or not isinstance(names, list):
        raise KernelProtocolError(reply.get("reason") or "The kernel did not confirm its variable list.")
    return names


async def _restored_binding_details(client: KernelClient, restored_names: list[str]) -> dict[str, Any]:
    candidates = SNAPSHOT_BUILTINS.intersection(restored_names)
    if not candidates:
        return {}
    # The kernel's variable list excludes bindings that still hold the installed object.
    if not client.alive:
        raise KernelProtocolError("Kernel exited while restoring bindings.")
    try:
        live = await _user_names(client)
    except (KernelProtocolError, OSError):
        if not client.alive:
            raise
        return {"binding_warning": f"Could not confirm which restored names shadow built-ins ({', '.join(sorted(candidates))})."}
    shadowed = sorted(candidates.intersection(live))
    return {"shadowed_bindings": shadowed} if shadowed else {}


def _default_vendor_dir() -> Path:
    plugin_root = Path(__file__).resolve().parents[2]
    repo_root = plugin_root.parent
    for candidate in (
        plugin_root / "_bundled" / "vendor" / "prime",
        repo_root / "python-repl-core" / "vendor" / "prime",
    ):
        if (candidate / "rlm" / "repl.py").is_file():
            return candidate
    raise FileNotFoundError(f"Could not locate vendored Prime kernel under {plugin_root} or {repo_root}")


def _default_compat_dir() -> Path:
    return Path(python_repl_core.__file__).resolve().parent / "compat"


def _max_source_mtime() -> float:
    latest = 0.0
    for root in (Path(__file__).resolve().parent, Path(python_repl_core.__file__).resolve().parent):
        for path in root.glob("*.py"):
            with suppress(OSError):
                latest = max(latest, path.stat().st_mtime)
    return latest


_STARTUP_SOURCE_MTIME = _max_source_mtime()


def _default_data_dir() -> Path:
    env_dir = os.environ.get("PLUGIN_DATA") or os.environ.get("AGY_PYTHON_REPL_DATA")
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".gemini" / "antigravity" / "plugin_data" / "repl"


@dataclass(slots=True)
class CellHistoryEntry:
    cell_id: str
    kernel: str
    code_preview: str
    status: str
    duration_ms: int
    total_duration_ms: int
    timestamp: float
    truncated: bool = False
    details_truncated: bool = False


@dataclass(slots=True)
class ManagedKernel:
    name: str
    storage: Path
    ownership: BinaryIO
    client: KernelClient
    cwd: Path | None
    skill_entries: list[SkillEntry]
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)
    skill_report: dict[str, Any] = field(default_factory=dict)
    pending_restore_notice: dict[str, Any] | None = None
    pending_state_loss: bool = False
    snapshot_protected: bool = False
    last_skipped_digest: bytes | None = None
    reported_skip_reasons: set[str] = field(default_factory=set)
    last_snapshot_bytes: int = 0
    last_snapshot_ms: float = 0.0
    snapshot_dirty: bool = False
    debounce_task: asyncio.Task[None] | None = None
    style_hints_sent: int = 0
    cells_since_style_hint: int = 3

    def auto_save_notice(self, skipped: list[dict[str, str]], manifest: Path) -> dict[str, Any]:
        skipped = filter_actionable_skipped(skipped)
        digest = None
        if skipped:
            # Snapshot records follow binding order. The same names and reasons are one notice in any order.
            summary = hashlib.sha256()
            for item in sorted(skipped, key=lambda record: record["name"]):
                pair = json.dumps([item["name"], item["reason"]], ensure_ascii=False)
                summary.update(pair.encode("utf-8", errors="surrogatepass"))
            digest = summary.digest()
        if self.last_skipped_digest == digest:
            return {}
        self.last_skipped_digest = digest
        self.reported_skip_reasons.intersection_update(item["reason"] for item in skipped)
        notice: dict[str, Any] = {
            "snapshot_skipped_count": len(skipped),
            "snapshot_skipped_names": [bound_text(item["name"], max_chars=96).text for item in skipped[:3]],
            "snapshot_manifest": str(manifest),
        }
        for item in skipped:
            reason = item["reason"]
            if reason not in self.reported_skip_reasons:
                self.reported_skip_reasons.add(reason)
                notice["snapshot_skipped_example"] = {
                    "name": bound_text(item["name"], max_chars=96).text,
                    "reason": bound_text(reason, max_chars=256).text,
                }
                break
        return notice

    def apply_skill_retry(self, display: dict[str, Any]) -> None:
        update = display.get(SKILL_RETRY_MIME)
        if not isinstance(update, dict) or "error" not in update:
            return
        name, error = update.get("import_name"), update["error"]
        failed, loaded = self.skill_report["failed"], self.skill_report["loaded"]
        if not isinstance(name, str) or (name not in failed and name not in loaded):
            return
        if error is None and name in failed:
            loaded.append(name)
            loaded.sort()
            del failed[name]
        elif isinstance(error, str):
            if name in loaded:
                loaded.remove(name)
            failed[name] = error

    def skill_status(self) -> dict[str, Any]:
        failed = self.skill_report.get("failed", {})
        return {"skills_loaded": self.skill_report.get("loaded", []), **({"skills_failed": failed.copy()} if failed else {})}


class KernelManager:
    """Manages named Prime Python kernels, snapshots, and execution history."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        vendor_dir: Path | None = None,
        compat_dir: Path | None = None,
        python_exe: str | None = None,
        skill_roots: list[Path] | None = None,
        project_skill_roots: list[Path] | None = None,
        max_output_chars: int = _HOST_TEXT_BYTES,
        auto_snapshot: bool = True,
        heavy_snapshot_bytes: int = 2 * 1024 * 1024,
        heavy_snapshot_ms: float = 50.0,
        auto_snapshot_debounce_s: float = 15.0,
        idle_timeout_s: float | None = 1800.0,
        snapshot_ttl_days: float = 14.0,
        max_snapshot_disk_bytes: int = 512 * 1024 * 1024,
        overflow_ttl_days: float = 3.0,
        max_overflow_disk_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.data_dir = (data_dir or _default_data_dir()).absolute()
        self._explicit_vendor_dir = vendor_dir is not None
        self._explicit_compat_dir = compat_dir is not None
        self.vendor_dir = vendor_dir or _default_vendor_dir()
        self.compat_dir = compat_dir or _default_compat_dir()
        self.python_exe = python_exe or sys.executable
        self.skill_roots = skill_roots if skill_roots is not None else [
            Path.home() / ".agents" / "skills",
        ]
        self.project_skill_roots = project_skill_roots if project_skill_roots is not None else [
            Path(".agents") / "skills",
        ]
        self.max_output_chars = max_output_chars
        self.auto_snapshot = auto_snapshot
        self.heavy_snapshot_bytes = heavy_snapshot_bytes
        self.heavy_snapshot_ms = heavy_snapshot_ms
        self.auto_snapshot_debounce_s = auto_snapshot_debounce_s
        self.idle_timeout_s = idle_timeout_s
        self.snapshot_ttl_days = snapshot_ttl_days
        self.max_snapshot_disk_bytes = max_snapshot_disk_bytes
        self.overflow_ttl_days = overflow_ttl_days
        self.max_overflow_disk_bytes = max_overflow_disk_bytes

        self._kernels: dict[str, ManagedKernel] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._health_status: str | None = None
        self._started_at: float = time.time()
        self._history: list[CellHistoryEntry] = []
        self._recorded_kernels: set[str] = set()
        self._maintenance_task: asyncio.Task[None] | None = None

    def _kernel_identity(self, kernel: str) -> tuple[str, Path]:
        name = kernel or "default"
        if name in self._kernels:
            return name, self._kernels[name].storage
        return kernel_identity(self.data_dir, name)

    def _saved_names(self) -> set[str]:
        names = flat_names(self.data_dir)
        for marker in (self.data_dir / "snapshots" / NAMED_DIR).glob("*.name"):
            try:
                name = marker.read_bytes().decode("utf-8")
            except (OSError, UnicodeError):
                continue
            storage = named_storage(name)
            if storage.name == marker.stem and has_snapshot(*snapshot_paths(self.data_dir, storage)):
                names.add(name)
        return names

    async def _ensure_kernel(self, key: str, storage: Path, *, cwd: Path | None = None) -> ManagedKernel:
        requested = cwd.resolve(strict=True) if cwd is not None else None
        if requested is not None and not requested.is_dir():
            raise NotADirectoryError(f"Kernel working directory is not a directory: {requested}")
        existing = self._kernels.get(key)
        if existing and existing.client.alive:
            if requested is not None and requested != existing.cwd:
                # Cancellation can arrive after the subprocess has already changed directory.
                existing.cwd = None
                await _control_cell(
                    existing.client,
                    f"__import__('os').chdir({str(requested)!r})",
                    f"Switching kernel working directory to {requested}",
                )
                existing.cwd = requested
            existing.last_used_at = time.time()
            return existing
        if existing:
            await existing.client.shutdown()
            del self._kernels[key]
            ownership = existing.ownership
        else:
            ownership = self._acquire_ownership(key, storage)
        try:
            work_dir = requested or (existing.cwd if existing else None) or Path.cwd()
            managed = await self._start_kernel(key, storage, ownership, work_dir)
        except BaseException:
            ownership.close()
            raise
        managed.pending_state_loss = existing is not None and managed.pending_restore_notice is None
        self._kernels[key] = managed
        return managed

    def _acquire_ownership(self, key: str, storage: Path) -> BinaryIO:
        path = self.data_dir / "locks" / storage.with_suffix(".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never unlink this inode: independent opens must continue to contend on the same file.
        ownership = path.open("a+b")
        try:
            fcntl.flock(ownership.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            ownership.close()
            raise KernelProtocolError(
                f"Kernel {key!r} is in use by another AGY service. "
                "Use kernel_state('list') or the panel overview to inspect it. "
                "Retry after that service releases the kernel, or use another kernel name."
            ) from None
        except BaseException:
            ownership.close()
            raise
        return ownership

    async def _start_kernel(
        self, key: str, storage: Path, ownership: BinaryIO, work_dir: Path, *,
        replacing: ManagedKernel | None = None, restore_from: SnapshotPair | None = None,
    ) -> ManagedKernel:
        if replacing is not None:
            entries = replacing.skill_entries
        else:
            entries = discover_python_skills(
                skill_roots=self.skill_roots, project_roots=self.project_skill_roots, cwd=work_dir
            )
            configured = {entry.import_name for entry in entries}
            entries.extend(
                entry for entry in discover_python_skills(skill_roots=[_BUILTIN_SKILLS_DIR])
                if entry.import_name not in configured
            )
            entries = [replace(entry, source_root=os.path.realpath(entry.source_root)) for entry in entries]
        ownership_fd = ownership.fileno()
        snapshot, manifest = snapshot_paths(self.data_dir, storage)
        caller_path = os.environ.get("PYTHONPATH")
        launcher_path = os.environ.get("_AGY_CALLER_PYTHONPATH")
        if launcher_path is not None:
            caller_path = launcher_path[1:] if launcher_path else None
        # Python has initialized sys.path. Children should now inherit the caller's original environment.
        restore_pythonpath = ("__import__('os').environ.pop('PYTHONPATH', None)" if caller_path is None
                              else f"__import__('os').environ['PYTHONPATH'] = {caller_path!r}")
        bootstrap_code = (
            # Prime retains the lock through its EOF snapshot. FileIO.close stays idempotent on nested forks.
            f"__import__('os').set_inheritable({ownership_fd}, False)\n"
            "__import__('os').register_at_fork("
            f"after_in_child=__import__('io').FileIO({ownership_fd}, 'r+').close)\n"
            f"{restore_pythonpath}\n"
            "__import__('os').environ.pop('_AGY_CALLER_PYTHONPATH', None)\n"
            # A -m process pins its initial directory in sys.path. An interactive REPL follows cwd.
            "if __import__('sys').path[:1] == [__import__('os').getcwd()]:\n"
            "    __import__('sys').path[0] = ''\n"
            "__import__('python_repl_core.snapshot_store', fromlist=['register_snapshot'])"
            f".register_snapshot({str(snapshot)!r}, {str(manifest)!r})\n"
            "__import__('rlm.repl', fromlist=['emit']).emit({"
            f"{_BOOTSTRAP_REPORT_MIME!r}: "
            "__import__('agy_python_repl.bootstrap', fromlist=['install_antigravity_surface'])"
            f".install_antigravity_surface({[asdict(entry) for entry in entries]!r}, kernel={key!r}, "
            f"copy_session={str(self.data_dir / 'recovery' / storage)!r}, "
            f"capture_dir={str(self.data_dir / 'overflow' / storage)!r})"
            "})"
        )
        # A long-lived MCP server can outlive repo layout refactors that relocate vendor/prime.
        if not self._explicit_vendor_dir and not (self.vendor_dir / "rlm" / "repl.py").is_file():
            self.vendor_dir = _default_vendor_dir()
        if not self._explicit_compat_dir and not self.compat_dir.is_dir():
            self.compat_dir = _default_compat_dir()
        client = KernelClient(
            python_exe=self.python_exe,
            vendor_dir=self.vendor_dir,
            compat_dir=self.compat_dir,
            cwd=work_dir,
            pass_fds=(ownership_fd,),
            extra_pythonpath=[
                Path(__file__).resolve().parents[1],
                Path(python_repl_core.__file__).resolve().parents[1],
            ],
        )
        try:
            await client.start()
            selected = _bootstrap_value(await _control_cell(client, bootstrap_code, "Kernel bootstrap"))
            if type(selected) is not int or not 0 <= selected <= len(entries):
                raise KernelProtocolError("Kernel bootstrap returned an invalid skill report")
            if selected:
                await _control_cell(client, "await skills._prepare_all()", "Preparing Python skill dependencies",
                                    timeout_s=_CONTROL_TIMEOUT_SECONDS + selected * PREPARE_TIMEOUT_SECONDS)
            bind = f"__import__('rlm.repl', fromlist=['emit']).emit({{{_BOOTSTRAP_REPORT_MIME!r}: skills._bind_all()}})"
            report = _bootstrap_value(await _control_cell(client, bind, "Importing Python skills"))
            if not (
                isinstance(report, dict)
                and isinstance(report.get("loaded"), list)
                and isinstance(report.get("failed"), dict)
            ):
                raise KernelProtocolError("Kernel bootstrap returned an invalid skill report")

            restored = None
            initial_bytes = 0
            if self.auto_snapshot or restore_from is not None:
                source = restore_from or SnapshotPair(snapshot, manifest)
                restored = await client.restore_if_present(source.payload, source.manifest)
                if restored is not None:
                    restored.update(_name_warning(key, storage))
                    restored.update(await _restored_binding_details(client, restored["restored_names"]))
                    if restored.get("restored"):
                        try:
                            initial_bytes = source.payload.stat().st_size
                        except OSError:
                            pass
        except KernelProtocolError as exc:
            if replacing is None:
                await client.shutdown()
            else:
                await self._close_for_restart(client)
            if _max_source_mtime() > _STARTUP_SOURCE_MTIME:
                exc = KernelProtocolError(
                    f"{exc} (repl server code changed on disk since startup; "
                    "reload via 'agy plugin disable repl && agy plugin enable repl' for new sessions, "
                    "or use AGY_HOST_SHELL=1)"
                )
            write_server_health(
                self.data_dir,
                status="error",
                started_at=self._started_at,
                source_mtime=_STARTUP_SOURCE_MTIME,
                error=str(exc),
            )
            self._health_status = "error"
            raise exc
        except BaseException:
            if replacing is None:
                await client.shutdown()
            else:
                await self._close_for_restart(client)
            raise

        managed = ManagedKernel(
            name=key,
            storage=storage,
            ownership=ownership,
            client=client,
            cwd=work_dir,
            skill_entries=entries,
            skill_report=report,
            pending_restore_notice=restored,
            snapshot_protected=restored is not None and not restored["restored"],
            last_snapshot_bytes=initial_bytes,
        )
        client.on_display = managed.apply_skill_retry
        if self._health_status != "ready":
            write_server_health(
                self.data_dir,
                status="ready",
                started_at=self._started_at,
                source_mtime=_STARTUP_SOURCE_MTIME,
            )
            self._health_status = "ready"
        return managed

    async def run_code(
        self,
        code: str,
        *,
        kernel: str = "default",
        timeout_seconds: float | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        service_started = time.monotonic()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds if timeout_seconds is not None else None
        key, storage = self._kernel_identity(kernel)
        async with AsyncExitStack() as stack:
            startup = asyncio.timeout_at(deadline)
            try:
                async with startup:
                    await stack.enter_async_context(self._locks.setdefault(key, asyncio.Lock()))
                    managed = await self._ensure_kernel(key, storage, cwd=cwd)
            except TimeoutError:
                if not startup.expired():
                    raise
                return {"status": "timeout", "timeout_seconds": timeout_seconds, "code_started": False}
            remaining = deadline - loop.time() if deadline is not None else 60.0
            if remaining <= 0:
                return {"status": "timeout", "timeout_seconds": timeout_seconds, "code_started": False}
            execution_started = time.monotonic()
            res: CellResult = await managed.client.execute(code, timeout_s=remaining)
            elapsed_ms = int((time.monotonic() - execution_started) * 1000)
            managed.last_used_at = time.time()

            status = "timeout" if res.timed_out else res.status
            out: dict[str, Any] = {"status": status}
            if status == "timeout":
                out["timeout_seconds"] = timeout_seconds if deadline is not None else remaining
            if managed.pending_state_loss:
                out["state_loss"] = "The previous kernel exited. Its live state was lost because no snapshot was restored."
                managed.pending_state_loss = False
            if managed.snapshot_protected:
                out["snapshot_warning"] = _SNAPSHOT_PROTECTION_MESSAGE
            elif self.auto_snapshot and not res.timed_out:
                self._cancel_debounce(managed)
                heavy = (
                    managed.last_snapshot_bytes >= self.heavy_snapshot_bytes
                    or managed.last_snapshot_ms >= self.heavy_snapshot_ms
                )
                if not heavy:
                    snapshot, manifest = snapshot_paths(self.data_dir, storage)
                    snap_started = time.monotonic()
                    try:
                        saved = await self._save_snapshot(managed, snapshot, manifest)
                    except Exception as exc:
                        out["snapshot_error"] = f"{type(exc).__name__}: {exc}"
                    else:
                        managed.last_snapshot_ms = (time.monotonic() - snap_started) * 1000.0
                        if saved.get("status") != "ok":
                            out["snapshot_error"] = saved.get("reason") or "Kernel could not save the snapshot"
                        else:
                            managed.last_snapshot_bytes = int(saved.get("bytes", 0))
                            managed.snapshot_dirty = False
                            out.update(managed.auto_save_notice(saved.get("skipped", []), manifest))
                else:
                    managed.snapshot_dirty = True
                    self._schedule_debounce(key, managed)
            if managed.pending_restore_notice is not None:
                out["restored"] = managed.pending_restore_notice
                managed.pending_restore_notice = None
            if res.error is None and not res.timed_out and managed.style_hints_sent < 2:
                managed.cells_since_style_hint += 1
                if managed.cells_since_style_hint >= 3 and (hint := _compact_cell_hint(code)):
                    managed.style_hints_sent += 1
                    managed.cells_since_style_hint = 0
                    out["style_hint"] = hint

        if res.error is not None:
            out["error"] = res.error
        for frame in res.displays:
            hint = frame.get(REUSE_HINT_MIME)
            if isinstance(hint, str) and hint.strip():
                out["reuse_hint"] = hint
                break

        out = _output_receipt(out, res, self.data_dir / "overflow" / storage, self.max_output_chars)
        is_truncated = bool(out.get("truncated"))
        output_truncated = is_truncated and bool(out.get("output_truncated", True))
        details_truncated = is_truncated and bool(out.get("details_truncated", False))

        self._recorded_kernels.add(key)
        self._history.append(
            CellHistoryEntry(
                cell_id=res.cell_id,
                kernel=key,
                code_preview=code.strip().splitlines()[0][:120] if code.strip() else "",
                status=status,
                duration_ms=elapsed_ms,
                total_duration_ms=int((time.monotonic() - service_started) * 1000),
                timestamp=time.time(),
                truncated=output_truncated,
                details_truncated=details_truncated,
            )
        )
        if len(self._history) > _HISTORY_CAPACITY:
            self._history = self._history[-_HISTORY_CAPACITY:]
        return out

    @staticmethod
    def _record_snapshot_name(managed: ManagedKernel, snapshot: Path) -> None:
        if managed.storage.parent != Path("."):
            marker = snapshot.with_suffix(".name")
            if marker.is_file():
                if marker.read_bytes() != managed.name.encode("utf-8"):
                    raise ValueError("Snapshot name record does not match the requested kernel")
            else:
                marker.parent.mkdir(parents=True, exist_ok=True)
                temp = tempfile.NamedTemporaryFile(dir=marker.parent, delete=False)
                try:
                    with temp:
                        temp.write(managed.name.encode("utf-8"))
                    os.replace(temp.name, marker)
                finally:
                    Path(temp.name).unlink(missing_ok=True)

    @staticmethod
    def _cancel_debounce(managed: ManagedKernel) -> None:
        task = managed.debounce_task
        managed.debounce_task = None
        if task is not None and not task.done():
            task.cancel()

    def _schedule_debounce(self, key: str, managed: ManagedKernel) -> None:
        self._cancel_debounce(managed)

        async def _flush() -> None:
            try:
                await asyncio.sleep(self.auto_snapshot_debounce_s)
                async with self._locks.setdefault(key, asyncio.Lock()):
                    if (
                        self._kernels.get(key) is not managed
                        or not managed.client.alive
                        or not managed.snapshot_dirty
                        or managed.snapshot_protected
                        or not self.auto_snapshot
                    ):
                        return
                    snapshot, manifest = snapshot_paths(self.data_dir, managed.storage)
                    snap_started = time.monotonic()
                    try:
                        saved = await self._save_snapshot(managed, snapshot, manifest)
                    except Exception:
                        return
                    managed.last_snapshot_ms = (time.monotonic() - snap_started) * 1000.0
                    if saved.get("status") == "ok":
                        managed.last_snapshot_bytes = int(saved.get("bytes", 0))
                        managed.snapshot_dirty = False
            except asyncio.CancelledError:
                return
            finally:
                if managed.debounce_task is asyncio.current_task():
                    managed.debounce_task = None

        managed.debounce_task = asyncio.create_task(_flush())

    async def _save_snapshot(self, managed: ManagedKernel, snapshot: Path, manifest: Path) -> dict[str, Any]:
        self._record_snapshot_name(managed, snapshot)
        return await managed.client.snapshot(snapshot, manifest)

    async def _restart_kernel(self, key: str, cwd: Path | None) -> dict[str, Any]:
        async with self._locks.setdefault(key, asyncio.Lock()):
            original = self._kernels.get(key)
            if original is None or not original.client.alive:
                return {"kernel": key, "status": "error", "original_kept": False,
                        "error": "This service has no active process for this kernel. Open it in its owning session."}
            self._cancel_debounce(original)
            refusal = {"kernel": key, "status": "error", "original_kept": True}
            if original.snapshot_protected:
                return {**refusal, "error": _SNAPSHOT_PROTECTION_MESSAGE}

            snapshot, manifest = snapshot_paths(self.data_dir, original.storage)
            replacement = None
            try:
                requested = cwd.resolve(strict=True) if cwd is not None else original.cwd
                # A crash during a refused restart must not flush unverified variables to the public pair.
                prepare = "__import__('rlm.repl', fromlist=['_last_snapshot_target'])._last_snapshot_target = None"
                if requested is not None and requested != original.cwd:
                    if not requested.is_dir():
                        raise NotADirectoryError(requested)
                    work_dir = requested
                    await _control_cell(original.client, prepare, "Preparing the live kernel for restart")
                else:
                    where = await _control_cell(
                        original.client, prepare + "\n__import__('builtins').print(__import__('json').dumps(__import__('os').getcwd()))",
                        "Reading the live kernel directory",
                    )
                    work_dir = Path(json.loads(where.stdout))
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix=".restart-", dir=snapshot.parent, ignore_cleanup_errors=True) as directory:
                    staged = SnapshotPair(Path(directory) / snapshot.name, Path(directory) / manifest.name)
                    await _control_cell(
                        original.client,
                        "__import__('python_repl_core.snapshot_store', fromlist=['write_restart_snapshot'])"
                        f".write_restart_snapshot(__import__('builtins').globals(), {str(staged.payload)!r}, {str(staged.manifest)!r})",
                        "Saving the private restart snapshot",
                    )
                    saved = read_manifest(staged)
                    saved_names = saved.get("savedNames")
                    if not isinstance(saved_names, list) or not isinstance(saved.get("skipped"), list):
                        return {**refusal, "error": "The snapshot did not report which variables it saved or skipped."}
                    if saved["skipped"]:
                        return {**refusal, "error": "Some variables could not be saved.", "skipped": saved["skipped"]}

                    replacement = await self._start_kernel(
                        key, original.storage, original.ownership, work_dir, replacing=original, restore_from=staged,
                    )
                    report = replacement.pending_restore_notice or {}
                    restored = report.get("restored_names", [])
                    if not report.get("restored") or sorted(restored) != sorted(saved_names):
                        return {**refusal, "error": report.get("reason") or "The new kernel could not restore every saved variable.",
                                "failed": report.get("failed", [])}
                    self._record_snapshot_name(original, snapshot)
                    target = SnapshotPair(snapshot, manifest)
                    while not try_publish_prepared_snapshot(target, staged):
                        await asyncio.sleep(0.05)
                    report["snapshot_path"] = str(snapshot)
                    replacement.cwd = requested
                    self._kernels[key] = replacement
            except Exception as exc:
                return {**refusal, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                if replacement is not None and self._kernels[key] is original:
                    await self._close_for_restart(replacement.client)

            try:
                await self._close_for_restart(original.client)
            except asyncio.CancelledError:
                # The pointer and the live process already changed together; report the committed result.
                pass
            return {"kernel": key, "status": "ok", "restored": restored,
                    **{field: report[field] for field in ("shadowed_bindings", "binding_warning") if field in report}}

    @staticmethod
    async def _close_for_restart(client: KernelClient) -> None:
        # Keep ownership and the per-name lock until the retiring process exits, even on cancellation.
        closing = asyncio.create_task(client.shutdown())
        try:
            await asyncio.shield(closing)
        except asyncio.CancelledError:
            await closing
            raise

    async def kernel_state(
        self,
        action: str,
        *,
        kernel: str = "default",
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        key, storage = self._kernel_identity(kernel)

        if action == "history":
            return {"kernel": key, "history": self._recent_history(key), "history_capacity": _HISTORY_CAPACITY,
                    "recorded": key in self._recorded_kernels}

        if action == "list":
            def _belongs(name: str) -> bool:
                if key == "default" or name == key:
                    return True
                return ":" not in key and "__" not in key and name.startswith((f"{key}:", f"{key}__"))

            saved = sorted(name for name in self._saved_names() if _belongs(name))
            return {
                "active_kernels": [
                    {
                        "name": k.name,
                        "alive": k.client.alive,
                        "python": k.client.python_version,
                        **k.skill_status(),
                    }
                    for k in self._kernels.values()
                    if _belongs(k.name)
                ],
                "saved_snapshots": saved,
            }

        if action == "restart":
            # MCP can cancel at every await. The task owns the name lock through candidate cleanup.
            restarting = asyncio.create_task(self._restart_kernel(key, cwd))
            try:
                return await asyncio.shield(restarting)
            except asyncio.CancelledError:
                restarting.cancel()
                raise

        async with self._locks.setdefault(key, asyncio.Lock()):
            if action == "reset":
                existing = self._kernels.get(key)
                if existing:
                    self._cancel_debounce(existing)
                    await existing.client.shutdown()
                    del self._kernels[key]
                    ownership = existing.ownership
                else:
                    ownership = self._acquire_ownership(key, storage)
                def clear_snapshot() -> None:
                    with ownership:
                        snapshot, manifest = snapshot_paths(self.data_dir, storage)
                        reset_snapshot(snapshot, manifest)
                        if storage.parent != Path("."):
                            snapshot.with_suffix(".name").unlink(missing_ok=True)

                # Cancellation may release the asyncio lock while another process still has a read open.
                # The worker retains ownership until it has removed this kernel's files.
                await asyncio.shield(asyncio.to_thread(clear_snapshot))
                return {"kernel": key, "status": "reset"}

            managed = await self._ensure_kernel(key, storage, cwd=cwd)
            if action == "vars":
                return {"kernel": key, "names": await _user_names(managed.client)}

            snap_path, manifest_path = snapshot_paths(self.data_dir, storage)
            if action == "snapshot":
                self._cancel_debounce(managed)
                if managed.snapshot_protected:
                    return {"kernel": key, "status": "error", "error": _SNAPSHOT_PROTECTION_MESSAGE}
                snap_started = time.monotonic()
                done = await self._save_snapshot(managed, snap_path, manifest_path)
                managed.last_snapshot_ms = (time.monotonic() - snap_started) * 1000.0
                if done.get("status") == "ok":
                    managed.last_snapshot_bytes = int(done.get("bytes", 0))
                    managed.snapshot_dirty = False
                return {"kernel": key, "snapshot_path": str(snap_path), **done}

            if action == "restore":
                self._cancel_debounce(managed)
                was_protected = managed.snapshot_protected
                managed.snapshot_protected = True
                done = await managed.client.restore(snap_path)
                if done.get("reason") == "snapshot not found":
                    managed.snapshot_protected = was_protected
                    return {"kernel": key, "status": "error", "error": f"No snapshot found at {snap_path}"}
                if done.get("status") != "ok" or done.get("reason"):
                    status = "error"
                elif done.get("failed"):
                    status = "partial"
                else:
                    status = "ok"
                    managed.snapshot_protected = False
                    managed.snapshot_dirty = False
                    managed.last_snapshot_bytes = 0
                    managed.last_snapshot_ms = 0.0
                managed.pending_restore_notice = None
                manifest = done.pop("snapshot_manifest", {})
                done.pop("snapshot_skipped", None)
                done.update(await _restored_binding_details(managed.client, done.get("restored", [])))
                return {"kernel": key, "snapshot_path": str(snap_path), **done, "status": status,
                        "saved_names": manifest.get("savedNames", []), "skipped": manifest.get("skipped", []),
                        **_name_warning(key, storage)}

            raise ValueError(f"Unknown kernel_state action: {action!r}")

    def _recent_history(self, kernel: str | None) -> list[dict[str, Any]]:
        source = self._history if kernel is None else [h for h in self._history if h.kernel == kernel]
        return [
            {
                "cell_id": h.cell_id,
                "kernel": h.kernel,
                "code_preview": h.code_preview,
                "status": h.status,
                "duration_ms": h.duration_ms,
                "total_duration_ms": h.total_duration_ms,
                "truncated": h.truncated,
                "details_truncated": h.details_truncated,
            }
            for h in reversed(source[-_OVERVIEW_HISTORY_LIMIT:])
        ]

    def get_overview(self, *, kernel: str | None = None) -> dict[str, Any]:
        selected = kernel if isinstance(kernel, str) and kernel else None
        overview: dict[str, Any] = {
            "kernels": [
                {
                    "name": k.name,
                    "alive": k.client.alive,
                    "python": k.client.python_version,
                    **k.skill_status(),
                    "last_used_at": k.last_used_at,
                }
                for k in self._kernels.values()
            ] + [
                {"name": name, "alive": False, "python": "", "skills_loaded": [], "last_used_at": None}
                for name in sorted(self._saved_names() - self._kernels.keys())
            ],
            "history": self._recent_history(selected),
            "history_capacity": _HISTORY_CAPACITY,
            "history_kernels": list(dict.fromkeys(h.kernel for h in reversed(self._history))),
        }
        if selected is not None:
            overview["history_filter"] = selected
            overview["history_filter_recorded"] = selected in self._recorded_kernels
        return overview

    async def reclaim_idle(self) -> list[str]:
        """Shut down idle kernels that have no live background tasks, threads, or child processes."""
        if self.idle_timeout_s is None:
            return []
        now = time.time()
        reclaimed: list[str] = []
        for key, managed in list(self._kernels.items()):
            if now - managed.last_used_at < self.idle_timeout_s:
                continue
            lock = self._locks.setdefault(key, asyncio.Lock())
            if lock.locked():
                continue
            async with lock:
                current = self._kernels.get(key)
                if current is not managed or not managed.client.alive:
                    continue
                if time.time() - managed.last_used_at < self.idle_timeout_s:
                    continue
                self._cancel_debounce(managed)
                try:
                    probe = await _control_cell(
                        managed.client,
                        "__import__('rlm.repl', fromlist=['emit']).emit({"
                        f"{_IDLE_BLOCKERS_MIME!r}: "
                        "__import__('python_repl_core.idle', fromlist=['blockers']).blockers()"
                        "})",
                        "Checking idle kernel blockers",
                        timeout_s=5.0,
                    )
                except Exception:
                    continue
                if _display_value(probe, _IDLE_BLOCKERS_MIME) != []:
                    continue
                snapshot, manifest = snapshot_paths(self.data_dir, managed.storage)
                if self.auto_snapshot and not managed.snapshot_protected and (
                    managed.snapshot_dirty or not has_snapshot(snapshot, manifest)
                ):
                    try:
                        saved = await self._save_snapshot(managed, snapshot, manifest)
                    except Exception:
                        continue
                    if saved.get("status") != "ok":
                        continue
                    managed.snapshot_dirty = False
                await managed.client.shutdown()
                if self.auto_snapshot:
                    compact_snapshot(snapshot, manifest)
                managed.ownership.close()
                del self._kernels[key]
                reclaimed.append(key)
        return reclaimed

    def _try_lock_storage(self, storage: Path) -> BinaryIO | None:
        lock_path = self.data_dir / "locks" / storage.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        except BaseException:
            handle.close()
            raise
        return handle

    @staticmethod
    def _snapshot_disk_usage(snap_path: Path, man_path: Path) -> tuple[int, float]:
        total = 0
        newest = 0.0
        for p in (snap_path, man_path, snap_path.with_suffix(".name")):
            try:
                info = p.lstat()
            except OSError:
                continue
            if not os.path.islink(p):
                total += info.st_size
            newest = max(newest, info.st_mtime)
        store = snap_path.parent / (".snapshot-" + hashlib.sha256(snap_path.name.encode("utf-8")).hexdigest())
        if store.is_dir():
            for child in store.rglob("*"):
                try:
                    info = child.lstat()
                except OSError:
                    continue
                if not os.path.islink(child) and child.is_file():
                    total += info.st_size
                newest = max(newest, info.st_mtime)
        return total, newest

    @staticmethod
    def _delete_snapshot_files(storage: Path, snap_path: Path, man_path: Path) -> None:
        reset_snapshot(snap_path, man_path)
        if storage.parent != Path("."):
            snap_path.with_suffix(".name").unlink(missing_ok=True)

    def gc_storage(self) -> dict[str, int]:
        """Compact and evict expired/excess unlocked snapshots, overflow captures, and stale routing receipts."""
        now = time.time()
        snapshots_deleted = 0
        overflow_deleted = 0
        routing_deleted = 0
        active_storages = {k.storage for k in self._kernels.values()}

        snapshots_dir = self.data_dir / "snapshots"
        candidates: list[Path] = []
        seen: set[Path] = set()
        if snapshots_dir.is_dir():
            for base, prefix in ((snapshots_dir, Path(".")), (snapshots_dir / NAMED_DIR, Path(NAMED_DIR))):
                if not base.is_dir():
                    continue
                for entry in base.iterdir():
                    name = entry.name
                    if name.endswith(".dill"):
                        stem = name.removesuffix(".dill")
                    elif name.endswith(".manifest.json"):
                        stem = name.removesuffix(".manifest.json")
                    else:
                        continue
                    storage = stem if prefix == Path(".") else prefix / stem
                    storage_path = Path(storage)
                    if storage_path not in seen:
                        seen.add(storage_path)
                        candidates.append(storage_path)

        survivors: list[tuple[float, int, Path, Path, Path]] = []
        ttl_s = max(0.0, self.snapshot_ttl_days) * 86400.0
        for storage in candidates:
            if storage in active_storages:
                continue
            lock_handle = self._try_lock_storage(storage)
            if lock_handle is None:
                continue
            try:
                snap_path, man_path = snapshot_paths(self.data_dir, storage)
                compact_snapshot(snap_path, man_path)
                size_bytes, mtime = self._snapshot_disk_usage(snap_path, man_path)
                if size_bytes == 0 and not snap_path.exists() and not man_path.exists():
                    continue
                if mtime and (now - mtime) > ttl_s:
                    self._delete_snapshot_files(storage, snap_path, man_path)
                    snapshots_deleted += 1
                else:
                    survivors.append((mtime, size_bytes, storage, snap_path, man_path))
            finally:
                lock_handle.close()

        survivors.sort(key=lambda row: row[0])
        total_snap_bytes = sum(row[1] for row in survivors)
        for _mtime, size_bytes, storage, snap_path, man_path in survivors:
            if total_snap_bytes <= self.max_snapshot_disk_bytes:
                break
            if storage in active_storages:
                continue
            lock_handle = self._try_lock_storage(storage)
            if lock_handle is None:
                continue
            try:
                self._delete_snapshot_files(storage, snap_path, man_path)
                snapshots_deleted += 1
                total_snap_bytes -= size_bytes
            finally:
                lock_handle.close()

        overflow_dir = self.data_dir / "overflow"
        if overflow_dir.is_dir():
            ov_ttl = max(0.0, self.overflow_ttl_days) * 86400.0
            ov_files: list[tuple[float, int, Path]] = []
            for p in overflow_dir.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    try:
                        info = p.stat()
                    except OSError:
                        continue
                    if (now - info.st_mtime) > ov_ttl:
                        with suppress(OSError):
                            p.unlink()
                            overflow_deleted += 1
                    else:
                        ov_files.append((info.st_mtime, info.st_size, p))
            ov_files.sort(key=lambda row: row[0])
            total_ov_bytes = sum(row[1] for row in ov_files)
            for _mt, sz, p in ov_files:
                if total_ov_bytes <= self.max_overflow_disk_bytes:
                    break
                with suppress(OSError):
                    p.unlink()
                    overflow_deleted += 1
                    total_ov_bytes -= sz
            for d in sorted((p for p in overflow_dir.rglob("*") if p.is_dir()), reverse=True):
                with suppress(OSError):
                    d.rmdir()

        stale_routing_s = 30.0 * 86400.0
        for folder in (self.data_dir / "routing-guidance", self.data_dir / "session-routing" / "workspaces"):
            if not folder.is_dir():
                continue
            for p in folder.iterdir():
                if p.is_file():
                    try:
                        if (now - p.stat().st_mtime) > stale_routing_s:
                            p.unlink()
                            routing_deleted += 1
                    except OSError:
                        continue

        return {
            "snapshots_deleted": snapshots_deleted,
            "overflow_deleted": overflow_deleted,
            "routing_deleted": routing_deleted,
        }

    def start_maintenance(self, *, idle_interval_s: float = 60.0, gc_interval_s: float = 3600.0) -> None:
        if self._maintenance_task is not None and not self._maintenance_task.done():
            return

        async def _loop() -> None:
            last_gc = time.monotonic()
            try:
                while True:
                    await asyncio.sleep(idle_interval_s)
                    with suppress(Exception):
                        await self.reclaim_idle()
                    now = time.monotonic()
                    if now - last_gc >= gc_interval_s:
                        with suppress(Exception):
                            await asyncio.to_thread(self.gc_storage)
                        last_gc = time.monotonic()
            except asyncio.CancelledError:
                return

        self._maintenance_task = asyncio.create_task(_loop())

    async def shutdown_all(self) -> None:
        if self._maintenance_task is not None and not self._maintenance_task.done():
            self._maintenance_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._maintenance_task
            self._maintenance_task = None
        # Include in-flight starts and serialize each close with its final execution/save.
        for key, lock in list(self._locks.items()):
            managed = self._kernels.get(key)
            if managed:
                self._cancel_debounce(managed)
            async with lock:
                managed = self._kernels.get(key)
                if managed:
                    self._cancel_debounce(managed)
                    if (
                        self.auto_snapshot
                        and managed.snapshot_dirty
                        and not managed.snapshot_protected
                        and managed.client.alive
                    ):
                        snapshot, manifest = snapshot_paths(self.data_dir, managed.storage)
                        with suppress(Exception):
                            await self._save_snapshot(managed, snapshot, manifest)
                            managed.snapshot_dirty = False
                    await managed.client.shutdown()
                    if self.auto_snapshot:
                        snapshot, manifest = snapshot_paths(self.data_dir, managed.storage)
                        compact_snapshot(snapshot, manifest)
                    managed.ownership.close()
                    del self._kernels[key]
