/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "gpu_sim_internal.h"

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
#endif

namespace {

using GetVTableFn = const AngeloGpuSimBackendVTable *(*)(void);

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
static std::string current_module_dir()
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
                                   "angelo_gpu_sim_hip_get_vtable_v2");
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
                                   "angelo_gpu_sim_oneapi_get_vtable_v2");
  });
  return cached;
}

}  // extern "C"
