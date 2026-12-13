#pragma once

// Android's third mode still reports docked to the guest and to HID.
int dm_render_modes(void);
int dm_render_mode(void);
int dm_render_1080_requested(void);
void dm_render_1080_select(int enabled);
void dm_render_1080_tick(void);
int dm_render_1080_release(void);
