/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_file_rollback.hh"

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <set>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#ifndef _WIN32
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#else
#  include <process.h>
#endif
#ifdef __APPLE__
#  include <sys/clonefile.h>
#endif

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_sha256.hh"

namespace blender::angelo_guard {

namespace {

constexpr int64_t DEFAULT_MAX_BACKUP_BYTES = 256LL * 1024LL * 1024LL; /* 256 MiB */

struct InodeKey {
  uint64_t dev = 0;
  uint64_t ino = 0;
  bool operator<(const InodeKey &o) const
  {
    return (dev != o.dev) ? (dev < o.dev) : (ino < o.ino);
  }
};

struct TrackedFile {
  std::string path;
  bool existed = false;
  bool is_symlink = false;
  std::string symlink_target;
  std::string backup_path;
  uint64_t orig_dev = 0;
  uint64_t orig_ino = 0;
  uint32_t orig_mode = 0644;
  int64_t orig_size = 0;
  bool hardlink_backup = false; /* True when backed up via a hardlink write after creation. */
  bool post_frozen = false;
  bool post_existed = false;
  bool post_is_symlink = false;
  std::string post_symlink_target;
  int64_t post_size = 0;
  std::array<uint8_t, 32> post_sha256{};
};

struct TxnState {
  std::mutex mutex;
  bool active = false;
  std::string backup_dir;
  bool backup_dir_created = false;
  int64_t max_bytes = DEFAULT_MAX_BACKUP_BYTES;
  int64_t bytes_backed_up = 0;
  uint64_t next_seq = 0;
  std::unordered_map<std::string, TrackedFile> entries;
  std::set<InodeKey> backed_up_inodes;
  std::vector<std::string> order;
};

std::atomic<bool> g_txn_active{false};
std::atomic<uint64_t> g_tmp_nonce{1};

TxnState &txn_state()
{
  static TxnState state;
  return state;
}

std::filesystem::path fs_path_utf8(const std::string &utf8)
{
#if defined(_WIN32) && defined(__cpp_char8_t)
  return std::filesystem::path(
      std::u8string_view(reinterpret_cast<const char8_t *>(utf8.data()), utf8.size()));
#else
  return std::filesystem::path(utf8);
#endif
}

/** Fixed-64 KiB streaming SHA-256 of a regular file (never follows symlinks, never opens dirs). */
bool compute_regular_file_sha256(const std::string &path,
                                 std::array<uint8_t, 32> &r_digest,
                                 int64_t &r_size,
                                 const int64_t expected_size = -1)
{
#ifndef _WIN32
  struct stat sb {};
  if (lstat(path.c_str(), &sb) != 0 || !S_ISREG(sb.st_mode)) {
    return false;
  }
  r_size = static_cast<int64_t>(sb.st_size);
  if (expected_size >= 0 && r_size != expected_size) {
    /* Fast-fail size mismatch without hashing a single byte! */
    return false;
  }
  int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW);
  if (fd < 0) {
    return false;
  }
  Sha256Stream ctx;
  ctx.init();
  uint8_t buf[65536];
  while (true) {
    const ssize_t n = read(fd, buf, sizeof(buf));
    if (n > 0) {
      ctx.update(buf, size_t(n));
    }
    else if (n == 0) {
      break;
    }
    else if (errno != EINTR) {
      close(fd);
      return false;
    }
  }
  close(fd);
  ctx.finalize(r_digest.data());
  return true;
#else
  std::error_code ec;
  const std::filesystem::path p = fs_path_utf8(path);
  const auto st = std::filesystem::symlink_status(p, ec);
  if (ec || !std::filesystem::is_regular_file(st)) {
    return false;
  }
  r_size = static_cast<int64_t>(std::filesystem::file_size(p, ec));
  if (ec || (expected_size >= 0 && r_size != expected_size)) {
    return false;
  }
  std::ifstream in(p, std::ios::binary);
  if (!in.is_open()) {
    return false;
  }
  Sha256Stream ctx;
  ctx.init();
  char buf[65536];
  while (in) {
    in.read(buf, sizeof(buf));
    const std::streamsize got = in.gcount();
    if (got > 0) {
      ctx.update(buf, size_t(got));
    }
  }
  ctx.finalize(r_digest.data());
  return true;
#endif
}

bool read_symlink_target(const std::string &path, std::string &r_target)
{
#ifndef _WIN32
  char link_buf[4096];
  const ssize_t n = readlink(path.c_str(), link_buf, sizeof(link_buf) - 1);
  if (n < 0) {
    return false;
  }
  r_target.assign(link_buf, size_t(n));
  return true;
#else
  std::error_code ec;
  const auto target = std::filesystem::read_symlink(fs_path_utf8(path), ec);
  if (ec) {
    return false;
  }
  r_target = target.string();
  return true;
#endif
}

bool copy_file_bytes(const std::string &src, const std::string &dst)
{
#ifdef __APPLE__
  if (clonefile(src.c_str(), dst.c_str(), 0) == 0) {
    return true;
  }
#endif
  std::ifstream in(fs_path_utf8(src), std::ios::binary);
  if (!in.is_open()) {
    return false;
  }
  std::ofstream out(fs_path_utf8(dst), std::ios::binary | std::ios::trunc);
  if (!out.is_open()) {
    return false;
  }
  char buf[65536];
  while (in) {
    in.read(buf, sizeof(buf));
    const std::streamsize got = in.gcount();
    if (got > 0) {
      out.write(buf, got);
      if (!out) {
        return false;
      }
    }
  }
  out.flush();
  return out.good();
}

bool overwrite_in_place(const std::string &backup_path, const std::string &dst_path)
{
  std::ifstream in(fs_path_utf8(backup_path), std::ios::binary);
  std::ofstream out(fs_path_utf8(dst_path), std::ios::binary | std::ios::trunc);
  if (!in.is_open() || !out.is_open()) {
    return false;
  }
  char buf[65536];
  while (in) {
    in.read(buf, sizeof(buf));
    const std::streamsize got = in.gcount();
    if (got > 0) {
      out.write(buf, got);
      if (!out) {
        return false;
      }
    }
  }
  out.flush();
  return out.good();
}

bool restore_regular_file(const TrackedFile &entry)
{
  /* If the original file still exists with multiple hard links (same dev/ino), overwrite in place
   * so hardlinks preserve their shared inode; otherwise write to a unique sibling temp file and
   * atomically rename. */
#ifndef _WIN32
  struct stat cur_st {};
  if (lstat(entry.path.c_str(), &cur_st) == 0 && S_ISREG(cur_st.st_mode) &&
      uint64_t(cur_st.st_dev) == entry.orig_dev && uint64_t(cur_st.st_ino) == entry.orig_ino &&
      cur_st.st_nlink > 1)
  {
    return overwrite_in_place(entry.backup_path, entry.path);
  }
  const int pid = int(getpid());
#else
  const int pid = int(_getpid());
#endif
  const uint64_t nonce = g_tmp_nonce.fetch_add(1, std::memory_order_relaxed);
  const std::string tmp_path =
      entry.path + ".angelo_rb_" + std::to_string(pid) + "_" + std::to_string(nonce) + ".tmp";
  std::error_code ec;
  if (std::filesystem::exists(std::filesystem::symlink_status(fs_path_utf8(tmp_path), ec))) {
    return false; /* Never clobber an unexpected existing file. */
  }
  if (!copy_file_bytes(entry.backup_path, tmp_path)) {
    std::filesystem::remove(fs_path_utf8(tmp_path), ec);
    return false;
  }
#ifndef _WIN32
  chmod(tmp_path.c_str(), mode_t(entry.orig_mode & 07777));
#endif
  std::filesystem::rename(fs_path_utf8(tmp_path), fs_path_utf8(entry.path), ec);
  if (ec) {
    std::filesystem::remove(fs_path_utf8(tmp_path), ec);
    return false;
  }
  return true;
}

void remove_backup_files(const std::vector<std::string> &backups, const std::string &bdir)
{
  std::error_code ec;
  for (const std::string &bp : backups) {
    if (!bp.empty()) {
      std::filesystem::remove(fs_path_utf8(bp), ec);
    }
  }
  if (!bdir.empty()) {
    std::filesystem::remove(fs_path_utf8(bdir), ec);
  }
}

bool ensure_backup_dir_locked(TxnState &st)
{
  if (st.backup_dir_created) {
    return true;
  }
  if (st.backup_dir.empty()) {
    return false;
  }
  std::error_code ec;
  std::filesystem::create_directories(fs_path_utf8(st.backup_dir), ec);
  if (ec) {
    return false;
  }
#ifndef _WIN32
  chmod(st.backup_dir.c_str(), 0700);
#endif
  st.backup_dir_created = true;
  return true;
}

bool is_inside_dir(const std::string &path, const std::string &dir)
{
  if (dir.empty() || path.size() < dir.size()) {
    return false;
  }
  if (path.compare(0, dir.size(), dir) != 0) {
    return false;
  }
  return path.size() == dir.size() || path[dir.size()] == '/' || path[dir.size()] == '\\';
}

PyObject *string_vec_to_pylist(const std::vector<std::string> &vec)
{
  PyObject *list = PyList_New(Py_ssize_t(vec.size()));
  if (list == nullptr) {
    return nullptr;
  }
  for (size_t i = 0; i < vec.size(); ++i) {
    PyObject *item = PyUnicode_FromString(vec[i].c_str());
    if (item == nullptr) {
      Py_DECREF(list);
      return nullptr;
    }
    PyList_SET_ITEM(list, Py_ssize_t(i), item);
  }
  return list;
}

}  // namespace

