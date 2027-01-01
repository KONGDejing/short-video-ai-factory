"""Standalone audio/video/text/EDL deduplication library for ai5_1231."""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess as sp

for _k in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ.setdefault(_k, '1')

import numpy as np
from scipy.fft import dctn

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HIST_DIR = HERE / 'history'
FP_DIR = HIST_DIR / 'fingerprints'

FPS = 2
JOBS: list[Path] = []
LIMITS = {
    'visual_hit_percent': 8.0,
    'visual_longest_seconds': 3.0,
    'text_fivegram_percent': 18.0,
    'text_longest_chars': 26,
}


def read(p: Path | str):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))


def digest(p: Path | str) -> str:
    with Path(p).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def clean(txt: str) -> str:
    raw = str(txt)
    is_srt = '-->' in raw
    parts = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if is_srt and ('-->' in s or s.isdigit()):
            continue
        parts.append(s)
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]', '', ''.join(parts).lower())


def sample(p: Path | str):
    raw = sp.check_output([
        'ffmpeg', '-loglevel', 'error', '-nostdin', '-threads', '1', '-filter_threads', '1',
        '-i', str(p), '-an', '-vf', f'fps={FPS},scale=36:56:flags=area,format=gray',
        '-f', 'rawvideo', '-',
    ])
    x = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 56, 36).astype('f')
    if len(x) == 0:
        raise ValueError(f'Empty video frames from {p}')
    pairs = []
    for region in (x, x[:, 11:41, 3:-3], x[:, 8:42, :]):
        d = dctn(region, axes=(1, 2), norm='ortho')[:, :8, :8].reshape(len(region), 64)[:, 1:]
        ph = (d > np.median(d, axis=1)[:, None]).astype('f') * 2.0 - 1.0
        d = d / np.maximum(np.linalg.norm(d, axis=1)[:, None], 0.01)
        pairs.append((ph, d.astype('f')))
    return pairs


def load_npz_pairs(npz_path: Path):
    with np.load(npz_path, allow_pickle=False) as z:
        files = set(z.files)
        if {'arr_0', 'arr_1', 'arr_2', 'arr_3', 'arr_4', 'arr_5'} <= files:
            arrs = [z[f'arr_{i}'] for i in range(6)]
            if len(arrs[0]) and all(a.shape == (len(arrs[0]), 63) for a in arrs):
                return [(arrs[0], arrs[1]), (arrs[2], arrs[3]), (arrs[4], arrs[5])]
        if {'0', '1', '2', '3'} <= files:
            arrs = [z[str(i)] for i in range(4)]
            if len(arrs[0]) and all(a.shape == (len(arrs[0]), 63) for a in arrs):
                return [(arrs[0], arrs[1]), (arrs[2], arrs[3])]
    raise ValueError(f'Unrecognized fingerprint schema in {npz_path}')


def archive_features() -> dict[str, list]:
    FP_DIR.mkdir(parents=True, exist_ok=True)
    out = {}
    for npz_path in sorted(FP_DIR.glob('*.npz')):
        key = npz_path.stem
        if re.fullmatch(r'[0-9a-f]{64}', key):
            try:
                out[key] = load_npz_pairs(npz_path)
            except Exception:
                continue
    return out


def archive_refs() -> dict[str, list[str]]:
    refs: dict[str, list[str]] = {}
    idx_path = HIST_DIR / 'index.json'
    if idx_path.is_file():
        data = read(idx_path)
        for item in data.get('videos', []):
            h = item.get('sha256', '')
            if not re.fullmatch(r'[0-9a-f]{64}', h):
                continue
            names = list(item.get('projects') or [])
            if not names and item.get('name'):
                names = [Path(item['name']).stem]
            refs[h] = names
    for npz_path in sorted(FP_DIR.glob('*.npz')):
        refs.setdefault(npz_path.stem, [npz_path.stem[:12]])
    return refs


def match(pa, pb) -> np.ndarray:
    bits = (63.0 - pa[0] @ pb[0].T) / 2.0
    sim = pa[1] @ pb[1].T
    return ((bits <= 10.0) & (sim >= 0.91)) | (sim >= 0.975)


