/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup eevee
 *
 * The shadow module manages shadow update tagging & shadow rendering.
 */

#include <cstdlib>

#include "BLI_math_matrix.hh"
#include "GPU_batch_utils.hh"
#include "GPU_capabilities.hh"
#include "GPU_compute.hh"

#include "GPU_context.hh"
#include "eevee_instance.hh"

#include "GPU_debug.hh"
#include "draw_cache.hh"
#include "draw_debug.hh"

namespace blender::eevee {

/* -------------------------------------------------------------------- */
/** \name Tile map
 *
 * \{ */

void ShadowTileMap::sync_orthographic(const float4x4 &object_mat_,
                                      int2 origin_offset,
                                      int clipmap_level,
                                      eShadowProjectionType projection_type_,
                                      uint2 shadow_set_membership_)
{
  if ((projection_type != projection_type_) || (level != clipmap_level) ||
      (shadow_set_membership_ != shadow_set_membership))
  {
    set_dirty();
  }
  projection_type = projection_type_;
  level = clipmap_level;
  light_type = eLightType::LIGHT_SUN;
  shadow_set_membership = shadow_set_membership_;

  grid_shift = origin_offset - grid_offset;
  grid_offset = origin_offset;

  if (!equals_m4m4(object_mat.ptr(), object_mat_.ptr())) {
    object_mat = object_mat_;
    set_dirty();
  }

  float tile_size = ShadowDirectional::tile_size_get(level);

  /* object_mat is a rotation matrix. Reduce imprecision by taking the transpose which is also the
   * inverse in this particular case. */
  viewmat = math::transpose(object_mat);

  half_size = ShadowDirectional::coverage_get(level) / 2.0f;
  center_offset = float2(grid_offset) * tile_size;

  winmat = math::projection::orthographic(-half_size + center_offset.x,
                                          half_size + center_offset.x,
                                          -half_size + center_offset.y,
                                          half_size + center_offset.y,
                                          /* Near/far is computed on GPU using casters bounds. */
                                          -1.0f,
                                          1.0f);
}

void ShadowTileMap::sync_cubeface(eLightType light_type_,
                                  const float4x4 &object_mat_,
                                  float near_,
                                  float far_,
                                  eCubeFace face,
                                  uint2 shadow_set_membership_)
{
  if (projection_type != SHADOW_PROJECTION_CUBEFACE || (cubeface != face) ||
      (shadow_set_membership_ != shadow_set_membership))
  {
    set_dirty();
  }
  projection_type = SHADOW_PROJECTION_CUBEFACE;
  cubeface = face;
  grid_offset = int2(0);
  light_type = light_type_;
  shadow_set_membership = shadow_set_membership_;

  if ((clip_near != near_) || (clip_far != far_)) {
    set_dirty();
  }

  clip_near = near_;
  half_size = near_;
  clip_far = far_;
  center_offset = float2(0.0f);

  if (!equals_m4m4(object_mat.ptr(), object_mat_.ptr())) {
    object_mat = object_mat_;
    set_dirty();
  }

  winmat = math::projection::perspective(
      -half_size, half_size, -half_size, half_size, clip_near, clip_far);
  viewmat = float4x4(float3x3(shadow_face_mat[cubeface])) * math::invert(object_mat);

  /* Same thing as inversion but avoid precision issues. */
  float4x4 viewinv = object_mat * float4x4(math::transpose(float3x3(shadow_face_mat[cubeface])));
  /* Update corners. */
  corners[0] = float4(viewinv.location(), 0.0f);
  corners[1] = float4(math::transform_point(viewinv, float3(-far_, -far_, -far_)), 0.0f);
  corners[2] = float4(math::transform_point(viewinv, float3(far_, -far_, -far_)), 0.0f);
  corners[3] = float4(math::transform_point(viewinv, float3(-far_, far_, -far_)), 0.0f);
  /* Store deltas. */
  corners[2] = (corners[2] - corners[1]) / float(SHADOW_TILEMAP_RES);
  corners[3] = (corners[3] - corners[1]) / float(SHADOW_TILEMAP_RES);
}

void ShadowTileMap::debug_draw() const
{
  /** Used for debug drawing. */
  const float4 debug_color[6] = {
      {1.0f, 0.1f, 0.1f, 1.0f},
      {0.1f, 1.0f, 0.1f, 1.0f},
      {0.0f, 0.2f, 1.0f, 1.0f},
      {1.0f, 1.0f, 0.3f, 1.0f},
      {0.1f, 0.1f, 0.1f, 1.0f},
      {1.0f, 1.0f, 1.0f, 1.0f},
  };
  float4 color = debug_color
      [((projection_type == SHADOW_PROJECTION_CUBEFACE ? int(cubeface) : level) + 9999) % 6];

  float4x4 persinv = winmat * viewmat;
  drw_debug_matrix_as_bbox(math::invert(persinv), color);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Tile map pool
 *
 * \{ */

ShadowTileMapPool::ShadowTileMapPool()
{
  free_indices.reserve(SHADOW_MAX_TILEMAP);
  /* Reverse order to help debugging (first allocated tile-map will get 0). */
  for (int i = SHADOW_MAX_TILEMAP - 1; i >= 0; i--) {
    free_indices.append(i * SHADOW_TILEDATA_PER_TILEMAP);
  }

  int2 extent;
  extent.x = min_ii(SHADOW_MAX_TILEMAP, maps_per_row) * ShadowTileMap::tile_map_resolution;
  extent.y = (SHADOW_MAX_TILEMAP / maps_per_row) * ShadowTileMap::tile_map_resolution;

  eGPUTextureUsage usage = GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_SHADER_WRITE |
                           GPU_TEXTURE_USAGE_ATTACHMENT;
  tilemap_tx.ensure_2d(gpu::TextureFormat::UINT_32, extent, usage);
  tilemap_tx.clear(uint4(0));
}

ShadowTileMap *ShadowTileMapPool::acquire()
{
  if (free_indices.is_empty()) {
    /* Grow the tile-map buffer. See `end_sync`. */
    for (auto i : IndexRange(free_indices.size(), SHADOW_MAX_TILEMAP)) {
      free_indices.append(i * SHADOW_TILEDATA_PER_TILEMAP);
    }
  }
  int index = free_indices.pop_last();
  return &tilemap_pool.construct(ShadowTileMap(index));
}

void ShadowTileMapPool::release(Span<ShadowTileMap *> free_list)
{
  for (ShadowTileMap *map : free_list) {
    free_indices.append(map->tiles_index);
    tilemap_pool.destruct(*map);
  }
}

void ShadowTileMapPool::end_sync(ShadowModule &module)
{
  tilemaps_data.push_update();

  uint needed_tilemap_capacity = (free_indices.size() + tilemap_pool.size());
  if (needed_tilemap_capacity != (tiles_data.size() / SHADOW_TILEDATA_PER_TILEMAP)) {
    tiles_data.resize(needed_tilemap_capacity * SHADOW_TILEDATA_PER_TILEMAP);
    tilemaps_clip.resize(needed_tilemap_capacity);
    /* We reallocated the tile-map buffer, discarding all the data it contained.
     * We need to re-initialize the page heaps. */
    module.do_full_update_ = true;
  }

  tilemaps_unused.clear();
  int64_t newly_unused_count = free_indices.size() - last_free_len;
  if (newly_unused_count > 0) {
    /* Upload tile-map indices which pages needs to be pushed back to the free page heap. */
    Span<uint> newly_unused_indices = free_indices.as_span().slice(last_free_len,
                                                                   newly_unused_count);
    for (uint index : newly_unused_indices) {
      /* Push a dummy tile-map to a unused tile-map buffer. It is then processed through the some
       * of the setup steps to release the pages. */
      ShadowTileMapData tilemap_data = {};
      tilemap_data.tiles_index = index;
      tilemap_data.clip_data_index = -1;
      tilemap_data.grid_shift = int2(SHADOW_TILEMAP_RES);
      tilemap_data.projection_type = SHADOW_PROJECTION_CUBEFACE;

      tilemaps_unused.append(tilemap_data);
    }
    tilemaps_unused.push_update();
  }

  last_free_len = free_indices.size();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Shadow Punctual
 *
 * \{ */

void ShadowPunctual::release_excess_tilemaps(const Light &light)
{
  int tilemaps_needed = light.local_tilemap_count();
  if (tilemaps_.size() <= tilemaps_needed) {
    return;
  }
  auto span = tilemaps_.as_span();
  shadows_.tilemap_pool.release(span.drop_front(tilemaps_needed));
  tilemaps_ = span.take_front(tilemaps_needed);
}

void ShadowPunctual::end_sync(Light &light)
{
  ShadowTileMapPool &tilemap_pool = shadows_.tilemap_pool;

  float4x4 object_to_world = light.object_to_world;

  /* Acquire missing tile-maps. */
  int tilemaps_needed = light.local_tilemap_count();
  while (tilemaps_.size() < tilemaps_needed) {
    tilemaps_.append(tilemap_pool.acquire());
  }

  const float req_near = int_as_float(light.clip_near);
  const float req_far = int_as_float(light.clip_far);
  float near = req_near;
  float far = req_far;
  if (shadows_.use_viewport_shadow_cache() && !light.custom_attenuation && req_far > 0.0f &&
      !tilemaps_.is_empty())
  {
    /* Interactive viewport clip-range hysteresis with zero initial frustum bloat and independent
     * near/far containment:
     * - Newly created / static / custom-attenuation lights keep their exact [req_near, req_far].
     * - Reuse cached [prev_near, prev_far] ONLY while it strictly encloses [req_near, req_far]
     *   (`prev_near <= req_near && prev_far >= req_far`) and stays above 50% of cached far so
     *   near-light casters are never clipped when energy decreases.
     * - When `req_far` grows past `prev_far`, add 25% far headroom while keeping
     *   `near = min(req_near, prev_near)` so near casters remain covered. */
    const float prev_near = tilemaps_[0]->clip_near;
    const float prev_far = tilemaps_[0]->clip_far;
    const bool prev_valid = (tilemaps_[0]->projection_type == SHADOW_PROJECTION_CUBEFACE) &&
                            (prev_near > 0.0f) && (prev_far > prev_near);
    if (prev_valid) {
      if (prev_near <= req_near && prev_far >= req_far && req_far >= prev_far * 0.5f) {
        near = prev_near;
        far = prev_far;
      }
      else if (req_far > prev_far) {
        far = req_far * 1.25f;
        near = min_ff(req_near, prev_near);
      }
      light.clip_far = float_as_int(far);
      light.clip_near = float_as_int(near);
    }
  }
  for (int i : tilemaps_.index_range()) {
    eCubeFace face = eCubeFace(Z_NEG + i);
    tilemaps_[face]->sync_cubeface(
        light.type, object_to_world, near, far, face, light.shadow_set_membership);
  }

  light.local.tilemaps_count = tilemaps_needed;
  light.tilemap_index = tilemap_pool.tilemaps_data.size();
  for (ShadowTileMap *tilemap : tilemaps_) {
    /* Add shadow tile-maps grouped by lights to the GPU buffer. */
    tilemap_pool.tilemaps_data.append(*tilemap);
    tilemap->set_updated();
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Directional Shadow Maps
 *
 * In order to improve shadow map density, we switch between two tile-map distribution mode.
 * One is beater suited for large FOV (clip-map), the other for really small FOV or Orthographic
 * projections (cascade).
 *
 * Clip-map distribution centers a number of log2 sized tile-maps around the view position.
 * https://developer.nvidia.com/gpugems/gpugems2/part-i-geometric-complexity/chapter-2-terrain-rendering-using-gpu-based-geometry
 *
 * Cascade distribution puts tile-maps along the frustum projection to the light space.
 * https://developer.nvidia.com/gpugems/gpugems3/part-ii-light-and-shadows/chapter-10-parallel-split-shadow-maps-programmable-gpus
 *
 * We choose to distribute cascades linearly to achieve uniform density and simplify lookup.
 * Using clip-map instead of cascades for perspective view also allows for better caching.
 * \{ */

eShadowProjectionType ShadowDirectional::directional_distribution_type_get(const Camera &camera)
{
  /* TODO(fclem): Enable the cascade projection if the FOV is tiny in perspective mode. */
  return (camera.is_perspective() || camera.is_panoramic()) ? SHADOW_PROJECTION_CLIPMAP :
                                                              SHADOW_PROJECTION_CASCADE;
}

/************************************************************************
 *                         Cascade Distribution                         *
 ************************************************************************/

void ShadowDirectional::cascade_tilemaps_distribution_near_far_points(const Camera &camera,
                                                                      const Light &light,
                                                                      float3 &near_point,
                                                                      float3 &far_point)
{
  const CameraData &cam_data = camera.data_get();
  /* Ideally we should only take the intersection with the scene bounds. */
  far_point = transform_direction_transposed(
      light.object_to_world, camera.position() - camera.forward() * cam_data.clip_far);
  near_point = transform_direction_transposed(
      light.object_to_world, camera.position() - camera.forward() * cam_data.clip_near);
}

IndexRange ShadowDirectional::cascade_level_range(const Light &light, const Camera &camera)
{
  /* NOTE: All tile-maps are meant to have the same LOD
   * but we still return a range starting at the unique LOD. */

  using namespace blender::math;

  /* 16 is arbitrary. To avoid too much tile-map per directional lights. */
  const int max_tilemap_per_shadows = 16;
  const CameraData &cam_data = camera.data_get();

  float3 near_point, far_point;
  cascade_tilemaps_distribution_near_far_points(camera, light, near_point, far_point);

  /* This gives the maximum resolution in depth we can have with a fixed set of tile-maps. Gives
   * the best results when view direction is orthogonal to the light direction. */
  float depth_range_in_shadow_space = distance(far_point.xy(), near_point.xy());
  float min_depth_tilemap_size = 2 * (depth_range_in_shadow_space / max_tilemap_per_shadows);
  /* This allow coverage of the whole view with a single tile-map if camera forward is colinear
   * with the light direction. */
  float min_diagonal_tilemap_size = cam_data.screen_diagonal_length;

  if (camera.is_perspective()) {
    /* Use the far plane diagonal if using perspective. */
    min_diagonal_tilemap_size *= cam_data.clip_far / cam_data.clip_near;
  }

  /* TODO(fclem): Zoomed in camera can have very small diagonal size which will then result in
   * negative lod_level. Since negative ranges are not supported inside `IndexRange` we have to
   * ensure this doesn't happen. */
  min_diagonal_tilemap_size = max(min_diagonal_tilemap_size, 0.5f);

  /* Level of detail (or size) of every tile-maps of this light. */
  /* TODO(fclem): Add support for lod bias from light. */
  int lod_level = ceil(log2(max_ff(min_depth_tilemap_size, min_diagonal_tilemap_size)) + 0.5);

  /* Tile-maps "rotate" around the first one so their effective range is only half their size. */
  float per_tilemap_coverage = ShadowDirectional::coverage_get(lod_level) * 0.5f;
  /* Number of tile-maps needed to cover the whole view. */
  /* NOTE: floor + 0.5 to avoid 0 when parallel. */
  int tilemap_len = ceil(0.5f + depth_range_in_shadow_space / per_tilemap_coverage);
  return IndexRange(lod_level, tilemap_len);
}

void ShadowDirectional::cascade_tilemaps_distribution(Light &light, const Camera &camera)
{
  using namespace blender::math;

  float4x4 object_mat = light.object_to_world;
  object_mat.location() = float3(0.0f);

  /* All tile-maps use the first level size. */
  float half_size = ShadowDirectional::coverage_get(levels_range.first()) / 2.0f;
  float tile_size = ShadowDirectional::tile_size_get(levels_range.first());

  float3 near_point, far_point;
  cascade_tilemaps_distribution_near_far_points(camera, light, near_point, far_point);

  float2 local_view_direction = normalize(far_point.xy() - near_point.xy());
  float2 farthest_tilemap_center = local_view_direction * half_size * (levels_range.size() - 1);

  /* Offset for smooth level transitions. */
  light.object_to_world.x.w = near_point.x;
  light.object_to_world.y.w = near_point.y;
  light.object_to_world.z.w = near_point.z;

  /* Offset in tiles from the scene origin to the center of the first tile-maps. */
  int2 origin_offset = int2(round(float2(near_point) / tile_size));
  /* Offset in tiles between the first and the last tile-maps. */
  int2 offset_vector = int2(round(farthest_tilemap_center / tile_size));

  light.sun.clipmap_base_offset_neg = int2(0); /* Unused. */
  light.sun.clipmap_base_offset_pos = (offset_vector * (1 << 16)) /
                                      max_ii(levels_range.size() - 1, 1);

  /* \note cascade_level_range starts the range at the unique LOD to apply to all tile-maps. */
  int level = levels_range.first();
  for (int i : IndexRange(levels_range.size())) {
    ShadowTileMap *tilemap = tilemaps_[i];

    /* Equal spacing between cascades layers since we want uniform shadow density. */
    int2 level_offset = origin_offset +
                        shadow_cascade_grid_offset(light.sun.clipmap_base_offset_pos, i);
    tilemap->sync_orthographic(
        object_mat, level_offset, level, SHADOW_PROJECTION_CASCADE, light.shadow_set_membership);

    /* Add shadow tile-maps grouped by lights to the GPU buffer. */
    shadows_.tilemap_pool.tilemaps_data.append(*tilemap);
    tilemap->set_updated();
  }

  light.sun.clipmap_origin = float2(origin_offset) * tile_size;

  light.type = LIGHT_SUN_ORTHO;

  /* Not really clip-maps, but this is in order to make #light_tilemap_max_get() work and determine
   * the scaling. */
  light.sun.clipmap_lod_min = levels_range.first();
  light.sun.clipmap_lod_max = levels_range.last();
}

/************************************************************************
 *                         Clip-map Distribution                        *
 ************************************************************************/

IndexRange ShadowDirectional::clipmap_level_range(const Camera &cam)
{
  using namespace blender::math;
  /* Covers the closest points of the view. */
  /* FIXME: IndexRange does not support negative indices. Clamp to 0 for now. */
  int min_level = max(0.0f, floor(log2(abs(cam.data_get().clip_near))));
  /* Covers the farthest points of the view. */
  int max_level = ceil(log2(cam.bound_radius() + distance(cam.bound_center(), cam.position())));
  /* We actually need to cover a bit more because of clipmap origin snapping. */
  max_level = max(min_level, max_level) + 1;
  IndexRange range(min_level, max_level - min_level + 1);
  /* 32 to be able to pack offset into a single int2.
   * The maximum level count is bounded by the mantissa of a 32bit float. */
  const int max_tilemap_per_shadows = 24;
  /* Take top-most level to still cover the whole view. */
  range = range.take_back(max_tilemap_per_shadows);

  return range;
}

void ShadowDirectional::clipmap_tilemaps_distribution(Light &light, const Camera &camera)
{
  float4x4 object_mat = light.object_to_world;
  object_mat.location() = float3(0.0f);

  for (int lod : IndexRange(levels_range.size())) {
    ShadowTileMap *tilemap = tilemaps_[lod];

    int level = levels_range.first() + lod;
    /* Compute full offset from world origin to the smallest clipmap tile centered around the
     * camera position. The offset is computed in smallest tile unit. */
    float tile_size = ShadowDirectional::tile_size_get(level);
    /* Moving to light space by multiplying by the transpose (which is the inverse). */
    float2 light_space_camera_position = camera.position() * float2x3(object_mat.view<2, 3>());
    int2 level_offset = int2(math::round(light_space_camera_position / tile_size));

    tilemap->sync_orthographic(
        object_mat, level_offset, level, SHADOW_PROJECTION_CLIPMAP, light.shadow_set_membership);

    /* Add shadow tile-maps grouped by lights to the GPU buffer. */
    shadows_.tilemap_pool.tilemaps_data.append(*tilemap);
    tilemap->set_updated();
  }

  int2 pos_offset = int2(0);
  int2 neg_offset = int2(0);
  for (int lod : IndexRange(levels_range.size() - 1)) {
    /* Since offset can only differ by one tile from the higher level, we can compress that as a
     * single integer where one bit contains offset between 2 levels. Then a single bit shift in
     * the shader gives the number of tile to offset in the given tile-map space. However we need
     * also the sign of the offset for each level offset. To this end, we split the negative
     * offsets to a separate int. */
    int2 lvl_offset_next = tilemaps_[lod + 1]->grid_offset;
    int2 lvl_offset = tilemaps_[lod]->grid_offset;
    int2 lvl_delta = lvl_offset - (lvl_offset_next * 2);
    BLI_assert(math::abs(lvl_delta.x) <= 1 && math::abs(lvl_delta.y) <= 1);
    pos_offset |= math::max(lvl_delta, int2(0)) << lod;
    neg_offset |= math::max(-lvl_delta, int2(0)) << lod;
  }

  /* Number of levels is limited to 32 by `clipmap_level_range()` for this reason. */
  light.sun.clipmap_base_offset_pos = pos_offset;
  light.sun.clipmap_base_offset_neg = neg_offset;

  float tile_size_max = ShadowDirectional::tile_size_get(levels_range.last());
  int2 level_offset_max = tilemaps_[levels_range.size() - 1]->grid_offset;

  light.type = LIGHT_SUN;

  /* Used for selecting the clipmap level. */
  float3 location = transform_direction_transposed(light.object_to_world, camera.position());
  /* Offset for smooth level transitions. */
  light.object_to_world.x.w = location.x;
  light.object_to_world.y.w = location.y;
  light.object_to_world.z.w = location.z;
  /* Used as origin for the clipmap_base_offset trick. */
  light.sun.clipmap_origin = float2(level_offset_max * tile_size_max);

  light.sun.clipmap_lod_min = levels_range.first();
  light.sun.clipmap_lod_max = levels_range.last();
}

void ShadowDirectional::release_excess_tilemaps(const Light &light, const Camera &camera)
{
  IndexRange levels_new = directional_distribution_type_get(camera) == SHADOW_PROJECTION_CASCADE ?
                              cascade_level_range(light, camera) :
                              clipmap_level_range(camera);

  if (levels_range == levels_new) {
    return;
  }

  IndexRange isect_range = levels_range.intersect(levels_new);
  IndexRange before_range(levels_range.start(), isect_range.start() - levels_range.start());
  IndexRange after_range(isect_range.one_after_last(),
                         levels_range.one_after_last() - isect_range.one_after_last());

  auto span = tilemaps_.as_span();
  shadows_.tilemap_pool.release(span.slice(before_range.shift(-levels_range.start())));
  shadows_.tilemap_pool.release(span.slice(after_range.shift(-levels_range.start())));
  tilemaps_ = span.slice(isect_range.shift(-levels_range.start()));
  levels_range = isect_range;
}

void ShadowDirectional::end_sync(Light &light, const Camera &camera)
{
  ShadowTileMapPool &tilemap_pool = shadows_.tilemap_pool;
  IndexRange levels_new = directional_distribution_type_get(camera) == SHADOW_PROJECTION_CASCADE ?
                              cascade_level_range(light, camera) :
                              clipmap_level_range(camera);

  if (levels_range != levels_new) {
    /* Acquire missing tile-maps. */
    IndexRange isect_range = levels_new.intersect(levels_range);
    int64_t before_range = isect_range.start() - levels_new.start();
    int64_t after_range = levels_new.one_after_last() - isect_range.one_after_last();

    Vector<ShadowTileMap *> cached_tilemaps = tilemaps_;
    tilemaps_.clear();
    for (int64_t i = 0; i < before_range; i++) {
      tilemaps_.append(tilemap_pool.acquire());
    }
    /* Keep cached LOD's. */
    tilemaps_.extend(cached_tilemaps);
    for (int64_t i = 0; i < after_range; i++) {
      tilemaps_.append(tilemap_pool.acquire());
    }
    if (shadows_.use_viewport_shadow_cache() && (before_range > 0 || after_range > 0)) {
      /* Ensure newly acquired LOD tilemaps share the exact same directional Z-clip hysteresis
       * envelope as surviving LODs of this directional light. */
      for (ShadowTileMap *tm : tilemaps_) {
        tm->set_dirty();
      }
    }
    levels_range = levels_new;
  }

  light.tilemap_index = tilemap_pool.tilemaps_data.size();
  light.clip_near = 0x7F7FFFFF;                    /* floatBitsToOrderedInt(FLT_MAX) */
  light.clip_far = int(0xFF7FFFFFu ^ 0x7FFFFFFFu); /* floatBitsToOrderedInt(-FLT_MAX) */

  if (directional_distribution_type_get(camera) == SHADOW_PROJECTION_CASCADE) {
    cascade_tilemaps_distribution(light, camera);
  }
  else {
    clipmap_tilemaps_distribution(light, camera);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Shadow Module
 *
 * \{ */

ShadowModule::ShadowModule(Instance &inst, ShadowSceneData &data) : inst_(inst), data_(data)
{
  for (int i = 0; i < statistics_buf_.size(); i++) {
    UNUSED_VARS(i);
    statistics_buf_.current().clear_to_zero();
    statistics_buf_.swap();
  }
}

void ShadowModule::reset_viewport_shadow_cache(bool clear_stats_ring)
{
  vp_static_cache_valid_ = false;
  vp_clean_streak_ = 0;
  vp_this_frame_clean_ = false;
  vp_renders_prev_sample_ = 0;
  for (int i = 0; i < 5; i++) {
    /* Always invalidate pending clean markers from the previous scene state so pre-edit
     * zero-update stats can never validate the post-edit cache. */
    vp_stats_slot_clean_[i] = false;
    if (clear_stats_ring) {
      vp_stats_slot_written_[i] = false;
    }
  }
  if (clear_stats_ring) {
    vp_pool_overflowed_ = false;
  }
}

void ShadowModule::init()
{
  blender::Scene &scene = *inst_.scene;

  global_lod_bias_ = (1.0f - scene.eevee.shadow_resolution_scale) * SHADOW_TILEMAP_LOD;

  do_full_update_ |= assign_if_different(
      data_.use_debug_cost, bool32_t(inst_.debug_mode == eDebugMode::DEBUG_SHADOW_ATOMIC_COST));

  bool update_lights = false;
  bool enable_shadow = (scene.eevee.flag & SCE_EEVEE_SHADOW_ENABLED) != 0;
  bool use_jitter = enable_shadow &&
                    (inst_.is_image_render ||
                     (!inst_.is_navigating && !inst_.is_transforming && !inst_.is_playback &&
                      (scene.eevee.flag & SCE_EEVEE_SHADOW_JITTERED_VIEWPORT)));
  update_lights |= assign_if_different(enabled_, enable_shadow);
  update_lights |= assign_if_different(data_.use_jitter, bool32_t(use_jitter));
  if (update_lights) {
    /* Force light reset. */
    for (Light &light : inst_.lights.light_map_.values()) {
      light.initialized = false;
    }
  }

  bool vp_cache_env = true;
  if (const char *env = std::getenv("ANGELO_EEVEE_VP_SHADOW_CACHE")) {
    vp_cache_env = (std::atoi(env) != 0);
  }
  use_vp_shadow_cache_ = vp_cache_env && inst_.is_viewport() && enabled_ && !inst_.is_baking();
  if (!use_vp_shadow_cache_ || do_full_update_ || update_lights) {
    reset_viewport_shadow_cache(true);
  }

  if (enabled_) {
    data_.ray_count = clamp_i(scene.eevee.shadow_ray_count, 1, SHADOW_MAX_RAY);
    data_.step_count = clamp_i(scene.eevee.shadow_step_count, 1, SHADOW_MAX_STEP);
  }
  else {
    data_.ray_count = 1;
    data_.step_count = 1;
  }

  /* Pool size is in MBytes. */
  const size_t pool_byte_size = enabled_ ? size_t(scene.eevee.shadow_pool_size) * square_i(1024) :
                                           1;
  const size_t page_byte_size = square_i(shadow_page_size_) * sizeof(int);
  const int max_page_len = min_ii(int(divide_ceil_ul(pool_byte_size, page_byte_size)),
                                  SHADOW_MAX_PAGE);
  const int max_atlas_layers = max_ii(1, int(divide_ceil_u(max_page_len, SHADOW_PAGE_PER_LAYER)));

  /* Read end of the swap-chain to avoid stall, before sizing the viewport atlas so dynamic
   * growth can take effect immediately on this frame without emitting a false overflow error. */
  if (inst_.is_viewport() && enabled_) {
    const int swaps = inst_.sampling.finished_viewport() ? int(statistics_buf_.size()) : 1;
    for (int s = 0; s < swaps; s++) {
      statistics_buf_.swap();
      const bool w0 = vp_stats_slot_written_[0];
      const bool c0 = vp_stats_slot_clean_[0];
      for (int i = 0; i < 4; i++) {
        vp_stats_slot_written_[i] = vp_stats_slot_written_[i + 1];
        vp_stats_slot_clean_[i] = vp_stats_slot_clean_[i + 1];
      }
      vp_stats_slot_written_[4] = w0;
      vp_stats_slot_clean_[4] = c0;
    }

    if (!use_vp_shadow_cache_ || vp_stats_slot_written_[0]) {
      const bool slot_was_clean = vp_stats_slot_clean_[0];
      vp_stats_slot_written_[0] = false;
      vp_stats_slot_clean_[0] = false;
      statistics_buf_.current().read();
      ShadowStatistics stats = statistics_buf_.current();

      bool has_error = false;
      if (stats.page_used_count > shadow_page_len_) {
        const int cur_vp_layers = (vp_dynamic_layers_ > 0) ? vp_dynamic_layers_ :
                                                             min_ii(4, max_atlas_layers);
        if (inst_.use_scene_lights() && cur_vp_layers < max_atlas_layers) {
          /* Grow the dynamic viewport shadow atlas on demand up to the user's pool budget. */
          const int needed_pages = min_ii(stats.page_used_count, max_page_len);
          const int needed_layers = int(divide_ceil_u(needed_pages, SHADOW_PAGE_PER_LAYER));
          vp_dynamic_layers_ = min_ii(max_atlas_layers, max_ii(cur_vp_layers * 2, needed_layers));
          has_error = true;
          vp_pool_overflowed_ = false;
        }
        else {
          has_error = true;
          vp_pool_overflowed_ = true;
          inst_.info_append_i18n(
              "Error: Shadow buffer full, may result in missing shadows and lower "
              "performance. ({} / {})",
              stats.page_used_count,
              shadow_page_len_);
        }
      }
      else {
        vp_pool_overflowed_ = false;
      }
      if (stats.view_needed_count > SHADOW_VIEW_MAX) {
        has_error = true;
        inst_.info_append_i18n("Error: Too many shadow updates, some shadows might be incorrect.");
      }

      if (use_vp_shadow_cache_) {
        if (has_error || stats.view_needed_count > 0) {
          vp_static_cache_valid_ = false;
        }
        else if (slot_was_clean && vp_clean_streak_ >= 5) {
          vp_static_cache_valid_ = true;
        }
      }
    }
  }

  int atlas_layers = max_atlas_layers;
  if (inst_.is_viewport() && enabled_) {
    if (!inst_.use_scene_lights()) {
      /* Material Preview / Studio HDRI mode does not cast scene VSM shadows; avoid allocating a
       * 512 MiB atlas upfront. */
      atlas_layers = 1;
    }
    else {
      if (vp_dynamic_layers_ <= 0) {
        /* Start with a modest 4-layer (64 MiB) viewport atlas and grow automatically on overflow. */
        vp_dynamic_layers_ = min_ii(4, max_atlas_layers);
      }
      else {
        vp_dynamic_layers_ = clamp_i(vp_dynamic_layers_, 1, max_atlas_layers);
      }
      atlas_layers = vp_dynamic_layers_;
    }
    shadow_page_len_ = min_ii(atlas_layers * SHADOW_PAGE_PER_LAYER, max_page_len);
  }
  else {
    shadow_page_len_ = max_page_len;
  }

  const int2 atlas_extent = shadow_page_size_ * int2(SHADOW_PAGE_PER_ROW, SHADOW_PAGE_PER_COL);

  eGPUTextureUsage tex_usage = GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_SHADER_WRITE |
                               GPU_TEXTURE_USAGE_ATOMIC;
  if (atlas_tx_.ensure_2d_array(atlas_type, atlas_extent, atlas_layers, tex_usage)) {
    /* Global update. Also clear stale statistics ring entries from the previous atlas size. */
    do_full_update_ = true;
    reset_viewport_shadow_cache(true);
    for (int i = 0; i < statistics_buf_.size(); i++) {
      statistics_buf_.current().clear_to_zero();
      statistics_buf_.swap();
    }
  }

  /* Make allocation safe. Avoids crash later on. */
  if (!atlas_tx_.is_valid()) {
    atlas_tx_.ensure_2d_array(ShadowModule::atlas_type, int2(1), 1);
    inst_.info_append_i18n(
        "Error: Could not allocate shadow atlas. Most likely out of GPU memory.");
  }

  atlas_tx_.filter_mode(false);

  /* Create different viewport to support different update region size. The most fitting viewport
   * is then selected during the tilemap finalize stage in `viewport_select`. */
  for (int i = 0; i < multi_viewports_.size(); i++) {
    /* IMPORTANT: Reflect changes in TBDR tile vertex shader which assumes viewport index 15
     * covers the whole framebuffer. */
    int size_in_tile = min_ii(1 << i, SHADOW_TILEMAP_RES);
    multi_viewports_[i][0] = 0;
    multi_viewports_[i][1] = 0;
    multi_viewports_[i][2] = size_in_tile * shadow_page_size_;
    multi_viewports_[i][3] = size_in_tile * shadow_page_size_;
  }

  /* Stage 2C-2: Static-frame Halton-stratified VSM shadow striding (phase-locked to GBuffer). */
  static_stride_ = 2;
  static_warmup_ = 18;
  if (const char *env = std::getenv("ANGELO_EEVEE_SHADOW_STRIDE")) {
    static_stride_ = clamp_i(std::atoi(env), 1, 16);
  }
  if (const char *env = std::getenv("ANGELO_EEVEE_SHADOW_WARMUP")) {
    static_warmup_ = clamp_i(std::atoi(env), 0, 64);
  }
  if (const char *env = std::getenv("ANGELO_EEVEE_SHADOW_CACHE")) {
    if (std::atoi(env) == 0) {
      static_stride_ = 1;
    }
  }
  static_sample_counter_ = 0;
  use_static_stride_ = false;
  is_static_reusing_ = false;
  static_cache_valid_ = false;
  is_main_view_active_ = false;
  shadow_pool_overflowed_ = false;
  layer_rendered_this_sample_ = false;
  for (bool &unread : stats_slot_unread_) {
    unread = false;
  }
  cached_extent_ = int2(0);
}

void ShadowModule::begin_sync()
{
  past_casters_updated_.clear();
  curr_casters_updated_.clear();
  curr_casters_.clear();
  jittered_transparent_casters_.clear();
  update_casters_ = true;

  if (box_batch_ == nullptr) {
    box_batch_ = GPU_batch_unit_cube();
  }

  {
    Manager &manager = *inst_.manager;

    PassMain &pass = tilemap_usage_ps_;
    pass.init();

    if (inst_.is_baking()) {
      SurfelBuf &surfels_buf = inst_.volume_probes.bake.surfels_buf_;
      CaptureInfoBuf &capture_info_buf = inst_.volume_probes.bake.capture_info_buf_;
      float surfel_coverage_area = inst_.volume_probes.bake.surfel_density_;

      /* Directional shadows. */
      float texel_size = ShadowDirectional::tile_size_get(0) / float(SHADOW_PAGE_RES);
      int directional_level = std::max(0, int(std::ceil(log2(surfel_coverage_area / texel_size))));

      PassMain::Sub &sub = pass.sub("Surfels");
      sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_USAGE_SURFELS));
      sub.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
      sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
      sub.bind_ssbo("surfel_buf", &surfels_buf);
      sub.bind_ssbo("capture_info_buf", &capture_info_buf);
      sub.push_constant("directional_level", directional_level);
      sub.bind_resources(inst_.uniform_data);
      sub.bind_resources(inst_.lights);
      sub.dispatch(&inst_.volume_probes.bake.dispatch_per_surfel_);

      /* Skip opaque and transparent tagging for light baking. */
      return;
    }

    {
      /* Use depth buffer to tag needed shadow pages for opaque geometry. */
      PassMain::Sub &sub = pass.sub("Opaque");
      sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_USAGE_OPAQUE));
      sub.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
      sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
      sub.bind_texture("depth_tx", &src_depth_tx_);
      sub.push_constant("input_depth_extent", &input_depth_extent_);
      sub.bind_resources(inst_.lights);
      sub.bind_resources(inst_.uniform_data);
      sub.bind_resources(inst_.hiz_buffer.front);
      sub.dispatch(&dispatch_depth_scan_size_);
    }
    {
      /* Use bounding boxes for transparent geometry. */
      PassMain::Sub &sub = pass.sub("Transparent");
      /* WORKAROUND: The DRW_STATE_WRITE_STENCIL is here only to avoid enabling the rasterizer
       * discard inside draw manager. */
      sub.state_set(DRW_STATE_CULL_FRONT | DRW_STATE_WRITE_STENCIL);
      sub.state_stencil(0, 0, 0);
      sub.framebuffer_set(&usage_tag_fb);
      sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_USAGE_TRANSPARENT));
      sub.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
      sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
      sub.bind_ssbo("bounds_buf", &manager.bounds_buf.current());
      sub.push_constant("fb_resolution", &usage_tag_fb_resolution_);
      sub.push_constant("fb_lod", &usage_tag_fb_lod_);
      sub.bind_resources(inst_.uniform_data);
      sub.bind_resources(inst_.hiz_buffer.front);
      sub.bind_resources(inst_.lights);

      tilemap_usage_transparent_ps_ = &sub;
    }
  }
}

void ShadowModule::sync_object(const ObjectHandle &ob_handle,
                               bool is_alpha_blend,
                               bool has_transparent_shadows,
                               bool has_time_dependent_shadows,
                               bool has_offset_shadows)
{
  if ((is_alpha_blend && !inst_.is_baking()) || has_offset_shadows) {
    tilemap_usage_transparent_ps_->draw(box_batch_, ob_handle.res_handle);
  }

  bool is_shadow_caster = !(ob_handle.object->visibility_flag & OB_HIDE_SHADOW);
  if (!is_shadow_caster) {
    return;
  }

  const bool shape_changed = has_time_dependent_shadows && inst_.materials.material_time_changed;

  for (int i : IndexRange(ob_handle.instances_count())) {
    ShadowObject &shadow_ob = objects_.lookup_or_add_default(ObjectKey(ob_handle, i));
    shadow_ob.used = true;
    const bool is_initialized = shadow_ob.resource_handle.is_valid();
    const bool has_jittered_transparency = has_transparent_shadows && data_.use_jitter;
    ResourceHandle instance_handle = ob_handle.res_handle.sub_handle(i);
    if (is_shadow_caster &&
        (ob_handle.recalc || !is_initialized || has_jittered_transparency || shape_changed))
    {
      if (ob_handle.recalc && is_initialized) {
        past_casters_updated_.append(shadow_ob.resource_handle.raw());
      }

      if (has_jittered_transparency) {
        jittered_transparent_casters_.append(instance_handle.raw());
      }
      else {
        curr_casters_updated_.append(instance_handle.raw());
      }
    }
    shadow_ob.resource_handle = instance_handle;

    if (is_shadow_caster) {
      curr_casters_.append(instance_handle.raw());
    }
  }
}

void ShadowModule::end_sync(bool retained)
{
  /* Delete unused shadows first to release tile-maps that could be reused for new lights. */
  for (Light &light : inst_.lights.light_map_.values()) {
    /* Do not discard lights in baking mode. See WORKAROUND in `surfels_create`. */
    if (((!retained && !light.used) || !enabled_) && !inst_.is_baking()) {
      light.shadow_discard_safe(*this);
    }
    else if (light.directional != nullptr) {
      light.directional->release_excess_tilemaps(light, inst_.camera);
    }
    else if (light.punctual != nullptr) {
      light.punctual->release_excess_tilemaps(light);
    }
  }

  /* Allocate new tile-maps and fill shadow data of the lights. */
  tilemap_pool.tilemaps_data.clear();
  bool any_light_uses_jitter = false;
  for (Light &light : inst_.lights.light_map_.values()) {
    if (enabled_ == false) {
      light.tilemap_index = LIGHT_NO_SHADOW;
    }
    else if (light.directional != nullptr) {
      light.directional->end_sync(light, inst_.camera);
      any_light_uses_jitter |= (light.flags & LIGHT_USE_SHADOW_JITTER) != 0;
    }
    else if (light.punctual != nullptr) {
      light.punctual->end_sync(light);
      any_light_uses_jitter |= (light.flags & LIGHT_USE_SHADOW_JITTER) != 0;
    }
    else {
      light.tilemap_index = LIGHT_NO_SHADOW;
    }
  }
  any_light_uses_jitter_ = any_light_uses_jitter;
  tilemap_pool.end_sync(*this);

  if (!retained) {
    /* Search for deleted or updated shadow casters */
    auto it_end = objects_.items().end();
    for (auto it = objects_.items().begin(); it != it_end; ++it) {
      ShadowObject &shadow_ob = (*it).value;
      /* Do not discard casters in baking mode. See WORKAROUND in `surfels_create`. */
      if (!shadow_ob.used && !inst_.is_baking()) {
        /* May not be a caster, but it does not matter, be conservative. */
        past_casters_updated_.append(shadow_ob.resource_handle.raw());
        objects_.remove(it);
      }
      else {
        /* Clear for next sync. */
        shadow_ob.used = false;
      }
    }
  }
  past_casters_updated_.push_update_used();
  curr_casters_updated_.push_update_used();
  if (!retained) {
    jittered_transparent_casters_.push_update_used();
    curr_casters_.push_update_used();
  }

  const bool did_full_update = do_full_update_;
  if (do_full_update_) {
    do_full_update_ = false;
    reset_viewport_shadow_cache(true);
    /* Put all pages in the free heap. */
    for (uint i : IndexRange(shadow_page_len_)) {
      uint3 page = {i % SHADOW_PAGE_PER_ROW,
                    (i / SHADOW_PAGE_PER_ROW) % SHADOW_PAGE_PER_COL,
                    i / SHADOW_PAGE_PER_LAYER};
      pages_free_data_[i] = shadow_page_pack(page);
    }
    for (uint i : IndexRange(shadow_page_len_, SHADOW_MAX_PAGE - shadow_page_len_)) {
      pages_free_data_[i] = 0xFFFFFFFFu;
    }
    pages_free_data_.push_update();

    /* Clear tiles to not reference any page. */
    tilemap_pool.tiles_data.clear_to_zero();
    tilemap_pool.tilemaps_clip.clear_to_zero();

    /* Clear cached page buffer. */
    GPU_storagebuf_clear(pages_cached_data_, -1);

    /* Reset info to match new state. */
    pages_infos_data_.page_free_count = shadow_page_len_;
    pages_infos_data_.page_alloc_count = 0;
    pages_infos_data_.page_cached_next = 0u;
    pages_infos_data_.page_cached_start = 0u;
    pages_infos_data_.page_cached_end = 0u;
    pages_infos_data_.push_update();
  }

  {
    Manager &manager = *inst_.manager;

    {
      PassSimple &pass = tilemap_setup_ps_;
      pass.init();

      {
        /* Clear tile-map clip buffer. */
        PassSimple::Sub &sub = pass.sub("ClearClipmap");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_CLIPMAP_CLEAR));
        sub.bind_ssbo("tilemaps_clip_buf", tilemap_pool.tilemaps_clip);
        sub.push_constant("tilemaps_clip_buf_len", int(tilemap_pool.tilemaps_clip.size()));
        sub.dispatch(int3(
            divide_ceil_u(tilemap_pool.tilemaps_clip.size(), SHADOW_CLIPMAP_GROUP_SIZE), 1, 1));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }

      {
        /* Compute near/far clip distances for directional shadows based on casters bounds. */
        PassSimple::Sub &sub = pass.sub("DirectionalBounds");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_BOUNDS));
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tilemaps_clip_buf", tilemap_pool.tilemaps_clip);
        sub.bind_ssbo("casters_id_buf", curr_casters_);
        sub.bind_ssbo("bounds_buf", &manager.bounds_buf.current());
        /* Bind again using a writable binding. */
        sub.bind_ssbo("light_buf_write", &inst_.lights.culling_light_buf_);
        sub.push_constant("resource_len", int(curr_casters_.size()));
        sub.bind_resources(inst_.lights);
        sub.dispatch(int3(
            divide_ceil_u(std::max(curr_casters_.size(), int64_t(1)), SHADOW_BOUNDS_GROUP_SIZE),
            1,
            1));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* Clear usage bits. Tag update from the tile-map for sun shadow clip-maps shifting. */
        PassSimple::Sub &sub = pass.sub("Init");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_INIT));
        sub.push_constant("reset_used_flag", &run_tagging_);
        sub.push_constant("use_viewport_clip_hysteresis", bool(use_vp_shadow_cache_));
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tilemaps_clip_buf", tilemap_pool.tilemaps_clip);
        sub.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        sub.bind_ssbo("pages_cached_buf", pages_cached_data_);
        sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        /* Free unused tiles from tile-maps not used by any shadow. */
        if (tilemap_pool.tilemaps_unused.size() > 0) {
          sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_unused);
          sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_unused.size()));
        }
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
    }

    {
      /* Mark for update all shadow pages touching an updated shadow caster. */
      PassSimple &pass = caster_update_ps_;
      pass.init();
      pass.framebuffer_set(&update_tag_fb_);
      pass.state_set(DRW_STATE_WRITE_COLOR | DRW_STATE_CULL_FRONT);
      pass.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_UPDATE));
      pass.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
      pass.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
      pass.push_constant("tilemap_count", int(tilemap_pool.tilemaps_data.size()));
      /* Past caster transforms. */
      if (past_casters_updated_.size() > 0) {
        pass.bind_ssbo("bounds_buf", &manager.bounds_buf.previous());
        pass.bind_ssbo("resource_ids_buf", past_casters_updated_);
        pass.draw(box_batch_, past_casters_updated_.size() * tilemap_pool.tilemaps_data.size());
      }
      /* Current caster transforms. */
      if (curr_casters_updated_.size() > 0) {
        pass.bind_ssbo("bounds_buf", &manager.bounds_buf.current());
        pass.bind_ssbo("resource_ids_buf", curr_casters_updated_);
        pass.draw(box_batch_, curr_casters_updated_.size() * tilemap_pool.tilemaps_data.size());
      }
      pass.barrier(GPU_BARRIER_SHADER_STORAGE);
    }

    {
      /* Mark for update all shadow pages touching a jittered transparency shadow caster. */
      PassSimple &pass = jittered_transparent_caster_update_ps_;
      pass.init();
      if (jittered_transparent_casters_.size() > 0) {
        pass.framebuffer_set(&update_tag_fb_);
        pass.state_set(DRW_STATE_WRITE_COLOR | DRW_STATE_CULL_FRONT);
        pass.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_UPDATE));
        pass.push_constant("tilemap_count", int(tilemap_pool.tilemaps_data.size()));
        pass.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        pass.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        pass.bind_ssbo("bounds_buf", &manager.bounds_buf.current());
        pass.bind_ssbo("resource_ids_buf", jittered_transparent_casters_);
        pass.draw(box_batch_,
                  jittered_transparent_casters_.size() * tilemap_pool.tilemaps_data.size());
        pass.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
    }

    {
      /* Propagate the update tag to the lower LODs. */
      PassSimple &pass = update_propagate_ps_;
      pass.init();
      if (past_casters_updated_.size() > 0 || curr_casters_updated_.size() > 0 ||
          jittered_transparent_casters_.size() > 0)
      {
        pass.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_UPDATE_PROPAGATE));
        pass.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        pass.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        pass.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        pass.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
    }

    /* Non volume usage tagging happens between these two steps.
     * (Setup at begin_sync) */

    tilemap_usage_volume_ps_.init();
    if (inst_.volume.needs_shadow_tagging() && !inst_.is_baking()) {
      PassSimple &sub = tilemap_usage_volume_ps_;
      sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_TAG_USAGE_VOLUME));
      sub.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
      sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
      sub.bind_resources(inst_.uniform_data);
      sub.bind_resources(inst_.hiz_buffer.front);
      sub.bind_resources(inst_.sampling);
      sub.bind_resources(inst_.lights);
      sub.bind_resources(inst_.volume.properties);
      sub.bind_resources(inst_.volume.result);
      sub.barrier(GPU_BARRIER_SHADER_IMAGE_ACCESS);
      sub.dispatch(math::divide_ceil(inst_.volume.grid_size(), int3(VOLUME_GROUP_SIZE)));
    }

    {
      PassSimple &pass = tilemap_update_ps_;
      pass.init();
      {
        /* Mark tiles that are redundant in the mipmap chain as unused. */
        PassSimple::Sub &sub = pass.sub("MaskLod");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_PAGE_MASK));
        sub.push_constant("max_view_per_tilemap", &max_view_per_tilemap_);
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        /* Ensure SHADOW_IS_USED writes from opaque, transparent, and volume usage tagging are
         * visible to MaskLod (required on OpenGL). */
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
        sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* Free unused pages & Reclaim cached pages. */
        PassSimple::Sub &sub = pass.sub("Free");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_PAGE_FREE));
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        sub.bind_ssbo("pages_infos_buf", pages_infos_data_);
        sub.bind_ssbo("pages_free_buf", pages_free_data_);
        sub.bind_ssbo("pages_cached_buf", pages_cached_data_);
        sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        /* Free unused tiles from tile-maps not used by any shadow. */
        if (tilemap_pool.tilemaps_unused.size() > 0) {
          sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_unused);
          sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_unused.size()));
        }
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* De-fragment the free page heap after cache reuse phase which can leave hole. */
        PassSimple::Sub &sub = pass.sub("Defrag");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_PAGE_DEFRAG));
        sub.bind_ssbo("pages_infos_buf", pages_infos_data_);
        sub.bind_ssbo("pages_free_buf", pages_free_data_);
        sub.bind_ssbo("pages_cached_buf", pages_cached_data_);
        sub.bind_ssbo("statistics_buf", &statistics_buf_.current());
        sub.bind_ssbo("clear_dispatch_buf", clear_dispatch_buf_);
        sub.bind_ssbo("tile_draw_buf", tile_draw_buf_);
        sub.dispatch(int3(1, 1, 1));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* Assign pages to tiles that have been marked as used but possess no page. */
        PassSimple::Sub &sub = pass.sub("AllocatePages");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_PAGE_ALLOCATE));
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tiles_buf", tilemap_pool.tiles_data);
        sub.bind_ssbo("statistics_buf", &statistics_buf_.current());
        sub.bind_ssbo("pages_infos_buf", pages_infos_data_);
        sub.bind_ssbo("pages_free_buf", pages_free_data_);
        sub.bind_ssbo("pages_cached_buf", pages_cached_data_);
        sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* Convert the unordered tiles into a texture used during shading. Creates views. */
        PassSimple::Sub &sub = pass.sub("Finalize");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_FINALIZE));
        sub.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
        sub.bind_ssbo("pages_infos_buf", &pages_infos_data_);
        sub.bind_ssbo("statistics_buf", &statistics_buf_.current());
        sub.bind_ssbo("view_infos_buf", &shadow_multi_view_.matrices_ubo_get());
        sub.bind_ssbo("render_view_buf", &render_view_buf_);
        sub.bind_ssbo("tilemaps_clip_buf", &tilemap_pool.tilemaps_clip);
        sub.bind_image("tilemaps_img", &tilemap_pool.tilemap_tx);
        sub.push_constant("use_multi_viewport", GPU_multi_viewport_support());
        sub.dispatch(int3(1, 1, tilemap_pool.tilemaps_data.size()));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE | GPU_BARRIER_UNIFORM | GPU_BARRIER_TEXTURE_FETCH |
                    GPU_BARRIER_SHADER_IMAGE_ACCESS);
      }
      {
        /* Convert the unordered tiles into a texture used during shading. Creates views. */
        PassSimple::Sub &sub = pass.sub("RenderMap");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_RENDERMAP));
        sub.bind_ssbo("statistics_buf", &statistics_buf_.current());
        sub.bind_ssbo("render_view_buf", &render_view_buf_);
        sub.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
        sub.bind_ssbo("clear_dispatch_buf", &clear_dispatch_buf_);
        sub.bind_ssbo("tile_draw_buf", &tile_draw_buf_);
        sub.bind_ssbo("dst_coord_buf", &dst_coord_buf_);
        sub.bind_ssbo("src_coord_buf", &src_coord_buf_);
        sub.bind_ssbo("render_map_buf", &render_map_buf_);
        sub.dispatch(int3(1, 1, SHADOW_VIEW_MAX));
        sub.barrier(GPU_BARRIER_SHADER_STORAGE);
      }
      {
        /* Amend tilemap_tx content to support clipmap LODs. */
        PassSimple::Sub &sub = pass.sub("Amend");
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_TILEMAP_AMEND));
        sub.bind_image("tilemaps_img", tilemap_pool.tilemap_tx);
        sub.bind_ssbo("tilemaps_buf", tilemap_pool.tilemaps_data);
        sub.bind_ssbo("tilemaps_clip_buf", tilemap_pool.tilemaps_clip);
        sub.bind_resources(inst_.lights);
        /* Bind again using a writable binding. */
        sub.bind_ssbo("light_buf_write", &inst_.lights.culling_light_buf_);
        sub.dispatch(int3(1));
        sub.barrier(GPU_BARRIER_TEXTURE_FETCH | GPU_BARRIER_SHADER_STORAGE);
      }

      {
        /** Clear pages that need to be rendered. */
        PassSimple::Sub &sub = pass.sub("RenderClear");
        sub.framebuffer_set(&render_fb_);
        sub.state_set(DRW_STATE_WRITE_DEPTH | DRW_STATE_DEPTH_ALWAYS);
        sub.shader_set(inst_.shaders.static_shader_get(SHADOW_PAGE_CLEAR));
        sub.bind_ssbo("pages_infos_buf", pages_infos_data_);
        sub.bind_ssbo("dst_coord_buf", dst_coord_buf_);
        sub.bind_image("shadow_atlas_img", atlas_tx_);
        sub.dispatch(clear_dispatch_buf_);
        sub.barrier(GPU_BARRIER_SHADER_IMAGE_ACCESS);
      }
    }
  }

  debug_end_sync();

  static_sample_counter_ = 0;
  is_static_reusing_ = false;
  static_cache_valid_ = false;
  is_main_view_active_ = false;
  shadow_pool_overflowed_ = false;
  layer_rendered_this_sample_ = false;
  for (bool &unread : stats_slot_unread_) {
    unread = false;
  }
  cached_extent_ = int2(0);
  main_view_sample_index_ = 0;
  single_loop_zero_streak_ = 0;
  single_loop_ineligible_ = false;
  single_loop_safe_ = false;
  last_update_completed_ = false;
  max_possible_view_count_ = 0;
  for (auto i : IndexRange(tilemap_pool.tilemaps_data.size())) {
    max_possible_view_count_ += (tilemap_pool.tilemaps_data[i].projection_type ==
                                 SHADOW_PROJECTION_CUBEFACE) ?
                                    (SHADOW_TILEMAP_LOD + 1) :
                                    1;
  }
  const bool effective_shadow_jitter = data_.use_jitter && any_light_uses_jitter_;
  const bool static_f12_eligible =
      enabled_ && inst_.is_image_render && !inst_.is_viewport() && !inst_.is_baking() &&
      !inst_.camera.is_panoramic() && (inst_.scene->r.mode & R_MBLUR) == 0 &&
      !inst_.motion_blur.enabled() && !inst_.motion_blur.postfx_enabled() &&
      !inst_.depth_of_field.enabled() && !inst_.planar_probes.enabled() &&
      jittered_transparent_casters_.is_empty();
  /* Only allow speculative single-loop completion when shadow lights are non-jittered; jittered
   * lights can push view demand over 64 on any later sample and must use exact counts when
   * `max_possible_view_count_ > SHADOW_VIEW_MAX`. */
  can_arm_single_loop_ = static_f12_eligible && !effective_shadow_jitter;
  use_static_stride_ =
      static_f12_eligible && static_stride_ > 1 &&
      ((inst_.pipelines.deferred.closure_bits_get() & CLOSURE_SSS) == 0) &&
      !ELEM(inst_.debug_mode,
            eDebugMode::DEBUG_SHADOW_TILEMAPS,
            eDebugMode::DEBUG_SHADOW_VALUES,
            eDebugMode::DEBUG_SHADOW_TILE_RANDOM_COLOR,
            eDebugMode::DEBUG_SHADOW_TILEMAP_RANDOM_COLOR,
            eDebugMode::DEBUG_SHADOW_ATOMIC_COST,
            eDebugMode::DEBUG_LIGHT_CULLING) &&
      (static_stride_ <= int(inst_.sampling.sample_count()) / 4);

  vp_image_render_static_eligible_ = false;
  if (use_vp_shadow_cache_) {
    const int tilemap_count = int(tilemap_pool.tilemaps_data.size());
    bool any_tilemap_changed = (tilemap_count != vp_prev_tilemap_count_) ||
                               !tilemap_pool.tilemaps_unused.is_empty();
    if (!any_tilemap_changed) {
      for (int i : IndexRange(tilemap_count)) {
        const ShadowTileMapData &tm = tilemap_pool.tilemaps_data[i];
        if (tm.is_dirty || tm.grid_shift != int2(0)) {
          any_tilemap_changed = true;
          break;
        }
      }
    }
    vp_prev_tilemap_count_ = tilemap_count;

    const bool common_static_ok = !effective_shadow_jitter &&
                                  !inst_.camera.is_panoramic() &&
                                  jittered_transparent_casters_.is_empty() &&
                                  (inst_.debug_mode == eDebugMode::DEBUG_NONE) &&
                                  !inst_.planar_probes.enabled() &&
                                  !(inst_.volume.enabled() && inst_.volume.needs_shadow_tagging());
    vp_image_render_static_eligible_ = inst_.is_viewport_image_render && common_static_ok &&
                                       !inst_.depth_of_field.enabled();

    /* Include `!inst_.sampling.is_reset()` before `sampling.end_sync()` consumes the reset so
     * moved non-casting receivers, visibility changes, and world-sun edits invalidate reuse. */
    const bool clean_sync = !did_full_update && !vp_lights_dirty_ && !any_tilemap_changed &&
                            !inst_.sampling.is_reset() && past_casters_updated_.is_empty() &&
                            curr_casters_updated_.is_empty() &&
                            (inst_.sampling.sample_index() >= 1) && common_static_ok &&
                            !inst_.is_navigating && !inst_.is_transforming && !inst_.is_playback &&
                            !inst_.is_painting && !inst_.is_image_render &&
                            !inst_.is_viewport_image_render;
    vp_lights_dirty_ = false;
    if (clean_sync) {
      vp_this_frame_clean_ = true;
      vp_clean_streak_ = min_ii(vp_clean_streak_ + 1, 64);
    }
    else {
      reset_viewport_shadow_cache(inst_.is_viewport_image_render);
    }
  }
  else {
    vp_lights_dirty_ = false;
    vp_prev_tilemap_count_ = -1;
    reset_viewport_shadow_cache(false);
  }
}

