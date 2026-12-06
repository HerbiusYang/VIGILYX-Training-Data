"""Regression tests for the read-only cross-family review report."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from review_benign_bodies import review


FIRST = "会议笔记已经归档到部门共享目录。"
SECOND = "本周的纸张用量统计已经整理完成。"


def row(rid, body, family=None, scenario="meeting", register="daily_business"):
    return {"id": rid, "language": "zh", "register": register, "scenario_type": scenario,
            "thread_family_id": family, "provenance": {"kind": "source-adapted"},
            "target": {"label": "benign"}, "input": {"current_email": {"body": body}}}


class BenignReviewTests(unittest.TestCase):
    def test_counts_families_records_and_scenarios_without_printing_body(self):
        records = [row("r1", "你好！\n" + FIRST + SECOND + FIRST, "a"),
                   row("r2", FIRST + SECOND, "a"),
                   row("r3", FIRST, "b", "filing"),
                   row("r4", FIRST, scenario="supplies"),
                   row("r5", FIRST, "c", register="formal_notice")]
        report = review(records)
        business = report["registers"]["daily_business"]
        self.assertEqual((business["eligible_records"], business["eligible_families"]), (4, 3))
        self.assertEqual(business["matching_sentences"], 1)
        finding, = business["items"]
        self.assertEqual((finding["families"], finding["records"], finding["scenario_types"]), (3, 4, 3))
        self.assertEqual([reference["record_id"] for reference in finding["examples"]], ["r1", "r3", "r4"])
        self.assertEqual(finding["examples"][0]["line"], 2)
        self.assertEqual(report, review(list(reversed(records))))
        self.assertFalse(report["registers"]["formal_notice"]["items"])
        self.assertNotIn(FIRST, json.dumps(report, ensure_ascii=False))

    def test_filters_by_record_scope_and_content_boundaries(self):
        source = row("a", FIRST)
        source["input"]["history"] = [{"body": SECOND}]
        records = [source, row("b", "收到了。\n> " + FIRST), row("c", "--\n" + FIRST),
                   row("d", "[SIGNATURE_1]\n" + FIRST), row("e", "发自我的手机\n" + FIRST),
                   row("f", "档案名称：部门会议纪要以及档案检索手册\n好。")]
        for rid, change in [("g", {"target": {"label": "malicious"}}), ("h", {"language": "en"}),
                            ("i", {"provenance": {"kind": "redacted-source"}}),
                            ("j", {"register": "customer_service"})]:
            records.append({**row(rid, FIRST), **change})
        records += [row("k", "档案名称：部门会议纪要以及档案检索手册\n好。"), row("l", SECOND)]
        result = review(records)["registers"]["daily_business"]
        self.assertEqual(result["eligible_records"], 8)
        self.assertEqual(result["matching_sentences"], 0)

    def test_limit_threshold_and_opaque_references(self):
        records = [row("r1", FIRST + SECOND), row("non-opaque@example.invalid", FIRST + SECOND)]
        result = review(records, limit=1)["registers"]["daily_business"]
        self.assertEqual(result["matching_sentences"], 2)
        self.assertEqual(len(result["items"]), 1)
        self.assertIn("array_index", result["items"][0]["examples"][0])
        self.assertNotIn("example.invalid", json.dumps(result))
        self.assertFalse(review(records, min_families=3)["registers"]["daily_business"]["items"])

    def test_invalid_input_and_cli(self):
        for records in ({}, [1], [row("x", FIRST), row("x", SECOND)], [row("x", None)]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                review(records)
        for minimum, limit in [(1, 1), (2, 0), (2, 101)]:
            with self.assertRaises(ValueError):
                review([], minimum, limit)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "records.json")
            path.write_text("[]", encoding="utf-8")
            command = [sys.executable, str(Path(__file__).with_name("review_benign_bodies.py")), str(path)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), review([]))
            self.assertNotEqual(subprocess.run(command + ["--limit", "-1"], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
