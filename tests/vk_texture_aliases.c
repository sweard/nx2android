#include "../nxnative/dm/android/dm_settings.h"
#include "../nxnative/dm/gfx/nvn/hle_nvn.c"
#include "../nxnative/dm/android/gfx_vk.h"
#define API(name) ((NVNT_##name)h_nvnBootstrapLoader(#name))
static NVNprogram alias_program;
#include "fixtures/recorded_texture_srgb.h"
int __wrap_prog_key(const prog_t *p,unsigned stage,uint8_t key[8]) {
    (void)p;if(stage>=2)return 0;memset(key,0,8);key[7]=stage?0x72:0x71;return 1;
}
static void check_packaged_identity(NVNdevice *device) {
    static _Alignas(16384) uint8_t storage[0x10000],seed[0x10000];
    memset(seed,0x80,sizeof seed);
    NVNmemoryPoolBuilder pb;NVNmemoryPool pool;
    API(nvnMemoryPoolBuilderSetDefaults)(&pb);API(nvnMemoryPoolBuilderSetDevice)(&pb,device);
    API(nvnMemoryPoolBuilderSetFlags)(&pb,NVN_MEMORY_POOL_FLAGS_CPU_CACHED|NVN_MEMORY_POOL_FLAGS_GPU_CACHED);
    API(nvnMemoryPoolBuilderSetStorage)(&pb,storage,sizeof storage);assert(API(nvnMemoryPoolInitialize)(&pool,&pb));
    NVNtextureBuilder tb;NVNtexture objects[3];
    API(nvnTextureBuilderSetDefaults)(&tb);API(nvnTextureBuilderSetDevice)(&tb,device);
    API(nvnTextureBuilderSetTarget)(&tb,NVN_TEXTURE_TARGET_2D);API(nvnTextureBuilderSetSize2D)(&tb,8,8);
    for(int first=0;first<2;first++) for(int plain_first=0;plain_first<2;plain_first++) {
        // Separate storage keeps each creation/lookup order independent.
        API(nvnTextureBuilderSetStorage)(&tb,&pool,(first*2+plain_first)*0x4000);
        NVNformat aformat=first?NVN_FORMAT_RGBA8_SRGB:NVN_FORMAT_RGBA8;
        NVNformat bformat=first?NVN_FORMAT_RGBA8:NVN_FORMAT_RGBA8_SRGB;
        if(plain_first) {
            API(nvnTextureBuilderSetFormat)(&tb,bformat);
            API(nvnTextureBuilderSetPackagedTextureData)(&tb,NULL);assert(API(nvnTextureInitialize)(&objects[2],&tb));
        }
        API(nvnTextureBuilderSetFormat)(&tb,aformat);
        API(nvnTextureBuilderSetPackagedTextureData)(&tb,seed);assert(API(nvnTextureInitialize)(&objects[0],&tb));
        API(nvnTextureBuilderSetFormat)(&tb,bformat);assert(API(nvnTextureInitialize)(&objects[1],&tb));
        if(!plain_first) {
            API(nvnTextureBuilderSetPackagedTextureData)(&tb,NULL);assert(API(nvnTextureInitialize)(&objects[2],&tb));
        }
        assert(!((tex_t*)&objects[0])->has_layout && !((tex_t*)&objects[1])->has_layout);
        mtl_sub_begin();
        vkimg_t *gpu=plain_first?vk_tex((tex_t*)&objects[2]):NULL;
        vkimg_t *a=vk_tex((tex_t*)&objects[0]),*b=vk_tex((tex_t*)&objects[1]);
        if(!plain_first)gpu=vk_tex((tex_t*)&objects[2]);
        assert(a && b && gpu && a!=b && b==gpu);
        assert(mtl_wait(mtl_sub_commit(),UINT64_MAX));
        for(int i=0;i<3;i++)API(nvnTextureFinalize)(&objects[i]);
    }
    API(nvnMemoryPoolFinalize)(&pool);
    puts("PASS: packaged/plain same-format peers share in both creation orders; new format peers stay separate");
}
static void check_rgba8_pixels(NVNtexture *tex, unsigned w, unsigned h, const uint8_t *expected) {
    size_t bytes = (size_t)w * h * 4;
    mtl_sub_begin(); vkimg_t *im = vk_tex((tex_t *)tex); assert(im);
    VkBuffer buf; VkDeviceSize off; uint8_t *result = vk_scratch(bytes, 16, &buf, &off);
    VkBufferImageCopy copy = {off, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {0, 0, 0}, {w, h, 1}};
    vk_img_barrier_all(vk_cmd());
    vkCmdCopyImageToBuffer(vk_cmd(), im->img, VK_IMAGE_LAYOUT_GENERAL, buf, 1, &copy);
    VkMemoryBarrier host = {VK_STRUCTURE_TYPE_MEMORY_BARRIER, NULL, VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(vk_cmd(), VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &host, 0, NULL, 0, NULL);
    assert(mtl_wait(mtl_sub_commit(), UINT64_MAX));
    assert(!memcmp(result, expected, bytes));
}
// End-to-end upload byte count and GPU readback through the ordinary texture
// lookup. Use NX2A_WRITE_TEXELS=1 with the existing standalone Android fixture.
static void check_write_texels(NVNdevice *device, NVNqueue *queue, int enabled) {
    setenv("DM_NVN_WT_SUBREGION", enabled ? "1" : "0", 1);
    enum { W = 512, H = 512, BYTES = W * H * 4 };
    static _Alignas(16384) uint8_t storage[BYTES + 0x4000], seed[BYTES], expected[BYTES];
    NVNmemoryPoolBuilder pb; NVNmemoryPool pool;
    API(nvnMemoryPoolBuilderSetDefaults)(&pb); API(nvnMemoryPoolBuilderSetDevice)(&pb, device);
    API(nvnMemoryPoolBuilderSetFlags)(&pb, NVN_MEMORY_POOL_FLAGS_CPU_CACHED | NVN_MEMORY_POOL_FLAGS_GPU_CACHED);
    API(nvnMemoryPoolBuilderSetStorage)(&pb, storage, sizeof storage); assert(API(nvnMemoryPoolInitialize)(&pool, &pb));
    NVNtextureBuilder tb; NVNtexture tex;
    API(nvnTextureBuilderSetDefaults)(&tb); API(nvnTextureBuilderSetDevice)(&tb, device);
    API(nvnTextureBuilderSetTarget)(&tb, NVN_TEXTURE_TARGET_2D); API(nvnTextureBuilderSetSize2D)(&tb, W, H);
    API(nvnTextureBuilderSetFormat)(&tb, NVN_FORMAT_RGBA8); API(nvnTextureBuilderSetStorage)(&tb, &pool, 0);
    memset(seed, 0x32, BYTES); memset(expected, 0x32, BYTES);
    API(nvnTextureBuilderSetPackagedTextureData)(&tb, seed); assert(API(nvnTextureInitialize)(&tex, &tb));
    mtl_sub_begin();
    vkimg_t *resident = vk_tex((tex_t *)&tex);
    assert(resident && !!resident->pkg_page_hashes == enabled);
    assert(mtl_wait(mtl_sub_commit(), UINT64_MAX));
    extern uint64_t g_pkg_bytes;
    uint8_t patch[8 * 8 * 4]; NVNcopyRegion r = {40, 40, 0, 8, 8, 1};
    for (int pass = 0; pass < 2; pass++) {
        memset(patch, 50 + enabled * 2 + pass, sizeof patch);
        API(nvnTextureWriteTexels)(&tex, NULL, &r, patch);
        for (int y = 0; y < 8; y++) memcpy(expected + ((40 + y) * W + 40) * 4, patch + y * 32, 32);
    }
    uint64_t before = g_pkg_bytes;
    check_rgba8_pixels(&tex, W, H, expected);
    fprintf(stderr, "WriteTexels enabled=%d: %llu bytes, all %d pixels match\n", enabled, (unsigned long long)(g_pkg_bytes - before), W * H);
    assert(g_pkg_bytes - before == (enabled ? 2 * sizeof patch : BYTES));
    // Write the shared image through a second texture after either upload path.
    NVNtexture alias;
    API(nvnTextureBuilderSetPackagedTextureData)(&tb, NULL);
    assert(API(nvnTextureInitialize)(&alias, &tb));
    mtl_sub_begin();
    assert(vk_tex((tex_t *)&tex) == resident && vk_tex((tex_t *)&alias) == resident);
    assert(mtl_wait(mtl_sub_commit(), UINT64_MAX));
    NVNcommandBuffer cb;
    assert(API(nvnCommandBufferInitialize)(&cb, device));
    API(nvnCommandBufferAddCommandMemory)(&cb, &pool, BYTES, 0x4000);
    NVNcopyRegion full = {0, 0, 0, W, H, 1};
    const float green[4] = {0, 1, 0, 1};
    API(nvnCommandBufferBeginRecording)(&cb);
    API(nvnCommandBufferClearTexture)(&cb, &alias, NULL, &full, green, 15);
    NVNcommandHandle cmd = API(nvnCommandBufferEndRecording)(&cb);
    API(nvnQueueSubmitCommands)(queue, 1, &cmd);
    API(nvnQueueFinish)(queue);
    assert(resident->gpu_w);

    // Mark guest storage dirty without changing its bytes. The GPU clear wins.
    before = g_pkg_bytes;
    dm_guest_write_prepare(storage, 1);
    assert(nvn_dirty_since_span(resident->pkg_span, storage, BYTES, resident->pkg_stamp));
    for (int i = 0; i < BYTES; i += 4) memcpy(seed + i, (uint8_t[]){0, 255, 0, 255}, 4);
    check_rgba8_pixels(&tex, W, H, seed);
    assert(g_pkg_bytes == before);

    // An actual CPU edit through the alias must restore the whole guest image.
    NVNcopyRegion pixel = {41, 42, 0, 1, 1, 1};
    const uint8_t replacement[4] = {9, 17, 31, 63};
    API(nvnTextureWriteTexels)(&alias, NULL, &pixel, replacement);
    memcpy(expected + (42 * W + 41) * 4, replacement, 4);
    check_rgba8_pixels(&tex, W, H, expected);
    assert(g_pkg_bytes - before == BYTES);
    fprintf(stderr, "GPU alias: dirty-only lookup uploaded 0 bytes; changed alias uploaded %d bytes; all pixels match twice\n", BYTES);
    API(nvnCommandBufferFinalize)(&cb);
    API(nvnTextureFinalize)(&alias);
    API(nvnTextureFinalize)(&tex); API(nvnMemoryPoolFinalize)(&pool);
}
// Use the real NVN downsample recording, including independently sized source
// and destination rectangles. The untouched part of a larger target stays red.
static void check_resolve_bounds(NVNdevice *device, NVNqueue *queue, int srgb, int smaller_dst) {
    enum { W = 1920, H = 1080, DST = 48 << 20, CMD = 60 << 20 };
    static _Alignas(16384) uint8_t storage[CMD + 0x4000], expected[W * H * 4];
    int sw = smaller_dst ? W : 1280, sh = smaller_dst ? H : 720;
    int dw = smaller_dst ? 1280 : W, dh = smaller_dst ? 720 : H;
    NVNmemoryPoolBuilder pb; NVNmemoryPool pool;
    API(nvnMemoryPoolBuilderSetDefaults)(&pb); API(nvnMemoryPoolBuilderSetDevice)(&pb,device);
    API(nvnMemoryPoolBuilderSetFlags)(&pb,NVN_MEMORY_POOL_FLAGS_CPU_CACHED | NVN_MEMORY_POOL_FLAGS_GPU_CACHED);
    API(nvnMemoryPoolBuilderSetStorage)(&pb,storage,sizeof storage); assert(API(nvnMemoryPoolInitialize)(&pool,&pb));
    NVNtextureBuilder tb; NVNtexture src, dst;
    API(nvnTextureBuilderSetDefaults)(&tb); API(nvnTextureBuilderSetDevice)(&tb,device);
    API(nvnTextureBuilderSetFormat)(&tb,srgb ? NVN_FORMAT_RGBA8_SRGB : NVN_FORMAT_RGBA8);
    API(nvnTextureBuilderSetTarget)(&tb,NVN_TEXTURE_TARGET_2D_MULTISAMPLE);
    API(nvnTextureBuilderSetSize2D)(&tb,sw,sh); API(nvnTextureBuilderSetSamples)(&tb,4);
    API(nvnTextureBuilderSetStorage)(&tb,&pool,0); assert(API(nvnTextureInitialize)(&src,&tb));
    API(nvnTextureBuilderSetTarget)(&tb,NVN_TEXTURE_TARGET_2D);
    API(nvnTextureBuilderSetSize2D)(&tb,dw,dh); API(nvnTextureBuilderSetSamples)(&tb,0);
    API(nvnTextureBuilderSetStorage)(&tb,&pool,DST); assert(API(nvnTextureInitialize)(&dst,&tb));
    mtl_sub_begin();
    vkimg_t *s = vk_tex((tex_t *)&src), *d = vk_tex((tex_t *)&dst);
    assert(s && d && s->samples == 4 && d->samples == 1 && (s->fmt != d->fmt) == srgb);
    assert(mtl_wait(mtl_sub_commit(),UINT64_MAX));
    NVNcommandBuffer cb; assert(API(nvnCommandBufferInitialize)(&cb,device));
    API(nvnCommandBufferAddCommandMemory)(&cb,&pool,CMD,0x4000);
    NVNcopyRegion sr = {0,0,0,sw,sh,1}, dr = {0,0,0,dw,dh,1};
    const float green[4] = {0,1,0,1}, red[4] = {1,0,0,1};
    API(nvnCommandBufferBeginRecording)(&cb);
    API(nvnCommandBufferClearTexture)(&cb,&dst,NULL,&dr,red,15);
    API(nvnCommandBufferClearTexture)(&cb,&src,NULL,&sr,green,15);
    API(nvnCommandBufferDownsample)(&cb,&src,&dst);
    NVNcommandHandle cmd = API(nvnCommandBufferEndRecording)(&cb);
    API(nvnQueueSubmitCommands)(queue,1,&cmd); API(nvnQueueFinish)(queue);
    for (int y=0; y<dh; y++) for (int x=0; x<dw; x++) {
        int i = 4*(y*dw+x), inside = x<sw && y<sh;
        expected[i] = inside ? 0 : 255; expected[i+1] = inside ? 255 : 0; expected[i+3] = 255;
    }
    check_rgba8_pixels(&dst,dw,dh,expected);
    fprintf(stderr,"PASS resolve %dx%d 4x -> %dx%d temporary=%d pixels=%d\n",sw,sh,dw,dh,srgb,dw*dh);
    API(nvnCommandBufferFinalize)(&cb); API(nvnTextureFinalize)(&src); API(nvnTextureFinalize)(&dst);
    API(nvnMemoryPoolFinalize)(&pool);
}
int __wrap_main(void) {
    void crash_install(void);crash_install();
    setenv("DM_VK_ASYNC_PIPE","0",1);setenv("DM_VK_NOPREWARM","1",1);
    NVNdeviceBuilder db;NVNdevice device;
    API(nvnDeviceBuilderSetDefaults)(&db);assert(API(nvnDeviceInitialize)(&device,&db));
    NVNqueueBuilder qb;NVNqueue queue;
    API(nvnQueueBuilderSetDefaults)(&qb);API(nvnQueueBuilderSetDevice)(&qb,&device);assert(API(nvnQueueInitialize)(&queue,&qb));
    assert(API(nvnProgramInitialize)(&alias_program,&device));((prog_t *)&alias_program)->nstage=2;
    if (getenv("NX2A_RESOLVE_BOUNDS")) {
        for (int s=0; s<2; s++) for (int d=0; d<2; d++) check_resolve_bounds(&device,&queue,s,d);
    } else if (getenv("NX2A_WRITE_TEXELS")) {
        for (int enabled = 0; enabled <= 1; enabled++) check_write_texels(&device, &queue, enabled);
    }
    else if(getenv("NX2A_ALIAS_PACKAGED"))check_packaged_identity(&device);
    else {check_texture_srgb_aliases(&device,&queue);puts("PASS: 4096 pixels across 8 format pairs, both writer orders and cached alternating writes");}
    API(nvnProgramFinalize)(&alias_program);API(nvnQueueFinalize)(&queue);API(nvnDeviceFinalize)(&device);
    return 0;
}
