void s1_busbar_sled(){
 cam(-.42+.76*T,.58-.14*T,88+14*T,{0,.1f,.35f},22);
 floor29(-1.35,steel*.32,1.6);
 box({0,0,-1.3},5.6,6.2,.32,chip);
 for(int i=0;i<8;i++){
  F x=-1.95+(i%4)*1.3,y=-1.2+(i/4)*2.1;
  die({x,y,-.96},1.08,aqua,i*13+3);
  box({x,y,-.82},.92,.92,.24,teal*.85);
 }
 for(int b=-1;b<=1;b+=2){
  F ins=1.4*(1-ease(T*1.6-.1));
  V p{b*2.35f,-ins,-.75f};
  box(p,.36,5.4,.44,gold*1.08);
  rect(p+Z*.445f,.32,5.2,.04,amber);
  for(int k=0;k<4;k++){
   F yy=-1.8+k*1.2;
   rod({p.x,yy,-.45f},{b*1.3f,yy,-.65f},.14,amber);
   gl({p.x,yy,-.25f},65,amber*(.32+.22*wave(T*3+k*.25)));
  }
 }
 gl({0,0,.2},135,aqua*.28);
}
void s1_tariff_steps(){
 cam(.36-.72*T,.52+.12*T,84+12*T,{0,0,.95f},23);
 floor29(-1.2,teal*.28,1.8);
 F h1=1.35*ease(T*1.8),h2=2.75*ease(T*1.6-.22),h3=3.85*ease(T*1.4-.38);
 box({-2.1,0,-1.18},1.65,2.6,h1,amber*.85);
 box({0,0,-1.18},1.65,2.6,h2,mix(amber,red,.55));
 box({2.1,0,-1.18},1.65,2.6,h3,red*.88);
 coin({-2.1,0,-1.15+h1},.55,gold,0);
 coin({0,0,-1.15+h2},.62,amber,1);
 coin({2.1,0,-1.15+h3},.68,red,1);
 gl({0,0,h2-.6f},120,amber*.35);
 gl({2.1,0,h3-.5f},130,red*.35);
}
void s1_transformer_coils(){
 cam(-.28+.68*T,.48+.15*sin(T*pi),86+15*T,{0,0,.85f},22);
 floor29(-1.25,steel*.34,1.7);
 box({0,0,-1.22},5.8,3.6,.34,alloy*.7);
 for(int c=-1;c<=1;c++){
  V base{c*1.75f,0,-.86f};
  for(int l=0;l<7;l++){
   F pulse=.5+.5*sin(T*tau*2-l*.45+c);
   C col=mix(gold,red,pulse*.55);
   ring(base+Z*(l*.36f),.74,.46,.28,col,48);
  }
  gl(base+Z*1.4f,88,amber*(.34+.18*wave(T*2+c*.3)));
 }
 box({0,0,1.72},5.4,1.5,.28,chip*1.3);
 for(int k=-2;k<=2;k++)rod({k*1.0f,0,2.0f},{k*1.0f,0,3.1f},.14,gold);
}
void s1_48v_vs_800v(){
 cam(.18-.58*T,.56-.12*T,85+13*T,{0,0,.65f},22);
 floor29(-1.2,ink*.88,1.7);
 // Left: heavy 48V thick copper stack
 for(int i=0;i<4;i++){
  box({-1.85,(i-1.5f)*.55f,-1.12},1.45,.38,2.95,mix(gold,red,.35));
 }
 gl({-1.85,0,.8},125,red*.36);
 // Right: sleek 800V slim HVDC busbar with fast cyan pulses
 F grow=ease(T*1.5);
 for(int i=0;i<2;i++){
  box({1.85,(i-.5f)*.48f,-1.12},.46,.18,2.95*grow+.2f,gold*1.15);
  F p=frac(T*2.5+i*.4);
  gl({1.85,(i-.5f)*.48f,-1.0f+2.8f*p},75,aqua*.48);
 }
 rod({-.55,0,.45},{.85,0,.45},.11,aqua);
}
void s1_copper_tree(){
 cam(-.52+.84*T,.52+.12*T,84+12*T,{0,0,.75f},23);
 floor29(-1.3,teal*.3,1.8);
 box({0,0,-1.26},1.8,1.8,1.45,amber*.92);
 gl({0,0,-.2},120,amber*.35);
 for(int k=0;k<6;k++){
  F a=tau*k/6+.25*T;
  V tip=pol(3.05,a,.95+.35*sin(T*3+k));
  rod({0,0,.22},tip,.13,gold);
  box(tip-Z*.32f,.92,.92,.64,chip*1.3);
  die(tip+Z*.33f,.76,k%2?aqua:sky,k*7);
  F u=frac(T*2.2+k*.17);
  gl(mix(V{0,0,.22f},tip,u),55,gold*.42);
 }
}
void s1_inventory_scale(){
 cam(-.46+.68*T,.44+.11*T,82+10*T,{0,0,1.65f},24);
 floor29(-1.0,steel*.3,2.0);
 ring({0,0,-.98},1.75,0,.32,chip);
 box({0,0,-.66},.42,.42,3.65,alloy);
 F tilt=.29*ease(T*1.45-.08)+.04*sin(T*5);
 V piv{0,0,3.05f},arm=X*cos(tilt)-Z*sin(tilt),up=Z*cos(tilt)+X*sin(tilt);
 beam(piv,arm*7.4,Y*.4,up*.24,gold);
 V L0=piv-arm*3.0-Z*2.05,R0=piv+arm*3.0-Z*2.05;
 for(int k=0;k<3;k++){
  rod(piv-arm*3.0,L0+pol(1.3,tau*k/3),.04,steel);
  rod(piv+arm*3.0,R0+pol(1.3,tau*k/3),.04,steel);
 }
 ring(L0,1.48,0,.14,amber);
 for(int h=0;h<5;h++)box(L0+Z*(.16f+h*.26f),1.65,1.15,.22,gold*(.88+.04*h));
 ring(R0,1.48,0,.14,teal);
 box(R0+Z*.18f,1.25,1.25,.85,chip*1.3);
 die(R0+Z*1.04f,1.05,aqua,9);
 gl(L0+Z*.9f,120,amber*.38);gl(R0+Z*.7f,95,aqua*.32);
}
void s1_cost_gears(){
 cam(.32-.66*T,.64-.16*T,86+12*T,{0,0,.35f},22);
 floor29(-1.35,ink*.9,1.7);
 V c1{-1.55,-.25,-.45},c2{1.45,.35,-.25};
 ring(c1,1.65,.95,.36,amber,36);
 ring(c2,1.35,.75,.36,sky,32);
 for(int k=0;k<10;k++){
  F a1=T*tau*.8+tau*k/10;
  box(c1+pol(1.78,a1,0),.34,.34,.38,gold);
 }
 for(int k=0;k<8;k++){
  F a2=-T*tau*1.0+tau*k/8;
  box(c2+pol(1.48,a2,0),.32,.32,.38,aqua);
 }
 gl(c1+Z*.4f,115,amber*.34);gl(c2+Z*.4f,115,aqua*.34);
}
void s1_power_overview(){
 cam(-.35+.72*T,.54-.12*T,84+14*T,{0,0,.65f},22);
 floor29(-1.25,teal*.32,1.75);
 for(int r=-1;r<=1;r++){
  for(int c=-1;c<=1;c++){
   V p{c*1.85f,r*1.65f,-1.2f};
   F h=1.35+.55*((r+1)+(c+1))*.35f+.35f*wave(T*2+r+c);
   box(p,1.18,1.08,h,chip*1.25);
   rect(p+Z*(h+.01f),1.04,.94,.04,c==0?gold:aqua);
   if(r==0)rod(p+Z*.55f,{0,0,.85f},.11,gold);
  }
 }
 gl({0,0,1.15},145,gold*.36);
 gl({0,1.65,1.05},115,aqua*.32);
}
void scene(int shot){
 switch(shot){
  case 1:s1_busbar_sled();break;case 2:s1_tariff_steps();break;case 3:s1_transformer_coils();break;case 4:s1_48v_vs_800v();break;
  case 5:s1_copper_tree();break;case 6:s1_inventory_scale();break;case 7:s1_cost_gears();break;default:s1_power_overview();break;
 }
}
