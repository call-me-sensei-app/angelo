/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The grant authority's surface methods of `_bpy._angelo_guard`: a window's state, a press too
 * soon, the person's Tab and focus, the popovers they open and the covers drawn over controls.
 * Split from `bpy_angelo_guard_authority.cc` (500-line rule) in 2.2.0.
 */

#include "BKE_global.hh"
#include "BLI_time.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_py.hh"
#include "bpy_angelo_guard_confine.hh"
#include <Python.h>
#include <algorithm>
#include <cstring>
#include <iterator>
#include <string>
#include <vector>

namespace blender {

using angelo_guard::authority;
using angelo_guard::RegionSpec;
using angelo_guard::Scope;
using angelo_guard::SetResult;
using angelo_guard::Value;

PyObject *guard_window_state(PyObject * /*self*/, PyObject *arg)
{
  const unsigned long long key = PyLong_AsUnsignedLongLong(arg);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (confined()) {
    Py_RETURN_NONE; /* An agent script reads nothing of the person's presses. */
  }
  const angelo_guard::WindowKey window = uintptr_t(key);
  return Py_BuildValue("(KOO)",
                       static_cast<unsigned long long>(authority().epoch(window)),
                       authority().returning(window) ? Py_True : Py_False,
                       authority().press_activating(window) ? Py_True : Py_False);
}

PyObject *guard_unarmed(PyObject * /*self*/, PyObject *args)
{
  std::string idname, digest;
  if (!two_texts(args, "UU:unarmed", idname, digest)) {
    return nullptr;
  }
  if (confined()) {
    Py_RETURN_NONE; /* An agent script reads nothing of the person's presses. */
  }
  const std::optional<angelo_guard::Authority::Unarmed> press = authority().take_unarmed(
      idname, digest, now());
  if (!press) {
    Py_RETURN_NONE;
  }
  return Py_BuildValue("(KiiiiO)",
                       static_cast<unsigned long long>(press->window),
                       press->x,
                       press->y,
                       press->width,
                       press->height,
                       press->key ? Py_True : Py_False);
}

PyObject *guard_take_tab(PyObject * /*self*/, PyObject *args)
{
  unsigned long long window = 0;
  PyObject *surface = nullptr;
  if (!PyArg_ParseTuple(args, "KU:take_tab", &window, &surface)) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS);
  }
  std::string s;
  if (!text_of(surface, s, "surface")) {
    return nullptr;
  }
  return PyBool_FromLong(authority().take_tab(uintptr_t(window), s, now()));
}

PyObject *guard_focus(PyObject * /*self*/, PyObject *args)
{
  unsigned long long window = 0;
  PyObject *surface = nullptr, *idname = nullptr, *digest = nullptr;
  int moves = 0;
  if (!PyArg_ParseTuple(args, "KUUU|p:focus", &window, &surface, &idname, &digest, &moves)) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS);
  }
  std::string s, i, d;
  if (!text_of(surface, s, "surface") || !text_of(idname, i, "idname") ||
      !text_of(digest, d, "digest"))
  {
    return nullptr;
  }
  return PyBool_FromLong(authority().focus(uintptr_t(window), s, i, d, now(), moves != 0));
}

/** A popover or list `surface` the person opened: only in the scope of their own ticketed press or
 * key (a popover code opens has no such scope), never from agent code. */
PyObject *guard_open_surface(PyObject * /*self*/, PyObject *args)
{
  unsigned long long window = 0;
  PyObject *surface = nullptr;
  if (!PyArg_ParseTuple(args, "KU:open_surface", &window, &surface)) {
    return nullptr;
  }
  std::string s;
  if (!text_of(surface, s, "surface")) {
    return nullptr;
  }
  if (confined() || !Scope::person()) {
    Py_RETURN_FALSE;
  }
  authority().open_surface(uintptr_t(window), s);
  Py_RETURN_TRUE;
}

/** The popover or list closed (narrowing). */
PyObject *guard_close_surface(PyObject * /*self*/, PyObject *args)
{
  unsigned long long window = 0;
  PyObject *surface = nullptr;
  if (!PyArg_ParseTuple(args, "KU:close_surface", &window, &surface)) {
    return nullptr;
  }
  std::string s;
  if (!text_of(surface, s, "surface")) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS);
  }
  authority().close_surface(uintptr_t(window), s);
  Py_RETURN_NONE;
}

PyObject *guard_cover(PyObject * /*self*/, PyObject *args)
{
  unsigned long long window = 0, owner = 0;
  PyObject *surface = nullptr, *rect = nullptr;
  if (!PyArg_ParseTuple(args, "KUO|K:cover", &window, &surface, &rect, &owner)) {
    return nullptr;
  }
  std::string s;
  if (!text_of(surface, s, "surface")) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS);
  }
  int x = 0, y = 0, width = 0, height = 0;
  if (rect != Py_None) {
    if (!PyTuple_Check(rect)) {
      PyErr_SetString(PyExc_TypeError, "a cover is None or (x, y, width, height)");
      return nullptr;
    }
    if (!PyArg_ParseTuple(rect, "iiii", &x, &y, &width, &height)) {
      return nullptr;
    }
    if (owner ==
        0) { /* The region it is drawn in: the draw sync drops it once that region is gone. */
      PyErr_SetString(PyExc_ValueError, "a cover needs the region it is drawn in");
      return nullptr;
    }
  }
  authority().surface_cover(uintptr_t(window), s, x, y, width, height, now(), owner);
  Py_RETURN_NONE;
}

}  // namespace blender
