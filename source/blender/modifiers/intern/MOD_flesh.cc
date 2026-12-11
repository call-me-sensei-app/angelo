/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup modifiers
 *
 * Angelo: Flesh modifier (doc/angelo/flesh.rst). Pose-driven flesh on a mesh an armature (or any
 * deformer above it) poses: deterministic, a pure function of the deformed positions, the rest
 * shape, the body's thickness (the `flesh_thickness` point attribute, or measured from the rest
 * shape when the body was never measured) and the colliders' current geometry. No simulation, no
 * state kept between frames.
 *
 * 1. Joints. Each point's strain against rest (as the Tension modifier measures it) drives a push
 *    along its normal: a compressed point swells by `SWELL_GAIN * r * c` (c its compression, at
 *    most a half), a stretched one tightens by `r * (1 - 1 / sqrt(1 + s))`, r being half the
 *    thickness there; Strength scales both. The push is smoothed over the mesh, then limited only
 *    where a fold actually happens: it never crosses the other side of a fold (half the distance
 *    to the nearest face the pose brought much closer than it was at rest) and never folds a
 *    concave surface over itself (half its radius of curvature); a limit eases off within a short
 *    distance, so the flesh beside a crease still swells and the two sides meet flat.
 * 2. Contact. A point inside a collider is a contact point with a depth. Contact points form
 *    patches (connected by edges); each patch's displaced volume (depth times area) rises as a
 *    ring of bulge around it, within a radius proportional to the thickness, and the surface dips
 *    a little near it (softness); Strength and Collider Influence scale both. The ring obeys the
 *    joints' fold rule, so it meets a neighboring part flat. Then every contact or bulged point
 *    inside a collider is moved onto its surface: a patch's points all along the patch's mean
 *    inward normal (so the pressed flesh keeps its layout, however deep the press), a raised point
 *    back along its own normal, so flesh spreads along a chair instead of entering it. That way out
 *    obeys the fold rule too: a point stays inside only where leaving would carry it through
 *    another part of the body (a garment layer over the skin, a limb pressed through).
 *
 * Every distance is a multiple of the thickness, so a finger and a thigh, a 2 m and a 20 cm
 * character, behave alike. Collider queries run only for points inside the colliders' bounds
 * (grown by each point's own reach), so their cost follows the contact, not the body.
 */

#include <algorithm>
#include <atomic>
#include <functional>
#include <limits>
#include <memory>

#include "BLI_array.hh"
#include "BLI_bounds.hh"
#include "BLI_disjoint_set.hh"
#include "BLI_index_mask.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_kdtree.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLI_math_constants.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_matrix.hh"
#include "BLI_math_moving_triangle.hh"
#include "BLI_math_vector.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_set.hh"
#include "BLI_task.hh"
#include "BLI_vector.hh"
#include "BLI_vector_set.hh"

#include "BLT_translation.hh"

#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_screen_types.h"

#include "BKE_attribute.hh"
#include "BKE_bvhutils.hh"
#include "BKE_collection.hh"
#include "BKE_deform.hh"
#include "BKE_lib_query.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_wrapper.hh"
#include "BKE_modifier.hh"
#include "BKE_object.hh"

#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"

#include "MOD_modifiertypes.hh"
#include "MOD_ui_common.hh"
#include "MOD_util.hh"

namespace blender {

static constexpr StringRef THICKNESS_ATTRIBUTE = "flesh_thickness";
static constexpr float THICKNESS_MIN_RATIO = 0.05f; /* As flesh_logic: each point's thickness */
static constexpr float THICKNESS_MAX_RATIO = 4.0f;  /* within these multiples of the median, */
static constexpr int THICKNESS_SMOOTH = 4;          /* smoothed this many passes. */
static constexpr float MIN_REST_LENGTH = 1e-12f;
static constexpr float STRAIN_MIN = 1e-4f;      /* Weaker strain moves nothing. */
static constexpr float MAX_COMPRESSION = 0.5f;  /* 1 / sqrt(1 - c) grows without bound. */
static constexpr float SWELL_GAIN = 4.0f;       /* Swelling per unit of compression, times the radius. */
static constexpr float SWELL_SAT = 0.88f;       /* Smooth tanh saturation ceiling (times radius) at strength=1. */
static constexpr float MAX_PUSH = 1.0f;         /* Times the radius (half the thickness). */
static constexpr float CREASE_MIN = 0.002f;     /* Compression that makes a face a fold candidate. */
static constexpr float CAP_PLATEAU = 0.05f;     /* A swelling limit holds this far (times the thickness), */
static constexpr float CAP_SLOPE = 1.0f;        /* then grows at most this per unit away. */
static constexpr int CAP_PASSES = 128;          /* Steps a limit spreads, at most. */
/* Points from which Flesh's cost is a real share of a frame (as flesh_logic.HEAVY_POINTS): about
 * 7 ms (joints) and 10 ms (with contact) at 50,002 points at the visible defaults (VM), against
 * 4 ms on a cage with Subdivision after. */
static constexpr int HEAVY_POINTS = 50000;
static constexpr float MOVE_MIN = 1e-3f;        /* Moves below this (times the thickness) are not limited. */
static constexpr float FOLD_FACING = 0.0f;      /* Normals this far against each other: a right angle. */
static constexpr float FOLD_CLOSER = 0.4f;      /* A face this much nearer than at rest is across a fold. */
static constexpr float LAYER_CONE = 0.5f;       /* cos^2 of 45 degrees: "nearly straight ahead". */
static constexpr float TOUCH_EDGES = 0.25f;     /* A face this near (times the longest edge) touches. */
static constexpr float PUSH_PATH = 2.0f;        /* A push's path: this many edges either side of its line. */
static constexpr StringRef PIECE_ATTRIBUTE = "flesh_piece";
static constexpr int PUSH_BLUR = 3;             /* Smoothing passes over the joint push. */
static constexpr float SURFACE_GAP = 0.002f;    /* Pressed flesh rests this far outside. */
static constexpr float BOX_MARGIN = 0.05f;      /* Collider bounds grow by the reach plus this. */
static constexpr float EXIT_REACH = 2.0f;       /* Out of a collider, at most this far. */
static constexpr float RING_P0 = 8.0f / 15.0f;  /* Integrals of the ring profile (1 - x^2)^2: */
static constexpr float RING_P1 = 1.0f / 6.0f;   /* over x, and over x times x. */

static void init_data(ModifierData *md)
{
  FleshModifierData *fmd = reinterpret_cast<FleshModifierData *>(md);
  INIT_DEFAULT_STRUCT_AFTER(fmd, modifier);
}

static void required_data_mask(ModifierData *md, CustomData_MeshMasks *r_cddata_masks)
{
  const FleshModifierData *fmd = reinterpret_cast<const FleshModifierData *>(md);
  if (fmd->vertex_group[0] != '\0') {
    r_cddata_masks->vmask |= CD_MASK_MDEFORMVERT;
  }
}

static void foreach_ID_link(ModifierData *md, Object *ob, IDWalkFunc walk, void *user_data)
{
  FleshModifierData *fmd = reinterpret_cast<FleshModifierData *>(md);
  walk(user_data, ob, reinterpret_cast<ID **>(&fmd->collection), IDWALK_CB_USER);
}

static bool is_collider_type(const Object &ob)
{
  return ELEM(ob.type, OB_MESH, OB_CURVES_LEGACY, OB_SURF, OB_FONT, OB_MBALL);
}

/** The objects a collider collection holds that can press into `body`: its own and its children's,
 * recursively, each once, of a type with a surface, never the body itself. Read straight from the
 * collection's lists: Blender's object cache of a collection is built lazily on first use, and two
 * bodies can evaluate against one collection at the same time. */
static void collider_objects(Collection &collection,
                             const Object *body,
                             Set<const Collection *> &seen,
                             VectorSet<Object *> &r_objects)
{
  if (!seen.add(&collection)) {
    return;
  }
  for (CollectionObject &cob : collection.gobject) {
    if (cob.ob != nullptr && cob.ob != body && is_collider_type(*cob.ob)) {
      r_objects.add(cob.ob);
    }
  }
  for (CollectionChild &child : collection.children) {
    if (child.collection != nullptr) {
      collider_objects(*child.collection, body, seen, r_objects);
    }
  }
}

static VectorSet<Object *> collider_objects(Collection *collection, const Object *body)
{
  VectorSet<Object *> objects;
  if (collection != nullptr) {
    Set<const Collection *> seen;
    collider_objects(*collection, body, seen, objects);
  }
  return objects;
}

/** Whether `collection` (or a child, recursively) holds `ob`, read from its lists (as above). */
static bool holds_object(Collection &collection, const Object *ob, Set<const Collection *> &seen)
{
  if (!seen.add(&collection)) {
    return false;
  }
  for (CollectionObject &cob : collection.gobject) {
    if (cob.ob == ob) {
      return true;
    }
  }
  for (CollectionChild &child : collection.children) {
    if (child.collection != nullptr && holds_object(*child.collection, ob, seen)) {
      return true;
    }
  }
  return false;
}

static bool finite_matrix(const float4x4 &m)
{
  for (const int i : IndexRange(4)) {
    for (const int j : IndexRange(4)) {
      if (!std::isfinite(m[i][j])) {
        return false;
      }
    }
  }
  return true;
}

static bool finite_vector(const float3 &v)
{
  return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

/** Whether a world transform's basis has an inverse, judged in double on the matrix itself (before
 * it is composed into another space, where float rounding can make a singular basis look
 * invertible): its axes may not be nearly coplanar or zero, relative to their own lengths. */
static bool invertible_basis(const float4x4 &m)
{
  const double3 x(m.x_axis()), y(m.y_axis()), z(m.z_axis());
  const double size = math::length(x) * math::length(y) * math::length(z);
  return std::isfinite(size) && size > 0.0 &&
         std::abs(math::dot(math::cross(x, y), z)) > 1e-6 * size;
}

/** A collider's transform into the body's space: the inverse of the body's basis applied to the
 * collider's basis, and to the difference of the two origins taken first in world space (in
 * double). Composing the full inverse instead adds the collider's small offset to the body's
 * translation scaled up by the inverse basis before the common translation cancels, which loses it
 * for a small body far from the origin (scale 2^-60 at X = 1: a pressing collider and a clear one
 * would compose to the same transform). */
static float4x4 collider_to_body(const double4x4 &body_world,
                                 const double3x3 &body_basis_inverse,
                                 const float4x4 &collider_world)
{
  const double4x4 collider(collider_world);
  const double3x3 basis = body_basis_inverse * double3x3(collider);
  double4x4 result = double4x4::identity();
  result.x_axis() = basis.x_axis();
  result.y_axis() = basis.y_axis();
  result.z_axis() = basis.z_axis();
  result.location() = body_basis_inverse * (collider.location() - body_world.location());
  return float4x4(result);
}

/** Whether `ob` (an original object) is in `scene`, read from its collections' lists. */
static bool in_scene(const Scene *scene, const Object *ob)
{
  if (scene == nullptr || scene->master_collection == nullptr || ob == nullptr) {
    return false;
  }
  Set<const Collection *> seen;
  return holds_object(*scene->master_collection, ob, seen);
}

static void update_depsgraph(ModifierData *md, const ModifierUpdateDepsgraphContext *ctx)
{
  FleshModifierData *fmd = reinterpret_cast<FleshModifierData *>(md);
  if (fmd->collection == nullptr) {
    return;
  }
  /* The objects the evaluation reads (#gather_colliders: the members in the graph's input scene,
   * and none unless the body is in it too), never the collection as a whole: a collection that
   * holds the body would tie its geometry back to itself, and a member the evaluation skips must
   * not tie its geometry in either (a cycle the graph breaks at random). The input scene, never
   * `ctx->scene`, which the builder switches to each background set scene it recurses into while
   * the evaluation still reads the input scene. */
  const Scene *scene = DEG_get_input_scene(DEG_get_graph_from_handle(ctx->node));
  /* Which members, and the body itself, are in the scene (#gather_colliders) changes with the
   * scene's own lists: a link or unlink anywhere in its tree tags that collection and every parent
   * up to the master collection (collection_object_cache_free), so one relation to the master's
   * hierarchy re-evaluates the body for a collider unlinked from the scene, linked back, or reached
   * through a child collection that is unlinked, and for the body leaving the scene while another
   * route (a set scene, a collection instance) still evaluates it, in the same update or frame
   * change, with nothing to do on a frame that changes no membership. Added before the body's own
   * membership is judged, so it holds on both sides of that change. */
  if (scene != nullptr && scene->master_collection != nullptr) {
    DEG_add_collection_hierarchy_relation(ctx->node, scene->master_collection, "Flesh Modifier");
  }
  if (!in_scene(scene, ctx->object)) {
    return;
  }
  /* A change of membership rebuilds these relations, which drops the edge of a collider just
   * unlinked: each listed collection's hierarchy re-evaluates the body when its lists change. */
  Set<const Collection *> seen;
  VectorSet<Object *> members;
  collider_objects(*fmd->collection, ctx->object, seen, members);
  for (const Collection *collection : seen) {
    DEG_add_collection_hierarchy_relation(
        ctx->node, const_cast<Collection *>(collection), "Flesh Modifier");
  }
  for (Object *ob : members) {
    if (!in_scene(scene, ob)) {
      continue;
    }
    DEG_add_object_relation(ctx->node, ob, DEG_OB_COMP_GEOMETRY, "Flesh Modifier");
    DEG_add_object_relation(ctx->node, ob, DEG_OB_COMP_TRANSFORM, "Flesh Modifier");
  }
  DEG_add_depends_on_transform_relation(ctx->node, "Flesh Modifier");
}

/** The rest positions: Blender's `rest_position` when the input carries it, else the mesh before
 * any modifier when its vertices are the input's, the same count joined by the same edges (a
 * modifier that reorders vertices, such as Geometry Nodes' Sort Elements, keeps the count but not
 * the edges). The mesh before any modifier, never the object's data: applying a modifier evaluates
 * it on the original cage while the object's data can already be the subdivided result. */
static Span<float3> rest_positions(const Object &ob, const Mesh &mesh, Array<float3> &r_storage)
{
  /* Only as Blender's Rest Position stores it, one vector per point: another type under that name
   * would be converted silently (a scalar spread to all three axes). */
  const std::optional<bke::AttributeMetaData> rest_meta = mesh.attributes().lookup_meta_data(
      "rest_position");
  const bool rest_usable = rest_meta && rest_meta->domain == bke::AttrDomain::Point &&
                           rest_meta->data_type == bke::AttrType::Float3;
  if (rest_usable) {
    const bke::AttributeReader<float3> rest = mesh.attributes().lookup<float3>(
        "rest_position", bke::AttrDomain::Point);
    r_storage.reinitialize(mesh.verts_num);
    rest.varray.materialize(r_storage);
    return r_storage;
  }
  if (ob.type != OB_MESH) {
    return {};
  }
  const Mesh *original = BKE_object_get_pre_modified_mesh(&ob);
  if (original == nullptr || original->verts_num != mesh.verts_num ||
      original->edges_num != mesh.edges_num)
  {
    return {};
  }
  const Span<int2> original_edges = original->edges();
  const Span<int2> edges = mesh.edges();
  if (original_edges.data() != edges.data() &&
      !std::equal(original_edges.begin(), original_edges.end(), edges.begin()))
  {
    return {};
  }
  return original->vert_positions();
}

/** Each vertex's strain, `sum(lengths) / sum(rest lengths) - 1` over its edges, then smoothed. */
static void vertex_strain(const GroupedSpan<int> vert_to_edge,
                          const Span<int2> edges,
                          const Span<float3> positions,
                          const Span<float3> rest,
                          const int smooth_passes,
                          MutableSpan<float> r_strain)
{
  threading::parallel_for(r_strain.index_range(), 4096, [&](const IndexRange range) {
    for (const int vert : range) {
      float length_sum = 0.0f;
      float rest_sum = 0.0f;
      for (const int edge : vert_to_edge[vert]) {
        const int2 e = edges[edge];
        const float rest_length = math::distance(rest[e[0]], rest[e[1]]);
        if (rest_length > MIN_REST_LENGTH) {
          length_sum += math::distance(positions[e[0]], positions[e[1]]);
          rest_sum += rest_length;
        }
      }
      r_strain[vert] = rest_sum > MIN_REST_LENGTH ? length_sum / rest_sum - 1.0f : 0.0f;
    }
  });
  Array<float> previous(r_strain.size());
  for ([[maybe_unused]] const int pass : IndexRange(smooth_passes)) {
    previous.as_mutable_span().copy_from(r_strain);
    threading::parallel_for(r_strain.index_range(), 4096, [&](const IndexRange range) {
      for (const int vert : range) {
        const Span<int> vert_edges = vert_to_edge[vert];
        if (vert_edges.is_empty()) {
          continue;
        }
        float sum = 0.0f;
        for (const int edge : vert_edges) {
          sum += previous[bke::mesh::edge_other_vert(edges[edge], vert)];
        }
        r_strain[vert] = 0.5f * previous[vert] + 0.5f * sum / float(vert_edges.size());
      }
    });
  }
}

/** Whether the body is several connected pieces (clothes or armour over it): the `flesh_piece`
 * point attribute the setup stores (flesh_body.store_pieces), or the edges' pieces when the body
 * was never measured. */
static bool several_pieces(const Mesh &mesh, const Span<int2> edges)
{
  const VArraySpan<int> stored = *mesh.attributes().lookup<int>(PIECE_ATTRIBUTE,
                                                                 bke::AttrDomain::Point);
  if (!stored.is_empty()) {
    return threading::parallel_reduce(
        stored.index_range(),
        4096,
        false,
        [&](const IndexRange range, bool found) {
          for (const int v : range) {
            found = found || stored[v] != stored[0];
          }
          return found;
        },
        std::logical_or<>());
  }
  DisjointSet<int> pieces(mesh.verts_num);
  for (const int2 &edge : edges) {
    pieces.join(edge[0], edge[1]);
  }
  const int first = pieces.find_root(0);
  for (const int v : IndexRange(mesh.verts_num)) {
    if (pieces.find_root(v) != first) {
      return true;
    }
  }
  return false;
}

struct BodyData {
  OffsetIndices<int> faces;
  Span<int> corner_verts;
  Span<int3> corner_tris;
  Span<int2> edges;
  GroupedSpan<int> vert_to_edge;
  GroupedSpan<int> vert_to_face;
  Span<float> thickness;
  Span<float> weight;
  /* Several connected pieces: every face can be the other side (a garment's), not only those
   * touching compressed flesh. */
  bool several_pieces = false;
};


/** A point's query for the nearest face of the other side of a fold. */
struct FoldQuery {
  Span<float3> positions;
  Span<float3> rest;
  int vert;
  float3 normal;
  float side; /* 1 when the point moves out along its normal, -1 when it moves in. */
  OffsetIndices<int> faces;
  Span<int> corner_verts;
  Span<int3> corner_tris;
  /* Squared distance below which a face touches the point (TOUCH_EDGES of its longest edge). */
  float touch_sq = 0.0f;
  /* The push out of a collider (contact, pass 3): every point's move (empty for the joints and the ring), this
   * point's direction, the squared distance from that line within which a face is in its path (PUSH_PATH edges),
   * and its first and second rings of neighbors (its own surface). */
  Span<float3> moves;
  float3 dir = float3(0.0f);
  float path_sq = 0.0f;
  Span<int> ring1;
  Span<int> ring2;
  /* The direction "ahead" (and so a layer) is judged along: the point's normal times `side`, for the
   * joints and the push alike. (Judging a push along its own direction, which heads into the body,
   * made the body's own far side read as a layer ahead and held the bundled bodies' pressed points
   * inside their seat and hand: measured, and dropped.) */
  float3 heading = float3(0.0f);
  /* The push: how far the nearest face moves toward the vertex along `toward` (0 when still or
   * carried away by its own push), and how parallel that face is to the vertex's tangent plane. */
  mutable float face_approach = 0.0f;
  mutable float parallel_dot = 0.0f;
  /* Set when the continuous test could not decide a candidate face (its exact decision past its
   * budget, or a build without GMP): the pass then moves no point at all (#fold_caps), since holding
   * only that pair would change the motion other points' decisions were made against. */
  mutable bool undecided = false;
};

/** Why a face is the other side of a fold (#is_other_side). */
enum class FoldSide { None, Touch, Closer, Layer, Facing };

/** Whether triangle (a, b, c), whose nearest point to the query's point is `closest` at squared
 * distance `dist_sq`, is the other side of a fold: a face the pose brought together with the point
 * (nearer now than FOLD_CLOSER times their distance at rest; the point's own surface only shortens
 * as much as the flesh compresses, so it never qualifies, while a fold's other wall, whichever way
 * it faces, was far away at rest), or one ahead of the point's move that turns more than a right
 * angle from it (a crease's other wall near its bottom, a neighbor at rest too, and for a point
 * pulled in, a thin part's far side; a face of the point's own surface stays within a right angle
 * of it), or one nearly straight ahead of the move, whichever way it faces (a layer). Most faces a
 * search meets are the point's own surface: the rest distance is at most the nearest rest
 * corner's, so that bound rejects them before the exact rest distance is needed. */
static FoldSide is_other_side(const FoldQuery &query,
                              const int a,
                              const int b,
                              const int c,
                              const float3 &closest,
                              const float dist_sq)
{
  const float3 &co = query.positions[query.vert];
  const float3 &rest_co = query.rest[query.vert];
  /* Brought together by the pose first: a face that is both near now and was far at rest is the
   * other side whatever else holds (the push's own-surface exceptions apply to touching only). */
  const float corner_sq = std::min({math::distance_squared(rest_co, query.rest[a]),
                                    math::distance_squared(rest_co, query.rest[b]),
                                    math::distance_squared(rest_co, query.rest[c])});
  if (dist_sq < FOLD_CLOSER * FOLD_CLOSER * corner_sq) {
    float3 rest_closest;
    closest_on_tri_to_point_v3(rest_closest, rest_co, query.rest[a], query.rest[b], query.rest[c]);
    if (dist_sq < FOLD_CLOSER * FOLD_CLOSER * math::distance_squared(rest_closest, rest_co)) {
      return FoldSide::Closer;
    }
  }
  if (dist_sq < query.touch_sq) {
    /* Touching already: a pleat pinched in the model itself, two surfaces within a sliver of
     * each other; any difference in their moves crosses them (measured, a held-out low-poly
     * body: 8 crossing pairs over skinning -> 0; a clothed game character, with the pieces and
     * layers below, +87 -> 0 of 771). A face of the point's own surface lies about an edge away. */
    return FoldSide::Touch;
  }
  const float ahead = math::dot(closest - co, query.heading);
  if (ahead <= 0.0f) {
    return FoldSide::None;
  }
  if (ahead * ahead > LAYER_CONE * dist_sq) {
    /* Nearly straight ahead of the move: a layer in its way whichever way it faces (a garment over
     * the skin, a pleat of the surface folded over itself). A face of the point's own smooth
     * surface lies to its side, and a concave one's rises at a shallow angle. */
    return FoldSide::Layer;
  }
  float3 face_normal;
  normal_tri_v3(face_normal, query.positions[a], query.positions[b], query.positions[c]);
  /* Facing is the other wall of a fold or a thin part: its normal turned against the point's own,
   * whichever way the point moves (a push heads into the body, opposite its normal, so its own
   * neighbors would read as facing against the push). */
  return math::dot(face_normal, query.normal) < -FOLD_FACING ? FoldSide::Facing : FoldSide::None;
}

/** Whether triangle (a, b, c) has a corner among `ring`. */
static bool touches_ring(const Span<int> ring, const int a, const int b, const int c)
{
  for (const int vert : ring) {
    if (ELEM(vert, a, b, c)) {
      return true;
    }
  }
  return false;
}

/** Nearest-point callback over the tree's faces: the nearest triangle of the other side of a fold
 * (#is_other_side). Each triangle of a face is judged on its own. */
static void fold_nearest(void *userdata, int index, const float co[3], BVHTreeNearest *nearest)
{
  const FoldQuery &query = *static_cast<const FoldQuery *>(userdata);
  /* A face with the point among its corners is the point's own surface, every triangle of it (an n-gon
   * cap's far triangles do not hold the point, yet lie within a touch of it). */
  for (const int vert : query.corner_verts.slice(query.faces[index])) {
    if (vert == query.vert) {
      return;
    }
  }
  for (const int tri_index : bke::mesh::face_triangles_range(query.faces, index)) {
    const int3 tri = query.corner_tris[tri_index];
    const int a = query.corner_verts[tri[0]];
    const int b = query.corner_verts[tri[1]];
    const int c = query.corner_verts[tri[2]];
    if (ELEM(query.vert, a, b, c)) {
      continue;
    }
    float3 closest;
    closest_on_tri_to_point_v3(
        closest, co, query.positions[a], query.positions[b], query.positions[c]);
    const float dist_sq = math::distance_squared(closest, float3(co));
    if (dist_sq >= nearest->dist_sq) {
      continue;
    }
    const bool pushed = !query.moves.is_empty();
    const FoldSide why = is_other_side(query, a, b, c, closest, dist_sq);
    if (why == FoldSide::None) {
      continue;
    }
    if (pushed && touches_ring(query.ring1, a, b, c) && why != FoldSide::Closer &&
        why != FoldSide::Touch)
    {
      continue; /* The push: a face of the point's first ring is its own surface, unless the pose
                 * brought it together with the point or it touches (judged below as the second
                 * ring's: a touching face in the point's own tangent plane is its surface). */
    }
    /* For the push, how far the face comes nearer at its nearest point along `toward` (0 when
     * held still or carried away by its own push). Clamping barycentric weights prevents float32
     * rounding noise at a stationary corner/edge from bleeding a neighboring corner's motion in. */
    float face_approach = 0.0f;
    float3 face_move(0.0f);
    /* Whether the point's move meets the face over the step, every corner moving with its own push
     * (continuous, in double and scale-free: #math::moving_point_meets_triangle), worked out once.
     */
    int meets_face = -1;
    auto meets = [&]() {
      if (meets_face < 0) {
        const math::MovingContact contact = math::moving_point_meets_triangle_ex(
            double3(float3(co)),
            double3(query.moves[query.vert]),
            double3(query.positions[a]),
            double3(query.moves[a]),
            double3(query.positions[b]),
            double3(query.moves[b]),
            double3(query.positions[c]),
            double3(query.moves[c]));
        /* Undecided: kept as a face in the way; the whole pass then holds (#fold_caps). */
        query.undecided |= contact == math::MovingContact::Unknown;
        meets_face = contact == math::MovingContact::No ? 0 : 1;
      }
      return meets_face == 1;
    };
    if (pushed) {
      float3 weights;
      interp_weights_tri_v3(
          weights, query.positions[a], query.positions[b], query.positions[c], closest);
      weights = math::clamp(weights, 0.0f, 1.0f);
      face_move = query.moves[a] * weights[0] + query.moves[b] * weights[1] +
                  query.moves[c] * weights[2];
      const float3 toward = closest - float3(co);
      if (dist_sq > 0.0f) {
        face_approach = std::max(0.0f, -math::dot(toward, face_move) / std::sqrt(dist_sq));
      }
      /* Exactly touching, the direction to the face is no direction: it limits like any touch. */
      const bool touching = dist_sq <= 1e-6f * query.touch_sq;
      /* The gap closes only by the point's move relative to the face's: a face carried along with the
       * point (the rest of its own pressed patch, an n-gon cap pushed off a floor with the ring above it)
       * never meets it, whichever way both go. */
      const float3 relative = query.moves[query.vert] - face_move;
      /* How far any corner's push departs from the push at the nearest point: against the face
       * moved by that push alone, the point's distance never shrinks (it does not approach a
       * convex face's nearest point), so the real face, within that much of it throughout the
       * step, can only meet the point when it starts no farther than that. */
      const float spread_sq = std::max({math::distance_squared(query.moves[a], face_move),
                                        math::distance_squared(query.moves[b], face_move),
                                        math::distance_squared(query.moves[c], face_move)});
      if (!touching && math::dot(toward, relative) <= 0.0f && (dist_sq > spread_sq || !meets())) {
        /* Relative to the face the point does not approach: the gap only opens or holds, so
         * nothing crosses there, whatever brought them near (the body's own hand resting above a
         * thigh that a collider presses down held a pressed point inside the collider). Unless
         * another part of the face, its corners moving differently, swings into the point's way.
         */
        continue;
      }
    }
    if (pushed && why == FoldSide::Touch &&
        (touches_ring(query.ring1, a, b, c) || touches_ring(query.ring2, a, b, c)))
    {
      /* Its own surface two rings away beside it, in its tangent plane, is no pleat, however near (a UV sphere's
       * first ring around its pole, whose long edges make the next ring's faces "touch": 64 of 193 pressed points
       * held back): a pleat's other surface lies off that plane (two sheets stacked). */
      const float off = math::dot(closest - float3(co), query.normal);
      /* Unless the push crosses that face: then it is in the way, whatever plane it lies in,
       * judged continuously (a face carried across the push's path counts, however its corners
       * move, as well as a still one the push runs through). */
      if (off * off < 0.25f * dist_sq && !meets()) {
        continue;
      }
    }
    if (pushed && ELEM(why, FoldSide::Layer, FoldSide::Facing)) {
      /* A push flattens a curved patch against the collider, so its own surface just beyond the first ring lies
       * ahead of it and can face it (measured on the bundled bodies sitting: 46 and 21 of 843 and 698 pushed points
       * held back for no crossing), and a face turned against the point lies beside a push that only passes it (the
       * other thigh beside a pressed one): those are no fold. A touching or brought-together face still is, wherever
       * it lies (on coarse meshes the second ring can touch: +3 crossing pairs over skinning without it). */
      if (touches_ring(query.ring2, a, b, c)) {
        continue;
      }
      const float ahead = math::dot(closest - float3(co), query.dir);
      if (why == FoldSide::Facing && (ahead <= 0.0f || dist_sq - ahead * ahead > query.path_sq)) {
        continue;
      }
    }
    float3 hit_fn;
    normal_tri_v3(hit_fn, query.positions[a], query.positions[b], query.positions[c]);
    query.face_approach = pushed ? face_approach : 0.0f;
    query.parallel_dot = std::abs(math::dot(hit_fn, query.normal));
    nearest->index = tri_index;
    nearest->dist_sq = dist_sq;
    copy_v3_v3(nearest->co, closest);
  }
}

/** How far the query's point may move along its normal (times `side`): half the distance to the
 * nearest face of the other side, less the point's longest edge. Faces, not points, must not
 * cross: every point of its faces lies within that edge of it, and both sides stop half way,
 * whichever way the fold opens. (From the points alone, two faces' edges passed each other on
 * coarse meshes: +7% to +19% crossings over skinning on held-out bodies whose edges are long
 * against their thickness.) Only a side nearer than twice the move plus that edge can limit it, so
 * the search reaches no further. Searching only ahead of the move (a swept sphere) was tried: as
 * fast as the first candidate, but the other side closing in beside the path then crossed (+4% to
 * +30% crossing pairs over skinning). Unlimited is the largest float. */
static float fold_limit(const BVHTree *tree,
                        const FoldQuery &query,
                        const float move,
                        const float longest)
{
  BVHTreeNearest nearest;
  nearest.index = -1;
  const float reach = 2.0f * move + longest;
  nearest.dist_sq = reach * reach;
  query.undecided = false;
  BLI_bvhtree_find_nearest(tree,
                           query.positions[query.vert],
                           &nearest,
                           fold_nearest,
                           const_cast<FoldQuery *>(&query));
  if (query.undecided) {
    return 0.0f; /* A face the continuous test could not decide: the point keeps its place. */
  }
  if (nearest.index == -1) {
    return std::numeric_limits<float>::max();
  }
  const float dist = std::sqrt(nearest.dist_sq);
  if (!query.moves.is_empty()) {
    /* For a pushed point the nearest face's approach is known: keep the limit continuous across
     * face_approach == 0 instead of halving the gap discontinuously on float32 rounding noise.
     * For any two approaching surfaces A and B,
     * min(m_A, max(gap - m_B, 0.5*gap)) + min(m_B, max(gap - m_A, 0.5*gap)) <= gap. */
    const bool face_still = query.face_approach <= 1e-5f * dist;
    const float edge_pad = (face_still && query.parallel_dot > 0.45f) ? 0.25f * longest : longest;
    const float gap = std::max(dist - edge_pad, 0.0f);
    return std::max(gap - query.face_approach, 0.5f * gap);
  }
  return 0.5f * std::max(dist - longest, 0.0f);
}

/** 1. Joints: swell and tighten along the normals, smoothed, limited where a fold happens. */
static void deform_joints(const FleshModifierData &fmd,
                          const BodyData &body,
                          const Span<float3> rest,
                          const Span<float> strain,
                          const Span<float3> normals,
                          MutableSpan<float3> positions)
{
  const int verts_num = positions.size();
  Array<float> push(verts_num, 0.0f);
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      if (body.weight[v] <= 0.0f || std::abs(strain[v]) <= STRAIN_MIN) {
        continue;
      }
      const float radius = 0.5f * body.thickness[v];
      const float c = std::clamp(-strain[v], 0.0f, MAX_COMPRESSION);
      const float s = std::clamp(strain[v], 0.0f, 1.0f);
      const float raw_bulge = SWELL_GAIN * fmd.joint_bulge * c;
      const float bulge = radius * (SWELL_SAT * std::tanh(raw_bulge / SWELL_SAT));
      const float tighten = fmd.joint_tighten * radius * (1.0f - 1.0f / std::sqrt(1.0f + s));
      const float limit = MAX_PUSH * radius;
      push[v] = std::clamp(
          fmd.strength * (bulge - tighten) * body.weight[v], -limit, limit);
    }
  });
  /* Smoothed so a limit that binds at one point and not its neighbor never leaves a step; the
   * limits below apply after it, so smoothing never pushes a point past the other side. */
  Array<float> previous(verts_num);
  for ([[maybe_unused]] const int pass : IndexRange(PUSH_BLUR)) {
    previous.as_mutable_span().copy_from(push);
    threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
      for (const int v : range) {
        const Span<int> vert_edges = body.vert_to_edge[v];
        float sum = previous[v];
        for (const int edge : vert_edges) {
          sum += previous[bke::mesh::edge_other_vert(body.edges[edge], v)];
        }
        push[v] = body.weight[v] > 0.0f ? sum / float(vert_edges.size() + 1) : 0.0f;
      }
    });
  }
  /* Smoothing can carry a thick neighbor's larger move onto a thin point: each point's own bound
   * holds after it too. */
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      const float limit = MAX_PUSH * 0.5f * body.thickness[v];
      push[v] = std::clamp(push[v], -limit, limit);
    }
  });

  /* Crease contact: the faces touching compressed flesh, where the other side of a fold can be,
   * or flesh pulled in by a visible amount, where a thin part's far side can be; on a body of
   * several pieces every face, as a garment over moving flesh is not compressed itself (measured,
   * a clothed game character: crossing pairs over skinning +87 -> 0 of 771, with the layer and
   * touch rules). */
  std::unique_ptr<BVHTree, BVHTreeDeleter> crease_tree;
  if (fmd.flag & MOD_FLESH_CREASE_CONTACT) {
    IndexMaskMemory memory;
    const IndexMask creased = IndexMask::from_predicate(
        body.faces.index_range(), memory, [&](const int face) {
          if (body.several_pieces) {
            return true;
          }
          for (const int vert : body.corner_verts.slice(body.faces[face])) {
            if (strain[vert] <= -CREASE_MIN || push[vert] < -MOVE_MIN * body.thickness[vert]) {
              return true;
            }
          }
          return false;
        });
    if (!creased.is_empty()) {
      /* Faces as leaves (half as many as triangles) in a 4-way tree: measured on a 200,000-point
       * body, building 8.7 -> 3.6 ms and searching 5.4 -> 4.1 ms a frame against a binary tree of
       * triangles, with bit-identical positions. */
      crease_tree.reset(BLI_bvhtree_new(creased.size(), 0.0f, 4, 6));
      if (crease_tree) {
        Vector<float3> corners;
        creased.foreach_index([&](const int face) {
          corners.clear();
          for (const int vert : body.corner_verts.slice(body.faces[face])) {
            corners.append(positions[vert]);
          }
          if (!corners.is_empty()) {
            BLI_bvhtree_insert(crease_tree.get(), face, &corners[0][0], corners.size());
          }
        });
        BLI_bvhtree_balance(crease_tree.get());
      }
    }
  }

  /* Each point's neighbors' mean and mean edge length (the concave limit below reads them). */
  Array<float3> ring_mean(verts_num);
  Array<float> ring_edge(verts_num, 0.0f);
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      const Span<int> vert_edges = body.vert_to_edge[v];
      float3 mean = positions[v];
      float edge_sum = 0.0f;
      if (!vert_edges.is_empty()) {
        mean = float3(0.0f);
        for (const int edge : vert_edges) {
          const float3 &other = positions[bke::mesh::edge_other_vert(body.edges[edge], v)];
          mean += other;
          edge_sum += math::distance(other, positions[v]);
        }
        mean /= float(vert_edges.size());
        edge_sum /= float(vert_edges.size());
      }
      ring_mean[v] = mean;
      ring_edge[v] = edge_sum;
    }
  });

  /* How far each point may move, out (swelling) or in (tightening): the limits below, read where a
   * point or a neighbor moves; they hold the size of the move, which keeps its direction. */
  Array<float> cap(verts_num, std::numeric_limits<float>::max());
  /* Small chunks: a search costs far more than a point of the other passes, and on a cage of a few
   * thousand points large ones left most threads idle (12,502 points, both searches: 7.7 -> 3.7 ms
   * a frame on 56 threads). */
  threading::parallel_for(IndexRange(verts_num), 128, [&](const IndexRange range) {
    for (const int v : range) {
      float swell = std::abs(push[v]);
      float lead = push[v];
      float longest = 0.0f;
      for (const int edge : body.vert_to_edge[v]) {
        const int other = bke::mesh::edge_other_vert(body.edges[edge], v);
        if (std::abs(push[other]) > swell) {
          swell = std::abs(push[other]);
          lead = push[other];
        }
        longest = std::max(longest, math::distance(positions[v], positions[other]));
      }
      if (swell <= MOVE_MIN * body.thickness[v]) {
        continue; /* Too small to see, or to cross anything but what already touches. */
      }
      const float side = (push[v] != 0.0f ? push[v] : lead) > 0.0f ? 1.0f : -1.0f;
      float limit = std::numeric_limits<float>::max();
      const float3 p = positions[v];
      const float3 n = normals[v];
      if (crease_tree) {
        /* The other side of a fold (#fold_limit). */
        FoldQuery query{
            positions, rest, v, n, side, body.faces, body.corner_verts, body.corner_tris};
        query.heading = n * side;
        query.touch_sq = TOUCH_EDGES * TOUCH_EDGES * longest * longest;
        limit = fold_limit(crease_tree.get(), query, swell, longest);
      }
      /* Curvature limit: offset along its normals, a surface folds over itself past its radius of
       * curvature on the side it moves toward (a concave one moving out, a convex one pulled in),
       * R ~ e^2 / (2 h) (e the mean edge, h how far the neighbors' mean sits ahead of the point
       * along the move); half of it at most. */
      const float rise = math::dot(ring_mean[v] - p, n) * side;
      if (rise > 0.0f) {
        const float e = ring_edge[v];
        limit = std::min(limit, e * e / (4.0f * rise));
      }
      cap[v] = limit;
    }
  });
  /* A point limited beside unlimited ones would leave a kink that crosses instead. So a limit
   * holds unchanged within CAP_PLATEAU thicknesses of the limited point, then rises at most
   * CAP_SLOPE per unit of distance, spreading through the moving points it holds down (below
   * their own move): each keeps the limiting point (its limit and position) that allows it
   * least. Distances, never counts of rings, so the result is the same at any density. Passed
   * along the edges from the points that changed last, until nothing changes. */
  constexpr float unlimited = std::numeric_limits<float>::max();
  Array<float> source_cap(cap.as_span());
  Array<float3> source_pos(positions.as_span());
  Vector<int> front;
  for (const int v : IndexRange(verts_num)) {
    if (cap[v] == unlimited) {
      continue;
    }
    float swell = std::abs(push[v]);
    for (const int edge : body.vert_to_edge[v]) {
      swell = std::max(swell, std::abs(push[bke::mesh::edge_other_vert(body.edges[edge], v)]));
    }
    if (cap[v] < swell) {
      front.append(v); /* It holds itself or a neighbor down. */
    }
  }
  Array<bool> queued(verts_num, false);
  Vector<int> candidates;
  Array<float> next_cap;
  Array<float> next_source;
  Array<float3> next_pos;
  for ([[maybe_unused]] const int pass : IndexRange(CAP_PASSES)) {
    if (front.is_empty()) {
      break;
    }
    candidates.clear();
    for (const int v : front) {
      for (const int edge : body.vert_to_edge[v]) {
        const int other = bke::mesh::edge_other_vert(body.edges[edge], v);
        if (!queued[other] && push[other] != 0.0f) {
          queued[other] = true;
          candidates.append(other);
        }
      }
    }
    next_cap.reinitialize(candidates.size());
    next_source.reinitialize(candidates.size());
    next_pos.reinitialize(candidates.size());
    threading::parallel_for(candidates.index_range(), 1024, [&](const IndexRange range) {
      for (const int i : range) {
        const int v = candidates[i];
        const float plateau = CAP_PLATEAU * body.thickness[v];
        next_cap[i] = cap[v];
        next_source[i] = source_cap[v];
        next_pos[i] = source_pos[v];
        for (const int edge : body.vert_to_edge[v]) {
          const int other = bke::mesh::edge_other_vert(body.edges[edge], v);
          if (source_cap[other] == unlimited) {
            continue;
          }
          const float away = math::distance(positions[v], source_pos[other]);
          const float allowed = source_cap[other] + CAP_SLOPE * std::max(away - plateau, 0.0f);
          if (allowed < next_cap[i] && allowed < std::abs(push[v])) {
            next_cap[i] = allowed;
            next_source[i] = source_cap[other];
            next_pos[i] = source_pos[other];
          }
        }
      }
    });
    front.clear();
    for (const int i : candidates.index_range()) {
      const int v = candidates[i];
      queued[v] = false;
      if (next_cap[i] < cap[v]) {
        cap[v] = next_cap[i];
        source_cap[v] = next_source[i];
        source_pos[v] = next_pos[i];
        front.append(v);
      }
    }
  }
  /* Smooth C1 ceiling strictly <= min(|push|, cap), eliminating sharp C0 ridges where cap[] meets
   * free swelling without exceeding any vertex's fold limit or attenuating uncapped joints. */
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      if (push[v] != 0.0f) {
        const float a = std::abs(push[v]);
        const float c = cap[v];
        float mag = std::min(a, c);
        if (c < 1e18f && c > 1e-9f) {
          const float k = 0.25f * c;
          const float h = std::max(k - std::abs(a - c), 0.0f) / k;
          mag -= 0.25f * h * h * k;
        }
        push[v] = std::copysign(std::max(mag, 0.0f), push[v]);
      }
    }
  });
  /* Applied in a pass of their own: the limits read neighbors' positions. */
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      if (push[v] != 0.0f) {
        positions[v] += normals[v] * push[v];
      }
    }
  });
}

