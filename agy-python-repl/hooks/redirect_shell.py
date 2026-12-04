#!/usr/bin/env python3
"""Redirect non-daemon run_command calls to mcp_repl_py_run."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.dont_write_bytecode = True

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from agy_python_repl.skill_guards import (  # noqa: E402
    detect_pyskill_cli_invocation,
    discover_pyskill_commands,
)

SERVER_NAME = "repl_py"
RUN_CODE_TOOL = f"mcp_{SERVER_NAME}_run"

_ENV_OPT_OUT = "AGY_PYTHON_REPL_ALLOW_RUN_COMMAND"
_HOST_SHELL_MARKER_RE = re.compile(r"(?:^|\s)#\s*host-shell\b")
_HOST_ENV_ALLOW_RE = re.compile(r"(?:^|[;&|\s])(?:AGY_HOST_SHELL=1|AGY_ACCOUNT=[^\s;&|]+)(?:\s|$)")
_RAW_SSH_OPT_OUT_RE = re.compile(r"(?:^|\s)#\s*raw-ssh\b|(?:^|[;&|\s])AGY_ALLOW_RAW_SSH=1(?:\s|$)")
_SSH_ARG_OPTS = frozenset({"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w"})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_PYTHON_CMD_RE = re.compile(r"^python3?(?:\.\d+)?$")
_INLINE_PY_HEREDOC_RE = re.compile(r"(?:^|[;&|\s])(?:[^\s;&|]*/)?python3?(?:\.\d+)?\s+(?:-u\s+)?-\s*<<")

_INTERACTIVE_COMMANDS = frozenset({
    "btop",
    "doas",
    "emacs",
    "htop",
    "less",
    "more",
    "nano",
    "nvim",
    "passwd",
    "screen",
    "su",
    "sudo",
    "tmux",
    "top",
    "vi",
    "vim",
})

_INSPECT_COMMANDS = frozenset({
    "ack",
    "ag",
    "awk",
    "cat",
    "cut",
    "diff",
    "du",
    "egrep",
    "fd",
    "fgrep",
    "file",
    "find",
    "grep",
    "head",
    "jq",
    "la",
    "ll",
    "ls",
    "rg",
    "sed",
    "sort",
    "stat",
    "tail",
    "tree",
    "uniq",
    "wc",
    "yq",
})

_WRAPPER_COMMANDS = frozenset({"builtin", "command", "env", "nice", "nohup", "time", "timeout"})
_SEGMENT_SEPS = frozenset({";", ";;", "&", "&&", "|", "||", "|&", "\n"})

_REASONS = {
    "python": (
        f"Blocked by repl: run Python directly in {RUN_CODE_TOOL} "
        "instead of spawning Python via run_command (variables persist across turns with no shell quoting overhead). "
        "Add # host-shell to CommandLine only if host terminal execution is strictly required."
    ),
    "inspect": (
        f"Blocked by repl: use {RUN_CODE_TOOL} with prebound glob, grep, read, "
        "repl.outline, repl.read_many, or repl.profile (batch with asyncio.gather) instead of shell search/inspection "
        "via run_command. Print only compact selected results. Use native read_file for single-file reads. "
        "Add # host-shell only if host terminal execution is strictly required."
    ),
    "shell": (
        f"Blocked by repl: run this inside {RUN_CODE_TOOL} via r = await bash(...) "
        "(pass timeout_seconds=150 on run for long tests/builds, or use # host-shell if >150s; avoid -v unless debugging one test). "
        "Print 'ok' when r.ok, or r.summary() / r.errors() on failure—never dump passing logs into context. "
        "Use IsDaemon=True for background servers, or add # host-shell only if host terminal execution is strictly required."
    ),
    "remote_ssh": (
        "Blocked by repl: do not run raw ssh/scp directly. Read the remote-host skill and use "
        "await skills.remote_host.run(..., host=...) (or the remote-host CLI) instead of hand-quoted ssh/scp. "
        "For SSH diagnostics (-G/-V/-Q/-O) or explicit SSH debugging, add # raw-ssh or set AGY_ALLOW_RAW_SSH=1."
    ),
}


def _is_raw_remote_ssh_segment(cmd: str, args: list[str]) -> bool:
    if cmd == "scp":
        return True
    if cmd != "ssh":
        return False
    has_dash_t = False
    positionals = 0
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        if arg == "--":
            positionals += n - i - 1
            break
        if arg in ("-V", "-h", "--help", "-G", "-Q") or arg.startswith("-O") or arg == "-O":
            return False
        if arg == "-T":
            has_dash_t = True
            i += 1
            continue
        if arg in _SSH_ARG_OPTS:
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        if arg == "@" and i + 1 < n:
            i += 2
            continue
        positionals += 1
        i += 1
    if has_dash_t and positionals <= 1:
        return False
    return True


def _split_shell_segments(command_line: str) -> list[list[str]]:
    """Split a shell command line into non-empty token segments on shell operators."""
    try:
        lexer = shlex.shlex(command_line, posix=True, punctuation_chars=";&|")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = False
        tokens = list(lexer)
    except ValueError:
        raw_parts = re.split(r"(?:&&|\|\||[;|\n])", command_line)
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


def _unwrap_segment(tokens: list[str]) -> tuple[str, list[str]]:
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
            # Skip option flags belonging to the wrapper (and env's NAME=VAL / timeout's duration).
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


def _is_test_runner_python(cmd: str, args: list[str]) -> bool:
    for idx, arg in enumerate(args):
        if arg == "-m" and idx + 1 < len(args) and args[idx + 1] in ("pytest", "unittest", "nose", "nose2"):
            return True
        if arg.startswith("-m") and arg[2:] in ("pytest", "unittest"):
            return True
    return False


def _is_uv_python(cmd: str, args: list[str]) -> tuple[bool, list[str]]:
    if cmd != "uv":
        return False, []
    # Find 'run' subcommand and inspect the target command inside `uv run ...`.
    i = 0
    while i < len(args):
        if args[i] == "run":
            rest = args[i + 1 :]
            j = 0
            while j < len(rest):
                tok = rest[j]
                if tok in ("--python", "-p", "--directory", "--with", "--with-editable", "--from"):
                    j += 2
                    continue
                if tok.startswith("-"):
                    j += 1
                    continue
                target = Path(tok).name
                if _PYTHON_CMD_RE.match(target):
                    return True, rest[j + 1 :]
                return False, []
            return False, []
        i += 1
    return False, []


def _has_output_redirect(tokens: list[str]) -> bool:
    return any(tok in (">", ">>") or (tok.startswith(">") and not tok.startswith(">&")) for tok in tokens)


def _classify_command(command_line: str) -> str:
    """Return 'allow', 'remote_ssh', 'python', 'inspect', or 'shell'."""
    segments = _split_shell_segments(command_line)
    parsed = [_unwrap_segment(seg) for seg in segments]
    parsed = [(cmd, args, seg) for (cmd, args), seg in zip(parsed, segments) if cmd]

    if not _RAW_SSH_OPT_OUT_RE.search(command_line) and any(
        _is_raw_remote_ssh_segment(cmd, args) for cmd, args, _seg in parsed
    ):
        return "remote_ssh"

    if any(cmd in _INTERACTIVE_COMMANDS for cmd, _args, _seg in parsed):
        return "allow"

    meaningful = [(cmd, args, seg) for cmd, args, seg in parsed if cmd != "cd"]
    if not meaningful:
        return "shell"

    for cmd, args, _seg in meaningful:
        if _PYTHON_CMD_RE.match(cmd) and not _is_test_runner_python(cmd, args):
            return "python"
        is_uv_py, py_args = _is_uv_python(cmd, args)
        if is_uv_py and not _is_test_runner_python("python", py_args):
            return "python"

    if all(cmd in _INSPECT_COMMANDS and not _has_output_redirect(seg) for cmd, _args, seg in meaningful):
        return "inspect"

    return "shell"


def _workspace_from_payload(payload: dict) -> str | None:
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
        return paths[0]
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else None


def handle(payload: dict) -> dict:
    """Decide whether to allow run_command or redirect to agy-python-repl."""
    if os.environ.get(_ENV_OPT_OUT) == "1":
        return {"decision": "allow"}

    call = payload.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "run_command":
        return {"decision": "allow"}

    args = call.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    if args.get("IsDaemon") is True:
        return {"decision": "allow"}

    command_line = args.get("CommandLine")
    if not isinstance(command_line, str) or not command_line.strip():
        return {"decision": "allow"}
    if _classify_command(command_line) == "remote_ssh":
        return {"decision": "deny", "reason": _REASONS["remote_ssh"]}
    if _HOST_ENV_ALLOW_RE.search(command_line):
        return {"decision": "allow"}
    pyskill_hit = detect_pyskill_cli_invocation(
        command_line,
        discover_pyskill_commands(_workspace_from_payload(payload)),
    )
    if pyskill_hit is not None:
        cli_name, import_name = pyskill_hit
        return {
            "decision": "deny",
            "reason": (
                f"Blocked by repl: '{cli_name}' is available as Python skill skills.{import_name} in {RUN_CODE_TOOL}. "
                f"Call skills.{import_name} directly (use await skills.describe({cli_name!r}) for PYSKILL docs, "
                f"or await skills.reload({cli_name!r}) after editing source). "
                "Set AGY_HOST_SHELL=1 only when testing the CLI binary itself or running a >150s host-shell task."
            ),
        }
    if _HOST_SHELL_MARKER_RE.search(command_line):
        if _classify_command(command_line) == "remote_ssh":
            return {"decision": "deny", "reason": _REASONS["remote_ssh"]}
        if _INLINE_PY_HEREDOC_RE.search(command_line):
            return {
                "decision": "deny",
                "reason": (
                    f"Blocked by repl: do not use # host-shell to run inline Python heredocs (python3 - <<). "
                    f"Run Python directly in {RUN_CODE_TOOL}. If you reloaded the repl plugin via "
                    f"'agy plugin disable repl && agy plugin enable repl', {RUN_CODE_TOOL} reconnects automatically—"
                    "probe it directly instead of falling back to # host-shell."
                ),
            }
        if _classify_command(command_line) == "python":
            return {
                "decision": "deny",
                "reason": (
                    f"Blocked by repl: do not use # host-shell to bypass {RUN_CODE_TOOL} for Python "
                    f"(python3 -c, -m py_compile, or scripts). Run Python directly in {RUN_CODE_TOOL}, "
                    "or set AGY_HOST_SHELL=1 only if host-shell execution is strictly required."
                ),
            }
        return {"decision": "allow"}

    category = _classify_command(command_line)
    if category == "allow":
        return {"decision": "allow"}
    return {"decision": "deny", "reason": _REASONS[category]}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except (OSError, ValueError):
        print(json.dumps({"decision": "allow"}))
        return 0
    if not isinstance(payload, dict):
        payload = {}
    print(json.dumps(handle(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
