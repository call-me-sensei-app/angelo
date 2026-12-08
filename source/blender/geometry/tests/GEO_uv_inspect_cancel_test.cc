/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * UV inspection on a mesh edge many faces share (a non-manifold fan: every triangle on one edge). Closing the UV
 * editor cancels its analysis and joins the worker on the main thread, so a cancelled analysis must return at once
 * whatever the layout; the public API only, so the same test measures any version.
 */

#include "testing/testing.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <memory>
#include <thread>
#include <utility>

#include "BLI_map.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_vector.hh"

#include "GEO_uv_inspect.hh"

namespace blender::geometry::tests {

namespace {

/** `faces` triangles on the mesh edge (0, 1), half of them walking it each way, each with its own third vertex.
 * `same_edge_uvs`: every face has the same UVs on the shared edge, tips on both sides at a hundred heights (one
 * island); else each face is a small triangle of its own on a 2e-3 grid (no two ends within the connect limit, no
 * overlaps: an island each). */
struct Fan {
  Vector<int> face_offsets = {0};
  Vector<int> corner_verts;
  Vector<int> corner_edges;
  Vector<float2> uvs;
  int edges_num = 1;

  Fan(const int faces, const bool same_edge_uvs)
  {
    for (int f = 0; f < faces; f++) {
      const float side = f % 4 < 2 ? 1.0f : -1.0f;
      const float x0 = same_edge_uvs ? 0.2f : 0.1f + 2e-3f * float(f / 200);
      const float y0 = same_edge_uvs ? 0.5f : 0.1f + 2e-3f * float(f % 200);
      const float length = same_edge_uvs ? 0.2f : 1e-3f;
      const float height = same_edge_uvs ? 1e-3f * float(1 + f % 100) : 5e-4f;
      const float2 uv0(x0, y0), uv1(x0 + length, y0), uv_tip(x0 + 0.5f * length, y0 + side * height);
      const int tip = 2 + f;
      /* Edge 0 is (0, 1); each face's other two edges are its own. */
      const int e_tip_a = edges_num++, e_tip_b = edges_num++;
      if (f % 2 == 0) {
        corner_verts.extend({0, 1, tip});
        corner_edges.extend({0, e_tip_a, e_tip_b});
        uvs.extend({uv0, uv1, uv_tip});
      }
      else {
        corner_verts.extend({1, 0, tip});
        corner_edges.extend({0, e_tip_b, e_tip_a});
        uvs.extend({uv1, uv0, uv_tip});
      }
      face_offsets.append(corner_verts.size());
    }
  }

  UVInspectMesh view() const
  {
    UVInspectMesh mesh;
    mesh.uvs = uvs;
    mesh.faces = OffsetIndices<int>(face_offsets);
    mesh.corner_verts = corner_verts;
    mesh.corner_edges = corner_edges;
    mesh.edges_num = edges_num;
    return mesh;
  }
};

double ms_since(const std::chrono::steady_clock::time_point start)
{
  return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
}

}  // namespace

TEST(uv_inspect_cancel, a_cancelled_analysis_of_an_edge_many_faces_share_returns_at_once)
{
  for (const bool same_edge_uvs : {true, false}) {
    const int faces = 40000;
    const Fan fan(faces, same_edge_uvs);
    const UVInspectMesh view = fan.view();

    /* Cancelled before it starts: the time is all cancellation latency. */
    std::atomic<bool> cancel = true;
    UVInspectParams params;
    params.cancel = &cancel;
    auto start = std::chrono::steady_clock::now();
    EXPECT_TRUE(uv_inspect(Span<UVInspectMesh>(&view, 1), params).cancelled);
    const double precancelled_ms = ms_since(start);

    /* Cancelled while it runs, as the editor closing does. */
    cancel = false;
    std::chrono::steady_clock::time_point cancelled_at, returned_at;
    std::atomic<bool> started = false;
    bool cancelled_result = false;
    std::thread worker([&]() {
      started = true;
      cancelled_result = uv_inspect(Span<UVInspectMesh>(&view, 1), params).cancelled;
      returned_at = std::chrono::steady_clock::now();
    });
    while (!started) {
      std::this_thread::yield();
    }
    /* Well inside the whole analysis (tens of milliseconds at least on any host). */
    std::this_thread::sleep_for(std::chrono::milliseconds(2));
    cancelled_at = std::chrono::steady_clock::now();
    cancel = true;
    worker.join();
    const double latency_ms = std::chrono::duration<double, std::milli>(returned_at - cancelled_at).count();

    /* Not cancelled: the whole analysis, and what it finds. */
    cancel = false;
    start = std::chrono::steady_clock::now();
    const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(&view, 1), params);
    const double full_ms = ms_since(start);
    EXPECT_FALSE(result.cancelled);
    EXPECT_EQ(result.counts.islands, same_edge_uvs ? 1 : faces);

    printf("uv_inspect fan of %d faces on one edge, %s: full %.1f ms, cancelled before start %.2f ms, "
           "cancelled while running %.2f ms after the flag (%s)\n",
           faces,
           same_edge_uvs ? "same edge UVs" : "distinct edge UVs",
           full_ms,
           precancelled_ms,
           latency_ms,
           cancelled_result ? "cancelled" : "had finished");
    /* Generous for a loaded host: the old pairwise join took seconds here. While running, the flag can only be set
     * by the clock (the public API has no hook), so a host that finished first is reported, not failed; the helper's
     * own tests (GEO_uv_inspect_edges_test.cc) cancel deterministically while sorting and while comparing. */
    EXPECT_LT(precancelled_ms, 1000.0);
    EXPECT_LT(latency_ms, 1000.0);
  }
}

