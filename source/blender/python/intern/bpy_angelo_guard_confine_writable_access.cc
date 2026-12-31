/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Where Angelo's own unconfined code may write, replace or remove a file whose path comes from Python state
 * (doc/angelo/script_confinement.rst, "Angelo's own I/O"). A script that reached that state could change it in
 * place, and Angelo's next write would go where the script named, over a file of the person's. So the path is
 * judged against facts C holds, never against the Python state alone:
 *
 * - inside Angelo's private folders (where a script can write nothing, or a workspace in them it may use: still
 *   Angelo's own, and a link there is never followed to elsewhere: its folders are resolved first);
 * - a file or folder Angelo made or adopted (owned.cc's record, by identity), or anything inside such a folder;
 * - a path the person named (vouches.cc): a file Angelo's code vouched for where it entered, one call's folder of
 *   Blender's own, the person's pick in a file browser for that operator's run, a path typed into a file property,
 *   or a folder named before any script region. Nothing is kept past the process.
 *
 * Never a path whose last part is a link, and never a file with another hard link unless that very file (by
 * identity) was made or named: a script could link a file of the person's into a folder Angelo writes. The file
 * tools' own folder, the open document's, is no writable folder: it anchors only the file tools' descriptors
 * (`document_folder`). Before any script region began in the process (startup's migrations and carry-over), and
 * in a process with no confinement, any path is writable.
 */

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#  include <io.h>
#  include <windows.h>
#else
#  include <cerrno>
#  include <cstdio>
#  include <cstring>
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

#include "WM_api.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_winpath.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"

namespace blender::angelo_guard {

using writable::any_region;
using writable::key_of;
using writable::names_a_stream;

/* Before the first script region, no value a script changed can name a target. */
std::atomic<bool> writable::any_region{false};

namespace {

std::mutex lock; /* `store` and `staging_directories`. */

std::string store; /* 2.0.0 betas kept vouches there: never written, removed when named. */

struct StagingDirectory {
  std::string key;
  std::string root_key;
  int descriptor;
  uint64_t device;
  uint64_t inode;
};
/* Each writer's directory is held open by its Staging owner until this grant is retired. */
std::vector<StagingDirectory> staging_directories;

bool staging_identity(const StagingDirectory &entry)
{
  const vouches::Facts now = vouches::facts_of(entry.key);
  return now.directory && !now.link && now.device == entry.device && now.number[0] == entry.inode;
}

bool staging_may_write(const std::string &key)
{
  for (const StagingDirectory &entry : staging_directories) {
    if ((key == entry.key || write_inside(key, entry.key)) && staging_identity(entry)) {
      return true;
    }
  }
  return false;
}

}  // namespace

/** `may_write_for`, and with `allow_staging` a held writer staging directory too (trusted Python and Blender
 * writer checks, never confined code). */
static bool may_write_checked(const std::string &spelled,
                              const std::string *tag,
                              bool allow_staging,
                              bool confirmed = false,
                              const Refusal *checked = nullptr);

/** Whether any Python frame on this thread is confined; safe without the GIL (a job worker thread has none). */
static bool python_frames_confined()
{
  return Py_IsInitialized() && !Py_IsFinalizing() && PyThreadState_GetUnchecked() != nullptr &&
         PyGILState_Check() && frames_confined();
}

/** Whether the person's pick in a file browser (for that operator's run) counts for this caller: never for agent
 * code (a handler or timer a script left, running inside the person's operator), an agent's modal, or a writer whose
 * job began inside a script region (the re-read of 70600d6438b, MUST-1). */
static bool picks_count()
{
  if (confined_now() || WM_angelo_in_agent_modal()) {
    return false;
  }
  const angelo_writers::Job *job = angelo_writers::current_job();
  return job == nullptr || (job->begun && !job->inside);
}

bool may_write(const std::string &path)
{
  return may_write_for(path, nullptr);
}

bool may_write_for(const std::string &path, const std::string *tag, const bool allow_staging)
{
  return may_write_checked(path, tag, allow_staging);
}

bool may_write_with_verdict(const std::string &path, const Refusal verdict)
{
  return !is_startup_refusal(verdict) && may_write_checked(path, nullptr, false, false, &verdict);
}

static bool may_write_checked(const std::string &spelled,
                              const std::string *tag,
                              const bool allow_staging,
                              const bool confirmed,
                              const Refusal *checked)
{
  const std::string path = windows_plain(spelled);
  if (folders().private_roots.size() == 0 || !any_region.load(std::memory_order_relaxed)) {
    return true; /* No confinement in this process (a plain child), or no script ran yet: nothing changed state. */
  }
  if (path.empty() || write_link_at(path)) {
    return false;
  }
  const std::string key = key_of(path, false);
  if (key.empty()) {
    return false;
  }
  {
    std::lock_guard<std::mutex> guard(lock);
    if (!store.empty() && (key == key_of(store, false) || key == key_of(store + ".new", false))) {
      return false;
    }
  }
  const Refusal verdict = checked ? *checked : folders().judge(path, true);
  const vouches::Facts now = vouches::facts_of(path);
  const bool sealed = verdict == Refusal::Private; /* No script writes there at all. */
  if (!sealed && (reparse_in_any_component(path) || names_a_stream(path))) {
    return false; /* Windows: a junction or link on the way leads elsewhere, or a stream hides behind a name. */
  }
  if (now.exists && !now.directory && now.links > 1 && !sealed) {
    /* Another name for this file exists: a script could have linked a file of the person's here. Only the very
     * file Angelo made or was given (by identity) may be written. */
    return owned_exactly(path) || vouches::identity_named(now);
  }
  if (sealed || folders().private_roots.deepest(key).has_value()) {
    return true; /* Inside Angelo's own folders (a workspace scripts use in them included): never the person's. */
  }
  if (allow_staging && picks_count() && !python_frames_confined()) {
    std::lock_guard<std::mutex> guard(lock);
    if (staging_may_write(key)) {
      return true;
    }
  }
  if (owned_or_inside_owned(key)) {
    return true;
  }
  if (confirmed) {
    return true;
  }
  return vouches::matches(key, now, picks_count()) || (tag != nullptr && vouches::matches_typed(key, *tag));
}

bool may_write_confirmed_output(const std::string &path)
{
  return may_write_checked(path, nullptr, false, true);
}

bool write_confinement_active()
{
  return folders().private_roots.size() != 0 && any_region.load(std::memory_order_relaxed);
}

void writable_region_began()
{
  any_region.store(true, std::memory_order_relaxed);
}

PyObject *writable::guard_may_write(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(may_write_checked(path, nullptr, true));
}

#ifndef _WIN32
/** Whether the held directory has no name left: a link count of 0 (Linux), or, since APFS keeps reporting 2 for a
 * removed directory, an exclusive create in it refused with ENOENT. A probe that succeeds is removed at once and the
 * answer is no; any other error is no as well, so the staging denial stays. job_recovery_read.removal_proven asks for
 * the retire only after its own identity-checked removal and the same rule. */
static bool directory_removed(const int descriptor, const struct stat &info)
{
  if (info.st_nlink == 0) {
    return true;
  }
  static std::atomic<unsigned long long> probes{0};
  char name[96];
  std::snprintf(name,
                sizeof(name),
                ".angelo-removed-%ld-%llu-%llu",
                long(getpid()),
                probes.fetch_add(1),
                (unsigned long long)info.st_ino);
  const int probe = openat(descriptor, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
  if (probe == -1) {
    if (errno == ENOENT) {
      return true;
    }
    std::fprintf(stderr,
                 "Angelo: a staging folder's removal is unproven (%s); its denial stays.\n",
                 std::strerror(errno));
    return false;
  }
  close(probe);
  if (unlinkat(descriptor, name, 0) != 0) {
    std::fprintf(stderr,
                 "Angelo: a staging folder's removal probe could not be removed (%s).\n",
                 std::strerror(errno));
  }
  return false;
}
#endif

/** Seal a staging name, then grant an approved writer access to its held directory. Revoking the grant
 * leaves the denial in place. Recovery can attach a verified identity without giving anyone writer access.
 * A bound denial retires only on proof from the unlinked directory's descriptor (``directory_removed``). */
PyObject *writable::guard_writer_staging(PyObject * /*self*/, PyObject *args)
{
  PyObject *path_arg;
  int descriptor, add, adopt = 0, retire = 0;
  if (!PyArg_ParseTuple(args, "Oip|pp:writer_staging", &path_arg, &descriptor, &add, &adopt, &retire)) {
    return nullptr;
  }
  if (!angelo_calling()) {
    refuse(GUARD, "writer_staging");
    return nullptr;
  }
  std::string path;
  if (!text_argument(path_arg, path) || descriptor < -1 || (adopt && (!add || descriptor == -1)) ||
      (retire && (add || descriptor == -1)))
  {
    Py_RETURN_FALSE;
  }
  const std::string plain = windows_plain(path);
  const std::string root_key = key(plain);
  const size_t cut = root_key.find_last_of(SEP);
  constexpr char prefix[] = ".angelo-job-";
  if (cut == std::string::npos || root_key.compare(cut + 1, sizeof(prefix) - 1, prefix) != 0) {
    Py_RETURN_FALSE;
  }
  std::lock_guard<std::mutex> guard(lock);
  const auto grant = std::find_if(
      staging_directories.begin(), staging_directories.end(), [&](const StagingDirectory &entry) {
        return entry.root_key == root_key;
      });
  if (grant != staging_directories.end()) {
    if (add || grant->descriptor != descriptor) {
      Py_RETURN_FALSE;
    }
    staging_directories.erase(grant);
    if (!retire) {
      Py_RETURN_TRUE;
    }
  }
  if (!add && !retire) {
    if (descriptor == -1) {
      return PyBool_FromLong(folders().tool_roots.remove_staging(root_key, std::nullopt));
    }
    Py_RETURN_TRUE;
  }
  /* The workspace root is not a writer grant. Only the verified staging directory can qualify. */
  const std::string resolved = retire ? std::string() : key_of(plain, false);
  if (!retire && (resolved.empty() || key(resolved) != root_key)) {
    Py_RETURN_FALSE;
  }
  if (descriptor == -1) {
    return PyBool_FromLong(folders().tool_roots.hold_staging(root_key, std::nullopt));
  }
#ifdef _WIN32
  if (!BLI_file_descriptor_is_open(descriptor)) {
    Py_RETURN_FALSE;
  }
  const HANDLE handle = HANDLE(_get_osfhandle(descriptor));
  BY_HANDLE_FILE_INFORMATION info;
  if (!GetFileInformationByHandle(handle, &info) ||
      !(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
  {
    Py_RETURN_FALSE;
  }
  const uint64_t inode = (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow;
  StagingDirectory entry{resolved, root_key, descriptor, info.dwVolumeSerialNumber, inode};
  const bool unlinked = info.nNumberOfLinks == 0;
  /* Use the same 64-bit volume serial + 128-bit FILE_ID_INFO identity that path_info/ancestors
   * collects on Windows, so tool_roots staging holds match after rename/adoption/retire. */
  const PathInfo path_meta = path_info_from_handle(handle, true);
  const Identity identity = path_meta.kind == EntryKind::Directory ?
                                path_meta.stamp.identity :
                                Identity(entry.device, entry.inode);
#else
  struct stat info;
  if (fstat(descriptor, &info) != 0 || !S_ISDIR(info.st_mode)) {
    Py_RETURN_FALSE;
  }
  StagingDirectory entry{resolved, root_key, descriptor, uint64_t(info.st_dev), uint64_t(info.st_ino)};
  const bool unlinked = retire && directory_removed(descriptor, info);
  const Identity identity(entry.device, entry.inode);
#endif
  const bool has_identity = identity.second != 0 || identity.high != 0;
  if (retire) {
    return PyBool_FromLong(
        has_identity && unlinked && folders().tool_roots.remove_staging(root_key, identity));
  }
  if (adopt && std::any_of(staging_directories.begin(),
                           staging_directories.end(),
                           [&](const StagingDirectory &writer) {
                             return writer.device == entry.device && writer.inode == entry.inode;
                           }))
  {
    Py_RETURN_FALSE;
  }
  if (!has_identity || !staging_identity(entry) ||
      !folders().tool_roots.hold_staging(root_key, identity, adopt))
  {
    Py_RETURN_FALSE;
  }
  if (!adopt) {
    staging_directories.push_back(std::move(entry));
  }
  Py_RETURN_TRUE;
}

PyObject *writable::guard_writable_store(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "writable_store");
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path) || folders().judge(path, true) != Refusal::Private) {
    Py_RETURN_FALSE; /* Only a file in Angelo's private folders, where no script writes. */
  }
  std::lock_guard<std::mutex> guard(lock);
  if (!store.empty()) {
    return PyBool_FromLong(store == path);
  }
  store = path;
  BLI_delete(path.c_str(), false, false); /* What a 2.0.0 beta kept there: nothing is kept past the process now. */
  Py_RETURN_TRUE;
}


}  // namespace blender::angelo_guard
