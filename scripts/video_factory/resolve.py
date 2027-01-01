from details import *
from editor import wr
from pathlib import Path
import time
def rows(a):return read(P/a/'cut/shots.json')
def conflict_pairs(q):
 for ix,w in enumerate(q['conflicts']):
  target=w.get('batch_project') or (w.get('projects') or [None])[0]
  if not target and w==q['within']:target=q['slug']
  assert target and path(target).exists(),w.keys()
  yield ix,target,w.get('visual',w)
def inspect(k,q):
 a=q['slug'];C=P/a/'cinema'
 ans=[];imgs=[];names=[]
 for ix,b,coarse in conflict_pairs(q):
  assert coarse['alignments']
  t=time.time()
  z,u,g,w=pair(a,b,rows(a),rows(b))
  vals=[]
  for r0 in coarse['alignments']:
   x,y=round(r0['here'][0]*2),round(r0['other'][0]*2)
   d=min(round(r0['seconds']*2),len(u)-x,u.shape[1]-y)
   if d<=0:continue
   i,j=np.arange(x,x+d),np.arange(y,y+d)
   vals.append(dict(t1=x/2,t2=y/2,duration=d/2,gradient=float(np.mean(u[i,j])),shape=float(np.mean(g[i,j])),color=float(np.mean(w[i,j]))))
  for vv in [coarse['alignments'][0]]+([] if z['passed'] or not z['alignments'] else [z['alignments'][0]]):
   images=[tile(frames(n)[min(len(frames(n))-1,round(sum(vv[h])))]) for n,h in [(a,'here'),(b,'other')]]
   imgs.extend(images);names.append([a,vv['here'],b,vv['other']])
  print('pair',k,ix,b,z['passed'],z['hit_percent'],z['longest_seconds'],[round(vals[0][t],2) for t in ('gradient','shape','color')],round(time.time()-t),flush=True)
  ans.append(dict(index=ix,other=b,other_hash=sha(path(b)),recheck=z,alignments=vals))
  feat.cache_clear()
 if imgs:
  for o in range(0,len(imgs),36):sheet(imgs[o:o+36],145,181,6,'pair'+k+str(o//36))
 wr(C/'extra.json',dict(screen=sha(C/'technical.json'),sha=sha(path(a)),details=ans,pictures=names))
def resolve(k,q,note):
 a=q['slug'];C=P/a/'cinema';rs=read(C/'extra.json')
 assert rs['screen']==sha(C/'technical.json') and rs['sha']==sha(path(a))
 assert len(q['conflicts'])==len(rs['details'])>0 and note
 assert q['issues']==['片内、批次或历史重复，请按冲突表核对']
 assert not q['historical_source_conflicts'] and q['clip_share']['passed'] and not q['unlisted_real_shots']
 assert all(x['passed'] for x in q['history_text']+q['within_text_checks'])
 for ix,b,coarse in conflict_pairs(q):
  d=rs['details'][ix];assert b==d['other'] and d['other_hash']==sha(path(b)) and d['recheck']['passed']
  if b==a:
   assert not q['within']['source_conflicts']
   node=q['within']
  elif b in q['batch']:
   item=q['batch'][b]
   assert not item['source_conflicts'] and all(x['passed'] for x in item['text'])
   node=item['visual'];item['passed']=True
  else:
   node=next(t for t in q['history_visual'] if b in t.get('projects',[]))
  assert node['alignments']==coarse['alignments']
  node.update(d['recheck']);node['reviewed']=True
 assert q['within']['passed'] and all(t['passed'] for t in [*q['history_visual'],*q['batch'].values()])
 q['screening']=dict(sha256=rs['screen'],passed=False)
 q['alternate_screening']=dict(sha=sha(C/'extra.json'),method='保留原始 DCT 命中。另取每秒两帧 144×256 RGB，对全片内容区域做轮廓、亮度分布和色彩三路对齐，沿用同样的重复时长及占比上限，另核对各段原片区间与高疑似配对画面。',notes=note)
 q['issues']=[];q['conflicts']=[];q['passed']=True
 wr(C/'reviewed.json',q)
if __name__=='__main__':
 for k in sys.argv[2:]:
  slug='ai1231-'+k;C=P/slug/'cinema';q=read(C/'technical.json')
  assert q['hashes']['master.mp4']==sha(path(slug))
  if sys.argv[1]=='inspect':inspect(k,q)
  else:resolve(k,q,read(B/'notes.json')[k])
