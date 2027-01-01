"""Check both 27 December masters and report to each cinema/technical.json.

Run .venv/bin/python -B .runtime/ai5_1231/verify.py [all|1..5].
A single target still compares to both other masters. Inputs and caches are read-only.
Checks include cuts, source usage, audio, scripts and video similarity. Rights, news
dates and platform status require their own review.
"""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
P = (HERE / 'works').resolve()
P.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(HERE))
import compare as cmp
from PIL import Image
import numpy as np

JOBS = tuple(f'ai1231-{i}' for i in range(1, 6))
cmp.JOBS = [P / slug for slug in JOBS]
read = cmp.read
EPS = .05
FPS = 24
STAMP = re.compile(r'(\d{1,2}):([0-5]\d):([0-5]\d)[,.](\d{3})')


def require(test, msg):
    if not test:
        raise ValueError(msg)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stamp(part):
    m = STAMP.fullmatch(part.strip())
    require(m, 'SRT时间格式有误')
    h, m, s, ms = map(int, m.groups())
    return h * 3600 + m * 60 + s + ms / 1000


def parse_srt(raw, seconds):
    blocks = re.split(r'\n\s*\n', raw.lstrip('\ufeff').replace('\r\n', '\n').strip())
    previous, lines = 0, []
    for k, block in enumerate(blocks, 1):
        row = block.splitlines()
        if row and row[0].strip().isdigit():
            row.pop(0)
        require(len(row) >= 2 and row[0].count('-->') == 1, f'第{k}条SRT不完整')
        a, b = map(stamp, row[0].split('-->'))
        body = re.sub('<[^>]*>', '', ''.join(row[1:])).strip()
        require(body and 0 <= a < b <= seconds + .002 and a >= previous - .001,
                f'第{k}条字幕为空、重叠或超时')
        previous = b
        lines.append(body)
    # Preserve subtitles which consist only of digits, e.g. a year.
    text = cmp.clean(' '.join(lines))
    require(text, '字幕正文为空')
    return len(lines), text


def timeline(rows, seconds):
    require(isinstance(rows, list) and rows, 'shots.json 需要非空数组')
    t = 0.
    for n, r in enumerate(rows, 1):
        a, b = r['start'], r['end']
        require(all(type(v) in (float, int) and math.isfinite(v) for v in (a, b))
                and 0 <= a < b and abs(a - t) < .002
                and r.get('key') and r.get('mode') in ('real', 'art'),
                f'第{n}镜头时间码、模式或编号不合格')
        t = b
    require(abs(t - seconds) <= EPS, '剪辑表与成片总时长不符')


def metadata(q, cinema):
    video = cinema / 'master.mp4'
    fields = 'codec_type,codec_name,width,height,duration,nb_frames,start_time,r_frame_rate,avg_frame_rate,sample_rate,channels'
    meta = json.loads(sp.check_output(['ffprobe', '-v', 'error', '-of', 'json',
                                       '-show_entries', 'stream=' + fields, video]))
    q['metadata'] = meta
    streams = {s['codec_type']: s for s in meta['streams']}
    require(len(meta['streams']) == 2 and set(streams) == {'audio', 'video'}, '需要一条视频和一条音频')
    v, a = streams['video'], streams['audio']
    require(v['codec_name'] == 'h264' and a['codec_name'] == 'aac', '编码应为H.264/AAC')
    require((v['width'], v['height']) == (1080, 1920)
            and all(Fraction(v[key]) == FPS for key in ('r_frame_rate', 'avg_frame_rate')),
            '视频应为1080×1920，24fps')
    seconds = q['seconds'] = int(v['nb_frames']) / FPS
    require(abs(seconds-read(cinema.parent/'cut/film.json')['seconds']) < 1/24 and 165 <= seconds <= 198, '成片应约3分钟且与配音逐帧对齐')
    require(int(a['sample_rate']) >= 44100 and int(a['channels']) >= 1, '音频采样或声道异常')
    require(all(abs(float(s['start_time'])) <= EPS and abs(float(s['duration']) - seconds) < .06
                for s in (v, a)), '音画起止时间不齐')
    with Image.open(cinema / 'cover.png') as im:
        im.load()
        q['cover_size'] = list(im.size)
        require(im.format == 'PNG' and im.size == (1080, 1920), '封面应为1080×1920 PNG')
        lo, hi = im.convert('L').getextrema()
        require(hi - lo > 25, '疑似空白封面')
    return seconds


