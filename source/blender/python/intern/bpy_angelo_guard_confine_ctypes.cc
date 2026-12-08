/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * `_ctypes` closed to confined threads (doc/angelo/script_confinement.rst, "Native code"). The audit events cover
 * ctypes' loads and lookups only, so the contract is kept on the objects and definitions themselves. A confined thread
 * may describe ctypes types (define them, their size, alignment and pointer and array types) and nothing else: it
 * makes no ctypes object, calls no foreign function and reads or writes no memory through a ctypes object, whoever
 * made the object (the script, Angelo or a library, before or during the script):
 *
 * - type slots of each base type and every subclass that copied them (making and initializing an object, a call, an
 *   item, a truth test, a value's repr, a field, the buffer export), and the wrapper descriptors that call them;
 * - every function of the `_ctypes` module and every method and property of its types, changed where they are
 *   defined (bpy_angelo_guard_confine_defs.hh), so objects made from them earlier go through the gate too; the
 *   definitions ctypes attaches to classes it makes later (a character array's `value`, a pointer-like simple type's
 *   `from_param`) are found from probe classes made here and gated the same way;
 * - except what only describes types (`TYPE_ONLY`).
 *
 * Installed for `_ctypes` modules loaded before the confinement and whenever another is made (pipeline_install.cc's
 * `_imp` hook), before any of its objects reach a script. Unconfined threads run the originals: one thread-local test
 * per ctypes operation. Anything that can't be found or gated fails every confined run closed
 * (`pipeline_install_failed`), and the module is not counted as sealed.
 */

#include <Python.h>

#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_defs.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

static const char *const CTYPES_WHAT = "ctypes: a foreign function call or native memory";

/** A diagnostic (`ANGELO_GUARD_CTYPES_TRACE` set, read once): each refusal also prints the Python frames that asked,
 * innermost first, to the standard error stream, to find Angelo's own code that reaches ctypes while a script runs.
 * It refuses exactly as without it. */
static void trace_refusal()
{
  static const bool tracing = getenv("ANGELO_GUARD_CTYPES_TRACE") != nullptr;
  if (!tracing) {
    return;
  }
  fprintf(stderr, "angelo-guard: ctypes refused to a confined thread, from:\n");
  PyFrameObject *frame = PyEval_GetFrame() ? (PyFrameObject *)Py_NewRef(PyEval_GetFrame()) : nullptr;
  for (int depth = 0; frame != nullptr && depth < 24; depth++) {
    PyCodeObject *code = PyFrame_GetCode(frame);
    const char *file = PyUnicode_Check(code->co_filename) ? PyUnicode_AsUTF8(code->co_filename) : nullptr;
    const char *name = PyUnicode_Check(code->co_name) ? PyUnicode_AsUTF8(code->co_name) : nullptr;
    fprintf(stderr, "  %s:%d %s\n", file ? file : "?", PyFrame_GetLineNumber(frame), name ? name : "?");
    Py_DECREF(code);
    PyFrameObject *back = PyFrame_GetBack(frame);
    Py_DECREF(frame);
    frame = back;
  }
  Py_XDECREF(frame);
  PyErr_Clear();
}

static bool refused_now()
{
  if (!confined_now()) {
    return false;
  }
  trace_refusal();
  refuse(NATIVE, CTYPES_WHAT);
  return true;
}

static bool failed(const char *name)
{
  return pipeline_install_failed("_ctypes", "", name);
}

/* -------------------------------------------------------------------- */
/** \name Type slots
 * \{ */

enum SlotKind {
  CALL,
  REPR,
  SQ_ITEM,
  SQ_ASS_ITEM,
  MP_SUBSCRIPT,
  MP_ASS_SUBSCRIPT,
  GET_BUFFER,
  DESCR_GET,
  DESCR_SET,
  NB_BOOL,
  TP_INIT,
  TP_NEW,
  SLOT_KINDS
};

/** Per kind, the base type each original was taken from (held for the process) and the original. A subclass finds
 * its own through its MRO. */
static std::map<PyTypeObject *, void *> slot_originals[SLOT_KINDS];

/** The last type each kind resolved, with its version tag: a hot loop over one type asks the MRO once. A tag is never
 * given to two types (CPython counts them up), so a freed type's address reused by another misses; 0 (no tag) is
 * never cached. Read and written with the GIL. */
struct OriginalSeen {
  PyTypeObject *type = nullptr;
  unsigned int tag = 0;
  void *original = nullptr;
};
static OriginalSeen originals_seen[SLOT_KINDS];

static void *original_by_mro(PyTypeObject *type, const SlotKind kind);

static void *original_of(PyTypeObject *type, const SlotKind kind)
{
  if (PyInterpreterState_Get() != PyInterpreterState_Main()) {
    return original_by_mro(type, kind); /* Type tags are each interpreter's own: the cache is the main one's. */
  }
  OriginalSeen &seen = originals_seen[kind];
  if (seen.type == type && seen.tag != 0 && seen.tag == type->tp_version_tag) {
    return seen.original;
  }
  void *original = original_by_mro(type, kind);
  if (original != nullptr && type->tp_version_tag != 0) {
    seen = OriginalSeen{type, type->tp_version_tag, original};
  }
  return original;
}

static void *original_by_mro(PyTypeObject *type, const SlotKind kind)
{
  PyObject *mro = type->tp_mro;
  for (Py_ssize_t i = 0; mro != nullptr && PyTuple_Check(mro) && i < PyTuple_GET_SIZE(mro); i++) {
    const auto found = slot_originals[kind].find((PyTypeObject *)PyTuple_GET_ITEM(mro, i));
    if (found != slot_originals[kind].end()) {
      return found->second;
    }
  }
  const auto own = slot_originals[kind].find(type); /* A type with no MRO yet (being made). */
  return own != slot_originals[kind].end() ? own->second : nullptr;
}

static void lost()
{
  PyErr_SetString(PyExc_SystemError, "ctypes: the operation's original was not found");
}

static PyObject *gated_call(PyObject *self, PyObject *args, PyObject *kwargs)
{
  if (refused_now()) {
    return nullptr;
  }
  const ternaryfunc original = (ternaryfunc)original_of(Py_TYPE(self), CALL);
  return original ? original(self, args, kwargs) : (lost(), nullptr);
}

static PyObject *gated_repr(PyObject *self)
{
  if (refused_now()) {
    return nullptr;
  }
  const reprfunc original = (reprfunc)original_of(Py_TYPE(self), REPR);
  return original ? original(self) : (lost(), nullptr);
}

static PyObject *gated_sq_item(PyObject *self, Py_ssize_t index)
{
  if (refused_now()) {
    return nullptr;
  }
  const ssizeargfunc original = (ssizeargfunc)original_of(Py_TYPE(self), SQ_ITEM);
  return original ? original(self, index) : (lost(), nullptr);
}

static int gated_sq_ass_item(PyObject *self, Py_ssize_t index, PyObject *value)
{
  if (refused_now()) {
    return -1;
  }
  const ssizeobjargproc original = (ssizeobjargproc)original_of(Py_TYPE(self), SQ_ASS_ITEM);
  return original ? original(self, index, value) : (lost(), -1);
}

static PyObject *gated_mp_subscript(PyObject *self, PyObject *key)
{
  if (refused_now()) {
    return nullptr;
  }
  const binaryfunc original = (binaryfunc)original_of(Py_TYPE(self), MP_SUBSCRIPT);
  return original ? original(self, key) : (lost(), nullptr);
}

static int gated_mp_ass_subscript(PyObject *self, PyObject *key, PyObject *value)
{
  if (refused_now()) {
    return -1;
  }
  const objobjargproc original = (objobjargproc)original_of(Py_TYPE(self), MP_ASS_SUBSCRIPT);
  return original ? original(self, key, value) : (lost(), -1);
}

static int gated_get_buffer(PyObject *self, Py_buffer *view, int flags)
{
  if (refused_now()) {
    if (view != nullptr) {
      view->obj = nullptr; /* As a failed export leaves it (PEP 3118). */
    }
    return -1;
  }
  const getbufferproc original = (getbufferproc)original_of(Py_TYPE(self), GET_BUFFER);
  return original ? original(self, view, flags) : (lost(), -1);
}

/** A field read through its class (`Struct.field`, no instance) is the field itself: no memory is read. */
static PyObject *gated_descr_get(PyObject *descriptor, PyObject *instance, PyObject *type)
{
  if (instance != nullptr && instance != Py_None && refused_now()) {
    return nullptr;
  }
  const descrgetfunc original = (descrgetfunc)original_of(Py_TYPE(descriptor), DESCR_GET);
  return original ? original(descriptor, instance, type) : (lost(), nullptr);
}

static int gated_descr_set(PyObject *descriptor, PyObject *instance, PyObject *value)
{
  if (refused_now()) {
    return -1;
  }
  const descrsetfunc original = (descrsetfunc)original_of(Py_TYPE(descriptor), DESCR_SET);
  return original ? original(descriptor, instance, value) : (lost(), -1);
}

static int gated_bool(PyObject *self)
{
  if (refused_now()) {
    return -1;
  }
  const inquiry original = (inquiry)original_of(Py_TYPE(self), NB_BOOL);
  return original ? original(self) : (lost(), -1);
}

static int gated_init(PyObject *self, PyObject *args, PyObject *kwargs)
{
  if (refused_now()) {
    return -1;
  }
  const initproc original = (initproc)original_of(Py_TYPE(self), TP_INIT);
  return original ? original(self, args, kwargs) : (lost(), -1);
}

/** Making an object: the type made is the first argument (a subclass finds its base's original through its MRO). */
static PyObject *gated_new(PyTypeObject *type, PyObject *args, PyObject *kwargs)
{
  if (refused_now()) {
    return nullptr;
  }
  const newfunc original = (newfunc)original_of(type, TP_NEW);
  return original ? original(type, args, kwargs) : (lost(), nullptr);
}

static void *trampoline(const SlotKind kind)
{
  switch (kind) {
    case CALL:
      return (void *)gated_call;
    case REPR:
      return (void *)gated_repr;
    case SQ_ITEM:
      return (void *)gated_sq_item;
    case SQ_ASS_ITEM:
      return (void *)gated_sq_ass_item;
    case MP_SUBSCRIPT:
      return (void *)gated_mp_subscript;
    case MP_ASS_SUBSCRIPT:
      return (void *)gated_mp_ass_subscript;
    case GET_BUFFER:
      return (void *)gated_get_buffer;
    case DESCR_GET:
      return (void *)gated_descr_get;
    case DESCR_SET:
      return (void *)gated_descr_set;
    case NB_BOOL:
      return (void *)gated_bool;
    case TP_INIT:
      return (void *)gated_init;
    case TP_NEW:
      return (void *)gated_new;
    case SLOT_KINDS:
      break;
  }
  return nullptr;
}

/** Where `type` keeps the slot of `kind` (its own sub-structures: a heap type's), or null when it has none. */
static void **slot_ref(PyTypeObject *type, const SlotKind kind)
{
  switch (kind) {
    case CALL:
      return (void **)&type->tp_call;
    case REPR:
      return (void **)&type->tp_repr;
    case SQ_ITEM:
      return type->tp_as_sequence ? (void **)&type->tp_as_sequence->sq_item : nullptr;
    case SQ_ASS_ITEM:
      return type->tp_as_sequence ? (void **)&type->tp_as_sequence->sq_ass_item : nullptr;
    case MP_SUBSCRIPT:
      return type->tp_as_mapping ? (void **)&type->tp_as_mapping->mp_subscript : nullptr;
    case MP_ASS_SUBSCRIPT:
      return type->tp_as_mapping ? (void **)&type->tp_as_mapping->mp_ass_subscript : nullptr;
    case GET_BUFFER:
      return type->tp_as_buffer ? (void **)&type->tp_as_buffer->bf_getbuffer : nullptr;
    case DESCR_GET:
      return (void **)&type->tp_descr_get;
    case DESCR_SET:
      return (void **)&type->tp_descr_set;
    case NB_BOOL:
      return type->tp_as_number ? (void **)&type->tp_as_number->nb_bool : nullptr;
    case TP_INIT:
      return (void **)&type->tp_init;
    case TP_NEW:
      return (void **)&type->tp_new;
    case SLOT_KINDS:
      break;
  }
  return nullptr;
}

/** Every subclass of `type` at any depth (strong references), with `type`'s own `__subclasses__` (never one a
 * metaclass overrides). False when a listing can't be read. */
static bool descendants(PyTypeObject *type, std::vector<PyObject *> &found)
{
  PyObject *own = PyType_GetDict(&PyType_Type);
  PyObject *listing = own ? Py_XNewRef(PyDict_GetItemString(own, "__subclasses__")) : nullptr;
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
        pending.push_back(subclass);
      }
    }
    Py_XDECREF(subclasses);
  }
  Py_XDECREF(listing);
  PyErr_Clear();
  if (!complete) {
    for (PyObject *each : found) {
      Py_DECREF(each);
    }
    found.clear();
  }
  return complete;
}

