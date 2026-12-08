"""Durable item ownership for the three video editors."""
from collections import Counter

from agents.registry import AGENT_MAP, EDITOR_IDS, DAILY_EDITOR_QUOTAS, DAILY_TARGET
from models.factory import FactoryEvent, FactoryItem, FactoryRun


DAILY_EDITOR_ORDER = ('producer', 'producer2', 'producer3', 'producer', 'producer2', 'producer3', 'producer')


def editor_id(item):
    value = (item.brief or {}).get("editor_id")
    # Historical work belongs to its actual original editor.
    return value if value in EDITOR_IDS else "producer"


def editor_quotas(target_count=DAILY_TARGET, production_kind='daily'):
    if production_kind == 'weekly_papers':
        raise ValueError('论文专岗与每周论文排产已停用')
    if type(target_count) is not int or not 1 <= target_count <= DAILY_TARGET:
        raise ValueError('每轮日常产量应为1–7条')
    counts = Counter(DAILY_EDITOR_ORDER[:target_count])
    return {owner: counts[owner] for owner in EDITOR_IDS}


def _validated_quotas(quotas, *, historical=False):
    limits = {'producer': 4, 'producer2': 2, 'producer3': 3} if historical else DAILY_EDITOR_QUOTAS
    if (not isinstance(quotas, dict) or set(quotas) != set(EDITOR_IDS)
            or any(type(quotas[owner]) is not int or not 0 <= quotas[owner] <= limits[owner] for owner in EDITOR_IDS)
            or not 1 <= sum(quotas.values()) <= DAILY_TARGET):
        raise ValueError('日常配额为小影最多3条、小影2最多2条、小影3最多2条，合计最多7条')
    return dict(quotas)


def candidate_editor(brief, sources):
    from services.factory_papers import is_paper_story
    from services.factory_newsroom import is_newsroom_story
    cited = [source for source in sources if source.get('id') in brief.get('source_ids', [])]
    if brief.get('editor_id') in EDITOR_IDS:
        return brief['editor_id']
    if brief.get('editor_track') == 'technology_scenes':
        return 'producer'
    if is_paper_story(brief, cited) or brief.get('editor_track') == 'paper_explainer':
        return 'producer2'
    return 'producer3' if is_newsroom_story(brief) else 'producer'


def allocate_candidate_editors(briefs, sources, quotas):
    """Share unassigned science stories without inventing genre quotas or facts."""
    counts = Counter(b.get('editor_id') for b in briefs if b.get('editor_id') in EDITOR_IDS)
    assigned = []
    for brief in briefs:
        if brief.get('editor_id') in EDITOR_IDS:
            assigned.append(dict(brief))
            continue
        preferred = candidate_editor(brief, sources)
        available = [owner for owner in DAILY_EDITOR_ORDER if counts[owner] < quotas.get(owner, 0)]
        owner = preferred if preferred in available else available[0] if available else preferred
        counts[owner] += 1
        assigned.append({**brief, 'editor_id': owner})
    return assigned


def _require_counts(counts, quotas):
    differences = [f"{AGENT_MAP[owner]['name']}需要{quotas[owner]}条、实际{counts[owner]}条"
                   for owner in EDITOR_IDS if counts[owner] != quotas[owner]]
    if differences:
        raise ValueError('剪辑配额不匹配：' + '；'.join(differences) + '。请补对应选题，不挪用其他岗位名额。')


def production_quotas(run):
    """A documented shortfall may reduce today's ready work, never its target."""
    requested = (run.settings_snapshot or {}).get('editor_quotas')
    if requested is None:
        return None
    historical = (run.settings_snapshot or {}).get('editorial_policy_version', 1) < 6
    requested = _validated_quotas(requested, historical=historical)
    partial = (run.plan or {}).get('production_quotas')
    if partial is None:
        return requested
    partial = _validated_quotas(partial, historical=historical)
    shortfall = (run.plan or {}).get('material_shortfall')
    if (not shortfall or any(partial[key] > requested[key] for key in requested)
            or sum(partial.values()) >= run.target_count
            or shortfall != {key: requested[key] - partial[key] for key in requested}):
        raise ValueError('部分排产必须保留真实岗位缺口，不得提高配额或改写每日目标')
    return partial


