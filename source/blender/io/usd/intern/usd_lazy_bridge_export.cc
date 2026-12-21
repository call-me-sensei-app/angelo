/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "usd_lazy_bridge_api.hh"

#ifdef WITH_HYDRA
#  include <Python.h>
#  include <mutex>

namespace blender {
PyObject *BPyInit_hydra();
void *BPyHydra_module_def();
}  // namespace blender
#endif

namespace blender::io::usd {

void confined_resolver_prefer();

#ifdef WITH_HYDRA
static void bridge_hydra_register_teardown()
{
  static std::once_flag once;
  std::call_once(once, []() {
    PyObject *mod = BPyInit_hydra();
    Py_XDECREF(mod);
  });
}

static const PyMethodDef *bridge_hydra_get_methods()
{
  auto *def = static_cast<PyModuleDef *>(BPyHydra_module_def());
  return def ? def->m_methods : nullptr;
}
#endif

}  // namespace blender::io::usd

extern "C" __attribute__((visibility("default")))
const blender::io::usd::AngeloUSDBridgeAPI *angelo_usd_bridge_get_api()
{
  using namespace blender::io::usd;
  static const AngeloUSDBridgeAPI api = {
      ANGELO_USD_BRIDGE_ABI_VERSION,
      USD_export,
      USD_import,
      USD_path_abs,
      USD_register_hook,
      USD_unregister_hook,
      USD_find_hook_name,
      USD_create_handle,
      USD_free_handle,
      USD_get_transform,
      USD_read_geometry,
      USD_mesh_topology_changed,
      CacheReader_open_usd_object,
      USD_CacheReader_free,
      confined_resolver_set_judge,
      confined_resolver_refusal,
      confined_resolver_prefer,
      confined_resolver_active,
#ifdef WITH_HYDRA
      bridge_hydra_register_teardown,
      bridge_hydra_get_methods,
#else
      nullptr,
      nullptr,
#endif
  };
  return &api;
}

__attribute__((constructor)) static void angelo_usd_bridge_auto_notify()
{
  angelo_usd_bridge_notify_loaded(angelo_usd_bridge_get_api());
}
