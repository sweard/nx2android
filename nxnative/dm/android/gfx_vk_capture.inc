// A producer can offer a complete, ordinary render pass to the recorder.
// Reuse the queue's deep copies. Do not keep a pointer into the replay state
// or let a partial pass survive a drain (including a direct driver call).
enum { SEC_BYTES = 2<<20, SEC_LANES = 4, SEC_SLOTS = 8, SEC_PER_LANE = 64, SEC_CHUNKS = 128 };
typedef struct {
    unsigned bytes, slot, draws, complete, chunks, cut[SEC_CHUNKS], grain;
} sec_pass;
int vk_secondary;
static unsigned sec_lanes;
static int sec_auto;
static _Atomic unsigned sec_grain;
static _Thread_local struct {
    VkCommandBuffer cb;
    unsigned slot;
    sec_pass *p;
} capture;
static struct { _Atomic uint64_t passes, buffers, inline_passes, failures, ns; } sec_counts;

void vk_secondary_begin(VkCommandBuffer cb) {
    if (!capture.p && !(capture.p = malloc(SEC_BYTES + sizeof(sec_pass)))) return;
    capture.cb = cb;
    *capture.p = (sec_pass){.slot = capture.slot, .grain = atomic_load(&sec_grain), .chunks = 1};
}
// A cut is followed by a fresh pipeline, dynamic state, descriptors and
// vertex/index bindings. No state is inherited from another command buffer.
int vk_secondary_cut(void) {
    if (!capture.cb) return 0;
    sec_pass *p = capture.p;
    if (sec_lanes == 1 || p->chunks >= SEC_CHUNKS || p->draws < p->grain*p->chunks) return 0;
    p->cut[p->chunks++] = p->bytes;
    return 1;
}
static void capture_flush(int complete) {
    if (!capture.cb) return;
    sec_pass *p = capture.p;
    VkCommandBuffer cb = capture.cb;
    capture.cb = NULL;
    if (!p->bytes) return;
    p->complete = complete;
    size_t size = sizeof *p + p->bytes;
    void *dst = ring_begin(OP_PASS, cb, size);   // bounded below RING / 4
    memcpy(dst, p, size);
    ring_end(dst);
}
static int secondary_op(uint32_t op) {
    switch (op) {
    case OP_DB: case OP_vkCmdBindPipeline: case OP_vkCmdBindDescriptorSets:
    case OP_vkCmdBindVertexBuffers: case OP_vkCmdBindIndexBuffer:
    case OP_vkCmdSetViewport: case OP_vkCmdSetScissor: case OP_vkCmdSetBlendConstants:
    case OP_vkCmdSetStencilReference: case OP_vkCmdSetStencilCompareMask: case OP_vkCmdSetStencilWriteMask:
    case OP_vkCmdSetDepthBias: case OP_vkCmdSetLineWidth:
    case OP_vkCmdDraw: case OP_vkCmdDrawIndexed: case OP_vkCmdDrawIndirect: case OP_vkCmdDrawIndexedIndirect:
    case OP_vkCmdDrawIndirectCount: case OP_vkCmdDrawIndexedIndirectCount:
    case OP_vkCmdClearAttachments: case OP_vkCmdEndRenderPass: return 1;
    default: return 0;   // queries, feedback, push constants, transfers and new opcodes stay inline
    }
}
static void *rec_begin(uint32_t op, VkCommandBuffer cb, size_t n) {
    if (vk_secondary && capture.cb) {
        sec_pass *p = capture.p;
        size_t bytes = (sizeof(rec_hdr)+n+15) & ~(size_t)15;
        if (cb == capture.cb && bytes <= SEC_BYTES-p->bytes &&
            (p->bytes ? secondary_op(op) : op == OP_vkCmdBeginRenderPass)) {
            rec_hdr *h = (void *)((uint8_t *)(p+1) + p->bytes);
            *h = (rec_hdr){op, (uint32_t)bytes, cb};
            return h+1;
        }
        capture_flush(0);
    }
    return ring_begin(op, cb, n);
}
static void rec_end(void *payload) {
    if (!vk_secondary || !capture.cb) { ring_end(payload); return; }
    rec_hdr *h = (rec_hdr *)payload-1;
    capture.p->bytes += h->size;
    switch (h->op) {
    case OP_vkCmdDraw: case OP_vkCmdDrawIndexed: case OP_vkCmdDrawIndirect: case OP_vkCmdDrawIndexedIndirect:
    case OP_vkCmdDrawIndirectCount: case OP_vkCmdDrawIndexedIndirectCount: capture.p->draws++; break;
    case OP_vkCmdEndRenderPass: capture_flush(1); break;
    }
}
