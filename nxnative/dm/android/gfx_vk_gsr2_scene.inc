// Digimon Story Time Stranger 1.2.2. Collect camera and depth from the same guest present.
static struct {
    uint64_t frame, depth_serial, previous_frame;
    int matrix_ok, fog_ok;
    float inverse[16], position[4], right[4], front[4], jitter[2];
    float previous_inverse[16], previous_position[3], previous_front[3];
} camera;

// Digimon's decal pass knows the inverse VP and raw depth. Its depth-linearization
// pass is the last point where that depth can be copied before later effects.
static void scene_observe_draw(void) {
    if (!S.sh[1]) return;
    uint64_t key = S.sh[1]->key;
    if (key != DM_SGSR2_DECAL && key != DM_SGSR2_DEPTH && key != DM_SGSR2_FOG)
        return;
    gsr2_begin_frame();
    if (camera.frame != g_tex_frame) {
        camera.frame = g_tex_frame;
        camera.depth_serial = 0;
        camera.matrix_ok = camera.fog_ok = 0;
    }
    if (key == DM_SGSR2_FOG) {
        camera.fog_ok = gsr2_uniform(1, 1, 0x10, camera.position, 4) && gsr2_uniform(1, 1, 0x20, camera.right, 4) &&
                          gsr2_uniform(1, 1, 0x40, camera.front, 4) && gsr2_uniform(1, 1, 0x50, camera.jitter, 2);
        return;
    }
    vk_temporal_texture depth = {0};
    int decal = key == DM_SGSR2_DECAL;
    if (!temporal_handle(S.tex[1][decal ? 1 : 0], &depth) || !gsr2_plain_2d(&depth)) return;
    if (decal) {
        // The following depth-linearization draw uses a half-resolution viewport.
        // Capture the extent of the camera draw that produced the raw scene depth.
        if (S.vp[0][0] != 0 || S.vp[0][1] != 0 || !(S.vp[0][2] >= 1 && S.vp[0][2] <= depth.texture.d.width) ||
            !(S.vp[0][3] >= 1 && S.vp[0][3] <= depth.texture.d.height))
            return;
        gs_scene.w = (uint32_t)S.vp[0][2];
        gs_scene.h = (uint32_t)S.vp[0][3];
        camera.depth_serial = depth.texture.serial;
        camera.matrix_ok = gsr2_uniform(1, 1, 0x50, camera.inverse, 16);
        return;
    }
    if (!camera.matrix_ok || depth.texture.serial != camera.depth_serial || gs_scene.depth) return;
    vk_end_pass();
    vkimg_t *im = vk_tex(&depth.texture);
    gs_scene.depth = vk_gsr2_capture_depth(vk_cmd(), im, gs_scene.w, gs_scene.h);
}

// Cross-check the reconstructed eye and horizontal FOV against the fog shader's
// independent camera block. This rejects a matrix from a different view or pass.
static int scene_camera(vk_gsr2_params *p, float scale[2]) {
    const float *m = camera.inverse;
    if (!camera.matrix_ok || !camera.fog_ok || fabsf(m[14]) < 1e-5f || m[15] <= 0 || camera.jitter[0] != 0 ||
        camera.jitter[1] != 0)
        return 0; // nonzero jitter units are unverified for this title
    float distance = 0, direction = 0;
    for (int i = 0; i < 3; i++) {
        if (fabsf(m[4 * i + 2] / m[14] - camera.position[i]) > 0.1f) return 0;
        float d = camera.position[i] - camera.previous_position[i];
        distance += d * d;
        direction += camera.front[i] * camera.previous_front[i];
    }
    float fov = sqrtf(m[0] * m[0] + m[4] * m[4] + m[8] * m[8]);
    if (fov < 0.1f || fov > 6 || fabsf(fov - camera.right[3]) > 0.02f) return 0;
    p->near_plane = 1.0f / m[15];
    p->tan_half_horizontal_fov = fov;
    p->reset = !camera.previous_frame || g_tex_frame != camera.previous_frame + 1 || distance > 16 || direction < 0.8f;
    const float *previous = p->reset ? m : camera.previous_inverse;
    p->same_camera = !p->reset && !memcmp(previous, m, sizeof camera.inverse);
    return gsr2_uniform(5, 0, 0, scale, 2) && gsr2_reprojection(previous, m, p->clip_to_previous);
}

static void scene_recorded(void) {
    camera.previous_frame = g_tex_frame;
    memcpy(camera.previous_position, camera.position, sizeof camera.previous_position);
    memcpy(camera.previous_front, camera.front, sizeof camera.previous_front);
    memcpy(camera.previous_inverse, camera.inverse, sizeof camera.inverse);
}
