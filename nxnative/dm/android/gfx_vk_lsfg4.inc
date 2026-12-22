// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: Copyright 2025-2026 Eugenio Segala and contributors
// LSFG 4.0 graph, adapted from MAKO (118f9a7) via LSFG4-Android (96e093c4).
// Adapted from BananaNative ef75d81e on 2026-12-22 for the Android host's
// cropped, upright SDR input, 50% flow and one immutable midpoint per pair.

enum {
    L4_LEVELS = 10, L4_REFINE = 3, L4_MOTION = 13, L4_EXTRA = 6,
    L4_SETS = 2 * (2 + 6 * L4_LEVELS + 5 + 2 * (L4_MOTION * L4_LEVELS + L4_EXTRA * L4_REFINE) + 2)
};

// DXBC registers after compaction: b0 (401 and 404), sampler mask (s0 border,
// s1 edge), sampled images, storage images. Consecutive rows start at ID 401.
typedef struct { uint8_t samplers, reads, writes; } l4_spec;
static const l4_spec l4_specs[] = {
    {2,1,8}, {2,1,3}, {3,4,2}, {3,13,1},    // 401..404
    {3,9,3}, {1,3,4}, {1,4,4}, {1,4,4}, {1,4,4}, {3,5,1},  // 405..410
    {3,9,4}, {1,4,4}, {1,4,4}, {1,4,4}, {3,5,1},           // 411..415
    {1,1,2}, {1,2,2}, {1,4,2}, {1,2,4}, {1,6,4}, {1,4,4},  // 416..421
    {3,10,2}, {1,2,2}, {1,2,2}, {1,2,2}, {3,4,2},          // 422..426
    {1,4,2}, {1,3,2}, {1,2,2}, {1,2,2}, {1,2,2}, {2,4,4}   // 427..432
};
_Static_assert(sizeof l4_specs / sizeof *l4_specs == LSFG4_COUNT, "LSFG 4 layouts");

uint32_t *lsfg4_compile(lsfg_shader input, uint64_t expected, size_t *size);

static lsfg_layout l4_layout(int id) {
    l4_spec s = l4_specs[id - LSFG4_FIRST];
    return (lsfg_layout){id == 401 || id == 404, s.samplers == 3 ? 2 : 1, s.reads, s.writes};
}

static VkResult create_programs4(const lsfg_shader *shaders) {
    for (int i = 0; i < LSFG4_COUNT; ++i) {
        lsfg_layout layout = l4_layout(LSFG4_FIRST + i);
        size_t size = 0;
        uint32_t *words = lsfg4_compile(shaders[i], binding_mask(layout), &size);
        if (!words) {
            VKLOG("[RED] LSFG 4.0: DXBC translation failed for resource %d", LSFG4_FIRST + i);
            return VK_ERROR_INVALID_SHADER_NV;
        }
        VkResult result = create_pass(&programs.passes[i], layout, (lsfg_shader){words, size});
        free(words);
        if (result) return result;
    }
    return VK_SUCCESS;
}

typedef struct {
    lsfg_job copy, deep, features[6][L4_LEVELS], ui[5];
    lsfg_job motion[L4_LEVELS][L4_MOTION + L4_EXTRA][2];
    lsfg_job occlusion, synth;
} l4_plan;

static struct {
    int levels;
    l4_plan plan[2];
    frame_image *zero, *history, *mask;
} fg4;

// Temporary during construction. The images themselves belong to fg.images.
typedef struct {
    frame_image *copy[2], *pyramid[L4_LEVELS], *global[2][2], *feature[2][L4_LEVELS][4];
    frame_image *scratch[2][L4_LEVELS + 2][8];
    frame_image *motion[2][L4_LEVELS + 1], *refined[2][L4_LEVELS + 1], *blend[2][L4_LEVELS + 1][2];
    frame_image *tail[2], *sink[2][2];
    VkExtent2D e[L4_LEVELS + 3];
} l4_images;

static VkExtent2D l4_grid(VkExtent2D e, int x, int y) {
    return (VkExtent2D){(e.width + x - 1) / x, (e.height + y - 1) / y};
}

static lsfg_job l4_bind(lsfg_graph *c, int id, VkExtent2D grid, frame_image **in, size_t nr, frame_image **out, size_t nw) {
    lsfg_job job = {0};
    if (c->error) return job;
    lsfg_layout layout = l4_layout(id);
    if (nr != layout.sampled || nw != layout.storage) {
        c->error = VK_ERROR_INITIALIZATION_FAILED;
        return job;
    }
    const unsigned edge[] = {EDGE};
    const unsigned *samp = l4_specs[id - LSFG4_FIRST].samplers == 2 ? edge : black_edge;
    c->error = bind_job(&job, &programs.passes[id - LSFG4_FIRST], layout, grid, BASE, samp, in, out);
    return job;
}

