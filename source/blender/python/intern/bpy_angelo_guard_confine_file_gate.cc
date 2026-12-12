/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Blender's native file and writer gate, installed before Python. */

#include <Python.h>

#include <optional>
#include <string>

#ifndef _WIN32
#  include <cerrno>
#  include <fcntl.h>
#  include <unistd.h>

#  include "bpy_angelo_guard_confine_write_parent.hh"
#endif

#include "BKE_appdir.hh"
#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_threads.hh"

#include "WM_api.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender {

using namespace angelo_guard;

static bool gate_refused(const char *path, BLI_FileOperation operation, int mode)
{
  /* A content write keeps the resolved folders: only a change of which folders exist or where they are forgets
   * them (BLI_FileGate::folders_changed, below; head-14 read SHOULD: a render frame cleared them every time). */
  return BPY_angelo_guard_path_refused(path, operation, mode);
}

struct CapturedJobPin {
  WritePin write_pin;
  int thread_depth; /* 1 + 2 * code_run_chat(): carries both confinement depth and owning chat handle. */
};

struct EnteredJobScope {
  WritePinScope pin_scope;
  int thread_depth;

  EnteredJobScope(WritePin pin, const int depth_token)
      : pin_scope(std::move(pin)), thread_depth(depth_token)
  {
    BPY_angelo_guard_thread_enter(thread_depth);
  }
  ~EnteredJobScope()
  {
    BPY_angelo_guard_thread_leave(thread_depth);
  }
  EnteredJobScope(const EnteredJobScope &) = delete;
  EnteredJobScope &operator=(const EnteredJobScope &) = delete;
};

static void *capture_job()
{
  return confined_now() ? new CapturedJobPin{inherit_write_pin(), BPY_angelo_guard_thread_depth()} : nullptr;
}

static void release_job(void *pin)
{
  delete static_cast<CapturedJobPin *>(pin);
}

static void bind_job(const void *writer_job, const void *pin)
{
  if (pin != nullptr) {
    bind_job_write_pin(writer_job, freeze_job_write_pin(static_cast<const CapturedJobPin *>(pin)->write_pin));
  }
  else {
    bind_job_write_pin(writer_job, nullptr);
  }
}

static void bind_person_job(const void *writer_job)
{
  if (writer_job == nullptr || !BLI_thread_is_main() || !write_confinement_active()) {
    return;
  }
  refresh_live_write_roots();
  bind_job_write_pin(writer_job, freeze_job_write_pin(nullptr));
}

static void *enter_job(const void *pin)
{
  const auto *captured = static_cast<const CapturedJobPin *>(pin);
  WritePin active;
  if (const angelo_writers::Job *job = angelo_writers::current_job()) {
    active = job_write_pin(job->pin_owner ? job->pin_owner : job);
  }
  if (!active && captured != nullptr) {
    active = captured->write_pin;
  }
  return new EnteredJobScope(std::move(active), captured != nullptr ? captured->thread_depth : 1);
}

static void leave_job(void *token)
{
  delete static_cast<EnteredJobScope *>(token);
}

#ifndef _WIN32
static int gate_open_descriptor(const char *path, const int flags, const int mode)
{
  if (*path == '\0' || !confined_now()) {
    return open(path, flags, mode);
  }
  if (!names_a_url(path)) {
    if (flags & (O_WRONLY | O_RDWR | O_CREAT | O_TRUNC | O_APPEND)) {
      OpenFileParent parent(flags, mode);
      if (folders().prepare_write_open(path, parent) == Refusal::None) {
        return parent.open_file();
      }
    }
    else if (folders().judge(path, false) == Refusal::None) {
      return open(path, flags, mode);
    }
  }
  errno = EACCES;
  return -1;
}
#else
static constexpr auto gate_open_descriptor = nullptr;
#endif

/** Blender's own moves (BLI_rename, BLI_path_move) on a confined thread: no folder holding a link (tree.hh) or a
 * protected folder (`Folders::move_refusal`). A move
 * can change where a folder's name leads (Blender's C makes no link: a copied link is copied as content), so it
 * starts a new generation of the resolved folders (wrap_lookup.cc), as a folder made or anything removed does through
 * BLI_FileGate::folders_changed; a plain content write never does (head 14, SHOULD-2). */
static bool move_refused_by_gate(const char *from)
{
  if (from != nullptr && confined_now()) {
    lookup_cache_forget();
  }
  return from != nullptr && confined_now() && folders().move_refusal(from, -1) != nullptr;
}

bool BPY_angelo_guard_move_destination_refused(const char *from, const char *to, bool *r_rename_only)
{
  if (!confined_now()) {
    return false;
  }
  WriteIntent intent = WriteIntent::Unknown;
  if ((from && folders().move_refusal(from, -1, to ? to : "", -1, &intent, r_rename_only) != nullptr) ||
      BPY_angelo_guard_path_refused(from, BLI_FileOperation::Remove, 0))
  {
    return true;
  }
  return to && *to && (names_a_url(to) ||
                       folders().judge(to, true, -1, false, Change::Moved, PathUse::Script, intent) != Refusal::None);
}

