/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The updated objects an add-on keeps something for, found without Python (`_bpy._angelo_updates`).
 *
 * A `depsgraph_update_post` handler that iterates `Depsgraph.updates` pays a Python wrapper and a few
 * RNA reads per updated ID, so moving twelve thousand objects costs it tens of milliseconds even when
 * none of them is one it cares about. `objects` walks the same updated IDs natively and returns only the
 * local (not linked or overridden) mesh objects that carry one of the given object ID properties, or a Geometry Nodes modifier
 * whose node group carries one of the given node-group ID properties (looked for on geometry updates
 * only), with the update's geometry and transform flags exactly as `DepsgraphUpdate.is_updated_geometry` /
 * `is_updated_transform` report them (doc/angelo/detail_kit.rst, "Native frame").
 *
 * Main thread only; it reads original data and writes only through `quiet` (below).
 *
 * With `quiet`, a transform-only update of an object whose frame record needs nothing but its kept matrix to follow
 * is settled here (BKE_object_angelo_frame_quiet, the add-on's detail_frame._quiet) and reported as such, so moving
 * thousands of holders at once does not cost a Python check each. The add-on passes it only when no person's
 * operation is in progress.
 */

#include <Python.h>

#include <string>
#include <vector>

#include "BLI_iterator.hh"
#include "BLI_listbase.hh"
#include "BLI_threads.hh"

#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_main.hh"
#include "BKE_object_angelo_frame.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "DNA_ID.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"

#include "RNA_prototypes.hh"

#include "bpy_angelo_updates.hh"
#include "bpy_rna.hh"

namespace blender {

static bool names_from(PyObject *sequence, const char *what, std::vector<std::string> &r_names)
{
  PyObject *fast = PySequence_Fast(sequence, what);
  if (fast == nullptr) {
    return false;
  }
  const Py_ssize_t count = PySequence_Fast_GET_SIZE(fast);
  for (Py_ssize_t i = 0; i < count; i++) {
    PyObject *item = PySequence_Fast_GET_ITEM(fast, i);
    const char *name = PyUnicode_Check(item) ? PyUnicode_AsUTF8(item) : nullptr;
    if (name == nullptr) {
      Py_DECREF(fast);
      if (!PyErr_Occurred()) {
        PyErr_Format(PyExc_TypeError, "%s: expected a sequence of str", what);
      }
      return false;
    }
    r_names.emplace_back(name);
  }
  Py_DECREF(fast);
  return true;
}

static bool holds_any(const IDProperty *properties, const std::vector<std::string> &names)
{
  if (properties == nullptr) {
    return false;
  }
  for (const std::string &name : names) {
    if (IDP_GetPropertyFromGroup(properties, name.c_str()) != nullptr) {
      return true;
    }
  }
  return false;
}

/** \a with_groups: look through the modifier stack too. Only a geometry update can make an object one
 * whose modifier's group carries a named property (adding or assigning the modifier, an Apply, a load all
 * tag geometry), so a transform-only update does not pay for walking every moved object's stack; an
 * object already recorded is found by its own properties. A tag set in place on a group a modifier already
 * uses changes no geometry: that holder is found at its next geometry update. */
static bool wanted(const Object &object,
                   const std::vector<std::string> &object_properties,
                   const std::vector<std::string> &group_properties,
                   const bool with_groups)
{
  if (ID_IS_LINKED(&object.id) || ID_IS_OVERRIDE_LIBRARY(&object.id)) {
    return false; /* The kit follows local data only: linked and overridden objects keep their frames. */
  }
  if (holds_any(object.id.properties, object_properties)) {
    return true;
  }
  if (!with_groups || group_properties.empty()) {
    return false;
  }
  for (const ModifierData &md : object.modifiers) {
    if (md.type != eModifierType_Nodes) {
      continue;
    }
    const NodesModifierData &nmd = reinterpret_cast<const NodesModifierData &>(md);
    if (nmd.node_group != nullptr && holds_any(nmd.node_group->id.properties, group_properties)) {
      return true;
    }
  }
  return false;
}

/** As `rna_DepsgraphUpdate_is_updated_geometry_get`: the object's own geometry bit, or any bit of its
 * evaluated data. */
static bool geometry_updated(const Object &evaluated)
{
  if (evaluated.id.recalc & ID_RECALC_GEOMETRY) {
    return true;
  }
  return evaluated.data != nullptr && (evaluated.data->recalc & ID_RECALC_ALL) != 0;
}

static PyObject *updates_objects(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  PyObject *py_depsgraph, *py_object_properties, *py_group_properties;
  int quiet = 0;
  static const char *keywords[] = {"depsgraph", "object_properties", "group_properties", "quiet", nullptr};
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwds,
                                   "OOO|p:objects",
                                   const_cast<char **>(keywords),
                                   &py_depsgraph,
                                   &py_object_properties,
                                   &py_group_properties,
                                   &quiet))
  {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "objects: main thread only");
    return nullptr;
  }
  /* The names first: converting a caller's sequence may run its code, which must not outlive the graph
   * pointer read below. */
  std::vector<std::string> object_properties, group_properties;
  if (!names_from(py_object_properties, "objects: object_properties", object_properties) ||
      !names_from(py_group_properties, "objects: group_properties", group_properties))
  {
    return nullptr;
  }
  if (!BPy_StructRNA_Check(py_depsgraph) ||
      pyrna_struct_validity_check(reinterpret_cast<BPy_StructRNA *>(py_depsgraph)) == -1)
  {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_TypeError, "objects: expected a Depsgraph");
    }
    return nullptr;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(py_depsgraph, RNA_Depsgraph);
  if (ptr == nullptr || ptr->data == nullptr) {
    return nullptr;
  }

  const std::vector<std::string> no_groups;
  PyObject *result = PyList_New(0);
  if (result == nullptr) {
    return nullptr;
  }
  DEGIDIterData data{};
  data.graph = static_cast<Depsgraph *>(ptr->data);
  data.only_updated = true;
  BLI_Iterator iter{};
  iter.valid = true;
  bool failed = false;
  for (DEG_iterator_ids_begin(&iter, &data); iter.valid && !failed; DEG_iterator_ids_next(&iter)) {
    const ID *id = static_cast<const ID *>(iter.current);
    if (GS(id->name) != ID_OB) {
      continue;
    }
    const Object &evaluated = *reinterpret_cast<const Object *>(id);
    const bool geometry = geometry_updated(evaluated);
    const bool transform = (id->recalc & ID_RECALC_TRANSFORM) != 0;
    if (!geometry && !transform) {
      continue;
    }
    Object *original = DEG_get_original(const_cast<Object *>(&evaluated));
    /* Another type only for a record it carries (an object converted from a holder): its modifiers are not
     * walked. */
    if (original == nullptr ||
        !wanted(*original, object_properties, evaluated.type == OB_MESH ? group_properties : no_groups,
                geometry))
    {
      continue;
    }
    PyObject *item;
    if (quiet) {
      const bool quieted = !geometry && BKE_object_angelo_frame_quiet(*original);
      item = Py_BuildValue("(NOOO)",
                           pyrna_id_CreatePyObject(&original->id),
                           geometry ? Py_True : Py_False,
                           transform ? Py_True : Py_False,
                           quieted ? Py_True : Py_False);
    }
    else {
      item = Py_BuildValue("(NOO)",
                           pyrna_id_CreatePyObject(&original->id),
                           geometry ? Py_True : Py_False,
                           transform ? Py_True : Py_False);
    }
    failed = item == nullptr || PyList_Append(result, item) == -1;
    Py_XDECREF(item);
  }
  DEG_iterator_ids_end(&iter);
  if (failed) {
    Py_DECREF(result);
    return nullptr;
  }
  return result;
}

