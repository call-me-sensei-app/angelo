/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "gpu_sim_internal.h"
#include "gpu_sim_apic_fluid_internal.h"
#include "gpu_sim_airflow_internal.h"

#include <mutex>
#include <string>

#if defined(_WIN32)
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#else
#  include <dlfcn.h>
#endif

#ifdef ANGELO_GPUSIM_HAS_HIP_STATIC
extern "C" const AngeloGpuSimBackendVTable *angelo_gpu_sim_hip_get_vtable_static(void);
extern "C" const AngeloApicBackendVTable *angelo_gpu_sim_hip_get_apic_vtable_static(void);
extern "C" const AngeloAirflowBackendVTable *angelo_gpu_sim_hip_get_airflow_vtable_static(void);
#endif

namespace {

using GetVTableFn = const AngeloGpuSimBackendVTable *(*)(void);
using GetApicVTableFn = const AngeloApicBackendVTable *(*)(void);
using GetAirflowVTableFn = const AngeloAirflowBackendVTable *(*)(void);

#if defined(_WIN32)
static std::wstring current_module_dir_w()
{
  HMODULE mod = nullptr;
  if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                              GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          reinterpret_cast<LPCWSTR>(&current_module_dir_w),
                          &mod) ||
      !mod)
  {
    return {};
  }
  wchar_t path[MAX_PATH * 4];
  DWORD len = GetModuleFileNameW(mod, path, DWORD(sizeof(path) / sizeof(wchar_t)));
  if (len == 0 || len >= (sizeof(path) / sizeof(wchar_t))) {
    return {};
  }
  std::wstring s(path, len);
  size_t pos = s.find_last_of(L"\\/");
  return (pos == std::wstring::npos) ? std::wstring() : s.substr(0, pos + 1);
}
#else
[[maybe_unused]] static std::string current_module_dir()
{
  Dl_info info{};
  if (dladdr(reinterpret_cast<const void *>(&current_module_dir), &info) == 0 ||
      info.dli_fname == nullptr)
  {
    return {};
  }
  std::string s(info.dli_fname);
  size_t pos = s.find_last_of('/');
  return (pos == std::string::npos) ? std::string() : s.substr(0, pos + 1);
}
#endif

