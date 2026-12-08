/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup geo
 *
 * Shared pieces of the UV inspection (uv_inspect.cc, uv_inspect_overlap.cc).
 */

#include <algorithm>
#include <atomic>
#include <utility>
#include <cfloat>

#include "BLI_array.hh"
#include "BLI_function_ref.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_math_vector.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "atomic_ops.h"

namespace blender::geometry::uv_inspect_intern {

/** Triangles whose doubled UV area is below this have no interior and never overlap. */
inline constexpr double DEGENERATE_AREA2 = 1e-14;

struct IslandStats {
  int faces = 0;
  double area = 0.0;        /* Unsigned. */
  double signed_area = 0.0; /* Its sign is the island's orientation. */
  double2 first_moment = double2(0.0);
  /* Second moments about the origin: x^2, y^2, xy (area weighted, unsigned). */
  double3 second_moment = double3(0.0);
  float2 min = float2(FLT_MAX);
  float2 max = float2(-FLT_MAX);
  /* Derived. */
  double2 centroid = double2(0.0);
  double3 central = double3(0.0);
  /** The tile the island lies in, as one comparable key (islands in different tiles are in different textures): an
   * allowed UDIM tile holding its whole box (within the slack) if there is one, else another UDIM tile holding it
   * (out of bounds), else #NO_TILE (in no texture). */
  int64_t tile_key = 0;
  bool in_bounds = true;
  /** Some edge joined within the connect limit but not exactly: its interior edges need not cancel, so the clean
   * island argument does not hold (uv_inspect_overlap.cc). */
  bool inexact = false;
};

struct UVTri {
  float2 co[3];
  int face; /* Global face index. */
  /* +1 counter-clockwise, -1 clockwise, 0 degenerate (no interior). */
  int8_t sign;
};

/** A boundary edge of an island (no UV-connected face across it), in its face's corner order. */
struct UVSegment {
  float2 co[2];
  int face; /* Global face index. */
  int mesh;
  int v0, v1; /* Mesh vertices at co[0], co[1]. */
};

/** A one-leaf tree an element is moved into to query a main tree (#BLI_bvhtree_overlap_ex). */
struct ProbeTree {
  BVHTree *tree = nullptr;
  explicit ProbeTree(const float epsilon)
  {
    tree = BLI_bvhtree_new(1, epsilon, 4, 6);
    const float co[3][3] = {{0.0f}};
    BLI_bvhtree_insert(tree, 0, co[0], 3);
    BLI_bvhtree_balance(tree);
  }
  ProbeTree(ProbeTree &&other) noexcept : tree(other.tree)
  {
    other.tree = nullptr;
  }
  ProbeTree(const ProbeTree &) = delete;
  ProbeTree &operator=(const ProbeTree &) = delete;
  ProbeTree &operator=(ProbeTree &&) = delete;
  ~ProbeTree()
  {
    if (tree) {
      BLI_bvhtree_free(tree);
    }
  }
  void move(const float2 *co, const int num)
  {
    float co3[3][3];
    for (int i = 0; i < num; i++) {
      co3[i][0] = co[i].x;
      co3[i][1] = co[i].y;
      co3[i][2] = 0.0f;
    }
    BLI_bvhtree_update_node(tree, 0, co3[0], nullptr, num);
    BLI_bvhtree_update_tree(tree);
  }
};

/** Insert 2D points as a BVH leaf. */
inline void bvh_insert_2d(BVHTree *tree, const int index, const float2 *co, const int num)
{
  float co3[3][3];
  for (int i = 0; i < num; i++) {
    co3[i][0] = co[i].x;
    co3[i][1] = co[i].y;
    co3[i][2] = 0.0f;
  }
  BLI_bvhtree_insert(tree, index, co3[0], num);
}

inline float orient(const float2 &a, const float2 &b, const float2 &c)
{
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}

float dist_sq_segment_segment(const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1);
/** Whether two segments come closer than `gap` (strictly), decided exactly on the float inputs and independent of
 * the order of the endpoints or of the segments (uv_inspect_segments.cc). Crossing segments are at distance 0. */
bool segments_closer_than(const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1, float gap);
bool tri_tri_overlap(const float2 a[3], const float2 b[3], float tol);

/** A ring's canonical reading (uv_inspect_stacks.cc): the least of its least forward and least backward rotations
 * (signed zeros equal). Equal rings (any start, either direction) read the same corner sequence. */
struct CanonicalRing {
  int start = 0;
  bool forward = true;
};

/** The corner of `ring` read `t`-th in its canonical reading `c`. */
inline int canonical_index(const int n, const CanonicalRing &c, const int t)
{
  const int r = (c.start + t) % n;
  return c.forward ? r : (r == 0 ? 0 : n - r);
}

inline const float2 &canonical_at(const Span<float2> ring, const CanonicalRing &c, const int t)
{
  return ring[canonical_index(int(ring.size()), c, t)];
}

/** Booth's least rotation in both directions, linear in the ring; `scratch` is reused. */
CanonicalRing canonical_ring(Span<float2> ring, Vector<int> &scratch);

/** A hash of a UV ring's canonical reading: equal rings hash equally, different walks over the same corners read
 * differently. An island's signature is the sum over its faces, independent of their order too. */
uint64_t ring_hash(Span<float2> ring, Vector<int> &scratch);

/** #IslandStats::tile_key of an island in no UDIM tile: never too close to anything. */
inline constexpr int64_t NO_TILE = -1;

inline bool cancelled(const std::atomic<bool> *cancel)
{
  return cancel != nullptr && cancel->load(std::memory_order_relaxed);
}

/**
 * Stable bottom-up merge sort of `items` by `less`, calling `step` once per element moved (and per element copied
 * back), so the work between polls is bounded whatever the input. False as soon as `step` returns false (`items` is
 * then in no particular order).
 */
template<typename Less, typename Step> bool sort_polled(MutableSpan<int> items, const Less &less, const Step &step)
{
  const int64_t n = items.size();
  Array<int> buffer(n);
  MutableSpan<int> src = items, dst = buffer;
  for (int64_t width = 1; width < n; width *= 2) {
    for (int64_t lo = 0; lo < n; lo += 2 * width) {
      const int64_t mid = std::min(lo + width, n), hi = std::min(lo + 2 * width, n);
      int64_t i = lo, j = mid;
      for (int64_t k = lo; k < hi; k++) {
        if (!step()) {
          return false;
        }
        dst[k] = (j >= hi || (i < mid && !less(src[j], src[i]))) ? src[i++] : src[j++];
      }
    }
    std::swap(src, dst);
  }
  if (src.data() != items.data()) {
    for (const int64_t k : items.index_range()) {
      if (!step()) {
        return false;
      }
      items[k] = src[k];
    }
  }
  return true;
}

/** One face's corner on a mesh edge, for joining the faces around that edge (uv_inspect_edges.cc). */
struct EdgeCorner {
  int face;
  /** The corner's UVs at the edge's lower and higher vertex (the same vertices for every corner of the edge). */
  float2 lo, hi;
  /** The corner walks the edge from its lower vertex to its higher one. */
  bool forward;
  /* Out: joined to some other face across the edge; joined within the limit but not exactly (UVs differ, or the
   * faces walk the edge the same way, so the edge does not cancel in pairs). */
  bool joined = false;
  bool inexact = false;
};

/**
 * Join the faces around one mesh edge as comparing every pair would: two corners join when their UVs at each end
 * lie within `limit` per axis, exactly when they are equal and walk the edge opposite ways. Past 16 corners, those
 * with equal UVs are sorted into groups and only groups whose two ends lie in neighbouring cells of a grid twice
 * `limit` wide are compared (found by binary search, no hashing), so the work is O(k log k) for an edge k faces share
 * unless many distinct UVs crowd one cell on both ends. `r_steps` counts every pass's work (the sorts element by
 * element), and `cancel` is polled every 1024 steps. False when cancelled (the flags are then partial).
 */
bool join_edge_corners(MutableSpan<EdgeCorner> corners,
                       float limit,
                       FunctionRef<void(int face_a, int face_b)> join,
                       uint64_t &r_steps,
                       const std::atomic<bool> *cancel);

/**
 * Stacks (uv_inspect_stacks.cc): per island, the island that represents its stack (itself when alone). Candidates
 * share face count, area, centroid and box within `nominate_tol`; a candidate joins a representative's stack only if
 * their faces coincide face by face (each face's UV ring paired with a face of the other of the same corner count
 * whose box lies in the neighbouring cells, matched from any start in either direction) within half of `tol` per
 * axis, or half the coordinates' own rounding if more. Each island is compared with representatives only, so no
 * chain of near copies drifts, and any two members of one stack lie within `tol` of each other. Exact classes (rings equal corner for corner, compared numerically so signed zeros are equal) form first and
 * join stacks whole; `r_exact_of` is each island's class representative. Comparisons and the stage have work budgets:
 * past one, islands not yet verified stay alone (their overlaps are reported).
 */
Array<int> find_stacks(Span<IslandStats> islands,
                       FunctionRef<void(int island, Vector<float2> &r_uvs, Vector<int> &r_offsets)> island_faces,
                       FunctionRef<uint64_t(int island)> island_signature,
                       float tol,
                       float nominate_tol,
                       const std::atomic<bool> *cancel,
                       int &r_stacked,
                       Array<int> &r_exact_of,
                       uint64_t &r_steps);

/** Everything the padding stage reads (uv_inspect_padding.cc); it writes #UV_INSPECT_PADDING bits. */
struct PaddingInput {
  Span<int> face_island;
  Span<int> island_stack;
  /** Per stack representative: whether its stack has copies (only then can two islands' edges coincide). */
  Span<bool> stack_has_copies;
  Span<IslandStats> islands;
  Span<UVSegment> segments;
  float gap;
  const std::atomic<bool> *cancel;
};

void find_padding(const PaddingInput &input, MutableSpan<uint8_t> flags);

/** Everything the overlap stage reads; it writes #UV_INSPECT_OVERLAP bits into `flags`. */
struct OverlapInput {
  Span<int> face_island;
  Span<int> island_stack; /* Stack representative per island: pairs within a stack are never overlaps. */
  /** The island whose geometry stands for it in the boundary and box stages: its representative for an exact copy
   * (same rings), else itself (a near copy can overlap a third island where its representative does not). */
  Span<int> island_group;
  Span<IslandStats> islands;
  Span<UVTri> tris;
  Span<UVSegment> segments;
  /** Matching UVs (Blender's connect limit), for telling loop neighbours apart. */
  float connect_limit;
  /** Overlaps thinner than this (UV units) do not count. */
  float tol;
  /** Faces whose UV ring touches itself (uv_inspect.cc, ring_touches_itself): their own triangles are compared. */
  Span<bool> face_nonsimple;
  /** Per face: its exact copy's counterpart face of the class representative (uv_inspect.cc), or -1 (not a copy's
   * face). A copy face is not searched for; it takes its counterpart's overlap verdict. */
  Span<int> face_counterpart;
  const std::atomic<bool> *cancel;
};

/** Returns the tree visits made (#UVInspectResult::overlap_work_visits). */
uint64_t find_overlaps(const OverlapInput &input, MutableSpan<uint8_t> flags);

inline void flag_set(MutableSpan<uint8_t> flags, const int f, const uint8_t bit)
{
  atomic_fetch_and_or_uint8(&flags[f], bit);
}

inline bool flag_test(MutableSpan<uint8_t> flags, const int f, const uint8_t bit)
{
  /* A stale read only costs a redundant probe. */
  return (atomic_fetch_and_or_uint8(&flags[f], 0) & bit) != 0;
}

}  // namespace blender::geometry::uv_inspect_intern
