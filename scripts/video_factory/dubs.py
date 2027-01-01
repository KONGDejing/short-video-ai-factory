from pathlib import Path
import os,asyncio,json,sys,re,time,hashlib,edge_tts,subprocess as sp
B=Path(__file__).resolve().parent
P=(B/'works').resolve();P.mkdir(exist_ok=True,parents=True)
os.umask(0o077)
def rd(p):return json.loads(p.read_text())
def wr(p,o):p.write_text(json.dumps(o,ensure_ascii=False,indent=1))
v=rd(B/'云扬.json')
assert v['voice_name']=='zh-CN-YunyangNeural'
ACRONYMS = [
    'PFLOPS','TFLOPS','LPDDR','NVLink','CXMT','DRAM','SRAM','CUDA','EUV','DUV',
    'HBM','DDR','GPU','TPU','ASIC','NPU','CPU','AGI','CEO','CFO','CIO','SMR','MoE',
    'TCO','MTT','MDC','NVL','PDF','API','GPT','GDP','AI','GW','MW','KV','TB','GB',
    'FP','IT','UI','IP','ID','HR','VR','AR','PC'
]
def clean(s):
 s=s.replace('ＡＩ','AI').replace('ＡＧＩ','AGI').replace('A I','AI').replace('A G I','AGI')
 s=s.replace('OpenAI','Open A I').replace('xAI','X A I').replace('kV','KV')
 for w in ACRONYMS:
  s=re.sub(r"(?<![A-Za-z])"+w+r"(?![A-Za-z])",' '+' '.join(w)+' ',s)
 # single uppercase CJK spacing
 s=re.sub(r'(?<![A-Za-z])([A-Z])(?![A-Za-z])',r' \1 ',s)
 return re.sub(r'\s+',' ',s).strip()
def word(s):return re.sub('[^a-zA-Z0-9一-龥]','',s).lower()
async def ep(key):
 src=rd(B/('E'+key)/'plan.json');d=P/('ai1231-'+key);t=d/'cloudmale';t.mkdir(exist_ok=True,parents=True)
 lines=[s['text'] for s in src['scenes']]
 (d/'script.txt').write_text('\n'.join(lines)+'\n')
 sem=asyncio.Semaphore(3)
 async def run(i,s):
  stem=t/('%02d'%i)
  f=stem.with_suffix('.mp3');e=stem.with_suffix('.events');u=stem.with_suffix('.txt')
  msg=clean(s)
  if not u.exists() or u.read_text()!=msg or not f.exists() or not e.exists():
   async with sem:
    for j in range(5):
     try:
      r=edge_tts.Communicate(msg,v['voice_name'],rate=v['voice_rate'],pitch=v['voice_pitch'],boundary='WordBoundary',connect_timeout=18,receive_timeout=55)
      await r.save(str(f),str(e))
      assert f.stat().st_size>4500 and e.stat().st_size>60
      assert json.loads(e.read_text().splitlines()[-1])['offset']>len(word(s))*650000
      u.write_text(msg);break
     except Exception as err:
      print('retry',key,i,type(err).__name__,err,flush=True);await asyncio.sleep(3+j*2)
    else:raise RuntimeError('No TTS after retry')
  ev=[json.loads(x) for x in e.read_text().splitlines()]
  actual=word(''.join(x['text'] for x in ev))
  if word(s)!=actual:print('mismatch',key,i,word(s),actual,flush=True)
  sec=float(sp.check_output(['ffprobe','-v','error','-of','csv=p=0','-show_entries','format=duration',f]))
  return dict(hash=hashlib.sha256(f.read_bytes()).hexdigest(),secs=sec,original=s,text=msg,verified=word(s)==actual)
 out=await asyncio.gather(*(run(i,s) for i,s in enumerate(lines,1)))
 length=sum(x['secs'] for x in out)
 print('dub',key,len(out),round(length,2),'verified',sum(x['verified'] for x in out),'/',len(out),flush=True)
 wr(t/'speech.json',dict(files=out,length=length,voice=v['voice_name'],rate=v['voice_rate']))
async def main():
 for k in sys.argv[1:]:
  assert k in ('1','2','3','4','5')
  await ep(k)
if __name__=='__main__':asyncio.run(main())
