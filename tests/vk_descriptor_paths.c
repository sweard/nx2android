#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <stdatomic.h>
#include <pthread.h>
#include <assert.h>
#include "nvn_hmap.h"
#include "runtime.h"
#define VKLOG(...) ((void)0)
#define DEFINE(f) PFN_##f f;
VK_FNS(DEFINE) VK_DEV_FNS(DEFINE)
vkdev_t V;
static struct { vkshader_t *sh[3]; } S;
typedef int pkey;
static int db_build, builds, writes, fail, probes;
static VkPipeline build_pipeline(const pkey *k, VkPipelineLayout pl, vkshader_t *const stages[3]) {
    assert(db_build && pl); builds++;
    return (VkPipeline)(uintptr_t)(fail ? 1 : 8);
}
uint32_t vk_mem_type(uint32_t bits, VkMemoryPropertyFlags want, VkMemoryPropertyFlags avoid) { return 0; }
static VkDescriptorSet vk_alloc_set(VkDescriptorSetLayout l) { return (VkDescriptorSet)9; }
#include "gfx_vk_descriptor_device.inc"
#include "gfx_vk_descriptor_buffer.inc"
#include "gfx_vk_bindless.inc"

static void features(VkPhysicalDevice pd, VkPhysicalDeviceFeatures2 *q) {
    probes++;
    for (VkBaseOutStructure *b=q->pNext; b; b=b->pNext) {
        if (b->sType==VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_FEATURES_EXT)
            ((VkPhysicalDeviceDescriptorBufferFeaturesEXT *)b)->descriptorBuffer = 1;
        else {
            VkPhysicalDeviceDescriptorIndexingFeatures *i=(void *)b;
            i->descriptorBindingPartiallyBound=i->descriptorBindingUpdateUnusedWhilePending=i->descriptorBindingSampledImageUpdateAfterBind=1;
        }
    }
}
static void properties(VkPhysicalDevice pd, VkPhysicalDeviceProperties2 *q) {
    for (VkBaseOutStructure *b=q->pNext; b; b=b->pNext) {
        if (b->sType==VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_PROPERTIES_EXT) {
            VkPhysicalDeviceDescriptorBufferPropertiesEXT *p=(void *)b;
            p->descriptorBufferOffsetAlignment=32;
            p->maxDescriptorBufferBindings=p->maxResourceDescriptorBufferBindings=p->maxSamplerDescriptorBufferBindings=1;
            p->maxResourceDescriptorBufferRange=p->maxSamplerDescriptorBufferRange=VK_DB_BYTES;
            p->resourceDescriptorBufferAddressSpaceSize=p->samplerDescriptorBufferAddressSpaceSize=
                p->descriptorBufferAddressSpaceSize=VK_TABLE_SLOTS*VK_DB_BYTES;
            p->combinedImageSamplerDescriptorSingleArray=1;
        } else {
            VkPhysicalDeviceDescriptorIndexingProperties *p=(void *)b;
            p->maxPerStageDescriptorUpdateAfterBindSamplers=p->maxPerStageDescriptorUpdateAfterBindSampledImages=
                p->maxDescriptorSetUpdateAfterBindSamplers=p->maxDescriptorSetUpdateAfterBindSampledImages=
                p->maxPerStageUpdateAfterBindResources=VK_TABLE_SIZE;
            p->maxUpdateAfterBindDescriptorsInAllPools=fail?1:VK_TABLE_SLOTS*VK_TABLE_SIZE;
        }
    }
}
static void noop(void) {}
static PFN_vkVoidFunction entry(VkDevice d,const char *name) { return fail && !strcmp(name,"vkGetDescriptorEXT") ? NULL : noop; }
static void caps_test(void) {
    vkGetPhysicalDeviceProperties2=properties; vkGetPhysicalDeviceFeatures2=features; vkGetDeviceProcAddr=entry;
    VkPhysicalDeviceVulkan12Features f={.bufferDeviceAddress=1};
    VkPhysicalDeviceFeatures core={.shaderSampledImageArrayDynamicIndexing=1};
    VkPhysicalDeviceDescriptorBufferFeaturesEXT enable={0};
    unsetenv("DM_VK_BINDLESS"); unsetenv("DM_VK_DESCRIPTOR_BUFFER"); unsetenv("DM_VK_DESCRIPTOR_CAPS");
    assert(!descriptor_probe(&f,&core,1,1,1,0,&enable) && !probes);
    setenv("DM_VK_DESCRIPTOR_CAPS","1",1);
    assert(descriptor_probe(&f,&core,1,1,1,0,&enable) && probes==1 && !V.db && !V.bindless && !enable.descriptorBuffer);
    setenv("DM_VK_BINDLESS","1",1); setenv("DM_VK_DESCRIPTOR_BUFFER","1",1);
    descriptor_probe(&f,&core,0,0,0,0,&enable); assert(!V.db && !V.bindless);
    descriptor_probe(&f,&core,1,0,1,0,&enable); assert(!V.db && V.bindless);
    fail=1; descriptor_probe(&f,&core,1,1,1,0,&enable); assert(V.db && !V.bindless && enable.descriptorBuffer);
    descriptor_entry_points(); assert(!V.db);
    fail=0; descriptor_probe(&f,&core,1,1,1,0,&enable); descriptor_entry_points(); assert(V.db && V.bindless);
    f.bufferDeviceAddress=0; descriptor_probe(&f,&core,1,1,1,0,&enable); assert(!V.db && V.bindless);
}
static VkResult create_layout(VkDevice d,const VkDescriptorSetLayoutCreateInfo *ci,const VkAllocationCallbacks *a,VkDescriptorSetLayout *out) {
    assert(ci->flags==VK_DESCRIPTOR_SET_LAYOUT_CREATE_DESCRIPTOR_BUFFER_BIT_EXT);
    if (ci->bindingCount==2) {
        assert(ci->pBindings[0].binding==2 && ci->pBindings[1].binding==7);
        assert(ci->pBindings[0].descriptorType==VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER);
    }
    *out=(VkDescriptorSetLayout)(uintptr_t)ci->bindingCount;
    return VK_SUCCESS;
}
static void layout_size(VkDevice d,VkDescriptorSetLayout l,VkDeviceSize *n) { *n=l==(VkDescriptorSetLayout)2?48:40; }
static void layout_offset(VkDevice d,VkDescriptorSetLayout l,uint32_t binding,VkDeviceSize *o) { *o=binding==7?24:0; }
static VkResult layout(VkDevice d,const VkPipelineLayoutCreateInfo *ci,const VkAllocationCallbacks *a,VkPipelineLayout *p) {
    assert(ci->setLayoutCount==2); *p=(VkPipelineLayout)7; return VK_SUCCESS;
}
static void encode(VkDevice d,const VkDescriptorGetInfoEXT *g,size_t n,void *data) {
    if (g->type==VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER) {
        assert(n==16 && g->data.pUniformBuffer->range==16);
        memcpy(data,&g->data.pUniformBuffer->address,8);
    } else {
        assert(n==20 && g->type==VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER && g->data.pCombinedImageSampler->imageView==(VkImageView)4);
        memset(data,7,n);
    }
}
static void update(VkDevice d,uint32_t n,const VkWriteDescriptorSet *w,uint32_t nc,const VkCopyDescriptorSet *copies) {
    if (V.bindless) {
        assert(n==1 && w->dstArrayElement==tables[descriptor_slot].count-1 && w->descriptorCount==1);
    } else {
        assert(w->dstSet==(VkDescriptorSet)9);
        if (n==2) assert(w->descriptorType==VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC && !w->pBufferInfo->offset);
        else assert(w->pImageInfo[0].imageView==(VkImageView)4);
    }
    writes++;
}
static void buffer_test(void) {
    vkCreateDescriptorSetLayout=create_layout; vkCreatePipelineLayout=layout; vkUpdateDescriptorSets=update;
    vk_db.size=layout_size; vk_db.offset=layout_offset; vk_db.get=encode;
    V.db=1; V.db_robust=1; V.db_props.descriptorBufferOffsetAlignment=32;
    V.db_props.robustUniformBufferDescriptorSize=16; V.db_props.combinedImageSamplerDescriptorSize=20;
    static uint8_t bytes[VK_DB_BYTES];
    vk_descriptor_slot(0); db_current->data=bytes; assert(db_ready());
    VkBuffer buf=(VkBuffer)131;
    unsigned k=db_hash(buf); db_hosts[k].address=4096; db_hosts[k].bytes=512; db_hosts[k].buffer=buf;
    assert(!vk_db_addr(buf,511,2) && !vk_db_addr((VkBuffer)132,0,4));
    dmsv_bind bindings[]={{.binding=7,.count=1},{.binding=2,.count=1}};
    vkshader_t vert={.nbind=2,.b=bindings,.dyn={1,1},.ndyn=2};
    VkDescriptorBufferInfo b={buf,0,16};
    VkWriteDescriptorSet w[2]={{.descriptorType=VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC,.descriptorCount=1,.pBufferInfo=&b,.dstBinding=7}};
    w[1]=w[0]; w[1].dstBinding=2;
    uint32_t dynamic[]={32,256};
    assert(db_offer(0,&vert,w,2,dynamic));
    VkDescriptorImageInfo image={(VkSampler)5,(VkImageView)4,VK_IMAGE_LAYOUT_GENERAL};
    dmsv_bind img={.binding=0,.count=2};
    vkshader_t frag={.nbind=1,.b=&img};
    VkDescriptorImageInfo pair[2]={image,image};
    VkWriteDescriptorSet tex={.descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,.descriptorCount=2,.pImageInfo=pair};
    assert(db_offer(1,&frag,&tex,1,NULL)); pair[0].imageView=NULL;
    VkPipeline pipeline=(VkPipeline)5; VkPipelineLayout pl=NULL; VkDeviceSize offsets[2];
    assert(db_draw(NULL,2,(VkPipelineLayout)2,&pipeline,&pl,offsets));
    assert(offsets[0]==0 && offsets[1]==64 && db_current->used==128 && pipeline==(VkPipeline)8 && !db_build);
    uint64_t a,z; memcpy(&a,bytes,8); memcpy(&z,bytes+24,8);
    assert(a==4096+32 && z==4096+256 && bytes[64]==7 && bytes[103]==7 && !bytes[104]);
    pipeline=(VkPipeline)5;
    assert(db_draw(NULL,2,(VkPipelineLayout)2,&pipeline,&pl,offsets) && builds==1 && offsets[0]==128);
    db_current->used=VK_DB_BYTES-64;
    assert(!db_draw(NULL,2,(VkPipelineLayout)2,&pipeline,&pl,offsets) && db_current->used==VK_DB_BYTES-64);
    vk_descriptor_slot(0); fail=1;
    assert(!db_draw(NULL,2,(VkPipelineLayout)2,&pipeline,&pl,offsets) && !db_current->used);
    VkDescriptorSet sets[2]={0}; VkDescriptorSetLayout layouts[2]={0};
    db_fallback(sets,layouts,2); assert(writes==2 && sets[0] && sets[1]);
    assert(!db_offer(1,&frag,&tex,1,NULL));
    b.buffer=(VkBuffer)132; assert(!db_offer(0,&vert,w,2,dynamic));
}
static VkResult create_pool(VkDevice d,const VkDescriptorPoolCreateInfo *ci,const VkAllocationCallbacks *a,VkDescriptorPool *out) {
    assert(ci->flags==VK_DESCRIPTOR_POOL_CREATE_UPDATE_AFTER_BIND_BIT && ci->pPoolSizes[0].descriptorCount==64);
    *out=(VkDescriptorPool)1; return VK_SUCCESS;
}
static VkResult alloc(VkDevice d,const VkDescriptorSetAllocateInfo *ai,VkDescriptorSet *out) {
    *out=(VkDescriptorSet)(uintptr_t)(descriptor_slot+1); return VK_SUCCESS;
}
static unsigned array_calls, array_copies;
static void page_write(VkDevice d,uint32_t n,const VkWriteDescriptorSet *w,uint32_t nc,const VkCopyDescriptorSet *copies) {
    assert(n+nc==2);
    if (nc) assert(copies[0].descriptorCount==2 && copies[0].srcSet!=copies[0].dstSet);
    array_calls++; array_copies+=nc;
}
static void array_test(void) {
    vkUpdateDescriptorSets=page_write;
    VkDescriptorImageInfo images[2]={{(VkSampler)1,(VkImageView)2,VK_IMAGE_LAYOUT_GENERAL},
        {(VkSampler)3,(VkImageView)4,VK_IMAGE_LAYOUT_GENERAL}};
    VkWriteDescriptorSet w[2]={
        {.descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,.descriptorCount=2,.pImageInfo=images,.dstBinding=1},
        {.descriptorType=VK_DESCRIPTOR_TYPE_SAMPLER,.descriptorCount=2,.pImageInfo=images,.dstBinding=3}};
    for (unsigned i=0;i<5;i++) {
        w[0].dstSet=w[1].dstSet=(VkDescriptorSet)(uintptr_t)(20+i);
        if (i==2) images[1].imageView=(VkImageView)8;
        if (i==3) images[1].sampler=(VkSampler)16;
        indexed_writes(i==4?2:1,w,2);
        assert(array_copies==(i==0?0:i==1?2:3));
    }
    assert(array_calls==5 && desc_stats.arrays==3);
}
static void table_test(void) {
    array_test();
    vkCreateDescriptorPool=create_pool; vkAllocateDescriptorSets=alloc; vkUpdateDescriptorSets=update;
    V.bindless=1; vk_descriptor_slot(0);
    uint32_t index;
    for (unsigned i=0;i<64;i++) assert(table_image((VkDescriptorSetLayout)1,(VkImageView)(uintptr_t)(i+1),(VkSampler)1,&index) && index==i);
    assert(!table_image((VkDescriptorSetLayout)1,(VkImageView)1,(VkSampler)2,&index));
    assert(table_image((VkDescriptorSetLayout)1,(VkImageView)1,(VkSampler)1,&index) && index==0 && writes==64);
    vk_descriptor_slot(1); assert(tables[0].count==64);
    assert(table_image((VkDescriptorSetLayout)1,(VkImageView)1,(VkSampler)2,&index)==(VkDescriptorSet)2 && index==0);
    vk_descriptor_slot(0);
    assert(table_image((VkDescriptorSetLayout)1,(VkImageView)1,(VkSampler)2,&index)==(VkDescriptorSet)1 && index==0 && writes==66);
}
int main(int argc,char **argv) {
    assert(argc==2);
    if (!strcmp(argv[1],"caps")) caps_test();
    else if (!strcmp(argv[1],"buffer")) buffer_test();
    else table_test();
    return 0;
}
