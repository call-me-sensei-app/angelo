/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_METAL

#  include <chrono>
#  include <map>
#  include <mutex>

#  include "device/metal/device.h"
#  include "device/metal/device_impl.h"

#  include "scene/scene.h"

#  include "session/display_driver.h"

#  include "util/debug.h"
#  include "util/md5.h"
#  include "util/path.h"
#  include "util/time.h"

#  include <TargetConditionals.h>
#  include <crt_externs.h>

CCL_NAMESPACE_BEGIN

class MetalDevice;

thread_mutex MetalDevice::existing_devices_mutex;
std::map<int, MetalDevice *> MetalDevice::active_device_ids;

static void clear_metal_source_cache();

/* Thread-safe device access for async work. Calling code must pass an appropriately scoped lock
 * to existing_devices_mutex to safeguard against destruction of the returned instance. */
MetalDevice *MetalDevice::get_device_by_ID(const int ID,
                                           thread_scoped_lock & /*existing_devices_mutex_lock*/)
{
  auto it = active_device_ids.find(ID);
  if (it != active_device_ids.end()) {
    return it->second;
  }
  return nullptr;
}

bool MetalDevice::is_device_cancelled(const int ID)
{
  thread_scoped_lock lock(existing_devices_mutex);
  return get_device_by_ID(ID, lock) == nullptr;
}

bool MetalDevice::has_any_active_device(const std::vector<int> &device_ids)
{
  thread_scoped_lock lock(existing_devices_mutex);
  for (const int id : device_ids) {
    if (get_device_by_ID(id, lock) != nullptr) {
      return true;
    }
  }
  return false;
}

void MetalDevice::report_kernel_compile_error(const std::vector<int> &device_ids,
                                              MetalPipelineType pso_type,
                                              const string &kernels_md5,
                                              const string &error)
{
  thread_scoped_lock lock(existing_devices_mutex);
  for (const int id : device_ids) {
    MetalDevice *instance = get_device_by_ID(id, lock);
    if (!instance) {
      continue;
    }
    const auto &snapshot = instance->kernel_snapshot[pso_type];
    if (snapshot && snapshot->kernels_md5 == kernels_md5) {
      instance->set_error(error);
    }
  }
}

std::shared_ptr<const MetalKernelSnapshot> MetalDevice::get_kernel_snapshot(
    MetalPipelineType pso_type) const
{
  thread_scoped_lock lock(existing_devices_mutex);
  return kernel_snapshot[pso_type];
}

const string &MetalDevice::error_message()
{
  if (!has_error.load(std::memory_order_acquire)) {
    static const string empty_str;
    return empty_str;
  }
  return error_msg;
}

BVHLayoutMask MetalDevice::get_bvh_layout_mask(const uint64_t /*kernel_features*/) const
{
  return use_metalrt ? BVH_LAYOUT_METAL : BVH_LAYOUT_BVH2;
}

void MetalDevice::set_error(const string &error)
{
  bool notify = false;
  {
    std::lock_guard<std::mutex> lock(error_mutex_);
    if (!has_error.load(std::memory_order_relaxed)) {
      error_msg = error.empty() ? "Unknown Metal error" : error;
      LOG_ERROR << error_msg;
      fflush(stderr);
      LOG_ERROR << "Refer to the Cycles GPU rendering documentation for possible solutions:\n"
                   "https://docs.blender.org/manual/en/latest/render/cycles/gpu_rendering.html\n";
      has_error.store(true, std::memory_order_release);
      notify = true;
    }
    else {
      LOG_ERROR << error;
      fflush(stderr);
    }
  }
  if (notify) {
    MetalDeviceKernels::notify_all(mtlDevice);
  }
}

MetalDevice::MetalDevice(const DeviceInfo &info, Stats &stats, Profiler &profiler, bool headless)
    : Device(info, stats, profiler, headless), image_info(this, "image_info", MEM_GLOBAL)
{
  @autoreleasepool {
    {
      /* Assign an ID for this device which we can use to query whether async shader compilation
       * requests are still relevant. */
      thread_scoped_lock lock(existing_devices_mutex);
      static int existing_devices_counter = 1;
      device_id = existing_devices_counter++;
      active_device_ids[device_id] = this;
    }

    mtlDevId = info.num;

    /* select chosen device */
    auto usable_devices = MetalInfo::get_usable_devices();
    assert(mtlDevId < usable_devices.size());
    mtlDevice = usable_devices[mtlDevId];
    metal_printf("Creating new Cycles Metal device: %s", info.description.c_str());

    /* Enable increased concurrent shader compiler limit.
     * This is also done by MTLContext::MTLContext, but only in GUI mode. */
    if (@available(macOS 13.3, *)) {
      [mtlDevice setShouldMaximizeConcurrentCompilation:YES];
    }

    max_threads_per_threadgroup = 512;

    use_metalrt = info.use_hardware_raytracing;
    if (const char *metalrt = getenv("CYCLES_METALRT")) {
      use_metalrt = (atoi(metalrt) != 0);
    }

    if (const char *str = getenv("CYCLES_METALRT_EXTENDED_LIMITS")) {
      use_metalrt_extended_limits = (atoi(str) != 0);
    }

#  if defined(MAC_OS_VERSION_15_0)
    /* Use "Ray tracing with per component motion interpolation" if available.
     * Requires Apple9 support (https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf). */
    if (use_metalrt && [mtlDevice supportsFamily:MTLGPUFamilyApple9]) {
      /* Concave motion paths weren't correctly bounded prior to macOS 15.6 (#136253). */
      if (@available(macos 15.6, *)) {
        use_pcmi = DebugFlags().metal.use_metalrt_pcmi;
      }
    }
#  endif

    if (getenv("CYCLES_DEBUG_METAL_CAPTURE_KERNEL")) {
      capture_enabled = true;
    }

    /* Create a global counter sampling buffer when kernel profiling is enabled.
     * There's a limit to the number of concurrent counter sampling buffers per device, so we
     * create one that can be reused by successive device queues. */
    if (auto *str = getenv("CYCLES_METAL_PROFILING")) {
      if (atoi(str) && [mtlDevice supportsCounterSampling:MTLCounterSamplingPointAtStageBoundary])
      {
        NSArray<id<MTLCounterSet>> *counterSets = [mtlDevice counterSets];

        NSError *error = nil;
        MTLCounterSampleBufferDescriptor *desc = [[MTLCounterSampleBufferDescriptor alloc] init];
        [desc setStorageMode:MTLStorageModeShared];
        [desc setLabel:@"CounterSampleBuffer"];
        [desc setSampleCount:MAX_SAMPLE_BUFFER_LENGTH];
        [desc setCounterSet:counterSets[0]];
        mtlCounterSampleBuffer = [mtlDevice newCounterSampleBufferWithDescriptor:desc
                                                                           error:&error];
        [mtlCounterSampleBuffer retain];
      }
    }

    /* Set kernel_specialization_level based on user preferences. */
    switch (info.kernel_optimization_level) {
      case KERNEL_OPTIMIZATION_LEVEL_OFF:
        kernel_specialization_level = PSO_GENERIC;
        break;
      default:
      case KERNEL_OPTIMIZATION_LEVEL_INTERSECT:
        kernel_specialization_level = PSO_SPECIALIZED_INTERSECT;
        break;
      case KERNEL_OPTIMIZATION_LEVEL_FULL:
        kernel_specialization_level = PSO_SPECIALIZED_SHADE;
        break;
    }

    if (auto *envstr = getenv("CYCLES_METAL_SPECIALIZATION_LEVEL")) {
      kernel_specialization_level = (MetalPipelineType)atoi(envstr);
    }
    metal_printf("kernel_specialization_level = %s",
                 kernel_type_as_string(
                     (MetalPipelineType)min((int)kernel_specialization_level, (int)PSO_NUM - 1)));

    /* Command queue for path-tracing work on the GPU. In a situation where multiple
     * MetalDeviceQueues are spawned from one MetalDevice, they share the same MTLCommandQueue.
     * This is thread safe and just as performant as each having their own instance. It also
     * adheres to best practices of maximizing the lifetime of each MTLCommandQueue. */
    mtlComputeCommandQueue = [mtlDevice newCommandQueue];

    /* Command queue for non-tracing work on the GPU. */
    mtlGeneralCommandQueue = [mtlDevice newCommandQueue];

#  if defined(MAC_OS_VERSION_15_0)
    if (@available(macos 15.0, *)) {
      if (DebugFlags().metal.use_residency_sets_if_available) {
        /* Use a residency set to declare all rendering resources up front, avoiding
         * the overhead of per-encoder useResource calls on every dispatch. */
        MTLResidencySetDescriptor *residency_set_desc = [[MTLResidencySetDescriptor alloc] init];
        residency_set_desc.label = @"CyclesResidencySet";
        residency_set_desc.initialCapacity = 512;
        NSError *error = nil;
        mtlResidencySet = [mtlDevice newResidencySetWithDescriptor:residency_set_desc
                                                             error:&error];
        [residency_set_desc release];

        /* Only enable residency sets if creation succeeded. Otherwise we fall back to the
         * per-encoder useResource path. */
        if (mtlResidencySet) {
          mtlResidencySet_enabled = true;
          [mtlComputeCommandQueue addResidencySet:mtlResidencySet];
        }
        else {
          metal_printf("Failed to create residency set: %s",
                       [[error localizedDescription] UTF8String]);
        }
      }
    }
#  endif

    image_bindings = [mtlDevice newBufferWithLength:8192 options:MTLResourceStorageModeShared];
    metal_mem_alloc(image_bindings);

    launch_params_buffer = [mtlDevice newBufferWithLength:sizeof(KernelParamsMetal)
                                                  options:MTLResourceStorageModeShared];
    metal_mem_alloc(launch_params_buffer);

    /* Cache unified pointer so we can write kernel params directly in place. */
    launch_params = (KernelParamsMetal *)launch_params_buffer.contents;
  }
}

