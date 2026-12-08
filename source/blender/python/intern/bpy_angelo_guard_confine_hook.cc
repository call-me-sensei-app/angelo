/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's audit hook (PEP 578), a C callback registered before Python starts
 * (doc/angelo/script_confinement.rst). Until the first agent script it returns after one comparison; afterwards
 * every event it judges (files, programs, native code, the network, introspection, thread starts) is refused on a
 * confined thread, and code made or run there becomes agent code.
 */

#include <Python.h>

#include <array>
#include <atomic>
#include <cctype>
#include <cstring>
#include <optional>
#include <string>
#include <vector>
#include <string_view>
#include <unordered_map>

#ifndef _WIN32
#  include <sys/ioctl.h>
#endif

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_strict.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_winpath.hh"

namespace blender::angelo_guard {

/* The refusal of a path a check can't read as text (bpy_angelo_guard_confine_pipeline.hh declares it with the
 * pipeline's own names, which this file's `Kind` would clash with). */
extern const char *const UNREADABLE_PATH;

enum class Kind {
  File,
  Process,
  Native,
  Guard,
  Thread,
  Import,
  SetAttr,
  Network,
  Startup,
  ProcessState,
  Environment,
  Signal
};

/** A path argument: its index, how it is used, and the index of its folder descriptor (-1: none). */
struct PathArg {
  int index;
  char role; /* 'o': open (read or write by its mode), 'r', 'w': its bytes written, 'm': made, removed or its
              * mode, owner, times or flags changed (judged as a write, never recorded), 'v': something moved here,
              * 'l': a link made here, 's': a link's source, 't': a link's target, 'f': a descriptor, 'g': a glob
              * pattern's folder, 'd': an sqlite database. What the record keeps of each: changes.hh. */
  int dir_fd;
};

struct Event {
  Kind kind;
  PathArg paths[2] = {{-1, 0, -1}, {-1, 0, -1}};
};

static const std::unordered_map<std::string_view, Event> &events()
{
  static const std::unordered_map<std::string_view, Event> table = {
      {"open", {Kind::File, {{0, 'o', -1}}}},
      {"os.rename", {Kind::File, {{0, 'm', 2}, {1, 'v', 3}}}},
      {"os.remove", {Kind::File, {{0, 'm', 1}}}},
      {"os.rmdir", {Kind::File, {{0, 'm', 1}}}},
      {"os.mkdir", {Kind::File, {{0, 'm', 2}}}},
      {"os.chmod", {Kind::File, {{0, 'm', 2}}}},
      {"os.chown", {Kind::File, {{0, 'm', 3}}}},
      {"os.utime", {Kind::File, {{0, 'm', 3}}}},
      {"os.truncate", {Kind::File, {{0, 'w', -1}}}},
      {"os.chflags", {Kind::File, {{0, 'm', -1}}}},
      {"os.link", {Kind::File, {{0, 's', 2}, {1, 'l', 3}}}},
      {"os.symlink", {Kind::File, {{0, 't', -1}, {1, 'l', 2}}}},
      {"os.listdir", {Kind::File, {{0, 'r', -1}}}},
      {"os.scandir", {Kind::File, {{0, 'r', -1}}}},
      {"os.chdir", {Kind::File, {{0, 'r', -1}}}},
      {"os.fwalk", {Kind::File, {{0, 'r', 4}}}},
      /* Python 3.13's os.walk raises its own event before its first scandir (found by the inventory's probe): the
       * top folder, judged as the listing it is. */
      {"os.walk", {Kind::File, {{0, 'r', -1}}}},
      /* pathlib's own walk and globs raise theirs before their first scandir (the inventory's stdlib events): the
       * folder, judged as the listing it is. */
      {"pathlib.Path.walk", {Kind::File, {{0, 'r', -1}}}},
      {"pathlib.Path.glob", {Kind::File, {{0, 'r', -1}}}},
      {"pathlib.Path.rglob", {Kind::File, {{0, 'r', -1}}}},
      /* Windows: a descriptor's raw handle is its file (judged as the descriptor is). A handle made into a
       * descriptor (msvcrt.open_osfhandle) is judged by its wrapper as every handle is (wrap_io.cc, handle_wraps: one
       * the script made, or a file it may use), never refused whole: multiprocessing's spawn makes its own pipe a
       * descriptor before its start, which is refused as a program (build3, 6c49a17). */
      {"msvcrt.get_osfhandle", {Kind::File, {{0, 'f', -1}}}},
      {"os.lockf", {Kind::File, {{0, 'f', -1}}}}, /* A lock on a descriptor: judged as its file. */
      /* fcntl's descriptor calls (flags, locks, a device's requests): judged as the descriptor's file. */
      {"fcntl.fcntl", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.ioctl", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.flock", {Kind::File, {{0, 'f', -1}}}},
      {"fcntl.lockf", {Kind::File, {{0, 'f', -1}}}},
      /* A signal to one of this process's threads (Angelo's own among them). */
      {"signal.pthread_kill", {Kind::ProcessState}},
      {"msvcrt.locking", {Kind::File, {{0, 'f', -1}}}},
      {"os.listxattr", {Kind::File, {{0, 'r', -1}}}},
      {"os.getxattr", {Kind::File, {{0, 'r', -1}}}},
      {"os.setxattr", {Kind::File, {{0, 'm', -1}}}},
      {"os.removexattr", {Kind::File, {{0, 'm', -1}}}},
      /* Changes CPython raises no event for: their wrappers raise these (bpy_angelo_guard_confine_wrap_lookup.cc,
       * `audit_wraps`), with the path and its folder descriptor. A FIFO or device node made is judged as a write,
       * the link walk included; a new root folder for the process is refused. */
      {"angelo.os.mkfifo", {Kind::File, {{0, 'm', 1}}}},
      {"angelo.os.mknod", {Kind::File, {{0, 'm', 1}}}},
      {"angelo.os.chroot", {Kind::ProcessState}},
      {"shutil.copyfile", {Kind::File, {{0, 'r', -1}, {1, 'w', -1}}}},
      {"shutil.copymode", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"shutil.copystat", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"shutil.copytree", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"shutil.move", {Kind::File, {{0, 'm', -1}, {1, 'm', -1}}}},
      {"shutil.rmtree", {Kind::File, {{0, 'm', 1}}}},
      {"shutil.chown", {Kind::File, {{0, 'm', -1}}}},
      {"shutil.make_archive", {Kind::File, {{0, 'w', -1}, {2, 'r', -1}}}},
      {"shutil.unpack_archive", {Kind::File, {{0, 'r', -1}, {1, 'm', -1}}}},
      {"sqlite3.connect", {Kind::File, {{0, 'd', -1}}}},
      {"glob.glob", {Kind::File, {{0, 'g', -1}}}},
      {"glob.glob/2", {Kind::File, {{0, 'g', 3}}}},
      {"tempfile.mkstemp", {Kind::File, {{0, 'w', -1}}}},
      {"tempfile.mkdtemp", {Kind::File, {{0, 'm', -1}}}},
      {"mmap.__new__", {Kind::File, {{0, 'f', -1}}}},
      {"_winapi.CreateJunction", {Kind::File, {{0, 't', -1}, {1, 'l', -1}}}},
      /* `shutil.copy2` / `copy` / `copytree` on Windows (Python 3.12+) copy through CopyFile2 directly, raising no
       * `shutil.copyfile` event (head-10/11 re-read MUST): judged as that copy is, source read, target written. */
      {"_winapi.CopyFile2", {Kind::File, {{0, 'r', -1}, {1, 'w', -1}}}},
      /* Windows' raw handles (`_winapi.ReadFile` reads one with no descriptor to judge): judged as a write, its
       * strictest use, whatever access it asks for. */
      {"_winapi.CreateFile", {Kind::File, {{0, 'w', -1}}}},
      {"subprocess.Popen", {Kind::Process}},
      {"os.system", {Kind::Process}},
      {"os.exec", {Kind::Process}},
      {"os.spawn", {Kind::Process}},
      {"os.posix_spawn", {Kind::Process}},
      {"os.fork", {Kind::Process}},
      {"os.forkpty", {Kind::Process}},
      {"os.startfile", {Kind::Process}},
      {"os.startfile/2", {Kind::Process}},
      {"_winapi.CreateProcess", {Kind::Process}},
      /* Other processes: a handle to one (to end it or read what it holds), and WMI queries, which read every
       * process's command line (where tokens are passed). */
      {"_winapi.OpenProcess", {Kind::Process}},
      {"_winapi.TerminateProcess", {Kind::Process}},
      {"_wmi.exec_query", {Kind::Process}},
      /* A signal: refused while confined; Angelo's own code reaches only itself and its descendants (_owned.cc). */
      {"os.kill", {Kind::Signal}},
      {"os.killpg", {Kind::Signal}},
      /* A named pipe server other processes connect to. */
      {"_winapi.CreateNamedPipe", {Kind::Network}},
      {"pty.spawn", {Kind::Process}},
      {"webbrowser.open", {Kind::Process}},
      {"os.add_dll_directory", {Kind::Native}},
      {"sys.addaudithook", {Kind::Guard}},
      {"sys.settrace", {Kind::Guard}},
      {"sys.setprofile", {Kind::Guard}},
      {"sys.monitoring.register_callback", {Kind::Guard}},
      {"sys._current_frames", {Kind::Guard}},
      {"gc.get_objects", {Kind::Guard}},
      {"gc.get_referrers", {Kind::Guard}},
      {"gc.get_referents", {Kind::Guard}},
      {"function.__new__", {Kind::Guard}},
      /* Every thread's current exception, with its traceback's frames (as sys._current_frames). */
      {"sys._current_exceptions", {Kind::Guard}},
      {"sqlite3.enable_load_extension", {Kind::Native}},
      {"sqlite3.load_extension", {Kind::Native}},
      {"_thread.start_new_thread", {Kind::Thread}},
      {"_thread.start_joinable_thread", {Kind::Thread}},
      {"import", {Kind::Import}},
      {"object.__setattr__", {Kind::SetAttr}},
      {"object.__delattr__", {Kind::SetAttr}},
      {"urllib.Request", {Kind::Network}},
      /* The Windows registry: its Run keys start programs at login. Reads stay; every change is refused. */
      {"winreg.SetValue", {Kind::Startup}},
      {"winreg.CreateKey", {Kind::Startup}},
      {"winreg.DeleteKey", {Kind::Startup}},
      {"winreg.DeleteValue", {Kind::Startup}},
      {"winreg.LoadKey", {Kind::Startup}},
      {"winreg.SaveKey", {Kind::Startup}},
      {"winreg.ConnectRegistry", {Kind::Network}},
      {"winreg.DisableReflectionKey", {Kind::Startup}}, /* A key's reflection changed for every program. */
      {"winreg.EnableReflectionKey", {Kind::Startup}},
      /* The whole process's limits: they can't be raised back, and every program Angelo starts inherits them
       * (bpy_angelo_guard_confine_process.cc has the rest of the process's state). */
      /* The environment and the working folder: every program Angelo starts and every relative path it opens
       * (refused inside a region too, whatever installed code makes the change). `os.chdir` is judged as a path
       * first. */
      {"os.putenv", {Kind::Environment}},
      {"os.unsetenv", {Kind::Environment}},
      {"resource.setrlimit", {Kind::ProcessState}},
      {"resource.prlimit", {Kind::ProcessState}},
  };
  return table;
}

/** Event families refused whole on a confined thread: the network and foreign code. */
static const std::pair<const char *, Kind> FAMILY_PREFIXES[] = {
    {"socket.", Kind::Network},   {"http.client.", Kind::Network}, {"ftplib.", Kind::Network},
    {"smtplib.", Kind::Network},  {"imaplib.", Kind::Network},     {"poplib.", Kind::Network},
    {"nntplib.", Kind::Network},  {"telnetlib.", Kind::Network},   {"ctypes.", Kind::Native},
    {"_ctypes.", Kind::Native},   {"cffi.", Kind::Native},
};

static std::optional<Kind> family(const char *event)
{
  for (const auto &[prefix, kind] : FAMILY_PREFIXES) {
    if (strncmp(event, prefix, strlen(prefix)) == 0) {
      return kind;
    }
  }
  return std::nullopt;
}

static constexpr long WRITE_FLAGS = 0x1 | 0x2 | 0x40 | 0x200 | 0x400 | 0x8 | 0x100 | 0x800;

/** A path argument as UTF-8 text, a descriptor (`r_fd`), or nothing (None or another type: no file). */
static std::optional<std::string> path_text(PyObject *value, int *r_fd)
{
  *r_fd = -1;
  if (value == nullptr || value == Py_None) {
    return std::nullopt;
  }
  if (PyLong_Check(value)) {
    *r_fd = int(PyLong_AsLong(value));
    PyErr_Clear();
    return std::nullopt;
  }
  if (PyUnicode_Check(value)) {
    Py_ssize_t size = 0;
    const char *text = PyUnicode_AsUTF8AndSize(value, &size);
    if (text != nullptr) {
      return std::string(text, size_t(size));
    }
    PyErr_Clear(); /* Surrogates: the system's own encoding. */
    PyObject *encoded = PyUnicode_EncodeFSDefault(value);
    if (encoded == nullptr) {
      PyErr_Clear();
      return std::string("\x01unresolvable"); /* Refused: fail closed. */
    }
    std::string result(PyBytes_AS_STRING(encoded), size_t(PyBytes_GET_SIZE(encoded)));
    Py_DECREF(encoded);
    return result;
  }
  if (PyBytes_Check(value)) {
    return std::string(PyBytes_AS_STRING(value), size_t(PyBytes_GET_SIZE(value)));
  }
  return std::nullopt;
}

static int uri_hex_nibble(const char c)
{
  if (c >= '0' && c <= '9') {
    return c - '0';
  }
  if (c >= 'a' && c <= 'f') {
    return 10 + (c - 'a');
  }
  if (c >= 'A' && c <= 'F') {
    return 10 + (c - 'A');
  }
  return -1;
}

static bool uri_valid_utf8(const std::string_view text)
{
  size_t i = 0;
  while (i < text.size()) {
    const unsigned char b0 = static_cast<unsigned char>(text[i]);
    if (b0 == 0x00) {
      return false;
    }
    if (b0 <= 0x7F) {
      i += 1;
    }
    else if (b0 >= 0xC2 && b0 <= 0xDF) {
      if (i + 1 >= text.size()) {
        return false;
      }
      const unsigned char b1 = static_cast<unsigned char>(text[i + 1]);
      if ((b1 & 0xC0) != 0x80) {
        return false;
      }
      i += 2;
    }
    else if (b0 >= 0xE0 && b0 <= 0xEF) {
      if (i + 2 >= text.size()) {
        return false;
      }
      const unsigned char b1 = static_cast<unsigned char>(text[i + 1]);
      const unsigned char b2 = static_cast<unsigned char>(text[i + 2]);
      if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80) {
        return false;
      }
      if ((b0 == 0xE0 && b1 < 0xA0) || (b0 == 0xED && b1 >= 0xA0)) {
        return false;
      }
      i += 3;
    }
    else if (b0 >= 0xF0 && b0 <= 0xF4) {
      if (i + 3 >= text.size()) {
        return false;
      }
      const unsigned char b1 = static_cast<unsigned char>(text[i + 1]);
      const unsigned char b2 = static_cast<unsigned char>(text[i + 2]);
      const unsigned char b3 = static_cast<unsigned char>(text[i + 3]);
      if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80 || (b3 & 0xC0) != 0x80) {
        return false;
      }
      if ((b0 == 0xF0 && b1 < 0x90) || (b0 == 0xF4 && b1 >= 0x90)) {
        return false;
      }
      i += 4;
    }
    else {
      return false;
    }
  }
  return true;
}

