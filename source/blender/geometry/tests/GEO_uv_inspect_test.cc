/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <limits>
#include <cfloat>
#include <chrono>
#include <cmath>
#include <cstdio>

#include "BLI_array.hh"
#include "BLI_map.hh"
#include "BLI_math_vector.hh"
#include "BLI_vector.hh"

#include "GEO_uv_inspect.hh"

namespace blender::geometry::tests {

/** A face list with per-corner UVs; edges are found from vertex pairs like a mesh's. */
struct TestMesh {
  Vector<int> face_offsets = {0};
  Vector<int> corner_verts;
  Vector<int> corner_edges;
  Vector<float2> uvs;
  Vector<bool> skip;
  Map<std::pair<int, int>, int> edges;
  int verts = 0;

  /** A face over the given vertices with one UV per corner. */
  int add_face(Span<int> verts_of_face, Span<float2> face_uvs)
  {
    for (const int i : verts_of_face.index_range()) {
      const int a = verts_of_face[i];
      const int b = verts_of_face[(i + 1) % verts_of_face.size()];
      const std::pair<int, int> key(std::min(a, b), std::max(a, b));
      corner_verts.append(a);
      corner_edges.append(edges.lookup_or_add(key, edges.size()));
      uvs.append(face_uvs[i]);
    }
    face_offsets.append(corner_verts.size());
    skip.append(false);
    return face_offsets.size() - 2;
  }

  /** A quad with its own four vertices (its own island) at UV rectangle (x0, y0)-(x1, y1). */
  int add_quad(const float x0, const float y0, const float x1, const float y1)
  {
    const int v = verts;
    verts += 4;
    return add_face({v, v + 1, v + 2, v + 3},
                    {float2(x0, y0), float2(x1, y0), float2(x1, y1), float2(x0, y1)});
  }

  /** An n x n grid of connected quads covering (x0, y0)-(x0 + size, y0 + size): one island. */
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

  int faces_num() const
  {
    return face_offsets.size() - 1;
  }

  UVInspectMesh view() const
  {
    UVInspectMesh mesh;
    mesh.uvs = uvs;
    mesh.faces = OffsetIndices<int>(face_offsets);
    mesh.corner_verts = corner_verts;
    mesh.corner_edges = corner_edges;
    mesh.edges_num = int(edges.size());
    mesh.face_skip = skip;
    return mesh;
  }
};

static UVInspectResult inspect(const TestMesh &mesh, const float gap = 0.0f, Span<int> tiles = {})
{
  const UVInspectMesh view = mesh.view();
  UVInspectParams params;
  params.gap = gap;
  params.tiles = tiles;
  return uv_inspect(Span<UVInspectMesh>(&view, 1), params);
}

static bool has(const UVInspectResult &result, const int face, const uint8_t bit)
{
  return (result.face_flags[0][face] & bit) != 0;
}

TEST(uv_inspect, gap_follows_the_mips_rule)
{
  EXPECT_FLOAT_EQ(uv_inspect_gap(1024, 4), 32.0f / 1024.0f);
  EXPECT_FLOAT_EQ(uv_inspect_gap(4096, 0), 2.0f / 4096.0f);
  EXPECT_FLOAT_EQ(uv_inspect_gap(0, 4), 0.0f);
}

TEST(uv_inspect, clean_grid_has_nothing)
{
  TestMesh mesh;
  mesh.add_grid(8, 0.1f, 0.1f, 0.8f);
  const UVInspectResult result = inspect(mesh, uv_inspect_gap(1024, 4));
  EXPECT_EQ(result.counts.faces, 64);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_EQ(result.counts.padding_faces, 0);
  EXPECT_EQ(result.counts.flipped_faces, 0);
  EXPECT_EQ(result.counts.bounds_faces, 0);
  EXPECT_EQ(result.counts.stacked_islands, 0);
}

TEST(uv_inspect, partial_overlap_flags_both)
{
  TestMesh mesh;
  const int a = mesh.add_quad(0.1f, 0.1f, 0.4f, 0.4f);
  const int b = mesh.add_quad(0.3f, 0.3f, 0.6f, 0.6f);
  const int c = mesh.add_quad(0.7f, 0.7f, 0.9f, 0.9f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, a, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, b, UV_INSPECT_OVERLAP));
  EXPECT_FALSE(has(result, c, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_faces, 2);
  EXPECT_EQ(result.counts.overlap_islands, 2);
}

TEST(uv_inspect, containment_is_overlap)
{
  TestMesh mesh;
  const int outer = mesh.add_quad(0.1f, 0.1f, 0.9f, 0.9f);
  const int inner = mesh.add_quad(0.4f, 0.4f, 0.5f, 0.5f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, outer, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, inner, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, touching_islands_do_not_overlap_but_lack_padding)
{
  TestMesh mesh;
  const int a = mesh.add_quad(0.1f, 0.1f, 0.4f, 0.4f);
  const int b = mesh.add_quad(0.4f, 0.1f, 0.7f, 0.4f); /* Shares an edge position, separate vertices. */
  const int c = mesh.add_quad(0.4f, 0.4f, 0.6f, 0.6f); /* Touches a at one corner only. */
  const UVInspectResult no_gap = inspect(mesh);
  EXPECT_EQ(no_gap.counts.overlap_faces, 0);
  EXPECT_EQ(no_gap.counts.islands, 3);
  const UVInspectResult with_gap = inspect(mesh, 0.01f);
  EXPECT_TRUE(has(with_gap, a, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(with_gap, b, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(with_gap, c, UV_INSPECT_PADDING));
}

TEST(uv_inspect, padding_respects_the_gap)
{
  TestMesh mesh;
  const int a = mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
  const int b = mesh.add_quad(0.32f, 0.1f, 0.5f, 0.3f); /* 0.02 from a. */
  const int c = mesh.add_quad(0.8f, 0.8f, 0.9f, 0.9f);  /* Far from both. */
  const UVInspectResult tight = inspect(mesh, 0.03f);
  EXPECT_TRUE(has(tight, a, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(tight, b, UV_INSPECT_PADDING));
  EXPECT_FALSE(has(tight, c, UV_INSPECT_PADDING));
  EXPECT_EQ(tight.counts.padding_islands, 2);
  const UVInspectResult loose = inspect(mesh, 0.015f);
  EXPECT_EQ(loose.counts.padding_faces, 0);
}

TEST(uv_inspect, padding_ignores_the_same_island_and_other_tiles)
{
  TestMesh mesh;
  /* A U-shaped island whose arms are close to each other: one island, so no padding. */
  const int v = mesh.verts;
  mesh.verts += 8;
  mesh.add_face({v, v + 1, v + 2, v + 3},
                {float2(0.1f, 0.1f), float2(0.2f, 0.1f), float2(0.2f, 0.5f), float2(0.1f, 0.5f)});
  mesh.add_face({v + 1, v + 4, v + 5, v + 2},
                {float2(0.2f, 0.1f), float2(0.21f, 0.1f), float2(0.21f, 0.2f), float2(0.2f, 0.5f)});
  mesh.add_face({v + 4, v + 6, v + 7, v + 5},
                {float2(0.21f, 0.1f), float2(0.31f, 0.1f), float2(0.31f, 0.5f), float2(0.21f, 0.2f)});
  /* Two islands either side of the 1001/1002 border. */
  mesh.add_quad(0.9f, 0.5f, 0.999f, 0.6f);
  mesh.add_quad(1.001f, 0.5f, 1.1f, 0.6f);
  const std::array<int, 2> tiles = {1001, 1002};
  const UVInspectResult result = inspect(mesh, 0.05f, tiles);
  EXPECT_EQ(result.counts.islands, 3);
  EXPECT_EQ(result.counts.padding_faces, 0);
  EXPECT_EQ(result.counts.bounds_faces, 0);
}

TEST(uv_inspect, flipped_faces)
{
  TestMesh mesh;
  const int normal = mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
  const int flipped = mesh.add_quad(0.6f, 0.1f, 0.4f, 0.3f); /* Mirrored in u. */
  const UVInspectResult result = inspect(mesh);
  EXPECT_FALSE(has(result, normal, UV_INSPECT_FLIPPED));
  EXPECT_TRUE(has(result, flipped, UV_INSPECT_FLIPPED));
  EXPECT_EQ(result.counts.flipped_faces, 1);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, bounds)
{
  TestMesh mesh;
  const int inside = mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
  const int crossing = mesh.add_quad(0.9f, 0.1f, 1.1f, 0.3f);
  const int next_tile = mesh.add_quad(1.2f, 0.1f, 1.4f, 0.3f);
  const int negative = mesh.add_quad(-0.4f, 0.1f, -0.2f, 0.3f);
  const int on_edge = mesh.add_quad(0.0f, 0.0f, 1.0f, 0.05f); /* Exactly the tile's width. */
  const UVInspectResult only_1001 = inspect(mesh);
  EXPECT_FALSE(has(only_1001, inside, UV_INSPECT_BOUNDS));
  EXPECT_TRUE(has(only_1001, crossing, UV_INSPECT_BOUNDS));
  EXPECT_TRUE(has(only_1001, next_tile, UV_INSPECT_BOUNDS));
  EXPECT_TRUE(has(only_1001, negative, UV_INSPECT_BOUNDS));
  EXPECT_FALSE(has(only_1001, on_edge, UV_INSPECT_BOUNDS));
  const std::array<int, 2> tiles = {1001, 1002};
  const UVInspectResult udim = inspect(mesh, 0.0f, tiles);
  EXPECT_TRUE(has(udim, crossing, UV_INSPECT_BOUNDS)); /* Straddles two tiles. */
  EXPECT_FALSE(has(udim, next_tile, UV_INSPECT_BOUNDS));
  EXPECT_TRUE(has(udim, negative, UV_INSPECT_BOUNDS));
}

TEST(uv_inspect, stacked_islands_are_not_overlaps)
{
  TestMesh mesh;
  mesh.add_grid(3, 0.1f, 0.1f, 0.3f);
  mesh.add_grid(3, 0.1f, 0.1f, 0.3f);
  mesh.add_grid(3, 0.1f, 0.1f, 0.3f);
  mesh.add_quad(0.2f, 0.2f, 0.35f, 0.35f); /* Lies on the stack, is not part of it. */
  const UVInspectResult result = inspect(mesh, 0.01f);
  EXPECT_EQ(result.counts.islands, 4);
  EXPECT_EQ(result.counts.stacked_islands, 3);
  /* The quad overlaps faces of every copy; copies never overlap each other. */
  EXPECT_TRUE(has(result, 27, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_islands, 4);
  int stack_faces_overlapping = 0;
  for (int f = 0; f < 27; f++) {
    stack_faces_overlapping += has(result, f, UV_INSPECT_OVERLAP) ? 1 : 0;
  }
  /* The quad covers cell (1, 1) of each 3 x 3 grid and parts of (2, 1), (1, 2) and (2, 2); it only touches the
   * first row and column. */
  EXPECT_EQ(stack_faces_overlapping, 12);
}

TEST(uv_inspect, stacked_copies_alone_are_clean)
{
  TestMesh mesh;
  for (int i = 0; i < 50; i++) {
    mesh.add_grid(2, 0.1f, 0.1f, 0.2f);
  }
  const UVInspectResult result = inspect(mesh, 0.05f);
  EXPECT_EQ(result.counts.stacked_islands, 50);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_EQ(result.counts.padding_faces, 0);
}

TEST(uv_inspect, mirrored_stack_is_stacked_and_flipped)
{
  TestMesh mesh;
  mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
  /* The same square, corners in the opposite order: a mirrored part sharing the UVs. */
  const int v = mesh.verts;
  mesh.verts += 4;
  const int mirrored = mesh.add_face(
      {v, v + 1, v + 2, v + 3},
      {float2(0.1f, 0.1f), float2(0.1f, 0.3f), float2(0.3f, 0.3f), float2(0.3f, 0.1f)});
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_TRUE(has(result, mirrored, UV_INSPECT_FLIPPED));
}

TEST(uv_inspect, mirror_image_in_the_same_box_is_an_overlap)
{
  /* An L-shaped island and its mirror image share box, area and face count, but not the place. */
  TestMesh mesh;
  auto add_l = [&](const bool mirror) {
    const float2 pts[8] = {float2(0.1f, 0.1f),
                           float2(0.2f, 0.1f),
                           float2(0.5f, 0.1f),
                           float2(0.1f, 0.2f),
                           float2(0.2f, 0.2f),
                           float2(0.5f, 0.2f),
                           float2(0.1f, 0.5f),
                           float2(0.2f, 0.5f)};
    const int faces[3][4] = {{0, 1, 4, 3}, {3, 4, 7, 6}, {1, 2, 5, 4}};
    const int v = mesh.verts;
    mesh.verts += 8;
    for (const auto &face : faces) {
      int verts[4];
      float2 uvs[4];
      for (int k = 0; k < 4; k++) {
        /* The mirror reverses the corner order so its faces stay unflipped. */
        const int corner = mirror ? face[3 - k] : face[k];
        verts[k] = v + corner;
        uvs[k] = mirror ? float2(0.6f - pts[corner].x, pts[corner].y) : pts[corner];
      }
      mesh.add_face(Span<int>(verts, 4), Span<float2>(uvs, 4));
    }
  };
  add_l(false);
  add_l(true);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.flipped_faces, 0);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_GT(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, fold_inside_one_island)
{
  TestMesh mesh;
  mesh.add_grid(4, 0.1f, 0.1f, 0.4f);
  /* Drag the interior vertex (2, 2) over its neighbour (3, 3): faces fold over each other. */
  const int target = 2 * 5 + 2;
  for (const int c : mesh.corner_verts.index_range()) {
    if (mesh.corner_verts[c] == target) {
      mesh.uvs[c] = float2(0.1f + 0.4f * 3.6f / 4.0f, 0.1f + 0.4f * 3.6f / 4.0f);
    }
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_GT(result.counts.overlap_faces, 0);
  EXPECT_GT(result.counts.flipped_faces, 0);
}

TEST(uv_inspect, concave_ngon_and_quad_triangulate_inside)
{
  TestMesh mesh;
  /* An L-shaped hexagon and a square filling its notch: they only touch. */
  const int v = mesh.verts;
  mesh.verts += 6;
  mesh.add_face({v, v + 1, v + 2, v + 3, v + 4, v + 5},
                {float2(0.1f, 0.1f),
                 float2(0.5f, 0.1f),
                 float2(0.5f, 0.3f),
                 float2(0.3f, 0.3f),
                 float2(0.3f, 0.5f),
                 float2(0.1f, 0.5f)});
  mesh.add_quad(0.3f, 0.3f, 0.5f, 0.5f);
  /* A concave quad (dart) and a square in its notch. */
  const int w = mesh.verts;
  mesh.verts += 4;
  mesh.add_face({w, w + 1, w + 2, w + 3},
                {float2(0.6f, 0.6f), float2(0.9f, 0.6f), float2(0.75f, 0.7f), float2(0.6f, 0.9f)});
  mesh.add_face({w + 4, w + 5, w + 6},
                {float2(0.9f, 0.62f), float2(0.9f, 0.9f), float2(0.62f, 0.9f)});
  mesh.verts += 3;
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, face_folded_onto_itself)
{
  /* A quad whose corners cross (a bow-tie) covers part of itself; a concave dart does not. */
  TestMesh mesh;
  const int v = mesh.verts;
  mesh.verts += 8;
  const int bowtie = mesh.add_face(
      {v, v + 1, v + 2, v + 3},
      {float2(0.1f, 0.1f), float2(0.3f, 0.3f), float2(0.3f, 0.1f), float2(0.1f, 0.3f)});
  const int dart = mesh.add_face(
      {v + 4, v + 5, v + 6, v + 7},
      {float2(0.6f, 0.6f), float2(0.9f, 0.6f), float2(0.75f, 0.7f), float2(0.6f, 0.9f)});
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, bowtie, UV_INSPECT_OVERLAP));
  EXPECT_FALSE(has(result, dart, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_faces, 1);
}

TEST(uv_inspect, hidden_faces_are_left_out)
{
  TestMesh mesh;
  const int a = mesh.add_quad(0.1f, 0.1f, 0.4f, 0.4f);
  const int b = mesh.add_quad(0.3f, 0.3f, 0.6f, 0.6f);
  mesh.skip[b] = true;
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.faces, 1);
  EXPECT_FALSE(has(result, a, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.face_flags[0][b], 0);
}

TEST(uv_inspect, overlaps_across_meshes)
{
  TestMesh first, second;
  first.add_quad(0.1f, 0.1f, 0.4f, 0.4f);
  second.add_quad(0.3f, 0.3f, 0.6f, 0.6f);
  second.add_quad(0.7f, 0.7f, 0.8f, 0.8f);
  const std::array<UVInspectMesh, 2> views = {first.view(), second.view()};
  const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(views), UVInspectParams{});
  EXPECT_EQ(result.face_flags.size(), 2);
  EXPECT_TRUE(result.face_flags[0][0] & UV_INSPECT_OVERLAP);
  EXPECT_TRUE(result.face_flags[1][0] & UV_INSPECT_OVERLAP);
  EXPECT_FALSE(result.face_flags[1][1] & UV_INSPECT_OVERLAP);
  EXPECT_EQ(result.counts.islands, 3);
}

TEST(uv_inspect, every_pair_around_a_non_manifold_edge_is_compared)
{
  /* Three faces on one mesh edge: the first with other UVs, the second and third matching each other. */
  TestMesh mesh;
  mesh.verts = 5;
  mesh.add_face({0, 1, 2}, {float2(0.1f, 0.1f), float2(0.2f, 0.1f), float2(0.15f, 0.2f)});
  mesh.add_face({0, 1, 3}, {float2(0.5f, 0.1f), float2(0.6f, 0.1f), float2(0.55f, 0.05f)});
  mesh.add_face({0, 1, 4}, {float2(0.5f, 0.1f), float2(0.6f, 0.1f), float2(0.55f, 0.2f)});
  const UVInspectResult result = inspect(mesh, 0.01f);
  EXPECT_EQ(result.counts.islands, 2);
  /* The shared edge is inside the second island: no padding between its own two faces. */
  EXPECT_FALSE(has(result, 1, UV_INSPECT_PADDING));
  EXPECT_FALSE(has(result, 2, UV_INSPECT_PADDING));
}

TEST(uv_inspect, inexact_join_still_finds_the_overlap)
{
  /* Two quads joined across a mesh edge whose UVs differ by 5e-5 (within the connect limit), overlapping in a
   * strip that wide: one island, and the overlap is found. */
  TestMesh mesh;
  mesh.verts = 6;
  mesh.add_face({0, 1, 2, 3},
                {float2(0.1f, 0.1f), float2(0.5f, 0.1f), float2(0.5f, 0.4f), float2(0.1f, 0.4f)});
  mesh.add_face({1, 4, 5, 2},
                {float2(0.49995f, 0.1f), float2(0.9f, 0.1f), float2(0.9f, 0.4f), float2(0.49995f, 0.4f)});
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.overlap_faces, 2);
}

TEST(uv_inspect, near_copies_are_not_a_stack)
{
  TestMesh mesh;
  mesh.add_quad(0.1f, 0.1f, 0.5f, 0.5f);
  mesh.add_quad(0.1f, 0.1f, 0.5f, 0.5f);           /* An exact copy: stacked. */
  mesh.add_quad(0.10005f, 0.1f, 0.50005f, 0.5f);   /* 5e-5 off: overlaps both. */
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 3);
  /* A chain of copies each 4e-7 apart (within half the 1e-6 tolerance step by step) does not carry a stack along it:
   * each copy joins a representative it coincides with (groups of two), and the groups overlap each other. */
  TestMesh chain;
  for (int i = 0; i < 40; i++) {
    const float d = 4e-7f * float(i);
    chain.add_quad(0.1f + d, 0.1f, 0.5f + d, 0.5f);
  }
  const UVInspectResult chained = inspect(chain);
  EXPECT_EQ(chained.counts.overlap_faces, 40); /* How the copies group depends on float rounding; this does not. */
}

TEST(uv_inspect, an_island_on_a_tile_edge_is_in_the_allowed_tile)
{
  TestMesh mesh;
  const int edge = mesh.add_quad(0.999998f, 0.2f, 1.000004f, 0.3f);
  const UVInspectResult only_1001 = inspect(mesh);
  EXPECT_FALSE(has(only_1001, edge, UV_INSPECT_BOUNDS));
  const std::array<int, 1> only_1002 = {1002};
  const UVInspectResult in_1002 = inspect(mesh, 0.0f, only_1002);
  EXPECT_FALSE(has(in_1002, edge, UV_INSPECT_BOUNDS));
}

TEST(uv_inspect, uvs_that_are_not_numbers_are_out_of_bounds)
{
  TestMesh mesh;
  const int bad = mesh.add_quad(0.1f, 0.1f, 0.2f, 0.2f);
  mesh.uvs[1] = float2(std::numeric_limits<float>::quiet_NaN(), 0.1f);
  const int huge = mesh.add_quad(0.3f, 0.1f, 0.4f, 0.2f);
  mesh.uvs[5] = float2(1e30f, 0.1f);
  const int fine = mesh.add_quad(0.5f, 0.1f, 0.6f, 0.2f);
  const UVInspectResult result = inspect(mesh, 0.01f);
  EXPECT_TRUE(has(result, bad, UV_INSPECT_BOUNDS));
  EXPECT_TRUE(has(result, huge, UV_INSPECT_BOUNDS));
  EXPECT_EQ(result.face_flags[0][fine], 0);
  EXPECT_EQ(result.counts.faces, 3);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.bounds_faces, 2);
}

TEST(uv_inspect, results_do_not_depend_on_the_tile)
{
  /* The same pairs (overlapping by 1e-4, touching, 1e-3 apart) in tile 1001 and far out in tile 1991. */
  for (const float2 offset : {float2(0.0f), float2(9.0f, 99.0f)}) {
    TestMesh mesh;
    auto quad = [&](float x0, float y0, float x1, float y1) {
      return mesh.add_quad(x0 + offset.x, y0 + offset.y, x1 + offset.x, y1 + offset.y);
    };
    const int a = quad(0.1f, 0.1f, 0.3f, 0.3f), b = quad(0.2999f, 0.1f, 0.5f, 0.3f);
    const int c = quad(0.1f, 0.5f, 0.3f, 0.7f), d = quad(0.3f, 0.5f, 0.5f, 0.7f);
    const int e = quad(0.1f, 0.8f, 0.3f, 0.9f), g = quad(0.301f, 0.8f, 0.5f, 0.9f);
    const UVInspectResult result = inspect(mesh);
    EXPECT_TRUE(has(result, a, UV_INSPECT_OVERLAP) && has(result, b, UV_INSPECT_OVERLAP)) << offset.x;
    EXPECT_FALSE(has(result, c, UV_INSPECT_OVERLAP) || has(result, d, UV_INSPECT_OVERLAP)) << offset.x;
    EXPECT_FALSE(has(result, e, UV_INSPECT_OVERLAP) || has(result, g, UV_INSPECT_OVERLAP)) << offset.x;
  }
}

TEST(uv_inspect, a_quad_with_a_straight_corner_is_split_inside)
{
  /* Corners 0, 1, 2 on one line: the face is the triangle 0-2-3. A small face beside it, inside triangle 1-2-3
   * but outside the face, is no overlap. */
  TestMesh mesh;
  mesh.verts = 7;
  mesh.add_face({0, 1, 2, 3},
                {float2(0.1f, 0.1f), float2(0.9f, 0.1f), float2(0.5f, 0.1f), float2(0.5f, 0.8f)});
  mesh.add_face({4, 5, 6}, {float2(0.6f, 0.2f), float2(0.7f, 0.2f), float2(0.6f, 0.3f)});
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, an_island_with_many_partners_is_checked_exactly)
{
  /* An L-shaped island (clean) whose box holds 100 small quads in its notch, none touching it, and one quad on its
   * arm: only that one overlaps. */
  TestMesh mesh;
  mesh.verts = 6;
  mesh.add_face({0, 1, 2, 3, 4, 5},
                {float2(0.05f, 0.05f),
                 float2(0.95f, 0.05f),
                 float2(0.95f, 0.15f),
                 float2(0.15f, 0.15f),
                 float2(0.15f, 0.95f),
                 float2(0.05f, 0.95f)});
  for (int j = 0; j < 10; j++) {
    for (int i = 0; i < 10; i++) {
      mesh.add_quad(0.2f + 0.07f * i, 0.2f + 0.07f * j, 0.25f + 0.07f * i, 0.25f + 0.07f * j);
    }
  }
  const int on_arm = mesh.add_quad(0.5f, 0.1f, 0.55f, 0.2f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, 0, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, on_arm, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_faces, 2);
}

TEST(uv_inspect, shifted_copy_in_another_mesh_overlaps)
{
  TestMesh first, second;
  first.add_grid(3, 0.01f, 0.01f, 0.3f);
  second.add_grid(3, 0.06f, 0.01f, 0.3f);
  const std::array<UVInspectMesh, 2> views = {first.view(), second.view()};
  UVInspectParams params;
  params.gap = uv_inspect_gap(1024, 4);
  const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(views), params);
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_EQ(result.counts.overlap_islands, 2);
  EXPECT_EQ(result.counts.padding_islands, 2);
}

TEST(uv_inspect, cancel_and_triangles)
{
  TestMesh mesh;
  mesh.add_quad(0.1f, 0.1f, 0.4f, 0.4f);
  mesh.add_quad(0.3f, 0.3f, 0.6f, 0.6f);
  mesh.add_quad(0.7f, 0.7f, 0.8f, 0.8f);
  const UVInspectMesh view = mesh.view();
  std::atomic<bool> cancel = true;
  UVInspectParams params;
  params.cancel = &cancel;
  EXPECT_TRUE(uv_inspect(Span<UVInspectMesh>(&view, 1), params).cancelled);
  cancel = false;
  params.want_triangles = true;
  const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(&view, 1), params);
  EXPECT_FALSE(result.cancelled);
  EXPECT_EQ(result.triangles.size(), 4); /* Two flagged quads, two triangles each. */
  for (const UVInspectTriangle &tri : result.triangles) {
    EXPECT_NE(tri.face, 2);
  }
}

