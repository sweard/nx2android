// Build with BananaNative's bridge in one translation unit. Share its Vulkan
// dispatch, DMA-BUF allocator, HTP device, power policy and execution gate.
#include "bridge.cpp"

namespace {

// SDR Balanced, from Vela v0.32.1 npu-layer/npusr. The caller owns the
// 1080p output. Only real frames enter the two temporal histories.
struct Universal : Framegen {
    static constexpr auto read = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    static constexpr auto write = VK_IMAGE_LAYOUT_GENERAL;
    static constexpr auto tex = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    static constexpr auto dst = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
    static constexpr auto buf = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    FgPass pack, down, coarse, cand, fine, lk, resolve;
    Image luma[2][5]{}, motion[2][5]{}, accumulation[2]{};
    bool d2s3, prior{};
    unsigned parity{};

    Universal(Runtime &r, bool from720):Framegen(r), d2s3(from720) {}
    ~Universal() {
        for (auto *p : {&pack, &down, &coarse, &cand, &fine, &lk, &resolve}) p->destroy(sr.dev);
        for (auto &bank : luma) for (auto &im : bank) fsr4core::destroy_image(sr.dev, im);
        for (auto &bank : motion) for (auto &im : bank) fsr4core::destroy_image(sr.dev, im);
        for (auto &im : accumulation) fsr4core::destroy_image(sr.dev, im);
    }

    void model_init(const std::filesystem::path &dir) {
        const char *name = d2s3 ? "cunny4x32_m15x_720_d2s3" : "cunny_4x32_540_d2s2";
        // The Android inference runtime lacks the graph compiler (libQnnHtpPrepare).
        // Keep the binary and its QNN metadata alive while the registered tensors refer to them.
        model = fsr4core::read_bytes(dir/(std::string(name)+".bin"));
        std::lock_guard lock(sr.htp.gate);
        QCHECK(sr.system.systemContextCreate(&metadata));
        const QnnSystemContext_BinaryInfo_t *info{};
        Qnn_ContextBinarySize_t size{};
        QCHECK(sr.system.systemContextGetBinaryInfo(metadata,model.data(),model.size(),&info,&size));
        if (!info || info->version!=QNN_SYSTEM_CONTEXT_BINARY_INFO_VERSION_3 ||
            info->contextBinaryInfoV3.numGraphs!=1) throw std::runtime_error("unexpected CuNNy context");
        const auto &g=info->contextBinaryInfoV3.graphs[0];
        if (g.version!=QNN_SYSTEM_CONTEXT_GRAPH_INFO_VERSION_3 || !g.graphInfoV3.graphName ||
            std::strcmp(g.graphInfoV3.graphName,name) || g.graphInfoV3.numGraphInputs!=1 ||
            g.graphInfoV3.numGraphOutputs!=1) throw std::runtime_error("unexpected CuNNy graph");
        QCHECK(sr.q.contextCreateFromBinary(sr.backend_handle,sr.device_handle,nullptr,
                                            model.data(),model.size(),&context,nullptr));
        QCHECK(sr.q.graphRetrieve(context,name,&graph));
        input=g.graphInfoV3.graphInputs[0];
        outputs[0]=g.graphInfoV3.graphOutputs[0];
        using Shape = std::array<uint32_t,4>;
        register_tensor(input, packed, "x64", d2s3 ? Shape{1,180,320,64} : Shape{1,135,240,64}, QNN_DATATYPE_UFIXED_POINT_8);
        register_tensor(outputs[0], flow_words, "y", d2s3 ? Shape{1,360,640,32} : Shape{1,540,960,16}, QNN_DATATYPE_UFIXED_POINT_8);
        log(name);
    }

