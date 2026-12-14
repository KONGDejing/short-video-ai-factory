"""Durable production and manual-delivery schedules, independent of account automation."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from secrets import randbelow
from math import ceil
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from agents.registry import DAILY_TARGET

from models.factory import FactoryEvent, FactoryItem, FactoryPublication, FactoryRelease, FactoryRun
from services import factory_publishing as publishing
from services.factory_distribution import CURRENT_DISTRIBUTION_POLICY, local_day
from services.factory_release_plan import DAILY_OUTPUT, THREE_PLATFORM_PLAN, full_video_plan, scheduled_times, video_times
from services.factory_resources import MemoryPressure, ensure_memory_available

PREPARE_LEAD = timedelta(minutes=20)
LATE_WINDOW = timedelta(minutes=15)
FINAL = {"submitted", "missed", "partial", "cancelled", "manual_ready"}
CLOCK_TRIGGER = "release_clock"
CLOCK_RETRY_DELAY = timedelta(minutes=25)
CLOCK_RETRY_LIMIT = 2


def nominal_time():
    """Calendar identity stays stable even when jitter crosses midnight."""
    return func.coalesce(FactoryRelease.nominal_at, FactoryRelease.due_at)


def utc(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def catch_up_until(db, slot):
    run = db.get(FactoryRun, slot.run_id) if slot.run_id else None
    policy = (run.settings_snapshot or {}).get("authorized_catch_up", {}) if run else {}
    if slot.id not in policy.get("release_ids", []):
        return None
    try:
        return utc(datetime.fromisoformat(policy["until"]))
    except (KeyError, TypeError, ValueError):
        return None


def deadline(db, slot):
    run = db.get(FactoryRun, slot.run_id) if slot.run_id else None
    if run and run.settings_snapshot.get('breaking_news_key'):
        from services.factory_breaking_news import registered_order
        order = registered_order(db, run)
        if order:
            return order.due_at
    end = slot.due_at + LATE_WINDOW
    if run and run.trigger == CLOCK_TRIGGER:
        zone = ZoneInfo(run.settings_snapshot.get("timezone", "Asia/Shanghai"))
        nominal = (slot.nominal_at or slot.due_at).replace(tzinfo=timezone.utc).astimezone(zone)
        end = utc((nominal + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
    return max(end, catch_up_until(db, slot) or slot.due_at)


def authorize_catch_up(db, run, config, now=None):
    """An explicit request permits today's assigned releases until midnight.

    It neither creates past slots nor retries an uncertain submit. Future due
    times, platform settings, quality gates and memory protection still apply.
    """
    now = now or datetime.now(ZoneInfo(config.timezone))
    start = utc(now.replace(hour=0, minute=0, second=0, microsecond=0))
    end = utc((now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
    slots = db.query(FactoryRelease).filter(FactoryRelease.run_id == run.id,
        nominal_time() >= start, nominal_time() < end,
        FactoryRelease.status.notin_(["submitted", "cancelled"])).all()
    if not slots:
        raise ValueError("本轮没有今天待补齐的排期")
    until = end.replace(tzinfo=timezone.utc).isoformat()
    run.settings_snapshot = {**run.settings_snapshot, "authorized_catch_up": {
        "until": until, "release_ids": [slot.id for slot in slots], "requested_at": now.isoformat()}}
    for slot in slots:
        if slot.status in {"missed", "partial"}:
            slot.status = "scheduled"
    db.add(FactoryEvent(run_id=run.id, agent_id="director", stage="catch_up", status="completed",
        message="按本次明确要求补齐今日排期，补发授权截至今天结束；已提交和结果不明的作品仍保留防重保护。",
        detail={"until": until, "release_ids": [slot.id for slot in slots]}))
    db.commit()
    return {"run_id": run.id, "until": until, "release_ids": [slot.id for slot in slots]}


def release_dict(db, slot):
    run = db.get(FactoryRun, slot.run_id) if slot.run_id else None
    item = db.get(FactoryItem, slot.item_id) if slot.item_id else None
    if item is None and slot.run_id:
        item = db.query(FactoryItem).filter_by(run_id=slot.run_id, position=slot.position).first()
    until = catch_up_until(db, slot)
    return {"id": slot.id, "due_at": slot.due_at.replace(tzinfo=timezone.utc).isoformat(),
            "nominal_at": (slot.nominal_at or slot.due_at).replace(tzinfo=timezone.utc).isoformat(),
            "jitter_seconds": slot.jitter_seconds,
            "item_id": slot.item_id, "run_id": slot.run_id, "status": slot.status,
            "production_trigger": bool(run and run.trigger == CLOCK_TRIGGER),
            "breaking_news": bool(run and run.settings_snapshot.get('breaking_news_key')),
            "title": ((item.content or {}).get("title") or (item.brief or {}).get("title")) if item else None,
            "platforms": slot.platforms, "results": slot.results or {},
            "catch_up_until": until.replace(tzinfo=timezone.utc).isoformat() if until else None}


def upcoming_releases(db, config):
    now = datetime.now(ZoneInfo(config.timezone))
    start = utc(now.replace(hour=0, minute=0, second=0, microsecond=0))
    slots = db.query(FactoryRelease).filter(or_(nominal_time() >= start, FactoryRelease.due_at >= start))
    slots = slots.order_by(FactoryRelease.due_at).limit(20)
    return [release_dict(db, slot) for slot in slots]


def _set_jitter(db, slot, config, now):
    """Draw once and persist. Never move an upload, receipt, or past release."""
    if slot.jitter_seconds is not None:
        return
    slot.nominal_at = slot.nominal_at or slot.due_at
    item = db.get(FactoryItem, slot.item_id) if slot.item_id else None
    if item is None and slot.run_id:
        item = db.query(FactoryItem).filter_by(run_id=slot.run_id, position=slot.position).first()
    has_job = item and db.query(FactoryPublication.id).filter_by(item_id=item.id).first()
    if slot.status in FINAL or slot.due_at <= now or has_job:
        slot.jitter_seconds = int((slot.due_at - slot.nominal_at).total_seconds())
        return
    span = config.publish_jitter_seconds
    for _ in range(32):
        delta = randbelow(2 * span + 1) - span if span else 0
        due = slot.nominal_at + timedelta(seconds=delta)
        collision = db.query(FactoryRelease.id).filter(FactoryRelease.due_at == due)
        if slot.id:
            collision = collision.filter(FactoryRelease.id != slot.id)
        if not collision.first():
            slot.due_at, slot.jitter_seconds = due, delta
            # A late enable must not turn a sampled past instant into a catch-up.
            if due < now or (config.publish_start_at and due < config.publish_start_at):
                slot.status = "missed"
                slot.results = {p: _result("missed", "随机发布时间早于启用时刻，保留排期记录，未追补") for p in slot.platforms}
            return
    raise ValueError("随机排期时间冲突，保留原记录等待下一次规划")


def plan_slots(db, config, now):
    """Persist one draw per date/time; restart and polling never redraw it."""
    if getattr(config, 'owner_request_only', False):
        return
    if not 1 <= config.daily_target <= DAILY_TARGET or not 1 <= len(config.publish_times) <= 4:
        raise ValueError(f"每天制作最多{DAILY_OUTPUT}条，抖音最多4个发布时间")
    if (not config.platforms or len(config.platforms) != len(set(config.platforms))
            or not set(config.platforms).issubset({"douyin", "xiaohongshu", "kuaishou"})):
        raise ValueError("短视频计划仅包含抖音、小红书、快手；B站专题保持独立排期")
    now_utc = utc(now)
    clocks = scheduled_times(config)
    if len({clock for clock, _ in clocks}) != len(clocks):
        raise ValueError("三个平台的名义开工时间需要错开")
    for offset in (0, 1):
        day = now.date() + timedelta(days=offset)
        start = utc(datetime.fromisoformat(day.isoformat()).replace(tzinfo=now.tzinfo))
        day_slots = db.query(FactoryRelease).filter(nominal_time() >= start, nominal_time() < start + timedelta(days=1)).all()
        existing = [slot for slot in day_slots if slot.platforms not in (['kuaishou'], ['xiaohongshu'])]
        for slot in day_slots:
            if slot.platforms != ['kuaishou'] or slot.status in FINAL or slot.run_id or slot.item_id:
                continue
            local_clock = (slot.nominal_at or slot.due_at).replace(tzinfo=timezone.utc).astimezone(now.tzinfo).strftime('%H:%M')
            if local_clock not in video_times('kuaishou', config.platforms):
                slot.status = 'cancelled'
                slot.results = {'kuaishou': _result('cancelled', '按当前快手日配额取消额外时段')}
        for slot in existing:
            _set_jitter(db, slot, config, now_utc)
            db.flush()
        # Changes apply to subsequent batches. Keep a producing day's mapping
        # stable so edits cannot bind a second slot to an already planned clip.
        if any(slot.run_id for slot in existing):
            continue
        for slot in existing:
            clock = (slot.nominal_at or slot.due_at).replace(tzinfo=timezone.utc).astimezone(now.tzinfo).strftime("%H:%M")
            if clock not in config.publish_times:
                slot.status = "cancelled"
        for clock in sorted(config.publish_times):
            nominal = utc(datetime.fromisoformat(f"{day.isoformat()}T{clock}").replace(tzinfo=now.tzinfo))
            if nominal < now_utc or (config.publish_start_at and nominal < config.publish_start_at):
                continue
            slot = db.query(FactoryRelease).filter(nominal_time() == nominal).first()
            if not slot:
                slot = FactoryRelease(due_at=nominal, nominal_at=nominal, platforms=["douyin"], status="scheduled")
                _set_jitter(db, slot, config, now_utc)
                db.add(slot)
                db.flush()
            elif not slot.run_id and slot.status not in FINAL:
                slot.platforms = ['douyin']
    db.commit()
    for offset in (0, 1):
        day = now.date() + timedelta(days=offset)
        for clock, platform in clocks:
            if platform == 'douyin':
                continue
            nominal = utc(datetime.fromisoformat(f"{day.isoformat()}T{clock}").replace(tzinfo=now.tzinfo))
            if nominal < now_utc or (config.publish_start_at and nominal < config.publish_start_at):
                continue
            slot = db.query(FactoryRelease).filter(nominal_time() == nominal).first()
            if slot is None:
                slot = FactoryRelease(due_at=nominal, nominal_at=nominal, platforms=[platform])
                _set_jitter(db, slot, config, now_utc)
                db.add(slot)
                db.flush()
            elif slot.status == 'cancelled' and not slot.run_id and not slot.item_id:
                slot.platforms = [platform]
                slot.status = 'scheduled'
    db.commit()


def bind_editor_releases(db, run, routes=None):
    if run.settings_snapshot.get('production_kind') == 'weekly_papers':
        return
    items = db.query(FactoryItem).filter_by(run_id=run.id).order_by(FactoryItem.position).all()
    multi = run.settings_snapshot.get('release_plan') == THREE_PLATFORM_PLAN
    chosen = {}
    for item in items:
        route = (routes or {}).get(item.id, item.brief.get('distribution', {}))
        platform = route.get('platform') or ('douyin' if route.get('douyin_selected') else None)
        if platform and (multi or platform == 'douyin') and route.get(f'{platform}_selected'):
            chosen[item.id] = (item, platform)
    slots = [db.get(FactoryRelease, key) for key in run.settings_snapshot.get('release_slot_ids', [])]
    slots = [slot for slot in slots if slot is not None and slot.status != 'cancelled'
             and slot.run_id in {None, run.id}]
    mapped = {slot.item_id for slot in slots if slot.item_id in chosen}
    remaining = [(item, platform) for item, platform in sorted(chosen.values(), key=lambda pair: (
        not pair[0].brief.get('distribution', {}).get('owner_pinned', False), pair[0].position)) if item.id not in mapped]
    for slot in slots:
        if slot.item_id in chosen or slot.status == 'submitted':
            continue
        if slot.item_id:
            # Never replace an upload or an ambiguous submission with another
            # file just because a new candidate scored better.
            from services.factory_distribution import reserves_quota
            if any(reserves_quota(job, True) for job in db.query(FactoryPublication).filter_by(item_id=slot.item_id)):
                continue
        slot.run_id = run.id
        platform = slot.platforms[0] if multi and len(slot.platforms) == 1 else 'douyin'
        index = next((i for i, pair in enumerate(remaining) if pair[1] == platform), None)
        slot.platforms = [platform]
        if index is not None:
            item, _ = remaining.pop(index)
            slot.item_id, slot.position = item.id, item.position
        else:
            slot.item_id, slot.position = None, None


def reconcile_editor_picks(db, run):
    """Only bind the persisted random sample. Polling never changes membership."""
    if run.settings_snapshot.get('distribution_policy') != CURRENT_DISTRIBUTION_POLICY:
        return
    if run.settings_snapshot.get('production_kind') == 'weekly_papers':
        return
    import fcntl
    lock_path = publishing.LOCK_DIRECTORY / 'publication-douyin.lock'
    lock_path.parent.mkdir(mode=0o700, exist_ok=True)
    with lock_path.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        bind_editor_releases(db, run)
        db.commit()


def plan_production(db, config, now):
    from services.factory_service import start_run
    if not config.schedule_enabled:
        return {'status': 'waiting'}
    if config.production_on_release_clock:
        return plan_clock_production(db, config, now)
    if now.strftime('%H:%M') < config.schedule_time:
        return {'status': 'waiting'}
    start = utc(now.replace(hour=0, minute=0, second=0, microsecond=0))
    key = f'douyin-four-random-v1:{now.date().isoformat()}'
    run = db.query(FactoryRun).filter_by(schedule_key=key).first()
    today_slots = db.query(FactoryRelease).filter(nominal_time() >= start,
        nominal_time() < start + timedelta(days=1), FactoryRelease.status != 'cancelled').order_by(nominal_time()).all()
    slots = []
    for slot in today_slots:
        previous_run = db.get(FactoryRun, slot.run_id) if slot.run_id else None
        if previous_run and previous_run.settings_snapshot.get('production_kind') == 'breaking_news':
            continue
        if slot.platforms in (['kuaishou'], ['xiaohongshu']) and (
                not full_video_plan(config) or slot.platforms[0] not in config.platforms):
            continue
        item = db.get(FactoryItem, slot.item_id) if slot.item_id else None
        route = (item.brief or {}).get('distribution', {}) if item else {}
        if route.get('carried_from') and route.get('day') == now.date().isoformat():
            continue  # The earlier batch owns this day's explicitly reserved slot.
        slots.append(slot)
    if run and (run.settings_snapshot or {}).get('release_slot_ids'):
        by_id = {slot.id: slot for slot in slots}
        slots = [by_id[key] for key in run.settings_snapshot['release_slot_ids'] if key in by_id]
    if not slots:
        return {'status': 'no_slots'}
    if len(slots) > (config.daily_target if full_video_plan(config) else 4):
        return {'status': 'deferred', 'reason': '当天排期已超过日常配额'}
    if not run:
        same_day = [r for r in db.query(FactoryRun).filter(FactoryRun.created_at >= start,
                    FactoryRun.created_at < start + timedelta(days=1), FactoryRun.status != 'cancelled').all()
                    if (r.settings_snapshot or {}).get('distribution_policy') == CURRENT_DISTRIBUTION_POLICY
                    and r.settings_snapshot.get('production_kind', 'daily') == 'daily']
        if same_day:
            if len(same_day) == 1 and same_day[0].target_count == config.daily_target:
                run = same_day[0]
                run.settings_snapshot = {**run.settings_snapshot, 'release_slot_ids': [slot.id for slot in slots]}
            else:
                return {'status': 'deferred', 'reason': '今天已有生产批次，保留已绑定排期'}
    if not run:
        try:
            run = start_run(db, target_count=config.daily_target, trigger='scheduled', schedule_key=key,
                            release_slot_ids=[slot.id for slot in slots])
        except (ValueError, RuntimeError) as exc:
            return {'status': 'deferred', 'reason': str(exc)}
    for slot in slots:
        if not slot.run_id:
            slot.run_id, slot.position = run.id, None
    db.commit()
    reconcile_editor_picks(db, run)
    return {'run_id': run.id, 'status': run.status}


def plan_clock_production(db, config, now):
    from services.factory_service import start_run
    from services.factory_team import DAILY_EDITOR_ORDER, editor_quotas

    start = utc(now.replace(hour=0, minute=0, second=0, microsecond=0))
    slots = db.query(FactoryRelease).filter(nominal_time() >= start,
        nominal_time() < start + timedelta(days=1)).order_by(nominal_time()).all()
    clocks = scheduled_times(config)[:config.daily_target]
    by_clock = {utc(now.replace(hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0)): (index, platform)
                for index, (clock, platform) in enumerate(clocks)}
    for slot in slots:
        planned = by_clock.get(slot.nominal_at or slot.due_at)
        if (planned is None or slot.platforms != [planned[1]] or slot.status in FINAL
                or slot.run_id or slot.due_at > utc(now)):
            continue
        index, platform = planned
        key = f'clock:{slot.id}'
        run = db.query(FactoryRun).filter_by(schedule_key=key).first()
        if not run:
            quotas = {editor: int(editor == DAILY_EDITOR_ORDER[index]) for editor in editor_quotas(1)}
            try:
                ensure_memory_available()
                run = start_run(db, target_count=1, trigger=CLOCK_TRIGGER, schedule_key=key,
                                release_slot_ids=[slot.id], editor_quota_override=quotas, now=now)
            except (ValueError, RuntimeError, MemoryPressure) as exc:
                result = {platform: _result('queued', f'已到开工时间，等待生产：{exc}')}
                if slot.status != 'queued' or slot.results != result:
                    slot.status, slot.results = 'queued', result
                    db.commit()
                return {'status': 'deferred', 'reason': str(exc)}
        if slot.item_id is None:
            slot.run_id, slot.position = run.id, 0
        db.commit()
        return {'run_id': run.id, 'status': run.status}
    if config.publish_enabled:
        recoverable = [slot for slot in slots if
                       (planned := by_clock.get(slot.nominal_at or slot.due_at)) and slot.platforms == [planned[1]]]
        recovery = retry_clock_production(db, recoverable, now)
        if recovery:
            return recovery
    return {'status': 'waiting'}


def retry_clock_production(db, slots, now):
    """Resume today's failed production without occupying another release slot."""
    from services.factory_service import queue_available

    if db.query(FactoryRun.id).filter(FactoryRun.active_slot.isnot(None)).first():
        return None
    instant = utc(now)
    for slot in slots:
        if not slot.run_id or slot.due_at > instant or slot.status not in {'scheduled', 'waiting_media'}:
            continue
        run = db.get(FactoryRun, slot.run_id)
        if not run or run.schedule_key != f'clock:{slot.id}' or run.trigger != CLOCK_TRIGGER:
            continue
        snapshot = run.settings_snapshot
        retries = snapshot.get('automatic_production_retries', 0)
        token_limit = snapshot.get('max_total_tokens', 0)
        if (run.status not in {'failed', 'partial'} or run.cancel_requested or run.completed_count
                or run.target_count != 1 or snapshot.get('release_slot_ids') != [slot.id]
                or snapshot.get('distribution_policy') != CURRENT_DISTRIBUTION_POLICY
                or retries >= CLOCK_RETRY_LIMIT or run.llm_calls >= snapshot.get('max_llm_calls', 32)
                or (token_limit and run.input_tokens + run.output_tokens >= token_limit)
                or not run.finished_at or instant < run.finished_at + CLOCK_RETRY_DELAY
                or instant + CLOCK_RETRY_DELAY >= deadline(db, slot)):
            continue
        item = db.query(FactoryItem).filter_by(run_id=run.id).first()
        if slot.item_id and (not item or item.id != slot.item_id):
            continue
        if item and (item.status in {'completed', 'deferred', 'cancelled'} or (item.media or {}).get('publication_hold')
                     or db.query(FactoryPublication.id).filter_by(item_id=item.id).first()):
            continue
        try:
            ensure_memory_available()
        except MemoryPressure:
            return None
        if not queue_available():
            return None

        snapshot = {**snapshot, 'automatic_production_retries': retries + 1}
        if item is None:
            failed_sources = [s['id'] for s in run.sources if s.get('visual_preflight', {}).get('verified_assets') == 0]
            snapshot['retry_deprioritized_sources'] = list(dict.fromkeys([
                *snapshot.get('retry_deprioritized_sources', []), *failed_sources]))
            run.sources, run.plan = [], {}
        else:
            item.status, item.revisions = 'planned', 0
            if retries and item.error and item.review.get('approved') and not item.media.get('video_path'):
                item.review = {'approved': False,
                               'reason': '第一次自动恢复仍未通过制作。按真实原片可以证明的内容重写有画面依托的口播：' + item.error}
        run.settings_snapshot = snapshot
        error = run.error or (item.error if item else None)
        run.status, run.stage, run.active_slot = 'queued', 'queued', 'factory'
        run.error, run.finished_at, run.heartbeat_at, run.task_id = None, None, instant, None
        db.add(FactoryEvent(run_id=run.id, agent_id='director', stage='automatic_production_retry', status='queued',
            message=f'当天第{retries + 1}次自动恢复原档期' + ('，按失败反馈继续修改' if item else '，重采资料并优先核验其他候选'),
            detail={'release_id': slot.id, 'previous_error': error}))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return None
        from tasks.factory_tasks import produce_run
        try:
            run.task_id = produce_run.delay(run.id).id
        except Exception:
            # The durable active run is retried by the queue watchdog.
            run.heartbeat_at = instant - timedelta(minutes=11)
        db.commit()
        return {'status': 'queued', 'run_id': run.id, 'automatic_production_retry': retries + 1}
    return None


