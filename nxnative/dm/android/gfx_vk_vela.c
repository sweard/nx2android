// Vela 0.35.0 SDR 2x. The bridge runs QCOM block matching or the Package 40 MLFI FG2 graph.
#include "gfx_vk_vela.h"
#include "gfx_vk_lsfg.h"
#include <android/asset_manager.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/system_properties.h>
#include <time.h>
#include <unistd.h>

extern pthread_mutex_t g_vk_queue_mu;
extern AAssetManager *dm_front_assets(void);
extern const char *dm_front_private_dir(void) __attribute__((weak));

// BananaNative vela.h uses graph ID 1 for FG2, independent of the saved menu value.
enum { VELA_FG_MLFI_FG2 = 1, VELA_FG_FAST_HARDWARE = 6 };
typedef struct {
    VkImage source;
    VkOffset3D crop[2];
    uint64_t ticket;
    int interpolate, dispatch;   // plan 0 is serial with four HVX threads
    VkExtent2D target;
    VkImage midpoint;
    VkImageView midpoint_view;
} vela_fg_input;
typedef struct {
    VkImage image;
    VkImageView view;
    double pack_ms, htp_queue_ms, htp_ms;
    uint64_t htp_overlaps;
    int busy;
} vela_fg_output;
// BananaNative 966fb4c1 through 68994943 share this dispatch ABI and stats layout.
typedef struct {
    int active;
    unsigned inputs, pairs, generated, busy, cuts, errors, rejected, fg_calls, sr_calls;
    uint64_t overlaps;
    double pack_ms, fg_queue_ms, fg_ms, sr_queue_ms, sr_ms;
} vela_dispatch_stats;
typedef VkResult (*vela_submit)(VkCommandBuffer, VkFence);

static _Atomic int available;
static PFN_vkGetInstanceProcAddr get_instance;
static int (*interpolate_dispatch)(int, const vela_fg_input *, VkFormat, vela_submit, vela_fg_output *, vela_dispatch_stats *);
static int pan_stage, dispatch_plan;
static frame_image midpoint;
static VkExtent2D size;
static uint64_t history_ticket;
static VkOffset3D history_crop[2];
static VkFormat history_fmt;
static const char *const files[] = {"activity.spv", "mlfi/mlfi_fg2_192_s160_3lvl_u8.bin",
    "mlfi/pack_mlfi_qrgb.spv", "mlfi/pack_mlfi_fused.spv", "mlfi/decode_mlfi_s1.spv",
    "mlfi/decode_mlfi_s3.spv", "mlfi/warp_mlfi.spv", NULL};
static const char *const hardware_files[] = {"mlfi/qcom_bm_luma.spv", "mlfi/qcom_bm_motion.spv",
    "mlfi/warp_mlfi_bm.spv", NULL};
static const char *const old_files[] = {"edge_snap480.spv", NULL};
static const char *const pan_files[] = {"activity_detail.spv",
    "mlfi/edge_snap480_1.spv", "mlfi/edge_snap480_2.spv",
    "mlfi/pan_est_0.spv", "mlfi/pan_est_1.spv", "mlfi/pan_est_2.spv", "mlfi/pan_est_3.spv",
    "mlfi/pan_est_4.spv", "mlfi/pan_est_5.spv", "mlfi/pan_est_6.spv", "mlfi/pan_est_7.spv", NULL};

static int has_asset(AAssetManager *manager, const char *name) {
    char key[96];
    snprintf(key, sizeof key, "vela/fg/%s", name);
    AAsset *asset = AAssetManager_open(manager, key, AASSET_MODE_UNKNOWN);
    if (!asset) return 0;
    AAsset_close(asset);
    return 1;
}

