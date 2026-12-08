/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup eduv
 *
 * UV inspection: reading meshes and running the analysis (ED_uv_inspect.hh, doc/angelo/uv_inspect.rst).
 */

#include <atomic>
#include <chrono>

#include "BLI_listbase_iterator.hh"
#include "BLI_math_vector.hh"
#include "BLI_task.hh"

#include "DNA_image_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_space_types.h"

#include "BKE_attribute.hh"
#include "BKE_customdata.hh"
#include "BKE_editmesh.hh"
#include "BKE_mesh.hh"

#include "bmesh.hh"

#include "ED_uv_inspect.hh"

#include "uvedit_inspect_intern.hh"

namespace blender::ed::uv_inspect {

Vector<int> tiles_from_image(const Image *image)
{
  Vector<int> tiles;
  if (image && image->source == IMA_SRC_TILED) {
    for (const ImageTile &tile : image->tiles) {
      tiles.append(tile.tile_number);
    }
  }
  if (tiles.is_empty()) {
    tiles.append(1001);
  }
  return tiles;
}

Settings settings_from_space(const SpaceImage &sima, const Scene &scene)
{
  Settings settings;
  settings.gap = geometry::uv_inspect_gap(sima.uv_inspect.texture_size, sima.uv_inspect.mips);
  settings.tiles = tiles_from_image(sima.image);
  settings.editor_visibility = true;
  settings.uv_sync_select = (scene.toolsettings->uv_flag & UV_FLAG_SELECT_SYNC) != 0;
  return settings;
}

geometry::UVInspectMesh MeshSnapshot::view() const
{
  geometry::UVInspectMesh mesh;
  mesh.uvs = uvs;
  mesh.faces = OffsetIndices<int>(face_offsets);
  mesh.corner_verts = corner_verts;
  mesh.corner_edges = corner_edges;
  mesh.edges_num = edges_num;
  mesh.face_skip = face_skip;
  return mesh;
}

static bool read_bmesh(BMesh &bm, const StringRef uv_map, const Settings &settings, MeshSnapshot &r)
{
  const int cd_uv = CustomData_get_offset_named(&bm.ldata, CD_PROP_FLOAT2, uv_map);
  if (cd_uv == -1) {
    return false;
  }
  BM_mesh_elem_index_ensure(&bm, BM_VERT | BM_EDGE);
  BM_mesh_elem_table_ensure(&bm, BM_FACE);
  const int faces_num = bm.totface;
  r.face_offsets.reinitialize(faces_num + 1);
  for (const int f : IndexRange(faces_num)) {
    r.face_offsets[f] = bm.ftable[f]->len;
  }
  const OffsetIndices<int> faces = offset_indices::accumulate_counts_to_offsets(r.face_offsets);
  r.uvs.reinitialize(faces.total_size());
  r.corner_verts.reinitialize(faces.total_size());
  r.corner_edges.reinitialize(faces.total_size());
  r.face_skip.reinitialize(faces_num);
  r.edges_num = bm.totedge;
  threading::parallel_for(IndexRange(faces_num), 2048, [&](const IndexRange range) {
    for (const int f : range) {
      const BMFace *efa = bm.ftable[f];
      const bool hidden = BM_elem_flag_test(efa, BM_ELEM_HIDDEN);
      const bool unselected = !BM_elem_flag_test(efa, BM_ELEM_SELECT);
      r.face_skip[f] = settings.editor_visibility ?
                           (hidden || (!settings.uv_sync_select && unselected)) :
                           (hidden && !settings.include_hidden);
      const BMLoop *l_first = BM_FACE_FIRST_LOOP(efa);
      const BMLoop *l = l_first;
      int c = faces[f].first();
      do {
        r.uvs[c] = float2(BM_ELEM_CD_GET_FLOAT_P(l, cd_uv));
        r.corner_verts[c] = BM_elem_index_get(l->v);
        r.corner_edges[c] = BM_elem_index_get(l->e);
        c++;
      } while ((l = l->next) != l_first);
    }
  });
  return true;
}

static bool read_mesh(const Mesh &mesh, const StringRef uv_map, const bool include_hidden, MeshSnapshot &r)
{
  const bke::AttributeAccessor attributes = mesh.attributes();
  if (!bke::mesh::is_uv_map(attributes.lookup_meta_data(uv_map))) {
    return false;
  }
  const VArraySpan<float2> uvs = *attributes.lookup<float2>(uv_map, bke::AttrDomain::Corner);
  r.uvs = Array<float2>(Span<float2>(uvs));
  r.face_offsets = Array<int>(mesh.face_offsets());
  r.corner_verts = Array<int>(mesh.corner_verts());
  r.corner_edges = Array<int>(mesh.corner_edges());
  r.edges_num = mesh.edges_num;
  if (include_hidden) {
    r.face_skip = Array<bool>(mesh.faces_num, false);
  }
  else {
    const VArraySpan<bool> hide_poly = *attributes.lookup_or_default<bool>(
        ".hide_poly", bke::AttrDomain::Face, false);
    r.face_skip = Array<bool>(Span<bool>(hide_poly));
  }
  return true;
}

StringRef object_uv_map(const Object &ob, const Settings &settings)
{
  if (ob.type != OB_MESH) {
    return "";
  }
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  return settings.uv_map.empty() ? StringRef(mesh.active_or_default_uv_map_name()) : StringRef(settings.uv_map);
}

bool read_object(Object &ob, const Settings &settings, MeshSnapshot &r)
{
  if (ob.type != OB_MESH) {
    return false;
  }
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  const StringRef uv_map = object_uv_map(ob, settings);
  if (uv_map.is_empty()) {
    return false;
  }
  if (BMEditMesh *em = BKE_editmesh_from_object(&ob)) {
    return read_bmesh(*em->bm, uv_map, settings, r);
  }
  return read_mesh(mesh, uv_map, settings.include_hidden, r);
}

uint64_t snapshot_hash(const Span<MeshSnapshot> meshes)
{
  /* Words through a multiply-xorshift mix: only needs to tell a changed layout from an unchanged one. */
  uint64_t h = 0x9E3779B97F4A7C15ull;
  auto mix = [&](const uint64_t v) {
    h ^= v + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2);
    h *= 0xBF58476D1CE4E5B9ull;
    h ^= h >> 31;
  };
  auto mix_bytes = [&](const void *data, const size_t size) {
    const uint8_t *bytes = static_cast<const uint8_t *>(data);
    size_t i = 0;
    for (; i + 8 <= size; i += 8) {
      uint64_t v;
      memcpy(&v, bytes + i, 8);
      mix(v);
    }
    uint64_t tail = 0;
    memcpy(&tail, bytes + i, size - i);
    mix(tail ^ (uint64_t(size) << 56));
  };
  for (const MeshSnapshot &mesh : meshes) {
    mix(uint64_t(mesh.edges_num));
    mix_bytes(mesh.uvs.data(), mesh.uvs.as_span().size_in_bytes());
    mix_bytes(mesh.face_offsets.data(), mesh.face_offsets.as_span().size_in_bytes());
    mix_bytes(mesh.corner_verts.data(), mesh.corner_verts.as_span().size_in_bytes());
    mix_bytes(mesh.corner_edges.data(), mesh.corner_edges.as_span().size_in_bytes());
    mix_bytes(mesh.face_skip.data(), mesh.face_skip.as_span().size_in_bytes());
  }
  return h;
}

