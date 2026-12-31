/* SPDX-FileCopyrightText: 2011-2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#if defined(WITH_OPENIMAGEDENOISE)

#  include "integrator/denoiser_oidn_gpu.h"

#  include <algorithm>
#  include <cstdlib>
#  include <future>
#  include <mutex>
#  include <vector>

#  include "device/device.h"
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
#    include "device/metal/device.h"
#  endif
#  include "device/oneapi/device_impl.h"
#  include "device/queue.h"

#  include "session/buffers.h"

#  include "util/log.h"
#  include "util/path.h"

#  if OIDN_VERSION_MAJOR < 2
#    define oidnSetFilterBool oidnSetFilter1b
#    define oidnSetFilterInt oidnSetFilter1i
#    define oidnExecuteFilterAsync oidnExecuteFilter
#  endif

CCL_NAMESPACE_BEGIN

#  if OIDN_VERSION < 20300
static const char *oidn_device_type_to_string(const OIDNDeviceType type)
{
  switch (type) {
    case OIDN_DEVICE_TYPE_DEFAULT:
      return "DEFAULT";
    case OIDN_DEVICE_TYPE_CPU:
      return "CPU";

      /* The initial GPU support was added in OIDN 2.0. */
#    if OIDN_VERSION_MAJOR >= 2
    case OIDN_DEVICE_TYPE_SYCL:
      return "SYCL";
    case OIDN_DEVICE_TYPE_CUDA:
      return "CUDA";
    case OIDN_DEVICE_TYPE_HIP:
      return "HIP";
#    endif

      /* The Metal support was added in OIDN 2.2. */
#    if (OIDN_VERSION_MAJOR > 2) || ((OIDN_VERSION_MAJOR == 2) && (OIDN_VERSION_MINOR >= 2))
    case OIDN_DEVICE_TYPE_METAL:
      return "METAL";
#    endif
  }
  return "UNKNOWN";
}
#  endif

bool OIDNDenoiserGPU::is_device_supported(const DeviceInfo &device)
{
#  if OIDN_VERSION >= 20300
  if (device.type == DEVICE_MULTI) {
    for (const DeviceInfo &multi_device : device.multi_devices) {
      if (multi_device.type != DEVICE_CPU && multi_device.denoisers & DENOISER_OPENIMAGEDENOISE) {
        return true;
      }
    }

    return false;
  }

  return device.denoisers & DENOISER_OPENIMAGEDENOISE;
#  else
  if (device.type == DEVICE_MULTI) {
    for (const DeviceInfo &multi_device : device.multi_devices) {
      if (multi_device.type != DEVICE_CPU && is_device_supported(multi_device)) {
        return true;
      }
    }

    return false;
  }

  LOG_TRACE << "Checking device " << device.description << " (" << device.id
            << ") for OIDN GPU support";

  int device_type = OIDN_DEVICE_TYPE_DEFAULT;
  switch (device.type) {
#    ifdef OIDN_DEVICE_SYCL
    case DEVICE_ONEAPI:
      device_type = OIDN_DEVICE_TYPE_SYCL;
      break;
#    endif
#    ifdef OIDN_DEVICE_HIP
    case DEVICE_HIP:
      device_type = OIDN_DEVICE_TYPE_HIP;
      break;
#    endif
#    ifdef OIDN_DEVICE_CUDA
    case DEVICE_CUDA:
    case DEVICE_OPTIX:
      device_type = OIDN_DEVICE_TYPE_CUDA;
      break;
#    endif
#    ifdef OIDN_DEVICE_METAL
    case DEVICE_METAL: {
      const int num_devices = oidnGetNumPhysicalDevices();
      LOG_TRACE << "Found " << num_devices << " OIDN device(s)";
      for (int i = 0; i < num_devices; i++) {
        const int type = oidnGetPhysicalDeviceInt(i, "type");
        const char *name = oidnGetPhysicalDeviceString(i, "name");
        LOG_TRACE << "OIDN device " << i << ": name=\"" << name
                  << "\", type=" << oidn_device_type_to_string(OIDNDeviceType(type));
        if (type == OIDN_DEVICE_TYPE_METAL) {
          if (device.id.find(name) != std::string::npos) {
            LOG_TRACE << "OIDN device name matches the Cycles device name";
            return true;
          }
        }
      }
      LOG_TRACE << "No matched OIDN device found";
      return false;
    }
#    endif
    case DEVICE_CPU:
      /* This is the GPU denoiser - CPU devices shouldn't end up here. */
      assert(0);
    default:
      return false;
  }

  /* Match GPUs by their PCI ID. */
  const int num_devices = oidnGetNumPhysicalDevices();
  LOG_TRACE << "Found " << num_devices << " OIDN device(s)";
  for (int i = 0; i < num_devices; i++) {
    const int type = oidnGetPhysicalDeviceInt(i, "type");
    const char *name = oidnGetPhysicalDeviceString(i, "name");
    LOG_TRACE << "OIDN device " << i << ": name=\"" << name
              << "\" type=" << oidn_device_type_to_string(OIDNDeviceType(type));
    if (type == device_type) {
      if (oidnGetPhysicalDeviceBool(i, "pciAddressSupported")) {
        unsigned int pci_domain = oidnGetPhysicalDeviceInt(i, "pciDomain");
        unsigned int pci_bus = oidnGetPhysicalDeviceInt(i, "pciBus");
        unsigned int pci_device = oidnGetPhysicalDeviceInt(i, "pciDevice");
        string pci_id = string_printf("%04x:%02x:%02x", pci_domain, pci_bus, pci_device);
        LOG_INFO << "OIDN device PCI-e identifier: " << pci_id;
        if (device.id.find(pci_id) != string::npos) {
          LOG_TRACE << "OIDN device PCI-e identifier matches the Cycles device ID";
          return true;
        }
      }
      else {
        LOG_TRACE << "Device does not support pciAddressSupported";
      }
    }
  }
  LOG_TRACE << "No matched OIDN device found";
  return false;
#  endif
}

