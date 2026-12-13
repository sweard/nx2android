// Ask Unreal to rasterize the 3D scene at 2560x1440 before post-processing.
// Its docked 1920x1080 window, HUD, touch coordinates and the presenter stay unchanged.
#include "hle.h"
#include "render_1440.h"
#include <stdatomic.h>
#include <sys/uio.h>
#include <unistd.h>

typedef struct { uint32_t wrapper, wrapper_vtable, object_vtable, offset; } cvar_layout;
static const struct { const char *build; cvar_layout fields[3]; } profile = {
#include "../games/render_1440.inc"
};

static _Atomic int available, requested;
int dm_render_modes(void) { return available ? 3 : 2; }
int dm_render_mode(void) { return !dm_opmode() ? 0 : available && requested ? 2 : 1; }
int dm_render_1440_requested(void) { return requested && dm_opmode(); }
void dm_render_1440_select(int enabled) { requested = enabled; }

// Resolve each live registration before using it. A game may replace a variable
// or write new defaults on a mode change. Never restore through a stale pointer.
typedef struct { uintptr_t addr; uint32_t original[2], applied; } override_t;
static override_t saved[3];
static uintptr_t base;
static size_t module_size;

static int read_guest(uintptr_t addr, void *dst, size_t size) {
    struct iovec local = {dst, size}, remote = {(void *)addr, size};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == (ssize_t)size;
}
static uintptr_t resolve(const cvar_layout *field) {
    uintptr_t wrapper[3], vtable;
    if ((size_t)field->wrapper + sizeof wrapper > module_size ||
        !read_guest(base + field->wrapper, wrapper, sizeof wrapper) ||
        wrapper[0] != base + field->wrapper_vtable || !wrapper[1] ||
        wrapper[2] != wrapper[1] + field->offset || (wrapper[2] & 3) ||
        !read_guest(wrapper[1], &vtable, sizeof vtable) || vtable != base + field->object_vtable) return 0;
    return wrapper[2];
}

static int update(override_t *s, uintptr_t addr, uint32_t value, int release) {
    if (!addr) return 0;
    if (s->addr != addr) s->addr = 0;
    if (release && !s->addr) return 1;
    uint32_t now[2], next[2];
    if (!read_guest(addr, now, sizeof now)) return 0;
    for (int i = 0; i < 2; i++) {
        if (!s->addr || now[i] != s->applied) s->original[i] = now[i];
        next[i] = release ? s->original[i] : value;
    }
    if (memcmp(now, next, sizeof now)) {
        dm_guest_write_prepare((void *)addr, sizeof next);
        struct iovec local = {next, sizeof next}, remote = {(void *)addr, sizeof next};
        if (process_vm_writev(getpid(), &local, 1, &remote, 1, 0) != sizeof next) return 0;
    }
    s->addr = release ? 0 : addr;
    s->applied = value;
    return 1;
}

// Called on the guest present path, or with guest threads stopped for capture.
// A cold restore has no copy of saved[], so checkpoint only the game's values.
int dm_render_1440_release(void) {
    int ok = 1;
    for (int i = 0; i < 3; i++)
        if (saved[i].addr && !update(&saved[i], resolve(&profile.fields[i]), 0, 1)) ok = 0;
    return ok;
}
static uint32_t float_bits(float f) { uint32_t bits; memcpy(&bits, &f, sizeof bits); return bits; }

void dm_render_1440_tick(void) {
    if (!profile.build) return;
    if (!base) {
        for (int i = 0; i < g_nmod; i++)
            if (!strcmp(g_mod[i].name, "main") && !strcmp(g_mod[i].build_id, profile.build)) {
                base = (uintptr_t)g_mod[i].base;
                module_size = g_mod[i].size;
                break;
            }
        if (!base) return;
    }
    int enable = dm_render_1440_requested();
    if (!enable && available) {
        if (saved[0].addr || saved[1].addr || saved[2].addr) dm_render_1440_release();
        return;
    }
    int count = profile.fields[2].wrapper ? 3 : 2;
    uintptr_t addr[3];
    for (int i = 0; i < count; i++) {
        addr[i] = resolve(&profile.fields[i]);
        if (!addr[i]) { available = 0; dm_render_1440_release(); return; }
    }
    available = 1;
    if (!enable) return;
    int first = !saved[0].addr;
    const uint32_t values[] = {float_bits(100.f * 1440 / 1080), 0, float_bits(100.f)};
    for (int i = 0; i < count; i++) {
        if (!update(&saved[i], addr[i], values[i], 0)) {
            dm_render_1440_release();
            available = 0;
            requested = 0;
            LOG("[RED] 1440p scene settings unavailable, returning control to the game");
            return;
        }
    }
    if (first) LOG("[render] requested 2560x1440 scene in the docked 1920x1080 window");
}
