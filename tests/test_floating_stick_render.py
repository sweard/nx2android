"""Exercise production theme drawing and fallback raster for floating sticks."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from porter.upstream import android_profile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc

ROOT = Path(__file__).resolve().parents[1]


class FloatingStickRender(unittest.TestCase):
    def test_theme_decorations_and_fallback_rings_follow_visibility(self):
        cc = shutil.which('cc')
        if not cc:
            self.skipTest('a C compiler is required')
        source = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text()
        enum = csrc.between(source, 'enum { SP_DISC = OV_N', '#define OV_FPS_CHARS')
        raster = csrc.function(source, 'static void ov_raster(')
        theme = csrc.between(source, 'static float ov_band_h(', 'static void ov_theme_menu(')
        code = r'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "overlay_layout.h"
static int layout, zone, editor, active[2], rings[2], draws[OV_N];
static float origin[2][2], last[OV_N][2], knob_x;
int dm_overlay_layout(void) { return layout; }
float dm_overlay_scale(void) { return 1; }
int dm_external_active(void) { return 0; }
int dm_overlay_dpi(void) { return 0; }
int dm_menu_state(void) { return editor ? OVE_ST : -1; }
int dm_overlay_stick_zone(void) { return zone; }
int dm_overlay_off(int l,int i) { return 0; }
int dm_overlay_custom(int l,int i,float*x,float*y,float*s) { *s=1;return 0; }
int dm_overlay_stick_at(int side,float W,float H,float b[4]) {
    if(!active[side])return 0;b[0]=origin[side][0];b[1]=origin[side][1];return 1;
}
void dm_overlay_knob(int side,float*x,float*y) { *x=active[side]?knob_x:0;*y=0; }
int64_t dm_overlay_pressed(int ctl,uint64_t bit) {
    int kind=OV_CTLS[ctl].kind;return kind==OV_STICK_L?active[0]:kind==OV_STICK_R?active[1]:0;
}
''' + enum + r'''
static struct { int lay;float sp[SP_N][4]; } g_ov;
static struct { int ready; } g_tt[2];
static struct { float width,height; } g_sext={1920,1080};
typedef int VkCommandBuffer;
typedef struct { uint8_t *px;uint32_t stride,x,y,w,h; } ov_canvas;
static const uint8_t C_WHITE[4]={255,255,255,255},C_ACCENT[4]={255,60,142,255};
#define PF_CAP 12
static int ov_round(const ov_ctl*c) { return c->w==c->h; }
static void ov_circle(uint8_t*px,uint32_t w,uint32_t h,float x,float y,float r,float ring) {
    for(int i=0;i<OV_N;i++) if(OV_CTLS[i].kind==OV_STICK_L||OV_CTLS[i].kind==OV_STICK_R) {
        float b[4];ov_box(&OV_CTLS[i],w,h,b);
        if(fabsf(x-b[0])<.01f&&fabsf(y-b[1])<.01f&&fabsf(r-b[2])<.01f)rings[OV_CTLS[i].kind==OV_STICK_R]++;
    }
}
static void ov_box_ring(uint8_t*p,uint32_t w,uint32_t h,const ov_ctl*c,const float*b,float r) {}
static void ov_text(uint8_t*p,uint32_t w,uint32_t h,float x,float y,const char*s,int k) {}
static void cv_disc(ov_canvas*c,float x,float y,float r,const uint8_t*k) {}
static void cv_rrect(ov_canvas*c,float x,float y,float a,float b,float r,const uint8_t*k) {}
static void cv_box(ov_canvas*c,const ov_ctl*t,const float*b,float r,const uint8_t*k) {}
static void ov_menu_icon(ov_canvas*c,const ov_ctl*t,const float*b) {}
static void ov_tsp(VkCommandBuffer cb,const ov_theme*t,const ov_tsprite*s,float x,float y,float k,float a) {
    draws[s->ctl]++;last[s->ctl][0]=x;last[s->ctl][1]=y;
    if(s->state==OVT_DECOR && zone && !editor) {
        int side=OV_CTLS[s->ctl].kind==OV_STICK_R;
        assert(x==origin[side][0] && y==origin[side][1]);
    }
}
''' + raster + theme + r'''
int main(void) {
 for(layout=0;layout<2;layout++) {
    g_ov.lay=layout;int stick[2]={-1,-1};
    for(int i=0;i<OV_N;i++)if(OV_CTLS[i].kind==OV_STICK_L||OV_CTLS[i].kind==OV_STICK_R)stick[OV_CTLS[i].kind==OV_STICK_R]=i;
    assert(stick[0]>=0&&stick[1]>=0);
    ov_tsprite sprites[8]={0};
    for(int side=0;side<2;side++)for(int state=0;state<4;state++) { sprites[side*4+state].ctl=stick[side];sprites[side*4+state].state=state; }
    ov_theme t={.layout=layout,.dh=1080,.scale=1,.travel=20,.n=8,.sp=sprites};
    uint8_t*p=calloc(1920*1080,4);assert(p);
    for(int stage=0;stage<5;stage++) {
        zone=stage!=0;editor=stage==4;active[0]=active[1]=stage==2;knob_x=.5f;
        origin[0][0]=100;origin[0][1]=150;origin[1][0]=1400;origin[1][1]=200;
        memset(draws,0,sizeof draws);memset(rings,0,sizeof rings);
        ov_theme_draw(0,&t,.6f);ov_raster(p,1920,1080,0);
        for(int side=0;side<2;side++) {
            int visible=stage==0||stage==2||stage==4;
            assert(draws[stick[side]]==(visible?3:0));
            assert(rings[side]==(stage==0||stage==4));
            if(stage==2)assert(fabsf(last[stick[side]][0]-(origin[side][0]+10))<.01f);
        }
    }
    free(p);
 }
 return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_floating_render_') as d:
            root = Path(d)
            (root / 'android_profile.h').write_text(android_profile.header(None))
            (root / 'check.c').write_text(code)
            result = subprocess.run([cc, '-std=c11', '-I', d, '-I', str(ROOT / 'nxnative/dm/android'),
                                     '-I', str(ROOT / 'nxnative/dm/host'), str(root / 'check.c'), '-lm',
                                     '-o', str(root / 'check')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(root / 'check')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
