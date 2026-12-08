/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Reading a pipeline gate's file arguments (bpy_angelo_guard_confine_wrap_pipeline.cc): the text a library's binding
 * would read as a path. A value it may take as one that Angelo can't read (a bytearray, text holding a null
 * character, an os.PathLike that fails, a MaterialX path whose text only a Python override gives) is never taken as
 * naming nothing: `gate_text` says so, and the gate refuses it.
 */

#include <Python.h>

#include <cctype>
#include <cstring>
#include <string>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

/* The colour libraries' refusals (declared in pipeline.hh; listed with the others in confine.cc). */
const char *const COLOR_LIBRARY =
    "An agent script can't give OpenImageIO a colour configuration, context or option of its own, or have "
    "OpenColorIO merge or pack configurations. OpenImageIO's colour work uses the default configuration; for a "
    "configuration of your own, apply a PyOpenColorIO processor to the pixels.";
const char *const COLOR_UNCHECKED =
    "An agent script can't make this OpenColorIO or OpenImageIO call: Angelo couldn't check which files it would "
    "read.";
/* A library call that crashes the bundled library (refused while confined: a crash costs the person their work). */
const char *const LIBRARY_CRASH =
    "An agent script can't call this OpenImageIO function: in the version Angelo bundles it crashes the app. To read "
    "an image's details, use ImageInput.open(path).spec() or ImageCache.get_imagespec(path).";
/* A subclass the bundled library's type frees with the wrong allocator (refused while confined, as a crash). */
const char *const LIBRARY_SUBCLASS =
    "An agent script can't make an object of its own subclass of this library class: in the version Angelo bundles, "
    "such an object crashes the app when it is freed. Use the library's class itself.";
const char *const UNREADABLE_PATH =
    "An agent script can't name a file with a value Angelo can't read as a path, such as a bytearray or text "
    "with a null character. Use a plain string.";

const char *install_failure_reason(const std::string &failure)
{
  const std::string module = failure.substr(0, failure.find(':'));
  return colour_module_name(module.c_str()) ? COLOR_UNCHECKED : NATIVE;
}

std::string install_failure_detail(const std::string &failure)
{
  return failure + " (a check that could not be installed)";
}

std::string text_of(PyObject *value)
{
  std::string text;
  if (value == nullptr) {
    return text;
  }
  if (PyUnicode_Check(value)) {
    if (const char *utf8 = PyUnicode_AsUTF8(value)) {
      text = utf8;
    }
  }
  else if (PyBytes_Check(value)) {
    text.assign(PyBytes_AS_STRING(value), size_t(PyBytes_GET_SIZE(value)));
  }
  PyErr_Clear();
  return text;
}

/** MaterialX's own `asString` for a `FilePath`/`FileSearchPath` (a native method found on the value's type, never a
 * Python override a script's subclass defines), or null. */
static PyObject *native_as_string(PyObject *value)
{
  if (!mx_originals.ready) {
    return nullptr;
  }
  if (PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.file_path)) {
    return PyObject_CallOneArg(mx_originals.file_path_text, value); /* By MRO: a subclass's override never runs. */
  }
  if (PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.search_path)) {
    return PyObject_CallOneArg(mx_originals.search_path_text, value);
  }
  return nullptr;
}

/** A value MaterialX's binding may take as a path whose text Angelo can't read with MaterialX's own code (its module
 * made no originals). */
static bool unreadable_materialx(PyObject *value)
{
  if (mx_originals.ready) {
    return false;
  }
  PyObject *mro = Py_TYPE(value)->tp_mro;
  for (Py_ssize_t i = 0; mro != nullptr && i < PyTuple_GET_SIZE(mro); i++) {
    const char *name = ((PyTypeObject *)PyTuple_GET_ITEM(mro, i))->tp_name;
    if (name != nullptr && strncmp(name, "MaterialX.", 10) == 0) {
      return true;
    }
  }
  return false;
}

bool gate_text(PyObject *value, std::string &text)
{
  bool recognised = false;
  return gate_text(value, text, recognised);
}

