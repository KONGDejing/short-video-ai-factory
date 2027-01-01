from pathlib import Path
from PIL import Image,ImageOps
import sys,json
B=Path(__file__).resolve().parent
(B/'qa').mkdir(exist_ok=True)
def sheet(arr,width,ht,col,path):
 arr=list(arr)
 m=Image.new('RGB',(col*width,ht*((len(arr)+col-1)//col)),(17,21,24))
 for i,x in enumerate(arr):
  im=Image.open(x).convert('RGB') if isinstance(x,(str,Path)) else x.convert('RGB');im.thumbnail((width,ht));m.paste(im,(width*(i%col),ht*(i//col)))
 m.thumbnail((998,1260));m.save(B/'qa'/f'{path}.jpg',quality=78,optimize=True)
 while (B/'qa'/f'{path}.jpg').stat().st_size>220000:
  m.thumbnail((int(m.width*.88),int(m.height*.88)));m.save(B/'qa'/f'{path}.jpg',quality=78,optimize=True)
if __name__=='__main__':
 sheet([B/x for x in sys.argv[2:]],308,450,3,sys.argv[1])
