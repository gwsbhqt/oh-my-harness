import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))
"""Session-analysis regressions for bounded tool views and input validation."""
import json
import pickle
import tempfile
import unittest
from unittest.mock import patch

import dsh_kernel
import repl_info
from bootstrap import _Repl
from python_repl_core.recovery_copies import ReadCopyResult, SaveCopyResult
from test_bridge import BASH_OK, use_cell, reply_with


class ResultSafety(unittest.IsolatedAsyncioTestCase):
    async def call(self, tool, value):
        use_cell("safety", host=reply_with(value))
        return await dsh_kernel.call_tool(tool, {})

    async def test_mutation_views_keep_full_value_without_dumping_content(self):
        value = {"path": "/tmp/a", "operation": "update", "before": "BEFORE" * 300000, "after": "AFTER" * 300000}
        for tool in ("write", "edit"):
            result = await self.call(tool, value)
            self.assertEqual(result, value)
            self.assertEqual(json.loads(json.dumps(result)), value)
            shown = repr(result)
            self.assertLess(len(shown), 1500)
            self.assertIn("/tmp/a", shown)
            self.assertIn("before", shown)
            self.assertIn("after", shown)
            self.assertNotIn("BEFORE", shown)
            self.assertNotIn("AFTER", shown)

    async def test_batch_view_is_bounded_too(self):
        use_cell("safety", host=reply_with({"path": "/tmp/a", "before": "x" * 100000, "after": "y" * 100000}))
        result = await dsh_kernel.call_tool("edit", {"file_path": "/tmp/a", "edits": [
            {"old_string": str(i), "new_string": str(i + 1)} for i in range(100)]})
        self.assertEqual(result["applied"], 100)
        self.assertEqual(len(result["results"][-1]["after"]), 100000)
        self.assertLess(len(repr(result)), 3000)
        self.assertIn("100", repr(result))

    async def test_promoted_receipt_keeps_output_and_collection_not_success(self):
        value = {"kind": "promoted", "jobId": "bash-42", "timeoutMs": 7, "output": "partial\noutput"}
        result = await self.call("bash", value)
        self.assertEqual(result, value)
        shown = repr(result)
        for text in ("promoted", "bash-42", "7ms", "partial\noutput", "`await` this value", "not a final result"):
            self.assertIn(text, shown)
        self.assertNotIn("exitCode=0", shown)

    async def test_read_view_warns_about_unknown_byte_completeness(self):
        result = await self.call("read", {"path": "/tmp/a", "offset": 1, "totalLines": 1,
            "lines": [{"number": 1, "text": "x... (line truncated to 2000 chars)"}]})
        self.assertIn("byte completeness", repr(result))
        self.assertIn("read_window", repr(result))
        with self.assertRaisesRegex(ValueError, "read.*byte completeness"):
            dsh_kernel.require_complete(result)

    def test_failed_bash_teaches_explicit_failure_analysis(self):
        with self.assertRaisesRegex(ValueError, "check_exit=False.*failed output"):
            dsh_kernel.require_complete(dict(BASH_OK, exitCode=2))
        with self.assertRaises(ValueError):
            dsh_kernel.require_complete(dict(BASH_OK, exitCode=2, stdout={"text": "tail", "truncated": True}), check_exit=False)
        with self.assertRaisesRegex(ValueError, "truncation flag"):
            dsh_kernel.require_complete(dict(BASH_OK, stdout={"text": "unknown"}))

    async def assert_stored_fields(self, result, raw, *, upstream="not_checked"):
        api = _Repl(repl_info, 1)
        with patch.object(type(result), "__repr__", side_effect=AssertionError("rendered receipt")) as rich:
            shown = await api.preview(result)
            size = await api.size(result, details=True)
        rich.assert_not_called()
        self.assertEqual(shown["text"], repr(raw))
        self.assertEqual(shown["reasons"], [])
        self.assertEqual(shown["upstream_completeness"], upstream)
        self.assertEqual(size["length"], len(raw))
        self.assertEqual((size["chars"], size["over_budget"], size["status"]), (None, None, "unknown"))

    async def test_inspect_returned_receipts_as_their_stored_dicts(self):
        change = {"path": "entry.txt", "before": "old", "after": "new"}
        row = {"path": "entry.txt", "lineNumber": 9, "line": "stored hit"}
        for tool, raw in (
            ("read", {"path": "entry.txt", "offset": 9, "totalLines": 20,
                      "lines": [{"number": 9, "text": "retained prefix", "truncated": True}]}),
            ("write", {**change, "operation": "update"}), ("edit", change),
            ("bash", {**BASH_OK, "exitCode": 3}),
            ("grep", {"matches": [row], "skippedDirectories": ["cache"]}),
            ("glob", {"root": ".", "paths": ["entry.txt"]}),
            ("job_output", {"job": {"id": "job", "status": "completed"}, "text": "final"}),
        ):
            with self.subTest(tool=tool):
                result = await self.call(tool, raw)
                with (
                    patch("builtins.open", side_effect=AssertionError("reread file")),
                    patch.object(Path, "open", side_effect=AssertionError("reread file")),
                ):
                    await self.assert_stored_fields(result, raw)
                self.assertEqual(result, raw)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "entry.txt"
            path.write_text("old", encoding="utf-8")
            use_cell("batch", host=reply_with(change))
            batch = await dsh_kernel.call_tool("edit", {"file_path": str(path), "edits": [
                {"old_string": "old", "new_string": "new"}]})
        await self.assert_stored_fields(batch, {"applied": 1, "results": [change]})

        api = _Repl(repl_info, 1)
        shown = await api.preview([1, 2], items=1)
        self.assertEqual(shown["reasons"], ["items_limit"])
        await self.assert_stored_fields(shown, dict(shown))
        filtered = await api.helpers("no_such_receipt_fixture_function")
        await self.assert_stored_fields(filtered, {"items": [], "total": 0})

    async def test_inspecting_pending_and_collected_bash_does_not_fetch_job_output(self):
        for kind in ("background", "promoted"):
            raw = {"kind": kind, "jobId": f"receipt-{kind}", "cwd": "."}
            if kind == "promoted":
                raw.update(output="first\n", timeoutMs=7)
            receipt = await self.call("bash", raw)
            with patch.object(dsh_kernel, "_host_request", side_effect=AssertionError("unexpected job read")) as host:
                await self.assert_stored_fields(receipt, raw)
                host.assert_not_called()
            use_cell("finish", host=reply_with({"text": "last\n", "job": {
                "id": raw["jobId"], "status": "completed", "detail": "exit code: 2"},
                "bashOutput": {"truncated": True, "spillPaths": ["output.log"]}}))
            collected = await receipt
            text = raw.get("output", "") + "last\n"
            await self.assert_stored_fields(collected, {
                "jobId": raw["jobId"], "status": "completed", "exitCode": 2, "text": text,
                "detail": "exit code: 2", "truncated": True, "spillPaths": ["output.log"],
                "streamsVerified": False, "stdout": {"text": text, "truncated": True},
                "stderr": {"text": "", "truncated": True},
            })

    async def test_legacy_bash_start_handle_has_no_stored_result_dict(self):
        use_cell("legacy", host=reply_with({"kind": "background", "jobId": "legacy-handle"}))
        handle = await dsh_kernel._proxy("bash").start("true", "fixture")
        api = _Repl(repl_info, 1)
        with patch.object(dsh_kernel, "_host_request", side_effect=AssertionError("unexpected wait")) as host:
            self.assertEqual((await api.preview(handle))["reasons"], ["unsupported_type"])
            size = await api.size(handle, details=True)
            self.assertEqual((size["length"], size["chars"], size["status"]), (None, None, "unknown"))
            host.assert_not_called()

    async def test_recovered_search_receipts_retain_fields_and_known_partial_source(self):
        api = _Repl(repl_info, 1)
        row = {"path": "entry.txt", "lineNumber": 3, "line": "hit"}
        for rows_type in (list, dsh_kernel._NestedList):
            for flag in ({"outputCapped": True}, {"clippedLines": True}, {"unreadableIncomplete": True},
                         {"unreadable": [{"path": "other.txt", "error": "read failed"}]}):
                raw = {"matches": [row], **flag}
                old = dict.__new__(dsh_kernel._GrepResult)
                dict.update(old, matches=rows_type([dsh_kernel._NestedResult(row)]), **flag)
                copied = ReadCopyResult(values={"hits": old}, failed=[], skipped=[])
                restored = pickle.loads(pickle.dumps(copied))
                await self.assert_stored_fields(restored.value("hits"), raw, upstream="incomplete")
                shown = await api.preview(restored)
                self.assertEqual(shown["text"], repr({"values": {"hits": raw}, "failed": [], "skipped": []}))
                self.assertEqual(shown["upstream_completeness"], "incomplete")
                self.assertEqual((await api.preview(raw))["upstream_completeness"], "not_checked")
                self.assertEqual((await api.preview(restored.value("hits"), items=1))["upstream_completeness"], "not_checked")
        for receipt in (restored, SaveCopyResult(copy_id=None, saved=[], skipped=[])):
            size = await api.size(receipt, details=True)
            self.assertEqual((size["length"], size["chars"], size["status"]), (len(receipt), len(repr(receipt)), "exact"))
        capped = {"root": ".", "paths": [], "truncated": True}
        await self.assert_stored_fields(await self.call("glob", capped), capped, upstream="incomplete")

    async def test_receipt_preview_honors_all_budgets_without_changing_stored_rows(self):
        api = _Repl(repl_info, 1)
        rows = [{"path": "entry.txt", "lineNumber": n, "line": "hit", "details": {"a": 1, "b": 2}}
                for n in range(1, 101)]
        receipt = await self.call("grep", {"matches": rows, "outputCapped": True})
        for options, reason in (({"chars": 18}, "chars_limit"), ({"items": 1}, "items_limit"),
                                ({"depth": 1}, "depth_limit"),
                                ({"chars": 50_000, "items": 100, "depth": 32}, "work_limit")):
            with self.subTest(reason=reason):
                shown = await api.preview(receipt, **options)
                self.assertIn(reason, shown["reasons"])
                self.assertLessEqual(len(shown["text"]), options.get("chars", 4000))
                self.assertFalse(shown["unsupported"])
        self.assertEqual(receipt["matches"], rows)

    async def test_receipt_subclasses_and_lookalikes_never_run_hooks(self):
        api = _Repl(repl_info, 1)
        calls = []

        def trap(*args):
            calls.append(1)
            raise AssertionError("called user hook")

        for base in (dict, dsh_kernel._GrepResult, dsh_kernel._BashResult, dsh_kernel._BashJobResult,
                     dsh_kernel._PreviewResult, dsh_kernel._GrepMatch, repl_info._HelperView, ReadCopyResult):
            fake = type("_GrepResult", (base,), dict(__module__="dsh_kernel", __len__=trap, __repr__=trap,
                                                    items=trap, __iter__=trap, __getattribute__=trap))
            value = dict.__new__(fake)
            dict.__setitem__(value, "matches", [])
            for wrapped in (value, {"result": value}):
                shown = await api.preview(wrapped)
                self.assertEqual(shown["reasons"], ["unsupported_type"])
            size = await api.size(value, details=True)
            self.assertEqual((size["length"], size["chars"], size["status"]), (None, None, "unknown"))
        self.assertEqual(calls, [])


