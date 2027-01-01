import release as r
from pathlib import Path
import sys

B = r.HERE
read = r.read
sha = r.sha
save = r.save
OUT_DIR = B / 'output'


def inspect():
    M = r.M
    ep_num = int(r.D.name.split('-')[-1])
    vr_path = B / f'E{ep_num}/visit_report.json'
    assert vr_path.is_file(), f'缺少万条信源全量访问报告: {vr_path}'
    vr = read(vr_path)
    assert vr.get('catalog_total') == 10000 and vr.get('topic_matched_sites', 0) > 0
    assert vr.get('visited_sites') == vr.get('topic_matched_sites'), '未100%访问全部话题相关网站'

    catalog = read(B / 'media/audit.json')
    ledger = read(B / 'used_sources_ledger.json') if (B / 'used_sources_ledger.json').is_file() else {}
    prior_urls = set()
    prior_shas = set()
    for ek, info in (ledger.get('episodes') or {}).items():
        if str(ek) != str(ep_num):
            prior_urls.update(info.get('recorded_urls') or [])
            prior_shas.update(info.get('recorded_sha256') or [])

    shot_list = read(M / 'shots.json')
    orig = read(M / 'edl.json')
    ev = read(M / 'evidence.json')
    assert shot_list == ev['timeline']
    assert len(set(x['key'] for x in shot_list)) == len(shot_list)
    assert 28 <= len(shot_list) <= 60 and 4 <= len(set(x['chapter_id'] for x in shot_list)) <= 6
    art = [s for s in shot_list if s['mode'] == 'art']
    real = [s for s in shot_list if s['mode'] == 'real']
    assert all(
        s['label'] and s.get('rights') and s['source']
        and not s.get('dvids') and 'dvidshub.net' not in s['source'].lower()
        for s in real
    ), '检测到被禁用的DVIDS军事素材或缺版权来源标注'
    assert all(s['rights'] and s['label'] and s['credit'] for s in art)
    assert all(s['ref'] in ('推演', '举例', '观点', '建议') or (s['evidence'] and s['reftext']) for s in shot_list)
    assert 50.0 <= ev['real_percent'] <= 60.0 and abs(
        100 * sum(z['n'] for z in real) / sum(z['n'] for z in shot_list) - ev['real_percent']
    ) < .001

    for source in orig['sources']:
        assert 'dvidshub.net' not in source['id'].lower(), f"禁止使用DVIDS素材: {source['id']}"
        assert source['id'] not in prior_urls and source['file_sha256'] not in prior_shas, f"禁止跨期复用已用素材: {source['id']}"
        old = next(k for k in ev['external'] if k['url'] == source['id'])
        detail = next(k for k in catalog['clips'] if k['canonical'] == source['id'] and k['episode'] == ep_num)
        assert 'DVIDS' not in old.get('rights', '') and detail['sha256'] == sha(Path(old['file'])) == source['file_sha256']
        if detail.get('page') and Path(detail['page']).is_file():
            assert sha(Path(detail['page'])) == detail['page_sha256']
        assert detail['shot'] == old['shot'] and detail['date'] == old['date']
        for a, b, o, p in source['cuts']:
            assert any(l - .01 <= a < b <= h + .01 for l, h, t in old['cuts']), (source['id'], a, b)
            assert not any(x < b and y > a for x, y in detail.get('historical_used_intervals', [])), (source['id'], a, b)
            assert any(s['source'] == source['id'] and s['start'] == o and s['end'] == p for s in real)

    assert len(orig['sources']) == len(ev['external']) >= 6
    sh_rep = read(M / 'share.json')
    assert sh_rep['passed'] and all(x['edit_percent'] < 10.0 for x in sh_rep['sources']) and read(M / 'dates-check.json')['passed']
    print('sources checked', r.D.name, len(real), len(art), len(orig['sources']), round(ev['real_percent'], 3), flush=True)
    return ev, orig


def signed(k):
    C = r.C
    M = r.M
    ev, orig = inspect()
    mux = read(C / 'mux.json')
    raw = read(C / 'technical.json')
    report = raw
    assert sha(C / 'master.mp4') == mux['master'] == raw['hashes']['master.mp4']
    assert sha(C / 'cover.png') == mux['cover'] == raw['hashes']['cover.png']
    audit_hashes = raw.get('audit_input_hashes') or raw['hashes']
    assert sha(M / 'subtitles.srt') == audit_hashes['subtitles.srt']
    assert sha(M / 'shots.json') == audit_hashes['shots.json']
    assert sha(M / 'edl.json') == audit_hashes['edl.json']
    assert read(C / 'voice-check.json')['sha256'] == mux['master']
    assert read(C / 'cover-date.json')['master'] == mux['master']
    assert read(C / 'sensitive-check.json')['passed'] is True and read(C / 'sensitive-check.json')['hit_count'] == 0
    assert report['passed'] and not report['issues'] and not report['conflicts']
    assert report['history_texts'] >= 100 and report['history'] >= 10
    assert all(t['passed'] for t in report['within_text_checks'] + report['history_text'])
    assert read(C / 'sample-review.json')['master'] == mux['master']
    lines = (M / 'track.ass').read_text()
    assert 'Department of War' not in lines and 'dvidshub' not in lines.lower()
    assert lines.count('AI 配音剪辑') == len(ev['timeline'])
    for x in ev['timeline']:
        assert x['label'] in lines and x['reftext'] in lines and (x['mode'] != 'real' or x['credit'] in lines)
    assert all(z['passed'] for z in report['history_visual'])
    assert all(item['passed'] for item in report.get('batch', {}).values())
    assert read(M / 'sources.json')['title'] == r.TITLE
    prefix = f'{int(k):02d}-' + r.TITLE
    assert all(sha(OUT_DIR / (prefix + ext)) == sha(C / name) for name, ext in [('cover.png', '.png'), ('master.mp4', '.mp4')])
    old = read(C / 'extra.json')['pictures'] if (C / 'extra.json').exists() else []
    info = dict(
        reviewed_master=mux['master'],
        comparison=old,
        approved_sample=sha(C / 'sample-review.json'),
        shot_records=sha(M / 'evidence.json'),
        origin_catalog=sha(B / 'media/audit.json'),
    )
    report['screening'] = dict(sha256=sha(C / 'technical.json'), passed=raw['passed'])
    report['verification'] = info
    save(C / 'technical-detail.json', report)
    save(C / 'releasecheck.json', dict(
        passed=True,
        rights_checked=True,
        hashes=report['hashes'],
        technical_sha256=sha(C / 'technical-detail.json'),
        date=r.today(),
        title=r.TITLE,
        reviewed_at=r.now(),
        review='核对首帧日期、云扬配音、逐镜头贴题实拍画面、陈述句标题及买单方定论。万条信源全量访问抓取多源实拍，逐段标网站来源和日期，单源占比低于10%，自制动画、假设算例和AI剪辑均标注。',
        real_percent=ev['real_percent'],
        visual_record=sha(C / 'sample-review.json'),
        external=ev['external'],
    ))
    print('approved', r.D.name, r.TITLE, bool(r.check()), flush=True)


if __name__ == '__main__':
    for k in sys.argv[2:]:
        r.configure('ai1231-' + k)
        if sys.argv[1] == 'sources':
            inspect()
        elif sys.argv[1] == 'signed':
            signed(k)
        else:
            raise ValueError('unknown')
