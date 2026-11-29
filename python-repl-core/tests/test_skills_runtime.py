"""Tests for the generic `skills.*` namespace loader and import guard."""

from __future__ import annotations

import asyncio
import builtins
import sys
import tempfile
import unittest
from pathlib import Path

from python_repl_core import panel_preview
from python_repl_core.introspect import measure_size
from python_repl_core.preview import preview
from python_repl_core.skill_listing import SkillList, SkillPage
from python_repl_core.skills_runtime import _SkillsNamespace, install_skills_import_guard


class SkillListDisplayTests(unittest.TestCase):
    def test_list_and_page_remain_inspectable_containers(self) -> None:
        rows = [{"name": "example-reader", "status": "available", "description": "fixture detail"}]
        for value in (SkillList(rows), SkillPage(items=rows, total=1, next_cursor=None)):
            with self.subTest(value=type(value).__name__):
                self.assertEqual(measure_size(value)["length"], len(value))
                self.assertIn("fixture detail", preview(value)["text"])
                inspected = panel_preview.preview({"catalog": value}, "catalog", 1, 1)
                self.assertEqual(inspected["kind"], "json")
                self.assertIn("example-reader", str(inspected["value"]))

    def test_long_failure_reasons_and_names_are_bounded_without_losing_rows(self) -> None:
        rows = SkillList({"name": f"skill-{i}", "status": "loaded"} for i in range(60))
        rows.append({"name": "broken", "status": "failed", "error": "one\n" + "界" * 5000})
        text = str(rows)
        self.assertLess(text.index("Unavailable"), text.index("Available"))
        self.assertIn("(+48 more)", text)
        self.assertLess(len(text.encode()), 500)
        self.assertEqual(len(rows[-1]["error"]), 5004)


class SkillsImportGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_import = builtins.__import__
        self._orig_path = list(sys.path)
        self._orig_modules = set(sys.modules)
        self.addCleanup(self._restore_env)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

        pkg = self.root / "fixture-reader" / "src" / "fixture_reader"
        sub = pkg / "nested"
        sub.mkdir(parents=True)
        (pkg / "__init__.py").write_text("ANSWER = 42\n", encoding="utf-8")
        (sub / "__init__.py").write_text("VALUE = 99\n", encoding="utf-8")
        (self.root / "fixture-reader" / "PYSKILL.md").write_text("# fixture-reader\n", encoding="utf-8")

        self.skills_ns = _SkillsNamespace()
        report = self.skills_ns._register_all([
            {
                "name": "fixture-reader",
                "import_name": "fixture_reader",
                "description": "Fixture",
                "directory": str(self.root / "fixture-reader"),
                "source_root": str(self.root / "fixture-reader" / "src"),
                "doc_path": str(self.root / "fixture-reader" / "PYSKILL.md"),
                "is_project": False,
            }
        ])
        self.assertEqual(report["failed"], {})
        self.ns: dict = {"__builtins__": builtins, "skills": self.skills_ns}
        install_skills_import_guard(self.ns, self.skills_ns)

    def _restore_env(self) -> None:
        builtins.__import__ = self._orig_import
        sys.path[:] = self._orig_path
        for name in list(sys.modules):
            if name not in self._orig_modules:
                sys.modules.pop(name, None)

    def test_supports_bare_from_and_dotted_skill_imports(self) -> None:
        exec("import skills", self.ns)
        self.assertIs(self.ns["skills"], self.skills_ns)

        exec("import skills.fixture_reader", self.ns)
        self.assertEqual(self.ns["skills"].fixture_reader.ANSWER, 42)

        exec("import skills.fixture_reader as reader", self.ns)
        self.assertEqual(self.ns["reader"].ANSWER, 42)

        exec("from skills import fixture_reader", self.ns)
        self.assertEqual(self.ns["fixture_reader"].ANSWER, 42)

        exec("from skills.fixture_reader import ANSWER", self.ns)
        self.assertEqual(self.ns["ANSWER"], 42)

        exec("import skills.fixture_reader.nested as nested", self.ns)
        self.assertEqual(self.ns["nested"].VALUE, 99)

        exec("from skills.fixture_reader.nested import VALUE", self.ns)
        self.assertEqual(self.ns["VALUE"], 99)

        exec("from skills.fixture_reader import nested as nested2", self.ns)
        self.assertEqual(self.ns["nested2"].VALUE, 99)

    def test_missing_skill_or_attribute_raises_standard_import_errors(self) -> None:
        with self.assertRaises(ModuleNotFoundError):
            exec("import skills.missing_skill", self.ns)

        with self.assertRaises(ModuleNotFoundError):
            exec("from skills.missing_skill import x", self.ns)

        with self.assertRaises(ImportError):
            exec("from skills import missing_skill", self.ns)

        with self.assertRaises(ImportError):
            exec("from skills.fixture_reader import NOT_THERE", self.ns)


    def test_unknown_skill_points_to_the_kernel_catalog_and_project_directory(self) -> None:
        for lookup in (self.skills_ns.describe, self.skills_ns.retry):
            with self.subTest(lookup=lookup.__name__):
                with self.assertRaisesRegex(KeyError, "Unknown skill 'missing_skill'") as error:
                    asyncio.run(lookup("missing_skill"))
                self.assertIn("await skills.list()", str(error.exception))
                self.assertIn("project directory", str(error.exception))

        with self.assertRaisesRegex(AttributeError, "No Python skill named 'missing_skill'") as error:
            self.skills_ns.missing_skill
        self.assertIn("await skills.list()", str(error.exception))
        self.assertIn("project directory", str(error.exception))

    def test_known_name_returns_instructions_and_duplicate_keeps_its_own_error(self) -> None:
        result = asyncio.run(self.skills_ns.describe("fixture-reader"))
        self.assertEqual(result["documentation"], "# fixture-reader\n")

        first = self.skills_ns._entries["fixture_reader"]
        other = self.root / "another-location" / "fixture-reader"
        second = {
            **first,
            "directory": str(other),
            "source_root": str(other / "src"),
            "doc_path": str(other / "PYSKILL.md"),
        }
        duplicate = _SkillsNamespace()
        duplicate._register_all([first, second])
        listed = asyncio.run(duplicate.list())
        self.assertEqual({row["directory"] for row in listed}, {first["directory"], second["directory"]})
        self.assertTrue(all(row["status"] == "failed" for row in listed))
        self.assertIn("Ambiguous duplicate skill", str(listed))
        with self.assertRaisesRegex(KeyError, "duplicate definitions") as error:
            asyncio.run(duplicate.describe("fixture-reader"))
        self.assertNotIn("await skills.list()", str(error.exception))


if __name__ == "__main__":
    unittest.main()
