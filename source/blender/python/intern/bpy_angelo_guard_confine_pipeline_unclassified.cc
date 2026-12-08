/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The colour libraries closed by default (doc/angelo/script_confinement_pipeline.rst, "Every call classified"): every
 * callable of PyOpenColorIO, OpenImageIO, OpenEXR and MaterialX's modules (module functions, a submodule's
 * functions, each class's methods, static and class methods, constructors and property setters, nested classes
 * too) is judged by a row of the table, allowed by the audit Angelo gives at install (`pipeline_audited`: what
 * takes nothing that can name a file, a folder, a configuration, a context or code), or refused while confined.
 * So a call the rows and the audit missed fails closed instead of reading what it was told to.
 *
 * Callables are named as the audit names them: `module:Owner.name`, a setter `module:Owner.name=set`, a submodule's
 * function `module.Sub:name`.
 */

#include <Python.h>

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>
#include <cstdint>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

namespace {

/* What the audit allows: each id with the signature digests (FNV-1a of the callable's `__doc__`, which pybind11 fills
 * with every overload's signature) it was reviewed with, and each library's version: a callable whose signature
 * changed, or any of a library of another version, is not allowed (review-ocio-judge-r4-6c9ecaaf7f6, SHOULD-4). */
std::unordered_map<std::string, std::vector<std::string>> audited;
std::unordered_map<std::string, std::string> audited_versions; /* Extension module -> its `__version__`. */
bool audited_given = false;
uint64_t regions = 0;
std::vector<std::string> failures;
/* Modules gated before the audit arrived (strong references, with their names). */
std::vector<std::pair<PyObject *, std::string>> pending_modules;
/* The names the made gates point to (stable addresses for the process). */
std::deque<std::string> &names()
{
  static std::deque<std::string> held;
  return held;
}

const char *hold(const std::string &text)
{
  names().push_back(text);
  return names().back().c_str();
}

bool colour_module(const char *module_name)
{
  for (const char *prefix : {"PyOpenColorIO.PyOpenColorIO", "OpenImageIO.OpenImageIO", "OpenEXR", "MaterialX.Py"}) {
    if (strncmp(module_name, prefix, strlen(prefix)) == 0) {
      return true;
    }
  }
  return false;
}

std::string text(PyObject *value);

bool audit_on = false; /* The audit holds for the module being walked: listed for its version (`__version__`). */

/** Whether the audit allows `id`: listed with this signature, for this library version. */
bool allowed(const std::string &id, PyObject *raw)
{
  auto entry = audited.find(id);
  if (!audit_on || entry == audited.end()) {
    return false;
  }
  const std::string digest = entry_digest(raw);
  return std::find(entry->second.begin(), entry->second.end(), digest) != entry->second.end();
}

/** Whether a table row names it: then the row judges it, whatever the audit says; a row that isn't installed leaves
 * it refused, never allowed (review-ocio-judge-r4-6c9ecaaf7f6, SHOULD-2). */
bool row_named(const std::string &module_name, const std::string &owner, const std::string &name)
{
  for (size_t i = 0; i < gate_count; i++) {
    const Gate &gate = gates[i];
    if (module_name == gate.module && name == gate.name &&
        (gate.owner == nullptr ? owner.empty() : (strcmp(gate.owner, "*") == 0 || owner == gate.owner)))
    {
      return true;
    }
  }
  return false;
}

std::string text(PyObject *value)
{
  const char *utf8 = value && PyUnicode_Check(value) ? PyUnicode_AsUTF8(value) : nullptr;
  PyErr_Clear();
  return utf8 ? utf8 : "";
}

/** `object.name` as text (empty when absent or not text). */
std::string attribute_text(PyObject *object, const char *name)
{
  PyObject *value = PyObject_GetAttrString(object, name);
  std::string result = text(value);
  Py_XDECREF(value);
  PyErr_Clear();
  return result;
}

/** Whether a class's `__module__` is the extension module's own (or its package's, as pybind11 may name it). */
bool own_class(PyObject *type, const std::string &module_name)
{
  const std::string own = attribute_text(type, "__module__");
  return !own.empty() && (own == module_name || module_name.rfind(own + ".", 0) == 0);
}

/** A refusing gate for `name` of `owner` (null: a module function, `Sub.name` for a submodule's), installed in
 * `module`; whether it is there now. One that can't be put in place is a failure: every confined run is refused
 * then (fail closed; review-ocio-judge-r4-6c9ecaaf7f6, SHOULD-3). */
Gate &refusing_gate(const std::string &module_name, const std::string &owner, const std::string &name, Kind kind)
{
  Gate gate = {};
  gate.module = hold(module_name);
  gate.owner = owner.empty() ? nullptr : hold(owner);
  gate.name = hold(name);
  gate.kind = kind;
  for (Arg &arg : gate.args) {
    arg = Arg{-1, nullptr, Role::None};
  }
  gate.special = Special::RefuseUnclassified;
  made_gates().push_back(gate);
  return made_gates().back();
}

bool installed_or_failed(bool there, const std::string &module_name, const std::string &owner, const std::string &name)
{
  if (!there) {
    failures.push_back(module_name + ":" + (owner.empty() ? name : owner + "." + name));
  }
  return there;
}

bool refuse_in(PyObject *module, const std::string &module_name, const std::string &owner, const std::string &name,
               Kind kind)
{
  Gate &gate = refusing_gate(module_name, owner, name, kind);
  return installed_or_failed(install_gate(gate, module), module_name, owner, name);
}

/** A property's setter that no audit allows: the property is replaced by one whose setter is a refusing gate. */
void refuse_setter(PyObject *type, const std::string &module_name, const std::string &owner, const std::string &name,
                   PyObject *property)
{
  PyObject *setter = PyObject_GetAttrString(property, "fset");
  if (setter == nullptr || setter == Py_None || gated(setter)) {
    Py_XDECREF(setter);
    PyErr_Clear();
    return;
  }
  Gate gate = {};
  gate.module = hold(module_name);
  gate.owner = hold(owner);
  gate.name = hold(name + "=set");
  gate.kind = Kind::Method;
  for (Arg &arg : gate.args) {
    arg = Arg{-1, nullptr, Role::None};
  }
  gate.special = Special::RefuseUnclassified;
  made_gates().push_back(gate);
  Gate &held = made_gates().back();
  held.original = Py_NewRef(PyInstanceMethod_Check(setter) ? PyInstanceMethod_GET_FUNCTION(setter) : setter);
  PyObject *object = gate_object_new(held);
  PyObject *getter = PyObject_GetAttrString(property, "fget");
  PyObject *doc = PyObject_GetAttrString(property, "__doc__");
  /* Of the property's own type (pybind11's static properties too), put in the class dict itself: setting the name on
   * a class whose metaclass forwards a static property's assignment would call its setter instead. */
  PyObject *replaced = object && getter && doc ? PyObject_CallFunctionObjArgs((PyObject *)Py_TYPE(property), getter,
                                                                            object, Py_None, doc, nullptr) :
                                                 nullptr;
  if (replaced != nullptr && PyDict_SetItemString(((PyTypeObject *)type)->tp_dict, name.c_str(), replaced) == 0) {
    PyType_Modified((PyTypeObject *)type);
    note_wrapped_owner(type); /* Changed in place: its module is never made again while confined. */
  }
  PyObject *now = ((PyTypeObject *)type)->tp_dict ? PyDict_GetItemString(((PyTypeObject *)type)->tp_dict,
                                                                         name.c_str()) :
                                                    nullptr; /* Borrowed. */
  PyObject *now_setter = now && PyObject_TypeCheck(now, &PyProperty_Type) ? PyObject_GetAttrString(now, "fset") :
                                                                            nullptr;
  if (!gated(now_setter)) {
    failures.push_back(module_name + ":" + owner + "." + name + "=set");
  }
  Py_XDECREF(now_setter);
  Py_XDECREF(replaced);
  Py_XDECREF(doc);
  Py_XDECREF(getter);
  Py_XDECREF(object);
  Py_DECREF(setter);
  PyErr_Clear();
}

Kind kind_of(const std::string &name, PyObject *raw)
{
  return name == "__init__"                       ? Kind::Init :
         Py_TYPE(raw) == &PyStaticMethod_Type     ? Kind::Static :
         Py_TYPE(raw) == &PyClassMethod_Type      ? Kind::ClassMethod :
                                                    Kind::Method;
}

/** A callable entry of a class dict the walk judges (not a C slot or field of a static type, but its `__init__`). */
bool judged_entry(const std::string &name, PyObject *raw)
{
  if (name != "__init__" && (Py_TYPE(raw) == &PyWrapperDescr_Type || Py_TYPE(raw) == &PyMethodDescr_Type ||
                             Py_TYPE(raw) == &PyGetSetDescr_Type || Py_TYPE(raw) == &PyMemberDescr_Type))
  {
    return false; /* A C slot or member of a static type (its `__repr__`, a field): no path reaches a file through it. */
  }
  return Py_TYPE(raw) == &PyStaticMethod_Type || Py_TYPE(raw) == &PyClassMethod_Type || PyCallable_Check(raw) ||
         PyInstanceMethod_Check(raw);
}

/** A base class's binding of a name `type` gates: called on an instance of `type`, C++ would run `type`'s own
 * implementation (virtual dispatch) past its gate, so the base's binding is refused too, for every caller
 * (review-ocio-judge-r4-6c9ecaaf7f6, SHOULD-5). */
void refuse_bases(PyTypeObject *type)
{
  PyObject *mro = type->tp_mro;
  if (mro == nullptr || !PyTuple_Check(mro) || type->tp_dict == nullptr) {
    return;
  }
  PyObject *items = PyDict_Items(type->tp_dict);
  for (Py_ssize_t i = 0; items && i < PyList_GET_SIZE(items); i++) {
    const std::string name = text(PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 0));
    PyObject *own = PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 1);
    if (name.empty() || name.rfind("__", 0) == 0 || !gated(own)) {
      continue;
    }
    for (Py_ssize_t b = 1; b < PyTuple_GET_SIZE(mro); b++) {
      PyTypeObject *base = (PyTypeObject *)PyTuple_GET_ITEM(mro, b);
      PyObject *raw = base->tp_dict ? PyDict_GetItemString(base->tp_dict, name.c_str()) : nullptr; /* Borrowed. */
      const std::string module_name = attribute_text((PyObject *)base, "__module__");
      if (raw == nullptr || gated(raw) || !colour_module(module_name.c_str()) || !judged_entry(name, raw)) {
        continue;
      }
      /* On the base class itself (never found again through `sys.modules`, which a script could have changed). */
      const std::string owner = attribute_text((PyObject *)base, "__qualname__");
      installed_or_failed(install_on_type(refusing_gate(module_name, owner, name, kind_of(name, raw)), base),
                          module_name, owner, name);
    }
  }
  Py_XDECREF(items);
  PyErr_Clear();
}

