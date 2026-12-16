// Hashes rank existing keys only, never reconstruct or replace a pipeline.
enum { GH_MAX = 128 };
typedef struct { uint64_t hash, ns, samples; } gh_entry;
typedef struct {
    uint64_t identity;
    uint32_t version, n;
    gh_entry rows[GH_MAX];
    uint64_t digest;
} gh_record;
static gh_record gh_live;
static char gh_path[1024];
static int gh_dirty;
static uint64_t gh_score(gh_entry e) {
    uint64_t cost = e.ns > 60000000000ull ? 60000000000ull : e.ns;
    return cost * (64 + (e.samples > 64 ? 64 : e.samples));
}
static int gh_insert(gh_record *r, uint64_t hash, uint64_t ns) {
    unsigned i = 0;
    gh_entry *rows = r->rows;
    while (i < r->n && rows[i].hash != hash) i++;
    if (i == r->n) {
        if (ns < CH_MIN_NS) return 0;
        if (i == GH_MAX) {
            i = 0;
            for (unsigned j = 1; j < GH_MAX; ++j) if (gh_score(rows[j]) < gh_score(rows[i])) i = j;
            if (gh_score(rows[i]) >= gh_score((gh_entry){hash, ns, 0})) return 0;
        } else r->n++;
        rows[i] = (gh_entry){hash, ns, 0};
    } else if (ns) {
        if (ns <= rows[i].ns) return 0;
        rows[i].ns = ns;
    } else {
        if (rows[i].samples >= 64) return 0;
        uint64_t count = ++rows[i].samples;
        if (count & (count-1)) return 0;
    }
    return 1;
}
static void gh_note(const pkey *k, uint64_t ns) {
    if (ns && ns < CH_MIN_NS) return;
    uint64_t hash = nvn_hm_hash(k, sizeof *k);
    pthread_mutex_lock(&g_precq_mu);
    if (gh_insert(&gh_live,hash,ns)) {
        gh_dirty = 1;
        pipe_record_start();
        pthread_cond_signal(&g_precq_cv);
    }
    pthread_mutex_unlock(&g_precq_mu);
}
static void gh_save(gh_record *r) {
    char tmp[sizeof gh_path + 16];
    snprintf(tmp, sizeof tmp, "%s.XXXXXX", gh_path);
    r->digest = nvn_hm_hash(r, offsetof(gh_record, digest));
    int fd = mkstemp(tmp);
    if (fd < 0) { VKLOG("[RED] cannot create graphics history"); return; }
    int ok = write(fd, r, sizeof *r) == (ssize_t)sizeof *r;
    if (close(fd) || !ok || rename(tmp, gh_path)) {
        unlink(tmp);
        VKLOG("[RED] cannot publish graphics history");
    }
}
typedef struct { size_t index; uint64_t score; } gh_rank;
static int gh_order(const void *a, const void *b) {
    const gh_rank *x = a, *y = b;
    if (x->score != y->score) return x->score > y->score ? -1 : 1;
    return (x->index > y->index) - (x->index < y->index);
}
static void gh_init(const char *root, pkey *keys, size_t n) {
    const char *e = getenv("DM_VK_WARM_RANK");
    uint64_t id;
    if ((e && atoi(e) != 1) || !*root || getenv("DM_VK_NOPREWARM") || !warm_identity(&id)) return;
    int len = snprintf(gh_path, sizeof gh_path, "%s/vk_graphics_%016llx.bin", root, (unsigned long long)id);
    if (len < 0 || (size_t)len >= sizeof gh_path) return;
    gh_on = 1;
    gh_live = (gh_record){.identity=id, .version=1};
    FILE *f = fopen(gh_path, "rb");
    if (!f) return;
    gh_record r;
    int valid = fread(&r,sizeof r,1,f)==1 && fgetc(f)==EOF && !ferror(f) &&
        r.identity == id && r.version == 1 && r.n <= GH_MAX && r.digest == nvn_hm_hash(&r, offsetof(gh_record, digest));
    fclose(f);
    if (!valid) { VKLOG("[RED] ignoring invalid graphics history"); return; }
    gh_live = r;
    if (!r.n || n < 2 || n > SIZE_MAX / sizeof(gh_rank)) return;
    gh_rank *order = calloc(n, sizeof *order);
    if (!order) return;
    unsigned hits = 0;
    for (size_t i=0; i<n; i++) {
        uint64_t hash = nvn_hm_hash(&keys[i], sizeof *keys);
        order[i].index = i;
        for (unsigned j=0; j<r.n; j++) if (r.rows[j].hash == hash) {
            order[i].score = gh_score(r.rows[j]); hits++; break;
        }
    }
    qsort(order, n, sizeof *order, gh_order);
    // Apply cycles in place. Leave the PPE4 file in its original order.
    for (size_t i=0; i<n; i++) if (order[i].index != i) {
        pkey tmp = keys[i]; size_t j=i;
        while (order[j].index != i) {
            size_t next = order[j].index;
            keys[j] = keys[next]; order[j].index=j; j=next;
        }
        keys[j]=tmp; order[j].index=j;
    }
    free(order);
    VKLOG("graphics history: ranked %u of %zu pipelines", hits, n);
}