/* -------------------------------------------------------------------- */
/** \name Held out: random layouts against a brute-force reference
 *
 * The layouts are never used to develop the code: random axis-aligned and rotated quads, with per-face flags
 * compared to an all-pairs check of the same definitions (overlap: interiors meet; padding: the closest points of
 * two islands in one tile are nearer than the gap).
 * \{ */

struct Lcg {
  uint32_t state;
  float next()
  {
    state = state * 1664525u + 1013904223u;
    return float(state >> 8) / float(1 << 24);
  }
};

static bool reference_point_in_quad(const float2 &p, const float2 q[4])
{
  /* Quads here are convex and counter-clockwise or clockwise: same sign for every edge. */
  int pos = 0, neg = 0;
  for (int i = 0; i < 4; i++) {
    const float2 e = q[(i + 1) % 4] - q[i];
    const float s = e.x * (p.y - q[i].y) - e.y * (p.x - q[i].x);
    pos += s > 1e-7f;
    neg += s < -1e-7f;
  }
  return pos == 0 || neg == 0;
}

static float reference_point_seg(const float2 &p, const float2 &a, const float2 &b)
{
  const float2 e = b - a;
  const float t = std::clamp(math::dot(p - a, e) / math::length_squared(e), 0.0f, 1.0f);
  return math::distance(p, a + e * t);
}

static bool reference_cross(const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1)
{
  auto side = [](const float2 &a, const float2 &b, const float2 &c) {
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
  };
  return side(a0, a1, b0) * side(a0, a1, b1) < 0.0f && side(b0, b1, a0) * side(b0, b1, a1) < 0.0f;
}

static float reference_seg_dist(const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1)
{
  if (reference_cross(a0, a1, b0, b1)) {
    return 0.0f;
  }
  return std::min({reference_point_seg(a0, b0, b1),
                   reference_point_seg(a1, b0, b1),
                   reference_point_seg(b0, a0, a1),
                   reference_point_seg(b1, a0, a1)});
}

TEST(uv_inspect, extra_faces_on_interior_edges_are_overlaps)
{
  /* Two triangles laid exactly over an interior quad of a grid, on the grid's own vertices and UVs: every join is
   * exact, but the shared edges have three faces each, so the island is not provably clean. */
  TestMesh mesh;
  const int n = 4;
  const int v0 = mesh.verts;
  mesh.add_grid(n, 0.1f, 0.1f, 0.4f);
  auto vid = [&](int i, int j) { return v0 + j * (n + 1) + i; };
  auto uv = [&](int i, int j) { return float2(0.1f + 0.4f * i / n, 0.1f + 0.4f * j / n); };
  const int t0 = mesh.add_face({vid(1, 1), vid(2, 1), vid(2, 2)}, {uv(1, 1), uv(2, 1), uv(2, 2)});
  const int t1 = mesh.add_face({vid(1, 1), vid(2, 2), vid(1, 2)}, {uv(1, 1), uv(2, 2), uv(1, 2)});
  const int under = 1 * n + 1;
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.flipped_faces, 0);
  EXPECT_TRUE(has(result, t0, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, t1, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, under, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_faces, 3);
}

