"""Exercise stage selection and the native frame handoff without a device."""
import contextlib
import io
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import csrc

ANDROID = Path(__file__).resolve().parents[1] / 'nxnative/dm/android'


class VelaFrame(unittest.TestCase):
    def test_stage_assets_and_legacy_bridge(self):
        apk = ANDROID / 'apk'
        names = ('rife415_lite_224x128_pyr_gs16_b23.bin', 'rife415_lite_288x160_pyr_gs16_b23.bin',
                 'pack_rife.spv', 'decode_rife.spv', 'pack_mlfi_qrgb.spv', 'decode_mlfi_s1.spv', 'warp_mlfi.spv')
        digests = {names[0]: 'af7ba127bdb99ad3cd2c2ef9e8f3d7c4c5aa25534ff78838422f96dce12cb002',
                   names[1]: '860048601760ffb329f37e7cd37c3ee028cdc53fc79796beeb6aa460bb24b071'}
        shader = b'\x03\x02\x23\x07' + bytes(16)
        for gradle in (False, True):
            with self.subTest(gradle=gradle), tempfile.TemporaryDirectory() as temp:
                stage = Path(temp)
                libs = stage / ('stripped_native_libs/debug/stripDebugDebugSymbols/out/lib' if gradle else 'jniLibs') / 'arm64-v8a'
                fg = stage / ('assets/debug/mergeDebugAssets' if gradle else 'assets') / 'vela/fg'
                libs.mkdir(parents=True)
                (fg / 'rife').mkdir(parents=True)
                for name in ('QnnHtp', 'QnnSystem', 'QnnHtpV81', 'QnnHtpV81Stub', 'QnnHtpV81Skel', 'QairtHtpV81Skel'):
                    (libs / f'lib{name}.so').write_bytes(b'library')
                for name in names:
                    (fg / 'rife' / name).write_bytes(name.encode() if name in digests else shader)
                (fg / 'rife/rife415_lite_256x160_pyr_gs16_b23.bin').write_bytes(b'extra')
                bridge, activity = libs / 'libbanana_vela.so', fg / 'activity.spv'
                legacy = b'vela_interpolate_model\0'
                dispatch = legacy + b'vela_interpolate_dispatch\0'

                def assets():
                    argv = ['mkapk.py', 'host.so', 'unused.apk', '--vela-stage', temp]
                    with patch.object(sys, 'argv', argv), patch.object(sys, 'path', [str(apk), *sys.path]), \
                            patch('hashlib.sha256') as sha:
                        # Only graph data is synthetic. Use the real stage checks and asset paths.
                        sha.side_effect = lambda data: Mock(hexdigest=lambda: digests[data.decode()])
                        args = runpy.run_path(str(apk / 'mkapk.py'))['ARGS']
                    self.assertEqual(len(args.extra_so), 7)
                    return dict(a.split('=', 1) for a in args.asset)

                expected = {f'vela/fg/rife/{n}': str(fg / 'rife' / n) for n in names}
                for binary in (legacy, dispatch):
                    bridge.write_bytes(binary)
                    self.assertEqual(assets(), expected)
                bridge.write_bytes(dispatch + b'activity.spv\0')
                for contents in (None, b'', shader[:4], shader + b'!', bytes(20)):
                    if contents is not None: activity.write_bytes(contents)
                    with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                        assets()
                    self.assertIn('activity.spv', err.getvalue())
                activity.write_bytes(shader)
                self.assertEqual(assets(), {**expected, 'vela/fg/activity.spv': str(activity)})
                bridge.write_bytes(legacy + b'activity.spv\0')
                with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                    assets()
                self.assertIn('vela_interpolate_dispatch', err.getvalue())
                bridge.write_bytes(legacy)  # a stale activity file alone cannot upgrade the ABI
                self.assertEqual(assets(), expected)

    def test_midpoint_can_precede_acquire_and_is_discarded_on_resize(self):
        src = (ANDROID / 'gfx_vk_present.c').read_text()
        code = r'''
#include <assert.h>
#include "framegen.h"
#include <stdint.h>
#include <string.h>
typedef int VkResult;
enum { VK_NULL_HANDLE=0, VK_SUCCESS=0, VK_TIMEOUT=2, VK_NOT_READY=1, VK_ERROR_OUT_OF_DATE_KHR=-1, VK_ERROR_DEVICE_LOST=-4 };
#define present_check(r, op) assert((r) == VK_SUCCESS)
static struct { int dev; } V;
static int g_swap, g_acq[1], present_backend, replies[2], pos, resize, lost;
static char events[12];
static void note(char c) { events[strlen(events)] = c; }
static int vkAcquireNextImageKHR(int d,int s,uint64_t w,int a,int f,uint32_t *i) { note('A'); return replies[pos++]; }
static void swap_destroy(void) { note('D'); }
static int swap_make(void) { note('S'); return resize; }
static void framegen_forget(void) { ++lost; }
#define VKRED_ONCE(...) ((void)0)
static void lat_mark(uint64_t t,int stage) { assert(stage==2); }
''' + csrc.function(src, 'static int acquire_present_slot(') + csrc.between(
            src, 'enum { PRESENT_REAL, PRESENT_CAPTURE', 'static enum present_result present_window(') + r'''
static int run(int mode, int backend, int first, int second, int rebuild) {
    uint64_t ticket=3, wt=200; uint32_t k=0;
    memset(events,0,sizeof events); pos=0; lost=0; resize=rebuild;
    present_backend=backend; replies[0]=first; replies[1]=second;
''' + csrc.between(src, '    int defer_slot = ', '    int cx = crop ?') + r'''
    note(mode==PRESENT_CAPTURE ? 'M' : 'R');
''' + csrc.between(src, '    if (defer_slot) {', '    VkCommandBuffer cb = g_pcb[k];') + r'''
    return PRESENT_SUBMITTED;
}
int main(void) {
    assert(run(PRESENT_CAPTURE,FG_RIFE_ULTRA_FAST,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MA"));
    assert(run(PRESENT_CAPTURE,FG_RIFE_QUALITY,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MA"));
    assert(run(PRESENT_CAPTURE,1,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"AM"));
    assert(run(PRESENT_EARLY,FG_RIFE_ULTRA_FAST,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"AR"));
    assert(run(PRESENT_CAPTURE,FG_RIFE_ULTRA_FAST,VK_ERROR_OUT_OF_DATE_KHR,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MADSAR"));
    assert(run(PRESENT_CAPTURE,FG_RIFE_ULTRA_FAST,VK_ERROR_OUT_OF_DATE_KHR,0,0)==PRESENT_FAILED && lost && !strcmp(events,"MADS"));
    assert(run(PRESENT_CAPTURE,FG_RIFE_ULTRA_FAST,VK_TIMEOUT,0,1)==PRESENT_FAILED && lost && !strcmp(events,"MA"));
}
'''
        with tempfile.TemporaryDirectory() as directory:
            c = Path(directory) / 'acquire.c'
            c.write_text(code)
            cc = shutil.which('cc') or shutil.which('clang')
            if not cc: self.skipTest('a C compiler is required')
            subprocess.run([cc, '-std=gnu11', '-I', str(ANDROID), str(c), '-o', str(c.with_suffix(''))], check=True)
            subprocess.run([str(c.with_suffix(''))], check=True)

    def test_source_format_crop_and_history(self):
        src = (ANDROID / 'gfx_vk_vela.c').read_text()
        code = r'''
#include <assert.h>
#include "framegen.h"
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
typedef int VkImage, VkImageView, VkFormat, VkResult, VkCommandBuffer, VkFence;
typedef struct { int x,y,z; } VkOffset3D;
typedef struct { unsigned width,height; } VkExtent2D;
enum { VK_FORMAT_UNDEFINED, VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_B8G8R8A8_UNORM,
       VK_FORMAT_B8G8R8A8_SRGB, VK_FORMAT_A2B10G10R10_UNORM_PACK32, VK_FORMAT_A2R10G10B10_UNORM_PACK32,
       VK_FORMAT_A8B8G8R8_UNORM_PACK32, VK_FORMAT_A8B8G8R8_SRGB_PACK32 };
enum { VK_IMAGE_LAYOUT_GENERAL=1, VK_IMAGE_ASPECT_COLOR_BIT=1, VK_IMAGE_USAGE_TRANSFER_SRC_BIT=1 };
typedef struct { VkImage img; VkFormat fmt; int layout,samples,layers,d,aspect,usage; unsigned w,h; } vkimg_t;
#define VKLOG(...) ((void)0)
''' + csrc.between(src, 'enum { VELA_RIFE_QUALITY', 'static _Atomic int available;') + r'''
static _Atomic int available=(1<<FG_RIFE_ULTRA_FAST)|(1<<FG_RIFE_QUALITY);
static uint64_t history_ticket;
static VkOffset3D history_crop[2];
static VkFormat history_fmt;
static struct { VkImage image; VkImageView view; } midpoint={7,8};
static int calls, pair, fail, mode=FG_RIFE_ULTRA_FAST;
static double fence_ms;
static int power_on_calls, power_off_calls;
static void vk_vela_power(int on) { if (on) ++power_on_calls; else ++power_off_calls; }
static double clock_ms(void) { return 0; }
static void profile_frame(const vela_fg_output *out, double elapsed) { (void)out; (void)elapsed; }
static VkFormat expected;
static VkResult submit(VkCommandBuffer cb,VkFence fence) { (void)cb;(void)fence;return 0; }
static int infer(int id,const vela_fg_input *in,VkFormat fmt,VkResult (*submission)(VkCommandBuffer,VkFence),vela_fg_output *out) {
    assert(id==(mode==FG_RIFE_QUALITY ? 2 : 4));
    assert(submission==submit && fmt==expected && in->source==3 && in->concurrent==0);
    assert(in->crop[0].y==5 && in->crop[1].y==55 && in->target.width==90 && in->target.height==50);
    calls++; pair=in->interpolate;
    if (pair) { out->image=in->midpoint; out->view=in->midpoint_view; }
    return !fail;
}
static __typeof__(&infer) interpolate_model=infer;
static int idle;
static int dispatch(int id,const vela_fg_input *in,VkFormat fmt,vela_submit submission,vela_fg_output *out,vela_dispatch_stats *stats) {
    assert(sizeof(*stats)==88);
    *stats=(vela_dispatch_stats){.inputs=120};
    if (idle) {
        assert(in->interpolate && in->concurrent==0 && !out->image && !out->view);
        return 2;
    }
    return infer(id,in,fmt,submission,out);
}
static __typeof__(&dispatch) interpolate_dispatch;
static int open_bridge(void) { assert(0); return 0; }
static int output_size(VkExtent2D extent) { (void)extent;return 1; }
''' + csrc.between(src, 'void vk_vela_forget(', 'static int unpack(') + src[src.index('static int color32('):] + csrc.between(
            (ANDROID / 'gfx_vk_tex.c').read_text(), 'static VkFormat srgb_twin(', '// the uint (sint)') + r'''
int main(void) {
    vkimg_t im={3,VK_FORMAT_A2B10G10R10_UNORM_PACK32,1,1,1,1,1,1,128,64};
    VkOffset3D crop[2]={{1,55,0},{91,5,1}};
    VkImage image=0; VkImageView view=0; expected=VK_FORMAT_R8G8B8A8_UNORM;
    assert(vk_vela_frame(mode,&im,expected,crop,1,1,&image,&view) && !pair && !image);
    assert(power_on_calls == 0);
    assert(vk_vela_frame(mode,&im,expected,crop,2,1,&image,&view) && pair && image==7 && view==8);
    assert(power_on_calls == 1);
    assert(vk_vela_frame(mode,&im,expected,crop,4,1,&image,&view) && !pair && !image);
    crop[0].x++; crop[1].x++;
    assert(vk_vela_frame(mode,&im,expected,crop,5,1,&image,&view) && !pair);
    vk_vela_forget(); mode=FG_RIFE_QUALITY;
    assert(vk_vela_frame(mode,&im,expected,crop,6,1,&image,&view) && !pair);
    expected=VK_FORMAT_UNDEFINED;
    assert(vk_vela_frame(mode,&im,im.fmt,crop,7,1,&image,&view) && !pair);
    im.usage=0;
    assert(!vk_vela_frame(mode,&im,im.fmt,crop,8,1,&image,&view) && calls==6 && !history_ticket);
    im.usage=1; fail=1;
    assert(!vk_vela_frame(mode,&im,im.fmt,crop,9,1,&image,&view) && available==(1<<FG_RIFE_ULTRA_FAST) && !history_ticket);
    assert(power_off_calls == 1);

    assert(vk_window_capture_format(im.fmt,VK_FORMAT_R8G8B8A8_UNORM)==VK_FORMAT_R8G8B8A8_UNORM);
    assert(vk_window_capture_format(im.fmt,VK_FORMAT_UNDEFINED)==VK_FORMAT_UNDEFINED);
    const VkFormat windows[]={VK_FORMAT_R8G8B8A8_SRGB,VK_FORMAT_B8G8R8A8_UNORM};
    const VkFormat backing[]={VK_FORMAT_R8G8B8A8_UNORM,VK_FORMAT_B8G8R8A8_SRGB};
    available=(1<<FG_RIFE_ULTRA_FAST)|(1<<FG_RIFE_QUALITY);
    fail=0; expected=VK_FORMAT_UNDEFINED;
    for (int i=0;i<2;i++) {
        mode=i ? FG_RIFE_QUALITY : FG_RIFE_ULTRA_FAST;
        im.fmt=backing[i];
        VkFormat capture=vk_window_capture_format(im.fmt,windows[i]);
        assert(capture==im.fmt);
        assert(vk_vela_frame(mode,&im,capture,crop,10+2*i,1,&image,&view) && !pair);
        assert(vk_vela_frame(mode,&im,capture,crop,11+2*i,1,&image,&view) && pair);
    }
    interpolate_dispatch=dispatch;
    for (int i=0;i<2;i++) {
        mode=i ? FG_RIFE_QUALITY : FG_RIFE_ULTRA_FAST;
        vk_vela_forget();
        int t=20+4*i;
        assert(vk_vela_frame(mode,&im,im.fmt,crop,t,1,&image,&view)==1 && !pair);
        idle=1;
        for (int j=1;j<=2;j++) {
            assert(vk_vela_frame(mode,&im,im.fmt,crop,t+j,1,&image,&view)==2);
            assert(!image && !view && vk_vela_has_history(t+j+1,im.fmt,crop));
        }
        idle=0;
        assert(vk_vela_frame(mode,&im,im.fmt,crop,t+3,1,&image,&view)==1 && pair && image==7 && view==8);
    }
    fail=1;
    assert(!vk_vela_frame(mode,&im,im.fmt,crop,28,1,&image,&view) && !history_ticket);
    assert(available==(1<<FG_RIFE_ULTRA_FAST));
}
'''
        with tempfile.TemporaryDirectory() as directory:
            c = Path(directory) / 'check.c'
            out = c.with_suffix('')
            c.write_text(code)
            cc = shutil.which('cc') or shutil.which('clang')
            if not cc: self.skipTest('a C compiler is required')
            subprocess.run([cc, '-std=gnu11', '-I', str(ANDROID), str(c), '-o', str(out)], check=True)
            subprocess.run([str(out)], check=True)
