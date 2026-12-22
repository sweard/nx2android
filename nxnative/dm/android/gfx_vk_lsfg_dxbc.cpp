// SPDX-License-Identifier: GPL-3.0-or-later
// Adapted from BananaNative ef75d81e, lsfg_dxbc.cpp. Only the known LSFG 4.0
// DXBC set reaches DXVK. Keep the C++ types and exceptions inside this file.
#include <dxbc_module.h>
#include <cstdlib>
#include <cstring>
#include "lossless_dll.h"

// Map DXVK's compute register ranges to the host's separate descriptor ranges.
// Three passes use s1 alone. Their single sampler at binding 16 is the edge sampler.
static bool remap(uint32_t *w, size_t count, uint64_t expected) {
    if (count < 5 || w[0] != 0x07230203u || w[1] != 0x10600) return false;
    const auto cs = dxvk::DxbcProgramType::ComputeShader;
    const uint32_t base = dxvk::computeStageBindingOffset(cs);
    const uint32_t storage = dxvk::computeStageUavBindingOffset(cs);
    uint64_t mask = 0;
    for (size_t pos = 5; pos < count;) {
        uint32_t len = w[pos] >> 16;
        if (!len || len > count - pos) return false;
        if ((w[pos] & 0xffff) == 71 && len == 4) { // OpDecorate
            uint32_t &b = w[pos + 3];
            if (w[pos + 2] == 34 && b) return false; // DescriptorSet
            if (w[pos + 2] == 33) { // Binding
                if (b >= storage && b < storage + 8) b = b - storage + 48;
                else if (b >= base && b < base + 48) b -= base;
                else return false;
                if (b == 17 && !(expected & (1ull << 17))) b = 16;
                if (mask & (1ull << b)) return false;
                mask |= 1ull << b;
            }
        }
        pos += len;
    }
    return mask == expected;
}

extern "C" uint32_t *lsfg4_compile(lsfg_shader input, uint64_t expected, size_t *size) {
    try {
        dxvk::DxbcReader reader(reinterpret_cast<const char *>(input.words), input.size);
        dxvk::DxbcModule module(reader);
        const auto code = module.compile(dxvk::DxbcModuleInfo{}, "CS");
        auto *words = static_cast<uint32_t *>(std::malloc(code.size()));
        if (!words) return nullptr;
        std::memcpy(words, code.data(), code.size());
        if (!remap(words, code.dwords(), expected)) {
            std::free(words);
            return nullptr;
        }
        *size = code.size();
        return words;
    } catch (...) {
        return nullptr;
    }
}
