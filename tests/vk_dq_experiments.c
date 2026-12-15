// Real queue, deterministic publications, stand-in driver.
static int full, narrow, fills;
static void test_bar(VkCommandBuffer cb, VkPipelineStageFlags s, VkPipelineStageFlags d, VkDependencyFlags flags,
                     uint32_t nm, const VkMemoryBarrier *m, uint32_t nb, const VkBufferMemoryBarrier *b,
                     uint32_t ni, const VkImageMemoryBarrier *i) {
    assert(s == d && nm == 1 && m);
    if (s == VK_PIPELINE_STAGE_TRANSFER_BIT) {
        assert(m->srcAccessMask == VK_ACCESS_TRANSFER_WRITE_BIT);
        narrow++;
    } else full++;
}
static void test_fill(VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, VkDeviceSize n, uint32_t word) {
    assert(word == (uint32_t)fills++);
}
static void sync_all(VkCommandBuffer cb) {
    VkMemoryBarrier b = {VK_STRUCTURE_TYPE_MEMORY_BARRIER, NULL, VK_ACCESS_MEMORY_READ_BIT|VK_ACCESS_MEMORY_WRITE_BIT,
                        VK_ACCESS_MEMORY_READ_BIT|VK_ACCESS_MEMORY_WRITE_BIT};
    vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1,&b,0,NULL,0,NULL);
}
static void check_access(void) {
    gpu_uses u = {0};
    assert(access_add(&u,1,0,1,32,32) && access_add(&u,1,0,0,64,32) && !access_conflicts(&u,1));
    u.use[1].at--; assert(access_conflicts(&u,1)==ACCESS_RAW);
    u.use[0].write=0; u.use[1].write=1; assert(access_conflicts(&u,1)==ACCESS_WAR);
    u.use[1].image=1; assert(access_conflicts(&u,1)&ACCESS_ALIAS);
    assert(!access_add(&u,1,0,1,UINT64_MAX-3,10));
    for (int i=0;i<2;i++) {
        fine_barriers = i;
        full = narrow = fills = 0;
        sync_all(CB(1)); sync_all(CB(1));
        for (unsigned j=0; j<3; j++) {
            vkCmdFillBuffer(CB(1), (VkBuffer)1, j%2*32, 32, j);
            sync_all(CB(1));
        }
        sync_all(CB(2)); vk_dq_drain();
        assert(fills==3 && full==(i?3:6) && narrow==i);
        assert(access_stats.waw);
    }
}
static _Atomic unsigned pools, allocated, resets, active, peak;
static int fail_alloc, fail_end, executed, serial, next_draw, expect_count;
static unsigned draws[512], first_draw[512];
static VkDeviceAddress address_bound[512];
static unsigned range_set[512];
static void bind_db(VkCommandBuffer cb, uint32_t n, const VkDescriptorBufferBindingInfoEXT *b) {
    assert(n==1 && b->address==4096);
    address_bound[(uintptr_t)cb]=b->address;
}
static void offsets_db(VkCommandBuffer cb,VkPipelineBindPoint bp,VkPipelineLayout l,uint32_t first,uint32_t n,
                       const uint32_t *indices,const VkDeviceSize *offsets) {
    assert(n==2 && !indices[0] && !indices[1] && !first && address_bound[(uintptr_t)cb]==4096);
    assert(offsets[0]+64==offsets[1]); range_set[(uintptr_t)cb]=(unsigned)offsets[0];
}
static VkResult create_pool(VkDevice d, const VkCommandPoolCreateInfo *ci, const VkAllocationCallbacks *a, VkCommandPool *p) {
    *p = (VkCommandPool)(uintptr_t)(++pools); return VK_SUCCESS;
}
static VkResult reset_pool(VkDevice d, VkCommandPool pool, VkCommandPoolResetFlags f) {
    assert(!active); resets++; return VK_SUCCESS;
}
static VkResult alloc_sec(VkDevice d, const VkCommandBufferAllocateInfo *a, VkCommandBuffer *cb) {
    assert(a->level == VK_COMMAND_BUFFER_LEVEL_SECONDARY && a->commandBufferCount==1);
    if (fail_alloc) return VK_ERROR_OUT_OF_HOST_MEMORY;
    *cb = CB(10+(++allocated)); return VK_SUCCESS;
}
static VkResult begin_sec(VkCommandBuffer cb, const VkCommandBufferBeginInfo *bi) {
    assert(bi->flags & VK_COMMAND_BUFFER_USAGE_RENDER_PASS_CONTINUE_BIT);
    assert(bi->pInheritanceInfo->renderPass == (VkRenderPass)3 && bi->pInheritanceInfo->framebuffer == (VkFramebuffer)4);
    draws[(uintptr_t)cb]=0;
    unsigned n=++active, old=peak;
    while (n>old && !atomic_compare_exchange_weak(&peak,&old,n)) {}
    if (!executed && !fail_end) {
        for (int i=0; i<500 && peak<4; i++) usleep(100);
    }
    return VK_SUCCESS;
}
static VkResult end_sec(VkCommandBuffer cb) { active--; return fail_end ? VK_ERROR_OUT_OF_HOST_MEMORY : VK_SUCCESS; }
static void test_draw(VkCommandBuffer cb,uint32_t i,uint32_t b,uint32_t c,uint32_t d) {
    assert(range_set[(uintptr_t)cb]==i*128);
    if (cb==CB(1)) { assert(serial && next_draw++==(int)i); return; }
    uintptr_t k=(uintptr_t)cb;
    if (!draws[k]) first_draw[k]=i;
    assert(first_draw[k]+draws[k]++==i);
}
static void rp_start(VkCommandBuffer cb, const VkRenderPassBeginInfo *info, VkSubpassContents c) {
    assert(cb==CB(1) && !active && info->renderPass==(VkRenderPass)3);
    const VkRenderPassAttachmentBeginInfo *att = info->pNext;
    assert(info->pClearValues[0].color.uint32[0]==21 && att->pAttachments[0]==(VkImageView)7);
    serial=c==VK_SUBPASS_CONTENTS_INLINE;
}
static void execute(VkCommandBuffer cb, uint32_t n, const VkCommandBuffer *list) {
    assert(cb==CB(1) && !active && !serial && n>=1 && n<=4);
    for (unsigned i=0;i<n;i++) {
        uintptr_t k=(uintptr_t)list[i];
        if (expect_count==512) assert(n==4 && draws[k]==128);
        assert(first_draw[k]==(unsigned)next_draw);
        next_draw+=(int)draws[k];
    }
    executed++;
}
static void rp_end(VkCommandBuffer cb) { assert(next_draw==expect_count); }
static void try_pass(int count, int drain, int fallback) {
    VkImageView v=(VkImageView)7;
    VkRenderPassAttachmentBeginInfo att={VK_STRUCTURE_TYPE_RENDER_PASS_ATTACHMENT_BEGIN_INFO,NULL,1,&v};
    VkClearValue cv={.color.uint32={21}};
    VkRenderPassBeginInfo bi={VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,&att,(VkRenderPass)3,(VkFramebuffer)4,{{0,0},{2,2}},1,&cv};
    next_draw=0; expect_count=count; serial=-1;
    vk_secondary_begin(CB(1)); vkCmdBeginRenderPass(CB(1),&bi,VK_SUBPASS_CONTENTS_INLINE);
    v=NULL; cv.color.uint32[0]=1;
    for (int i=0;i<count;i++) {
        if (i==drain) vk_dq_drain();
        vk_secondary_cut();
        VkDeviceSize off[2]={(unsigned)i*128,(unsigned)i*128+64};
        vk_dq_descriptors(CB(1),(VkPipelineLayout)1,4096,2,off); off[1]=0;
        vkCmdDraw(CB(1),(unsigned)i,1,0,0);
    }
    vkCmdEndRenderPass(CB(1)); vk_dq_drain();
    assert(serial==fallback && next_draw==count);
}
static void check_secondary(void) {
    assert(vk_secondary && sec_lanes==4);
    vk_secondary_slot(2);
    try_pass(128,-1,0);
    assert(peak==4 && allocated==4 && executed==1 && sec_counts.buffers==4);
    fail_alloc=1; try_pass(80,-1,1); fail_alloc=0;
    fail_end=1; try_pass(80,-1,1); fail_end=0;
    assert(sec_counts.failures==2 && !resets);
    try_pass(80,31,1);
    vk_secondary_slot(2); assert(resets==4);
    try_pass(512,-1,0);
    sec_auto=1; atomic_store(&sec_grain,32);
    try_pass(5,-1,1);
    atomic_store(&sec_grain,32);
    try_pass(65,-1,0); assert(sec_counts.buffers==10);
    for (int i=0;i<100;i++) { vk_secondary_slot(2); try_pass(240,-1,0); }
    assert(executed==103);
    // Overflow the producer's capture scratch in a single pass.
    try_pass(25000,-1,1);
    vk_secondary_slot(2); sec_auto=0;
    for (int i=0;i<SEC_PER_LANE;i++) try_pass(1,-1,0);
    try_pass(1,-1,1);
}
static int experiments(void) {
    setenv("DM_VK_MT_REPLAY","1",1);
    setenv("DM_VK_DQ_BATCH","64",1);
    setenv("DM_VK_ACCESS_TRACK","1",1);
    vkCmdPipelineBarrier = test_bar; vkCmdFillBuffer = test_fill;
    setenv("DM_VK_SECONDARY","1",1); setenv("DM_VK_SECONDARY_WORKERS","3",1);
    vk_db.bind=bind_db; vk_db.set=offsets_db;
    vkCmdBeginRenderPass=rp_start; vkCmdEndRenderPass=rp_end; vkCmdExecuteCommands=execute;
    vkCmdDraw=test_draw; vkCreateCommandPool=create_pool; vkAllocateCommandBuffers=alloc_sec;
    vkResetCommandPool=reset_pool; vkBeginCommandBuffer=begin_sec; vkEndCommandBuffer=end_sec;
    vk_dq_init();
    check_access();
    check_secondary();
    return 0;
}
