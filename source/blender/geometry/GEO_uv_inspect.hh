/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup geo
 *
 * UV inspection: which faces of one or more meshes overlap in UV space, lie closer to another island than a
 * padding gap, are mirrored (flipped), or belong to an island that leaves its UDIM tile. One pass over plain
 * arrays, so the UV editor's overlay, its Select operator and the agent's read all share it.
 * Behaviour and costs: doc/angelo/uv_inspect.rst.
 */

#include <atomic>
#include <cstdint>

#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_offset_indices.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender::geometry {

/** Per-face result bits. */
enum UVInspectFlag : uint8_t {
  /** The face's UVs cover part of another face (of any island, its own included), touching aside. */
  UV_INSPECT_OVERLAP = 1 << 0,
  /** A boundary edge of the face is closer than the gap to another island in the same tile. */
  UV_INSPECT_PADDING = 1 << 1,
  /** The face's UVs wind clockwise: the texture is mirrored on it. */
  UV_INSPECT_FLIPPED = 1 << 2,
  /** The face's island is not inside one allowed UDIM tile, or the face has a UV that is not a finite number. */
  UV_INSPECT_BOUNDS = 1 << 3,
};

/** One mesh's UV data. Corner arrays are indexed like the mesh's corners. */
struct UVInspectMesh {
  Span<float2> uvs;
  OffsetIndices<int> faces;
  Span<int> corner_verts;
  Span<int> corner_edges;
  int edges_num = 0;
  /** Faces left out (hidden). Empty: none. */
  Span<bool> face_skip;
};

struct UVInspectParams {
  /** Islands closer than this (UV units) are flagged #UV_INSPECT_PADDING; 0 or less turns the test off. */
  float gap = 0.0f;
  /** UDIM tiles an island may lie in (1001 = the 0-1 square). Empty means {1001}. */
  Span<int> tiles;
  /** Also return the triangles of flagged faces (#UVInspectResult::triangles), split as the analysis split them. */
  bool want_triangles = false;
  /** Set from another thread to stop early: the result then has #UVInspectResult::cancelled set and is partial. */
  const std::atomic<bool> *cancel = nullptr;
};

struct UVInspectCounts {
  int faces = 0;
  int islands = 0;
  /** Islands lying exactly on another island (an intentional stack); never overlaps or padding. */
  int stacked_islands = 0;

  int overlap_faces = 0;
  int padding_faces = 0;
  int flipped_faces = 0;
  int bounds_faces = 0;

  int overlap_islands = 0;
  int padding_islands = 0;
  int flipped_islands = 0;
  int bounds_islands = 0;
};

struct UVInspectTriangle {
  float2 co[3];
  int mesh;
  int face;
};

struct UVInspectResult {
  /** Per input mesh, one #UVInspectFlag mask per face (0 for skipped faces). */
  Vector<Array<uint8_t>> face_flags;
  UVInspectCounts counts;
  /** With #UVInspectParams::want_triangles: every flagged face's UV triangles (none for a face with a UV that is not
   * finite). */
  Vector<UVInspectTriangle> triangles;
  /** Steps of stack detection (candidates visited, corners compared, matching steps): its work, which its budgets
   * bound whatever the layout (doc/angelo/uv_inspect.rst, "Limits"). For tests and diagnostics. */
  uint64_t stack_work_steps = 0;
  /** Visits of the overlap stage's tree queries (nodes entered and candidates tested), which its budgets bound
   * whatever the layout. For tests and diagnostics. */
  uint64_t overlap_work_visits = 0;
  /** Steps of joining the faces around each mesh edge into islands (a step per corner met; on an edge with three or
   * more faces, its corners collected, sorted, grouped, searched in the grid, compared and written back): O(k log k)
   * for an edge k faces share, unless many distinct UVs crowd one cell on both ends. For tests and diagnostics. */
  uint64_t island_join_steps = 0;
  bool cancelled = false;
};

/** The gap Angelo's UV Layout keeps for `mips` mip levels: `2^(mips+1)` texels (uv_layout.rst, "Padding"). */
float uv_inspect_gap(int texture_size, int mips);

UVInspectResult uv_inspect(Span<UVInspectMesh> meshes, const UVInspectParams &params);

}  // namespace blender::geometry
