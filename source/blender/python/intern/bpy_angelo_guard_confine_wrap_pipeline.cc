/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Path-level gates for the pipeline libraries (USD, OpenImageIO, OpenVDB, MaterialX, OpenColorIO, OpenEXR,
 * OpenTimelineIO, OSL queries, Audaspace, Mantaflow; doc/angelo/script_confinement_pipeline.rst): their file entry
 * points (bpy_angelo_guard_confine_pipeline_table.cc) judged like `open`, so a confined script uses them on its own
 * files and is refused private ones.
 *
 * A gate goes in when its library's extension module is made, whoever imports it and however (an `import`, an
 * `importlib.import_module`, which raises no audit event for the module itself, or Angelo before any script):
 * `_imp.create_dynamic`/`exec_dynamic` and their builtin twins are wrapped on top of the confinement's own wrappers,
 * and modules already loaded are gated at install. The originals stay in C.
 *
 * USD's own I/O (composition, Blender's importer and exporter) goes through the confined resolver
 * (io/usd/usd_confined_resolver.hh), judged here by `usd_judge`, from any thread.
 */

#include <Python.h>

#include <atomic>
#include <cstddef>
#include <initializer_list>
#include <cstring>
#include <deque>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"
#include "bpy_angelo_guard_confine_record.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

#ifdef WITH_USD
#  include "usd_confined_resolver.hh"
#endif