bool file_rollback_before_write(const std::string &resolved_path, const Change change)
{
  /* Single relaxed atomic load when no file transaction is running (zero hot-path overhead). */
  if (!g_txn_active.load(std::memory_order_relaxed)) {
    return true;
  }
  if (change == Change::Named || resolved_path.empty()) {
    return true;
  }

  try {
    TxnState &st = txn_state();
    std::lock_guard<std::mutex> lock(st.mutex);
    if (!st.active) {
      return true;
    }
    if (is_inside_dir(resolved_path, st.backup_dir)) {
      return true;
    }

    auto existing_it = st.entries.find(resolved_path);
    if (existing_it != st.entries.end()) {
#ifndef _WIN32
      /* Hard-link protection (Audit P0): if a script created a hard link at `resolved_path`
       * (tracked as existed=false) and now opens it for write, back up the shared inode
       * before mutation so writing through the hard link cannot permanently corrupt the
       * pre-existing target file! */
      TrackedFile &prev = existing_it->second;
      if (!prev.existed && !prev.hardlink_backup &&
          (change == Change::Content || change == Change::Metadata))
      {
        struct stat sb {};
        if (lstat(resolved_path.c_str(), &sb) == 0 && S_ISREG(sb.st_mode) && sb.st_nlink > 1) {
          const InodeKey ikey{uint64_t(sb.st_dev), uint64_t(sb.st_ino)};
          if (st.backed_up_inodes.find(ikey) == st.backed_up_inodes.end()) {
            const int64_t fsize = static_cast<int64_t>(sb.st_size);
            if (fsize < 0 || st.bytes_backed_up + fsize > st.max_bytes ||
                !ensure_backup_dir_locked(st))
            {
              return false;
            }
            const uint64_t seq = ++st.next_seq;
            const std::string bak = st.backup_dir + "/bak_" + std::to_string(seq) + ".bin";
            if (!copy_file_bytes(resolved_path, bak)) {
              std::error_code ec;
              std::filesystem::remove(fs_path_utf8(bak), ec);
              return false;
            }
            prev.hardlink_backup = true;
            prev.backup_path = bak;
            prev.orig_dev = ikey.dev;
            prev.orig_ino = ikey.ino;
            prev.orig_mode = uint32_t(sb.st_mode);
            prev.orig_size = fsize;
            st.bytes_backed_up += fsize;
            st.backed_up_inodes.insert(ikey);
          }
        }
      }
#endif
      return true;
    }

    TrackedFile entry;
    entry.path = resolved_path;

#ifndef _WIN32
    struct stat sb {};
    if (lstat(resolved_path.c_str(), &sb) != 0) {
      if (errno == ENOENT) {
        if (change == Change::Content || change == Change::Moved || change == Change::Linked) {
          entry.existed = false;
          st.entries.emplace(resolved_path, std::move(entry));
          st.order.push_back(resolved_path);
        }
        return true;
      }
      return true;
    }

    if (S_ISLNK(sb.st_mode)) {
      std::string target;
      if (!read_symlink_target(resolved_path, target)) {
        return false;
      }
      entry.existed = true;
      entry.is_symlink = true;
      entry.symlink_target = std::move(target);
      st.entries.emplace(resolved_path, std::move(entry));
      st.order.push_back(resolved_path);
      return true;
    }

    if (S_ISDIR(sb.st_mode)) {
      return true;
    }

    if (!S_ISREG(sb.st_mode)) {
      return true;
    }

    const int64_t fsize = static_cast<int64_t>(sb.st_size);
    if (fsize < 0 || st.bytes_backed_up + fsize > st.max_bytes) {
      return false;
    }
    if (!ensure_backup_dir_locked(st)) {
      return false;
    }

    const uint64_t seq = ++st.next_seq;
    const std::string bak = st.backup_dir + "/bak_" + std::to_string(seq) + ".bin";
    if (!copy_file_bytes(resolved_path, bak)) {
      std::error_code ec;
      std::filesystem::remove(fs_path_utf8(bak), ec);
      return false;
    }

    entry.existed = true;
    entry.is_symlink = false;
    entry.backup_path = bak;
    entry.orig_dev = uint64_t(sb.st_dev);
    entry.orig_ino = uint64_t(sb.st_ino);
    entry.orig_mode = uint32_t(sb.st_mode);
    entry.orig_size = fsize;
    st.bytes_backed_up += fsize;
    st.backed_up_inodes.insert(InodeKey{entry.orig_dev, entry.orig_ino});
    st.entries.emplace(resolved_path, std::move(entry));
    st.order.push_back(resolved_path);
    return true;
#else
    std::error_code ec;
    const std::filesystem::path p = fs_path_utf8(resolved_path);
    const std::filesystem::file_status fs_st = std::filesystem::symlink_status(p, ec);
    if (ec || !std::filesystem::exists(fs_st)) {
      if (change == Change::Content || change == Change::Moved || change == Change::Linked) {
        entry.existed = false;
        st.entries.emplace(resolved_path, std::move(entry));
        st.order.push_back(resolved_path);
      }
      return true;
    }
    if (std::filesystem::is_symlink(fs_st)) {
      std::string target;
      if (!read_symlink_target(resolved_path, target)) {
        return false;
      }
      entry.existed = true;
      entry.is_symlink = true;
      entry.symlink_target = std::move(target);
      st.entries.emplace(resolved_path, std::move(entry));
      st.order.push_back(resolved_path);
      return true;
    }
    if (!std::filesystem::is_regular_file(fs_st)) {
      return true;
    }
    const int64_t fsize = static_cast<int64_t>(std::filesystem::file_size(p, ec));
    if (ec || fsize < 0 || st.bytes_backed_up + fsize > st.max_bytes ||
        !ensure_backup_dir_locked(st))
    {
      return false;
    }
    const uint64_t seq = ++st.next_seq;
    const std::string bak = st.backup_dir + "/bak_" + std::to_string(seq) + ".bin";
    if (!copy_file_bytes(resolved_path, bak)) {
      return false;
    }
    entry.existed = true;
    entry.backup_path = bak;
    entry.orig_size = fsize;
    st.bytes_backed_up += fsize;
    st.entries.emplace(resolved_path, std::move(entry));
    st.order.push_back(resolved_path);
    return true;
#endif
  }
  catch (...) {
    return false;
  }
}

