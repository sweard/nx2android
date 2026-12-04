// Replay-thread snapshot: copied values, borrowed image pointers valid only until
// the current submission finishes. Adapters must not change replay private state.
#pragma once
#include "gfx_vk.h"
#ifdef DM_RENDER_ADAPTER
typedef struct {
    uint64_t frame, depth_serial, color_serial[8], fragment, vertex_address;
    uint32_t width, height, target_width, target_height;
    int colors, pass_open, has_depth, depth_test, depth_write, lower_left, flip_y;
    VkFormat depth_format;
    struct { vkimg_t *image; VkFormat format; int bound; } attachment[9];
    p_bind_buf camera, bones, placement;
    float viewport[4], near_depth, far_depth;
} vk_draw_snapshot;
void vk_adapter_snapshot(vk_draw_snapshot *out);
vkimg_t *vk_adapter_color_target(void); // ends the current pass before resolving color slot 0
int dm_render_configure(void); // once per submission; whether draw callbacks are needed
void dm_render_before_draw(void);
void dm_render_draw(uint64_t vertex, uint64_t fragment);
void dm_render_end_pass(void);
void dm_render_extensions(const VkExtensionProperties *available, unsigned count,
                          const char **enabled, unsigned *enabled_count, unsigned capacity);
// Returned feature chain must remain alive through vkCreateDevice. Missing
// capabilities leave next unchanged and disable the adapter's rendering work.
void *dm_render_features(void *next, int device_address);
#endif
PFN_vkGetInstanceProcAddr vk_instance_proc_addr(void);
VkCommandBuffer vk_flush_to_fence(VkFence fence);
VkResult vk_wait_queue_idle(void);
int vk_cmd_parts_left(void);
void vk_ubd_read(uint64_t address, uint64_t size, uint8_t *destination);
