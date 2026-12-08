/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Angelo: Scatter's foliage paint stroke core (GEO_scatter_paint.hh).
 */

#include <algorithm>
#include <cmath>

#include "BLI_math_base.hh"
#include "BLI_math_quaternion.hh"
#include "BLI_math_rotation.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_math_vector.hh"
#include "BLI_rand.hh"
#include "BLI_set.hh"

#include "GEO_scatter_paint.hh"

namespace blender::geometry::scatter_paint {

SpacingGrid::SpacingGrid(const Span<float> layer_radius) : layer_radius_(layer_radius)
{
  float largest = 0.0f;
  for (const float radius : layer_radius_) {
    largest = std::max(largest, radius);
  }
  /* Two points meet within the sum of their radii, at most twice the largest: one cell of that side around a
   * point's own covers every point it can meet. A layer with no radius still hashes into finite cells. */
  cell_size_ = std::max(2.0f * largest, 1e-4f);
}

float SpacingGrid::layer_radius(const int layer) const
{
  return (layer >= 0 && layer < layer_radius_.size()) ? layer_radius_[layer] : 0.0f;
}

int SpacingGrid::size() const
{
  return size_;
}

/* A cell index, clamped so a far point in small cells never overflows: points past the limit share edge cells,
 * which only costs time, as every lookup still measures exact distances. */
static int cell_index(const float value, const float cell_size)
{
  constexpr double limit = double(1 << 30);
  return int(std::clamp(std::floor(double(value) / double(cell_size)), -limit, limit));
}

int3 SpacingGrid::cell_of(const float3 &position) const
{
  return int3(cell_index(position.x, cell_size_),
              cell_index(position.y, cell_size_),
              cell_index(position.z, cell_size_));
}

void SpacingGrid::insert(const int id, const float3 &position, const int layer)
{
  cells_.lookup_or_add_default(this->cell_of(position)).append({id, position, layer});
  size_++;
}

void SpacingGrid::erase(const int id, const float3 &position)
{
  Vector<Entry> *cell = cells_.lookup_ptr(this->cell_of(position));
  if (cell == nullptr) {
    return;
  }
  for (const int64_t i : cell->index_range()) {
    if ((*cell)[i].id == id) {
      cell->remove_and_reorder(i);
      size_--;
      if (cell->is_empty()) {
        cells_.remove(this->cell_of(position));
      }
      return;
    }
  }
}

void SpacingGrid::points_within(const float3 &center,
                                const float radius,
                                const FunctionRef<void(int, const float3 &, int)> fn) const
{
  const int3 low = this->cell_of(center - float3(radius));
  const int3 high = this->cell_of(center + float3(radius));
  const float radius_squared = radius * radius;
  /* A brush wide against the cells (a layer with no spacing has 0.0001-unit cells) spans more cells than hold
   * points: walk the occupied ones instead, so a query never costs more than the points painted. */
  const double span = (double(high.x) - low.x + 1.0) * (double(high.y) - low.y + 1.0) *
                      (double(high.z) - low.z + 1.0); /* Up to 2^93: no integer holds it. */
  if (span > double(cells_.size())) {
    for (const auto item : cells_.items()) {
      const int3 &key = item.key;
      if (key.x < low.x || key.x > high.x || key.y < low.y || key.y > high.y || key.z < low.z ||
          key.z > high.z)
      {
        continue;
      }
      for (const Entry &entry : item.value) {
        if (math::distance_squared(entry.position, center) < radius_squared) {
          fn(entry.id, entry.position, entry.layer);
        }
      }
    }
    return;
  }
  for (int x = low.x; x <= high.x; x++) {
    for (int y = low.y; y <= high.y; y++) {
      for (int z = low.z; z <= high.z; z++) {
        const Vector<Entry> *cell = cells_.lookup_ptr(int3(x, y, z));
        if (cell == nullptr) {
          continue;
        }
        for (const Entry &entry : *cell) {
          if (math::distance_squared(entry.position, center) < radius_squared) {
            fn(entry.id, entry.position, entry.layer);
          }
        }
      }
    }
  }
}

bool SpacingGrid::is_free(const float3 &position, const int layer) const
{
  const float own = this->layer_radius(layer);
  const int3 cell = this->cell_of(position);
  for (int x = cell.x - 1; x <= cell.x + 1; x++) {
    for (int y = cell.y - 1; y <= cell.y + 1; y++) {
      for (int z = cell.z - 1; z <= cell.z + 1; z++) {
        const Vector<Entry> *entries = cells_.lookup_ptr(int3(x, y, z));
        if (entries == nullptr) {
          continue;
        }
        for (const Entry &entry : *entries) {
          const float reach = own + this->layer_radius(entry.layer);
          if (math::distance_squared(entry.position, position) < reach * reach) {
            return false;
          }
        }
      }
    }
  }
  return true;
}

float falloff(const float distance, const float hardness)
{
  if (distance >= 1.0f) {
    return 0.0f;
  }
  const float hard = std::clamp(hardness, 0.0f, 1.0f);
  if (distance <= hard) {
    return 1.0f;
  }
  if (hard >= 1.0f) {
    return 1.0f;
  }
  const float t = 1.0f - (distance - hard) / (1.0f - hard);
  return t * t * (3.0f - 2.0f * t); /* Smooth step: no edge at the rim or the hard core's border. */
}

Vector<int> place(SpacingGrid &grid,
                  const Span<Candidate> candidates,
                  const int layer,
                  const float strength,
                  const int first_id,
                  const uint32_t seed)
{
  RandomNumberGenerator rng(seed);
  const float chance = std::clamp(strength, 0.0f, 1.0f);
  Vector<int> placed;
  for (const int64_t i : candidates.index_range()) {
    const Candidate &candidate = candidates[i];
    /* Drawn first, for every candidate, so a candidate's draw never depends on which earlier ones were placed. */
    const float draw = rng.get_float();
    if (draw >= chance * std::clamp(candidate.weight, 0.0f, 1.0f)) {
      continue;
    }
    if (!grid.is_free(candidate.position, layer)) {
      continue;
    }
    grid.insert(first_id + int(placed.size()), candidate.position, layer);
    placed.append(int(i));
  }
  return placed;
}

static bool candidate_visible(const float3 &pos, const RemovalFilter &filter, float &r_screen_frac)
{
  for (const float4 &plane : filter.clip_planes) {
    if (double(plane.x) * pos.x + double(plane.y) * pos.y + double(plane.z) * pos.z +
            double(plane.w) <=
        0.0)
    {
      return false;
    }
  }
  r_screen_frac = 0.0f;
  if (!filter.has_screen_circle) {
    return true;
  }
  const double *m = filter.local_to_clip;
  const double cx = m[0] * pos.x + m[1] * pos.y + m[2] * pos.z + m[3];
  const double cy = m[4] * pos.x + m[5] * pos.y + m[6] * pos.z + m[7];
  const double cz = m[8] * pos.x + m[9] * pos.y + m[10] * pos.z + m[11];
  const double cw = m[12] * pos.x + m[13] * pos.y + m[14] * pos.z + m[15];
  if (cw <= 1e-12 || cz < -cw || cz > cw) {
    return false;
  }
  const double px = (cx / cw + 1.0) * 0.5 * double(filter.region_size.x);
  const double py = (cy / cw + 1.0) * 0.5 * double(filter.region_size.y);
  const double dx = px - double(filter.cursor_px.x);
  const double dy = py - double(filter.cursor_px.y);
  const double r = double(filter.radius_px);
  if (r <= 0.0 || dx * dx + dy * dy >= r * r) {
    return false;
  }
  r_screen_frac = float(std::sqrt(dx * dx + dy * dy) / r);
  return true;
}

Vector<int> erase(const SpacingGrid &grid,
                  const float3 &center,
                  const float radius,
                  const float hardness,
                  const float strength,
                  const int layer,
                  const uint32_t seed,
                  const RemovalFilter &filter)
{
  struct Hit {
    int id;
    float weight;
  };
  Vector<Hit> hits;
  grid.points_within(center, radius, [&](const int id, const float3 &position, const int point_layer) {
    if (layer >= 0 && point_layer != layer) {
      return;
    }
    float screen_frac = 0.0f;
    if (!candidate_visible(position, filter, screen_frac)) {
      return;
    }
    const float dist = std::max(math::distance(position, center) / std::max(radius, 1e-9f),
                                screen_frac);
    hits.append({id, falloff(dist, hardness)});
  });
  /* The draws follow the ids, never the hash's own order, so the same points give the same result. */
  std::sort(hits.begin(), hits.end(), [](const Hit &a, const Hit &b) { return a.id < b.id; });
  RandomNumberGenerator rng(seed);
  const float chance = std::clamp(strength, 0.0f, 1.0f);
  Vector<int> removed;
  for (const Hit &hit : hits) {
    if (rng.get_float() < chance * hit.weight) {
      removed.append(hit.id);
    }
  }
  return removed;
}

Vector<int> thin(const SpacingGrid &grid,
                 const float3 &center,
                 const float radius,
                 const float hardness,
                 const float strength,
                 const float relax,
                 const int layer,
                 const uint32_t seed,
                 const RemovalFilter &filter)
{
  struct Point {
    int id;
    float3 position;
    int layer;
    float screen_frac;
  };
  Vector<Point> inside;
  grid.points_within(center, radius, [&](const int id, const float3 &position, const int point_layer) {
    if (layer >= 0 && point_layer != layer) {
      return;
    }
    float screen_frac = 0.0f;
    if (!candidate_visible(position, filter, screen_frac)) {
      return;
    }
    inside.append({id, position, point_layer, screen_frac});
  });
  std::sort(inside.begin(), inside.end(), [](const Point &a, const Point &b) { return a.id < b.id; });
  RandomNumberGenerator rng(seed);
  const float chance = std::clamp(strength, 0.0f, 1.0f);
  Set<int> removed;
  Vector<int> order;
  for (const Point &point : inside) {
    const float draw = rng.get_float(); /* Drawn for every point: one point's draw never depends on another's. */
    if (removed.contains(point.id)) {
      continue;
    }
    const float reach = std::max(relax, 0.0f) * 2.0f * grid.layer_radius(point.layer);
    bool crowded = false;
    grid.points_within(point.position, reach, [&](const int id, const float3 & /*position*/, const int other) {
      /* A neighbour already removed in this call frees the point: of two crowded points only one ever goes. */
      if (id != point.id && other == point.layer && !removed.contains(id)) {
        crowded = true;
      }
    });
    if (!crowded) {
      continue;
    }
    const float dist = std::max(math::distance(point.position, center) / std::max(radius, 1e-9f),
                                point.screen_frac);
    const float weight = falloff(dist, hardness);
    if (draw < chance * weight) {
      removed.add(point.id);
      order.append(point.id);
    }
  }
  return order;
}

static math::Quaternion align_to(const float3 &normal, const float factor)
{
  /* As Geometry Nodes' Align Rotation to Vector with the Z axis and an automatic pivot, from no rotation. */
  if (math::is_zero(normal)) {
    return math::Quaternion::identity();
  }
  const float3 old_axis(0.0f, 0.0f, 1.0f);
  const float3 new_axis = math::normalize(normal);
  float3 axis = math::cross_high_precision(old_axis, new_axis);
  if (math::is_zero(axis)) {
    axis = math::cross_high_precision(old_axis, float3(1.0f, 0.0f, 0.0f));
    if (math::is_zero(axis)) {
      axis = math::cross_high_precision(old_axis, float3(0.0f, 1.0f, 0.0f));
    }
  }
  const float angle = factor * angle_normalized_v3v3(old_axis, new_axis);
  return math::to_quaternion(math::AxisAngle(math::normalize(axis), angle));
}

void instance_values(const Span<Candidate> candidates,
                     const Span<int> placed,
                     const Span<float> asset_weights,
                     const InstanceSettings &settings,
                     const uint32_t seed,
                     MutableSpan<int> r_asset,
                     MutableSpan<math::Quaternion> r_rotation,
                     MutableSpan<float> r_scale)
{
  float total = 0.0f;
  for (const float weight : asset_weights) {
    total += std::max(weight, 0.0f);
  }
  RandomNumberGenerator rng(seed);
  for (const int64_t i : placed.index_range()) {
    const Candidate &candidate = candidates[placed[i]];
    /* Five draws per point in a fixed order, so a point's values never depend on the settings of another. */
    const float pick = rng.get_float();
    const float yaw = rng.get_float() * std::max(settings.yaw, 0.0f);
    const float lean_x = (rng.get_float() * 2.0f - 1.0f) * std::max(settings.tilt, 0.0f);
    const float lean_y = (rng.get_float() * 2.0f - 1.0f) * std::max(settings.tilt, 0.0f);
    const float size = rng.get_float();

    int asset = 0;
    if (total > 0.0f && asset_weights.size() > 1) {
      float running = 0.0f;
      for (const int64_t a : asset_weights.index_range().drop_back(1)) {
        running += std::max(asset_weights[a], 0.0f);
        asset += (pick >= running / total) ? 1 : 0;
      }
    }
    r_asset[i] = asset;

    math::Quaternion rotation = align_to(candidate.normal, std::clamp(settings.align, 0.0f, 1.0f));
    if (settings.yaw > 0.0f) {
      rotation = rotation * math::to_quaternion(math::AxisAngle(float3(0.0f, 0.0f, 1.0f), yaw));
    }
    if (settings.tilt > 0.0f) {
      rotation = rotation * math::to_quaternion(math::EulerXYZ(lean_x, lean_y, 0.0f));
    }
    r_rotation[i] = math::normalize(rotation);
    r_scale[i] = settings.scale_min + (settings.scale_max - settings.scale_min) * size;
  }
}

}  // namespace blender::geometry::scatter_paint
