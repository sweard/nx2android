// A translated shader can already dynamically index arrays in its stage
// layout. On a set miss (a different UBO, for example), reuse immutable
// runs from that submission's earlier sets. The shader keeps its original
// guest indices. Never reuse a sampler solely by texture ID or by hash.
static void indexed_writes(uint64_t epoch, VkWriteDescriptorSet *w, unsigned n) {
    static struct {
        uint64_t epoch;
        VkDescriptorSet set;
        VkDescriptorType type;
        unsigned binding, count;
        VkDescriptorImageInfo images[32];
    } pages[64];
    VkCopyDescriptorSet copies[96];
    VkWriteDescriptorSet writes[96];
    unsigned nw = 0, nc = 0;
    for (unsigned i = 0; i < n; i++) {
        const VkWriteDescriptorSet *a = w+i;
        VkDescriptorType t = a->descriptorType;
        if (a->descriptorCount > 1 && a->descriptorCount <= 32 && !a->dstArrayElement && a->pImageInfo &&
            (t == VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE || t == VK_DESCRIPTOR_TYPE_SAMPLER || t == VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER)) {
            unsigned k = (a->dstBinding*17u + (unsigned)t*7u) % 64;
            typeof(*pages) *page = pages+k;
            int same = page->epoch == epoch && page->set && page->set != a->dstSet &&
                       page->binding == a->dstBinding && page->type == t && page->count == a->descriptorCount;
            for (unsigned j = 0; same && j < page->count; j++) {
                const VkDescriptorImageInfo *image = a->pImageInfo+j, *old = page->images+j;
                if (t != VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE && old->sampler != image->sampler) same = 0;
                if (t != VK_DESCRIPTOR_TYPE_SAMPLER && (old->imageView != image->imageView || old->imageLayout != image->imageLayout)) same = 0;
            }
            if (same) {
                copies[nc++] = (VkCopyDescriptorSet){VK_STRUCTURE_TYPE_COPY_DESCRIPTOR_SET, NULL, page->set, page->binding, 0,
                    a->dstSet, a->dstBinding, 0, a->descriptorCount};
                continue;
            }
            page->epoch = epoch; page->set = a->dstSet; page->binding = a->dstBinding; page->type = t; page->count = a->descriptorCount;
            memcpy(page->images, a->pImageInfo, a->descriptorCount*sizeof *page->images);
        }
        writes[nw++] = *a;
    }
    vkUpdateDescriptorSets(V.dev, nw, writes, nc, copies);
    desc_stats.arrays += nc;
}

// A table belongs to a submission slot, including all of its early submits.
// Append only into previously unused entries. A push constant selects one
// immutable (view, sampler) pair, never a guest ID that can be re-registered.
typedef struct {
    VkDescriptorPool pool;
    VkDescriptorSet set;
    VkDescriptorImageInfo images[VK_TABLE_SIZE];
    unsigned count;
    int failed;
} image_table;
static image_table tables[VK_TABLE_SLOTS];
static void table_reset(unsigned slot) { tables[slot].count = 0; }
static VkDescriptorSet table_image(VkDescriptorSetLayout layout, VkImageView view, VkSampler sampler, uint32_t *index) {
    if (descriptor_slot >= VK_TABLE_SLOTS || !view || !sampler) return VK_NULL_HANDLE;
    image_table *t = tables + descriptor_slot;
    if (t->failed) return VK_NULL_HANDLE;
    if (!t->set) {
        VkDescriptorPoolSize size = {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VK_TABLE_SIZE};
        VkDescriptorPoolCreateInfo ci = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL,
            VK_DESCRIPTOR_POOL_CREATE_UPDATE_AFTER_BIND_BIT, 1, 1, &size};
        t->failed = 1;
        if (vkCreateDescriptorPool(V.dev, &ci, NULL, &t->pool)) return VK_NULL_HANDLE;
        VkDescriptorSetAllocateInfo ai = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, NULL, t->pool, 1, &layout};
        if (vkAllocateDescriptorSets(V.dev, &ai, &t->set)) {
            vkDestroyDescriptorPool(V.dev, t->pool, NULL);
            return VK_NULL_HANDLE;
        }
        t->failed = 0;
    }
    for (unsigned i = 0; i < t->count; i++) if (t->images[i].imageView == view && t->images[i].sampler == sampler) {
        *index = i; desc_stats.indexed++; desc_stats.hits++;
        return t->set;
    }
    if (t->count == VK_TABLE_SIZE) return VK_NULL_HANDLE;
    *index = t->count++;
    t->images[*index] = (VkDescriptorImageInfo){sampler, view, VK_IMAGE_LAYOUT_GENERAL};
    VkWriteDescriptorSet w = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, t->set, 0, *index, 1,
                               VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, t->images+*index};
    vkUpdateDescriptorSets(V.dev, 1, &w, 0, NULL);
    desc_stats.indexed++;
    return t->set;
}
