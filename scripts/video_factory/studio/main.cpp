#include "engine.h"
#if SECTION==1
#include "s1.cpp"
#elif SECTION==2
#include "s2.cpp"
#elif SECTION==3
#include "s3.cpp"
#elif SECTION==4
#include "s4.cpp"
#else
#include "s5.cpp"
#endif
int main(int argc,char**argv){
 int shot=atoi(argv[1]);C tints[]={sky,amber,violet,sage,pink,aqua,ice};
 C tone=tints[(shot*13+SECTION*19)%7];
 for(int i=0;i<N;i++){F x=(i%W-252)/539.f,y=(i/W-312)/699.f;
 F f=1/(.47+sq(x)+sq(y));
 grain[i]=204+51*clamp1(1.f-.42f*sq((i%W-360)/360.f)-.79f*sq((i/W-585)/590.f));
 bg[i]=px(black*.73+tone*(.128*f)+white*(.017*rand1(i)));}
 bool still=argc>2;
 for(int k=0;k<(still?1:180);k++){
 T=(still?atoi(argv[2]):k)/179.f;
 memcpy(pix,bg,sizeof(bg));fill_n(depth,N,-999.f);lights.clear();
 scene(shot);
 for(auto &a:lights)lamp(a.v,a.r,a.c);
 for(int i=0;i<N;i++){
 auto& p=pix[i];int g=grain[i];p.r=(p.r*g)>>8;p.g=(p.g*g)>>8;p.b=(p.b*g)>>8;
 }
 fwrite(pix,3,N,stdout);}
}
