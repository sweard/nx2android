"""Exercise the GPU backing spans and service allocations used by field checkpoints."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc

ANDROID = csrc.REPO / 'nxnative/dm/android'


@unittest.skipUnless(shutil.which('cc') and sys.platform != 'win32', 'requires a POSIX C compiler')
class CheckpointResources(unittest.TestCase):
    def run_c(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'probe'
            subprocess.run(['cc', '-std=gnu11', '-I', str(ANDROID), '-x', 'c', '-', '-pthread', '-lz',
                            '-o', str(exe)], input=source, text=True, check=True)
            subprocess.run([exe], check=True)

    def test_renderer_event_layouts_survive_cold_restore(self):
        audren = csrc.read('nxnative/dm/host/hle_audren.c')
        renderer = (ANDROID / 'checkpoint/audio_renderer.inc').read_text()
        self.run_c(r'''
#include "checkpoint_io.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#define LOG(...) ((void)0)
enum { CQ = 4, FRAME_MAX = 8, RS_T = 6 };
typedef struct { struct { uint64_t pc, x[31]; } cpu; uint32_t handle; } dm_checkpoint_wait_cpu;
static dm_checkpoint_wait_cpu audio_entry;
static int g_ev_layout, g_cq_n[CQ], rs_buf[2 * (RS_T - 1)];
static uint32_t rs_pos;
static _Atomic uint32_t g_open, g_cq_head, g_cq_tail;
static int16_t g_cq[CQ][FRAME_MAX * 2];
static void *g_handle[2], *g_render_tt;
static uint64_t guest[128];
static int dm_checkpoint_memory_committed(uint64_t a, size_t n) {
    return n <= sizeof guest && a - (uintptr_t)guest <= sizeof guest - n;
}
#define dm_checkpoint_audio_range dm_checkpoint_memory_committed
#define dm_checkpoint_wait_cpu_supported(p) 0
#define objmap_get(p) NULL
#define objmap_put(p, v) ((void)0)
#define module_of(p) NULL
static void render_main(void) {}
''' + csrc.between(audren, 'static uint8_t g_ev_st0', 'static void ev_check(')
            + renderer.split('#include "services.h"', 1)[1] + r'''
int main(void) {
    FILE *f = tmpfile(); assert(f);
    const int fd = fileno(f);
    uint8_t *ev = (uint8_t *)&guest[8];
    guest[8] = guest[9] = (uintptr_t)ev;
    ev[0x12] = 1; ev[0x13] = 1;
    dm_checkpoint_wait_cpu worker = {0};
    for (int layout = 0; layout <= 3; ++layout) {
        g_open = 1; g_ev_layout = layout; g_render_tt = guest; audio_entry.handle = 42;
        guest[0] = (uintptr_t)ev;
        g_handle[1] = layout == 2 ? (void *)guest : ev;
        g_ev_st0 = ev[0x28] = layout == 3 ? 2 : 1;
        memcpy(g_ev_fix0, ev + 0x11, sizeof g_ev_fix0);
        assert(!dm_checkpoint_renderer(fd, 0, NULL));
        g_ev_layout = g_open = g_ev_st0 = 0; memset(g_ev_fix0, 0, sizeof g_ev_fix0);
        g_handle[1] = NULL; audio_entry.handle = 0;
        assert(!dm_checkpoint_renderer(fd, 1, &worker));
        assert(g_open && g_ev_layout == layout && worker.handle == 42);
        if (layout != 2) continue;
        assert(ev_alive(ev));
        ev[0x12] ^= 1;
        assert(!ev_alive(ev) && dm_checkpoint_renderer(fd, 0, NULL) == -ENOTSUP);
        ev[0x12] ^= 1;
        guest[0] = 8; // stale pointer from an old process
        assert(dm_checkpoint_renderer(fd, 1, &worker) == -ESTALE);
        assert(dm_checkpoint_renderer(fd, 0, NULL) == -ENOTSUP);
    }
    fclose(f);
    return 0;
}
''')

    def test_shader_key_checkpoint_restores_serials_and_pending_controls(self):
        nvn = (ANDROID.parent / 'gfx/nvn/hle_nvn.c').read_text()
        timeline = (ANDROID / 'checkpoint/graphics_timeline.inc').read_text()
        self.run_c(r'''
#include "checkpoint_io.h"
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define LOG(...) ((void)0)
#define MAGIC(a,b,c,d) 0x474f5250
#define KERN_SUCCESS 0
typedef uintptr_t vm_address_t;
typedef size_t vm_size_t;
typedef struct { uint32_t magic; uint64_t serial; } prog_t;
static prog_t guest = {MAGIC('P','R','O','G'), 19}, copy;
#define mach_task_self() 0
static int vm_read_overwrite(int task, uintptr_t addr, size_t size, uintptr_t dst, size_t *got) {
    if ((addr != (uintptr_t)&guest && addr != (uintptr_t)&copy) || size != sizeof guest) return -1;
    memcpy((void *)dst, (void *)addr, size); *got = size; return 0;
}
static uint64_t g_nvn_serial;
''' + csrc.between(nvn, 'enum { PK_CAP', 'static void pk_log_gone(') + csrc.function(
            timeline, 'static int checkpoint_program_keys(') + r'''
static void cold_start(void) {
    for (unsigned i = 0; i < g_pk_n; ++i)
        for (int stage = 0; stage < 6; ++stage) free(g_pk[i].ctl[stage]);
    memset(g_pk_bucket, 0, sizeof g_pk_bucket);
    g_nvn_serial = g_pk_n = g_pk_nctl = g_pk_head = g_pk_tail = 0;
}
int main(void) {
    FILE *file = tmpfile(); assert(file);
    checkpoint_stream io = {.fd = fileno(file)};
    uint64_t gone = 0;
    pk_rec *first = pk_new(10, &gone);
    pk_rec *second = pk_new(20, &gone);
    first->ok = 2; memcpy(first->key[1], "stageone", 8);
    first->ctl[0] = calloc(1, 0x760); assert(first->ctl[0]);
    uint32_t len = 0x760; memcpy(first->ctl[0] + 0x20, &len, 4);
    first->ctl[0][0x75f] = 91; g_pk_nctl = 1;
    pk_front(first); g_nvn_serial = 24;
    assert(!checkpoint_program_keys(&io, 0));
    cold_start();
    io = (checkpoint_stream){.fd = fileno(file), .loading = 1};
    assert(!checkpoint_program_keys(&io, 0));
    first = pk_find(10); second = pk_find(20);
    assert(first == &g_pk[g_pk_head-1] && second == &g_pk[g_pk_tail-1]);
    assert(g_nvn_serial == 24 && g_pk_nctl == 1 && first->ctl[0][0x75f] == 91);
    assert(first->ok == 2 && !memcmp(first->key[1], "stageone", 8));
    cold_start();
    io = (checkpoint_stream){.fd = fileno(file)};
    copy = guest; uint64_t second_addr = (uintptr_t)&copy;
    uint64_t legacy[] = {24, 2, (uintptr_t)&guest};
    uint8_t keys[49] = {42}; keys[48] = 1;
    assert(!checkpoint_io(&io, legacy, sizeof legacy) && !checkpoint_io(&io, keys, sizeof keys));
    keys[8] = 43; keys[48] = 2;
    assert(!checkpoint_io(&io, &second_addr, sizeof second_addr) && !checkpoint_io(&io, keys, sizeof keys));
    io = (checkpoint_stream){.fd = fileno(file), .loading = 1};
    assert(!checkpoint_program_keys(&io, 1));
    assert(pk_find(19)->ok == 3 && pk_find(19)->key[0][0] == 42 && pk_find(19)->key[1][0] == 43);
    cold_start();
    guest.magic = 0;
    io = (checkpoint_stream){.fd = fileno(file), .loading = 1};
    assert(checkpoint_program_keys(&io, 1) == -EBADMSG && !g_pk_n);
    fclose(file);
    return 0;
}
''')

    def test_vsync_event_checkpoint(self):
        waits = (ANDROID / 'checkpoint_wait.inc').read_text()
        self.run_c(r'''
#include "checkpoint_wait.h"
#include "checkpoint_io.h"
#include <assert.h>
#include <stddef.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
enum { MAX_H = 10, O_EVENT_W = 1, O_EVENT_R = 2 };
typedef struct { unsigned refs, signaled; } event_t;
static struct { unsigned type; event_t *obj; } g_h[MAX_H];
static struct { void *ev; uint32_t wh, rh; } g_se[512];
static int g_nse;
static pthread_mutex_t G = PTHREAD_MUTEX_INITIALIZER, g_se_lock = PTHREAD_MUTEX_INITIALIZER;
#define G_lock() pthread_mutex_lock(&G)
static uintptr_t source;
static int hle_is_vsync_event(void *p) { return (uintptr_t)p == source; }
static int checkpoint_guest_bytes(uint64_t p, uint64_t n) { return p && n == 1; }
''' + csrc.between(waits, 'typedef struct { uint32_t owner, type, signaled;', 'static int checkpoint_guest_pc(') + r'''
int main(void) {
    for (int modern = 0; modern <= 1; ++modern) {
        FILE *f = tmpfile(); assert(f);
        int fd = fileno(f);
        event_t a = {2, 1}, b = {2, 0};
        g_h[1] = (typeof(*g_h)){O_EVENT_W, &a}; g_h[2] = (typeof(*g_h)){O_EVENT_R, &a};
        g_h[3] = (typeof(*g_h)){O_EVENT_W, &b}; g_h[4] = (typeof(*g_h)){O_EVENT_R, &b};
        g_se[0] = (typeof(*g_se)){(void *)256, 0x1001, 0x1002};
        g_se[1] = (typeof(*g_se)){(void *)512, 0x1003, 0x1004};
        g_nse = 2; source = modern ? 512 : 0;
        assert(!dm_checkpoint_events_save(fd));
        char magic[8]; assert(pread(fd, magic, 8, 0) == 8);
        assert(!memcmp(magic, modern ? "NX2AEV2" : "NX2AEV1", 8));
        memset(g_h, 0, sizeof g_h); g_nse = 0;
        dm_checkpoint_vsync_events v = {.count = 5};
        assert(!dm_checkpoint_events_restore(fd, &v));
        assert(g_nse == 2 && v.count == (unsigned)modern);
        if (modern) assert(v.events[0] == (void *)512);
        assert(g_h[1].obj == g_h[2].obj && g_h[3].obj == g_h[4].obj);
        free(g_h[1].obj); free(g_h[3].obj);
        memset(g_h, 0, sizeof g_h); g_nse = 0;
        if (modern) {
            checkpoint_events table;
            assert(pread(fd, &table, sizeof table, 0) == sizeof table);
            table.vsync[1] = 2;  // Unknown producer, even with a valid checksum.
            uint32_t sum = crc32(0, (const void *)&table, sizeof table);
            assert(pwrite(fd, &table, sizeof table, 0) == sizeof table);
            assert(pwrite(fd, &sum, sizeof sum, sizeof table) == sizeof sum);
            assert(dm_checkpoint_events_restore(fd, &v) == -EBADMSG && !g_nse && !g_h[1].obj);
        }
        fclose(f);
    }
}
''')

    def test_restored_wait_exposes_original_guest_gate_until_return(self):
        waits = (ANDROID / 'checkpoint_wait.inc').read_text()
        self.run_c(r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
typedef struct { struct { uint64_t sp, pc, x[31]; } cpu; unsigned svc; } dm_checkpoint_wait_cpu;
typedef struct { dm_checkpoint_wait_cpu *checkpoint_retry_cpu; } thr_t;
typedef struct { char *base; } module_t;
static char text[16];
static uint64_t gate[102];
static module_t module = {text};
static thr_t thread;
static pthread_mutex_t G = PTHREAD_MUTEX_INITIALIZER;
#define G_lock() pthread_mutex_lock(&G)
static int active, wait_result;
static thr_t *cur(void) { return &thread; }
static int dm_checkpoint_cpu_ready(unsigned svc) { return 0; }
static int checkpoint_attach_thread(dm_checkpoint_wait_cpu *s) { return 0; }
static module_t *module_of(void *pc) { return pc == text + 12 ? &module : NULL; }
static void thr_svc_enter(uint64_t *regs, uint64_t pc) {
    assert(!active && regs == gate && pc == 8); active = 1;
}
static int dm_checkpoint_wait_finish(uint64_t *regs) {
    assert(active && thread.checkpoint_retry_cpu->cpu.x == regs);
    return wait_result;
}
static void thr_svc_leave(void) { assert(active && !thread.checkpoint_retry_cpu); active = 0; }
''' + csrc.function(waits, 'int dm_checkpoint_wait_cpu_finish(') + r'''
int main(void) {
    dm_checkpoint_wait_cpu s = {.cpu = {.pc = (uintptr_t)(text + 12), .sp = (uintptr_t)(gate + 102)}};
    assert(!dm_checkpoint_wait_cpu_finish(&s) && !active);
    wait_result = -EINVAL;
    assert(dm_checkpoint_wait_cpu_finish(&s) == -EINVAL && !active);
}
''')

    def test_module_section_round_trips_frame_step_state(self):
        modules = (ANDROID / 'checkpoint_modules.inc').read_text()
        self.run_c(r'''
#include "checkpoint_io.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
typedef struct { char magic[8]; unsigned count; uintptr_t base; } modules_header;
typedef struct { uint8_t *base; size_t fps_state_off; } module_t;
static modules_header arena = {.magic = "NX2AMD2", .count = 1, .base = 1};
static module_t g_mod[1];
static struct { void *initial; } tracked[1] = {{(void *)1}};
static int module_changes(checkpoint_stream *s, unsigned i, int apply) {
    (void)s; (void)i; (void)apply;
    return 0;
}
''' + csrc.between(modules, 'enum { CHECKPOINT_FPS_BYTES', '\n\ntypedef struct') + '\n'
                    + csrc.function(modules, 'static int modules_io(') + r'''
int main(void) {
    uint8_t image[0x40 + CHECKPOINT_FPS_BYTES] = {0};
    g_mod[0] = (module_t){image, 0x40};
    uint8_t expected[CHECKPOINT_FPS_BYTES];
    for (size_t i = 0; i < sizeof expected; ++i) expected[i] = i + 1;
    memcpy(image + 0x40, expected, sizeof expected);
    FILE *file = tmpfile();
    assert(file);
    int fd = fileno(file);
    assert(!modules_io(fd, 0, 0));
    memset(image + 0x40, 0, sizeof expected);
    assert(!modules_io(fd, 1, 0) && image[0x40] == 0);
    uint8_t bad = 0;
    assert(pwrite(fd, &bad, 1, sizeof arena) == 1);
    assert(modules_io(fd, 1, 0) == -EBADMSG && image[0x40] == 0);
    assert(pwrite(fd, expected, 1, sizeof arena) == 1);
    assert(!modules_io(fd, 1, 1) && image[0x3f] == 0);
    assert(!memcmp(image + 0x40, expected, sizeof expected));
    fclose(file);
}
''')

    def test_audio_output_can_append_after_reclaiming_restored_buffers(self):
        audio = csrc.read('nxnative/dm/host/hle_audio.c')
        checkpoint = (ANDROID / 'checkpoint/audio_outputs.inc').read_text()
        self.run_c(r'''
#include "checkpoint_io.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#define DM_MANUAL_CHECKPOINT 1
#define __ANDROID__ 1
#define HLE_FORCE(symbol, reason, result, name, ...) static result name(__VA_ARGS__)
#define LOG(...) ((void)0)
typedef void *AudioUnit;
typedef void *dispatch_semaphore_t;
''' + csrc.between(audio, 'enum { FMT_PCM16', '// Registry of open outputs') + r'''
#define AOMAX 1
typedef struct { unsigned char *base; size_t data_off, size; } module_t;
static module_t *module_of(const void *p) { (void)p; return NULL; }
static int dm_checkpoint_memory_committed(uint64_t address, size_t size) { return address && size; }
static aout output;
static aout *checkpoint_pulls[AOMAX];
static aout *objmap_get(const void *key) { return key == output.checkpoint_key ? &output : NULL; }
static aout *ao(const void *key) { assert(objmap_get(key)); return &output; }
static int au_open_at(void *key, void *event, const char *name, const uint8_t *param, void *lr) {
    (void)name; (void)param; (void)lr;
    memset(&output, 0, sizeof output);
    assert(!pthread_mutex_init(&output.m, NULL));
    output.checkpoint_key = key;
    output.event = event;
    output.ch = 6;
    return 0;
}
static void au_start_at(void *key, void *lr) { (void)lr; atomic_store(&ao(key)->state, STATE_STARTED); }
''' + csrc.function(audio, 'HLE_FORCE("_ZN2nn5audio20AppendAudioOutBuffer')
                    + csrc.function(audio, 'HLE_FORCE("_ZN2nn5audio25GetReleasedAudioOutBuffer')
                    + csrc.between(checkpoint, '// Guest-owned AudioOuts only.', 'void dm_checkpoint_report_audio') + r'''
static void check_queue(unsigned released, unsigned queued) {
    uint32_t key;
    int16_t pcm[4] = {100, -100, 200, -200};
    gbuf buffers[QMAX + 1];
    FILE *file = tmpfile();
    assert(file);
    assert(!au_open_at(&key, NULL, NULL, NULL, NULL));
    for (unsigned i = 0; i <= released + queued; ++i) {
        buffers[i] = (gbuf){pcm, sizeof pcm, sizeof pcm};
        if (i < released + queued) assert(h_au_Append(&key, &buffers[i]));
        if (i < released) output.rel[i] = &buffers[i];
    }
    atomic_store(&output.q_head, released);
    atomic_store(&output.rel_tail, released);
    output.pos = queued ? sizeof pcm[0] : 0;
    checkpoint_pulls[0] = &output;
    int fd = fileno(file);
    assert(!dm_checkpoint_audio_outputs(fd, 0));
    pthread_mutex_destroy(&output.m);
    output.checkpoint_key = NULL;
    assert(!dm_checkpoint_audio_outputs(fd, 1));
    assert(output.pos == (queued ? sizeof pcm[0] : 0));
    unsigned head = atomic_load(&output.q_head);
    for (unsigned i = 0; i < queued; ++i)
        assert(output.q[(head + i) % QMAX].b == &buffers[released + i]);
    if (released + queued == QMAX) assert(!h_au_Append(&key, &buffers[QMAX]));
    for (unsigned i = 0; i < released; ++i) assert(h_au_Released(&key) == &buffers[i]);
    assert(!h_au_Released(&key));
    assert(h_au_Append(&key, &buffers[released + queued]));
    assert(output.q[(head + queued) % QMAX].b == &buffers[released + queued]);
    pthread_mutex_destroy(&output.m);
    fclose(file);
}

int main(void) {
    unsetenv("DM_AUDIO_DUMP");
    check_queue(3, 0); // NX2AAU1: the released ring is populated and playback has drained.
    check_queue(3, 2); // NX2AAU2: rebase pending buffers and retain the partial block position.
    check_queue(QMAX - 2, 2); // Full before reclaiming, with the next append wrapping the ring.
}
''')

    def test_spin_continuation_only_accepts_the_registered_post_pop_branch(self):
        hle = (ANDROID.parent / 'host/hle.c').read_text()
        self.run_c(r'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define OBS_MAX 64
#define die(...) abort()
''' + csrc.between(hle, 'enum { G_SVC', 'uint64_t svc_dispatch')
                    + csrc.function(hle, 'int dm_checkpoint_spin_continuation(') + r'''
int main(void) {
    gate_register(0x8000, "spin", 0, 0x2000);
    gate_register(0x9000, "svc", 0x18, 0x3000);
    assert(dm_checkpoint_spin_continuation(0x8004));
    assert(!dm_checkpoint_spin_continuation(0x8000));
    assert(!dm_checkpoint_spin_continuation(0x8005));
    assert(!dm_checkpoint_spin_continuation(0x9004));
    assert(!dm_checkpoint_spin_continuation(0xa004));
}
''')

    def test_scratch_mount_aliases_share_one_backing_tree(self):
        files = (ANDROID / 'checkpoint_files.inc').read_text()
        self.run_c(r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { const char *dir; char commit[32]; int ro; } mount_t;
static const char *envdir(const char *key, const char *rel, char *buf, size_t n) {
    (void)key; (void)rel; (void)buf; (void)n; return "/test/temp";
}
static const char *cache_dir(int index, char *buf, size_t n) {
    snprintf(buf, n, "/test/temp_cache%d", index);
    return buf;
}
''' + csrc.between(files, 'typedef struct {\n    char name[32];', 'static int checkpoint_scratch_mount')
                    + csrc.function(files, 'static int checkpoint_scratch_mount(')
                    + csrc.function(files, 'static int checkpoint_scratch_first(') + r'''
int main(void) {
    checkpoint_mount entries[3] = {0};
    assert(checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp"}, &entries[0]));
    assert(checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp_cache0"}, &entries[1]));
    assert(checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp_cache0"}, &entries[2]));
    assert(entries[0].kind == field_temp && entries[1].kind == field_cache);
    assert(checkpoint_scratch_first(entries, 0) && checkpoint_scratch_first(entries, 1));
    assert(!checkpoint_scratch_first(entries, 2));
    assert(checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp_cache1"}, &entries[2]));
    assert(checkpoint_scratch_first(entries, 2));
    assert(!checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp_cache00"}, &entries[2]));
    assert(!checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp_cache0/path"}, &entries[2]));
    assert(!checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp", .commit = "save"}, &entries[2]));
    assert(!checkpoint_scratch_mount(&(mount_t){.dir = "/test/temp", .ro = 1}, &entries[2]));
}
''')

    def test_service_buffer_spanning_slots(self):
        memory = (ANDROID / 'checkpoint_memory.inc').read_text()
        self.run_c(r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#define die(...) abort()
static uint8_t *g_as;
static int checkpoint_layout = 1;
''' + csrc.between(memory, 'enum { helper_offset', '// The game caches') + r'''
int main(void) {
    size_t arena = helper_offset + helper_stride * helper_slots;
    g_as = mmap(NULL, arena, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
    assert(g_as != MAP_FAILED);
    void *small, *work, *next, *reuse;
    assert(dm_checkpoint_service_alloc(helper_page, &small) == 1);
    assert(dm_checkpoint_service_alloc(0x47a000, &work) == 1);
    assert(dm_checkpoint_service_alloc(helper_page, &next) == 1);
    assert((uint8_t *)next == (uint8_t *)work + 5 * helper_stride);
    uintptr_t base = (uintptr_t)g_as, last = (uintptr_t)work + 0x47bfff;
    assert(in_helper(base, (uintptr_t)work, 0x47c000, helper_pages));
    assert(in_helper(base, last, 1, helper_pages) && !in_helper(base, last, 2, helper_pages));
    assert(dm_checkpoint_service_free(small));
    assert(dm_checkpoint_service_alloc(2 * helper_stride, &reuse) == 1);
    assert((uint8_t *)reuse == (uint8_t *)next + helper_stride);
    assert(dm_checkpoint_service_free(work) && !in_helper(base, last, 1, helper_pages));
    assert(dm_checkpoint_service_alloc(5 * helper_stride, &work) == 1 && work == small);
    munmap(g_as, arena);
}
''')

    def test_nested_buffers_crossing_chunk_boundary(self):
        pools = (ANDROID / 'checkpoint_pools.inc').read_text()
        self.run_c(r'''
#include "checkpoint_io.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#define ZC_CHUNK (256u << 20)
static uint64_t zc_chunk(void) { return ZC_CHUNK; }
static int dm_checkpoint_memory_committed(uint64_t lo, uint64_t size) { return lo && size; }
typedef struct { uint64_t base, end, lo, hi, boff; } vkpool_t;
''' + csrc.between(pools, 'typedef struct {\n    const vkpool_t *pool;', 'static pool_header pool_identity')
                    + csrc.function(pools, 'static int validate_pool_chunks')
                    + csrc.function(pools, 'static int hidden_pool_bytes') + r'''
int main(void) {
    size_t pg = getpagesize();
    pool_chunk d[] = {{pg, 9*pg, pg, 5*pg}, {pg, 9*pg, 5*pg, 9*pg},
                      {3*pg, 7*pg, 3*pg, 7*pg}, {4*pg, 6*pg, 4*pg, 6*pg}};
    assert(!validate_pool_chunks(d, 4));
    d[2].end = d[2].hi = 10*pg;
    assert(validate_pool_chunks(d, 4));  // partially overlapping logical pools
    d[2].end = d[2].hi = 7*pg;
    d[1].lo += pg;
    assert(validate_pool_chunks(d, 4));  // missing pages between chunks
    d[1].lo -= pg;
    pool_mapping map[4] = {0};
    vkpool_t live[4];
    FILE *backing[4], *section = tmpfile();
    assert(section);
    for (int i = 0; i < 4; ++i) {
        live[i] = (vkpool_t){d[i].base, d[i].end, d[i].lo, d[i].hi, pg};
        backing[i] = tmpfile();
        assert(backing[i]);
        size_t size = pg + d[i].hi - d[i].lo;
        assert(!ftruncate(fileno(backing[i]), size));
        void *v = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fileno(backing[i]), 0);
        assert(v != MAP_FAILED);
        memset(v, 11+i, size);
        munmap(v, size);
        map[i] = (pool_mapping){.pool = &live[i], .device = 1, .inode = 100+i};
    }
    checkpoint_mappings = map;
    checkpoint_mapping_count = 4;
    assert(shared_pool_vma(4*pg, 6*pg, pg, 1, 103));
    assert(!shared_pool_vma(3*pg, 7*pg, pg, 1, 102));  // grandchild owns the middle
    checkpoint_stream write = {.fd = fileno(section)};
    for (int i = 0; i < 4; ++i) {
        assert(!hidden_pool_bytes(&write, d, 4, i, &live[i], fileno(backing[i])));
        assert(!ftruncate(fileno(backing[i]), 0));
        assert(!ftruncate(fileno(backing[i]), pg + d[i].hi - d[i].lo));
    }
    assert(write.off == 6*pg);  // four pages behind the child, two behind the grandchild
    checkpoint_stream read = {.fd = fileno(section), .loading = 1};
    for (int i = 0; i < 4; ++i) {
        assert(!hidden_pool_bytes(&read, d, 4, i, &live[i], fileno(backing[i])));
        for (uint64_t a = d[i].lo; a < d[i].hi; a += pg) {
            unsigned char value;
            assert(pread(fileno(backing[i]), &value, 1, pg + a - d[i].lo) == 1);
            int hidden = i < 2 ? a >= 3*pg && a < 7*pg : i == 2 && a >= 4*pg && a < 6*pg;
            assert(value == (hidden ? 11+i : 0));
        }
        fclose(backing[i]);
    }
    assert(read.crc == write.crc && read.off == write.off);
    fclose(section);
}
''')
