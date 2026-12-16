// Direct WriteTexels staging (nxnative c0e1cb61). Guest pool storage also stays
// current on Android: ReadTexels, storage aliases and checkpoints can read it.
// Keep an expected copy of just the touched host pages. This distinguishes the
// writes we staged from arbitrary stores into the same writable page.
#include <unistd.h>
enum { WT_BATCHES = 8, WT_WINDOWS = 128, WT_PATCHES = 256, WT_BYTES = 1 << 20 };
typedef struct { size_t start, end, data; } wt_window;
typedef struct {
    size_t used, cap;
    uint8_t *data;
    unsigned nwin, ncopy;
    wt_window windows[WT_WINDOWS];       // sorted, disjoint, clipped to texture storage
    VkBufferImageCopy copies[WT_PATCHES]; // bufferOffset names the packed source in data
    size_t lengths[WT_PATCHES];
} wt_batch;
typedef struct {
    uint64_t serial, stamp;
    const void *pool, *mem, *span;
    size_t size;
    VkImage image;
    wt_batch *batch;
} wt_slot;
static wt_slot wt_slots[WT_BATCHES];
static pthread_mutex_t wt_mu = PTHREAD_MUTEX_INITIALIZER;

static void wt_free(wt_batch *batch) { if (batch) { free(batch->data); free(batch); } }
static int wt_enabled(void) { const char *e = getenv("DM_NVN_WT_SUBREGION"); return !e || atoi(e) != 0; }

// Each entry belongs to one host page of guest storage (including partial end pages).
// A staged batch supplies immutable expected bytes with the same boundaries.
static int pkg_hash_pages(uint64_t *hashes, uintptr_t addr, const uint8_t *bytes, size_t len, int compare) {
    size_t page = getpagesize();
    while (len) {
        size_t n = page - (addr & (page - 1));
        if (n > len) n = len;
        uint64_t h = dm_xxh64(bytes, n);
        if (compare) { if (*hashes != h) return 0; }
        else *hashes = h;
        hashes++; bytes += n; addr += n; len -= n;
    }
    return 1;
}

// Change hash formats only at a full upload. An existing baseline must still
// protect GPU writes if the live switch changes before the next dirty check.
static void pkg_record_hash(vkimg_t *im, const tex_t *t, int eligible) {
    if (!eligible || !wt_enabled()) {
        free(im->pkg_page_hashes);
        im->pkg_page_hashes = NULL;
    } else if (!im->pkg_page_hashes) {
        uintptr_t first = (uintptr_t)t->mem, last = first + t->L.size - 1;
        size_t page = getpagesize();
        im->pkg_page_hashes = calloc(last / page - first / page + 1, sizeof(uint64_t));
    }
    if (im->pkg_page_hashes)
        pkg_hash_pages(im->pkg_page_hashes, (uintptr_t)t->mem, t->mem, t->L.size, 0);
    else im->pkg_hash = dm_xxh64(t->mem, t->L.size);
}

