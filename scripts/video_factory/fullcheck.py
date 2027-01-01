from qa import B,sheet,Image
from datetime import datetime
from zoneinfo import ZoneInfo
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import verify as v
from verify import Path,P,cmp,read,np,input_hashes,sha,require
from concurrent.futures import ThreadPoolExecutor,as_completed
import time,json,hashlib,subprocess as sp,sys,re,wave,math
from qa import B,sheet,Image
import av
def wr(p,o): p.write_text(json.dumps(o,ensure_ascii=False,indent=2))
def check(k):
 d=P/k;c=d/'cinema';m=d/'cut';f=c/'master.mp4'
 until=time.time()+900
 while not f.exists() or not (c/'mux.json').exists() or (c/'master.working.mp4').exists() or (c/'mux.json').stat().st_mtime < (B/('E'+k[-1])/'plan.json').stat().st_mtime:
  if time.time()>until:raise RuntimeError('Master pending')
  time.sleep(3)
 h=input_hashes(k);job=v.read_job(k,h);q=job['report']
 require(read(c/'mux.json')['master']==sha(f),'stale master')
 n=(q['seconds']*48000)
 # Confirm entire AAC waveform, including trim and mux.
 with wave.open(str(m/'mix.wav'),'rb') as w: a=np.frombuffer(w.readframes(w.getnframes()),'<i2').astype('f')
 y=np.frombuffer(sp.check_output(['ffmpeg','-loglevel','error','-nostdin','-threads','1','-i',f,'-vn','-ac','1','-ar','48000','-f','s16le','-']),'<i2').astype('f')
 mix=len(a)
 require(len(y)>=len(a)-1200 and abs(len(y)-n)<2000,'decode duration')
 y=y[:len(a)];a=a[:len(y)]
 corr=float(np.dot(a,y)/np.sqrt(np.dot(a,a)*np.dot(y,y)))
 require(corr>.98,'mix mismatch')
 voice=read(d/'cloudmale/speech.json')
 require(voice['voice']=='zh-CN-YunyangNeural' and all(v['verified'] for v in voice['files']),'voice verification failed')
 require(all(sha(d/'cloudmale'/f'{i+1:02d}.mp3')==entry['hash'] for i,entry in enumerate(voice['files'])),'voice inputs changed')
 wr(c/'voice-check.json',dict(sha256=sha(f),mix_correlation=corr,tts=voice['voice'],text_checks=len(voice['files']),tempo=read(m/'film.json')['speed']))
 del a,y
 with av.open(str(f)) as stream:
  v0=stream.streams.video[0]
  frames=[]
  cv=Image.open(c/'cover.png').convert('L').resize((270,480))
  for j,t in enumerate([0]+[(s['changes'][0]+s['changes'][1])/2 for s in job['rows'] if s.get('still')]+[q['seconds']*.32,q['seconds']*.63,q['seconds']-1.8]):
   stream.seek(int(t/v0.time_base),stream=v0)
   frame=next(a for a in stream.decode(v0) if a.time>=t-1/24)
   im=frame.to_image()
   if j==0:
    delta=float(np.mean(np.abs(np.array(im.convert('L').resize((270,480)),dtype='f')-np.array(cv,dtype='f'))))
    require(delta<7,'first frame mismatch')
    wr(c/'cover-date.json',dict(label=f"{datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y.%m.%d')} 发布",master=sha(f),cover=sha(c/'cover.png'),mean_gray_delta=delta))
   im.thumbnail((216,384));frames.append(im)
  sheet(frames,216,384,4,'film'+k[-1])
 stored=B/'evidence-cache'/(sha(f)+'-check.json')
 if stored.exists():
  q.update(read(stored))
 else:
  v.decode(q,f,job['rows'])
  wr(stored,{key:q[key] for key in ['audit','audio','issues']})
 print('decoded',k,q['seconds'],q['issues'],round(corr,4),flush=True)
 return job,h
def load_prior(k):
 h=input_hashes(k);return v.read_job(k,h),h
def main():
 targets=[f'ai1231-{x}' if x.isdigit() else x for x in sys.argv[1:]] if sys.argv[1:] else list(v.JOBS)
 assert set(targets)<=set(v.JOBS)
 ready=[k for k in v.JOBS if k in targets or ((P/k/'cinema/master.mp4').is_file() and (P/k/'cinema/mux.json').is_file() and not (P/k/'cinema/master.working.mp4').exists())]
 jobs={};hashes={}
 with ThreadPoolExecutor(max_workers=4) as jobs_q:
  bankf=jobs_q.submit(v.history)
  futs=[jobs_q.submit(check if k in targets else load_prior,k) for k in ready]
  for task in as_completed(futs):
   j,h=task.result()
   k=j['report']['slug'];jobs[k]=j;hashes[k]=h
  bank=bankf.result()
 print('bank',len(bank['features']),len(bank['texts']),'ready',ready,'targets',targets,flush=True)
 for k in targets:
  v.compare(k,jobs,bank,hashes);q=jobs[k]['report']
  require(input_hashes(k)==hashes[k],'changed')
  q['passed']=not q['issues']
  v.save(q)
  for issue in q['conflicts'][:8]:
   viz=issue.get('visual',issue)
   print('conflict',k,issue.get('batch_project',issue.get('projects','within')),viz.get('hit_percent'),viz.get('longest_seconds'),[(t['here'],t['other']) for t in viz.get('alignments',[])[:3]],flush=True)
if __name__=='__main__':main()
