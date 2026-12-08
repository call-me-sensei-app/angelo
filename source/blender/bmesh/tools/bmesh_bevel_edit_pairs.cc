/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Reading triangulated bevels (`doc/angelo/bevel_edit.rst`, "Triangulated meshes"): two triangles
 * that read as one bevel quad are joined while the bevels are found, and split back wherever they
 * are not removed. Joining only happens where splitting back restores everything: the halves agree
 * on face data and flags, the diagonal is a plain edge (what a split makes), and the corner data
 * runs on across it (what a split copies). The diagonal's two corners are marked in a temporary
 * loop layer, so a split never follows a pointer that an edit in between may have freed; the
 * marks also keep each triangle's selection and the diagonal's, so a split restores them too.
 */

#include <algorithm>
#include <cmath>

#include "BLI_math_geom_c.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

/* Marks on a joined face's corners: the diagonal's two (with the diagonal's selection), and each
 * triangle's third corner (with that triangle's selection). */
enum : int {
  MARK_DIAGONAL = 1 << 0,
  MARK_DIAGONAL_SELECTED = 1 << 1,
  MARK_THIRD = 1 << 2,
  MARK_THIRD_SELECTED = 1 << 3,
};

/** Set an element's selection flag as it was (the counts are recounted once, #recount_selected). */
static void restore_selected(BMHeader *head, const bool selected)
{
  head->hflag = char(selected ? (head->hflag | BM_ELEM_SELECT) : (head->hflag & ~BM_ELEM_SELECT));
}

/** The mesh's selection counts from its flags: joining and splitting faces leave them stale. */
static void recount_selected(BMesh *bm)
{
  int counts[3] = {0, 0, 0};
  const char types[3] = {BM_VERTS_OF_MESH, BM_EDGES_OF_MESH, BM_FACES_OF_MESH};
  for (int t = 0; t < 3; t++) {
    BMIter iter;
    BMElem *ele;
    BM_ITER_MESH (ele, &iter, bm, types[t]) {
      counts[t] += BM_elem_flag_test(ele, BM_ELEM_SELECT) ? 1 : 0;
    }
  }
  bm->totvertsel = counts[0];
  bm->totedgesel = counts[1];
  bm->totfacesel = counts[2];
}

/** Whether `a` and `b` hold the same value in every layer of `data` (BMesh blocks). */
static bool blocks_equal(const CustomData &data, const void *a, const void *b)
{
  for (int i = 0; i < data.totlayer; i++) {
    const CustomDataLayer &layer = data.layers[i];
    if (!CustomData_data_equals(eCustomDataType(layer.type),
                                POINTER_OFFSET(a, layer.offset),
                                POINTER_OFFSET(b, layer.offset)))
    {
      return false;
    }
  }
  return true;
}

/** The loop of `f` at `v`. */
static BMLoop *loop_at(BMFace *f, BMVert *v)
{
  return BM_face_vert_share_loop(f, v);
}

/** Whether joining the two triangles across `e` and splitting them back restores them exactly. */
static bool join_is_lossless(BMesh *bm, BMEdge *e, const void *default_edge, const bool skip_hidden)
{
  BMFace *f1 = e->l->f, *f2 = e->l->radial_next->f;
  /* Selection may differ: the marks keep each half's. */
  const char flags = BM_ELEM_SMOOTH | BM_ELEM_HIDDEN;
  if (f1->mat_nr != f2->mat_nr || (f1->head.hflag & flags) != (f2->head.hflag & flags) ||
      (skip_hidden && BM_elem_flag_test(f1, BM_ELEM_HIDDEN)) ||
      !blocks_equal(bm->pdata, f1->head.data, f2->head.data))
  {
    return false;
  }
  /* The diagonal as a split makes it: smooth, no seam, visible, default data. */
  if (!BM_elem_flag_test(e, BM_ELEM_SMOOTH) || BM_elem_flag_test(e, BM_ELEM_SEAM | BM_ELEM_HIDDEN) ||
      (default_edge && !blocks_equal(bm->edata, e->head.data, default_edge)))
  {
    return false;
  }
  /* The corners at both ends of the diagonal: a split copies one triangle's to the other. */
  for (BMVert *v : {e->v1, e->v2}) {
    if (!blocks_equal(bm->ldata, loop_at(f1, v)->head.data, loop_at(f2, v)->head.data)) {
      return false;
    }
  }
  return true;
}

