import os,sys,math,json,re,time,hashlib,subprocess as sp,functools,datetime
from zoneinfo import ZoneInfo
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
from dubs import B,P,rd,wr,word
import numpy as np
from PIL import Image,ImageFont,ImageDraw,ImageOps,ImageFilter
import av, wave
sys.path.insert(0,str(B))
import check_news_dates,check_clip_share
from qa import sheet
fps=24;sr=48000;today=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y.%m.%d')
def filehash(f):
 with open(f,'rb') as z:return hashlib.file_digest(z,'sha256').hexdigest()
def slug(i):return 'ai1231-'+str(i)
def stamp(t):
 ms=round(1000*t)
 return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'
def context(k):
 d=P/slug(k); c=d/'cinema'; m=d/'cut'; v=d/'cloudmale'
 for h in (c,m,d/'receipt',d/'_qa_tmp'):h.mkdir(exist_ok=True,parents=True)
 return d,c,m,v
def subs(t,ev,n,speed,lead):
 # Exact word timings define the on-screen cut. Keep each line within 17 CJK units.
 assert word(t)==word(''.join(w['text'] for w in ev)),(t,ev[:2])
 clean=t.translate(str.maketrans('','','“”‘’《》'))
 marks=[0]
 for w in ev:marks.append(marks[-1]+len(word(w['text'])))
 def mt(i):
  k=max(j for j,u in enumerate(marks) if u<=i)
  if k>=len(ev):return n
  e=ev[k]
  return round(((e['offset']+(i-marks[k])/max(1,marks[k+1]-marks[k])*e['duration'])*1e-7/speed+lead)*24)
 flat=word(clean);opts={}
 for i in range(len(clean)):
  num=len(word(clean[:i+1]))
  if num and num<len(flat):
   val=0 if clean[i] in '。？！；' else .5 if clean[i] in '，：、…' else 4 if num in marks else 20
   if num not in opts or opts[num][0]>=val:opts[num]=val,i+1
 opts[len(flat)]=(0,len(clean));opts[0]=(0,0)
 pos={0:(0,[])}
 for end in range(1,len(flat)+1):
  if end not in opts:continue
  for start in range(max(0,end-18),end):
   if start not in pos:continue
   s=clean[opts[start][1]:opts[end][1]].strip('。！，、；：…,.! ')
   delta=mt(end)-mt(start);w=len(s)
   if delta<15 or w>20:continue
   cost=pos[start][0]+opts[end][0]+((w-11)/7)**2+max(0,27-delta)*.25+max(0,w-16)*.65+max(0,delta-99)*.15
   if '。' in s or '？' in s[:-1]:cost+=2
   if end not in pos or cost<pos[end][0]:
    pos[end]=(cost,pos[start][1]+[[0 if not start else mt(start),mt(end),s]])
 if len(flat) not in pos:raise RuntimeError(t)
 return pos[len(flat)][1]
def prepare(k):
 d,c,m,v=context(k)
 src=rd(B/f'E{k}/plan.json');spe=rd(v/'speech.json')
 assert spe['voice']=='zh-CN-YunyangNeural' and all(a['verified'] for a in spe['files'])
 assert [s['text'] for s in src['scenes']]==[a['original'] for a in spe['files']]
 target=153
 speed=max(.96,min(1.16,(spe['length']-.19*len(spe['files']))/176))
 entries=[];clips=[];subs_all=[];pos=0;ch=0;prech=''
 cuttext=[]
 with wave.open(str(m/'mix.wav'),'wb') as out:
  out.setparams((1,2,sr,0,'NONE','none'))
  for j,(s,info) in enumerate(zip(src['scenes'],spe['files'])):
   audio=v/f'{j+1:02d}.mp3'
   assert filehash(audio)==info['hash']
   a=np.frombuffer(sp.check_output(['ffmpeg','-v','error','-nostdin','-threads','1','-i',audio,'-filter_threads','1','-af',f'atempo={speed:.6f}','-ac','1','-ar',str(sr),'-f','f32le','-']),'<f4').copy()
   endev=json.loads(audio.with_suffix(".events").read_text().splitlines()[-1]); above=np.flatnonzero(np.abs(a)>.007);last=max(above[-1],int((endev["offset"]+endev["duration"])*1e-7/speed*sr)); a=a[:last+int(.172*sr)]
   strong=a[np.abs(a)>.009];assert len(strong)>10000
   a*=.129/(np.mean(strong**2)**.5+1e-8);a=np.tanh(a*1.15)*.90
   a[:440]*=np.linspace(0,1,440);a[-440:]*=np.linspace(1,0,440)
   start=s.get('chapter','')!=prech
   if start:ch+=1
   prech=s.get('chapter','');lead=5 if j==0 else (4 if start else 1)
   n=math.ceil(len(a)/2000)+lead+(18 if j==len(src["scenes"])-1 else (4 if s["text"].endswith("？") else 2))
   out.writeframes((np.pad(a,(lead*2000,n*2000-len(a)-lead*2000))*32767).astype('<i2').tobytes())
   ev=[json.loads(z) for z in audio.with_suffix('.events').read_text().splitlines()]
   cap=subs(s['text'],ev,n,speed,lead/24)
   for l,r,t in cap:subs_all.append([(pos+l)/fps,(pos+r)/fps,t])
   refs=re.split('[,，]',s['ref'])
   assert all(r in src['source'] or r in ('假设','建议','举例','观点','推演') for r in refs),refs
   entries.append(dict(**s,idx=j,start=pos/24,end=(pos+n)/24,n=n,caps=cap,chapter_id=ch,new=start))
   pos+=n
 (m/'subtitles.srt').write_text('\n\n'.join(f'{i+1}\n{stamp(u)} --> {stamp(w)}\n{x}' for i,(u,w,x) in enumerate(subs_all))+'\n')
 wr(m/'captions.json',subs_all);wr(m/'film.json',dict(entries=entries,speed=speed,seconds=pos/24,rawsha=filehash(B/f'E{k}/plan.json')))
 wr(m/'sources.json',src)
 wr(B/f'E{k}/timing.json',[dict(frames=s['n'],text=s['text'],caps=s['caps']) for s in entries])
 print('timed',k,pos/24,len(subs_all),'tempo',round(speed,3),flush=True)
if __name__=='__main__':
 for k in sys.argv[1:]:prepare(int(k))

