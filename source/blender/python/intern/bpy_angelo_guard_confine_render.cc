/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The render engines' internals (`_cycles`, `_bpy_hydra`; doc/angelo/script_confinement.rst, "Native code"). Their
 * session and engine functions expect the order their own engines call them in: on a confined thread each is reached
 * only from inside Blender's own call (`bpy_class_call`) into the method a class registered outside any script had
 * for that RNA method when it was registered, with no agent code between that invocation and the call.
 *
 * - Registration outside a script records weak references to the Python functions the class holds for its RNA type's
 *   registrable callbacks (up its RNA chain), by name (RNA finds a method by its name on the class), for that
 *   registration: nothing is kept alive by them; RNA dropping the registration (unregistered, replaced, freed) drops
 *   them, and registering again replaces them. A dispatch is in
 *   phase only when the callable Blender calls for a method is that recorded function: a class attribute changed
 *   later, or a function of another phase put in its place, is not.
 * - A session or engine is used only from a callback dispatched to the render engine it belongs to
 *   (`BPY_angelo_guard_render_owner_ok`, called by the backends). Which internals each step calls is the stock
 *   engines' code (script_confinement.rst, "What is not covered").
 * - Cycles' denoise and merge, which write through a temporary file beside the path they are given, are closed to
 *   confined threads whoever calls them. Its maketx, reached through Cycles' own code, is past this gate: where it
 *   writes is the writers' rule (bpy_angelo_guard_confine_wrap_cycles.cc).
 * - An entry notes the dispatch and the frame that was running when Blender called in; the walk from the top of the
 *   stack must end exactly at the invoked method's own frame, directly above that one, with no agent frame on the
 *   way (another activation of the same code higher up never stands in for it).
 * - Every class a confined script registers is the script's while it lives, from before RNA publishes it (a mark
 *   RNA refuses the class with goes again; a weak reference, its own callback: the mark goes only once the class is
 *   gone; when no weak reference can be made, a strong one keeps the mark). A
 *   script's class's whole dispatch, from making its instance to converting its result, and everything called inside
 *   it, never reaches the internals, inside the script or after it: such an engine renders nothing rather than
 *   calling them out of order.
 * - Always open: the device and system queries, the debug flags, releasing a session or engine, and the destruction
 *   counters.
 * - Each renderer this build has is gated in its own compiled definition (`CCL_python_module_def`,
 *   `BPyHydra_module_def`); a module registered under its name from any other definition fails the install closed.
 *
 * Bookkeeping runs only while it can matter: a thread may be confined, or a script's class lives. The residual (an
 * add-on the person installed calling the internals out of order outside any script) is upstream's robustness.
 */

#include <Python.h>

#include <atomic>
#include <cstring>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "BLI_fileops.hh"

#include "RNA_access.hh"
#include "RNA_types.hh"


#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_defs.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

#ifdef WITH_CYCLES
#  include "CCL_api.h"
#endif

#ifdef WITH_HYDRA
namespace blender {
void *BPyHydra_module_def(); /* render/hydra/python.cc */
}
#endif