def visual(hit: np.ndarray, rows_a=None, rows_b=None, within: bool = False) -> dict:
    mat = np.array(hit, dtype=bool, copy=True)
    na, nb = mat.shape if mat.ndim == 2 else (0, 0)
    if na == 0 or nb == 0:
        return {'passed': True, 'hit_percent': 0.0, 'longest_seconds': 0.0, 'alignments': []}

    if within:
        idx = np.arange(na)
        mat[np.abs(idx[:, None] - idx[None, :]) <= 6] = False
        mat[np.tril_indices(na, k=6)] = False
        for row in (rows_a or []):
            i0 = max(0, int(np.floor(float(row.get('start', 0.0)) * FPS)) - 1)
            i1 = min(na, int(np.ceil(float(row.get('end', 0.0)) * FPS)) + 1)
            mat[i0:i1, i0:i1] = False

    best = 0
    alignments = []
    r, c = mat.nonzero()
    if len(r):
        for offset in np.unique(c - r):
            diag = mat.diagonal(offset)
            edges = np.flatnonzero(np.diff(np.r_[False, diag, False]))
            begins, ends = edges[0::2], edges[1::2]
            lengths = ends - begins
            for b0, e0, ln in zip(begins, ends, lengths):
                ln_int = int(ln)
                if ln_int > best:
                    best = ln_int
                if ln_int >= FPS:
                    i0 = int(b0 + max(-int(offset), 0))
                    j0 = i0 + int(offset)
                    secs = round(ln_int / FPS, 2)
                    alignments.append({
                        'here': [round(i0 / FPS, 2), round((i0 + ln_int) / FPS, 2)],
                        'other': [round(j0 / FPS, 2), round((j0 + ln_int) / FPS, 2)],
                        'seconds': secs,
                    })
    alignments.sort(key=lambda item: (item['seconds'], -item['here'][0]), reverse=True)
    hit_pct = round(float(100.0 * ( (mat | mat.T).any(1).mean() if within else mat.any(1).mean() )), 2)
    longest_sec = round(best / FPS, 2)
    passed = (longest_sec < LIMITS['visual_longest_seconds']) and (hit_pct < LIMITS['visual_hit_percent'])
    return {
        'passed': bool(passed),
        'hit_percent': hit_pct,
        'longest_seconds': longest_sec,
        'alignments': alignments[:24],
    }


def _fivegrams(t: str) -> list[str]:
    return [t[i:i + 5] for i in range(max(0, len(t) - 4))]


def text_compare(a: str, b: str) -> dict:
    ca = clean(a)
    cb = clean(b)
    ga = set(_fivegrams(ca))
    gb = set(_fivegrams(cb))
    pct = round(100.0 * len(ga & gb) / max(1, len(ga)), 2)
    m = difflib.SequenceMatcher(None, ca, cb, autojunk=False).find_longest_match(0, len(ca), 0, len(cb))
    passed = (pct < LIMITS['text_fivegram_percent']) and (m.size < LIMITS['text_longest_chars'])
    return {
        'passed': bool(passed),
        'fivegram_percent': pct,
        'longest_chars': int(m.size),
        'target_offset': int(m.a),
        'history_offset': int(m.b),
        'shared_target_text': ca[m.a:m.a + min(32, m.size)],
    }


