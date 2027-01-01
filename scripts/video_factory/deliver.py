"""Authorized 5-episode AI chip & compute race sequential 1-by-1 pipeline. Never retry publish, always check receipts."""
import release as r
import sys, time, os, fcntl, shutil, subprocess, multiprocessing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

os.umask(0o077)
OUT_DIR = r.HERE / 'output'
EPISODES = ('1', '2', '3', '4', '5')


def purge_episode_materials(ep: str, *, force: bool = False) -> dict:
    """Record used URLs/SHA256 in used_sources_ledger.json, then physically delete all downloaded raw materials for this episode."""
    r.configure('ai1231-' + str(ep))
    if not force:
        for s in r.SITES:
            if not (r.path(s, 'publish').is_file() and r.path(s, 'official-readback').is_file()):
                return {'episode': str(ep), 'purged': False, 'reason': f'waiting_for_{s}_official_readback'}

    ledger_path = r.HERE / 'used_sources_ledger.json'
    ledger = r.read(ledger_path) if ledger_path.is_file() else {'used_urls': [], 'used_sha256': [], 'episodes': {}}
    used_urls = list(ledger.get('used_urls') or [])
    used_shas = list(ledger.get('used_sha256') or [])
    ep_urls, ep_shas, removed_files = [], [], []

    edl_p = r.M / 'edl.json'
    if edl_p.is_file():
        edl = r.read(edl_p)
        for src in edl.get('sources', []):
            u = src.get('id')
            h = src.get('file_sha256')
            if u and u not in ep_urls:
                ep_urls.append(u)
            if h and h not in ep_shas:
                ep_shas.append(h)

    media_p = r.HERE / f'media/{ep}.json'
    if media_p.is_file():
        for item in r.read(media_p):
            u = item.get('url')
            if u and u not in ep_urls:
                ep_urls.append(u)
            fp = Path(item.get('file', ''))
            if fp.is_file() and r.HERE in fp.resolve().parents:
                h = r.sha(fp)
                if h not in ep_shas:
                    ep_shas.append(h)
                fp.unlink(missing_ok=True)
                removed_files.append(str(fp.relative_to(r.HERE)))
            pp = Path(item.get('page', '')) if item.get('page') else None
            if pp and pp.is_file() and r.HERE in pp.resolve().parents:
                pp.unlink(missing_ok=True)
                removed_files.append(str(pp.relative_to(r.HERE)))
        media_p.unlink(missing_ok=True)
        removed_files.append(str(media_p.relative_to(r.HERE)))

    for u in ep_urls:
        if u not in used_urls:
            used_urls.append(u)
    for h in ep_shas:
        if h not in used_shas:
            used_shas.append(h)

    for sub in (r.HERE / f'media/ep{ep}', r.HERE / f'E{ep}/mux'):
        if sub.is_dir():
            shutil.rmtree(sub)
            removed_files.append(str(sub.relative_to(r.HERE)) + '/')

    ev_cache = r.HERE / 'evidence-cache'
    if ev_cache.is_dir():
        for f in sorted(ev_cache.glob(f'ep{ep}_*')):
            if f.is_file():
                f.unlink(missing_ok=True)
                removed_files.append(str(f.relative_to(r.HERE)))

    ledger['used_urls'] = used_urls
    ledger['used_sha256'] = used_shas
    ledger.setdefault('episodes', {})[str(ep)] = {
        'recorded_urls': ep_urls,
        'recorded_sha256': ep_shas,
        'purged': True,
        'purged_at': r.now(),
        'removed_count': len(removed_files),
    }
    r.save(ledger_path, ledger)
    print('purged episode materials', ep, 'urls=', len(ep_urls), 'removed=', len(removed_files), flush=True)
    return {'episode': str(ep), 'purged': True, 'recorded_urls': len(ep_urls), 'removed': removed_files}


def export_episode(i):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prefix = f'{int(i):02d}-' + r.TITLE
    for src_name, ext in (('cover.png', '.png'), ('master.mp4', '.mp4')):
        src = r.C / src_name
        dst = OUT_DIR / (prefix + ext)
        r.require(src.is_file(), f'missing {src}')
        if not dst.is_file() or r.sha(dst) != r.sha(src):
            tmp = dst.with_suffix(ext + '.tmp')
            shutil.copyfile(src, tmp)
            tmp.replace(dst)
        r.require(r.sha(dst) == r.sha(src), f'export hash mismatch {dst}')
    print('exported', r.D.name, prefix, flush=True)


