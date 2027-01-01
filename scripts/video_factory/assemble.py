from editor import *
from timeline import stamp, today
from decimal import Decimal

NUM_MAP = sorted([
    ('二零二八年一月一日','2028年1月1日'),('二零二七年一月一日','2027年1月1日'),('二零二七元旦','2027元旦'),
    ('一万四千八百七十五','14875'),('一万三千零二十九点五','13029.5'),('九万六千九百三十吨','96930吨'),
    ('一百零四点六万吨','104.6万吨'),('一百二十万吨','120万吨'),('一百万吨','100万吨'),('七十万吨','70万吨'),
    ('四点七五亿美元','4.75亿美元'),('四点七五亿','4.75亿'),('二十到四十吨','20到40吨'),
    ('百分之二十一','21%'),('百分之八点五','8.5%'),('前十一个月','前11个月'),('前十一月','前11月'),('十一月','11月'),('九月份','9月份'),
    ('二三二条款','232条款'),('百MW','100MW'),('一MW','1MW'),
    ('二零二七年一月一日','2027年1月1日'),('二零二六年十二月','2026年12月'),
    ('十二月三十一日','12月31日'),('十二月三十日','12月30日'),('十二月二十九日','12月29日'),('十二月二十八日','12月28日'),
    ('十二月二十七日','12月27日'),('十二月二十六日','12月26日'),('十二月二十五日','12月25日'),('十二月二十四日','12月24日'),
    ('十二月二十三日','12月23日'),('十二月二十二日','12月22日'),('十二月二十一日','12月21日'),('十二月二十日','12月20日'),
    ('十二月十九日','12月19日'),('十二月十八日','12月18日'),('十二月十七日','12月17日'),('十二月十六日','12月16日'),
    ('十二月十五日','12月15日'),('十二月十四日','12月14日'),('十二月十三日','12月13日'),('十二月十二日','12月12日'),
    ('十二月十一日','12月11日'),('十二月十日','12月10日'),('十二月九日','12月9日'),('十二月八日','12月8日'),
    ('一百五十七亿美元','157亿美元'),('一点六二亿美元','1.62亿美元'),('一点六亿美元','1.6亿美元'),
    ('四十五亿美元','45亿美元'),('三十二亿美元','32亿美元'),('一百亿美元','100亿美元'),('五十亿美元','50亿美元'),
    ('五百七十六台','576台'),('九百三十六项','936项'),('三百毫米','300毫米'),('二十八纳米','28纳米'),
    ('十四纳米','14纳米'),('七纳米','7纳米'),('四纳米','4纳米'),('三纳米','3纳米'),('两纳米','2纳米'),
    ('HBM四代','HBM4'),('HBM三代增强','HBM3e'),('HBM三代','HBM3'),('NVL七十二','NVL72'),
    ('二零三零年','2030年'),('二零二九年','2029年'),('二零二八年','2028年'),('二零二七年','2027年'),('二零二六年','2026年'),
    ('百分之八十五','85%'),('百分之八十','80%'),('百分之七十五','75%'),('百分之七十','70%'),
    ('百分之六十五','65%'),('百分之六十','60%'),('百分之五十五','55%'),('百分之五十','50%'),
    ('百分之四十五','45%'),('百分之四十','40%'),('百分之三十五','35%'),('百分之三十','30%'),
    ('百分之二十五','25%'),('百分之二十','20%'),('百分之十八','18%'),('百分之十五','15%'),
    ('百分之十二','12%'),('百分之十','10%'),('百分之八','8%'),('百分之六','6%'),('百分之五','5%'),
    ('一月一日','1月1日'),('一吉瓦','1GW'),('两吉瓦','2GW'),('五吉瓦','5GW'),
    ('十五年','15年'),('三十六个月','36个月'),('二十四个月','24个月'),('十八个月','18个月'),('十二个月','12个月'),
    ('三点五倍','3.5倍'),('二点五倍','2.5倍'),('一点八倍','1.8倍'),('一点五倍','1.5倍'),('一点三倍','1.3倍'),
    ('一万吨','1万吨'),('两万吨','2万吨'),('五千吨','5000吨'),('八百伏','800伏'),('四十八伏','48伏'),
    ('十万卡','10万卡'),('二十万卡','20万卡'),('五万卡','5万卡'),
    ('一千零三十万颗','1030万颗'),('九百五十万颗','950万颗'),('九百万颗','900万颗'),('八百八十万颗','880万颗'),
    ('三十五PFLOPS','35 PFLOPS'),('十二点六PFLOPS','12.6 PFLOPS'),('二点八倍','2.8倍'),
    ('二百八十八GB','288GB'),('二十二TB每秒','22TB/s'),
    ('百分之五十九点七','59.7%'),('百分之三十八点六','38.6%'),('百分之十九点三','19.3%'),('百分之三十三点三','33.3%'),
    ('百分之七十','70%'),('百分之五点五','5.5%'),('一百五十七亿美元','157亿美元'),('五十亿美元','50亿美元'),
    ('五百兆瓦','500MW'),('二零二九年三月','2029年3月'),
    ('TPU八代训练芯','TPU 8t训练芯'),('四比特','4-bit'),('一百万词元','100万词元'),('二零二七','2027'),
], key=lambda kv: -len(kv[0]))