namespace blender::angelo_guard {

namespace {

/** Functions open to any caller: no session or engine, only its release, or a count. */
const char *const OPEN[] = {"available_devices",
                            "system_info",
                            "get_device_types",
                            "debug_flags_update",
                            "debug_flags_reset",
                            "free",
                            "engine_free",
                            "sessions_destroyed",
                            "engines_destroyed"};

/** The renderers this build has, with the definition each module is made from. */
struct Renderer {
  const char *name;
  void *(*definition)();
};
const Renderer RENDERERS[] = {
#ifdef WITH_CYCLES
    {"_cycles", CCL_python_module_def},
#endif
#ifdef WITH_HYDRA
    {"_bpy_hydra", BPyHydra_module_def},
#endif
    {nullptr, nullptr}};

/** A class's mark, kept until the class is gone: its weak reference (ours), or the class itself held strongly when no
 * weak reference could be made. Changed and read with the GIL. */
struct Mark {
  PyObject *held = nullptr;
  bool strong = false;
  bool published = false; /* RNA registered the class (a script's mark then stays for the class's life). */
};
/** Classes a confined script registered. */
std::map<PyObject *, Mark> script_classes;
/** Classes registered outside any script, with weak references to their Python functions by callback name as
 * registered (no function is kept alive by this, and dropping one runs no Python). */
std::map<PyObject *, std::pair<Mark, std::map<std::string, PyObject *>>> stock_classes;

void release_stock(std::pair<Mark, std::map<std::string, PyObject *>> &found);

/** The name of the capsule that tells a mark's callback which class it was made for (compared by address). */
const char MARK_CAPSULE[] = "_angelo_guard.class_mark";

/** A weak reference's callback, given the class it names (its `self`): the class's marks go once it is gone. */
PyObject *class_freed(PyObject *self, PyObject *reference)
{
  PyObject *alive = nullptr;
  if (PyWeakref_GetRef(reference, &alive) != 0 || alive != nullptr) {
    Py_XDECREF(alive);
    PyErr_Clear();
    Py_RETURN_NONE; /* Its class lives: a call by anything else changes nothing. */
  }
  /* The class's address, in a capsule only `mark_of` makes (never a number turned into a pointer). */
  PyObject *type = static_cast<PyObject *>(PyCapsule_GetPointer(self, MARK_CAPSULE));
  PyErr_Clear();
  if (const auto found = script_classes.find(type);
      found != script_classes.end() && found->second.held == reference)
  {
    script_classes.erase(found);
    Py_DECREF(reference);
  }
  if (const auto found = stock_classes.find(type);
      found != stock_classes.end() && found->second.first.held == reference)
  {
    auto record = std::move(found->second);
    stock_classes.erase(found);
    release_stock(record);
  }
  Py_RETURN_NONE;
}

PyMethodDef class_freed_definition = {"angelo_class_freed", class_freed, METH_O, nullptr};

/** A mark for `type`: a weak reference whose callback knows the class, else the class held. */
Mark mark_of(PyObject *type)
{
  PyObject *self = PyCapsule_New(type, MARK_CAPSULE, nullptr);
  PyObject *callback = self ? PyCFunction_NewEx(&class_freed_definition, self, nullptr) : nullptr;
  Py_XDECREF(self);
  PyObject *reference = callback ? PyWeakref_NewRef(type, callback) : nullptr;
  Py_XDECREF(callback); /* The reference holds it. */
  PyErr_Clear();
  if (reference != nullptr) {
    return Mark{reference, false};
  }
  return Mark{Py_NewRef(type), true}; /* Kept for the process: the mark never goes before its class. */
}

/** Blender's calls into a registered class's methods on this thread, innermost last. */
struct Entry {
  PyObject *type;        /* Borrowed: the class Blender dispatched to. */
  PyObject *callable;    /* Borrowed: what Blender calls, alive while the call runs. */
  const char *method;    /* The RNA method (its phase): a static RNA string. */
  const void *owner;     /* The native struct Blender dispatched to (a render engine's `RenderEngine`). */
  PyFrameObject *caller; /* Borrowed: the frame running when Blender called in (on the stack throughout), or null. */
};
thread_local std::vector<Entry> entries;
/** How many dispatches into a script's class this thread is inside (`class_dispatch_*`). */
thread_local int script_dispatches = 0;
/** The render engine a confined call the gate let through may use (`render_before` to `render_after`); null: the
 * call is not confined, nothing to check. */
thread_local struct {
  bool confined = false;
  const void *owner = nullptr;
} admitted;

std::atomic<long> refusals{0}; /* For the suites (`render_internals_refused`). */
/** Each gated definition's module (for the refusal's detail). Written at install only. */
std::map<const PyMethodDef *, const char *> module_of;

bool open_name(const char *name)
{
  for (const char *open : OPEN) {
    if (strcmp(open, name) == 0) {
      return true;
    }
  }
  return false;
}

/** The code of the invoked method, when the callable is the function its class had for `method` when it was
 * registered outside a script, and not agent code; else null. Reads fields only: runs no Python. */
PyCodeObject *phase_code(const Entry &entry)
{
  PyObject *function = entry.callable;
  if (function != nullptr && PyMethod_Check(function)) {
    function = PyMethod_GET_FUNCTION(function);
  }
  if (function == nullptr || !PyFunction_Check(function) || entry.method == nullptr) {
    return nullptr;
  }
  const auto stock = stock_classes.find(entry.type);
  if (stock == stock_classes.end()) {
    return nullptr;
  }
  const auto recorded = stock->second.second.find(entry.method);
  if (recorded == stock->second.second.end()) {
    return nullptr;
  }
  PyObject *alive = nullptr;
  const bool same = PyWeakref_GetRef(recorded->second, &alive) == 1 && alive == function; /* Runs no Python. */
  Py_XDECREF(alive); /* `function` is held by the call: never the last reference. */
  PyErr_Clear();
  if (!same) {
    return nullptr;
  }
  PyCodeObject *code = (PyCodeObject *)PyFunction_GET_CODE(function);
  return agent_code(code) ? nullptr : code;
}

/** Whether the frames from the top of this thread's stack down to `caller` (excluded; null: the bottom) hold no agent
 * code, and the last of them, directly above `caller`, runs `invoked`: the invocation Blender entered. */
bool clean_down_to(PyFrameObject *caller, PyCodeObject *invoked)
{
  PyFrameObject *frame = PyEval_GetFrame() ? (PyFrameObject *)Py_NewRef(PyEval_GetFrame()) : nullptr;
  PyCodeObject *last = nullptr;
  bool clean = true;
  while (frame != nullptr && frame != caller) {
    PyCodeObject *code = PyFrame_GetCode(frame);
    clean = clean && !agent_code(code);
    Py_XDECREF(last);
    last = code; /* Kept: the deepest one walked so far. */
    PyFrameObject *back = PyFrame_GetBack(frame);
    Py_DECREF(frame);
    frame = back;
  }
  const bool reached = caller == nullptr ? frame == nullptr : frame == caller;
  Py_XDECREF(frame);
  const bool entered = last == invoked;
  Py_XDECREF(last);
  return clean && reached && entered;
}

/** The refusal, naming the function and why: "<module>.<function>: <why>". */
int refused(const PyMethodDef *def, const char *why)
{
  refusals++;
  const auto module = module_of.find(def);
  const std::string what = std::string(module != module_of.end() ? module->second : "") +
                           (module != module_of.end() ? "." : "") + def->ml_name + ": " + why;
  return refuse(NATIVE, what.c_str());
}

/** Internals that write files natively by replacing a temporary file beside the path they are given (Cycles'
 * standalone denoise and merge): closed to confined threads whoever calls them, until the writers' rule binds the
 * temporary file and the destination entry Cycles actually writes (script_confinement.rst, "Native code"). */
bool closed_file_entry(const PyMethodDef *def)
{
  const auto module = module_of.find(def);
  return module != module_of.end() && strcmp(module->second, "_cycles") == 0 &&
         (strcmp(def->ml_name, "denoise") == 0 || strcmp(def->ml_name, "merge") == 0);
}

int render_before(const PyMethodDef *def, PyObject * /*first*/, DefToken *token)
{
  /* This call's own token keeps the decision of any call it is nested in, restored when it ends. */
  *token = DefToken{true, uintptr_t(admitted.owner), 0, admitted.confined};
  if (script_dispatches > 0) {
    return refused(def,
                   "a render engine's internal, called here from inside a class an agent script registered, which "
                   "never reaches it");
  }
  if (!confined_now()) {
    admitted.confined = false;
    return 0; /* Outside scripts: as in stock Blender. */
  }
  PyCodeObject *code = entries.empty() ? nullptr : phase_code(entries.back());
  if (code == nullptr || !clean_down_to(entries.back().caller, code)) {
    return refused(def,
                   "a render engine's internal: only its own engine calls it, during a render or bake Blender runs "
                   "(a script renders with bpy.ops.render.render)");
  }
  if (closed_file_entry(def)) {
    return refused(def,
                   "Cycles' standalone file writer (denoise, merge), which writes through a temporary file beside the "
                   "path it is given: not available to agent scripts");
  }
  admitted.confined = true; /* The backend checks what it uses against this owner (no second confinement test). */
  admitted.owner = entries.back().owner;
  return 0;
}

void render_after(const PyMethodDef * /*def*/, PyObject * /*first*/, PyObject * /*result*/, const DefToken *token)
{
  /* Back to the decision of the call this one was nested in (none: not confined). */
  admitted.confined = token != nullptr && token->held && token->confined;
  admitted.owner = token != nullptr && token->held ? reinterpret_cast<const void *>(token->number) : nullptr;
}

const DefPolicy RENDER_POLICY = {render_before, render_after};

/** Weak references to the Python functions `type` holds for `srna`'s registrable callbacks (what Blender dispatches by
 * name), nearest in its MRO first. Other attributes are never a phase's callable, so none is kept. */
std::map<std::string, PyObject *> functions_of(PyTypeObject *type, const StructRNA *srna)
{
  std::map<std::string, PyObject *> found;
  PyObject *mro = type->tp_mro;
  /* The callbacks are defined on the registrable base (`RenderEngine`, `Operator`...), not on the class's own type:
   * every type up the RNA chain, as registration validates them. */
  std::vector<const char *> names;
  for (StructRNA *base = const_cast<StructRNA *>(srna); base != nullptr; base = RNA_struct_base(base)) {
    for (const std::unique_ptr<FunctionRNA> &link : RNA_struct_type_functions(base)) {
      FunctionRNA *func = link.get();
      if (RNA_function_flag(func) & FUNC_REGISTER) {
        names.push_back(RNA_function_identifier(func));
      }
    }
  }
  for (const char *name : names) {
    if (found.count(name) != 0) {
      continue; /* A derived type's callback of the same name came first. */
    }
    for (Py_ssize_t i = 0; mro != nullptr && i < PyTuple_GET_SIZE(mro); i++) {
      PyObject *names = ((PyTypeObject *)PyTuple_GET_ITEM(mro, i))->tp_dict;
      /* An exact dict read with a str key: runs no Python. */
      PyObject *value = names != nullptr && PyDict_CheckExact(names) ? PyDict_GetItemString(names, name) : nullptr;
      if (value != nullptr) {
        PyObject *weak = PyFunction_Check(value) ? PyWeakref_NewRef(value, nullptr) : nullptr;
        if (weak != nullptr) {
          found.emplace(name, weak); /* One that can't be referred to weakly is never admitted (fails closed). */
        }
        break; /* The nearest definition is what Blender finds; anything else is no phase's function. */
      }
    }
  }
  PyErr_Clear();
  return found;
}

/** Drops `found`'s recorded weak references and mark (the GIL held). A weak reference without a callback, or a mark's
 * (whose referent outlives it), runs no Python when dropped: no finalizer runs inside RNA's extension teardown. */
void release_stock(std::pair<Mark, std::map<std::string, PyObject *>> &found)
{
  for (auto &[name, weak] : found.second) {
    Py_DECREF(weak);
  }
  found.second.clear();
  Py_XDECREF(found.first.held);
  found.first.held = nullptr;
}

}  // namespace

PyObject *guard_render_internals_refused(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromLong(refusals.load());
}

void install_render_internals()
{
  for (const Renderer *renderer = RENDERERS; renderer->name != nullptr; renderer++) {
    PyModuleDef *definition = static_cast<PyModuleDef *>(renderer->definition());
    if (definition == nullptr || definition->m_methods == nullptr) {
      pipeline_install_failed(renderer->name, "", "methods"); /* No confined run starts. */
      continue;
    }
    for (PyMethodDef *each = definition->m_methods; each->ml_name != nullptr; each++) {
      if (open_name(each->ml_name)) {
        continue;
      }
      module_of[each] = renderer->name;
      if (!gate_method_def(each, &RENDER_POLICY)) {
        pipeline_install_failed(renderer->name, "", each->ml_name);
      }
    }
    /* A module already registered under that name must be the one made from this definition. */
    PyObject *name = PyUnicode_FromString(renderer->name);
    PyObject *loaded = name != nullptr ? PyImport_GetModule(name) : nullptr; /* New reference, or null. */
    Py_XDECREF(name);
    if (loaded != nullptr && (!PyModule_Check(loaded) || PyModule_GetDef(loaded) != definition)) {
      pipeline_install_failed(renderer->name, "", "module");
    }
    Py_XDECREF(loaded);
    PyErr_Clear();
  }
  PyErr_Clear();
}

}  // namespace blender::angelo_guard

