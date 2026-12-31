// Engine frame limits kept in game memory (FPSLocker's evaluate_write entries): some engines cap their own frame rate with a value the host can raise. The target is the profile's
// fps_target (DM_FPS_TARGET overrides; 0 = leave the game's own limit), the same key that drives Tears of the Kingdom's frame step (loader.c install_fps_state). Called on every present
// (hle_nvn.c); the game sets the values after boot and may set them again, so each is written whenever it differs. Fixed addresses: each row runs only on the main build it was found in (AGENTS.md).
// A port can also bring rows of its own from a FPSLocker config of its main build (DM_FPS_LOCKS, "Imported rows" below).
// The rows of a profile are its fps_locks.tsv (dm/games/game.py writes them into game_profile.h as DM_GAME_FPS_LOCKS); the notes on each row are there too
#include "hle.h"
#include "dm_pacing.h"   // the frame-pacing policy
#include <mach/mach.h>
#include <sys/mman.h>
#include "../android/fps_rates.h"
#ifdef __ANDROID__
#include "android_profile.h"
#endif

// What a field holds: the frame rate as a float or int32, vsyncs per frame (60 / frame rate) as an int32, or the frame time in milliseconds or seconds as a float. Copies: consecutive copies of the value
// (Unreal keeps one for the game thread, one for the render thread). A row with no pointer (ptr_off 0) has its field at main + field: a constant in main's read-only data, which the loader
// leaves writable (the image's data block on iOS too, loader.c map_image).
// At 60 a frame time gets MS_MARGIN less than the vsync: such a limiter counts from the frame's start, and the work after it (the GPU fence wait, the next frame's start) adds to the
// period, so frames at exactly 16.667 ms came 0.11 ms late each on the Mac (59.6 fps, every 150th frame shown two vsyncs). Slightly shorter, the host's present pacing sets the pace
// (the acquire waits): Luigi's Mansion 3's display interval p99 18.69 → 16.67 ms, 60.0 fps. Not at 30: with present_interval display the presents follow every vsync and hold no
// frame for two, so a shorter time showed some frames for one (30.4 fps); 30 writes the game's own 33.333 ms
enum { FPS_F32, VSYNCS_I32, MS_F32, SEC_F32, FPS_I32 };
#define MS_MARGIN 0.5f
static float ms_want(int fps) { return 1000.0f / (float)fps - (fps == 60 ? MS_MARGIN : 0); }
static const struct { const char *build, *what; uint64_t ptr_off; uint32_t field; uint8_t kind, copies; uint32_t ptr2; uint8_t inst; } k_locks[] = {   // ptr2: a second pointer at that object + ptr2 (an IL2CPP class's static fields), 0 = none; inst 1 (an optional last column): the first field there is a pointer to the object that holds the value (a singleton's instance: PowerWash Simulator's FrameRateLimiter)
#ifdef DM_GAME_FPS_LOCKS
    DM_GAME_FPS_LOCKS   // the profile's fps_locks.tsv (dm/games/game.py)
#else
    { NULL }
#endif
};
#ifdef DM_GAME_FPS_LOCKS
#define NLOCKS DM_GAME_FPS_LOCKS_N
#else
#define NLOCKS 0
#endif

static int rd(uint64_t a, void *out, size_t n) { vm_size_t got = 0; return a >= 0x1000 && vm_read_overwrite(mach_task_self(), (vm_address_t)a, n, (vm_address_t)out, &got) == KERN_SUCCESS && got == n; }
// the same, for the debug reads (peek, memdump): pages mapped but not readable that way, a GPU memory pool shared with the device (Android's zero-copy pools are
// dma-buf mappings, which process_vm_readv refuses: Pokémon Legends: Z-A's culling counters), are copied directly once msync says they are mapped
static int rd_dbg(uint64_t a, void *out, size_t n) {
    if (rd(a, out, n)) return 1;
    uint64_t pg = a & ~0xfffull; if (a < 0x1000 || msync((void *)(uintptr_t)pg, (a + n - pg + 0xfff) & ~0xfffull, MS_ASYNC)) return 0;
    memcpy(out, (const void *)(uintptr_t)a, n); return 1;
}

