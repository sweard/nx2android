"""Conservative pass classification and actual graphics set/offset ranges."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import csrc


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class PassDiagnostics(unittest.TestCase):
    def probe(self, code):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'probe'
            cc = ['cc', '-std=c11', '-I', csrc.REPO / 'nxnative/dm/android', '-x', 'c', '-', '-o', out]
            subprocess.run(cc, input='#include <stdint.h>\n#include <assert.h>\n#include <string.h>\n' + code,
                           check=True, text=True)
            subprocess.run([out], cwd=tmp, check=True, timeout=5)

    def test_pass_access(self):
        self.probe(r"""
#define VKLOG(...) ((void)0)
#define FB_MAX 70
typedef int VkCommandBuffer;
typedef struct { int pool; int64_t off, size; } stimg_t;
typedef struct { int pool; int64_t off, size; int pkg_sparse, bc_of, d, novl, family_formats; } vkimg_t;
static struct { vkimg_t *im; int storage; } P_att[9], g_fbimg[3][FB_MAX];
static struct { int sh[3]; } S;
static struct { int dispatches; } g_vkst;
static int g_set_epoch, g_tf_on, g_pass_wmem, g_fbn[3], g_x_listpasses, g_barrier_stats=1, cb;
static int vk_cmd(void) {return cb;}
#include "gfx_vk_barrier_stats.inc"
static vkimg_t a={1,0,32}, b={1,32,32}, c={1,64,32}, d={2,0,32};
static int pair(vkimg_t *w, vkimg_t *r) {
    P_att[0].im=w; g_fbn[0]=!!r; g_fbimg[0][0].im=r;
    bs_begin(); bs_draw(0); return bs_reason(&bs_prev,&bs_cur);
}
int main(void) {
    S.sh[0]=1; g_set_epoch++;
    assert(pair(&a,&b)==BS_BOUNDARY); bs_end();
    assert(pair(&c,&d)==BS_CANDIDATE && pair(&d,&b)==BS_CANDIDATE);
    assert(pair(&a,NULL)==BS_WAW && pair(&c,&a)==BS_RAW && pair(&b,NULL)==BS_WAR);
    assert(pair(&d,&d)==BS_FEEDBACK);
    d.novl=1; assert(pair(&d,NULL)==BS_ALIAS); d.novl=0;
    d.family_formats=3; assert(pair(&d,NULL)==BS_ALIAS); d.family_formats=1;
    d.pkg_sparse=1; assert(pair(&c,&d)==BS_UNKNOWN); d.pkg_sparse=0;
    P_att[8].im=&a; assert(pair(&d,NULL)==BS_DEPTH); P_att[8].im=NULL;
    g_fbimg[0][0].storage=1; assert(pair(&d,&c)==BS_STORAGE); g_fbimg[0][0].storage=0;
    g_tf_on=1; assert(pair(&d,NULL)==BS_STORAGE); g_tf_on=0;
    g_pass_wmem=1; assert(pair(&d,NULL)==BS_STORAGE); g_pass_wmem=0;
    cb++; assert(pair(&d,NULL)==BS_BOUNDARY); cb--;
    g_vkst.dispatches++; assert(pair(&d,NULL)==BS_BOUNDARY); g_vkst.dispatches--;
    assert(pair(&d,NULL)==BS_CANDIDATE);
    for (int i=0;i<BS_READS;i++) { c.off+=32; bs_add(&bs_cur,&c,0); bs_add(&bs_cur,&c,0); }
    assert(!bs_cur.reject && bs_cur.nr==BS_READS);
    c.off+=32; bs_add(&bs_cur,&c,0); assert(bs_cur.reject==BS_UNKNOWN);
    assert(bs_counts[BS_BOUNDARY]==1); vk_barrier_report(); assert(!bs_counts[BS_BOUNDARY]);
}
""")

    def test_set_rebind_ranges(self):
        src = csrc.read('nxnative/dm/android/gfx_vk_exec_draws.inc')
        self.probe(r"""
#define BCM_SETS 1
#define VK_NULL_HANDLE 0
static int buffered, buffer_calls;
#define vk_dq_descriptors(...) (buffer_calls++)
#define VK_PIPELINE_BIND_POINT_GRAPHICS 1
#define dbg_draw() 0
#define bc_fresh() fresh
static uint64_t clock_ticks;
static uint64_t tick(void) {return ++clock_ticks;}
static int vk_perf_detail=1, g_setsplit=1, g_x_nobcm, fresh, cb, layout=1, nsets=3;
static struct { uint32_t lay, nsets, ndofs, sets[3], dofs[3]; } g_bc;
static struct { int bind_calls, bound_sets, bound_offsets, bind_ns; } vk_rperf;
static uint32_t sets[]={1,2,3}, dall[]={10,20,30}, at[]={0,2,2,3}, ndofs=3;
static uint32_t calls, start, count, offsets;
static void vkCmdBindDescriptorSets(int cmd, int stage, int l, uint32_t first, uint32_t n, uint32_t *h, uint32_t no, uint32_t *o) {
    assert(first==start && n==count && no==offsets);
    assert(h==sets+first && o==dall+at[first]);
    calls++;
}
static void bind(uint32_t lo, uint32_t num, uint32_t dyn) {
    start=lo; count=num; offsets=dyn;
    uint32_t before=calls;
""" + csrc.between(src, '    uint64_t bind_start =', '    // vertex buffers') + r"""
    assert(calls==before+!!num && !memcmp(g_bc.sets,sets,sizeof sets) && !memcmp(g_bc.dofs,dall,sizeof dall));
}
int main(void) {
    bind(0,3,3); bind(0,0,0);
    dall[2]++; bind(2,1,1); sets[1]++; bind(1,1,0);
    dall[1]++; bind(0,1,2); dall[0]++; sets[2]++; bind(0,3,3);
    fresh=1; bind(0,3,3); fresh=0; layout++; bind(0,3,3);
    g_setsplit=0; dall[2]++; bind(0,3,3);
    assert(vk_rperf.bind_calls==8 && vk_rperf.bound_sets==18 && vk_rperf.bound_offsets==18 && vk_rperf.bind_ns==9);
    vk_perf_detail=0; sets[1]++; bind(0,3,3); assert(vk_rperf.bind_calls==8 && clock_ticks==18);
    buffered=1; bind(0,0,0); assert(!g_bc.lay && buffer_calls==1);
    buffered=0; bind(0,3,3);
}
""")
