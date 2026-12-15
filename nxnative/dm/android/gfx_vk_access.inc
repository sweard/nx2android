// Look only at immutable, already published records. A full barrier on each
// side isolates the transfers from shader, guest and presentation work.
// Never infer non-aliasing from two different Vulkan object handles.
enum { ACCESS_RAW = 1, ACCESS_WAR = 2, ACCESS_WAW = 4, ACCESS_ALIAS = 8, ACCESS_MAX = 64 };
typedef struct {
    uintptr_t resource;
    uint64_t at, size;
    int image, write;
} gpu_access;
typedef struct { gpu_access use[ACCESS_MAX]; unsigned n; } gpu_uses;
static int track_access, fine_barriers;
static struct { _Atomic uint64_t groups, raw, war, waw, alias, removed, narrowed; } access_stats;

static int access_add(gpu_uses *u, uintptr_t key, int image, int write, uint64_t at, uint64_t size) {
    if (!key || !size || u->n == ACCESS_MAX || (size != VK_WHOLE_SIZE && size > UINT64_MAX-at)) return 0;
    u->use[u->n++] = (gpu_access){key, at, size, image, write};
    return 1;
}
static int access_conflicts(const gpu_uses *u, unsigned first) {
    int flags = 0;
    for (unsigned i = 0; i < first; i++) for (unsigned j = first; j < u->n; j++) {
        gpu_access a = u->use[i], b = u->use[j];
        if (!(a.write || b.write)) continue;
        if (a.image != b.image || a.resource != b.resource) flags |= ACCESS_ALIAS;
        else if (a.at <= b.at ? b.at-a.at >= a.size : a.at-b.at >= b.size) continue;
        flags |= !a.write ? ACCESS_WAR : !b.write ? ACCESS_RAW : ACCESS_WAW;
    }
    return flags;
}
static int transfer_uses(const rec_hdr *h, gpu_uses *u) {
    const void *p = h+1;
    // Images use their entire allocation. Pitches, compressed formats and
    // multi-plane copies make a guessed buffer footprint unsafe too.
    switch (h->op) {
    case OP_vkCmdCopyBuffer: {
        const a_copybuf *a = p; const VkBufferCopy *r = (const void *)(a+1);
        if (!a->n || a->n > (ACCESS_MAX-u->n)/2) return 0;
        for (uint32_t i = 0; i < a->n; i++)
            if (!access_add(u, (uintptr_t)a->s, 0, 0, r[i].srcOffset, r[i].size) ||
                !access_add(u, (uintptr_t)a->d, 0, 1, r[i].dstOffset, r[i].size)) return 0;
        return 1;
    }
    case OP_vkCmdUpdateBuffer: { const a_upd *a = p; return access_add(u, (uintptr_t)a->b, 0, 1, a->off, a->size); }
    case OP_vkCmdFillBuffer: { const a_fill *a = p; return access_add(u, (uintptr_t)a->b, 0, 1, a->off, a->size); }
    case OP_vkCmdClearColorImage: case OP_vkCmdClearDepthStencilImage: {
        const a_clrimg *a = p; return access_add(u, (uintptr_t)a->i, 1, 1, 0, VK_WHOLE_SIZE);
    }
    case OP_vkCmdCopyImage: case OP_vkCmdBlitImage: case OP_vkCmdResolveImage: {
        const a_img2 *a = p;
        return access_add(u, (uintptr_t)a->si, 1, 0, 0, VK_WHOLE_SIZE) && access_add(u, (uintptr_t)a->di, 1, 1, 0, VK_WHOLE_SIZE);
    }
    case OP_vkCmdCopyBufferToImage: {
        const a_b2i *a = p;
        return access_add(u, (uintptr_t)a->b, 0, 0, 0, VK_WHOLE_SIZE) && access_add(u, (uintptr_t)a->i, 1, 1, 0, VK_WHOLE_SIZE);
    }
    case OP_vkCmdCopyImageToBuffer: {
        const a_i2b *a = p;
        return access_add(u, (uintptr_t)a->i, 1, 0, 0, VK_WHOLE_SIZE) && access_add(u, (uintptr_t)a->b, 0, 1, 0, VK_WHOLE_SIZE);
    }
    default: return 0;
    }
}
static int full_barrier(const rec_hdr *h) {
    if (h->op != OP_vkCmdPipelineBarrier) return 0;
    const a_barrier *a = (const void *)(h+1);
    if (a->src != VK_PIPELINE_STAGE_ALL_COMMANDS_BIT || a->dst != a->src || a->dep || a->nb || a->ni || a->nm != 1) return 0;
    const VkMemoryBarrier *m = (const void *)(a+1);
    return !m->pNext && m->srcAccessMask == (VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT) && m->dstAccessMask == m->srcAccessMask;
}
// B T B T B -> B T [transfer dependency] T B. Keep the complete history
// across an omitted barrier, including non-adjacent writers. Never look
// across a partial publication, wrap, pool change or non-transfer command.
static uint64_t transfer_window(uint64_t r, uint64_t pub, const rec_hdr *h) {
    gpu_uses u; u.n = 0;
    VkCommandBuffer cb = h->cb;
    run(h); r += h->size;
    unsigned pending = 0;
    for (int k = 0; k < 64 && r < pub; k++) {
        const rec_hdr *t = (const void *)(g_ring + r % RING);
        if (t->op == OP_WRAP || t->cb != cb) break;
        if (full_barrier(t)) { pending++; r += t->size; continue; }
        uint64_t next = r+t->size;
        if (next >= pub) break;
        const rec_hdr *b = (const void *)(g_ring + next % RING);
        unsigned first = u.n;
        if (!full_barrier(b) || b->cb != cb || !transfer_uses(t, &u)) break;
        if (first) {
            int f = access_conflicts(&u, first);
            access_stats.groups++;
            if (f & ACCESS_RAW) access_stats.raw++;
            if (f & ACCESS_WAR) access_stats.war++;
            if (f & ACCESS_WAW) access_stats.waw++;
            if (f & ACCESS_ALIAS) access_stats.alias++;
            if (fine_barriers && f) {
                VkMemoryBarrier m = {VK_STRUCTURE_TYPE_MEMORY_BARRIER, NULL, VK_ACCESS_TRANSFER_WRITE_BIT,
                                     VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_TRANSFER_WRITE_BIT};
                r_vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 1, &m, 0, NULL, 0, NULL);
                access_stats.narrowed++;
                pending--;
                memmove(u.use, u.use+first, (u.n-first)*sizeof *u.use); u.n -= first;
            }
        }
        if (fine_barriers) access_stats.removed += pending;
        else for (unsigned i = 0; i < pending; i++) run(h);
        run(t); r = next + b->size; pending = 1;
    }
    if (pending && fine_barriers) {
        if (u.n) run(h);
        access_stats.removed += pending - !!u.n;
    } else for (unsigned i = 0; i < pending; i++) run(h);
    return r;
}
static void access_report(void) {
    if (!track_access) return;
    VKLOG("transfer pairs %.0f RAW %.0f WAR %.0f WAW %.0f possible alias %.0f barriers omitted %.0f narrowed %.0f",
        (double)atomic_exchange(&access_stats.groups, 0), (double)atomic_exchange(&access_stats.raw, 0),
        (double)atomic_exchange(&access_stats.war, 0), (double)atomic_exchange(&access_stats.waw, 0),
        (double)atomic_exchange(&access_stats.alias, 0), (double)atomic_exchange(&access_stats.removed, 0),
        (double)atomic_exchange(&access_stats.narrowed, 0));
}
