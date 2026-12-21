/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <memory>

#include "../usd.hh"
#include "../usd_api_hook.hh"
#include "../usd_api_modifier.hh"
#include "../usd_confined_resolver.hh"

struct PyMethodDef;

namespace blender::io::usd {

struct AngeloUSDBridgeAPI {
  int abi_version;

  bool (*usd_export)(const bContext *C,
                     const char *filepath,
                     const USDExportParams *params,
                     bool as_background_job,
                     ReportList *reports);
  bool (*usd_import)(bContext *C,
                     const char *filepath,
                     const USDImportParams *params,
                     bool as_background_job,
                     ReportList *reports);
  void (*usd_path_abs)(char *path, const char *basepath, bool for_import);

  void (*usd_register_hook)(std::unique_ptr<USDHook> hook);
  void (*usd_unregister_hook)(const USDHook *hook);
  USDHook *(*usd_find_hook_name)(const char idname[]);

  CacheArchiveHandle *(*usd_create_handle)(Main *bmain,
                                           const char *filepath,
                                           ListBaseT<CacheObjectPath> *object_paths);
  void (*usd_free_handle)(CacheArchiveHandle *handle);
  void (*usd_get_transform)(CacheReader *reader, float4x4 &r_mat_world, float time, float scale);
  void (*usd_read_geometry)(CacheReader *reader,
                            const Object *ob,
                            bke::GeometrySet &geometry_set,
                            USDMeshReadParams params,
                            const char **r_err_str);
  bool (*usd_mesh_topology_changed)(CacheReader *reader,
                                    const Object *ob,
                                    const Mesh *existing_mesh,
                                    double time,
                                    const char **r_err_str);
  CacheReader *(*cache_reader_open_usd_object)(CacheArchiveHandle *handle,
                                               CacheReader *reader,
                                               Object *object,
                                               const char *object_path);
  void (*usd_cache_reader_free)(CacheReader *reader);

  void (*confined_resolver_set_judge)(ConfinedPathJudge judge, ConfinedUnavailable unavailable);
  const char *(*confined_resolver_refusal)();
  void (*confined_resolver_prefer)();
  bool (*confined_resolver_active)();

  /* Hydra bridge entry points (present when built WITH_HYDRA). */
  void (*hydra_register_teardown)();
  const PyMethodDef *(*hydra_get_methods)();
};

constexpr int ANGELO_USD_BRIDGE_ABI_VERSION = 1;

/* Provided by usd_lazy_stub.cc for hydra_lazy_stub.cc inside Angelo. */
const AngeloUSDBridgeAPI *angelo_usd_bridge_ensure_loaded();

}  // namespace blender::io::usd

extern "C" {
const blender::io::usd::AngeloUSDBridgeAPI *angelo_usd_bridge_get_api();
/* Exported by Angelo (usd_lazy_stub.cc); invoked by libangelo_usd_bridge.dylib's module constructor
 * so judge callbacks and API pointers synchronize immediately even when USD's PlugRegistry loads
 * the bridge directly (e.g. unconfined `from pxr import Usd` before angelo_agent loads). */
void angelo_usd_bridge_notify_loaded(const blender::io::usd::AngeloUSDBridgeAPI *api);
}
