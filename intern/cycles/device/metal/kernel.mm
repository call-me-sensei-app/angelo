/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_METAL

#  include <algorithm>
#  include <atomic>
#  include <chrono>
#  include <cstdio>
#  include <cstdlib>
#  include <deque>
#  include <memory>
#  include <thread>
#  include <unistd.h>
#  include <vector>

#  include "device/metal/device_impl.h"
#  include "device/metal/kernel.h"

#  include "kernel/device/metal/function_constants.h"

#  include "util/debug.h"
#  include "util/md5.h"
#  include "util/path.h"
#  include "util/tbb.h"
#  include "util/time.h"
#  include "util/unique_ptr.h"

CCL_NAMESPACE_BEGIN

const char *kernel_type_as_string(MetalPipelineType pso_type)
{
  switch (pso_type) {
    case PSO_GENERIC:
      return "PSO_GENERIC";
    case PSO_SPECIALIZED_INTERSECT:
      return "PSO_SPECIALIZED_INTERSECT";
    case PSO_SPECIALIZED_SHADE:
      return "PSO_SPECIALIZED_SHADE";
    default:
      assert(0);
  }
  return "";
}

struct ShaderCache {
  ShaderCache(id<MTLDevice> _mtlDevice) : mtlDevice([_mtlDevice retain])
  {
    /* Initialize occupancy tuning LUT. */

    // TODO: Look into tuning for DEVICE_KERNEL_INTEGRATOR_INTERSECT_DEDICATED_LIGHT and
    // DEVICE_KERNEL_INTEGRATOR_SHADE_DEDICATED_LIGHT, DEVICE_KERNEL_INTEGRATOR_SHADE_LIGHT_*.

    switch (MetalInfo::get_apple_gpu_architecture(mtlDevice)) {
      default:
      case APPLE_M3:
        /* Peak occupancy is achieved through Dynamic Caching on M3 and newer GPUs. */
        for (size_t i = 0; i < DEVICE_KERNEL_NUM; i++) {
          occupancy_tuning[i] = {64, 64};
        }
        break;
      case APPLE_M4:
      case APPLE_M5:
        /* Peak occupancy for complex raytracing/shading kernels is achieved through Dynamic
         * Caching on M4/M5 GPUs. Use wider threadgroups for lightweight parallel prefix/scan,
         * compaction, and reset kernels to cut global atomic contention 8x. */
        for (size_t i = 0; i < DEVICE_KERNEL_NUM; i++) {
          occupancy_tuning[i] = {64, 64};
        }
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_QUEUED_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_QUEUED_SHADOW_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_ACTIVE_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_TERMINATED_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_TERMINATED_SHADOW_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_SHADOW_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORTED_PATHS_ARRAY] = {512, 512};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_RESET] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_STATES] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_SHADOW_STATES] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_ADAPTIVE_SAMPLING_CONVERGENCE_CHECK] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_ADAPTIVE_SAMPLING_CONVERGENCE_FILTER_X] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_ADAPTIVE_SAMPLING_CONVERGENCE_FILTER_Y] = {256, 256};
        break;
      case APPLE_M2_BIG:
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_SHADOW_STATES] = {384, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA] = {640, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST] = {1024, 64};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW] = {704, 704};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE] = {640, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_QUEUED_PATHS_ARRAY] = {896, 768};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND] = {512, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW] = {32, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE] = {768, 576};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORTED_PATHS_ARRAY] = {896, 768};
        break;
      case APPLE_M2:
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_SHADOW_STATES] = {32, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA] = {832, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST] = {64, 64};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW] = {64, 64};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE] = {704, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_QUEUED_PATHS_ARRAY] = {1024, 256};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND] = {64, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW] = {256, 256};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE] = {448, 384};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORTED_PATHS_ARRAY] = {1024, 1024};
        break;
      case APPLE_M1:
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_COMPACT_SHADOW_STATES] = {256, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA] = {768, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST] = {512, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW] = {384, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE] = {512, 64};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_QUEUED_PATHS_ARRAY] = {512, 256};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND] = {512, 128};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW] = {384, 32};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE] = {576, 384};
        occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORTED_PATHS_ARRAY] = {832, 832};
        break;
    }

    occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORT_BUCKET_PASS] = {1024, 1024};
    occupancy_tuning[DEVICE_KERNEL_INTEGRATOR_SORT_WRITE_PASS] = {1024, 1024};
  }
  ~ShaderCache();

  /* Get the fastest available pipeline for the specified kernel. */
  std::shared_ptr<const MetalKernelPipeline> get_best_pipeline(DeviceKernel kernel,
                                                               const MetalDevice *device);

  /* Non-blocking request for a kernel, optionally specialized to the scene being rendered by
   * device. */
  void load_kernel(DeviceKernel device_kernel,
                   MetalDevice *device,
                   MetalPipelineType pso_type,
                   const MetalKernelSnapshot &snapshot,
                   int device_id);

  bool is_kernel_required(DeviceKernel device_kernel,
                          const MetalKernelSnapshot &snapshot,
                          MetalPipelineType pso_type) const;

  bool is_kernel_loaded_locked(DeviceKernel device_kernel, const string &md5) const;

  struct InFlightRequest {
    MetalPipelineType pso_type;
    string kernels_md5;
    std::vector<int> device_ids;
  };

  InFlightRequest *find_in_flight_locked(DeviceKernel device_kernel,
                                         MetalPipelineType pso_type,
                                         const string &md5);
  const InFlightRequest *find_in_flight_locked(DeviceKernel device_kernel,
                                               MetalPipelineType pso_type,
                                               const string &md5) const;
  static void attach_in_flight_device_locked(InFlightRequest &entry, int device_id);
  void erase_in_flight_locked(DeviceKernel device_kernel,
                              MetalPipelineType pso_type,
                              const string &md5);

  bool is_kernel_loaded(DeviceKernel device_kernel,
                        const MetalKernelSnapshot &snapshot,
                        MetalPipelineType pso_type);

  bool has_missing_unqueued_kernel(DeviceKernel device_kernel,
                                   const MetalKernelSnapshot &snapshot,
                                   MetalPipelineType pso_type);

  bool should_load_kernel(DeviceKernel device_kernel,
                          const MetalKernelSnapshot &snapshot,
                          MetalPipelineType pso_type,
                          int device_id);

  void wait_for_all();
  void wait_ready(const MetalDevice *device,
                  const std::shared_ptr<const MetalKernelSnapshot> &generic_snapshot,
                  int timeout_ms);
  void wait_for_progress(uint64_t expected_version, int timeout_ms);
  void notify_all();
  void signal_shutdown();
  void join_threads();

  void compile_thread_func();

  using PipelineCollection = std::vector<std::shared_ptr<MetalKernelPipeline>>;

  struct OccupancyTuningParameters {
    int threads_per_threadgroup = 0;
    int num_threads_per_block = 0;
  } occupancy_tuning[DEVICE_KERNEL_NUM];

  std::mutex cache_mutex;

  PipelineCollection pipelines[DEVICE_KERNEL_NUM];
  std::vector<InFlightRequest> in_flight_requests[DEVICE_KERNEL_NUM];
  id<MTLDevice> mtlDevice;

  static std::atomic<bool> running;
  std::condition_variable cond_var;
  std::condition_variable done_cond_var;
  std::deque<std::shared_ptr<MetalKernelPipeline>> request_queue;
  std::vector<std::thread> compile_threads;
  std::atomic_int incomplete_requests = 0;
  std::atomic_int incomplete_specialization_requests = 0;
  std::atomic<uint64_t> cache_version{0};
};

std::atomic<bool> ShaderCache::running{true};

static thread_mutex g_shaderCacheMutex;
static bool g_shaderCacheShuttingDown = false;
static std::vector<std::pair<id<MTLDevice>, std::shared_ptr<ShaderCache>>> g_shaderCaches;

struct AsyncTaskTracker {
  std::mutex mutex;
  std::condition_variable cv;
  int active_tasks = 0;
  std::atomic<bool> accepting{true};
};
static AsyncTaskTracker &get_async_tracker()
{
  /* Intentionally leaked singleton so late GCD returns during process teardown can safely check
   * accepting without racing C++ static destructors. */
  static AsyncTaskTracker *tracker = new AsyncTaskTracker();
  return *tracker;
}

/* Next UID for associating a MetalDispatchPipeline with an originating MetalKernelPipeline. */
static std::atomic_int g_next_pipeline_id = 0;

static std::shared_ptr<ShaderCache> get_shader_cache(id<MTLDevice> mtlDevice)
{
  if (mtlDevice == nil) {
    return nullptr;
  }
  thread_scoped_lock lock(g_shaderCacheMutex);
  if (g_shaderCacheShuttingDown) {
    return nullptr;
  }
  for (const auto &entry : g_shaderCaches) {
    if (entry.first == mtlDevice) {
      return entry.second;
    }
  }

  auto cache = std::make_shared<ShaderCache>(mtlDevice);
  g_shaderCaches.emplace_back(mtlDevice, cache);
  return cache;
}

