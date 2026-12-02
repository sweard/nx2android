// Isolated 1.4.3 FSR 4.1.1 experiment. The regular path remains available via DM_TOTK_FSR4=0.
#include "totk_fsr4.h"
#include <dlfcn.h>
#include <time.h>

void dm_nvn_fstep_scene_ready(void);

extern PFN_vkGetInstanceProcAddr vk_fsr_get_gipa(void);
extern VkCommandBuffer vk_fsr_flush(VkFence fence);
extern VkResult vk_fsr_wait_queue(void);
extern int vk_fsr_features;
extern int vk_cmd_parts_left(void);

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

static void totk_fsr_draw(uint64_t vertex, uint64_t fragment) {
    f_fragment=fragment;
    if (!vk_fsr_features || f_failed || f_done==g_tex_frame) return;
    if (f_now.frame!=g_tex_frame) {
        f_old=f_now;
        f_now=(TotkFsrFrame){.frame=g_tex_frame};
    }
    if (S.ncol<4 || S.dfmt!=VK_FORMAT_D32_SFLOAT || !P_att[8].im || !P_att[5].im ||
        P_att[5].fmt!=VK_FORMAT_B10G11R11_UFLOAT_PACK32 || S.pass_w<960 || S.pass_h<540) return;

    const int link_vertex=vertex==0x79914e5159677c9full;
    // Some G-buffer views draw Link with the same camera block without drawing the scene anchor.
    if ((vertex==0xa64ac59e405f5703ull && f_now.depth!=S.rt_dep.serial) || (link_vertex && !f_now.depth)) {
        const p_bind_buf *camera=&S.ubo[0][1];
        if (camera->size==0x940 && vk_pool_of(camera->addr,112)) {
            f_now.depth=S.rt_dep.serial;
            f_now.light=S.rt_col[5].serial;
            f_now.width=S.pass_w; f_now.height=S.pass_h;
            f_now.object_ids=P_att[0].im;
            vk_ubd_read(camera->addr+48,64,(uint8_t *)f_now.camera);
            memcpy(f_now.vp,S.vp[0],4*sizeof(float));
            if (!f_now.vp[2] && !f_now.vp[3]) { f_now.vp[2]=S.pass_w; f_now.vp[3]=S.pass_h; }
            if (g_lower_left && !g_flipy) { f_now.vp[1]=S.pass_h-f_now.vp[1]; f_now.vp[3]=-f_now.vp[3]; }
            else if (!g_lower_left && g_flipy) { f_now.vp[1]+=f_now.vp[3]; f_now.vp[3]=-f_now.vp[3]; }
            f_now.vp[4]=S.dnear; f_now.vp[5]=S.dfar;
        }
    }
    if (!link_vertex || !S.ds.dw || !S.ds.dt || f_now.link_addr) return;
    const p_bind_buf *bones=&S.ubo[0][2], *place=&S.ubo[0][4];
    if (bones->size!=4656 || place->size!=256 ||
        !vk_pool_of(bones->addr,48) || !vk_pool_of(place->addr+112,16)) return;
    float origin[4];
    vk_ubd_read(bones->addr,48,(uint8_t *)f_now.link);
    vk_ubd_read(place->addr+112,16,(uint8_t *)origin);
    for (int i=0; i<3; ++i) f_now.link[i*4+3]+=origin[i];
    f_now.link[15]=1.f;
    f_now.link_addr=bones->addr;
    f_now.link_vertex=S.vbuf[0].address;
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

static void totk_fsr_scene(void) {
    if ((!totk_fsr_active && !totk_fsr_observe) || !vk_fsr_features || f_failed || f_done==g_tex_frame ||
        f_now.frame!=g_tex_frame || !f_now.depth || f_now.depth!=S.rt_dep.serial ||
        (f_now.light!=S.rt_col[0].serial && f_fragment!=0x0ac9a54938974396ull) ||
        f_now.width!=S.pass_w || f_now.height!=S.pass_h ||
        !P_att[0].im || !P_att[8].im || !P_da.imageView ||
        P_att[0].fmt!=VK_FORMAT_B10G11R11_UFLOAT_PACK32 || P_att[8].fmt!=VK_FORMAT_D32_SFLOAT) return;
    for (int i=1;i<8;++i) if (P_ca[i].imageView) return;
    f_now.scene_color=P_att[0].im;
    f_now.scene_depth=P_att[8].im;
}

static void totk_fsr_before_hud(void) {
    // Only this game's visible HUD loads the full-size compositing image.
    if (!vk_fsr_features || f_failed || f_done==g_tex_frame ||
        !S.sh[1] || S.sh[1]->key!=0x309199f103aa91e3ull || S.rt_has_dep) return;
    int eligible=f_now.frame==g_tex_frame && f_now.scene_color && f_now.scene_depth &&
                 S.rt_col[0].d.width==1920 && S.rt_col[0].d.height==1080 &&
                 f_now.width<=1920 && f_now.height<=1080 && f_now.width>=960 && f_now.height>=540;
    static uint64_t f_observed=UINT64_MAX;
    if (totk_fsr_observe && f_observed!=g_tex_frame) {
        f_observed=g_tex_frame;
        VKLOG("FSR4 input: present %llu %ux%u eligible %d enabled %d", (unsigned long long)g_tex_frame,
              f_now.width,f_now.height,eligible,totk_fsr_active);
    }
    if (!totk_fsr_active || !eligible || vk_cmd_parts_left()<1) return;
    if (S.pass_open==1) vk_end_pass();
    vkimg_t *destination=NULL;
    vk_tex_view(&S.rt_col[0],S.rt_has_cview[0] ? &S.rt_cview[0] : NULL,0xff,0,0,&destination);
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
    scene.frame=g_tex_frame;
    scene.mode=totk_fsr_active==2?2:1;
    scene.fast=totk_fsr_fast;
    scene.width=f_now.width; scene.height=f_now.height;
    memcpy(scene.viewport,f_now.vp,sizeof scene.viewport);
    scene.reset=f_done+1!=g_tex_frame || f_old.width!=f_now.width || f_old.height!=f_now.height;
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
    if (!f_run(V.inst,V.pd,V.dev,V.qf,vk_fsr_get_gipa(),vkGetDeviceProcAddr,path,&scene,&cb,
               vk_fsr_flush,vk_fsr_wait_queue,&stats)) {
        VKLOG("[RED] FSR4 probe dispatch failed, disabling for this process");
        f_failed=1;
        return;
    }
    clock_gettime(CLOCK_MONOTONIC,&t1);
    f_done=g_tex_frame;
    static int f_scene_announced;
    if (!f_scene_announced && scene.mode==2 && stats.async_queued) {
        f_scene_announced=1;
        dm_nvn_fstep_scene_ready();
    }
    if (++f_runs<=8 || f_runs%60==0 || getenv("DM_TOTK_FSR4_FRAMELOG"))
        VKLOG("FSR4 result: present %llu, %ux%u, mode %u, output %llu, delayed %u, head %u, HTP %.3f ms, fence %.3f ms, tail wait %.3f ms, record %.3f ms, reset %u, fast %u",
              (unsigned long long)f_done,scene.width,scene.height,scene.mode,(unsigned long long)stats.output_frame,
              stats.delayed_output,stats.async_queued,stats.htp_ms,stats.gpu_fence_ms,stats.tail_wait_ms,
              1000.0*(t1.tv_sec-t0.tv_sec)+(t1.tv_nsec-t0.tv_nsec)*1e-6,scene.reset,scene.fast);
}