/** A mesh given as faces of corners, for the sweep below. */
struct Layout {
  const char *name;
  Vector<int> face_offsets = {0};
  Vector<int> corner_verts;
  Vector<int> corner_edges;
  Vector<float2> uvs;
  int verts = 0;
  int edges_num = 0;
  Map<std::pair<int, int>, int> edges;

  void add_face(const Span<int> face_verts, const Span<float2> face_uvs)
  {
    for (const int i : face_verts.index_range()) {
      const int a = face_verts[i], b = face_verts[(i + 1) % face_verts.size()];
      corner_verts.append(a);
      corner_edges.append(edges.lookup_or_add({std::min(a, b), std::max(a, b)}, edges.size()));
      uvs.append(face_uvs[i]);
    }
    face_offsets.append(corner_verts.size());
    edges_num = int(edges.size());
  }
  /** An n x n grid of connected quads over (x0, y0)-(x0 + size, y0 + size). */
  void add_grid(const int n, const float x0, const float y0, const float size)
  {
    const int v0 = verts;
    verts += (n + 1) * (n + 1);
    auto vid = [&](int i, int j) { return v0 + j * (n + 1) + i; };
    auto uv = [&](int i, int j) { return float2(x0 + size * i / n, y0 + size * j / n); };
    for (int j = 0; j < n; j++) {
      for (int i = 0; i < n; i++) {
        add_face({vid(i, j), vid(i + 1, j), vid(i + 1, j + 1), vid(i, j + 1)},
                 {uv(i, j), uv(i + 1, j), uv(i + 1, j + 1), uv(i, j + 1)});
      }
    }
  }
  UVInspectMesh view() const
  {
    UVInspectMesh mesh;
    mesh.uvs = uvs;
    mesh.faces = OffsetIndices<int>(face_offsets);
    mesh.corner_verts = corner_verts;
    mesh.corner_edges = corner_edges;
    mesh.edges_num = edges_num;
    return mesh;
  }
};

/* Measurement, not a check (run with --gtest_also_run_disabled_tests): for big layouts, the time from raising the
 * cancel flag to the analysis returning, with the flag raised at 40 moments across a whole run (each the least of
 * three tries); the worst of them and where in the run it was (as the editor's close sees it). Padding and
 * triangles on, as the editor runs it. */
