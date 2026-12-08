/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bmesh
 *
 * The bevel finder, shared by `bmesh_bevel_edit_detect.cc` (rings, stretches, strips) and
 * `bmesh_bevel_edit_regions.cc` (flat regions behind supports, corner patches, short groups).
 */

#include <array>
#include <cmath>
#include <cstdint>

#include "BLI_map.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_vector.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit.hh"

namespace blender::bmesh::bevel_edit {

/** A ring longer than this is left out (a dense revolved surface), and counted. */
inline constexpr int RING_CAP = 4096;

/** Perpendicular distance from `p` to the line through `e`. */
inline float dist_to_edge_line(const float p[3], const BMEdge *e)
{
  return std::sqrt(dist_squared_to_line_v3(p, e->v1->co, e->v2->co));
}

/** Width of quad `f` across from edge `a` to its opposite `b`. */
inline float quad_width(const BMEdge *a, const BMEdge *b)
{
  float mid_a[3], mid_b[3];
  mid_v3_v3v3(mid_a, a->v1->co, a->v2->co);
  mid_v3_v3v3(mid_b, b->v1->co, b->v2->co);
  return 0.5f * (dist_to_edge_line(mid_b, a) + dist_to_edge_line(mid_a, b));
}

struct EdgeInfo {
  float angle = 0.0f; /* Signed: positive where the surface turns outward (convex). */
  bool manifold = false;
  bool flat = true;
};

struct Ring {
  /** Faces in order. #edges[k] joins #faces[k] and #faces[k + 1] (and the last joins the first
   * when the ring is closed). */
  Vector<BMFace *> faces;
  Vector<BMEdge *> edges;
  /** Per face: its width across (quads), or 0 for a polygon (never part of a strip). */
  Vector<float> widths;
  /** Per face: the loop of the edge it was entered by (quads only), to find its rungs. */
  Vector<BMLoop *> entry_loops;
  bool closed = false;
};

/** A line, as a direction and its point nearest the origin, both quantized (#Detector::line_of). */
struct LineKey {
  std::array<int64_t, 6> values;
  uint64_t hash() const
  {
    uint64_t h = 0;
    for (const int64_t v : values) {
      h = h * 1000003u ^ uint64_t(v);
    }
    return h;
  }
  friend bool operator==(const LineKey &a, const LineKey &b)
  {
    return a.values == b.values;
  }
};

class Detector {
 public:
  Detector(BMesh *bm, const DetectParams &params) : bm_(bm), params_(params) {}

  Detection run();

 private:
  BMesh *bm_;
  const DetectParams &params_;
  Vector<EdgeInfo> edges_;
  Vector<bool> edge_walked_;
  /** Per face: the entry loop of the stretch that claimed it, or null. */
  Vector<BMLoop *> strip_entry_;
  Vector<int> strip_segments_;
  Vector<float> strip_turn_;
  /** Per strip face: its stretch (an index into #claims_) and the stretch's width across. */
  Vector<int> strip_claim_;
  Vector<float> strip_span_;
  /** Per face: its flat region (faces joined over flat edges), as a root index, and per region
   * its vertices (filled the first time a support in it is measured). */
  Vector<int> flat_region_;
  Map<int, Vector<BMVert *>> region_verts_;
  Vector<int> region_faces_start_, region_faces_;
  /** Per edge: its line (collinear edges share one), or -1 until first asked. */
  Vector<int> edge_line_;
  Map<LineKey, int> line_ids_;
  float quantum_ = 1e-6f;
  /** Per (region, line): how far the region was found to reach from the line, and whether every
   * vertex was read (else it reaches at least that far). */
  struct Reach {
    float distance = 0.0f;
    bool complete = false;
  };
  Map<std::pair<int, int>, Reach> reach_cache_;
  struct Claim {
    Vector<BMFace *> faces;
    BMFace *before = nullptr, *after = nullptr;
  };
  Vector<Claim> claims_;

  /** A ring starts at an edge that turns... */
  bool crossable(const BMEdge *e) const
  {
    const EdgeInfo &info = edges_[BM_elem_index_get(e)];
    return info.manifold && !info.flat;
  }
  /** ...and crosses flat edges too: a chamfer cut into several segments lies in one plane. */
  bool walkable(const BMEdge *e) const
  {
    return edges_[BM_elem_index_get(e)].manifold;
  }
  bool flat(const BMEdge *e) const
  {
    return edges_[BM_elem_index_get(e)].flat;
  }
  float angle(const BMEdge *e) const
  {
    return edges_[BM_elem_index_get(e)].angle;
  }

  void walk(BMLoop *l, Vector<BMFace *> &faces, Vector<BMEdge *> &edges, Vector<BMLoop *> &entry,
            BMEdge *seed, bool &closed);
  void mark_walked(BMLoop *l, const BMEdge *seed);
  Ring trace(BMEdge *seed);
  void find_flat_regions();
  int line_of(BMEdge *e);
  bool support_reaches(BMFace *f, BMEdge *rail, float need);
  /** False when the ring exhausted its stretch search budget before making any claims. */
  bool claim_stretches(const Ring &ring);
  void find_corner_patches(Detection &result, const Vector<bool> &is_rung);
  void drop_short_groups(Detection &result);
};

}  // namespace blender::bmesh::bevel_edit
