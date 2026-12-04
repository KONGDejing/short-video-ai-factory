"""Small, media-free history retained across cleanup and configuration migration."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import uuid

from config import settings


def archive_path():
    return settings.STORAGE_DIR / 'factory/history-ledger.json'


def read_history(kind):
    path = archive_path()
    if not path.exists():
        return []
    # Corrupt history must not silently disable duplicate detection.
    data = json.loads(path.read_text())
    if data.get('version') != 1 or not isinstance(data.get(kind), list):
        raise ValueError('历史去重台账损坏，请先恢复台账')
    return data[kind]


def merge_history(kind, current, exclude=()):
    archived = {r['item_id']: r for r in read_history(kind) if r['item_id'] not in exclude}
    for row in current:
        if row['item_id'] in exclude:
            continue
        old = archived.get(row['item_id'], {})
        merged = {**old, **row}
        if kind == 'footage':
            # A legacy final may have been removed; its saved hash/windows still
            # locate the visual signature cache without the original MP4.
            for key in ('shots', 'assets', 'legacy_export', 'legacy_hashes'):
                merged[key] = row.get(key) or old.get(key) or (None if key == 'legacy_export' else [])
        archived[row['item_id']] = merged
    return list(archived.values())


def archive_history(db):
    from services.factory_footage_history import history_records, visual_history
    from services.factory_topic_history import topic_history

    footage = history_records(db)
    index, gaps = visual_history(footage)
    topics = topic_history(db)
    data = {'version': 1, 'saved_at': datetime.now(timezone.utc).isoformat(),
            'topics': topics, 'footage': footage, 'visual_gaps': gaps}
    path = archive_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False))
    temporary.chmod(0o600)
    os.replace(temporary, path)
    return {'topics': len(topics), 'footage': len(footage),
            'signatures': len(index.entries), 'visual_gaps': len(gaps)}
