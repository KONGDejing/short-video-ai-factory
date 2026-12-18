"""One durable daily original when the owner has not assigned a batch.

Uses the existing production worker and official-receipt publication gates.
Calendar identity, jitter, retries and both destinations survive restarts.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from services.factory_host_role import in_standby
from secrets import randbelow
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from models.factory import FactoryConfig, FactoryItem, FactoryPublication, FactoryRun, FactoryWorkOrder
from services import factory_owner_workflow as owner
from services import factory_publishing as publishing
from services.factory_media_cleanup import _receipt
from services.factory_resources import ensure_memory_available

KIND = 'daily_fallback'
PREFIX = 'daily-fallback:'
STANDBY_MARKER = Path(__file__).resolve().parents[2] / '.runtime/migration-restored.json'
FINAL = {'completed', 'cancelled', 'satisfied'}


def utc(now):
    return now.astimezone(timezone.utc).replace(tzinfo=None)


def standby():
    return in_standby(STANDBY_MARKER)


def authorized(db, run):
    if run is None:
        return False
    config = db.get(FactoryConfig, 1)
    snapshot = run.settings_snapshot or {}
    day = snapshot.get('daily_fallback_day')
    return bool(config and config.owner_request_only and config.daily_fallback_enabled
        and not standby() and set(owner.PLATFORMS) <= set(config.platforms or [])
        and owner.is_owner_batch(run) and run.target_count == 1
        and day and run.schedule_key == PREFIX + day
        and snapshot.get('automatic_crosspost_authorized') is True
        and db.get(FactoryWorkOrder, PREFIX + day))


def authorize_master(db, item):
    run = db.get(FactoryRun, item.run_id)
    if not authorized(db, run):
        raise ValueError('本批次没有有效的每日保底双平台发布授权')
    if item.status != 'completed' or not (item.review or {}).get('approved'):
        raise ValueError('保底成片尚未通过质量审核')
    hold = (item.media or {}).get('publication_hold')
    if hold and hold != '等待用户预览确认':
        raise ValueError('暂缓提交：' + hold)
    from services.factory_montage import validate_publication_media
    validate_publication_media(item.media or {})
    digest = owner.master_hash(item)
    item.media = {**item.media, 'publication_hold': None, 'owner_preview_approval': {
        'approved': True, 'sha256': digest, 'platforms': list(owner.PLATFORMS),
        'basis': KIND, 'owner_previewed': False,
        'at': datetime.now(timezone.utc).isoformat()}}
    db.commit()


def _save(db, order, status, message, **evidence):
    order.status = status
    order.evidence = {**(order.evidence or {}), **evidence, 'message': message}
    db.commit()
    return {'status': status, 'message': message, 'order_key': order.key,
            'run_id': order.evidence.get('run_id')}


def _day_bounds(config, now):
    local = now.astimezone(ZoneInfo(config.timezone))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return local.date().isoformat(), utc(start), utc(start + timedelta(days=1))


def _today_covered(db, config, now):
    day, start, end = _day_bounds(config, now)
    # A real receipt pair for the SAME original counts, including overnight work.
    rows = db.query(FactoryPublication).filter(FactoryPublication.action == 'publish',
        FactoryPublication.created_at >= start, FactoryPublication.created_at < end).all()
    for item_id in {j.item_id for j in rows}:
        item = db.get(FactoryItem, item_id)
        if item and set(owner.PLATFORMS) <= {j.platform for j in rows
                if j.item_id == item_id and _receipt(j, item)}:
            return {'item_id': item_id, 'reason': '今天已有同片双平台官方提交回执'}
    for run in db.query(FactoryRun).filter(FactoryRun.created_at >= start,
            FactoryRun.created_at < end, FactoryRun.trigger.in_(['manual', 'owner_request'])):
        if (run.schedule_key or '').startswith(PREFIX):
            continue
        if run.status not in {'cancelled', 'failed'}:
            return {'owner_run_id': run.id, 'reason': '今天已有用户指定作品，优先完成该批次'}
    for order in db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == 'owner_production',
            FactoryWorkOrder.status.notin_(['cancelled', 'failed'])):
        if (order.evidence or {}).get('day') == day:
            return {'owner_order_key': order.key, 'reason': '今天已有用户指定的制作任务'}
    return None


def _order(db, config, now):
    day, start, end = _day_bounds(config, now)
    key = PREFIX + day
    order = db.get(FactoryWorkOrder, key)
    if order:
        return order
    hour, minute = map(int, config.daily_fallback_time.split(':'))
    nominal = now.astimezone(ZoneInfo(config.timezone)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    spread = max(0, min(900, config.publish_jitter_seconds or 0))
    jitter = randbelow(2 * spread + 1) - spread
    due = max(start, min(end - timedelta(seconds=1), utc(nominal) + timedelta(seconds=jitter)))
    order = FactoryWorkOrder(key=key, kind=KIND, owner='director', title='每日保底一条，同片双平台',
        acceptance='新事实、真实动态素材、质量审核及同一成片两平台有效官方提交回执；周末照常',
        due_at=due, status='pending', evidence={'day': day, 'nominal_at': nominal.isoformat(),
        'jitter_seconds': jitter, 'required_platforms': list(owner.PLATFORMS)})
    db.add(order)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        order = db.get(FactoryWorkOrder, key)
    return order


def _enqueue(db, run, now):
    from tasks.factory_tasks import produce_run
    # Commit before dispatch: the worker uses another database connection.
    run.heartbeat_at = utc(now)
    db.commit()
    run.task_id = produce_run.delay(run.id).id
    db.commit()


def _produce(db, order, run, now):
    if run.cancel_requested or run.status == 'cancelled':
        return _save(db, order, 'cancelled', '该保底任务已取消，不自动重建')
    if run.status in {'failed', 'partial', 'paused_memory'}:
        count = order.evidence.get('production_retries', 0)
        if run.status != 'paused_memory' and count >= 2:
            return _save(db, order, 'blocked', '制作重试已达两次，保留故障交由修复流程处理', production_error=run.error)
        last = order.evidence.get('last_retry_at')
        if last and utc(now) - datetime.fromisoformat(last) < timedelta(minutes=25):
            return {'status': 'retry_wait', 'run_id': run.id}
        ensure_memory_available()
        if db.query(FactoryRun).filter(FactoryRun.active_slot.isnot(None), FactoryRun.id != run.id).first():
            return {'status': 'busy', 'run_id': run.id}
        was_memory = run.status == 'paused_memory'
        run.status, run.active_slot, run.finished_at = 'queued', 'factory', None
        for item in db.query(FactoryItem).filter_by(run_id=run.id, status='failed'):
            item.status, item.error = 'planned', None
        order.evidence = {**order.evidence, 'production_retries': count + (0 if was_memory else 1),
                          'last_retry_at': utc(now).isoformat()}
        _enqueue(db, run, now)
    elif run.status in {'queued', 'running'} and (not run.task_id or utc(now) - run.heartbeat_at > timedelta(minutes=10)):
        ensure_memory_available()
        _enqueue(db, run, now)
    return _save(db, order, 'in_progress', '正在检索当天素材、写稿、配音、剪辑并质检', run_id=run.id, production_status=run.status)


def _publish(db, order, item, now):
    results = dict(order.evidence.get('platforms', {}))
    jobs = db.query(FactoryPublication).filter_by(item_id=item.id, action='publish').all()
    done = {job.platform for job in jobs if _receipt(job, item)}
    # Receipt checks precede hash checks: successful cleanup may already remove media.
    if set(owner.PLATFORMS) <= done:
        return _complete(db, order, item, results, now)
    authorize_master(db, item)
    for platform in owner.PLATFORMS:
        if platform in done:
            results[platform] = {'status': 'submitted'}
            continue
        previous = results.get(platform, {})
        attempt_at = previous.get('attempt_at')
        if attempt_at and utc(now) - datetime.fromisoformat(attempt_at) < timedelta(minutes=5):
            continue
        try:
            job = db.query(FactoryPublication).filter_by(item_id=item.id, platform=platform, action='publish').first()
            if job:
                publishing.refresh_job(db, job)
                if _receipt(job, item):
                    results[platform] = {'status': 'submitted', 'job_id': job.id}
                    continue
                if not publishing.safe_to_retry(job):
                    results[platform] = {'status': job.status, 'job_id': job.id,
                        'message': (job.result or {}).get('message', '等待官方结果；不重复提交')}
                    continue
            prepared = db.query(FactoryPublication).filter_by(item_id=item.id, platform=platform, action='prepare').first()
            if prepared:
                publishing.refresh_job(db, prepared)
                if prepared.status in {'queued', 'running'}:
                    results[platform] = {**previous, 'status': prepared.status, 'job_id': prepared.id,
                                         'message': '等待本条作品上传完成'}
                    continue
            action = 'publish' if prepared and prepared.status == 'prepared' else 'prepare'
            attempts = dict(previous.get('attempts_by_action', {}))
            count = attempts.get(action, 0)
            if count >= 6:
                results[platform] = {**previous, 'status': 'blocked', 'message': '自动尝试已达上限，需修复平台通道后继续原任务'}
                continue
            # No uncommitted writes across the model-backed publication gates.
            db.commit()
            job = publishing.begin_publication(db, item.id, action, platform)
            attempts[action] = count + 1
            results[platform] = {'status': job.status, 'job_id': job.id, 'attempts_by_action': attempts,
                'attempt_at': utc(now).isoformat(), 'message': (job.result or {}).get('message', action)}
        except (ValueError, RuntimeError) as exc:
            results[platform] = {**previous, 'status': 'blocked', 'message': str(exc)[:500], 'attempt_at': utc(now).isoformat()}
    complete = all(results.get(p, {}).get('status') == 'submitted' for p in owner.PLATFORMS)
    if complete:
        return _complete(db, order, item, results, now)
    return _save(db, order, 'in_progress', '成片已完成，分别跟进两个平台投稿', item_id=item.id, platforms=results)


def _complete(db, order, item, results, now):
    result = _save(db, order, 'completed', '同一成片已取得两个平台提交回执',
        item_id=item.id, platforms=results, completed_at=utc(now).isoformat())
    from services.factory_media_cleanup import cleanup_published_media
    cleanup_published_media(db)
    return result


def tick(db, config, now=None):
    now = now or datetime.now(timezone.utc)
    if not config.owner_request_only or not config.daily_fallback_enabled or standby():
        return {'status': 'disabled'}
    if not set(owner.PLATFORMS) <= set(config.platforms or []):
        return {'status': 'blocked', 'message': '每日保底需要启用抖音和快手'}
    _, today_start, _ = _day_bounds(config, now)
    # Resume an unfinished original before creating another. No historical replay.
    outstanding = db.query(FactoryWorkOrder).filter_by(kind=KIND).filter(
        FactoryWorkOrder.status.notin_(FINAL)).order_by(FactoryWorkOrder.due_at).all()
    for order in outstanding:
        run = db.query(FactoryRun).filter_by(schedule_key=order.key).first()
        if run:
            try:
                if run.cancel_requested or run.status == 'cancelled':
                    return _save(db, order, 'cancelled', '该保底任务已取消，不再自动投稿')
                item = db.query(FactoryItem).filter_by(run_id=run.id, status='completed').first()
                if item:
                    return _publish(db, order, item, now)
                # Preserve a failed planning order for diagnosis. Once its local
                # day ends, exhausted retries with no output must not block the
                # next day's assignment or trigger a replay of old material.
                if (order.due_at < today_start and order.status == 'blocked'
                        and run.status == 'failed' and run.active_slot is None
                        and (order.evidence or {}).get('production_retries', 0) >= 2):
                    continue
                return _produce(db, order, run, now)
            except (ValueError, RuntimeError) as exc:
                return _save(db, order, 'blocked', str(exc)[:500])
    order = _order(db, config, now)
    if order.status in FINAL:
        return {'status': order.status, 'order_key': order.key}
    coverage = _today_covered(db, config, now)
    if coverage:
        # Keep checking failed owner tasks later; don't permanently suppress on assignment alone.
        return _save(db, order, 'satisfied' if coverage.get('item_id') else 'owner_assigned', coverage['reason'], coverage=coverage)
    if utc(now) < order.due_at:
        return {'status': 'waiting', 'due_at': order.due_at.replace(tzinfo=timezone.utc).isoformat()}
    from services.factory_service import start_run
    try:
        run = start_run(db, target_count=1, trigger='manual', schedule_key=order.key,
            daily_fallback_day=order.evidence['day'], now=now)
        return _save(db, order, 'in_progress', '每日保底任务已进入制作队列', run_id=run.id)
    except (ValueError, RuntimeError) as exc:
        return _save(db, order, 'blocked', str(exc)[:500])


def overview(db, config, now=None):
    now = now or datetime.now(timezone.utc)
    day, _, _ = _day_bounds(config, now)
    orders = db.query(FactoryWorkOrder).filter_by(kind=KIND).order_by(FactoryWorkOrder.due_at.desc()).limit(7).all()
    return {'enabled': bool(config.daily_fallback_enabled), 'time': config.daily_fallback_time,
        'day': day, 'orders': [{'key': o.key, 'status': o.status,
        'due_at': o.due_at.replace(tzinfo=timezone.utc).isoformat(), **(o.evidence or {})} for o in orders]}
