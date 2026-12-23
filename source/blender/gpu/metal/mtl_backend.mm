/* SPDX-FileCopyrightText: 2022-2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <shared_mutex>
#include <string>
#include <unistd.h>

#include "BLI_fileops.hh"
#include "BLI_hash.hh"
#include "BLI_memory_cache.hh"
#include "BLI_path_utils.hh"
#include "BLI_threads.hh"

#include "BKE_appdir.hh"
#include "BKE_blender_version.h"
#include "BKE_global.hh"

#include "gpu_backend.hh"
#include "mtl_backend.hh"
#include "mtl_batch.hh"
#include "mtl_context.hh"
#include "mtl_debug.hh"
#include "mtl_framebuffer.hh"
#include "mtl_immediate.hh"
#include "mtl_index_buffer.hh"
#include "mtl_pipeline_prebuild.hh"
#include "mtl_query.hh"
#include "mtl_ray_tracing.hh"
#include "mtl_shader.hh"
#include "mtl_storage_buffer.hh"
#include "mtl_texture_pool.hh"
#include "mtl_uniform_buffer.hh"
#include "mtl_vertex_buffer.hh"
#include "mtl_work_in_flight.hh"

#include "gpu_capabilities_private.hh"
#include "gpu_platform_private.hh"

#include <Cocoa/Cocoa.h>
#include <Metal/Metal.h>
#include <QuartzCore/QuartzCore.h>
#include <dispatch/dispatch.h>
#include <malloc/malloc.h>
#include <sys/sysctl.h>

namespace blender::gpu {

static CLG_LogRef LOG = {"gpu.metal"};

/* Global per-thread AutoReleasePool. */
thread_local NSAutoreleasePool *g_autoreleasepool = nil;
thread_local int g_autoreleasepool_depth = 0;

/* -------------------------------------------------------------------- */
/** \name Metal Backend
 * \{ */

  static std::atomic<MTLPipelinePrebuilder *> g_pipeline_prebuilder = nullptr;
static dispatch_queue_t g_memory_pressure_queue = nullptr;
static dispatch_source_t g_memory_pressure_source = nullptr;
static std::atomic<bool> g_memory_pressure_active = false;
static std::atomic<uint64_t> g_memory_pressure_generation = 0;

/* Persistent on-disk MTLBinaryArchive cache for compiled Metal render/compute PSOs.
 * Shared-locked on read (new*PipelineStateWithDescriptor), exclusive-locked on add/serialize. */
static std::shared_mutex g_pso_archive_mutex;
static id<MTLBinaryArchive> g_pso_archive = nil;
static id<MTLDevice> g_pso_archive_device = nil;
static std::string g_pso_archive_path;
static std::atomic<bool> g_pso_archive_init_attempted = false;
static uint32_t g_pso_archive_dirty_count = 0;

static std::string mtl_pso_cache_dir_get()
{
  if (const char *env_dir = std::getenv("ANGELO_METAL_BINARY_ARCHIVE_DIR")) {
    if (env_dir[0] != '\0') {
      return std::string(env_dir);
    }
  }
  char cache_dir[FILE_MAX] = "";
  BKE_appdir_folder_caches(cache_dir, sizeof(cache_dir));
  if (cache_dir[0] == '\0') {
    return "";
  }
  BLI_path_join(cache_dir, sizeof(cache_dir), cache_dir, "metal_pso_cache");
  return std::string(cache_dir);
}

/* Hard cap for opt-in MTLBinaryArchive files. An unbounded archive can grow to hundreds of
 * megabytes, forcing Metal to deserialize the entire flatbuffer into permanent dirty heap memory
 * on startup and re-serialize on exit. */
static constexpr size_t kMaxPSOArchiveBytes = 32ULL * 1024ULL * 1024ULL;

static bool mtl_pso_archive_enabled()
{
  /* macOS already maintains an OS-managed, bounded Metal shader cache across launches. Keep the
   * in-process MTLBinaryArchive disabled by default (explicit opt-in via ANGELO_METAL_PSO_CACHE=1)
   * so startup, EEVEE, and idle GUI footprint never pay monolithic archive deserialization cost. */
  if (const char *env = std::getenv("ANGELO_METAL_PSO_CACHE")) {
    return std::atoi(env) > 0;
  }
  return false;
}

