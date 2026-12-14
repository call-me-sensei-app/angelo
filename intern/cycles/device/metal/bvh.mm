/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_METAL

#  include <algorithm>
#  include <atomic>
#  include <chrono>
#  include <condition_variable>
#  include <thread>
#  include <vector>

#  include "scene/hair.h"
#  include "scene/mesh.h"
#  include "scene/object.h"
#  include "scene/pointcloud.h"

#  include "util/progress.h"

#  include "device/device.h"
#  include "device/metal/bvh.h"
#  include "device/metal/util.h"

CCL_NAMESPACE_BEGIN

#  define BVH_status(...) \
    { \
      string str = string_printf(__VA_ARGS__); \
      progress.set_substatus(str); \
      metal_printf("%s", str.c_str()); \
    }

// #  define BVH_THROTTLE_DIAGNOSTICS
#  ifdef BVH_THROTTLE_DIAGNOSTICS
#    define bvh_throttle_printf(...) printf("BVHMetalBuildThrottler::" __VA_ARGS__)
#  else
#    define bvh_throttle_printf(...)
#  endif

/* This flag didn't exist until Xcode 26.0, so we ensure that it is defined for
 * forward-compatibility.
 */
#  ifndef MAC_OS_VERSION_26_0
#    define MTLAccelerationStructureUsagePreferFastIntersection \
      MTLAccelerationStructureUsage(1 << 4)
#  endif

static void flush_pending_blas_builds();

/* Limit the number of concurrent BVH builds so that we don't approach unsafe GPU working set
 * sizes. */
struct BVHMetalBuildThrottler {
  thread_mutex mutex;
  std::condition_variable cond_var;
  size_t wired_memory = 0;
  size_t safe_wired_limit = 0;
  int requests_in_flight = 0;
  std::atomic<int> waiting_count{0};

  BVHMetalBuildThrottler()
  {
    /* The default device will always be the one that supports MetalRT if the machine supports it.
     */
    id<MTLDevice> mtlDevice = MTLCreateSystemDefaultDevice();

    /* Set a conservative limit, but which will still only throttle in extreme cases. */
    safe_wired_limit = [mtlDevice recommendedMaxWorkingSetSize] / 4;
    [mtlDevice release];
    bvh_throttle_printf("safe_wired_limit = %zu\n", safe_wired_limit);
  }

  bool has_waiters() const
  {
    return waiting_count.load(std::memory_order_acquire) > 0;
  }

  /* Block until we're safely able to wire the requested resources. Returns false, wiring nothing, when
   * the session is cancelled while it waits: on a starved GPU earlier builds may not free their memory
   * for hours, and a render must still be stoppable. */
  bool acquire(const size_t bytes_to_be_wired, Progress &progress)
  {
    bool throttled = false;
    struct WaiterGuard {
      std::atomic<int> &counter;
      bool active = false;
      explicit WaiterGuard(std::atomic<int> &c) : counter(c) {}
      void activate()
      {
        if (!active) {
          active = true;
          counter.fetch_add(1, std::memory_order_release);
        }
      }
      ~WaiterGuard()
      {
        if (active) {
          counter.fetch_sub(1, std::memory_order_release);
        }
      }
    } waiter_guard(waiting_count);

    thread_scoped_lock lock(mutex);
    while (true) {
      /* Always allow a BVH build to proceed if no other is in flight, otherwise
       * only proceed if we're within safe limits. */
      if (wired_memory == 0 || wired_memory + bytes_to_be_wired <= safe_wired_limit) {
        wired_memory += bytes_to_be_wired;
        requests_in_flight += 1;
        bvh_throttle_printf("acquire -- success (requests_in_flight = %d, wired_memory = %zu)\n",
                            requests_in_flight,
                            wired_memory);
        return true;
      }

      if (!throttled) {
        bvh_throttle_printf(
            "acquire -- throttling (requests_in_flight = %d, wired_memory = %zu, "
            "bytes_to_be_wired = %zu)\n",
            requests_in_flight,
            wired_memory,
            bytes_to_be_wired);
        throttled = true;
        waiter_guard.activate();
      }

      /* Flush any uncommitted pending BLAS batches outside the throttler lock on every throttled
       * iteration so pending batches can never pin wired_memory > 0 and deadlock a waiter. */
      lock.unlock();
      flush_pending_blas_builds();
      if (progress.get_cancel()) {
        return false;
      }
      lock.lock();

      if (wired_memory == 0 || wired_memory + bytes_to_be_wired <= safe_wired_limit) {
        continue;
      }

      cond_var.wait_for(lock, std::chrono::milliseconds(10), [&]() {
        return wired_memory == 0 || wired_memory + bytes_to_be_wired <= safe_wired_limit;
      });
      lock.unlock();
      const bool cancelled = progress.get_cancel();
      lock.lock();
      if (cancelled) {
        return false;
      }
    }
  }

  bool would_throttle(const size_t bytes_to_be_wired)
  {
    thread_scoped_lock lock(mutex);
    return wired_memory != 0 && wired_memory + bytes_to_be_wired > safe_wired_limit;
  }

  /* Notify of resources that have stopped being wired. */
  void release(const size_t bytes_just_unwired, const int count = 1)
  {
    {
      thread_scoped_lock lock(mutex);
      wired_memory -= bytes_just_unwired;
      requests_in_flight -= count;
      bvh_throttle_printf("release (requests_in_flight = %d, wired_memory = %zu)\n",
                          requests_in_flight,
                          wired_memory);
    }
    cond_var.notify_all();
  }

  /* Wait for all outstanding work to finish. Returns false when the session is cancelled first: the
   * builds still in flight finish on their own and write only through their BVH's build owner. */
  bool wait_for_all(Progress &progress)
  {
    thread_scoped_lock lock(mutex);
    while (wired_memory != 0) {
      lock.unlock();
      flush_pending_blas_builds();
      if (progress.get_cancel()) {
        return false;
      }
      lock.lock();
      if (wired_memory == 0) {
        return true;
      }

      cond_var.wait_for(
          lock, std::chrono::milliseconds(10), [&]() { return wired_memory == 0; });
      if (wired_memory == 0) {
        return true;
      }
      lock.unlock();
      const bool cancelled = progress.get_cancel();
      lock.lock();
      if (cancelled) {
        return false;
      }
    }
    return true;
  }
} g_bvh_build_throttler;

/* macOS 15.2 and 15.3 has a bug in the dynamic BVH refitting which leads to missing geometry
 * during render. The issue is fixed in the macOS 15.4, until then disable refitting even for
 * the viewport.
 * Note that dynamic BVH is still used on the scene level to speed up updates of instances and
 * such. #132782. */
static bool support_refit_blas()
{
  if (@available(macos 15.4, *)) {
    return true;
  }
  if (@available(macos 15.2, *)) {
    return false;
  }
  return true;
}

BVHMetal::BVHMetal(const BVHParams &params_,
                   const vector<Geometry *> &geometry_,
                   const vector<Object *> &objects_,
                   Device *device)
    : BVH(params_, geometry_, objects_), device(device), build_owner(std::make_shared<BuildOwner>())
{
  build_owner->bvh = this;
}

BVHMetal::~BVHMetal()
{
  {
    /* A build still on the GPU (its wait was cancelled) finds no BVH and releases its result. */
    thread_scoped_lock lock(build_owner->mutex);
    build_owner->bvh = nullptr;
  }
  flush_pending_blas_builds();
  release_tlas_cache();
  set_accel_struct(nil);
  if (null_BLAS) {
    [null_BLAS release];
  }
}

void BVHMetal::release_tlas_cache()
{
  if (tlas_instance_buf_) {
    [tlas_instance_buf_ release];
    tlas_instance_buf_ = nil;
  }
  if (tlas_scratch_buf_) {
    [tlas_scratch_buf_ release];
    tlas_scratch_buf_ = nil;
  }
  if (tlas_all_blas_) {
    [tlas_all_blas_ release];
    tlas_all_blas_ = nil;
  }
  for (int i = 0; i < 2; i++) {
    if (tlas_ring_[i]) {
      [tlas_ring_[i] release];
      tlas_ring_[i] = nil;
    }
  }
  tlas_ring_index_ = 0;
  tlas_ring_size_[0] = 0;
  tlas_ring_size_[1] = 0;
  tlas_meta_.clear();
  last_tlas_refit_same_blases = false;
}

/* A completed build's result, from its command buffer's completion handler: into the BVH when it still
 * exists, else released. */
API_AVAILABLE(macos(11.0))
static void set_built_accel_struct(const std::shared_ptr<BVHMetal::BuildOwner> &owner,
                                   id<MTLAccelerationStructure> accel)
{
  thread_scoped_lock lock(owner->mutex);
  if (owner->bvh) {
    owner->bvh->set_accel_struct(accel);
  }
  else if (accel) {
    [accel release];
  }
}

/* Record an actual BLAS build/refit failure on its owner and clear any stale structure so TLAS
 * construction propagates the error instead of silently omitting geometry or keeping stale data. */
API_AVAILABLE(macos(11.0))
static void record_build_failure(const std::shared_ptr<BVHMetal::BuildOwner> &owner,
                                 const string &error_msg)
{
  if (!owner) {
    return;
  }
  thread_scoped_lock lock(owner->mutex);
  owner->failed = true;
  if (owner->error_msg.empty()) {
    owner->error_msg = error_msg;
  }
  if (owner->bvh) {
    owner->bvh->set_accel_struct(nil);
  }
}

/* Move-only owner for a queued BLAS build's Metal resources and throttler credit. Guarantees
 * exactly-once release across cancellation, submission errors, exceptions, and completion. */
struct API_AVAILABLE(macos(11.0)) PendingBLASBuild {
  MTLAccelerationStructureDescriptor *accel_desc = nil;
  id<MTLAccelerationStructure> accel_uncompressed = nil;
  id<MTLAccelerationStructure> accel_refit_src = nil;
  id<MTLBuffer> scratch_buf = nil;
  std::vector<id<MTLBuffer>> temp_buffers;
  std::shared_ptr<BVHMetal::BuildOwner> owner;
  size_t wired_size = 0;
  bool credit_acquired = false;
  bool use_fast_trace_bvh = false;
  bool refit = false;
  const char *kind = "BLAS";

  PendingBLASBuild() = default;
  PendingBLASBuild(const PendingBLASBuild &) = delete;
  PendingBLASBuild &operator=(const PendingBLASBuild &) = delete;

  PendingBLASBuild(PendingBLASBuild &&other) noexcept
      : accel_desc(other.accel_desc),
        accel_uncompressed(other.accel_uncompressed),
        accel_refit_src(other.accel_refit_src),
        scratch_buf(other.scratch_buf),
        temp_buffers(std::move(other.temp_buffers)),
        owner(std::move(other.owner)),
        wired_size(other.wired_size),
        credit_acquired(other.credit_acquired),
        use_fast_trace_bvh(other.use_fast_trace_bvh),
        refit(other.refit),
        kind(other.kind)
  {
    other.accel_desc = nil;
    other.accel_uncompressed = nil;
    other.accel_refit_src = nil;
    other.scratch_buf = nil;
    other.temp_buffers.clear();
    other.wired_size = 0;
    other.credit_acquired = false;
  }

  PendingBLASBuild &operator=(PendingBLASBuild &&other) noexcept
  {
    if (this != &other) {
      release_all();
      accel_desc = other.accel_desc;
      accel_uncompressed = other.accel_uncompressed;
      accel_refit_src = other.accel_refit_src;
      scratch_buf = other.scratch_buf;
      temp_buffers = std::move(other.temp_buffers);
      owner = std::move(other.owner);
      wired_size = other.wired_size;
      credit_acquired = other.credit_acquired;
      use_fast_trace_bvh = other.use_fast_trace_bvh;
      refit = other.refit;
      kind = other.kind;

      other.accel_desc = nil;
      other.accel_uncompressed = nil;
      other.accel_refit_src = nil;
      other.scratch_buf = nil;
      other.temp_buffers.clear();
      other.wired_size = 0;
      other.credit_acquired = false;
    }
    return *this;
  }