TEST(uv_inspect, notched_diamond_and_its_mirror_are_not_a_stack)
{
  /* A diamond of two quads with notches on its upper-right and lower-left edges, both notch vertices on the vertical
   * axis, and its mirror image about that axis: same corners, area, centroid and box, different regions. */
  TestMesh mesh;
  const float2 r(0.9f, 0.5f), n1(0.5f, 0.6f), t(0.5f, 0.9f), l(0.1f, 0.5f), n2(0.5f, 0.4f), b(0.5f, 0.1f);
  auto add_diamond = [&](const bool mirror) {
    const float2 pts[6] = {r, n1, t, l, n2, b};
    const int faces[2][4] = {{1, 2, 3, 4}, {4, 5, 0, 1}};
    const int v = mesh.verts;
    mesh.verts += 6;
    for (const auto &face : faces) {
      int verts[4];
      float2 uvs[4];
      for (int k = 0; k < 4; k++) {
        const int corner = mirror ? face[3 - k] : face[k];
        verts[k] = v + corner;
        uvs[k] = mirror ? float2(1.0f - pts[corner].x, pts[corner].y) : pts[corner];
      }
      mesh.add_face(Span<int>(verts, 4), Span<float2>(uvs, 4));
    }
  };
  add_diamond(false);
  add_diamond(true);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.flipped_faces, 0);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_EQ(result.counts.overlap_faces, 4);

  /* The same diamond twice is a stack, whatever corner each face starts at. */
  TestMesh copies;
  for (int copy = 0; copy < 2; copy++) {
    const float2 pts[6] = {r, n1, t, l, n2, b};
    const int faces[2][4] = {{1, 2, 3, 4}, {4, 5, 0, 1}};
    const int v = copies.verts;
    copies.verts += 6;
    for (const auto &face : faces) {
      int verts[4];
      float2 uvs[4];
      for (int k = 0; k < 4; k++) {
        const int corner = face[(k + copy) % 4];
        verts[k] = v + corner;
        uvs[k] = pts[corner];
      }
      copies.add_face(Span<int>(verts, 4), Span<float2>(uvs, 4));
    }
  }
  const UVInspectResult stacked = inspect(copies);
  EXPECT_EQ(stacked.counts.stacked_islands, 2);
  EXPECT_EQ(stacked.counts.overlap_faces, 0);
}

TEST(uv_inspect, concave_ngon_in_both_windings_triangulates_inside)
{
  /* A pentagon with a reflex corner reaching almost to the opposite edge, counter-clockwise and clockwise. */
  const float2 ring[5] = {
      float2(0.125f, 0.875f), float2(1.0f, 0.0f), float2(1.0f, 1.0f), float2(0.0f, 1.0f), float2(0.0f, 0.0f)};
  for (const bool reverse : {false, true}) {
    TestMesh mesh;
    int verts[5];
    float2 uvs[5];
    for (int k = 0; k < 5; k++) {
      const int corner = reverse ? 4 - k : k;
      verts[k] = corner;
      uvs[k] = float2(0.1f, 0.1f) + ring[corner] * 0.8f;
    }
    mesh.verts = 5;
    const int face = mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
    const UVInspectResult result = inspect(mesh);
    EXPECT_FALSE(has(result, face, UV_INSPECT_OVERLAP)) << reverse;
    EXPECT_EQ(has(result, face, UV_INSPECT_FLIPPED), reverse);
  }
}

