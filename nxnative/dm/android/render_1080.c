#include "hle.h"
#include "render_1080.h"
#include <stdatomic.h>

// Settings can be loaded before Vulkan starts, or after it on checkpoint restore.
// Probe APK assets for the former and use actual device capabilities for the latter.
extern int vk_vela_sr_packaged(void) __attribute__((weak));
static _Atomic int supported = -1, requested;
int dm_render_modes(void) { return supported == 1 ? 3 : 2; }
int dm_render_mode(void) { return dm_opmode() ? 1 : supported == 1 && requested ? 2 : 0; }
int dm_render_1080_requested(void) { return requested && !dm_opmode(); }
void dm_render_1080_select(int enabled) { requested = enabled; }

int dm_render_1080_load(int docked, int saved, int legacy) {
    requested = 0;
    if (!saved && !(legacy && docked == 1)) return docked;
    int ok = supported;
    if (ok < 0) ok = vk_vela_sr_packaged && vk_vela_sr_packaged();
    requested = ok;
    return ok ? 0 : 1;
}

void dm_render_1080_support(int enabled) {
    supported = enabled;
    if (!enabled && atomic_exchange(&requested, 0)) dm_set_opmode(1);
}
