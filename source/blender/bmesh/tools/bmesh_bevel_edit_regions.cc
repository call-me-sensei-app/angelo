/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * The bevel finder's regions (`doc/angelo/bevel_edit.rst`, "How bevels are found"): the flat
 * region behind each support (found once for the mesh, measured once per line it is measured
 * from), the corner patches where strips meet, and groups too short to be a bevel.
 */

#include <algorithm>

#include "BLI_disjoint_set.hh"
#include "BLI_set.hh"

#include "bmesh_bevel_edit_detect_intern.hh"

namespace blender::bmesh::bevel_edit {

void Detector::find_flat_regions()
{
  /* Faces joined over flat edges, once for the whole mesh. */
  const int face_count = bm_->totface;
  DisjointSet<int> regions(std::max(face_count, 1));
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm_, BM_EDGES_OF_MESH) {
    const EdgeInfo &info = edges_[BM_elem_index_get(e)];
    if (info.manifold && info.flat) {
      regions.join(BM_elem_index_get(e->l->f), BM_elem_index_get(e->l->radial_next->f));
    }
  }
  flat_region_.resize(face_count);
  Vector<int> counts(face_count + 1, 0);
  for (int i = 0; i < face_count; i++) {
    flat_region_[i] = regions.find_root(i);
    counts[flat_region_[i] + 1]++;
  }
  /* Each region's faces, in one array (offsets by root). */
  region_faces_start_ = Vector<int>(face_count + 1, 0);
  for (int i = 0; i < face_count; i++) {
    region_faces_start_[i + 1] = region_faces_start_[i] + counts[i + 1];
  }
  region_faces_ = Vector<int>(face_count, 0);
  Vector<int> fill(region_faces_start_.as_span().drop_back(1));
  for (int i = 0; i < face_count; i++) {
    region_faces_[fill[flat_region_[i]]++] = i;
  }
  float min[3], max[3];
  INIT_MINMAX(min, max);
  BMVert *v;
  BM_ITER_MESH (v, &iter, bm_, BM_VERTS_OF_MESH) {
    minmax_v3v3_v3(min, max, v->co);
  }
  /* Collinear edges share a line to this precision (a millionth of the mesh's size). */
  quantum_ = std::max(1e-6f * (bm_->totvert ? len_v3v3(min, max) : 1.0f), 1e-12f);
  edge_line_ = Vector<int>(bm_->totedge, -1);
}

int Detector::line_of(BMEdge *e)
{
  int &id = edge_line_[BM_elem_index_get(e)];
  if (id != -1) {
    return id;
  }
  float d[3], p[3];
  sub_v3_v3v3(d, e->v2->co, e->v1->co);
  if (normalize_v3(d) == 0.0f) {
    id = int(line_ids_.size());
    LineKey degenerate; /* A zero-length edge: a line of its own. */
    degenerate.values = {-1, -1, -1, -1, -1, int64_t(BM_elem_index_get(e))};
    line_ids_.add_new(degenerate, id);
    return id;
  }
  /* One direction per line, and its point nearest the origin. */
  const int lead = std::fabs(d[0]) >= std::fabs(d[1]) ?
                       (std::fabs(d[0]) >= std::fabs(d[2]) ? 0 : 2) :
                       (std::fabs(d[1]) >= std::fabs(d[2]) ? 1 : 2);
  if (d[lead] < 0.0f) {
    negate_v3(d);
  }
  madd_v3_v3v3fl(p, e->v1->co, d, -dot_v3v3(e->v1->co, d));
  LineKey key;
  for (int i = 0; i < 3; i++) {
    key.values[i] = int64_t(std::lround(d[i] * 1e6f));
    key.values[3 + i] = int64_t(std::llround(double(p[i]) / double(quantum_)));
  }
  id = line_ids_.lookup_or_add(key, int(line_ids_.size()));
  return id;
}