def call(site, todo):
    try:
        t = time.monotonic()
        job = r.D.name
        if todo == 'send':
            r.require(not r.already(site), '账本已有同一编号，仅回查')
            r.block_duplicate(site, r.check((site,)))
            r.run(site, 'baseline')
            r.prepare(site)
            r.send(site)
            time.sleep(12)
        if todo in ('send', 'probe'):
            r.verify(site, automatic=(todo == 'send'))
        if todo in ('probe', 'public'):
            r.run(site, 'public')
        r.log(site, dict(project=job, elapsed=round(time.monotonic() - t)))
        return True
    except Exception as exc:
        r.error(site, exc)
        return False


def preflight():
    from services.factory_host_role import in_standby
    r.require(not in_standby(), '当前主机处于待机模式')
    status = {'beijing_date': r.today(), 'sites': {}}
    for site in r.SITES:
        st = r.cc.connection_state(site)
        status['sites'][site] = {
            'authenticated': bool(st.get('authenticated')),
            'state_code': st.get('state_code'),
            'prepared_item_id': st.get('prepared_item_id'),
            'updated_at': st.get('updated_at'),
        }
    r.log('preflight', status)


def site_queue(site, which):
    for i in which:
        r.configure('ai1231-' + i)
        if r.ledger_ok(site):
            r.log(site, ['已提交，仅回查', i])
            try:
                r.verify(site, automatic=True)
                r.run(site, 'public')
            except Exception as exc:
                r.error(site, exc)
            continue
        if r.already(site):
            r.log(site, ['存在未确认记录，暂停该条禁止重传', i])
            continue
        r.log(site, [i, '准备投稿', r.now()])
        if not call(site, 'send'):
            raise RuntimeError(f'{site} episode {i} 需核查平台状态')


def observe_site(site):
    if not r.ledger_ok(site):
        return False
    try:
        res = r.verify(site)
        f = r.path(site, 'official-readback')
        if not f.exists():
            return False
        obj = r.read(f)
        q = r.Q / 'history'
        q.mkdir(exist_ok=True)
        r.save(q / (site + '-' + str(int(time.time())) + '.json'), obj)
        return bool(res and r.run(site, 'public'))
    except Exception as x:
        r.error(site, x)
        return False


def livecheck(which):
    todo = {a: list(r.SITES) for a in which}
    for tick in range(9):
        for a, sites in list(todo.items()):
            if not sites:
                continue
            r.configure('ai1231-' + a)
            print('回查', r.D.name, r.now(), flush=True)
            with ThreadPoolExecutor(2) as p:
                results = list(p.map(observe_site, sites))
            todo[a] = [s for s, done in zip(sites, results) if not done]
        print('仍需核对', todo, flush=True)
        if not any(todo.values()):
            return
        if tick < 8:
            time.sleep(30 if tick < 4 else 50)


def refresh_home(site):
    assert site in r.SITES
    st = r.cc.connection_state(site)
    print('连接状态', site, st.get('state_code'), bool(st.get('authenticated')), st.get('prepared_item_id'), flush=True)
    if st.get('prepared_item_id'):
        print('存在待提交草稿，不刷新首页', flush=True)
        return
    from playwright.sync_api import sync_playwright
    port_file = r.cc.platform_directory(site) / 'profile/DevToolsActivePort'
    port = int(port_file.read_text().splitlines()[0])
    host = 'creator.douyin.com' if site == 'douyin' else 'cp.kuaishou.com'
    home = 'https://creator.douyin.com/creator-micro/home' if site == 'douyin' else 'https://cp.kuaishou.com/profile'
    with sync_playwright() as pw:
        ctx = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}', timeout=12000).contexts[0]
        p = ctx.pages[0]
        u = urlsplit(p.url)
        assert u.hostname and u.hostname.endswith(host.split('.', 1)[-1])
        body = p.locator('body').inner_text(timeout=7500)
        alerts = [t for t in ('安全验证', '验证码', '扫码登录', '请使用抖音扫码', '访问频繁') if t in body]
        print('页面检查', site, len(body), alerts, flush=True)
        if alerts:
            raise RuntimeError(f'{site} 出现人工验证或登录提示，已停止自动刷新: {alerts}')
        p.goto(home, wait_until='domcontentloaded', timeout=45000)
        p.wait_for_timeout(7500)
    print('刷新后状态', site, r.cc.connection_state(site).get('state_code'), flush=True)


