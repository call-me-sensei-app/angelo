/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's side of the gate at Blender's writers (`BLI_angelo_writers.hh`; doc/angelo/script_confinement.rst,
 * "Writers that read their path from data"; the re-read of f9f24cc6ffd, "the data decides, not the place").
 *
 * A writer declares the inputs its output path is built from (a property of data in a data-block) and asks before
 * each write. The write is judged when a confined script set one of those inputs, or its data-block was made,
 * appended or linked in a script region (`BPY_angelo_guard_script_setter`: no file system call), or when its
 * job began inside a script region (on a thread that ran agent code, or while a region ran: the region count here).
 * A judged write must follow its inputs' provenance and the policy of the property the path is read from
 * (`BPY_angelo_guard_output_allowed`). Owned jobs must also name a root for writes inside any chat's folder.
 */

#include <Python.h>

#include <atomic>
#include <cstddef>
#include <cstring>
#include <map>
#include <mutex>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "BLI_angelo_writers.hh"
#include "BLI_function_ref.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_threads.hh"

#include "BLT_translation.hh"

#include "BKE_angelo_writer_inputs.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"

#include "DNA_ID.h"

#include "DEG_depsgraph_query.hh"

#include "RNA_access.hh"

#include "WM_api.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_winpath.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender {

namespace {

#ifdef _WIN32
const char SEP = '\\';
#else
const char SEP = '/';
#endif

std::atomic<int> regions_running{0};

/* The folders and files Angelo's own writers named (`angelo_writes(root, ...)`), as keys (`write_key`): add-only, so
 * a job keeps its handle (index + 1) for its life on any thread. The same set is one handle. "Own" is the roots, never
 * the scope: a job begun inside one (a render, a bake check's full render) also evaluates data a script set (a fluid
 * cache folder, a File Output node), and those writes are judged as any job's (the review of 4ee4a24bf03, S1). */
std::mutex roots_lock;
std::vector<std::vector<std::string>> root_sets;
std::map<std::string, int> root_handles;

int intern_roots(std::vector<std::string> keys)
{
  std::string joined;
  for (const std::string &key : keys) {
    joined += key;
    joined += '\n';
  }
  std::lock_guard<std::mutex> guard(roots_lock);
  const auto found = root_handles.find(joined);
  if (found != root_handles.end()) {
    return found->second;
  }
  root_sets.push_back(std::move(keys));
  const int handle = int(root_sets.size());
  root_handles.emplace(joined, handle);
  return handle;
}

bool key_under(const std::string &key, const std::string &root)
{
  if (key == root) {
    return true;
  }
  if (root.empty() || key.size() <= root.size() || key.compare(0, root.size(), root) != 0) {
    return false;
  }
  return root.back() == SEP || key[root.size()] == SEP;
}

/** Whether `path` is one Angelo's code named for the writer `handle` stands for: under (or at) one of its roots. */
bool roots_cover(const int handle, const char *path)
{
  if (handle <= 0 || path == nullptr || path[0] == '\0') {
    return false;
  }
  const std::string key = angelo_guard::write_key(path, false);
  if (key.empty()) {
    return false; /* Can't be answered: not Angelo's. */
  }
  std::lock_guard<std::mutex> guard(roots_lock);
  if (size_t(handle) > root_sets.size()) {
    return false;
  }
  for (const std::string &root : root_sets[handle - 1]) {
    if (key_under(key, root)) {
      return true;
    }
  }
  return false;
}

/* This thread's `angelo_writes` scopes, innermost last (never entered on a confined thread: Angelo's code a script
 * calls writes as the script). */
thread_local std::vector<int> own_scopes;

int writers_own()
{
  return own_scopes.empty() || angelo_guard::confined_now() ? 0 : own_scopes.back();
}

/** The roots of the Angelo writer this write belongs to: its job's (begun in an `angelo_writes` scope), or (no job)
 * this thread's scope now; 0 for none. */
int own_roots()
{
  const angelo_writers::Job *job = angelo_writers::current_job();
  return job != nullptr ? job->own : writers_own();
}

/** The chat whose agent code runs on this thread now, when every agent frame here is that chat's (`code_run_chat`):
 * the job a writer starts here keeps it. */
int writers_chat()
{
  return angelo_guard::confined_now() ? angelo_guard::code_run_chat() : 0;
}

int writers_regions()
{
  return regions_running.load(std::memory_order_seq_cst);
}

bool writers_inside()
{
  return angelo_guard::confined_now();
}

/** The data-block a writer names, as a script set it: the original (writers on evaluated copies, a bake's
 * modifiers, a render's compositor, name the copy, which has its own session uid). */
const ID *original_of(const void *owner)
{
  return owner ? DEG_get_original_id(static_cast<const ID *>(owner)) : nullptr;
}

/** Whether the RNA type `type` has the property `prop` (its own or a base type's): a writer's declared input names
 * something a set can tag. Answered once per pair (types are registered at startup; the cache keeps the answer). */
bool declared_input_known(const char *type, const char *prop)
{
  static std::mutex lock;
  static std::unordered_map<std::string, bool> known;
  const std::string pair = std::string(type) + "." + prop;
  std::lock_guard<std::mutex> guard(lock);
  const auto found = known.find(pair);
  if (found != known.end()) {
    return found->second;
  }
  StructRNA *srna = RNA_struct_find(type);
  const bool exists = srna != nullptr && RNA_struct_type_find_property(srna, prop) != nullptr;
  if (!exists) {
    fprintf(stderr, "Angelo: a writer's input %s names no RNA property: every write built from it is judged\n",
            pair.c_str());
  }
  known.emplace(pair, exists);
  return exists;
}

int writers_input_setter(const angelo_writers::Input &input, FunctionRef<const void *()> original_data)
{
  const char *type = input.type;
  const char *prop = input.prop;
  if ((type == nullptr) != (prop == nullptr) || (type != nullptr && !declared_input_known(type, prop)) ||
      input.property == angelo_writers::Property::UnknownPath)
  {
    return angelo_writers::INVALID_INPUT; /* A wrong declaration always requires a judgement. */
  }
  return BPY_angelo_guard_script_setter(original_of(input.owner), input, original_data);
}

/** An Angelo job's output in a chat folder requires a root named by Angelo's own code, even on untagged data. */
bool unsteered_owned_job_allowed(const char *path, const int own)
{
  return roots_cover(own, path) ||
         !angelo_guard::folders().in_chat_folders(angelo_guard::write_plain(path));
}

angelo_guard::WritePin writer_write_pin()
{
  const angelo_writers::Job *job = angelo_writers::current_job();
  if (job != nullptr) {
    if (auto pin = angelo_guard::job_write_pin(job->pin_owner ? job->pin_owner : job)) {
      return pin;
    }
  }
  return angelo_guard::current_write_pin();
}

/** A writer with no confined run behind it (no pin, or a person-started job's frozen pin, on an
 * unconfined thread) works for the person: judged against every chat's work folders (PersonWriterScope).
 * A confined thread without a pin keeps the shared ones only. */
bool for_the_person(const angelo_guard::WritePin &pin)
{
  return !angelo_guard::confined_now() && (!pin || pin->person_job);
}

bool can_use_confirmation()
{
  const angelo_writers::Job *job = angelo_writers::current_job();
  return (job == nullptr || (job->begun && !job->inside)) && !angelo_guard::confined_now() &&
         !WM_angelo_in_agent_modal();
}

enum class DerivedStatus { Ineligible, Eligible, Confirmed };

bool typed_setting_can_be_noted(const std::string &spelling, const bool folder_setting)
{
  using namespace angelo_guard;
  if (spelling.empty() || writable::names_a_parent(spelling) || writable::names_a_stream(spelling)) {
    return false;
  }
  const std::string setting_key = write_key(spelling, folder_setting);
  return !setting_key.empty() && !write_link_at(spelling) && !reparse_in_any_component(spelling) &&
         (!folder_setting || !too_wide(setting_key));
}

DerivedStatus derived_output_status(const char *path,
                                    const angelo_writers::Input &tag,
                                    const bool folder,
                                    const angelo_writers::DerivedPath &derived)
{
  using namespace angelo_guard;
  if (!tag.owner || !tag.data || !derived.setting || !derived.setting[0] || derived.anchor.empty()) {
    return DerivedStatus::Ineligible;
  }

  char anchor[FILE_MAX];
  if (derived.anchor.size() >= sizeof(anchor)) {
    return DerivedStatus::Ineligible;
  }
  std::memcpy(anchor, derived.anchor.data(), derived.anchor.size());
  anchor[derived.anchor.size()] = '\0';
  const std::string document_storage = global_blendfile_path();
  BLI_path_abs(anchor, document_storage.c_str());
  BLI_path_abs_from_cwd(anchor, sizeof(anchor));
  if (!derived.directory && !BLI_path_slash_is_native_compat(derived.anchor.back())) {
    BLI_path_parent_dir(anchor);
  }
  if (anchor[0] == '\0' || write_link_at(anchor)) {
    return DerivedStatus::Ineligible;
  }
  char target[FILE_MAX];
  STRNCPY(target, path);
  BLI_path_abs_from_cwd(target, sizeof(target));
  char relative[FILE_MAX];
  if (!BLI_path_relative_to(target, anchor, false, relative, sizeof(relative)) ||
      (!derived.directory && relative[0] && BLI_path_slash_find(relative)))
  {
    return DerivedStatus::Ineligible;
  }
  const std::string plain = write_plain(path);
  const std::string root = write_key(anchor, true);
  if (root.empty() || (derived.directory && too_wide(root)) || folders().in_chat_folders(plain) ||
      (derived.confirmed_by_operator && folders().steered(plain, 0) != Refusal::None))
  {
    return DerivedStatus::Ineligible;
  }
  char expected[FILE_MAX];
  if (relative[0]) {
    BLI_path_join(expected, sizeof(expected), root.c_str(), relative);
  }
  else {
    STRNCPY(expected, root.c_str());
  }
  const std::string target_key = write_key(plain, folder);
  /* A link or a junction below the writer's anchor cannot redirect the confirmation. */
  if (target_key.empty() || key(expected) != key(target_key) || !may_write_confirmed_output(plain)) {
    return DerivedStatus::Ineligible;
  }

  if (derived.confirmed_by_operator && !python_on_stack()) {
    return DerivedStatus::Confirmed;
  }
  const std::string document = global_blendfile_path();
  char setting[FILE_MAX];
  STRNCPY(setting, derived.setting);
  BLI_path_abs(setting, document.c_str());
  BLI_path_abs_from_cwd(setting, sizeof(setting));
  const bool folder_setting = tag.property != angelo_writers::Property::RenderSettings_filepath &&
                              tag.property != angelo_writers::Property::BakeSettings_filepath;
  const std::string spelling = write_plain(setting);
  const bool require_change = tag.property == angelo_writers::Property::RenderSettings_filepath ||
                              tag.property == angelo_writers::Property::CompositorNodeOutputFile_directory ||
                              tag.property == angelo_writers::Property::BakeSettings_filepath ||
                              tag.property == angelo_writers::Property::DynamicPaintSurface_image_output_path ||
                              tag.property == angelo_writers::Property::NodesModifier_bake_directory ||
                              tag.property == angelo_writers::Property::NodesModifierBake_directory;
  if (!derived.confirmed_by_operator &&
      vouches::matches_typed_value(write_key(spelling, folder_setting),
                                   typed_tag(original_of(tag.owner), tag.data, tag.prop),
                                   spelling,
                                   spelling.find('{') == std::string::npos ? std::string() : document,
                                   require_change))
  {
    return DerivedStatus::Confirmed;
  }
  return typed_setting_can_be_noted(spelling, folder_setting) ? DerivedStatus::Eligible :
                                                                DerivedStatus::Ineligible;
}

bool legacy_setting_can_cover(const char *path, const angelo_writers::Input &tag, const bool folder)
{
  using namespace angelo_guard;
  StructRNA *type = tag.type && tag.data ? RNA_struct_find(tag.type) : nullptr;
  PropertyRNA *prop = type ? RNA_struct_type_find_property(type, tag.prop) : nullptr;
  if (!prop || RNA_property_type(prop) != PROP_STRING) {
    return false;
  }
  const PropertySubType subtype = RNA_property_subtype(prop);
  if (subtype != PROP_FILEPATH && subtype != PROP_DIRPATH) {
    return false;
  }
  PointerRNA ptr(const_cast<ID *>(original_of(tag.owner)), type, const_cast<void *>(tag.data));
  const std::string value = RNA_property_string_get(&ptr, prop);
  if (value.empty() || value.size() >= FILE_MAX) {
    return false;
  }
  char setting[FILE_MAX];
  STRNCPY(setting, value.c_str());
  const std::string document = global_blendfile_path();
  BLI_path_abs(setting, document.c_str());
  BLI_path_abs_from_cwd(setting, sizeof(setting));
  const bool directory = subtype == PROP_DIRPATH;
  const std::string spelling = write_plain(setting);
  if (!typed_setting_can_be_noted(spelling, directory)) {
    return false;
  }
  return vouches::typed_path_covers(write_key(path, folder), write_key(spelling, directory), directory);
}

angelo_writers::PathAccess writers_path_access(const char *path,
                                                const angelo_writers::Input &tag,
                                                int steering,
                                                const bool folder,
                                                const angelo_writers::DerivedPath *derived,
                                                const bool create)
{
  using namespace angelo_writers;
  const int own = own_roots();
  if (own > 0) {
    if (roots_cover(own, path)) {
      const std::string plain = angelo_guard::write_plain(path);
      if (!angelo_guard::confined_now() && !plain.empty() &&
          !angelo_guard::write_link_at(plain) && angelo_guard::may_write_for(plain, nullptr, true))
      {
        return PathAccess::Allowed;
      }
      steering = angelo_writers::NOT_STEERED;
    }
    else if (angelo_guard::folders().in_chat_folders(angelo_guard::write_plain(path))) {
      return PathAccess::OwnedJob;
    }
  }
  const bool can_confirm = can_use_confirmation();
  const bool uses_derivation = tag.property == Property::RenderSettings_filepath ||
                               tag.property == Property::CompositorNodeOutputFile_directory ||
                               tag.property == Property::BakeSettings_filepath ||
                               tag.property == Property::DynamicPaintSurface_image_output_path ||
                               tag.property == Property::NodesModifier_bake_directory ||
                               tag.property == Property::NodesModifierBake_directory;
  /* An agent-chosen render path, File Output folder or bake folder is never confirmed (typed, picked, or the person's
   * own Bake or Delete): it is refused until the person sets another value (whose history holds no agent vote), as in
   * R12. A genuinely new native value with no agent vote on the property itself remains confirmable even when the
   * owner was script-originated or a refinement (such as format) steered the combined writer check. */
  const bool is_unconfirmable_property =
      tag.property == Property::RenderSettings_filepath ||
      tag.property == Property::CompositorNodeOutputFile_directory ||
      tag.property == Property::BakeSettings_filepath ||
      tag.property == Property::DynamicPaintSurface_image_output_path ||
      tag.property == Property::NodesModifier_bake_directory ||
      tag.property == Property::NodesModifierBake_directory;
  const bool agent_choice_unconfirmable =
      steering != angelo_writers::NOT_STEERED && is_unconfirmable_property &&
      BPY_angelo_guard_current_value_is_agent_chosen(original_of(tag.owner), tag);
  const bool check_derived = uses_derivation && derived && own == 0 && can_confirm && !agent_choice_unconfirmable;
  const bool may_be_confirmed =
      check_derived &&
      ((derived->confirmed_by_operator && !angelo_guard::python_on_stack()) ||
       (tag.owner && tag.data && angelo_guard::vouches::has_any_typed()));
  DerivedStatus derived_status = DerivedStatus::Ineligible;
  bool derived_checked = false;
  if (may_be_confirmed) {
    derived_status = derived_output_status(path, tag, folder, *derived);
    derived_checked = true;
    if (derived_status == DerivedStatus::Confirmed) {
      return PathAccess::Allowed;
    }
  }
  const auto allowed = !folder ? BPY_angelo_guard_output_allowed :
                       create  ? BPY_angelo_guard_folder_allowed :
                                 BPY_angelo_guard_folder_check;
  {
    angelo_guard::WritePin pin = writer_write_pin();
    if (!angelo_guard::confined_now() && BLI_thread_is_main() && (!pin || !pin->job_scoped)) {
      angelo_guard::refresh_live_write_roots();
    }
    const angelo_guard::PersonWriterScope person(for_the_person(pin));
    const angelo_guard::WritePinScope scope(std::move(pin));
    if (allowed(path, original_of(tag.owner), tag.data, !uses_derivation && can_confirm ? tag.prop : nullptr, steering)) {
      return PathAccess::Allowed;
    }
  }
  if (!can_confirm) {
    return PathAccess::Unconfirmable;
  }
  if (check_derived && !derived_checked) {
    derived_status = derived_output_status(path, tag, folder, *derived);
    if (derived_status == DerivedStatus::Confirmed) {
      return PathAccess::Allowed;
    }
  }
  const std::string plain = angelo_guard::write_plain(path);
  if (!angelo_guard::write_key(plain, folder).empty() && angelo_guard::folders().in_chat_folders(plain)) {
    return PathAccess::ChatWorkspace;
  }
  if (!tag.owner ||
      (uses_derivation && (is_unconfirmable_property || derived_status != DerivedStatus::Eligible)) ||
      (!uses_derivation && steering > 0 && !legacy_setting_can_cover(path, tag, folder)))
  {
    return PathAccess::Unconfirmable;
  }
  return PathAccess::Refused;
}

void writers_report_refusal(const char *message, const char *path)
{
  BKE_angelo_report_write_error(message, path, [](const char *shown, const char *english) {
    WM_global_report_translated(RPT_ERROR, shown, english);
  });
}

}  // namespace