static bool gate_agent_origin()
{
  return confined_now() || WM_angelo_in_agent_modal();
}

void BPY_angelo_guard_confine_install()
{
#ifdef ANGELO_GUARD_DIAG_NO_INSTALL
  return; /* A diagnostic build (CMake ANGELO_GUARD_DIAG_NO_INSTALL): never released, no confinement at all. */
#endif
  static bool installed = false;
  if (!installed) {
    installed = true;
    write_bases(); /* Capture platform locations before a script can run. */
    PySys_AddAuditHook(hook, nullptr);
    install_open_code_hook(); /* Before Python starts, as the audit hook. */
    /* The list of what confined threads change, kept across sessions (Folders::agent_made). */
    if (const std::optional<std::string> config = BKE_appdir_folder_id_create(BLENDER_USER_CONFIG, nullptr)) {
      char record[FILE_MAX];
      BLI_path_join(record, sizeof(record), config->c_str(), "angelo_agent_changed.txt");
      changes_record_set(record);
    }
    types_install(); /* Before Python starts: every class and metaclass inherits the journaling setattr. */
    /* Blender's own file operations ask the confinement too (`BLI_fileops_gate_set`). */
    static const BLI_FileGate gate = {gate_refused,
                                      capture_job,
                                      release_job,
                                      bind_job,
                                      enter_job,
                                      leave_job,
                                      load_time_kept,
                                      driver_kept,
                                      style_module_kept,
                                      BPY_angelo_guard_confined,
                                      autorun_trusted,
                                      autorun_trust,
                                      script_id_made,
                                      script_property_set,
                                      script_native_property_set,
                                      lookup_refused_by_gate,
                                      move_refused_by_gate,
                                      lookup_cache_forget,
                                      gate_open_descriptor,
                                      bind_person_job,
                                      gate_agent_origin,
                                      strip_provenance_set,
                                      strip_provenance_copy,
                                      asset_library_origin_set,
                                      asset_library_origin_forget,
                                      id_script_originated,
                                      script_owner_property_propagate,
                                      file_script_wrote,
                                      strip_provenance_snapshot,
                                      strip_provenance_restore,
                                      strip_provenance_prune};
    BLI_fileops_gate_set(&gate, BPY_angelo_guard_move_destination_refused);
    /* Blender's writers ask with the path they are about to write (BLI_angelo_writers.hh, _writers.cc). */
    writers_install();
  }
}

const char *BPY_angelo_guard_library_write_refusal()
{
  return new_library_refusal();
}

bool BPY_angelo_guard_path_refused(const char *path, const BLI_FileOperation operation, const int mode)
{
  if (path == nullptr || path[0] == '\0') {
    return false;
  }
  if (!confined_now()) {
    return false;
  }
  if (angelo_guard::names_a_url(path)) {
    return true;
  }
  WriteIntent intent;
  Change change = Change::Content;
  switch (operation) {
    case BLI_FileOperation::Read:
      return folders().judge(path, false) != Refusal::None;
    case BLI_FileOperation::WriteExisting:
      intent = WriteIntent::UnchangedMode;
      break;
    case BLI_FileOperation::CreateFile:
    case BLI_FileOperation::Copy:
      intent = file_mode_intent(mode);
      break;
    case BLI_FileOperation::CreateDirectory:
      intent = WriteIntent::Directory;
      change = Change::Metadata;
      break;
    case BLI_FileOperation::Remove:
      intent = WriteIntent::Remove;
      change = Change::Metadata;
      break;
    case BLI_FileOperation::RemoveTree:
      intent = WriteIntent::RemoveTree;
      change = Change::Metadata;
      break;
    default:
      return true;
  }
  return folders().judge(path, true, -1, false, change, PathUse::Script, intent) != Refusal::None;
}

void BPY_angelo_guard_raise(const char *reason, const char *what)
{
  refuse(reason, what);
}

bool BPY_angelo_guard_read_refused_raise(const char *path)
{
  if (path == nullptr || path[0] == '\0' || !confined_now()) {
    return false;
  }
  if (angelo_guard::names_a_url(path)) {
    refuse(NETWORK, path);
    return true;
  }
  switch (folders().judge(path, false)) {
    case Refusal::None:
      return false;
    case Refusal::Network:
      refuse(NETWORK, path);
      return true;
    case Refusal::Startup:
    case Refusal::OsStartup:
    case Refusal::ToolOutput:
    case Refusal::Outside:
    case Refusal::Private:
      refuse(PRIVATE, path);
      return true;
    case Refusal::Policy:
      refuse(POLICY, path);
      return true;
  }
  refuse(PRIVATE, path);
  return true;
}

}  // namespace blender
