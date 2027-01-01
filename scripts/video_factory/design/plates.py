from pathlib import Path
import os,sys,hashlib,json,time,subprocess as sp,math,random,io,fcntl
os.environ['OPENBLAS_NUM_THREADS']='1'
import av,numpy as np
from PIL import Image,ImageDraw,ImageFont,ImageFilter
from functools import lru_cache
from math import sin,cos,pi,sqrt,atan2,tau
B=Path(__file__).resolve().parent
os.chdir(B);os.umask(0o077)
W,H=720,1280
Y0,Y1=210,842
F=24;N=180
@lru_cache(196)
def ft(sz,typ='b'):
 if typ in ('b','c'):
  return ImageFont.truetype(str(B.parent/'fonts'/('NotoSansCJK-'+('Bold' if typ=='b' else 'Regular')+'.ttc')),sz,index=2)
 return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVu'+dict(n='Sans',N='Sans-Bold',s='Serif',S='Serif-Bold',m='SansMono',M='SansMono-Bold')[typ]+'.ttf',sz)
@lru_cache(1800)
def ink(text,size,typ,mw):
 f=ft(size,typ)
 if mw and f.getlength(text)>mw:f=ft(int(size*mw/f.getlength(text)),typ)
 x,y,w,h=f.getbbox(text,anchor='lm')
 a=Image.new('L',(w-x+6,h-y+6),0)
 ImageDraw.Draw(a).text((3-x,3-y),text,255,font=f,anchor='lm')
 return a
def tx(im,x,y,s,n,c,typ='b',mw=552,a='l',opacity=1):
 s=str(s)
 if not s or opacity<=0:return
 mask=ink(s,n,typ,mw)
 if opacity<1:mask=mask.point(lambda z:z*opacity)
 im.paste(c,(round(x-{'m':mask.width/2,'l':3,'r':mask.width-3}[a]),round(y-mask.height/2),round(x-{'m':mask.width/2,'l':3,'r':mask.width-3}[a])+mask.width,round(y-mask.height/2)+mask.height),mask)
def clamp(t):return min(1,max(0,t))
def s(t):t=clamp(t);return t*t*(3-2*t)
def rise(t):return 1-(1-clamp(t))**3
def lerp(x,y,p):return x+(y-x)*p
def rgb(c):
 if isinstance(c,tuple):return c
 return tuple(int(c[i:i+2],16) for i in (1,3,5))
def tint(a,b,p):return tuple(round(lerp(x,y,p)) for x,y in zip(rgb(a),rgb(b)))
def box(d,x,y,w,h,col,r=0,o=None,v=1):
 if h<=0 or w<=0:return
 rect=(round(x),round(y),round(x+w),round(y+h))
 d.rounded_rectangle(rect,r,fill=col,outline=o,width=v) if r else d.rectangle(rect,fill=col,outline=o,width=v)
def ln(d,x,y,u,v,c,w=2):d.line((round(x),round(y),round(u),round(v)),fill=c,width=w)
def circ(d,x,y,r,c,stroke=None,w=1):d.ellipse((round(x-r),round(y-r),round(x+r),round(y+r)),fill=c,outline=stroke,width=w)
def dot(d,x,y,r,c):circ(d,x,y,r,c)
def arc(d,x,y,r,a,b,c,w=2):
 if b>a:d.arc((x-r,y-r,x+r,y+r),start=a,end=b,fill=c,width=w)
def arrow(d,x,y,X,Y,c,w=3,rad=10):
 a=atan2(Y-y,X-x)
 ln(d,x,y,X,Y,c,w)
 d.polygon([(X,Y),(X-rad*cos(a+.53),Y-rad*sin(a+.53)),(X-rad*cos(a-.53),Y-rad*sin(a-.53))],c)
def dash(d,x,y,X,Y,c,w=2,st=12):
 L=math.hypot(Y-y,X-x)
 for k in range(0,int(L),st):
  p=k/L;q=min(1,(k+st*.54)/L);ln(d,lerp(x,X,p),lerp(y,Y,p),lerp(x,X,q),lerp(y,Y,q),c,w)
