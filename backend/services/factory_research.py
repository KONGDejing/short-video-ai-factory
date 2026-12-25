"""Bounded, first-party source collection for the AI content factory.

This module retrieves source material; it never creates or embellishes facts.
News must have a recent, valid publication date. Documentation is explicitly
marked ``evergreen`` and has no inferred publication date. No credentials or
external search account are needed.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx

from services.factory_editorial_policy import is_space_story
from services.factory_world_sources import WORLD_HOSTS

FEED_URLS = (
    "https://openai.com/news/rss.xml",
    "https://huggingface.co/blog/feed.xml",
    "https://blog.google/technology/ai/rss/",
    "https://blog.google/innovation-and-ai/models-and-research/google-deepmind/rss/",
    "https://blog.google/innovation-and-ai/models-and-research/google-labs/rss/",
    "https://blog.google/products-and-platforms/platforms/android/rss/",
    "https://nvidianews.nvidia.com/rss.xml",
    "https://blogs.nvidia.com/feed/",
    "https://aws.amazon.com/blogs/aws/feed/",
    "https://about.fb.com/news/feed/",
    "https://rss.arxiv.org/rss/cs.RO",
    "https://rss.arxiv.org/rss/cs.CL",
    "https://rss.arxiv.org/rss/cs.AI",
)
SPACE_FEED_URLS = (
    "https://www.nasa.gov/feed/",
    "https://www.nasa.gov/missions/artemis/feed/",
    "https://www.nasa.gov/centers-and-facilities/jpl/feed/",
)
WATCH_PAGES = (
    ("科技贸易：商务部政策解读与公告索引（须打开原文核对日期和适用范围）", "https://www.mofcom.gov.cn/zcjd/"),
    ("科技展会：CES官方新闻与活动索引（须区分往届和未来活动）", "https://www.ces.tech/press-releases/"),
)
VISUAL_SOURCE_URLS = (
    ("CS-Pi：机器人约束动作采样（论文作者项目演示）", "https://sumo048.github.io/CS-pi_site/"),
    ("ForPC：人形机器人推车（论文作者项目演示）", "https://roboforpc.github.io/"),
    ("Q-OIL：从人工接管学习（论文作者项目演示）", "https://weirdlabuw.github.io/qoil/"),
    ("VICTR：按任务进展检索演示（论文作者项目演示）", "https://ai4ce.github.io/VICTR/"),
    ("SplatAnything：跨场景3D重建（论文作者项目演示）", "https://zju3dv.github.io/SplatAnything/"),
    ("Google DeepMind Veo：视频生成与创作控制", "https://deepmind.google/models/veo/"),
    ("Google DeepMind Genie：可交互世界模型", "https://deepmind.google/models/genie/"),
    ("Google DeepMind Gemini Robotics：机器人理解与动作", "https://deepmind.google/models/gemini-robotics/"),
    ("Ai2 ToyBlocks：机器人仿真与真实积木操作", "https://allenai.github.io/ToyBlocks/"),
    ("Gradium Phonon：端侧语音合成演示", "https://gradium.ai/blog/release-phonon-open-weight/"),
)
EVERGREEN_URLS = (
    ("Hugging Face Transformers：Pipeline 教程", "https://huggingface.co/docs/transformers/en/pipeline_tutorial"),
    ("Google AI：提示词设计指南", "https://aistudio.google.com/docs/prompting-strategies.md"),
    ("Anthropic：提示词工程概览", "https://docs.anthropic.com/en/docs/build-with-claude/prompt-engineering/overview"),
    ("Hugging Face：聊天模板指南", "https://huggingface.co/docs/transformers/en/chat_templating"),
)
ALLOWED_HOSTS = frozenset({
    "openai.com", "www.openai.com", "developers.openai.com", "platform.openai.com",
    "huggingface.co", "blog.google", "www.blog.google", "ai.google.dev",
    "aistudio.google.com", "docs.anthropic.com", "platform.claude.com",
    "www.anthropic.com", "anthropic.com",
    "nvidianews.nvidia.com", "blogs.nvidia.com", "about.fb.com", "deepmind.google", "allenai.github.io", "gradium.ai",
    "blogs.microsoft.com", "microsoft.ai", "www.apple.com", "ir.aboutamazon.com",
    "aws.amazon.com", "www.aboutamazon.com",
    "www.amd.com", "ir.spacex.com", "www.spacex.com", "content.spacex.com", "ipo.anthropic.com", "x.com", "investor.sandisk.com", "investors.micron.com", "ir.tesla.com", "x.ai",
    "www.nasa.gov", "science.nasa.gov",
    "military.cctv.com", "military.cctv.cn", "news.cctv.com", "news.cctv.cn",
    "arxiv.org", "rss.arxiv.org", "export.arxiv.org", "www.ces.tech", "ces.tech", "www.mofcom.gov.cn",
    "feeds.bbci.co.uk", "www.bbc.co.uk", "www.bbc.com", "feeds.arstechnica.com", "arstechnica.com",
    "sumo048.github.io", "roboforpc.github.io", "ai4ce.github.io", "weirdlabuw.github.io", "zju3dv.github.io",
}) | frozenset(WORLD_HOSTS)
MAX_BYTES = 2_000_000
MAX_TEXT_CHARS = 6000
NEWS_PRIMARY_DAYS = 7
NEWS_MAX_AGE_DAYS = 14
NEWS_MANUAL_DAYS = 30
HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
USER_AGENT = "ShortVideoAIContentFactory/0.2 (official-source-research)"
HF_OFFICIAL_ORGS = frozenset({"allenai", "nvidia", "google", "microsoft", "ibm",
                             "qwen", "meta-llama", "huggingface", "deepseek-ai", "zai-org"})


def is_discovery_only(record):
    """A lead must be verified separately before it can enter the evidence pool."""
    return (bool(record.get("discovery_only") or record.get("manual_only"))
            or record.get("evidence_scope") == "feed_lead"
            or record.get("date_basis") == "feed_updated")


def is_major_event(record):
    """Prioritize an official news lead; keywords do not establish its claims."""
    if is_discovery_only(record):
        return False
    return record.get('kind') == 'news' and bool(record.get('published_at')) and bool(re.search(
        r'CEO transition|resign(?:s|ed|ation)?|reinstat(?:es?|ed|ement)|independent.*board|investigation|recall|sanctions?|'
        r'export restrictions?|acquisition|lawsuit|辞职|卸任|复职|调查|召回|制裁|收购|诉讼',
        record.get('title', ''), re.I))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _validated_url(url: str) -> str:
    """Only explicitly maintained HTTPS hosts are fetched, including redirects."""
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError("source URL is outside the official-source allowlist")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def _fetch_url(url: str) -> tuple[str, str]:
    try:
        return _fetch_on_route(url, trust_env=False)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError):
        return _fetch_on_route(url, trust_env=True)


def _fetch_on_route(url: str, *, trust_env: bool) -> tuple[str, str]:
    current = _validated_url(url)
    is_feed = urlsplit(current).path.lower().rstrip('/').endswith(
        ('.rss', '.xml', '.rdf', '.atom', '/feed', '/rss'))
    accept = ('application/rss+xml, application/atom+xml, application/xml, */*;q=0.8'
              if is_feed else 'text/markdown, text/html;q=0.9, */*;q=0.8')
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False, trust_env=trust_env,
                      headers={"User-Agent": USER_AGENT, "Accept": accept}) as client:
        for _ in range(5):
            with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("redirect has no destination")
                    current = _validated_url(urljoin(current, location))
                    continue
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_BYTES:
                        raise ValueError("source document exceeds the size limit")
                return content.decode("utf-8", errors="replace"), current
    raise ValueError("too many source redirects")


class _TextExtractor(HTMLParser):
    SKIP = frozenset({"script", "style", "nav", "footer", "header", "svg",
                      "form", "button", "noscript", "template"})
    BLOCK = frozenset({"p", "div", "section", "article", "main", "li", "br",
                       "h1", "h2", "h3", "h4", "pre", "tr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skipped = 0
        self.main_depth = 0
        self.in_title = False
        self.all_text: list[str] = []
        self.main_text: list[str] = []
        self.title_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.SKIP:
            self.skipped += 1
        if tag in {"main", "article"}:
            self.main_depth += 1
        if tag == "title":
            self.in_title = True
        if tag in self.BLOCK:
            self._append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skipped = max(0, self.skipped - 1)
        if tag in {"main", "article"}:
            self.main_depth = max(0, self.main_depth - 1)
        if tag == "title":
            self.in_title = False
        if tag in self.BLOCK:
            self._append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_text.append(data)
        self._append(data)

    def _append(self, text: str) -> None:
        if not self.skipped:
            self.all_text.append(text)
            if self.main_depth:
                self.main_text.append(text)


def _clean_text(text: str) -> str:
    text = html.unescape(text)
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    result: list[str] = []
    for line in lines:
        if line and (not result or result[-1] != line):
            result.append(line)
    return "\n".join(result).strip()


def _extract_text(document: str) -> tuple[str, str]:
    if not re.match(r"\s*<", document):
        # Some documentation endpoints return Markdown to HTTP clients.
        return _clean_text(document), ""
    parser = _TextExtractor()
    parser.feed(document)
    main = _clean_text("".join(parser.main_text))
    text = main if len(main) >= 200 else _clean_text("".join(parser.all_text))
    return text, _clean_text("".join(parser.title_text))


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _publication_age(published: datetime | None, now: datetime) -> int | None:
    if not published or published.utcoffset() is None or now.utcoffset() is None or published > now:
        return None
    zone = ZoneInfo("Asia/Shanghai")
    return (now.astimezone(zone).date() - published.astimezone(zone).date()).days


def recent_publication(published: datetime | None, now: datetime, *, days=NEWS_MAX_AGE_DAYS) -> bool:
    """Publication time only. Verify event and footage dates independently."""
    age = _publication_age(published, now)
    return type(days) is int and age is not None and 0 <= age < days <= NEWS_MANUAL_DAYS


def publication_window(published: datetime | None, now: datetime) -> int | None:
    """Inclusive Beijing calendar days: 1–7 first, 8–14 fallback, 15–30 manual."""
    age = _publication_age(published, now)
    if age is not None:
        for cutoff in (NEWS_PRIMARY_DAYS, NEWS_MAX_AGE_DAYS, NEWS_MANUAL_DAYS):
            if 0 <= age < cutoff:
                return cutoff
    return None


def manual_lead(record: dict) -> dict:
    """Retain only metadata. Older leads never supply evidence for an automatic order."""
    fields = ("id", "url", "title", "kind", "published_at", "date_basis", "watch_company",
              "publisher", "language", "region", "topic", "feed_url")
    return {**{k: record[k] for k in fields if k in record},
            "discovery_only": True, "manual_only": True}


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_feed(document: str, base_url: str, now: datetime) -> list[dict]:
    if "<!DOCTYPE" in document.upper() or "<!ENTITY" in document.upper():
        raise ValueError("DTD and entity declarations are not accepted")
    root = ElementTree.fromstring(document)
    records: list[dict] = []
    for node in root.iter():
        if _localname(node.tag) not in {"item", "entry"}:
            continue
        fields: dict[str, str] = {}
        link = ""
        for child in node:
            key = _localname(child.tag)
            fields.setdefault(key, "".join(child.itertext()).strip())
            if key == "link" and child.get("rel", "alternate") == "alternate":
                link = child.get("href") or fields[key]
        published = _parse_date(fields.get("pubdate") or fields.get("published")
                                or fields.get("date") or fields.get("updated"))
        window = publication_window(published, now)
        if not window:
            continue
        try:
            url = _validated_url(urljoin(base_url, link))
        except (ValueError, TypeError):
            continue
        if urlsplit(url).hostname == "huggingface.co":
            path = urlsplit(url).path.strip("/").split("/")
            # The public feed can also contain community posts. Retain the
            # editorial blog and explicitly maintained official organizations.
            if len(path) > 2 and path[1].lower() not in HF_OFFICIAL_ORGS:
                continue
        title = _clean_text(fields.get("title", ""))
        if not title or not link:
            continue
        excerpt, _ = _extract_text(fields.get("encoded") or fields.get("content")
                                   or fields.get("description") or fields.get("summary") or "")
        record = {"title": title, "url": url, "published_at": _iso(published),
                  "excerpt": excerpt, "kind": "paper" if urlsplit(url).hostname == "arxiv.org" else "news"}
        records.append(manual_lead(record) if window == NEWS_MANUAL_DAYS else record)
    return sorted(records, key=lambda r: r["published_at"], reverse=True)


def _load_feed(url: str, now: datetime) -> tuple[list[dict], str | None]:
    try:
        document, final_url = _fetch_url(url)
        records = _parse_feed(document, final_url, now)
        return records, None if records else f"{url}：最近 {NEWS_MANUAL_DAYS} 天没有可用的带日期条目"
    except Exception as exc:
        return [], f"{url}：采集失败（{type(exc).__name__}）"


def _load_source(record: dict) -> tuple[dict | None, str | None]:
    if is_discovery_only(record):
        return None, "该条目仅供发现选题，尚未核验原文及日期"
    try:
        document, url = _fetch_url(record["url"])
        text, page_title = _extract_text(document)
        title = record["title"] or page_title
        if len(text) < 200:
            raise ValueError("source page does not contain enough readable text")
    except Exception as exc:
        # RSS excerpts and secondary summaries are discovery metadata only.
        return None, f"{record['url']}：正文不可用（{type(exc).__name__}）"
    return {
        "id": hashlib.sha256(url.encode("utf-8")).hexdigest()[:20],
        "title": title,
        "url": url,
        "published_at": record.get("published_at"),
        "fetched_at": _iso(_utcnow()),
        "text": text[:MAX_TEXT_CHARS],
        "kind": record["kind"],
        **{key: record[key] for key in ("popularity", "evidence_scope") if key in record},
    }, None


def _load_daily_papers(now):
    """HF is a discovery/popularity source; the original abstract is evidence."""
    try:
        document, _ = _fetch_url("https://huggingface.co/api/daily_papers")
        entries = json.loads(document)
        if not isinstance(entries, list):
            raise ValueError("invalid paper feed")
        records, manual = [], []
        for entry in entries[:80]:
            paper = entry.get("paper", {})
            identifier = paper.get("id", "")
            published = _parse_date(paper.get("publishedAt"))
            window = publication_window(published, now)
            if not re.fullmatch(r"\d{4}\.\d{4,5}", identifier) or not window:
                continue
            votes = paper.get("upvotes")
            row = {"title": paper.get("title", ""), "url": "https://arxiv.org/abs/" + identifier,
                "published_at": _iso(published), "kind": "paper", "excerpt": paper.get("summary", ""),
                "evidence_scope": "论文原始摘要或所取得原文；预印本不等于同行评审，不从AI生成摘要补造实验细节",
                "popularity": {"source": "Hugging Face Daily Papers", "url": "https://huggingface.co/papers/" + identifier,
                               "upvotes": votes if type(votes) is int and votes >= 0 else None, "observed_at": _iso(now)}}
            if window == NEWS_MANUAL_DAYS:
                manual.append(manual_lead(row))
            else:
                records.append((window, -(row["popularity"]["upvotes"] or 0), row))
        records.sort(key=lambda item: item[:2])
        return [r for _, _, r in records[:6]] + manual[:6], None
    except Exception as exc:
        return [], f"AI论文发现源暂不可用（{type(exc).__name__}）；不编造热门论文"


def _load_equipment_leads(now):
    """Official dated equipment headlines are leads, never downloaded footage."""
    index = 'https://military.cctv.com/data/index.json'
    try:
        document, _ = _fetch_url(index)
        rows = json.loads(document)['rollData']
        if not isinstance(rows, list):
            raise ValueError('invalid equipment index')
        found = {}
        for row in rows[:100]:
            if not isinstance(row, dict):
                continue
            title = row.get('title', '')
            description = row.get('description', '')
            if not isinstance(title, str) or not re.search(
                r'机器人|机器狼|机器狗|无人装备|无人机|无人船|无人艇|航展|航母|舰艇|舰载机|战斗机|飞机|歼[零一二三四五六七八九十\d-]+|航空航天|防录音|反窃听|信息防护|保密设备|国防科技',
                title + ' ' + (description if isinstance(description, str) else ''),
            ):
                continue
            try:
                url = _validated_url(row.get('url', ''))
                if urlsplit(url).hostname not in {'military.cctv.com', 'military.cctv.cn', 'news.cctv.com', 'news.cctv.cn'}:
                    continue
                published = datetime.strptime(row['dateTime'], '%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Asia/Shanghai')).astimezone(timezone.utc)
            except (ValueError, TypeError, KeyError):
                continue
            window = publication_window(published, now)
            if not window:
                continue
            found[url] = {'title': title, 'url': url, 'kind': 'news', 'published_at': _iso(published),
                          'equipment_lead': True,
                          'airshow_lead': '航展' in title or '航展' in str(description),
                          'evidence_scope': '央视公开装备报道；按原文区分试验、展会演示与正式应用，尚未核验或下载对应视频'}
            if window == NEWS_MANUAL_DAYS:
                found[url] = manual_lead(found[url])
        ordered = sorted(found.values(), key=lambda row: row['published_at'], reverse=True)
        automatic = [row for row in ordered if not row.get('manual_only')]
        manual = [row for row in ordered if row.get('manual_only')]
        return automatic[:8] + manual[:8], None
    except Exception as exc:
        return [], f'央视装备与机器人新闻索引暂不可用（{type(exc).__name__}）；不虚报取得原片'


def collect_sources(limit: int = 12, *, prefer_space=False, covered_sources=(), hot_topics=()) -> dict:
    """Return official source excerpts and transparent acquisition warnings.

    Output separates ``sources``, ``manual_leads``, and ``warnings``. Source fields are
    ``id/title/url/published_at/fetched_at/text/kind``. Limit is capped at 24.
    Recent news and evergreen documents are fetched with four bounded workers.
    An empty result is a real failure and is never replaced by invented news.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 24:
        raise ValueError("limit must be an integer between 1 and 24")
    now = _utcnow()
    warnings: list[str] = []
    candidates: list[dict] = []
    feeds = FEED_URLS + SPACE_FEED_URLS if prefer_space else FEED_URLS
    with ThreadPoolExecutor(max_workers=4) as pool:
        for records, warning in pool.map(lambda url: _load_feed(url, now), feeds):
            candidates.extend(records)
            if warning:
                warnings.append(warning)
    papers, paper_warning = _load_daily_papers(now)
    if paper_warning:
        warnings.append(paper_warning)
    equipment, equipment_warning = _load_equipment_leads(now)
    candidates.extend(equipment)
    if equipment_warning:
        warnings.append(equipment_warning)

    model_pattern = re.compile(r"large language model|大语言模型|大模型|GPT[\s‐‑–-]*\d|Claude\s+(?!Code\b)(?:[A-Za-z]+\s+){0,2}\d|Gemini\s*(?:\d|Pro\b|Flash\b|Ultra\b)|Llama[\s-]*\d|DeepSeek|Qwen", re.I)
    # A bounded, first-party addition to dated OpenAI/Google/Meta RSS discovery.
    # Models/versions are discovered from links, never hard-coded as news.
    preloaded = {}
    model_index = "https://www.anthropic.com/news"
    class ModelLinks(HTMLParser):
        def __init__(self):
            super().__init__()
            self.href, self.parts, self.rows = None, [], []
            self.dates = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "a":
                self.href, self.parts = attrs.get("href"), []
            if tag == "time" and attrs.get("datetime"):
                self.dates.append(attrs["datetime"])
            if tag == "meta" and attrs.get("property", attrs.get("name")) in {"article:published_time", "datePublished"}:
                self.dates.append(attrs.get("content", ""))

        def handle_data(self, data):
            if self.href is not None:
                self.parts.append(data)

        def handle_endtag(self, tag):
            if tag == "a" and self.href is not None:
                self.rows.append((urljoin(model_index, self.href), _clean_text(" ".join(self.parts))))
                self.href = None

    try:
        document, _ = _fetch_url(model_index)
        parser = ModelLinks(); parser.feed(document)
        links = list({url: title for url, title in parser.rows if model_pattern.search(title)
            and urlsplit(url).hostname == "www.anthropic.com"
            and (urlsplit(url).path.startswith("/news/") or urlsplit(url).path.startswith("/claude-"))}.items())
        for url, title in links[:2]:
            try:
                document, final = _fetch_url(url)
                text, page_title = _extract_text(document)
                metadata = ModelLinks(); metadata.feed(document)
                date_values = re.findall(r'"datePublished"\s*:\s*"([^"\\]+)"', document) + metadata.dates
                published = next((value for raw in date_values if (value := _parse_date(raw))), None)
                if published is None:
                    match = re.search(r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}", text[:1600])
                    if match:
                        published = datetime.strptime(match[0], "%B %d, %Y").replace(tzinfo=timezone.utc)
                if not recent_publication(published, now, days=NEWS_MANUAL_DAYS) or len(text) < 200:
                    warnings.append(f"{url}：未取得近期明确日期和足够正文，不当作新模型公告")
                    continue
                record = {"id": hashlib.sha256(final.encode()).hexdigest()[:20], "url": final,
                    "title": page_title or title, "published_at": _iso(published), "fetched_at": _iso(now),
                    "text": text[:MAX_TEXT_CHARS], "excerpt": text[:MAX_TEXT_CHARS], "kind": "news",
                    "evidence_scope": "模型发布方原始公告；能力、评测与限制仅按正文，不视为独立实测"}
                preloaded[final] = record
                candidates.append(record)
            except Exception as exc:
                warnings.append(f"{url}：模型原文发现未完成（{type(exc).__name__}）")
    except Exception as exc:
        warnings.append(f"{model_index}：大模型官方索引发现未完成（{type(exc).__name__}）")

    seen: set[str] = set()
    windows = {NEWS_PRIMARY_DAYS: [], NEWS_MAX_AGE_DAYS: []}
    manual = []
    for record in sorted(candidates, key=lambda row: row.get("published_at") or "", reverse=True) + papers:
        window = publication_window(_parse_date(record.get("published_at")), now)
        if not window or record["url"] in seen:
            continue
        if hashlib.sha256(record['url'].encode()).hexdigest()[:20] in covered_sources:
            continue
        seen.add(record["url"])
        if window == NEWS_MANUAL_DAYS:
            manual.append(manual_lead(record))
        elif not is_discovery_only(record):
            windows[window].append(record)

    # Reserve most intake for dated news/papers rather than robot directories.
    # Interleave products, hardware and rotated paper projects, starting with
    # tail entries so Phonon/ToyBlocks are no longer silently starved.
    evergreen_slots = min(len(EVERGREEN_URLS), limit // 8)
    watch_count = min(len(WATCH_PAGES), limit // 12)
    content_slots = limit - evergreen_slots - watch_count
    visual_count = min(len(VISUAL_SOURCE_URLS), max(0, content_slots - 1), max(1, limit // 3))
    project_rows = [row for row in VISUAL_SOURCE_URLS if "论文作者" in row[0]]
    hardware_rows = [row for row in VISUAL_SOURCE_URLS if row not in project_rows and "机器人" in row[0]]
    product_rows = [row for row in VISUAL_SOURCE_URLS if row not in project_rows + hardware_rows]
    if project_rows:
        offset = now.date().toordinal() % len(project_rows)
        project_rows = project_rows[offset:] + project_rows[:offset]
    pools = [list(reversed(product_rows)), list(reversed(hardware_rows)), project_rows]
    visual_rows = []
    while any(pools):
        for index in (0, 1, 2, 0):
            if pools[index]:
                visual_rows.append(pools[index].pop(0))
    discovery_slots = content_slots - visual_count

    def rank_window(rows):
        # Apply editorial priorities within one age band. Even a major event in
        # the second week cannot displace a first-week item.
        news = [r for r in rows if r["kind"] == "news"]
        news.sort(key=lambda r: (not is_major_event(r), not bool(model_pattern.search(r.get("title", "")))))
        top = [r for r in news if r.get("equipment_lead")][:3]
        if hot_topics:
            from services.factory_douyin_topics import match_topic
            matches = [(topic["rank"], r) for r in news if r not in top
                       and (topic := match_topic(hot_topics, [r.get("title")]))]
            if matches:
                top.append(min(matches, key=lambda match: match[0])[1])
        top.extend([r for r in news if r not in top and is_major_event(r)][:2])
        if prefer_space:
            space = [r for r in news if r not in top and is_space_story(r)
                     and "/image-article/" not in urlsplit(r["url"]).path]
            top.extend(sorted(space, key=lambda r: r["published_at"], reverse=True)[:2])
        return top + [r for r in news if r not in top] + [r for r in rows if r["kind"] == "paper"]

    recent = rank_window(windows[NEWS_PRIMARY_DAYS]) + rank_window(windows[NEWS_MAX_AGE_DAYS])
    selected = recent[:discovery_slots]
    selected.extend({"title": title, "url": url, "kind": "reference_index", "published_at": None,
                     "evidence_scope": "监测索引，仅用作线索；缺少原始公告或活动原文时不得据此写具体新规或当天现场"}
                    for title, url in WATCH_PAGES[:watch_count])
    selected.extend({"title": title, "url": url, "kind": "evergreen", "published_at": None}
                    for title, url in visual_rows[:visual_count])
    docs_count = min(len(EVERGREEN_URLS), limit - len(selected))
    selected.extend({"title": title, "url": url, "kind": "evergreen", "published_at": None}
                    for title, url in EVERGREEN_URLS[:docs_count])
    selected = list({record["url"]: record for record in selected}.values())
    sources: list[dict] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for source, warning in pool.map(lambda row: (preloaded[row["url"]], None) if row["url"] in preloaded else _load_source(row), selected):
            if source:
                sources.append(source)
            if warning:
                warnings.append(warning)

    # Try remaining articles in age order before undated catalogues.
    attempted = {record["url"] for record in selected}
    fallback = [record for record in recent if record["url"] not in attempted]
    fallback.extend({"title": title, "url": url, "kind": "evergreen", "published_at": None}
                    for title, url in EVERGREEN_URLS if url not in attempted)
    if fallback and len(sources) < limit:
        with ThreadPoolExecutor(max_workers=4) as pool:
            # A retry may fill the last slot with a current-week article.
            # Do not request older articles speculatively in the same batch.
            pending = fallback[:min(limit, 8)]
            while pending and len(sources) < limit:
                count = min(4, limit - len(sources))
                for source, warning in pool.map(_load_source, pending[:count]):
                    if source:
                        sources.append(source)
                    if warning:
                        warnings.append(warning)
                pending = pending[count:]
    unique: dict[str, dict] = {source["url"]: source for source in sources}
    result = list(unique.values())[:limit]
    if len(result) < limit:
        warnings.append(f"请求 {limit} 条来源，实际获取 {len(result)} 条；不补造缺失资料")
    if result and not any(source["kind"] == "news" for source in result):
        warnings.append("本次只有常青教程资料，不能据此宣称今日新闻或新品发布")
    model_sources = [s["id"] for s in result if s.get("kind") == "news" and s.get("published_at")
                     and model_pattern.search(s.get("title", ""))]
    if not model_sources:
        warnings.append("大模型每日主动检索未取得可用近期原始公告；记录缺口，不用机器人或应用题材冒充大模型进展")
    return {"sources": result, "manual_leads": manual[:limit], "warnings": warnings, "large_model_search": {
        "attempted": True, "official_feeds": list(FEED_URLS), "additional_index": model_index,
        "max_additional_articles": 2, "source_ids": model_sources, "status": "found" if model_sources else "gap"}}
