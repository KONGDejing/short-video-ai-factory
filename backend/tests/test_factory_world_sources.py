"""Network-free tests for discovery metadata and source selection."""
from datetime import datetime, timezone
import hashlib
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from services import factory_research as research
from services import factory_world_sources as world


NOW = datetime(2026, 12, 25, 11, tzinfo=timezone.utc)
FEEDS = {feed.publisher: feed for feed in world.WORLD_FEEDS}


class WorldSourcesTests(unittest.TestCase):
    def test_registry_is_diverse_and_allowlisted(self):
        self.assertGreaterEqual(len(FEEDS), 10)
        self.assertGreaterEqual(len({f.language for f in FEEDS.values()}), 5)
        self.assertEqual(len(FEEDS), len(world.WORLD_FEEDS))
        self.assertTrue({"航天", "跨境贸易", "国防", "人工智能", "半导体"}
                        <= {f.topic for f in FEEDS.values()})
        for feed in FEEDS.values():
            self.assertIn(urlsplit(feed.url).hostname, world.WORLD_HOSTS)
            self.assertEqual(research._validated_url(feed.url), feed.url)

    def test_rss_parsed_as_lead_without_article_download(self):
        feed = FEEDS["世界贸易组织"]
        url = "https://www.wto.org/spanish/news_s/news26_s/tech_22dec26_591_s.htm"
        title = ("La República de Corea dona CHF 61.500 al Fondo Fiduciario Global "
                 "de la OMC y al Programa de Cátedras OMC")
        xml = f"""<rss><channel><item><title>{title}</title>
          <pubDate>Tue, 22 Dec 2026 00:00:00 GMT</pubDate>
          <link>{url}</link></item></channel></rss>"""
        with (patch.object(world, "WORLD_FEEDS", [feed]),
              patch.object(research, "_fetch_url", return_value=(xml, feed.url)) as fetch):
            result = world.collect_world_sources(now=NOW)
        fetch.assert_called_once_with(feed.url)
        self.assertEqual(result["warnings"], [])
        [row] = result["sources"]
        self.assertEqual((row["language"], row["title"], row["url"]), ("es", title, url))
        self.assertEqual(row["published_at"], "2026-12-22T00:00:00Z")
        self.assertEqual(row["evidence_scope"], "feed_lead")
        self.assertTrue(row["discovery_only"] and result["discovery_only"])

    def test_shanghai_boundary_dates_hosts_and_history(self):
        feed = FEEDS["欧洲航天局"]
        def fixture(path, published):
            return {"url": path, "published_at": published, "title": "test"}
        url = "https://www.esa.int/"
        old = hashlib.sha256((url + "covered").encode()).hexdigest()[:20]
        rows = [
            fixture(url + "included", "2026-12-18T16:00:00Z"),
            fixture(url + "included#section", "2026-12-18T16:00:00Z"),
            fixture(url + "second-week", "2026-12-18T15:59:59Z"),
            fixture(url + "manual", "2026-12-11T15:59:59Z"),
            fixture(url + "too-old", "2026-11-25T15:59:59Z"),
            fixture(url + "tomorrow", "2026-12-25T11:00:01Z"),
            fixture(url + "undated", None),
            fixture(url + "covered", "2026-12-25T11:00:00Z"),
            fixture("https://www.jaxa.jp/", "2026-12-25T10:30:00Z"),
            fixture("http://www.esa.int/", "2026-12-25T10:30:00Z"),
        ]
        with (patch.object(world, "WORLD_FEEDS", [feed]),
              patch.object(research, "_load_feed", return_value=(rows, None))):
            result = world.collect_world_sources(now=NOW, covered_sources=[old])
        self.assertEqual([r["url"] for r in result["sources"]], [url + "included", url + "second-week"])
        self.assertEqual([r["window_days"] for r in result["sources"]], [7, 14])
        [manual] = result["manual_leads"]
        self.assertEqual(manual["url"], url + "manual")
        self.assertTrue(manual["manual_only"] and manual["discovery_only"])
        self.assertNotIn("text", manual)

    def test_publisher_rotation_never_displaces_a_current_week_story(self):
        feeds = [FEEDS["英国国防部"], FEEDS["三星电子"]]
        def sample(url, now):
            day = 16 if url == feeds[0].url else 23
            return [{"url": f"{url}/{i}", "published_at": f"2026-12-{day}T08:00:00Z",
                     "title": "test"} for i in range(3)], None
        with (patch.object(world, "WORLD_FEEDS", feeds),
              patch.object(research, "_load_feed", side_effect=sample)):
            result = world.collect_world_sources(2, now=NOW)
        self.assertEqual([r["language"] for r in result["sources"]], ["ko", "ko"])

    def test_one_per_publisher_first_and_provider_failure_isolated(self):
        feeds = [FEEDS[name] for name in ("英国国防部", "三星电子", "欧洲航天局")]
        def sample(url, now):
            if url == feeds[2].url:
                return [], "feed unavailable"
            date = "2026-12-21" if url == feeds[0].url else "2026-12-24"
            return [{"url": f"{url}/{i}", "published_at": f"{date}T08:00:00Z",
                     "title": "test"} for i in range(8)], None
        with (patch.object(world, "WORLD_FEEDS", feeds),
              patch.object(research, "_load_feed", side_effect=sample)):
            result = world.collect_world_sources(2, now=NOW)
        self.assertEqual([r["language"] for r in result["sources"]], ["ko", "en"])
        self.assertEqual(result["sources"][1]["date_basis"], "feed_updated")
        self.assertEqual(result["warnings"], ["feed unavailable"])
        self.assertEqual([r["candidate_count"] for r in result["provider_checks"]], [3, 3, 0])

    def test_brazil_feed_follows_local_month(self):
        feed = FEEDS["巴西发展工业贸易和服务部"]
        with (patch.object(world, "WORLD_FEEDS", [feed]),
              patch.object(research, "_load_feed", return_value=([], None)) as fetch):
            now = datetime(2027, 1, 1, 2, tzinfo=timezone.utc)
            world.collect_world_sources(now=now)
        self.assertTrue(fetch.call_args.args[0].endswith("/2026/dezembro/RSS"))

    def test_invalid_budget_or_clock_rejected_before_fetch(self):
        for limit in (False, -1, 0, 43):
            with self.assertRaises(ValueError):
                world.collect_world_sources(limit)
        with self.assertRaises(ValueError):
            world.collect_world_sources(now=NOW.replace(tzinfo=None))
