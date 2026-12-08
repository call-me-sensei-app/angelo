/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Cycles' file functions (`_cycles.denoise`, `merge`, `maketx`; doc/angelo/script_confinement.rst, "What a confined
 * script is refused"): they read and write images natively, through OpenImageIO, past Blender's file gate. For a
 * confined caller the function's own gate decides first, where the confinement seals it (a script's own call is refused
 * as native code; Cycles' operators, which Blender dispatches, pass), so a sealed call is refused for that reason and
 * never first for a path. Past it:
 *
 * - `denoise` and `merge` are refused outright, nothing read or written: each writes its output through a temporary
 *   file it makes beside the path it is given and renames onto that path (OpenImageIO's writer), so where it lands is
 *   decided by the folder entries at write time, not by the path a check could judge before the call (a link resolved
 *   then names another folder than the one written later). Unconfined callers (Cycles' Denoise Animation and Merge
 *   Images operators run from the interface, Angelo's own code) are unaffected;
 * - `maketx` reads and writes in the folders `resolve_tx` derives (image_maketx.cpp): `cache_dir` (relative to the
 *   image's folder unless absolute), and the image folder's `blender_tx`, read as a cached candidate and written
 *   when no `cache_dir` is given; the temporary file it renames into place lies beside its output. Each is judged as
 *   Cycles will use it, and the very values judged are the ones Cycles gets.
 *
 * Unconfined callers (Angelo's own code, the person's) call Cycles with their arguments as given.
 */

#include <Python.h>

#include <cstring>
#include <filesystem>
#include <string>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_remote.hh" /* utf8_to_wide */

namespace blender::angelo_guard {

namespace {

enum Function { DENOISE, MERGE, MAKETX, FUNCTION_COUNT };
const char *const NAMES[FUNCTION_COUNT] = {"denoise", "merge", "maketx"};
PyObject *originals[FUNCTION_COUNT] = {nullptr, nullptr, nullptr};
PyMethodDef definitions[FUNCTION_COUNT];

/** A copy of `args` and `kwargs`, handed on to Cycles as judged (new references; null on failure). */
struct Arguments {
  PyObject *args = nullptr;
  PyObject *kwargs = nullptr;

  Arguments(PyObject *given_args, PyObject *given_kwargs)
  {
    /* A new tuple, never the caller's (a slice of a whole tuple can be that tuple itself). */
    const Py_ssize_t size = PyTuple_GET_SIZE(given_args);
    args = PyTuple_New(size);
    for (Py_ssize_t i = 0; args != nullptr && i < size; i++) {
      PyTuple_SET_ITEM(args, i, Py_NewRef(PyTuple_GET_ITEM(given_args, i)));
    }
    kwargs = given_kwargs ? PyDict_Copy(given_kwargs) : PyDict_New();
  }
  ~Arguments()
  {
    Py_XDECREF(args);
    Py_XDECREF(kwargs);
  }
  bool ok() const
  {
    return args != nullptr && kwargs != nullptr;
  }
  /** The argument at `index` or named `name` (borrowed), or null when not given. */
  PyObject *get(const Py_ssize_t index, const char *name) const
  {
    if (index < PyTuple_GET_SIZE(args)) {
      return PyTuple_GET_ITEM(args, index);
    }
    return PyDict_GetItemString(kwargs, name);
  }
};

/* Cycles' own path rules (util/path.cpp `path_dirname`, `path_join`, `path_is_relative`), so the folder judged is
 * the folder Cycles uses: a backslash separates only on Windows, and there a path with a root but no drive
 * (`\tx`) is relative and joined to the image's folder. */
#ifdef _WIN32
constexpr char SEPARATORS[] = "/\\";
constexpr char DIR_SEP = '\\';
#else
constexpr char SEPARATORS[] = "/";
constexpr char DIR_SEP = '/';
#endif

std::string cycles_dirname(const std::string &path)
{
  const size_t index = path.find_last_of(SEPARATORS);
  if (index == std::string::npos) {
    return "";
  }
#ifndef _WIN32
  if (index == 0 && path.size() > 1) {
    return std::string(1, DIR_SEP);
  }
#endif
  return path.substr(0, index);
}

bool is_separator(const char c)
{
  return std::strchr(SEPARATORS, c) != nullptr;
}

std::string cycles_join(const std::string &dir, const std::string &file)
{
  if (dir.empty()) {
    return file;
  }
  if (file.empty()) {
    return dir;
  }
  std::string result = dir;
  if (!is_separator(result.back()) && !is_separator(file[0])) {
    result += DIR_SEP;
  }
  return result + file;
}

/** Cycles' `path_is_relative`, its path decoded as Cycles decodes it (UTF-8; Windows: to wide text, never the
 * process's code page). -1 with a Python error when the text can't be decoded (Cycles would read another name). */
int cycles_is_relative(const std::string &path, bool *r_relative)
{
#ifdef _WIN32
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    PyErr_SetString(PyExc_ValueError, "maketx: a cache folder that isn't valid UTF-8");
    return -1;
  }
  *r_relative = std::filesystem::path(wide).is_relative();
#else
  *r_relative = std::filesystem::path(path).is_relative();
#endif
  return 0;
}

int judge_text(const std::string &path, const bool write)
{
  PyObject *text = PyUnicode_DecodeFSDefaultAndSize(path.c_str(), Py_ssize_t(path.size()));
  if (text == nullptr) {
    return -1;
  }
  const int result = judge_entry_path(text, write);
  Py_DECREF(text);
  return result;
}

/** `maketx`: the image read, and the folders `resolve_tx` reads and writes `.tx` files in. */
int judge_maketx(const Arguments &arguments)
{
  PyObject *filepath = arguments.get(0, "filepath");
  if (filepath == nullptr || !PyUnicode_Check(filepath)) {
    return 0; /* Cycles refuses it itself ("s"), before any file is touched. */
  }
  if (judge_entry_path(filepath, false) != 0) {
    return -1;
  }
  const char *image = PyUnicode_AsUTF8(filepath);
  if (image == nullptr) {
    return -1;
  }
  const std::string folder = cycles_dirname(image);
  PyObject *cache = arguments.get(3, "cache_dir");
  const char *cache_text = cache != nullptr && PyUnicode_Check(cache) ? PyUnicode_AsUTF8(cache) : "";
  if (cache_text == nullptr) {
    return -1;
  }
  const std::string cache_dir(cache_text);
  constexpr char DEFAULT_CACHE[] = "blender_tx";
  if (!cache_dir.empty()) {
    bool relative = false;
    if (cycles_is_relative(cache_dir, &relative) != 0 ||
        judge_text(relative ? cycles_join(folder, cache_dir) : cache_dir, true) != 0)
    {
      return -1;
    }
  }
  /* The default folder: written when no cache_dir is given, else only read as a cached candidate. */
  if (cache_dir != DEFAULT_CACHE && judge_text(cycles_join(folder, DEFAULT_CACHE), cache_dir.empty()) != 0) {
    return -1;
  }
  return 0;
}

PyObject *cycles_call(PyObject *index, PyObject *args, PyObject *kwargs)
{
  const Function function = Function(PyLong_AsSsize_t(index));
  if (!confined_now()) {
    return PyObject_Call(originals[function], args, kwargs);
  }
  /* The function's own gate first, where the confinement seals it (a script's own call to a render engine's internal
   * is refused as native code, whatever its paths): an empty call reaches that gate, which decides before Cycles
   * parses anything. Ungated, Cycles' own parsing refuses the empty call (TypeError) before touching any file, and
   * only then are the paths judged below. So a sealed call is refused for the seal's reason, never first for a path. */
  PyObject *probe = PyObject_CallNoArgs(originals[function]);
  if (probe != nullptr) {
    Py_DECREF(probe);
    PyErr_Format(PyExc_TypeError, "%s: its arguments are required", NAMES[function]);
    return nullptr; /* Never expected: Cycles requires arguments. Nothing is called with the script's. */
  }
  if (!PyErr_ExceptionMatches(PyExc_TypeError)) {
    return nullptr; /* The gate's refusal (or another error), as raised. */
  }
  PyErr_Clear();
  if (function == DENOISE || function == MERGE) {
    /* Closed, whatever the paths (see the file comment): the write lands through a temporary file and a rename the
     * call makes later, which no check made now can bind. The same refusal as the seal's where it closes them. */
    const std::string what = std::string("_cycles.") + NAMES[function] +
                             ": Cycles' standalone file writer (denoise, merge), which writes through a temporary "
                             "file beside the path it is given: not available to agent scripts";
    refuse(NATIVE, what.c_str());
    return nullptr;
  }
  Arguments arguments(args, kwargs);
  if (!arguments.ok() || judge_maketx(arguments) != 0) {
    return nullptr;
  }
  return PyObject_Call(originals[function], arguments.args, arguments.kwargs);
}

}  // namespace

void install_cycles_entries()
{
  PyObject *module = PyImport_ImportModule("_cycles");
  if (module == nullptr) {
    PyErr_Clear();
    return; /* A build without Cycles. */
  }
  for (int i = 0; i < FUNCTION_COUNT; i++) {
    if (originals[i] != nullptr) {
      continue; /* Once: never adopt what the attribute holds later. */
    }
    PyObject *current = PyObject_GetAttrString(module, NAMES[i]);
    if (current == nullptr) {
      PyErr_Clear();
      continue;
    }
    originals[i] = current; /* Kept for the life of the process. */
    definitions[i] = {NAMES[i], (PyCFunction)(void (*)(void))cycles_call, METH_VARARGS | METH_KEYWORDS, nullptr};
    PyObject *key = PyLong_FromLong(i);
    PyObject *wrapper = key ? PyCFunction_NewEx(&definitions[i], key, nullptr) : nullptr;
    Py_XDECREF(key);
    if (wrapper != nullptr) {
      put_in("_cycles", NAMES[i], wrapper, current);
    }
    Py_XDECREF(wrapper);
  }
  Py_DECREF(module);
  PyErr_Clear();
}

}  // namespace blender::angelo_guard