static const AngeloGpuSimBackendVTable *load_companion_vtable(const char *stem,
                                                              const char *symbol_name)
{
#if defined(_WIN32)
  const std::wstring dir = current_module_dir_w();
  if (dir.empty()) {
    return nullptr;
  }
  std::wstring wstem;
  for (const char *p = stem; *p; ++p) {
    wstem.push_back(static_cast<wchar_t>(static_cast<unsigned char>(*p)));
  }
  const std::wstring full = dir + wstem + L".dll";
  HMODULE h = LoadLibraryExW(full.c_str(), nullptr,
                             LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
  if (!h) {
    return nullptr;
  }
  auto fn = reinterpret_cast<GetVTableFn>(GetProcAddress(h, symbol_name));
  if (!fn) {
    FreeLibrary(h);
    return nullptr;
  }
  const AngeloGpuSimBackendVTable *vt = fn();
  if (!vt || vt->abi_version != ANGELO_GPUSIM_VTABLE_ABI_VERSION ||
      vt->struct_size != static_cast<uint32_t>(sizeof(AngeloGpuSimBackendVTable)) || !vt->available)
  {
    FreeLibrary(h);
    return nullptr;
  }
  return vt;
#elif defined(__APPLE__)
  (void)stem;
  (void)symbol_name;
  return nullptr;
#else
  const std::string dir = current_module_dir();
  if (dir.empty()) {
    return nullptr;
  }
  const std::string full = dir + "lib" + stem + ".so";
  void *h = dlopen(full.c_str(), RTLD_LAZY | RTLD_LOCAL);
  if (!h) {
    return nullptr;
  }
  auto fn = reinterpret_cast<GetVTableFn>(dlsym(h, symbol_name));
  if (!fn) {
    dlclose(h);
    return nullptr;
  }
  const AngeloGpuSimBackendVTable *vt = fn();
  if (!vt || vt->abi_version != ANGELO_GPUSIM_VTABLE_ABI_VERSION ||
      vt->struct_size != static_cast<uint32_t>(sizeof(AngeloGpuSimBackendVTable)) || !vt->available)
  {
    dlclose(h);
    return nullptr;
  }
  return vt;
#endif
}

[[maybe_unused]] static bool apic_vtable_valid(const AngeloApicBackendVTable *vt)
{
  return vt != nullptr &&
         vt->abi_version == ANGELO_APIC_VTABLE_ABI_VERSION &&
         vt->struct_size == static_cast<uint32_t>(sizeof(AngeloApicBackendVTable)) &&
         vt->backend_id > 0 &&
         vt->apic_create != nullptr &&
         vt->apic_destroy != nullptr &&
         vt->apic_upload_solid != nullptr &&
         vt->apic_upload_particles != nullptr &&
         vt->apic_step_substeps != nullptr &&
         vt->apic_read_particles != nullptr &&
         vt->apic_read_surface_grid != nullptr &&
         vt->steam_create != nullptr &&
         vt->steam_destroy != nullptr &&
         vt->steam_upload_solid != nullptr &&
         vt->steam_step_frame != nullptr;
}

static const AngeloApicBackendVTable *load_companion_apic_vtable(const char *stem,
                                                                 const char *symbol_name)
{
#if defined(_WIN32)
  const std::wstring dir = current_module_dir_w();
  if (dir.empty()) return nullptr;
  std::wstring wstem;
  for (const char *p = stem; *p; ++p) wstem.push_back(static_cast<wchar_t>(static_cast<unsigned char>(*p)));
  const std::wstring full = dir + wstem + L".dll";
  HMODULE h = LoadLibraryExW(full.c_str(), nullptr,
                             LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetApicVTableFn>(GetProcAddress(h, symbol_name));
  if (!fn) { FreeLibrary(h); return nullptr; }
  const AngeloApicBackendVTable *vt = fn();
  if (!apic_vtable_valid(vt))
  {
    FreeLibrary(h);
    return nullptr;
  }
  return vt;
#elif defined(__APPLE__)
  (void)stem;
  (void)symbol_name;
  return nullptr;
#else
  const std::string dir = current_module_dir();
  if (dir.empty()) return nullptr;
  const std::string full = dir + "lib" + stem + ".so";
  void *h = dlopen(full.c_str(), RTLD_LAZY | RTLD_LOCAL);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetApicVTableFn>(dlsym(h, symbol_name));
  if (!fn) { dlclose(h); return nullptr; }
  const AngeloApicBackendVTable *vt = fn();
  if (!apic_vtable_valid(vt))
  {
    dlclose(h);
    return nullptr;
  }
  return vt;
#endif
}

}  // namespace

extern "C" {

const AngeloGpuSimBackendVTable *angelo_gpu_sim_hip_vtable(void)
{
#ifdef ANGELO_GPUSIM_HAS_HIP_STATIC
  return angelo_gpu_sim_hip_get_vtable_static();
#else
  static const AngeloGpuSimBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_vtable("bf_intern_angelo_gpu_sim_hip",
                                   "angelo_gpu_sim_hip_get_vtable_v3");
  });
  return cached;
#endif
}

const AngeloGpuSimBackendVTable *angelo_gpu_sim_oneapi_vtable(void)
{
  static const AngeloGpuSimBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_vtable("bf_intern_angelo_gpu_sim_oneapi",
                                   "angelo_gpu_sim_oneapi_get_vtable_v3");
  });
  return cached;
}

const AngeloApicBackendVTable *angelo_gpu_sim_hip_apic_vtable(void)
{
#ifdef ANGELO_GPUSIM_HAS_HIP_STATIC
  return angelo_gpu_sim_hip_get_apic_vtable_static();
#else
  static const AngeloApicBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_apic_vtable("bf_intern_angelo_gpu_sim_hip",
                                        "angelo_gpu_sim_hip_get_apic_vtable_v1");
  });
  return cached;
