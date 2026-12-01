// Isolated validation of Vulkan -> DMA-BUF -> QNN HTP -> Vulkan.
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <unistd.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <vector>
#include <iterator>
#include <stdexcept>
#include <string>
#ifdef BUILD_AS_APP
#include <cstdarg>
#include <android/asset_manager.h>
#include <android/log.h>
#include <android/native_activity.h>
#endif

#ifdef BUILD_AS_APP
static FILE *probe_report;
static void probe_log(const char *format, ...) {
    va_list args;
    va_start(args, format);
    if (probe_report) {
        va_list copy;
        va_copy(copy, args);
        std::vfprintf(probe_report, format, copy);
        va_end(copy);
        const size_t length = std::strlen(format);
        if (!length || format[length - 1] != '\n') std::fputc('\n', probe_report);
        std::fflush(probe_report);
    }
    __android_log_vprint(ANDROID_LOG_INFO, "TotkNpuProbe", format, args);
    va_end(args);
}
#define PROBE_LOG(...) probe_log(__VA_ARGS__)
#else
#define PROBE_LOG(...) std::printf(__VA_ARGS__)
#endif
#include "QnnInterface.h"
#include "System/QnnSystemInterface.h"
#include "HTP/QnnHtpMem.h"

static void fatal(const char *why, unsigned long long rc = 0) {
    PROBE_LOG("FAIL %s (%#llx)\n", why, rc);
#ifdef BUILD_AS_APP
    throw std::runtime_error(why);
#else
    std::exit(1);
#endif
}
#define VK_CALL(call) do { auto rc = (call); if (rc != VK_SUCCESS) fatal(#call, (unsigned long long)rc); } while (0)
#define Q_CALL(call) do { auto rc = (call); if (rc != QNN_SUCCESS) fatal(#call, rc); } while (0)

template <typename T> static T symbol(void *lib, const char *name) {
    void *sym = dlsym(lib, name);
    if (!sym) fatal(name);
    return reinterpret_cast<T>(sym);
}

class Vulkan {
public:
    struct Buffer { VkBuffer buffer{}; VkDeviceMemory mem{}; VkDeviceSize allocated{}; };
    VkInstance instance{};
    VkPhysicalDevice physical{};
    VkDevice device{};
    VkQueue queue{};
    uint32_t family{};
    VkCommandPool command_pool{};
    VkPhysicalDeviceMemoryProperties physical_memory{};
    PFN_vkGetMemoryFdPropertiesKHR fd_properties{};

    PFN_vkCreateInstance vkCreateInstance{};
    PFN_vkDestroyInstance vkDestroyInstance{};
    PFN_vkEnumeratePhysicalDevices vkEnumeratePhysicalDevices{};
    PFN_vkGetPhysicalDeviceMemoryProperties vkGetPhysicalDeviceMemoryProperties{};
    PFN_vkGetPhysicalDeviceQueueFamilyProperties vkGetPhysicalDeviceQueueFamilyProperties{};
    PFN_vkGetPhysicalDeviceProperties2 vkGetPhysicalDeviceProperties2{};
    PFN_vkEnumerateDeviceExtensionProperties vkEnumerateDeviceExtensionProperties{};
    PFN_vkCreateDevice vkCreateDevice{};
    PFN_vkGetDeviceProcAddr vkGetDeviceProcAddr{};
    PFN_vkGetDeviceQueue vkGetDeviceQueue{};
    PFN_vkCreateCommandPool vkCreateCommandPool{};
    PFN_vkDestroyCommandPool vkDestroyCommandPool{};
    PFN_vkDestroyDevice vkDestroyDevice{};
    PFN_vkCreateBuffer vkCreateBuffer{};
    PFN_vkGetBufferMemoryRequirements vkGetBufferMemoryRequirements{};
    PFN_vkAllocateMemory vkAllocateMemory{};
    PFN_vkBindBufferMemory vkBindBufferMemory{};
    PFN_vkDestroyBuffer vkDestroyBuffer{};
    PFN_vkFreeMemory vkFreeMemory{};
    PFN_vkAllocateCommandBuffers vkAllocateCommandBuffers{};
    PFN_vkBeginCommandBuffer vkBeginCommandBuffer{};
    PFN_vkCmdPipelineBarrier vkCmdPipelineBarrier{};
    PFN_vkEndCommandBuffer vkEndCommandBuffer{};
    PFN_vkCreateFence vkCreateFence{};
    PFN_vkQueueSubmit vkQueueSubmit{};
    PFN_vkWaitForFences vkWaitForFences{};
    PFN_vkDestroyFence vkDestroyFence{};
    PFN_vkFreeCommandBuffers vkFreeCommandBuffers{};
    PFN_vkCmdFillBuffer vkCmdFillBuffer{};
    PFN_vkCmdCopyBuffer vkCmdCopyBuffer{};
    PFN_vkMapMemory vkMapMemory{};
    PFN_vkInvalidateMappedMemoryRanges vkInvalidateMappedMemoryRanges{};
    PFN_vkUnmapMemory vkUnmapMemory{};

