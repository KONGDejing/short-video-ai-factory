import sys,json,time,fcntl,subprocess as sp
from pathlib import Path
from PIL import Image

B = Path(__file__).resolve().parent

NOTES = {
 1: [
  '重型紫铜母排接入八卡液冷算力托盘三维剖面',
  '精炼铜百分之十五到百分之三十阶梯税率三维台阶',
  '高功率机房配电变压器铜绕组与母线槽热流示意',
  '传统四十八伏铜排与八百伏高压直流截面积对比',
  '兆瓦级智算中心用铜量从变压器到冷板拆解树',
  '海外精炼铜船期备货与库存缓冲压力天平',
  '供电基建溢价传导至云端算力租约价格齿轮',
  '算力尽头拼供电与基础金属材料效率三维总览',
 ],
 2: [
  '谷家自研专用加速芯粒与绿厂通用GPU光学对决台',
  '专用脉动阵列矩阵乘与通用流处理器流水线对比',
  '博通与甲骨文一百五十七亿美元算力长约算力集群',
  '八颗HBM高带宽存储环绕先进封装硅中介层拆解',
  '固定大模型推理每瓦特吞吐与总体拥有成本天平',
  '通用软件生态护城河与算子迁移适配工程齿轮',
  '训练集群与超大规模推理负载双轨分流三维图',
  '二零二七云大厂自研芯粒与老黄底座竞合版图',
 ],
 3: [
  '高密算力服务器机柜阵列与橙色光学合规核查光束',
  '五百七十六台高功率服务器装箱序列号流转追踪链',
  '一点六二亿美元算力整机多级渠道分销节点沙盘',
  '东南亚四十五亿美元新建超大规模机房算力版图',
  '整机固件遥测定位、供电功率指征与机房审计锁',
  '跨区流转灰色溢价收窄与合规云租赁分流天平',
  '全球算力硬件供应链物理核查与账本穿透防线',
  '本土算力集群自主突围与跨区合规租用双路径',
 ],
 4: [
  '三百毫米虹彩晶圆真空吸盘与深紫外投影物镜特写',
  '九百三十六项进口暂定税率元旦调整分类三维矩阵',
  '光刻胶、高纯电子特气与精密光学部件降本通道',
  '成熟与先进工艺腔体关键零配件进口与国产衔接齿轮',
  '本土晶圆产线扩产设备折旧与耗材成本优化天平',
  '国产刻蚀薄膜清洗装备机台导入验证闭环回路',
  '税则精准滴灌上游短板与整机国产化协同飞轮',
  '二零二七国产半导体装备与材料供应链进阶全景',
 ],
 5: [
  '重型燃气轮机钛合金叶轮直连液冷超算机柜三维模型',
  '三十二亿美元自建一吉瓦电厂十五年锁电长约沙盘',
  '公用电网多年并网排队红灯对比表后直供绿色快车道',
  '十万卡集群毫秒级功率阶跃冲击传统变压器波形仪',
  '天然气管道直供、联合循环燃机与储能缓冲微网回路',
  '机房选址逻辑从靠近光纤骨干转向贴近气田电厂',
  '每度电边际成本与算力提前十八个月上线收益天平',
  '算力竞速下半场芯片库存乘以自备电力速度总公式',
 ],
}

for i, seq in NOTES.items():
 p = B / str(i)
 p.mkdir(exist_ok=True, parents=True)
 items = [dict(file=str(p / f'{k+1:02}.mp4'), summary=x) for k, x in enumerate(seq)]
 (p / 'plan.json').write_text(json.dumps(items, ensure_ascii=False, indent=1))

def save(i):
 with open('lock','w') as f:
  fcntl.flock(f,fcntl.LOCK_EX)
  p=B/str(i);q=json.loads((p/'plan.json').read_text());records=[x for x in q if Path(x['file']).exists()]
  (p/'clips.tmp').write_text(json.dumps(records,ensure_ascii=False,indent=2))
  (p/'clips.tmp').replace(p/'clips.json')

def grid(file,imgs):
 Path('qa').mkdir(exist_ok=True)
 while True:
  imgs.save('qa/'+file+'.jpg',quality=78,optimize=True)
  if Path('qa/'+file+'.jpg').stat().st_size<220000:return
  imgs.thumbnail((int(imgs.width*.86),int(imgs.height*.86)))

def main():
 op,exe,i=sys.argv[1:4];i=int(i);ks=list(map(int,sys.argv[4:])) or list(range(1,len(NOTES[i])+1))
 if op.startswith('qa'):
  cols=min(4,len(ks));dest=Image.new('RGB',(192*cols,342*3*((len(ks)+cols-1)//cols)))
  for n,k in enumerate(ks):
   for f,t in enumerate([12,90,162]):
    img=Image.frombytes('RGB',(720,1280),sp.check_output(['./'+exe,str(k),str(t)]))
    dest.paste(img.resize((192,342),Image.Resampling.LANCZOS),(192*(n%cols),342*(f+3*(n//cols))))
  dest.thumbnail((1000,1250));grid(op,dest);return
 for k in ks:
  m=time.time();p=B/str(i);src=p/f'{k:02}.tmp.mp4';dest=p/f'{k:02}.mp4'
  a=sp.Popen(['./'+exe,str(k)],stdout=sp.PIPE)
  sp.run(('ffmpeg -v error -nostdin -y -f rawvideo -pix_fmt rgb24 -s 720x1280 -r 24 -i - -filter_threads 1 -vcodec libx264 -crf 16 -preset veryfast -pix_fmt yuv420p -threads 1 -an -movflags +faststart '+str(src)).split(),stdin=a.stdout,check=True)
  assert a.wait()==0
  src.replace(dest);save(i)
  print('studio',i,k,round(time.time()-m,1),flush=True)

if __name__=='__main__':main()
