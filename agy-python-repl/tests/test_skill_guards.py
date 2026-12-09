"""Tests for single-doc SKILL.md discovery, CLI interception, session guidance, and skills.reload."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agy_python_repl.builtin_tools import ToolCallError, create_builtin_tools
from agy_python_repl.manager import KernelManager
from agy_python_repl.skill_guards import (
    detect_pyskill_cli_invocation,
    discover_pyskill_commands,
    find_pyskill_sibling,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_hook(name: str):
    path = ROOT / "hooks" / name
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py"), path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REDIRECT_READ = _load_hook("redirect_read.py")
REDIRECT_SHELL = _load_hook("redirect_shell.py")


class SkillGuardUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.skills_root = self.root / "skills"
        self.ws = self.root / "workspace"
        self.ws.mkdir()

        self.pyskill = self.skills_root / "demo-tool"
        (self.pyskill / "src" / "demo_tool").mkdir(parents=True)
        (self.pyskill / "SKILL.md").write_text("---\nname: demo-tool\ndescription: Demo\n---\nPY & CLI\n", encoding="utf-8")
        (self.pyskill / "src" / "demo_tool" / "__init__.py").write_text("def ping(): return 'pong'\n", encoding="utf-8")

        self.legacy_skill = self.skills_root / "legacy-tool"
        (self.legacy_skill / "src" / "legacy_tool").mkdir(parents=True)
        (self.legacy_skill / "SKILL.md").write_text("---\nname: legacy-tool\ndescription: Legacy\n---\nCLI\n", encoding="utf-8")
        (self.legacy_skill / "PYSKILL.md").write_text("---\nname: legacy-tool\ndescription: Legacy\n---\nPY\n", encoding="utf-8")
        (self.legacy_skill / "src" / "legacy_tool" / "__init__.py").write_text("def ping(): return 'legacy'\n", encoding="utf-8")

        self.cli_only = self.skills_root / "cli-only"
        self.cli_only.mkdir(parents=True)
        (self.cli_only / "SKILL.md").write_text("---\nname: cli-only\ndescription: CLI only\n---\nCLI\n", encoding="utf-8")

        self.proj_skill = self.ws / ".agents" / "skills" / "proj-tool"
        (self.proj_skill / "src").mkdir(parents=True)
        (self.proj_skill / "SKILL.md").write_text("---\nname: proj-tool\ndescription: Proj\n---\nPY\n", encoding="utf-8")
        (self.proj_skill / "src" / "proj_tool.py").write_text("VALUE = 1\n", encoding="utf-8")

    def test_discover_pyskill_commands_only_picks_python_backed_skills(self) -> None:
        with patch.dict(os.environ, {"AGY_PYTHON_REPL_SKILL_ROOTS": ""}, clear=False):
            found = discover_pyskill_commands(roots=[self.skills_root, self.ws / ".agents" / "skills"])
        self.assertEqual(found, {"demo-tool": "demo_tool", "legacy-tool": "legacy_tool", "proj-tool": "proj_tool"})
        self.assertNotIn("cli-only", found)

    def test_hooks_json_registers_read_redirect(self) -> None:
        config = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("agy-python-repl-skill-read-redirect", config)
        entry = config["agy-python-repl-skill-read-redirect"]["PreToolUse"][0]
        self.assertEqual(entry["matcher"], "^read_file$")
        self.assertEqual(entry["hooks"][0]["command"], "python3 ./hooks/redirect_read.py")

    def test_redirect_read_allows_skill_md_without_forcing_pyskill_redirect(self) -> None:
        for target in (
            self.pyskill / "SKILL.md",
            self.legacy_skill / "SKILL.md",
            self.cli_only / "SKILL.md",
            self.pyskill / "src" / "demo_tool" / "__init__.py",
        ):
            payload = {"conversationId": "conv-1", "toolCall": {"name": "read_file", "args": {"Path": str(target)}}}
            self.assertIsNone(find_pyskill_sibling(target))
            self.assertEqual(REDIRECT_READ.handle(payload), {"decision": "allow"})

    def test_redirect_shell_denies_pyskill_cli_unless_host_env_set(self) -> None:
        with patch.dict(os.environ, {"AGY_PYTHON_REPL_SKILL_ROOTS": str(self.skills_root)}):
            for cmd in (
                "demo-tool health --json",
                f"{self.pyskill}/scripts/demo-tool monitor list",
                "ENV_VAR=1 env timeout 10 demo-tool ping",
                "demo-tool health # host-shell",
            ):
                with self.subTest(cmd=cmd):
                    res = REDIRECT_SHELL.handle({
                        "conversationId": "conv-1",
                        "workspacePaths": [str(self.ws)],
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                    })
                    self.assertEqual(res["decision"], "deny")
                    self.assertIn("skills.demo_tool", res["reason"])

            allowed_echo = REDIRECT_SHELL.handle({
                "conversationId": "conv-1",
                "workspacePaths": [str(self.ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": "AGY_HOST_SHELL=1 echo 'demo-tool ok'"}},
            })
            self.assertEqual(allowed_echo, {"decision": "allow"})

            allowed_env = REDIRECT_SHELL.handle({
                "conversationId": "conv-1",
                "workspacePaths": [str(self.ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": "AGY_HOST_SHELL=1 demo-tool health"}},
            })
            self.assertEqual(allowed_env, {"decision": "allow"})

            allowed_cli_only = REDIRECT_SHELL.handle({
                "conversationId": "conv-1",
                "workspacePaths": [str(self.ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": "cli-only run # host-shell"}},
            })
            self.assertEqual(allowed_cli_only, {"decision": "allow"})

    def test_session_start_announces_discovered_skills_and_stays_idempotent(self) -> None:
        data_dir = self.root / "data"
        env = {
            **os.environ,
            "HOME": str(self.root),
            "PLUGIN_DATA": str(data_dir),
            "AGY_PYTHON_REPL_SKILL_ROOTS": str(self.skills_root),
        }
        payload = json.dumps({"conversationId": "conv-skills-1", "workspacePaths": [str(self.ws)]})
        first = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "session_start.py")],
            input=payload, text=True, capture_output=True, env=env, check=True,
        )
        steps = json.loads(first.stdout)["injectSteps"]
        self.assertEqual(len(steps), 1)
        msg = steps[0]["systemMessage"]["systemMessage"]
        self.assertIn("demo_tool", msg)
        self.assertIn("SKILL.md", msg)

        second = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "session_start.py"), "--pre-invocation"],
            input=payload, text=True, capture_output=True, env=env, check=True,
        )
        self.assertEqual(json.loads(second.stdout), {})

        extra = self.skills_root / "extra-tool"
        (extra / "src" / "extra_tool").mkdir(parents=True)
        (extra / "SKILL.md").write_text("---\nname: extra-tool\ndescription: Extra\n---\nPY\n", encoding="utf-8")
        third = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "session_start.py"), "--pre-invocation"],
            input=payload, text=True, capture_output=True, env=env, check=True,
        )
        self.assertEqual(json.loads(third.stdout), {})


class ReplSkillGuardsTests(unittest.IsolatedAsyncioTestCase):
    async def test_builtin_read_and_bash_guard_pyskills_and_kernel_reload(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            skills_dir = root / "skills"
            single = skills_dir / "single-tool"
            single_pkg = single / "src" / "single_tool"
            single_pkg.mkdir(parents=True)
            (single / "SKILL.md").write_text("---\nname: single-tool\ndescription: Single\n---\nSingle SKILL\n", encoding="utf-8")
            (single_pkg / "__init__.py").write_text("def ping(): return 'single'\n", encoding="utf-8")

            skill = skills_dir / "fixture-tool"
            pkg = skill / "src" / "fixture_tool"
            pkg.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: fixture-tool\ndescription: Fixture\n---\nPY & CLI\n", encoding="utf-8")
            (skill / "PYSKILL.md").write_text("---\nname: fixture-tool\ndescription: Fixture\n---\nPY\n", encoding="utf-8")
            mod_file = pkg / "__init__.py"
            mod_file.write_text("def ping(): return 'v1'\n", encoding="utf-8")

            cli_only = skills_dir / "plain-cli"
            cli_only.mkdir(parents=True)
            (cli_only / "SKILL.md").write_text("---\nname: plain-cli\ndescription: Plain\n---\nCLI\n", encoding="utf-8")

            tools = create_builtin_tools()
            single_doc = await tools["read"](str(single / "SKILL.md"))
            self.assertIn("Single SKILL", single_doc.text)
            doc = await tools["read"](str(skill / "SKILL.md"))
            self.assertIn("PY & CLI", doc.text)
            plain_doc = await tools["read"](str(cli_only / "SKILL.md"))
            self.assertIn("CLI", plain_doc.text)

            manager = KernelManager(data_dir=root / "data", skill_roots=[skills_dir], project_skill_roots=[])
            try:
                described = await manager.run_code("(await skills.describe('single-tool'))['documentation']", cwd=root)
                self.assertEqual(described["status"], "ok")
                self.assertIn("Single SKILL", described["result"])

                blocked = await manager.run_code("await bash('fixture-tool status')", cwd=root)
                self.assertEqual(blocked["status"], "error")
                self.assertIn("skills.fixture_tool", blocked["error"]["evalue"])

                echo_ok = await manager.run_code("r = await bash('echo fixture-tool'); r.stdout.text.strip()", cwd=root)
                self.assertEqual(echo_ok["status"], "ok")
                self.assertEqual(echo_ok["result"], "'fixture-tool'")

                first_call = await manager.run_code("skills.fixture_tool.ping()", cwd=root)
                self.assertEqual(first_call["result"], "'v1'")

                old_mtime = mod_file.stat().st_mtime
                mod_file.write_text("def ping(): return 'v2'\ndef extra(): return 99\n", encoding="utf-8")
                os.utime(mod_file, (old_mtime + 5.0, old_mtime + 5.0))

                listed = await manager.run_code("[r.get('stale') for r in await skills.list() if r['import_name'] == 'fixture_tool']", cwd=root)
                self.assertEqual(listed["result"], "[True]")

                reloaded = await manager.run_code("await skills.reload('fixture-tool')", cwd=root)
                self.assertEqual(reloaded["status"], "ok")
                after = await manager.run_code("(skills.fixture_tool.ping(), skills.fixture_tool.extra())", cwd=root)
                self.assertEqual(after["result"], "('v2', 99)")
            finally:
                await manager.shutdown_all()


if __name__ == "__main__":
    unittest.main()
