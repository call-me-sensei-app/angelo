/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>

#include "DNA_meshdata_types.h"

#include "BKE_deform.hh"

#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

static void merge_weights(BMVert *source, BMVert *target, const int offset)
{
  if (source == target || offset == -1) {
    return;
  }
  const auto &weights = *static_cast<const MDeformVert *>(BM_ELEM_CD_GET_VOID_P(source, offset));
  auto &merged = *static_cast<MDeformVert *>(BM_ELEM_CD_GET_VOID_P(target, offset));
  for (int i = 0; i < weights.totweight; i++) {
    const MDeformWeight &weight = weights.dw[i];
    MDeformWeight *dest = BKE_defvert_ensure_index(&merged, weight.def_nr);
    dest->weight = std::max(dest->weight, weight.weight);
  }
}

static bool belongs_to_support(BMEdge *edge, const Set<BMFace *> &bevel_faces)
{
  if (BM_edge_is_wire(edge)) {
    return true;
  }
  BMIter iter;
  BMFace *face;
  BM_ITER_ELEM (face, &iter, edge, BM_FACES_OF_EDGE) {
    if (!bevel_faces.contains(face)) {
      return true;
    }
  }
  return false;
}

Vector<WeldEdgeData> merge_weld_attributes(BMesh *bm,
                                          Span<Cluster> clusters,
                                          const Map<BMVert *, int> &moving,
                                          const Set<BMFace *> &bevel_faces)
{
  const int dvert = CustomData_get_offset(&bm->vdata, CD_MDEFORMVERT);
  const int crease = CustomData_get_offset_named(&bm->edata, CD_PROP_FLOAT, "crease_edge");
  auto representative = [&](BMVert *vert) {
    const int *cluster = moving.lookup_ptr(vert);
    return cluster != nullptr ? clusters[*cluster].verts.first() : vert;
  };
  Map<std::pair<int, int>, int> by_vertices;
  Vector<WeldEdgeData> data;
  for (const auto item : moving.items()) {
    BMVert *vert = item.key;
    BMVert *rep = representative(vert);
    merge_weights(vert, rep, dvert);
    BMIter iter;
    BMEdge *edge;
    BM_ITER_ELEM (edge, &iter, vert, BM_EDGES_OF_VERT) {
      BMVert *other = BM_edge_other_vert(edge, vert);
      if (moving.contains(other) && BM_elem_index_get(other) < BM_elem_index_get(vert)) {
        continue;
      }
      BMVert *a = rep, *b = representative(other);
      if (a == b || !belongs_to_support(edge, bevel_faces)) {
        continue;
      }
      if (BM_elem_index_get(a) > BM_elem_index_get(b)) {
        std::swap(a, b);
      }
      const int index = by_vertices.lookup_or_add_cb({BM_elem_index_get(a), BM_elem_index_get(b)}, [&]() {
        data.append({a, b});
        return int(data.size()) - 1;
      });
      WeldEdgeData &merged = data[index];
      merged.seam |= BM_elem_flag_test_bool(edge, BM_ELEM_SEAM);
      merged.sharp |= !BM_elem_flag_test(edge, BM_ELEM_SMOOTH);
      if (crease != -1) {
        merged.crease = std::max(merged.crease, BM_ELEM_CD_GET_FLOAT(edge, crease));
      }
    }
  }
  return data;
}

void apply_weld_edge_data(BMesh *bm, Span<WeldEdgeData> data)
{
  const int crease = CustomData_get_offset_named(&bm->edata, CD_PROP_FLOAT, "crease_edge");
  for (const WeldEdgeData &merged : data) {
    if (BMEdge *edge = BM_edge_exists(merged.a, merged.b)) {
      BM_elem_flag_set(edge, BM_ELEM_SEAM, merged.seam);
      BM_elem_flag_set(edge, BM_ELEM_SMOOTH, !merged.sharp);
      if (crease != -1) {
        BM_ELEM_CD_SET_FLOAT(edge, crease, merged.crease);
      }
    }
  }
}

}  // namespace blender::bmesh::bevel_edit