class AbsorbedUxCoverage(unittest.IsolatedAsyncioTestCase):
    async def test_unreadable_grep_paths_are_not_hidden(self):
        value = {"matches": [{"path": "a", "lineNumber": 1, "line": "hit"}],
                 "unreadable": [{"path": "/secret", "error": "Permission denied"}], "unreadableIncomplete": True}
        use_cell("safety", host=reply_with(value))
        result = await dsh_kernel.call_tool("grep", {})
        self.assertEqual(result, value)
        shown = repr(result)
        for text in ("INCOMPLETE", "/secret", "Permission denied", "list itself"):
            self.assertIn(text, shown)

    async def test_read_limit_and_missing_path_are_not_silently_repaired(self):
        sent = []
        async def host(payload):
            sent.append(payload)
            return {"status": "error", "error": "cannot read /missing: not found"}
        use_cell("safety", host=host)
        args = {"file_path": "/missing", "limit": 5000}
        with self.assertRaises(dsh_kernel.ToolCallError):
            await dsh_kernel.call_tool("read", args)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["args"], args)

    async def test_empty_old_string_rejected_without_dispatch(self):
        sent = []
        async def host(payload):
            sent.append(payload)
            return {"status": "ok", "result": None}
        use_cell("safety", host=host)
        with self.assertRaisesRegex(dsh_kernel.ToolCallError, "no change was applied"):
            await dsh_kernel.call_tool("edit", {"file_path": "/f", "edits": [
                {"old_string": "a", "new_string": "b"}, {"old_string": "", "new_string": "insert"}]})
        self.assertEqual(sent, [])

    async def test_malformed_mutation_view_never_falls_back_to_full_dump(self):
        value = {"unexpected": "SECRET" * 100000}
        use_cell("safety", host=reply_with(value))
        result = await dsh_kernel.call_tool("write", {})
        self.assertEqual(result, value)
        self.assertLess(len(repr(result)), 1000)
        self.assertIn("unrecognized", repr(result))