static int pkg_bytes_match(const vkimg_t *im, const tex_t *t) {
    if (im->pkg_nohash || im->pkg_len != t->L.size) return 0;
    if (im->pkg_page_hashes)
        return pkg_hash_pages(im->pkg_page_hashes, (uintptr_t)im->pkg_mem, t->mem, t->L.size, 1);
    return dm_xxh64(t->mem, t->L.size) == im->pkg_hash;
}
static void wt_drop_pool(const void *pool) {
    pthread_mutex_lock(&wt_mu);
    for (unsigned i = 0; i < WT_BATCHES; i++) {
        wt_slot *s = &wt_slots[i];
        if (s->pool == pool) { wt_free(s->batch); *s = (wt_slot){0}; }
    }
    pthread_mutex_unlock(&wt_mu);
}
// Publish the baseline only AFTER a completed upload. An upload through a
// different serial over the same Vulkan image invalidates its pending writes too.
static void wt_uploaded(const tex_t *t, const vkimg_t *im, int eligible) {
    pthread_mutex_lock(&wt_mu);
    for (unsigned i = 0; i < WT_BATCHES; i++) {
        wt_slot *s = &wt_slots[i];
        if (s->image == im->img || s->serial == t->serial) {
            s->image = VK_NULL_HANDLE; s->span = NULL;
            if (s->batch) s->batch->used = s->batch->nwin = s->batch->ncopy = 0;
        }
    }
    wt_slot *s = &wt_slots[t->serial % WT_BATCHES];
    if (eligible && (!s->serial || s->serial == t->serial)) {
        s->serial = t->serial; s->stamp = im->pkg_stamp; s->span = im->pkg_span;
        s->pool = t->pool; s->mem = t->mem; s->size = t->L.size; s->image = im->img;
    }
    pthread_mutex_unlock(&wt_mu);
}
static int wt_reserve(wt_batch *batch, size_t extra) {
    if (extra > WT_BYTES - batch->used) return 0;
    size_t need = batch->used + extra;
    if (need <= batch->cap) return 1;
    size_t cap = batch->cap ? batch->cap * 2 : 4096;
    if (cap < need) cap = need;
    if (cap > WT_BYTES) cap = WT_BYTES;
    void *p = realloc(batch->data, cap);
    if (!p) return 0;
    batch->data = p; batch->cap = cap;
    return 1;
}
static void wt_append(wt_batch *b, const tex_t *t, const wt_slot *slot, size_t start, size_t end,
                      VkBufferImageCopy copy, const uint8_t *src, size_t row, size_t width, size_t height,
                      uint64_t base, uint32_t x0, uint32_t y0, uint32_t pitch, uint32_t rows, unsigned th, unsigned td) {
    unsigned i = 0;
    while (i < b->nwin && b->windows[i].end <= start) i++;
    int fresh = i == b->nwin || b->windows[i].start >= end;
    // Overlapping non-identical page windows or a full batch use the ordinary
    // upload. Every skipped write still goes to guest storage and is validated.
    if (!fresh && (start != b->windows[i].start || end != b->windows[i].end)) return;
    if (b->ncopy == WT_PATCHES || (fresh && b->nwin == WT_WINDOWS) ||
        !wt_reserve(b, width * height + (fresh ? end - start : 0))) return;
    if (fresh) {
        memcpy(b->data + b->used, t->mem + start, end - start);
        // Read the generation AFTER the snapshot so a racing raw write cannot
        // introduce bytes the previous GPU upload has never seen into the proof.
        if (nvn_dirty_since_span(slot->span, t->mem + start, end - start, slot->stamp)) return;
        memmove(&b->windows[i + 1], &b->windows[i], (b->nwin - i) * sizeof(wt_window));
        b->windows[i] = (wt_window){start, end, b->used};
        b->nwin++; b->used += end - start;
    }
    copy.bufferOffset = b->used;
    uint8_t *expected = b->data + b->windows[i].data, *linear = b->data + b->used;
    for (unsigned y = 0; y < height; y++) {
        memcpy(linear, src + y * row, width);
        for (size_t x = 0; x < width;) {
            uint32_t bx = x0 + (uint32_t)x;
            size_t n = 16 - bx % 16; if (n > width - x) n = width - x;
            uint64_t pos = base + nvn_bl_offset(bx, y0 + y, copy.imageOffset.z, pitch, rows, th, td);
            memcpy(expected + (pos - start), linear + x, n);
            x += n;
        }
        linear += width;
    }
    b->copies[b->ncopy] = copy;
    b->lengths[b->ncopy++] = width * height;
    b->used += width * height;
}
void vk_tex_stage_region(const tex_t *t, unsigned level, unsigned layer, unsigned slice,
                         const NVNcopyRegion *r, const uint8_t *src, size_t row,
                         uint64_t first, uint64_t last, uint32_t pitch, uint32_t rows, unsigned th, unsigned td) {
    if (!t->serial || last - first >= WT_BYTES || !wt_enabled() || !t->pool ||
        (t->pool->flags & NVN_MEMORY_POOL_FLAGS_VIRTUAL) || t->d.samples > 1 ||
        (t->d.flags & (NVN_TEXTURE_FLAGS_LINEAR | NVN_TEXTURE_FLAGS_LINEAR_RENDER_TARGET))) return;
    int bw, bh, bpb = nvn_fmt_bpb(t->d.format, &bw, &bh);
    uint32_t w = t->d.width >> level, h = t->d.height >> level;
    if (!w) w = 1;
    if (!h) h = 1;
    if ((uint32_t)r->xoffset >= w || (uint32_t)r->yoffset >= h) return;
    if (t->L.layers == 1 && t->d.levels <= 1 && t->d.target != NVN_TEXTURE_TARGET_3D &&
        (uint32_t)r->width == w && (uint32_t)r->height == h) return;
    if (!bpb || bpb > 16 || (bpb & (bpb - 1)) || r->xoffset % bw || r->yoffset % bh ||
        (uint32_t)r->width > w - (uint32_t)r->xoffset || (uint32_t)r->height > h - (uint32_t)r->yoffset ||
        (r->width % bw && (uint32_t)(r->xoffset + r->width) != w) ||
        (r->height % bh && (uint32_t)(r->yoffset + r->height) != h)) return;
    size_t width = ((r->width + bw - 1) / bw) * (size_t)bpb, height = (r->height + bh - 1) / bh;
    if (!width || !height || width > WT_BYTES / height) return;
    uintptr_t addr = (uintptr_t)t->mem, mask = (uintptr_t)getpagesize() - 1;
    uintptr_t lo = (addr + first) & ~mask, hi = (addr + last + mask + 1) & ~mask;
    size_t start = lo < addr ? 0 : lo - addr, end = hi - addr < t->L.size ? hi - addr : t->L.size;
    if (end - start > WT_BYTES - width * height) return;
    VkBufferImageCopy copy = {0, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, level, layer, 1},
                              {r->xoffset, r->yoffset, (int32_t)slice}, {(uint32_t)r->width, (uint32_t)r->height, 1}};
    uint32_t x0 = r->xoffset / bw * bpb, y0 = r->yoffset / bh;
    uint64_t base = first - nvn_bl_offset(x0, y0, slice, pitch, rows, th, td);
    pthread_mutex_lock(&wt_mu);
    // A collision drops CPU staging only. No Vulkan handle or guest pointer is
    // used on eviction; the normal upload can always reconstruct the image.
    wt_slot *slot = &wt_slots[t->serial % WT_BATCHES];
    if (slot->serial != t->serial || slot->pool != t->pool || slot->mem != t->mem || slot->size != t->L.size) {
        wt_free(slot->batch);
        *slot = (wt_slot){.serial = t->serial, .pool = t->pool, .mem = t->mem, .size = t->L.size};
    } else if (slot->span) {
        if (!slot->batch) slot->batch = calloc(1, sizeof *slot->batch);
        if (slot->batch) wt_append(slot->batch, t, slot, start, end, copy, src, row, width, height, base, x0, y0, pitch, rows, th, td);
    }
    pthread_mutex_unlock(&wt_mu);
}
static int wt_matches(const wt_batch *b, const vkimg_t *im, const tex_t *t, uint64_t stamp) {
    if (!b->ncopy || !wt_enabled()) return 0;
    size_t end = 0;
    for (unsigned i = 0; i < b->nwin; i++) {
        wt_window w = b->windows[i];
        if (nvn_dirty_since_span(im->pkg_span, t->mem + end, w.start - end, stamp) ||
            memcmp(t->mem + w.start, b->data + w.data, w.end - w.start)) return 0;
        end = w.end;
    }
    return !nvn_dirty_since_span(im->pkg_span, t->mem + end, t->L.size - end, stamp);
}
static int wt_overlap(const VkBufferImageCopy *a, const VkBufferImageCopy *b) {
    return a->imageSubresource.mipLevel == b->imageSubresource.mipLevel &&
           a->imageSubresource.baseArrayLayer == b->imageSubresource.baseArrayLayer && a->imageOffset.z == b->imageOffset.z &&
           a->imageOffset.x < b->imageOffset.x + (int)b->imageExtent.width && b->imageOffset.x < a->imageOffset.x + (int)a->imageExtent.width &&
           a->imageOffset.y < b->imageOffset.y + (int)b->imageExtent.height && b->imageOffset.y < a->imageOffset.y + (int)a->imageExtent.height;
}
// After validating all guest bytes, keep only copies that can contribute to
// the final image. Partial overlaps retain wave barriers and their original order.
static int wt_covers(const VkBufferImageCopy *b, const VkBufferImageCopy *a) {
    return a->imageSubresource.aspectMask == b->imageSubresource.aspectMask &&
           a->imageSubresource.mipLevel == b->imageSubresource.mipLevel &&
           a->imageSubresource.baseArrayLayer == b->imageSubresource.baseArrayLayer &&
           a->imageSubresource.layerCount == b->imageSubresource.layerCount &&
           a->imageOffset.z == b->imageOffset.z && a->imageExtent.depth == b->imageExtent.depth &&
           b->imageOffset.x <= a->imageOffset.x && b->imageOffset.y <= a->imageOffset.y &&
           (int64_t)b->imageOffset.x + b->imageExtent.width >= (int64_t)a->imageOffset.x + a->imageExtent.width &&
           (int64_t)b->imageOffset.y + b->imageExtent.height >= (int64_t)a->imageOffset.y + a->imageExtent.height;
}
uint64_t vk_wt_bytes_saved;
static void wt_compact(wt_batch *b) {
    unsigned out = 0;
    for (unsigned i = 0; i < b->ncopy; ++i) {
        unsigned j = i+1;
        while (j < b->ncopy && !wt_covers(&b->copies[j], &b->copies[i])) ++j;
        if (j < b->ncopy) {
            if (vk_perf_detail) __atomic_fetch_add(&vk_wt_bytes_saved, b->lengths[i], __ATOMIC_RELAXED);
            continue;
        }
        if (out != i) { b->copies[out] = b->copies[i]; b->lengths[out] = b->lengths[i]; }
        out++;
    }
    b->ncopy = out;
}
static int wt_upload(VkCommandBuffer cb, vkimg_t *im, const tex_t *t, uint64_t stamp, size_t *bytes) {
    pthread_mutex_lock(&wt_mu);
    wt_slot *slot = &wt_slots[t->serial % WT_BATCHES];
    wt_batch *b = slot->batch;
    if (!b || slot->serial != t->serial || slot->image != im->img || slot->stamp != stamp ||
        slot->mem != t->mem || slot->size != t->L.size || !wt_matches(b, im, t, stamp)) {
        pthread_mutex_unlock(&wt_mu);
        return 0;
    }
    // Detach before talking to the driver; a guest writer never waits for GPU allocation.
    slot->batch = NULL; slot->span = NULL;
    pthread_mutex_unlock(&wt_mu);

    if (im->pkg_page_hashes && !im->pkg_nohash) {
        size_t page = getpagesize();
        for (unsigned i = 0; i < b->nwin; i++) {
            wt_window w = b->windows[i];
            uintptr_t addr = (uintptr_t)t->mem + w.start;
            size_t index = addr / page - (uintptr_t)t->mem / page;
            pkg_hash_pages(im->pkg_page_hashes + index, addr, b->data + w.data, w.end - w.start, 0);
        }
    }
    if (b->ncopy > 1) {
        const char *e = getenv("DM_VK_WT_COMPACT");
        if (!e || atoi(e) == 1) wt_compact(b);
    }
    size_t total = 0;
    for (unsigned i = 0; i < b->ncopy; i++) total += (b->lengths[i] + 15) & ~(size_t)15;
    VkBuffer buffer; VkDeviceSize offset;
    uint8_t *mapped = vk_scratch(total, 16, &buffer, &offset);
    VkBufferImageCopy *copies = b->copies;
    unsigned wave = 0;
    vk_img_barrier_all(cb);
    for (unsigned i = 0; i < b->ncopy; i++) {
        size_t n = b->lengths[i], padded = (n + 15) & ~(size_t)15;
        memcpy(mapped, b->data + copies[i].bufferOffset, n);
        copies[i].bufferOffset = offset;
        mapped += padded; offset += padded; *bytes += n;
        for (unsigned j = wave; j < i; j++) if (wt_overlap(&copies[j], &copies[i])) {
            vkCmdCopyBufferToImage(cb, buffer, im->img, VK_IMAGE_LAYOUT_GENERAL, i - wave, copies + wave);
            vk_img_barrier_all(cb);
            wave = i; break;
        }
    }
    vkCmdCopyBufferToImage(cb, buffer, im->img, VK_IMAGE_LAYOUT_GENERAL, b->ncopy - wave, copies + wave);
    vk_img_barrier_all(cb);  // a later ordinary upload can overwrite the same texels
    b->used = b->nwin = b->ncopy = 0;
    pthread_mutex_lock(&wt_mu);
    if (!slot->batch && slot->serial == t->serial) slot->batch = b;
    else wt_free(b);
    pthread_mutex_unlock(&wt_mu);
    return 1;
}