#define L4_IMAGES(...) ((frame_image *[]){__VA_ARGS__})
#define L4_PAIR(a) (a)[0], (a)[1]
#define L4_FOUR(a) L4_PAIR(a), (a)[2], (a)[3]
#define L4_BIND(id, grid, in, out) l4_bind(c, id, grid, in, sizeof(in) / sizeof(frame_image *), out, sizeof(out) / sizeof(frame_image *))

static void l4_plan_make(lsfg_graph *c, l4_images *a, int p) {
    l4_plan *plan = &fg4.plan[p];
    int q = 1 - p;
    frame_image **pyr = a->pyramid;
    plan->copy = L4_BIND(401, l4_grid(fg.size, 64, 64), L4_IMAGES(fg.input[p]),
                         L4_IMAGES(a->copy[p], L4_FOUR(pyr), pyr[4], pyr[5], pyr[6]));
    if (fg4.levels > 7)
        plan->deep = L4_BIND(402, l4_grid(c->flow, 512, 512), L4_IMAGES(pyr[6]), L4_IMAGES(pyr[7], pyr[8], pyr[9]));

    for (int l = 0; l < fg4.levels; l++) {
        // Backward motion starts only after all feature levels have finished.
        frame_image **hi = a->scratch[0][l], **lo = a->scratch[1][l + 1];
        frame_image **edges = l ? hi + 4 : a->global[p];
        VkExtent2D h = l4_grid(a->e[l + 1], 8, 8), b = l4_grid(a->e[l + 2], 8, 8);
        plan->features[0][l] = L4_BIND(416, h, L4_IMAGES(pyr[l]), L4_IMAGES(L4_PAIR(hi)));
        plan->features[1][l] = L4_BIND(417, h, L4_IMAGES(L4_PAIR(hi)), L4_IMAGES(L4_PAIR(hi + 2)));
        plan->features[2][l] = L4_BIND(418, h, L4_IMAGES(L4_FOUR(hi)), L4_IMAGES(L4_PAIR(edges)));
        plan->features[3][l] = L4_BIND(419, b, L4_IMAGES(L4_PAIR(edges)), L4_IMAGES(L4_FOUR(lo)));
        plan->features[4][l] = L4_BIND(420, b, L4_IMAGES(L4_PAIR(edges), L4_FOUR(lo)), L4_IMAGES(L4_FOUR(lo + 4)));
        plan->features[5][l] = L4_BIND(421, b, L4_IMAGES(L4_FOUR(lo + 4)), L4_IMAGES(L4_FOUR(a->feature[p][l])));
    }

    frame_image **x = a->scratch[0][0], **y = a->scratch[0][1];
    VkExtent2D half = l4_grid(a->e[1], 8, 8), quarter = l4_grid(a->e[2], 8, 8);
    plan->ui[0] = L4_BIND(427, half, L4_IMAGES(L4_PAIR(a->global[q]), L4_PAIR(a->global[p])), L4_IMAGES(L4_PAIR(x)));
    plan->ui[1] = L4_BIND(428, quarter, L4_IMAGES(L4_PAIR(x), fg4.history), L4_IMAGES(L4_PAIR(y + 2)));
    plan->ui[2] = L4_BIND(429, quarter, L4_IMAGES(L4_PAIR(y + 2)), L4_IMAGES(L4_PAIR(y)));
    plan->ui[3] = L4_BIND(430, quarter, L4_IMAGES(L4_PAIR(y)), L4_IMAGES(L4_PAIR(y + 2)));
    plan->ui[4] = L4_BIND(431, half, L4_IMAGES(L4_PAIR(y + 2)), L4_IMAGES(fg4.mask, fg4.history));

    for (int l = fg4.levels - 1; l >= 0; l--) for (int d = 0; d < 2; d++) {
        frame_image **prev = a->feature[q ^ d][l], **cur = a->feature[p ^ d][l];
        frame_image **up = a->scratch[d][l + 1], **down = a->scratch[d][l + 2];
        frame_image **motion = a->motion[d], **refined = a->refined[d];
        VkExtent2D u = l4_grid(a->e[l + 2], 8, 4), v = l4_grid(a->e[l + 3], 8, 4);
        int k = 0;
#define L4_STEP(id, grid, in, out) plan->motion[l][k++][d] = L4_BIND(id, grid, in, out)
        L4_STEP(405, u, L4_IMAGES(L4_FOUR(prev), L4_FOUR(cur), motion[l + 1]), L4_IMAGES(L4_PAIR(up), up[2]));
        L4_STEP(406, v, L4_IMAGES(L4_PAIR(up), up[2]), L4_IMAGES(L4_FOUR(down)));
        L4_STEP(407, v, L4_IMAGES(L4_FOUR(down)), L4_IMAGES(L4_FOUR(down + 4)));
        L4_STEP(408, v, L4_IMAGES(L4_FOUR(down + 4)), L4_IMAGES(L4_FOUR(down)));
        L4_STEP(409, v, L4_IMAGES(L4_FOUR(down)), L4_IMAGES(L4_FOUR(down + 4)));
        L4_STEP(432, u, L4_IMAGES(L4_FOUR(down + 4)), L4_IMAGES(L4_FOUR(up)));
        L4_STEP(410, u, L4_IMAGES(L4_FOUR(up), motion[l + 1]), L4_IMAGES(motion[l]));
        if (l < L4_REFINE) {
            L4_STEP(411, u, L4_IMAGES(L4_FOUR(prev), L4_FOUR(cur), refined[l + 1]), L4_IMAGES(L4_FOUR(up)));
            L4_STEP(412, v, L4_IMAGES(L4_FOUR(up)), L4_IMAGES(L4_FOUR(down)));
            L4_STEP(413, v, L4_IMAGES(L4_FOUR(down)), L4_IMAGES(L4_FOUR(down + 4)));
            L4_STEP(414, v, L4_IMAGES(L4_FOUR(down + 4)), L4_IMAGES(L4_FOUR(down)));
            L4_STEP(432, u, L4_IMAGES(L4_FOUR(down)), L4_IMAGES(L4_FOUR(up)));
            L4_STEP(415, u, L4_IMAGES(L4_FOUR(up), refined[l + 1]), L4_IMAGES(refined[l]));
        }
        L4_STEP(422, u, L4_IMAGES(L4_FOUR(prev), L4_FOUR(cur), motion[l], refined[l]), L4_IMAGES(L4_PAIR(up)));
        L4_STEP(423, v, L4_IMAGES(L4_PAIR(up)), L4_IMAGES(L4_PAIR(down)));
        L4_STEP(424, v, L4_IMAGES(L4_PAIR(down)), L4_IMAGES(L4_PAIR(down + 2)));
        L4_STEP(425, v, L4_IMAGES(L4_PAIR(down + 2)), L4_IMAGES(L4_PAIR(down)));
        L4_STEP(432, u, L4_IMAGES(L4_PAIR(down), fg4.zero, fg4.zero), L4_IMAGES(L4_PAIR(up), L4_PAIR(a->sink[d])));
        L4_STEP(426, u, L4_IMAGES(L4_PAIR(up), L4_PAIR(a->blend[d][l + 1])), L4_IMAGES(L4_PAIR(a->blend[d][l])));
#undef L4_STEP
    }
    plan->occlusion = L4_BIND(403, l4_grid(fg.size, 64, 64),
        L4_IMAGES(a->refined[0][0], a->refined[1][0], a->blend[0][0][1], a->blend[1][0][1]), L4_IMAGES(L4_PAIR(a->tail)));
    plan->synth = L4_BIND(404, l4_grid(fg.size, 16, 16),
        L4_IMAGES(a->copy[q], a->copy[p], a->motion[0][0], a->motion[1][0], a->refined[0][0], a->refined[1][0],
                  a->blend[0][0][0], a->blend[1][0][0], a->blend[0][0][1], a->blend[1][0][1], L4_PAIR(a->tail), fg4.mask),
        L4_IMAGES(fg.output));
}
#undef L4_BIND
#undef L4_FOUR
#undef L4_PAIR
#undef L4_IMAGES

