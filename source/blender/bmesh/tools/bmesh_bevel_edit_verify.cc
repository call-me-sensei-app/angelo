/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Rebuild's reproduction gate (`doc/angelo/bevel_edit.rst`, "Changing a bevel"): a bevel group
 * the kernel cannot rebuild as it is must not be rebuilt differently. Rebuilding every bevel with
 * its own measured settings must give back the same bevel faces and vertices (counts, per group),
 * or the group refuses before anything is written. As Now also keeps each bevel's own profile, read
 * from its corners alone when it has no cross-sections of its own; that reading can be biased
 * where supports meet at other than right angles, so As Now further requires every original strip
 * and corner vertex to lie on the rebuilt bevel.
 */

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <optional>

#include "BLI_disjoint_set.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_map.hh"
#include "BLI_math_constants.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

namespace {

using Point = std::array<float, 3>;

/** Triangles with a value each (a group), for nearest-point queries. */
struct Triangles {
  Vector<Point> co;
  Vector<int> value;
  BVHTree *tree = nullptr;

  Triangles() = default;
  Triangles(const Triangles &) = delete;
  Triangles &operator=(const Triangles &) = delete;
  void add_face(BMFace *f, const int v)
  {
    BMLoop *first = BM_FACE_FIRST_LOOP(f);
    for (BMLoop *l = first->next; l->next != first; l = l->next) {
      for (const BMLoop *corner : {first, l, l->next}) {
        co.append({corner->v->co[0], corner->v->co[1], corner->v->co[2]});
      }
      value.append(v);
    }
  }
  void build()
  {
    const int count = int(value.size());
    if (count == 0) {
      return;
    }
    tree = BLI_bvhtree_new(count, 0.0f, 2, 6);
    for (int i = 0; i < count; i++) {
      BLI_bvhtree_insert(tree, i, co[3 * i].data(), 3);
    }
    BLI_bvhtree_balance(tree);
  }
  ~Triangles()
  {
    if (tree != nullptr) {
      BLI_bvhtree_free(tree);
    }
  }
  /** The nearest triangle's index and squared distance, or -1; among those valued `only` when it is
   * not -1, with the closest point in `r_closest` when given. */
  std::pair<int, float> nearest(const float point[3],
                                const int only = -1,
                                float *r_closest = nullptr,
                                const int exclude = -1,
                                const float max_distance_squared = FLT_MAX) const
  {
    if (tree == nullptr) {
      return {-1, FLT_MAX};
    }
    struct Query {
      const Triangles *self;
      int only;
      int exclude;
    } query{this, only, exclude};
    BVHTreeNearest found;
    found.index = -1;
    /* A bound prunes the tree walk: with `exclude`, a query near only its own group's faces would
     * otherwise visit every leaf. */
    found.dist_sq = max_distance_squared;
    BLI_bvhtree_find_nearest(
        tree,
        point,
        &found,
        [](void *userdata, const int index, const float co[3], BVHTreeNearest *nearest) {
          const Query &query = *static_cast<const Query *>(userdata);
          const Triangles &self = *query.self;
          if ((query.only != -1 && self.value[index] != query.only) ||
              (query.exclude != -1 && self.value[index] == query.exclude))
          {
            return;
          }
          float closest[3];
          closest_on_tri_to_point_v3(closest,
                                     co,
                                     self.co[3 * index].data(),
                                     self.co[3 * index + 1].data(),
                                     self.co[3 * index + 2].data());
          const float distance_squared = len_squared_v3v3(co, closest);
          if (distance_squared < nearest->dist_sq) {
            nearest->index = index;
            nearest->dist_sq = distance_squared;
            copy_v3_v3(nearest->co, closest);
          }
        },
        &query);
    if (r_closest != nullptr && found.index != -1) {
      copy_v3_v3(r_closest, found.co);
    }
    return {found.index, found.dist_sq};
  }
};

/** One bevel strip, or one corner face: its vertices (index, position) and its group. */
struct Unit {
  Vector<int> index;
  Vector<Point> co;
  int strip = -1;
  int group = 0;
  float width = 0.0f;
};

}  // namespace

/** The original bevels, read before a rebuild changes anything. */
struct ReproductionSnapshot {
  Vector<Unit> units;
  /** Per group: its bevel faces and distinct vertices. */
  Vector<int> group_faces, group_verts;
  /** The original bevel faces' triangles, valued by group. */
  Triangles original;
};

