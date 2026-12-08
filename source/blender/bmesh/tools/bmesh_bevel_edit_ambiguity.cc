/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * An ambiguous reading (`doc/angelo/bevel_edit.rst`, "Changing a bevel"): a near-square bevel's
 * outermost facets turn from their supports by about the flat-angle threshold itself (0.02 degrees
 * at profile 0.9 with 3 segments), so whether they read as bevel or support, and so the segment
 * count As Now would keep, can change with float noise between runs. The bevels are read again
 * with the threshold halved and doubled; a bevel whose reading changes keeps no reliable own
 * settings, and As Now refuses it.
 */

#include <algorithm>

#include "BLI_math_vector.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_vector.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

namespace {

/** Per vertex of `bm`: 0 outside every bevel, a strip's segment count on its faces (the largest),
 * or -1 on a corner face only. */
Vector<int> reading(BMesh *bm, const DetectParams &detect_params, const float flat_angle)
{
  BMesh *copy = BM_mesh_copy(bm);
  BM_mesh_normals_update(copy);
  BMesh *paired = nullptr;
  if (detect_params.pair_triangles) {
    BMIter iter;
    BMFace *f;
    BM_ITER_MESH (f, &iter, copy, BM_FACES_OF_MESH) {
      if (f->len == 3) {
        paired = BM_mesh_copy(copy);
        BM_mesh_normals_update(paired);
        break;
      }
    }
  }
  BMesh *read = paired != nullptr ? paired : copy;
  DetectParams params = detect_params;
  params.flat_angle = flat_angle;
  const Detection found = detect(read, params);
  /* The copies keep the mesh's vertex order, so an index here is the same vertex in `bm`. */
  BM_mesh_elem_index_ensure(read, BM_VERT);
  Vector<int> label(bm->totvert, 0);
  for (BMFace *f : found.corner_faces) {
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      int &value = label[BM_elem_index_get(l->v)];
      value = value == 0 ? -1 : value;
    } while ((l = l->next) != first);
  }
  for (const Strip &strip : found.strips) {
    for (BMFace *f : strip.faces) {
      BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
      do {
        int &value = label[BM_elem_index_get(l->v)];
        value = std::max(value, strip.segments);
      } while ((l = l->next) != first);
    }
  }
  if (paired != nullptr) {
    BM_mesh_free(paired);
  }
  BM_mesh_free(copy);
  return label;
}

/** Whether some edge turns between half and twice the threshold: only such an edge can read as
 * bevel at one threshold and as support at another, so otherwise the readings agree and need not
 * be made. Face normals are computed here, leaving the mesh's own untouched. */
bool near_threshold(BMesh *bm, const float flat_angle)
{
  BM_mesh_elem_index_ensure(bm, BM_FACE);
  Vector<float3> normals(bm->totface);
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    BM_face_calc_normal(f, normals[BM_elem_index_get(f)]);
  }
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    BMLoop *l = e->l;
    if (l == nullptr || l->radial_next == l || l->radial_next->radial_next != l) {
      continue;
    }
    const float turn = angle_normalized_v3v3(normals[BM_elem_index_get(l->f)],
                                             normals[BM_elem_index_get(l->radial_next->f)]);
    if (turn >= 0.5f * flat_angle && turn <= 2.0f * flat_angle) {
      return true;
    }
  }
  return false;
}

}  // namespace

Vector<int> ambiguous_reading(BMesh *bm, const DetectParams &detect_params)
{
  if (!near_threshold(bm, detect_params.flat_angle)) {
    return {};
  }
  const Vector<int> nominal = reading(bm, detect_params, detect_params.flat_angle);
  const Vector<int> finer = reading(bm, detect_params, detect_params.flat_angle * 0.5f);
  const Vector<int> coarser = reading(bm, detect_params, detect_params.flat_angle * 2.0f);
  Vector<int> ambiguous;
  for (const int v : nominal.index_range()) {
    if (nominal[v] != 0 && (finer[v] != nominal[v] || coarser[v] != nominal[v])) {
      ambiguous.append(v);
    }
  }
  return ambiguous;
}

}  // namespace blender::bmesh::bevel_edit