static frame_image *l4_image(lsfg_graph *c, VkExtent2D size, VkFormat format) {
    return graph_image(c, size, format, work_usage);
}

static VkResult create_graph4(lsfg_graph *c) {
    // Two plans, one for each input parity. Only 401 and 404 use the constant block.
    const VkDescriptorPoolSize sizes[] = {
        {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 4}, {VK_DESCRIPTOR_TYPE_SAMPLER, 2 * L4_SETS},
        {VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, 13 * L4_SETS}, {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 8 * L4_SETS},
    };
    VkDescriptorPoolCreateInfo pool = {
        .sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, .maxSets = L4_SETS,
        .poolSizeCount = sizeof sizes / sizeof sizes[0], .pPoolSizes = sizes,
    };
    VkResult result = vkCreateDescriptorPool(V.dev, &pool, NULL, &fg.pool);
    if (result) return result;
    memset(&fg4, 0, sizeof fg4);
    l4_images a = {0};
    a.e[0] = c->flow;
    for (int l = 1; l <= L4_LEVELS + 2; l++) a.e[l] = div_up(a.e[l - 1], 2);
    int n = L4_LEVELS;
    while (n > 1 && (a.e[n + 1].width < 2 || a.e[n + 1].height < 2)) n--;
    fg4.levels = n;
    // Even a short pyramid needs distinct stores for all outputs of 401/402.
    for (int l = 0; l < (n > 7 ? 10 : 7); l++) a.pyramid[l] = l4_image(c, a.e[l], work_format);
    fg4.zero = graph_image(c, a.e[2], work_format, work_usage | VK_IMAGE_USAGE_TRANSFER_DST_BIT);
    fg4.mask = l4_image(c, a.e[1], VK_FORMAT_R8_UNORM);
    fg4.history = graph_image(c, a.e[1], VK_FORMAT_R16_SFLOAT, work_usage | VK_IMAGE_USAGE_TRANSFER_DST_BIT);
    for (int d = 0; d < 2; d++) {
        a.copy[d] = l4_image(c, fg.size, work_format);
        a.tail[d] = l4_image(c, a.e[2], VK_FORMAT_R16_SFLOAT);
        for (int i = 0; i < 2; i++) {
            a.global[d][i] = l4_image(c, a.e[1], work_format);
            a.sink[d][i] = l4_image(c, a.e[2], work_format);
        }
        for (int l = d; l < n + 2; l++)
            for (int k = 0; k < (l ? 8 : 4); k++) a.scratch[d][l][k] = l4_image(c, a.e[l + 1], work_format);
        // At the coarsest level there is no previous estimate. The blend
        // stages also sample zero outside the three refined levels.
        a.motion[d][n] = a.blend[d][n][0] = a.blend[d][n][1] = a.refined[d][n] = fg4.zero;
        for (int l = 0; l < n; l++) {
            VkExtent2D e = a.e[l + 2];
            for (int k = 0; k < 4; k++) a.feature[d][l][k] = l4_image(c, e, work_format);
            a.motion[d][l] = l4_image(c, e, VK_FORMAT_R16G16_SFLOAT);
            a.refined[d][l] = l < L4_REFINE ? l4_image(c, e, VK_FORMAT_R16G16_SFLOAT) : fg4.zero;
            for (int k = 0; k < 2; k++) a.blend[d][l][k] = l4_image(c, e, VK_FORMAT_R16_SFLOAT);
        }
    }
    for (int p = 0; p < 2 && !c->error; ++p) l4_plan_make(c, &a, p);
    return c->error;
}

