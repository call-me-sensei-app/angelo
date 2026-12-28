/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <Python.h>

#include <atomic>
#include <cstddef>
#include <cstdlib>
#include <initializer_list>
#include <string>

#ifndef _WIN32
#  include <climits>
#endif

#include "BKE_appdir.hh"
#include "BKE_main.hh"

#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "DNA_ID.h"

#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_winpath.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"

namespace blender::angelo_guard {

using writable::any_region;
using writable::key_of;
using writable::names_a_parent;
using writable::names_a_stream;
using writable::normalized;

/** The tag a typed path is kept under: the property `identifier` of the data at `data` (the interface's edit and
 * Python's set name it the same way, and so does a writer that reads that property), keyed by its data-block's
 * session id: a data-block freed and another made at the same address never inherits what was typed in the first
 * (the re-read of 9dcfb883ebb, NIT). Data in no data-block: by its address. */
std::string typed_tag(const ID *owner, const void *data, const char *identifier)
{
  char tag[64 + 128];
  if (owner != nullptr) {
    SNPRINTF(tag, "id%u:%p/%s", owner->session_uid, data, identifier ? identifier : "");
  }
  else {
    SNPRINTF(tag, "%p/%s", data, identifier ? identifier : "");
  }
  return tag;
}

/** A path the person named: `folder` only for one call (`persist` false) or a pick, never for the session. */
static bool name(const std::string &spelled,
                 bool folder,
                 bool recursive,
                 vouches::Scope scope,
                 const std::string &tag,
                 bool changed = false,
                 const std::string &previous_key = {},
                 const std::string &previous_setting = {},
                 const std::string &previous_document = {})
{
  const std::string path = windows_plain(spelled);
  if (path.empty()) {
    return false;
  }
  if (names_a_parent(path) || names_a_stream(path)) {
    return false;
  }
  const std::string key = key_of(path, folder);
  if (key.empty() || write_link_at(path) || reparse_in_any_component(path) || (folder && too_wide(key))) {
    return false;
  }
  const bool typed = scope == vouches::Scope::Typed;
  return vouches::add(key,
                      vouches::facts_of(path),
                      folder,
                      recursive,
                      scope,
                      tag,
                      typed ? path : std::string(),
                      typed && path.find('{') != std::string::npos ?
                          global_blendfile_path() : std::string(),
                      changed,
                      previous_key,
                      previous_setting,
                      previous_document);
}

bool vouch_program(const std::string &spelled)
{
  const std::string path = windows_plain(spelled);
  if (path.empty() || names_a_parent(path) || names_a_stream(path)) {
    return false;
  }
  const std::string key = key_of(path, false);
  if (key.empty() || write_link_at(path) || reparse_in_any_component(path)) {
    return false;
  }
  return vouches::add_program(key, vouches::facts_of(path), any_region.load(std::memory_order_relaxed));
}

bool vouch(const std::string &path, bool folder, bool persist)
{
  if (folder && persist) {
    return false; /* A folder is never named for the session (the review of piece 10, ruling 1). */
  }
  return name(path, folder, true, persist ? vouches::Scope::Session : vouches::Scope::Call, "");
}

/** The file a program's path names: normalized, its links resolved, the last one included (realpath; Windows:
 * `followed_path`), as `vouch_program` recorded it. Windows judged the link itself before 2.0.1, so a program
 * started through a link was refused after any script unless the link's folder was on PATH (failing closed: the
 * change record, `Folders::agent_made`, follows links on every system). */
static std::string resolved_program(const std::string &path)
{
  std::string resolved = normalized(path);
#ifdef _WIN32
  const std::string followed = followed_path(resolved);
  if (!followed.empty()) {
    resolved = normalized(followed);
  }
#else
  char real[PATH_MAX];
  if (realpath(resolved.c_str(), real) != nullptr) {
    resolved = real;
  }
#endif
  return resolved;
}

/** Whether the program `path` resolves to was recorded to run and has changed on disk since (an update in place, or
 * a rewrite): what a refused start says, and why only a restart of Angelo starts it (the re-review of 4be92cfb84f,
 * S-2). */
static bool program_changed(const std::string &spelled)
{
  const std::string path = windows_plain(spelled);
  if (path.empty() || names_a_stream(path)) {
    return false;
  }
  const std::string resolved = resolved_program(path);
  return vouches::program_changed(key_of(resolved, false), vouches::facts_of(resolved));
}

/** Whether Angelo's own code may start the program `path` names, a path from Python state: never one a script wrote,
 * moved or linked (C's change record: a program planted in a folder on PATH included); else one inside an installed
 * folder, a file the person named, or one in a folder on PATH (the environment, which no script changes). Before
 * any region, and without confinement, any. */
bool may_run(const std::string &spelled)
{
  const std::string path = windows_plain(spelled);
  if (folders().private_roots.size() == 0 || !any_region.load(std::memory_order_relaxed)) {
    return true;
  }
  if (path.empty() || names_a_stream(path)) {
    return false; /* A stream hides another file's data behind a program's name (the re-read of piece 10, NIT). */
  }
  const std::string resolved = resolved_program(path);
  if (folders().agent_made(path) || folders().agent_made(resolved)) {
    return false;
  }
  if (folders().trusted(resolved)) {
    return true;
  }
  const std::string self = resolved_program(BKE_appdir_program_path()); /* This app's own binary (its children). */
  if (BLI_path_cmp(self.c_str(), resolved.c_str()) == 0) {
    return true;
  }
  const std::string key = key_of(resolved, false);
  if (vouches::program_named(key, vouches::facts_of(resolved))) {
    return true;
  }
  const char *search = std::getenv("PATH");
  if (search == nullptr) {
    return false;
  }
#ifdef _WIN32
  const char list_sep = ';';
#else
  const char list_sep = ':';
#endif
  const size_t cut = key.find_last_of(SEP);
  const std::string parent = cut == std::string::npos ? std::string() : key.substr(0, cut);
  std::string folder;
  for (const char *c = search;; c++) {
    if (*c == list_sep || *c == '\0') {
      if (!folder.empty() && !parent.empty() && key_of(folder, true) == parent) {
        return true;
      }
      folder.clear();
      if (*c == '\0') {
        break;
      }
    }
    else {
      folder += *c;
    }
  }
  return false;
}

PyObject *writable::guard_may_run(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(may_run(path));
}

PyObject *writable::guard_program_changed(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(program_changed(path));
}

PyObject *writable::guard_vouch_path(PyObject * /*self*/, PyObject *args)
{
  PyObject *arg;
  int folder = 0, persist = 1;
  if (!PyArg_ParseTuple(args, "O|pp:vouch_path", &arg, &folder, &persist)) {
    return nullptr;
  }
  if (!angelo_calling()) {
    refuse(GUARD, "vouch_path"); /* What Angelo may write is never a script's to widen. */
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(vouch(path, folder != 0, persist != 0));
}

PyObject *writable::guard_vouch_program(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "vouch_program"); /* What Angelo may start is never a script's to widen. */
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(vouch_program(path));
}

PyObject *writable::guard_unvouch_path(PyObject * /*self*/, PyObject *args)
{
  PyObject *arg;
  int transient_only = 0;
  if (!PyArg_ParseTuple(args, "O|p:unvouch_path", &arg, &transient_only)) {
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_NONE;
  }
  for (const bool folder : {false, true}) { /* Narrowing: anyone may. */
    vouches::forget(key_of(path, folder), folder, transient_only != 0);
  }
  Py_RETURN_NONE;
}

/** Whether C's change record says a script made `plain` or any folder above it (a link it put on the way), never
 * counting a tool-output folder (`Folders::script_changed`): what a registration refuses. */
static bool script_changed_on_the_way(const std::string &plain)
{
  std::string current = plain;
  while (!current.empty()) {
    if (folders().script_changed(current)) {
      return true;
    }
    const size_t cut = current.find_last_of(SEP);
    if (cut == std::string::npos || cut == 0 || (cut == 2 && current[1] == ':')) {
      break;
    }
    current.resize(cut);
  }
  return false;
}

/** `register_writable(path)`: a folder of Blender's own or the environment's that Angelo writes into, named before
 * any script region began in the process (refused after: then a script could have chosen it). */
PyObject *writable::guard_register_writable(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "register_writable");
    return nullptr;
  }
  std::string path;
  if (any_region.load(std::memory_order_relaxed) || !text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  /* Never through a link an earlier session's script made on the way (C's change record outlives a restart): it
   * would move the registration to the link's target (as adopt_dir refuses; the break-it of bf9e33456ea, NIT-3).
   * The change record only: a tool-output folder (an unsaved document's downloads) is Angelo's tools' own. */
  if (script_changed_on_the_way(normalized(path)) || script_changed_on_the_way(key_of(path, true))) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(name(path, true, true, vouches::Scope::Root, ""));
}

