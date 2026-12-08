/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Bevel groups (strips joined through corner patches) kept or left out as a whole: the ones the
 * person picked (#keep_selected) and the ones that would change hidden geometry (#drop_hidden).
 */

#include "BLI_disjoint_set.hh"
#include "BLI_function_ref.hh"
#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "DNA_scene_types.h"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

/**
 * Keep the groups where `hit` is true for any of their faces (or, with `keep_hit` false, where it
 * is false for all of them). Returns how many groups were left out.
 */
static int filter_groups(Detection &detection, FunctionRef<bool(BMFace *)> hit, const bool keep_hit)
{
  /* Items: each strip (index s) and each corner face (strip_count + c). */
  const int strip_count = detection.strips.size();
  const int item_count = strip_count + detection.corner_faces.size();
  Map<BMFace *, int> owner;
  for (const int s : detection.strips.index_range()) {
    for (BMFace *f : detection.strips[s].faces) {
      owner.add(f, s);
    }
  }
  for (const int c : detection.corner_faces.index_range()) {
    owner.add(detection.corner_faces[c], strip_count + c);
  }
  DisjointSet<int> sets(std::max(item_count, 1));
  Vector<bool> hits(item_count, false);
  for (const auto item : owner.items()) {
    BMFace *f = item.key;
    if (item.value >= strip_count) { /* A corner face joins every bevel face across its edges. */
      BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
      do {
        if (BM_edge_is_manifold(l->e)) {
          if (const int *other = owner.lookup_ptr(l->radial_next->f)) {
            sets.join(item.value, *other);
          }
        }
      } while ((l = l->next) != first);
    }
    hits[item.value] = hits[item.value] || hit(f);
  }
  Set<int> hit_roots, all_roots;
  for (const int i : hits.index_range()) {
    all_roots.add(sets.find_root(i));
    if (hits[i]) {
      hit_roots.add(sets.find_root(i));
    }
  }
  auto kept = [&](const int i) { return hit_roots.contains(sets.find_root(i)) == keep_hit; };
  Vector<Strip> strips;
  for (const int s : detection.strips.index_range()) {
    if (kept(s)) {
      strips.append(std::move(detection.strips[s]));
    }
  }
  Vector<BMFace *> corners;
  for (const int c : detection.corner_faces.index_range()) {
    if (kept(strip_count + c)) {
      corners.append(detection.corner_faces[c]);
    }
  }
  detection.strips = std::move(strips);
  detection.corner_faces = std::move(corners);
  return keep_hit ? all_roots.size() - hit_roots.size() : hit_roots.size();
}

void keep_selected(BMesh *bm, Detection &detection)
{
  const bool face_mode = (bm->selectmode & SCE_SELECT_FACE) &&
                         !(bm->selectmode & (SCE_SELECT_VERTEX | SCE_SELECT_EDGE));
  const int marker = detection.pair_layer == -1 ?
                         -1 :
                         CustomData_get_n_offset(&bm->ldata, CD_PROP_INT32, detection.pair_layer);
  filter_groups(
      detection,
      [&](BMFace *f) {
        if (face_mode) {
          return BM_elem_flag_test(f, BM_ELEM_SELECT) != 0;
        }
        if (paired_diagonal_selected(f, marker)) {
          return true;
        }
        BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
        do {
          if (BM_elem_flag_test(l->e, BM_ELEM_SELECT)) {
            return true;
          }
        } while ((l = l->next) != first);
        return false;
      },
      true);
}

bool vert_touches_hidden(BMVert *vert)
{
  if (BM_elem_flag_test(vert, BM_ELEM_HIDDEN)) {
    return true;
  }
  BMIter iter;
  BMEdge *edge;
  BM_ITER_ELEM (edge, &iter, vert, BM_EDGES_OF_VERT) {
    if (BM_elem_flag_test(edge, BM_ELEM_HIDDEN)) {
      return true;
    }
  }
  BMFace *face;
  BM_ITER_ELEM (face, &iter, vert, BM_FACES_OF_VERT) {
    if (BM_elem_flag_test(face, BM_ELEM_HIDDEN)) {
      return true;
    }
  }
  return false;
}

void drop_hidden(BMesh *bm, Detection &detection)
{
  if (bm->totvert == 0) {
    return;
  }
  /* A group moves its vertices along with all geometry attached to them. */
  detection.groups_hidden += filter_groups(
      detection,
      [&](BMFace *f) {
        if (BM_elem_flag_test(f, BM_ELEM_HIDDEN)) {
          return true;
        }
        BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
        do {
          if (vert_touches_hidden(l->v)) {
            return true;
          }
        } while ((l = l->next) != first);
        return false;
      },
      false);
}

}  // namespace blender::bmesh::bevel_edit