    void setup() {
        auto dir = sr.capture_root/"sr";
        model_init(dir);
        auto dev = sr.dev;
        VkCommandPoolCreateInfo pool_info{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,nullptr,
            VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,sr.family};
        check(vkCreateCommandPool(dev,&pool_info,nullptr,&pool),"SR command pool");
        VkCommandBufferAllocateInfo cmd{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,nullptr,pool,VK_COMMAND_BUFFER_LEVEL_PRIMARY,1};
        check(vkAllocateCommandBuffers(dev,&cmd,&cb),"SR command buffer");
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        check(vkCreateFence(dev,&fi,nullptr,&fence),"SR fence");
        VkSamplerCreateInfo si{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        si.minFilter = si.magFilter = VK_FILTER_LINEAR;
        si.addressModeU = si.addressModeV = si.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(dev,&si,nullptr,&sampler),"SR sampler");

        pack.init(dev, dir/"pack_s2d4_fast.spv", {tex,buf,dst,tex}, 12);
        down.init(dev, dir/"pyr_down.spv", {tex,dst,dst,dst,dst}, 16);
        coarse.init(dev, dir/"flow_coarse.spv", {tex,tex,tex,dst}, 24);
        cand.init(dev, dir/"flow_cand.spv", {tex,tex,tex,dst}, 16);
        fine.init(dev, dir/"flow_cand_fast.spv", {tex,tex,tex,dst}, 16);
        lk.init(dev, dir/"flow_lk_iter.spv", {tex,tex,tex,dst}, 24);
        resolve.init(dev, dir/(d2s3 ? "unpack_temporal_d2s3.spv" : "unpack_temporal_d2s2.spv"),
                     {buf,tex,tex,dst,dst,tex}, 40);
        for (auto *p : {&pack, &down, &coarse, &cand, &fine, &lk, &resolve}) p->group_height = 8;
        constexpr auto rw = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_STORAGE_BIT;
        history[0] = fsr4core::create_image(sr.pd,dev,d2s3 ? 1280 : 960,d2s3 ? 720 : 540,fg_format,
                                           VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT);
        for (int i=0; i<2; ++i) {
            accumulation[i] = fsr4core::create_image(sr.pd,dev,1920,1080,VK_FORMAT_A2B10G10R10_UNORM_PACK32,rw);
            uint32_t w = d2s3 ? 320 : 480, h = d2s3 ? 180 : 270;
            for (int l=0; l<5; ++l) {
                luma[i][l] = fsr4core::create_image(sr.pd,dev,w,h,VK_FORMAT_R16_SFLOAT,rw);
                motion[i][l] = fsr4core::create_image(sr.pd,dev,w,h,VK_FORMAT_R16G16_SFLOAT,rw);
                w = (w+1)/2; h = (h+1)/2;
            }
        }
    }

    FgResource sample(const Image &im) { return FgResource::sample(im,sampler); }
    static FgResource store(const Image &im) { return FgResource::store(im); }
    void discard(const Image &im) { transition(im,VK_IMAGE_LAYOUT_UNDEFINED,write); }

    // Match the five-level Vela LK pyramid. FG uses L1 for its final flow,
    // otherwise refine at L0 as well. L4 keeps the previous coarse estimate.
    const Image &flow(int p, bool valid, int tier) {
        auto &cur = luma[p], &prev = luma[p^1];
        struct Size { uint32_t w,h; float iw,ih; };
        Size spd{cur[0].width,cur[0].height,1.f/cur[1].width,1.f/cur[1].height};
        for (int i=1; i<=4; ++i) discard(cur[i]);
        down.record(cb,cur[1].width,cur[1].height,{sample(cur[0]),store(cur[1]),store(cur[2]),store(cur[3]),store(cur[4])},&spd,sizeof spd);
        for (int i=1; i<=4; ++i) transition(cur[i],write,read);
        if (!valid) {
            prior = false;
            return cur[0];  // hasFlow=0, bind a valid sampled image
        }
        if (!prior) transition(motion[p^1][4],VK_IMAGE_LAYOUT_UNDEFINED,read);
        const Image *src = &motion[p^1][4];
        for (int l=4; l>=tier; --l) {
            uint32_t w=cur[l].width, h=cur[l].height;
            Size size{w,h,1.f/w,1.f/h};
            auto dispatch = [&](FgPass &pass, int bank, int flags) {
                auto &target=motion[bank][l];
                discard(target);
                struct { uint32_t w,h,rad; int flags; float iw,ih; } step{w,h,l==4 ? 3u : 2u,flags,size.iw,size.ih};
                pass.record(cb,l==4 ? 1 : w,l==4 ? 1 : h,
                    {sample(cur[l]),sample(prev[l]),sample(*src),store(target)},
                    flags<0 ? static_cast<void*>(&size) : &step, flags<0 ? sizeof size : sizeof step);
                transition(target,write,read);
                src=&target;
            };
            if (l==4) dispatch(coarse,p,(prior ? 2 : 1) | (4<<4));
            else {
                dispatch(l<=1 ? fine : cand,0,-1);
                int smooth = l<=1 ? 2 : 0;
                if (l==3 || l==tier) {
                    dispatch(lk,1,smooth);
                    dispatch(lk,0,smooth|4);
                } else dispatch(lk,1,smooth|4);
            }
        }
        prior = true;
        return *src;
    }

