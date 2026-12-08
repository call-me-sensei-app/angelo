/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include <algorithm>

#include "BLI_assert.hh"

#include "GPU_work_in_flight.hh"

#include "gpu_backend.hh"

namespace blender::gpu {

using namespace blender::gpu;

WorkInFlightPtr WorkInFlight::create(uint max_in_flight)
{
  BLI_assert(max_in_flight > 0);
  max_in_flight = std::max(max_in_flight, 1u);
  return WorkInFlightPtr(GPUBackend::get()->work_in_flight_alloc(max_in_flight));
}

void WorkInFlightDeleter::operator()(WorkInFlight *work_in_flight)
{
  delete work_in_flight;
}

}  // namespace blender::gpu
