from plates import *
def desk(d,x,y,p,a,b,c,sz=1,empty=False):
 w=108*sz;h=12*sz
 shade=tint(b,'#000000',.26)
 # Screen
 box(d,x-w*.33,y-h*5,w*.66,h*4,a,4)
 box(d,x-w*.31,y-h*4.8,w*.62,h*3.58,b,2)
 for k in range(4):
  t=(p*1.35-k*.15)%1;left=x-w*.275
  ln(d,left,y-h*(4.25-k*.82),left+w*(.24+.2*sin(k*2.2)+.08)*s(t*3),y-h*(4.25-k*.82),c,max(1,round(2*sz)))
 ln(d,x,y-h,x,y,a,round(h*.5))
 box(d,x-w*.5,y,w,h,shade,3);box(d,x-w*.5,y,w,h*.54,a,3)
 for side in (-1,1):
  ln(d,x+side*w*.39,y+h,x+side*w*.39,y+h*3.1,a,round(h*.55))
 if not empty:
  q=x+sin(p*2)*w*.04;v=y-h*3
  box(d,q-w*.2,v+h*1.2,w*.4,h*3.6,c,round(h*1.2))
  circ(d,q,v,w*.117,c)
  box(d,x-w*.22,y-h*.62,w*.44,h*2.32,b,int(h*.48),a,max(1,int(1.2*sz)))
  ln(d,x,y+h*1.7,x,y+h*3.1,a,int(.56*h))
def doc(d,x,y,w,h,ink,bg,accent,t=1):
 box(d,x+5,y+8,w,h,tint(ink,bg,.42),5)
 box(d,x,y,w,h,bg,4,ink,1)
 d.polygon([(x+w*.74,y),(x+w,y+h*.22),(x+w*.74,y+h*.22)],tint(bg,ink,.3))
 for k in range(6):
  y0=y+h*(.28+.105*k)
  ln(d,x+w*.12,y0,x+w*(.12+(.68-.2*(k%3==2))*rise(t*6-k*.7)),y0,accent if k in [0,3] else tint(ink,bg,.23),max(1,int(.022*w)))
def magnifier(d,x,y,r,acc,inner):
 circ(d,x,y,r+2,None,inner,8);circ(d,x,y,r,None,acc,5);ln(d,x+r*.74,y+r*.74,x+r*1.43,y+r*1.43,acc,10)
def stamp(d,x,y,r,ok,c,w=6):
 circ(d,x,y,r,c)
 if ok:d.line([(x-r*.51,y),(x-r*.15,y+r*.32),(x+r*.48,y-r*.4)],fill='#ffffff',width=w,joint='curve')
 else:
  for k in (-1,1):ln(d,x-r*.38,y+k*r*.38,x+r*.38,y-k*r*.38,'#ffffff',w)
def pulse(d,x,y,w,h,c,t,seed=4):
 for j in range(int(w/6)):
  u=j*6/w
  q=h*(.025+.86*abs(sin(t+5*u+seed))**4*(.36+.5*abs(sin(seed+u*17-t*2))*abs(cos(seed+u*38+t*4))))
  ln(d,x+6*j,y-q,x+6*j,y+q,c,3)
def profile(d,x,y,r,a,p):
 # Isometric silicon identification badge
 circ(d,x,y,r,a)
 circ(d,x+r*.0,y-r*.3,r*.28,p)
 d.chord((x-.66*r,y+.09*r,x+.66*r,y+1.08*r),210,330,p)
def arrowring(d,x,y,r,j,t,c,w=9):
 a=360*t+120*j
 b=a+92
 arc(d,x,y,r,a,b,c,w)
 rad=b*pi/180;x1=x+(r-w*.5)*cos(rad);y1=y+(r-w*.5)*sin(rad)
 arrow(d,x1,y1,x1-15*sin(rad),y1+15*cos(rad),c,w,w*2)
def lock(d,x,y,w,c,a):
 arc(d,x,y-w*.24,w*.31,170,370,c,int(w*.10))
 box(d,x-w*.5,y-w*.26,w,w*.68,c,w*.08)
 circ(d,x,y,w*.093,a);ln(d,x,y,x,y+w*.22,a,int(w*.08))
def fan(d,x,y,R,p,c,b,blades=7):
 circ(d,x,y,R,b,c,2)
 for k in range(blades):
  a=(k/blades+p)*tau
  pts=[(x+R*h*cos(a+z),y+R*h*sin(a+z)) for h,z in ((.07,0),(.72,.18),(.91,.48),(.89,.72),(.42,.42),(.09,.51))]
  d.polygon(pts,c)
 circ(d,x,y,R*.19,c,b,2)
def gear(d,x,y,R,p,c,n=16):
 pts=[(x+R*h*cos((k/n+p+z/n)*tau),y+R*h*sin((k/n+p+z/n)*tau)) for k in range(n) for z,h in ((0,.82),(.2,.98),(.58,.98),(.68,.82))]
 d.polygon(pts,c)
def swoop(d,x,y,X,Y,depth,t,a,b):
 pts=bez(x,y,X,Y)
 d.line(pts,b,width=depth,joint='curve')
 n=len(pts)
 for i in range(4):
  k=int(((t*.21+i*.25)%1)*(n-1))
  dot(d,*pts[k],4+i%2,a)
def grid(d,x,y,w,h,a,dx=24,dy=24):
 for k in range(0,w+1,dx):ln(d,x+k,y,x+k,y+h,a,1)
 for j in range(0,h+1,dy):ln(d,x,y+j,x+w,y+j,a,1)
def checkmark(d,x,y,w,p,c):
 pts=[(x,y),(x+w*.35,y+w*.31),(x+w,y-w*.44)]
 q=clamp(p)*2
 m=min(int(q),1)
 u,v=pts[m];xo,yo=pts[m+1]
 d.line(pts[:m+1]+[(lerp(u,xo,q-m),lerp(v,yo,q-m))],c,width=max(2,int(w*.14)),joint='curve')