void ShadowModule::retained_sync_view()
{
  past_casters_updated_.clear();
  curr_casters_updated_.clear();
  update_casters_ = true;
  end_sync(/*retained=*/true);
}

bool ShadowModule::can_delta_sync_transforms(Span<Object *> moved_objects) const
{
  if (!enabled_) {
    return true;
  }
  if (do_full_update_ || !jittered_transparent_casters_.is_empty()) {
    return false;
  }
  for (Object *ob : moved_objects) {
    if ((ob->visibility_flag & OB_HIDE_SHADOW) != 0) {
      continue;
    }
    ObjectRef ob_ref(ob, nullptr, nullptr);
    const ShadowObject *shadow_ob = objects_.lookup_ptr(ObjectKey(ob_ref));
    if (shadow_ob == nullptr || !shadow_ob->resource_handle.is_valid()) {
      return false;
    }
  }
  return true;
}

void ShadowModule::delta_sync_transforms(Span<Object *> moved_objects)
{
  past_casters_updated_.clear();
  curr_casters_updated_.clear();
  update_casters_ = true;
  if (enabled_) {
    for (Object *ob : moved_objects) {
      if ((ob->visibility_flag & OB_HIDE_SHADOW) != 0) {
        continue;
      }
      ObjectRef ob_ref(ob, nullptr, nullptr);
      const ShadowObject *shadow_ob = objects_.lookup_ptr(ObjectKey(ob_ref));
      if (shadow_ob != nullptr && shadow_ob->resource_handle.is_valid()) {
        past_casters_updated_.append(shadow_ob->resource_handle.raw());
        curr_casters_updated_.append(shadow_ob->resource_handle.raw());
      }
    }
  }
  end_sync(/*retained=*/true);
}