bool Detector::support_reaches(BMFace *f, BMEdge *rail, const float need)
{
  const int region = flat_region_[BM_elem_index_get(f)];
  Reach &reach = reach_cache_.lookup_or_add_default({region, line_of(rail)});
  if (reach.distance >= need) {
    return true;
  }
  if (reach.complete) {
    return false;
  }
  /* The flat region behind the rail: every vertex of its faces, read until one is far enough. */
  const Vector<BMVert *> &verts = region_verts_.lookup_or_add_cb(region, [&]() {
    Vector<BMVert *> list;
    Set<BMVert *> seen;
    BM_mesh_elem_table_ensure(bm_, BM_FACE);
    for (int k = region_faces_start_[region]; k < region_faces_start_[region + 1]; k++) {
      BMFace *rf = BM_face_at_index(bm_, region_faces_[k]);
      BMLoop *l = BM_FACE_FIRST_LOOP(rf), *first = l;
      do {
        if (seen.add(l->v)) {
          list.append(l->v);
        }
      } while ((l = l->next) != first);
    }
    return list;
  });
  float distance = 0.0f;
  for (BMVert *v : verts) {
    distance = std::max(distance, dist_to_edge_line(v->co, rail));
    if (distance >= need) {
      reach = {distance, false};
      return true;
    }
  }
  reach = {distance, true};
  return false;
}

/** Bounding-box diagonal of a face. */
static float face_extent(const BMFace *f)
{
  float min[3], max[3];
  INIT_MINMAX(min, max);
  const BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
  do {
    minmax_v3v3_v3(min, max, l->v->co);
  } while ((l = l->next) != first);
  return len_v3v3(min, max);
}

void Detector::find_corner_patches(Detection &result, const Vector<bool> &is_rung)
{
  /* Where strips meet, Blender's bevel fills the corner with a vertex mesh: faces that are not
   * strips, bordered by the strips' end rungs. A region of such faces is a corner patch when it
   * joins two or more strip cross-sections (stretches) and is either enclosed by strip ends on
   * every side (the fill between them, however large: where concave and convex bevels meet it
   * spans about twice their width) or, when an unbeveled edge also runs into the corner, no larger
   * than the strips are wide. The end of a single bevel on a face of its own (one stretch) is not
   * a corner, and a support face is never enclosed (its rim has rails and plain edges). */
  const int face_count = bm_->totface;
  Vector<int> region(face_count, -1);
  BMIter iter;
  BMFace *f;
  int next_region = 0;
  BM_ITER_MESH (f, &iter, bm_, BM_FACES_OF_MESH) {
    const int fi = BM_elem_index_get(f);
    if (strip_entry_[fi] != nullptr || region[fi] != -1) {
      continue;
    }
    bool touches_rung = false;
    BMLoop *l_iter = BM_FACE_FIRST_LOOP(f);
    BMLoop *l_first = l_iter;
    do {
      touches_rung |= is_rung[BM_elem_index_get(l_iter->e)];
    } while ((l_iter = l_iter->next) != l_first);
    if (!touches_rung) {
      continue;
    }
    const int id = next_region++;
    Vector<BMFace *> members = {f};
    region[fi] = id;
    Set<int> stretches;
    float widest_span = 0.0f;
    bool small = true;
    /* Every edge from the region to a face outside it is a strip's end rung. */
    bool enclosed = true;
    /* First the strips it borders (their spans bound the corner's size), then its faces. Only
     * small faces join the region, so an oversized one can only be the face it starts from. */
    for (int m = 0; m < members.size(); m++) {
      BMLoop *l = BM_FACE_FIRST_LOOP(members[m]), *first = l;
      do {
        if (BM_edge_is_manifold(l->e) && is_rung[BM_elem_index_get(l->e)]) {
          const int oi = BM_elem_index_get(l->radial_next->f);
          if (strip_entry_[oi] != nullptr) {
            stretches.add(strip_claim_[oi]);
            widest_span = std::max(widest_span, strip_span_[oi]);
          }
        }
      } while ((l = l->next) != first);
      if (face_extent(members[m]) > params_.support_ratio * widest_span) {
        small = false;
      }
      l = first;
      do {
        if (!BM_edge_is_manifold(l->e)) {
          enclosed = false;
          continue;
        }
        BMFace *other = l->radial_next->f;
        const int oi = BM_elem_index_get(other);
        if (strip_entry_[oi] == nullptr && region[oi] == -1 &&
            face_extent(other) <= params_.support_ratio * widest_span)
        {
          region[oi] = id;
          members.append(other);
        }
      } while ((l = l->next) != first);
    }
    if (!small) {
      for (BMFace *member : members) {
        BMLoop *l = BM_FACE_FIRST_LOOP(member), *first = l;
        do {
          const int oi = BM_elem_index_get(l->radial_next->f);
          if (region[oi] != id && !(is_rung[BM_elem_index_get(l->e)] && strip_entry_[oi] != nullptr)) {
            enclosed = false;
          }
        } while ((l = l->next) != first && enclosed);
      }
    }
    if (stretches.size() >= 2 && (small || enclosed)) {
      result.corner_faces.extend(members);
    }
  }
}

