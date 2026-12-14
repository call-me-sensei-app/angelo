/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef WITH_METAL

#  include "bvh/bvh.h"
#  include "device/device.h"
#  include "device/metal/bvh.h"
#  include "device/metal/device.h"
#  include "device/metal/kernel.h"
#  include "device/metal/queue.h"
#  include "device/metal/util.h"

#  include <Metal/Metal.h>
#  include <atomic>

CCL_NAMESPACE_BEGIN

class DeviceQueue;
struct MetalKernelSource;

class MetalDevice : public Device {
 public:
  id<MTLDevice> mtlDevice = nil;
  id<MTLLibrary> mtlLibrary[PSO_NUM] = {nil};
  id<MTLCommandQueue> mtlComputeCommandQueue = nil;
  id<MTLCommandQueue> mtlGeneralCommandQueue = nil;
  id<MTLCounterSampleBuffer> mtlCounterSampleBuffer = nil;
  std::shared_ptr<const MetalKernelSource> source[PSO_NUM];
  string kernels_md5[PSO_NUM];
  string library_source_md5[PSO_NUM];
  mutable string dispatched_compile_md5[PSO_NUM];
  std::shared_ptr<const MetalKernelSnapshot> kernel_snapshot[PSO_NUM];
  bool specialization_dispatched = false;
  uint64_t specialization_requested_gen = 0;
  uint64_t specialization_completed_gen = 0;
  int specialization_requested_max_level = int(PSO_GENERIC);

  bool capture_enabled = false;

  /* Argument buffer for static data. */
  id<MTLBuffer> launch_params_buffer = nil;
  KernelParamsMetal *launch_params = nullptr;

  /* MetalRT members ---------------------------------- */
  bool use_metalrt = false;
  bool use_metalrt_extended_limits = false;
  bool motion_blur = false;
  bool use_pcmi = false;

  id<MTLBuffer> blas_buffer = nil;

  API_AVAILABLE(macos(11.0))
  vector<id<MTLAccelerationStructure>> unique_blas_array;

  API_AVAILABLE(macos(11.0))
  vector<id<MTLAccelerationStructure>> blas_array;

  API_AVAILABLE(macos(11.0))
  id<MTLAccelerationStructure> accel_struct = nil;

  std::atomic<uint64_t> blas_epoch_{1};
  uint64_t synced_blas_epoch_ = 0;

  /* Tiny compute pipeline for clearing small device buffers inline inside an active compute
   * encoder without tearing it down for a Blit encoder round-trip. */
  id<MTLComputePipelineState> zero_u32_pso_ = nil;
  std::once_flag zero_u32_pso_once_;
  id<MTLComputePipelineState> get_zero_u32_pso();

  /* Residency sets -----------------------------------*/
  void prepare_residency();
  void metal_mem_alloc(id<MTLResource> allocation);
  void metal_mem_free(id<MTLResource> allocation);

  /* For externally-owned resources (e.g. graphics interop buffers) which need to be resident for
   * kernels to access them, but shouldn't be included in our stats. */
  void add_to_residency_set(id<MTLResource> allocation);
  void remove_from_residency_set(id<MTLResource> allocation);

  bool mtlResidencySet_enabled = false;
#  if defined(MAC_OS_VERSION_15_0)
  API_AVAILABLE(macos(15.0), ios(18.0))
  id<MTLResidencySet> mtlResidencySet = nil;
  std::atomic<bool> mtlResidencySet_dirty{false};
  /* Guards mtlResidencySet mutations (may be reached from multiple threads). */
  std::mutex mtlResidencySet_mutex;
#  endif

  std::atomic<uint64_t> md5_generation{0};

  uint64_t kernel_features = 0;
  bool using_nanovdb = false;
  int max_threads_per_threadgroup;

  int mtlDevId = 0;
  std::atomic<bool> has_error{false};
  std::atomic<bool> cancelled_{false};
  std::mutex error_mutex_;

  struct MetalMem {
    device_memory *mem = nullptr;
    int pointer_index = -1;
    id<MTLBuffer> mtlBuffer = nil;
    id<MTLTexture> mtlTexture = nil;
    uint64_t offset = 0;
    uint64_t size = 0;
    void *hostPtr = nullptr;
  };
  using MetalMemMap = map<device_memory *, unique_ptr<MetalMem>>;
  MetalMemMap metal_mem_map;
  std::vector<id<MTLResource>> delayed_free_list;
  std::recursive_mutex metal_mem_map_mutex;