/** A collider in the body's space: its evaluated mesh, cached BVH, transforms and bounds. */
struct Collider {
  bke::BVHTreeFromMesh tree;
  float4x4 to_body;
  float4x4 to_collider;
  float3x3 normal_to_body;
  Bounds<float3> bounds;
  /* An open surface (an edge with one face: a floor plane, a sheet), not a closed volume: what lies
   * behind it is inside only within its footprint and a limited depth, however it is turned. */
  bool open = false;
};

struct SurfaceHit {
  float3 co;
  float3 no;
  float dist_sq = FLT_MAX;
  int collider = -1;
};

/** The colliders that press into the body: the collection's objects (#collider_objects) that are in
 * the scene being evaluated. An object deleted from the scene stays in the collider collection
 * (the collection is one of its users, so Delete only unlinks it from the scene) and must not go
 * on pressing invisibly; an object of another scene is not this scene's. */
static Vector<Collider> gather_colliders(ModifierData *md,
                                         const FleshModifierData &fmd,
                                         const ModifierEvalContext &ctx)
{
  Vector<Collider> colliders;
  if (fmd.collection == nullptr) {
    return colliders;
  }
  Scene *scene = DEG_get_input_scene(ctx.depsgraph);
  const VectorSet<Object *> members = collider_objects(fmd.collection, ctx.object);
  if (!in_scene(scene, DEG_get_original(ctx.object))) {
    /* The body itself is not in the scene: it is evaluated through a collection instance (or a
     * background scene), and its colliders' places there are not the scene's. None press; say how. */
    if (!members.is_empty()) {
      BKE_modifier_set_warning(ctx.object,
                               md,
                               "Colliders press only on a body in the scene: make the instance real or "
                               "use a library override");
    }
    return colliders;
  }
  if (!invertible_basis(ctx.object->object_to_world())) {
    return colliders; /* A body scaled to zero has no space to press in. */
  }
  /* Each collider's transform into the body, composed in double from the two world transforms
   * (#collider_to_body): never the cached `world_to_object()`, a float inverse that falls back to a
   * nudged diagonal where its determinant underflows (a body scaled by 2^-60 is still a valid
   * basis). Checked finite in float below. */
  const double4x4 body_world(ctx.object->object_to_world());
  bool body_invertible = false;
  const double3x3 body_basis_inverse = math::invert(double3x3(body_world), body_invertible);
  if (!body_invertible) {
    return colliders;
  }
  for (Object *ob : members) {
    if (!in_scene(scene, DEG_get_original(ob)) || !finite_matrix(ob->object_to_world()) ||
        !invertible_basis(ob->object_to_world()))
    {
      continue;
    }
    Mesh *mesh = BKE_modifier_get_evaluated_mesh_from_evaluated_object(ob);
    if (mesh == nullptr) {
      continue;
    }
    /* Through the wrapper first: an object in Edit Mode has its faces there (its count reads 0). */
    BKE_mesh_wrapper_ensure_mdata(mesh);
    if (mesh->faces_num == 0) {
      continue;
    }
    const std::optional<Bounds<float3>> local_bounds = mesh->bounds_min_max();
    if (!local_bounds) {
      continue;
    }
    Collider collider;
    collider.tree = mesh->bvh_corner_tris();
    if (collider.tree.tree == nullptr) {
      continue;
    }
    collider.to_body = collider_to_body(body_world, body_basis_inverse, ob->object_to_world());
    /* A transform that cannot be inverted (a collider scaled to zero) has no inside: it presses
     * nowhere (math::invert gives a zero matrix then, whose zero normal would block everywhere).
     */
    bool invertible = false, normal_invertible = false;
    collider.to_collider = math::invert(collider.to_body, invertible);
    const float3x3 linear_inverse = math::invert(float3x3(collider.to_body), normal_invertible);
    if (!invertible || !normal_invertible) {
      continue;
    }
    collider.normal_to_body = math::transpose(linear_inverse);
    /* The eight corners of its own bounds, in the body's space. */
    Bounds<float3> bounds(math::transform_point(collider.to_body, local_bounds->min));
    for (const int corner : IndexRange(8)) {
      const float3 point((corner & 1) ? local_bounds->max.x : local_bounds->min.x,
                         (corner & 2) ? local_bounds->max.y : local_bounds->min.y,
                         (corner & 4) ? local_bounds->max.z : local_bounds->min.z);
      const float3 moved = math::transform_point(collider.to_body, point);
      bounds.min = math::min(bounds.min, moved);
      bounds.max = math::max(bounds.max, moved);
    }
    collider.bounds = bounds;
    /* Every operand a query uses finite (a nearly singular transform inverts to huge or NaN
     * values, which the trees would take as empty bounds or worse): such a collider presses
     * nowhere. */
    if (!finite_matrix(collider.to_body) || !finite_matrix(collider.to_collider) ||
        !finite_vector(bounds.min) || !finite_vector(bounds.max) ||
        !finite_vector(collider.normal_to_body.x) || !finite_vector(collider.normal_to_body.y) ||
        !finite_vector(collider.normal_to_body.z))
    {
      continue;
    }
    {
      Array<int> uses(mesh->edges_num, 0);
      for (const int edge : mesh->corner_edges()) {
        uses[edge]++;
      }
      collider.open = std::any_of(uses.begin(), uses.end(), [](const int n) { return n == 1; });
    }
    colliders.append(std::move(collider));
  }
  return colliders;
}

