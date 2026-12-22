"""Exercise the work attached to every 300th replay frame without a device."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import csrc


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class PeriodicMaintenance(unittest.TestCase):
    def run_probe(self, src):
        with tempfile.TemporaryDirectory() as d:
            probe = Path(d) / 'probe.c'
            probe.write_text(src, encoding='utf-8')
            exe = Path(d) / 'probe'
            subprocess.run(['cc', '-std=gnu11', '-pthread', '-Wall', '-Werror', str(probe), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_idle_release_and_lru_only_under_pressure(self):
        tex = csrc.read('nxnative/dm/android/gfx_vk_tex.c')
        self.run_probe(r'''
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#define VKLOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
static pthread_mutex_t g_img_mu = PTHREAD_MUTEX_INITIALIZER;
typedef struct { int packaged, pkg_released; void *pkg_mem; size_t pkg_len; uint64_t pkg_used; } vkimg_t;
typedef struct { uint32_t cap; vkimg_t *vals[4]; } nvn_hmap;
static nvn_hmap g_by_serial, g_by_key;
static uint64_t g_pkg_raced, g_img_n, g_img_bytes, g_img_evicted;
static int runs, defrags, allocations, released;
static int nvn_dirty_runs(void) { return runs; }
static uint64_t nvn_dirty_released(void) { return released; }
static void nvn_dirty_release(void *p, size_t n) { assert(p && n); released++; }
int vk_pool_remap_ro(void *p, size_t n) { abort(); }
int nvn_dirty_defrag(int (*f)(void *, size_t)) { defrags++; return 0; }
#define realloc(p,n) (allocations++, realloc(p,n))
''' + csrc.between(tex, 'enum { PKG_IDLE =', 'void vk_tex_sweep(') + csrc.function(tex, 'void vk_tex_sweep(') + r'''
int main(void) {
    vkimg_t idle={1,0,&idle,1,0}, recent={1,0,&recent,1,1799}, cold={1,0,&cold,1,1200};
    g_by_key = (nvn_hmap){2,{&idle,&recent}};
    g_by_serial = (nvn_hmap){1,{&cold}};
    g_tex_frame=1798; runs=PKG_RUNS;
    vk_tex_sweep(); assert(!defrags && !allocations);
    vk_tex_sweep(); assert(defrags==1 && !allocations && released==1 && idle.pkg_released);
    assert(!recent.pkg_released && !cold.pkg_released);
    g_tex_frame=2099; recent.pkg_used=2050; runs=PKG_RUNS+1;
    vk_tex_sweep(); assert(defrags==2 && allocations==1 && released==2);
    assert(cold.pkg_released && !recent.pkg_released);
}
''')

    def test_checkpoint_startup_and_diagnostic_windows(self):
        runtime = csrc.read('nxnative/dm/android/checkpoint/runtime.c')
        self.run_probe(r'''
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#define LOG(...) ((void)0)
static const char *survey_private, *survey_files;
static _Atomic int sample_image;
static int diagnostic_samples, threads, pools, images;
static int dm_checkpoint_sample_image(int fd,int *id) { return -1; }
static void dm_checkpoint_report_threads(void) { threads++; }
static void dm_checkpoint_report_pools(void) { pools++; }
static void dm_checkpoint_report_images(void) { images++; }
''' + csrc.function(runtime, 'void dm_checkpoint_after_texture_sweep(') + r'''
int main(void) {
    dm_checkpoint_after_texture_sweep(); assert(!threads);
    survey_private = "enabled";
    for (int i=0;i<600;i++) dm_checkpoint_after_texture_sweep();
    assert(threads==1 && pools==1 && images==1);
    diagnostic_samples = 1;
    for (int i=0;i<600;i++) dm_checkpoint_after_texture_sweep();
    assert(threads==3 && pools==3 && images==3);
}
''')
