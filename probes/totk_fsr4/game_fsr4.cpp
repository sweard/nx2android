#define VK_NO_PROTOTYPES
#include "game_fsr4.h"
#include <android/log.h>
#include <dlfcn.h>
#include <unistd.h>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <mutex>
#include <shared_mutex>
#include <thread>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <vector>
#include <cstring>
#include "QnnInterface.h"
#include "System/QnnSystemInterface.h"
#include "HTP/QnnHtpMem.h"

#define VKI(f) static PFN_##f f;
#define VKD(f) static PFN_##f f;
#include "vk_functions.inc"
#undef VKI
#undef VKD
#include "vendor/native/quality-context.hpp"

namespace {
using fsr4core::check;
using fsr4core::Image;
using fsr4core::Buffer;
using Clock=std::chrono::steady_clock;
constexpr uint32_t out_w=1920, out_h=1080;
constexpr size_t tensor_size=8294400;
static void log(const char *s) { __android_log_print(ANDROID_LOG_INFO,"TotkFsr4","%s",s); }

template <typename T> T sym(void *library, const char *name) {
    if (!library) throw std::runtime_error(dlerror());
    void *p=dlsym(library,name);
    if (!p) throw std::runtime_error(name);
    return reinterpret_cast<T>(p);
}
#define QCHECK(expr) do {auto rc=(expr); if(rc!=QNN_SUCCESS) throw std::runtime_error(std::string(#expr)+": "+std::to_string(rc));} while(0)

void init_vk(VkInstance instance,VkDevice device,PFN_vkGetInstanceProcAddr gipa,
             PFN_vkGetDeviceProcAddr gdpa) {
#define VKI(f) f=reinterpret_cast<PFN_##f>(gipa(instance,#f)); if (!f) throw std::runtime_error(#f);
#define VKD(f) f=reinterpret_cast<PFN_##f>(gdpa(device,#f)); if (!f) throw std::runtime_error(#f);
#include "vk_functions.inc"
#undef VKI
#undef VKD
}

struct Runtime {
    VkDevice dev{};
    VkPhysicalDevice pd{};
    uint32_t family{};
    QNN_INTERFACE_VER_TYPE q{};
    QNN_SYSTEM_INTERFACE_VER_TYPE system{};
    Qnn_BackendHandle_t backend_handle{};
    Qnn_DeviceHandle_t device_handle{};
    Qnn_ContextHandle_t ctx{};
    Qnn_GraphHandle_t graph{};
    struct Shared { VkBuffer buffer{}; VkDeviceMemory memory{}; VkDeviceAddress address{}; void *ptr{}; };
    void *(*alloc)(int,uint32_t,int){};
    int (*fd_of)(void*){};
    // Shared access allows overlap while an exclusive job waits for in-flight calls to finish.
    std::shared_timed_mutex htp;
    std::atomic<bool> htp_concurrent{false};
    enum class HtpClient : unsigned { SuperResolution=1, FrameGeneration=2 };
    std::atomic<unsigned> htp_in_flight{0};
    std::atomic<uint64_t> htp_overlaps{0};
    enum class JobState { Idle, Queued, Running, Ready, Failed };
    struct Job {
        Qnn_Tensor_t tensors[2]{};
        Shared io[2];
        VkFence fence{};
        JobState state=JobState::Idle;
        uint64_t frame{};
        double fence_ms{}, htp_ms{};
    } jobs[2];
    std::mutex job_mutex;
    std::condition_variable job_changed;
    bool worker_started{};
    int pending=-1, submitting=0;
    uint32_t last_mode{}, last_width{}, last_height{};
    uint64_t last_frame{};
    bool need_reset{};
    VkImageLayout output_layout=VK_IMAGE_LAYOUT_UNDEFINED;
    FsrStats *current_stats{};
    std::unique_ptr<fsr4core::QualityContext> core;
    uint32_t core_fast{};
    PFN_vkGetDeviceProcAddr get_device_proc_addr{};
    Image motion, output, previous_color;
    Buffer params, capture;
    std::filesystem::path capture_root;
    int capture_tag{}, capture_left{};
    VkSampler motion_sampler{};
    VkPipelineLayout motion_pl{};
    VkDescriptorSetLayout motion_dsl{};
    VkPipeline motion_pipe{};
    FsrFlush flush{};
    bool fresh=true;