static bool inside_bounds(const Bounds<float3> &bounds, const float3 &p, const float grow)
{
  return p.x >= bounds.min.x - grow && p.y >= bounds.min.y - grow && p.z >= bounds.min.z - grow &&
         p.x <= bounds.max.x + grow && p.y <= bounds.max.y + grow && p.z <= bounds.max.z + grow;
}

/** What a surface query of one collider found (#collider_nearest). */
enum class Near { Away, Hit, Unusable };

/** The nearest surface point of one collider (and its normal) to `p`, where its bounds grown by
 * `grow` hold `p`: Away when they do not, Unusable when the nearest triangle is degenerate (no
 * normal: the point's side is unknown). */
static Near collider_query(const Collider &collider,
                           const float3 &p,
                           const float grow,
                           SurfaceHit &r_hit)
{
  if (!inside_bounds(collider.bounds, p, grow)) {
    return Near::Away;
  }
  BVHTreeNearest nearest;
  nearest.index = -1;
  nearest.dist_sq = FLT_MAX;
  const float3 local = math::transform_point(collider.to_collider, p);
  if (!finite_vector(local)) {
    return Near::Unusable; /* Out of float range here: the side is unknown, never clear. */
  }
  BLI_bvhtree_find_nearest(collider.tree.tree,
                           local,
                           &nearest,
                           collider.tree.nearest_callback,
                           const_cast<bke::BVHTreeFromMesh *>(&collider.tree));
  if (nearest.index == -1) {
    return Near::Away;
  }
  const float3 no = collider.normal_to_body * float3(nearest.no);
  if (math::is_zero(no)) {
    return Near::Unusable;
  }
  r_hit.co = math::transform_point(collider.to_body, float3(nearest.co));
  r_hit.no = math::normalize(no);
  r_hit.dist_sq = math::distance_squared(r_hit.co, p);
  return Near::Hit;
}