def mark(im,x,y,txt,col,bg,n=25,mw=280,w=None):
 m=ink(txt,n,'b',mw)
 w=w if w else m.width+34
 box(ImageDraw.Draw(im),x,y-24,w,48,bg,6)
 tx(im,x+w/2,y,txt,n,col,'b',mw,'m')
def pin(d,x,y,t,col,r=22):
 for i in range(2):
  j=4+(t*11+i*r*.5)%r
  circ(d,x,y,j,None,col,1)
 circ(d,x,y,5,col)
def hatch(d,x,y,w,h,c,g=13,v=2):
 for k in range(-int(h),int(w),g):ln(d,x+max(k,0),y+h+min(k,0),x+min(k+h,w),y+max(0,k+h-w),c,v)
def path(d,seq,p,c,w=5):
 n=max(2,round(len(seq)*clamp(p)));d.line(seq[:n],c,width=w,joint='curve')
 return seq[n-1]
def bez(x1,y1,x2,y2,r=1):
 return [(lerp(x1,x2,p),lerp(y1,y2,p*(1-r)+s(p)*r)) for p in (j/90 for j in range(91))]
def anim(im,d,t,x,y,text,n,c,delay=0,typ='b',mw=545,a='l'):
 p=rise((t-delay)*1.85)
 tx(im,x,y+(1-p)*25,text,n,c,typ,mw,a,p)
def iso(d,x,y,w,h,depth,color,skew=.5):
 dx=depth;dy=-skew*depth
 d.polygon([(x+w,y),(x+w+dx,y+dy),(x+w+dx,y+dy+h),(x+w,y+h)],tint(color,'#070713',.28))
 d.polygon([(x,y),(x+dx,y+dy),(x+w+dx,y+dy),(x+w,y)],tint(color,'#ffffff',.28))
 box(d,x,y,w,h,color)
def chip(d,x,y,w,b,a,l=8,p=0):
 x-=w*.5;y-=w*.5
 for i in range(l):
  k=w*(i+.5)/l;z=8
  for xx,yy,dx,dy in [(x+k,y,0,-z),(x+k,y+w,0,z),(x,y+k,-z,0),(x+w,y+k,z,0)]:ln(d,xx,yy,xx+dx,yy+dy,a,3)
 box(d,x,y,w,w,b,w*.08,a,2);box(d,x+w*.18,y+w*.18,w*.64,w*.64,tint(a,b,.64),3,a,1)
 for j in range(4):
  for k in range(4):
   c=tint(a,b,.27+.27*sin(2*j-3*k+p*6));box(d,x+w*(.22+j*.143),y+w*(.22+k*.143),w*.122,w*.122,c)
@lru_cache(12)
def backdrop(base,glow,x,y,kind):
 j,i=np.mgrid[0:H,0:W].astype('f')
 u,v=(i-x)/495,(j-y)/543
 a=np.exp(-.95*(u*u+v*v))[:,:,None]
 data=np.array(rgb(base),'f')+a*(np.array(rgb(glow),'f')-np.array(rgb(base),'f'))
 data+=np.random.default_rng(x+y).normal(0,1.25,(H,W,1)).astype('f')
 im=Image.fromarray(np.uint8(data.clip(0,255)));d=ImageDraw.Draw(im)
 bg=tint(base,glow,.35);line=tint(bg,'#7e8990',.143)
 if kind==1:
  for h in range(-720,H,26):
   ln(d,0,h,720,h+340,line,1)
 elif kind==2:
  for h in range(0,H,32):
   for w in range(0,W,32):dot(d,w,h,.8,line)
 elif kind==3:
  for k in range(0,1600,81):
   arc(d,x,y,k,150,340,line,1)
 elif kind==4:
  for k in range(0,W,4):
   h=22+11*sin(k*.0316)
   ln(d,k,0,k,h,line,2);ln(d,k,H,k,H-h,line,2)
 return im
