"""Run the GPU diagnostics against a fake timestamp queue, including refused submissions."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import csrc


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class PartTimes(unittest.TestCase):
    def test_part_queries(self):
        dm = csrc.REPO / 'nxnative/dm'
        code = r"""
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define MAIN_CBS 32
#define NSLOT 6
static int vk_perf_detail = 1, fail, logs, reads, creates, resets, writes;
static unsigned part_bits = 36;
static VkQueryPool g_tsq = (VkQueryPool)1;
static struct { VkDevice dev; VkPhysicalDeviceProperties props; } V;
static char last[512];
#define VKLOG(...) do { logs++; snprintf(last, sizeof last, __VA_ARGS__); } while (0)
static VkResult vkCreateQueryPool(VkDevice d, const VkQueryPoolCreateInfo *i, const void *a, VkQueryPool *p) {
    assert(i->queryCount == 2*NSLOT*MAIN_CBS); creates++;
    *p = (VkQueryPool)2; return fail ? VK_ERROR_OUT_OF_HOST_MEMORY : VK_SUCCESS;
}
static void vkCmdResetQueryPool(VkCommandBuffer c, VkQueryPool p, uint32_t q, uint32_t n) {
    assert(p == (VkQueryPool)2 && n==2 && q==2*resets++ && q==writes);
}
static void vkCmdWriteTimestamp(VkCommandBuffer c, VkPipelineStageFlagBits stage, VkQueryPool p, uint32_t q) {
    assert(q==writes++ && q/2 < resets);
    assert(stage == (q%2 ? VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT : VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT));
}
static VkResult vkGetQueryPoolResults(VkDevice d, VkQueryPool p, unsigned first, unsigned count,
                                     size_t len, uint64_t *t, VkDeviceSize stride, VkQueryResultFlags flags) {
    assert(first==2*MAIN_CBS*5 && flags==VK_QUERY_RESULT_64_BIT && count==6 && len>=48 && stride==8);
    reads++;
    uint64_t v[] = {0,5, 15,21, 29,34}; memcpy(t,v,sizeof v);
    return fail ? VK_NOT_READY : VK_SUCCESS;
}
#include "gfx_vk_part_times.inc"
int main(void) {
    setenv("DM_VK_PART_TIMES","0",1); part_times_init(); assert(!part_pool && !creates);
    setenv("DM_VK_PART_TIMES","1",1); fail=1; part_times_init(); assert(!part_pool && creates==1);
    fail=0; part_times_init(); assert(part_pool); logs=0;
    for (int s=0; s<NSLOT; ++s) for (int n=1; n<=MAIN_CBS; ++n)
        for (int e=0;e<2;e++) part_stamp(NULL,s,n,e);
    assert(writes==2*NSLOT*MAIN_CBS);
    part_frame f={0};
    uint64_t mask=(1ull<<36)-1;
    uint64_t overlap[]={mask-9, 2, mask-4, 1, 1, 4, 9, 17};
    assert(part_add(&f, overlap, 4, 36) && f.covered==22 && f.longest==12 && f.span==27);
    assert(!part_add(&f, overlap, 4, 0) && !part_add(&f, overlap, 4, 65));
    assert(!part_add(&f, overlap, 0, 64) && !part_add(&f, overlap, MAIN_CBS+1, 64));
    uint64_t backwards[]={5,10,9,8};
    assert(!part_add(&f,backwards,2,64) && f.covered==22 && f.parts==4);
    uint64_t wrap[]={UINT64_MAX-1, 3};
    assert(part_add(&f,wrap,1,64) && f.covered==27);
    V.props.limits.timestampPeriod=1000000;
    for (int i=0;i<104;i++) part_complete(12,5,3,10000);
    assert(!logs);
    part_complete(13,-1,3,0);
    assert(reads==104 && logs==1 && strstr(last,"frame=12 submissions=104 parts=312 span_ms=3536.0000 covered_ms=1664.0000 gaps_ms=1872.0000 longest_ms=6.0000 recorder_ms=1.0400"));
    fail=1; part_complete(13,5,3,0); fail=0; part_complete(13,5,3,0);
    assert(logs==1);
    part_complete(14,5,3,0);
    assert(logs==2 && strstr(last,"frame=13 incomplete=1/3") && !strstr(last,"covered_ms"));
}
"""
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / 'part.c'
            src.write_text(code, encoding='utf-8')
            out = src.with_suffix('')
            subprocess.run(['cc', '-std=gnu11', '-I', dm / 'android', '-I', dm / 'third_party/vulkan-headers/include',
                            src, '-o', out], check=True)
            subprocess.run([out], cwd=folder, check=True, timeout=10)