static bool collider_nearest(const Collider &collider,
                             const float3 &p,
                             const float grow,
                             SurfaceHit &r_hit)
{
  return collider_query(collider, p, grow, r_hit) == Near::Hit;
}

/** How deep `p` is inside one collider, by that collider's own nearest surface; 0 when outside.
 * Inside the collider's own bounds the side of its nearest surface decides. Admitted only by the
 * grown bounds (a flat collider, a floor plane, has no depth of its own), the point must lie
 * behind the surface itself, straight beneath its nearest point (not beside a plane's edge, whose
 * nearest point lies off to the side), and no deeper than `grow`. */
static float inside_depth(const Collider &collider,
                          const float3 &p,
                          const float grow,
                          SurfaceHit &r_hit)
{
  if (!collider_nearest(collider, p, grow, r_hit)) {
    return 0.0f;
  }
  const float depth = -math::dot(p - r_hit.co, r_hit.no);
  if (depth <= 0.0f) {
    return 0.0f;
  }
  if (!collider.open) {
    /* A closed volume: inside its own bounds, by the side of its nearest surface. */
    return inside_bounds(collider.bounds, p, 0.0f) ? depth : 0.0f;
  }
  /* An open surface, however it is turned (a tilted floor's bounds have depth of their own): straight
   * behind its nearest point (not beside its edge) and no deeper than `grow`. */
  const float lateral_sq = std::max(r_hit.dist_sq - depth * depth, 0.0f);
  if (depth > grow || lateral_sq > 1e-4f * r_hit.dist_sq) {
    return 0.0f;
  }
  return depth;
}

