#include "zstddeclib.c"
#include "nx2a_zstd.h"

uint64_t dm_xxh64(const void *data, size_t size) {
    return XXH64(data, size, 0);
}
