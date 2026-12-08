/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * UV inspection (see GEO_uv_inspect.hh and doc/angelo/uv_inspect.rst).
 *
 * Stages:
 * 1. Islands: faces joined across edges whose corners carry matching UVs (Blender's connect limit); every pair of
 *    faces around an edge is compared, so the face order never decides. A face with a UV that is not a finite
 *    number joins nothing and is out of bounds.
 * 2. Island statistics: area, box, centroid and second moments; flipped faces; the tile each island lies in.
 * 3. Stacks (uv_inspect_stacks.cc): islands lying exactly on another are intentional; pairs inside a stack are
 *    never overlaps or padding.
 * 4. UV-space triangles that keep each face's winding, folds of a face onto itself, boundary segments.
 * 5. Overlap (uv_inspect_overlap.cc).
 * 6. Padding (uv_inspect_padding.cc).
 */

#include <algorithm>
#include <cfloat>
#include <climits>
#include <cmath>

#include "BLI_disjoint_set.hh"
#include "BLI_enumerable_thread_specific.hh"
#include "BLI_hash.hh"
#include "BLI_heap.hh"
#include "BLI_map.hh"
#include "BLI_math_vector.hh"
#include "BLI_memarena.hh"
#include "BLI_polyfill_2d.hh"
#include "BLI_polyfill_2d_beautify.hh"
#include "BLI_task.hh"
#include "BLI_vector.hh"

#include "GEO_uv_inspect.hh"

#include "uv_inspect_intern.hh"

namespace blender::geometry {

using namespace uv_inspect_intern;

/** Blender's own limit for UVs that count as the same point (`STD_UV_CONNECT_LIMIT`). */
static constexpr float UV_CONNECT_LIMIT = 1e-4f;
/** How far past a tile edge an island may reach and still be inside it (float noise of packed layouts). */
static constexpr float TILE_EPS = 1e-5f;
/** UVs farther out than this are treated like non-finite ones: no layout reaches them. */
static constexpr float UV_LIMIT = 1.0e6f;
/** Tiles are keyed by column and row offset by this (columns and rows stay within +-UV_LIMIT). */
static constexpr int64_t TILE_OFFSET = int64_t(1) << 21;

float uv_inspect_gap(const int texture_size, const int mips)
{
  if (texture_size <= 0 || mips < 0) {
    return 0.0f;
  }
  return std::ldexp(1.0f, mips + 1) / float(texture_size);
}

static bool uv_match(const float2 &a, const float2 &b)
{
  return std::abs(a.x - b.x) < UV_CONNECT_LIMIT && std::abs(a.y - b.y) < UV_CONNECT_LIMIT;
}

static bool uv_valid(const float2 &uv)
{
  return std::isfinite(uv.x) && std::isfinite(uv.y) && std::abs(uv.x) < UV_LIMIT && std::abs(uv.y) < UV_LIMIT;
}

static double cross2(const double2 &a, const double2 &b)
{
  return a.x * b.y - a.y * b.x;
}

/** Signed area of a polygon and its fan-triangle contributions to the island's moments. */
static double face_moments(const Span<float2> uvs,
                           const IndexRange face,
                           double2 &r_first,
                           double3 &r_second)
{
  const double2 p0 = double2(uvs[face.first()]);
  double area2 = 0.0;
  r_first = double2(0.0);
  r_second = double3(0.0);
  for (int i = 1; i + 1 < face.size(); i++) {
    const double2 p1 = double2(uvs[face[i]]);
    const double2 p2 = double2(uvs[face[i + 1]]);
    const double a2 = cross2(p1 - p0, p2 - p0); /* Twice the signed area. */
    const double a = a2 * 0.5;
    area2 += a2;
    r_first += (p0 + p1 + p2) * (a / 3.0);
    r_second.x += a / 6.0 * (p0.x * p0.x + p1.x * p1.x + p2.x * p2.x + p0.x * p1.x + p1.x * p2.x +
                             p2.x * p0.x);
    r_second.y += a / 6.0 * (p0.y * p0.y + p1.y * p1.y + p2.y * p2.y + p0.y * p1.y + p1.y * p2.y +
                             p2.y * p0.y);
    r_second.z += a / 12.0 *
                  (2.0 * (p0.x * p0.y + p1.x * p1.y + p2.x * p2.y) + p0.x * p1.y + p1.x * p0.y +
                   p0.x * p2.y + p2.x * p0.y + p1.x * p2.y + p2.x * p1.y);
  }
  /* Unsigned contributions: a flipped face weighs like its mirror. */
  if (area2 < 0.0) {
    r_first = -r_first;
    r_second = -r_second;
  }
  return area2 * 0.5;
}

static double side_of(const float2 &a, const float2 &b, const float2 &c)
{
  return double(b.x - a.x) * double(c.y - a.y) - double(b.y - a.y) * double(c.x - a.x);
}

/** Whether edges `i` and `j` (each from its corner to the next) of a ring meet where a simple ring's do not:
 * neighbours whose far corners coincide, or other edges that cross, touch or run along each other. */
static bool ring_edges_meet(const Span<float2> ring, const int i, const int j)
{
  const int n = int(ring.size());
  if (i == j) {
    return false;
  }
  const float2 &a0 = ring[i], &a1 = ring[i + 1 == n ? 0 : i + 1];
  const float2 &b0 = ring[j], &b1 = ring[j + 1 == n ? 0 : j + 1];
  if ((i + 1 == n ? 0 : i + 1) == j) {
    return a0 == b1; /* Neighbours sharing a1 = b0. */
  }
  if ((j + 1 == n ? 0 : j + 1) == i) {
    return b0 == a1; /* Neighbours sharing b1 = a0. */
  }
  auto sign = [](const double v) { return (v > 0.0) - (v < 0.0); };
  auto on_segment = [](const float2 &p, const float2 &q, const float2 &c) {
    return std::min(p.x, q.x) <= c.x && c.x <= std::max(p.x, q.x) && std::min(p.y, q.y) <= c.y &&
           c.y <= std::max(p.y, q.y);
  };
  const int s0 = sign(side_of(a0, a1, b0)), s1 = sign(side_of(a0, a1, b1));
  const int s2 = sign(side_of(b0, b1, a0)), s3 = sign(side_of(b0, b1, a1));
  if (s0 * s1 < 0 && s2 * s3 < 0) {
    return true; /* A proper crossing. */
  }
  /* A corner on another edge: touching, a repeated corner or a retraced edge. */
  return (s0 == 0 && on_segment(a0, a1, b0)) || (s1 == 0 && on_segment(a0, a1, b1)) ||
         (s2 == 0 && on_segment(b0, b1, a0)) || (s3 == 0 && on_segment(b0, b1, a1));
}

/** Rings up to this many corners compare every pair of edges; larger ones ask a tree of their edges' boxes. */
static constexpr int RING_PAIRS_MAX_CORNERS = 32;

/**
 * Whether a face's UV ring may cover part of itself more than once, so its own triangles must be compared with each
 * other: two edges meet where a simple ring's do not (#ring_edges_meet), or the ring turns straight back along
 * itself at a corner. A large ring's edges go into a box tree, so the cost follows the pairs whose boxes meet in
 * both axes, and the search stops at the first meeting (or when `cancel` is set).
 */
static bool ring_touches_itself(const Span<float2> ring, const std::atomic<bool> *cancel)
{
  const int n = int(ring.size());
  if (n < 4) {
    return false;
  }
  for (int i = 0; i < n; i++) {
    const float2 &a = ring[i == 0 ? n - 1 : i - 1], &b = ring[i], &c = ring[i + 1 == n ? 0 : i + 1];
    if (side_of(a, b, c) == 0.0 && double(b.x - a.x) * double(c.x - b.x) + double(b.y - a.y) * double(c.y - b.y) < 0.0)
    {
      return true; /* Straight back along itself. */
    }
  }
  if (n <= RING_PAIRS_MAX_CORNERS) {
    for (int i = 0; i < n; i++) {
      for (int j = i + 1; j < n; j++) {
        if (ring_edges_meet(ring, i, j)) {
          return true;
        }
      }
    }
    return false;
  }
  BVHTree *tree = BLI_bvhtree_new(n, 0.0f, 4, 6);
  for (int i = 0; i < n; i++) {
    const float2 edge[2] = {ring[i], ring[i + 1 == n ? 0 : i + 1]};
    bvh_insert_2d(tree, i, edge, 2);
  }
  BLI_bvhtree_balance(tree);
  /* Each edge probes the tree with a one-leaf tree of its own, so every query (and with it the search) stops at the
   * first meeting; the loop polls `cancel` between edges and within long queries. */
  struct Query {
    Span<float2> ring;
    const std::atomic<bool> *cancel;
    int probe;
    uint64_t visited;
    bool found, stop;
  } query{ring, cancel, -1, 0, false, false};
  ProbeTree probe(0.0f);
  for (int i = 0; i < n && !query.found && !query.stop; i++) {
    if ((i & 255) == 0 && cancelled(cancel)) {
      break;
    }
    const float2 edge[2] = {ring[i], ring[i + 1 == n ? 0 : i + 1]};
    probe.move(edge, 2);
    query.probe = i;
    uint num = 0;
    BLI_bvhtree_overlap_ex(
        probe.tree,
        tree,
        &num,
        [](void *userdata, int /*index_a*/, int index_b, int /*thread*/) -> bool {
          Query &q = *static_cast<Query *>(userdata);
          if ((++q.visited & 4095) == 0 && cancelled(q.cancel)) {
            q.stop = true;
            return true; /* Counted: this one-leaf query ends. */
          }
          if (q.probe < index_b && ring_edges_meet(q.ring, q.probe, index_b)) {
            q.found = true;
            return true;
          }
          return false;
        },
        &query,
        1,
        0);
  }
  BLI_bvhtree_free(tree);
  return query.found;
}

static double signed_area2(const float2 &a, const float2 &b, const float2 &c)
{
  return cross2(double2(b) - double2(a), double2(c) - double2(a));
}

/**
 * The columns (or rows) `c` of tiles holding the interval [lo, hi] within the slack: lo >= c - eps and
 * hi <= c + 1 + eps. At most two (a box on a tile edge); none for a box wider than a tile.
 */
static Vector<int64_t, 2> tile_spans(const float lo, const float hi)
{
  Vector<int64_t, 2> spans;
  const int64_t first = int64_t(std::ceil(double(hi) - 1.0 - TILE_EPS));
  const int64_t last = int64_t(std::floor(double(lo) + TILE_EPS));
  for (int64_t c = first; c <= last && spans.size() < 2; c++) {
    spans.append(c);
  }
  return spans;
}

static int64_t tile_key(const int64_t column, const int64_t row)
{
  return ((column + TILE_OFFSET) << 22) | (row + TILE_OFFSET);
}

/** Where the island lies: an allowed tile holding its whole box if there is one, else another UDIM tile holding it
 * (out of bounds, but its padding is still judged within that texture), else no tile (#NO_TILE: out of bounds, and
 * no texture to be too close in). */
static void place_in_tile(IslandStats &island, const Span<int> allowed)
{
  const Vector<int64_t, 2> columns = tile_spans(island.min.x, island.max.x);
  const Vector<int64_t, 2> rows = tile_spans(island.min.y, island.max.y);
  island.tile_key = NO_TILE;
  island.in_bounds = false;
  for (const int64_t column : columns) {
    for (const int64_t row : rows) {
      if (!(column >= 0 && column < 10 && row >= 0 && row < 100)) {
        continue;
      }
      if (allowed.contains(int(1001 + column + 10 * row))) {
        island.tile_key = tile_key(column, row);
        island.in_bounds = true;
        return;
      }
      if (island.tile_key == NO_TILE) {
        island.tile_key = tile_key(column, row);
      }
    }
  }
}

/**
 * The face's UV triangles, keeping its winding: a quad along a diagonal whose two triangles both wind like the quad
 * (or have no area), else along 0-2 (a crossed quad then has triangles of both windings: a fold); larger faces by
 * Blender's polygon fill told the face's winding.
 */
struct FillBuffers {
  /* A literal name: `__func__` is not defined in a default member initializer (MSVC C3187). */
  MemArena *arena = BLI_memarena_new(BLI_MEMARENA_STD_BUFSIZE, "FillBuffers");
  Heap *heap = BLI_heap_new_ex(BLI_POLYFILL_ALLOC_NGON_RESERVE);
  Vector<float2> co;
  Vector<uint3> idx;
  Vector<float2> ring;     /* A face's corners in canonical reading. */
  Vector<int> scratch;     /* #canonical_ring's. */
  ~FillBuffers()
  {
    BLI_memarena_free(arena);
    BLI_heap_free(heap, nullptr);
  }
};

static void split_face(const Span<float2> uvs,
                       const IndexRange face,
                       const double face_area2,
                       FillBuffers &buf,
                       const FunctionRef<void(int t, const float2 &, const float2 &, const float2 &)> add)
{
  if (face.size() == 3) {
    add(0, uvs[face[0]], uvs[face[1]], uvs[face[2]]);
    return;
  }
  const double sign = face_area2 < 0.0 ? -1.0 : 1.0;
  if (face.size() == 4) {
    const float2 &p0 = uvs[face[0]], &p1 = uvs[face[1]], &p2 = uvs[face[2]], &p3 = uvs[face[3]];
    auto keeps = [&](const double a, const double b) {
      return a * sign >= 0.0 && b * sign >= 0.0 && (a != 0.0 || b != 0.0);
    };
    if (!keeps(signed_area2(p0, p1, p2), signed_area2(p0, p2, p3)) &&
        keeps(signed_area2(p1, p2, p3), signed_area2(p1, p3, p0)))
    {
      add(0, p1, p2, p3);
      add(1, p1, p3, p0);
    }
    else {
      add(0, p0, p1, p2);
      add(1, p0, p2, p3);
    }
    return;
  }
  const int tri_len = int(face.size()) - 2;
  buf.co.resize(face.size());
  buf.idx.resize(tri_len);
  for (const int i : face.index_range()) {
    buf.co[i] = uvs[face[i]];
  }
  const float(*coords)[2] = reinterpret_cast<const float(*)[2]>(buf.co.data());
  uint(*indices)[3] = reinterpret_cast<uint(*)[3]>(buf.idx.data());
  /* Polyfill's sign: 1 for a clockwise ring, -1 for a counter-clockwise one. It walks a counter-clockwise ring
   * reversed, so its triangles wind clockwise either way: a counter-clockwise face's are turned back. */
  BLI_polyfill_calc_arena(coords, uint(face.size()), sign < 0.0 ? 1 : -1, indices, buf.arena);
  BLI_polyfill_beautify(coords, uint(face.size()), indices, buf.arena, buf.heap);
  for (const int t : IndexRange(tri_len)) {
    const int second = sign < 0.0 ? 1 : 2, third = sign < 0.0 ? 2 : 1;
    add(t, buf.co[indices[t][0]], buf.co[indices[t][second]], buf.co[indices[t][third]]);
  }
  BLI_memarena_clear(buf.arena);
  BLI_heap_clear(buf.heap, nullptr);
}

UVInspectResult uv_inspect(const Span<UVInspectMesh> meshes, const UVInspectParams &params)
{
  UVInspectResult result;
  auto stop = [&]() {
    if (cancelled(params.cancel)) {
      result.cancelled = true;
      return true;
    }
    return false;
  };
  if (stop()) {
    return result;
  }

  /* Global face numbering across meshes. */
  Array<int> mesh_face_start(meshes.size() + 1);
  mesh_face_start[0] = 0;
  for (const int m : meshes.index_range()) {
    mesh_face_start[m + 1] = mesh_face_start[m] + meshes[m].faces.size();
  }
  const int faces_num = mesh_face_start.last();
  Array<uint8_t> flags(faces_num, 0);
  Array<int> face_mesh(faces_num);
  for (const int m : meshes.index_range()) {
    face_mesh.as_mutable_span().slice(mesh_face_start[m], meshes[m].faces.size()).fill(m);
  }
  auto face_range = [&](const int global_face) -> IndexRange {
    const int m = face_mesh[global_face];
    return meshes[m].faces[global_face - mesh_face_start[m]];
  };
  auto face_uvs = [&](const int global_face) -> Span<float2> {
    return meshes[face_mesh[global_face]].uvs;
  };

  /* Faces taking part: not skipped. Of those, a face with a UV that is not finite is out of bounds and joins
   * nothing. */
  Array<bool> face_used(faces_num, false);
  Array<bool> face_valid(faces_num, false);
  /* A face whose UV ring touches itself: its own triangles can overlap each other (uv_inspect_overlap.cc). */
  Array<bool> face_nonsimple(faces_num, false);
  threading::parallel_for(IndexRange(faces_num), 4096, [&](const IndexRange range) {
    for (const int f : range) {
      if (((f - range.start()) & 255) == 0 && cancelled(params.cancel)) {
        return; /* Before each range's first face and every 256 after; checked right after the loop. */
      }
      const int m = face_mesh[f];
      const Span<bool> skip = meshes[m].face_skip;
      if (!skip.is_empty() && skip[f - mesh_face_start[m]]) {
        continue;
      }
      face_used[f] = true;
      const Span<float2> uvs = face_uvs(f);
      bool valid = face_range(f).size() >= 3;
      for (const int c : face_range(f)) {
        valid &= uv_valid(uvs[c]);
      }
      face_valid[f] = valid;
      if (!valid) {
        flags[f] |= UV_INSPECT_BOUNDS;
        continue;
      }
      face_nonsimple[f] = ring_touches_itself(uvs.slice(face_range(f)), params.cancel);
    }
  });
  if (stop()) {
    return result;
  }

  /* 1. Islands. The faces around each mesh edge are joined as comparing every pair would, so three faces on one edge
   * join exactly the pairs whose UVs match. A manifold edge's one pair is compared as its second corner is met (the
   * ordinary case, in face order); an edge reaching a third corner is joined afterwards by #join_edge_corners, which
   * groups equal UVs so an edge thousands of faces share stays near linear and cancellable (it compares its first pair
   * again, to the same effect). `corner_joined` marks corners whose edge continues into a UV-connected face;
   * `face_inexact` a join within the limit that is not exact. */
  DisjointSet<int> sets(faces_num);
  Array<bool> face_inexact(faces_num, false);
  Vector<Array<bool>> corner_joined(meshes.size());
  Vector<EdgeCorner> around;
  for (const int m : meshes.index_range()) {
    const UVInspectMesh &mesh = meshes[m];
    const int start = mesh_face_start[m];
    corner_joined[m] = Array<bool>(mesh.uvs.size(), false);
    Array<int> edge_head(mesh.edges_num, -1);
    Array<int> corner_next(mesh.uvs.size(), -1);
    Array<int> corner_face(mesh.uvs.size(), -1);
    bool any_crowded = false;
    for (const int f : mesh.faces.index_range()) {
      if ((++result.island_join_steps & 1023) == 0 && stop()) {
        return result; /* Counted per face met, skipped ones too. */
      }
      if (!face_valid[start + f]) {
        continue;
      }
      const IndexRange face = mesh.faces[f];
      for (const int i : face.index_range()) {
        if ((++result.island_join_steps & 1023) == 0 && stop()) {
          return result;
        }
        const int c = face[i];
        corner_face[c] = f;
        const int e = mesh.corner_edges[c];
        const int o = edge_head[e];
        corner_next[c] = o;
        edge_head[e] = c;
        if (o == -1) {
          continue;
        }
        if (corner_next[o] != -1) {
          any_crowded = true; /* A third corner or more: joined below. */
          continue;
        }
        /* The edge's second corner: its pair. */
        const int f_other = corner_face[o];
        const IndexRange face_other = mesh.faces[f_other];
        const int c_next = face[(i + 1) % face.size()];
        const int o_next = face_other[(o - face_other.first() + 1) % face_other.size()];
        const bool same_direction = mesh.corner_verts[o] == mesh.corner_verts[c];
        const float2 &a = mesh.uvs[o], &b = mesh.uvs[o_next];
        const float2 &ca = same_direction ? mesh.uvs[c] : mesh.uvs[c_next];
        const float2 &cb = same_direction ? mesh.uvs[c_next] : mesh.uvs[c];
        if (!uv_match(a, ca) || !uv_match(b, cb)) {
          continue;
        }
        sets.join(start + f, start + f_other);
        corner_joined[m][c] = true;
        corner_joined[m][o] = true;
        /* The clean-island proof needs each interior edge to cancel: matched exactly and walked the other way. */
        if (a != ca || b != cb || same_direction) {
          face_inexact[start + f] = true;
          face_inexact[start + f_other] = true;
        }
      }
    }
    /* The edges with three or more corners, found by a polled scan (nothing is stored per edge, so nothing grows). */
    for (const int e : IndexRange(any_crowded ? mesh.edges_num : 0)) {
      if ((++result.island_join_steps & 1023) == 0 && stop()) {
        return result;
      }
      if (edge_head[e] == -1 || corner_next[edge_head[e]] == -1 || corner_next[corner_next[edge_head[e]]] == -1) {
        continue;
      }
      int count = 0;
      for (int c = edge_head[e]; c != -1; c = corner_next[c]) {
        if ((++result.island_join_steps & 1023) == 0 && stop()) {
          return result;
        }
        count++;
      }
      around.clear();
      around.reserve(count); /* Empty, so nothing is moved; appending below never moves what was added. */
      for (int c = edge_head[e]; c != -1; c = corner_next[c]) {
        if ((++result.island_join_steps & 1023) == 0 && stop()) {
          return result;
        }
        const IndexRange face = mesh.faces[corner_face[c]];
        const int c_next = face[(c - face.first() + 1) % face.size()];
        const bool forward = mesh.corner_verts[c] < mesh.corner_verts[c_next];
        EdgeCorner corner;
        corner.face = corner_face[c];
        corner.lo = forward ? mesh.uvs[c] : mesh.uvs[c_next];
        corner.hi = forward ? mesh.uvs[c_next] : mesh.uvs[c];
        corner.forward = forward;
        around.append(corner);
      }
      const bool finished = join_edge_corners(
          around,
          UV_CONNECT_LIMIT,
          [&](const int face_a, const int face_b) { sets.join(start + face_a, start + face_b); },
          result.island_join_steps,
          params.cancel);
      if (!finished) {
        result.cancelled = true;
        return result;
      }
      /* An edge joined among three or more of its faces does not cancel in pairs either. */
      int joined = 0;
      for (const EdgeCorner &corner : around) {
        if ((++result.island_join_steps & 1023) == 0 && stop()) {
          return result;
        }
        joined += corner.joined ? 1 : 0;
        if (joined >= 3) {
          break;
        }
      }
      int k = 0;
      for (int c = edge_head[e]; c != -1; c = corner_next[c], k++) {
        if ((++result.island_join_steps & 1023) == 0 && stop()) {
          return result;
        }
        corner_joined[m][c] = around[k].joined;
        if (around[k].inexact || joined >= 3) {
          face_inexact[start + corner_face[c]] = true;
        }
      }
    }
  }
  Array<int> face_island(faces_num, -1);
  int islands_num = 0;
  {
    Array<int> root_island(faces_num, -1);
    for (const int f : IndexRange(faces_num)) {
      if ((f & 1023) == 1023 && stop()) {
        return result;
      }
      if (!face_valid[f]) {
        continue;
      }
      const int root = sets.find_root(f);
      if (root_island[root] == -1) {
        root_island[root] = islands_num++;
      }
      face_island[f] = root_island[root];
    }
  }
  if (stop()) {
    return result;
  }

  /* 2. Island statistics, flipped faces, tiles. */
  Array<IslandStats> islands(islands_num);
  Array<double> face_area2(faces_num, 0.0);
  for (const int f : IndexRange(faces_num)) {
    if ((f & 4095) == 4095 && stop()) {
      return result;
    }
    const int island_i = face_island[f];
    if (island_i == -1) {
      continue;
    }
    IslandStats &island = islands[island_i];
    const IndexRange face = face_range(f);
    const Span<float2> uvs = face_uvs(f);
    double2 first;
    double3 second;
    const double signed_area = face_moments(uvs, face, first, second);
    face_area2[f] = 2.0 * signed_area;
    if (signed_area < -0.5 * DEGENERATE_AREA2) {
      flags[f] |= UV_INSPECT_FLIPPED;
    }
    island.faces++;
    island.area += std::abs(signed_area);
    island.signed_area += signed_area;
    island.first_moment += first;
    island.second_moment += second;
    island.inexact |= face_inexact[f] || face_nonsimple[f];
    for (const int c : face) {
      island.min = math::min(island.min, uvs[c]);
      island.max = math::max(island.max, uvs[c]);
    }
  }
  Vector<int> allowed_tiles(params.tiles);
  if (allowed_tiles.is_empty()) {
    allowed_tiles.append(1001);
  }
  float2 layout_min(FLT_MAX), layout_max(-FLT_MAX);
  float max_abs_coord = 1.0f;
  for (const int island_i : islands.index_range()) {
    if ((island_i & 4095) == 4095 && stop()) {
      return result;
    }
    IslandStats &island = islands[island_i];
    if (island.area > 0.0) {
      island.centroid = island.first_moment / island.area;
    }
    else {
      island.centroid = (double2(island.min) + double2(island.max)) * 0.5;
    }
    const double2 c = island.centroid;
    island.central = double3(island.second_moment.x - island.area * c.x * c.x,
                             island.second_moment.y - island.area * c.y * c.y,
                             island.second_moment.z - island.area * c.x * c.y);
    place_in_tile(island, allowed_tiles);
    layout_min = math::min(layout_min, island.min);
    layout_max = math::max(layout_max, island.max);
    max_abs_coord = std::max({max_abs_coord, math::reduce_max(math::abs(island.min)),
                              math::reduce_max(math::abs(island.max))});
  }
  /* Overlaps and stacks are judged to a millionth of the layout's extent, whatever tile it is in; the separating
   * axis test adds the rounding of the coordinates along each axis it projects on (tri_tri_overlap). */
  const float extent = islands_num ? math::reduce_max(layout_max - layout_min) : 1.0f;
  const float tol = 1e-6f * std::max(1.0f, extent);
  /* Stacks are nominated within the layout's largest coordinate rounding (two float steps at it); each corner pair
   * is then compared within `tol`, or the rounding of that pair's own coordinates per axis (uv_inspect_stacks.cc). */
  const float stack_tol = std::max(tol, 2.0f * FLT_EPSILON * max_abs_coord);

  /* 3. Stacks, verified face by face. */
  if (stop()) {
    return result;
  }
  Array<int> island_face_offsets(islands_num + 1, 0);
  Array<int> island_faces;
  {
    for (const int f : IndexRange(faces_num)) {
      if (face_island[f] != -1) {
        island_face_offsets[face_island[f] + 1]++;
      }
    }
    for (const int i : IndexRange(islands_num)) {
      island_face_offsets[i + 1] += island_face_offsets[i];
    }
    island_faces.reinitialize(island_face_offsets.last());
    Array<int> fill(islands_num, 0);
    for (const int f : IndexRange(faces_num)) {
      if ((f & 4095) == 4095 && stop()) {
        return result;
      }
      if (face_island[f] != -1) {
        island_faces[island_face_offsets[face_island[f]] + fill[face_island[f]]++] = f;
      }
    }
  }
  Array<int> exact_of;
  Vector<int> signature_scratch;
  const Array<int> island_stack = find_stacks(
      islands,
      [&](const int island, Vector<float2> &r_uvs, Vector<int> &r_offsets) {
        for (int i = island_face_offsets[island]; i < island_face_offsets[island + 1]; i++) {
          if ((i & 1023) == 1023 && cancelled(params.cancel)) {
            break; /* Abandoned: the faces read so far stay consistent, and find_stacks stops. */
          }
          const int f = island_faces[i];
          r_offsets.append(int(r_uvs.size()));
          for (const int c : face_range(f)) {
            r_uvs.append(face_uvs(f)[c]);
          }
        }
      },
      [&](const int island) {
        /* The island's signature for exact copies (uv_inspect_stacks.cc): the sum of its faces' ring hashes. */
        uint64_t sum = 0;
        for (int i = island_face_offsets[island]; i < island_face_offsets[island + 1]; i++) {
          if ((i & 1023) == 1023 && cancelled(params.cancel)) {
            break; /* The analysis is abandoned: the value no longer matters. */
          }
          const int f = island_faces[i];
          sum += ring_hash(face_uvs(f).slice(face_range(f)), signature_scratch);
        }
        return sum;
      },
      tol,
      stack_tol,
      params.cancel,
      result.counts.stacked_islands,
      exact_of,
      result.stack_work_steps);
  if (stop()) {
    return result; /* The stacks may be partial: never read. */
  }
  Array<bool> stack_has_copies(islands_num, false);
  for (const int island : IndexRange(islands_num)) {
    if (island_stack[island] != -1 && island_stack[island] != island) {
      stack_has_copies[island_stack[island]] = true;
    }
  }
  /* An exact copy covers what its class representative covers: the overlap stage lets that one stand for it. */
  Array<int> island_group(islands_num);
  for (const int island : IndexRange(islands_num)) {
    island_group[island] = exact_of.is_empty() || exact_of[island] == -1 ? island : exact_of[island];
  }
  /* Islands of an exact class with copies are triangulated in their faces' canonical readings, so every copy splits
   * its faces exactly as its representative does (the overlap stage lets the representative's triangles stand for
   * the copies'), whatever corner each copy's faces start at. */
  Array<bool> canonical_tessellation(islands_num, false);
  for (const int island : IndexRange(islands_num)) {
    if (island_group[island] != island) {
      canonical_tessellation[island] = true;
      canonical_tessellation[island_group[island]] = true;
    }
  }
  for (const int f : IndexRange(faces_num)) {
    if (face_island[f] != -1 && !islands[face_island[f]].in_bounds) {
      flags[f] |= UV_INSPECT_BOUNDS;
    }
  }
  /* Each face of an exact copy paired with its own face of the class representative: an equal ring (same canonical
   * reading, compared as numbers, so signed zeros are equal), each representative face used once per copy. A copy
   * covers what its counterpart covers, so the overlap stage searches for the representative only and each copy face
   * takes its counterpart's overlap verdict (r14 review: copies repeated the searches; r15 review: verdicts must
   * follow the verified face pairing, not a triangle two faces can share). Padding shares verdicts by equal edge
   * instead (a copy's boundary can differ: a slit). -1: not a copy's face. */
  Array<int> face_counterpart(faces_num, -1);
  {
    struct RingKey {
      int group;
      Vector<float2> ring;
      bool operator==(const RingKey &other) const
      {
        return group == other.group && ring.as_span() == other.ring.as_span();
      }
      uint64_t hash() const
      {
        uint64_t h = get_default_hash(group, int64_t(ring.size()));
        for (const float2 &uv : ring) {
          h = h * 0x100000001B3ull ^ get_default_hash(uv.x + 0.0f, uv.y + 0.0f);
        }
        return h;
      }
    };
    Vector<int> scratch;
    auto key_of = [&](const int f, const int group) {
      const Span<float2> ring = face_uvs(f).slice(face_range(f));
      const CanonicalRing c = canonical_ring(ring, scratch);
      RingKey key{group, {}};
      key.ring.resize(ring.size());
      for (const int t : ring.index_range()) {
        key.ring[t] = canonical_at(ring, c, t) + float2(0.0f);
      }
      return key;
    };
    /* Per equal-ring bucket of a representative's faces: the faces, and how many the current copy has taken. */
    Map<RingKey, int> bucket_of;
    Vector<Vector<int>> buckets;
    Vector<int> taken, taken_by;
    for (const int island : IndexRange(islands_num)) {
      if ((island & 255) == 0 && cancelled(params.cancel)) {
        break;
      }
      if (island_group[island] != island || !canonical_tessellation[island]) {
        continue; /* Not the representative of a class with copies. */
      }
      for (int i = island_face_offsets[island]; i < island_face_offsets[island + 1]; i++) {
        if ((i & 4095) == 0 && cancelled(params.cancel)) {
          break;
        }
        const int f = island_faces[i];
        const int b = bucket_of.lookup_or_add_cb(key_of(f, island), [&]() {
          buckets.append({});
          taken.append(0);
          taken_by.append(-1);
          return int(buckets.size()) - 1;
        });
        buckets[b].append(f);
      }
    }
    for (const int island : IndexRange(islands_num)) {
      if ((island & 255) == 0 && cancelled(params.cancel)) {
        break;
      }
      if (island_group[island] == island) {
        continue;
      }
      for (int i = island_face_offsets[island]; i < island_face_offsets[island + 1]; i++) {
        if ((i & 4095) == 0 && cancelled(params.cancel)) {
          break;
        }
        const int f = island_faces[i];
        const int *b = bucket_of.lookup_ptr(key_of(f, island_group[island]));
        if (b == nullptr) {
          continue; /* Cannot happen for a verified copy; left alone, the face is searched for (below). */
        }
        if (taken_by[*b] != island) {
          taken_by[*b] = island;
          taken[*b] = 0;
        }
        if (taken[*b] < buckets[*b].size()) {
          face_counterpart[f] = buckets[*b][taken[*b]++];
        }
      }
    }
  }
  if (stop()) {
    return result;
  }

  /* 4. Triangles (winding kept), folds of a face onto itself, boundary segments. */
  Array<int> tri_offsets(faces_num + 1);
  tri_offsets[0] = 0;
  for (const int f : IndexRange(faces_num)) {
    const int len = face_island[f] == -1 ? 0 : int(face_range(f).size()) - 2;
    tri_offsets[f + 1] = tri_offsets[f] + len;
  }
  Array<UVTri> tris(tri_offsets.last());
  {
    threading::EnumerableThreadSpecific<FillBuffers> fill_buffers;
    threading::parallel_for(IndexRange(faces_num), 1024, [&](const IndexRange range) {
      FillBuffers &buf = fill_buffers.local();
      for (const int f : range) {
        if (((f - range.start()) & 255) == 0 && cancelled(params.cancel)) {
          return; /* Checked after the stage (the triangles are then never read). */
        }
        const int tri_start = tri_offsets[f];
        if (tri_offsets[f + 1] == tri_start) {
          continue;
        }
        auto add = [&](const int t, const float2 &a, const float2 &b, const float2 &c) {
          UVTri &tri = tris[tri_start + t];
          tri.co[0] = a;
          tri.co[1] = b;
          tri.co[2] = c;
          tri.face = f;
          const double area2 = signed_area2(a, b, c);
          tri.sign = std::abs(area2) <= DEGENERATE_AREA2 ? 0 : (area2 > 0.0 ? 1 : -1);
        };
        if (!canonical_tessellation[face_island[f]]) {
          split_face(face_uvs(f), face_range(f), face_area2[f], buf, add);
        }
        else {
          /* Split the canonical reading; one read backwards gives triangles of the other winding, turned back. */
          const Span<float2> ring = face_uvs(f).slice(face_range(f));
          const CanonicalRing c = canonical_ring(ring, buf.scratch);
          buf.ring.resize(ring.size());
          for (const int t : ring.index_range()) {
            buf.ring[t] = canonical_at(ring, c, t);
          }
          /* The split's sign from the canonical corners themselves, summed in canonical order: the source ring's
           * area, summed from another corner, can round to the other sign on a ring whose signed areas nearly cancel
           * (r8 review), and equal canonical rings must split identically. */
          double2 first_unused;
          double3 second_unused;
          const double canonical_area2 =
              2.0 * face_moments(buf.ring, buf.ring.index_range(), first_unused, second_unused);
          split_face(buf.ring,
                     buf.ring.index_range(),
                     canonical_area2,
                     buf,
                     [&](const int t, const float2 &a, const float2 &b, const float2 &cc) {
                       if (c.forward) {
                         add(t, a, b, cc);
                       }
                       else {
                         add(t, a, cc, b);
                       }
                     });
        }
        /* Triangles of both windings: the face may fold onto itself (its corners cross). Its own triangles are then
         * compared with each other, so the overlap predicate and its tolerance decide, as for any pair of faces. */
        bool positive = false, negative = false;
        for (int t = tri_start; t < tri_offsets[f + 1]; t++) {
          positive |= tris[t].sign > 0;
          negative |= tris[t].sign < 0;
        }
        if (positive && negative) {
          face_nonsimple[f] = true; /* One thread per face, before the probes start. */
        }
      }
    });
  }
  Vector<UVSegment> segments;
  if (stop()) {
    return result;
  }
  for (const int m : meshes.index_range()) {
    const UVInspectMesh &mesh = meshes[m];
    for (const int f : mesh.faces.index_range()) {
      if ((f & 4095) == 4095 && stop()) {
        return result;
      }
      const int gf = mesh_face_start[m] + f;
      if (face_island[gf] == -1) {
        continue;
      }
      const IndexRange face = mesh.faces[f];
      for (const int i : face.index_range()) {
        const int c = face[i];
        if (corner_joined[m][c]) {
          continue;
        }
        const int c_next = face[(i + 1) % face.size()];
        segments.append(
            {{mesh.uvs[c], mesh.uvs[c_next]}, gf, m, mesh.corner_verts[c], mesh.corner_verts[c_next]});
      }
    }
  }
  if (stop()) {
    return result;
  }

  /* 5. Overlap. */
  {
    OverlapInput input;
    input.face_island = face_island;
    input.island_stack = island_stack;
    input.island_group = island_group;
    input.islands = islands;
    input.tris = tris;
    input.segments = segments;
    input.connect_limit = UV_CONNECT_LIMIT;
    input.tol = tol;
    input.face_nonsimple = face_nonsimple;
    input.face_counterpart = face_counterpart;
    input.cancel = params.cancel;
    result.overlap_work_visits = find_overlaps(input, flags);
  }
  if (stop()) {
    return result;
  }

  /* 6. Padding between islands of the same tile. */
  {
    PaddingInput input;
    input.face_island = face_island;
    input.island_stack = island_stack;
    input.stack_has_copies = stack_has_copies;
    input.islands = islands;
    input.segments = segments;
    input.gap = params.gap;
    input.cancel = params.cancel;
    find_padding(input, flags);
  }
  if (stop()) {
    return result;
  }

  /* Counts. A face with a UV that is not finite counts as a face out of bounds of no island. */
  UVInspectCounts &counts = result.counts;
  counts.islands = islands_num;
  Array<uint8_t> island_flags(islands_num, 0);
  for (const int f : IndexRange(faces_num)) {
    if ((f & 4095) == 4095 && stop()) {
      return result;
    }
    if (!face_used[f]) {
      continue;
    }
    const uint8_t bits = flags[f];
    counts.faces++;
    if (face_island[f] != -1) {
      island_flags[face_island[f]] |= bits;
    }
    counts.overlap_faces += (bits & UV_INSPECT_OVERLAP) ? 1 : 0;
    counts.padding_faces += (bits & UV_INSPECT_PADDING) ? 1 : 0;
    counts.flipped_faces += (bits & UV_INSPECT_FLIPPED) ? 1 : 0;
    counts.bounds_faces += (bits & UV_INSPECT_BOUNDS) ? 1 : 0;
  }
  for (const uint8_t bits : island_flags) {
    counts.overlap_islands += (bits & UV_INSPECT_OVERLAP) ? 1 : 0;
    counts.padding_islands += (bits & UV_INSPECT_PADDING) ? 1 : 0;
    counts.flipped_islands += (bits & UV_INSPECT_FLIPPED) ? 1 : 0;
    counts.bounds_islands += (bits & UV_INSPECT_BOUNDS) ? 1 : 0;
  }

  result.face_flags.resize(meshes.size());
  for (const int m : meshes.index_range()) {
    result.face_flags[m] = Array<uint8_t>(flags.as_span().slice(mesh_face_start[m], meshes[m].faces.size()));
  }
  if (params.want_triangles) {
    /* Counted first, so the list is made once (growing it moved millions of triangles again and again); both
     * passes check for a cancel, as the editor's close waits for this worker. */
    int64_t flagged = 0;
    for (const int64_t t : tris.index_range()) {
      if ((t & 4095) == 4095 && stop()) {
        return result;
      }
      flagged += flags[tris[t].face] != 0 ? 1 : 0;
    }
    result.triangles.reserve(flagged);
    for (const int64_t t : tris.index_range()) {
      if ((t & 4095) == 4095 && stop()) {
        return result;
      }
      const UVTri &tri = tris[t];
      if (flags[tri.face] != 0) {
        const int m = face_mesh[tri.face];
        result.triangles.append({{tri.co[0], tri.co[1], tri.co[2]}, m, tri.face - mesh_face_start[m]});
      }
    }
  }
  return result;
}

}  // namespace blender::geometry
