// Android trial for Vela's HTP v81 mlfi_fused_w8a16 graph. Recorded on the present thread.
namespace {

constexpr uint32_t fg_width=1920, fg_height=1080;
constexpr VkFormat fg_format=VK_FORMAT_R8G8B8A8_UNORM;

struct FgResource {
    VkDescriptorType type;
    VkDescriptorImageInfo image{};
    VkDescriptorBufferInfo buffer{};

    static FgResource sample(const Image &image,VkSampler sampler) {
        return {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                {sampler,image.view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL}};
    }
    static FgResource store(const Image &image) {
        return {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,{VK_NULL_HANDLE,image.view,VK_IMAGE_LAYOUT_GENERAL}};
    }
    static FgResource storage(const Runtime::Shared &buffer) {
        return {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,{}, {buffer.buffer,0,VK_WHOLE_SIZE}};
    }
};

struct FgPass {
    VkDescriptorSetLayout descriptors{};
    VkPipelineLayout layout{};
    VkPipeline pipeline{};

    void init(VkDevice device,const std::filesystem::path &path,
              std::initializer_list<VkDescriptorType> types,uint32_t constants=0) {
        VkDescriptorSetLayoutBinding bindings[6]{};
        uint32_t index=0;
        for(auto type:types) {
            bindings[index]={index,type,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
            ++index;
        }
        VkDescriptorSetLayoutCreateInfo dsl{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,nullptr,
            VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR,index,bindings};
        check(vkCreateDescriptorSetLayout(device,&dsl,nullptr,&descriptors),"FG descriptor layout");
        VkPushConstantRange range{VK_SHADER_STAGE_COMPUTE_BIT,0,constants};
        VkPipelineLayoutCreateInfo info{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,nullptr,0,
            1,&descriptors,constants ? 1u : 0u,constants ? &range : nullptr};
        check(vkCreatePipelineLayout(device,&info,nullptr,&layout),"FG pipeline layout");
        const auto spv=fsr4core::read_spirv(path);
        VkShaderModuleCreateInfo shader{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,nullptr,0,
            spv.size()*sizeof(uint32_t),spv.data()};
        VkShaderModule module{};
        check(vkCreateShaderModule(device,&shader,nullptr,&module),"FG shader module");
        VkComputePipelineCreateInfo p{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        p.stage={VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,
                 VK_SHADER_STAGE_COMPUTE_BIT,module,"main",nullptr};
        p.layout=layout;
        auto result=vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&p,nullptr,&pipeline);
        vkDestroyShaderModule(device,module,nullptr);
        check(result,"FG compute pipeline");
    }

    void record(VkCommandBuffer cb,uint32_t width,uint32_t height,
                std::initializer_list<FgResource> resources,
                const void *constants=nullptr,uint32_t size=0) const {
        VkWriteDescriptorSet writes[6]{};
        uint32_t index=0;
        for(const auto &r:resources) {
            writes[index]={VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,nullptr,VK_NULL_HANDLE,index,0,1,
                           r.type,&r.image,&r.buffer,nullptr};
            ++index;
        }
        vkCmdBindPipeline(cb,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline);
        vkCmdPushDescriptorSetKHR(cb,VK_PIPELINE_BIND_POINT_COMPUTE,layout,0,index,writes);
        if(size) vkCmdPushConstants(cb,layout,VK_SHADER_STAGE_COMPUTE_BIT,0,size,constants);
        vkCmdDispatch(cb,(width+15)/16,(height+15)/16,1);
    }
};

struct Framegen {
    Runtime &sr;
    std::vector<uint8_t> model;
    QnnSystemContext_Handle_t metadata{};
    Qnn_ContextHandle_t context{};
    Qnn_GraphHandle_t graph{};
    Qnn_Tensor_t input{}, outputs[3]{};
    Runtime::Shared packed, flow_words, weights_words, cut_value;
    Image history[2], flow, weights, midpoint;
    FgPass pack, decode_flow, decode_weights, warp;
    VkSampler sampler{};
    VkCommandPool pool{};
    VkCommandBuffer cb{};
    VkFence fence{};
    uint64_t previous_ticket{};
    uint32_t input_width{},input_height{};
    bool pending{}, midpoint_written{};

    explicit Framegen(Runtime &runtime):sr(runtime) {}

