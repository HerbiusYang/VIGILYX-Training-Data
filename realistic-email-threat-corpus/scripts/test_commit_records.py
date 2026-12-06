"""Integration tests for publishing accepted records to disposable corpus files."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import commit_records
from test_validate_records import feedback_fixture, render_fixture


SCRIPT = Path(commit_records.__file__).resolve()
SPLITS = ("corpus", "test", "validation")


def reviewed_fixture(number):
    row = feedback_fixture()
    row.update(id=f"rec_{number}", thread_family_id=f"thread_{number}",
               source_group=f"source_{number}", business_region="CN",
               transaction_scope="domestic", currencies=[], render=render_fixture()["render"])
    row["input"]["current_email"]["subject"] = f"Service update {number}"
    return row


class CommitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.data = self.work / "data"
        self.data.mkdir()
        for split in SPLITS:
            self.file(split).write_bytes(b" [\r\n]\r\n")
        self.baseline = self.work / "baseline.json"
        self.snapshot()

    def file(self, split):
        return self.data / (split + ".json")

    def command(self, *args):
        return [sys.executable, str(SCRIPT), *map(str, args)]

    def cli(self, *args, success=True):
        result = subprocess.run(self.command(*args), capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def snapshot(self):
        snapshot = self.cli("baseline", "--data-dir", self.data)
        self.baseline.write_text(json.dumps(snapshot))
        return snapshot

    def candidates(self, split, *records):
        path = self.work / (split + "-approved.json")
        path.write_text(json.dumps(records, ensure_ascii=False))
        return path

    def apply_args(self, **files):
        args = ["apply", "--data-dir", self.data, "--baseline", self.baseline]
        for split, path in files.items():
            args.extend(["--" + split, path])
        return args

    def test_two_appends_preserve_prefix_format_permissions_and_exact_replay(self):
        first = reviewed_fixture(1)
        prefix = b'\xef\xbb\xbf[\r\n ' + json.dumps(first, indent=1).encode("utf-8")
        suffix = b'\n]\r\n'
        self.file("corpus").write_bytes(prefix + suffix)
        self.file("corpus").chmod(0o640)
        self.snapshot()
        additions = [reviewed_fixture(2), reviewed_fixture(3)]
        args = self.apply_args(corpus=self.candidates("corpus", *additions))
        receipt = self.cli(*args)
        self.assertEqual(receipt["added"], {"corpus": 2, "test": 0, "validation": 0})
        self.assertEqual(receipt["totals"]["corpus"], 3)
        raw = self.file("corpus").read_bytes()
        self.assertEqual(json.loads(raw), [first, *additions])
        self.assertTrue(raw.startswith(prefix + b","))
        self.assertTrue(raw.endswith(suffix))
        self.assertEqual(stat.S_IMODE(self.file("corpus").stat().st_mode), 0o640)
        self.assertEqual(receipt["sha256"]["corpus"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.cli(*args)["added"], dict.fromkeys(SPLITS, 0))
        self.assertEqual(raw, self.file("corpus").read_bytes())
        self.assertEqual({p.name for p in self.data.iterdir()}, {s + ".json" for s in SPLITS})

    def test_stale_snapshot_and_changed_or_partial_replays_do_not_mutate(self):
        first, second = reviewed_fixture(1), reviewed_fixture(2)
        args = self.apply_args(test=self.candidates("test", first))
        self.file("validation").write_bytes(b"[]\n")
        self.cli(*args, success=False)
        self.assertEqual(json.loads(self.file("test").read_bytes()), [])
        self.snapshot()
        self.cli(*args)
        before = {s: self.file(s).read_bytes() for s in SPLITS}
        self.candidates("test", first, second)
        self.cli(*args, success=False)
        first["notes"] = "content changed after publication"
        self.candidates("test", first)
        self.cli(*args, success=False)
        self.assertEqual(before, {s: self.file(s).read_bytes() for s in SPLITS})

    def test_validator_failure_and_unmounted_path_do_not_create_output(self):
        args = self.apply_args(corpus=self.candidates("corpus", {"id": "incomplete"}))
        self.cli(*args, success=False)
        self.assertEqual(self.file("corpus").read_bytes(), b" [\r\n]\r\n")
        absent = self.work / "absent"
        self.cli("baseline", "--data-dir", absent, success=False)
        self.assertFalse(absent.exists())

    def test_underlength_original_rejected_for_append_but_historical_replay_is_idempotent(self):
        row = reviewed_fixture(1)
        body = "The returns desk has completed its review."
        row["input"]["current_email"]["body"] = body
        row["content_profile"] = "concise"
        for fact in row["provenance"]["grounding"]["fact_map"]:
            if fact["input_path"] == "/input/current_email/body":
                fact.update(input_quote=body, source_claim="The returns desk completed its review.")
        row["target"]["evidence"] = [{
            "code": "process_consistent", "detail": "The review is complete.",
            "spans": [{"path": "/input/current_email/body", "quote": body}],
        }]
        accepted = self.candidates("corpus", row)
        args = self.apply_args(corpus=accepted)
        rejection = self.cli(*args, success=False)
        self.assertIn("7 substantive English words; minimum 100", rejection.stderr)
        self.assertEqual(self.file("corpus").read_bytes(), b" [\r\n]\r\n")

        # Model a short original from a dataset produced before this publication rule.
        self.file("corpus").write_bytes(accepted.read_bytes())
        self.snapshot()
        receipt = self.cli(*args)
        self.assertEqual(receipt["status"], "already_applied")
        self.assertEqual(receipt["added"]["corpus"], 0)
        self.assertEqual(self.file("corpus").read_bytes(), accepted.read_bytes())

    def test_concurrent_same_submission_commits_once(self):
        args = self.apply_args(validation=self.candidates("validation", reviewed_fixture(1), reviewed_fixture(2)))
        jobs = [subprocess.Popen(self.command(*args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True) for _ in range(2)]
        added = []
        for job in jobs:
            out, err = job.communicate(timeout=30)
            self.assertEqual(job.returncode, 0, err)
            added.append(json.loads(out)["added"]["validation"])
        self.assertEqual(sorted(added), [0, 2])

    def test_interrupted_second_replace_recovers_before_retry(self):
        original = json.loads(self.baseline.read_text())
        args = self.apply_args(corpus=self.candidates("corpus", reviewed_fixture(1)),
                               test=self.candidates("test", reviewed_fixture(2)))
        # Terminate the child between two replacements, bypassing exception cleanup.
        crash = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
import commit_records
replace = os.replace
def crash_on_test(source, target):
    if target.name == 'test.json' and source.name == 'test.after':
        os._exit(88)
    return replace(source, target)
commit_records.os.replace = crash_on_test
sys.exit(commit_records.main())
"""
        child = subprocess.run([sys.executable, "-c", crash, str(SCRIPT.parent), *map(str, args)],
                               text=True, capture_output=True)
        self.assertEqual(child.returncode, 88, child.stderr)
        self.assertEqual(self.snapshot(), original)
        self.assertFalse((self.data / commit_records.WORKDIR).exists())
        self.assertEqual(self.cli(*args)["added"], {"corpus": 1, "test": 1, "validation": 0})

    def test_second_file_error_rolls_back_preceding_replace(self):
        before = {s: self.file(s).read_bytes() for s in SPLITS}
        args = SimpleNamespace(action="apply", data_dir=self.data, baseline=self.baseline,
                               corpus=self.candidates("corpus", reviewed_fixture(1)),
                               test=self.candidates("test", reviewed_fixture(2)), validation=None)
        replace = os.replace

        def fail_test_install(source, target):
            if target.name == "test.json" and source.name == "test.after":
                raise OSError("injected second-file failure")
            return replace(source, target)

        with patch.object(commit_records.os, "replace", side_effect=fail_test_install):
            with self.assertRaisesRegex(OSError, "injected"):
                commit_records.run(args)
        self.assertEqual(before, {s: self.file(s).read_bytes() for s in SPLITS})
        self.assertFalse((self.data / commit_records.WORKDIR).exists())


if __name__ == "__main__":
    unittest.main()
