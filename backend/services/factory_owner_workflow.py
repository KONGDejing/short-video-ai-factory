"""Owner-sized preview batches. A reviewed master is shared by both accounts."""
import hashlib
from datetime import datetime, timezone
from pathlib import Path

from models.factory import FactoryConfig, FactoryItem, FactoryRun

POLICY = 'owner-preview-crosspost-v1'
PLATFORMS = ('douyin', 'kuaishou')


def requested_only(db):
    config = db.get(FactoryConfig, 1)
    return bool(config and config.owner_request_only)


def is_owner_batch(run):
    return bool(run and (run.settings_snapshot or {}).get('distribution_policy') == POLICY)


def assign(db, run, day):
    from services.factory_team import editor_id
    routes = {}
    for item in db.query(FactoryItem).filter_by(run_id=run.id):
        if item.status == 'deferred':
            continue
        route = {'policy': POLICY, 'day': day, 'editor_id': editor_id(item),
                 'required_platforms': list(PLATFORMS), 'manual_platforms': [],
                 'douyin_selected': True, 'kuaishou_selected': True,
                 'approval_required': True}
        item.brief = {**(item.brief or {}), 'distribution': route}
        routes[item.id] = route
    return routes


def master_hash(item):
    """Bind approval to the actual bytes of the same master on both accounts."""
    paths = []
    for platform in PLATFORMS:
        package = next((p for p in item.packages or [] if p.get('platform') == platform), None)
        if not package or not package.get('video_path'):
            raise ValueError('需要先生成抖音与快手共用的同一成片')
        path = Path(package['video_path'])
        if not path.is_file():
            raise ValueError('待审成片不存在')
        paths.append(path)
    digests = set()
    for path in set(paths):
        with path.open('rb') as stream:
            digests.add(hashlib.file_digest(stream, 'sha256').hexdigest())
    if len(digests) != 1:
        raise ValueError('两个平台的视频文件内容不同，请先统一成片')
    return digests.pop()


def approve_preview(db, item, *, expected_sha256):
    run = db.get(FactoryRun, item.run_id)
    if not is_owner_batch(run) or item.status != 'completed' or not (item.review or {}).get('approved'):
        raise ValueError('作品尚未完成制作和质量审核')
    digest = master_hash(item)
    if digest != expected_sha256:
        raise ValueError('成片已经变化，请重新预览后确认')
    item.media = {**(item.media or {}), 'owner_preview_approval': {
        'approved': True, 'sha256': digest, 'platforms': list(PLATFORMS),
        'at': datetime.now(timezone.utc).isoformat()}}
    # A preview approval only clears its own hold, never an unrelated QC hold.
    if item.media.get('publication_hold') == '等待用户预览确认':
        item.media = {**item.media, 'publication_hold': None}
    db.commit()
    return item.media['owner_preview_approval']


def require_approval(db, item, platform):
    run = db.get(FactoryRun, item.run_id)
    if not is_owner_batch(run):
        return False
    route = (item.brief or {}).get('distribution') or {}
    approval = (item.media or {}).get('owner_preview_approval') or {}
    if approval.get('basis') == 'daily_fallback':
        from services.factory_daily_fallback import authorized
        if not authorized(db, run):
            raise ValueError('每日保底自动投稿已停用或授权不匹配')
    if (platform not in PLATFORMS or route.get('policy') != POLICY
            or set(route.get('required_platforms', [])) != set(PLATFORMS)
            or approval.get('approved') is not True
            or set(approval.get('platforms', [])) != set(PLATFORMS)):
        raise ValueError('先由用户预览确认，再将同一成片提交抖音和快手')
    auth = ((item.media.get('cover_replacements') or {}).get(platform) or {}).get('authorization') or {}
    if platform == 'douyin' and auth.get('kind') == 'embedded_title':
        from services.creator_connector import replacement_withdrawal_confirmed
        from services.factory_submission_revision import submission_revision
        from services.factory_branding import file_sha256
        path = next((p.get('video_path') for p in item.packages if p['platform'] == platform), None)
        if (not auth.get('confirmation') or not approval.get('sha256')
                or auth.get('original_sha256') != approval.get('sha256')
                or auth.get('submission_revision') != 1 or submission_revision(item.media, platform) != 1
                or not replacement_withdrawal_confirmed(platform, item.id, auth)
                or not path or not Path(path).is_file() or file_sha256(path) != auth.get('replacement_sha256')):
            raise ValueError('抖音首帧标题修正版与撤下记录或重发授权不一致')
    elif approval.get('sha256') != master_hash(item):
        raise ValueError('成片与用户确认的版本不一致，请重新预览')
    # Preserve same-platform duplicate protection; another item's receipt is
    # never a license to reuse it as a new original.
    if (item.brief or {}).get('origin_item_id'):
        raise ValueError('本模式只提交本条原创，不复制历史作品任务')
    return True


def reservation(db, item, platform, action, now, timezone_name):
    from services.factory_distribution import local_day
    from services.factory_team import editor_id
    require_approval(db, item, platform)
    return {'policy': POLICY, 'day': local_day(now, timezone_name),
            'editor_id': editor_id(item), 'timezone': timezone_name,
            'reserved_at': now.isoformat(), 'action': action}
