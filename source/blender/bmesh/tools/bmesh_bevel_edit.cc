/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Collapsing found bevels back to sharp edges and building them again
 * (`doc/angelo/bevel_edit.rst`, "Removing a bevel" and "Changing a bevel").
 *
 * Every cross-section of a strip (the vertices joined by its rungs) and every corner patch becomes
 * one *cluster*. A cluster's new position is where the planes of the support faces around it meet,
 * found by least squares with a tiny pull towards the cluster's centre, so that two planes give
 * the point of their line nearest the cross-section (where the sharp edge was) and three or more
 * give the corner. The clusters are then welded with Blender's `weld_verts`, which removes the
 * strip's faces as they collapse and joins the supports along the restored edge.
 */

#include <algorithm>
#include <array>
#include <cmath>

#include "BLI_disjoint_set.hh"
#include "BLI_map.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

int count_non_manifold_edges(BMesh *bm)
{
  int count = 0;
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    count += BM_edge_is_manifold(e) ? 0 : 1;
  }
  return count;
}

static UnbevelResult unbevel_impl(BMesh *bm,
                                 const Detection &detection,
                                 const UnbevelParams &params,
                                 const RebevelParams *rebuild,
                                 BMesh *paired,
                                 const float flat_angle)
{
  UnbevelResult result;
  result.faces_before = bm->totface;
  result.non_manifold_before = count_non_manifold_edges(bm);
  result.measured = detection.strips;
  BM_mesh_elem_index_ensure(paired != nullptr ? paired : bm, BM_VERT);

  Set<BMFace *> bevel_faces;
  for (const Strip &strip : detection.strips) {
    bevel_faces.add_multiple(strip.faces);
  }
  bevel_faces.add_multiple(detection.corner_faces);

  /* Clusters: rung endpoints of each strip face, all vertices of each corner face. */
  DisjointSet<int> verts(bm->totvert);
  /* In a fixed order (the detection's), so the result never depends on where the heap put things. */
  Vector<BMVert *> touched;
  Vector<bool> is_touched(bm->totvert, false);
  auto touch = [&](BMVert *v) {
    if (!is_touched[BM_elem_index_get(v)]) {
      is_touched[BM_elem_index_get(v)] = true;
      touched.append(v);
    }
  };
  for (const Strip &strip : detection.strips) {
    for (const std::array<BMEdge *, 2> &rungs : strip.rungs) {
      for (BMEdge *rung : rungs) {
        verts.join(BM_elem_index_get(rung->v1), BM_elem_index_get(rung->v2));
        touch(rung->v1);
        touch(rung->v2);
      }
    }
  }
  Set<BMVert *> corner_verts;
  for (BMFace *f : detection.corner_faces) {
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      verts.join(BM_elem_index_get(l->v), BM_elem_index_get(f->l_first->v));
      touch(l->v);
      corner_verts.add(l->v);
    } while ((l = l->next) != first);
  }
  Map<int, int> cluster_of_root;
  Vector<Cluster> clusters;
  for (BMVert *v : touched) {
    const int root = verts.find_root(BM_elem_index_get(v));
    const int c = cluster_of_root.lookup_or_add_cb(root, [&]() {
      clusters.append({});
      return int(clusters.size()) - 1;
    });
    clusters[c].verts.append(v);
    clusters[c].corner |= corner_verts.contains(v);
  }
  auto cluster_of = [&](BMVert *v) {
    return cluster_of_root.lookup(verts.find_root(BM_elem_index_get(v)));
  };

  /* Groups: clusters joined through any bevel face. Solve all, refuse a group as a whole. */
  DisjointSet<int> groups(std::max<int64_t>(clusters.size(), 1));
  for (BMFace *f : bevel_faces) {
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      groups.join(cluster_of(l->v), cluster_of(f->l_first->v));
    } while ((l = l->next) != first);
  }
  Set<int> refused;
  Set<int> all_groups;
  const Set<int> parent_vertices(params.parent_vertices);
  /* The original vertex index lives on the mesh being edited (#BM_mesh_copy does not carry it to
   * the paired copy, whose vertices keep the same order and indices). Without it, refuse every
   * group when anything is bound: an unknown index cannot be shown safe. */
  const int original_index = CustomData_get_offset(&bm->vdata, CD_SHAPE_KEYINDEX);
  if (paired != nullptr && !parent_vertices.is_empty()) {
    BM_mesh_elem_table_ensure(bm, BM_VERT);
  }
  auto original_of = [&](BMVert *v) {
    BMVert *source = paired != nullptr ? BM_vert_at_index(bm, BM_elem_index_get(v)) : v;
    return BM_ELEM_CD_GET_INT(source, original_index);
  };
  for (const int c : clusters.index_range()) {
    const int group = groups.find_root(c);
    all_groups.add(group);
    Cluster &cluster = clusters[c];
    const bool bound = !parent_vertices.is_empty() &&
                       (original_index == -1 ||
                        std::any_of(cluster.verts.begin(), cluster.verts.end(), [&](BMVert *v) {
                          return parent_vertices.contains(original_of(v));
                        }));
    const Refusal refusal = bound ? Refusal::VertexParent :
                                    solve_cluster(cluster, bevel_faces, flat_angle);
    cluster.solved = refusal == Refusal::None;
    /* A group counts once, under the first reason found for it. */
    if (!cluster.solved && refused.add(group)) {
      result.refused_by[int(refusal)]++;
    }
  }
  /* Rebuild's reproduction gate (#reproduction_gate): a group that does not come back as it is
   * refuses; As Now also refuses a group whose own profile does not. */
  if (rebuild != nullptr) {
    const auto refuse = [&](const Span<int> vertices, const Refusal reason) {
      if (vertices.is_empty()) {
        return;
      }
      const Set<int> marked(vertices);
      for (const int c : clusters.index_range()) {
        const bool hit = std::any_of(clusters[c].verts.begin(),
                                     clusters[c].verts.end(),
                                     [&](BMVert *v) { return marked.contains(BM_elem_index_get(v)); });
        if (hit && refused.add(groups.find_root(c))) {
          result.refused_by[int(reason)]++;
        }
      }
    };
    refuse(rebuild->unreproduced_vertices, Refusal::NotReproduced);
    if (rebuild->profile < 0.0f) {
      refuse(rebuild->unverified_vertices, Refusal::RebuildSettings);
    }
  }
  /* Measure each strip (width, profile) from its own cross-sections, and note the sharp edges
   * to find after welding: consecutive cross-sections of a strip face. */
  Map<std::pair<int, int>, int> edge_strip;
  Vector<int> strip_groups(detection.strips.size());
  Vector<Vector<ProfileSample>> interiors;
  if (rebuild != nullptr && rebuild->profile < 0.0f) {
    interiors.resize(detection.strips.size());
  }
  for (const int s : detection.strips.index_range()) {
    const Strip &strip = detection.strips[s];
    const int group = groups.find_root(cluster_of(strip.rungs.first()[0]->v1));
    strip_groups[s] = group;
    if (refused.contains(group)) {
      continue;
    }
    /* The bevel's corner fill can move end samples. Keep their readings for strips with no
     * interior evidence, but fit a common curve only to cross-sections along the strips. */
    Vector<float> widths, profiles, end_profiles;
    /* The strip's own rungs, by vertex: each connected chain of them is one cross-section, from
     * rail to rail (its two ends). */
    Map<BMVert *, Vector<BMVert *>> rung_links;
    /* Per rung: the clusters of its own cross-section and of the face's other one, so a chain
     * can find the restored edge's line (at a corner, its cluster is the corner, not the edge). */
    Map<BMEdge *, std::pair<int, int>> rung_line;
    for (const int i : strip.faces.index_range()) {
      const std::array<BMEdge *, 2> &rungs = strip.rungs[i];
      const int c0 = cluster_of(rungs[0]->v1), c1 = cluster_of(rungs[1]->v1);
      edge_strip.add({std::min(c0, c1), std::max(c0, c1)}, s);
      rung_line.add(rungs[0], {c0, c1});
      rung_line.add(rungs[1], {c1, c0});
      for (BMEdge *rung : rungs) {
        /* Both keys first: adding one may grow the map and move every slot, so a reference taken
         * before the second add could point at freed memory. */
        rung_links.lookup_or_add_default(rung->v1);
        rung_links.lookup_or_add_default(rung->v2);
        Vector<BMVert *> &l1 = rung_links.lookup(rung->v1);
        Vector<BMVert *> &l2 = rung_links.lookup(rung->v2);
        if (!l1.contains(rung->v2)) {
          l1.append(rung->v2);
          l2.append(rung->v1);
        }
      }
      /* Width: each rail vertex's distance from the restored edge (Blender's Offset). A rail is
       * one of the face's two crossed edges whose other face is a support. */
      if (c0 == c1 || !clusters[c0].solved || !clusters[c1].solved ||
          len_squared_v3v3(clusters[c0].co, clusters[c1].co) < 1e-20f)
      {
        continue;
      }
      BMLoop *l = BM_FACE_FIRST_LOOP(strip.faces[i]), *first = l;
      do {
        if (ELEM(l->e, rungs[0], rungs[1]) || !BM_edge_is_manifold(l->e)) {
          continue;
        }
        BMFace *other = l->radial_next->f;
        if (bevel_faces.contains(other)) {
          continue;
        }
        for (BMVert *v : {l->e->v1, l->e->v2}) {
          widths.append(
              std::sqrt(dist_squared_to_line_v3(v->co, clusters[c0].co, clusters[c1].co)));
        }
      } while ((l = l->next) != first);
    }
    Strip &measured = result.measured[s];
    measured.cross_sections = 0;
    Set<BMVert *> visited;
    for (const auto item : rung_links.items()) {
      if (item.value.size() != 1 || visited.contains(item.key)) {
        continue; /* Start each chain at one of its ends. */
      }
      Vector<BMVert *> chain = {item.key};
      visited.add(item.key);
      while (true) {
        BMVert *next = nullptr;
        for (BMVert *n : rung_links.lookup(chain.last())) {
          if (!visited.contains(n)) {
            next = n;
          }
        }
        if (next == nullptr) {
          break;
        }
        visited.add(next);
        chain.append(next);
      }
      if (rung_links.lookup(chain.last()).size() != 1 || chain.size() < 2) {
        continue; /* Not a simple chain from rail to rail. */
      }
      measured.cross_sections++;
      BMEdge *first_rung = BM_edge_exists(chain[0], chain[1]);
      const std::pair<int, int> *line = first_rung ? rung_line.lookup_ptr(first_rung) : nullptr;
      if (line == nullptr || chain.size() < 3 || !clusters[line->first].solved ||
          !clusters[line->second].solved ||
          len_squared_v3v3(clusters[line->first].co, clusters[line->second].co) < 1e-20f)
      {
        continue;
      }
      /* The profile's corner, as the Bevel tool places it: the point of the restored edge nearest
       * the line through the two rails (where the cross-section meets the edge; at a corner the
       * cross-section may be skewed to the edge). */
      float corner[3], on_rails[3];
      if (isect_line_line_v3(chain[0]->co,
                             chain.last()->co,
                             clusters[line->first].co,
                             clusters[line->second].co,
                             on_rails,
                             corner) == 0)
      {
        continue;
      }
      const Cluster &own = clusters[cluster_of(chain[0])];
      const bool along = !own.corner && own.support_planes == 2 && own.verts.size() == chain.size();
      collect_profile_samples(chain[0]->co,
                              chain.last()->co,
                              corner,
                              chain.as_span().drop_front(1).drop_back(1),
                              along ? profiles : end_profiles,
                              along && !interiors.is_empty() ? &interiors[s] : nullptr);
    }
    if (!widths.is_empty()) {
      float sum = 0.0f;
      for (const float w : widths) {
        sum += w;
      }
      measured.width = sum / float(widths.size());
    }
    if (!interiors.is_empty()) {
      if (measured.width > 0.0f) {
        const float inverse_width_squared = 1.0f / (measured.width * measured.width);
        for (ProfileSample &sample : interiors[s]) {
          sample.uu *= inverse_width_squared;
          sample.uv *= inverse_width_squared;
          sample.vv *= inverse_width_squared;
          sample.plane_distance_squared *= inverse_width_squared;
        }
      }
      else {
        interiors[s].clear();
      }
    }
    if (profiles.is_empty()) {
      profiles = std::move(end_profiles);
    }
    if (!profiles.is_empty()) {
      std::sort(profiles.begin(), profiles.end());
      measured.profile = profiles[profiles.size() / 2];
    }
  }

  if (rebuild != nullptr) {
    result.refused_by[int(Refusal::RebuildSettings)] += choose_rebuild_settings(
        result.measured, strip_groups, interiors, *rebuild, refused);
  }
  for (const int c : clusters.index_range()) {
    if (refused.contains(groups.find_root(c))) {
      for (BMVert *v : clusters[c].verts) {
        result.refused_vertices.append(BM_elem_index_get(v));
      }
    }
  }
  result.groups = all_groups.size() - refused.size();
  result.groups_refused = refused.size();
  for (const int group : strip_groups) {
    result.strips += !refused.contains(group);
  }
  if (paired != nullptr) {
    BM_mesh_elem_table_ensure(bm, BM_VERT);
    bevel_faces.clear();
    bevel_faces.add_multiple(original_bevel_faces(bm, paired, detection));
    for (Cluster &cluster : clusters) {
      for (BMVert *&vert : cluster.verts) {
        vert = BM_vert_at_index(bm, BM_elem_index_get(vert));
      }
    }
  }
  else if (detection.pair_layer != -1) {
    Set<BMFace *> collapsing;
    for (BMFace *face : bevel_faces) {
      if (!refused.contains(groups.find_root(cluster_of(BM_FACE_FIRST_LOOP(face)->v)))) {
        collapsing.add(face);
      }
    }
    /* Restore surviving pairs before weld can copy their loop data into new topology. The
     * remaining quads consist only of vertices in the same cluster or the same two rungs. */
    split_pairs_except(bm, detection.pair_layer, collapsing, true);
  }

  /* The supports' UVs where their corners move (fitted before anything moves). */
  Set<int> moving;
  Map<BMVert *, int> cluster_of_vert;
  for (const int c : clusters.index_range()) {
    if (!refused.contains(groups.find_root(c))) {
      moving.add(c);
      for (BMVert *v : clusters[c].verts) {
        cluster_of_vert.add(v, c);
      }
    }
  }
  Vector<UvUpdate> uv_updates;
  plan_support_uvs(bm, clusters, moving, bevel_faces, cluster_of_vert, uv_updates);
  for (const UvUpdate &update : uv_updates) {
    copy_v2_v2(BM_ELEM_CD_GET_FLOAT_P(update.loop, update.offset), update.uv);
  }

  const Vector<WeldEdgeData> edge_data = merge_weld_attributes(
      bm, clusters, cluster_of_vert, bevel_faces);
  /* Move and weld. */
  BMOperator weld;
  BMO_op_init(bm, &weld, BMO_FLAG_DEFAULTS, "weld_verts");
  BMOpSlot *targetmap = BMO_slot_get(weld.slots_in, "targetmap");
  Vector<BMVert *> representative(clusters.size(), nullptr);
  for (const int c : clusters.index_range()) {
    Cluster &cluster = clusters[c];
    if (refused.contains(groups.find_root(c))) {
      continue;
    }
    result.max_plane_error = std::max(result.max_plane_error, cluster.plane_error);
    BMVert *rep = cluster.verts[0];
    representative[c] = rep;
    for (BMVert *v : cluster.verts) {
      result.max_move = std::max(result.max_move, len_v3v3(v->co, cluster.co));
      if (v != rep) {
        BMO_slot_map_elem_insert(&weld, targetmap, v, rep);
      }
    }
    copy_v3_v3(rep->co, cluster.co);
  }
  if (!moving.is_empty()) {
    BMO_op_exec(bm, &weld);
  }
  BMO_op_finish(bm, &weld);
  apply_weld_edge_data(bm, edge_data);

  for (const auto item : edge_strip.items()) {
    BMVert *a = representative[item.key.first], *b = representative[item.key.second];
    if (a == nullptr || b == nullptr || a == b) {
      continue;
    }
    if (BMEdge *e = BM_edge_exists(a, b)) {
      result.sharp_edges.append(e);
      result.sharp_edge_strip.append(item.value);
      if (params.mark_sharp) {
        BM_elem_flag_disable(e, BM_ELEM_SMOOTH);
      }
    }
  }
  result.restored_edges = result.sharp_edges.size();
  /* The strips' faces and rungs were welded away: keep only what was measured. */
  for (Strip &measured : result.measured) {
    measured.faces.clear();
    measured.rungs.clear();
  }
  BM_mesh_normals_update(bm);
  result.faces_after = bm->totface;
  result.non_manifold_after = count_non_manifold_edges(bm);
  return result;
}

UnbevelResult unbevel(BMesh *bm,
                     const Detection &detection,
                     const UnbevelParams &params,
                     BMesh *paired,
                     const float flat_angle)
{
  return unbevel_impl(bm, detection, params, nullptr, paired, flat_angle);
}

UnbevelResult unbevel_for_rebuild(BMesh *bm,
                                 const Detection &detection,
                                 const RebevelParams &params,
                                 BMesh *paired,
                                 const float flat_angle)
{
  UnbevelParams remove;
  remove.mark_sharp = false;
  remove.parent_vertices = params.parent_vertices;
  return unbevel_impl(bm, detection, remove, &params, paired, flat_angle);
}

}  // namespace blender::bmesh::bevel_edit
