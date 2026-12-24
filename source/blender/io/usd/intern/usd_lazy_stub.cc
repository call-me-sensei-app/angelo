/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Lazy dlopen trampoline for USD + Hydra (`WITH_USD_LAZY_DLOPEN`).
 * Keeps `libusd_ms.dylib` (4,023 static initializers, ~58 ms / ~36-61 MiB boot footprint)
 * completely unloaded until the first USD import/export, CacheFile USD read, Hydra engine call,
 * or Python `pxr` module import.
 *
 * Security confinement invariant:
 * - At startup (`confined_resolver_prepare_lazy`), snapshots the trusted pre-script values of
 *   `PXR_AR_DISABLE_PLUGIN_RESOLVER` and `PXR_PLUGINPATH_NAME` and verifies the confined resolver
 *   plugin manifest exists.
 * - On first bridge load (triggered by ANY Blender USD/Hydra entry point OR Python `_imp` loading
 *   any `pxr.*` module), temporarily restores the startup-snapshotted `PXR_*` env around
 *   `ArGetUnderlyingResolver()` so no script's `os.environ` mutation can hijack USD's primary
 *   resolver selection, installs the confinement judge callbacks, and fails closed if inactive.
 */

#include "usd_lazy_bridge_api.hh"

#include <pxr/pxr.h>

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <limits.h>
#ifdef __APPLE__
#  include <mach-o/dyld.h>
#else
#  include <unistd.h>
#endif
#include <mutex>
#include <optional>
#include <string>
#include <sys/stat.h>

