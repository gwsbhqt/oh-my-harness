"""Pure-stdlib PYSKILL discovery and CLI/read guard helpers for hooks and REPL tools."""

from __future__ import annotations

import keyword
import os
import re
import shlex
from pathlib import Path
from typing import Sequence

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_NAME_FIELD_RE = re.compile(r'^name:\s*(["\']?)([A-Za-z0-9][A-Za-z0-9_-]*)\1\s*$', re.MULTILINE)
_WRAPPER_COMMANDS = frozenset({"builtin", "command", "env", "exec", "nice", "nohup", "time", "timeout"})
_SEGMENT_SEPS = frozenset({";", ";;", "&", "&&", "|", "||", "|&", "\n"})


def split_shell_segments(command: str) -> list[list[str]]:
    """Split a shell command line into non-empty token segments on shell operators."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = False
        tokens = list(lexer)
    except ValueError:
        raw_parts = re.split(r"(?:&&|\|\||[;|\n])", command)
        return [part.split() for part in raw_parts if part.strip()]

    segments: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in _SEGMENT_SEPS or (tok and set(tok) <= set(";&|\n")):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def unwrap_shell_segment(tokens: list[str]) -> tuple[str, list[str]]:
    """Return (command_basename, remaining_args) after stripping env vars and wrapper commands."""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if _ENV_ASSIGN_RE.match(tok):
            i += 1
            continue
        base = Path(tok).name
        if base in _WRAPPER_COMMANDS:
            i += 1
            while i < n and tokens[i].startswith("-"):
                opt = tokens[i]
                i += 1
                if base == "env" and opt in ("-u", "-C", "-S", "--unset", "--chdir") and i < n:
                    i += 1
                elif base == "timeout" and opt in ("-k", "-s", "--kill-after", "--signal") and i < n:
                    i += 1
                elif base == "nice" and opt == "-n" and i < n:
                    i += 1
            if base == "timeout" and i < n and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", tokens[i]):
                i += 1
            continue
        return base, tokens[i + 1 :]
    return "", []


def _read_skill_name(doc_path: Path, fallback: str) -> str:
    try:
        head = doc_path.read_text(encoding="utf-8-sig")[:4096]
    except (OSError, UnicodeError):
        return fallback
    fm = _FRONTMATTER_RE.match(head)
    if fm is None:
        return fallback
    match = _NAME_FIELD_RE.search(fm.group(1))
    return match.group(2) if match else fallback


def _has_python_package(skill_dir: Path, import_name: str) -> bool:
    src_dir = skill_dir / "src"
    if not src_dir.is_dir():
        return False
    return (src_dir / import_name / "__init__.py").is_file() or (src_dir / f"{import_name}.py").is_file()


def default_skill_roots(workspace: str | Path | None = None) -> list[Path]:
    """Return default skill search roots matching KernelManager discovery."""
    env_roots = os.environ.get("AGY_PYTHON_REPL_SKILL_ROOTS", "").strip()
    if env_roots:
        return [Path(p).expanduser() for p in env_roots.split(os.pathsep) if p.strip()]
    roots = [
        Path(__file__).resolve().parents[2] / "skills",
        Path.home() / ".agents" / "skills",
    ]
    if workspace:
        ws_skills = Path(workspace).expanduser() / ".agents" / "skills"
        if ws_skills not in roots:
            roots.append(ws_skills)
    return roots


def discover_pyskill_commands(
    workspace: str | Path | None = None,
    *,
    roots: Sequence[Path] | None = None,
) -> dict[str, str]:
    """Return {cli_name: import_name} for discovered skills that provide PYSKILL.md + Python src."""
    commands: dict[str, str] = {}
    search_roots = list(roots) if roots is not None else default_skill_roots(workspace)
    for root in search_roots:
        try:
            if not root.is_dir():
                continue
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if not entry.is_dir():
                    continue
                pyskill = entry / "PYSKILL.md"
                if not pyskill.is_file():
                    continue
            except OSError:
                continue
            skill_name = _read_skill_name(pyskill, entry.name)
            import_name = skill_name.replace("-", "_")
            if not import_name.isidentifier() or keyword.iskeyword(import_name):
                continue
            try:
                if not _has_python_package(entry, import_name):
                    continue
            except OSError:
                continue
            commands[skill_name] = import_name
    return commands


def find_pyskill_sibling(path_value: str | Path) -> tuple[Path, str] | None:
    """If path_value points to SKILL.md alongside a PYSKILL.md sibling, return (pyskill_path, skill_name)."""
    if not isinstance(path_value, (str, Path)):
        return None
    raw = str(path_value).strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if candidate.name != "SKILL.md":
        return None
    sibling = candidate.with_name("PYSKILL.md")
    try:
        if not sibling.is_file():
            return None
    except OSError:
        return None
    try:
        fallback = candidate.resolve().parent.name or candidate.parent.name
    except OSError:
        fallback = candidate.parent.name
    skill_name = _read_skill_name(sibling, fallback)
    return sibling, skill_name


def detect_pyskill_cli_invocation(command: str, skill_commands: dict[str, str]) -> tuple[str, str] | None:
    """Return (cli_name, import_name) if any shell segment invokes a discovered pyskill CLI."""
    if not command or not command.strip() or not skill_commands:
        return None
    for seg in split_shell_segments(command):
        base, _args = unwrap_shell_segment(seg)
        if base and base in skill_commands:
            return base, skill_commands[base]
    return None
