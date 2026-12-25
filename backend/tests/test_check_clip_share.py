"""Run directly with python3 backend/tests/test_check_clip_share.py."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check_clip_share.py"
spec = importlib.util.spec_from_file_location("check_clip_share", SCRIPT)
clips = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clips)


def source(*cuts, key="a", seconds=100):
    return {"id": key, "seconds": seconds, "cuts": list(cuts)}


class ClipShareTests(unittest.TestCase):
    def test_empty_source_list_must_be_explicit(self):
        report = clips.check({"seconds": 60, "sources": []})
        self.assertTrue(report["passed"])
        self.assertEqual(report["listed_edit_percent"], 0)
        self.assertEqual(report["long_runs"], [])
        with self.assertRaises(KeyError):
            clips.check({"seconds": 60})

    def test_exactly_half_and_exactly_ten_seconds_pass(self):
        report = clips.check({"seconds": 20, "sources": [
            source([0, 5, 0.1, 5.25], [5, 10, 5.25, 10.1], seconds=20)
        ]})
        self.assertTrue(report["passed"])
        row = report["sources"][0]
        self.assertEqual(row["source_percent"], 50)
        self.assertEqual(row["edit_percent"], 50)
        self.assertEqual(row["longest_run_seconds"], 10)

    def test_reordered_cuts_across_rows_are_one_run(self):
        # Four successive shots jump to different timecodes on one original.
        plan = {"seconds": 150, "sources": [
            source([75, 78.56, 38.92, 42.48], [10, 13.6, 31.72, 35.32]),
            source([44, 47.6, 35.32, 38.92], [0, 3.12, 42.48, 45.6], key=" a "),
        ]}
        report = clips.check(plan)
        self.assertTrue(report["share_passed"])
        self.assertFalse(report["passed"])
        self.assertEqual(len(report["sources"]), 1)
        self.assertEqual(report["long_runs"], [
            {"id": "a", "edit_in": 31.72, "edit_out": 45.6, "seconds": 13.88, "cuts": 4}
        ])

    def test_overlapping_edits_and_layers_use_union_coverage(self):
        report = clips.check({"seconds": 40, "sources": [
            source([12, 20, 0, 8], [13, 15, 1, 3], [17, 24, 5, 12]),
            source([0, 8, 8, 16], key="b"),
        ]})
        self.assertEqual(report["listed_edit_percent"], 40)
        self.assertEqual(report["sources"][0]["source_percent"], 12)
        self.assertEqual(report["sources"][0]["edit_percent"], 30)
        self.assertEqual(report["long_runs"][0]["cuts"], 3)
        self.assertEqual(report["long_runs"][0]["seconds"], 12)
        self.assertTrue(report["sources"][1]["passed"])

    def test_repeating_an_excerpt_with_a_gap_counts_twice_in_the_edit(self):
        plan = {"seconds": 20, "sources": [source([2, 5, 1, 7], [2, 5, 8, 14])]}
        report = clips.check(plan)
        self.assertFalse(report["passed"])
        self.assertFalse(report["share_passed"])
        self.assertEqual(report["long_runs"], [])
        self.assertEqual(report["sources"][0]["source_percent"], 3)
        self.assertEqual(report["sources"][0]["edit_percent"], 60)
        self.assertEqual(report["sources"][0]["longest_run_seconds"], 6)

    def test_speeding_up_does_not_relax_source_limit(self):
        report = clips.check({"seconds": 20, "sources": [source([0, 51, 0, 4])]})
        self.assertFalse(report["share_passed"])
        self.assertFalse(report["passed"])
        self.assertEqual(report["long_runs"], [])

    def test_report_orders_each_run_by_edit_time(self):
        report = clips.check({"seconds": 80, "sources": [
            source([0, 11, 45, 56], [11, 22, 20, 31]),
            source([5, 17, 0, 12], key="b"),
        ]})
        self.assertEqual([r["edit_in"] for r in report["long_runs"]], [0, 20, 45])

    def test_invalid_inputs_fail(self):
        for sources in (
            [source()], [source([0, 1, 0, 1], key=" ")],
            [source([1, 0, 0, 1])], [source([0, 101, 0, 1])],
            [source([0, 1, 0, 61])], [source([0, 1, 1, 1])],
            [source([0, 1, 0, 1]), source([0, 1, 1, 2], seconds=99)],
        ):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                clips.check({"seconds": 60, "sources": sources})

    def test_cli_distinguishes_review_from_invalid_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps({"seconds": 60, "sources": [
                source([0, 8, 0, 10.04])
            ]}), encoding="utf-8")

            def run(*args):
                return subprocess.run([sys.executable, str(SCRIPT), str(path), *args],
                                      capture_output=True, text=True)

            review = run()
            self.assertEqual(review.returncode, 1)
            self.assertEqual(json.loads(review.stdout)["long_runs"][0]["seconds"], 10.04)
            passed = run("--max-continuous-seconds", "10.04")
            self.assertEqual(passed.returncode, 0)
            self.assertTrue(json.loads(passed.stdout)["passed"])
            for value in ("0", "-1", "NaN", "Infinity", "invalid", "1e309", "1e-400"):
                with self.subTest(value=value):
                    failed = run("--max-continuous-seconds", value)
                    self.assertEqual(failed.returncode, 2)
                    self.assertNotIn("Traceback", failed.stderr)


if __name__ == "__main__":
    unittest.main()
