/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <algorithm>
#include <memory>

#include "BLI_math_base.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_vector.hh"

#include "GEO_uv_pack.hh"

namespace blender::geometry::tests {

/** A small deterministic generator, so islands are the same on every platform. */
struct Lcg {
  uint32_t state;
  float next()
  {
    state = state * 1664525u + 1013904223u;
    return float(state >> 8) / float(1 << 24);
  }
};

struct Triangle {
  float2 a, b, c;
};

/** Islands of mixed kinds: rectangles, L shapes and lone triangles, of spread sizes and aspects. */
static Vector<Vector<Triangle>> make_shapes(const uint32_t seed, const int count)
{
  Lcg rng{seed};
  Vector<Vector<Triangle>> shapes;
  for (int i = 0; i < count; i++) {
    const float w = 0.02f + rng.next() * rng.next() * 0.4f;
    const float h = 0.02f + rng.next() * 0.25f;
    const float x = rng.next() * 3.0f, y = rng.next() * 3.0f; /* Overlapping before packing. */
    Vector<Triangle> tris;
    switch (i % 3) {
      case 0: /* Rectangle. */
        tris.append({{x, y}, {x + w, y}, {x + w, y + h}});
        tris.append({{x, y}, {x + w, y + h}, {x, y + h}});
        break;
      case 1: /* L shape: a bar and a post. */
        tris.append({{x, y}, {x + w, y}, {x + w, y + h * 0.3f}});
        tris.append({{x, y}, {x + w, y + h * 0.3f}, {x, y + h * 0.3f}});
        tris.append({{x, y + h * 0.3f}, {x + w * 0.3f, y + h * 0.3f}, {x + w * 0.3f, y + h}});
        tris.append({{x, y + h * 0.3f}, {x + w * 0.3f, y + h}, {x, y + h}});
        break;
      default: /* Triangle. */
        tris.append({{x, y}, {x + w, y}, {x + w * rng.next(), y + h}});
        break;
    }
    shapes.append(tris);
  }
  return shapes;
}

struct Packed {
  float scale;
  Vector<Vector<Triangle>> placed;
  float used_area;
};

static float tri_area(const Triangle &t)
{
  return 0.5f * math::abs((t.b.x - t.a.x) * (t.c.y - t.a.y) - (t.c.x - t.a.x) * (t.b.y - t.a.y));
}

static Packed pack(const Vector<Vector<Triangle>> &shapes,
                   const int trials,
                   const eUVPackIsland_ShapeMethod shape,
                   const eUVPackIsland_MarginMethod margin_method,
                   const float margin)
{
  Vector<std::unique_ptr<PackIsland>> owned;
  Vector<PackIsland *> islands;
  for (const int64_t i : shapes.index_range()) {
    std::unique_ptr<PackIsland> island = std::make_unique<PackIsland>();
    island->aspect_y = 1.0f;
    island->caller_index = int(i);
    for (const Triangle &t : shapes[i]) {
      island->add_triangle(t.a, t.b, t.c);
    }
    islands.append(island.get());
    owned.append(std::move(island));
  }
  UVPackIsland_Params params;
  params.rotate_method = ED_UVPACK_ROTATION_ANY;
  params.shape_method = shape;
  params.margin_method = margin_method;
  params.margin = margin;
  params.search_trials = trials;
  Packed out;
  out.scale = pack_islands(islands, params);
  out.used_area = 0.0f;
  for (const int64_t i : shapes.index_range()) {
    float matrix[2][2];
    islands[i]->build_transformation(out.scale, islands[i]->angle, matrix);
    Vector<Triangle> placed;
    for (const Triangle &t : shapes[i]) {
      Triangle p;
      const float2 pre = islands[i]->pre_translate;
      mul_v2_m2_add_v2v2(p.a, matrix, t.a, pre);
      mul_v2_m2_add_v2v2(p.b, matrix, t.b, pre);
      mul_v2_m2_add_v2v2(p.c, matrix, t.c, pre);
      out.used_area += tri_area(p);
      placed.append(p);
    }
    out.placed.append(placed);
  }
  return out;
}

static bool inside(const Triangle &t, const float2 p, const float shrink)
{
  auto edge = [](const float2 a, const float2 b, const float2 q) {
    return (b.x - a.x) * (q.y - a.y) - (b.y - a.y) * (q.x - a.x);
  };
  const float d0 = edge(t.a, t.b, p), d1 = edge(t.b, t.c, p), d2 = edge(t.c, t.a, p);
  const float s = edge(t.a, t.b, t.c) > 0.0f ? 1.0f : -1.0f;
  return d0 * s > shrink && d1 * s > shrink && d2 * s > shrink;
}

/** Cells of a 256 x 256 raster over the unit square covered by two different islands. */
static int overlapping_cells(const Packed &packed)
{
  const int n = 256;
  Vector<int> owner(n * n, -1);
  int clashes = 0;
  for (const int64_t i : packed.placed.index_range()) {
    for (const Triangle &t : packed.placed[i]) {
      const float lo_x = std::min({t.a.x, t.b.x, t.c.x}), hi_x = std::max({t.a.x, t.b.x, t.c.x});
      const float lo_y = std::min({t.a.y, t.b.y, t.c.y}), hi_y = std::max({t.a.y, t.b.y, t.c.y});
      for (int y = std::max(0, int(lo_y * n)); y <= std::min(n - 1, int(hi_y * n)); y++) {
        for (int x = std::max(0, int(lo_x * n)); x <= std::min(n - 1, int(hi_x * n)); x++) {
          const float2 p((x + 0.5f) / n, (y + 0.5f) / n);
          if (!inside(t, p, 1e-6f)) {
            continue;
          }
          int &cell = owner[y * n + x];
          if (cell >= 0 && cell != int(i)) {
            clashes++;
          }
          cell = int(i);
        }
      }
    }
  }
  return clashes;
}

TEST(uv_pack, search_is_deterministic)
{
  const Vector<Vector<Triangle>> shapes = make_shapes(7, 60);
  const Packed a = pack(shapes, 16, ED_UVPACK_SHAPE_CONCAVE, ED_UVPACK_MARGIN_SCALED, 0.001f);
  const Packed b = pack(shapes, 16, ED_UVPACK_SHAPE_CONCAVE, ED_UVPACK_MARGIN_SCALED, 0.001f);
  EXPECT_EQ(a.scale, b.scale);
  for (const int64_t i : a.placed.index_range()) {
    for (const int64_t k : a.placed[i].index_range()) {
      EXPECT_EQ(a.placed[i][k].a, b.placed[i][k].a);
      EXPECT_EQ(a.placed[i][k].c, b.placed[i][k].c);
    }
  }
}

TEST(uv_pack, search_is_never_looser_than_one_pass)
{
  for (const uint32_t seed : {1u, 2u, 3u, 11u, 29u}) {
    for (const eUVPackIsland_ShapeMethod shape : {ED_UVPACK_SHAPE_AABB, ED_UVPACK_SHAPE_CONCAVE}) {
      const Vector<Vector<Triangle>> shapes = make_shapes(seed, 20 + int(seed) * 4);
      const Packed once = pack(shapes, 0, shape, ED_UVPACK_MARGIN_SCALED, 0.001f);
      const Packed searched = pack(shapes, 16, shape, ED_UVPACK_MARGIN_SCALED, 0.001f);
      EXPECT_GE(searched.scale, once.scale * (1.0f - 1e-6f)) << "seed " << seed;
    }
  }
}

TEST(uv_pack, searched_layouts_fit_and_never_overlap)
{
  for (const uint32_t seed : {4u, 5u}) {
    for (const eUVPackIsland_MarginMethod margin : {ED_UVPACK_MARGIN_SCALED, ED_UVPACK_MARGIN_FRACTION})
    {
      const Packed packed = pack(make_shapes(seed, 40), 16, ED_UVPACK_SHAPE_CONCAVE, margin, 0.004f);
      EXPECT_EQ(overlapping_cells(packed), 0) << "seed " << seed;
      for (const Vector<Triangle> &island : packed.placed) {
        for (const Triangle &t : island) {
          for (const float2 &p : {t.a, t.b, t.c}) {
            EXPECT_GE(p.x, -1e-4f);
            EXPECT_GE(p.y, -1e-4f);
            EXPECT_LE(p.x, 1.0f + 1e-4f);
            EXPECT_LE(p.y, 1.0f + 1e-4f);
          }
        }
      }
    }
  }
}

TEST(uv_pack, merge_overlap_preserves_chains_aspects_and_pinned)
{
  /* Construct a chain of overlapping islands (0 overlaps 2, 1 overlaps 2 -> 2 bridges 0 and 1),
   * an island with a different aspect_y overlapping island 0 (must not merge), a pinned island
   * overlapping island 1 (must propagate pinned to the merged group), plus several disjoint
   * islands scattered around. */
  auto make_quad = [](const float x, const float y, const float w, const float h) {
    auto island = std::make_unique<PackIsland>();
    island->aspect_y = 1.0f;
    island->add_triangle({x, y}, {x + w, y}, {x + w, y + h});
    island->add_triangle({x, y}, {x + w, y + h}, {x, y + h});
    return island;
  };

  auto run_case = [&]() {
    Vector<std::unique_ptr<PackIsland>> owned;
    Vector<PackIsland *> islands;
    auto push = [&](std::unique_ptr<PackIsland> island,
                    const float aspect_y = 1.0f,
                    const bool pinned = false) {
      island->caller_index = int(owned.size());
      island->aspect_y = aspect_y;
      island->pinned = pinned;
      islands.append(island.get());
      owned.append(std::move(island));
    };

    /* 0: left box, 1: right box (disjoint from 0), 2: bridge overlapping both 0 and 1. */
    push(make_quad(0.0f, 0.0f, 0.2f, 0.2f));
    push(make_quad(0.3f, 0.0f, 0.2f, 0.2f), 1.0f, true);
    /* 2: different aspect_y overlapping 0 -> must stay separate and unpinned. */
    push(make_quad(0.05f, 0.05f, 0.1f, 0.1f), 2.0f, false);
    /* 3: bridge overlapping 0 and 1 -> merges 0, 1, 3 into one pinned cluster. */
    push(make_quad(0.15f, 0.05f, 0.2f, 0.1f), 1.0f, false);
    /* 4..11: disjoint islands scattered at negative and positive coordinates. */
    for (int k = 0; k < 8; k++) {
      push(make_quad(2.0f + k * 0.5f, -3.0f + k * 0.4f, 0.15f, 0.15f));
    }

    UVPackIsland_Params params;
    params.merge_overlap = true;
    params.pin_method = ED_UVPACK_PIN_LOCK_ALL;
    params.rotate_method = ED_UVPACK_ROTATION_NONE;
    params.shape_method = ED_UVPACK_SHAPE_AABB;
    params.margin = 0.002f;
    const float scale = pack_islands(islands, params);

    /* Islands 0, 1, 3 merged into one cluster -> identical transform and pinned == true. */
    EXPECT_TRUE(islands[0]->pinned);
    EXPECT_TRUE(islands[1]->pinned);
    EXPECT_TRUE(islands[3]->pinned);
    EXPECT_EQ(islands[0]->angle, islands[1]->angle);
    EXPECT_EQ(islands[0]->angle, islands[3]->angle);
    EXPECT_EQ(islands[0]->pre_translate, islands[1]->pre_translate);
    EXPECT_EQ(islands[0]->pre_translate, islands[3]->pre_translate);

    /* Island 2 has different aspect_y -> must NOT have merged with pinned cluster. */
    EXPECT_FALSE(islands[2]->pinned);
    /* Disjoint islands remain unpinned. */
    for (int k = 4; k < 12; k++) {
      EXPECT_FALSE(islands[k]->pinned);
    }

    Vector<float2> pre_translates;
    for (const PackIsland *isl : islands) {
      pre_translates.append(isl->pre_translate);
    }
    return std::make_pair(scale, pre_translates);
  };

  const auto [scale_a, trans_a] = run_case();
  const auto [scale_b, trans_b] = run_case();
  EXPECT_EQ(scale_a, scale_b);
  EXPECT_EQ_SPAN(trans_a.as_span(), trans_b.as_span());
}

TEST(uv_pack, merge_overlap_disjoint_grid)
{
  /* 50 x 50 = 2500 disjoint islands with merge_overlap enabled. */
  const int grid = 50;
  Vector<std::unique_ptr<PackIsland>> owned;
  Vector<PackIsland *> islands;
  owned.reserve(grid * grid);
  islands.reserve(grid * grid);
  for (int y = 0; y < grid; y++) {
    for (int x = 0; x < grid; x++) {
      auto island = std::make_unique<PackIsland>();
      island->aspect_y = 1.0f;
      island->caller_index = y * grid + x;
      const float x0 = x * 2.0f;
      const float y0 = y * 2.0f;
      island->add_triangle({x0, y0}, {x0 + 1.0f, y0}, {x0 + 1.0f, y0 + 1.0f});
      island->add_triangle({x0, y0}, {x0 + 1.0f, y0 + 1.0f}, {x0, y0 + 1.0f});
      islands.append(island.get());
      owned.append(std::move(island));
    }
  }

  UVPackIsland_Params params;
  params.merge_overlap = true;
  params.rotate_method = ED_UVPACK_ROTATION_NONE;
  params.shape_method = ED_UVPACK_SHAPE_AABB;
  params.margin = 0.0f;
  const float scale = pack_islands(islands, params);
  EXPECT_GT(scale, 0.0f);
  EXPECT_LE(scale, 1.0f);
}

TEST(uv_pack, merge_overlap_exact_equivalence_mixed_overlaps)
{
  /* Independent reverse-scan reference merger matching the original O(N^2) algorithm. */
  auto verify_against_reverse_scan_reference = [&](const Vector<Vector<Triangle>> &fixture_shapes,
                                                   const Vector<float> &fixture_aspects,
                                                   const Vector<bool> &fixture_pinned,
                                                   const UVPackIsland_Params &pack_params) {
    /* 1. Run production pack_islands(merge_overlap = true). */
    Vector<std::unique_ptr<PackIsland>> actual_owned;
    Vector<PackIsland *> actual_islands;
    for (const int64_t i : fixture_shapes.index_range()) {
      auto island = std::make_unique<PackIsland>();
      island->aspect_y = fixture_aspects[i];
      island->pinned = fixture_pinned[i];
      island->caller_index = int(i);
      for (const Triangle &t : fixture_shapes[i]) {
        island->add_triangle(t.a, t.b, t.c);
      }
      actual_islands.append(island.get());
      actual_owned.append(std::move(island));
    }
    const float actual_scale = pack_islands(actual_islands, pack_params);

    /* 2. Run independent reverse-scan merge on a fresh copy and pack with merge_overlap=false. */
    struct RefCluster {
      Vector<int> members;
      Vector<Triangle> tris;
      float aspect_y = 1.0f;
      bool pinned = false;
      float2 min_co;
      float2 max_co;
    };
    auto compute_bounds = [](const Span<Triangle> tris, float2 &r_min, float2 &r_max) {
      r_min = float2(1e30f);
      r_max = float2(-1e30f);
      for (const Triangle &t : tris) {
        for (const float2 &p : {t.a, t.b, t.c}) {
          r_min.x = std::min(r_min.x, p.x);
          r_min.y = std::min(r_min.y, p.y);
          r_max.x = std::max(r_max.x, p.x);
          r_max.y = std::max(r_max.y, p.y);
        }
      }
    };
    auto clusters_overlap = [](const RefCluster &a, const RefCluster &b) {
      if (a.aspect_y != b.aspect_y) {
        return false;
      }
      /* Match PackIsland::calculate_pivot_() + overlap_aabb() strict inequality semantics. */
      const float2 pivot_a = (a.min_co + a.max_co) * 0.5f;
      const float2 half_a = (a.max_co - a.min_co) * 0.5f;
      const float2 pivot_b = (b.min_co + b.max_co) * 0.5f;
      const float2 half_b = (b.max_co - b.min_co) * 0.5f;
      if (pivot_a.x + half_a.x <= pivot_b.x - half_b.x ||
          pivot_a.y + half_a.y <= pivot_b.y - half_b.y ||
          pivot_b.x + half_b.x <= pivot_a.x - half_a.x ||
          pivot_b.y + half_b.y <= pivot_a.y - half_a.y)
      {
        return false;
      }
      for (const Triangle &ta : a.tris) {
        for (const Triangle &tb : b.tris) {
          if (isect_tri_tri_v2(ta.a, ta.b, ta.c, tb.a, tb.b, tb.c)) {
            return true;
          }
        }
      }
      return false;
    };

    Vector<RefCluster> ref_clusters;
    for (const int64_t i : fixture_shapes.index_range()) {
      RefCluster cur;
      cur.members.append(int(i));
      cur.tris = fixture_shapes[i];
      cur.aspect_y = fixture_aspects[i];
      cur.pinned = fixture_pinned[i];
      compute_bounds(cur.tris, cur.min_co, cur.max_co);

      for (int64_t j = ref_clusters.size() - 1; j >= 0; j--) {
        if (clusters_overlap(cur, ref_clusters[j])) {
          const RefCluster other = std::move(ref_clusters[j]);
          ref_clusters.remove(j);
          cur.aspect_y = std::sqrt(cur.aspect_y * other.aspect_y);
          cur.pinned = cur.pinned || other.pinned;
          cur.tris.extend(other.tris);
          cur.members.extend(other.members);
          compute_bounds(cur.tris, cur.min_co, cur.max_co);
        }
      }
      ref_clusters.append(std::move(cur));
    }

    Vector<std::unique_ptr<PackIsland>> ref_owned;
    Vector<PackIsland *> ref_roots;
    for (const RefCluster &c : ref_clusters) {
      auto island = std::make_unique<PackIsland>();
      island->aspect_y = c.aspect_y;
      island->pinned = c.pinned;
      island->caller_index = -1;
      for (const Triangle &t : c.tris) {
        island->add_triangle(t.a, t.b, t.c);
      }
      ref_roots.append(island.get());
      ref_owned.append(std::move(island));
    }
    UVPackIsland_Params ref_params = pack_params;
    ref_params.merge_overlap = false;
    const float ref_scale = pack_islands(ref_roots, ref_params);

    /* Propagate packed reference transforms back to member indices and verify cluster membership
     * in BOTH directions plus exact scale, pinned, angle, and translation for every island. */
    const int64_t n = fixture_shapes.size();
    Vector<int> ref_cluster_of(n, -1);
    Vector<bool> ref_pinned(n, false);
    Vector<float> ref_angle(n, 0.0f);
    Vector<float2> ref_trans(n, float2(0.0f));
    for (const int64_t ci : ref_clusters.index_range()) {
      for (const int m : ref_clusters[ci].members) {
        ref_cluster_of[m] = int(ci);
        ref_pinned[m] = ref_roots[ci]->pinned;
        ref_angle[m] = ref_roots[ci]->angle;
        ref_trans[m] = ref_roots[ci]->pre_translate;
      }
    }

    EXPECT_FLOAT_EQ(actual_scale, ref_scale);
    for (const int64_t i : IndexRange(n)) {
      EXPECT_EQ(actual_islands[i]->pinned, ref_pinned[i]) << "island " << i;
      EXPECT_FLOAT_EQ(actual_islands[i]->angle, ref_angle[i]) << "island " << i;
      EXPECT_FLOAT_EQ(actual_islands[i]->pre_translate.x, ref_trans[i].x) << "island " << i;
      EXPECT_FLOAT_EQ(actual_islands[i]->pre_translate.y, ref_trans[i].y) << "island " << i;
    }

    /* Check cluster membership equivalence in BOTH directions (no missed merges AND no extra merges). */
    for (const int64_t i : IndexRange(n)) {
      for (int64_t j = i + 1; j < n; j++) {
        const bool same_ref = (ref_cluster_of[i] == ref_cluster_of[j]);
        const bool same_actual_transform =
            (actual_islands[i]->pinned == actual_islands[j]->pinned &&
             actual_islands[i]->angle == actual_islands[j]->angle &&
             actual_islands[i]->pre_translate == actual_islands[j]->pre_translate);
        if (same_ref) {
          EXPECT_TRUE(same_actual_transform) << "Missed merge between " << i << " and " << j;
        }
        else if (!actual_islands[i]->pinned && !actual_islands[j]->pinned) {
          EXPECT_FALSE(same_actual_transform) << "Unexpected extra merge between " << i << " and " << j;
        }
      }
    }
  };

  /* Fixture 1: 150 mixed overlapping shapes + touching boxes + a bridge expanding query after removal. */
  Vector<Vector<Triangle>> shapes = make_shapes(42, 150);
  auto make_box = [](const float x0, const float y0, const float x1, const float y1) {
    return Vector<Triangle>{
        {{x0, y0}, {x1, y0}, {x1, y1}},
        {{x0, y0}, {x1, y1}, {x0, y1}},
    };
  };
  /* Touching boxes at exact shared edge x=10 (must stay separate under strict overlap_aabb),
   * plus a 3-box chain where box at x=12..13 merges with x=15..16, expanding its AABB after
   * removal to also reach x=11.5..12.5. */
  shapes.append(make_box(9.0f, 0.0f, 10.0f, 1.0f));
  shapes.append(make_box(10.0f, 0.0f, 11.0f, 1.0f));
  shapes.append(make_box(11.5f, 0.0f, 12.5f, 1.0f));
  shapes.append(make_box(12.2f, 0.0f, 15.5f, 1.0f));
  shapes.append(make_box(15.0f, 0.0f, 16.0f, 1.0f));

  Vector<float> aspects(shapes.size());
  Vector<bool> pinned(shapes.size());
  for (const int64_t i : shapes.index_range()) {
    aspects[i] = (i < 150 && (i % 5 == 0)) ? 2.0f : 1.0f;
    pinned[i] = (i % 17 == 0);
  }

  UVPackIsland_Params params;
  params.merge_overlap = true;
  params.pin_method = ED_UVPACK_PIN_LOCK_ALL;
  params.rotate_method = ED_UVPACK_ROTATION_NONE;
  params.shape_method = ED_UVPACK_SHAPE_AABB;
  params.margin = 0.001f;
  verify_against_reverse_scan_reference(shapes, aspects, pinned, params);

  /* Fixture 2: AVL balance counterexample (16 unit boxes at even X 0..30 + far box at X=10000,
   * followed by overlapping mergers and removals). */
  Vector<Vector<Triangle>> avl_shapes;
  for (int k = 0; k < 16; k++) {
    const float x = float(k * 2);
    avl_shapes.append(make_box(x, 0.0f, x + 1.0f, 1.0f));
  }
  avl_shapes.append(make_box(10000.0f, 0.0f, 10001.0f, 1.0f));
  avl_shapes.append(make_box(0.5f, 0.2f, 2.5f, 0.8f));
  avl_shapes.append(make_box(9999.5f, 0.2f, 10000.5f, 0.8f));
  Vector<float> avl_aspects(avl_shapes.size(), 1.0f);
  Vector<bool> avl_pinned(avl_shapes.size(), false);
  verify_against_reverse_scan_reference(avl_shapes, avl_aspects, avl_pinned, params);
}

}  // namespace blender::geometry::tests
