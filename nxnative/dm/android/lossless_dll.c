// Read the shader resources of a Windows PE file without loading its code.
#include "lossless_dll.h"
#include <CommonCrypto/CommonDigest.h>
#include <string.h>

typedef struct {
    const uint8_t *bytes;
    size_t size;
} span;

static span slice(span s, size_t offset, size_t size) {
    if (!s.bytes || offset > s.size || size > s.size - offset) return (span){0};
    return (span){s.bytes + offset, size};
}

static uint16_t le16(const uint8_t *p) { return p[0] | (uint16_t)p[1] << 8; }
static uint32_t le32(const uint8_t *p) { return le16(p) | (uint32_t)le16(p + 2) << 16; }

static span pe_data(span file, span sections, uint32_t rva, uint32_t size) {
    for (size_t i = 0; i < sections.size; i += 40) {
        const uint8_t *s = sections.bytes + i;
        uint32_t address = le32(s + 12), raw_size = le32(s + 16), raw_offset = le32(s + 20);
        if (rva < address) continue;
        uint32_t delta = rva - address;
        if (delta >= raw_size || size > raw_size - delta) continue;
        return slice(slice(file, raw_offset, raw_size), delta, size);
    }
    return (span){0};
}

#define RESOURCE_DIRECTORY 0x80000000u

static span resource_entries(span resources, uint32_t offset) {
    span header = slice(resources, offset, 16);
    if (!header.bytes) return (span){0};
    size_t count = (size_t)le16(header.bytes + 12) + le16(header.bytes + 14);
    return slice(resources, (size_t)offset + 16, count * 8);
}

static int resource_dir(span resources, uint32_t offset, uint32_t id, uint32_t *child) {
    span entries = resource_entries(resources, offset);
    for (size_t i = 0; i < entries.size; i += 8) {
        const uint8_t *p = entries.bytes + i;
        uint32_t value = le32(p + 4);
        if (le32(p) == id && (value & RESOURCE_DIRECTORY)) {
            *child = value & ~RESOURCE_DIRECTORY;
            return 1;
        }
    }
    return 0;
}

static span resource_shader(span file, span sections, span resources, uint32_t languages, int dxbc) {
    span entries = resource_entries(resources, languages);
    if (dxbc && entries.size != 8) return (span){0};
    for (size_t i = 0; i < entries.size; i += 8) {
        uint32_t offset = le32(entries.bytes + i + 4);
        span leaf = slice(resources, offset, 16);
        if (!leaf.bytes || (offset & RESOURCE_DIRECTORY)) continue;
        span code = pe_data(file, sections, le32(leaf.bytes), le32(leaf.bytes + 4));
        if (code.size < 20 || code.size % 4 || (uintptr_t)code.bytes % 4) continue;
        if (dxbc ? code.size >= 32 && code.size <= (1u << 20) && !memcmp(code.bytes, "DXBC", 4)
                 : le32(code.bytes) == 0x07230203u) return code;
    }
    return (span){0};
}

static int shader_resources(const void *data, size_t size, unsigned offset, int dxbc, lsfg_shader *shaders) {
    unsigned count = dxbc ? LSFG4_COUNT : LSFG_SHADER_COUNT;
    memset(shaders, 0, count * sizeof *shaders);
    span file = {data, size};
    if (!data || size < 64 || size > LSFG_DLL_MAX_SIZE || le16(file.bytes) != 0x5a4d) return 0;
    size_t pe = le32(file.bytes + 60);
    span header = slice(file, pe, 24);
    if (!header.bytes || le32(header.bytes) != 0x4550) return 0;
    size_t optional_size = le16(header.bytes + 20);
    span optional = slice(file, pe + 24, optional_size);
    if (optional.size < 2) return 0;
    uint16_t magic = le16(optional.bytes);
    size_t directories = magic == 0x10b ? 96 : magic == 0x20b ? 112 : 0;
    if (!directories || optional.size < directories + 24 || le32(optional.bytes + directories - 4) < 3) return 0;
    span sections = slice(file, pe + 24 + optional_size, (size_t)le16(header.bytes + 6) * 40);
    const uint8_t *resource_directory = optional.bytes + directories + 16;
    span resources = pe_data(file, sections, le32(resource_directory), le32(resource_directory + 4));
    uint32_t raw_data;
    if (!resource_dir(resources, 0, 10, &raw_data)) return 0;   // RT_RCDATA

    lsfg_shader found[LSFG4_COUNT] = {0};
    span entries = resource_entries(resources, raw_data);
    for (size_t pos = 0; pos < entries.size; pos += 8) {
        uint32_t id = le32(entries.bytes + pos) - offset;
        uint32_t dir = le32(entries.bytes + pos + 4);
        unsigned i = dxbc ? id - LSFG4_FIRST : id == 255 || id == 256 ? id - 255 : id >= 280 ? id - 278 : count;
        if (i >= count) continue;
        if (found[i].words || !(dir & RESOURCE_DIRECTORY)) return 0;
        span code = resource_shader(file, sections, resources, dir & ~RESOURCE_DIRECTORY, dxbc);
        if (!code.bytes) return 0;
        found[i] = (lsfg_shader){(const uint32_t *)code.bytes, code.size};
    }
    for (unsigned i = 0; i < count; ++i) if (!found[i].words) return 0;
    memcpy(shaders, found, count * sizeof *found);
    return 1;
}

int lsfg_dll_shaders(const void *data, size_t size, unsigned offset, lsfg_shader shaders[LSFG_SHADER_COUNT]) {
    return shader_resources(data, size, offset, 0, shaders);
}

int lsfg_dll_dxbc(const void *data, size_t size, lsfg_shader shaders[LSFG4_COUNT]) {
    if (!shader_resources(data, size, 0, 1, shaders)) return 0;
    // BananaNative ef75d81e: LE32 length and bytes, ascending resource ID. PE metadata may change.
    static const uint8_t known[32] = {
        0x35,0x14,0xa3,0xdb,0x9a,0xf6,0xe1,0x82,0x75,0x76,0x0f,0xe1,0x50,0x42,0x3f,0x19,
        0x09,0x13,0x78,0x24,0x45,0xcc,0x13,0xe6,0xcb,0xba,0x94,0x98,0xde,0x35,0x98,0x05
    };
    uint8_t hash[32];
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    for (unsigned i = 0; i < LSFG4_COUNT; ++i) {
        uint32_t n = (uint32_t)shaders[i].size;
        CC_SHA256_Update(&ctx, &n, sizeof n);
        CC_SHA256_Update(&ctx, shaders[i].words, n);
    }
    CC_SHA256_Final(hash, &ctx);
    if (!memcmp(hash, known, sizeof hash)) return 1;
    memset(shaders, 0, LSFG4_COUNT * sizeof *shaders);
    return 0;
}
