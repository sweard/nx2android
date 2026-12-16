#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "nvn_obj.h"
#include "nvn_deswizzle.h"
#include "nx2a_zstd.h"
#include <vulkan/vulkan_core.h>

typedef struct {
    VkImage img;
    const void *pkg_span;
    uint64_t pkg_stamp;
    const uint8_t *pkg_mem;
    size_t pkg_len;
    int pkg_nohash;
    uint64_t pkg_hash, *pkg_page_hashes;
} vkimg_t;
static uint8_t *storage, *gpu, *scratch;
static size_t pg, first_write, last_write, uploaded;
static uint64_t generation, changed[4096];
static tex_t t;
static vkimg_t im;
static pool_t pool;
static size_t linear_pitch, linear_rows;
static int current_level, current_layer, barriers, calls, regions;

static void dm_guest_write_prepare(void *p, size_t len) {
    size_t start = (uint8_t *)p - storage, end = start + len;
    assert(len && end <= t.L.size);
    if (start < first_write) first_write = start;
    if (end > last_write) last_write = end;
    generation++;
    size_t bias = (uintptr_t)storage % pg;
    for (size_t i = (start + bias) / pg; i <= (end - 1 + bias) / pg; i++) changed[i] = generation;
}
static int nvn_dirty_since_span(const void *span, const void *p, size_t n, uint64_t stamp) {
    assert(span == storage);
    if (!n) return 0;
    size_t off = (const uint8_t *)p - storage + (uintptr_t)storage % pg;
    for (size_t i = off / pg; i <= (off + n - 1) / pg; i++) if (changed[i] > stamp) return 1;
    return 0;
}
static void *vk_scratch(size_t n, size_t align, VkBuffer *buffer, VkDeviceSize *offset) {
    assert(align == 16);
    free(scratch); scratch = calloc(1, n + align); assert(scratch);
    *buffer = (VkBuffer)1; *offset = align; return scratch + align;
}
static void vk_img_barrier_all(VkCommandBuffer cb) { (void)cb; barriers++; }
static void record_copy(VkCommandBuffer cb, VkBuffer buffer, VkImage image, VkImageLayout layout,
                        uint32_t count, const VkBufferImageCopy *copies) {
    int bw, bh, bpb = nvn_fmt_bpb(t.d.format, &bw, &bh);
    assert(buffer == (VkBuffer)1 && image == im.img && layout == VK_IMAGE_LAYOUT_GENERAL);
    calls++; regions += count;
    for (unsigned i = 0; i < count; i++) {
        const VkBufferImageCopy *r = &copies[i]; assert(!(r->bufferOffset % 16));
        assert(r->imageSubresource.mipLevel == (unsigned)current_level && r->imageSubresource.baseArrayLayer == (unsigned)current_layer);
        size_t w = (r->imageExtent.width + bw - 1) / bw * bpb, h = (r->imageExtent.height + bh - 1) / bh;
        const uint8_t *src = scratch + r->bufferOffset;
        size_t off = ((size_t)r->imageOffset.z * linear_rows + r->imageOffset.y / bh) * linear_pitch + r->imageOffset.x / bw * bpb;
        for (size_t y = 0; y < h; y++) memcpy(gpu + off + y * linear_pitch, src + y * w, w);
    }
    (void)cb;
}
#define vkCmdCopyBufferToImage record_copy
static size_t hash_calls, hash_bytes;
static uint64_t counted_hash(const void *data, size_t size) {
    hash_calls++; hash_bytes += size;
    return dm_xxh64(data, size);
}
#define dm_xxh64 counted_hash
static int vk_perf_detail=1;
#include "gfx_vk_tex_regions.inc"
#undef dm_xxh64
#define __ANDROID__ 1
#define ONCE_LOG(...) assert(0)
#define LOG(...) assert(0)
#define die(...) abort()
void mtl_tex_cpu_written(const tex_t *tex) { assert(tex == &t); }
/* PRODUCTION WRITERS */