static std::optional<std::string> uri_percent_decode(const std::string_view raw)
{
  std::string out;
  out.reserve(raw.size());
  for (size_t i = 0; i < raw.size(); i++) {
    const char c = raw[i];
    if (c == '\0') {
      return std::nullopt;
    }
    if (c == '%') {
      if (i + 2 >= raw.size()) {
        return std::nullopt;
      }
      const int hi = uri_hex_nibble(raw[i + 1]);
      const int lo = uri_hex_nibble(raw[i + 2]);
      if (hi < 0 || lo < 0) {
        return std::nullopt;
      }
      const unsigned char decoded = static_cast<unsigned char>((hi << 4) | lo);
      if (decoded == 0) {
        return std::nullopt;
      }
      out.push_back(static_cast<char>(decoded));
      i += 2;
    }
    else {
      out.push_back(c);
    }
  }
  if (!uri_valid_utf8(out)) {
    return std::nullopt;
  }
  return out;
}

static bool ascii_iequals(const std::string_view a, const std::string_view b)
{
  if (a.size() != b.size()) {
    return false;
  }
  for (size_t i = 0; i < a.size(); i++) {
    if (std::tolower(static_cast<unsigned char>(a[i])) != std::tolower(static_cast<unsigned char>(b[i]))) {
      return false;
    }
  }
  return true;
}