/** `vouch_project_folder(path)`: human-configured project save folder (Preferences default or per-project
 * override). Accepted ONLY when Angelo itself calls AND either no script region has started yet (startup load)
 * OR the human just confirmed this exact folder in Blender's native File Browser (`Scope::Pick`). Refuses links,
 * reparse points, too-wide folders, and script-created paths on the way. */
PyObject *writable::guard_vouch_project_folder(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "vouch_project_folder");
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path) || names_a_parent(path) || names_a_stream(path)) {
    Py_RETURN_FALSE;
  }
  const std::string plain = windows_plain(path);
  const std::string key = key_of(plain, true);
  if (key.empty() || write_link_at(plain) || reparse_in_any_component(plain) || too_wide(key)) {
    Py_RETURN_FALSE;
  }
  if (script_changed_on_the_way(normalized(plain)) || script_changed_on_the_way(key)) {
    Py_RETURN_FALSE;
  }
  const bool startup = !any_region.load(std::memory_order_relaxed);
  if (!startup && !vouches::pick_matches(key)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(name(plain, true, true, vouches::Scope::Project, ""));
}

/** `unvouch_project_folder(path)`: clear a previously vouched human project save folder. */
PyObject *writable::guard_unvouch_project_folder(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "unvouch_project_folder");
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_NONE;
  }
  const std::string plain = windows_plain(path);
  vouches::forget_project(key_of(plain, true));
  Py_RETURN_NONE;
}

}  // namespace blender::angelo_guard

