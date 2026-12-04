// Exact-build adapter: scene signatures and NPU ABI are private to this module.
#include "gfx_vk_adapter.h"
#include "render_adapter.h"
#include "game_fsr4.h"
#include <dlfcn.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static int vk_fsr_features, fsr_has_ext;
static int totk_fsr_active, totk_fsr_fast, totk_fsr_observe;
int dm_totk_fsr4_mode(void);
int dm_totk_fsr4_fast_mode(void);
void totk_fsr_scene_ready(void);
static int has_extension(const VkExtensionProperties *list, unsigned n, const char *name) {
    for (unsigned i = 0; i < n; ++i) if (!strcmp(list[i].extensionName, name)) return 1;
    return 0;
}
void dm_render_extensions(const VkExtensionProperties *available, unsigned count,
                          const char **enabled, unsigned *enabled_count, unsigned capacity) {
    static const char *fsr_exts[] = {
        "VK_EXT_descriptor_buffer", "VK_EXT_mutable_descriptor_type",
        "VK_KHR_compute_shader_derivatives", "VK_KHR_push_descriptor",
        "VK_KHR_external_memory_fd", "VK_EXT_external_memory_dma_buf"
    };
    fsr_has_ext = *enabled_count + sizeof fsr_exts / sizeof *fsr_exts <= capacity;
    for (unsigned i = 0; i < sizeof fsr_exts / sizeof *fsr_exts; ++i) {
        if (!has_extension(available, count, fsr_exts[i])) {
            VKLOG("FSR4 probe: Vulkan missing %s", fsr_exts[i]);
            fsr_has_ext = 0;
        }
    }
    if (fsr_has_ext) for (unsigned i = 0; i < sizeof fsr_exts / sizeof *fsr_exts; ++i) enabled[(*enabled_count)++] = fsr_exts[i];
}
void *dm_render_features(void *next, int device_address) {
    static VkPhysicalDeviceDescriptorBufferFeaturesEXT fsr_desc = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_FEATURES_EXT};
    static VkPhysicalDeviceMutableDescriptorTypeFeaturesEXT fsr_mutable = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MUTABLE_DESCRIPTOR_TYPE_FEATURES_EXT, &fsr_desc};
    static VkPhysicalDeviceComputeShaderDerivativesFeaturesNV fsr_deriv = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_COMPUTE_SHADER_DERIVATIVES_FEATURES_NV, &fsr_mutable};
    fsr_desc.pNext = NULL;
    vk_fsr_features = 0;
    if (fsr_has_ext) {
        VkPhysicalDeviceFeatures2 fsr_query = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, &fsr_deriv};
        vkGetPhysicalDeviceFeatures2(V.pd, &fsr_query);
        vk_fsr_features = fsr_desc.descriptorBuffer && fsr_mutable.mutableDescriptorType &&
                          fsr_deriv.computeDerivativeGroupLinear && device_address;
        if (vk_fsr_features) {
            fsr_desc.descriptorBufferCaptureReplay = VK_FALSE;
            fsr_desc.pNext = next;
            next = &fsr_deriv;
        }
        VKLOG("FSR4 probe: descriptorBuffer %d mutable types %d linear derivatives %d device address %d",
              fsr_desc.descriptorBuffer, fsr_mutable.mutableDescriptorType, fsr_deriv.computeDerivativeGroupLinear, device_address);
    }
    return next;
}
int dm_render_configure(void) {
    totk_fsr_active = dm_totk_fsr4_mode();
    totk_fsr_fast = totk_fsr_active ? dm_totk_fsr4_fast_mode() : 0;
    const char *observe = getenv("DM_TOTK_FSR4_FRAMELOG");
    totk_fsr_observe = observe && atoi(observe);
    return totk_fsr_active || totk_fsr_observe;
}

typedef struct {
    uint64_t frame, depth, light, link_addr, link_vertex;
    uint32_t width, height;
    float vp[6], camera[16], link[16];
    vkimg_t *object_ids, *scene_color, *scene_depth;
} TotkFsrFrame;

