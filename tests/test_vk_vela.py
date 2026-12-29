"""Exercise stage selection and the native frame handoff without a device."""
import contextlib
import io
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import csrc

ANDROID = Path(__file__).resolve().parents[1] / 'nxnative/dm/android'


def pan_module(tag, fixed=False):
    """Small SPIR-V instruction fixture with two shared arrays and a buffer-only array."""
    words = [0x07230203, 0x10500, tag, 22 if fixed else 20, 0]

    def instruction(op, *args):
        words.extend((((len(args) + 1) << 16) | op, *args))

    for array in (5, 6, 7):
        instruction(71, array, 6, 4)  # ArrayStride
    for array in (5, 6, 7, 8):
        instruction(28, array, 1, 2)
        if fixed and array in (5, 6):
            instruction(28, array + 15, 1, 2)
    instruction(30, 9, 5, 6, 7)  # buffer structure
    instruction(32, 10, 12, 5)  # StorageBuffer
    instruction(32, 11, 4, 20 if fixed else 5)  # Workgroup
    instruction(32, 12, 7, 21 if fixed else 6)  # Function
    instruction(32, 13, 7, 8)  # already undecorated
    instruction(44, 21 if fixed else 6, 14, 3, 3)
    instruction(54, 1, 15, 0, 16)  # function body stays byte-identical
    instruction(56)
    return struct.pack(f'<{len(words)}I', *words)


