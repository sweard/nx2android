// DM_VK_SUBMIT_STATS + DM_LOG_FPS. Serialized by g_sub_lock. This observes
// boundaries only. Even a submission with no draws can publish a guest fence.
#include <sched.h>
static int submit_stats;
static uint64_t replay_ns(void);
static struct {
    uint64_t start, cpu, drain, waited, final;
    int resume;
} sub_sample;
typedef struct {
    uint64_t frame, wall, cpu, slot, drain, final, pair_final, prev_final;
    unsigned n, no_draw, tiny, split, post, sync, transfer, complex, small, pairs;
    int prev_small, cpu_id;
} submit_frame;

static uint64_t submit_cpu_ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
static void submit_begin(int continuing) {
    sub_sample.resume = continuing;
    sub_sample.cpu = submit_cpu_ns();
    sub_sample.drain = vk_dq_wait_ns();
    sub_sample.start = replay_ns();
}

// Histogram of recorded operations, including skipped draws. Exclusions
// overlap. Count the earlier of two adjacent small submissions only once.
// Guest job waits, visibility outside the command stream and resource aliases
// cannot be ruled out here, so these counts never authorize a merge.
static void submit_classify(submit_frame *f, const uint32_t *op, int split, int post, int transfer,
                            int other, uint64_t final) {
    uint64_t draws = (uint64_t)op[OP_DRAW] + op[OP_DRAW_IDX] + op[OP_DRAW_TF];
    int sync = op[OP_SIGNAL_EVENT] || op[OP_REPORT_COUNTER] || op[OP_RESET_COUNTER] ||
               op[OP_FENCE_SYNC] || op[OP_BARRIER] || op[OP_RENDER_COND];
    transfer = transfer || op[OP_COPY_B2B] || op[OP_COPY_B2T] || op[OP_COPY_T2B] || op[OP_COPY_T2T] ||
               op[OP_UPDATE_UB] || op[OP_CLEAR_BUF] || op[OP_CLEAR_TEX];
    other = other || op[OP_DISPATCH] || op[OP_TF_STATE] || op[OP_TF_BIND] || op[OP_DRAW_TF] ||
            op[OP_CLEAR_COLOR] || op[OP_CLEAR_DS];
    int small = draws <= 4 && !split && !post && !transfer && !sync && !other;
    f->n++; f->no_draw += !draws; f->tiny += draws <= 4;
    f->split += !!split; f->post += !!post; f->sync += sync;
    f->transfer += transfer; f->complex += other; f->small += small;
    if (small && f->prev_small) { f->pairs++; f->pair_final += f->prev_final; }
    f->prev_small = small; f->prev_final = final; f->final += final;
}

static void submit_end(uint64_t frame, const uint32_t *op, int split, int post, int transfer, int other) {
    static submit_frame f;
    static uint64_t recorder;
    uint64_t end = replay_ns(), cpu = submit_cpu_ns(), drain = vk_dq_wait_ns();
    if (!f.n || f.frame != frame) {
        uint64_t now = vk_dq_cpu_ns();
        if (f.n) VKLOG("submit stats frame=%llu n=%u wall_ms=%.4f cpu_ms=%.4f core=%d recorder_cpu_ms=%.4f slot_ms=%.4f drain_ms=%.4f final_ms=%.4f nodraw=%u tiny=%u split=%u post=%u sync=%u transfer=%u other=%u small=%u pairs=%u pair_final_ms=%.4f",
            (unsigned long long)f.frame, f.n, f.wall/1e6, f.cpu/1e6, f.cpu_id,
            recorder && now >= recorder ? (now-recorder)/1e6 : -1.0, f.slot/1e6, f.drain/1e6, f.final/1e6,
            f.no_draw, f.tiny, f.split, f.post, f.sync, f.transfer, f.complex, f.small, f.pairs, f.pair_final/1e6);
        f = (submit_frame){.frame=frame, .cpu_id=sched_getcpu()};
        recorder = now;
    }
    f.wall += end - sub_sample.start;
    if (sub_sample.cpu && cpu >= sub_sample.cpu) f.cpu += cpu - sub_sample.cpu;
    f.slot += sub_sample.waited;
    f.drain += drain - sub_sample.drain;
    submit_classify(&f, op, split, post, transfer, other || sub_sample.resume, end - sub_sample.final);
}
