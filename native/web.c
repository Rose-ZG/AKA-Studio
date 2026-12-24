// Compile with Zig 0.13 as shown in the README. Same mesh as the desktop.
#include "rover.c"
#define LIMIT 1200
static uint32_t rgba[LIMIT*LIMIT];
static uint8_t hits[LIMIT*LIMIT];
static float depths[LIMIT*LIMIT];

uint32_t *render(int size,float yaw,float pitch,float t,float spread,float grip){
    if (size<1 || size>LIMIT) return 0;
    draw_rover(size,size,rgba,hits,depths,yaw,pitch,1.04f,t,spread,-1,grip);
    for (int i=0;i<size*size;i++){
        uint32_t c=rgba[i];
        rgba[i]=(c&0xff00ff00u) | ((c&255)<<16) | ((c>>16)&255);
    }
    return rgba;
}
