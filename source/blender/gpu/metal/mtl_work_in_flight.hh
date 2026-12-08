/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include "BLI_utility_mixins.hh"

#include "GPU_work_in_flight.hh"

#include "gpu_context_private.hh"

#include "mtl_context.hh"

namespace blender::gpu {

class MTLWorkInFlight : public WorkInFlight, NonCopyable, NonMovable {
  size_t work_index_ = 0;
  Vector<id<MTLCommandBuffer>> in_flight_cmd_bufs_;

 public:
  MTLWorkInFlight(unsigned int max_in_flight);
  ~MTLWorkInFlight() override;

  void reset() override;
  void begin_work() override;
  void end_work() override;
};

}  // namespace blender::gpu
