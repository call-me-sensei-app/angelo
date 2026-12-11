/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Python descriptor I/O and ownership. */

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>

#ifndef _WIN32
#  include <sys/stat.h>
#endif

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_wrap_io.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {

struct DescriptorSlot {
  signed char position = -1;
  const char *keyword = nullptr;
};

struct IoWrap {
  const char *modules[2]; /* Where the name lives (os's are posix's or nt's). */
  const char *name;
  DescriptorSlot reads[2];  /* Positions/keywords of descriptors it reads (-1: none). */
  DescriptorSlot writes[2]; /* Positions/keywords of descriptors it writes or changes. */
  PyObject *original;
  /* Positions/keywords of descriptors it closes, replaces, moves or locks: only one the script owns (a number a maker
   * handed to confined code, bpy_angelo_guard_confine_made), or else one whose file it may write (head-16 read
   * SHOULD-3). */
  DescriptorSlot changes[2] = {{-1, nullptr}, {-1, nullptr}};
  /* Only the number-ownership layer needs it (head-16 read): installed only with Strict script protection on
   * (`strict_lookups`; Head 20 read R-4, Ruling 17). Off, the descriptors are judged as in 2.0.1. */
  bool ownership = false;
};

static IoWrap io_wraps[] = {
    {{"posix", "nt"}, "read", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "readv", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "pread", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "preadv", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "write", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "writev", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "pwrite", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "pwritev", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "sendfile", {{1, "in_fd"}, {-1, nullptr}}, {{0, "out_fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "splice", {{0, "src"}, {-1, nullptr}}, {{1, "dst"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "copy_file_range", {{0, "src"}, {-1, nullptr}}, {{1, "dst"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "ftruncate", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "fchmod", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    {{"posix", "nt"}, "fchown", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    /* break-it-confine-reparse head-12 read, private-file class: macOS's descriptor copy (shutil's fast path), a
     * file's space reserved; and (head-16 read) what closes, replaces, moves or locks a descriptor, or changes how
     * another holder reads it (its position, blocking, whether a program inherits it): only the script's own number,
     * or one whose file it may write; a closed or replaced number is the script's no longer (io_call). */
    {{"posix", nullptr}, "_fcopyfile", {{0, "in_fd"}, {-1, nullptr}}, {{1, "out_fd"}, {-1, nullptr}}, nullptr},
    {{"posix", nullptr}, "posix_fallocate", {{-1, nullptr}, {-1, nullptr}}, {{0, "fd"}, {-1, nullptr}}, nullptr},
    /* Its copy is the script's (made.cc): judged first. */
    {{"posix", "nt"}, "dup", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{-1, nullptr}, {-1, nullptr}}, true},
    {{"posix", "nt"}, "dup2", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{1, "fd2"}, {-1, nullptr}}, true},
    {{"posix", "nt"}, "close", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", "nt"}, "lseek", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", "nt"}, "set_blocking", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", "nt"}, "set_inheritable", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "lockf", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"msvcrt", nullptr}, "setmode", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"msvcrt", nullptr}, "locking", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    /* An eventfd's or a timerfd's (Linux): no file, so only the script's own (head-16 read SHOULD-4). */
    {{"posix", nullptr}, "eventfd_read", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{-1, nullptr}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "eventfd_write", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "timerfd_gettime", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{-1, nullptr}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "timerfd_gettime_ns", {{0, "fd"}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{-1, nullptr}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "timerfd_settime", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
    {{"posix", nullptr}, "timerfd_settime_ns", {{-1, nullptr}, {-1, nullptr}}, {{-1, nullptr}, {-1, nullptr}}, nullptr, {{0, "fd"}, {-1, nullptr}}, true},
};

static bool extract_fd(PyObject *value, int &r_fd)
{
  if (value == nullptr) {
    return false;
  }
  PyObject *indexed = nullptr;
  if (PyLong_Check(value)) {
    indexed = value;
  }
  else if (PyIndex_Check(value)) {
    indexed = PyNumber_Index(value);
    if (indexed == nullptr) {
      PyErr_Clear();
      return false;
    }
  }
  else {
    return false;
  }
  const long fd = PyLong_AsLong(indexed);
  const bool err = PyErr_Occurred() != nullptr;
  if (err) {
    PyErr_Clear();
  }
  if (indexed != value) {
    Py_DECREF(indexed);
  }
  if (err) {
    return false;
  }
  r_fd = int(fd);
  return true;
}

/** A descriptor's use by a confined thread: a socket never (raw sends are the network), a private file never, a
 * startup or tool-output file not for a change. */
static int judge_descriptor(PyObject *value, bool write)
{
  int fd = -1;
  if (!extract_fd(value, fd)) {
    return 0;
  }
#ifndef _WIN32
  struct stat info;
  if (fstat(fd, &info) == 0 && S_ISSOCK(info.st_mode) && !(ownership_tracked() && made_descriptor(fd))) {
    /* One of a pair the script made is its own: tracked with Strict script protection only (R-4). */
    return refuse(NETWORK, "a socket's descriptor");
  }
#endif
  const std::optional<std::string> path = descriptor_path(fd);
  if (!path) {
    /* No file (a pipe, a socket, a terminal, an event): only one confined code made (bpy_angelo_guard_confine_made):
     * never Angelo's own (its stdio to the agent runtime, its IPC pipes), which a number can name. Numbers are
     * tracked with Strict script protection only (Head 20 read R-4): off, a pipe or terminal passes, as in 2.0.1. */
    if (!ownership_tracked() || !descriptor_is_open(fd) || made_descriptor(fd)) {
      return 0;
    }
    return refuse(PRIVATE, "a descriptor the script didn't make (one of Angelo's pipes or streams)");
  }
  const char *reason = path_refusal_reason(folders().judge(*path, write));
  return reason ? refuse(reason, path->c_str()) : 0;
}

/** A descriptor a confined thread closes, replaces, moves or locks: its own number; or, unless `strict` (a close or a
 * dup2's target: a script closes or replaces only numbers handed to it), one whose file it may write. */
static int judge_change(PyObject *value, const bool strict)
{
  int fd = -1;
  if (!extract_fd(value, fd)) {
    return 0;
  }
  if (!descriptor_is_open(fd) || made_descriptor(fd)) {
    return 0; /* Not open (the original's own error), or the script's. */
  }
  if (strict || !descriptor_path(fd)) {
    return refuse(PRIVATE, "a descriptor the script didn't make (one of Angelo's pipes or streams)");
  }
  return judge_descriptor(value, true);
}

static PyObject *slot_positional(PyObject *args, const DescriptorSlot &slot)
{
  if (slot.position >= 0 && slot.position < PyTuple_GET_SIZE(args)) {
    return PyTuple_GET_ITEM(args, slot.position);
  }
  return nullptr;
}

static PyObject *slot_keyword(PyObject *kwargs, const DescriptorSlot &slot)
{
  if (kwargs != nullptr && PyDict_Check(kwargs) && slot.keyword != nullptr) {
    return PyDict_GetItemString(kwargs, slot.keyword);
  }
  return nullptr;
}

static int descriptor_argument(PyObject *args, PyObject *kwargs, const DescriptorSlot &slot)
{
  int fd = -1;
  if (PyObject *val = slot_positional(args, slot); extract_fd(val, fd)) {
    return fd;
  }
  if (PyObject *val = slot_keyword(kwargs, slot); extract_fd(val, fd)) {
    return fd;
  }
  return -1;
}

static PyObject *io_call(PyObject *index, PyObject *args, PyObject *kwargs)
{
  const IoWrap &wrap = io_wraps[PyLong_AsSsize_t(index)];
  /* The ownership layer's (`wrap.ownership`): only with Strict script protection, the switch read first, so a copy
   * kept after it turned off costs nothing more (Head 20 read R-4). */
  if (wrap.ownership && !ownership_tracked()) {
    return PyObject_Call(wrap.original, args, kwargs);
  }
  if (confined_now()) {
    const bool strict = strcmp(wrap.name, "close") == 0 || strcmp(wrap.name, "dup2") == 0;
    for (const DescriptorSlot &slot : wrap.changes) {
      for (PyObject *val : {slot_positional(args, slot), slot_keyword(kwargs, slot)}) {
        if (val != nullptr && judge_change(val, strict) != 0) {
          return nullptr;
        }
      }
    }
    for (const DescriptorSlot &slot : wrap.reads) {
      for (PyObject *val : {slot_positional(args, slot), slot_keyword(kwargs, slot)}) {
        if (val != nullptr && judge_descriptor(val, false) != 0) {
          return nullptr;
        }
      }
    }
    for (const DescriptorSlot &slot : wrap.writes) {
      for (PyObject *val : {slot_positional(args, slot), slot_keyword(kwargs, slot)}) {
        if (val != nullptr && judge_descriptor(val, true) != 0) {
          return nullptr;
        }
      }
    }
  }
  if (!wrap.ownership) {
    return PyObject_Call(wrap.original, args, kwargs); /* 2.0.1's descriptor judges: nothing to forget. */
  }
  /* A number closed or replaced is the script's no longer; the target of a dup2 of its own is (made.cc). */
  const bool closes = strcmp(wrap.name, "close") == 0, replaces = strcmp(wrap.name, "dup2") == 0;
  const int closed = (closes || replaces) ? descriptor_argument(args, kwargs, wrap.changes[0]) : -1;
  const bool source_owned = replaces && made_descriptor(descriptor_argument(args, kwargs, wrap.reads[0]));
  const intptr_t closed_handle = closed >= 0 ? descriptor_handle(closed) : -1; /* Windows: read before it closes. */
  PyObject *result = PyObject_Call(wrap.original, args, kwargs);
  if (result != nullptr && closed >= 0) {
    if (closed_handle != -1) {
      forget_handle(closed_handle); /* The handle closed with it (Head 20 read residual). */
    }
    forget_descriptor(closed);
    if (source_owned) {
      note_made_descriptor(closed);
    }
  }
  return result;
}

static PyMethodDef io_definition = {
    "descriptor_io", (PyCFunction)(void (*)(void))io_call, METH_VARARGS | METH_KEYWORDS, nullptr};

/** The descriptor wraps: 2.0.1's judges (`strict_part` false) or the ownership layer's (true, Strict only). */
void install_io_wraps(const bool strict_part)
{
  for (size_t i = 0; i < sizeof(io_wraps) / sizeof(io_wraps[0]); i++) {
    IoWrap &wrap = io_wraps[i];
    if (wrap.ownership != strict_part) {
      continue;
    }
    for (const char *module_name : wrap.modules) {
      if (module_name == nullptr || !still_original(module_name, wrap.name, &wrap.original)) {
        continue; /* One module only (`_fcopyfile`, `lockf`: POSIX's), or nothing (more) to wrap. */
      }
      PyObject *index = PyLong_FromSize_t(i);
      PyObject *wrapper = index ? PyCFunction_NewEx(&io_definition, index, nullptr) : nullptr;
      Py_XDECREF(index);
      if (wrapper != nullptr) {
        if (strict_part) {
          put_in_strict(module_name, wrap.name, wrapper, wrap.original);
          put_in_strict("os", wrap.name, wrapper, wrap.original);
        }
        else {
          put_in(module_name, wrap.name, wrapper, wrap.original);
          put_in("os", wrap.name, wrapper, wrap.original);
        }
      }
      Py_XDECREF(wrapper);
    }
  }
}

}  // namespace blender::angelo_guard
