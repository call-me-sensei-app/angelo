/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Building removed bevels again (`doc/angelo/bevel_edit.rst`, "Changing a bevel"): #unbevel, then
 * Blender's own bevel on the restored edges, so corners are the Bevel tool's corners.
 */

#include <algorithm>
#include <cmath>

#include "BLI_vector.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

/* Passes share a profile when their values agree to this precision. */
static constexpr float PROFILE_EPSILON = 1e-4f;

RebevelResult rebevel(BMesh *bm,
                     const Detection &detection,
                     const RebevelParams &params,
                     BMesh *paired,
                     const float flat_angle)
{
  RebevelResult result;
  result.unbevel = unbevel_for_rebuild(bm, detection, params, paired, flat_angle);
  const UnbevelResult &restored = result.unbevel;

  /* Each restored edge already has its group's settings from the pre-weld fit. Groups with
   * identical settings share a call, with relative widths carried on their edges. */
  struct Pass {
    int segments;
    float profile;
    Vector<int> edges;
    float widest = 0.0f;
  };
  Vector<Pass> passes;
  Vector<float> edge_width(restored.sharp_edges.size());
  for (const int i : restored.sharp_edges.index_range()) {
    const Strip &strip = restored.measured[restored.sharp_edge_strip[i]];
    const int segments = params.segments > 0 ? params.segments : std::max(strip.segments, 1);
    const float profile = strip.rebuild_profile;
    edge_width[i] = params.width > 0.0f ? params.width : strip.width * params.width_scale;
    Pass *pass = nullptr;
    for (Pass &p : passes) {
      /* Compare diagonal intercepts so low profiles are not binned more loosely than round ones.
       * Fitted square profiles are canonicalized to 1 before this comparison. */
      if (p.segments == segments &&
          std::fabs(std::sqrt(p.profile) - std::sqrt(profile)) <= PROFILE_EPSILON)
      {
        pass = &p;
        break;
      }
    }
    if (pass == nullptr) {
      passes.append({segments, profile, {}, 0.0f});
      pass = &passes.last();
    }
    pass->edges.append(i);
    pass->widest = std::max(pass->widest, edge_width[i]);
  }
  if (passes.is_empty()) {
    return result;
  }

  /* Bevel rebuilds the faces around the edges it bevels, so a later pass finds its edges by a
   * pass number stored on them rather than by pointer; edges of new faces lose their number. */
  const int weight_layer = add_scratch_layer(bm, &bm->edata, CD_PROP_FLOAT, "_angelo_rebevel_weight");
  const int pass_layer = add_scratch_layer(bm, &bm->edata, CD_PROP_INT32, "_angelo_rebevel_pass");
  const int made_layer = add_scratch_layer(bm, &bm->pdata, CD_PROP_INT32, "_angelo_rebevel_made");
  const int weight_offset = CustomData_get_n_offset(&bm->edata, CD_PROP_FLOAT, weight_layer);
  const int pass_offset = CustomData_get_n_offset(&bm->edata, CD_PROP_INT32, pass_layer);
  const int made_offset = CustomData_get_n_offset(&bm->pdata, CD_PROP_INT32, made_layer);
  for (const int p : passes.index_range()) {
    for (const int i : passes[p].edges) {
      BMEdge *e = restored.sharp_edges[i];
      BM_ELEM_CD_SET_FLOAT(e, weight_offset, edge_width[i] / passes[p].widest);
      BM_ELEM_CD_SET_INT(e, pass_offset, p + 1);
    }
  }
  /* Blender's bevel flags its output with operator tool flags (see #soften). */
  BM_mesh_elem_toolflags_ensure(bm);
  for (const int p : passes.index_range()) {
    const Pass &pass = passes[p];
    BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_TAG, false);
    BMIter iter;
    BMEdge *e;
    BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
      if (BM_ELEM_CD_GET_INT(e, pass_offset) == p + 1 && BM_edge_is_manifold(e)) {
        BM_elem_flag_enable(e, BM_ELEM_TAG);
        BM_elem_flag_enable(e->v1, BM_ELEM_TAG);
        BM_elem_flag_enable(e->v2, BM_ELEM_TAG);
      }
    }
    /* Blender's bevel reads face normals (corner interpolation asserts them valid); the weld and
     * every earlier pass made faces whose normals are not computed yet. */
    BM_mesh_normals_update(bm);
    BM_mesh_bevel(bm,
                  pass.widest,
                  BEVEL_AMT_OFFSET,
                  BEVEL_PROFILE_SUPERELLIPSE,
                  pass.segments,
                  pass.profile,
                  BEVEL_AFFECT_EDGES,
                  true,
                  params.clamp_overlap,
                  nullptr,
                  -1,
                  -1,
                  false,
                  true,
                  true,
                  params.harden_normals,
                  BEVEL_FACE_STRENGTH_NONE,
                  BEVEL_MITER_SHARP,
                  BEVEL_MITER_SHARP,
                  0.1f,
                  nullptr,
                  BEVEL_VMESH_ADJ,
                  -1,
                  weight_offset);
    int pass_faces = 0;
    BMFace *f;
    BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
      if (BM_elem_flag_test(f, BM_ELEM_TAG)) {
        pass_faces++;
        BM_ELEM_CD_SET_INT(f, made_offset, 1);
        BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
        do {
          BM_ELEM_CD_SET_INT(l->e, pass_offset, 0);
        } while ((l = l->next) != first);
      }
    }
    if (pass_faces > 0) {
      result.faces_made += pass_faces;
      result.bevel_calls++;
      result.segments_min = result.bevel_calls == 1 ? pass.segments :
                                                     std::min(result.segments_min, pass.segments);
      result.segments_max = std::max(result.segments_max, pass.segments);
      result.profile_min = result.bevel_calls == 1 ? pass.profile :
                                                    std::min(result.profile_min, pass.profile);
      result.profile_max = std::max(result.profile_max, pass.profile);
    }
  }
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_TAG, false);
  {
    BMIter iter;
    BMFace *f;
    BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
      if (BM_ELEM_CD_GET_INT(f, made_offset) == 1) {
        result.new_faces.append(f);
      }
    }
  }
  BM_data_layer_free_n(bm, &bm->pdata, CD_PROP_INT32, made_layer);
  BM_data_layer_free_n(bm, &bm->edata, CD_PROP_FLOAT, weight_layer);
  BM_data_layer_free_n(bm, &bm->edata, CD_PROP_INT32, pass_layer);
  /* The bevel replaced the restored edges: only their count is still true. */
  result.unbevel.sharp_edges.clear();
  BM_mesh_normals_update(bm);
  return result;
}