static std::vector<std::shared_ptr<ShaderCache>> snapshot_shader_caches()
{
  thread_scoped_lock lock(g_shaderCacheMutex);
  std::vector<std::shared_ptr<ShaderCache>> result;
  result.reserve(g_shaderCaches.size());
  for (const auto &entry : g_shaderCaches) {
    result.push_back(entry.second);
  }
  return result;
}

void ShaderCache::signal_shutdown()
{
  {
    thread_scoped_lock lock(cache_mutex);
    running.store(false, std::memory_order_release);
    cache_version.fetch_add(1, std::memory_order_release);
  }
  cond_var.notify_all();
  done_cond_var.notify_all();
}

void ShaderCache::join_threads()
{
  std::vector<std::thread> threads_to_join;
  {
    thread_scoped_lock lock(cache_mutex);
    threads_to_join = std::move(compile_threads);
    compile_threads.clear();
  }
  if (!threads_to_join.empty()) {
    metal_printf("Waiting for ShaderCache threads... (incomplete_requests = %d)",
                 int(incomplete_requests));
    for (auto &thread : threads_to_join) {
      if (thread.joinable()) {
        thread.join();
      }
    }
    metal_printf("ShaderCache shut down.");
  }
}

ShaderCache::~ShaderCache()
{
  signal_shutdown();
  join_threads();
  if (mtlDevice) {
    [mtlDevice release];
    mtlDevice = nil;
  }
}

void ShaderCache::wait_for_all()
{
  thread_scoped_lock lock(cache_mutex);
  done_cond_var.wait(lock, [&] {
    return incomplete_requests.load() <= 0 || !running.load(std::memory_order_acquire);
  });
}

void ShaderCache::wait_ready(const MetalDevice *device,
                             const std::shared_ptr<const MetalKernelSnapshot> &generic_snapshot,
                             int timeout_ms)
{
  if (!generic_snapshot) {
    return;
  }
  thread_scoped_lock lock(cache_mutex);
  auto all_generic_loaded = [&]() {
    if (!running.load(std::memory_order_acquire) ||
        device->has_error.load(std::memory_order_acquire) || device->is_cancelled())
    {
      return true;
    }
    for (int i = 0; i < DEVICE_KERNEL_NUM; i++) {
      const DeviceKernel k = (DeviceKernel)i;
      if (is_kernel_required(k, *generic_snapshot, PSO_GENERIC) &&
          !is_kernel_loaded_locked(k, generic_snapshot->kernels_md5))
      {
        return false;
      }
    }
    return true;
  };
  done_cond_var.wait_for(lock, std::chrono::milliseconds(timeout_ms), all_generic_loaded);
}

void ShaderCache::wait_for_progress(uint64_t expected_version, int timeout_ms)
{
  thread_scoped_lock lock(cache_mutex);
  done_cond_var.wait_for(lock, std::chrono::milliseconds(timeout_ms), [&] {
    return !running.load(std::memory_order_acquire) ||
           cache_version.load(std::memory_order_acquire) != expected_version;
  });
}

void ShaderCache::notify_all()
{
  {
    thread_scoped_lock lock(cache_mutex);
    cache_version.fetch_add(1, std::memory_order_release);
  }
  done_cond_var.notify_all();
}

void ShaderCache::compile_thread_func()
{
  while (running.load(std::memory_order_acquire)) {
    @autoreleasepool {
      /* wait for / acquire next request */
      std::shared_ptr<MetalKernelPipeline> pipeline;
      std::vector<int> ids_to_check;
      size_t checked_count = 0;
      {
        thread_scoped_lock lock(cache_mutex);
        cond_var.wait(lock, [&] {
          return !running.load(std::memory_order_acquire) || !request_queue.empty();
        });
        if (!running.load(std::memory_order_acquire) || request_queue.empty()) {
          continue;
        }

        pipeline = std::move(request_queue.front());
        request_queue.pop_front();

        if (InFlightRequest *req = find_in_flight_locked(
                pipeline->device_kernel, pipeline->pso_type, pipeline->kernels_md5))
        {
          ids_to_check = req->device_ids;
          checked_count = ids_to_check.size();
        }
      }

      /* Service the request. */
      const DeviceKernel device_kernel = pipeline->device_kernel;
      const MetalPipelineType pso_type = pipeline->pso_type;
      const string pipeline_md5 = pipeline->kernels_md5;

      /* Only discard a request when NO active device needs it, verified atomically against new
       * device attachments under cache_mutex. */
      bool should_compile = false;
      bool cancelled_and_removed = false;
      while (true) {
        if (!running.load(std::memory_order_acquire)) {
          break;
        }
        if (MetalDevice::has_any_active_device(ids_to_check)) {
          should_compile = true;
          break;
        }
        thread_scoped_lock lock(cache_mutex);
        InFlightRequest *req = find_in_flight_locked(device_kernel, pso_type, pipeline_md5);
        if (!req || req->device_ids.size() == checked_count) {
          erase_in_flight_locked(device_kernel, pso_type, pipeline_md5);
          incomplete_requests--;
          if (pso_type != PSO_GENERIC) {
            incomplete_specialization_requests--;
          }
          cache_version.fetch_add(1, std::memory_order_release);
          cancelled_and_removed = true;
          break;
        }
        ids_to_check.assign(req->device_ids.begin() + checked_count, req->device_ids.end());
        checked_count = req->device_ids.size();
      }

      if (cancelled_and_removed) {
        metal_printf("Cancelling compilation of %s (%s)",
                     device_kernel_as_string(device_kernel),
                     kernel_type_as_string(pso_type));
        done_cond_var.notify_all();
        continue;
      }

      if (!should_compile) {
        thread_scoped_lock lock(cache_mutex);
        erase_in_flight_locked(device_kernel, pso_type, pipeline_md5);
        incomplete_requests--;
        if (pso_type != PSO_GENERIC) {
          incomplete_specialization_requests--;
        }
        cache_version.fetch_add(1, std::memory_order_release);
        lock.unlock();
        done_cond_var.notify_all();
        continue;
      }

      /* Do the actual compilation. */
      pipeline->compile();
      if (pipeline->loaded) {
        thread_scoped_lock lock(cache_mutex);
        auto &collection = pipelines[device_kernel];

        /* Cache up to 3 loaded kernel variants with the same pso_type in memory, purging oldest
         * first. */
        int max_entries_of_same_pso_type = 3;
        for (int i = (int)collection.size() - 1; i >= 0; i--) {
          if (collection[i]->pso_type == pso_type) {
            max_entries_of_same_pso_type -= 1;
            if (max_entries_of_same_pso_type == 0) {
              metal_printf("Purging oldest %s:%s kernel from ShaderCache",
                           kernel_type_as_string(pso_type),
                           device_kernel_as_string(device_kernel));
              collection.erase(collection.begin() + i);
              break;
            }
          }
        }
        collection.push_back(std::move(pipeline));
        erase_in_flight_locked(device_kernel, pso_type, pipeline_md5);
        incomplete_requests--;
        if (pso_type != PSO_GENERIC) {
          incomplete_specialization_requests--;
        }
        cache_version.fetch_add(1, std::memory_order_release);
        lock.unlock();
        done_cond_var.notify_all();
      }
      else {
        /* Never cache failed pipelines as loaded: a required generic PSO failure propagates a
         * terminal error to waiting sessions while allowing future sessions to retry, and an
         * optional specialization failure falls back cleanly to PSO_GENERIC. */
        pipeline->failed = true;
        if (pso_type == PSO_GENERIC && running.load(std::memory_order_acquire)) {
          const string err_msg = pipeline->error_str.empty() ?
                                     string_printf("Failed to compile Metal kernel %s (%s)",
                                                   device_kernel_as_string(device_kernel),
                                                   kernel_type_as_string(pso_type)) :
                                     pipeline->error_str;
          size_t reported_count = 0;
          while (true) {
            std::vector<int> notify_ids;
            {
              thread_scoped_lock lock(cache_mutex);
              InFlightRequest *req = find_in_flight_locked(device_kernel, pso_type, pipeline_md5);
              if (!req || req->device_ids.size() == reported_count) {
                erase_in_flight_locked(device_kernel, pso_type, pipeline_md5);
                incomplete_requests--;
                cache_version.fetch_add(1, std::memory_order_release);
                break;
              }
              notify_ids.assign(req->device_ids.begin() + reported_count, req->device_ids.end());
              reported_count = req->device_ids.size();
            }
            MetalDevice::report_kernel_compile_error(notify_ids, pso_type, pipeline_md5, err_msg);
          }
          done_cond_var.notify_all();
        }
        else {
          thread_scoped_lock lock(cache_mutex);
          erase_in_flight_locked(device_kernel, pso_type, pipeline_md5);
          incomplete_requests--;
          if (pso_type != PSO_GENERIC) {
            incomplete_specialization_requests--;
          }
          cache_version.fetch_add(1, std::memory_order_release);
          lock.unlock();
          done_cond_var.notify_all();
        }
      }
    }
  }
}

