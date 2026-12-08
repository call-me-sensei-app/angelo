/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * A static type's gated `__init__` and `__new__` rows (doc/angelo/script_confinement_pipeline.rst): its slots point
 * at a trampoline that judges a confined call and calls the type's own slot with exactly what was judged, and the
 * type's own `__init__` wrapper descriptor calls that trampoline too, so no reference to the binding reaches it with
 * an argument the judge didn't see.
 */

#include <Python.h>

#include <cstdlib>
#include <cstring>
#include <map>
#include <set>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

/* -------------------------------------------------------------------- */
/** \name Static types' slots (`tp_init`, `tp_new`)
 * \{ */

static constexpr int SLOT_GATES = 8;
static Gate *slot_gates[SLOT_GATES];
static PyTypeObject *slot_types[SLOT_GATES]; /* The gated type each slot was installed on (its subclasses share it). */
static int slot_count = 0;

static PyObject *with_first(PyObject *first, PyObject *args)
{
  PyObject *full = PyTuple_New(PyTuple_GET_SIZE(args) + 1);
  if (full != nullptr) {
    PyTuple_SET_ITEM(full, 0, Py_NewRef(first));
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(args); i++) {
      PyTuple_SET_ITEM(full, i + 1, Py_NewRef(PyTuple_GET_ITEM(args, i)));
    }
  }
  return full;
}

/** A call's arguments as the slot gets them (new references): unconfined, the caller's; confined, what `gate_check`
 * judged and put in place of the script's objects (a path read once from an `os.PathLike`, folders as a plain list),
 * without the receiver. False (an exception set) when refused. The binding never reads the script's object again: a
 * second `__fspath__` could name another file, and a legacy binding handed a non-text path crashes the process. */
static bool slot_judged(
    Gate &gate, PyObject *first, PyObject *args, PyObject *kwargs, PyObject **call_args, PyObject **call_kwargs)
{
  *call_kwargs = Py_XNewRef(kwargs);
  if (!confined_now()) {
    *call_args = Py_NewRef(args);
    return true;
  }
  PyObject *full = with_first(first, args);
  *call_args = nullptr;
  /* This call's refusal marker, as `gate_call` keeps it: cleared for the judging, the outer one back when it passes,
   * kept when it refuses (a library that swallows or wraps the refusal must still end refused). */
  const char *outer_refusal = pending_refusal;
  pending_refusal = nullptr;
  if (full != nullptr && gate_check(gate, &full, call_kwargs) == 0) {
    if (PyTuple_GET_SIZE(full) >= 1 && PyTuple_GET_ITEM(full, 0) == first) {
      *call_args = PyTuple_GetSlice(full, 1, PyTuple_GET_SIZE(full));
    }
    else { /* The receiver is never judged or replaced: anything else is refused, never called. */
      PyErr_Format(PyExc_RuntimeError, "%s.%s: its arguments could not be judged", gate.module, gate.name);
    }
  }
  Py_XDECREF(full);
  if (*call_args == nullptr) {
    Py_CLEAR(*call_kwargs);
    if (!PyErr_ExceptionMatches(script_confined_type)) {
      pending_refusal = outer_refusal; /* An ordinary error (an allocation): the outer marker stays, as gate_call's. */
    }
    return false;
  }
  pending_refusal = outer_refusal;
  return true;
}

template<int I> static int init_trampoline(PyObject *self, PyObject *args, PyObject *kwargs)
{
  Gate &gate = *slot_gates[I];
  PyObject *call_args, *call_kwargs;
  if (!slot_judged(gate, self, args, kwargs, &call_args, &call_kwargs)) {
    return -1;
  }
  const int result = ((initproc)gate.slot)(self, call_args, call_kwargs);
  Py_DECREF(call_args);
  Py_XDECREF(call_kwargs);
  return result;
}

/* Bindings whose own code frees an object for their own layout, whatever its type: an object of a garbage-collected
 * subclass (a Python class adds the collector's header) is freed with the wrong allocator, which corrupts the heap.
 * The bundled legacy OpenEXR's (the private slot cases check each under Python's -X dev allocator checks, and fail
 * once an OpenEXR update fixes it). A binding that allocates and frees through the actual subtype is not one, nor is
 * one that can't be subclassed (audaspace's Sound). */