static PyObject *guard_begin_file_txn(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  if (refuse_if_confined("begin_file_txn")) {
    return nullptr;
  }
  const char *backup_dir = nullptr;
  long long max_bytes = DEFAULT_MAX_BACKUP_BYTES;
  static const char *kwlist[] = {"backup_dir", "max_bytes", nullptr};
  if (!PyArg_ParseTupleAndKeywords(
          args, kwds, "s|L:begin_file_txn", const_cast<char **>(kwlist), &backup_dir, &max_bytes))
  {
    return nullptr;
  }
  if (backup_dir == nullptr || backup_dir[0] == '\0') {
    PyErr_SetString(PyExc_ValueError, "begin_file_txn: backup_dir must be a non-empty path");
    return nullptr;
  }
  if (max_bytes <= 0) {
    PyErr_SetString(PyExc_ValueError, "begin_file_txn: max_bytes must be positive");
    return nullptr;
  }

  try {
    /* Lazy directory creation: do NOT touch disk until the first regular file is backed up. */
    std::string canon(backup_dir);
    TxnState &st = txn_state();
    std::lock_guard<std::mutex> lock(st.mutex);
    if (st.active) {
      PyErr_SetString(PyExc_RuntimeError, "begin_file_txn: a file transaction is already active");
      return nullptr;
    }
    st.backup_dir = std::move(canon);
    st.backup_dir_created = false;
    st.max_bytes = max_bytes;
    st.bytes_backed_up = 0;
    st.next_seq = 0;
    st.entries.clear();
    st.backed_up_inodes.clear();
    st.order.clear();
    st.active = true;
    g_txn_active.store(true, std::memory_order_release);
    Py_RETURN_NONE;
  }
  catch (const std::exception &exc) {
    PyErr_SetString(PyExc_RuntimeError, exc.what());
    return nullptr;
  }
}