void ShadowModule::debug_end_sync()
{
  if (!ELEM(inst_.debug_mode,
            eDebugMode::DEBUG_SHADOW_TILEMAPS,
            eDebugMode::DEBUG_SHADOW_VALUES,
            eDebugMode::DEBUG_SHADOW_TILE_RANDOM_COLOR,
            eDebugMode::DEBUG_SHADOW_TILEMAP_RANDOM_COLOR,
            eDebugMode::DEBUG_SHADOW_ATOMIC_COST))
  {
    return;
  }

  /* Init but not filled if no active object. */
  debug_draw_ps_.init();

  int tilemap_index = -1;
  Object *object_active = inst_.draw_ctx->obact;
  if (object_active != nullptr) {
    ObjectKey object_key(ObjectRef(DEG_get_original(object_active)));
    if (inst_.lights.light_map_.contains(object_key)) {
      Light &light = inst_.lights.light_map_.lookup(object_key);
      if (light.tilemap_index < SHADOW_MAX_TILEMAP) {
        tilemap_index = light.tilemap_index;
      }
    }
  }

  if (tilemap_index == -1 && inst_.debug_mode != eDebugMode::DEBUG_SHADOW_ATOMIC_COST) {
    return;
  }

  DRWState state = DRW_STATE_WRITE_COLOR | DRW_STATE_WRITE_DEPTH | inst_.film.depth.test_state |
                   DRW_STATE_BLEND_CUSTOM;

  debug_draw_ps_.state_set(state);
  debug_draw_ps_.shader_set(inst_.shaders.static_shader_get(SHADOW_DEBUG));
  debug_draw_ps_.push_constant("debug_mode", int(inst_.debug_mode));
  debug_draw_ps_.push_constant("debug_tilemap_index", tilemap_index);
  debug_draw_ps_.bind_ssbo("tilemaps_buf", &tilemap_pool.tilemaps_data);
  debug_draw_ps_.bind_ssbo("tiles_buf", &tilemap_pool.tiles_data);
  debug_draw_ps_.bind_resources(inst_.uniform_data);
  debug_draw_ps_.bind_resources(inst_.hiz_buffer.front);
  debug_draw_ps_.bind_resources(inst_.lights);
  debug_draw_ps_.bind_resources(inst_.shadows);
  debug_draw_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);
}