static void mtl_pso_archive_ensure_locked(id<MTLDevice> device)
{
  if (g_pso_archive_init_attempted.load(std::memory_order_acquire)) {
    return;
  }
  if (!mtl_pso_archive_enabled() || device == nil) {
    g_pso_archive_init_attempted.store(true, std::memory_order_release);
    return;
  }
  if (@available(macOS 11.0, *)) {
    const std::string dir = mtl_pso_cache_dir_get();
    if (dir.empty() || !BLI_dir_create_recursive(dir.c_str())) {
      return;
    }
    @autoreleasepool {
      NSString *os_ver = [[NSProcessInfo processInfo] operatingSystemVersionString];
      std::string key = std::string(device.name ? [device.name UTF8String] : "metal") + "|" +
                        (os_ver ? [os_ver UTF8String] : "macos") + "|" +
                        std::to_string(BLENDER_VERSION) + "." +
                        std::to_string(BLENDER_VERSION_PATCH);
      const uint64_t hash = get_default_hash(key);
      char filename[96];
      std::snprintf(filename,
                    sizeof(filename),
                    "angelo_pso_%016llx.metallib",
                    static_cast<unsigned long long>(hash));
      char fullpath[FILE_MAX];
      BLI_path_join(fullpath, sizeof(fullpath), dir.c_str(), filename);
      g_pso_archive_path = fullpath;

      MTLBinaryArchiveDescriptor *desc = [[MTLBinaryArchiveDescriptor alloc] init];
      NSError *err = nil;
      if (BLI_exists(fullpath)) {
        const size_t existing_size = BLI_file_size(fullpath);
        if (existing_size > kMaxPSOArchiveBytes) {
          /* Refuse to deserialize oversized archives into process memory; reset cleanly. */
          BLI_delete(fullpath, false, false);
          g_pso_archive = [device newBinaryArchiveWithDescriptor:desc error:&err];
        }
        else {
          desc.url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:fullpath]];
          g_pso_archive = [device newBinaryArchiveWithDescriptor:desc error:&err];
          if (g_pso_archive == nil) {
            /* Stale or corrupt cache file (e.g. OS driver update): remove and recreate empty. */
            BLI_delete(fullpath, false, false);
            desc.url = nil;
            err = nil;
            g_pso_archive = [device newBinaryArchiveWithDescriptor:desc error:&err];
          }
        }
      }
      else {
        g_pso_archive = [device newBinaryArchiveWithDescriptor:desc error:&err];
      }
      [desc release];
      if (g_pso_archive != nil) {
        g_pso_archive_device = device;
      }
    }
  }
  g_pso_archive_init_attempted.store(true, std::memory_order_release);
}

static void mtl_pso_archive_flush_locked()
{
  if (@available(macOS 11.0, *)) {
    if (g_pso_archive == nil || g_pso_archive_dirty_count == 0 || g_pso_archive_path.empty()) {
      return;
    }
    @autoreleasepool {
      const std::string tmp_path = g_pso_archive_path + ".tmp." + std::to_string(getpid());
      NSURL *tmp_url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:tmp_path.c_str()]];
      NSError *err = nil;
      if ([g_pso_archive serializeToURL:tmp_url error:&err]) {
        if (BLI_file_size(tmp_path.c_str()) > kMaxPSOArchiveBytes) {
          BLI_delete(tmp_path.c_str(), false, false);
          g_pso_archive_dirty_count = 0;
        }
        else if (std::rename(tmp_path.c_str(), g_pso_archive_path.c_str()) == 0) {
          g_pso_archive_dirty_count = 0;
        }
        else {
          BLI_delete(tmp_path.c_str(), false, false);
        }
      }
      else {
        BLI_delete(tmp_path.c_str(), false, false);
      }
    }
  }
}

static void mtl_pso_archive_shutdown()
{
  std::unique_lock<std::shared_mutex> lock(g_pso_archive_mutex);
  mtl_pso_archive_flush_locked();
  if (g_pso_archive != nil) {
    [g_pso_archive release];
    g_pso_archive = nil;
  }
  g_pso_archive_device = nil;
  g_pso_archive_init_attempted.store(false, std::memory_order_release);
  g_pso_archive_dirty_count = 0;
}

id<MTLRenderPipelineState> MTLBackend::binary_archive_new_render_pso(
    id<MTLDevice> device,
    MTLRenderPipelineDescriptor *desc,
    MTLAutoreleasedRenderPipelineReflection *reflection,
    NSError **error)
{
  if (@available(macOS 11.0, *)) {
    if (mtl_pso_archive_enabled() && device != nil) {
      if (!g_pso_archive_init_attempted.load(std::memory_order_acquire)) {
        std::unique_lock<std::shared_mutex> init_lock(g_pso_archive_mutex);
        mtl_pso_archive_ensure_locked(device);
      }
      {
        std::shared_lock<std::shared_mutex> read_lock(g_pso_archive_mutex);
        if (g_pso_archive != nil && g_pso_archive_device == device) {
          desc.binaryArchives = @[ g_pso_archive ];
          NSError *miss_err = nil;
          id<MTLRenderPipelineState> cached = [device
              newRenderPipelineStateWithDescriptor:desc
                                           options:(MTLPipelineOptionBufferTypeInfo |
                                                    MTLPipelineOptionFailOnBinaryArchiveMiss)
                                        reflection:reflection
                                             error:&miss_err];
          desc.binaryArchives = nil;
          if (cached != nil) {
            return cached;
          }
        }
      }
      id<MTLRenderPipelineState> pso = [device
          newRenderPipelineStateWithDescriptor:desc
                                       options:MTLPipelineOptionBufferTypeInfo
                                    reflection:reflection
                                         error:error];
      if (pso != nil) {
        std::unique_lock<std::shared_mutex> write_lock(g_pso_archive_mutex);
        if (g_pso_archive != nil && g_pso_archive_device == device) {
          NSError *add_err = nil;
          if ([g_pso_archive addRenderPipelineFunctionsWithDescriptor:desc error:&add_err]) {
            g_pso_archive_dirty_count++;
            if (g_pso_archive_dirty_count >= 64) {
              mtl_pso_archive_flush_locked();
            }
          }
        }
      }
      return pso;
    }
  }
  return [device newRenderPipelineStateWithDescriptor:desc
                                              options:MTLPipelineOptionBufferTypeInfo
                                           reflection:reflection
                                                error:error];
}