namespace {

struct OIDNGPUCacheKey {
  DeviceType device_type = DEVICE_NONE;
  string device_id;
  int device_num = 0;
  DenoiserQuality quality = DENOISER_QUALITY_HIGH;
  bool use_pass_albedo = false;
  bool use_pass_normal = false;
  DenoiserPrefilter prefilter = DENOISER_PREFILTER_ACCURATE;
  int max_mem = 768;
  string custom_weights_path;

  bool operator==(const OIDNGPUCacheKey &other) const
  {
    return device_type == other.device_type && device_id == other.device_id &&
           device_num == other.device_num && quality == other.quality &&
           use_pass_albedo == other.use_pass_albedo && use_pass_normal == other.use_pass_normal &&
           prefilter == other.prefilter && max_mem == other.max_mem &&
           custom_weights_path == other.custom_weights_path;
  }
};

static bool oidn_gpu_cache_disabled()
{
  const char *env = getenv("CYCLES_OIDN_DISABLE_CACHE");
  return env != nullptr && atoi(env) != 0;
}

static bool is_cacheable_oidn_gpu_device(const DeviceType type)
{
  switch (type) {
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
    case DEVICE_METAL:
      return true;
#  endif
#  if defined(OIDN_DEVICE_CUDA) && defined(WITH_CUDA)
    case DEVICE_CUDA:
    case DEVICE_OPTIX:
      return true;
#  endif
#  if defined(OIDN_DEVICE_HIP) && defined(WITH_HIP)
    case DEVICE_HIP:
      return true;
#  endif
    default:
      return false;
  }
}

static int resolve_metal_max_mem(const int default_max_mem)
{
  int metal_max_mem = default_max_mem;
  if (const char *env = getenv("CYCLES_OIDN_MAX_MEMORY_MB")) {
    const int parsed = atoi(env);
    if (parsed >= 128) {
      metal_max_mem = parsed;
    }
  }
  return metal_max_mem;
}

static OIDNGPUCacheKey make_oidn_gpu_cache_key(const DeviceInfo &device_info,
                                               const DenoiseParams &params,
                                               const int default_max_mem)
{
  OIDNGPUCacheKey key;
  key.device_type = device_info.type;
  key.device_id = device_info.id;
  key.device_num = device_info.num;
  key.quality = params.quality;
  key.use_pass_albedo = (params.passes & DENOISER_PASS_ALBEDO) != 0;
  key.use_pass_normal = (params.passes & DENOISER_PASS_NORMAL) != 0;
  key.prefilter = params.prefilter;
  key.max_mem = (device_info.type == DEVICE_METAL) ? resolve_metal_max_mem(default_max_mem) :
                                                     default_max_mem;
  if (const char *custom_weight_path = getenv("CYCLES_OIDN_CUSTOM_WEIGHTS")) {
    key.custom_weights_path = custom_weight_path;
  }
  return key;
}

} /* namespace */

struct OIDNDenoiserGPU::CachedEntry {
  OIDNGPUCacheKey key;
  OIDNDevice oidn_device = nullptr;
  OIDNFilter oidn_filter = nullptr;
  OIDNFilter albedo_filter = nullptr;
  OIDNFilter normal_filter = nullptr;
  vector<uint8_t> custom_weights;
  void *metal_queue = nullptr;
  int last_width = 0;
  int last_height = 0;

