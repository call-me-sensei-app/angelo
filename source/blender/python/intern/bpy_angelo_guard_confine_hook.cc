/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's audit hook (PEP 578), a C callback registered before Python starts
 * (doc/angelo/script_confinement.rst). Until the first agent script it returns after one comparison; afterwards
 * every event it judges (files, programs, native code, the network, introspection, thread starts) is refused on a
 * confined thread, and code made or run there becomes agent code.
 */

#include <Python.h>

#include <atomic>
#include <cstring>
#include <optional>
#include <string>
#include <vector>
#include <string_view>

#include "bpy_angelo_guard_confine_hook_events.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_strict.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_winpath.hh"
#ifdef WITH_USD_LAZY_DLOPEN
#  include "usd_confined_resolver.hh"
#endif

namespace blender::angelo_guard {

static bool generic_name(PyObject *name)
{
  for (const char *text : {"<string>", "<unknown>", "<stdin>", "<expression>", "<frozen>", "<fstring>"}) {
    if (PyUnicode_CompareWithASCIIString(name, text) == 0) {
      return true;
    }
  }
  return false;
}

bool trusted_name(PyObject *name)
{
  const char *text = PyUnicode_AsUTF8(name);
  if (text == nullptr) {
    PyErr_Clear();
    return false;
  }
  return folders().trusted(text);
}

static int on_exec(PyObject *args)
{
  PyObject *code = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  if (code == nullptr || !PyCode_Check(code) || busy) {
    return 0;
  }
  PyCodeObject *object = (PyCodeObject *)code;
  if (region_seeded && confined_now() && !agent_code(object) && installed_body(object)) {
    /* An installed module's top level, in a region after the script put its own code into installed modules: a
     * top level could call what it chose. Every import reaches here (an import statement, `importlib`, a loader
     * called directly); the import system removes the module again. */
    return refuse_seeded_import();
  }
  busy = true;
  if (depth == 0 && PyUnicode_Check(object->co_filename) &&
      PyUnicode_CompareWithASCIIString(object->co_filename, MARK) == 0 && !frames_confined())
  {
    /* An agent script run by plain `exec`, not `run_confined` (the executor was rebound): confined until the next
     * `run_confined` ends, failing closed. */
    armed.store(true);
    pending = true;
  }
  else if (armed.load(std::memory_order_relaxed) && !agent_code(object) && confined_now() &&
           !trusted_name(object->co_filename) && installed_import_globals() == nullptr)
  {
    /* (Code an installed import makes as it loads afresh, unseeded, is its own definition: `@dataclass`'s and
     * `namedtuple`'s generated methods, journal.cc.) */
    if (!taint(code)) {
      busy = false;
      return refuse(GUARD, "exec"); /* Its tree could not all be made agent code: refused, not run unconfined. */
    }
  }
  busy = false;
  return 0;
}

static int on_compile(PyObject *args)
{
  PyObject *name = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
  if (name == nullptr || !PyUnicode_Check(name) || busy || generic_name(name)) {
    return 0;
  }
  busy = true;
  if (confined_now() && !trusted_name(name) && installed_import_globals() == nullptr) {
    taint_name(name);
  }
  busy = false;
  return 0;
}

/* -------------------------------------------------------------------- */
/** \name Code a script wrote, loaded by Angelo itself
 *
 * Code Angelo loads from a file a confined thread wrote (or renamed, linked, or made the folder of), or from tool
 * output, is the agent's whoever imports it: a script can steer a later import of Angelo's to such a file through
 * data it leaves (`sys.path`, `sys.path_importer_cache`, `sys.meta_path` entries), so the load itself is judged.
 * Python reads every module's source or bytecode, and every zip archive it imports from, through `io.open_code`
 * (the hook below); native extensions arrive through the `import` event. Unconfined, such a load is refused: the
 * import fails rather than run the script's code as Angelo's. A confined thread loads its own files as before (its
 * code is confined).
 * \{ */

static PyObject *open_code_hook(PyObject *path, void * /*user_data*/)
{
  static PyObject *io_open = nullptr;
  if (io_open == nullptr) {
    PyObject *io = PyImport_ImportModule("_io");
    io_open = io ? PyObject_GetAttrString(io, "open") : nullptr;
    Py_XDECREF(io);
    if (io_open == nullptr) {
      return nullptr;
    }
  }
  if (armed.load(std::memory_order_relaxed) && PyUnicode_Check(path) && !confined_now()) {
    const char *text = PyUnicode_AsUTF8(path);
    if (text != nullptr && folders().agent_made(text)) {
      refuse(GUARD, text);
      return nullptr;
    }
    PyErr_Clear();
  }
  return PyObject_CallFunction(io_open, "Os", path, "rb");
}

void install_open_code_hook()
{
  if (PyFile_SetOpenCodeHook(open_code_hook, nullptr) != 0) {
    PyErr_Clear(); /* Another embedder's hook: doc/angelo/script_confinement.rst lists it. */
  }
}

/** An extension module (or a library `ctypes` loads) Angelo itself loads from a file a script wrote: refused. */
static int agent_native_load(const char *event, PyObject *args)
{
  const bool import = strcmp(event, "import") == 0;
  if (!import && strcmp(event, "ctypes.dlopen") != 0) {
    return 0;
  }
  PyObject *file = PyTuple_GET_SIZE(args) > (import ? 1 : 0) ? PyTuple_GET_ITEM(args, import ? 1 : 0) : nullptr;
  if (file == nullptr || !PyUnicode_Check(file)) {
    return 0;
  }
  const char *text = PyUnicode_AsUTF8(file);
  if (text == nullptr) {
    PyErr_Clear();
    return 0;
  }
  return folders().agent_made(text) ? refuse(NATIVE, text) : 0;
}

/** \} */

/** Whether an `import` event names a module of the sub-interpreter family (INTERPRETER_MODULES, native.hh) by full
 * name, last component or file: a third-party `_interpolate` is not one (the re-read of c1f066be23f, NIT-1), an alias
 * `x._interpreters` is (the re-read of f3b1e5f, MUST-1). Creation itself is checked too, in any context
 * (pipeline_install.cc `hooked`, wrap.cc `guarded_imp`): `_imp.create_dynamic` / `create_builtin` with an alias spec
 * raises no `import` event. */
static bool interpreters_module(PyObject *args)
{
  const std::string name = import_arg(args, 0);
  const std::string file = import_arg(args, 1);
  return !name.empty() && module_is_one_of(name, file, extension_origin(file), INTERPRETER_MODULES);
}

#ifdef WITH_USD_LAZY_DLOPEN
static void maybe_prepare_usd_bridge_on_import(PyObject *args)
{
  static std::atomic<bool> prepared{false};
  if (prepared.load(std::memory_order_acquire)) {
    return;
  }
  PyObject *mod = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  if (mod == nullptr || !PyUnicode_Check(mod)) {
    return;
  }
  const char *name = PyUnicode_AsUTF8(mod);
  if (name == nullptr) {
    PyErr_Clear();
    return;
  }
  if (strcmp(name, "pxr") == 0 || strncmp(name, "pxr.", 4) == 0) {
    /* Release the GIL while dlopen'ing libangelo_usd_bridge.dylib and registering
     * BlenderConfinedResolver so concurrent threads importing `pxr` cannot invert GIL <-> dlopen /
     * call_once locks. */
    Py_BEGIN_ALLOW_THREADS
    io::usd::confined_resolver_prepare_bridge();
    Py_END_ALLOW_THREADS
    prepared.store(true, std::memory_order_release);
  }
}
#endif

int hook(const char *event, PyObject *args, void * /*user_data*/)
{
  /* The code watcher and the taint set belong to the main interpreter; a sub-interpreter's code is in neither. Once
   * any other interpreter exists, every hot path asks, at 2.0.0's cost, rather than resting on the import refusal of
   * `_interpreters` alone (BREAKIT break-it-confine-count-14a2d702b19 SHOULD-3). A taint raised in another
   * interpreter would put that interpreter's code pointers in the process-wide set, where no watcher of theirs
   * removes them; an address the main interpreter reuses then reads as agent code (fails closed). Three ways in, each
   * enough alone:
   * - with Strict script protection on, any event raised in another interpreter: one call per event against the main
   *   interpreter, cached at the first event (the main interpreter's own start: the hook is installed before Python
   *   starts); off, that call is not made (Ruling 17: it was measurable on macOS), and an interpreter made by
   *   already-loaded native code that detaches its thread state first, or a family module made outside `_imp` by
   *   already-loaded native code (ctypes, C), is not seen (doc: "Known limits in 2.1.0");
   * - `cpython.PyInterpreterState_New` (Py_NewInterpreter, PyInterpreterState_New): before the new one runs;
   * - any import of the `_interpreters` family, in any context: `_interpreters.create()` raises no event of its own
   *   (it detaches the thread state first: the perf re-read of 6a573ad, MUST-1), and unconfined code that loaded it
   *   leaves it in `sys.modules`, where a script reaches it without importing.
   * By default the other two cover every known route: `_interpreters` needs an import, and Py_NewInterpreter /
   * PyInterpreterState_New raise the creation event from C or ctypes. */
  /* Per-event work, read as one word (`hook_event_work`, intern.hh): zero by default, so the usual event pays one
   * relaxed load. Nonzero while Strict is on (the interpreter compare) or while some thread has an installed-bytes
   * mark (cleared at its thread's next event, as before). */
  if (hook_event_work.load(std::memory_order_relaxed) != 0) {
    if (angelo_strict_script_protection()) {
      static std::atomic<PyInterpreterState *> main_interpreter{nullptr};
      PyInterpreterState *interpreter = PyInterpreterState_Get();
      PyInterpreterState *main = main_interpreter.load(std::memory_order_relaxed);
      if (main == nullptr) {
        main = PyInterpreterState_Main();
        main_interpreter.store(main, std::memory_order_relaxed);
      }
      if (interpreter != main) {
        confine_ask_always();
      }
    }
    /* A verification lasts at most until the thread's next event. */
    if (installed_bytes_verified) {
      installed_bytes_verified = false;
    }
  }
  if (event[0] == 'c' && strcmp(event, "cpython.PyInterpreterState_New") == 0) {
    confine_ask_always();
  }
  if (event[0] == 'i' && strcmp(event, "import") == 0) {
    if (interpreters_module(args)) {
      confine_ask_always();
    }
#ifdef WITH_USD_LAZY_DLOPEN
    maybe_prepare_usd_bridge_on_import(args);
#endif
  }
  if (event[0] == 'e' && strcmp(event, "exec") == 0) {
    return on_exec(args);
  }
  if (!armed.load(std::memory_order_relaxed) || busy) {
    return 0;
  }
  if (event[0] == 's' && (strcmp(event, "sys.unraisablehook") == 0 || strcmp(event, "sys.excepthook") == 0)) {
    /* The interpreter about to call a hook in `sys` (callbacks.cc): Angelo's own runs instead when the script set
     * it and the caller isn't confined. Not busy: Angelo's hook is judged like any of its code. */
    return callback_refused(event, args);
  }
  if (event[0] == 'c' && strcmp(event, "compile") == 0) {
    busy = true;
    const int refused = confined_now() ? provenance_compile(args) : 0;
    busy = false;
    return refused != 0 ? refused : on_compile(args);
  }
  if ((event[0] == 'c' && strcmp(event, "code.__new__") == 0) ||
      (event[0] == 'm' && strncmp(event, "marshal.load", 12) == 0))
  {
    busy = true;
    int result = 0;
    if (confined_now()) {
      result = event[0] == 'c' ? provenance_code_new(args) : provenance_marshal(event, args);
    }
    busy = false;
    return result;
  }
  if (!handled_first_char(event)) {
    return 0; /* No name in `events()` or `FAMILY_PREFIXES` starts with this character: nothing below would match. */
  }
  const auto &table = events();
  const auto found = table.find(std::string_view(event));
  std::optional<Event> entry;
  if (found != table.end()) {
    entry = found->second;
  }
  else if (const std::optional<Kind> kind = family(event)) {
    entry = Event{*kind};
  }
  if (!entry) {
    return 0;
  }
  busy = true;
  int result = 0;
  if (entry->kind == Kind::Thread) {
    trace_hooks_know();
    trace_hooks_put_back(); /* Every new thread runs Angelo's own tracer and profiler (trace_hooks.cc). */
    callbacks_thread_starting(args); /* Its uncaught exception goes through C (callbacks.cc). */
  }
  if (confined_now()) {
    result = judge(event, *entry, args);
  }
  else if (entry->kind == Kind::Guard) {
    result = trace_hook_refused(event); /* A new thread's `sys.settrace` from `threading` (trace_hooks.cc). */
  }
  else if (entry->kind == Kind::Import || entry->kind == Kind::Native) {
    result = agent_native_load(event, args);
  }
  else if (entry->kind == Kind::Signal) {
    result = signal_refused(event, args, false); /* Outside a script too: targets from Python state are checked. */
  }
  busy = false;
  return result;
}

}  // namespace blender::angelo_guard