namespace blender {

void BPY_angelo_guard_note_picked(const char *path, bool folder)
{
  /* The window manager calls this for the person's confirm in a file browser an Angelo operator opened, and
   * `BPY_angelo_guard_picks_done` when that operator's execute returned. A script that drove the confirm itself
   * (`file.execute` while it runs) names nothing. */
  if (path == nullptr || path[0] == '\0' || angelo_guard::confined_now()) {
    return;
  }
  angelo_guard::name(path, folder, true, angelo_guard::vouches::Scope::Pick, "");
}

void BPY_angelo_guard_picks_done()
{
  angelo_guard::vouches::forget_scope(angelo_guard::vouches::Scope::Pick);
}

void BPY_angelo_guard_note_typed(const char *path,
                                 bool folder,
                                 const ID *owner,
                                 const void *data,
                                 const char *identifier,
                                 const char *previous,
                                 const Scene *scene,
                                 const bNode *node,
                                 bool supports_templates)
{
  /* The person typed `path` into a file or folder property (the interface's own edit, never Python): that file, or
   * files directly in that folder, until anything else sets the property (`BPY_angelo_guard_forget_typed`). */
  const std::string tag = angelo_guard::typed_tag(owner, data, identifier);
  if (path == nullptr || path[0] == '\0' || angelo_guard::confined_now()) {
    angelo_guard::vouches::forget_tag(tag);
    return;
  }
  const std::string blendfile_storage = angelo_guard::global_blendfile_path();
  const char *blendfile = blendfile_storage.c_str();
  char absolute[FILE_MAX];
  STRNCPY(absolute, path);
  BLI_path_abs(absolute, blendfile);
  BLI_path_abs_from_cwd(absolute, sizeof(absolute));
  bool changed = false;
  std::string previous_key;
  std::string previous_setting;
  std::string previous_document;
  if (previous != nullptr) {
    if (previous[0] == '\0') {
      changed = true;
    }
    else {
      const bool same_as_previous = angelo_guard::writable::same_typed_destination(
          path, previous, folder, blendfile, owner, scene, node, supports_templates);
      changed = !same_as_previous;
      if (same_as_previous) {
        char prev_abs[FILE_MAX];
        STRNCPY(prev_abs, previous);
        BLI_path_abs(prev_abs, blendfile);
        BLI_path_abs_from_cwd(prev_abs, sizeof(prev_abs));
        previous_setting = angelo_guard::windows_plain(prev_abs);
        if (!previous_setting.empty()) {
          previous_key = angelo_guard::writable::key_of(previous_setting, folder);
          previous_document = previous_setting.find('{') != std::string::npos ? blendfile : "";
        }
      }
    }
  }
  if (!angelo_guard::name(absolute,
                          folder,
                          false,
                          angelo_guard::vouches::Scope::Typed,
                          tag,
                          changed,
                          previous_key,
                          previous_setting,
                          previous_document))
  {
    angelo_guard::vouches::forget_tag(tag);
  }
}

void BPY_angelo_guard_forget_typed(const ID *owner, const void *data, const char *identifier)
{
  angelo_guard::vouches::forget_tag(angelo_guard::typed_tag(owner, data, identifier));
}

}  // namespace blender