namespace blender::io::usd {

namespace {

struct EnvSnapshot {
  bool captured = false;
  std::optional<std::string> disable_plugin_resolver;
  std::optional<std::string> plugin_path_name;
};

std::atomic<ConfinedPathJudge> g_saved_judge{nullptr};
std::atomic<ConfinedUnavailable> g_saved_unavailable{nullptr};
std::atomic<bool> g_bridge_loaded{false};
std::atomic<bool> g_resolver_activated{false};
std::atomic<bool> g_confined_active{false};
EnvSnapshot g_startup_env;
std::mutex g_env_mutex;

std::optional<std::string> read_env(const char *name)
{
  const char *v = std::getenv(name);
  if (v == nullptr) {
    return std::nullopt;
  }
  return std::string(v);
}

void write_env(const char *name, const std::optional<std::string> &val)
{
  if (val.has_value()) {
    setenv(name, val->c_str(), 1);
  }
  else {
    unsetenv(name);
  }
}

std::string executable_dir()
{
  std::string buf;
#ifdef __APPLE__
  uint32_t size = 0;
  _NSGetExecutablePath(nullptr, &size);
  buf.assign(size, '\0');
  if (_NSGetExecutablePath(buf.data(), &size) != 0) {
    return "";
  }
  const size_t nul = buf.find('\0');
  if (nul != std::string::npos) {
    buf.resize(nul);
  }
#else
  char link_buf[PATH_MAX];
  const ssize_t len = readlink("/proc/self/exe", link_buf, sizeof(link_buf) - 1);
  if (len <= 0) {
    return "";
  }
  link_buf[len] = '\0';
  buf.assign(link_buf, size_t(len));
#endif
  char resolved[PATH_MAX];
  if (realpath(buf.c_str(), resolved) != nullptr) {
    buf = resolved;
  }
  const size_t slash = buf.find_last_of('/');
  return slash == std::string::npos ? "" : buf.substr(0, slash);
}

bool file_exists(const std::string &path)
{
  struct stat st;
  return stat(path.c_str(), &st) == 0;
}

std::string find_bridge_dylib_path()
{
  const std::string exe_dir = executable_dir();
#ifdef __APPLE__
  if (!exe_dir.empty()) {
    const std::string bundled = exe_dir + "/../Resources/lib/libangelo_usd_bridge.dylib";
    if (file_exists(bundled)) {
      return bundled;
    }
    const std::string sibling = exe_dir + "/libangelo_usd_bridge.dylib";
    if (file_exists(sibling)) {
      return sibling;
    }
  }
  return "@rpath/libangelo_usd_bridge.dylib";
#else
  if (!exe_dir.empty()) {
    const std::string installed = exe_dir + "/lib/libangelo_usd_bridge.so";
    if (file_exists(installed)) {
      return installed;
    }
    const std::string build_lib = exe_dir + "/../lib/libangelo_usd_bridge.so";
    if (file_exists(build_lib)) {
      return build_lib;
    }
    const std::string sibling = exe_dir + "/libangelo_usd_bridge.so";
    if (file_exists(sibling)) {
      return sibling;
    }
  }
  return "libangelo_usd_bridge.so";
#endif
}

bool confined_plugin_manifest_present()
{
  const std::string exe_dir = executable_dir();
  if (exe_dir.empty()) {
    return false;
  }
#ifdef __APPLE__
  const std::string paths[] = {
      exe_dir + "/../Resources/lib/usd/blenderConfinedResolver/resources/plugInfo.json",
      exe_dir + "/../Resources/5.3/datafiles/usd/blenderConfinedResolver/resources/plugInfo.json",
  };
#else
  const std::string paths[] = {
      exe_dir + "/lib/usd/blenderConfinedResolver/resources/plugInfo.json",
      exe_dir + "/5.3/datafiles/usd/blenderConfinedResolver/resources/plugInfo.json",
      exe_dir + "/../lib/usd/blenderConfinedResolver/resources/plugInfo.json",
  };
#endif
  for (const std::string &p : paths) {
    if (file_exists(p)) {
      return true;
    }
  }
  return false;
}

std::atomic<const AngeloUSDBridgeAPI *> g_api{nullptr};
std::once_flag g_dlopen_once;
std::once_flag g_activate_once;
thread_local bool t_in_bridge_load = false;

void dlopen_bridge_only_impl()
{
  t_in_bridge_load = true;
  struct Guard {
    ~Guard()
    {
      t_in_bridge_load = false;
    }
  } guard;

  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (api == nullptr) {
    const std::string path = find_bridge_dylib_path();
    void *handle = dlopen(path.c_str(), RTLD_NOW | RTLD_GLOBAL);
    if (handle == nullptr) {
      fprintf(stderr, "Angelo USD lazy bridge dlopen failed (%s): %s\n", path.c_str(), dlerror());
    }
    else {
      api = g_api.load(std::memory_order_acquire);
      if (api == nullptr) {
        using GetApiFn = const AngeloUSDBridgeAPI *(*)();
        auto fn = reinterpret_cast<GetApiFn>(dlsym(handle, "angelo_usd_bridge_get_api"));
        if (fn == nullptr) {
          fprintf(stderr, "Angelo USD lazy bridge missing entry symbol: %s\n", dlerror());
        }
        else {
          api = fn();
        }
      }
    }
  }

  if (api != nullptr && api->abi_version == ANGELO_USD_BRIDGE_ABI_VERSION) {
    api->confined_resolver_set_judge(g_saved_judge.load(std::memory_order_acquire),
                                     g_saved_unavailable.load(std::memory_order_acquire));
    api->confined_resolver_prefer();
    g_api.store(api, std::memory_order_release);
    g_bridge_loaded.store(true, std::memory_order_release);
  }
}

void activate_resolver_impl()
{
  std::call_once(g_dlopen_once, dlopen_bridge_only_impl);
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (api == nullptr) {
    return;
  }

  t_in_bridge_load = true;
  struct Guard {
    ~Guard()
    {
      t_in_bridge_load = false;
    }
  } guard;

  std::lock_guard<std::mutex> env_lock(g_env_mutex);
  const std::optional<std::string> cur_disable = read_env("PXR_AR_DISABLE_PLUGIN_RESOLVER");
  const std::optional<std::string> cur_plugpath = read_env("PXR_PLUGINPATH_NAME");
  if (g_startup_env.captured) {
    write_env("PXR_AR_DISABLE_PLUGIN_RESOLVER", g_startup_env.disable_plugin_resolver);
    write_env("PXR_PLUGINPATH_NAME", g_startup_env.plugin_path_name);
  }

  const bool active = api->confined_resolver_active();
  g_confined_active.store(active, std::memory_order_release);
  g_resolver_activated.store(true, std::memory_order_release);

  if (g_startup_env.captured) {
    write_env("PXR_AR_DISABLE_PLUGIN_RESOLVER", cur_disable);
    write_env("PXR_PLUGINPATH_NAME", cur_plugpath);
  }
}

}  // namespace

extern "C" __attribute__((visibility("default"))) void angelo_usd_bridge_notify_loaded(
    const AngeloUSDBridgeAPI *api)
{
  if (api == nullptr || api->abi_version != ANGELO_USD_BRIDGE_ABI_VERSION) {
    return;
  }
  api->confined_resolver_set_judge(g_saved_judge.load(std::memory_order_acquire),
                                   g_saved_unavailable.load(std::memory_order_acquire));
  api->confined_resolver_prefer();
  g_api.store(api, std::memory_order_release);
  g_bridge_loaded.store(true, std::memory_order_release);
}

const AngeloUSDBridgeAPI *angelo_usd_bridge_ensure_loaded()
{
  if (t_in_bridge_load) {
    return g_api.load(std::memory_order_acquire);
  }
  std::call_once(g_activate_once, activate_resolver_impl);
  return g_api.load(std::memory_order_acquire);
}

/* --- Non-dlopen pure functions --- */

int USD_get_version()
{
  return PXR_VERSION;
}

double get_meters_per_unit(const USDExportParams &params)
{
  switch (params.convert_scene_units) {
    case SceneUnits::Centimeters:
      return 0.01;
    case SceneUnits::Millimeters:
      return 0.001;
    case SceneUnits::Kilometers:
      return 1000.0;
    case SceneUnits::Inches:
      return 0.0254;
    case SceneUnits::Feet:
      return 0.3048;
    case SceneUnits::Yards:
      return 0.9144;
    case SceneUnits::Custom:
      return double(params.custom_meters_per_unit);
    default:
      return 1.0;
  }
}

USDMeshReadParams create_mesh_read_params(const double motion_sample_time, const int read_flags)
{
  return {motion_sample_time, read_flags};
}

/* --- Confinement resolver hooks --- */

void confined_resolver_set_judge(ConfinedPathJudge judge, ConfinedUnavailable unavailable)
{
  g_saved_judge.store(judge, std::memory_order_release);
  g_saved_unavailable.store(unavailable, std::memory_order_release);
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (api != nullptr) {
    api->confined_resolver_set_judge(judge, unavailable);
  }
}

const char *confined_resolver_refusal()
{
  const ConfinedUnavailable unavailable = g_saved_unavailable.load(std::memory_order_acquire);
  return unavailable == nullptr ? nullptr : unavailable();
}

bool confined_resolver_prepare_lazy()
{
  std::unique_lock<std::mutex> env_lock(g_env_mutex);
  if (!g_startup_env.captured) {
    g_startup_env.disable_plugin_resolver = read_env("PXR_AR_DISABLE_PLUGIN_RESOLVER");
    g_startup_env.plugin_path_name = read_env("PXR_PLUGINPATH_NAME");
    g_startup_env.captured = true;
  }
  if (g_bridge_loaded.load(std::memory_order_acquire)) {
    env_lock.unlock();
    return confined_resolver_active();
  }
  /* If plugin resolvers are disabled at startup (e.g. PXR_AR_DISABLE_PLUGIN_RESOLVER=1) or our
   * confined resolver plugin manifest is absent, fail closed immediately without loading USD. */
  if (g_startup_env.disable_plugin_resolver.has_value() &&
      !g_startup_env.disable_plugin_resolver->empty() &&
      *g_startup_env.disable_plugin_resolver != "0")
  {
    return false;
  }
  if (g_startup_env.plugin_path_name.has_value() && !g_startup_env.plugin_path_name->empty()) {
    /* Non-empty startup PXR_PLUGINPATH_NAME could introduce a competing primary resolver plugin;
     * verify live immediately. */
    env_lock.unlock();
    return confined_resolver_active();
  }
  return confined_plugin_manifest_present();
}

void confined_resolver_prepare_bridge()
{
  if (t_in_bridge_load) {
    return;
  }
  std::call_once(g_dlopen_once, dlopen_bridge_only_impl);
}

bool confined_resolver_active()
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  if (api == nullptr) {
    return false;
  }
  return g_confined_active.load(std::memory_order_acquire);
}