// Imported rows (DM_FPS_LOCKS: fpslock.tsv in an Android port's data pack, written by porter/fpslocker.py): the memory writes of the community's FPSLocker config of this main
// build (masagrator's FPSLocker-Warehouse, its ALL_FPS entries), evaluated at 30 and 60 or the build-specific rates. A row: the value type, main offsets (all but the last name
// a pointer), the values at 30 and at 60 (consecutive copies), and a compare that must hold for the write (type, offsets, operator, value; "-" = always). As FPSLocker does, every
// row is written on every present whatever the field holds (when it differs: no plausibility window, the configs are made for that); a pointer that is 0 or unreadable skips the
// row this time. Built-in rows win unless the exact build has an enabled Warehouse review.
enum { T_I8, T_I16, T_I32, T_I64, T_U8, T_U16, T_U32, T_U64, T_F32, T_F64, T_N };
static const char *const k_tname[T_N] = {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64", "float", "double"};
static const uint8_t k_tsize[T_N] = {1, 2, 4, 8, 1, 2, 4, 8, 4, 8};
enum { IMP_MAX = 64, IMP_CHAIN = 8, IMP_COPIES = 16 };
typedef struct { int n; int64_t off[IMP_CHAIN]; } imp_chain;
static struct { char what[32]; uint8_t type, ncopy, ctype, cop; imp_chain a, c; uint64_t v[FPS_RATE_COUNT][IMP_COPIES], cv; int aux; } g_imp[IMP_MAX];   // indexed by fps_rates, cop 0 = no compare
static int g_nimp, g_imp_mask;
static uint8_t *g_imp_aux;
#ifdef __ANDROID__
static _Atomic int g_review_mask, g_interval_clock;
int dm_fps_review_mask(void) { return atomic_load(&g_review_mask); }
int dm_fps_interval_clock(void) { return atomic_load(&g_interval_clock); }
#endif
static int imp_type(const char *s) { for (int t = 0; t < T_N; t++) if (!strcmp(s, k_tname[t])) return t; return -1; }
static int imp_chain_parse(char *s, imp_chain *c) {   // "0x7a642d8" or "0x1ba1a90,0x80,-0x4"
    c->n = 0;
    for (char *tok; c->n < IMP_CHAIN && (tok = strsep(&s, ",")); ) { char *end; c->off[c->n++] = strtoll(tok, &end, 0); if (end == tok || *end) return 0; }
    return c->n > 0 && !s;
}
static int imp_value(const char *s, int t, uint64_t *bits) {   // one number of type t as its bits, zero-extended
    char *end; *bits = 0;
    if (t == T_F32) { float f = strtof(s, &end); if (!__builtin_isfinite(f)) return 0; memcpy(bits, &f, 4); }
    else if (t == T_F64) { double d = strtod(s, &end); if (!__builtin_isfinite(d)) return 0; memcpy(bits, &d, 8); }
    else { uint64_t v = t >= T_U8 ? strtoull(s, &end, 0) : (uint64_t)strtoll(s, &end, 0); *bits = k_tsize[t] == 8 ? v : v & ((1ull << 8 * k_tsize[t]) - 1); }
    return end != s && !*end;
}
static int imp_values(char *s, int t, uint64_t *out) {   // "1,1": the copies; their count, 0 when malformed
    int n = 0;
    for (char *tok; (tok = strsep(&s, ",")); ) { if (n == IMP_COPIES || !imp_value(tok, t, &out[n])) return 0; n++; }
    return n;
}
// Unlike old two-column files, the rates header is accepted only with the exact
// profile mask. Do not run a partial plan when any row, declaration or width is wrong.
static int imp_load(const char *build, int mask, int rows, int nvars, uint8_t *aux, size_t main_size, size_t text_end) {
    g_nimp = g_imp_mask = 0; g_imp_aux = NULL;
    const char *path = getenv("DM_FPS_LOCKS"); if (!path || !*path) return 0;
    FILE *f = fopen(path, "r"); if (!f) { LOG("[RED] DM_FPS_LOCKS=%s: cannot open it", path); return 0; }
    char line[4096]; int ln = 0, ok = 0, count = 2, expected = 0, variables = 0;
    int columns[FPS_RATE_COUNT] = {0, 3};   // legacy 30,60
    while (fgets(line, sizeof line, f)) {
        ln++; if (!strchr(line, '\n') && !feof(f)) goto bad;
        line[strcspn(line, "\r\n")] = 0;
        if (!line[0] || line[0] == '#') continue;
        if (!strncmp(line, "build\t", 6)) {
            if (ok || strcmp(line + 6, build)) goto bad;
            ok = 1; continue;
        }
        if (!ok) goto bad;
        if (!strncmp(line, "rates\t", 6)) {
            if (!mask || expected || g_nimp) goto bad;
            char *s = line + 6, *rates = strsep(&s, "\t"), *end;
            if (!s) goto bad;
            long n = strtol(s, &end, 10);
            if (*end || n != rows || n <= 0 || n > IMP_MAX) goto bad;
            expected = (int)n; count = 0;
            for (int k = 0; k < FPS_RATE_COUNT; k++) if (mask & (1 << k)) {
                char *v = strsep(&rates, ",");
                if (!v || strtol(v, &end, 10) != fps_rates[k] || *end) goto bad;
                columns[count++] = k;
            }
            if (rates) goto bad;
            continue;
        }
        if ((mask && !expected) || g_nimp == IMP_MAX) goto bad;
        char *s = line, *what = strsep(&s, "\t"), *type = strsep(&s, "\t"), *addr = strsep(&s, "\t");
        if (!addr || !*what) goto bad;
        typeof(g_imp[0]) *r = &g_imp[g_nimp]; memset(r, 0, sizeof *r);
        int t = imp_type(type);
        if (t < 0) goto bad;
        r->type = (uint8_t)t;
        r->aux = !strncmp(addr, "aux:", 4);
        if (!imp_chain_parse(addr + (r->aux ? 4 : 0), &r->a) || r->a.off[0] < 0) goto bad;
        for (int k = 0; k < count; k++) {
            char *v = strsep(&s, "\t"); if (!v) goto bad;
            int n = imp_values(v, t, r->v[columns[k]]);
            if (!n || (k && n != r->ncopy)) goto bad;
            r->ncopy = (uint8_t)n;
        }
        if (!s || strchr(s, '\t')) goto bad;
        if (r->aux) {
            if (!aux || variables != g_nimp || r->a.n != 1 || r->a.off[0] != 4 * variables || k_tsize[t] != 4 ||
                r->ncopy != 1 || strcmp(s, "-")) goto bad;
            variables++;
        } else if (mask) {
            size_t off = (size_t)r->a.off[0], len = r->a.n == 1 ? k_tsize[t] * r->ncopy : sizeof(uint64_t);
            if (off < text_end || off > main_size || len > main_size - off) goto bad;
        }
        if (strcmp(s, "-")) {
            static const char *const ops[] = {"<", "<=", ">", ">=", "==", "!="};
            char *ct = strsep(&s, " "), *co = strsep(&s, " "), *op = strsep(&s, " ");
            int ctp = imp_type(ct);
            if (!s || ctp < 0 || !imp_chain_parse(co, &r->c) || !imp_value(s, ctp, &r->cv)) goto bad;
            r->ctype = (uint8_t)ctp;
            for (int k = 0; k < 6; k++) if (!strcmp(op, ops[k])) r->cop = (uint8_t)(k + 1);
            if (!r->cop) goto bad;
        }
        snprintf(r->what, sizeof r->what, "%s", what); g_nimp++;
    }
    if (ferror(f) || !ok || (mask && (!expected || expected != g_nimp)) || variables != nvars) goto bad;
    fclose(f);
    g_imp_mask = mask; g_imp_aux = aux;
    LOG("main: %d frame limit write(s) from %s (FPSLocker-Warehouse config)", g_nimp, path);
    return 1;
bad:
    LOG("[RED] %s:%d: invalid or mismatched FPSLocker table, no rows applied", path, ln);
    g_nimp = 0; fclose(f); return 0;
}
static uint64_t imp_addr(uint8_t *base, const imp_chain *c) {   // main + off[0], then through each pointer; 0 = a pointer not there yet
    uint64_t a = (uint64_t)(uintptr_t)base + (uint64_t)c->off[0];
    for (int k = 1; k < c->n; k++) { uint64_t p; if (!rd(a, &p, sizeof p) || !p) return 0; a = p + (uint64_t)c->off[k]; }
    return a;
}
static int imp_holds(uint8_t *base, int i) {
    typeof(g_imp[0]) *r = &g_imp[i]; if (!r->cop) return 1;
    uint64_t a = imp_addr(base, &r->c), bits = 0; int t = r->ctype;
    if (!a || !rd(a, &bits, k_tsize[t])) return 0;
    int cmp;   // the field against the value, by the type's order
    if (t == T_F32 || t == T_F64) { double x, y; if (t == T_F32) { float fx, fy; memcpy(&fx, &bits, 4); memcpy(&fy, &r->cv, 4); x = fx; y = fy; } else { memcpy(&x, &bits, 8); memcpy(&y, &r->cv, 8); } cmp = x < y ? -1 : x > y; }
    else if (t >= T_U8) cmp = bits < r->cv ? -1 : bits > r->cv;
    else { int sh = 64 - 8 * k_tsize[t]; int64_t x = (int64_t)(bits << sh) >> sh, y = (int64_t)(r->cv << sh) >> sh; cmp = x < y ? -1 : x > y; }
    switch (r->cop) { case 1: return cmp < 0; case 2: return cmp <= 0; case 3: return cmp > 0; case 4: return cmp >= 0; case 5: return cmp == 0; default: return cmp != 0; }
}
static void imp_tick(uint8_t *base, int target) {
    static int nlog[IMP_MAX];
    int slot = fps_rate_index(target);
    if (slot < 0 || (g_imp_mask && !(g_imp_mask & (1 << slot)))) return;
    // Unreal creates its console variables separately. Wait for all of their pointers
    // before changing the limiter, VSync and frame-time budget together.
    uint64_t objects[IMP_MAX];
    if (g_imp_mask) for (int i = 0; i < g_nimp; i++) {
        if (g_imp[i].a.n > 1 && !(objects[i] = imp_addr(base, &g_imp[i].a))) return;
    }
    for (int i = 0; i < g_nimp; i++) {
        typeof(g_imp[0]) *r = &g_imp[i]; int sz = k_tsize[r->type];
        if (!imp_holds(base, i)) continue;
        uint64_t a = g_imp_mask && r->a.n > 1 ? objects[i] : imp_addr(r->aux ? g_imp_aux : base, &r->a);
        if (!a) continue;
        for (int c = 0; c < r->ncopy; c++) {
            uint64_t cur = 0, want = r->v[slot][c]; uint8_t *p = (uint8_t *)(uintptr_t)(a + (uint64_t)c * (uint64_t)sz);
            if (!rd((uint64_t)(uintptr_t)p, &cur, (size_t)sz)) break;
            if (cur == want) continue;
            dm_guest_write_prepare(p, (size_t)sz); memcpy(p, &want, (size_t)sz);
            if (nlog[i] < 8) { nlog[i]++; LOG("main: %s (%s at %#llx%s) %#llx → %#llx (%d fps)", r->what, k_tname[r->type], (unsigned long long)(a - (uint64_t)(uintptr_t)base),
                                              r->a.n > 1 ? " through pointers" : "", (unsigned long long)cur, (unsigned long long)want, target); }
        }
    }
}

#ifdef __ANDROID__
// Some fixed-step engines keep one integer interval per render mode and a
// matching float for animation. The registered cuts initialize both tables to
// one. Check both in full before selecting the two columns for a 60 Hz clock.
static int interval_plan(module_t *m, uint32_t ticks, uint32_t steps, uint32_t count, int mask) {
    const uint32_t offsets[] = {ticks, steps};
    if (!count || count > IMP_COPIES || mask != ((1 << fps_rate_index(30)) | (1 << fps_rate_index(60)))) return 0;
    size_t bytes = count * sizeof(uint32_t), rx = (m->text_end + 0x3fff) & ~(size_t)0x3fff;
    if ((ticks < steps ? steps - ticks : ticks - steps) < bytes) return 0;
    for (int f = 0; f < 2; ++f) {
        uint32_t off = offsets[f], original[IMP_COPIES];
        if (off % 4 || off < rx || off > m->key_page_off || bytes > m->key_page_off - off ||
            !rd((uintptr_t)(m->base + off), original, bytes)) return 0;
        for (uint32_t c = 0; c < count; ++c)
            if (original[c] != (f ? 0x3f800000u : 1u)) return 0;
    }
    for (int f = 0; f < 2; ++f) {
        typeof(g_imp[0]) *r = &g_imp[f];
        memset(r, 0, sizeof *r);
        snprintf(r->what, sizeof r->what, "%s", f ? "animation step" : "render interval");
        r->type = f ? T_F32 : T_I32;
        r->ncopy = (uint8_t)count;
        r->a.n = 1;
        r->a.off[0] = offsets[f];
        for (uint32_t c = 0; c < count; ++c) {
            r->v[fps_rate_index(30)][c] = f ? 0x40000000u : 2u;
            r->v[fps_rate_index(60)][c] = f ? 0x3f800000u : 1u;
        }
    }
    g_nimp = 2;
    g_imp_mask = mask;
    return 1;
}

// Initialize auxiliary values before any guest instruction can reference them.
void dm_fps_review_init(void) {
    enum { FPS_FIXED, FPS_ELAPSED, FPS_WAREHOUSE, FPS_LOCKS, FPS_INTERVAL };
    static const struct {
        const char *id;
        int method, mask, rows, variables;
        uint32_t ticks, steps, count;
    } reviews[] = {
#ifdef DM_ANDROID_FPS_REVIEWS
        DM_ANDROID_FPS_REVIEWS,
#endif
        {0}
    };
    const char *enable = getenv("DM_FPS_REVIEW");
    for (int i = 0; i < g_nmod; i++) {
        module_t *m = &g_mod[i];
        if (strcmp(m->name, "main")) continue;
        for (int k = 0; enable && !strcmp(enable, "1") && reviews[k].id; k++) {
            if (strcmp(m->build_id, reviews[k].id)) continue;
            int mask = reviews[k].mask;
            if (!!reviews[k].variables != !!m->fps_aux_off || dm_pacing_target(NULL) != 60 ||
                (reviews[k].method == FPS_ELAPSED && !m->fps_state_off)) break;
            int interval_clock = 0;
            if (reviews[k].method == FPS_LOCKS) {
                int matched = 0;
                for (int j = 0; j < NLOCKS; ++j) if (!strcmp(m->build_id, k_locks[j].build)) {
                    matched++;
                    if (k_locks[j].kind == VSYNCS_I32) interval_clock = 1;
                }
                if (!matched || matched != reviews[k].rows) break;
            } else if (reviews[k].method == FPS_INTERVAL) {
                if (!interval_plan(m, reviews[k].ticks, reviews[k].steps, reviews[k].count, mask)) break;
                interval_clock = 1;
            } else if (reviews[k].method == FPS_WAREHOUSE) {
                if (!imp_load(m->build_id, mask, reviews[k].rows, reviews[k].variables,
                              m->fps_aux_off ? m->base + m->fps_aux_off : NULL,
                              m->key_page_off, m->text_end)) break;
            }
            atomic_store(&g_interval_clock, interval_clock);
            atomic_store(&g_review_mask, mask);
            if (reviews[k].method == FPS_INTERVAL) imp_tick(m->base, dm_engine_rate());
            if (m->fps_aux_off) {
                int slot = fps_rate_index(dm_engine_rate());
                for (int v = 0; v < reviews[k].variables; ++v)
                    memcpy(g_imp_aux + v * 4, &g_imp[v].v[slot][0], 4);
            }
            LOG("main: reviewed engine rate mask %#x", mask);
            return;
        }
        if (m->fps_aux_off || (enable && !strcmp(enable, "1")))
            die("FPSLocker build or data mismatch, rebuild the game and its data together");
    }
}
#endif

void dm_fps_lock_tick(void) {
    static int state = -2, rows[NLOCKS], nrow, nlog[NLOCKS], target; static uint8_t *base; static const char *src;
    if (state == -1) return;
    if (state == -2) {
        state = -1;
        for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main")) {
            for (int k = 0; k < NLOCKS; k++) if (!strcmp(g_mod[i].build_id, k_locks[k].build)) { rows[nrow++] = k; base = g_mod[i].base; }
            if (g_imp_mask) { nrow = 0; base = g_mod[i].base; }
            else if (nrow && getenv("DM_FPS_LOCKS")) LOG("main: the host's own frame limit rows for this build; %s not used", getenv("DM_FPS_LOCKS"));
            else if (!nrow) { imp_load(g_mod[i].build_id, 0, 0, 0, NULL, 0, 0); if (g_nimp) base = g_mod[i].base; }
        }
        if (!nrow && !g_nimp) return;
        int t = dm_pacing_target(&src);   // dm_pacing.c
        if (!t) { for (int r = 0; r < nrow; r++) LOG("main: %s left as the game sets it (%s)", k_locks[rows[r]].what, src);
                  if (g_nimp) LOG("main: %d FPSLocker write(s) left out (%s 0)", g_nimp, src);
                  const char *c = getenv("DM_FPS_CHOICE"); if (!c || c[0] != '1') return; }   // with the pause menu's Frame rate row a target can still come (below)
        target = t; state = 0;
    }
#ifdef __ANDROID__
    if (dm_fps_review_mask()) target = dm_engine_rate();
    else
#endif
    { const char *s; int t = dm_pacing_target(&s); if (t) { target = t; src = s; } }   // the pause menu's Frame rate changes it while the game runs (DM_FPS_CHOICE)
    if (!target) return;
    if (g_nimp) { imp_tick(base, target); return; }
    for (int r = 0; r < nrow; r++) {
        int k = rows[r]; uint64_t obj = (uint64_t)(uintptr_t)base;
        if (k_locks[k].ptr_off && (!rd((uint64_t)(uintptr_t)(base + k_locks[k].ptr_off), &obj, sizeof obj) || !obj)) continue;   // not created yet
        if (k_locks[k].ptr2 && (!rd(obj + k_locks[k].ptr2, &obj, sizeof obj) || !obj)) continue;   // the class's static fields not allocated yet
        if (k_locks[k].inst && (!rd(obj, &obj, sizeof obj) || !obj)) continue;   // the singleton not made yet
        for (int c = 0; c < k_locks[k].copies; c++) {
            uint64_t a = obj + k_locks[k].field + 4 * (uint64_t)c; uint32_t cur, want; char was[16];
            if (!rd(a, &cur, sizeof cur)) break;
            if (k_locks[k].kind != VSYNCS_I32 && k_locks[k].kind != FPS_I32) {
                int ms = k_locks[k].kind == MS_F32 ? 1 : k_locks[k].kind == SEC_F32 ? 1000 : 0; float f, w = ms ? ms_want(target) / (float)ms : (float)target; memcpy(&f, &cur, sizeof f); memcpy(&want, &w, sizeof want);
                if (cur == want || !(ms ? f * (float)ms >= 8 && f * (float)ms <= 100 : f >= 10 && f <= 120)) continue;   // already set, or not set yet (RE Engine: 6000 at boot; Unreal: 0 = no limit until the config sets it)
                snprintf(was, sizeof was, ms ? "%.3f ms" : "%g", ms ? f * (float)ms : f);
            } else {
                int fps = k_locks[k].kind == FPS_I32;
                // 40 and 45 use the independent limiter with a single vsync.
                want = fps ? (uint32_t)target : target == 30 ? 2u : 1u;
                if (cur == want || cur < (fps ? 10u : 1u) || cur > (fps ? 120u : 4u)) continue;
                snprintf(was, sizeof was, "%u", cur);
            }
            uint32_t *p = (uint32_t *)(uintptr_t)a;
            dm_guest_write_prepare(p, sizeof *p); __atomic_store_n(p, want, __ATOMIC_RELAXED);
            if (nlog[k] < 8) { nlog[k]++; char now[24];
                if (k_locks[k].kind == MS_F32 || k_locks[k].kind == SEC_F32) snprintf(now, sizeof now, "%.3f ms (%d fps)", ms_want(target), target);
                else snprintf(now, sizeof now, "%u%s", k_locks[k].kind == FPS_F32 ? (unsigned)target : want, k_locks[k].kind == FPS_F32 || k_locks[k].kind == FPS_I32 ? " fps" : " vsyncs");
                LOG("main: %s%s %s → %s (%s)", k_locks[k].what, k_locks[k].copies > 1 ? (c ? " (render thread)" : " (game thread)") : "", was, now, src); }
        }
    }
}