def repeated_text(txt: str) -> dict:
    c = clean(txt)
    grams = _fivegrams(c)
    dup_pct = round(100.0 * (len(grams) - len(set(grams))) / max(1, len(grams)), 2)
    n = len(c)
    best_len = 0
    best_sub = ''
    if n >= 12:
        # Longest non-overlapping repeated substring via suffix comparison
        lo, hi = 8, min(120, n // 2)
        while lo <= hi:
            mid = (lo + hi) // 2
            seen: dict[str, int] = {}
            found = ''
            for i in range(n - mid + 1):
                sub = c[i:i + mid]
                first = seen.get(sub)
                if first is None:
                    seen[sub] = i
                elif i - first >= mid:
                    found = sub
                    break
            if found:
                best_len = mid
                best_sub = found
                lo = mid + 1
            else:
                hi = mid - 1
    passed = (dup_pct < LIMITS['text_fivegram_percent']) and (best_len < LIMITS['text_longest_chars'])
    return {
        'passed': bool(passed),
        'fivegram_percent': dup_pct,
        'longest_chars': int(best_len),
        'shared_target_text': best_sub[:32],
    }


def edit_overlap(cuts_a: list[dict], cuts_b: list[dict], within: bool = False) -> list[dict]:
    conflicts = []
    for i, ca in enumerate(cuts_a):
        start_j = i + 1 if within else 0
        src_list = cuts_a if within else cuts_b
        for j in range(start_j, len(src_list)):
            cb = src_list[j]
            if ca.get('source') != cb.get('source'):
                continue
            lo = max(float(ca['src']), float(cb['src']))
            hi = min(float(ca['src_end']), float(cb['src_end']))
            if hi - lo > 0.05:
                conflicts.append({
                    'source': ca['source'],
                    'overlap_seconds': round(hi - lo, 3),
                    'src_interval': [round(lo, 3), round(hi, 3)],
                    'a_out': [ca['start'], ca['end']],
                    'b_out': [cb['start'], cb['end']],
                })
    return conflicts


def build_local_history_snapshot(min_videos: int = 16) -> dict:
    """Populate HERE/history/scripts_snapshot.json and HERE/history/fingerprints/*.npz."""
    HIST_DIR.mkdir(parents=True, exist_ok=True)
    FP_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Scripts snapshot
    seen_texts: dict[str, str] = {}
    snap_path = HIST_DIR / 'scripts_snapshot.json'
    if snap_path.is_file():
        for item in read(snap_path):
            c = clean(item['text'])
            if len(c) >= 30 and c not in seen_texts:
                seen_texts[c] = item['name']

    for extra_file in sorted((HIST_DIR / 'extra').glob('*')) if (HIST_DIR / 'extra').is_dir() else []:
        if extra_file.suffix.lower() in ('.txt', '.srt'):
            c = clean(extra_file.read_text(errors='ignore'))
            if len(c) >= 30 and c not in seen_texts:
                seen_texts[c] = f'history/extra/{extra_file.name}'

    db_path = ROOT / 'backend/distill.db'
    if db_path.is_file():
        with contextlib.closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as sql:
            for item_id, raw_content in sql.execute(
                "SELECT id, content FROM factory_items WHERE status='completed' ORDER BY created_at"
            ):
                try:
                    body = json.loads(raw_content)
                except (ValueError, TypeError):
                    continue
                txt = body.get('script') if isinstance(body, dict) else None
                if isinstance(txt, str):
                    c = clean(txt)
                    if len(c) >= 30 and c not in seen_texts:
                        seen_texts[c] = f'factory_items/{item_id}'

    storage_dir = ROOT / 'backend/storage/factory'
    if storage_dir.is_dir():
        for srt_file in sorted(storage_dir.rglob('*.srt')):
            c = clean(srt_file.read_text(errors='ignore'))
            if len(c) >= 30 and c not in seen_texts:
                seen_texts[c] = str(srt_file.relative_to(ROOT))

    records = [{'name': name, 'text': txt} for txt, name in seen_texts.items()]
    snap_path.write_text(json.dumps(records, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

    # 2. Video fingerprints snapshot from deliveries (prioritize recent Dec 25-31 masters)
    deliveries_dir = ROOT / 'backend/storage/factory/deliveries'
    existing_fps = {p.stem for p in FP_DIR.glob('*.npz')}
    video_index = []
    idx_path = HIST_DIR / 'index.json'
    prior_meta = {}
    if idx_path.is_file():
        for v in read(idx_path).get('videos', []):
            if v.get('sha256'):
                prior_meta[v['sha256']] = v

    if deliveries_dir.is_dir():
        cand_dirs = sorted(
            [d for d in deliveries_dir.iterdir() if d.is_dir()],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        for d in cand_dirs:
            if len(existing_fps) >= min_videos and not d.name.startswith(('ai1231-', 'ai1230-', 'b300', 'deep-20261229', 'agi-20261228', 'chips30-')):
                continue
            mp4s = sorted(d.glob('*.mp4'))
            if not mp4s:
                continue
            mp4 = next((m for m in mp4s if m.name == 'douyin.mp4'), mp4s[0])
            h = digest(mp4)
            npz_out = FP_DIR / f'{h}.npz'
            if not npz_out.is_file():
                pairs = sample(mp4)
                tmp = npz_out.with_suffix('.tmp.npz')
                np.savez_compressed(tmp, *[arr for pair in pairs for arr in pair])
                tmp.replace(npz_out)
            existing_fps.add(h)
            prior_meta[h] = {
                'name': f'{d.name}/{mp4.name}',
                'sha256': h,
                'projects': [d.name],
                'cache': f'history/fingerprints/{h}.npz',
            }

    for npz_file in sorted(FP_DIR.glob('*.npz')):
        h = npz_file.stem
        entry = prior_meta.get(h, {'name': f'{h[:12]}.mp4', 'sha256': h, 'projects': [h[:12]]})
        entry['cache'] = f'history/fingerprints/{h}.npz'
        try:
            pairs = load_npz_pairs(npz_file)
            entry['samples'] = int(len(pairs[0][0]))
            video_index.append(entry)
        except Exception:
            continue

    idx_doc = {
        'unique_videos': len(video_index),
        'errors': [],
        'videos': video_index,
    }
    idx_path.write_text(json.dumps(idx_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {'scripts': len(records), 'fingerprints': len(video_index)}


def script_history() -> list[tuple[str, str]]:
    snap_path = HIST_DIR / 'scripts_snapshot.json'
    if not snap_path.is_file():
        build_local_history_snapshot()
    records = read(snap_path)
    return [(r['name'], r['text']) for r in records]


if __name__ == '__main__':
    stats = build_local_history_snapshot(min_videos=20)
    print(json.dumps(stats, ensure_ascii=False))
