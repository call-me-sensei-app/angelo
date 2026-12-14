/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * More entry points no audit event covers, replaced by C functions whose originals stay in C
 * (doc/angelo/script_confinement.rst; bpy_angelo_guard_confine_wrap.cc has the first set):
 *
 * - `builtins.compile`: code it makes while confined is the agent's, by object (provenance, not names);
 * - `builtins.__build_class__`: a class statement with the script's body makes the script's class;
 * - `_imp._fix_co_filename`: renames code; only importlib's own bytecode loader may, while confined;
 * - the descriptor I/O of `os` (`read`, `write`, `pread`, `sendfile`, `splice`, `ftruncate`, …): a descriptor
 *   Angelo holds open on a private file or a socket is neither read, written nor sent on by a confined thread;
 * - `sys.monitoring`'s tools and callbacks: a confined thread cannot leave a callback the interpreter calls later;
 * - `socket.socketpair`: a connected pair inside this process (asyncio's event loop wakes itself through one) is
 *   allowed, with the socket events it raises itself (on Windows it pairs through the loopback); no other socket;
 * - native file entry points and SQLite: bpy_angelo_guard_confine_wrap_native.cc.
 */

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstring>
#include <initializer_list>
#include <string>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_wrap_io.hh"

namespace blender::angelo_guard {

/* -------------------------------------------------------------------- */
/** \name compile, _fix_co_filename, sys.monitoring
 * \{ */

static PyObject *original_compile = nullptr;
static PyObject *original_fix_co_filename = nullptr;

static PyObject *wrapped_compile(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  PyObject *code = PyObject_Call(original_compile, args, kwargs);
  installed_bytes_verified = false; /* The verification covered this compile only (review-confine-fixes N-1). */
  if (code != nullptr && PyCode_Check(code) && armed.load(std::memory_order_relaxed) && confined_now()) {
    /* The hook let an installed name through only for that file's own source: that code is installed. */
    const char *file = PyUnicode_AsUTF8(((PyCodeObject *)code)->co_filename);
    PyErr_Clear();
    if ((file == nullptr || file[0] == '<' || !folders().trusted(file)) && installed_import_globals() == nullptr) {
      /* (Unless an installed import compiles it as it loads afresh, unseeded: journal.cc.) */
      if (!taint(code)) {
        Py_DECREF(code);
        return PyErr_NoMemory(); /* Not all of it could be made agent code: no code object at all. */
      }
    }
  }
  return code;
}

/** Whether any code nested in `code` (constants, tuples, frozensets) carries a file name other than `code`'s own.
 * Read after importlib's rename, which gives the new name only to nested code that had the root's old one: any other
 * name left is one the bytes carried. */
static bool mixed_names(PyObject *code)
{
  PyObject *name = ((PyCodeObject *)code)->co_filename;
  std::vector<PyObject *> stack{((PyCodeObject *)code)->co_consts};
  while (!stack.empty()) {
    PyObject *item = stack.back();
    stack.pop_back();
    if (item == nullptr) {
      continue;
    }
    if (PyCode_Check(item)) {
      if (PyObject_RichCompareBool(((PyCodeObject *)item)->co_filename, name, Py_EQ) != 1) {
        PyErr_Clear();
        return true;
      }
      stack.push_back(((PyCodeObject *)item)->co_consts);
    }
    else if (PyTuple_Check(item)) {
      for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(item); i++) {
        stack.push_back(PyTuple_GET_ITEM(item, i));
      }
    }
    else if (PyFrozenSet_Check(item)) {
      PyObject *iterator = PyObject_GetIter(item);
      while (iterator != nullptr) {
        PyObject *member = PyIter_Next(iterator);
        if (member == nullptr) {
          break;
        }
        stack.push_back(member); /* The frozenset keeps it alive. */
        Py_DECREF(member);
      }
      Py_XDECREF(iterator);
      PyErr_Clear();
    }
  }
  return false;
}

static PyObject *wrapped_fix_co_filename(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (confined_now() && !in_bytecode_loader()) {
    refuse(GUARD, "_imp._fix_co_filename");
    return nullptr;
  }
  PyObject *result = PyObject_Call(original_fix_co_filename, args, kwargs);
  /* The only way live code changes its name: code renamed to an agent name is agent code now, so it is counted
   * now (nested constants too), as the watcher counted code made under that name. Inside a confined call the
   * thread's own depth holds the count until then. */
  if (result != nullptr && PyTuple_Check(args) && PyTuple_GET_SIZE(args) > 0) {
    PyObject *code = PyTuple_GET_ITEM(args, 0);
    /* While confined: a tree whose nested code carries another name than its root's is never the compiler's (it
     * gives one file's code one name), so it is refused; a root that is agent code takes its whole tree; a root that
     * is not (an installed file's own bytes, born exempt) is renamed as importlib does, and only what is agent code
     * by name counts (BREAKIT break-it-confine-fixes-b31e34840ca MUST-1, MUST-A of the depth re-read). */
    bool whole = true;
    if (confined_now() && PyCode_Check(code)) {
      if (mixed_names(code)) {
        Py_DECREF(result);
        refuse(GUARD, "_imp._fix_co_filename (nested code under another name)");
        return nullptr;
      }
      whole = agent_code((PyCodeObject *)code) ? taint(code) : count_agent_code_tree(code);
    }
    else {
      whole = count_agent_code_tree(code);
    }
    if (!whole) {
      Py_DECREF(result);
      return PyErr_NoMemory();
    }
  }
  return result;
}

static PyObject *monitoring_originals = nullptr; /* dict: name -> original */

static PyObject *wrapped_monitoring(PyObject *name, PyObject *args, PyObject *kwargs)
{
  if (confined_now()) {
    refuse(GUARD, "sys.monitoring");
    return nullptr;
  }
  PyObject *original = PyDict_GetItemWithError(monitoring_originals, name); /* Borrowed. */
  return original ? PyObject_Call(original, args, kwargs) : nullptr;
}

PyObject *monitoring_original(const char *name)
{
  PyObject *original = monitoring_originals ? PyDict_GetItemString(monitoring_originals, name) : nullptr;
  if (original == nullptr) { /* Not wrapped (yet): the module's own. */
    PyObject *monitoring = PySys_GetObject("monitoring"); /* Borrowed. */
    PyObject *held = monitoring ? PyObject_GetAttrString(monitoring, name) : nullptr;
    original = held;
    Py_XDECREF(held); /* The module keeps it alive. */
  }
  PyErr_Clear();
  return original;
}

static PyMethodDef compile_definition = {
    "compile", (PyCFunction)(void (*)(void))wrapped_compile, METH_VARARGS | METH_KEYWORDS, nullptr};
static PyMethodDef fix_definition = {"_fix_co_filename",
                                     (PyCFunction)(void (*)(void))wrapped_fix_co_filename,
                                     METH_VARARGS | METH_KEYWORDS,
                                     nullptr};
static PyMethodDef monitoring_definition = {
    "monitoring", (PyCFunction)(void (*)(void))wrapped_monitoring, METH_VARARGS | METH_KEYWORDS, nullptr};

/** \} */

/* `builtins.__build_class__`: a class statement whose body is the script's code makes the script's class, whatever
 * metaclass (Python code, installed: `ABCMeta`, `EnumType`) allocates it (bpy_angelo_guard_confine_types.cc). */
static PyObject *original_build_class = nullptr;

static PyObject *wrapped_build_class(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  PyObject *body = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  const bool script = body != nullptr && PyFunction_Check(body) && confined_now() &&
                      agent_code((PyCodeObject *)PyFunction_GetCode(body));
  script_class_statement += script ? 1 : 0;
  PyObject *made = PyObject_Call(original_build_class, args, kwargs);
  script_class_statement -= script ? 1 : 0;
  return made;
}

static PyMethodDef build_class_definition = {"__build_class__",
                                             (PyCFunction)(void (*)(void))wrapped_build_class,
                                             METH_VARARGS | METH_KEYWORDS,
                                             nullptr};

static PyObject *original_socketpair = nullptr;
thread_local int making_socketpair = 0;

/** The frame that called socketpair (borrowed: alive while it runs) and the file socketpair's own code is in. */
static thread_local PyFrameObject *socketpair_caller = nullptr;
static std::string socketpair_file;

static bool loopback(PyObject *address)
{
  PyObject *host = (address && PyTuple_Check(address) && PyTuple_GET_SIZE(address) >= 2) ?
                       PyTuple_GET_ITEM(address, 0) :
                       nullptr;
  const char *text = (host && PyUnicode_Check(host)) ? PyUnicode_AsUTF8(host) : nullptr;
  PyErr_Clear();
  return text != nullptr && (strcmp(text, "127.0.0.1") == 0 || strcmp(text, "::1") == 0);
}

bool socketpair_event_allowed(const char *name, PyObject *args)
{
  if (making_socketpair <= 0 || socketpair_file.empty()) {
    return false;
  }
  const bool made = strcmp(name, "socket.__new__") == 0;
  const bool addressed = strcmp(name, "socket.bind") == 0 || strcmp(name, "socket.connect") == 0;
  if (!made && !addressed) {
    return false; /* Anything else (a name lookup, a send to an address, ...) is never the pair's. */
  }
  if (addressed && !(PyTuple_GET_SIZE(args) > 1 && loopback(PyTuple_GET_ITEM(args, 1)))) {
    return false;
  }
  /* Every frame up to the call: socket.py's own, none the agent's (a finalizer, a gc callback or a signal handler
   * the script made would be one). The caller's frame must be found, else nothing is allowed. */
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  Py_XINCREF(frame);
  bool allowed = false;
  while (frame != nullptr) {
    if (frame == socketpair_caller) {
      allowed = true;
      break;
    }
    PyCodeObject *code = PyFrame_GetCode(frame);
    const char *file = PyUnicode_Check(code->co_filename) ? PyUnicode_AsUTF8(code->co_filename) : nullptr;
    const bool own = !agent_code(code) && file != nullptr && socketpair_file == file;
    Py_DECREF(code);
    if (!own) {
      break;
    }
    PyFrameObject *back = PyFrame_GetBack(frame); /* New reference. */
    Py_DECREF(frame);
    frame = back;
  }
  Py_XDECREF(frame);
  PyErr_Clear();
  return allowed;
}

static PyObject *wrapped_socketpair(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  PyFrameObject *caller = socketpair_caller;
  socketpair_caller = PyEval_GetFrame(); /* Borrowed: the caller's frame outlives the call. */
  making_socketpair++;
  PyObject *result = PyObject_Call(original_socketpair, args, kwargs);
  making_socketpair--;
  socketpair_caller = caller;
  note_made_socket_pair(result); /* The script's own pair (bpy_angelo_guard_confine_made). */
  return result;
}

static PyMethodDef socketpair_definition = {
    "socketpair", (PyCFunction)(void (*)(void))wrapped_socketpair, METH_VARARGS | METH_KEYWORDS, nullptr};

void put_in(const char *module_name, const char *name, PyObject *wrapper, PyObject *original)
{
  note_install_site(module_name); /* Never made again while confined (wrap_owners.cc). */
  PyObject *module = PyImport_ImportModule(module_name);
  if (module == nullptr) {
    PyErr_Clear();
    return;
  }
  PyObject *held = PyObject_GetAttrString(module, name);
  PyErr_Clear();
  if (held == original) {
    PyObject_SetAttrString(module, name, wrapper);
  }
  Py_XDECREF(held);
  Py_DECREF(module);
  replace_references(original, wrapper);
}

void put_back(const char *module_name, const char *name, PyObject *wrapper, PyObject *original)
{
  PyObject *module = PyImport_ImportModule(module_name);
  if (module == nullptr) {
    PyErr_Clear();
    return;
  }
  PyObject *held = PyObject_GetAttrString(module, name);
  PyErr_Clear();
  if (held == wrapper) {
    PyObject_SetAttrString(module, name, original);
    PyErr_Clear();
  }
  Py_XDECREF(held);
  Py_DECREF(module);
}

namespace {

/* What Strict script protection installed (Head 20 read R-4): undone when it turns off, so 2.0.1's functions stand
 * again and cost what they did. A module attribute (and every reference `put_in` replaced), or a type's method. */
struct StrictInstall {
  std::string module, name;
  PyObject *wrapper, *original;
  PyTypeObject *type; /* A type's method, or null. */
};
std::vector<StrictInstall> strict_installs;

}  // namespace

void put_in_strict(const char *module_name, const char *name, PyObject *wrapper, PyObject *original)
{
  put_in(module_name, name, wrapper, original);
  strict_installs.push_back({module_name, name, Py_NewRef(wrapper), Py_NewRef(original), nullptr});
}

void set_method_strict(PyTypeObject *type, const char *name, PyObject *method, PyObject *original)
{
  note_wrapped_owner(original); /* Its module is never made again while confined. */
  PyDict_SetItemString(type->tp_dict, name, method); /* Immutable to Python; changed here, in C. */
  PyType_Modified(type);
  strict_installs.push_back(
      {std::string(), name, Py_NewRef(method), Py_NewRef(original), (PyTypeObject *)Py_NewRef((PyObject *)type)});
}

bool installed_by_strict(PyObject *object)
{
  return std::any_of(strict_installs.begin(), strict_installs.end(), [object](const StrictInstall &install) {
    return install.wrapper == object;
  });
}

void remove_strict_installs()
{
  /* Last installed first: a wrapper installed over another of this switch's (a maker over a descriptor wrap,
   * `os.dup`) is taken off before the one beneath it, so each `put_back` finds its own wrapper standing there. */
  for (auto it = strict_installs.rbegin(); it != strict_installs.rend(); ++it) {
    StrictInstall &install = *it;
    if (install.type != nullptr) {
      note_wrapped_owner(install.original); /* As at the install: its module is never made again while confined. */
      if (PyDict_GetItemString(install.type->tp_dict, install.name.c_str()) == install.wrapper) { /* Borrowed. */
        PyDict_SetItemString(install.type->tp_dict, install.name.c_str(), install.original);
        PyType_Modified(install.type);
      }
      Py_DECREF((PyObject *)install.type);
    }
    else {
      put_back(install.module.c_str(), install.name.c_str(), install.wrapper, install.original);
      replace_references(install.wrapper, install.original);
    }
    Py_DECREF(install.wrapper);
    Py_DECREF(install.original);
  }
  strict_installs.clear();
  PyErr_Clear();
}

/** `module_name.name` holds CPython's first original (kept in `*original` from the first look), so a wrapper may stand
 * there: false when it is missing, already wrapped, or something else stands there now (no recursion through a
 * profiler's or pyfakefs's wrapper: Head 20 read SHOULD). */
bool still_original(const char *module_name, const char *name, PyObject **original)
{
  PyObject *module = PyImport_ImportModule(module_name);
  PyObject *current = module ? PyObject_GetAttrString(module, name) : nullptr;
  Py_XDECREF(module);
  PyErr_Clear();
  if (current == nullptr) {
    return false;
  }
  if (*original == nullptr) {
    *original = current; /* Kept for the life of the process. */
    return true;
  }
  const bool same = current == *original;
  Py_DECREF(current);
  return same;
}

void install_strict_io()
{
  install_io_wraps(true);
  install_handle_wraps();
  install_overlapped_methods(true); /* Windows only: no `_overlapped` elsewhere. */
  PyErr_Clear();
}

int install_wrappers_io()
{
  install_io_wraps(false);
  if (strict_lookups()) {
    install_strict_io(); /* Strict script protection already on: the ownership layer too (else when it turns on). */
  }
  install_overlapped_methods(false); /* Windows only: no `_overlapped` elsewhere. */
  if (original_compile == nullptr) {
    PyObject *builtins = PyEval_GetBuiltins(); /* Borrowed. */
    original_compile = Py_XNewRef(PyDict_GetItemString(builtins, "compile"));
    if (PyObject *wrapper = original_compile ? PyCFunction_NewEx(&compile_definition, nullptr, nullptr) : nullptr) {
      PyDict_SetItemString(builtins, "compile", wrapper);
      replace_references(original_compile, wrapper);
      Py_DECREF(wrapper);
    }
  }
  if (original_build_class == nullptr) {
    PyObject *builtins = PyEval_GetBuiltins(); /* Borrowed. */
    original_build_class = Py_XNewRef(PyDict_GetItemString(builtins, "__build_class__"));
    if (PyObject *wrapper = original_build_class ?
                                PyCFunction_NewEx(&build_class_definition, nullptr, nullptr) :
                                nullptr)
    {
      PyDict_SetItemString(builtins, "__build_class__", wrapper);
      replace_references(original_build_class, wrapper);
      Py_DECREF(wrapper);
    }
  }
  if (original_fix_co_filename == nullptr) {
    PyObject *imp = PyImport_ImportModule("_imp");
    original_fix_co_filename = imp ? PyObject_GetAttrString(imp, "_fix_co_filename") : nullptr;
    Py_XDECREF(imp);
    if (PyObject *wrapper = original_fix_co_filename ? PyCFunction_NewEx(&fix_definition, nullptr, nullptr) :
                                                       nullptr)
    {
      put_in("_imp", "_fix_co_filename", wrapper, original_fix_co_filename);
      Py_DECREF(wrapper);
    }
  }
  if (monitoring_originals == nullptr) {
    PyObject *monitoring = PySys_GetObject("monitoring"); /* Borrowed. */
    monitoring_originals = PyDict_New();
    for (const char *name : {"use_tool_id", "free_tool_id", "clear_tool_id", "register_callback", "set_events",
                             "set_local_events", "restart_events"})
    {
      PyObject *original = monitoring ? PyObject_GetAttrString(monitoring, name) : nullptr;
      PyObject *key = PyUnicode_FromString(name);
      PyObject *wrapper = original && key ? PyCFunction_NewEx(&monitoring_definition, key, nullptr) : nullptr;
      if (wrapper != nullptr) {
        PyDict_SetItem(monitoring_originals, key, original);
        PyObject_SetAttrString(monitoring, name, wrapper);
      }
      Py_XDECREF(wrapper);
      Py_XDECREF(key);
      Py_XDECREF(original);
      PyErr_Clear();
    }
  }
  if (original_socketpair == nullptr) {
    PyObject *socket_module = PyImport_ImportModule("socket");
    original_socketpair = socket_module ? PyObject_GetAttrString(socket_module, "socketpair") : nullptr;
    /* The file socketpair's own code runs in (socket.py), as its code objects name it. */
    PyObject *code = original_socketpair ? PyObject_GetAttrString(original_socketpair, "__code__") : nullptr;
    PyObject *file = code ? PyObject_GetAttrString(code, "co_filename") : nullptr;
    if (file != nullptr && PyUnicode_Check(file)) {
      socketpair_file = PyUnicode_AsUTF8(file);
    }
    Py_XDECREF(file);
    Py_XDECREF(code);
    PyErr_Clear();
    Py_XDECREF(socket_module);
    if (PyObject *wrapper = original_socketpair ? PyCFunction_NewEx(&socketpair_definition, nullptr, nullptr) :
                                                  nullptr)
    {
      put_in("socket", "socketpair", wrapper, original_socketpair);
      Py_DECREF(wrapper);
    }
    PyErr_Clear();
  }
  install_native_entries();
  install_address_wrappers(); /* Windows' addresses and waits (bpy_angelo_guard_confine_wrap_address.cc). */
  install_render_internals(); /* The render engines' internals (bpy_angelo_guard_confine_render.cc). */
  install_process_wrappers();
  provenance_install();
  PyErr_Clear();
  return 0;
}

}  // namespace blender::angelo_guard
