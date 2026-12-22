"""Run the runtime policies against synthetic timings, handles, waiters and SPIR-V."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import csrc

DM = csrc.REPO / 'nxnative/dm'
ANDROID = DM / 'android'


@unittest.skipUnless(os.name != 'nt' and shutil.which('cc'), 'host C compiler required')
class RuntimeOptimizations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_c(self, code, *args):
        src, exe = self.root / 'test.c', self.root / 'test'
        src.write_text('#include <stdint.h>\n#include <stdlib.h>\n#include <assert.h>\n' + code)
        subprocess.run(['cc', '-std=gnu11', '-Wall', '-Werror', '-O2', '-I', str(ANDROID),
                        '-I', str(DM / 'third_party/vulkan-headers/include'), str(src), '-o', str(exe)], check=True)
        subprocess.run([str(exe), *args], cwd=self.root, check=True, timeout=15)

    def test_adaptive_limits_slots_and_hints(self):
        state = (ANDROID / 'gfx_vk_exec_state.inc').read_text()
        policy = (csrc.between(state, 'typedef struct { uint64_t replay, gpu;', 'static int split_direction')
                  + csrc.function(state, 'static int split_sample(')
                  + csrc.function(state, 'static int split_limit(')
                  + csrc.function((ANDROID / 'gfx_vk_core.c').read_text(), 'static int slot_depth(')
                  + csrc.function((ANDROID / 'perf_android.c').read_text(), 'static unsigned hint_units('))
        self.run_c(policy + r"""
int main(void) {
    assert(slot_depth(NULL)==6 && slot_depth("9")==6 && slot_depth("70")==6);
    assert(slot_depth("7")==7 && slot_depth("8")==8);
    split_window w={0}; int x=0;
    for(int i=0;i<47;i++) assert(!split_sample(&w,0,20000000,10000000));
    x=split_sample(&w,0,20000000,10000000);
    assert(x==-1 && split_limit(128,x)==64 && split_limit(0,x)==128);
    for(int i=0;i<48;i++) x=split_sample(&w,x,10000000,20000000);
    assert(x==1 && split_limit(128,x)==256 && !split_limit(0,x));
    assert(!split_sample(&w,x,0,18000000) && !w.n);
    assert(!split_sample(&w,x,110000000,18000000) && !w.n);
    assert(hint_units(120,10,100)==1 && hint_units(50,110,100)==2);
    assert(hint_units(110,120,100)==3 && hint_units(120,0,100)==1);
}
""")

    def test_dynamic_state_packing(self):
        draw = (ANDROID / 'gfx_vk_exec_draws.inc').read_text()
        self.run_c(r"""
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
static struct { VkBuffer vb[17]; VkDeviceSize vo[17]; } g_bc;
static int g_pack_state, calls, vk_perf_detail=1;
static uint64_t vk_stencil_saved, vk_vertex_saved, g_vb_calls;
static unsigned masks[8];
static void vkCmdBindVertexBuffers(VkCommandBuffer cb, uint32_t first, uint32_t n,
                                   const VkBuffer *vb, const VkDeviceSize *vo) {
    assert(vb==g_bc.vb+first && vo==g_bc.vo+first);
    assert(n && first+n<=17); masks[calls++]=((1u<<n)-1)<<first;
}
static void set(VkCommandBuffer cb, VkStencilFaceFlags faces, uint32_t val) {
    assert(val==5 || val==8); masks[calls++]=faces;
}
""" + csrc.between(draw, 'typedef void (VKAPI_PTR *stencil_cmd)', 'static void set_dynamic(') + r"""
int main(void) {
    int old[]={5,5}, val[]={5,5};
    stencil_set(0,set,old,val,0); assert(calls==2 && masks[0]==1 && masks[1]==2);
    g_pack_state=1; calls=0; stencil_set(0,set,old,val,0);
    assert(calls==1 && masks[0]==3);
    stencil_set(0,set,old,val,1); assert(calls==1);
    val[1]=8; stencil_set(0,set,old,val,1); assert(calls==2 && masks[1]==2 && old[1]==8);
    calls=0; bind_vertex_runs(0,0x10037);
    assert(vk_vertex_saved==3 && vk_stencil_saved==2 && g_vb_calls==3);
    assert(calls==3 && masks[0]==7 && masks[1]==48 && masks[2]==65536);
}
""")

    def test_wait_order_matches_kernel_selection(self):
        thread = (DM / 'host/hle_thread.c').read_text()
        self.run_c(r"""
