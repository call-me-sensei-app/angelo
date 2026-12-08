/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 *
 * One Edit Bevels edit on one mesh (`doc/angelo/bevel_edit.rst`) and how far it moved the surface;
 * its facts are written by `editmesh_bevel_edit_facts.cc`.
 */

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <memory>
#include <optional>
#include <utility>

#include "DNA_object_types.h"

#include "BLI_math_geom_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_time.hh"

#include "BLT_translation.hh"

#include "BKE_customdata.hh"
#include "BKE_idprop.hh"
#include "BKE_report.hh"

#include "DEG_depsgraph.hh"

#include "ED_mesh.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Deviation from the surface before the edit
 * \{ */

SurfaceBefore::SurfaceBefore(BMesh *bm)
{
  float min[3], max[3];
  INIT_MINMAX(min, max);
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    BMLoop *l_first = BM_FACE_FIRST_LOOP(f);
    /* A fan per face: exact for the planar faces bevels make, close for others. */
    for (BMLoop *l = l_first->next; l->next != l_first; l = l->next) {
      triangles.append(float3(l_first->v->co));
      triangles.append(float3(l->v->co));
      triangles.append(float3(l->next->v->co));
    }
  }
  for (const float3 &co : triangles) {
    minmax_v3v3_v3(min, max, co);
  }
  diagonal = triangles.is_empty() ? 0.0f : len_v3v3(min, max);
  const int count = triangles.size() / 3;
  tree = BLI_bvhtree_new(std::max(count, 1), 0.0f, 4, 6);
  for (int i = 0; i < count; i++) {
    BLI_bvhtree_insert(tree, i, &triangles[3 * i].x, 3);
  }
  BLI_bvhtree_balance(tree);
}

SurfaceBefore::~SurfaceBefore()
{
  BLI_bvhtree_free(tree);
}

static void surface_nearest_cb(void *userdata, int index, const float co[3], BVHTreeNearest *nearest)
{
  const SurfaceBefore *self = static_cast<const SurfaceBefore *>(userdata);
  float closest[3];
  closest_on_tri_to_point_v3(closest,
                             co,
                             self->triangles[3 * index],
                             self->triangles[3 * index + 1],
                             self->triangles[3 * index + 2]);
  const float d = len_squared_v3v3(co, closest);
  if (d < nearest->dist_sq) {
    nearest->index = index;
    nearest->dist_sq = d;
    copy_v3_v3(nearest->co, closest);
  }
}