/** Where a point is against one collider: outside it, inside it, or unknown (its nearest triangle
 * is degenerate, so it has no side). */
enum class Side { Out, In, Unknown };

/** Whether `p` is inside one collider or within `clearance` outside its surface (#inside_depth's
 * rule for what counts as behind it): a point there is not clear of it. A degenerate nearest
 * triangle leaves the side unknown: never clear. The surface query's hit goes to `r_hit` when it
 * found one (its `dist_sq` stays FLT_MAX otherwise), so a caller needs no second query. */
static bool blocks(const Collider &collider,
                   const float3 &p,
                   const float grow,
                   const float clearance,
                   SurfaceHit *r_hit = nullptr,
                   Side *r_side = nullptr)
{
  SurfaceHit local_hit;
  SurfaceHit &hit = r_hit ? *r_hit : local_hit;
  if (r_side) {
    *r_side = Side::Out;
  }
  const Near found = collider_query(collider, p, grow, hit);
  if (found == Near::Unusable) {
    if (r_side) {
      *r_side = Side::Unknown;
    }
    return true;
  }
  if (found == Near::Away) {
    return false;
  }
  const float out = math::dot(p - hit.co, hit.no);
  const float lateral_sq = std::max(hit.dist_sq - out * out, 0.0f);
  /* Behind the surface by more than `-limit` (inside it for 0, within `limit` of it above): a
   * closed collider within its bounds grown by `limit`, an open one straight beneath its nearest
   * point and no deeper than `grow` (the same boundary #inside_depth admits by, inclusive both
   * ways). */
  auto behind = [&](const float limit) {
    if (out >= limit) {
      return false;
    }
    if (!collider.open) {
      return inside_bounds(collider.bounds, p, limit);
    }
    return out >= -grow && lateral_sq <= 1e-4f * std::max(hit.dist_sq, 1e-30f);
  };
  if (r_side) {
    *r_side = behind(0.0f) ? Side::In : Side::Out; /* Actually inside, from the same query. */
  }
  return behind(clearance);
}

/** The collider `p` is deepest inside (by the side of each collider's own nearest surface, never
 * another's: a point inside a seat can lie nearer a hand's surface), as its nearest surface hit with
 * `r_depth` the depth; false when it is inside none. `grow` widens each collider's bounds: a flat
 * collider (a floor plane) has none along its normal, and a point behind it is inside. */
static bool deepest_inside(const Span<Collider> colliders,
                           const float3 &p,
                           const float grow,
                           SurfaceHit &r_hit,
                           float &r_depth)
{
  bool found = false;
  r_depth = 0.0f;
  for (const int i : colliders.index_range()) {
    SurfaceHit hit;
    const float depth = inside_depth(colliders[i], p, grow, hit);
    if (depth > r_depth) {
      r_depth = depth;
      r_hit = hit;
      r_hit.collider = i;
      found = true;
    }
  }
  return found;
}

/** Whether `p` lies at least `clearance` outside every collider (each judged by its own surface,
 * flat ones within their footprint and depth, #inside_depth). A degenerate nearest triangle leaves
 * the side unknown: never clear. */
static bool outside_all(const Span<Collider> colliders,
                        const float3 &p,
                        const float grow,
                        const float clearance)
{
  for (const Collider &collider : colliders) {
    if (blocks(collider, p, grow, clearance)) {
      return false;
    }
  }
  return true;
}

/** Which colliders `p` is inside, one scan (#blocks, its containment from the same query):
 * `r_inside` per collider; whether it is not clear of any (inside one, or within `clearance` of
 * one). */
static bool blocking(const Span<Collider> colliders,
                     const float3 &p,
                     const float grow,
                     const float clearance,
                     MutableSpan<bool> r_inside)
{
  bool any = false;
  for (const int i : colliders.index_range()) {
    Side side = Side::Out;
    any |= blocks(colliders[i], p, grow, clearance, nullptr, &side);
    r_inside[i] = side == Side::In; /* Unknown is not known to hold it: nothing may enter there. */
  }
  return any;
}

/** One scan of `p` against every collider: `r_clear` when it is clear of all (#outside_all), and
 * `r_enters` when it is actually inside one that `already` does not mark (a collider the point it
 * would replace was not inside). */
static void judge_clearance(const Span<Collider> colliders,
                            const float3 &p,
                            const float grow,
                            const float clearance,
                            const Span<bool> already,
                            bool &r_clear,
                            bool &r_enters)
{
  r_clear = true;
  r_enters = false;
  for (const int i : colliders.index_range()) {
    Side side = Side::Out;
    if (blocks(colliders[i], p, grow, clearance, nullptr, &side)) {
      r_clear = false;
    }
    /* Inside, or of unknown side: either may be a collider the point was not inside. */
    if (side != Side::Out && !already[i]) {
      r_enters = true;
      return;
    }
  }
}

/** Where a ray from `p` along `dir` first leaves a collider, within `length`. */
static bool exit_point(const Span<Collider> colliders,
                       const float3 &p,
                       const float3 &dir,
                       const float length,
                       float3 &r_co)
{
  float best = length;
  bool found = false;
  const float3 end = p + dir * length;
  const Bounds<float3> segment(math::min(p, end), math::max(p, end));
  for (const Collider &collider : colliders) {
    if (segment.min.x > collider.bounds.max.x || segment.max.x < collider.bounds.min.x ||
        segment.min.y > collider.bounds.max.y || segment.max.y < collider.bounds.min.y ||
        segment.min.z > collider.bounds.max.z || segment.max.z < collider.bounds.min.z)
    {
      continue; /* The way out never comes near it. */
    }
    const float3 local = math::transform_point(collider.to_collider, p);
    const float3 local_end = math::transform_point(collider.to_collider, p + dir * length);
    const float local_length = math::distance(local, local_end);
    if (!finite_vector(local) || !finite_vector(local_end) || !std::isfinite(local_length) ||
        local_length <= 0.0f)
    {
      continue; /* No usable ray: the way out is not through this collider. */
    }
    BVHTreeRayHit hit;
    hit.index = -1;
    hit.dist = local_length;
    const float3 local_dir = (local_end - local) / local_length;
    if (std::abs(math::length_squared(local_dir) - 1.0f) > 1e-4f) {
      continue; /* A length too small to divide by (subnormal): no direction to cast along. */
    }
    if (BLI_bvhtree_ray_cast(collider.tree.tree,
                             local,
                             local_dir,
                             0.0f,
                             &hit,
                             collider.tree.raycast_callback,
                             const_cast<bke::BVHTreeFromMesh *>(&collider.tree)) == -1)
    {
      continue;
    }
    const float3 co = math::transform_point(collider.to_body, float3(hit.co));
    const float dist = math::distance(co, p);
    if (dist < best) {
      best = dist;
      r_co = co;
      found = true;
    }
  }
  return found;
}

/** 2. Contact: patches inside colliders, the ring of bulge around each, then everything inside a
 * collider rests on its surface. */
/** Each point's fold limit (#fold_limit) for a move of `lift` along its normal (negative is in): how
 * far it may go before it meets the other side of the body ahead of it, the largest float where
 * nothing is in reach or the point barely moves. With `moves` (the push out of a collider, whose
 * direction is its own), against a face that does not come nearer (held still, or carried away by
 * its own push; it may be held back, so it counts as still) the whole gap less an edge, as only the
 * point closes it, and a face the point moves away from is no limit at all. Only faces near the moving points can be in reach, so only they are searched.
 * False when no point moves enough to be limited or no face is in reach (every cap unlimited). */
static bool fold_caps(const BodyData &body,
                      const Span<float3> rest,
                      const Span<float3> normals,
                      const Span<float3> positions,
                      const Span<float> lift,
                      MutableSpan<float> cap,
                      const Span<float3> moves = {})
{
  const int verts_num = positions.size();
  IndexMaskMemory memory;
  const IndexMask lifted = IndexMask::from_predicate(
      IndexRange(verts_num), memory, [&](const int v) {
        return std::abs(lift[v]) > MOVE_MIN * body.thickness[v];
      });
  cap.fill(std::numeric_limits<float>::max());
  if (lifted.is_empty()) {
    return false;
  }
  Array<float> longest(verts_num, 0.0f);
  Bounds<float3> reach_box(positions[lifted.first()]);
  lifted.foreach_index([&](const int v) {
    for (const int edge : body.vert_to_edge[v]) {
      longest[v] = std::max(
          longest[v],
          math::distance(positions[v], positions[bke::mesh::edge_other_vert(body.edges[edge], v)]));
    }
    const float reach = 2.0f * std::abs(lift[v]) + longest[v];
    reach_box.min = math::min(reach_box.min, positions[v] - float3(reach));
    reach_box.max = math::max(reach_box.max, positions[v] + float3(reach));
  });
  /* Every face whose bounds meet the reach, not only those with a corner inside it: a large face (a
   * coarse robe's) can span the reach with every corner outside it. */
  const IndexMask near = IndexMask::from_predicate(
      body.faces.index_range(), memory, [&](const int face) {
        const Span<int> face_verts = body.corner_verts.slice(body.faces[face]);
        if (face_verts.is_empty()) {
          return false;
        }
        Bounds<float3> face_bounds(positions[face_verts.first()]);
        for (const int vert : face_verts) {
          face_bounds.min = math::min(face_bounds.min, positions[vert]);
          face_bounds.max = math::max(face_bounds.max, positions[vert]);
        }
        return face_bounds.min.x <= reach_box.max.x && face_bounds.max.x >= reach_box.min.x &&
               face_bounds.min.y <= reach_box.max.y && face_bounds.max.y >= reach_box.min.y &&
               face_bounds.min.z <= reach_box.max.z && face_bounds.max.z >= reach_box.min.z;
      });
  if (near.is_empty()) {
    return false; /* Nothing in reach (a loose vertex pushed out alone): no limit anywhere. */
  }
  std::unique_ptr<BVHTree, BVHTreeDeleter> tree(BLI_bvhtree_new(near.size(), 0.0f, 4, 6));
  if (!tree) {
    return false;
  }
  Vector<float3> corners;
  near.foreach_index([&](const int face) {
    corners.clear();
    for (const int vert : body.corner_verts.slice(body.faces[face])) {
      corners.append(positions[vert]);
    }
    BLI_bvhtree_insert(tree.get(), face, &corners[0][0], corners.size());
  });
  BLI_bvhtree_balance(tree.get());
  Array<int> lifted_verts(lifted.size());
  lifted.to_indices(lifted_verts.as_mutable_span());
  std::atomic<bool> undecided = false;
  threading::parallel_for(lifted_verts.index_range(), 64, [&](const IndexRange range) {
    for (const int v : lifted_verts.as_span().slice(range)) {
      FoldQuery query{positions,
                      rest,
                      v,
                      normals[v],
                      lift[v] > 0.0f ? 1.0f : -1.0f,
                      body.faces,
                      body.corner_verts,
                      body.corner_tris};
      query.touch_sq = TOUCH_EDGES * TOUCH_EDGES * longest[v] * longest[v];
      query.heading = normals[v] * (lift[v] > 0.0f ? 1.0f : -1.0f);
      Vector<int, 8> ring1;
      Vector<int, 48> ring2;
      if (!moves.is_empty()) {
        for (const int edge : body.vert_to_edge[v]) {
          const int neighbor = bke::mesh::edge_other_vert(body.edges[edge], v);
          ring1.append(neighbor);
          for (const int edge2 : body.vert_to_edge[neighbor]) {
            ring2.append(bke::mesh::edge_other_vert(body.edges[edge2], neighbor));
          }
        }
        query.moves = moves;
        query.dir = math::normalize(moves[v]);
        query.path_sq = PUSH_PATH * PUSH_PATH * longest[v] * longest[v];
        query.ring1 = ring1;
        query.ring2 = ring2;
      }
      cap[v] = fold_limit(tree.get(), query, std::abs(lift[v]), longest[v]);
      if (query.undecided) {
        undecided.store(true, std::memory_order_relaxed);
      }
    }
  });
  /* A contact the continuous test could not decide: no point of this pass moves (every limit 0),
   * so neither surface can move into it, and no other point's decision rests on a motion that would
   * then be taken back. */
  if (undecided.load()) {
    cap.fill(0.0f);
    math::moving_triangle_note_held_pass();
  }
  return true;
}

/** Holds each point's lift (along its normal; negative is a dip) to half the gap to the other side
 * of the body ahead of it, the joints' fold rule (#fold_limit): a bulge rising beside a contact
 * meets a neighboring part (the other thigh, the belly) flat instead of passing into it. */