  ~CachedEntry()
  {
    if (albedo_filter) {
      oidnReleaseFilter(albedo_filter);
      albedo_filter = nullptr;
    }
    if (normal_filter) {
      oidnReleaseFilter(normal_filter);
      normal_filter = nullptr;
    }
    if (oidn_filter) {
      oidnReleaseFilter(oidn_filter);
      oidn_filter = nullptr;
    }
    if (oidn_device) {
      oidnReleaseDevice(oidn_device);
      oidn_device = nullptr;
    }
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
    if (metal_queue) {
      device_metal_release_oidn_queue(metal_queue);
      metal_queue = nullptr;
    }
#  endif
  }
};

namespace {

struct OIDNGPUCache {
  static constexpr size_t kMaxIdleEntries = 4;

  struct InflightWarmup {
    OIDNGPUCacheKey key;
    std::shared_future<std::shared_ptr<OIDNDenoiserGPU::CachedEntry>> future;
  };

  std::mutex mutex;
  std::vector<std::shared_ptr<OIDNDenoiserGPU::CachedEntry>> idle_entries;
  std::vector<InflightWarmup> inflight;
};

static OIDNGPUCache &get_oidn_gpu_cache()
{
  static OIDNGPUCache *cache = new OIDNGPUCache();
  return *cache;
}

static OIDNFilter create_cached_oidn_filter(OIDNDevice oidn_device,
                                            const DenoiserQuality quality,
                                            const vector<uint8_t> &custom_weights,
                                            const bool is_metal,
                                            const int max_mem,
                                            string *error_out)
{
  OIDNFilter filter = oidnNewFilter(oidn_device, "RT");
  if (filter == nullptr) {
    const char *error_message = nullptr;
    const OIDNError err = oidnGetDeviceError(oidn_device, &error_message);
    if (err != OIDN_ERROR_NONE && error_out != nullptr) {
      *error_out = error_message ? error_message : "Failed to create OIDN filter";
    }
    return nullptr;
  }

#  if OIDN_VERSION_MAJOR >= 2
  switch (quality) {
    case DENOISER_QUALITY_FAST:
#    if OIDN_VERSION >= 20300
      oidnSetFilterInt(filter, "quality", OIDN_QUALITY_FAST);
      break;
#    endif
    case DENOISER_QUALITY_BALANCED:
      oidnSetFilterInt(filter, "quality", OIDN_QUALITY_BALANCED);
      break;
    case DENOISER_QUALITY_HIGH:
    default:
      oidnSetFilterInt(filter, "quality", OIDN_QUALITY_HIGH);
      break;
  }
#  endif

  oidnSetFilterBool(filter, "srgb", false);
  if (!custom_weights.empty()) {
    oidnSetSharedFilterData(filter, "weights", (void *)custom_weights.data(), custom_weights.size());
  }
  if (is_metal) {
    oidnSetFilterInt(filter, "maxMemoryMB", max_mem);
  }
  return filter;
}

static std::shared_ptr<OIDNDenoiserGPU::CachedEntry> create_cached_oidn_entry(
    const OIDNGPUCacheKey &key,
    const int warmup_width,
    const int warmup_height,
    string *error_out)
{
  auto entry = std::make_shared<OIDNDenoiserGPU::CachedEntry>();
  entry->key = key;

  switch (key.device_type) {
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
    case DEVICE_METAL: {
      entry->metal_queue = device_metal_create_oidn_queue(key.device_num);
      if (entry->metal_queue == nullptr) {
        if (error_out) {
          *error_out = "Failed to create persistent Metal command queue for OIDN";
        }
        return nullptr;
      }
      const MTLCommandQueue_id queue = (const MTLCommandQueue_id)entry->metal_queue;
      entry->oidn_device = oidnNewMetalDevice(&queue, 1);
      break;
    }
#  endif
#  if defined(OIDN_DEVICE_CUDA) && defined(WITH_CUDA)
    case DEVICE_CUDA:
    case DEVICE_OPTIX: {
      int device_num = key.device_num;
      cudaStream_t stream = nullptr;
      entry->oidn_device = oidnNewCUDADevice(&device_num, &stream, 1);
      break;
    }
#  endif
#  if defined(OIDN_DEVICE_HIP) && defined(WITH_HIP)
    case DEVICE_HIP: {
      int device_num = key.device_num;
      hipStream_t stream = nullptr;
      entry->oidn_device = oidnNewHIPDevice(&device_num, &stream, 1);
      break;
    }
#  endif
    default:
      return nullptr;
  }

  if (entry->oidn_device == nullptr) {
    if (error_out) {
      *error_out = "Failed to create OIDN device";
    }
    return nullptr;
  }

  oidnCommitDevice(entry->oidn_device);
  {
    const char *error_message = nullptr;
    const OIDNError err = oidnGetDeviceError(entry->oidn_device, &error_message);
    if (err != OIDN_ERROR_NONE) {
      if (error_out) {
        *error_out = error_message ? error_message : "Failed to commit OIDN device";
      }
      return nullptr;
    }
  }

  if (!key.custom_weights_path.empty()) {
    if (!path_read_binary(key.custom_weights_path, entry->custom_weights)) {
      LOG_ERROR << "Failed to load custom OpenImageDenoise weights";
    }
  }

  const bool is_metal = (key.device_type == DEVICE_METAL);
  const bool prefilter_guides = (key.prefilter == DENOISER_PREFILTER_ACCURATE);

  entry->oidn_filter = create_cached_oidn_filter(
      entry->oidn_device, key.quality, entry->custom_weights, is_metal, key.max_mem, error_out);
  if (entry->oidn_filter == nullptr) {
    return nullptr;
  }
  oidnSetFilterBool(entry->oidn_filter, "hdr", true);
  oidnSetFilterInt(entry->oidn_filter, "cleanAux", key.prefilter != DENOISER_PREFILTER_FAST);

  if (key.use_pass_albedo && prefilter_guides) {
    entry->albedo_filter = create_cached_oidn_filter(
        entry->oidn_device, key.quality, entry->custom_weights, is_metal, key.max_mem, error_out);
    if (entry->albedo_filter == nullptr) {
      return nullptr;
    }
  }

  if (key.use_pass_normal && prefilter_guides) {
    entry->normal_filter = create_cached_oidn_filter(
        entry->oidn_device, key.quality, entry->custom_weights, is_metal, key.max_mem, error_out);
    if (entry->normal_filter == nullptr) {
      return nullptr;
    }
  }

#  if OIDN_VERSION_MAJOR >= 2
  /* Pre-compile device filter graphs (e.g. Metal MPSGraph, CUDA/HIP kernels) for the target
   * resolution while path tracing runs in parallel. A tightly packed temporary buffer matches
   * width/height/format so later rebinding of Cycles' strided RenderBuffers does not dirty the
   * compiled graph. */
  if (warmup_width > 0 && warmup_height > 0 &&
      uint64_t(warmup_width) * uint64_t(warmup_height) <= uint64_t(4096) * uint64_t(4096))
  {
    const size_t pixel_stride = 3 * sizeof(float);
    const size_t row_stride = size_t(warmup_width) * pixel_stride;
    const size_t byte_size = size_t(warmup_height) * row_stride;
    OIDNBuffer temp_buf = oidnNewBuffer(entry->oidn_device, byte_size);
    if (temp_buf != nullptr) {
      /* Zero the temporary buffer so warm-up execution never processes NaN/denormal garbage. */
      static constexpr size_t kZeroChunk = 256 * 1024;
      std::vector<uint8_t> zeros(std::min(byte_size, kZeroChunk), 0);
      for (size_t off = 0; off < byte_size; off += zeros.size()) {
        const size_t n = std::min(zeros.size(), byte_size - off);
        oidnWriteBuffer(temp_buf, off, n, zeros.data());
      }

      auto bind_temp = [&](OIDNFilter f, const char *name) {
        oidnSetFilterImage(f,
                           name,
                           temp_buf,
                           OIDN_FORMAT_FLOAT3,
                           warmup_width,
                           warmup_height,
                           0,
                           pixel_stride,
                           row_stride);
      };

      /* Trigger lazy backend graph/kernel JIT compilation (e.g. Metal MPSGraph compiles on first
       * encode, CUDA/HIP lazily init kernels) on the background thread while path tracing runs. */
      if (entry->albedo_filter) {
        bind_temp(entry->albedo_filter, "albedo");
        bind_temp(entry->albedo_filter, "output");
        oidnCommitFilter(entry->albedo_filter);
        oidnExecuteFilterAsync(entry->albedo_filter);
      }
      if (entry->normal_filter) {
        bind_temp(entry->normal_filter, "normal");
        bind_temp(entry->normal_filter, "output");
        oidnCommitFilter(entry->normal_filter);
        oidnExecuteFilterAsync(entry->normal_filter);
      }
      bind_temp(entry->oidn_filter, "color");
      bind_temp(entry->oidn_filter, "output");
      if (key.use_pass_albedo) {
        bind_temp(entry->oidn_filter, "albedo");
      }
      if (key.use_pass_normal) {
        bind_temp(entry->oidn_filter, "normal");
      }
      oidnCommitFilter(entry->oidn_filter);
      oidnExecuteFilter(entry->oidn_filter);
      oidnReleaseBuffer(temp_buf);

      const char *error_message = nullptr;
      const OIDNError err = oidnGetDeviceError(entry->oidn_device, &error_message);
      if (err != OIDN_ERROR_NONE) {
        /* Drop failed pre-warm quietly; the synchronous denoise path will create/retry cleanly. */
        LOG_DEBUG << "Async GPU OIDN pre-warm skipped: "
                  << (error_message ? error_message : "OIDN error");
        return nullptr;
      }
      entry->last_width = warmup_width;
      entry->last_height = warmup_height;
    }
    else {
      /* Clear allocation error and keep the committed device + filters. */
      const char *error_message = nullptr;
      oidnGetDeviceError(entry->oidn_device, &error_message);
    }
  }
#  endif

  return entry;
}

} /* namespace */

