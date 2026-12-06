// Included by hle_nvn.c for access to its private runtime state.
#include "services.h"
int dm_checkpoint_present_begin(int report_busy);
void dm_checkpoint_present_end(void);
int dm_checkpoint_present_ticket(uint64_t *value, int restore);

static uint64_t checkpoint_present_limit;

// The display queue was drained before capture. Its old window deadlines use
// the previous host's monotonic clock, which can start over after a reboot.
static void checkpoint_reset_window_pace(win_t *w) {
    if (!checkpoint_present_limit || !w->pace) return;
    for (int i = 0; i < w->ntex; ++i) {
        if (__atomic_load_n(&w->ticket[i], __ATOMIC_ACQUIRE) >= checkpoint_present_limit) return;
    }
    w->pace = 0;
    memset(w->avail, 0, sizeof w->avail);
}

// Replay has drained and guest threads are parked. Write oldest first so pk_new
// reconstructs the same eviction order, including deferred control-section copies.
static int checkpoint_program_keys(checkpoint_stream *io, int legacy) {
    uint64_t high = g_nvn_serial, count = g_pk_n;
    if (io->loading && count) return -EBUSY;
    int rc = checkpoint_io(io, &high, sizeof high);
    if (!rc) rc = checkpoint_io(io, &count, sizeof count);
    if (rc) return rc;
    if (high == UINT64_MAX) return -EBADMSG;
    if (count > PK_CAP) return -EFBIG;
    uint32_t index = g_pk_tail;
    for (uint64_t i = 0; i < count; ++i) {
        pk_rec *r = io->loading ? NULL : &g_pk[index - 1];
        uint64_t id = r ? r->serial : 0;
        if ((rc = checkpoint_io(io, &id, sizeof id))) return rc;
        if (legacy) {
            // GT2 and GT3 indexed keys by guest NVNprogram address. Guest memory
            // has already been restored. Read through the kernel to validate it.
            prog_t program;
            vm_size_t got = 0;
            if (vm_read_overwrite(mach_task_self(), id, sizeof program, (vm_address_t)&program, &got) != KERN_SUCCESS ||
                got != sizeof program || program.magic != MAGIC('P', 'R', 'O', 'G')) return -EBADMSG;
            id = program.serial;
        }
        if (!id || id > high) return -EBADMSG;
        if (io->loading) {
            uint64_t gone = 0;
            r = pk_find(id);
            if (r && !legacy) return -EBADMSG;
            if (!r) r = pk_new(id, &gone);
        }
        if (legacy) {
            // Two guest addresses may hold copies of one program. Its old
            // entries can describe different stages of the same serial.
            uint8_t keys[6][8], ok;
            if ((rc = checkpoint_io(io, keys, sizeof keys)) ||
                (rc = checkpoint_io(io, &ok, sizeof ok))) return rc;
            if (ok & ~63u) return -EBADMSG;
            for (int st = 0; st < 6; ++st) {
                if (!(ok & (1u << st))) continue;
                if ((r->ok & (1u << st)) && memcmp(r->key[st], keys[st], 8)) return -EBADMSG;
                memcpy(r->key[st], keys[st], 8);
            }
            r->ok |= ok;
            continue;
        }
        if ((rc = checkpoint_io(io, r->key, sizeof r->key)) ||
            (rc = checkpoint_io(io, &r->ok, sizeof r->ok))) return rc;
        if (r->ok & ~63u) return -EBADMSG;
        for (int st = 0; st < 6; ++st) {
            uint32_t len = 0;
            if (r->ctl[st]) {
                memcpy(&len, r->ctl[st] + 0x20, sizeof len);
                if (len < 0x760 || len > 0x880) len = 0x880;
            }
            if ((rc = checkpoint_io(io, &len, sizeof len))) return rc;
            if (!len) continue;
            if (len < 0x760 || len > 0x880 || (r->ok & (1u << st))) return -EBADMSG;
            if (io->loading) {
                r->ctl[st] = malloc(len);
                if (!r->ctl[st]) return -ENOMEM;
                ++g_pk_nctl;
            }
            if ((rc = checkpoint_io(io, r->ctl[st], len))) return rc;
            uint32_t own;
            memcpy(&own, r->ctl[st] + 0x20, sizeof own);
            if ((own >= 0x760 && own < 0x880 ? own : 0x880) != len) return -EBADMSG;
        }
        if (!io->loading) index = r->prev;
    }
    if (io->loading) g_nvn_serial = high;
    LOG("[snapshot] %s shader keys for %llu programs", io->loading ? "restored" : "captured", (unsigned long long)count);
    return 0;
}

