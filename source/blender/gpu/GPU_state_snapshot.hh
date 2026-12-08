/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 *
 * The GPU state a draw callback could leave changed for everything drawn after it in the same window: the whole
 * pipeline state (the write mask, blending, face culling, depth and stencil tests, stencil masks, line width,
 * point size, ...) and the frame-buffer's scissor rectangle, test and viewport. Captured before a
 * Python draw callback and restored after it (bpy_rna_callback.cc), so a callback that leaks state (a scissor
 * left on, colour writes left off) cannot hide Blender's later native drawing, such as a popup's live buttons or a
 * stereo eye's composition, or another callback's surface.
 */

#pragma once

#include "GPU_state.hh"

namespace blender {

namespace gpu {
class FrameBuffer;
}

struct GPUDrawState {
  /** False without a GPU context or an active frame-buffer: nothing to restore. */
  bool valid = false;
  /** The frame-buffer the scissor and viewport belong to; they are restored only while it is still bound. */
  blender::gpu::FrameBuffer *framebuffer = nullptr;
  int scissor[4] = {0, 0, 0, 0};
  int viewport[4] = {0, 0, 0, 0};
  bool scissor_test = false;
  /** The state manager's own pipeline state (#GPUState, one word) and its mutable part (#GPUStateMutable, two
   * words), copied whole so every bit comes back, including any state added later. */
  uint64_t pipeline = 0;
  uint64_t pipeline_mutable[2] = {0, 0};
};

/** The current draw state (see #GPUDrawState). */
GPUDrawState GPU_draw_state_capture();
/** Put back what #GPU_draw_state_capture read: the pipeline state always (context state; the state manager applies
 * it at the next draw), the scissor and viewport while the same frame-buffer is bound (frame-buffer state). A
 * callback that left state as found is unaffected. */
void GPU_draw_state_restore(const GPUDrawState &state);

}  // namespace blender