static TotkFsrFrame f_now, f_old;
static uint64_t f_fragment, f_done=UINT64_MAX;
static int f_failed, f_runs;
static FsrRun f_run;

static void fsr_multiply(float out[16], const float lhs[16], const float rhs[16]) {
    float result[16] = {0};
    for (int r=0; r<4; ++r)
        for (int c=0; c<4; ++c)
            for (int k=0; k<4; ++k)
                result[4*r+c] += lhs[4*r+k]*rhs[4*k+c];
    memcpy(out, result, sizeof result);
}

static int fsr_inverse(float out[16], const float matrix[16]) {
    double a[4][8] = {{0}};
    for (int r=0; r<4; ++r) {
        for (int c=0; c<4; ++c) a[r][c]=matrix[4*r+c];
        a[r][r+4]=1.0;
    }
    for (int c=0; c<4; ++c) {
        int p=c;
        for (int r=c+1; r<4; ++r) if (fabs(a[r][c])>fabs(a[p][c])) p=r;
        if (!isfinite(a[p][c]) || fabs(a[p][c])<1e-12) return 0;
        for (int k=0; k<8; ++k) {
            double tmp=a[c][k]; a[c][k]=a[p][k]; a[p][k]=tmp;
        }
        double f=a[c][c];
        for (int k=0; k<8; ++k) a[c][k]/=f;
        for (int r=0; r<4; ++r) if (r!=c) {
            f=a[r][c];
            for (int k=0; k<8; ++k) a[r][k]-=f*a[c][k];
        }
    }
    for (int r=0; r<4; ++r) for (int c=0; c<4; ++c) out[4*r+c]=(float)a[r][c+4];
    return 1;
}

static void fsr_glsl_matrix(float out[16], const float in[16]) {
    for (int r=0; r<4; ++r) for (int c=0; c<4; ++c) out[4*c+r]=in[4*r+c];
}

void dm_render_draw(uint64_t vertex, uint64_t fragment) {
    vk_draw_snapshot state; vk_adapter_snapshot(&state);
    f_fragment=fragment;
    if (!vk_fsr_features || f_failed || f_done==state.frame) return;
    if (f_now.frame!=state.frame) {
        f_old=f_now;
        f_now=(TotkFsrFrame){.frame=state.frame};
    }
    if (state.colors<4 || state.depth_format!=VK_FORMAT_D32_SFLOAT || !state.attachment[8].image || !state.attachment[5].image ||
        state.attachment[5].format!=VK_FORMAT_B10G11R11_UFLOAT_PACK32 || state.width<960 || state.height<540) return;

    const int link_vertex=vertex==0x79914e5159677c9full;
    // Some G-buffer views draw Link with the same camera block without drawing the scene anchor.
    if ((vertex==0xa64ac59e405f5703ull && f_now.depth!=state.depth_serial) || (link_vertex && !f_now.depth)) {
        const p_bind_buf *camera=&state.camera;
        if (camera->size==0x940 && vk_pool_of(camera->addr,112)) {
            f_now.depth=state.depth_serial;
            f_now.light=state.color_serial[5];
            f_now.width=state.width; f_now.height=state.height;
            f_now.object_ids=state.attachment[0].image;
            vk_ubd_read(camera->addr+48,64,(uint8_t *)f_now.camera);
            memcpy(f_now.vp,state.viewport,4*sizeof(float));
            if (!f_now.vp[2] && !f_now.vp[3]) { f_now.vp[2]=state.width; f_now.vp[3]=state.height; }
            if (state.lower_left && !state.flip_y) { f_now.vp[1]=state.height-f_now.vp[1]; f_now.vp[3]=-f_now.vp[3]; }
            else if (!state.lower_left && state.flip_y) { f_now.vp[1]+=f_now.vp[3]; f_now.vp[3]=-f_now.vp[3]; }
            f_now.vp[4]=state.near_depth; f_now.vp[5]=state.far_depth;
        }
    }
    if (!link_vertex || !state.depth_write || !state.depth_test || f_now.link_addr) return;
    const p_bind_buf *bones=&state.bones, *place=&state.placement;
    if (bones->size!=4656 || place->size!=256 ||
        !vk_pool_of(bones->addr,48) || !vk_pool_of(place->addr+112,16)) return;
    float origin[4];
    vk_ubd_read(bones->addr,48,(uint8_t *)f_now.link);
    vk_ubd_read(place->addr+112,16,(uint8_t *)origin);
    for (int i=0; i<3; ++i) f_now.link[i*4+3]+=origin[i];
    f_now.link[15]=1.f;
    f_now.link_addr=bones->addr;
    f_now.link_vertex=state.vertex_address;
}

