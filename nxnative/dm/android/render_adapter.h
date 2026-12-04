// Optional, build-selected rendering adapter. No adapter code is linked by default.
// UI owns file I/O and redraws; the adapter owns only its settings and labels.
#pragma once
#include <stdio.h>
#ifdef DM_RENDER_ADAPTER
void dm_render_settings_begin(int restoring);
int dm_render_settings_read(const char *line);
int dm_render_settings_finish(int framegen);
void dm_render_settings_write(FILE *file, int framegen);
int dm_render_option(int index);
void dm_render_toggle(int index);
const char *dm_render_label(int index, int chinese); // -1 tab, -2 frame generation
int dm_render_frame_cap(int cap);
#endif
