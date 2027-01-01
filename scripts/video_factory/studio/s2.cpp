void s2_tpu_vs_gpu(){
 cam(-.38+.76*T,.54-.12*T,86+14*T,{0,0,.25f},22);
 floor29(-1.25,steel*.32,1.7);
 // Left pedestal: Google custom TPU systolic pod chiplet (aqua/sky)
 box({-1.95,0,-1.22},2.3,2.3,.42,chip*1.25);
 die({-1.95,0,-.78},1.72,aqua,21);
 ring({-1.95,0,-.68},1.18,1.02,.08,sky,48);
 // Right pedestal: Green giant flagship Rubin GPU module (sage/gold)
 box({1.95,0,-1.22},2.3,2.3,.42,chip*1.25);
 die({1.95,0,-.78},1.78,sage,42);
 for(int k=0;k<8;k++){
  F a=tau*k/8+T*.5f;
  box(V{1.95f,0,-.72f}+pol(1.06f,a),.28,.22,.16,gold);
 }
 // Optical duel beams meeting in the center
 F p=.5f+.5f*sin(T*tau*2);
 rod({-1.05,0,-.45},{0,0,.35f+.2f*p},.11,aqua);
 rod({1.05,0,-.45},{0,0,.35f+.2f*p},.11,sage);
 ring({0,0,.35f+.2f*p},.52,.36,.12,gold,36);
 gl({-1.95,0,-.35},115,aqua*.36);
 gl({1.95,0,-.35},115,sage*.36);
 gl({0,0,.45},125,gold*(.32+.18*p));
}
void s2_systolic_vs_simd(){
 cam(.34-.68*T,.58-.11*T,84+13*T,{0,0,.35f},22);
 floor29(-1.25,ink*.9,1.7);
 // Left: clean deterministic 4x4 systolic matrix array
 for(int r=0;r<4;r++)for(int c=0;c<4;c++){
  F w=wave(T*3-(r+c)*.18f);
  V pos{-2.55f+c*.52f,-.82f+r*.52f,-1.15f};
  box(pos,.42,.42,.35+.55f*w,mix(teal,aqua,w));
 }
 gl({-1.75,0,-.35},120,aqua*.38);
 // Right: complex general-purpose scheduler + diverse blocks
 box({1.75,0,-1.18},2.35,2.35,.28,chip*1.3);
 box({1.75,.65,-.88},2.05,.72,.52,amber*.85);
 for(int i=0;i<6;i++){
  V pos{1.05f+(i%3)*.7f,-.75f+(i/3)*.68f,-.88f};
  box(pos,.52,.48,.38+.25f*wave(T*2+i),i%2?violet:gold);
 }
 gl({1.75,.45,-.25},115,amber*.34);
}
void s2_broadcom_oracle_racks(){
 cam(-.46+.82*T,.48+.12*T,84+14*T,{0,0,.75f},23);
 floor29(-1.25,teal*.28,1.8);
 for(int r=-2;r<=2;r++){
  V base{r*1.18f,.45f,-1.22f};
  F h=2.55*ease(T*1.6-.08*(r+2));
  box(base,.88,1.15,h+.25f,chip*1.3);
  for(int s=0;s<5;s++){
   F zz=-.95f+s*.52f;
   if(zz<h-.95f)slab(base+V{0,-.58f,zz+1.2f},.72,.06,s%2?aqua:gold);
  }
 }
 // $15.7B credit bridge coins feeding racks
 for(int k=0;k<3;k++){
  F u=frac(T*1.5+k*.33f);
  V cp=mix(V{-2.4f,-1.55f,-.85f},V{2.4f,-.45f,.65f},u);
  coin(cp,.44,gold,1);
  gl(cp+Z*.2f,72,amber*.32);
 }
 gl({0,.45,1.15},140,aqua*.32);
}
void s2_hbm8_interposer(){
 cam(-.32+.74*T,.62-.14*T,88+14*T,{0,0,.15f},22);
 floor29(-1.3,steel*.3,1.65);
 F lift=.55*(1-ease(T*1.5));
 box({0,0,-1.22},4.8,4.8,.22,teal*.75);
 slab({0,0,-.98f},4.35,4.35,gold*.52);
 die({0,0,-.92f+lift*.5f},2.05,aqua,77);
 for(int k=0;k<8;k++){
  F ang=tau*k/8;
  V hp=pol(1.78f,ang,-0.88f+lift);
  for(int l=0;l<4;l++){
   box(hp+Z*(l*.16f),.66,.54,.13,mix(chip*1.4,sky,.35f+.15f*l));
  }
  rod({0,0,-.82f},{hp.x,hp.y,-.82f},.07,gold);
  gl(hp+Z*.65f,62,sky*(.28+.18*wave(T*2.5+k*.2)));
 }
 gl({0,0,-.15},135,aqua*.36);
}
void s2_tco_scale(){
 cam(-.44+.68*T,.44+.11*T,82+10*T,{0,0,1.65f},24);
 floor29(-1.0,steel*.3,2.0);
 ring({0,0,-.98},1.75,0,.32,chip);
 box({0,0,-.66},.42,.42,3.65,alloy);
 F tilt=-.28*ease(T*1.45-.08)+.03*sin(T*5);
 V piv{0,0,3.05f},arm=X*cos(tilt)-Z*sin(tilt),up=Z*cos(tilt)+X*sin(tilt);
 beam(piv,arm*7.4,Y*.4,up*.24,gold);
 V L0=piv-arm*3.0-Z*2.05,R0=piv+arm*3.0-Z*2.05;
 for(int k=0;k<3;k++){
  rod(piv-arm*3.0,L0+pol(1.3,tau*k/3),.04,steel);
  rod(piv+arm*3.0,R0+pol(1.3,tau*k/3),.04,steel);
 }
 ring(L0,1.48,0,.14,aqua);
 die(L0+Z*.18f,1.35,aqua,15);
 coin(L0+Z*.36f,.42,mint,0);
 ring(R0,1.48,0,.14,red);
 for(int h=0;h<5;h++)coin(R0+Z*(.16f+h*.22f),.58,amber,1);
 gl(L0+Z*.65f,115,aqua*.36);gl(R0+Z*.85f,120,red*.35);
}
void s2_cuda_gears(){
 cam(-.58+.52*T,.38+.16*T,84+12*T,{-.15f,0,.75f},24);
 floor29(-1.45,teal*.42,1.85);
 // High-contrast asymmetric architectural backdrop panels (upper-left bright wall + lower-right bright podium)
 box({-2.05,1.55,-.25},2.65,.32,3.35,sky*.78);
 box({-2.05,1.35,.85},2.15,.12,1.65,cream*.68);
 box({1.95,.95,-1.38},2.45,1.85,1.05,amber*.72);
 slab({1.95,.95,-.31},2.15,1.55,gold*.82);
 // Diagonal 3-stage meshing operator gears from upper-left down to lower-right
 V c1{-1.65,-.25,1.65},c2{-.05,-.18,.45},c3{1.62,.05,-.62};
 ring(c1,1.25,.68,.34,sage*1.15,32);
 ring(c2,1.12,.58,.34,gold,28);
 ring(c3,1.28,.72,.34,aqua,32);
 for(int k=0;k<8;k++){
  F a1=T*tau*.85+tau*k/8,a2=-T*tau*1.05+tau*k/8;
  box(c1+pol(1.36,a1,0),.28,.28,.36,mint);
  box(c2+pol(1.22,a2,0),.26,.26,.36,amber);
  box(c3+pol(1.38,a1,0),.28,.28,.36,sky);
 }
 rod(c1+Z*.36f,c2+Z*.36f,.11,cream);
 rod(c2+Z*.36f,c3+Z*.36f,.11,gold);
 gl({-1.95,.6,2.15},145,sky*.48);
 gl({1.85,.3,-.25},135,amber*.45);
}
void s2_dual_track_split(){
 cam(-.42+.78*T,.54-.12*T,84+13*T,{0,0,.55f},22);
 floor29(-1.25,teal*.3,1.75);
 box({0,-2.1,-1.18},1.8,1.2,1.15,chip*1.3);
 // Upper high-peak training track (sage/gold)
 rod({-.35,-1.5,-.45},{-1.95,1.85,.95},.16,gold);
 box({-1.95,1.95,-.95},1.75,1.55,2.15,chip*1.3);
 die({-1.95,1.95,1.22},1.35,sage,31);
 // Wide custom ASIC inference highway (aqua/sky)
 rod({.35,-1.5,-.45},{1.95,1.85,.25},.22,aqua);
 for(int k=0;k<4;k++){
  V p{1.25f+(k%2)*1.25f,1.15f+(k/2)*1.25f,-1.15f};
  box(p,1.02,1.02,1.25,chip*1.25);
  die(p+Z*1.27f,.84,aqua,k*11);
 }
 F u=frac(T*2.2);
 gl(mix(V{-.35f,-1.5f,-.45f},V{-1.95f,1.85f,.95f},u),85,gold*.42);
 gl(mix(V{.35f,-1.5f,-.45f},V{1.95f,1.85f,.25f},u),95,aqua*.45);
}
void s2_2027_landscape(){
 cam(-.36+.72*T,.52-.11*T,84+14*T,{0,0,.65f},22);
 floor29(-1.25,steel*.32,1.75);
 // Center training tower (old Huang Rubin stronghold)
 box({0,0,-1.2},1.65,1.65,2.65,chip*1.35);
 die({0,0,1.47},1.42,sage,99);
 gl({0,0,1.65},145,sage*.38);
 // Surrounding cloud custom ASIC inference ring + small players outer nodes
 for(int k=0;k<6;k++){
  F a=tau*k/6+.22*T;
  V p=pol(2.55f,a,-1.2f);
  F h=1.45+.35*wave(T*2+k);
  box(p,1.08,1.08,h,chip*1.25);
  die(p+Z*(h+.02f),.88,k%2?aqua:gold,k*17);
  rod(p+Z*.75f,{0,0,.95f},.09,k%2?aqua:gold);
 }
 gl({0,2.2,1.0},115,aqua*.34);
}
void scene(int shot){
 switch(shot){
  case 1:s2_tpu_vs_gpu();break;case 2:s2_systolic_vs_simd();break;case 3:s2_broadcom_oracle_racks();break;case 4:s2_hbm8_interposer();break;
  case 5:s2_tco_scale();break;case 6:s2_cuda_gears();break;case 7:s2_dual_track_split();break;default:s2_2027_landscape();break;
 }
}