id<MTLComputePipelineState> MTLBackend::binary_archive_new_compute_pso(
    id<MTLDevice> device,
    MTLComputePipelineDescriptor *desc,
    NSError **error)
{
  if (@available(macOS 11.0, *)) {
    if (mtl_pso_archive_enabled() && device != nil) {
      if (!g_pso_archive_init_attempted.load(std::memory_order_acquire)) {
        std::unique_lock<std::shared_mutex> init_lock(g_pso_archive_mutex);
        mtl_pso_archive_ensure_locked(device);
      }
      {
        std::shared_lock<std::shared_mutex> read_lock(g_pso_archive_mutex);
        if (g_pso_archive != nil && g_pso_archive_device == device) {
          desc.binaryArchives = @[ g_pso_archive ];
          NSError *miss_err = nil;
          id<MTLComputePipelineState> cached = [device
              newComputePipelineStateWithDescriptor:desc
                                            options:MTLPipelineOptionFailOnBinaryArchiveMiss
                                         reflection:nullptr
                                              error:&miss_err];
          desc.binaryArchives = nil;
          if (cached != nil) {
            return cached;
          }
        }
      }
      id<MTLComputePipelineState> pso = [device newComputePipelineStateWithDescriptor:desc
                                                                              options:MTLPipelineOptionNone
                                                                           reflection:nullptr
                                                                                error:error];
      if (pso != nil) {
        std::unique_lock<std::shared_mutex> write_lock(g_pso_archive_mutex);
        if (g_pso_archive != nil && g_pso_archive_device == device) {
          NSError *add_err = nil;
          if ([g_pso_archive addComputePipelineFunctionsWithDescriptor:desc error:&add_err]) {
            g_pso_archive_dirty_count++;
            if (g_pso_archive_dirty_count >= 64) {
              mtl_pso_archive_flush_locked();
            }
          }
        }
      }
      return pso;
    }
  }
  return [device newComputePipelineStateWithDescriptor:desc
                                               options:MTLPipelineOptionNone
                                            reflection:nullptr
                                                 error:error];
}

void MTLBackend::shader_cache_dir_clear_old()
{
  const std::string dir = mtl_pso_cache_dir_get();
  if (dir.empty() || !BLI_is_dir(dir.c_str())) {
    return;
  }
  direntry *entries = nullptr;
  const uint32_t dir_len = BLI_filelist_dir_contents(dir.c_str(), &entries);
  const time_t ts_now = std::time(nullptr);
  const time_t delete_threshold = 60 * 60 * 24 * 30; /* 30 days */
  const bool archive_enabled = mtl_pso_archive_enabled();
  for (uint32_t i = 0; i < dir_len; i++) {
    const direntry &entry = entries[i];
    if (S_ISDIR(entry.s.st_mode)) {
      continue;
    }
    const bool expired = (entry.s.st_mtime + delete_threshold < ts_now);
    const bool oversized = (entry.s.st_size > 0 && size_t(entry.s.st_size) > kMaxPSOArchiveBytes);
    if (!archive_enabled || expired || oversized) {
      BLI_delete(entry.path, false, false);
    }
  }
  BLI_filelist_free(entries, dir_len);
}

uint64_t MTLBackend::memory_pressure_generation()
{
  return g_memory_pressure_generation.load(std::memory_order_acquire);
}

void MTLBackend::init_resources()
{
  compiler_ = MEM_new<MTLShaderCompiler>(__func__);
  g_pipeline_prebuilder = MEM_new<MTLPipelinePrebuilder>(__func__, 0);

  /* Respond to macOS unified-memory pressure events (WARN / CRITICAL) by immediately purging
   * idle Metal buffer pools, BLI memory caches, and libmalloc free pages, and flagging the
   * main thread to flush TexturePool render targets on its next render step. */
  if (g_memory_pressure_source == nullptr) {
    g_memory_pressure_active.store(true, std::memory_order_release);
    g_memory_pressure_queue = dispatch_queue_create(
        "studio.hyperbond.angelo.memory_pressure", DISPATCH_QUEUE_SERIAL);
    g_memory_pressure_source = dispatch_source_create(
        DISPATCH_SOURCE_TYPE_MEMORYPRESSURE,
        0,
        DISPATCH_MEMORYPRESSURE_WARN | DISPATCH_MEMORYPRESSURE_CRITICAL,
        g_memory_pressure_queue);
    if (g_memory_pressure_source != nullptr) {
      dispatch_source_set_event_handler(g_memory_pressure_source, ^{
        if (!g_memory_pressure_active.load(std::memory_order_acquire)) {
          return;
        }
        const unsigned long flags = dispatch_source_get_data(g_memory_pressure_source);
        const bool critical = (flags & DISPATCH_MEMORYPRESSURE_CRITICAL) != 0;
        MTLBufferPool *memory_manager = MTLContext::global_memory_manager_try_acquire_ref();
        if (memory_manager != nullptr) {
          memory_manager->purge_idle_pools(critical);
          MTLContext::global_memory_manager_release_ref();
        }
        blender::memory_cache::clear();
        malloc_zone_pressure_relief(nullptr, 0);
        g_memory_pressure_generation.fetch_add(1, std::memory_order_acq_rel);
      });
      dispatch_resume(g_memory_pressure_source);
    }
  }
}

