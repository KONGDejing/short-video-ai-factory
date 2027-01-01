#!/usr/bin/env python3
"""4-Layer sensitive-word linter and pre-encode / pre-publish hard gate for ai5_1231."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sensitive_guard import SensitiveGuard

LAYERS = (
    'L1_cover',
    'L2_platform_copy',
    'L3_voiceover_tts',
    'L4_burned_onscreen',
)


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p)


def scan_episode(guard: SensitiveGuard, ep: str, *, strict_post_encode: bool) -> dict[str, Any]:
    slug = f'ai1231-{ep}'
    ep_dir = HERE / f'E{ep}'
    proj_dir = HERE / 'works' / slug
    hits: list[dict[str, Any]] = []
    files_scanned: list[str] = []

    def mark(p: Path) -> str:
        r = _rel(p)
        if r not in files_scanned:
            files_scanned.append(r)
        return r

    # ---- Layer 1: Cover text, pill badges, source summary ----
    cover_meta = proj_dir / 'cinema' / 'cover-meta.json'
    if cover_meta.is_file():
        hits.extend(guard.scan_value(
            json.loads(cover_meta.read_text(encoding='utf-8')),
            layer='L1_cover', file=mark(cover_meta),
        ))
    wan_cover_py = HERE / 'wan_cover.py'
    if wan_cover_py.is_file():
        hits.extend(guard.scan_python_file(wan_cover_py, layer='L1_cover', rel_name=mark(wan_cover_py)))

    # ---- Layer 2: Platform title, caption, hashtags ----
    copy_json = HERE / 'copy.json'
    if copy_json.is_file():
        copy_data = json.loads(copy_json.read_text(encoding='utf-8'))
        ep_copy = copy_data.get(slug) or copy_data.get(ep) or {}
        hits.extend(guard.scan_value(ep_copy, layer='L2_platform_copy', file=mark(copy_json), field=slug))
    release_py = HERE / 'release.py'
    if release_py.is_file():
        hits.extend(guard.scan_python_file(release_py, layer='L2_platform_copy', rel_name=mark(release_py)))

    # ---- Layer 3: Voiceover script & Edge-TTS readback ----
    plan_json = ep_dir / 'plan.json'
    if plan_json.is_file():
        plan = json.loads(plan_json.read_text(encoding='utf-8'))
        r = mark(plan_json)
        if 'title' in plan:
            hits.extend(guard.scan_value(plan['title'], layer='L3_voiceover_tts', file=r, field='title'))
        for idx, sc in enumerate(plan.get('scenes', [])):
            if 'text' in sc:
                hits.extend(guard.scan_value(sc['text'], layer='L3_voiceover_tts', file=r, field=f'scenes[{idx}].text'))
    script_txt = proj_dir / 'script.txt'
    if script_txt.is_file():
        hits.extend(guard.scan_text(
            script_txt.read_text(encoding='utf-8'),
            layer='L3_voiceover_tts', file=mark(script_txt), field='script',
        ))
    cloudmale = proj_dir / 'cloudmale'
    if cloudmale.is_dir():
        for p in sorted(cloudmale.glob('*.txt')) + sorted(cloudmale.glob('*.events')):
            hits.extend(guard.scan_text(
                p.read_text(encoding='utf-8'),
                layer='L3_voiceover_tts', file=mark(p), field=p.name,
            ))

    # ---- Layer 4: Burned-in subtitles, chapters, source badges, infographics & 3D HUD ----
    if plan_json.is_file():
        plan = json.loads(plan_json.read_text(encoding='utf-8'))
        r = mark(plan_json)
        if 'source' in plan:
            hits.extend(guard.scan_value(plan['source'], layer='L4_burned_onscreen', file=r, field='source'))
        for idx, sc in enumerate(plan.get('scenes', [])):
            for k in ('chapter', 'badge', 'note', 'label'):
                if k in sc:
                    hits.extend(guard.scan_value(sc[k], layer='L4_burned_onscreen', file=r, field=f'scenes[{idx}].{k}'))
    media_ep = HERE / 'media' / f'{ep}.json'
    if media_ep.is_file():
        hits.extend(guard.scan_value(
            json.loads(media_ep.read_text(encoding='utf-8')),
            layer='L4_burned_onscreen', file=mark(media_ep),
        ))
    design_ep = HERE / 'design' / f'ep{ep}.py'
    if design_ep.is_file():
        hits.extend(guard.scan_python_file(design_ep, layer='L4_burned_onscreen', rel_name=mark(design_ep)))
    studio_drv = HERE / 'studio' / 'driver.py'
    if studio_drv.is_file():
        hits.extend(guard.scan_python_file(studio_drv, layer='L4_burned_onscreen', rel_name=mark(studio_drv)))
    studio_cpp = HERE / 'studio' / f's{ep}.cpp'
    if studio_cpp.is_file():
        hits.extend(guard.scan_cpp_file(studio_cpp, layer='L4_burned_onscreen', rel_name=mark(studio_cpp)))

    cut_dir = proj_dir / 'cut'
    for jf in ('captions.json', 'shots.json'):
        p = cut_dir / jf
        if p.is_file():
            hits.extend(guard.scan_value(
                json.loads(p.read_text(encoding='utf-8')),
                layer='L4_burned_onscreen', file=mark(p),
            ))
    srt_p = cut_dir / 'subtitles.srt'
    if srt_p.is_file():
        hits.extend(guard.scan_text(
            srt_p.read_text(encoding='utf-8'),
            layer='L4_burned_onscreen', file=mark(srt_p), field='srt',
        ))
    mux_dir = ep_dir / 'mux'
    ass_files = sorted(mux_dir.glob('*.ass')) if mux_dir.is_dir() else []
    for ap in ass_files:
        hits.extend(guard.scan_ass_text(
            ap.read_text(encoding='utf-8'),
            layer='L4_burned_onscreen', file=mark(ap),
        ))

    missing_required: list[str] = []
    if strict_post_encode:
        for req in (plan_json, copy_json, srt_p, cut_dir / 'captions.json', cut_dir / 'shots.json'):
            if not req.is_file():
                missing_required.append(_rel(req))
        if not ass_files:
            missing_required.append(_rel(mux_dir / '*.ass'))

    layer_counts = {ly: sum(1 for h in hits if h['layer'] == ly) for ly in LAYERS}
    passed = (len(hits) == 0) and (len(missing_required) == 0)
    return {
        'rules_version': guard.version,
        'checked_at': dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec='seconds'),
        'episode': ep,
        'slug': slug,
        'strict_post_encode': strict_post_encode,
        'passed': passed,
        'hit_count': len(hits),
        'missing_required': missing_required,
        'layer_counts': layer_counts,
        'files_scanned': files_scanned,
        'hits': hits,
    }


def run_selftest() -> None:
    guard = SensitiveGuard()
    safe_samples = [
        '马斯克的xAI超算直接用自备燃气轮机锁电十五年，绕开电网排队。',
        '芯片封装metadata校验与64通道64位DDR5接口bisect压测正常。',
        '懂王签字加征15%精炼铜门槛，[北美账本问询]约谈五大科技掌门，皮衣老黄与社交大厂对账算力成本。',
    ]
    for s in safe_samples:
        res = guard.scan_text(s, layer='L3_voiceover_tts', file='selftest', field='safe')
        assert res == [], f'Expected 0 hits for safe sample, got: {res}'

    must_catch = [
        ('特朗普拒签AI芯片封锁法案却任其生效', {'特朗普', '封锁', '法案'}),
        ('Meta高管私下称AI掏空经济，美国众议院急召黄仁勋出席听证会', {'Meta', '掏空经济', '美国众议院', '黄仁勋', '听证会'}),
        ('五角大楼黑名单与BIS实体清单及新加坡警方刑事指控走私', {'五角大楼', '黑名单', 'BIS', '实体清单', '警方', '刑事指控', '走私'}),
    ]
    for sample, expected_tokens in must_catch:
        res = guard.scan_text(sample, layer='L2_platform_copy', file='selftest', field='dirty')
        caught = {h['matched'] for h in res}
        missing = expected_tokens - caught
        assert not missing, f'Missed expected tokens {missing} in {sample}; caught={caught}'

    ass_split = 'Dialogue: 0,0:00:01.00,0:00:04.00,Default,,0,0,0,,{\\fs52}美国{\\c&H00FFFF&}众议院急召{\\b1}黄仁勋'
    ass_hits = guard.scan_ass_text(ass_split, layer='L4_burned_onscreen', file='selftest.ass')
    ass_caught = {h['matched'] for h in ass_hits}
    assert {'美国众议院', '黄仁勋'} <= ass_caught, f'ASS tag-stripping failed: {ass_caught}'

    yesterday_titles = [
        '五角大楼突然将中国存储龙头移出黑名单，美国真松口了吗？',
        '被拉黑3年，256颗国产GPU拼超节点能赢英伟达吗？',
        '囤了最多AI芯片，美国为何被500道禁令和农民卡住？',
        '特朗普拒签AI芯片封锁法案却任其生效，怕什么？',
        '美国严防芯片外流，谷歌Gemini4代码却在圣诞被偷！',
        'Meta高管私下称AI掏空经济，美众院急召五大掌门！',
    ]
    benchmark = {}
    for t in yesterday_titles:
        th = guard.scan_text(t, layer='L1_cover', file='ai1230_benchmark', field='title')
        benchmark[t] = [(h['matched'], h['suggest']) for h in th]

    print(json.dumps({
        'selftest': 'PASSED',
        'rules_version': guard.version,
        'categories': {c['key']: {'label': c['label'], 'term_count': len(c['terms']), 'regex_count': len(c['regex_terms'])} for c in guard.categories},
        'allowlist_exact': guard.allowlist_exact,
        'yesterday_ai1230_benchmark': benchmark,
    }, ensure_ascii=False, indent=2))


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'selftest'
    guard = SensitiveGuard()
    if cmd == 'selftest':
        run_selftest()
        return
    if cmd == 'precheck':
        eps = sys.argv[2:] or ['1', '2', '3', '4', '5']
        reports = [scan_episode(guard, ep, strict_post_encode=False) for ep in eps]
        total_hits = sum(r['hit_count'] for r in reports)
        print(json.dumps({'passed': total_hits == 0, 'total_hits': total_hits, 'reports': reports}, ensure_ascii=False, indent=2))
        if total_hits > 0:
            raise SystemExit(1)
        return
    if cmd == 'full':
        assert len(sys.argv) == 3, 'usage: linter.py full <1..5>'
        ep = sys.argv[2]
        rep = scan_episode(guard, ep, strict_post_encode=True)
        out_dir = HERE / 'works' / f'ai1231-{ep}' / 'cinema'
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / 'sensitive-check.json'
        out_path.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({'saved': _rel(out_path), 'passed': rep['passed'], 'hit_count': rep['hit_count'], 'layer_counts': rep['layer_counts']}, ensure_ascii=False, indent=2))
        if not rep['passed']:
            print(json.dumps(rep['hits'][:20], ensure_ascii=False, indent=2))
            raise SystemExit(1)
        return
    raise SystemExit(f'Unknown linter command: {cmd}')


if __name__ == '__main__':
    main()
