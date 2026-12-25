"""Read-only discovery from a fixed set of official press-room lists.

List dates are leads only. Never use them as proof of the underlying event,
its recording date, or rights to reuse footage. No jobs or publications here.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import re
from time import monotonic
from typing import NamedTuple
from urllib.parse import unquote, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx


class Provider(NamedTuple):
    publisher: str
    url: str
    path: str
    method: str


PROVIDERS = (
    Provider("外交部", "https://www.mfa.gov.cn/fyrbt_673021/jzhsl_673025/",
             r"/(?:web/)?fyrbt_673021/jzhsl_673025/\d{6}/t\d{8}_\d+\.shtml", "mfa"),
    Provider("商务部", "https://www.mofcom.gov.cn/xwfb/index.html",
             r"/(?:xwfb/[a-z0-9/]+|syxwfb)/art/\d{4}/art_[a-f0-9]+\.html", "after"),
    Provider("国防部", "https://www.mod.gov.cn/gfbw/qwfb/index.html",
             r"/gfbw/(?:qwfb|xwfyr)/[\w/-]*\d+\.html?", "after"),
    Provider("央视新闻", "https://news.cctv.com/",
             r"/\d{4}/\d{2}/\d{2}/ARTI[a-zA-Z0-9]+\.shtml", "path"),
    Provider("白宫公告", "https://www.whitehouse.gov/releases/",
             r"/(?:releases|briefings-statements|fact-sheets)/\d{4}/\d{2}/[\w-]+/?", "white"),
    Provider("白宫总统行动", "https://www.whitehouse.gov/presidential-actions/",
             r"/presidential-actions/\d{4}/\d{2}/[\w-]+/?", "white"),
    Provider("美国商务部工业与安全局", "https://www.bis.gov/news-updates/all-press-releases",
             r"/press-release/[\w-]+/?", "before"),
    Provider("美国众议院外委会", "https://foreignaffairs.house.gov/news/press-releases",
             r"/news/press-releases/[\w-]+/?", "after"),
    Provider("美国众议院筹款委员会", "https://waysandmeans.house.gov/category/trade/",
             r"/\d{4}/\d{2}/\d{2}/[\w-]+/?", "before"),
)
BEIJING = ZoneInfo("Asia/Shanghai")
MONTHS = {name: i for i, name in enumerate(
    "January February March April May June July August September October November December".split(), 1)}
# The BIS listing is server-rendered with a second serialized copy of its
# metadata. Keep the larger allowance specific to that fixed HTTPS host.
LIMIT = 2_000_000


class Items(HTMLParser):
    """Only pair adjacent text with anchors; never copy a date from the next article."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.skip = None
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in {"script", "style", "template", "noscript", "svg"}:
            self.skip = tag
        elif tag == "a":
            opts = dict(attrs)
            self.anchor = (opts.get("href") or "", opts.get("title") or "", [])
        elif tag == "time" and not self.anchor:
            stamp = dict(attrs).get("datetime")
            if stamp:
                self.items.append(("time", stamp))

    def handle_data(self, data):
        if self.skip:
            return
        if self.anchor:
            self.anchor[2].append(data)
        elif data.strip():
            self.items.append(("text", data.strip()))

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
        elif tag == "a" and self.anchor:
            href, label, text = self.anchor
            self.anchor = None
            title = " ".join(("".join(text).strip() or label).split())
            self.items.append(("a", title, href))
        elif not self.anchor and tag in ("li", "article", "tr"):
            self.items.append(("end", ""))


