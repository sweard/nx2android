// The recorder owns the primary. Each recording lane has its own pool per
// submission slot. Neither the upload pool nor any primary pool is shared.
typedef struct {
    VkCommandPool pool;
    VkCommandBuffer cb[SEC_PER_LANE];
    unsigned used, count;
    int failed;
} sec_pool;
static sec_pool sec_pools[SEC_SLOTS][SEC_LANES];
void vk_secondary_slot(unsigned slot) {
    capture.slot = slot;
    if (slot >= SEC_SLOTS) return;
    // The final submit drained every part, and slot_recycle waited its fence.
    for (unsigned i = 0; i < sec_lanes; i++) {
        sec_pool *p = &sec_pools[slot][i];
        if (p->pool && p->used && !p->failed) {
            if (r_vkResetCommandPool(V.dev, p->pool, 0) != VK_SUCCESS) p->failed = 1;
            else p->used = 0;
        }
    }
}
static VkCommandBuffer secondary_get(sec_pool *p) {
    if (p->failed || p->used == SEC_PER_LANE) return NULL;
    if (!p->pool) {
        VkCommandPoolCreateInfo ci = {VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, NULL, VK_COMMAND_POOL_CREATE_TRANSIENT_BIT, V.qf};
        VkCommandPool pool;
        if (vkCreateCommandPool(V.dev, &ci, NULL, &pool) != VK_SUCCESS) return NULL;
        p->pool = pool;
    }
    if (p->used == p->count) {
        VkCommandBufferAllocateInfo ai = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, NULL, p->pool, VK_COMMAND_BUFFER_LEVEL_SECONDARY, 1};
        if (r_vkAllocateCommandBuffers(V.dev, &ai, &p->cb[p->used]) != VK_SUCCESS) return NULL;
        p->count++;
    }
    return p->cb[p->used++];
}
typedef struct {
    sec_pool *pool;
    const uint8_t *start, *end;
    VkCommandBufferInheritanceInfo inherit;
    VkCommandBuffer result;
} sec_job;
static void secondary_record(sec_job *job) {
    VkCommandBuffer cb = secondary_get(job->pool);
    if (!cb) return;
    VkCommandBufferBeginInfo bi = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, NULL,
        VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT | VK_COMMAND_BUFFER_USAGE_RENDER_PASS_CONTINUE_BIT, &job->inherit};
    if (r_vkBeginCommandBuffer(cb, &bi) != VK_SUCCESS) return;
    for (const uint8_t *at = job->start; at < job->end;) {
        const rec_hdr *h = (const void *)at;
        run_cb(h, cb);
        at += h->size;
    }
    if (r_vkEndCommandBuffer(cb) == VK_SUCCESS) job->result = cb;
}

