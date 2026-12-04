// Optional workload policy around the shared frame-step controller.
#pragma once
#include "nvn_fstep.h"
#ifdef DM_RENDER_ADAPTER
typedef struct {
    uint64_t present, pacing_ns, queue_ns;
    double shown, cost, replay, gpu, cpu, vsync_ns;
    unsigned gpu_age;
    int link, minimum, maximum, fixed, slowed, cap, previous_hold;
    int scene_entry; // output; shared statistics keep their original ownership
} nvn_frame_sample;
int dm_render_frame_step(nvn_fstep *step, nvn_fgpu *gpu, nvn_frame_sample *sample);
void dm_render_present_sample(double interval_ms, double expected_ms);
void dm_render_present_report(void);
#endif