static void check_hash_policy(void) {
    size_t size = 512 * 512 * 4;
    uint8_t *bytes;
    assert(!posix_memalign((void **)&bytes, getpagesize(), size));
    memset(bytes, 0x32, size);
    tex_t tex = {.mem = bytes}; tex.L.size = size;
    vkimg_t image = {.pkg_mem = bytes, .pkg_len = size};
    for (int i = 0; i < 4; i++) {
        int enabled = i % 2;
        setenv("DM_NVN_WT_SUBREGION", enabled ? "1" : "0", 1);
        hash_calls = hash_bytes = 0;
        pkg_record_hash(&image, &tex, 1);
        assert(!!image.pkg_page_hashes == enabled);
        assert(hash_bytes == size && hash_calls == (enabled ? size / getpagesize() : 1));
        // A live toggle cannot change the baseline used to protect a GPU-written alias.
        setenv("DM_NVN_WT_SUBREGION", enabled ? "0" : "1", 1);
        assert(pkg_bytes_match(&image, &tex));
        bytes[size - 1] ^= 1;
        assert(!pkg_bytes_match(&image, &tex));
    }
    unsetenv("DM_NVN_WT_SUBREGION");
    pkg_record_hash(&image, &tex, 0);
    assert(!image.pkg_page_hashes && pkg_bytes_match(&image, &tex));
    free(bytes);
}

