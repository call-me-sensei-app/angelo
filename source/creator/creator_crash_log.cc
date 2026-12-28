/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup creator
 *
 * The two-stage crash log (see `creator_crash_log.hh`). Everything named `minimal` here runs
 * after a crash with no lock and no allocation; everything else is best-effort.
 */

#ifndef WITH_PYTHON_MODULE

#  include <cerrno>
#  include <cstdint>
#  include <cstring>
#  include <mutex>

#  ifdef WIN32
#    include <windows.h>
#  else
#    include <dlfcn.h>
#    include <fcntl.h>
#    include <unistd.h>
#    if defined(HAVE_EXECINFO_H)
#      include <execinfo.h>
#    endif
#    if defined(__APPLE__)
#      include <mach-o/dyld.h>
#      include <mach-o/loader.h>
#      include <sys/ucontext.h>
#    elif defined(__linux__)
#      include <elf.h>
#      include <link.h>
#    endif
#  endif

#  include "BLI_fileops.hh"
#  include "BLI_listbase_iterator.hh"
#  include "BLI_path_utils.hh"
#  include "BLI_string.hh"
#  include "BLI_system.hh"

#  include "BKE_blender.hh" /* #BKE_blender_globals_crash_path_get. */
#  include "BKE_blender_version.h"
#  include "BKE_global.hh"
#  include "BKE_main.hh"
#  include "BKE_report.hh"
#  include "BKE_wm_runtime.hh"

#  ifdef WITH_PYTHON
#    include "BPY_extern_python.hh" /* #BPY_python_backtrace. */
#  endif

#  include "creator_crash_log.hh"
#  include "creator_intern.h"

