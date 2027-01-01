import os,sys,pathlib,math,json,re,hashlib,subprocess as sp,functools,time
os.environ['OPENBLAS_NUM_THREADS']='1'
from pathlib import Path
from PIL import Image,ImageDraw,ImageFilter,ImageFont,ImageOps
import numpy as np
from timeline import B,P,context,filehash,rd,wr,word,check_news_dates,check_clip_share,today
from qa import sheet
os.umask(0o077)
fonts=B/'fonts'
def execmedia(args):
 return sp.check_output(list(map(str,args)))
def meta(p):
 return json.loads(execmedia(['ffprobe','-v','error','-of','json','-show_entries','stream=width,height,nb_frames,codec_type,duration,avg_frame_rate',p]))['streams']
def frame(p,t):
 import io
 return Image.open(io.BytesIO(execmedia(['ffmpeg','-v','error','-nostdin','-threads','2','-ss',t,'-i',p,'-filter_threads','1','-frames:v',1,'-vcodec','png','-f','image2pipe','-']))).convert('RGB')
@functools.lru_cache(72)
def font(n,b=True):
 return ImageFont.truetype(str(fonts/('NotoSansCJK-'+('Bold' if b else 'Regular')+'.ttc')),n,index=2)
def draw(im,x,y,s,n,col,w=906,outline=0):
 while font(n).getlength(s)>w:n-=1
 d=ImageDraw.Draw(im)
 d.text((x,y),s,font=font(n),fill=col,anchor='mm',stroke_width=outline,stroke_fill='#060c12')
def shade(im,points):
 mask=np.interp(np.arange(im.height),*zip(*points)).astype(np.uint8).reshape(-1,1)
 return Image.composite(Image.new('RGB',im.size,'#040914'),im,Image.fromarray(mask).resize(im.size))
def asstime(t):
 c=round(t*100)
 return f'{c//360000}:{c//6000%60:02}:{c//100%60:02}.{c%100:02}'
def ass(m,caps=[],shots=[]):
 header="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
WrapStyle: 2
YCbCr Matrix: TV.709
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Talk,Noto Sans CJK SC,73,&H00FFFFFF,&H00000000,&H00100B06,&H7F050505,-1,0,0,0,100,100,0,0,1,4,2,5,0,0,0,1
Style: Source,Noto Sans CJK SC,41,&H00D1DFE6,&H00000000,&H00100B06,&H80000000,0,0,0,0,100,100,0,0,1,2,1,5,0,0,0,1
Style: Accent,Noto Sans CJK SC,47,&H0056D7FE,&H00000000,&H000E0904,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
 (m/'track.ass').write_text(header)
