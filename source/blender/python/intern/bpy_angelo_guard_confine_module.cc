/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Register the confinement's Python module and operator rules. */

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstring>
#include <iterator>
#include <mutex>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_wm_runtime.hh"

#include "BLI_fileops.hh"
#include "BLI_threads.hh"

#include "DNA_windowmanager_types.h"

#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_write_api.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_angelo_guard_file_rollback.hh"
#include "bpy_angelo_guard_rna.hh"
#include "bpy_angelo_guard_strict.hh"
#include "bpy_app_handlers.hh"

#include "WM_api.hh"
#include "WM_types.hh"
#include "wm_event_system.hh"

namespace blender::angelo_guard {

PyObject *guard_network_shares_refused(PyObject *self, PyObject *args);

/* The denied operators. */
static std::set<std::string> &denied_operators()
{
  static std::set<std::string> ids;
  return ids;
}
static std::mutex denied_lock;

/** `native_file_modules()`: the modules refused on import while confined (read-only; for the inventory). */
static PyObject *guard_native_file_modules(PyObject * /*self*/, PyObject * /*args*/)
{
  PyObject *result = PyTuple_New(Py_ssize_t(std::size(NATIVE_FILE_MODULES)));
  for (size_t i = 0; result != nullptr && i < std::size(NATIVE_FILE_MODULES); i++) {
    PyTuple_SET_ITEM(result, Py_ssize_t(i), PyUnicode_FromString(NATIVE_FILE_MODULES[i]));
  }
  return result;
}

/** `wrapped_modules()`: the modules whose functions Angelo replaced, which a confined thread never makes again, sorted
 * (read-only; for the inventory; bpy_angelo_guard_confine_wrap_owners.cc). */
static PyObject *sorted_names(std::vector<std::string> names);

static PyObject *guard_wrapped_modules(PyObject * /*self*/, PyObject * /*args*/)
{
  return sorted_names(wrapped_module_names());
}

/** `note_replaced_module(name)`: Angelo's own Python replaced something in module `name` (a class it rebound): noted
 * like a C install site, so a confined thread never makes that module again. Refused while confined. */
static PyObject *guard_note_replaced_module(PyObject * /*self*/, PyObject *name)
{
  if (refuse_if_confined("note_replaced_module")) {
    return nullptr;
  }
  const char *text = PyUnicode_Check(name) ? PyUnicode_AsUTF8(name) : nullptr;
  if (text == nullptr) {
    PyErr_SetString(PyExc_TypeError, "note_replaced_module(name): a module name");
    return nullptr;
  }
  note_install_site(text);
  Py_RETURN_NONE;
}

/** `install_site_modules()`: every module an install site imported to replace something in, sorted (read-only; the
 * test checks `wrapped_modules()` against it). */
static PyObject *guard_install_site_modules(PyObject * /*self*/, PyObject * /*args*/)
{
  return sorted_names(install_site_modules());
}

static PyObject *sorted_names(std::vector<std::string> names)
{
  std::sort(names.begin(), names.end());
  PyObject *result = PyTuple_New(Py_ssize_t(names.size()));
  for (size_t i = 0; result != nullptr && i < names.size(); i++) {
    PyObject *text = PyUnicode_FromString(names[i].c_str());
    if (text == nullptr) {
      Py_CLEAR(result);
      break;
    }
    PyTuple_SET_ITEM(result, Py_ssize_t(i), text);
  }
  return result;
}

/** `denied_operators()`: the operators a confined thread may never run, sorted (read-only; for the inventory). */
static PyObject *guard_denied_operators(PyObject * /*self*/, PyObject * /*args*/)
{
  std::lock_guard lock(denied_lock);
  PyObject *result = PyTuple_New(Py_ssize_t(denied_operators().size()));
  Py_ssize_t i = 0;
  for (const std::string &id : denied_operators()) {
    PyObject *text = result ? PyUnicode_FromString(id.c_str()) : nullptr;
    if (text == nullptr) {
      Py_XDECREF(result);
      return nullptr;
    }
    PyTuple_SET_ITEM(result, i++, text);
  }
  return result;
}

static PyObject *guard_confined(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(confined_now());
}

/** `confine_open()`: what hot paths read first (BLI_fileops.hh), as one number: the thread states, plus the agent
 * code objects alive, plus one if every path asks for good. Zero: no thread is confined. Read-only, for the suites. */
static PyObject *guard_confine_open(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromLong(BLI_fileops_confine_open.load(std::memory_order_relaxed) +
                         BLI_fileops_confine_codes.load(std::memory_order_relaxed) +
                         (BLI_fileops_confine_always.load(std::memory_order_relaxed) ? 1 : 0));
}

/** `confine_counts()`: the three parts apart, so a report shows a leaked state, live agent code or "always". */
static PyObject *guard_confine_counts(PyObject * /*self*/, PyObject * /*args*/)
{
  return Py_BuildValue("{s:i,s:i,s:O}",
                       "states",
                       BLI_fileops_confine_open.load(std::memory_order_relaxed),
                       "codes",
                       BLI_fileops_confine_codes.load(std::memory_order_relaxed),
                       "always",
                       BLI_fileops_confine_always.load(std::memory_order_relaxed) ? Py_True : Py_False);
}

/** Inside the modal callback of an operator an agent script started (`WM_angelo_in_agent_modal`): such a modal
 * runs unconfined, yet what it does is the agent's, so a tool that commits on a key asks this before it commits. */
static PyObject *guard_in_agent_modal(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(WM_angelo_in_agent_modal());
}

/** Whether an agent's modal handler is still registered, including between its callbacks. */
static PyObject *guard_agent_modal_pending(PyObject * /*self*/, PyObject * /*args*/)
{
  if (WM_angelo_in_agent_modal()) {
    Py_RETURN_TRUE;
  }
  if (!BLI_thread_is_main() || G_MAIN == nullptr) {
    Py_RETURN_FALSE;
  }
  for (const wmWindowManager &wm : G_MAIN->wm) {
    for (const wmWindow &window : wm.windows) {
      if (window.runtime == nullptr) {
        continue;
      }
      for (const wmEventHandler &item : window.runtime->modalhandlers) {
        if (item.type == WM_HANDLER_TYPE_OP && !(item.flag & WM_HANDLER_DO_FREE)) {
          const auto &handler = reinterpret_cast<const wmEventHandler_Op &>(item);
          if (handler.angelo_from_agent && handler.op != nullptr) {
            Py_RETURN_TRUE;
          }
        }
      }
    }
  }
  Py_RETURN_FALSE;
}

static PyObject *guard_defer(PyObject * /*self*/, PyObject *function)
{
  if (!PyCallable_Check(function)) {
    PyErr_SetString(PyExc_TypeError, "defer: not callable");
    return nullptr;
  }
  return defer(function);
}

static PyObject *guard_handler_persistent(PyObject * /*self*/, PyObject *value)
{
  return PyBool_FromLong(BPY_app_handlers_item_persistent(value));
}

static PyObject *guard_is_deferred(PyObject * /*self*/, PyObject *value)
{
  return PyBool_FromLong(Py_TYPE(value) == &deferred_type);
}

static PyObject *guard_is_agent_code(PyObject * /*self*/, PyObject *value)
{
  return PyBool_FromLong(PyCode_Check(value) && agent_code((PyCodeObject *)value));
}

static PyObject *guard_add_denied_operators(PyObject * /*self*/, PyObject *ids)
{
  if (refuse_if_confined("add_denied_operators")) {
    return nullptr;
  }
  PyObject *iterator = PyObject_GetIter(ids);
  if (iterator == nullptr) {
    return nullptr;
  }
  std::lock_guard guard(denied_lock);
  while (PyObject *item = PyIter_Next(iterator)) {
    if (PyUnicode_Check(item)) {
      if (const char *text = PyUnicode_AsUTF8(item)) {
        denied_operators().insert(text);
      }
    }
    PyErr_Clear();
    Py_DECREF(item);
  }
  Py_DECREF(iterator);
  Py_RETURN_NONE;
}

static PyObject *guard_install_wrappers(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("install_wrappers")) {
    return nullptr;
  }
  replace_references_begin(); /* One walk over the loaded modules for every entry point wrapped below. */
  const bool done = install_wrappers() == 0 && install_wrappers_io() == 0 && install_wrappers_lookup() == 0 &&
                   install_wrappers_move() == 0 && (install_makers(), true) &&
                   install_wrappers_opaque() == 0;
  replace_references_end();
  if (!done) {
    return nullptr;
  }
  recording_install(); /* Its own self-test: when it fails, every script is refused (run_confined). */
  Py_RETURN_NONE;
}