static void limit_lift(const BodyData &body,
                       const Span<float3> rest,
                       const Span<float3> normals,
                       const Span<float3> positions,
                       MutableSpan<float> lift)
{
  const int verts_num = positions.size();
  Array<float> cap(verts_num);
  if (!fold_caps(body, rest, normals, positions, lift, cap)) {
    return;
  }
  /* A held point beside free ones would leave a step: one pass of the neighbors' mean, never past
   * any point's own limit. */
  Array<float> held(verts_num);
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      held[v] = std::copysign(std::min(std::abs(lift[v]), cap[v]), lift[v]);
    }
  });
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      if (lift[v] == 0.0f) {
        continue;
      }
      const Span<int> vert_edges = body.vert_to_edge[v];
      float sum = held[v];
      for (const int edge : vert_edges) {
        sum += held[bke::mesh::edge_other_vert(body.edges[edge], v)];
      }
      const float mean = sum / float(vert_edges.size() + 1);
      lift[v] = std::copysign(std::min({std::abs(mean), std::abs(lift[v]), cap[v]}), lift[v]);
    }
  });
}

static void deform_contact(const FleshModifierData &fmd,
                           const BodyData &body,
                           const Span<float3> rest,
                           const Span<Collider> colliders,
                           const Span<float3> normals,
                           MutableSpan<float3> positions)
{
  const int verts_num = positions.size();
  const float reach_scale = 0.5f * fmd.bulge_radius + BOX_MARGIN;

  /* Pass 1: each point's depth inside a collider, only where a collider's own bounds hold it. */
  Array<float> depth(verts_num, 0.0f);
  Array<float> edge_depth(verts_num, 0.0f);
  Array<int> pressed_by(verts_num, -1);
  threading::parallel_for(IndexRange(verts_num), 256, [&](const IndexRange range) {
    for (const int v : range) {
      if (body.weight[v] <= 0.0f) {
        continue;
      }
      SurfaceHit hit;
      float inside = 0.0f;
      if (deepest_inside(colliders, positions[v], 0.5f * body.thickness[v], hit, inside)) {
        depth[v] = inside * body.weight[v];
        pressed_by[v] = hit.collider;
      }
    }
  });
  /* Narrow-strap edge-midpoint contact check: catch thin bands/straps passing between cage vertex
   * rings (all edge midpoints lie inside the body's convex hull / post-joint AABB, preserving k1). */
  if (!body.edges.is_empty()) {
    Vector<float> col_min_ext(colliders.size());
    for (const int ci : colliders.index_range()) {
      const float3 ext = colliders[ci].bounds.max - colliders[ci].bounds.min;
      col_min_ext[ci] = std::min({ext.x, ext.y, ext.z});
    }
    for (const int2 &e : body.edges) {
      const int a = e[0], b = e[1];
      if (depth[a] > 0.0f || depth[b] > 0.0f || body.weight[a] <= 0.0f || body.weight[b] <= 0.0f) {
        continue;
      }
      const float3 pa = positions[a];
      const float3 pb = positions[b];
      const float elen = math::distance(pa, pb);
      if (elen <= 1e-6f) {
        continue;
      }
      const float3 avg_no = math::normalize(normals[a] + normals[b]);
      if (math::is_zero(avg_no)) {
        continue;
      }
      const float edge_grow = 0.5f * std::min(body.thickness[a], body.thickness[b]);
      const float3 p_min = math::min(pa, pb);
      const float3 p_max = math::max(pa, pb);
      bool any_thin = false;
      for (const int ci : colliders.index_range()) {
        const Bounds<float3> &cb = colliders[ci].bounds;
        if (elen > 0.30f * col_min_ext[ci] && p_min.x <= cb.max.x + edge_grow &&
            p_max.x >= cb.min.x - edge_grow && p_min.y <= cb.max.y + edge_grow &&
            p_max.y >= cb.min.y - edge_grow && p_min.z <= cb.max.z + edge_grow &&
            p_max.z >= cb.min.z - edge_grow)
        {
          any_thin = true;
          break;
        }
      }
      if (!any_thin) {
        continue;
      }
      for (const float frac : {0.5f, 0.33f, 0.67f}) {
        const float3 sample = pa * (1.0f - frac) + pb * frac;
        SurfaceHit hit;
        float inside = 0.0f;
        if (deepest_inside(colliders, sample, edge_grow, hit, inside)) {
          float push_d = inside;
          float3 exit_co(0.0f);
          if (exit_point(colliders, sample, -avg_no, edge_grow, exit_co)) {
            const float exit_d = math::distance(sample, exit_co);
            if (std::isfinite(exit_d) && exit_d > push_d) {
              push_d = exit_d;
            }
          }
          const float da = push_d * body.weight[a];
          const float db = push_d * body.weight[b];
          if (da > edge_depth[a]) {
            edge_depth[a] = da;
            pressed_by[a] = hit.collider;
          }
          if (db > edge_depth[b]) {
            edge_depth[b] = db;
            pressed_by[b] = hit.collider;
          }
          break;
        }
      }
    }
    for (const int v : IndexRange(verts_num)) {
      if (depth[v] <= 0.0f && edge_depth[v] > 0.0f) {
        depth[v] = edge_depth[v];
      }
    }
  }
  Vector<int> contact;
  for (const int v : IndexRange(verts_num)) {
    if (depth[v] > 0.0f) {
      contact.append(v);
    }
  }
  Array<bool> moved(verts_num, false);
  /* The direction each contact point leaves its collider by: its patch's, see pass 3. */
  Array<float3> press_dir(verts_num, float3(0.0f));
  if (!contact.is_empty()) {
    /* Patches: contact points joined by edges, pressed by the same collider. Each patch's volume,
     * area and mean inward normal. */
    Array<int> local(verts_num, -1);
    for (const int i : contact.index_range()) {
      local[contact[i]] = i;
    }
    DisjointSet<int> patches(contact.size());
    for (const int i : contact.index_range()) {
      for (const int edge : body.vert_to_edge[contact[i]]) {
        const int other = local[bke::mesh::edge_other_vert(body.edges[edge], contact[i])];
        if (other != -1 && pressed_by[contact[other]] == pressed_by[contact[i]]) {
          patches.join(i, other);
        }
      }
    }
    /* Roots found once, here: `find_root` compresses paths, so it is not for the parallel pass. */
    Array<int> root_of(contact.size());
    for (const int i : contact.index_range()) {
      root_of[i] = patches.find_root(i);
    }
    Array<float> volume(contact.size(), 0.0f);
    Array<float> area(contact.size(), 0.0f);
    Array<float3> inward(contact.size(), float3(0.0f));
    Array<float> contact_edge(contact.size(), 0.0f);
    /* Each face's area once (a large n-gon's, computed again for each pressed corner, was quadratic
     * in its size). */
    Map<int, float> face_area;
    for (const int i : contact.index_range()) {
      const int cv = contact[i];
      float vert_area = 0.0f;
      for (const int face : body.vert_to_face[cv]) {
        const Span<int> face_verts = body.corner_verts.slice(body.faces[face]);
        vert_area += face_area.lookup_or_add_cb(face, [&]() {
          return bke::mesh::face_area_calc(positions, face_verts);
        }) / float(face_verts.size());
      }
      const Span<int> c_edges = body.vert_to_edge[cv];
      if (!c_edges.is_empty()) {
        float esum = 0.0f;
        for (const int edge : c_edges) {
          esum += math::distance(positions[cv],
                                 positions[bke::mesh::edge_other_vert(body.edges[edge], cv)]);
        }
        contact_edge[i] = esum / float(c_edges.size());
      }
      const int root = root_of[i];
      volume[root] += depth[cv] * vert_area;
      area[root] += vert_area;
      inward[root] -= normals[cv] * vert_area;
    }
    /* Local smoothed inward normal field over each contact patch: for wrapping 360-degree contacts
     * (straps, belts, cuffs) where global mean inward normal cancels, blend smoothly to local radial
     * inward normals and never allow an outward push that pokes skin through the strap's far side. */
    Array<float3> local_dir(contact.size());
    Array<float3> prev_dir(contact.size());
    for (const int i : contact.index_range()) {
      local_dir[i] = math::normalize(-normals[contact[i]]);
    }
    for ([[maybe_unused]] const int pass : IndexRange(4)) {
      prev_dir.as_mutable_span().copy_from(local_dir);
      for (const int i : contact.index_range()) {
        float3 sum = prev_dir[i];
        for (const int edge : body.vert_to_edge[contact[i]]) {
          const int other = local[bke::mesh::edge_other_vert(body.edges[edge], contact[i])];
          if (other != -1 && root_of[other] == root_of[i]) {
            sum += prev_dir[other];
          }
        }
        const float len = math::length(sum);
        local_dir[i] = len > 1e-6f ? sum / len : prev_dir[i];
      }
    }
    float max_contact_ring = 0.0f;
    const float ring_floor_scale = fmd.bulge_radius > 0.0f ?
                                       std::min(fmd.bulge_radius / 0.6f, 1.0f) :
                                       0.0f;
    for (const int i : contact.index_range()) {
      const int cv = contact[i];
      const int root = root_of[i];
      const float coherence = area[root] > 1e-12f ?
                                  std::clamp(math::length(inward[root]) / area[root], 0.0f, 1.0f) :
                                  1.0f;
      const float t_coh = std::clamp((coherence - 0.35f) / 0.30f, 0.0f, 1.0f);
      const float w_global = t_coh * t_coh * (3.0f - 2.0f * t_coh);
      const float3 global_dir = math::normalize(inward[root]);
      float3 dir = local_dir[i] * (1.0f - w_global) + global_dir * w_global;
      const float dlen = math::length(dir);
      dir = dlen > 1e-6f ? dir / dlen : local_dir[i];
      const float3 self_in = math::normalize(-normals[cv]);
      if (!math::is_zero(self_in) && math::dot(dir, self_in) < 0.10f) {
        const float3 safe_in = math::dot(local_dir[i], self_in) >= 0.10f ? local_dir[i] : self_in;
        dir = math::normalize(dir * 0.25f + safe_in * 0.75f);
        if (math::dot(dir, self_in) < 0.10f) {
          dir = safe_in;
        }
      }
      press_dir[cv] = dir;
      const float base_ring = 0.5f * body.thickness[cv] * fmd.bulge_radius;
      const float floor_ring = (!body.several_pieces && body.thickness[cv] < 1.5f * contact_edge[i]) ?
                                   ring_floor_scale * 2.5f * contact_edge[i] :
                                   0.0f;
      max_contact_ring = std::max(max_contact_ring, std::max(base_ring, floor_ring));
    }
    /* The ring and the dip scale with Strength times Collider Influence: at 0 there is no ring to
     * find (the push-out below still applies). */
    const float press = fmd.strength * fmd.collider_influence;
    Array<float> lift(verts_num, 0.0f);
    if (press > 0.0f) {
      KDTree<float3> *tree = kdtree_new<float3>(contact.size());
      for (const int i : contact.index_range()) {
        kdtree_insert(tree, i, positions[contact[i]]);
      }
      kdtree_balance(tree);

      /* Pass 2: around the patches, the ring of bulge holding each patch's volume, and the dip. */
      threading::parallel_for(IndexRange(verts_num), 256, [&](const IndexRange range) {
        for (const int v : range) {
          if (depth[v] > 0.0f || body.weight[v] <= 0.0f) {
            continue;
          }
          const float reach = std::max(body.thickness[v] * reach_scale,
                                       max_contact_ring + BOX_MARGIN * body.thickness[v]);
          bool near = false;
          for (const Collider &collider : colliders) {
            near = near || inside_bounds(collider.bounds, positions[v], reach);
          }
          if (!near) {
            continue;
          }
          KDTreeNearest<float3> nearest;
          const int i = kdtree_find_nearest(tree, positions[v], &nearest);
          if (i == -1) {
            continue;
          }
          const int c = contact[i];
          const int root = root_of[i];
          const float patch_radius = std::sqrt(area[root] / float(M_PI));
          const float floor_ring = (!body.several_pieces &&
                                    body.thickness[c] < 1.5f * contact_edge[i]) ?
                                       ring_floor_scale * 2.5f * contact_edge[i] :
                                       0.0f;
          const float ring = std::max(
              {0.5f * body.thickness[c] * fmd.bulge_radius, floor_ring, 1e-9f});
          const float x = nearest.dist / ring;
          if (x >= 1.0f) {
            continue;
          }
          const float holds = 2.0f * float(M_PI) * ring * (patch_radius * RING_P0 + ring * RING_P1);
          const float one_m_x2 = 1.0f - x * x;
          /* Peaked annular soft-tissue cushion (strictly in [0, 0.91] <= 1.0, peaks outside dent). */
          const float profile = one_m_x2 * one_m_x2 * (0.55f + 1.8f * x);
          const float rise = press * fmd.contact_bulge * volume[root] / std::max(holds, 1e-12f) *
                             profile;
          float dent = 0.0f;
          if (fmd.softness > 0.0f) {
            const float t = 1.0f - std::min(x / fmd.softness, 1.0f);
            dent = press * volume[root] / std::max(area[root], 1e-12f) * t * t;
          }
          const float facing = std::max(0.5f * (math::dot(normals[v], normals[c]) + 1.0f), 0.0f);
          lift[v] = (rise - dent) * facing * body.weight[v];
        }
      });
      kdtree_free(tree);
      /* Smoothed like the joint push, so the ring rolls over an edge instead of rising point by point;
       * contact points keep none (pass 3 puts them on the surface). */
      Array<float> before(verts_num);
      for ([[maybe_unused]] const int pass : IndexRange(PUSH_BLUR)) {
        before.as_mutable_span().copy_from(lift);
        threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
          for (const int v : range) {
            if (depth[v] > 0.0f || body.weight[v] <= 0.0f) {
              continue;
            }
            const Span<int> vert_edges = body.vert_to_edge[v];
            float sum = before[v];
            for (const int edge : vert_edges) {
              sum += before[bke::mesh::edge_other_vert(body.edges[edge], v)];
            }
            lift[v] = sum / float(vert_edges.size() + 1) * body.weight[v];
          }
        });
      }
      if (fmd.flag & MOD_FLESH_CREASE_CONTACT) {
        limit_lift(body, rest, normals, positions, lift);
      }
    }
    threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
      for (const int v : range) {
        if (lift[v] != 0.0f) {
          positions[v] += normals[v] * lift[v];
          moved[v] = true;
        }
        if (depth[v] > 0.0f) {
          moved[v] = true;
        }
      }
    });
  }

  /* Pass 3: every moved point inside a collider (contact and bulge alike) rests on its surface.
   * A contact point leaves along its patch's mean inward normal, the same direction for the whole
   * patch, so the pressed flesh flattens against the collider in its own layout (a parallel
   * projection never folds it over itself, however deep the press, while the nearest surface of a
   * deep press can be any side). A raised point that rose into a collider goes back down along
   * its own normal. Where no way out lies within EXIT_REACH thicknesses, the nearest surface. */
  Array<float3> target(positions.as_span());
  threading::parallel_for(IndexRange(verts_num), 256, [&](const IndexRange range) {
    for (const int v : range) {
      if (!moved[v]) {
        continue;
      }
      const float gap = SURFACE_GAP * body.thickness[v];
      const float grow = 0.5f * body.thickness[v];
      /* The colliders it is actually inside now (whether it is clear of all, from the same scan):
       * the fallback below never takes it into another. */
      Vector<bool, 16> holding(colliders.size(), false);
      if (!blocking(colliders, positions[v], grow, gap, holding)) {
        if (edge_depth[v] > 0.0f && !math::is_zero(press_dir[v])) {
          target[v] = positions[v] +
                      press_dir[v] * std::min(edge_depth[v] + gap, EXIT_REACH * body.thickness[v]);
        }
        continue;
      }
      const float3 dir = depth[v] > 0.0f && !math::is_zero(press_dir[v]) ? press_dir[v] :
                                                                           -normals[v];
      /* The way out must leave every collider, not only the one it crosses first (a seat and a
       * hand overlapping): from each surface crossed, on along the same line, within the reach. */
      bool out_found = false;
      if (!math::is_zero(dir)) {
        float3 from = positions[v];
        float left = EXIT_REACH * body.thickness[v];
        float3 exit(0.0f);
        /* Each collider can be entered and left along a line: twice as many steps as colliders, and
         * two more, within the reach. */
        for ([[maybe_unused]] const int step : IndexRange(2 * colliders.size() + 2)) {
          if (left <= 0.0f || !exit_point(colliders, from, dir, left, exit)) {
            break;
          }
          /* Strictly outside every collider: the step of `gap` is along the way out, which can run at a
           * slant to the surface it leaves (a sphere), so only a fraction of it lies along that normal. */
          const float3 out = exit + dir * gap;
          if (outside_all(colliders, out, grow, 0.0f)) {
            target[v] = out;
            out_found = true;
            break;
          }
          left -= math::distance(from, out);
          from = out;
        }
      }
      if (out_found) {
        continue;
      }
      /* Otherwise the nearest surface of a collider it is inside whose point clears every other
       * collider; where none does (wedged between overlapping colliders, or colliders interleaving
       * more intervals along the way out than its steps reach), the nearest one that takes it into
       * no collider it was not already inside; where none does that either, it stays. */
      float best_sq = FLT_MAX;
      bool best_clear = false;
      for (const Collider &collider : colliders) {
        SurfaceHit hit;
        if (!blocks(collider, positions[v], grow, gap, &hit) || hit.dist_sq == FLT_MAX) {
          /* Not inside it (nor within the gap of its own surface), or its nearest triangle is
           * degenerate: no surface to rest on. One query decides both. */
          continue;
        }
        const float3 candidate = hit.co + hit.no * gap;
        bool clear, enters;
        judge_clearance(colliders, candidate, grow, 0.5f * gap, holding, clear, enters);
        if (enters) {
          continue; /* Into a collider it was not inside: never a way out. */
        }
        if ((clear && !best_clear) || (clear == best_clear && hit.dist_sq < best_sq)) {
          target[v] = candidate;
          best_sq = hit.dist_sq;
          best_clear = clear;
        }
      }
    }
  });
  if (!(fmd.flag & MOD_FLESH_CREASE_CONTACT)) {
    positions.copy_from(target);
    return;
  }
  /* The way out obeys the fold rule too (#fold_caps): a pressed point stops before it would pass
   * through another part of the body in its way (a hem or flap over the skin, the far side of a
   * limb pressed deeper than it is thick) and stays inside the collider there, where skinning had
   * it; everywhere else it rests on the surface. Measured, contact crossing face pairs over
   * skinning alone at the default settings: a robed and an armoured game character (one connected
   * mesh each, hems pressed onto the seat) 498 -> 460 and 356 -> 319 against 460 and 319 with no
   * contact, a thin low-poly body pressed deep 109 -> 83 against 83; points held back: none on
   * the bundled bodies. */
  Array<float> push(verts_num, 0.0f);
  Array<float3> moves(verts_num);
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      moves[v] = target[v] - positions[v];
      const float length = math::length(moves[v]);
      if (length > 0.0f) {
        push[v] = math::dot(moves[v], normals[v]) > 0.0f ? length : -length;
      }
    }
  });
  Array<float> cap(verts_num);
  fold_caps(body, rest, normals, positions, push, cap, moves);
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      const float length = std::abs(push[v]);
      if (length > 0.0f) {
        positions[v] += moves[v] * std::min(1.0f, cap[v] / length);
      }
    }
  });
}

