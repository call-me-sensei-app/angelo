/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef WITH_METAL

#  include "bvh/bvh.h"
#  include "bvh/params.h"
#  include "device/memory.h"

#  include <Metal/Metal.h>

#  include <memory>

#  include "util/thread.h"

CCL_NAMESPACE_BEGIN

class BVHMetal : public BVH {
 public:
  API_AVAILABLE(macos(11.0))
  id<MTLAccelerationStructure> accel_struct = nil;

  API_AVAILABLE(macos(11.0))
  id<MTLAccelerationStructure> null_BLAS = nil;

  API_AVAILABLE(macos(11.0))
  vector<id<MTLAccelerationStructure>> blas_array;

  API_AVAILABLE(macos(11.0))
  vector<id<MTLAccelerationStructure>> unique_blas_array;

  Device *device = nullptr;

  bool motion_blur = false;

  /* Per-component Motion Interpolation in macOS 15. */
  bool use_pcmi = false;

  bool extended_limits = false;

  /* Wave 2 persistent TLAS refit cache: keeps instance buffer, scratch buffer, BLAS array,
   * and ping-pong TLAS structures alive across dynamic transform edits so TLAS refit avoids
   * all per-edit GPU allocations and MetalDevice::update_bvh avoids residency-set churn. */
  bool last_tlas_refit_same_blases = false;

  struct TLASInstanceMeta {
    id<MTLAccelerationStructure> blas = nil;
    uint32_t accel_struct_index = 0;
    uint32_t user_id = 0;
    uint32_t mask = 0;
    uint32_t options = 0;
    bool is_instanced = false;
    Transform tfm = transform_identity();
  };

  API_AVAILABLE(macos(11.0))
  id<MTLBuffer> tlas_instance_buf_ = nil;
  API_AVAILABLE(macos(11.0))
  id<MTLBuffer> tlas_scratch_buf_ = nil;
  NSMutableArray *tlas_all_blas_ = nil;
  API_AVAILABLE(macos(11.0))
  id<MTLAccelerationStructure> tlas_ring_[2] = {nil, nil};
  int tlas_ring_index_ = 0;
  NSUInteger tlas_ring_size_[2] = {0, 0};
  bool tlas_extended_limits_ = false;
  vector<TLASInstanceMeta> tlas_meta_;

  void release_tlas_cache();

  bool build(Progress &progress, id<MTLDevice> device, id<MTLCommandQueue> queue, bool refit);

  BVHMetal(const BVHParams &params,
           const vector<Geometry *> &geometry,
           const vector<Object *> &objects,
           Device *device);
  ~BVHMetal() override;

  bool build_BLAS(Progress &progress, id<MTLDevice> device, id<MTLCommandQueue> queue, bool refit);
  bool build_BLAS_mesh(Progress &progress,
                       id<MTLDevice> device,
                       id<MTLCommandQueue> queue,
                       Geometry *const geom,
                       bool refit);
  bool build_BLAS_hair(Progress &progress,
                       id<MTLDevice> device,
                       id<MTLCommandQueue> queue,
                       Geometry *const geom,
                       bool refit);
  bool build_BLAS_pointcloud(Progress &progress,
                             id<MTLDevice> device,
                             id<MTLCommandQueue> queue,
                             Geometry *const geom,
                             bool refit);
  bool build_TLAS(Progress &progress, id<MTLDevice> device, id<MTLCommandQueue> queue, bool refit);

  API_AVAILABLE(macos(11.0))
  void set_accel_struct(id<MTLAccelerationStructure> new_accel_struct);

  /* What a build's completion handler writes its result through. A cancelled session can free this BVH
   * while its build is still on the GPU; the destructor clears `bvh` under the lock, and the handler then
   * releases the result instead of writing into freed memory. */
  struct BuildOwner {
    thread_mutex mutex;
    BVHMetal *bvh = nullptr;
    bool failed = false;
    string error_msg;
  };
  std::shared_ptr<BuildOwner> build_owner;
};

CCL_NAMESPACE_END

#endif /* WITH_METAL */
