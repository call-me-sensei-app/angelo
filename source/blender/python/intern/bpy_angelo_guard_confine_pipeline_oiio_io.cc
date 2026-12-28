/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Open-state crash guard for OpenImageIO.ImageInput and ImageOutput handles (GIL-protected).
 *
 * Bundled OpenImageIO's format plugins (e.g. PNG_pvt::write_rows, JPEGOutput, EXRInput) dereference
 * null internal handles if write, read, seek_subimage, copy_image, or close methods are called on
 * an unopened or already-closed instance (before open(), after a failed open(), or after close()).
 *
 * Tracks live open instances via weakrefs with a GC cleanup callback so there are no leaks and no
 * ABA pointer-reuse bugs. Runs for both confined and unconfined calls.
 */

#include <Python.h>

#include <cstring>
#include <unordered_map>

#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

namespace {

struct OiioOpenTracker {
  /* Live PyObject* address -> strong weakref PyObject*, plus reverse map for O(1) GC cleanup. */
  std::unordered_map<PyObject *, PyObject *> obj_to_wr;
  std::unordered_map<PyObject *, PyObject *> wr_to_obj;
};

OiioOpenTracker &oiio_open_tracker()
{
  /* Intentionally heap-allocated without static destruction so Py_FinalizeEx never races it. */
  static OiioOpenTracker *tracker = new OiioOpenTracker();
  return *tracker;
}

PyObject *oiio_wr_dead(PyObject * /*self*/, PyObject *wr)
{
  OiioOpenTracker &t = oiio_open_tracker();
  auto it = t.wr_to_obj.find(wr);
  if (it != t.wr_to_obj.end()) {
    PyObject *obj = it->second;
    t.wr_to_obj.erase(it);
    auto oit = t.obj_to_wr.find(obj);
    if (oit != t.obj_to_wr.end() && oit->second == wr) {
      t.obj_to_wr.erase(oit);
      Py_DECREF(wr);
    }
  }
  Py_RETURN_NONE;
}

void oiio_mark_closed(PyObject *obj);
bool oiio_is_open(PyObject *obj);

void oiio_mark_open(PyObject *obj)
{
  if (obj == nullptr || obj == Py_None) {
    return;
  }
  if (oiio_is_open(obj)) {
    return;
  }
  oiio_mark_closed(obj);
  OiioOpenTracker &t = oiio_open_tracker();
  static PyMethodDef cb_def = {"_oiio_open_dead", oiio_wr_dead, METH_O, nullptr};
  static PyObject *cb = nullptr;
  if (cb == nullptr) {
    cb = PyCFunction_New(&cb_def, nullptr);
  }
  if (cb == nullptr) {
    PyErr_Clear();
    return;
  }
  PyObject *wr = PyWeakref_NewRef(obj, cb);
  if (wr == nullptr) {
    PyErr_Clear();
    return;
  }
  t.obj_to_wr[obj] = wr;
  t.wr_to_obj[wr] = obj;
}

void oiio_mark_closed(PyObject *obj)
{
  if (obj == nullptr) {
    return;
  }
  OiioOpenTracker &t = oiio_open_tracker();
  auto it = t.obj_to_wr.find(obj);
  if (it != t.obj_to_wr.end()) {
    PyObject *wr = it->second;
    t.obj_to_wr.erase(it);
    t.wr_to_obj.erase(wr);
    Py_DECREF(wr);
  }
}

bool oiio_is_open(PyObject *obj)
{
  if (obj == nullptr) {
    return false;
  }
  const OiioOpenTracker &t = oiio_open_tracker();
  auto it = t.obj_to_wr.find(obj);
  if (it == t.obj_to_wr.end()) {
    return false;
  }
  PyObject *target = nullptr;
  const int alive = PyWeakref_GetRef(it->second, &target);
  Py_XDECREF(target);
  if (alive <= 0) {
    if (alive < 0) {
      PyErr_Clear();
    }
    return false;
  }
  return target == obj;
}

bool is_oiio_io_gate(const Gate &gate)
{
  return gate.owner != nullptr && gate.module != nullptr && gate.module[0] == 'O' &&
         strcmp(gate.module, "OpenImageIO.OpenImageIO") == 0 &&
         (strcmp(gate.owner, "ImageOutput") == 0 || strcmp(gate.owner, "ImageInput") == 0);
}

}  // namespace