static FsrImage fsr_sample(vkimg_t *image, VkImageAspectFlags aspect) {
    if (!image || image->layout!=VK_IMAGE_LAYOUT_GENERAL || !(image->usage & VK_IMAGE_USAGE_SAMPLED_BIT))
        return (FsrImage){0};
    VkImageViewUsageCreateInfo use={VK_STRUCTURE_TYPE_IMAGE_VIEW_USAGE_CREATE_INFO,NULL,VK_IMAGE_USAGE_SAMPLED_BIT};
    VkImageViewCreateInfo ci={VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,&use,0,image->img,
        VK_IMAGE_VIEW_TYPE_2D,image->fmt,{0,0,0,0},{aspect,0,1,0,1}};
    VkImageView view;
    if (vkCreateImageView(V.dev,&ci,NULL,&view)!=VK_SUCCESS) return (FsrImage){0};
    vk_defer_free_view(view);
    return (FsrImage){image->img,view,image->w,image->h,image->fmt};
}

void dm_render_end_pass(void) {
    vk_draw_snapshot state; vk_adapter_snapshot(&state);
    if ((!totk_fsr_active && !totk_fsr_observe) || !vk_fsr_features || f_failed || f_done==state.frame ||
        f_now.frame!=state.frame || !f_now.depth || f_now.depth!=state.depth_serial ||
        (f_now.light!=state.color_serial[0] && f_fragment!=0x0ac9a54938974396ull) ||
        f_now.width!=state.width || f_now.height!=state.height ||
        !state.attachment[0].image || !state.attachment[8].image || !state.attachment[8].bound ||
        state.attachment[0].format!=VK_FORMAT_B10G11R11_UFLOAT_PACK32 || state.attachment[8].format!=VK_FORMAT_D32_SFLOAT) return;
    for (int i=1;i<8;++i) if (state.attachment[i].bound) return;
    f_now.scene_color=state.attachment[0].image;
    f_now.scene_depth=state.attachment[8].image;
}