void MTLBackend::delete_resources()
{
  /* Stop and synchronize the macOS memory-pressure responder before tearing down GPU state. */
  g_memory_pressure_active.store(false, std::memory_order_release);
  if (g_memory_pressure_source != nullptr) {
    dispatch_source_cancel(g_memory_pressure_source);
    if (g_memory_pressure_queue != nullptr) {
      dispatch_sync(g_memory_pressure_queue, ^{});
    }
    dispatch_release(g_memory_pressure_source);
    g_memory_pressure_source = nullptr;
  }
  if (g_memory_pressure_queue != nullptr) {
    dispatch_release(g_memory_pressure_queue);
    g_memory_pressure_queue = nullptr;
  }

  /* The compiler first: its threads may still free shaders, which take their queued builds back from the
   * prebuilder. Once they are joined no thread but this one frees a shader: every material's was freed by
   * #GPU_pass_cache_free and the built-in ones by #GPU_shader_free_builtin_shaders, both before this (#GPU_exit,
   * on this thread, after the window manager ended its jobs), and the prebuilder's own threads free none. So no
   * shader's destructor can read the pointer between its swap to null and the prebuilder's destructor, which
   * waits for the running builds: one that did would skip #MTLPipelinePrebuilder::forget while its build ran. */
  MEM_delete(compiler_);
  MEM_delete(g_pipeline_prebuilder.exchange(nullptr));
  mtl_pso_archive_shutdown();
}

MTLPipelinePrebuilder *MTLBackend::pipeline_prebuilder()
{
  return g_pipeline_prebuilder;
}

Context *MTLBackend::context_alloc(GHOST_IWindow *ghost_window, GHOST_IContext *ghost_context)
{
  return new MTLContext(ghost_window, ghost_context);
};

Batch *MTLBackend::batch_alloc()
{
  return new MTLBatch();
};

Fence *MTLBackend::fence_alloc()
{
  return new MTLFence();
};

WorkInFlight *MTLBackend::work_in_flight_alloc(unsigned int max_in_flight)
{
  return new MTLWorkInFlight(max_in_flight);
};

FrameBuffer *MTLBackend::framebuffer_alloc(const char *name)
{
  return new MTLFrameBuffer(MTLContext::get(), name);
};

IndexBuf *MTLBackend::indexbuf_alloc()
{
  return new MTLIndexBuf();
};

PixelBuffer *MTLBackend::pixelbuf_alloc(size_t size)
{
  return new MTLPixelBuffer(size);
};

QueryPool *MTLBackend::querypool_alloc()
{
  return new MTLQueryPool();
};

Shader *MTLBackend::shader_alloc(const char *name)
{
  return new MTLShader(MTLContext::get(), name);
};

Texture *MTLBackend::texture_alloc(const char *name)
{
  return new gpu::MTLTexture(name);
}

TexturePool *MTLBackend::texturepool_alloc()
{
  /* #162556: Temporarily disabled MTLTexturePool as metal texture views
   * do not support `update_sub`, while other backends do. */
  // if (GCaps.texture_pool_workaround) {
  return new TexturePoolImpl();
  // }
  // return new MTLTexturePool();
}

UniformBuf *MTLBackend::uniformbuf_alloc(size_t size, const char *name)
{
  return new MTLUniformBuf(size, name);
};

StorageBuf *MTLBackend::storagebuf_alloc(size_t size, GPUUsageType usage, const char *name)
{
  return new MTLStorageBuf(size, usage, name);
}

VertBuf *MTLBackend::vertbuf_alloc()
{
  return new MTLVertBuf();
}

TopLevelAS *MTLBackend::tlas_alloc(const char *name)
{
  return new MTLTopLevelAS(name);
}

BottomLevelAS *MTLBackend::blas_alloc(const char *name)
{
  return new MTLBottomLevelAS(name);
}

void MTLBackend::render_begin()
{
  /* All Rendering must occur within a render boundary */
  /* Track a call-count for nested calls, used to ensure we are inside an
   * autoreleasepool from all rendering path. */
  BLI_assert(g_autoreleasepool_depth >= 0);

  if (g_autoreleasepool == nil) {
    g_autoreleasepool = [[NSAutoreleasePool alloc] init];
  }
  g_autoreleasepool_depth++;
  BLI_assert(g_autoreleasepool_depth > 0);
}

void MTLBackend::render_end()
{
  /* If call-count reaches zero, drain auto release pool.
   * Ensures temporary objects are freed within a frame's lifetime. */
  BLI_assert(g_autoreleasepool != nil);
  g_autoreleasepool_depth--;
  BLI_assert(g_autoreleasepool_depth >= 0);

  if (g_autoreleasepool_depth == 0) {
    [g_autoreleasepool drain];
    g_autoreleasepool = nil;

    /* Return the buffers freed by completed GPU work to the memory pools. Render steps do this
     * too, but not all GPU work is followed by one, for example compositing animations. */
    MTLBufferPool *memory_manager = MTLContext::global_memory_manager;
    if (memory_manager != nullptr) {
      if (memory_manager->has_completed_safe_lists()) {
        memory_manager->update_memory_pools();
      }
      memory_manager->begin_new_safe_list(true);
    }
  }
}