static const char *const UNFREEABLE_SUBCLASSES[][2] = {{"OpenEXR", "InputFile"}, {"OpenEXR", "OutputFile"}};

/** Whether making an object of `type` through `base`'s own `tp_new` leaves it to be freed with the wrong allocator: a
 * heap type, garbage-collected, below a base that isn't and is a binding known to free for its own layout (by the
 * table row the slot was installed for, `gate`: its module and class, never the type's own name text). */
static bool unfreeable_subclass(PyTypeObject *type, PyTypeObject *base, const Gate &gate)
{
  if (type == base || base == nullptr || !PyType_HasFeature(type, Py_TPFLAGS_HEAPTYPE) ||
      !PyType_HasFeature(type, Py_TPFLAGS_HAVE_GC) || PyType_HasFeature(base, Py_TPFLAGS_HAVE_GC))
  {
    return false;
  }
  for (const auto &binding : UNFREEABLE_SUBCLASSES) {
    if (gate.owner != nullptr && strcmp(gate.module, binding[0]) == 0 && strcmp(gate.owner, binding[1]) == 0) {
      return true;
    }
  }
  return false;
}

template<int I> static PyObject *new_trampoline(PyTypeObject *type, PyObject *args, PyObject *kwargs)
{
  Gate &gate = *slot_gates[I];
  if (confined_now() && unfreeable_subclass(type, slot_types[I], gate)) {
    refuse(LIBRARY_SUBCLASS, gate.name); /* Refused before the library makes it: freeing it would crash the app. */
    return nullptr;
  }
  PyObject *call_args, *call_kwargs;
  if (!slot_judged(gate, (PyObject *)type, args, kwargs, &call_args, &call_kwargs)) {
    return nullptr;
  }
  PyObject *result = ((newfunc)gate.slot)(type, call_args, call_kwargs);
  Py_DECREF(call_args);
  Py_XDECREF(call_kwargs);
  return result;
}

template<int... I> struct Trampolines {
  static constexpr initproc inits[] = {init_trampoline<I>...};
  static constexpr newfunc news[] = {new_trampoline<I>...};
};
using SlotTrampolines = Trampolines<0, 1, 2, 3, 4, 5, 6, 7>;

/** `type`'s own `__init__` (a wrapper descriptor made when the type was readied) calls the init it was made with,
 * whoever holds it (`Type.__init__(obj, path)`, a subclass's `super().__init__`): the one to change from `original` to
 * the trampoline, found before anything is changed (`*own`, a new reference, null when it has none or another). Its
 * dict is walked, never looked up: only exact `str` keys are compared (a lookup could compare against a key of a
 * custom type, running Python between the choice of targets and the writes). */
static void own_init(PyTypeObject *type, void *original, PyWrapperDescrObject **own)
{
  *own = nullptr;
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (type->tp_dict != nullptr && PyDict_Next(type->tp_dict, &position, &key, &value)) {
    if (PyUnicode_CheckExact(key) && PyUnicode_EqualToUTF8(key, "__init__")) {
      if (Py_TYPE(value) == &PyWrapperDescr_Type && ((PyWrapperDescrObject *)value)->d_wrapped == original) {
        *own = (PyWrapperDescrObject *)Py_NewRef(value);
      }
      return;
    }
  }
}

/** Every subclass readied before the gate went in copied the slot it inherited: `found` gets each descendant, at any
 * depth, once (a strong reference each), walked with the base type's own `__subclasses__` (never one a script set on
 * a metaclass), before anything is changed. False (nothing to change, an exception cleared) when any listing can't
 * be read: the slot is then not installed, so a retry never takes the base's trampoline as proof. */