MetalDevice::~MetalDevice()
{
  /* Cancel any async shader compilations that are in flight. */
  cancel();

  /* This lock safeguards against destruction during use (see other uses of
   * existing_devices_mutex). */
  thread_scoped_lock lock(existing_devices_mutex);

  /* Release textures that weren't already freed by tex_free. */
  for (int res = 0; res < image_info.size(); res++) {
    metal_mem_free(image_info_id_map[res]);
    image_info_id_map[res] = nil;
  }

  /* Queue resources for release, then run flush_delayed_free_list(). */
  free_bvh();
  metal_mem_free(launch_params_buffer);
  metal_mem_free(image_bindings);
  image_info.free();
  flush_delayed_free_list();

#  if defined(MAC_OS_VERSION_15_0)
  if (@available(macos 15.0, *)) {
    if (mtlResidencySet) {
      [mtlResidencySet endResidency];
      [mtlResidencySet release];
    }
  }
#  endif

  for (int i = 0; i < PSO_NUM; i++) {
    if (mtlLibrary[i]) {
      [mtlLibrary[i] release];
      mtlLibrary[i] = nil;
    }
  }

  if (zero_u32_pso_) {
    [zero_u32_pso_ release];
    zero_u32_pso_ = nil;
  }

  [mtlComputeCommandQueue release];
  [mtlGeneralCommandQueue release];
  if (mtlCounterSampleBuffer) {
    [mtlCounterSampleBuffer release];
  }
  [mtlDevice release];

  /* Release preprocessed Metal kernel source strings (15-25 MiB) when no Cycles MetalDevice
   * remains active (e.g., exiting Rendered Viewport or finishing a background render). */
  if (active_device_ids.empty()) {
    clear_metal_source_cache();
  }
}

void MetalDevice::add_to_residency_set(id<MTLResource> allocation)
{
#  if defined(MAC_OS_VERSION_15_0)
  if (@available(macos 15.0, *)) {
    if (allocation && mtlResidencySet) {
      std::lock_guard<std::mutex> residency_lock(mtlResidencySet_mutex);
      [mtlResidencySet addAllocation:allocation];
      mtlResidencySet_dirty.store(true, std::memory_order_release);
    }
  }
#  endif
}

void MetalDevice::remove_from_residency_set(id<MTLResource> allocation)
{
#  if defined(MAC_OS_VERSION_15_0)
  if (@available(macos 15.0, *)) {
    if (allocation && mtlResidencySet) {
      std::lock_guard<std::mutex> residency_lock(mtlResidencySet_mutex);
      [mtlResidencySet removeAllocation:allocation];
      mtlResidencySet_dirty.store(true, std::memory_order_release);
    }
  }
#  endif
}

void MetalDevice::metal_mem_alloc(id<MTLResource> allocation)
{
  if (allocation) {
    stats.mem_alloc(allocation.allocatedSize);
    add_to_residency_set(allocation);
  }
}

void MetalDevice::metal_mem_free(id<MTLResource> allocation)
{
  if (allocation) {
    stats.mem_free(allocation.allocatedSize);

    std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
    /* Remove from the residency set immediately, but don't commit until next enqueue. A resource
     * can be repurposed (e.g. a BVH refit) so a deferred removal can spuriously swap the
     * remove-then-add to be an add-then-remove. */
    remove_from_residency_set(allocation);

    /* Defer the actual [release] until flush_delayed_free_list(), so the object stays alive for
     * any command buffer still referencing it. */
    delayed_free_list.push_back(allocation);
  }
}

void MetalDevice::prepare_residency()
{
#  if defined(MAC_OS_VERSION_15_0)
  if (@available(macos 15.0, *)) {
    if (mtlResidencySet && mtlResidencySet_dirty.load(std::memory_order_acquire)) {
      std::lock_guard<std::mutex> residency_lock(mtlResidencySet_mutex);
      if (mtlResidencySet_dirty.load(std::memory_order_relaxed)) {
        [mtlResidencySet commit];
        mtlResidencySet_dirty.store(false, std::memory_order_release);
      }
    }
  }
#  endif
}

bool MetalDevice::support_device(const uint64_t /*kernel_features*/)
{
  return true;
}

bool MetalDevice::check_peer_access(Device * /*peer_device*/)
{
  assert(0);
  /* does peer access make sense? */
  return false;
}

bool MetalDevice::use_adaptive_compilation()
{
  return DebugFlags().metal.adaptive_compile;
}

bool MetalDevice::use_local_atomic_sort() const
{
  return DebugFlags().metal.use_local_atomic_sort;
}

