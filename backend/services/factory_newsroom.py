"""Evidence-bound handoff from 小探3 to 小影3, before narration is written."""
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo


def collect_newsroom_sources():
    """Check overseas company news; the person roster is discovery context only."""
    from services.factory_news_intake import collect_company_news
    from services.factory_editorial_policy import people_context
    result = collect_company_news()
    return {**result, 'people_watchlist': people_context(), 'downloaded_video_count': 0}


def is_newsroom_story(brief):
    track = brief.get('editor_track')
    if track in {'technology_scenes', 'paper_explainer'}:
        return False
    if track == 'people_news':
        return True
    category = str(brief.get('category', ''))
    return any(word in category for word in ('人物', '公司新闻', '热点', '争议', '言论', '人事', '贸易'))


def validate_packet(packet, sources, *, news=False, now=None):
    from services.factory_research import _parse_date, recent_publication, is_discovery_only
    zone = ZoneInfo("Asia/Shanghai")
    now = (now or datetime.now(zone)).astimezone(zone)
    by_id = {s["id"]: s for s in sources}
    facts = packet.get("facts") if isinstance(packet, dict) else None
    if not isinstance(facts, list) or not 1 <= len(facts) <= 12:
        raise ValueError("尚未交付可核验事实，不能开始热点制作")
    normalize = lambda text: re.sub(r"\s+", " ", text).strip()
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError("素材事实格式无效")
        source = by_id.get(fact.get("source_id")) if isinstance(fact.get("source_id"), str) else None
        quote = fact.get("evidence_quote")
        if (not source or is_discovery_only(source) or source.get("kind") == "reference_index"
                or not source.get("url") or not source.get("text")):
            raise ValueError("热点事实必须来自真实正文，监测索引不能当事件证据")
        if not isinstance(quote, str) or not 12 <= len(quote) <= 240 or normalize(quote) not in normalize(source["text"]):
            raise ValueError("素材证据摘录不在实际原文中")
        if not isinstance(fact.get("claim"), str) or not fact["claim"].strip():
            raise ValueError("素材交接缺少具体事实")
    for key in ("event_date", "limitations"):
        if not isinstance(packet.get(key), str) or not packet[key].strip():
            raise ValueError("素材交接必须明确事件日期和证据边界")
    requests = packet.get("visual_requests")
    if not isinstance(requests, list) or not requests or any(not isinstance(r, dict) or not isinstance(r.get("source_id"), str)
            or r["source_id"] not in by_id or not r.get("needed_picture") for r in requests):
        raise ValueError("素材交接必须列出有来源的具体画面需求")
    used = [by_id[r["source_id"]] for r in facts + requests]
    if any(is_discovery_only(s) or s.get("kind") == "reference_index" for s in used):
        raise ValueError("检索线索不能当作已核实的素材来源")
    if news or any(s.get("kind") == "news" for s in used):
        try:
            day = date.fromisoformat(packet["event_date"])
        except ValueError:
            raise ValueError("热点事件需要核实北京时间日期 YYYY-MM-DD") from None
        if day.isoformat() != packet["event_date"] or not now.date() - timedelta(days=29) <= day <= now.date():
            raise ValueError("热点事件超出最近30个自然日")
        manual = day < now.date() - timedelta(days=13)
        for source in used:
            published = _parse_date(source.get("published_at"))
            if not recent_publication(published, now, days=30):
                raise ValueError("原文发布日期不明或已超出30天")
            manual = manual or not recent_publication(published, now, days=14)
        reason = packet.get("selection_reason")
        if manual and not (isinstance(reason, str) and reason.strip()):
            raise ValueError("第15至30天的资料须注明对当前事件的补充价值")
    return packet
