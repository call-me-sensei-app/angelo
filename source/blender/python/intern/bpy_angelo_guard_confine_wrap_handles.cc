/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Windows raw handles and overlapped operations. */

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_wrap_io.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {

/* Windows' raw handles by number (break-it-confine-reparse head-12 read): one of Angelo's own private files' handles
 * read, written, closed (a later open reuses the number), duplicated or bound to a completion port. A handle that
 * isn't a file's (a pipe, a process, an event) is passed; a file's whose name can't be told is refused. */
struct HandleSlot {
  signed char position = -1;
  const char *keyword = nullptr;
};

struct HandleWrap {
  const char *module;
  const char *name;
  HandleSlot positions[2]; /* Of the handles. */
  bool write;
  PyObject *original;
};

static HandleWrap handle_wraps[] = {
    {"_winapi", "ReadFile", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "WriteFile", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_winapi", "CloseHandle", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "DuplicateHandle", {{1, "source_handle"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "PeekNamedPipe", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "ConnectNamedPipe", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "SetNamedPipeHandleState", {{0, "named_pipe"}, {-1, nullptr}}, false, nullptr},
    {"_winapi", "SetEvent", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_winapi", "ResetEvent", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_winapi", "ReleaseMutex", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"msvcrt", "open_osfhandle", {{0, "handle"}, {-1, nullptr}}, false, nullptr}, /* Its descriptor is then the script's (made.cc). */
    /* Whether a program Angelo starts inherits the handle: `set_inheritable`'s handle form, so as it is (a change,
     * only the script's own, or a file's it may write; build3 head 25b's inventory). os has nt's own (below). */
    {"nt", "set_handle_inheritable", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_overlapped", "CreateIoCompletionPort", {{0, "handle"}, {1, "port"}}, false, nullptr},
    /* A completion port's completions taken or forged, an event set, a wait on an object (head-16 read SHOULD-4). */
    {"_overlapped", "GetQueuedCompletionStatus", {{0, "port"}, {-1, nullptr}}, false, nullptr},
    {"_overlapped", "PostQueuedCompletionStatus", {{0, "port"}, {-1, nullptr}}, true, nullptr},
    {"_overlapped", "SetEvent", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_overlapped", "ResetEvent", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"_overlapped", "RegisterWaitWithQueue", {{0, "Object"}, {1, "CompletionPort"}}, false, nullptr},
    {"_overlapped", "UnregisterWait", {{0, "WaitHandle"}, {-1, nullptr}}, false, nullptr},
    {"_overlapped", "UnregisterWaitEx", {{0, "WaitHandle"}, {1, "Event"}}, false, nullptr},
};

static PyObject *handle_slot_positional(PyObject *args, const HandleSlot &slot)
{
  if (slot.position >= 0 && slot.position < PyTuple_GET_SIZE(args)) {
    return PyTuple_GET_ITEM(args, slot.position);
  }
  return nullptr;
}

static PyObject *handle_slot_keyword(PyObject *kwargs, const HandleSlot &slot)
{
  if (kwargs != nullptr && PyDict_Check(kwargs) && slot.keyword != nullptr) {
    return PyDict_GetItemString(kwargs, slot.keyword);
  }
  return nullptr;
}

static int judge_handle(PyObject *value, const bool write)
{
  if (value == nullptr) {
    return 0; /* Not a number: the original refuses it. */
  }
  PyObject *indexed = nullptr;
  if (PyLong_Check(value)) {
    indexed = value;
  }
  else if (PyIndex_Check(value)) {
    indexed = PyNumber_Index(value);
    if (indexed == nullptr) {
      PyErr_Clear();
      return 0;
    }
  }
  else {
    return 0;
  }
  const intptr_t handle = intptr_t(PyLong_AsVoidPtr(indexed));
  const bool err = PyErr_Occurred() != nullptr;
  if (err) {
    PyErr_Clear();
  }
  if (indexed != value) {
    Py_DECREF(indexed);
  }
  if (err) {
    return 0;
  }
  const std::optional<std::string> path = handle_path(handle);
  if (!path) {
    /* Not a file's handle (a pipe, a socket, an event, a process): only one confined code made, never one of
     * Angelo's by number (bpy_angelo_guard_confine_made). */
    if (!ownership_tracked() || !handle_is_open(handle) || made_handle(handle)) {
      return 0; /* Tracked with Strict script protection only (R-4). */
    }
    return refuse(PRIVATE, "a handle the script didn't make (one of Angelo's pipes or objects)");
  }
  if (path->empty()) {
    return refuse(PRIVATE, "a file handle whose file can't be told"); /* Fail closed. */
  }
  const char *reason = path_refusal_reason(folders().judge(*path, write));
  return reason ? refuse(reason, path->c_str()) : 0;
}

static PyObject *handle_call(PyObject *index, PyObject *args, PyObject *kwargs)
{
  const HandleWrap &wrap = handle_wraps[PyLong_AsSsize_t(index)];
  if (!ownership_tracked()) {
    /* Untracked this run, or a copy kept after the switch turned off (R-4, S10). */
    return PyObject_Call(wrap.original, args, kwargs);
  }
  if (confined_now()) {
    for (const HandleSlot &slot : wrap.positions) {
      for (PyObject *val : {handle_slot_positional(args, slot), handle_slot_keyword(kwargs, slot)}) {
        if (val != nullptr && judge_handle(val, wrap.write) != 0) {
          return nullptr;
        }
      }
    }
  }
  /* A handle closed is the script's no longer, nor a source DuplicateHandle closes (DUPLICATE_CLOSE_SOURCE). */
  PyObject *closed = nullptr;
  if (strcmp(wrap.name, "CloseHandle") == 0) {
    closed = handle_slot_positional(args, wrap.positions[0]);
    if (closed == nullptr) {
      closed = handle_slot_keyword(kwargs, wrap.positions[0]);
    }
  }
  else if (strcmp(wrap.name, "DuplicateHandle") == 0) {
    PyObject *opts = PyTuple_GET_SIZE(args) > 5 ? PyTuple_GET_ITEM(args, 5) :
                     (kwargs != nullptr && PyDict_Check(kwargs) ? PyDict_GetItemString(kwargs, "options") : nullptr);
    if (opts != nullptr && (PyLong_AsUnsignedLongMask(opts) & 0x1) != 0) {
      closed = handle_slot_positional(args, wrap.positions[0]);
      if (closed == nullptr) {
        closed = handle_slot_keyword(kwargs, wrap.positions[0]);
      }
    }
  }
  PyErr_Clear();
  const intptr_t closed_handle = closed && PyLong_Check(closed) ? intptr_t(PyLong_AsVoidPtr(closed)) : 0;
  PyErr_Clear();
  PyObject *result = PyObject_Call(wrap.original, args, kwargs);
  if (result != nullptr && closed_handle != 0) {
    forget_handle(closed_handle);
  }
  return result;
}

static PyMethodDef handle_definition = {
    "handle_io", (PyCFunction)(void (*)(void))handle_call, METH_VARARGS | METH_KEYWORDS, nullptr};

/* `_overlapped.Overlapped`'s methods take a raw handle too (asyncio's proactor on its own pipes and sockets): each
 * handle they name is judged as a handle is (above), before the original method. `_overlapped` raises no audit
 * event, so a method that accepts, connects, sends to an address or makes a socket ready for reuse (DisconnectEx's
 * TF_REUSE_SOCKET) is the network itself: refused while confined (break-it-confine-reparse 36bcdd2 read MUST-3; a
 * confined asyncio loop reads and writes its own pipes, never these). */
struct OverlappedWrap {
  const char *name;
  HandleSlot handles[2]; /* Positions/keywords of the handles (a file's, a socket's, a pipe's). */
  bool write;
  PyObject *original; /* The method descriptor. */
  bool network = false; /* Refused while confined, whatever its handles. */
};

static OverlappedWrap overlapped_wraps[] = {
    {"ReadFile", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"ReadFileInto", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"WSARecv", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"WSARecvInto", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"WSARecvFrom", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"WSARecvFromInto", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
    {"WriteFile", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"WSASend", {{0, "handle"}, {-1, nullptr}}, true, nullptr},
    {"WSASendTo", {{0, "handle"}, {-1, nullptr}}, true, nullptr, true},
    {"AcceptEx", {{0, "listen_handle"}, {1, "accept_handle"}}, false, nullptr, true},
    {"ConnectEx", {{0, "handle"}, {-1, nullptr}}, false, nullptr, true},
    {"DisconnectEx", {{0, "handle"}, {-1, nullptr}}, false, nullptr, true},
    {"TransmitFile", {{0, "socket"}, {1, "file"}}, false, nullptr},
    {"ConnectNamedPipe", {{0, "handle"}, {-1, nullptr}}, false, nullptr},
};
constexpr size_t overlapped_count = sizeof(overlapped_wraps) / sizeof(overlapped_wraps[0]);

static PyObject *overlapped_call(const size_t index, PyObject *self, PyObject *args, PyObject *kwargs)
{
  const OverlappedWrap &wrap = overlapped_wraps[index];
  if (confined_now() && wrap.network) {
    std::string what = std::string("_overlapped.Overlapped.") + wrap.name;
    refuse(NETWORK, what.c_str());
    return nullptr;
  }
  if (ownership_tracked() && confined_now()) { /* Handles: Strict script protection's, latched per run (R-4, S10). */
    for (const HandleSlot &slot : wrap.handles) {
      for (PyObject *val : {handle_slot_positional(args, slot), handle_slot_keyword(kwargs, slot)}) {
        if (val != nullptr && judge_handle(val, wrap.write) != 0) {
          return nullptr;
        }
      }
    }
  }
  PyObject *bound = PyTuple_New(PyTuple_GET_SIZE(args) + 1); /* The original descriptor takes `self` first. */
  if (bound == nullptr) {
    return nullptr;
  }
  PyTuple_SET_ITEM(bound, 0, Py_NewRef(self));
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(args); i++) {
    PyTuple_SET_ITEM(bound, i + 1, Py_NewRef(PyTuple_GET_ITEM(args, i)));
  }
  PyObject *result = PyObject_Call(wrap.original, bound, kwargs);
  Py_DECREF(bound);
  return result;
}

template<int I> static PyObject *overlapped_method(PyObject *self, PyObject *args, PyObject *kwargs)
{
  return overlapped_call(size_t(I), self, args, kwargs);
}

static PyMethodDef overlapped_definitions[] = {
    {"ReadFile", (PyCFunction)(void (*)(void))overlapped_method<0>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"ReadFileInto", (PyCFunction)(void (*)(void))overlapped_method<1>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSARecv", (PyCFunction)(void (*)(void))overlapped_method<2>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSARecvInto", (PyCFunction)(void (*)(void))overlapped_method<3>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSARecvFrom", (PyCFunction)(void (*)(void))overlapped_method<4>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSARecvFromInto", (PyCFunction)(void (*)(void))overlapped_method<5>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WriteFile", (PyCFunction)(void (*)(void))overlapped_method<6>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSASend", (PyCFunction)(void (*)(void))overlapped_method<7>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"WSASendTo", (PyCFunction)(void (*)(void))overlapped_method<8>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"AcceptEx", (PyCFunction)(void (*)(void))overlapped_method<9>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"ConnectEx", (PyCFunction)(void (*)(void))overlapped_method<10>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"DisconnectEx", (PyCFunction)(void (*)(void))overlapped_method<11>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"TransmitFile", (PyCFunction)(void (*)(void))overlapped_method<12>, METH_VARARGS | METH_KEYWORDS, nullptr},
    {"ConnectNamedPipe", (PyCFunction)(void (*)(void))overlapped_method<13>, METH_VARARGS | METH_KEYWORDS, nullptr},
};

/* `_overlapped`'s own functions that bind, connect or open a pipe by name (BindLocal, WSAConnect, ConnectPipe: no
 * audit event either; a pipe's name may be another machine's or Angelo's own): refused while confined (MUST-3). */
struct OverlappedRefused {
  const char *name;
  PyObject *original;
};
static OverlappedRefused overlapped_refused[] = {{"BindLocal", nullptr}, {"WSAConnect", nullptr}, {"ConnectPipe", nullptr}};
constexpr size_t overlapped_refused_count = sizeof(overlapped_refused) / sizeof(overlapped_refused[0]);
static PyMethodDef overlapped_refused_definitions[overlapped_refused_count];

static PyObject *overlapped_refused_call(PyObject *index, PyObject *args, PyObject *kwargs)
{
  const OverlappedRefused &wrap = overlapped_refused[PyLong_AsSsize_t(index)];
  if (confined_now()) {
    std::string what = std::string("_overlapped.") + wrap.name;
    refuse(NETWORK, what.c_str());
    return nullptr;
  }
  return PyObject_Call(wrap.original, args, kwargs);
}

/** `_overlapped`'s: the network refusals always (`strict_part` false); the handle judges of the other methods only with
 * Strict script protection (R-4). */
void install_overlapped_methods(const bool strict_part)
{
  for (size_t i = 0; !strict_part && i < overlapped_refused_count; i++) {
    OverlappedRefused &wrap = overlapped_refused[i];
    PyObject *module = wrap.original == nullptr ? PyImport_ImportModule("_overlapped") : nullptr;
    PyObject *current = module ? PyObject_GetAttrString(module, wrap.name) : nullptr;
    Py_XDECREF(module);
    PyErr_Clear();
    if (current == nullptr) {
      continue; /* Not on this system (no `_overlapped` but on Windows). */
    }
    overlapped_refused_definitions[i] = {wrap.name, (PyCFunction)(void (*)(void))overlapped_refused_call,
                                         METH_VARARGS | METH_KEYWORDS, nullptr};
    wrap.original = current; /* Kept for the life of the process. */
    PyObject *index = PyLong_FromSize_t(i);
    PyObject *wrapper = index ? PyCFunction_NewEx(&overlapped_refused_definitions[i], index, nullptr) : nullptr;
    Py_XDECREF(index);
    if (wrapper != nullptr) {
      put_in("_overlapped", wrap.name, wrapper, current);
    }
    Py_XDECREF(wrapper);
  }
  PyObject *module = PyImport_ImportModule("_overlapped");
  PyObject *type = module ? PyObject_GetAttrString(module, "Overlapped") : nullptr;
  Py_XDECREF(module);
  PyErr_Clear();
  PyObject *names = type && PyType_Check(type) ? ((PyTypeObject *)type)->tp_dict : nullptr;
  for (size_t i = 0; names != nullptr && i < overlapped_count; i++) {
    OverlappedWrap &wrap = overlapped_wraps[i];
    if (wrap.network == strict_part) {
      continue; /* A network refusal is installed always; a handle judge only with the switch. */
    }
    PyObject *raw = PyDict_GetItemString(names, wrap.name); /* Borrowed. */
    if (raw == nullptr || (wrap.original != nullptr && raw != wrap.original)) {
      continue; /* Installed already, or something else stands there: CPython's first original only. */
    }
    if (wrap.original == nullptr) {
      wrap.original = Py_NewRef(raw); /* Kept for the life of the process. */
    }
    PyObject *guarded = PyDescr_NewMethod((PyTypeObject *)type, &overlapped_definitions[i]);
    if (guarded != nullptr) {
      note_install_site("_overlapped"); /* Never made again while confined (wrap_owners.cc). */
      if (strict_part) {
        set_method_strict((PyTypeObject *)type, wrap.name, guarded, wrap.original);
      }
      else {
        PyDict_SetItemString(names, wrap.name, guarded); /* Immutable to Python; changed here, in C. */
        PyType_Modified((PyTypeObject *)type);
      }
    }
    Py_XDECREF(guarded);
  }
  Py_XDECREF(type);
  PyErr_Clear();
}

void install_handle_wraps()
{
  for (size_t i = 0; i < sizeof(handle_wraps) / sizeof(handle_wraps[0]); i++) {
    HandleWrap &wrap = handle_wraps[i];
    if (!still_original(wrap.module, wrap.name, &wrap.original)) {
      continue; /* Not Windows, or installed already. */
    }
    PyObject *index = PyLong_FromSize_t(i);
    PyObject *wrapper = index ? PyCFunction_NewEx(&handle_definition, index, nullptr) : nullptr;
    Py_XDECREF(index);
    if (wrapper != nullptr) {
      put_in_strict(wrap.module, wrap.name, wrapper, wrap.original);
      if (strcmp(wrap.module, "nt") == 0) {
        put_in_strict("os", wrap.name, wrapper, wrap.original); /* os's copy of nt's (as the descriptor wraps). */
      }
    }
    Py_XDECREF(wrapper);
  }
  PyErr_Clear();
}

}  // namespace blender::angelo_guard