std::unique_ptr<Result> analyse(const Span<MeshSnapshot> meshes,
                                const Span<bool> readable,
                                const Settings &settings,
                                const bool want_draw_tris,
                                const std::atomic<bool> *cancel)
{
  const auto start = std::chrono::steady_clock::now();
  static std::atomic<uint64_t> generation = 0;
  auto result = std::make_unique<Result>();
  result->generation = ++generation;
  Vector<geometry::UVInspectMesh> views;
  Vector<int> view_object;
  for (const int i : meshes.index_range()) {
    if (readable[i]) {
      views.append(meshes[i].view());
      view_object.append(i);
    }
    else {
      result->objects_without_uvs++;
    }
  }
  geometry::UVInspectParams params;
  params.gap = settings.gap;
  params.tiles = settings.tiles;
  params.want_triangles = want_draw_tris;
  params.cancel = cancel;
  geometry::UVInspectResult analysis = geometry::uv_inspect(views, params);
  result->cancelled = analysis.cancelled;
  if (analysis.cancelled) {
    return result; /* Partial: no flags or counts to read. */
  }
  result->counts = analysis.counts;
  result->face_flags.resize(meshes.size());
  for (const int v : views.index_range()) {
    result->face_flags[view_object[v]] = std::move(analysis.face_flags[v]);
  }
  /* Drawn as the analysis split them, so what is filled is what was judged. Reserved once (growing a buffer of
   * millions of triangles moved it again and again) and polled, so closing the editor does not wait for it. */
  result->draw_tris.reserve(3 * analysis.triangles.size());
  result->draw_flags.reserve(analysis.triangles.size());
  for (const int64_t t : analysis.triangles.index_range()) {
    if ((t & 4095) == 0 && cancel != nullptr && cancel->load(std::memory_order_relaxed)) {
      result->cancelled = true;
      return result;
    }
    const geometry::UVInspectTriangle &tri = analysis.triangles[t];
    result->draw_tris.extend({tri.co[0], tri.co[1], tri.co[2]});
    result->draw_flags.append(result->face_flags[view_object[tri.mesh]][tri.face]);
  }
  result->analyse_ms =
      std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  return result;
}

Result inspect_objects(const Span<Object *> objects, const Settings &settings, const bool want_draw_tris)
{
  const auto start = std::chrono::steady_clock::now();
  Array<MeshSnapshot> meshes(objects.size());
  Array<bool> readable(objects.size(), false);
  for (const int i : objects.index_range()) {
    readable[i] = read_object(*objects[i], settings, meshes[i]);
  }
  const double read_ms =
      std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  std::unique_ptr<Result> result = analyse(meshes, readable, settings, want_draw_tris, nullptr);
  /* Non-meshes are skipped, not meshes without the UV map (their flags stay empty, so indices still match). */
  for (const Object *ob : objects) {
    if (ob->type != OB_MESH) {
      result->objects_without_uvs--;
    }
  }
  result->read_ms = read_ms;
  return std::move(*result);
}

}  // namespace blender::ed::uv_inspect