void ShadowModule::check_shadow_pool_overflow(const ShadowStatistics &stats)
{
  if (stats.page_used_count > shadow_page_len_) {
    if (!shadow_pool_overflowed_) {
      shadow_pool_overflowed_ = true;
      use_static_stride_ = false;
      is_static_reusing_ = false;
      static_cache_valid_ = false;
      single_loop_ineligible_ = true;
      single_loop_safe_ = false;
    }
    inst_.info_append_i18n(
        "Error: Shadow buffer full, may result in missing shadows and lower "
        "performance. ({} / {})",
        stats.page_used_count,
        shadow_page_len_);
  }
}

bool ShadowModule::shadow_update_finished(int loop_count)
{
  if (loop_count >=
      int(divide_ceil_u(SHADOW_MAX_TILEMAP * (SHADOW_TILEMAP_LOD + 1), SHADOW_VIEW_MAX)))
  {
    /* We have reach the maximum theoretical number of updates.
     * This can indicate a problem in the statistic buffer read-back or update tagging. */
    inst_.info_append_i18n("Error: Reached max shadow updates.");
    return true;
  }

  if (!inst_.is_image_render && !inst_.is_light_bake) {
    /* For viewport, only run the shadow update once per redraw.
     * This avoids the stall from the read-back and freezes from long shadow update. */
    return true;
  }

  /* Compute exact upper bound on views that `tilemap_finalize_main` can emit:
   * directional tilemaps only ever evaluate LOD 0 (at most 1 view), while cubeface tilemaps
   * evaluate LODs 0..SHADOW_TILEMAP_LOD inclusive (at most SHADOW_TILEMAP_LOD + 1 views). */
  int max_updated_view_count = 0;
  for (auto i : IndexRange(tilemap_pool.tilemaps_data.size())) {
    max_updated_view_count += (tilemap_pool.tilemaps_data[i].projection_type ==
                               SHADOW_PROJECTION_CUBEFACE) ?
                                  (SHADOW_TILEMAP_LOD + 1) :
                                  1;
  }
  if (max_updated_view_count <= SHADOW_VIEW_MAX * loop_count) {
    /* There is enough shadow views to cover all tile-map updates.
     * No read-back needed as it is guaranteed that all of them will be updated. */
    return true;
  }

  if (loop_count == 1) {
    if (single_loop_safe_ && is_main_view_active_) {
      /* Verified zero outstanding views across two consecutive post-warmup samples on a static
       * non-jittered view and continuously checked by the 5-slot pipelined async readback: finish
       * in 1 loop without a synchronous GPU stall. */
      return true;
    }

    if (!can_arm_single_loop_ || single_loop_ineligible_ || !is_main_view_active_) {
      /* Do not synchronously stall on loop 1 when single-loop speculation cannot be armed (e.g.,
       * jittered shadow lights). For the common case `max_updated_view_count <= 2 *
       * SHADOW_VIEW_MAX`, resubmitting loop 2 exits via the exact upper bound with zero GPU
       * readback stalls. */
      return false;
    }

    /* Non-jittered static F12 warmup: `statistics_buf_.current().async_flush_to_host()` was
     * already issued after `tilemap_update_ps_` in loop 0. Read it to confirm view demand and arm
     * `single_loop_safe_` once two consecutive post-warmup samples report zero updates. */
    did_loop1_readback_ = true;
    statistics_buf_.current().read();
    stats_slot_unread_[0] = false;
    ShadowStatistics stats = statistics_buf_.current();

    check_shadow_pool_overflow(stats);

    if (shadow_pool_overflowed_ || stats.view_needed_count > SHADOW_VIEW_MAX - 8) {
      single_loop_ineligible_ = true;
      single_loop_safe_ = false;
      single_loop_zero_streak_ = 0;
    }
    else if (stats.view_needed_count > 0) {
      single_loop_zero_streak_ = 0;
    }
    else if (main_view_sample_index_ >= 2 && !layer_rendered_this_sample_) {
      single_loop_zero_streak_++;
    }

    needed_views_ = stats.view_needed_count;
  }

  if (loop_count == 2 && !did_loop1_readback_) {
    /* Read back loop 1's flushed statistics when `max_updated_view_count > 2 * SHADOW_VIEW_MAX`
     * to check whether additional iterations beyond loop 2 are still required. */
    statistics_buf_.current().read();
    stats_slot_unread_[0] = false;
    ShadowStatistics stats = statistics_buf_.current();

    check_shadow_pool_overflow(stats);

    needed_views_ = stats.view_needed_count;
  }

  /* Subtract the amount rendered during this iteration. */
  needed_views_ -= SHADOW_VIEW_MAX;
  /* We are finished if there is no view left to render. */
  return needed_views_ <= 0;
}

