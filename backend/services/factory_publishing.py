"""Durable publication jobs. Upload, submission and public visibility are distinct."""
import time
import fcntl
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy.exc import IntegrityError
from database import SessionLocal
from models.factory import FactoryItem, FactoryPublication, FactoryEvent, FactoryRun
from services.factory_resources import ensure_memory_available
from services.factory_distribution import guard_publication, RESERVATION_KEY
from services.factory_release_plan import AI_DISCLOSURE
from services.factory_platform_policy import require_automation
from services.factory_branding import require_compatible_credit, require_owner_attribution
from services.factory_delivery_video import require_douyin_title
from services.factory_footage_history import require_fresh_publication
from services.factory_originality import require_independent_news_edit
from services.factory_submission_revision import submission_revision

LOCK_DIRECTORY = Path(__file__).resolve().parents[2] / '.runtime'


def _platform_name(platform):
    if platform == "xiaohongshu":
        return "小红书"
    from services.creator_connector import PLATFORMS
    if platform not in PLATFORMS:
        raise ValueError("不支持的发布平台")
    return PLATFORMS[platform]["name"]


def _connection_state(platform):
    if platform == "xiaohongshu":
        from services.xiaohongshu_connector import connection_state
        return connection_state()
    from services.creator_connector import connection_state
    return connection_state(platform)


def _command_result(platform, command_id):
    if platform == "xiaohongshu":
        from services.xiaohongshu_connector import command_result
        return command_result(command_id)
    from services.creator_connector import command_result
    return command_result(platform, command_id)


def _submit_command(platform, action, payload):
    if platform == "xiaohongshu":
        from services.xiaohongshu_connector import submit_command
        return submit_command(action, payload)
    from services.creator_connector import submit_command
    return submit_command(platform, action, payload)


def _valid_evidence(platform, evidence):
    if platform != "xiaohongshu":
        from services.creator_connector import _valid_evidence as validate
        return validate(platform, evidence)
    # Preserve receipts already produced by the established XHS connector,
    # which validates the official response hostname before recording a note ID.
    kind = evidence.get("type") if isinstance(evidence, dict) else None
    if kind == "api_receipt":
        return bool(evidence.get("note_id"))
    if kind == "success_page":
        address = urlsplit(evidence.get("url", ""))
        return address.hostname == "creator.xiaohongshu.com" and "发布成功" in evidence.get("text", "")
    return False


def job_dict(job):
    return {"id": job.id, "item_id": job.item_id, "platform": job.platform,
            "action": job.action, "status": job.status, "result": job.result or {},
            "message": (job.result or {}).get("message", "平台任务已创建")}


def safe_to_retry(job):
    """Only explicit proof that no submit click occurred permits another attempt."""
    result = job.result or {}
    return (job.status == "failed" and result.get("submission_attempted") is False
            and not result.get("submission_uncertain"))


def _with_reservation(job, result):
    """Connector responses cannot erase or change our durable quota reservation."""
    result = {k: v for k, v in result.items() if k != RESERVATION_KEY}
    reservation = (job.result or {}).get(RESERVATION_KEY)
    if reservation:
        result[RESERVATION_KEY] = reservation
    return result