def validate_editor_plan(briefs, sources, quotas):
    """Return editor IDs in input order, without mutations or model calls.

    A new run's selected briefs must fill every quota exactly. Call before
    creating items, then write each returned ID into the corresponding brief.
    """
    quotas = _validated_quotas(quotas)
    if not isinstance(briefs, list) or not all(isinstance(brief, dict) for brief in briefs):
        raise ValueError("剪辑选题计划必须为对象数组")
    from services.factory_papers import is_paper_story
    if any(is_paper_story(brief, [s for s in sources if s.get('id') in brief.get('source_ids', [])])
           or brief.get('editor_track') == 'paper_explainer' for brief in briefs):
        raise ValueError('论文专岗已停用，日常计划只接真实科技传播选题')
    if any(brief.get('editor_id') and brief['editor_id'] not in EDITOR_IDS for brief in briefs):
        raise ValueError('选题负责人不属于三位剪辑师')
    owners = [candidate_editor(brief, sources) for brief in allocate_candidate_editors(briefs, sources, quotas)]
    _require_counts(Counter(owners), quotas)
    return owners


def assign_editors(db, run_id):
    from services.factory_papers import is_paper_story
    from services.factory_newsroom import is_newsroom_story
    run = db.get(FactoryRun, run_id)
    items = db.query(FactoryItem).filter(FactoryItem.run_id == run_id,
        FactoryItem.status != "deferred").order_by(FactoryItem.position).all()
    quotas = production_quotas(run) if run else None
    if quotas is not None:
        quotas = _validated_quotas(quotas, historical=(run.settings_snapshot or {}).get('editorial_policy_version', 1) < 6)
        candidates = allocate_candidate_editors([item.brief or {} for item in items], run.sources or [], quotas)
        counts, pending = Counter({key: 0 for key in EDITOR_IDS}), []
        for item, candidate in zip(items, candidates):
            brief = item.brief or {}
            started = item.status != "planned" or bool(item.content or item.media)
            owner = editor_id(item) if brief.get("editor_id") in EDITOR_IDS or started else candidate_editor(candidate, run.sources or [])
            if not started and (run.settings_snapshot or {}).get('editorial_policy_version', 1) >= 6:
                cited = [s for s in (run.sources or []) if s.get('id') in brief.get('source_ids', [])]
                if is_paper_story(brief, cited) or brief.get('editor_track') == 'paper_explainer':
                    raise ValueError('论文专岗已停用，不能新开论文制作')
            counts[owner] += 1
            if brief.get("editor_id") != owner:
                pending.append((item, owner))
        # Validate before any writes: an imbalanced plan must not spend calls
        # or move already-started work to another employee to fill a quota.
        _require_counts(counts, quotas)
        assigned = []
        for item, owner in pending:
            item.brief = {**(item.brief or {}), "editor_id": owner}
            assigned.append({"item_id": item.id, "position": item.position, "editor_id": owner})
        if assigned:
            db.add(FactoryEvent(run_id=run_id, agent_id="director", stage="editor_assignment", status="completed",
                message="按剪辑师配额安排：" + "、".join(f"{AGENT_MAP[key]['name']}{counts[key]}条" for key in EDITOR_IDS),
                detail={"assignments": assigned, "counts": dict(counts), "editor_quotas": quotas}))
        db.commit()
        return dict(counts)
    # Legacy snapshots preserve the original allocation and actual ownership.
    counts = Counter({key: 0 for key in EDITOR_IDS})
    for item in items:
        if item.brief.get("editor_id") in EDITOR_IDS or item.status != "planned":
            owner = editor_id(item)
            counts[owner] += 1
            if item.brief.get("editor_id") != owner:
                item.brief = {**item.brief, "editor_id": owner}
    assigned = []
    for item in items:
        if item.brief.get("editor_id") in EDITOR_IDS:
            continue
        sources = [s for s in (run.sources or []) if s.get("id") in item.brief.get("source_ids", [])]
        owner = ("producer2" if is_paper_story(item.brief, sources) else "producer3" if is_newsroom_story(item.brief)
                 else min(("producer", "producer3"), key=lambda key: counts[key]))
        item.brief = {**item.brief, "editor_id": owner}
        counts[owner] += 1
        assigned.append({"item_id": item.id, "position": item.position, "editor_id": owner})
    if assigned:
        db.add(FactoryEvent(run_id=run_id, agent_id="director", stage="editor_assignment", status="completed",
            message="老周已分配剪辑任务：" + "、".join(f"{AGENT_MAP[key]['name']}{counts[key]}条" for key in EDITOR_IDS)
                    + "；已开始作品保留原负责人，重配音与渲染遵守内存保护",
            detail={"assignments": assigned, "counts": dict(counts)}))
    db.commit()
    return dict(counts)