typedef struct thr { int wkind,prio; uint64_t wkey,waddr,wseq; struct thr *next; } thr_t;
static thr_t *g_wait;
""" + csrc.function(thread, 'static void wait_unlink(')
                   + csrc.function(thread, 'static thr_t *pick(')
                   + csrc.between(thread, 'enum { WAIT_BATCH', 'static int wait_batch_on(')
                   + csrc.function(thread, 'static int wait_batch(') + r"""
int main(void) {
    thr_t threads[96], *batch[WAIT_BATCH];
    for(int kind=1;kind<=3;kind++) for(int limit=-1;limit<=30;limit++) {
        g_wait=NULL;
        for (unsigned i=0;i<96;i++) {
            threads[i]=(thr_t){i%7?kind:4,(i*23)%5,i%3?1:2,i%4?2:1,i,g_wait};
            g_wait=&threads[i];
        }
        int total=wait_batch(kind,1,limit,batch), n=0;
        int want=limit<=0||limit>WAIT_BATCH?WAIT_BATCH:limit;
        for(thr_t *t;(t=pick(kind,1));n++) {
            if (n<want) assert(batch[n]==t);
            wait_unlink(t);
        }
        assert(n==total && total>WAIT_BATCH && wait_batch(kind,1,limit,batch)==0);
    }
}
""")

    def test_spirv_dead_chain_and_invalid_bounds(self):
        self.run_c(r"""
#include "vk_spv_dead.h"
int main(void) {
    uint32_t n, words[]={0x07230203,0x10000,0,30,0,
        (4<<16)|124,2,10,5,(5<<16)|128,2,11,10,10,
        (4<<16)|124,2,12,5,(3<<16)|62,6,12};
    uint32_t *out=spv_trim_dead(words,21,&n);
    assert(out && n==12 && !memcmp(out+5,words+14,7*4));
    assert(!spv_trim_dead(out,n,&n)); free(out);
    words[5]=0; assert(!spv_trim_dead(words,21,&n));
    words[5]=0xffff007c; assert(!spv_trim_dead(words,21,&n));
    words[5]=(4<<16)|124; words[7]=30; assert(!spv_trim_dead(words,21,&n));
}
""")

    @unittest.skipUnless(shutil.which('spirv-as') and shutil.which('spirv-val'), 'SPIR-V tools required')
    def test_validate_optimized_module(self):
        asm = self.root / 'shader.spvasm'
        asm.write_text("""OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint GLCompute %main "main"
OpExecutionMode %main LocalSize 1 1 1
%void = OpTypeVoid
%fn = OpTypeFunction %void
%u = OpTypeInt 32 0
%f = OpTypeFloat 32
%x = OpConstant %u 123
%main = OpFunction %void None %fn
%block = OpLabel
%a = OpIAdd %u %x %x
%b = OpBitcast %f %a
OpReturn
OpFunctionEnd
""")
        target = ['--target-env', 'vulkan1.1']
        subprocess.run(['spirv-as', *target, str(asm), '-o', 'in.spv'], cwd=self.root, check=True)
        self.run_c(r"""
#include <stdio.h>
#include "vk_spv_dead.h"
int main(void) {
    uint32_t w[256], n;
    FILE *f=fopen("in.spv","rb"); assert(f);
    size_t len=fread(w,4,256,f); fclose(f);
    uint32_t *out=spv_trim_dead(w,len,&n); assert(out && n+9==len);
    f=fopen("out.spv","wb"); assert(f && fwrite(out,4,n,f)==n);
    fclose(f); free(out);
}
""")
        for name in ('in.spv', 'out.spv'):
            subprocess.run(['spirv-val', *target, name], cwd=self.root, check=True)
