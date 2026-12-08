/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup geo
 *
 * Angelo: the stroke core of Scatter's foliage paint brush (doc/angelo/scatter.rst, "Paint"). A scatter system's
 * painted instances are points of its own mesh, each of a layer; two points meet when they are closer than the sum of
 * their layers' collision radii, as the procedural layers keep apart. The brush hands this core the surface samples it
 * found under the cursor; the core decides which are placed (their draw, then the spacing against every point placed
 * so far), which existing points an erase or a smooth removes, and each placed point's asset, rotation and scale.
 * Plain arrays in, plain arrays out: the binding (`_bpy._angelo_scatter_paint`) applies them to the mesh.
 */

#include "BLI_function_ref.hh"
#include "BLI_map.hh"
#include "BLI_math_quaternion_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender::geometry::scatter_paint {

/**
 * Points by id, kept apart by layer. A hash of cubic cells whose side is twice the largest radius, so every point
 * that can meet a query point lies in the 27 cells around it: a spacing test reads a handful of points whatever the
 * total (100,000 painted instances stay interactive).
 */
class SpacingGrid {
 public:
  explicit SpacingGrid(Span<float> layer_radius);

  /** Point `id` (ids are the caller's, unique while inserted) at `position`, of `layer`. */
  void insert(int id, const float3 &position, int layer);
  /** Point `id`, inserted at `position`, gone. */
  void erase(int id, const float3 &position);
  /** No point within the sum of its layer's radius and `layer`'s of `position`. */
  bool is_free(const float3 &position, int layer) const;
  /** Every point closer than `radius` to `center`, as `(id, position, layer)`. */
  void points_within(const float3 &center,
                     float radius,
                     FunctionRef<void(int, const float3 &, int)> fn) const;
  float layer_radius(int layer) const;
  int size() const;

 private:
  struct Entry {
    int id;
    float3 position;
    int layer;
  };
  int3 cell_of(const float3 &position) const;

  Vector<float> layer_radius_;
  float cell_size_;
  Map<int3, Vector<Entry>> cells_;
  int size_ = 0;
};

/** A surface sample under the brush, in the system's own space, with the brush's falloff there (0 to 1). */
struct Candidate {
  float3 position;
  float3 normal;
  float weight;
};

/** The brush's smooth falloff: 1 at the centre, 0 at the rim; `hardness` 0 to 1 keeps the full strength over that
 * share of the radius first. `distance` is in units of the radius. */
float falloff(float distance, float hardness);

/**
 * Paint: the indices of `candidates` placed, in order. Each is drawn with probability `strength` x its weight, then
 * placed only if no point (inserted in `grid`, or placed earlier in this call) is within the sum of both layers'
 * radii. Placed points are inserted into `grid` with ids `first_id`, `first_id + 1`, ...
 */
Vector<int> place(SpacingGrid &grid,
                  Span<Candidate> candidates,
                  int layer,
                  float strength,
                  int first_id,
                  uint32_t seed);

/** Optional hand-brush filter for Erase and Smooth, in the system's own space: a point is eligible for removal only
 * when it lies on the positive side of every clip plane (`dot(p.xyz, pos) + p.w > 0`) and, when `has_screen_circle`
 * is true, projects within the viewport's clip depth and strictly inside the drawn 2D circle around `cursor_px`. */
struct RemovalFilter {
  Span<float4> clip_planes;
  bool has_screen_circle = false;
  double local_to_clip[16] = {};
  float2 region_size = float2(0.0f);
  float2 cursor_px = float2(0.0f);
  float radius_px = 0.0f;
};

/**
 * Erase: the ids of points within `radius` of `center` (of `layer`, or every layer when it is negative), each drawn
 * with probability `strength` x the falloff at its distance. The caller removes them, from `grid` too.
 */
Vector<int> erase(const SpacingGrid &grid,
                  const float3 &center,
                  float radius,
                  float hardness,
                  float strength,
                  int layer,
                  uint32_t seed,
                  const RemovalFilter &filter = {});

/**
 * Smooth: thins clumps. The ids of points within `radius` of `center` (of `layer`, or every layer when negative)
 * whose nearest point of the same layer is closer than `relax` x twice their layer's radius, each drawn with
 * probability `strength` x the falloff; of two such neighbours, only one is ever chosen in a call.
 */
Vector<int> thin(const SpacingGrid &grid,
                 const float3 &center,
                 float radius,
                 float hardness,
                 float strength,
                 float relax,
                 int layer,
                 uint32_t seed,
                 const RemovalFilter &filter = {});

/** How a placed point is turned and sized, exactly as the procedural layers turn theirs (scatter_nodes._rotation): an
 * asset drawn by weight, a scale in [min, max], the system's Z axis turned toward the surface normal by `align` (0 to
 * 1; Align Rotation to Vector's factor), then a random yaw in [0, `yaw`) about its own Z, then a lean of up to `tilt`
 * radians about its own X and Y. */
struct InstanceSettings {
  float scale_min = 1.0f;
  float scale_max = 1.0f;
  float align = 0.0f;
  float yaw = 0.0f;
  float tilt = 0.0f;
};

/** For each of `placed` (indices into `candidates`), its asset index (drawn by `asset_weights`), its rotation and
 * its uniform scale, written in order to the three outputs (each `placed.size()` long). */
void instance_values(Span<Candidate> candidates,
                     Span<int> placed,
                     Span<float> asset_weights,
                     const InstanceSettings &settings,
                     uint32_t seed,
                     MutableSpan<int> r_asset,
                     MutableSpan<math::Quaternion> r_rotation,
                     MutableSpan<float> r_scale);

}  // namespace blender::geometry::scatter_paint
