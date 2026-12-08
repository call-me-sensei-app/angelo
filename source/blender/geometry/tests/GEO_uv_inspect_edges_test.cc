/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Joining the faces around one mesh edge (`intern/uv_inspect_edges.cc`): the same joins and flags as comparing
 * every pair, on random edges and raw meshes never used to develop it, O(k log k) work in the k faces on the edge,
 * and a cancel observed within 1,024 steps while sorting and while comparing.
 */

#include "testing/testing.h"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <utility>

#include "BLI_array.hh"
#include "BLI_disjoint_set.hh"
#include "BLI_map.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_vector.hh"

#include "GEO_uv_inspect.hh"

#include "../intern/uv_inspect_intern.hh"

namespace blender::geometry::tests {

using uv_inspect_intern::EdgeCorner;
using uv_inspect_intern::join_edge_corners;
using uv_inspect_intern::sort_polled;

namespace {

constexpr float LIMIT = 1e-4f;

struct Random {
  uint32_t state;
  uint32_t next(const uint32_t n)
  {
    state = state * 1664525u + 1013904223u;
    return (state >> 8) % n;
  }
};

/** Every pair compared, as the island join did before grouping. */
void reference(MutableSpan<EdgeCorner> corners, DisjointSet<int> &sets)
{
  auto within = [](const float2 &a, const float2 &b) {
    return std::abs(a.x - b.x) < LIMIT && std::abs(a.y - b.y) < LIMIT;
  };
  for (const int i : corners.index_range()) {
    for (int j = 0; j < i; j++) {
      EdgeCorner &a = corners[i], &b = corners[j];
      if (!within(a.lo, b.lo) || !within(a.hi, b.hi)) {
        continue;
      }
      sets.join(a.face, b.face);
      a.joined = b.joined = true;
      if (a.lo != b.lo || a.hi != b.hi || a.forward == b.forward) {
        a.inexact = b.inexact = true;
      }
    }
  }
}

}  // namespace

TEST(uv_inspect_edges, joins_and_flags_match_comparing_every_pair)
{
  /* Points from a few spots, each moved by nothing or offsets on both sides of the limit (exactly at it too: 0 and
   * 1e-4), with negative zeros, so equal, near and distinct pairs all occur with both walking directions; up to 41
   * corners (16 or fewer are compared pair by pair, more are grouped) and one trial in ten up to 301. */
  const float2 spots[] = {float2(0.0f, 0.0f), float2(0.25f, 0.5f), float2(0.25f, 0.5001f), float2(0.9f, 0.3f)};
  const float offsets[] = {0.0f, -0.0f, 4e-5f, -4e-5f, 9.9e-5f, -9.9e-5f, LIMIT, 1.01e-4f, 1.7e-4f, -2.1e-4f};
  Random random{20261203u};
  int trials_with_groups = 0, inexact_seen = 0, exact_seen = 0;
  for (int trial = 0; trial < 3000; trial++) {
    const int n = 2 + int(random.next(trial % 10 == 0 ? 300 : 40));
    const int spots_used = 1 + int(random.next(4));
    Vector<EdgeCorner> corners;
    for (int i = 0; i < n; i++) {
      EdgeCorner corner;
      corner.face = i;
      auto point = [&]() {
        float2 p = spots[random.next(spots_used)];
        if (random.next(3) == 0) {
          p.x += offsets[random.next(10)];
        }
        if (random.next(3) == 0) {
          p.y += offsets[random.next(10)];
        }
        if (random.next(4) == 0) {
          p.x = p.x == 0.0f ? -0.0f : p.x; /* A negative zero, constructed (adding one leaves +0). */
        }
        return p;
      };
      corner.lo = point();
      corner.hi = point();
      corner.forward = random.next(2) == 0;
      corners.append(corner);
    }
    Vector<EdgeCorner> expected = corners;
    DisjointSet<int> expected_sets(n), sets(n);
    reference(expected, expected_sets);
    uint64_t steps = 0;
    ASSERT_TRUE(join_edge_corners(
        corners, LIMIT, [&](const int a, const int b) { sets.join(a, b); }, steps, nullptr));
    for (int i = 0; i < n; i++) {
      EXPECT_EQ(corners[i].joined, expected[i].joined) << "trial " << trial << " corner " << i;
      EXPECT_EQ(corners[i].inexact, expected[i].inexact) << "trial " << trial << " corner " << i;
      inexact_seen += expected[i].inexact ? 1 : 0;
      exact_seen += expected[i].joined && !expected[i].inexact ? 1 : 0;
      for (int j = 0; j < i; j++) {
        EXPECT_EQ(sets.in_same_set(i, j), expected_sets.in_same_set(i, j))
            << "trial " << trial << " corners " << i << ", " << j;
      }
    }
    trials_with_groups += n > 16 ? 1 : 0; /* Past 16 corners: sorted into groups. */
    if (HasFailure()) {
      break;
    }
  }
  /* The draws reached every case. */
  EXPECT_GT(trials_with_groups, 1500);
  EXPECT_GT(inexact_seen, 1000);
  EXPECT_GT(exact_seen, 100);
}

TEST(uv_inspect_edges, an_edge_many_faces_share_is_joined_in_n_log_n_work)
{
  const int n = 40000;
  enum Layout { Equal, Spread, SharedLowerEnd };
  for (const Layout layout : {Equal, Spread, SharedLowerEnd}) {
    /* Equal UVs (one island); each corner's ends 1e-3 further along V than the last; or one lower end shared and the
     * higher ends spread (an island each): comparing every pair took n^2/2 steps on each. */
    Vector<EdgeCorner> corners;
    for (int i = 0; i < n; i++) {
      EdgeCorner corner;
      corner.face = i;
      const float v = layout == Equal ? 0.0f : 1e-3f * float(i);
      corner.lo = float2(0.2f, 0.1f + (layout == Spread ? v : 0.0f));
      corner.hi = float2(0.4f, 0.1f + v);
      corner.forward = i % 2 == 0;
      corners.append(corner);
    }
    DisjointSet<int> sets(n);
    uint64_t steps = 0;
    ASSERT_TRUE(join_edge_corners(
        corners, LIMIT, [&](const int a, const int b) { sets.join(a, b); }, steps, nullptr));
    EXPECT_EQ(sets.in_same_set(0, n - 1), layout == Equal);
    EXPECT_EQ(sets.in_same_set(0, 1), layout == Equal);
    EXPECT_EQ(corners[0].joined, layout == Equal);
    EXPECT_EQ(corners[0].inexact, layout == Equal); /* Many walk the same way. */
    /* Per corner: keyed, merge sorted (16 passes for 40,000), grouped, placed in the grid, its cell sorted and searched
     * (14 binary searches of 16 steps), a visit or two, written back. Every pair compared took n^2 / 2. */
    EXPECT_LE(steps, uint64_t(n) * (16 * 16 + 64));
    printf("uv_inspect_edges %d corners, layout %d: %llu steps\n", n, int(layout), (unsigned long long)steps);
  }
}

/** 40,000 distinct ends all within the limit of each other (a float's spacing apart): no two group, every pair is a
 * real comparison, so only the cancel flag ends it early. */
static Vector<EdgeCorner> crowd()
{
  Vector<EdgeCorner> corners;
  for (int i = 0; i < 40000; i++) {
    EdgeCorner corner;
    corner.face = i;
    corner.lo = float2(0.25f, 0.25f + float(i % 1000) * 0x1p-25f);
    corner.hi = float2(0.5f + float(i / 1000) * 0x1p-24f, 0.25f);
    corner.forward = true;
    corners.append(corner);
  }
  return corners;
}

TEST(uv_inspect_edges, a_cancel_stops_within_1024_steps)
{
  /* Cancelled before it starts: stops while keying the corners, before sorting. */
  {
    Vector<EdgeCorner> corners = crowd();
    std::atomic<bool> cancel = true;
    uint64_t steps = 0;
    EXPECT_FALSE(join_edge_corners(corners, LIMIT, [](int, int) {}, steps, &cancel));
    EXPECT_LE(steps, 1024u);
  }
  /* Cancelled at its first join, among the comparisons of distinct groups. */
  {
    Vector<EdgeCorner> corners = crowd();
    std::atomic<bool> cancel = false;
    uint64_t steps = 0, steps_at_cancel = 0;
    const bool finished = join_edge_corners(
        corners,
        LIMIT,
        [&](int, int) {
          if (!cancel) {
            cancel = true;
            steps_at_cancel = steps;
          }
        },
        steps,
        &cancel);
    EXPECT_FALSE(finished);
    EXPECT_GE(steps_at_cancel, uint64_t(40000)); /* Past sorting: no two corners were equal. */
    EXPECT_LE(steps - steps_at_cancel, 1024u);
  }
}

TEST(uv_inspect_edges, the_polled_sort_sorts_stably_and_stops_where_cancelled)
{
  /* 1,500 items: 11 merge passes, so the result ends in the buffer and is copied back. */
  const int n = 1500;
  Random random{4242u};
  Vector<int> keys;
  for (int i = 0; i < n; i++) {
    keys.append(int(random.next(97)));
  }
  auto less = [&](const int a, const int b) { return keys[a] < keys[b]; };
  auto fresh = [&]() {
    Vector<int> items;
    for (int i = 0; i < n; i++) {
      items.append(i);
    }
    return items;
  };
  /* Uncancelled: sorted, equal keys in their first order, a step per element per pass plus the copy back. */
  Vector<int> items = fresh();
  int64_t steps = 0;
  EXPECT_TRUE(sort_polled(items.as_mutable_span(), less, [&]() { return ++steps > 0; }));
  for (int k = 1; k < n; k++) {
    EXPECT_TRUE(keys[items[k - 1]] < keys[items[k]] ||
                (keys[items[k - 1]] == keys[items[k]] && items[k - 1] < items[k]));
  }
  EXPECT_EQ(steps, int64_t(11) * n + n);
  /* Cancelled in the middle of a merge pass, and while copying back: it stops at that very step. */
  for (const int64_t stop_at : {int64_t(5 * n + 333), int64_t(11 * n + 700)}) {
    Vector<int> partial = fresh();
    int64_t taken = 0;
    EXPECT_FALSE(sort_polled(partial.as_mutable_span(), less, [&]() { return ++taken < stop_at; }));
    EXPECT_EQ(taken, stop_at);
  }
}

TEST(uv_inspect, faces_on_shared_edges_join_as_every_pair_compared_on_raw_meshes)
{
  /* Random faces over five vertices, so edges are shared by many faces, a face can use one edge twice, and an edge
   * can join a vertex to itself; corner UVs from a few spots with near, exact-limit and signed-zero variants.
   * Islands are compared with every pair of corners on each edge compared as the join used to (its own direction
   * test on corner vertices). Held out: never used to develop the join. */
  const float2 spots[] = {float2(0.0f, 0.0f),
                          float2(-0.0f, 0.0f),
                          float2(1e-4f, 0.0f),
                          float2(0.0f, 5e-5f),
                          float2(0.5f, 0.5f),
                          float2(0.5f + 5e-5f, 0.5f),
                          float2(0.5f, 0.6f)};
  Random random{777u};
  int crowded_trials = 0;
  for (int trial = 0; trial < 400; trial++) {
    Vector<int> face_offsets = {0}, corner_verts, corner_edges;
    Vector<float2> uvs;
    Map<std::pair<int, int>, int> edges;
    const int faces = 3 + int(random.next(trial % 5 == 0 ? 120 : 30));
    for (int f = 0; f < faces; f++) {
      const int size = 3 + int(random.next(2));
      Vector<int> verts;
      for (int i = 0; i < size; i++) {
        verts.append(int(random.next(5)));
      }
      for (int i = 0; i < size; i++) {
        const int a = verts[i], b = verts[(i + 1) % size];
        corner_verts.append(a);
        corner_edges.append(edges.lookup_or_add({std::min(a, b), std::max(a, b)}, edges.size()));
        uvs.append(spots[random.next(7)]);
      }
      face_offsets.append(corner_verts.size());
    }
    /* The reference: every pair on each edge. */
    DisjointSet<int> sets(faces);
    Array<int> corner_face(corner_verts.size());
    for (int f = 0; f < faces; f++) {
      for (int c = face_offsets[f]; c < face_offsets[f + 1]; c++) {
        corner_face[c] = f;
      }
    }
    auto next_corner = [&](const int c) {
      const int f = corner_face[c];
      return c + 1 == face_offsets[f + 1] ? face_offsets[f] : c + 1;
    };
    auto match = [](const float2 &a, const float2 &b) {
      return std::abs(a.x - b.x) < LIMIT && std::abs(a.y - b.y) < LIMIT;
    };
    Array<int> per_edge(edges.size(), 0);
    for (const int c : corner_verts.index_range()) {
      per_edge[corner_edges[c]]++;
      for (int o = 0; o < c; o++) {
        if (corner_edges[o] != corner_edges[c]) {
          continue;
        }
        const bool same_direction = corner_verts[o] == corner_verts[c];
        const int c_next = next_corner(c), o_next = next_corner(o);
        const float2 &ca = same_direction ? uvs[c] : uvs[c_next];
        const float2 &cb = same_direction ? uvs[c_next] : uvs[c];
        if (match(uvs[o], ca) && match(uvs[o_next], cb)) {
          sets.join(corner_face[c], corner_face[o]);
        }
      }
    }
    int expected = 0;
    for (int f = 0; f < faces; f++) {
      expected += sets.find_root(f) == f ? 1 : 0;
    }
    crowded_trials += *std::max_element(per_edge.begin(), per_edge.end()) > 16 ? 1 : 0;

    UVInspectMesh view;
    view.uvs = uvs;
    view.faces = OffsetIndices<int>(face_offsets);
    view.corner_verts = corner_verts;
    view.corner_edges = corner_edges;
    view.edges_num = int(edges.size());
    const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(&view, 1), UVInspectParams());
    EXPECT_EQ(result.counts.islands, expected) << "trial " << trial;
    if (HasFailure()) {
      break;
    }
  }
  EXPECT_GT(crowded_trials, 40); /* Edges past 16 corners (grouped) were reached. */
}