namespace blender {

/* The crash path runs once per process (the handlers' re-entry guard), so its buffers are static:
 * nothing is allocated after a crash and a stack overflow leaves them reachable. */
static char crash_header[512];
static char crash_filepath_partial[FILE_MAX + 16];

#  ifndef WIN32
static char crash_binary_line[192];
static char crash_exec_name[64] =
#    if defined(__APPLE__)
    "Angelo";
#    else
    "angelo";
#    endif
static uintptr_t crash_exec_base = 0;
static uintptr_t crash_exec_text_start = 0;
static uintptr_t crash_exec_text_end = 0;
static bool crash_exec_initialized = false;
static bool crash_exec_symbols_stripped = false;

static const char *crash_path_basename(const char *path)
{
  if (path == nullptr || path[0] == '\0') {
    return "";
  }
  const char *slash = strrchr(path, '/');
  return (slash != nullptr && slash[1] != '\0') ? (slash + 1) : path;
}

static void crash_exec_info_init(const void *probe_fn)
{
  char uuid_str[64] = "";

#    if defined(__APPLE__)
  const struct mach_header *mh = _dyld_get_image_header(0);
  const intptr_t slide = _dyld_get_image_vmaddr_slide(0);
  const char *img_name = _dyld_get_image_name(0);
  if (img_name != nullptr) {
    const char *base_name = crash_path_basename(img_name);
    if (base_name[0] != '\0') {
      STRNCPY(crash_exec_name, base_name);
    }
  }
  if (mh != nullptr) {
    crash_exec_base = reinterpret_cast<uintptr_t>(mh);
    const bool is_64 = (mh->magic == MH_MAGIC_64 || mh->magic == MH_CIGAM_64);
    const uint8_t *cmd_ptr = reinterpret_cast<const uint8_t *>(mh) +
                             (is_64 ? sizeof(struct mach_header_64) : sizeof(struct mach_header));
    for (uint32_t i = 0; i < mh->ncmds; i++) {
      const auto *lc = reinterpret_cast<const struct load_command *>(cmd_ptr);
      if (lc->cmdsize == 0) {
        break;
      }
      if (is_64 && lc->cmd == LC_SEGMENT_64) {
        const auto *seg = reinterpret_cast<const struct segment_command_64 *>(cmd_ptr);
        if (strcmp(seg->segname, "__TEXT") == 0) {
          crash_exec_text_start = uintptr_t(seg->vmaddr) + uintptr_t(slide);
          crash_exec_text_end = crash_exec_text_start + uintptr_t(seg->vmsize);
        }
      }
      else if (lc->cmd == LC_UUID && lc->cmdsize >= sizeof(struct uuid_command)) {
        const auto *uc = reinterpret_cast<const struct uuid_command *>(cmd_ptr);
        const uint8_t *u = uc->uuid;
        SNPRINTF(uuid_str,
                 "%02X%02X%02X%02X-%02X%02X-%02X%02X-%02X%02X-%02X%02X%02X%02X%02X%02X",
                 u[0], u[1], u[2], u[3], u[4], u[5], u[6], u[7],
                 u[8], u[9], u[10], u[11], u[12], u[13], u[14], u[15]);
      }
      cmd_ptr += lc->cmdsize;
    }
  }
#    elif defined(__linux__)
  char exe_path[FILE_MAX] = "";
  const ssize_t link_len = readlink("/proc/self/exe", exe_path, sizeof(exe_path) - 1);
  if (link_len > 0) {
    exe_path[link_len] = '\0';
    const char *base_name = crash_path_basename(exe_path);
    if (base_name[0] != '\0') {
      STRNCPY(crash_exec_name, base_name);
    }
  }
  struct ElfProbe {
    uintptr_t base = 0;
    uintptr_t text_start = 0;
    uintptr_t text_end = 0;
    char *uuid_buf = nullptr;
    size_t uuid_cap = 0;
  } elf_probe{0, 0, 0, uuid_str, sizeof(uuid_str)};
  dl_iterate_phdr(
      [](struct dl_phdr_info *info, size_t /*size*/, void *data) -> int {
        auto *out = static_cast<ElfProbe *>(data);
        /* The main executable has an empty dlpi_name. */
        if (info->dlpi_name != nullptr && info->dlpi_name[0] != '\0') {
          return 0;
        }
        out->base = uintptr_t(info->dlpi_addr);
        for (ElfW(Half) i = 0; i < info->dlpi_phnum; i++) {
          const ElfW(Phdr) &ph = info->dlpi_phdr[i];
          if (ph.p_type == PT_LOAD && (ph.p_flags & PF_X) != 0) {
            const uintptr_t seg_start = out->base + uintptr_t(ph.p_vaddr);
            const uintptr_t seg_end = seg_start + uintptr_t(ph.p_memsz);
            if (out->text_start == 0 || seg_start < out->text_start) {
              out->text_start = seg_start;
            }
            if (seg_end > out->text_end) {
              out->text_end = seg_end;
            }
          }
          else if (ph.p_type == PT_NOTE && out->uuid_buf[0] == '\0') {
            const uint8_t *ptr = reinterpret_cast<const uint8_t *>(out->base +
                                                                   uintptr_t(ph.p_vaddr));
            const uint8_t *end = ptr + ph.p_memsz;
            while (ptr + sizeof(ElfW(Nhdr)) <= end) {
              const auto *nh = reinterpret_cast<const ElfW(Nhdr) *>(ptr);
              const size_t namesz_aligned = (size_t(nh->n_namesz) + 3u) & ~size_t(3u);
              const size_t descsz_aligned = (size_t(nh->n_descsz) + 3u) & ~size_t(3u);
              const uint8_t *name_ptr = ptr + sizeof(ElfW(Nhdr));
              const uint8_t *desc_ptr = name_ptr + namesz_aligned;
              const uint8_t *next_ptr = desc_ptr + descsz_aligned;
              if (next_ptr > end || next_ptr <= ptr) {
                break;
              }
              if (nh->n_type == NT_GNU_BUILD_ID && nh->n_namesz == 4 &&
                  memcmp(name_ptr, "GNU\0", 4) == 0 && nh->n_descsz > 0)
              {
                size_t pos = 0;
                for (size_t b = 0; b < nh->n_descsz && pos + 2 < out->uuid_cap; b++) {
                  static constexpr char HEX[] = "0123456789abcdef";
                  out->uuid_buf[pos++] = HEX[(desc_ptr[b] >> 4) & 0xF];
                  out->uuid_buf[pos++] = HEX[desc_ptr[b] & 0xF];
                }
                out->uuid_buf[pos] = '\0';
                break;
              }
              ptr = next_ptr;
            }
          }
        }
        return 1;
      },
      &elf_probe);
  crash_exec_base = elf_probe.base;
  crash_exec_text_start = elf_probe.text_start;
  crash_exec_text_end = elf_probe.text_end;
#    endif

  if (crash_exec_text_end > crash_exec_text_start) {
    crash_exec_initialized = true;
  }

  /* Detect at startup whether internal (non-exported) symbols in the main executable are stripped
   * or hidden (e.g., macOS `-exported_symbols_list` + `-dead_strip`, or stripped Linux release
   * binaries). If `dladdr` cannot resolve a static function to its own exact address, `dladdr`
   * would otherwise attribute internal frames to unrelated exported symbols megabytes away. */
  Dl_info probe_info = {};
  if (dladdr(probe_fn, &probe_info) == 0 || probe_info.dli_sname == nullptr ||
      probe_info.dli_saddr != probe_fn)
  {
    crash_exec_symbols_stripped = true;
  }

  if (crash_exec_initialized) {
    if (uuid_str[0] != '\0') {
      SNPRINTF(crash_binary_line,
               "# Binary: %s base=0x%016llx uuid=%s\n",
               crash_exec_name,
               static_cast<unsigned long long>(crash_exec_base),
               uuid_str);
    }
    else {
      SNPRINTF(crash_binary_line,
               "# Binary: %s base=0x%016llx\n",
               crash_exec_name,
               static_cast<unsigned long long>(crash_exec_base));
    }
  }
}
#  endif

void crash_log_init()
{
#  ifndef BUILD_DATE
  SNPRINTF(crash_header, "# " BLEND_VERSION_FMT ", Unknown revision\n", BLEND_VERSION_ARG);
#  else
  SNPRINTF(crash_header,
           "# " BLEND_VERSION_FMT ", Commit date: %s %s, Hash %s\n",
           BLEND_VERSION_ARG,
           build_commit_date,
           build_commit_time,
           build_hash);
#  endif
#  if !defined(WIN32)
  crash_exec_info_init(reinterpret_cast<const void *>(&crash_path_basename));
#  endif
#  if !defined(WIN32) && defined(HAVE_EXECINFO_H)
  /* The first #backtrace may load the unwinder (glibc loads `libgcc_s`, allocating): do it now. */
  void *frames[1];
  backtrace(frames, 1);
#  endif
}

/** `filepath` + ".partial": the full record's side file, never matched by `*.crash.txt`. */
static bool crash_partial_path(const char *filepath)
{
  const size_t len = strlen(filepath);
  if (len + sizeof(".partial") > sizeof(crash_filepath_partial)) {
    return false;
  }
  memcpy(crash_filepath_partial, filepath, len);
  memcpy(crash_filepath_partial + len, ".partial", sizeof(".partial"));
  return true;
}

void crash_log_write_reports(FILE *fp)
{
  /* Might be called after WM/Main exit, so needs to be careful about nullptr-checking before
   * de-referencing. */
  wmWindowManager *wm = G_MAIN ? static_cast<wmWindowManager *>(G_MAIN->wm.first()) : nullptr;
  if (wm == nullptr || wm->runtime == nullptr || wm->runtime->reports.lock == nullptr) {
    return;
  }
  ReportList &reports = wm->runtime->reports;
  /* Never wait: the crashed thread, or a thread stopped by the crash, may hold the lock. */
  if (!reports.lock->try_lock()) {
    fputs("# Info reports skipped: their lock is held\n", fp);
    return;
  }
  for (Report &report : reports.list) {
    fprintf(fp, "%s  # %s\n", report.message, report.typestr);
  }
  reports.lock->unlock();
}

#  ifndef WIN32

/* -------------------------------------------------------------------- */
/** \name POSIX: the minimal record
 *
 * Only `write(2)`, `open(2)` and #backtrace_symbols_fd (no allocation), with text formatted into
 * static buffers by hand (`snprintf` is not async-signal-safe).
 * \{ */

static constexpr int CRASH_FRAMES_MAX = 128;
static void *crash_frames[CRASH_FRAMES_MAX];
static char crash_signal_line[192];

static void crash_out(int fd, const char *text)
{
  size_t len = strlen(text);
  while (len > 0) {
    const ssize_t written = write(fd, text, len);
    if (written < 0 && errno == EINTR) {
      continue;
    }
    if (written <= 0) {
      return;
    }
    text += written;
    len -= size_t(written);
  }
}

/** Append `text` to `buf` (of `buf_size`, NUL-terminated), truncating. */
static void crash_append(char *buf, size_t buf_size, const char *text)
{
  size_t len = strlen(buf);
  while (*text && len + 1 < buf_size) {
    buf[len++] = *text++;
  }
  buf[len] = '\0';
}

/** Append `value` in hexadecimal ("0x", at least `digits` digits) or decimal (`digits` 0). */
static void crash_append_number(char *buf, size_t buf_size, uintptr_t value, int digits)
{
  const uintptr_t base = digits ? 16 : 10;
  char text[32];
  char *p = text + sizeof(text) - 1;
  *p = '\0';
  do {
    *--p = "0123456789abcdef"[value % base];
    value /= base;
    digits--;
  } while ((value != 0 || digits > 0) && p > text + 2);
  if (base == 16) {
    *--p = 'x';
    *--p = '0';
  }
  crash_append(buf, buf_size, p);
}

static void crash_append_int(char *buf, size_t buf_size, long value)
{
  if (value < 0) {
    crash_append(buf, buf_size, "-");
    crash_append_number(buf, buf_size, uintptr_t(-(value + 1)) + 1, 0);
    return;
  }
  crash_append_number(buf, buf_size, uintptr_t(value), 0);
}

static const char *crash_signal_name(int signum)
{
  switch (signum) {
    case SIGSEGV:
      return "SIGSEGV";
    case SIGBUS:
      return "SIGBUS";
    case SIGILL:
      return "SIGILL";
    case SIGFPE:
      return "SIGFPE";
    case SIGTRAP:
      return "SIGTRAP";
    case SIGABRT:
      return "SIGABRT";
  }
  return "signal";
}

/** "# Signal 11 (SIGSEGV), code 2, fault address 0x...": what crashed, before the stack. */
static void crash_signal_line_build(int signum, const siginfo_t *info)
{
  char *line = crash_signal_line;
  const size_t size = sizeof(crash_signal_line);
  line[0] = '\0';
  crash_append(line, size, "# Signal ");
  crash_append_int(line, size, signum);
  crash_append(line, size, " (");
  crash_append(line, size, crash_signal_name(signum));
  crash_append(line, size, ")");
  if (info) {
    crash_append(line, size, ", code ");
    crash_append_int(line, size, info->si_code);
    crash_append(line, size, ", fault address ");
    crash_append_number(line, size, uintptr_t(info->si_addr), 2 * sizeof(uintptr_t));
  }
  crash_append(line, size, "\n");
}

/** The crashed thread's stack, the faulting instruction first. */
static int crash_frames_capture(const void *ucontext)
{
  int num = 0;
#    if defined(__APPLE__)
  /* macOS' #backtrace starts above the faulting function when it has no frame of its own (a
   * leaf), so name the faulting instruction from the interrupted context first. */
  if (ucontext) {
    const ucontext_t *uc = static_cast<const ucontext_t *>(ucontext);
#      if defined(__arm64__) || defined(__aarch64__)
    crash_frames[num++] = reinterpret_cast<void *>(uc->uc_mcontext->__ss.__pc);
#      elif defined(__x86_64__)
    crash_frames[num++] = reinterpret_cast<void *>(uc->uc_mcontext->__ss.__rip);
#      endif
  }
#    else
  (void)ucontext; /* glibc's #backtrace unwinds through the signal frame itself. */
#    endif
#    if defined(HAVE_EXECINFO_H)
  num += backtrace(crash_frames + num, CRASH_FRAMES_MAX - num);
#    endif
  return num;
}

static char crash_frame_line[512];

static void crash_frame_write_rva(
    int fd, int index, const char *image, uintptr_t pc, uintptr_t base)
{
  const uintptr_t rva = (pc >= base) ? (pc - base) : 0;
  char *line = crash_frame_line;
  const size_t cap = sizeof(crash_frame_line);
  line[0] = '\0';
#    if defined(__APPLE__)
  /* Standard macOS `backtrace_symbols` stripped format: parsed by `crash_log._MAC` with exact
   * image base in `symbol` and exact image-relative byte RVA in `offset`. */
  crash_append_int(line, cap, index);
  crash_append(line, cap, "   ");
  crash_append(line, cap, image[0] ? image : crash_exec_name);
  crash_append(line, cap, "  ");
  crash_append_number(line, cap, pc, 2 * sizeof(uintptr_t));
  crash_append(line, cap, "  ");
  crash_append_number(line, cap, base, 1);
  crash_append(line, cap, " + ");
  crash_append_number(line, cap, rva, 0);
  crash_append(line, cap, "\n");
#    else
  /* Standard glibc `backtrace_symbols` stripped format: parsed by `crash_log._LINUX` with exact
   * image-relative hex RVA in `offset`. */
  (void)index;
  crash_append(line, cap, image[0] ? image : crash_exec_name);
  crash_append(line, cap, "(+");
  crash_append_number(line, cap, rva, 1);
  crash_append(line, cap, ") [");
  crash_append_number(line, cap, pc, 1);
  crash_append(line, cap, "]\n");
#    endif
  crash_out(fd, line);
}

static void crash_frame_write_symbol(
    int fd, int index, const char *image, uintptr_t pc, const char *sym, uintptr_t sym_offset)
{
  char *line = crash_frame_line;
  const size_t cap = sizeof(crash_frame_line);
  line[0] = '\0';
#    if defined(__APPLE__)
  crash_append_int(line, cap, index);
  crash_append(line, cap, "   ");
  crash_append(line, cap, image[0] ? image : "?");
  crash_append(line, cap, "  ");
  crash_append_number(line, cap, pc, 2 * sizeof(uintptr_t));
  crash_append(line, cap, "  ");
  crash_append(line, cap, sym);
  crash_append(line, cap, " + ");
  crash_append_number(line, cap, sym_offset, 0);
  crash_append(line, cap, "\n");
#    else
  (void)index;
  crash_append(line, cap, image[0] ? image : "?");
  crash_append(line, cap, "(");
  crash_append(line, cap, sym);
  crash_append(line, cap, "+");
  crash_append_number(line, cap, sym_offset, 1);
  crash_append(line, cap, ") [");
  crash_append_number(line, cap, pc, 1);
  crash_append(line, cap, "]\n");
#    endif
  crash_out(fd, line);
}

/**
 * Write captured frames.
 * - `allow_dladdr == false` (minimal record): 100% async-signal-safe; main-executable frames are
 *   formatted directly with pre-cached `crash_exec_base` + RVA (zero locks, zero heap) when
 *   internal symbols are stripped, and other frames use `backtrace_symbols_fd`.
 * - `allow_dladdr == true` (full record): resolves each frame with `dladdr` so system library
 *   symbols stay intact while stripped / distant-export frames emit exact image-relative RVAs
 *   for offline `.dSYM` / `.debug` symbolication instead of misleading exported symbols.
 */
static void crash_frames_write(int fd, int frames_num, bool allow_dladdr)
{
  constexpr uintptr_t MAX_SYMBOL_DISTANCE = 0x20000; /* 128 KiB: reject bogus distant exports. */
  constexpr uintptr_t MAX_STRIPPED_EXPORT_DISTANCE = 0x400; /* 1 KiB when internal symbols hidden. */

  for (int i = 0; i < frames_num; i++) {
    const uintptr_t pc = reinterpret_cast<uintptr_t>(crash_frames[i]);
    const bool in_main_exec = (crash_exec_text_start != 0 && pc >= crash_exec_text_start &&
                               pc < crash_exec_text_end);

    if (!allow_dladdr) {
      if (in_main_exec && crash_exec_symbols_stripped && crash_exec_initialized) {
        crash_frame_write_rva(fd, i, crash_exec_name, pc, crash_exec_base);
        continue;
      }
#    if defined(HAVE_EXECINFO_H)
      backtrace_symbols_fd(&crash_frames[i], 1, fd);
#    endif
      continue;
    }

    Dl_info info = {};
    if (dladdr(crash_frames[i], &info) != 0 && (info.dli_fbase != nullptr || in_main_exec)) {
      const uintptr_t base = in_main_exec ? crash_exec_base :
                                            reinterpret_cast<uintptr_t>(info.dli_fbase);
      const char *image = in_main_exec ? crash_exec_name : crash_path_basename(info.dli_fname);
      const uintptr_t saddr = reinterpret_cast<uintptr_t>(info.dli_saddr);
      const uintptr_t max_dist = (in_main_exec && crash_exec_symbols_stripped) ?
                                     MAX_STRIPPED_EXPORT_DISTANCE :
                                     MAX_SYMBOL_DISTANCE;
      if (info.dli_sname != nullptr && info.dli_sname[0] != '\0' && saddr != 0 && pc >= saddr &&
          (pc - saddr) <= max_dist)
      {
        crash_frame_write_symbol(fd, i, image, pc, info.dli_sname, pc - saddr);
      }
      else {
        crash_frame_write_rva(fd, i, image, pc, base);
      }
      continue;
    }

    if (in_main_exec && crash_exec_initialized) {
      crash_frame_write_rva(fd, i, crash_exec_name, pc, crash_exec_base);
      continue;
    }
#    if defined(HAVE_EXECINFO_H)
    backtrace_symbols_fd(&crash_frames[i], 1, fd);
#    endif
  }
}

/**
 * Header and signal first (no stack walk can delay them), then the stack. Returns the number of
 * frames, which the full record writes again.
 */
static int crash_write_minimal(int fd, const void *ucontext)
{
  crash_out(fd, crash_header);
  crash_out(fd, crash_signal_line);
  if (crash_binary_line[0] != '\0') {
    crash_out(fd, crash_binary_line);
  }
  crash_out(fd, "\n# backtrace\n");
  const int frames_num = crash_frames_capture(ucontext);
  crash_frames_write(fd, frames_num, /*allow_dladdr=*/false);
  return frames_num;
}

/**
 * A crash record of this user's alone: created afresh (an old record of this user's is removed first, and the
 * record is never opened through a link or over a file someone else left, which in a shared sticky `/tmp` this user
 * cannot remove), readable and writable by its owner only, whatever the umask. `crash_log.py` reads only records
 * that are this user's alone, so a co-user can neither plant one nor rewrite one. Async-signal-safe.
 */
static int crash_open_private(const char *filepath)
{
  unlink(filepath);
  return open(filepath, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name POSIX: the full record (best-effort)
 * \{ */

/**
 * Header, signal, Info reports, then the stack and the Python stack: the layout `crash_log.py`
 * reads (the header line, then everything after the last `# backtrace`). Written to a side file
 * that replaces the minimal record only when complete, so a stage that faults or blocks here
 * leaves the minimal record intact.
 */
static void crash_write_full(const char *filepath, int frames_num)
{
  if (!crash_partial_path(filepath)) {
    return;
  }
  const int partial_fd = crash_open_private(crash_filepath_partial);
  if (partial_fd == -1) {
    return;
  }
  FILE *fp = fdopen(partial_fd, "wb");
  if (fp == nullptr) {
    close(partial_fd);
    unlink(crash_filepath_partial);
    return;
  }
  fputs(crash_header, fp);
  fputs(crash_signal_line, fp);
  if (crash_binary_line[0] != '\0') {
    fputs(crash_binary_line, fp);
  }
  crash_log_write_reports(fp);
  fputs("\n# backtrace\n", fp);
  fflush(fp);
  crash_frames_write(fileno(fp), frames_num, /*allow_dladdr=*/true);
#    ifdef WITH_PYTHON
  BPY_python_backtrace(fp);
#    endif
  const bool complete = (fflush(fp) == 0) && !ferror(fp);
  fclose(fp);
  if (complete) {
    BLI_rename_overwrite(crash_filepath_partial, filepath);
  }
  else {
    unlink(crash_filepath_partial);
  }
}

/** \} */

void crash_log_write_posix(int signum, const siginfo_t *info, const void *ucontext)
{
  static char filepath[FILE_MAX];
  crash_signal_line_build(signum, info);

  if (app_state.signal.use_console_crash_handler) {
    const int frames_num = crash_write_minimal(STDERR_FILENO, ucontext);
    /* The extras last, so a held `stderr` lock cannot hide the stack; the stack again after the
     * reports, so no report text follows the last `# backtrace` (as in the full record). */
    crash_log_write_reports(stderr);
    fputs("\n# backtrace\n", stderr);
    fflush(stderr);
    crash_frames_write(STDERR_FILENO, frames_num, /*allow_dladdr=*/true);
#    ifdef WITH_PYTHON
    BPY_python_backtrace(stderr);
#    endif
    fflush(stderr);
    return;
  }

  BKE_blender_globals_crash_path_get(filepath);
  const int fd = crash_open_private(filepath);
  if (fd == -1) {
    crash_out(STDERR_FILENO, "Unable to save '");
    crash_out(STDERR_FILENO, filepath);
    crash_out(STDERR_FILENO, "', falling back to console\n");
    crash_write_minimal(STDERR_FILENO, ucontext);
    return;
  }
  const int frames_num = crash_write_minimal(fd, ucontext);
  close(fd);
  /* After the record: a full `stdout` pipe nobody reads cannot keep it from the file. */
  crash_out(STDOUT_FILENO, "Writing: ");
  crash_out(STDOUT_FILENO, filepath);
  crash_out(STDOUT_FILENO, "\n");

  crash_write_full(filepath, frames_num);
}

#  else /* WIN32 */

/* -------------------------------------------------------------------- */
/** \name Windows
 *
 * The filter runs on the crashed thread, which may hold the heap, CRT or loader lock: the minimal
 * record uses only Win32 file calls and static buffers (little stack: an overflow leaves little);
 * the rest is bounded by the watchdog. `os_info` is null for an abort.
 * \{ */

static wchar_t crash_filepath_utf16[FILE_MAX];

static void crash_out_win(HANDLE handle, const char *text)
{
  DWORD written = 0;
  WriteFile(handle, text, DWORD(strlen(text)), &written, nullptr);
}

static void crash_write_minimal_win(HANDLE handle, const void *os_info)
{
  crash_out_win(handle, crash_header);
  if (os_info == nullptr) {
    crash_out_win(handle, "# Signal 22 (SIGABRT)\n");
  }
  crash_out_win(handle, "\n# backtrace\n");
  BLI_windows_exception_write_record(handle, os_info);
}

/**
 * Header, Info reports, then the exception record (none for an abort), the stack walk (of the
 * calling thread for an abort) and the Python stack.
 */
static void crash_write_full_win(FILE *fp, const void *os_info)
{
  fputs(crash_header, fp);
  crash_log_write_reports(fp);
  fputs("\n# backtrace\n", fp);
  BLI_system_backtrace_with_os_info(fp, os_info);
#    ifdef WITH_PYTHON
  BPY_python_backtrace(fp);
#    endif
}

void crash_log_write_windows(const char *filepath, const void *os_info, const bool minimal_only)
{
  const HANDLE console = GetStdHandle(STD_ERROR_HANDLE);
  if (app_state.signal.use_console_crash_handler) {
    crash_write_minimal_win(console, os_info);
    if (!minimal_only) {
      crash_write_full_win(stderr, os_info);
      fflush(stderr);
    }
    return;
  }

  HANDLE file = INVALID_HANDLE_VALUE;
  if (MultiByteToWideChar(CP_UTF8, 0, filepath, -1, crash_filepath_utf16, FILE_MAX) > 0) {
    file = CreateFileW(crash_filepath_utf16,
                       GENERIC_WRITE,
                       FILE_SHARE_READ,
                       nullptr,
                       CREATE_ALWAYS,
                       FILE_ATTRIBUTE_NORMAL,
                       nullptr);
  }
  if (file == INVALID_HANDLE_VALUE) {
    crash_out_win(console, "Unable to save '");
    crash_out_win(console, filepath);
    crash_out_win(console, "', falling back to console\n");
    crash_write_minimal_win(console, os_info);
    return;
  }
  crash_write_minimal_win(file, os_info);
  CloseHandle(file);
  /* After the record: a full `stdout` pipe nobody reads cannot keep it from the file. */
  const HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
  crash_out_win(out, "Writing: ");
  crash_out_win(out, filepath);
  crash_out_win(out, "\n");
  if (minimal_only || !crash_partial_path(filepath)) {
    return;
  }

  /* The full record replaces the minimal one only when complete (see #crash_write_full). */
  FILE *fp = BLI_fopen(crash_filepath_partial, "wb");
  if (fp == nullptr) {
    return;
  }
  crash_write_full_win(fp, os_info);
  const bool complete = (fflush(fp) == 0) && !ferror(fp);
  fclose(fp);
  if (complete) {
    BLI_rename_overwrite(crash_filepath_partial, filepath);
  }
  else {
    BLI_delete(crash_filepath_partial, false, false);
  }
}

/** \} */

#  endif /* WIN32 */

}  // namespace blender

#endif /* WITH_PYTHON_MODULE */
