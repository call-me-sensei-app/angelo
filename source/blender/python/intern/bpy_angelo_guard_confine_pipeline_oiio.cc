/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * OpenImageIO under the confinement (doc/angelo/script_confinement_pipeline.rst): files it finds by itself, judged
 * where they are found.
 *
 * - A name searched in an ImageCache's or TextureSystem's search path: the name, and the name in each folder.
 * - Its color operations use OpenColorIO natively, without the judging IO proxy (pipeline_ocio.cc), so a confined
 *   one resolves its color space, display, view, look and named transform names in the default configuration
 *   (`$OCIO` or the built-in one), and only while `default_config_check` holds: the environment as the regions found
 *   it, and `$OCIO` neither private nor a script's to write; a configuration, a context or an option of the
 *   script's own is refused. `ociofiletransform`'s LUT is made first through the proxy in that configuration.
 *
 * Everything the judges call is OpenImageIO's own, held in C as its module made it (pipeline_ocio_originals.cc).
 */

#include <Python.h>

#include <string>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

namespace {

/** The search folders of an ImageCache or TextureSystem (`holder`), or of the shared ImageCache (null), read with
 * OpenImageIO's own `getattribute`: false when they can't be read (the caller refuses: fail closed). Another kind of
 * holder has none: its names are judged as given. */
bool cache_folders(PyObject *holder, std::vector<std::string> &folders)
{
  folders.clear();
  if (!oiio_originals.ready) {
    return false;
  }
  PyObject *made = nullptr;
  if (holder == nullptr) {
    PyObject *shared = PyTuple_Pack(1, Py_True);
    made = shared ? construct(oiio_originals.image_cache, shared) : nullptr; /* The shared ImageCache. */
    Py_XDECREF(shared);
    holder = made;
  }
  PyObject *getter = holder == nullptr                                                      ? nullptr :
                     PyObject_TypeCheck(holder, (PyTypeObject *)oiio_originals.image_cache) ?
                                                                                 oiio_originals.cache_attribute :
                     PyObject_TypeCheck(holder, (PyTypeObject *)oiio_originals.texture_system) ?
                                                                                 oiio_originals.texture_attribute :
                                                                                 nullptr;
  if (holder != nullptr && getter == nullptr) {
    Py_XDECREF(made);
    PyErr_Clear();
    return true;
  }
  PyObject *value = getter ? PyObject_CallFunction(getter, "Os", holder, "searchpath") : nullptr;
  const bool read = value != nullptr && folder_list_checked(value, folders);
  Py_XDECREF(value);
  Py_XDECREF(made);
  PyErr_Clear();
  return read;
}

/** `attribute(name, value)` or `attribute(name, type, value)` (`holder`: the ImageCache or TextureSystem, or null
 * for the global one): a search path names folders read; a plugin search path loads native code from its folders;
 * a substitute image is read in place of every image; a color configuration, or the `options` that can set any of
 * these, is the script's own (refused). */
int judge_attribute(const Gate &gate, PyObject *args, Py_ssize_t shift, PyObject *holder)
{
  const Py_ssize_t count = PyTuple_GET_SIZE(args) - shift;
  if (count < 2) {
    return 0;
  }
  std::string name;
  if (!gate_text(PyTuple_GET_ITEM(args, shift), name)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  PyObject *value = PyTuple_GET_ITEM(args, PyTuple_GET_SIZE(args) - 1);
  std::vector<std::string> folders;
  if (!folder_list_checked(value, folders)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  if (name.find("plugin_searchpath") != std::string::npos) {
    return folders.empty() ? 0 : refuse(NATIVE, gate.name);
  }
  if (name == "colorconfig" || name == "options") {
    return folders.empty() ? 0 : refuse(COLOR_LIBRARY, gate.name);
  }
  if (name == "substitute_image") {
    std::string file;
    std::vector<std::string> search;
    if (!gate_text(value, file)) {
      return refuse(UNREADABLE_PATH, gate.name);
    }
    if (holder != nullptr && !cache_folders(holder, search)) {
      return refuse(COLOR_UNCHECKED, gate.name);
    }
    return judge_search(file, search, gate.name);
  }
  if (name.size() >= 10 && name.compare(name.size() - 10, 10, "searchpath") == 0) {
    for (const std::string &folder : folders) {
      if (judge_text(folder, false, gate.name) != 0) {
        return -1;
      }
    }
  }
  return 0;
}

/** The ImageBufs a color operation starts with: 2 for `(dst, src, ...)`, 1 for `(src, ...)`. */
Py_ssize_t leading_buffers(PyObject *args)
{
  Py_ssize_t count = 0;
  while (count < 2 && count < PyTuple_GET_SIZE(args) &&
         PyObject_TypeCheck(PyTuple_GET_ITEM(args, count), (PyTypeObject *)oiio_originals.image_buf))
  {
    count++;
  }
  return count;
}

/** A value that names a configuration or a context: text (str, bytes, a bytearray, an os.PathLike) that is not
 * empty, or any ColorConfig (only OpenImageIO's own default, which no argument names, is a script's to use). */
bool names_something(PyObject *value)
{
  if (value == nullptr || value == Py_None || PyBool_Check(value)) {
    return false;
  }
  if (PyObject_TypeCheck(value, (PyTypeObject *)oiio_originals.color_config)) {
    return true;
  }
  if (PyUnicode_Check(value)) {
    return PyUnicode_GET_LENGTH(value) > 0;
  }
  if (PyBytes_Check(value) || PyByteArray_Check(value)) {
    return PyObject_Length(value) > 0;
  }
  const bool path = PyObject_HasAttrString((PyObject *)Py_TYPE(value), "__fspath__");
  PyErr_Clear();
  return path;
}

/** A color operation while confined (colorconvert, ociodisplay, ociolook, ocionamedtransform, ociofiletransform):
 * its names resolve in the default configuration; a configuration or a context of the script's own (`colorconfig`,
 * `context_key`, `context_value`, by keyword or in any position after the names, in every overload) is refused, so
 * OpenColorIO never resolves a file the script steered. `args[0].position`: how many names follow the ImageBufs. */
int judge_color_operation(const Gate &gate, PyObject *args, PyObject *kwargs)
{
  if (!oiio_originals.ready) {
    return refuse(COLOR_UNCHECKED, gate.name); /* Nothing of OpenImageIO's own to tell its arguments by. */
  }
  if (default_config_check(gate) != 0) {
    return -1;
  }
  const Py_ssize_t after = leading_buffers(args) + gate.args[0].position;
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(args); i++) {
    PyObject *value = PyTuple_GET_ITEM(args, i);
    const bool config = PyObject_TypeCheck(value, (PyTypeObject *)oiio_originals.color_config);
    if ((i >= after || config) && names_something(value)) {
      return refuse(COLOR_LIBRARY, gate.name);
    }
  }
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (kwargs != nullptr && PyDict_Next(kwargs, &position, &key, &value)) {
    const std::string keyword = text_of(key);
    const bool config = PyObject_TypeCheck(value, (PyTypeObject *)oiio_originals.color_config);
    if ((config || keyword == "colorconfig" || keyword == "context_key" || keyword == "context_value") &&
        names_something(value))
    {
      return refuse(COLOR_LIBRARY, gate.name);
    }
  }
  return 0;
}

/** `ociofiletransform`'s LUT (the first argument after its ImageBufs, or `name=`), made in the default configuration
 * through the judging proxy as OpenImageIO makes it: the path OpenColorIO resolves is judged. */
int judge_lut(const Gate &gate, PyObject *args, PyObject *kwargs)
{
  if (judge_color_operation(gate, args, kwargs) != 0) {
    return -1;
  }
  const Py_ssize_t at = leading_buffers(args);
  PyObject *value = at < PyTuple_GET_SIZE(args) ? PyTuple_GET_ITEM(args, at) :
                    kwargs != nullptr          ? PyDict_GetItemString(kwargs, "name") :
                                                 nullptr;
  std::string lut;
  if (!gate_text(value, lut)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  return lut.empty() ? 0 : judge_default_lut(gate, lut.c_str());
}

/** `make_texture(mode, input, output, config)`: the input named in the shared cache's search path; in `config` (an
 * ImageSpec, read with OpenImageIO's own `get_string_attribute`), a color configuration of the script's own is
 * refused and the MIP level images are judged. */
int judge_make_texture(const Gate &gate, PyObject *args, PyObject *kwargs)
{
  std::vector<std::string> folders;
  if (!cache_folders(nullptr, folders)) {
    return refuse(COLOR_UNCHECKED, gate.name);
  }
  std::string input;
  if (!gate_text(gate_argument(args, kwargs, 0, gate.args[0]), input)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  if (judge_search(input, folders, gate.name) != 0) {
    return -1;
  }
  PyObject *config = gate_argument(args, kwargs, 0, Arg{3, "config", Role::None});
  if (config == nullptr || config == Py_None) {
    return 0;
  }
  if (!PyObject_TypeCheck(config, (PyTypeObject *)oiio_originals.image_spec)) {
    return refuse(COLOR_UNCHECKED, gate.name);
  }
  auto attribute = [&](const char *name, std::string &text) -> bool {
    PyObject *found = PyObject_CallFunction(oiio_originals.spec_string, "Oss", config, name, "");
    const bool read = found != nullptr && gate_text(found, text);
    Py_XDECREF(found);
    PyErr_Clear();
    return read;
  };
  std::string colorconfig, mipimages;
  if (!attribute("maketx:colorconfig", colorconfig) || !attribute("maketx:mipimages", mipimages)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  if (!builtin_config(colorconfig)) {
    return refuse(COLOR_LIBRARY, gate.name);
  }
  if (default_config_check(gate) != 0) {
    return -1;
  }
  size_t start = 0;
  while (start <= mipimages.size()) {
    const size_t end = mipimages.find(';', start);
    const std::string image = mipimages.substr(start, end == std::string::npos ? std::string::npos : end - start);
    if (!image.empty() && judge_search(image, folders, gate.name) != 0) {
      return -1;
    }
    if (end == std::string::npos) {
      break;
    }
    start = end + 1;
  }
  return 0;
}

/** A file name searched in `holder`'s search path (null: the shared ImageCache's). */
int judge_named(const Gate &gate, PyObject *args, PyObject *kwargs, PyObject *holder, Py_ssize_t shift)
{
  std::vector<std::string> folders;
  if (!cache_folders(holder, folders)) {
    return refuse(COLOR_UNCHECKED, gate.name); /* OpenImageIO's own getattribute unavailable: fail closed. */
  }
  std::string name;
  if (!gate_text(gate_argument(args, kwargs, shift, gate.args[0]), name)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  return judge_search(name, folders, gate.name);
}

/* Cache attributes the bundled OpenImageIO's Python binding crashes reading back (a ustring `getattribute` can't
 * return: the process ends). The private OpenImageIO cases check each against the library itself, and fail once an
 * update fixes it, so the refusal can go. */
const char *const CRASHING_ATTRIBUTES[] = {"substitute_image"};

/** `getattribute(name, ...)` of an ImageCache or TextureSystem: refused while confined for a name that crashes the
 * binding; any other is read as the library reads it. */
int judge_crash_attribute(const Gate &gate, PyObject *args, PyObject *kwargs, Py_ssize_t shift)
{
  std::string name;
  if (!gate_text(gate_argument(args, kwargs, shift, Arg{0, "name", Role::None}), name)) {
    return refuse(UNREADABLE_PATH, gate.name);
  }
  for (const char *crashing : CRASHING_ATTRIBUTES) {
    if (name == crashing) {
      return refuse(LIBRARY_CRASH, gate.name);
    }
  }
  return 0;
}

}  // namespace

int oiio_before(Gate &gate, PyObject **args, PyObject **kwargs, PyObject *self, Py_ssize_t shift)
{
  switch (gate.special) {
    case Special::OiioAttribute:
      return judge_attribute(gate, *args, shift, nullptr);
    case Special::OiioCacheAttribute:
      return judge_attribute(gate, *args, shift, self);
    case Special::OiioCacheName:
      return judge_named(gate, *args, *kwargs, self, shift);
    case Special::OiioSharedName:
      return judge_named(gate, *args, *kwargs, nullptr, shift);
    case Special::OiioCrashAttribute:
      return judge_crash_attribute(gate, *args, *kwargs, shift);
    case Special::OiioColorConfig: {
      /* `ColorConfig(name)`: OpenImageIO reads that configuration and makes processors of its spaces natively; only
       * the default (no name) or a built-in one (`ocio://`) is a script's to use. */
      std::string text;
      if (!gate_text(gate_argument(*args, *kwargs, shift, Arg{0, "filename", Role::None}), text)) {
        return refuse(UNREADABLE_PATH, gate.name);
      }
      if (!builtin_config(text)) {
        return refuse(COLOR_LIBRARY, gate.name);
      }
      return default_config_check(gate);
    }
    case Special::OiioColorOp:
      return judge_color_operation(gate, *args, *kwargs);
    case Special::OiioDefaultConfig:
      return default_config_check(gate);
    case Special::OiioLut:
      return judge_lut(gate, *args, *kwargs);
    case Special::OiioMakeTexture:
      return judge_make_texture(gate, *args, *kwargs);
    default:
      return 0;
  }
}

}  // namespace blender::angelo_guard
