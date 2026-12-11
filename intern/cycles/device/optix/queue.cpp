/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_OPTIX

#  include <cstring>

#  include "device/optix/queue.h"
#  include "device/optix/device_impl.h"

#  define __KERNEL_OPTIX__
#  include "kernel/device/optix/globals.h"

CCL_NAMESPACE_BEGIN

/* CUDADeviceQueue */

OptiXDeviceQueue::OptiXDeviceQueue(OptiXDevice *device) : CUDADeviceQueue(device) {}

OptiXDeviceQueue::~OptiXDeviceQueue()
{
  if (cuda_device_->cuContext &&
      (launch_params_ring_dev_ != 0 || launch_params_ring_host_ != nullptr))
  {
    const CUDAContextScope scope(cuda_device_);
    if (cuda_stream_ != nullptr) {
      cuStreamSynchronize(cuda_stream_);
    }
    for (int i = 0; i < LAUNCH_PARAMS_RING_SIZE; ++i) {
      if (launch_params_events_[i] != nullptr) {
        cuEventDestroy(launch_params_events_[i]);
        launch_params_events_[i] = nullptr;
      }
    }
    if (launch_params_ring_dev_ != 0) {
      cuMemFree(launch_params_ring_dev_);
      launch_params_ring_dev_ = 0;
    }
    if (launch_params_ring_host_ != nullptr) {
      cuMemFreeHost(launch_params_ring_host_);
      launch_params_ring_host_ = nullptr;
    }
  }
}

bool OptiXDeviceQueue::ensure_launch_params_ring()
{
  if (launch_params_ring_dev_ != 0 && launch_params_ring_host_ != nullptr) {
    return true;
  }

  const size_t ring_bytes = sizeof(KernelParamsOptiX) * LAUNCH_PARAMS_RING_SIZE;
  if (launch_params_ring_dev_ == 0) {
    cuda_device_assert(cuda_device_, cuMemAlloc(&launch_params_ring_dev_, ring_bytes));
  }
  if (launch_params_ring_host_ == nullptr) {
    cuda_device_assert(cuda_device_,
                       cuMemHostAlloc((void **)&launch_params_ring_host_,
                                      ring_bytes,
                                      CU_MEMHOSTALLOC_PORTABLE));
  }
  if (cuda_device_->have_error() || launch_params_ring_dev_ == 0 ||
      launch_params_ring_host_ == nullptr)
  {
    return false;
  }
  memset(launch_params_ring_host_, 0, ring_bytes);

  for (int i = 0; i < LAUNCH_PARAMS_RING_SIZE; ++i) {
    if (launch_params_events_[i] == nullptr) {
      cuda_device_assert(cuda_device_,
                         cuEventCreate(&launch_params_events_[i], CU_EVENT_DISABLE_TIMING));
    }
    launch_params_event_recorded_[i] = false;
    launch_params_slot_version_[i] = 0;
  }

  return !cuda_device_->have_error();
}

void OptiXDeviceQueue::init_execution()
{
  CUDADeviceQueue::init_execution();
}

static bool is_optix_specific_kernel(DeviceKernel kernel, bool osl_shading, bool osl_camera)
{
#  ifdef WITH_OSL
  /* OSL uses direct callables to execute, so shading needs to be done in OptiX if OSL is used. */
  if (osl_shading && device_kernel_has_shading(kernel)) {
    return true;
  }
  if (osl_camera && kernel == DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA) {
    return true;
  }
#  else
  (void)osl_shading;
  (void)osl_camera;
#  endif

  return device_kernel_has_intersection(kernel);
}