void MTLBackend::reclaim_memory(bool critical)
{
  MTLBufferPool *memory_manager = MTLContext::global_memory_manager_try_acquire_ref();
  if (memory_manager != nullptr) {
    memory_manager->purge_idle_pools(critical);
    MTLContext::global_memory_manager_release_ref();
  }
  /* Bump global generation so every context (main UI, DRW viewport_context, preview_context,
   * offscreen) flushes its TexturePool and shrinks oversized scratch buffers on next activate. */
  const uint64_t gen = g_memory_pressure_generation.fetch_add(1, std::memory_order_acq_rel) + 1;
  if (MTLContext *ctx = MTLContext::get()) {
    ctx->handle_memory_pressure(gen);
  }
}

bool MTLBackend::has_pending_housekeeping()
{
  if (MTLBufferPool *memory_manager = MTLContext::global_memory_manager) {
    if (memory_manager->has_completed_safe_lists()) {
      return true;
    }
  }
  if (MTLContext *ctx = MTLContext::get()) {
    const uint64_t gen = g_memory_pressure_generation.load(std::memory_order_acquire);
    if (ctx->needs_memory_pressure_reclaim(gen)) {
      return true;
    }
  }
  return false;
}

void MTLBackend::render_step(bool force_resource_release)
{
  /* NOTE(Metal): Primarily called from main thread, but below data-structures
   * and operations are thread-safe, and GPUContext rendering coordination
   * is also thread-safe. */

  /* Flush any MTLSafeFreeLists which have previously been released by any MTLContext. */
  MTLContext::get_global_memory_manager()->update_memory_pools();

  /* End existing MTLSafeFreeList and begin new list --
   * Buffers wont `free` until all associated in-flight command buffers have completed.
   * Decrement final reference count for ensuring the previous list is certainly
   * released. */
  MTLContext::get_global_memory_manager()->begin_new_safe_list(true);

  if (MTLContext *ctx = MTLContext::get()) {
    const uint64_t gen = g_memory_pressure_generation.load(std::memory_order_acquire);
    if (ctx->needs_memory_pressure_reclaim(gen)) {
      ctx->handle_memory_pressure(gen);
    }
  }

  /* Only drain the global autoreleasepool when outside nested render_begin() scopes to avoid
   * prematurely releasing autoreleased Metal objects owned by an active render scope. */
  if (force_resource_release && g_autoreleasepool && g_autoreleasepool_depth == 0) {
    [g_autoreleasepool drain];
    g_autoreleasepool = [[NSAutoreleasePool alloc] init];
  }
}

