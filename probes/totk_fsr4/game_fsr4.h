#pragma once
#include <vulkan/vulkan.h>

typedef struct {
    VkImage image;
    VkImageView view;
    uint32_t width, height;
    VkFormat format;
} FsrImage;

typedef struct {
    FsrImage color, depth, object_ids, destination;
    uint32_t width, height, reset, mode, fast;
    uint64_t frame;
    float viewport[6];
    float previous_from_clip[16];
    float link_previous_from_clip[16];
    float jitter[2];
    uint32_t link_valid;
} FsrScene;

typedef struct {
    uint64_t output_frame;
    uint32_t async_queued, delayed_output;
    double htp_ms, gpu_fence_ms, tail_wait_ms;
} FsrStats;

// Submit up to this point and begin the next command buffer. The caller owns the fence.
typedef VkCommandBuffer (*FsrFlush)(VkFence);
typedef VkResult (*FsrWaitQueue)(void);
typedef int (*FsrRun)(VkInstance, VkPhysicalDevice, VkDevice, uint32_t,
                      PFN_vkGetInstanceProcAddr, PFN_vkGetDeviceProcAddr,
                      const char *, const FsrScene *, VkCommandBuffer *, FsrFlush, FsrWaitQueue, FsrStats *);