int ShadowModule::max_view_per_tilemap()
{
  if (inst_.is_image_render) {
    /* No need to limit updates per lights as we ensure all lights levels will be rendered.
     * is_image_render. */
    return SHADOW_TILEMAP_LOD;
  }
  /* For now very simple heuristic. Can be improved later by taking into consideration how many
   * tile-maps are updating, but we cannot know the ones updated by casters. */
  int potential_view_count = 0;
  for (auto i : IndexRange(tilemap_pool.tilemaps_data.size())) {
    if (tilemap_pool.tilemaps_data[i].projection_type == SHADOW_PROJECTION_CUBEFACE) {
      potential_view_count += SHADOW_TILEMAP_LOD;
    }
    else {
      potential_view_count += 1;
    }
  }
  int max_view_count = divide_ceil_u(SHADOW_VIEW_MAX, math::max(potential_view_count, 1));
  /* For viewport interactivity, have a hard maximum. This allows smoother experience. */
  if (inst_.is_transforming || inst_.is_navigating) {
    max_view_count = math::min(2, max_view_count);
  }
  /* For animation playback, we always want the maximum performance. */
  if (inst_.is_playback) {
    max_view_count = math::min(1, max_view_count);
  }

  return max_view_count;
}

void ShadowModule::ShadowView::compute_visibility(ObjectBoundsBuf &bounds,
                                                  ObjectInfosBuf &infos,
                                                  uint resource_len,
                                                  bool /*debug_freeze*/)
{
  GPU_debug_group_begin("View.compute_visibility");

  uint word_per_draw = this->visibility_word_per_draw();
  /* Switch between tightly packed and set of whole word per instance. */
  uint words_len = (view_len_ == 1) ? divide_ceil_u(resource_len, 32) :
                                      resource_len * word_per_draw;
  words_len = ceil_to_multiple_u(max_ii(1, words_len), 4);
  /* TODO(fclem): Resize to nearest pow2 to reduce fragmentation. */
  visibility_buf_.resize(words_len);

  const uint32_t data = 0xFFFFFFFFu;
  GPU_storagebuf_clear(visibility_buf_, data);

  if (do_visibility_) {
    gpu::Shader *shader = inst_.shaders.static_shader_get(SHADOW_VIEW_VISIBILITY);
    GPU_shader_bind(shader);
    GPU_shader_uniform_1i(shader, "resource_len", resource_len);
    GPU_storagebuf_bind(bounds, GPU_shader_get_ssbo_binding(shader, "bounds_buf"));
    GPU_storagebuf_bind(visibility_buf_, GPU_shader_get_ssbo_binding(shader, "visibility_buf"));
    GPU_storagebuf_bind(render_view_buf_, GPU_shader_get_ssbo_binding(shader, "render_view_buf"));
    GPU_storagebuf_bind(infos, DRW_OBJ_INFOS_SLOT);
    GPU_uniformbuf_bind(data_, DRW_VIEW_UBO_SLOT);
    GPU_uniformbuf_bind(culling_, DRW_VIEW_CULLING_UBO_SLOT);
    GPU_compute_dispatch(shader, divide_ceil_u(resource_len, DRW_VISIBILITY_GROUP_SIZE), 1, 1);
    GPU_memory_barrier(GPU_BARRIER_SHADER_STORAGE);
  }

  GPU_debug_group_end();
}