OIDNDenoiserGPU::OIDNDenoiserGPU(Device *denoiser_device, const DenoiseParams &params)
    : DenoiserGPU(denoiser_device, params), base_(this)
{
  DCHECK_EQ(params.type, DENOISER_OPENIMAGEDENOISE);
}

OIDNDenoiserGPU::~OIDNDenoiserGPU()
{
  release_borrowed_entry();
}

void OIDNDenoiserGPU::clear_cache()
{
  OIDNGPUCache &cache = get_oidn_gpu_cache();
  std::vector<OIDNGPUCache::InflightWarmup> inflight;
  std::vector<std::shared_ptr<CachedEntry>> idle_entries;
  {
    std::lock_guard<std::mutex> lock(cache.mutex);
    inflight.swap(cache.inflight);
    idle_entries.swap(cache.idle_entries);
  }

  for (auto &task : inflight) {
    if (task.future.valid()) {
      task.future.wait();
    }
  }
  inflight.clear();
  idle_entries.clear();
}

void OIDNDenoiserGPU::release_borrowed_entry()
{
  if (!borrowed_entry_) {
    return;
  }

  /* Detach borrowed raw handles so OIDNDenoiserBase never double-releases them. */
  base_.oidn_device_ = nullptr;
  base_.oidn_filter_ = nullptr;
  base_.albedo_filter_ = nullptr;
  base_.normal_filter_ = nullptr;
  base_.is_configured_ = false;
  base_.use_pass_albedo_ = false;
  base_.use_pass_normal_ = false;
  base_.use_prefilter_guides_ = false;

  std::shared_ptr<CachedEntry> entry = std::move(borrowed_entry_);
  const bool failed = borrowed_entry_failed_;
  borrowed_entry_failed_ = false;

  if (!failed && !oidn_gpu_cache_disabled() && entry->oidn_device != nullptr) {
    OIDNGPUCache &cache = get_oidn_gpu_cache();
    std::lock_guard<std::mutex> lock(cache.mutex);
    cache.idle_entries.push_back(std::move(entry));
    while (cache.idle_entries.size() > OIDNGPUCache::kMaxIdleEntries) {
      cache.idle_entries.erase(cache.idle_entries.begin());
    }
  }
}