    void import(Shared &s,int fd,VkDeviceSize bytes) {
        VkExternalMemoryBufferCreateInfo ext{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO};
        ext.handleTypes=VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT;
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,&ext};
        bi.size=bytes;
        bi.usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT|VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT;
        check(vkCreateBuffer(dev,&bi,nullptr,&s.buffer),"create DMA-BUF Vulkan buffer");
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(dev,s.buffer,&req);
        VkMemoryFdPropertiesKHR props{VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR};
        check(vkGetMemoryFdPropertiesKHR(dev,VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT,fd,&props),"DMA-BUF properties");
        VkImportMemoryFdInfoKHR import{VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR};
        import.handleType=VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT;
        import.fd=dup(fd);
        if(import.fd<0) throw std::runtime_error("dup DMA-BUF");
        VkMemoryAllocateFlagsInfo flags{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO,&import};
        flags.flags=VK_MEMORY_ALLOCATE_DEVICE_ADDRESS_BIT;
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,&flags};
        ai.allocationSize=req.size;
        ai.memoryTypeIndex=fsr4core::memory_type(pd,props.memoryTypeBits&req.memoryTypeBits,0);
        VkResult result=vkAllocateMemory(dev,&ai,nullptr,&s.memory);
        if(result!=VK_SUCCESS) close(import.fd);
        check(result,"import DMA-BUF");
        check(vkBindBufferMemory(dev,s.buffer,s.memory,0),"bind DMA-BUF");
        VkBufferDeviceAddressInfo address{VK_STRUCTURE_TYPE_BUFFER_DEVICE_ADDRESS_INFO};
        address.buffer=s.buffer;
        s.address=vkGetBufferDeviceAddress(dev,&address);
        if(!s.address) throw std::runtime_error("DMA-BUF has no device address");
    }

    void open_htp(const std::filesystem::path &root) {
        Dl_info di{};
        if(!dladdr(reinterpret_cast<const void *>(&log),&di) || !di.dli_fname)
            throw std::runtime_error("QNN native library directory unavailable");
        const auto libs=std::filesystem::path(di.dli_fname).parent_path().string();
        setenv("ADSP_LIBRARY_PATH",libs.c_str(),1);
        auto *rpc=dlopen("libcdsprpc.so",RTLD_NOW|RTLD_GLOBAL);
        auto init=sym<void(*)()>(rpc,"rpcmem_init");
        alloc=sym<void*(*)(int,uint32_t,int)>(rpc,"rpcmem_alloc");
        fd_of=sym<int(*)(void*)>(rpc,"rpcmem_to_fd");
        init();

        const QnnInterface_t **providers{};
        const QnnSystemInterface_t **systems{};
        uint32_t count{};
        auto *backend=dlopen("libQnnHtp.so",RTLD_NOW|RTLD_LOCAL);
        auto *libsys=dlopen("libQnnSystem.so",RTLD_NOW|RTLD_LOCAL);
        QCHECK(sym<decltype(&QnnInterface_getProviders)>(backend,"QnnInterface_getProviders")(&providers,&count));
        if(!count) throw std::runtime_error("no QNN HTP provider");
        q=providers[0]->QNN_INTERFACE_VER_NAME;
        QCHECK(sym<decltype(&QnnSystemInterface_getProviders)>(libsys,"QnnSystemInterface_getProviders")(&systems,&count));
        if(!count) throw std::runtime_error("no QNN system provider");
        system=systems[0]->QNN_SYSTEM_INTERFACE_VER_NAME;

        model=fsr4core::read_bytes(root/"nf4_k1h.bin");
        QnnSystemContext_Handle_t metadata{};
        QCHECK(system.systemContextCreate(&metadata));
        const QnnSystemContext_BinaryInfo_t *info{};
        Qnn_ContextBinarySize_t metadata_size{};
        QCHECK(system.systemContextGetBinaryInfo(metadata,model.data(),model.size(),&info,&metadata_size));
        if(info->version!=QNN_SYSTEM_CONTEXT_BINARY_INFO_VERSION_3 || info->contextBinaryInfoV3.numGraphs!=1)
            throw std::runtime_error("unexpected FSR4 context metadata");
        const auto &g=info->contextBinaryInfoV3.graphs[0];
        if(g.version!=QNN_SYSTEM_CONTEXT_GRAPH_INFO_VERSION_3 || g.graphInfoV3.numGraphInputs!=1 ||
           g.graphInfoV3.numGraphOutputs!=1) throw std::runtime_error("unexpected FSR4 tensor schema");
        QCHECK(q.backendCreate(nullptr,nullptr,&backend_handle));
        QCHECK(q.deviceCreate(nullptr,nullptr,&device_handle));
        QCHECK(q.contextCreateFromBinary(backend_handle,device_handle,nullptr,model.data(),model.size(),&ctx,nullptr));
        QCHECK(q.graphRetrieve(ctx,g.graphInfoV3.graphName,&graph));
        for(auto &job:jobs) {
            VkFenceCreateInfo f{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
            check(vkCreateFence(dev,&f,nullptr,&job.fence),"create FSR slot fence");
            job.tensors[0]=g.graphInfoV3.graphInputs[0];
            job.tensors[1]=g.graphInfoV3.graphOutputs[0];
            for(int i=0;i<2;++i) {
                auto &tensor=job.tensors[i];
                const uint32_t shape[]={1,540,480,32};
                if(tensor.version!=QNN_TENSOR_VERSION_2 || tensor.v2.dataType!=QNN_DATATYPE_UFIXED_POINT_8 ||
                   tensor.v2.rank!=4 || std::memcmp(tensor.v2.dimensions,shape,sizeof(shape)))
                    throw std::runtime_error("unexpected FSR4 graph tensor dimensions");
                constexpr size_t alloc_size=(tensor_size+65535)&~size_t(65535);
                auto &s=job.io[i];
                s.ptr=alloc(25,1,alloc_size);
                const int fd=s.ptr?fd_of(s.ptr):-1;
                if(fd<0) throw std::runtime_error("rpcmem_alloc");
                import(s,fd,tensor_size);
                QnnMemHtp_Descriptor_t mem{};
                mem.type=QNN_HTP_MEM_SHARED_BUFFER;
                mem.size=alloc_size;
                mem.sharedBufferConfig.fd=fd;
                Qnn_MemDescriptor_t desc=QNN_MEM_DESCRIPTOR_INIT;
                desc.memShape={tensor.v2.rank,tensor.v2.dimensions,nullptr};
                desc.dataType=tensor.v2.dataType;
                desc.memType=QNN_MEM_TYPE_CUSTOM;
                desc.customInfo=&mem;
                Qnn_MemHandle_t handle{};
                QCHECK(q.memRegister(ctx,&desc,1,&handle));
                tensor.v2.memType=QNN_TENSORMEMTYPE_MEMHANDLE;
                tensor.v2.memHandle=handle;
            }
        }
        // QNN metadata owns the dimension and name strings used by tensors.
        log("Registered two FSR4.1.1 HTP DMA-BUF input/output pairs");
    }

    std::vector<uint8_t> model;

    void image_barrier(VkCommandBuffer cb,VkImage image,VkImageAspectFlags aspect,
                       VkImageLayout old_layout,VkImageLayout new_layout) {
        VkImageMemoryBarrier bar{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        bar.srcAccessMask=old_layout==VK_IMAGE_LAYOUT_UNDEFINED?0:VK_ACCESS_MEMORY_WRITE_BIT|VK_ACCESS_MEMORY_READ_BIT;
        bar.dstAccessMask=VK_ACCESS_MEMORY_READ_BIT|VK_ACCESS_MEMORY_WRITE_BIT;
        bar.oldLayout=old_layout;
        bar.newLayout=new_layout;
        bar.srcQueueFamilyIndex=bar.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED;
        bar.image=image;
        bar.subresourceRange={aspect,0,1,0,1};
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                             0,0,nullptr,0,nullptr,1,&bar);
    }

    void ownership(VkCommandBuffer cb,int slot,int i,bool acquire) {
        VkBufferMemoryBarrier bar{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER};
        bar.srcAccessMask=acquire?0:VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT;
        bar.dstAccessMask=acquire?VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT:0;
        bar.srcQueueFamilyIndex=acquire?VK_QUEUE_FAMILY_FOREIGN_EXT:family;
        bar.dstQueueFamilyIndex=acquire?family:VK_QUEUE_FAMILY_FOREIGN_EXT;
        bar.buffer=jobs[slot].io[i].buffer;
        bar.size=VK_WHOLE_SIZE;
        vkCmdPipelineBarrier(cb,acquire?VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT:VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                             acquire?VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT:VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                             0,0,nullptr,1,&bar,0,nullptr);
    }

    static double elapsed(Clock::time_point start) {
        return std::chrono::duration<double,std::milli>(Clock::now()-start).count();
    }

    void execute_graph(HtpClient client,Qnn_GraphHandle_t handle,const Qnn_Tensor_t *input,
                       Qnn_Tensor_t *outputs,uint32_t count) {
        const auto bit=static_cast<unsigned>(client);
        if(htp_in_flight.fetch_or(bit)&~bit) htp_overlaps.fetch_add(1);
        const auto result=q.graphExecute(handle,input,1,outputs,count,nullptr,nullptr);
        htp_in_flight.fetch_and(~bit);
        QCHECK(result);
    }

    void infer(Job &job) {
        auto start=Clock::now();
        check(vkWaitForFences(dev,1,&job.fence,VK_TRUE,5000000000ull),"FSR4 pre-pass fence");
        job.fence_ms=elapsed(start);
        start=Clock::now();
        {
            std::unique_lock serial_lock(htp,std::defer_lock);
            std::shared_lock concurrent_lock(htp,std::defer_lock);
            if(htp_concurrent.load()) concurrent_lock.lock();
            else serial_lock.lock();
            execute_graph(HtpClient::SuperResolution,graph,&job.tensors[0],&job.tensors[1],1);
        }
        job.htp_ms=elapsed(start);
    }

    VkCommandBuffer submit_head(VkCommandBuffer cb,int slot) {
        auto &job=jobs[slot];
        check(vkResetFences(dev,1,&job.fence),"reset FSR4 input fence");
        ownership(cb,slot,0,false);
        auto next=flush(job.fence);
        if(!next) throw std::runtime_error("could not split game submission for HTP");
        return next;
    }

    VkCommandBuffer execute(VkCommandBuffer cb) {
        auto next=submit_head(cb,submitting);
        auto &job=jobs[submitting];
        infer(job);
        current_stats->htp_ms=job.htp_ms;
        current_stats->gpu_fence_ms=job.fence_ms;
        ownership(next,submitting,1,true);
        return next;
    }

    void worker() {
        for(;;) {
            Job *job;
            {
                std::unique_lock lock(job_mutex);
                job_changed.wait(lock,[&] {
                    return jobs[0].state==JobState::Queued || jobs[1].state==JobState::Queued;
                });
                job=jobs[0].state==JobState::Queued?&jobs[0]:&jobs[1];
                job->state=JobState::Running;
            }
            auto result=JobState::Ready;
            try { infer(*job); }
            catch(const std::exception &e) {
                log(e.what());
                result=JobState::Failed;
            }
            {
                std::lock_guard lock(job_mutex);
                job->state=result;
            }
            job_changed.notify_all();
        }
    }

    void queue(int slot,uint64_t frame) {
        if(!worker_started) {
            // The device, context and worker share the one-game Android process lifetime.
            std::thread(&Runtime::worker,this).detach();
            worker_started=true;
        }
        {
            std::lock_guard lock(job_mutex);
            auto &job=jobs[slot];
            job.frame=frame;
            job.state=JobState::Queued;
            pending=slot;
        }
        job_changed.notify_all();
    }

    bool consume(bool consecutive,FsrStats &stats,int &slot) {
        if(pending<0) return true;
        std::unique_lock lock(job_mutex);
        auto &job=jobs[pending];
        const auto done=[&] { return job.state==JobState::Ready || job.state==JobState::Failed; };
        if(consecutive && !done()) {
            const auto start=Clock::now();
            job_changed.wait_for(lock,std::chrono::milliseconds(12),done);
            stats.tail_wait_ms=elapsed(start);
        }
        if(!done()) return false;
        if(job.state==JobState::Failed) throw std::runtime_error("asynchronous FSR4 HTP worker failed");
        if(consecutive) {
            slot=pending;
            stats.output_frame=job.frame;
            stats.htp_ms=job.htp_ms;
            stats.gpu_fence_ms=job.fence_ms;
        }
        job.state=JobState::Idle;
        pending=-1;
        return true;
    }

    void init_motion(const std::filesystem::path &root) {
        const VkDescriptorSetLayoutBinding bindings[]={
            {0,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr},
            {1,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr},
            {2,VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr},
            {3,VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr},
            {4,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr},
            {5,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr}
        };
        VkDescriptorSetLayoutCreateInfo dsl{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        dsl.flags=VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR;
        dsl.bindingCount=6; dsl.pBindings=bindings;
        check(vkCreateDescriptorSetLayout(dev,&dsl,nullptr,&motion_dsl),"motion layout");
        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pl.setLayoutCount=1; pl.pSetLayouts=&motion_dsl;
        check(vkCreatePipelineLayout(dev,&pl,nullptr,&motion_pl),"motion pipeline layout");
        VkSamplerCreateInfo si{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        si.minFilter=si.magFilter=VK_FILTER_NEAREST;
        si.addressModeU=si.addressModeV=si.addressModeW=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(dev,&si,nullptr,&motion_sampler),"motion sampler");
        const auto spv=fsr4core::read_spirv(root/"motion.spv");
        VkShaderModuleCreateInfo sm{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        sm.codeSize=spv.size()*4; sm.pCode=spv.data();
        VkShaderModule module{};
        check(vkCreateShaderModule(dev,&sm,nullptr,&module),"motion module");
        VkComputePipelineCreateInfo pi{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        pi.layout=motion_pl;
        pi.stage={VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,VK_SHADER_STAGE_COMPUTE_BIT,module,"main",nullptr};
        VkResult result=vkCreateComputePipelines(dev,VK_NULL_HANDLE,1,&pi,nullptr,&motion_pipe);
        vkDestroyShaderModule(dev,module,nullptr);
        check(result,"motion compute pipeline");
        motion=fsr4core::create_image(pd,dev,out_w,out_h,VK_FORMAT_R16G16_SFLOAT,
                    VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_SAMPLED_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
        output=fsr4core::create_image(pd,dev,out_w,out_h,VK_FORMAT_R16G16B16A16_SFLOAT,
                    VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT|VK_IMAGE_USAGE_TRANSFER_DST_BIT);
        previous_color=fsr4core::create_image(pd,dev,out_w,out_h,VK_FORMAT_B10G11R11_UFLOAT_PACK32,
                        VK_IMAGE_USAGE_TRANSFER_DST_BIT|VK_IMAGE_USAGE_SAMPLED_BIT);
        params=fsr4core::create_buffer(pd,dev,176,VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT|VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                    VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,0,false);
    }

    void record_motion(VkCommandBuffer cb,const FsrScene &scene,VkImageLayout prev) {
        image_barrier(cb,motion.image,VK_IMAGE_ASPECT_COLOR_BIT,prev,VK_IMAGE_LAYOUT_GENERAL);
        struct {
            float prev[16], link[16], vp[4], range[4];
            uint32_t flags[4];
        } p{};
        static_assert(sizeof(p)==176);
        std::memcpy(p.prev,scene.previous_from_clip,sizeof(p.prev));
        std::memcpy(p.link,scene.link_previous_from_clip,sizeof(p.link));
        std::memcpy(p.vp,scene.viewport,sizeof(p.vp));
        p.range[0]=scene.viewport[4]; p.range[1]=scene.viewport[5];
        p.range[2]=scene.jitter[0]; p.range[3]=scene.jitter[1];
        p.flags[0]=scene.width; p.flags[1]=scene.height;
        p.flags[2]=(scene.object_ids.view ? 1u : 0u) | (scene.link_valid ? 2u : 0u);
        p.flags[3]=scene.reset || fresh;
        VkMemoryBarrier b{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        b.srcAccessMask=VK_ACCESS_UNIFORM_READ_BIT; b.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,
                             0,1,&b,0,nullptr,0,nullptr);
        vkCmdUpdateBuffer(cb,params.buffer,0,sizeof(p),&p);
        b.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT; b.dstAccessMask=VK_ACCESS_UNIFORM_READ_BIT;
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                             0,1,&b,0,nullptr,0,nullptr);

        const VkDescriptorImageInfo images[]={
            {motion_sampler,scene.depth.view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL},
            {motion_sampler,scene.object_ids.view?scene.object_ids.view:scene.depth.view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL},
            {VK_NULL_HANDLE,motion.view,VK_IMAGE_LAYOUT_GENERAL},
            {motion_sampler,scene.color.view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL},
            {motion_sampler,fresh?scene.color.view:previous_color.view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL}
        };
        const VkDescriptorBufferInfo pb{params.buffer,0,sizeof(p)};
        VkWriteDescriptorSet w[6]{};
        for(uint32_t i=0;i<6;++i) {
            w[i].sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            w[i].dstBinding=i; w[i].descriptorCount=1;
            if(i!=3) {
                w[i].descriptorType=i==2?VK_DESCRIPTOR_TYPE_STORAGE_IMAGE:VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
                w[i].pImageInfo=&images[i-(i>3)];
            } else {
                w[i].descriptorType=VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
                w[i].pBufferInfo=&pb;
            }
        }
        vkCmdBindPipeline(cb,VK_PIPELINE_BIND_POINT_COMPUTE,motion_pipe);
        vkCmdPushDescriptorSetKHR(cb,VK_PIPELINE_BIND_POINT_COMPUTE,motion_pl,0,6,w);
        vkCmdDispatch(cb,(scene.width+7)/8,(scene.height+7)/8,1);
        image_barrier(cb,motion.image,VK_IMAGE_ASPECT_COLOR_BIT,VK_IMAGE_LAYOUT_GENERAL,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    }

    uint32_t record_capture(VkCommandBuffer cb, const FsrScene &scene) {
        const char *request=std::getenv("DM_TOTK_FSR4_CAPTURE");
        const int tag=request ? std::atoi(request) : 0;
        if(tag>0 && tag!=capture_tag) { capture_tag=tag; capture_left=8; }
        if(!capture_left) return 0;
        if(!capture.buffer)
            capture=fsr4core::create_buffer(pd,dev,out_w*out_h*16,VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                            VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,false,VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
        const VkDeviceSize bytes=VkDeviceSize(scene.width)*scene.height*4;
        const auto read=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, copy=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        const FsrImage source[]={scene.color,scene.depth,{motion.image,motion.view,motion.width,motion.height,motion.format},scene.object_ids};
        uint32_t planes=scene.object_ids.image?4:3;
        for(uint32_t i=0;i<planes;++i) {
            const auto aspect=i==1?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT;
            image_barrier(cb,source[i].image,aspect,read,copy);
            VkBufferImageCopy region{bytes*i,0,0,{aspect,0,0,1},{0,0,0},{scene.width,scene.height,1}};
            vkCmdCopyImageToBuffer(cb,source[i].image,copy,capture.buffer,1,&region);
            image_barrier(cb,source[i].image,aspect,copy,read);
        }
        VkMemoryBarrier barrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
        barrier.dstAccessMask=VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,
                             0,1,&barrier,0,nullptr,0,nullptr);
        return planes;
    }

    void write_capture(const FsrScene &scene, uint32_t planes) {
        if(!planes) return;
        --capture_left;
        if(!(capture.memory_properties&VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)) {
            VkMappedMemoryRange range{VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,nullptr,capture.memory,0,VK_WHOLE_SIZE};
            check(vkInvalidateMappedMemoryRanges(dev,1,&range),"read motion capture");
        }
        struct Header {
            uint32_t width,height,planes,flags;
            uint64_t frame;
            float viewport[6],camera_motion[16];
        } header{scene.width,scene.height,planes,scene.reset|(scene.link_valid<<1),scene.frame,{},{}};
        static_assert(sizeof(Header)==112);
        std::memcpy(header.viewport,scene.viewport,sizeof(header.viewport));
        std::memcpy(header.camera_motion,scene.previous_from_clip,sizeof(header.camera_motion));
        auto filename=capture_root/("field-"+std::to_string(capture_tag)+"-"+std::to_string(scene.frame)+".bin");
        FILE *f=std::fopen(filename.c_str(),"wb");
        if(!f) return;
        bool ok=std::fwrite(&header,sizeof(header),1,f)==1 &&
                std::fwrite(capture.mapped,static_cast<size_t>(scene.width)*scene.height*4*planes,1,f)==1;
        if(std::fclose(f) || !ok) unlink(filename.c_str());
        if(!capture_left) log(("Captured motion field "+std::to_string(capture_tag)).c_str());
    }

    static Image image(FsrImage i) { return {i.image,VK_NULL_HANDLE,i.view,i.format,i.width,i.height,0}; }

    void select_core(uint32_t fast,FsrWaitQueue wait_queue) {
        // No pending HTP job uses the old shaders. Retire their GPU work before destroying them.
        if(core) {
            check(wait_queue(),"wait for FSR4 shader change");
            core.reset();
        }
        const auto bundle=capture_root/"general"/"1080"/"performance";
        fv::android_fast=fast;
        core=std::make_unique<fsr4core::QualityContext>(pd,dev,bundle,
            bundle/"initializers.bin",std::filesystem::path{},true,get_device_proc_addr,
            out_w,out_h,out_w,out_h,VK_API_VERSION_1_3,false,true,
            false,false,[](const std::string &s){ log(s.c_str()); },family);
        if(!core->android_htp_compatible())
            throw std::runtime_error("provider bundle lacks fused pre or K1H-compatible post");
        core_fast=fast;
    }

    void record(const FsrScene &scene,VkCommandBuffer &cb,FsrWaitQueue wait_queue,FsrStats &stats);
};
std::atomic<Runtime *> runtime;
// Either the first eligible scene or the first window frame can arrive first.
Runtime *shared_runtime(VkInstance instance,VkPhysicalDevice physical,VkDevice device,uint32_t family,
                        PFN_vkGetInstanceProcAddr gipa,PFN_vkGetDeviceProcAddr gdpa,const char *root) {
    static Runtime *const active=[&] {
        init_vk(instance,device,gipa,gdpa);
        auto state=std::make_unique<Runtime>();
        state->capture_root=root;
        state->pd=physical; state->dev=device; state->family=family;
        state->get_device_proc_addr=gdpa;
        state->open_htp(state->capture_root);
        state->init_motion(state->capture_root);
        runtime.store(state.get());
        return state.release();
    }();
    return active;
}
VkCommandBuffer execute_htp(VkCommandBuffer cb) { return runtime.load()->execute(cb); }

void Runtime::record(const FsrScene &scene,VkCommandBuffer &cb,FsrWaitQueue wait_queue,FsrStats &stats) {
    const bool change_core=!core || core_fast!=scene.fast;
    const bool discontinuity=change_core || fresh || need_reset || scene.reset || last_mode!=scene.mode ||
                             last_frame+1!=scene.frame || last_width!=scene.width || last_height!=scene.height;
    const bool async=scene.mode==2;
    int ready=-1;
    if(!consume(async && !discontinuity,stats,ready)) {
        // No safe slot yet, leave this frame's original scene/HUD and reset history on resume.
        need_reset=true;
        return;
    }
    if(change_core) select_core(scene.fast,wait_queue);
    const int exact_case=async ? (ready>=0 ? 1 : 5) : 0;
    const bool head=async;
    const bool display=ready>=0 || !async;
    submitting=ready==0 ? 1 : 0;
    current_stats=&stats;
    stats.delayed_output=ready>=0;
    if(!async) stats.output_frame=scene.frame;
    const auto general=VK_IMAGE_LAYOUT_GENERAL, read=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    for(auto i:{scene.color,scene.depth,scene.object_ids}) {
        if(i.image) image_barrier(cb,i.image,i.format==VK_FORMAT_D32_SFLOAT?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT,general,read);
    }
    FsrScene motion_scene=scene;
    motion_scene.reset=discontinuity;
    record_motion(cb,motion_scene,fresh?VK_IMAGE_LAYOUT_UNDEFINED:read);
    const uint32_t planes=async ? 0 : record_capture(cb,scene);
    if(display || output_layout==VK_IMAGE_LAYOUT_UNDEFINED) {
        image_barrier(cb,output.image,VK_IMAGE_ASPECT_COLOR_BIT,output_layout,general);
        output_layout=general;
    }
    ownership(cb,submitting,0,true);
    if(ready>=0) ownership(cb,ready,1,true);
    fsr4core::OptimizedConstants c{};
    c.width=out_w; c.height=out_h; c.width_lr=scene.width; c.height_lr=scene.height;
    c.inv_size[0]=1.f/out_w; c.inv_size[1]=1.f/out_h;
    c.scale[0]=float(out_w)/scene.width; c.scale[1]=float(out_h)/scene.height;
    c.inv_scale[0]=1.f/c.scale[0]; c.inv_scale[1]=1.f/c.scale[1];
    c.jitter[0]=scene.jitter[0]; c.jitter[1]=scene.jitter[1];
    c.mv_scale[0]=1.f/scene.width; c.mv_scale[1]=1.f/scene.height;
    c.tex_size[0]=c.max_render_size[0]=out_w;
    c.tex_size[1]=c.max_render_size[1]=out_h;
    c.reset=discontinuity; c.pre_exposure=1.f;
    fsr4::AndroidHtpPass htp{jobs[submitting].io[0].address,
                            jobs[ready>=0?ready:submitting].io[1].address,execute_htp,exact_case};
    fsr4::android_htp=&htp;
    try {
        core->record(cb,image(scene.color),image(scene.depth),motion,{},output,c);
    } catch(...) { fsr4::android_htp=nullptr; throw; }
    fsr4::android_htp=nullptr;
    write_capture(scene,planes);
    if(ready>=0 || !head) ownership(cb,ready>=0?ready:submitting,1,false);
    image_barrier(cb,scene.color.image,VK_IMAGE_ASPECT_COLOR_BIT,read,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
    image_barrier(cb,previous_color.image,VK_IMAGE_ASPECT_COLOR_BIT,
                  fresh?VK_IMAGE_LAYOUT_UNDEFINED:read,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
    VkImageCopy save{};
    save.srcSubresource=save.dstSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
    save.extent={scene.width,scene.height,1};
    vkCmdCopyImage(cb,scene.color.image,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                   previous_color.image,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,1,&save);
    image_barrier(cb,previous_color.image,VK_IMAGE_ASPECT_COLOR_BIT,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,read);
    const bool in_place=scene.color.image==scene.destination.image;
    if(!in_place || !display)
        image_barrier(cb,scene.color.image,VK_IMAGE_ASPECT_COLOR_BIT,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,general);
    if(display) {
        output_layout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        image_barrier(cb,output.image,VK_IMAGE_ASPECT_COLOR_BIT,general,output_layout);
        image_barrier(cb,scene.destination.image,VK_IMAGE_ASPECT_COLOR_BIT,
                      in_place?VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL:general,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
        VkImageBlit blit{};
        blit.srcSubresource=blit.dstSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
        blit.srcOffsets[1]=blit.dstOffsets[1]={int32_t(out_w),int32_t(out_h),1};
        vkCmdBlitImage(cb,output.image,output_layout,scene.destination.image,
                       VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,1,&blit,VK_FILTER_NEAREST);
        image_barrier(cb,scene.destination.image,VK_IMAGE_ASPECT_COLOR_BIT,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,general);
    }
    image_barrier(cb,scene.depth.image,VK_IMAGE_ASPECT_DEPTH_BIT,read,general);
    if(scene.object_ids.image) image_barrier(cb,scene.object_ids.image,VK_IMAGE_ASPECT_COLOR_BIT,read,general);
    if(head) {
        cb=submit_head(cb,submitting);
        queue(submitting,scene.frame);
        stats.async_queued=1;
    }
    need_reset=false;
    fresh=false;
    last_mode=scene.mode; last_width=scene.width; last_height=scene.height; last_frame=scene.frame;
}
} // namespace

extern "C" __attribute__((visibility("default")))
int prepare_game_fsr4_fg(VkInstance instance,VkPhysicalDevice physical,VkDevice device,uint32_t family,
                         PFN_vkGetInstanceProcAddr gipa,PFN_vkGetDeviceProcAddr gdpa,const char *root) {
    try {
        shared_runtime(instance,physical,device,family,gipa,gdpa,root);
        return 1;
    } catch(const std::exception &error) {
        log(error.what());
        return 0;
    }
}

extern "C" __attribute__((visibility("default")))
int run_game_fsr4(VkInstance instance,VkPhysicalDevice physical,VkDevice device,uint32_t family,
                  PFN_vkGetInstanceProcAddr gipa,PFN_vkGetDeviceProcAddr gdpa,
                  const char *root,const FsrScene *scene,VkCommandBuffer *cb,FsrFlush flush,
                  FsrWaitQueue wait_queue,FsrStats *stats) {
    try {
        Runtime *active=shared_runtime(instance,physical,device,family,gipa,gdpa,root);
        active->flush=flush;
        active->record(*scene,*cb,wait_queue,*stats);
        return 1;
    } catch(const std::exception &error) {
        log(error.what());
        return 0;
    }
}

#include "game_framegen.inc"