uint64_t ShadowModule::static_halton_index(uint64_t sample) const
{
  if (!use_static_stride_ || shadow_pool_overflowed_ || static_stride_ <= 1 ||
      !inst_.main_view.gbuf_reuse_enabled())
  {
    return sample;
  }
  /* Phase-lock shadow jitter Halton stratification strictly to ShadingView's GBuffer reuse
   * schedule so reused shadow samples share identical camera, depth, and HiZ state. */
  return inst_.main_view.gbuf_halton_index(sample);
}

void ShadowModule::set_view(View &view,
                            int2 extent,
                            bool is_main_shading_view,
                            bool gbuffer_reused)
{
  data_.film_pixel_radius = view.screen_pixel_radius(extent);
  layer_rendered_this_sample_ = false;
  last_update_completed_ = false;
  is_main_view_active_ = is_main_shading_view;

  if (is_main_shading_view) {
    main_view_sample_index_++;
    single_loop_safe_ = can_arm_single_loop_ && !single_loop_ineligible_ &&
                        !shadow_pool_overflowed_ && (single_loop_zero_streak_ >= 2);
  }
  else {
    single_loop_safe_ = false;
    if (use_vp_shadow_cache_) {
      /* A probe or secondary view overwrites `culling_light_buf_` and `tilemaps_img`. */
      reset_viewport_shadow_cache(false);
    }
  }

  if (use_vp_shadow_cache_ && is_main_shading_view) {
    if (vp_renders_this_sample_ > 0) {
      vp_renders_prev_sample_ = vp_renders_this_sample_;
      vp_renders_this_sample_ = 0;
    }
    const CameraData &cam = inst_.camera.data_get();
    const bool cam_changed = !equals_m4m4(vp_cached_viewmat_.ptr(), cam.viewmat.ptr()) ||
                             !equals_m4m4(vp_cached_winmat_.ptr(), cam.winmat.ptr()) ||
                             (extent != vp_cached_extent_);
    if (cam_changed) {
      vp_cached_viewmat_ = cam.viewmat;
      vp_cached_winmat_ = cam.winmat;
      vp_cached_extent_ = extent;
      reset_viewport_shadow_cache(false);
    }
    const bool reuse_interactive = vp_this_frame_clean_ && vp_static_cache_valid_ &&
                                   !vp_pool_overflowed_ && !inst_.camera.is_panoramic() &&
                                   (vp_renders_prev_sample_ == 1) &&
                                   (inst_.sampling.sample_index() >= 2);
    const bool reuse_vp_render = vp_image_render_static_eligible_ && vp_static_cache_valid_ &&
                                 !shadow_pool_overflowed_ && !vp_pool_overflowed_ &&
                                 (vp_renders_prev_sample_ == 1) && (main_view_sample_index_ >= 3);
    if (reuse_interactive || reuse_vp_render) {
      is_static_reusing_ = true;
      return;
    }
    is_static_reusing_ = false;
    return;
  }

  if (!is_main_shading_view || !use_static_stride_ || shadow_pool_overflowed_ ||
      inst_.planar_probes.enabled() || !inst_.main_view.gbuf_reuse_enabled())
  {
    is_static_reusing_ = false;
    static_cache_valid_ = false;
    return;
  }

  if (extent != cached_extent_) {
    static_sample_counter_ = 0;
    static_cache_valid_ = false;
    cached_extent_ = extent;
  }

  static_sample_counter_++;
  const bool volume_needs_update = inst_.volume.enabled() &&
                                   inst_.volume.needs_shadow_tagging() &&
                                   !inst_.volume.is_static_cached();
  /* Only skip light culling and receiver tagging when GBuffer (and thus camera projection, depth,
   * and HiZ) is reused verbatim from the preceding update sample. Multi-layer scenes with per-
   * sample AA jitter run current-view culling & tagging and natively reuse valid physical pages. */
  if (gbuffer_reused && static_cache_valid_ && !volume_needs_update) {
    is_static_reusing_ = true;
  }
  else {
    is_static_reusing_ = false;
    static_cache_valid_ = false;
  }
}

