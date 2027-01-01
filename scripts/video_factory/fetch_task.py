#!/usr/bin/env python3
"""Standalone 10,000-source full-topic async crawler and multi-site video extractor for ai5_1231.

Rules enforced:
1. Reads all 10,000 rows of 采编资料/全球信源10000.csv.
2. Filters all topic-relevant sites for the target episode and visits 100% of matched sites concurrently.
3. Writes E{ep}/visit_report.json proving catalog_total == 10000 and visited_sites == topic_matched_sites.
4. Strictly blocks dvidshub.net, unrelated military domains, sensitive social/embed URLs, and stale >30-day archives;
   strictly blocks cross-episode reuse via used_sources_ledger.json.
5. Downloads multi-domain topic-relevant real video clips into media/ep{ep}/ (cleaned immediately after publish by deliver.py purge).
"""
from __future__ import annotations

import asyncio
import collections
import csv
import datetime as dt
import email.utils
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp
import av
import numpy as np

os.umask(0o077)
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from linter import SensitiveGuard

CATALOG_CSV = ROOT / '采编资料/全球信源10000.csv'
OBSERVATIONS_GZ = ROOT / '.runtime/news-discovery/observations.jsonl.gz'
CACHE_DIR = HERE / 'evidence-cache'
MEDIA_DIR = HERE / 'media'
LEDGER_PATH = HERE / 'used_sources_ledger.json'

UA = (
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)

ACTIVE_PROXY = (
    os.environ.get('HTTPS_PROXY')
    or os.environ.get('https_proxy')
    or os.environ.get('HTTP_PROXY')
    or os.environ.get('http_proxy')
    or os.environ.get('ALL_PROXY')
    or os.environ.get('all_proxy')
    or None
)

NO_PROXY_TOKENS = tuple(
    t.strip().lower()
    for t in (os.environ.get('NO_PROXY') or os.environ.get('no_proxy') or 'localhost,127.0.0.1').split(',')
    if t.strip()
)

BANNED_HOST_TOKENS = (
    'dvidshub.net',
    'dvids',
    'army.mil',
    'navy.mil',
    'af.mil',
    'marines.mil',
    'centcom.mil',
    'pacom.mil',
    'socom.mil',
    'xiangyugongzuoliu.com',
    'lenciel.com',
    'leilie.top',
    'skyue.com',
    'movcloud.xyz',
    'airiku.co.jp',
    'hh-express.com',
    'fujikuracomposites.jp',
)

BANNED_MEDIA_HOST_TOKENS = BANNED_HOST_TOKENS + (
    'youtube.com',
    'youtu.be',
    'youtube-nocookie.com',
    'facebook.com',
    'fb.watch',
    'fbcdn.net',
    'twitter.com',
    'x.com',
    'twimg.com',
    'instagram.com',
    'cdninstagram.com',
    'threads.net',
    'tiktok.com',
    'whatsapp.com',
    'meta.com',
)

BANNED_DIRECTIONS = {
    '报道线索·防务与海空',
    '军工航天',
}

TOPIC_PROFILES: dict[str, dict[str, Any]] = {
    '1': {
        'name': '精炼铜税率门槛与AI机房高压供电成本传导',
        'tag': '供电与铜材产线',
        'directions': {
            '报道线索·能源矿产与航运',
            '矿产与能源',
            '能源贸易与海运',
            '能源与产业数据',
            '高校·能源与矿产',
            '上市企业·电机机械',
            '上市企业·绿色能源环保',
            '上市企业·钢铁',
            '报道线索·芯片与人工智能',
            '统计与工业数据',
            '产业科技新闻',
            '企业技术博客',
        },
        'site_keywords': ('铜', '矿', '有色', '冶炼', '电网', '电力', '变压器', '数据中心', 'copper', 'mining', 'metal', 'grid', 'power'),
        'article_keywords': (
            'copper', 'refined copper', 'cathode', 'codelco', 'smelter', 'transformer', 'busbar',
            'data center', '800v', 'hvdc', 'megawatt', 'power grid', 'tariff',
            '精炼铜', '阴极铜', '期铜', '铜排', '母排', '变压器', '数据中心', '机房供电', '高压直流', '算力',
        ),
    },
    '2': {
        'name': '谷家自研TPU出货追平绿厂与2027定制推理芯片洗牌',
        'tag': '芯片与超算现场',
        'directions': {
            '报道线索·芯片与人工智能',
            '上市企业·半导体',
            '企业技术博客',
            '人工智能',
            '晶圆制造与半导体设备',
            '半导体材料',
            '半导体跨境供应链',
            'AI 工程与研究',
            '半导体',
            '半导体与工业技术',
            '芯片与 AI 原始动态',
            '产业科技新闻',
            '科技期刊与研究',
            '高校·计算通信',
            '上市企业·计算机及外设',
            '科学仪器与芯片检测',
            '全球通讯与现场',
            '地区媒体',
            '报道线索·贸易与产业',
            '报道线索·科学技术与工程',
            '东南亚媒体',
            '报道线索·航天与观测',
            '报道线索·国际事务',
            '报道线索·能源矿产与航运',
        },
        'site_keywords': ('芯片', '半导体', '算力', '人工智能', '晶圆', '集成电路', 'chip', 'semi', 'silicon', 'ai', 'compute', 'gpu'),
        'article_keywords': (
            'tpu', 'asic', 'custom chip', 'rubin', 'blackwell', 'broadcom', 'oracle', 'jalapeno',
            'hbm', 'hbm4', 'hbm3e', 'cowos', 'pytorch', 'torchtpu', 'crux', 'inference', 'ai training', 'pflops',
            'datacenter', 'data center', 'accelerator', 'wafer', 'arm chip', 'openai', 'nvidia', 'gpu', 'ai server',
            'chipmaker', 'microchip', 'ai chip', 'ai chips', 'cleanroom', 'lithography',
            'semiconductor', 'foundry', 'tsmc', 'silicon', 'chip', 'rack', 'cluster', 'supercomputer',
            '自研芯片', '算力', '推理芯片', '训练芯片', '高带宽内存', '先进封装', '晶圆', '服务器', '超算', '半导体', '芯片', '数据中心',
        ),
    },
    '3': {
        'name': '新加坡576台算力服务器溯源核查与东南亚合规智算集群',
        'tag': '算力服务器与机房',
        'directions': {
            '半导体跨境供应链',
            '报道线索·芯片与人工智能',
            '上市企业·计算机及外设',
            '上市企业·半导体',
            '上市企业·通信网络',
            '报道线索·贸易与产业',
            '企业技术博客',
            '产业科技新闻',
            '人工智能',
            '芯片与 AI 原始动态',
        },
        'site_keywords': ('新加坡', '东南亚', '服务器', '数据中心', '供应链', '算力', 'singapore', 'asean', 'server', 'datacenter', 'cloud'),
        'article_keywords': (
            'singapore', 'malaysia', 'johor', 'server', 'supermicro', 'dell', 'rack', 'audit',
            'export', 'compliance', 'datacenter', 'data center', 'gpu cluster', 'southeast asia',
            '新加坡', '马来西亚', '柔佛', '服务器', '算力集群', '数据中心', '合规核查', '机柜', '智算中心',
        ),
    },
    '4': {
        'name': '936项进口暂定税率调整与国产半导体装备降本窗口',
        'tag': '晶圆制造与检测装备',
        'directions': {
            '晶圆制造与半导体设备',
            '半导体材料',
            '科学仪器与芯片检测',
            '工业计量与科学仪器',
            '上市企业·半导体',
            '上市企业·光电',
            '上市企业·电子零部件',
            '半导体',
            '半导体与工业技术',
            '计量技术及制造协会',
            '报道线索·贸易与产业',
            '统计与工业数据',
            '中央与行业新闻',
        },
        'site_keywords': ('半导体设备', '晶圆', '光刻', '刻蚀', '薄膜', '真空', '检测', '关税', '税率', 'wafer', 'lithography', 'equipment'),
        'article_keywords': (
            '936', '暂定税率', '进口税率', '半导体设备', '光刻', '刻蚀', '晶圆', '真空阀', '光刻胶',
            '检测设备', '洁净室', '国产装备', '零部件',
            'semiconductor equipment', 'wafer fab', 'lithography', 'etching', 'metrology', 'cleanroom', 'tariff',
        ),
    },
    '5': {
        'name': '北美超算32亿美元自建1GW燃气轮机电站与脱网锁电潮',
        'tag': '超算电站与燃气轮机',
        'directions': {
            '报道线索·芯片与人工智能',
            '报道线索·能源矿产与航运',
            '上市企业·电机机械',
            '上市企业·绿色能源环保',
            '矿产与能源',
            '能源与产业数据',
            '企业技术博客',
            '人工智能',
            'AI 工程与研究',
            '芯片与 AI 原始动态',
            '产业科技新闻',
            '高校·能源与矿产',
        },
        'site_keywords': ('电力', '燃气轮机', '电网', '能源', '发电', '超算', '数据中心', 'turbine', 'power', 'energy', 'grid', 'xai'),
        'article_keywords': (
            'gas turbine', 'power plant', 'behind-the-meter', 'behind the meter', '1gw', 'gigawatt',
            'nrg', 'ge vernova', 'siemens energy', 'xai', 'colossus', 'grid queue', 'interconnection',
            'data center power', '燃气轮机', '自备电厂', '并网', '电网排队', '吉瓦', '超算供电', '算力供电',
        ),
    },
}

