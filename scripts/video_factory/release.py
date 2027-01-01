"""One title, one approved master per episode. Import and state never stage files.

python -B .runtime/ai5_1231/release.py state|check|archive|all|verify|public|audit [douyin|kuaishou]
'all' is an explicit posting command. A submitted or uncertain job can only be checked.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
P = (HERE / 'works').resolve()
P.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(HERE), str(ROOT/'backend'), str(ROOT/'scripts')]
from services import creator_connector as cc
from services.factory_short_caption import caption_text, DOUYIN_CAPTION_LIMIT

SITES = ('douyin','kuaishou')
SPEC = {
    'ai1231-1': ('ai1231-20261231-01', '精炼铜加征15%门槛落地，AI机房供电成本层层转嫁'),
    'ai1231-2': ('ai1231-20261231-02', '谷家自研芯片出货追平绿厂，2027算力格局双层洗牌'),
    'ai1231-3': ('ai1231-20261231-03', '新加坡彻查576台算力服务器，跨区串货红利加速终结'),
    'ai1231-4': ('ai1231-20261231-04', '936项进口税率元旦调整，国产半导体装备迎降本窗口'),
    'ai1231-5': ('ai1231-20261231-05', '豪掷32亿美元自建电厂，马斯克与北美超算掀起脱网潮'),
}
TZ = ZoneInfo('Asia/Shanghai')
DISCLOSURE = {'douyin': '内容由AI生成', 'kuaishou': '内容为AI生成'}
LABELS = ('已发布', '审核中', '审核不通过', '已下架', '已删除', '仅自己可见', '未通过',
          '处理中', '转码中', '不适宜公开', '流量减少', '作品违规', '不推荐', '审核失败',
          '仅粉丝可见', '仅好友可见', '已被禁止播放', '相似作品', '减少推荐', '限制推荐',
          '限制传播', '审核未通过', '高度相似', '违规下架')
LIVE = ('stage','archive','baseline','prep','send','all')


def require(ok, why):
    if not ok:
        raise ValueError(why)


def now():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(TZ).strftime('%Y.%m.%d')


def log(site, msg):
    print(site, json.dumps(msg, ensure_ascii=False), flush=True)


def read(p):
    require(p.is_file() and not p.is_symlink() and p.resolve()==p, f'未找到可用 {p.name}')
    return json.loads(p.read_text(encoding='utf-8-sig'))


def save(p, obj):
    require(p.parent.resolve()==p.parent and not p.is_symlink(), '输出位置不能为软链接')
    with tempfile.NamedTemporaryFile(mode='w', dir=p.parent, encoding='utf-8', delete=False) as tmp:
        json.dump(obj, tmp, ensure_ascii=False, indent=2, allow_nan=False)
        tmp.write('\n')
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name,p)


def sha(path):
    require(path.is_file() and not path.is_symlink() and path.resolve()==path and path.stat().st_size,
            f'无法核验 {path.name}')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def path(site, what):
    return Q / f'{site}-{what}.json'


def configure(slug):
    global D, C, M, Q, KEY, TITLE, DATE, STAGE, MATCH
    require(slug in SPEC, '项目名不在本批')
    D = P / slug
    require(D.resolve()==D and D.is_dir(), '工程目录不匹配')
    C,M,Q = D/'cinema', D/'cut', D/'receipt'
    KEY, TITLE = SPEC[slug]
    DATE = today()
    STAGE = ROOT/'backend/storage/factory/deliveries'/KEY
    # Tolerate the portal normalizing or hiding punctuation and spaces.
    MATCH = re.compile(r'[\s，,、。？！!?：:]*'.join(re.escape(c) for c in TITLE if c.isalnum()), re.I)


def copy_for(site):
    source = read(HERE/'copy.json')[D.name][site]
    text, tags = source.get('caption'), source.get('tags')
    require(isinstance(text, str) and text.strip() and isinstance(tags,list) and tags,
            '缺少正文或关联话题')
    text = text.strip()
    if not text.startswith(DATE):
        require(not re.match(r'^20\d\d[./-]\d\d[./-]\d\d', text), '文案日期与投稿日不同')
        text = DATE+' 发布'+(' ' if site=='douyin' else '\n')+text
    require(re.match(re.escape(DATE)+r'(?:\s|发布|$)',text), '请分开标记发布日期')
    text = re.sub(r'^(\d{4}\.\d\d\.\d\d)发布',r'\1 发布',text)
    if not re.search(r'AI\s*(?:配音|解说).{0,4}剪辑', text, re.I):
        text += ' AI配音剪辑'
    require(all(isinstance(t,str) and re.fullmatch(r'[^#＃\s]+', t) for t in tags)
            and len(set(tags)) == len(tags), '话题须用不含井号、空格的独立词条，不可重复')
    config = cc.PLATFORMS[site]
    require(len(TITLE)<=config['title_limit'], '标题超过当前连接器允许长度')
    require(len(tags)<= (4 if site=='kuaishou' else 10), '话题数超过当前平台上限')
    if site=='kuaishou':
        require(len(tags)+len(re.findall(r'(?<!\S)#[^\s#]+', text))<=4,
                '快手最多4个话题，含正文内话题')
    combined = caption_text(text,tags)
    limit = DOUYIN_CAPTION_LIMIT if site=='douyin' else config['caption_limit']
    require(len(combined)<=limit and len(text)+sum(len(t)+2 for t in tags)<=config['caption_limit'],
            f'{site} 正文及话题共{len(combined)}字，上限{limit}')
    return dict(title=TITLE, caption=text, tags=tags)


def data(site):
    payload = dict(item_id=KEY, **copy_for(site), video_path=str(STAGE / f'{site}.mp4'),
                   ai_generated=True, allow_download=False)
    if site == 'kuaishou':
        payload['cover_path'] = str(STAGE / 'cover.png')
    return payload


def active():
    from services.factory_host_role import in_standby
    require(not in_standby() and not (D/'pause').exists() and not (HERE/'pause').exists(), '当前待机或工程已暂停')
    require(today()==DATE, '已跨北京时间零点，需按新日期重审')


def check(sites=SITES):
    import check_clip_share
    import check_news_dates
    report = read(C/'releasecheck.json')
    require(report.get('passed') is True and report.get('rights_checked') is True,
            '未通过成片或授权审核')
    require(report.get('date')==today()==DATE, '投稿日已改变，需重做封面和片头并复审')
    hashes = {name:sha(C/name) for name in ('master.mp4','cover.png')}
    require(hashes==report.get('hashes'), '定稿与审核清单不同')
    q = read(C/'technical-detail.json')
    require(q['screening']['sha256']==sha(C/'technical.json') and q['verification']['reviewed_master']==hashes['master.mp4'], '原始全量检查或逐组复核版本不符')
    require(sha(C/'technical-detail.json')==report.get('technical_sha256') and q.get('passed') is True
            and q.get('hashes')==hashes and not any(q.get(k) for k in ('issues','error','conflicts'))
            and q.get('slug',D.name)==D.name, '技术报告与审核版本不符或存在冲突')
    require(q.get('history') and q.get('history_texts'), '技术报告缺少历史画面和口播查重')
    require({f'ai1231-{j}' for j in range(1, int(D.name.split('-')[-1])) if (P / f'ai1231-{j}' / 'cinema/master.mp4').is_file()} <= set(q.get('batch') or {}) <= set(SPEC)-{D.name},'缺少同批前置作品的交叉查重')
    for entry in (q.get('batch') or {}).values():
        require(entry.get('passed') is True, '同批作品查重未通过')
    for name,digest in (q.get('audit_input_hashes') or {}).items():
        require(Path(name).name == name and sha(M/name)==digest, '剪辑表或字幕在质检后被更改')
    for slug,refs in (q.get('batch_input_hashes') or {}).items():
        require(slug in SPEC and slug!=D.name, '批次比对对象异常')
        for name,digest in refs.items():
            f=P/slug/name
            require(f.resolve().is_relative_to(P/slug) and sha(f)==digest, '同批作品在比对后已更改')
    if q.get('script_sha256'):
        require(q['script_sha256']==sha(D/'script.txt'), '口播文稿在质检后被更改')
    date = read(C/'cover-date.json')
    require(date['label'].strip().split()[0]==DATE and date['master']==hashes['master.mp4']
            and date['cover']==hashes['cover.png'], '首帧、封面版本或日期不匹配')
    voice = read(C/'voice-check.json')
    coef = float(voice['mix_correlation'])
    require(voice['sha256']==hashes['master.mp4'] and math.isfinite(coef) and .97<coef<=1.000001,
            '声音复核或成片校验值不匹配')
    sha(M/'mix.wav')
    sha(M/'subtitles.srt')
    dates = check_news_dates.check(read(M/'dates.json'))
    require(dates['passed'] and dates==read(M/'dates-check.json'), '新闻和引用日期未通过当日复查')
    from decimal import Decimal
    sha(M/'edl.json')
    share = check_clip_share.check(json.loads((M/'edl.json').read_text(),parse_float=Decimal))
    require(share['passed'] and share==q.get('clip_share'), '素材占比或连续引用未通过复核')
    for site in sites:
        copy_for(site)
    return hashes


def archive_signature(hashes):
    from services import factory_output_store as store
    assets = dict(video_path=C/'master.mp4',cover_path=C/'cover.png',
                  audio_path=M/'mix.wav', subtitle_path=M/'subtitles.srt')
    manifest, _ = store.describe_files(TITLE,assets,[D])
    key,_ = store.validate(manifest)
    ids = {p.name:manifest['assets'][role]['sha256'] for role,p in assets.items()}
    require(all(ids[k]==h for k,h in hashes.items()), '归档输入被修改')
    return dict(sha256=key,hashes=hashes,asset_hashes=ids,
                technical_sha256=sha(C/'technical-detail.json'),release_sha256=sha(C/'releasecheck.json'),
                date=DATE,title=TITLE)


def archived(hashes):
    a = read(C/'archive.json')
    require(a.get('state')=='verified' and a.get('files')==4 and
            all(a.get(k)==v for k,v in archive_signature(hashes).items()), '归档回执、媒体或审核版本不符')


def archive(hashes):
    active()
    if (C/'archive.json').exists():
        archived(hashes)
        return
    signature = archive_signature(hashes)
    cmd = [sys.executable, '-B', ROOT/'scripts/factory_archive.py','save','--title',TITLE,
           '--video',C/'master.mp4','--cover',C/'cover.png','--audio',M/'mix.wav','--subtitles',M/'subtitles.srt']
    result = json.loads(subprocess.check_output(cmd,cwd=ROOT))
    require(result.get('state')=='verified' and result.get('files')==4 and
            result.get('sha256')==signature['sha256'] and signature==archive_signature(hashes),
            '四项归档校验失败，未投稿')
    save(C/'archive.json', {**result,**signature})
    archived(hashes)


def block_duplicate(site, hashes):
    require(KEY not in cc._ledger(site) and not (Q/f'{site}-attempt').exists()
            and not path(site,'publish').exists(), '已有投递记录，禁止重发')
    for f in P.rglob(f'{site}-publish.json'):
        if not f.is_file() or f.is_symlink() or f.parent==Q:
            continue
        other = read(f)
        if other.get('status') not in ('submitted','running','queued') and not other.get('submission_uncertain'):
            continue
        if other.get('item_id')==KEY or (other.get('hashes') or {}).get('master.mp4')==hashes['master.mp4']:
            raise ValueError('历史提交已关联同一作品编号或成片')
        cp=f.parent/(site+'-copy.json')
        if cp.is_file():
            if MATCH.search(str(read(cp).get('title',''))):
                raise ValueError('同平台已有同标题交付')


def stage(sites):
    active()
    hashes = check(sites)
    for site in sites:
        block_duplicate(site,hashes)
    archive(hashes)
    require(STAGE.resolve()==STAGE, '投递目录不可重定向')
    STAGE.mkdir(parents=True, exist_ok=True)
    for name, target in [('cover.png','cover.png')]+[('master.mp4',s+'.mp4') for s in sites]:
        dest=STAGE/target
        require(not dest.is_symlink(), '投递文件不能是软链接')
        if not dest.exists():
            with tempfile.NamedTemporaryFile(dir=STAGE, delete=False) as tmp:
                with (C/name).open('rb') as src:
                    shutil.copyfileobj(src,tmp)
            part=Path(tmp.name)
            require(sha(part)==hashes[name], '暂存文件校验失败')
            os.replace(part,dest)
        require(sha(dest)==hashes[name], '投递目录已有另一版本，本次不覆盖')
    for site in sites:
        payload = data(site)
        normalized = cc._payload(site,'prepare',payload)
        require(all(normalized.get(k)==v for k,v in payload.items()),'连接器将改变文案或平台参数')
    log('stage', list(sites))


def ledger_ok(site):
    entry = cc._ledger(site).get(KEY, {})
    return entry.get('status') == 'submitted' and cc._valid_evidence(site, entry.get('evidence'))


def summary(result):
    keys = ('platform', 'action', 'command_id', 'status', 'item_id', 'updated_at',
            'submission_revision', 'submission_attempted', 'published', 'uploaded',
            'ai_disclosure', 'submission_uncertain')
    out = {k: result[k] for k in keys if k in result}
    for k, fields in [('cover_evidence', ('item_id', 'file_sha256', 'status')),
                      ('evidence', ('type', 'success', 'code'))]:
        if isinstance(result.get(k), dict):
            out[k] = {f: result[k][f] for f in fields if f in result[k]}
    return out


def snapshot(site):
    st = cc.connection_state(site)
    row = dict(authenticated=st.get('authenticated'), updated_at=st.get('updated_at'), busy_other=st.get('prepared_item_id') not in (KEY,None), connection=st.get('state_code'),
               prepared_here=st.get('prepared_item_id') == KEY, submitted=ledger_ok(site),
               attempted=(Q / f'{site}-attempt').exists())
    for op in ('prepare', 'publish', 'official-readback'):
        p = path(site, op)
        if not p.exists():
            continue
        info = read(p)
        if info.get('command_id'):
            info = summary(cc.command_result(site, info['command_id']))
        row[op] = {k: info[k] for k in ('status', 'ai_disclosure', 'labels', 'public_url',
                                        'checked_at', 'submission_uncertain') if k in info}
    log(site, row)


def issue(site, op, hashes):
    record = path(site, op)
    old = read(record) if record.exists() else {}
    if old.get('command_id') and old.get('status') in ('queued', 'running'):
        require(old.get('hashes') == hashes, '上次命令关联的文件不同')
        result = cc.command_result(site, old['command_id'])
    else:
        active()
        if op == 'publish':
            require(not record.exists(), '已有提交记录，只允许读取结果')
            (Q / f'{site}-attempt').touch(exist_ok=False)
        result = cc.submit_command(site, op, data(site) if op == 'prepare' else {'item_id': KEY})
    for step in range(2000):
        final = result['status'] not in ('running', 'queued')
        if final or step % 20 == 0:
            save(record, {**summary(result), 'hashes': hashes})
            log(site, [op, result['status']])
        if final:
            if result['status'] == 'failed':
                message = re.sub(r'https?://\S+|[\w@.:/=-]{32,}', '…', str(result.get('message', '')))[:140]
                log(site, message)
            return result
        time.sleep(1)
        result = cc.command_result(site, result['command_id'])
    raise TimeoutError(op)




def same_date(isoformat):
    stamp=datetime.fromisoformat(isoformat)
    return stamp.tzinfo is not None and stamp.astimezone(TZ).strftime('%Y.%m.%d') == DATE


def guard(site):
    active()
    hashes = check((site,))
    archived(hashes)
    block_duplicate(site,hashes)
    baseline = read(path(site,'baseline'))
    require(baseline.get('site')==site and baseline.get('title')==TITLE and baseline.get('item_id')==KEY
            and baseline.get('hashes')==hashes and baseline.get('recent')==baseline.get('matched')==0
            and baseline.get('exact',0)==0 and same_date(baseline['checked_at']), '未通过当日后台查重')
    state=cc.connection_state(site)
    require(state.get('authenticated') and state.get('prepared_item_id') in (None,KEY),
            '账号尚未就绪或尚有其他作品待提交')
    require(sha(STAGE/f'{site}.mp4')==hashes['master.mp4'] and sha(STAGE/'cover.png')==hashes['cover.png'],
            '投递文件发生变化')
    return hashes


def prepared(site,hashes,online=True):
    p=read(path(site,'prepare'))
    require(p.get('hashes')==hashes and p.get('status')=='prepared' and p.get('uploaded') is True
            and p.get('platform')==site and p.get('item_id')==KEY and p.get('ai_disclosure')==DISCLOSURE[site],
            '准备回执、作品或AI声明不符')
    if online:
        require(read(path(site,'copy'))==copy_for(site), '文案与准备版本不一致')
    if site=='kuaishou':
        cover=p.get('cover_evidence') or {}
        require(cover.get('status')=='applied' and cover.get('item_id')==KEY
                and cover.get('file_sha256')==hashes['cover.png'], '快手封面未应用到本作品')


def prepare(site):
    hashes=guard(site)
    old=path(site,'prepare')
    prior=read(old) if old.exists() else {}
    state=cc.connection_state(site)
    if prior.get('status')=='prepared' and state.get('prepared_item_id')==KEY:
        prepared(site,hashes)
        return
    if prior.get('status') in ('running','queued') or state.get('prepared_item_id')==KEY:
        require(read(path(site,'copy'))==copy_for(site) and prior.get('hashes')==hashes,
                '待提交文案或成片版本发生变化')
    else:
        save(path(site,'copy'),copy_for(site))
    issue(site,'prepare',hashes)
    prepared(site,hashes)


def send(site):
    hashes=guard(site)
    prepared(site,hashes)
    require(cc.connection_state(site).get('prepared_item_id')==KEY, '后台待提交项目不符')
    result=issue(site,'publish',hashes)
    require(result.get('status')=='submitted' and result.get('item_id')==KEY
            and result.get('platform')==site and ledger_ok(site), '没有有效提交回执，禁止自动重发')


def public_url(site,raw):
    from platform_review_probe import _link_id
    work=_link_id(site,raw)
    if not work:
        return None
    return ('https://www.douyin.com/video/' if site=='douyin' else 'https://www.kuaishou.com/short-video/')+work


def receipt_version(site):
    sent=read(path(site,'publish'))
    require(sent.get('status')=='submitted' and sent.get('action')=='publish' and
            sent.get('platform')==site and sent.get('item_id')==KEY and not sent.get('submission_uncertain')
            and ledger_ok(site), '账本或提交回执未确认，禁止自动重发')
    hashes=sent['hashes']
    report=read(C/'releasecheck.json')
    require(report['passed'] and report['rights_checked'] and report['hashes']==hashes
            and report['technical_sha256']==sha(C/'technical-detail.json') and read(C/'technical-detail.json')['hashes']==hashes
            and read(C/'archive.json')['hashes']==hashes and read(C/'archive.json')['state']=='verified'
            and read(C/'archive.json')['release_sha256']==sha(C/'releasecheck.json'),
            '提交版本与本片审核、技术或归档回执不相符')
    require(hashes=={f:sha(C/f) for f in ('master.mp4','cover.png')}, '本地版本与提交版本不同')
    copy=read(path(site,'copy'))
    require(copy['title']==TITLE and copy['caption'].startswith(report['date']) and
            same_date(sent['updated_at']), '后台回查日期或标题不匹配')
    prepared(site,hashes,online=False)
    return hashes,copy


def screenshot(site,card):
    el=card.locator('.video-item__cover' if site=='kuaishou' else '[class*=cover] img, img[class*=cover]').first
    if not el.count():
        el=card.locator('img').first
    if not el.count() or not el.is_visible():
        return None
    raw=el.screenshot(timeout=5000, type='png')
    require(raw.startswith(b'\x89PNG') and len(raw)>512, '平台列表缩略图为空')
    dest=Q/(site+'-listing.png')
    require(not dest.is_symlink(), '缩略图路径异常')
    dest.write_bytes(raw)
    return sha(dest)


def list_check(site, before):
    from playwright.sync_api import sync_playwright
    if before:
        active()
        hashes = check((site,))
        block_duplicate(site, hashes)
        cp = copy_for(site)
    else:
        hashes,cp=receipt_version(site)
    require(cc.connection_state(site).get('authenticated'), '创作后台登录失效')
    dy = site == 'douyin'
    target = cc.REPLACEMENT_MANAGE_PAGES[site]
    info, links, opened = {}, set(), []

    def collect(obj):
        if isinstance(obj, list):
            for child in obj:
                collect(child)
        elif isinstance(obj, dict):
            if any(MATCH.search(str(obj.get(k, ''))) for k in ('desc', 'caption', 'title', 'item_title', 'share_title')):
                shared = obj.get('share_info') or {}
                link = public_url(site, obj.get('share_url') or shared.get('share_url'))
                identity = str(obj.get('aweme_id', ''))
                if dy and not link and re.fullmatch(r'\d{18,20}', identity):
                    link = 'https://www.douyin.com/video/' + identity
                if link:
                    links.add(link)
                status = obj.get('status')
                if isinstance(status, dict):
                    for key in ('is_delete', 'is_prohibited', 'is_private', 'private_status'):
                        if type(status.get(key)) in (bool, int):
                            info[key] = status[key]
            for child in obj.values():
                if isinstance(child, (list, dict)):
                    collect(child)

    def observed(response):
        try:
            url = urlsplit(response.url)
            if (url.hostname == urlsplit(target).hostname and response.request.resource_type in ('xhr', 'fetch')
                    and 'json' in response.headers.get('content-type', '') and
                    re.search('aweme|item|post|work|video|manage|photo|list', url.path)):
                collect(response.json())
        except Exception:
            # DOM verification is still required, even if a response could not be decoded.
            return

    with sync_playwright() as pw:
        port = int((cc.platform_directory(site) / 'profile/DevToolsActivePort').read_text().splitlines()[0])
        browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}', timeout=10000)
        page = browser.contexts[0].new_page()
        page.set_default_timeout(9000)
        page.on('popup', lambda popup: opened.append(popup))
        page.on('response', observed)
        try:
            page.goto(target, wait_until='domcontentloaded', timeout=40000)
            selector = 'article[class*=creator-work-card]' if dy else '.video-item'
            cards = page.locator(selector)
            cards.first.wait_for(state='visible', timeout=33000)
            page.wait_for_timeout(1600)
            require(urlsplit(page.url).hostname == urlsplit(target).hostname, '作品列表跳转到非预期页面')
            matched = cards.filter(has_text=MATCH)
            recent = matched.count()
            search = page.locator('input[placeholder*="作品"]:visible,input[placeholder*="搜索"]:visible,input[placeholder*="标题"]:visible')
            exact = None
            if not recent and search.count() == 1:
                search.fill(TITLE)
                search.press('Enter')
                page.wait_for_timeout(4200)
                exact = matched.count()
            info.update(checked_at=now(), site=site, title=TITLE, recent=recent, matched=matched.count())
            if exact is not None:
                info['exact'] = exact
            info.update(hashes=hashes,item_id=KEY)
            if before:
                require(not recent and not exact and not links, '同名作品已经存在，未投稿')
                save(path(site, 'baseline'), info)
                return info
            require(info['matched'] == 1, f"匹配到 {info['matched']} 条作品，需继续核对")
            text = matched.inner_text()
            compact = lambda value: re.sub(r'\s+', '',value)
            title_visible=compact(TITLE) in compact(text)
            ai_visible=bool(re.search(r'AI\s*(?:配音|解说|剪辑|制作|生成|辅助)',text,re.I))
            from platform_review_probe import SAFE
            info.update(labels=[v for v in dict.fromkeys([*LABELS,*sorted(SAFE)]) if v in text],
                        tags_visible=[v for v in cp['tags'] if v in text],
                        title_visible=title_visible, date_visible=DATE in text,
                        description_visible=compact(cp['caption']) in compact(text),
                        marked='AI生成' in text, ai_caption_visible=ai_visible,
                        copy_matched=title_visible and DATE in text and ai_visible)
            try:
                shot=screenshot(site,matched)
                if shot:info['listing_sha256']=shot
            except Exception:
                info['listing_unavailable']=True
            for a in matched.locator('a[href]').all():
                link = public_url(site, a.get_attribute('href'))
                if link:
                    links.add(link)
            if not dy and '已发布' in text and not links:
                matched.locator('.video-item__cover').click()
                page.wait_for_timeout(3200)
                detail = opened[0] if opened else page
                link = public_url(site, detail.url)
                if link:
                    links.add(link)
                elif urlsplit(detail.url).hostname == 'cp.kuaishou.com':
                    for a in detail.locator('[role=dialog] a[href],.el-dialog a[href]').all():
                        link = public_url(site, a.get_attribute('href'))
                        if link:
                            links.add(link)
            if len(links) == 1:
                info['public_url'] = next(iter(links))
            elif links:
                info['ambiguous_links'] = len(links)
            info['submission_confirmed'] = ledger_ok(site)
            if info.get('public_url'):
                info['work_id']=info['public_url'].strip('/').rsplit('/',1)[-1]
            record=path(site,'official-readback')
            if record.exists():
                prior=read(record)
                if prior.get('work_id'):
                    if not info.get('work_id'):
                        save(path(site,'readback-pending'),info)
                        return info
                    require(prior['work_id']==info['work_id'],'官方作品编号发生变化，暂停覆盖')
            save(record,info)
            return info
        finally:
            for item in opened + [page]:
                if not item.is_closed():
                    item.close()




def already(site):
    return KEY in cc._ledger(site) or (Q/f'{site}-attempt').exists() or path(site,'publish').exists()


def healthy(site, rr):
    from platform_review_probe import LABELS as groups
    labels=set(rr.get('labels') or [])
    issue=any(labels.intersection(groups[k]) for k in ('rejected','limited','reviewing','processing'))
    private=any(rr.get(k) for k in ('is_delete','is_prohibited','is_private','private_status'))
    return bool(rr.get('public_url') and rr.get('submission_confirmed') and rr.get('work_id')
                and not issue and not private and not (labels-set(groups['published']))
                and (site=='douyin' or labels.intersection(groups['published'])))


def verify(site, automatic=False):
    p=path(site,'publish')
    require(p.is_file(),'没有本片提交回执，不能据此重发')
    old=read(p)
    if old.get('command_id') and old.get('status') in ('queued','running'):
        latest=cc.command_result(site,old['command_id'])
        require(latest.get('command_id')==old['command_id'], '无法确认原命令状态')
        save(p,{**summary(latest),'hashes':old['hashes']})
    for delay in ((8,35,90) if automatic else (0,)):
        if delay:
            time.sleep(delay)
        try:
            out=list_check(site,False)
        except Exception as exc:
            if automatic and delay<90:
                log(site,['正在等待平台回查',type(exc).__name__])
                continue
            raise
        log(site,{k:out[k] for k in ('labels','public_url','work_id','matched','title_visible','date_visible',
                                     'submission_confirmed','copy_matched','tags_visible','listing_unavailable') if k in out})
        if healthy(site,out):
            return bool(out.get('copy_matched') and out.get('listing_sha256') and
                        set(read(path(site,'copy'))['tags'])<=set(out['tags_visible']))
        if set(out.get('labels') or [])-{'已发布','转码中','处理中','审核中','发布中','待审核'}:
            break
    return False


def audit(site, public=False):
    import platform_review_watch as watch
    hashes,copy=receipt_version(site)
    rr=read(path(site,'official-readback'))
    proof=watch.receipt(Q,site,cc._ledger(site),0)
    require(proof and proof['id']==rr.get('work_id') and proof['date']==DATE
            and proof['title']==TITLE and proof.get('item')==KEY and proof['master']==hashes['master.mp4'],
            '官方回查和监控账本未匹配')
    require(rr.get('item_id')==KEY and rr['hashes']==hashes and rr['matched']==1
            and rr.get('title_visible') and rr.get('date_visible') and rr.get('copy_matched')
            and set(copy['tags'])<=set(rr.get('tags_visible',[])), '回查中的标题、日期、话题或声明不完整')
    require(rr.get('listing_sha256')==sha(Q/(site+'-listing.png')), '未核实官方列表封面')
    require(healthy(site,rr), '作品审核或传播状态仍需复核')
    require(any(item['key']==proof['key'] for item in watch.discover(site,0)), '后台监控没有识别本作品')
    if public and site=='douyin':
        share=read(path(site,'share-check'))
        require(share['work_id']==proof['id'] and share['tags'] and share['play_address'] and share['cover']
                and (share['title_in_desc'] or share['title_exact'] or share['title_normalized'])
                and share['cover_sha256']==sha(Q/'douyin-public-cover.img')
                and abs(share['duration']-read(C/'technical-detail.json')['seconds']*1000)<100,
                '抖音官方分享页核验不完整')
    log(site,{'title':TITLE,'url':rr['public_url'],'work_id':proof['id'],'labels':rr['labels'],
              'cover_verified_by_hash':site=='kuaishou','review_watcher':True})
    return proof


def run(site,op):
    if op=='public':
        if site=='douyin':
            from public import fetch
            receipt_version(site)
            fetch(Q)
        return bool(audit(site,public=True))
    if op=='audit':
        return bool(audit(site,public=True))
    if op=='verify':
        return verify(site)
    if already(site):
        snapshot(site)
        if op=='all':
            return verify(site,True)
        raise ValueError('已有命令或提交记录，仅可回查')
    if op in ('baseline','all'):
        row=list_check(site,True)
        log(site,{'recent':row['recent'],'exact':row.get('exact'),'matched':row['matched']})
    if op in ('prep','all'):
        prepare(site)
    if op in ('send','all'):
        send(site)
    return verify(site,True) if op=='all' else True


def dispatch(slug=None):
    parser=argparse.ArgumentParser(description=__doc__)
    if not slug:
        parser.add_argument('slug',choices=tuple(SPEC))
    parser.add_argument('op',choices=('state','check','archive','stage','baseline','prep','send','verify','public','audit','all'))
    parser.add_argument('sites',nargs='*',metavar='SITE')
    args=parser.parse_args()
    configure(slug or args.slug)
    sites=list(dict.fromkeys(args.sites or SITES))
    if not set(sites)<=set(SITES):
        parser.error('平台只能为 douyin 或 kuaishou')
    if args.op=='state':
        for s in sites:
            snapshot(s)
        return 0
    if args.op=='check':
        hashes=check(sites)
        for s in sites:
            block_duplicate(s,hashes)
            cp=copy_for(s)
            log(s,dict(checked=True,title_length=len(TITLE),caption_length=len(caption_text(cp['caption'],cp['tags'])),
                       has_cover_upload=s=='kuaishou',master=hashes['master.mp4'][:12]))
        return 0
    global DATE
    if args.op in ('verify','public','audit') or (args.op=='all' and all(already(s) for s in sites)):
        DATE=read(C/'releasecheck.json')['date']
    os.umask(0o077)
    if args.op in LIVE:
        require(Q.resolve()==Q,'回执目录不能重定向')
        Q.mkdir(exist_ok=True)
    else:
        require(Q.is_dir() and Q.resolve()==Q,'没有本项目回执目录')
    # Lock only a batch-local file. Never create or alter the worker configuration.
    with (HERE/'release.py').open('rb') as lock:
        fcntl.flock(lock,(fcntl.LOCK_EX if args.op in LIVE else fcntl.LOCK_SH)|fcntl.LOCK_NB)
        if args.op=='archive':
            hashes=check(sites)
            archive(hashes)
            log('archive',dict(slug=D.name,state='verified',files=4,master=hashes['master.mp4'][:12]))
            return 0
        if args.op in ('stage','all'):
            unpublished=[s for s in sites if not already(s)]
            if unpublished:
                stage(unpublished)
            if args.op=='stage':
                return 0 if len(unpublished)==len(sites) else 1
        with ThreadPoolExecutor(max_workers=len(sites)) as pool:
            futures={s:pool.submit(run,s,args.op) for s in sites}
            results=[]
            for site,f in futures.items():
                try:
                    results.append(f.result())
                except Exception as exc:
                    results.append(False)
                    error(site,exc)
        return 0 if all(results) else 1


def error(site,exc):
    import traceback
    loc=[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(exc.__traceback__)[-4:]]
    msg='操作未确认，请先核对状态和回执'
    if type(exc) is ValueError:
        msg=re.sub(r'https?://\S+|[\w@.:/=-]{32,}','…',str(exc))[:130]
    elif isinstance(exc,BlockingIOError):
        msg='同批次另有进行中的操作'
    log(site,[type(exc).__name__,msg,loc])


def main(slug=None):
    try:
        return dispatch(slug)
    except Exception as exc:
        error('release',exc)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
