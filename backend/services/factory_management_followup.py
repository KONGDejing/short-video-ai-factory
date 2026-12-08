"""Reconcile observed work without erasing missed quotas or replaying old posts."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_
from models.factory import FactoryItem, FactoryPublication, FactoryRelease, FactoryRun, FactoryWorkOrder


def day_delivery(db, day):
    start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo('Asia/Shanghai')).astimezone(timezone.utc).replace(tzinfo=None)
    end = start + timedelta(days=1)
    runs = db.query(FactoryRun).filter(or_(
        (FactoryRun.created_at >= start) & (FactoryRun.created_at < end),
        FactoryRun.settings_snapshot['production_day'].as_string() == day)).all()
    by_run = {r.id: r for r in runs}
    items = db.query(FactoryItem).filter(FactoryItem.run_id.in_(by_run)).all() if by_run else []
    # One reviewed film sent to two accounts is one work and two submissions.
    unique = {}
    for item in items:
        if item.status == 'completed' and (item.review or {}).get('approved') is True:
            key = (item.media or {}).get('fingerprint') or (item.brief or {}).get('origin_item_id') or item.id
            unique.setdefault(key, item)
    from services.factory_media_cleanup import _receipt
    accepted = []
    for job in db.query(FactoryPublication).filter(FactoryPublication.action == 'publish',
            FactoryPublication.created_at >= start, FactoryPublication.created_at < end):
        item = db.get(FactoryItem, job.item_id)
        if item and _receipt(job, item):
            accepted.append(job)
    regular = [r for r in runs if r.settings_snapshot.get('production_kind', 'daily') == 'daily']
    failed = [r for r in regular if r.status in {'failed', 'partial'} and r.completed_count < r.target_count]
    extra = [i for i in unique.values() if by_run[i.run_id].settings_snapshot.get('production_kind', '').startswith('owner_')]
    return {'day': day, 'reviewed_works': len(unique), 'owner_requested_works': len(extra),
            'titles': [i.content.get('title') or i.brief.get('title') for i in unique.values()],
            'receipt_counts': dict(Counter(j.platform for j in accepted)),
            'receipt_ids': [j.id for j in accepted],
            'regular_failed_runs': [{'id': r.id, 'error': (r.error or '')[:400],
                                    'automatic_retries': r.settings_snapshot.get('automatic_production_retries', 0)} for r in failed],
            'scope': '用户指定作品与常规配额分别统计；官方接收回执不等于公开审核通过。'}


def reconcile_daily_followup(db, now):
    """Today and yesterday remain auditable; missing work is never marked done."""
    reconcile_recovery_receipts(db, now)
    local = now.astimezone(ZoneInfo('Asia/Shanghai'))
    days = [str(local.date() - timedelta(days=n)) for n in (0, 1)]
    reports = {day: day_delivery(db, day) for day in days}
    stamp = now.isoformat()
    for day, report in reports.items():
        failed = report['regular_failed_runs']
        supplementary = f"用户另行指定的作品已完成{report['owner_requested_works']}条，平台回执{sum(report['receipt_counts'].values())}次；不虚报常规配额已完成。"
        for order in db.query(FactoryWorkOrder).filter(FactoryWorkOrder.key.like(f'daily:{day}:%')):
            # An explicit owner cancellation/archive is a disposition, not a
            # missing delivery to reopen on the next director patrol.
            if ((order.evidence or {}).get('owner_archived_at')
                    or order.status in {'cancelled', 'canceled', 'expired'}):
                continue
            evidence = {**(order.evidence or {}), 'actual_delivery': report,
                        'supplementary': supplementary, 'manager': 'director', 'director_checked_at': stamp}
            done, required = evidence.get('done', 0), evidence.get('required', 0)
            if order.key.endswith(':director-hooks') and not required:
                order.status = 'not_applicable'
                evidence['blocker'] = None
                evidence['resolution'] = '没有进入常规脚本阶段的选题，本项尚无验收对象；不记为完成视频。'
            elif order.status != 'completed' and order.owner == 'analyst' and not done:
                order.status = 'waiting_input'
                evidence['blocker'] = '等待当前启用平台的官方经营数据，不将缺失数据当作员工零产出。'
                evidence['next_action'] = '小数保留最近统计日期；数据授权或人工数据到位后继续核对。'
            elif order.status != 'completed' and failed and done < required:
                order.status = 'missed' if day != days[0] else 'blocked'
                evidence['blocker'] = f"常规排产有{len(failed)}个未完成批次：{failed[0]['error']}"
                evidence['blocked_run_ids'] = [r['id'] for r in failed]
                evidence['next_action'] = ('老周让对应研究员先补齐未使用的真实视频素材和原始出处；'
                    '按已有调度恢复当日原批次。昨日缺口保留，不重放旧发布队列、不用重复素材补数。')
            if order.status not in {'completed', 'not_applicable'}:
                evidence['next_review_at'] = (now + timedelta(minutes=30)).isoformat()
            order.evidence = evidence
    db.commit()
    return reports


def reconcile_recovery_receipts(db, now):
    """Close recovered work after login resumes its existing publication slot."""
    from services.factory_media_cleanup import _receipt

    for order in db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == 'daily_recovery'):
        evidence = order.evidence or {}
        if (order.status in {'completed', 'cancelled', 'canceled', 'expired'}
                or evidence.get('owner_archived_at')):
            continue
        item = db.get(FactoryItem, evidence['item_id']) if evidence.get('item_id') else None
        slot = db.get(FactoryRelease, evidence['release_id']) if evidence.get('release_id') else None
        if (not item or not slot or slot.item_id != item.id or slot.run_id != item.run_id
                or item.status != 'completed' or not (item.review or {}).get('approved')
                or not slot.platforms):
            continue
        receipts = {job.platform: job.id for job in db.query(FactoryPublication).filter_by(item_id=item.id)
                    if _receipt(job, item)}
        if not set(slot.platforms).issubset(receipts):
            continue
        order.status = 'completed'
        order.evidence = {**evidence, 'stage': 'submitted', 'blocker': None,
                          'receipt_ids': {p: receipts[p] for p in slot.platforms},
                          'director_checked_at': now.isoformat(),
                          'resolution': '所需平台均取得当前版本官方提交回执；不代表公开审核通过。'}


def planning_failure_alerts(db, runs):
    """A one-slot production can fail before it creates its first item."""
    alerts = []
    for run in runs:
        if run.status not in {'failed', 'partial'} or run.completed_count >= run.target_count:
            continue
        if db.query(FactoryItem.id).filter_by(run_id=run.id).first():
            continue
        if run.settings_snapshot.get('production_kind', 'daily') not in {'daily', 'breaking_news'}:
            continue
        quotas = run.settings_snapshot.get('editor_quota_override') or run.settings_snapshot.get('editor_quotas') or {}
        owner = 'researcher3' if quotas.get('producer3') else 'researcher'
        alerts.append({'key': 'issue:planning:' + run.id, 'owner_id': owner,
            'owner': '老周 / ' + ('小探3' if owner == 'researcher3' else '小探'), 'run_id': run.id,
            'message': '选题阶段已失败，尚未生成作品：' + str(run.error or '缺少可验收选题')[:350],
            'next_action': '核对候选拒绝原因并补齐新素材；先解决输入缺口，再由原调度有界恢复。程序异常交小修，素材不足不得靠降低质检修复。'})
    return alerts