// The Mac's DM_CTL "cvarf <main offset> <value>" (hle_hid.c), for trying an Unreal console variable while the game runs: the TAutoConsoleVariable at main+offset holds at +0x10
// the pointer to its value, the game thread's copy then the render thread's; both are set to the float
void dm_ctl_cvar_f32(uint64_t off, float v) {
    for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main")) {
        uint64_t obj; if (!rd((uint64_t)(uintptr_t)(g_mod[i].base + off + 0x10), &obj, sizeof obj) || !obj) { LOG("DM_CTL: cvarf main+%#llx: no value pointer yet", (unsigned long long)off); return; }
        for (int c = 0; c < 2; c++) { float *p = (float *)(uintptr_t)(obj + 4 * (uint64_t)c); dm_guest_write_prepare(p, sizeof *p); *p = v; }
        LOG("DM_CTL: cvarf main+%#llx = %g (both copies at %#llx)", (unsigned long long)off, v, (unsigned long long)obj);
    }
}
// "peek <guest address> <count>": count floats (and their bits) from guest memory, read safely, to the log
void dm_ctl_peek(uint64_t a, int n) {
    for (int i = 0; i < n && i < 64; i += 4) {
        uint32_t w[4] = {0}; int k = n - i < 4 ? n - i : 4;
        if (!rd_dbg(a + 4 * (uint64_t)i, w, 4 * (size_t)k)) { LOG("DM_CTL: peek %#llx: not readable", (unsigned long long)(a + 4 * (uint64_t)i)); return; }
        float f[4]; memcpy(f, w, sizeof f);
        LOG("DM_CTL: peek %#llx: %g %g %g %g (%08x %08x %08x %08x)", (unsigned long long)(a + 4 * (uint64_t)i), f[0], f[1], f[2], f[3], w[0], w[1], w[2], w[3]);
    }
}
// "pokei <guest address> <value>": one 32-bit int written to guest memory (an engine's switch tried while the game runs, its address found from its registration)
void dm_ctl_poke_i32(uint64_t a, int32_t v) {
    uint32_t was; if (!rd_dbg(a, &was, 4)) { LOG("DM_CTL: pokei %#llx: not readable", (unsigned long long)a); return; }
    int32_t *p = (int32_t *)(uintptr_t)a; dm_guest_write_prepare(p, sizeof *p); *p = v;
    LOG("DM_CTL: pokei %#llx: %d → %d", (unsigned long long)a, (int32_t)was, v);
}
// "memdump <guest address> <bytes> <path>": guest memory to a file, read safely (stops at the first unreadable page)
void dm_ctl_memdump(uint64_t a, uint64_t n, const char *path) {
    FILE *f = fopen(path, "wb"); if (!f) { LOG("[RED] DM_CTL: memdump: cannot open %s", path); return; }
    static uint8_t buf[1 << 16]; uint64_t done = 0;
    while (done < n) { size_t k = n - done < sizeof buf ? (size_t)(n - done) : sizeof buf; if (!rd_dbg(a + done, buf, k)) break; fwrite(buf, 1, k, f); done += k; }
    fclose(f); LOG("DM_CTL: memdump %#llx: %llu of %llu bytes → %s", (unsigned long long)a, (unsigned long long)done, (unsigned long long)n, path);
}
// "cvari <main offset> <value>": the same for an int console variable
void dm_ctl_cvar_i32(uint64_t off, int32_t v) {
    for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main")) {
        uint64_t obj; if (!rd((uint64_t)(uintptr_t)(g_mod[i].base + off + 0x10), &obj, sizeof obj) || !obj) { LOG("DM_CTL: cvari main+%#llx: no value pointer yet", (unsigned long long)off); return; }
        for (int c = 0; c < 2; c++) { int32_t *p = (int32_t *)(uintptr_t)(obj + 4 * (uint64_t)c); dm_guest_write_prepare(p, sizeof *p); *p = v; }
        LOG("DM_CTL: cvari main+%#llx = %d (both copies at %#llx)", (unsigned long long)off, v, (unsigned long long)obj);
    }
}