void OIDNDenoiserGPU::warm_up_async(const int width, const int height)
{
  if (width <= 0 || height <= 0 || !params_.use || !denoiser_device_ ||
      oidn_gpu_cache_disabled() || !is_cacheable_oidn_gpu_device(denoiser_device_->info.type))
  {
    return;
  }

  const OIDNGPUCacheKey key = make_oidn_gpu_cache_key(denoiser_device_->info, params_, max_mem_);
  if (borrowed_entry_ && !borrowed_entry_failed_ && borrowed_entry_->key == key) {
    return;
  }

  OIDNGPUCache &cache = get_oidn_gpu_cache();
  std::lock_guard<std::mutex> lock(cache.mutex);

  for (const auto &entry : cache.idle_entries) {
    if (entry && entry->key == key) {
      return;
    }
  }
  for (const auto &task : cache.inflight) {
    if (task.key == key) {
      return;
    }
  }

  auto future = std::async(
                    std::launch::async,
                    [key, width, height]() -> std::shared_ptr<CachedEntry> {
                      return create_cached_oidn_entry(key, width, height, nullptr);
                    })
                    .share();
  cache.inflight.push_back({key, std::move(future)});
}

bool OIDNDenoiserGPU::commit_and_execute_filter(OIDNFilter filter, ExecMode mode)
{
  const char *error_message = nullptr;
  OIDNError err = OIDN_ERROR_NONE;
  bool reduced_mem = false;

  for (;;) {
    oidnCommitFilter(filter);
    if (mode == ExecMode::ASYNC) {
      oidnExecuteFilterAsync(filter);
    }
    else {
      oidnExecuteFilter(filter);
    }

    /* If OIDN runs out of memory, reduce mem limit and retry */
    err = oidnGetDeviceError(base_.oidn_device_, &error_message);
    if (err != OIDN_ERROR_OUT_OF_MEMORY || max_mem_ < 200) {
      break;
    }
    max_mem_ = max_mem_ / 2;
    reduced_mem = true;
    oidnSetFilterInt(filter, "maxMemoryMB", max_mem_);
  }

  if (err != OIDN_ERROR_NONE) {
    if (error_message == nullptr) {
      error_message = "Unspecified OIDN error";
    }
    LOG_ERROR << "OIDN error: " << error_message;
    borrowed_entry_failed_ = true;
    set_error(error_message);
    return false;
  }
  if (reduced_mem) {
    /* Don't return an OOM-degraded filter to the cache. */
    borrowed_entry_failed_ = true;
  }
  return true;
}