string MetalDevice::preprocess_source(MetalPipelineType pso_type,
                                      const uint64_t kernel_features,
                                      string *source)
{
  string global_defines;
  if (use_adaptive_compilation()) {
    global_defines += "#define __KERNEL_FEATURES__ " + to_string(kernel_features) + "\n";
  }

  if (use_metalrt) {
    global_defines += "#define __KERNEL_METALRT__\n";
    if (motion_blur) {
      global_defines += "#define __METALRT_MOTION__\n";
    }
    if (use_metalrt_extended_limits) {
      global_defines += "#define __METALRT_EXTENDED_LIMITS__\n";
    }
  }

#  ifdef WITH_CYCLES_DEBUG
  global_defines += "#define WITH_CYCLES_DEBUG\n";
#  endif

  global_defines += "#define __KERNEL_METAL_APPLE__\n";
  if (@available(macos 14.0, *)) {
    /* Use Program Scope Global Built-ins, when available. */
    global_defines += "#define __METAL_GLOBAL_BUILTINS__\n";
  }
#  ifdef WITH_NANOVDB
  /* Compiling in NanoVDB results in a marginal drop in render performance,
   * so disable it for specialized PSOs when no images are using it. */
  if ((pso_type == PSO_GENERIC || using_nanovdb) && DebugFlags().metal.use_nanovdb) {
    global_defines += "#define WITH_NANOVDB\n";
  }
#  endif

#  if TARGET_CPU_ARM64
  global_defines += "#define __KERNEL_METAL_TARGET_CPU_ARM64__\n";
#  endif

  /* Replace specific KernelData "dot" dereferences with a Metal function_constant identifier of
   * the same character length. Build a string of all active constant values which is then hashed
   * in order to identify the PSO.
   */
  if (pso_type != PSO_GENERIC) {
    if (source) {
      const double starttime = time_dt();

#  define KERNEL_STRUCT_BEGIN(name, parent) \
    string_replace_same_length(*source, "kernel_data." #parent ".", "kernel_data_" #parent "_");

      bool next_member_is_specialized = true;

#  define KERNEL_STRUCT_MEMBER_DONT_SPECIALIZE next_member_is_specialized = false;

#  define KERNEL_STRUCT_MEMBER(parent, _type, name) \
    if (!next_member_is_specialized) { \
      string_replace( \
          *source, "kernel_data_" #parent "_" #name, "kernel_data." #parent ".__unused_" #name); \
      next_member_is_specialized = true; \
    }

#  include "kernel/data_template.h"

#  undef KERNEL_STRUCT_MEMBER
#  undef KERNEL_STRUCT_MEMBER_DONT_SPECIALIZE
#  undef KERNEL_STRUCT_BEGIN

      /* Replace "kernel_data.kernel_features" memory fetches with a function constant. */
      string_replace_same_length(
          *source, "kernel_data.kernel_features", "kernel_data_kernel_features");

      metal_printf("KernelData patching took %.1f ms", (time_dt() - starttime) * 1000.0);
    }

    /* Opt in to all of available specializations. This can be made more granular for the
     * PSO_SPECIALIZED_INTERSECT case in order to minimize the number of specialization requests,
     * but the overhead should be negligible as these are very quick to (re)build and aren't
     * serialized to disk via MTLBinaryArchives.
     */
    global_defines += "#define __KERNEL_USE_DATA_CONSTANTS__\n";
  }

  if (source) {
    *source = global_defines + *source;
  }

  MD5Hash md5;
  md5.append(global_defines);
  return md5.get_hex();
}

/* The generic and specialized Metal programs depend only on the included source and build
 * defines. Function constants and pipeline selection still belong to each device and scene. */
struct MetalKernelSource {
  string text;
  string defines_md5;
  string md5;
};

struct MetalSourceCache {
  std::mutex mutex;
  string directory;
  string base;
  std::shared_ptr<const MetalKernelSource> generic, specialized;
};

static MetalSourceCache &metal_source_cache()
{
  static MetalSourceCache cache;
  return cache;
}

static void clear_metal_source_cache()
{
  MetalSourceCache &cache = metal_source_cache();
  std::lock_guard<std::mutex> lock(cache.mutex);
  cache.directory.clear();
  cache.directory.shrink_to_fit();
  cache.base.clear();
  cache.base.shrink_to_fit();
  cache.generic.reset();
  cache.specialized.reset();
}

static std::shared_ptr<const MetalKernelSource> get_metal_source(MetalDevice &device,
                                                                MetalPipelineType type,
                                                                uint64_t features)
{
  /* A background render can create a fresh device for every frame. Retain one source per
   * program across renders. Both specialization levels use the same source. Outstanding
   * compiler jobs hold their own immutable references if either cache entry is replaced. */
  const bool use_cache = getenv("CYCLES_METAL_NO_SOURCE_CACHE") == nullptr;
  const string source_dir = path_get("source");
  const string defines_md5 = device.preprocess_source(type, features);

  MetalSourceCache &cache = metal_source_cache();
  std::lock_guard<std::mutex> lock(cache.mutex);
  auto &cached = (type == PSO_GENERIC) ? cache.generic : cache.specialized;
  const bool have_base = use_cache && cache.directory == source_dir && !cache.base.empty();
  if (have_base && cached && cached->defines_md5 == defines_md5) {
    return cached;
  }

  auto result = std::make_shared<MetalKernelSource>();
  if (have_base) {
    result->text = cache.base;
  }
  else {
    result->text = path_source_replace_includes("\n#include \"kernel/device/metal/kernel.metal\"\n",
                                                source_dir);
    if (use_cache) {
      cache.directory = source_dir;
      cache.base = result->text;
      cache.generic.reset();
      cache.specialized.reset();
    }
  }

  result->defines_md5 = device.preprocess_source(type, features, &result->text);
  MD5Hash md5;
  md5.append(result->text);
  result->md5 = md5.get_hex();
  if (use_cache) {
    cached = result;
  }
  return result;
}

static void hash_specialized_value(MD5Hash &md5, const int value)
{
  md5.append(reinterpret_cast<const uint8_t *>(&value), sizeof(value));
}

static void hash_specialized_value(MD5Hash &md5, const float value)
{
  md5.append(reinterpret_cast<const uint8_t *>(&value), sizeof(value));
}

static void hash_specialized_value(MD5Hash &md5, const float2 &value)
{
  const float components[2] = {value.x, value.y};
  md5.append(reinterpret_cast<const uint8_t *>(components), sizeof(components));
}

static void hash_specialized_value(MD5Hash &md5, const float4 &value)
{
  const float components[4] = {value.x, value.y, value.z, value.w};
  md5.append(reinterpret_cast<const uint8_t *>(components), sizeof(components));
}

id<MTLComputePipelineState> MetalDevice::get_zero_u32_pso()
{
  std::call_once(zero_u32_pso_once_, [&]() {
    @autoreleasepool {
      static NSString *const kZeroU32Source =
          @"#include <metal_stdlib>\n"
           "using namespace metal;\n"
           "kernel void cycles_zero_u32(device uint *buf [[buffer(0)]],\n"
           "                            constant uint &count [[buffer(1)]],\n"
           "                            uint gid [[thread_position_in_grid]])\n"
           "{\n"
           "  if (gid < count) {\n"
           "    buf[gid] = 0;\n"
           "  }\n"
           "}\n";
      NSError *error = nil;
      id<MTLLibrary> lib = [mtlDevice newLibraryWithSource:kZeroU32Source
                                                   options:nil
                                                     error:&error];
      if (lib) {
        id<MTLFunction> fn = [lib newFunctionWithName:@"cycles_zero_u32"];
        if (fn) {
          zero_u32_pso_ = [mtlDevice newComputePipelineStateWithFunction:fn error:&error];
          [fn release];
        }
        [lib release];
      }
    }
  });
  return zero_u32_pso_;
}

bool MetalDevice::load_kernels(const uint64_t _kernel_features)
{
  @autoreleasepool {
    kernel_features |= _kernel_features;

    /* check if GPU is supported */
    if (!support_device(kernel_features)) {
      return false;
    }

    /* Keep track of whether motion blur is enabled, so to enable/disable motion in BVH builds
     * This is necessary since objects may be reported to have motion if the Vector pass is
     * active, but may still need to be rendered without motion blur if that isn't active as well.
     */
    motion_blur = motion_blur || (kernel_features & KERNEL_FEATURE_OBJECT_MOTION);

    /* Only request generic kernels if they aren't cached in memory or already dispatched. */
    refresh_source_and_kernels_md5(PSO_GENERIC);
    bool should_dispatch = false;
    int this_device_id = 0;
    string dispatched_md5;
    {
      thread_scoped_lock lock(existing_devices_mutex);
      const auto &snapshot = kernel_snapshot[PSO_GENERIC];
      if (device_id != 0 && snapshot && !has_error.load(std::memory_order_acquire) &&
          !is_cancelled() && dispatched_compile_md5[PSO_GENERIC] != snapshot->kernels_md5 &&
          MetalDeviceKernels::should_load_kernels(this, PSO_GENERIC, snapshot, device_id))
      {
        dispatched_compile_md5[PSO_GENERIC] = snapshot->kernels_md5;
        dispatched_md5 = snapshot->kernels_md5;
        this_device_id = this->device_id;
        should_dispatch = true;
      }
    }
    if (should_dispatch) {
      if (MetalDeviceKernels::try_enter_async_task()) {
        /* If needed, load them asynchronously in order to responsively message progress to the
         * user. */
        auto compile_kernels_fn = ^() {
          bool async_tracked = true;
          struct AsyncGuard {
            bool &tracked;
            ~AsyncGuard()
            {
              if (tracked) {
                MetalDeviceKernels::exit_async_task();
              }
            }
          } guard{async_tracked};
          compile_and_load(this_device_id, PSO_GENERIC, &async_tracked);
        };

        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0),
                       compile_kernels_fn);
      }
      else {
        thread_scoped_lock lock(existing_devices_mutex);
        if (dispatched_compile_md5[PSO_GENERIC] == dispatched_md5) {
          dispatched_compile_md5[PSO_GENERIC].clear();
        }
      }
    }
  }
  return true;
}

