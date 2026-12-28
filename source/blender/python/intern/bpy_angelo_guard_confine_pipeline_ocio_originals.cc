/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What the OpenColorIO judges call (bpy_angelo_guard_confine_pipeline_ocio.cc), held in C as OpenColorIO's module made
 * it: captured before its gates are installed, so no change a script makes to the module or its classes reaches a
 * judge.
 */

#include <Python.h>

#include <cstring>
#include <initializer_list>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

/** What the judges call, as OpenColorIO's module made it (strong references for the process). */
OcioOriginals ocio_originals;

/** The function behind `type.name` in the type's own dict (an instance method's function, a static method's), a new
 * reference, or null. */
static PyObject *own_function(PyObject *type, const char *name)
{
  PyObject *raw = PyType_Check(type) && ((PyTypeObject *)type)->tp_dict ?
                      PyDict_GetItemString(((PyTypeObject *)type)->tp_dict, name) :
                      nullptr; /* Borrowed. */
  if (raw == nullptr) {
    return nullptr;
  }
  if (PyInstanceMethod_Check(raw)) {
    return Py_NewRef(PyInstanceMethod_GET_FUNCTION(raw));
  }
  if (Py_TYPE(raw) == &PyStaticMethod_Type) {
    return PyObject_GetAttrString(raw, "__func__");
  }
  return Py_NewRef(raw);
}

OiioOriginals oiio_originals;
MxOriginals mx_originals;

/** A class the module defines (a new reference), or null. */
static PyObject *module_type(PyObject *names, const char *name)
{
  PyObject *value = names ? PyDict_GetItemString(names, name) : nullptr; /* Borrowed. */
  return value != nullptr && PyType_Check(value) ? Py_NewRef(value) : nullptr;
}

/** Logs that a module's originals were incomplete (its judges then refuse: fail closed). Not for a multi-phase
 * module still empty when it is made, before its classes exist: it is captured again once executed. */
static void capture_incomplete(PyObject *names, const char *module_name)
{
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (names != nullptr && PyDict_Next(names, &position, &key, &value)) {
    if (PyType_Check(value)) {
      fprintf(stderr, "Angelo: %s's own functions were not all found; confined calls to it are refused.\n",
              module_name);
      return;
    }
  }
}

/** OpenImageIO's: the classes its color and cache judges read, and the functions they call, from its own dicts. */
static void oiio_capture(PyObject *module)
{
  PyObject *names = PyModule_GetDict(module); /* Borrowed. */
  OiioOriginals o;
  o.color_config = module_type(names, "ColorConfig");
  o.image_cache = module_type(names, "ImageCache");
  o.texture_system = module_type(names, "TextureSystem");
  o.image_buf = module_type(names, "ImageBuf");
  o.image_spec = module_type(names, "ImageSpec");
  o.image_input = module_type(names, "ImageInput");
  o.image_output = module_type(names, "ImageOutput");
  o.configname = o.color_config ? own_function(o.color_config, "configname") : nullptr;
  o.cache_attribute = o.image_cache ? own_function(o.image_cache, "getattribute") : nullptr;
  o.texture_attribute = o.texture_system ? own_function(o.texture_system, "getattribute") : nullptr;
  o.spec_string = o.image_spec ? own_function(o.image_spec, "get_string_attribute") : nullptr;
  o.ready = o.color_config && o.configname && o.image_cache && o.texture_system && o.cache_attribute &&
            o.texture_attribute && o.image_buf && o.image_spec && o.spec_string && o.image_input && o.image_output;
  PyErr_Clear();
  if (o.ready) {
    oiio_originals = o; /* Held for the process. */
    return;
  }
  for (PyObject *taken : {o.color_config, o.image_cache, o.texture_system, o.image_buf, o.image_spec, o.image_input,
                          o.image_output, o.configname, o.cache_attribute, o.texture_attribute, o.spec_string})
  {
    Py_XDECREF(taken);
  }
  capture_incomplete(names, "OpenImageIO");
}

/** MaterialX's (`PyMaterialXFormat`): its path classes and their own `asString`, and its read options' class. */
static void mx_capture(PyObject *module)
{
  PyObject *names = PyModule_GetDict(module); /* Borrowed. */
  MxOriginals o;
  o.file_path = module_type(names, "FilePath");
  o.search_path = module_type(names, "FileSearchPath");
  o.read_options = module_type(names, "XmlReadOptions");
  o.file_path_text = o.file_path ? own_function(o.file_path, "asString") : nullptr;
  o.search_path_text = o.search_path ? own_function(o.search_path, "asString") : nullptr;
  o.ready = o.file_path && o.search_path && o.read_options && o.file_path_text && o.search_path_text;
  PyErr_Clear();
  if (o.ready) {
    mx_originals = o; /* Held for the process. */
    return;
  }
  for (PyObject *taken : {o.file_path, o.search_path, o.read_options, o.file_path_text, o.search_path_text}) {
    Py_XDECREF(taken);
  }
  capture_incomplete(names, "MaterialX");
}

