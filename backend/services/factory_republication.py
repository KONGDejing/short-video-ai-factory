"""Explicit owner-confirmed replacement; retain the original jobs and ledger receipt."""
from copy import deepcopy
from datetime import datetime, timezone
import fcntl

from models.factory import FactoryEvent, FactoryItem, FactoryPublication, FactoryRelease, FactoryWorkOrder
from services import creator_connector as connector, factory_publishing as publishing
from services.factory_branding import require_owner_attribution
from services.factory_caption_layout import require_caption_safety
from services.factory_distribution import guard_publication, local_day
from services.factory_montage import validate_publication_media


def schedule_owner_confirmed_replacement(db, item_id, media, variant, due_at, *,
                                        owner_confirmed_withdrawn=False, confirmation='', official_withdrawal=None):
    """Operator-only action after owner authorization and an observed withdrawal.

    Same original and release slot; a revision gets its own connector ledger key.
    There is no deletion, login bypass, new daily original, or receipt erasure.
    """
    platform = variant.get('platform')
    observed = connector._valid_withdrawal_evidence(platform, official_withdrawal)
    if not confirmation.strip() or (owner_confirmed_withdrawn is not True and not observed):
        raise ValueError('需要账号本人明确确认已撤下旧作，不能自动重试')
    now = datetime.now(timezone.utc)
    if due_at.tzinfo is None or due_at <= now:
        raise ValueError('请指定有时区的未来重发时间')
    item = db.get(FactoryItem, item_id)
    if not item:
        raise ValueError('作品不存在')
    if local_day(due_at) != (item.brief.get('distribution') or {}).get('day'):
        raise ValueError('本次仅允许在同日原排期内替换，不自动跨日重发')
    if item.media.get('submission_revision'):
        raise ValueError('本条已有独立重发版本，请查看现有排期与回执，不重复安排')
    if platform not in connector.REPLACEMENT_MANAGE_PAGES:
        raise ValueError('本次替换仅针对抖音和快手')
    if platform == 'douyin':
        require_owner_attribution(variant)
    require_caption_safety(media, variant)
    validate_publication_media(media)
    publishing.require_automation(platform)
    publishing.LOCK_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    with (publishing.LOCK_DIRECTORY / f'publication-{platform}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        jobs = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform).all()
        old_publish = next((j for j in jobs if j.action == 'publish'), None)
        if (not old_publish or old_publish.status != 'submitted'
                or not publishing._valid_evidence(platform, old_publish.result.get('evidence'))):
            raise ValueError('旧提交缺少有效回执，保留原记录等待核对')
        old_package = next(p for p in item.packages if p['platform'] == platform)
        if observed and (official_withdrawal['item_id'] != item_id
                         or official_withdrawal['old_receipt_id'] != old_publish.id
                         or official_withdrawal['title'] != old_package.get('title')):
            raise ValueError('官方下架记录与旧投稿不一致，未安排重发')
        if db.query(FactoryPublication).filter(FactoryPublication.platform == platform,
                FactoryPublication.status.in_(['queued', 'running'])).first():
            raise ValueError('平台正在操作其他任务，请待当前操作结束后安排替换')
        held = connector.connection_state(platform).get('prepared_item_id')
        if held:
            raise ValueError('平台仍有已上传表单，不能覆盖；请先完成原任务')
        slot = db.query(FactoryRelease).filter_by(item_id=item_id).one()
        if slot.platforms != [platform]:
            raise ValueError('平台与待替换的发行记录不一致')
        origin = item.brief.get('origin_item_id')
        crosspost = db.get(FactoryWorkOrder, f'owner-crosspost:{platform}:{origin}') if origin else None
        if crosspost and crosspost.status == 'completed' and crosspost.evidence.get('destination_item_id') == item_id:
            crosspost.status = 'authorized'
        guard_publication(db, item, platform, 'prepare')
        ledger = connector._ledger(platform)
        previous = ledger.get(item_id, {})
        if (previous.get('status') != 'submitted'
                or previous.get('evidence') != old_publish.result.get('evidence')):
            raise ValueError('连接器旧回执与发布记录不一致，未安排重发')
        authorization = {'owner_confirmed_withdrawn': owner_confirmed_withdrawn is True, 'confirmation': confirmation.strip(),
                         'confirmed_at': now.isoformat(), 'submission_revision': 1,
                         'replacement_sha256': variant['delivery_quality']['delivery_sha256']}
        if observed:
            authorization['official_withdrawal'] = deepcopy(official_withdrawal)
        original = {'media': deepcopy(item.media),
                    'package': deepcopy(old_package),
                    'release': {'due_at': slot.due_at.isoformat(), 'status': slot.status,
                                'results': deepcopy(slot.results)}, 'authorization': authorization}
        for job in jobs:
            if job.action in {'prepare', 'publish'}:
                job.action += '_r0'
        db.flush()
        item.media = {**item.media, **deepcopy(media), 'submission_revision': 1,
                      'prior_submission': original,
                      'caption_replacement': {**authorization, 'status': 'scheduled',
                                              'scheduled_at': due_at.isoformat()}}
        replacement = {**deepcopy(variant), 'status': 'package_ready', 'published': False}
        for key in ('publication_job_id', 'submission_evidence', 'publication_error'):
            replacement.pop(key, None)
        item.packages = [replacement if p['platform'] == platform else p for p in item.packages]
        slot.due_at = due_at.astimezone(timezone.utc).replace(tzinfo=None)
        slot.jitter_seconds = int((slot.due_at-(slot.nominal_at or slot.due_at)).total_seconds())
        slot.status = 'scheduled'
        slot.results = {'replacement': {'status': 'scheduled', **authorization,
                                      'original_publish_job_id': old_publish.id}}
        work = db.get(FactoryWorkOrder, 'caption-replacement:'+item_id)
        if work:
            work.status = 'in_progress'
            work.evidence = {**work.evidence, **authorization, 'scheduled_at': due_at.isoformat()}
        db.add(FactoryEvent(run_id=item.run_id, agent_id='publisher', stage='owner_replacement',
            status='completed', message='旧作停止公开展示，修正版已重新排期；旧文件及回执保留。',
            detail={'item_id': item_id, 'due_at': due_at.isoformat(), **authorization}))
        # Authorization alone never sends a command. A crash before DB commit
        # retains the old canonical jobs, which still prevent another submit.
        previous = {**previous, 'replacement_authorization': authorization}
        connector._write(connector.platform_directory(platform) / 'submissions.json',
                         {**ledger, item_id: previous})
        db.commit()
        return slot


def replace_unsubmitted_owner_voice(db, item_id, media, variant, *, owner_approved=False):
    """Atomically swap a validated voice export before any canonical upload.

    Preserve fallback files and withdrawn-work receipts. Revision authorization
    is rebound only while its new ledger key has never been attempted.
    """
    if owner_approved is not True:
        raise ValueError('需要本人确认新音色，未替换成片')
    item = db.get(FactoryItem,item_id)
    if not item or item.status != 'completed' or variant.get('platform') != 'douyin':
        raise ValueError('只能替换已完成的待发布抖音成片')
    if (media.get('voice_profile') != 'owner_clone'
            or media.get('tts_engine') != 'cosyvoice2-owner-reference'
            or not 135 <= float(media.get('duration',0)) <= 165):
        raise ValueError('本人音色或约150秒时长未通过验收')
    from services.factory_voice import selected_owner_voice
    selected = selected_owner_voice(db)
    if (not selected or selected['voice_name'] != media.get('voice_name')
            or selected['voice_reference_sha256'] != media.get('voice_reference_sha256')):
        raise ValueError('成片与本人当前确认的音色录音不一致')
    require_owner_attribution(variant)
    require_caption_safety(media,variant)
    validate_publication_media(media)
    publishing.require_automation('douyin')
    publishing.LOCK_DIRECTORY.mkdir(mode=0o700,exist_ok=True)
    with (publishing.LOCK_DIRECTORY/'publication-douyin.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if db.query(FactoryPublication).filter(FactoryPublication.item_id==item_id,
                FactoryPublication.platform=='douyin',FactoryPublication.action.in_(['prepare','publish'])).first():
            raise ValueError('本条已有上传或提交任务，不能覆盖绑定成片')
        if db.query(FactoryPublication).filter(FactoryPublication.platform=='douyin',
                FactoryPublication.status.in_(['queued','running'])).first():
            raise ValueError('平台仍在执行其他任务，待当前操作结束后再切换')
        if connector.connection_state('douyin').get('prepared_item_id')==item_id:
            raise ValueError('本条官方上传表单已绑定旧文件，未替换')
        slot=db.query(FactoryRelease).filter_by(item_id=item_id).one()
        if slot.status not in {'scheduled','waiting_media','blocked'}:
            raise ValueError('本条没有有效的待发布排期，需先重新安排时间')
        guard_publication(db,item,'douyin','prepare')
        ledger=connector._ledger('douyin')
        revision=item.media.get('submission_revision',0)
        key=f'{item_id}:r{revision}' if revision else item_id
        if key in ledger:
            raise ValueError('当前版本已有提交尝试，禁止用换声覆盖记录')
        old_media=deepcopy(item.media)
        old_package=deepcopy(next(p for p in item.packages if p['platform']=='douyin'))
        if revision:
            original=ledger.get(item_id,{})
            auth=original.get('replacement_authorization') or {}
            if (not connector.replacement_withdrawal_confirmed('douyin', item_id, auth)
                    or auth.get('submission_revision') != revision):
                raise ValueError('撤下旧作的重发授权不完整，未替换')
            auth={**auth,'previous_replacement_sha256':auth.get('replacement_sha256'),
                  'replacement_sha256':variant['delivery_quality']['delivery_sha256'],
                  'owner_voice_approved_at':datetime.now(timezone.utc).isoformat()}
            connector._write(connector.platform_directory('douyin')/'submissions.json',
                             {**ledger,item_id:{**original,'replacement_authorization':auth}})
        history=list(old_media.get('voice_revisions') or [])
        history.append({'previous_audio_path':old_media.get('audio_path'),
                        'previous_video_path':old_media.get('video_path'),'previous_package':old_package})
        updated={**old_media,**deepcopy(media),'publication_hold':None,
                 'voice_revisions':history,'pending_owner_voice':{'status':'completed','owner_approved':True}}
        if revision:
            updated['caption_replacement']={**updated.get('caption_replacement',{}),**auth}
        item.media=updated
        item.packages=[deepcopy(variant) if p['platform']=='douyin' else p for p in item.packages]
        db.add(FactoryEvent(run_id=item.run_id,agent_id='reviewer',stage='owner_voice_delivery',status='completed',
            message='本人确认的音色版已完成配音、字幕和镜头同步验收，换入待发布成片；原版文件与历史回执保留。',
            detail={'item_id':item_id,'duration':media['duration'],'voice_name':media['voice_name']}))
        db.commit()
        return item


def authorize_cover_replacement(db, item_id, platform, cover_path, *, confirmation, official_withdrawal):
    """Cover-only repair after observed removal; keep other platforms untouched.

    Works for manual multi-platform items without a scheduled release slot.
    This authorizes a new ledger revision; it does not submit anything itself.
    """
    if platform == 'douyin':
        raise ValueError('抖音沿用视频画面，不支持独立封面重发')
    return _authorize_platform_replacement(db, item_id, platform, cover_path, confirmation,
                                           official_withdrawal)


def authorize_douyin_title_replacement(db, item_id, revision, *, confirmation, official_withdrawal):
    """Owner-requested recut with an embedded title, never a standalone poster."""
    if revision.get('platform') != 'douyin' or not revision.get('cover_path'):
        raise ValueError('需要提供抖音修正版及其第 0 帧')
    return _authorize_platform_replacement(db, item_id, 'douyin', revision['cover_path'],
                                           confirmation, official_withdrawal, revision)


def _authorize_platform_replacement(db, item_id, platform, cover_path, confirmation,
                                    official_withdrawal, revision=None):
    from pathlib import Path
    from PIL import Image
    from services.factory_branding import file_sha256
    from services.factory_submission_revision import submission_revision

    if (not confirmation.strip() or platform not in connector.REPLACEMENT_MANAGE_PAGES
            or not connector._valid_withdrawal_evidence(platform, official_withdrawal)):
        raise ValueError('需要明确的换封面授权和官方下架证据')
    cover = Path(cover_path).resolve(strict=True)
    with Image.open(cover) as image:
        image.verify()
    publishing.require_automation(platform)
    publishing.LOCK_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    with (publishing.LOCK_DIRECTORY / f'publication-{platform}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        item = db.get(FactoryItem, item_id)
        if not item or item.status != 'completed':
            raise ValueError('仅允许替换已完成成片的封面')
        if submission_revision(item.media, platform):
            raise ValueError('已有重发版本，不重复授权')
        jobs = db.query(FactoryPublication).filter_by(item_id=item_id, platform=platform).all()
        old = next((j for j in jobs if j.action == 'publish'), None)
        package = next((p for p in item.packages if p['platform'] == platform), None)
        if (not old or old.status != 'submitted' or not package
                or not publishing._valid_evidence(platform, old.result.get('evidence'))):
            raise ValueError('旧作缺少有效提交回执')
        if (official_withdrawal['item_id'] != item_id
                or official_withdrawal['old_receipt_id'] != old.id
                or official_withdrawal['title'] != package.get('title')):
            raise ValueError('下架证据与原作品不一致')
        if db.query(FactoryPublication).filter(FactoryPublication.platform == platform,
                FactoryPublication.status.in_(['queued', 'running'])).first():
            raise ValueError('平台仍有正在执行的投稿任务')
        if connector.connection_state(platform).get('prepared_item_id'):
            raise ValueError('平台仍有待提交的上传表单')
        replacement = deepcopy(package)
        if revision is not None:
            from services.factory_delivery_video import require_douyin_title
            from services.factory_owner_workflow import POLICY
            if ((item.brief.get('distribution') or {}).get('policy') != POLICY
                    or revision.get('old_receipt_title') != package.get('title')
                    or item.media.get('publication_hold')):
                raise ValueError('抖音标题修正必须对应原双平台作品且无其他发布阻塞')
            replacement.update({k: deepcopy(revision[k]) for k in
                                ('video_path', 'cover_design', 'delivery_quality')})
            quality = replacement['delivery_quality']
            require_owner_attribution(replacement)
            require_douyin_title(replacement)
            require_caption_safety({'quality': quality}, replacement)
            if (quality['opening_title']['preview_sha256'] != file_sha256(cover)
                    or quality.get('passed') is not True or quality.get('audio_preserved') is not True
                    or quality.get('identical_decoded_frames_total') != 0
                    or (quality.get('chapter_continuity') or {}).get('passed') is not True
                    or quality['chapter_continuity'].get('video_sha256') != quality['delivery_sha256']
                    or quality['delivery_sha256'] == package['delivery_quality']['delivery_sha256']):
                raise ValueError('抖音标题修正版与首帧、音轨或连续性验收不一致')
        video_hash = file_sha256(replacement['video_path'])
        if video_hash != (replacement.get('delivery_quality') or {}).get('delivery_sha256'):
            raise ValueError('成片必须保持审核版本')
        ledger = connector._ledger(platform)
        previous = ledger.get(item_id, {})
        if previous.get('status') != 'submitted' or previous.get('evidence') != old.result.get('evidence'):
            raise ValueError('连接器回执与原投稿记录不一致')
        auth = {'confirmation': confirmation.strip(), 'confirmed_at': datetime.now(timezone.utc).isoformat(),
                'submission_revision': 1, 'replacement_sha256': video_hash,
                'official_withdrawal': deepcopy(official_withdrawal)}
        if revision is None:
            auth['replacement_cover_sha256'] = file_sha256(cover)
            from services.factory_cover_art import approved_editorial_cover
            poster = approved_editorial_cover(item.media, item_id)
            replacement['cover_design'] = poster[1] if poster and poster[0] == cover else {
                'kind': 'owner_approved_cover', 'sha256': file_sha256(cover)}
        else:
            auth['kind'] = 'embedded_title'
            auth['original_sha256'] = package['delivery_quality']['delivery_sha256']
            # Keep the other platform's package, approval and receipt intact.
            item.media = {**item.media, 'quality': quality, 'video_path': replacement['video_path'],
                          'visual_sources': deepcopy(revision['visual_sources']), 'edl_path': revision['edl_path'],
                          'fingerprint': video_hash, 'cover_path': str(cover), 'local_cleanup': {}}
        for job in jobs:
            if job.action in {'prepare', 'publish'}:
                job.action += '_r0'
        db.flush()
        replacement.update(cover_path=str(cover), status='package_ready', published=False)
        for key in ('publication_job_id', 'submission_evidence', 'publication_error'):
            replacement.pop(key, None)
        item.packages = [replacement if p['platform'] == platform else p for p in item.packages]
        item.media = {**item.media,
                      'platform_submission_revisions': {**item.media.get('platform_submission_revisions', {}), platform: 1},
                      'cover_replacements': {**item.media.get('cover_replacements', {}),
                          platform: {'authorization': auth, 'original_package': deepcopy(package), 'old_receipt_id': old.id}}}
        db.add(FactoryEvent(run_id=item.run_id, agent_id='publisher', stage='owner_cover_replacement',
            status='completed', message=('已撤下抖音旧作，授权重发首帧带标题的修正版。' if revision else
                                         '官方已撤下旧作，授权用定稿封面重发；保留原回执和其他平台记录。'),
            detail={'item_id': item_id, 'platform': platform, 'old_receipt_id': old.id}))
        connector._write(connector.platform_directory(platform) / 'submissions.json',
                         {**ledger, item_id: {**previous, 'replacement_authorization': auth}})
        db.commit()
        return replacement
