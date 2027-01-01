from qa import B,Image,sheet,ImageOps
from pathlib import Path
import sys,os,json
from PIL import ImageDraw
from hashlib import file_digest
import numpy as np
os.umask(0o077)
def sha(f):
 with f.open('rb') as fd:return file_digest(fd,'sha256').hexdigest()
def compare(a,b):
 x,y=(np.asarray(t.convert('L').resize((72,96)),np.float32) for t in [a,b])
 return float(np.corrcoef(x.flatten(),y.flatten())[0,1])
def inspect(i):
 p=(B/'works').resolve()/('ai1231-'+i);c=p/'cinema/cover.png';d=p/'receipt'
 ref=Image.open(c).convert('RGB')
 images=[ref];ans={}
 for f in ['douyin-listing.png','kuaishou-listing.png','douyin-public-cover.img']:
  a=Image.open(d/f).convert('RGB');w,h=a.size
  vals=[]
  for k in range(0,21):
   fit=ImageOps.fit(ref,a.size,Image.Resampling.LANCZOS,centering=(.5,k/20))
   vals.append((compare(a,fit),k/20))
   if w*16==h*9:break
  top=max(vals)
  ans[f]=dict(size=[w,h],sha=sha(d/f),frame_match=round(top[0],3),crop_y=top[1])
  images.append(a.resize((204,272),Image.Resampling.LANCZOS) if h<230 else a)
 (d/'cover-comparison.json').write_text(json.dumps(dict(expected=sha(c),evidence=ans),ensure_ascii=False,indent=2))
 print(i,[t['frame_match'] for t in ans.values()])
 return images
if __name__=='__main__':
 nums=sys.argv[1:]
 sheet([img for i in nums for img in inspect(i)],218,388,4,'online'+''.join(nums))
