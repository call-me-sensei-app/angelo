/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>

#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>

#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

enum class Kind {
  File,
  Process,
  Native,
  Guard,
  Thread,
  Import,
  SetAttr,
  Network,
  Startup,
  ProcessState,
  Environment,
  Signal
};

/** A path argument: its index, how it is used, and the index of its folder descriptor (-1: none). */
struct PathArg {
  int index;
  char role; /* 'o': open (read or write by its mode), 'r', 'w': its bytes written, 'm': made, removed or its
              * mode, owner, times or flags changed (judged as a write, never recorded), 'v': something moved here,
              * 'l': a link made here, 's': a link's source, 't': a link's target, 'f': a descriptor, 'g': a glob
              * pattern's folder, 'd': an sqlite database. What the record keeps of each: changes.hh. */
  int dir_fd;
  WriteIntent intent = WriteIntent::Unknown;
};

struct Event {
  Kind kind;
  PathArg paths[2] = {{-1, 0, -1}, {-1, 0, -1}};
};

const std::unordered_map<std::string_view, Event> &events();
std::optional<Kind> family(const char *event);
bool handled_first_char(const char *event);
std::string import_arg(PyObject *args, Py_ssize_t index);
int judge(const char *name, const Event &event, PyObject *args);
int judge_file_event(const Event &event, const char *name, PyObject *args);
/** For confined shutil.move, return the checked effective destination when only rename may run. */
int shutil_move_preflight(PyObject *paths, std::optional<std::string> &rename_to);
PyObject *call_os_open_with_facts(PyObject *original, PyObject *args, PyObject *kwargs);

}  // namespace blender::angelo_guard