/** RFC 3986 parser for SQLite `file:` URIs: strips `#fragment` and `?query`, rejects non-localhost authority,
 * percent-decodes with NUL/UTF-8 validation, and rejects decoded `vfs=` query parameters case-insensitively. */
static int parse_sqlite_file_uri(const std::string &uri, std::string &r_path)
{
  std::string_view rest = std::string_view(uri).substr(5);
  if (const size_t hash = rest.find('#'); hash != std::string_view::npos) {
    rest = rest.substr(0, hash);
  }
  std::string_view path_part = rest;
  std::string_view query_part;
  if (const size_t q = rest.find('?'); q != std::string_view::npos) {
    path_part = rest.substr(0, q);
    query_part = rest.substr(q + 1);
  }
  size_t pos = 0;
  while (pos < query_part.size()) {
    const size_t amp = query_part.find('&', pos);
    const std::string_view pair = (amp == std::string_view::npos) ? query_part.substr(pos) :
                                                                    query_part.substr(pos, amp - pos);
    pos = (amp == std::string_view::npos) ? query_part.size() : amp + 1;
    if (pair.empty()) {
      continue;
    }
    const size_t eq = pair.find('=');
    const std::string_view raw_key = (eq == std::string_view::npos) ? pair : pair.substr(0, eq);
    const std::optional<std::string> key = uri_percent_decode(raw_key);
    if (!key) {
      return refuse(PRIVATE, "sqlite3 uri");
    }
    if (ascii_iequals(*key, "vfs")) {
      return refuse(NATIVE, "sqlite3 vfs"); /* Another file system's code, outside every check. */
    }
    if (eq != std::string_view::npos && !uri_percent_decode(pair.substr(eq + 1))) {
      return refuse(PRIVATE, "sqlite3 uri");
    }
  }
  if (path_part.rfind("//", 0) == 0) {
    const std::string_view after = path_part.substr(2);
    const size_t slash = after.find('/');
    const std::string_view raw_auth = (slash == std::string_view::npos) ? after : after.substr(0, slash);
    const std::optional<std::string> auth = uri_percent_decode(raw_auth);
    if (!auth) {
      return refuse(PRIVATE, "sqlite3 uri");
    }
    if (!auth->empty() && !ascii_iequals(*auth, "localhost")) {
      return refuse(NETWORK, "sqlite3 remote uri");
    }
    path_part = (slash == std::string_view::npos) ? std::string_view() : after.substr(slash);
  }
  const std::optional<std::string> decoded = uri_percent_decode(path_part);
  if (!decoded || decoded->empty()) {
    return refuse(PRIVATE, "sqlite3 uri");
  }
  r_path = *decoded;
#ifdef _WIN32
  if (r_path.size() >= 3 && r_path[0] == '/' &&
      std::isalpha(static_cast<unsigned char>(r_path[1])) && r_path[2] == ':')
  {
    r_path.erase(0, 1);
  }
#endif
  return 0;
}