SoftenResult soften(BMesh *bm, const DetectParams &detect_params, const SoftenParams &params)
{
  SoftenResult result;
  if (params.width <= 0.0f) {
    return result;
  }
  /* Existing bevels protect their edges regardless of the scope of the new bevel. Map back to
   * original faces so any diagonal paired during detection also stays protected. */
  DetectParams protection = detect_params;
  protection.only_selected = false;
  protection.skip_hidden = false;
  const BevelFaces found = find_bevel_faces(bm, protection);
  Set<BMFace *> bevel_faces;
  bevel_faces.add_multiple(found.faces);
  const Set<int> parent_vertices(params.parent_vertices);
  const int original_index = CustomData_get_offset(&bm->vdata, CD_SHAPE_KEYINDEX);
  const auto bound = [&](const BMVert *vert) {
    return !parent_vertices.is_empty() &&
           (original_index < 0 || parent_vertices.contains(BM_ELEM_CD_GET_INT(vert, original_index)));
  };
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_TAG, false);
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    if (!BM_edge_is_manifold(e) || bevel_faces.contains(e->l->f) ||
        bevel_faces.contains(e->l->radial_next->f))
    {
      continue;
    }
    if (std::fabs(BM_edge_calc_face_angle_signed(e)) <= params.angle) {
      continue;
    }
    if (detect_params.only_selected && !BM_elem_flag_test(e, BM_ELEM_SELECT)) {
      continue;
    }
    if (detect_params.skip_hidden && (vert_touches_hidden(e->v1) || vert_touches_hidden(e->v2))) {
      continue;
    }
    /* The bevel kernel replaces tagged endpoints, even when neighboring sharp edges stay sharp. */
    if (bound(e->v1) || bound(e->v2)) {
      result.edges_refused_vertex_parent++;
      continue;
    }
    BM_elem_flag_enable(e, BM_ELEM_TAG);
    BM_elem_flag_enable(e->v1, BM_ELEM_TAG);
    BM_elem_flag_enable(e->v2, BM_ELEM_TAG);
    result.edges++;
  }
  if (result.edges == 0) {
    return result;
  }
  const int faces_before = bm->totface;
  /* Blender's bevel flags its output with operator tool flags, which a mesh has only once a bmesh
   * operator ran on it (a fresh Object Mode or Edit Mode mesh has none). */
  BM_mesh_elem_toolflags_ensure(bm);
  BM_mesh_bevel(bm,
                params.width,
                BEVEL_AMT_OFFSET,
                BEVEL_PROFILE_SUPERELLIPSE,
                std::max(params.segments, 1),
                std::clamp(params.profile, 0.0f, 1.0f),
                BEVEL_AFFECT_EDGES,
                false,
                params.clamp_overlap,
                nullptr,
                -1,
                -1,
                false,
                false,
                false,
                params.harden_normals,
                BEVEL_FACE_STRENGTH_NONE,
                BEVEL_MITER_SHARP,
                BEVEL_MITER_SHARP,
                0.1f,
                nullptr,
                BEVEL_VMESH_ADJ,
                -1,
                -1);
  result.faces_made = std::max(bm->totface - faces_before, 0);
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    if (BM_elem_flag_test(f, BM_ELEM_TAG)) {
      result.new_faces.append(f);
    }
  }
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_TAG, false);
  BM_mesh_normals_update(bm);
  return result;
}

}  // namespace blender::bmesh::bevel_edit