PyObject *construct(PyObject *type, PyObject *args)
{
  PyTypeObject *made_type = PyType_Check(type) ? (PyTypeObject *)type : nullptr;
  if (made_type == nullptr || made_type->tp_new == nullptr) {
    PyErr_SetString(PyExc_TypeError, "not a class Angelo can construct");
    return nullptr;
  }
  PyObject *made = made_type->tp_new(made_type, args, nullptr);
  if (made != nullptr && Py_TYPE(made) == made_type && made_type->tp_init != nullptr &&
      made_type->tp_init(made, args, nullptr) < 0)
  {
    Py_CLEAR(made);
  }
  return made;
}

void special_capture(PyObject *module, const char *module_name)
{
  if (strcmp(module_name, "OpenImageIO.OpenImageIO") == 0 && !oiio_originals.ready) {
    oiio_capture(module);
    return;
  }
  if (strcmp(module_name, "MaterialX.PyMaterialXFormat") == 0 && !mx_originals.ready) {
    mx_capture(module);
    return;
  }
  if (ocio_originals.ready || strcmp(module_name, "PyOpenColorIO.PyOpenColorIO") != 0) {
    return;
  }
  PyObject *names = PyModule_GetDict(module); /* Borrowed. */
  OcioOriginals o;
  o.config = module_type(names, "Config");
  o.baker = module_type(names, "Baker");
  o.proxy_base = module_type(names, "PyConfigIOProxy");
  o.file_transform = module_type(names, "FileTransform");
  o.missing = module_type(names, "ExceptionMissingFile");
  o.context = module_type(names, "Context");
  if (o.config && o.baker && o.proxy_base && o.file_transform && o.missing && o.context) {
    o.proxy_init = own_function(o.proxy_base, "__init__");
    o.deepcopy = own_function(o.config, "__deepcopy__");
    o.get_proxy = own_function(o.config, "getConfigIOProxy");
    o.set_proxy = own_function(o.config, "setConfigIOProxy");
    o.baker_get_config = own_function(o.baker, "getConfig");
    o.baker_deepcopy = own_function(o.baker, "__deepcopy__");
    o.baker_set_config = own_function(o.baker, "setConfig");
    o.from_file = own_function(o.config, "CreateFromFile");
    o.from_builtin = own_function(o.config, "CreateFromBuiltinConfig");
    o.file_transform_init = own_function(o.file_transform, "__init__");
    o.file_transform_new = ((PyTypeObject *)o.file_transform)->tp_new;
    o.get_processor = own_function(o.config, "getProcessor");
    o.get_search_path = own_function(o.config, "getSearchPath");
    o.get_working_dir = own_function(o.config, "getWorkingDir");
    o.forward = Py_XNewRef(PyDict_GetItemString(names, "TRANSFORM_DIR_FORWARD"));
    o.ready = o.proxy_init && o.deepcopy && o.get_proxy && o.set_proxy && o.baker_get_config && o.baker_deepcopy &&
              o.baker_set_config && o.from_file && o.from_builtin && o.file_transform_init && o.file_transform_new &&
              o.get_processor && o.forward && o.get_search_path && o.get_working_dir;
  }
  PyErr_Clear();
  if (o.ready) {
    ocio_originals = o; /* Held for the process. */
    return;
  }
  for (PyObject *taken : {o.config, o.baker, o.proxy_base, o.file_transform, o.missing, o.context, o.proxy_init,
                          o.deepcopy,
                          o.get_proxy, o.set_proxy, o.baker_get_config, o.baker_deepcopy, o.baker_set_config,
                          o.from_file, o.from_builtin, o.file_transform_init, o.get_processor, o.forward,
                          o.get_search_path, o.get_working_dir})
  {
    Py_XDECREF(taken);
  }
  capture_incomplete(names, "OpenColorIO"); /* Every judge refuses (fail closed). */
}

/** `FileTransform(src=lut)` made with the class's own constructor, a new reference or null. */
PyObject *ocio_file_transform(PyObject *lut)
{
  PyObject *empty = PyTuple_New(0);
  PyTypeObject *type = (PyTypeObject *)ocio_originals.file_transform;
  PyObject *made = empty ? ocio_originals.file_transform_new(type, empty, nullptr) : nullptr;
  PyObject *self = made ? PyTuple_Pack(1, made) : nullptr;
  PyObject *keywords = self ? Py_BuildValue("{s:O}", "src", lut) : nullptr;
  PyObject *done = keywords ? PyObject_Call(ocio_originals.file_transform_init, self, keywords) : nullptr;
  Py_XDECREF(keywords);
  Py_XDECREF(self);
  Py_XDECREF(empty);
  if (done == nullptr) {
    Py_CLEAR(made);
  }
  Py_XDECREF(done);
  return made;
}

}  // namespace blender::angelo_guard