bool gate_text(PyObject *value, std::string &text, bool &recognised)
{
  text.clear();
  recognised = false;
  if (value == nullptr || value == Py_None) {
    return true;
  }
  if (PyByteArray_Check(value) || PyMemoryView_Check(value)) {
    return false; /* A binding's string caster may take it; Angelo reads no path from it. */
  }
  if (PyUnicode_Check(value)) {
    Py_ssize_t size = 0;
    const char *utf8 = PyUnicode_AsUTF8AndSize(value, &size);
    if (utf8 == nullptr) {
      PyErr_Clear();
      return false;
    }
    text.assign(utf8, size_t(size));
    recognised = true;
    return text.find('\0') == std::string::npos; /* A native open would stop at it: another file. */
  }
  if (PyBytes_Check(value)) {
    text.assign(PyBytes_AS_STRING(value), size_t(PyBytes_GET_SIZE(value)));
    recognised = true;
    return text.find('\0') == std::string::npos;
  }
  if (PyObject_HasAttrString((PyObject *)Py_TYPE(value), "__fspath__")) {
    PyObject *path = PyOS_FSPath(value);
    const bool readable = path != nullptr && (PyUnicode_Check(path) || PyBytes_Check(path)) &&
                          gate_text(path, text);
    Py_XDECREF(path);
    PyErr_Clear();
    recognised = readable; /* Read once, here: whatever the object answers later, the binding never asks it. */
    return readable;
  }
  if (PyObject *string = native_as_string(value)) {
    const bool readable = PyUnicode_Check(string) && gate_text(string, text);
    Py_DECREF(string);
    recognised = readable;
    return readable;
  }
  if (PyErr_Occurred() || unreadable_materialx(value)) {
    PyErr_Clear();
    return false; /* MaterialX's own asString failed, or there is none to call. */
  }
  return true; /* No path (an ImageSpec where an overload takes one): nothing to judge. */
}

std::string path_text(PyObject *value)
{
  if (value == nullptr || value == Py_None) {
    return {};
  }
  if (PyUnicode_Check(value) || PyBytes_Check(value)) {
    return text_of(value);
  }
  std::string text;
  if (PyObject *path = PyOS_FSPath(value)) {
    text = text_of(path);
    Py_DECREF(path);
  }
  else {
    PyErr_Clear();
    /* MaterialX's FilePath and FileSearchPath, through MaterialX's own native method. */
    if (PyObject *string = native_as_string(value)) {
      text = text_of(string);
      Py_DECREF(string);
    }
  }
  PyErr_Clear();
  return text;
}

static void split_into(const std::string &text, std::vector<std::string> &out)
{
#ifdef _WIN32
  const char *separators = ";";
#else
  const char *separators = ":;";
#endif
  size_t start = 0;
  while (start <= text.size()) {
    const size_t end = text.find_first_of(separators, start);
    const std::string part = text.substr(start, end == std::string::npos ? std::string::npos : end - start);
    if (!part.empty()) {
      out.push_back(part);
    }
    if (end == std::string::npos) {
      break;
    }
    start = end + 1;
  }
}

bool folder_list_checked(PyObject *value, std::vector<std::string> &folders)
{
  folders.clear();
  if (value == nullptr || value == Py_None) {
    return true;
  }
  std::string text;
  if (PyUnicode_Check(value) || PyBytes_Check(value) || PyByteArray_Check(value) ||
      PyObject_HasAttrString((PyObject *)Py_TYPE(value), "__fspath__") ||
      (mx_originals.ready && (PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.file_path) ||
                              PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.search_path))) ||
      unreadable_materialx(value))
  {
    PyErr_Clear();
    const bool readable = gate_text(value, text);
    split_into(text, folders);
    return readable;
  }
  PyErr_Clear();
  PyObject *iterator = PyObject_GetIter(value);
  if (iterator == nullptr) {
    PyErr_Clear();
    return false; /* Neither text nor folders Angelo can read: never taken as naming none. */
  }
  bool readable = true;
  while (PyObject *item = PyIter_Next(iterator)) {
    readable = gate_text(item, text) && readable;
    split_into(text, folders);
    Py_DECREF(item);
  }
  if (PyErr_Occurred()) {
    readable = false; /* An iterator that raised part way: what the binding reads can't be told. */
  }
  Py_DECREF(iterator);
  PyErr_Clear();
  return readable;
}


/** A URL's scheme (`ocio://`, `https:`): a native reader would open it with no audit event (intern.hh). */
bool names_a_url(const char *path)
{
  if (path == nullptr || !isalpha(static_cast<unsigned char>(path[0]))) {
    return false;
  }
  size_t length = 1;
  while (isalnum(static_cast<unsigned char>(path[length])) || path[length] == '+' || path[length] == '-' ||
         path[length] == '.' || path[length] == ',')
  {
    length++;
  }
  return path[length] == ':' && length >= 2;
}

}  // namespace blender::angelo_guard
