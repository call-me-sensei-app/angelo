/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Finding applied bevels (`doc/angelo/bevel_edit.rst`, "How bevels are found").
 *
 * Every manifold edge lies on exactly one *ring*: the sequence of quads reached by crossing a
 * quad from an edge to its opposite edge. A bevel's cross-section is a stretch of such a ring:
 * quads between two *rails* (the edges where the strip meets its supports), every edge in between
 * turning the same way or flat, and supports on both sides that reach further than the strip is
 * wide. Quads joined by flat edges count as one *facet* of the cross-section: a straight chamfer
 * cut into segments (Bevel's profile 0.25) is one facet of several quads, and how wide a strip
 * is means its widest facet. Rings start only at edges that turn and cross flat ones, so a flat
 * region is walked only from a turn beside it, and a stretch only ever starts and ends at a rail
 * that turns. The longest valid stretches win; the quads they hold are strip faces, whose two
 * uncrossed edges (the *rungs*) join the cross-sections along the strip. Faces enclosed by strip
 * rungs alone are corner patches.
 */

#include <algorithm>
#include <cmath>
#include <set>

#include "BLI_disjoint_set.hh"
#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_vector.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit.hh"
#include "bmesh_bevel_edit_detect_intern.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

void Detector::walk(BMLoop *l,
                    Vector<BMFace *> &faces,
                    Vector<BMEdge *> &edges,
                    Vector<BMLoop *> &entry,
                    BMEdge *seed,
                    bool &closed)
{
  while (true) {
    BMFace *f = l->f;
    if (f->len != 4) {
      faces.append(f);
      entry.append(l);
      return;
    }
    faces.append(f);
    entry.append(l);
    BMLoop *l_opp = l->next->next;
    BMEdge *e_opp = l_opp->e;
    if (!walkable(e_opp)) {
      return;
    }
    if (e_opp == seed) {
      closed = true;
      return;
    }
    if (edge_walked_[BM_elem_index_get(e_opp)]) {
      return;
    }
    edge_walked_[BM_elem_index_get(e_opp)] = true;
    if (int(faces.size()) > RING_CAP) {
      /* Left out, all of it: the rest is walked too, never traced again as a shorter ring. */
      mark_walked(l_opp->radial_next, seed);
      return;
    }
    edges.append(e_opp);
    l = l_opp->radial_next;
  }
}

void Detector::mark_walked(BMLoop *l, const BMEdge *seed)
{
  while (l->f->len == 4) {
    BMEdge *e_opp = l->next->next->e;
    if (!walkable(e_opp) || e_opp == seed || edge_walked_[BM_elem_index_get(e_opp)]) {
      return;
    }
    edge_walked_[BM_elem_index_get(e_opp)] = true;
    l = l->next->next->radial_next;
  }
}

Ring Detector::trace(BMEdge *seed)
{
  edge_walked_[BM_elem_index_get(seed)] = true;
  Ring ring;
  Vector<BMFace *> fwd_faces, back_faces;
  Vector<BMEdge *> fwd_edges, back_edges;
  Vector<BMLoop *> fwd_entry, back_entry;
  bool closed = false;
  walk(seed->l->radial_next, fwd_faces, fwd_edges, fwd_entry, seed, closed);
  if (!closed) {
    walk(seed->l, back_faces, back_edges, back_entry, seed, closed);
  }
  /* Order: back faces reversed, then forward faces. */
  for (int i = int(back_faces.size()) - 1; i >= 0; i--) {
    ring.faces.append(back_faces[i]);
    ring.entry_loops.append(back_entry[i]);
    if (i > 0) {
      ring.edges.append(back_edges[i - 1]);
    }
  }
  if (!back_faces.is_empty()) {
    ring.edges.append(seed);
  }
  for (const int i : fwd_faces.index_range()) {
    ring.faces.append(fwd_faces[i]);
    ring.entry_loops.append(fwd_entry[i]);
    if (i < fwd_edges.size()) {
      ring.edges.append(fwd_edges[i]);
    }
  }
  if (closed) {
    ring.edges.append(seed); /* Joins the last face back to the first. */
  }
  ring.closed = closed;
  for (const int i : ring.faces.index_range()) {
    BMLoop *l = ring.entry_loops[i];
    if (ring.faces[i]->len != 4) {
      ring.widths.append(0.0f);
      continue;
    }
    ring.widths.append(quad_width(l->e, l->next->next->e));
  }
  return ring;
}

bool Detector::claim_stretches(const Ring &ring)
{
  const int n = ring.faces.size();
  if (n < 3) {
    return true;
  }
  /* Edge between face k and face k + 1 (cyclic when closed). */
  auto edge_after = [&](const int k) -> BMEdge * {
    if (ring.closed) {
      return ring.edges[((k % n) + n) % n];
    }
    return (k >= 0 && k < ring.edges.size()) ? ring.edges[k] : nullptr;
  };
  auto face_at = [&](const int k) -> int { return ring.closed ? ((k % n) + n) % n : k; };

  struct Stretch {
    int first, last; /* Face positions, inclusive (unwrapped for closed rings). */
    float turn;
  };
  Vector<Stretch> valid;
  /* Scale the search budget with ring length. A densely curved ring with numerous possible
   * supports can otherwise visit and retain a quadratic number of stretches. */
  constexpr int stretch_steps_per_face = 64;
  int steps_left = n * stretch_steps_per_face;
  const int first_start = ring.closed ? 0 : 1;
  const int last_start = ring.closed ? n - 1 : n - 2;
  const int max_len = n - 2;
  for (int i = first_start; i <= last_start; i++) {
    BMEdge *rail_in = edge_after(i - 1);
    if (rail_in == nullptr || flat(rail_in) || ring.widths[face_at(i)] <= 0.0f) {
      continue;
    }
    BMFace *before_face = ring.faces[face_at(i - 1)];
    const float sign = angle(rail_in) > 0.0f ? 1.0f : -1.0f;
    float turn = std::fabs(angle(rail_in));
    float widest = 0.0f;
    float facet = 0.0f; /* Width of the facet so far: the quads since the last edge that turned. */
    float total_width = 0.0f;
    for (int j = i; j < i + max_len; j++) {
      if (steps_left-- == 0) {
        return false;
      }
      const int fj = face_at(j);
      if (!ring.closed && j > n - 2) {
        break;
      }
      const float w = ring.widths[fj];
      if (w <= 0.0f) {
        break;
      }
      facet += w;
      widest = std::max(widest, facet);
      total_width += w;
      if (params_.max_width > 0.0f && total_width > params_.max_width) {
        break;
      }
      /* The support before must reach this far for this stretch and every longer one (the
       * widest facet only grows), so none from here can be a bevel when it does not. */
      if (!support_reaches(before_face, rail_in, params_.support_ratio * widest)) {
        break;
      }
      BMEdge *rail_out = edge_after(j);
      if (rail_out == nullptr) {
        break;
      }
      if (flat(rail_out)) {
        continue; /* The facet goes on; a stretch never ends on a flat edge. */
      }
      if (angle(rail_out) * sign <= 0.0f) {
        break;
      }
      facet = 0.0f;
      turn += std::fabs(angle(rail_out));
      if (turn > params_.max_turn) {
        break;
      }
      const int before = face_at(i - 1), after = face_at(j + 1);
      if (before == after && ring.closed) {
        break;
      }
      const float need = params_.support_ratio * widest;
      if (support_reaches(ring.faces[after], rail_out, need)) {
        valid.append({i, j, sign * turn});
      }
    }
  }
  if (valid.is_empty()) {
    return true;
  }
  std::stable_sort(valid.begin(), valid.end(), [](const Stretch &a, const Stretch &b) {
    return (a.last - a.first) > (b.last - b.first);
  });
  /* Check an entire interval for overlap in one lookup. On a closed ring a candidate can
   * extend past the last face, so mirror occupied positions into its unwrapped second lap. */
  std::set<int> taken;
  auto take = [&](const int k) {
    taken.insert(k);
    if (ring.closed) {
      taken.insert(k + n);
    }
  };
  for (const int k : ring.faces.index_range()) {
    if (strip_entry_[BM_elem_index_get(ring.faces[k])] != nullptr) {
      take(k);
    }
  }
  for (const Stretch &s : valid) {
    const auto hit = taken.lower_bound(s.first);
    if (hit != taken.end() && *hit <= s.last) {
      continue;
    }
    claims_.append({});
    Claim &claim = claims_.last();
    claim.before = ring.faces[face_at(s.first - 1)];
    claim.after = ring.faces[face_at(s.last + 1)];
    float span = 0.0f;
    for (int k = s.first; k <= s.last; k++) {
      span += ring.widths[face_at(k)];
    }
    for (int k = s.first; k <= s.last; k++) {
      const int fk = face_at(k);
      claim.faces.append(ring.faces[fk]);
      strip_claim_[BM_elem_index_get(ring.faces[fk])] = int(claims_.size()) - 1;
      strip_span_[BM_elem_index_get(ring.faces[fk])] = span;
      take(fk);
      const int fi = BM_elem_index_get(ring.faces[fk]);
      strip_entry_[fi] = ring.entry_loops[fk];
      strip_segments_[fi] = s.last - s.first + 1;
      strip_turn_[fi] = s.turn;
    }
  }
  return true;
}

Detection Detector::run()
{
  Detection result;
  BM_mesh_elem_index_ensure(bm_, BM_EDGE | BM_FACE);
  edges_.resize(bm_->totedge);
  edge_walked_ = Vector<bool>(bm_->totedge, false);
  strip_entry_ = Vector<BMLoop *>(bm_->totface, nullptr);
  strip_segments_ = Vector<int>(bm_->totface, 0);
  strip_turn_ = Vector<float>(bm_->totface, 0.0f);
  strip_claim_ = Vector<int>(bm_->totface, -1);
  strip_span_ = Vector<float>(bm_->totface, 0.0f);

  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm_, BM_EDGES_OF_MESH) {
    EdgeInfo &info = edges_[BM_elem_index_get(e)];
    info.manifold = BM_edge_is_manifold(e);
    if (info.manifold) {
      info.angle = BM_edge_calc_face_angle_signed(e);
      info.flat = std::fabs(info.angle) < params_.flat_angle;
    }
  }
  find_flat_regions();
  BM_ITER_MESH (e, &iter, bm_, BM_EDGES_OF_MESH) {
    if (!crossable(e) || edge_walked_[BM_elem_index_get(e)]) {
      continue;
    }
    const Ring ring = trace(e);
    if (ring.faces.size() > RING_CAP || !claim_stretches(ring)) {
      result.rings_skipped++;
    }
  }

  /* A stretch held between faces of other stretches is where strips meet (its "supports" are
   * the strips' flat ends): those faces are left to the corner patches. Decided on the state
   * before any is undone, so the order rings were walked in does not matter. */
  Vector<int> demote;
  for (const int c : claims_.index_range()) {
    if (strip_entry_[BM_elem_index_get(claims_[c].before)] != nullptr ||
        strip_entry_[BM_elem_index_get(claims_[c].after)] != nullptr)
    {
      demote.append(c);
    }
  }
  for (const int c : demote) {
    for (BMFace *df : claims_[c].faces) {
      strip_entry_[BM_elem_index_get(df)] = nullptr;
    }
  }

  /* Rungs: the two uncrossed edges of each strip face. */
  Vector<bool> is_rung(bm_->totedge, false);
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm_, BM_FACES_OF_MESH) {
    if (BMLoop *l = strip_entry_[BM_elem_index_get(f)]) {
      is_rung[BM_elem_index_get(l->next->e)] = true;
      is_rung[BM_elem_index_get(l->prev->e)] = true;
    }
  }
  find_corner_patches(result, is_rung);

  /* Strips: the faces of one stretch (across), and strip faces sharing a rung (along). */
  DisjointSet<int> sets(bm_->totface);
  for (const int c : claims_.index_range()) {
    const Claim &claim = claims_[c];
    if (strip_entry_[BM_elem_index_get(claim.faces[0])] == nullptr) {
      continue; /* Demoted. */
    }
    for (BMFace *cf : claim.faces) {
      sets.join(BM_elem_index_get(claim.faces[0]), BM_elem_index_get(cf));
    }
  }
  BM_ITER_MESH (f, &iter, bm_, BM_FACES_OF_MESH) {
    BMLoop *l = strip_entry_[BM_elem_index_get(f)];
    if (l == nullptr) {
      continue;
    }
    for (BMLoop *rung : {l->next, l->prev}) {
      BMFace *other = rung->radial_next->f;
      BMLoop *other_entry = strip_entry_[BM_elem_index_get(other)];
      if (other != f && other_entry != nullptr &&
          (other_entry->next->e == rung->e || other_entry->prev->e == rung->e))
      {
        sets.join(BM_elem_index_get(f), BM_elem_index_get(other));
      }
    }
  }
  Map<int, int> strip_of_root;
  BM_ITER_MESH (f, &iter, bm_, BM_FACES_OF_MESH) {
    const int fi = BM_elem_index_get(f);
    BMLoop *l = strip_entry_[fi];
    if (l == nullptr) {
      continue;
    }
    const int index = strip_of_root.lookup_or_add_cb(sets.find_root(fi), [&]() {
      result.strips.append({});
      return int(result.strips.size()) - 1;
    });
    Strip &strip = result.strips[index];
    strip.faces.append(f);
    strip.rungs.append({l->next->e, l->prev->e});
    strip.turn += strip_turn_[fi];
  }
  for (Strip &strip : result.strips) {
    Map<int, int> votes;
    for (BMFace *sf : strip.faces) {
      votes.lookup_or_add(strip_segments_[BM_elem_index_get(sf)], 0)++;
    }
    int best = 0;
    for (const auto item : votes.items()) {
      if (item.value > best) {
        best = item.value;
        strip.segments = item.key;
      }
    }
    strip.turn /= float(strip.faces.size());
    strip.cross_sections = int(strip.faces.size()) / std::max(strip.segments, 1) + 1;
  }
  drop_short_groups(result);
  return result;
}

Detection detect(BMesh *bm, const DetectParams &params)
{
  const TrianglePairs pairs = params.pair_triangles ?
                                  pair_triangles(bm, params.flat_angle, params.skip_hidden) :
                                  TrianglePairs{};
  Detector detector(bm, params);
  Detection result = detector.run();
  result.pair_layer = pairs.layer;
  if (params.only_selected) {
    keep_selected(bm, result);
  }
  if (params.skip_hidden) {
    drop_hidden(bm, result);
  }
  if (pairs.count > 0) {
    /* Pairs in no bevel go back to being triangles now; the rest stay joined for #unbevel. */
    Set<BMFace *> bevel;
    for (const Strip &strip : result.strips) {
      bevel.add_multiple(strip.faces);
    }
    bevel.add_multiple(result.corner_faces);
    split_pairs_except(bm, pairs.layer, bevel, bevel.is_empty());
    result.pairs_joined = pairs.count;
    result.pair_layer = bevel.is_empty() ? -1 : pairs.layer;
    BM_mesh_normals_update(bm);
  }
  return result;
}

}  // namespace blender::bmesh::bevel_edit
