// Optional graphics path, local to replay. Keep the standard pipeline cache,
// keys and prewarm stream untouched. Never mix set and buffer layouts within
// a pipeline. No GPU address is ever obtained from a guest/imported pool.
typedef struct {
    VkBuffer buffer;
    VkDeviceMemory mem;
    VkDeviceAddress base;
    VkDeviceSize used;
    uint8_t *data;
    int failed;
} db_arena;
static db_arena db_blocks[VK_TABLE_SLOTS], *db_current;
static unsigned descriptor_slot;
static struct { _Atomic uint64_t draws, fallback, bytes, indexed, hits, arrays; } desc_stats;
static void table_reset(unsigned slot);
void vk_descriptor_slot(unsigned slot) {
    descriptor_slot = slot;
    db_current = slot < VK_TABLE_SLOTS ? db_blocks+slot : NULL;
    if (db_current) db_current->used = 0;
    if (V.bindless && db_current) table_reset(slot);
}
void vk_descriptor_report(void) {
    if (V.db || V.bindless)
        VKLOG("descriptor buffer draws %.0f fallback %.0f bytes %.0f indexed draws %.0f table hits %.0f reused arrays %.0f",
            (double)atomic_exchange(&desc_stats.draws, 0), (double)atomic_exchange(&desc_stats.fallback, 0),
            (double)atomic_exchange(&desc_stats.bytes, 0), (double)atomic_exchange(&desc_stats.indexed, 0),
            (double)atomic_exchange(&desc_stats.hits, 0), (double)atomic_exchange(&desc_stats.arrays, 0));
}
static int db_supported(const vkshader_t *s) {
    if (!s || s->nbind < 0 || s->nbind > 96) return 0;
    for (int i = 0; i < s->nbind; i++) {
        unsigned d = s->b[i].desc;
        if (d != RD_UBO && d != RD_SAMPLED && d != RD_IMAGE && d != RD_SAMPLER) return 0;
    }
    return 1;
}
static int db_ready(void) {
    db_arena *a = db_current;
    if (!a || a->failed || a->used >= VK_DB_BYTES) return 0;
    if (!a->data) {
        VkBufferCreateInfo bi = {VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, NULL, 0, VK_DB_BYTES,
            VK_BUFFER_USAGE_SAMPLER_DESCRIPTOR_BUFFER_BIT_EXT | VK_BUFFER_USAGE_RESOURCE_DESCRIPTOR_BUFFER_BIT_EXT, VK_SHARING_MODE_EXCLUSIVE};
        a->data = vk_db_host(bi, &a->buffer, &a->mem, &a->base);
        if (!a->data) { a->failed = 1; return 0; }
    }
    return 1;
}
// Collect the existing reflection's descriptor writes once. Preserve their
// inputs until the pipeline and both stages have succeeded, so even a late
// failure can use the original sets without repeating guest memory accesses.
typedef struct {
    VkWriteDescriptorSet wr[96];
    VkDescriptorImageInfo images[384];
    VkDescriptorBufferInfo buffers[96];
    VkDeviceAddress address[96];
    unsigned n;
    int valid;
} db_stage;
static db_stage db_stages[2];
static int db_trial;