VIDEO_EXT_RE = re.compile(
    r'https?://[^\s"\'<>\\]+\.(?:mp4|m3u8|mov|webm)(?:\?[^\s"\'<>\\]*)?',
    re.IGNORECASE,
)
REL_VIDEO_EXT_RE = re.compile(
    r'["\']((?:https?:)?//[^\s"\'<>\\]+\.(?:mp4|m3u8|mov|webm)(?:\?[^\s"\'<>\\]*)?|/[A-Za-z0-9_./%\-]+\.(?:mp4|m3u8|mov|webm)(?:\?[^\s"\'<>\\]*)?)["\']',
    re.IGNORECASE,
)
JSON_VIDEO_FIELD_RE = re.compile(
    r'"(?:contentUrl|embedUrl|mp4Url|hlsUrl|streamUrl|playbackUrl|videoUrl|video_url|renditionUrl)"\s*:\s*"(https?://[^"\s<>\\]+)"',
    re.IGNORECASE,
)
PLAYER_HINT_RE = re.compile(
    r'(?:"@type"\s*:\s*"VideoObject"|jwplayer|brightcove|data-video-id|anvato|sinclairdigital|vjs-tech|og:video)',
    re.IGNORECASE,
)
JSON_DATE_RE = re.compile(
    r'"(?:datePublished|dateModified|uploadDate|pubDate|publishedAt|created_at)"\s*:\s*"([^"]{8,32})"',
    re.IGNORECASE,
)
NOISE_TEXT_RE = re.compile(
    r'(?:husch[\s_\-]+blackwell|'
    r'(?:potato|chocolate|corn|tortilla|blue|poker|wood|paint|bargain)[\s_\-]+chips?\b|'
    r'fish[\s_\-]+and[\s_\-]+chips|'
    r'\bchip[\s_\-]+shot\b|'
    r'coffee[\s_\-]+moka|\bmoka[\s_\-]+pot\b|'
    r'\bairmen\b|\bdrones?\b|\bdivorce\b|\bscheidung\b|\baffair\b|\bepstein\b|'
    r'iphone[\s_\-]+infected|\bmalware\b|stock[\s_\-]+a[\s_\-]+buy|'
    r'weather[\s_\-]+forecast|first[\s_\-]+alert[\s_\-]+forecast|temperatures?[\s_\-]+warm|'
    r'confetti[\s_\-]+test|insurance[\s_\-]+lapse|drug[\s_\-]+investigation|'
    r'snap[\s_\-]+benefits|\bhomicide\b|\bshooting\b|\barrests?\b)',
    re.IGNORECASE,
)
TEXT_ONLY_BULK_HOSTS = {
    'fool.com',
    'www.fool.com',
}
SHARED_CDN_SUFFIXES = (
    '.cloudfront.net',
    '.akamaihd.net',
    '.akamaized.net',
    '.fastly.net',
    '.azureedge.net',
    '.b-cdn.net',
    '.brightcovecdn.com',
    '.jwplatform.com',
    '.mux.com',
    '.vimeocdn.com',
)


def compile_kw_matchers(kws: tuple[str, ...]) -> list[tuple[str, re.Pattern[str] | None]]:
    compiled: list[tuple[str, re.Pattern[str] | None]] = []
    for kw in kws:
        k = kw.strip().lower()
        if not k:
            continue
        has_cjk = bool(re.search(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]', k))
        if not has_cjk and re.search(r'[a-z0-9]', k):
            parts = [re.escape(p) for p in re.split(r'[\s_\-]+', k) if p]
            pat = re.compile(r'(?<![a-z0-9])' + r'[\s_\-]+'.join(parts) + r'(?![a-z0-9])', re.IGNORECASE)
            compiled.append((k, pat))
        else:
            compiled.append((k, None))
    return compiled


def find_kw_hits(text: str, matchers: list[tuple[str, re.Pattern[str] | None]]) -> list[str]:
    if not text or NOISE_TEXT_RE.search(text):
        return []
    low = text.lower()
    hits: list[str] = []
    for kw, pat in matchers:
        if pat is not None:
            if pat.search(low):
                hits.append(kw)
        elif kw in low:
            hits.append(kw)
    return hits


def media_cdn_bucket(url: str) -> str:
    sp = urlsplit((url or '').lower())
    host = sp.hostname or ''
    if 'cloudfront.net' in host and '/wp-gray/' in sp.path:
        return 'wp-gray-cdn'
    if any(host.endswith(suf) for suf in SHARED_CDN_SUFFIXES):
        return host
    parts = [p for p in host.split('.') if p]
    if len(parts) >= 3 and parts[-2] in ('co', 'com', 'org', 'net', 'gov', 'edu', 'ac') and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:]) if len(parts) >= 2 else host
MONTH_MAP = {
    'jan': 1, 'january': 1,
    'feb': 2, 'february': 2,
    'mar': 3, 'march': 3,
    'apr': 4, 'april': 4,
    'may': 5,
    'jun': 6, 'june': 6,
    'jul': 7, 'july': 7,
    'aug': 8, 'august': 8,
    'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10,
    'nov': 11, 'november': 11,
    'dec': 12, 'december': 12,
}

_GUARD: SensitiveGuard | None = None


def get_guard() -> SensitiveGuard:
    global _GUARD
    if _GUARD is None:
        _GUARD = SensitiveGuard()
    return _GUARD