namespace blender {

bool BPY_angelo_guard_class_registering(_object *py_class)
{
  using namespace angelo_guard;
  if (py_class == nullptr || !PyType_Check(py_class) || !confined_now() || script_classes.count(py_class) != 0) {
    return false;
  }
  script_classes.emplace(py_class, mark_of(py_class));
  PyErr_Clear();
  return true;
}

void BPY_angelo_guard_class_register_failed(_object *py_class, const bool marked)
{
  using namespace angelo_guard;
  if (!marked) {
    return;
  }
  /* Only this attempt's own claim goes: a class RNA published meanwhile (a nested registration) stays marked. */
  if (const auto found = script_classes.find(py_class);
      found != script_classes.end() && !found->second.published)
  {
    PyObject *held = found->second.held;
    script_classes.erase(found);
    Py_XDECREF(held); /* A weak reference dropped here never calls its callback. */
  }
}

void BPY_angelo_guard_class_registered(_object *py_class, const StructRNA *srna)
{
  using namespace angelo_guard;
  if (py_class == nullptr || srna == nullptr || !PyType_Check(py_class)) {
    return;
  }
  if (const auto found = script_classes.find(py_class); found != script_classes.end()) {
    found->second.published = true; /* A script's class, marked before RNA published it: the script's for life. */
    return;
  }
  if (confined_now()) {
    return;
  }
  /* This registration's callbacks, replacing any an earlier registration left. */
  auto record = std::make_pair(mark_of(py_class), functions_of((PyTypeObject *)py_class, srna));
  if (const auto found = stock_classes.find(py_class); found != stock_classes.end()) {
    auto old = std::move(found->second);
    found->second = std::move(record);
    release_stock(old);
  }
  else {
    stock_classes.emplace(py_class, std::move(record));
  }
  PyErr_Clear();
}

void BPY_angelo_guard_class_unregistered(_object *py_class)
{
  using namespace angelo_guard;
  if (const auto found = stock_classes.find(py_class); found != stock_classes.end()) {
    auto record = std::move(found->second);
    stock_classes.erase(found);
    release_stock(record); /* Its weak callback references and its class mark (a weak reference, or the class itself
                            * when none could be made, which the caller still holds): dropping them runs no Python. */
  }
}

bool BPY_angelo_guard_render_owner_ok(const RenderEngine *owner)
{
  using namespace angelo_guard;
  if (!admitted.confined) {
    return true; /* Outside scripts: as in stock Blender. */
  }
  /* The gate let this call through only inside a stock engine's callback: the render engine Blender dispatched that
   * callback to must own what it uses. */
  if (owner != nullptr && admitted.owner == owner) {
    return true;
  }
  refusals++;
  refuse(NATIVE,
         "a render engine's session or engine used from a callback of another render engine (each engine uses only "
         "its own)");
  return false;
}

bool BPY_angelo_guard_class_dispatch_begin(_object *py_class)
{
  using namespace angelo_guard;
  if (script_classes.empty() || script_classes.count(py_class) == 0) {
    return false;
  }
  script_dispatches++;
  return true;
}

void BPY_angelo_guard_class_dispatch_end(const bool began)
{
  if (began) {
    angelo_guard::script_dispatches--;
  }
}

bool BPY_angelo_guard_class_call_enter(_object *py_class,
                                       _object *callable,
                                       const char *method,
                                       const void *owner)
{
  using namespace angelo_guard;
  /* Noted only while it can matter: a thread may be confined. A call begun before has nothing to vouch for: a script
   * that starts inside it runs agent frames above it (refused). */
  if (!BLI_fileops_confine_possible()) {
    return false;
  }
  entries.push_back(Entry{py_class, callable, method, owner, PyEval_GetFrame()});
  return true;
}

void BPY_angelo_guard_class_call_leave(const bool entered)
{
  if (entered && !angelo_guard::entries.empty()) {
    angelo_guard::entries.pop_back();
  }
}

}  // namespace blender
