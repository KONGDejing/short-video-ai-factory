#include<bits/stdc++.h>
using namespace std;
constexpr int W=720,H=1280,N=W*H; constexpr float pi=3.1415926;
using F=float;
struct V{
 F x=0,y=0,z=0;
 V operator+(V b)const{return {x+b.x,y+b.y,z+b.z};}
 V operator-(V b)const{return {x-b.x,y-b.y,z-b.z};}
 V operator*(F k)const{return {k*x,k*y,k*z};}
 F dot(V b)const{return x*b.x+y*b.y+z*b.z;}
};
struct C{
 F r,g,b;
 C operator*(F k)const{return {r*k,g*k,b*k};}
 C operator+(C c)const{return {r+c.r,g+c.g,b+c.b};}
};
struct P{unsigned char r,g,b;};
unsigned char sat(F k){return min(255.f,max(0.f,k));}
P px(C c){return {sat(c.r),sat(c.g),sat(c.b)};}
C black{4,10,18},steel{81,118,145},alloy{145,175,189},gold{237,150,53},teal{22,97,110},chip{22,42,56},amber{260,148,29},aqua{25,232,266},sky{77,168,255},ice{185,247,260},red{247,64,31},white{252,255,255};
F rand1(int n){unsigned a=unsigned(n)*2654435761u;a^=a>>16;a*=2246822519u;return (a>>12)/1048576.f;}
F clamp1(F v){return min(1.f,max(v,0.f));}
F ease(F v){v=clamp1(v);return v*v*(3-2*v);}
F sq(F k){return k*k;}
V X{1},Y{0,1},Z{0,0,1},R,U,D,O;
V pol(F r,F a,F z=0){return {r*cos(a),r*sin(a),z};}
F S,L,T,A;
P pix[N],bg[N];unsigned char grain[N];F depth[N];
void cam(F a,F e,F s,V o={},F l=32){
 R={cos(a),sin(a),0};D={sin(a)*cos(e),-cos(a)*cos(e),sin(e)};U={-sin(a)*sin(e),cos(a)*sin(e),cos(e)};
 O=o;S=s;L=l;A=a;
}
V pr(V p){p=p-O;F d=p.dot(D),f=L/max(.1f,L-d);return {360+S*f*p.dot(R),585-S*f*p.dot(U),d*f};}
void poly(initializer_list<V> w,C c){
 V v[10];int n=0;F y0=H,y1=0,x0=W,x1=0;
 for(V p:w){V a=pr(p);v[n++]=a;y0=min(y0,a.y);y1=max(y1,a.y);x0=min(x0,a.x);x1=max(x1,a.x);}
 if(x1<0||x0>=W||y0>=H||y1<0)return;
 v[n]=v[0];P col=px(c);
 for(int y=max(0,int(ceil(y0)));y<min(F(H),y1);y++){
 F l=1e8,r=-1e8,lz=0,rz=0;
 for(int j=0;j<n;j++){V a=v[j],b=v[j+1];if((a.y>y)==(b.y>y))continue;F f=(y-a.y)/(b.y-a.y);F x=a.x+f*(b.x-a.x),z=a.z+f*(b.z-a.z);if(x<l){l=x;lz=z;}if(x>r){r=x;rz=z;}}
 if(l>=W||r<=0||r<=l)continue;
 int xl=max(0,int(ceil(l))),xr=min(W,int(ceil(r)));F dz=(rz-lz)/(r-l),z=lz+(xl-l)*dz;
 for(int x=xl+y*W;x<xr+y*W;x++,z+=dz)if(z>=depth[x]){pix[x]=col;depth[x]=z;}
 }
}
void plane(V p,V a,V b,C c){a=a*.5;b=b*.5;poly({p-a-b,p+a-b,p+a+b,p-a+b},c);}
void slab(V p,F a,F b,C c){plane(p,X*a,Y*b,c);}
void box(V p,F a,F b,F h,C c){
 V x=X*a,y=Y*b,z=Z*h;
 V dir=O+D*L-p-z*.5;
 if(dir.z>0)plane(p+z,x,y,c);else plane(p,x,y,c*.3);
 plane(p+z*.5+x*(dir.x>0?.5:-.5),y,z,c*.46);
 plane(p+z*.5+y*(dir.y>0?.5:-.5),x,z,c*.71);
}
void ring(V p,F r,F m,F h,C c,int n=100){
 for(int j=0;j<n;j++){
 F a=2*pi*j/n,b=2*pi*(j+1)/n;
 V u=pol(1,a),v=pol(1,b),x=p+u*r,y=p+v*r,xx=p+u*m,yy=p+v*m,z=Z*h;
 F q=cos(3*a-A*2-T);
 C side=c*(.28+.21*cos(a+A)+.44*pow(q,14)) + ice*(.38*pow(cos(5*a+T),52));
 if(h>0){poly({x,y,y+z,x+z},side);if(m>0)poly({xx,yy,yy+z,xx+z},side*.63);}
 poly({x+z,y+z,yy+z,xx+z},c*(.85+.15*sin(a+A)));
 }
}
struct Light{V v;F r;C c;};vector<Light> lights;
void gl(V p,F r,C c){lights.push_back({pr(p),r,c});}
void lamp(V p,F r,C c){
 int xl=max(0,int(p.x-r)),xr=min(W,int(p.x+r)+1),yl=max(0,int(p.y-r)),yr=min(H,int(p.y+r)+1);
 F rr=1/(r*r);
 for(int y=yl;y<yr;y++){F b=1-sq(y-p.y)*rr;
 for(int x=xl;x<xr;x++){F f=b-sq(x-p.x)*rr;if(f<=0)continue;f=f*f*f;auto &v=pix[y*W+x];v=px({v.r+c.r*f,v.g+c.g*f,v.b+c.b*f});}}
}
void rod(V p,V q,F w,C c){
 V v=q-p;V r=R*v.dot(U)-U*v.dot(R);r=r*(w*.5/sqrt(r.dot(r)+1e-6));
 poly({p+r,p-r,q-r,q+r},c);
}
void die(V p,F size,C col,int seed=0){
 box(p,size,size,.07,black);
 p=p+Z*.073;slab(p,.965*size,.965*size,col*.64);
 for(int a=0;a<6;a++)for(int b=0;b<5;b++){
 F f=rand1(a*77+b*9+seed);V v=p+V{(a-2.5f)*.156f,(b-2)*.187f,.002f}*size;
 slab(v,.144*size,.176*size,col*(.41+.59*f));
 for(int j=-2;j<=2;j++)slab(v+V{j*.023f,0,.002f}*size,.008*size,.13*size,col*(1.28*f+.4));}
}