static bool collect_descendants(PyTypeObject *type, std::vector<PyObject *> &found)
{
  PyObject *own = PyType_GetDict(&PyType_Type); /* A static builtin type's tp_dict is null since 3.12. */
  PyObject *listing = own ? PyDict_GetItemString(own, "__subclasses__") : nullptr; /* Borrowed. */
  if (listing != nullptr) {
    Py_INCREF(listing);
  }
  Py_XDECREF(own);
  bool complete = listing != nullptr;
  std::set<PyObject *> seen{(PyObject *)type};
  std::vector<PyObject *> pending{(PyObject *)type};
  while (complete && !pending.empty()) {
    PyObject *next = pending.back();
    pending.pop_back();
    PyObject *subclasses = PyObject_CallOneArg(listing, next);
    complete = subclasses != nullptr && PyList_CheckExact(subclasses);
    for (Py_ssize_t i = 0; complete && i < PyList_GET_SIZE(subclasses); i++) {
      PyObject *subclass = PyList_GET_ITEM(subclasses, i);
      if (PyType_Check(subclass) && seen.insert(subclass).second) {
        found.push_back(Py_NewRef(subclass));
        pending.push_back(subclass); /* Held by `found`. */
      }
    }
    Py_XDECREF(subclasses);
  }
  Py_XDECREF(listing);
  if (!complete) {
    for (PyObject *subclass : found) {
      Py_DECREF(subclass);
    }
    found.clear();
  }
  PyErr_Clear();
  return complete;
}

/** A slot install that can't complete: the confinement's failure path (no confined run while a callable is left open,
 * `pipeline_install_failed`). */
static bool slot_failed(const Gate &gate)
{
  return pipeline_install_failed(gate.module, gate.owner ? gate.owner : "", gate.name);
}

/* -------------------------------------------------------------------- */
/** \name The overflow slot: a type the pool has no room for
 * \{ */

/* A gated type the pool has no trampoline left for, with its original slot: an overflow slot refuses every confined
 * construction (its arguments can't be judged without a trampoline of its own) and calls the original otherwise, so
 * the type is never open to a confined caller, whenever one reaches it (a region already running when a host thread
 * imported the module included). Its descendants that inherited the original get the overflow slot too, and find the
 * original through their MRO. */
struct Overflow {
  const Gate *gate;
  void *original;
};
static std::map<PyTypeObject *, Overflow> overflows[2]; /* [0]: tp_new, [1]: tp_init. Types held for the process. */

/** The pool's size: SLOT_GATES, or fewer when `ANGELO_GUARD_SLOT_POOL` says so (a diagnostic: it can only shrink the
 * pool, so more types take the overflow slot, which refuses more; never fewer). Read once, at the first install. */
static int slot_pool()
{
  static const int pool = []() {
    const char *text = getenv("ANGELO_GUARD_SLOT_POOL");
    char *end = nullptr;
    const long asked = text != nullptr ? strtol(text, &end, 10) : SLOT_GATES;
    return text != nullptr && end != text && *end == '\0' && asked >= 0 && asked < SLOT_GATES ? int(asked) :
                                                                                               SLOT_GATES;
  }();
  return pool;
}

/** The overflow entry for `type` (its own, or the nearest in its MRO that has one), or null. */
static const Overflow *overflow_of(PyTypeObject *type, bool init)
{
  PyObject *mro = type->tp_mro;
  for (Py_ssize_t i = 0; mro != nullptr && PyTuple_Check(mro) && i < PyTuple_GET_SIZE(mro); i++) {
    const auto found = overflows[init].find((PyTypeObject *)PyTuple_GET_ITEM(mro, i));
    if (found != overflows[init].end()) {
      return &found->second;
    }
  }
  return nullptr;
}

static int overflow_init(PyObject *self, PyObject *args, PyObject *kwargs)
{
  const Overflow *entry = overflow_of(Py_TYPE(self), true);
  if (entry == nullptr || confined_now()) {
    return refuse(COLOR_UNCHECKED, entry ? entry->gate->name : "__init__");
  }
  return ((initproc)entry->original)(self, args, kwargs);
}

static PyObject *overflow_new(PyTypeObject *type, PyObject *args, PyObject *kwargs)
{
  const Overflow *entry = overflow_of(type, false);
  if (entry == nullptr || confined_now()) {
    return (refuse(COLOR_UNCHECKED, entry ? entry->gate->name : "__new__"), nullptr);
  }
  return ((newfunc)entry->original)(type, args, kwargs);
}

/** \} */