bool confined_resolver_ok()
{
  return !g_resolver_activated.load(std::memory_order_acquire) ||
         g_confined_active.load(std::memory_order_acquire);
}

/* --- Lazily forwarded USD I/O, Hook, and CacheFile APIs --- */

bool USD_export(const bContext *C,
                const char *filepath,
                const USDExportParams *params,
                bool as_background_job,
                ReportList *reports)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  return api ? api->usd_export(C, filepath, params, as_background_job, reports) : false;
}

bool USD_import(bContext *C,
                const char *filepath,
                const USDImportParams *params,
                bool as_background_job,
                ReportList *reports)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  return api ? api->usd_import(C, filepath, params, as_background_job, reports) : false;
}

void USD_path_abs(char *path, const char *basepath, bool for_import)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  if (api) {
    api->usd_path_abs(path, basepath, for_import);
  }
}

void USD_register_hook(std::unique_ptr<USDHook> hook)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  if (api) {
    api->usd_register_hook(std::move(hook));
  }
}

void USD_unregister_hook(const USDHook *hook)
{
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (api == nullptr) {
    return;
  }
  api->usd_unregister_hook(hook);
}

USDHook *USD_find_hook_name(const char idname[])
{
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (api == nullptr) {
    return nullptr;
  }
  return api->usd_find_hook_name(idname);
}