void walk_class(PyObject *module, const std::string &module_name, PyTypeObject *type, const std::string &owner,
                std::unordered_set<PyObject *> &seen)
{
  if (!seen.insert((PyObject *)type).second || type->tp_dict == nullptr) {
    return;
  }
  PyObject *items = PyDict_Items(type->tp_dict); /* A copy: installing changes the dict. */
  for (Py_ssize_t i = 0; items && i < PyList_GET_SIZE(items); i++) {
    PyObject *key = PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 0);
    PyObject *raw = PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 1);
    const std::string name = text(key);
    if (name.empty() || gated(raw)) {
      continue;
    }
    const std::string id = module_name + ":" + owner + "." + name;
    if (PyType_Check(raw)) {
      if (own_class(raw, module_name)) {
        walk_class(module, module_name, (PyTypeObject *)raw, owner + "." + name, seen); /* A nested class. */
      }
      continue;
    }
    if (PyObject_TypeCheck(raw, &PyProperty_Type)) { /* pybind11's static properties too. */
      if (row_named(module_name, owner, name + "=set") || !allowed(id + "=set", raw)) {
        refuse_setter((PyObject *)type, module_name, owner, name, raw);
      }
      continue;
    }
    if (!judged_entry(name, raw) || (!row_named(module_name, owner, name) && allowed(id, raw))) {
      continue;
    }
    refuse_in(module, module_name, owner, name, kind_of(name, raw));
  }
  Py_XDECREF(items);
  PyErr_Clear();
  refuse_bases(type);
}

