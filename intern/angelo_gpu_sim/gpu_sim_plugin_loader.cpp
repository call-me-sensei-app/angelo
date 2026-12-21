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

static std::string current_module_dir()
{
#if defined(_WIN32)
  HMODULE mod = nullptr;
  if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                              GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          reinterpret_cast<LPCSTR>(&current_module_dir),
                          &mod) ||
      !mod)
  {
    return {};
  }
  char path[MAX_PATH * 4];
  DWORD len = GetModuleFileNameA(mod, path, DWORD(sizeof(path)));
  if (len == 0 || len >= sizeof(path)) {
    return {};
  }
  std::string s(path, len);
  size_t pos = s.find_last_of("\\/");
  return (pos == std::string::npos) ? std::string() : s.substr(0, pos + 1);
#else
  Dl_info info{};
  if (dladdr(reinterpret_cast<const void *>(&current_module_dir), &info) == 0 ||
      info.dli_fname == nullptr)
  {
    return {};
  }
  std::string s(info.dli_fname);
  size_t pos = s.find_last_of('/');
  return (pos == std::string::npos) ? std::string() : s.substr(0, pos + 1);
#endif
}

static const AngeloGpuSimBackendVTable *load_companion_vtable(const char *stem,
                                                              const char *symbol_name)
{
  const std::string dir = current_module_dir();
  if (dir.empty()) {
    return nullptr;
  }
#if defined(_WIN32)
  const std::string full = dir + stem + ".dll";
  HMODULE h = LoadLibraryExA(full.c_str(), nullptr,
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
  if (!vt || !vt->available) {
    FreeLibrary(h);
    return nullptr;
  }
  return vt;
#elif defined(__APPLE__)
  (void)stem;
  (void)symbol_name;
  return nullptr;
#else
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
  if (!vt || !vt->available) {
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
                                   "angelo_gpu_sim_hip_get_vtable");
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
                                   "angelo_gpu_sim_oneapi_get_vtable");
  });
  return cached;
}

}  // extern "C"