    template <typename F> static void load(F &f, PFN_vkVoidFunction addr, const char *name) {
        if (!addr) fatal(name);
        f = reinterpret_cast<F>(addr);
    }

    explicit Vulkan(const char *turnip_dir) {
        void *loader;
        if (turnip_dir) {
            auto tools = dlopen("libadrenotools.so", RTLD_NOW | RTLD_LOCAL);
            if (!tools) fatal(dlerror());
            using OpenVulkan = void *(*)(int, int, const char *, const char *, const char *,
                                         const char *, const char *, void **);
            auto open = symbol<OpenVulkan>(tools, "adrenotools_open_libvulkan");
            loader = open(RTLD_NOW | RTLD_LOCAL, 1, nullptr, turnip_dir, turnip_dir,
                          "libvulkan_freedreno.so", nullptr, nullptr);
        } else {
            loader = dlopen("libvulkan.so", RTLD_NOW | RTLD_LOCAL);
        }
        if (!loader) fatal("Vulkan loader unavailable");
        auto gipa = symbol<PFN_vkGetInstanceProcAddr>(loader, "vkGetInstanceProcAddr");
        load(vkCreateInstance, gipa(nullptr, "vkCreateInstance"), "vkCreateInstance");
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.apiVersion = VK_API_VERSION_1_3;
        VkInstanceCreateInfo info{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        info.pApplicationInfo = &app;
        VK_CALL(vkCreateInstance(&info, nullptr, &instance));
#define LOAD_INSTANCE(f) load(f, gipa(instance, #f), #f)
        LOAD_INSTANCE(vkDestroyInstance);
        LOAD_INSTANCE(vkEnumeratePhysicalDevices);
        LOAD_INSTANCE(vkGetPhysicalDeviceMemoryProperties);
        LOAD_INSTANCE(vkGetPhysicalDeviceQueueFamilyProperties);
        LOAD_INSTANCE(vkGetPhysicalDeviceProperties2);
        LOAD_INSTANCE(vkEnumerateDeviceExtensionProperties);
        LOAD_INSTANCE(vkCreateDevice);
        LOAD_INSTANCE(vkGetDeviceProcAddr);
#undef LOAD_INSTANCE
        uint32_t count = 0;
        VK_CALL(vkEnumeratePhysicalDevices(instance, &count, nullptr));
        if (!count) fatal("Vulkan device unavailable");
        std::vector<VkPhysicalDevice> devices(count);
        VK_CALL(vkEnumeratePhysicalDevices(instance, &count, devices.data()));
        physical = devices[0];
        VkPhysicalDeviceDriverProperties driver{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DRIVER_PROPERTIES};
        VkPhysicalDeviceProperties2 gpu_props{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, &driver};
        vkGetPhysicalDeviceProperties2(physical, &gpu_props);
        PROBE_LOG("Vulkan device: %s, driver %s (%s, ID %d)\n",
                    gpu_props.properties.deviceName, driver.driverName, driver.driverInfo, driver.driverID);
        if (turnip_dir && driver.driverID != VK_DRIVER_ID_MESA_TURNIP) fatal("requested Turnip, got another driver");
        vkGetPhysicalDeviceMemoryProperties(physical, &physical_memory);
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, nullptr);
        std::vector<VkQueueFamilyProperties> props(count);
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, props.data());
        while (family < count && !(props[family].queueFlags & VK_QUEUE_COMPUTE_BIT)) ++family;
        if (family == count) fatal("compute queue unavailable");
        float priority = 1.f;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex=family; qi.queueCount=1; qi.pQueuePriorities=&priority;
        const char *names[]{"VK_KHR_external_memory_fd", "VK_EXT_external_memory_dma_buf", "VK_EXT_queue_family_foreign"};
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        di.queueCreateInfoCount=1; di.pQueueCreateInfos=&qi; di.enabledExtensionCount=3; di.ppEnabledExtensionNames=names;
        VK_CALL(vkCreateDevice(physical, &di, nullptr, &device));
#define LOAD_DEVICE(f) load(f, vkGetDeviceProcAddr(device, #f), #f)
        LOAD_DEVICE(vkGetDeviceQueue);
        LOAD_DEVICE(vkCreateCommandPool);
        LOAD_DEVICE(vkDestroyCommandPool);
        LOAD_DEVICE(vkDestroyDevice);
        LOAD_DEVICE(vkCreateBuffer);
        LOAD_DEVICE(vkGetBufferMemoryRequirements);
        LOAD_DEVICE(vkAllocateMemory);
        LOAD_DEVICE(vkBindBufferMemory);
        LOAD_DEVICE(vkDestroyBuffer);
        LOAD_DEVICE(vkFreeMemory);
        LOAD_DEVICE(vkAllocateCommandBuffers);
        LOAD_DEVICE(vkBeginCommandBuffer);
        LOAD_DEVICE(vkCmdPipelineBarrier);
        LOAD_DEVICE(vkEndCommandBuffer);
        LOAD_DEVICE(vkCreateFence);
        LOAD_DEVICE(vkQueueSubmit);
        LOAD_DEVICE(vkWaitForFences);
        LOAD_DEVICE(vkDestroyFence);
        LOAD_DEVICE(vkFreeCommandBuffers);
        LOAD_DEVICE(vkCmdFillBuffer);
        LOAD_DEVICE(vkCmdCopyBuffer);
        LOAD_DEVICE(vkMapMemory);
        LOAD_DEVICE(vkInvalidateMappedMemoryRanges);
        LOAD_DEVICE(vkUnmapMemory);
#undef LOAD_DEVICE
        vkGetDeviceQueue(device, family, 0, &queue);
        fd_properties = reinterpret_cast<PFN_vkGetMemoryFdPropertiesKHR>(vkGetDeviceProcAddr(device, "vkGetMemoryFdPropertiesKHR"));
        if (!fd_properties) fatal("vkGetMemoryFdPropertiesKHR missing");
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex=family;
        VK_CALL(vkCreateCommandPool(device, &pi, nullptr, &command_pool));
    }
    ~Vulkan() {
        vkDestroyCommandPool(device, command_pool, nullptr);
        vkDestroyDevice(device,nullptr);
        vkDestroyInstance(instance,nullptr);
    }
    Buffer create(size_t size, int fd) {
        Buffer result;
        VkExternalMemoryBufferCreateInfo external{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO};
        external.handleTypes=VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT;
        VkBufferCreateInfo ci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        ci.pNext=fd>=0?&external:nullptr;
        ci.size=size;
        ci.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT|VK_BUFFER_USAGE_TRANSFER_SRC_BIT|VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
        VK_CALL(vkCreateBuffer(device,&ci,nullptr,&result.buffer));
        VkMemoryRequirements req;
        vkGetBufferMemoryRequirements(device,result.buffer,&req);
        uint32_t bits=req.memoryTypeBits;
        VkImportMemoryFdInfoKHR import{VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR};
        if (fd>=0) {
            VkMemoryFdPropertiesKHR fd_info{VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR};
            VK_CALL(fd_properties(device,VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT,fd,&fd_info));
            bits &= fd_info.memoryTypeBits;
            import.handleType=VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT;
            import.fd=dup(fd);
            if (import.fd<0) fatal("dup(DMA-BUF)");
        }
        uint32_t memory_type=0;
        while (memory_type<physical_memory.memoryTypeCount) {
            VkMemoryPropertyFlags flags=physical_memory.memoryTypes[memory_type].propertyFlags;
            if ((bits & (1u<<memory_type)) && (fd>=0 || (flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT))) break;
            ++memory_type;
        }
        if (memory_type==physical_memory.memoryTypeCount) fatal("no compatible memory type");
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.pNext=fd>=0?&import:nullptr;
        ai.allocationSize=result.allocated=req.size;
        ai.memoryTypeIndex=memory_type;
        VK_CALL(vkAllocateMemory(device,&ai,nullptr,&result.mem));
        VK_CALL(vkBindBufferMemory(device,result.buffer,result.mem,0));
        return result;
    }
    void free(Buffer b) { vkDestroyBuffer(device,b.buffer,nullptr); vkFreeMemory(device,b.mem,nullptr); }

    VkCommandBuffer begin() {
        VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ai.commandPool=command_pool; ai.level=VK_COMMAND_BUFFER_LEVEL_PRIMARY; ai.commandBufferCount=1;
        VkCommandBuffer cb;
        VK_CALL(vkAllocateCommandBuffers(device,&ai,&cb));
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VK_CALL(vkBeginCommandBuffer(cb,&begin));
        return cb;
    }
    void change_owner(VkCommandBuffer cb, Buffer b, bool acquire, VkAccessFlags access) {
        VkBufferMemoryBarrier barrier{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER};
        barrier.srcAccessMask=acquire?0:access; barrier.dstAccessMask=acquire?access:0;
        barrier.srcQueueFamilyIndex=acquire?VK_QUEUE_FAMILY_FOREIGN_EXT:family;
        barrier.dstQueueFamilyIndex=acquire?family:VK_QUEUE_FAMILY_FOREIGN_EXT;
        barrier.buffer=b.buffer; barrier.size=VK_WHOLE_SIZE;
        vkCmdPipelineBarrier(cb,acquire?VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT:VK_PIPELINE_STAGE_TRANSFER_BIT,
                            acquire?VK_PIPELINE_STAGE_TRANSFER_BIT:VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                            0,0,nullptr,1,&barrier,0,nullptr);
    }
    void finish(VkCommandBuffer cb) {
        VK_CALL(vkEndCommandBuffer(cb));
        VkFence fence{};
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VK_CALL(vkCreateFence(device,&fi,nullptr,&fence));
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        si.commandBufferCount=1; si.pCommandBuffers=&cb;
        VK_CALL(vkQueueSubmit(queue,1,&si,fence));
        VK_CALL(vkWaitForFences(device,1,&fence,VK_TRUE,5000000000ull));
        vkDestroyFence(device,fence,nullptr);
        vkFreeCommandBuffers(device,command_pool,1,&cb);
    }
};