static void run_case(nvn_texdesc desc, unsigned lv, unsigned ly, NVNcopyRegion r) {
    static uint64_t serial;
    t = (tex_t){.d = desc, .pool = &pool, .serial = ++serial};
    nvn_tex_layout(&desc, &t.L); pg = getpagesize();
    uint8_t *allocation;
    assert(!posix_memalign((void **)&allocation, pg, t.L.size + pg));
    storage = allocation + 64;  // both clipped end pages are shared with other storage
    assert(t.L.size <= pg * 4096); t.mem = storage;
    for (size_t i = 0; i < t.L.size; i++) storage[i] = (uint8_t)(i ^ (i >> 7));
    memset(changed, 0, sizeof changed); generation = 1;
    im = (vkimg_t){.img = (VkImage)1, .pkg_span = storage, .pkg_stamp = generation};
    im.pkg_mem = storage; im.pkg_len = t.L.size;
    pkg_record_hash(&im, &t, 1); assert(im.pkg_page_hashes);
    wt_uploaded(&t, &im, 1);
    uint32_t pitch, rows, slices, block; uint64_t base; unsigned th, td;
    assert(!nvn_deswizzle_geom(&desc, lv, ly, &pitch, &rows, &slices, &base, &th, &td, &block));
    size_t len = (size_t)pitch * rows * slices;
    gpu = malloc(len); uint8_t *reference = malloc(len), *expected = malloc(len); assert(gpu && reference && expected);
    assert(!nvn_deswizzle(&desc, lv, ly, storage, gpu, pitch)); memcpy(expected, gpu, len);
    linear_pitch = pitch; linear_rows = rows; current_level = lv; current_layer = ly;
    int bw, bh, bpb = nvn_fmt_bpb(desc.format, &bw, &bh);
    size_t w = (r.width + bw - 1) / bw * bpb, h = (r.height + bh - 1) / bh, stride = w + 13, image = stride * h + 7;
    uint8_t *src = malloc(image * r.depth); assert(src);
    view_t view = {.set_levels = 1, .base_level = lv, .set_layers = 1, .min_layer = ly};
    first_write = t.L.size; last_write = uploaded = 0; barriers = calls = regions = 0;
    for (int pass = 0; pass < 2; pass++) {
        for (size_t i = 0; i < image * r.depth; i++) src[i] = (uint8_t)(i * 13 + pass + 21);
        write_texels(&t, &view, &r, src, stride, image);
        for (int z = 0; z < r.depth; z++) for (size_t y = 0; y < h; y++) {
            size_t off = (((z + r.zoffset) * (size_t)rows + r.yoffset / bh + y) * pitch) + r.xoffset / bw * bpb;
            memcpy(expected + off, src + z * image + y * stride, w);
        }
    }
    assert(last_write - first_write < t.L.size);
    assert(!nvn_deswizzle(&desc, lv, ly, storage, reference, pitch));
    assert(!memcmp(expected, reference, len));  // pool bytes are authoritative even before a submission
    memset(src, 0, image * r.depth);
    hash_calls = hash_bytes = 0;
    assert(wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));
    assert(hash_calls && hash_bytes < t.L.size);
    const char *compact = getenv("DM_VK_WT_COMPACT");
    int count = compact && !strcmp(compact, "0") ? 2 : 1;
    assert(vk_wt_bytes_saved == (2-count)*w*h*r.depth);
    vk_wt_bytes_saved = 0;
    assert(uploaded == count * w * h * r.depth && regions == count * r.depth && calls >= count && barriers >= 2);
    assert(!memcmp(gpu, expected, len));
    // A different serial over this image sees the updated equality baseline.
    tex_t peer = t; peer.serial += WT_BATCHES + 2;
    storage[-1] = 1; storage[t.L.size] = 2;
    assert(pkg_bytes_match(&im, &peer));
    storage[first_write] ^= 1; assert(!pkg_bytes_match(&im, &peer)); storage[first_write] ^= 1;
    storage[t.L.size - 1] ^= 1; assert(!pkg_bytes_match(&im, &peer)); storage[t.L.size - 1] ^= 1;
    assert(pkg_bytes_match(&im, &peer));

    // Raw writes on the very same dirty page, and on a page outside all staged
    // windows, must both send the caller down the ordinary upload path.
    im.pkg_stamp = generation; wt_uploaded(&t, &im, 1);
    write_texels(&t, &view, &r, src, stride, image);
    size_t same_page = first_write && ((uintptr_t)storage + first_write) % pg ? first_write - 1 : first_write;
    storage[same_page] ^= 0xff;
    assert(!wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));
    im.pkg_stamp = generation; wt_uploaded(&t, &im, 1);
    write_texels(&t, &view, &r, src, stride, image);
    size_t other = first_write > pg ? 0 : t.L.size - 1;
    dm_guest_write_prepare(storage + other, 1); storage[other]++;
    assert(!wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));

    im.pkg_stamp = generation; wt_uploaded(&t, &im, 1);
    write_texels(&t, &view, &r, src, stride, image);
    setenv("DM_NVN_WT_SUBREGION", "0", 1);
    assert(!wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));
    unsetenv("DM_NVN_WT_SUBREGION");
    tex_t alias = t; alias.serial += WT_BATCHES + 1;
    wt_uploaded(&alias, &im, 1);
    assert(!wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));
    im.pkg_stamp = generation; wt_uploaded(&t, &im, 1);
    write_texels(&t, &view, &r, src, stride, image);
    wt_drop_pool(t.pool);
    assert(!wt_upload(0, &im, &t, im.pkg_stamp, &uploaded));
    free(src); free(gpu); free(expected); free(reference); free(im.pkg_page_hashes); free(allocation);
}
int main(void) {
    check_hash_policy();
    VkBufferImageCopy a = {.imageExtent={8,8,1}}, b = a;
    b.imageOffset.x = 1; assert(!wt_covers(&b,&a));
    a.imageOffset.x = 2; b.imageExtent.width = 9; assert(wt_covers(&b,&a));
    b.imageSubresource.mipLevel = 1; assert(!wt_covers(&b,&a));
    run_case((nvn_texdesc){.target=1,.format=0x25,.width=512,.height=512,.depth=1,.levels=3}, 1, 0, (NVNcopyRegion){37, 19, 0, 9, 7, 1});
    // Non-block-sized extents at the BC1 mip edge; layer 2 of the array.
    run_case((nvn_texdesc){.target=4,.format=0x42,.width=257,.height=129,.depth=4,.levels=2}, 0, 2, (NVNcopyRegion){240, 120, 0, 17, 9, 1});
    run_case((nvn_texdesc){.target=2,.format=0x25,.width=128,.height=128,.depth=8,.levels=2}, 0, 0, (NVNcopyRegion){4, 5, 2, 7, 3, 2});
    free(scratch); return 0;
}