def _day(text):
    text = text.strip(" []【】()（）")
    try:
        m = re.fullmatch(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", text)
        if m:
            return date(*map(int, m.groups()))
        m = re.fullmatch(r"([A-Z][a-z]+) (\d{1,2}),? (\d{4})", text)
        if m and m[1] in MONTHS:
            return date(int(m[3]), MONTHS[m[1]], int(m[2]))
    except ValueError:
        pass
    return None


def _publication(provider, parts, items, i, now):
    method = provider.method
    if method == "mfa":
        m = re.search(r"[（(](\d{4}-\d{2}-\d{2})[）)]\s*$", items[i][1])
        listed = _day(m[1]) if m else _day((re.match(r"^\d{4}年\d+月\d+日", items[i][1]) or [""])[0])
        if listed and f"/t{listed:%Y%m%d}_" in parts.path:
            return listed
        return None
    if method == "path":
        return _day(parts.path[1:11])
    if method == "white":
        for token in items[i+1:i+6]:
            if token[0] == "end" or (token[0] == "a" and re.search(r"/\d{4}/\d{2}/", token[2])):
                break
            if token[0] == "time":
                try:
                    stamp = datetime.fromisoformat(token[1].replace("Z", "+00:00"))
                except ValueError:
                    return None
                if stamp.tzinfo and stamp > now:
                    return None
                day = stamp.date()
            else:
                day = _day(token[1]) if token[0] == "text" else None
            if day:
                return day if f"/{day:%Y/%m}/" in parts.path else None
        return None
    adj = i + (-1 if method == "before" else 1)
    if 0 <= adj < len(items) and items[adj][0] == "text":
        day = _day(items[adj][1])
        if day and re.match(r"/\d{4}/\d{2}/\d{2}/", parts.path) and _day(parts.path[1:11]) != day:
            return None
        return day
    return None


def _parse(provider, body, now):
    parser = Items()
    parser.feed(body)
    parser.close()
    today = now.astimezone(BEIJING).date()
    oldest = today - timedelta(days=13)
    host = urlsplit(provider.url).netloc
    leads = {}
    for i, token in enumerate(parser.items):
        if token[0] != "a":
            continue
        _, title, href = token
        if not 5 <= len(title) <= 460 or not href or len(href) > 1000:
            continue
        try:
            if re.search(r"[\x00-\x20\\@]", unquote(href)) or '..' in unquote(href).split('/'):
                continue
            parts = urlsplit(urljoin(provider.url, href))
        except (UnicodeError, ValueError):
            continue
        if parts.scheme != "https" or parts.netloc != host or not re.fullmatch(provider.path, parts.path):
            continue
        day = _publication(provider, parts, parser.items, i, now)
        if not day or not oldest <= day <= today:
            continue
        if provider.method == "mfa":
            title = re.sub(r"[（(]\d{4}-\d{2}-\d{2}[）)]\s*$", "", title).strip()
        url = parts._replace(query="", fragment="").geturl()
        if len(title) >= 5:
            leads.setdefault(url, dict(title=title, url=url, publisher=provider.publisher,
                                       published_at=day.isoformat(), discovery_only=True))
    return sorted(leads.values(), key=lambda x: x["published_at"], reverse=True)[:20]


def _fetch(provider):
    if provider not in PROVIDERS:
        raise ValueError("未登记的新闻目录")
    deadline = monotonic() + 14
    limit = 5_000_000 if urlsplit(provider.url).hostname == "www.bis.gov" else LIMIT
    with httpx.stream("GET", provider.url, timeout=httpx.Timeout(7.0, connect=5.0),
                      follow_redirects=False, headers={"Accept": "text/html"}) as response:
        response.raise_for_status()
        if "html" not in response.headers.get("content-type", "").lower():
            raise ValueError("非 HTML")
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > limit or monotonic() > deadline:
                raise ValueError("响应超限")
            data.extend(chunk)
    return data.decode("utf-8", "replace")


def _collect_one(provider, now):
    leads = []
    try:
        leads = _parse(provider, _fetch(provider), now)
        warning = "" if leads else "列表中未找到近14天内有明确日期的条目，需人工复核"
    except httpx.HTTPStatusError as exc:
        warning = f"HTTP {exc.response.status_code}"
    except (httpx.HTTPError, OSError, ValueError, UnicodeError, AssertionError) as exc:
        warning = type(exc).__name__
    return leads, dict(publisher=provider.publisher, url=provider.url,
                       candidate_count=len(leads), warning=warning)


def collect_firsthand(now):
    """Read fixed HTTPS listings once. The caller owns storage and cadence."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("采集时间必须包含时区")
    sources, checks = {}, []
    with ThreadPoolExecutor(max_workers=6) as executor:
        for rows, check in executor.map(lambda p: _collect_one(p, now), PROVIDERS):
            checks.append(check)
            for item in rows:
                sources.setdefault(item["url"], item)
    return {"sources": sorted(sources.values(), key=lambda x: x["published_at"], reverse=True),
            "provider_checks": checks}