static int judge_path(const Event &event, const char *name, PyObject *args, const PathArg &arg)
{
  const Py_ssize_t count = PyTuple_GET_SIZE(args);
  if (arg.index < 0 || arg.index >= count) {
    return 0;
  }
  int dir_fd = -1;
  if (arg.dir_fd >= 0 && arg.dir_fd < count) {
    PyObject *value = PyTuple_GET_ITEM(args, arg.dir_fd);
    if (PyLong_Check(value)) {
      dir_fd = int(PyLong_AsLong(value));
      PyErr_Clear();
    }
  }
  int fd = -1;
  std::optional<std::string> path = path_text(PyTuple_GET_ITEM(args, arg.index), &fd);
  if (path && !path->empty() && (*path)[0] == '\x01') {
    return refuse(PRIVATE, "unresolvable path"); /* Fail closed. */
  }
  char role = arg.role;
  if (role == 'o') {
    PyObject *mode = count > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
    PyObject *flags = count > 2 ? PyTuple_GET_ITEM(args, 2) : nullptr;
    bool write = false;
    if (mode != nullptr && PyUnicode_Check(mode)) {
      const char *text = PyUnicode_AsUTF8(mode);
      write = text && strpbrk(text, "wax+") != nullptr;
    }
    else if (flags != nullptr && PyLong_Check(flags)) {
      write = (PyLong_AsLong(flags) & WRITE_FLAGS) != 0;
    }
    PyErr_Clear();
    role = write ? 'w' : 'r';
  }
  if (role == 'd' && path) {
    if (*path == "" || *path == ":memory:") {
      return 0;
    }
    if (path->rfind("file:", 0) == 0) {
      std::string parsed;
      if (parse_sqlite_file_uri(*path, parsed) != 0) {
        return -1;
      }
      if (parsed == ":memory:") {
        return 0;
      }
      path = std::move(parsed);
    }
    role = 'w';
  }
  if (role == 'g' && path) {
    const size_t cut = path->find_first_of("*?[");
    std::string folder = path->substr(0, cut);
    const size_t sep = folder.find_last_of("/\\");
    path = sep == std::string::npos ? std::string(".") : folder.substr(0, sep + 1);
    role = 'r';
  }
  if (!path) {
    if (fd < 0) {
      return 0;
    }
    const std::optional<std::string> open_path = descriptor_path(fd);
    if (!open_path) {
      /* A pipe, a socket, a terminal: only one confined code made (bpy_angelo_guard_confine_made), never one of
       * Angelo's by number. Numbers are tracked with Strict script protection only (Head 20 read R-4): off, it
       * passes, as in 2.0.1. */
      if (!ownership_tracked() || !descriptor_is_open(fd) || made_descriptor(fd)) {
        return 0;
      }
      return refuse(PRIVATE, "a descriptor the script didn't make (one of Angelo's pipes or streams)");
    }
    path = open_path;
  }
  const bool write = role == 'w' || role == 's' || role == 'm' || role == 'v' || role == 'l';
  const Change change = role == 'v' ? Change::Moved :
                        role == 'l' ? Change::Linked :
                        (role == 'm' || role == 's') ? Change::Metadata :
                                                      Change::Content;
  const Refusal refusal = folders().judge(*path, write, dir_fd, role == 't', change);
  if (refusal == Refusal::Private) {
    return refuse(PRIVATE, path->c_str());
  }
  if (refusal == Refusal::Startup) {
    return refuse(STARTUP, path->c_str());
  }
  if (refusal == Refusal::ToolOutput) {
    return refuse(TOOL_OUTPUT, path->c_str());
  }
  if (refusal == Refusal::Network) {
    return refuse(NETWORK, path->c_str());
  }
  (void)event;
  (void)name;
  return 0;
}

/** Links a confined script makes: what Angelo's own code later writes through one lands where the link points (a
 * junction, symbolic link or WSL link in a folder Angelo writes, aimed at the person's Documents), and C's record
 * can't follow every route to it. So no confined code makes one: a symbolic link or a junction anywhere
 * (`os.symlink`, `_winapi.CreateJunction`, and what calls them: `shutil.copytree(symlinks=True)`, a tar member),
 * and no hard link to, or move of, something that is itself a link (`os.link`, `os.rename` / `os.replace`,
 * `shutil.move`): a moved or linked link is the same link elsewhere. A link the person made is read as before. */
/** `fcntl.ioctl`: while confined only a request that reads (how much waits, a terminal's size); any other can change a
 * device or inject into a terminal (TIOCSTI types into the controlling terminal's shell; head-16 read SHOULD-5). */
static int ioctl_refused(const char *name, PyObject *args)
{
  if (strcmp(name, "fcntl.ioctl") != 0) {
    return 0;
  }
#ifndef _WIN32
  PyObject *request = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
  const unsigned long value = request && PyLong_Check(request) ? PyLong_AsUnsignedLongMask(request) : ~0ul;
  PyErr_Clear();
  if (value == (unsigned long)FIONREAD || value == (unsigned long)TIOCGWINSZ) {
    return 0;
  }
#endif
  return refuse(PROCESS, "fcntl.ioctl (only FIONREAD and TIOCGWINSZ, which read)");
}