void MetalDevice::refresh_source_and_kernels_md5(MetalPipelineType pso_type,
                                                 const KernelData *data_override)
{
  const uint64_t local_kernel_features = kernel_features;
  const bool local_use_metalrt = use_metalrt;
  const int local_max_threads = max_threads_per_threadgroup;
  const auto program = get_metal_source(*this, pso_type, local_kernel_features);

  KernelData local_data = {};
  if (pso_type != PSO_GENERIC) {
    if (data_override) {
      local_data = *data_override;
    }
    else if (launch_params) {
      local_data = launch_params->data;
    }
  }

  MD5Hash md5;
  if (pso_type != PSO_GENERIC) {
    /* Versioned exact-byte hashing of every specialized scalar/vector component (excluding struct
     * padding) prevents decimal float aliasing and invalidates legacy lossy cache entries. */
    md5.append("specialized_constants_v2\n");
    bool next_member_is_specialized = true;

#  define KERNEL_STRUCT_MEMBER_DONT_SPECIALIZE next_member_is_specialized = false;

    /* Add specialization constants to md5 so that 'get_best_pipeline' is able to return a suitable
     * match. */
#  define KERNEL_STRUCT_MEMBER(parent, _type, name) \
    if (next_member_is_specialized) { \
      md5.append(#parent "." #name "="); \
      hash_specialized_value(md5, _type(local_data.parent.name)); \
    } \
    else { \
      next_member_is_specialized = true; \
    }

#  include "kernel/data_template.h"

#  undef KERNEL_STRUCT_MEMBER
#  undef KERNEL_STRUCT_MEMBER_DONT_SPECIALIZE
  }

  md5.append("source_md5_v1:");
  md5.append(program->md5);
  if (local_use_metalrt) {
    md5.append(string_printf("metalrt_features=%llu", local_kernel_features & METALRT_FEATURE_MASK));
  }
  if (pso_type != PSO_GENERIC) {
    /* Include kernel_features since it's specialized but missed by the data_template loop. */
    md5.append(string_printf("kernel_features=%llu", local_data.kernel_features));
  }

  const string new_kernels_md5 = md5.get_hex();

  {
    thread_scoped_lock lock(existing_devices_mutex);
    const auto &existing = kernel_snapshot[pso_type];
    if (existing && source[pso_type] == program &&
        kernels_md5[pso_type] == new_kernels_md5 &&
        existing->kernel_features == local_kernel_features &&
        existing->use_metalrt == local_use_metalrt &&
        existing->max_threads_per_threadgroup == local_max_threads &&
        existing->has_kernel_data == (pso_type != PSO_GENERIC))
    {
      return;
    }

    auto snapshot = std::make_shared<MetalKernelSnapshot>();
    snapshot->kernels_md5 = new_kernels_md5;
    source[pso_type] = program;
    snapshot->kernel_features = local_kernel_features;
    snapshot->use_metalrt = local_use_metalrt;
    snapshot->max_threads_per_threadgroup = local_max_threads;
    if (pso_type != PSO_GENERIC) {
      snapshot->kernel_data_ = local_data;
      snapshot->has_kernel_data = true;
      snapshot->required_only = pso_type > kernel_specialization_level;
    }

    kernels_md5[pso_type] = snapshot->kernels_md5;
    kernel_snapshot[pso_type] = std::move(snapshot);
    md5_generation.fetch_add(1, std::memory_order_release);
  }
}

void MetalDevice::compile_and_load(const int device_id,
                                   MetalPipelineType pso_type,
                                   bool *async_tracked)
{
  @autoreleasepool {
    /* Thread-safe front-end compilation. Typically the MSL->AIR compilation can take a few
     * seconds, so we avoid blocking device tear-down if the user cancels a render immediately. */

    id<MTLDevice> mtlDevice = nil;
    id<MTLDevice> notify_mtl_device = nil;
    id<MTLLibrary> reused_library = nil;
    std::shared_ptr<const MetalKernelSource> program;
    string captured_kernels_md5;

    /* Safely gather any state required for the MSL->AIR compilation. */
    {
      thread_scoped_lock lock(existing_devices_mutex);

      /* Check whether the device still exists. */
      MetalDevice *instance = get_device_by_ID(device_id, lock);
      if (!instance) {
        metal_printf("Ignoring %s compilation request - device no longer exists",
                     kernel_type_as_string(pso_type));
        return;
      }

      const std::shared_ptr<const MetalKernelSnapshot> captured_snapshot =
          instance->kernel_snapshot[pso_type];
      captured_kernels_md5 = captured_snapshot ? captured_snapshot->kernels_md5 : string();
      notify_mtl_device = [instance->mtlDevice retain];

      auto clear_dispatched = [&]() {
        if (!captured_kernels_md5.empty() &&
            instance->dispatched_compile_md5[pso_type] == captured_kernels_md5)
        {
          instance->dispatched_compile_md5[pso_type].clear();
        }
      };

      if (!captured_snapshot || MetalDeviceKernels::is_shutting_down() ||
          instance->has_error.load(std::memory_order_acquire) || instance->is_cancelled())
      {
        clear_dispatched();
        lock.unlock();
        MetalDeviceKernels::notify_all(notify_mtl_device);
        [notify_mtl_device release];
        return;
      }

      if (!MetalDeviceKernels::should_load_kernels(
              instance, pso_type, captured_snapshot, device_id))
      {
        /* We already have a full set of matching pipelines which are cached or queued. Clear the
         * front-end dispatch reservation so future feature additions or cache evictions can
         * request newly needed pipelines cleanly. */
        clear_dispatched();
        metal_printf("Ignoring %s compilation request - kernels already requested",
                     kernel_type_as_string(pso_type));
        lock.unlock();
        MetalDeviceKernels::notify_all(notify_mtl_device);
        [notify_mtl_device release];
        return;
      }

      program = instance->source[pso_type];
      /* The checksum includes both the build defines and the expanded kernel source. */
      const bool allow_library_reuse = (getenv("CYCLES_METAL_NO_SOURCE_CACHE") == nullptr);
      if (allow_library_reuse) {
        for (int k = 0; k < PSO_NUM; k++) {
          if (instance->mtlLibrary[k] != nil &&
              instance->library_source_md5[k] == program->md5)
          {
            reused_library = [instance->mtlLibrary[k] retain];
            break;
          }
        }
      }

      if (!reused_library) {
        mtlDevice = [instance->mtlDevice retain];
      }
    }

    double starttime = time_dt();
    NSError *error = nullptr;
    id<MTLLibrary> mtlLibrary = reused_library;

    if (!mtlLibrary) {
      if (MetalDeviceKernels::is_shutting_down()) {
        [mtlDevice release];
        [notify_mtl_device release];
        return;
      }

      /* Perform the actual compilation using our cached context. The MetalDevice can safely
       * destruct in this time. */
      MTLCompileOptions *options = [[MTLCompileOptions alloc] init];

      /* The fast math mode, as `fastMathEnabled = YES` was: that property is deprecated since
       * macOS 15 in favor of `mathMode`. */
      options.mathMode = MTLMathModeFast;
      options.languageVersion = MTLLanguageVersion3_0;
#  if defined(MAC_OS_VERSION_14_0)
      if (@available(macos 14.0, *)) {
        options.languageVersion = MTLLanguageVersion3_1;
      }
#  endif
#  if defined(MAC_OS_VERSION_15_0)
      if (@available(macos 15.0, *)) {
        options.languageVersion = MTLLanguageVersion3_2;
        if (const char *loglevel = getenv("MTL_LOG_LEVEL")) {
          if (strcmp(loglevel, "MTLLogLevelDebug") == 0) {
            options.enableLogging = true;
          }
        }
      }
#  endif

      if (getenv("CYCLES_METAL_PROFILING") || getenv("CYCLES_METAL_DEBUG")) {
        path_write_text(path_cache_get(string_printf("%s.metal", kernel_type_as_string(pso_type))),
                        program->text);
      }

      /* Release async task tracking across Apple's blocking newLibraryWithSource: call so process
       * exit never stalls waiting for an uninterruptible background front-end compile; re-enter
       * afterwards and discard cleanly if shutdown already started. */
      bool paused_async_task = false;
      if (async_tracked && *async_tracked) {
        *async_tracked = false;
        MetalDeviceKernels::exit_async_task();
        paused_async_task = true;
      }

      mtlLibrary = [mtlDevice newLibraryWithSource:@(program->text.c_str())
                                           options:options
                                             error:&error];

      metal_printf("Front-end compilation finished in %.1f seconds (%s)",
                   time_dt() - starttime,
                   kernel_type_as_string(pso_type));

      [options release];
      [mtlDevice release];

      if (paused_async_task) {
        if (!MetalDeviceKernels::try_enter_async_task()) {
          if (mtlLibrary) {
            [mtlLibrary release];
          }
          [notify_mtl_device release];
          return;
        }
        *async_tracked = true;
      }
    }
    else {
      metal_printf("Reusing compiled MTLLibrary (%s)", kernel_type_as_string(pso_type));
    }

    /* Inactive preprocessor branches legitimately retain CPU-only includes. Let Metal
     * diagnose missing headers, then allow a fresh read after a failed compilation. */
    if (!mtlLibrary) {
      MetalSourceCache &cache = metal_source_cache();
      std::lock_guard<std::mutex> lock(cache.mutex);
      if (cache.generic == program || cache.specialized == program) {
        cache.base.clear();
        cache.generic.reset();
        cache.specialized.reset();
      }
    }

    bool blocking_pso_build = (getenv("CYCLES_METAL_PROFILING") ||
                               MetalDeviceKernels::is_benchmark_warmup());
    if (blocking_pso_build) {
      MetalDeviceKernels::wait_for_all();
      starttime = 0.0;
    }

    /* Save the compiled MTLLibrary and trigger the AIR->PSO builds (if the MetalDevice still
     * exists and the compiled source checksum still matches). Always clear the front-end
     * dispatch reservation on every exit path. */
    {
      thread_scoped_lock lock(existing_devices_mutex);
      if (MetalDevice *instance = get_device_by_ID(device_id, lock)) {
        auto clear_dispatched = [&](const string &md5_to_clear) {
          if (!md5_to_clear.empty() &&
              instance->dispatched_compile_md5[pso_type] == md5_to_clear)
          {
            instance->dispatched_compile_md5[pso_type].clear();
          }
        };

        if (mtlLibrary) {
          if (error && [error localizedDescription]) {
            LOG_WARNING << "MSL compilation messages: "
                        << [[error localizedDescription] UTF8String];
          }

          if (instance->source[pso_type]->md5 != program->md5) {
            metal_printf("Discarding stale %s MTLLibrary after source change",
                         kernel_type_as_string(pso_type));
            [mtlLibrary release];
            mtlLibrary = nil;
            clear_dispatched(captured_kernels_md5);
          }
          else {
            if (instance->mtlLibrary[pso_type]) {
              [instance->mtlLibrary[pso_type] release];
            }
            instance->mtlLibrary[pso_type] = mtlLibrary;
            instance->library_source_md5[pso_type] = program->md5;
            mtlLibrary = nil;

            /* Queue PSOs using the latest snapshot matching this MTLLibrary so any features added
             * during front-end compile (e.g. AO/Bevel/MNEE) are reconciled immediately. */
            const std::shared_ptr<const MetalKernelSnapshot> load_snapshot =
                instance->kernel_snapshot[pso_type];
            starttime = time_dt();
            if (load_snapshot) {
              MetalDeviceKernels::load(instance, pso_type, load_snapshot, device_id);
              clear_dispatched(load_snapshot->kernels_md5);
            }
            clear_dispatched(captured_kernels_md5);
          }
        }
        else {
          clear_dispatched(captured_kernels_md5);
          if (!MetalDeviceKernels::is_shutting_down()) {
            const char *err_str = (error && [error localizedDescription]) ?
                                      [[error localizedDescription] UTF8String] :
                                      "Unknown error";
            instance->set_error(string_printf("Failed to compile library:\n%s", err_str));
          }
        }
      }
      else if (mtlLibrary) {
        [mtlLibrary release];
        mtlLibrary = nil;
      }
    }

    MetalDeviceKernels::notify_all(notify_mtl_device);
    [notify_mtl_device release];

    if (starttime && blocking_pso_build) {
      MetalDeviceKernels::wait_for_all();

      metal_printf("Back-end compilation finished in %.1f seconds (%s)",
                   time_dt() - starttime,
                   kernel_type_as_string(pso_type));
    }
  }
}

bool MetalDevice::is_texture(const KernelImageInfo &info)
{
  return info.height > 0;
}

void MetalDevice::erase_allocation(device_memory &mem)
{
  mem.device_pointer = 0;
  mem.device_size = 0;

  auto it = metal_mem_map.find(&mem);
  if (it != metal_mem_map.end()) {
    MetalMem *mmem = it->second.get();

    /* blank out reference to resource in the launch params (fixes crash #94736) */
    if (mmem->pointer_index >= 0) {
      device_ptr *pointers = (device_ptr *)launch_params;
      pointers[mmem->pointer_index] = 0;
    }
    metal_mem_map.erase(it);
  }
}

bool MetalDevice::max_working_set_exceeded(const size_t safety_margin) const
{
  /* We're allowed to allocate beyond the safe working set size, but then if all resources are made
   * resident we will get command buffer failures at render time. */
  size_t available = [mtlDevice recommendedMaxWorkingSetSize] - safety_margin;
  return (stats.mem_used > available);
}

MetalDevice::MetalMem *MetalDevice::generic_alloc(device_memory &mem)
{
  @autoreleasepool {
    size_t size = mem.memory_size();

    mem.device_pointer = 0;

    id<MTLBuffer> metal_buffer = nil;
    MTLResourceOptions options = MTLResourceStorageModeShared;

    if (size > 0) {
      if (mem.type == MEM_DEVICE_ONLY && !capture_enabled) {
        options = MTLResourceStorageModePrivate;
      }

      metal_buffer = [mtlDevice newBufferWithLength:size options:options];

      if (!metal_buffer) {
        set_error("System is out of GPU memory");
        return nullptr;
      }
    }

    LOG_DEBUG << "Buffer allocate: " << mem.log_name() << ", "
              << string_human_readable_number(mem.memory_size()) << " bytes. ("
              << string_human_readable_size(mem.memory_size()) << ")";

    mem.device_size = metal_buffer.allocatedSize;
    metal_mem_alloc(metal_buffer);

    metal_buffer.label = [NSString stringWithFormat:@"%s", mem.log_name().c_str()];

    std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);

    assert(metal_mem_map.count(&mem) == 0); /* assert against double-alloc */
    unique_ptr<MetalMem> mmem = make_unique<MetalMem>();

    mmem->mem = &mem;
    mmem->mtlBuffer = metal_buffer;
    mmem->offset = 0;
    mmem->size = size;
    if (options != MTLResourceStorageModePrivate) {
      mmem->hostPtr = [metal_buffer contents];
    }
    else {
      mmem->hostPtr = nullptr;
    }

    /* encode device_pointer as (MetalMem*) in order to handle resource relocation and device
     * pointer recalculation */
    mem.device_pointer = device_ptr(mmem.get());

    if (metal_buffer.storageMode == MTLStorageModeShared) {
      /* Replace host pointer with our host allocation. */
      if (mem.host_pointer && mem.host_pointer != mmem->hostPtr) {
        memcpy(mmem->hostPtr, mem.host_pointer, size);

        host_free(mem.type, mem.host_pointer, mem.memory_size());
        mem.host_pointer = mmem->hostPtr;
      }
      mem.shared_pointer = mmem->hostPtr;
      mem.shared_counter++;
    }

    MetalMem *mmem_ptr = mmem.get();
    metal_mem_map[&mem] = std::move(mmem);

    if (max_working_set_exceeded()) {
      set_error("System is out of GPU memory");
      return nullptr;
    }

    return mmem_ptr;
  }
}

