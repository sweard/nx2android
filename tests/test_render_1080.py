"""Test the Handheld + Vela mode and the original-frame handoff without a phone."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import csrc

ANDROID = Path(__file__).resolve().parents[1] / 'nxnative/dm/android'


class Vela1080(unittest.TestCase):
    def check_c(self, code):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'test.c'
            src.write_text('#include <assert.h>\n#include <stdint.h>\n#include <string.h>\n' + code)
            exe = str(src.with_suffix(''))
            subprocess.run([cc, '-std=gnu11', '-I', str(ANDROID), str(src), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_modes_and_settings(self):
        code = (ANDROID / 'render_1080.c').read_text().replace('#include "hle.h"', '')
        self.check_c(r"""
static int docked, packaged;
static int dm_opmode(void) { return docked; }
static void dm_set_opmode(int m) { docked = m; }
""" + code + r"""
int vk_vela_sr_packaged(void) { return packaged; }
int main(void) {
    assert(dm_render_modes()==2);
    assert(dm_render_1080_load(-1,0,0)==-1);
    assert(dm_render_1080_load(0,0,0)==0);
    assert(dm_render_1080_load(1,0,0)==1);
    assert(dm_render_1080_load(0,1,0)==1);
    assert(dm_render_1080_load(1,0,1)==1);
    packaged=1;
    docked=dm_render_1080_load(1,0,1);
    assert(!docked && dm_render_1080_requested());
    dm_render_1080_support(0);
    assert(docked && dm_render_modes()==2 && !dm_render_1080_requested());
    dm_render_1080_support(1);
    docked=dm_render_1080_load(0,1,0);
    assert(!docked && dm_render_mode()==2 && dm_render_modes()==3);
    docked=dm_render_1080_load(0,0,0);
    assert(!docked && dm_render_mode()==0 && !dm_render_1080_requested());
    dm_render_1080_select(1);
    assert(dm_render_mode()==2 && !dm_opmode());
    dm_render_1080_select(0);
    dm_set_opmode(1);
    assert(dm_render_mode()==1 && !dm_render_1080_requested());
    return 0;
}
""")

    def test_only_new_originals_feed_temporal_sr(self):
        vela = (ANDROID / 'gfx_vk_vela.c').read_text()
        present = (ANDROID / 'gfx_vk_present.c').read_text()
        self.check_c(r"""
typedef int VkImage, VkImageView, VkFormat;
typedef struct {int x,y,z;} VkOffset3D;
typedef struct {unsigned width,height;} VkExtent2D;
typedef struct {unsigned w,h; int fmt,img;} vkimg_t;
enum { VK_FORMAT_R8G8B8A8_UNORM=1, VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_B8G8R8A8_UNORM, VK_FORMAT_B8G8R8A8_SRGB, VK_FORMAT_UNDEFINED=0 };
#define VKLOG(...) ((void)0)
""" + csrc.between(vela, 'enum { VELA_FG_MLFI_FG2', 'typedef struct {\n    VkImage image;') + r"""
static struct { int image,view; } sr_image={5,6};
static vkimg_t sr_result={1920,1080,1,5};
static int sr_loaded=0, sr_failed, sr_crop[4], sr_format;
static uint64_t sr_ticket;
static int mode, fg, calls, resets, fail, open_count, window_format, forgotten;
static struct { int fg_trace; } V;
static int vk_vela_accepts(vkimg_t *im,int fmt) {return !!fmt;}
static void framegen_forget(void) { ++forgotten; }
static void vk_vela_forget(void) { ++forgotten; }
static void vk_lsfg_forget(void) {}
static void vk_vela_sr_stop(void) { sr_failed=0; sr_ticket=0; }
static int open_sr(void) { ++open_count; return sr_loaded=1; }
static int dm_framegen_enabled(void) { return fg; }
static int dm_render_mode(void) { return mode; }
static int submit;
static int universal(const vela_fg_input *in,int copy,int s,int reset,int live,double *ms) {
    assert(in->target.width==1920 && in->target.height==1080 && in->midpoint==5);
    assert(live==fg && in->ticket && in->source==3 && copy==0);
    ++calls; resets+=reset;
    return !fail;
}
""" + csrc.function(vela, 'void vk_vela_sr_reset(') + csrc.function(vela, 'vkimg_t *vk_vela_upscale(') +
            csrc.function(present, 'static vkimg_t *prepare_game_picture(') + r"""
int main(void) {
    vkimg_t im={1280,720,1,3};
    for (mode=0;mode<=1;mode++) assert(prepare_game_picture(&im,1,NULL,1)==&im);
    assert(!calls && !open_count && !forgotten);
    mode=2;
    assert(prepare_game_picture(&im,0,NULL,1)==&im); // GL import
    assert(prepare_game_picture(&im,1,NULL,0)==&im);
    assert(prepare_game_picture(&im,1,NULL,1)==&sr_result);
    assert(calls==1 && resets==1 && forgotten==1 && window_format==1);
    fg=1;
    assert(prepare_game_picture(&im,1,NULL,2)==&sr_result);
    assert(calls==2 && resets==1);
    int crop[4]={20,10,960,540};
    assert(prepare_game_picture(&im,1,crop,3)==&sr_result);
    assert(prepare_game_picture(&im,1,crop,6)==&sr_result);
    assert(resets==3 && calls==4);
    crop[0]=500;
    assert(prepare_game_picture(&im,1,crop,7)==&im);
    im.w=1920; im.h=1080;
    assert(prepare_game_picture(&im,1,NULL,8)==&im);
    assert(calls==4 && forgotten==4);
    fail=1;
    assert(prepare_game_picture(&im,1,crop,9)==&im);
    assert(prepare_game_picture(&im,1,crop,10)==&im);
    assert(calls==5 && open_count==1 && sr_failed);
    return 0;
}
""")
