"""Use synthetic receipts only. No network, logged-in portals or publication."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platform_review_watch as watch

DID = "7123456789123456789"
KEY = "douyin-" + DID
T = dict(key=KEY, id=DID, title="示例", date="2026.12.25", site="douyin",
         project="sample", item="job-a", master="a" * 64, submitted=100)
WAIT = dict(status="reviewing", label="审核中", identity_ok=True, id=DID)
COPY = dict(WAIT, status="limited", label="高度相似")
CLEAR = dict(WAIT, status="unknown", label="", clear=True)


class Policy(unittest.TestCase):
    def test_grace_and_repeated_observations(self):
        row = {}
        for now in [100, 400, 700]:
            row = watch.decide(T, row, WAIT, now)
            self.assertFalse(row["reason"])
        self.assertEqual(watch.decide(T, row, WAIT, 1001)["reason"], "prolonged")
        self.assertFalse(watch.decide(T, row, WAIT, 1700)["reason"])

    def test_cleared_then_reenters(self):
        row = watch.decide(T, {}, WAIT, 100)
        row = watch.decide(T, row, CLEAR, 300)
        self.assertEqual(watch.decide(T, row, WAIT, 400)["reason"], "returned")

    def test_explicit_feedback_and_unknown(self):
        self.assertEqual(watch.decide(T, {}, COPY, 600)["reason"], "explicit")
        for x in [dict(COPY, label="流量减少"), dict(COPY, label="仅自己可见"),
                  dict(COPY, identity_ok=False), dict(COPY, id="another"), {}]:
            self.assertFalse(watch.decide(T, {}, x, 800)["reason"])


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.jobs = root / "jobs"
        self.job = self.jobs / (KEY + ".json")
        self.config = dict(enabled=True, since=0, worker=True, codex="/unavailable")
        for name, value in dict(DATA=root, CONFIG=root / "conf.json", PROJECTS=root / "projects",
                                LEDGERS=root / "ledgers").items():
            p = patch.object(watch, name, value)
            p.start()
            self.addCleanup(p.stop)
        watch.store(watch.CONFIG, self.config)

    def simulate(self, answer=COPY, target=T):
        with patch.object(watch, "discover", side_effect=lambda s, _: [target] if s == "douyin" else []), \
             patch.object(watch.probe, "observe", return_value={KEY: answer}), \
             contextlib.redirect_stdout(io.StringIO()):
            watch.scan(self.config)

    def test_receipt_id_hash_date_and_removal(self):
        folder = watch.PROJECTS / "sample" / "receipt"
        ts = "2026-12-25T11:00:00+00:00"
        watch.store(folder / "douyin-copy.json", {"title": T["title"], "caption": T["date"]})
        watch.store(folder / "douyin-publish.json", dict(item_id=T["item"], status="submitted",
                    hashes={"master.mp4": T["master"]}, platform="douyin", action="publish"))
        watch.store(folder / "douyin-official-readback.json", dict(title=T["title"], title_visible=True,
                    matched=1, checked_at=ts, public_url="https://www.douyin.com/video/" + DID,
                    submission_confirmed=True))
        self.assertFalse(watch.discover("douyin", 0))
        watch.store(watch.LEDGERS / "douyin/submissions.json", {T["item"]: dict(status="submitted", submitted_at=ts)})
        self.assertEqual(watch.discover("douyin", 0), [dict(T, submitted=watch.stamp(ts))])
        self.assertFalse(watch.discover("douyin", watch.stamp(ts) + 1))
        watch.store(folder / "douyin-removed.json", {"id": DID})
        self.assertFalse(watch.discover("douyin", 0))

    def test_daily_runtime_works_discovery_and_pin(self):
        folder = watch.PROJECTS.parent / "ai5_1231/works/ai1231-2/receipt"
        ts = "2026-12-25T11:00:00+00:00"
        watch.store(folder / "douyin-copy.json", {"title": T["title"], "caption": T["date"]})
        watch.store(folder / "douyin-publish.json", dict(item_id=T["item"], status="submitted",
                    hashes={"master.mp4": T["master"]}, platform="douyin", action="publish"))
        watch.store(folder / "douyin-official-readback.json", dict(title=T["title"], title_visible=True,
                    matched=1, checked_at=ts, public_url="https://www.douyin.com/video/" + DID,
                    submission_confirmed=True))
        watch.store(watch.LEDGERS / "douyin/submissions.json", {T["item"]: dict(status="submitted", submitted_at=ts)})
        found = watch.discover("douyin", 0)
        self.assertEqual(found, [dict(T, project="ai5_1231/works/ai1231-2", submitted=watch.stamp(ts))])
        self.assertFalse(watch.protected(found[0], self.config))
        (folder / (KEY + ".observe-only")).touch()
        self.assertTrue(watch.protected(found[0], self.config))

    def test_explicit_owner_exception_and_receipt_pin(self):
        self.config.update(observe_only=[KEY])
        self.simulate()
        self.assertFalse(self.job.exists())
        row = watch.load(watch.DATA / "observations.json")[KEY]
        self.assertTrue(row["observe_only"])
        self.config.pop("observe_only")
        pin = watch.PROJECTS / T["project"] / "receipt" / (KEY + ".observe-only")
        pin.parent.mkdir(parents=True)
        pin.touch()
        self.simulate()
        self.assertFalse(self.job.exists())

    def test_cancel_queue_on_recovery(self):
        self.simulate()
        with patch.object(watch, "discover", return_value=[T]), \
             patch.object(watch.probe, "observe", return_value={KEY: CLEAR}), \
             patch.object(watch.subprocess, "run") as run:
            watch.worker(self.config)
            run.assert_not_called()
        self.assertEqual(watch.load(self.job)["state"], "cancelled")

    def test_single_dispatch_and_no_claim_of_publication(self):
        self.simulate()
        with patch.object(watch, "discover", return_value=[T]), \
             patch.object(watch.probe, "observe", return_value={KEY: COPY}), \
             patch.object(watch, "in_standby", return_value=False), \
             patch.object(watch.subprocess, "run") as run:
            watch.worker(dict(self.config, observe_only=[KEY]))
            run.assert_not_called()
            watch.worker(self.config)
            watch.worker(self.config)
            run.assert_called_once()
            self.assertIn("--approve-for-me", run.call_args.args[0])
            self.assertEqual(watch.load(self.job)["state"], "blocked")

    def test_worker_verifies_new_receipt(self):
        self.simulate()
        new = dict(T, id="7123456789123456790", master="b" * 64, item="job-b")
        def mock_run(cmd, **kwargs):
            Path(cmd[-2]).write_text(new["id"])
            return type("Reply", (), {"returncode": 0})
        with patch.object(watch, "discover", side_effect=[[T], [new]]), \
             patch.object(watch.probe, "observe", return_value={KEY: COPY}), \
             patch.object(watch, "in_standby", return_value=False), \
             patch.object(watch.subprocess, "run", side_effect=mock_run):
            watch.worker(self.config)
        self.assertEqual(watch.load(self.job)["replacement"], new["id"])


if __name__ == "__main__":
    unittest.main()
