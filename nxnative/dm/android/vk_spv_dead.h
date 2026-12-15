// Final Android SPIR-V, after driver workarounds. Count every operand word
// as a potential reference, including literal values and debug annotations.
// A false reference keeps an instruction. Never drop a load, call or store.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
static int spv_pure_value(unsigned op) {
    return (op >= 109 && op <= 116) || op == 124 ||   // numeric conversions and bitcast
           (op >= 126 && op <= 152) ||                // scalar, vector and matrix arithmetic
           (op >= 164 && op <= 191) ||                // logic, select and comparisons
           (op >= 194 && op <= 205);                  // shifts and bit operations
}
static uint32_t *spv_trim_dead(const uint32_t *in, uint32_t n, uint32_t *out_n) {
    *out_n = n;
    if (n < 5 || n > (1u << 22) || in[0] != 0x07230203 || !in[3] || in[3] > (1u << 20)) return NULL;
    uint32_t bound = in[3], count = 0;
    uint32_t *uses = calloc(bound, sizeof *uses), *ops = malloc(n * sizeof *ops), *result = NULL;
    if (!uses || !ops) goto done;
    for (uint32_t i = 5; i < n;) {
        uint32_t size = in[i] >> 16, op = in[i] & 65535;
        if (!size || size > n - i) goto done;
        if (spv_pure_value(op)) {
            if (size < 4 || !in[i+2] || in[i+2] >= bound) goto done;
            ops[count++] = i;
        }
        for (uint32_t j = i + 1; j < i + size; j++) if (in[j] < bound) uses[in[j]]++;
        i += size;
    }
    uint32_t removed = 0;
    for (uint32_t k = count; k; ) {
        uint32_t i = ops[--k], size = in[i] >> 16;
        if (uses[in[i+2]] != 1) { ops[k] = 0; continue; }   // only the definition
        for (uint32_t j = i + 1; j < i + size; j++) if (in[j] < bound) uses[in[j]]--;
        removed += size;
    }
    if (!removed || !(result = malloc((n - removed) * sizeof *result))) goto done;
    uint32_t src = 0, dst = 0;
    for (uint32_t k = 0; k < count; k++) if (ops[k]) {
        uint32_t keep = ops[k] - src;
        memcpy(result + dst, in + src, keep * sizeof *in);
        dst += keep;
        src = ops[k] + (in[ops[k]] >> 16);
    }
    memcpy(result + dst, in + src, (n - src) * sizeof *in);
    *out_n = n - removed;
done:
    free(ops); free(uses);
    return result;
}
