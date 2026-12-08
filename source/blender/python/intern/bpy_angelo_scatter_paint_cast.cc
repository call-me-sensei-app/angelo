/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_scatter_paint.cast` (bpy_angelo_scatter_paint.cc lists the module): each ray's first hit on the
 * scene's visible geometry (flat sequences of 3 floats per ray; world space), natively in one batch through the snap
 * system, skipping `excluded` objects with their instances (every scatter system and wind: their instances are
 * content, not surfaces, and testing them would cost each ray their count). A hand stroke passes its 3D View, so the
 * walk keeps to what that view shows, and each ray's length to the far clip plane. Returns `(positions, normals,
 * found)` (normals as the faces give them).
 */

#include <Python.h>

#include <algorithm>

#include "BLI_kdopbvh.hh"
#include "BLI_math_vector.hh"
#include "BLI_vector.hh"

#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_view3d_types.h"

#include "BKE_layer.hh"

#include "DEG_depsgraph_query.hh"

#include "ED_transform_snap_object_context.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "bpy_angelo_scatter_paint.hh"
#include "bpy_rna.hh"

namespace blender {

PyObject *scatter_paint_cast(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_depsgraph, *py_origins, *py_directions, *py_excluded, *py_view = Py_None, *py_depths = Py_None;
  if (!scatter_paint_main_thread() || !PyArg_ParseTuple(args,
                                          "OOOO|OO:cast",
                                          &py_depsgraph,
                                          &py_origins,
                                          &py_directions,
                                          &py_excluded,
                                          &py_view,
                                          &py_depths))
  {
    return nullptr;
  }
  /* Review r1 MUST 4: a hand stroke passes its viewport, so the walk keeps to what that viewport shows (Local
   * View, its local collections, its object-type filters), and each ray's length to the far clip plane. */
  View3D *v3d = nullptr;
  if (py_view != Py_None) {
    const PointerRNA *view_ptr = pyrna_struct_as_ptr(py_view, RNA_SpaceView3D);
    if (view_ptr == nullptr) {
      return nullptr;
    }
    v3d = static_cast<View3D *>(view_ptr->data);
  }
  const PointerRNA *depsgraph_ptr = pyrna_struct_as_ptr(py_depsgraph, RNA_Depsgraph);
  if (depsgraph_ptr == nullptr) {
    return nullptr;
  }
  Depsgraph *depsgraph = static_cast<Depsgraph *>(depsgraph_ptr->data);
  Vector<float> origins, directions;
  if (!scatter_paint_float_sequence(py_origins, "origins must be a flat sequence of numbers", origins) ||
      !scatter_paint_float_sequence(py_directions, "directions must be a flat sequence of numbers", directions))
  {
    return nullptr;
  }
  if (origins.size() % 3 != 0 || origins.size() != directions.size()) {
    PyErr_SetString(PyExc_ValueError, "origins and directions hold 3 numbers per ray, as many of each");
    return nullptr;
  }
  Vector<float> depths;
  if (py_depths != Py_None &&
      !scatter_paint_float_sequence(py_depths, "depths must be a sequence of numbers, one per ray", depths))
  {
    return nullptr;
  }
  if (py_depths != Py_None && depths.size() != origins.size() / 3) {
    PyErr_SetString(PyExc_ValueError, "depths holds one number per ray");
    return nullptr;
  }
  Vector<Object *> excluded;
  PyObject *fast = PySequence_Fast(py_excluded, "excluded must be a sequence of objects");
  if (fast == nullptr) {
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(fast); i++) {
    const PointerRNA *ptr = pyrna_struct_as_ptr(PySequence_Fast_GET_ITEM(fast, i), RNA_Object);
    if (ptr == nullptr) {
      Py_DECREF(fast);
      return nullptr;
    }
    excluded.append(static_cast<Object *>(ptr->data));
  }
  Py_DECREF(fast);

  /* Excluded as transform excludes the objects it moves: the snap walk skips a base so marked, with its instances,
   * whenever its target filter is not "all" (in Object Mode the filter below excludes nothing else). Every mark this
   * call set is cleared before it returns. */
  Scene *scene = DEG_get_input_scene(depsgraph);
  ViewLayer *view_layer = DEG_get_input_view_layer(depsgraph);
  BKE_view_layer_synced_ensure(*DEG_get_bmain(depsgraph), scene, view_layer);
  /* Cleared on every return below, an error's included (review r1 SHOULD 11). */
  struct Marks {
    Vector<Base *> bases;
    ~Marks()
    {
      for (Base *base : bases) {
        base->flag_legacy &= ~BA_SNAP_FIX_DEPS_FIASCO;
      }
    }
  } marks;
  Vector<Base *> &marked = marks.bases;
  for (Object *ob : excluded) {
    Base *base = BKE_view_layer_base_find(view_layer, ob);
    if (base && !(base->flag_legacy & BA_SNAP_FIX_DEPS_FIASCO)) {
      base->flag_legacy |= BA_SNAP_FIX_DEPS_FIASCO;
      marked.append(base);
    }
  }
  const int64_t rays = origins.size() / 3;
  PyObject *positions = PyList_New(rays * 3), *normals = PyList_New(rays * 3), *found = PyList_New(rays);
  if (positions == nullptr || normals == nullptr || found == nullptr) {
    Py_XDECREF(positions);
    Py_XDECREF(normals);
    Py_XDECREF(found);
    return nullptr;
  }
  ed::transform::SnapObjectContext *sctx = ed::transform::snap_object_context_create();
  ed::transform::SnapObjectParams params{};
  params.snap_target_select = SCE_SNAP_TARGET_NOT_EDITED;
  for (const int64_t i : IndexRange(rays)) {
    const float3 origin(origins[i * 3], origins[i * 3 + 1], origins[i * 3 + 2]);
    const float3 direction = math::normalize(
        float3(directions[i * 3], directions[i * 3 + 1], directions[i * 3 + 2]));
    float depth = depths.is_empty() ? BVH_RAYCAST_DIST_MAX : std::max(depths[i], 0.0f);
    float3 location(0.0f), normal(0.0f);
    int index = -1;
    const Object *hit_object = nullptr;
    float obmat[4][4];
    const bool hit = !math::is_zero(direction) &&
                     ed::transform::snap_object_project_ray_ex(sctx,
                                                               depsgraph,
                                                               v3d,
                                                               &params,
                                                               origin,
                                                               direction,
                                                               &depth,
                                                               location,
                                                               normal,
                                                               &index,
                                                               &hit_object,
                                                               obmat);
    for (const int axis : IndexRange(3)) {
      PyList_SET_ITEM(positions, i * 3 + axis, PyFloat_FromDouble(hit ? location[axis] : 0.0));
      PyList_SET_ITEM(normals, i * 3 + axis, PyFloat_FromDouble(hit ? normal[axis] : 0.0));
    }
    PyList_SET_ITEM(found, i, PyBool_FromLong(hit));
  }
  ed::transform::snap_object_context_destroy(sctx);
  return Py_BuildValue("(NNN)", positions, normals, found);
}

}  // namespace blender