void ShadowModule::render(View &view, int2 extent)
{
  if (enabled_ == false) {
    /* All lights have been tagged to have no shadow. */
    last_update_completed_ = true;
    return;
  }

  if (tilemap_pool.tilemaps_data.is_empty() && tilemap_pool.tilemaps_unused.is_empty()) {
    /* No shadow-casting tilemaps to update or free: in viewport mode, clear & flush statistics so
     * ShadowModule::init() readback never stalls or observes stale overflow warnings. Always
     * preserve HiZ update guarantee for callers. */
    last_update_completed_ = true;
    if (inst_.is_viewport()) {
      statistics_buf_.current().clear_to_zero();
      statistics_buf_.current().async_flush_to_host();
      vp_stats_slot_written_[0] = true;
      vp_stats_slot_clean_[0] = false;
    }
    inst_.hiz_buffer.update();
    return;
  }

  if (is_static_reusing_) {
    last_update_completed_ = true;
    inst_.hiz_buffer.update();
    return;
  }

  if (use_vp_shadow_cache_ && is_main_view_active_) {
    vp_renders_this_sample_++;
  }

  input_depth_extent_ = extent;

  gpu::FrameBuffer *prev_fb = GPU_framebuffer_active_get();

  dispatch_depth_scan_size_ = int3(math::divide_ceil(extent, int2(SHADOW_DEPTH_SCAN_GROUP_SIZE)),
                                   1);
  max_view_per_tilemap_ = max_view_per_tilemap();

  usage_tag_fb_resolution_ = math::divide_ceil(extent, int2(std::exp2(usage_tag_fb_lod_)));
  usage_tag_fb.ensure(usage_tag_fb_resolution_);

  /* Create attachment-less framebuffer. */
  render_fb_.ensure(int2(SHADOW_TILEMAP_RES * shadow_page_size_));

  update_tag_fb_.ensure(int2(SHADOW_TILEMAP_RES));

  inst_.hiz_buffer.update();

  needed_views_ = 0;
  did_loop1_readback_ = false;
  int loop_count = 0;
  do {
    GPU_debug_group_begin("Shadow");
    {
      GPU_uniformbuf_clear_to_zero(shadow_multi_view_.matrices_ubo_get());
      GPU_storagebuf_clear(render_map_buf_, 0xFFFFFFFFu);

      run_tagging_ = (loop_count == 0);

      inst_.manager->submit(tilemap_setup_ps_, view);
      if (loop_count == 0) {
        if (assign_if_different(update_casters_, false)) {
          /* Run caster update only once. */
          /* TODO(fclem): There is an  optimization opportunity here where we can
           * test casters only against the static tile-maps instead of all of them. */
          inst_.manager->submit(caster_update_ps_, view);
        }
        inst_.manager->submit(jittered_transparent_caster_update_ps_, view);
        inst_.manager->submit(update_propagate_ps_, view);
        inst_.manager->submit(tilemap_usage_ps_, view);
        if (!inst_.volume.is_static_cached()) {
          inst_.manager->submit(tilemap_usage_volume_ps_, view);
        }
      }
      inst_.manager->submit(tilemap_update_ps_, view);

      shadow_multi_view_.compute_procedural_bounds();

      statistics_buf_.current().async_flush_to_host();
      if (inst_.is_viewport()) {
        vp_stats_slot_written_[0] = true;
        vp_stats_slot_clean_[0] = inst_.is_viewport_image_render ?
                                      vp_image_render_static_eligible_ :
                                      vp_this_frame_clean_;
      }
      else if (!inst_.is_baking()) {
        stats_slot_unread_[0] = true;
      }

      /* Flush every loop as these passes are very heavy. */
      bool use_flush = loop_count != 0;

      if (use_flush) {
        GPU_flush();
      }

      GPU_framebuffer_bind(render_fb_);
      const int4 &largest_viewport = multi_viewports_[SHADOW_TILEMAP_LOD];
      if (GPU_multi_viewport_support()) {
        GPU_framebuffer_multi_viewports_set(render_fb_,
                                            reinterpret_cast<int (*)[4]>(multi_viewports_.data()));
      }
      else {
        /* Fallback for GPU's that do not support multiViewport. Always render to the largest
         * viewport. This spawns a lot more fragment shaders, but at least we can draw the
         * correct shadows on these systems. See #163697. */
        GPU_framebuffer_viewport_set(render_fb_,
                                     largest_viewport.x,
                                     largest_viewport.y,
                                     largest_viewport.z,
                                     largest_viewport.w);
      }

      inst_.pipelines.shadow.render(shadow_multi_view_);

      if (use_flush) {
        GPU_flush();
      }

      GPU_memory_barrier(GPU_BARRIER_SHADER_IMAGE_ACCESS | GPU_BARRIER_TEXTURE_FETCH);
    }
    GPU_debug_group_end();

    loop_count++;

  } while (!shadow_update_finished(loop_count));

  last_update_completed_ = (inst_.is_image_render || inst_.is_light_bake) ||
                           ((max_view_per_tilemap_ >= SHADOW_TILEMAP_LOD) &&
                            (max_possible_view_count_ <= SHADOW_VIEW_MAX));

  /* Pipelined zero-stall overflow & completion check for F12 renders (detects shadow pool
   * exhaustion or view-demand spikes even when max_updated_view_count <= SHADOW_VIEW_MAX or
   * single_loop_safe_ avoids the synchronous loop_count == 1 read). */
  if (!inst_.is_viewport() && !inst_.is_baking()) {
    statistics_buf_.swap();
    const bool prev_unread = stats_slot_unread_[0];
    for (int i = 0; i < 4; i++) {
      stats_slot_unread_[i] = stats_slot_unread_[i + 1];
    }
    stats_slot_unread_[4] = prev_unread;
    if (stats_slot_unread_[0]) {
      statistics_buf_.current().read();
      stats_slot_unread_[0] = false;
      const ShadowStatistics &stats = statistics_buf_.current();
      check_shadow_pool_overflow(stats);
      if (stats.view_needed_count > 0) {
        single_loop_zero_streak_ = 0;
        if (stats.view_needed_count > SHADOW_VIEW_MAX - 8) {
          single_loop_ineligible_ = true;
        }
        single_loop_safe_ = false;
      }
    }
  }
  else if (inst_.is_viewport_image_render && !inst_.is_baking()) {
    /* Viewport Render Image loops multiple samples without calling init()/end_sync(): verify
     * zero outstanding shadow views and no pool overflow via the 5-slot ring before arming
     * `vp_static_cache_valid_` for reuse. */
    statistics_buf_.swap();
    const bool w0 = vp_stats_slot_written_[0];
    const bool c0 = vp_stats_slot_clean_[0];
    for (int i = 0; i < 4; i++) {
      vp_stats_slot_written_[i] = vp_stats_slot_written_[i + 1];
      vp_stats_slot_clean_[i] = vp_stats_slot_clean_[i + 1];
    }
    vp_stats_slot_written_[4] = w0;
    vp_stats_slot_clean_[4] = c0;
    if (vp_stats_slot_written_[0]) {
      const bool slot_clean = vp_stats_slot_clean_[0];
      vp_stats_slot_written_[0] = false;
      vp_stats_slot_clean_[0] = false;
      statistics_buf_.current().read();
      const ShadowStatistics &stats = statistics_buf_.current();
      check_shadow_pool_overflow(stats);
      if (stats.page_used_count > shadow_page_len_) {
        vp_pool_overflowed_ = true;
        vp_static_cache_valid_ = false;
      }
      else if (stats.view_needed_count > 0) {
        vp_static_cache_valid_ = false;
      }
      else if (slot_clean && !shadow_pool_overflowed_ && !vp_pool_overflowed_ &&
               vp_renders_this_sample_ == 1)
      {
        vp_static_cache_valid_ = true;
      }
    }
  }

  if (is_main_view_active_) {
    layer_rendered_this_sample_ = true;
  }
  if (use_static_stride_ && is_main_view_active_ && !shadow_pool_overflowed_) {
    static_cache_valid_ = true;
  }

  if (prev_fb) {
    GPU_framebuffer_bind(prev_fb);
  }
}