/** The body's thickness at rest, as `flesh_body.measure_thickness` stores it in `flesh_thickness`: the
 * distance along each point's inward normal to the far side (a ray that never meets it takes the
 * median), kept within THICKNESS_MIN/MAX_RATIO of the median and smoothed THICKNESS_SMOOTH passes.
 * Used when the body was never measured, so Flesh works however it was added (the Add Modifier
 * menu, a script, a typed agent edit); measuring once stores it and saves this each evaluation. */
static void measure_thickness(const Mesh &mesh,
                              const Span<float3> rest,
                              MutableSpan<float> thickness)
{
  const OffsetIndices<int> faces = mesh.faces();
  const Span<int> corner_verts = mesh.corner_verts();
  const Span<int2> edges = mesh.edges();
  const int verts_num = rest.size();
  Array<float3> face_normals(faces.size());
  bke::mesh::normals_calc_faces(rest, faces, corner_verts, face_normals);
  Array<float3> normals(verts_num);
  bke::mesh::normals_calc_verts(
      rest, faces, corner_verts, mesh.vert_to_face_map(), face_normals, normals);
  /* In double: the distance between two finite far points can overflow a float. */
  Array<double> lengths(edges.size());
  for (const int edge : edges.index_range()) {
    lengths[edge] = math::distance(double3(rest[edges[edge][0]]), double3(rest[edges[edge][1]]));
  }
  double median_edge = 0.0;
  if (!lengths.is_empty()) {
    std::nth_element(lengths.begin(), lengths.begin() + lengths.size() / 2, lengths.end());
    median_edge = lengths[lengths.size() / 2];
  }
  const float start = float(std::clamp(median_edge * 0.01, 1e-7, double(FLT_MAX) * 1e-3));
  const GroupedSpan<int> vert_to_edge = mesh.vert_to_edge_map();
  Array<float> local_edge(verts_num, float(median_edge));
  threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      const Span<int> ve = vert_to_edge[v];
      if (!ve.is_empty()) {
        float esum = 0.0f;
        for (const int edge : ve) {
          esum += math::distance(rest[v], rest[bke::mesh::edge_other_vert(edges[edge], v)]);
        }
        local_edge[v] = esum / float(ve.size());
      }
    }
  });
  bke::BVHTreeFromMesh tree = bke::bvhtree_from_mesh_corner_tris_ex(
      rest, faces, corner_verts, mesh.corner_tris(), IndexMask(faces.size()));
  Array<float> found(verts_num, -1.0f);
  Array<bool> cavity_exit(verts_num, false);
  if (tree.tree != nullptr) {
    threading::parallel_for(IndexRange(verts_num), 1024, [&](const IndexRange range) {
      for (const int v : range) {
        const float3 direction = -normals[v];
        if (math::length_squared(direction) < 1e-12f ||
            std::abs(math::length_squared(direction) - 1.0f) > 1e-4f)
        {
          continue; /* A loose vertex has no usable unit normal: it takes the median below. */
        }
        const float3 ref = std::abs(direction.z) < 0.85f ? float3(0.0f, 0.0f, 1.0f) :
                                                           float3(1.0f, 0.0f, 0.0f);
        const float3 t1 = math::normalize(math::cross(direction, ref));
        const float3 t2 = math::normalize(math::cross(direction, t1));
        const float3 dirs[5] = {
            direction,
            math::normalize(direction + t1 * 0.42f),
            math::normalize(direction - t1 * 0.42f),
            math::normalize(direction + t2 * 0.42f),
            math::normalize(direction - t2 * 0.42f),
        };
        const float thin_thr = 4.5f * std::max(local_edge[v], start);
        const float cav_span = 12.0f * std::max(local_edge[v], start);
        float samples[5];
        int n_samples = 0;
        int n_exiting = 0;
        for (const float3 &rdir : dirs) {
          const float3 origin = rest[v] + rdir * start;
          if (!finite_vector(origin)) {
            continue;
          }
          BVHTreeRayHit hit;
          hit.index = -1;
          hit.dist = FLT_MAX;
          if (BLI_bvhtree_ray_cast(
                  tree.tree, origin, rdir, 0.0f, &hit, tree.raycast_callback, &tree) == -1)
          {
            continue;
          }
          float d_ray = hit.dist + start;
          const bool exiting_wall = math::dot(float3(hit.no), rdir) > 0.05f;
          if (exiting_wall) {
            n_exiting++;
          }
          /* Interior cavity skip (mouth bag / eye socket): only when exiting a thin solid wall
           * into an internal cavity (hit normal faces along rdir, never an outer garment layer
           * hitting the front face of underlying skin). */
          if (exiting_wall && d_ray < thin_thr) {
            const float3 orig2 = float3(hit.co) + rdir * start;
            BVHTreeRayHit hit2;
            hit2.index = -1;
            hit2.dist = cav_span;
            if (finite_vector(orig2) &&
                BLI_bvhtree_ray_cast(
                    tree.tree, orig2, rdir, 0.0f, &hit2, tree.raycast_callback, &tree) != -1 &&
                math::dot(float3(hit2.no), rdir) < -0.10f)
            {
              const float3 orig3 = float3(hit2.co) + rdir * start;
              BVHTreeRayHit hit3;
              hit3.index = -1;
              hit3.dist = FLT_MAX;
              if (finite_vector(orig3) &&
                  BLI_bvhtree_ray_cast(
                      tree.tree, orig3, rdir, 0.0f, &hit3, tree.raycast_callback, &tree) != -1)
              {
                const float d3 = math::distance(rest[v], float3(hit3.co));
                if (std::isfinite(d3) && d3 > d_ray) {
                  d_ray = d3;
                }
              }
            }
          }
          samples[n_samples++] = d_ray;
        }
        if (n_samples > 0) {
          std::sort(samples, samples + n_samples);
          found[v] = samples[n_samples / 2];
          cavity_exit[v] = n_exiting > 0;
        }
      }
    });
  }
  Vector<float> hits;
  for (const float value : found) {
    if (value > 0.0f) {
      hits.append(value);
    }
  }
  thickness.fill(0.0f);
  if (hits.is_empty()) {
    return;
  }
  std::sort(hits.begin(), hits.end());
  const float median = hits[hits.size() / 2];
  for (const int v : IndexRange(verts_num)) {
    float val = found[v] > 0.0f ? found[v] : median;
    const float edge_floor = std::min(median * 0.65f, 4.0f * local_edge[v]);
    if (cavity_exit[v] && val < edge_floor && val < 0.45f * median) {
      val = edge_floor;
    }
    thickness[v] = std::clamp(
        val, median * THICKNESS_MIN_RATIO, median * THICKNESS_MAX_RATIO);
  }
  /* Each pass: half its own, half its neighbors' mean (points without edges keep theirs). */
  Array<float> previous(verts_num);
  for ([[maybe_unused]] const int pass : IndexRange(THICKNESS_SMOOTH)) {
    previous.as_mutable_span().copy_from(thickness);
    threading::parallel_for(IndexRange(verts_num), 4096, [&](const IndexRange range) {
      for (const int v : range) {
        const Span<int> vert_edges = vert_to_edge[v];
        if (vert_edges.is_empty()) {
          continue;
        }
        float sum = 0.0f;
        for (const int edge : vert_edges) {
          sum += previous[bke::mesh::edge_other_vert(edges[edge], v)];
        }
        thickness[v] = 0.5f * previous[v] + 0.5f * sum / float(vert_edges.size());
      }
    });
  }
}