bool OIDNDenoiserGPU::denoise_create_if_needed(DenoiseContext &context)
{
  const bool use_pass_albedo = (context.denoise_params.passes & DENOISER_PASS_ALBEDO) != 0;
  const bool use_pass_normal = (context.denoise_params.passes & DENOISER_PASS_NORMAL) != 0;
  const bool prefilter_guides = (params_.prefilter == DENOISER_PREFILTER_ACCURATE);

  if (!oidn_gpu_cache_disabled() && is_cacheable_oidn_gpu_device(denoiser_device_->info.type)) {
    const OIDNGPUCacheKey key = make_oidn_gpu_cache_key(
        denoiser_device_->info, context.denoise_params, max_mem_);

    if (borrowed_entry_ && !borrowed_entry_failed_ && borrowed_entry_->key == key &&
        base_.oidn_device_ != nullptr && base_.oidn_filter_ != nullptr)
    {
      return true;
    }

    /* Release any previously owned or borrowed resources before acquiring the matching entry. */
    release_borrowed_entry();
    base_.release_all_resources();

    std::shared_ptr<CachedEntry> entry;
    std::shared_future<std::shared_ptr<CachedEntry>> pending_future;

    {
      OIDNGPUCache &cache = get_oidn_gpu_cache();
      std::lock_guard<std::mutex> lock(cache.mutex);

      /* Prefer an idle cached entry already compiled for the exact resolution. */
      int best_idx = -1;
      for (int i = int(cache.idle_entries.size()) - 1; i >= 0; --i) {
        const auto &cand = cache.idle_entries[i];
        if (cand && cand->key == key) {
          if (best_idx < 0 || (cand->last_width == context.buffer_params.width &&
                               cand->last_height == context.buffer_params.height))
          {
            best_idx = i;
            if (cand->last_width == context.buffer_params.width &&
                cand->last_height == context.buffer_params.height)
            {
              break;
            }
          }
        }
      }

      if (best_idx >= 0) {
        entry = std::move(cache.idle_entries[best_idx]);
        cache.idle_entries.erase(cache.idle_entries.begin() + best_idx);
      }
      else {
        for (auto it = cache.inflight.begin(); it != cache.inflight.end(); ++it) {
          if (it->key == key) {
            pending_future = std::move(it->future);
            cache.inflight.erase(it);
            break;
          }
        }
      }
    }

    if (!entry && pending_future.valid()) {
      entry = pending_future.get();
    }

    if (!entry) {
      string error_msg;
      entry = create_cached_oidn_entry(key, 0, 0, &error_msg);
      if (!entry) {
        set_error(error_msg.empty() ? "Failed to create OIDN device" : error_msg);
        return false;
      }
    }

    if (denoiser_queue_) {
      denoiser_queue_->init_execution();
    }

    borrowed_entry_ = std::move(entry);
    borrowed_entry_failed_ = false;
    base_.oidn_device_ = borrowed_entry_->oidn_device;
    base_.oidn_filter_ = borrowed_entry_->oidn_filter;
    base_.albedo_filter_ = borrowed_entry_->albedo_filter;
    base_.normal_filter_ = borrowed_entry_->normal_filter;
    base_.quality_ = key.quality;
    base_.use_pass_albedo_ = use_pass_albedo;
    base_.use_pass_normal_ = use_pass_normal;
    base_.use_prefilter_guides_ = prefilter_guides;
    base_.is_configured_ = false;
    max_mem_ = key.max_mem;
    return true;
  }

  const bool recreate_denoiser = (base_.oidn_device_ == nullptr) ||
                                 (base_.oidn_filter_ == nullptr) ||
                                 (base_.use_pass_albedo_ != use_pass_albedo) ||
                                 (base_.use_pass_normal_ != use_pass_normal) ||
                                 (base_.use_prefilter_guides_ != prefilter_guides) ||
                                 (base_.quality_ != params_.quality);
  if (!recreate_denoiser) {
    return true;
  }

  /* Destroy existing handles before creating new ones. */
  release_borrowed_entry();
  base_.release_all_resources();

  bool queue_initialized = false;
  switch (denoiser_device_->info.type) {
#  if defined(OIDN_DEVICE_SYCL) && defined(WITH_ONEAPI)
    case DEVICE_ONEAPI:
      base_.oidn_device_ = oidnNewSYCLDevice(
          (const sycl::queue *)reinterpret_cast<OneapiDevice *>(denoiser_device_)->sycl_queue(),
          1);
      break;
#  endif
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
    case DEVICE_METAL: {
      denoiser_queue_->init_execution();
      queue_initialized = true;
      const MTLCommandQueue_id queue = (const MTLCommandQueue_id)denoiser_queue_->native_queue();
      base_.oidn_device_ = oidnNewMetalDevice(&queue, 1);
    } break;
#  endif
#  if defined(OIDN_DEVICE_CUDA) && defined(WITH_CUDA)
    case DEVICE_CUDA:
    case DEVICE_OPTIX: {
      /* Directly using the stream from the DeviceQueue returns "invalid resource handle". */
      cudaStream_t stream = nullptr;
      base_.oidn_device_ = oidnNewCUDADevice(&denoiser_device_->info.num, &stream, 1);
      break;
    }
#  endif
#  if defined(OIDN_DEVICE_HIP) && defined(WITH_HIP)
    case DEVICE_HIP: {
      hipStream_t stream = nullptr;
      base_.oidn_device_ = oidnNewHIPDevice(&denoiser_device_->info.num, &stream, 1);
      break;
    }
#  endif
    default:
      break;
  }

  if (!base_.oidn_device_) {
    set_error("Failed to create OIDN device");
    return false;
  }

  if (denoiser_queue_ && !queue_initialized) {
    denoiser_queue_->init_execution();
  }

  oidnCommitDevice(base_.oidn_device_);
  base_.load_custom_weights();
  if (!base_.create_filters(
          params_.quality, use_pass_albedo, use_pass_normal, prefilter_guides))
  {
    return false;
  }

  /* On unified-memory Metal devices, OIDN's default scratch limit (3000 MB) can force swap
   * pressure without tripping an explicit OOM error. Proactively cap scratch memory while
   * allowing CYCLES_OIDN_MAX_MEMORY_MB override. */
  if (denoiser_device_->info.type == DEVICE_METAL) {
    int metal_max_mem = max_mem_;
    if (const char *env = getenv("CYCLES_OIDN_MAX_MEMORY_MB")) {
      const int parsed = atoi(env);
      if (parsed >= 128) {
        metal_max_mem = parsed;
      }
    }
    max_mem_ = metal_max_mem;
    if (base_.oidn_filter_) {
      oidnSetFilterInt(base_.oidn_filter_, "maxMemoryMB", max_mem_);
    }
    if (base_.albedo_filter_) {
      oidnSetFilterInt(base_.albedo_filter_, "maxMemoryMB", max_mem_);
    }
    if (base_.normal_filter_) {
      oidnSetFilterInt(base_.normal_filter_, "maxMemoryMB", max_mem_);
    }
  }
  return true;
}