namespace angelo_guard {

int writing_chat()
{
  const angelo_writers::Job *job = angelo_writers::current_job();
  return job != nullptr ? job->chat : writers_chat();
}

void writers_region_entered()
{
  regions_running.fetch_add(1, std::memory_order_seq_cst);
}

void writers_region_left()
{
  finish_pending_writer_store();
  regions_running.fetch_sub(1, std::memory_order_seq_cst);
}

/** `writers_stubbed() -> bool`: whether this build carries stand-ins for the v200 lane's judgement (the suites leave
 * the checks that need it). */
static PyObject *guard_writers_stubbed(PyObject * /*self*/, PyObject * /*args*/)
{
#ifdef WRITERS_V200_STUBS
  Py_RETURN_TRUE;
#else
  Py_RETURN_FALSE;
#endif
}

/** `angelo_writes_enter(roots) -> bool` / `angelo_writes_leave()`: Angelo's own writer runs on this thread between
 * them, on the folders and files `roots` names (a tuple of absolute paths, at least one: owned_paths.angelo_writes).
 * A confined caller, or roots that can't be answered, get False and no scope: Angelo's code a script calls writes as
 * the script. */
static PyObject *guard_angelo_writes_enter(PyObject * /*self*/, PyObject *roots)
{
  if (!PyTuple_Check(roots) || PyTuple_GET_SIZE(roots) == 0) {
    PyErr_SetString(PyExc_TypeError, "angelo_writes_enter(roots): a tuple of the paths Angelo's code names");
    return nullptr;
  }
  if (confined_now()) {
    Py_RETURN_FALSE;
  }
  std::vector<std::string> keys;
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(roots); i++) {
    PyObject *item = PyTuple_GET_ITEM(roots, i);
    const char *text = PyUnicode_Check(item) ? PyUnicode_AsUTF8(item) : nullptr;
    if (text == nullptr) {
      PyErr_SetString(PyExc_TypeError, "angelo_writes_enter(roots): every root is a str");
      return nullptr;
    }
    const std::string key = write_key(text, true);
    if (key.empty()) {
      Py_RETURN_FALSE; /* Can't be answered: the writer writes as any job. */
    }
    keys.push_back(key);
  }
  own_scopes.push_back(intern_roots(std::move(keys)));
  Py_RETURN_TRUE;
}