static size_t tensor_bytes(const Qnn_Tensor_t &tensor) {
    if (tensor.v1.dataType != QNN_DATATYPE_UFIXED_POINT_8) fatal("expected U8 tensor");
    size_t bytes=1;
    for (uint32_t i=0;i<tensor.v1.rank;i++) bytes*=tensor.v1.dimensions[i];
    return bytes;
}

static void run_bridge(Vulkan &gpu, std::vector<uint8_t> &model) {
    if (model.empty()) fatal("model missing");
#ifdef BUILD_AS_APP
    void *rpc = dlopen("libcdsprpc.so", RTLD_NOW | RTLD_GLOBAL);
#else
    void *rpc = dlopen("/vendor/lib64/libcdsprpc.so", RTLD_NOW | RTLD_GLOBAL);
#endif
    if (!rpc) fatal(dlerror());
    void *backend = dlopen("libQnnHtp.so", RTLD_NOW | RTLD_LOCAL);
    if (!backend) fatal(dlerror());
    void *system = dlopen("libQnnSystem.so", RTLD_NOW | RTLD_LOCAL);
    if (!system) fatal(dlerror());
    auto init=symbol<void(*)()>(rpc,"rpcmem_init");
    auto ralloc=symbol<void*(*)(int,uint32_t,int)>(rpc,"rpcmem_alloc");
    auto rfd=symbol<int(*)(void*)>(rpc,"rpcmem_to_fd");
    auto rfree=symbol<void(*)(void*)>(rpc,"rpcmem_free");
    init();

    const QnnInterface_t **providers;
    const QnnSystemInterface_t **systems;
    uint32_t count=0;
    Q_CALL(symbol<decltype(&QnnInterface_getProviders)>(backend,"QnnInterface_getProviders")(&providers,&count));
    if (!count) fatal("HTP provider unavailable");
    const auto q=providers[0]->QNN_INTERFACE_VER_NAME;
    Q_CALL(symbol<decltype(&QnnSystemInterface_getProviders)>(system,"QnnSystemInterface_getProviders")(&systems,&count));
    if (!count) fatal("QNN system unavailable");
    const auto s=systems[0]->QNN_SYSTEM_INTERFACE_VER_NAME;

    QnnSystemContext_Handle_t metadata{};
    Q_CALL(s.systemContextCreate(&metadata));
    const QnnSystemContext_BinaryInfo_t *bi{};
    Qnn_ContextBinarySize_t bi_size{};
    Q_CALL(s.systemContextGetBinaryInfo(metadata,model.data(),model.size(),&bi,&bi_size));
    if (bi->version!=QNN_SYSTEM_CONTEXT_BINARY_INFO_VERSION_3 || bi->contextBinaryInfoV3.numGraphs!=1)
        fatal("unexpected context metadata");
    const auto &g=bi->contextBinaryInfoV3.graphs[0];
    if (g.version!=QNN_SYSTEM_CONTEXT_GRAPH_INFO_VERSION_3 ||
        g.graphInfoV3.numGraphInputs!=1 || g.graphInfoV3.numGraphOutputs!=1) fatal("unexpected graph metadata");

    Qnn_BackendHandle_t be{};
    Qnn_DeviceHandle_t dev{};
    Qnn_ContextHandle_t context{};
    Qnn_GraphHandle_t graph{};
    Q_CALL(q.backendCreate(nullptr,nullptr,&be));
    Q_CALL(q.deviceCreate(nullptr,nullptr,&dev));
    Q_CALL(q.contextCreateFromBinary(be,dev,nullptr,model.data(),model.size(),&context,nullptr));
    Q_CALL(q.graphRetrieve(context,g.graphInfoV3.graphName,&graph));

    Qnn_Tensor_t shared[]{g.graphInfoV3.graphInputs[0],g.graphInfoV3.graphOutputs[0]};
    const size_t length[]{tensor_bytes(shared[0]),tensor_bytes(shared[1])};
    void *alloc[2]{};
    Qnn_MemHandle_t handles[2]{};
    Vulkan::Buffer buffers[2]{};
    for (int k=0;k<2;k++) {
        uint64_t size=(length[k]+65535)&~uint64_t(65535);
        alloc[k]=ralloc(25,1,(int)size);
        int fd=alloc[k]?rfd(alloc[k]):-1;
        if (fd<0) fatal("rpcmem allocation");
        buffers[k]=gpu.create(length[k],fd);
        PROBE_LOG("Vulkan DMA-BUF %d imported, %zu tensor bytes\n",k,length[k]);
        QnnMemHtp_Descriptor_t mem{};
        mem.type=QNN_HTP_MEM_SHARED_BUFFER; mem.size=size;
        mem.sharedBufferConfig.fd=fd; mem.sharedBufferConfig.offset=0;
        Qnn_MemDescriptor_t desc=QNN_MEM_DESCRIPTOR_INIT;
        desc.memShape={shared[k].v1.rank,shared[k].v1.dimensions,nullptr};
        desc.dataType=shared[k].v1.dataType;
        desc.memType=QNN_MEM_TYPE_CUSTOM; desc.customInfo=&mem;
        Q_CALL(q.memRegister(context,&desc,1,&handles[k]));
        shared[k].v1.memType=QNN_TENSORMEMTYPE_MEMHANDLE;
        shared[k].v1.memHandle=handles[k];
    }
    auto readback=gpu.create(length[1],-1);
    std::vector<uint8_t> input(length[0]), output(length[1]);
    Qnn_Tensor_t raw[]{g.graphInfoV3.graphInputs[0],g.graphInfoV3.graphOutputs[0]};
    for (int k=0;k<2;k++) raw[k].v1.memType=QNN_TENSORMEMTYPE_RAW;
    raw[0].v1.clientBuf={input.data(),(uint32_t)input.size()};
    raw[1].v1.clientBuf={output.data(),(uint32_t)output.size()};
    for (unsigned value : {128u, 133u}) {
        std::fill(input.begin(),input.end(),(uint8_t)value);
        Q_CALL(q.graphExecute(graph,&raw[0],1,&raw[1],1,nullptr,nullptr));
        auto cb=gpu.begin();
        gpu.change_owner(cb,buffers[0],true,VK_ACCESS_TRANSFER_WRITE_BIT);
        gpu.vkCmdFillBuffer(cb,buffers[0].buffer,0,length[0],value*0x01010101u);
        gpu.change_owner(cb,buffers[0],false,VK_ACCESS_TRANSFER_WRITE_BIT);
        gpu.finish(cb);
        Q_CALL(q.graphExecute(graph,&shared[0],1,&shared[1],1,nullptr,nullptr));
        cb=gpu.begin();
        gpu.change_owner(cb,buffers[1],true,VK_ACCESS_TRANSFER_READ_BIT);
        VkBufferCopy copy{0,0,length[1]};
        gpu.vkCmdCopyBuffer(cb,buffers[1].buffer,readback.buffer,1,&copy);
        gpu.change_owner(cb,buffers[1],false,VK_ACCESS_TRANSFER_READ_BIT);
        VkMemoryBarrier barrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT; barrier.dstAccessMask=VK_ACCESS_HOST_READ_BIT;
        gpu.vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&barrier,0,nullptr,0,nullptr);
        gpu.finish(cb);
        void *mapped=nullptr;
        VK_CALL(gpu.vkMapMemory(gpu.device,readback.mem,0,VK_WHOLE_SIZE,0,&mapped));
        VkMappedMemoryRange range{VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,nullptr,readback.mem,0,VK_WHOLE_SIZE};
        VK_CALL(gpu.vkInvalidateMappedMemoryRanges(gpu.device,1,&range));
        if (std::memcmp(mapped,output.data(),length[1])) fatal("GPU/HTP shared output differs from raw HTP");
        gpu.vkUnmapMemory(gpu.device,readback.mem);
        PROBE_LOG("PASS value %u: Vulkan -> HTP -> Vulkan matches %zu raw HTP bytes\n",value,length[1]);
    }
    gpu.free(readback);
    Q_CALL(q.memDeRegister(handles,2));
    for(int k=0;k<2;k++) { gpu.free(buffers[k]); rfree(alloc[k]); }
    Q_CALL(q.contextFree(context,nullptr));
    Q_CALL(q.deviceFree(dev));
    Q_CALL(q.backendFree(be));
    Q_CALL(s.systemContextFree(metadata));
    dlclose(system);
    dlclose(backend);
    dlclose(rpc);
}

