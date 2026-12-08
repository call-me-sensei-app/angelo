/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>

#include "testing/testing.h"

#include "BLI_array.hh"
#include "BLI_math_quaternion.hh"
#include "BLI_math_rotation.hh"
#include "BLI_math_vector.hh"
#include "BLI_rand.hh"
#include "BLI_vector.hh"

#include "GEO_scatter_paint.hh"

namespace blender::geometry::scatter_paint::tests {

/** `count` samples spread over a square of side `size` on the ground, the brush's full weight on each. */
static Vector<Candidate> ground_samples(const int count, const float size, const uint32_t seed)
{
  RandomNumberGenerator rng(seed);
  Vector<Candidate> samples;
  for (int i = 0; i < count; i++) {
    samples.append({float3(rng.get_float() * size, rng.get_float() * size, 0.0f), float3(0, 0, 1), 1.0f});
  }
  return samples;
}

static Vector<float3> placed_positions(const Span<Candidate> samples, const Span<int> placed)
{
  Vector<float3> positions;
  for (const int i : placed) {
    positions.append(samples[i].position);
  }
  return positions;
}

TEST(scatter_paint, placed_points_never_meet_within_or_across_layers_or_dabs)
{
  const Vector<float> radii = {0.5f, 0.2f};
  SpacingGrid grid(radii);
  Vector<float3> positions;
  Vector<int> layers;
  int next_id = 0;
  for (int dab = 0; dab < 12; dab++) {
    const int layer = dab % 2;
    const Vector<Candidate> samples = ground_samples(400, 8.0f, 100 + dab);
    const Vector<int> placed = place(grid, samples, layer, 1.0f, next_id, 7 + dab);
    next_id += int(placed.size());
    for (const float3 &p : placed_positions(samples, placed)) {
      positions.append(p);
      layers.append(layer);
    }
  }
  EXPECT_EQ(grid.size(), positions.size());
  EXPECT_GT(positions.size(), 40);
  for (const int i : positions.index_range()) {
    for (const int j : positions.index_range().drop_front(i + 1)) {
      EXPECT_GE(math::distance(positions[i], positions[j]) + 1e-5f, radii[layers[i]] + radii[layers[j]]);
    }
  }
}

TEST(scatter_paint, strength_sets_how_many_of_the_free_samples_are_placed)
{
  const Vector<float> radii = {0.01f};
  const Vector<Candidate> samples = ground_samples(2000, 50.0f, 3);
  SpacingGrid none(radii), quarter(radii), full(radii);
  EXPECT_EQ(place(none, samples, 0, 0.0f, 0, 1).size(), 0);
  const int64_t q = place(quarter, samples, 0, 0.25f, 0, 1).size();
  const int64_t f = place(full, samples, 0, 1.0f, 0, 1).size();
  EXPECT_EQ(f, 2000); /* Nothing is close at this spacing: every sample is placed. */
  EXPECT_NEAR(double(q) / double(f), 0.25, 0.04);
}

TEST(scatter_paint, the_falloff_weight_thins_the_rim)
{
  const Vector<float> radii = {0.01f};
  SpacingGrid grid(radii);
  Vector<Candidate> samples = ground_samples(4000, 10.0f, 9);
  for (Candidate &sample : samples) {
    sample.weight = falloff(math::distance(sample.position, float3(5, 5, 0)) / 5.0f, 0.0f);
  }
  int inner = 0, outer = 0;
  for (const float3 &p : placed_positions(samples, place(grid, samples, 0, 1.0f, 0, 5))) {
    (math::distance(p, float3(5, 5, 0)) < 2.5f ? inner : outer)++;
  }
  /* The inner disc has a third of the outer ring's area, yet holds more points. */
  EXPECT_GT(inner, outer);
  EXPECT_FLOAT_EQ(falloff(0.0f, 0.0f), 1.0f);
  EXPECT_FLOAT_EQ(falloff(1.0f, 0.5f), 0.0f);
  EXPECT_FLOAT_EQ(falloff(0.4f, 0.5f), 1.0f);
}

TEST(scatter_paint, erase_takes_only_points_inside_the_brush_and_of_its_layer)
{
  const Vector<float> radii = {0.05f, 0.05f};
  SpacingGrid grid(radii);
  int id = 0;
  for (int x = 0; x < 20; x++) {
    for (int y = 0; y < 20; y++) {
      grid.insert(id++, float3(x * 0.5f, y * 0.5f, 0.0f), (x + y) % 2);
    }
  }
  const float3 center(5.0f, 5.0f, 0.0f);
  const Vector<int> all = erase(grid, center, 2.0f, 1.0f, 1.0f, -1, 3);
  const Vector<int> layer_one = erase(grid, center, 2.0f, 1.0f, 1.0f, 1, 3);
  int inside = 0, inside_one = 0;
  grid.points_within(center, 2.0f, [&](int, const float3 &, int layer) {
    inside++;
    inside_one += layer == 1;
  });
  EXPECT_EQ(all.size(), inside); /* Full strength and hardness: every point inside goes. */
  EXPECT_EQ(layer_one.size(), inside_one);
  EXPECT_EQ(erase(grid, center, 2.0f, 1.0f, 1.0f, -1, 3), all); /* Same points, same seed: same result. */
  EXPECT_TRUE(erase(grid, float3(100, 100, 0), 2.0f, 1.0f, 1.0f, -1, 3).is_empty());
  for (const int removed : all) {
    grid.erase(removed, float3((removed / 20) * 0.5f, (removed % 20) * 0.5f, 0.0f));
  }
  EXPECT_EQ(grid.size(), 400 - inside);
}

TEST(scatter_paint, a_layer_with_no_spacing_answers_a_wide_query_by_its_points)
{
  /* Review r1 MUST 1: a layer with no spacing has 0.0001-unit cells, and a one-unit brush spans about 8e12 of
   * them; the query walks the occupied cells instead. Far points (beyond int cell indices) are found too. */
  const Vector<float> radii = {0.0f};
  SpacingGrid grid(radii);
  grid.insert(0, float3(0.2f, 0.0f, 0.0f), 0);
  grid.insert(1, float3(3.0f, 0.0f, 0.0f), 0);
  grid.insert(2, float3(5.0e5f, 0.0f, 0.0f), 0);
  grid.insert(3, float3(5.0e5f + 0.5f, 0.0f, 0.0f), 0);
  Vector<int> found;
  grid.points_within(float3(0.0f), 1.0f, [&](int id, const float3 &, int) { found.append(id); });
  EXPECT_EQ(found, Vector<int>({0}));
  found.clear();
  grid.points_within(float3(5.0e5f, 0.0f, 0.0f), 1.0f, [&](int id, const float3 &, int) { found.append(id); });
  std::sort(found.begin(), found.end());
  EXPECT_EQ(found, Vector<int>({2, 3}));
  EXPECT_TRUE(erase(grid, float3(0.0f), 1.0f, 1.0f, 1.0f, -1, 3).size() == 1);
}

TEST(scatter_paint, thinning_removes_one_of_each_crowded_pair_and_spares_spaced_points)
{
  const Vector<float> radii = {0.5f};
  SpacingGrid grid(radii);
  /* Pairs 0.3 apart (closer than the layer's spacing, 1.0), the pairs 3 apart. */
  for (int pair = 0; pair < 10; pair++) {
    grid.insert(2 * pair, float3(pair * 3.0f, 0, 0), 0);
    grid.insert(2 * pair + 1, float3(pair * 3.0f + 0.3f, 0, 0), 0);
  }
  grid.insert(100, float3(0, 50, 0), 0); /* Alone. */
  const Vector<int> removed = thin(grid, float3(15, 0, 0), 100.0f, 1.0f, 1.0f, 1.0f, 0, 11);
  EXPECT_EQ(removed.size(), 10);
  for (int pair = 0; pair < 10; pair++) {
    const bool first = removed.contains(2 * pair), second = removed.contains(2 * pair + 1);
    EXPECT_TRUE(first != second) << "pair " << pair;
  }
  EXPECT_FALSE(removed.contains(100));
}

TEST(scatter_paint, rotations_and_scales_follow_the_procedural_rules)
{
  const Vector<Candidate> samples = {
      {float3(0), float3(0, 0, 1), 1.0f},
      {float3(1, 0, 0), math::normalize(float3(1, 0, 1)), 1.0f},
  };
  const Vector<int> placed = {0, 1};
  const Vector<float> weights = {1.0f, 3.0f};
  InstanceSettings flat;
  flat.align = 1.0f;
  Array<int> asset(2);
  Array<math::Quaternion> rotation(2);
  Array<float> scale(2);
  instance_values(samples, placed, weights, flat, 1, asset, rotation, scale);
  /* Fully aligned, no yaw or tilt: each point's Z axis is its normal. */
  for (const int i : IndexRange(2)) {
    const float3 z = math::transform_point(rotation[i], float3(0, 0, 1));
    EXPECT_NEAR(math::distance(z, samples[i].normal), 0.0f, 1e-5f);
    EXPECT_FLOAT_EQ(scale[i], 1.0f);
  }
  InstanceSettings upright;
  upright.align = 0.0f;
  upright.scale_min = 0.5f;
  upright.scale_max = 2.0f;
  instance_values(samples, placed, weights, upright, 2, asset, rotation, scale);
  /* Align 0: upright whatever the normal. */
  EXPECT_NEAR(math::distance(math::transform_point(rotation[1], float3(0, 0, 1)), float3(0, 0, 1)), 0.0f, 1e-6f);
  for (const int i : IndexRange(2)) {
    EXPECT_GE(scale[i], 0.5f);
    EXPECT_LE(scale[i], 2.0f);
  }
  /* Assets drawn by weight: over many points about a quarter are the first. */
  const Vector<Candidate> many = ground_samples(4000, 1.0f, 4);
  Vector<int> all;
  for (const int i : many.index_range()) {
    all.append(int(i));
  }
  Array<int> drawn(all.size());
  Array<math::Quaternion> turned(all.size());
  Array<float> sized(all.size());
  instance_values(many, all, weights, upright, 3, drawn, turned, sized);
  int first = 0;
  for (const int a : drawn) {
    first += a == 0;
    EXPECT_TRUE(a == 0 || a == 1);
  }
  EXPECT_NEAR(double(first) / drawn.size(), 0.25, 0.03);
}

TEST(scatter_paint, clip_planes_keep_hidden_points_from_erase_and_thin)
{
  /* Review E9 r2 MUST 2: Alt+B clip boundary running right through the brush radius: points on the visible
   * side (x > 0) are erased or thinned while points on the clipped side (x <= 0) survive intact. */
  const Vector<float> radii = {0.2f};
  SpacingGrid grid(radii);
  /* Crowded visible pair at x = +0.4, +0.55; crowded clipped pair at x = -0.4, -0.55 (all within 2.0 of +0.5). */
  grid.insert(0, float3(0.4f, 0.0f, 0.0f), 0);
  grid.insert(1, float3(0.55f, 0.0f, 0.0f), 0);
  grid.insert(2, float3(-0.4f, 0.0f, 0.0f), 0);
  grid.insert(3, float3(-0.55f, 0.0f, 0.0f), 0);
  grid.insert(4, float3(0.0f, 0.0f, 0.0f), 0); /* On the clip plane (side == 0): clipped as view3d_clipping_test. */

  const Vector<float4> planes = {
      float4(1.0f, 0.0f, 0.0f, 0.0f),
      float4(-1.0f, 0.0f, 0.0f, 10.0f),
      float4(0.0f, 1.0f, 0.0f, 10.0f),
      float4(0.0f, -1.0f, 0.0f, 10.0f),
  };
  RemovalFilter filter;
  filter.clip_planes = planes;

  const float3 center(0.5f, 0.0f, 0.0f);
  const Vector<int> erased = erase(grid, center, 2.0f, 1.0f, 1.0f, 0, 17, filter);
  EXPECT_EQ(erased, Vector<int>({0, 1}));

  const Vector<int> thinned = thin(grid, center, 2.0f, 1.0f, 1.0f, 1.0f, 0, 17, filter);
  EXPECT_EQ(thinned.size(), 1);
  EXPECT_TRUE(thinned[0] == 0 || thinned[0] == 1);
}

TEST(scatter_paint, screen_circle_rejects_candidates_projecting_outside_the_brush)
{
  /* Review E9 r2 MUST 1: a point inside the 3D brush sphere that projects outside the drawn 2D screen circle
   * (or outside clip depth / behind the camera) must survive both Erase and Smooth. */
  const Vector<float> radii = {0.15f};
  SpacingGrid grid(radii);
  /* 960x540 perspective viewport, 50mm lens (sensor 72mm -> tan=0.72), near=0.5, far=100, camera at (0,0,1.1). */
  const double W = 960.0, H = 540.0;
  const double fx = 1.0 / 0.72, fy = fx * (W / H);
  const double near_z = 0.5, far_z = 100.0;
  const double a = -(far_z + near_z) / (far_z - near_z);
  const double b = -2.0 * far_z * near_z / (far_z - near_z);
  /* P @ T(0, 0, -1.1) in row-major order. */
  RemovalFilter filter;
  filter.has_screen_circle = true;
  const double m[16] = {
      fx, 0.0, 0.0, 0.0,
      0.0, fy, 0.0, 0.0,
      0.0, 0.0, a, -1.1 * a + b,
      0.0, 0.0, -1.0, 1.1,
  };
  std::copy_n(m, 16, filter.local_to_clip);
  filter.region_size = float2(float(W), float(H));
  filter.cursor_px = float2(480.0f, 270.0f);
  filter.radius_px = 400.0f;

  /* Center hit at (0,0,0), depth 1.1 m -> brush radius 0.66 m.
   * ids 0, 1: crowded inside pair on the ground (within 400 px).
   * ids 2, 3: crowded closer pair at x=0.55, z=0.30 (3D dist ~0.626/0.653 m < 0.66 m, projects ~458 px > 400 px).
   * ids 4, 5: crowded near-clipped pair at z=0.62 (3D dist 0.62/0.622 m < 0.66 m, projects 0/~69 px < 400 px,
   *           but eye_z = -0.48 > -0.50 is closer than Clip Start). */
  grid.insert(0, float3(0.0f, 0.0f, 0.0f), 0);
  grid.insert(1, float3(0.1f, 0.0f, 0.0f), 0);
  grid.insert(2, float3(0.55f, 0.0f, 0.30f), 0);
  grid.insert(3, float3(0.58f, 0.0f, 0.30f), 0);
  grid.insert(4, float3(0.0f, 0.0f, 0.62f), 0);
  grid.insert(5, float3(0.05f, 0.0f, 0.62f), 0);

  /* Without the screen/depth filter, all 6 points sit inside the 3D radius and form 3 crowded pairs. */
  EXPECT_EQ(erase(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 0, 23).size(), 6);
  EXPECT_EQ(thin(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 1.0f, 0, 23).size(), 3);

  /* With near=0.5, both the off-circle pair (2, 3) and the near-clipped pair (4, 5) survive Erase and Smooth. */
  const Vector<int> erased = erase(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 0, 23, filter);
  EXPECT_EQ(erased, Vector<int>({0, 1}));

  const Vector<int> thinned = thin(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 1.0f, 0, 23, filter);
  EXPECT_EQ(thinned.size(), 1);
  EXPECT_TRUE(thinned[0] == 0 || thinned[0] == 1);

  /* Moving only Clip Start to 0.1 puts (4, 5) inside clip depth while keeping the same screen projection,
   * proving the near-plane guard (not 3D radius or screen circle) spared (4, 5) in both Erase and Smooth. */
  RemovalFilter nearer = filter;
  const double near_close = 0.1;
  const double a_close = -(far_z + near_close) / (far_z - near_close);
  const double b_close = -2.0 * far_z * near_close / (far_z - near_close);
  nearer.local_to_clip[10] = a_close;
  nearer.local_to_clip[11] = -1.1 * a_close + b_close;
  EXPECT_EQ(erase(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 0, 23, nearer), Vector<int>({0, 1, 4, 5}));
  const Vector<int> thinned_nearer = thin(grid, float3(0.0f), 0.66f, 1.0f, 1.0f, 1.0f, 0, 23, nearer);
  EXPECT_EQ(thinned_nearer.size(), 2);
  EXPECT_TRUE((thinned_nearer.contains(0) != thinned_nearer.contains(1)) &&
              (thinned_nearer.contains(4) != thinned_nearer.contains(5)));
}

}  // namespace blender::geometry::scatter_paint::tests
