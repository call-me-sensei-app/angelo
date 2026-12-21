/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Lazy dlopen trampoline for `_bpy_hydra` (`WITH_USD_LAZY_DLOPEN`).
 * Publishes the exact `_bpy_hydra` `PyModuleDef` and 8 `PyMethodDef` entries at startup so
 * Angelo's script confinement gates every entry in place without loading `libusd_ms.dylib`.
 * The first actual Python call into any `_bpy_hydra.*` method lazily loads
 * `libangelo_usd_bridge.dylib` and dispatches to the real implementation.
 */

#include <Python.h>
#include <cstring>

#include "../../io/usd/intern/usd_lazy_bridge_api.hh"

namespace blender {

namespace render::hydra {

static PyCFunction resolve_hydra_method(const char *method_name)
{
  const io::usd::AngeloUSDBridgeAPI *api = io::usd::angelo_usd_bridge_ensure_loaded();
  if (api == nullptr || api->hydra_get_methods == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "Hydra USD bridge failed to load");
    return nullptr;
  }
  if (api->hydra_register_teardown != nullptr) {
    api->hydra_register_teardown();
  }
  const PyMethodDef *defs = api->hydra_get_methods();
  for (const PyMethodDef *m = defs; m != nullptr && m->ml_name != nullptr; ++m) {
    if (std::strcmp(m->ml_name, method_name) == 0) {
      return m->ml_meth;
    }
  }
  PyErr_Format(PyExc_RuntimeError, "Hydra USD bridge missing method '%s'", method_name);
  return nullptr;
}

#define DEFINE_HYDRA_LAZY_VARARGS(fn_name, py_name) \
  static PyObject *fn_name(PyObject *self, PyObject *args) \
  { \
    PyCFunction impl = resolve_hydra_method(py_name); \
    return impl ? impl(self, args) : nullptr; \
  }

DEFINE_HYDRA_LAZY_VARARGS(stub_engine_create, "engine_create")
DEFINE_HYDRA_LAZY_VARARGS(stub_engine_free, "engine_free")
DEFINE_HYDRA_LAZY_VARARGS(stub_engines_destroyed, "engines_destroyed")
DEFINE_HYDRA_LAZY_VARARGS(stub_engine_update, "engine_update")
DEFINE_HYDRA_LAZY_VARARGS(stub_engine_render, "engine_render")
DEFINE_HYDRA_LAZY_VARARGS(stub_engine_view_draw, "engine_view_draw")
DEFINE_HYDRA_LAZY_VARARGS(stub_engine_set_render_setting, "engine_set_render_setting")
DEFINE_HYDRA_LAZY_VARARGS(stub_cache_or_get_image_file, "cache_or_get_image_file")

#undef DEFINE_HYDRA_LAZY_VARARGS

static PyMethodDef stub_methods[] = {
    {"engine_create", stub_engine_create, METH_VARARGS, ""},
    {"engine_free", stub_engine_free, METH_VARARGS, ""},
    {"engines_destroyed", stub_engines_destroyed, METH_NOARGS, ""},
    {"engine_update", stub_engine_update, METH_VARARGS, ""},
    {"engine_render", stub_engine_render, METH_VARARGS, ""},
    {"engine_view_draw", stub_engine_view_draw, METH_VARARGS, ""},
    {"engine_set_render_setting", stub_engine_set_render_setting, METH_VARARGS, ""},
    {"cache_or_get_image_file", stub_cache_or_get_image_file, METH_VARARGS, ""},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef stub_module = {
    PyModuleDef_HEAD_INIT,
    "_bpy_hydra",
    "Hydra render API",
    -1,
    stub_methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace render::hydra

PyObject *BPyInit_hydra();
void *BPyHydra_module_def();

void *BPyHydra_module_def()
{
  return &render::hydra::stub_module;
}

PyObject *BPyInit_hydra()
{
  return PyModule_Create(&render::hydra::stub_module);
}

}  // namespace blender
