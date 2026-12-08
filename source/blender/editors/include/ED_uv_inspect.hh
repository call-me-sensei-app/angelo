/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup edutil
 *
 * UV inspection for the UV editor's overlay, its Select operator and Python (doc/angelo/uv_inspect.rst): reads the
 * UVs of meshes (an object in Edit Mode reads its edit mesh) and runs #geometry::uv_inspect over all of them at
 * once, so islands of different objects sharing a texture are checked against each other.
 */

#include <cstdint>
#include <string>

#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "GEO_uv_inspect.hh"

namespace blender {
struct Depsgraph;
struct Image;
struct Object;
struct Scene;
struct SpaceImage;
}  // namespace blender

namespace blender::ed::uv_inspect {

struct Settings {
  /** Islands closer than this (UV units) are flagged; 0 turns the test off. */
  float gap = 0.0f;
  /** Allowed UDIM tiles; empty means 1001. */
  Vector<int> tiles;
  /** UV map to read; empty: each mesh's active one. */
  std::string uv_map;
  /** Hidden faces are inspected too (they are still in the texture). Scripts' default. */
  bool include_hidden = false;
  /** Only the faces the UV editor shows (#uvedit_face_visible_test_ex: not hidden, and selected in the mesh unless
   * UV Sync Selection is on), as the editor's overlay and Select Inspected see them. */
  bool editor_visibility = false;
  bool uv_sync_select = false;

  bool operator==(const Settings &other) const = default;
};

struct Result {
  geometry::UVInspectCounts counts;
  /** One entry per inspected object, in order: a #geometry::UVInspectFlag mask per face (empty when the object had
   * no such UV map). For an edit mesh, faces are in BMesh order. */
  Vector<Array<uint8_t>> face_flags;
  /** Objects without the UV map, never inspected. */
  int objects_without_uvs = 0;
  /** Triangles of flagged faces for drawing: three UVs each, and their face's flags. */
  Vector<float2> draw_tris;
  Vector<uint8_t> draw_flags;
  /** Distinct for every analysis made in this session (drawing rebuilds its batch when it changes). */
  uint64_t generation = 0;
  /** Stopped before the end (the editor closed or a newer layout replaced it): never shown. */
  bool cancelled = false;
  /** Time reading the meshes (main thread) and analysing (any thread). */
  double read_ms = 0.0;
  double analyse_ms = 0.0;
};

/**
 * Settings an editor's overlay uses: its padding from texture size and mip levels (whether or not Too Close is
 * shown: the toggles only choose what is drawn), its image's UDIM tiles, the faces the editor shows.
 */
Settings settings_from_space(const SpaceImage &sima, const Scene &scene);
/** The allowed tiles of an image: its UDIM tiles, or 1001. */
Vector<int> tiles_from_image(const Image *image);

/** Inspect now, on the calling (main) thread. `objects` are original objects; non-meshes are skipped. */
Result inspect_objects(Span<Object *> objects, const Settings &settings, bool want_draw_tris = false);

/**
 * The overlay's result for an editor showing `objects` (evaluated objects of its edit meshes). Kept per editor;
 * the meshes are read again only when their geometry was evaluated since, and analysed again only if what was
 * read differs (UVs, faces, hidden state), on a worker thread unless `wait` (offscreen and selection drawing).
 * Returns the newest finished result (null if none yet). `r_pending` says another one is being made, so the
 * caller asks for a redraw; `r_current` says the result matches the meshes as they are now.
 */
const Result *for_space(const SpaceImage &sima,
                        const Scene &scene,
                        const Depsgraph &depsgraph,
                        Span<Object *> objects,
                        bool wait,
                        bool &r_pending,
                        bool &r_current);

/**
 * The counts the editor's overlay last finished, null if it has none; `r_current`: they match the layout the editor
 * last asked for (no newer one deferred or being made). Read only; main thread only (null elsewhere).
 */
const geometry::UVInspectCounts *counts_for_space(const SpaceImage &sima, bool *r_current);

/** Forget an editor (it is being freed): its worker is cancelled and joined, its wake-up timer removed. */
void free_space(const SpaceImage &sima);

}  // namespace blender::ed::uv_inspect