void MetalDevice::generic_copy_to(device_memory & /*mem*/)
{
  /* No need to copy - Apple Silicon has Unified Memory Architecture. */
}

void MetalDevice::generic_free(device_memory &mem)
{
  if (!mem.device_pointer) {
    return;
  }

  /* Host pointer should already have been freed at this point. If not we might
   * end up freeing shared memory and can't recover original host memory.
   * A separate host pointer remains after host_only_resize(). */
  assert(mem.host_pointer == nullptr || mem.host_pointer != mem.shared_pointer);

  std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
  MetalMem &mmem = *metal_mem_map.at(&mem);
  size_t size = mmem.size;

  bool free_mtlBuffer = true;

  /* If this is shared, reference counting is used to safely free memory. */
  if (mem.shared_pointer) {
    assert(mem.shared_counter > 0);
    if (--mem.shared_counter > 0) {
      free_mtlBuffer = false;
    }
  }

  if (free_mtlBuffer) {
    if (mem.host_pointer && mem.host_pointer == mem.shared_pointer) {
      /* Safely move the device-side data back to the host before it is freed.
       * We should actually never reach this code as it is inefficient, but
       * better than to crash if there is a bug. */
      assert(!"Metal device should not copy memory back to host");
      mem.host_pointer = mem.host_alloc(size);
      memcpy(mem.host_pointer, mem.shared_pointer, size);
    }

    mem.shared_pointer = nullptr;

    /* Free device memory. */
    metal_mem_free(mmem.mtlBuffer);
    mmem.mtlBuffer = nil;
  }

  erase_allocation(mem);
}

void MetalDevice::mem_alloc(device_memory &mem)
{
  if (mem.type == MEM_IMAGE_TEXTURE) {
    assert(!"mem_alloc not supported for images.");
  }
  else if (mem.type == MEM_GLOBAL) {
    generic_alloc(mem);
  }
  else {
    generic_alloc(mem);
  }
}

void MetalDevice::mem_copy_to(device_memory &mem)
{
  if (!mem.device_pointer) {
    if (mem.type == MEM_GLOBAL) {
      global_alloc(mem);
    }
    else if (mem.type == MEM_IMAGE_TEXTURE) {
      image_alloc((device_image &)mem);
    }
    else {
      generic_alloc(mem);
      generic_copy_to(mem);
    }
  }
  else if (mem.is_resident(this)) {
    if (mem.type == MEM_GLOBAL) {
      generic_copy_to(mem);
    }
    else if (mem.type == MEM_IMAGE_TEXTURE) {
      image_copy_to((device_image &)mem);
    }
    else {
      generic_copy_to(mem);
    }
  }
}

void MetalDevice::mem_move_to_host(device_memory & /*mem*/)
{
  /* Metal implements own mechanism for moving host memory. */
  assert(!"Metal does not support mem_move_to_host");
}

void MetalDevice::mem_copy_from(
    device_memory & /*mem*/, const size_t /*y*/, size_t /*w*/, const size_t /*h*/, size_t /*elem*/)
{
  /* No need to copy - Apple Silicon has Unified Memory Architecture. */
}

void MetalDevice::mem_or_from_device(device_memory & /*mem*/)
{
  /* No need to copy - Apple Silicon has Unified Memory Architecture. */
}

void MetalDevice::mem_zero(device_memory &mem)
{
  if (!mem.device_pointer) {
    mem_alloc(mem);
  }
  assert(mem.shared_pointer);
  memset(mem.shared_pointer, 0, mem.memory_size());
}

void MetalDevice::mem_free(device_memory &mem)
{
  if (mem.type == MEM_GLOBAL) {
    global_free(mem);
  }
  else if (mem.type == MEM_IMAGE_TEXTURE) {
    image_free((device_image &)mem);
  }
  else {
    generic_free(mem);
  }
}

device_ptr MetalDevice::mem_alloc_sub_ptr(device_memory & /*mem*/,
                                          size_t /*offset*/,
                                          size_t /*size*/)
{
  /* METAL_WIP - revive if necessary */
  assert(0);
  return 0;
}

void MetalDevice::cancel()
{
  /* Publish cancellation atomically and remove this device's ID from the list of active devices.
   * Any pending compilation requests originating solely from this session will be cancelled. */
  cancelled_.store(true, std::memory_order_release);
  {
    thread_scoped_lock lock(existing_devices_mutex);
    if (device_id) {
      active_device_ids.erase(device_id);
      device_id = 0;
    }
  }
  MetalDeviceKernels::notify_all(mtlDevice);
}

bool MetalDevice::is_ready(string &status) const
{
  if (has_error.load(std::memory_order_acquire) || is_cancelled() ||
      MetalDeviceKernels::is_shutting_down())
  {
    /* Avoid hanging if we had an error, were cancelled, or are shutting down. */
    return true;
  }

  std::shared_ptr<const MetalKernelSnapshot> generic_snapshot;
  bool front_end_in_flight = false;
  int this_device_id = 0;
  {
    thread_scoped_lock lock(existing_devices_mutex);
    generic_snapshot = kernel_snapshot[PSO_GENERIC];
    front_end_in_flight = !dispatched_compile_md5[PSO_GENERIC].empty();
    this_device_id = device_id;
  }

  int num_loaded = MetalDeviceKernels::get_loaded_kernel_count(
      this, PSO_GENERIC, generic_snapshot);
  if (num_loaded < DEVICE_KERNEL_NUM) {
    /* Self-heal if another session evicted a required generic variant while we were waiting and
     * no front-end compilation is currently dispatched. */
    if (!front_end_in_flight && generic_snapshot && this_device_id != 0 &&
        MetalDeviceKernels::has_missing_unqueued_generic_kernels(this, generic_snapshot))
    {
      bool should_redispatch = false;
      {
        thread_scoped_lock lock(existing_devices_mutex);
        if (device_id == this_device_id && kernel_snapshot[PSO_GENERIC] == generic_snapshot &&
            dispatched_compile_md5[PSO_GENERIC].empty() &&
            !has_error.load(std::memory_order_acquire) && !is_cancelled() &&
            MetalDeviceKernels::should_load_kernels(
                this, PSO_GENERIC, generic_snapshot, this_device_id))
        {
          dispatched_compile_md5[PSO_GENERIC] = generic_snapshot->kernels_md5;
          should_redispatch = true;
        }
      }
      if (should_redispatch) {
        if (MetalDeviceKernels::try_enter_async_task()) {
          auto compile_kernels_fn = ^() {
            bool async_tracked = true;
            struct AsyncGuard {
              bool &tracked;
              ~AsyncGuard()
              {
                if (tracked) {
                  MetalDeviceKernels::exit_async_task();
                }
              }
            } guard{async_tracked};
            compile_and_load(this_device_id, PSO_GENERIC, &async_tracked);
          };
          dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0),
                         compile_kernels_fn);
        }
        else {
          thread_scoped_lock lock(existing_devices_mutex);
          if (dispatched_compile_md5[PSO_GENERIC] == generic_snapshot->kernels_md5) {
            dispatched_compile_md5[PSO_GENERIC].clear();
          }
        }
      }
    }

    status = string_printf("%d / %d render kernels loaded (may take a few minutes the first time)",
                           num_loaded,
                           DEVICE_KERNEL_NUM);
    return false;
  }

  if (int num_requests = MetalDeviceKernels::num_incomplete_specialization_requests()) {
    status = string_printf("%d kernels to optimize", num_requests);
  }
  else if (kernel_specialization_level == PSO_SPECIALIZED_INTERSECT) {
    status = "Using optimized intersection kernels";
  }
  else if (kernel_specialization_level == PSO_SPECIALIZED_SHADE) {
    status = "Using optimized kernels";
  }

  metal_printf("MetalDevice::is_ready(...) --> true");
  return true;
}

