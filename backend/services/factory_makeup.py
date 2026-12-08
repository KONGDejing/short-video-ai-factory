"""Date-bound release exceptions recorded by the owner."""
from datetime import date, timedelta, timezone
from zoneinfo import ZoneInfo

from models.factory import FactoryItem, FactoryPublication, FactoryRelease, FactoryWorkOrder


def authorized_owner_compilation(db, item, platform, release_day):
    """A named, reviewed compilation may revisit a topic, never bypass footage QC."""
    from pathlib import Path
    from services.factory_branding import file_sha256
    from services.factory_media import _probe
    if platform not in {'douyin', 'kuaishou'}:
        return False
    order = db.get(FactoryWorkOrder, f'owner-compilation:{item.id}')
    if not order or order.kind != 'owner_compilation' or order.status != 'authorized':
        return False
    evidence, media, review = order.evidence or {}, item.media or {}, item.review or {}
    if (evidence.get('day') != release_day or evidence.get('item_id') != item.id
            or evidence.get('platform') != platform or not str(evidence.get('owner_request') or '').strip()
            or media.get('renderer_kind') != 'official_news_chapter_compilation'
            or review.get('approved') is not True):
        return False
    try:
        video, edl = Path(media['video_path']), Path(media['edl_path'])
        duration = float(_probe(video)['format']['duration'])
        # Older airshow orders require >=5 minutes. A later owner-reviewed
        # compilation may explicitly approve a different, file-bound duration.
        approved_duration = evidence.get('owner_reviewed_duration_seconds')
        duration_ok = duration >= 300
        if approved_duration is not None:
            import math
            duration_ok = (type(approved_duration) in (int, float)
                           and math.isfinite(approved_duration) and approved_duration > 0
                           and review.get('owner_reviewed_duration_seconds') == approved_duration
                           and abs(duration - approved_duration) <= 0.1)
        return bool(duration_ok
                    and file_sha256(video) == evidence['video_sha256'] == review['delivery_sha256']
                    and file_sha256(edl) == evidence['edl_sha256'])
    except (OSError, ValueError, TypeError, KeyError):
        return False


def authorized_owner_extra(db, item, platform, release_day, *, include_completed=False):
    """A dated, item-specific owner request can add one post beyond routine quotas."""
    if platform not in {'douyin', 'kuaishou'}:
        return False
    order = db.get(FactoryWorkOrder, f'owner-extra:{platform}:{item.id}')
    statuses = {'authorized', 'completed'} if include_completed else {'authorized'}
    if not order or order.kind != 'owner_extra' or order.status not in statuses:
        return False
    evidence = order.evidence or {}
    return bool(evidence.get('day') == release_day
                and evidence.get('item_id') == item.id
                and evidence.get('platform') == platform
                and isinstance(evidence.get('owner_request'), str)
                and evidence['owner_request'].strip())


def authorized_owner_crosspost(db, item, platform, release_day, *, include_completed=False):
    """Permit one named destination after the other platform accepted the original."""
    from services.factory_publishing import _valid_evidence

    origin_id = (item.brief or {}).get('origin_item_id')
    source_platform = {'douyin': 'kuaishou', 'kuaishou': 'douyin'}.get(platform)
    if not source_platform or not origin_id or origin_id == item.id:
        return False
    order = db.get(FactoryWorkOrder, f'owner-crosspost:{platform}:{origin_id}')
    statuses = {'authorized', 'completed'} if include_completed else {'authorized'}
    if not order or order.kind != 'owner_crosspost' or order.status not in statuses:
        return False
    evidence = order.evidence or {}
    if evidence.get('day') != release_day or evidence.get('destination_item_id') != item.id:
        return False
    receipt_id = evidence.get('source_receipt_id')
    receipt = db.get(FactoryPublication, receipt_id) if receipt_id else None
    if (not receipt or receipt.item_id != origin_id or receipt.platform != source_platform
            or receipt.action != 'publish' or receipt.status != 'submitted'
            or not _valid_evidence(source_platform, (receipt.result or {}).get('evidence') or {})):
        return False
    origin = db.get(FactoryItem, origin_id)
    fingerprint = (item.media or {}).get('fingerprint')
    return bool(origin and fingerprint and (origin.media or {}).get('fingerprint') == fingerprint)


def authorized_makeup(db, run, release_day):
    """Return the source day and cap for a release explicitly named by the owner."""
    if run.target_count != 1:
        return None
    order = db.get(FactoryWorkOrder, f"douyin-makeup:{release_day}")
    if not order or order.kind != "douyin_makeup" or order.status != "authorized":
        return None
    evidence = order.evidence or {}
    release_ids = evidence.get("release_ids")
    if (evidence.get("day") != release_day or not isinstance(release_ids, list)
            or not all(isinstance(identifier, str) for identifier in release_ids)
            or not 5 <= len(release_ids) <= 8 or len(set(release_ids)) != len(release_ids)):
        return None
    source_day = (run.settings_snapshot or {}).get("production_day")
    previous_day = (date.fromisoformat(release_day) - timedelta(days=1)).isoformat()
    if source_day not in (previous_day, release_day):
        return None
    zone = ZoneInfo(run.settings_snapshot.get("timezone", "Asia/Shanghai"))
    for slot in db.query(FactoryRelease).filter_by(run_id=run.id).filter(FactoryRelease.id.in_(release_ids)):
        due_day = slot.due_at.replace(tzinfo=timezone.utc).astimezone(zone).date().isoformat()
        if slot.platforms == ["douyin"] and slot.status != "cancelled" and due_day == release_day:
            return source_day, len(release_ids)
    return None
