// Offline orthographic assembly viewer. Model coordinates are estimates from
// the AKA-00 photos, not manufacturing measurements. No device I/O.
#include <stdint.h>
#ifdef __wasm__
#define __declspec(x)
#define fminf __builtin_fminf
#define fmaxf __builtin_fmaxf
#define sqrtf __builtin_sqrtf
#define fabsf __builtin_fabsf
#define floorf __builtin_floorf
#define ceilf __builtin_ceilf
#define memset __builtin_memset
#define memcpy __builtin_memcpy
extern float sinf(float);
extern float cosf(float);
#else
#include <math.h>
#include <string.h>
#endif
typedef struct {float x,y,z;} V;
#define P(x,y,z) ((V){x,y,z})
#define X P(1,0,0)
#define Y P(0,1,0)
#define Z P(0,0,1)
#define PI 3.14159265f
static V add(V a,V b){return P(a.x+b.x,a.y+b.y,a.z+b.z);}
static V mul(V a,float s){return P(a.x*s,a.y*s,a.z*s);}
static V sub(V a,V b){return add(a,mul(b,-1));}
static float dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;}
static V cross(V a,V b){return P(a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x);}
static V unit(V a){return mul(a,1/sqrtf(dot(a,a)+1e-12f));}
static V mix(V a,V b,float t){return add(a,mul(sub(b,a),t));}
typedef struct {
 int w,h,id,sel; uint32_t *image; uint8_t *hit; float *depth;
 V right,up,view,center;float scale;
} Scene;
static V project(Scene *s,V a){
 a=sub(a,s->center);
 return P(s->w*.5f+dot(a,s->right)*s->scale,s->h*.5f-dot(a,s->up)*s->scale,dot(a,s->view));
}
static int sat(float a){return a>255?255:(a<0?0:(int)a);}
static uint32_t shade(Scene *s,int color,V n){
 n=unit(n); if(dot(n,s->view)<0)n=mul(n,-1);
 V light=unit(add(add(mul(s->right,-.64f),mul(s->up,.85f)),mul(s->view,.43f)));
 float glint=fmaxf(0,dot(n,unit(add(light,s->view))));
 float rim=1-fabsf(dot(n,s->view));
 float glossy=glint*glint;glossy*=glossy;glossy*=glossy;glossy*=glossy;
 float k=.48f+.67f*fmaxf(dot(light,n),0)+.18f*n.z;
 float spec=glossy*65+rim*rim*30;
 float h=s->id==s->sel?1:0;
 return 0xff000000u|(sat((color>>16)*k+spec*.87f)<<16)|
 (sat(((color>>8)&255)*k+spec+h*65)<<8)|sat((color&255)*k+1.12f*spec+h*63);
}
static void tri(Scene*s,V a,V b,V c,uint32_t rgb){
 int x0=fmaxf(0,floorf(fminf(a.x,fminf(b.x,c.x)))),x1=fminf(s->w-1,ceilf(fmaxf(a.x,fmaxf(b.x,c.x))));
 int y0=fmaxf(0,floorf(fminf(a.y,fminf(b.y,c.y)))),y1=fminf(s->h-1,ceilf(fmaxf(a.y,fmaxf(b.y,c.y))));
 V u=sub(b,a),v=sub(c,a);float det=u.x*v.y-u.y*v.x;
 if(fabsf(det)<.0001f)return;
 float dx=v.y/det,dy=-v.x/det,ex=-u.y/det,ey=u.x/det;
 for(int y=y0;y<=y1;y++){
  float p=(x0-a.x)*dx+(y-a.y)*dy,q=(x0-a.x)*ex+(y-a.y)*ey;
  for(int x=x0;x<=x1;x++,p+=dx,q+=ex){
   if(p<-.0001f||q<-.0001f||p+q>1.0001f)continue;
   float d=a.z+p*u.z+q*v.z;int i=y*s->w+x;
   if(d>s->depth[i]){s->depth[i]=d;s->image[i]=rgb;s->hit[i]=s->id+1;}
  }
 }
}
static void face(Scene*s,V a,V b,V c,V d,int col){
 uint32_t rgb=shade(s,col,cross(sub(b,a),sub(c,a)));
 a=project(s,a);b=project(s,b);c=project(s,c);d=project(s,d);
 tri(s,a,b,c,rgb);tri(s,a,c,d,rgb);
}
// Sweep a section along an arbitrary mechanical axis.
static void lathe(Scene*s,V a,V b,float r,float t,int col,int n){
 V w=unit(sub(b,a)),u=unit(cross(w,fabsf(w.z)<.9f?Z:Y)),v=cross(w,u);
 V p=add(a,mul(u,r)),q=add(b,mul(u,t));
 for(int i=1;i<=n;i++){
  float f=2*PI*i/n; V l=add(mul(u,cosf(f)),mul(v,sinf(f)));
  V m=add(a,mul(l,r)),k=add(b,mul(l,t));
  face(s,p,m,k,q,col);
  tri(s,project(s,a),project(s,p),project(s,m),shade(s,col,w));
  tri(s,project(s,b),project(s,q),project(s,k),shade(s,col,w));
  p=m;q=k;
 }
}
#define tube(a,b,r,c) lathe(s,a,b,r,r,c,16)
#define STEEL 0xa8b1ba
#define ALLOY 0x59616d
#define BLACK 0x171a22
#define ABS 0x343942
#define LIME 0xa2d61c
#define GOLD 0xb38844
static void plate(Scene*s,V pos,V u,V v,float w,float h,float d,float r,int col){
 V z=cross(u,v),p[16],q[16],b[16];float bevel=fminf(.8f,fminf(d*.23f,r*.5f));
 for(int i=0;i<16;i++){
  int k=i/4;float a=(k+i%4/3.f)*PI*.5f;
  V radial=add(mul(u,cosf(a)),mul(v,sinf(a)));
  V center=add(pos,add(mul(u,(k==0||k==3?1:-1)*(w*.5f-r)),mul(v,(k<2?1:-1)*(h*.5f-r))));
  p[i]=add(add(center,mul(radial,r)),mul(z,-d*.5f));
  q[i]=add(p[i],mul(z,d-bevel));
  b[i]=add(q[i],mul(sub(z,radial),bevel));
 }
 for(int i=0;i<16;i++){
  int j=(i+1)%16;
  face(s,p[i],p[j],q[j],q[i],col);face(s,q[i],q[j],b[j],b[i],col);
  if(i>0&&i<15){face(s,b[0],b[i],b[j],b[0],col);face(s,p[0],p[i],p[j],p[0],col);}
 }
}
#define deck(a,w,h,d,r,c) plate(s,a,X,Y,w,h,d,r,c)
static void screw(Scene*s,V p,V axis,float r){
 V q=add(p,mul(axis,r*.45f));
 lathe(s,p,q,r,r*.83f,STEEL,12);lathe(s,q,add(q,mul(axis,.15f)),r*.46f,r*.46f,BLACK,6);
}
static void wire(Scene*s,V a,V b,V c,V d,float r,int col){
 V prev=a;
 for(int i=1;i<=16;i++){
  float t=i/16.f;V pt=mix(mix(mix(a,b,t),mix(b,c,t),t),mix(mix(b,c,t),mix(c,d,t),t),t);
  lathe(s,prev,pt,r,r,col,7);prev=pt;
 }
}
static void mecanum(Scene*s,int i,int j,float e){
 V center=P(i*71,j*(81+e*18),32),axis=mul(Y,j);
 tube(add(center,mul(axis,-22)),add(center,mul(axis,12)),15,BLACK);
 for(int k=0;k<8;k++){
  float a=k*PI/4;
  V radial=P(cosf(a),0,sinf(a)),tan=P(-sinf(a),0,cosf(a));
  V spoke=add(center,mul(radial,16));
  V pin=add(center,mul(radial,24)),dir=unit(add(axis,mul(tan,i*.83f)));
  for(int h=-1;h<=1;h+=2){
   V mid=add(add(spoke,mul(axis,12*h)),mul(tan,h*i*6));
   V end=add(pin,mul(dir,h*16));
   plate(s,mid,unit(sub(end,add(center,mul(axis,h*12)))),axis,23,4.5,5,1.5,LIME);
   tube(add(end,mul(axis,-2)),add(end,mul(axis,2)),3.1,LIME);
   screw(s,add(end,mul(axis,2)),axis,1.45f);
  }
  tube(add(pin,mul(dir,-16)),add(pin,mul(dir,16)),2,ALLOY);
  for(int n=-3;n<3;n++)
   lathe(s,add(pin,mul(dir,n*4.65f)),add(pin,mul(dir,(n+1)*4.65f)),
      8-.4f*n*n,8-.4f*(n+1)*(n+1),0x181c20,12);
 }
 V h=add(center,mul(axis,14));
 tube(add(center,mul(axis,10)),h,13,LIME);
 tube(h,add(h,mul(axis,1)),9,0x658818);
 tube(add(h,mul(axis,1)),add(h,mul(axis,3)),6,LIME);
 screw(s,add(h,mul(axis,3)),axis,4);
 for(int k=0;k<6;k++){
  float a=k*PI/3;V p=add(h,P(10*cosf(a),0,10*sinf(a)));
  tube(p,add(p,axis),1.5f,BLACK);
 }
}
static void pcb(Scene*s,V p,float w,float h,int color){
 deck(p,w,h,2,2,color);
 for(int i=-1;i<=1;i+=2)for(int j=-1;j<=1;j+=2)
  screw(s,add(p,P(i*(w/2-4),j*(h/2-4),1)),Z,2.5);
 deck(add(p,P(-5,0,2)),17,15,2,1,BLACK);
 for(int k=0;k<9;k++){
  for(int i=-1;i<=1;i+=2)deck(add(p,P(k*1.6f-11,i*8,1.5)),.7,2,1,.2,STEEL);
  V r=add(p,P(k*2-9,-h/2+3,2));
  deck(r,1.9,4,2,.2,BLACK);tube(r,add(r,P(0,0,4)),.38f,GOLD);
 }
 deck(add(p,P(w/2-6,0,4)),9,21,7,1,0xe8e4ce);
 for(int k=-2;k<=2;k++)deck(add(p,P(w/2-6,3.6*k,8)),5,2,1,.4,BLACK);
}
static void chassis(Scene*s,float e){
 s->id=1;
 deck(P(0,0,43),211,119,5,8,0x252933);
 for(int i=-1;i<=1;i+=2)for(int j=-1;j<=1;j+=2){
  mecanum(s,i,j,e);
  V mount=P(i*71,j*54,32);
  tube(add(mount,P(0,-j*29,0)),mount,11,ALLOY);
  deck(mount,28,21,19,3,BLACK);
  V st=P(i*96,j*51,45);
  lathe(s,st,add(st,P(0,0,35)),3,3,GOLD,6);
  screw(s,add(st,P(0,0,38+e*48)),Z,3);
 }
 s->id=2;
 deck(P(0,0,25),108,53,29,4,BLACK);deck(P(0,0,11),39,54,3,1,ABS);
 pcb(s,P(-62,24,50+e*12),67,43,0x184737);
 for(int i=0;i<3;i++){
  V p=P(-83+i*12,36,50+e*12);tube(p,add(p,P(0,0,14)),5,BLACK);tube(add(p,P(0,0,14)),add(p,P(0,0,15)),4,STEEL);
 }
 s->id=0;pcb(s,P(12,-15,52+e*20),72,62,0x16262e);
 deck(P(-8,-2,57+e*20),21,26,5,2,STEEL);
 deck(P(25,-39,58+e*20),15,12,10,1,0x167498);
 s->id=1;pcb(s,P(75,0,51+e*17),46,83,0x272830);
 deck(P(76,-22,56+e*17),24,26,2,2,0xb2262f);
 s->id=6;pcb(s,P(-68,-25,56+e*30),50,36,0x243138);
 for(int k=0;k<4;k++)wire(s,P(-43,-30+k*2,57+e*30),P(-29,-62,61+e*30),P(-18,-50,66+e*30),P(-3,-17,60+e*20),.9,0xd4d6cb);
 s->id=1;deck(P(0,0,80+e*48),218,121,5,8,0x262a30);
 s->id=7;
 V eye=P(106,0,62+e*34);
 plate(s,eye,Y,Z,39,33,19,4,ABS);
 tube(add(eye,P(9,0,0)),add(eye,P(14,0,0)),12,BLACK);
 for(int i=0;i<3;i++)tube(add(eye,P(14+i,0,0)),add(eye,P(15+i,0,0)),11-i,i%2?ALLOY:BLACK);
 tube(add(eye,P(17,0,0)),add(eye,P(18,0,0)),7,0x0d2841);
 tube(add(eye,P(18,-2,3)),add(eye,P(18.2,-2,3)),1.8,0x80e4ee);
 wire(s,P(-70,12,55),P(-130,0,112),P(-71,-59,82),P(95,0,62+34*e),2.1,BLACK);
}
static void servo(Scene*s,V p,V dir,float half){
 V normal=cross(dir,Y);
 plate(s,add(p,mul(dir,-12)),dir,normal,44,24,half*2,4,BLACK);
 for(int i=-1;i<=1;i+=2){
  V a=add(p,P(0,i*half,0));
  plate(s,add(a,mul(dir,-12)),dir,normal,42,23,2,3,ABS);
  tube(a,add(a,P(0,i*5,0)),10,ALLOY);
  for(int j=-1;j<=1;j+=2)screw(s,add(a,add(mul(dir,-28),add(mul(normal,7*j),P(0,i,0)))),P(0,i,0),1.6);
 }
 plate(s,add(add(p,mul(dir,-12)),mul(normal,12.2f)),dir,Y,25,half*1.5,1,1,0x184932);
 for(int k=-1;k<=1;k++)plate(s,add(add(p,mul(dir,-12+k*4)),mul(normal,13)),dir,Y,1.2,half,1,.3,STEEL);
}
static void linkarm(Scene*s,V a,V b,float width){
 V d=sub(b,a),u=unit(d),n=cross(Y,u);
 for(int k=-1;k<=1;k+=2){
  V shift=P(0,k*width,0),mid=add(mix(a,b,.5f),shift);
  plate(s,mid,u,n,sqrtf(dot(d,d))+23,24,6,10,0x303540);
  plate(s,add(mid,P(0,k*3,0)),u,n,sqrtf(dot(d,d))-31,14,1,5,0x1d222b);
  for(int i=0;i<2;i++){
   V end=add(i?a:b,shift);
   for(int l=0;l<4;l++){
    float t=l*PI/2;
    screw(s,add(end,P(cosf(t)*7,3*k,sinf(t)*7)),P(0,k,0),2.05);
   }
   screw(s,add(end,P(0,3*k,0)),P(0,k,0),2.8);
  }
 }
 plate(s,mix(a,b,.5),u,n,14,22,width*2,2,ABS);
 for(int k=0;k<3;k++){
  V off=add(mul(n,13+k*1.8f),P(0,-6,0));
  wire(s,add(a,off),add(mix(a,b,.28f),mul(off,2.7)),add(mix(a,b,.73f),mul(off,.75)),add(b,off),.95f,k==1?0xb73c3a:(k==2?0xd6cfbf:BLACK));
 }
}
// Continuous beveled jaw profile swept around each hinge. Local geometry
// stays rigid throughout the grip cycle, only its hinge rotation changes.
static void finger(Scene*s,V pivot,V v,V n,int j,float grip){
 float angle=(.18f-.38f*grip)*j;
 V along=add(mul(v,cosf(angle)),mul(Y,sinf(angle)));
 V out=mul(add(mul(Y,cosf(angle)),mul(v,-sinf(angle))),j);
 V last[8],ring[8];
 for(int i=0;i<=32;i++){
  float f=i/32.f;
  V p=add(add(pivot,mul(along,f*69)),mul(out,19*sinf(PI*f*.94f)+2*f));
  float a=6.2f-3.1f*f,b=13.f-4*f;
  float offsets[8][2]={{a-1,b},{-a+1,b},{-a,b-1},{-a,1-b},{1-a,-b},{a-1,-b},{a,1-b},{a,b-1}};
  for(int k=0;k<8;k++)ring[k]=add(p,add(mul(out,offsets[k][0]),mul(n,offsets[k][1])));
  if(i>0)for(int k=0;k<8;k++){
   int m=(k+1)%8;
   face(s,last[k],last[m],ring[m],ring[k],i>=21?(k==2?0x373c40:BLACK):0x414752);
  }
  if(i==32||i==0)for(int k=1;k<7;k++)face(s,ring[0],ring[k],ring[k+1],ring[0],BLACK);
  memcpy(last,ring,sizeof(last));
 }
}
static void ball(Scene*s,V center){
 s->id=8;
 V prev[36],ring[36];
 for(int i=0;i<=20;i++){
  float lat=PI*(i/20.f-.5f);
  for(int j=0;j<36;j++){
   float lng=j*PI/18;
   ring[j]=add(center,mul(P(cosf(lat)*cosf(lng),cosf(lat)*sinf(lng),sinf(lat)),33));
  }
  if(i)for(int j=0;j<36;j++){
   int k=(j+1)%36;
   face(s,prev[j],prev[k],ring[k],ring[j],0xe2ed32);
  }
  memcpy(prev,ring,sizeof(prev));
 }
 V last=center;
 for(int i=0;i<=72;i++){
  float lng=i*PI/36,lat=.81f*sinf(2*lng);
  V p=add(center,mul(P(cosf(lat)*cosf(lng),cosf(lat)*sinf(lng),sinf(lat)),33));
  if(i)lathe(s,last,p,1.2f,1.2f,0xf2f1c1,6);
  last=p;
 }
}
static void arm(Scene*s,float t,float e,float grip){
 s->id=3;
 float z=83+e*91;
 deck(P(9,0,z+4),118,60,8,7,BLACK);
 for(int i=-1;i<=1;i+=2)for(int j=-1;j<=1;j+=2){
  screw(s,P(9+i*51,j*24,z+8),Z,2.8);
  for(int k=1;k<=3;k++)deck(P(9+i*11*k,j*22,z+8),7,7,1,2,ABS);
 }
 V a=P(8,0,z+47);
 float fold=fmaxf(0,(t-.45f)/.55f);
 float angle=1.34f-.91f*t-.33f*fold,bend=1.6f-2.22f*t-.25f*fold;
 V u=P(cosf(angle),0,sinf(angle)),v=P(cosf(bend),0,sinf(bend)),n=cross(v,Y);
 V b=add(a,mul(u,130)),c=add(b,mul(v,87));
 deck(P(8,0,z+11),35,43,7,3,ABS);
 for(int k=0;k<3;k++)
  wire(s,P(-44,-10+k*2,z+5),P(-62,-54,132+e*91),P(-15,-52,z+13),P(1,-12+k*2,z+20),
       1.2f,k==0?0xd43c36:k==1?0xebe8d7:BLACK);
 servo(s,a,Z,17);linkarm(s,a,b,23);
 s->id=4;servo(s,b,u,16);linkarm(s,b,c,20);
 s->id=5;servo(s,c,v,15);
 plate(s,add(c,mul(v,10)),v,Y,14,70,26,3,ABS);
 for(int j=-1;j<=1;j+=2){
  V pivot=add(add(c,mul(v,12)),P(0,26*j,0));
  tube(add(pivot,mul(n,-15)),add(pivot,mul(n,15)),9,BLACK);
  screw(s,add(pivot,mul(n,15)),n,4);
  screw(s,add(pivot,mul(n,-15)),mul(n,-1),4);
  finger(s,pivot,v,n,j,fmaxf(0,grip));
 }
 if(grip>=0)ball(s,grip>=.999f?add(c,mul(v,57)):P(230,0,33));
}
__declspec(dllexport) void draw_rover(int w,int h,uint32_t*image,uint8_t*hit,float*depth,float yaw,float pitch,float zoom,float t,float e,int sel,float grip){
 if(w<1||h<1||w>4096||h>4096)return;
 Scene state={w,h,0,sel,image,hit,depth};Scene*s=&state;
 memset(image,0,w*h*4);memset(hit,0,w*h);
 for(int i=0;i<w*h;i++)depth[i]=-9999;
 s->view=P(cosf(yaw)*cosf(pitch),sinf(yaw)*cosf(pitch),sinf(pitch));
 s->right=P(-sinf(yaw),cosf(yaw),0);s->up=cross(s->view,s->right);
 s->center=P(t*87,0,190-83*t+e*42);
 s->scale=zoom*fminf(h/(485-125*t+e*110),w/(345+183*t+e*48));
 if(grip>=0){
  s->center=P(83,0,165);
  s->scale=zoom*fminf(h/467.f,w/515.f);
 }
 chassis(s,e);arm(s,t,e,grip);
 // Local contact occlusion in the depth buffer.
 int d=(int)fmaxf(1,s->scale*3);
 for(int y=d;y<h-d;y++)for(int x=d;x<w-d;x++){
  int i=y*w+x;if(!hit[i])continue;
  float z=depth[i]+4;int count=(depth[i-d]>z)+(depth[i+d]>z)+(depth[i-w*d]>z)+(depth[i+w*d]>z);
  if(count){
   unsigned c=image[i],m=256-22*count;
   image[i]=0xff000000|((((c&0xff00ff)*m)>>8)&0xff00ff)|((((c&0xff00)*m)>>8)&0xff00);
  }
 }
}
