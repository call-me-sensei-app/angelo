/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What a writer may write when its data is the script's, and what Angelo may make below a place C accepts
 * (doc/angelo/script_confinement.rst, "Output paths in data"; the re-reads of 9dcfb883ebb and f9f24cc6ffd).
 *
 * `BPY_angelo_guard_output_allowed(path, owner, data, prop, steering)`: when the path carries script provenance,
 * never a place that chat's script itself could not change (`Folders::steered`); then tagged writers ask the same
 * path judge as Python and BLI (S1 write roots + startup places) with the writer's own tag identifying an exact typed
 * vouch when it has one.
 *
 * `make_dir_beside(anchor, name)` is the same rule for Angelo's own folders in such places (a document's
 * `assets/downloads`, an engine project's `.angelo`): each part made by C below an anchor C accepts, or an existing
 * real one adopted, and recorded.
 *
 * (Round 2's place-wide `script_named` and the place record went with the writers lane's fold: writers ask by the
 * data their path is built from.) No Python: the writers call these from job threads; the open
 * document's folder is read on the main thread only. Records live for the process only.
 */

#include <Python.h>

#include <atomic>
#include <cstddef>
#include <initializer_list>
#include <mutex>
#include <string>
#include <vector>

#ifndef _WIN32
#  include <sys/stat.h>
#endif

#include "BKE_main.hh"

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

#include "RNA_prototypes.hh"
#include "WM_api.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_rna.hh"

