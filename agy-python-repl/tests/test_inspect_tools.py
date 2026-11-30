"""Tests for high-density inspection primitives: read_many, outline, and profile."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agy_python_repl.manager import KernelManager


class InspectToolsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.workspace / "data"

    def new_manager(self) -> KernelManager:
        manager = KernelManager(data_dir=self.data, skill_roots=[], project_skill_roots=[])
        self.addAsyncCleanup(manager.shutdown_all)
        return manager

    async def test_read_many_reads_glob_and_isolates_errors(self) -> None:
        repo = self.workspace / "repo"
        repo.mkdir()
        (repo / "alpha.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        (repo / "beta.txt").write_text("hello\nworld\n", encoding="utf-8")
        (repo / "binary.bin").write_bytes(b"\x00\x01\x02")

        manager = self.new_manager()
        res = await manager.run_code(
            "files = await glob('**/*', 'repo')\n"
            "batch = await repl.read_many(files, limit=10)\n"
            "missing = await repl.read_many(['repo/alpha.py', 'repo/absent.txt', 'repo/binary.bin'])\n"
            "print(repr(batch))\n"
            "(batch.totalFiles, batch.totalLines, sorted(missing.files), sorted(missing.errors), "
            "repl.preview(batch)['unsupported'], (await repl.size(batch, details=True))['length'])",
            cwd=self.workspace,
        )
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("read_many", res["stdout"])
        self.assertEqual(
            res["result"],
            "(2, 4, ['repo/alpha.py'], ['repo/absent.txt', 'repo/binary.bin'], False, 5)",
        )

    async def test_outline_extracts_python_js_markdown_json_toml_and_respects_private(self) -> None:
        repo = self.workspace / "src"
        repo.mkdir()
        (repo / "app.py").write_text(
            "class Service(Base):\n"
            "    \"\"\"Handle requests.\"\"\"\n"
            "    def run(self, item, *, strict=True):\n"
            "        \"\"\"Run one item.\"\"\"\n"
            "        return item\n"
            "    def _secret(self):\n"
            "        pass\n"
            "async def fetch(url):\n"
            "    return url\n"
            "def _helper():\n"
            "    pass\n",
            encoding="utf-8",
        )
        (repo / "ui.ts").write_text(
            "export interface Config { port: number }\n"
            "export async function startServer(port: number) {}\n"
            "export class Client {}\n",
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Title\n```python\n# not a heading\n```\n## Usage\n### Options\n", encoding="utf-8")
        (repo / "meta.json").write_text('{"name": "demo", "items": [1, 2, 3]}', encoding="utf-8")
        (repo / "cfg.toml").write_text('[project]\nname = "demo"\nversion = "1.0"\n', encoding="utf-8")

        manager = self.new_manager()
        res = await manager.run_code(
            "pub = await repl.outline('src')\n"
            "priv = await repl.outline('src/app.py', include_private=True)\n"
            "print(repr(pub))\n"
            "app_syms = pub.files['app.py']\n"
            "priv_names = [s['name'] for s in priv.files[next(iter(priv.files))]]\n"
            "priv_methods = [m['name'] for m in priv.files[next(iter(priv.files))][0]['children']]\n"
            "(pub.totalFiles, app_syms[0]['name'], [c['name'] for c in app_syms[0]['children']], "
            "app_syms[1]['signature'], priv_names, priv_methods, "
            "[s['name'] for s in pub.files['README.md']], "
            "[s['name'] for s in pub.files['meta.json']], "
            "[s['name'] for s in pub.files['cfg.toml']], "
            "len(pub.files['ui.ts']))",
            cwd=self.workspace,
        )
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("class Service(Base)", res["stdout"])
        self.assertIn("def run(self, item, *, strict=True)", res["stdout"])
        self.assertNotIn("not a heading", res["stdout"])
        self.assertEqual(
            res["result"],
            "(5, 'Service', ['run'], 'async def fetch(url)', "
            "['Service', 'fetch', '_helper'], ['run', '_secret'], "
            "['Title', 'Usage', 'Options'], ['name', 'items'], ['project'], 3)",
        )

    async def test_profile_supports_tables_dicts_sequences_counters_sync_await_and_reload(self) -> None:
        manager = self.new_manager()
        res = await manager.run_code(
            "rows = [\n"
            "    {'id': 1, 'score': 10.0, 'tag': 'a'},\n"
            "    {'id': 2, 'score': 20.0, 'tag': 'a'},\n"
            "    {'id': 3, 'score': None, 'tag': 'b'},\n"
            "]\n"
            "p_tbl = repl.profile(rows)\n"
            "p_tbl_await = await repl.profile(rows)\n"
            "p_dict = repl.profile({'k1': [1, 2], 'k2': 'abc'})\n"
            "p_seq = repl.profile([10, 20, 30, 30])\n"
            "p_cnt = repl.profile(Counter({'x': 5, 'y': 2}))\n"
            "print(repr(p_tbl))\n"
            "(p_tbl == p_tbl_await, p_tbl.rows, p_tbl.totalColumns, "
            "p_tbl.columns[1]['nulls'], p_tbl.columns[1]['min'], p_tbl.columns[1]['median'], p_tbl.columns[1]['max'], "
            "p_dict.count, p_seq.median, p_cnt.count, repl.preview(p_tbl)['unsupported'])",
            cwd=self.workspace,
        )
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("profile · table · 3 rows × 3 cols", res["stdout"])
        self.assertEqual(
            res["result"],
            "(True, 3, 3, 1, 10.0, 15.0, 20.0, 2, 25.0, 7, False)",
        )

        # Verify _ProfileResult survives snapshot reload cleanly.
        await manager.shutdown_all()
        reloaded = await self.new_manager().run_code(
            "(p_tbl.rows, p_tbl.columns[0]['name'], 'profile · table' in repr(p_tbl))",
            cwd=self.workspace,
        )
        self.assertEqual(reloaded["status"], "ok", reloaded)
        self.assertEqual(reloaded["result"], "(3, 'id', True)")


if __name__ == "__main__":
    unittest.main()
