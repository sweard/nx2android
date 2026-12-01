// Local 1.4.3 debug probe. Arm eight consecutive presents with DM_TOTK_CAPTURE.
enum { TOTK_FRAMES = 8, TOTK_CAM_WORDS = 64, TOTK_OBJECTS = 4096, TOTK_POSES = 192, TOTK_POSE_BYTES = 2 * 1024 * 1024 };
typedef struct {
    uint64_t place, bones, vs, vb;
    uint32_t bones_size, hits;
    float transform[12], first_bone[12];
} totk_object;
typedef struct {
    uint32_t width, height, depth_zero, objects;
    uint64_t frame;
    float viewport[6], camera[TOTK_CAM_WORDS];
} totk_header;
typedef struct {
    uint64_t addr, shader, vertex, place;
    uint32_t bank, offset, size, reserved;
} totk_pose;
typedef struct {
    totk_header header;
    totk_object objects[TOTK_OBJECTS];
    uint64_t depth_serial, light_serial, fence;
    uint32_t scene_width, scene_height;
    uint32_t pose_count, pose_bytes;
    totk_pose poses[TOTK_POSES];
    uint8_t pose_data[TOTK_POSE_BYTES];
    VkBuffer buffer;
    VkDeviceMemory memory;
    int camera_priority, end_checks;
    uint32_t end_mask;
} totk_sample;
static totk_sample totk_batch[TOTK_FRAMES];
static int totk_id, totk_last_id;
static uint64_t totk_start;

static totk_sample *totk_current(void) {
    if (!totk_id || g_tex_frame - totk_start >= TOTK_FRAMES) return NULL;
    return &totk_batch[g_tex_frame - totk_start];
}

static void totk_note_pose(totk_sample *s, uint64_t shader, uint32_t bank) {
    const p_bind_buf *ubo = &S.ubo[0][bank - 3u];
    if (ubo->size < 48 || ubo->size > 16384 || !ubo->addr ||
        ubo->size > TOTK_POSE_BYTES - s->pose_bytes || s->pose_count == TOTK_POSES) return;
    for (uint32_t i = 0; i < s->pose_count; i++)
        if (s->poses[i].addr == ubo->addr && s->poses[i].bank == bank) return;
    if (!vk_pool_of(ubo->addr, ubo->size)) return;
    totk_pose *p = &s->poses[s->pose_count++];
    *p = (totk_pose){ubo->addr, shader, S.vbuf[0].address, S.ubo[0][4].addr,
                     bank, s->pose_bytes, ubo->size, 0};
    vk_ubd_read(p->addr, p->size, s->pose_data + p->offset);
    s->pose_bytes += p->size;
}

static void totk_note_geometry(uint64_t shader) {
    totk_sample *s = totk_current();
    vkimg_t *depth = P_att[8].im;
    const p_bind_buf *camera = &S.ubo[0][1];
    if (!s || !depth || S.dfmt != VK_FORMAT_D32_SFLOAT ||
        S.ncol < 4 || S.pass_w < 960 || S.pass_h < 540 ||
        camera->size != 0x940 || !camera->addr || !vk_pool_of(camera->addr, 0x940)) return;
    int priority = shader == 0xa64ac59e405f5703ull ? 2 : 1;
    if (priority > s->camera_priority) {
        if (s->depth_serial && s->depth_serial != S.rt_dep.serial) {
            s->pose_count = s->pose_bytes = s->header.objects = 0;
            memset(s->objects, 0, sizeof s->objects);
        }
        s->camera_priority = priority;
        s->depth_serial = S.rt_dep.serial;
        s->scene_width = S.pass_w;
        s->scene_height = S.pass_h;
        s->header.depth_zero = g_depth_zero;
        vk_ubd_read(camera->addr, sizeof s->header.camera, (uint8_t *)s->header.camera);
        float *vp = s->header.viewport;
        memcpy(vp, S.vp[0], 4 * sizeof(float));
        if (!vp[2] && !vp[3]) { vp[2] = S.pass_w; vp[3] = S.pass_h; }
        if (g_lower_left && !g_flipy) { vp[1] = (float)S.pass_h - vp[1]; vp[3] = -vp[3]; }
        else if (!g_lower_left && g_flipy) { vp[1] += vp[3]; vp[3] = -vp[3]; }
        vp[4] = S.dnear;
        vp[5] = S.dfar;
    }

    if (s->depth_serial == S.rt_dep.serial && P_ca[5].imageView && P_att[5].im &&
        P_att[5].fmt == VK_FORMAT_B10G11R11_UFLOAT_PACK32)
        s->light_serial = S.rt_col[5].serial;

    const p_bind_buf *place = &S.ubo[0][4], *bones = &S.ubo[0][2];
    if (s->depth_serial != S.rt_dep.serial || !S.ds.dw || !S.ds.dt) return;
    totk_note_pose(s, shader, 5);
    totk_note_pose(s, shader, 6);
    if (place->size != 256 || !place->addr || !vk_pool_of(place->addr, 256)) return;
    uint32_t slot = ((place->addr >> 8) ^ (place->addr >> 20)) & (TOTK_OBJECTS - 1);
    for (int probe = 0; probe < 24; probe++, slot = (slot + 1) & (TOTK_OBJECTS - 1)) {
        totk_object *o = &s->objects[slot];
        if (o->place == place->addr) { o->hits++; return; }
        if (o->place) continue;
        o->place = place->addr;
        o->vs = shader;
        o->vb = S.vbuf[0].address;
        o->hits = 1;
        vk_ubd_read(place->addr, sizeof o->transform, (uint8_t *)o->transform);
        if (bones->addr && bones->size >= sizeof o->first_bone &&
            vk_pool_of(bones->addr, sizeof o->first_bone)) {
            o->bones = bones->addr;
            o->bones_size = bones->size;
            vk_ubd_read(bones->addr, sizeof o->first_bone, (uint8_t *)o->first_bone);
        }
        s->header.objects++;
        return;
    }
}