/* Generic MetalRT kernels can corrupt pending caustic paths or lose contributions from
 * transparent shadow layers. Require scene constants only for the affected dispatches. */
static bool needs_scene_constants(DeviceKernel kernel, const MetalKernelSnapshot &snapshot)
{
  if (!snapshot.use_metalrt || !snapshot.has_kernel_data) {
    return false;
  }
  const KernelData &data = snapshot.kernel_data_;
  return (kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE && data.integrator.use_caustics) ||
         (kernel == DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW && data.integrator.transparent_shadows &&
          (data.kernel_features & KERNEL_FEATURE_TRANSPARENT));
}

bool ShaderCache::is_kernel_required(DeviceKernel device_kernel,
                                     const MetalKernelSnapshot &snapshot,
                                     MetalPipelineType pso_type) const
{
  if (!running.load(std::memory_order_acquire)) {
    return false;
  }

  if (!device_kernel_has_gpu_function(device_kernel)) {
    /* Skip megakernel and other markers without a GPU function. */
    return false;
  }

  if (device_kernel == DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE) {
    if ((snapshot.kernel_features & KERNEL_FEATURE_NODE_RAYTRACE) == 0) {
      /* Skip shade_surface_raytrace kernel if the scene doesn't require it. */
      return false;
    }
  }

  if (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE) {
    if ((snapshot.kernel_features & KERNEL_FEATURE_MNEE) == 0) {
      /* Skip the MNEE kernel if the scene doesn't require it. */
      return false;
    }
    /* A MetalRT manifold walk always uses the specialized intersection pipeline. */
    if (snapshot.use_metalrt && pso_type == PSO_GENERIC) {
      return false;
    }
  }

  if (pso_type != PSO_GENERIC) {
    if (snapshot.required_only && !needs_scene_constants(device_kernel, snapshot)) {
      return false;
    }
    /* Only specialize kernels where it can make an impact. */
    if (device_kernel < DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST ||
        device_kernel > DEVICE_KERNEL_INTEGRATOR_MEGAKERNEL)
    {
      return false;
    }

    /* Only specialize shading / intersection kernels as requested. */
    bool is_shade_kernel = (device_kernel >= DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND);
    bool is_shade_pso = (pso_type == PSO_SPECIALIZED_SHADE);
    if (is_shade_pso != is_shade_kernel) {
      return false;
    }

    /* Prune specialized kernels that are provably unreachable for the active scene using the
     * immutable snapshot captured alongside kernels_md5. */
    if (snapshot.has_kernel_data) {
      const KernelData &kd = snapshot.kernel_data_;
      switch (device_kernel) {
        case DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE:
          if ((snapshot.kernel_features & KERNEL_FEATURE_SUBSURFACE) == 0) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_INTERSECT_VOLUME_STACK:
          if (!kd.integrator.use_volumes && !kd.cam.is_inside_volume) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_INTERSECT_DEDICATED_LIGHT:
        case DEVICE_KERNEL_INTEGRATOR_SHADE_DEDICATED_LIGHT:
          if ((kd.kernel_features & KERNEL_FEATURE_SHADOW_LINKING) == 0) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE:
          if (!kd.integrator.use_caustics) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_SHADE_VOLUME:
          if (!kd.integrator.use_volumes || kd.integrator.volume_ray_marching) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_SHADE_VOLUME_RAY_MARCHING:
          if (!kd.integrator.use_volumes || !kd.integrator.volume_ray_marching) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW:
          if (!kd.integrator.transparent_shadows && !kd.integrator.use_volumes) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_SHADE_LIGHT_FORWARD:
          if (!kd.integrator.use_light_mis) {
            return false;
          }
          break;
        case DEVICE_KERNEL_INTEGRATOR_SHADE_LIGHT_NEE:
          if (!kd.integrator.use_direct_light && !kd.integrator.use_caustics &&
              (kd.kernel_features & KERNEL_FEATURE_SHADOW_LINKING) == 0)
          {
            return false;
          }
          break;
        default:
          break;
      }
    }
  }

  return true;
}

bool ShaderCache::is_kernel_loaded_locked(DeviceKernel device_kernel, const string &md5) const
{
  for (const auto &pipeline : pipelines[device_kernel]) {
    if (pipeline->kernels_md5 == md5 && pipeline->loaded && !pipeline->failed) {
      return true;
    }
  }
  return false;
}

ShaderCache::InFlightRequest *ShaderCache::find_in_flight_locked(DeviceKernel device_kernel,
                                                                 MetalPipelineType pso_type,
                                                                 const string &md5)
{
  for (auto &entry : in_flight_requests[device_kernel]) {
    if (entry.pso_type == pso_type && entry.kernels_md5 == md5) {
      return &entry;
    }
  }
  return nullptr;
}

const ShaderCache::InFlightRequest *ShaderCache::find_in_flight_locked(DeviceKernel device_kernel,
                                                                       MetalPipelineType pso_type,
                                                                       const string &md5) const
{
  for (const auto &entry : in_flight_requests[device_kernel]) {
    if (entry.pso_type == pso_type && entry.kernels_md5 == md5) {
      return &entry;
    }
  }
  return nullptr;
}

void ShaderCache::attach_in_flight_device_locked(InFlightRequest &entry, int device_id)
{
  if (device_id == 0) {
    return;
  }
  if (std::find(entry.device_ids.begin(), entry.device_ids.end(), device_id) ==
      entry.device_ids.end())
  {
    entry.device_ids.push_back(device_id);
  }
}

void ShaderCache::erase_in_flight_locked(DeviceKernel device_kernel,
                                         MetalPipelineType pso_type,
                                         const string &md5)
{
  auto &in_flight = in_flight_requests[device_kernel];
  for (auto it = in_flight.begin(); it != in_flight.end(); ++it) {
    if (it->pso_type == pso_type && it->kernels_md5 == md5) {
      in_flight.erase(it);
      break;
    }
  }
}

bool ShaderCache::is_kernel_loaded(DeviceKernel device_kernel,
                                   const MetalKernelSnapshot &snapshot,
                                   MetalPipelineType pso_type)
{
  if (!is_kernel_required(device_kernel, snapshot, pso_type)) {
    return true;
  }

  thread_scoped_lock lock(cache_mutex);
  return is_kernel_loaded_locked(device_kernel, snapshot.kernels_md5);
}

bool ShaderCache::has_missing_unqueued_kernel(DeviceKernel device_kernel,
                                              const MetalKernelSnapshot &snapshot,
                                              MetalPipelineType pso_type)
{
  if (!is_kernel_required(device_kernel, snapshot, pso_type)) {
    return false;
  }

  thread_scoped_lock lock(cache_mutex);
  if (is_kernel_loaded_locked(device_kernel, snapshot.kernels_md5) ||
      find_in_flight_locked(device_kernel, pso_type, snapshot.kernels_md5) != nullptr)
  {
    return false;
  }
  return true;
}

bool ShaderCache::should_load_kernel(DeviceKernel device_kernel,
                                     const MetalKernelSnapshot &snapshot,
                                     MetalPipelineType pso_type,
                                     int device_id)
{
  if (!is_kernel_required(device_kernel, snapshot, pso_type)) {
    return false;
  }

  /* Check whether the kernel has already been cached or is currently queued/compiling. Attach
   * device_id to any existing in-flight request so cancelling an earlier session cannot discard
   * compilation needed by this session. */
  thread_scoped_lock lock(cache_mutex);
  const string &md5 = snapshot.kernels_md5;
  if (is_kernel_loaded_locked(device_kernel, md5)) {
    return false;
  }
  if (InFlightRequest *req = find_in_flight_locked(device_kernel, pso_type, md5)) {
    attach_in_flight_device_locked(*req, device_id);
    return false;
  }

  return true;
}

