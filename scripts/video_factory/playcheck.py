"""Test public playback of this batch's own works, no cookies."""
import public as p,release as r
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor
import json,urllib.request,sys,re,time
from pathlib import Path
import os
os.umask(0o077)
class HTTPS(urllib.request.HTTPRedirectHandler):
 def redirect_request(self, req, fp, code, msg, headers, newurl):
  addr=urlsplit(newurl)
  print('cdn destination', '.'.join((addr.hostname or '').split('.')[-2:])[:42],flush=True)
  print('hop',addr.scheme,addr.port,len((addr.hostname or '').split('.')),urlsplit(req.full_url).scheme,'.'.join((urlsplit(req.full_url).hostname or '').split('.')[-2:]),flush=True)
  if addr.username or addr.password:return None
  parent=urlsplit(req.full_url)
  official_distribution=(parent.hostname or '').endswith('.douyinvod.com') and parent.scheme=='https'
  public_edge=official_distribution and (addr.hostname or '').endswith(('.jspcdn.cn','.wmzfylgdsz.com','.ctydoh.cn'))
  if addr.port not in (None,80,443) and not (public_edge and addr.scheme=='https' and addr.port==8889 and addr.hostname.endswith('.wmzfylgdsz.com')):return None
  if not public_edge and not (addr.hostname or '').endswith(('.snssdk.com','.douyinvod.com','.douyin.com','.iesdouyin.com','.bytecdn.cn','.amemv.com','.byteimg.com','.douyincdn.com','.bytedance.com')):return None
  if newurl.startswith('http://'):newurl='https://'+newurl[7:]
  if not newurl.startswith('https://'):return None
  return super().redirect_request(req,fp,code,msg,headers,newurl)
def test(n):
 q=r.P/('ai1231-'+n)/'receipt'
 f=q/'douyin-share-check.json'
 if not f.exists():print(n,'no-share-confirmation',flush=True);return
 d=r.read(f);did=d['work_id']
 assert did==r.read(q/'douyin-official-readback.json')['work_id']
 url='https://www.iesdouyin.com/share/video/'+did+'/'
 s=p.get(url).decode('utf8','ignore')
 begin=re.search(r'_ROUTER_DATA\s*=\s*',s)
 if not begin:print(n,'share page metadata unavailable',len(s),flush=True);return
 obj=json.JSONDecoder().raw_decode(s[begin.end():])[0]
 it=next((i for i in p.find(obj) if str(i['aweme_id'])==did),None)
 if not it:print(n,'missing id from metadata',flush=True);return
 urls=(it.get('video',{}).get('play_addr') or {}).get('url_list',[])
 ok=False;stats=[]
 for src in urls[:3]:
  if src.startswith('http://'):src='https://'+src[7:]
  u=urlsplit(src)
  if u.scheme!='https' or u.username or u.password or not (u.hostname or '').endswith(('.douyinvod.com','.douyin.com','.iesdouyin.com','.bytecdn.cn','.amemv.com','.douyinpic.com','.byteimg.com','.snssdk.com')):
   stats.append({'external':'.'.join((u.hostname or '').split('.')[-2:])[:32]});continue
  try:
   with urllib.request.build_opener(HTTPS()).open(urllib.request.Request(src,headers={'User-Agent':p.UA,'Referer':url,'Range':'bytes=0-2047'}),timeout=10) as res:
    stat={'code':res.status,'mime':res.headers.get('content-type','').split(';')[0][:32]}
    if res.status in (200,206):
     data=res.read(1024)
     ok=b'ftyp' in data[:160]
     stat.update(ftyp=ok)
    stats.append(stat)
    if ok:break
  except Exception as ex:stats.append({'error':type(ex).__name__, 'code':getattr(ex,'code',None)})
 out=dict(url=d['web'],checked=r.now(),hashes=d['hashes'],public_mp4_header=ok,checks=stats)
 print(n,'header',ok,stats,flush=True)
 r.save(q/'douyin-playcheck.json',out)
if __name__=='__main__':
 assert all(n in list('123456') for n in sys.argv[1:])
 with ThreadPoolExecutor(2) as ex:list(ex.map(test,sys.argv[1:]))
