/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_confine_write_api.hh"

#include <atomic>
#include <cstddef>
#include <mutex>
#include <new>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "BLI_fileops.hh"
#include "BLI_threads.hh"

#include "BPY_extern.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_capi_utils.hh"

namespace blender::angelo_guard {
namespace {

std::mutex write_roots_observer_lock;
PyObject *write_roots_observer = nullptr;
std::atomic<bool> has_write_roots_observer{false};
thread_local bool notifying_write_roots = false;

bool root_request(PyObject *entry, WriteRootRequest &request)
{
  PyObject *path, *recursive, *identity;
  const char *kind;
  if (!PyTuple_Check(entry) ||
      !PyArg_ParseTuple(entry, "sUO!O:set_write_roots", &kind, &path, &PyBool_Type, &recursive, &identity))
  {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_TypeError, "each write root must be a (kind, path, recursive, identity) tuple");
    }
    return false;
  }
  constexpr const char *kinds[] = {"workspace", "document", "grant", "temp", "named", "derived", "library"};
  size_t index = 0;
  while (index < sizeof(kinds) / sizeof(*kinds) && std::string_view(kind) != kinds[index]) {
    ++index;
  }
  if (index == sizeof(kinds) / sizeof(*kinds)) {
    PyErr_SetString(PyExc_ValueError, "unknown write root kind");
    return false;
  }
  PyObject *encoded = PyUnicode_EncodeFSDefault(path);
  if (!encoded) {
    return false;
  }
  std::string spelling(PyBytes_AS_STRING(encoded), size_t(PyBytes_GET_SIZE(encoded)));
  Py_DECREF(encoded);
  if (spelling.find('\0') != std::string::npos || !absolute_write_root(spelling)) {
    PyErr_SetString(PyExc_ValueError, "a write root needs an absolute filesystem path");
    return false;
  }
  request = {WriteRootKind(index), std::move(spelling), recursive == Py_True, std::nullopt};
  if (identity != Py_None) {
    PyObject *device, *inode;
    if (!PyTuple_Check(identity) ||
        !PyArg_ParseTuple(identity, "O!O!:set_write_roots", &PyLong_Type, &device, &PyLong_Type, &inode))
    {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "a write root's identity must be (st_dev, st_ino) or None");
      }
      return false;
    }
    const uint64_t dev = PyLong_AsUnsignedLongLongMask(device);
    uint64_t ino_low = 0;
    uint64_t ino_high = 0;
    const unsigned long long direct = PyLong_AsUnsignedLongLong(inode);
    if (!PyErr_Occurred()) {
      ino_low = uint64_t(direct);
    }
    else if (PyErr_ExceptionMatches(PyExc_OverflowError)) {
      /* Python 3.12+ on Windows reports 128-bit FILE_ID_INFO as st_ino (ReFS, Dev Drives, SMB). */
      PyErr_Clear();
      PyObject *zero = PyLong_FromLong(0);
      const int is_negative = zero ? PyObject_RichCompareBool(inode, zero, Py_LT) : -1;
      Py_XDECREF(zero);
      if (is_negative != 0) {
        if (!PyErr_Occurred()) {
          PyErr_SetString(PyExc_OverflowError, "write root inode cannot be negative");
        }
        return false;
      }
      ino_low = uint64_t(PyLong_AsUnsignedLongLongMask(inode));
      PyObject *shift = PyLong_FromLong(64);
      PyObject *upper = shift ? PyNumber_Rshift(inode, shift) : nullptr;
      Py_XDECREF(shift);
      if (!upper) {
        return false;
      }
      ino_high = uint64_t(PyLong_AsUnsignedLongLong(upper));
      Py_DECREF(upper);
      if (PyErr_Occurred()) {
        return false;
      }
    }
    else {
      return false;
    }
    request.identity.emplace(dev, ino_low, ino_high);
  }
  return true;
}

}  // namespace

PyObject *guard_set_write_roots(PyObject * /*self*/, PyObject *args)
{
  if (refuse_if_confined("set_write_roots")) {
    return nullptr;
  }
  const char *chat;
  PyObject *roots;
  if (!PyArg_ParseTuple(args, "sO:set_write_roots", &chat, &roots)) {
    return nullptr;
  }
  PyObject *items = PySequence_Tuple(roots);
  if (!items) {
    return nullptr;
  }
  try {
    std::vector<WriteRootRequest> requests;
    requests.reserve(size_t(PyTuple_GET_SIZE(items)));
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(items); ++i) {
      WriteRootRequest request;
      if (!root_request(PyTuple_GET_ITEM(items, i), request)) {
        Py_DECREF(items);
        return nullptr;
      }
      requests.push_back(std::move(request));
    }
    const auto version = publish_write_roots(chat, requests);
    Py_DECREF(items);
    return PyLong_FromUnsignedLongLong(version);
  }
  catch (const std::bad_alloc &) {
    Py_DECREF(items);
    return PyErr_NoMemory();
  }
}

PyObject *guard_clear_write_roots(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("clear_write_roots")) {
    return nullptr;
  }
  try {
    const auto version = clear_write_roots();
    return PyLong_FromUnsignedLongLong(version);
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}

