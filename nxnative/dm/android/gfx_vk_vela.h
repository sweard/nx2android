// The optional X9U bridge uses the active driver's dispatch table and submits on the present queue.
#pragma once
#include "gfx_vk.h"
#include "framegen.h"

int vk_vela_packaged(void);
void vk_vela_configure(PFN_vkGetInstanceProcAddr get_instance, int modes);
int vk_vela_modes(void);
void vk_vela_power(int on);
void vk_vela_forget(void);
int vk_vela_accepts(const vkimg_t *source, VkFormat format);
int vk_vela_has_history(uint64_t ticket, VkFormat fmt, const VkOffset3D crop[2]);
// A still pair updates history and presents the original without a midpoint.
enum { VK_VELA_IDLE = 2 };
int vk_vela_frame(int backend, vkimg_t *source, VkFormat window_format, const VkOffset3D crop[2], uint64_t ticket,
                  int interpolate, VkImage *midpoint, VkImageView *view);