namespace {

Unit unit_of(Span<BMFace *> faces)
{
  Unit unit;
  Set<BMVert *> seen;
  for (BMFace *f : faces) {
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      if (seen.add(l->v)) {
        unit.index.append(BM_elem_index_get(l->v));
        unit.co.append({l->v->co[0], l->v->co[1], l->v->co[2]});
      }
    } while ((l = l->next) != first);
  }
  return unit;
}

}  // namespace

ReproductionSnapshotPtr reproduction_snapshot(BMesh *read, const Detection &found)
{
  ReproductionSnapshotPtr snapshot(new ReproductionSnapshot());
  BM_mesh_elem_index_ensure(read, BM_VERT);
  Vector<Vector<BMFace *>> unit_faces;
  for (const int s : found.strips.index_range()) {
    snapshot->units.append(unit_of(found.strips[s].faces));
    snapshot->units.last().strip = s;
    unit_faces.append(found.strips[s].faces);
  }
  for (BMFace *f : found.corner_faces) {
    snapshot->units.append(unit_of(Span<BMFace *>(&f, 1)));
    unit_faces.append({f});
  }
  /* Groups: units sharing a vertex (strips joined through their corners). */
  Vector<Unit> &units = snapshot->units;
  DisjointSet<int> join(std::max<int64_t>(units.size(), 1));
  Map<int, int> unit_of_vert;
  for (const int u : units.index_range()) {
    for (const int v : units[u].index) {
      const int other = unit_of_vert.lookup_or_add(v, u);
      join.join(other, u);
    }
  }
  Map<int, int> group_of_root;
  for (const int u : units.index_range()) {
    units[u].group = group_of_root.lookup_or_add_cb(join.find_root(u), [&]() {
      snapshot->group_faces.append(0);
      snapshot->group_verts.append(0);
      return int(snapshot->group_faces.size()) - 1;
    });
  }
  Vector<Set<int>> verts(snapshot->group_faces.size());
  for (const int u : units.index_range()) {
    const int g = units[u].group;
    snapshot->group_faces[g] += int(unit_faces[u].size());
    verts[g].add_multiple(units[u].index);
    for (BMFace *f : unit_faces[u]) {
      snapshot->original.add_face(f, g);
    }
  }
  for (const int g : verts.index_range()) {
    snapshot->group_verts[g] = int(verts[g].size());
  }
  snapshot->original.build();
  return snapshot;
}

void ReproductionSnapshotDeleter::operator()(ReproductionSnapshot *snapshot) const
{
  delete snapshot;
}