namespace blender::angelo_guard {

namespace {

/* `SEP`: blenlib's native separator (BLI_path_utils.hh). */

/** The folder above `key` (a drive's or the file system's root keeps its separator); empty for none. */
std::string parent_key(const std::string &key)
{
  const size_t cut = key.find_last_of(SEP);
  if (cut == std::string::npos || cut == 0 || (cut == 2 && key[1] == ':')) {
    return cut == std::string::npos ? std::string() : key.substr(0, cut + 1);
  }
  return key.substr(0, cut);
}

/** The folder of the document the PERSON last opened or saved (`BPY_angelo_guard_document_settled`), resolved;
 * empty before one, or after a script's turn opened or saved the document elsewhere: a document a confined turn
 * chose never makes its folder an anchor (the coordinator's ruling on the re-read of f9f24cc6ffd). Set on the main
 * thread, read under the lock from any (a job thread never reads Blender's global path). */
std::mutex document_lock;
std::string person_document;
std::string person_document_file;
bool agent_replaced_document = false;

std::string document_key()
{
  std::lock_guard<std::mutex> guard(document_lock);
  return person_document;
}

/** The parts of `relative` (separated by either slash): none empty, `.`, `..`, or (Windows) naming a stream. */
bool split_parts(const std::string &relative, std::vector<std::string> &parts)
{
  size_t start = 0;
  while (start <= relative.size()) {
    size_t end = relative.find_first_of("/\\", start);
    end = end == std::string::npos ? relative.size() : end;
    const std::string part = relative.substr(start, end - start);
    if (part.empty() || part == "." || part == ".." || part.find(':') != std::string::npos) {
      return false;
    }
    parts.push_back(part);
    start = end + 1;
  }
  return !parts.empty();
}

enum class Made { No, Exists, New };

/** Makes the folder `path` (its parent exists and is no link): new, or an existing real folder. */
Made make_folder(const std::string &path, const int mode)
{
  const vouches::Facts facts = vouches::facts_of(path);
  if (facts.exists) {
    return (facts.directory && !facts.link && !write_link_at(path)) ? Made::Exists : Made::No;
  }
#ifdef _WIN32
  (void)mode;
  if (!BLI_dir_create_recursive(path.c_str())) {
    return Made::No;
  }
#else
  if (mkdir(path.c_str(), mode_t(mode)) != 0) {
    return Made::No;
  }
#endif
  return record_owned(path) ? Made::New : Made::No;
}

/** Makes a path for Angelo's own operations one directory at a time, without following a link. */
std::string make_below(const std::string &anchor,
                       const std::vector<std::string> &parts,
                       const int mode)
{
  std::string current = anchor;
  for (size_t i = 0; i < parts.size(); i++) {
    const bool last = i + 1 == parts.size();
    const std::string next = current + (current.back() == SEP ? "" : std::string(1, SEP)) + parts[i];
    const Made made = make_folder(next, mode);
    if (made == Made::No) {
      return "";
    }
    if (made == Made::Exists && last && !owned_exactly(next)) {
      if (write_script_made_on_the_way(next) || born_since_first_region(next) || !record_owned(next)) {
        return ""; /* A folder a script made, or could have made since a script ran: never Angelo's. */
      }
    }
    current = next;
  }
  return current;
}

std::string text_of(PyObject *arg)
{
  PyObject *bytes = nullptr;
  if (!PyUnicode_FSConverter(arg, &bytes)) {
    PyErr_Clear();
    return "";
  }
  std::string out = PyBytes_AS_STRING(bytes);
  Py_DECREF(bytes);
  return out.find('\0') == std::string::npos ? out : "";
}

bool angelo_calling_now()
{
  return !confined_now() && !frames_confined();
}

PyObject *writer_allowed_for(PyObject *args,
                             const char *method,
                             bool (*allowed)(const char *, const ID *, const void *, const char *, int))
{
  PyObject *path_arg, *owner_arg, *data_arg;
  const char *identifier;
  if (!PyArg_ParseTuple(args, "OOOs", &path_arg, &owner_arg, &data_arg, &identifier)) {
    return nullptr;
  }
  if (!angelo_calling_now()) {
    refuse(GUARD, method);
    return nullptr;
  }
  const std::string path = text_of(path_arg);
  const PointerRNA *owner = pyrna_struct_as_ptr(owner_arg, RNA_ID);
  if (owner == nullptr) {
    return nullptr;
  }
  const PointerRNA *data = pyrna_struct_as_ptr(data_arg, RNA_AnyType);
  if (data == nullptr) {
    return nullptr;
  }
  if (owner->data == nullptr || data->data == nullptr || data->owner_id != owner->data) {
    PyErr_Format(PyExc_ValueError, "%s: expected RNA data belonging to the given Blender ID", method);
    return nullptr;
  }
  return PyBool_FromLong(!path.empty() &&
                         allowed(path.c_str(),
                                 static_cast<const ID *>(owner->data),
                                 data->data,
                                 identifier,
                                 0 /* Steered by no chat. */));
}

}  // namespace

std::string person_document_filepath()
{
  std::lock_guard<std::mutex> guard(document_lock);
  return person_document_file;
}

bool document_replaced_by_agent()
{
  std::lock_guard<std::mutex> guard(document_lock);
  return agent_replaced_document;
}

PyObject *guard_output_allowed_for(PyObject * /*self*/, PyObject *args)
{
  return writer_allowed_for(args, "output_allowed_for", BPY_angelo_guard_output_allowed);
}

PyObject *guard_folder_allowed_for(PyObject * /*self*/, PyObject *args)
{
  return writer_allowed_for(args, "folder_allowed_for", BPY_angelo_guard_folder_allowed);
}

/** `make_dir_beside(anchor, name, mode=0o700)`: the folder `name` (one or more fixed parts) below `anchor`, made by C
 * part by part following no link, or an existing real one no script made, recorded as Angelo's. The anchor must be
 * one C accepts: the open document's folder (or a folder in it), a folder holding a file the person named for the
 * session, or one Angelo may write. Its path, or None. */
PyObject *guard_make_dir_beside(PyObject * /*self*/, PyObject *args)
{
  PyObject *anchor_arg, *name_arg;
  int mode = 0700;
  if (!PyArg_ParseTuple(args, "OO|i:make_dir_beside", &anchor_arg, &name_arg, &mode)) {
    return nullptr;
  }
  if (!angelo_calling_now()) {
    refuse(GUARD, "make_dir_beside");
    return nullptr;
  }
  const std::string anchor = text_of(anchor_arg), name = text_of(name_arg);
  std::vector<std::string> parts;
  if (anchor.empty() || !split_parts(name, parts)) {
    Py_RETURN_NONE;
  }
  const std::string key = write_key(anchor, true);
  const vouches::Facts facts = vouches::facts_of(write_plain(anchor));
  if (key.empty() || !facts.directory || facts.link || write_link_at(write_plain(anchor))) {
    Py_RETURN_NONE;
  }
  const std::string document = document_key();
  const bool accepted = (!document.empty() && (key == document || write_inside(key, document))) ||
                        (!too_wide(key) && vouches::file_named_in(key, true)) ||
                        may_write(key + SEP + parts.front());
  if (!accepted) {
    Py_RETURN_NONE;
  }
  const std::string made = make_below(key, parts, mode);
  if (made.empty()) {
    Py_RETURN_NONE;
  }
  return PyUnicode_DecodeFSDefault(made.c_str());
}

}  // namespace blender::angelo_guard

