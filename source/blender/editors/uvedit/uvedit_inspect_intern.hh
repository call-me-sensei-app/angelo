/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup eduv
 *
 * Shared by uvedit_inspect.cc (reading, analysing) and uvedit_inspect_cache.cc (the overlay's per-editor cache).
 */

#include <atomic>
#include <memory>

#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_string_ref.hh"

#include "ED_uv_inspect.hh"

namespace blender {
struct Object;
}

namespace blender::ed::uv_inspect {

/** One mesh's UV data, copied so it can be analysed on another thread. */
struct MeshSnapshot {
  Array<float2> uvs;
  Array<int> face_offsets;
  Array<int> corner_verts;
  Array<int> corner_edges;
  int edges_num = 0;
  Array<bool> face_skip;

  geometry::UVInspectMesh view() const;
};

/** The UV map read from a mesh object: the settings' one, else its active map. */
StringRef object_uv_map(const Object &ob, const Settings &settings);

/** Read a mesh object's UVs (its edit mesh in Edit Mode). False if it is no mesh or lacks the UV map. */
bool read_object(Object &ob, const Settings &settings, MeshSnapshot &r);

/** A hash of everything the analysis reads, to skip re-analysing an unchanged layout. */
uint64_t snapshot_hash(Span<MeshSnapshot> meshes);

/** Run the analysis on read meshes (any thread). `readable[i]` false: mesh i had no UV map. */
std::unique_ptr<Result> analyse(Span<MeshSnapshot> meshes,
                                Span<bool> readable,
                                const Settings &settings,
                                bool want_draw_tris,
                                const std::atomic<bool> *cancel);

}  // namespace blender::ed::uv_inspect
