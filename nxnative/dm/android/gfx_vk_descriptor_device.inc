// Query an extension separately from the core feature chain. Probe-only
// mode never requests an extension or changes the enabled device features.
vk_db_funcs vk_db;
static int descriptor_probe(const VkPhysicalDeviceVulkan12Features *f, const VkPhysicalDeviceFeatures *core,
                            int v12, int v13, int ext, int indexing_ext, VkPhysicalDeviceDescriptorBufferFeaturesEXT *enable) {
    const char *probe = getenv("DM_VK_DESCRIPTOR_CAPS"), *db = getenv("DM_VK_DESCRIPTOR_BUFFER"), *table = getenv("DM_VK_BINDLESS");
    int want_db = db && atoi(db)>0, want_table = table && atoi(table)>0;
    if (!want_db && !want_table && !(probe && atoi(probe)>0)) return 0;
    VkPhysicalDeviceDescriptorIndexingFeatures ix = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_INDEXING_FEATURES};
    VkPhysicalDeviceDescriptorIndexingProperties limits = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_INDEXING_PROPERTIES};
    VkPhysicalDeviceDescriptorBufferFeaturesEXT caps = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_FEATURES_EXT};
    VkPhysicalDeviceFeatures2 q = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
    VkPhysicalDeviceProperties2 props = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
    if (v12 || indexing_ext) { q.pNext = &ix; props.pNext = &limits; }
    if (ext) {
        caps.pNext = q.pNext; q.pNext = &caps;
        V.db_props.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_BUFFER_PROPERTIES_EXT;
        V.db_props.pNext = props.pNext; props.pNext = &V.db_props;
    }
    vkGetPhysicalDeviceFeatures2(V.pd, &q);
    vkGetPhysicalDeviceProperties2(V.pd, &props);
    V.db_props.pNext = NULL;
    int indexed = (v12 || indexing_ext) && core->shaderSampledImageArrayDynamicIndexing &&
        ix.descriptorBindingPartiallyBound && ix.descriptorBindingSampledImageUpdateAfterBind &&
        ix.descriptorBindingUpdateUnusedWhilePending && limits.maxPerStageDescriptorUpdateAfterBindSamplers >= VK_TABLE_SIZE &&
        limits.maxPerStageDescriptorUpdateAfterBindSampledImages >= VK_TABLE_SIZE &&
        limits.maxPerStageUpdateAfterBindResources >= VK_TABLE_SIZE &&
        limits.maxDescriptorSetUpdateAfterBindSamplers >= VK_TABLE_SIZE &&
        limits.maxDescriptorSetUpdateAfterBindSampledImages >= VK_TABLE_SIZE &&
        limits.maxUpdateAfterBindDescriptorsInAllPools >= VK_TABLE_SIZE*VK_TABLE_SLOTS;
    const VkPhysicalDeviceDescriptorBufferPropertiesEXT *p = &V.db_props;
    // Only the 1.3 path has all prerequisites in core. A single mapped buffer
    // per slot must fit both address spaces even with all eight slots active.
    int ready = v13 && ext && caps.descriptorBuffer && f->bufferDeviceAddress &&
        p->descriptorBufferOffsetAlignment && !(p->descriptorBufferOffsetAlignment & (p->descriptorBufferOffsetAlignment-1)) &&
        p->descriptorBufferOffsetAlignment <= VK_DB_BYTES && p->combinedImageSamplerDescriptorSingleArray &&
        p->maxDescriptorBufferBindings && p->maxResourceDescriptorBufferBindings && p->maxSamplerDescriptorBufferBindings &&
        p->maxResourceDescriptorBufferRange >= VK_DB_BYTES && p->maxSamplerDescriptorBufferRange >= VK_DB_BYTES &&
        p->resourceDescriptorBufferAddressSpaceSize >= VK_TABLE_SLOTS*VK_DB_BYTES &&
        p->samplerDescriptorBufferAddressSpaceSize >= VK_TABLE_SLOTS*VK_DB_BYTES &&
        p->descriptorBufferAddressSpaceSize >= VK_TABLE_SLOTS*VK_DB_BYTES;
    V.bindless = want_table && indexed;
    V.db = want_db && ready;
    enable->descriptorBuffer = V.db;
    VKLOG("descriptor caps indexing %d runtime array %u nonuniform %u buffer feature %u address %u eligible %d alignment %llu",
        indexed, ix.runtimeDescriptorArray, ix.shaderSampledImageArrayNonUniformIndexing, caps.descriptorBuffer,
        f->bufferDeviceAddress, ready, (unsigned long long)p->descriptorBufferOffsetAlignment);
    return 1;
}
static void descriptor_entry_points(void) {
    if (V.db) {
#define DB_LOAD(member, fn) vk_db.member = (PFN_##fn)vkGetDeviceProcAddr(V.dev, #fn)
        DB_LOAD(address, vkGetBufferDeviceAddress);
        DB_LOAD(size, vkGetDescriptorSetLayoutSizeEXT);
        DB_LOAD(offset, vkGetDescriptorSetLayoutBindingOffsetEXT);
        DB_LOAD(get, vkGetDescriptorEXT);
        DB_LOAD(bind, vkCmdBindDescriptorBuffersEXT);
        DB_LOAD(set, vkCmdSetDescriptorBufferOffsetsEXT);
#undef DB_LOAD
        if (!vk_db.address || !vk_db.size || !vk_db.offset || !vk_db.get || !vk_db.bind || !vk_db.set) V.db = 0;
    }
    VKLOG("optional descriptors buffer %d indexed table %d", V.db, V.bindless);
}

