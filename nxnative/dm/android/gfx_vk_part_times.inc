// DM_VK_PART_TIMES=1 (startup). The legacy timestamp spans all the main command buffers,
// including gaps while the CPU is still recording. Keep these queries separate from the
// timestamps used by the guest clock, frame pacing and performance hints.
static VkQueryPool part_pool;
static void part_times_init(void) {
    const char *e = getenv("DM_VK_PART_TIMES");
    if (!e || !atoi(e)) return;
    VkQueryPoolCreateInfo qi = {VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, NULL, 0, VK_QUERY_TYPE_TIMESTAMP, 2 * NSLOT * MAIN_CBS};
    if (!g_tsq || !part_bits || part_bits > 64 || vkCreateQueryPool(V.dev, &qi, NULL, &part_pool) != VK_SUCCESS) {
        part_pool = VK_NULL_HANDLE;
        VKLOG("GPU part timing unavailable");
    }
}

static void part_stamp(VkCommandBuffer cb, unsigned slot, unsigned count, int end) {
    uint32_t q = 2 * (slot * MAIN_CBS + count - 1);
    if (!end) vkCmdResetQueryPool(cb, part_pool, q, 2);
    vkCmdWriteTimestamp(cb, end ? VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT : VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, part_pool, q + end);
}

typedef struct {
    uint64_t frame, samples, valid, parts, span, covered, longest, drain_ns;
} part_frame;

// One logical submission at a time. TOP timestamps are in queue order, but a
// later part can start before the preceding BOTTOM. Reject ambiguous wraps.
// Don't fold distinct submissions together and claim hardware utilization.
static int part_add(part_frame *f, const uint64_t *t, unsigned n, unsigned bits) {
    if (!n || n > MAIN_CBS || !bits || bits > 64) return 0;
    uint64_t mask = UINT64_MAX >> (64 - bits), prev = 0, right = 0, covered = 0, longest = 0;
    for (unsigned i = 0; i < n; i++) {
        uint64_t a = (t[2*i] - t[0]) & mask, b = (t[2*i+1] - t[0]) & mask;
        if (a < prev || b < a || b > mask / 2) return 0;
        if (b - a > longest) longest = b - a;
        if (b > right) { covered += b - (a > right ? a : right); right = b; }
        prev = a;
    }
    f->parts += n; f->span += right; f->covered += covered;
    if (longest > f->longest) f->longest = longest;
    return 1;
}

// Only the FIFO completion thread touches this aggregate. A new frame closes the
// previous one after its last fence. Never publish the still-open tail as a frame.
static void part_complete(uint64_t frame, int slot, unsigned n, uint64_t drain_ns) {
    static part_frame f;
    if (f.samples && f.frame != frame) {
        double ms = V.props.limits.timestampPeriod / 1e6;
        if (f.valid == f.samples)
            VKLOG("GPU parts frame=%llu submissions=%llu parts=%llu span_ms=%.4f covered_ms=%.4f gaps_ms=%.4f longest_ms=%.4f recorder_ms=%.4f",
                  (unsigned long long)f.frame, (unsigned long long)f.valid, (unsigned long long)f.parts, f.span * ms,
                  f.covered * ms, (f.span - f.covered) * ms, f.longest * ms, vk_perf_detail ? f.drain_ns / 1e6 : -1.0);
        else VKLOG("GPU parts frame=%llu incomplete=%llu/%llu valid", (unsigned long long)f.frame,
                   (unsigned long long)f.valid, (unsigned long long)f.samples);
        f = (part_frame){0};
    }
    f.frame = frame; f.samples++; f.drain_ns += drain_ns;
    uint64_t t[2 * MAIN_CBS];
    if (slot >= 0 && n && n <= MAIN_CBS &&
        vkGetQueryPoolResults(V.dev, part_pool, 2 * (unsigned)slot * MAIN_CBS, 2 * n, sizeof t, t, sizeof *t, VK_QUERY_RESULT_64_BIT) == VK_SUCCESS)
        f.valid += part_add(&f, t, n, part_bits);
}