def refresh_job(db, job):
    if not job.command_id or job.status in {"submitted", "failed", "prepared"}:
        return job
    platform_name = _platform_name(job.platform)
    result = _command_result(job.platform, job.command_id)
    if not isinstance(result, dict):
        result = {"status": "failed", "submission_uncertain": job.action == "publish", "message": "平台返回状态无效，需核对实际结果"}
    item = db.get(FactoryItem, job.item_id)
    revision = submission_revision(item.media, job.platform) if item else 0
    if (revision and result.get('status') in {'prepared','submitted'}
            and result.get('submission_revision') != revision):
        result = {**result, 'status':'failed', 'submission_uncertain':job.action=='publish',
                  'message':'平台回执版本与当前修正版不一致，保留记录等待核对，不计为重新提交成功'}
    if result.get("status") == "submitted":
        evidence = result.get("evidence") or {}
        valid = _valid_evidence(job.platform, evidence)
        if result.get("platform") not in (None, job.platform) or result.get("item_id") not in (None, job.item_id):
            valid = False
        if not valid:
            result = {**result, "status": "failed", "submission_uncertain": True,
                      "message": "没有取得可核验的提交回执，请在平台核对结果；不会自动重复发布"}
    job.status, job.result = result.get("status", "failed"), _with_reservation(job, result)
    if job.status in {"prepared", "submitted", "failed"}:
        item = db.get(FactoryItem, job.item_id)
        if job.action == 'publish' and job.status == 'submitted' and job.platform in {'douyin', 'kuaishou'}:
            from services.factory_media_cleanup import FLAG
            item.media = {**(item.media or {}), FLAG: not item.media.get('cover_repair_pending', False)}
        packages = [dict(package) for package in item.packages or []]
        for package in packages:
            if package["platform"] != job.platform:
                continue
            package["published"] = False
            package["publication_job_id"] = job.id
            if job.status == "submitted":
                package["status"] = "submitted"
                package["submission_evidence"] = result.get("evidence", {})
            elif job.status == "prepared":
                package["status"] = "prepared"
            else:
                package["publication_error"] = result.get("message", "平台任务未完成")
        item.packages = packages
        if revision and job.action == 'publish' and job.platform in item.media.get('cover_replacements', {}):
            replacements = dict(item.media['cover_replacements'])
            replacements[job.platform] = {**replacements[job.platform], 'status': job.status, 'latest_job_id': job.id}
            item.media = {**item.media, 'cover_replacements': replacements}
        elif revision and job.action == 'publish':
            state = {**(item.media.get('caption_replacement') or {}), 'status':job.status,
                     'latest_job_id':job.id, 'latest_result':result}
            item.media = {**item.media, 'caption_replacement':state}
            from models.factory import FactoryWorkOrder
            work = db.get(FactoryWorkOrder, 'caption-replacement:'+item.id)
            if work:
                work.status = 'completed' if job.status == 'submitted' else 'in_progress'
                work.evidence = {**work.evidence, 'replacement_result':state}
        db.add(FactoryEvent(run_id=item.run_id, agent_id="publisher", stage="platform_submission",
            status="completed" if job.status in {"prepared", "submitted"} else "warning",
            message=f"{platform_name}：{result.get('message', job.status)}"))
    db.commit()
    return job


