"""Review events/demos against durable work history, not just today's titles."""
from datetime import datetime, timezone
import hashlib
import json
import re

from models.factory import FactoryItem, FactoryPublication, FactoryRun
from services.factory_editorial_policy import editorial_policy

VERSION = 1
INSTRUCTION = """只审核选题是否重复，不审核尚未制作的画面或脚本质量。逐条比较current与history。
同一人物/公司/领域可以继续报道，但同一事件、同一演示、同一能力介绍，换标题、换口播、换模型名或只补一句细节仍属于重复。
同领域另一件有原文支持的新事件才可以通过。用户明确禁止的选题不得改名通过。
历史摘要只用于识别旧作品，不是本期事实来源。current.sources才是本期证据。资料不足无法分辨时拒绝，不猜测。
输出JSON：{"approved":true,"same_event_or_demo":false,"closest_item_ids":["最接近的历史作品id"],"event_summary":"本期具体事件或演示","reason":"逐项说明与最接近历史作品的实质区别"}。
不要因题材广泛相同而拒绝，必须以具体事件和内容为比较单位。"""


class TopicReuse(ValueError):
    pass


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _normalize(value):
    return re.sub(r'[^\w\u4e00-\u9fff]', '', str(value).lower())


def topic_history(db, *, exclude=()):
    jobs = db.query(FactoryPublication).filter(FactoryPublication.platform.in_(['douyin', 'kuaishou'])).all()
    consumed = {j.item_id for j in jobs if j.status in {'submitted', 'queued', 'running', 'prepared'}
                or (j.result or {}).get('submission_uncertain')}
    rows = []
    for item in db.query(FactoryItem).order_by(FactoryItem.created_at, FactoryItem.id):
        if item.id in exclude or (item.id not in consumed and item.status not in {'completed', 'producing', 'reviewing'}):
            continue
        content, brief = item.content or {}, item.brief or {}
        title = content.get('title') or brief.get('title')
        if not title:
            continue
        rows.append({'item_id': item.id, 'title': title, 'hook': content.get('hook', ''),
                     'summary': (item.review or {}).get('topic_novelty', {}).get('event_summary', '')
                                or str(brief.get('angle') or content.get('script') or '')[:450],
                     'source_ids': brief.get('source_ids', [])})
    from services.factory_history_archive import merge_history
    return merge_history('topics', rows, exclude)


def snapshot(db, item):
    brief, content = item.brief or {}, item.content or {}
    run = db.get(FactoryRun, item.run_id)
    refs = set(brief.get('source_ids', []) + content.get('source_ids', []))
    sources = [s for s in (run.sources or []) if s.get('id') in refs] if run else []
    return {'title': content.get('title') or brief.get('title'), 'angle': brief.get('angle'),
            'hook': content.get('hook'), 'script': content.get('script'),
            'sources': [{k: s.get(k) for k in ('id', 'title', 'url', 'published_at')} |
                        {'excerpt': str(s.get('text') or s.get('excerpt') or '')[:2200]} for s in sources]}


def deterministic_check(current, history):
    title = _normalize(current.get('title'))
    if not title:
        raise TopicReuse('选题缺少标题，不能核对历史作品')
    for old in history:
        if title == _normalize(old['title']):
            raise TopicReuse('重复选题：已制作《' + old['title'] + '》，请换新事件，不要重做')
    # Owner-rejected topics remain blocked even when a historic item cannot be
    # located (e.g. it was manually uploaded outside this database).
    words = json.dumps({k: current.get(k) for k in ('title', 'angle', 'hook', 'script')}, ensure_ascii=False).lower()
    for rule in editorial_policy().get('historical_topic_policy', {}).get('owner_blocked_topics', []):
        groups = rule.get('required_alias_groups', [])
        if groups and all(any(alias.lower() in words for alias in group) for group in groups):
            raise TopicReuse('用户已取消的重复选题：' + rule['reason'])


def require_fresh_topic(db, item, platform=None):
    if platform:
        from services.factory_makeup import authorized_owner_crosspost, authorized_owner_compilation
        from services.factory_distribution import local_day
        from services.factory_service import get_config
        today = local_day(datetime.now(timezone.utc), get_config(db).timezone)
        if authorized_owner_crosspost(db, item, platform, today):
            return {'passed': True, 'exception': 'explicit_owner_same_work_crosspost'}
        if authorized_owner_compilation(db, item, platform, today):
            # This is explicitly a compilation, not a claim of a new event.
            # Owner-cancelled topics and all footage/media gates still apply.
            deterministic_check(snapshot(db, item), [])
            return {'passed': True, 'exception': 'explicit_owner_topic_compilation'}
    current = snapshot(db, item)
    history = topic_history(db, exclude={item.id})
    deterministic_check(current, history)
    binding = {'version': VERSION, 'current_sha256': _hash(current), 'history_sha256': _hash(history)}
    prior = (item.review or {}).get('topic_novelty', {})
    if prior.get('passed') is True and all(prior.get(k) == v for k, v in binding.items()):
        return prior
    from services.factory_llm import call_agent
    decision = call_agent(item.run_id, 'reviewer', {'task_mode': 'topic_novelty', 'current': current,
        'history': history, 'owner_blocked_topics': editorial_policy().get('historical_topic_policy', {}).get('owner_blocked_topics', [])},
        max_tokens=1400, work_kind='topic_novelty')
    known = {row['item_id'] for row in history}
    closest = decision.get('closest_item_ids')
    valid = (decision.get('approved') is True and decision.get('same_event_or_demo') is False
             and isinstance(closest, list) and (not history or bool(closest))
             and all(isinstance(i, str) and i in known for i in closest)
             and isinstance(decision.get('event_summary'), str) and len(decision['event_summary']) >= 6
             and isinstance(decision.get('reason'), str) and len(decision['reason']) >= 12)
    if not valid:
        raise TopicReuse('历史选题复核未通过：' + str(decision.get('reason') or '缺少可核验的新事件与历史差异')[:400])
    evidence = {**decision, **binding, 'passed': True, 'checked_at': datetime.now(timezone.utc).isoformat()}
    item.review = {**(item.review or {}), 'topic_novelty': evidence}
    return evidence
