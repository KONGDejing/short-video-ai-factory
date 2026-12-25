"""Run with python3 -m unittest discover -s scripts/tests -p test_check_news_dates.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_news_dates as news


TODAY = date(2026, 12, 25)


def report(**changes):
    return dict({"id": "a", "kind": "report", "event_date": "2026-12-19",
                 "published_date": "2026-12-25", "url": "https://example.org/news"},
                **changes)


class DateChecks(unittest.TestCase):
    def test_priority_uses_oldest_date_and_stops_at_thirty(self):
        for day, tier in (("2026-12-19", "近7天优先"), ("2026-12-17", "近14天补充"),
                          ("2026-12-12", "近14天补充"), ("2026-12-11", "月内精选"),
                          ("2026-11-26", "月内精选")):
            row = report(kind="footage", captured_date=day)
            if tier == "月内精选":
                self.assertFalse(news.check({"items": [row]}, today=TODAY)["passed"])
                row["selection_reason"] = "用于解释本次报告引用的首次公开画面"
            result = news.check({"items": [row]}, today=TODAY)
            self.assertTrue(result["passed"], result)
            self.assertEqual(result["tiers"]["a"], tier)
        old = report(kind="footage", captured_date="2026-11-25", selection_reason="仍有引用")
        self.assertFalse(news.check({"items": [old]}, today=TODAY)["passed"])

    def test_seven_dates_inclusive(self):
        items = [report(), report(id="b", kind="footage", captured_date="2026-12-19")]
        result = news.check({"items": items}, today=TODAY)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["priority_start"], "2026-12-19")
        self.assertEqual(result["window_end"], "2026-12-25")

    def test_every_date_is_checked_independently(self):
        for field in ("event_date", "published_date", "captured_date"):
            for bad in (None, "", 20261224, "2026-11-25", "2026-12-26",
                        "2026-02-29", "2026-12-25T00:00", "20261224", "2026-W52-4"):
                with self.subTest(field=field, bad=bad):
                    row = report(kind="footage", captured_date="2026-12-22")
                    row[field] = bad
                    result = news.check({"items": [row]}, today=TODAY)
                    self.assertFalse(result["passed"])
                    self.assertIn("items[0]." + field, result["errors"][0])

    def test_all_required_fields(self):
        for field in ("id", "kind", "url", "event_date", "published_date", "captured_date"):
            with self.subTest(field=field):
                row = report(kind="footage", captured_date="2026-12-23")
                del row[field]
                result = news.check({"items": [row]}, today=TODAY)
                self.assertFalse(result["passed"])
                self.assertIn("." + field, result["errors"][0])

    def test_empty_and_mistyped_data(self):
        for plan in (None, [], {}, {"items": {}}, {"items": []}, {"items": [None]}):
            with self.subTest(plan=plan):
                self.assertFalse(news.check(plan, today=TODAY)["passed"])

    def test_all_issues_are_reported(self):
        items = [report(), report(id=" a ", url="  "), report(id="", kind="clip"),
                 report(id="x", url="https://"), report(id="y", url="https://news:bad/")]
        result = news.check({"items": items}, today=TODAY)
        self.assertFalse(result["passed"])
        errors = " ".join(result["errors"])
        for field in ("items[1].id", "items[1].url", "items[2].id",
                      "items[2].kind", "items[3].url", "items[4].url"):
            self.assertIn(field, errors)

    def test_midnight_in_shanghai_and_new_year(self):
        instant = datetime.fromisoformat("2026-12-31T16:00:00+00:00")
        with patch.object(news, "datetime") as clock:
            clock.now.side_effect = lambda tz: instant.astimezone(tz)
            result = news.check({"items": [report(event_date="2026-12-26",
                                                  published_date="2027-01-01")]})
        self.assertTrue(result["passed"], result)
        self.assertEqual(clock.now.call_args.args[0].key, "Asia/Shanghai")
        self.assertEqual(result["priority_start"], "2026-12-26")


class CommandLineChecks(unittest.TestCase):
    def run_cli(self, content, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            if content is not None:
                path.write_text(content, encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", news.__file__, str(path), *args],
                                  text=True, capture_output=True)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0 if result["passed"] else 1)
        return result

    def test_cli_current_date(self):
        day = datetime.now(news.ZoneInfo("Asia/Shanghai")).date().isoformat()
        data = {"items": [report(event_date=day, published_date=day)]}
        self.assertTrue(self.run_cli(json.dumps(data))["passed"])

    def test_cli_failure_and_no_clock_override(self):
        for content in (None, "", "{", '{"items":[]}', '{"items":[{}]}'):
            with self.subTest(content=content):
                result = self.run_cli(content)
                self.assertFalse(result["passed"])
                self.assertTrue(result["errors"])
        data = json.dumps({"items": [report()]})
        self.assertFalse(self.run_cli(data, "--today", "2026-12-25")["passed"])


if __name__ == "__main__":
    unittest.main()
