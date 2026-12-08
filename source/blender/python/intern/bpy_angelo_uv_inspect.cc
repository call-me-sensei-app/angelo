/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_uv_inspect.inspect(objects, ...)`: run the UV inspection (#ed::uv_inspect::inspect_objects) over
 * mesh objects and return its counts, so a script or the agent can check a layout without the UV editor. Main
 * thread only (it reads edit meshes); every argument is converted before any object pointer is taken, and names
 * are copied before any Python object is built, so no Python code runs while raw pointers are held.
 *
 * `unwrap_settings(scene)` / `set_unwrap_settings(scene, dict)`: the ToolSettings values Blender's unwrap, Smart
 * UV Project and Pack Islands remember (method, margin, iterations, weights and flags) with no RNA of their own, so
 * code that runs those operators on a private mesh can put the person's values back. Both run on the main thread;
 * the setter honours Blender's write restriction (a draw or poll may not write) and converts every value first.
 */

#include <Python.h>

#include <climits>
#include <cstdint>
#include <string>

#include "BLI_string.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "BKE_editmesh.hh"
#include "BKE_global.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_undo_system.hh"

#include "DNA_ID.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_view3d_types.h"

#include "DEG_depsgraph_query.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "ED_object.hh"
#include "ED_uv_inspect.hh"

#include "WM_api.hh"
#include "WM_message.hh"
#include "WM_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_uv_inspect.hh"
#include "bpy_rna.hh"

namespace blender {

/** A new reference stolen into `dict[key]`; false (with the error set) if either is missing or insertion fails. */
static bool dict_steal(PyObject *dict, const char *key, PyObject *value)
{
  if (value == nullptr) {
    return false;
  }
  const int failed = PyDict_SetItemString(dict, key, value);
  Py_DECREF(value);
  return failed == 0;
}

static PyObject *category_dict(const int faces, const int islands)
{
  PyObject *dict = PyDict_New();
  if (dict == nullptr) {
    return nullptr;
  }
  if (!dict_steal(dict, "faces", PyLong_FromLong(faces)) ||
      !dict_steal(dict, "islands", PyLong_FromLong(islands)))
  {
    Py_DECREF(dict);
    return nullptr;
  }
  return dict;
}

static PyObject *face_list(const Span<uint8_t> flags, const uint8_t bit, const int limit)
{
  PyObject *list = PyList_New(0);
  if (list == nullptr) {
    return nullptr;
  }
  for (const int f : flags.index_range()) {
    if (PyList_GET_SIZE(list) >= limit) {
      break;
    }
    if (!(flags[f] & bit)) {
      continue;
    }
    PyObject *item = PyLong_FromLong(f);
    if (item == nullptr || PyList_Append(list, item) != 0) {
      Py_XDECREF(item);
      Py_DECREF(list);
      return nullptr;
    }
    Py_DECREF(item);
  }
  return list;
}

/** The object behind a live, original (not evaluated) `bpy.types.Object`, or null with the error set. */
static Object *live_object(PyObject *value)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(value, RNA_Object);
  if (ptr == nullptr) {
    return nullptr;
  }
  if (ptr->data == nullptr || ptr->owner_id == nullptr) {
    PyErr_SetString(PyExc_TypeError, "Expected a live object");
    return nullptr;
  }
  if (DEG_is_evaluated(ptr->owner_id)) {
    PyErr_SetString(PyExc_ValueError, "Evaluated objects are not supported: pass the original object");
    return nullptr;
  }
  return static_cast<Object *>(ptr->data);
}

static PyObject *build_result(const ed::uv_inspect::Result &result,
                              const Span<std::string> names,
                              const int mips,
                              const int face_limit)
{
  const geometry::UVInspectCounts &c = result.counts;
  PyObject *dict = PyDict_New();
  if (dict == nullptr) {
    return nullptr;
  }
  bool ok = dict_steal(dict, "faces", PyLong_FromLong(c.faces)) &&
            dict_steal(dict, "islands", PyLong_FromLong(c.islands)) &&
            dict_steal(dict, "stacked_islands", PyLong_FromLong(c.stacked_islands)) &&
            dict_steal(dict, "objects_without_uv_map", PyLong_FromLong(result.objects_without_uvs)) &&
            dict_steal(dict, "gap_px", PyLong_FromLong(mips < 0 ? 0 : (1L << (mips + 1)))) &&
            dict_steal(dict, "overlap", category_dict(c.overlap_faces, c.overlap_islands)) &&
            dict_steal(dict, "padding", category_dict(c.padding_faces, c.padding_islands)) &&
            dict_steal(dict, "flipped", category_dict(c.flipped_faces, c.flipped_islands)) &&
            dict_steal(dict, "out_of_bounds", category_dict(c.bounds_faces, c.bounds_islands)) &&
            dict_steal(dict, "milliseconds", PyFloat_FromDouble(result.read_ms + result.analyse_ms));
  if (ok && face_limit > 0) {
    /* Face indices per object and problem, at most `face_limit` each (Edit Mode: BMesh order). */
    PyObject *per_object = PyList_New(0);
    ok = per_object != nullptr;
    for (int i = 0; ok && i < names.size(); i++) {
      const Span<uint8_t> flags = result.face_flags[i];
      PyObject *entry = PyDict_New();
      ok = entry != nullptr && dict_steal(entry, "name", PyUnicode_FromString(names[i].c_str())) &&
           dict_steal(entry, "overlap", face_list(flags, geometry::UV_INSPECT_OVERLAP, face_limit)) &&
           dict_steal(entry, "padding", face_list(flags, geometry::UV_INSPECT_PADDING, face_limit)) &&
           dict_steal(entry, "flipped", face_list(flags, geometry::UV_INSPECT_FLIPPED, face_limit)) &&
           dict_steal(entry, "out_of_bounds", face_list(flags, geometry::UV_INSPECT_BOUNDS, face_limit)) &&
           PyList_Append(per_object, entry) == 0;
      Py_XDECREF(entry);
    }
    if (ok) {
      ok = dict_steal(dict, "objects", per_object); /* Steals it either way. */
    }
    else {
      Py_XDECREF(per_object);
    }
  }
  if (!ok) {
    Py_DECREF(dict);
    return nullptr;
  }
  return dict;
}

static PyObject *uv_inspect_inspect(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "inspect() runs on the main thread only");
    return nullptr;
  }
  static const char *kwlist[] = {
      "objects", "uv_map", "texture_size", "mips", "tiles", "include_hidden", "face_limit", nullptr};
  PyObject *py_objects;
  const char *uv_map = "";
  int texture_size = 1024, mips = 4, face_limit = 0;
  PyObject *py_tiles = Py_None;
  int include_hidden = 1;
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwargs,
                                   "O|$siiOpi:inspect",
                                   const_cast<char **>(kwlist),
                                   &py_objects,
                                   &uv_map,
                                   &texture_size,
                                   &mips,
                                   &py_tiles,
                                   &include_hidden,
                                   &face_limit))
  {
    return nullptr;
  }
  if (texture_size < 1 || mips < -1 || mips > 16) {
    PyErr_SetString(PyExc_ValueError, "texture_size must be positive and mips -1 (no padding check) to 16");
    return nullptr;
  }

  ed::uv_inspect::Settings settings;
  settings.gap = mips < 0 ? 0.0f : geometry::uv_inspect_gap(texture_size, mips);
  settings.uv_map = uv_map;
  settings.include_hidden = include_hidden != 0;
  /* Tiles first: converting them may run Python code, which no object pointer may outlive. */
  if (py_tiles != Py_None) {
    PyObject *tiles = PySequence_Fast(py_tiles, "tiles must be a sequence of UDIM tile numbers");
    if (tiles == nullptr) {
      return nullptr;
    }
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(tiles); i++) {
      const long tile = PyLong_AsLong(PySequence_Fast_GET_ITEM(tiles, i));
      if (tile == -1 && PyErr_Occurred()) {
        Py_DECREF(tiles);
        return nullptr;
      }
      if (tile < 1001 || tile > 2000) {
        Py_DECREF(tiles);
        PyErr_SetString(PyExc_ValueError, "UDIM tile numbers run from 1001 to 2000");
        return nullptr;
      }
      settings.tiles.append(int(tile));
    }
    Py_DECREF(tiles);
  }

  PyObject *sequence = PySequence_Fast(py_objects, "objects must be a sequence of objects");
  if (sequence == nullptr) {
    return nullptr;
  }
  Vector<Object *> objects;
  Vector<std::string> names;
  for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(sequence); i++) {
    Object *ob = live_object(PySequence_Fast_GET_ITEM(sequence, i));
    if (ob == nullptr) {
      Py_DECREF(sequence);
      return nullptr;
    }
    if (ob->type != OB_MESH) {
      continue; /* Skipped, as documented: never counted as a mesh without the UV map, never listed. */
    }
    objects.append(ob);
    names.append(ob->id.name + 2);
  }

  /* No Python runs from here until the result is built from plain values. `sequence` may be the only holder of
   * the objects' Python wrappers (an iterable materialized here): it is released only after the last pointer use,
   * so no wrapper's finalizer can remove an object while it is read. */
  const ed::uv_inspect::Result result = ed::uv_inspect::inspect_objects(objects, settings);
  objects.clear();
  Py_DECREF(sequence);
  return build_result(result, names, mips, face_limit);
}

static ToolSettings *scene_tool_settings(PyObject *value)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(value, RNA_Scene);
  Scene *scene = ptr != nullptr ? ptr->data_as<Scene>() : nullptr;
  if (scene != nullptr && scene->toolsettings == nullptr) {
    PyErr_SetString(PyExc_ValueError, "the scene has no tool settings");
    return nullptr;
  }
  return scene != nullptr ? scene->toolsettings : nullptr;
}

/* `unwrapper` and `uvcalc_flag` are `char` enums: signed on some platforms, unsigned on others. They go to Python
 * and back as the stored byte (0-255), so every flag bit (UVCALC_UNWRAP_USE_WEIGHTS is bit 7) round-trips. */
static long stored_byte(const char value)
{
  return long(uint8_t(value));
}

static PyObject *uv_unwrap_settings(PyObject * /*self*/, PyObject *value)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "unwrap_settings() runs on the main thread only");
    return nullptr;
  }
  const ToolSettings *ts = scene_tool_settings(value);
  if (ts == nullptr) {
    return nullptr;
  }
  /* Plain copies first: building the dict runs Python allocation, never while `ts` is read. */
  const long method = stored_byte(char(ts->unwrapper)), flag = stored_byte(char(ts->uvcalc_flag));
  const double margin = double(ts->uvcalc_margin), weight_factor = double(ts->uvcalc_weight_factor);
  const long iterations = long(ts->uvcalc_iterations);
  const std::string group = ts->uvcalc_weight_group;
  PyObject *result = PyDict_New();
  if (result == nullptr || !dict_steal(result, "method", PyLong_FromLong(method)) ||
      !dict_steal(result, "flag", PyLong_FromLong(flag)) ||
      !dict_steal(result, "margin", PyFloat_FromDouble(margin)) ||
      !dict_steal(result, "iterations", PyLong_FromLong(iterations)) ||
      !dict_steal(result, "weight_factor", PyFloat_FromDouble(weight_factor)) ||
      !dict_steal(result, "weight_group", PyUnicode_FromString(group.c_str())))
  {
    Py_XDECREF(result);
    return nullptr;
  }
  return result;
}

static PyObject *uv_set_unwrap_settings(PyObject * /*self*/, PyObject *args)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "set_unwrap_settings() runs on the main thread only");
    return nullptr;
  }
  PyObject *py_scene, *values;
  if (!PyArg_ParseTuple(args, "OO!:set_unwrap_settings", &py_scene, &PyDict_Type, &values)) {
    return nullptr;
  }
  /* Every value is converted to a plain C value before the scene's pointer is taken. A conversion can run Python
   * (`__index__`, `__float__`) that changes the dict, so each value is held by a strong reference until all are
   * converted, and the group name is copied out before those references go. */
  const char *keys[] = {"method", "flag", "margin", "iterations", "weight_factor", "weight_group"};
  PyObject *items[6] = {nullptr};
  auto release = [&]() {
    for (PyObject *item : items) {
      Py_XDECREF(item);
    }
  };
  for (int i = 0; i < 6; i++) {
    const int found = PyDict_GetItemStringRef(values, keys[i], &items[i]);
    if (found <= 0) {
      if (found == 0) {
        PyErr_Format(PyExc_KeyError, "unwrap settings need '%s'", keys[i]);
      }
      release();
      return nullptr;
    }
  }
  const long method = PyLong_AsLong(items[0]);
  const long flag = PyErr_Occurred() ? 0 : PyLong_AsLong(items[1]);
  const long iterations = PyErr_Occurred() ? 0 : PyLong_AsLong(items[3]);
  const double margin = PyErr_Occurred() ? 0.0 : PyFloat_AsDouble(items[2]);
  const double weight_factor = PyErr_Occurred() ? 0.0 : PyFloat_AsDouble(items[4]);
  std::string group;
  if (!PyErr_Occurred()) {
    if (!PyUnicode_Check(items[5])) {
      PyErr_SetString(PyExc_TypeError, "weight_group must be a str");
    }
    else if (const char *utf8 = PyUnicode_AsUTF8(items[5])) {
      group = utf8;
    }
  }
  release();
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (method < 0 || method > 255 || flag < 0 || flag > 255 || iterations < INT_MIN || iterations > INT_MAX) {
    PyErr_SetString(PyExc_ValueError, "method, flag and iterations are the stored values unwrap_settings returns");
    return nullptr;
  }
  if (!pyrna_write_check()) {
    PyErr_SetString(PyExc_AttributeError,
                    "Writing to ID classes in this context is not allowed: set_unwrap_settings");
    return nullptr;
  }
  ToolSettings *ts = scene_tool_settings(py_scene);
  if (ts == nullptr) {
    return nullptr;
  }
  ts->unwrapper = eTool_Unwrapper(char(uint8_t(method)));
  ts->uvcalc_flag = eTool_UvCalcFlag(char(uint8_t(flag)));
  ts->uvcalc_margin = float(margin);
  ts->uvcalc_iterations = int(iterations);
  ts->uvcalc_weight_factor = float(weight_factor);
  STRNCPY(ts->uvcalc_weight_group, group.c_str());
  Py_RETURN_NONE;
}

/* The RNA callback can rebuild every edit mesh's UV selection in the context layer. Keep its redraw. */
static PyObject *uv_set_uv_select_sync(PyObject * /*self*/, PyObject *args)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "set_uv_select_sync() runs on the main thread only");
    return nullptr;
  }
  PyObject *py_scene;
  int value;
  if (!PyArg_ParseTuple(args, "Op:set_uv_select_sync", &py_scene, &value)) {
    return nullptr;
  }
  if (!pyrna_write_check()) {
    PyErr_SetString(PyExc_AttributeError,
                    "Writing to ID classes in this context is not allowed: set_uv_select_sync");
    return nullptr;
  }
  ToolSettings *ts = scene_tool_settings(py_scene);
  if (ts == nullptr) {
    return nullptr;
  }
  if (value) {
    ts->uv_flag |= UV_FLAG_SELECT_SYNC;
  }
  else {
    ts->uv_flag &= ~UV_FLAG_SELECT_SYNC;
  }
  WM_main_add_notifier(NC_SPACE | ND_SPACE_IMAGE, nullptr);
  Py_RETURN_NONE;
}

/* Unique runtime lifetime of an original mesh's active edit session, or None when not editing. */
static PyObject *uv_edit_mesh_lifetime(PyObject * /*self*/, PyObject *py_object)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "edit_mesh_lifetime() runs on the main thread only");
    return nullptr;
  }
  Object *ob = live_object(py_object);
  if (ob == nullptr) {
    return nullptr;
  }
  if (ob->type != OB_MESH || ob->data == nullptr) {
    Py_RETURN_NONE;
  }
  const BMEditMesh *em = BKE_editmesh_from_object(ob);
  if (em == nullptr) {
    Py_RETURN_NONE;
  }
  return PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(em->lifetime.hash()));
}

/* Object Mode's operator exits all same-type edit objects in the layer. A layout only owns its own mesh. */
static PyObject *uv_leave_edit_mode(PyObject * /*self*/, PyObject *args)
{
  if (!BLI_thread_is_main() || !G_MAIN || !pyrna_write_check()) {
    PyErr_SetString(PyExc_RuntimeError, "leave_edit_mode() requires a writable main thread");
    return nullptr;
  }
  if (angelo_guard::refuse_if_confined("_angelo_uv_inspect.leave_edit_mode")) {
    return nullptr;
  }
  if (BKE_undosys_restore_phase() != UndoRestorePhase::Inactive) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }
  Main *bmain = G_MAIN;
  wmWindowManager *wm = bmain->wm.first();
  if ((wm && wm->runtime->is_interface_locked) || (G.moving & (G_TRANSFORM_OBJ | G_TRANSFORM_EDIT))) {
    PyErr_SetString(PyExc_RuntimeError, "Cannot leave Edit Mode while the interface is locked or transforming");
    return nullptr;
  }
  PyObject *py_layer, *py_object, *py_lifetime = Py_None;
  if (!PyArg_ParseTuple(args, "OO|O:leave_edit_mode", &py_layer, &py_object, &py_lifetime)) {
    return nullptr;
  }
  bool check_lifetime = false;
  unsigned long long expected_lifetime = 0;
  if (py_lifetime != Py_None) {
    expected_lifetime = PyLong_AsUnsignedLongLong(py_lifetime);
    if (expected_lifetime == static_cast<unsigned long long>(-1) && PyErr_Occurred()) {
      return nullptr;
    }
    check_lifetime = true;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(py_layer, RNA_ViewLayer);
  Object *ob = ptr ? live_object(py_object) : nullptr;
  if (ob == nullptr) {
    return nullptr;
  }
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *layer = ptr->data_as<ViewLayer>();
  if (scene == nullptr || !BKE_id_is_in_global_main(&scene->id) || ob->data == nullptr ||
      ob->type != OB_MESH || ob->mode != OB_MODE_EDIT) {
    PyErr_SetString(PyExc_ValueError, "Expected a live view layer and a mesh in Edit Mode");
    return nullptr;
  }
  if (check_lifetime) {
    const BMEditMesh *em = BKE_editmesh_from_object(ob);
    if (em == nullptr || static_cast<unsigned long long>(em->lifetime.hash()) != expected_lifetime) {
      Py_RETURN_FALSE;
    }
  }
  if (!BKE_view_layer_synced_ensure(*bmain, scene, layer) || !BKE_view_layer_base_find(layer, ob)) {
    Py_RETURN_FALSE;
  }
  if (!ed::object::editmode_exit_ex(bmain, scene, ob, ed::object::EM_FREEDATA)) {
    PyErr_SetString(PyExc_RuntimeError, "Could not restore Object Mode");
    return nullptr;
  }
  if (wm && wm->runtime->message_bus) {
    WM_msg_publish_rna_prop(wm->runtime->message_bus, &ob->id, ob, Object, mode);
  }
  /* `editmode_exit_ex` can clear OB_MODE_EDIT and return early before reaching its usual notifier
   * when edit-mesh data is already absent (`object_edit.cc`). Emit the mode notifier here to cover
   * that return; Blender deduplicates the identical notification on the ordinary path. */
  WM_main_add_notifier(NC_SCENE | ND_MODE | NS_MODE_OBJECT, scene);
  Py_RETURN_TRUE;
}

/* Synchronized edit-mode meshes in a view layer: matches Blender's UV/mode operators without Python base scans. */
static PyObject *uv_edit_mode_meshes(PyObject * /*self*/, PyObject *args)
{
  if (!BLI_thread_is_main() || !G_MAIN) {
    PyErr_SetString(PyExc_RuntimeError, "edit_mode_meshes() runs on the main thread only");
    return nullptr;
  }
  if (BKE_undosys_restore_phase() != UndoRestorePhase::Inactive) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }
  PyObject *py_layer;
  int include_hidden = 0;
  PyObject *py_viewport = Py_None;
  int include_shared_data = 0;
  if (!PyArg_ParseTuple(args,
                        "O|pOp:edit_mode_meshes",
                        &py_layer,
                        &include_hidden,
                        &py_viewport,
                        &include_shared_data))
  {
    return nullptr;
  }
  const PointerRNA *layer_ptr = pyrna_struct_as_ptr(py_layer, RNA_ViewLayer);
  if (layer_ptr == nullptr) {
    return nullptr;
  }
  Scene *scene = id_cast<Scene *>(layer_ptr->owner_id);
  ViewLayer *layer = layer_ptr->data_as<ViewLayer>();
  if (scene == nullptr || layer == nullptr || !BKE_id_is_in_global_main(&scene->id)) {
    PyErr_SetString(PyExc_ValueError, "Expected a live view layer");
    return nullptr;
  }
  const View3D *v3d = nullptr;
  if (py_viewport != Py_None) {
    const PointerRNA *v3d_ptr = pyrna_struct_as_ptr(py_viewport, RNA_SpaceView3D);
    if (v3d_ptr == nullptr) {
      return nullptr;
    }
    v3d = v3d_ptr->data_as<View3D>();
  }
  Main *bmain = G_MAIN;
  if (!BKE_view_layer_synced_ensure(*bmain, scene, layer)) {
    PyErr_SetString(PyExc_RuntimeError, "View layer could not be synchronized");
    return nullptr;
  }
  Vector<Object *> objects;
  for (Base &base : *BKE_view_layer_object_bases_get(layer)) {
    Object *ob = base.object;
    if (ob == nullptr || ob->type != OB_MESH) {
      continue;
    }
    const bool in_edit = (ob->mode & OB_MODE_EDIT) != 0;
    const bool has_edit_data = include_shared_data && ob->data != nullptr &&
                               BKE_editmesh_from_object(ob) != nullptr;
    if (!in_edit && !has_edit_data) {
      continue;
    }
    if (!include_hidden && !BKE_base_is_visible(v3d, &base)) {
      continue;
    }
    objects.append(ob);
  }
  PyObject *list = PyList_New(objects.size());
  if (list == nullptr) {
    return nullptr;
  }
  for (const int i : objects.index_range()) {
    PyObject *item = pyrna_id_CreatePyObject(&objects[i]->id);
    if (item == nullptr) {
      Py_DECREF(list);
      return nullptr;
    }
    PyList_SET_ITEM(list, i, item);
  }
  return list;
}

static PyMethodDef methods[] = {
    {"unwrap_settings",
     uv_unwrap_settings,
     METH_O,
     "unwrap_settings(scene): dict of the ToolSettings values Blender's unwrap, Smart UV Project and Pack Islands "
     "remember without RNA: method, flag, margin, iterations, weight_factor, weight_group."},
    {"set_unwrap_settings",
     uv_set_unwrap_settings,
     METH_VARARGS,
     "set_unwrap_settings(scene, values): put back a dict unwrap_settings returned."},
    {"set_uv_select_sync",
     uv_set_uv_select_sync,
     METH_VARARGS,
     "set_uv_select_sync(scene, value): UV Sync Selection's flag without its RNA update (no selection rebuilt)."},
    {"edit_mesh_lifetime",
     uv_edit_mesh_lifetime,
     METH_O,
     "edit_mesh_lifetime(object): unique runtime lifetime int for an active edit mesh, or None."},
    {"leave_edit_mode",
     uv_leave_edit_mode,
     METH_VARARGS,
     "leave_edit_mode(view_layer, object, expected_lifetime=None): exit Edit Mode for this mesh only if a synced "
     "base exists and its edit-mesh lifetime matches when supplied."},
    {"edit_mode_meshes",
     uv_edit_mode_meshes,
     METH_VARARGS,
     "edit_mode_meshes(view_layer, include_hidden=False, viewport=None, include_shared_data=False): synchronized "
     "list of OB_MESH objects in Edit Mode (or sharing an active edit-mesh datablock when include_shared_data) "
     "in view_layer, filtered by viewport visibility unless include_hidden."},
    {"inspect",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void *>(uv_inspect_inspect)),
     METH_VARARGS | METH_KEYWORDS,
     "inspect(objects, *, uv_map='', texture_size=1024, mips=4, tiles=None, include_hidden=True, "
     "face_limit=0): dict of UV problems over mesh objects checked together (an object in Edit Mode is "
     "read from its edit mesh): faces, islands, stacked_islands, objects_without_uv_map, gap_px, "
     "milliseconds, and overlap, padding, flipped, out_of_bounds each as {faces, islands}. Padding uses "
     "2^(mips+1) texels at texture_size (mips=-1 skips it); tiles are the allowed UDIM tiles (None: 1001). "
     "face_limit > 0 adds 'objects': per object its name and up to that many face indices per problem. "
     "Main thread."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_uv_inspect",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_uv_inspect_module()
{
  return PyModule_Create(&module);
}

}  // namespace blender