class BatchPrevalidation(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_later_input_and_noop_reject_entire_batch(self):
        seen = []
        async def host(payload):
            seen.append(payload)
            return {"status": "ok", "result": {"path": "/tmp/a", "before": "a", "after": "b"}}
        use_cell("safety", host=host)
        for bad in ({"old_string": "x", "new_string": "x"}, {"old_string": 1, "new_string": "z"},
                    {"old_string": "x"}, {"old_string": "x", "new_string": "z", "replace_all": "yes"},
                    {"old_string": "x", "new_string": "z", "file_path": "/different"},
                    {"old_string": "x", "new_string": "z", "extra": float("nan")}):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(dsh_kernel.ToolCallError, "no change was applied"):
                    await dsh_kernel.call_tool("edit", {"file_path": "/tmp/a", "edits": [
                        {"old_string": "a", "new_string": "b"}, bad]})
                self.assertEqual(seen, [])


class ReadWindow(unittest.TestCase):
    def value(self, texts=("a", "b"), offset=1, total=3):
        return {"path": "/tmp/a", "offset": offset, "totalLines": total,
                "lines": [{"number": offset + i, "text": t} for i, t in enumerate(texts)]}

    def test_valid_window_returns_cursor_and_unknown_bytes(self):
        value = self.value()
        window = dsh_kernel.validate_read_window(value, offset=1, limit=10)
        self.assertEqual(window["lines"], value["lines"])
        self.assertEqual(window["next_offset"], 3)
        self.assertTrue(window["has_more"])
        self.assertEqual(window["byte_completeness"], "unknown")
        final = dsh_kernel.validate_read_window(self.value(("c",), offset=3))
        self.assertIsNone(final["next_offset"])
        self.assertFalse(final["has_more"])

    def test_rejects_known_truncation_and_bad_window(self):
        bad = [self.value(("x... (line truncated to 2000 chars)",), total=1),
               dict(self.value(), truncated=True), dict(self.value(), offset=0),
               dict(self.value(), lines=[{"number": 2, "text": "b"}]),
               dict(self.value(), lines=[]), dict(self.value(), totalLines=1)]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                dsh_kernel.validate_read_window(value)
        with self.assertRaises(ValueError):
            dsh_kernel.validate_read_window(self.value(), offset=2)
        with self.assertRaises(ValueError):
            dsh_kernel.validate_read_window(self.value(), limit=1)
        empty = dsh_kernel.validate_read_window(self.value((), total=0))
        self.assertIsNone(empty["next_offset"])