void MetalDevice::wait_ready(int timeout_ms) const
{
  std::shared_ptr<const MetalKernelSnapshot> generic_snapshot = get_kernel_snapshot(PSO_GENERIC);
  MetalDeviceKernels::wait_ready(this, generic_snapshot, timeout_ms);
}

bool MetalDevice::set_bvh_limits(size_t instance_count, size_t max_prim_count)
{
  /* For object & primitive counts above a certain limit, MetalRT requires extended limits to be
   * built into the kernels, and when building BVHs. Following best practices, this should only
   * be enabled when necessary. See
   * https://developer.apple.com/documentation/metal/mtlaccelerationstructureusage/mtlaccelerationstructureusageextendedlimits?language=objc
   */

  const int standard_limits_max_prim_count = (1 << 28);
  const int standard_limits_max_instance_count = (1 << 24);

  bool using_metalrt_extended_limits_before = use_metalrt_extended_limits;

  /* Enable extended limits if object count exceeds max supported by standard limits.
   * Once enabled, it remains enabled for the lifetime of the device. */
  if (instance_count > standard_limits_max_instance_count ||
      max_prim_count > standard_limits_max_prim_count)
  {
    use_metalrt_extended_limits = true;
    metal_printf("Enabling MetalRT extended limits (max_prim_count = %zu, instance_count = %zu)",
                 max_prim_count,
                 instance_count);
  }

  /* All BVHs need to be rebuilt if the extended limits state changes. */
  return using_metalrt_extended_limits_before != use_metalrt_extended_limits;
}

void MetalDevice::optimize_for_scene(Scene *scene)
{
  @autoreleasepool {
    MetalPipelineType specialization_level = kernel_specialization_level;

    if (!scene->params.background) {
      /* In live viewport, don't specialize beyond intersection kernels for responsiveness. */
      specialization_level = (MetalPipelineType)min(specialization_level,
                                                    PSO_SPECIALIZED_INTERSECT);
    }

    const int max_level = int(specialization_level);
    if (max_level <= int(PSO_GENERIC) || has_error.load(std::memory_order_acquire) ||
        is_cancelled() || MetalDeviceKernels::is_shutting_down())
    {
      return;
    }

    /* Ensure specialized snapshots and checksums match the current scene before checking warm
     * archives or dispatching background compilation. */
    for (int level = 1; level <= max_level; level++) {
      const MetalPipelineType pso_type = MetalPipelineType(level);
      bool needs_refresh = false;
      {
        thread_scoped_lock lock(existing_devices_mutex);
        const auto &snap = kernel_snapshot[pso_type];
        needs_refresh = (!snap || !snap->has_kernel_data ||
                         snap->kernel_features != kernel_features);
      }
      if (needs_refresh) {
        refresh_source_and_kernels_md5(pso_type);
      }
    }

    /* In normal use, we always compile the specialized kernels in the background. */
    bool specialize_in_background = true;

    /* Block if a per-kernel profiling is enabled (ensure steady rendering rate). */
    if (getenv("CYCLES_METAL_PROFILING") != nullptr) {
      specialize_in_background = false;
    }

    /* Block during benchmark warm-up to ensure kernels are cached prior to the observed run. */
    if (MetalDeviceKernels::is_benchmark_warmup()) {
      specialize_in_background = false;
    }

    int this_device_id = 0;
    uint64_t my_gen = 0;
    bool should_dispatch = false;
    {
      thread_scoped_lock lock(existing_devices_mutex);
      if (device_id == 0 || has_error.load(std::memory_order_acquire) || is_cancelled()) {
        return;
      }
      /* Fast early-out if all requested specialized pipelines for the current snapshot are
       * already resident in memory (e.g. camera orbit / transform update with unchanged
       * specialized constants). */
      bool all_loaded = true;
      for (int level = 1; level <= max_level; level++) {
        const MetalPipelineType pso_type = MetalPipelineType(level);
        const auto &snap = kernel_snapshot[pso_type];
        if (!snap ||
            MetalDeviceKernels::get_loaded_kernel_count(this, pso_type, snap) != DEVICE_KERNEL_NUM)
        {
          all_loaded = false;
          break;
        }
      }
      if (all_loaded) {
        return;
      }
      this_device_id = device_id;
      if (specialize_in_background) {
        my_gen = ++specialization_requested_gen;
        specialization_requested_max_level = max_level;
        if (!specialization_dispatched) {
          specialization_dispatched = true;
          should_dispatch = true;
        }
      }
    }

    if (specialize_in_background) {
      if (should_dispatch) {
        if (MetalDeviceKernels::try_enter_async_task()) {
          auto bg_specialize_fn = ^() {
            bool async_tracked = true;
            struct AsyncGuard {
              bool &tracked;
              ~AsyncGuard()
              {
                if (tracked) {
                  MetalDeviceKernels::exit_async_task();
                }
              }
            } guard{async_tracked};

            @autoreleasepool {
              while (!MetalDeviceKernels::is_shutting_down()) {
                /* Wait until PSO_GENERIC finishes loading so background specialization never
                 * contends with MTLCompilerService or delays Session::is_ready(). */
                bool aborted = false;
                while (true) {
                  id<MTLDevice> wait_mtl_device = nil;
                  uint64_t wait_version = 0;
                  bool done_waiting = false;
                  {
                    thread_scoped_lock lock(existing_devices_mutex);
                    MetalDevice *instance = get_device_by_ID(this_device_id, lock);
                    if (!instance || instance->has_error.load(std::memory_order_acquire) ||
                        instance->is_cancelled() || MetalDeviceKernels::is_shutting_down())
                    {
                      if (instance) {
                        instance->specialization_dispatched = false;
                      }
                      aborted = true;
                      done_waiting = true;
                    }
                    else {
                      wait_version = MetalDeviceKernels::get_cache_version(instance->mtlDevice);
                      if (MetalDeviceKernels::get_loaded_kernel_count(
                              instance, PSO_GENERIC, instance->kernel_snapshot[PSO_GENERIC]) ==
                          DEVICE_KERNEL_NUM)
                      {
                        done_waiting = true;
                      }
                      else {
                        wait_mtl_device = [instance->mtlDevice retain];
                      }
                    }
                  }
                  if (done_waiting) {
                    break;
                  }
                  MetalDeviceKernels::wait_for_progress(wait_mtl_device, wait_version, 10);
                  [wait_mtl_device release];
                }

                if (aborted) {
                  break;
                }

                uint64_t target_gen = 0;
                int target_max_level = int(PSO_GENERIC);
                id<MTLDevice> notify_dev = nil;
                {
                  thread_scoped_lock lock(existing_devices_mutex);
                  MetalDevice *instance = get_device_by_ID(this_device_id, lock);
                  if (!instance || instance->has_error.load(std::memory_order_acquire) ||
                      instance->is_cancelled() || MetalDeviceKernels::is_shutting_down())
                  {
                    if (instance) {
                      instance->specialization_dispatched = false;
                    }
                    break;
                  }
                  target_gen = instance->specialization_requested_gen;
                  target_max_level = instance->specialization_requested_max_level;
                  notify_dev = [instance->mtlDevice retain];
                }

                for (int level = 1; level <= target_max_level; level++) {
                  if (!async_tracked || MetalDeviceKernels::is_shutting_down() ||
                      MetalDevice::is_device_cancelled(this_device_id))
                  {
                    aborted = true;
                    break;
                  }
                  compile_and_load(this_device_id, MetalPipelineType(level), &async_tracked);
                  if (!async_tracked) {
                    /* Shutdown occurred while blocked in newLibraryWithSource:; exit immediately
                     * without touching ShaderCache or MetalDevice statics. */
                    [notify_dev release];
                    return;
                  }
                }

                bool has_newer_request = false;
                {
                  thread_scoped_lock lock(existing_devices_mutex);
                  MetalDevice *instance = get_device_by_ID(this_device_id, lock);
                  if (instance) {
                    instance->specialization_completed_gen = target_gen;
                    if (!aborted && !MetalDeviceKernels::is_shutting_down() &&
                        !instance->has_error.load(std::memory_order_acquire) &&
                        !instance->is_cancelled() &&
                        instance->specialization_requested_gen > target_gen)
                    {
                      has_newer_request = true;
                    }
                    else {
                      instance->specialization_dispatched = false;
                    }
                  }
                }
                MetalDeviceKernels::notify_all(notify_dev);
                [notify_dev release];

                if (!has_newer_request) {
                  break;
                }
              }
            }
          };
          dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0),
                         bg_specialize_fn);
        }
        else {
          thread_scoped_lock lock(existing_devices_mutex);
          specialization_dispatched = false;
          return;
        }
      }

      if (scene->params.background && max_level >= PSO_SPECIALIZED_SHADE) {
        std::shared_ptr<const MetalKernelSnapshot> generic_snap;
        std::shared_ptr<const MetalKernelSnapshot> intersect_snap;
        std::shared_ptr<const MetalKernelSnapshot> shade_snap;
        bool warm_archives_cached = false;
        {
          thread_scoped_lock lock(existing_devices_mutex);
          generic_snap = kernel_snapshot[PSO_GENERIC];
          intersect_snap = kernel_snapshot[PSO_SPECIALIZED_INTERSECT];
          shade_snap = kernel_snapshot[PSO_SPECIALIZED_SHADE];
          if (generic_snap && intersect_snap && shade_snap) {
            const bool generic_cached =
                MetalDeviceKernels::get_loaded_kernel_count(this, PSO_GENERIC, generic_snap) ==
                    DEVICE_KERNEL_NUM ||
                MetalDeviceKernels::has_cached_binary_archive(
                    this,
                    DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE,
                    PSO_GENERIC,
                    generic_snap->kernels_md5);
            const bool specialized_cached =
                MetalDeviceKernels::get_loaded_kernel_count(
                    this, PSO_SPECIALIZED_SHADE, shade_snap) == DEVICE_KERNEL_NUM ||
                MetalDeviceKernels::has_cached_binary_archive(
                    this,
                    DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE,
                    PSO_SPECIALIZED_SHADE,
                    shade_snap->kernels_md5);
            warm_archives_cached = generic_cached && specialized_cached;
          }
        }

        if (warm_archives_cached) {
          /* Both generic and specialized archives already exist on disk (typically ~15-30ms to
           * load once PSO_GENERIC is ready). Wait briefly so sample 0 starts directly on
           * PSO_SPECIALIZED_SHADE instead of burning the initial sample batch on slower
           * PSO_GENERIC, while capping the wait so a system MTLLibrary cache miss never stalls
           * sync. */
          const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(350);
          while (true) {
            id<MTLDevice> wait_mtl_device = nil;
            uint64_t wait_version = 0;
            bool done_waiting = false;
            {
              thread_scoped_lock lock(existing_devices_mutex);
              MetalDevice *instance = get_device_by_ID(this_device_id, lock);
              if (!instance || instance->has_error.load(std::memory_order_acquire) ||
                  instance->is_cancelled() || MetalDeviceKernels::is_shutting_down())
              {
                done_waiting = true;
              }
              else {
                wait_version = MetalDeviceKernels::get_cache_version(instance->mtlDevice);
                const bool specialized_ready =
                    (MetalDeviceKernels::get_loaded_kernel_count(
                         instance, PSO_SPECIALIZED_INTERSECT, intersect_snap) ==
                         DEVICE_KERNEL_NUM &&
                     MetalDeviceKernels::get_loaded_kernel_count(
                         instance, PSO_SPECIALIZED_SHADE, shade_snap) == DEVICE_KERNEL_NUM);
                const bool specialized_finished_with_fallback =
                    (instance->specialization_completed_gen >= my_gen &&
                     MetalDeviceKernels::num_incomplete_specialization_requests() == 0);
                if (specialized_ready || specialized_finished_with_fallback) {
                  done_waiting = true;
                }
                else {
                  wait_mtl_device = [instance->mtlDevice retain];
                }
              }
            }
            if (done_waiting) {
              break;
            }
            const auto now = std::chrono::steady_clock::now();
            if (now >= deadline) {
              [wait_mtl_device release];
              break;
            }
            const int remaining_ms = int(
                std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count());
            if (remaining_ms <= 0) {
              [wait_mtl_device release];
              break;
            }
            MetalDeviceKernels::wait_for_progress(
                wait_mtl_device, wait_version, min(remaining_ms, 10));
            [wait_mtl_device release];
          }
        }
      }
    }
    else {
      for (int level = 1; level <= max_level; level++) {
        compile_and_load(this_device_id, MetalPipelineType(level));
      }
    }
  }
}