void dm_render_before_draw(void) {
    vk_draw_snapshot state; vk_adapter_snapshot(&state);
    // Only this game's visible HUD loads the full-size compositing image.
    if (!vk_fsr_features || f_failed || f_done==state.frame ||
        !state.fragment || state.fragment!=0x309199f103aa91e3ull || state.has_depth) return;
    int eligible=f_now.frame==state.frame && f_now.scene_color && f_now.scene_depth &&
                 state.target_width==1920 && state.target_height==1080 &&
                 f_now.width<=1920 && f_now.height<=1080 && f_now.width>=960 && f_now.height>=540;
    static uint64_t f_observed=UINT64_MAX;
    if (totk_fsr_observe && f_observed!=state.frame) {
        f_observed=state.frame;
        VKLOG("FSR4 input: present %llu %ux%u eligible %d enabled %d", (unsigned long long)state.frame,
              f_now.width,f_now.height,eligible,totk_fsr_active);
    }
    if (!totk_fsr_active || !eligible || vk_cmd_parts_left()<1) return;
    vkimg_t *destination=vk_adapter_color_target();
    if (!destination || destination->fmt!=VK_FORMAT_B10G11R11_UFLOAT_PACK32 ||
        destination->w!=1920 || destination->h!=1080 || destination->layout!=VK_IMAGE_LAYOUT_GENERAL ||
        !(destination->usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT)) return;
    FsrScene scene={0};
    scene.color=fsr_sample(f_now.scene_color,VK_IMAGE_ASPECT_COLOR_BIT);
    scene.depth=fsr_sample(f_now.scene_depth,VK_IMAGE_ASPECT_DEPTH_BIT);
    if (!scene.color.view || !scene.depth.view) return;
    if (f_now.object_ids && f_now.object_ids!=f_now.scene_color && f_now.object_ids!=f_now.scene_depth)
        scene.object_ids=fsr_sample(f_now.object_ids,VK_IMAGE_ASPECT_COLOR_BIT);
    scene.destination=(FsrImage){destination->img,VK_NULL_HANDLE,destination->w,destination->h,destination->fmt};
    scene.frame=state.frame;
    scene.mode=totk_fsr_active==2?2:1;
    scene.fast=totk_fsr_fast;
    scene.width=f_now.width; scene.height=f_now.height;
    memcpy(scene.viewport,f_now.vp,sizeof scene.viewport);
    scene.reset=f_done+1!=state.frame || f_old.width!=f_now.width || f_old.height!=f_now.height;
    float inverse[16], m[16];
    if (!fsr_inverse(inverse,f_now.camera)) return;
    fsr_multiply(m,scene.reset?f_now.camera:f_old.camera,inverse);
    fsr_glsl_matrix(scene.previous_from_clip,m);
    if (!scene.reset && f_old.link_addr && f_now.link_addr && f_now.link_vertex==f_old.link_vertex &&
        llabs((long long)(f_now.link_addr-f_old.link_addr))==0x1300 && fsr_inverse(m,f_now.link)) {
        fsr_multiply(m,m,inverse);
        fsr_multiply(m,f_old.link,m);
        fsr_multiply(m,f_old.camera,m);
        fsr_glsl_matrix(scene.link_previous_from_clip,m);
        scene.link_valid=1;
    }
    if (!f_run) {
        void *lib=dlopen("libgame_fsr4.so",RTLD_NOW|RTLD_LOCAL);
        f_run=lib?(FsrRun)dlsym(lib,"run_game_fsr4"):NULL;
        if (!f_run) {
            VKLOG("[RED] FSR4 probe library: %s",dlerror());
            f_failed=1;
            return;
        }
        VKLOG("FSR4 probe: scene %ux%u, ids format %u, light %#llx, depth %#llx",
              scene.width,scene.height,scene.object_ids.format,
              (unsigned long long)f_now.light,(unsigned long long)f_now.depth);
    }
    const char *data_root=getenv("DM_ROOT");
    if (!data_root) return;
    char path[700];
    snprintf(path,sizeof path,"%s/fsr4",data_root);
    VkCommandBuffer cb=vk_cmd();
    FsrStats stats={0};
    struct timespec t0,t1;
    clock_gettime(CLOCK_MONOTONIC,&t0);
    if (!f_run(V.inst,V.pd,V.dev,V.qf,vk_instance_proc_addr(),vkGetDeviceProcAddr,path,&scene,&cb,
               vk_flush_to_fence,vk_wait_queue_idle,&stats)) {
        VKLOG("[RED] FSR4 probe dispatch failed, disabling for this process");
        f_failed=1;
        return;
    }
    clock_gettime(CLOCK_MONOTONIC,&t1);
    f_done=state.frame;
    static int f_scene_announced;
    if (!f_scene_announced && scene.mode==2 && stats.async_queued) {
        f_scene_announced=1;
        totk_fsr_scene_ready();
    }
    if (++f_runs<=8 || f_runs%60==0 || getenv("DM_TOTK_FSR4_FRAMELOG"))
        VKLOG("FSR4 result: present %llu, %ux%u, mode %u, output %llu, delayed %u, head %u, HTP %.3f ms, fence %.3f ms, tail wait %.3f ms, record %.3f ms, reset %u, fast %u",
              (unsigned long long)f_done,scene.width,scene.height,scene.mode,(unsigned long long)stats.output_frame,
              stats.delayed_output,stats.async_queued,stats.htp_ms,stats.gpu_fence_ms,stats.tail_wait_ms,
              1000.0*(t1.tv_sec-t0.tv_sec)+(t1.tv_nsec-t0.tv_nsec)*1e-6,scene.reset,scene.fast);
}
