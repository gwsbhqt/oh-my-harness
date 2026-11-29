"""Regression tests for lossless session archives and a fixed standard reference."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from records import (
    answer_object,
    create_archive,
    incremental_plan,
    verify_archive,
    verify_round,
)


class RecordsTest(unittest.TestCase):
    def test_archive_preserves_all_receipts_including_a_failed_turn(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            raw = b'{"type":"tool_error","message":"failed"}\n'
            (source / "events.jsonl").write_bytes(raw)
            archive = root / "session.zip"
            saved = create_archive(source, archive)
            with zipfile.ZipFile(archive) as opened:
                self.assertEqual(opened.read("events.jsonl"), raw)
            with self.assertRaises(FileExistsError):
                create_archive(source, archive)
            manifest = root / "records.json"
            sample = {
                "host": "dsh",
                "mode": "standard",
                "campaign": "A",
                "status": "interrupted",
                "turns": [{"turn": 1, "passed": False}],
                "archive": {"path": archive.name, **saved},
            }
            manifest.write_text(json.dumps({"runs": [sample], "packs": {"A": {}}}))
            self.assertEqual(
                verify_round(manifest),
                {"runs": 1, "turn_records": 1, "archived_files": 1},
            )
            with archive.open("ab") as out:
                out.write(b"!")
            with self.assertRaises(ValueError):
                verify_archive(archive, saved)

    def test_whole_reply_uses_the_recorded_host_format(self):
        for host in ("agy", "dsh"):
            self.assertEqual(
                answer_object('  ```JSON\n{"count": 2}\n```  ', host), {"count": 2}
            )
            self.assertIsNone(answer_object('已完成\n{"count": 2}', host))
            self.assertIsNone(answer_object('{"count": 2}\n{"count": 3}', host))
            self.assertIsNone(answer_object("[1, 2]", host))
        duplicate = '{"count": 1, "count": 2}'
        self.assertIsNone(answer_object(duplicate, "agy"))
        self.assertEqual(answer_object(duplicate, "dsh"), {"count": 2})

    def test_first_round_review_only_excludes_dsh_from_new_plans(self):
        historical = Path(__file__).parent / "results" / "round-001" / "records.json"
        with self.assertRaisesRegex(ValueError, "不能用作固定基准.*简短解释"):
            incremental_plan(historical, "dsh", "next")
        agy = incremental_plan(historical, "agy", "next")
        self.assertEqual([r["campaign"] for r in agy], list("ABC"))
        self.assertTrue(all(r["previous_repl"] for r in agy))

        with tempfile.TemporaryDirectory() as folder:
            data = json.loads(historical.read_text(encoding="utf-8"))
            # A fresh standard with otherwise identical conditions must still schedule every workflow.
            data["runs"] = [dict(r, id=f"fresh-{r['campaign']}") for r in data["runs"]
                            if r["host"] == "dsh" and r["mode"] == "standard"]
            reference = Path(folder) / "records.json"
            reference.write_text(json.dumps(data), encoding="utf-8")
            previous = incremental_plan(reference, "dsh", "next", previous=historical)
            self.assertEqual([r["reference_run"] for r in previous], [f"fresh-{c}" for c in "ABC"])
            self.assertEqual([r["previous_repl"] for r in previous], [None] * 3)
            current = incremental_plan(reference, "dsh", data["tested_plugin_commit"], current=historical)
            self.assertEqual([r["campaign"] for r in current], list("ABC"))

    def test_incremental_plan_reuses_only_matching_repl_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = {
                "runs": [],
                "seed": 15,
                "packs": {"A": {"sha256": "one"}, "B": {"sha256": "two"}},
            }
            for host in ("dsh", "agy"):
                for campaign in "AB":
                    base["runs"].append(
                        {
                            "id": f"first-{host}-{campaign}",
                            "host": host,
                            "mode": "standard",
                            "model": f"example-{host}",
                            "campaign": campaign,
                            "status": "completed",
                        }
                    )
            reference = root / "base.json"
            reference.write_text(json.dumps(base))
            current = root / "current.json"
            latest = {
                "runs": [
                    {
                        "host": "dsh",
                        "mode": "repl",
                        "model": "example-dsh",
                        "campaign": "A",
                        "plugin_commit": "example",
                        "status": "completed",
                    }
                ],
                "packs": {"A": {"sha256": "one"}},
            }
            current.write_text(json.dumps(latest))
            plan = incremental_plan(reference, "dsh", "example", current)
            self.assertEqual(
                [(r["mode"], r["campaign"], r["reference_run"]) for r in plan],
                [("repl", "B", "first-dsh-B")],
            )
            previous = root / "previous.json"
            prior = dict(
                latest["runs"][0], id="prior-B", campaign="B", plugin_commit="earlier"
            )
            previous.write_text(
                json.dumps({"runs": [prior], "packs": {"B": {"sha256": "two"}}})
            )
            self.assertEqual(
                incremental_plan(reference, "dsh", "example", current, previous)[0][
                    "previous_repl"
                ],
                {"id": "prior-B", "plugin_commit": "earlier"},
            )
            self.assertIsNone(
                incremental_plan(reference, "dsh", "earlier", current, previous)[1][
                    "previous_repl"
                ]
            )
            latest["host_version"] = {"dsh": "changed"}
            current.write_text(json.dumps(latest))
            self.assertEqual(
                len(incremental_plan(reference, "dsh", "example", current)), 2
            )
            del latest["host_version"]
            latest["packs"]["A"]["sha256"] = "changed"
            current.write_text(json.dumps(latest))
            self.assertEqual(
                [
                    r["campaign"]
                    for r in incremental_plan(reference, "dsh", "example", current)
                ],
                ["A", "B"],
            )