static void totk_free(totk_sample *s) {
    if (s->buffer) vkDestroyBuffer(V.dev, s->buffer, NULL);
    if (s->memory) vkFreeMemory(V.dev, s->memory, NULL);
    s->buffer = VK_NULL_HANDLE;
    s->memory = VK_NULL_HANDLE;
}

static void totk_scene_end(void) {
    totk_sample *s = totk_current();
    vkimg_t *color = P_att[0].im, *depth = P_att[8].im;
    if (!s || !s->camera_priority || !s->light_serial ||
        s->scene_width != S.pass_w || s->scene_height != S.pass_h ||
        s->depth_serial != S.rt_dep.serial || s->light_serial != S.rt_col[0].serial ||
        !P_ca[0].imageView || !P_da.imageView) return;
    for (int i = 1; i < 8; i++) if (P_ca[i].imageView) return;
    s->end_checks++;
    s->end_mask = (s->camera_priority ? 0 : 1) |
                  (color && depth ? 0 : 2) |
                  (s->depth_serial == S.rt_dep.serial ? 0 : 4);
    if (color && depth) {
        s->end_mask |= (depth->fmt == VK_FORMAT_D32_SFLOAT &&
                        color->fmt == VK_FORMAT_B10G11R11_UFLOAT_PACK32 ? 0 : 8) |
                       (color->layout == VK_IMAGE_LAYOUT_GENERAL &&
                        depth->layout == VK_IMAGE_LAYOUT_GENERAL ? 0 : 16) |
                       (color->w >= S.pass_w && depth->w >= S.pass_w &&
                        color->h >= S.pass_h && depth->h >= S.pass_h ? 0 : 32);
    }
    if (s->end_mask) return;

    uint32_t w = S.pass_w, h = S.pass_h;
    VkDeviceSize plane = (VkDeviceSize)w * h * 4;
    if (!s->buffer) {
        VkBufferCreateInfo bi = {VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, NULL, 0,
                             plane * 2, VK_BUFFER_USAGE_TRANSFER_DST_BIT, VK_SHARING_MODE_EXCLUSIVE};
    if (vkCreateBuffer(V.dev, &bi, NULL, &s->buffer) != VK_SUCCESS) { s->end_mask |= 64; return; }
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(V.dev, s->buffer, &req);
    uint32_t type = vk_mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT, 0);
    if (type == UINT32_MAX) type = vk_mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, 0);
    VkMemoryAllocateInfo ai = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, NULL, req.size, type};
    if (type == UINT32_MAX || vkAllocateMemory(V.dev, &ai, NULL, &s->memory) != VK_SUCCESS ||
        vkBindBufferMemory(V.dev, s->buffer, s->memory, 0) != VK_SUCCESS) {
        s->end_mask |= 128;
        totk_free(s);
        return;
    }
        s->header.width = w;
        s->header.height = h;
        s->header.frame = g_tex_frame;
    }
    VkBufferImageCopy z = {0, 0, 0, {VK_IMAGE_ASPECT_DEPTH_BIT, 0, 0, 1}, {0, 0, 0}, {w, h, 1}};
    VkBufferImageCopy c = {plane, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {0, 0, 0}, {w, h, 1}};
    VkCommandBuffer cb = vk_cmd();
    vk_img_barrier_all(cb);
    vkCmdCopyImageToBuffer(cb, depth->img, VK_IMAGE_LAYOUT_GENERAL, s->buffer, 1, &z);
    vkCmdCopyImageToBuffer(cb, color->img, VK_IMAGE_LAYOUT_GENERAL, s->buffer, 1, &c);
    vk_img_barrier_all(cb);
    s->fence = mtl_last_fence() + 1;
}