TEST(uv_inspect, a_star_face_overlaps_itself)
{
  /* A five-pointed star drawn as one face: its ring crosses itself, so its own triangles cover its centre twice. */
  TestMesh mesh;
  const float2 star[5] = {
      float2(0.5f, 0.9f), float2(0.26f, 0.17f), float2(0.88f, 0.62f), float2(0.12f, 0.62f), float2(0.74f, 0.17f)};
  mesh.verts = 5;
  const int face = mesh.add_face({0, 1, 2, 3, 4}, Span<float2>(star, 5));
  const int other = mesh.add_quad(0.92f, 0.92f, 0.98f, 0.98f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, face, UV_INSPECT_OVERLAP));
  EXPECT_FALSE(has(result, other, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, overlap_along_one_axis_survives_moving_along_the_other)
{
  /* Quads overlapping by 1e-5 in U keep overlapping when both move far along V (their U values are unchanged). */
  for (const float dv : {0.0f, 99.0f}) {
    TestMesh mesh;
    const int a = mesh.add_quad(0.1f, 0.1f + dv, 0.3f, 0.3f + dv);
    const int b = mesh.add_quad(0.29999f, 0.1f + dv, 0.5f, 0.3f + dv);
    const UVInspectResult result = inspect(mesh);
    EXPECT_TRUE(has(result, a, UV_INSPECT_OVERLAP)) << dv;
    EXPECT_TRUE(has(result, b, UV_INSPECT_OVERLAP)) << dv;
  }
}

TEST(uv_inspect, islands_outside_udim_space_have_no_padding)
{
  /* Close islands at negative U are out of bounds; they are in no texture, so they cannot bleed into each other. */
  TestMesh mesh;
  mesh.add_quad(-0.9f, 0.1f, -0.5f, 0.5f);
  mesh.add_quad(-0.49f, 0.1f, -0.1f, 0.5f);
  const UVInspectResult result = inspect(mesh, 0.05f);
  EXPECT_EQ(result.counts.bounds_faces, 2);
  EXPECT_EQ(result.counts.padding_faces, 0);
}

TEST(uv_inspect, a_stack_copy_close_to_a_third_island_flags_both)
{
  /* Copy b is within the stack tolerance of a, but just inside the gap to c where a is just outside it. */
  const float gap = 0.05f;
  for (const bool copy_first : {false, true}) {
    TestMesh mesh;
    const float shift = 4.5e-7f; /* Within half the tolerance: a stack. */
    int a, b;
    if (copy_first) {
      b = mesh.add_quad(0.1f + shift, 0.1f, 0.3f + shift, 0.3f);
      a = mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
    }
    else {
      a = mesh.add_quad(0.1f, 0.1f, 0.3f, 0.3f);
      b = mesh.add_quad(0.1f + shift, 0.1f, 0.3f + shift, 0.3f);
    }
    const int c = mesh.add_quad(0.3f + gap + 2e-7f, 0.1f, 0.6f, 0.3f);
    const UVInspectResult result = inspect(mesh, gap);
    EXPECT_EQ(result.counts.stacked_islands, 2) << copy_first;
    EXPECT_FALSE(has(result, a, UV_INSPECT_OVERLAP)) << copy_first;
    EXPECT_TRUE(has(result, b, UV_INSPECT_PADDING)) << copy_first;
    EXPECT_TRUE(has(result, c, UV_INSPECT_PADDING)) << copy_first;
  }
}

TEST(uv_inspect, a_copy_far_out_on_v_is_judged_along_u_by_its_own_rounding)
{
  /* At V near 99 the rounding along V is about 1.5e-5, along U at 0.5 about 1e-7. B is A moved right by 2^-16 and
   * up by one float step: along U that is far more than either, so B is no copy of A, and it overlaps C, which
   * starts 2^-17 right of A's end. */
  TestMesh mesh;
  const float v0 = 99.1f, v1 = 99.3f;
  const float v0_up = std::nextafter(v0, 100.0f), v1_up = std::nextafter(v1, 100.0f);
  const float shift = 1.0f / 65536.0f;
  const int a = mesh.add_quad(0.3f, v0, 0.5f, v1);
  const int b = mesh.add_quad(0.3f + shift, v0_up, 0.5f + shift, v1_up);
  const int c = mesh.add_quad(0.5f + shift / 2.0f, v0, 0.7f, v1);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_TRUE(has(result, b, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, c, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, a, UV_INSPECT_OVERLAP)); /* A and B overlap almost entirely. */
}

TEST(uv_inspect, a_mirrored_copy_of_a_huge_ngon_is_a_stack)
{
  /* 50,000 corners: walking the copy's ring backwards must not overflow its index arithmetic. */
  const int n = 50000;
  TestMesh mesh;
  Array<int> verts(n);
  Array<float2> uvs(n);
  for (const int copy : {0, 1}) {
    for (int k = 0; k < n; k++) {
      const int corner = copy == 0 ? k : n - 1 - k;
      const double angle = 2.0 * M_PI * corner / n;
      verts[k] = mesh.verts + corner;
      uvs[k] = float2(float(0.5 + 0.4 * std::cos(angle)), float(0.5 + 0.4 * std::sin(angle)));
    }
    mesh.add_face(verts, uvs);
    mesh.verts += n;
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_EQ(result.counts.flipped_faces, 1);
}

TEST(uv_inspect, a_ring_that_retraces_itself_overlaps_itself)
{
  /* Eight corners walking the same square twice: no edge crosses another, yet every point is covered twice. */
  TestMesh mesh;
  const float2 square[4] = {float2(0.2f, 0.2f), float2(0.6f, 0.2f), float2(0.6f, 0.6f), float2(0.2f, 0.6f)};
  int verts[8];
  float2 uvs[8];
  for (int k = 0; k < 8; k++) {
    verts[k] = k;
    uvs[k] = square[k % 4];
  }
  mesh.verts = 8;
  const int face = mesh.add_face(Span<int>(verts, 8), Span<float2>(uvs, 8));
  const UVInspectResult result = inspect(mesh);
  EXPECT_TRUE(has(result, face, UV_INSPECT_OVERLAP));

  /* A ring whose corner touches its own edge (two lobes meeting at a point) covers nothing twice. */
  TestMesh keyhole;
  keyhole.verts = 5;
  const int touching = keyhole.add_face(
      {0, 1, 2, 3, 4},
      {float2(0.1f, 0.1f), float2(0.5f, 0.1f), float2(0.5f, 0.5f), float2(0.3f, 0.1f), float2(0.1f, 0.5f)});
  const UVInspectResult open = inspect(keyhole);
  EXPECT_FALSE(has(open, touching, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, ngon_triangles_keep_the_face_winding)
{
  /* The concave pentagon out of bounds (so its triangles are drawn), counter-clockwise and clockwise: every
   * triangle winds as its face does. */
  const float2 ring[5] = {
      float2(0.125f, 0.875f), float2(1.0f, 0.0f), float2(1.0f, 1.0f), float2(0.0f, 1.0f), float2(0.0f, 0.0f)};
  for (const bool reverse : {false, true}) {
    TestMesh mesh;
    int verts[5];
    float2 uvs[5];
    for (int k = 0; k < 5; k++) {
      const int corner = reverse ? 4 - k : k;
      verts[k] = corner;
      uvs[k] = float2(1.1f, 0.1f) + ring[corner] * 0.8f;
    }
    mesh.verts = 5;
    mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
    const UVInspectMesh view = mesh.view();
    UVInspectParams params;
    params.want_triangles = true;
    const UVInspectResult result = uv_inspect(Span<UVInspectMesh>(&view, 1), params);
    ASSERT_EQ(result.triangles.size(), 3) << reverse;
    for (const UVInspectTriangle &tri : result.triangles) {
      const float2 e1 = tri.co[1] - tri.co[0], e2 = tri.co[2] - tri.co[0];
      const float area2 = e1.x * e2.y - e1.y * e2.x;
      EXPECT_TRUE(reverse ? area2 < 0.0f : area2 > 0.0f) << reverse;
    }
    EXPECT_EQ(result.counts.overlap_faces, 0) << reverse;
  }
}

TEST(uv_inspect, exact_copies_stack_whatever_order_their_faces_come_in)
{
  /* Three strips narrower than half the tolerance (each also matches its neighbour within it), copied with the
   * faces in another order: the exact pairing is found. */
  constexpr float w = 3e-7f;
  auto add_strips = [](TestMesh &mesh, const std::array<int, 3> order) {
    const int v = mesh.verts;
    mesh.verts += 8;
    for (const int k : order) {
      mesh.add_face({v + 2 * k, v + 2 * k + 2, v + 2 * k + 3, v + 2 * k + 1},
                    {float2(0.5f + w * k, 0.2f),
                     float2(0.5f + w * (k + 1), 0.2f),
                     float2(0.5f + w * (k + 1), 0.6f),
                     float2(0.5f + w * k, 0.6f)});
    }
  };
  TestMesh mesh;
  add_strips(mesh, {0, 1, 2});
  add_strips(mesh, {1, 2, 0});
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, a_slit_only_the_copy_has_keeps_its_padding)
{
  /* Two 2 x 2 islands with equal faces; in one, the edge from the centre to the middle of the right side is split
   * (its outer vertex doubled), so that copy has two boundary edges along the slit. A small quad sits inside the
   * islands near the slit, closer than the gap to it but not to any outer edge: both it and the slit are too close,
   * whichever island stands for the stack. */
  const float gap = 0.05f;
  auto uv = [](const int i, const int j) { return float2(0.1f + 0.2f * i, 0.1f + 0.2f * j); };
  for (const bool slit_first : {false, true}) {
    TestMesh mesh;
    int slit_face = -1;
    auto add_island = [&](const bool slit) {
      const int v = mesh.verts;
      mesh.verts += 10;
      auto vid = [&](const int i, const int j) { return v + j * 3 + i; };
      const int doubled = v + 9; /* The second (2, 1) of the slit copy. */
      mesh.add_face({vid(0, 0), vid(1, 0), vid(1, 1), vid(0, 1)}, {uv(0, 0), uv(1, 0), uv(1, 1), uv(0, 1)});
      mesh.add_face({vid(1, 0), vid(2, 0), vid(2, 1), vid(1, 1)}, {uv(1, 0), uv(2, 0), uv(2, 1), uv(1, 1)});
      const int top_right = mesh.add_face({vid(1, 1), slit ? doubled : vid(2, 1), vid(2, 2), vid(1, 2)},
                                          {uv(1, 1), uv(2, 1), uv(2, 2), uv(1, 2)});
      mesh.add_face({vid(0, 1), vid(1, 1), vid(1, 2), vid(0, 2)}, {uv(0, 1), uv(1, 1), uv(1, 2), uv(0, 2)});
      if (slit) {
        slit_face = top_right;
      }
    };
    add_island(slit_first);
    add_island(!slit_first);
    const int inside = mesh.add_quad(0.36f, 0.32f, 0.40f, 0.36f);
    const UVInspectResult result = inspect(mesh, gap);
    EXPECT_EQ(result.counts.stacked_islands, 2) << slit_first;
    EXPECT_TRUE(has(result, inside, UV_INSPECT_PADDING)) << slit_first;
    EXPECT_TRUE(has(result, slit_face, UV_INSPECT_PADDING)) << slit_first;
  }
}

TEST(uv_inspect, exact_copies_join_a_near_copy_together)
{
  /* Three strips narrower than half the tolerance plus a wide face, in exact copies X (faces 0, 1, 2, 3) and Y (1,
   * 2, 3, 0), and N, a copy of X moved down by less than half the tolerance, which sorts first. All three are one
   * stack. */
  constexpr float w = 3e-7f;
  auto add_island = [](TestMesh &mesh, const std::array<int, 4> order, const float dv) {
    const int v = mesh.verts;
    mesh.verts += 10;
    for (const int k : order) {
      if (k < 3) {
        mesh.add_face({v + 2 * k, v + 2 * k + 2, v + 2 * k + 3, v + 2 * k + 1},
                      {float2(0.5f + w * k, 0.2f + dv),
                       float2(0.5f + w * (k + 1), 0.2f + dv),
                       float2(0.5f + w * (k + 1), 0.6f + dv),
                       float2(0.5f + w * k, 0.6f + dv)});
      }
      else {
        mesh.add_face({v + 6, v + 8, v + 9, v + 7},
                      {float2(0.5f + w * 3, 0.2f + dv),
                       float2(0.8f, 0.2f + dv),
                       float2(0.8f, 0.6f + dv),
                       float2(0.5f + w * 3, 0.6f + dv)});
      }
    }
  };
  TestMesh mesh;
  add_island(mesh, {0, 1, 2, 3}, -4e-7f);
  add_island(mesh, {0, 1, 2, 3}, 0.0f);
  add_island(mesh, {1, 2, 3, 0}, 0.0f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 3);
  EXPECT_EQ(result.counts.stacked_islands, 3);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, a_long_zigzag_ring_is_checked_quickly)
{
  /* 70,000 edges zigzagging across one U interval while V rises, closed outside the zigzag: a simple ring whose
   * edges all share their U range. */
  const int zigzag = 70000;
  TestMesh mesh;
  Vector<int> verts;
  Vector<float2> uvs;
  for (int k = 0; k <= zigzag; k++) {
    uvs.append(float2(k % 2 ? 0.8f : 0.2f, 0.1f + 0.8f * float(k) / float(zigzag)));
  }
  uvs.append(float2(0.9f, 0.95f));
  uvs.append(float2(0.9f, 0.05f));
  for (const int k : uvs.index_range()) {
    verts.append(k);
  }
  mesh.verts = int(uvs.size());
  const int face = mesh.add_face(verts, uvs);
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_FALSE(has(result, face, UV_INSPECT_OVERLAP));
  EXPECT_LT(ms, 20000.0);
  printf("uv_inspect zigzag ring of %d corners: %.1f ms\n", int(uvs.size()), ms);
}

TEST(uv_inspect, a_fold_thinner_than_the_tolerance_is_no_overlap)
{
  /* Bow-ties 2^-22 and 0.1 wide: both fold, only the wide one covers itself more than the tolerance. */
  const float thin = 1.0f / 4194304.0f;
  TestMesh mesh;
  mesh.verts = 8;
  const int narrow = mesh.add_face(
      {0, 1, 2, 3}, {float2(0.2f, 0.2f), float2(0.2f + thin, 0.45f), float2(0.2f + thin, 0.2f), float2(0.2f, 0.45f)});
  const int wide = mesh.add_face(
      {4, 5, 6, 7}, {float2(0.5f, 0.2f), float2(0.6f, 0.45f), float2(0.6f, 0.2f), float2(0.5f, 0.45f)});
  const UVInspectResult result = inspect(mesh);
  EXPECT_FALSE(has(result, narrow, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, wide, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, a_near_copy_is_judged_on_its_own_geometry)
{
  /* B is A moved right by 0.45 of the tolerance: one stack (within half of it). C starts 0.9 of the tolerance
   * inside A's end: A meets it by less than the tolerance, B by more than it and the coordinates' rounding. */
  const float tol = 1e-6f;
  TestMesh mesh;
  const int a = mesh.add_quad(0.3f, 0.2f, 0.5f, 0.4f);
  const int b = mesh.add_quad(0.3f + 0.45f * tol, 0.2f, 0.5f + 0.45f * tol, 0.4f);
  const int c = mesh.add_quad(0.5f - 0.9f * tol, 0.2f, 0.7f, 0.4f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_FALSE(has(result, a, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, b, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, c, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, padding_dedup_keeps_an_edge_of_each_tile)
{
  /* Two near copies with the same left edge at U 0.75: one fits tile 1001 within the slack, the other reaches past it
   * (in no tile). A third island in 1001 beside the shared edge is too close to the valid one, in either order. */
  const float gap = 0.05f;
  for (const bool outside_first : {false, true}) {
    TestMesh mesh;
    int valid;
    if (outside_first) {
      mesh.add_quad(0.75f, 0.1f, 1.0000103f, 0.5f);
      valid = mesh.add_quad(0.75f, 0.1f, 1.0000098f, 0.5f);
    }
    else {
      valid = mesh.add_quad(0.75f, 0.1f, 1.0000098f, 0.5f);
      mesh.add_quad(0.75f, 0.1f, 1.0000103f, 0.5f);
    }
    /* Beside the middle of the shared edge only: farther than the gap from the quads' other edges. */
    const int third = mesh.add_quad(0.6f, 0.28f, 0.74f, 0.32f);
    const UVInspectResult result = inspect(mesh, gap);
    EXPECT_EQ(result.counts.stacked_islands, 2) << outside_first;
    EXPECT_TRUE(has(result, valid, UV_INSPECT_PADDING)) << outside_first;
    EXPECT_TRUE(has(result, third, UV_INSPECT_PADDING)) << outside_first;
  }
}

TEST(uv_inspect, exact_copies_of_a_ring_with_almost_no_area_are_one_class)
{
  /* A crossing ring whose area rounds differently with the start corner: its copies (another start, the other way
   * round) are still found exactly, whatever their area-weighted centroids say. */
  const float e = 1.0f / float(1ull << 60);
  const float2 ring[5] = {float2(0.0f, 0.0f), float2(1.0f, 1.0f), float2(1.0f, 0.0f), float2(0.0f, 1.0f), float2(e, e)};
  TestMesh mesh;
  for (const int variant : {0, 1, 2}) {
    int verts[5];
    float2 uvs[5];
    for (int k = 0; k < 5; k++) {
      const int corner = variant == 0 ? k : (variant == 1 ? (k + 1) % 5 : (5 - k) % 5);
      verts[k] = mesh.verts + corner;
      uvs[k] = ring[corner];
    }
    mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
    mesh.verts += 5;
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 3);
  EXPECT_EQ(result.counts.stacked_islands, 3);
}

TEST(uv_inspect, near_matching_of_faces_stacked_on_one_spot_stays_bounded)
{
  /* Two strips of 5,000 connected quads, each folded at every join so all faces lie on one rectangle; the second
   * moved by a quarter of the tolerance. Every face of one matches every face of the other: the matching gives up within its
   * budget (they are reported as overlapping) instead of listing 25 million candidates. */
  const int quads = 5000;
  TestMesh mesh;
  for (const float shift : {0.0f, 2.5e-7f}) {
    const int v = mesh.verts;
    mesh.verts += 2 * (quads + 1);
    for (int k = 0; k < quads; k++) {
      const float x0 = 0.3f + shift + (k % 2 ? 0.2f : 0.0f), x1 = 0.3f + shift + (k % 2 ? 0.0f : 0.2f);
      mesh.add_face({v + 2 * k, v + 2 * k + 2, v + 2 * k + 3, v + 2 * k + 1},
                    {float2(x0, 0.3f), float2(x1, 0.3f), float2(x1, 0.5f), float2(x0, 0.5f)});
    }
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_EQ(result.counts.overlap_faces, 2 * quads);
  printf("uv_inspect two folded strips of %d quads: %.1f ms\n", quads, ms);
}

TEST(uv_inspect, exact_copies_are_found_among_many_islands_with_their_box)
{
  /* Twenty distinct one-face triangles share the box of a nearly zero-area ring's two copies (another start); in
   * every arrangement, the copies are one class and nothing else stacks. */
  const float e = 1.0f / float(1ull << 60);
  const float2 ring[5] = {float2(0.0f, 0.0f), float2(1.0f, 1.0f), float2(1.0f, 0.0f), float2(0.0f, 1.0f), float2(e, e)};
  for (const bool copies_first : {false, true}) {
    for (const int start : {1, 3}) {
      TestMesh mesh;
      auto add_triangles = [&]() {
        for (int k = 1; k <= 20; k++) {
          mesh.verts += 3;
          mesh.add_face({mesh.verts - 3, mesh.verts - 2, mesh.verts - 1},
                        {float2(0.0f, 0.0f), float2(1.0f, 0.0f), float2(float(k) / 64.0f, 1.0f)});
        }
      };
      auto add_copies = [&]() {
        for (const int shift : {0, start}) {
          int verts[5];
          float2 uvs[5];
          for (int k = 0; k < 5; k++) {
            verts[k] = mesh.verts + (k + shift) % 5;
            uvs[k] = ring[(k + shift) % 5];
          }
          mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
          mesh.verts += 5;
        }
      };
      if (copies_first) {
        add_copies();
        add_triangles();
      }
      else {
        add_triangles();
        add_copies();
      }
      const UVInspectResult result = inspect(mesh);
      EXPECT_EQ(result.counts.islands, 22) << copies_first << start;
      EXPECT_EQ(result.counts.stacked_islands, 2) << copies_first << start;
    }
  }
}

TEST(uv_inspect, a_near_copy_of_faces_sharing_one_centroid_matches_quickly)
{
  /* A strip whose cross-sections are C +- (0.25, i 2^-18): every face has the corner centroid C, yet each differs
   * from the others by more than the tolerance. A copy moved 2^-22 along U matches face for face, found through each
   * face's box, not by trying every face against every other. */
  const int faces = 20000;
  const float step = 1.0f / 262144.0f;
  TestMesh mesh;
  for (const float shift : {0.0f, 1.0f / 4194304.0f}) {
    const int v = mesh.verts;
    mesh.verts += 2 * (faces + 1);
    auto at = [&](const int i, const float side) {
      return float2(0.5f + shift + side * 0.25f, 0.5f + side * step * float(i));
    };
    for (int i = 0; i < faces; i++) {
      mesh.add_face({v + 2 * i, v + 2 * i + 1, v + 2 * i + 3, v + 2 * i + 2},
                    {at(i, -1.0f), at(i, 1.0f), at(i + 1, 1.0f), at(i + 1, -1.0f)});
    }
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, 2);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_LT(ms, 2500.0);
  printf("uv_inspect near copy of %d faces sharing one centroid: %.1f ms\n", faces, ms);
}

TEST(uv_inspect, a_large_exact_stack_touching_another_island_has_no_overlap)
{
  /* 3,000 exact copies of a quad and one quad touching their shared right edge: no overlap, found without every copy
   * visiting every other copy's triangles. */
  TestMesh mesh;
  for (int k = 0; k < 3000; k++) {
    mesh.add_quad(0.2f, 0.2f, 0.4f, 0.4f);
  }
  const int outside = mesh.add_quad(0.4f, 0.25f, 0.6f, 0.35f);
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.stacked_islands, 3000);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_FALSE(has(result, outside, UV_INSPECT_OVERLAP));
  EXPECT_LT(ms, 5000.0);
  printf("uv_inspect 3000 exact copies touching an island: %.1f ms\n", ms);
}

TEST(uv_inspect, walks_over_the_same_edges_are_different_rings)
{
  /* Four excursions (0,0) -> P -> (0,0) before a nearly zero-area ring: the 24 orders of the excursions walk the same
   * edges, yet are 24 different rings. Each order has two copies (starting at (0,0) and at (1,1)): 24 stacks of 2. */
  const float e = 1.0f / float(1ull << 60);
  const float2 tail[5] = {float2(0.0f, 0.0f), float2(1.0f, 1.0f), float2(1.0f, 0.0f), float2(0.0f, 1.0f), float2(e, e)};
  std::array<int, 4> order = {1, 2, 3, 4};
  TestMesh mesh;
  do {
    Vector<float2> ring;
    for (const int k : order) {
      ring.append(float2(0.0f, 0.0f));
      ring.append(float2(float(k) / 8.0f, float(k) / 8.0f));
    }
    for (const float2 &uv : tail) {
      ring.append(uv);
    }
    const int n = int(ring.size());
    const int at_one = int(std::find(ring.begin(), ring.end(), float2(1.0f, 1.0f)) - ring.begin());
    for (const int start : {0, at_one}) {
      Vector<int> verts;
      Vector<float2> uvs;
      for (int k = 0; k < n; k++) {
        verts.append(mesh.verts + k);
        uvs.append(ring[(start + k) % n]);
      }
      mesh.verts += n;
      mesh.add_face(verts, uvs);
    }
  } while (std::next_permutation(order.begin(), order.end()));
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 48);
  EXPECT_EQ(result.counts.stacked_islands, 48);
}

TEST(uv_inspect, signed_zeros_do_not_split_exact_copies)
{
  /* The nearly zero-area ring with one corner at (-0.0, 1): two starts meet -0.0 and +0.0 in either order. */
  const float e = 1.0f / float(1ull << 60);
  const float2 ring[5] = {float2(0.0f, 0.0f), float2(1.0f, 1.0f), float2(1.0f, 0.0f), float2(-0.0f, 1.0f), float2(e, e)};
  TestMesh mesh;
  for (const int start : {0, 1}) {
    int verts[5];
    float2 uvs[5];
    for (int k = 0; k < 5; k++) {
      verts[k] = mesh.verts + k;
      uvs[k] = ring[(start + k) % 5];
    }
    mesh.verts += 5;
    mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
}

TEST(uv_inspect, one_long_ring_comparison_stays_within_its_budget)
{
  /* Two 20,000-corner rings, one all at (0,0), the other with its last corner 1.5e-6 along U: nominated as near
   * copies, and comparing them start by start would take 400 million corner checks. */
  const int n = 20000;
  TestMesh mesh;
  for (const bool displaced : {false, true}) {
    Vector<int> verts;
    Vector<float2> uvs;
    for (int k = 0; k < n; k++) {
      verts.append(mesh.verts + k);
      uvs.append(float2(displaced && k == n - 1 ? 0.5f + 1.5e-6f : 0.5f, 0.5f));
    }
    mesh.verts += n;
    mesh.add_face(verts, uvs);
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.stacked_islands, 0);
  /* The pair's budget (64 steps per corner of both rings plus 65536) ends the comparison, plus indexing both rings
   * (a step per corner) and the candidate visit: the work, not the host's speed, is what is bounded. */
  const uint64_t corners = 2 * uint64_t(n);
  EXPECT_LE(result.stack_work_steps, 64 * corners + 65536 + corners + 4096);
  printf("uv_inspect two 20000-corner rings, one corner apart: %.1f ms, %llu stack steps\n",
         ms,
         (unsigned long long)result.stack_work_steps);
}

TEST(uv_inspect, exact_copies_split_alike_whatever_their_start)
{
  /* Two exact copies of a square starting one corner apart, and two small triangles straddling the square's U = V
   * diagonal by about the tolerance: the copies are triangulated alike, so the triangles' verdicts do not depend on
   * which copy stands for the stack. A larger triangle inside the square overlaps whatever the order. */
  const float h = 3.0f / 4194304.0f;
  auto straddling = [&](TestMesh &mesh, const float2 c, const float scale) {
    mesh.verts += 3;
    return mesh.add_face({mesh.verts - 3, mesh.verts - 2, mesh.verts - 1},
                         {c + float2(-h, h) * scale, c + float2(h, -h) * scale, c + float2(3.0f * h, h) * scale});
  };
  const float2 square[4] = {float2(0.0f, 0.0f), float2(1.0f, 0.0f), float2(1.0f, 1.0f), float2(0.0f, 1.0f)};
  std::array<bool, 3> first_flags{};
  for (const int order : {0, 1}) {
    TestMesh mesh;
    for (const int k : {order, 1 - order}) {
      int verts[4];
      float2 uvs[4];
      for (int c = 0; c < 4; c++) {
        verts[c] = mesh.verts + c;
        uvs[c] = square[(c + k) % 4];
      }
      mesh.verts += 4;
      mesh.add_face(Span<int>(verts, 4), Span<float2>(uvs, 4));
    }
    const int t1 = straddling(mesh, float2(0.25f, 0.25f), 1.0f);
    const int t2 = straddling(mesh, float2(0.375f, 0.375f), 1.0f);
    const int big = straddling(mesh, float2(0.6f, 0.3f), 64.0f);
    const UVInspectResult result = inspect(mesh);
    EXPECT_EQ(result.counts.stacked_islands, 2) << order;
    EXPECT_TRUE(has(result, big, UV_INSPECT_OVERLAP)) << order;
    const std::array<bool, 3> flags = {
        has(result, t1, UV_INSPECT_OVERLAP), has(result, t2, UV_INSPECT_OVERLAP), has(result, 0, UV_INSPECT_OVERLAP)};
    if (order == 0) {
      first_flags = flags;
    }
    else {
      EXPECT_EQ(flags, first_flags);
    }
  }
}

TEST(uv_inspect, a_large_exact_stack_of_unclean_islands_has_no_overlap)
{
  /* 2,000 exact copies of two touching quads whose shared edge both walk the same way (so the island is not
   * provably clean, and one quad is flipped): no overlap, and no copy probes every other copy. */
  TestMesh mesh;
  for (int k = 0; k < 2000; k++) {
    const int v = mesh.verts;
    mesh.verts += 6;
    mesh.add_face({v, v + 1, v + 2, v + 3},
                  {float2(0.2f, 0.2f), float2(0.4f, 0.2f), float2(0.4f, 0.4f), float2(0.2f, 0.4f)});
    mesh.add_face({v + 1, v + 2, v + 5, v + 4},
                  {float2(0.4f, 0.2f), float2(0.4f, 0.4f), float2(0.6f, 0.4f), float2(0.6f, 0.2f)});
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, 2000);
  EXPECT_EQ(result.counts.stacked_islands, 2000);
  EXPECT_EQ(result.counts.flipped_faces, 2000);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_LT(ms, 3000.0);
  printf("uv_inspect 2000 exact copies of an unclean island: %.1f ms\n", ms);
}

TEST(uv_inspect, stack_detection_fails_safe)
{
  /* Stacks are only ever the safe side of uncertainty: a copy moved just past half the tolerance (or half the
   * rounding of its own coordinates, far out on V) is not a stack, and its overlap with the original is reported;
   * inside, it is a stack. A copy joins a stack within half the tolerance of its representative, so any two islands
   * of a stack lie within the whole of each other. Islands of several faces, so whole-island matching is exercised,
   * along each axis. */
  auto add_island = [](TestMesh &mesh, const float2 offset) {
    const int v = mesh.verts;
    mesh.add_grid(3, 0.3f + offset.x, 0.3f + offset.y, 0.3f);
    return v;
  };
  const float tol = 1e-6f; /* The layout's extent is below 1 here, so the tolerance is its floor of 1e-6. */
  struct Case {
    float2 base;
    float2 shift;
    bool stacked;
  };
  const float v_far = 9.0f; /* Tile 1091 (out of bounds here): coordinate rounding near 9 is about 2e-6 along V. */
  const float rounding_v = 2.0f * FLT_EPSILON * (v_far + 0.7f);
  const Case cases[] = {
      {float2(0.0f), float2(0.75f * tol, 0.0f), false},
      {float2(0.0f), float2(0.0f, 0.75f * tol), false},
      {float2(0.0f), float2(0.25f * tol, 0.0f), true},
      {float2(0.0f), float2(0.0f, 0.25f * tol), true},
      {float2(0.0f, v_far), float2(0.75f * tol, 0.0f), false},
      {float2(0.0f, v_far), float2(0.0f, 0.75f * rounding_v), false},
  };
  for (const Case &c : cases) {
    TestMesh mesh;
    add_island(mesh, c.base);
    add_island(mesh, c.base + c.shift);
    const UVInspectResult result = inspect(mesh);
    SCOPED_TRACE(testing::Message() << "base " << c.base.y << " shift " << c.shift.x << ", " << c.shift.y);
    EXPECT_EQ(result.counts.islands, 2);
    if (c.stacked) {
      EXPECT_EQ(result.counts.stacked_islands, 2);
      EXPECT_EQ(result.counts.overlap_faces, 0);
    }
    else {
      EXPECT_EQ(result.counts.stacked_islands, 0);
      EXPECT_EQ(result.counts.overlap_islands, 2);
      EXPECT_EQ(result.counts.overlap_faces, 18);
    }
  }
}

TEST(uv_inspect, any_two_islands_of_a_stack_lie_within_the_tolerance)
{
  /* A stack leaves its members' overlaps unreported, so every pair of members, not only each member and the
   * representative, must coincide within the tolerance (r9 review). Copies on either side of an island, each
   * within the tolerance of it but twice that from each other, in every order: both copies are reported. */
  const float h = 1.0f / 4194304.0f;
  const float2 shifts[3] = {float2(0.0f), float2(-3.0f * h, h), float2(3.0f * h, h)};
  int order[3] = {0, 1, 2};
  do {
    TestMesh mesh;
    int face_of[3];
    for (const int k : order) {
      face_of[k] = mesh.add_quad(
          0.25f + shifts[k].x, 0.25f + shifts[k].y, 0.75f + shifts[k].x, 0.75f + shifts[k].y);
    }
    const UVInspectResult result = inspect(mesh);
    SCOPED_TRACE(testing::Message() << "order " << order[0] << order[1] << order[2]);
    EXPECT_TRUE(has(result, face_of[1], UV_INSPECT_OVERLAP));
    EXPECT_TRUE(has(result, face_of[2], UV_INSPECT_OVERLAP));
  } while (std::next_permutation(order, order + 3));

  /* Held out: random copies within 0.6 of the tolerance of a square along each axis. Of every pair of copies (all of
   * them overlap each other almost entirely), one left unreported is stacked with the other, so they must lie
   * within the tolerance of each other. */
  const float tol = 1e-6f;
  uint32_t seed = 12345;
  auto random = [&]() {
    seed = seed * 1664525u + 1013904223u;
    return float(seed >> 8) / float(1 << 24);
  };
  for (int trial = 0; trial < 60; trial++) {
    TestMesh mesh;
    const int copies = 2 + trial % 6;
    Vector<float2> offsets;
    for (int k = 0; k < copies; k++) {
      offsets.append(float2((random() * 2.0f - 1.0f) * 0.6f * tol, (random() * 2.0f - 1.0f) * 0.6f * tol));
      mesh.add_quad(0.25f + offsets[k].x, 0.25f + offsets[k].y, 0.75f + offsets[k].x, 0.75f + offsets[k].y);
    }
    const UVInspectResult result = inspect(mesh);
    for (int i = 0; i < copies; i++) {
      if (has(result, i, UV_INSPECT_OVERLAP)) {
        continue;
      }
      for (int j = 0; j < copies; j++) {
        float spread = 0.0f;
        for (int c = 0; c < 4; c++) {
          const float2 d = mesh.uvs[4 * i + c] - mesh.uvs[4 * j + c];
          spread = std::max({spread, std::abs(d.x), std::abs(d.y)});
        }
        EXPECT_LE(spread, tol * 1.0001f) << "trial " << trial << " copies " << i << ", " << j;
      }
    }
  }
}

TEST(uv_inspect, a_disjoint_stack_of_near_copies_is_not_probed_once_every_island_is_active)
{
  /* 128 grids of 16 x 16 quads, equal but for one exterior corner moved by a different amount within half the
   * tolerance (128 exact classes, one stack), and 65 nested squares elsewhere, which make every island active.
   * Overlaps within a stack are never reported and a clean grid cannot overlap itself, so the grids' triangles are
   * not probed: the overlap stage's work stays near the squares' (r9 review: listing the grid's own copies as its
   * partners probed every grid triangle against every copy). */
  const int grids = 128, n = 16;
  TestMesh mesh;
  for (int g = 0; g < grids; g++) {
    const int first_corner = int(mesh.uvs.size());
    mesh.add_grid(n, 0.02f, 0.02f, 0.4f);
    mesh.uvs[first_corner].x += float(g) * 3.5e-9f;
  }
  const int first_square = mesh.faces_num();
  for (int k = 0; k < 65; k++) {
    const float r = 0.01f + 0.002f * float(k);
    mesh.add_quad(0.75f - r, 0.75f - r, 0.75f + r, 0.75f + r);
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, grids);
  for (int f = 0; f < first_square; f++) {
    ASSERT_FALSE(has(result, f, UV_INSPECT_OVERLAP)) << f;
  }
  EXPECT_EQ(result.counts.overlap_faces, 65);
  /* The copies' boundaries meeting each other cost about 5 million visits (8,192 boundary edges, each meeting 128
   * coincident and 256 adjacent ones); the grids' 65,536 triangles probed against 128 coincident copies would add
   * over 8 million more. */
  EXPECT_LT(result.overlap_work_visits, uint64_t(8000000));
  printf("uv_inspect disjoint near stack, all islands active: %llu overlap visits\n",
         (unsigned long long)result.overlap_work_visits);
}

TEST(uv_inspect, activation_with_many_rejected_candidates_stays_within_its_budget)
{
  /* 4,000 thin diagonal strips, disjoint, whose long edges' boxes all meet: every boundary probe meets thousands of
   * candidates and rejects them all. Each tree query, rejected candidates and nodes included, counts against the
   * stage's budgets, so the work is linear in the layout (r9 review). Stopping early only reports more: no strip
   * that is reported clean overlaps another. */
  const int strips = 4000;
  const float step = 1e-4f, width = 5e-5f, length = 0.5f;
  TestMesh mesh;
  for (int i = 0; i < strips; i++) {
    const float x0 = 0.1f + step * float(i);
    const int v = mesh.verts;
    mesh.verts += 4;
    mesh.add_face({v, v + 1, v + 2, v + 3},
                  {float2(x0, 0.1f),
                   float2(x0 + width, 0.1f),
                   float2(x0 + width + length, 0.1f + length),
                   float2(x0 + length, 0.1f + length)});
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, strips);
  /* Per query a floor of 1,024 visits plus 1,024 of the step's allowance, and 2^24 per step, over at most six steps
   * and one query per segment (4 per strip), loop (1), island (three steps: 3) and triangle (two passes: 2 x 2 =
   * 4 per strip, the `needed` pass and the probes), less one island step without a tree query: 11 per strip. */
  const uint64_t queries = 11 * uint64_t(strips);
  EXPECT_LE(result.overlap_work_visits, 2048 * queries + 6 * (uint64_t(1) << 24));
  EXPECT_LT(ms, 20000.0);
  printf("uv_inspect %d diagonal strips: %.1f ms, %llu overlap visits, %d reported\n",
         strips,
         ms,
         (unsigned long long)result.overlap_work_visits,
         result.counts.overlap_faces);
}

TEST(uv_inspect, nominated_islands_rejected_at_their_first_face_cost_that_face)
{
  /* 400 grids of 24 x 24 quads with the same face count, box, area and centroid, each with its first interior
   * vertex moved by a different amount: every pair is nominated and rejected at its first face. A comparison sets
   * up storage only as it finds candidates (r9 review: storage for every face, set up before the first charged
   * step, made each rejected pair cost the whole island), and the stage stays within its budget. */
  const int grids = 400, n = 24;
  TestMesh mesh;
  for (int g = 0; g < grids; g++) {
    const int first_face = mesh.faces_num();
    mesh.add_grid(n, 0.1f, 0.1f, 0.6f);
    /* Vertex (1, 1): corner 2 of face (0, 0), 3 of (1, 0), 1 of (0, 1), 0 of (1, 1). */
    const float2 move(1e-5f * float(g), 0.0f); /* Ten times the tolerance apart. */
    const int faces_corners[4][2] = {{0, 2}, {1, 3}, {n, 1}, {n + 1, 0}};
    for (const auto &fc : faces_corners) {
      mesh.uvs[mesh.face_offsets[first_face + fc[0]] + fc[1]] += move;
    }
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, grids);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  const uint64_t faces = uint64_t(grids) * n * n;
  EXPECT_LE(result.stack_work_steps, 256 * faces + (uint64_t(1) << 22) + 64 * faces + 4096);
  printf("uv_inspect %d nominated grids rejected at their first face: %.1f ms, %llu stack steps\n",
         grids,
         ms,
         (unsigned long long)result.stack_work_steps);
}

TEST(uv_inspect, a_dense_island_alone_in_its_tile_has_no_padding)
{
  /* A 4,096-quad annulus inside a 0.11 box, with a gap (0.125, 256 px at 4 mips) larger than the island: every edge
   * lies within the gap of every other, but they are one island's, so nothing is too close and no search may run
   * out on them (r10 review: own edges spent the padding budget and reported faces). A small island within the gap
   * is too close, and only it and the annulus faces near it are reported. */
  const int n = 4096;
  const float gap = uv_inspect_gap(256, 4);
  ASSERT_FLOAT_EQ(gap, 0.125f);
  auto add_annulus = [&](TestMesh &mesh) {
    const int v = mesh.verts;
    mesh.verts += 2 * n;
    auto at = [&](const int i, const float r) {
      const float angle = 2.0f * float(M_PI) * float(i % n) / float(n);
      return float2(0.5f + r * std::cos(angle), 0.5f + r * std::sin(angle));
    };
    for (int i = 0; i < n; i++) {
      const int j = (i + 1) % n;
      mesh.add_face({v + 2 * i, v + 2 * i + 1, v + 2 * j + 1, v + 2 * j},
                    {at(i, 0.04f), at(i, 0.055f), at(j, 0.055f), at(j, 0.04f)});
    }
  };
  TestMesh alone;
  add_annulus(alone);
  const UVInspectResult result = inspect(alone, gap);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.padding_faces, 0);
  EXPECT_EQ(result.counts.overlap_faces, 0);

  TestMesh with_neighbour;
  add_annulus(with_neighbour);
  const int near = with_neighbour.add_quad(0.6f, 0.45f, 0.62f, 0.47f);
  const UVInspectResult close = inspect(with_neighbour, gap);
  EXPECT_EQ(close.counts.islands, 2);
  EXPECT_TRUE(has(close, near, UV_INSPECT_PADDING));
  EXPECT_GT(close.counts.padding_faces, 1);
  EXPECT_LT(close.counts.padding_faces, n + 1); /* Not every face of the annulus: only those within the gap. */

  /* Alone in tile 1001 next to a crowded tile 1002 (8,192 small islands within the gap of each other), at a gap of
   * 0.25 that reaches across the border: the other tile's edges are not candidates (r11 review: they spent the
   * annulus probes' budget), so the annulus stays clear while the crowded islands are too close to each other. */
  const float wide_gap = uv_inspect_gap(4096, 9);
  ASSERT_FLOAT_EQ(wide_gap, 0.25f);
  TestMesh tiled;
  add_annulus(tiled);
  for (float2 &uv : tiled.uvs) {
    uv.x += 0.44f; /* Centre (0.94, 0.5): x within [0.885, 0.995]. */
  }
  const int crowd = 8192, side = 91;
  for (int k = 0; k < crowd; k++) {
    const float x = 1.01f + 0.12f * float(k % side) / float(side);
    const float y = 0.44f + 0.12f * float(k / side) / float(side);
    tiled.add_quad(x, y, x + 0.0006f, y + 0.0006f);
  }
  const std::array<int, 2> tiles = {1001, 1002};
  const UVInspectResult crowded = inspect(tiled, wide_gap, tiles);
  EXPECT_EQ(crowded.counts.islands, 1 + crowd);
  EXPECT_EQ(crowded.counts.bounds_faces, 0);
  for (int f = 0; f < n; f++) {
    ASSERT_FALSE(has(crowded, f, UV_INSPECT_PADDING)) << f;
  }
  EXPECT_EQ(crowded.counts.padding_faces, crowd);
}

TEST(uv_inspect, a_crowded_tile_never_cuts_short_the_padding_search_of_another)
{
  /* 2,048 long diagonal strips in tile 1001 at a gap of 2^-12 (8,192 px, no mips): farther apart than the gap, but
   * every long edge's box meets every strip's, so their searches need far more visits than the step's shared
   * allowance. Two well separated quads in tile 1002 must still be searched in full: every search has a floor of its
   * own (r12 review: the strips drained a shared allowance and the quads were reported too close). */
  const float gap = uv_inspect_gap(8192, 0);
  ASSERT_FLOAT_EQ(gap, 1.0f / 4096.0f);
  const int strips = 2048;
  TestMesh mesh;
  for (int i = 0; i < strips; i++) {
    const float2 p0(0.5f - float(i) / 4096.0f, float(i) / 4096.0f);
    const float2 run(0.5f, 0.5f), width(0.0f, 1.0f / 8192.0f);
    const int v = mesh.verts;
    mesh.verts += 4;
    mesh.add_face({v, v + 1, v + 2, v + 3}, {p0, p0 + run, p0 + run + width, p0 + width});
  }
  const int a = mesh.add_quad(1.2f, 0.2f, 1.3f, 0.3f);
  const int b = mesh.add_quad(1.6f, 0.6f, 1.7f, 0.7f);
  const std::array<int, 2> tiles = {1001, 1002};
  const UVInspectResult result = inspect(mesh, gap, tiles);
  EXPECT_EQ(result.counts.islands, strips + 2);
  EXPECT_FALSE(has(result, a, UV_INSPECT_PADDING));
  EXPECT_FALSE(has(result, b, UV_INSPECT_PADDING));
}

TEST(uv_inspect, a_large_diagonal_face_beside_a_dense_shell_is_judged_exactly)
{
  /* A large triangle over the lower right of tile 1001 and a 256 x 256 grid in the upper left, inside the triangle's
   * box but at least 1/(4 sqrt 2) from it: the triangle's searches follow its shape, not its box, so they never walk
   * the grid's 131,072 triangles (r13 review: the probe ran out of visits there and reported the triangle). The same
   * with 128 x 128 separate charts, 8 px apart at 8,192 px, for padding at one mip level (4 px): nothing is too
   * close. Positive cases: the grid moved onto the triangle overlaps it; a chart moved next to its edge is too close. */
  auto add_triangle = [](TestMesh &mesh) {
    const int v = mesh.verts;
    mesh.verts += 3;
    return mesh.add_face({v, v + 1, v + 2},
                         {float2(1.0f / 16.0f, 1.0f / 16.0f),
                          float2(15.0f / 16.0f, 1.0f / 16.0f),
                          float2(15.0f / 16.0f, 15.0f / 16.0f)});
  };
  {
    TestMesh mesh;
    const int tri = add_triangle(mesh);
    mesh.add_grid(256, 1.0f / 8.0f, 5.0f / 8.0f, 1.0f / 4.0f);
    const UVInspectResult result = inspect(mesh);
    EXPECT_EQ(result.counts.islands, 2);
    EXPECT_FALSE(has(result, tri, UV_INSPECT_OVERLAP));
    EXPECT_EQ(result.counts.overlap_faces, 0);
    TestMesh onto;
    const int tri_onto = add_triangle(onto);
    onto.add_grid(64, 0.6f, 0.2f, 0.1f);
    const UVInspectResult overlapping = inspect(onto);
    EXPECT_TRUE(has(overlapping, tri_onto, UV_INSPECT_OVERLAP));
    EXPECT_EQ(overlapping.counts.overlap_faces, 1 + 64 * 64);
  }
  {
    const float gap = uv_inspect_gap(8192, 1);
    ASSERT_FLOAT_EQ(gap, 1.0f / 2048.0f);
    TestMesh mesh;
    const int tri = add_triangle(mesh);
    for (int j = 0; j < 128; j++) {
      for (int i = 0; i < 128; i++) {
        const float x = 1.0f / 8.0f + float(i) / 512.0f, y = 5.0f / 8.0f + float(j) / 512.0f;
        mesh.add_quad(x, y, x + 1.0f / 1024.0f, y + 1.0f / 1024.0f);
      }
    }
    const UVInspectResult result = inspect(mesh, gap);
    EXPECT_EQ(result.counts.islands, 1 + 128 * 128);
    EXPECT_FALSE(has(result, tri, UV_INSPECT_PADDING));
    EXPECT_EQ(result.counts.padding_faces, 0);
    TestMesh near;
    const int tri_near = add_triangle(near);
    /* Just above the diagonal edge y = x at (0.5, 0.5), closer than the gap. */
    const int chart = near.add_quad(0.4996f, 0.5002f, 0.4999f, 0.5005f);
    const UVInspectResult close = inspect(near, gap);
    EXPECT_TRUE(has(close, tri_near, UV_INSPECT_PADDING));
    EXPECT_TRUE(has(close, chart, UV_INSPECT_PADDING));
  }
}

TEST(uv_inspect, padding_just_inside_the_gap_is_reported_on_both_sides)
{
  /* Two quads 11,184.5 x 2^-24 apart at a gap of 2/3000 (about 11,184.8 x 2^-24): closer than the gap by a hair.
   * Both report it: the shape tests allow for the float rounding of the grown boxes (r14 review: one side missed it). */
  const float gap = uv_inspect_gap(3000, 0);
  const float s = 1.0f / 16777216.0f;
  TestMesh mesh;
  const int left = mesh.add_quad(0.375f, 0.25f, 0.5f - s / 2.0f, 0.375f);
  const int right = mesh.add_quad(0.5f + 11184.0f * s, 0.25f, 0.625f, 0.375f);
  const UVInspectResult result = inspect(mesh, gap);
  EXPECT_TRUE(has(result, left, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(result, right, UV_INSPECT_PADDING));
}

TEST(uv_inspect, dense_shells_farther_apart_than_the_gap_have_no_padding)
{
  /* Two square annuli of 4,096 quads each (outer half-width 1/128, inner 1/256) whose centres differ by 27/256 along
   * both axes: every point of one is at least 23 sqrt(2)/256 > 1/8 from the other, though within 31/256 < 1/8 along
   * each axis. At a gap of 1/8 nothing is too close: the search measures distance, not a box grown along the axes
   * (r14 review: every edge of the other shell met every probe and spent the budget). Closer (20/256 apart), both
   * shells are too close where they face each other. */
  auto add_square_annulus = [](TestMesh &mesh, const float2 centre) {
    const int per_side = 1024, n = 4 * per_side;
    auto on_square = [&](const int i, const float half) {
      const int side = (i % n) / per_side;
      const float t = float((i % n) % per_side) / float(per_side) * 2.0f - 1.0f;
      const float2 offsets[4] = {float2(t, -1.0f), float2(1.0f, t), float2(-t, 1.0f), float2(-1.0f, -t)};
      return centre + offsets[side] * half;
    };
    const int v = mesh.verts;
    mesh.verts += 2 * n;
    for (int i = 0; i < n; i++) {
      const int j = (i + 1) % n;
      mesh.add_face({v + 2 * i, v + 2 * i + 1, v + 2 * j + 1, v + 2 * j},
                    {on_square(i, 1.0f / 256.0f),
                     on_square(i, 1.0f / 128.0f),
                     on_square(j, 1.0f / 128.0f),
                     on_square(j, 1.0f / 256.0f)});
    }
  };
  const float gap = uv_inspect_gap(4096, 8);
  ASSERT_FLOAT_EQ(gap, 0.125f);
  TestMesh apart;
  add_square_annulus(apart, float2(0.3f, 0.3f));
  add_square_annulus(apart, float2(0.3f + 27.0f / 256.0f, 0.3f + 27.0f / 256.0f));
  const UVInspectResult clear = inspect(apart, gap);
  EXPECT_EQ(clear.counts.islands, 2);
  EXPECT_EQ(clear.counts.padding_faces, 0);
  TestMesh near;
  add_square_annulus(near, float2(0.3f, 0.3f));
  add_square_annulus(near, float2(0.3f + 20.0f / 256.0f, 0.3f + 20.0f / 256.0f));
  const UVInspectResult close = inspect(near, gap);
  EXPECT_EQ(close.counts.padding_islands, 2);
}

TEST(uv_inspect, exact_copies_beside_a_dense_seam_share_their_verdict)
{
  /* 3,000 exact copies of one quad and, touching its whole right edge, a strip of 4,096 quads: no overlap (touching
   * is not overlapping). The copies take their representative's verdicts instead of repeating its search (r14
   * review: each copy's search met the seam's 8,192 triangles and the step's allowance ran out). A strip moved onto
   * the stack overlaps every copy. */
  auto build = [](TestMesh &mesh, const float strip_x) {
    for (int k = 0; k < 3000; k++) {
      mesh.add_quad(0.125f, 0.125f, 0.5f, 0.875f);
    }
    const int cells = 4096;
    const int v = mesh.verts;
    mesh.verts += 2 * (cells + 1);
    for (int i = 0; i < cells; i++) {
      const float y0 = 0.125f + 0.75f * float(i) / float(cells), y1 = 0.125f + 0.75f * float(i + 1) / float(cells);
      mesh.add_face({v + 2 * i, v + 2 * i + 1, v + 2 * i + 3, v + 2 * i + 2},
                    {float2(strip_x, y0),
                     float2(strip_x + 1.0f / 256.0f, y0),
                     float2(strip_x + 1.0f / 256.0f, y1),
                     float2(strip_x, y1)});
    }
  };
  TestMesh touching;
  build(touching, 0.5f);
  const UVInspectResult result = inspect(touching);
  EXPECT_EQ(result.counts.islands, 3001);
  EXPECT_EQ(result.counts.stacked_islands, 3000);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  TestMesh onto;
  build(onto, 0.3f);
  const UVInspectResult overlapping = inspect(onto);
  for (int k = 0; k < 3000; k++) {
    ASSERT_TRUE(has(overlapping, k, UV_INSPECT_OVERLAP)) << k;
  }
}

TEST(uv_inspect, an_exact_copy_walked_backwards_shares_a_correct_padding_verdict)
{
  /* Two exact copies of triangle A, B, C (one walked B, A, C) and a separate triangle whose corner P is 127.98 h from
   * edge A B, h = 2^-20, at a gap of 128 h (16,384 px, no mips), in tile 1081: all three are too close, whichever
   * copy comes first. The distance is computed in one fixed order in double precision, so an edge and its reversed
   * copy agree (r15 review: float rounding cleared the edge read from B and the copy took that verdict). */
  const float h = 1.0f / 1048576.0f;
  const float gap = uv_inspect_gap(16384, 0);
  ASSERT_FLOAT_EQ(gap, 128.0f * h);
  const float2 A(1.0f / 32.0f, 8.25f), B = A + float2(0.25f, 0.25f), C = A + float2(0.25f, 0.0f);
  const float2 P = A + float2((38.0f + 1.0f / 256.0f) * h, 219.0f * h);
  const std::array<int, 1> tiles = {1081};
  for (const bool backwards_first : {true, false}) {
    TestMesh mesh;
    auto add_triangle = [&](const float2 a, const float2 b, const float2 c) {
      const int v = mesh.verts;
      mesh.verts += 3;
      return mesh.add_face({v, v + 1, v + 2}, {a, b, c});
    };
    const int first = backwards_first ? add_triangle(B, A, C) : add_triangle(A, B, C);
    const int second = backwards_first ? add_triangle(A, B, C) : add_triangle(B, A, C);
    const int near = add_triangle(P, P + float2(0.0f, 1.0f / 64.0f), P - float2(1.0f / 64.0f, 0.0f));
    const UVInspectResult result = inspect(mesh, gap, tiles);
    SCOPED_TRACE(backwards_first);
    EXPECT_EQ(result.counts.stacked_islands, 2);
    EXPECT_TRUE(has(result, first, UV_INSPECT_PADDING));
    EXPECT_TRUE(has(result, second, UV_INSPECT_PADDING));
    EXPECT_TRUE(has(result, near, UV_INSPECT_PADDING));
  }
}

TEST(uv_inspect, an_exact_copy_takes_each_face_its_own_counterparts_verdict)
{
  /* An island of quads A, B, C, D (below) and A, C, B, E (above), joined along edge B C, whose split shares the thin
   * triangle A B C; an exact copy of it; and a third island overlapping only the lower quads. Each copy face takes
   * its own counterpart's verdict through the verified face pairing, not that of another face with an equal
   * triangle (r15 review: the upper copy face took the lower face's overlap). Both face orders. */
  const float2 A(0.25f, 0.5f), B(0.5f, 0.5f + 1.0f / 1048576.0f), C(0.75f, 0.5f), D(0.5f, 0.25f), E(0.5f, 0.75f);
  for (const bool lower_first : {true, false}) {
    TestMesh mesh;
    int lower[2], upper[2];
    for (int copy = 0; copy < 2; copy++) {
      const int v = mesh.verts;
      mesh.verts += 6; /* a, b, c, d, a', e */
      if (lower_first) {
        lower[copy] = mesh.add_face({v, v + 1, v + 2, v + 3}, {A, B, C, D});
        upper[copy] = mesh.add_face({v + 4, v + 2, v + 1, v + 5}, {A, C, B, E});
      }
      else {
        upper[copy] = mesh.add_face({v + 4, v + 2, v + 1, v + 5}, {A, C, B, E});
        lower[copy] = mesh.add_face({v, v + 1, v + 2, v + 3}, {A, B, C, D});
      }
    }
    const int third = mesh.add_quad(7.0f / 16.0f, 3.0f / 8.0f, 9.0f / 16.0f, 7.0f / 16.0f);
    const UVInspectResult result = inspect(mesh);
    SCOPED_TRACE(lower_first);
    EXPECT_EQ(result.counts.stacked_islands, 2);
    for (int copy = 0; copy < 2; copy++) {
      EXPECT_TRUE(has(result, lower[copy], UV_INSPECT_OVERLAP)) << copy;
      EXPECT_FALSE(has(result, upper[copy], UV_INSPECT_OVERLAP)) << copy;
    }
    EXPECT_TRUE(has(result, third, UV_INSPECT_OVERLAP));
  }
}

TEST(uv_inspect, padding_is_decided_exactly_at_the_gap)
{
  /* Closeness is strict and decided exactly on the float UVs (r16 review: rounding moved pairs to either side). At
   * exactly the gap (2 px at 4,096 px, a corner's foot inside the other triangle's diagonal edge): clear. Closer by
   * 2^-54 relative (a corner facing a nearly vertical edge at 1,024 px): too close. Each in both orders of the faces
   * and of their corners. */
  auto add_triangle = [](TestMesh &mesh, const std::array<float2, 3> &c, const bool reversed) {
    const int v = mesh.verts;
    mesh.verts += 3;
    return reversed ? mesh.add_face({v, v + 1, v + 2}, {c[2], c[1], c[0]}) :
                      mesh.add_face({v, v + 1, v + 2}, {c[0], c[1], c[2]});
  };
  for (const bool reversed : {false, true}) {
    for (const bool swapped : {false, true}) {
      SCOPED_TRACE(testing::Message() << "reversed " << reversed << " swapped " << swapped);
      {
        const float g = 1.0f / 2048.0f;
        const float gap = uv_inspect_gap(4096, 0);
        ASSERT_FLOAT_EQ(gap, g);
        auto at = [&](const float x, const float y) { return float2(0.25f + x * g, 0.5f + y * g); };
        const std::array<float2, 3> first = {at(0, 0), at(4, 3), at(4, 0)};
        const std::array<float2, 3> second = {at(-5, -1), at(1, 2), at(-5, 3)};
        TestMesh mesh;
        const int a = add_triangle(mesh, swapped ? second : first, reversed);
        const int b = add_triangle(mesh, swapped ? first : second, reversed);
        const UVInspectResult result = inspect(mesh, gap);
        EXPECT_FALSE(has(result, a, UV_INSPECT_PADDING));
        EXPECT_FALSE(has(result, b, UV_INSPECT_PADDING));
      }
      {
        const float g = 1.0f / 512.0f, x = 1.0f / 64.0f, d = 1.0f / 536870912.0f;
        const float gap = uv_inspect_gap(1024, 0);
        ASSERT_FLOAT_EQ(gap, g);
        const std::array<float2, 3> first = {float2(x - d, 0.25f), float2(x + d, 0.75f), float2(0.0f, 0.25f)};
        const std::array<float2, 3> second = {
            float2(x + g, 0.5f), float2(x + 2.0f * g, 0.5f), float2(x + 2.0f * g, 0.5f + g)};
        TestMesh mesh;
        const int a = add_triangle(mesh, swapped ? second : first, reversed);
        const int b = add_triangle(mesh, swapped ? first : second, reversed);
        const UVInspectResult result = inspect(mesh, gap);
        EXPECT_TRUE(has(result, a, UV_INSPECT_PADDING));
        EXPECT_TRUE(has(result, b, UV_INSPECT_PADDING));
      }
    }
  }
}

TEST(uv_inspect, padding_is_decided_exactly_across_magnitudes)
{
  /* A gap of about 1e-9 (2e9 px, no mips) and a corner 3 x 2^-56 above V = 0 facing one at V = g near 3/4: their
   * squared distance d^2 + (g - p)^2 is below g^2, but a double difference taken from 3/4 loses p entirely. A
   * difference that is not exact sends the pair to the exact decision (r17 review: both faces stayed clear). An
   * infinite gap reports every pair, as before. */
  const float g = uv_inspect_gap(2000000000, 0);
  const float d = 1.0f / 4398046511104.0f, p = 3.0f / 72057594037927936.0f;
  TestMesh mesh;
  int v = mesh.verts;
  mesh.verts += 3;
  const int first = mesh.add_face(
      {v, v + 1, v + 2}, {float2(0.0f, 0.75f), float2(1.0f / 1048576.0f, g), float2(1.0f / 2097152.0f, 0.75f)});
  v = mesh.verts;
  mesh.verts += 3;
  const int second = mesh.add_face(
      {v, v + 1, v + 2}, {float2(1.0f / 1048576.0f + d, p), float2(0.25f, 0.0f), float2(0.25f, p)});
  const UVInspectResult result = inspect(mesh, g);
  EXPECT_TRUE(has(result, first, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(result, second, UV_INSPECT_PADDING));

  TestMesh apart;
  const int a = apart.add_quad(0.1f, 0.1f, 0.2f, 0.2f);
  const int b = apart.add_quad(0.6f, 0.6f, 0.7f, 0.7f);
  const UVInspectResult infinite = inspect(apart, std::numeric_limits<float>::infinity());
  EXPECT_TRUE(has(infinite, a, UV_INSPECT_PADDING));
  EXPECT_TRUE(has(infinite, b, UV_INSPECT_PADDING));
}

TEST(uv_inspect, islands_sharing_one_mesh_vertex_are_checked_quickly)
{
  /* 100,000 triangles of one mesh vertex each with its own other two vertices and edges, and disjoint UVs: 100,000
   * islands whose boundaries all start and end at one vertex. A boundary's continuation is looked up among its own
   * island's segments only (r10 review: a lookup scanned every island's segments at the vertex). */
  const int count = 100000, cells = 320;
  TestMesh mesh;
  mesh.verts = 1;
  for (int k = 0; k < count; k++) {
    const float x = float(k % cells) / float(cells), y = float(k / cells) / float(cells);
    const float size = 0.5f / float(cells);
    const int v = mesh.verts;
    mesh.verts += 2;
    mesh.add_face({0, v, v + 1}, {float2(x, y), float2(x + size, y), float2(x, y + size)});
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, count);
  EXPECT_EQ(result.counts.overlap_faces, 0);
  EXPECT_LT(ms, 10000.0);
  printf("uv_inspect %d islands sharing one mesh vertex: %.1f ms\n", count, ms);
}

/** A strip of `n` connected triangles folded at every joint onto one UV triangle (p0, p1, p2), its faces added in
 * order or reversed: one island whose faces all cover the same spot. */
static void add_folded_strip(TestMesh &mesh, const int n, const bool reversed)
{
  const float2 p[3] = {float2(0.2f, 0.2f), float2(0.6f, 0.2f), float2(0.4f, 0.6f)};
  const int v = mesh.verts;
  mesh.verts += n + 2;
  for (int i = 0; i < n; i++) {
    const int k = reversed ? n - 1 - i : i;
    /* Every other face walks its first edge back, so neighbours share their edge the usual way round. */
    const int a = k % 2 ? k + 1 : k, b = k % 2 ? k : k + 1;
    mesh.add_face({v + a, v + b, v + k + 2}, {p[a % 3], p[b % 3], p[(k + 2) % 3]});
  }
}

TEST(uv_inspect, exact_copies_of_a_fold_report_every_face)
{
  /* Two exact copies of a strip folded onto one triangle (the copy's faces in the other order): every face of both
   * covers the others of its own copy, so all are overlaps; the stack only hides the copies covering each other. The
   * representative's faces fold onto each other, and each copy face takes its own counterpart's verdict (r8 review:
   * two coincident faces, then a longer strip; r15: verdicts follow the face pairing). */
  for (const int n : {2, 4}) {
    TestMesh mesh;
    add_folded_strip(mesh, n, false);
    add_folded_strip(mesh, n, true);
    const UVInspectResult result = inspect(mesh);
    SCOPED_TRACE(testing::Message() << n << " faces");
    EXPECT_EQ(result.counts.islands, 2);
    EXPECT_EQ(result.counts.stacked_islands, 2);
    EXPECT_EQ(result.counts.overlap_faces, 2 * n);
    EXPECT_EQ(result.counts.overlap_islands, 2);
  }
  /* Held out: one unfolded copy pair has no overlap at all (the counterpart alone is never a fold). */
  TestMesh mesh;
  for (int k = 0; k < 2; k++) {
    mesh.verts += 3;
    mesh.add_face({mesh.verts - 3, mesh.verts - 2, mesh.verts - 1},
                  {float2(0.2f, 0.2f), float2(0.6f, 0.2f), float2(0.4f, 0.6f)});
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, exact_copies_of_a_nearly_cancelling_ring_split_alike)
{
  /* A self-crossing five-corner ring whose signed areas nearly cancel, as two exact copies starting at different
   * corners: summed from each copy's own start, the area rounds to different signs, so the copies were split by
   * opposite Polyfill walks into different triangles (r8 review). The split now follows the canonical corners, so
   * the verdicts of triangles near the crossing do not depend on which copy stands for the stack. */
  const float e = std::ldexp(1.0f, -60);
  const float2 ring[5] = {float2(0.0f), float2(1.0f, 1.0f), float2(0.0f, 1.0f), float2(1.0f, 0.0f), float2(e, e)};
  auto small = [](TestMesh &mesh, const float2 c) {
    mesh.verts += 3;
    return mesh.add_face({mesh.verts - 3, mesh.verts - 2, mesh.verts - 1},
                         {c + float2(-0.02f, -0.02f), c + float2(0.02f, -0.02f), c + float2(0.0f, 0.02f)});
  };
  /* Inside the lobe V > U, U + V < 1 (no part of the bowtie's own two triangles), and one in each bowtie half. */
  const float2 probes[4] = {float2(0.15f, 0.5f), float2(0.3f, 0.45f), float2(0.5f, 0.85f), float2(0.5f, 0.15f)};
  Vector<bool> first;
  for (const int order : {0, 1}) {
    TestMesh mesh;
    for (const int start : {order == 0 ? 0 : 1, order == 0 ? 1 : 0}) {
      int verts[5];
      float2 uvs[5];
      for (int c = 0; c < 5; c++) {
        verts[c] = mesh.verts + c;
        uvs[c] = ring[(c + start) % 5];
      }
      mesh.verts += 5;
      mesh.add_face(Span<int>(verts, 5), Span<float2>(uvs, 5));
    }
    int probe_faces[4];
    for (int k = 0; k < 4; k++) {
      probe_faces[k] = small(mesh, probes[k]);
    }
    const UVInspectResult result = inspect(mesh);
    EXPECT_EQ(result.counts.stacked_islands, 2) << order;
    Vector<bool> flags;
    for (const int face : probe_faces) {
      flags.append(has(result, face, UV_INSPECT_OVERLAP));
    }
    if (order == 0) {
      first = flags;
    }
    else {
      EXPECT_EQ(flags, first);
    }
  }
}

TEST(uv_inspect, nominating_concentric_islands_stays_within_the_stage_budget)
{
  /* 30,000 one-face squares around one centre, half-widths k * 2^-18: every pair shares the centroid window, none
   * is a copy of another. Visiting every pair would take 450 million steps (five billion at the r8 review's 100,000);
   * the stage's budget (256 per face plus 2^22) ends nomination, and the squares stay alone: every one overlaps the
   * next (fail safe). (The boundary search of so many nested islands is slow for another reason, stated in the doc's
   * Limits; this test bounds the stack stage, which reports its own steps.) */
  const int n = 30000;
  TestMesh mesh;
  for (int k = 1; k <= n; k++) {
    const float h = float(k) * std::ldexp(1.0f, -18);
    mesh.add_quad(0.5f - h, 0.5f - h, 0.5f + h, 0.5f + h);
  }
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh);
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  EXPECT_EQ(result.counts.islands, n);
  EXPECT_EQ(result.counts.stacked_islands, 0);
  EXPECT_EQ(result.counts.overlap_faces, n);
  /* Indexing a visited island's face adds a few steps beyond the budget's last check. */
  EXPECT_LE(result.stack_work_steps, 256 * uint64_t(n) + (uint64_t(1) << 22) + 4096);
  printf("uv_inspect %d concentric squares: %.1f ms, %llu stack steps\n",
         n,
         ms,
         (unsigned long long)result.stack_work_steps);
}

TEST(uv_inspect, exact_matching_of_folded_copies_stays_within_its_budget)
{
  /* Two exact copies of a 5,000-face strip folded onto one triangle, faces in opposite orders: every face of one has
   * 5,000 equal rings in the other. Matching them is linear (each takes the next free equal face); the comparison's
   * budget (64 steps per corner plus 65536) is never needed here, and bounds it when a hash collision would not be
   * (r8 review). */
  const int n = 5000;
  TestMesh mesh;
  add_folded_strip(mesh, n, false);
  add_folded_strip(mesh, n, true);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.stacked_islands, 2);
  EXPECT_EQ(result.counts.overlap_faces, 2 * n);
  const uint64_t corners = 2 * 3 * uint64_t(n);
  EXPECT_LE(result.stack_work_steps, 64 * corners + 65536 + 4 * corners);
  printf("uv_inspect two folded %d-face strips: %llu stack steps\n", n, (unsigned long long)result.stack_work_steps);
}

TEST(uv_inspect, held_out_random_quads_match_reference)
{
  for (uint32_t seed = 11; seed < 15; seed++) {
    Lcg rng{seed};
    TestMesh mesh;
    Vector<std::array<float2, 4>> quads;
    for (int i = 0; i < 60; i++) {
      const float2 c(0.1f + 0.8f * rng.next(), 0.1f + 0.8f * rng.next());
      const float s = 0.02f + 0.06f * rng.next();
      const float angle = 6.2831853f * rng.next();
      std::array<float2, 4> q;
      for (int k = 0; k < 4; k++) {
        const float a = angle + k * 1.5707963f;
        q[k] = c + float2(std::cos(a), std::sin(a)) * s;
      }
      const int v = mesh.verts;
      mesh.verts += 4;
      mesh.add_face({v, v + 1, v + 2, v + 3}, Span<float2>(q.data(), 4));
      quads.append(q);
    }
    const float gap = 0.02f;
    const UVInspectResult result = inspect(mesh, gap);
    for (const int i : quads.index_range()) {
      bool overlap = false, padding = false;
      for (const int j : quads.index_range()) {
        if (i == j) {
          continue;
        }
        /* Overlap: a vertex of one inside the other with margin, or crossing edges (sampled). */
        bool meet = false;
        for (int k = 0; k < 4 && !meet; k++) {
          const float2 ci = (quads[i][0] + quads[i][2]) * 0.5f;
          const float2 cj = (quads[j][0] + quads[j][2]) * 0.5f;
          /* Shrink each vertex slightly toward its centre so touching does not count. */
          meet |= reference_point_in_quad(math::interpolate(quads[i][k], ci, 1e-3f), quads[j].data());
          meet |= reference_point_in_quad(math::interpolate(quads[j][k], cj, 1e-3f), quads[i].data());
        }
        float dist = FLT_MAX;
        for (int a = 0; a < 4; a++) {
          for (int b = 0; b < 4; b++) {
            const float2 &a0 = quads[i][a], &a1 = quads[i][(a + 1) % 4];
            const float2 &b0 = quads[j][b], &b1 = quads[j][(b + 1) % 4];
            meet |= reference_cross(a0, a1, b0, b1); /* Edges crossing without a vertex inside. */
            dist = std::min(dist, reference_seg_dist(a0, a1, b0, b1));
          }
        }
        overlap |= meet;
        /* Distances within float noise of the gap are not judged. */
        if (std::abs(dist - gap) < 1e-6f) {
          padding = bool(result.face_flags[0][i] & UV_INSPECT_PADDING);
        }
        else {
          padding |= dist < gap;
        }
      }
      EXPECT_EQ(bool(result.face_flags[0][i] & UV_INSPECT_OVERLAP), overlap) << "seed " << seed << " face " << i;
      EXPECT_EQ(bool(result.face_flags[0][i] & UV_INSPECT_PADDING), padding) << "seed " << seed << " face " << i;
    }
  }
}

TEST(uv_inspect, held_out_cylinder_unwrap_seam_is_one_island)
{
  /* A cylinder side unwrapped with one seam: the first and last columns share vertices but not UVs. */
  TestMesh mesh;
  const int segments = 24, rings = 6;
  auto vid = [&](int i, int j) { return (j * segments) + (i % segments); };
  mesh.verts = segments * (rings + 1);
  for (int j = 0; j < rings; j++) {
    for (int i = 0; i < segments; i++) {
      const float u0 = 0.05f + 0.9f * i / segments, u1 = 0.05f + 0.9f * (i + 1) / segments;
      const float v0 = 0.1f + 0.5f * j / rings, v1 = 0.1f + 0.5f * (j + 1) / rings;
      mesh.add_face({vid(i, j), vid(i + 1, j), vid(i + 1, j + 1), vid(i, j + 1)},
                    {float2(u0, v0), float2(u1, v0), float2(u1, v1), float2(u0, v1)});
    }
  }
  const UVInspectResult result = inspect(mesh, uv_inspect_gap(2048, 4));
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.padding_faces, 0); /* The seam's two sides are the same island. */
  EXPECT_EQ(result.counts.overlap_faces, 0);
}

TEST(uv_inspect, held_out_spiral_strip_overlaps_itself_without_flips)
{
  /* A strip of quads winding 1.3 turns while its radius shrinks less than its width (the strip lies inside the
   * path, to its left): it covers itself after one turn, every face counter-clockwise. */
  TestMesh mesh;
  const int steps = 120;
  const float turns = 1.3f, width = 0.05f;
  auto point = [&](const int i, const float offset) {
    const float a = 6.2831853f * turns * i / steps;
    const float r = 0.3f - 0.015f * a / 6.2831853f + offset;
    return float2(0.5f + r * std::cos(a), 0.5f + r * std::sin(a));
  };
  mesh.verts = 2 * (steps + 1);
  for (int i = 0; i < steps; i++) {
    mesh.add_face({2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1},
                  {point(i, 0.0f), point(i + 1, 0.0f), point(i + 1, -width), point(i, -width)});
  }
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 1);
  EXPECT_EQ(result.counts.flipped_faces, 0);
  EXPECT_GT(result.counts.overlap_faces, 20);
  /* The first and last faces of the first quarter turn are not covered twice. */
  EXPECT_FALSE(has(result, 30, UV_INSPECT_OVERLAP));
}

TEST(uv_inspect, held_out_ring_island_hole_and_band)
{
  /* A ring (one island with a hole), a quad in the hole, a quad on the band, a quad outside. */
  TestMesh mesh;
  const int segments = 32;
  mesh.verts = 2 * segments;
  auto ring = [&](const int i, const float r) {
    const float a = 6.2831853f * i / segments;
    return float2(0.5f + r * std::cos(a), 0.5f + r * std::sin(a));
  };
  for (int i = 0; i < segments; i++) {
    const int j = (i + 1) % segments;
    mesh.add_face({i, j, segments + j, segments + i},
                  {ring(i, 0.3f), ring(j, 0.3f), ring(j, 0.4f), ring(i, 0.4f)});
  }
  const int in_hole = mesh.add_quad(0.45f, 0.45f, 0.55f, 0.55f);
  const int on_band = mesh.add_quad(0.83f, 0.48f, 0.87f, 0.52f);
  const int outside = mesh.add_quad(0.01f, 0.01f, 0.05f, 0.05f);
  const UVInspectResult result = inspect(mesh);
  EXPECT_EQ(result.counts.islands, 4);
  EXPECT_FALSE(has(result, in_hole, UV_INSPECT_OVERLAP));
  EXPECT_TRUE(has(result, on_band, UV_INSPECT_OVERLAP));
  EXPECT_FALSE(has(result, outside, UV_INSPECT_OVERLAP));
  EXPECT_EQ(result.counts.overlap_islands, 2);
  /* The band quad at angle 0 sits on the ring's first and last faces only. */
  EXPECT_LE(result.counts.overlap_faces, 4);
}

TEST(uv_inspect, held_out_random_grid_islands_match_reference)
{
  for (uint32_t seed = 101; seed < 105; seed++) {
    Lcg rng{seed};
    TestMesh mesh;
    Vector<std::array<float2, 4>> quads;
    for (int island = 0; island < 25; island++) {
      const int n = 1 + int(rng.next() * 3.0f);
      const float size = 0.05f + 0.12f * rng.next();
      const float2 origin(0.05f + 0.75f * rng.next(), 0.05f + 0.75f * rng.next());
      const float angle = 6.2831853f * rng.next();
      const float2 ax(std::cos(angle), std::sin(angle)), ay(-ax.y, ax.x);
      const int v0 = mesh.verts;
      mesh.verts += (n + 1) * (n + 1);
      auto uv = [&](int i, int j) { return origin + ax * (size * i / n) + ay * (size * j / n); };
      auto vid = [&](int i, int j) { return v0 + j * (n + 1) + i; };
      for (int j = 0; j < n; j++) {
        for (int i = 0; i < n; i++) {
          std::array<float2, 4> q = {uv(i, j), uv(i + 1, j), uv(i + 1, j + 1), uv(i, j + 1)};
          mesh.add_face({vid(i, j), vid(i + 1, j), vid(i + 1, j + 1), vid(i, j + 1)},
                        Span<float2>(q.data(), 4));
          quads.append(q);
        }
      }
    }
    const UVInspectResult result = inspect(mesh);
    for (const int i : quads.index_range()) {
      bool overlap = false;
      const float2 ci = (quads[i][0] + quads[i][2]) * 0.5f;
      for (const int j : quads.index_range()) {
        if (i == j) {
          continue;
        }
        const float2 cj = (quads[j][0] + quads[j][2]) * 0.5f;
        bool meet = reference_point_in_quad(ci, quads[j].data()) ||
                    reference_point_in_quad(cj, quads[i].data());
        for (int k = 0; k < 4 && !meet; k++) {
          meet |= reference_point_in_quad(math::interpolate(quads[i][k], ci, 1e-3f), quads[j].data());
          meet |= reference_point_in_quad(math::interpolate(quads[j][k], cj, 1e-3f), quads[i].data());
          for (int l = 0; l < 4 && !meet; l++) {
            meet |= reference_cross(quads[i][k], quads[i][(k + 1) % 4], quads[j][l], quads[j][(l + 1) % 4]);
          }
        }
        overlap |= meet;
      }
      EXPECT_EQ(bool(result.face_flags[0][i] & UV_INSPECT_OVERLAP), overlap) << "seed " << seed << " face " << i;
    }
  }
}

/** \} */

TEST(uv_inspect, dense_clean_timing)
{
  /* Not asserted: half a million faces in clean islands with one small island on a corner of one. */
  TestMesh mesh;
  mesh.add_grid(512, 0.0f, 0.0f, 0.49f);
  mesh.add_grid(512, 0.5f, 0.0f, 0.49f);
  mesh.add_grid(16, 0.48f, 0.48f, 0.01f);
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh, uv_inspect_gap(1024, 4));
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start)
                        .count();
  printf("uv_inspect dense clean: %d faces, %d islands, %d overlap, %d padding: %.1f ms\n",
         result.counts.faces,
         result.counts.islands,
         result.counts.overlap_faces,
         result.counts.padding_faces,
         ms);
  EXPECT_EQ(result.counts.islands, 3);
  EXPECT_GT(result.counts.overlap_faces, 256);
}

TEST(uv_inspect, dense_timing)
{
  /* Not asserted: prints the cost on about half a million faces (two 512 x 512 grids, one per half, plus a
   * shifted copy of a strip so some faces overlap). Recorded in doc/angelo/uv_inspect.rst. */
  TestMesh mesh;
  mesh.add_grid(512, 0.0f, 0.0f, 0.49f);
  mesh.add_grid(512, 0.5f, 0.0f, 0.49f);
  mesh.add_grid(64, 0.2f, 0.2f, 0.05f);
  const auto start = std::chrono::steady_clock::now();
  const UVInspectResult result = inspect(mesh, uv_inspect_gap(1024, 4));
  const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start)
                        .count();
  printf("uv_inspect dense: %d faces, %d islands, %d overlap, %d padding: %.1f ms\n",
         result.counts.faces,
         result.counts.islands,
         result.counts.overlap_faces,
         result.counts.padding_faces,
         ms);
  EXPECT_EQ(result.counts.islands, 3);
  EXPECT_GT(result.counts.overlap_faces, 4096);
}

}  // namespace blender::geometry::tests

namespace blender::geometry::tests {

static void print_timing(const char *name, const TestMesh &mesh, const float gap)
{
  double best = 1e30;
  UVInspectResult result;
  for (int run = 0; run < 3; run++) {
    const auto start = std::chrono::steady_clock::now();
    result = inspect(mesh, gap);
    best = std::min(best,
                    std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count());
  }
  printf("uv_inspect %s: %d faces, %d islands, %d stacked, %d overlap, %d padding: best of 3 %.1f ms\n",
         name,
         result.counts.faces,
         result.counts.islands,
         result.counts.stacked_islands,
         result.counts.overlap_faces,
         result.counts.padding_faces,
         best);
}

TEST(uv_inspect, dense_worst_cases_timing)
{
  /* Not asserted. A folded island must be checked triangle by triangle. */
  {
    TestMesh mesh;
    mesh.add_grid(512, 0.0f, 0.0f, 0.98f);
    const int target = 100 * 513 + 100;
    for (const int c : mesh.corner_verts.index_range()) {
      if (mesh.corner_verts[c] == target) {
        mesh.uvs[c] += float2(0.01f, 0.01f);
      }
    }
    print_timing("folded 512x512 island", mesh, uv_inspect_gap(1024, 4));
  }
  /* One island per face (an unwrap that cut every edge), spaced closer than the gap. */
  {
    TestMesh mesh;
    const int n = 400;
    for (int j = 0; j < n; j++) {
      for (int i = 0; i < n; i++) {
        mesh.add_quad(i / float(n), j / float(n), (i + 0.8f) / n, (j + 0.8f) / n);
      }
    }
    print_timing("160k one-face islands", mesh, uv_inspect_gap(1024, 4));
  }
  /* Random small quads, many overlapping. */
  {
    TestMesh mesh;
    Lcg rng{7};
    for (int i = 0; i < 100000; i++) {
      const float x = 0.95f * rng.next(), y = 0.95f * rng.next();
      mesh.add_quad(x, y, x + 0.004f, y + 0.004f);
    }
    print_timing("100k random quads", mesh, uv_inspect_gap(1024, 4));
  }
}

}  // namespace blender::geometry::tests