    void register_tensor(Qnn_Tensor_t &tensor,Runtime::Shared &shared,
                         const char *name,const std::array<uint32_t,4> &shape) {
        if(tensor.version!=QNN_TENSOR_VERSION_2 || !tensor.v2.name || std::strcmp(tensor.v2.name,name) ||
           tensor.v2.dataType!=QNN_DATATYPE_FLOAT_16 || tensor.v2.rank!=shape.size() ||
           std::memcmp(tensor.v2.dimensions,shape.data(),sizeof(shape)))
            throw std::runtime_error(std::string("unexpected FSR4 FG tensor ")+name);
        uint32_t bytes=2;
        for(uint32_t dimension:shape) bytes*=dimension;
        const auto alloc_size=(bytes+65535u)&~65535u;
        shared.ptr=sr.alloc(25,1,alloc_size);
        int fd=shared.ptr ? sr.fd_of(shared.ptr) : -1;
        if(fd<0) throw std::runtime_error("FG rpcmem allocation");
        if(bytes>=4) sr.import(shared,fd,bytes);
        QnnMemHtp_Descriptor_t htp_mem{};
        htp_mem.type=QNN_HTP_MEM_SHARED_BUFFER;
        htp_mem.size=alloc_size;
        htp_mem.sharedBufferConfig.fd=fd;
        Qnn_MemDescriptor_t desc=QNN_MEM_DESCRIPTOR_INIT;
        desc.memShape={tensor.v2.rank,tensor.v2.dimensions,nullptr};
        desc.dataType=tensor.v2.dataType;
        desc.memType=QNN_MEM_TYPE_CUSTOM;
        desc.customInfo=&htp_mem;
        Qnn_MemHandle_t handle{};
        QCHECK(sr.q.memRegister(context,&desc,1,&handle));
        tensor.v2.memType=QNN_TENSORMEMTYPE_MEMHANDLE;
        tensor.v2.memHandle=handle;
    }

    void open_graph(const std::filesystem::path &path) {
        model=fsr4core::read_bytes(path);
        std::lock_guard lock(sr.htp);
        QCHECK(sr.system.systemContextCreate(&metadata));
        const QnnSystemContext_BinaryInfo_t *info{};
        Qnn_ContextBinarySize_t metadata_size{};
        QCHECK(sr.system.systemContextGetBinaryInfo(metadata,model.data(),model.size(),&info,&metadata_size));
        if(!info || info->version!=QNN_SYSTEM_CONTEXT_BINARY_INFO_VERSION_3 ||
           info->contextBinaryInfoV3.numGraphs!=1) throw std::runtime_error("unexpected FSR4 FG context");
        const auto &g=info->contextBinaryInfoV3.graphs[0];
        if(g.version!=QNN_SYSTEM_CONTEXT_GRAPH_INFO_VERSION_3 || g.graphInfoV3.numGraphInputs!=1 ||
           g.graphInfoV3.numGraphOutputs!=3 || !g.graphInfoV3.graphName)
            throw std::runtime_error("unexpected FSR4 FG graph");
        const std::string_view name=g.graphInfoV3.graphName;
        uint32_t weights_height;
        if(name=="mlfi_fused_320_w8a8") {
            input_width=320;
            input_height=weights_height=180;
        } else if(name=="mlfi_fused_w8a16") {
            input_width=480;
            input_height=270;
            weights_height=272;
        } else throw std::runtime_error("unsupported FSR4 FG graph name");
        QCHECK(sr.q.contextCreateFromBinary(sr.backend_handle,sr.device_handle,nullptr,
                                           model.data(),model.size(),&context,nullptr));
        QCHECK(sr.q.graphRetrieve(context,g.graphInfoV3.graphName,&graph));
        input=g.graphInfoV3.graphInputs[0];
        std::copy_n(g.graphInfoV3.graphOutputs,3,outputs);
        register_tensor(input,packed,"img01",{1,input_height,input_width,6});
        register_tensor(outputs[0],flow_words,"flow_px",{1,135,240,4});
        register_tensor(outputs[1],cut_value,"mean_dy",{1,1,1,1});
        register_tensor(outputs[2],weights_words,"weights5",{1,weights_height,input_width,5});
    }