TrianglePairs pair_triangles(BMesh *bm, const float flat_angle, const bool skip_hidden)
{
  struct Candidate {
    BMEdge *edge;
    float angle;
  };
  Vector<Candidate> candidates;
  void *default_edge = nullptr;
  if (bm->edata.totlayer > 0) {
    CustomData_bmesh_set_default(&bm->edata, &default_edge);
  }
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    if (!BM_edge_is_manifold(e) || e->l->f->len != 3 || e->l->radial_next->f->len != 3) {
      continue;
    }
    BMLoop *l1 = e->l, *l2 = e->l->radial_next;
    BMVert *va = l1->v, *vb = l1->next->v, *c = l1->prev->v, *d = l2->prev->v;
    /* The quad (va, d, vb, c): opposite edge pairs (va-d, vb-c) and (d-vb, c-va). */
    BMEdge *quad[4] = {BM_edge_exists(va, d), BM_edge_exists(d, vb), BM_edge_exists(vb, c),
                       BM_edge_exists(c, va)};
    bool ok = true;
    float angles[4];
    for (int i = 0; i < 4; i++) {
      ok &= quad[i] != nullptr && BM_edge_is_manifold(quad[i]);
      angles[i] = ok ? BM_edge_calc_face_angle_signed(quad[i]) : 0.0f;
    }
    if (!ok || !is_quad_convex_v3(va->co, d->co, vb->co, c->co)) {
      continue;
    }
    const float diagonal = std::fabs(BM_edge_calc_face_angle_signed(e));
    bool bevel_like = false;
    for (int pair = 0; pair < 2; pair++) {
      const float p0 = angles[pair], p1 = angles[pair + 2];
      const float smaller = std::min(std::fabs(p0), std::fabs(p1));
      bevel_like |= p0 * p1 > 0.0f && smaller >= flat_angle && diagonal <= 0.5f * smaller;
    }
    if (bevel_like && join_is_lossless(bm, e, default_edge, skip_hidden)) {
      candidates.append({e, diagonal});
    }
  }
  if (default_edge != nullptr) {
    CustomData_bmesh_free_block(&bm->edata, &default_edge);
  }
  if (candidates.is_empty()) {
    return {};
  }
  const int layer = add_scratch_layer(bm, &bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair");
  const int marker = CustomData_get_n_offset(&bm->ldata, CD_PROP_INT32, layer);
  /* Flattest diagonals first; each triangle joins once. */
  std::stable_sort(candidates.begin(), candidates.end(), [](const Candidate &x, const Candidate &y) {
    return x.angle < y.angle;
  });
  int joined = 0;
  Set<BMFace *> used;
  for (const Candidate &candidate : candidates) {
    BMLoop *l1 = candidate.edge->l, *l2 = candidate.edge->l->radial_next;
    if (used.contains(l1->f) || used.contains(l2->f)) {
      continue;
    }
    BMVert *a = candidate.edge->v1, *b = candidate.edge->v2;
    BMVert *third1 = l1->prev->v, *third2 = l2->prev->v;
    const bool selected1 = BM_elem_flag_test(l1->f, BM_ELEM_SELECT);
    const bool selected2 = BM_elem_flag_test(l2->f, BM_ELEM_SELECT);
    const int diagonal = MARK_DIAGONAL |
                         (BM_elem_flag_test(candidate.edge, BM_ELEM_SELECT) ? MARK_DIAGONAL_SELECTED : 0);
    used.add(l1->f);
    used.add(l2->f);
    if (BMFace *f = BM_faces_join_pair(bm, l1, l2, true, nullptr)) {
      BM_face_normal_update(f);
      BM_ELEM_CD_SET_INT(loop_at(f, a), marker, diagonal);
      BM_ELEM_CD_SET_INT(loop_at(f, b), marker, diagonal);
      BM_ELEM_CD_SET_INT(loop_at(f, third1), marker, MARK_THIRD | (selected1 ? MARK_THIRD_SELECTED : 0));
      BM_ELEM_CD_SET_INT(loop_at(f, third2), marker, MARK_THIRD | (selected2 ? MARK_THIRD_SELECTED : 0));
      /* Selected when either half was: picking one triangle of a bevel picks the bevel. */
      restore_selected(&f->head, selected1 || selected2);
      used.add(f);
      joined++;
    }
  }
  recount_selected(bm);
  if (joined == 0) {
    BM_data_layer_free_n(bm, &bm->ldata, CD_PROP_INT32, layer);
    return {};
  }
  return {layer, joined};
}

/** The first loop of a marked diagonal, if both original triangles are still whole. */
static BMLoop *pair_diagonal(BMFace *face, const int marker)
{
  if (marker == -1 || face->len != 4) {
    return nullptr;
  }
  auto mark = [&](BMLoop *l) { return BM_ELEM_CD_GET_INT(l, marker); };
  BMLoop *first = BM_FACE_FIRST_LOOP(face), *l = first;
  do {
    if ((mark(l) & MARK_DIAGONAL) && (mark(l->next->next) & MARK_DIAGONAL) &&
        (mark(l->next) & MARK_THIRD) && (mark(l->prev) & MARK_THIRD))
    {
      return l;
    }
  } while ((l = l->next) != first);
  return nullptr;
}

