"""Offline checks for the independent newsroom watcher."""
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import news_watch as watch
import index_news_links as links


NOW = datetime(2026, 12, 25, 22, 30, tzinfo=watch.BEIJING)


def source(path, day="2026-12-25", title="行业新消息"):
    return dict(url="https://news.example.org/" + path, published_at=day,
                title=title, publisher="测试新闻", discovery_only=True)


def package(path):
    with ZipFile(path, "w") as zf:
        zf.writestr("news.csv", "feed")


class WatchChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "gdelt"
        self.cache.mkdir()
        self.csv = self.root / "latest.csv"
        settings = patch.multiple(watch, STORE=self.root, HEADLINES=self.csv)
        settings.start()
        self.addCleanup(settings.stop)

    def test_rolling_window_url_filter_and_deduplication(self):
        rows = [source("one#heading"), source("one"), source("ok", "2026-12-11T16:00:00Z"),
                source("stale", "2026-12-11T15:59:59Z"), source("next", "2026-12-26"),
                source("future", "2026-12-25T14:30:01Z"), source("undated", None),
                source("restricted?%74oken=dummy"),source("bad?sig=redacted")]
        old = {"old":dict(day="2026-12-11")}
        current, new, changed = watch.update(old, {"小探":{"sources":rows}}, NOW)
        self.assertEqual((len(current), new, changed), (2,2,0))
        self.assertTrue(all(r['discovery_only'] for r in current.values()))
        later = {"小探":{"sources":[source("one", title="修订消息")]}}
        again, new, changed = watch.update(current, later, NOW + timedelta(minutes=15))
        self.assertEqual((new, changed), (0,1))
        self.assertEqual(again[source('one')['url']]['first_seen'], NOW.isoformat())

    def test_one_failed_desk_preserves_other_and_retries(self):
        ok = dict(sources=[source("one", title="=测试公式")], provider_checks=[dict(warning="")])
        directory = {"directory": {"scanned": 10}, "article_index": {"scanned_urls": 40}}
        with patch.object(watch, 'desk_review', return_value=directory), \
                patch.object(watch, 'world', side_effect=TimeoutError), \
                patch.object(watch, 'firsthand', return_value=ok):
            self.assertFalse(watch.scan(NOW))
        with self.csv.open(encoding='utf-8-sig') as f:
            row, = csv.DictReader(f)
        self.assertEqual(row['标题线索'], '测试公式')
        self.assertEqual(row['发现人'], '小探')
        with patch.object(watch,'desk_review',side_effect=ValueError), \
                patch.object(watch,'world',return_value=ok), \
                patch.object(watch,'firsthand',return_value=ok):
            self.assertTrue(watch.scan(NOW + timedelta(minutes=15)))
        runs = watch.read(self.root/'scans.json')['runs']
        self.assertEqual(runs[0]['desks']['小探3']['error'], 'TimeoutError')
        self.assertEqual(runs[1]['added'], 0)
        self.assertEqual(runs[1]['total'], 1)

    def test_prune_only_old_utc_archives_in_owned_folder(self):
        # Just after midnight in Beijing the current UTC day is still Dec 25.
        time = datetime(2026,12,26,0,1,tzinfo=watch.BEIJING)
        old = ('20261211','intl20261211000000','press20261211100000')
        keep = ('20261212','20261225','20261131','another.zip')
        for name in old+keep:
            package(self.cache/name)
        other = self.root/'20261210'
        package(other)
        (self.cache/other.name).symlink_to(other)
        (self.cache/'20261209').write_text('unrelated')
        self.assertEqual(watch.prune_cache(self.cache,time), 3)
        self.assertTrue(other.exists() and (self.cache/other.name).is_symlink())
        self.assertTrue(all((self.cache/k).exists()for k in keep + ('20261209',)))
        with self.assertRaises(ValueError):
            watch.prune_cache(self.root,time)

    def test_partial_cache_backoff_and_bounded_repair(self):
        (self.root/'observations.jsonl.gz').write_bytes(b"local")
        report = self.root/'refresh.json'
        watch.dump(report, {"time":NOW.isoformat(),"missing":[]})
        stats = dict(loaded=5, missing=[['fixture','NotFound']])
        with patch.object(links,'download',side_effect=OSError) as net, \
                patch.object(links,'build',return_value=stats) as build:
            watch.refresh(NOW + timedelta(hours=2))
            net.assert_not_called()
            watch.refresh(NOW + timedelta(hours=3))
            self.assertEqual(net.call_count, 16)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(build.call_args.kwargs["days"],14)
            watch.refresh(NOW + timedelta(hours=3,minutes=16))
            self.assertEqual(net.call_count,32)
            self.assertEqual(build.call_count,2)
        self.assertFalse(list(self.cache.iterdir()))

    def test_atomic_cache_download_and_source_boundary(self):
        key, url = next(links.batches(NOW, days=14))
        with patch.object(links,'download',side_effect=lambda _,path:package(path)):
            self.assertTrue(watch.cache_one(self.cache,(key,url)))
            with self.assertRaises(ValueError):
                watch.cache_one(self.cache,(key,'https://example.org/package'))
        self.assertTrue((self.cache/key).exists())
        self.assertEqual(len(list(self.cache.iterdir())),1)


if __name__ == '__main__':
    unittest.main()
