"""Local discovery across the newsroom directory. Rows are leads, never evidence."""
from collections import defaultdict, deque
import csv
import gzip
import json
from datetime import datetime, timedelta
import hashlib
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


DIRECTORY = Path(__file__).resolve().parents[2] / "采编资料" / "全球信源10000.csv"
LINK_INDEX = DIRECTORY.parents[1] / ".runtime" / "news-discovery" / "observations.jsonl.gz"
BEIJING = ZoneInfo("Asia/Shanghai")
TOPICS = {
    "军事": ("防务", "国防", "军工", "军事", "海军", "战区", "军售", "军费", "军机", "军演", "军舰", "航母", "战机", "驱逐舰", "导弹", "无人机"),
    "太空": ("航天", "卫星", "空间站", "月球", "地外", "太空", "发射", "火箭", "天文", "行星", "深空", "轨道", "望远镜"),
    "人工智能": ("人工智能", "大模型", "AI", "机器人", "算力", "算法", "推理", "机器学习"),
    "芯片": ("半导体", "芯片", "晶圆", "光刻", "先进制程", "芯片设备", "GPU", "封装"),
    "经贸": ("贸易", "经贸", "海关", "关税", "出口", "制裁", "清单", "外贸", "商务部", "供应链"),
    "能源": ("能源", "稀土", "矿产", "矿业", "天然气", "石油", "核能", "储能", "锂电"),
    "海运": ("港口", "航运", "航道", "海运", "造船", "船舶", "海事"),
    "国际关系": ("中美", "外交", "听证", "议会", "国会", "双边", "国际事务", "法案", "峰会"),
    "金融": ("金融", "外汇", "储备", "黄金", "美债", "央行", "利率", "SWIFT"),
    "科学": ("气象", "预警", "地球观测", "地质", "科研", "物理", "实验室"),
}


def _matches(needle, text):
    if needle.isascii() and needle.isalnum():
        return re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", text, re.I) is not None
    return needle.casefold() in text.casefold()


def window_start(today, days):
    if days not in (7, 14, 30):
        raise ValueError("检索窗口可选 7、14 或 30 天")
    return today - timedelta(days=days - 1)


def article_links(terms, *, limit=30, now=None, index=LINK_INDEX, days=7):
    """Literal multilingual matches on URL paths. One example per host and event ID."""
    today = (now or datetime.now(BEIJING)).astimezone(BEIJING).date()
    first = window_start(today, days)
    selected, events, hosts = [], set(), set()
    needles = [s.strip().casefold().replace(" ", "-") for s in terms if s.strip()]
    if not needles or not 1 <= limit <= 500:
        raise ValueError("需要有效的文章路径关键词或数量")
    if not index.is_file():
        return dict(status="unavailable", leads=[], discovery_only=True)
    count = hits = 0
    recent, dates = 0, set()
    priority = window_start(today, 7).isoformat()
    with gzip.open(index, "rt", encoding="utf-8") as stream:
        for line in stream:
            host, observed, event, url = json.loads(line)
            if not first.isoformat() <= observed <= today.isoformat():
                continue
            count += 1
            dates.add(observed)
            path = unquote(url.partition("://")[2].partition("/")[2]).casefold()
            if not any(t in path for t in needles):
                continue
            hits += 1
            recent += observed >= priority
            if (event and event in events) or host in hosts or len(selected) >= limit:
                continue
            events.add(event)
            hosts.add(host)
            selected.append(dict(host=host, observed=observed, url=url, event_id=event))
    return dict(window=[first.isoformat(), today.isoformat()], observed_days=sorted(dates),
                scanned_urls=count, matched_paths=hits, priority_paths=recent, leads=selected, discovery_only=True,
                scope="按索引记录日和网址路径查找，首轮按主机与事件编号去重。原文、转载关系和发生日期待核。")


