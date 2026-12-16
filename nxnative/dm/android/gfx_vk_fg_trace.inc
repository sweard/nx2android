// DM_VK_FG_TRACE. No image readback or extra submissions. The present thread
// owns the query pairs and consumes each only after the usual slot fence.
static VkQueryPool fg_queries;
static struct { uint32_t seq; uint64_t submit; } fg_query[8];
static struct {
    uint64_t game, start, acquire, acquired, begin, end;
} fg_send;
static unsigned fg_swap;
// Reuse the driver's feedback array. Defer formatting until the queue lock is released.
static VkPastPresentationTimingGOOGLE fg_past[16];
static uint32_t fg_past_count;

static void fg_gpu_begin(VkCommandBuffer cb, uint32_t k) {
    if (!V.fg_timestamp_bits) return;
    if (!fg_queries) {
        VkQueryPoolCreateInfo info = {VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO,
            .queryType = VK_QUERY_TYPE_TIMESTAMP, .queryCount = 16};
        if (vkCreateQueryPool(V.dev, &info, NULL, &fg_queries) != VK_SUCCESS) {
            V.fg_timestamp_bits = 0;
            VKLOG("fgtrace GPU timestamps unavailable");
            return;
        }
    }
    vkCmdResetQueryPool(cb, fg_queries, k * 2, 2);
    vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, fg_queries, k * 2);
}

// Device timestamps can wrap. An ambiguous calibration still yields a duration.
static uint64_t fg_gpu_done(uint64_t submit, uint64_t end, uint64_t device, uint64_t mono,
                            uint64_t mask, double tick) {
    if (mono < submit || mono - submit >= mask * tick) return 0;
    double age = ((device - end) & mask) * tick;
    return age <= mono - submit ? mono - (uint64_t)age : 0;
}
static void fg_gpu_retire(uint32_t k) {
    uint64_t t[2], done = 0, deviation = 0;
    uint32_t seq = fg_query[k].seq;
    fg_query[k].seq = 0;
    if (!seq || vkGetQueryPoolResults(V.dev, fg_queries, 2*k, 2, sizeof t, t, sizeof *t, VK_QUERY_RESULT_64_BIT) != VK_SUCCESS) return;
    uint64_t mask = UINT64_MAX >> (64 - V.fg_timestamp_bits);
    double tick = V.props.limits.timestampPeriod;
    if (V.fg_clock) {
        VkCalibratedTimestampInfoEXT clocks[2] = {
            {VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_EXT, .timeDomain = VK_TIME_DOMAIN_DEVICE_EXT},
            {VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_EXT, .timeDomain = VK_TIME_DOMAIN_CLOCK_MONOTONIC_EXT}};
        uint64_t pair[2];
        if (V.fg_clock(V.dev, 2, clocks, pair, &deviation) == VK_SUCCESS)
            done = fg_gpu_done(fg_query[k].submit, t[1], pair[0], pair[1], mask, tick);
    }
    VKLOG("fgtrace gpu seq=%u span=%llu done=%llu deviation=%llu", seq,
          (unsigned long long)(((t[1]-t[0]) & mask)*tick), (unsigned long long)done, (unsigned long long)deviation);
}

static void fg_trace_send(uint32_t k, uint32_t id, int generated, double period, uint64_t lock, uint64_t submit,
                           uint64_t submitted, uint64_t present, uint64_t returned, uint64_t want, VkResult result) {
    for (uint32_t i = 0; i < fg_past_count; ++i) {
        VkPastPresentationTimingGOOGLE *p = &fg_past[i];
        if (p->actualPresentTime)
            VKLOG("fgtrace show seq=%u actual=%llu earliest=%llu margin=%llu", p->presentID,
                  (unsigned long long)p->actualPresentTime, (unsigned long long)p->earliestPresentTime,
                  (unsigned long long)p->presentMargin);
    }
    fg_past_count = 0;
    if (!fg_send.game) return;   // menu redraw
    if (fg_queries) { fg_query[k].seq = id; fg_query[k].submit = submit; }
    VKLOG("fgtrace send seq=%u swap=%u game=%llu gen=%d refresh=%llu period=%llu start=%llu acquire=%llu acquired=%llu "
          "begin=%llu end=%llu lock=%llu submit=%llu submitted=%llu present=%llu returned=%llu want=%llu timing=%d result=%d fixed=%d",
          id, fg_swap, (unsigned long long)fg_send.game, generated, (unsigned long long)g_refresh_ns, (unsigned long long)(period * 1e9),
          (unsigned long long)fg_send.start, (unsigned long long)fg_send.acquire, (unsigned long long)fg_send.acquired,
          (unsigned long long)fg_send.begin, (unsigned long long)fg_send.end, (unsigned long long)lock,
          (unsigned long long)submit, (unsigned long long)submitted, (unsigned long long)present, (unsigned long long)returned,
          (unsigned long long)want, V.has_dtiming, result, g_fg_cadence.fixed);
}
