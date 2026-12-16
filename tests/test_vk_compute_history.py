"""Exercise the production compute history, disk writer and selective worker with a fake driver."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import csrc


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class ComputeHistory(unittest.TestCase):
    def test_record_reload_and_warm(self):
        dm = csrc.REPO / 'nxnative/dm'
        pipelines = csrc.read('nxnative/dm/android/gfx_vk_exec_pipelines.inc')
        xfb = csrc.read('nxnative/dm/android/gfx_vk_exec_xfb.inc')
        code = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include "nvn_hmap.h"
#include <stdio.h>
#include <assert.h>
#include <pthread.h>
#include <unistd.h>
#define pthread_setname_np(...) ((void)0)
#define VKLOG(...) do { if (0) fprintf(stderr, __VA_ARGS__); } while (0)
#define DM_GAME_ID "test"
static const char *build = "a";
static const char *dm_main_build(void) { return build; }
static struct { VkPhysicalDevice pd; VkPhysicalDeviceProperties props; VkDevice dev; } V;
static void vkGetPhysicalDeviceProperties2(VkPhysicalDevice p, VkPhysicalDeviceProperties2 *v) {}
typedef int pkey;
static int gh_on;
static FILE *g_prec;
''' + csrc.between(pipelines, 'enum { PREC_Q', '// The keys the record already holds') + r'''
static unsigned g_apq_h, g_apq_t, g_apq_active, g_pw_left;
static pthread_mutex_t g_pipe_mu = PTHREAD_MUTEX_INITIALIZER;
typedef struct { int nbind; uint64_t id; } vkshader_t;
static uint64_t clock_ns;
static uint64_t tick(void) { return clock_ns; }
static int waits, builds, destroys;
static void pause_worker(int us) {
    assert(!pthread_mutex_trylock(&g_pipe_mu)); pthread_mutex_unlock(&g_pipe_mu);
    if (++waits == 1) g_pw_left = 0;
    else if (waits == 2) g_apq_t++;
    else g_apq_active = 0;
    clock_ns += (uint64_t)us * 1000;
}
#define usleep pause_worker
static int cskip_has(uint64_t key) { return key == 9; }
int vk_shader_stage(uint64_t key) { return key == 1 ? 0 : 5; }
static vkshader_t *vk_shader(uint64_t key, int stage) {
    static vkshader_t cs; cs = (vkshader_t){2, key}; return key == 2 ? NULL : &cs;
}
static void vkDestroyPipeline(VkDevice dev, VkPipeline p, void *unused) {
    assert(p == (VkPipeline)5); destroys++;
}
''' + csrc.between(xfb, 'static nvn_hmap g_cpipes', 'static VkPipeline compute_build') + r'''
static VkPipeline compute_build(vkshader_t *s, uint64_t um, uint64_t im) {
    assert(!pthread_mutex_trylock(&g_cpipe_mu));
    builds++;
    if (s->id == 5) {
        uint64_t k[3] = {5,um,im}; nvn_hm_put(&g_cpipes,k,(void *)99);
    }
    pthread_mutex_unlock(&g_cpipe_mu);
    return s->id == 4 ? (VkPipeline)1 : (VkPipeline)(uintptr_t)s->id;
}
''' + csrc.function(xfb, 'static void compute_warm_selected(') + r'''
#undef usleep
static void reload(void) { ch_limit = 0; ch_init(); }
int main(void) {
    int keys[]={2,3,5,1,4};
    setenv("DM_VK_WARM_RANK","0",1);
    gh_init(getenv("DM_ROOT"),keys,5); assert(!gh_on);
    unsetenv("DM_VK_WARM_RANK");
    gh_init(getenv("DM_ROOT"),keys,5);
    assert(gh_on && !gh_live.n);
    uint64_t slow = nvn_hm_hash(&keys[3],sizeof(int)), hot = nvn_hm_hash(&keys[2],sizeof(int));
    assert(gh_insert(&gh_live,slow,40000000) && gh_insert(&gh_live,hot,30000000));
    for(int i=0;i<64;i++) gh_insert(&gh_live,hot,0);
    assert(gh_live.n==2 && gh_score(gh_live.rows[1])>gh_score(gh_live.rows[0]));
    gh_save(&gh_live); gh_init(getenv("DM_ROOT"),keys,5);
    assert(keys[0]==5 && keys[1]==1 && keys[2]==2 && keys[3]==3 && keys[4]==4);
    V.props.driverVersion++; gh_init(getenv("DM_ROOT"),keys,5); assert(!gh_live.n); V.props.driverVersion--;
    gh_note(&keys[0],1);
    setenv("DM_VK_COMPUTE_BUDGET_MS","130",1); reload();
    assert(ch_limit==8 && ch_budget==130000000); unsetenv("DM_VK_COMPUTE_BUDGET_MS");
    ch_record r = {0};
    uint64_t k[3] = {1,0,0};
    assert(!ch_insert(&r,k,CH_MIN_NS));
    for (int i = 1; i <= 20; i++) { k[0]=i; assert(ch_insert(&r,k,CH_MIN_NS+i)); }
    assert(r.n == 16 && r.entry[15].key[0] == 5);
    k[0]=3; assert(!ch_insert(&r,k,CH_MIN_NS+3));
    k[0]=5; assert(ch_insert(&r,k,CH_MIN_NS+21));
    assert(r.n == 16 && r.entry[0].key[0] == 5 && r.entry[15].key[0] == 6);
    k[1]=k[2]=1; assert(!ch_insert(&r,k,CH_MIN_NS+22));
    reload(); assert(ch_limit==8 && ch_budget==250000000);
    setenv("DM_VK_COMPUTE_WARM_TOP","0",1); reload(); assert(!ch_limit);
    unsetenv("DM_VK_COMPUTE_WARM_TOP");
    setenv("DM_VK_COMPUTE_BUDGET_MS","0",1); reload(); assert(!ch_limit && !ch_budget);
    setenv("DM_VK_COMPUTE_WARM_TOP","32",1);
    setenv("DM_VK_NOPREWARM","1",1); reload(); assert(!ch_limit);
    unsetenv("DM_VK_NOPREWARM");
    setenv("DM_VK_SPV_ALT","1",1); reload(); assert(!ch_limit);
    unsetenv("DM_VK_SPV_ALT"); build=""; reload(); assert(!ch_limit);
    build="a"; reload(); assert(ch_limit==16 && !ch_boot.n);
    k[0]=6; k[1]=0;
    ch_observe(k,CH_MIN_NS+1);
    assert(!ch_boot.n && ch_live.n == 1);
    for (int i=0; i<1000 && access(ch_path,F_OK); i++) usleep(1000);
    assert(!access(ch_path,F_OK)); reload(); assert(ch_boot.n == 1 && ch_boot.entry[0].key[2]==1);
    V.props.driverVersion++; reload(); assert(!ch_boot.n);
    V.props.driverVersion--; V.props.deviceID++; reload(); assert(!ch_boot.n);
    V.props.deviceID--; build="b"; reload(); assert(!ch_boot.n);
    build="a"; reload(); assert(ch_boot.n==1);
    ch_record bad=ch_boot; bad.n=17; ch_save(&bad); reload(); assert(!ch_boot.n);
    bad.n=1; ch_save(&bad);
    FILE *f=fopen(ch_path,"r+b"); assert(f); fputc(0,f); fseek(f,-1,SEEK_END); fputc(bad.digest >> 56 ^ 1,f); fclose(f);
    reload(); assert(!ch_boot.n);
    assert(!truncate(ch_path,24)); reload(); assert(!ch_boot.n);
    ch_limit=3;
    for (int i=1; i<=7; i++) {
        uint64_t ck[3] = {i,i==3 ? 4 : 1,0}; ch_insert(&ch_boot,ck,CH_MIN_NS+100-i);
    }
    uint64_t cached[3]={8,0,0}; nvn_hm_put(&g_cpipes,cached,(void *)8);
    ch_insert(&ch_boot,cached,CH_MIN_NS+110);
    ch_budget=1; compute_warm_selected(); assert(!builds); ch_budget=0;
    uint64_t crashed[3]={9,1,0}; ch_insert(&ch_boot,crashed,CH_MIN_NS+120);
    g_pw_left=g_apq_h=g_apq_active=1; compute_warm_selected();
    assert(waits==3 && builds==3 && destroys==1);
    assert(!nvn_hm_get(&g_cpipes,crashed));  // a skipped shader consumes no warm-up slot
    uint64_t key[3]={4,1,0};
    assert(!nvn_hm_get(&g_cpipes,key));   // failed builds remain retryable
    key[0]=5; assert(nvn_hm_get(&g_cpipes,key)==(void *)99);
    key[0]=6; assert(nvn_hm_get(&g_cpipes,key)==(void *)6);
    key[0]=7; assert(!nvn_hm_get(&g_cpipes,key));
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            c = Path(tmp) / 'history.c'
            c.write_text(code, encoding='utf-8')
            exe = Path(tmp) / 'history'
            subprocess.run(['cc', '-std=gnu11', '-O2', '-pthread', '-Wall', '-Werror',
                            '-Wno-unused-variable', '-I', str(dm / 'android'), '-I', str(dm / 'gfx/nvn'),
                            '-I', str(dm / 'third_party/vulkan-headers/include'), str(c), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], env={'DM_ROOT': tmp}, check=True, timeout=10)
