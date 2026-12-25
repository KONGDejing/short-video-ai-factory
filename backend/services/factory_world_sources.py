"""First-party world news leads. No article downloads, scheduling or publication."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
from typing import NamedTuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


class Feed(NamedTuple):
    publisher: str
    region: str
    language: str
    topic: str
    url: str


# Keep original-language feeds. A translated mirror of the same wire is not
# another independent source. Language describes the edition, not every title.
WORLD_FEEDS = (
    Feed("欧洲航天局", "欧洲", "en", "航天", "https://www.esa.int/rss/latest-news-homepage.rss"),
    Feed("日本宇宙航空研究开发机构", "日本", "ja", "航天", "https://www.jaxa.jp/rss/press_j.rdf"),
    Feed("麻省理工学院", "美国", "en", "人工智能", "https://news.mit.edu/rss/topic/artificial-intelligence2"),
    Feed("三星电子", "韩国", "ko", "科技", "https://news.samsung.com/kr/feed"),
    Feed("Arm", "英国", "en", "半导体", "https://newsroom.arm.com/feed"),
    Feed("世界贸易组织", "国际组织", "es", "跨境贸易", "https://www.wto.org/library/rss/latest_news_s.xml"),
    Feed("日本贸易振兴机构", "日本", "ja", "跨境贸易", "https://www.jetro.go.jp/rss/news.xml"),
    Feed("香港特区政府", "中国香港", "zh-Hant", "经贸科技", "https://www.info.gov.hk/gia/rss/general_zh.xml"),
    Feed("新西兰国防军", "新西兰", "en", "国防", "https://www.nzdf.mil.nz/media-centre/news/rss/"),
    Feed("洛克希德·马丁", "美国", "en", "航空军工", "https://news.lockheedmartin.com/news-releases?pagetemplate=rss"),
    Feed("英国国防部", "英国", "en", "国防", "https://www.gov.uk/government/organisations/ministry-of-defence.atom"),
    Feed("英国商业贸易部", "英国", "en", "跨境贸易", "https://www.gov.uk/government/organisations/department-for-business-and-trade.atom"),
    Feed("英国科学创新和技术部", "英国", "en", "科技", "https://www.gov.uk/government/organisations/department-for-science-innovation-and-technology.atom"),
    Feed("巴西发展工业贸易和服务部", "巴西", "pt-BR", "跨境贸易", "https://www.gov.br/mdic/pt-br/assuntos/noticias/{year}/{month}/RSS"),
)
WORLD_HOSTS = frozenset(urlsplit(feed.url).hostname for feed in WORLD_FEEDS)
_MONTHS = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho",
           "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
_HK_TOPICS = re.compile("關稅|進出口|出口|跨境|經貿|貿易|海運|貨運|港口|航運|物流|創科|人工智能|晶片|半導體|航天|航太|機械人|無人機|創新科技")


def collect_world_sources(limit=18, *, now=None, covered_sources=()):
    """Return dated RSS leads for editorial review, never verified evidence."""
    from services import factory_research as research

    if type(limit) is not int or not 1 <= limit <= 42:
        raise ValueError("limit must be an integer between 1 and 42")
    now = now or research._utcnow()
    if now.utcoffset() is None:
        raise ValueError("now requires a time zone")
    checked = research._iso(now)
    # Brazil's ministry exposes a feed per month; the parent lists folders.
    local = now.astimezone(ZoneInfo("America/Sao_Paulo"))
    feeds = [f._replace(url=f.url.format(year=local.year, month=_MONTHS[local.month-1]))
             for f in WORLD_FEEDS]
    seen = set(covered_sources)
    warnings, checks, buckets, manual_buckets = [], [], [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(lambda feed: research._load_feed(feed.url, now), feeds)
        for feed, (rows, problem) in zip(feeds, results):
            host = urlsplit(feed.url).hostname
            candidates, manual = [], []
            for row in sorted(rows, key=lambda r: r.get("published_at") or "", reverse=True):
                published = research._parse_date(row.get("published_at"))
                title = (row.get("title") or "").strip()
                window = research.publication_window(published, now)
                if not title or not window:
                    continue
                if len(manual if window == research.NEWS_MANUAL_DAYS else candidates) >= 3:
                    continue
                if host == "www.info.gov.hk" and not _HK_TOPICS.search(title):
                    continue
                try:
                    url = research._validated_url(row["url"])
                except (KeyError, ValueError, TypeError):
                    continue
                if urlsplit(url).hostname != host:
                    continue
                key = hashlib.sha256(url.encode()).hexdigest()[:20]
                if key in seen:
                    continue
                seen.add(key)
                lead = {
                    "id": key, "url": url, "title": title[:240], "kind": "news",
                    "published_at": research._iso(published), "fetched_at": checked,
                    "text": (row.get("excerpt") or "")[:research.MAX_TEXT_CHARS],
                    "publisher": feed.publisher, "language": feed.language,
                    "region": feed.region, "topic": feed.topic, "feed_url": feed.url,
                    "discovery_only": True, "evidence_scope": "feed_lead",
                    "date_basis": "feed_updated" if host == "www.gov.uk" else "feed_date",
                }
                if window == research.NEWS_MANUAL_DAYS:
                    manual.append(research.manual_lead(lead))
                else:
                    lead["window_days"] = window
                    candidates.append(lead)
                if len(candidates) == len(manual) == 3:
                    break
            buckets.append(candidates)
            manual_buckets.append(manual)
            if problem:
                warnings.append(problem)
            checks.append({**feed._asdict(), "candidate_count": len(candidates),
                           "manual_count": len(manual), "warning": problem})

    def rotate(groups):
        # Rotate publishers within each band, keeping second-week leads last.
        selected = []
        for index in range(3):
            batch = [group[index] for group in groups if index < len(group)]
            selected.extend(sorted(batch, key=lambda x: x["published_at"], reverse=True))
        selected.sort(key=lambda r: r.get("window_days", research.NEWS_MANUAL_DAYS))
        return selected[:limit]

    return {"sources": rotate(buckets), "manual_leads": rotate(manual_buckets),
            "warnings": warnings, "provider_checks": checks,
            "checked_at": checked, "discovery_only": True,
            "scope": "近七天优先，不足补至十四天。十五至三十天只供手动筛选。订阅日期可能是更新日期，须另验原文、事件及拍摄日期。"}