void ShaderCache::load_kernel(DeviceKernel device_kernel,
                              MetalDevice *device,
                              MetalPipelineType pso_type,
                              const MetalKernelSnapshot &snapshot,
                              int device_id)
{
  if (!is_kernel_required(device_kernel, snapshot, pso_type)) {
    return;
  }

  const string &md5 = snapshot.kernels_md5;

  {
    /* Atomically initialize compiler threads, deduplicate against cached & in-flight requests,
     * and reserve the in-flight slot before constructing the pipeline request. */
    thread_scoped_lock lock(cache_mutex);
    if (!running.load(std::memory_order_acquire)) {
      return;
    }
    if (compile_threads.empty()) {
      /* Limit to 2 MTLCompiler instances by default. In macOS >= 13.3 we can query the upper
       * limit. */
      int max_mtlcompiler_threads = 2;

#  if defined(MAC_OS_VERSION_13_3)
      if (@available(macOS 13.3, *)) {
        /* Subtract one to avoid contention with the real-time GPU module. */
        max_mtlcompiler_threads = max(2,
                                      int([mtlDevice maximumConcurrentCompilationTaskCount]) - 1);
      }
#  endif

      metal_printf("Spawning %d Cycles kernel compilation threads", max_mtlcompiler_threads);
      for (int i = 0; i < max_mtlcompiler_threads; i++) {
        compile_threads.emplace_back([this] { this->compile_thread_func(); });
      }
    }

    if (is_kernel_loaded_locked(device_kernel, md5)) {
      return;
    }
    if (InFlightRequest *req = find_in_flight_locked(device_kernel, pso_type, md5)) {
      attach_in_flight_device_locked(*req, device_id);
      return;
    }

    InFlightRequest entry;
    entry.pso_type = pso_type;
    entry.kernels_md5 = md5;
    if (device_id != 0) {
      entry.device_ids.push_back(device_id);
    }
    in_flight_requests[device_kernel].push_back(std::move(entry));
    incomplete_requests++;
    if (pso_type != PSO_GENERIC) {
      incomplete_specialization_requests++;
    }
  }

  std::shared_ptr<MetalKernelPipeline> pipeline = std::make_shared<MetalKernelPipeline>();

  /* Construct the pipeline request solely from the immutable compilation snapshot. */
  pipeline->pipeline_id = g_next_pipeline_id.fetch_add(1);
  pipeline->originating_device_id = device_id;
  pipeline->kernel_data_ = snapshot.kernel_data_;
  pipeline->pso_type = pso_type;
  pipeline->mtlDevice = mtlDevice;
  pipeline->kernels_md5 = md5;
  pipeline->mtlLibrary = [device->mtlLibrary[pso_type] retain];
  pipeline->device_kernel = device_kernel;
  pipeline->threads_per_threadgroup = snapshot.max_threads_per_threadgroup;

  if (occupancy_tuning[device_kernel].threads_per_threadgroup) {
    pipeline->threads_per_threadgroup = occupancy_tuning[device_kernel].threads_per_threadgroup;
    pipeline->num_threads_per_block = occupancy_tuning[device_kernel].num_threads_per_block;
  }

  /* metalrt options */
  pipeline->use_metalrt = snapshot.use_metalrt;
  pipeline->kernel_features = snapshot.kernel_features;

  {
    thread_scoped_lock lock(cache_mutex);
    /* Prioritize PSO_GENERIC ahead of background specializations so rendering never stalls
     * waiting on is_ready(). */
    if (pso_type == PSO_GENERIC) {
      request_queue.push_front(std::move(pipeline));
    }
    else {
      request_queue.push_back(std::move(pipeline));
    }
  }
  cond_var.notify_one();
}

std::shared_ptr<const MetalKernelPipeline> ShaderCache::get_best_pipeline(
    DeviceKernel kernel, const MetalDevice *device)
{
  while (running.load(std::memory_order_acquire) &&
         !device->has_error.load(std::memory_order_acquire) && !device->is_cancelled())
  {
    /* Snapshot target checksums under existing_devices_mutex before acquiring cache_mutex to
     * obey global lock order and eliminate unsynchronized reads of device->kernels_md5. */
    string target_md5[PSO_NUM];
    MetalPipelineType required = PSO_GENERIC;
    int request_device_id = 0;
    uint64_t observed_md5_gen = 0;
    {
      thread_scoped_lock dev_lock(MetalDevice::existing_devices_mutex);
      observed_md5_gen = device->md5_generation.load(std::memory_order_acquire);
      for (int p = 0; p < PSO_NUM; p++) {
        if (const auto &snap = device->kernel_snapshot[p]) {
          if (snap->required_only && !needs_scene_constants(kernel, *snap)) {
            continue;
          }
          target_md5[p] = snap->kernels_md5;
        }
        else {
          target_md5[p] = device->kernels_md5[p];
        }
      }
      const MetalPipelineType type = kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE ?
                                         PSO_SPECIALIZED_INTERSECT :
                                         PSO_SPECIALIZED_SHADE;
      const auto &snapshot = device->kernel_snapshot[type];
      if (snapshot && needs_scene_constants(kernel, *snapshot)) {
        required = type;
        target_md5[PSO_GENERIC].clear();
        if (device->device_id && should_load_kernel(kernel, *snapshot, type, device->device_id)) {
          request_device_id = device->device_id;
        }
      }
      else if (kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE && device->use_metalrt) {
        /* A stale dispatch without current caustic constants has no generic pipeline. */
        return nullptr;
      }
    }

    /* Queue a missing specialization on demand. Compilation can take the device lock. */
    if (request_device_id) {
      MetalDevice::compile_and_load(request_device_id, required);
    }

    thread_scoped_lock lock(cache_mutex);
    while (running.load(std::memory_order_acquire) &&
           !device->has_error.load(std::memory_order_acquire) && !device->is_cancelled())
    {
      if (device->md5_generation.load(std::memory_order_acquire) != observed_md5_gen) {
        break;
      }

      /* Search all loaded pipelines with matching kernels_md5 checksums. */
      std::shared_ptr<MetalKernelPipeline> best_match;
      for (auto &candidate : pipelines[kernel]) {
        if (candidate->loaded && !candidate->failed &&
            !target_md5[candidate->pso_type].empty() &&
            candidate->kernels_md5 == target_md5[candidate->pso_type])
        {
          /* Replace existing match if candidate is more specialized. */
          if (!best_match || candidate->pso_type > best_match->pso_type) {
            best_match = candidate;
          }
        }
      }

      if (best_match) {
        if (best_match->usage_count == 0 && best_match->pso_type != PSO_GENERIC) {
          metal_printf("Swapping in %s version of %s",
                       kernel_type_as_string(best_match->pso_type),
                       device_kernel_as_string(kernel));
        }
        best_match->usage_count += 1;
        return best_match;
      }

      /* There is no generic fallback for these kernels. Propagate compilation failure to
       * the queue instead of waiting indefinitely for a request that no longer exists. */
      if (required != PSO_GENERIC && !find_in_flight_locked(kernel, required, target_md5[required]))
      {
        return nullptr;
      }

      const uint64_t start_ver = cache_version.load(std::memory_order_acquire);
      /* Wait until a matching kernel finishes compiling, or wake on error/cancel/MD5 update. */
      done_cond_var.wait_for(lock, std::chrono::milliseconds(10), [&]() {
        return !running.load(std::memory_order_acquire) ||
               device->has_error.load(std::memory_order_acquire) || device->is_cancelled() ||
               cache_version.load(std::memory_order_acquire) != start_ver ||
               device->md5_generation.load(std::memory_order_acquire) != observed_md5_gen;
      });
    }
  }
  return nullptr;
}

static string get_metalbin_relative_name(id<MTLDevice> mtlDevice,
                                         DeviceKernel device_kernel,
                                         MetalPipelineType pso_type,
                                         const string &kernels_md5,
                                         const int threads_per_threadgroup)
{
  NSProcessInfo *processInfo = [NSProcessInfo processInfo];
  string osVersion = [[processInfo operatingSystemVersionString] UTF8String];
  MD5Hash local_md5;
  local_md5.append(kernels_md5);
  local_md5.append(osVersion);
  local_md5.append((uint8_t *)&threads_per_threadgroup, sizeof(threads_per_threadgroup));

  /* Replace non-alphanumerical characters with underscores. */
  string device_name = [mtlDevice.name UTF8String];
  for (char &c : device_name) {
    if ((c < '0' || c > '9') && (c < 'a' || c > 'z') && (c < 'A' || c > 'Z')) {
      c = '_';
    }
  }

  string metalbin_name = device_name;
  metalbin_name = path_join(metalbin_name, device_kernel_as_string(device_kernel));
  metalbin_name = path_join(metalbin_name, kernel_type_as_string(pso_type));
  metalbin_name = path_join(metalbin_name, local_md5.get_hex() + ".bin");
  return metalbin_name;
}