static int link_refused(const char *name, PyObject *args)
{
  if (strcmp(name, "os.symlink") == 0 || strcmp(name, "_winapi.CreateJunction") == 0) {
    return refuse(GUARD, "a symbolic link or junction: Angelo's own writes would follow it");
  }
  if (strcmp(name, "_winapi.CopyFile2") == 0) {
    /* Only flags that copy a file's content as a file (head-12 re-read M1: a denylist missed
     * COPY_FILE_OPEN_AND_COPY_REPARSE_POINT with COPY_FILE_DIRECTORY, which copies a junction as a junction). Any
     * other bit (COPY_SYMLINK, a reparse point, a directory, a flag yet unknown), or flags that can't be read: refused
     * as a link made. */
    constexpr unsigned long fail_if_exists = 0x00000001, restartable = 0x00000002,
                            allow_decrypted_destination = 0x00000008, no_buffering = 0x00001000,
                            no_offload = 0x00040000, request_compressed_traffic = 0x10000000;
    constexpr unsigned long allowed = fail_if_exists | restartable | allow_decrypted_destination | no_buffering |
                                      no_offload | request_compressed_traffic;
    PyObject *flags = PyTuple_GET_SIZE(args) > 2 ? PyTuple_GET_ITEM(args, 2) : nullptr;
    const unsigned long value = (flags && PyLong_Check(flags)) ? PyLong_AsUnsignedLongMask(flags) : ~0ul;
    PyErr_Clear();
    if (value & ~allowed) {
      return refuse(GUARD, "a copy that makes a link, a folder or a reparse point: Angelo's own writes would follow it");
    }
    return 0;
  }
  /* `shutil.move` raises its own event before its rename, and catches a refused rename (an OSError) to fall back to
   * a copy of the tree: asked here first, so the refusal is the move's and no partial copy is left (linux-c on
   * 40fdab063e6). */
  const bool moving = strcmp(name, "os.rename") == 0 || strcmp(name, "shutil.move") == 0;
  if ((strcmp(name, "os.link") != 0 && !moving) || PyTuple_GET_SIZE(args) < 1) {
    return 0;
  }
  int fd = -1;
  const std::optional<std::string> source = path_text(PyTuple_GET_ITEM(args, 0), &fd);
  int dir_fd = -1;
  if (PyTuple_GET_SIZE(args) > 2 && PyLong_Check(PyTuple_GET_ITEM(args, 2))) {
    dir_fd = int(PyLong_AsLong(PyTuple_GET_ITEM(args, 2)));
    PyErr_Clear();
  }
  if (source && !source->empty() && last_component_links(*source, dir_fd)) {
    return refuse(GUARD, "a link to, or move of, a symbolic link or junction: Angelo's own writes would follow it");
  }
  return 0;
}

/** What a move carries (`os.rename`, which `os.replace` raises too, and `shutil.move`'s own event, before its rename
 * and its copy fallback), judged before its paths, so a refused move records nothing at its destination. A folder
 * holding a link at any depth moves that link to a new path (break-it-confine-reparse-b7d499c head-7 M6): an open
 * judged before the move, a read Blender or a library makes later, could then go through it. A folder holding a
 * protected one would carry it to a path no root names (`Folders::move_refusal`). */
static int move_refused(const char *name, PyObject *args)
{
  const bool moving = strcmp(name, "os.rename") == 0 || strcmp(name, "shutil.move") == 0;
  if (!moving || PyTuple_GET_SIZE(args) < 1) {
    return 0;
  }
  /* `shutil.move`'s event carries its arguments as given: the wrapper made them text (wrap_move.cc), so anything else
   * came past it, and a source this check can't read would reach the copy fallback unjudged. */
  if (name[0] == 's' && !move_argument_readable(PyTuple_GET_ITEM(args, 0))) {
    return refuse(UNREADABLE_PATH, "shutil.move");
  }
  int fd = -1;
  const std::optional<std::string> source = path_text(PyTuple_GET_ITEM(args, 0), &fd);
  int dir_fd = -1;
  if (name[0] == 'o' && PyTuple_GET_SIZE(args) > 2 && PyLong_Check(PyTuple_GET_ITEM(args, 2))) {
    dir_fd = int(PyLong_AsLong(PyTuple_GET_ITEM(args, 2)));
    PyErr_Clear();
  }
  if (!source || source->empty()) {
    return 0;
  }
  /* The network before any look at the path; then a source that is itself a link (refused here, before the paths
   * are judged, so nothing is noted at the destination; named as the move names it, past a trailing separator);
   * then what the move carries. */
  const std::string entry = move_source_spelling(*source);
  switch (network_lookup(move_lookup_spelling(entry, dir_fd), dir_fd, false)) {
    case Refusal::Network:
      return refuse(NETWORK, nullptr);
    case Refusal::None:
      break;
    default:
      judged_unreadable = true;
      return refuse(PRIVATE, source->c_str());
  }
  if (last_component_links(entry, dir_fd)) {
    return refuse(GUARD, "a link to, or move of, a symbolic link or junction: Angelo's own writes would follow it");
  }
  if (const char *reason = folders().move_refusal(entry, dir_fd)) {
    return refuse(reason, source->c_str());
  }
  return 0;
}

/** Whether the Python frame that raised the event runs agent code. */
static bool innermost_is_agent()
{
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  if (frame == nullptr) {
    return false;
  }
  PyCodeObject *code = PyFrame_GetCode(frame);
  const bool agent = agent_code(code);
  Py_DECREF(code);
  return agent;
}

/** Whether `event`'s first character starts any name `events()` holds or any `FAMILY_PREFIXES` entry: built once, from
 * those same lists, so an event it says no to would find nothing in either (the coordinator's (Q): `builtins.id`,
 * thousands a run, no longer hashes its name and walks the prefixes only to return 0). */
static bool handled_first_char(const char *event)
{
  static const std::array<bool, 256> handled = [] {
    std::array<bool, 256> first{};
    for (const auto &item : events()) {
      if (!item.first.empty()) {
        first[(unsigned char)item.first[0]] = true;
      }
    }
    for (const auto &item : FAMILY_PREFIXES) {
      first[(unsigned char)item.first[0]] = true;
    }
    return first;
  }();
  return handled[(unsigned char)event[0]];
}

/** An `import` event's module name and file (its first two arguments; the file may be None): empty when not text. */
static std::string import_arg(PyObject *args, const Py_ssize_t index)
{
  PyObject *value = args != nullptr && PyTuple_Check(args) && PyTuple_GET_SIZE(args) > index ?
                        PyTuple_GET_ITEM(args, index) :
                        nullptr;
  const char *text = value != nullptr && PyUnicode_Check(value) ? PyUnicode_AsUTF8(value) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    return std::string();
  }
  return text;
}

