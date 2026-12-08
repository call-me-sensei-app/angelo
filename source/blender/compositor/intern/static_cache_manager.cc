/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "COM_static_cache_manager.hh"

namespace blender::compositor {

void StaticCacheManager::mark_evaluation_active()
{
  has_active_evaluation_ = true;
}

void StaticCacheManager::clear_evaluation_active()
{
  has_active_evaluation_ = false;
}

void StaticCacheManager::reset()
{
  /* Always run single-evaluation cleanup on every evaluation so frame-keyed resources (such as
   * cached masks fetched before an empty node schedule) never accumulate indefinitely. */
  symmetric_blur_weights.reset();
  symmetric_separable_blur_weights.reset();
  morphological_distance_feather_weights.reset();
  cached_masks.reset();
  smaa_precomputed_textures.reset();
  distortion_grids.reset();
  keying_screens.reset();
  bokeh_kernels.reset();
  deriche_gaussian_coefficients.reset();
  van_vliet_gaussian_coefficients.reset();
  fog_glow_kernels.reset();
  image_coordinates.reset();
  string_images.reset();

  if (!has_active_evaluation_) {
    /* Gate only age-retained containers so no-output or cache-hit evaluations never discard
     * compiled shaders, OCIO pipelines, or cached images. */
    return;
  }
  has_active_evaluation_ = false;

  ocio_color_space_conversion_shaders.reset();
  ocio_to_display_shaders.reset();
  cached_shaders.reset();
  cached_images.reset();
}

void StaticCacheManager::free()
{
  /* Explicitly release age-evicted GPU resources while the GPU context is still bound. */
  cached_shaders.free();
  ocio_color_space_conversion_shaders.free();
  ocio_to_display_shaders.free();
  cached_images.free();

  /* Resetting two times frees all remaining single-evaluation containers. */
  has_active_evaluation_ = true;
  this->reset();
  has_active_evaluation_ = true;
  this->reset();
}

}  // namespace blender::compositor