static int vk_vela_npu_supported(void) {
    char soc[PROP_VALUE_MAX] = "";
    __system_property_get("ro.soc.model", soc);
    return !strcasecmp(soc, "SM8850");
}
// Return candidate modes. The HTP graph is SoC-specific, the GPU path is driver-specific.
int vk_vela_packaged(void) {
    AAssetManager *manager = dm_front_assets();
    if (!manager) return 0;
    for (unsigned i = 0; files[i]; i++) if (!has_asset(manager, files[i])) return 0;
    // Probe the APK, never the private directory left by a previous install.
    pan_stage = !has_asset(manager, old_files[0]);
    for (unsigned i = 0; pan_files[i]; i++)
        if (has_asset(manager, pan_files[i]) != pan_stage) return 0;
    int modes = vk_vela_npu_supported() ? 1 << FG_MLFI_FG2 : 0;
    if (!pan_stage) return modes;
    for (unsigned i = 0; hardware_files[i]; i++)
        if (!has_asset(manager, hardware_files[i])) return modes;
    return modes | (1 << FG_FAST_HARDWARE);
}
void vk_vela_configure(PFN_vkGetInstanceProcAddr loader, int modes) {
    get_instance = loader;
    atomic_store(&available, modes);
}
int vk_vela_modes(void) { return atomic_load(&available); }
void vk_vela_forget(void) { history_ticket = 0; }
int vk_vela_has_history(uint64_t ticket, VkFormat fmt, const VkOffset3D crop[2]) {
    return history_ticket && ticket == history_ticket + 1 && fmt == history_fmt && !memcmp(crop, history_crop, sizeof history_crop);
}

static int unpack(const char *dir, const char *name) {
    char key[96], path[PATH_MAX];
    snprintf(key, sizeof key, "vela/fg/%s", name);
    if (snprintf(path, sizeof path, "%s/%s", dir, name) >= (int)sizeof path) return 0;
    AAsset *asset = AAssetManager_open(dm_front_assets(), key, AASSET_MODE_STREAMING);
    if (!asset) return 0;
    FILE *dst = fopen(path, "wb");
    int ok = 0;
    if (dst) {
        char block[16384];
        int n;
        while ((n = AAsset_read(asset, block, sizeof block)) > 0) {
            if (fwrite(block, 1, n, dst) != (size_t)n) break;
        }
        ok = fclose(dst) == 0 && n == 0;
    }
    AAsset_close(asset);
    return ok;
}