def _result(status, message, job=None):
    return {"status": status, "message": message, **({"job_id": job.id} if job else {})}


def _manual_package_ready(package, platform, route):
    from services.factory_handoff import HANDOFF_VERSION, handoff_files
    if not package or package.get("handoff_version") != HANDOFF_VERSION:
        return False
    handoff = package.get("manual_handoff") or {}
    try:
        keys = ('day', 'policy', 'manual_platforms') if route.get('policy') == CURRENT_DISTRIBUTION_POLICY else ('platform', 'day', 'policy')
        if handoff.get('platform') != platform or any(
                handoff['distribution'].get(key) != route.get(key) for key in keys):
            return False
        handoff_files(handoff)  # Reject incomplete legacy metadata without opening media.
        return all(package.get(key) and Path(package[key]).is_file() for key in ("path", "copy_path"))
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        return False


def _automatic_slot(item, platform):
    from services.factory_platform_policy import automation_enabled
    route = (getattr(item, 'brief', None) or {}).get('distribution') or {}
    return automation_enabled(platform) and (platform == 'douyin' or not route
                                             or route.get('release_plan') == THREE_PLATFORM_PLAN)


def step_platform(db, slot, item, platform, now, enabled, timezone_name="Asia/Shanghai"):
    """Advance at most one command per tick; never retry ambiguous submissions."""
    from services.factory_platform_policy import publication_transport_state
    authorized = _automatic_slot(item, platform)
    automated = authorized and publication_transport_state(platform).get('ready') is not False
    jobs = {job.action: publishing.refresh_job(db, job) if automated else job for job in
            db.query(FactoryPublication).filter_by(item_id=item.id, platform=platform).all()}
    submitted, prepared = jobs.get("publish"), jobs.get("prepare")
    if submitted:
        if submitted.status == "submitted":
            observed = (submitted.result or {}).get("official_observation", {})
            label = {"published": "已发布", "reviewing": "审核中", "rejected": "未通过"}.get(observed.get("status"))
            if label and observed.get("checked_at"):
                return {**_result("submitted", "官方最近核对：" + label, submitted), "official_observation": observed}
            return _result("submitted", "平台已确认接收，最新公开状态尚待核对", submitted)
        if submitted.status in {"queued", "running"}:
            return _result("publishing" if automated else "blocked",
                           "正在核对平台提交回执" if automated else "历史提交结果待本人在官方客户端核对；未重发或自动核验", submitted)
        detail = (submitted.result or {}).get("message") or "提交未完成"
        if (submitted.result or {}).get("submission_uncertain") and "核对官方作品列表" not in detail:
            detail = ("小麦正在核对官方记录；仅官方要求本人验证时需你操作，不会重复提交。" if automated
                      else "请本人在官方客户端核对历史提交结果；自动核验已停用，不会重复提交。") + detail
        if item.media.get("publication_hold") and "旧版已停发" not in detail:
            detail += "；此旧版已停发，保留历史提交记录"
        return _result("blocked", detail, submitted)
    if authorized and not automated:
        if not enabled:
            return _result('paused', '当前自动发布计划已暂停')
        return _result('blocked', publication_transport_state(platform).get('reason') or '已允许自动上传，但平台网络连接尚未恢复')
    if not automated:
        if not enabled:
            return _result("paused", "人工交付排期已暂停")
        if now < slot.due_at:
            return _result("waiting", "素材制作完成，等待排期到点交付")
        if now >= deadline(db, slot):
            return _result("missed", "已超过人工交付排期窗口，素材包保留，请重新排期后交付")
        if (item.media or {}).get("publication_hold"):
            return _result("blocked", "此版本已暂停交付，请先处理作品质检或版本问题")
        route = (item.brief or {}).get("distribution") or {}
        if route.get('policy') != CURRENT_DISTRIBUTION_POLICY or platform not in route.get('manual_platforms', []):
            return _result('blocked', '当前只交付小红书、快手人工素材；旧发行规则已停用')
        if route.get("day") != local_day(now, timezone_name):
            return _result("blocked", "分配日期与今天不符，请显式重新排期后交付")
        package = next((p for p in item.packages or [] if p.get("platform") == platform), None)
        if not _manual_package_ready(package, platform, route):
            return _result("waiting", "人工素材包尚未完整就绪")
        if prepared and prepared.status in {"queued", "running"}:
            return _result("blocked", "历史上传任务状态待本人核对；自动上传已停用", prepared)
        return _result("manual_ready", "素材包已备好，请在官方客户端人工发布；自动浏览、采集和发布已停用")
    if prepared and prepared.status in {"queued", "running"}:
        return _result("uploading", "正在上传视频", prepared)
    if not enabled:
        return _result("paused", "当前发行计划已暂停此平台")
    if now >= deadline(db, slot):
        run = db.get(FactoryRun, slot.run_id) if slot.run_id else None
        message = ("今日制作发布窗口已结束，保留作品" if run and run.trigger == CLOCK_TRIGGER else
                   "今日补发授权已到期，保留作品，未跨日自动补发" if catch_up_until(db, slot)
                   else "已超过发布时间 15 分钟，保留作品，不集中补发")
        return _result("missed", message)
    if prepared and prepared.status == "failed":
        return _result("blocked", "上传未完成，请检查任务结果后处理", prepared)
    if now < slot.due_at - PREPARE_LEAD:
        return _result("waiting", "等待提前上传")
    # Do not overwrite another video being edited or submitted in this browser.
    pending = db.query(FactoryPublication).filter(FactoryPublication.platform == platform,
        FactoryPublication.item_id != item.id, FactoryPublication.status.in_(["queued", "running"])).all()
    for other in pending:
        if publishing.refresh_job(db, other).status in {"queued", "running"}:
            return _result("blocked", "平台仍在处理上一条任务")
    state = publishing._connection_state(platform)
    if not state.get("authenticated"):
        message = ("请在官方窗口完成额外身份验证，保留当前会话" if state.get("state_code") == "needs_verification"
                   else "需要重新登录账号")
        return _result("blocked", message)
    if platform != "xiaohongshu" and not all(state.get("capabilities", {}).get(a) for a in ("prepare", "publish")):
        return _result("blocked", "账号已登录，上传与提交仍待联调")
    try:
        ensure_memory_available()
        if prepared and prepared.status == "prepared" and state.get("prepared_item_id") == item.id:
            if now < slot.due_at:
                return _result("prepared", "已提前上传，等待到点提交", prepared)
            job = publishing.begin_publication(db, item.id, "publish", platform)
            return _result("publishing", "已到发布时间，正在提交", job)
        job = publishing.begin_publication(db, item.id, "prepare", platform)
        return _result("uploading", "正在提前上传并填写发布信息", job)
    except (ValueError, RuntimeError, MemoryPressure) as exc:
        return _result("blocked", str(exc)[:300])


