#pragma once

// Menu indices fit the two-bit overlay and Compose fields. Settings have their own stable IDs.
enum { FG_OFF, FG_LSFG, FG_MLFI_FG2, FG_FAST_HARDWARE, FG_MODE_COUNT };
#define FG_MLFI_NAME "MLFI FG2"
#define FG_FAST_NAME "Fast Hardware 2×"
static inline int fg_is_npu(int mode) { return mode == FG_MLFI_FG2; }
static inline int fg_is_vela(int mode) { return fg_is_npu(mode) || mode == FG_FAST_HARDWARE; }
static inline const char *fg_vela_name(int mode) { return mode == FG_FAST_HARDWARE ? FG_FAST_NAME : FG_MLFI_NAME; }
static inline int fg_saved_mode(int value) {
    if (value == 3) return FG_MLFI_FG2;  // former NPU preset
    if (value == 6) return FG_FAST_HARDWARE;
    return value >= FG_OFF && value <= FG_MLFI_FG2 ? value : -1;
}
static inline int fg_persisted_mode(int mode) { return mode == FG_FAST_HARDWARE ? 6 : mode; }