    void init(bool concurrent) {
        const auto path=sr.capture_root/"fg";
        open_graph(path/"mlfi_fused.bin");
        constexpr auto sample=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        constexpr auto buffer=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        constexpr auto store=VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        pack.init(sr.dev,path/"pack_mlfi_fused.spv",{sample,sample,buffer},2*sizeof(uint32_t));
        decode_flow.init(sr.dev,path/"decode_mlfi_s1.spv",{buffer,store});
        decode_weights.init(sr.dev,path/"decode_mlfi_s3.spv",{buffer,store},2*sizeof(int32_t));
        warp.init(sr.dev,path/"warp_mlfi.spv",{sample,sample,sample,sample,store,sample},5*sizeof(uint32_t));
        VkSamplerCreateInfo sampler_info{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        sampler_info.minFilter=sampler_info.magFilter=VK_FILTER_LINEAR;
        sampler_info.addressModeU=sampler_info.addressModeV=sampler_info.addressModeW=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(sr.dev,&sampler_info,nullptr,&sampler),"FG sampler");
        for(auto &image:history)
            image=fsr4core::create_image(sr.pd,sr.dev,fg_width,fg_height,fg_format,
                        VK_IMAGE_USAGE_TRANSFER_DST_BIT|VK_IMAGE_USAGE_SAMPLED_BIT);
        flow=fsr4core::create_image(sr.pd,sr.dev,240,135,VK_FORMAT_R16G16B16A16_SFLOAT,
                                   VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_SAMPLED_BIT);
        weights=fsr4core::create_image(sr.pd,sr.dev,input_width,input_height,VK_FORMAT_R16G16B16A16_SFLOAT,
                                      VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_SAMPLED_BIT);
        midpoint=fsr4core::create_image(sr.pd,sr.dev,fg_width,fg_height,fg_format,
                                       VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT|
                                       VK_IMAGE_USAGE_SAMPLED_BIT);
        VkCommandPoolCreateInfo pool_info{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,nullptr,
            VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,sr.family};
        check(vkCreateCommandPool(sr.dev,&pool_info,nullptr,&pool),"FG command pool");
        VkCommandBufferAllocateInfo cmd_info{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,nullptr,
            pool,VK_COMMAND_BUFFER_LEVEL_PRIMARY,1};
        check(vkAllocateCommandBuffers(sr.dev,&cmd_info,&cb),"FG command buffer");
        VkFenceCreateInfo fence_info{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        check(vkCreateFence(sr.dev,&fence_info,nullptr,&fence),"FG fence");
        sr.htp_concurrent.store(concurrent);
        log(("FSR4 frame generation: loaded Vela HTP v81 fused network, " + std::to_string(input_width) +
             "x" + std::to_string(input_height) + (concurrent ? ", concurrent dispatch" : ", serial dispatch")).c_str());
    }

    void ownership(const Runtime::Shared &tensor,VkAccessFlags access,bool enter) {
        VkBufferMemoryBarrier barrier{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER};
        barrier.srcAccessMask=enter ? 0 : access;
        barrier.dstAccessMask=enter ? access : 0;
        barrier.srcQueueFamilyIndex=enter ? VK_QUEUE_FAMILY_FOREIGN_EXT : sr.family;
        barrier.dstQueueFamilyIndex=enter ? sr.family : VK_QUEUE_FAMILY_FOREIGN_EXT;
        barrier.buffer=tensor.buffer;
        barrier.size=VK_WHOLE_SIZE;
        vkCmdPipelineBarrier(cb,enter ? VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT : VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                             enter ? VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT : VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                             0,0,nullptr,1,&barrier,0,nullptr);
    }

    void transition(const Image &image,VkImageLayout before,VkImageLayout after) {
        sr.image_barrier(cb,image.image,VK_IMAGE_ASPECT_COLOR_BIT,before,after);
    }

    void wait() {
        if(!pending) return;
        check(vkWaitForFences(sr.dev,1,&fence,VK_TRUE,1000000000ull),"FG GPU fence");
        pending=false;
    }

    void begin() {
        wait();
        check(vkResetCommandBuffer(cb,0),"FG reset command buffer");
        VkCommandBufferBeginInfo begin_info{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,nullptr,
            VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
        check(vkBeginCommandBuffer(cb,&begin_info),"FG begin");
    }

    void send(FsrFgSubmit submit) {
        check(vkEndCommandBuffer(cb),"FG end");
        check(vkResetFences(sr.dev,1,&fence),"FG reset fence");
        check(submit(cb,fence),"FG queue submit");
        pending=true;
    }

    void record(const FsrFgInput &frame,FsrFgSubmit submit,FsrFgOutput &out) {
        const bool concurrent=frame.concurrent!=0;
        if(sr.htp_concurrent.exchange(concurrent)!=concurrent)
            log(concurrent ? "FSR4 frame generation: concurrent dispatch" : "FSR4 frame generation: serial dispatch");
        const auto start=Clock::now();
        const bool pair=frame.interpolate && previous_ticket && frame.ticket==previous_ticket+1;
        const auto &current=history[frame.ticket%2];
        const auto &previous=history[(frame.ticket+1)%2];
        const auto c=VK_IMAGE_ASPECT_COLOR_BIT;
        constexpr auto general=VK_IMAGE_LAYOUT_GENERAL;
        constexpr auto read=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        begin();
        sr.image_barrier(cb,frame.source,c,general,general);
        transition(current,VK_IMAGE_LAYOUT_UNDEFINED,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
        VkImageBlit blit{{c,0,0,1},{frame.crop[0],frame.crop[1]},{c,0,0,1},{{0,0,0},{fg_width,fg_height,1}}};
        vkCmdBlitImage(cb,frame.source,general,current.image,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,1,&blit,VK_FILTER_NEAREST);
        transition(current,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,read);
        if(pair) {
            const uint32_t extent[]{input_width,input_height};
            ownership(packed,VK_ACCESS_SHADER_WRITE_BIT,true);
            pack.record(cb,input_width,input_height,{FgResource::sample(previous,sampler),FgResource::sample(current,sampler),
                        FgResource::storage(packed)},extent,sizeof(extent));
            ownership(packed,VK_ACCESS_SHADER_WRITE_BIT,false);
        }
        send(submit);
        previous_ticket=frame.ticket;
        if(!pair) return;
        wait();
        out.pack_ms=Runtime::elapsed(start);
        {
            std::unique_lock serial_lock(sr.htp,std::defer_lock);
            std::shared_lock concurrent_lock(sr.htp,std::defer_lock);
            if(concurrent) concurrent_lock.lock();
            else {
                // Give the current upscale a bounded head start with the smaller graph.
                const auto queue_start=Clock::now();
                const bool ready=input_width==320 ? serial_lock.try_lock_for(std::chrono::milliseconds(8)) : serial_lock.try_lock();
                out.htp_queue_ms=Runtime::elapsed(queue_start);
                if(!ready) { out.busy=1; return; }
            }
            const auto htp_start=Clock::now();
            sr.execute_graph(Runtime::HtpClient::FrameGeneration,graph,&input,outputs,3);
            out.htp_ms=Runtime::elapsed(htp_start);
        }
        out.htp_overlaps=sr.htp_overlaps.load();

        begin();
        ownership(flow_words,VK_ACCESS_SHADER_READ_BIT,true);
        ownership(weights_words,VK_ACCESS_SHADER_READ_BIT,true);
        transition(flow,VK_IMAGE_LAYOUT_UNDEFINED,general);
        transition(weights,VK_IMAGE_LAYOUT_UNDEFINED,general);
        decode_flow.record(cb,240,135,{FgResource::storage(flow_words),FgResource::store(flow)});
        const uint32_t weight_size[]{input_width,input_height};
        decode_weights.record(cb,input_width/2,input_height,{FgResource::storage(weights_words),FgResource::store(weights)},
                              weight_size,sizeof(weight_size));
        ownership(flow_words,VK_ACCESS_SHADER_READ_BIT,false);
        ownership(weights_words,VK_ACCESS_SHADER_READ_BIT,false);
        transition(flow,general,read);
        transition(weights,general,read);
        transition(midpoint,midpoint_written ? general : VK_IMAGE_LAYOUT_UNDEFINED,general);
        const struct { int32_t width,height,swap_rb,flags; float t; } params{fg_width,fg_height,0,0,0.5f};
        warp.record(cb,fg_width,fg_height,{FgResource::sample(previous,sampler),FgResource::sample(current,sampler),
                    FgResource::sample(flow,sampler),FgResource::sample(weights,sampler),FgResource::store(midpoint),
                    FgResource::sample(weights,sampler)},&params,sizeof(params));
        transition(midpoint,general,general);
        send(submit);
        midpoint_written=true;
        out.image=midpoint.image;
        out.view=midpoint.view;
    }
};

} // namespace

extern "C" __attribute__((visibility("default")))
int run_game_fsr4_fg(const FsrFgInput *input,FsrFgSubmit submit,FsrFgOutput *output) {
    static Framegen *fg;
    Runtime *active=runtime.load();
    if(!active) return 1;
    try {
        if(!fg) {
            // Retain the trial's native buffers and context for this game process.
            fg=new Framegen(*active);
            fg->init(input->concurrent!=0);
        }
        fg->record(*input,submit,*output);
        return 1;
    } catch(const std::exception &error) {
        log(error.what());
        return 0;
    }
}