def advance_slot(db, slot, config, now):
    if slot.run_id:
        run = db.get(FactoryRun, slot.run_id)
        if run and (run.settings_snapshot or {}).get('distribution_policy') != CURRENT_DISTRIBUTION_POLICY:
            slot.status = 'cancelled'
            slot.results = {'policy': _result('cancelled', '旧发行规则已替换，历史作品不再自动上传')}
            db.commit()
            return
    if not slot.item_id and slot.run_id:
        item = db.query(FactoryItem).filter_by(run_id=slot.run_id, position=slot.position).first()
        if item:
            slot.item_id = item.id
            db.commit()
    item = db.get(FactoryItem, slot.item_id) if slot.item_id else None
    if item:
        route = (item.brief or {}).get("distribution") or {}
        if route.get("platform"):
            slot.platforms = [route["platform"]]
        elif not slot.platforms:
            slot.status = "waiting_media"
            slot.results = {"distribution": _result("waiting", "等待确定唯一发布平台")}
            db.commit()
            return
    if item is None or item.status != "completed":
        slot.status = "missed" if now >= deadline(db, slot) else "waiting_media"
        run = db.get(FactoryRun, slot.run_id or item.run_id) if slot.run_id or item else None
        error = (item.error if item else None) or (run.error if run else None)
        message = "制作未完成：" + error[:300] if error else "成片未就绪或未通过质检，未发布"
        slot.results = {p: _result(slot.status, message) for p in slot.platforms}
    else:
        # An explicit memory pause stops new publishing even if other clips are ready.
        paused = db.query(FactoryRun).filter_by(status="paused_memory").first() is not None
        results = {}
        for platform in slot.platforms:
            automatic = _automatic_slot(item, platform)
            enabled = (config.publish_enabled and not paused
                       and (platform != 'xiaohongshu' or config.auto_publish_xiaohongshu)
                       if automatic else config.manual_delivery_enabled)
            results[platform] = step_platform(db, slot, item, platform, now,
                                              enabled and platform in config.platforms, config.timezone)
        statuses = {r["status"] for r in results.values()}
        if statuses == {"submitted"}:
            slot.status = "submitted"
        elif statuses == {"manual_ready"}:
            slot.status = "manual_ready"
        elif statuses & {"uploading", "publishing"}:
            slot.status = "publishing"
        elif now >= deadline(db, slot):
            slot.status = "partial" if "submitted" in statuses else "missed"
        elif "blocked" in statuses:
            slot.status = "blocked"
        else:
            slot.status = "scheduled"
        slot.results = results
    db.commit()


