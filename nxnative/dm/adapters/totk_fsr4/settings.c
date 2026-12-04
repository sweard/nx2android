// Persistent adapter keys retain the installed format, including legacy migration.
#include "render_adapter.h"
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
static _Atomic int g_set_fsr4 = -1, g_set_fsr4_fast = -1;
static int backend = -1;
int dm_totk_fsr4_mode(void) {
    int selected = atomic_load(&g_set_fsr4);
    if (selected >= 0) return selected ? 2 : 0;
    const char *mode = getenv("DM_TOTK_FSR4");
    if (mode && !strcmp(mode, "2")) return 2;
    return mode && !strcmp(mode, "1") ? 1 : 0;
}
int dm_totk_fsr4_fast_mode(void) {
    int selected = atomic_load(&g_set_fsr4_fast);
    if (selected >= 0) return selected;
    const char *fast = getenv("VELA_FAST");
    if (fast && *fast == '2') return 2;
    return fast && *fast == '1';
}
static int saved_lsfg_enabled(int backend, int legacy_enabled) {
    if (backend >= 0) return backend == 1;   // 0 was Off, 1 was LSFG, 2 was the removed backend
    const char *legacy_fsr = getenv("DM_TOTK_FSR4_FG");
    return legacy_enabled && !(legacy_fsr && !strcmp(legacy_fsr, "1"));
}

void dm_render_settings_begin(int restoring) {
    backend = -1;
    if (restoring) { atomic_store(&g_set_fsr4, -1); atomic_store(&g_set_fsr4_fast, -1); }
}
int dm_render_settings_read(const char *line) {
    int v;
    if (sscanf(line, "fsr4=%d", &v)==1 && (v==0 || v==1)) atomic_store(&g_set_fsr4,v);
    else if (sscanf(line, "fsr4_fast=%d", &v)==1 && (v==0 || v==1)) atomic_store(&g_set_fsr4_fast,v);
    else if (sscanf(line, "framegen_backend=%d", &v)==1 && v>=0 && v<=2) backend=v;
    else return 0;
    return 1;
}
int dm_render_settings_finish(int framegen) { return saved_lsfg_enabled(backend, framegen); }
void dm_render_settings_write(FILE *f, int framegen) {
    int mode=atomic_load(&g_set_fsr4), fast=atomic_load(&g_set_fsr4_fast);
    if (mode>=0) fprintf(f,"fsr4=%d\n",mode);
    if (fast>=0) fprintf(f,"fsr4_fast=%d\n",fast);
    fprintf(f,"framegen_backend=%d\n",framegen);
}
int dm_render_option(int index) { return index ? dm_totk_fsr4_fast_mode()!=0 : dm_totk_fsr4_mode()!=0; }
void dm_render_toggle(int index) {
    if (index) atomic_store(&g_set_fsr4_fast,dm_totk_fsr4_fast_mode()==0);
    else atomic_store(&g_set_fsr4,dm_totk_fsr4_mode()==0);
}
const char *dm_render_label(int index, int chinese) {
    switch (index) {
    case -2: return chinese ? "LSFG 插帧" : "LSFG frame generation";
    case -1: return "FSR4";
    case 0: return chinese ? "FSR 4（NPU）" : "FSR 4 (NPU)";
    case 1: return "FSR 4 Fast";
    default: return "";
    }
}
int dm_render_frame_cap(int cap) {
    extern int dm_framegen_enabled(void), dm_framegen_target(void);
    return cap>30 && dm_framegen_target()==60 && dm_framegen_enabled() ? 30 : cap;
}
