"""Collect background after assignment and trace evidence through narration and editing."""
import math
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from models.factory import FactoryRun
from services import factory_research as web
from services.factory_newsroom import validate_packet


def _terms(text):
    # Anchor on named products/subjects, not generic press-release vocabulary.
    text = re.sub(r"[_|].*$", "", str(text or "").lower())
    terms = set(re.findall(r"[a-z][a-z0-9-]{2,}", text))
    terms.difference_update("the new for and with from news how now first this our its more launches unveils cctv com".split())
    for phrase in re.findall(r"[\u4e00-\u9fff]{3,}", text):
        terms.update(phrase[i:i + 3] for i in range(len(phrase) - 2))
    return terms - {"首次公", "次公开", "正式发", "式发布", "新一代", "进一步", "最新进", "新进展", "央视网", "新闻频", "闻频道"}


class _Citations(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href, self.parts = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self.href:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((self.href, "".join(self.parts).strip()))
            self.href = None


def _url(url):
    try:
        return web._validated_url(url) if isinstance(url, str) else None
    except ValueError:
        return None


def _references(source, terms):
    """One hop, starting at an assigned article. Never fetch a model-proposed URL."""
    url = _url(source.get("url"))
    if not url:
        return []
    try:
        document, base = web._fetch_url(url)
        parser = _Citations()
        parser.feed(document)
    except (httpx.HTTPError, ValueError, OSError):
        return []
    parser.links.extend((link, label) for label, link in re.findall(r"\[([^\]\n]{1,180})\]\((https?://[^ )]+)\)", document))
    result = []
    for link, label in parser.links:
        if not label or link.startswith(("#", "?")):
            continue
        try:
            target = _url(urljoin(base, link))
        except ValueError:
            continue
        if not target or target in (base, url) or urlsplit(target).path == "/":
            continue
        if re.search(r"\.(?:zip|pdf|mp4|mov|jpg|png|webp)$", urlsplit(target).path, re.I):
            continue
        score = len(terms & _terms(label + " " + urlsplit(target).path.replace("-", " ")))
        if score:
            result.append((score, target, label[:200]))
    return result


def archive_candidates(db, run):
    """Read a bounded window of earlier source material, without videos or viewer data."""
    yield from run.sources or []
    rows = (db.query(FactoryRun.sources).filter(FactoryRun.id != run.id, FactoryRun.created_at <= run.created_at)
            .order_by(FactoryRun.created_at.desc()).limit(40).yield_per(2))
    for (sources,) in rows:
        yield from sources or []


def background_sources(brief, primary, candidates, check=lambda: None):
    """Seek original linked documents and earlier coverage. Background cannot supply footage."""
    terms = _terms(brief.get("title"))
    for source in primary:
        terms.update(_terms(source.get("title")))
    seen = {s["id"] for s in primary} | set(brief.get("visual_source_ids", []))
    urls = {_url(s.get("url")) for s in primary}
    best, checked = {}, 0

    def consider(s, origin):
        nonlocal checked
        if not isinstance(s, dict) or not s.get("id") or s["id"] in seen or s.get("kind") == "reference_index":
            return
        url, body = _url(s.get("url")), s.get("text")
        if not url or url in urls or not isinstance(body, str) or len(body.strip()) < 80:
            return
        checked += 1
        score = len(terms & _terms(s.get("title")))
        if not score:
            return
        record = {k: s.get(k) for k in ("id", "title", "published_at", "fetched_at", "kind")}
        record.update(url=url, text=body[:web.MAX_TEXT_CHARS], background_only=True, origin=origin)
        best[url] = (score, record)
        seen.add(s["id"])
        urls.add(url)
        if len(best) > 4:
            del best[min(best, key=lambda k: best[k][0])]

    for candidate in candidates:
        consider(candidate, "project_sources")
    links = []
    for source in primary[:2]:
        check()
        links.extend(_references(source, terms))
    attempted = set()
    for _, url, label in sorted(links, reverse=True):
        if len(attempted) >= 3:
            break
        if url in attempted or url in urls:
            continue
        check()
        attempted.add(url)
        source, _ = web._load_source({"url": url, "title": "", "kind": "linked_article"})
        if source:
            source["title"] = source["title"] or label
            consider(source, "article_link")
    results = [s for _, s in sorted(best.values(), key=lambda pair: -pair[0])]
    return results, {"checked_texts": checked, "links_checked": len(attempted), "related_texts": len(results)}


def video_clips(sources):
    """Stable clip keys disambiguate per-page IDs. Times and hashes come from preflight."""
    clips, seen = [], set()
    for source in sources:
        if source.get("background_only") or source.get("kind") == "reference_index":
            continue
        for asset in source.get("visual_assets") or []:
            digest = asset.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) or digest in seen:
                continue
            hd = all(type(asset.get(k)) == int and asset[k] >= 1080 for k in ("width", "height"))
            for window in (asset.get("clips") or [])[:3]:
                start, end = window.get("start"), window.get("end")
                if not all(type(v) in (float, int) and math.isfinite(v) for v in (start, end)) or not 0 <= start < end:
                    continue
                clips.append({"shot_key": f"v{len(clips) + 1}", "sha256": digest, "source_id": source["id"],
                              "preview_only": bool(asset.get("preview_only") or not hd),
                              "reviewed": bool(asset.get("topic_tags")),
                              "title": str(asset.get("title") or source.get("title") or "")[:140],
                              "start": start, "end": end, "width": asset.get("width"), "height": asset.get("height"),
                              "description": str(window.get("description") or asset.get("description") or "")[:240]})
                seen.add(digest)
    return clips