/** The person forgets what agent scripts changed in a folder (Preferences: "Forget Agent Changes in a Folder"):
 * only their own grant scope (never a script, never Angelo's automatic decision). Returns the records forgotten. */
static PyObject *guard_forget_changes(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("forget_changes")) {
    return nullptr;
  }
  if (!Scope::person()) {
    PyErr_SetString(PyExc_PermissionError, "Only your own click in Angelo can forget what agent scripts changed.");
    return nullptr;
  }
  const char *text = PyUnicode_Check(arg) ? PyUnicode_AsUTF8(arg) : nullptr;
  if (text == nullptr) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_TypeError, "forget_changes(folder): a folder path");
    }
    return nullptr;
  }
  int forgotten = -2;
  Py_BEGIN_ALLOW_THREADS; /* A walk of the folder's files. */
  forgotten = folders().forget(text);
  Py_END_ALLOW_THREADS;
  if (forgotten == -2) {
    PyErr_SetString(PyExc_NotADirectoryError, text);
    return nullptr;
  }
  if (forgotten < 0) {
    PyErr_SetString(PyExc_OSError, "The record of what agent scripts changed can't be written.");
    return nullptr;
  }
  return PyLong_FromLong(forgotten);
}

static PyMethodDef methods[] = {
    {"run_confined", (PyCFunction)(void (*)(void))guard_run_confined, METH_VARARGS | METH_KEYWORDS,
     "run_confined(source, filename, globals, call_id, compiler=None) -> findings: run an admitted script's text "
     "confined; the sweeps run before and after it."},
    {"confined", guard_confined, METH_NOARGS, "Whether this thread runs agent code now."},
    {"network_shares_refused", guard_network_shares_refused, METH_NOARGS,
     "network_shares_refused() -> [(serial, share), ...]: the network shares scripts were refused, latest last, each "
     "with the serial of its latest refusal (one per refusal, repeats included), for the person (refused while "
     "confined)."},
    {"confine_open", guard_confine_open, METH_NOARGS,
     "Confined states set on any thread, plus agent code objects alive, plus one if every path asks for good: zero, no "
     "thread is confined."},
    {"confine_counts", guard_confine_counts, METH_NOARGS,
     "confine_counts() -> {'states', 'codes', 'always'}: the parts of confine_open() apart."},
    {"in_agent_modal", guard_in_agent_modal, METH_NOARGS,
     "Whether this thread is inside the modal of an operator an agent script started."},
    {"agent_modal_pending", guard_agent_modal_pending, METH_NOARGS,
     "Whether a modal handler started by an agent script is still active."},
    {"defer", guard_defer, METH_O, "defer(callable): it runs confined wherever it runs later."},
    {"is_deferred", guard_is_deferred, METH_O, "Whether a callable is a confined trampoline."},
    {"handler_persistent", guard_handler_persistent, METH_O,
     "Whether a file load keeps this handler entry (Blender's rule, through a trampoline; calls nothing)."},
    {"is_agent_code", guard_is_agent_code, METH_O, "Whether a code object is agent code."},
    {"pipeline_gates", guard_pipeline_gates, METH_NOARGS, "Every pipeline gate installed: (module, owner, name)."},
    {"pipeline_audited", guard_pipeline_audited, METH_VARARGS,
     "The colour libraries' audited callables, once at install (bpy_angelo_guard_confine_pipeline_unclassified.cc)."},
    {"add_roots", guard_add_roots, METH_VARARGS,
     "add_roots(private, startup, families, trusted, tool_output=(), os_startup=(), work_folders=(), options={}): "
     "register roots and optionally replace app discovery (refused while confined)."},
    {"add_policy", guard_add_policy, METH_VARARGS,
     "add_policy(paths, patterns): deny-read rules, resolved paths and folded globs (add-only; refused while "
     "confined)."},
    {"add_bytecode_loaders", guard_add_bytecode_loaders, METH_O,
     "add_bytecode_loaders(codes): installed loaders that may unmarshal a .pyc's verified bytes (add-only)."},
    {"set_compiler", guard_set_compiler, METH_O,
     "set_compiler(function): Angelo's script compiler (once; refused while confined)."},
    {"native_file_modules", guard_native_file_modules, METH_NOARGS,
     "native_file_modules() -> tuple: modules refused on import while confined."},
    {"wrapped_modules", guard_wrapped_modules, METH_NOARGS,
     "wrapped_modules() -> tuple: modules whose functions are replaced, never made again while confined, sorted."},
    {"note_replaced_module", guard_note_replaced_module, METH_O,
     "note_replaced_module(name): Angelo's Python replaced something in this module (refused while confined)."},
    {"install_site_modules", guard_install_site_modules, METH_NOARGS,
     "install_site_modules() -> tuple: every module an install site imported to replace something in, sorted."},
    {"denied_operators", guard_denied_operators, METH_NOARGS,
     "denied_operators() -> tuple: the operators a confined thread may never run, sorted."},
    {"add_chat_workspaces", guard_add_chat_workspaces, METH_VARARGS,
     "add_chat_workspaces(parents, private_names, git_roots=(), active_roots=()): folders holding one folder per chat; "
     "a region running for a chat uses only its own. Extra Git and active roots supply startup policy only "
     "(add-only; refused while confined)."},
    {"chat_workspace", guard_chat_workspace, METH_O,
     "chat_workspace(chat_id) -> str or None: the folder a region running for that chat uses as its own."},
    {"run_chat", guard_run_chat, METH_NOARGS, "run_chat() -> str: the chat this thread's region runs for, or ''."},
    {"retire_chat", guard_retire_chat, METH_O,
     "retire_chat(chat_id) -> bool: a deleted chat; what it left runs for no chat (refused while confined)."},
    {"set_sweep", guard_set_sweep, METH_VARARGS, "set_sweep(begin, end): refused while confined."},
    {"add_denied_operators", guard_add_denied_operators, METH_O,
     "add_denied_operators(ids): operators a confined thread may never run (add-only)."},
    {"install_wrappers", guard_install_wrappers, METH_NOARGS,
     "Replace the Python entry points a script could escape through (refused while confined)."},
    {"watch_modules", guard_watch_modules, METH_O,
     "watch_modules(names): journal what a confined script changes in these modules' namespaces (and their "
     "submodules'), the builtins and sys; refused while confined."},
    {"run_work", run_work, METH_VARARGS,
     "run_work(item, *extra): run a WorkItem, confined when a confined thread made it; anything else is refused."},
    {"judge_path", (PyCFunction)(void (*)(void))guard_judge_path_keywords, METH_VARARGS | METH_KEYWORDS,
     "judge_path(path, write=False) -> 'private', 'startup', 'os_startup', 'tool_output', 'network', 'outside', "
     "'policy' or ''."},
    {"set_write_roots", guard_set_write_roots, METH_VARARGS,
     "set_write_roots(chat_id, roots) -> int: publish this chat's write roots (refused while confined)."},
    {"clear_write_roots", guard_clear_write_roots, METH_NOARGS,
     "clear_write_roots() -> int: unconditionally drop all published chat and shared write roots and narrow live "
     "pins to empty (refused while confined)."},
    {"set_write_roots_observer", guard_set_write_roots_observer, METH_O,
     "set_write_roots_observer(callback_or_none): register the live write-roots refresh callback invoked on "
     "main-thread unconfined boundaries and enable live validation on use (refused while confined)."},
    {"writes_refused", guard_writes_refused, METH_NOARGS,
     "writes_refused() -> [(serial, call_key, folder, identity, grantable, recursive), ...]: latest last, "
     "refused while confined."},
    {"angelo_package", guard_angelo_package, METH_O,
     "angelo_package(name): Angelo's package, whose frames read what a script's can't (once; refused while "
     "confined)."},
    {"ctypes_sealed", guard_ctypes_sealed, METH_NOARGS,
     "ctypes_sealed() -> int: how many `_ctypes` modules are closed to confined threads."},
    {"thread_cpu_ns", guard_thread_cpu_ns, METH_NOARGS,
     "thread_cpu_ns() -> int or None: the calling thread's CPU time in nanoseconds (Angelo's work clock)."},
    {"render_internals_refused", guard_render_internals_refused, METH_NOARGS,
     "render_internals_refused() -> int: how many calls of the render engines' internals were refused."},
    {"forget_changes", guard_forget_changes, METH_O,
     "forget_changes(folder) -> int: forget what agent scripts changed in a folder (only the person's own grant "
     "scope)."},
    {nullptr, nullptr, 0, nullptr},
};

