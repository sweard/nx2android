// A bundle above the normal cap skips full compute prewarm. One such bundle
// repeatedly blocked replay for 146-147 ms on a single shader, while warming
// all 257 delayed graphics prewarm by seconds. Learn only slow first uses.
// This is a ranking of lookup keys, never executable code or driver data.
#include <stddef.h>
enum { CH_MAX = 16, CH_MIN_NS = 20000000 };
typedef struct { uint64_t key[3], ns; } ch_entry;
typedef struct {
    uint64_t identity;
    uint32_t version, n;
    ch_entry entry[CH_MAX];
    uint64_t digest;
} ch_record;
static ch_record ch_live, ch_boot;
static char ch_path[1024];
static int ch_limit, ch_dirty;
static void pipe_record_start(void);   // g_precq_mu held, same writer as graphics records

// Highest observed cost per (shader, unsigned views, signed views), descending.
// A warm hit must not erase its own history.
static int ch_insert(ch_record *r, const uint64_t key[3], uint64_t ns) {
    if (ns <= CH_MIN_NS || !key[0] || (key[1] & key[2])) return 0;
    unsigned i = 0;
    while (i < r->n && memcmp(r->entry[i].key, key, sizeof r->entry[i].key)) i++;
    if (i < r->n) {
        if (ns <= r->entry[i].ns) return 0;
    } else if (r->n < CH_MAX) r->n++;
    else {
        i = CH_MAX - 1;
        if (ns <= r->entry[i].ns) return 0;
    }
    while (i && ns > r->entry[i-1].ns) { r->entry[i] = r->entry[i-1]; i--; }
    r->entry[i] = (ch_entry){{key[0], key[1], key[2]}, ns};
    return 1;
}
static void ch_observe(const uint64_t key[3], uint64_t ns) {
    if (!ch_limit || ns <= CH_MIN_NS) return;
    pthread_mutex_lock(&g_precq_mu);
    if (ch_insert(&ch_live, key, ns)) {
        ch_dirty = 1;
        pipe_record_start();
        pthread_cond_signal(&g_precq_cv);
    }
    pthread_mutex_unlock(&g_precq_mu);
}
static void ch_save(ch_record *r) {   // writer thread, never holding a pipeline or queue lock
    char tmp[sizeof ch_path + 16];
    snprintf(tmp, sizeof tmp, "%s.XXXXXX", ch_path);
    r->digest = nvn_hm_hash(r, offsetof(ch_record, digest));
    int fd = mkstemp(tmp);
    if (fd < 0) { VKLOG("[RED] cannot create compute history"); return; }
    int ok = write(fd, r, sizeof *r) == (ssize_t)sizeof *r;
    if (close(fd) || !ok || rename(tmp, ch_path)) {
        unlink(tmp);
        VKLOG("[RED] cannot publish compute history");
    } else VKLOG("compute history saved: %u slow keys", r->n);
}
static int warm_identity(uint64_t *out) {
    const char *alt = getenv("DM_VK_SPV_ALT"), *build = dm_main_build(), *ver = getenv("DM_DISPLAY_VERSION");
    if ((alt && atoi(alt)) || (!*build && (!ver || !*ver))) return 0;
    VkPhysicalDeviceIDProperties ids = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES};
    VkPhysicalDeviceProperties2 props = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &ids};
    vkGetPhysicalDeviceProperties2(V.pd, &props);
    char label[256];
    int n = snprintf(label, sizeof label, "%s/%s/%s/%u/%u/%u/%u", DM_GAME_ID, build, ver ? ver : "",
                     V.props.vendorID, V.props.deviceID, V.props.driverVersion, V.props.apiVersion);
    if (n < 0 || (size_t)n + 2 * VK_UUID_SIZE > sizeof label) return 0;
    memcpy(label+n, V.props.pipelineCacheUUID, VK_UUID_SIZE);
    memcpy(label+n+VK_UUID_SIZE, ids.driverUUID, VK_UUID_SIZE);
    *out = nvn_hm_hash(label, (uint32_t)n + 2 * VK_UUID_SIZE);
    return 1;
}
static uint64_t ch_budget;
static void ch_init(void) {
    const char *e = getenv("DM_VK_COMPUTE_WARM_TOP"), *root = getenv("DM_ROOT");
    if (!root || !*root || getenv("DM_VK_NOPREWARM")) return;
    char *end;
    const char *ms = getenv("DM_VK_COMPUTE_BUDGET_MS");
    long budget = strtol(ms ? ms : "250", &end, 10);
    ch_budget = !*end && budget > 0 && budget <= 5000 ? (uint64_t)budget * 1000000 : 0;
    if (!e && ch_budget) e = "8";
    if (!e || !*e) return;
    long limit = strtol(e, &end, 10);
    uint64_t id;
    if (*end || limit <= 0 || !warm_identity(&id)) return;
    int n = snprintf(ch_path, sizeof ch_path, "%s/vk_compute_%016llx.bin", root, (unsigned long long)id);
    if (n < 0 || (size_t)n >= sizeof ch_path) return;
    ch_limit = limit > CH_MAX ? CH_MAX : (int)limit;
    ch_live = (ch_record){.identity=id, .version=1};
    FILE *f = fopen(ch_path, "rb");
    if (f) {
        ch_record r;
        int valid = fread(&r, sizeof r, 1, f) == 1 && fgetc(f) == EOF && !ferror(f) &&
            r.identity == id && r.version == 1 && r.n <= CH_MAX && r.digest == nvn_hm_hash(&r, offsetof(ch_record, digest));
        fclose(f);
        if (valid) for (unsigned i=0; i<r.n; i++) ch_insert(&ch_live, r.entry[i].key, r.entry[i].ns);
        else VKLOG("[RED] ignoring invalid compute history");
    }
    ch_boot = ch_live;   // immutable for the worker, even if replay discovers a more expensive key
    VKLOG("compute history: %u keys, limit %d", ch_boot.n, ch_limit);
}