bool paired_diagonal_selected(BMFace *face, const int marker)
{
  BMLoop *diagonal = pair_diagonal(face, marker);
  return diagonal != nullptr && (BM_ELEM_CD_GET_INT(diagonal, marker) & MARK_DIAGONAL_SELECTED);
}

void split_pairs_except(BMesh *bm, const int layer, const Set<BMFace *> &keep, const bool finished)
{
  if (layer == -1) {
    return;
  }
  const int marker = CustomData_get_n_offset(&bm->ldata, CD_PROP_INT32, layer);
  Vector<BMFace *> whole;
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    if (f->len == 4 && !keep.contains(f)) {
      whole.append(f);
    }
  }
  auto mark = [&](BMLoop *l) { return BM_ELEM_CD_GET_INT(l, marker); };
  for (BMFace *face : whole) {
    BMLoop *marked = pair_diagonal(face, marker);
    if (marked == nullptr) {
      continue;
    }
    BMLoop *opposite = marked->next->next;
    const bool diagonal_selected = mark(marked) & MARK_DIAGONAL_SELECTED;
    BMLoop *l_new = nullptr;
    BMFace *half = BM_face_split(bm, face, marked, opposite, &l_new, nullptr, false);
    if (half == nullptr) {
      continue;
    }
    for (BMFace *part : {face, half}) {
      BMLoop *pl = BM_FACE_FIRST_LOOP(part), *pfirst = pl;
      do {
        if (mark(pl) & MARK_THIRD) {
          restore_selected(&part->head, mark(pl) & MARK_THIRD_SELECTED);
        }
      } while ((pl = pl->next) != pfirst);
      pl = pfirst;
      do {
        BM_ELEM_CD_SET_INT(pl, marker, 0);
      } while ((pl = pl->next) != pfirst);
      BM_face_normal_update(part);
    }
    restore_selected(&l_new->e->head, diagonal_selected);
  }
  recount_selected(bm);
  if (finished) {
    BM_data_layer_free_n(bm, &bm->ldata, CD_PROP_INT32, layer);
  }
}

void split_pairs(BMesh *bm, const Detection &detection)
{
  split_pairs_except(bm, detection.pair_layer, {}, true);
}

Vector<BMFace *> original_bevel_faces(BMesh *bm, const BMesh *copy, const Detection &found)
{
  Vector<BMFace *> result;
  if (found.strips.is_empty()) {
    return result;
  }
  /* Pairing changes face and edge indices. Vertex indices still map to the originals and
   * distinguish faces even at coincident positions. */
  const int marker = found.pair_layer != -1 ?
                         CustomData_get_n_offset(&copy->ldata, CD_PROP_INT32, found.pair_layer) :
                         -1;
  BM_mesh_elem_table_ensure(bm, BM_VERT);
  auto original_vert = [&](BMLoop *l) { return BM_vert_at_index(bm, BM_elem_index_get(l->v)); };
  auto append_face = [&](BMVert *const *verts, const int len) {
    BMFace *original = BM_face_exists(verts, len);
    BLI_assert(original);
    if (original != nullptr) {
      result.append(original);
    }
  };
  auto append_originals = [&](BMFace *face) {
    if (BMLoop *diagonal = pair_diagonal(face, marker)) {
      for (BMLoop *l : {diagonal, diagonal->next->next}) {
        BMVert *triangle[3] = {original_vert(l), original_vert(l->next), original_vert(l->next->next)};
        append_face(triangle, 3);
      }
      return;
    }
    Vector<BMVert *, 4> verts;
    BMLoop *first = BM_FACE_FIRST_LOOP(face), *l = first;
    do {
      verts.append(original_vert(l));
    } while ((l = l->next) != first);
    append_face(verts.data(), verts.size());
  };
  for (const Strip &strip : found.strips) {
    for (BMFace *face : strip.faces) {
      append_originals(face);
    }
  }
  for (BMFace *face : found.corner_faces) {
    append_originals(face);
  }
  return result;
}

BevelFaces find_bevel_faces(BMesh *bm, const DetectParams &params)
{
  BMesh *copy = BM_mesh_copy(bm);
  BM_mesh_normals_update(copy);
  const Detection found = detect(copy, params);
  BevelFaces result{original_bevel_faces(bm, copy, found), int(found.strips.size())};
  BM_mesh_free(copy);
  return result;
}

}  // namespace blender::bmesh::bevel_edit