def scene(base,glow,x,y,kind=0):
 im=backdrop(base,glow,x,y,kind).copy();return im,ImageDraw.Draw(im)
def render(out,fn):
 dst=out.with_suffix('.part.mp4')
 args=['ffmpeg','-nostdin','-v','error','-y','-filter_threads','1','-f','rawvideo','-pix_fmt','rgb24','-s','720x1280','-r','24','-i','pipe:0','-an','-c:v','libx264','-threads','1','-preset','ultrafast','-crf','16','-g','48','-pix_fmt','yuv420p',dst]
 proc=sp.Popen(args,stdin=sp.PIPE)
 try:
  for j in range(N):proc.stdin.write(fn(j/F).tobytes())
 finally:proc.stdin.close()
 assert proc.wait()==0
 with av.open(str(dst)) as z:
  v=z.streams.video[0]
  assert len(z.streams)==1 and v.average_rate==24 and v.frames==180 and v.width==720 and v.height==1280 and v.codec.name=='h264' and v.pix_fmt=='yuv420p'
 dst.replace(out)
def dump(p,o):
 tmp=p.with_suffix('.temp'+str(os.getpid()));tmp.write_text(json.dumps(o,ensure_ascii=False,indent=2));tmp.replace(p)
def record(ep,k,clip_info):
 folder=B/str(ep)
 out=folder/f'{k:02}.mp4'
 p=folder/'clips.json'
 with (folder/'clips.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  rows=json.loads(p.read_text()) if p.exists() else []
  rows=[r for r in rows if r['file']!=str(out)]
  summary,src,rights=clip_info
  rows.append(dict(file=str(out),summary=summary,source=src,rights=rights))
  dump(p,sorted(rows,key=lambda z:z['file']))
def sheet(ims,n):
 ims=list(ims);cols=min(len(ims),4);im=Image.new('RGB',(cols*237,((len(ims)+cols-1)//cols)*233),'#444444')
 for k,img in enumerate(ims):
  p=img.crop((0,175,720,883));p.thumbnail((236,231),Image.Resampling.LANCZOS);im.paste(p,((k%cols)*237,k//cols*233))
 im.thumbnail((994,1242))
 while True:
  a=io.BytesIO();im.save(a,format='JPEG',quality=78,optimize=True)
  if len(a.getvalue())<=220000:break
  im.thumbnail((round(im.width*.91),round(im.height*.91)),Image.Resampling.LANCZOS)
 (B/'_qa_tmp'/f'{n}.jpg').write_bytes(a.getvalue())
def run(ep,clip_info,funcs):
 cmd=sys.argv[1]
 ks=list(map(int,sys.argv[2:])) or list(range(1,len(funcs)+1))
 if cmd.startswith('qa'):
  t=float(cmd.split('-')[1]) if '-' in cmd else 5.95
  sheet([funcs[k-1](t) for k in ks],cmd.replace('-','_').replace('.','_'));return
 for k in ks:
  out=B/str(ep)/f'{k:02}.mp4'
  if not out.exists() or cmd=='redo':
   render(out,funcs[k-1]);record(ep,k,clip_info[k-1]);print('完成',ep,k,time.strftime('%H%M%S'),flush=True)
def verify(ep):
 folder=B/str(ep);clips=json.loads((folder/'clips.json').read_text());d=[];thumb=[]
 for row in clips:
  p=Path(row['file']);b=p.stat().st_size
  with av.open(str(p)) as z:
   v=z.streams.video[0];v.thread_count=1
   assert v.frames==180 and v.average_rate==24 and v.codec.name=='h264' and len(z.streams)==1
   decoded=0
   for j,f in enumerate(z.decode(v)):
    if j==109:thumb.append(f.to_image())
    decoded+=1
   assert decoded==180
   d.append(dict(name=p.name,frames=decoded,duration=7.5,codec=v.codec.name,width=v.width,height=v.height,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=b))
 sheet(thumb,'frames'+str(ep));dump(folder/'verified.json',d)
if __name__=='__main__':verify(int(sys.argv[1]))