class VelaFrame(unittest.TestCase):
    def test_pan_array_types_are_split_only_for_local_storage(self):
        split = runpy.run_path(str(ANDROID / 'apk/vela_stage.py'))['_split_pan_arrays']
        fixed = pan_module(1, True)
        self.assertEqual(split(pan_module(1)), fixed)
        self.assertEqual(split(fixed), fixed)
        with self.assertRaisesRegex(ValueError, 'invalid instruction'):
            split(fixed[:20] + bytes(4))

    @unittest.skipIf(sys.platform == 'win32', 'requires POSIX directory descriptors')
    def test_upgrade_cleans_only_the_retired_private_cache(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = (ANDROID / 'front_android.c').read_text()
        code = r"""
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <unistd.h>
#define LOG(...) ((void)0)
""" + csrc.function(src, 'static void retire_upscaler_cache(') + r"""
int main(int argc, char **argv) { retire_upscaler_cache(argv[1]); }
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / 'upgrade'
            subprocess.run([cc, '-std=gnu11', '-x', 'c', '-', '-o', str(exe)], input=code, text=True, check=True)
            cache, fg = root / 'vela/sr', root / 'vela/fg'
            for folder in (cache, fg):
                folder.mkdir(parents=True)
                (folder / 'flow_coarse.spv').write_bytes(b'module')
            (cache / 'unknown.bin').touch()
            subprocess.run([exe, root], check=True)
            self.assertEqual(list(cache.iterdir()), [cache / 'unknown.bin'])
            (cache / 'unknown.bin').unlink()
            subprocess.run([exe, root], check=True)
            self.assertFalse(cache.exists())
            cache.symlink_to(fg, target_is_directory=True)
            subprocess.run([exe, root], check=True)
            self.assertEqual((fg / 'flow_coarse.spv').read_bytes(), b'module')

    def test_fg2_stage_and_incompatible_assets(self):
        apk = ANDROID / 'apk'
        fixed_pan = runpy.run_path(str(apk / 'vela_stage.py'))['FIXED_PAN']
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
                        build = runpy.run_path(str(apk / 'mkapk.py'))
                    self.assertEqual(len(build['ARGS'].extra_so), 7)
                    return build['vela_assets']

                def rejected(reason):
                    with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                        assets()
                    self.assertIn(reason, err.getvalue())

                expected = {f'vela/fg/{n}': (fg / n).read_bytes() for n in (graph, *shaders)}
                self.assertEqual(assets(), expected)  # earlier multi-model stage, only FG2 packaged
                (fg / 'activity.spv').write_bytes(current)
                rejected('does not match')
                bridge.write_bytes(binary + b'vela_interpolate_model\0')
                rejected('inconsistent')
                bridge.write_bytes(binary)
                rejected('unexpected asset')
                for extra in ('rife', 'mlfi_fused'):
                    (fg / extra / 'other.bin').unlink()
                expected['vela/fg/activity.spv'] = current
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

                # The current bridge builds the numbered paths from prefixes.
                markers = (b'pan_est_', b'edge_snap480_', b'activity_detail.spv', b'DM_VELA_PAN', b'DM_VELA_POWER')
                new_bridge = binary.replace(b'edge_snap480.spv\0', b'') + b''.join(m + b'\0' for m in markers)
                bridge.write_bytes(new_bridge)
                rejected('unexpected asset')
                (fg / 'edge_snap480.spv').unlink()
                manifest = (apk / 'vela_fg2_0321.sha256').read_text().splitlines()
                names = {n for n in shaders if n != 'edge_snap480.spv'}
                names.add('activity_detail.spv')
                names.update(f'mlfi/pan_est_{i}.spv' for i in range(8))
                names.update(f'mlfi/edge_snap480_{i}.spv' for i in (1, 2))
                self.assertEqual({line.split()[1] for line in manifest}, names)
                balanced = {f'vela/fg/{graph}': b'graph'}
                for i, line in enumerate(manifest):
                    digest, name = line.split()
                    module = packaged = shader + (i + 1).to_bytes(4, 'little')
                    if Path(name).name in fixed_pan:
                        module, packaged = pan_module(i), pan_module(i, True)
                        digests[packaged] = fixed_pan[Path(name).name]
                    digests[module] = digest
                    (fg / name).write_bytes(module)
                    balanced[f'vela/fg/{name}'] = packaged
                self.assertEqual(assets(), balanced)
                # Both raw and already fixed inputs are accepted, never rewritten.
                for name in fixed_pan:
                    path = fg / 'mlfi' / name
                    original, fixed = path.read_bytes(), balanced[f'vela/fg/mlfi/{name}']
                    self.assertNotEqual(original, fixed)
                    path.write_bytes(fixed)
                    self.assertEqual(assets(), balanced)
                    self.assertEqual(path.read_bytes(), fixed)
                    path.write_bytes(original)
                    with patch.dict(digests, {fixed: 'incorrect output digest'}):
                        rejected('does not match')
                # 0.35 before and after the addition of QCOM block matching.
                hw = {'mlfi/qcom_bm_luma.spv', 'mlfi/qcom_bm_motion.spv', 'mlfi/warp_mlfi_bm.spv'}
                v35 = new_bridge + b'warp_gffe.spv\0'
                bridge.write_bytes(v35)
                rejected('warp_mlfi.spv')
                warp = fg / 'mlfi/warp_mlfi.spv'
                previous = warp.read_bytes()
                sha35 = {n: digest for digest, n in (line.split() for line in (apk / 'vela_fg2_0350.sha256').read_text().splitlines())}
                self.assertEqual(set(sha35), names | hw)
                expected35 = balanced.copy()
                for i, name in enumerate(['mlfi/warp_mlfi.spv', *sorted(hw)]):
                    module = shader + (100 + i).to_bytes(4, 'little')
                    digests[module] = sha35[name]
                    (fg / name).write_bytes(module)
                    expected35[f'vela/fg/{name}'] = module
                    if i == 0:
                        self.assertEqual(assets(), expected35)
                rejected('unexpected asset')
                bridge.write_bytes(v35 + b'qcom_bm_motion.spv\0')
                rejected('inconsistent')
                bridge.write_bytes(v35 + b''.join(Path(n).name.encode() + b'\0' for n in hw))
                extras = ['warp_gffe.spv', 'warp_gffe_bm.spv', 'warp_predict_bm.spv']
                for name in extras: (fg / 'mlfi' / name).write_bytes(shader)
                self.assertEqual(assets(), expected35)
                for n in hw:
                    path = fg / n
                    contents = path.read_bytes()
                    path.unlink()
                    rejected(n)
                    path.write_bytes(shader)
                    rejected('does not match')
                    path.write_bytes(contents)
                # A host update replaces the FG set without disturbing the rest of the APK.
                with patch.object(sys, 'path', [str(apk), *sys.path]), patch('hashlib.sha256') as sha:
                    sha.side_effect = lambda data: Mock(hexdigest=lambda: digests.get(data))
                    update = runpy.run_path(str(apk / 'apkdriver.py'))['update_vela']
                    base = [('classes.dex', b'dex', 4), ('assets/lsfg/Lossless.dll', b'dll', 4)]
                    old = base + [('lib/arm64-v8a/libbanana_vela.so', b'old', 16384), ('assets/vela/fg/edge_snap480.spv', b'old', 4)]
                    self.assertEqual(update(base, stage), base)
                    self.assertEqual(update(old, None), old)
                    upgraded = update(old, stage)
                    self.assertEqual(upgraded[:2], base)
                    self.assertEqual(len(upgraded), len(base) + 7 + 21)
                    self.assertEqual({n[7:]: data for n, data, _ in upgraded if n.startswith('assets/vela/')}, expected35)
                    self.assertEqual(update(upgraded, stage), upgraded)
                for name in extras: (fg / 'mlfi' / name).unlink()
                for name in hw: (fg / name).unlink()
                warp.write_bytes(previous)
                bridge.write_bytes(new_bridge)
                # Stale SR assets cannot reach the APK. A combined bridge would still ship SR code.
                sr = fg.parent / 'sr'
                sr.mkdir(exist_ok=True)
                (sr / 'unused.bin').write_bytes(b'old model')
                self.assertEqual(assets(), balanced)
                bridge.write_bytes(new_bridge + b'vela_universal_balanced\0')
                rejected('retired SR bridge')
                # Stock BananaNative output must produce the same midpoint-only APK.
                bridge.write_bytes(new_bridge + b'warp_predict.spv\0vela_extrapolate\0')
                prediction = fg / 'mlfi/warp_predict.spv'
                prediction.write_bytes(shader)
                self.assertEqual(assets(), balanced)
                prediction.unlink()
                bridge.write_bytes(new_bridge)
                for name in names:
                    path = fg / name
                    contents = path.read_bytes()
                    path.unlink()
                    rejected(name)
                    path.write_bytes(shader)
                    rejected('does not match')
                    path.write_bytes(contents)
                for marker in markers:
                    bridge.write_bytes(new_bridge.replace(marker + b'\0', b''))
                    rejected(marker.decode())
                bridge.write_bytes(new_bridge + b'edge_snap480.spv\0')
                rejected('inconsistent')
                bridge.write_bytes(binary)
                for name in names.difference(shaders):
                    (fg / name).unlink()
                (fg / 'edge_snap480.spv').write_bytes(shader)
                rejected('older bridge')

    def test_runtime_probes_the_packaged_layout(self):
        src = (ANDROID / 'gfx_vk_vela.c').read_text()
        code = r'''
#include <assert.h>
#include <string.h>
#include <strings.h>
#define PROP_VALUE_MAX 96
#include "framegen.h"
static const char *soc_name="SM8850";
static int pan_stage, count;
static char **names;
typedef int AAssetManager;
static AAssetManager manager;
static AAssetManager *dm_front_assets(void) { return &manager; }
static void __system_property_get(const char *key, char *soc) { strcpy(soc,soc_name); }
static int has_asset(AAssetManager *m, const char *name) {
    for (int i=0; i<count; ++i) if (!strcmp(name,names[i])) return 1;
    return 0;
}
''' + csrc.between(src, 'static const char *const files[]', 'static int has_asset(') + csrc.function(
            src, 'static int vk_vela_npu_supported(') + csrc.function(src, 'int vk_vela_packaged(') + r'''
int main(int argc, char **argv) {
    names=argv+1; count=argc-1;
    int hw = count == 21;
    assert(vk_vela_packaged() == ((1 << FG_MLFI_FG2) | (hw << FG_FAST_HARDWARE)));
    assert(pan_stage==(count>=18));
    soc_name="other";
    assert(vk_vela_packaged() == (hw << FG_FAST_HARDWARE));
    soc_name="SM8850";
    for (int i=0; i<count; ++i) {
        char *save=names[i];
        names[i]="missing";
        int bm=strstr(save,"_bm")!=NULL;
        assert(vk_vela_packaged()==(bm ? 1 << FG_MLFI_FG2 : 0));
        names[i]=save;
    }
    names[count]=count>=18 ? "edge_snap480.spv" : "mlfi/pan_est_7.spv";
    count++;
    assert(!vk_vela_packaged());
    return 0;
}
'''
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc: self.skipTest('a C compiler is required')
        with tempfile.TemporaryDirectory() as directory:
            c = Path(directory) / 'assets.c'
            c.write_text(code)
            exe = str(c.with_suffix(''))
            subprocess.run([cc, '-std=gnu11', '-I', str(ANDROID), str(c), '-o', exe], check=True)
            graph = 'mlfi/mlfi_fg2_192_s160_3lvl_u8.bin'
            names = [line.split()[1] for line in (ANDROID / 'apk/vela_fg2_0321.sha256').read_text().splitlines()]
            subprocess.run([exe, graph, *names], check=True)
            hardware = [line.split()[1] for line in (ANDROID / 'apk/vela_fg2_0350.sha256').read_text().splitlines()]
            subprocess.run([exe, graph, *hardware], check=True)
            old = [n for n in names if not any(s in n for s in ('detail', 'edge_snap', 'pan_est'))]
            subprocess.run([exe, graph, 'edge_snap480.spv', *old], check=True)

    def test_active_driver_probe_and_device_retries(self):
        src = (ANDROID / 'gfx_vk_core.c').read_text()
        code = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <string.h>
#include "framegen.h"
#define VKLOG(...) ((void)0)
#define VKCHK(x) assert((x)==VK_SUCCESS)
static struct { VkInstance inst; VkPhysicalDevice pd; VkDevice dev; int db; } V;
static int missing, failures, attempts;
static void vkGetPhysicalDeviceFeatures2(VkPhysicalDevice pd, VkPhysicalDeviceFeatures2 *q) {
    VkPhysicalDeviceImageProcessingFeaturesQCOM *b=q->pNext;
    b->textureBoxFilter=b->textureSampleWeighted=1;
    b->textureBlockMatch=missing!=2;
}
static void vkGetPhysicalDeviceProperties2(VkPhysicalDevice pd, VkPhysicalDeviceProperties2 *q) {
    VkPhysicalDeviceImageProcessingPropertiesQCOM *b=q->pNext;
    b->maxBlockMatchRegion=(VkExtent2D){8,missing==3 ? 7 : 8};
    ((VkPhysicalDevicePushDescriptorPropertiesKHR *)b->pNext)->maxPushDescriptors=missing==4 ? 9 : 10;
}
static void formats(VkPhysicalDevice pd, VkFormat f, VkFormatProperties2 *q) {
    assert(f==VK_FORMAT_R8_UNORM);
    ((VkFormatProperties3 *)q->pNext)->optimalTilingFeatures=VK_FORMAT_FEATURE_2_STORAGE_IMAGE_BIT |
        VK_FORMAT_FEATURE_2_SAMPLED_IMAGE_FILTER_LINEAR_BIT | (missing==5 ? 0 : VK_FORMAT_FEATURE_2_BLOCK_MATCHING_BIT_QCOM);
}
static VkResult images(VkPhysicalDevice pd,VkFormat f,VkImageType t,VkImageTiling l,VkImageUsageFlags u,
                       VkImageCreateFlags flags,VkImageFormatProperties *p) {
    assert(t==VK_IMAGE_TYPE_2D && l==VK_IMAGE_TILING_OPTIMAL && f==VK_FORMAT_R8_UNORM);
    assert(u==(VK_IMAGE_USAGE_SAMPLED_BIT|VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_SAMPLE_BLOCK_MATCH_BIT_QCOM));
    return missing==6 ? VK_ERROR_FORMAT_NOT_SUPPORTED : VK_SUCCESS;
}
static PFN_vkVoidFunction p_vkGetInstanceProcAddr(VkInstance i,const char *name) {
    if (missing==1) return NULL;
    if (!strcmp(name,"vkGetPhysicalDeviceFormatProperties2")) return (PFN_vkVoidFunction)formats;
    assert(!strcmp(name,"vkGetPhysicalDeviceImageFormatProperties"));
    return (PFN_vkVoidFunction)images;
}
static int has_ext(void *e,int n,const char *name) { return missing!=7; }
static VkResult vkCreateDevice(VkPhysicalDevice pd,VkDeviceCreateInfo *info,void *alloc,VkDevice *dev) {
    const VkPhysicalDeviceFeatures2 *enf=info->pNext;
    const VkBaseOutStructure *p=enf->pNext;
    int bm=!missing && !attempts;
    assert(info->enabledExtensionCount==1+V.db+bm);
    if (bm) {
        const VkPhysicalDeviceImageProcessingFeaturesQCOM *f=(const void *)p;
        assert(f->textureBlockMatch && !f->textureBoxFilter && !f->textureSampleWeighted);
        p=p->pNext;
    }
    assert(V.db ? p && p->sType==VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_FEATURES_EXT : !p);
    return attempts++ < failures ? VK_ERROR_FEATURE_NOT_PRESENT : VK_SUCCESS;
}
''' + csrc.function(src, 'static int vela_block_match(') + r'''
static void run(int db) {
    attempts=0;
    int vela=(1<<FG_FAST_HARDWARE)|(1<<FG_MLFI_FG2);
    VkPhysicalDeviceDescriptorBufferFeaturesEXT db_feature={VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_FEATURES_EXT};
    V.db=db;
    VkPhysicalDeviceFeatures2 enf={VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, db ? &db_feature : NULL};
    const char *on[3]={"base","db"};
    uint32_t non=1+db, ne=0;
    void *ex=NULL;
    VkDeviceCreateInfo dci={.pNext=&enf,.enabledExtensionCount=non,.ppEnabledExtensionNames=on};
''' + csrc.between(src, '    VkPhysicalDeviceImageProcessingFeaturesQCOM bm =', '    vkGetDeviceProcAddr = (PFN_vkGetDeviceProcAddr)') + r'''
    assert(attempts==1+failures && (vela & (1<<FG_MLFI_FG2)));
    assert(!!(vela & (1<<FG_FAST_HARDWARE))==(!missing && !failures));
    assert(V.db==(db && failures<=!missing));
}
int main(void) {
    for (missing=0;missing<=7;missing++)
        for (int db=0;db<=1;db++)
            for (failures=0;failures<=db+!missing;failures++) run(db);
}
'''
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc: self.skipTest('a C compiler is required')
        with tempfile.TemporaryDirectory() as directory:
            exe = str(Path(directory) / 'probe')
            subprocess.run([cc, '-std=gnu11', '-I', str(ANDROID), '-I', str(ANDROID.parent / 'third_party/vulkan-headers/include'),
                            '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
            subprocess.run([exe], check=True)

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
    assert(run(PRESENT_CAPTURE,FG_FAST_HARDWARE,0,0,1)==PRESENT_SUBMITTED && !strcmp(events,"MA"));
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
static int pan_stage, dispatch_plan;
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
static int backend = FG_MLFI_FG2;
static void profile_frame(int mode, const vela_fg_output *out, double elapsed) { assert(mode==backend); (void)out; (void)elapsed; }
static VkFormat expected;
static VkResult submit(VkCommandBuffer cb,VkFence fence) { (void)cb;(void)fence;return 0; }
static int infer(int id,const vela_fg_input *in,VkFormat fmt,VkResult (*submission)(VkCommandBuffer,VkFence),vela_fg_output *out) {
    assert(id==(backend == FG_FAST_HARDWARE ? 6 : 1));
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
    assert(vk_vela_frame(backend,&im,expected,crop,1,1,&image,&view) && !pair && !image);
    assert(power_on_calls == 0);
    assert(vk_vela_frame(backend,&im,expected,crop,2,1,&image,&view) && pair && image==7 && view==8);
    assert(power_on_calls == 1);
    assert(vk_vela_frame(backend,&im,expected,crop,4,1,&image,&view) && !pair && !image);
    crop[0].x++; crop[1].x++;
    assert(vk_vela_frame(backend,&im,expected,crop,5,1,&image,&view) && !pair);
    vk_vela_forget();
    assert(vk_vela_frame(backend,&im,expected,crop,6,1,&image,&view) && !pair);
    expected=VK_FORMAT_UNDEFINED;
    assert(vk_vela_frame(backend,&im,im.fmt,crop,7,1,&image,&view) && !pair);
    im.usage=0;
    assert(!vk_vela_frame(backend,&im,im.fmt,crop,8,1,&image,&view) && calls==6 && !history_ticket);
    im.usage=1; fail=1;
    assert(!vk_vela_frame(backend,&im,im.fmt,crop,9,1,&image,&view) && available==0 && !history_ticket);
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
        assert(vk_vela_frame(backend,&im,capture,crop,10+2*i,1,&image,&view) && !pair);
        assert(vk_vela_frame(backend,&im,capture,crop,11+2*i,1,&image,&view) && pair);
    }
    vk_vela_forget();
    assert(vk_vela_frame(backend,&im,im.fmt,crop,20,1,&image,&view)==1 && !pair);
    idle=1;
    for (int t=21;t<=22;t++) {
        assert(vk_vela_frame(backend,&im,im.fmt,crop,t,1,&image,&view)==2);
        assert(!image && !view && vk_vela_has_history(t+1,im.fmt,crop));
    }
    idle=0;
    assert(vk_vela_frame(backend,&im,im.fmt,crop,23,1,&image,&view)==1 && pair && image==7 && view==8);
    fail=1;
    assert(!vk_vela_frame(backend,&im,im.fmt,crop,24,1,&image,&view) && !history_ticket);
    assert(available==0);
    pan_stage=1; fail=power_on_calls=0;
    available=(1<<FG_MLFI_FG2)|(1<<FG_FAST_HARDWARE);
    assert(vk_vela_frame(backend,&im,im.fmt,crop,25,1,&image,&view) && !pair && !image);
    assert(vk_vela_frame(backend,&im,im.fmt,crop,26,1,&image,&view) && pair && image==7);
    assert(!power_on_calls);  // 0.32.1 and later leave DCVS and HMX to the bridge.
    vk_vela_forget();
    backend=FG_FAST_HARDWARE;
    assert(vk_vela_frame(backend,&im,im.fmt,crop,27,1,&image,&view) && !pair && !image);
    assert(vk_vela_frame(backend,&im,im.fmt,crop,28,1,&image,&view) && pair && image==7 && !power_on_calls);
    fail=1;
    assert(!vk_vela_frame(backend,&im,im.fmt,crop,29,1,&image,&view) && !history_ticket);
    assert(available==(1<<FG_MLFI_FG2));
    backend=FG_MLFI_FG2; fail=0;
    assert(vk_vela_frame(backend,&im,im.fmt,crop,30,1,&image,&view) && !pair && !image);
    assert(vk_vela_frame(backend,&im,im.fmt,crop,31,1,&image,&view) && pair && image==7);
    available |= 1<<FG_FAST_HARDWARE; fail=1;
    assert(!vk_vela_frame(backend,&im,im.fmt,crop,32,1,&image,&view) && available==(1<<FG_FAST_HARDWARE));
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