/** Modules that open files (or run code) natively, out of every check: refused on import while confined, by full
 * name, last component or file (`module_is_one_of`: an alias such as `x._dbm` is the same extension). The in-app
 * inventory (test_blender_confinement_native_openers) classifies every bundled extension module against this. */
static bool native_file_module(PyObject *args)
{
  const std::string name = import_arg(args, 0);
  const std::string file = import_arg(args, 1);
  return !name.empty() && module_is_one_of(name, file, extension_origin(file), NATIVE_FILE_MODULES);
}

/** Whether `os.add_dll_directory`'s folder (its first argument, a path) is a trusted one. */
static bool trusted_folder(PyObject *args)
{
  if (PyTuple_GET_SIZE(args) < 1) {
    return false;
  }
  PyObject *path = PyOS_FSPath(PyTuple_GET_ITEM(args, 0));
  if (path == nullptr) {
    PyErr_Clear();
    return false;
  }
  const char *text = PyUnicode_Check(path) ? PyUnicode_AsUTF8(path) : nullptr;
  const bool trusted = text != nullptr && folders().trusted(text);
  if (text == nullptr) {
    PyErr_Clear();
  }
  Py_DECREF(path);
  return trusted;
}

/* Windows' pipe pair a process makes for itself (`multiprocessing.connection.Pipe`, every pool's change notifier),
 * judged by its arguments, whoever calls: `_winapi.CreateNamedPipe` is wrapped (local_pipe_created, in
 * bpy_angelo_guard_confine_wrap_native.cc) and lets through only a fresh, single-instance pipe in this machine's
 * local namespace (`\\.\pipe\`); its name is remembered on this thread, and one `_winapi.CreateFile` of exactly
 * that name (the process connecting to itself) passes; every other pipe, remote (`\\server\pipe\`, `\\?\UNC\`)
 * or created elsewhere, is judged as before: refused. */
static thread_local std::vector<std::string> pipes_to_connect;
static thread_local bool creating_local_pipe = false;

void local_pipe_creating(bool creating)
{
  creating_local_pipe = creating;
}

void local_pipe_created(const std::string &name)
{
  pipes_to_connect.push_back(name);
}

std::string pipe_key(const char *name)
{
  std::string key(name);
  for (char &c : key) {
    c = char(tolower((unsigned char)c));
    if (c == '/') {
      c = '\\';
    }
  }
  return key;
}

static bool local_pipe_event(const char *name, PyObject *args)
{
  if (strcmp(name, "_winapi.CreateNamedPipe") == 0) {
    return creating_local_pipe; /* The wrapper judged its arguments. */
  }
  if (strcmp(name, "_winapi.CreateFile") != 0 || pipes_to_connect.empty() || PyTuple_GET_SIZE(args) < 1) {
    return false;
  }
  PyObject *file = PyTuple_GET_ITEM(args, 0);
  const char *text = PyUnicode_Check(file) ? PyUnicode_AsUTF8(file) : nullptr;
  if (text == nullptr) {
    PyErr_Clear();
    return false;
  }
  const std::string key = pipe_key(text);
  for (auto it = pipes_to_connect.begin(); it != pipes_to_connect.end(); ++it) {
    if (*it == key) {
      pipes_to_connect.erase(it); /* Once: the process connecting to the pipe it just made. */
      return true;
    }
  }
  return false;
}

static int judge(const char *name, const Event &event, PyObject *args)
{
  if (local_pipe_event(name, args)) {
    return 0;
  }
  switch (event.kind) {
    case Kind::File:
      if (move_refused(name, args) != 0) {
        return -1;
      }
      for (const PathArg &arg : event.paths) {
        if (arg.role != 0 && judge_path(event, name, args, arg) != 0) {
          return -1;
        }
        if (arg.role != 0 && strchr("mvl", arg.role) != nullptr) {
          lookup_cache_forget(); /* Made, moved or linked: a link may stand where a folder was (wrap_lookup.cc). */
        }
      }
      if (ioctl_refused(name, args) != 0) {
        return -1;
      }
      if (link_refused(name, args) != 0) {
        return -1; /* After the path rules: a link into a private folder is refused as that. */
      }
      return strcmp(name, "os.chdir") == 0 ?
                 process_change_refused("os.chdir (use absolute paths instead)", true) :
                 0;
    case Kind::Environment:
      /* An installed library setting a variable as it loads is a developer tool's setup (USD's schema generator
       * disables prim definitions process-wide): it is refused too, and says so. */
      return process_change_refused(
          in_installed_import() ?
              "the environment, set by a library as it loads (a developer tool, such as USD's schema generator: run "
              "it outside Angelo)" :
              "the environment (Angelo's, inherited by every program it starts: pass a setting to the code that "
              "needs it instead)",
          true);
    case Kind::Process:
      return refuse(PROGRAMS, name);
    case Kind::Signal:
      return signal_refused(name, args, true);
    case Kind::Native:
      /* A DLL folder an installed package adds as it imports (pxr's `Tf.WindowsImportWrapper` adds the app's own
       * shared library folder): only a trusted folder, which no script can write, so nothing is planted there. */
      if (strcmp(name, "os.add_dll_directory") == 0 && trusted_folder(args)) {
        return 0;
      }
      return refuse(NATIVE, name);
    case Kind::Network:
      return socketpair_event_allowed(name, args) ? 0 : refuse(NETWORK, name);
    case Kind::Guard:
      return refuse(GUARD, name);
    case Kind::Startup:
      return refuse(STARTUP, name);
    case Kind::ProcessState:
      return refuse(PROCESS, name);
    case Kind::Thread: {
      PyObject *function = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
      /* The wrapped starts (install_wrappers) give a confined thread's function the trampoline: any other start
       * from a confined thread is refused. */
      if (function == nullptr || Py_TYPE(function) != &deferred_type) {
        return refuse(GUARD, name);
      }
      return 0;
    }
    case Kind::Import: {
      if (native_file_module(args)) {
        return refuse(NATIVE, "a module that opens files natively");
      }
      PyObject *file = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
      if (file == nullptr || !PyUnicode_Check(file)) {
        return 0;
      }
      const char *text = PyUnicode_AsUTF8(file);
      if (text == nullptr) {
        PyErr_Clear();
        return 0;
      }
      std::string lower = text;
      for (char &c : lower) {
        c = char(tolower((unsigned char)c));
      }
      for (const char *suffix : {".so", ".pyd", ".dylib", ".dll"}) {
        const size_t size = strlen(suffix);
        if (lower.size() >= size && lower.compare(lower.size() - size, size, suffix) == 0 &&
            !folders().trusted(text))
        {
          return refuse(NATIVE, text);
        }
      }
      return 0;
    }
    case Kind::SetAttr: {
      PyObject *attribute = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
      if (attribute == nullptr || !PyUnicode_Check(attribute)) {
        return 0;
      }
      /* A function's code and defaults: the agent may change its own functions' (`namedtuple`'s defaults on the
       * `__new__` it made); an installed function's only installed code may change (`types.coroutine`), never the
       * agent's own frame. Classes are journaled by their setattr (bpy_angelo_guard_confine_types.cc). */
      PyObject *subject = PyTuple_GET_ITEM(args, 0);
      PyObject *value = PyTuple_GET_SIZE(args) > 2 ? PyTuple_GET_ITEM(args, 2) : nullptr;
      if (PyUnicode_CompareWithASCIIString(attribute, "__code__") == 0 && value != nullptr && PyCode_Check(value) &&
          !agent_code((PyCodeObject *)value) && PyFunction_Check(subject) &&
          agent_code((PyCodeObject *)PyFunction_GetCode(subject)))
      {
        return refuse(GUARD, "__code__"); /* The agent's own function made to run installed code: laundering. */
      }
      for (const char *guarded : {"__code__", "__defaults__", "__kwdefaults__", "__globals__", "__closure__"}) {
        if (PyUnicode_CompareWithASCIIString(attribute, guarded) == 0) {
          const bool own = PyFunction_Check(subject) &&
                           agent_code((PyCodeObject *)PyFunction_GetCode(subject));
          return own || !innermost_is_agent() ? 0 : refuse(GUARD, guarded);
        }
      }
      return 0;
    }
  }
  return 0;
}