def recover_unsubmitted(site, ep):
    assert site in r.SITES and ep in EPISODES
    r.configure('ai1231-' + ep)
    assert r.KEY not in r.cc._ledger(site) and not r.ledger_ok(site) and not r.path(site, 'official-readback').exists()
    st = r.cc.connection_state(site)
    assert st.get('authenticated') and st.get('prepared_item_id') in (None, r.KEY)
    pub = r.path(site, 'publish')
    pre = r.path(site, 'prepare')
    dest = r.Q / f'unsubmitted-{site}-{int(time.time())}'
    if pub.exists():
        rec = r.read(pub)
        orig = r.cc.command_result(site, rec['command_id'])
        for v in (rec, orig):
            assert v['status'] == 'failed' and v.get('submission_attempted') is False and not v.get('submission_uncertain') and not v.get('published')
        dest.mkdir(exist_ok=False)
        r.save(dest / 'unsubmitted.json', dict(verified=r.now(), site=site, reason=orig.get('message'), hashes=rec.get('hashes')))
        for f in [r.path(site, k) for k in ('prepare', 'publish', 'baseline', 'copy')] + [r.Q / f'{site}-attempt']:
            if f.is_file() and not f.is_symlink():
                f.rename(dest / f.name)
        print('已核实未点击提交并归档失败凭据', site, ep, dest.name, flush=True)
    elif pre.exists():
        rec = r.read(pre)
        assert rec['status'] == 'failed' and not st.get('prepared_item_id')
        dest.mkdir(exist_ok=False)
        pre.rename(dest / pre.name)
        print('已归档未完成的上传准备记录', site, ep, dest.name, flush=True)
    else:
        print('无需清理', site, ep, flush=True)


def main():
    op = sys.argv[1]
    if op == 'preflight':
        preflight()
        return
    if op == 'purge':
        force = '--force' in sys.argv[2:]
        eps = [x for x in sys.argv[2:] if x != '--force']
        assert eps and set(eps) <= set(EPISODES)
        with (r.HERE / 'release.py').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for i in eps:
                print(purge_episode_materials(i, force=force), flush=True)
        return
    if op == 'watch':
        res = subprocess.run([sys.executable, str(r.ROOT / 'scripts/platform_review_watch.py')], check=False)
        raise SystemExit(res.returncode)
    if op == 'refresh_home':
        refresh_home(sys.argv[2])
        return
    if op == 'recover_unsubmitted':
        with (r.HERE / 'release.py').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            recover_unsubmitted(sys.argv[2], sys.argv[3])
        return
    if op == 'playcheck':
        import playcheck
        which = sys.argv[2:]
        assert which and set(which) <= set(EPISODES)
        with ThreadPoolExecutor(2) as ex:
            list(ex.map(playcheck.test, which))
        return
    if op == 'covers':
        import covers
        which = sys.argv[2:]
        assert which and set(which) <= set(EPISODES)
        covers.sheet([img for i in which for img in covers.inspect(i)], 218, 388, 4, 'online' + ''.join(which))
        return
    if op == 'site_send':
        site = sys.argv[2]
        which = sys.argv[3:]
        assert site in r.SITES and which and set(which) <= set(EPISODES)
        with (r.HERE / 'release.py').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for i in which:
                r.configure('ai1231-' + i)
                if not r.already(site):
                    r.stage([site])
            site_queue(site, which)
        return
    if op == 'livecheck':
        which = sys.argv[2:]
        assert which and set(which) <= set(EPISODES)
        with (r.HERE / 'release.py').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            livecheck(which)
        return

    assert op in ('export', 'send', 'send_parallel', 'probe', 'public', 'archive')
    which = sys.argv[2:]
    assert which and len(set(which)) == len(which) and set(which) <= set(EPISODES)
    with (r.HERE / 'release.py').open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if op == 'send_parallel':
            for i in which:
                r.configure('ai1231-' + i)
                todo = [s for s in r.SITES if not r.already(s)]
                if todo:
                    r.stage(todo)
            ctx = multiprocessing.get_context('spawn')
            jobs = [ctx.Process(target=site_queue, args=(s, which)) for s in r.SITES]
            for job in jobs:
                job.start()
            while any(j.is_alive() for j in jobs):
                time.sleep(18)
                print('并行投稿进度', r.now(), [j.exitcode for j in jobs], flush=True)
            if any(j.exitcode for j in jobs):
                raise SystemExit(1)
            for i in which:
                purge_episode_materials(i)
            return
        for i in which:
            r.configure('ai1231-' + i)
            r.log('episode', [r.D.name, op, r.now()])
            try:
                if op == 'export':
                    export_episode(i)
                    continue
                if op == 'archive':
                    export_episode(i)
                    r.archive(r.check())
                    print('archive verified', i, flush=True)
                    continue
                if op == 'send':
                    todo = [s for s in r.SITES if not r.already(s)]
                    if todo:
                        r.stage(todo)
                else:
                    todo = [s for s in r.SITES if r.ledger_ok(s)]
                with ThreadPoolExecutor(max_workers=2) as pool:
                    ts = [pool.submit(call, s, op) for s in todo]
                    for a in ts:
                        a.result()
                if op in ('send', 'public'):
                    purge_episode_materials(i)
            except Exception as e:
                r.error('episode', e)


if __name__ == '__main__':
    main()
