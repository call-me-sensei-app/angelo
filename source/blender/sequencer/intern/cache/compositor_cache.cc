/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup sequencer
 */

#include "BLI_threads.hh"
#include "COM_result.hh"
#include "DRW_engine.hh"

#include "compositor_cache.hh"

namespace blender::seq {

CompositorCache::~CompositorCache()
{
  bool use_main_context = false;
  if (this->last_evaluation_used_gpu) {
    /* Free resources with GPU context enabled. Cleanup may happen from the main thread, and we
     * must use the main context there. */
    BLI_assert(BLI_thread_is_main() || this->secondary_gpu_context.ghost_context != nullptr);
    use_main_context = BLI_thread_is_main();
    if (use_main_context) {
      DRW_gpu_context_enable();
    }
    else {
      gpu::GPU_activate_secondary_context(this->secondary_gpu_context);
    }
  }

  this->cache_manager.free();

  /* See comment above on context enabling. */
  if (this->last_evaluation_used_gpu) {
    if (use_main_context) {
      DRW_gpu_context_disable();
    }
    else {
      gpu::GPU_deactivate_secondary_context(this->secondary_gpu_context);
    }
  }
}

void CompositorCache::recreate_if_needed(bool gpu,
                                         compositor::ResultPrecision precision,
                                         const gpu::GPUSecondaryContextData &gpu_context)
{
  if (this->last_evaluation_used_gpu == gpu && this->last_evaluation_precision == precision) {
    if (gpu) {
      this->secondary_gpu_context = gpu_context;
    }
    return;
  }

  /* When switching from GPU to CPU, the caller skips activating a GPU context for the incoming CPU
   * evaluation. Activate the outgoing GPU context before freeing cached GPU resources so drivers
   * reclaim textures and shaders under a valid context. */
  const bool need_outgoing_gpu_context = this->last_evaluation_used_gpu && !gpu;
  bool use_main_context = false;
  bool activated_context = false;
  if (need_outgoing_gpu_context) {
    use_main_context = BLI_thread_is_main();
    if (use_main_context) {
      DRW_gpu_context_enable();
      activated_context = true;
    }
    else if (this->secondary_gpu_context.ghost_context != nullptr) {
      gpu::GPU_activate_secondary_context(this->secondary_gpu_context);
      activated_context = true;
    }
  }

  this->cache_manager.free();

  if (activated_context) {
    if (use_main_context) {
      DRW_gpu_context_disable();
    }
    else {
      gpu::GPU_deactivate_secondary_context(this->secondary_gpu_context);
    }
  }

  this->secondary_gpu_context = gpu ? gpu_context : gpu::GPUSecondaryContextData();
  this->last_evaluation_used_gpu = gpu;
  this->last_evaluation_precision = precision;
}

}  // namespace blender::seq
