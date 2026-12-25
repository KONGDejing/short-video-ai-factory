"""Offline first-party listing fixtures. No scheduler or persistence imports."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import httpx

from services import factory_firsthand_watch as watch


NOW = datetime(2026, 12, 25, 13, 0, tzinfo=timezone.utc)
BY_NAME = {p.publisher: p for p in watch.PROVIDERS}


class FirsthandTests(unittest.TestCase):
    def parse(self, name, html):
        return watch._parse(BY_NAME[name], html, NOW)

    def test_joins_only_matching_hosts_and_shanghai_calendar_days(self):
        def link(href, stamp):
            return f'<li><a href="{href}">商务部例行记者会</a><span>[{stamp}]</span></li>'
        p = '/xwfb/xwfyrth/art/2026/art_abcdef.html'
        page = ''.join(link(href, day) for href, day in [
            (p+'?spm=123', '2026-12-12'), (p+'#dup', '2026-12-12'),
            (p.replace('abcdef','112233'), '2026-12-11'),
            (p.replace('abcdef','445566'), '2026-12-26'),
            (p.replace('abcdef','778899'), '2026-02-31'),
            (p.replace('abcdef','aabbcc'), '未核实日期'),
            ('//example.org'+p, '2026-12-25'),
            ('http://www.mofcom.gov.cn'+p, '2026-12-25'),
            ('https://www.mofcom.gov.cn@example.org'+p, '2026-12-25'),
            ('https://www.mofcom.gov.cn:8443'+p, '2026-12-25'),
        ])
        [item] = self.parse("商务部", page)
        self.assertEqual(item, dict(title='商务部例行记者会', publisher='商务部',
                                    url='https://www.mofcom.gov.cn'+p,
                                    published_at='2026-12-12', discovery_only=True))
        later = datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(watch._parse(BY_NAME["商务部"], link(p,'2026-12-12'), later), [])

    def test_date_must_belong_to_article(self):
        html = '''<meta name="MakeTime" content="2026-12-25 14:10">
        <li><a href="/xwfb/xwfyrth/art/2026/art_123456.html">未标日期的消息</a></li>
        <li><span>[2026-12-25]</span></li>
        <script><a href="/xwfb/xwfyrth/art/2026/art_abcdef.html">脚本中的内容</a>
        <span>[2026-12-25]</span></script>'''
        self.assertEqual(self.parse('商务部', html), [])

    def test_fm_and_cctv(self):
        [item] = self.parse("外交部", '''<li><a href="./202612/t20261225_12086538.shtml">
            2026年12月25日外交部发言人主持例行记者会（2026-12-25）</a></li>''')
        self.assertEqual(item['published_at'], '2026-12-25')
        self.assertNotIn('（2026', item['title'])
        [cctv] = self.parse("央视新闻", '''<a href="/2026/12/24/ARTIabc123.shtml?spm=abc">最新现场消息报道</a>''')
        self.assertEqual(cctv['published_at'], '2026-12-24')
        self.assertNotIn('?', cctv['url'])

    def test_us_list_dates(self):
        white = '''<h2><a href="/releases/2026/12/press-release/">Example announcement</a></h2>
            <a href="/releases/">Releases</a><time datetime="2026-12-24T12:00:00-05:00">December 24, 2026</time>'''
        [item] = self.parse('白宫公告', white)
        self.assertEqual(item['published_at'], '2026-12-24')
        self.assertEqual(self.parse('白宫公告',white.replace('24T','25T')), [])
        [bis] = self.parse("美国商务部工业与安全局", '''<span>December 23, 2026</span>
            <a href="/press-release/example"><h3>Example export controls</h3></a>''')
        self.assertEqual(bis['published_at'], '2026-12-23')
        [press] = self.parse('美国众议院外委会', '''
            <a href="/news/press-releases/example">Committee announcement</a>
            <div>December 22, 2026</div>''')
        self.assertEqual(press['published_at'], '2026-12-22')

    def test_fixed_provider_list_and_failure_isolation(self):
        def fetch(provider):
            if provider.publisher == "外交部":
                raise httpx.ReadTimeout("omitted")
            return '<a href="/2026/12/24/ARTI01234.shtml">国内经济新闻动态</a>'
        with patch.object(watch, '_fetch', side_effect=fetch) as mock:
            result = watch.collect_firsthand(NOW)
        self.assertEqual(mock.call_count, len(watch.PROVIDERS))
        self.assertEqual(len(result['provider_checks']), len(watch.PROVIDERS))
        self.assertEqual(result['provider_checks'][0]['warning'], 'ReadTimeout')
        self.assertEqual(len(result['sources']),1)
        self.assertTrue(result['sources'][0]['discovery_only'])
        with self.assertRaises(ValueError):
            watch.collect_firsthand(datetime(2026, 12, 25))
        with self.assertRaises(ValueError):
            watch._fetch(watch.Provider('other','https://example.org/',r'/', 'path'))

    def test_redirect_and_size_limit(self):
        provider = BY_NAME['外交部']
        for code, payload, error in [(302, b'', httpx.HTTPStatusError),
                                     (200, b'x'*(watch.LIMIT+1), ValueError)]:
            response = httpx.Response(code, content=payload, request=httpx.Request('GET',provider.url),
                                      headers={'Content-Type':'text/html','Location':'https://example.org'})
            with patch.object(watch.httpx,'stream') as mock:
                mock.return_value.__enter__.return_value = response
                with self.assertRaises(error):
                    watch._fetch(provider)
                self.assertFalse(mock.call_args.kwargs['follow_redirects'])
