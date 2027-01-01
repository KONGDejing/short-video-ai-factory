from qa import sheet,B
import av,sys,time,os,datetime
from editor import rd,wr,filehash,P
os.umask(0o077)
for ep in sys.argv[1:]:
 C=P/('ai1231-'+ep)/'cinema';M=C.parent/'cut'
 until=time.time()+690
 while not (C/'master.mp4').is_file() or not (C/'mux.json').is_file() or (C/'master.working.mp4').exists():
  assert time.time()<until
  time.sleep(4)
 s=rd(M/'shots.json')
 samples=[]
 with av.open(str(C/'master.mp4')) as z:
  v=z.streams.video[0];v.thread_count=1
  for k in [None]+s:
   t=0 if k is None else k['start']+(k['end']-k['start'])*.58
   z.seek(int(t/v.time_base),stream=v);image=next(i for i in z.decode(v) if i.time>=t-.041).reformat(248,440,format='rgb24').to_image()
   samples.append(image)
 for i in range(0,len(samples),28):sheet(samples[i:i+28],157,274,6,'v'+ep+str(i//28))
 wr(C/'sample-review.json',dict(keys=['cover']+[i['key'] for i in s],master=filehash(C/'master.mp4'),checked=datetime.datetime.now().isoformat()))
 print(ep,len(samples),flush=True)