/** Whether a node group of the file carries the ID property \a name set to a true int or boolean (detail_frame.tagged,
 * Blender's frame keeping tests the same): the add-on's gate, at a few nanoseconds per group. */
static PyObject *updates_any_group(PyObject * /*self*/, PyObject *args)
{
  const char *name = nullptr;
  if (!PyArg_ParseTuple(args, "s:any_group", &name)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "any_group: main thread only");
    return nullptr;
  }
  for (const bNodeTree &tree : G_MAIN->nodetrees) {
    const IDProperty *tag = tree.id.properties ? IDP_GetPropertyFromGroup(tree.id.properties, name) : nullptr;
    if (tag != nullptr && ((tag->type == IDP_INT && IDP_int_get(tag) != 0) ||
                           (tag->type == IDP_BOOLEAN && IDP_bool_get(tag))))
    {
      Py_RETURN_TRUE;
    }
  }
  Py_RETURN_FALSE;
}

/** The file's numbers of node groups and of objects (the check's gate looks again when either changes): a native
 * walk of each list, where `len(bpy.data.node_groups)` iterates the RNA collection item by item. */
static PyObject *updates_counts(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "counts: main thread only");
    return nullptr;
  }
  return Py_BuildValue(
      "(nn)", Py_ssize_t(BLI_listbase_count(&G_MAIN->nodetrees)), Py_ssize_t(BLI_listbase_count(&G_MAIN->objects)));
}

