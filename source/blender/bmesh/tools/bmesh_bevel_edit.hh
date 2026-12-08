/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bmesh
 *
 * Editing bevels that were already applied (`doc/angelo/bevel_edit.rst`): find the chamfers and
 * fillets in a mesh, collapse them back to sharp edges, and build them again at another width,
 * segment count or profile with Blender's own bevel.
 *
 * A bevel here is a *strip*: quads `segments` faces across, between two *support* faces, where
 * every edge it crosses turns the same way and the supports are wider than the strip. Where
 * strips meet, the faces enclosed by their ends are a *corner patch*. The detection reads only
 * the geometry (angles and widths), never names, materials or a history.
 */

#include <array>
#include <memory>
#include <optional>

#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender {
struct BMesh;
struct BMFace;
struct BMEdge;
}  // namespace blender

namespace blender::bmesh::bevel_edit {

struct DetectParams {
  /** Edges whose faces turn less than this (radians) are flat: they end a cross-section. Well above
   * float noise on planar faces (about 1e-6), and below the turn of a square-ish profile's outermost
   * segment (0.08 degrees for profile 0.8 at 4 segments), which is still part of its bevel. */
  float flat_angle = 0.000349066f; /* 0.02 degrees */
  /** Most a strip may turn in total (radians); parallel supports have no sharp edge to restore. */
  float max_turn = 2.96705973f; /* 170 degrees */
  /** Each support must reach at least this many times the strip's widest face across. */
  float support_ratio = 2.0f;
  /** Widest strip accepted, in the mesh's units, measured across; 0 accepts any width. */
  float max_width = 0.0f;
  /** Keep only bevels touching a face, edge or vertex with #BM_ELEM_SELECT. */
  bool only_selected = false;
  /** Leave out every bevel group that would change a hidden element (Edit Mode's rule). */
  bool skip_hidden = false;
  /**
   * Generated and exported meshes often arrive triangulated, each bevel quad split in two. Pair two
   * triangles across their shared edge when that edge turns less than half as much as the quad's
   * two opposite edges, which both turn the same way (a bevel quad's diagonal is flatter than the
   * bevel), and only when joining them loses nothing (same face data and flags, a plain diagonal,
   * corner data continuous across it). Pairs that end up in no bevel are split back at once, pairs
   * in a bevel #unbevel leaves alone (a refused group) are split back by it. #split_pairs
   * restores any remaining pair using the marker owned by this detection. Changes the mesh:
   * use #find_bevel_faces to map matches without pairing on the source mesh.
   */
  bool pair_triangles = false;
};

/** One connected bevel strip. */
struct Strip {
  Vector<BMFace *> faces;
  /** Per face, its two *rungs*: the edges it was not crossed by. Each lies inside one
   * cross-section, joining two of its vertices. */
  Vector<std::array<BMEdge *, 2>> rungs;
  /** Faces across the strip (the most common count over its cross-sections). */
  int segments = 0;
  /** Mean distance from the sharp edge to the strip's rails, measured on the supports (Blender's
   * "Offset" width). Zero until #unbevel measured it. */
  float width = 0.0f;
  /** Blender's bevel profile (0.25 straight, 0.5 round, 1 square) fitted to the strip's inner
   * vertices; -1 when it has none (one segment). */
  float profile = -1.0f;
  /** The chosen profile for this strip's entire connected group, set before a Rebuild weld. */
  float rebuild_profile = 0.5f;
  /** Total turn across the strip, radians, positive for convex (outward) bevels. */
  float turn = 0.0f;
  /** How many cross-sections (columns of vertices from one rail to the other) it has. */
  int cross_sections = 0;
};

struct Detection {
  Vector<Strip> strips;
  /** Faces where strips meet (corner patches), each enclosed by strip ends. */
  Vector<BMFace *> corner_faces;
  /** Cross-section rings left out because they exceeded the walk or stretch search budget. */
  int rings_skipped = 0;
  /** Bevel groups left out because they would change a hidden element
   * (#DetectParams::skip_hidden). */
  int groups_hidden = 0;
  /** Pairs joined during detection, including those already split back. */
  int pairs_joined = 0;
  /** The owned marker's index within the integer loop layers, or -1 when there is none. */
  int pair_layer = -1;
};

/** Find the bevels. Reads the mesh (unless #DetectParams::pair_triangles); uses #BM_ELEM_TAG on
 * faces and edges as scratch. */
Detection detect(BMesh *bm, const DetectParams &params);

struct BevelFaces {
  Vector<BMFace *> faces;
  int strips = 0;
};

/** Find the original faces of strips and corners without editing the input mesh. */
BevelFaces find_bevel_faces(BMesh *bm, const DetectParams &params);

/** Restore the surviving triangle pairs joined by this detection and free its marker. */
void split_pairs(BMesh *bm, const Detection &detection);

struct UnbevelParams {
  /** Mark the restored sharp edges Sharp (for Smooth by Angle and Weighted Normal). */
  bool mark_sharp = true;
  /** Original mesh indices used by vertex parents. Do not weld groups that touch these points. */
  Span<int> parent_vertices;
};

/** Why #unbevel left a bevel group as it was. */
enum class Refusal {
  None = 0,
  /** A cross-section or corner with fewer than two faces around it to meet at. */
  FewSupports,
  /** Its supports are (nearly) parallel: no edge to restore. */
  Parallel,
  /** The supports meet much further away than the bevel is wide. */
  TooFar,
  /** Three or more supports that do not meet at one point (moved after beveling). */
  PlanesDisagree,
  /** The bevel kernel needs settings shared by the group that were not specified. */
  RebuildSettings,
  /** A weld would move or delete a vertex used by a vertex parent. */
  VertexParent,
  /** Rebuilding the group with its own measured settings does not give its bevel back (other face
   * or vertex counts): it cannot be rebuilt differently either (#reproduction_gate). */
  NotReproduced,
  Count,
};

struct UnbevelResult {
  int strips = 0;
  /** Bevel groups (strips joined by corners) collapsed and refused. */
  int groups = 0;
  int groups_refused = 0;
  /** #groups_refused by #Refusal (index 0 unused). */
  std::array<int, int(Refusal::Count)> refused_by = {};
  /** Vertex indices (of the detection's mesh, before the weld) of the refused groups, left as they
   * were: the reproduction gate tells a group left alone from one welded without output. */
  Vector<int> refused_vertices;
  int faces_before = 0;
  int faces_after = 0;
  /** Edges with other than two faces, before and after. */
  int non_manifold_before = 0;
  int non_manifold_after = 0;
  /** Furthest a restored corner vertex is from its supports' planes (0 for planar supports). */
  float max_plane_error = 0.0f;
  /** Furthest a vertex moved. */
  float max_move = 0.0f;
  /** How many sharp edges were restored. */
  int restored_edges = 0;
  /** The restored sharp edges, valid until the mesh is edited again (#rebevel empties it once its
   * bevel replaced them). */
  Vector<BMEdge *> sharp_edges;
  /** Per restored edge, the strip it came from (an index into the detection's strips). */
  Vector<int> sharp_edge_strip;
  /** The detection's strips with their measured width and profile filled in. Their #Strip::faces
   * and #Strip::rungs are emptied: those faces and edges no longer exist. */
  Vector<Strip> measured;
};

/**
 * Collapse every detected strip and corner patch to a sharp edge or corner: each cross-section
 * (and each corner patch) becomes one vertex at the least-squares meeting point of the support
 * planes around it. A group whose meeting point is ill-defined (supports nearly parallel) is
 * refused and left as it was.
 *
 * If `paired` is given, detection ran on that copy of `bm`. Apply its weld to the original
 * without pairing or splitting the original triangles.
 */
UnbevelResult unbevel(BMesh *bm,
                     const Detection &detection,
                     const UnbevelParams &params,
                     BMesh *paired = nullptr,
                     float flat_angle = DetectParams{}.flat_angle);

struct RebevelParams {
  /** New width (Offset) for every strip; <= 0 keeps each strip's measured width, times
   * #width_scale. */
  float width = 0.0f;
  /** When #width is not set: each strip's own measured width times this, so widening keeps a
   * mesh's narrow and wide bevels in proportion. */
  float width_scale = 1.0f;
  /** New segment count; <= 0 keeps each strip's own. */
  int segments = 0;
  /** New profile (0..1); < 0 keeps each strip's fitted profile (0.5 when it had one segment). */
  float profile = -1.0f;
  bool clamp_overlap = true;
  bool harden_normals = false;
  Span<int> parent_vertices;
  /** Vertex indices of bevel groups that rebuilding as they are does not give back
   * (#ReproductionGate::unreproduced): refused (#Refusal::NotReproduced). */
  Span<int> unreproduced_vertices;
  /** Vertex indices of bevels whose own profile the round trip did not reproduce
   * (#ReproductionGate::unverified). With #profile < 0 their groups are refused
   * (#Refusal::RebuildSettings: choose Segments or Shape). */
  Span<int> unverified_vertices;
};

struct RebevelResult;

/** What rebuilding every bevel as it is showed (vertex indices of the mesh being edited). */
struct ReproductionGate {
  /** Groups that do not come back whatever profile is asked for: other bevel face or vertex counts,
   * a vertex off the rebuilt bevel at every profile tried, or none made at all. */
  Vector<int> unreproduced;
  /** Strips and corner faces with a vertex off the rebuilt bevel (more than twice the corner scatter
   * the profile fit admits) at their own reading: refused when keeping each own profile (As Now). */
  Vector<int> unverified;
  /** Groups the rebuild as it is left alone (no shared setting). */
  Vector<int> unjudged;
  /** Every group's vertex indices (one list per group), to judge groups whole across rebuilds. */
  Vector<Vector<int>> groups;
};

/** The original bevels read before a rebuild (#judge_reproduction). */
struct ReproductionSnapshot;
struct ReproductionSnapshotDeleter {
  void operator()(ReproductionSnapshot *snapshot) const;
};
using ReproductionSnapshotPtr = std::unique_ptr<ReproductionSnapshot, ReproductionSnapshotDeleter>;

/** Read the detected bevels of `read` (the detection's mesh) before rebuilding. */
ReproductionSnapshotPtr reproduction_snapshot(BMesh *read, const Detection &found);
/** Compare a rebuild with its own settings (#rebuilds_as_is) against the snapshot. */
ReproductionGate judge_reproduction(const ReproductionSnapshot &snapshot, const RebevelResult &rebuilt);
/** The gate for `bm`: cached for the same mesh and settings, else rebuilt as it is on a copy. */
ReproductionGate reproduction_gate(BMesh *bm, const DetectParams &detect_params, const RebevelParams &params);
std::optional<ReproductionGate> cached_reproduction(BMesh *bm,
                                                    const DetectParams &detect_params,
                                                    const RebevelParams &params);
void remember_reproduction(BMesh *bm,
                           const DetectParams &detect_params,
                           const RebevelParams &params,
                           const ReproductionGate &gate);
/** Vertex indices of bevels whose reading (bevel or support, segment count) changes with the
 * flat-angle threshold halved or doubled: As Now keeps no reliable own settings for them. */
Vector<int> ambiguous_reading(BMesh *bm, const DetectParams &detect_params);
/** Width, segments and profile all each bevel's own: the rebuild is its own reproduction test. */
bool rebuilds_as_is(const RebevelParams &params);

struct RebevelResult {
  UnbevelResult unbevel;
  /** Faces the new bevels made. */
  int faces_made = 0;
  /** Calls to Blender's bevel (one per distinct segment count and profile). */
  int bevel_calls = 0;
  /** The segment counts and profiles the new bevels were built with (each strip's own, or what was set). */
  int segments_min = 0, segments_max = 0;
  float profile_min = -1.0f, profile_max = -1.0f;
  /** The faces the new bevels made (valid until the mesh is edited again). */
  Vector<BMFace *> new_faces;
};

/** #unbevel, then bevel the restored edges again with `params` (Blender's bevel operator). */
RebevelResult rebevel(BMesh *bm,
                     const Detection &detection,
                     const RebevelParams &params,
                     BMesh *paired = nullptr,
                     float flat_angle = DetectParams{}.flat_angle);

struct SoftenParams {
  /** Edges whose faces turn more than this (radians) are softened. */
  float angle = 0.523599f; /* 30 degrees */
  float width = 0.0f;      /* Offset; must be > 0. */
  int segments = 3;
  float profile = 0.5f;
  bool clamp_overlap = true;
  bool harden_normals = false;
  Span<int> parent_vertices;
};

struct SoftenResult {
  /** Sharp edges beveled; edges already in a bevel are left alone. */
  int edges = 0;
  int edges_refused_vertex_parent = 0;
  int faces_made = 0;
  Vector<BMFace *> new_faces;
};

/** Bevel the sharp edges outside existing strips and corners. Detection pairs on a copy. */
SoftenResult soften(BMesh *bm, const DetectParams &detect_params, const SoftenParams &params);

/** Edges with other than two faces (the topology check every result reports). */
int count_non_manifold_edges(BMesh *bm);

}  // namespace blender::bmesh::bevel_edit
