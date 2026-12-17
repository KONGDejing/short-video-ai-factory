"""Reclaim generated files after all intended submissions have official receipts."""
from collections import defaultdict
from datetime import datetime, timezone
import os
from pathlib import Path
import stat

from config import settings
from models.factory import FactoryEvent, FactoryItem, FactoryPublication, FactoryRelease, FactoryRun, FactoryWorkOrder


FLAG = 'remove_local_media_after_submission'
PLATFORMS = {'douyin', 'kuaishou'}
MEDIA_SUFFIXES = {'.mp4', '.webm', '.mov', '.mkv', '.mp3', '.wav', '.m4a', '.aac', '.flac', '.zip'}
MANUAL_OUTPUT_DIRS = {'materials', 'style-previews'}


def _file_path(value):
    path = Path(value)
    if path.parts[:1] == ('factory',):
        path = settings.STORAGE_DIR.resolve() / path
    return path if path.is_absolute() and path.suffix.lower() in MEDIA_SUFFIXES else None


def _resolved(path):
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _paths(record):
    """Only file fields count as references; prose and source URLs never do."""
    if isinstance(record, dict):
        for key, value in record.items():
            if (key == 'path' or key.endswith('_path')) and isinstance(value, str) and value:
                if p := _file_path(value):
                    yield p
            elif isinstance(value, (dict, list)):
                yield from _paths(value)
    elif isinstance(record, list):
        for entry in record:
            yield from _paths(entry)


def _original(item, items):
    visited = set()
    while origin := (item.brief or {}).get('origin_item_id'):
        if origin in visited or origin not in items:
            return None
        visited.add(origin)
        item = items[origin]
    return item.id


def _receipt(job, item):
    from services.factory_publishing import _valid_evidence

    result = job.result or {}
    from services.factory_submission_revision import submission_revision
    revision = submission_revision(item.media, job.platform)
    return (job.action == 'publish' and job.status == 'submitted' and job.platform in PLATFORMS
            and not result.get('submission_uncertain')
            and result.get('item_id', item.id) == item.id and result.get('platform', job.platform) == job.platform
            and (not revision or result.get('submission_revision') == revision)
            and _valid_evidence(job.platform, result.get('evidence')))


def _required_receipts(group, runs, jobs, slots, crosspost):
    receipts = {}
    planned_platforms = set()
    for item in group:
        run = runs[item.run_id]
        media = item.media or {}
        duration = media.get('duration')
        route = (item.brief or {}).get('distribution') or {}
        if (item.status != 'completed' or run.active_slot or run.status not in {'completed', 'partial'}
                or media.get('publication_hold') or media.get('cover_repair_pending')
                or run.settings_snapshot.get('production_kind') in {'weekly_papers', 'owner_longform'}
                or route.get('production_kind') == 'owner_longform'
                or type(duration) not in (int, float) or not 0 < duration <= 240):
            return {}
        targets = {p for slot in slots[item.id] if slot.status != 'cancelled' for p in slot.platforms}
        targets.update(job.platform for job in jobs[item.id] if job.action == 'publish')
        targets.update(p for p in (*PLATFORMS, 'xiaohongshu', 'bilibili') if route.get(f'{p}_selected') is True)
        if route.get('platform'):
            targets.add(route['platform'])
        declared = route.get('required_platforms', [])
        if not isinstance(declared, list) or any(not isinstance(p, str) or p not in PLATFORMS for p in declared):
            return {}
        planned_platforms.update(declared)
        if not targets or targets - PLATFORMS:
            return {}
        confirmed = {job.platform: job.id for job in jobs[item.id] if _receipt(job, item)}
        if targets - confirmed.keys() or any(
                job.status in {'queued', 'running'}
                or (job.result or {}).get('submission_uncertain')
                or (job.action == 'prepare' and job.status == 'prepared' and job.platform not in confirmed)
                for job in jobs[item.id]):
            return {}
        receipts[item.id] = confirmed
    if planned_platforms - {p for confirmed in receipts.values() for p in confirmed}:
        return {}
    if crosspost and crosspost.status not in {'cancelled', 'canceled'}:
        destination = (crosspost.evidence or {}).get('destination_item_id')
        platform = crosspost.key.split(':', 2)[1]
        if platform not in receipts.get(destination, {}):
            return {}
    return receipts


def _generated_paths(item, root):
    # Only the item's own renderer directories and explicitly registered
    # outputs in the manual production area qualify. Source libraries never do.
    directory = root / item.run_id / item.id
    output_dirs = [root / name for name in MANUAL_OUTPUT_DIRS]
    if (directory.parent.parent == root and directory.parent.name not in MANUAL_OUTPUT_DIRS | {'asset-library'}
            and directory == _resolved(directory)):
        output_dirs.append(directory)
        for folder, _, filenames in os.walk(directory, followlinks=False):
            for name in filenames:
                path = Path(folder) / name
                if path.suffix.lower() in MEDIA_SUFFIXES and not path.is_symlink():
                    yield path
    for record in [item.media or {}, *(item.packages or [])]:
        top_level = {k: v for k, v in record.items() if isinstance(v, str)}
        for path in _paths(top_level):
            if path == _resolved(path) and any(path.is_relative_to(parent) for parent in output_dirs):
                yield path


