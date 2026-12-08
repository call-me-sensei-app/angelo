/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_scatter_paint`: Scatter's foliage paint brush on a scatter system's own mesh (doc/angelo/scatter.rst,
 * "Paint"). The system's painted instances are the mesh's points (no edges or faces), each with
 * `angelo_layer`, `angelo_asset`, `angelo_rotation` (a rotation), `angelo_scale` and `id`; the
 * Scatter group instances them with the procedural layers. A stroke keeps a spacing grid of the points between its
 * dabs (#geometry::scatter_paint::SpacingGrid, keyed by the mesh), rebuilt whenever the mesh no longer has the points
 * the grid holds, so every dab is a handful of lookups whatever the total:
 *
 * - `begin(mesh, layer_radii)`, `end(mesh)`: a stroke's grid made and dropped;
 * - `paint(mesh, samples, layer, strength, weights, scale_min, scale_max, align, yaw, tilt, seed)`: `samples` is a
 *   flat sequence of 7 floats per surface sample under the brush (position, normal, in the system's space, and the
 *   brush's falloff there); returns how many points were placed;
 * - `cast(depsgraph, origins, directions, excluded, view=None, depths=None)`: each ray's first hit on what the
 *   scene (or a hand stroke's 3D View) shows, scatter systems and winds excluded (bpy_angelo_scatter_paint_cast.cc);
 * - `erase(mesh, center, radius, hardness, strength, layer, seed, clip_planes=None, screen_circle=None)` and
 *   `smooth(mesh, center, radius, hardness, strength, relax, layer, seed, clip_planes=None, screen_circle=None)`:
 *   return how many points went.
 *
 * Main thread only (it writes ID data). Every argument is converted before the mesh is touched.
 */

#include <Python.h>

#include <algorithm>
#include <optional>

#include "MEM_guardedalloc.h"
#include "BLI_array.hh"
#include "BLI_map.hh"
#include "BLI_math_quaternion.hh"
#include "BLI_rand.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "DNA_key_types.h"
#include "DNA_mesh_types.h"
#include "DNA_meshdata_types.h"

#include "BLI_math_vector.hh"

#include "BKE_attribute.hh"
#include "BKE_attribute_storage.hh"
#include "BKE_customdata.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_runtime.hh"

#include "DEG_depsgraph.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "GEO_scatter_paint.hh"

#include "bpy_angelo_scatter_paint.hh"
#include "bpy_rna.hh"

namespace blender {

namespace paint = geometry::scatter_paint;

/* As scatter_nodes.PAINT_ATTRIBUTES names them; `id` keeps each point's random choices (viewport share) its own
 * while other points come and go. */
static constexpr const char *LAYER = "angelo_layer";
static constexpr const char *ASSET = "angelo_asset";
static constexpr const char *ROTATION = "angelo_rotation";
static constexpr const char *SCALE = "angelo_scale";
static constexpr const char *ID = "id";

struct StrokeState {
  Vector<float> radii;
  std::optional<paint::SpacingGrid> grid;
  int points = -1; /* The mesh's point count the grid holds; -1: none built. */
};

/** Strokes by the mesh's session UID (main thread only, as every function here). */
static Map<uint32_t, StrokeState> &strokes()
{
  static Map<uint32_t, StrokeState> map;
  return map;
}

static Mesh *mesh_arg(PyObject *value)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(value, RNA_Mesh);
  if (ptr == nullptr) {
    return nullptr;
  }
  Mesh *mesh = static_cast<Mesh *>(ptr->data);
  if (mesh->runtime->edit_mesh) {
    PyErr_SetString(PyExc_RuntimeError, "the scatter system's mesh is in Edit Mode");
    return nullptr;
  }
  if (mesh->edges_num != 0 || mesh->faces_num != 0) {
    PyErr_SetString(PyExc_ValueError, "a scatter system's painted mesh has points only");
    return nullptr;
  }
  return mesh;
}

bool scatter_paint_main_thread()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "scatter paint runs on the main thread only");
    return false;
  }
  return true;
}

/** The stroke's grid, rebuilt from the mesh's points whenever their count is not the one it holds. */
static paint::SpacingGrid *stroke_grid(Mesh &mesh)
{
  StrokeState *state = strokes().lookup_ptr(mesh.id.session_uid);
  if (state == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "no stroke begun on this mesh");
    return nullptr;
  }
  if (!state->grid || state->points != mesh.verts_num) {
    state->grid.emplace(state->radii);
    const bke::AttributeAccessor attributes = mesh.attributes();
    const VArraySpan<float3> positions = *attributes.lookup<float3>("position", bke::AttrDomain::Point);
    const VArray<int> layers = *attributes.lookup_or_default<int>(LAYER, bke::AttrDomain::Point, 0);
    for (const int i : IndexRange(mesh.verts_num)) {
      state->grid->insert(i, positions[i], layers[i]);
    }
    state->points = mesh.verts_num;
  }
  return &*state->grid;
}

static void mesh_changed(Mesh &mesh)
{
  BKE_mesh_runtime_clear_cache(&mesh);
  mesh.tag_positions_changed();
  DEG_id_tag_update(&mesh.id, ID_RECALC_GEOMETRY);
}

/** Each shape key's block of point positions (Edit Mode reads one per point), when it holds one per point. */
static Vector<float3 *> key_block_positions(Mesh &mesh)
{
  Vector<float3 *> blocks;
  if (mesh.key == nullptr) {
    return blocks;
  }
  for (KeyBlock &block : mesh.key->block) {
    if (block.data != nullptr && block.totelem == mesh.verts_num) {
      blocks.append(static_cast<float3 *>(block.data));
    }
  }
  return blocks;
}

static void resize_points(Mesh &mesh, const int new_size)
{
  /* Review r1 MUST 2: the shape keys keep one position per point (a new point's is filled by its caller), and
   * Edit Mode's selection history, which names points by index, is dropped when points go. */
  if (mesh.key != nullptr) {
    for (KeyBlock &block : mesh.key->block) {
      float3 *data = static_cast<float3 *>(
          MEM_new_array_zeroed(size_t(new_size), sizeof(float3), __func__));
      if (block.data != nullptr) {
        std::copy_n(static_cast<const float3 *>(block.data), std::min(block.totelem, new_size), data);
        MEM_delete_void(block.data);
      }
      block.data = data;
      block.totelem = new_size;
    }
  }
  if (new_size < mesh.verts_num) {
    MEM_SAFE_DELETE(mesh.mselect);
    mesh.totselect = 0;
  }
  mesh.attribute_storage.wrap().resize(bke::AttrDomain::Point, new_size);
  CustomData_realloc(&mesh.vert_data, mesh.verts_num, new_size, CD_SET_DEFAULT);
  mesh.verts_num = new_size;
  BKE_mesh_runtime_clear_cache(&mesh);
}

/**
 * Remove the points `ids` (sorted, unique): each hole below the new size takes a kept point from the end, so only
 * removed and moved points are touched; the grid follows (a moved point's id is its new index).
 */
static void remove_points(Mesh &mesh, paint::SpacingGrid &grid, const Span<int> ids)
{
  if (ids.is_empty()) {
    return;
  }
  const int old_size = mesh.verts_num;
  const int new_size = old_size - int(ids.size());
  const Set<int> removed(ids);
  bke::MutableAttributeAccessor attributes = mesh.attributes_for_write();
  const Array<float3> positions(VArraySpan<float3>(*attributes.lookup<float3>("position")));
  const VArraySpan<int> layers(*attributes.lookup_or_default<int>(LAYER, bke::AttrDomain::Point, 0));
  for (const int id : ids) {
    grid.erase(id, positions[id]);
  }
  Vector<std::pair<int, int>> moves; /* (from, to) */
  int from = old_size - 1;
  for (const int hole : ids) {
    if (hole >= new_size) {
      break;
    }
    while (removed.contains(from)) {
      from--;
    }
    moves.append({from, hole});
    from--;
  }
  for (const auto &[source, target] : moves) {
    grid.erase(source, positions[source]);
    grid.insert(target, positions[source], layers[source]);
  }
  Vector<StringRef> names;
  attributes.foreach_attribute([&](const bke::AttributeIter &iter) {
    if (iter.domain == bke::AttrDomain::Point) {
      names.append(iter.name);
    }
  });
  for (const StringRef name : names) {
    bke::GSpanAttributeWriter writer = attributes.lookup_for_write_span(name);
    if (!writer) {
      continue;
    }
    const CPPType &type = writer.span.type();
    for (const auto &[source, target] : moves) {
      type.copy_assign(writer.span[source], writer.span[target]);
    }
    writer.finish();
  }
  for (float3 *block : key_block_positions(mesh)) {
    for (const auto &[source, target] : moves) {
      block[target] = block[source];
    }
  }
  resize_points(mesh, new_size);
}

/* Review r1 SHOULD 7: an attribute a stroke writes has its domain and type, checked before the
 * resize (an integer writer over a float `id` is empty; indexing it wrote past nothing). */
static bool point_attributes_writable(const Mesh &mesh)
{
  const bke::AttributeAccessor attributes = mesh.attributes();
  const std::pair<const char *, bke::AttrType> wanted[] = {{LAYER, bke::AttrType::Int32},
                                                           {ASSET, bke::AttrType::Int32},
                                                           {ID, bke::AttrType::Int32},
                                                           {SCALE, bke::AttrType::Float},
                                                           {ROTATION, bke::AttrType::Quaternion}};
  for (const auto &[name, type] : wanted) {
    const std::optional<bke::AttributeMetaData> meta = attributes.lookup_meta_data(name);
    if (meta && (meta->domain != bke::AttrDomain::Point || meta->data_type != type)) {
      PyErr_Format(PyExc_ValueError,
                   "the painted mesh's attribute '%s' has another domain or type than paint writes",
                   name);
      return false;
    }
  }
  return true;
}

bool scatter_paint_float_sequence(PyObject *value, const char *what, Vector<float> &r_values)
{
  PyObject *fast = PySequence_Fast(value, what);
  if (fast == nullptr) {
    return false;
  }
  const Py_ssize_t size = PySequence_Fast_GET_SIZE(fast);
  PyObject **items = PySequence_Fast_ITEMS(fast);
  r_values.resize(size);
  for (Py_ssize_t i = 0; i < size; i++) {
    r_values[i] = float(PyFloat_AsDouble(items[i]));
    if (r_values[i] == -1.0f && PyErr_Occurred()) {
      Py_DECREF(fast);
      return false;
    }
  }
  Py_DECREF(fast);
  return true;
}

static PyObject *py_begin(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_mesh, *py_radii;
  if (!scatter_paint_main_thread() || !PyArg_ParseTuple(args, "OO:begin", &py_mesh, &py_radii)) {
    return nullptr;
  }
  Vector<float> radii;
  if (!scatter_paint_float_sequence(py_radii, "layer_radii must be a sequence of numbers", radii)) {
    return nullptr;
  }
  Mesh *mesh = mesh_arg(py_mesh);
  if (mesh == nullptr) {
    return nullptr;
  }
  StrokeState state;
  state.radii = std::move(radii);
  strokes().add_overwrite(mesh->id.session_uid, std::move(state));
  if (stroke_grid(*mesh) == nullptr) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyObject *py_end(PyObject * /*self*/, PyObject *py_mesh)
{
  if (!scatter_paint_main_thread()) {
    return nullptr;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(py_mesh, RNA_Mesh);
  if (ptr == nullptr) {
    return nullptr;
  }
  strokes().remove(static_cast<Mesh *>(ptr->data)->id.session_uid);
  Py_RETURN_NONE;
}

static PyObject *py_paint(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  static const char *keywords[] = {"mesh", "samples", "layer", "strength", "weights", "scale_min", "scale_max",
                                   "align", "yaw", "tilt", "seed", nullptr};
  PyObject *py_mesh, *py_samples, *py_weights;
  int layer;
  float strength;
  paint::InstanceSettings settings;
  unsigned int seed;
  if (!scatter_paint_main_thread() ||
      !PyArg_ParseTupleAndKeywords(args, kwargs, "OOifOfffffI:paint", const_cast<char **>(keywords), &py_mesh,
                                   &py_samples, &layer, &strength, &py_weights, &settings.scale_min,
                                   &settings.scale_max, &settings.align, &settings.yaw, &settings.tilt, &seed))
  {
    return nullptr;
  }
  Vector<float> flat, weights;
  if (!scatter_paint_float_sequence(py_samples, "samples must be a flat sequence of numbers", flat) ||
      !scatter_paint_float_sequence(py_weights, "weights must be a sequence of numbers", weights))
  {
    return nullptr;
  }
  if (flat.size() % 7 != 0) {
    PyErr_SetString(PyExc_ValueError, "samples holds 7 numbers per sample (position, normal, weight)");
    return nullptr;
  }
  if (weights.is_empty()) {
    PyErr_SetString(PyExc_ValueError, "a layer paints at least one asset");
    return nullptr;
  }
  Vector<paint::Candidate> samples;
  for (int64_t i = 0; i < flat.size(); i += 7) {
    samples.append({float3(flat[i], flat[i + 1], flat[i + 2]), float3(flat[i + 3], flat[i + 4], flat[i + 5]),
                    flat[i + 6]});
  }
  Mesh *mesh = mesh_arg(py_mesh);
  paint::SpacingGrid *grid = mesh ? stroke_grid(*mesh) : nullptr;
  if (grid == nullptr) {
    return nullptr;
  }
  if (!point_attributes_writable(*mesh)) {
    return nullptr;
  }
  const int old_size = mesh->verts_num;
  const Vector<int> placed = paint::place(*grid, samples, layer, strength, old_size, seed);
  if (!placed.is_empty()) {
    Array<int> asset(placed.size());
    Array<math::Quaternion> rotation(placed.size());
    Array<float> scale(placed.size());
    paint::instance_values(samples, placed, weights, settings, seed ^ 0x9E3779B9u, asset, rotation, scale);
    resize_points(*mesh, old_size + int(placed.size()));
    bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
    bke::fill_attribute_range_default(
        attributes, bke::AttrDomain::Point, {}, IndexRange::from_begin_size(old_size, placed.size()));
    bke::SpanAttributeWriter<float3> positions = attributes.lookup_or_add_for_write_span<float3>(
        "position", bke::AttrDomain::Point);
    bke::SpanAttributeWriter<int> layers = attributes.lookup_or_add_for_write_span<int>(LAYER,
                                                                                        bke::AttrDomain::Point);
    bke::SpanAttributeWriter<int> assets = attributes.lookup_or_add_for_write_span<int>(ASSET,
                                                                                        bke::AttrDomain::Point);
    bke::SpanAttributeWriter<math::Quaternion> rotations =
        attributes.lookup_or_add_for_write_span<math::Quaternion>(ROTATION, bke::AttrDomain::Point);
    bke::SpanAttributeWriter<int> ids = attributes.lookup_or_add_for_write_span<int>(ID, bke::AttrDomain::Point);
    RandomNumberGenerator id_rng(seed ^ 0x85EBCA6Bu);
    bke::SpanAttributeWriter<float> scales = attributes.lookup_or_add_for_write_span<float>(SCALE,
                                                                                           bke::AttrDomain::Point);
    for (const int64_t i : placed.index_range()) {
      const int index = old_size + int(i);
      positions.span[index] = samples[placed[i]].position;
      layers.span[index] = layer;
      assets.span[index] = asset[i];
      rotations.span[index] = rotation[i];
      scales.span[index] = scale[i];
      ids.span[index] = int(id_rng.get_uint32() & 0x7FFFFFFF);
    }
    for (float3 *block : key_block_positions(*mesh)) { /* A new point rests where it was placed. */
      std::copy_n(positions.span.data() + old_size, placed.size(), block + old_size);
    }
    positions.finish();
    layers.finish();
    assets.finish();
    rotations.finish();
    scales.finish();
    ids.finish();
    strokes().lookup(mesh->id.session_uid).points = mesh->verts_num;
    mesh_changed(*mesh);
  }
  return PyLong_FromLong(long(placed.size()));
}

static PyObject *remove_and_report(Mesh &mesh, paint::SpacingGrid &grid, Vector<int> ids)
{
  std::sort(ids.begin(), ids.end());
  remove_points(mesh, grid, ids);
  strokes().lookup(mesh.id.session_uid).points = mesh.verts_num;
  if (!ids.is_empty()) {
    mesh_changed(mesh);
  }
  return PyLong_FromLong(long(ids.size()));
}

static bool parse_removal_filter(PyObject *py_clip,
                                 PyObject *py_screen,
                                 Vector<float4> &r_planes,
                                 paint::RemovalFilter &r_filter)
{
  if (py_clip != Py_None) {
    Vector<float> flat;
    if (!scatter_paint_float_sequence(py_clip, "clip_planes must be a flat sequence of numbers", flat)) {
      return false;
    }
    if (flat.size() % 4 != 0) {
      PyErr_SetString(PyExc_ValueError, "clip_planes holds 4 numbers per plane (nx, ny, nz, w)");
      return false;
    }
    r_planes.reserve(flat.size() / 4);
    for (int64_t i = 0; i < flat.size(); i += 4) {
      r_planes.append(float4(flat[i], flat[i + 1], flat[i + 2], flat[i + 3]));
    }
    r_filter.clip_planes = r_planes;
  }
  if (py_screen != Py_None) {
    PyObject *fast = PySequence_Fast(py_screen, "screen_circle must be a sequence of 21 numbers");
    if (fast == nullptr) {
      return false;
    }
    if (PySequence_Fast_GET_SIZE(fast) != 21) {
      Py_DECREF(fast);
      PyErr_SetString(PyExc_ValueError, "screen_circle holds 21 numbers (matrix16, w, h, cx, cy, radius_px)");
      return false;
    }
    PyObject **items = PySequence_Fast_ITEMS(fast);
    double vals[21];
    for (int i = 0; i < 21; i++) {
      vals[i] = PyFloat_AsDouble(items[i]);
      if (vals[i] == -1.0 && PyErr_Occurred()) {
        Py_DECREF(fast);
        return false;
      }
    }
    Py_DECREF(fast);
    r_filter.has_screen_circle = true;
    std::copy_n(vals, 16, r_filter.local_to_clip);
    r_filter.region_size = float2(float(vals[16]), float(vals[17]));
    r_filter.cursor_px = float2(float(vals[18]), float(vals[19]));
    r_filter.radius_px = float(vals[20]);
  }
  return true;
}

static PyObject *py_erase(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  static const char *keywords[] = {
      "mesh", "center", "radius", "hardness", "strength", "layer", "seed", "clip_planes", "screen_circle", nullptr};
  PyObject *py_mesh, *py_clip = Py_None, *py_screen = Py_None;
  float3 center;
  float radius, hardness, strength;
  int layer;
  unsigned int seed;
  if (!scatter_paint_main_thread() ||
      !PyArg_ParseTupleAndKeywords(args, kwargs, "O(fff)fffiI|OO:erase", const_cast<char **>(keywords), &py_mesh,
                                   &center.x, &center.y, &center.z, &radius, &hardness, &strength, &layer, &seed,
                                   &py_clip, &py_screen))
  {
    return nullptr;
  }
  Vector<float4> planes;
  paint::RemovalFilter filter;
  if (!parse_removal_filter(py_clip, py_screen, planes, filter)) {
    return nullptr;
  }
  Mesh *mesh = mesh_arg(py_mesh);
  paint::SpacingGrid *grid = mesh ? stroke_grid(*mesh) : nullptr;
  if (grid == nullptr) {
    return nullptr;
  }
  return remove_and_report(
      *mesh, *grid, paint::erase(*grid, center, radius, hardness, strength, layer, seed, filter));
}

static PyObject *py_smooth(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  static const char *keywords[] = {"mesh", "center", "radius", "hardness", "strength", "relax", "layer", "seed",
                                   "clip_planes", "screen_circle", nullptr};
  PyObject *py_mesh, *py_clip = Py_None, *py_screen = Py_None;
  float3 center;
  float radius, hardness, strength, relax;
  int layer;
  unsigned int seed;
  if (!scatter_paint_main_thread() ||
      !PyArg_ParseTupleAndKeywords(args, kwargs, "O(fff)ffffiI|OO:smooth", const_cast<char **>(keywords), &py_mesh,
                                   &center.x, &center.y, &center.z, &radius, &hardness, &strength, &relax, &layer,
                                   &seed, &py_clip, &py_screen))
  {
    return nullptr;
  }
  Vector<float4> planes;
  paint::RemovalFilter filter;
  if (!parse_removal_filter(py_clip, py_screen, planes, filter)) {
    return nullptr;
  }
  Mesh *mesh = mesh_arg(py_mesh);
  paint::SpacingGrid *grid = mesh ? stroke_grid(*mesh) : nullptr;
  if (grid == nullptr) {
    return nullptr;
  }
  return remove_and_report(
      *mesh, *grid, paint::thin(*grid, center, radius, hardness, strength, relax, layer, seed, filter));
}

static PyMethodDef methods[] = {
    {"begin", py_begin, METH_VARARGS, "begin(mesh, layer_radii): a stroke's spacing grid"},
    {"cast",
     scatter_paint_cast,
     METH_VARARGS,
     "cast(depsgraph, origins, directions, excluded, view=None, depths=None) -> (positions, normals, found)"},
    {"end", py_end, METH_O, "end(mesh): the stroke's grid dropped"},
    {"paint",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void *>(py_paint)),
     METH_VARARGS | METH_KEYWORDS,
     "paint(mesh, samples, layer, strength, weights, scale_min, scale_max, align, yaw, tilt, seed) -> placed"},
    {"erase",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void *>(py_erase)),
     METH_VARARGS | METH_KEYWORDS,
     "erase(mesh, center, radius, hardness, strength, layer, seed, clip_planes=None, screen_circle=None) -> removed"},
    {"smooth",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void *>(py_smooth)),
     METH_VARARGS | METH_KEYWORDS,
     "smooth(mesh, center, radius, hardness, strength, relax, layer, seed, clip_planes=None, screen_circle=None) -> removed"},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_angelo_scatter_paint", nullptr, -1, methods};

PyObject *BPY_angelo_scatter_paint_module()
{
  return PyModule_Create(&module);
}

}  // namespace blender