def tick(db, config, now=None):
    if getattr(config, 'owner_request_only', False):
        if getattr(config, 'daily_fallback_enabled', False):
            from services.factory_daily_fallback import tick as fallback_tick
            return {'production': fallback_tick(db, config, now), 'slots_checked': 0}
        return {'production': {'status': 'waiting_owner_request'}, 'slots_checked': 0}
    now = now or datetime.now(ZoneInfo(config.timezone))
    if config.manual_delivery_enabled or config.publish_enabled or (config.production_on_release_clock and config.schedule_enabled):
        plan_slots(db, config, now)
        from services.factory_breaking_news import dispatch
        urgent = dispatch(db, config, now)
        production = urgent if urgent and urgent.get('run_id') else plan_production(db, config, now)
        from services.factory_weekly_papers import plan_weekly_papers
        plan_weekly_papers(db, config, now)
    else:
        production = {"status": "disabled"}
    slots = db.query(FactoryRelease).filter(FactoryRelease.status.notin_(FINAL),
        FactoryRelease.due_at <= utc(now) + PREPARE_LEAD).order_by(FactoryRelease.due_at).all()
    for slot in slots:
        if config.production_on_release_clock and not slot.run_id and len(slot.platforms) == 1 and slot.platforms[0] in config.platforms:
            if local_day(slot.nominal_at or slot.due_at, config.timezone) < now.date().isoformat():
                slot.status = 'missed'
                slot.results = {slot.platforms[0]: _result('missed', '开工时段已过，未启动制作')}
                db.commit()
            continue
        advance_slot(db, slot, config, utc(now))
    from services.factory_media_cleanup import cleanup_published_media
    return {"production": production, "slots_checked": len(slots),
            "local_cleanup": cleanup_published_media(db)}
