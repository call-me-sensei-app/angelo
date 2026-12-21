/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "deformable_plugin.h"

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

namespace {

using GetVTableFn = const AngeloDefGpuVTable *(*)(void);

static std::string def_module_dir()
{
#if defined(_WIN32)
  HMODULE mod = nullptr;
  if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                              GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          reinterpret_cast<LPCSTR>(&def_module_dir),
                          &mod) ||
      !mod)
  {
    return {};
  }
  char path[MAX_PATH * 4];
  DWORD len = GetModuleFileNameA(mod, path, DWORD(sizeof(path)));
  if (len == 0 || len >= sizeof(path)) return {};
  std::string s(path, len);
  size_t pos = s.find_last_of("\\/");
  return (pos == std::string::npos) ? std::string() : s.substr(0, pos + 1);
#else
  Dl_info info{};
  if (dladdr(reinterpret_cast<const void *>(&def_module_dir), &info) == 0 ||
      info.dli_fname == nullptr)
  {
    return {};
  }
  std::string s(info.dli_fname);
  size_t pos = s.find_last_of('/');
  return (pos == std::string::npos) ? std::string() : s.substr(0, pos + 1);
#endif
}

static const AngeloDefGpuVTable *load_def_companion(const char *stem, const char *sym)
{
  const std::string dir = def_module_dir();
  if (dir.empty()) return nullptr;
#if defined(_WIN32)
  const std::string full = dir + stem + ".dll";
  HMODULE h = LoadLibraryExA(full.c_str(), nullptr,
                             LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetVTableFn>(GetProcAddress(h, sym));
  if (!fn) { FreeLibrary(h); return nullptr; }
  const AngeloDefGpuVTable *vt = fn();
  if (!vt || !vt->query_info) { FreeLibrary(h); return nullptr; }
  return vt;
#elif defined(__APPLE__)
  (void)stem;
  (void)sym;
  return nullptr;
#else
  const std::string full = dir + "lib" + stem + ".so";
  void *h = dlopen(full.c_str(), RTLD_LAZY | RTLD_LOCAL);
  if (!h) return nullptr;
  auto fn = reinterpret_cast<GetVTableFn>(dlsym(h, sym));
  if (!fn) { dlclose(h); return nullptr; }
  const AngeloDefGpuVTable *vt = fn();
  if (!vt || !vt->query_info) { dlclose(h); return nullptr; }
  return vt;
#endif
}

}  // namespace

extern "C" {

const AngeloDefGpuVTable *angelo_def_hip_vtable(void)
{
  static const AngeloDefGpuVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_def_companion("bf_intern_angelo_deformable_hip",
                                "angelo_def_hip_get_vtable");
  });
  return cached;
}

const AngeloDefGpuVTable *angelo_def_oneapi_vtable(void)
{
  static const AngeloDefGpuVTable *cached = nullptr;
  static std::once_flag once;
  std::call_once(once, []() {
    cached = load_def_companion("bf_intern_angelo_deformable_oneapi",
                                "angelo_def_oneapi_get_vtable");
  });
  return cached;
}

}  // extern "C"
