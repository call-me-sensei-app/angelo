/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The pipeline libraries' special cases (doc/angelo/script_confinement_pipeline.rst): files a library finds by
 * itself, from a search path, a document's XIncludes or a color configuration, judged where they are found.
 *
 * - A name searched in folders (OSL queries, OpenImageIO's caches, MaterialX's readers): the name, and the name in
 *   each folder, judged.
 * - MaterialX follows XIncludes with a reader function held in its read options: a confined call's options hold the
 *   gated reader, and the options' own attribute gives it to a confined script.
 * - OpenColorIO reads LUTs when a processor is made, found through a configuration's search paths: a confined
 *   call's configurations are copies that read every LUT through a judging IO proxy (OpenColorIO's own hook for
 *   archived configurations), so the path OpenColorIO resolved is judged (pipeline_ocio.cc). OpenImageIO's color
 *   operations use OpenColorIO without the proxy, so a confined one uses only the default configuration
 *   (pipeline_oiio.cc).
 */

#include <Python.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <sys/stat.h>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

static PyObject *loaded(const char *module_name)
{
  PyObject *module = PyDict_GetItemString(PyImport_GetModuleDict(), module_name); /* Borrowed. */
  return module;
}

/* -------------------------------------------------------------------- */
/** \name MaterialX
 * \{ */

static PyObject *xinclude_property = nullptr; /* The original `XmlReadOptions.readXIncludeFunction`. */

/** The gated `readFromXmlFileBase` (a new reference), or null: the gate object itself, never looked up on the module
 * (a script may rebind the module's name). */
static PyObject *gated_xml_reader()
{
  for (size_t i = 0; i < gate_count; i++) {
    const Gate &gate = gates[i];
    if (gate.owner == nullptr && strcmp(gate.name, "readFromXmlFileBase") == 0 && gate.object != nullptr) {
      return Py_NewRef(gate.object);
    }
  }
  return nullptr;
}

/** A reader the agent's own code may keep: its own function (confined) or the gate. */
static bool kept_reader(PyObject *reader)
{
  if (reader == nullptr || reader == Py_None) {
    return false;
  }
  if (PyMethod_Check(reader)) {
    reader = PyMethod_GET_FUNCTION(reader);
  }
  return PyFunction_Check(reader) || Py_TYPE(reader) == &gate_type;
}

static PyObject *xinclude_get(PyObject * /*self*/, PyObject *options)
{
  descrgetfunc get = Py_TYPE(xinclude_property)->tp_descr_get;
  PyObject *reader = get(xinclude_property, options, (PyObject *)Py_TYPE(options));
  if (reader != nullptr && confined_now() && !kept_reader(reader)) {
    /* MaterialX's native reader would read any file: a confined script gets the gated one, or nothing. */
    PyObject *gated = gated_xml_reader();
    Py_SETREF(reader, gated);
    if (reader == nullptr) {
      refuse(NATIVE, "readXIncludeFunction");
    }
  }
  return reader;
}