bool oiio_io_before(const Gate &gate, PyObject *args, PyObject *kwargs, PyObject **r_short_circuit)
{
  if (!is_oiio_io_gate(gate) || args == nullptr || !PyTuple_Check(args) ||
      PyTuple_GET_SIZE(args) < 1)
  {
    return false;
  }
  const bool no_kwargs = (kwargs == nullptr || PyDict_GET_SIZE(kwargs) == 0);
  PyObject *self = PyTuple_GET_ITEM(args, 0);
  if (strcmp(gate.owner, "ImageOutput") == 0) {
    if (oiio_originals.image_output == nullptr ||
        !PyObject_TypeCheck(self, (PyTypeObject *)oiio_originals.image_output))
    {
      return false;
    }
    if (strcmp(gate.name, "close") == 0) {
      if (PyTuple_GET_SIZE(args) == 1 && no_kwargs && !oiio_is_open(self)) {
        *r_short_circuit = Py_NewRef(Py_True);
        return true;
      }
      return false;
    }
    if (strncmp(gate.name, "write_", 6) == 0 || strcmp(gate.name, "set_thumbnail") == 0) {
      if (!oiio_is_open(self)) {
        *r_short_circuit = Py_NewRef(Py_False);
        return true;
      }
      return false;
    }
    if (strcmp(gate.name, "copy_image") == 0) {
      if (!oiio_is_open(self)) {
        *r_short_circuit = Py_NewRef(Py_False);
        return true;
      }
      if (oiio_originals.image_input != nullptr) {
        PyObject *src = nullptr;
        if (PyTuple_GET_SIZE(args) >= 2) {
          src = PyTuple_GET_ITEM(args, 1);
        }
        else if (kwargs != nullptr) {
          src = PyDict_GetItemString(kwargs, "arg0");
        }
        if (src != nullptr && PyObject_TypeCheck(src, (PyTypeObject *)oiio_originals.image_input) &&
            !oiio_is_open(src))
        {
          *r_short_circuit = Py_NewRef(Py_False);
          return true;
        }
      }
      return false;
    }
    return false;
  }
  /* ImageInput */
  if (oiio_originals.image_input == nullptr ||
      !PyObject_TypeCheck(self, (PyTypeObject *)oiio_originals.image_input))
  {
    return false;
  }
  if (strcmp(gate.name, "close") == 0) {
    if (PyTuple_GET_SIZE(args) == 1 && no_kwargs && !oiio_is_open(self)) {
      *r_short_circuit = Py_NewRef(Py_True);
      return true;
    }
    return false;
  }
  if (strncmp(gate.name, "read_", 5) == 0) {
    if (!oiio_is_open(self)) {
      *r_short_circuit = Py_NewRef(Py_None);
      return true;
    }
    return false;
  }
  if (strcmp(gate.name, "seek_subimage") == 0) {
    if (!oiio_is_open(self)) {
      *r_short_circuit = Py_NewRef(Py_False);
      return true;
    }
    return false;
  }
  return false;
}

void oiio_io_after(const Gate &gate, PyObject *args, PyObject *result)
{
  if (!is_oiio_io_gate(gate)) {
    return;
  }
  if (strcmp(gate.owner, "ImageOutput") == 0) {
    if (args == nullptr || !PyTuple_Check(args) || PyTuple_GET_SIZE(args) < 1) {
      return;
    }
    PyObject *self = PyTuple_GET_ITEM(args, 0);
    if (strcmp(gate.name, "open") == 0) {
      if (result != nullptr) {
        const int ok = PyObject_IsTrue(result);
        if (ok == 1) {
          oiio_mark_open(self);
        }
        else {
          if (ok < 0) {
            PyErr_Clear();
          }
          oiio_mark_closed(self);
        }
      }
    }
    else if (strcmp(gate.name, "close") == 0) {
      oiio_mark_closed(self);
    }
    return;
  }
  /* ImageInput */
  if (strcmp(gate.name, "open") == 0) {
    if (result != nullptr && result != Py_None) {
      oiio_mark_open(result);
    }
  }
  else if (strcmp(gate.name, "close") == 0) {
    if (args != nullptr && PyTuple_Check(args) && PyTuple_GET_SIZE(args) >= 1) {
      oiio_mark_closed(PyTuple_GET_ITEM(args, 0));
    }
  }
}

}  // namespace blender::angelo_guard