static PyObject *guard_freeze_file_txn(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("freeze_file_txn")) {
    return nullptr;
  }
  try {
    TxnState &st = txn_state();
    std::lock_guard<std::mutex> lock(st.mutex);
    if (!st.active) {
      Py_RETURN_NONE;
    }
    for (auto &kv : st.entries) {
      TrackedFile &entry = kv.second;
      entry.post_frozen = true;
      std::string sym_target;
      if (read_symlink_target(entry.path, sym_target)) {
        entry.post_existed = true;
        entry.post_is_symlink = true;
        entry.post_symlink_target = std::move(sym_target);
        entry.post_size = 0;
        continue;
      }
      entry.post_is_symlink = false;
      std::array<uint8_t, 32> digest{};
      int64_t sz = 0;
      if (compute_regular_file_sha256(entry.path, digest, sz)) {
        entry.post_existed = true;
        entry.post_size = sz;
        entry.post_sha256 = digest;
      }
      else {
        entry.post_existed = false;
        entry.post_size = 0;
      }
    }
    Py_RETURN_NONE;
  }
  catch (const std::exception &exc) {
    PyErr_SetString(PyExc_RuntimeError, exc.what());
    return nullptr;
  }
}

static PyObject *guard_commit_file_txn(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("commit_file_txn")) {
    return nullptr;
  }
  try {
    TxnState &st = txn_state();
    std::vector<std::string> touched;
    std::vector<std::string> backups;
    std::string bdir;
    bool bdir_created = false;
    int64_t bytes = 0;
    {
      std::lock_guard<std::mutex> lock(st.mutex);
      if (!st.active) {
        return Py_BuildValue("{s:[],s:L}", "touched", "bytes_backed_up", 0LL);
      }
      touched = std::move(st.order);
      bytes = st.bytes_backed_up;
      backups.reserve(st.entries.size());
      for (const auto &kv : st.entries) {
        if (!kv.second.backup_path.empty()) {
          backups.push_back(kv.second.backup_path);
        }
      }
      bdir = std::move(st.backup_dir);
      bdir_created = st.backup_dir_created;
      st.entries.clear();
      st.backed_up_inodes.clear();
      st.order.clear();
      st.bytes_backed_up = 0;
      st.next_seq = 0;
      st.backup_dir_created = false;
      st.active = false;
      g_txn_active.store(false, std::memory_order_release);
    }
    if (!backups.empty() || bdir_created) {
      Py_BEGIN_ALLOW_THREADS;
      remove_backup_files(backups, bdir_created ? bdir : std::string{});
      Py_END_ALLOW_THREADS;
    }
    PyObject *py_touched = string_vec_to_pylist(touched);
    if (py_touched == nullptr) {
      return nullptr;
    }
    return Py_BuildValue("{s:N,s:L}", "touched", py_touched, "bytes_backed_up", (long long)bytes);
  }
  catch (const std::exception &exc) {
    PyErr_SetString(PyExc_RuntimeError, exc.what());
    return nullptr;
  }
}

