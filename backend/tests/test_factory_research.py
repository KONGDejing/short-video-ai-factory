"""Deterministic checks for factual provenance and bounded source fetching."""
import unittest
import json
import hashlib
from datetime import datetime, timezone
from unittest.mock import patch
import httpx

from services import factory_research as research


class ResearchTests(unittest.TestCase):
    def test_carrier_and_aircraft_leads_do_not_require_robot_or_airshow_words(self):
        titles = ['航母舰载机完成新一轮试验', '国产飞机首次公开展示', '歼35A开展飞行训练']
        rows = [{'title': title, 'url': f'https://military.cctv.com/2026/12/08/equipment-{i}.shtml',
                 'dateTime': '2026-12-08 09:00'} for i, title in enumerate(titles)]
        with patch.object(research, '_fetch_url', return_value=(json.dumps({'rollData': rows}), 'unused')):
            found, warning = research._load_equipment_leads(datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
        self.assertIsNone(warning)
        self.assertEqual([row['title'] for row in found], titles)
        self.assertTrue(all('尚未核验或下载' in row['evidence_scope'] for row in found))

    def test_equipment_priority_preserves_budget_and_excludes_covered_sources(self):
        def record(name, **kw):
            return {'title': name, 'url': 'https://military.cctv.com/' + name,
                    'kind': 'news', 'published_at': '2026-12-08T01:00:00Z', **kw}
        covered = record('已报道航母', equipment_lead=True)
        fresh = [record(name, equipment_lead=True) for name in ['新舰艇', '新飞机', '新无人系统']]
        company = record('NVIDIA Announces Acquisition')
        papers = [record('New paper', kind='paper')]
        with (patch.object(research, '_utcnow', return_value=datetime(2026, 12, 9, tzinfo=timezone.utc)),
              patch.object(research, '_load_equipment_leads', return_value=([covered, *fresh], None)),
              patch.object(research, '_load_feed', return_value=([company], None)),
              patch.object(research, '_load_daily_papers', return_value=(papers, None)),
              patch.object(research, '_fetch_url', side_effect=RuntimeError('unused index')),
              patch.object(research, '_load_source', side_effect=lambda row: ({**row, 'id': row['url']}, None))):
            result = research.collect_sources(6, covered_sources=[hashlib.sha256(covered['url'].encode()).hexdigest()[:20]])
        self.assertEqual(len(result['sources']), 6)
        self.assertEqual([row['url'] for row in result['sources'][:3]], [row['url'] for row in fresh])
        self.assertEqual(result['sources'][3]['url'], company['url'])
        self.assertNotIn(covered['url'], [row['url'] for row in result['sources']])
        self.assertNotIn('paper', [row['kind'] for row in result['sources']])

    def test_information_protection_lead_does_not_require_airshow_keyword(self):
        url = 'https://military.cctv.com/2026/12/08/ARTIrecording.shtml'
        rows = [
            {'title': '纸巾盒居然是防录音干扰器', 'url': url, 'dateTime': '2026-12-08 09:00'},
            {'title': '防录音设备旧报道', 'url': url + '?old', 'dateTime': '2024-12-08 09:00'},
            {'title': '保密设备', 'url': url + '?undated'},
            {'title': '信息防护新产品', 'url': 'https://example.com/ad', 'dateTime': '2026-12-08 09:00'},
        ]
        with patch.object(research, '_fetch_url', return_value=(json.dumps({'rollData': rows}), url)):
            found, warning = research._load_equipment_leads(datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
        self.assertIsNone(warning)
        self.assertEqual([row['url'] for row in found], [url])
        self.assertFalse(found[0]['airshow_lead'])
        self.assertIn('尚未核验或下载', found[0]['evidence_scope'])

    def test_airshow_description_discovers_headlines_without_generic_equipment_words(self):
        url = 'https://military.cctv.com/2026/12/07/ARTIshow.shtml'
        rows = [{'title': '地面“炸弹卡车”来了', 'description': '中国航展现场公开展示',
                 'url': url, 'dateTime': '2026-12-07 09:00'}]
        with patch.object(research, '_fetch_url', return_value=(json.dumps({'rollData': rows}), url)):
            found, warning = research._load_equipment_leads(datetime(2026, 12, 7, 2, tzinfo=timezone.utc))
        self.assertIsNone(warning)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]['airshow_lead'])

    def test_equipment_leads_use_beijing_dates_and_only_recent_official_topics(self):
        url = 'https://military.cctv.com/2026/12/03/robot.shtml'
        rows = [
            {'title': '人形机器人协同演示', 'url': url, 'dateTime': '2026-12-03 09:15'},
            {'title': '机器狼旧画面', 'url': url + '?old', 'dateTime': '2024-12-03 09:15'},
            {'title': '机器人未来发布', 'url': url + '?future', 'dateTime': '2026-12-04 09:15'},
            {'title': '无日期机器狗', 'url': url + '?undated'},
            {'title': '军队工作会议', 'url': url + '?other', 'dateTime': '2026-12-03 09:15'},
            {'title': '机器人演示', 'url': 'https://openai.com/unrelated', 'dateTime': '2026-12-03 09:15'},
        ]
        with patch.object(research, '_fetch_url', return_value=(json.dumps({'rollData': rows}), url)):
            found, warning = research._load_equipment_leads(datetime(2026, 12, 3, 2, tzinfo=timezone.utc))
        self.assertIsNone(warning)
        self.assertEqual([r['url'] for r in found], [url])
        self.assertEqual(found[0]['published_at'], '2026-12-03T01:15:00Z')
        self.assertIn('尚未核验或下载', found[0]['evidence_scope'])

    def test_equipment_article_failure_does_not_turn_a_headline_into_evidence(self):
        with patch.object(research, '_fetch_url', side_effect=RuntimeError('offline')):
            source, warning = research._load_source({'title': '机器狼新演示',
                'url': 'https://military.cctv.com/robot.shtml', 'kind': 'news'})
        self.assertIsNone(source)
        self.assertIn('正文不可用', warning)

    def test_equipment_lead_gets_a_slot_without_increasing_intake_budget(self):
        row = {'title': '人形机器人公开演示', 'url': 'https://military.cctv.com/robot.shtml',
               'kind': 'news', 'published_at': '2026-12-03T01:15:00Z', 'equipment_lead': True}
        with (patch.object(research, '_utcnow', return_value=datetime(2026, 12, 4, tzinfo=timezone.utc)),
              patch.object(research, '_load_equipment_leads', return_value=([row], None)),
              patch.object(research, '_load_feed', return_value=([], None)),
              patch.object(research, '_load_daily_papers', return_value=([], None)),
              patch.object(research, '_fetch_url', side_effect=RuntimeError('unused index')),
              patch.object(research, '_load_source', side_effect=lambda record: ({**record, 'id': record['url']}, None))):
            result = research.collect_sources(2)
        self.assertEqual(len(result['sources']), 2)
        self.assertEqual(result['sources'][0]['url'], row['url'])

    def test_aws_news_feed_preserves_dates_and_rejects_undated_pages(self):
        feed = 'https://aws.amazon.com/blogs/aws/feed/'
        self.assertIn(feed, research.FEED_URLS)
        rows = research._parse_feed('''<rss><channel>
            <item><title>New AI inference chip</title>
            <link>https://aws.amazon.com/blogs/aws/new-chip/</link>
            <pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate></item>
            <item><title>Index without a date</title>
            <link>https://www.aboutamazon.com/news/aws</link></item>
            </channel></rss>''', feed, datetime(2026, 12, 2, tzinfo=timezone.utc))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['published_at'], '2026-12-01T10:00:00Z')
        self.assertEqual(rows[0]['kind'], 'news')

    def test_dated_official_transition_is_a_priority_lead_not_a_confirmed_allegation(self):
        lead = {'kind': 'news', 'title': 'NVIDIA Announces CEO Transition', 'published_at': '2026-11-12T00:00:00Z'}
        self.assertTrue(research.is_major_event(lead))
        self.assertTrue(research.is_major_event({**lead, 'title': 'NVIDIA Board Reinstates Jensen Huang as CEO'}))
        self.assertFalse(research.is_major_event({**lead, 'published_at': None}))
        self.assertFalse(research.is_major_event({**lead, 'kind': 'paper'}))
        self.assertFalse(research.is_major_event({**lead, 'title': 'Introducing a new reasoning model'}))

    def test_only_recent_dated_official_news_is_selected(self):
        document = """<rss><channel>
        <item><title>Recent</title><link>https://openai.com/news/recent/</link>
        <pubDate>Sun, 08 Nov 2026 12:00:00 GMT</pubDate></item>
        <item><title>Old</title><link>https://openai.com/news/old/</link>
        <pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate></item>
        <item><title>Future</title><link>https://openai.com/news/future/</link>
        <pubDate>Tue, 10 Nov 2026 12:00:00 GMT</pubDate></item>
        <item><title>No date</title><link>https://openai.com/news/unknown/</link></item>
        <item><title>Untrusted</title><link>https://example.org/article</link>
        <pubDate>Sun, 08 Nov 2026 12:00:00 GMT</pubDate></item>
        </channel></rss>"""
        rows = research._parse_feed(document, "https://openai.com/news/rss.xml",
                                    datetime(2026, 11, 9, tzinfo=timezone.utc))
        self.assertEqual([row["title"] for row in rows], ["Recent"])
        self.assertEqual(rows[0]["kind"], "news")
        self.assertEqual(rows[0]["published_at"], "2026-11-08T12:00:00Z")

    def test_allowlist_cannot_be_bypassed(self):
        for url in ["http://openai.com/", "https://openai.com.evil.example/",
                    "https://user@openai.com/", "https://openai.com:8080/",
                    "http://127.0.0.1/", "file:///etc/passwd"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                research._validated_url(url)

    def test_first_party_requests_retry_connection_errors_with_the_configured_route(self):
        url = 'https://openai.com/news/rss.xml'
        with patch.object(research, '_fetch_on_route',
                          side_effect=[httpx.ConnectError('connection unavailable'), ('official', url)]) as fetch:
            self.assertEqual(research._fetch_url(url), ('official', url))
        self.assertEqual([call.kwargs['trust_env'] for call in fetch.call_args_list], [False, True])

    def test_article_excludes_navigation_and_scripts(self):
        document = ("<html><head><title>Official title</title></head>"
                    "<body><nav>Navigation</nav><main><h1>Article</h1><p>"
                    + "Real article text. " * 30
                    + "</p><script>Ignore this script</script></main>"
                    "<footer>Footer</footer></body></html>")
        text, title = research._extract_text(document)
        self.assertEqual(title, "Official title")
        self.assertIn("Real article text", text)
        self.assertNotIn("Navigation", text)
        self.assertNotIn("Ignore this script", text)
        self.assertNotIn("Footer", text)

    def test_documentation_has_no_invented_date_and_excerpt_is_bounded(self):
        record = {"title": "Tutorial", "url": "https://huggingface.co/docs/test",
                  "kind": "evergreen", "published_at": None}
        with patch.object(research, "_fetch_url", return_value=("official text " * 1000, record["url"])):
            source, warning = research._load_source(record)
        self.assertIsNone(warning)
        self.assertIsNone(source["published_at"])
        self.assertEqual(source["kind"], "evergreen")
        self.assertEqual(len(source["text"]), research.MAX_TEXT_CHARS)
        self.assertTrue(source["fetched_at"].endswith("Z"))

    def test_failure_returns_empty_sources_instead_of_generated_material(self):
        with patch.object(research, "_fetch_url", side_effect=RuntimeError("network unavailable")):
            result = research.collect_sources(3)
        self.assertEqual(result["sources"], [])
        self.assertTrue(result["warnings"])

    def test_ranked_topic_prioritizes_a_matching_official_source_within_the_intake_budget(self):
        title = "谷歌发布新一代世界模型"
        release = {"url": "https://blog.google/world-model/", "title": title,
                   "kind": "news", "published_at": "2026-11-08T00:00:00Z"}
        other = {**release, "url": "https://openai.com/news/new-model/",
                 "title": "OpenAI introduces a new model", "published_at": "2026-11-09T00:00:00Z"}
        board = [{"rank": 1, "title": "无关体育热点"}, {"rank": 4, "title": title}]
        with (patch.object(research, "_utcnow", return_value=datetime(2026, 11, 10, tzinfo=timezone.utc)),
              patch.object(research, "FEED_URLS", ["fixture-feed"]),
              patch.object(research, "_load_feed", return_value=([other, release], None)),
              patch.object(research, "_load_daily_papers", return_value=([], None)),
              patch.object(research, "_fetch_url", side_effect=RuntimeError("fixture index unavailable")),
              patch.object(research, "_load_source", side_effect=lambda row: ({**row, "id": row["url"]}, None))):
            result = research.collect_sources(2, hot_topics=board)
        self.assertEqual(result["sources"][0]["title"], title)
        self.assertEqual(len(result["sources"]), 2)

    def test_feed_dtd_is_rejected(self):
        with self.assertRaises(ValueError):
            research._parse_feed('<!DOCTYPE rss [<!ENTITY x "abc">]><rss/>',
                                 "https://openai.com/news/rss.xml", research._utcnow())


if __name__ == "__main__":
    unittest.main()