def _fact_index(row, facts):
    index = row.get("fact_index") if isinstance(row, dict) else None
    if type(index) is not int or not 0 <= index < len(facts):
        raise ValueError("fact_index 必须是资料包中从0开始的有效事实下标")
    return index


def _text(row, key, minimum=1):
    value = row.get(key)
    if not isinstance(value, str) or len(value.strip()) < minimum:
        raise ValueError(f"请在 {key} 填写具体内容，至少{minimum}字")
    return value.strip()


def validate_research(packet, sources, primary_ids, clips):
    """Reconstruct the handoff from trusted sources, discarding model-supplied metadata."""
    validate_packet(packet, sources)
    by_id = {s["id"]: s for s in sources}
    available = {c["shot_key"]: c for c in clips}
    facts, quotes = [], set()
    for entry in packet["facts"]:
        source = by_id[entry["source_id"]]
        role, quote = entry.get("role"), _text(entry, "evidence_quote")
        if role not in ("history", "current") or (role == "current" and source["id"] not in primary_ids):
            raise ValueError("本期事实须引用指定的事件原文，背景资料不得当成本期新进展")
        if source["id"] not in primary_ids and not source.get("background_only"):
            raise ValueError("配图来源不能单独作为历史或事件证据")
        key = re.sub(r"\s+", "", quote)
        if key in quotes:
            raise ValueError("不同事实需要不同的原文依据")
        quotes.add(key)
        fact = {"role": role, "claim": _text(entry, "claim"), "evidence_quote": quote,
                "source_id": source["id"], "title": source.get("title"), "url": source["url"]}
        if role == "history":
            fact["when"] = _text(entry, "when", 2)
            if fact["when"] not in quote:
                raise ValueError("历史时间或阶段词必须来自该条原文摘录")
        facts.append(fact)
    roles = {f["role"] for f in facts}
    if not 2 <= len(facts) <= 8 or "current" not in roles:
        raise ValueError("请交付2至8条具体事实，至少一条说明本期新进展")
    requests = []
    for row in packet["visual_requests"]:
        index = _fact_index(row, facts)
        key = row.get("shot_key")
        shot = available.get(key) if isinstance(key, str) else None
        if key and (not shot or shot["source_id"] != row["source_id"]):
            raise ValueError("镜头编号或出处与已预检视频不符")
        if shot:
            shot = {**shot, "source_url": by_id[shot["source_id"]]["url"]}
            if shot.get("sample_times"):
                at = row.get("sample_time")
                if type(at) not in (int, float) or at not in shot["sample_times"]:
                    raise ValueError("sample_time 必须准确选用该镜头 sample_times 中实际抽取的一帧")
                shot.update(sample_time=at, observed_picture=_text(row, "observed_picture", 4))
            elif not shot.get("reviewed"):
                # Unscreened page captions alone cannot establish what happens in a scene.
                shot["preview_only"] = True
        requests.append({"fact_index": index, "source_id": row["source_id"],
                         "needed_picture": _text(row, "needed_picture"), "clip": shot})
    return {"version": 1, "facts": facts, "visual_requests": requests,
            "description": _text(packet, "description", 40), "event_date": packet["event_date"],
            **({"selection_reason": packet["selection_reason"]} if packet.get("selection_reason") else {}),
            "limitations": packet["limitations"],
            "history_gap": "" if "history" in roles else _text(packet, "history_gap", 8)}