ReproductionGate judge_reproduction(const ReproductionSnapshot &snapshot, const RebevelResult &rebuilt)
{
  ReproductionGate gate;
  Vector<Unit> units = snapshot.units;
  /* The scatter the profile fit already admits between corner readings (#corner_scatter in the
   * diagonal intercept, on either side of the group's choice: twice it, and sqrt(2) widths along the
   * profile's diagonal). A bevel rebuilt at its true profile usually matches to rounding; a biased
   * corner reading misses by several times this. */
  const float allowance = 2.0f * corner_scatter * float(M_SQRT2);
  /* Widths: a strip's own measured width; a corner face takes the widest strip it reaches through
   * shared vertices (directly, or across other corner faces of the same patch). */
  Map<int, float> width_of_vert;
  for (Unit &unit : units) {
    if (unit.strip >= 0 && unit.strip < int(rebuilt.unbevel.measured.size())) {
      unit.width = rebuilt.unbevel.measured[unit.strip].width;
      for (const int v : unit.index) {
        float &width = width_of_vert.lookup_or_add(v, 0.0f);
        width = std::max(width, unit.width);
      }
    }
  }
  for (bool changed = true; changed;) {
    changed = false;
    for (Unit &unit : units) {
      if (unit.strip >= 0) {
        continue;
      }
      float width = unit.width;
      for (const int v : unit.index) {
        width = std::max(width, width_of_vert.lookup_default(v, 0.0f));
      }
      if (width > unit.width) {
        unit.width = width;
        changed = true;
        for (const int v : unit.index) {
          float &own = width_of_vert.lookup_or_add(v, 0.0f);
          own = std::max(own, width);
        }
      }
    }
  }
  /* Topology: each rebuilt face belongs to the group whose original face is nearest its centre. */
  const int groups = int(snapshot.group_faces.size());
  Vector<int> faces(groups, 0);
  Vector<Set<BMVert *>> verts(groups);
  Triangles made;
  Vector<float> group_width(groups, 0.0f);
  for (const Unit &unit : units) {
    group_width[unit.group] = std::max(group_width[unit.group], unit.width);
  }
  /* A face whose centre lies about as near another group's original surface as its own (within
   * the tolerance below) cannot be credited to one of them: both groups refuse, rather than risk
   * two close bevels being judged on each other's faces. */
  Vector<bool> ambiguous(groups, false);
  for (BMFace *f : rebuilt.new_faces) {
    float centre[3];
    BM_face_calc_center_median(f, centre);
    const auto [triangle, distance] = snapshot.original.nearest(centre);
    if (triangle < 0) {
      continue;
    }
    const int g = snapshot.original.value[triangle];
    /* Only a competitor within the close-enough bound matters, so the search is bounded by it. */
    const float bound = std::sqrt(distance) + allowance * group_width[g];
    const auto [other, other_distance] =
        groups > 1 ? snapshot.original.nearest(centre, -1, nullptr, g, bound * bound * (1.0f + 1e-6f) + FLT_MIN) :
                     std::pair<int, float>{-1, FLT_MAX};
    if (other >= 0 && std::sqrt(other_distance) <= bound) {
      ambiguous[g] = true;
      ambiguous[snapshot.original.value[other]] = true;
    }
    made.add_face(f, g);
    faces[g]++;
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      verts[g].add(l->v);
    } while ((l = l->next) != first);
  }
  made.build();
  /* A group the rebuild as it is refused (its bevels share no one setting, or a vertex parent holds
   * it) was left as it was: it cannot be judged this way. One welded without making faces did not
   * come back. */
  const Set<int> left_alone(rebuilt.unbevel.refused_vertices);
  gate.groups.resize(groups);
  for (const Unit &unit : snapshot.units) {
    gate.groups[unit.group].extend(unit.index);
  }
  Vector<bool> group_judged(groups), group_reproduced(groups);
  for (const int g : IndexRange(groups)) {
    const bool refused = std::any_of(gate.groups[g].begin(), gate.groups[g].end(), [&](const int v) {
      return left_alone.contains(v);
    });
    group_judged[g] = !refused;
    group_reproduced[g] = !ambiguous[g] && faces[g] > 0 && faces[g] == snapshot.group_faces[g] &&
                          int(verts[g].size()) == snapshot.group_verts[g];
  }

  /* Every vertex must come back. Other counts refuse every Rebuild; a vertex off is judged by
   * #reproduction_gate, which tells a biased corner reading (some profile brings it back) from a
   * rebuild that misses at any profile. */
  for (const Unit &unit : units) {
    if (!group_judged[unit.group]) {
      gate.unjudged.extend(unit.index);
      continue;
    }
    if (!group_reproduced[unit.group] || !(unit.width > 0.0f)) {
      gate.unreproduced.extend(unit.index);
      continue;
    }
    bool kept = true;
    const float tolerance = allowance * unit.width;
    for (int i = 0; kept && i < int(unit.co.size()); i++) {
      /* On the group's own rebuilt faces. Each coordinate's float rounding (at its own magnitude) is
       * taken off that coordinate's offset only, so a far placement along one axis cannot hide an
       * error along another. */
      const float *co = unit.co[i].data();
      float closest[3];
      const auto [triangle, distance_squared] = made.nearest(co, unit.group, closest);
      if (triangle == -1) {
        kept = false;
        break;
      }
      float excess_squared = 0.0f;
      for (int k = 0; k < 3; k++) {
        const float rounding = 8.0f * FLT_EPSILON *
                               std::max({std::fabs(co[k]), std::fabs(closest[k]), unit.width});
        const float excess = std::max(0.0f, std::fabs(co[k] - closest[k]) - rounding);
        excess_squared += excess * excess;
      }
      kept = excess_squared <= tolerance * tolerance;
    }
    if (!kept) {
      gate.unverified.extend(unit.index);
    }
  }
  for (Vector<int> *list : {&gate.unreproduced, &gate.unverified, &gate.unjudged}) {
    std::sort(list->begin(), list->end());
    list->resize(std::unique(list->begin(), list->end()) - list->begin());
  }
  return gate;
}