float SurfaceBefore::max_deviation_of_size(BMesh *bm) const
{
  if (triangles.is_empty() || diagonal <= 0.0f) {
    return 0.0f;
  }
  float worst = 0.0f;
  BMIter iter;
  BMVert *v;
  BM_ITER_MESH (v, &iter, bm, BM_VERTS_OF_MESH) {
    if (!BM_vert_face_check(v)) {
      continue; /* Loose geometry has no corresponding point on the old surface. */
    }
    BVHTreeNearest nearest;
    nearest.index = -1;
    nearest.dist_sq = FLT_MAX;
    BLI_bvhtree_find_nearest(tree,
                             v->co,
                             &nearest,
                             surface_nearest_cb,
                             const_cast<void *>(static_cast<const void *>(this)));
    if (nearest.index != -1) {
      worst = std::max(worst, std::sqrt(nearest.dist_sq));
    }
  }
  return worst / diagonal;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name One edit on one mesh
 * \{ */

/** The bounding-box diagonal of the faces' corners (what #SurfaceBefore measures), without its
 * triangles: MEASURE reads the size and never the deviation. */
static float faces_diagonal(BMesh *bm)
{
  float min[3], max[3];
  INIT_MINMAX(min, max);
  bool any = false;
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    BMLoop *l_first = BM_FACE_FIRST_LOOP(f);
    BMLoop *l = l_first;
    do {
      minmax_v3v3_v3(min, max, l->v->co);
      any = true;
    } while ((l = l->next) != l_first);
  }
  return any ? len_v3v3(min, max) : 0.0f;
}

/** Over the measured strips: the mean width, the median segments and profile, and their ranges. */
static void measure_strips(const Vector<be::Strip> &strips, EditFacts &facts)
{
  float width_sum = 0.0f;
  int width_count = 0;
  Vector<int> segments;
  Vector<float> profiles;
  for (const be::Strip &strip : strips) {
    if (strip.width > 0.0f) {
      facts.width_min = width_count ? std::min(facts.width_min, strip.width) : strip.width;
      facts.width_max = std::max(facts.width_max, strip.width);
      width_sum += strip.width;
      width_count++;
    }
    segments.append(strip.segments);
    if (strip.profile >= 0.0f) {
      profiles.append(strip.profile);
    }
  }
  std::sort(segments.begin(), segments.end());
  std::sort(profiles.begin(), profiles.end());
  facts.mean_width = width_count ? width_sum / float(width_count) : 0.0f;
  if (!segments.is_empty()) {
    facts.segments = segments[segments.size() / 2];
    facts.segments_min = segments.first();
    facts.segments_max = segments.last();
  }
  if (!profiles.is_empty()) {
    facts.profile = profiles[profiles.size() / 2];
    facts.profile_min = profiles.first();
    facts.profile_max = profiles.last();
  }
}

static void finish_facts(EditFacts &facts,
                         BMesh *bm,
                         const SurfaceBefore &surface,
                         const bool measure_deviation,
                         const double start)
{
  if (measure_deviation && facts.changed()) {
    facts.deviation_of_size = surface.max_deviation_of_size(bm);
  }
  facts.size = surface.diagonal;
  facts.milliseconds = (BLI_time_now_seconds() - start) * 1000.0;
}

EditFacts run_edit(BMesh *bm,
                   const be::DetectParams &detect,
                   const int action,
                   const be::RebevelParams &rebevel,
                   const bool mark_sharp,
                   const bool select,
                   const float soften_angle,
                   const SurfaceBefore *before)
{
  const double start = BLI_time_now_seconds();
  EditFacts facts;
  facts.action = action;
  const int faces_before = bm->totface;
  const int non_manifold_before = be::count_non_manifold_edges(bm);
  auto record_topology = [&](BMesh *result) {
    be::UnbevelResult &u = facts.rebevel.unbevel;
    u.faces_before = faces_before;
    u.faces_after = facts.changed() ? result->totface : faces_before;
    u.non_manifold_before = non_manifold_before;
    u.non_manifold_after = facts.changed() ? be::count_non_manifold_edges(result) : non_manifold_before;
  };
  if (action == BEVEL_EDIT_MEASURE) {
    /* On a copy: measuring removes the bevels to read them; the mesh itself never changes. */
    BMesh *copy = BM_mesh_copy(bm);
    BM_mesh_normals_update(copy);
    const be::Detection found = be::detect(copy, detect);
    facts.groups_hidden = found.groups_hidden;
    be::UnbevelParams params;
    params.mark_sharp = false;
    facts.rebevel.unbevel = be::unbevel(copy, found, params, nullptr, detect.flat_angle);
    facts.rebevel.unbevel.sharp_edges.clear();
    facts.rebevel.unbevel.sharp_edge_strip.clear();
    measure_strips(facts.rebevel.unbevel.measured, facts);
    facts.size = before ? before->diagonal : faces_diagonal(bm);
    BM_mesh_free(copy);
    record_topology(bm);
    facts.milliseconds = (BLI_time_now_seconds() - start) * 1000.0;
    return facts;
  }
  /* The drag keeps the surface it started from; one edit reads it here. */
  std::optional<SurfaceBefore> own_surface;
  if (before == nullptr) {
    own_surface.emplace(bm);
  }
  const SurfaceBefore &surface = before ? *before : *own_surface;
  const bool measure_deviation = before == nullptr;
  if (action == BEVEL_EDIT_SOFTEN) {
    be::SoftenParams params;
    params.angle = soften_angle;
    /* Width 0: one percent of the mesh's size, a visible but modest bevel at any scale. */
    params.width = rebevel.width > 0.0f ? rebevel.width : 0.01f * surface.diagonal;
    params.segments = rebevel.segments > 0 ? rebevel.segments : 3;
    params.profile = rebevel.profile >= 0.0f ? rebevel.profile : 0.5f;
    params.clamp_overlap = rebevel.clamp_overlap;
    params.harden_normals = rebevel.harden_normals;
    params.parent_vertices = rebevel.parent_vertices;
    const be::SoftenResult softened = be::soften(bm, detect, params);
    facts.softened_edges = softened.edges;
    facts.rebevel.unbevel.refused_by[int(be::Refusal::VertexParent)] =
        softened.edges_refused_vertex_parent;
    facts.rebevel.faces_made = softened.faces_made;
    facts.rebevel.new_faces = softened.new_faces;
    facts.mean_width = facts.width_min = facts.width_max = params.width;
    facts.segments = facts.segments_min = facts.segments_max = params.segments;
    facts.profile = facts.profile_min = facts.profile_max = params.profile;
    if (select && softened.edges > 0) {
      EDBM_flag_disable_all(bm, BM_ELEM_SELECT);
      for (BMFace *f : softened.new_faces) {
        BM_face_select_set(bm, f, true);
      }
    }
    record_topology(bm);
    finish_facts(facts, bm, surface, measure_deviation, start);
    return facts;
  }
  /* Stage edits that temporarily decode custom normals. A no-op keeps the original normals. */
  BMesh *live = bm;
  std::unique_ptr<BMesh, decltype(&BM_mesh_free)> staged(nullptr, BM_mesh_free);
  const bool carry_normals = action == BEVEL_EDIT_REMOVE || !rebevel.harden_normals;
  const bool has_packed_normals = CustomData_has_layer_named(
      &bm->ldata, CD_PROP_INT16_2D, "custom_normal");
  bool has_triangles = false;
  if (detect.pair_triangles) {
    BMIter iter;
    BMFace *face;
    BM_ITER_MESH (face, &iter, bm, BM_FACES_OF_MESH) {
      if (face->len == 3) {
        has_triangles = true;
        break;
      }
    }
  }
  if (select && (action == BEVEL_EDIT_REBUILD || (carry_normals && has_packed_normals))) {
    staged.reset(BM_mesh_copy(bm));
    staged->uv_select_sync_valid = bm->uv_select_sync_valid;
    bm = staged.get();
  }
  /* Rebuild's reproduction gate (bevel_edit.rst, "Changing a bevel"): a bevel group the kernel
   * cannot rebuild as it is refuses before anything is written, and As Now also needs each group's
   * own profile to come back. With each bevel's own settings the rebuild is its own test: it runs on
   * a trial copy, is judged, and is kept only if every group comes back. Otherwise the gate comes
   * from the cache (the card previews each choice on the same mesh) or a rebuild as it is on a copy. */
  std::optional<be::ReproductionGate> gate;
  bool judge_own = false;
  if (action == BEVEL_EDIT_REBUILD) {
    /* As Now keeps each bevel's own reading: one that changes with the flat-angle threshold halved
     * or doubled (a near-square bevel's outer facets) is no reading to keep, so As Now refuses it
     * ("choose Segments or Shape") whatever float noise read this time. */
    const Vector<int> ambiguous = rebevel.profile < 0.0f ? be::ambiguous_reading(bm, detect) :
                                                           Vector<int>();
    /* With each bevel's own settings the trial is always judged: its own output is the test. */
    judge_own = be::rebuilds_as_is(rebevel) && ambiguous.is_empty();
    if (!judge_own) {
      gate = be::reproduction_gate(bm, detect, rebevel);
      gate->unverified.extend(ambiguous);
    }
  }
  BMesh *source = bm;
  std::unique_ptr<BMesh, decltype(&BM_mesh_free)> trial(nullptr, BM_mesh_free);
  be::RebevelParams rebuild_params = rebevel;
  bool stored_normals = false;
  while (true) {
    if (judge_own) {
      trial.reset(BM_mesh_copy(source));
      trial->uv_select_sync_valid = source->uv_select_sync_valid;
      bm = trial.get();
    }
    if (gate) {
      rebuild_params.unreproduced_vertices = gate->unreproduced;
      rebuild_params.unverified_vertices = gate->unverified;
    }
    /* Pair triangles only for detection. The weld can use the original, unjoined faces. */
    std::unique_ptr<BMesh, decltype(&BM_mesh_free)> paired(
        has_triangles ? BM_mesh_copy(bm) : nullptr, BM_mesh_free);
    if (paired) {
      BM_mesh_normals_update(paired.get());
    }
    stored_normals = carry_normals && bevel_edit_store_normals(bm);
    const be::Detection found = be::detect(paired ? paired.get() : bm, detect);
    facts.groups_hidden = found.groups_hidden;
    if (action == BEVEL_EDIT_REMOVE) {
      be::UnbevelParams params;
      params.mark_sharp = mark_sharp;
      params.parent_vertices = rebevel.parent_vertices;
      facts.rebevel.unbevel = be::unbevel(bm, found, params, paired.get(), detect.flat_angle);
      break;
    }
    const be::ReproductionSnapshotPtr snapshot =
        judge_own ? be::reproduction_snapshot(paired ? paired.get() : bm, found) : nullptr;
    facts.rebevel = be::rebevel(bm, found, rebuild_params, paired.get(), detect.flat_angle);
    if (!judge_own) {
      break;
    }
    gate = be::judge_reproduction(*snapshot, facts.rebevel);
    /* Groups this rebuild left alone (no shared setting) were refused for that and are not
     * written. A vertex off at the own reading is refused here (As Now). A set Shape needs the
     * gate's profile retries for either, so such an answer is not cached. */
    if (gate->unverified.is_empty() && gate->unjudged.is_empty()) {
      be::remember_reproduction(source, detect, rebevel, *gate);
    }
    judge_own = false;
    if (gate->unreproduced.is_empty() && gate->unverified.is_empty()) {
      break; /* The trial is the result. */
    }
    /* Some group did not come back: rebuild the original again with those groups refused. */
    paired.reset();
    trial.reset();
    bm = source;
  }
  if (stored_normals) {
    bevel_edit_restore_normals(bm, facts.changed());
  }
  const be::UnbevelResult &u = facts.rebevel.unbevel;
  measure_strips(u.measured, facts);
  if (select && facts.changed()) {
    EDBM_flag_disable_all(bm, BM_ELEM_SELECT);
    if (action == BEVEL_EDIT_REMOVE) {
      for (BMEdge *e : u.sharp_edges) {
        BM_edge_select_set(bm, e, true);
      }
    }
    else {
      for (BMFace *f : facts.rebevel.new_faces) {
        BM_face_select_set(bm, f, true);
      }
    }
  }
  record_topology(bm);
  finish_facts(facts, bm, surface, measure_deviation, start);
  if ((staged || trial) && facts.changed()) {
    /* The caller recalculates looptris after replacing the edit mesh data. */
    std::swap(*live, *bm);
  }
  return facts;
}

/** \} */

}  // namespace blender