static void l4_barrier(VkCommandBuffer cb, int transfer) {
    VkMemoryBarrier b = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT | (transfer ? VK_ACCESS_TRANSFER_WRITE_BIT : 0),
        .dstAccessMask = VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT,
    };
    vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT | (transfer ? VK_PIPELINE_STAGE_TRANSFER_BIT : 0),
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, 0, 1, &b, 0, NULL, 0, NULL);
}

static void record4(VkCommandBuffer cb, int interpolate) {
    const l4_plan *p = &fg4.plan[fg.slot % 2];
    if (!fg.history) {
        const VkClearColorValue zero = {0};
        if (!fg.initialized) vkCmdClearColorImage(cb, fg4.zero->image, VK_IMAGE_LAYOUT_GENERAL, &zero, 1, &color_range);
        vkCmdClearColorImage(cb, fg4.history->image, VK_IMAGE_LAYOUT_GENERAL, &zero, 1, &color_range);
    }
    l4_barrier(cb, 1);
    dispatch_job(cb, &p->copy);
    if (fg4.levels > 7) { l4_barrier(cb, 0); dispatch_job(cb, &p->deep); }
    for (int k = 0; k < 6; k++) {
        l4_barrier(cb, 0);
        for (int l = 0; l < fg4.levels; l++) dispatch_job(cb, &p->features[k][l]);
    }
    if (!interpolate) return;
    for (int k = 0; k < 5; k++) { l4_barrier(cb, 0); dispatch_job(cb, &p->ui[k]); }
    // Independent directions within a step. Finish all reads of coarser
    // estimates before their scratch images are reused by the next level.
    for (int l = fg4.levels - 1; l >= 0; l--) {
        int steps = L4_MOTION + (l < L4_REFINE ? L4_EXTRA : 0);
        for (int k = 0; k < steps; k++) {
            l4_barrier(cb, 0);
            dispatch_job(cb, &p->motion[l][k][0]);
            dispatch_job(cb, &p->motion[l][k][1]);
        }
    }
    l4_barrier(cb, 0);
    dispatch_job(cb, &p->occlusion);
    l4_barrier(cb, 0);
    dispatch_job(cb, &p->synth);
}