// Only register permanent host buffers (scratch blocks, c1 and constants).
// In particular never query the address of an imported or recycled pool.
// Publication is append-only. A collision or a full table just misses.
enum { DB_HOSTS = 8192 };
static struct {
    _Atomic(VkBuffer) buffer;
    VkDeviceAddress address;
    VkDeviceSize bytes;
} db_hosts[DB_HOSTS];
static unsigned db_hash(VkBuffer b) { return (unsigned)(((uintptr_t)b >> 3)*11400714819323198485ull >> 51); }
VkDeviceAddress vk_db_addr(VkBuffer b, VkDeviceSize off, VkDeviceSize len) {
    if (!b || !len) return 0;
    for (unsigned i = 0; i < 16; i++) {
        unsigned k = (db_hash(b)+i)%DB_HOSTS;
        VkBuffer key = atomic_load_explicit(&db_hosts[k].buffer, memory_order_acquire);
        if (!key) break;
        if (key == b && off < db_hosts[k].bytes && len <= db_hosts[k].bytes-off) return db_hosts[k].address+off;
    }
    return 0;
}
void *vk_db_host(VkBufferCreateInfo info, VkBuffer *b, VkDeviceMemory *mem, VkDeviceAddress *address) {
    info.usage |= VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT;
    VkBuffer buf; VkDeviceMemory m = VK_NULL_HANDLE; void *map = NULL;
    if (vkCreateBuffer(V.dev, &info, NULL, &buf)) return NULL;
    VkMemoryRequirements req; vkGetBufferMemoryRequirements(V.dev, buf, &req);
    uint32_t type = vk_mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0);
    VkMemoryAllocateFlagsInfo flags = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO, NULL, VK_MEMORY_ALLOCATE_DEVICE_ADDRESS_BIT, 0};
    VkMemoryAllocateInfo ai = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &flags, req.size, type};
    VkBufferDeviceAddressInfo query = {VK_STRUCTURE_TYPE_BUFFER_DEVICE_ADDRESS_INFO, NULL, buf};
    if (type == UINT32_MAX || vkAllocateMemory(V.dev, &ai, NULL, &m)) { vkDestroyBuffer(V.dev, buf, NULL); return NULL; }
    if (vkBindBufferMemory(V.dev, buf, m, 0) || vkMapMemory(V.dev, m, 0, VK_WHOLE_SIZE, 0, &map)) goto fail;
    VkDeviceAddress base = vk_db.address(V.dev, &query);
    if (!base || (address && base%V.db_props.descriptorBufferOffsetAlignment)) goto unmap;
    if (address) *address = base;
    else {
        static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
        pthread_mutex_lock(&mu);
        for (unsigned i = 0; i < 16; i++) {
            unsigned k = (db_hash(buf)+i)%DB_HOSTS;
            if (atomic_load(&db_hosts[k].buffer)) continue;
            db_hosts[k].address = base; db_hosts[k].bytes = info.size;
            atomic_store_explicit(&db_hosts[k].buffer, buf, memory_order_release);
            break;
        }
        pthread_mutex_unlock(&mu);
    }
    *b = buf; *mem = m; return map;
unmap:
    vkUnmapMemory(V.dev, m);
fail:
    vkDestroyBuffer(V.dev, buf, NULL); vkFreeMemory(V.dev, m, NULL); return NULL;
}
