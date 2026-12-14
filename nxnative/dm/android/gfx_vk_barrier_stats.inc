// DM_VK_BARRIER_STATS=1. Count adjacent committed passes, not permission to
// remove a barrier: other buffer/transfer dependencies still need checking.
// Keep snapshots, not pointers to images which the next lookup might retire.
enum { BS_CANDIDATE, BS_BOUNDARY, BS_UNKNOWN, BS_ALIAS, BS_DEPTH, BS_STORAGE, BS_FEEDBACK, BS_WAW, BS_RAW, BS_WAR, BS_COUNT };
enum { BS_READS = 64 };
typedef struct {
    uint64_t epoch, dispatches;
    VkCommandBuffer cb;
    stimg_t writes[8], reads[BS_READS];
    int nw, nr, reject;
} pass_access;
static pass_access bs_prev, bs_cur;
static uint64_t bs_counts[BS_COUNT];

static int bs_overlap(stimg_t a, stimg_t b) {
    if (a.pool != b.pool) return 0;
    return a.off <= b.off ? b.off - a.off < a.size : a.off - b.off < b.size;
}
static void bs_add(pass_access *p, const vkimg_t *im, int write) {
    if (p->reject) return;
    if (!im || !im->pool || im->size <= 0 || im->off < 0 || im->pkg_sparse || im->bc_of || im->d > 1) { p->reject = BS_UNKNOWN; return; }
    if (im->novl || (im->family_formats & (im->family_formats - 1))) { p->reject = BS_ALIAS; return; }
    stimg_t a = {im->pool, im->off, im->size};
    // Whole allocation, even for distinct mips or layers.
    for (int j = 0; j < p->nw; j++) if (bs_overlap(a, p->writes[j])) { p->reject = write ? BS_ALIAS : BS_FEEDBACK; return; }
    if (write) { p->writes[p->nw++] = a; return; }
    for (int j = 0; j < p->nr; j++) if (p->reads[j].pool == a.pool && p->reads[j].off == a.off && p->reads[j].size == a.size) return;
    if (p->nr == BS_READS) p->reject = BS_UNKNOWN;
    else p->reads[p->nr++] = a;
}
static int bs_reason(const pass_access *a, const pass_access *b) {
    if (a->epoch != b->epoch || a->cb != b->cb || a->dispatches != b->dispatches) return BS_BOUNDARY;
    if (b->reject || a->reject) return b->reject ? b->reject : a->reject;
    if (!a->nw || !b->nw) return BS_UNKNOWN;
    for (int i = 0; i < a->nw; i++) {
        for (int j = 0; j < b->nw; j++) if (bs_overlap(a->writes[i], b->writes[j])) return BS_WAW;
        for (int j = 0; j < b->nr; j++) if (bs_overlap(a->writes[i], b->reads[j])) return BS_RAW;
    }
    for (int i = 0; i < a->nr; i++)
        for (int j = 0; j < b->nw; j++) if (bs_overlap(a->reads[i], b->writes[j])) return BS_WAR;
    return BS_CANDIDATE;
}
static void bs_begin(void) {
    bs_cur = (pass_access){.epoch = g_set_epoch, .cb = vk_cmd(), .dispatches = g_vkst.dispatches};
    if (P_att[8].im) bs_cur.reject = BS_DEPTH;
    for (int i = 0; i < 8; i++) if (P_att[i].im) bs_add(&bs_cur, P_att[i].im, 1);
}
static void bs_draw(int discard) {
    if (g_pass_wmem || g_tf_on) bs_cur.reject = BS_STORAGE;
    for (int i = 0; i < 3 && !bs_cur.reject; i++) if (S.sh[i] && !(i == 1 && discard)) {
        if (g_fbn[i] > FB_MAX) { bs_cur.reject = BS_UNKNOWN; break; }
        for (int j = 0; j < g_fbn[i]; j++) {
            if (g_fbimg[i][j].storage) { bs_cur.reject = BS_STORAGE; break; }
            bs_add(&bs_cur, g_fbimg[i][j].im, 0);
        }
    }
}
static void bs_end(void) {
    int reason = bs_reason(&bs_prev, &bs_cur);
    bs_counts[reason]++;
    if (g_x_listpasses) VKLOG("    barrier pair candidate=%d", reason == BS_CANDIDATE);
    bs_prev = bs_cur;
}
void vk_barrier_report(void) {
    if (!g_barrier_stats) return;
    VKLOG("adjacent passes (last 600) candidate=%.0f boundary=%.0f unknown=%.0f alias=%.0f depth=%.0f storage=%.0f feedback=%.0f WAW=%.0f RAW=%.0f WAR=%.0f",
          (double)bs_counts[0], (double)bs_counts[1], (double)bs_counts[2], (double)bs_counts[3], (double)bs_counts[4],
          (double)bs_counts[5], (double)bs_counts[6], (double)bs_counts[7], (double)bs_counts[8], (double)bs_counts[9]);
    memset(bs_counts, 0, sizeof bs_counts);
}