// Only the present thread uses this bridge. Separate the time blocked on its Vulkan
// fences from QNN graphExecute, without adding a fence or serializing a submission.
static double fence_ms;
static double clock_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000.0 + t.tv_nsec / 1e6;
}
static VKAPI_ATTR VkResult VKAPI_CALL time_fence(VkDevice device, uint32_t count, const VkFence *fences,
                                                 VkBool32 all, uint64_t timeout) {
    double begin = clock_ms();
    VkResult result = vkWaitForFences(device, count, fences, all, timeout);
    fence_ms += clock_ms() - begin;
    return result;
}
static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL bridge_proc(VkDevice device, const char *name) {
    if (!strcmp(name, "vkWaitForFences")) return (PFN_vkVoidFunction)time_fence;
    return vkGetDeviceProcAddr(device, name);
}
static void profile_frame(int backend, const vela_fg_output *out, double elapsed) {
    static int last;
    static unsigned n;
    static double pack, fence, lock, htp, total;
    if (last != backend) {
        last = backend;
        n = 0; pack = fence = lock = htp = total = 0;
    }
    if (!out->image) return;
    pack += out->pack_ms; fence += fence_ms; lock += out->htp_queue_ms; htp += out->htp_ms; total += elapsed;
    if (++n == 120) {
        VKLOG("[fg] Vela %s %u midpoints, ms/frame: pack %.2f (GPU fence %.2f), HTP lock %.2f, graphExecute %.2f, bridge total %.2f",
              fg_vela_name(backend), n, pack / n, fence / n, lock / n, htp / n, total / n);
        n = 0; pack = fence = lock = htp = total = 0;
    }
}
static int open_bridge(void) {
    typedef int (*init_fn)(VkInstance, VkPhysicalDevice, VkDevice, uint32_t, PFN_vkGetInstanceProcAddr,
                           PFN_vkGetDeviceProcAddr, const char *);
    const char *base = dm_front_private_dir ? dm_front_private_dir() : NULL;
    char root[PATH_MAX], fg[PATH_MAX], mlfi[PATH_MAX];
    if (!base || snprintf(root, sizeof root, "%s/vela", base) >= (int)sizeof root ||
        snprintf(fg, sizeof fg, "%s/fg", root) >= (int)sizeof fg ||
        snprintf(mlfi, sizeof mlfi, "%s/mlfi", fg) >= (int)sizeof mlfi) return 0;
    if ((mkdir(root, 0700) && errno != EEXIST) || (mkdir(fg, 0700) && errno != EEXIST) ||
        (mkdir(mlfi, 0700) && errno != EEXIST)) return 0;
    const char *const *extra = pan_stage ? pan_files : old_files;
    for (unsigned i = 0; files[i]; i++) if (!unpack(fg, files[i])) return 0;
    for (unsigned i = 0; extra[i]; i++) if (!unpack(fg, extra[i])) return 0;
    if (vk_vela_modes() & (1 << FG_FAST_HARDWARE)) {
        for (unsigned i = 0; hardware_files[i]; i++) if (!unpack(fg, hardware_files[i])) {
            VKLOG("[fg] Fast Hardware unavailable: cannot unpack %s", hardware_files[i]);
            atomic_fetch_and(&available, ~(1 << FG_FAST_HARDWARE));
            break;
        }
    }
    void *lib = dlopen("libbanana_vela.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) { VKLOG("[RED] Vela bridge: %s", dlerror()); return 0; }
    init_fn init = (init_fn)dlsym(lib, "vela_init");
    typeof(interpolate_dispatch) dispatch = dlsym(lib, "vela_interpolate_dispatch");
    if (!dispatch || !init || !init(V.inst, V.pd, V.dev, V.qf, get_instance, bridge_proc, root)) {
        dlclose(lib);
        return 0;
    }
    interpolate_dispatch = dispatch;
    const char *plan = getenv("DM_VELA_DISPATCH");
    if (plan && !strcmp(plan, "-1")) dispatch_plan = 2;   // BananaNative Auto for FG2
    else if (plan && plan[0] >= '0' && plan[0] <= '3' && !plan[1]) dispatch_plan = plan[0] - '0';
    if (pan_stage) {
        const char *flow = getenv("DM_VELA_FLOW"), *pan = getenv("DM_VELA_PAN");
        const char *motion = getenv("DM_VELA_LOW_MOTION"), *power = getenv("DM_VELA_POWER");
        VKLOG("[fg] Vela FG2 settings: dispatch=%d flow=%s pan=%s low_motion=%s power=%s",
              dispatch_plan, flow ? flow : "1", pan ? pan : "1", motion ? motion : "0", power ? power : "0");
    } else VKLOG("[fg] Vela 0.28 FG2 bridge: dispatch=%d", dispatch_plan);
    return 1;
}

static VkResult submit(VkCommandBuffer cb, VkFence fence) {
    VkSubmitInfo info = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1, .pCommandBuffers = &cb};
    vk_dq_before_queue();
    pthread_mutex_lock(&g_vk_queue_mu);
    VkResult rc = vkQueueSubmit(V.q, 1, &info, fence);
    pthread_mutex_unlock(&g_vk_queue_mu);
    return rc;
}

static int output_size(VkExtent2D next) {
    if (size.width == next.width && size.height == next.height) return 1;
    if (midpoint.image) {
        // Earlier present submissions can still sample the old output.
        vk_dq_before_queue();
        pthread_mutex_lock(&g_vk_queue_mu);
        VkResult rc = vkQueueWaitIdle(V.q);
        pthread_mutex_unlock(&g_vk_queue_mu);
        if (rc != VK_SUCCESS) return 0;
        vk_fg_destroy_image(&midpoint);
    }
    size = (VkExtent2D){0};
    vk_vela_forget();
    if (vk_fg_create_image(&midpoint, next, VK_FORMAT_R8G8B8A8_UNORM,
            VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT) != VK_SUCCESS) {
        vk_fg_destroy_image(&midpoint);
        return 0;
    }
    size = next;
    return 1;
}

