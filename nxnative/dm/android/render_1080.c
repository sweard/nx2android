// Ask Unreal to rasterize the 3D scene at 1920x1080 before post-processing.
// Its docked 1920x1080 window, HUD, touch coordinates and the presenter stay unchanged.
#include "hle.h"
#include "render_1080.h"
#include <stdatomic.h>
#include <sys/uio.h>
#include <unistd.h>

typedef struct { uint32_t wrapper, wrapper_vtable, object_vtable, offset; } cvar_layout;
static const struct { const char *build; cvar_layout fields[3]; } profile = {
#include "../games/render_1080.inc"
};

static _Atomic int available, requested;
int dm_render_modes(void) { return available ? 3 : 2; }
int dm_render_mode(void) { return !dm_opmode() ? 0 : available && requested ? 2 : 1; }
int dm_render_1080_requested(void) { return requested && dm_opmode(); }
void dm_render_1080_select(int enabled) { requested = enabled; }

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
// Two dependent reads for the whole profile. Reject a short read before using
// any address. The values themselves are still read immediately before each write.
static int resolve(const cvar_layout *fields, int count, uintptr_t *addr) {
    uintptr_t wrappers[3][3], vtables[3];
    struct iovec local[3], remote[3];
    for (int i = 0; i < count; i++) {
        if ((size_t)fields[i].wrapper + sizeof wrappers[i] > module_size) return 0;
        local[i] = (struct iovec){wrappers[i], sizeof wrappers[i]};
        remote[i] = (struct iovec){(void *)(base + fields[i].wrapper), sizeof wrappers[i]};
    }
    if (process_vm_readv(getpid(), local, count, remote, count, 0) != (ssize_t)(count * sizeof wrappers[0])) return 0;
    for (int i = 0; i < count; i++) {
        const uintptr_t *w = wrappers[i];
        if (w[0] != base + fields[i].wrapper_vtable || !w[1] || w[1] > UINTPTR_MAX - fields[i].offset ||
            w[2] != w[1] + fields[i].offset || (w[2] & 3)) return 0;
        local[i] = (struct iovec){&vtables[i], sizeof vtables[i]};
        remote[i] = (struct iovec){(void *)w[1], sizeof vtables[i]};
    }
    if (process_vm_readv(getpid(), local, count, remote, count, 0) != (ssize_t)(count * sizeof vtables[0])) return 0;
    for (int i = 0; i < count; i++) if (vtables[i] != base + fields[i].object_vtable) return 0;
    for (int i = 0; i < count; i++) addr[i] = wrappers[i][2];
    return 1;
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
int dm_render_1080_release(void) {
    int ok = 1;
    for (int i = 0; i < 3; i++) {
        uintptr_t addr;
        if (saved[i].addr && (!resolve(&profile.fields[i], 1, &addr) || !update(&saved[i], addr, 0, 1))) ok = 0;
    }
    return ok;
}
static uint32_t float_bits(float f) { uint32_t bits; memcpy(&bits, &f, sizeof bits); return bits; }

void dm_render_1080_tick(void) {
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
    int enable = dm_render_1080_requested();
    if (!enable && available) {
        if (saved[0].addr || saved[1].addr || saved[2].addr) dm_render_1080_release();
        return;
    }
    int count = profile.fields[2].wrapper ? 3 : 2;
    uintptr_t addr[3];
    if (!resolve(profile.fields, count, addr)) { available = 0; dm_render_1080_release(); return; }
    available = 1;
    if (!enable) return;
    int first = !saved[0].addr;
    const uint32_t values[] = {float_bits(100.f), 0, float_bits(100.f)};
    for (int i = 0; i < count; i++) {
        if (!update(&saved[i], addr[i], values[i], 0)) {
            dm_render_1080_release();
            available = 0;
            requested = 0;
            LOG("[RED] 1080p scene settings unavailable, returning control to the game");
            return;
        }
    }
    if (first) LOG("[render] requested 1920x1080 scene at 100%% in docked mode");
}