static bool generic_name(PyObject *name)
{
  for (const char *text : {"<string>", "<unknown>", "<stdin>", "<expression>", "<frozen>", "<fstring>"}) {
    if (PyUnicode_CompareWithASCIIString(name, text) == 0) {
      return true;
    }
  }
  return false;
}

bool trusted_name(PyObject *name)
{
  const char *text = PyUnicode_AsUTF8(name);
  if (text == nullptr) {
    PyErr_Clear();
    return false;
  }
  return folders().trusted(text);
}

static int on_exec(PyObject *args)
{
  PyObject *code = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  if (code == nullptr || !PyCode_Check(code) || busy) {
    return 0;
  }
  PyCodeObject *object = (PyCodeObject *)code;
  if (region_seeded && confined_now() && !agent_code(object) && installed_body(object)) {
    /* An installed module's top level, in a region after the script put its own code into installed modules: a
     * top level could call what it chose. Every import reaches here (an import statement, `importlib`, a loader
     * called directly); the import system removes the module again. */
    return refuse_seeded_import();
  }
  busy = true;
  if (depth == 0 && PyUnicode_Check(object->co_filename) &&
      PyUnicode_CompareWithASCIIString(object->co_filename, MARK) == 0 && !frames_confined())
  {
    /* An agent script run by plain `exec`, not `run_confined` (the executor was rebound): confined until the next
     * `run_confined` ends, failing closed. */
    armed.store(true);
    pending = true;
  }
  else if (armed.load(std::memory_order_relaxed) && !agent_code(object) && confined_now() &&
           !trusted_name(object->co_filename) && installed_import_globals() == nullptr)
  {
    /* (Code an installed import makes as it loads afresh, unseeded, is its own definition: `@dataclass`'s and
     * `namedtuple`'s generated methods, journal.cc.) */
    if (!taint(code)) {
      busy = false;
      return refuse(GUARD, "exec"); /* Its tree could not all be made agent code: refused, not run unconfined. */
    }
  }
  busy = false;
  return 0;
}

static int on_compile(PyObject *args)
{
  PyObject *name = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
  if (name == nullptr || !PyUnicode_Check(name) || busy || generic_name(name)) {
    return 0;
  }
  busy = true;
  if (confined_now() && !trusted_name(name) && installed_import_globals() == nullptr) {
    taint_name(name);
  }
  busy = false;
  return 0;
}

/* -------------------------------------------------------------------- */
/** \name Code a script wrote, loaded by Angelo itself
 *
 * Code Angelo loads from a file a confined thread wrote (or renamed, linked, or made the folder of), or from tool
 * output, is the agent's whoever imports it: a script can steer a later import of Angelo's to such a file through
 * data it leaves (`sys.path`, `sys.path_importer_cache`, `sys.meta_path` entries), so the load itself is judged.
 * Python reads every module's source or bytecode, and every zip archive it imports from, through `io.open_code`
 * (the hook below); native extensions arrive through the `import` event. Unconfined, such a load is refused: the
 * import fails rather than run the script's code as Angelo's. A confined thread loads its own files as before (its
 * code is confined).
 * \{ */

static PyObject *open_code_hook(PyObject *path, void * /*user_data*/)
{
  static PyObject *io_open = nullptr;
  if (io_open == nullptr) {
    PyObject *io = PyImport_ImportModule("_io");
    io_open = io ? PyObject_GetAttrString(io, "open") : nullptr;
    Py_XDECREF(io);
    if (io_open == nullptr) {
      return nullptr;
    }
  }
  if (armed.load(std::memory_order_relaxed) && PyUnicode_Check(path) && !confined_now()) {
    const char *text = PyUnicode_AsUTF8(path);
    if (text != nullptr && folders().agent_made(text)) {
      refuse(GUARD, text);
      return nullptr;
    }
    PyErr_Clear();
  }
  return PyObject_CallFunction(io_open, "Os", path, "rb");
}

void install_open_code_hook()
{
  if (PyFile_SetOpenCodeHook(open_code_hook, nullptr) != 0) {
    PyErr_Clear(); /* Another embedder's hook: doc/angelo/script_confinement.rst lists it. */
  }
}

/** An extension module (or a library `ctypes` loads) Angelo itself loads from a file a script wrote: refused. */
static int agent_native_load(const char *event, PyObject *args)
{
  const bool import = strcmp(event, "import") == 0;
  if (!import && strcmp(event, "ctypes.dlopen") != 0) {
    return 0;
  }
  PyObject *file = PyTuple_GET_SIZE(args) > (import ? 1 : 0) ? PyTuple_GET_ITEM(args, import ? 1 : 0) : nullptr;
  if (file == nullptr || !PyUnicode_Check(file)) {
    return 0;
  }
  const char *text = PyUnicode_AsUTF8(file);
  if (text == nullptr) {
    PyErr_Clear();
    return 0;
  }
  return folders().agent_made(text) ? refuse(NATIVE, text) : 0;
}

