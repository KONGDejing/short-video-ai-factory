from editor import *
from timeline import today
from concurrent.futures import ThreadPoolExecutor
import av
k=int(sys.argv.pop(1));d,c,m,v=context(k);shots=rd(m/'shots.json');caps=rd(m/'captions.json');f=rd(m/'film.json')
cache=B/f'E{k}/mux';cache.mkdir(exist_ok=True)
intro=27/24
ass(m,[],[])
head=(m/'track.ass').read_text()
def track(r):
 lines=[head];a=r['start'];b=r['end'];lo=max(a,intro);hi=b
 def add(start,end,text,y,sty,fs=0,x=510,tag='',width=1170):
  if end-start<.002:return
  fs=min(fs,math.floor(width/max(1,font(100).getlength(text)/100)))
  pos='{\\an5\\pos('+str(x)+','+str(y)+')\\fs'+str(fs)+tag+'}'
  lines.append(f'Dialogue: 1,{asstime(max(0,start-a-.004))},{asstime(end-a-.004)},{sty},,0,0,0,,{pos}{text}\n')
 for u,w,t in caps:
  if u<b-.001 and w>lo+.001:add(max(lo,u),min(w,b),t,1403,'Talk',79)
 key=r['key'];i=r['scene'];cid=r['chapter_id'];real=r['mode']=='real';note=r['reftext']
 if real:
  add(lo,hi,r['label']+'    /    '+r['credit'],1492,'Source',43)
  add(lo,hi,(('解说依据  ·  '+note) if note else '资料画面，仅作场景说明')+'     /     AI 配音剪辑',1543,'Source',34)
 else:
  credit=r['label']+'   /   '+(note if note else f'原创图解   {today}')
  add(lo,hi,credit,1492,'Source',43)
  add(lo,hi,'AI 配音剪辑',1543,'Source',34)
 if key[0]!='d':
  add(lo,hi,f'0{cid}    /    '+r['chapter'],277,'Accent',53)
 return ''.join(lines)
dark=Image.new('RGBA',(1080,1920),'#020913')
mask=np.interp(np.arange(1920),[0,240,390,1140,1240,1310,1380,1540,1720,1919],[28,20,0,0,3,28,156,193,151,65]).astype(np.uint8).reshape(-1,1)
dark.putalpha(Image.fromarray(mask).resize(dark.size))
if not (cache/'shade.png').exists():dark.save(cache/'shade.png')
def run(r):
 key=r['key'];i=r['scene'];n=r['n'];u=n/24;src=Path(r['file'])
 real=r['mode']=='real';data=track(r);sub=cache/(key+'.ass');sub.write_text(data)
 if real:
  seconds=r['duration']
  with av.open(str(src)) as z:
   w,h=z.streams.video[0].width,z.streams.video[0].height
  if w<h:
   view='scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920'
  else:
   fh=1010
   view=f'split=2[t][l];[t]scale=120:220:force_original_aspect_ratio=increase,crop=120:220,boxblur=10:2,eq=brightness=-0.17,scale=1080:1920,setsar=1[t1];[l]scale=-2:{fh}:flags=lanczos,crop=1080:{fh}:(iw-ow)*0.5:0,setsar=1[l1];[t1][l1]overlay=0:{(1850-fh)//2}:shortest=1'
 else:
  with av.open(str(src)) as z:
   vi=z.streams.video[0];seconds=vi.frames/float(vi.average_rate)
  view="scale=1080:1920:flags=bicubic"
 start=r['original_start']
 args=['ffmpeg','-v','error','-nostdin','-y','-filter_complex_threads','1','-threads','1','-ss',f'{start:.6f}','-t',f'{seconds:.6f}','-i',src,'-i',cache/'shade.png']
 if r['start']==0:args+=['-i',c/'cover.png']
 layer=('[shade];[shade][2:v]overlay=0:0:enable=\'lt(t,1.125)\',' if r['start']==0 else ',')
 flt=f"[0:v]settb=AVTB,setpts=(PTS-STARTPTS)*{u/seconds:.8f},fps=24:start_time=0,tpad=stop_mode=clone:stop_duration=0.3,trim=end_frame={n},settb=1/24,setpts=N,{view},setsar=1,format=yuv420p[v];[v][1:v]overlay=0:0{layer}ass=filename='{sub}':fontsdir='{B/'fonts'}',setsar=1,format=yuv420p[out]"
 args+=['-filter_complex',flt,'-map','[out]','-an','-map_metadata','-1','-frames:v',n,'-threads','2','-c:v','libx264','-preset','superfast','-crf','18','-maxrate','9400k','-bufsize','15000k','-x264-params','keyint=48:aq-mode=2','-color_primaries','bt709','-colorspace','bt709','-color_trc','bt709','-pix_fmt','yuv420p','-video_track_timescale','24000']
 sig=hashlib.sha256((str(args)+data+filehash(src)+filehash(cache/'shade.png')+(filehash(c/'cover.png') if r['start']==0 else '')).encode()).hexdigest()[:18]
 path=cache/f'{key}-{sig}.mp4'
 if not path.exists():
  tmp=path.with_suffix('.tmp.mp4')
  sp.run(list(map(str,args+[tmp])),check=True)
  with av.open(str(tmp)) as z:assert z.streams.video[0].frames==n,(key,n,z.streams.video[0].frames)
  tmp.replace(path)
  print(i,key,n,time.strftime('%H%M%S'),flush=True)
 return path
if __name__=='__main__':
 chosen=shots if not sys.argv[1:] else [r for r in shots if r['key'] in sys.argv[1:]]
 with ThreadPoolExecutor(max_workers=1 if sys.argv[1:] else 2) as ex:paths=list(ex.map(run,chosen))
 if len(chosen)!=len(shots):sys.exit()
 (cache/'list.txt').write_text(''.join("file '"+str(p)+"'\n" for p in paths))
 (m/'track.ass').write_text(head+''.join(re.sub(r'(?m)^Dialogue: 1,([\d:.]+),([\d:.]+),',lambda t:'Dialogue: 1,'+','.join(asstime(sum(float(s)*60**j for j,s in enumerate(reversed(v.split(':'))))+r['start']) for v in t.groups())+',',track(r)[len(head):]) for r in shots))
 o=c/'master.mp4';tmp=o.with_suffix('.working.mp4')
 sp.run(['ffmpeg','-v','error','-nostdin','-y','-f','concat','-safe','0','-i',cache/'list.txt','-i',m/'mix.wav','-map','0:v','-map','1:a','-map_metadata','-1','-c:v','copy','-bsf:v','setts=pts=(N+round((PTS-DTS)/1000)-2)*1000:dts=(N-2)*1000','-video_track_timescale','24000','-c:a','aac','-b:a','160k','-ar','48000','-movflags','+faststart',tmp],check=True)
 with av.open(str(tmp)) as z:assert z.streams.video[0].frames==round(f['seconds']*24)
 tmp.replace(o)
 wr(c/'mux.json',dict(visual=[filehash(p) for p in paths],master=filehash(o),captions=filehash(m/'track.ass'),cover=filehash(c/'cover.png'),plan=filehash(B/f'E{k}/plan.json'),wav=filehash(m/'mix.wav'),edl=filehash(m/'edl.json'),sources=filehash(m/'evidence.json')))
 print('complete',o.stat().st_size,flush=True)