static void deform_verts(ModifierData *md,
                         const ModifierEvalContext *ctx,
                         Mesh *mesh,
                         MutableSpan<float3> positions)
{
  const FleshModifierData &fmd = *reinterpret_cast<const FleshModifierData *>(md);
  if (mesh == nullptr || mesh->verts_num != positions.size() || mesh->verts_num == 0) {
    return;
  }
  const bool joints = fmd.strength > 0.0f && (fmd.joint_bulge > 0.0f || fmd.joint_tighten > 0.0f);
  const Vector<Collider> colliders = gather_colliders(md, fmd, *ctx);
  if (!joints && colliders.is_empty()) {
    return; /* Nothing can move: no thickness, normals or strain to work out. */
  }
  Array<float3> rest_storage;
  const Span<float3> rest = rest_positions(*ctx->object, *mesh, rest_storage);
  if (rest.size() != positions.size()) {
    BKE_modifier_set_error(ctx->object,
                           md,
                           "The rest shape does not match: move Flesh above modifiers that add, "
                           "remove or reorder geometry, or turn on Add Rest Position");
    return;
  }
  /* Every position read finite before anything is sorted, smoothed or put in a tree: a NaN rest
   * position would reach the edge-length median and the trees; a NaN input is left as it came. */
  auto finite = [](const Span<float3> values) {
    return threading::parallel_reduce(
        values.index_range(),
        4096,
        true,
        [&](const IndexRange range, bool ok) {
          for (const int v : range) {
            ok = ok && std::isfinite(values[v].x) && std::isfinite(values[v].y) &&
                 std::isfinite(values[v].z);
          }
          return ok;
        },
        std::logical_and<>());
  };
  if (!finite(positions)) {
    return;
  }
  if (!finite(rest)) {
    BKE_modifier_set_error(ctx->object,
                           md,
                           "Some rest shape positions are not numbers: Flesh leaves the mesh as it is");
    return;
  }
  /* The stored thickness only as Flesh stores it (one float per point; another type would be
   * converted silently), and only finite, positive values within the measured range of their
   * median: anything else measures again, a value past the range is held to it, and a point whose
   * thickness is still unusable gets none and does not move (its weight is 0, below). */
  const GroupedSpan<int> loose_check = mesh->vert_to_edge_map();
  const bke::AttributeAccessor attributes = mesh->attributes();
  const std::optional<bke::AttributeMetaData> meta = attributes.lookup_meta_data(
      THICKNESS_ATTRIBUTE);
  Array<float> thickness(positions.size());
  bool usable = meta && meta->domain == bke::AttrDomain::Point &&
                meta->data_type == bke::AttrType::Float;
  if (usable) {
    const VArraySpan<float> stored = *attributes.lookup<float>(THICKNESS_ATTRIBUTE,
                                                                bke::AttrDomain::Point);
    usable = stored.size() == positions.size();
    if (usable) {
      thickness.as_mutable_span().copy_from(stored);
    }
  }
  if (!usable) {
    measure_thickness(*mesh, rest, thickness);
  }
  {
    Vector<float> valid;
    for (const float value : thickness) {
      if (std::isfinite(value) && value > 0.0f) {
        valid.append(value);
      }
    }
    /* No thickness exceeds the rest shape's own size: the diagonal of the bounds of its skin (the
     * points with an edge; a loose point moves nowhere, so it must not widen the reach either). A
     * finite but huge stored value (FLT_MAX) would overflow the reaches below. In double
     * throughout: neither the diagonal of a float range nor four times the median can overflow
     * there. */
    double size = 0.0;
    {
      double3 low(std::numeric_limits<double>::max()), high(-std::numeric_limits<double>::max());
      bool any = false;
      for (const int v : rest.index_range()) {
        if (loose_check[v].is_empty()) {
          continue;
        }
        const double3 point(rest[v]);
        low = math::min(low, point);
        high = math::max(high, point);
        any = true;
      }
      size = any ? math::distance(low, high) : 0.0;
      /* Within float range, as the thickness it caps. */
      size = std::min(size, double(FLT_MAX) * 0.25);
    }
    float most = 0.0f;
    if (!valid.is_empty()) {
      std::nth_element(valid.begin(), valid.begin() + valid.size() / 2, valid.end());
      most = float(std::min(double(valid[valid.size() / 2]) * THICKNESS_MAX_RATIO, size));
    }
    threading::parallel_for(thickness.index_range(), 4096, [&](const IndexRange range) {
      for (const int v : range) {
        const float value = thickness[v];
        thickness[v] = (std::isfinite(value) && value > 0.0f) ? std::min(value, most) : 0.0f;
      }
    });
  }

  /* Soft (1) to firm (0) per point, as Blender's modifiers read a vertex group: no group named, or
   * one the mesh lacks, is the whole body; a named group with no weights at all is none of it. */
  Array<float> weight(mesh->verts_num, 1.0f);
  const MDeformVert *dvert = nullptr;
  int defgrp_index = -1;
  MOD_get_vgroup(ctx->object, mesh, fmd.vertex_group, &dvert, &defgrp_index);
  const bool invert = fmd.flag & MOD_FLESH_INVERT_VGROUP;
  if (defgrp_index != -1) {
    threading::parallel_for(weight.index_range(), 4096, [&](const IndexRange range) {
      for (const int v : range) {
        weight[v] = BKE_defvert_array_find_weight_safe(dvert, v, defgrp_index, invert);
      }
    });
  }
  /* A point with no usable thickness, or with no edge at all (a loose vertex is no skin: it has no
   * strain, no surface and no rest of its own that the edges could confirm), stays where it is. So a
   * modifier before Flesh that reorders only loose vertices changes nothing Flesh does. */
  threading::parallel_for(weight.index_range(), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      if (thickness[v] <= 0.0f || loose_check[v].is_empty()) {
        weight[v] = 0.0f;
      }
    }
  });
  /* What came in, so a position that would not be finite keeps it (degenerate input never spreads
   * NaN through the smoothing passes into the mesh). */
  const Array<float3> input(positions.as_span());

  BodyData body;
  body.faces = mesh->faces();
  body.corner_verts = mesh->corner_verts();
  body.corner_tris = mesh->corner_tris();
  body.edges = mesh->edges();
  body.vert_to_edge = mesh->vert_to_edge_map();
  body.vert_to_face = mesh->vert_to_face_map();
  body.thickness = thickness;
  body.weight = weight;

  Array<float3> face_normals(mesh->faces_num);
  bke::mesh::normals_calc_faces(positions, body.faces, body.corner_verts, face_normals);
  Array<float3> normals(mesh->verts_num);
  bke::mesh::normals_calc_verts(
      positions, body.faces, body.corner_verts, body.vert_to_face, face_normals, normals);

  if (joints) {
    body.several_pieces = (fmd.flag & MOD_FLESH_CREASE_CONTACT) && several_pieces(*mesh, body.edges);
    Array<float> strain(mesh->verts_num);
    vertex_strain(
        body.vert_to_edge, body.edges, positions, rest, std::max<int>(fmd.smooth_iterations, 0),
        strain);
    deform_joints(fmd, body, rest, strain, normals, positions);
  }
  if (!colliders.is_empty()) {
    deform_contact(fmd, body, rest, colliders, normals, positions);
  }
  threading::parallel_for(positions.index_range(), 4096, [&](const IndexRange range) {
    for (const int v : range) {
      const float3 &p = positions[v];
      if (!(std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z))) {
        positions[v] = input[v];
      }
    }
  });
}

static void panel_draw(const bContext * /*C*/, Panel *panel)
{
  ui::Layout &layout = *panel->layout;

  PointerRNA ob_ptr;
  PointerRNA *ptr = modifier_panel_get_property_pointers(panel, &ob_ptr);
  layout.use_property_split_set(true);

  const Object *ob = static_cast<const Object *>(ob_ptr.data);
  if (ob != nullptr && ob->type == OB_MESH) {
    /* Measuring stays on offer once measured: after the rest shape changes, the stored thickness is
     * stale until measured again. */
    if (!id_cast<const Mesh *>(ob->data)->attributes().contains(THICKNESS_ATTRIBUTE)) {
      layout.label(IFACE_("Measured every frame: measure once to make it faster"), ICON_INFO);
    }
    if (WM_operatortype_find("ANGELO_OT_flesh_measure", true) != nullptr) {
      layout.op("ANGELO_OT_flesh_measure", IFACE_("Measure Body"), ICON_NONE);
    }
  }
  /* Flesh runs on the points it gets: on the cage, before a Subdivision Surface, it costs a fraction
   * of the subdivided mesh's time and the subdivision smooths it (doc/angelo/flesh.rst, Performance). */
  if (ob != nullptr) {
    const ModifierData *self = static_cast<const ModifierData *>(ptr->data);
    for (const ModifierData &md : ob->modifiers) {
      if (&md == self) {
        break;
      }
      if (ELEM(md.type, eModifierType_Subsurf, eModifierType_Multires) &&
          (md.mode & eModifierMode_Realtime))
      {
        layout.label(IFACE_("Faster with Subdivision after Flesh"), ICON_INFO);
        break;
      }
    }
    /* Not first in the stack: Apply would evaluate only Flesh on the cage, as Blender applies
     * every deformer that is not first (no Armature before it, so no joint squash), and refuses
     * (both Apply and Apply as Shape Key); the posed result bakes through Convert to Mesh. */
    if (self != static_cast<const ModifierData *>(ob->modifiers.first())) {
      layout.label(IFACE_("To bake the posed flesh, use Object > Convert > Mesh"), ICON_INFO);
    }
    /* A heavy mesh, whatever is above it: the cost stated plainly, and the way out
     * (flesh_logic.HEAVY_POINTS). */
    if (ob->type == OB_MESH &&
        id_cast<const Mesh *>(ob->data)->verts_num >= HEAVY_POINTS)
    {
      layout.label(IFACE_("Heavy mesh: tens of milliseconds a frame"), ICON_INFO);
      layout.label(IFACE_("Faster on a lighter mesh with Subdivision after Flesh"), ICON_BLANK1);
    }
  }

  layout.prop(ptr, "strength", UI_ITEM_NONE, std::nullopt, ICON_NONE);

  ui::Layout *col = &layout.column(false, IFACE_("Joints"));
  col->prop(ptr, "joint_bulge", UI_ITEM_NONE, IFACE_("Bulge"), ICON_NONE);
  col->prop(ptr, "joint_tighten", UI_ITEM_NONE, IFACE_("Tighten"), ICON_NONE);
  col->prop(ptr, "use_crease_contact", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  col->prop(ptr, "smooth_iterations", UI_ITEM_NONE, std::nullopt, ICON_NONE);

  col = &layout.column(false, IFACE_("Contact"));
  col->prop(ptr, "collection", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  col->prop(ptr, "collider_influence", UI_ITEM_NONE, IFACE_("Influence"), ICON_NONE);
  col->prop(ptr, "contact_bulge", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  col->prop(ptr, "bulge_radius", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  col->prop(ptr, "softness", UI_ITEM_NONE, std::nullopt, ICON_NONE);

  modifier_vgroup_ui(layout, ptr, &ob_ptr, "vertex_group", "invert_vertex_group", std::nullopt);

  modifier_error_message_draw(layout, ptr);
}

static void panel_register(ARegionType *region_type)
{
  modifier_panel_register(region_type, eModifierType_Flesh, panel_draw);
}

ModifierTypeInfo modifierType_Flesh = {
    /*idname*/ "Flesh",
    /*name*/ N_("Flesh"),
    /*struct_name*/ "FleshModifierData",
    /*struct_size*/ sizeof(FleshModifierData),
    /*srna*/ &RNA_FleshModifier,
    /*type*/ ModifierTypeType::OnlyDeform,
    /*flags*/ eModifierTypeFlag_AcceptsMesh,
    /*icon*/ ICON_MOD_SOFT,

    /*copy_data*/ BKE_modifier_copydata_generic,

    /*deform_verts*/ deform_verts,
    /*deform_matrices*/ nullptr,
    /*deform_verts_EM*/ nullptr,
    /*deform_matrices_EM*/ nullptr,
    /*modify_mesh*/ nullptr,
    /*modify_geometry_set*/ nullptr,

    /*init_data*/ init_data,
    /*required_data_mask*/ required_data_mask,
    /*free_data*/ nullptr,
    /*is_disabled*/ nullptr,
    /*update_depsgraph*/ update_depsgraph,
    /*depends_on_time*/ nullptr,
    /*depends_on_normals*/ nullptr,
    /*foreach_ID_link*/ foreach_ID_link,
    /*foreach_tex_link*/ nullptr,
    /*free_runtime_data*/ nullptr,
    /*panel_register*/ panel_register,
    /*blend_write*/ nullptr,
    /*blend_read*/ nullptr,
    /*foreach_cache*/ nullptr,
    /*foreach_working_space_color*/ nullptr,
};

}  // namespace blender