bool OIDNDenoiserGPU::denoise_configure_if_needed(DenoiseContext &context)
{
  /* Limit maximum tile size denoiser can be invoked with. */
  return base_.denoise_configure_if_needed(context.buffer_params.width,
                                           context.buffer_params.height);
}

bool OIDNDenoiserGPU::denoise_run(const DenoiseContext &context, const DenoisePass &pass)
{
  /* When executing on a cached persistent OIDN queue/stream, ensure Cycles' preprocess kernels
   * on denoiser_queue_ have finished before OIDN reads the render and guiding buffers. */
  if (borrowed_entry_ && denoiser_queue_) {
    if (!denoiser_queue_->synchronize()) {
      return false;
    }
  }

  /* Color pass. */
  const int64_t pass_stride_in_bytes = context.buffer_params.pass_stride * sizeof(float);

  set_filter_pass(base_.oidn_filter_,
                  "color",
                  context.render_buffers->buffer.device_pointer,
                  OIDN_FORMAT_FLOAT3,
                  context.buffer_params.width,
                  context.buffer_params.height,
                  pass.denoised_offset * sizeof(float),
                  pass_stride_in_bytes,
                  pass_stride_in_bytes * context.buffer_params.stride);

  set_filter_pass(base_.oidn_filter_,
                  "output",
                  context.render_buffers->buffer.device_pointer,
                  OIDN_FORMAT_FLOAT3,
                  context.buffer_params.width,
                  context.buffer_params.height,
                  pass.denoised_offset * sizeof(float),
                  pass_stride_in_bytes,
                  pass_stride_in_bytes * context.buffer_params.stride);

  /* Optional albedo and color passes. */
  const device_ptr d_guiding_buffer = context.guiding_params.device_pointer;
  const int64_t pixel_stride_in_bytes = context.guiding_params.pass_stride * sizeof(float);
  const int64_t row_stride_in_bytes = context.guiding_params.stride * pixel_stride_in_bytes;

  if (base_.use_pass_albedo_) {
    set_filter_pass(base_.oidn_filter_,
                    "albedo",
                    d_guiding_buffer,
                    OIDN_FORMAT_FLOAT3,
                    context.buffer_params.width,
                    context.buffer_params.height,
                    context.guiding_params.pass_albedo * sizeof(float),
                    pixel_stride_in_bytes,
                    row_stride_in_bytes);

    if (params_.prefilter == DENOISER_PREFILTER_ACCURATE) {
      set_filter_pass(base_.albedo_filter_,
                      "albedo",
                      d_guiding_buffer,
                      OIDN_FORMAT_FLOAT3,
                      context.buffer_params.width,
                      context.buffer_params.height,
                      context.guiding_params.pass_albedo * sizeof(float),
                      pixel_stride_in_bytes,
                      row_stride_in_bytes);

      set_filter_pass(base_.albedo_filter_,
                      "output",
                      d_guiding_buffer,
                      OIDN_FORMAT_FLOAT3,
                      context.buffer_params.width,
                      context.buffer_params.height,
                      context.guiding_params.pass_albedo * sizeof(float),
                      pixel_stride_in_bytes,
                      row_stride_in_bytes);

      if (!commit_and_execute_filter(base_.albedo_filter_, ExecMode::ASYNC)) {
        return false;
      }
    }
  }

  if (base_.use_pass_normal_) {
    set_filter_pass(base_.oidn_filter_,
                    "normal",
                    d_guiding_buffer,
                    OIDN_FORMAT_FLOAT3,
                    context.buffer_params.width,
                    context.buffer_params.height,
                    context.guiding_params.pass_normal * sizeof(float),
                    pixel_stride_in_bytes,
                    row_stride_in_bytes);

    if (params_.prefilter == DENOISER_PREFILTER_ACCURATE) {
      set_filter_pass(base_.normal_filter_,
                      "normal",
                      d_guiding_buffer,
                      OIDN_FORMAT_FLOAT3,
                      context.buffer_params.width,
                      context.buffer_params.height,
                      context.guiding_params.pass_normal * sizeof(float),
                      pixel_stride_in_bytes,
                      row_stride_in_bytes);

      set_filter_pass(base_.normal_filter_,
                      "output",
                      d_guiding_buffer,
                      OIDN_FORMAT_FLOAT3,
                      context.buffer_params.width,
                      context.buffer_params.height,
                      context.guiding_params.pass_normal * sizeof(float),
                      pixel_stride_in_bytes,
                      row_stride_in_bytes);

      if (!commit_and_execute_filter(base_.normal_filter_, ExecMode::ASYNC)) {
        return false;
      }
    }
  }

  oidnSetFilterInt(base_.oidn_filter_, "cleanAux", params_.prefilter != DENOISER_PREFILTER_FAST);
  const bool ok = commit_and_execute_filter(base_.oidn_filter_);
  if (ok && borrowed_entry_) {
    borrowed_entry_->last_width = context.buffer_params.width;
    borrowed_entry_->last_height = context.buffer_params.height;
  }
  return ok;
}

