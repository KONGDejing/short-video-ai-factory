"""Read the official Douyin mobile share page for an already confirmed work."""
import argparse
from datetime import datetime,timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit
from PIL import Image

UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 16_1 like Mac OS X) AppleWebKit/605.1.15 '
      '(KHTML, like Gecko) Version/16.1 Mobile/15E148 Safari/604.1')


def find(o):
    if isinstance(o,dict):
        if 'desc' in o and 'aweme_id' in o:
            yield o
        else:
            for v in o.values():
                yield from find(v)
    elif isinstance(o,list):
        for x in o:
            yield from find(x)


def get(url,partial=False):
    u=urlsplit(url)
    hosts=('.douyinvod.com','.douyin.com','.iesdouyin.com','.bytecdn.cn','.amemv.com','.douyinpic.com','.byteimg.com')
    if u.scheme!='https' or not (u.hostname or '').endswith(hosts) or u.username or u.password:
        return b''
    args=['curl','-q','-fsSL','--proto','=https','--proto-redir','=https','--max-time','15',
          '--max-filesize','262144' if partial else '8500000','-A',UA]
    if partial:
        args+=['-r','0-16383']
    import time
    for i in range(1 if partial else 3):
        res=subprocess.run([*args,'--',url],capture_output=True)
        if res.returncode==0 and res.stdout:
            return res.stdout
        if res.returncode not in (0,6,7,18,28,35,52,55,56,92):
            break
        if i<2 and not partial:
            time.sleep(2+2*i)
    return b''


def fetch(q):
    from release import read,require,save
    rr=read(q/'douyin-official-readback.json')
    did=rr.get('work_id') or ''
    require(re.fullmatch(r'\d{18,20}',did) and rr.get('submission_confirmed') and rr.get('matched')==1,
            '官方列表尚未确认唯一抖音编号')
    url='https://www.iesdouyin.com/share/video/'+did+'/'
    s=get(url).decode('utf8','ignore')
    begin=re.search(r'_ROUTER_DATA\s*=\s*',s)
    require(begin,'分享页暂未读到对应数据，稍后只回查')
    obj=json.JSONDecoder().raw_decode(s[begin.end():])[0]
    it=next((i for i in find(obj) if str(i['aweme_id'])==did),None)
    require(it,'分享页未找到该作品的编号')
    cp=read(q/'douyin-copy.json')
    v=it.get('video') or {}
    text=it.get('desc') or ''
    clean=lambda x:re.sub(r'\s+','',x or '').strip('。！？?')
    res=dict(checked=datetime.now(timezone.utc).isoformat(),url=url,web='https://www.douyin.com/video/'+did,
             work_id=did,title_exact=it.get('item_title')==cp['title'],title_in_desc=clean(cp['title']) in clean(text),
             title_field_present=bool(it.get('item_title')),title_normalized=clean(it.get('item_title'))==clean(cp['title']),
             tags=all(t in text for t in cp['tags']),duration=v.get('duration'),width=v.get('width'),height=v.get('height'),
             play_address=bool((v.get('play_addr') or {}).get('url_list')),cover=bool((v.get('cover') or {}).get('url_list')),
             hashes=rr.get('hashes'),item_id=rr.get('item_id'))
    for src in ((v.get('play_addr') or {}).get('url_list') or [])[:2]:
        if b'ftyp' in get(src,True)[:160]:
            res['public_playback_mp4_header']=True
            break
    for addr in ((v.get('cover') or {}).get('url_list') or [])[:3]:
        raw=get(addr)
        if not raw:
            continue
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.verify()
        except (OSError,ValueError):
            continue
        dest=q/'douyin-public-cover.img'
        require(not dest.is_symlink(),'分享封面缓存路径异常')
        dest.write_bytes(raw)
        res['cover_sha256']=hashlib.sha256(raw).hexdigest()
        break
    if not res.get('cover_sha256'):
        save(q/'douyin-share-pending.json',res)
        raise ValueError('分享页封面尚未取得，请稍后只回查')
    save(q/'douyin-share-check.json',res)
    return res


if __name__=='__main__':
    from release import SPEC,main
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slugs',nargs='+',choices=tuple(SPEC))
    slugs=parser.parse_args().slugs
    sys.argv=[sys.argv[0],'public','douyin']
    codes=[main(slug) for slug in slugs]
    raise SystemExit(int(any(codes)))
