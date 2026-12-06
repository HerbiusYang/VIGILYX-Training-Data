"""Regression tests for the offline topic-card sampler."""

from collections import Counter
import copy
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sample_topics import sample_topics


def card(rid, kind, subject, semantic, group=None, split="corpus"):
    return {"id": rid, "subject_type": kind, "subject": subject, "semantic_key": semantic,
            "source_group": group or rid, "split": split}


def pool(kinds, *cards, **extra):
    return dict(expected_subject_types=kinds, candidates=list(cards), **extra)


class TopicSamplerTests(unittest.TestCase):
    def test_available_coverage_survives_overlapping_semantics_and_long_augmenting_paths(self):
        # Only one category can cover 'a'. Later categories need earlier choices rerouted.
        data = pool(["bank", "school", "media", "cloud"],
                    card("b1", "bank", "x", "a"), card("b2", "bank", "x", "b"),
                    card("s1", "school", "y", "b"), card("s2", "school", "y", "c"),
                    card("m1", "media", "z", "c"), card("m2", "media", "z", "d"),
                    card("c1", "cloud", "w", "a"))
        for seed in range(32):
            result = sample_topics(data, 4, seed=seed)
            self.assertEqual(result["shortfall"], 0)
            self.assertEqual(result["uncovered_subject_types"], [])
            self.assertEqual(len({c["semantic_key"] for c in result["selected"]}), 4)
            self.assertEqual(next(c["id"] for c in result["selected"] if c["subject_type"] == "bank"), "b2")

    def test_small_draw_uncovered_types_first_priority_random_ties(self):
        kinds = ["bank", "school", "media", "cloud"]
        cards = [card(f"{k}-{i}", k, f"{k} office", f"{k}-{i}") for k in kinds for i in range(3)]
        data = pool(kinds, *cards, completed=[cards[0]], priority_subject_types=["bank", "media", "cloud"])
        draws = {sample_topics(data, 1, seed=n)["selected"][0]["subject_type"] for n in range(30)}
        self.assertEqual(draws, {"media", "cloud"})
        self.assertEqual({c["subject_type"] for c in sample_topics(data, 3, seed=5)["selected"]},
                         {"school", "media", "cloud"})

    def test_balances_types_and_distinct_subjects_before_reuse(self):
        cards = [card(f"{k}-{s}-{i}", k, s, f"{k}-{s}-{i}")
                 for k, subjects in (("bank", ["a", "b", "c"]), ("school", ["d", "e", "f"]))
                 for s in subjects for i in range(5)]
        data = pool(["bank", "school"], *cards)
        original = copy.deepcopy(data)
        for size in (1, 5, 6, 7, 15, 16, 30):
            result = sample_topics(data, size, seed=5)
            types = Counter(c["subject_type"] for c in result["selected"])
            self.assertLessEqual(abs(types["bank"] - types["school"]), 1)
            subjects = Counter(c["subject"] for c in result["selected"])
            for group in ("abc", "def"):
                frequencies = [subjects[s] for s in group]
                self.assertLessEqual(max(frequencies) - min(frequencies), 1)
        self.assertEqual(data, original)

    def test_duplicate_variants_and_global_history_keys_do_not_buy_more_slots(self):
        cards = [card("1", "bank", "a", "old"), card("2", "bank", "b", "same"),
                 card("3", "school", "c", "same"), card("4", "school", "d", "old"),
                 card("5", "school", "e", "archive"), card("6", "school", "f", "new")]
        data = pool(["bank", "school", "media"], *cards, completed=[cards[0]], used_semantic_keys=["archive"])
        result = sample_topics(data, 8, seed=3)
        self.assertEqual({x["semantic_key"] for x in result["selected"]}, {"same", "new"})
        self.assertEqual(result["shortfall"], 6)
        self.assertEqual(result["uncovered_subject_types"], ["media"])
        self.assertEqual(result["unavailable_subject_types"], ["media"])
        self.assertEqual(result["coverage"]["bank"]["completed_count"], 1)

    def test_resume_reuses_pool_and_keeps_batch_wide_coverage_with_split_filter(self):
        cards = [card("b", "bank", "a", "balance", "G1", "test"),
                 card("s", "school", "b", "classroom", "G2", "validation"),
                 card("b2", "bank", "a", "branch", "G3", "validation")]
        data = pool(["bank", "school"], *cards, source_group_splits={"G1": "test", "G2": "validation"})
        first = sample_topics(data, 3, split="test", seed=1)
        self.assertEqual([c["id"] for c in first["selected"]], ["b"])
        data["completed"] = first["selected"]
        later = sample_topics(data, 1, split="validation", seed=2)
        self.assertEqual([c["id"] for c in later["selected"]], ["s"])
        self.assertEqual(later["uncovered_subject_types"], [])
        self.assertEqual(later["requested_size"], 1)

    def test_seed_replays_and_system_random_is_used_by_default(self):
        cards = [card(str(i), "school", "north" if i % 2 else "south", str(i)) for i in range(14)]
        data = pool(["school"], *cards)
        first = sample_topics(data, 8, seed=0)
        self.assertEqual(first, sample_topics(data, 8, seed=0))
        self.assertNotEqual(first["selected"], sample_topics(data, 8, seed=1)["selected"])
        with patch("sample_topics.random.SystemRandom", return_value=random.Random(0)) as factory:
            other = sample_topics(data, 8)
        factory.assert_called_once_with()
        self.assertEqual(first["selected"], other["selected"])

    def test_targeted_draw_obeys_topic_split_subject_balance_and_seed(self):
        cards = [dict(card(f"{kind}-{i}", kind, f"{kind} office", f"{kind}-{i}"), topics=["目标"])
                 for kind in ("bank", "school") for i in range(3)]
        cards += [card("plain", "bank", "A", "plain"), dict(card("other", "school", "B", "other"), topics=["其他"]),
                  dict(card("heldout", "bank", "A", "heldout", split="test"), topics=["目标"])]
        data = pool(["bank", "school"], *cards, expected_topics=["目标", "其他", "缺项"])
        original = copy.deepcopy(data)
        result = sample_topics(data, 4, topic="目标", split="corpus", seed=41)
        self.assertEqual(result, sample_topics(data, 4, topic="目标", split="corpus", seed=41))
        self.assertEqual(data, original)
        self.assertEqual(result["topic"], "目标")
        self.assertEqual(result["shortfall"], 0)
        self.assertTrue(all(c["split"] == "corpus" and "目标" in c["topics"] for c in result["selected"]))
        self.assertEqual(Counter(c["subject_type"] for c in result["selected"]), {"bank": 2, "school": 2})
        self.assertEqual(result["topic_coverage"]["目标"],
                         {"completed_count": 0, "available_semantic_keys": 6, "selected_count": 4})
        self.assertEqual(result["topic_coverage"]["其他"]["available_semantic_keys"], 1)
        self.assertEqual(result["uncovered_topics"], ["其他", "缺项"])

    def test_two_named_draws_then_unfiltered_draw_keep_independent_decisions(self):
        first = dict(card("both", "school", "A", "initial"), topics=["一", "二"])
        mirror = dict(card("alias", "school", "B", "initial"), topics=["二"])
        second = dict(card("second", "school", "B", "followup"), topics=["二"])
        remaining = card("last", "school", "C", "other")
        data = pool(["school"], first, mirror, second, remaining, completed=[], expected_topics=["一", "二", "三"])
        for tag, expected_id in (("一", "both"), ("二", "second")):
            plan = sample_topics(data, 1, topic=tag, seed=7)
            self.assertEqual([row["id"] for row in plan["selected"]], [expected_id])
            self.assertEqual(plan["status"], "plan")
            data["completed"].extend(plan["selected"])
        last = sample_topics(data, 2, seed=7)
        self.assertIsNone(last["topic"])
        self.assertEqual([row["id"] for row in last["selected"]], ["last"])
        self.assertEqual(last["shortfall"], 1)
        self.assertEqual(last["topic_coverage"]["二"], {"completed_count": 2, "available_semantic_keys": 0, "selected_count": 0})
        self.assertEqual(last["uncovered_topics"], ["三"])
        absent = sample_topics(data, 2, topic="unlisted", seed=7)
        self.assertEqual(absent["selected"], [])
        self.assertEqual(absent["shortfall"], 2)
        self.assertIn("unlisted", absent["uncovered_topics"])

    def test_topic_fields_are_optional_but_malformed_tags_are_rejected(self):
        c = card("1", "school", "A", "s")
        self.assertNotIn("topic_coverage", sample_topics(pool(["school"], c), 1))
        implicit = sample_topics(pool(["school"], dict(c, topics=["day"])), 0)
        self.assertEqual(implicit["uncovered_topics"], ["day"])
        for data in (pool(["school"], dict(c, topics="day")), pool(["school"], c, expected_topics=["day", "day"]),
                     pool(["school"], dict(c, topics=["day"]), completed=[dict(c, topics=["night"])])):
            with self.subTest(data=data), self.assertRaises(ValueError):
                sample_topics(data, 1)

    def test_capacity_missing_categories_and_zero_size_are_visible(self):
        same = [card("x", "school", "a", "shared"), card("y", "bank", "b", "shared")]
        data = pool(["school", "bank", "media"], *same)
        result = sample_topics(data, 20, seed=2)
        self.assertEqual(result["selected_count"], 1)
        self.assertEqual(result["shortfall"], 19)
        self.assertEqual(len(result["uncovered_subject_types"]), 2)
        self.assertEqual(result["unavailable_subject_types"], ["media"])
        self.assertEqual(sample_topics(data, 0, seed=77)["selected"], [])

    def test_invalid_pool_or_split_lock_reports_an_error(self):
        c = card("1", "bank", "a", "open", "g")
        for data in (pool(["bank"], c, dict(c)), pool(["bank"], dict(c, semantic_key=" ")),
                     pool(["bank"], c, source_group_splits={"g": "test"}),
                     pool(["bank"], c, completed=[dict(c, split="test")]),
                     pool(["bank"], c, completed=[dict(c, semantic_key="close")]),
                     pool(["bank"], c, priority_subject_types=["school"]),
                     pool(["bank"], c, card("2", "school", "b", "other"))):
            with self.subTest(data=data), self.assertRaises(ValueError):
                sample_topics(data, 1, seed=0)

    def test_cli_preserves_paired_card_fields_and_writes_only_to_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pool.json"
            entry = dict(card("pair", "school", "一中", "学时审核"), pair_members=["first", "second"], topics=["校务"])
            data = pool(["school"], entry)
            path.write_text(json.dumps(data), encoding="utf-8")
            command = [sys.executable, "-B", str(Path(__file__).with_name("sample_topics.py")), str(path)]
            run = subprocess.run([*command, "--size", "1", "--seed", "4", "--topic", "校务"], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result["status"], "plan")
            self.assertEqual(result["selected"], [entry])
            self.assertEqual(result["selected_count"], 1)
            self.assertEqual(result["topic"], "校务")
            self.assertEqual(path.read_text(), json.dumps(data))
            self.assertEqual(list(path.parent.iterdir()), [path])
            bad = subprocess.run([*command, "--size", "-1"], capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertTrue(json.loads(bad.stderr)["error"])


if __name__ == "__main__":
    unittest.main()