def begin_publication(db, item_id, action, platform="xiaohongshu"):
    _platform_name(platform)
    directory = LOCK_DIRECTORY
    directory.mkdir(mode=0o700, exist_ok=True)
    # Share the footage reservation lock across platforms: two different works
    # cannot both pass the history check before either queues its preparation.
    with (directory / "publication-footage.lock").open("a") as footage_lock, (directory / f"publication-{platform}.lock").open("a") as lock:
        try:
            fcntl.flock(footage_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("平台正在安排另一项操作，请稍后继续") from None
        return _begin_publication(db, item_id, action, platform)


def _begin_publication(db, item_id, action, platform):
    platform_name = _platform_name(platform)
    if action not in {"prepare", "publish"}:
        raise ValueError("不支持的发布操作")
    item = db.get(FactoryItem, item_id)
    if not item:
        raise ValueError("作品不存在")
    existing = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform, action=action).first()
    # Historical receipts and uncertain attempts are read-only and idempotent,
    # even after a platform becomes manual or the current route changes.
    if existing and ((action == "publish" and not safe_to_retry(existing))
                     or existing.status in {"queued", "running", "submitted"}):
        return existing
    require_automation(platform)
    from services.factory_service import get_config
    config = get_config(db)
    from services.factory_owner_workflow import require_approval
    require_approval(db, item, platform)
    if platform not in config.platforms:
        raise ValueError(f"{platform_name}已暂停短视频发布，不在当前发行计划中")
    if platform == 'xiaohongshu' and not config.auto_publish_xiaohongshu:
        raise ValueError('小红书自动发布当前已暂停')
    from services.factory_release_trial import require_live_trial
    require_live_trial(db, platform, item.id)
    if item.status != "completed" or not item.media.get("video_path"):
        raise ValueError("需要先完成视频制作、审核与平台素材包")
    if item.media.get("publication_hold"):
        raise ValueError(f"暂缓提交：{item.media['publication_hold']}")
    variant = next((p for p in item.packages or [] if p["platform"] == platform), None)
    if not variant:
        raise ValueError(f"缺少{platform_name}发布文案")
    submission = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform, action="publish").first()
    if action == "prepare" and submission and not safe_to_retry(submission):
        raise ValueError("该作品已有提交尝试，请先在平台核对结果，禁止重复发布")
    reuse_job = False
    if existing:
        refresh_job(db, existing)
        # A submission attempt is never blindly retried: it could already exist online.
        if (action == "publish" and not safe_to_retry(existing)) or existing.status in {"queued", "running", "submitted"}:
            return existing
        submission = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform, action="publish").first()
        if action == "prepare" and submission and not safe_to_retry(submission):
            raise ValueError("该作品已有提交尝试，请先在平台核对结果，禁止重复发布")
        if existing.status == "prepared" and _connection_state(platform).get("prepared_item_id") == item_id:
            return existing
        reuse_job = True
    # Model review must run before any write/reservation in this transaction:
    # its audited call counter is committed in a separate DB session.
    from services.factory_continuity import require_chapter_continuity
    require_chapter_continuity(item.media or {})
    require_independent_news_edit(item.media or {})
    from services.factory_topic_history import require_fresh_topic
    require_fresh_topic(db, item, platform)
    reservation = guard_publication(db, item, platform, action, timezone_name=config.timezone)
    run = db.get(FactoryRun, item.run_id)
    if platform == 'douyin' and (run.settings_snapshot.get('caption_safety_required')
                                or (item.media.get('quality') or {}).get('caption_safe_area_version')):
        from services.factory_caption_layout import require_caption_safety
        require_caption_safety(item.media, variant)
    from services.factory_montage import validate_publication_media
    from services.factory_papers import require_paper_publication
    from services.factory_team import editor_id
    validate_publication_media(item.media)
    history_check = require_fresh_publication(db, item, platform)
    item.media = {**item.media, 'quality': {**item.media.get('quality', {}),
                                         'history_reuse_check': history_check}}
    require_paper_publication(item.content, item.brief, item.media)
    if action == "publish":
        prepared = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform, action="prepare").first()
        if prepared:
            refresh_job(db, prepared)
        if not prepared or prepared.status != "prepared":
            raise ValueError("请先上传并准备这条视频，再提交发布")
    if action == "prepare":
        pending = db.query(FactoryPublication).filter(FactoryPublication.platform == platform,
            FactoryPublication.item_id != item_id, FactoryPublication.status.in_(["queued", "running"])).all()
        for other in pending:
            if refresh_job(db, other).status in {"queued", "running"}:
                raise ValueError("平台仍在处理另一条作品，不能覆盖上传页面")
        held = _connection_state(platform).get("prepared_item_id")
        if held and held != item_id:
            receipt = db.query(FactoryPublication).filter_by(item_id=held, platform=platform,
                action="publish", status="submitted").first()
            if receipt is None:
                raise ValueError("平台已有作品上传待发布或待核验，不能覆盖当前页面")
    state = _connection_state(platform)
    if not state.get("authenticated"):
        raise ValueError(f"请先在{platform_name}官方页面扫码并完成账号核验")
    if state.get("capabilities", {}).get(action) is not True:
        step = "上传" if action == "prepare" else "发布"
        raise ValueError(f"{platform_name}{step}页面尚未完成真实联调，未创建操作任务")
    ensure_memory_available()
    require_compatible_credit(platform, variant)
    if platform == 'douyin':
        if not variant.get('video_path'):
            raise ValueError('抖音必须使用平台最终成片')
        require_owner_attribution(variant)
        require_douyin_title(variant)
    elif (item.brief.get('distribution') or {}).get('release_plan') or platform == 'kuaishou':
        if not (variant.get('video_path') and variant.get('cover_path')):
            raise ValueError('必须使用平台最终成片与定稿封面')
        if platform == 'kuaishou' and item.media.get('editorial_cover'):
            from services.factory_cover_art import approved_editorial_cover
            poster_path, _ = approved_editorial_cover(item.media, item.id)
            if Path(variant['cover_path']).resolve() != poster_path:
                raise ValueError('快手发布包封面与本条定稿不一致，请重新打包')
    payload = {"item_id": item.id}
    revision = submission_revision(item.media, platform)
    if revision:
        payload['submission_revision'] = revision
    if action == "prepare":
        caption = variant.get("caption", "")
        tags = variant.get('tags', [])
        if platform == 'douyin':
            from services.factory_short_caption import compact_douyin_caption
            caption, tags = compact_douyin_caption(variant)
        elif platform in {'kuaishou', 'xiaohongshu'}:
            from services.factory_short_caption import compact_douyin_caption
            caption, tags = compact_douyin_caption(variant)
            # The compact caption already includes an AI label. Kuaishou
            # also uses original-source audio: never add a second blanket
            # declaration claiming that its narration was AI-generated.
            if platform == 'xiaohongshu':
                caption = f"{caption.rstrip()} {AI_DISCLOSURE}"
            if platform == 'kuaishou':
                tags = tags[:4]
        payload.update(video_path=variant.get("video_path") or item.media["video_path"],
                       title=variant["title"], caption=caption, tags=tags, ai_generated=True)
        if platform != 'douyin':
            payload['cover_path'] = variant.get('cover_path') or item.media['cover_path']
        from services.factory_publication_location import resolve_publication_location
        payload['publication_location'] = resolve_publication_location(item, run)
        if platform in ('douyin', 'kuaishou'):
            payload['allow_download'] = False
        if platform == 'douyin':
            payload['owner_attribution'] = (variant.get('delivery_quality') or {}).get('branding_signature')
        if platform in ('douyin', 'kuaishou'):
            cited = set((item.content or {}).get('source_ids') or (item.brief or {}).get('source_ids') or [])
            topic = (item.brief or {}).get(f'{platform}_hot_topic') or {}
            if platform == 'kuaishou' and topic.get('title'):
                payload['kuaishou_hot_topic'] = topic
            subjects = [topic.get('title'), (item.brief or {}).get('title')]
            subjects.extend(source.get('title') for source in run.sources or []
                            if source.get('id') in cited and source.get('kind') == 'news')
            payload['hotspot_subjects'] = [subject for subject in subjects if isinstance(subject, str) and subject.strip()][:6]
    job = existing if reuse_job else FactoryPublication(item_id=item_id, platform=platform, action=action)
    if reuse_job and action == "publish":
        db.add(FactoryEvent(run_id=item.run_id, agent_id="publisher", stage="platform_retry",
            status="info", message=f"{platform_name}：上次操作已确认未点击提交，重新准备后安全重试",
            detail={"previous_command_id": job.command_id, "previous_result": job.result}))
    job.status, job.result = "queued", {RESERVATION_KEY: reservation} if reservation else {}
    job.command_id = None
    if not reuse_job:
        db.add(job)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform, action=action).one()
    try:
        command = _submit_command(platform, action, payload)
        job.command_id, job.result = command["command_id"], _with_reservation(job, command)
        db.commit()
    except Exception as exc:
        job.status, job.result = "failed", _with_reservation(job, {"message": str(exc)[:500]})
        db.commit()
    return job