  /* Bindless Textures */
  bool is_texture(const KernelImageInfo &info);
  device_vector<KernelImageInfo> image_info;
  id<MTLBuffer> image_bindings = nil;
  std::vector<id<MTLResource>> image_info_id_map;
  std::atomic<uint64_t> image_info_epoch_{1};
  uint64_t synced_image_info_epoch_ = 0;

  MetalPipelineType kernel_specialization_level = PSO_GENERIC;

  int device_id = 0;

  static thread_mutex existing_devices_mutex;
  static std::map<int, MetalDevice *> active_device_ids;

  static bool is_device_cancelled(const int device_id);
  static bool has_any_active_device(const std::vector<int> &device_ids);
  static void report_kernel_compile_error(const std::vector<int> &device_ids,
                                          MetalPipelineType pso_type,
                                          const string &kernels_md5,
                                          const string &error);

  static MetalDevice *get_device_by_ID(const int device_idID,
                                       thread_scoped_lock &existing_devices_mutex_lock);

  bool is_cancelled() const
  {
    return cancelled_.load(std::memory_order_acquire);
  }

  std::shared_ptr<const MetalKernelSnapshot> get_kernel_snapshot(
      MetalPipelineType pso_type) const;

  const string &error_message() override;

  bool is_ready(string &status) const override;
  void wait_ready(int timeout_ms) const override;

  void cancel() override;

  BVHLayoutMask get_bvh_layout_mask(uint64_t kernel_features) const override;

  void set_error(const string &error) override;

  MetalDevice(const DeviceInfo &info, Stats &stats, Profiler &profiler, bool headless);

  ~MetalDevice() override;

  bool support_device(uint64_t kernel_features);

  bool check_peer_access(Device *peer_device) override;

  bool use_adaptive_compilation();

  bool use_local_atomic_sort() const;

  string preprocess_source(MetalPipelineType pso_type,
                           uint64_t kernel_features,
                           string *source = nullptr);

  void refresh_source_and_kernels_md5(MetalPipelineType pso_type,
                                      const KernelData *data_override = nullptr);

  bool load_kernels(uint64_t kernel_features) override;

  void load_image_info();

  void erase_allocation(device_memory &mem);

  bool should_use_graphics_interop(const GraphicsInteropDevice &interop_device,
                                   const bool log) override;

  void *get_native_buffer(device_ptr ptr) override;

  unique_ptr<DeviceQueue> gpu_queue_create() override;

  void build_bvh(BVH *bvh, Progress &progress, bool refit) override;

  bool set_bvh_limits(size_t instance_count, size_t max_prim_count) override;

  void optimize_for_scene(Scene *scene) override;

  static void compile_and_load(const int device_id,
                               MetalPipelineType pso_type,
                               bool *async_tracked = nullptr);

  /* ------------------------------------------------------------------ */
  /* low-level memory management */

  bool max_working_set_exceeded(const size_t safety_margin = 8 * 1024 * 1024) const;

  MetalMem *generic_alloc(device_memory &mem);

  void generic_copy_to(device_memory &mem);

  void generic_free(device_memory &mem);

  void mem_alloc(device_memory &mem) override;

  void mem_copy_to(device_memory &mem) override;

  void mem_move_to_host(device_memory &mem) override;

  void mem_copy_from(device_memory &mem)
  {
    mem_copy_from(mem, -1, -1, -1, -1);
  }
  void mem_copy_from(
      device_memory &mem, const size_t y, size_t w, const size_t h, size_t elem) override;

  void mem_or_from_device(device_memory &mem) override;

  void mem_zero(device_memory &mem) override;

  void mem_free(device_memory &mem) override;

  device_ptr mem_alloc_sub_ptr(device_memory &mem, const size_t offset, size_t /*size*/) override;

  void const_copy_to(const char *name, void *host, const size_t size) override;

  void global_alloc(device_memory &mem);
  void global_free(device_memory &mem);

  void image_alloc(device_image &mem);
  void image_alloc_as_buffer(device_image &mem);
  void image_copy_to(device_image &mem);
  void image_free(device_image &mem);

  void flush_delayed_free_list();

  void free_bvh();

  void update_bvh(BVHMetal *bvh_metal);
};

CCL_NAMESPACE_END

#endif
