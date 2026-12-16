"""The two-stage replay's queue (nxnative/dm/android/gfx_vk_dq.c, DM_VK_MT_REPLAY): the real source compiled on the host with stand-in Vulkan entry points
and driven by two producer threads (as the replay thread and the present thread), against a recorder made slow at times. Every queued call must be made once,
in each producer's order, and every call that needs a drain (vkEndCommandBuffer, vkQueuePresentKHR) must find all the calls queued before it made. Long
phases with the recorder held fill the 32 MB ring, so the wrap and the full-ring wait run too. Each waiting mode of the queue runs once."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

HEADERS = csrc.REPO / 'nxnative/dm/third_party/vulkan-headers/include'


@unittest.skipUnless(sys.platform.startswith(('linux', 'darwin')) and (shutil.which('cc') or shutil.which('clang')), 'Linux or macOS with a C compiler')
class ReplayQueue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = csrc.read('nxnative/dm/android/gfx_vk_dq.c')
        cmds = re.search(r'#define DQ_CMDS\(X\) \\\n(.*?)\n#define DQ_SYNC', src, re.S)
        sync = re.search(r'#define DQ_SYNC\(X\) ([^\n]*)', src)
        if not cmds or not sync: raise csrc.CutError('gfx_vk_dq.c: DQ_CMDS / DQ_SYNC not found; update this test')
        cls.temp = tempfile.TemporaryDirectory(prefix='nx2a-vk-dq-'); cls.addClassCleanup(cls.temp.cleanup)
        d = Path(cls.temp.name)
        # the stand-in gfx_vk.h: the device's entry points as the variables gfx_vk.h declares, the log and die
        (d / 'gfx_vk.h').write_text(r'''
#define VK_NO_PROTOTYPES
extern int vk_secondary;
static int vk_perf_detail = 1;
static struct { unsigned long long submits, parts, lock_ns, lock_max, submit_ns, first_submit, last_submit; } vk_rperf;
#include <vulkan/vulkan_core.h>
#include <pthread.h>
#ifdef __APPLE__
// Darwin has no pthread spinlocks. Keep producer mutual exclusion in the host test.
typedef pthread_mutex_t pthread_spinlock_t;
#define pthread_spin_init(p, shared) pthread_mutex_init(p, NULL)
#define pthread_spin_lock pthread_mutex_lock
#define pthread_spin_unlock pthread_mutex_unlock
#define pthread_setname_np(thread, name) pthread_setname_np(name)
#endif
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define VKLOG(...) do { fprintf(stderr, "[vk] " __VA_ARGS__); fputc('\n', stderr); } while (0)
#define die(...) do { fprintf(stderr, "FATAL " __VA_ARGS__); abort(); } while (0)
#define STUB_CMDS(X) \
''' + cmds.group(1) + '\n#define STUB_SYNC(X) ' + sync.group(1) + r'''
#define STUB_DECL(f) PFN_##f f;
STUB_CMDS(STUB_DECL) STUB_SYNC(STUB_DECL)
STUB_DECL(vkCmdExecuteCommands) STUB_DECL(vkCreateCommandPool)
static struct { VkDevice dev; uint32_t qf; int fg_trace; } V;
static struct { PFN_vkCmdBindDescriptorBuffersEXT bind; PFN_vkCmdSetDescriptorBufferOffsetsEXT set; } vk_db;
''', encoding='utf-8')
        (d / 'gfx_vk_dq.c').write_text(src, encoding='utf-8')
        for inc in ('gfx_vk_access.inc', 'gfx_vk_capture.inc', 'gfx_vk_secondary.inc'):
            (d / inc).write_text(csrc.read('nxnative/dm/android/' + inc), encoding='utf-8')
        (d / 'vk_dq_experiments.c').write_text(csrc.read('tests/vk_dq_experiments.c'), encoding='utf-8')
        harness = r'''
#define _GNU_SOURCE
#include "gfx_vk_dq.c"
#include <assert.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
pthread_mutex_t g_vk_queue_mu = PTHREAD_MUTEX_INITIALIZER;
// a call's arguments carry (producer, sequence): the recorder's stand-ins check each producer's order and count what they made
enum { NPROD = 2 };
static uint64_t made[NPROD], vbmade;            // the recorder's counts (only it writes them)
static _Atomic uint64_t queued[NPROD];          // what each producer queued so far
static _Atomic int hold;                        // the recorder is held (a slow driver call)
static _Atomic uint64_t bad;
static void check(uint32_t prod, uint64_t seq) {
    if (prod >= NPROD || seq != made[prod]) { fprintf(stderr, "out of order: producer %u seq %llu, expected %llu\n", prod, (unsigned long long)seq, (unsigned long long)(prod < NPROD ? made[prod] : 0)); bad++; }
    made[prod < NPROD ? prod : 0]++;
    while (atomic_load(&hold)) usleep(1000);
}
static VKAPI_ATTR void VKAPI_CALL s_draw(VkCommandBuffer cb, uint32_t a, uint32_t b, uint32_t c, uint32_t e) { (void)cb; (void)e; check(a, (uint64_t)b << 32 | c); }
static VKAPI_ATTR void VKAPI_CALL s_vb(VkCommandBuffer cb, uint32_t first, uint32_t n, const VkBuffer *b, const VkDeviceSize *o) {
    (void)cb; (void)b; uint32_t prod = first >> 24;   // the offsets hold the sequence, the last one its complement: the copy of both arrays checked whole
    if (!n || o[n - 1] != ~o[0]) { fprintf(stderr, "vertex buffer arrays damaged (n %u)\n", n); bad++; return; }
    check(prod, o[0]); vbmade++;
}
// calls that drain: everything a producer queued before must have been made
static VKAPI_ATTR VkResult VKAPI_CALL s_end(VkCommandBuffer cb) {
    uint32_t prod = (uint32_t)(uintptr_t)cb; uint64_t q = atomic_load(&queued[prod]);
    if (made[prod] < q) { fprintf(stderr, "drain: producer %u had %llu queued, %llu made\n", prod, (unsigned long long)q, (unsigned long long)made[prod]); bad++; }
    return VK_SUCCESS;
}
static VKAPI_ATTR VkResult VKAPI_CALL s_present(VkQueue q, const VkPresentInfoKHR *pi) { (void)pi; return s_end((VkCommandBuffer)q); }
static void put_call(uint32_t prod, uint64_t seq) {   // the next call of a producer: a draw or a vertex-buffer bind with 1-40 buffers
    VkCommandBuffer cb = (VkCommandBuffer)(uintptr_t)prod;
    if (seq % 7 == 3) {
        uint32_t n = 2 + (uint32_t)(seq % 39); VkBuffer b[40] = {0}; VkDeviceSize o[40];
        for (uint32_t i = 0; i < n; i++) o[i] = seq;
        o[n - 1] = ~seq;
        atomic_fetch_add(&queued[prod], 1);
        vkCmdBindVertexBuffers(cb, prod << 24, n, b, o);
    } else { atomic_fetch_add(&queued[prod], 1); vkCmdDraw(cb, prod, (uint32_t)(seq >> 32), (uint32_t)seq, 0); }
}
static uint64_t N0, N1;
static void *release_main(void *a) { (void)a; usleep(200000); atomic_store(&hold, 0); return NULL; }
static void *present_main(void *a) {   // the present thread: a few calls and a present every so often
    (void)a;
    for (uint64_t i = 0; i < N1; i++) { put_call(1, i); if (i % 50 == 49) { vkQueuePresentKHR((VkQueue)(uintptr_t)1, NULL); usleep(200); } }
    vkQueuePresentKHR((VkQueue)(uintptr_t)1, NULL);
    return NULL;
}
// The producer records the next part while the worker owns the previous
// buffers. Every driver call below must finish before the final fence submit.
static int order, mode;
#define CB(i) ((VkCommandBuffer)(uintptr_t)(i))
static VkResult VKAPI_CALL part_end(VkCommandBuffer cb) {
    if (cb == CB(2)) { assert(!order++); return mode == 1 ? VK_ERROR_OUT_OF_HOST_MEMORY : VK_SUCCESS; }
    if (cb == CB(1)) { assert(order++ == 1); return VK_SUCCESS; }
    if (cb == CB(3)) { assert(order++ == (mode == 1 ? 2 : 4)); return VK_SUCCESS; }
    assert(cb == CB(4) && order++ == (mode == 1 ? 4 : 7)); return VK_SUCCESS;
}
static VkResult VKAPI_CALL part_begin(VkCommandBuffer cb, const VkCommandBufferBeginInfo *bi) {
    int first = cb == CB(3);
    assert(first || cb == CB(4));
    assert(order++ == (mode == 1 ? (first ? 1 : 3) : (first ? 3 : 6)));
    assert(bi->flags == VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT); return VK_SUCCESS;
}
static VkResult VKAPI_CALL part_submit(VkQueue q, uint32_t n, const VkSubmitInfo *si, VkFence fence) {
    assert(pthread_mutex_trylock(&g_vk_queue_mu) != 0);
    assert(n == 1 && !si->waitSemaphoreCount);
    if (fence) {
        assert(order++ == (mode == 1 ? 5 : 8));
        assert(si->signalSemaphoreCount == 1 && si->commandBufferCount == (mode == 1 ? 0u : 1u));
        return VK_SUCCESS;
    }
    assert(!si->signalSemaphoreCount && !si->pNext && mode != 1);
    if (si->commandBufferCount == 2) {
        assert(order++ == 2 && si->pCommandBuffers[0] == CB(1) && si->pCommandBuffers[1] == CB(2));
    } else assert(order++ == 5 && si->commandBufferCount == 1 && si->pCommandBuffers[0] == CB(3));
    return mode == 2 ? VK_ERROR_OUT_OF_DEVICE_MEMORY : mode == 3 ? VK_ERROR_DEVICE_LOST : VK_SUCCESS;
}
static void *concurrent_present(void *unused) {
    vk_dq_before_queue();
    pthread_mutex_lock(&g_vk_queue_mu);
    vkQueuePresentKHR((VkQueue)(uintptr_t)1, NULL);
    pthread_mutex_unlock(&g_vk_queue_mu);
    return NULL;
}
static int async_test(void) {
    setenv("DM_VK_DQ_PARTS", "1", 1);
    vkBeginCommandBuffer = part_begin; vkEndCommandBuffer = part_end; vkQueueSubmit = part_submit;
    V.fg_trace = 1;
    vk_dq_init(); assert(vk_dq_async_parts);
    for (int i=0; i<128; i++) {
        order = 0;
        vk_dq_part(NULL, CB(2), CB(1), CB(3));
        pthread_t pt; pthread_create(&pt, NULL, concurrent_present, NULL);
        vk_dq_part(NULL, CB(3), NULL, CB(4));
        vkEndCommandBuffer(CB(4));
        int drop = vk_dq_finish_parts();
        assert(drop == (mode == 1));
        VkCommandBuffer final = CB(4);
        VkSemaphore timeline = (VkSemaphore)1;
        VkSubmitInfo si = {VK_STRUCTURE_TYPE_SUBMIT_INFO, NULL, 0, NULL, NULL, drop ? 0u : 1u, &final, 1, &timeline};
        vk_dq_before_queue();
        pthread_mutex_lock(&g_vk_queue_mu);
        vkQueueSubmit(NULL, 1, &si, (VkFence)1);
        pthread_mutex_unlock(&g_vk_queue_mu);
        pthread_join(pt,NULL);
        assert(order == (drop ? 6 : 9));
    }
    assert(vk_rperf.parts == (mode == 1 ? 0 : 256));
    assert((vk_rperf.first_submit != 0) == (mode != 1));
    assert(vk_rperf.last_submit >= vk_rperf.first_submit);
    return 0;
}
#include "vk_dq_experiments.c"
static void check_spin_budget(void) {
    unsigned streak = 0;
    const uint64_t budgets[] = {50000, 50000, 25000, 12500, 6250, 3125};
    for (int i = 0; i < 6; i++) {
        assert(spin_budget(streak) == budgets[i]);
        streak = spin_observe(streak, 1, 2 * SPIN_NS);
    }
    assert(!spin_observe(streak, 0, 3 * SPIN_NS)); // descheduled during a hit
    assert(!spin_observe(streak, 1, 2 * SPIN_NS - 1));
    for (; streak < 65; streak++) assert(spin_budget(streak) == (streak % 16 ? 3125 : SPIN_NS));
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "experiments")) return experiments();
    (void)argc; N0 = strtoull(argv[1], NULL, 10); N1 = N0 / 20;
    setenv("DM_VK_MT_REPLAY", "1", 1);
    vkCmdDraw = s_draw; vkCmdBindVertexBuffers = s_vb; vkEndCommandBuffer = s_end; vkQueuePresentKHR = s_present;
    if (argc == 3) { mode = atoi(argv[2]); return async_test(); }
    vk_dq_init();
    check_spin_budget();
    const char *batch = getenv("DM_VK_DQ_BATCH");
    assert(dq_batch == (batch ? (unsigned)atoi(batch) : 8u));
    const char *adaptive = getenv("DM_VK_DQ_ADAPTIVE_SPIN");
    assert(adaptive_spin == (!g_spin && (!adaptive || !strcmp(adaptive, "1"))));
    vk_dq_replay_scope(1,1);
    // An unpublished record reserves the producer lock, not a place in this drain.
    pthread_spin_lock(&g_pl);
    vk_dq_drain();
    pthread_spin_unlock(&g_pl);
    assert(!vk_dq_wait_ns());
    vk_dq_report();   /* the first call only notes the time */
    assert(vkCmdDraw != s_draw && vkEndCommandBuffer != s_end);   /* the wrappers are in */
    pthread_t pt; pthread_create(&pt, NULL, present_main, NULL);
    struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
    for (uint64_t i = 0; i < N0; i++) {
        put_call(0, i);
        if (i % 128 == 127) vkEndCommandBuffer((VkCommandBuffer)(uintptr_t)0);   // a cut
        if (i == N0 / 3 || i == 2 * N0 / 3) {   // a long-held recorder (released by another thread after 200 ms): the ring fills (32 MB) and the producer waits for room
            atomic_store(&hold, 1); pthread_t rt; pthread_create(&rt, NULL, release_main, NULL);
            for (uint64_t j = 0; j < 800000; j++) put_call(0, ++i);
            pthread_join(rt, NULL);
        }
        if (i % 20000 == 0) usleep(300);   // gaps, as between frames: the recorder goes idle and sleeps
    }
    vkEndCommandBuffer((VkCommandBuffer)(uintptr_t)0);
    pthread_join(pt, NULL);
    assert(vk_dq_wait_ns() > 0 && vk_dq_wait_ns() <= atomic_load(&g_ns_drain));
    assert(dq_sites[DQ_SPLIT][DQ_END].ns == vk_dq_wait_ns());
    assert(!dq_sites[DQ_SPLIT][DQ_PRESENT].waits && !dq_sites[DQ_EXTERNAL][DQ_END].waits);
    assert(dq_sites[DQ_EXTERNAL][DQ_PRESENT].ns + vk_dq_wait_ns() == atomic_load(&g_ns_drain));
    vk_dq_replay_scope(1,0); assert(dq_scope == DQ_REPLAY);
    vk_dq_replay_scope(0,0); assert(dq_scope == DQ_EXTERNAL);
    vk_dq_report();
    clock_gettime(CLOCK_MONOTONIC, &t1);
    printf("made %llu + %llu (%llu vertex binds), %llu drains, %.2f s\n", (unsigned long long)made[0], (unsigned long long)made[1], (unsigned long long)vbmade,
           (unsigned long long)g_dq_drains, (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) / 1e9);
    if (made[0] != atomic_load(&queued[0]) || made[1] != atomic_load(&queued[1])) { fprintf(stderr, "lost calls\n"); return 2; }
    return bad ? 1 : 0;
}
'''
        c = d / 'test.c'; c.write_text(harness, encoding='utf-8'); cls.exe = d / 'test'
        cc = shutil.which('cc') or shutil.which('clang')
        r = subprocess.run([cc, '-std=gnu11', '-O2', '-pthread', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unused-function', '-I', str(d), '-I', str(HEADERS),
                            str(c), '-o', str(cls.exe)], capture_output=True, text=True)
        if r.returncode: raise AssertionError(r.stderr)

    def run_mode(self, env):
        e = dict(os.environ)
        for key in ('DM_VK_DQ_BATCH', 'DM_VK_DQ_SPIN', 'DM_VK_DQ_ADAPTIVE_SPIN'): e.pop(key, None)
        e.update(env)
        r = subprocess.run([str(self.exe), '3000000'], capture_output=True, text=True, timeout=120, env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-4000:])
        self.assertIn('made ', r.stdout)
        self.assertIn('replay queue per frame', r.stderr)
        self.assertIn('scope=split site=end', r.stderr)
        return r.stdout

    def test_experiments(self):
        r = subprocess.run([str(self.exe), 'experiments'], capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_early_submit_order_and_failures(self):
        for mode in range(4):
            with self.subTest(mode=mode):
                r = subprocess.run([str(self.exe), '0', str(mode)], cwd=self.temp.name,
                                   capture_output=True, text=True, timeout=15)
                if mode < 2:
                    self.assertEqual(r.returncode, 0, r.stderr)
                else:
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn('FATAL [vk] recorder vkQueueSubmit (part)', r.stderr)

    def test_every_call_made_in_order_sleeping(self):
        self.run_mode({})

    def test_unbatched_publication(self):
        self.run_mode({'DM_VK_DQ_BATCH': '0'})

    def test_unaligned_batch_and_partial_drains(self):
        self.run_mode({'DM_VK_DQ_BATCH': '17', 'DM_VK_DQ_ADAPTIVE_SPIN': '0'})

    def test_adaptive_waits_with_batched_publication(self):
        self.run_mode({'DM_VK_DQ_BATCH': '8', 'DM_VK_DQ_ADAPTIVE_SPIN': '1'})

    def test_every_call_made_in_order_spinning(self):
        self.run_mode({'DM_VK_DQ_SPIN': '1', 'DM_VK_DQ_ADAPTIVE_SPIN': '1'})


if __name__ == '__main__':
    unittest.main()
