"""Keep published footage out of new works, even after local exports are deleted.

The source ledger is the durable publication DB plus retained EDLs/manifests.
Used source files are conservatively retired in their entirety. Small visual
signatures supplement identity checks for renamed/transcoded/cropped copies;
they are sampled similarity checks, not a guarantee for arbitrary transforms.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import uuid
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from config import settings
from models.factory import FactoryItem, FactoryPublication, FactoryRun
from services.factory_branding import file_sha256
from services.factory_resources import ensure_memory_available

VERSION = 1
CACHE = settings.STORAGE_DIR / 'factory/footage-history'
SAMPLE_FPS = 2


class FootageReuse(ValueError):
    pass


def _json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return default


def _identity(url):
    if not isinstance(url, str) or not url.startswith(('https://', 'http://')):
        return ''
    u = urlsplit(url)
    if (u.netloc.lower() == 'content-static.cctvnews.cctv.com'
            and u.path == '/snow-book/index.html'):
        # This verified CCTV H5 route serves distinct stories by item_id.
        # Only that identifier is meaningful here: tracking, signatures, and
        # unrelated v/id parameters must not create a new footage identity.
        values = [v for k, v in parse_qsl(u.query, keep_blank_values=True) if k == 'item_id']
        if any(not re.fullmatch(r'[0-9]{1,32}', value) or int(value) == 0 for value in values):
            raise ValueError('央视H5来源的item_id无效，无法核验素材历史')
        identifiers = {str(int(value)) for value in values}
        if len(identifiers) > 1:
            raise ValueError('央视H5来源包含多个不同item_id，无法核验素材历史')
        query = [('item_id', next(iter(identifiers)))] if identifiers else []
    else:
        # Preserve known content identifiers elsewhere; do not globally accept
        # arbitrary item_id parameters as a way around source retirement.
        query = [(k, v) for k, v in parse_qsl(u.query) if k.lower() in {'v', 'id', 'bvid', 'aid', 'vid'}]
    return urlunsplit(('https', u.netloc.lower(), u.path.rstrip('/'), urlencode(sorted(query)), ''))


def _plan(media):
    value = _json(media.get('edl_path'))
    if isinstance(value, dict):
        value = value.get('shots')
    return value if isinstance(value, list) else []


def _assets(media):
    manifest = _json(media.get('visual_manifest_path'), {})
    assets = manifest if isinstance(manifest, list) else manifest.get('assets', [])
    return [a for a in [*assets, *(media.get('visual_sources') or [])] if isinstance(a, dict)]


def _library_paths():
    paths = {}
    for meta in (settings.STORAGE_DIR / 'factory/asset-library').glob('*.json'):
        data = _json(meta, {})
        if isinstance(data, dict) and data.get('sha256') and data.get('path'):
            paths[data['sha256']] = data['path']
    return paths


def history_records(db, *, exclude=()):
    """Uncertain submissions and in-flight reservations also consume footage."""
    rows = db.query(FactoryPublication).filter(FactoryPublication.platform.in_(['douyin', 'kuaishou'])).all()
    ids = {j.item_id for j in rows if j.item_id not in exclude and
           (j.status in {'submitted', 'queued', 'running', 'prepared'} or (j.result or {}).get('submission_uncertain'))}
    records = []
    for item in db.query(FactoryItem).filter(FactoryItem.id.in_(ids)).all() if ids else []:
        media = item.media or {}
        assets = _assets(media)
        plan = _plan(media)
        run = db.get(FactoryRun, item.run_id)
        # Hand-edited excerpts may keep provenance in the run rather than a manifest.
        for source in (run.sources or []) if run else []:
            if source.get('source_path'):
                assets.append({'path': source['source_path'], 'source_url': source.get('url'),
                               'sha256': source.get('sha256'), 'id': source.get('id')})
        # Legacy long forms still have their final video. Fingerprint its visible
        # pictures, without claiming to have reconstructed their missing EDL.
        fallback = None
        if not plan and media.get('video_path') and Path(media['video_path']).is_file():
            fallback = {'path': media['video_path'], 'sha256': file_sha256(media['video_path']),
                        'start': 0, 'end': media.get('duration', 0)}
        records.append({'item_id': item.id, 'title': item.content.get('title') or item.brief.get('title'),
                        'fingerprint': media.get('fingerprint'), 'shots': plan, 'assets': assets,
                        'legacy_export': fallback, 'legacy_hashes': media.get('asset_sha256') or []})
    from services.factory_history_archive import merge_history
    return merge_history('footage', records, exclude)


def _source_identity(record):
    hashes = {s.get('source_sha256') for s in record['shots'] if s.get('source_sha256')}
    urls = {_identity(s.get('source_url')) for s in record['shots']}
    for a in record['assets']:
        if a.get('sha256'): hashes.add(a['sha256'])
        urls.update(_identity(a.get(k)) for k in ('url', 'source_url', 'reference_source_url'))
    old = record.get('legacy_hashes')
    if isinstance(old, str): hashes.add(old)
    elif isinstance(old, list): hashes.update(x for x in old if isinstance(x, str))
    elif isinstance(old, dict): hashes.update(x for x in old.values() if isinstance(x, str))
    return hashes, urls - {''}


def identity_conflict(asset, records):
    urls = {_identity(asset.get(k)) for k in ('url', 'source_url', 'reference_source_url')} - {''}
    for row in records:
        hashes, used_urls = _source_identity(row)
        if asset.get('sha256') in hashes or urls & used_urls:
            return {'item_id': row['item_id'], 'title': row['title'], 'method': 'retired_source_hash_or_origin'}
    return None


def _merge(windows):
    result = []
    for start, end in sorted(windows):
        if end <= start: continue
        if result and start <= result[-1][1] + .01:
            result[-1][1] = max(result[-1][1], end)
        else: result.append([float(start), float(end)])
    return result


def _fingerprints(frames):
    import numpy as np
    from PIL import Image
    from scipy.fft import dctn
    result = set()
    for frame in frames:
        # Full picture plus a central crop catch common reframing. Arbitrary
        # reframing is not guaranteed; original identities remain the first gate.
        for pic in (frame, frame[5:49, 10:86]):
            if float(pic.std()) < 8: continue
            small = np.asarray(Image.fromarray(pic).resize((32, 32)), dtype=np.float32)
            freq = dctn(small, norm='ortho')[:8, :8].reshape(-1)
            bits = freq > np.median(freq[1:]);bits[0] = False
            ph = int.from_bytes(np.packbits(bits).tobytes(), 'big')
            dh = np.asarray(Image.fromarray(pic).resize((9, 8)))
            dh = int.from_bytes(np.packbits(dh[:, 1:] > dh[:, :-1]).tobytes(), 'big')
            result.add((ph, dh))
    return sorted(result)


def signatures(path, digest, windows):
    """Persist tiny, source-bound signatures outside generated-media cleanup."""
    key = hashlib.sha256(json.dumps([VERSION, digest, windows], sort_keys=True).encode()).hexdigest()
    cache = CACHE / (key + '.json')
    cached = _json(cache)
    if isinstance(cached, dict) and cached.get('source_sha256') == digest and cached.get('windows') == windows:
        return [tuple(map(int, pair)) for pair in cached['signatures']]
    path = Path(path) if path else None
    if not path or not path.is_file():
        raise ValueError('历史原片和画面指纹均缺失')
    ensure_memory_available()
    if file_sha256(path) != digest:
        raise ValueError('素材原文件指纹变化，需重新核验')
    import numpy as np
    frames = []
    if path.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}:
        from PIL import Image
        with Image.open(path) as im:
            frames = [np.asarray(im.convert('L').resize((96, 54)))]
    else:
        for start, end in windows:
            ensure_memory_available()
            data = subprocess.run(['ffmpeg', '-v', 'error', '-threads', '1', '-ss', str(start),
                '-i', str(path), '-t', str(end-start), '-an', '-vf', f'fps={SAMPLE_FPS},scale=96:54,format=gray',
                '-threads', '1', '-f', 'rawvideo', '-'], capture_output=True, check=True, timeout=120).stdout
            if len(data) < 96*54: raise ValueError('不能读取素材抽样画面')
            frames.extend(np.frombuffer(data, dtype=np.uint8).reshape(-1, 54, 96))
    values = _fingerprints(frames)
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps({'version': VERSION, 'source_sha256': digest, 'windows': windows,
                               'signatures': [[str(a), str(b)] for a,b in values]}))
    tmp.replace(cache)
    return values


def visual_history(records):
    paths = _library_paths(); grouped = {}; missing = []
    for row in records:
        for a in row['assets']:
            if a.get('path') and Path(a['path']).is_file():
                digest = a.get('sha256') or file_sha256(a['path'])
                paths[digest] = a['path']
        for shot in row['shots']:
            digest = shot.get('source_sha256')
            if not digest: continue
            g = grouped.setdefault(digest, {'windows': [], 'row': row})
            g['windows'].append((shot.get('source_start', 0), shot.get('source_end', shot.get('duration', 0))))
        fallback = row.get('legacy_export')
        if fallback:
            digest = fallback['sha256'];paths[digest] = fallback['path']
            grouped[digest] = {'windows': [(0, fallback['end'])], 'row': row}
        if not row['shots'] and not fallback:
            missing.append({'item_id': row['item_id'], 'reason': '历史作品缺少EDL和可读成片'})
    entries = []
    for digest, g in grouped.items():
        windows = _merge(g['windows'])
        try:
            values = signatures(paths.get(digest), digest, windows)
            entries.extend((a, b, g['row']['item_id'], g['row']['title']) for a,b in values)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            missing.append({'source_sha256': digest, 'reason': str(exc)[:100]})
    return VisualIndex(entries), missing


class VisualIndex:
    def __init__(self, entries):
        self.entries = entries
        self.buckets = defaultdict(set)
        for i, (ph, _, _, _) in enumerate(entries):
            for n in range(8): self.buckets[(n, (ph >> (n*8)) & 255)].add(i)

    def match(self, values):
        for ph, dh in values:
            candidates = set()
            for n in range(8): candidates.update(self.buckets.get((n, (ph >> (n*8)) & 255), ()))
            for i in candidates:
                p, d, item_id, title = self.entries[i]
                if (p ^ ph).bit_count() <= 4 and (d ^ dh).bit_count() <= 6:
                    return {'item_id': item_id, 'title': title, 'method': 'sampled_phash_and_dhash'}
        return None


def filter_unused_assets(db, assets, *, item_id=None):
    records = history_records(db, exclude={item_id} if item_id else ())
    allowed, rejected = [], []
    index = None; gaps = []
    for asset in assets:
        conflict = identity_conflict(asset, records)
        if not conflict and records:
            if index is None: index, gaps = visual_history(records)
            windows = _merge((c['start'], c['end']) for c in asset.get('clips', []))
            if not windows:
                windows = [[0., float(asset.get('duration') or 1.)]]
            conflict = index.match(signatures(asset['path'], asset['sha256'], windows))
        if conflict: rejected.append({'asset_id': asset['id'], **conflict})
        else: allowed.append(asset)
    return allowed, {'version': VERSION, 'history_works': len(records), 'rejected': rejected,
                     'visual_history_gaps': gaps, 'policy': 'retire_used_source_and_block_visual_matches'}


def require_fresh_publication(db, item, platform):
    """All renderer types pass this gate before prepare and again before submit."""
    from services.factory_makeup import authorized_owner_crosspost
    from services.factory_distribution import local_day
    from services.factory_service import get_config
    today = local_day(datetime.now(timezone.utc), get_config(db).timezone)
    if authorized_owner_crosspost(db, item, platform, today):
        # This is the same approved work sent to another platform, not a new
        # original made from old pictures. Existing fingerprint/receipt checks
        # in authorized_owner_crosspost bind this exception to that work.
        return {'version': VERSION, 'passed': True, 'exception': 'explicit_owner_same_work_crosspost'}
    media = item.media or {}; plan = _plan(media)
    if not plan:
        raise FootageReuse('暂缓发布：缺少历史画面去重所需的剪辑记录，必须先补齐原片与时间码')
    assets = {}
    for a in _assets(media):
        assets[a.get('id')] = {**assets.get(a.get('id'), {}), **a}
    library = _library_paths(); run = db.get(FactoryRun, item.run_id)
    for s in (run.sources or []) if run else []:
        if s.get('source_path'):
            assets.setdefault(s.get('id'), {'id': s.get('id'), 'path': s['source_path'], 'source_url': s.get('url')})
    selected = {}; verified_paths = {}
    for shot in plan:
        digest = shot.get('source_sha256'); identifier = shot.get('asset_id')
        if not digest or not identifier:
            raise FootageReuse('暂缓发布：剪辑记录缺少原片指纹或素材编号')
        a = assets.get(identifier, {})
        path = a.get('path') or library.get(digest)
        if path and path not in verified_paths and Path(path).is_file():
            verified_paths[path] = file_sha256(path)
        if not path or verified_paths.get(path) != digest:
            raise FootageReuse('暂缓发布：原片缺失或指纹已改变，不能跳过历史画面对比')
        entry = selected.setdefault(digest, {**a, 'id': identifier, 'path': path, 'sha256': digest,
                                             'source_url': shot.get('source_url') or a.get('source_url'), 'clips': []})
        entry['clips'].append({'start': shot['source_start'], 'end': shot['source_end']})
    _, evidence = filter_unused_assets(db, list(selected.values()), item_id=item.id)
    if evidence['rejected']:
        first = evidence['rejected'][0]
        raise FootageReuse(f"禁止复用历史画面：素材{first['asset_id']}命中已发布或已占用作品《{first['title']}》；请换用新素材，不能裁切、换名或转码后重发")
    evidence.update(passed=True, checked_at=datetime.now(timezone.utc).isoformat(),
                    video_sha256=file_sha256(media['video_path']), edl_sha256=file_sha256(media['edl_path']))
    return evidence