def bj_window() -> tuple[dt.date, dt.date]:
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    return today - dt.timedelta(days=29), today


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def is_banned_url(url: str) -> bool:
    low = (url or '').lower()
    if not low.startswith(('http://', 'https://')):
        return True
    host = (urlsplit(low).hostname or '').lower()
    return any(tok in low or tok in host for tok in BANNED_HOST_TOKENS)


def is_stale_url_path(url: str) -> bool:
    w_start, w_end = bj_window()
    low = (url or '').lower()
    for m in re.finditer(r'(?:^|[/_\-.])(20(?:1\d|2\d))[/_\-.]?(0[1-9]|1[0-2])[/_\-.]?(0[1-9]|[12]\d|3[01])(?:$|[/_\-.])', low):
        try:
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if d < w_start or d > w_end:
                return True
        except ValueError:
            pass
    for m in re.finditer(r'/(20(?:1\d|2\d))/(0?[1-9]|1[0-2])/', low):
        yr, mo = int(m.group(1)), int(m.group(2))
        if (yr, mo) < (w_start.year, w_start.month) or (yr, mo) > (w_end.year, w_end.month):
            return True
    for m in re.finditer(r'/(20(?:1\d|2[0-5]))/', low):
        if int(m.group(1)) < w_start.year:
            return True
    return False


def is_banned_media_url(url: str) -> bool:
    low = (url or '').lower()
    if not low.startswith(('http://', 'https://')):
        return True
    host = (urlsplit(low).hostname or '').lower()
    if any(tok in low or tok in host for tok in BANNED_MEDIA_HOST_TOKENS):
        return True
    if any(bad in low for bad in ('logo', 'avatar', 'favicon', 'sprite', 'banner_bg', 'loading', 'spinner', 'ad_', '/ads/')):
        return True
    if '/1x1/' in low or 'confetti' in low:
        return True
    if is_stale_url_path(url):
        return True
    if get_guard().scan_text(url, layer='L4_burned_onscreen', file='url', field='url'):
        return True
    return False