def validate_evidence_use(content, packet):
    facts = packet["facts"]
    uses = content.get("evidence_use")
    if not isinstance(uses, list):
        raise ValueError("小文须用 evidence_use 标出资料对应的具体口播原句")
    adopted, excerpts, rows = set(), set(), []
    for use in uses:
        index = _fact_index(use, facts)
        excerpt = _text(use, "narration_exact", 6)
        if excerpt not in content["script"] or excerpt in excerpts or facts[index]["source_id"] not in content["source_ids"]:
            raise ValueError("资料引用必须对应独立的口播原句和正确的 source_ids")
        adopted.add(index)
        excerpts.add(excerpt)
        rows.append({"fact_index": index, "narration_exact": excerpt})
    if len(adopted) < 2 or {facts[i]["role"] for i in adopted} != {f["role"] for f in facts}:
        raise ValueError("口播至少采用两个事实，有可信历史节点时需讲清前史和本次变化")
    filmed = {r["fact_index"] for r in packet["visual_requests"]
              if r["clip"] and not r["clip"]["preview_only"] and facts[r["fact_index"]]["role"] == "current"}
    if filmed and not filmed.intersection(adopted):
        raise ValueError("至少采用一个小探找到对应实拍的本期事实")
    return rows


def matching_shots(content, assets, timing=None):
    """Link preflight to actual post-deduplication files, whose IDs may have changed."""
    packet = content.get("research_packet") or {}
    if packet.get("version") != 1:
        return []
    from services.factory_montage import _anchor_time
    cues = (timing or {}).get("cues") or []
    current = {a["sha256"]: a["id"] for a in assets if a.get("sha256")}
    result = []
    for row in packet["visual_requests"]:
        clip = row["clip"]
        if not clip or clip["preview_only"] or clip["sha256"] not in current:
            continue
        for use in content["evidence_use"]:
            if use["fact_index"] == row["fact_index"]:
                line = use["narration_exact"]
                result.append({**use, "asset_id": current[clip["sha256"]], "shot_key": clip["shot_key"],
                               "speech_start": _anchor_time(line, cues), "speech_end": _anchor_time(line, cues, at_end=True),
                               "start": clip["start"], "end": clip["end"], "action": row["needed_picture"],
                               "role": packet["facts"][row["fact_index"]]["role"]})
    return result


def _match_cut(shot, scenes, plan):
    start, end = shot["speech_start"], shot["speech_end"]
    if plan is None:
        for index, scene in enumerate(scenes):
            if shot["asset_id"] in scene["asset_ids"] and shot["narration_exact"] in scene["narration_exact"]:
                return {**shot, "scene_index": index}
        return None
    for cut in plan:
        index = cut["scene_index"]
        if cut["asset_id"] != shot["asset_id"] or not 0 <= index < len(scenes):
            continue
        scene = scenes[index]
        if shot["asset_id"] not in scene["asset_ids"]:
            continue
        first, last = max(cut["source_start"], shot["start"]), min(cut["source_end"], shot["end"])
        if first >= last:
            continue
        if start is None or end is None:
            if shot["narration_exact"] in scene["narration_exact"]:
                return {**shot, "scene_index": index}
            continue
        # The montage keeps source speed. Intersect the part showing this
        # action with the spoken line, even when it spans two scenes.
        offset = cut["timeline_start"] - cut["source_start"]
        a, b = max(first + offset, start), min(last + offset, end)
        if a < b:
            return {**shot, "scene_index": index, "timeline_start": round(a, 3), "timeline_end": round(b, 3)}
    return None


def trace_edit(shots, scenes, plan):
    """Check the proposed cut, not just the list of files given to the editor."""
    matched = [match for shot in shots if (match := _match_cut(shot, scenes, plan))]
    if any(s["role"] == "current" for s in shots) and not any(s["role"] == "current" for s in matched):
        raise ValueError("请把 research_shots 中至少一处本期实拍安排在对应口播原句的时间段内，保留该动作的原片时间窗")
    return matched
