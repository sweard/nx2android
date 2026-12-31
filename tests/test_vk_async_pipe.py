"""Exercise the production pipeline queue, replacing only the driver and shader services."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import csrc


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class AsyncPipeline(unittest.TestCase):
    def test_pending_draws_recheck_target_and_obey_budget(self):
        dm = csrc.REPO / 'nxnative/dm'
        src = csrc.read('nxnative/dm/android/gfx_vk_exec_pipelines.inc')
        header = csrc.read('nxnative/dm/android/gfx_vk.h')
        code = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include "nvn_hmap.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <unistd.h>
#define pthread_setname_np(...) ((void)0)
#define VKLOG(...) ((void)0)
#define die(...) abort()
#define NVN_TEXTURE_FLAGS_LINEAR_RENDER_TARGET 1
static int g_async_pipe = 1, g_sync_pipe_flat, g_prof_on, vk_perf_detail = 1;
static uint64_t g_sync_pipe_span_ns, g_sync_pipe_t0, g_sync_pipe_frame, g_tex_frame = 3;
static uint64_t g_sync_pipe_ns, g_sync_pipe_ns_used, g_prof_ns[8];
static uint64_t tick(void) { static _Atomic uint64_t t; return ++t; }
typedef struct { int xfb, set; VkDescriptorSetLayout dsl; } vkshader_t;
typedef struct { int rt_frames, rt_left_out; } vkimg_t;
static struct { vkimg_t *im; } P_att[9];
static vkshader_t vs;
static struct {
    vkshader_t *sh[3]; int ncol, rt_has_col[8];
    struct { struct { int flags; } d; } rt_col[8];
} S = {.sh={&vs}};
static vkshader_t *vk_shader(uint64_t key, int st) { return &vs; }
static VkPipelineLayout vk_pipeline_layout(VkDescriptorSetLayout *dsl, int n) { return NULL; }
#define vkDestroyPipeline(...) abort()
static _Atomic int started, release_compile, builds, records;
// Release the slow worker only when a critical draw actually waits for its key.
#define pthread_cond_wait(cv, mu) ((cv) == &g_apq_done ? (void)(release_compile = 1) : (void)0, pthread_cond_wait(cv, mu))
''' + csrc.between(header, 'typedef struct {\n    uint64_t submits,', 'extern vk_replay_perf') + r'''
static vk_replay_perf vk_rperf;
''' + csrc.between(src, 'typedef struct {\n    uint64_t key[3]', '// ---- pipeline prewarm:') + r'''
static void gh_note(const pkey *k, uint64_t ns) {}
static VkPipeline build_pipeline(const pkey *k, VkPipelineLayout layout, vkshader_t *const stg[3]) {
    builds++;
    if (k->key[0] == 8) { started = 1; while (!release_compile) usleep(100); }
    return (VkPipeline)(uintptr_t)(k->key[0] == 9 ? 1 : k->key[0] + 100);
}
static void pipe_record(const pkey *k) { records++; }
static VkPipeline draw(int id) {
    pkey k = {.key={id}};
    return graphics_pipeline(&k, NULL);
}
int main(void) {
    vkimg_t im = {.rt_frames=4}; P_att[0].im = &im;
    pkey key = {0};
    g_sync_pipe_flat = 1;
    assert(!pipe_may_skip(&key));   // post-processing has no depth attachment
    P_att[8].im = &im;
    assert(pipe_may_skip(&key));
    P_att[8].im = NULL; g_sync_pipe_flat = 0;
    // No workers yet. Keep the FIFO still, with a wrap in the middle.
    pipe_times = 1; g_apq_on = 1; g_apq_h = g_apq_t = APQ-1;
    assert(!draw(4) && !draw(5) && !draw(6) && !draw(5));
    assert(vk_rperf.pipe_new==3 && vk_rperf.pipe_queued==1 && !builds);
    im.rt_frames = 1;
    assert((uintptr_t)draw(5)==105 && (uintptr_t)draw(5)==105);
    assert(builds==1 && records==1 && vk_rperf.pipe_taken==1);
    assert(g_apq_time[g_apq_t%APQ] < g_apq_time[(g_apq_t+1)%APQ]);
    assert(g_apq_h-g_apq_t==2 && g_apq[g_apq_t%APQ].key[0]==4 && g_apq[(g_apq_t+1)%APQ].key[0]==6);
    g_sync_pipe_ns = g_sync_pipe_ns_used = 1; g_sync_pipe_frame = g_tex_frame;
    assert(!draw(6) && im.rt_left_out);   // explicitly capped young targets
    S.ncol=1; S.rt_has_col[0]=1; S.rt_col[0].d.flags=1;
    assert((uintptr_t)draw(4)==104);     // linear readback cannot be skipped
    S.ncol=0; vs.xfb=1; assert((uintptr_t)draw(6)==106);
    vs.xfb=0; g_sync_pipe_ns=0;
    assert(g_apq_h==g_apq_t && builds==3 && records==3);
    assert(!draw(9) && !draw(9) && vk_rperf.pipe_failed==2 && builds==4);
    // Real workers. A recurring draw can skip the active build. A first-use
    // target must see its result exactly once without a second compilation.
    g_apq_on=0; im.rt_frames=5;
    assert(!draw(8)); while (!started) usleep(100);
    assert(!draw(8) && vk_rperf.pipe_busy==1);
    im.rt_frames=1;
    assert((uintptr_t)draw(8)==108 && builds==5 && records==4);
    assert(vk_rperf.pipe_waits==1 && vk_rperf.pipe_wait_ns>0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            c = Path(tmp) / 'pipe.c'
            c.write_text(code, encoding='utf-8')
            exe = Path(tmp) / 'pipe'
            subprocess.run(['cc', '-std=gnu11', '-O2', '-pthread', '-Wall', '-Werror',
                            '-Wno-unused-variable', '-I', str(dm / 'gfx/nvn'), '-I',
                            str(dm / 'third_party/vulkan-headers/include'), str(c), '-o', str(exe)], check=True)
            for front in ('0', '1'):
                subprocess.run([str(exe)], env={**os.environ, 'DM_VK_PIPE_FRONT': front}, check=True, timeout=10)