bool OptiXDeviceQueue::enqueue(DeviceKernel kernel,
                               const int work_size,
                               const DeviceKernelArguments &args)
{
  OptiXDevice *const optix_device = static_cast<OptiXDevice *>(cuda_device_);

#  ifdef WITH_OSL
  const OSLGlobals *og = static_cast<const OSLGlobals *>(optix_device->get_cpu_osl_memory());
  const bool osl_shading = og->use_shading;
  const bool osl_camera = og->use_camera;
#  else
  const bool osl_shading = false;
  const bool osl_camera = false;
#  endif

  if (!is_optix_specific_kernel(kernel, osl_shading, osl_camera)) {
    return CUDADeviceQueue::enqueue(kernel, work_size, args);
  }

  if (cuda_device_->have_error()) {
    return false;
  }

  debug_enqueue_begin(kernel, work_size);

  const CUDAContextScope scope(cuda_device_);

  if (!ensure_launch_params_ring()) {
    return false;
  }

  const device_ptr sbt_data_ptr = optix_device->sbt_data.device_pointer;

  /* Advance the per-queue launch-parameter ring buffer. We only wait on the oldest slot's
   * completion event (16 launches ago), avoiding per-launch cuStreamSynchronize stalls. */
  const int slot = launch_params_ring_index_;
  launch_params_ring_index_ = (launch_params_ring_index_ + 1) % LAUNCH_PARAMS_RING_SIZE;

  if (launch_params_event_recorded_[slot]) {
    cuda_device_assert(cuda_device_, cuEventSynchronize(launch_params_events_[slot]));
  }

  KernelParamsOptiX &slot_host = launch_params_ring_host_[slot];
  bool need_full_copy = false;
  {
    thread_scoped_lock lock(optix_device->launch_params_mutex_);
    if (launch_params_slot_version_[slot] != optix_device->launch_params_version_) {
      memcpy(&slot_host, optix_device->launch_params_host_.get(), sizeof(KernelParamsOptiX));
      launch_params_slot_version_[slot] = optix_device->launch_params_version_;
      need_full_copy = true;
    }
  }

  static_assert(offsetof(KernelParamsOptiX, max_tile_work_size) + sizeof(int) <=
                    offsetof(KernelParamsOptiX, data),
                "All per-launch arguments must precede KernelParamsOptiX::data");

  auto set_launch_param = [&](size_t offset, size_t size, int arg) {
    memcpy(reinterpret_cast<char *>(&slot_host) + offset, args.values[arg], size);
  };

  set_launch_param(offsetof(KernelParamsOptiX, path_index_array), sizeof(device_ptr), 0);

  if (kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST ||
      kernel == DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW ||
      device_kernel_has_shading(kernel))
  {
    set_launch_param(offsetof(KernelParamsOptiX, render_buffer), sizeof(device_ptr), 1);
  }
  if (kernel == DEVICE_KERNEL_SHADER_EVAL_DISPLACE ||
      kernel == DEVICE_KERNEL_SHADER_EVAL_BACKGROUND ||
      kernel == DEVICE_KERNEL_SHADER_EVAL_CURVE_SHADOW_TRANSPARENCY ||
      kernel == DEVICE_KERNEL_SHADER_EVAL_VOLUME_DENSITY)
  {
    set_launch_param(offsetof(KernelParamsOptiX, shader_eval_cache_miss), sizeof(device_ptr), 2);
    set_launch_param(offsetof(KernelParamsOptiX, shader_eval_offset), sizeof(int32_t), 3);
  }

  if (kernel == DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA) {
    set_launch_param(offsetof(KernelParamsOptiX, num_tiles), sizeof(int32_t), 1);
    set_launch_param(offsetof(KernelParamsOptiX, render_buffer), sizeof(device_ptr), 2);
    set_launch_param(offsetof(KernelParamsOptiX, max_tile_work_size), sizeof(int32_t), 3);
  }

  /* Single async DMA from pinned host memory: copy full params only when scene constants
   * changed, otherwise only the small per-launch argument header before KernelData. */
  const CUdeviceptr launch_params_ptr = launch_params_ring_dev_ +
                                        static_cast<size_t>(slot) * sizeof(KernelParamsOptiX);
  const size_t copy_size = need_full_copy ? sizeof(KernelParamsOptiX) :
                                            offsetof(KernelParamsOptiX, data);
  cuda_device_assert(
      cuda_device_, cuMemcpyHtoDAsync(launch_params_ptr, &slot_host, copy_size, cuda_stream_));

  OptixPipeline pipeline = nullptr;
  OptixShaderBindingTable sbt_params = {};

  switch (kernel) {
    case DEVICE_KERNEL_INTEGRATOR_SHADE_BACKGROUND:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_BACKGROUND * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_LIGHT_NEE:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_LIGHT_NEE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_LIGHT_FORWARD:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_LIGHT_FORWARD * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_SURFACE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_SURFACE_RAYTRACE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_MNEE:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INTERSECT_MNEE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_VOLUME:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_VOLUME * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_VOLUME_RAY_MARCHING:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr +
                                PG_RGEN_SHADE_VOLUME_RAY_MARCHING * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_SHADOW * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_SHADE_DEDICATED_LIGHT:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_SHADE_DEDICATED_LIGHT * sizeof(SbtRecord);
      break;

    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_CLOSEST:
      pipeline = optix_device->pipelines[PIP_INTERSECT];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INTERSECT_CLOSEST * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW:
      pipeline = optix_device->pipelines[PIP_INTERSECT];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INTERSECT_SHADOW * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_SUBSURFACE:
      pipeline = optix_device->pipelines[PIP_INTERSECT];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INTERSECT_SUBSURFACE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_VOLUME_STACK:
      pipeline = optix_device->pipelines[PIP_INTERSECT];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INTERSECT_VOLUME_STACK * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_INTEGRATOR_INTERSECT_DEDICATED_LIGHT:
      pipeline = optix_device->pipelines[PIP_INTERSECT];
      sbt_params.raygenRecord = sbt_data_ptr +
                                PG_RGEN_INTERSECT_DEDICATED_LIGHT * sizeof(SbtRecord);
      break;

    case DEVICE_KERNEL_SHADER_EVAL_DISPLACE:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_EVAL_DISPLACE * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_SHADER_EVAL_BACKGROUND:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_EVAL_BACKGROUND * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_SHADER_EVAL_CURVE_SHADOW_TRANSPARENCY:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr +
                                PG_RGEN_EVAL_CURVE_SHADOW_TRANSPARENCY * sizeof(SbtRecord);
      break;
    case DEVICE_KERNEL_SHADER_EVAL_VOLUME_DENSITY:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_EVAL_VOLUME_DENSITY * sizeof(SbtRecord);
      break;

    case DEVICE_KERNEL_INTEGRATOR_INIT_FROM_CAMERA:
      pipeline = optix_device->pipelines[PIP_SHADE];
      sbt_params.raygenRecord = sbt_data_ptr + PG_RGEN_INIT_FROM_CAMERA * sizeof(SbtRecord);
      break;

    default:
      LOG_ERROR << "Invalid kernel " << device_kernel_as_string(kernel)
                << " is attempted to be enqueued.";
      return false;
  }

  sbt_params.missRecordBase = sbt_data_ptr + MISS_PROGRAM_GROUP_OFFSET * sizeof(SbtRecord);
  sbt_params.missRecordStrideInBytes = sizeof(SbtRecord);
  sbt_params.missRecordCount = NUM_MISS_PROGRAM_GROUPS;
  sbt_params.hitgroupRecordBase = sbt_data_ptr + HIT_PROGAM_GROUP_OFFSET * sizeof(SbtRecord);
  sbt_params.hitgroupRecordStrideInBytes = sizeof(SbtRecord);
  sbt_params.hitgroupRecordCount = NUM_HIT_PROGRAM_GROUPS;
  sbt_params.callablesRecordBase = sbt_data_ptr + CALLABLE_PROGRAM_GROUPS_BASE * sizeof(SbtRecord);
  sbt_params.callablesRecordCount = NUM_CALLABLE_PROGRAM_GROUPS;
  sbt_params.callablesRecordStrideInBytes = sizeof(SbtRecord);

#  ifdef WITH_OSL
  if (osl_shading || osl_camera) {
    sbt_params.callablesRecordCount += static_cast<unsigned int>(optix_device->osl_groups.size());
  }
#  endif

  /* Launch the ray generation program. */
  optix_device_assert(optix_device,
                      optixLaunch(pipeline,
                                  cuda_stream_,
                                  launch_params_ptr,
                                  sizeof(KernelParamsOptiX),
                                  &sbt_params,
                                  work_size,
                                  1,
                                  1));

  cuda_device_assert(cuda_device_, cuEventRecord(launch_params_events_[slot], cuda_stream_));
  launch_params_event_recorded_[slot] = true;

  debug_enqueue_end();

  return !(optix_device->have_error());
}

CCL_NAMESPACE_END

#endif /* WITH_OPTIX */