  ~PendingBLASBuild()
  {
    release_all();
  }

  void release_temp_resources()
  {
    if (scratch_buf) {
      [scratch_buf release];
      scratch_buf = nil;
    }
    for (id<MTLBuffer> buf : temp_buffers) {
      if (buf) {
        [buf release];
      }
    }
    temp_buffers.clear();
    if (accel_desc) {
      [accel_desc release];
      accel_desc = nil;
    }
    if (accel_refit_src) {
      [accel_refit_src release];
      accel_refit_src = nil;
    }
  }

  void release_credit()
  {
    if (credit_acquired) {
      credit_acquired = false;
      g_bvh_build_throttler.release(wired_size, 1);
    }
  }

  void release_all()
  {
    release_temp_resources();
    if (accel_uncompressed) {
      [accel_uncompressed release];
      accel_uncompressed = nil;
    }
    release_credit();
  }
};

/* Move-only owning container for a detached batch of BLAS builds, retaining its Metal device and
 * command queue from first insertion through GPU completion. */
struct API_AVAILABLE(macos(11.0)) OwnedBLASBatch {
  id<MTLDevice> device = nil;
  id<MTLCommandQueue> queue = nil;
  std::vector<PendingBLASBuild> items;

  OwnedBLASBatch() = default;
  OwnedBLASBatch(const OwnedBLASBatch &) = delete;
  OwnedBLASBatch &operator=(const OwnedBLASBatch &) = delete;

  OwnedBLASBatch(OwnedBLASBatch &&other) noexcept
      : device(other.device), queue(other.queue), items(std::move(other.items))
  {
    other.device = nil;
    other.queue = nil;
  }

  OwnedBLASBatch &operator=(OwnedBLASBatch &&other) noexcept
  {
    if (this != &other) {
      reset();
      device = other.device;
      queue = other.queue;
      items = std::move(other.items);
      other.device = nil;
      other.queue = nil;
    }
    return *this;
  }

  ~OwnedBLASBatch()
  {
    reset();
  }

  void reset()
  {
    items.clear();
    if (queue) {
      [queue release];
      queue = nil;
    }
    if (device) {
      [device release];
      device = nil;
    }
  }

  bool empty() const
  {
    return items.empty();
  }
};

/* Batch per-geometry BLAS builds and compactions into shared command buffers and a single shared
 * compaction-size buffer per batch, avoiding thousands of command buffers, 8-byte size buffers,
 * and GCD dispatches on multi-object scenes. */
struct API_AVAILABLE(macos(11.0)) BVHMetalBLASBatcher {
  static constexpr size_t kMaxBatchCount = 32;
  static constexpr size_t kMaxBatchWiredBytes = 64ull * 1024 * 1024;

  thread_mutex mutex;
  id<MTLDevice> pending_device = nil;
  id<MTLCommandQueue> pending_queue = nil;
  std::vector<PendingBLASBuild> pending_items;
  size_t pending_wired_bytes = 0;
  std::atomic<size_t> pending_count{0};

  ~BVHMetalBLASBatcher()
  {
    pending_items.clear();
    if (pending_queue) {
      [pending_queue release];
      pending_queue = nil;
    }
    if (pending_device) {
      [pending_device release];
      pending_device = nil;
    }
  }

  bool has_pending() const
  {
    return pending_count.load(std::memory_order_acquire) != 0;
  }

  bool enqueue(id<MTLDevice> mtl_device,
               id<MTLCommandQueue> queue,
               PendingBLASBuild &&item,
               Progress &progress)
  {
    /* Acquire throttle budget strictly before any command buffer is created. acquire() flushes
     * pending batches on every throttled iteration so uncommitted work can never deadlock it. */
    if (!g_bvh_build_throttler.acquire(item.wired_size, progress)) {
      item.release_all();
      if (has_pending()) {
        flush_all();
      }
      return false;
    }
    item.credit_acquired = true;

    const size_t batch_wired_limit = std::min<size_t>(
        kMaxBatchWiredBytes, std::max<size_t>(1, g_bvh_build_throttler.safe_wired_limit / 4));

    OwnedBLASBatch incompatible_batch;
    OwnedBLASBatch full_batch;
    {
      /* Atomically check queue/device compatibility, detach any incompatible batch, retain
       * device/queue on first insertion, append the item, and detach if threshold/waiters hit. */
      thread_scoped_lock lock(mutex);
      if (!pending_items.empty() && (pending_device != mtl_device || pending_queue != queue)) {
        incompatible_batch.device = pending_device;
        incompatible_batch.queue = pending_queue;
        incompatible_batch.items = std::move(pending_items);
        pending_device = nil;
        pending_queue = nil;
        pending_items.clear();
        pending_wired_bytes = 0;
        pending_count.store(0, std::memory_order_release);
      }

      const bool was_empty = pending_items.empty();
      if (was_empty) {
        pending_device = [mtl_device retain];
        pending_queue = [queue retain];
      }

      const size_t item_wired = item.wired_size;
      try {
        pending_items.push_back(std::move(item));
      }
      catch (...) {
        if (was_empty) {
          [pending_queue release];
          [pending_device release];
          pending_queue = nil;
          pending_device = nil;
        }
        throw;
      }

      pending_wired_bytes += item_wired;
      pending_count.store(pending_items.size(), std::memory_order_release);

      if (pending_items.size() >= kMaxBatchCount || pending_wired_bytes >= batch_wired_limit ||
          g_bvh_build_throttler.has_waiters())
      {
        full_batch.device = pending_device;
        full_batch.queue = pending_queue;
        full_batch.items = std::move(pending_items);
        pending_device = nil;
        pending_queue = nil;
        pending_items.clear();
        pending_wired_bytes = 0;
        pending_count.store(0, std::memory_order_release);
      }
    }

    if (!incompatible_batch.empty()) {
      commit_batch(std::move(incompatible_batch));
    }
    if (!full_batch.empty()) {
      commit_batch(std::move(full_batch));
    }
    return true;
  }

  void flush_all()
  {
    OwnedBLASBatch batch_to_commit;
    {
      thread_scoped_lock lock(mutex);
      if (pending_items.empty()) {
        return;
      }
      batch_to_commit.device = pending_device;
      batch_to_commit.queue = pending_queue;
      batch_to_commit.items = std::move(pending_items);
      pending_device = nil;
      pending_queue = nil;
      pending_items.clear();
      pending_wired_bytes = 0;
      pending_count.store(0, std::memory_order_release);
    }
    commit_batch(std::move(batch_to_commit));
  }

 private:
  struct CompactEntry {
    std::shared_ptr<BVHMetal::BuildOwner> owner;
    id<MTLAccelerationStructure> uncompressed = nil;
    id<MTLAccelerationStructure> compacted = nil;
    uint64_t compressed_size = 0;
    size_t wired_size = 0;
    bool credit_acquired = false;
    const char *kind = "BLAS";

    CompactEntry() = default;
    CompactEntry(const CompactEntry &) = delete;
    CompactEntry &operator=(const CompactEntry &) = delete;

    CompactEntry(CompactEntry &&other) noexcept
        : owner(std::move(other.owner)),
          uncompressed(other.uncompressed),
          compacted(other.compacted),
          compressed_size(other.compressed_size),
          wired_size(other.wired_size),
          credit_acquired(other.credit_acquired),
          kind(other.kind)
    {
      other.uncompressed = nil;
      other.compacted = nil;
      other.wired_size = 0;
      other.credit_acquired = false;
    }

    CompactEntry &operator=(CompactEntry &&other) noexcept
    {
      if (this != &other) {
        release_all();
        owner = std::move(other.owner);
        uncompressed = other.uncompressed;
        compacted = other.compacted;
        compressed_size = other.compressed_size;
        wired_size = other.wired_size;
        credit_acquired = other.credit_acquired;
        kind = other.kind;

        other.uncompressed = nil;
        other.compacted = nil;
        other.wired_size = 0;
        other.credit_acquired = false;
      }
      return *this;
    }

    ~CompactEntry()
    {
      release_all();
    }

    void release_credit()
    {
      if (credit_acquired) {
        credit_acquired = false;
        g_bvh_build_throttler.release(wired_size, 1);
      }
    }

    void release_all()
    {
      if (compacted) {
        [compacted release];
        compacted = nil;
      }
      if (uncompressed) {
        [uncompressed release];
        uncompressed = nil;
      }
      release_credit();
    }
  };

