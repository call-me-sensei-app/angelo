/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bmesh
 *
 * Shared between the bevel-edit sources only.
 */

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_span.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit.hh"

namespace blender::bmesh::bevel_edit {

/** CustomData gives the new layer a unique name and inserts it last among layers of its type.
 * The type-relative index survives appending other scratch layers until we free it ourselves. */
inline int add_scratch_layer(BMesh *bm, CustomData *data, eCustomDataType type, StringRef name)
{
  const int layer = CustomData_number_of_layers(data, type);
  BM_data_layer_add_named(bm, data, type, name);
  return layer;
}

/** One cross-section of a strip, or one corner patch, collapsing to one vertex (#unbevel). */
struct Cluster {
  Vector<BMVert *> verts;
  float co[3] = {0.0f, 0.0f, 0.0f};
  bool corner = false;
  bool solved = false;
  float plane_error = 0.0f;
  /** Distinct support planes (coplanar faces count once): two along a strip, three or
   * more at a corner or a strip's end, however finely the supports are cut into faces. */
  int support_planes = 0;
};

/** The minimum angle between supports that can determine a restored edge. */
constexpr float support_angle = 0.0174533f;

/** Uniform prisms at .35/.50/.75 read about .006/.014/.024 widths off at their ends
 * (bevel_edit.rst). Admit that scatter in the diagonal intercept (profile fit and As Now's round
 * trip, `bmesh_bevel_edit_verify.cc`). */
constexpr float corner_scatter = 0.025f;

struct SupportPlane {
  std::array<float, 3> normal;
  /** Offset in the frame of the cluster's centre. */
  float offset;
};

/** Count the distinct supports, or return -1 if the grouping is ambiguous. */
int count_support_planes(Span<SupportPlane> planes, float diameter, float flat_angle);
Refusal solve_cluster(Cluster &cluster, const Set<BMFace *> &bevel_faces, float flat_angle);

/* `bmesh_bevel_edit_groups.cc` */

/**
 * Keep only the bevel groups (strips joined through corner patches) the person picked: in face
 * select mode a selected strip or corner face, otherwise a selected edge of one (rails count, so
 * clicking the edge where a bevel meets a face picks that bevel).
 */
void keep_selected(BMesh *bm, Detection &detection);

/**
 * Drop the bevel groups that would change a hidden element: a hidden bevel face, or hidden
 * geometry incident to any moving vertex (the supports move with them). Counted in
 * #Detection::groups_hidden.
 */
void drop_hidden(BMesh *bm, Detection &detection);

/** A hidden vertex, edge or face affected by moving `vert`. Includes loose edges. */
bool vert_touches_hidden(BMVert *vert);

/* `bmesh_bevel_edit_pairs.cc` */

/**
 * Join pairs of triangles that read as one bevel quad (#DetectParams::pair_triangles), only where
 * joining loses nothing: both halves have the same face data and flags, the diagonal has none of
 * its own, and the corner data (UVs, colors) runs on across it. The two diagonal corners are
 * marked in a loop layer so #split_pairs can restore them. Returns the layer and the number joined.
 */
struct TrianglePairs {
  int layer = -1;
  int count = 0;
};
TrianglePairs pair_triangles(BMesh *bm, float flat_angle, bool skip_hidden);

bool paired_diagonal_selected(BMFace *face, int marker);

/** Map the copy's matched faces to the original mesh without joining any original triangles. */
Vector<BMFace *> original_bevel_faces(BMesh *bm, const BMesh *copy, const Detection &found);

/** Split owned pairs outside `keep`. Release the marker when pairing is finished. */
void split_pairs_except(BMesh *bm, int layer, const Set<BMFace *> &keep, bool finished);

/** Prepare the sharp mesh, with the Rebuild policy applied before any weld
 * (`bmesh_bevel_edit.cc`). */
UnbevelResult unbevel_for_rebuild(BMesh *bm,
                                 const Detection &detection,
                                 const RebevelParams &params,
                                 BMesh *paired,
                                 float flat_angle);

/* `bmesh_bevel_edit_profile.cc` */

/** A point in the rails/corner frame, and the metric of the two axes in mesh units. */
struct ProfileSample {
  float x, y;
  float uu, uv, vv;
  float plane_distance_squared;
};

/** Superellipse profile parameter (Blender's bevel `profile`) through a point with coordinates
 * `a`, `b` in the profile's frame (see #unbevel); -1 when the point cannot be on one. */
float profile_from_point(float a, float b);

/**
 * Profile samples from one cross-section: rails `a`, `b`, the restored corner `c`, and the inner
 * vertices between them.
 */
void collect_profile_samples(const float a[3],
                             const float b[3],
                             const float c[3],
                             Span<BMVert *> inner,
                             Vector<float> &r_readings,
                             Vector<ProfileSample> *r_interior);

/** Minimize the worst excess over an individual interior fit, within the bounds from
 * `corner_intercepts`. Return -1 when no admitted profile fits. */
float fit_shared_profile(Span<Span<ProfileSample>> samples, Span<float> corner_intercepts = {});

/** Set the chosen profile before welding, or refuse the group if its settings are incompatible. */
int choose_rebuild_settings(MutableSpan<Strip> strips,
                            Span<int> strip_groups,
                            Span<Vector<ProfileSample>> interior,
                            const RebevelParams &params,
                            Set<int> &refused);

/** A support corner's new UV in one layer, where its vertex moves to a restored edge. */
struct UvUpdate {
  BMLoop *loop;
  int offset;
  float uv[2];
};

/**
 * New UVs for the support faces' corners that move to a restored edge or corner, fitted on the
 * positions before anything moves.
 */
void plan_support_uvs(BMesh *bm,
                      const Vector<Cluster> &clusters,
                      const Set<int> &moving,
                      const Set<BMFace *> &bevel_faces,
                      const Map<BMVert *, int> &cluster_of_vert,
                      Vector<UvUpdate> &r_updates);

/* `bmesh_bevel_edit_attributes.cc` */

struct WeldEdgeData {
  BMVert *a;
  BMVert *b;
  float crease = 0.0f;
  bool seam = false;
  bool sharp = false;
};

/** Merge weights onto the surviving vertices and record the data of converging support edges. */
Vector<WeldEdgeData> merge_weld_attributes(BMesh *bm,
                                          Span<Cluster> clusters,
                                          const Map<BMVert *, int> &moving,
                                          const Set<BMFace *> &bevel_faces);
void apply_weld_edge_data(BMesh *bm, Span<WeldEdgeData> data);

}  // namespace blender::bmesh::bevel_edit