/** \} */

/** Whether an `import` event names a module of the sub-interpreter family (INTERPRETER_MODULES, native.hh) by full
 * name, last component or file: a third-party `_interpolate` is not one (the re-read of c1f066be23f, NIT-1), an alias
 * `x._interpreters` is (the re-read of f3b1e5f, MUST-1). Creation itself is checked too, in any context
 * (pipeline_install.cc `hooked`, wrap.cc `guarded_imp`): `_imp.create_dynamic` / `create_builtin` with an alias spec
 * raises no `import` event. */
static bool interpreters_module(PyObject *args)
{
  const std::string name = import_arg(args, 0);
  const std::string file = import_arg(args, 1);
  return !name.empty() && module_is_one_of(name, file, extension_origin(file), INTERPRETER_MODULES);
}

int hook(const char *event, PyObject *args, void * /*user_data*/)
{
  /* The code watcher and the taint set belong to the main interpreter; a sub-interpreter's code is in neither. Once
   * any other interpreter exists, every hot path asks, at 2.0.0's cost, rather than resting on the import refusal of
   * `_interpreters` alone (BREAKIT break-it-confine-count-14a2d702b19 SHOULD-3). A taint raised in another
   * interpreter would put that interpreter's code pointers in the process-wide set, where no watcher of theirs
   * removes them; an address the main interpreter reuses then reads as agent code (fails closed). Three ways in, each
   * enough alone:
   * - with Strict script protection on, any event raised in another interpreter: one call per event against the main
   *   interpreter, cached at the first event (the main interpreter's own start: the hook is installed before Python
   *   starts); off, that call is not made (Ruling 17: it was measurable on macOS), and an interpreter made by
   *   already-loaded native code that detaches its thread state first, or a family module made outside `_imp` by
   *   already-loaded native code (ctypes, C), is not seen (doc: "Known limits in 2.1.0");
   * - `cpython.PyInterpreterState_New` (Py_NewInterpreter, PyInterpreterState_New): before the new one runs;
   * - any import of the `_interpreters` family, in any context: `_interpreters.create()` raises no event of its own
   *   (it detaches the thread state first: the perf re-read of 6a573ad, MUST-1), and unconfined code that loaded it
   *   leaves it in `sys.modules`, where a script reaches it without importing.
   * By default the other two cover every known route: `_interpreters` needs an import, and Py_NewInterpreter /
   * PyInterpreterState_New raise the creation event from C or ctypes. */
  /* Per-event work, read as one word (`hook_event_work`, intern.hh): zero by default, so the usual event pays one
   * relaxed load. Nonzero while Strict is on (the interpreter compare) or while some thread has an installed-bytes
   * mark (cleared at its thread's next event, as before). */
  if (hook_event_work.load(std::memory_order_relaxed) != 0) {
    if (angelo_strict_script_protection()) {
      static std::atomic<PyInterpreterState *> main_interpreter{nullptr};
      PyInterpreterState *interpreter = PyInterpreterState_Get();
      PyInterpreterState *main = main_interpreter.load(std::memory_order_relaxed);
      if (main == nullptr) {
        main = PyInterpreterState_Main();
        main_interpreter.store(main, std::memory_order_relaxed);
      }
      if (interpreter != main) {
        confine_ask_always();
      }
    }
    /* A verification lasts at most until the thread's next event. */
    if (installed_bytes_verified) {
      installed_bytes_verified = false;
    }
  }
  if (event[0] == 'c' && strcmp(event, "cpython.PyInterpreterState_New") == 0) {
    confine_ask_always();
  }
  if (event[0] == 'i' && strcmp(event, "import") == 0 && interpreters_module(args)) {
    confine_ask_always();
  }
  if (event[0] == 'e' && strcmp(event, "exec") == 0) {
    return on_exec(args);
  }
  if (!armed.load(std::memory_order_relaxed) || busy) {
    return 0;
  }
  if (event[0] == 's' && (strcmp(event, "sys.unraisablehook") == 0 || strcmp(event, "sys.excepthook") == 0)) {
    /* The interpreter about to call a hook in `sys` (callbacks.cc): Angelo's own runs instead when the script set
     * it and the caller isn't confined. Not busy: Angelo's hook is judged like any of its code. */
    return callback_refused(event, args);
  }
  if (event[0] == 'c' && strcmp(event, "compile") == 0) {
    busy = true;
    const int refused = confined_now() ? provenance_compile(args) : 0;
    busy = false;
    return refused != 0 ? refused : on_compile(args);
  }
  if ((event[0] == 'c' && strcmp(event, "code.__new__") == 0) ||
      (event[0] == 'm' && strncmp(event, "marshal.load", 12) == 0))
  {
    busy = true;
    int result = 0;
    if (confined_now()) {
      result = event[0] == 'c' ? provenance_code_new(args) : provenance_marshal(event, args);
    }
    busy = false;
    return result;
  }
  if (!handled_first_char(event)) {
    return 0; /* No name in `events()` or `FAMILY_PREFIXES` starts with this character: nothing below would match. */
  }
  const auto &table = events();
  const auto found = table.find(std::string_view(event));
  std::optional<Event> entry;
  if (found != table.end()) {
    entry = found->second;
  }
  else if (const std::optional<Kind> kind = family(event)) {
    entry = Event{*kind};
  }
  if (!entry) {
    return 0;
  }
  busy = true;
  int result = 0;
  if (entry->kind == Kind::Thread) {
    trace_hooks_know();
    trace_hooks_put_back(); /* Every new thread runs Angelo's own tracer and profiler (trace_hooks.cc). */
    callbacks_thread_starting(args); /* Its uncaught exception goes through C (callbacks.cc). */
  }
  if (confined_now()) {
    result = judge(event, *entry, args);
  }
  else if (entry->kind == Kind::Guard) {
    result = trace_hook_refused(event); /* A new thread's `sys.settrace` from `threading` (trace_hooks.cc). */
  }
  else if (entry->kind == Kind::Import || entry->kind == Kind::Native) {
    result = agent_native_load(event, args);
  }
  else if (entry->kind == Kind::Signal) {
    result = signal_refused(event, args, false); /* Outside a script too: targets from Python state are checked. */
  }
  busy = false;
  return result;
}

}  // namespace blender::angelo_guard