  static void commit_batch(OwnedBLASBatch &&batch)
  {
    @autoreleasepool {
      if (batch.empty()) {
        return;
      }

      auto owned_batch = std::make_shared<OwnedBLASBatch>(std::move(batch));
      size_t num_compact = 0;
      for (const PendingBLASBuild &item : owned_batch->items) {
        if (item.use_fast_trace_bvh) {
          num_compact++;
        }
      }

      id<MTLBuffer> sizeBuf = (num_compact > 0) ?
                                  [owned_batch->device
                                      newBufferWithLength:num_compact * sizeof(uint64_t)
                                                  options:MTLResourceStorageModeShared] :
                                  nil;
      const bool can_compact = (num_compact > 0 && sizeBuf != nil);
      if (num_compact > 0 && !can_compact) {
        metal_printf(
            "Failed to allocate BLAS compaction size buffer (%zu items) - building uncompressed",
            num_compact);
      }

      id<MTLCommandBuffer> accelCommands = [owned_batch->queue commandBuffer];
      id<MTLAccelerationStructureCommandEncoder> accelEnc =
          accelCommands ? [accelCommands accelerationStructureCommandEncoder] : nil;
      if (!accelCommands || !accelEnc) {
        const string err = "Failed to create Metal command buffer/encoder for BLAS build";
        metal_printf("%s (%zu items)", err.c_str(), owned_batch->items.size());
        for (PendingBLASBuild &item : owned_batch->items) {
          record_build_failure(item.owner, err);
        }
        if (sizeBuf) {
          [sizeBuf release];
        }
        /* owned_batch destructor releases all resources, credits, queue, and device once. */
        return;
      }

      size_t compact_slot = 0;
      for (const PendingBLASBuild &item : owned_batch->items) {
        if (item.refit) {
          [accelEnc refitAccelerationStructure:item.accel_refit_src
                                    descriptor:item.accel_desc
                                   destination:item.accel_uncompressed
                                 scratchBuffer:item.scratch_buf
                           scratchBufferOffset:0];
        }
        else {
          [accelEnc buildAccelerationStructure:item.accel_uncompressed
                                    descriptor:item.accel_desc
                                 scratchBuffer:item.scratch_buf
                           scratchBufferOffset:0];
        }
        if (can_compact && item.use_fast_trace_bvh) {
          [accelEnc writeCompactedAccelerationStructureSize:item.accel_uncompressed
                                                   toBuffer:sizeBuf
                                                     offset:compact_slot * sizeof(uint64_t)
                                               sizeDataType:MTLDataTypeULong];
          compact_slot++;
        }
      }
      [accelEnc endEncoding];

      [accelCommands addCompletedHandler:^(id<MTLCommandBuffer> command_buffer) {
        @autoreleasepool {
          size_t total_wired = 0;
          int total_count = 0;
          for (PendingBLASBuild &item : owned_batch->items) {
            item.release_temp_resources();
          }

          const bool build_ok = (command_buffer.status == MTLCommandBufferStatusCompleted &&
                                 command_buffer.error == nil);
          if (!build_ok) {
            const char *err_desc = command_buffer.error ?
                                       [[command_buffer.error localizedDescription] UTF8String] :
                                       nullptr;
            const string err = string_printf(
                "Metal batched BLAS build (%zu items) failed (status=%ld%s%s)",
                owned_batch->items.size(),
                (long)command_buffer.status,
                err_desc ? ": " : "",
                err_desc ? err_desc : "");
            metal_printf("%s", err.c_str());
            for (PendingBLASBuild &item : owned_batch->items) {
              record_build_failure(item.owner, err);
              if (item.accel_uncompressed) {
                [item.accel_uncompressed release];
                item.accel_uncompressed = nil;
              }
              if (item.credit_acquired) {
                item.credit_acquired = false;
                total_wired += item.wired_size;
                total_count++;
              }
            }
            if (sizeBuf) {
              [sizeBuf release];
            }
            owned_batch->items.clear();
            if (total_count > 0) {
              g_bvh_build_throttler.release(total_wired, total_count);
            }
            return;
          }

          const uint64_t *sizes = (can_compact && sizeBuf) ? (const uint64_t *)sizeBuf.contents :
                                                             nullptr;
          size_t slot = 0;
          size_t immediate_wired = 0;
          int immediate_count = 0;
          auto compact_list = std::make_shared<std::vector<CompactEntry>>();

          for (PendingBLASBuild &item : owned_batch->items) {
            if (can_compact && item.use_fast_trace_bvh && sizes != nullptr) {
              const uint64_t compressed_size = sizes[slot++];
              if (compressed_size == 0) {
                /* Optional compaction reported zero size: publish the valid uncompressed BLAS. */
                metal_printf(
                    "%s BLAS compaction reported zero size - using uncompressed BLAS", item.kind);
                set_built_accel_struct(item.owner, item.accel_uncompressed);
                item.accel_uncompressed = nil;
                if (item.credit_acquired) {
                  item.credit_acquired = false;
                  immediate_wired += item.wired_size;
                  immediate_count++;
                }
              }
              else {
                CompactEntry entry;
                entry.owner = item.owner;
                entry.uncompressed = item.accel_uncompressed;
                entry.compressed_size = compressed_size;
                entry.wired_size = item.wired_size;
                entry.credit_acquired = item.credit_acquired;
                entry.kind = item.kind;
                item.accel_uncompressed = nil;
                item.credit_acquired = false;
                compact_list->push_back(std::move(entry));
              }
            }
            else {
              set_built_accel_struct(item.owner, item.accel_uncompressed);
              item.accel_uncompressed = nil;
              if (item.credit_acquired) {
                item.credit_acquired = false;
                immediate_wired += item.wired_size;
                immediate_count++;
              }
            }
          }

          if (sizeBuf) {
            [sizeBuf release];
          }
          owned_batch->items.clear();
          if (immediate_count > 0) {
            g_bvh_build_throttler.release(immediate_wired, immediate_count);
          }

          if (compact_list->empty()) {
            return;
          }

          dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
            @autoreleasepool {
              size_t fallback_wired = 0;
              int fallback_count = 0;
              auto valid_entries = std::make_shared<std::vector<CompactEntry>>();
              valid_entries->reserve(compact_list->size());

              for (CompactEntry &entry : *compact_list) {
                entry.compacted = [owned_batch->device
                    newAccelerationStructureWithSize:entry.compressed_size];
                if (!entry.compacted) {
                  /* Optional compaction allocation failed: publish the uncompressed BLAS. */
                  metal_printf(
                      "Failed to allocate compacted %s BLAS (%llu bytes) - using uncompressed BLAS",
                      entry.kind,
                      entry.compressed_size);
                  set_built_accel_struct(entry.owner, entry.uncompressed);
                  entry.uncompressed = nil;
                  if (entry.credit_acquired) {
                    entry.credit_acquired = false;
                    fallback_wired += entry.wired_size;
                    fallback_count++;
                  }
                }
                else {
                  valid_entries->push_back(std::move(entry));
                }
              }
              compact_list->clear();

              if (fallback_count > 0) {
                g_bvh_build_throttler.release(fallback_wired, fallback_count);
              }

              if (valid_entries->empty()) {
                return;
              }

              id<MTLCommandBuffer> compactCommands = [owned_batch->queue commandBuffer];
              id<MTLAccelerationStructureCommandEncoder> compactEnc =
                  compactCommands ? [compactCommands accelerationStructureCommandEncoder] : nil;
              if (!compactCommands || !compactEnc) {
                metal_printf(
                    "Failed to create Metal compaction encoder (%zu items) - using uncompressed "
                    "BLAS",
                    valid_entries->size());
                size_t release_wired = 0;
                int release_count = 0;
                for (CompactEntry &entry : *valid_entries) {
                  if (entry.compacted) {
                    [entry.compacted release];
                    entry.compacted = nil;
                  }
                  set_built_accel_struct(entry.owner, entry.uncompressed);
                  entry.uncompressed = nil;
                  if (entry.credit_acquired) {
                    entry.credit_acquired = false;
                    release_wired += entry.wired_size;
                    release_count++;
                  }
                }
                valid_entries->clear();
                if (release_count > 0) {
                  g_bvh_build_throttler.release(release_wired, release_count);
                }
                return;
              }

              for (const CompactEntry &entry : *valid_entries) {
                [compactEnc copyAndCompactAccelerationStructure:entry.uncompressed
                                        toAccelerationStructure:entry.compacted];
              }
              [compactEnc endEncoding];

              [compactCommands addCompletedHandler:^(id<MTLCommandBuffer> compact_cmd_buf) {
                @autoreleasepool {
                  const bool compact_ok =
                      (compact_cmd_buf.status == MTLCommandBufferStatusCompleted &&
                       compact_cmd_buf.error == nil);
                  if (!compact_ok) {
                    metal_printf(
                        "Batched BLAS compaction (%zu items) failed (status=%ld) - using "
                        "uncompressed BLAS",
                        valid_entries->size(),
                        (long)compact_cmd_buf.status);
                  }
                  size_t release_wired = 0;
                  int release_count = 0;
                  for (CompactEntry &entry : *valid_entries) {
                    if (compact_ok) {
                      set_built_accel_struct(entry.owner, entry.compacted);
                      entry.compacted = nil;
                      [entry.uncompressed release];
                      entry.uncompressed = nil;
                    }
                    else {
                      [entry.compacted release];
                      entry.compacted = nil;
                      set_built_accel_struct(entry.owner, entry.uncompressed);
                      entry.uncompressed = nil;
                    }
                    if (entry.credit_acquired) {
                      entry.credit_acquired = false;
                      release_wired += entry.wired_size;
                      release_count++;
                    }
                  }
                  valid_entries->clear();
                  if (release_count > 0) {
                    g_bvh_build_throttler.release(release_wired, release_count);
                  }
                }
              }];
              [compactCommands commit];
            }
          });
        }
      }];

      [accelCommands commit];
    }
  }
} g_bvh_build_batcher;

static void flush_pending_blas_builds()
{
  if (g_bvh_build_batcher.has_pending()) {
    g_bvh_build_batcher.flush_all();
  }
}

API_AVAILABLE(macos(11.0))
void BVHMetal::set_accel_struct(id<MTLAccelerationStructure> new_accel_struct)
{
  if (accel_struct) {
    [accel_struct release];
    accel_struct = nil;
  }

  if (new_accel_struct) {
    accel_struct = new_accel_struct;
  }
}

