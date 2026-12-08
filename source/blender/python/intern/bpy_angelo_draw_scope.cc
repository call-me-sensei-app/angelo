/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The add-on offscreen pool's background draw scope and exit drain (bpy_angelo_draw_scope.hh).
 */

#include <Python.h>

#include "BLI_assert.hh"
#include "BLI_threads.hh"

#include "GPU_context.hh"

#include "WM_api.hh"

#include "bpy_angelo_draw_scope.hh"

namespace blender {

/** The drain registered by ``set_exit_drain``: a strong reference, or null. */
static PyObject *exit_drain = nullptr;

/**
 * The GPU context active on this thread, as an integer identity (0: none). A ``GPUOffScreen`` that drew a view keeps
 * a ``GPUViewport`` whose framebuffers belong to the context it drew in; the pool reuses and frees one only under
 * that same context.
 */
static PyObject *scope_gpu_context(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromVoidPtr(GPU_context_active_get());
}

static PyObject *scope_draw_context_enter(PyObject * /*self*/, PyObject *args)
{
  int allow_init = 1;
  if (!PyArg_ParseTuple(args, "|p:draw_context_enter", &allow_init)) {
    return nullptr;
  }
  return PyBool_FromLong(WM_angelo_background_draw_context_enter(allow_init != 0));
}

static PyObject *scope_draw_context_exit(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "draw_context_exit: only the main thread owns the draw scope");
    return nullptr;
  }
  WM_angelo_background_draw_context_exit();
  Py_RETURN_NONE;
}

static PyObject *scope_set_exit_drain(PyObject * /*self*/, PyObject *drain)
{
  if (drain != Py_None && !PyCallable_Check(drain)) {
    PyErr_SetString(PyExc_TypeError, "set_exit_drain expects a callable or None");
    return nullptr;
  }
  PyObject *previous = exit_drain;
  exit_drain = (drain == Py_None) ? nullptr : Py_NewRef(drain);
  Py_XDECREF(previous);
  Py_RETURN_NONE;
}

static PyMethodDef scope_methods[] = {
    {"gpu_context",
     reinterpret_cast<PyCFunction>(scope_gpu_context),
     METH_NOARGS,
     "gpu_context(): the GPU context active on this thread as an integer identity, 0 when none is."},
    {"draw_context_enter",
     reinterpret_cast<PyCFunction>(scope_draw_context_enter),
     METH_VARARGS,
     "draw_context_enter(allow_init=True): in a background process's main thread, bind the draw manager's viewport "
     "GPU context without waiting or nesting; True when bound here (draw_context_exit must follow). False when any "
     "thread holds or awaits the draw lock, another context is bound, it is already entered, or (allow_init False) "
     "the GPU was never started."},
    {"draw_context_exit",
     reinterpret_cast<PyCFunction>(scope_draw_context_exit),
     METH_NOARGS,
     "draw_context_exit(): restore the binding draw_context_enter found."},
    {"set_exit_drain",
     reinterpret_cast<PyCFunction>(scope_set_exit_drain),
     METH_O,
     "set_exit_drain(callable_or_None): called once at the app's exit after every job stopped, before Blender's "
     "data is freed. It returns whether it freed everything it owns: False (and only False) asserts in a debug "
     "build, since what it kept would be freed after teardown."},
    {nullptr, nullptr, 0, nullptr},
};

bool BPY_angelo_draw_scope_add(_object *module)
{
  return PyModule_AddFunctions(module, scope_methods) == 0;
}

void BPY_angelo_exit_drain()
{
  if (!Py_IsInitialized()) {
    return;
  }
  /* The registered reference is read and taken under the GIL: the setter runs under it too. */
  const PyGILState_STATE gil = PyGILState_Ensure();
  PyObject *drain = exit_drain;
  exit_drain = nullptr;
  if (drain == nullptr) {
    PyGILState_Release(gil);
    return;
  }
  PyObject *result = PyObject_CallNoArgs(drain);
  if (result == nullptr) {
    PyErr_Print();
  }
  /* The pool's own offscreens, never a script's: one the drain kept would be freed after Blender's teardown, where
   * #GPUOffScreen leaves its GPU objects instead (gpu_py_offscreen.cc). Caught in a debug build. */
  BLI_assert_msg(result != Py_False,
                 "The exit drain kept pooled offscreens that would outlive Blender's teardown");
  Py_XDECREF(result);
  Py_DECREF(drain);
  PyGILState_Release(gil);
}

}  // namespace blender
