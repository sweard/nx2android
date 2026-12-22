"""Check the LSFG 4 graph and the two DLL formats without game data or a Vulkan device."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import csrc


ANDROID = csrc.REPO / 'nxnative/dm/android'


class Lsfg4Test(unittest.TestCase):
    def run_c(self, program, *sources):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        with tempfile.TemporaryDirectory() as tmp:
            c, exe = Path(tmp) / 'test.c', Path(tmp) / 'test'
            c.write_text(program, encoding='utf-8')
            includes = [ANDROID, ANDROID / 'compat/include', ANDROID.parent / 'third_party/vulkan-headers/include']
            subprocess.run([cc, '-std=c11', *['-I' + str(p) for p in includes], str(c),
                            *[str(ANDROID / s) for s in sources], '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_shader_sets(self):
        self.run_c(r'''
#include <assert.h>
#include "lossless_dll.c"

// A PE32+ section with one RCDATA entry per shader, one language each.
static uint8_t file[4096];
static void put(int pos, uint32_t v) { memcpy(file + pos, &v, 4); }
static void make(unsigned offset) {
    memset(file, 0, sizeof file);
    put(0, 0x5a4d); put(60, 64); put(64, 0x4550); put(70, 1); put(84, 136);
    put(88, 0x20b); put(88+108, 3); put(88+128, 512); put(88+132, 3584);
    put(224+12, 512); put(224+16, 3584); put(224+20, 512);
    unsigned n = offset ? 25 : 32;
    put(512+14, 1); put(528, 10); put(532, RESOURCE_DIRECTORY | 24);
    put(536+14, n);
    for (unsigned i = 0; i < n; ++i) {
        unsigned lang = 320 + i*40, code = 2304 + i*32;
        unsigned id = offset ? offset + (i < 2 ? 255 : 278) + i : 401 + i;
        put(552+i*8, id); put(556+i*8, RESOURCE_DIRECTORY | lang);
        put(512+lang+14, 1); put(512+lang+20, lang+24);
        put(512+lang+24, code); put(512+lang+28, 32);
        put(code, offset ? 0x07230203 : 0x43425844);
    }
}
int main(void) {
    lsfg_shader s[LSFG4_COUNT];
    for (int off = 49; off <= 98; off += 49) {
        make(off);
        assert(lsfg_dll_shaders(file, sizeof file, off, s));
        assert(!lsfg_dll_shaders(file, sizeof file, 147-off, s));
        assert(!lsfg_dll_dxbc(file, sizeof file, s));
    }
    make(0);
    assert(shader_resources(file, sizeof file, 0, 1, s));
    assert(!lsfg_dll_shaders(file, sizeof file, 98, s));
    assert(!lsfg_dll_dxbc(file, sizeof file, s));  // right IDs and magic, unknown payload
    for (unsigned i=0; i<32; ++i) assert(!s[i].words);
    assert(!shader_resources(file, sizeof file-1, 0, 1, s));
    file[550] = 33; put(552+32*8, 401); put(556+32*8, RESOURCE_DIRECTORY | 320);
    assert(!shader_resources(file, sizeof file, 0, 1, s));  // duplicate
    make(0); put(512+320+14, 2);
    assert(!shader_resources(file, sizeof file, 0, 1, s));  // ambiguous language
}
''', 'compat/sha256.c')

    def test_apk_default_and_import_precedence(self):
        src = csrc.read(ANDROID / 'gfx_vk_lsfg.c')
        self.run_c(r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <vulkan/vulkan_core.h>
#include "lossless_dll.h"
#define VKLOG(...) ((void)0)
typedef int AAssetManager, AAsset;
enum { AASSET_MODE_STREAMING };
''' + csrc.between(src, 'static _Atomic int available;', 'static int same_file(') + r'''
static int imported, packaged, attempts, closed, short_read, resets;
static struct { unsigned epoch; int v4; } programs;
static AAssetManager manager;
AAssetManager *dm_front_assets(void) { return &manager; }
static AAsset *AAssetManager_open(AAssetManager *m, const char *name, int mode) {
    assert(m == &manager && !strcmp(name, "lsfg/Lossless.dll"));
    ++attempts;
    return packaged ? &packaged : NULL;
}
static off_t AAsset_getLength(AAsset *a) { return 64; }
static int AAsset_read(AAsset *a, void *dst, size_t n) {
    if (short_read) return 0;
    if (n > 17) n = 17;
    memset(dst, *a, n);
    return (int)n;
}
static void AAsset_close(AAsset *a) { ++closed; }
static int open_dll(struct stat *info) { info->st_size = 64; return imported ? 1 : -1; }
static int same_file(const struct stat *a, const struct stat *b) { return a->st_size == b->st_size; }
static void *read_dll(int fd, const struct stat *info) { return memset(malloc(64), imported, 64); }
#define close(fd) ((void)0)
static int shader_set(void *ptr, size_t size, lsfg_shader *shaders) {
    unsigned char *bytes = ptr;
    assert(size == 64 && bytes[0] == bytes[63]);
    return bytes[0];
}
static int supported(int model) { return model == MODEL_31 || model == MODEL_40; }
static void vk_lsfg_forget(void) { ++resets; }
static void vk_lsfg_destroy(void) {}
static void reset_build_retry(void) {}
static VkResult wait_queue(void) { return VK_SUCCESS; }
static void destroy_programs(void) { programs.epoch = programs.v4 = 0; }
#define create_pass(...) VK_SUCCESS
#define create_programs4(shaders) VK_SUCCESS
''' + csrc.function(src, 'static void *read_source(') + csrc.function(
            src, 'int vk_lsfg_poll(') + csrc.function(src, 'static VkResult create_programs(void) {') + r'''
static int poll(void) {
    static uint64_t now;
    return vk_lsfg_poll(now += 1000000000ull);
}
int main(void) {
    packaged = MODEL_40;
    short_read = 1;
    assert(!poll() && !vk_lsfg_available() && attempts == closed);
    short_read = 0;
    assert(poll() && atomic_load(&available) == MODEL_40 && !create_programs() && programs.v4);
    assert(!poll() && attempts == 3 && closed == 3);
    imported = MODEL_31;
    assert(poll() && atomic_load(&available) == MODEL_31 && !create_programs() && !programs.v4);
    assert(!poll() && attempts == 3 && resets == 3);
    imported = 0;
    assert(poll() && atomic_load(&available) == MODEL_40 && !create_programs() && programs.v4);
    assert(attempts == 5 && closed == 5);
    imported = MODEL_40;
    assert(!poll() && dll_source == DLL_FILE && !programs.epoch);
    imported = packaged = 0;
    assert(poll() && !vk_lsfg_available());
    assert(!poll() && attempts == 6);
}
''')

    def test_model_requirements(self):
        src = csrc.read(ANDROID / 'gfx_vk_lsfg.c')
        self.run_c(r'''
#include <vulkan/vulkan_core.h>
#include <assert.h>
static struct {
    VkPhysicalDeviceProperties props;
    int has_dtiming, has_robust2, has_vulkan_memory_model;
    int has_storage_image_extended_formats, has_storage_image_write_without_format;
} V;
static VkFormat missing;
static int format_supports(VkFormat f, VkFormatFeatureFlags features) { return f != missing; }
''' + csrc.between(src, 'static const VkFormat work_format', 'static struct {') + csrc.between(
            src, 'enum { MODEL_NONE', 'int vk_lsfg_available(') + csrc.function(src, 'static int supported(') + r'''
int main(void) {
    VkPhysicalDeviceLimits *l = &V.props.limits;
    V.has_storage_image_extended_formats = V.has_storage_image_write_without_format = 1;
    l->maxComputeWorkGroupInvocations = 1024;
    l->maxComputeWorkGroupSize[0] = l->maxComputeWorkGroupSize[1] = 32;
    l->maxPerStageDescriptorStorageImages = l->maxDescriptorSetStorageImages = 8;
    V.props.apiVersion = VK_API_VERSION_1_3;
    V.has_vulkan_memory_model = 1;
    assert(!supported(MODEL_NONE) && !supported(MODEL_31) && supported(MODEL_40));
    V.has_dtiming = V.has_robust2 = 1;
    missing = VK_FORMAT_R16G16_SFLOAT;
    assert(supported(MODEL_31) && !supported(MODEL_40));
    missing = VK_FORMAT_UNDEFINED;
    l->maxDescriptorSetStorageImages = 7;
    assert(supported(MODEL_31) && !supported(MODEL_40));
    l->maxDescriptorSetStorageImages = 8;
    V.has_vulkan_memory_model = 0;
    assert(supported(MODEL_31) && !supported(MODEL_40));
    V.has_vulkan_memory_model = 1;
    V.props.apiVersion = VK_API_VERSION_1_2;
    assert(supported(MODEL_31) && !supported(MODEL_40));
}
''')

    def test_graph_and_history(self):
        src = csrc.read(ANDROID / 'gfx_vk_lsfg.c')
        header = csrc.read(ANDROID / 'gfx_vk_lsfg.h')
        self.run_c(r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "lossless_dll.h"
#define VKLOG(...) ((void)0)
''' + csrc.between(header, 'typedef struct {', 'VkResult vk_fg_create_image(') + csrc.between(
            src, 'enum {\n    LEVELS', '// Only the present thread') + csrc.between(
            src, 'typedef struct { unsigned uniform', 'static int compatible_shader(') + csrc.between(
            src, 'typedef struct {\n    frame_image *half', 'void vk_fg_destroy_image(') + r'''
static unsigned sets, limit, wave, clears, jobs, midpoints;
static struct { unsigned read, written; VkImageUsageFlags usage; } image[MAX_IMAGES];
typedef struct { unsigned reads[13], writes[8], nr, nw; } descriptor;
static descriptor descriptors[730];
static const unsigned black_edge[] = {BLACK_BORDER, EDGE};
static VkResult vk_fg_create_image(frame_image *im, VkExtent2D size, VkFormat fmt, VkImageUsageFlags usage) {
    assert(size.width && size.height);
    im->image = (VkImage)(uintptr_t)im;
    im->view = (VkImageView)(uintptr_t)im;
    image[im - fg.images].usage = usage;
    return VK_SUCCESS;
}
#define vkCreateDescriptorPool(dev, info, alloc, out) (limit = (info)->maxSets, VK_SUCCESS)
#define vkAllocateDescriptorSets(dev, info, out) (assert(sets < limit && sets < 730), *(out) = (VkDescriptorSet)(uintptr_t)&descriptors[sets++], VK_SUCCESS)
#define vkUpdateDescriptorSets(dev, n, writes, m, copies) update(n, writes)
static void update(unsigned n, const VkWriteDescriptorSet *w) {
    assert(n <= MAX_BINDINGS);
    for (unsigned i = 0; i < n; ++i) {
        unsigned b = w[i].dstBinding;
        if (b == 0) { assert(w[i].pBufferInfo->range == 32 && !w[i].pBufferInfo->offset); continue; }
        if (b < 32) { assert(w[i].pImageInfo->sampler); continue; }
        frame_image *im = (frame_image *)(uintptr_t)w[i].pImageInfo->imageView;
        assert(im && im >= fg.images && im < fg.images + fg.images_used);
        unsigned idx = im - fg.images;
        if (b < 48) descriptors[sets-1].reads[descriptors[sets-1].nr++] = idx;
        else descriptors[sets-1].writes[descriptors[sets-1].nw++] = idx;
    }
}
#define vkCmdPipelineBarrier(...) (++wave)
#define vkCmdClearColorImage(cb, im, ...) clear((frame_image *)(uintptr_t)(im))
static void clear(frame_image *im) {
    assert(image[im-fg.images].usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT);
    image[im-fg.images].written = wave;
    ++clears;
}
static void dispatch_job(VkCommandBuffer cb, const lsfg_job *job) {
    assert(job->groups.width && job->groups.height);
    unsigned s = (descriptor *)(uintptr_t)job->set - descriptors;
    assert(s < sets);
    ++jobs;
    for (unsigned i = 0; i < descriptors[s].nr; ++i) {
        unsigned k = descriptors[s].reads[i];
        assert(image[k].written && image[k].written < wave);
        image[k].read = wave;
    }
    for (unsigned i = 0; i < descriptors[s].nw; ++i) {
        unsigned k = descriptors[s].writes[i];
        assert(image[k].written < wave && image[k].read < wave);
        image[k].written = wave;
        if (&fg.images[k] == fg.output) { assert(job->pass == programs.passes + 3); ++midpoints; }
    }
}
#define create_pass(...) VK_SUCCESS
''' + csrc.between(src, 'static frame_image *graph_image(', 'static void create_graph_images(') + csrc.function(
            src, 'static VkResult bind_job(') + csrc.between(src, 'int vk_lsfg_has_history(void) {', 'static void initialize_images(') + csrc.function(
            src, 'void vk_lsfg_submitted(') + r'''
#include "gfx_vk_lsfg4.inc"
uint32_t *lsfg4_compile(lsfg_shader input, uint64_t expected, size_t *size) { abort(); }
static void check(int w, int h, int levels, int count, unsigned total) {
    memset(&fg, 0, sizeof fg);
    memset(image, 0, sizeof image);
    memset(descriptors, 0, sizeof descriptors);
    sets = clears = wave = 0;
    fg.size = (VkExtent2D){w,h};
    fg.samplers[BLACK_BORDER] = (VkSampler)1; fg.samplers[EDGE] = (VkSampler)2;
    lsfg_graph graph = {0};
    create_frame_images(&graph);
    assert(!create_graph4(&graph));
    assert(fg4.levels == levels && fg.images_used == count && sets == total*2);
    for (unsigned f = 0; f < 10; ++f) {
        if (f == 5) vk_lsfg_forget();
        assert(vk_lsfg_has_history() == (f != 0 && f != 5));
        int generate = vk_lsfg_has_history() && f != 3;
        image[fg.input[f%2]-fg.images].written = ++wave;
        jobs = midpoints = 0;
        record4(NULL, generate);
        assert(midpoints == generate && jobs == (generate ? total : 1 + (levels > 7) + 6*levels));
        assert(clears == (f < 5 ? 2 : 3));
        vk_lsfg_submitted();
    }
}
int main(void) {
    programs.v4 = 1;
    check(257, 259, 5, 201, 204);
    check(1280, 720, 7, 261, 268);
    check(1920, 1080, 8, 294, 301);
    check(8192, 4320, 10, 354, 365);
    programs.v4 = 0;
    vk_lsfg_forget();
    vk_lsfg_submitted(); assert(!vk_lsfg_has_history());
    vk_lsfg_submitted(); assert(vk_lsfg_has_history());
}
''')
