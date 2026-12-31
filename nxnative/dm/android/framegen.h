#pragma once

// Both former NPU presets (2 and 3) load as FG2. Only 2 is written back.
enum { FG_OFF, FG_LSFG, FG_MLFI_FG2, FG_MODE_COUNT };
#define FG_MLFI_NAME "MLFI FG2"
static inline int fg_is_npu(int mode) { return mode == FG_MLFI_FG2; }
static inline int fg_saved_mode(int value) {
    if (value == 3) return FG_MLFI_FG2;
    return value >= FG_OFF && value < FG_MODE_COUNT ? value : -1;
}