bool MTLBackend::is_inside_render_boundary()
{
  return (g_autoreleasepool != nil);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Platform
 * \{ */

void MTLBackend::platform_and_capabilities_ensure(MTLContext *ctx)
{
  std::call_once(platform_and_capabilities_initialized_, [&]() {
    platform_init(ctx);
    capabilities_init(ctx);
  });
  /* All contexts are expected to use the same device. */
  BLI_assert(GPG.device_luid.size() == sizeof(uint64_t) &&
             *reinterpret_cast<const uint64_t *>(GPG.device_luid.data()) ==
                 ctx->device.registryID);
}

/* For Metal, platform_init needs to be called after MTLContext initialization. */
void MTLBackend::platform_init(MTLContext *ctx)
{
  if (GPG.initialized) {
    return;
  }

  GPUDeviceType device = GPU_DEVICE_UNKNOWN;
  GPUOSType os = GPU_OS_MAC;
  GPUDriverType driver = GPU_DRIVER_ANY;
  GPUSupportLevel support_level = GPU_SUPPORT_LEVEL_SUPPORTED;

  BLI_assert(ctx);
  id<MTLDevice> mtl_device = ctx->device;
  BLI_assert(device);

  NSString *gpu_name = [mtl_device name];
  const char *vendor = [gpu_name UTF8String];
  const char *renderer = "Metal API";
  const char *version = "1.2";
  if (G.debug & G_DEBUG_GPU) {
    CLOG_INFO(&LOG, "METAL API - DETECTED GPU: %s", vendor);
  }

  /* macOS is the only supported platform, but check to ensure we are not building with Metal
   * enablement on another platform. */
  BLI_assert_msg(os == GPU_OS_MAC, "Platform must be macOS");

  /* Determine Vendor from name. */
  if (strstr(vendor, "ATI") || strstr(vendor, "AMD")) {
    device = GPU_DEVICE_ATI;
    driver = GPU_DRIVER_OFFICIAL;
  }
  else if (strstr(vendor, "NVIDIA")) {
    device = GPU_DEVICE_NVIDIA;
    driver = GPU_DRIVER_OFFICIAL;
  }
  else if (strstr(vendor, "Intel")) {
    device = GPU_DEVICE_INTEL;
    driver = GPU_DRIVER_OFFICIAL;
    support_level = GPU_SUPPORT_LEVEL_LIMITED;
  }
  else if (strstr(vendor, "Apple") || strstr(vendor, "APPLE")) {
    /* Apple Silicon. */
    device = GPU_DEVICE_APPLE;
    driver = GPU_DRIVER_OFFICIAL;
  }
  else if (strstr(renderer, "Apple Software Renderer")) {
    device = GPU_DEVICE_SOFTWARE;
    driver = GPU_DRIVER_SOFTWARE;
  }
  else if (strstr(renderer, "llvmpipe") || strstr(renderer, "softpipe")) {
    device = GPU_DEVICE_SOFTWARE;
    driver = GPU_DRIVER_SOFTWARE;
  }
  else {
    CLOG_WARN(&LOG,
              "Could not find a matching GPU name. Things may not behave as expected. Detected "
              "configuration: Vendor: %s, Renderer: %s",
              vendor,
              renderer);
  }

  GPUArchitectureType architecture_type = (mtl_device.hasUnifiedMemory &&
                                           device == GPU_DEVICE_APPLE) ?
                                              GPU_ARCHITECTURE_TBDR :
                                              GPU_ARCHITECTURE_IMR;

  GPG.init(device,
           os,
           driver,
           support_level,
           GPU_BACKEND_METAL,
           vendor,
           renderer,
           version,
           architecture_type);

  GPG.devices.append(
      {.identifier = "METAL", .index = 0, .vendor_id = 0, .device_id = 0, .name = renderer});

  /* UUID is not supported on Metal. */
  GPG.device_uuid.reinitialize(0);

  /* LUID is registryID on Metal, or at least this is what libraries like OIDN expects. */
  const uint64_t luid = mtl_device.registryID;
  GPG.device_luid.reinitialize(sizeof(luid));
  std::memcpy(GPG.device_luid.data(), &luid, sizeof(luid));

  /* Metal only has one device per LUID, so only the first bit will always be active.. */
  GPG.device_luid_node_mask = 1;
}

void MTLBackend::platform_exit()
{
  BLI_assert(GPG.initialized);
  GPG.clear();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Capabilities
 * \{ */
MTLCapabilities MTLBackend::capabilities = {};

static const char *mtl_extensions_get_null(int /*i*/)
{
  return nullptr;
}

bool supports_barycentric_whitelist(id<MTLDevice> device)
{
  NSString *gpu_name = [device name];
  BLI_assert([gpu_name length]);
  const char *vendor = [gpu_name UTF8String];

  /* Verify GPU support. */
  bool supported_gpu = [device supportsFamily:MTLGPUFamilyMac2];
  bool should_support_barycentrics = false;

  /* Known good configs. */
  if (strstr(vendor, "AMD") || strstr(vendor, "Apple") || strstr(vendor, "APPLE")) {
    should_support_barycentrics = true;
  }

  /* Explicit support for Intel-based platforms. */
  if ((strstr(vendor, "Intel") || strstr(vendor, "INTEL"))) {
    should_support_barycentrics = true;
  }
  return supported_gpu && should_support_barycentrics;
}

bool is_apple_sillicon(id<MTLDevice> device)
{
  NSString *gpu_name = [device name];
  BLI_assert([gpu_name length]);

  const char *vendor = [gpu_name UTF8String];

  /* Known good configs. */
  return (strstr(vendor, "Apple") || strstr(vendor, "APPLE"));
}

static int get_num_performance_cpu_cores(id<MTLDevice> device)
{
  const int SYSCTL_BUF_LENGTH = 16;
  int num_performance_cores = -1;
  unsigned char sysctl_buffer[SYSCTL_BUF_LENGTH];
  size_t sysctl_buffer_length = SYSCTL_BUF_LENGTH;

  if (is_apple_sillicon(device)) {
    /* On Apple Silicon query the number of performance cores */
    if (sysctlbyname(
            "hw.perflevel0.logicalcpu", &sysctl_buffer, &sysctl_buffer_length, nullptr, 0) == 0)
    {
      num_performance_cores = sysctl_buffer[0];
    }
  }
  else {
    /* On Intel just return the logical core count */
    if (sysctlbyname("hw.logicalcpu", &sysctl_buffer, &sysctl_buffer_length, nullptr, 0) == 0) {
      num_performance_cores = sysctl_buffer[0];
    }
  }
  BLI_assert(num_performance_cores != -1);
  return num_performance_cores;
}

static int get_num_efficiency_cpu_cores(id<MTLDevice> device)
{
  if (is_apple_sillicon(device)) {
    /* On Apple Silicon query the number of efficiency cores */
    const int SYSCTL_BUF_LENGTH = 16;
    int num_efficiency_cores = -1;
    unsigned char sysctl_buffer[SYSCTL_BUF_LENGTH];
    size_t sysctl_buffer_length = SYSCTL_BUF_LENGTH;
    if (sysctlbyname(
            "hw.perflevel1.logicalcpu", &sysctl_buffer, &sysctl_buffer_length, nullptr, 0) == 0)
    {
      num_efficiency_cores = sysctl_buffer[0];
    }

    BLI_assert(num_efficiency_cores != -1);
    return num_efficiency_cores;
  }
  return 0;
}

bool MTLBackend::metal_is_supported()
{
  /* Device compatibility information using Metal Feature-set tables.
   * See: https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf */
  id<MTLDevice> device = MTLCreateSystemDefaultDevice();

  /* #163272: MTLCreateSystemDefaultDevice() may return nil in sandboxed or non-GUI contexts. */
  if (device == nil) {
    CLOG_WARN(&LOG, "Could not initialize Metal: no default Metal device available.");
    return false;
  }

  /* Debug: Enable low power GPU with Environment Var: METAL_FORCE_INTEL. */
  static const char *forceIntelStr = getenv("METAL_FORCE_INTEL");
  bool forceIntel = forceIntelStr ? (atoi(forceIntelStr) != 0) : false;

  if (forceIntel) {
    NSArray<id<MTLDevice>> *allDevices = MTLCopyAllDevices();
    for (id<MTLDevice> _device in allDevices) {
      if (_device.lowPower) {
        device = _device;
      }
    }
  }

  /* Metal Viewport requires argument buffer tier-2 support and Barycentric Coordinates.
   * These are available on most hardware configurations supporting Metal 2.2. */
  bool supports_argument_buffers_tier2 = ([device argumentBuffersSupport] ==
                                          MTLArgumentBuffersTier2);
  bool supports_barycentrics = [device supportsShaderBarycentricCoordinates] ||
                               supports_barycentric_whitelist(device);
  bool supported_metal_version = [device supportsFamily:MTLGPUFamilyMac2];

  bool result = supports_argument_buffers_tier2 && supports_barycentrics &&
                supported_metal_version;

  if (!supports_argument_buffers_tier2) {
    CLOG_DEBUG(&LOG, "Device does not support argument buffers tier 2");
  }
  if (!supports_barycentrics) {
    CLOG_DEBUG(&LOG, "Device does not support barycentrics coordinates");
  }
  if (!supported_metal_version) {
    CLOG_DEBUG(&LOG, "Device does not support metal 2.2 or higher");
  }

  if (G.debug & G_DEBUG_GPU && result) {
    CLOG_INFO(&LOG,
              "Device with name %s supports metal minimum requirements",
              [[device name] UTF8String]);
  }

  return result;
}

void MTLBackend::capabilities_init(MTLContext *ctx)
{
  BLI_assert(ctx);
  id<MTLDevice> device = ctx->device;
  BLI_assert(device);

  /* Initialize Capabilities. */
  MTLBackend::capabilities.supports_argument_buffers_tier2 = ([device argumentBuffersSupport] ==
                                                              MTLArgumentBuffersTier2);
  MTLBackend::capabilities.supports_family_mac1 = [device supportsFamily:MTLGPUFamilyMac1];
  MTLBackend::capabilities.supports_family_mac2 = [device supportsFamily:MTLGPUFamilyMac2];
  MTLBackend::capabilities.supports_family_mac_catalyst1 = [device
      supportsFamily:MTLGPUFamilyMacCatalyst1];
  MTLBackend::capabilities.supports_family_mac_catalyst2 = [device
      supportsFamily:MTLGPUFamilyMacCatalyst2];
  /* NOTE(Metal): Texture gather is supported on AMD, but results are non consistent
   * with Apple Silicon GPUs. Disabling for now to avoid erroneous rendering. */
  MTLBackend::capabilities.supports_texture_gather = [device hasUnifiedMemory];

  /* GPU Type. */
  const char *gpu_name = [device.name UTF8String];
  if (strstr(gpu_name, "M1")) {
    MTLBackend::capabilities.gpu = APPLE_GPU_M1;
  }
  else if (strstr(gpu_name, "M2")) {
    MTLBackend::capabilities.gpu = APPLE_GPU_M2;
  }
  else if (strstr(gpu_name, "M3")) {
    MTLBackend::capabilities.gpu = APPLE_GPU_M3;
  }
  else {
    MTLBackend::capabilities.gpu = APPLE_GPU_UNKNOWN;
  }

  /* Texture atomics supported in Metal 3.1. */
  MTLBackend::capabilities.supports_texture_atomics = false;
#if defined(MAC_OS_VERSION_14_0)
  if (@available(macOS 14.0, *)) {
    MTLBackend::capabilities.supports_texture_atomics = true;
  }
#endif

  /* Ray queries require macOS 13. */
  MTLBackend::capabilities.supports_ray_tracing = [device supportsRaytracing];
  GCaps.ray_query_support = MTLBackend::capabilities.supports_ray_tracing;

  /* Vertex pipeline stores and atomics support. */
  GCaps.vertex_pipeline_stores_and_atomics_support = true;

  /** Identify support for tile inputs. */
  const bool is_tile_based_arch = (GPU_platform_architecture() == GPU_ARCHITECTURE_TBDR);
  if (is_tile_based_arch) {
    MTLBackend::capabilities.supports_native_tile_inputs = true;
  }
  else {
    /* NOTE: If emulating tile input reads, we must ensure we also expose position data. */
    MTLBackend::capabilities.supports_native_tile_inputs = false;
  }

  /* CPU Info */
  MTLBackend::capabilities.num_performance_cores = get_num_performance_cpu_cores(ctx->device);
  MTLBackend::capabilities.num_efficiency_cores = get_num_efficiency_cpu_cores(ctx->device);

  /* Common Global Capabilities. */
  GCaps.max_texture_size = ([device supportsFamily:MTLGPUFamilyApple3] ||
                            MTLBackend::capabilities.supports_family_mac1) ?
                               16384 :
                               8192;
  GCaps.max_texture_3d_size = 2048;
  GCaps.max_buffer_texture_size = UINT_MAX;
  GCaps.max_texture_layers = 2048;
  GCaps.max_textures = (MTLBackend::capabilities.supports_family_mac1) ?
                           128 :
                           (([device supportsFamily:MTLGPUFamilyApple4]) ? 96 : 31);
  /* Hardcoded limit due to ShaderInterface::enabled_tex_mask_. */
  GCaps.max_textures = std::min(GCaps.max_textures, 64);

  GCaps.max_images = GCaps.max_textures;

  /* Conservative uniform data limit is 4KB per-stage -- This is the limit of setBytes.
   * MTLBuffer path is also supported but not as efficient. */
  GCaps.max_uniforms_vert = 1024;
  GCaps.max_uniforms_frag = 1024;

  GCaps.max_batch_indices = 1 << 31;
  GCaps.max_batch_vertices = 1 << 31;
  GCaps.max_vertex_attribs = 31;
  GCaps.max_varying_floats = 60;

  /* Feature support */
  GCaps.mem_stats_support = false;
  GCaps.hdr_viewport_support = true;
  GCaps.multi_viewport_support = true;

  GCaps.geometry_shader_support = false;

  /* Apple GPUs can write to an sRGB texture as a storage image directly, with the hardware doing
   * the sRGB conversion. Use this for sRGB mipmap generation instead of a temporary non-sRGB
   * texture. */
  GCaps.srgb_write_direct_support = true;

  /* Compile shaders on performance cores but leave one free so UI is still responsive.
   * Also respect command line option to reduce number of threads. */
  GCaps.max_parallel_compilations = std::min(BLI_system_thread_count(),
                                             MTLBackend::capabilities.num_performance_cores - 1);

  /* Maximum buffer bindings: 31. Consider required slot for uniforms/UBOs/Vertex attributes.
   * Can use argument buffers if a higher limit is required. */
  GCaps.max_shader_storage_buffer_bindings = 14;
  GCaps.max_compute_shader_storage_blocks = 14;
  GCaps.max_storage_buffer_size = size_t(ctx->device.maxBufferLength);
  GCaps.max_uniform_buffer_size = size_t(ctx->device.maxBufferLength);
  GCaps.storage_buffer_alignment = 256; /* TODO(fclem): But also unused. */

  GCaps.max_work_group_count[0] = 65535;
  GCaps.max_work_group_count[1] = 65535;
  GCaps.max_work_group_count[2] = 65535;
  /* In Metal, total_thread_count is 512 or 1024, such that
   * threadgroup `width*height*depth <= total_thread_count` */
  uint max_threads_per_threadgroup_per_dim = ([device supportsFamily:MTLGPUFamilyApple4] ||
                                              MTLBackend::capabilities.supports_family_mac1) ?
                                                 1024 :
                                                 512;
  GCaps.max_work_group_size[0] = max_threads_per_threadgroup_per_dim;
  GCaps.max_work_group_size[1] = max_threads_per_threadgroup_per_dim;
  GCaps.max_work_group_size[2] = max_threads_per_threadgroup_per_dim;

  GCaps.stencil_export_support = true;

  /* OPENGL Related workarounds -- none needed for Metal. */
  GCaps.extensions_len = 0;
  GCaps.extension_get = mtl_extensions_get_null;
  GCaps.depth_blitting_workaround = false;
  GCaps.use_main_context_workaround = false;

  /* Metal related workarounds. */
  /* Minimum per-vertex stride is 4 bytes in Metal.
   * A bound vertex buffer must contribute at least 4 bytes per vertex. */
  GCaps.minimum_per_vertex_stride = 4;

  /* Force workarounds when starting blender with `--debug-gpu-force-workarounds`.
   *
   * Not all workarounds are listed here as some capabilities are currently assumed to be present
   * on all devices. */
  if (G.debug & G_DEBUG_GPU_FORCE_WORKAROUNDS) {
    /* Texture gather is supported on AMD, but results are non consistent with Apple Silicon GPUs
     * and can be disabled. */
    MTLBackend::capabilities.supports_texture_gather = false;
    MTLBackend::capabilities.supports_texture_atomics = false;
    MTLBackend::capabilities.supports_native_tile_inputs = false;
    GCaps.texture_pool_workaround = true;
  }

  if (G.debug & G_DEBUG_GPU_NO_TEXTURE_POOL) {
    GCaps.texture_pool_workaround = true;
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Compute dispatch.
 * \{ */

void MTLBackend::compute_dispatch(int groups_x_len, int groups_y_len, int groups_z_len)
{
  /* Fetch Context.
   * With Metal, workload submission and resource management occurs within the context.
   * Call compute dispatch on valid context. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx != nullptr);
  if (ctx) {
    ctx->compute_dispatch(groups_x_len, groups_y_len, groups_z_len);
  }
}

void MTLBackend::compute_dispatch_indirect(StorageBuf *indirect_buf)
{
  /* Fetch Context.
   * With Metal, workload submission and resource management occurs within the context.
   * Call compute dispatch on valid context. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx != nullptr);
  if (ctx) {
    ctx->compute_dispatch_indirect(indirect_buf);
  }
}

/** \} */

}  // namespace blender::gpu