static PyObject *guard_rollback_file_txn(PyObject * /*self*/, PyObject * /*args*/)
{
  if (refuse_if_confined("rollback_file_txn")) {
    return nullptr;
  }
  try {
    TxnState &st = txn_state();
    std::unordered_map<std::string, TrackedFile> entries;
    std::vector<std::string> order;
    std::string bdir;
    bool bdir_created = false;
    int64_t bytes = 0;
    {
      std::lock_guard<std::mutex> lock(st.mutex);
      if (!st.active) {
        return Py_BuildValue("{s:[],s:[],s:[],s:[],s:L}",
                             "restored",
                             "removed_created",
                             "changed_outside",
                             "failed",
                             "bytes_backed_up",
                             0LL);
      }
      entries = std::move(st.entries);
      order = std::move(st.order);
      bdir = std::move(st.backup_dir);
      bdir_created = st.backup_dir_created;
      bytes = st.bytes_backed_up;
      st.entries.clear();
      st.backed_up_inodes.clear();
      st.order.clear();
      st.bytes_backed_up = 0;
      st.next_seq = 0;
      st.backup_dir_created = false;
      st.active = false;
      g_txn_active.store(false, std::memory_order_release);
    }

    std::vector<std::string> restored;
    std::vector<std::string> removed_created;
    std::vector<std::string> changed_outside;
    std::vector<std::string> failed;
    std::vector<std::string> backups;
    backups.reserve(entries.size());
    for (const auto &kv : entries) {
      if (!kv.second.backup_path.empty()) {
        backups.push_back(kv.second.backup_path);
      }
    }

    Py_BEGIN_ALLOW_THREADS;
    for (auto it = order.rbegin(); it != order.rend(); ++it) {
      const auto found = entries.find(*it);
      if (found == entries.end()) {
        continue;
      }
      const TrackedFile &entry = found->second;

      /* Detect external edits made after `freeze_file_txn()` (regular files AND symlinks). */
      if (entry.post_frozen) {
        if (entry.post_is_symlink) {
          std::string cur_sym;
          if (!read_symlink_target(entry.path, cur_sym) || cur_sym != entry.post_symlink_target) {
            changed_outside.push_back(entry.path);
            continue;
          }
        }
        else {
          std::array<uint8_t, 32> cur_digest{};
          int64_t cur_size = 0;
          const bool cur_exists = compute_regular_file_sha256(
              entry.path, cur_digest, cur_size, entry.post_existed ? entry.post_size : -1);
          if (cur_exists != entry.post_existed ||
              (cur_exists && (cur_size != entry.post_size || cur_digest != entry.post_sha256)))
          {
            changed_outside.push_back(entry.path);
            continue;
          }
        }
      }

      std::error_code ec;
      if (!entry.existed) {
        /* If a hardlink created at `entry.path` was subsequently written to, first restore the
         * shared inode in-place before unlinking the created hardlink! */
        if (entry.hardlink_backup && !entry.backup_path.empty()) {
          if (!overwrite_in_place(entry.backup_path, entry.path)) {
            failed.push_back(entry.path);
          }
        }
        const std::filesystem::path p = fs_path_utf8(entry.path);
        const auto sstat = std::filesystem::symlink_status(p, ec);
        if (!ec && std::filesystem::exists(sstat)) {
          if (!std::filesystem::is_directory(sstat)) {
            if (std::filesystem::remove(p, ec) && !ec) {
              removed_created.push_back(entry.path);
            }
            else {
              failed.push_back(entry.path);
            }
          }
          else {
            failed.push_back(entry.path);
          }
        }
      }
      else if (entry.is_symlink) {
#ifndef _WIN32
        unlink(entry.path.c_str());
        if (symlink(entry.symlink_target.c_str(), entry.path.c_str()) == 0) {
          restored.push_back(entry.path);
        }
        else {
          failed.push_back(entry.path);
        }
#else
        std::filesystem::remove(fs_path_utf8(entry.path), ec);
        std::filesystem::create_symlink(fs_path_utf8(entry.symlink_target), fs_path_utf8(entry.path), ec);
        if (!ec) {
          restored.push_back(entry.path);
        }
        else {
          failed.push_back(entry.path);
        }
#endif
      }
      else if (!entry.backup_path.empty()) {
        if (restore_regular_file(entry)) {
          restored.push_back(entry.path);
        }
        else {
          failed.push_back(entry.path);
        }
      }
    }
    if (!backups.empty() || bdir_created) {
      remove_backup_files(backups, bdir_created ? bdir : std::string{});
    }
    Py_END_ALLOW_THREADS;

    PyObject *py_restored = string_vec_to_pylist(restored);
    PyObject *py_removed = string_vec_to_pylist(removed_created);
    PyObject *py_changed = string_vec_to_pylist(changed_outside);
    PyObject *py_failed = string_vec_to_pylist(failed);
    if (!py_restored || !py_removed || !py_changed || !py_failed) {
      Py_XDECREF(py_restored);
      Py_XDECREF(py_removed);
      Py_XDECREF(py_changed);
      Py_XDECREF(py_failed);
      return nullptr;
    }
    return Py_BuildValue("{s:N,s:N,s:N,s:N,s:L}",
                         "restored",
                         py_restored,
                         "removed_created",
                         py_removed,
                         "changed_outside",
                         py_changed,
                         "failed",
                         py_failed,
                         "bytes_backed_up",
                         (long long)bytes);
  }
  catch (const std::exception &exc) {
    PyErr_SetString(PyExc_RuntimeError, exc.what());
    return nullptr;
  }
}

static PyObject *guard_file_txn_active(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(g_txn_active.load(std::memory_order_acquire) ? 1 : 0);
}

PyMethodDef file_rollback_methods[] = {
    {"begin_file_txn",
     reinterpret_cast<PyCFunction>(guard_begin_file_txn),
     METH_VARARGS | METH_KEYWORDS,
     "Start an atomic file-effect rollback transaction for confined writes."},
    {"freeze_file_txn",
     guard_freeze_file_txn,
     METH_NOARGS,
     "Snapshot post-script SHA-256 digests so rollback detects external edits."},
    {"commit_file_txn",
     guard_commit_file_txn,
     METH_NOARGS,
     "Commit the active file transaction and discard backup snapshots."},
    {"rollback_file_txn",
     guard_rollback_file_txn,
     METH_NOARGS,
     "Restore overwritten files, remove newly created files, and report changed_outside/failed."},
    {"file_txn_active",
     guard_file_txn_active,
     METH_NOARGS,
     "Whether an atomic file-effect rollback transaction is currently active."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace blender::angelo_guard