static int color32(VkFormat fmt) {
    return fmt == VK_FORMAT_R8G8B8A8_UNORM || fmt == VK_FORMAT_R8G8B8A8_SRGB ||
           fmt == VK_FORMAT_B8G8R8A8_UNORM || fmt == VK_FORMAT_B8G8R8A8_SRGB ||
           fmt == VK_FORMAT_A2B10G10R10_UNORM_PACK32 || fmt == VK_FORMAT_A2R10G10B10_UNORM_PACK32;
}
int vk_vela_accepts(const vkimg_t *im, VkFormat fmt) {
    return im && color32(fmt) && color32(im->fmt) && im->layout == VK_IMAGE_LAYOUT_GENERAL &&
           im->samples == 1 && im->layers == 1 && im->d == 1 && im->aspect == VK_IMAGE_ASPECT_COLOR_BIT &&
           (im->usage & VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
}
int vk_vela_frame(int backend, vkimg_t *im, VkFormat fmt, const VkOffset3D crop[2], uint64_t ticket,
                  int interpolate, VkImage *image, VkImageView *view) {
    // Only NVN color windows are offered to Vela. GL imports may lack transfer usage.
    int x = crop[0].x, x1 = crop[1].x, y = crop[0].y, y1 = crop[1].y;
    if (y > y1) { int tmp = y; y = y1; y1 = tmp; }
    if (!ticket || !vk_vela_accepts(im, fmt) || x < 0 || y < 0 || x1 <= x || y1 <= y ||
        (uint32_t)x1 > im->w || (uint32_t)y1 > im->h) { vk_vela_forget(); return 0; }
    if (!interpolate_dispatch && !open_bridge()) {
        atomic_store(&available, 0);
        goto fail;
    }
    if (!(atomic_load(&available) & (1 << backend))) goto fail;
    VkExtent2D extent = {(uint32_t)(x1 - x), (uint32_t)(y1 - y)};
    if (!output_size(extent)) goto fail;
    vela_fg_input input = {.source = im->img, .crop = {{x, y, 0}, {x1, y1, 1}}, .ticket = ticket,
        .interpolate = interpolate && vk_vela_has_history(ticket, fmt, crop), .dispatch = dispatch_plan, .target = extent,
        .midpoint = midpoint.image, .midpoint_view = midpoint.view};
    vela_fg_output out = {0};
    // b13ff793 owns optional thermal-aware DCVS/HMX votes. A host TURBO vote
    // would override both its thermal limits and the default OEM policy.
    if (input.interpolate && fg_is_npu(backend) && !pan_stage) vk_vela_power(1);
    double begin = clock_ms();
    fence_ms = 0;
    VkFormat copy = fmt != im->fmt ? fmt : VK_FORMAT_UNDEFINED;
    vela_dispatch_stats stats;
    int id = backend == FG_FAST_HARDWARE ? VELA_FG_FAST_HARDWARE : VELA_FG_MLFI_FG2;
    int result = interpolate_dispatch(id, &input, copy, submit, &out, &stats);
    if (!result) goto fail;
    if (V.fg_trace)
        VKLOG("fgtrace graph game=%llu pair=%d idle=%d pack=%llu fence=%llu htp_wait=%llu inference=%llu",
              (unsigned long long)ticket, input.interpolate, result == VK_VELA_IDLE, (unsigned long long)(out.pack_ms * 1e6),
              (unsigned long long)(fence_ms * 1e6), (unsigned long long)(out.htp_queue_ms * 1e6), (unsigned long long)(out.htp_ms * 1e6));
    if (stats.inputs == 120)
        VKLOG("[fg] Vela %s 120 inputs: eligible %u, generated %u, cuts %u, busy %u, graph calls %u",
              fg_vela_name(backend), stats.pairs, stats.generated, stats.cuts, stats.busy, stats.fg_calls);
    profile_frame(backend, &out, clock_ms() - begin);
    static int reported;
    if (out.image && reported != backend) {
        VKLOG("[fg] Vela %s first midpoint %ux%u: pack %.2f ms, HTP queue %.2f ms, inference %.2f ms",
              fg_vela_name(backend), extent.width, extent.height, out.pack_ms, out.htp_queue_ms, out.htp_ms);
        reported = backend;
    }
    history_ticket = ticket;
    history_fmt = fmt;
    memcpy(history_crop, crop, sizeof history_crop);
    *image = out.image; *view = out.view;
    return result;
fail:
    vk_vela_power(0);
    atomic_fetch_and(&available, ~(1 << backend));
    VKLOG("[RED] Vela %s could not prepare or submit a frame, falling back to %s", fg_vela_name(backend),
          backend == FG_FAST_HARDWARE && (atomic_load(&available) & (1 << FG_MLFI_FG2)) ? FG_MLFI_NAME : "real frames");
    vk_vela_forget();
    return 0;
}
