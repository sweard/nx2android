#pragma once

// Vela uses Handheld. Only the presenter produces a 1920x1080 picture.
int dm_render_modes(void);
int dm_render_mode(void);
int dm_render_1080_requested(void);
void dm_render_1080_select(int enabled);
int dm_render_1080_load(int docked, int saved, int legacy);
void dm_render_1080_support(int enabled);