void walk_module(PyObject *module, const std::string &module_name, PyObject *holder, const std::string &holder_name,
                 const std::string &prefix, std::unordered_set<PyObject *> &seen)
{
  if (!seen.insert(holder).second) {
    return;
  }
  PyObject *items = PyDict_Items(PyModule_GetDict(holder));
  for (Py_ssize_t i = 0; items && i < PyList_GET_SIZE(items); i++) {
    PyObject *key = PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 0);
    PyObject *value = PyTuple_GET_ITEM(PyList_GET_ITEM(items, i), 1);
    const std::string name = text(key);
    if (name.empty() || (name.size() > 4 && name.rfind("__", 0) == 0 && name.compare(name.size() - 2, 2, "__") == 0)) {
      continue; /* A module's own dunders (`__loader__`, `__spec__`): no library entry point. */
    }
    if (PyModule_Check(value)) {
      const std::string sub = attribute_text(value, "__name__");
      if (sub == holder_name + "." + name) {
        walk_module(module, module_name, value, sub, prefix + name + ".", seen); /* pybind11's def_submodule. */
      }
      continue;
    }
    if (PyType_Check(value)) {
      if (own_class(value, module_name)) {
        walk_class(module, module_name, (PyTypeObject *)value, name, seen);
      }
      continue;
    }
    if (!PyCallable_Check(value) || gated(value) ||
        (!row_named(module_name, std::string(), prefix + name) &&
         allowed(holder_name + ":" + name, value)))
    {
      continue;
    }
    refuse_in(module, module_name, std::string(), prefix + name, Kind::Function);
  }
  Py_XDECREF(items);
  PyErr_Clear();
}

