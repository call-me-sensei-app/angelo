/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * OpenColorIO under the confinement (doc/angelo/script_confinement_pipeline.rst): LUTs are read when a processor is
 * made, found through a configuration's search paths and working folder. A confined call's configurations are copies
 * that read every LUT through a judging IO proxy (OpenColorIO's own hook for archived configurations), so the path
 * OpenColorIO resolved is judged before any byte is read. OpenImageIO's color operations use OpenColorIO without the
 * proxy, so a confined one may use only the default configuration, while `default_config_check` holds (the
 * environment as the regions found it; `$OCIO` neither private nor a script's to write: pipeline_oiio.cc); the LUT `ociofiletransform` names is first made in that configuration in
 * OpenColorIO's Python module with the proxy, judged.
 *
 * The judges never call what a script can change: OpenColorIO's classes, their methods and the constants they read
 * are held in C as the module made them (`special_capture`, before its gates are installed), a configuration or baker
 * must be of OpenColorIO's own class, and the module's classes refuse a confined change (pipeline_install.cc).
 */

#include <Python.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <sys/stat.h>
#include <cstdint>
#include <vector>

#ifndef _WIN32
extern char **environ;
#endif

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"
#include "bpy_angelo_guard_confine_remote.hh"

namespace blender::angelo_guard {

/* -------------------------------------------------------------------- */
/** \name OpenColorIO: LUTs read through a judging IO proxy
 * \{ */

static PyObject *proxy_class = nullptr;

/* The judging reads, in C; the proxy's methods (Python, so pybind11 takes them as overrides) call these. */
static PyObject *proxy_lut(PyObject * /*self*/, PyObject *path_object)
{
  const std::string path = path_text(path_object);
  if (confined_now() && judge_text(path, false, "an OpenColorIO LUT") != 0) {
    return nullptr;
  }
  FILE *file = lookup_fopen_read(path);
  if (file == nullptr) {
    return PyErr_Format(PyExc_FileNotFoundError, "The LUT '%s' could not be read.", path.c_str());
  }
  std::vector<char> data;
  char buffer[65536];
  size_t count;
  while ((count = fread(buffer, 1, sizeof(buffer), file)) > 0) {
    data.insert(data.end(), buffer, buffer + count);
  }
  fclose(file);
  return PyByteArray_FromStringAndSize(data.data(), Py_ssize_t(data.size()));
}

static PyObject *proxy_hash(PyObject * /*self*/, PyObject *path_object)
{
  const std::string path = path_text(path_object);
  if (confined_now() && judge_text(path, false, "an OpenColorIO LUT") != 0) {
    return nullptr;
  }
  BLI_stat_t info;
  if (path.empty() || lookup_stat(path, &info) != 0) {
    return PyUnicode_FromString(""); /* Not there: OpenColorIO tries its next search folder. */
  }
  return PyUnicode_FromFormat("%s:%lld:%lld", path.c_str(), (long long)info.st_size, (long long)info.st_mtime);
}

static PyMethodDef proxy_lut_definition = {"judged_lut", proxy_lut, METH_O, nullptr};
static PyMethodDef proxy_hash_definition = {"judged_hash", proxy_hash, METH_O, nullptr};
/* `methods(base_init, lut, hash)` -> the proxy class's namespace (compiled at install). */
static PyObject *proxy_methods = nullptr;

/** The judging proxy's class: made by `type`'s own constructor with the base's metaclass (never through a
 * metaclass's `__new__`, `__call__` or `__prepare__`, which a script may have changed before OpenColorIO's classes
 * were sealed), with no instance dict, and immutable (no script removes or replaces its methods). */
static PyObject *make_proxy_class()
{
  PyObject *base = ocio_originals.proxy_base;
  PyObject *lut = PyCFunction_New(&proxy_lut_definition, nullptr);
  PyObject *hash = PyCFunction_New(&proxy_hash_definition, nullptr);
  PyObject *names = base && lut && hash && proxy_methods ?
                        PyObject_CallFunctionObjArgs(proxy_methods, ocio_originals.proxy_init, lut, hash, nullptr) :
                        nullptr;
  Py_XDECREF(hash);
  Py_XDECREF(lut);
  PyObject *arguments = names ? Py_BuildValue("(s(O)O)", "AngeloJudgedLutReader", base, names) : nullptr;
  Py_XDECREF(names);
  PyObject *made = arguments ? PyType_Type.tp_new(Py_TYPE(base), arguments, nullptr) : nullptr;
  Py_XDECREF(arguments);
  if (made != nullptr) {
    ((PyTypeObject *)made)->tp_flags |= Py_TPFLAGS_IMMUTABLETYPE;
    PyType_Modified((PyTypeObject *)made);
  }
  return made;
}

/** The judging proxy (a new reference), or null with an exception. One instance for the process, never freed: a
 * configuration holds only its C++ side, and pybind11 finds the Python methods through the live Python object. */
static PyObject *judging_proxy()
{
  static PyObject *instance = nullptr;
  if (instance != nullptr) {
    return Py_NewRef(instance);
  }
  if (proxy_class == nullptr) {
    proxy_class = make_proxy_class();
  }
  PyObject *empty = proxy_class ? PyTuple_New(0) : nullptr;
  instance = empty ? construct(proxy_class, empty) : nullptr; /* Its own tp_new and tp_init, no metaclass call. */
  Py_XDECREF(empty);
  if (instance == nullptr) {
    PyErr_Clear();
    refuse(COLOR_UNCHECKED, "an OpenColorIO configuration");
    return nullptr;
  }
  return Py_NewRef(instance);
}

/** A copy of `config` whose LUTs are read through the judging proxy (a new reference), or null. A configuration
 * read from an archive keeps its own proxy (the archive was judged when it was read). */
static PyObject *judged_config(PyObject *config)
{
  if (!ocio_originals.ready || Py_TYPE(config) != (PyTypeObject *)ocio_originals.config) {
    refuse(COLOR_UNCHECKED, "an OpenColorIO configuration of another class");
    return nullptr; /* A subclass answers its own `__deepcopy__`: never judged in OpenColorIO's place. */
  }
  PyObject *memo = PyDict_New();
  PyObject *copy = memo ? PyObject_CallFunctionObjArgs(ocio_originals.deepcopy, config, memo, nullptr) : nullptr;
  Py_XDECREF(memo);
  PyObject *current = copy ? PyObject_CallOneArg(ocio_originals.get_proxy, copy) : nullptr;
  if (current != nullptr && current == Py_None) {
    PyObject *proxy = judging_proxy();
    PyObject *result = proxy ? PyObject_CallFunctionObjArgs(ocio_originals.set_proxy, copy, proxy, nullptr) : nullptr;
    if (result == nullptr) {
      Py_CLEAR(copy);
    }
    Py_XDECREF(result);
    Py_XDECREF(proxy);
  }
  Py_XDECREF(current);
  return copy;
}

/** Every OpenColorIO `Config` among the arguments (and `self`), replaced by its judged copy; a `Baker` by a copy
 * that bakes from one. */
int judge_configs(const Gate &gate, PyObject **args, PyObject **kwargs)
{
  if (!ocio_originals.ready) {
    return refuse(COLOR_UNCHECKED, gate.name); /* Nothing of OpenColorIO's own to judge with: fail closed. */
  }
  /* A Context the script hands over holds no IO proxy (the binding can't give it one): OpenColorIO would read its
   * LUTs natively. Refused; a processor of the configuration's own context is judged. */
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(*args); i++) {
    if (PyObject_TypeCheck(PyTuple_GET_ITEM(*args, i), (PyTypeObject *)ocio_originals.context)) {
      return refuse(COLOR_UNCHECKED, gate.name);
    }
  }
  {
    PyObject *key, *value;
    Py_ssize_t at = 0;
    while (*kwargs != nullptr && PyDict_Next(*kwargs, &at, &key, &value)) {
      if (PyObject_TypeCheck(value, (PyTypeObject *)ocio_originals.context)) {
        return refuse(COLOR_UNCHECKED, gate.name);
      }
    }
  }
  PyObject *config_type = Py_NewRef(ocio_originals.config);
  PyObject *baker_type = Py_NewRef(ocio_originals.baker);
  int result = 0;
  PyObject *items = PySequence_List(*args);
  for (Py_ssize_t i = 0; items && result == 0 && i < PyList_GET_SIZE(items); i++) {
    PyObject *item = PyList_GET_ITEM(items, i);
    PyObject *replacement = nullptr;
    if (PyObject_TypeCheck(item, (PyTypeObject *)config_type)) { /* By MRO: never a metaclass's __instancecheck__. */
      replacement = judged_config(item);
    }
    else if (PyObject_TypeCheck(item, (PyTypeObject *)baker_type)) {
      if (Py_TYPE(item) != (PyTypeObject *)baker_type) {
        result = refuse(COLOR_UNCHECKED, "an OpenColorIO baker of another class");
        break;
      }
      PyObject *config = PyObject_CallOneArg(ocio_originals.baker_get_config, item);
      if (config == Py_None) {
        Py_DECREF(config);
        continue; /* No configuration: it reads no LUT. */
      }
      PyObject *judged = config ? judged_config(config) : nullptr;
      PyObject *memo = judged ? PyDict_New() : nullptr;
      replacement = memo ? PyObject_CallFunctionObjArgs(ocio_originals.baker_deepcopy, item, memo, nullptr) : nullptr;
      Py_XDECREF(memo);
      PyObject *set = replacement ? PyObject_CallFunctionObjArgs(ocio_originals.baker_set_config, replacement, judged,
                                                                 nullptr) :
                                    nullptr;
      if (set == nullptr) {
        Py_CLEAR(replacement);
      }
      Py_XDECREF(set);
      Py_XDECREF(judged);
      Py_XDECREF(config);
    }
    else {
      continue;
    }
    if (replacement == nullptr) {
      result = -1;
    }
    else {
      PyList_SetItem(items, i, replacement);
    }
  }
  PyObject *key, *value;
  Py_ssize_t position = 0;
  PyObject *keywords = *kwargs ? PyDict_Copy(*kwargs) : nullptr;
  while (result == 0 && keywords && PyDict_Next(*kwargs, &position, &key, &value)) {
    if (PyObject_TypeCheck(value, (PyTypeObject *)config_type)) {
      PyObject *judged = judged_config(value);
      result = judged ? PyDict_SetItem(keywords, key, judged) : -1;
      Py_XDECREF(judged);
    }
  }
  if (result == 0 && items != nullptr) {
    Py_SETREF(*args, PyList_AsTuple(items));
    if (keywords != nullptr) {
      Py_SETREF(*kwargs, Py_NewRef(keywords));
    }
  }
  Py_XDECREF(keywords);
  Py_XDECREF(items);
  Py_DECREF(config_type);
  Py_DECREF(baker_type);
  return result == 0 && *args != nullptr ? 0 : -1;
}

/** After a confined OpenColorIO call failed: OpenColorIO remembers a LUT it could not locate, so a later call fails
 * without asking the proxy again. A "missing file" error that names a path the confinement refuses is the refusal. */
void ocio_missing_refusal(const Gate &gate)
{
  /* OpenColorIO's own class. Any other error is the call's own, raised as it is (it was once cleared here, so the
   * gated call returned null with no exception set). */
  if (!ocio_originals.ready || !PyErr_ExceptionMatches(ocio_originals.missing)) {
    return;
  }
  PyObject *raised = PyErr_GetRaisedException();
  PyObject *text_object = PyObject_Str(raised);
  const std::string text = text_object ? text_of(text_object) : std::string();
  Py_XDECREF(text_object);
  PyErr_Clear();
  /* OpenColorIO quotes every path it tried. */
  for (size_t open = text.find('\''); open != std::string::npos; open = text.find('\'', open + 1)) {
    const size_t close = text.find('\'', open + 1);
    if (close == std::string::npos) {
      break;
    }
    if (judge_text(text.substr(open + 1, close - open - 1), false, gate.name) != 0) {
      Py_DECREF(raised);
      return; /* The refusal is the exception now. */
    }
    open = close;
  }
  PyErr_SetRaisedException(raised);
}

/** `$OCIO`, the configuration OpenColorIO and OpenImageIO read when none is given. */
std::string environment_config()
{
  const char *value = getenv("OCIO");
  return value ? value : "";
}

bool builtin_config(const std::string &config)
{
  return config.empty() || config.rfind("ocio://", 0) == 0;
}

/** Whether the person's `$OCIO` at `path` is a script's to use through OpenImageIO (which reads it natively, with no
 * judging proxy): a file no script may write (a script could rewrite "the default"), outside every private folder,
 * and so are its search folders. Its absolute file references are the person's own (a stated limit). */
static bool default_config_usable(const std::string &path)
{
  /* A per-chat write refusal would be insufficient proof for this process-wide OCIO default. */
  if (folders().judge(path, false) != Refusal::None ||
      folders().judge(path, true, -1, false, Change::Named) == Refusal::None)
  {
    return false;
  }
  if (!ocio_originals.ready) {
    PyObject *ocio = PyImport_ImportModule("PyOpenColorIO.PyOpenColorIO"); /* Its originals are taken as it is made. */
    Py_XDECREF(ocio);
    PyErr_Clear();
    if (!ocio_originals.ready) {
      return false;
    }
  }
  PyObject *config = PyObject_CallFunction(ocio_originals.from_file, "s", path.c_str());
  PyObject *search = config ? PyObject_CallOneArg(ocio_originals.get_search_path, config) : nullptr;
  PyObject *working = config ? PyObject_CallOneArg(ocio_originals.get_working_dir, config) : nullptr;
  std::vector<std::string> found;
  std::string base;
  bool usable = search != nullptr && working != nullptr && folder_list_checked(search, found) &&
                gate_text(working, base);
  for (const std::string &folder : found) {
    usable = usable && folder.find('$') == std::string::npos; /* Resolved later from the context: never checked. */
    const std::string resolved = folder.empty() || folder[0] == '/' || (folder.size() > 1 && folder[1] == ':') ?
                                     folder :
                                     base + "/" + folder;
    usable = usable && folders().judge(resolved, false) == Refusal::None;
  }
  Py_XDECREF(working);
  Py_XDECREF(search);
  Py_XDECREF(config);
  PyErr_Clear();
  return usable;
}

/** A digest of the process environment (every entry, in order): what `$OCIO` and a configuration's context
 * variables read. */
static uint64_t environment_digest()
{
  uint64_t hash = 1469598103934665603ull;
#ifdef _WIN32
  for (wchar_t **entry = _wenviron; entry != nullptr && *entry != nullptr; entry++) {
    for (const wchar_t *c = *entry; *c; c++) {
      hash = (hash ^ uint64_t(*c)) * 1099511628211ull;
    }
#else
  for (char **entry = environ; entry != nullptr && *entry != nullptr; entry++) {
    for (const char *c = *entry; *c; c++) {
      hash = (hash ^ uint64_t((unsigned char)*c)) * 1099511628211ull;
    }
#endif
    hash = (hash ^ 0xff) * 1099511628211ull;
  }
  return hash;
}

static uint64_t regions_environment = 0;

void environment_note()
{
  regions_environment = environment_digest();
}

bool environment_changed()
{
  return regions_begun() > 0 && environment_digest() != regions_environment;
}

int default_config_check(const Gate &gate)
{
  if (environment_changed()) {
    return refuse(COLOR_UNCHECKED, gate.name); /* `$OCIO` or a context variable changed since the regions began. */
  }
  const std::string path = environment_config();
  if (builtin_config(path)) {
    return 0;
  }
  /* Checked again in each outermost region: a folder granted since can make `$OCIO`'s folders writable. */
  static std::string checked;
  static uint64_t checked_in = 0;
  static bool usable = false;
  if (path != checked || checked_in != regions_begun()) {
    usable = default_config_usable(path);
    checked = path;
    checked_in = regions_begun();
  }
  return usable ? 0 : refuse(COLOR_UNCHECKED, gate.name);
}

void special_prepare()
{
  if (proxy_methods != nullptr) {
    return;
  }
  /* The judging IO proxy's methods, compiled once at install, before any script: the confinement's own code. They are
   * Python functions so pybind11 takes them as overrides (it takes a C function found on the class for the base's own
   * method); `__init__` calls the base's own, held in C. */
  static const char *maker =
      "def methods(base_init, judged_lut, judged_hash):\n"
      "    def __init__(self):\n"
      "        base_init(self)\n"
      "    def getLutData(self, path):\n"
      "        return judged_lut(path)\n"
      "    def getFastLutFileHash(self, path):\n"
      "        return judged_hash(path)\n"
      "    def getConfigData(self):\n"
      "        return ''\n"
      "    return {'__module__': 'angelo_guard', '__qualname__': 'AngeloJudgedLutReader', '__slots__': (),\n"
      "            '__init__': __init__, 'getLutData': getLutData, 'getFastLutFileHash': getFastLutFileHash,\n"
      "            'getConfigData': getConfigData}\n";
  PyObject *globals = PyDict_New();
  PyObject *code = globals ? Py_CompileString(maker, "<angelo-guard-ocio-proxy>", Py_file_input) : nullptr;
  PyObject *defined = code ? PyEval_EvalCode(code, globals, globals) : nullptr;
  PyObject *function = defined ? PyDict_GetItemString(globals, "methods") : nullptr;
  proxy_methods = Py_XNewRef(function);
  Py_XDECREF(defined);
  Py_XDECREF(code);
  Py_XDECREF(globals);
  PyErr_Clear();
}

int judge_default_lut(const Gate &gate, const char *lut)
{
  const std::string path = environment_config();
  if (!builtin_config(path) && judge_text(path, false, gate.name) != 0) {
    return -1;
  }
  if (!ocio_originals.ready) {
    /* Imported here (its gates and originals are installed as it is made), but only what was held then is used. */
    PyObject *ocio = PyImport_ImportModule("PyOpenColorIO.PyOpenColorIO");
    Py_XDECREF(ocio);
    PyErr_Clear();
    if (!ocio_originals.ready) {
      return refuse(COLOR_UNCHECKED, gate.name); /* Nothing to judge the LUT with: fail closed. */
    }
  }
  pending_refusal = nullptr;
  /* OpenColorIO's own resolution of the default: `CreateFromFile` takes a built-in URI as a file. */
  PyObject *config = PyObject_CallFunction(ocio_originals.from_file, "s",
                                           path.empty() ? "ocio://default" : path.c_str());
  if (config == nullptr) {
    /* A refusal stands. A configuration that can't be made judges nothing, and OpenImageIO may fall back to a
     * built-in one and read the LUT natively: refused (fail closed). */
    const char *reason = pending_refusal ? pending_refusal : COLOR_UNCHECKED;
    PyErr_Clear();
    return refuse(reason, gate.name);
  }
  pending_refusal = nullptr;
  PyObject *judged = judged_config(config);
  Py_DECREF(config);
  if (judged == nullptr) {
    return -1;
  }
  PyObject *lut_text = PyUnicode_DecodeFSDefault(lut);
  PyObject *transform = lut_text ? ocio_file_transform(lut_text) : nullptr;
  Py_XDECREF(lut_text);
  /* The processor OpenImageIO would make, made through the proxy: OpenColorIO resolves the LUT in the
   * configuration's search path and working folder and asks the proxy for that file. */
  PyObject *made = transform ? PyObject_CallFunctionObjArgs(ocio_originals.get_processor, judged, transform,
                                                            ocio_originals.forward, nullptr) :
                               nullptr;
  int result = 0;
  if (pending_refusal != nullptr) {
    /* OpenColorIO wraps a refusal raised in the proxy in its own exception: the refusal recorded in C decides. */
    PyErr_Clear();
    result = refuse(pending_refusal, gate.name);
  }
  else if (transform == nullptr) {
    PyErr_Clear();
    result = refuse(COLOR_UNCHECKED, gate.name);
  }
  else if (made == nullptr) {
    /* OpenColorIO remembers a LUT it could not locate (one refused earlier): a "missing file" naming a refused path
     * is the refusal. Any other failure is not proof OpenImageIO's own read would fail too: refused (fail closed). */
    ocio_missing_refusal(gate);
    const bool refused = PyErr_ExceptionMatches(script_confined_type);
    PyErr_Clear();
    result = refuse(refused && pending_refusal != nullptr ? pending_refusal : COLOR_UNCHECKED, gate.name);
  }
  Py_XDECREF(made);
  Py_XDECREF(transform);
  Py_DECREF(judged);
  return result;
}

/** \} */

}  // namespace blender::angelo_guard