static PyObject *guard_angelo_writes_leave(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!confined_now() && !own_scopes.empty()) {
    own_scopes.pop_back();
  }
  Py_RETURN_NONE;
}

/** `late_order()`: Angelo's own writes are judged from now on as once a script region began
 * (script_confinement_blender.late_order_for_qa). Only stricter: a registration after it is refused, nothing opens. */
static PyObject *guard_late_order(PyObject * /*self*/, PyObject * /*args*/)
{
  writable_region_began();
  Py_RETURN_NONE;
}

/** `changes_unreadable() -> bool`: why a registration was refused when every one is (the record fails closed). */
static PyObject *guard_changes_unreadable(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(changes_unreadable());
}

PyMethodDef writers_methods[] = {
    {"angelo_writes_enter", guard_angelo_writes_enter, METH_O,
     "angelo_writes_enter(roots) -> bool: Angelo's own writer runs on this thread on the paths roots names, until "
     "angelo_writes_leave()."},
    {"angelo_writes_leave", guard_angelo_writes_leave, METH_NOARGS,
     "angelo_writes_leave(): ends the scope angelo_writes_enter() began."},
    {"late_order", guard_late_order, METH_NOARGS,
     "late_order(): from now on this process answers as after a script region (a QA run's switch; stricter only)."},
    {"changes_unreadable", guard_changes_unreadable, METH_NOARGS,
     "changes_unreadable() -> bool: whether C's record of what scripts changed can't be read (all is refused)."},
    {"writers_stubbed", guard_writers_stubbed, METH_NOARGS,
     "writers_stubbed() -> bool: whether the writers' judgement is this branch's stand-in (v200's pending)."},
    {"workspace_keep_alias", guard_workspace_keep_alias, METH_O,
     "workspace_keep_alias(root) -> str: the registered workspace spelling."},
    {"workspace_dependency_is_remote", guard_workspace_dependency_is_remote, METH_O,
     "workspace_dependency_is_remote(path) -> bool: whether retention should skip resolving the name."},
    {nullptr, nullptr, 0, nullptr},
};

void writers_install()
{
  static const char *const workspace_refusal = N_(
      "This output is in an agent's chat workspace. Choose a destination outside chat workspaces.");
  static const angelo_writers::Gate gate = {writers_regions,
                                            writers_inside,
                                            writers_input_setter,
                                            writers_path_access,
                                            WRITE,
                                            writers_own,
                                            writers_chat,
                                            unsteered_owned_job_allowed,
                                            script_property_edit_begin,
                                            script_property_edit_end,
                                            WRITE_STEERED,
                                            writers_report_refusal,
                                            workspace_refusal};
  angelo_writers::gate_set(&gate);
}

}  // namespace angelo_guard

}  // namespace blender