namespace {

/** Rebuild every bevel of a copy of `bm` with its own width and segments, and `profile` (< 0: each
 * group's own), and judge the result against the original. */
ReproductionGate round_trip(BMesh *bm,
                            const DetectParams &detect_params,
                            const RebevelParams &params,
                            const float profile)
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
  const Detection found = detect(read, detect_params);
  /* The copies keep the mesh's vertex order, so an index here is the same vertex in `bm`. */
  const ReproductionSnapshotPtr snapshot = reproduction_snapshot(read, found);
  RebevelParams as_is;
  as_is.profile = profile;
  as_is.clamp_overlap = params.clamp_overlap;
  as_is.parent_vertices = params.parent_vertices;
  const RebevelResult rebuilt = rebevel(copy, found, as_is, paired, detect_params.flat_angle);
  ReproductionGate gate = judge_reproduction(*snapshot, rebuilt);
  if (paired != nullptr) {
    BM_mesh_free(paired);
  }
  BM_mesh_free(copy);
  return gate;
}

}  // namespace

ReproductionGate reproduction_gate(BMesh *bm, const DetectParams &detect_params, const RebevelParams &params)
{
  if (std::optional<ReproductionGate> cached = cached_reproduction(bm, detect_params, params)) {
    /* The same Segments-only policy as below: set Segments pass the kernel's shared-settings check,
     * so a group the own trial left alone would be written unjudged. */
    if (params.profile < 0.0f && params.segments > 0) {
      cached->unreproduced.extend(cached->unjudged);
    }
    return *cached;
  }
  ReproductionGate gate = round_trip(bm, detect_params, params, -1.0f);
  /* A vertex off at the group's own reading, or a group the rebuild as it is could not make (its
   * strips read no one shared profile): rebuild again at profiles 0.1 apart in diagonal intercept,
   * so the true profile lies within the tolerance (0.05) of one of them. A bevel some profile brings
   * back has its edges and widths right and only the reading off: As Now refuses it (#unverified, or
   * the kernel's shared-settings check), a set Shape rebuilds it. One no profile brings back (or
   * whose strips differ in segment count) refuses every Rebuild. */
  Set<int> missed(gate.unverified);
  missed.add_multiple(gate.unjudged);
  if (params.profile < 0.0f && !missed.is_empty()) {
    /* As Now refuses these whatever the retries find (its own reading is what it would keep, and a
     * group with no shared reading fails the kernel's shared-settings check), each with the
     * "choose Segments or Shape" notice. It skips the retries; that answer lacks what a set Shape
     * needs, so it is not cached. Set Segments pass that check: a group whose strips differ in
     * segment count would then be written unjudged, so it refuses. */
    if (params.segments > 0) {
      gate.unreproduced.extend(gate.unjudged);
    }
    return gate;
  }
  /* Whole groups, so one profile must bring back every vertex of a group. */
  Vector<const Vector<int> *> pending;
  for (const Vector<int> &group : gate.groups) {
    if (std::any_of(group.begin(), group.end(), [&](const int v) { return missed.contains(v); })) {
      pending.append(&group);
    }
  }
  /* Blender's default Round (intercept about 0.7) first, then outwards over the outward and
   * square profiles (intercepts 0.5 to 1); an inward profile is not tried and refuses. */
  for (const float intercept : {0.7f, 0.6f, 0.8f, 0.5f, 0.9f, 1.0f}) {
    if (pending.is_empty()) {
      break;
    }
    const ReproductionGate other = round_trip(bm, detect_params, params, intercept * intercept);
    Set<int> missed_here;
    for (const Span<int> list :
         {other.unverified.as_span(), other.unreproduced.as_span(), other.unjudged.as_span()})
    {
      missed_here.add_multiple(list);
    }
    pending.remove_if([&](const Vector<int> *group) {
      return std::none_of(group->begin(), group->end(), [&](const int v) { return missed_here.contains(v); });
    });
  }
  for (const Vector<int> *group : pending) {
    gate.unreproduced.extend(*group);
  }
  std::sort(gate.unreproduced.begin(), gate.unreproduced.end());
  gate.unreproduced.resize(std::unique(gate.unreproduced.begin(), gate.unreproduced.end()) -
                           gate.unreproduced.begin());
  remember_reproduction(bm, detect_params, params, gate);
  return gate;
}

bool rebuilds_as_is(const RebevelParams &params)
{
  return params.width <= 0.0f && params.width_scale == 1.0f && params.segments <= 0 &&
         params.profile < 0.0f;
}

}  // namespace blender::bmesh::bevel_edit