#endif
}

const AngeloApicBackendVTable *angelo_gpu_sim_oneapi_apic_vtable(void)
{
  static const AngeloApicBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_apic_vtable("bf_intern_angelo_gpu_sim_oneapi",
                                        "angelo_gpu_sim_oneapi_get_apic_vtable_v1");
  });
  return cached;
}

[[maybe_unused]] static bool airflow_vtable_valid(const AngeloAirflowBackendVTable *vt,
                                                  int32_t expected_backend_id)
{
  return vt != nullptr &&
         vt->abi_version == ANGELO_AIRFLOW_VTABLE_ABI_VERSION &&
         vt->struct_size == static_cast<uint32_t>(sizeof(AngeloAirflowBackendVTable)) &&
         vt->backend_id == expected_backend_id &&
         vt->airflow_create != nullptr &&
         vt->airflow_destroy != nullptr &&
         vt->airflow_upload_state != nullptr &&
         vt->airflow_step_fluid != nullptr;
}

static const AngeloAirflowBackendVTable *load_companion_airflow_vtable(const char *stem,
                                                                       const char *symbol_name,
                                                                       int32_t expected_backend_id)
{
#if defined(_WIN32)
  const std::wstring dir = current_module_dir_w();
  if (dir.empty()) return nullptr;
  std::wstring wstem;
  for (const char *p = stem; *p; ++p) {
    wstem.push_back(static_cast<wchar_t>(static_cast<unsigned char>(*p)));
  }
  const std::wstring full = dir + wstem + L".dll";
  HMODULE h = LoadLibraryExW(full.c_str(), nullptr,
                             LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetAirflowVTableFn>(GetProcAddress(h, symbol_name));
  if (!fn) { FreeLibrary(h); return nullptr; }
  const AngeloAirflowBackendVTable *vt = fn();
  if (!airflow_vtable_valid(vt, expected_backend_id)) { FreeLibrary(h); return nullptr; }
  return vt;
#elif defined(__APPLE__)
  (void)stem;
  (void)symbol_name;
  (void)expected_backend_id;
  return nullptr;
#else
  const std::string dir = current_module_dir();
  if (dir.empty()) return nullptr;
  const std::string full = dir + "lib" + stem + ".so";
  void *h = dlopen(full.c_str(), RTLD_LAZY | RTLD_LOCAL);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetAirflowVTableFn>(dlsym(h, symbol_name));
  if (!fn) { dlclose(h); return nullptr; }
  const AngeloAirflowBackendVTable *vt = fn();
  if (!airflow_vtable_valid(vt, expected_backend_id)) { dlclose(h); return nullptr; }
  return vt;
#endif
}

const AngeloAirflowBackendVTable *angelo_gpu_sim_hip_airflow_vtable(void)
{
#ifdef ANGELO_GPUSIM_HAS_HIP_STATIC
  const auto *vt = angelo_gpu_sim_hip_get_airflow_vtable_static();
  return airflow_vtable_valid(vt, ANGELO_GPUSIM_BACKEND_HIP) ? vt : nullptr;
#else
  static const AngeloAirflowBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_airflow_vtable("bf_intern_angelo_gpu_sim_hip",
                                           "angelo_gpu_sim_hip_get_airflow_vtable_v3",
                                           ANGELO_GPUSIM_BACKEND_HIP);
  });
  return cached;
#endif
}

const AngeloAirflowBackendVTable *angelo_gpu_sim_oneapi_airflow_vtable(void)
{
  static const AngeloAirflowBackendVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_companion_airflow_vtable("bf_intern_angelo_gpu_sim_oneapi",
                                           "angelo_gpu_sim_oneapi_get_airflow_vtable_v3",
                                           ANGELO_GPUSIM_BACKEND_ONEAPI);
  });
  return cached;
}

}  // extern "C"