def auto_submit(item_id, run_id):
    from services.factory_service import check_cancel, emit
    from services.xiaohongshu_connector import connection_state, submit_command, command_result
    state = connection_state()
    if not state.get("authenticated"):
        # Reopen the retained profile, without bypassing any account verification.
        inspection = submit_command("inspect")
        for _ in range(90):
            check_cancel(run_id)
            if command_result(inspection["command_id"]).get("status") not in {"queued", "running"}:
                break
            time.sleep(1)
        state = connection_state()
    if not state.get("authenticated"):
        emit(run_id, "publisher", "platform_submission", "小红书尚未登录，已保留发布素材包，等待扫码接入", "warning")
        return
    for action in ("prepare", "publish"):
        check_cancel(run_id)
        emit(run_id, "publisher", "platform_submission", "正在上传小红书并准备发布表单" if action == "prepare" else "正在向小红书提交视频")
        with SessionLocal() as db:
            job_id = begin_publication(db, item_id, action).id
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            check_cancel(run_id)
            with SessionLocal() as db:
                job = refresh_job(db, db.get(FactoryPublication, job_id))
                status, message = job.status, (job.result or {}).get("message", "")
            if status in {"prepared", "submitted"}:
                break
            if status == "failed":
                raise RuntimeError(message or "平台操作未完成")
            time.sleep(2)
        else:
            raise RuntimeError("平台任务仍在执行，需核对结果后继续，未自动重复提交")