def decode(q, video, rows):
    cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-xerror', '-threads', '3',
           '-i', video, '-filter_threads', '1', '-vf',
           'crop=1080:600:0:540,scale=270:150:flags=area,blackdetect=d=0:pic_th=0.985:pix_th=0.055,freezedetect=n=-48dB:d=2.6',
           '-af', 'silencedetect=n=-50dB:d=1.4,volumedetect', '-f', 'null', '-']
    r = sp.run(cmd, stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
    require(r.returncode == 0, '整片解码失败')
    logs = r.stderr
    q['audit'] = [line for line in logs.splitlines() if re.search(
        r'black_start:|freeze_start:|freeze_end:|silence_start:|silence_end:|max_volume:|mean_volume:', line)]
    stats = dict(re.findall(r'(mean|max)_volume: (-?[\d.]+) dB', logs))
    require(stats.keys() >= {'mean', 'max'}, '未检测到有效音量')
    mean, peak = float(stats['mean']), float(stats['max'])
    q['audio'] = dict(mean_db=mean, peak_db=peak)
    if not (-40 < mean < -6 and -20 < peak <= 0):
        q['issues'].append('音量异常')
    if re.search('black_start:|silence_start:', logs):
        q['issues'].append('出现黑画面或1.4秒以上静音')
    freeze = lambda word: list(map(float, re.findall(r'freeze_' + word + r': ([\d.]+)', logs)))
    for a, b in zip(freeze('start'), freeze('end') + [q['seconds']]):
        for row in rows:
            if row['mode'] == 'real' and min(b, row['end']) - max(a, row['start']) >= 2.6:
                q['issues'].append(f'实拍画面冻结 {a:g}–{b:g} 秒')


def original_cuts(plan):
    cuts = []
    for s in plan['sources']:
        for a,b,c,d in s['cuts']:
            cuts.append(dict(key=s['id'], source=s['id'].strip(), start=c, end=d,
                             src=a, src_end=b, rate=(b-a)/(d-c)))
    return sorted(cuts, key=lambda x: x['start'])


def coverage(q, edl, rows):
    call = sp.run([sys.executable, '-B', str(HERE/'check_clip_share.py'), str(edl)],
                  capture_output=True, text=True)
    require(call.returncode in (0, 1) and call.stdout.strip(), '原片占用表格式或时码错误')
    report = q['clip_share'] = json.loads(call.stdout)
    if call.returncode != 0 or report.get('passed') is not True:
        q['issues'].append('单一来源超过50%或连续使用超过10秒')
    plan = read(edl)
    require(abs(plan['seconds'] - q['seconds']) <= EPS, '素材用量表与片长不符')
    cuts = original_cuts(plan)
    q['unlisted_real_shots'] = []
    for i, shot in enumerate(rows, 1):
        if shot['mode'] != 'real':
            continue
        cursor = shot['start']
        for cut in cuts:
            if cut['start'] > cursor + EPS:
                break
            cursor = max(cursor, cut['end'])
        if cursor < shot['end'] - EPS:
            q['unlisted_real_shots'].append(i)
    if q['unlisted_real_shots']:
        q['issues'].append('素材表没有覆盖全部实拍镜头')
    return cuts


# Only reuse existing arrays named for the original video digest. No cache writes.
orig_sample = cmp.sample
cache_path=Path(__file__).parent/'evidence-cache'
cache_path.mkdir(exist_ok=True)
def native_sample(path):
    name=cache_path/(cmp.digest(path)+'.npz')
    if name.is_file():
        with np.load(name,allow_pickle=False) as z:
            return [(z[f'arr_{i}'],z[f'arr_{i+1}']) for i in (0,2,4)]
    q=orig_sample(path)
    tmp=name.with_suffix('.part'+str(os.getpid())+'.npz')
    np.savez(tmp,*[a for t in q for a in t]);tmp.replace(name)
    return q
caches = [cache_path, HERE / 'history/fingerprints']


@lru_cache(maxsize=64)
def cached_sample(path):
    key = cmp.digest(path)
    for directory in caches:
        cache = directory / (key + '.npz')
        if not cache.is_file():
            continue
        try:
            with np.load(cache, allow_pickle=False) as z:
                arrays = [z[f'arr_{i}'] for i in range(6)]
            if all(a.ndim == 2 and a.shape == arrays[0].shape and a.shape[1] == 63 for a in arrays):
                return [(arrays[i], arrays[i+1]) for i in (0, 2, 4)]
        except (ValueError, OSError, KeyError):
            continue
    return native_sample(path)


INPUTS = ('cinema/master.mp4', 'cinema/cover.png', 'cut/subtitles.srt',
          'cut/shots.json', 'cut/edl.json')


def input_hashes(slug):
    root = P / slug
    names = list(INPUTS)
    if (root / 'script.txt').is_file():
        names.append('script.txt')
    out = {}
    for name in names:
        file = root / name
        require(file.is_file() and not file.is_symlink() and file.stat().st_size,
                f'缺少有效定稿文件 {slug}/{name}')
        out[name] = sha(file)
    return out


def read_job(slug, hashes):
    folder = P / slug
    cinema, cut = folder / 'cinema', folder / 'cut'
    q = dict(passed=False, slug=slug, checked_at=datetime.now(timezone.utc).isoformat(),
             scope='技术、剪辑表、字幕、口播文稿及相似度检查。授权、时效、人工复核另查。', issues=[])
    q['hashes'] = {Path(k).name: v for k, v in hashes.items() if k.startswith('cinema/')}
    q['audit_input_hashes'] = {Path(k).name: v for k, v in hashes.items() if k.startswith('cut/')}
    if 'script.txt' in hashes:
        q['script_sha256'] = hashes['script.txt']
    seconds = metadata(q, cinema)
    rows = read(cut / 'shots.json')
    timeline(rows, seconds)
    q['shots'] = len(rows)
    q['subtitles'], text = parse_srt((cut / 'subtitles.srt').read_text(encoding='utf-8-sig'), seconds)
    texts = {'cut/subtitles.srt': text}
    if 'script.txt' in hashes:
        script = cmp.clean((folder / 'script.txt').read_text(encoding='utf-8-sig'))
        require(script, f'{slug} 口播文稿为空')
        if script != text:
            texts['script.txt'] = script
    q['checked_texts'] = {key: len(value) for key, value in texts.items()}
    cuts = coverage(q, cut / 'edl.json', rows)
    video = cinema / 'master.mp4'
    frames = native_sample(video)
    require(abs(len(frames[0][0]) - seconds * cmp.FPS) <= 1, f'{slug} 抽帧不完整')
    return dict(report=q, rows=rows, cuts=cuts, texts=texts, frames=frames, video=video)


def text_scores(texts, references):
    result = []
    for name, other in references:
        for local, value in texts.items():
            result.append(dict(name=name, local=local, **cmp.text_compare(value, other)))
    return result


def visual_score(frames, other, rows, other_rows):
    hit = cmp.match(frames[0], other[0]) | cmp.match(frames[1], other[1])
    hit |= cmp.match(frames[2], other[0])
    if len(other) == 3:
        hit |= cmp.match(frames[2], other[2])
    return cmp.visual(hit, rows, other_rows)


def legacy_plan(folder):
    # Newer jobs store the plan in edl.json and a measurement in share.json.
    # Older jobs use a list EDL and a plan in share.json.
    for name in ('edl.json', 'share.json'):
        file = folder / 'cut' / name
        if file.is_file():
            data = read(file)
            if isinstance(data, dict) and 'seconds' in data and 'sources' in data:
                return original_cuts(data)
    return None


def history():
    cmp.sample = cached_sample
    texts = list(cmp.script_history())
    refs, cuts, paths, shots, unavailable = {}, {}, {}, {}, []
    hist_idx = HERE / 'history/index.json'
    if hist_idx.is_file():
        for item in read(hist_idx).get('videos', []):
            h = item.get('sha256')
            if h:
                for prj in (item.get('projects') or [item.get('name', h[:12])]):
                    if prj not in refs.setdefault(h, []):
                        refs[h].append(prj)
    for master in sorted(P.rglob('cinema/master.mp4')):
        d = master.parents[1]
        if d in cmp.JOBS or not master.is_file():
            continue
        name, key = str(d.relative_to(P)), cmp.digest(master)
        refs.setdefault(key, []).append(name)
        paths[key] = master
        plan = legacy_plan(d)
        if plan is None:
            unavailable.append(name)
        else:
            cuts[name] = plan
        shotfile = d / 'cut/shots.json'
        if shotfile.is_file():
            shots[key] = read(shotfile)
    # Do not discard a historical recording just because its hash equals a new master.
    features = dict(cmp.archive_features())
    missing = [(k, video) for k, video in paths.items() if k not in features]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for (key, _), frames in zip(missing, pool.map(cached_sample, [v for _, v in missing])):
            features[key] = frames
    require(len(features) >= 10 and len(texts) >= 100, f'历史画面或文稿样本不全: videos={len(features)}, texts={len(texts)}')
    return dict(texts=texts, refs=refs, features=features, cuts=cuts,
                shots=shots, unavailable=unavailable)


def compare(slug, jobs, bank, hashes):
    job = jobs[slug]
    q, rows, cuts, frames, texts = [job[k] for k in ('report', 'rows', 'cuts', 'frames', 'texts')]
    q['sample_fps'] = cmp.FPS
    q['limits'] = cmp.LIMITS
    q['within'] = cmp.visual(cmp.match(frames[2], frames[2]), rows, rows, within=True)
    q['within']['source_conflicts'] = cmp.edit_overlap(cuts, cuts, within=True)
    q['within']['passed'] &= not q['within']['source_conflicts']
    own = [dict(local=key, **cmp.repeated_text(txt)) for key, txt in texts.items()]
    q['within_text'] = own[0]
    q['within_text_checks'] = own
    q['batch_input_hashes'] = {k: h for k, h in hashes.items() if k != slug}
    q['batch'] = {}
    for name, other in jobs.items():
        if name == slug:
            continue
        visual = visual_score(frames, other['frames'], rows, other['rows'])
        docs = text_scores(texts, other['texts'].items())
        overlap = cmp.edit_overlap(cuts, other['cuts'])
        q['batch'][name] = dict(visual=visual, text=docs, source_conflicts=overlap,
                                passed=visual['passed'] and all(x['passed'] for x in docs) and not overlap)
    require(set(q['batch']) == set(jobs) - {slug}, '同批已就绪作品未全部比对')
    q['history_texts'] = len(bank['texts'])
    q['history_text'] = sorted(text_scores(texts, bank['texts']),
                               key=lambda x: (not x['passed'], x['longest_chars'], x['fivegram_percent']),
                               reverse=True)
    q['history_missing_cut_plans'] = bank['unavailable']
    q['historical_source_conflicts'] = []
    for name, other in bank['cuts'].items():
        overlap = cmp.edit_overlap(cuts, other)
        if overlap:
            q['historical_source_conflicts'].append(dict(name=name, source_conflicts=overlap, passed=False))
    videos = []
    for key, prior in bank['features'].items():
        score = visual_score(frames, prior, rows, bank['shots'].get(key, []))
        videos.append(dict(sha256=key, projects=bank['refs'].get(key, []), **score))
    q['history'] = len(videos)
    q['history_visual'] = sorted(videos, key=lambda x: (not x['passed'], x['longest_seconds'], x['hit_percent']),
                                 reverse=True)
    all_docs = q['history_text'] + [x for pair in q['batch'].values() for x in pair['text']]
    all_frames = videos + [pair['visual'] for pair in q['batch'].values()]
    q['max_chars'] = max(x['longest_chars'] for x in all_docs)
    q['max_shared_grams'] = max(x['fivegram_percent'] for x in all_docs)
    q['max_seconds'] = max(x['longest_seconds'] for x in all_frames)
    q['max_hit'] = max(x['hit_percent'] for x in all_frames)
    q['conflicts'] = [x for x in [q['within'], *own, *q['history_text'], *videos,
                                      *q['historical_source_conflicts']] if not x['passed']]
    q['conflicts'].extend(dict(batch_project=name, **pair) for name, pair in q['batch'].items()
                          if not pair['passed'])
    if q['conflicts']:
        q['issues'].append('片内、批次或历史重复，请按冲突表核对')


def save(q):
    cinema = P / q['slug'] / 'cinema'
    require(cinema.is_dir() and cinema.resolve() == cinema, '成片目录不存在或指向其他位置')
    report = cinema / 'technical.json'
    data = json.dumps(q, ensure_ascii=False, indent=2, allow_nan=False, default=lambda n: n.item())
    with tempfile.NamedTemporaryFile('w', dir=cinema, encoding='utf-8', delete=False) as temp:
        temp.write(data + '\n')
    os.replace(temp.name, report)
    print({k: q[k] for k in ('passed', 'slug', 'error', 'issues', 'seconds', 'history', 'max_seconds',
                             'max_hit', 'max_chars', 'max_shared_grams') if k in q}, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slug', choices=('all', *JOBS), nargs='?', default='all')
    arg = parser.parse_args().slug
    targets = JOBS if arg == 'all' else (arg,)
    reports = {s: dict(slug=s, passed=False, issues=[]) for s in targets}
    try:
        hashes = {s: input_hashes(s) for s in JOBS}
        jobs = {s: read_job(s, hashes[s]) for s in JOBS}
        bank = history()
        for s in targets:
            reports[s] = q = jobs[s]['report']
            try:
                decode(q, jobs[s]['video'], jobs[s]['rows'])
                compare(s, jobs, bank, hashes)
                q['passed'] = not q['issues']
            except Exception as exc:
                q['error'] = f'{type(exc).__name__}: {exc}'
        require(all(input_hashes(s) == hashes[s] for s in JOBS), '本批输入已变更，需重新质检')
    except Exception as exc:
        for q in reports.values():
            q.update(passed=False, error=f'{type(exc).__name__}: {exc}')
    for q in reports.values():
        try:
            save(q)
        except (OSError, ValueError) as exc:
            q['passed'] = False
            print(q['slug'], q.get('error', ''), str(exc), file=sys.stderr)
    return int(any(not q['passed'] for q in reports.values()))


if __name__ == '__main__':
    raise SystemExit(main())
