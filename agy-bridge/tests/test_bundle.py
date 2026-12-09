"""Start the standalone agy-bridge plugin the way Antigravity starts an MCP server."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from string import Template
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]


def _real_uv() -> Path:
    uv = Path(shutil.which("uv") or "uv").resolve()
    if uv.name == "mise":
        return Path(subprocess.check_output([uv, "which", "uv"], text=True).strip()).resolve()
    return uv


class StandaloneBridgeBundleTests(unittest.IsolatedAsyncioTestCase):
    def test_bundle_preserves_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as dirname:
            dest = Path(dirname)
            sentinel = dest / "existing.txt"
            sentinel.write_text("keep", encoding="utf-8")
            result = subprocess.run(["sh", str(ROOT / "scripts/bundle.sh"), str(dest)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

    @unittest.skipUnless(shutil.which("uv"), "the standalone launcher requires uv")
    async def test_manifest_starts_server_and_bundles_monitor_core_and_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as dirname:
            root = Path(dirname).resolve()
            bundle = root / "installed bridge"
            workspace = root / "example project"
            workspace.mkdir()
            subprocess.run(["sh", str(ROOT / "scripts/bundle.sh"), str(bundle)], check=True, capture_output=True)
            self.assertEqual((bundle / "LICENSE").read_bytes(), (ROOT.parent / "LICENSE").read_bytes())
            self.assertTrue((bundle / "_bundled/monitor_core/__init__.py").is_file())
            self.assertTrue((bundle / "_bundled/agentkit/remote/__init__.py").is_file())
            sidecar = bundle / "sidecars" / "app-bridge"
            manifest = json.loads((sidecar / "sidecar.json").read_text(encoding="utf-8"))
            self.assertTrue((sidecar / manifest["args"][0]).is_file())
            self.assertTrue((bundle / "skills/agy-use/scripts/agy-use").is_file())
            hosts_proc = subprocess.run(
                [sys.executable, "-B", str(bundle / "skills/agy-use/scripts/agy-use"), "hosts", "--json"],
                env={"HOME": str(root), "XDG_STATE_HOME": str(root / "state"), "PATH": os.defpath},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertTrue(json.loads(hosts_proc.stdout)["ok"])
            plugin_name = json.loads((bundle / "plugin.json").read_text(encoding="utf-8"))["name"]
            config = json.loads((bundle / "mcp_config.json").read_text(encoding="utf-8"))
            server_name, = config["mcpServers"]
            server = config["mcpServers"][server_name]
            uv = _real_uv()
            local_uv = root / ".local" / "bin" / "uv"
            local_uv.parent.mkdir(parents=True)
            local_uv.symlink_to(uv)
            variables = {"PLUGIN_ROOT": str(bundle), "PLUGIN_DATA": str(root / "plugin data")}
            env = {
                **variables,
                "HOME": str(root),
                "PATH": os.defpath,
                "UV_CACHE_DIR": subprocess.check_output([uv, "cache", "dir"], text=True).strip(),
                "UV_PYTHON_INSTALL_DIR": subprocess.check_output([uv, "python", "dir"], text=True).strip(),
            }
            params = StdioServerParameters(
                command=server["command"],
                cwd=workspace,
                env=env,
                args=[Template(arg).substitute(variables) for arg in server["args"]],
            )
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                for name in ("monitor", "monitor_output", "monitor_kill", "monitor_list", "monitor_control", "monitor_config"):
                    self.assertIn(name, tools)
                    self.assertNotIn("conversation_id", tools[name].inputSchema["properties"])

                def run_bundle_hook(event: str, payload: dict) -> dict:
                    cmd = ["python3", str(bundle / "hooks" / "inject_session.py")]
                    if event == "PostToolUse":
                        cmd.append("--post-tool-use")
                    proc = subprocess.run(
                        cmd,
                        cwd=bundle,
                        input=json.dumps(payload),
                        env={**os.environ, **variables},
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    return json.loads(proc.stdout)

                call_list = {
                    "id": "bundle-list-1",
                    "name": f"mcp_{plugin_name}_{server_name}_monitor_list",
                    "args": {},
                }
                self.assertEqual(
                    run_bundle_hook("PreToolUse", {"conversationId": "sample-session", "toolCall": call_list}),
                    {"decision": "allow"},
                )
                res = await session.call_tool("monitor_list", {})
                self.assertFalse(res.structuredContent["ok"])
                self.assertEqual(res.structuredContent["error_code"], "sidecar-unavailable")
                self.assertEqual(
                    run_bundle_hook("PostToolUse", {"conversationId": "sample-session", "toolCall": call_list}),
                    {},
                )
            self.assertFalse(any(bundle.rglob("__pycache__")))
            self.assertFalse(any(bundle.rglob("*.egg-info")))