#ifdef BUILD_AS_APP
extern "C" __attribute__((visibility("default")))
void ANativeActivity_onCreate(ANativeActivity *activity, void *, size_t) {
    const std::string report_path = std::string(activity->internalDataPath) + "/fsr4-bridge-result.log";
    probe_report = std::fopen(report_path.c_str(), "w");
    try {
        Dl_info info{};
        if (!dladdr(reinterpret_cast<const void *>(&ANativeActivity_onCreate), &info) ||
            !info.dli_fname) fatal("native library directory unavailable");
        std::string path = info.dli_fname;
        path.resize(path.find_last_of('/') + 1);
        if (path.empty()) fatal("native library directory is empty");
        if (setenv("ADSP_LIBRARY_PATH", path.c_str(), 1) != 0) fatal("set ADSP_LIBRARY_PATH");
        PROBE_LOG("Bridge activity uid=%u, native directory %s", getuid(), path.c_str());
        Vulkan gpu(path.c_str());
        for (const char *asset_name : {"npu/nf4_k1h_360.bin", "npu/nf4_k1h.bin"}) {
            AAsset *asset = AAssetManager_open(activity->assetManager, asset_name, AASSET_MODE_BUFFER);
            if (!asset) fatal(asset_name);
            std::vector<uint8_t> model(AAsset_getLength(asset));
            const auto read = AAsset_read(asset, model.data(), model.size());
            AAsset_close(asset);
            if (read < 0 || static_cast<size_t>(read) != model.size()) fatal("model asset short read");
            PROBE_LOG("Testing %s", asset_name);
            run_bridge(gpu, model);
        }
        PROBE_LOG("PASS application bridge at 720p and 1080p");
    } catch (const std::exception &error) {
        PROBE_LOG("Bridge activity ended after failure: %s", error.what());
    }
    if (probe_report) {
        std::fclose(probe_report);
        probe_report = nullptr;
    }
    ANativeActivity_finish(activity);
}
#else
int main(int argc, char **argv) {
    if (argc != 2 && argc != 3) fatal("expected FSR 4 context path and optional Turnip library directory");
    std::ifstream f(argv[1], std::ios::binary);
    std::vector<uint8_t> model{std::istreambuf_iterator<char>(f), {}};
    Vulkan gpu(argc == 3 ? argv[2] : nullptr);
    run_bridge(gpu, model);
}
#endif