TEST(uv_inspect, an_edge_many_faces_share_is_joined_in_n_log_n_work)
{
  /* Through the whole analysis: 40,000 triangles on one mesh edge with equal UVs on it, half walking it each way.
   * Every other edge is a face's own, so the shared edge is the join's only work. */
  const int faces = 40000;
  Vector<int> face_offsets = {0}, corner_verts, corner_edges;
  Vector<float2> uvs;
  int edges = 1;
  for (int f = 0; f < faces; f++) {
    const bool forward = f % 2 == 0;
    corner_verts.extend({forward ? 0 : 1, forward ? 1 : 0, 2 + f});
    corner_edges.extend({0, edges, edges + 1});
    edges += 2;
    uvs.extend({forward ? float2(0.2f, 0.1f) : float2(0.4f, 0.1f),
                forward ? float2(0.4f, 0.1f) : float2(0.2f, 0.1f),
                float2(0.3f, 0.1f + 1e-3f * float(f % 100))});
    face_offsets.append(corner_verts.size());
  }
  UVInspectMesh view;
  view.uvs = uvs;
  view.faces = OffsetIndices<int>(face_offsets);
  view.corner_verts = corner_verts;
  view.corner_edges = corner_edges;
  view.edges_num = edges;
  const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(&view, 1), UVInspectParams());
  EXPECT_EQ(result.counts.islands, 1);
  /* Met, collected, sorted (16 passes), grouped and written back: a few dozen steps per face, not faces^2 / 2. */
  EXPECT_LE(result.island_join_steps, uint64_t(48) * faces);
}

}  // namespace blender::geometry::tests