CacheArchiveHandle *USD_create_handle(Main *bmain,
                                      const char *filepath,
                                      ListBaseT<CacheObjectPath> *object_paths)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  return api ? api->usd_create_handle(bmain, filepath, object_paths) : nullptr;
}

void USD_free_handle(CacheArchiveHandle *handle)
{
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (handle == nullptr || api == nullptr) {
    return;
  }
  api->usd_free_handle(handle);
}

void USD_get_transform(CacheReader *reader, float4x4 &r_mat_world, float time, float scale)
{
  if (reader == nullptr) {
    return;
  }
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  if (api) {
    api->usd_get_transform(reader, r_mat_world, time, scale);
  }
}

void USD_read_geometry(CacheReader *reader,
                       const Object *ob,
                       bke::GeometrySet &geometry_set,
                       USDMeshReadParams params,
                       const char **r_err_str)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  if (api) {
    api->usd_read_geometry(reader, ob, geometry_set, params, r_err_str);
  }
}

bool USD_mesh_topology_changed(CacheReader *reader,
                               const Object *ob,
                               const Mesh *existing_mesh,
                               double time,
                               const char **r_err_str)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  return api ? api->usd_mesh_topology_changed(reader, ob, existing_mesh, time, r_err_str) : false;
}

CacheReader *CacheReader_open_usd_object(CacheArchiveHandle *handle,
                                         CacheReader *reader,
                                         Object *object,
                                         const char *object_path)
{
  const AngeloUSDBridgeAPI *api = angelo_usd_bridge_ensure_loaded();
  return api ? api->cache_reader_open_usd_object(handle, reader, object, object_path) : nullptr;
}

void USD_CacheReader_free(CacheReader *reader)
{
  const AngeloUSDBridgeAPI *api = g_api.load(std::memory_order_acquire);
  if (reader == nullptr || api == nullptr) {
    return;
  }
  api->usd_cache_reader_free(reader);
}

}  // namespace blender::io::usd