static PyObject *xinclude_set(PyObject * /*self*/, PyObject *args)
{
  PyObject *options, *value;
  if (!PyArg_ParseTuple(args, "OO", &options, &value)) {
    return nullptr;
  }
  descrsetfunc set = Py_TYPE(xinclude_property)->tp_descr_set;
  if (set(xinclude_property, options, value) != 0) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyMethodDef xinclude_get_definition = {"readXIncludeFunction", xinclude_get, METH_O, nullptr};
static PyMethodDef xinclude_set_definition = {"readXIncludeFunction", xinclude_set, METH_VARARGS, nullptr};

bool special_entry(PyObject *value)
{
  return value != nullptr && PyCFunction_Check(value) &&
         (((PyCFunctionObject *)value)->m_ml == &xinclude_get_definition ||
          ((PyCFunctionObject *)value)->m_ml == &xinclude_set_definition);
}

bool special_xinclude_installed()
{
  return xinclude_property != nullptr;
}

static void install_xinclude_property(PyObject *module)
{
  /* MaterialX's own class, as its module made it (captured before the gates: pipeline_ocio_originals.cc). */
  PyObject *type = mx_originals.ready ? Py_NewRef(mx_originals.read_options) :
                                        Py_XNewRef(PyDict_GetItemString(PyModule_GetDict(module), "XmlReadOptions"));
  PyObject *names = type && PyType_Check(type) ? ((PyTypeObject *)type)->tp_dict : nullptr;
  PyObject *raw = names ? PyDict_GetItemString(names, "readXIncludeFunction") : nullptr;
  if (raw != nullptr && xinclude_property == nullptr && Py_TYPE(raw)->tp_descr_get && Py_TYPE(raw)->tp_descr_set) {
    PyObject *getter = PyCFunction_New(&xinclude_get_definition, nullptr);
    PyObject *setter = PyCFunction_New(&xinclude_set_definition, nullptr);
    PyObject *property = getter && setter ? PyObject_CallFunctionObjArgs((PyObject *)&PyProperty_Type, getter,
                                                                         setter, nullptr) :
                                            nullptr;
    if (property != nullptr) {
      xinclude_property = Py_NewRef(raw);
      PyObject_SetAttrString(type, "readXIncludeFunction", property);
    }
    Py_XDECREF(property);
    Py_XDECREF(getter);
    Py_XDECREF(setter);
  }
  Py_XDECREF(type);
  PyErr_Clear();
}

/** The read options a confined MaterialX read runs with: XIncludes through the gated reader. */
static int gate_xincludes(const Gate &gate, PyObject **args, PyObject **kwargs)
{
  const Arg &arg = gate.args[2];
  PyObject *options = gate_argument(*args, *kwargs, 0, arg);
  PyObject *module = loaded("MaterialX.PyMaterialXFormat");
  PyObject *reader = gated_xml_reader();
  if (module == nullptr || reader == nullptr || xinclude_property == nullptr) {
    Py_XDECREF(reader);
    return refuse(NATIVE, gate.name); /* No gated reader to give MaterialX: fail closed. */
  }
  PyObject *made = nullptr;
  if (options == nullptr || options == Py_None) {
    /* MaterialX's own read options class, held in C, made without its metaclass's `__call__`. */
    PyObject *empty = mx_originals.ready ? PyTuple_New(0) : nullptr;
    made = empty ? construct(mx_originals.read_options, empty) : nullptr;
    Py_XDECREF(empty);
    if (made == nullptr) {
      PyErr_Clear();
      Py_XDECREF(reader);
      return refuse(COLOR_UNCHECKED, gate.name);
    }
    options = made;
  }
  int result = -1;
  if (options != nullptr) {
    descrgetfunc get = Py_TYPE(xinclude_property)->tp_descr_get;
    PyObject *current = get(xinclude_property, options, (PyObject *)Py_TYPE(options));
    int set = current != nullptr ? 0 : -1;
    if (current != nullptr && !kept_reader(current)) {
      set = Py_TYPE(xinclude_property)->tp_descr_set(xinclude_property, options, reader);
    }
    Py_XDECREF(current);
    /* The options the read runs with, in the call's own argument or as its keyword (MaterialX's default when the call
     * gives none): refused, never dispatched, when either step fails. */
    if (set == 0 && !PyErr_Occurred() && put_argument(args, kwargs, 0, arg, options, true) == 0) {
      result = 0;
    }
  }
  Py_XDECREF(made);
  Py_DECREF(reader);
  return result;
}

/** \} */

int special_before(Gate &gate, PyObject **args, PyObject **kwargs)
{
  const Py_ssize_t shift = gate.kind == Kind::Function || gate.kind == Kind::Static ? 0 : 1;
  PyObject *self = shift ? PyTuple_GET_ITEM(*args, 0) : nullptr;
  switch (gate.special) {
    case Special::None:
      return 0;
    case Special::Refuse:
      return refuse(NATIVE, gate.name);
    case Special::RefuseGlobal:
      return refuse(GUARD, gate.name);
    case Special::RefuseProgram:
      return refuse(PROGRAMS, gate.name);
    case Special::RefuseProcess:
      return refuse(PROCESS, gate.name);
    case Special::RefuseCrash:
      return refuse(LIBRARY_CRASH, gate.name);
    case Special::RefuseUnchecked:
    case Special::RefuseUnclassified:
      return refuse(COLOR_UNCHECKED, gate.name);
    case Special::SearchName: {
      std::vector<std::string> folders;
      std::string name;
      if (!folder_list_checked(gate_argument(*args, *kwargs, shift, gate.args[1]), folders) ||
          !gate_text(gate_argument(*args, *kwargs, shift, gate.args[0]), name))
      {
        return refuse(UNREADABLE_PATH, gate.name);
      }
      if (judge_search(name, folders, gate.name) != 0) {
        return -1;
      }
      return name.empty() || (name.size() > 4 && name.compare(name.size() - 4, 4, ".oso") == 0) ?
                 0 :
                 judge_search(name + ".oso", folders, gate.name);
    }
    case Special::MxRead: {
      std::vector<std::string> search, names(1);
      PyObject *files = gate_argument(*args, *kwargs, 0, gate.args[0]);
      const bool folders = gate.args[0].role == Role::Folders;
      bool recognised = folders; /* A folder list read is a list of names; a single name, whether gate_text read one. */
      if (!folder_list_checked(gate_argument(*args, *kwargs, 0, gate.args[1]), search) ||
          !(folders ? folder_list_checked(files, names) : gate_text(files, names[0], recognised)))
      {
        return refuse(UNREADABLE_PATH, gate.name);
      }
      for (const std::string &name : names) {
        if (judge_search(name, search, gate.name) != 0) {
          return -1;
        }
      }
      /* The names just judged, in place of the script's object: the argument check after this and the binding read
       * them, never the object again (a path object could answer another name the search never judged). A MaterialX
       * path or search path stays: read with MaterialX's own asString, as its binding reads it. */
      const bool materialx = files != nullptr && mx_originals.ready &&
                             (PyObject_TypeCheck(files, (PyTypeObject *)mx_originals.search_path) ||
                              PyObject_TypeCheck(files, (PyTypeObject *)mx_originals.file_path));
      if (recognised && files != nullptr && files != Py_None && !PyUnicode_CheckExact(files) &&
          !PyBytes_CheckExact(files) && !materialx)
      {
        PyObject *judged = nullptr;
        if (folders) {
          judged = PyList_New(0);
          for (const std::string &name : names) {
            PyObject *item = judged ? PyUnicode_DecodeFSDefaultAndSize(name.data(), Py_ssize_t(name.size())) : nullptr;
            if (item == nullptr || PyList_Append(judged, item) != 0) {
              Py_XDECREF(item);
              Py_CLEAR(judged);
              break;
            }
            Py_DECREF(item);
          }
        }
        else {
          judged = PyUnicode_DecodeFSDefaultAndSize(names[0].data(), Py_ssize_t(names[0].size()));
        }
        const int put = judged ? put_argument(args, kwargs, 0, gate.args[0], judged, false) : -1;
        Py_XDECREF(judged);
        if (put != 0) {
          return -1;
        }
      }
      return gate_xincludes(gate, args, kwargs);
    }
    case Special::MxXInclude:
      return gate_xincludes(gate, args, kwargs);
    case Special::MxSelf: {
      std::string text;
      if (!gate_text(self, text)) {
        return refuse(UNREADABLE_PATH, gate.name);
      }
      return judge_text(text, gate.args[0].role == Role::Write, gate.name);
    }
    case Special::OiioAttribute:
    case Special::OiioCacheAttribute:
    case Special::OiioCacheName:
    case Special::OiioSharedName:
    case Special::OiioCrashAttribute:
    case Special::OiioColorConfig:
    case Special::OiioDefaultConfig:
    case Special::OiioColorOp:
    case Special::OiioLut:
    case Special::OiioMakeTexture:
      return oiio_before(gate, args, kwargs, self, shift);
    case Special::RefuseColor:
      return refuse(COLOR_LIBRARY, gate.name);
    case Special::OcioFile: {
      std::string text;
      if (!gate_text(gate_argument(*args, *kwargs, 0, gate.args[0]), text)) {
        return refuse(UNREADABLE_PATH, gate.name);
      }
      return builtin_config(text) ? 0 : judge_text(text, false, gate.name);
    }
    case Special::OcioEnv: {
      const std::string config = environment_config();
      return builtin_config(config) ? 0 : judge_text(config, false, gate.name);
    }
    case Special::OcioProcessor:
    case Special::OcioSetCurrent:
      return judge_configs(gate, args, kwargs);
  }
  return 0;
}

void special_install(PyObject *module, const char *module_name)
{
  if (strcmp(module_name, "MaterialX.PyMaterialXFormat") == 0) {
    install_xinclude_property(module);
  }
}

}  // namespace blender::angelo_guard
