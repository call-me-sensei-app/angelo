/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The trampoline (doc/angelo/script_confinement.rst): `Deferred(function)` runs `function` as a confined region,
 * whoever calls it. What a confined script leaves to run later (a timer, a handler, a thread, a callback, a
 * callable it left in Angelo's objects) is held in this form.
 */

#include <Python.h>

#include <memory>
#include <new>
#include <utility>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {

/* -------------------------------------------------------------------- */
/** \name The trampoline: `Deferred`
 * \{ */

struct Deferred {
  PyObject_HEAD
  PyObject *function;
  /** The chat whose code made it (`code_run_chat`: its region's, when every agent frame there was that chat's):
   * standing code keeps its own chat's folder, never another's (`run_chat_for`). */
  int chat;
  WritePin pin;
};

static PyObject *deferred_call(PyObject *self, PyObject *args, PyObject *kwargs)
{
  /* A region: what it rebinds goes back and what it leaves is confined, as at a script's end. */
  if (native_stack_check() < 0) {
    return nullptr;
  }
  const auto *deferred = reinterpret_cast<const Deferred *>(self);
  const RunChat chat_scope(run_chat_for(deferred->chat, confined_now()));
  const WritePinScope scope(deferred->pin);
  const RegionMark mark = region_enter();
  PyObject *result = PyObject_Call(deferred->function, args, kwargs);
  region_leave(mark, nullptr);
  return result;
}

static int deferred_traverse(PyObject *self, visitproc visit, void *arg)
{
  Py_VISIT(((Deferred *)self)->function);
  return 0;
}

static int deferred_clear(PyObject *self)
{
  Py_CLEAR(((Deferred *)self)->function);
  return 0;
}

static void deferred_dealloc(PyObject *self)
{
  PyObject_GC_UnTrack(self);
  deferred_clear(self);
  std::destroy_at(&reinterpret_cast<Deferred *>(self)->pin);
  Py_TYPE(self)->tp_free(self);
}

/** Whether two callables a trampoline may run are the same, calling no code of anyone's: the same object, or two
 * bound methods of one function on one object (stock Python's method equality for a function, which compares by
 * identity). A script's method read again after its class became `ConfinedAttr` is a fresh binding in a fresh
 * trampoline: `handlers.remove(self.method)` must still find the entry it added. A method whose `__func__` is not a
 * function compares by identity only (stock would run its `__eq__`). */
static bool same_callable(PyObject *mine, PyObject *theirs)
{
  if (mine == theirs) {
    return true;
  }
  return PyMethod_Check(mine) && PyMethod_Check(theirs) &&
         PyMethod_GET_SELF(mine) == PyMethod_GET_SELF(theirs) &&
         PyMethod_GET_FUNCTION(mine) == PyMethod_GET_FUNCTION(theirs) &&
         PyFunction_Check(PyMethod_GET_FUNCTION(mine));
}

static PyObject *deferred_richcompare(PyObject *self, PyObject *other, int op)
{
  /* Equal to what it runs: `handlers.remove(function)` and `function in handlers` keep working. */
  if (op != Py_EQ && op != Py_NE) {
    Py_RETURN_NOTIMPLEMENTED;
  }
  PyObject *mine = ((Deferred *)self)->function;
  PyObject *theirs = Py_TYPE(other) == &deferred_type ? ((Deferred *)other)->function : other;
  const bool equal = same_callable(mine, theirs);
  return PyBool_FromLong(op == Py_EQ ? equal : !equal);
}

static Py_hash_t deferred_hash(PyObject *self)
{
  if (native_stack_check() < 0) {
    return -1;
  }
  const WritePinScope scope(reinterpret_cast<Deferred *>(self)->pin);
  depth++; /* The function's own `__hash__` is the script's: confined (N3). */
  const Py_hash_t hash = PyObject_Hash(((Deferred *)self)->function);
  depth--;
  return hash;
}

static PyObject *deferred_repr(PyObject *self)
{
  return PyUnicode_FromFormat("<confined %R>", ((Deferred *)self)->function);
}

PyTypeObject deferred_type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "_bpy._angelo_guard.Deferred",
    /*tp_basicsize*/ sizeof(Deferred),
};

PyObject *deferred_function(PyObject *value)
{
  return Py_TYPE(value) == &deferred_type ? ((Deferred *)value)->function : nullptr;
}

PyObject *defer(PyObject *function)
{
  int chat = code_run_chat();
  if (Py_TYPE(function) == &deferred_type) {
    const int held = ((Deferred *)function)->chat;
    if (run_chat_for(held, confined_now()) == held) {
      Py_INCREF(function);
      return function;
    }
    /* Handed on inside another chat's region: wrapped to run for no chat. A standing callable runs for a chat only
     * when every region that handed it on was that chat's (the review of 84b94a1a65c, S2). */
    chat = 0;
  }
  WritePin pin;
  try {
    pin = inherit_write_pin();
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  Deferred *self = PyObject_GC_New(Deferred, &deferred_type);
  if (self == nullptr) {
    return nullptr;
  }
  Py_INCREF(function);
  self->function = function;
  self->chat = chat;
  std::construct_at(&self->pin, std::move(pin));
  PyObject_GC_Track((PyObject *)self);
  return (PyObject *)self;
}

PyObject *defer_for(PyObject *function, const int chat)
{
  PyObject *deferred = defer(function);
  if (deferred != nullptr && Py_TYPE(deferred) == &deferred_type && deferred != function) {
    ((Deferred *)deferred)->chat = chat;
  }
  return deferred;
}

int deferred_type_ready()
{
  deferred_type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
  deferred_type.tp_doc = "A callable an agent script left for later: it runs confined.";
  deferred_type.tp_call = deferred_call;
  deferred_type.tp_traverse = deferred_traverse;
  deferred_type.tp_clear = deferred_clear;
  deferred_type.tp_dealloc = deferred_dealloc;
  deferred_type.tp_richcompare = deferred_richcompare;
  deferred_type.tp_hash = deferred_hash;
  deferred_type.tp_repr = deferred_repr;
  return PyType_Ready(&deferred_type);
}

/** \} */

}  // namespace blender::angelo_guard