// Only one pass in flight. Workers read the published packet while the
// consumer holds its ring cursor. All paths join before the cursor advances.
static struct {
    pthread_mutex_t mu;
    pthread_cond_t work, done;
    unsigned busy;
    sec_job *jobs[SEC_LANES];
} team = {.mu = PTHREAD_MUTEX_INITIALIZER, .work = PTHREAD_COND_INITIALIZER, .done = PTHREAD_COND_INITIALIZER};
static void *secondary_worker(void *arg) {
    unsigned lane = (unsigned)(uintptr_t)arg;
    pthread_setname_np(pthread_self(), "vk secondary");
    pthread_mutex_lock(&team.mu);
    for (;;) {
        while (!team.jobs[lane]) pthread_cond_wait(&team.work, &team.mu);
        sec_job *job = team.jobs[lane];
        pthread_mutex_unlock(&team.mu);
        secondary_record(job);
        pthread_mutex_lock(&team.mu);
        team.jobs[lane] = NULL;
        if (!--team.busy) pthread_cond_signal(&team.done);
    }
    return NULL;
}
static void secondary_record_all(sec_job *jobs, unsigned n) {
    if (n == 1) { secondary_record(jobs); return; }
    pthread_mutex_lock(&team.mu);
    team.busy = n-1;
    for (unsigned i = 1; i < n; i++) team.jobs[i] = jobs+i;
    pthread_cond_broadcast(&team.work);
    pthread_mutex_unlock(&team.mu);
    secondary_record(jobs);
    pthread_mutex_lock(&team.mu);
    while (team.busy) pthread_cond_wait(&team.done, &team.mu);
    pthread_mutex_unlock(&team.mu);
}
static void secondary_tune(unsigned draws, unsigned n, uint64_t elapsed) {
    // Per-lane time per draw, averaged over eight passes. Target a 200 us
    // task and avoid a wake for a very short tail. Ignore long stalls.
    static uint64_t avg;
    if (!sec_auto || !draws || !elapsed || elapsed > 50000000) return;
    uint64_t cost = elapsed*n/draws;
    avg = avg ? (7*avg+cost)/8 : cost;
    unsigned grain = (unsigned)(200000/(avg+1));
    atomic_store(&sec_grain, grain < 16 ? 16 : grain > 128 ? 128 : grain);
}
static void secondary_pass(VkCommandBuffer primary, const sec_pass *p) {
    const uint8_t *data = (const void *)(p+1);
    const rec_hdr *begin = (const void *)data;
    uint64_t start = dq_ns();
    if (!p->complete || !p->draws || p->slot >= SEC_SLOTS || (sec_auto && p->draws < p->grain)) goto serial;
    unsigned chunks = p->chunks;
    if (chunks > 1 && p->draws-(chunks-1)*p->grain < (sec_auto ? p->grain/2 : 1)) chunks--;
    unsigned n = chunks < sec_lanes ? chunks : sec_lanes;
    // The final size is known now. Distribute complete, independently
    // bindable ranges instead of leaving every draw after cut three to one lane.
    unsigned bounds[SEC_LANES+1] = {begin->size};
    for (unsigned i = 1; i < n; i++) bounds[i] = p->cut[(i*chunks+n/2)/n];
    bounds[n] = p->bytes-sizeof(rec_hdr);
    for (unsigned i = 0; i < n; i++) {
        const sec_pool *pool = &sec_pools[p->slot][i];
        if (pool->failed || pool->used >= SEC_PER_LANE) goto serial;
    }
    // Begin and End remain in the primary. Nothing changes its contents
    // until *all* secondaries have ended successfully.
    const a_rpbegin *a = (const void *)(begin+1);
    sec_job jobs[SEC_LANES];
    for (unsigned i = 0; i < n; i++) jobs[i] = (sec_job){
        .pool = &sec_pools[p->slot][i],
        .start = data + bounds[i], .end = data + bounds[i+1],
        .inherit = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_INHERITANCE_INFO, NULL, a->bi.renderPass, 0, a->bi.framebuffer, 0, 0, 0}};
    secondary_record_all(jobs, n);
    VkCommandBuffer list[SEC_LANES];
    for (unsigned i = 0; i < n; i++) {
        if (!jobs[i].result) { sec_counts.failures++; goto serial; }
        list[i] = jobs[i].result;
    }
    run_begin_pass(a, primary, VK_SUBPASS_CONTENTS_SECONDARY_COMMAND_BUFFERS);
    vkCmdExecuteCommands(primary, n, list);
    r_vkCmdEndRenderPass(primary);
    sec_counts.passes++; sec_counts.buffers += n;
    uint64_t ns = dq_ns()-start;
    sec_counts.ns += ns;
    secondary_tune(p->draws, n, ns);
    return;
serial:
    for (unsigned at = 0; at < p->bytes;) {
        const rec_hdr *h = (const void *)(data+at);
        run_cb(h, primary);
        at += h->size;
    }
    if (p->complete && p->draws && p->draws < p->grain) secondary_tune(p->draws, 1, dq_ns()-start);
    sec_counts.inline_passes++;
}
static void secondary_init(void) {
    const char *e = getenv("DM_VK_SECONDARY");
    if (!e || atoi(e) <= 0 || !vkCmdExecuteCommands || !vkCreateCommandPool ||
        !r_vkAllocateCommandBuffers || !r_vkResetCommandPool || !r_vkBeginCommandBuffer ||
        !r_vkEndCommandBuffer || !r_vkCmdBeginRenderPass || !r_vkCmdEndRenderPass) return;
    vk_secondary = 1;
    e = getenv("DM_VK_SECONDARY_AUTO"); sec_auto = e && atoi(e) > 0;
    atomic_store(&sec_grain, 32);
    e = getenv("DM_VK_SECONDARY_WORKERS");
    int workers = e ? atoi(e) : 0;
    sec_lanes = 1;
    for (int i = 0; i < workers && sec_lanes < SEC_LANES; i++) {
        pthread_t t;
        if (pthread_create(&t, NULL, secondary_worker, (void *)(uintptr_t)sec_lanes)) break;
        pthread_detach(t);
        sec_lanes++;
    }
    VKLOG("secondary command buffers, %u lanes, adaptive %d", sec_lanes, sec_auto);
}
static void secondary_report(void) {
    if (vk_secondary) VKLOG("secondary passes %.0f buffers %.0f inline %.0f failed %.0f recording %.2f ms grain %u",
        (double)atomic_exchange(&sec_counts.passes, 0), (double)atomic_exchange(&sec_counts.buffers, 0),
        (double)atomic_exchange(&sec_counts.inline_passes, 0), (double)atomic_exchange(&sec_counts.failures, 0),
        (double)atomic_exchange(&sec_counts.ns, 0)/1e6, atomic_load(&sec_grain));
}