void MetalDevice::const_copy_to(const char *name, void *host, const size_t size)
{
  if (strcmp(name, "data") == 0) {
    assert(size == sizeof(KernelData));
    memcpy((uint8_t *)&launch_params->data, host, sizeof(KernelData));

    /* Refresh immutable compilation snapshots & checksums for specialized kernel sets from the
     * incoming KernelData buffer. */
    const KernelData *incoming_data = static_cast<const KernelData *>(host);
    /* Some MetalRT kernels need scene constants even with optional optimizations disabled.
     * Keep their snapshots current across scene edits. */
    int max_level = int(kernel_specialization_level);
    if (use_metalrt && (kernel_features & KERNEL_FEATURE_TRANSPARENT)) {
      max_level = int(PSO_SPECIALIZED_SHADE);
    }
    else if (use_metalrt && (kernel_features & KERNEL_FEATURE_MNEE)) {
      max_level = std::max(max_level, int(PSO_SPECIALIZED_INTERSECT));
    }
    for (int level = 1; level <= max_level; level++) {
      refresh_source_and_kernels_md5(MetalPipelineType(level), incoming_data);
    }
    return;
  }

  auto update_launch_pointers = [&](size_t offset, void *data, const size_t pointers_size) {
    uint64_t *addresses = (uint64_t *)((uint8_t *)launch_params + offset);

    MetalMem **mmem = (MetalMem **)data;
    int pointer_count = pointers_size / sizeof(device_ptr);
    int pointer_index = offset / sizeof(device_ptr);
    for (int i = 0; i < pointer_count; i++) {
      addresses[i] = 0;
      if (mmem[i]) {
        mmem[i]->pointer_index = pointer_index + i;
        if (mmem[i]->mtlBuffer) {
          addresses[i] = mmem[i]->mtlBuffer.gpuAddress;
        }
      }
    }
  };

  /* Update data storage pointers in launch parameters. */
  if (strcmp(name, "integrator_state") == 0) {
    /* IntegratorStateGPU is contiguous pointers up until sort_partition_divisor. */
    const size_t pointer_block_size = offsetof(IntegratorStateGPU, sort_partition_divisor);
    update_launch_pointers(
        offsetof(KernelParamsMetal, integrator_state), host, pointer_block_size);

    /* Ensure the non-pointers part of IntegratorStateGPU is copied (this is the proper fix for
     * #144713). */
    memcpy((uint8_t *)&launch_params->integrator_state + pointer_block_size,
           (uint8_t *)host + pointer_block_size,
           sizeof(IntegratorStateGPU) - pointer_block_size);
  }
#  define KERNEL_DATA_ARRAY(data_type, tex_name) \
    else if (strcmp(name, #tex_name) == 0) \
    { \
      update_launch_pointers(offsetof(KernelParamsMetal, tex_name), host, size); \
    }
#  include "kernel/data_arrays.h"
#  undef KERNEL_DATA_ARRAY
}

void MetalDevice::global_alloc(device_memory &mem)
{
  if (mem.is_resident(this)) {
    generic_alloc(mem);
    generic_copy_to(mem);
  }

  const_copy_to(mem.global_name(), &mem.device_pointer, sizeof(mem.device_pointer));
}

void MetalDevice::global_free(device_memory &mem)
{
  if (mem.is_resident(this) && mem.device_pointer) {
    generic_free(mem);
  }
}

void MetalDevice::image_alloc_as_buffer(device_image &mem)
{
  MetalDevice::MetalMem *mmem = generic_alloc(mem);
  generic_copy_to(mem);

  std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);

  /* Resize once. Only on the host, kernels may be executing. The device buffer is reallocated
   * in MetalDeviceQueue::load_image_info(). */
  const uint image_info_id = mem.image_info_id;
  if (image_info_id >= image_info.size()) {
    /* Geometric growth to amortize reallocation cost. */
    const size_t new_size = max(size_t(image_info_id) + 128, image_info.size() * 2);
    image_info.host_only_resize(new_size);
    image_info_id_map.resize(new_size);
  }

  image_info[image_info_id] = mem.info;
  image_info_id_map[image_info_id] = mmem->mtlBuffer;
  image_info_epoch_.fetch_add(1, std::memory_order_release);

  if (is_nanovdb_type(mem.info.data_type)) {
    using_nanovdb = true;
  }
}

void MetalDevice::image_alloc(device_image &mem)
{
  @autoreleasepool {
    /* Check that dimensions fit within maximum allowable size.
     * If 1D texture is allocated, use 1D buffer.
     * See: https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf */
    if (mem.data_height > 0) {
      if (mem.data_width > 16384 || mem.data_height > 16384) {
        set_error(string_printf(
            "Texture exceeds maximum allowed size of 16384 x 16384 (requested: %zu x %zu)",
            mem.data_width,
            mem.data_height));
        return;
      }
    }

    /* General variables for both architectures */
    size_t size = mem.memory_size();

    /* sampler_index maps into the GPU's constant 'metal_samplers' array */
    uint64_t sampler_index = mem.info.extension;
    if (mem.info.interpolation != INTERPOLATION_CLOSEST) {
      sampler_index += 4;
    }

    /* Image Texture Storage */
    MTLPixelFormat format;
    switch (mem.data_type) {
      case TYPE_UCHAR: {
        MTLPixelFormat formats[] = {MTLPixelFormatR8Unorm,
                                    MTLPixelFormatRG8Unorm,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA8Unorm};
        format = formats[mem.data_elements - 1];
      } break;
      case TYPE_UINT16: {
        MTLPixelFormat formats[] = {MTLPixelFormatR16Unorm,
                                    MTLPixelFormatRG16Unorm,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA16Unorm};
        format = formats[mem.data_elements - 1];
      } break;
      case TYPE_UINT: {
        MTLPixelFormat formats[] = {MTLPixelFormatR32Uint,
                                    MTLPixelFormatRG32Uint,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA32Uint};
        format = formats[mem.data_elements - 1];
      } break;
      case TYPE_INT: {
        MTLPixelFormat formats[] = {MTLPixelFormatR32Sint,
                                    MTLPixelFormatRG32Sint,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA32Sint};
        format = formats[mem.data_elements - 1];
      } break;
      case TYPE_FLOAT: {
        MTLPixelFormat formats[] = {MTLPixelFormatR32Float,
                                    MTLPixelFormatRG32Float,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA32Float};
        format = formats[mem.data_elements - 1];
      } break;
      case TYPE_HALF: {
        MTLPixelFormat formats[] = {MTLPixelFormatR16Float,
                                    MTLPixelFormatRG16Float,
                                    MTLPixelFormatInvalid,
                                    MTLPixelFormatRGBA16Float};
        format = formats[mem.data_elements - 1];
      } break;
      default:
        assert(0);
        return;
    }

    assert(format != MTLPixelFormatInvalid);

    id<MTLTexture> mtlTexture = nil;
    size_t src_pitch = mem.data_width * datatype_size(mem.data_type) * mem.data_elements;

    if (mem.data_height > 0) {
      /* 2D texture */
      MTLTextureDescriptor *desc;

      desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                width:mem.data_width
                                                               height:mem.data_height
                                                            mipmapped:NO];

      desc.storageMode = MTLStorageModeShared;
      desc.usage = MTLTextureUsageShaderRead;

      /* Disallow lossless texture compression. Path-tracing texture access patterns are very
       * random, and cache reuse gains are typically too low to offset the decompression overheads.
       */
      desc.allowGPUOptimizedContents = false;

      LOG_DEBUG << "Texture 2D allocate: " << mem.log_name() << ", "
                << string_human_readable_number(mem.memory_size()) << " bytes. ("
                << string_human_readable_size(mem.memory_size()) << ")";

      mtlTexture = [mtlDevice newTextureWithDescriptor:desc];
      if (!mtlTexture) {
        set_error("System is out of GPU memory");
        return;
      }

      [mtlTexture replaceRegion:MTLRegionMake2D(0, 0, mem.data_width, mem.data_height)
                    mipmapLevel:0
                      withBytes:mem.host_pointer
                    bytesPerRow:src_pitch];

      /* Immutable full 2D textures on single-device Apple Silicon unified memory no longer need
       * their duplicate CPU host allocation once copied into the MTLTexture. */
      if (mem.host_can_free_after_copy) {
        mem.host_only_free();
      }
    }
    else {
      /* 1D image, using linear memory. */
      image_alloc_as_buffer(mem);
      return;
    }

    mem.device_pointer = (device_ptr)mtlTexture;
    mem.device_size = size;
    metal_mem_alloc(mtlTexture);

    std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
    unique_ptr<MetalMem> mmem = make_unique<MetalMem>();
    mmem->mem = &mem;
    mmem->mtlTexture = mtlTexture;
    metal_mem_map[&mem] = std::move(mmem);

    /* Resize once. Only on the host, kernels may be executing. The device buffers are
     * reallocated in MetalDeviceQueue::load_image_info(). */
    const uint image_info_id = mem.image_info_id;
    if (image_info_id >= image_info.size()) {
      /* Geometric growth to amortize reallocation cost. */
      const size_t new_size = max(size_t(image_info_id) + 128, image_info.size() * 2);
      image_info.host_only_resize(new_size);
      image_info_id_map.resize(new_size);
    }

    /* Set Mapping. */
    image_info_id_map[image_info_id] = mtlTexture;
    image_info[image_info_id] = mem.info;
    image_info[image_info_id].data = uint64_t(image_info_id) | (sampler_index << 32);
    image_info_epoch_.fetch_add(1, std::memory_order_release);

    if (max_working_set_exceeded()) {
      set_error("System is out of GPU memory");
    }
  }
}

