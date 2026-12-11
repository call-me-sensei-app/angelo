/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef WITH_OPTIX

#  include "device/cuda/queue.h"

CCL_NAMESPACE_BEGIN

class OptiXDevice;
struct KernelParamsOptiX;

/* Base class for CUDA queues. */
class OptiXDeviceQueue : public CUDADeviceQueue {
 public:
  OptiXDeviceQueue(OptiXDevice *device);
  ~OptiXDeviceQueue() override;

  void init_execution() override;

  bool enqueue(DeviceKernel kernel,
               const int work_size,
               const DeviceKernelArguments &args) override;

 private:
  static constexpr int LAUNCH_PARAMS_RING_SIZE = 16;

  CUdeviceptr launch_params_ring_dev_ = 0;
  KernelParamsOptiX *launch_params_ring_host_ = nullptr;
  CUevent launch_params_events_[LAUNCH_PARAMS_RING_SIZE] = {};
  bool launch_params_event_recorded_[LAUNCH_PARAMS_RING_SIZE] = {};
  uint64_t launch_params_slot_version_[LAUNCH_PARAMS_RING_SIZE] = {};
  int launch_params_ring_index_ = 0;

  bool ensure_launch_params_ring();
};

CCL_NAMESPACE_END

#endif /* WITH_OPTIX */