// The capture gate has drained all jobs, Vulkan completions and presents.
// Keep their guest-visible numbering while using fresh physical Vulkan fences.
int dm_checkpoint_graphics_timeline(int fd, int restore) {
    struct { char magic[8]; uint64_t frame, jobs, device, ticket; } t = {
        .magic = "NX2AGT4", .frame = g_frame, .jobs = g_job_done,
        .device = NVN_FENCE_BASE + mtl_last_fence()
    };
    checkpoint_stream io = {.fd = fd, .loading = restore};
    int rc = restore ? 0 : dm_checkpoint_present_ticket(&t.ticket, 0);
    if (!rc) rc = checkpoint_io(&io, &t, sizeof t);
    int serial_keys = !memcmp(t.magic, "NX2AGT4", 8);
    int has_modes = serial_keys || !memcmp(t.magic, "NX2AGT3", 8);
    uint32_t dm_checkpoint_clip_modes(void);
    uint32_t modes = dm_checkpoint_clip_modes();
    if (!rc && has_modes) rc = checkpoint_io(&io, &modes, sizeof modes);
    if (!rc && (has_modes || !memcmp(t.magic, "NX2AGT2", 8))) rc = checkpoint_program_keys(&io, !serial_keys);
    else if (!rc && memcmp(t.magic, "NX2AGT1", 8)) rc = -EBADMSG;
    uint32_t expected = io.crc, sum = expected;
    if (!rc) rc = checkpoint_io(&io, &sum, sizeof sum);
    if (rc || !restore) return rc;
    if (sum != expected || modes > 3 ||
        ((t.frame | t.jobs | t.device | t.ticket) & ASYNC_FENCE) ||
        g_frame || g_job_enq || g_job_done) return -EBADMSG;
    if ((rc = dm_checkpoint_present_ticket(&t.ticket, 1))) return rc;
    checkpoint_present_limit = t.ticket + 1;
    if (has_modes) {
        mtl_set_origin_lower_left((modes >> 1) & 1);
        mtl_set_depth_zero(modes & 1);
    }
    g_frame = t.frame;
    g_job_enq = g_job_done = checkpoint_done_job = t.jobs;
    checkpoint_device_fence = t.device;
    LOG("[snapshot] restored graphics timeline: frame=%llu jobs=%llu device=%llu present=%llu",
        (unsigned long long)t.frame, (unsigned long long)t.jobs, (unsigned long long)t.device, (unsigned long long)t.ticket);
    return 0;
}

int dm_checkpoint_graphics_begin(int report_busy) {
    pthread_mutex_lock(&g_susp_mu);
    if (g_susp || g_inflight_api) {
        if (report_busy) LOG("[snapshot] graphics busy: lifecycle=%d in-flight API=%d", g_susp, g_inflight_api);
        pthread_mutex_unlock(&g_susp_mu);
        return -EBUSY;
    }
    g_susp |= 2;
    pthread_mutex_unlock(&g_susp_mu);

    int rc = -EBUSY;
    if (!pthread_mutex_trylock(&g_sub_mu)) {
        pthread_mutex_lock(&g_job_mu);
        int idle = !g_njob && g_job_done == g_job_enq;
        if (!idle && report_busy) LOG("[snapshot] replay pending: queued=%d", g_njob);
        pthread_mutex_unlock(&g_job_mu);
        if (idle) rc = dm_checkpoint_present_begin(report_busy);
        if (!rc) {
            // GPU idle precedes the completion worker's writes into guest
            // memory (reports, events and shadow-pool copies).
            if (mtl_wait(mtl_last_fence(), 1000000000ull)) return 0;
            dm_checkpoint_present_end();
            rc = -ETIMEDOUT;
        }
        pthread_mutex_unlock(&g_sub_mu);
    } else if (report_busy) LOG("[snapshot] submission mutex held");
    pthread_mutex_lock(&g_susp_mu);
    g_susp &= ~2;
    pthread_cond_broadcast(&g_susp_cv);
    pthread_mutex_unlock(&g_susp_mu);
    return rc;
}

void dm_checkpoint_graphics_end(void) {
    dm_checkpoint_present_end();
    pthread_mutex_unlock(&g_sub_mu);
    pthread_mutex_lock(&g_susp_mu);
    g_susp &= ~2;
    pthread_cond_broadcast(&g_susp_cv);
    pthread_mutex_unlock(&g_susp_mu);
}