namespace blender::angelo_guard {

/** Whether USD's primary resolver is the confined one (set at install). Without it, USD is refused to scripts. */
bool usd_confined = false;

/* -------------------------------------------------------------------- */
/** \name Judging paths
 * \{ */

thread_local const char *pending_refusal = nullptr;

int judge_text(const std::string &path, bool write, const char *what)
{
  if (path.empty()) {
    return 0;
  }
  if (names_a_url(path.c_str())) { /* A native reader would open it with no audit event (names_a_url). */
    pending_refusal = NETWORK;
    return refuse(NETWORK, what);
  }
  const char *reason = path_refusal_reason(
      folders().judge(path, write, -1, false, Change::Content, PathUse::Script, WriteIntent::NonExecutable));
  if (!reason) {
    return 0;
  }
  pending_refusal = reason;
  return refuse(reason, what);
}

static bool absolute(const std::string &path)
{
  return !path.empty() && (path[0] == '/' || path[0] == '\\' || (path.size() > 1 && path[1] == ':'));
}

int judge_search(const std::string &name, const std::vector<std::string> &folders, const char *what)
{
  if (judge_text(name, false, what) != 0) {
    return -1;
  }
  if (name.empty() || absolute(name)) {
    return 0;
  }
  for (const std::string &folder : folders) {
    if (!folder.empty() && judge_text(folder + "/" + name, false, what) != 0) {
      return -1;
    }
  }
  return 0;
}

PyObject *gate_argument(PyObject *args, PyObject *kwargs, Py_ssize_t shift, const Arg &arg)
{
  if (arg.position >= 0 && arg.position + shift < PyTuple_GET_SIZE(args)) {
    return PyTuple_GET_ITEM(args, arg.position + shift);
  }
  if (kwargs != nullptr && arg.keyword != nullptr) {
    PyObject *value = PyDict_GetItemString(kwargs, arg.keyword);
    return value;
  }
  return nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name The gate: a callable that binds like a function
 * \{ */

struct GateObject {
  PyObject_HEAD
  Gate *gate;
};

PyTypeObject gate_type = {PyVarObject_HEAD_INIT(nullptr, 0)};

static PyObject *call_original(Gate &gate, PyObject *args, PyObject *kwargs)
{
  if (gate.kind == Kind::ClassMethod) {
    /* Bound to the class it is called on, as the class method would be. */
    PyObject *cls = PyTuple_GET_ITEM(args, 0);
    descrgetfunc get = Py_TYPE(gate.raw)->tp_descr_get;
    PyObject *bound = get ? get(gate.raw, nullptr, cls) : Py_NewRef(gate.raw);
    PyObject *rest = bound ? PyTuple_GetSlice(args, 1, PyTuple_GET_SIZE(args)) : nullptr;
    PyObject *result = rest ? PyObject_Call(bound, rest, kwargs) : nullptr;
    Py_XDECREF(rest);
    Py_XDECREF(bound);
    return result;
  }
  return PyObject_Call(gate.original, args, kwargs);
}

/* The method gates running on this thread, with their objects: a backstop (class gates are builtin functions, which
 * pybind11 never takes for a Python override: pipeline_entries.cc). A method called back for the same object while
 * it runs raises, never recursing (review-ocio-judge-r4-6c9ecaaf7f6, MUST-2); functions may nest freely. */
static thread_local std::vector<std::pair<const Gate *, PyObject *>> running;

static PyObject *call_once(Gate &gate, PyObject *args, PyObject *kwargs)
{
  const bool method = (gate.kind == Kind::Method || gate.kind == Kind::Init) && PyTuple_GET_SIZE(args) > 0;
  PyObject *self = method ? PyTuple_GET_ITEM(args, 0) : nullptr;
  for (const auto &[outer, object] : running) {
    if (self != nullptr && outer == &gate && object == self) {
      PyErr_Format(PyExc_RuntimeError, "%s.%s has no implementation for this object (its binding called itself)",
                   self ? Py_TYPE(self)->tp_name : gate.module, gate.name);
      return nullptr;
    }
  }
  if (native_stack_check() < 0) {
    return nullptr;
  }
  running.emplace_back(&gate, self);
  PyObject *result = call_original(gate, args, kwargs);
  running.pop_back();
  return result;
}

PyObject *gate_call(Gate &gate, PyObject *args, PyObject *kwargs)
{
  if (!confined_now()) {
    PyObject *short_circuit = nullptr;
    if (oiio_io_before(gate, args, kwargs, &short_circuit)) {
      return short_circuit;
    }
    PyObject *result = call_once(gate, args, kwargs);
    oiio_io_after(gate, args, result);
    return result;
  }
#ifdef WITH_USD
  if (gate.module != nullptr && strncmp(gate.module, "pxr.", 4) == 0) {
    static std::atomic<bool> usd_verified{false};
    if (!usd_verified.load(std::memory_order_acquire)) {
      bool active = false;
      Py_BEGIN_ALLOW_THREADS
      active = io::usd::confined_resolver_active();
      Py_END_ALLOW_THREADS
      usd_confined = active;
      usd_verified.store(true, std::memory_order_release);
    }
    if (!usd_confined) {
      refuse(NATIVE, gate.name);
      return nullptr;
    }
  }
#endif
  PyObject *call_args = Py_NewRef(args);
  PyObject *call_kwargs = Py_XNewRef(kwargs);
  const char *outer_refusal = pending_refusal;
  pending_refusal = nullptr;
  if (gate_check(gate, &call_args, &call_kwargs) != 0) {
    /* Judging failed, with its own exception: a refusal keeps its marker, any other error (an allocation, an
     * insertion) the outer one; the library-refusal recovery below is for dispatch only. */
    if (!PyErr_ExceptionMatches(script_confined_type)) {
      pending_refusal = outer_refusal;
    }
    Py_DECREF(call_args);
    Py_XDECREF(call_kwargs);
    return nullptr;
  }
  pending_refusal = nullptr; /* One a script's own callback caught while its arguments were judged isn't the call's:
                              * the marker from here on is the library's, refused inside it (dispatch). */
  PyObject *short_circuit = nullptr;
  if (oiio_io_before(gate, call_args, call_kwargs, &short_circuit)) {
    pending_refusal = outer_refusal;
    Py_DECREF(call_args);
    Py_XDECREF(call_kwargs);
    return short_circuit;
  }
  PyObject *result = call_once(gate, call_args, call_kwargs);
  oiio_io_after(gate, call_args, result);
  if (result == nullptr && pending_refusal == nullptr &&
      (gate.special == Special::OcioProcessor || gate.special == Special::OcioSetCurrent))
  {
    ocio_missing_refusal(gate);
  }
  if (result == nullptr && pending_refusal != nullptr && !PyErr_ExceptionMatches(script_confined_type)) {
    /* Refused inside the library (a LUT through OpenColorIO's proxy, an XInclude through MaterialX), which raised
     * its own exception around ours: the refusal is the confinement's. */
    PyErr_Clear();
    refuse(pending_refusal, gate.name);
  }
  if (result != nullptr && pending_refusal != nullptr) {
    /* Refused inside the library, which went on without what was refused: the call was steered at a refused file,
     * so it is refused as a whole (never a result made around a refusal). */
    Py_CLEAR(result);
    refuse(pending_refusal, gate.name);
  }
  pending_refusal = result == nullptr ? pending_refusal : outer_refusal;
  Py_DECREF(call_args);
  Py_XDECREF(call_kwargs);
  return result;
}

static PyObject *gate_object_call(PyObject *self, PyObject *args, PyObject *kwargs)
{
  return gate_call(*((GateObject *)self)->gate, args, kwargs);
}

static PyObject *gate_object_get(PyObject *self, PyObject *instance, PyObject * /*type*/)
{
  if (instance == nullptr || instance == Py_None) {
    return Py_NewRef(self);
  }
  return PyMethod_New(self, instance);
}

static void gate_object_dealloc(PyObject *self)
{
  Py_TYPE(self)->tp_free(self);
}

/** The original's description, read through the gate so `help()` and a package's re-export (`Tf.PrepareModule`)
 * see the function they expect: only these names, never the original itself (a setter's `__func__`, a bound
 * method's `__self__`: review-ocio-judge-r4-6c9ecaaf7f6, SHOULD-1). */
static bool described(PyObject *name)
{
  for (const char *shown : {"__doc__", "__name__", "__qualname__", "__module__", "__text_signature__"}) {
    if (PyUnicode_Check(name) && PyUnicode_CompareWithASCIIString(name, shown) == 0) {
      return true;
    }
  }
  return false;
}

static PyObject *gate_object_getattr(PyObject *self, PyObject *name)
{
  PyObject *found = PyObject_GenericGetAttr(self, name);
  const Gate &gate = *((GateObject *)self)->gate;
  if (found == nullptr && gate.original != nullptr && described(name) &&
      PyErr_ExceptionMatches(PyExc_AttributeError))
  {
    PyErr_Clear();
    found = PyObject_GetAttr(gate.original, name);
  }
  return found;
}

static PyObject *gate_object_repr(PyObject *self)
{
  const Gate &gate = *((GateObject *)self)->gate;
  return PyUnicode_FromFormat("<gated %s.%s>", gate.owner ? gate.owner : gate.module, gate.name);
}

int gate_type_ready()
{
  if (gate_type.tp_flags & Py_TPFLAGS_READY) {
    return 0;
  }
  gate_type.tp_name = "_angelo_guard.PipelineGate";
  gate_type.tp_basicsize = sizeof(GateObject);
  gate_type.tp_flags = Py_TPFLAGS_DEFAULT;
  gate_type.tp_call = gate_object_call;
  gate_type.tp_descr_get = gate_object_get;
  gate_type.tp_dealloc = gate_object_dealloc;
  gate_type.tp_repr = gate_object_repr;
  gate_type.tp_getattro = gate_object_getattr;
  gate_type.tp_doc = "A pipeline library's file entry point, judged by the agent-script confinement.";
  return PyType_Ready(&gate_type);
}

PyObject *gate_object_new(Gate &gate)
{
  GateObject *object = PyObject_New(GateObject, &gate_type);
  if (object != nullptr) {
    object->gate = &gate;
  }
  return (PyObject *)object;
}

/** Whether a class dict entry is a gate already (directly, or inside a static or class method). */
bool gated(PyObject *raw)
{
  if (raw == nullptr) {
    return false;
  }
  if (Py_TYPE(raw) == &gate_type) {
    return true;
  }
  if (Py_TYPE(raw) == &PyStaticMethod_Type || Py_TYPE(raw) == &PyClassMethod_Type) {
    PyObject *function = PyObject_GetAttrString(raw, "__func__");
    const bool inner = function != nullptr && Py_TYPE(function) == &gate_type;
    Py_XDECREF(function);
    PyErr_Clear();
    return inner || gated_entry(raw);
  }
  return gated_entry(raw) || special_entry(raw);
}

/** \} */

const char *usd_judge(const char *path, bool write)
{
  /* Composition runs on USD's worker threads, which hold no GIL and no region of their own: while any confined
   * region runs, every asset USD touches is judged. */
  if (active_regions.load(std::memory_order_relaxed) == 0) {
    return nullptr;
  }
  if (names_a_url(path)) {
    return NETWORK; /* USD's resolver would fetch it natively (names_a_url). */
  }
  return path_refusal_reason(
      folders().judge(path, write, -1, false, Change::Content, PathUse::ScriptWorker, WriteIntent::NonExecutable));
}

#ifdef WITH_USD
/** USD without the confined resolver (io/usd/usd_confined_resolver.hh `confined_resolver_refusal`): while any
 * confined region runs, as `usd_judge` judges, no USD entry point is a script's. */
static const char *usd_unavailable()
{
  return (!usd_confined || !io::usd::confined_resolver_ok()) &&
                 active_regions.load(std::memory_order_relaxed) > 0 ?
             NATIVE :
             nullptr;
}
#endif

void install_pipeline_entries()
{
  if (gate_type_ready() != 0) {
    PyErr_Clear();
    pipeline_install_failed("pipeline", "", "gate type"); /* Nothing below installed: no confined run starts. */
    return;
  }
#ifdef WITH_USD
  io::usd::confined_resolver_set_judge(usd_judge, usd_unavailable);
  /* If pxr was already imported before confinement installed, activate BlenderConfinedResolver
   * immediately; otherwise defer USD's PlugRegistry/ArGetUnderlyingResolver() scan (and lazy
   * bridge dlopen on Unix) until first USD/Hydra/pxr use. */
  PyObject *sys_modules = PyImport_GetModuleDict();
  if (sys_modules != nullptr && PyDict_GetItemString(sys_modules, "pxr") != nullptr) {
    usd_confined = io::usd::confined_resolver_active();
  }
  else {
    usd_confined = io::usd::confined_resolver_prepare_lazy();
  }
#endif
  special_prepare();
  install_hooks();
  gate_loaded_modules();
  seal_loaded_ctypes(); /* `_ctypes` loaded already, under any name (bpy_angelo_guard_confine_ctypes.cc). */
}

/** \} */

}  // namespace blender::angelo_guard