/**
 * A bevel runs along an edge, so a group of strips (joined through corner patches) is at least as
 * long as it is wide. A few small faces between larger ones on a curved surface (a pinched spot
 * of a subdivided model) can look like a cross-section but are no longer than they are wide.
 */
void Detector::drop_short_groups(Detection &result)
{
  const int strip_count = result.strips.size();
  if (strip_count == 0) {
    return;
  }
  /* Groups over strips (index s) and corner faces (strip_count + c), as keep_selected's. */
  const int corner_count = result.corner_faces.size();
  Map<BMFace *, int> owner;
  for (const int s : result.strips.index_range()) {
    for (BMFace *f : result.strips[s].faces) {
      owner.add(f, s);
    }
  }
  for (const int c : result.corner_faces.index_range()) {
    owner.add(result.corner_faces[c], strip_count + c);
  }
  DisjointSet<int> groups(strip_count + corner_count);
  for (const int c : result.corner_faces.index_range()) {
    BMLoop *l = BM_FACE_FIRST_LOOP(result.corner_faces[c]), *l_first = l;
    do {
      if (const int *other = owner.lookup_ptr(l->radial_next->f)) {
        groups.join(strip_count + c, *other);
      }
    } while ((l = l->next) != l_first);
  }
  Vector<float> length(strip_count, 0.0f), width(strip_count, 0.0f);
  for (const int s : result.strips.index_range()) {
    const Strip &strip = result.strips[s];
    float strip_length = 0.0f;
    for (const int i : strip.faces.index_range()) {
      /* A strip face's crossed edges run along the strip; its rungs across it. */
      BMLoop *l = strip_entry_[BM_elem_index_get(strip.faces[i])];
      strip_length += 0.5f * (BM_edge_calc_length(l->e) + BM_edge_calc_length(l->next->next->e));
      width[s] = std::max(width[s], strip_span_[BM_elem_index_get(strip.faces[i])]);
    }
    length[s] = strip_length / float(std::max(strip.segments, 1));
  }
  Vector<float> group_length(strip_count + corner_count, 0.0f);
  Vector<float> group_width(strip_count + corner_count, 0.0f);
  for (const int s : result.strips.index_range()) {
    const int root = groups.find_root(s);
    group_length[root] += length[s];
    group_width[root] = std::max(group_width[root], width[s]);
  }
  Vector<bool> keep(strip_count);
  bool dropped = false;
  for (const int s : result.strips.index_range()) {
    const int root = groups.find_root(s);
    keep[s] = group_length[root] >= group_width[root];
    dropped |= !keep[s];
  }
  if (!dropped) {
    return;
  }
  Vector<Strip> kept;
  for (const int s : result.strips.index_range()) {
    if (keep[s]) {
      kept.append(std::move(result.strips[s]));
    }
  }
  Vector<BMFace *> corners;
  for (const int c : result.corner_faces.index_range()) {
    const int root = groups.find_root(strip_count + c);
    if (group_length[root] >= group_width[root]) {
      corners.append(result.corner_faces[c]);
    }
  }
  result.strips = std::move(kept);
  result.corner_faces = std::move(corners);
}

}  // namespace blender::bmesh::bevel_edit
