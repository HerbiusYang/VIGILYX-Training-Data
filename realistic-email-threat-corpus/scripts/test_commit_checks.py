"""Offline fixtures for publication checks. No production datasets are opened."""
import copy
import unittest
from datetime import date

from commit_checks import GROUP_FIELDS, SPLITS, validate_additions
from test_validate_records import fixture, grounded_fixture, render_fixture


RUN_DATE = date(2026, 12, 1)


def splits(**records):
    return {split: list(records.get(split, ())) for split in SPLITS}


def candidate(name, **overrides):
    record = grounded_fixture()
    record.update(id="row_" + name, thread_family_id="thread_" + name, business_region="CN",
                  transaction_scope="domestic", currencies=[], render=render_fixture()["render"])
    record["input"]["current_email"]["subject"] = "Refund update " + name
    record["provenance"]["sources"][0]["url"] = "https://example.com/doc/" + name
    record.update(overrides)
    return record


class CommitCheckTests(unittest.TestCase):
    def validate(self, existing, additions):
        return validate_additions(existing, additions, as_of=RUN_DATE)

    def test_one_label_and_untouched_historical_overlap(self):
        old = candidate("one")
        replica = copy.deepcopy(old)
        old_sets = splits(corpus=[old], test=[replica])
        new_sets = splits(validation=[candidate("two")])
        before = copy.deepcopy((old_sets, new_sets))
        self.validate(old_sets, new_sets)
        self.assertEqual((old_sets, new_sets), before)

    def test_all_global_ids_and_complete_input_duplicates(self):
        old = candidate("one")
        for split in SPLITS:
            for field in ("id", "input"):
                row = candidate("two")
                row[field] = copy.deepcopy(old[field])
                with self.subTest(split=split, field=field), self.assertRaisesRegex(ValueError, field):
                    self.validate(splits(corpus=[old]), splits(**{split: [row]}))

    def test_collisions_among_additions_and_with_later_split(self):
        first, second = candidate("one"), candidate("two")
        second["input"] = copy.deepcopy(first["input"])
        for batch in (splits(corpus=[first, second]), splits(corpus=[first], test=[second])):
            with self.assertRaisesRegex(ValueError, "repeats input"):
                self.validate(splits(), batch)
        with self.assertRaisesRegex(ValueError, "repeats input"):
            self.validate(splits(validation=[second]), splits(corpus=[first]))

    def test_only_new_records_must_meet_publication_body_minimum(self):
        short = candidate("short", content_profile="concise")
        body = "The returns desk has completed its review."
        short["input"]["current_email"]["body"] = body
        short["target"]["label"] = "benign"
        short["target"]["evidence"] = [{
            "code": "process_consistent", "detail": "The review is complete.",
            "spans": [{"path": "/input/current_email/body", "quote": body}],
        }]
        for fact in short["provenance"]["grounding"]["fact_map"]:
            if fact["input_path"] == "/input/current_email/body":
                fact.update(input_quote=body, source_claim="The returns desk completed its review.")

        with self.assertRaisesRegex(ValueError, "current_email.body has 7 substantive English words; minimum 100"):
            self.validate(splits(), splits(corpus=[short]))
        self.validate(splits(corpus=[short]), splits(corpus=[candidate("new")]))

    def test_group_keys_cross_splits_only(self):
        for field in GROUP_FIELDS:
            a, b = candidate("one"), candidate("two")
            a[field] = b[field] = "shared_family"
            if field == "pair_id":
                a["pair_type"] = b["pair_type"] = "scenario"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.validate(splits(test=[a]), splits(validation=[b]))

    def test_same_split_minimal_pair_survives(self):
        a, b = candidate("one"), candidate("two")
        _, right = fixture()
        for row in (a, b):
            for field in ("pair_id", "pair_type", "changed_paths", "thread_family_id"):
                row[field] = right[field]
        b["input"] = copy.deepcopy(a["input"])
        b["input"]["current_email"]["body"] = right["input"]["current_email"]["body"]
        b["target"] = right["target"]
        b["provenance"] = copy.deepcopy(a["provenance"])
        for fact in b["provenance"]["grounding"]["fact_map"]:
            if fact["input_path"] == "/input/current_email/body":
                fact["input_quote"] = b["input"]["current_email"]["body"]
        self.validate(splits(corpus=[a]), splits(corpus=[b]))

    def test_later_unpaired_decision_can_reuse_material_in_its_original_split(self):
        prior = candidate("first", source_group="refund_material")
        later = candidate("second", source_group=prior["source_group"])
        approved = fixture()[1]
        later["input"]["current_email"]["body"] = approved["input"]["current_email"]["body"]
        later["target"] = approved["target"]
        later["provenance"]["sources"] = copy.deepcopy(prior["provenance"]["sources"])
        for fact in later["provenance"]["grounding"]["fact_map"]:
            if fact["input_path"] == "/input/current_email/body":
                fact["input_quote"] = later["input"]["current_email"]["body"]
                fact["source_claim"] = "The approved refund returns to its original payment method."

        self.validate(splits(corpus=[prior]), splits(corpus=[later]))
        repeated = copy.deepcopy(later)
        repeated["id"] = "row_third"
        with self.assertRaisesRegex(ValueError, "repeats input"):
            self.validate(splits(corpus=[prior, later]), splits(corpus=[repeated]))
        with self.assertRaisesRegex(ValueError, "repeats source_group"):
            self.validate(splits(corpus=[prior]), splits(test=[later]))
        later["source_group"] = "different_spelling_for_same_material"
        with self.assertRaisesRegex(ValueError, "repeats material URL"):
            self.validate(splits(corpus=[prior]), splits(validation=[later]))

    def test_only_material_urls_join_splits(self):
        a, b = candidate("one"), candidate("two")
        first = a["provenance"]["sources"][0]
        second = b["provenance"]["sources"][0]
        first["url"] = "https://EXAMPLE.com:443/Report?edition=1#context"
        second["url"] = "https://example.com/Report?edition=1#appendix"
        with self.assertRaisesRegex(ValueError, "material URL"):
            self.validate(splits(validation=[a]), splits(test=[b]))
        for different in ("https://example.com/report?edition=1", "https://example.com/Report?edition=2",
                          "https://example.com:999/Report?edition=1", "http://example.com/Report?edition=1"):
            second["url"] = different
            with self.subTest(url=different):
                self.validate(splits(validation=[a]), splits(test=[b]))
        for role in ("policy", "context", "entity"):
            side_source = dict(second, id="basis_ref", url=first["url"], roles=[role])
            b["provenance"]["sources"].append(side_source)
            b["provenance"]["grounding"]["source_material"]["source_ids"].append(side_source["id"])
            with self.subTest(role=role):
                self.validate(splits(validation=[a]), splits(test=[b]))
            b["provenance"]["sources"].pop()
            b["provenance"]["grounding"]["source_material"]["source_ids"].pop()
        a["provenance"]["sources"][0].pop("roles")
        second["url"] = first["url"]
        with self.assertRaisesRegex(ValueError, "material URL"):
            self.validate(splits(validation=[a]), splits(test=[b]))

    def test_strict_additions_and_merged_errors(self):
        a = candidate("one")
        with self.assertRaisesRegex(ValueError, "render"):
            row = copy.deepcopy(a)
            del row["render"]
            self.validate(splits(), splits(corpus=[row]))
        with self.assertRaisesRegex(ValueError, "current-year"):
            row = copy.deepcopy(a)
            row["input"]["current_email"]["sent_at"] = "2026-12-02T12:00:00+08:00"
            self.validate(splits(), splits(corpus=[row]))
        with self.assertRaisesRegex(ValueError, "duplicate id"):
            self.validate(splits(corpus=[a, copy.deepcopy(a)]), splits(corpus=[candidate("two")]))

    def test_missing_split_and_non_array_are_errors(self):
        with self.assertRaisesRegex(ValueError, "validation"):
            self.validate({"corpus": [], "test": []}, splits())
        wrong = splits()
        wrong["test"] = {}
        with self.assertRaisesRegex(ValueError, r"additions.test"):
            self.validate(splits(), wrong)


if __name__ == "__main__":
    unittest.main()