void OIDNDenoiserGPU::set_filter_pass(OIDNFilter filter,
                                      const char *name,
                                      device_ptr ptr,
                                      const int format,
                                      const int width,
                                      const int height,
                                      const size_t offset_in_bytes,
                                      const size_t pixel_stride_in_bytes,
                                      const size_t row_stride_in_bytes)
{
#  if defined(OIDN_DEVICE_METAL) && defined(WITH_METAL)
  if (denoiser_device_->info.type == DEVICE_METAL) {
    void *mtl_buffer = denoiser_device_->get_native_buffer(ptr);
    OIDNBuffer oidn_buffer = oidnNewSharedBufferFromMetal(base_.oidn_device_, mtl_buffer);

    oidnSetFilterImage(filter,
                       name,
                       oidn_buffer,
                       (OIDNFormat)format,
                       width,
                       height,
                       offset_in_bytes,
                       pixel_stride_in_bytes,
                       row_stride_in_bytes);

    oidnReleaseBuffer(oidn_buffer);
  }
  else
#  endif
  {
    oidnSetSharedFilterImage(filter,
                             name,
                             (void *)ptr,
                             (OIDNFormat)format,
                             width,
                             height,
                             offset_in_bytes,
                             pixel_stride_in_bytes,
                             row_stride_in_bytes);
  }
}

CCL_NAMESPACE_END

#endif
