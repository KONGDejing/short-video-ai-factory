import os,sys
os.environ['OPENBLAS_NUM_THREADS']='1'
from qa import sheet,B
from verify import *
from concurrent.futures import ThreadPoolExecutor
from scipy.ndimage import gaussian_filter
from functools import lru_cache
from PIL import Image,ImageDraw
def path(a):
 return P/a/'cinema/master.mp4'
def frames(a):
 f=path(a);key=sha(f);dest=B/'evidence-cache'/(key+'-detail.npy')
 if not dest.exists():
  st=sp.check_output(['ffmpeg','-v','error','-nostdin','-threads','2','-filter_threads','1','-i',f,'-an','-vf','fps=2,scale=144:256:flags=area','-pix_fmt','rgb24','-f','rawvideo','-'])
  im=np.frombuffer(st,np.uint8).reshape(-1,256,144,3)
  assert sha(f)==key
  np.save(dest,im,allow_pickle=False)
 return np.load(dest,allow_pickle=False,mmap_mode='r')
@lru_cache(None)
def feat(a):
 images=frames(a)
 x=images[:,40:176,4:140].astype('f')
 y=x.mean(axis=-1)
 def base(d):
  d=d.reshape(len(d),-1)
  return d/np.maximum(0.1,np.linalg.norm(d,axis=1)[:,None])
 # Detailed shapes, colors, high-frequency outlines and movement, excluding caption bands
 return images,base(y-y.mean((1,2),keepdims=True)),base(y-gaussian_filter(y,(0,2,2))),base(x-x.mean((1,2,3),keepdims=True))
def pair(a,b,ra,rb):
 f,u,g,v=feat(a);z,w,j,y=feat(b)
 detail=g@j.T; shape=u@w.T; col=v@y.T
 # Independent retrieval over all 2 Hz samples, even those not flagged by the 8x8 DCT.
 match=(detail>=.42) | (shape>=.94) | (col>=.93)
 root=cmp.visual(match,ra,rb,within=(a==b))
 assert ((np.einsum('ij,ij->i',g,g)>.99)|(np.einsum('ij,ij->i',u,u)>.99)).mean()>.985
 return root,detail,shape,col
def tile(im):
 g=Image.fromarray(im);return g.crop((0,27,144,206))

if __name__=='__main__':
 import time
 def prepare(a):
  if False:
   while not 'complete' in (B/('E'+a[-1])/'credit.log').read_text():time.sleep(2)
  print(a,frames(a).shape,flush=True)
 with ThreadPoolExecutor(2) as p:list(p.map(prepare,sys.argv[1:]))