def _drop_paths(record, deleted):
    if isinstance(record, list):
        return [_drop_paths(entry, deleted) for entry in record]
    if isinstance(record, dict):
        return {key: _drop_paths(value, deleted) for key, value in record.items()
                if not ((key == 'path' or key.endswith('_path')) and isinstance(value, str)
                        and _file_path(value) in deleted)}
    return record


def cleanup_published_media(db, *, include_history=False, dry_run=False):
    """Apply the same eligibility rules to the scheduler and a historical sweep.

    The scheduler serializes sweeps using its existing tick lock. Each unlink is
    idempotent, so a process restart can reconcile the remaining files and URLs.
    """
    result = {'works': 0, 'files': 0, 'bytes': 0, 'deferred': 0}
    rows = db.query(FactoryItem, FactoryRun).join(FactoryRun, FactoryItem.run_id == FactoryRun.id).all()
    if not any((include_history or (item.media or {}).get(FLAG) is True)
               and not (item.media or {}).get('local_cleanup', {}).get('completed')
               for item, _ in rows):
        return result
    root = settings.STORAGE_DIR.resolve() / 'factory'
    if root != _resolved(root):
        return result
    items = {item.id: item for item, _ in rows}
    runs = {run.id: run for _, run in rows}
    groups, jobs, slots, references = (defaultdict(list) for _ in range(4))
    for item, _ in rows:
        if original := _original(item, items):
            groups[original].append(item)
        for path in _paths([item.media, item.packages, item.brief]):
            references[_resolved(path)].append(item.id)
        for path in _paths([(item.media or {}).get('preview'), (item.media or {}).get('realistic_revision')]):
            references[_resolved(path)].append(None)
    for run in runs.values():
        for path in _paths(run.sources):
            references[_resolved(path)].append(None)
    for job in db.query(FactoryPublication):
        jobs[job.item_id].append(job)
    for slot in db.query(FactoryRelease).filter(FactoryRelease.item_id.isnot(None)):
        slots[slot.item_id].append(slot)
    orders = {o.key: o for o in db.query(FactoryWorkOrder).filter_by(kind='owner_crosspost')}

    history_saved = False
    for original, group in groups.items():
        if all((item.media or {}).get('local_cleanup', {}).get('completed') for item in group):
            continue
        if not include_history and not any((item.media or {}).get(FLAG) is True for item in group):
            continue
        crosspost = (orders.get(f'owner-crosspost:douyin:{original}')
                     or orders.get(f'owner-crosspost:kuaishou:{original}'))
        receipts = _required_receipts(group, runs, jobs, slots, crosspost)
        if not receipts:
            continue
        # Only new deliveries that opted into storage use this extra check.
        # A transport error must neither remove the last copy nor re-post it.
        unconfirmed = [item for item in group
                       if (item.media or {}).get('output_store', {}).get('state') == 'pending']
        if unconfirmed and not dry_run:
            from services.factory_output_store import archive
            for item in unconfirmed:
                receipt = archive(root, item.run_id, item.id, (item.content or {}).get('title'),
                                  item.media, item.packages or [])
                if receipt and receipt.get('state') == 'verified':
                    item.media = {**item.media, 'output_store': receipt}
            db.commit()
        if any(item.media['output_store']['state'] != 'verified' for item in unconfirmed):
            result['deferred'] += 1
            continue
        paths = set().union(*(_generated_paths(item, root) for item in group))
        if not paths:
            continue
        if not dry_run and not history_saved:
            from services.factory_history_archive import archive_history
            archive_history(db)
            history_saved = True
        removed, reclaimed, count, deferred = set(), 0, 0, False
        for path in sorted(paths):
            try:
                info = path.lstat()
                if (not stat.S_ISREG(info.st_mode) or path != _resolved(path)
                        or not path.is_relative_to(root) or set(references[path]) - receipts.keys()):
                    deferred = True
                    continue
                if not dry_run:
                    path.unlink()
                count += 1
                reclaimed += info.st_size if info.st_nlink == 1 else 0
                removed.add(path)
            except FileNotFoundError:
                removed.add(path)
            except OSError:
                deferred = True
        result['files'] += count
        result['bytes'] += reclaimed
        result['deferred'] += int(deferred)
        result['works'] += int(bool(removed))
        if dry_run or not removed:
            continue
        previous = (items[original].media or {}).get('local_cleanup', {})
        summary = {'completed': not deferred, 'bytes': previous.get('bytes', 0) + reclaimed,
                   'files': previous.get('files', 0) + count,
                   'checked_at': datetime.now(timezone.utc).isoformat(),
                   'receipts': receipts}
        for item in group:
            item.media = {**_drop_paths(item.media or {}, removed), 'local_cleanup': summary}
            item.packages = _drop_paths(item.packages or [], removed)
        db.add(FactoryEvent(run_id=items[original].run_id, agent_id='publisher', stage='local_media_cleanup',
                            status='completed' if not deferred else 'warning',
                            message='已核验各目标平台回执并清理本地媒体',
                            detail={'item_id': original, **summary}))
        db.commit()
    return result