bool BVHMetal::build_BLAS_mesh(Progress &progress,
                               id<MTLDevice> mtl_device,
                               id<MTLCommandQueue> queue,
                               Geometry *const geom,
                               bool refit)
{
  /* Build BLAS for triangle primitives */
  Mesh *const mesh = static_cast<Mesh *const>(geom);
  if (mesh->num_triangles() == 0) {
    return false;
  }

  const bool use_fast_trace_bvh = (params.bvh_type == BVH_TYPE_STATIC) || !support_refit_blas();

  const packed_float3 *verts = mesh->get_position();
  const array<int> &tris = mesh->get_triangles();
  const size_t num_verts = mesh->num_verts();
  const size_t num_indices = tris.size();

  size_t num_motion_steps = 1;
  const Attribute *attr_P = mesh->attributes.find(ATTR_STD_POSITION);
  if (motion_blur && mesh->get_use_motion_blur() && attr_P->has_motion()) {
    num_motion_steps = mesh->get_motion_steps();
  }

  /* Upload the mesh data to the GPU */
  id<MTLBuffer> posBuf = nil;
  id<MTLBuffer> indexBuf = [mtl_device newBufferWithBytes:tris.data()
                                                   length:num_indices * sizeof(tris.data()[0])
                                                  options:MTLResourceStorageModeShared];

  if (num_motion_steps == 1) {
    posBuf = [mtl_device newBufferWithBytes:verts
                                     length:num_verts * sizeof(verts[0])
                                    options:MTLResourceStorageModeShared];
  }
  else {
    posBuf = [mtl_device newBufferWithLength:num_verts * num_motion_steps * sizeof(verts[0])
                                     options:MTLResourceStorageModeShared];
    if (posBuf) {
      packed_float3 *dest_data = (packed_float3 *)[posBuf contents];
      for (size_t step = 0; step < num_motion_steps; ++step) {
        const packed_float3 *verts = attr_P->data_at_time_step<packed_float3>(step,
                                                                              num_motion_steps);
        std::copy_n(verts, num_verts, dest_data + num_verts * step);
      }
    }
  }

  if (!indexBuf || !posBuf) {
    [indexBuf release];
    [posBuf release];
    const string err = "Failed to allocate Metal geometry buffers for mesh BLAS";
    record_build_failure(build_owner, err);
    if (device) {
      device->set_error(err);
    }
    return false;
  }

  /* Create an acceleration structure. */
  MTLAccelerationStructureGeometryDescriptor *geomDesc;
  if (num_motion_steps > 1) {
    std::vector<MTLMotionKeyframeData *> vertex_ptrs;
    vertex_ptrs.reserve(num_motion_steps);
    for (size_t step = 0; step < num_motion_steps; ++step) {
      MTLMotionKeyframeData *k = [MTLMotionKeyframeData data];
      k.buffer = posBuf;
      k.offset = num_verts * step * sizeof(packed_float3);
      vertex_ptrs.push_back(k);
    }

    MTLAccelerationStructureMotionTriangleGeometryDescriptor *geomDescMotion =
        [MTLAccelerationStructureMotionTriangleGeometryDescriptor descriptor];
    geomDescMotion.vertexBuffers = [NSArray arrayWithObjects:vertex_ptrs.data()
                                                       count:vertex_ptrs.size()];
    geomDescMotion.vertexStride = sizeof(verts[0]);
    geomDescMotion.indexBuffer = indexBuf;
    geomDescMotion.indexBufferOffset = 0;
    geomDescMotion.indexType = MTLIndexTypeUInt32;
    geomDescMotion.triangleCount = num_indices / 3;
    geomDescMotion.intersectionFunctionTableOffset = 0;
    geomDescMotion.opaque = true;

    geomDesc = geomDescMotion;

    BVH_status("Building motion mesh BLAS | %7d tris | %s | %7d motion keyframes",
               (int)mesh->num_triangles(),
               geom->name.c_str(),
               (int)num_motion_steps);
  }
  else {
    MTLAccelerationStructureTriangleGeometryDescriptor *geomDescNoMotion =
        [MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
    geomDescNoMotion.vertexBuffer = posBuf;
    geomDescNoMotion.vertexBufferOffset = 0;
    geomDescNoMotion.vertexStride = sizeof(verts[0]);
    geomDescNoMotion.indexBuffer = indexBuf;
    geomDescNoMotion.indexBufferOffset = 0;
    geomDescNoMotion.indexType = MTLIndexTypeUInt32;
    geomDescNoMotion.triangleCount = num_indices / 3;
    geomDescNoMotion.intersectionFunctionTableOffset = 0;
    geomDescNoMotion.opaque = true;

    geomDesc = geomDescNoMotion;

    BVH_status(
        "Building mesh BLAS | %7d tris | %s", (int)mesh->num_triangles(), geom->name.c_str());
  }

  /* Force a single any-hit call, so shadow record-all behavior works correctly */
  /* (Match optix behavior: unsigned int build_flags =
   * OPTIX_GEOMETRY_FLAG_REQUIRE_SINGLE_ANYHIT_CALL;) */
  geomDesc.allowDuplicateIntersectionFunctionInvocation = false;

  MTLPrimitiveAccelerationStructureDescriptor *accelDesc =
      [MTLPrimitiveAccelerationStructureDescriptor descriptor];
  accelDesc.geometryDescriptors = @[ geomDesc ];
  if (num_motion_steps > 1) {
    accelDesc.motionStartTime = 0.0f;
    accelDesc.motionEndTime = 1.0f;
    accelDesc.motionStartBorderMode = MTLMotionBorderModeClamp;
    accelDesc.motionEndBorderMode = MTLMotionBorderModeClamp;
    accelDesc.motionKeyframeCount = num_motion_steps;
  }
  if (extended_limits) {
    accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
  }

  if (!use_fast_trace_bvh) {
    accelDesc.usage |= (MTLAccelerationStructureUsageRefit |
                        MTLAccelerationStructureUsagePreferFastBuild);
  }
  else if (@available(macos 26.0, *)) {
    accelDesc.usage |= MTLAccelerationStructureUsagePreferFastIntersection;
  }

  MTLAccelerationStructureSizes accelSizes = [mtl_device
      accelerationStructureSizesWithDescriptor:accelDesc];
  id<MTLAccelerationStructure> accel_uncompressed = [mtl_device
      newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
  const NSUInteger scratch_size = refit ? accelSizes.refitScratchBufferSize :
                                          accelSizes.buildScratchBufferSize;
  id<MTLBuffer> scratchBuf = (scratch_size > 0) ?
                                 [mtl_device newBufferWithLength:scratch_size
                                                         options:MTLResourceStorageModePrivate] :
                                 nil;
  if (!accel_uncompressed || (scratch_size > 0 && !scratchBuf)) {
    [accel_uncompressed release];
    [scratchBuf release];
    [indexBuf release];
    [posBuf release];
    const string err = "Failed to allocate Metal acceleration structure or scratch buffer for mesh BLAS";
    record_build_failure(build_owner, err);
    if (device) {
      device->set_error(err);
    }
    return false;
  }
  /* Estimated size of resources that will be wired for the GPU accelerated build.
   * Acceleration-struct size is doubled when compaction will allocate a second structure. */
  const size_t scratch_wired = scratchBuf ? scratchBuf.allocatedSize : 0;
  const size_t accel_wired = use_fast_trace_bvh ? (accel_uncompressed.allocatedSize * 2) :
                                                  accel_uncompressed.allocatedSize;
  const size_t refit_src_wired = (refit && accel_struct) ? accel_struct.allocatedSize : 0;
  size_t wired_size = posBuf.allocatedSize + indexBuf.allocatedSize + scratch_wired + accel_wired +
                      refit_src_wired;

  PendingBLASBuild item;
  item.accel_desc = [accelDesc retain];
  item.accel_uncompressed = accel_uncompressed;
  item.accel_refit_src = refit ? [accel_struct retain] : nil;
  item.scratch_buf = scratchBuf;
  item.temp_buffers = {indexBuf, posBuf};
  item.owner = build_owner;
  item.wired_size = wired_size;
  item.use_fast_trace_bvh = use_fast_trace_bvh;
  item.refit = refit;
  item.kind = "Mesh";

  return g_bvh_build_batcher.enqueue(mtl_device, queue, std::move(item), progress);
}

bool BVHMetal::build_BLAS_hair(Progress &progress,
                               id<MTLDevice> mtl_device,
                               id<MTLCommandQueue> queue,
                               Geometry *const geom,
                               bool refit)
{
#  if defined(MAC_OS_VERSION_14_0)
  if (@available(macos 14.0, *)) {
    /* Build BLAS for hair curves */
    Hair *hair = static_cast<Hair *>(geom);
    if (hair->num_curves() == 0) {
      return false;
    }

    const bool use_fast_trace_bvh = (params.bvh_type == BVH_TYPE_STATIC) || !support_refit_blas();

    size_t num_motion_steps = 1;
    const Attribute *attr_P = hair->attributes.find(ATTR_STD_POSITION);
    const Attribute *attr_R = hair->attributes.find(ATTR_STD_RADIUS);
    if (motion_blur && hair->get_use_motion_blur() && attr_P->has_motion()) {
      num_motion_steps = hair->get_motion_steps();
    }

    id<MTLBuffer> cpBuffer = nil;
    id<MTLBuffer> radiusBuffer = nil;
    id<MTLBuffer> idxBuffer = nil;

    MTLAccelerationStructureGeometryDescriptor *geomDesc;
    if (num_motion_steps > 1) {
      MTLAccelerationStructureMotionCurveGeometryDescriptor *geomDescCrv =
          [MTLAccelerationStructureMotionCurveGeometryDescriptor descriptor];

      uint64_t numKeys = hair->num_keys();
      uint64_t numCurves = hair->num_curves();

      /* Gather the curve geometry. */
      std::vector<packed_float3> cpData;
      std::vector<int> idxData;
      std::vector<float> radiusData;
      cpData.reserve(numKeys);
      radiusData.reserve(numKeys);

      std::vector<int> step_offsets;
      for (size_t step = 0; step < num_motion_steps; ++step) {
        const packed_float3 *keys = attr_P->data_at_time_step<packed_float3>(step,
                                                                             num_motion_steps);
        const float *radii = attr_R->data_at_time_step<float>(step, num_motion_steps);

        step_offsets.push_back(cpData.size());

        for (int c = 0; c < numCurves; ++c) {
          const Hair::Curve curve = hair->get_curve(c);
          int segCount = curve.num_segments();
          int firstKey = curve.first_key;
          uint64_t idxBase = cpData.size();
          if (hair->curve_shape != CURVE_THICK_LINEAR) {
            cpData.push_back(keys[firstKey]);
            radiusData.push_back(radii[firstKey]);
          }
          for (int s = 0; s < segCount; ++s) {
            if (step == 0) {
              idxData.push_back(idxBase + s);
            }
            cpData.push_back(keys[firstKey + s]);
            radiusData.push_back(radii[firstKey + s]);
          }
          cpData.push_back(keys[firstKey + curve.num_keys - 1]);
          radiusData.push_back(radii[firstKey + curve.num_keys - 1]);
          if (hair->curve_shape != CURVE_THICK_LINEAR) {
            cpData.push_back(keys[firstKey + curve.num_keys - 1]);
            radiusData.push_back(radii[firstKey + curve.num_keys - 1]);
          }
        }
      }

      /* Allocate and populate MTLBuffers for geometry. */
      idxBuffer = [mtl_device newBufferWithBytes:idxData.data()
                                          length:idxData.size() * sizeof(int)
                                         options:MTLResourceStorageModeShared];

      cpBuffer = [mtl_device newBufferWithBytes:cpData.data()
                                         length:cpData.size() * sizeof(packed_float3)
                                        options:MTLResourceStorageModeShared];

      radiusBuffer = [mtl_device newBufferWithBytes:radiusData.data()
                                             length:radiusData.size() * sizeof(float)
                                            options:MTLResourceStorageModeShared];

      if (!idxBuffer || !cpBuffer || !radiusBuffer) {
        [idxBuffer release];
        [cpBuffer release];
        [radiusBuffer release];
        const string err = "Failed to allocate Metal geometry buffers for hair BLAS";
        record_build_failure(build_owner, err);
        if (device) {
          device->set_error(err);
        }
        return false;
      }

      std::vector<MTLMotionKeyframeData *> cp_ptrs;
      std::vector<MTLMotionKeyframeData *> radius_ptrs;
      cp_ptrs.reserve(num_motion_steps);
      radius_ptrs.reserve(num_motion_steps);

      for (size_t step = 0; step < num_motion_steps; ++step) {
        MTLMotionKeyframeData *k = [MTLMotionKeyframeData data];
        k.buffer = cpBuffer;
        k.offset = step_offsets[step] * sizeof(packed_float3);
        cp_ptrs.push_back(k);

        k = [MTLMotionKeyframeData data];
        k.buffer = radiusBuffer;
        k.offset = step_offsets[step] * sizeof(float);
        radius_ptrs.push_back(k);
      }

      geomDescCrv.controlPointBuffers = [NSArray arrayWithObjects:cp_ptrs.data()
                                                            count:cp_ptrs.size()];
      geomDescCrv.radiusBuffers = [NSArray arrayWithObjects:radius_ptrs.data()
                                                      count:radius_ptrs.size()];

      /* controlPointCount should specify the *per-step* control point count. */
      geomDescCrv.controlPointCount = cpData.size() / num_motion_steps;
      geomDescCrv.controlPointStride = sizeof(packed_float3);
      geomDescCrv.controlPointFormat = MTLAttributeFormatFloat3;
      geomDescCrv.radiusStride = sizeof(float);
      geomDescCrv.radiusFormat = MTLAttributeFormatFloat;
      geomDescCrv.segmentCount = idxData.size();
      geomDescCrv.segmentControlPointCount = (hair->curve_shape == CURVE_THICK_LINEAR) ? 2 : 4;
      geomDescCrv.curveType = (hair->curve_shape == CURVE_RIBBON) ? MTLCurveTypeFlat :
                                                                    MTLCurveTypeRound;
      if (hair->curve_shape == CURVE_THICK_LINEAR) {
        geomDescCrv.curveBasis = MTLCurveBasisLinear;
        geomDescCrv.curveEndCaps = MTLCurveEndCapsSphere;
      }
      else {
        geomDescCrv.curveBasis = MTLCurveBasisCatmullRom;
        geomDescCrv.curveEndCaps = MTLCurveEndCapsDisk;
      }
      geomDescCrv.indexType = MTLIndexTypeUInt32;
      geomDescCrv.indexBuffer = idxBuffer;
      geomDescCrv.intersectionFunctionTableOffset = 1;

      /* Force a single any-hit call, so shadow record-all behavior works correctly */
      /* (Match optix behavior: unsigned int build_flags =
       * OPTIX_GEOMETRY_FLAG_REQUIRE_SINGLE_ANYHIT_CALL;) */
      geomDescCrv.allowDuplicateIntersectionFunctionInvocation = false;
      /* Curves require the intersection function for end-cap and ribbon filtering. */
      geomDescCrv.opaque = false;
      geomDesc = geomDescCrv;
    }
    else {
      MTLAccelerationStructureCurveGeometryDescriptor *geomDescCrv =
          [MTLAccelerationStructureCurveGeometryDescriptor descriptor];

      uint64_t numKeys = hair->num_keys();
      uint64_t numCurves = hair->num_curves();
      const float *radiuses = hair->get_radius();

      /* Gather the curve geometry. */
      std::vector<packed_float3> cpData;
      std::vector<int> idxData;
      std::vector<float> radiusData;
      cpData.reserve(numKeys);
      radiusData.reserve(numKeys);
      const packed_float3 *keys = hair->get_position();
      for (int c = 0; c < numCurves; ++c) {
        const Hair::Curve curve = hair->get_curve(c);
        int segCount = curve.num_segments();
        int firstKey = curve.first_key;
        uint64_t idxBase = cpData.size();
        if (hair->curve_shape != CURVE_THICK_LINEAR) {
          cpData.push_back(keys[firstKey]);
          radiusData.push_back(radiuses[firstKey]);
        }
        for (int s = 0; s < segCount; ++s) {
          idxData.push_back(idxBase + s);
          cpData.push_back(keys[firstKey + s]);
          radiusData.push_back(radiuses[firstKey + s]);
        }
        cpData.push_back(keys[firstKey + curve.num_keys - 1]);
        radiusData.push_back(radiuses[firstKey + curve.num_keys - 1]);
        if (hair->curve_shape != CURVE_THICK_LINEAR) {
          cpData.push_back(keys[firstKey + curve.num_keys - 1]);
          radiusData.push_back(radiuses[firstKey + curve.num_keys - 1]);
        }
      }

      /* Allocate and populate MTLBuffers for geometry. */
      idxBuffer = [mtl_device newBufferWithBytes:idxData.data()
                                          length:idxData.size() * sizeof(int)
                                         options:MTLResourceStorageModeShared];

      cpBuffer = [mtl_device newBufferWithBytes:cpData.data()
                                         length:cpData.size() * sizeof(packed_float3)
                                        options:MTLResourceStorageModeShared];

      radiusBuffer = [mtl_device newBufferWithBytes:radiusData.data()
                                             length:radiusData.size() * sizeof(float)
                                            options:MTLResourceStorageModeShared];

      if (!idxBuffer || !cpBuffer || !radiusBuffer) {
        [idxBuffer release];
        [cpBuffer release];
        [radiusBuffer release];
        const string err = "Failed to allocate Metal geometry buffers for hair BLAS";
        record_build_failure(build_owner, err);
        if (device) {
          device->set_error(err);
        }
        return false;
      }

      geomDescCrv.controlPointBuffer = cpBuffer;
      geomDescCrv.radiusBuffer = radiusBuffer;
      geomDescCrv.controlPointCount = cpData.size();
      geomDescCrv.controlPointStride = sizeof(packed_float3);
      geomDescCrv.controlPointFormat = MTLAttributeFormatFloat3;
      geomDescCrv.controlPointBufferOffset = 0;
      geomDescCrv.segmentCount = idxData.size();
      geomDescCrv.segmentControlPointCount = (hair->curve_shape == CURVE_THICK_LINEAR) ? 2 : 4;
      geomDescCrv.curveType = (hair->curve_shape == CURVE_RIBBON) ? MTLCurveTypeFlat :
                                                                    MTLCurveTypeRound;
      if (hair->curve_shape == CURVE_THICK_LINEAR) {
        geomDescCrv.curveBasis = MTLCurveBasisLinear;
        geomDescCrv.curveEndCaps = MTLCurveEndCapsSphere;
      }
      else {
        geomDescCrv.curveBasis = MTLCurveBasisCatmullRom;
        geomDescCrv.curveEndCaps = MTLCurveEndCapsDisk;
      }
      geomDescCrv.indexType = MTLIndexTypeUInt32;
      geomDescCrv.indexBuffer = idxBuffer;
      geomDescCrv.intersectionFunctionTableOffset = 1;

      /* Force a single any-hit call, so shadow record-all behavior works correctly */
      /* (Match optix behavior: unsigned int build_flags =
       * OPTIX_GEOMETRY_FLAG_REQUIRE_SINGLE_ANYHIT_CALL;) */
      geomDescCrv.allowDuplicateIntersectionFunctionInvocation = false;
      /* Curves require the intersection function for end-cap and ribbon filtering. */
      geomDescCrv.opaque = false;
      geomDesc = geomDescCrv;
    }

    MTLPrimitiveAccelerationStructureDescriptor *accelDesc =
        [MTLPrimitiveAccelerationStructureDescriptor descriptor];
    accelDesc.geometryDescriptors = @[ geomDesc ];

    if (num_motion_steps > 1) {
      accelDesc.motionStartTime = 0.0f;
      accelDesc.motionEndTime = 1.0f;
      accelDesc.motionStartBorderMode = MTLMotionBorderModeVanish;
      accelDesc.motionEndBorderMode = MTLMotionBorderModeVanish;
      accelDesc.motionKeyframeCount = num_motion_steps;

      BVH_status("Building motion hair BLAS | %7d curves | %s | %7d motion keyframes",
                 (int)hair->num_curves(),
                 geom->name.c_str(),
                 (int)num_motion_steps);
    }
    else {
      BVH_status(
          "Building hair BLAS | %7d curves | %s", (int)hair->num_curves(), geom->name.c_str());
    }

    if (extended_limits) {
      accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
    }

    if (!use_fast_trace_bvh) {
      accelDesc.usage |= (MTLAccelerationStructureUsageRefit |
                          MTLAccelerationStructureUsagePreferFastBuild);
    }
    else if (@available(macos 26.0, *)) {
      accelDesc.usage |= MTLAccelerationStructureUsagePreferFastIntersection;
    }

    MTLAccelerationStructureSizes accelSizes = [mtl_device
        accelerationStructureSizesWithDescriptor:accelDesc];
    id<MTLAccelerationStructure> accel_uncompressed = [mtl_device
        newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
    const NSUInteger scratch_size = refit ? accelSizes.refitScratchBufferSize :
                                            accelSizes.buildScratchBufferSize;
    id<MTLBuffer> scratchBuf = (scratch_size > 0) ?
                                   [mtl_device newBufferWithLength:scratch_size
                                                           options:MTLResourceStorageModePrivate] :
                                   nil;
    if (!accel_uncompressed || (scratch_size > 0 && !scratchBuf)) {
      [accel_uncompressed release];
      [scratchBuf release];
      [cpBuffer release];
      [radiusBuffer release];
      [idxBuffer release];
      const string err = "Failed to allocate Metal acceleration structure or scratch buffer for hair BLAS";
      record_build_failure(build_owner, err);
      if (device) {
        device->set_error(err);
      }
      return false;
    }
    /* Estimated size of resources that will be wired for the GPU accelerated build.
     * Acceleration-struct size is doubled when compaction will allocate a second structure. */
    const size_t scratch_wired = scratchBuf ? scratchBuf.allocatedSize : 0;
    const size_t accel_wired = use_fast_trace_bvh ? (accel_uncompressed.allocatedSize * 2) :
                                                    accel_uncompressed.allocatedSize;
    const size_t refit_src_wired = (refit && accel_struct) ? accel_struct.allocatedSize : 0;
    size_t wired_size = cpBuffer.allocatedSize + radiusBuffer.allocatedSize +
                        idxBuffer.allocatedSize + scratch_wired + accel_wired + refit_src_wired;

    PendingBLASBuild item;
    item.accel_desc = [accelDesc retain];
    item.accel_uncompressed = accel_uncompressed;
    item.accel_refit_src = refit ? [accel_struct retain] : nil;
    item.scratch_buf = scratchBuf;
    item.temp_buffers = {cpBuffer, radiusBuffer, idxBuffer};
    item.owner = build_owner;
    item.wired_size = wired_size;
    item.use_fast_trace_bvh = use_fast_trace_bvh;
    item.refit = refit;
    item.kind = "Hair";

    return g_bvh_build_batcher.enqueue(mtl_device, queue, std::move(item), progress);
  }
#  else  /* MAC_OS_VERSION_14_0 */
  (void)progress;
  (void)mtl_device;
  (void)queue;
  (void)geom;
  (void)(refit);
#  endif /* MAC_OS_VERSION_14_0 */
  return false;
}

bool BVHMetal::build_BLAS_pointcloud(Progress &progress,
                                     id<MTLDevice> mtl_device,
                                     id<MTLCommandQueue> queue,
                                     Geometry *const geom,
                                     bool refit)
{
  /* Build BLAS for point cloud */
  PointCloud *pointcloud = static_cast<PointCloud *>(geom);
  if (pointcloud->num_points() == 0) {
    return false;
  }

  const size_t num_points = pointcloud->num_points();

  const bool use_fast_trace_bvh = (params.bvh_type == BVH_TYPE_STATIC) || !support_refit_blas();

  size_t num_motion_steps = 1;
  Attribute *attr_P = pointcloud->attributes.find(ATTR_STD_POSITION);
  Attribute *attr_R = pointcloud->attributes.find(ATTR_STD_RADIUS);
  if (motion_blur && pointcloud->get_use_motion_blur() && attr_P->has_motion()) {
    num_motion_steps = pointcloud->get_motion_steps();
  }

  const size_t num_aabbs = num_motion_steps * num_points;

  /* Allocate a GPU buffer for the AABB data and populate it */
  id<MTLBuffer> aabbBuf = [mtl_device
      newBufferWithLength:num_aabbs * sizeof(MTLAxisAlignedBoundingBox)
                  options:MTLResourceStorageModeShared];
  if (!aabbBuf) {
    const string err = "Failed to allocate Metal AABB buffer for pointcloud BLAS";
    record_build_failure(build_owner, err);
    if (device) {
      device->set_error(err);
    }
    return false;
  }
  MTLAxisAlignedBoundingBox *aabb_data = (MTLAxisAlignedBoundingBox *)[aabbBuf contents];

  /* Get AABBs for each motion step */
  for (size_t step = 0; step < num_motion_steps; ++step) {
    const packed_float3 *step_points = attr_P->data_at_time_step<packed_float3>(step,
                                                                                num_motion_steps);
    const float *step_radius = attr_R->data_at_time_step<float>(step, num_motion_steps);

    for (size_t j = 0; j < num_points; ++j) {
      const PointCloud::Point point = pointcloud->get_point(j);
      BoundBox bounds = BoundBox::empty;
      point.bounds_grow(step_points, step_radius, bounds);

      const size_t index = step * num_points + j;
      aabb_data[index].min = (MTLPackedFloat3 &)bounds.min;
      aabb_data[index].max = (MTLPackedFloat3 &)bounds.max;
    }
  }

  MTLAccelerationStructureGeometryDescriptor *geomDesc;
  if (num_motion_steps > 1) {
    std::vector<MTLMotionKeyframeData *> aabb_ptrs;
    aabb_ptrs.reserve(num_motion_steps);
    for (size_t step = 0; step < num_motion_steps; ++step) {
      MTLMotionKeyframeData *k = [MTLMotionKeyframeData data];
      k.buffer = aabbBuf;
      k.offset = step * num_points * sizeof(MTLAxisAlignedBoundingBox);
      aabb_ptrs.push_back(k);
    }

    MTLAccelerationStructureMotionBoundingBoxGeometryDescriptor *geomDescMotion =
        [MTLAccelerationStructureMotionBoundingBoxGeometryDescriptor descriptor];
    geomDescMotion.boundingBoxBuffers = [NSArray arrayWithObjects:aabb_ptrs.data()
                                                            count:aabb_ptrs.size()];
    geomDescMotion.boundingBoxCount = num_points;
    geomDescMotion.boundingBoxStride = sizeof(aabb_data[0]);
    geomDescMotion.intersectionFunctionTableOffset = 2;

    /* Force a single any-hit call, so shadow record-all behavior works correctly */
    /* (Match optix behavior: unsigned int build_flags =
     * OPTIX_GEOMETRY_FLAG_REQUIRE_SINGLE_ANYHIT_CALL;) */
    geomDescMotion.allowDuplicateIntersectionFunctionInvocation = false;
    geomDescMotion.opaque = true;
    geomDesc = geomDescMotion;
  }
  else {
    MTLAccelerationStructureBoundingBoxGeometryDescriptor *geomDescNoMotion =
        [MTLAccelerationStructureBoundingBoxGeometryDescriptor descriptor];
    geomDescNoMotion.boundingBoxBuffer = aabbBuf;
    geomDescNoMotion.boundingBoxBufferOffset = 0;
    geomDescNoMotion.boundingBoxCount = int(num_aabbs);
    geomDescNoMotion.boundingBoxStride = sizeof(aabb_data[0]);
    geomDescNoMotion.intersectionFunctionTableOffset = 2;

    /* Force a single any-hit call, so shadow record-all behavior works correctly */
    /* (Match optix behavior: unsigned int build_flags =
     * OPTIX_GEOMETRY_FLAG_REQUIRE_SINGLE_ANYHIT_CALL;) */
    geomDescNoMotion.allowDuplicateIntersectionFunctionInvocation = false;
    geomDescNoMotion.opaque = true;
    geomDesc = geomDescNoMotion;
  }

  MTLPrimitiveAccelerationStructureDescriptor *accelDesc =
      [MTLPrimitiveAccelerationStructureDescriptor descriptor];
  accelDesc.geometryDescriptors = @[ geomDesc ];

  if (num_motion_steps > 1) {
    accelDesc.motionStartTime = 0.0f;
    accelDesc.motionEndTime = 1.0f;
    //      accelDesc.motionStartBorderMode = MTLMotionBorderModeVanish;
    //      accelDesc.motionEndBorderMode = MTLMotionBorderModeVanish;
    accelDesc.motionKeyframeCount = num_motion_steps;

    BVH_status("Building motion pointcloud BLAS | %7d points | %s | %7d motion keyframes",
               (int)pointcloud->num_points(),
               geom->name.c_str(),
               (int)num_motion_steps);
  }
  else {
    BVH_status("Building pointcloud BLAS | %7d points | %s",
               (int)pointcloud->num_points(),
               geom->name.c_str());
  }
  if (extended_limits) {
    accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
  }

  if (!use_fast_trace_bvh) {
    accelDesc.usage |= (MTLAccelerationStructureUsageRefit |
                        MTLAccelerationStructureUsagePreferFastBuild);
  }
  else if (@available(macos 26.0, *)) {
    accelDesc.usage |= MTLAccelerationStructureUsagePreferFastIntersection;
  }

  MTLAccelerationStructureSizes accelSizes = [mtl_device
      accelerationStructureSizesWithDescriptor:accelDesc];
  id<MTLAccelerationStructure> accel_uncompressed = [mtl_device
      newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
  const NSUInteger scratch_size = refit ? accelSizes.refitScratchBufferSize :
                                          accelSizes.buildScratchBufferSize;
  id<MTLBuffer> scratchBuf = (scratch_size > 0) ?
                                 [mtl_device newBufferWithLength:scratch_size
                                                         options:MTLResourceStorageModePrivate] :
                                 nil;
  if (!accel_uncompressed || (scratch_size > 0 && !scratchBuf)) {
    [accel_uncompressed release];
    [scratchBuf release];
    [aabbBuf release];
    const string err =
        "Failed to allocate Metal acceleration structure or scratch buffer for pointcloud BLAS";
    record_build_failure(build_owner, err);
    if (device) {
      device->set_error(err);
    }
    return false;
  }
  /* Estimated size of resources that will be wired for the GPU accelerated build.
   * Acceleration-struct size is doubled when compaction will allocate a second structure. */
  const size_t scratch_wired = scratchBuf ? scratchBuf.allocatedSize : 0;
  const size_t accel_wired = use_fast_trace_bvh ? (accel_uncompressed.allocatedSize * 2) :
                                                  accel_uncompressed.allocatedSize;
  const size_t refit_src_wired = (refit && accel_struct) ? accel_struct.allocatedSize : 0;
  size_t wired_size = aabbBuf.allocatedSize + scratch_wired + accel_wired + refit_src_wired;

  PendingBLASBuild item;
  item.accel_desc = [accelDesc retain];
  item.accel_uncompressed = accel_uncompressed;
  item.accel_refit_src = refit ? [accel_struct retain] : nil;
  item.scratch_buf = scratchBuf;
  item.temp_buffers = {aabbBuf};
  item.owner = build_owner;
  item.wired_size = wired_size;
  item.use_fast_trace_bvh = use_fast_trace_bvh;
  item.refit = refit;
  item.kind = "Pointcloud";

  return g_bvh_build_batcher.enqueue(mtl_device, queue, std::move(item), progress);
}

bool BVHMetal::build_BLAS(Progress &progress,
                          id<MTLDevice> mtl_device,
                          id<MTLCommandQueue> queue,
                          bool refit)
{
  assert(objects.size() == 1 && geometry.size() == 1);

  /* Build bottom level acceleration structures (BLAS) */
  Geometry *const geom = geometry[0];
  switch (geom->geometry_type) {
    case Geometry::VOLUME:
    case Geometry::MESH:
      return build_BLAS_mesh(progress, mtl_device, queue, geom, refit);
    case Geometry::HAIR:
      return build_BLAS_hair(progress, mtl_device, queue, geom, refit);
    case Geometry::POINTCLOUD:
      return build_BLAS_pointcloud(progress, mtl_device, queue, geom, refit);
    default:
      return false;
  }
  return false;
}

#  if defined(MAC_OS_VERSION_15_0)

/* Return MTLComponentTransform from a DecomposedTransform. */
static MTLComponentTransform decomposed_to_component_transform(const DecomposedTransform &src)
{
  MTLComponentTransform tfm;
  tfm.scale = MTLPackedFloat3Make(src.y.w, src.z.w, src.w.w);
  tfm.shear = MTLPackedFloat3Make(src.z.x, src.z.y, src.w.x);
  tfm.pivot = MTLPackedFloat3Make(0.0f, 0.0f, 0.0f);
  tfm.rotation = MTLPackedFloatQuaternionMake(src.x.x, src.x.y, src.x.z, src.x.w);
  tfm.translation = MTLPackedFloat3Make(src.y.x, src.y.y, src.y.z);
  return tfm;
}

/* Return unit MTLComponentTransform. */
static MTLComponentTransform component_transform_make_unit()
{
  MTLComponentTransform tfm;
  tfm.scale = MTLPackedFloat3Make(1.0f, 1.0f, 1.0f);
  tfm.shear = MTLPackedFloat3Make(0.0f, 0.0f, 0.0f);
  tfm.pivot = MTLPackedFloat3Make(0.0f, 0.0f, 0.0f);
  tfm.rotation = MTLPackedFloatQuaternionMake(0.0f, 0.0f, 0.0f, 1.0f);
  tfm.translation = MTLPackedFloat3Make(0.0f, 0.0f, 0.0f);
  return tfm;
}

#  endif

bool BVHMetal::build_TLAS(Progress &progress,
                          id<MTLDevice> mtl_device,
                          id<MTLCommandQueue> queue,
                          bool refit)
{
  /* Flush any pending batched BLAS builds before waiting for all BLAS builds to finish; a
   * cancelled session stops waiting (the builds in flight write only through their own BVH's
   * build owner). */
  g_bvh_build_batcher.flush_all();
  if (!g_bvh_build_throttler.wait_for_all(progress)) {
    return false;
  }

  /* Propagate any BLAS build/refit failure before constructing the TLAS so a failed command buffer
   * never silently omits geometry via degenerate instances. */
  for (Geometry *geom : geometry) {
    const BVHMetal *blas = static_cast<const BVHMetal *>(geom->bvh.get());
    if (blas && blas->build_owner) {
      thread_scoped_lock owner_lock(blas->build_owner->mutex);
      if (blas->build_owner->failed) {
        const string err = blas->build_owner->error_msg.empty() ?
                               "Metal BLAS build failed" :
                               blas->build_owner->error_msg;
        owner_lock.unlock();
        if (device) {
          device->set_error(err);
        }
        progress.set_error(err);
        return false;
      }
    }
  }

  auto make_null_BLAS = [this](id<MTLDevice> mtl_device,
                               id<MTLCommandQueue> queue) -> id<MTLAccelerationStructure> {
    id<MTLBuffer> nullBuf = [mtl_device newBufferWithLength:sizeof(packed_float3)
                                                    options:MTLResourceStorageModeShared];
    if (!nullBuf) {
      metal_printf("Null BLAS buffer allocation failed");
      return nil;
    }

    /* Create an acceleration structure. */
    MTLAccelerationStructureTriangleGeometryDescriptor *geomDesc =
        [MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
    geomDesc.vertexBuffer = nullBuf;
    geomDesc.vertexBufferOffset = 0;
    geomDesc.vertexStride = sizeof(packed_float3);
    geomDesc.indexBuffer = nullBuf;
    geomDesc.indexBufferOffset = 0;
    geomDesc.indexType = MTLIndexTypeUInt32;
    geomDesc.triangleCount = 0;
    geomDesc.intersectionFunctionTableOffset = 0;
    geomDesc.opaque = true;
    geomDesc.allowDuplicateIntersectionFunctionInvocation = false;

    MTLPrimitiveAccelerationStructureDescriptor *accelDesc =
        [MTLPrimitiveAccelerationStructureDescriptor descriptor];
    accelDesc.geometryDescriptors = @[ geomDesc ];
    if (extended_limits) {
      accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
    }

    MTLAccelerationStructureSizes accelSizes = [mtl_device
        accelerationStructureSizesWithDescriptor:accelDesc];
    id<MTLAccelerationStructure> accel_struct = [mtl_device
        newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
    const NSUInteger scratch_size = accelSizes.buildScratchBufferSize;
    id<MTLBuffer> scratchBuf = (scratch_size > 0) ?
                                   [mtl_device newBufferWithLength:scratch_size
                                                           options:MTLResourceStorageModePrivate] :
                                   nil;
    if (!accel_struct || (scratch_size > 0 && !scratchBuf)) {
      metal_printf("Null BLAS acceleration structure allocation failed");
      [accel_struct release];
      [scratchBuf release];
      [nullBuf release];
      return nil;
    }
    id<MTLCommandBuffer> accelCommands = [queue commandBuffer];
    id<MTLAccelerationStructureCommandEncoder> accelEnc =
        accelCommands ? [accelCommands accelerationStructureCommandEncoder] : nil;
    if (!accelCommands || !accelEnc) {
      metal_printf("Null BLAS command buffer/encoder creation failed");
      [accel_struct release];
      [scratchBuf release];
      [nullBuf release];
      return nil;
    }
    [accelEnc buildAccelerationStructure:accel_struct
                              descriptor:accelDesc
                           scratchBuffer:scratchBuf
                     scratchBufferOffset:0];
    [accelEnc endEncoding];
    [accelCommands commit];
    [accelCommands waitUntilCompleted];
    const bool ok = (accelCommands.status == MTLCommandBufferStatusCompleted &&
                     accelCommands.error == nil);

    /* free temp resources */
    [scratchBuf release];
    [nullBuf release];

    if (!ok) {
      metal_printf("Null BLAS build failed (status=%ld)", (long)accelCommands.status);
      [accel_struct release];
      return nil;
    }

    return accel_struct;
  };

  uint32_t num_instances = 0;
  uint32_t num_motion_transforms = 0;
  uint32_t num_motion_instances = 0;
  for (Object *ob : objects) {
    num_instances++;

    if (ob->use_motion()) {
      num_motion_transforms += max((size_t)1, ob->get_motion().size());
      num_motion_instances++;
    }
    else {
      num_motion_transforms++;
    }
  }

  const bool use_instance_motion = motion_blur && num_motion_instances;
  const bool use_fast_trace_bvh = (params.bvh_type == BVH_TYPE_STATIC) || !support_refit_blas();
  last_tlas_refit_same_blases = false;

  /* Wave 2 persistent TLAS refit fast-path: when topology, BLASes, masks, options, and
   * non-motion config match the previous build, patch only changed 4x3 transforms in-place
   * and refit into the alternating ping-pong TLAS slot with zero GPU allocations. */
  if (refit && !use_instance_motion && !use_fast_trace_bvh && accel_struct != nil &&
      tlas_instance_buf_ != nil && tlas_all_blas_ != nil && tlas_extended_limits_ == extended_limits &&
      num_instances > 0 && num_instances == tlas_meta_.size() &&
      blas_array.size() == num_instances)
  {
    bool same_topology = true;
    uint32_t idx = 0;
    for (Object *ob : objects) {
      const Geometry *geom = ob->get_geometry();
      const BVHMetal *blas = static_cast<const BVHMetal *>(geom->bvh.get());
      id<MTLAccelerationStructure> blas_as = (blas && blas->accel_struct && ob->is_traceable()) ?
                                                 blas->accel_struct :
                                                 null_BLAS;
      if (blas_as == nil) {
        same_topology = false;
        break;
      }
      const uint32_t low_visibility_mask = ob->visibility_for_tracing() & 0xFF;
      const uint32_t mask = (low_visibility_mask == 0) ? 0xFF : low_visibility_mask;
      const uint32_t instance_options =
          (blas && blas->accel_struct && ob->is_traceable() &&
           (geom->is_mesh() || geom->is_volume()) && low_visibility_mask != 0) ?
              uint32_t(MTLAccelerationStructureInstanceOptionOpaque) :
              uint32_t(MTLAccelerationStructureInstanceOptionNonOpaque);
      uint32_t primitive_offset = 0;
      if (geom->is_hair()) {
        primitive_offset = uint32_t(static_cast<const Hair *>(geom)->curve_segment_offset);
      }
      else if (geom->is_mesh() || geom->is_volume()) {
        primitive_offset = uint32_t(static_cast<const Mesh *>(geom)->prim_offset);
      }
      else if (geom->is_pointcloud()) {
        primitive_offset = uint32_t(static_cast<const PointCloud *>(geom)->prim_offset);
      }
      const TLASInstanceMeta &meta = tlas_meta_[idx];
      if (meta.blas != blas_as || meta.user_id != primitive_offset || meta.mask != mask ||
          meta.options != instance_options || meta.is_instanced != geom->is_instanced())
      {
        same_topology = false;
        break;
      }
      idx++;
    }

    if (same_topology) {
      MTLAccelerationStructureUserIDInstanceDescriptor *instances =
          (MTLAccelerationStructureUserIDInstanceDescriptor *)[tlas_instance_buf_ contents];
      idx = 0;
      for (Object *ob : objects) {
        TLASInstanceMeta &meta = tlas_meta_[idx];
        if (meta.is_instanced) {
          const Transform &new_tfm = ob->get_tfm();
          if (memcmp(&new_tfm, &meta.tfm, sizeof(Transform)) != 0) {
            float *t = (float *)&instances[idx].transformationMatrix;
            const auto *src = (const float *)&new_tfm;
            for (int k = 0; k < 12; k++) {
              t[k] = src[(k / 3) + 4 * (k % 3)];
            }
            meta.tfm = new_tfm;
          }
        }
        idx++;
      }

      MTLInstanceAccelerationStructureDescriptor *accelDesc =
          [MTLInstanceAccelerationStructureDescriptor descriptor];
      accelDesc.instanceCount = num_instances;
      accelDesc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeUserID;
      accelDesc.instanceDescriptorBuffer = tlas_instance_buf_;
      accelDesc.instanceDescriptorBufferOffset = 0;
      accelDesc.instanceDescriptorStride = sizeof(MTLAccelerationStructureUserIDInstanceDescriptor);
      accelDesc.instancedAccelerationStructures = tlas_all_blas_;
      if (extended_limits) {
        accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
      }
      accelDesc.usage |= (MTLAccelerationStructureUsageRefit |
                          MTLAccelerationStructureUsagePreferFastBuild);

      MTLAccelerationStructureSizes accelSizes = [mtl_device
          accelerationStructureSizesWithDescriptor:accelDesc];
      const int next_slot = tlas_ring_index_ ^ 1;
      if (tlas_ring_[next_slot] == nil ||
          tlas_ring_size_[next_slot] < accelSizes.accelerationStructureSize)
      {
        if (tlas_ring_[next_slot]) {
          [tlas_ring_[next_slot] release];
          tlas_ring_[next_slot] = nil;
        }
        tlas_ring_[next_slot] = [mtl_device
            newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
        tlas_ring_size_[next_slot] = tlas_ring_[next_slot] ?
                                         accelSizes.accelerationStructureSize :
                                         0;
      }
      const NSUInteger scratch_size = accelSizes.refitScratchBufferSize;
      if (scratch_size > 0 &&
          (tlas_scratch_buf_ == nil || [tlas_scratch_buf_ length] < scratch_size))
      {
        if (tlas_scratch_buf_) {
          [tlas_scratch_buf_ release];
        }
        tlas_scratch_buf_ = [mtl_device newBufferWithLength:scratch_size
                                                    options:MTLResourceStorageModePrivate];
      }

      id<MTLAccelerationStructure> dest = tlas_ring_[next_slot];
      if (dest != nil && (scratch_size == 0 || tlas_scratch_buf_ != nil)) {
        id<MTLCommandBuffer> accelCommands = [queue commandBuffer];
        id<MTLAccelerationStructureCommandEncoder> accelEnc =
            accelCommands ? [accelCommands accelerationStructureCommandEncoder] : nil;
        if (accelCommands && accelEnc) {
          [accelEnc refitAccelerationStructure:accel_struct
                                    descriptor:accelDesc
                                   destination:dest
                                 scratchBuffer:tlas_scratch_buf_
                           scratchBufferOffset:0];
          [accelEnc endEncoding];
          [accelCommands commit];
          [accelCommands waitUntilCompleted];
          if (accelCommands.status == MTLCommandBufferStatusCompleted &&
              accelCommands.error == nil)
          {
            set_accel_struct([dest retain]);
            tlas_ring_index_ = next_slot;
            last_tlas_refit_same_blases = true;
            return true;
          }
        }
      }
      /* Refit fast-path failed; clear cache and fall through to clean full build. */
      release_tlas_cache();
      refit = false;
    }
    else {
      release_tlas_cache();
      refit = false;
    }
  }
  else {
    if (refit && tlas_instance_buf_ != nil) {
      /* Cached TLAS topology/flags no longer match: force clean full build instead of refit. */
      refit = false;
    }
    release_tlas_cache();
  }

  NSMutableArray *all_blas = [NSMutableArray array];
  unordered_map<const BVHMetal *, int> instance_mapping;

  /* Lambda function to build/retrieve the BLAS index mapping */
  auto get_blas_index = [&](const BVHMetal *blas) {
    auto it = instance_mapping.find(blas);
    if (it != instance_mapping.end()) {
      return it->second;
    }
    int blas_index = (int)[all_blas count];
    instance_mapping[blas] = blas_index;
    [all_blas addObject:(blas ? blas->accel_struct : null_BLAS)];
    return blas_index;
  };

  size_t instance_size;
  if (use_instance_motion) {
    instance_size = sizeof(MTLAccelerationStructureMotionInstanceDescriptor);
  }
  else {
    instance_size = sizeof(MTLAccelerationStructureUserIDInstanceDescriptor);
  }

  /* Allocate a GPU buffer for the instance data and populate it */
  id<MTLBuffer> instanceBuf = (num_instances > 0) ?
                                  [mtl_device newBufferWithLength:num_instances * instance_size
                                                          options:MTLResourceStorageModeShared] :
                                  nil;
  if (num_instances > 0 && !instanceBuf) {
    const string err = "Failed to allocate Metal TLAS instance buffer";
    if (device) {
      device->set_error(err);
    }
    progress.set_error(err);
    return false;
  }
  id<MTLBuffer> motion_transforms_buf = nil;
  MTLPackedFloat4x3 *matrix_motion_transforms = nullptr;
#  if defined(MAC_OS_VERSION_15_0)
  MTLComponentTransform *decomposed_motion_transforms = nullptr;
#  endif
  if (use_instance_motion && num_motion_transforms) {
#  if defined(MAC_OS_VERSION_15_0)
    if (use_pcmi) {
      if (@available(macos 15.0, *)) {
        motion_transforms_buf = [mtl_device
            newBufferWithLength:num_motion_transforms * sizeof(MTLComponentTransform)
                        options:MTLResourceStorageModeShared];
        if (motion_transforms_buf) {
          decomposed_motion_transforms = (MTLComponentTransform *)motion_transforms_buf.contents;
        }
      }
    }
    else
#  endif
    {
      motion_transforms_buf = [mtl_device
          newBufferWithLength:num_motion_transforms * sizeof(MTLPackedFloat4x3)
                      options:MTLResourceStorageModeShared];
      if (motion_transforms_buf) {
        matrix_motion_transforms = (MTLPackedFloat4x3 *)motion_transforms_buf.contents;
      }
    }
    if (!motion_transforms_buf) {
      [instanceBuf release];
      const string err = "Failed to allocate Metal TLAS motion transform buffer";
      if (device) {
        device->set_error(err);
      }
      progress.set_error(err);
      return false;
    }
  }

  uint32_t instance_index = 0;
  uint32_t motion_transform_index = 0;

  blas_array.clear();
  blas_array.reserve(num_instances);

  for (Object *ob : objects) {
    /* Skip non-traceable objects */
    const Geometry *geom = ob->get_geometry();
    const BVHMetal *blas = static_cast<const BVHMetal *>(geom->bvh.get());
    if (!blas || !blas->accel_struct || !ob->is_traceable()) {
      /* Place a degenerate instance, to ensure [[instance_id]] equals ob->get_device_index()
       * in our intersection functions */
      blas = nullptr;

      /* Workaround for issue in macOS <= 14.1: Insert degenerate BLAS instead of zero-filling
       * the descriptor. */
      if (!null_BLAS) {
        null_BLAS = make_null_BLAS(mtl_device, queue);
        if (!null_BLAS) {
          if (motion_transforms_buf) {
            [motion_transforms_buf release];
          }
          [instanceBuf release];
          return false;
        }
      }
      blas_array.push_back(null_BLAS);
    }
    else {
      blas_array.push_back(blas->accel_struct);
    }

    uint32_t accel_struct_index = get_blas_index(blas);

    /* The MetalRT visibility mask can only contain 8 bits by default. */
    const uint32_t low_visibility_mask = ob->visibility_for_tracing() & 0xFF;
    uint32_t mask = low_visibility_mask;

    /* Have to have at least one bit in the mask, or else instance would always be culled. */
    if (0 == mask) {
      mask = 0xFF;
    }

    /* Mark triangle instances with an exact 8-bit hardware visibility mask as opaque so
     * hardware ray tracing can skip software intersection functions on the fast path.
     * Curves and objects whose visibility only lives in high bits (> 0xFF) remain non-opaque
     * so their intersection functions are always invoked. */
    const MTLAccelerationStructureInstanceOptions instance_options =
        (blas != nullptr && (geom->is_mesh() || geom->is_volume()) && low_visibility_mask != 0) ?
            MTLAccelerationStructureInstanceOptionOpaque :
            MTLAccelerationStructureInstanceOptionNonOpaque;

    /* Set user instance ID to object index */
    uint32_t primitive_offset = 0;
    int currIndex = instance_index++;

    if (geom->is_hair()) {
      /* Build BLAS for curve primitives. */
      Hair *const hair = static_cast<Hair *const>(const_cast<Geometry *>(geom));
      primitive_offset = uint32_t(hair->curve_segment_offset);
    }
    else if (geom->is_mesh() || geom->is_volume()) {
      /* Build BLAS for triangle primitives. */
      Mesh *const mesh = static_cast<Mesh *const>(const_cast<Geometry *>(geom));
      primitive_offset = uint32_t(mesh->prim_offset);
    }
    else if (geom->is_pointcloud()) {
      /* Build BLAS for points primitives. */
      PointCloud *const pointcloud = static_cast<PointCloud *const>(const_cast<Geometry *>(geom));
      primitive_offset = uint32_t(pointcloud->prim_offset);
    }

    /* Bake into the appropriate descriptor */
    if (use_instance_motion) {
      MTLAccelerationStructureMotionInstanceDescriptor *instances =
          (MTLAccelerationStructureMotionInstanceDescriptor *)[instanceBuf contents];
      MTLAccelerationStructureMotionInstanceDescriptor &desc = instances[currIndex];

      desc.accelerationStructureIndex = accel_struct_index;
      desc.userID = primitive_offset;
      desc.mask = mask;
      desc.motionStartTime = 0.0f;
      desc.motionEndTime = 1.0f;
      desc.motionTransformsStartIndex = motion_transform_index;
      desc.motionStartBorderMode = MTLMotionBorderModeVanish;
      desc.motionEndBorderMode = MTLMotionBorderModeVanish;
      desc.intersectionFunctionTableOffset = 0;
      desc.options = instance_options;

      array<DecomposedTransform> decomp(ob->get_motion().size());
      transform_motion_decompose(decomp.data(), ob->get_motion().data(), ob->get_motion().size());

      int key_count = ob->get_motion().size();
      if (key_count) {
        desc.motionTransformsCount = key_count;

#  if defined(MAC_OS_VERSION_15_0)
        if (use_pcmi) {
          for (int i = 0; i < key_count; i++) {
            decomposed_motion_transforms[motion_transform_index++] =
                decomposed_to_component_transform(decomp[i]);
          }
        }
        else
#  endif
        {
          Transform *keys = ob->get_motion().data();
          for (int i = 0; i < key_count; i++) {
            float *t = (float *)&matrix_motion_transforms[motion_transform_index++];
            /* Transpose transform */
            const auto *src = (const float *)&keys[i];
            for (int i = 0; i < 12; i++) {
              t[i] = src[(i / 3) + 4 * (i % 3)];
            }
          }
        }
      }
      else {
        desc.motionTransformsCount = 1;

#  if defined(MAC_OS_VERSION_15_0)
        if (use_pcmi) {
          if (ob->get_geometry()->is_instanced()) {
            DecomposedTransform decomp;
            transform_motion_decompose(&decomp, &ob->get_tfm(), 1);
            decomposed_motion_transforms[motion_transform_index++] =
                decomposed_to_component_transform(decomp);
          }
          else {
            decomposed_motion_transforms[motion_transform_index++] =
                component_transform_make_unit();
          }
        }
        else
#  endif
        {
          float *t = (float *)&matrix_motion_transforms[motion_transform_index++];
          if (ob->get_geometry()->is_instanced()) {
            /* Transpose transform */
            const auto *src = (const float *)&ob->get_tfm();
            for (int i = 0; i < 12; i++) {
              t[i] = src[(i / 3) + 4 * (i % 3)];
            }
          }
          else {
            /* Clear transform to identity matrix */
            t[0] = t[4] = t[8] = 1.0f;
          }
        }
      }
    }
    else {
      MTLAccelerationStructureUserIDInstanceDescriptor *instances =
          (MTLAccelerationStructureUserIDInstanceDescriptor *)[instanceBuf contents];
      MTLAccelerationStructureUserIDInstanceDescriptor &desc = instances[currIndex];

      desc.accelerationStructureIndex = accel_struct_index;
      desc.userID = primitive_offset;
      desc.mask = mask;
      desc.intersectionFunctionTableOffset = 0;
      desc.options = instance_options;

      float *t = (float *)&desc.transformationMatrix;
      if (ob->get_geometry()->is_instanced()) {
        /* Transpose transform */
        const auto *src = (const float *)&ob->get_tfm();
        for (int i = 0; i < 12; i++) {
          t[i] = src[(i / 3) + 4 * (i % 3)];
        }
      }
      else {
        /* Clear transform to identity matrix */
        t[0] = t[4] = t[8] = 1.0f;
      }
    }
  }

  if (use_instance_motion) {
    BVH_status(
        "Building motion TLAS      | %7d instances | %7d motion instances | %7d motion "
        "transforms",
        (int)num_instances,
        (int)num_motion_instances,
        (int)num_motion_transforms);
  }
  else {
    BVH_status("Building TLAS      | %7d instances", (int)num_instances);
  }

  MTLInstanceAccelerationStructureDescriptor *accelDesc =
      [MTLInstanceAccelerationStructureDescriptor descriptor];
  accelDesc.instanceCount = num_instances;
  accelDesc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeUserID;
  accelDesc.instanceDescriptorBuffer = instanceBuf;
  accelDesc.instanceDescriptorBufferOffset = 0;
  accelDesc.instanceDescriptorStride = instance_size;
  accelDesc.instancedAccelerationStructures = all_blas;

  if (use_instance_motion) {
    accelDesc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeMotion;
    accelDesc.motionTransformBuffer = motion_transforms_buf;
    accelDesc.motionTransformCount = num_motion_transforms;
#  if defined(MAC_OS_VERSION_15_0)
    if (@available(macos 15.0, *)) {
      accelDesc.motionTransformStride = 0;
      accelDesc.motionTransformType = use_pcmi ? MTLTransformTypeComponent :
                                                 MTLTransformTypePackedFloat4x3;
    }
#  endif
  }

  if (extended_limits) {
    accelDesc.usage |= MTLAccelerationStructureUsageExtendedLimits;
  }
  if (!use_fast_trace_bvh) {
    accelDesc.usage |= (MTLAccelerationStructureUsageRefit |
                        MTLAccelerationStructureUsagePreferFastBuild);
  }
  else if (@available(macos 26.0, *)) {
    accelDesc.usage |= MTLAccelerationStructureUsagePreferFastIntersection;
  }

  MTLAccelerationStructureSizes accelSizes = [mtl_device
      accelerationStructureSizesWithDescriptor:accelDesc];
  id<MTLAccelerationStructure> accel = [mtl_device
      newAccelerationStructureWithSize:accelSizes.accelerationStructureSize];
  const NSUInteger scratch_size = refit ? accelSizes.refitScratchBufferSize :
                                          accelSizes.buildScratchBufferSize;
  id<MTLBuffer> scratchBuf = (scratch_size > 0) ?
                                 [mtl_device newBufferWithLength:scratch_size
                                                         options:MTLResourceStorageModePrivate] :
                                 nil;
  if (!accel || (scratch_size > 0 && !scratchBuf)) {
    [accel release];
    [scratchBuf release];
    if (motion_transforms_buf) {
      [motion_transforms_buf release];
    }
    [instanceBuf release];
    const string err = "Failed to allocate Metal TLAS acceleration structure or scratch buffer";
    if (device) {
      device->set_error(err);
    }
    progress.set_error(err);
    return false;
  }
  id<MTLCommandBuffer> accelCommands = [queue commandBuffer];
  id<MTLAccelerationStructureCommandEncoder> accelEnc =
      accelCommands ? [accelCommands accelerationStructureCommandEncoder] : nil;
  if (!accelCommands || !accelEnc) {
    [accel release];
    [scratchBuf release];
    if (motion_transforms_buf) {
      [motion_transforms_buf release];
    }
    [instanceBuf release];
    const string err = "Failed to create Metal command buffer/encoder for TLAS build";
    if (device) {
      device->set_error(err);
    }
    progress.set_error(err);
    return false;
  }
  if (refit) {
    [accelEnc refitAccelerationStructure:accel_struct
                              descriptor:accelDesc
                             destination:accel
                           scratchBuffer:scratchBuf
                     scratchBufferOffset:0];
  }
  else {
    [accelEnc buildAccelerationStructure:accel
                              descriptor:accelDesc
                           scratchBuffer:scratchBuf
                     scratchBufferOffset:0];
  }
  [accelEnc endEncoding];
  [accelCommands commit];
  [accelCommands waitUntilCompleted];
  const bool ok = (accelCommands.status == MTLCommandBufferStatusCompleted &&
                   accelCommands.error == nil);

  const bool keep_tlas_cache = (!use_instance_motion && !use_fast_trace_bvh && num_instances > 0 &&
                                ok);
  if (motion_transforms_buf) {
    [motion_transforms_buf release];
  }
  if (!keep_tlas_cache) {
    [instanceBuf release];
    [scratchBuf release];
  }

  if (!ok) {
    const string err = string_printf("TLAS build failed (status=%ld)", (long)accelCommands.status);
    metal_printf("%s", err.c_str());
    [accel release];
    if (device) {
      device->set_error(err);
    }
    progress.set_error(err);
    return false;
  }

  /* Cache top and bottom-level acceleration structs */
  set_accel_struct(accel);

  unique_blas_array.clear();
  unique_blas_array.reserve(all_blas.count);
  [all_blas enumerateObjectsUsingBlock:^(id<MTLAccelerationStructure> blas, NSUInteger, BOOL *) {
    unique_blas_array.push_back(blas);
  }];

  if (keep_tlas_cache) {
    tlas_instance_buf_ = instanceBuf;
    tlas_scratch_buf_ = scratchBuf;
    tlas_all_blas_ = [all_blas retain];
    tlas_ring_[0] = [accel retain];
    tlas_ring_[1] = nil;
    tlas_ring_index_ = 0;
    tlas_ring_size_[0] = accelSizes.accelerationStructureSize;
    tlas_ring_size_[1] = 0;
    tlas_extended_limits_ = extended_limits;
    tlas_meta_.clear();
    tlas_meta_.reserve(num_instances);
    const MTLAccelerationStructureUserIDInstanceDescriptor *instances =
        (const MTLAccelerationStructureUserIDInstanceDescriptor *)[instanceBuf contents];
    uint32_t idx = 0;
    for (Object *ob : objects) {
      const Geometry *geom = ob->get_geometry();
      const BVHMetal *blas = static_cast<const BVHMetal *>(geom->bvh.get());
      id<MTLAccelerationStructure> blas_as = (blas && blas->accel_struct && ob->is_traceable()) ?
                                                 blas->accel_struct :
                                                 null_BLAS;
      const MTLAccelerationStructureUserIDInstanceDescriptor &desc = instances[idx];
      TLASInstanceMeta meta;
      meta.blas = blas_as;
      meta.accel_struct_index = desc.accelerationStructureIndex;
      meta.user_id = desc.userID;
      meta.mask = desc.mask;
      meta.options = uint32_t(desc.options);
      meta.is_instanced = geom->is_instanced();
      meta.tfm = meta.is_instanced ? ob->get_tfm() : transform_identity();
      tlas_meta_.push_back(meta);
      idx++;
    }
  }

  return true;
}

bool BVHMetal::build(Progress &progress,
                     id<MTLDevice> mtl_device,
                     id<MTLCommandQueue> queue,
                     bool refit)
{
  {
    thread_scoped_lock lock(build_owner->mutex);
    build_owner->failed = false;
    build_owner->error_msg.clear();
  }

  if (refit) {
    /* It isn't valid to refit a non-existent BVH, or one which wasn't constructed as dynamic.
     * In such cases, assert in development but try to recover in the wild. */
    if (params.bvh_type != BVH_TYPE_DYNAMIC) {
      assert(!"Can't refit static Metal BVH");
      refit = false;
    }
    else if (!accel_struct) {
      /* It is possible that the acceleration structure does not exist here: for example, when
       * new points were added to a previously empty geometry. */
      refit = false;
    }
  }

  if (!refit) {
    set_accel_struct(nil);
  }

  if (!support_refit_blas()) {
    refit = false;
  }

  @autoreleasepool {
    if (!params.top_level) {
      return build_BLAS(progress, mtl_device, queue, refit);
    }
    return build_TLAS(progress, mtl_device, queue, refit);
  }
}

CCL_NAMESPACE_END

#endif /* WITH_METAL */
