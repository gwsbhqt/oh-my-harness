"""Keep original session copy manifests readable while isolating each session's list."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from python_repl_core import recovery_copies

try:
    import dill
except ImportError:
    dill = None


class RecoveryCopyViews(unittest.TestCase):
    def test_display_never_calls_hooks_on_values_or_mutated_metadata(self):
        calls = []

        class Trap:
            def __repr__(self):
                calls.append("repr")
                raise AssertionError("rendered a stored object")
            __str__ = __repr__

        value = Trap()
        names = ["x" * 1000 + str(i) for i in range(25)]
        saved = recovery_copies.SaveCopyResult(copy_id="1" * 32, saved=names, skipped=[])
        read = recovery_copies.ReadCopyResult(values={k: value for k in names}, failed=[], skipped=[])
        for receipt in (saved, read):
            self.assertLess(len(str(receipt).encode()), 1024)
            self.assertIn("more", repr(receipt))
            self.assertTrue(callable(receipt.values))
        self.assertIs(read["values"][names[0]], value)
        read.failed.append({"name": value, "reason": value})
        self.assertIn("<invalid text>", str(read))
        read["values"] = value
        self.assertIn("unavailable view", repr(read))
        self.assertEqual(calls, [])


@unittest.skipIf(dill is None, "dill is an optional kernel dependency")
class RecoveryCopyFormat(unittest.TestCase):
    def test_existing_copy_layout_reads_into_an_independent_dictionary(self):
        project = Path(__file__).resolve().parents[2]
        paths = [str(project / "dsh-python-repl/vendor/prime"), str(project / "dsh-python-repl/python/compat")]
        self.enterContext(patch.object(sys, "path", paths + sys.path))
        self.enterContext(patch.object(sys, "dont_write_bytecode", True))
        from rlm import repl
        from python_repl_core.snapshot_names import install_snapshot_names

        install_snapshot_names(dill._dill, legacy_underscore_aliases=False)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        owner = root / "owner"
        sibling = root / "sibling"
        copy_id = "1" * 32
        folder = owner / "copies" / copy_id
        folder.mkdir(parents=True)
        manifest = folder / "manifest.json"
        skipped = [{"name": "archived", "reason": "archived; explicitly unarchive it before saving a copy"}]
        rows = [3, 5]
        result = repl._snapshot_state({"rows": rows, "same": rows}, str(folder / "values.dill"), str(manifest),
                                      repl.DEFAULT_SNAPSHOT_MAX_BYTES, repl.DEFAULT_SNAPSHOT_MAX_VARIABLE_BYTES, False)
        self.assertEqual(result["saved"], ["rows", "same"])
        old = json.loads(manifest.read_text())
        old.update(copyId=copy_id, session=owner.name, skipped=skipped)
        manifest.write_text(json.dumps(old))

        self.assertEqual(recovery_copies.list_copies(owner), [copy_id])
        self.assertEqual(recovery_copies.list_copies(sibling), [])
        with self.assertRaises(FileNotFoundError):
            recovery_copies.read(sibling, copy_id)
        with patch.dict(vars(sys.modules["__main__"]), {"rows": "existing live value"}):
            restored = recovery_copies.read(owner, copy_id)
            self.assertEqual(restored.source_copy_id, copy_id)
            self.assertIn(copy_id, str(restored))
            self.assertEqual(restored["failed"], [])
            self.assertEqual(restored["skipped"], skipped)
            self.assertIs(restored["values"]["rows"], restored["values"]["same"])
            restored["values"]["rows"].append(8)
            self.assertEqual(recovery_copies.read(owner, copy_id)["values"]["rows"], [3, 5])
            self.assertEqual(vars(sys.modules["__main__"])["rows"], "existing live value")
        old["session"] = sibling.name
        manifest.write_text(json.dumps(old))
        self.assertEqual(recovery_copies.list_copies(owner), [])
        with self.assertRaises(ValueError):
            recovery_copies.read(owner, copy_id)