void MetalDevice::image_copy_to(device_image &mem)
{
  if (mem.is_resident(this)) {
    const size_t src_pitch = mem.data_width * datatype_size(mem.data_type) * mem.data_elements;

    if (mem.data_height > 0) {
      if (mem.host_pointer == nullptr) {
        return;
      }
      id<MTLTexture> mtlTexture;
      {
        std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
        mtlTexture = metal_mem_map.at(&mem)->mtlTexture;
      }
      [mtlTexture replaceRegion:MTLRegionMake2D(0, 0, mem.data_width, mem.data_height)
                    mipmapLevel:0
                      withBytes:mem.host_pointer
                    bytesPerRow:src_pitch];

      /* Immutable full 2D textures on single-device Apple Silicon unified memory no longer need
       * their duplicate CPU host allocation once copied into the MTLTexture. */
      if (mem.host_can_free_after_copy) {
        mem.host_only_free();
      }
    }
    else {
      generic_copy_to(mem);
      image_info_epoch_.fetch_add(1, std::memory_order_release);
    }
  }
}

void MetalDevice::image_free(device_image &mem)
{
  std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
  int image_info_id = mem.image_info_id;
  if (mem.data_height == 0) {
    generic_free(mem);
  }
  else if (metal_mem_map.contains(&mem)) {
    MetalMem &mmem = *metal_mem_map.at(&mem);

    /* Free bindless texture. */
    metal_mem_free(mmem.mtlTexture);
    mmem.mtlTexture = nil;
    erase_allocation(mem);
  }
  image_info_id_map[image_info_id] = nil;
  image_info_epoch_.fetch_add(1, std::memory_order_release);
}

unique_ptr<DeviceQueue> MetalDevice::gpu_queue_create()
{
  return make_unique<MetalDeviceQueue>(this);
}

bool MetalDevice::should_use_graphics_interop(const GraphicsInteropDevice &interop_device,
                                              const bool /*log*/)
{
  /* Always supported with unified memory. */
  return interop_device.type == GraphicsInteropDevice::METAL;
}

void *MetalDevice::get_native_buffer(device_ptr ptr)
{
  return ((MetalMem *)ptr)->mtlBuffer;
}

void MetalDevice::flush_delayed_free_list()
{
  /* free any Metal buffers that may have been freed by host while a command
   * buffer was being generated. This function should be called after each
   * completion of a command buffer */
  std::lock_guard<std::recursive_mutex> lock(metal_mem_map_mutex);
  for (auto &it : delayed_free_list) {
    [it release];
  }
  delayed_free_list.clear();
}

void MetalDevice::build_bvh(BVH *bvh, Progress &progress, bool refit)
{
  @autoreleasepool {
    if (bvh->params.bvh_layout == BVH_LAYOUT_BVH2) {
      Device::build_bvh(bvh, progress, refit);
      return;
    }

    BVHMetal *bvh_metal = static_cast<BVHMetal *>(bvh);
    bvh_metal->motion_blur = motion_blur;
    bvh_metal->use_pcmi = use_pcmi;
    bvh_metal->extended_limits = use_metalrt_extended_limits;
    if (bvh_metal->build(progress, mtlDevice, mtlGeneralCommandQueue, refit)) {

      if (bvh->params.top_level) {
        update_bvh(bvh_metal);
      }
    }

    if (max_working_set_exceeded()) {
      set_error("System is out of GPU memory");
    }
  }
}

void MetalDevice::free_bvh()
{
  /* metal_mem_free defers the actual release via delayed_free_list,
   * since the old BVH may still be referenced by an in-flight command buffer. */
  for (id<MTLAccelerationStructure> &blas : unique_blas_array) {
    metal_mem_free(blas);
  }
  unique_blas_array.clear();
  blas_array.clear();

  if (blas_buffer) {
    metal_mem_free(blas_buffer);
    blas_buffer = nil;
  }

  if (accel_struct) {
    metal_mem_free(accel_struct);
    accel_struct = nil;
  }

  blas_epoch_.fetch_add(1, std::memory_order_release);
}

void MetalDevice::update_bvh(BVHMetal *bvh_metal)
{
  /* Wave 2 fast-path: when a dynamic TLAS refit kept the exact same BLAS set, swap ONLY the
   * TLAS in the residency set without tearing down all BLASes or reallocating blas_buffer. */
  if (bvh_metal && bvh_metal->last_tlas_refit_same_blases && blas_buffer != nil &&
      unique_blas_array == bvh_metal->unique_blas_array && blas_array == bvh_metal->blas_array)
  {
    if (accel_struct != bvh_metal->accel_struct) {
      if (accel_struct) {
        metal_mem_free(accel_struct);
      }
      accel_struct = bvh_metal->accel_struct;
      [accel_struct retain];
      metal_mem_alloc(accel_struct);
    }
    return;
  }

  free_bvh();

  if (!bvh_metal) {
    return;
  }

  accel_struct = bvh_metal->accel_struct;
  unique_blas_array = bvh_metal->unique_blas_array;
  blas_array = bvh_metal->blas_array;

  /* Memory tracking and residency are managed here (not in BVHMetal::set_accel_struct)
   * to pair with free_bvh and reflect actual device ownership. */
  metal_mem_alloc(accel_struct);

  [accel_struct retain];
  for (id<MTLAccelerationStructure> &blas : unique_blas_array) {
    [blas retain];
    metal_mem_alloc(blas);
  }

  // Allocate required buffers for BLAS array.
  uint64_t buffer_size = blas_array.size() * sizeof(uint64_t);
  blas_buffer = [mtlDevice newBufferWithLength:buffer_size options:MTLResourceStorageModeShared];
  metal_mem_alloc(blas_buffer);
  blas_epoch_.fetch_add(1, std::memory_order_release);
}

CCL_NAMESPACE_END

#endif