bool install_slot(Gate &gate, PyTypeObject *type)
{
  const bool init = gate.kind == Kind::Init;
  void *current = init ? (void *)type->tp_init : (void *)type->tp_new;
  for (int i = 0; i < slot_count; i++) {
    if (current == (init ? (void *)SlotTrampolines::inits[i] : (void *)SlotTrampolines::news[i])) {
      return true; /* Gated already (and its descendants with it: installed only once they were all found). */
    }
  }
  if (current == (init ? (void *)overflow_init : (void *)overflow_new)) {
    return true; /* Refused to confined callers already (the overflow slot). */
  }
  if (current == nullptr) {
    return false; /* No slot of its own to gate. */
  }
  const bool pooled = slot_count < slot_pool();
  void *overflow = init ? (void *)overflow_init : (void *)overflow_new;
  /* Prepared before anything changes: the descendants still holding the original (an override stays) and each type's
   * own `__init__` descriptor to change. Unreadable: the row fails, and the type itself still takes the overflow slot
   * (pure C, no Python), so a confined caller already running can't reach the original. */
  std::vector<PyObject *> descendants;
  if (!collect_descendants(type, descendants)) {
    overflows[init][(PyTypeObject *)Py_NewRef((PyObject *)type)] = Overflow{&gate, current};
    if (init) {
      type->tp_init = (initproc)overflow;
    }
    else {
      type->tp_new = (newfunc)overflow;
    }
    PyType_Modified(type);
    return slot_failed(gate);
  }
  std::vector<PyTypeObject *> targets{type};
  for (PyObject *each : descendants) {
    PyTypeObject *subclass = (PyTypeObject *)each;
    if ((init ? (void *)subclass->tp_init : (void *)subclass->tp_new) == current) {
      targets.push_back(subclass);
    }
  }
  std::vector<PyWrapperDescrObject *> descriptors; /* Each a strong reference, released after the writes. */
  for (PyTypeObject *target : targets) {
    PyWrapperDescrObject *own = nullptr;
    if (init) {
      own_init(target, current, &own);
    }
    if (own != nullptr) {
      descriptors.push_back(own);
    }
  }
  auto release = [&]() {
    for (PyWrapperDescrObject *own : descriptors) {
      Py_DECREF((PyObject *)own);
    }
    for (PyObject *each : descendants) {
      Py_DECREF(each);
    }
  };
  /* No Python ran since the targets were chosen; each still holds the original, or the row fails with nothing
   * changed (never a later override overwritten from a stale choice). */
  for (PyTypeObject *target : targets) {
    if ((init ? (void *)target->tp_init : (void *)target->tp_new) != current) {
      release();
      return slot_failed(gate);
    }
  }
  /* Committed with no Python run from the walk to the last write: the pool entry (or the overflow entry when the
   * pool is full), every slot, every descriptor. */
  void *trampoline = overflow;
  if (pooled) {
    const int index = slot_count++;
    slot_gates[index] = &gate;
    slot_types[index] = type;
    trampoline = init ? (void *)SlotTrampolines::inits[index] : (void *)SlotTrampolines::news[index];
  }
  else {
    overflows[init][(PyTypeObject *)Py_NewRef((PyObject *)type)] = Overflow{&gate, current};
  }
  gate.slot = current;
  for (PyTypeObject *target : targets) {
    if (init) {
      target->tp_init = (initproc)trampoline;
    }
    else {
      target->tp_new = (newfunc)trampoline; /* `__new__`'s wrapper reads `tp_new` on every call. */
    }
  }
  for (PyWrapperDescrObject *own : descriptors) {
    own->d_wrapped = trampoline;
  }
  for (PyTypeObject *target : targets) {
    PyType_Modified(target);
  }
  /* Then the bookkeeping that may run Python (a module's `__getattr__`, a metaclass): every slot is gated by now. */
  note_install_site(gate.module); /* The module that defines it: never made again while confined. */
  for (size_t i = 1; i < targets.size(); i++) {
    note_wrapped_owner((PyObject *)targets[i]); /* Changed in place: its module is never made again while confined. */
  }
  release();
  PyErr_Clear();
  return true;
}

/** \} */

}  // namespace blender::angelo_guard