def shortlist(topic, *, limit=24, region="", language="", exclude=(), now=None, directory=None, days=7):
    """Rotate within equally relevant groups and interleave different kinds of sources."""
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    today = now.date()
    first = window_start(today, days)
    if not topic.strip() or not 1 <= limit <= 500:
        raise ValueError("请提供检索主题，单次返回 1 到 500 个来源")
    terms = list(dict.fromkeys(w for w in re.split(r"[\s、，,/]+", topic) if w))
    related = {w for group, words in TOPICS.items()
               if any(_matches(t, topic) for t in (group, *words)) for w in (group, *words)}
    excluded = set(exclude)
    buckets = defaultdict(list)
    visited = set()
    with Path(directory or DIRECTORY).open(encoding="utf-8-sig", newline="") as f:
        table = csv.DictReader(f)
        for row in table:
            url = row["入口网址"]
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if not host or parsed.scheme != "https" or parsed.username or parsed.password or host in visited:
                continue
            visited.add(host)
            if region not in row["地区或语区"] or language not in row["检索语言"]:
                continue
            if {host, row["编号"], url} & excluded:
                continue
            name, focus = row["来源名称"], row["方向"]
            material = " ".join((name, focus, row["用途"], host))
            direct = [w for w in terms if _matches(w, material)]
            matches = sorted(w for w in related if _matches(w, material))
            if not direct and not matches:
                continue
            via = row["资料角色"]
            if row["分组"] in {"工程师与独立作者", "作者与专业团队"}:
                via = "作者"
            score = (8 * len(direct) + 2 * any(_matches(w, focus) for w in terms)
                     + 5 * any(_matches(w, name) for w in terms) + min(len(matches), 4)
                     + (row["主页检查"] == "HTTP 200") + (row["分组"] != "多语种新闻索引"))
            tie = hashlib.sha256(f"{today}/{host}".encode()).digest()
            lead = dict(id=row["编号"], name=name, url=url, language=row["检索语言"],
                        region=row["地区或语区"], role=via, topic=focus, use=row["用途"],
                        check=row["主页检查"], matches=direct or matches, discovery_only=True,
                        query=f"site:{host} {topic} after:{first - timedelta(days=1)} before:{today + timedelta(days=1)}")
            buckets[via].append((-score, tie, lead))
    queues = [deque(sorted(rows)) for rows in buckets.values()]
    selected = []
    while len(selected) < limit and any(queues):
        for q in sorted((q for q in queues if q), key=lambda q: q[0][:2]):
            selected.append(q.popleft()[-1])
            if len(selected) == limit:
                break
    return dict(window=[first.isoformat(), today.isoformat()], topic=topic,
                scanned=len(visited), matched=sum(map(len, buckets.values())), leads=selected,
                discovery_only=True, scope="本地目录匹配。检索式仅供查找原文，须另核事件、原件和画面日期。")


# Local search only. Entries cannot extend the HTTP allowlist or create work orders.
DESK_SEARCHES = {
    "中美 航母 海军": ("aircraft-carrier", "portaaviones", "porte-avions", "авианос", "航母", "空母", "항공모함"),
    "航天 卫星 发射": ("spaceflight", "spacex", "space-station", "satélite", "卫星", "宇宙", "위성"),
    "半导体 芯片 出口": ("chip-export", "semiconductor", "chipmaker", "puces", "半导体", "半導体", "반도체"),
    "人工智能 机器人": ("robotics", "artificial-intelligence", "inteligencia-artificial", "大模型", "生成AI", "인공지능"),
    "经贸 关税 制裁": ("tariff", "sanctions", "aranceles", "export-control", "关税", "制裁", "관세"),
    "电力 能源 稀土": ("rare-earth", "critical-minerals", "energy-storage", "稀土", "レアアース", "희토류"),
    "无人机 防务 中美": ("drone", "uncrewed", "unmanned", "无人机", "無人機", "дрон", "드론"),
}


def desk_review(now=None):
    """Rotate the beat by hour, keep provenance separate from verified reports."""
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    topic = list(DESK_SEARCHES)[(now.date().toordinal() * 24 + now.hour) % len(DESK_SEARCHES)]
    result = dict(topic=topic, discovery_only=True, warnings=[])
    for key, search, term in (("directory", shortlist, topic),
                              ("article_index", article_links, DESK_SEARCHES[topic])):
        try:
            result[key] = search(term, now=now, limit=15)
            if key == "article_index" and len(result[key]["leads"]) < 3 and "scanned_urls" in result[key]:
                result[key] = search(term, now=now, limit=15, days=14)
        except (OSError, ValueError, KeyError, EOFError, csv.Error) as error:
            result[key] = dict(status="unavailable", leads=[], discovery_only=True)
            result["warnings"].append(f"{key} 读取失败 {type(error).__name__}")
    return result
