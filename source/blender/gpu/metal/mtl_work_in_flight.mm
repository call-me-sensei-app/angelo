/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include "mtl_work_in_flight.hh"

namespace blender::gpu {

MTLWorkInFlight::MTLWorkInFlight(unsigned int max_in_flight)
{
  BLI_assert(max_in_flight > 0);
  in_flight_cmd_bufs_.resize(std::max(1u, max_in_flight), nil);
}

MTLWorkInFlight::~MTLWorkInFlight()
{
  this->reset();
}

void MTLWorkInFlight::reset()
{
  for (id<MTLCommandBuffer> &cmd_buf : in_flight_cmd_bufs_) {
    if (cmd_buf != nil) {
      [cmd_buf release];
      cmd_buf = nil;
    }
  }
  work_index_ = 0;
}

void MTLWorkInFlight::begin_work()
{
  id<MTLCommandBuffer> prev_cmd_buf = in_flight_cmd_bufs_[work_index_];
  if (prev_cmd_buf != nil) {
    /* Wait directly on the committed command buffer instead of polling a shared event with
     * 1ms sleep intervals. */
    [prev_cmd_buf waitUntilCompleted];
    [prev_cmd_buf release];
    in_flight_cmd_bufs_[work_index_] = nil;
  }
}

void MTLWorkInFlight::end_work()
{
  /* Flush the sample's command buffer and retain a reference to pace in-flight work without
   * encoding MTLSharedEvent signals (avoids encoder breaks and AGXMetalG17X event hazards). */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);
  ctx->flush();
  id<MTLCommandBuffer> cmd_buf = ctx->main_command_buffer.get_last_submitted_command_buffer();
  if (cmd_buf != nil) {
    [cmd_buf retain];
  }
  if (in_flight_cmd_bufs_[work_index_] != nil) {
    [in_flight_cmd_bufs_[work_index_] release];
  }
  in_flight_cmd_bufs_[work_index_] = cmd_buf;
  work_index_ = (work_index_ + 1) % in_flight_cmd_bufs_.size();
}

}  // namespace blender::gpu