k=int(sys.argv[1]);d,c,m,v=context(k);e1=B/f'E{k}';s=rd(e1/'plan.json');refs=s['source'];film=rd(m/'film.json');seconds=film['seconds'];entries=film['entries']
cap=[[a/24,b/24,t] for e in entries for a,b,t in e['caps']]
if cap[-1][1] < seconds-1:cap=[[e['start']+a/24,e['start']+b/24,t] for e in entries for a,b,t in e['caps']]
assert abs(cap[-1][1]-seconds)<.01
for x in cap:
 for a,b in NUM_MAP:x[2]=x[2].replace(a,b)
wr(m/'captions.json',cap)
(m/'subtitles.srt').write_text('\n\n'.join(f'{i+1}\n{stamp(u)} --> {stamp(w)}\n{x}' for i,(u,w,x) in enumerate(cap))+'\n')
items=rd(B/f'media/{k}.json');art={t:rd(B/f'{folder}/{k}/clips.json') for t,folder in [('d','design'),('s','studio')]}
mapping=(e1/'map.txt').read_text().strip().splitlines();assert len(mapping)==len(entries),(len(mapping),len(entries))
orig={};shots=[];seen=set()
dates=[dict(id=t,kind='report',url=z['url'],event_date=z['event'],published_date=z['date'],selection_reason=z['note']) for t,z in refs.items()]
for i,(line,e) in enumerate(zip(mapping,entries),1):
 p=round(e['start']*24)
 for arg in line.split():
  code,_,v_str=arg.partition(':');j=code[0];idx=int(code[1:]);nb=round(24*float(v_str)) if v_str else round(e['end']*24)-p
  assert code not in seen and nb>0,(code,nb)
  seen.add(code);z=refs.get(e['ref'])
  reftext=(z.get('badge') or (z['name']+'  '+z['date'].replace('-','.')) if z else '')
  row=dict(key=code,scene=i,n=nb,chapter=e['chapter'],chapter_id=e['chapter_id'],spoken=e['text'],start=p/24,end=(p+nb)/24,ref=e['ref'],evidence=([z] if z else []),reftext=reftext)
  if j.isupper():
   which=ord(j)-65;r=items[which]
   src=Path(r['file']);uid=r['url'];l,h,why=r['cuts'][idx-1]
   if uid not in orig:
    orig[uid]=dict(id=uid,seconds=min(r['seconds'],r['length']),cuts=[],file_sha256=filehash(src))
    dates.append(dict(id='film'+str(len(orig)),kind='footage',url=r['url'],event_date=r['shot'],published_date=r['date'],captured_date=r['shot'],selection_reason=r['reason']+'。以近期实拍对照概念，不作报道现场。'+r['rights']))
   dur=min(h-l-.07,nb/24)
   assert dur*1.34>=nb/24,(code,dur,nb/24)
   a=l+.032;orig[uid]['cuts'].append([round(a,4),round(a+dur,4),row['start'],row['end']])
   stamp0=r['shot'].replace('-','.')
   tag=r.get('tag','技术现场')
   assert 'dvidshub.net' not in uid.lower(), f'Forbidden military filler source: {uid}'
   site_credit = f"{r.get('site') or '公开实拍'}  {stamp0}"
   row.update(mode='real',file=str(src),duration=dur,original_start=a,reason=why,rights=r['rights'],source=uid,label='实拍资料 · '+tag,credit=site_credit,dvids=False)
  else:
   rec=art[j][idx-1]
   lab='自制示意' if j=='s' else '资料图解' if z else '假设算例' if e['ref']=='举例' else '情景推演'
   row.update(mode='art',file=rec['file'],reason=rec['summary'],rights=rec.get('rights','本片原创计算图形'),label=lab,credit=f'自制  {today}',original_start=0)
  shots.append(row);p+=nb
 assert p==round(e['end']*24),(i,p,round(e['end']*24))
assert shots[0]['mode']=='art' and abs(shots[-1]['end']-seconds)<.001
df=check_news_dates.check(dict(items=dates));print('dates',k,df['passed'],df['errors'])
wr(m/'edl.json',dict(seconds=seconds,sources=list(orig.values())))
sh=check_clip_share.check(json.loads((m/'edl.json').read_text(),parse_float=Decimal))
print('shares',k,sh['passed'],sh['listed_edit_percent'],[(round(r['source_percent'],1),round(r['longest_run_seconds'],1)) for r in sh['sources']],sh['long_runs'])
real=sum(l['n'] for l in shots if l['mode']=='real')/24
pct=100*real/seconds
print('shots',k,len(shots),'captions',len(cap),'real_s',round(real,2),'real_pct',round(pct,2),'total_s',round(seconds,2))
for name,o in [('dates',dict(items=dates)),('dates-check',df),('share',sh),('shots',shots)]:wr(m/(name+'.json'),o)
assert df['passed'] and sh['passed'] and 50.0<=pct<=60.0 and all(r['edit_percent']<10.0 for r in sh['sources']),(df['passed'],sh['passed'],pct,[r['edit_percent'] for r in sh['sources']])
wr(m/'sources.json',s)
idxs=[rd(e1/'visit_report.json')] if (e1/'visit_report.json').exists() else []
wr(m/'evidence.json',dict(timeline=shots,sources=refs,research=s['research'],external=[r for r in items if r['url'] in orig],originals=art,cover='AI 示意。首帧、封面同图。',selection='情景与数据重绘区分报道和测算。多源贴题真实视频资料逐段标明网站出处与日期，单源占比低于10%，无任何无关军事凑数素材。',real_seconds=real,real_percent=pct,indices=idxs))