bool MetalKernelPipeline::should_use_binary_archive() const
{
  /* Issues with binary archives in older macOS versions. */
  if (@available(macOS 15.4, *)) {
    if (auto *str = getenv("CYCLES_METAL_DISABLE_BINARY_ARCHIVES")) {
      if (atoi(str) != 0) {
        /* Don't archive if we have opted out by env var. */
        return false;
      }
    }

    if (use_metalrt && device_kernel_has_intersection(device_kernel)) {
      /* Binary linked functions aren't supported in binary archives. */
      return false;
    }

    if (pso_type == PSO_GENERIC) {
      /* Archive the generic kernels. */
      return true;
    }

    if ((device_kernel >= DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND &&
         device_kernel <= DEVICE_KERNEL_INTEGRATOR_SHADE_DEDICATED_LIGHT) ||
        (device_kernel >= DEVICE_KERNEL_SHADER_EVAL_DISPLACE &&
         device_kernel <= DEVICE_KERNEL_SHADER_EVAL_VOLUME_DENSITY))
    {
      /* Archive all shade kernels - they take a long time to compile. */
      return true;
    }

    /* The remaining kernels are all fast to compile. They may get cached by the system shader
     * cache, but will be quick to regenerate if not. */
  }
  return false;
}

static MTLFunctionConstantValues *GetConstantValues(const KernelData *data = nullptr)
{
  MTLFunctionConstantValues *constant_values = [MTLFunctionConstantValues new];

  MTLDataType MTLDataType_int = MTLDataTypeInt;
  MTLDataType MTLDataType_float = MTLDataTypeFloat;
  MTLDataType MTLDataType_float2 = MTLDataTypeFloat2;
  MTLDataType MTLDataType_float4 = MTLDataTypeFloat4;
  KernelData zero_data = {0};
  if (!data) {
    data = &zero_data;
  }
  [constant_values setConstantValue:&zero_data type:MTLDataType_int atIndex:Kernel_DummyConstant];

  bool next_member_is_specialized = true;

#  define KERNEL_STRUCT_MEMBER_DONT_SPECIALIZE next_member_is_specialized = false;

#  define KERNEL_STRUCT_MEMBER(parent, _type, name) \
    [constant_values setConstantValue:next_member_is_specialized ? (void *)&data->parent.name : \
                                                                   (void *)&zero_data \
                                 type:MTLDataType_##_type \
                              atIndex:KernelData_##parent##_##name]; \
    next_member_is_specialized = true;

#  include "kernel/data_template.h"

  [constant_values setConstantValue:&data->kernel_features
                               type:MTLDataTypeULong
                            atIndex:KernelData_kernel_features];

  return constant_values;
}

void MetalDispatchPipeline::free_intersection_function_tables()
{
  for (int table = 0; table < METALRT_TABLE_NUM; table++) {
    if (intersection_func_table[table]) {
      /* Add the table to the delayed free list of the device that created it. */
      metal_device->metal_mem_free(intersection_func_table[table]);
      intersection_func_table[table] = nil;
    }
  }
}

MetalDispatchPipeline::~MetalDispatchPipeline()
{
  free_intersection_function_tables();
}

bool MetalDispatchPipeline::update(MetalDevice *metal_device, DeviceKernel kernel)
{
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(metal_device->mtlDevice);
  if (!shader_cache) {
    return false;
  }
  const uint64_t cache_ver = shader_cache->cache_version.load(std::memory_order_acquire);
  const uint64_t md5_gen = metal_device->md5_generation.load(std::memory_order_acquire);

  if (this->metal_device == metal_device && pipeline_id != -1 &&
      cached_cache_version_ == cache_ver && cached_md5_generation_ == md5_gen)
  {
    /* Fast path: neither ShaderCache nor device kernel MD5s changed since last lookup. */
    return true;
  }

  this->metal_device = metal_device;
  std::shared_ptr<const MetalKernelPipeline> best_pipeline = shader_cache->get_best_pipeline(
      kernel, metal_device);
  if (!best_pipeline) {
    return false;
  }

  /* Store the pre-lookup version snapshots so any concurrent update that happened during
   * get_best_pipeline() will still trigger a refresh on the next call (zero TOCTOU). */
  cached_cache_version_ = cache_ver;
  cached_md5_generation_ = md5_gen;

  if (pipeline_id == best_pipeline->pipeline_id) {
    /* The best pipeline is already active - nothing to do. */
    return true;
  }
  active_kernel_pipeline_ = best_pipeline;
  pipeline_id = best_pipeline->pipeline_id;
  pipeline = best_pipeline->pipeline;
  pso_type = best_pipeline->pso_type;
  num_threads_per_block = best_pipeline->num_threads_per_block;

  /* Create the MTLIntersectionFunctionTables if needed. */
  if (best_pipeline->use_metalrt && device_kernel_has_intersection(best_pipeline->device_kernel)) {
    free_intersection_function_tables();

    for (int table = 0; table < METALRT_TABLE_NUM; table++) {
      if (best_pipeline->table_functions[table] == nil ||
          best_pipeline->table_functions[table].count == 0)
      {
        continue;
      }
      @autoreleasepool {
        MTLIntersectionFunctionTableDescriptor *ift_desc =
            [[MTLIntersectionFunctionTableDescriptor alloc] init];
        ift_desc.functionCount = best_pipeline->table_functions[table].count;
        intersection_func_table[table] = [this->pipeline
            newIntersectionFunctionTableWithDescriptor:ift_desc];
        [ift_desc release];

        /* Finally write the function handles into this pipeline's table */
        int size = int([best_pipeline->table_functions[table] count]);
        for (int i = 0; i < size; i++) {
          id fn = best_pipeline->table_functions[table][i];
          if (fn == [NSNull null]) {
            continue;
          }
          id<MTLFunctionHandle> handle = [pipeline functionHandleWithFunction:fn];
          [intersection_func_table[table] setFunction:handle atIndex:i];
        }

        /* Bind launch_params into the intersection function table once, when the table is
         * (re)created. launch_params_buffer is allocated once and never moves, and the binding
         * persists on the table, so there's no need to rebind it on every dispatch. */
        [intersection_func_table[table] setBuffer:metal_device->launch_params_buffer
                                           offset:0
                                          atIndex:1];

        metal_device->metal_mem_alloc(intersection_func_table[table]);
      }
    }
  }

  return true;
}

MetalKernelPipeline::~MetalKernelPipeline()
{
  for (int i = 0; i < METALRT_TABLE_NUM; i++) {
    [table_functions[i] release];
    table_functions[i] = nil;
  }
  [function release];
  function = nil;
  [pipeline release];
  pipeline = nil;
  [mtlLibrary release];
  mtlLibrary = nil;
}

id<MTLFunction> MetalKernelPipeline::make_intersection_function(const char *function_name)
{
  MTLFunctionDescriptor *desc = [MTLIntersectionFunctionDescriptor functionDescriptor];
  desc.name = @(function_name);

  MTLFunctionConstantValues *constant_values = (pso_type != PSO_GENERIC) ?
                                                   GetConstantValues(&kernel_data_) :
                                                   GetConstantValues();
  desc.constantValues = constant_values;
  [constant_values release];

  NSError *error = nullptr;
  id<MTLFunction> rt_intersection_function = [mtlLibrary newFunctionWithDescriptor:desc
                                                                             error:&error];

  if (rt_intersection_function == nil) {
    NSString *err = [error localizedDescription];
    string errors = err ? [err UTF8String] : "nil";

    error_str = string_printf(
        "Error getting intersection function \"%s\": %s", function_name, errors.c_str());
  }
  else {
    rt_intersection_function.label = @(function_name);
  }
  return rt_intersection_function;
}

void MetalKernelPipeline::compile()
{
  /* Release monolithic AIR MTLLibrary and MTLFunction as soon as compile() finishes (success or
   * failure) so process-lifetime ShaderCache entries do not pin 180-450 MiB of AIR bitcode. */
  struct LibraryReleaseGuard {
    MetalKernelPipeline *self;
    ~LibraryReleaseGuard()
    {
      if (self->function != nil) {
        [self->function release];
        self->function = nil;
      }
      if (self->mtlLibrary != nil) {
        [self->mtlLibrary release];
        self->mtlLibrary = nil;
      }
    }
  } release_guard{this};

  const std::string function_name = std::string("cycles_metal_") +
                                    device_kernel_as_string(device_kernel);

  NSError *error = nullptr;

  MTLFunctionDescriptor *func_desc = [MTLIntersectionFunctionDescriptor functionDescriptor];
  func_desc.name = @(function_name.c_str());

  MTLFunctionConstantValues *constant_values = (pso_type != PSO_GENERIC) ?
                                                   GetConstantValues(&kernel_data_) :
                                                   GetConstantValues();
  func_desc.constantValues = constant_values;
  [constant_values release];

  function = [mtlLibrary newFunctionWithDescriptor:func_desc error:&error];

  if (function == nil) {
    NSString *err = [error localizedDescription];
    string errors = err ? [err UTF8String] : "nil";
    error_str = string_printf(
        "Error getting function \"%s\": %s", function_name.c_str(), errors.c_str());
    metal_printf("%s", error_str.c_str());
    failed = true;
    return;
  }

  function.label = @(function_name.c_str());

  NSArray *linked_functions = nil;

  if (use_metalrt && device_kernel_has_intersection(device_kernel)) {

    NSMutableSet *unique_functions = [[NSMutableSet alloc] init];
    const bool adaptive = DebugFlags().metal.adaptive_compile;
    const bool has_hair_compiled = !adaptive || ((kernel_features & KERNEL_FEATURE_HAIR) != 0);
    const bool has_point_compiled = !adaptive ||
                                    ((kernel_features & KERNEL_FEATURE_POINTCLOUD) != 0);
    const bool has_volume_compiled = !adaptive || ((kernel_features & KERNEL_FEATURE_VOLUME) != 0);
    bool ift_failed = false;

    auto add_intersection_functions = [&](int table_index,
                                          const char *tri_fn,
                                          const char *curve_fn = nullptr,
                                          const char *point_fn = nullptr) {
      if (ift_failed) {
        return;
      }
      /* Preserve fixed MetalRT IFT slot indices: 0 = triangle, 1 = curve, 2 = pointcloud.
       * Omit unused curve/point functions when not compiled or when specializing for scenes
       * without them, and never pass nil into Foundation containers. */
      const bool need_curve = (curve_fn != nullptr) && has_hair_compiled &&
                              (pso_type == PSO_GENERIC || kernel_data_.bvh.have_curves);
      const bool need_point = (point_fn != nullptr) && has_point_compiled &&
                              (pso_type == PSO_GENERIC || kernel_data_.bvh.have_points);
      NSMutableArray *fns = [NSMutableArray array];
      id<MTLFunction> f_tri = make_intersection_function(tri_fn);
      if (f_tri == nil) {
        metal_printf("MetalRT IFT error: %s", error_str.c_str());
        ift_failed = true;
        return;
      }
      [fns addObject:f_tri];
      [unique_functions addObject:f_tri];
      [f_tri release];

      if (need_curve || need_point) {
        if (need_curve) {
          id<MTLFunction> f_curve = make_intersection_function(curve_fn);
          if (f_curve == nil) {
            if (kernel_data_.bvh.have_curves) {
              metal_printf("MetalRT IFT error: %s", error_str.c_str());
              ift_failed = true;
              return;
            }
            [fns addObject:[NSNull null]];
          }
          else {
            [fns addObject:f_curve];
            [unique_functions addObject:f_curve];
            [f_curve release];
          }
        }
        else {
          [fns addObject:[NSNull null]];
        }
        if (need_point) {
          id<MTLFunction> f_point = make_intersection_function(point_fn);
          if (f_point == nil) {
            if (kernel_data_.bvh.have_points) {
              metal_printf("MetalRT IFT error: %s", error_str.c_str());
              ift_failed = true;
              return;
            }
            [fns addObject:[NSNull null]];
          }
          else {
            [fns addObject:f_point];
            [unique_functions addObject:f_point];
            [f_point release];
          }
        }
      }
      table_functions[table_index] = [[NSArray alloc] initWithArray:fns];
    };

    /* Only link the intersection function tables actually invoked by this kernel. This avoids
     * compiling and budgeting register/stack state for unrelated intersection handlers. */
    const bool need_default = (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST ||
                               device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_DEDICATED_LIGHT ||
                               device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE ||
                               device_kernel == DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE);
    const bool need_shadow = (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW ||
                              device_kernel == DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE);
    const bool need_shadow_all =
        (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW) &&
        (pso_type == PSO_GENERIC || kernel_data_.integrator.transparent_shadows);
    /* subsurface.h calls integrator_volume_stack_update_for_subsurface() -> scene_intersect_volume()
     * whenever __VOLUME__ is compiled and volumes are active. */
    const bool need_volume =
        (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_VOLUME_STACK) ||
        (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE && has_volume_compiled &&
         (pso_type == PSO_GENERIC || kernel_data_.integrator.use_volumes));
    const bool need_local = (device_kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE ||
                             device_kernel == DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE);

    if (need_default) {
      add_intersection_functions(METALRT_TABLE_DEFAULT,
                                 "__intersection__tri",
                                 "__intersection__curve",
                                 "__intersection__point");
    }
    if (need_shadow) {
      add_intersection_functions(METALRT_TABLE_SHADOW,
                                 "__intersection__tri_shadow",
                                 "__intersection__curve_shadow",
                                 "__intersection__point_shadow");
    }
    if (need_shadow_all) {
      add_intersection_functions(METALRT_TABLE_SHADOW_ALL,
                                 "__intersection__tri_shadow_all",
                                 "__intersection__curve_shadow_all",
                                 "__intersection__point_shadow_all");
    }
    if (need_volume) {
      add_intersection_functions(METALRT_TABLE_VOLUME, "__intersection__volume_tri");
    }
    if (need_local) {
      add_intersection_functions(METALRT_TABLE_LOCAL, "__intersection__local_tri");
      add_intersection_functions(METALRT_TABLE_LOCAL_MBLUR, "__intersection__local_tri_mblur");
      add_intersection_functions(METALRT_TABLE_LOCAL_SINGLE_HIT,
                                 "__intersection__local_tri_single_hit");
      add_intersection_functions(METALRT_TABLE_LOCAL_SINGLE_HIT_MBLUR,
                                 "__intersection__local_tri_single_hit_mblur");
    }

    if (ift_failed) {
      [unique_functions release];
      failed = true;
      return;
    }

    linked_functions = [[NSArray arrayWithArray:[unique_functions allObjects]]
        sortedArrayUsingComparator:^NSComparisonResult(id<MTLFunction> f1, id<MTLFunction> f2) {
          return [f1.label compare:f2.label];
        }];
    [unique_functions release];
    unique_functions = nil;
  }

  MTLComputePipelineDescriptor *computePipelineStateDescriptor =
      [[MTLComputePipelineDescriptor alloc] init];

  computePipelineStateDescriptor.buffers[0].mutability = MTLMutabilityImmutable;
  computePipelineStateDescriptor.buffers[1].mutability = MTLMutabilityImmutable;
  computePipelineStateDescriptor.buffers[2].mutability = MTLMutabilityImmutable;

  computePipelineStateDescriptor.maxTotalThreadsPerThreadgroup = threads_per_threadgroup;
  computePipelineStateDescriptor.threadGroupSizeIsMultipleOfThreadExecutionWidth = true;

  computePipelineStateDescriptor.computeFunction = function;

  /* Attach the additional functions to an MTLLinkedFunctions object */
  if (linked_functions) {
    MTLLinkedFunctions *linked_fns_obj = [[MTLLinkedFunctions alloc] init];
    linked_fns_obj.functions = linked_functions;
    computePipelineStateDescriptor.linkedFunctions = linked_fns_obj;
    [linked_fns_obj release];
  }
  computePipelineStateDescriptor.maxCallStackDepth = 1;
  if (use_metalrt && device_kernel_has_intersection(device_kernel)) {
    computePipelineStateDescriptor.maxCallStackDepth = 2;
  }

  MTLPipelineOption pipelineOptions = MTLPipelineOptionNone;

  bool use_binary_archive = should_use_binary_archive();
  bool loading_existing_archive = false;
  bool creating_new_archive = false;

  id<MTLBinaryArchive> archive = nil;
  string metalbin_path;
  string metalbin_name;
  if (use_binary_archive) {
    metalbin_name = get_metalbin_relative_name(
        mtlDevice, device_kernel, pso_type, kernels_md5, this->threads_per_threadgroup);

    metalbin_path = path_cache_get(path_join("kernels", metalbin_name));
    path_create_directories(metalbin_path);

    /* Check if shader binary exists on disk, and if so, update the file timestamp for LRU purging
     * to work as intended. */
    loading_existing_archive = path_cache_kernel_exists_and_mark_used(metalbin_path);
    creating_new_archive = !loading_existing_archive;

    MTLBinaryArchiveDescriptor *archiveDesc = [[MTLBinaryArchiveDescriptor alloc] init];
    if (loading_existing_archive) {
      archiveDesc.url = [NSURL fileURLWithPath:@(metalbin_path.c_str())];
    }
    NSError *archive_error = nil;
    archive = [mtlDevice newBinaryArchiveWithDescriptor:archiveDesc error:&archive_error];
    if (!archive && loading_existing_archive) {
      /* Existing archive on disk is corrupt or unreadable; leave the published path intact and
       * allocate a fresh private archive to atomically replace it only after compilation and
       * serialization succeed. */
      const char *err = archive_error ? [[archive_error localizedDescription] UTF8String] : nullptr;
      metal_printf("Corrupt binary archive %s (%s) - recreating",
                   metalbin_name.c_str(),
                   err ? err : "nil");
      loading_existing_archive = false;
      creating_new_archive = true;
      archiveDesc.url = nil;
      archive_error = nil;
      archive = [mtlDevice newBinaryArchiveWithDescriptor:archiveDesc error:&archive_error];
    }
    if (!archive) {
      const char *err = archive_error ? [[archive_error localizedDescription] UTF8String] : nullptr;
      metal_printf("newBinaryArchiveWithDescriptor failed: %s", err ? err : "nil");
      loading_existing_archive = false;
      creating_new_archive = false;
    }
    [archiveDesc release];

    if (loading_existing_archive && archive) {
      pipelineOptions = MTLPipelineOptionFailOnBinaryArchiveMiss;
      computePipelineStateDescriptor.binaryArchives = [NSArray arrayWithObjects:archive, nil];
    }
  }

  bool recreate_archive = false;
  bool archive_has_pso = false;

  /* Lambda to do the actual pipeline compilation. */
  auto do_compilation = [&]() {
    __block string compile_error_str;

    if (loading_existing_archive || !DebugFlags().metal.use_async_pso_creation) {
      /* Use the blocking variant of newComputePipelineStateWithDescriptor if an archive exists on
       * disk. It should load almost instantaneously, and will fail gracefully when loading a
       * corrupt archive (unlike the async variant). */
      NSError *error = nil;
      pipeline = [mtlDevice newComputePipelineStateWithDescriptor:computePipelineStateDescriptor
                                                          options:pipelineOptions
                                                       reflection:nullptr
                                                            error:&error];
      const char *err = error ? [[error localizedDescription] UTF8String] : nullptr;
      compile_error_str = err ? err : "nil";
    }
    else {
      /* Use the async variant of newComputePipelineStateWithDescriptor if no archive exists on
       * disk. Store result in shared AsyncCompileSync (never touching `this` from the completion
       * block) so early shutdown cannot UAF `this`. */
      struct AsyncCompileSync {
        std::mutex mutex;
        std::condition_variable cv;
        bool finished = false;
        bool abandoned = false;
        id<MTLComputePipelineState> result_pipeline = nil;
        string result_error;
      };
      auto sync = std::make_shared<AsyncCompileSync>();
      [mtlDevice
          newComputePipelineStateWithDescriptor:computePipelineStateDescriptor
                                        options:pipelineOptions
                              completionHandler:^(id<MTLComputePipelineState> computePipelineState,
                                                  MTLComputePipelineReflection * /*reflection*/,
                                                  NSError *error) {
                                const char *err = error ?
                                                      [[error localizedDescription] UTF8String] :
                                                      nullptr;
                                string err_copy = err ? err : "nil";

                                std::lock_guard<std::mutex> lock(sync->mutex);
                                if (!sync->abandoned) {
                                  if (computePipelineState) {
                                    sync->result_pipeline = [computePipelineState retain];
                                  }
                                  sync->result_error = std::move(err_copy);
                                  sync->finished = true;
                                }
                                sync->cv.notify_one();
                              }];

      /* Wait immediately for compilation to finish, waking periodically to check app shutdown. */
      std::unique_lock<std::mutex> lock(sync->mutex);
      while (ShaderCache::running.load(std::memory_order_acquire) && !sync->finished) {
        sync->cv.wait_for(lock, std::chrono::milliseconds(10));
      }
      if (sync->finished) {
        pipeline = sync->result_pipeline;
        sync->result_pipeline = nil;
        compile_error_str = std::move(sync->result_error);
      }
      else {
        sync->abandoned = true;
        compile_error_str = "cancelled during shutdown";
      }
    }

    if (creating_new_archive && archive && pipeline) {
      /* Add pipeline into the new archive; only serialize/publish if this succeeds. */
      NSError *add_error = nil;
      if ([archive addComputePipelineFunctionsWithDescriptor:computePipelineStateDescriptor
                                                       error:&add_error])
      {
        archive_has_pso = true;
      }
      else {
        NSString *errStr = [add_error localizedDescription];
        metal_printf("Failed to add PSO to archive:\n%s", errStr ? [errStr UTF8String] : "nil");
        creating_new_archive = false;
        recreate_archive = false;
        archive_has_pso = false;
      }
    }

    if (!pipeline) {
      this->error_str = string_printf("newComputePipelineStateWithDescriptor failed for \"%s\": %s",
                                      device_kernel_as_string(device_kernel),
                                      compile_error_str.c_str());
      metal_printf(
          "newComputePipelineStateWithDescriptor failed for \"%s\"%s. "
          "Error:\n%s\n",
          device_kernel_as_string(device_kernel),
          (archive && !recreate_archive) ? " Archive may be incomplete or corrupt - attempting "
                                           "recreation.." :
                                           "",
          compile_error_str.c_str());
    }
  };

  double starttime = time_dt();

  do_compilation();

  /* An archive might have a corrupt or mismatched entry and fail to materialize the pipeline.
   * Leave the published archive pathname untouched while building a fresh private archive, clear
   * binaryArchives on the descriptor so compilation succeeds cleanly, and atomically replace on
   * disk only after both addComputePipelineFunctionsWithDescriptor and serialization succeed. */
  if (pipeline == nil && loading_existing_archive &&
      ShaderCache::running.load(std::memory_order_acquire))
  {
    recreate_archive = true;
    loading_existing_archive = false;
    creating_new_archive = true;
    archive_has_pso = false;
    pipelineOptions = MTLPipelineOptionNone;
    computePipelineStateDescriptor.binaryArchives = nil;
    if (archive) {
      [archive release];
      archive = nil;
    }

    MTLBinaryArchiveDescriptor *freshDesc = [[MTLBinaryArchiveDescriptor alloc] init];
    NSError *freshErr = nil;
    archive = [mtlDevice newBinaryArchiveWithDescriptor:freshDesc error:&freshErr];
    [freshDesc release];

    do_compilation();
  }

  double duration = time_dt() - starttime;

  if (pipeline == nil) {
    metal_printf("%16s | %2d | %-55s | %7.2fs | FAILED!",
                 kernel_type_as_string(pso_type),
                 device_kernel,
                 device_kernel_as_string(device_kernel),
                 duration);
    [computePipelineStateDescriptor release];
    [archive release];
    failed = true;
    return;
  }

  /* Always clamp num_threads_per_block to the compiled pipeline's legal hardware maximum. */
  const int max_block = std::max(
      (int)pipeline.threadExecutionWidth,
      (int)round_down(pipeline.maxTotalThreadsPerThreadgroup, pipeline.threadExecutionWidth));
  if (!num_threads_per_block || num_threads_per_block > max_block) {
    num_threads_per_block = max_block;
  }

  if (ShaderCache::running.load(std::memory_order_acquire)) {
    if (archive && archive_has_pso && (creating_new_archive || recreate_archive)) {
      /* Serialize to a process-unique temporary file and atomically rename into place so
       * concurrent sessions or abrupt termination can never leave a partial/corrupt .bin file. */
      const string tmp_path = metalbin_path + ".tmp." + to_string(int(getpid())) + "." +
                              to_string(pipeline_id);
      NSError *save_error = nil;
      if (![archive serializeToURL:[NSURL fileURLWithPath:@(tmp_path.c_str())] error:&save_error]) {
        metal_printf("Failed to save binary archive to %s, error:\n%s",
                     metalbin_path.c_str(),
                     save_error ? [[save_error localizedDescription] UTF8String] : "nil");
        path_remove(tmp_path);
      }
      else if (std::rename(tmp_path.c_str(), metalbin_path.c_str()) != 0) {
        metal_printf("Failed to atomically move binary archive %s -> %s",
                     tmp_path.c_str(),
                     metalbin_path.c_str());
        path_remove(tmp_path);
      }
      else {
        size_t max_old_entries = 32;
        if (const char *env_limit = getenv("CYCLES_METAL_CACHE_MAX_ENTRIES")) {
          const int parsed = atoi(env_limit);
          if (parsed >= 1) {
            max_old_entries = size_t(parsed);
          }
        }
        path_cache_kernel_mark_added_and_clear_old(metalbin_path, max_old_entries);
      }
    }
  }

  this->loaded = true;
  [computePipelineStateDescriptor release];
  computePipelineStateDescriptor = nil;
  [archive release];
  archive = nil;

  if (!use_binary_archive) {
    metal_printf("%16s | %2d | %-55s | %7.2fs",
                 kernel_type_as_string(pso_type),
                 int(device_kernel),
                 device_kernel_as_string(device_kernel),
                 duration);
  }
  else {
    metal_printf("%16s | %2d | %-55s | %7.2fs | %s: %s",
                 kernel_type_as_string(pso_type),
                 device_kernel,
                 device_kernel_as_string(device_kernel),
                 duration,
                 creating_new_archive ? " new" : "load",
                 metalbin_name.c_str());
  }
}

bool MetalDeviceKernels::load(MetalDevice *device,
                              MetalPipelineType pso_type,
                              const std::shared_ptr<const MetalKernelSnapshot> &snapshot,
                              int device_id)
{
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
  if (!shader_cache) {
    return false;
  }
  const std::shared_ptr<const MetalKernelSnapshot> active_snapshot =
      snapshot ? snapshot : device->kernel_snapshot[pso_type];
  if (!active_snapshot) {
    return false;
  }
  const int resolved_device_id = (device_id != 0) ? device_id : device->device_id;
  for (int i = 0; i < DEVICE_KERNEL_NUM; i++) {
    shader_cache->load_kernel(
        (DeviceKernel)i, device, pso_type, *active_snapshot, resolved_device_id);
  }
  return true;
}

void MetalDeviceKernels::wait_for_all()
{
  for (const auto &cache : snapshot_shader_caches()) {
    cache->wait_for_all();
  }
}

void MetalDeviceKernels::wait_ready(
    const MetalDevice *device,
    const std::shared_ptr<const MetalKernelSnapshot> &generic_snapshot,
    int timeout_ms)
{
  if (std::shared_ptr<ShaderCache> cache = get_shader_cache(device->mtlDevice)) {
    cache->wait_ready(device, generic_snapshot, timeout_ms);
  }
}

uint64_t MetalDeviceKernels::get_cache_version(id<MTLDevice> mtlDevice)
{
  if (std::shared_ptr<ShaderCache> cache = get_shader_cache(mtlDevice)) {
    return cache->cache_version.load(std::memory_order_acquire);
  }
  return 0;
}

void MetalDeviceKernels::wait_for_progress(id<MTLDevice> mtlDevice,
                                           uint64_t expected_version,
                                           int timeout_ms)
{
  if (std::shared_ptr<ShaderCache> cache = get_shader_cache(mtlDevice)) {
    cache->wait_for_progress(expected_version, timeout_ms);
  }
}

void MetalDeviceKernels::notify_all(id<MTLDevice> mtlDevice)
{
  if (std::shared_ptr<ShaderCache> cache = get_shader_cache(mtlDevice)) {
    cache->notify_all();
  }
}

int MetalDeviceKernels::num_incomplete_specialization_requests()
{
  /* Return total ongoing specialization requests across all active ShaderCaches. */
  int total = 0;
  for (const auto &cache : snapshot_shader_caches()) {
    total += cache->incomplete_specialization_requests;
  }
  return total;
}

int MetalDeviceKernels::get_loaded_kernel_count(
    const MetalDevice *device,
    MetalPipelineType pso_type,
    const std::shared_ptr<const MetalKernelSnapshot> &snapshot)
{
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
  if (!shader_cache) {
    return DEVICE_KERNEL_NUM;
  }
  const std::shared_ptr<const MetalKernelSnapshot> active_snapshot =
      snapshot ? snapshot : device->get_kernel_snapshot(pso_type);
  if (!active_snapshot) {
    return 0;
  }
  int loaded_count = DEVICE_KERNEL_NUM;
  for (int i = 0; i < DEVICE_KERNEL_NUM; i++) {
    if (!shader_cache->is_kernel_loaded((DeviceKernel)i, *active_snapshot, pso_type)) {
      loaded_count -= 1;
    }
  }
  return loaded_count;
}

bool MetalDeviceKernels::has_missing_unqueued_generic_kernels(
    const MetalDevice *device, const std::shared_ptr<const MetalKernelSnapshot> &snapshot)
{
  if (!snapshot) {
    return false;
  }
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
  if (!shader_cache) {
    return false;
  }
  for (int i = 0; i < DEVICE_KERNEL_NUM; i++) {
    if (shader_cache->has_missing_unqueued_kernel((DeviceKernel)i, *snapshot, PSO_GENERIC)) {
      return true;
    }
  }
  return false;
}

bool MetalDeviceKernels::should_load_kernels(
    const MetalDevice *device,
    MetalPipelineType pso_type,
    const std::shared_ptr<const MetalKernelSnapshot> &snapshot,
    int device_id)
{
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
  if (!shader_cache) {
    return false;
  }
  const std::shared_ptr<const MetalKernelSnapshot> active_snapshot =
      snapshot ? snapshot : device->kernel_snapshot[pso_type];
  if (!active_snapshot) {
    return false;
  }
  for (int i = 0; i < DEVICE_KERNEL_NUM; i++) {
    if (shader_cache->should_load_kernel((DeviceKernel)i, *active_snapshot, pso_type, device_id)) {
      return true;
    }
  }
  return false;
}

bool MetalDeviceKernels::has_cached_binary_archive(const MetalDevice *device,
                                                   DeviceKernel device_kernel,
                                                   MetalPipelineType pso_type,
                                                   const string &kernels_md5)
{
  if (@available(macOS 15.4, *)) {
    if (auto *str = getenv("CYCLES_METAL_DISABLE_BINARY_ARCHIVES")) {
      if (atoi(str) != 0) {
        return false;
      }
    }
    if (kernels_md5.empty()) {
      return false;
    }
    std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
    if (!shader_cache) {
      return false;
    }
    int threads_per_threadgroup = device->max_threads_per_threadgroup;
    if (shader_cache->occupancy_tuning[device_kernel].threads_per_threadgroup) {
      threads_per_threadgroup = shader_cache->occupancy_tuning[device_kernel]
                                    .threads_per_threadgroup;
    }
    const string metalbin_name = get_metalbin_relative_name(
        device->mtlDevice, device_kernel, pso_type, kernels_md5, threads_per_threadgroup);
    const string metalbin_path = path_cache_get(path_join("kernels", metalbin_name));
    return path_exists(metalbin_path);
  }
  return false;
}

std::shared_ptr<const MetalKernelPipeline> MetalDeviceKernels::get_best_pipeline(
    const MetalDevice *device, DeviceKernel kernel)
{
  std::shared_ptr<ShaderCache> shader_cache = get_shader_cache(device->mtlDevice);
  if (!shader_cache) {
    return nullptr;
  }
  return shader_cache->get_best_pipeline(kernel, device);
}

bool MetalDeviceKernels::is_benchmark_warmup()
{
  NSArray *args = [[NSProcessInfo processInfo] arguments];
  for (int i = 0; i < args.count; i++) {
    if (const char *arg = [[args objectAtIndex:i] cStringUsingEncoding:NSASCIIStringEncoding]) {
      if (!strcmp(arg, "--warm-up")) {
        return true;
      }
    }
  }
  return false;
}

bool MetalDeviceKernels::is_shutting_down()
{
  return !ShaderCache::running.load(std::memory_order_acquire);
}

bool MetalDeviceKernels::try_enter_async_task()
{
  AsyncTaskTracker &tracker = get_async_tracker();
  if (!tracker.accepting.load(std::memory_order_acquire)) {
    return false;
  }
  std::lock_guard<std::mutex> lock(tracker.mutex);
  if (!tracker.accepting.load(std::memory_order_relaxed)) {
    return false;
  }
  tracker.active_tasks += 1;
  return true;
}

void MetalDeviceKernels::exit_async_task()
{
  AsyncTaskTracker &tracker = get_async_tracker();
  std::lock_guard<std::mutex> lock(tracker.mutex);
  tracker.active_tasks -= 1;
  if (tracker.active_tasks == 0) {
    tracker.cv.notify_all();
  }
}

void MetalDeviceKernels::static_deinitialize()
{
  /* Stop accepting new async blocks and shader cache lookups, publish shutdown, wake all waiters,
   * drain live GCD compilation/specialization blocks, and join compiler threads outside the
   * registry lock before destroying any ShaderCache. */
  AsyncTaskTracker &tracker = get_async_tracker();
  {
    std::lock_guard<std::mutex> lock(tracker.mutex);
    tracker.accepting.store(false, std::memory_order_release);
  }

  std::vector<std::shared_ptr<ShaderCache>> caches_to_destroy;
  {
    thread_scoped_lock lock(g_shaderCacheMutex);
    g_shaderCacheShuttingDown = true;
    ShaderCache::running.store(false, std::memory_order_release);
    caches_to_destroy.reserve(g_shaderCaches.size());
    for (auto &entry : g_shaderCaches) {
      caches_to_destroy.push_back(std::move(entry.second));
    }
    g_shaderCaches.clear();
  }

  for (auto &cache : caches_to_destroy) {
    cache->signal_shutdown();
  }

  {
    std::unique_lock<std::mutex> lock(tracker.mutex);
    tracker.cv.wait(lock, [&]() { return tracker.active_tasks == 0; });
  }

  for (auto &cache : caches_to_destroy) {
    cache->join_threads();
  }
  caches_to_destroy.clear();
}

CCL_NAMESPACE_END

#endif /* WITH_METAL */
