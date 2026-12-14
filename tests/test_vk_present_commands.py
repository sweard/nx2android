"""Exercise the production presentation queue and plain blit without an Android device."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

import csrc

DM = Path(__file__).resolve().parents[1] / 'nxnative/dm'
SRC = (DM / 'android/gfx_vk_present.c').read_text(encoding='utf-8')


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'requires a POSIX C compiler')
class PresentCommands(unittest.TestCase):
    def run_probe(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            c, exe = Path(tmp) / 'probe.c', Path(tmp) / 'probe'
            c.write_text('#define VK_NO_PROTOTYPES\n#include <vulkan/vulkan_core.h>\n#include <assert.h>\n' + source)
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Werror', '-pthread',
                            '-I', str(DM / 'third_party/vulkan-headers/include'), str(c), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_slot_recovery(self):
        harness = r'''
#include <pthread.h>
#include <setjmp.h>
#include <stdio.h>
#include <string.h>
static jmp_buf stop;
static char error[160];
#define die(...) do { snprintf(error, sizeof error, __VA_ARGS__); longjmp(stop, 1); } while (0)
static struct { VkDevice dev; VkQueue q; int has_dtiming; } V;
#define vk_dq_before_queue() ((void)0)
static pthread_mutex_t g_vk_queue_mu = PTHREAD_MUTEX_INITIALIZER;
static VkSwapchainKHR g_swap;
static uint32_t g_pace_id, slot, image;
static int pending[8], acquired, done, waits, retires, resets, submits, presents, frames;
static VkResult wait_error, reset_error, acquire_error, submit_error, present_error;
static int fail_count;
static void lp_take(uint32_t k) { assert(k == slot && !pending[k]); retires++; }
#define VKRED_ONCE(...) ((void)0)
#define framegen_forget() ((void)0)
#define swap_destroy() assert(0)
#define swap_make() 0
#define lat_mark(...) ((void)0)
static int vk_perf_detail = 1, reports;
static uint64_t lat_now(void) { static uint64_t t; return ++t; }
#define vk_dq_wait_ns() 0
static void lat_report(void) {
    assert(!pthread_mutex_trylock(&g_vk_queue_mu));
    pthread_mutex_unlock(&g_vk_queue_mu);
    reports++;
}
#define VKLOG(...) ((void)0)
#define pace_desired(...) 0
#define present_time_map(...) ((void)0)
#define vk_lsfg_submitted() assert(0)
''' + csrc.between(SRC, 'static VkSemaphore g_acq[8]', 'static void present_check(') + r'''
static VkResult vkWaitForFences(VkDevice d, uint32_t n, const VkFence *f, VkBool32 all, uint64_t timeout) {
    assert(n == 1 && all && *f == g_pfence[slot] && pending[slot] && g_pinflight[slot]);
    waits++;
    if (wait_error) return wait_error;
    pending[slot] = 0;
    return VK_SUCCESS;
}
static VkResult vkResetFences(VkDevice d, uint32_t n, const VkFence *f) {
    assert(n == 1 && *f == g_pfence[slot] && !pending[slot] && !g_pinflight[slot]);
    resets++;
    return reset_error;
}
static VkResult vkAcquireNextImageKHR(VkDevice d, VkSwapchainKHR swap, uint64_t t, VkSemaphore s, VkFence f, uint32_t *idx) {
    assert(!acquired && !done && s == g_acq[slot] && !pending[slot]);
    if (acquire_error) return acquire_error;
    acquired = 1; *idx = image = frames % 3;
    return VK_SUCCESS;
}
static VkResult vkQueueSubmit(VkQueue q, uint32_t n, const VkSubmitInfo *si, VkFence f) {
    assert(acquired && !done && !pending[slot] && !g_pinflight[slot] && f == g_pfence[slot]);
    assert(n == 1 && si->waitSemaphoreCount == 1 && *si->pWaitSemaphores == g_acq[slot]);
    assert(si->commandBufferCount == 1 && *si->pCommandBuffers == g_pcb[slot]);
    assert(si->signalSemaphoreCount == 1 && *si->pSignalSemaphores == g_done_sem[image]);
    submits++;
    if (submit_error && fail_count-- > 0) return submit_error;
    pending[slot] = done = 1; acquired = 0;
    return VK_SUCCESS;
}
static VkResult vkQueuePresentKHR(VkQueue q, const VkPresentInfoKHR *pi) {
    assert(!acquired && done && pending[slot] && g_pinflight[slot]);
    assert(*pi->pImageIndices == image && *pi->pWaitSemaphores == g_done_sem[image]);
    presents++;
    if (present_error && fail_count-- > 0) return present_error;
    done = 0; frames++;
    return VK_SUCCESS;
}
''' + csrc.function(SRC, 'static void present_check(') + csrc.function(SRC, 'static int present_wait(') + \
            csrc.function(SRC, 'static int retire_present_slot(') + csrc.function(SRC, 'static int acquire_present_slot(') + r'''
static void frame(void) {
    uint32_t k = g_pi++ % 8; slot = k;
    uint32_t idx; int rebuilt = 0, capture = 0, npu = 0;
    double period = 0;
    VkResult r;
    if (!retire_present_slot(slot, UINT64_MAX)) return;
    if (!acquire_present_slot(slot, UINT64_MAX, &idx, 1, &rebuilt)) return;
    VkCommandBuffer cb = g_pcb[slot];
''' + csrc.between(SRC, '    VkPipelineStageFlags ws = VK_PIPELINE_STAGE_ALL_COMMANDS_BIT;', '        static int first_game_frame;') + r'''
    }
}
static void fatal(const char *why) {
    if (!setjmp(stop)) { frame(); assert(0); }
    assert(strstr(error, why));
    assert(!pthread_mutex_trylock(&g_vk_queue_mu));
    pthread_mutex_unlock(&g_vk_queue_mu);
}
int main(void) {
    (void)g_ppool;
    for (uintptr_t i = 0; i < 8; i++) {
        g_pfence[i] = (VkFence)(i+1); g_acq[i] = (VkSemaphore)(i+11);
        g_done_sem[i] = (VkSemaphore)(i+21); g_pcb[i] = (VkCommandBuffer)(i+31);
    }
    assert(present_wait(0, NULL, 0) && !waits);
    submit_error = VK_ERROR_OUT_OF_DEVICE_MEMORY; fail_count = 1;
    for (int i = 0; i < 9; i++) frame();
    assert(frames == 9 && reports == 9 && submits == 10 && resets == 9 && waits == 1 && retires == 1);
    submit_error = 0; present_error = VK_ERROR_OUT_OF_HOST_MEMORY; fail_count = 1;
    frame(); assert(frames == 10 && presents == 11 && !done);
    present_error = 0; wait_error = VK_TIMEOUT; frame();
    assert(g_pinflight[slot] && pending[slot] && resets == 10);
    wait_error = VK_ERROR_OUT_OF_HOST_MEMORY; fatal("fence wait");
    wait_error = VK_ERROR_DEVICE_LOST; fatal("device lost");
    assert(resets == 10 && frames == 10 && !acquired);
    wait_error = 0; acquire_error = VK_ERROR_DEVICE_LOST; fatal("device lost");
    acquire_error = 0; reset_error = VK_ERROR_OUT_OF_HOST_MEMORY; fatal("fence reset");
    assert(!g_pinflight[slot] && submits == 11);
    // Each fatal case ends the real process. Start the next injection with no acquired image.
    acquired = 0; reset_error = 0; submit_error = VK_ERROR_DEVICE_LOST; fail_count = 2;
    fatal("device lost"); assert(!g_pinflight[slot] && submits == 12);
    acquired = 0; submit_error = VK_ERROR_OUT_OF_HOST_MEMORY; fail_count = 2;
    fatal("submit"); assert(!g_pinflight[slot] && submits == 14 && frames == 10);
    acquired = 0; submit_error = 0; present_error = VK_ERROR_DEVICE_LOST; fail_count = 2;
    fatal("device lost"); assert(g_pinflight[slot] && presents == 12);
}
'''
        self.run_probe(harness)

    def test_submit_costs_and_adjacent_small_batches(self):
        obj = csrc.read('nxnative/dm/gfx/nvn/nvn_obj.h')
        ops = csrc.between(obj, 'enum {\n    OP_END', 'OP_COUNT_') + 'OP_COUNT_ };'
        self.run_probe(ops + r'''
#include <stdio.h>
#include <time.h>
#include <string.h>
static char line[1024];
#define VKLOG(...) snprintf(line,sizeof line,__VA_ARGS__)
#define sched_getcpu() 3
static uint64_t wall, drain, rec;
static uint64_t replay_ns(void) { return wall; }
static uint64_t vk_dq_wait_ns(void) { return drain; }
static uint64_t vk_dq_cpu_ns(void) { return rec; }
''' + csrc.read('nxnative/dm/android/gfx_vk_submit_stats.inc') + r'''
static void add(uint32_t *op, int frame, int resume) {
    submit_begin(resume); sub_sample.waited=1000000;
    drain+=2000000; wall+=4000000; sub_sample.final=wall;
    wall+=500000; rec+=3000000;
    submit_end(frame,op,0,0,0,0);
}
int main(void) {
    submit_stats=1;
    uint32_t op[64]={0}; add(op,3,0);
    op[OP_DRAW]=4; add(op,3,0);
    op[OP_FENCE_SYNC]=1; add(op,3,0);
    op[OP_FENCE_SYNC]=0; add(op,3,0);
    assert(!line[0]); add(op,4,0);
    assert(strstr(line,"frame=3 n=4 wall_ms=18.0000") && strstr(line,"recorder_cpu_ms=12.0000"));
    assert(strstr(line,"slot_ms=4.0000 drain_ms=8.0000 final_ms=2.0000"));
    assert(strstr(line,"nodraw=1 tiny=4 split=0 post=0 sync=1"));
    assert(strstr(line,"small=3 pairs=1 pair_final_ms=0.5000"));
    add(op,4,1); add(op,5,0);
    assert(strstr(line,"frame=4 n=2") && strstr(line,"small=1 pairs=0"));
    submit_frame f={0};
    int blocks[]={OP_REPORT_COUNTER,OP_SIGNAL_EVENT,OP_RESET_COUNTER,OP_BARRIER,OP_RENDER_COND,
                  OP_DISPATCH,OP_CLEAR_COLOR,OP_CLEAR_DS,OP_COPY_T2B,OP_UPDATE_UB,OP_DRAW_TF};
    for (unsigned i=0;i<sizeof blocks/sizeof blocks[0];i++) {
        op[blocks[i]]=1; submit_classify(&f,op,0,0,0,0,10); op[blocks[i]]=0;
    }
    submit_classify(&f,op,1,0,0,0,10);
    submit_classify(&f,op,0,1,0,0,10);
    submit_classify(&f,op,0,0,1,0,10);
    op[OP_DRAW_IDX]=1; submit_classify(&f,op,0,0,0,0,10);
    assert(!f.small && !f.pairs && f.split==1 && f.post==1 && f.transfer==3);
    return 0;
}
''')

    def test_replay_submit_splits_lock_driver_and_thread_local_wait(self):
        core = csrc.read('nxnative/dm/android/gfx_vk_core.c')
        header = csrc.read('nxnative/dm/android/gfx_vk.h')
        self.run_probe(r'''
#include <pthread.h>
static struct { VkQueue q; } V;
#define vk_dq_before_queue() ((void)0)
static pthread_mutex_t g_vk_queue_mu = PTHREAD_MUTEX_INITIALIZER;
static int vk_perf_detail;
uint64_t g_ns_submit;
static uint64_t t, drain;
static uint64_t replay_ns(void) { t += 10; return t; }
static uint64_t vk_dq_wait_ns(void) { return drain; }
static VkResult vkQueueSubmit(VkQueue q, uint32_t n, const VkSubmitInfo *si, VkFence fence) {
    assert(pthread_mutex_trylock(&g_vk_queue_mu) != 0);
    t += 90; drain += 40;
    return VK_SUCCESS;
}
''' + csrc.between(header, 'typedef struct {\n    uint64_t submits,', 'extern vk_replay_perf') + r'''
static vk_replay_perf vk_rperf;
''' + csrc.function(core, 'static VkResult replay_submit(') + r'''
int main(void) {
    assert(!replay_submit(NULL, NULL, 1) && t == 90 && !g_ns_submit);
    assert(!replay_submit(NULL, NULL, 0) && g_ns_submit == 100 && !vk_rperf.submits);
    vk_perf_detail = 1;
    assert(!replay_submit(NULL, NULL, 0) && !replay_submit(NULL, NULL, 1));
    assert(vk_rperf.submits == 2 && vk_rperf.parts == 1 && g_ns_submit == 220);
    assert(vk_rperf.lock_ns == 20 && vk_rperf.lock_max == 10);
    assert(vk_rperf.submit_ns == 120 && vk_rperf.drain_ns == 80);
}
''')

    def test_blit_coverage(self):
        harness = r'''
#include <string.h>
static VkExtent2D g_sext = {8, 6};
static int pixels[6][8], commands;
#define barrier(cb, tgt, from, to) assert(!commands++ && from == VK_IMAGE_LAYOUT_UNDEFINED && to == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL)
#define vkCmdClearColorImage(cb, tgt, layout, color, count, range) clear(color)
#define vkCmdPipelineBarrier(cb, src, dst, flags, nm, m, nb, b, ni, i) order(i)
#define vkCmdBlitImage(cb, src, sl, dst, dl, count, region, filter) blit(region)
static void clear(const VkClearColorValue *black) {
    assert(commands++ == 1 && black->float32[3] == 1);
    for (int i = 0; i < 3; i++) assert(!black->float32[i]);
    memset(pixels, 0, sizeof pixels);
}
static void order(const VkImageMemoryBarrier *b) {
    assert(commands++ == 2 && b->srcAccessMask == VK_ACCESS_TRANSFER_WRITE_BIT &&
           b->dstAccessMask == VK_ACCESS_TRANSFER_WRITE_BIT && b->image == (VkImage)1);
}
static void blit(const VkImageBlit *b) {
    assert(commands == 1 || commands == 3);
    commands++;
    for (int y = b->dstOffsets[0].y; y < b->dstOffsets[1].y; y++)
        for (int x = b->dstOffsets[0].x; x < b->dstOffsets[1].x; x++)
            pixels[y][x] = 1 + 8*y + x;
}
static void check(int dx, int dy, int dw, int dh, int expected) {
    memset(pixels, 0xff, sizeof pixels); commands = 0;
    VkImage tgt = (VkImage)1;
    VkOffset3D offsets[2] = {{0, 0, 0}, {8, 6, 1}};
''' + csrc.between(SRC, '        barrier(cb, tgt, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);',
                   '        lay = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;') + r'''
    assert(commands == expected);
    for (int y = 0; y < 6; y++) for (int x = 0; x < 8; x++) {
        int inside = x >= dx && x < dx + dw && y >= dy && y < dy + dh;
        assert(pixels[y][x] == (inside ? 1 + 8*y + x : 0));
    }
}
int main(void) {
    check(0, 0, 8, 6, 2);
    check(1, 0, 6, 6, 4);
    check(0, 1, 8, 4, 4);
    check(0, 0, 8, 4, 4); // bottom gamepad band
    check(0, 0, 7, 6, 4); // one column left over after rounding
}
'''
        self.run_probe(harness)