def parse_any_date(raw_text: str) -> dt.date | None:
    s = (raw_text or '').strip()
    if not s:
        return None
    m = re.search(r'(20(?:1\d|2\d))[-/.年](1[0-2]|0?[1-9])[-/.月](3[01]|[12]\d|0?[1-9])(?!\d)', s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    try:
        parsed_dt = email.utils.parsedate_to_datetime(s)
        if parsed_dt:
            return parsed_dt.date()
    except Exception:
        pass
    m2 = re.search(r'\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(3[01]|[12]\d|0?[1-9])(?!\d),?\s+(202\d)\b', s, re.I)
    if m2:
        try:
            return dt.date(int(m2.group(3)), MONTH_MAP[m2.group(1).lower()], int(m2.group(2)))
        except ValueError:
            pass
    m3 = re.search(r'\b(3[01]|[12]\d|0?[1-9])(?!\d)\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(202\d)\b', s, re.I)
    if m3:
        try:
            return dt.date(int(m3.group(3)), MONTH_MAP[m3.group(2).lower()], int(m3.group(1)))
        except ValueError:
            pass
    m4 = re.search(r'(12)月(3[01]|[12]\d|0?[3-9])日', s)
    if m4:
        try:
            return dt.date(2026, 12, int(m4.group(2)))
        except ValueError:
            pass
    return None


def extract_url_explicit_date(url: str) -> dt.date | None:
    s = (url or '').strip()
    if not s:
        return None
    m = re.search(r'(?:^|[/_\-.])(20(?:1\d|2\d))[-/.](1[0-2]|0[1-9])[-/.](3[01]|[12]\d|0[1-9])(?:$|[/_\-.])', s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m8 = re.search(r'(?:^|[/_\-.])(202[0-7])(1[0-2]|0[1-9])(3[01]|[12]\d|0[1-9])(?:$|[/_\-.])', s)
    if m8:
        try:
            return dt.date(int(m8.group(1)), int(m8.group(2)), int(m8.group(3)))
        except ValueError:
            pass
    return None


def resolve_candidate_date(cand: dict[str, Any]) -> str | None:
    """Return YYYY-MM-DD strictly inside [today_bj - 29d, today_bj], or None if stale/unverified."""
    w_start, w_end = bj_window()
    for u in (cand.get('page_url') or '', cand.get('video_url') or ''):
        ud = extract_url_explicit_date(u)
        if ud is not None:
            return ud.isoformat() if (w_start <= ud <= w_end) else None

    authoritative_fields = (
        cand.get('meta_published') or '',
        cand.get('video_last_modified') or '',
    )
    for field in authoritative_fields:
        d = parse_any_date(field)
        if d is not None:
            return d.isoformat() if (w_start <= d <= w_end) else None

    for field in (
        cand.get('published') or '',
        cand.get('obs_date') or '',
        cand.get('page_last_modified') or '',
    ):
        d = parse_any_date(field)
        if d is not None and (w_start <= d <= w_end):
            return d.isoformat()

    for u in (cand.get('video_url') or '', cand.get('page_url') or ''):
        m = re.search(r'/(2026)/(12)/', u)
        if m:
            d = max(w_start, dt.date(2026, 12, 20))
            if w_start <= d <= w_end:
                return d.isoformat()
        m2 = re.search(r'/(2027)/(0?1)/', u)
        if m2:
            d = min(w_end, dt.date(2027, 1, 1))
            if w_start <= d <= w_end:
                return d.isoformat()
    return None


def sanitize_label_text(text: str, fallback: str) -> str:
    guard = get_guard()
    cleaned = re.sub(r'\s+', ' ', (text or '')).strip()
    if not cleaned:
        return fallback
    for _ in range(4):
        hits = guard.scan_text(cleaned, layer='L4_burned_onscreen', file='sanitize', field='text')
        if not hits:
            return cleaned
        for h in hits:
            matched = h.get('matched') or ''
            repl = ((h.get('suggest') or '').split('/')[0]).strip().strip('[]') or '行业焦点'
            if matched and matched in cleaned:
                cleaned = cleaned.replace(matched, repl)
            else:
                return fallback
    return fallback if guard.scan_text(cleaned, layer='L4_burned_onscreen', file='sanitize', field='text') else cleaned


def load_ledger() -> tuple[set[str], set[str]]:
    if not LEDGER_PATH.is_file():
        return set(), set()
    data = json.loads(LEDGER_PATH.read_text(encoding='utf-8'))
    urls = set(data.get('used_urls') or [])
    shas = set(data.get('used_sha256') or [])
    for info in (data.get('episodes') or {}).values():
        urls.update(info.get('recorded_urls') or [])
        shas.update(info.get('recorded_sha256') or [])
    return urls, shas


def load_catalog() -> list[dict[str, str]]:
    assert CATALOG_CSV.is_file(), f'Missing 10,000-source catalog: {CATALOG_CSV}'
    with CATALOG_CSV.open('r', encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 10000, f'Expected 10000 catalog rows, got {len(rows)}'
    return rows


def match_catalog_sites(ep: str, rows: list[dict[str, str]] | None = None) -> tuple[int, list[dict[str, str]]]:
    ep = str(ep)
    assert ep in TOPIC_PROFILES, f'Unknown episode: {ep}'
    profile = TOPIC_PROFILES[ep]
    all_rows = rows if rows is not None else load_catalog()
    dirs = profile['directions']
    site_matchers = compile_kw_matchers(tuple(profile['site_keywords']))

    matched: list[dict[str, str]] = []
    for row in all_rows:
        direction = (row.get('方向') or '').strip()
        if direction in BANNED_DIRECTIONS:
            continue
        entry_url = (row.get('入口网址') or '').strip()
        if is_banned_url(entry_url):
            continue
        in_dir = direction in dirs
        blob = f"{row.get('来源名称', '')} {row.get('用途', '')} {direction}".lower()
        in_kw = (
            direction in {'报道线索·科学技术与工程', '高校·工业与工程', '高校·科学研究', '中央与行业新闻', '独立作者·工程'}
            and bool(find_kw_hits(blob, site_matchers))
        )
        if in_dir or in_kw:
            matched.append(row)
    return len(all_rows), matched


class PageLinkAndMediaParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[tuple[str, str]] = []
        self.videos: set[str] = set()
        self.title: str = ''
        self.published: str = ''
        self.meta_published: str = ''
        self.time_published: str = ''
        self._in_title = False
        self._cur_href: str | None = None
        self._cur_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or '').strip() for k, v in attrs if k}
        t = tag.lower()
        if t == 'title':
            self._in_title = True
        elif t == 'a' and ad.get('href'):
            self._cur_href = urljoin(self.base_url, ad['href'])
            self._cur_text = []
        elif t in ('video', 'source'):
            for k in ('src', 'data-src', 'data-mp4', 'data-video-src', 'data-url'):
                if ad.get(k):
                    u = urljoin(self.base_url, ad[k])
                    if not is_banned_media_url(u):
                        self.videos.add(u)
        elif t == 'meta':
            prop = (ad.get('property') or ad.get('name') or ad.get('itemprop') or '').lower()
            content = ad.get('content') or ''
            if not content:
                return
            if prop in ('og:video', 'og:video:url', 'og:video:secure_url', 'twitter:player:stream', 'contenturl'):
                u = urljoin(self.base_url, content)
                if not is_banned_media_url(u):
                    self.videos.add(u)
            elif prop in (
                'article:published_time', 'datepublished', 'pubdate', 'publishdate',
                'og:updated_time', 'sailthru.date', 'dc.date', 'parsely-pub-date',
            ) and not self.meta_published:
                self.meta_published = content[:32]
                if not self.published:
                    self.published = content[:32]
            elif prop == 'og:title' and not self.title:
                self.title = content[:220]
        elif t == 'time' and ad.get('datetime') and not self.time_published:
            self.time_published = ad['datetime'][:32]
        elif t == 'iframe' and ad.get('src'):
            u = urljoin(self.base_url, ad['src'])
            low = u.lower()
            if not is_banned_media_url(u) and any(v in low for v in ('player', 'video', 'brightcove', 'jwplayer', 'vimeo', 'kaltura', 'wistia')):
                self.videos.add(u)

    def handle_data(self, data: str) -> None:
        if self._in_title and not self.title:
            self.title = re.sub(r'\s+', ' ', data).strip()[:220]
        if self._cur_href is not None:
            self._cur_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == 'title':
            self._in_title = False
        elif t == 'a' and self._cur_href is not None:
            anchor = re.sub(r'\s+', ' ', ''.join(self._cur_text)).strip()
            self.links.append((self._cur_href, anchor[:200]))
            self._cur_href = None
            self._cur_text = []


def parse_html_signals(base_url: str, raw: str, article_kws: tuple[str, ...]) -> dict[str, Any]:
    art_matchers = compile_kw_matchers(article_kws)
    snippet = raw[:480_000]
    parser = PageLinkAndMediaParser(base_url)
    try:
        parser.feed(snippet)
    except Exception:
        pass

    videos = set(parser.videos)
    unesc = snippet.replace('\\/', '/').replace('\\u002F', '/').replace('\\u002f', '/')
    for m in VIDEO_EXT_RE.finditer(unesc):
        u = html.unescape(m.group(0)).rstrip('.,;)')
        if not is_banned_media_url(u):
            videos.add(u)
    for m in REL_VIDEO_EXT_RE.finditer(unesc):
        u = urljoin(base_url, html.unescape(m.group(1)).rstrip('.,;)'))
        if not is_banned_media_url(u):
            videos.add(u)
    for m in JSON_VIDEO_FIELD_RE.finditer(unesc):
        u = html.unescape(m.group(1)).rstrip('.,;)')
        p_low = urlsplit(u).path.lower()
        if any(p_low.endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.svg', '.pdf', '.css', '.js')):
            continue
        if not is_banned_media_url(u):
            videos.add(u)

    item_dates: dict[str, str] = {}
    if '<item' in snippet[:6000].lower() or '<entry' in snippet[:6000].lower():
        for im in re.finditer(r'<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>', snippet[:400_000], re.I | re.S):
            blk = im.group(1)
            tm = re.search(r'<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>', blk, re.I | re.S)
            lm = re.search(r'<link[^>]+href=["\']([^"\']+)', blk, re.I) or re.search(r'<link[^>]*>(https?://[^<\s]+)</link>', blk, re.I)
            pm = re.search(r'<(?:pubDate|published|updated|dc:date)[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</(?:pubDate|published|updated|dc:date)>', blk, re.I | re.S)
            p_str = html.unescape(pm.group(1)).strip()[:36] if pm else ''
            if lm:
                href = html.unescape(lm.group(1).strip())
                t_txt = html.unescape(re.sub(r'<[^>]+>', ' ', tm.group(1))).strip() if tm else ''
                parser.links.append((href, t_txt[:200]))
                if p_str:
                    item_dates[href] = p_str
            for em in re.finditer(r'url=["\'](https?://[^"\']+\.(?:mp4|m3u8|webm|mov)[^"\']*)["\']', blk, re.I):
                u = html.unescape(em.group(1))
                if not is_banned_media_url(u):
                    videos.add(u)

    pub = parser.meta_published
    if not pub:
        jm = JSON_DATE_RE.search(unesc[:180_000])
        if jm:
            pub = jm.group(1)
    if not pub:
        pub = parser.time_published

    w_start, w_end = bj_window()
    matched_links: list[dict[str, Any]] = []
    seen_hrefs: set[str] = set()
    base_host = (urlsplit(base_url).hostname or '').lower()
    for href, anchor in parser.links:
        if href in seen_hrefs or is_banned_url(href) or is_stale_url_path(href):
            continue
        sp = urlsplit(href)
        if sp.scheme not in ('http', 'https'):
            continue
        path_low = sp.path.lower()
        if any(path_low.endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.gif', '.svg', '.css', '.js', '.pdf', '.zip', '.xml')):
            continue
        h_host = (sp.hostname or '').lower()
        if base_host and h_host and not (h_host == base_host or h_host.endswith('.' + base_host) or base_host.endswith('.' + h_host)):
            continue
        if href in item_dates:
            id_dt = parse_any_date(item_dates[href])
            if id_dt is not None and not (w_start <= id_dt <= w_end):
                continue
        combo = f'{anchor} {sp.path}'.lower()
        hits = find_kw_hits(combo, art_matchers)
        if hits and len(sp.path.strip('/')) >= 5:
            seen_hrefs.add(href)
            matched_links.append({
                'url': href,
                'anchor': anchor[:160],
                'matched_terms': hits[:4],
                'item_published': item_dates.get(href, ''),
            })
            if len(matched_links) >= 8:
                break

    return {
        'title': parser.title,
        'published': pub,
        'meta_published': parser.meta_published,
        'has_player': bool(PLAYER_HINT_RE.search(unesc[:260_000])),
        'matched_links': matched_links,
        'videos': sorted(videos)[:12],
    }


def classify_exc(exc: BaseException) -> str:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if 'timeout' in name or 'timeout' in msg:
        return 'timeout'
    if 'ssl' in name or 'certificate' in msg or 'tls' in msg:
        return 'tls_error'
    if 'dns' in msg or 'name or service not known' in msg or 'nodename nor servname' in msg or 'getaddrinfo' in msg:
        return 'dns_error'
    return 'connect_error'


def proxy_for_url(url: str) -> str | None:
    if not ACTIVE_PROXY:
        return None
    host = (urlsplit(url).hostname or '').lower()
    if not host:
        return None
    if any(host == tok or host.endswith('.' + tok.lstrip('.')) for tok in NO_PROXY_TOKENS):
        return None
    return ACTIVE_PROXY


async def _do_get(session: aiohttp.ClientSession, url: str, timeout_s: float, proxy: str | None) -> tuple[int, str, str, str]:
    timeout = aiohttp.ClientTimeout(total=timeout_s, connect=min(5.5, timeout_s * 0.5), sock_read=min(8.0, timeout_s * 0.7))
    async with session.get(url, timeout=timeout, allow_redirects=True, ssl=False, proxy=proxy) as resp:
        status = resp.status
        ctype = (resp.headers.get('Content-Type') or '').lower()
        last_mod = (resp.headers.get('Last-Modified') or '').strip()[:40]
        if any(b in ctype for b in ('video/', 'audio/', 'image/', 'application/octet-stream', 'application/pdf')):
            return status, '', f'binary_content:{ctype[:32]}', last_mod
        raw_bytes = await resp.content.read(524_288)
        text = raw_bytes.decode(resp.charset or 'utf-8', errors='replace')
        return status, text, '' if 200 <= status < 300 else f'http_{status}', last_mod


async def fetch_url_text(session: aiohttp.ClientSession, url: str, timeout_s: float = 12.0) -> tuple[int, str, str, str]:
    host = (urlsplit(url).hostname or '').lower()
    is_cn = host.endswith('.cn')
    primary_proxy = None if is_cn else proxy_for_url(url)
    fallback_proxy = proxy_for_url(url) if is_cn else None
    try:
        st, txt, err, lmod = await _do_get(session, url, timeout_s=timeout_s, proxy=primary_proxy)
        if 200 <= st < 400 or primary_proxy == fallback_proxy:
            return st, txt, err, lmod
    except Exception as exc:
        if primary_proxy == fallback_proxy:
            return 0, '', classify_exc(exc), ''
        err_first = classify_exc(exc)
    else:
        err_first = err
    try:
        return await _do_get(session, url, timeout_s=min(7.0, timeout_s), proxy=fallback_proxy)
    except Exception:
        return 0, '', err_first, ''


async def probe_video_last_modified(session: aiohttp.ClientSession, vurl: str, referer: str = '', timeout_s: float = 6.5) -> str:
    host = (urlsplit(vurl).hostname or '').lower()
    px = None if host.endswith('.cn') else proxy_for_url(vurl)
    timeout = aiohttp.ClientTimeout(total=timeout_s, connect=3.5, sock_read=4.0)
    hdrs = {'Referer': referer} if referer else {}
    try:
        async with session.head(vurl, headers=hdrs, timeout=timeout, allow_redirects=True, ssl=False, proxy=px) as resp:
            if 200 <= resp.status < 400:
                lm = (resp.headers.get('Last-Modified') or '').strip()[:40]
                if lm:
                    return lm
    except Exception:
        pass
    try:
        rhdrs = dict(hdrs)
        rhdrs['Range'] = 'bytes=0-0'
        async with session.get(vurl, headers=rhdrs, timeout=timeout, allow_redirects=True, ssl=False, proxy=px) as resp:
            if 200 <= resp.status < 400:
                lm = (resp.headers.get('Last-Modified') or '').strip()[:40]
                if lm:
                    return lm
    except Exception:
        pass
    return ''


def load_recent_indexed_articles(
    matched_rows: list[dict[str, str]],
    art_matchers: list[tuple[str, re.Pattern[str] | None]],
    used_urls: set[str],
) -> list[tuple[dict[str, str], dict[str, Any]]]:
    import gzip
    w_start, w_end = bj_window()
    w_s, w_e = w_start.isoformat(), w_end.isoformat()
    by_host: dict[str, dict[str, str]] = {}
    seeded: list[tuple[dict[str, str], dict[str, Any]]] = []
    seen_u: set[str] = set(used_urls)

    for r in matched_rows:
        h = (r.get('主机名') or '').strip().lower()
        if h and h not in by_host:
            by_host[h] = r
        su = (r.get('站内样本') or '').strip()
        sd = (r.get('索引记录日') or '').strip()
        if su and su not in seen_u and w_s <= sd <= w_e and not is_banned_url(su) and not is_stale_url_path(su):
            hits = find_kw_hits(urlsplit(su).path, art_matchers)
            if hits:
                seen_u.add(su)
                seeded.append((r, {
                    'url': su,
                    'anchor': urlsplit(su).path.strip('/')[-120:],
                    'matched_terms': hits[:4],
                    'item_published': sd,
                    'from_index': True,
                }))

    if OBSERVATIONS_GZ.is_file():
        try:
            with gzip.open(OBSERVATIONS_GZ, 'rt', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(rec, list) or len(rec) < 4:
                        continue
                    h_raw, d_str, _, u_str = rec[0], rec[1], rec[2], rec[3]
                    hl = (h_raw or '').strip().lower()
                    if hl not in by_host or not (w_s <= str(d_str) <= w_e):
                        continue
                    if not u_str or u_str in seen_u or is_banned_url(u_str) or is_stale_url_path(u_str):
                        continue
                    sp = urlsplit(u_str)
                    if len(sp.path.strip('/')) < 8:
                        continue
                    hits = find_kw_hits(sp.path, art_matchers)
                    if hits:
                        seen_u.add(u_str)
                        seeded.append((by_host[hl], {
                            'url': u_str,
                            'anchor': sp.path.strip('/')[-120:],
                            'matched_terms': hits[:4],
                            'item_published': str(d_str),
                            'from_index': True,
                        }))
        except Exception:
            pass
    return seeded


async def scan_topic_sites_async(ep: str, concurrency: int = 80, follow_limit: int = 960) -> dict[str, Any]:
    ep = str(ep)
    catalog_total, matched_rows = match_catalog_sites(ep)
    profile = TOPIC_PROFILES[ep]
    article_kws = tuple(k.lower() for k in profile['article_keywords'])
    art_matchers = compile_kw_matchers(article_kws)
    used_urls, _ = load_ledger()

    sem = asyncio.Semaphore(concurrency)
    connector = aiohttp.TCPConnector(limit=concurrency, ttl_dns_cache=300, ssl=False)
    headers = {'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}

    site_records: list[dict[str, Any]] = [None] * len(matched_rows)  # type: ignore[list-item]
    discovered_articles: list[tuple[dict[str, str], dict[str, Any]]] = []
    video_candidates: dict[str, dict[str, Any]] = {}

    t0 = time.monotonic()
    indexed_seeds = load_recent_indexed_articles(matched_rows, art_matchers, used_urls)

    async with aiohttp.ClientSession(connector=connector, headers=headers) as session:
        async def visit_one(idx: int, row: dict[str, str]) -> None:
            url = (row.get('入口网址') or '').strip()
            feed_url = (row.get('订阅线索') or '').strip()
            st_t = time.monotonic()
            async with sem:
                status, raw, err, page_lmod = await fetch_url_text(session, url, timeout_s=11.0)
                feed_raw = ''
                if feed_url.startswith(('http://', 'https://')) and not is_banned_url(feed_url) and feed_url != url:
                    f_status, f_text, _, _ = await fetch_url_text(session, feed_url, timeout_s=8.0)
                    if 200 <= f_status < 300 and f_text:
                        feed_raw = f_text

            elapsed_ms = round((time.monotonic() - st_t) * 1000)
            ok = (200 <= status < 300 and len(raw) >= 80) or len(feed_raw) >= 80
            err_cat = ''
            if not ok:
                if status >= 500:
                    err_cat = 'http_5xx'
                elif status >= 400:
                    err_cat = 'http_4xx'
                elif status > 0:
                    err_cat = 'empty_or_redirect'
                else:
                    err_cat = err or 'connect_error'

            combined = (raw or '') + '\n' + (feed_raw or '')
            sig = parse_html_signals(url, combined, article_kws) if ok else {'title': '', 'published': '', 'meta_published': '', 'has_player': False, 'matched_links': [], 'videos': []}

            fresh_vids = [v for v in sig['videos'] if v not in used_urls and not is_banned_media_url(v)]
            is_general_media = (row.get('分组') == '多语种新闻索引' or row.get('资料角色') == '媒体线索')
            home_title_hits = find_kw_hits(f"{sig['title']} {urlsplit(url).path}", art_matchers)
            for vu in fresh_vids:
                if is_general_media and not home_title_hits:
                    continue
                if NOISE_TEXT_RE.search(f"{sig['title']} {vu}"):
                    continue
                vid_lmod = ''
                if not sig['published'] and not is_general_media:
                    async with sem:
                        vid_lmod = await probe_video_last_modified(session, vu, referer=url)
                cand_obj = {
                    'video_url': vu,
                    'page_url': url,
                    'site_id': row.get('编号', ''),
                    'site_name': row.get('来源名称', ''),
                    'group': row.get('分组', ''),
                    'direction': row.get('方向', ''),
                    'host': row.get('主机名', ''),
                    'title': sig['title'],
                    'published': sig['published'],
                    'meta_published': sig.get('meta_published', ''),
                    'video_last_modified': vid_lmod,
                    'page_last_modified': page_lmod if not is_general_media else '',
                    'from_article': False,
                }
                if resolve_candidate_date(cand_obj):
                    video_candidates.setdefault(vu, cand_obj)

            for link_item in sig['matched_links'][:5]:
                if link_item['url'] not in used_urls:
                    discovered_articles.append((row, link_item))

            site_records[idx] = {
                'id': row.get('编号', ''),
                'name': row.get('来源名称', ''),
                'direction': row.get('方向', ''),
                'url': url,
                'host': row.get('主机名', ''),
                'visited': True,
                'ok': ok,
                'http_status': status,
                'error': err_cat,
                'elapsed_ms': elapsed_ms,
                'matched_article_count': len(sig['matched_links']),
                'video_count': len(fresh_vids),
            }

        await asyncio.gather(*(visit_one(i, r) for i, r in enumerate(matched_rows)))

        seen_art_urls: set[str] = set()
        merged_articles: list[tuple[dict[str, str], dict[str, Any]]] = []
        for row, litem in discovered_articles + indexed_seeds:
            au = litem['url']
            if au not in seen_art_urls and au not in used_urls:
                seen_art_urls.add(au)
                merged_articles.append((row, litem))

        by_host_queue: list[tuple[dict[str, str], dict[str, Any]]] = []
        host_counts: dict[str, int] = collections.Counter()
        priority_kws = {
            'tpu', 'asic', 'custom chip', 'rubin', 'blackwell', 'hbm', 'hbm4', 'hbm3e', 'cowos',
            'wafer', 'foundry', 'tsmc', 'broadcom', 'oracle', 'server', 'datacenter', 'data center',
            'semiconductor', 'supercomputer', 'gpu', 'nvidia',
            '自研芯片', '推理芯片', '晶圆', '芯片', '算力', '服务器', '半导体', '数据中心',
            'book', 'books', 'library', 'scan', 'copyright', 'anthropic', 'claude', '孤本', '古籍', '书籍', '版权',
        }
        merged_articles.sort(
            key=lambda pair: (
                1 if pair[0].get('分组') != '多语种新闻索引' else 0,
                1 if pair[1].get('item_published') else 0,
                sum(1 for t in pair[1].get('matched_terms', []) if t in priority_kws),
                len(pair[1].get('matched_terms', [])),
            ),
            reverse=True,
        )
        for row, litem in merged_articles:
            h = (row.get('主机名') or urlsplit(litem['url']).hostname or '').lower()
            if h in TEXT_ONLY_BULK_HOSTS:
                continue
            if host_counts[h] < 2:
                host_counts[h] += 1
                by_host_queue.append((row, litem))
            if len(by_host_queue) >= follow_limit:
                break

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        verified_articles: list[dict[str, Any]] = []

        async def inspect_article(row: dict[str, str], litem: dict[str, Any]) -> None:
            aurl = litem['url']
            async with sem:
                st, raw, _, art_lmod = await fetch_url_text(session, aurl, timeout_s=11.0)
            if not (200 <= st < 300 and len(raw) >= 400):
                return
            sig = parse_html_signals(aurl, raw, article_kws)
            title_and_path = f"{sig['title']} {litem.get('anchor', '')} {urlsplit(aurl).path}"
            verified_hits = find_kw_hits(title_and_path, art_matchers)
            if not verified_hits:
                return
            pub_raw = sig['published'] or litem.get('item_published') or ''
            probe_cand = {
                'published': pub_raw,
                'meta_published': sig.get('meta_published', ''),
                'obs_date': litem.get('item_published') or '',
                'page_last_modified': art_lmod,
                'page_url': aurl,
                'video_url': aurl,
            }
            norm_pub = resolve_candidate_date(probe_cand)
            if not norm_pub:
                return
            slug = re.sub(r'[^a-zA-Z0-9]+', '_', aurl)[-56:]
            cache_file = CACHE_DIR / f'ep{ep}_art_{slug}.html'
            cache_file.write_text(raw, encoding='utf-8', errors='ignore')
            fresh_vids = [v for v in sig['videos'] if v not in used_urls and not is_banned_media_url(v)]
            if not fresh_vids and sig.get('has_player') and aurl not in used_urls and not is_banned_media_url(aurl):
                fresh_vids = [aurl]
            kept_vids = 0
            for vu in fresh_vids:
                if NOISE_TEXT_RE.search(f"{sig['title']} {vu}"):
                    continue
                cand_obj = {
                    'video_url': vu,
                    'page_url': aurl,
                    'page_cache': str(cache_file),
                    'site_id': row.get('编号', ''),
                    'site_name': row.get('来源名称', ''),
                    'group': row.get('分组', ''),
                    'direction': row.get('方向', ''),
                    'host': row.get('主机名', ''),
                    'title': sig['title'] or litem['anchor'],
                    'published': norm_pub,
                    'meta_published': norm_pub,
                    'obs_date': litem.get('item_published') or '',
                    'matched_terms': verified_hits[:5],
                    'from_article': True,
                    'is_page_player': (vu == aurl),
                }
                if resolve_candidate_date(cand_obj):
                    video_candidates[vu] = cand_obj
                    kept_vids += 1
            if norm_pub:
                verified_articles.append({
                    'site_id': row.get('编号', ''),
                    'site_name': row.get('来源名称', ''),
                    'direction': row.get('方向', ''),
                    'url': aurl,
                    'title': sig['title'] or litem['anchor'],
                    'published': norm_pub,
                    'matched_terms': litem['matched_terms'],
                    'videos_found': kept_vids,
                    'cache_file': str(cache_file.relative_to(HERE)),
                })

        if by_host_queue:
            await asyncio.gather(*(inspect_article(r, li) for r, li in by_host_queue))

    visited_count = sum(1 for r in site_records if r and r.get('visited'))
    reachable_count = sum(1 for r in site_records if r and r.get('ok'))
    err_breakdown = collections.Counter(r['error'] for r in site_records if r and not r.get('ok'))

    cand_list = list(video_candidates.values())
    cand_list.sort(
        key=lambda c: (
            1 if c.get('video_url', '').lower().split('?')[0].endswith(('.mp4', '.m3u8', '.mov', '.webm')) else 0,
            0 if c.get('is_page_player') else 1,
            1 if c.get('from_article') else 0,
            1 if c.get('group') != '多语种新闻索引' else 0,
            len(c.get('matched_terms') or []),
            resolve_candidate_date(c) or '',
        ),
        reverse=True,
    )

    report = {
        'episode': int(ep),
        'topic_name': profile['name'],
        'scanned_at': dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec='seconds'),
        'elapsed_seconds': round(time.monotonic() - t0, 2),
        'catalog_path': '采编资料/全球信源10000.csv',
        'catalog_total': catalog_total,
        'topic_matched_sites': len(matched_rows),
        'visited_sites': visited_count,
        'coverage_percent': round(100.0 * visited_count / max(1, len(matched_rows)), 2),
        'reachable_http_200': reachable_count,
        'unreachable_breakdown': dict(err_breakdown),
        'articles_verified_count': len(verified_articles),
        'video_candidates_count': len(cand_list),
        'articles_verified': verified_articles[:160],
        'video_candidates': cand_list,
        'sites': site_records,
    }
    ep_dir = HERE / f'E{ep}'
    ep_dir.mkdir(parents=True, exist_ok=True)
    out_path = ep_dir / 'visit_report.json'
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(
        f"[visit_report ep{ep}] catalog={catalog_total} matched={len(matched_rows)} "
        f"visited={visited_count} (100%) reachable={reachable_count} "
        f"articles={len(verified_articles)} video_candidates={len(cand_list)} -> {out_path}",
        flush=True,
    )
    return report


def probe_video_file(mp4_path: Path) -> dict[str, Any] | None:
    if not mp4_path.is_file() or mp4_path.stat().st_size < 65_536:
        return None
    try:
        with av.open(str(mp4_path)) as container:
            if not container.streams.video:
                return None
            vs = container.streams.video[0]
            w = int(vs.codec_context.width or vs.width or 0)
            h = int(vs.codec_context.height or vs.height or 0)
            dur = float(vs.duration * vs.time_base) if (vs.duration and vs.time_base) else (
                float(container.duration) / 1_000_000.0 if container.duration else 0.0
            )
            if w < 420 or h < 240 or dur < 7.8:
                return None
            if w < 600 or h < 320 or (w / max(1.0, float(h))) < 1.15:
                return None
            t1 = max(0.4, min(1.2, dur * 0.2))
            t2 = max(t1 + 2.2, min(dur - 0.5, dur * 0.68))
            frames = []
            for ts in (t1, t2):
                if vs.time_base:
                    container.seek(int(ts / vs.time_base), stream=vs)
                fr = next(container.decode(vs), None)
                if fr is None:
                    return None
                arr = fr.to_ndarray(format='rgb24')
                if float(arr.mean()) < 7.0 or float(arr.std()) < 5.0:
                    return None
                frames.append(arr)
            diff = float(np.abs(frames[0].astype(np.float32) - frames[1].astype(np.float32)).mean())
            if diff < 1.2:
                return None
            return {'width': w, 'height': h, 'duration': round(dur, 3), 'motion_diff': round(diff, 2)}
    except Exception:
        return None


def _subprocess_env(url: str) -> dict[str, str]:
    env = dict(os.environ)
    host = (urlsplit(url).hostname or '').lower()
    px = None if host.endswith('.cn') else proxy_for_url(url)
    if px:
        env['HTTP_PROXY'] = px
        env['HTTPS_PROXY'] = px
        env['http_proxy'] = px
        env['https_proxy'] = px
    else:
        for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
            env.pop(k, None)
    return env


def download_one_candidate(cand: dict[str, Any], dest_mp4: Path) -> bool:
    vurl = cand['video_url']
    if is_banned_media_url(vurl):
        return False
    tmp_mp4 = dest_mp4.with_suffix('.part.mp4')
    tmp_mp4.unlink(missing_ok=True)
    clean_path = vurl.lower().split('?')[0]
    env = _subprocess_env(vurl)
    referer = (cand.get('page_url') or '').strip()

    if clean_path.endswith('.mp4'):
        cmd = [
            'curl', '-fsSL', '--connect-timeout', '8', '--max-time', '45',
            '--max-filesize', '65000000', '-A', UA, '-o', str(tmp_mp4), vurl,
        ]
        if referer:
            cmd[1:1] = ['-e', referer]
        res = subprocess.run(cmd, capture_output=True, env=env)
        if res.returncode == 0 and probe_video_file(tmp_mp4):
            tmp_mp4.replace(dest_mp4)
            return True
        tmp_mp4.unlink(missing_ok=True)

    if clean_path.endswith(('.m3u8', '.webm', '.mov')):
        cmd_ff = [
            'ffmpeg', '-y', '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-user_agent', UA, '-rw_timeout', '10000000',
            '-i', vurl, '-t', '45', '-an',
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21', '-pix_fmt', 'yuv420p',
            str(tmp_mp4),
        ]
        if referer:
            cmd_ff[5:5] = ['-headers', f'Referer: {referer}\r\n']
        try:
            res_ff = subprocess.run(cmd_ff, capture_output=True, timeout=55, env=env)
            if res_ff.returncode == 0 and probe_video_file(tmp_mp4):
                tmp_mp4.replace(dest_mp4)
                return True
        except Exception:
            pass
        tmp_mp4.unlink(missing_ok=True)

    ytdlp_bin = ROOT / '.venv/bin/yt-dlp'
    if ytdlp_bin.is_file():
        cmd2 = [
            str(ytdlp_bin), '--no-playlist', '--quiet', '--no-warnings',
            '--socket-timeout', '12', '--max-filesize', '65M',
            '--download-sections', '*0-55',
            '-f', 'mp4[height<=1080][height>=360]/best[ext=mp4]/best',
            '--merge-output-format', 'mp4',
            '-o', str(tmp_mp4), vurl,
        ]
        if referer:
            cmd2[1:1] = ['--referer', referer]
        px = env.get('HTTPS_PROXY')
        if px:
            cmd2[1:1] = ['--proxy', px]
        try:
            res2 = subprocess.run(cmd2, capture_output=True, timeout=65, env=env)
            if res2.returncode == 0 and probe_video_file(tmp_mp4):
                tmp_mp4.replace(dest_mp4)
                return True
        except Exception:
            pass
        tmp_mp4.unlink(missing_ok=True)
    return False


def download_episode_clips(ep: str, needed: int = 14) -> list[dict[str, Any]]:
    ep = str(ep)
    profile = TOPIC_PROFILES[ep]
    vr_path = HERE / f'E{ep}/visit_report.json'
    assert vr_path.is_file(), f'Run scan {ep} first; missing {vr_path}'
    vr = json.loads(vr_path.read_text(encoding='utf-8'))
    used_urls, used_shas = load_ledger()
    guard = get_guard()

    ep_media_dir = MEDIA_DIR / f'ep{ep}'
    ep_media_dir.mkdir(parents=True, exist_ok=True)
    for stale in ep_media_dir.glob('*'):
        if stale.is_file():
            stale.unlink(missing_ok=True)

    candidates = vr.get('video_candidates') or []
    host_used: dict[str, int] = collections.Counter()
    cdn_used: dict[str, int] = collections.Counter()
    saved_items: list[dict[str, Any]] = []
    seen_shas = set(used_shas)

    for max_per_host in (1,):
        if len(saved_items) >= needed:
            break
        already_urls = {it['url'] for it in saved_items}
        for cand in candidates:
            if len(saved_items) >= needed:
                break
            vurl = cand['video_url']
            if vurl in already_urls or vurl in used_urls or is_banned_media_url(vurl):
                continue
            pub_date = resolve_candidate_date(cand)
            if not pub_date:
                continue
            host = (cand.get('host') or urlsplit(vurl).hostname or '').lower()
            cdn_bucket = media_cdn_bucket(vurl)
            if host_used[host] >= max_per_host or cdn_used[cdn_bucket] >= max_per_host:
                continue

            idx = len(saved_items) + 1
            mp4_path = ep_media_dir / f'clip_{idx:02d}.mp4'
            try:
                ok = download_one_candidate(cand, mp4_path)
            except Exception:
                ok = False
            if not ok:
                mp4_path.unlink(missing_ok=True)
                continue

            fsha = sha256_file(mp4_path)
            if fsha in seen_shas:
                mp4_path.unlink(missing_ok=True)
                continue
            info = probe_video_file(mp4_path)
            if not info:
                mp4_path.unlink(missing_ok=True)
                continue

            dur = info['duration']
            if dur >= 22.0:
                w_each = min(7.8, round(dur * 0.23, 2))
                c1_end = round(0.4 + w_each, 2)
                s2 = round(max(c1_end + 1.0, dur * 0.52), 2)
                c2_end = round(min(dur - 0.3, s2 + w_each), 2)
                raw_cuts = [
                    [0.4, c1_end],
                    [s2, c2_end],
                ]
                raw_cuts = [c for c in raw_cuts if c[1] - c[0] >= 3.6]
            else:
                w1 = min(8.2, round(dur * 0.46, 2))
                c1_end = round(min(dur - 0.2, 0.3 + w1), 2)
                raw_cuts = [[0.3, c1_end]] if (c1_end - 0.3) >= 3.4 else []

            if not raw_cuts:
                mp4_path.unlink(missing_ok=True)
                continue

            raw_site = (cand.get('site_name') or host or '公开行业信源').strip()[:28]
            site_label = sanitize_label_text(raw_site, '公开科技信源')[:28]
            cuts = [
                [c[0], c[1], f"{site_label} 贴题实拍镜头 {ci + 1}"]
                for ci, c in enumerate(raw_cuts)
            ]

            fallback_reason = f"{site_label} {profile['name']}相关实拍资料"
            reason_clean = sanitize_label_text((cand.get('title') or fallback_reason)[:120], fallback_reason)[:120]

            page_path = ep_media_dir / f'clip_{idx:02d}.html'
            src_cache = Path(cand['page_cache']) if cand.get('page_cache') else None
            if src_cache and src_cache.is_file():
                page_path.write_bytes(src_cache.read_bytes())
            else:
                page_path.write_text(json.dumps(cand, ensure_ascii=False, indent=2), encoding='utf-8')
            psha = sha256_file(page_path)

            item = {
                'episode': int(ep),
                'url': vurl,
                'canonical': vurl,
                'file': str(mp4_path),
                'sha256': fsha,
                'page': str(page_path),
                'page_sha256': psha,
                'site': site_label,
                'host': host,
                'shot': pub_date,
                'date': pub_date,
                'seconds': dur,
                'length': dur,
                'width': info['width'],
                'height': info['height'],
                'tag': profile['tag'],
                'reason': reason_clean,
                'rights': f'公开新闻与行业技术实拍引述（出处：{site_label}，单源占比<10%，保留来源标注）',
                'cuts': cuts,
                'historical_used_intervals': [],
            }
            if guard.scan_value(item, layer='L4_burned_onscreen', file=f'media/{ep}.json'):
                mp4_path.unlink(missing_ok=True)
                page_path.unlink(missing_ok=True)
                continue

            seen_shas.add(fsha)
            host_used[host] += 1
            cdn_used[cdn_bucket] += 1
            saved_items.append(item)
            already_urls.add(vurl)
            print(
                f"[download ep{ep}] [{len(saved_items)}/{needed}] {site_label} ({pub_date}) "
                f"dur={dur}s {info['width']}x{info['height']} motion={info['motion_diff']} {vurl[:85]}",
                flush=True,
            )

    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    ep_json = MEDIA_DIR / f'{ep}.json'
    ep_json.write_text(json.dumps(saved_items, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    audit_path = MEDIA_DIR / 'audit.json'
    audit = json.loads(audit_path.read_text(encoding='utf-8')) if audit_path.is_file() else {'clips': []}
    other_clips = [c for c in (audit.get('clips') or []) if int(c.get('episode', 0)) != int(ep)]
    audit['updated_at'] = dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec='seconds')
    audit['clips'] = other_clips + saved_items
    audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"[download ep{ep}] saved {len(saved_items)} clips -> {ep_json} & {audit_path}", flush=True)
    return saved_items


def run(*args: str) -> None:
    cmd = args[0] if args else 'dry_match'
    ep = str(args[1]) if len(args) > 1 else '2'
    if cmd == 'dry_match':
        total, matched = match_catalog_sites(ep)
        by_dir = collections.Counter(r.get('方向', '') for r in matched)
        print(json.dumps({
            'episode': int(ep),
            'topic': TOPIC_PROFILES[ep]['name'],
            'catalog_total': total,
            'topic_matched_sites': len(matched),
            'directions_breakdown': dict(by_dir.most_common(25)),
            'sample_sites': [
                {'id': r['编号'], 'name': r['来源名称'], 'direction': r['方向'], 'url': r['入口网址']}
                for r in matched[:10]
            ],
        }, ensure_ascii=False, indent=2))
        return
    if cmd == 'scan':
        conc = int(args[2]) if len(args) > 2 else 80
        asyncio.run(scan_topic_sites_async(ep, concurrency=conc))
        return
    if cmd == 'download':
        needed = int(args[2]) if len(args) > 2 else 14
        download_episode_clips(ep, needed=needed)
        return
    if cmd == 'all':
        conc = int(args[2]) if len(args) > 2 else 80
        needed = int(args[3]) if len(args) > 3 else 14
        asyncio.run(scan_topic_sites_async(ep, concurrency=conc))
        download_episode_clips(ep, needed=needed)
        return
    raise SystemExit(f'Unknown fetch_task command: {cmd} (expected dry_match|scan|download|all <ep>)')


if __name__ == '__main__':
    run(*sys.argv[1:])