TEST(uv_inspect_cancel, DISABLED_cancel_latency_sweep)
{
  Vector<std::unique_ptr<Layout>> layouts;
  layouts.append(std::make_unique<Layout>(Layout{"grid 1000x1000, one island"}));
  layouts.last()->add_grid(1000, 0.01f, 0.01f, 0.98f);
  layouts.append(std::make_unique<Layout>(Layout{"1024 islands of 32x32"}));
  for (int k = 0; k < 1024; k++) {
    layouts.last()->add_grid(32, 0.001f + 0.03125f * (k % 32), 0.001f + 0.03125f * (k / 32), 0.0305f);
  }
  /* Held out (a seam-heavy atlas): every face its own island, a million of them, all closer than the gap. */
  layouts.append(std::make_unique<Layout>(Layout{"1M one-face islands"}));
  for (int k = 0; k < 1000 * 1000; k++) {
    Layout &atlas = *layouts.last();
    const float x = 0.0005f + 0.000999f * (k % 1000), y = 0.0005f + 0.000999f * (k / 1000);
    const int v = atlas.verts;
    atlas.verts += 4;
    atlas.add_face({v, v + 1, v + 2, v + 3},
                   {float2(x, y), float2(x + 0.0008f, y), float2(x + 0.0008f, y + 0.0008f), float2(x, y + 0.0008f)});
  }
  layouts.append(std::make_unique<Layout>(Layout{"two 700x700 grids overlapping"}));
  layouts.last()->add_grid(700, 0.01f, 0.01f, 0.9f);
  layouts.last()->add_grid(700, 0.05f, 0.05f, 0.9f);
  for (const bool same : {true, false}) {
    const Fan fan(40000, same);
    auto layout = std::make_unique<Layout>(Layout{same ? "fan 40k, same edge UVs" : "fan 40k, distinct edge UVs"});
    layout->face_offsets = fan.face_offsets;
    layout->corner_verts = fan.corner_verts;
    layout->corner_edges = fan.corner_edges;
    layout->uvs = fan.uvs;
    layout->edges_num = fan.edges_num;
    layouts.append(std::move(layout));
  }
  for (const std::unique_ptr<Layout> &layout : layouts) {
    const UVInspectMesh view = layout->view();
    std::atomic<bool> cancel = false;
    UVInspectParams params;
    params.cancel = &cancel;
    params.gap = 0.001f;
    params.want_triangles = true;
    auto start = std::chrono::steady_clock::now();
    const UVInspectResult full = uv_inspect(Span<UVInspectMesh>(&view, 1), params);
    const double full_ms = ms_since(start);
    /* The editor's draw buffers (uvedit_inspect.cc, `analyse`): three UVs and a flag per flagged triangle, copied
     * after the analysis returns and before the worker can see a cancel again. */
    start = std::chrono::steady_clock::now();
    Vector<float2> draw_tris;
    Vector<uint8_t> draw_flags;
    draw_tris.reserve(3 * full.triangles.size());
    draw_flags.reserve(full.triangles.size());
    for (const UVInspectTriangle &tri : full.triangles) {
      draw_tris.extend({tri.co[0], tri.co[1], tri.co[2]});
      draw_flags.append(full.face_flags[tri.mesh][tri.face]);
    }
    const double packing_ms = ms_since(start);
    double worst_ms = 0.0, worst_at = 0.0;
    int stopped = 0, late = 0;
    for (int k = 0; k < 40; k++) {
      const double at_ms = full_ms * k / 40.0;
      /* Each moment three times, its least latency kept: the scheduler pausing a thread on a busy host is not work
       * between cancellation checks. */
      double best = -1.0;
      for (int repeat = 0; repeat < 3; repeat++) {
        cancel = false;
        std::atomic<bool> started = false;
        std::chrono::steady_clock::time_point returned_at;
        bool was_cancelled = false;
        std::thread worker([&]() {
          started = true;
          was_cancelled = uv_inspect(Span<UVInspectMesh>(&view, 1), params).cancelled;
          returned_at = std::chrono::steady_clock::now();
        });
        while (!started) {
          std::this_thread::yield();
        }
        const auto begin = std::chrono::steady_clock::now();
        while (ms_since(begin) < at_ms) {
        }
        const auto cancelled_at = std::chrono::steady_clock::now();
        cancel = true;
        worker.join();
        const double latency = std::chrono::duration<double, std::milli>(returned_at - cancelled_at).count();
        if (latency < 0.0) {
          continue; /* Returned before the flag was raised. */
        }
        /* Counted whether the result says cancelled or not: a cancel raised after the last check still waits. */
        late += was_cancelled ? 0 : 1;
        best = best < 0.0 ? latency : std::min(best, latency);
      }
      if (best < 0.0) {
        continue;
      }
      stopped++;
      if (best > worst_ms) {
        worst_ms = best;
        worst_at = at_ms / full_ms;
      }
    }
    printf("cancel sweep %s: %d faces, %lld flagged triangles (draw packing %.1f ms), full %.1f ms; worst %.2f ms "
           "after the flag at %.0f%% of the run (%d of 40 moments measured; %d tries raised after the last check)\n",
           layout->name,
           int(layout->face_offsets.size() - 1),
           (long long)full.triangles.size(),
           packing_ms,
           full_ms,
           worst_ms,
           100.0 * worst_at,
           stopped,
           late);
  }
}

}  // namespace blender::geometry::tests