void judge(PyObject *module, const std::string &module_name)
{
  std::unordered_set<PyObject *> seen;
  const bool was_quiet = quiet;
  quiet = true; /* The confinement's own gates: never journaled. */
  auto version = audited_versions.find(module_name);
  audit_on = version != audited_versions.end() && version->second == module_version(module, module_name);
  walk_module(module, module_name, module, module_name, std::string(), seen);
  audit_on = false;
  quiet = was_quiet;
  PyErr_Clear();
}

}  // namespace

bool pipeline_install_failed(const std::string &module_name, const std::string &owner, const std::string &name)
{
  return installed_or_failed(false, module_name, owner, name);
}

bool colour_module_name(const char *module_name)
{
  return module_name != nullptr && colour_module(module_name);
}

uint64_t regions_begun()
{
  return regions;
}

const std::vector<std::string> &colour_install_failures()
{
  return failures;
}

void refuse_unclassified(PyObject *module, const char *module_name)
{
  if (module_name == nullptr || !colour_module(module_name)) {
    return;
  }
  if (!audited_given) {
    pending_modules.emplace_back(Py_NewRef(module), module_name);
    return;
  }
  judge(module, module_name);
}

void unclassified_settle()
{
  regions++;
  environment_note(); /* What the colour libraries' default configuration is judged against in this region. */
  if (audited_given) {
    return;
  }
  audited_given = true; /* No audit given before the first region: nothing is allowed (fail closed). */
  std::vector<std::pair<PyObject *, std::string>> modules;
  modules.swap(pending_modules);
  for (auto &[module, name] : modules) {
    judge(module, name);
    Py_DECREF(module);
  }
}

PyObject *guard_pipeline_gates(PyObject * /*self*/, PyObject * /*args*/)
{
  PyObject *found = PyList_New(0);
  auto add = [&](const Gate &gate) {
    PyObject *row = gate.installed_in != nullptr || gate.original != nullptr ?
                        Py_BuildValue("(sss)", gate.module, gate.owner ? gate.owner : "", gate.name) :
                        nullptr;
    if (row != nullptr) {
      PyList_Append(found, row);
      Py_DECREF(row);
    }
  };
  for (size_t i = 0; found && i < gate_count; i++) {
    add(gates[i]);
  }
  for (const Gate &gate : made_gates()) {
    add(gate);
  }
  PyObject *special = special_xinclude_installed() ?
                          Py_BuildValue("(sss)", "MaterialX.PyMaterialXFormat", "XmlReadOptions",
                                        "readXIncludeFunction=judge") :
                          nullptr;
  if (special != nullptr) {
    PyList_Append(found, special); /* The XInclude judge's own setter. */
    Py_DECREF(special);
  }
  PyErr_Clear();
  return found;
}

/** `pipeline_audited(allowed, versions)`: `{id: [signature digest, ...]}` and `{library: version}`, once, at install,
 * before any script. Anything malformed allows nothing more. */
PyObject *guard_pipeline_audited(PyObject * /*self*/, PyObject *args)
{
  PyObject *allowed_ids = nullptr, *versions = nullptr;
  if (confined_now() || audited_given) {
    refuse(GUARD, "pipeline_audited"); /* Once, at install, before any script. */
    return nullptr;
  }
  if (!PyArg_ParseTuple(args, "O!O!", &PyDict_Type, &allowed_ids, &PyDict_Type, &versions)) {
    return nullptr;
  }
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (PyDict_Next(versions, &position, &key, &value)) {
    if (PyUnicode_Check(key) && PyUnicode_Check(value)) {
      audited_versions[text(key)] = text(value);
    }
  }
  position = 0;
  while (PyDict_Next(allowed_ids, &position, &key, &value)) {
    if (!PyUnicode_Check(key) || !(PyList_Check(value) || PyTuple_Check(value))) {
      continue;
    }
    std::vector<std::string> &digests = audited[text(key)];
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(value); i++) {
      PyObject *digest = PySequence_Fast_GET_ITEM(value, i);
      if (PyUnicode_Check(digest)) {
        digests.push_back(text(digest));
      }
    }
  }
  unclassified_settle(); /* The modules gated meanwhile. */
  Py_RETURN_NONE;
}

}  // namespace blender::angelo_guard
