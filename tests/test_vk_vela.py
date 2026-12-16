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
    def test_fg2_stage_and_incompatible_assets(self):
        apk = ANDROID / 'apk'
        graph = 'mlfi/mlfi_fg2_192_s160_3lvl_u8.bin'
        shaders = ('activity.spv', 'edge_snap480.spv', 'mlfi/pack_mlfi_qrgb.spv', 'mlfi/pack_mlfi_fused.spv',
                   'mlfi/decode_mlfi_s1.spv', 'mlfi/decode_mlfi_s3.spv', 'mlfi/warp_mlfi.spv')
        shader = b'\x03\x02\x23\x07' + bytes(16)
        current = shader + bytes(8)
        digests = {current: 'b132ef57571554e01d598b64636595936409b7798e05b6f19a78ce9461350e86',
                   b'graph': 'c5ef16bf1719abbc97d68aed1193d1693992a159cc9e95f722e98bd30a1d3b3f',
                   shader: '10e9ed8ea0cf9a3ff8730039a9f50d65f0995a5565dfb481a2f487a7a9e2a90a'}
        for gradle in (False, True):
            with self.subTest(gradle=gradle), tempfile.TemporaryDirectory() as temp:
                stage = Path(temp)
                libs = stage / ('stripped_native_libs/debug/stripDebugDebugSymbols/out/lib' if gradle else 'jniLibs') / 'arm64-v8a'
                fg = stage / ('assets/debug/mergeDebugAssets' if gradle else 'assets') / 'vela/fg'
                libs.mkdir(parents=True)
                (fg / 'mlfi').mkdir(parents=True)
                for name in ('QnnHtp', 'QnnSystem', 'QnnHtpV81', 'QnnHtpV81Stub', 'QnnHtpV81Skel', 'QairtHtpV81Skel'):
                    (libs / f'lib{name}.so').write_bytes(b'library')
                (fg / graph).write_bytes(b'graph')
                for name in shaders:
                    (fg / name).write_bytes(shader)
                for extra in ('rife', 'mlfi_fused'):
                    (fg / extra).mkdir()
                    (fg / extra / 'other.bin').write_bytes(b'not bundled')
                bridge = libs / 'libbanana_vela.so'
                binary = b'vela_init\0vela_interpolate_dispatch\0mlfi_fg2_192_s160_3lvl_u8\0activity.spv\0edge_snap480.spv\0'
                multi = binary + b'vela_interpolate_rife\0vela_interpolate_model\0vela_interpolate_format\0'
                bridge.write_bytes(multi)

                def assets():
                    argv = ['mkapk.py', 'host.so', 'unused.apk', '--vela-stage', temp]
                    with patch.object(sys, 'argv', argv), patch.object(sys, 'path', [str(apk), *sys.path]), \
                            patch('hashlib.sha256') as sha:
                        sha.side_effect = lambda data: Mock(hexdigest=lambda: digests.get(data))
                        args = runpy.run_path(str(apk / 'mkapk.py'))['ARGS']
                    self.assertEqual(len(args.extra_so), 7)
                    return dict(a.split('=', 1) for a in args.asset)

                def rejected(reason):
                    with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                        assets()
                    self.assertIn(reason, err.getvalue())

                expected = {f'vela/fg/{n}': str(fg / n) for n in (graph, *shaders)}
                self.assertEqual(assets(), expected)  # earlier multi-model stage, only FG2 packaged
                (fg / 'activity.spv').write_bytes(current)
                rejected('does not match')
                bridge.write_bytes(binary + b'vela_interpolate_model\0')
                rejected('inconsistent')
                bridge.write_bytes(binary)
                rejected('unexpected asset')
                for extra in ('rife', 'mlfi_fused'):
                    (fg / extra / 'other.bin').unlink()
                self.assertEqual(assets(), expected)
                (fg / 'activity.spv').write_bytes(shader)
                rejected('does not match')
                (fg / 'activity.spv').write_bytes(current)
                for name in (graph, *shaders):
                    path = fg / name
                    contents = path.read_bytes()
                    path.unlink()
                    rejected(name)
                    path.write_bytes(contents)
                for contents in (b'', shader[:4], shader + b'!', bytes(20), shader + bytes(4)):
                    (fg / 'activity.spv').write_bytes(contents)
                    rejected('activity.spv')
                (fg / 'activity.spv').write_bytes(current)
                (fg / graph).write_bytes(b'wrong graph')
                rejected(graph)
                (fg / graph).write_bytes(b'graph')
                for symbol in (b'vela_interpolate_dispatch', b'mlfi_fg2_192_s160_3lvl_u8', b'edge_snap480.spv'):
                    bridge.write_bytes(binary.replace(symbol, b''))
                    rejected(symbol.decode())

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
static struct { int dev, fg_trace; } V;
static struct { uint64_t acquire, acquired; } fg_send;
static uint64_t lat_now(void) { return 0; }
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
    assert(run(PRESENT_CAPTURE,FG_MLFI_FG2,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MA"));
    assert(run(PRESENT_CAPTURE,1,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"AM"));
    assert(run(PRESENT_EARLY,FG_MLFI_FG2,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"AR"));
    assert(run(PRESENT_CAPTURE,FG_MLFI_FG2,VK_ERROR_OUT_OF_DATE_KHR,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MADSAR"));
    assert(run(PRESENT_CAPTURE,FG_MLFI_FG2,VK_ERROR_OUT_OF_DATE_KHR,0,0)==PRESENT_FAILED && lost && !strcmp(events,"MADS"));
    assert(run(PRESENT_CAPTURE,FG_MLFI_FG2,VK_TIMEOUT,0,1)==PRESENT_FAILED && lost && !strcmp(events,"MA"));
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
''' + csrc.between(src, 'enum { VELA_FG_MLFI_FG2', 'static _Atomic int available;') + r'''
static struct { int fg_trace; } V;
static _Atomic int available=1<<FG_MLFI_FG2;
static uint64_t history_ticket;
static VkOffset3D history_crop[2];
static VkFormat history_fmt;
static struct { VkImage image; VkImageView view; } midpoint={7,8};
static int calls, pair, fail;
static double fence_ms;
static int power_on_calls, power_off_calls;
static void vk_vela_power(int on) { if (on) ++power_on_calls; else ++power_off_calls; }
static double clock_ms(void) { return 0; }
static void profile_frame(const vela_fg_output *out, double elapsed) { (void)out; (void)elapsed; }
static VkFormat expected;
static VkResult submit(VkCommandBuffer cb,VkFence fence) { (void)cb;(void)fence;return 0; }
static int infer(int id,const vela_fg_input *in,VkFormat fmt,VkResult (*submission)(VkCommandBuffer,VkFence),vela_fg_output *out) {
    assert(id==1);
    assert(submission==submit && fmt==expected && in->source==3 && in->dispatch==0);
    assert(in->crop[0].y==5 && in->crop[1].y==55 && in->target.width==90 && in->target.height==50);
    calls++; pair=in->interpolate;
    if (pair) { out->image=in->midpoint; out->view=in->midpoint_view; }
    return !fail;
}
static int idle;
static int dispatch(int id,const vela_fg_input *in,VkFormat fmt,vela_submit submission,vela_fg_output *out,vela_dispatch_stats *stats) {
    assert(sizeof(*stats)==88);
    *stats=(vela_dispatch_stats){.inputs=120};
    if (idle) {
        assert(in->interpolate && in->dispatch==0 && !out->image && !out->view);
        return 2;
    }
    return infer(id,in,fmt,submission,out);
}
static __typeof__(&dispatch) interpolate_dispatch=dispatch;
static int open_bridge(void) { assert(0); return 0; }
static int output_size(VkExtent2D extent) { (void)extent;return 1; }
''' + csrc.between(src, 'void vk_vela_forget(', 'static int unpack(') + src[src.index('static int color32('):] + csrc.between(
            (ANDROID / 'gfx_vk_tex.c').read_text(), 'static VkFormat srgb_twin(', '// the uint (sint)') + r'''
int main(void) {
    vkimg_t im={3,VK_FORMAT_A2B10G10R10_UNORM_PACK32,1,1,1,1,1,1,128,64};
    VkOffset3D crop[2]={{1,55,0},{91,5,1}};
    VkImage image=0; VkImageView view=0; expected=VK_FORMAT_R8G8B8A8_UNORM;
    assert(vk_vela_frame(&im,expected,crop,1,1,&image,&view) && !pair && !image);
    assert(power_on_calls == 0);
    assert(vk_vela_frame(&im,expected,crop,2,1,&image,&view) && pair && image==7 && view==8);
    assert(power_on_calls == 1);
    assert(vk_vela_frame(&im,expected,crop,4,1,&image,&view) && !pair && !image);
    crop[0].x++; crop[1].x++;
    assert(vk_vela_frame(&im,expected,crop,5,1,&image,&view) && !pair);
    vk_vela_forget();
    assert(vk_vela_frame(&im,expected,crop,6,1,&image,&view) && !pair);
    expected=VK_FORMAT_UNDEFINED;
    assert(vk_vela_frame(&im,im.fmt,crop,7,1,&image,&view) && !pair);
    im.usage=0;
    assert(!vk_vela_frame(&im,im.fmt,crop,8,1,&image,&view) && calls==6 && !history_ticket);
    im.usage=1; fail=1;
    assert(!vk_vela_frame(&im,im.fmt,crop,9,1,&image,&view) && available==0 && !history_ticket);
    assert(power_off_calls == 1);

    assert(vk_window_capture_format(im.fmt,VK_FORMAT_R8G8B8A8_UNORM)==VK_FORMAT_R8G8B8A8_UNORM);
    assert(vk_window_capture_format(im.fmt,VK_FORMAT_UNDEFINED)==VK_FORMAT_UNDEFINED);
    const VkFormat windows[]={VK_FORMAT_R8G8B8A8_SRGB,VK_FORMAT_B8G8R8A8_UNORM};
    const VkFormat backing[]={VK_FORMAT_R8G8B8A8_UNORM,VK_FORMAT_B8G8R8A8_SRGB};
    available=1<<FG_MLFI_FG2;
    fail=0; expected=VK_FORMAT_UNDEFINED;
    for (int i=0;i<2;i++) {
        im.fmt=backing[i];
        VkFormat capture=vk_window_capture_format(im.fmt,windows[i]);
        assert(capture==im.fmt);
        assert(vk_vela_frame(&im,capture,crop,10+2*i,1,&image,&view) && !pair);
        assert(vk_vela_frame(&im,capture,crop,11+2*i,1,&image,&view) && pair);
    }
    vk_vela_forget();
    assert(vk_vela_frame(&im,im.fmt,crop,20,1,&image,&view)==1 && !pair);
    idle=1;
    for (int t=21;t<=22;t++) {
        assert(vk_vela_frame(&im,im.fmt,crop,t,1,&image,&view)==2);
        assert(!image && !view && vk_vela_has_history(t+1,im.fmt,crop));
    }
    idle=0;
    assert(vk_vela_frame(&im,im.fmt,crop,23,1,&image,&view)==1 && pair && image==7 && view==8);
    fail=1;
    assert(!vk_vela_frame(&im,im.fmt,crop,24,1,&image,&view) && !history_ticket);
    assert(available==0);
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