PyObject *guard_set_write_roots_observer(PyObject * /*self*/, PyObject *callback)
{
  if (refuse_if_confined("set_write_roots_observer")) {
    return nullptr;
  }
  if (callback != Py_None && !PyCallable_Check(callback)) {
    PyErr_SetString(PyExc_TypeError, "write-roots observer must be callable or None");
    return nullptr;
  }
  PyObject *previous = nullptr;
  PyObject *next = callback == Py_None ? nullptr : Py_NewRef(callback);
  {
    const std::lock_guard lock(write_roots_observer_lock);
    previous = write_roots_observer;
    write_roots_observer = next;
    has_write_roots_observer.store(next != nullptr, std::memory_order_release);
  }
  Py_XDECREF(previous);
  Py_RETURN_NONE;
}

bool live_validation_active()
{
  return has_write_roots_observer.load(std::memory_order_acquire);
}

void refresh_live_write_roots()
{
  if (!has_write_roots_observer.load(std::memory_order_acquire) || !Py_IsInitialized() ||
      Py_IsFinalizing() || !BLI_thread_is_main() || confined_now() || notifying_write_roots)
  {
    return;
  }
  notifying_write_roots = true;
  bContext *ctx = BPY_context_get();
  PyGILState_STATE gil;
  bpy_context_set_allow_null(ctx, &gil);
  PyObject *callback = nullptr;
  {
    const std::lock_guard lock(write_roots_observer_lock);
    callback = write_roots_observer;
    Py_XINCREF(callback);
  }
  if (callback != nullptr && !confined_now()) {
    PyObject *saved_exc = PyErr_GetRaisedException();
    PyObject *result = PyObject_CallFunction(callback, "s", "*");
    if (result == nullptr) {
      PyErr_Print();
    }
    else {
      Py_DECREF(result);
    }
    PyErr_SetRaisedException(saved_exc);
  }
  Py_XDECREF(callback);
  bpy_context_clear(ctx, &gil);
  notifying_write_roots = false;
}

PyObject *guard_writes_refused(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("writes_refused")) {
    return nullptr;
  }
  try {
    const auto entries = write_refusals();
    PyObject *list = PyList_New(Py_ssize_t(entries.size()));
    for (size_t i = 0; list && i < entries.size(); ++i) {
      const WriteRefusal &entry = entries[i];
      PyObject *folder = PyUnicode_DecodeFSDefaultAndSize(entry.folder.data(), Py_ssize_t(entry.folder.size()));
      PyObject *ino_obj = nullptr;
      if (folder) {
        if (entry.identity.high == 0) {
          ino_obj = PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(entry.identity.second));
        }
        else {
          PyObject *hi = PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(entry.identity.high));
          PyObject *lo = PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(entry.identity.second));
          PyObject *shift = PyLong_FromLong(64);
          PyObject *shifted = (hi && shift) ? PyNumber_Lshift(hi, shift) : nullptr;
          ino_obj = (shifted && lo) ? PyNumber_Or(shifted, lo) : nullptr;
          Py_XDECREF(shifted);
          Py_XDECREF(shift);
          Py_XDECREF(lo);
          Py_XDECREF(hi);
        }
      }
      if (folder && !ino_obj) {
        Py_DECREF(folder);
        folder = nullptr;
      }
      PyObject *row = folder ? Py_BuildValue("(KsN(KN)OO)",
                                             static_cast<unsigned long long>(entry.serial),
                                             entry.call_key.c_str(),
                                             folder,
                                             static_cast<unsigned long long>(entry.identity.first),
                                             ino_obj,
                                             entry.grantable ? Py_True : Py_False,
                                             entry.recursive ? Py_True : Py_False) :
                               nullptr;
      if (!row) {
        Py_CLEAR(list);
        break;
      }
      PyList_SET_ITEM(list, Py_ssize_t(i), row);
    }
    return list;
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}

PyObject *guard_judge_path_keywords(PyObject *self, PyObject *args, PyObject *kwargs)
{
  if (!kwargs) {
    return guard_judge_path(self, args);
  }
  static const char *keywords[] = {"path", "write", nullptr};
  PyObject *path, *write = Py_False;
  if (!PyArg_ParseTupleAndKeywords(args, kwargs, "O|O:judge_path", keywords, &path, &write)) {
    return nullptr;
  }
  PyObject *positional = PyTuple_Pack(2, path, write);
  PyObject *verdict = positional ? guard_judge_path(self, positional) : nullptr;
  Py_XDECREF(positional);
  return verdict;
}

const char *path_refusal_reason(const Refusal verdict)
{
  switch (verdict) {
    case Refusal::Private:
      return PRIVATE;
    case Refusal::Startup:
      return STARTUP;
    case Refusal::OsStartup:
      return OS_STARTUP;
    case Refusal::ToolOutput:
      return TOOL_OUTPUT;
    case Refusal::Network:
      return NETWORK;
    case Refusal::Outside:
      return OUTSIDE;
    case Refusal::Policy:
      return POLICY;
    case Refusal::None:
      return nullptr;
  }
  return PRIVATE;
}

}  // namespace blender::angelo_guard
