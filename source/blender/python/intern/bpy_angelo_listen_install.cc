/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * How every `listen()` in the process reaches `may_listen` (bpy_angelo_listen.hh), per platform. Installed once from
 * `main` before Python starts, so the libraries add-ons load later (Python's `_socket`, ZeroMQ, gRPC, libuv) are
 * covered as they load. A refused listen fails with EACCES (WSAEACCES on Windows), as Python's guard refuses.
 *
 * - Linux: `listen` is defined here and exported from the executable (symbols_unix.map), so it wins symbol resolution
 *   for every shared library (they look the executable up first); the real one is the next definition (RTLD_NEXT).
 * - macOS: two-level namespaces bind each image to libSystem's `listen` directly, so each image's own symbol pointers
 *   for `_listen` (lazy and non-lazy, as the indirect symbol table names them) are pointed here as dyld adds the image
 *   (`_dyld_register_func_for_add_image`, which also visits the images already loaded). Images in the shared cache
 *   (the system's own) are left alone.
 * - Windows: every module's import address table entry holding `ws2_32!listen` is pointed here: the modules loaded
 *   at install, each module the loader maps after (`LdrRegisterDllNotification`), and a rescan from Python's guard
 *   each tick while refusing, in case a notification came before a module's imports were bound.
 *
 * Not seen, as documented: a library that makes the system call itself, one that looks `listen` up at run time
 * (`dlsym`, `GetProcAddress`; Python's `ctypes` lookups are refused by the guard's audit hook) or a delay-loaded import.
 */

#include "bpy_angelo_listen.hh"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstring>
#include <new>
#include <vector>

#if defined(__APPLE__)
#  include <dlfcn.h>
#  include <mach-o/dyld.h>
#  include <mach-o/loader.h>
#  include <mach-o/nlist.h>
#  include <sys/mman.h>
#  include <unistd.h>
#elif defined(__linux__)
#  include <dlfcn.h>
#elif defined(_WIN32)
#  include <windows.h>
/* After windows.h. */
#  include <intrin.h>
#  include <psapi.h>
#endif

namespace blender::angelo_listen {

static bool done_installing = false;

static void copy_path(const char *path, char *out, const size_t size)
{
  if (size == 0) {
    return;
  }
  const size_t length = path ? (std::min)(std::strlen(path), size - 1) : 0;
  if (length) {
    std::memcpy(out, path, length);
  }
  out[length] = '\0';
}

#if defined(__APPLE__) || defined(__linux__)

void image_of(const void *address, char *out, const size_t size)
{
  Dl_info info = {};
  copy_path(dladdr(address, &info) ? info.dli_fname : nullptr, out, size);
}

#endif

/* -------------------------------------------------------------------- */
/** \name macOS
 * \{ */

#if defined(__APPLE__)

#  ifndef MH_DYLIB_IN_CACHE
#    define MH_DYLIB_IN_CACHE 0x80000000
#  endif

using ListenFn = int (*)(int, int);
static ListenFn real_listen = nullptr;

static int guarded_listen(const int fd, const int backlog)
{
  if (!may_listen(fd, __builtin_return_address(0))) {
    errno = EACCES;
    return -1;
  }
  return real_listen(fd, backlog);
}

static void point_here(void **slot, const bool read_only)
{
  if (*slot == reinterpret_cast<void *>(&guarded_listen)) {
    return;
  }
  const uintptr_t page_size = uintptr_t(getpagesize());
  void *page = reinterpret_cast<void *>(uintptr_t(slot) & ~(page_size - 1));
  if (read_only && mprotect(page, page_size, PROT_READ | PROT_WRITE) != 0) {
    return; /* Left as it was: this image's listens go unjudged (installed() still says true for the rest). */
  }
  *slot = reinterpret_cast<void *>(&guarded_listen);
  if (read_only) {
    mprotect(page, page_size, PROT_READ);
  }
}

static void rebind_image(const mach_header *header, const intptr_t slide)
{
  if (header->magic != MH_MAGIC_64 || (header->flags & MH_DYLIB_IN_CACHE)) {
    return;
  }
  const auto *image = reinterpret_cast<const mach_header_64 *>(header);
  const segment_command_64 *linkedit = nullptr;
  const symtab_command *symtab = nullptr;
  const dysymtab_command *dysymtab = nullptr;
  const auto *first = reinterpret_cast<const load_command *>(image + 1);
  const load_command *command = first;
  for (uint32_t i = 0; i < image->ncmds; i++) {
    if (command->cmd == LC_SEGMENT_64) {
      const auto *segment = reinterpret_cast<const segment_command_64 *>(command);
      if (std::strcmp(segment->segname, SEG_LINKEDIT) == 0) {
        linkedit = segment;
      }
    }
    else if (command->cmd == LC_SYMTAB) {
      symtab = reinterpret_cast<const symtab_command *>(command);
    }
    else if (command->cmd == LC_DYSYMTAB) {
      dysymtab = reinterpret_cast<const dysymtab_command *>(command);
    }
    command = reinterpret_cast<const load_command *>(reinterpret_cast<const char *>(command) + command->cmdsize);
  }
  if (!linkedit || !symtab || !dysymtab || !dysymtab->nindirectsyms) {
    return;
  }
  const uintptr_t base = uintptr_t(slide) + linkedit->vmaddr - linkedit->fileoff;
  const auto *symbols = reinterpret_cast<const nlist_64 *>(base + symtab->symoff);
  const char *strings = reinterpret_cast<const char *>(base + symtab->stroff);
  const auto *indirect = reinterpret_cast<const uint32_t *>(base + dysymtab->indirectsymoff);
  command = first;
  for (uint32_t i = 0; i < image->ncmds; i++) {
    if (command->cmd == LC_SEGMENT_64) {
      const auto *segment = reinterpret_cast<const segment_command_64 *>(command);
      const bool data = std::strncmp(segment->segname, "__DATA", 6) == 0; /* __DATA, __DATA_CONST, __DATA_DIRTY. */
      const auto *sections = reinterpret_cast<const section_64 *>(segment + 1);
      for (uint32_t s = 0; data && s < segment->nsects; s++) {
        const section_64 &section = sections[s];
        const uint32_t type = section.flags & SECTION_TYPE;
        if (type != S_LAZY_SYMBOL_POINTERS && type != S_NON_LAZY_SYMBOL_POINTERS) {
          continue;
        }
        const bool read_only = (segment->initprot & VM_PROT_WRITE) == 0 ||
                               std::strcmp(segment->segname, "__DATA_CONST") == 0;
        auto **slots = reinterpret_cast<void **>(uintptr_t(slide) + section.addr);
        const uint32_t *indices = indirect + section.reserved1;
        for (uint64_t n = 0; n < section.size / sizeof(void *); n++) {
          const uint32_t index = indices[n];
          if (index & (INDIRECT_SYMBOL_ABS | INDIRECT_SYMBOL_LOCAL) || index >= symtab->nsyms) {
            continue;
          }
          const uint32_t name = symbols[index].n_un.n_strx;
          if (name < symtab->strsize && std::strcmp(strings + name, "_listen") == 0) {
            point_here(&slots[n], read_only);
          }
        }
      }
    }
    command = reinterpret_cast<const load_command *>(reinterpret_cast<const char *>(command) + command->cmdsize);
  }
}

void install()
{
  if (done_installing) {
    return;
  }
  real_listen = reinterpret_cast<ListenFn>(dlsym(RTLD_DEFAULT, "listen"));
  if (real_listen == nullptr) {
    return;
  }
  done_installing = true;
  _dyld_register_func_for_add_image(rebind_image); /* Visits every image already loaded, then each new one. */
}

void rescan() {}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Linux
 * \{ */

#elif defined(__linux__)

using ListenFn = int (*)(int, int);
/** libc's `listen`, looked up once by `install` (from `main`); a listen before that looks it up itself. */
static std::atomic<ListenFn> real_listen{nullptr};

static ListenFn next_listen()
{
  ListenFn found = real_listen.load(std::memory_order_acquire);
  if (found == nullptr) {
    found = reinterpret_cast<ListenFn>(dlsym(RTLD_NEXT, "listen"));
    real_listen.store(found, std::memory_order_release);
  }
  return found;
}

void install()
{
  next_listen();
  done_installing = true; /* `listen` below is the executable's, exported (symbols_unix.map). */
}

void rescan() {}

}  // namespace blender::angelo_listen

#  ifndef __THROW
#    define __THROW
#  endif

/** Every `listen()` of every library in the process, which find the executable's definition first. */
extern "C" __attribute__((visibility("default"))) int listen(int fd, int backlog) __THROW
{
  if (!blender::angelo_listen::may_listen(fd, __builtin_return_address(0))) {
    errno = EACCES;
    return -1;
  }
  const blender::angelo_listen::ListenFn real = blender::angelo_listen::next_listen();
  if (real == nullptr) {
    errno = ENOSYS;
    return -1;
  }
  return real(fd, backlog);
}

namespace blender::angelo_listen {

  /** \} */

/* -------------------------------------------------------------------- */
/** \name Windows
 * \{ */

#elif defined(_WIN32)

using ListenFn = int(WINAPI *)(UINT_PTR, int);
static ListenFn real_listen = nullptr;
/* The set of modules last patched, as an order-free digest: a load and an unload in one tick change it while the
 * count stays the same (delta review of 1cf0673c950, N4). */
static uint64_t modules_seen = 0;

static uint64_t module_set(const HMODULE *modules, const DWORD count)
{
  uint64_t digest = count;
  for (DWORD i = 0; i < count; i++) {
    uint64_t value = uint64_t(reinterpret_cast<uintptr_t>(modules[i]));
    value ^= value >> 33; /* A 64-bit finalizer (MurmurHash3's fmix64), so a sum of handles can't collide by moving. */
    value *= 0xff51afd7ed558ccdULL;
    value ^= value >> 33;
    value *= 0xc4ceb9fe1a85ec53ULL;
    value ^= value >> 33;
    digest += value;
  }
  return digest;
}

static int WINAPI guarded_listen(const UINT_PTR socket, const int backlog)
{
  if (!may_listen(intptr_t(socket), _ReturnAddress())) {
    SetLastError(10013); /* WSAEACCES (winsock2.h is not included here). */
    return -1;          /* SOCKET_ERROR */
  }
  return real_listen(socket, backlog);
}

void image_of(const void *address, char *out, const size_t size)
{
  HMODULE module = nullptr;
  wchar_t wide[MAX_PATH] = L"";
  if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                         static_cast<LPCWSTR>(address),
                         &module))
  {
    GetModuleFileNameW(module, wide, MAX_PATH);
  }
  char path[PATH_SIZE] = "";
  WideCharToMultiByte(CP_UTF8, 0, wide, -1, path, int(sizeof(path)), nullptr, nullptr);
  copy_path(path, out, size);
}

static void patch_module(HMODULE module)
{
  auto *base = reinterpret_cast<BYTE *>(module);
  const auto *dos = reinterpret_cast<const IMAGE_DOS_HEADER *>(base);
  if (real_listen == nullptr || base == nullptr || dos->e_magic != IMAGE_DOS_SIGNATURE) {
    return;
  }
  const auto *nt = reinterpret_cast<const IMAGE_NT_HEADERS *>(base + dos->e_lfanew);
  if (nt->Signature != IMAGE_NT_SIGNATURE) {
    return;
  }
  const IMAGE_DATA_DIRECTORY &imports = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
  if (imports.VirtualAddress == 0) {
    return;
  }
  /* By value: a `listen` imported by name or by ordinal holds the same address once bound. */
  for (auto *entry = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR *>(base + imports.VirtualAddress); entry->Name;
       entry++)
  {
    for (auto *thunk = reinterpret_cast<IMAGE_THUNK_DATA *>(base + entry->FirstThunk); thunk->u1.Function; thunk++)
    {
      if (reinterpret_cast<ListenFn>(thunk->u1.Function) != real_listen) {
        continue;
      }
      DWORD old;
      if (VirtualProtect(&thunk->u1.Function, sizeof(thunk->u1.Function), PAGE_READWRITE, &old)) {
        thunk->u1.Function = reinterpret_cast<ULONG_PTR>(&guarded_listen);
        VirtualProtect(&thunk->u1.Function, sizeof(thunk->u1.Function), old, &old);
      }
    }
  }
}

/* Every module of the process, however many (delta review of int29, N4: a fixed list of 1024 left the rest
 * unpatched and out of the digest). False when they can't be listed. It runs inside the loader's notification too,
 * so an allocation failure returns false rather than unwind through ntdll (delta review of int30, N5). */
static bool list_modules_or_throw(std::vector<HMODULE> &modules)
{
  modules.resize(modules.empty() ? 1024 : modules.size());
  for (int attempt = 0; attempt < 4; attempt++) {
    DWORD bytes = 0;
    const DWORD capacity = DWORD(modules.size() * sizeof(HMODULE));
    if (!K32EnumProcessModules(GetCurrentProcess(), modules.data(), capacity, &bytes)) {
      return false;
    }
    if (bytes <= capacity) {
      modules.resize(bytes / sizeof(HMODULE));
      return true;
    }
    modules.resize(bytes / sizeof(HMODULE) + 64); /* More were loaded meanwhile: list them all again. */
  }
  return false;
}

static bool list_modules(std::vector<HMODULE> &modules) noexcept
{
  try {
    return list_modules_or_throw(modules);
  }
  catch (const std::bad_alloc &) {
    return false;
  }
  catch (...) { /* Anything else (std::length_error, say) the same way: never std::terminate (int31 review N4). */
    return false;
  }
}

/* `record`: the tick's rescan and install(), which have seen every module bound. The loader's notification comes
 * before the new module's imports are bound, so it never records the set: the tick's rescan then patches the
 * importer once bound (delta review of int29, N4). */
static void patch_all(const bool record)
{
  if (real_listen == nullptr) {
    HMODULE winsock = GetModuleHandleW(L"ws2_32.dll");
    real_listen = winsock ? reinterpret_cast<ListenFn>(GetProcAddress(winsock, "listen")) : nullptr;
    if (real_listen == nullptr) {
      return; /* Nothing has Winsock yet: the module that brings it in is patched when it is mapped. */
    }
  }
  std::vector<HMODULE> modules;
  if (!list_modules(modules)) {
    return;
  }
  for (const HMODULE module : modules) {
    patch_module(module);
  }
  if (record) {
    modules_seen = module_set(modules.data(), DWORD(modules.size()));
  }
}

struct DllNotification {
  ULONG Flags;
  const void *FullDllName;
  const void *BaseDllName;
  void *DllBase;
  ULONG SizeOfImage;
};
using NotificationFn = VOID(CALLBACK *)(ULONG reason, const DllNotification *data, void *context);
using RegisterFn = LONG(NTAPI *)(ULONG flags, NotificationFn function, void *context, void **cookie);

static VOID CALLBACK on_dll(const ULONG reason, const DllNotification *data, void * /*context*/)
{
  if (reason != 1 /* LDR_DLL_NOTIFICATION_REASON_LOADED */ || data == nullptr) {
    return;
  }
  if (real_listen == nullptr) {
    patch_all(false); /* This module may be the one that brought Winsock in (its imports bind after this). */
  }
  else {
    patch_module(static_cast<HMODULE>(data->DllBase));
  }
}

void install()
{
  if (done_installing) {
    return;
  }
  auto *ntdll = GetModuleHandleW(L"ntdll.dll");
  auto *register_notification = ntdll ? reinterpret_cast<RegisterFn>(
                                            GetProcAddress(ntdll, "LdrRegisterDllNotification")) :
                                        nullptr;
  void *cookie = nullptr;
  if (register_notification == nullptr || register_notification(0, on_dll, nullptr, &cookie) != 0) {
    return;
  }
  done_installing = true;
  patch_all(true);
}

void rescan()
{
  if (!done_installing) {
    return;
  }
  std::vector<HMODULE> modules;
  if (list_modules(modules) && module_set(modules.data(), DWORD(modules.size())) != modules_seen) {
    patch_all(true); /* Only while add-on servers are refused (the guard's tick), so one listing a tick is all. */
  }
}

  /** \} */

#else

void install() {}
void rescan() {}
void image_of(const void * /*address*/, char *out, const size_t size)
{
  copy_path(nullptr, out, size);
}

#endif

bool installed()
{
  return done_installing;
}

}  // namespace blender::angelo_listen