C peach{255,127,80},cream{237,231,215},sage{72,202,156},violet{155,103,254},pink{255,80,142},jade{16,137,109},mint{124,255,197},ink{14,24,39},clay{182,90,50};
F tau=2*pi;
F wave(F f){return .5-.5*cos(tau*f);}
F frac(F f){return f-floor(f);}
C mix(C a,C b,F f){return a*(1-f)+b*f;}
V mix(V a,V b,F f){return a*(1-f)+b*f;}
void rect(V p,F x,F y,F t,C c){
 slab(p+Y*(y/2),x+t,t,c);slab(p-Y*(y/2),x+t,t,c);
 slab(p+X*(x/2),t,y,c);slab(p-X*(x/2),t,y,c);
}
void beam(V p,V x,V y,V z,C c){
 plane(p+z*.5,x,y,c);plane(p-z*.5,x,y,c*.54);
 plane(p+x*.5,y,z,c*.45);plane(p-x*.5,y,z,c*.62);
 plane(p+y*.5,x,z,c*.4);plane(p-y*.5,x,z,c*.77);
}
void floor29(F z,C base,F scale=1){
 slab(Z*z,55,55,base*.73);
 for(int i=-11;i<=11;i++){
   slab({i*scale,0,z+.007},.018,55,base);
   slab({0,i*scale,z+.007},55,.018,base);
 }
}
void coin(V p,F r,C c,int m=0){
 ring(p,.99*r,0,r*.15,c,48);
 p.z+=r*.152;ring(p,r,r*.93,.025*r,c*1.27,48);
 ring(p,r*.83,r*.79,.013*r,c*.71,48);
 if(m==0){
  slab(p+Z*.012,r*.48,r*.48,c*.64);
  rect(p+Z*.015,r*.54,r*.54,.033,c*1.36);
 } else{
  for(int i=0;i<3;i++)slab(p+V{(i-1)*.27f,.1f*i,.014f}*r,r*.17,r*(.5+.2*i),c*1.48);
 }
}
void paper(V p,F k,C c,int seed,int highlight=0){
 box(p,2.3*k,2.96*k,.024,cream*.97);p.z+=.027;
 slab(p+V{-.58,.99,.001}*k,.74*k,.27*k,c);slab(p+V{.74,1.04,.001}*k,.31*k,.064*k,c);
 for(int j=0;j<7;j++){
  F w=1.34+.49*rand1(j*73+seed);C l=(highlight&&j==3?red:steel*.73);
  slab(p+V{-.96f+w*.5f,.56f-j*.212f,.003}*k,k*w,k*.084,l);
 }
 slab(p+V{.52,-1.09,.002}*k,.64*k,.14*k,c);
}
void monitor(V p,F k,F u,C c){
 box(p+V{0,.12,0}*k,1.5*k,1*k,.1*k,steel);box(p+V{0,.1,.07}*k,.26*k,.2*k,1.32*k,chip);
 p.z+=1.84*k;beam(p,X*(4.1*k),Y*(.19*k),Z*(2.42*k),chip);
 V face=p-Y*(.103*k);plane(face,X*(3.9*k),Z*(2.24*k),mix(black,c,.088*u));
 face=face-Y*.012;
 for(int j=-3;j<=3;j++){
  plane(face+V{-1.4,0,.24f*j}*k,X*(.62*k),Z*(.064*k),c*(.7*u));
 }
 for(int j=0;j<14;j++){
  F h=(.18+.57*wave(2*T-.04*j)+.74*pow(j/14.f,2.f))*k;
  plane(face+V{(-.8f+.171f*j)*k,0,-.79f*k+h*.5f},X*(.121*k),Z*h,mix(ice,c,j/14.f)*u);
 }
 plane(face+V{.37,0,.89}*k,X*(2.31*k),Z*(.044*k),c*.64*u);
 gl(face,147*k,c*.23*u);
}
void checkmark(V p,F s,C c,bool ok){
 if(ok){rod(p-X*(s*.67),p-X*(s*.13)-Y*(s*.5),s*.23,c);rod(p-X*(s*.13)-Y*(s*.5),p+X*(s*.68)+Y*(s*.59),s*.23,c);}
 else{rod(p-(X+Y)*(s*.48),p+(X+Y)*(s*.48),s*.22,c);rod(p-(X-Y)*(s*.48),p+(X-Y)*(s*.48),s*.22,c);}
}
void shadow(V p,F x,F y){slab(p-X*.11+Y*.07,x+.16,y+.09,ink*.53);}
void clockface(V p,F size,F t,C rim,C c){
 ring(p,size,0,.18,rim);p.z+=.19;ring(p,size*.95,0,.07,chip*.42);
 p.z+=.08;ring(p,size*.95,size*.933,.03,c);
 for(int j=0;j<60;j++){
  F a=pi*.5-j*tau/60;
  rod(p+pol(size*.873,a),p+pol(size*(j%5?.836:.733),a),size*(j%5?.014:.032),j%5?steel:ice);
 }
 for(int j=0;j<3;j++){
  F a=pi*.5-t*tau*(j==0?.066:j==1?1:4);
  C col=j==2?peach:j?ice:c;
  p.z+=.026;
  rod(p-pol(size*.135,a),p+pol(size*(.47+.16*j),a),size*(.074-.027*j),col);
 }
 ring(p,size*.074,0,.035,c,24);gl(p,24,c*.29);
}