namespace blender {

using namespace angelo_guard;

void BPY_angelo_guard_connections_at_start()
{
  remote_connections_at_start();
}

void BPY_angelo_guard_connections_ready()
{
  remote_connections_ready();
}

void BPY_angelo_guard_document_settled()
{
  const std::string document_storage = global_blendfile_path();
  const char *document = document_storage.c_str();
  const std::string key = document_storage.empty() ? std::string() :
                                                     parent_key(write_key(document, false));
  /* The thread's confinement or an agent-opened modal: the window manager calls this with no GIL
   * held (startup's own load). */
  const bool scripts = confined_now() || WM_angelo_in_agent_modal();
  /* The person's document on a share: theirs, so it stays usable after scripts ran (remote.hh). Not while any
   * thread is confined: a script's queued open never counts. */
  if (document != nullptr && document[0] != '\0') {
    const bool person = !scripts && BLI_fileops_confine_open.load(std::memory_order_acquire) == 0 &&
                        !python_on_stack(); /* The person's own open only (head-10/11 re-read SHOULD). */
    note_person_document(document, person);
    if (!scripts && !key.empty()) {
      folders().register_git_roots({std::string(git_config::parent(document)), key});
    }
  }
  std::lock_guard<std::mutex> guard(document_lock);
  if (!scripts) {
    person_document = key; /* The person's own open or save (or Angelo's on their behalf, unconfined). */
    person_document_file = document != nullptr ? document : "";
    agent_replaced_document = false;
  }
  else {
    /* OP1-06: Whenever a script/agent modal opens or replaces the document (including from an
     * unsaved/File>New session where person_document was empty), clear the anchor and latch
     * agent_replaced_document so current_base_filepath() never falls back to G_MAIN. */
    if (key != person_document || person_document.empty()) {
      person_document.clear();
      person_document_file.clear();
      agent_replaced_document = true;
    }
  }
}

/* A write whose path a script set lands only where the script itself could have written (the review of 9533c52a698,
 * SHOULD-1; the break-it of 20b6e6f205f, MUST-2): never in a private folder (Angelo's state, a fixed folder kept for
 * Angelo's own writes, every chat's folder but the writing chat's own), a startup folder (the updates folder among
 * them), a tool-output folder (downloads) or a share. The writing chat is the one whose code began the write's job
 * (from any of its threads), or whose region runs here; the person's later write runs for none, so every chat's
 * folder is closed to it. */
static bool steered_refused(const std::string &plain, const int steering)
{
  if (steering == angelo_writers::NOT_STEERED) {
    return false;
  }
  /* A chat's own folder only when that chat alone set the path and writes now: chat A pointing B's data into B's
   * folder makes B's later render or save write there for A (the review of 84b94a1a65c, M1). */
  const int chat = chat_for_steered_write(steering, writing_chat());
  return folders().steered(plain, chat) != Refusal::None;
}

static bool writer_path_allowed(const char *path,
                                const ID *owner,
                                const void *data,
                                const char *prop,
                                const int steering,
                                const PathUse use,
                                const WriteIntent intent)
{
  if (path == nullptr || path[0] == '\0') {
    return false;
  }
  if (!write_confinement_active() && !current_write_pin()) {
    return true; /* No script region began in this process: no data is the script's. */
  }
  const std::string plain = write_plain(path);
  if (plain.empty() || write_link_at(plain)) {
    return false;
  }
  if (steered_refused(plain, steering)) {
    return false;
  }
  const std::string property = prop ? typed_tag(owner, data, prop) : std::string();
  return folders().judge(plain, true, -1, false, Change::Content, use, intent, &property) == Refusal::None;
}

bool BPY_angelo_guard_output_allowed(
    const char *path, const ID *owner, const void *data, const char *prop, const int steering)
{
  return writer_path_allowed(path, owner, data, prop, steering, PathUse::WriterFile, WriteIntent::NonExecutable);
}

static bool folder_allowed_impl(const char *dir,
                                const ID *owner,
                                const void *data,
                                const char *prop,
                                const int steering,
                                const bool /*create*/)
{
  return writer_path_allowed(dir, owner, data, prop, steering, PathUse::WriterFolder, WriteIntent::Directory);
}

bool BPY_angelo_guard_folder_allowed(
    const char *dir, const ID *owner, const void *data, const char *prop, const int steering)
{
  return folder_allowed_impl(dir, owner, data, prop, steering, true);
}

bool BPY_angelo_guard_folder_check(
    const char *dir, const ID *owner, const void *data, const char *prop, const int steering)
{
  return folder_allowed_impl(dir, owner, data, prop, steering, false);
}

}  // namespace blender