/** Each slot of `kinds` that `base` has: gated on `base`, on every descendant that still holds the same original, and
 * in each one's wrapper descriptors that call it. Nothing runs Python between the walk and the last write. */
static bool gate_slots(PyTypeObject *base, const std::vector<SlotKind> &kinds)
{
  std::vector<PyObject *> below;
  if (!descendants(base, below)) {
    return false;
  }
  std::vector<PyTypeObject *> targets{base};
  for (PyObject *each : below) {
    targets.push_back((PyTypeObject *)each);
  }
  for (const SlotKind kind : kinds) {
    void **own = slot_ref(base, kind);
    if (own == nullptr || *own == nullptr || *own == trampoline(kind)) {
      continue; /* None to gate, or gated already (with its descendants). */
    }
    void *original = *own;
    void **parent = base->tp_base != nullptr ? slot_ref(base->tp_base, kind) : nullptr;
    if (parent != nullptr && *parent == original) {
      continue; /* Inherited: gated where it is defined (`object`'s repr is not ctypes'). */
    }
    if (slot_originals[kind].emplace(base, original).second) {
      Py_INCREF((PyObject *)base); /* Held for the process: subclasses find the original through it. */
    }
    for (PyTypeObject *target : targets) {
      void **ref = slot_ref(target, kind);
      if (ref != nullptr && *ref == original) {
        *ref = trampoline(kind);
      }
      PyObject *key, *value;
      Py_ssize_t position = 0;
      while (target->tp_dict != nullptr && PyDict_Next(target->tp_dict, &position, &key, &value)) {
        if (Py_TYPE(value) == &PyWrapperDescr_Type && ((PyWrapperDescrObject *)value)->d_wrapped == original) {
          ((PyWrapperDescrObject *)value)->d_wrapped = trampoline(kind);
        }
      }
    }
  }
  for (PyTypeObject *target : targets) {
    PyType_Modified(target);
  }
  for (PyObject *each : below) {
    Py_DECREF(each);
  }
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Definitions (functions, methods, properties)
 * \{ */

/** Names that only describe types: everything else in `_ctypes` (functions, methods, properties) refuses a confined
 * thread. */
static bool type_only(const char *name)
{
  static const char *const TYPE_ONLY[] = {
      /* Module functions. */
      "sizeof", "alignment", "POINTER", "_dyld_shared_cache_contains_path", "FormatError",
      /* Methods and properties of types and fields. */
      "__sizeof__", "__class_getitem__", "set_type", "offset", "size", "__dict__", "__weakref__",
  };
  for (const char *each : TYPE_ONLY) {
    if (strcmp(name, each) == 0) {
      return true;
    }
  }
  return false;
}

static int refused_before(const PyMethodDef * /*def*/, PyObject * /*first*/, DefToken * /*token*/)
{
  return refused_now() ? -1 : 0;
}

static int refused_self(PyObject * /*self*/)
{
  return refused_now() ? -1 : 0;
}

static const DefPolicy REFUSE_CONFINED = {refused_before, nullptr};

static bool gate_method(PyMethodDef *def)
{
  if (def == nullptr || def->ml_name == nullptr || type_only(def->ml_name)) {
    return true;
  }
  return gate_method_def(def, &REFUSE_CONFINED) || failed(def->ml_name);
}

static bool gate_getset(PyGetSetDef *def)
{
  if (def == nullptr || def->name == nullptr || type_only(def->name)) {
    return true;
  }
  return gate_getset_def(def, refused_self) || failed(def->name);
}

/** Every method and property `type` defines itself (inherited ones are gated where they are defined). */
static bool gate_type_dict(PyTypeObject *type)
{
  bool complete = type->tp_dict != nullptr;
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (type->tp_dict != nullptr && PyDict_Next(type->tp_dict, &position, &key, &value)) {
    if (Py_TYPE(value) == &PyMethodDescr_Type || Py_TYPE(value) == &PyClassMethodDescr_Type) {
      complete &= gate_method(((PyMethodDescrObject *)value)->d_method);
    }
    else if (Py_TYPE(value) == &PyGetSetDescr_Type) {
      complete &= gate_getset(((PyGetSetDescrObject *)value)->d_getset);
    }
  }
  PyType_Modified(type);
  return complete;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Installing
 * \{ */

/** Adds `type`, its bases and its metaclasses up to `object` and `type`, once each. */
static void add_type(std::vector<PyTypeObject *> &types, std::set<PyTypeObject *> &seen, PyTypeObject *type)
{
  std::vector<PyTypeObject *> pending{type, Py_TYPE(type)};
  while (!pending.empty()) {
    PyTypeObject *next = pending.back();
    pending.pop_back();
    if (next == nullptr || !seen.insert(next).second) {
      continue;
    }
    types.push_back(next);
    pending.push_back(Py_TYPE(next));
    for (Py_ssize_t i = 0; next->tp_bases && i < PyTuple_GET_SIZE(next->tp_bases); i++) {
      pending.push_back((PyTypeObject *)PyTuple_GET_ITEM(next->tp_bases, i));
    }
  }
}

/** A class made here (C only: the metaclasses run no Python): `metaclass(name, (base,), {key: value})`. */
static PyObject *probe_class(PyObject *base, const char *name, const char *key, PyObject *value)
{
  if (base == nullptr || value == nullptr) {
    return nullptr;
  }
  return PyObject_CallFunction((PyObject *)Py_TYPE(base), "s(O){s:O}", name, base, key, value);
}

/** A definition ctypes attaches to each class of a kind it makes, as a probe of that kind must show it. */
struct Expected {
  const char *name;
  bool getset; /* A property (`PyGetSetDescr`); otherwise a class method (`PyClassMethodDescr`). */
};

/** A class made to read back the definitions ctypes gives its kind, and those it must have. */
struct Probe {
  PyObject *type;
  std::vector<Expected> expected;
};

/** What ctypes gives each probe of its own (CPython 3.13 `_ctypes`): the pointer-like simple types a `from_param`,
 * a character array `value` and `raw`, a wide character array `value`. */
static std::vector<Expected> expected_for_simple(const char *code)
{
  if (strcmp(code, "z") == 0 || strcmp(code, "Z") == 0 || strcmp(code, "P") == 0) {
    return {{"from_param", false}};
  }
  return {};
}

static std::vector<Expected> expected_for_array(const char *code)
{
  if (strcmp(code, "c") == 0) {
    return {{"value", true}, {"raw", true}};
  }
  return {{"value", true}};
}

/** `_ctypes`'s own types (those in the module, their bases and metaclasses) and the probes: the field type, a
 * character and a wide character array, and the simple types ctypes gives a `from_param` of their own. False when
 * one that every build has can't be made (`probes` holds what was made, to release). */
static bool ctypes_types(PyObject *module,
                         PyTypeObject *function_pointer,
                         std::vector<PyTypeObject *> &types,
                         std::vector<Probe> &probes)
{
  std::set<PyTypeObject *> seen{&PyBaseObject_Type, &PyType_Type};
  PyObject *names = PyModule_GetDict(module);
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (names != nullptr && PyDict_Next(names, &position, &key, &value)) {
    if (PyType_Check(value) && Py_TYPE(value) != &PyType_Type &&
        strncmp(((PyTypeObject *)value)->tp_name, "_ctypes.", 8) == 0)
    {
      add_type(types, seen, (PyTypeObject *)value);
    }
  }
  add_type(types, seen, function_pointer);
  PyObject *simple = names ? PyDict_GetItemString(names, "_SimpleCData") : nullptr;
  PyObject *structure = names ? PyDict_GetItemString(names, "Structure") : nullptr;
  const auto made = [&](PyObject *probe, std::vector<Expected> expected) {
    if (probe != nullptr) {
      probes.push_back(Probe{probe, std::move(expected)});
      add_type(types, seen, (PyTypeObject *)probe);
    }
    return probe;
  };
  bool complete = simple != nullptr && structure != nullptr;
  /* Simple types with their own `from_param` (pointer-like codes; `X` exists on Windows only). */
  PyObject *int_type = nullptr;
  for (const char *code : {"i", "c", "u", "z", "Z", "P", "X"}) {
    PyObject *text = PyUnicode_FromString(code);
    PyObject *probe = made(probe_class(simple, "_angelo_probe", "_type_", text), expected_for_simple(code));
    Py_XDECREF(text);
    if (probe == nullptr) {
      PyErr_Clear();
#ifdef _WIN32
      complete = false; /* Every code exists on Windows. */
#else
      complete &= strcmp(code, "X") == 0; /* `X` (BSTR) is Windows' only. */
#endif
      continue;
    }
    if (strcmp(code, "i") == 0) {
      int_type = probe;
    }
    if (strcmp(code, "c") == 0 || strcmp(code, "u") == 0) {
      /* An array of it: its class gets the character array properties. */
      PyObject *count = PyLong_FromLong(1);
      complete &= made(count ? PyNumber_Multiply(probe, count) : nullptr, expected_for_array(code)) != nullptr;
      Py_XDECREF(count);
    }
  }
  /* The field type: from a structure of one `int` field. */
  PyObject *fields = int_type ? Py_BuildValue("[(sO)]", "a", int_type) : nullptr;
  PyObject *with_field = made(probe_class(structure, "_angelo_probe", "_fields_", fields), {});
  Py_XDECREF(fields);
  PyObject *field = with_field ? PyDict_GetItemString(((PyTypeObject *)with_field)->tp_dict, "a") : nullptr;
  if (field != nullptr) {
    add_type(types, seen, Py_TYPE(field));
  }
  complete &= field != nullptr;
  PyErr_Clear();
  return complete;
}

static const std::vector<SlotKind> DATA_SLOTS = {CALL,
                                                 REPR,
                                                 SQ_ITEM,
                                                 SQ_ASS_ITEM,
                                                 MP_SUBSCRIPT,
                                                 MP_ASS_SUBSCRIPT,
                                                 GET_BUFFER,
                                                 DESCR_GET,
                                                 DESCR_SET,
                                                 NB_BOOL,
                                                 TP_INIT,
                                                 TP_NEW};

/** Whether `module` is a `_ctypes` module (by its function pointer type's own name, whatever name it was imported
 * under), and `*r_type` that type. */
static bool ctypes_module(PyObject *module, PyTypeObject **r_type)
{
  PyObject *names = PyModule_Check(module) ? PyModule_GetDict(module) : nullptr;
  PyObject *type = names ? PyDict_GetItemString(names, "CFuncPtr") : nullptr;
  if (type == nullptr || !PyType_Check(type) || strcmp(((PyTypeObject *)type)->tp_name, "_ctypes.CFuncPtr") != 0) {
    return false;
  }
  *r_type = (PyTypeObject *)type;
  return true;
}

static std::set<PyObject *> sealed_modules; /* Held for the process. */

void seal_ctypes(PyObject *module)
{
  PyTypeObject *function_pointer = nullptr;
  if (module == nullptr || !ctypes_module(module, &function_pointer) || sealed_modules.count(module) != 0) {
    return;
  }
  std::vector<PyTypeObject *> types;
  std::vector<Probe> probes;
  bool complete = ctypes_types(module, function_pointer, types, probes) || failed("_ctypes types");
  for (PyTypeObject *type : types) {
    if (type == &PyType_Type || type == &PyBaseObject_Type) {
      continue;
    }
    /* The metaclasses (types of types) make types, which stays open: only their methods are gated. */
    if (!PyType_IsSubtype(type, &PyType_Type)) {
      complete &= gate_slots(type, DATA_SLOTS) || failed(type->tp_name);
    }
    complete &= gate_type_dict(type) || failed(type->tp_name);
  }
  PyObject *names = PyModule_GetDict(module);
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (names != nullptr && PyDict_Next(names, &position, &key, &value)) {
    if (PyCFunction_Check(value) && PyCFunction_GET_SELF(value) == module) {
      complete &= gate_method(((PyCFunctionObject *)value)->m_ml);
    }
  }
  /* The definitions ctypes attaches to the classes it makes must be the gated ones, read back from the probes: each
   * expected one present, of its kind, and gated. */
  for (const Probe &probe : probes) {
    PyObject *names_of_probe = ((PyTypeObject *)probe.type)->tp_dict;
    for (const Expected &expected : probe.expected) {
      PyObject *found = names_of_probe ? PyDict_GetItemString(names_of_probe, expected.name) : nullptr;
      const void *definition = nullptr;
      if (found != nullptr && expected.getset && Py_TYPE(found) == &PyGetSetDescr_Type) {
        definition = ((PyGetSetDescrObject *)found)->d_getset;
      }
      else if (found != nullptr && !expected.getset && Py_TYPE(found) == &PyClassMethodDescr_Type) {
        definition = ((PyMethodDescrObject *)found)->d_method;
      }
      if (definition == nullptr || !def_gated(definition)) {
        complete = failed(expected.name);
      }
    }
  }
  for (const Probe &probe : probes) {
    Py_DECREF(probe.type);
  }
  if (complete) {
    sealed_modules.insert(Py_NewRef(module));
    note_install_site("_ctypes"); /* Changed in place: never made again by a confined thread. */
  }
  PyErr_Clear();
}

void seal_loaded_ctypes()
{
  PyObject *modules = PyDict_Copy(PyImport_GetModuleDict());
  if (modules == nullptr) {
    PyErr_Clear();
    failed("loaded modules"); /* Unlisted: no confined run starts. */
    return;
  }
  PyObject *key, *module;
  Py_ssize_t position = 0;
  while (PyDict_Next(modules, &position, &key, &module)) {
    seal_ctypes(module);
  }
  Py_DECREF(modules);
  PyErr_Clear();
}

PyObject *guard_ctypes_sealed(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromSsize_t(Py_ssize_t(sealed_modules.size()));
}

/** \} */

}  // namespace blender::angelo_guard