/** \} */

}  // namespace blender::angelo_guard

namespace blender {

using namespace angelo_guard;

void initialize_agent_code_tracking();

void BPY_angelo_guard_confine_add(PyObject *module)
{
  BPY_angelo_guard_confine_install(); /* A `bpy` module build starts Python elsewhere. */
  initialize_agent_code_tracking();
  if (script_confined_type == nullptr) {
    script_confined_type = PyErr_NewExceptionWithDoc(
        "_bpy._angelo_guard.ScriptConfined",
        "An action the confinement refuses inside an agent script: args are (reason, what).",
        PyExc_PermissionError,
        nullptr);
    if (script_confined_type != nullptr) {
      /* Immutable: a script cannot change how a refusal is made. */
      ((PyTypeObject *)script_confined_type)->tp_flags |= Py_TPFLAGS_IMMUTABLETYPE;
      PyType_Modified((PyTypeObject *)script_confined_type);
    }
  }
  if (deferred_type.tp_flags == 0 && deferred_type_ready() != 0) {
    PyErr_Clear();
  }
  if (region_types_ready() != 0) {
    PyErr_Clear();
  }
  PyModule_AddFunctions(module, methods);
  PyModule_AddFunctions(module, owned_methods); /* What Angelo may destroy or signal (_owned.cc). */
  PyModule_AddFunctions(module, writable_methods); /* Where Angelo may write a path from its state (writable.cc). */
  PyModule_AddFunctions(module, writers_methods); /* The gate at Blender's writers (_writers.cc). */
  PyModule_AddFunctions(module, strict_methods);  /* "Strict script protection" (strict.cc, Ruling 17). */
  PyModule_AddFunctions(module, rna_guard_methods); /* Write-time RNA guardrails (v3.2.0). */
  PyModule_AddFunctions(module, file_rollback_methods); /* Atomic file-effect rollback (v3.2.0). */
  PyModule_AddObjectRef(module, "ScriptConfined", script_confined_type);
  PyModule_AddObjectRef(module, "Deferred", (PyObject *)&deferred_type);
  if (work_item_type.tp_flags == 0 && work_item_type_ready() != 0) {
    PyErr_Clear();
  }
  PyModule_AddObjectRef(module, "WorkItem", (PyObject *)&work_item_type);
  const std::pair<const char *, const char *> reasons[] = {
      {"PRIVATE", PRIVATE}, {"PROGRAMS", PROGRAMS}, {"NATIVE", NATIVE}, {"GUARD", GUARD}, {"STARTUP", STARTUP},
      {"OS_STARTUP", OS_STARTUP}, {"OUTSIDE", OUTSIDE},
      {"TOOL_OUTPUT", TOOL_OUTPUT}, {"AUTORUN", AUTORUN}, {"OPERATOR", OPERATOR}, {"GRANT", GRANT},
      {"NETWORK", NETWORK}, {"PROCESS", PROCESS}, {"PREFERENCES", PREFERENCES}, {"DRIVER_CODE", DRIVER_CODE},
      {"STYLE_MODULE", STYLE_MODULE}, {"COLOR_LIBRARY", COLOR_LIBRARY}, {"COLOR_UNCHECKED", COLOR_UNCHECKED},
      {"UNREADABLE_PATH", UNREADABLE_PATH}, {"LIBRARY_CRASH", LIBRARY_CRASH},
      {"LIBRARY_SUBCLASS", LIBRARY_SUBCLASS}, {"MARK", MARK}, {"DRIVER", DRIVER}};
  for (const auto &[name, text] : reasons) {
    PyModule_AddStringConstant(module, name, text);
  }
#ifdef ANGELO_GUARD_DIAG_NO_INSTALL
  PyModule_AddIntConstant(module, "DIAG_NO_INSTALL", 1); /* The add-on installs nothing either. */
#endif
}

const char *BPY_angelo_guard_operator_refusal_id(const char *idname, const char *py_idname)
{
  {
    std::lock_guard guard(denied_lock);
    if (denied_operators().count(idname) || denied_operators().count(py_idname)) {
      return GRANT;
    }
  }
  static const std::set<std::string> fixed = {
      "WM_OT_url_open", "WM_OT_url_open_preset", "WM_OT_path_open", "WM_OT_save_userpref", "WM_OT_read_userpref",
      /* read_factory_settings resets the preferences and reloads every add-on inside the region (as does
       * read_homefile naming an app template, BPY_angelo_guard_operator_refusal): their re-run module bodies are no
       * import's own definition, so the region's end puts the old classes and handlers back and leaves the
       * person's add-ons broken (stale `bl_rna`) until a restart. */
      "WM_OT_read_factory_userpref", "WM_OT_read_factory_settings", "WM_OT_save_homefile", "WM_OT_quit_blender",
      "WM_OT_app_template_install",
      "RENDER_OT_play_rendered_anim", "FILE_OT_external_operation", "IMAGE_OT_external_edit", "SCRIPT_OT_reload",
      "SCRIPT_OT_python_file_run", "PREFERENCES_OT_addon_install", "PREFERENCES_OT_addon_enable",
      "PREFERENCES_OT_addon_disable", "PREFERENCES_OT_addon_remove", "PREFERENCES_OT_addon_refresh",
      "PREFERENCES_OT_app_template_install", "PREFERENCES_OT_studiolight_install",
      "PREFERENCES_OT_keyconfig_import", "PREFERENCES_OT_theme_install", "PREFERENCES_OT_script_directory_add",
      "PREFERENCES_OT_script_directory_remove", "PREFERENCES_OT_copy_prev",
      "PREFERENCES_OT_reset_default_preferences", "WM_OT_keyconfig_preset_add", "WM_OT_operator_preset_add",
      "SCRIPT_OT_execute_preset", "WM_OT_console_toggle"};
  if (fixed.count(idname) || strncmp(idname, "EXTENSIONS_OT_", 14) == 0) {
    return OPERATOR;
  }
  /* A menu or panel under the person's pointer takes their next click: never an agent script's to open. */
  static const std::set<std::string> popups = {"WM_OT_call_menu", "WM_OT_call_menu_pie", "WM_OT_call_panel",
                                               "WM_OT_call_asset_shelf_popover"};
  if (popups.count(idname)) {
    return POINTER;
  }
  /* Every other change to Preferences, Project configuration, or the keymap: the person's configuration. */
  for (const char *prefix :
       {"PREFERENCES_OT_", "PROJECT_OT_", "WM_OT_keyconfig_", "WM_OT_keymap_", "WM_OT_keyitem_"})
  {
    if (strncmp(idname, prefix, strlen(prefix)) == 0) {
      return PREFERENCES;
    }
  }
  /* A project saved while it links a library the script brought in, with code that runs when a file opens. */
  if (strcmp(idname, "WM_OT_save_mainfile") == 0 || strcmp(idname, "WM_OT_save_as_mainfile") == 0) {
    return new_library_refusal();
  }
  return nullptr;
}

}  // namespace blender