static int totk_write(totk_sample *s, const char *root) {
    void *data;
    if (!s->buffer || vkMapMemory(V.dev, s->memory, 0, VK_WHOLE_SIZE, 0, &data) != VK_SUCCESS) return 0;
    VkMappedMemoryRange range = {VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE, NULL, s->memory, 0, VK_WHOLE_SIZE};
    int ok = 0;
    if (vkInvalidateMappedMemoryRanges(V.dev, 1, &range) == VK_SUCCESS) {
        char path[800];
        snprintf(path, sizeof path, "%s/totk-%d-%llu.bin", root, totk_id, (unsigned long long)s->header.frame);
        FILE *f = fopen(path, "wb");
        if (f) {
            size_t plane_bytes = (size_t)s->header.width * s->header.height * 8;
            ok = fwrite(&s->header, sizeof s->header, 1, f) == 1;
            for (int i = 0; ok && i < TOTK_OBJECTS; i++) {
                if (s->objects[i].place) ok = fwrite(&s->objects[i], sizeof s->objects[i], 1, f) == 1;
            }
            if (ok) ok = fwrite(data, 1, plane_bytes, f) == plane_bytes;
            if (fclose(f) || !ok) { unlink(path); ok = 0; }
        }
    }
    vkUnmapMemory(V.dev, s->memory);
    if (ok && s->pose_count) {
        char path[800];
        snprintf(path, sizeof path, "%s/totk-%d-%llu.poses", root, totk_id, (unsigned long long)s->header.frame);
        FILE *f = fopen(path, "wb");
        if (f) {
            uint32_t fields[] = {s->pose_count, s->pose_bytes};
            int complete = fwrite(fields, sizeof fields, 1, f) == 1 &&
                fwrite(s->poses, sizeof(totk_pose), s->pose_count, f) == s->pose_count &&
                fwrite(s->pose_data, 1, s->pose_bytes, f) == s->pose_bytes;
            if (fclose(f) || !complete) unlink(path);
        }
    }
    return ok;
}

static void totk_poll(uint64_t done) {
    const char *root = getenv("DM_ROOT");
    if (!root) return;
    if (totk_id) {
        if (g_tex_frame < totk_start + TOTK_FRAMES) return;
        for (int i = 0; i < TOTK_FRAMES; i++) if (totk_batch[i].fence > done) return;
        int written = 0;
        for (int i = 0; i < TOTK_FRAMES; i++) {
            totk_sample *s = &totk_batch[i];
            int ok = totk_write(s, root);
            if (!ok) VKLOG("totk capture miss %llu: camera %d objects %u poses %u color ends %d mask %#x buffer %d",
                           (unsigned long long)(totk_start+i), s->camera_priority, s->header.objects,
                           s->pose_count, s->end_checks, s->end_mask, s->buffer != VK_NULL_HANDLE);
            if (ok && i == 0)
                VKLOG("totk capture pass: %d color/depth pairs, camera %d, poses %u", s->end_checks, s->camera_priority, s->pose_count);
            written += ok;
            totk_free(s);
        }
        VKLOG("totk capture %d: wrote %d/%d at present %llu", totk_id, written, TOTK_FRAMES,
              (unsigned long long)totk_start);
        totk_id = 0;
    }
    const char *request = getenv("DM_TOTK_CAPTURE");
    int next = request ? atoi(request) : 0;
    if (next <= 0 || next == totk_last_id) return;
    totk_id = totk_last_id = next;
    totk_start = g_tex_frame + 1;
    memset(totk_batch, 0, sizeof totk_batch);
}