    void upscale(const VelaFgInput &frame, VkFormat copy, VelaFgSubmit submit, bool reset, bool fg, double &ms) {
        int p = parity;
        bool valid = !reset && previous_ticket && frame.ticket == previous_ticket+1;
        auto &src = history[0];
        begin();
        sr.image_barrier(cb,frame.source,VK_IMAGE_ASPECT_COLOR_BIT,write,write);
        transition(src,VK_IMAGE_LAYOUT_UNDEFINED,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
        copy_window(frame,copy,src);
        transition(src,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,read);
        discard(luma[p][0]);
        ownership(packed,VK_ACCESS_SHADER_WRITE_BIT,true);
        uint32_t pc[]{src.width/4,src.height/4,(d2s3 ? 1u : 2u)<<2};
        pack.record(cb,pc[0],pc[1],{sample(src),FgResource::storage(packed),store(luma[p][0]),sample(src)},pc,sizeof pc);
        ownership(packed,VK_ACCESS_SHADER_WRITE_BIT,false);
        transition(luma[p][0],write,read);
        send(submit);
        wait();
        HtpDispatch::Sample timing{};
        if (!sr.execute_graph(false,graph,&input,outputs,1,timing)) throw std::runtime_error("CuNNy busy");
        ms = timing.graph_ms;

        begin();
        auto &mv = flow(p,valid,fg ? 1 : 0);
        if (!valid) transition(accumulation[p^1],VK_IMAGE_LAYOUT_UNDEFINED,read);
        discard(accumulation[p]);
        Image target{frame.midpoint,VK_NULL_HANDLE,frame.midpoint_view,fg_format,1920,1080};
        discard(target);
        ownership(flow_words,VK_ACCESS_SHADER_READ_BIT,true);
        struct { int w,h,out_w,out_h,swap,sharp,flow,flags; float alpha,scale; } params{
            d2s3 ? 640 : 960,d2s3 ? 360 : 540,1920,1080,0,1,valid,
            valid | (p<<1) | (fg<<2) | (2<<3),0.25f,1.f};
        resolve.record(cb,params.w,params.h,{FgResource::storage(flow_words),sample(accumulation[p^1]),
                       sample(mv),store(accumulation[p]),store(target),sample(src)},&params,sizeof params);
        ownership(flow_words,VK_ACCESS_SHADER_READ_BIT,false);
        transition(accumulation[p],write,read);
        transition(target,write,write);
        send(submit);
        previous_ticket=frame.ticket;
        parity^=1;
    }
};
} // namespace

extern "C" __attribute__((visibility("default")))
int vela_universal_balanced(const VelaFgInput *frame, VkFormat copy, VelaFgSubmit submit, int reset, int fg, double *ms) {
    static Universal *active{};
    auto *state=runtime.load();
    if (!state) return 0;
    try {
        const bool from720=frame && frame->crop[1].y-frame->crop[0].y==720;
        if (active && (!frame || active->d2s3!=from720)) {
            active->wait();
            delete active;
            active=nullptr;
        }
        if (!frame) return 1;
        if (!active) {
            auto next=std::make_unique<Universal>(*state,from720);
            next->setup();
            active=next.release();
        }
        active->upscale(*frame,copy,submit,reset,fg,*ms);
        return 1;
    } catch (const std::exception &e) { log(e.what()); return 0; }
}