static VkDescriptorType db_type(VkDescriptorType t) {
    return t == VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC ? VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER : t;
}
static size_t db_stride(VkDescriptorType t) {
    const VkPhysicalDeviceDescriptorBufferPropertiesEXT *p = &V.db_props;
    switch (db_type(t)) {
    case VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER: return p->combinedImageSamplerDescriptorSize;
    case VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE: return p->sampledImageDescriptorSize;
    case VK_DESCRIPTOR_TYPE_SAMPLER: return p->samplerDescriptorSize;
    case VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER: return V.db_robust ? p->robustUniformBufferDescriptorSize : p->uniformBufferDescriptorSize;
    default: return 0;
    }
}
static int db_offer(int st, const vkshader_t *s, const VkWriteDescriptorSet *wr, unsigned n, const uint32_t *dofs) {
    db_stage *out = db_stages+st;
    out->valid = 0;
    if (n != (unsigned)s->nbind || n > 96) return 0;
    unsigned images = 0;
    for (unsigned i = 0; i < n; i++) {
        VkWriteDescriptorSet w = wr[i];
        if (!db_stride(w.descriptorType) || w.dstBinding != s->b[i].binding ||
            w.descriptorCount != (s->b[i].count ? s->b[i].count : 32) || w.dstArrayElement) return 0;
        if (w.pBufferInfo) {
            if (w.descriptorCount != 1 || db_type(w.descriptorType) != VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER) return 0;
            VkDeviceSize off = w.pBufferInfo->offset;
            if (w.descriptorType == VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC) {
                int index = 0;
                for (unsigned j = 0; j < n; j++) index += s->dyn[j] && s->b[j].binding < w.dstBinding;
                if (index >= s->ndyn || off > UINT64_MAX-dofs[index]) return 0;
                off += dofs[index];
            }
            out->address[i] = vk_db_addr(w.pBufferInfo->buffer, off, w.pBufferInfo->range);
            if (!out->address[i]) return 0;
            out->buffers[i] = *w.pBufferInfo; w.pBufferInfo = out->buffers+i;
        } else {
            if (!w.pImageInfo || w.descriptorCount > 384-images) return 0;
            for (unsigned j = 0; j < w.descriptorCount; j++) {
                const VkDescriptorImageInfo *im = w.pImageInfo+j;
                if ((w.descriptorType != VK_DESCRIPTOR_TYPE_SAMPLER && !im->imageView) ||
                    (w.descriptorType != VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE && !im->sampler)) return 0;
            }
            memcpy(out->images+images, w.pImageInfo, w.descriptorCount*sizeof *out->images);
            w.pImageInfo = out->images+images;
            images += w.descriptorCount;
        }
        out->wr[i] = w;
    }
    // shader_layout shares layouts across reflection orders.
    for (unsigned i = 1; i < n; i++) {
        VkWriteDescriptorSet w = out->wr[i];
        VkDeviceAddress addr = out->address[i];
        unsigned j = i;
        while (j && out->wr[j-1].dstBinding > w.dstBinding) {
            out->wr[j] = out->wr[j-1]; out->address[j] = out->address[j-1]; j--;
        }
        out->wr[j] = w; out->address[j] = addr;
    }
    out->n = n; out->valid = 1;
    return 1;
}
typedef struct {
    VkDescriptorSetLayout dsl;
    VkDeviceSize size, offsets[96];
} db_layout;
typedef struct { VkPipelineLayout pl; db_layout stage[2]; } db_program;
static int db_make_layout(db_layout *dst, unsigned st, const db_stage *src) {
    VkDescriptorSetLayoutBinding b[96];
    for (unsigned i = 0; i < src->n; i++) {
        const VkWriteDescriptorSet *w = src->wr+i;
        b[i] = (VkDescriptorSetLayoutBinding){w->dstBinding, db_type(w->descriptorType), w->descriptorCount,
            st ? VK_SHADER_STAGE_FRAGMENT_BIT : VK_SHADER_STAGE_VERTEX_BIT, NULL};
    }
    VkDescriptorSetLayoutCreateInfo li = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, NULL,
        VK_DESCRIPTOR_SET_LAYOUT_CREATE_DESCRIPTOR_BUFFER_BIT_EXT, src->n, b};
    VkDescriptorSetLayout dsl;
    if (vkCreateDescriptorSetLayout(V.dev, &li, NULL, &dsl)) return 0;
    dst->dsl = dsl;
    vk_db.size(V.dev, dst->dsl, &dst->size);
    if (dst->size > VK_DB_BYTES) return 0;
    for (unsigned i = 0; i < src->n; i++) {
        vk_db.offset(V.dev, dst->dsl, b[i].binding, dst->offsets+i);
        if (dst->offsets[i] > dst->size || b[i].descriptorCount > (dst->size-dst->offsets[i])/db_stride(b[i].descriptorType)) return 0;
    }
    return 1;
}
static db_program *db_layout_for(VkPipelineLayout layout, unsigned n) {
    static nvn_hmap cache = {.klen = sizeof layout};
    db_program *p = nvn_hm_get(&cache, &layout);
    if (!p) {
        p = calloc(1, sizeof *p);
        if (!p) return NULL;
        VkDescriptorSetLayout sets[2];
        for (unsigned st = 0; st < n; st++) {
            if (!db_make_layout(p->stage+st, st, db_stages+st)) goto failed;
            sets[st] = p->stage[st].dsl;
        }
        VkPipelineLayoutCreateInfo li = {VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, NULL, 0, n, sets};
        if (vkCreatePipelineLayout(V.dev, &li, NULL, &p->pl)) goto failed;
        nvn_hm_put(&cache, &layout, p);
    }
    return p->pl ? p : NULL;
failed:
    for (unsigned i = 0; i < n; i++) if (p->stage[i].dsl) vkDestroyDescriptorSetLayout(V.dev, p->stage[i].dsl, NULL);
    p->pl = NULL;
    nvn_hm_put(&cache, &layout, p);
    return NULL;
}
static void db_encode(uint8_t *dst, const db_layout *l, const db_stage *s) {
    for (unsigned i = 0; i < s->n; i++) {
        const VkWriteDescriptorSet *w = s->wr+i;
        VkDescriptorGetInfoEXT g = {VK_STRUCTURE_TYPE_DESCRIPTOR_GET_INFO_EXT, NULL, db_type(w->descriptorType)};
        size_t stride = db_stride(g.type);
        for (unsigned j = 0; j < w->descriptorCount; j++) {
            VkDescriptorAddressInfoEXT addr;
            switch (g.type) {
            case VK_DESCRIPTOR_TYPE_SAMPLER: g.data.pSampler = &w->pImageInfo[j].sampler; break;
            case VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER: g.data.pCombinedImageSampler = w->pImageInfo+j; break;
            case VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE: g.data.pSampledImage = w->pImageInfo+j; break;
            default:
                addr = (VkDescriptorAddressInfoEXT){VK_STRUCTURE_TYPE_DESCRIPTOR_ADDRESS_INFO_EXT, NULL, s->address[i],
                    w->pBufferInfo->range, VK_FORMAT_UNDEFINED};
                g.data.pUniformBuffer = &addr;
            }
            vk_db.get(V.dev, &g, stride, dst+l->offsets[i]+j*stride);
        }
    }
}
static int db_draw(const pkey *k, unsigned n, VkPipelineLayout layout, VkPipeline *pipeline,
                   VkPipelineLayout *out, VkDeviceSize offsets[2]) {
    for (unsigned i = 0; i < n; i++) if (!db_stages[i].valid) return 0;
    db_program *p = db_layout_for(layout, n);
    if (!p) return 0;
    VkDeviceSize at = db_current->used, align = V.db_props.descriptorBufferOffsetAlignment;
    for (unsigned i = 0; i < n; i++) {
        offsets[i] = at;
        at += (p->stage[i].size+align-1)&~(align-1);
        if (at > VK_DB_BYTES || offsets[i] >= VK_DB_BYTES) return 0;
    }
    static nvn_hmap variants = {.klen = sizeof(VkPipeline)};
    VkPipeline alt = nvn_hm_get(&variants, pipeline);
    if (!alt) {
        vkshader_t *stages[3] = {S.sh[0], n > 1 ? S.sh[1] : NULL, NULL};
        db_build = 1;
        alt = build_pipeline(k, p->pl, stages);
        db_build = 0;
        if (!alt) alt = (VkPipeline)1;
        nvn_hm_put(&variants, pipeline, alt);
    }
    if (alt == (VkPipeline)1) return 0;
    for (unsigned i = 0; i < n; i++) db_encode(db_current->data+offsets[i], p->stage+i, db_stages+i);
    desc_stats.draws++; desc_stats.bytes += at-db_current->used;
    db_current->used = at;
    *pipeline = alt; *out = p->pl;
    return 1;
}
static void db_fallback(VkDescriptorSet *sets, VkDescriptorSetLayout *dsl, unsigned n) {
    desc_stats.fallback++;
    for (unsigned i = 0; i < n; i++) if (!sets[i] && db_stages[i].valid) {
        db_stage *s = db_stages+i;
        sets[i] = vk_alloc_set(dsl[i]);
        for (unsigned j = 0; j < s->n; j++) s->wr[j].dstSet = sets[i];
        vkUpdateDescriptorSets(V.dev, s->n, s->wr, 0, NULL);
    }
}
