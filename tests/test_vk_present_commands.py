"""Exercise the production presentation queue, blit and SGSR without an Android device."""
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
                            '-I', str(DM / 'third_party/vulkan-headers/include'), str(c), '-lm', '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_trace_queries_retire_without_waiting(self):
        self.run_probe(r'''
#include <stdio.h>
static struct { VkDevice dev; unsigned fg_timestamp_bits; VkPhysicalDeviceProperties props;
                PFN_vkGetCalibratedTimestampsEXT fg_clock; int has_dtiming; } V;
static uint64_t g_refresh_ns;
static struct { int fixed; } g_fg_cadence;
static unsigned reads, writes;
static char line[1024];
#define VKLOG(...) snprintf(line, sizeof line, __VA_ARGS__)
static VkResult vkCreateQueryPool(VkDevice d, VkQueryPoolCreateInfo *i, void *a, VkQueryPool *p) {
    assert(i->queryCount==16); *p=(VkQueryPool)1; return VK_SUCCESS;
}
static void vkCmdResetQueryPool(VkCommandBuffer cb, VkQueryPool pool, unsigned first, unsigned count) {
    assert(first==6 && count==2);
}
static void vkCmdWriteTimestamp(VkCommandBuffer cb, VkPipelineStageFlagBits st, VkQueryPool pool, unsigned q) {
    assert(q==6); writes++;
}
static VkResult vkGetQueryPoolResults(VkDevice d, VkQueryPool p, unsigned first, unsigned count,
                                     size_t n, void *out, VkDeviceSize stride, VkQueryResultFlags flags) {
    assert(first==6 && count==2 && n==16 && stride==8 && flags==VK_QUERY_RESULT_64_BIT);
    ((uint64_t*)out)[0]=251; ((uint64_t*)out)[1]=4; reads++; return VK_SUCCESS;
}
''' + csrc.read('nxnative/dm/android/gfx_vk_fg_trace.inc') + r'''
#include <string.h>
int main(void) {
    assert(fg_gpu_done(1000,252,4,1050,255,2)==1034);
    assert(!fg_gpu_done(1000,252,4,1010,255,2));
    assert(!fg_gpu_done(1000,252,4,2000,255,2));
    fg_gpu_begin(NULL,3); assert(!writes);
    V.fg_timestamp_bits=8; V.props.limits.timestampPeriod=2;
    fg_gpu_begin(NULL,3); assert(writes==1 && !reads);
    fg_send.game=42;
    fg_trace_send(3,101,1,.016,1,2,3,4,5,6,VK_SUCCESS);
    assert(strstr(line, "game=42 gen=1") && !reads);
    fg_gpu_retire(3); fg_gpu_retire(3);
    assert(reads==1 && strstr(line, "seq=101 span=18 done=0"));
}
''')

    def test_slot_recovery(self):
        harness = r'''
#include <pthread.h>
#include <setjmp.h>
#include <stdio.h>
#include <string.h>
static jmp_buf stop;
static char error[160];
#define die(...) do { snprintf(error, sizeof error, __VA_ARGS__); longjmp(stop, 1); } while (0)
static struct { VkDevice dev; VkQueue q; int has_dtiming, fg_trace; } V;
static struct { uint64_t acquire, acquired; } fg_send;
#define fg_gpu_retire(k) ((void)0)
#define fg_trace_send(...) ((void)0)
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
    uint32_t idx; int rebuilt = 0, capture = 0, vela = 0;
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
static struct { VkQueue q; int fg_trace; } V;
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
    assert(!vk_rperf.first_submit && !vk_rperf.last_submit);
    vk_perf_detail = 0;
    V.fg_trace = 1;
    uint64_t start = t;
    assert(!replay_submit(NULL, NULL, 1) && !replay_submit(NULL, NULL, 0));
    assert(vk_rperf.first_submit == start + 20 && vk_rperf.last_submit == t - 10);
}
''')

    def test_power_defaults_and_independent_overrides(self):
        self.run_probe(r'''
#include <stdlib.h>
''' + csrc.between(SRC, 'static int g_letterbox_clear =', 'static int swap_make(') + r'''
static void read_options(void) {
''' + csrc.between(SRC, '    if (g_letterbox_clear < 0)', '    if (vkCreateAndroidSurfaceKHR') + r'''
}
int main(void) {
    unsetenv("DM_VK_LETTERBOX_CLEAR");
    unsetenv("DM_VK_SR_ROTATE");
    read_options();
    assert(g_letterbox_clear == 1 && g_sr_rotate == 1);
    setenv("DM_VK_LETTERBOX_CLEAR", "0", 1);
    read_options();
    assert(g_letterbox_clear == 1 && g_sr_rotate == 1); // startup settings survive swapchain rebuilds
    g_letterbox_clear = -1;
    read_options();
    assert(!g_letterbox_clear && g_sr_rotate == 1);
    setenv("DM_VK_LETTERBOX_CLEAR", "1", 1);
    setenv("DM_VK_SR_ROTATE", "0", 1);
    g_letterbox_clear = -1;
    read_options();
    assert(g_letterbox_clear == 1 && !g_sr_rotate);
}
''')

    def test_sgsr_rotation_target(self):
        self.run_probe(csrc.between(SRC, 'static int sr_turn_scale(', 'static int sr_on(') + r'''
static VkExtent2D g_sext = {3168, 1440}, g_next = {1440, 3168};
static VkFormat g_sfmt = VK_FORMAT_R8G8B8A8_UNORM, source = VK_FORMAT_R8G8B8A8_UNORM;
static VkImage g_simg[] = {(VkImage)1};
static VkImageView g_sview[] = {(VkImageView)2};
static struct { VkImage img; VkImageView view; } g_rot = {(VkImage)3, (VkImageView)4};
#define barrier(cb, image, from, to) assert((image) == (copy ? g_rot.img : g_simg[0]))
#define vkCmdBeginRendering(cb, info) assert((info)->pColorAttachments->imageView == (copy ? g_rot.view : g_sview[0]) && \
    (info)->pColorAttachments->loadOp == VK_ATTACHMENT_LOAD_OP_CLEAR && (info)->renderArea.extent.width == w && (info)->renderArea.extent.height == h)
static void check(VkSurfaceTransformFlagBitsKHR g_pre, int g_sr_rotate, int sr, int cw, int ch, int dw, int dh, int expected) {
    struct { unsigned w, h; VkFormat fmt; } image = {cw, ch, source}, *im = &image;
    int cx = 0, cy = 0, idx = 0;
''' + csrc.between(SRC, '    int turn = sr &&', '    static int sr_was') + r'''
    int copy = !expected && g_pre != VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    assert(turn == expected);
    unsigned w = expected ? 1440 : 3168, h = expected ? 3168 : 1440;
''' + csrc.between(SRC, '    int rotate_copy = ', '        vkCmdSetViewport(') + r'''
        assert(vp.width == w && vp.height == h && sc.extent.width == w && sc.extent.height == h);
    }
    assert(rotate_copy == copy);
}
int main(void) {
    _Static_assert(offsetof(sr_push, turn) == 56, "sr.vert push constants");
    VkSurfaceTransformFlagBitsKHR cw = VK_SURFACE_TRANSFORM_ROTATE_90_BIT_KHR;
    check(cw, 1, 1, 1280, 720, 2560, 1440, 1);
    check(VK_SURFACE_TRANSFORM_ROTATE_270_BIT_KHR, 1, 1, 1920, 1080, 2560, 1440, -1);
    check(cw, 1, 1, 1280, 720, 1920, 1080, 1);
    check(VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR, 1, 1, 1280, 720, 2560, 1440, 0);
    check(cw, 0, 1, 1280, 720, 2560, 1440, 0);
    check(cw, 1, 0, 1280, 720, 2560, 1440, 0);
    check(cw, 1, 1, 1280, 720, 2559, 1440, 0);
    check(cw, 1, 1, 1280, 720, 2560, 1441, 0);
    check(cw, 1, 1, 100, 60, 220, 132, 0); // 11:5 hits gather boundaries
    source = VK_FORMAT_B8G8R8A8_SRGB;
    check(cw, 1, 1, 1280, 720, 2560, 1440, 0);
    source = VK_FORMAT_B8G8R8A8_UNORM;
    check(cw, 1, 1, 1280, 720, 2560, 1440, 1);
    g_sfmt = VK_FORMAT_R8G8B8A8_SRGB;
    check(cw, 1, 1, 1280, 720, 2560, 1440, 0);
}
''')

    def test_rotated_overlay_pixel_centres(self):
        self.run_probe('#include <math.h>\n' + csrc.between(
            SRC, 'typedef struct { float pos[4], uv[4],', 'static void ov_draw(') + r'''
int main(void) {
    _Static_assert(offsetof(ov_quad, turn) == 36, "overlay.vert push constants");
    VkExtent2D window = {500, 225};
    for (int turn = -1; turn <= 1; turn += 2) {
        int axis = turn > 0, n = axis ? window.height : window.width;
        ov_quad q = {{-1, -1, 1, 1}, {0, 0, 1, 1}, 0.6f, turn};
        q.pos[axis] = 2.f * 11.5f / n - 1;
        q.pos[axis+2] = 2.f * 211.5f / n - 1;
        ov_turn_edges(&q, window, 1.f / 256);
        assert(q.pos[1-axis] == -1 && q.pos[3-axis] == 1 && q.alpha == 0.6f);
        float lo = (1 - q.pos[axis+2]) * n / 2, hi = (1 - q.pos[axis]) * n / 2;
        for (int i = 0; i < n; ++i) {
            float p = n - (i + 0.5f);
            assert((p >= lo && p < hi) == (i >= 11 && i < 211));
            float t = (hi - p) / (hi - lo);
            assert(fabsf(q.uv[axis] + t * (q.uv[axis+2] - q.uv[axis]) - (i - 11) / 200.f) < 1e-6f);
        }
    }
}
''')

    def test_blit_coverage(self):
        harness = csrc.function(SRC, 'static uint32_t blit_margins(') + r'''
#include <string.h>
static VkExtent2D g_sext = {8, 6};
static int pixels[6][8], commands, g_letterbox_clear, in_pass;
static struct { int has_dynrender; } V;
static struct { VkRenderPass rp; } g_ov;
#define ov_fb(idx) ((VkFramebuffer)1)
#define barrier(cb, tgt, from, to) do { \
    if (to == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL) assert(!commands++ && from == VK_IMAGE_LAYOUT_UNDEFINED); \
    else assert(from == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL && to == VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL); \
} while (0)
#define vkCmdClearColorImage(cb, tgt, layout, color, count, range) clear(color)
#define vkCmdPipelineBarrier(cb, src, dst, flags, nm, m, nb, b, ni, i) order(i)
#define vkCmdBlitImage(cb, src, sl, dst, dl, count, region, filter) blit(region)
#define vkCmdBeginRendering(cb, info) do { assert((info)->pColorAttachments->loadOp == VK_ATTACHMENT_LOAD_OP_LOAD); in_pass = 1; } while (0)
#define vkCmdBeginRenderPass(cb, info, type) do { assert((info)->framebuffer); in_pass = 1; } while (0)
#define vkCmdClearAttachments(cb, na, a, nr, r) clear_margins(na, a, nr, r)
static void clear_margins(int count, const VkClearAttachment *color, uint32_t n, const VkClearRect *rects) {
    assert(in_pass && commands++ == 2 && count == 1 && n && n <= 4);
    assert(color->aspectMask == VK_IMAGE_ASPECT_COLOR_BIT && !color->colorAttachment);
    for (int i = 0; i < 4; i++) assert(color->clearValue.color.float32[i] == (i == 3));
    for (uint32_t i = 0; i < n; i++) {
        VkRect2D a = rects[i].rect;
        assert(!rects[i].baseArrayLayer && rects[i].layerCount == 1 && a.extent.width && a.extent.height);
        assert(a.offset.x >= 0 && a.offset.y >= 0 && a.offset.x + a.extent.width <= 8 && a.offset.y + a.extent.height <= 6);
        for (uint32_t y = 0; y < a.extent.height; y++) for (uint32_t x = 0; x < a.extent.width; x++) {
            int *pixel = &pixels[a.offset.y + y][a.offset.x + x];
            assert(*pixel == -1); // no double clear and no overlap with the blit
            *pixel = 0;
        }
    }
}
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
static void check(int dx, int dy, int dw, int dh, int ovon) {
    memset(pixels, 0xff, sizeof pixels); commands = in_pass = 0;
    VkImageLayout lay;
    VkImageView tview = VK_NULL_HANDLE;
    VkImage tgt = (VkImage)1;
    VkOffset3D offsets[2] = {{0, 0, 0}, {8, 6, 1}};
''' + csrc.between(SRC, '        barrier(cb, tgt, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);',
                   '            vkCmdBindPipeline(') + r'''
    }
    assert(in_pass == ovon);
    assert(commands == (dw == 8 && dh == 6 ? 2 : ovon && g_letterbox_clear ? 3 : 4));
    for (int y = 0; y < 6; y++) for (int x = 0; x < 8; x++) {
        int inside = x >= dx && x < dx + dw && y >= dy && y < dy + dh;
        assert(pixels[y][x] == (inside ? 1 + 8*y + x : 0));
    }
}
int main(void) {
    // All positive subrectangles, including a gamepad band, odd rounding and all four margins.
    for (g_letterbox_clear = 0; g_letterbox_clear <= 1; g_letterbox_clear++)
        for (int pass = 0; pass < 3; pass++) {
            V.has_dynrender = pass == 2;
            for (int y = 0; y < 6; y++) for (int h = 1; h <= 6 - y; h++)
                for (int x = 0; x < 8; x++) for (int w = 1; w <= 8 - x; w++)
                    check(x, y, w, h, pass != 0);
        }
    VkClearRect r[4];
    assert(!blit_margins(r, g_sext, 0, 0, 0, 1));
    assert(!blit_margins(r, g_sext, -1, 0, 7, 5));
    assert(!blit_margins(r, g_sext, 1, 0, 8, 6));
    assert(blit_margins(r, (VkExtent2D){3168,1440}, 304,0,2560,1440) == 2);
    assert(r[0].rect.extent.width == 304 && r[1].rect.offset.x == 2864 && r[1].rect.extent.width == 304);
}
'''
        self.run_probe(harness)
