/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file File operations in the Python audit hook. */

#include <Python.h>

#include <cerrno>
#include <cstddef>
#include <cstring>
#include <optional>
#include <string>
#include <utility>
#include <fcntl.h>
#ifndef _WIN32
#  include <sys/ioctl.h>
#endif

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_hook_events.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_winpath.hh"

namespace blender::angelo_guard {

extern const char *const UNREADABLE_PATH;

static constexpr long WRITE_FLAGS = 0x1 | 0x2 | 0x40 | 0x200 | 0x400 | 0x8 | 0x100 | 0x800;

struct OpenFacts {
  PyObject *path;
  int dir_fd;
  WriteIntent intent;
};

static thread_local const OpenFacts *open_facts = nullptr;

PyObject *call_os_open_with_facts(PyObject *original, PyObject *args, PyObject *kwargs)
{
  if (!confined_now()) {
    return PyObject_Call(original, args, kwargs);
  }
  /* Resolve the Python arguments once. Between publishing these facts and CPython's audit there
   * are only plain path and integer arguments, with no user conversion callback. */
  static const char *keywords[] = {"path", "flags", "mode", "dir_fd", nullptr};
  PyObject *value, *dir = Py_None;
  int flags, mode = 0777, folder = -1;
  if (!PyArg_ParseTupleAndKeywords(args, kwargs, "Oi|i$O:open", keywords, &value, &flags, &mode, &dir)) {
    return nullptr;
  }
  PyObject *index = dir == Py_None ? Py_NewRef(Py_None) : PyNumber_Index(dir);
  if (index == nullptr) {
    return nullptr;
  }
  if (index != Py_None && (folder = PyLong_AsInt(index)) == -1 && PyErr_Occurred()) {
    Py_DECREF(index);
    return nullptr;
  }
  PyObject *path = PyOS_FSPath(value);
  if (path == nullptr) {
    Py_DECREF(index);
    return nullptr;
  }
  PyObject *plain_args = Py_BuildValue("(Oii)", path, flags, mode);
  PyObject *plain_kwargs = index == Py_None ? nullptr : Py_BuildValue("{s:O}", "dir_fd", index);
  PyObject *result = nullptr;
  if (plain_args != nullptr && (index == Py_None || plain_kwargs != nullptr)) {
    const OpenFacts facts{
        path, folder, (flags & O_CREAT) ? file_mode_intent(mode) : WriteIntent::UnchangedMode};
    const OpenFacts *previous = open_facts;
    open_facts = &facts;
    result = PyObject_Call(original, plain_args, plain_kwargs);
    open_facts = previous;
  }
  Py_XDECREF(plain_kwargs);
  Py_XDECREF(plain_args);
  Py_DECREF(path);
  Py_DECREF(index);
  return result;
}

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

static int shutil_destination(PyObject *args, std::string &path, bool *r_inside = nullptr)
{
  const Refusal lookup = network_lookup(path, -1, true);
  if (lookup != Refusal::None) {
    return refuse(lookup == Refusal::Network ? NETWORK : PRIVATE, path.c_str());
  }
  if (!path.empty() && lookup_is_dir(path)) {
    int source_fd = -1;
    if (const auto source = path_text(PyTuple_GET_ITEM(args, 0), &source_fd)) {
      path = move_into_directory(*source, path);
      if (r_inside) {
        *r_inside = true;
      }
    }
  }
  return 0;
}

static WriteIntent copied_mode(PyObject *args)
{
  /* The first path already passed the read gate. The nested chmod still checks the actual mode
   * copied by shutil, including when the source changed after this preflight. */
  int fd = -1;
  const auto source = path_text(PyTuple_GET_ITEM(args, 0), &fd);
  const auto resolved = source ? resolve(*source, -1, nullptr, strict_lookups()) : std::nullopt;
  if (resolved) {
    const PathInfo info = path_info(*resolved, false);
    if (info.kind == EntryKind::File || info.kind == EntryKind::Directory) {
      return info.executable ? WriteIntent::Executable : WriteIntent::NonExecutable;
    }
  }
  return WriteIntent::Unknown;
}

static int judge_path(const char *name, PyObject *args, const PathArg &arg, const WriteIntent moved)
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
  WriteIntent intent = arg.intent;
  if (role == 'o') {
    PyObject *mode = count > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
    PyObject *flags = count > 2 ? PyTuple_GET_ITEM(args, 2) : nullptr;
    bool write = false;
    if (mode != nullptr && PyUnicode_Check(mode)) {
      const char *text = PyUnicode_AsUTF8(mode);
      write = text && strpbrk(text, "wax+") != nullptr;
      intent = WriteIntent::NonExecutable; /* CPython's file object creates files without execute bits. */
    }
    else if (flags != nullptr && PyLong_Check(flags)) {
      write = (PyLong_AsLong(flags) & WRITE_FLAGS) != 0;
      if (open_facts && open_facts->path == PyTuple_GET_ITEM(args, arg.index)) {
        dir_fd = open_facts->dir_fd;
        intent = open_facts->intent;
      }
    }
    PyErr_Clear();
    role = write ? 'w' : 'r';
  }
  if (role == 'd' && path) {
    if (*path == "" || *path == ":memory:") {
      return 0;
    }
    if (path->size() >= 5 &&
        (path->front() == 'f' || path->front() == 'F') &&
        ((*path)[1] == 'i' || (*path)[1] == 'I') &&
        ((*path)[2] == 'l' || (*path)[2] == 'L') &&
        ((*path)[3] == 'e' || (*path)[3] == 'E') && (*path)[4] == ':')
    {
      std::string decoded;
      switch (parse_sqlite_file_uri(*path, decoded)) {
        case SqliteUriStatus::Ok:
          path = std::move(decoded);
          break;
        case SqliteUriStatus::Vfs:
          return refuse(NATIVE, "sqlite3 vfs"); /* Another file system's code, outside every check. */
        case SqliteUriStatus::RemoteAuthority:
          return refuse(NETWORK, "sqlite3 uri authority");
        case SqliteUriStatus::ProtectedRawLeaf:
          return refuse(OUTSIDE, path->c_str());
        case SqliteUriStatus::Invalid:
          return refuse(PRIVATE, "sqlite3 invalid uri");
      }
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
  if (role == 'v' && strcmp(name, "shutil.move") == 0 && !path->empty()) {
    /* shutil.move catches a refused os.rename and tries a copy. Check the name that it will actually use before
     * either operation, including the basename it appends when the destination is an existing directory. */
    if (shutil_destination(args, *path) != 0) {
      return -1;
    }
  }
  if (role == 'v') {
    intent = moved;
  }
  else if (role == 'm' && (strcmp(name, "os.rename") == 0 || strcmp(name, "shutil.move") == 0)) {
    /* Rename/move source removes an entry from its parent directory (matches file_gate.cc); never
     * pass WriteIntent::Directory, which would let a top-level root certify its own relocation. */
    intent = WriteIntent::Remove;
  }
  else if (arg.index == 1 && (strcmp(name, "shutil.copystat") == 0 || strcmp(name, "shutil.copymode") == 0)) {
    intent = copied_mode(args);
  }
  else if (strcmp(name, "os.chmod") == 0 && count > 1 && PyLong_Check(PyTuple_GET_ITEM(args, 1))) {
    const unsigned long mode = PyLong_AsUnsignedLongMask(PyTuple_GET_ITEM(args, 1));
    intent = file_mode_intent(mode);
  }
  const bool write = role == 'w' || role == 's' || role == 'm' || role == 'v' || role == 'l';
  const Change change = role == 'v' ? Change::Moved :
                        role == 'l' ? Change::Linked :
                        (role == 'm' || role == 's') ? Change::Metadata :
                                                      Change::Content;
  const Refusal verdict = folders().judge(*path, write, dir_fd, role == 't', change, PathUse::Script, intent);
  const char *reason = path_refusal_reason(verdict);
  return reason ? refuse(reason, path->c_str()) : 0;
}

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

/** Links a confined script makes: what Angelo's own code later writes through one lands where the link points (a
 * junction, symbolic link or WSL link in a folder Angelo writes, aimed at the person's Documents), and C's record
 * can't follow every route to it. So no confined code makes one: a symbolic link or a junction anywhere
 * (`os.symlink`, `_winapi.CreateJunction`, and what calls them: `shutil.copytree(symlinks=True)`, a tar member),
 * and no hard link to, or move of, something that is itself a link (`os.link`, `os.rename` / `os.replace`,
 * `shutil.move`): a moved or linked link is the same link elsewhere. A link the person made is read as before. */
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
static int move_refused(const char *name,
                        PyObject *args,
                        WriteIntent &intent,
                        std::optional<std::string> *rename_to = nullptr)
{
  const bool moving = strcmp(name, "os.rename") == 0 || strcmp(name, "shutil.move") == 0;
  if (!moving || PyTuple_GET_SIZE(args) < 1) {
    return 0;
  }
  /* `shutil.move`'s wrapper made both arguments text. Anything else could reach its fallback unjudged. */
  if (name[0] == 's' &&
      (PyTuple_GET_SIZE(args) < 2 || !move_argument_readable(PyTuple_GET_ITEM(args, 0)) ||
       !move_argument_readable(PyTuple_GET_ITEM(args, 1))))
  {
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
  int destination_fd = -1;
  if (name[0] == 'o' && PyTuple_GET_SIZE(args) > 3 && PyLong_Check(PyTuple_GET_ITEM(args, 3))) {
    destination_fd = int(PyLong_AsLong(PyTuple_GET_ITEM(args, 3)));
    PyErr_Clear();
  }
  auto destination = PyTuple_GET_SIZE(args) > 1 ? path_text(PyTuple_GET_ITEM(args, 1), &fd) : std::nullopt;
  bool inside = false;
  const bool shutil = name[0] == 's';
  if (destination && shutil && !destination->empty() && shutil_destination(args, *destination, &inside) != 0) {
    return -1;
  }
  bool rename_only = false;
  if (const char *reason = folders().move_refusal(
          entry, dir_fd, destination.value_or(std::string()), destination_fd, &intent, &rename_only))
  {
    return refuse(reason, source->c_str());
  }
  if (shutil && rename_only) {
    if (!rename_to) {
      return refuse(GUARD, "a move carrying startup entries requires a rename");
    }
    /* The directory form of shutil.move requires an absent child. Check the same effective
     * path passed to the guarded os.rename, which performs the final source and destination verdicts. */
    if (inside && entry_identity(*destination, false)) {
      errno = EEXIST;
      PyErr_SetFromErrnoWithFilename(PyExc_OSError, destination->c_str());
      return -1;
    }
    *rename_to = std::move(destination);
  }
  return 0;
}

int shutil_move_preflight(PyObject *paths, std::optional<std::string> &rename_to)
{
  WriteIntent intent = WriteIntent::Unknown;
  return move_refused("shutil.move", paths, intent, &rename_to);
}

int judge_file_event(const Event &event, const char *name, PyObject *args)
{
  WriteIntent moved = WriteIntent::Unknown;
  if (move_refused(name, args, moved) != 0) {
    return -1;
  }
  for (const PathArg &arg : event.paths) {
    if (arg.role != 0 && judge_path(name, args, arg, moved) != 0) {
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
}

}  // namespace blender::angelo_guard