/** The local objects of the file that carry one of the object ID properties \a names (the enable and load sweep:
 * records left on objects whose panels went while the add-on was off). */
static PyObject *updates_objects_with(PyObject * /*self*/, PyObject *args)
{
  PyObject *names_arg = nullptr;
  if (!PyArg_ParseTuple(args, "O:objects_with", &names_arg)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "objects_with: main thread only");
    return nullptr;
  }
  std::vector<std::string> names;
  if (!names_from(names_arg, "objects_with: names", names)) {
    return nullptr;
  }
  PyObject *result = PyList_New(0);
  if (result == nullptr) {
    return nullptr;
  }
  for (Object &object : G_MAIN->objects) {
    if (ID_IS_LINKED(&object.id) || ID_IS_OVERRIDE_LIBRARY(&object.id) || !holds_any(object.id.properties, names)) {
      continue;
    }
    PyObject *item = pyrna_id_CreatePyObject(&object.id);
    if (item == nullptr || PyList_Append(result, item) == -1) {
      Py_XDECREF(item);
      Py_DECREF(result);
      return nullptr;
    }
    Py_DECREF(item);
  }
  return result;
}

static PyMethodDef methods[] = {
    {"any_group",
     reinterpret_cast<PyCFunction>(updates_any_group),
     METH_VARARGS,
     "any_group(name): whether a node group carries the ID property name set to a true int or boolean."},
    {"counts",
     reinterpret_cast<PyCFunction>(updates_counts),
     METH_NOARGS,
     "counts(): (number of node groups, number of objects) in the file."},
    {"objects_with",
     reinterpret_cast<PyCFunction>(updates_objects_with),
     METH_VARARGS,
     "objects_with(names): the local objects carrying one of the object ID properties."},
    {"objects",
     reinterpret_cast<PyCFunction>(updates_objects),
     METH_VARARGS | METH_KEYWORDS,
     "objects(depsgraph, object_properties, group_properties, quiet=False): [(object, geometry, transform), ...] "
     "for the updated local mesh objects that carry one of the object ID properties, or (on a geometry update) a "
     "Geometry Nodes modifier whose node group carries one of the node-group ID properties; the flags as "
     "DepsgraphUpdate reports them. With quiet, each item has a fourth value: whether the Detail Kit frame check's "
     "quiet case was settled natively (its kept matrix followed)."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_updates",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_updates_module()
{
  PyObject *submodule = PyModule_Create(&module);
  /* `objects` takes `quiet`, positionally or as a keyword (2; a development binary's 1 took it positionally only). */
  if (submodule != nullptr && PyModule_AddIntConstant(submodule, "QUIET", 2) == -1) {
    Py_DECREF(submodule);
    return nullptr;
  }
  return submodule;
}

}  // namespace blender