void ShadowModule::debug_draw(View &view, gpu::FrameBuffer *view_fb)
{

  switch (inst_.debug_mode) {
    case DEBUG_SHADOW_TILEMAPS:
      inst_.info_append(
          "Debug Mode: Shadow Tilemap (active light)\n"
          " - Green: Used\n"
          " - Yellow: Used & Updated\n"
          " - Purple: Cached\n");
      break;
    case DEBUG_SHADOW_VALUES:
      inst_.info_append("Debug Mode: Shadow Values (active light)");
      break;
    case DEBUG_SHADOW_TILE_RANDOM_COLOR:
      inst_.info_append("Debug Mode: Shadow Tile Random Color (active light)");
      break;
    case DEBUG_SHADOW_TILEMAP_RANDOM_COLOR:
      inst_.info_append("Debug Mode: Shadow Tilemap Random Color (active light)");
      break;
    case DEBUG_SHADOW_ATOMIC_COST:
      inst_.info_append(
          "Debug Mode: Shadow Atomic Cost\n"
          " - Blue: Low\n"
          " - Red: Medium\n"
          " - White: High");
      break;
    default:
      return;
  }

  inst_.hiz_buffer.update();

  GPU_framebuffer_bind(view_fb);
  inst_.manager->submit(debug_draw_ps_, view);
}

/** \} */

}  // namespace blender::eevee
