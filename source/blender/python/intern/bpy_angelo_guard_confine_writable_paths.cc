/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_confine_writable_intern.hh"

#include <cstddef>
#include <cstdlib>
#include <string>

#ifdef _WIN32
#  include <cctype>
#else
#  include <climits>
#endif

#include "BKE_blender_project.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_path_templates.hh"

#include "BLI_listbase_iterator.hh"
#include "BLI_path_utils.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"

#include "DNA_ID.h"
#include "DNA_node_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_winpath.hh"

namespace blender::angelo_guard {

using writable::key_of;

/** Windows: the one spelling C names and judges a path by (winpath.hh, `windows_plain`): `\\?\X` only when it is the
 * very file `X` names, never a device, NT, root-relative or drive-relative path (empty: refused). Elsewhere:
 * unchanged. */
std::string write_plain(const std::string &path)
{
  return windows_plain(path);
}

std::string writable::normalized(const std::string &path)
{
  char text[FILE_MAX];
  STRNCPY(text, path.c_str());
  if (!BLI_path_is_abs_from_cwd(text)) {
    BLI_path_abs_from_cwd(text, sizeof(text));
  }
  BLI_path_normalize_native(text);
  std::string key = text;
#ifdef _WIN32
  for (char &c : key) {
    c = (c == '/') ? '\\' : char(std::tolower((unsigned char)c));
  }
#endif
  while (key.size() > 1 && key.back() == SEP && !(key.size() == 3 && key[1] == ':')) {
    key.pop_back();
  }
  return key;
}

#ifndef _WIN32
/** `plain` with its longest existing ancestor resolved (links followed) and the rest appended as named. */
static std::string resolved_prefix(const std::string &plain)
{
  std::string head = plain, tail;
  for (int hops = 0; hops < 256; hops++) {
    char real[PATH_MAX];
    if (realpath(head.c_str(), real) != nullptr) {
      std::string key = real;
      if (!tail.empty()) {
        key += (key == "/" ? "" : "/") + tail;
      }
      return key;
    }
    const size_t slash = head.rfind('/');
    if (slash == std::string::npos || head == "/") {
      return "";
    }
    const std::string part = head.substr(slash + 1);
    tail = tail.empty() ? part : part + "/" + tail;
    head = slash == 0 ? "/" : head.substr(0, slash);
  }
  return "";
}
#endif

/** `path` with its folders resolved (links followed; a part not made yet kept as named) and its last part kept as
 * named, so a folder vouched for before it exists matches what is later written in it. Windows compares the
 * normalized path (its links: a residual the documentation lists). */
std::string writable::key_of(const std::string &path, bool folder)
{
  const std::string plain = normalized(path);
#ifdef _WIN32
  (void)folder;
  /* As the file system spells it, every junction and link above resolved (winpath.cc): a spelling is never trusted
   * to be the place (the review of piece 10, ruling 4). Empty: it can't be answered, and the caller refuses. */
  std::string real = final_path(plain);
  for (char &c : real) {
    c = (c == '/') ? '\\' : char(std::tolower((unsigned char)c));
  }
  while (real.size() > 3 && real.back() == '\\') {
    real.pop_back();
  }
  return real;
#else
  if (folder) {
    return resolved_prefix(plain);
  }
  const size_t slash = plain.rfind('/');
  if (slash == std::string::npos) {
    return "";
  }
  const std::string parent = resolved_prefix(slash == 0 ? "/" : plain.substr(0, slash));
  if (parent.empty()) {
    return "";
  }
  return parent + (parent == "/" ? "" : "/") + plain.substr(slash + 1);
#endif
}

bool write_link_at(const std::string &path)
{
  return last_component_links(path, -1); /* A symbolic link; on Windows any name surrogate (a junction). */
}

bool write_inside(const std::string &key, const std::string &folder)
{
  return key.size() > folder.size() && key.compare(0, folder.size(), folder) == 0 &&
         (key[folder.size()] == SEP || folder.back() == SEP);
}

std::string write_key(const std::string &path, const bool folder)
{
  const std::string plain = write_plain(path);
  return plain.empty() ? std::string() : key_of(plain, folder);
}

std::string global_blendfile_path()
{
  char document[FILE_MAX];
  if (!BKE_main_blendfile_path_from_global_copy(document, sizeof(document))) {
    return {};
  }
  return document;
}

/** Whether the resolved `key` is, or lies in, the open document's folder (Blender's own path for the open file). */
bool write_in_document_folder(const std::string &key)
{
  const std::string document = global_blendfile_path();
  if (document.empty()) {
    return false;
  }
  const std::string folder = key_of(document, false);
  const size_t cut = folder.find_last_of(SEP);
  if (cut == std::string::npos) {
    return false;
  }
  const std::string parent = cut == 0 ? std::string(1, SEP) : folder.substr(0, cut);
  return key == parent || write_inside(key, parent);
}

/** Windows: whether `path` names an NTFS stream (`name:stream`, a colon past the drive's): another file's data hidden
 * at a name that looks like one the person gave (the re-review of piece 10, NIT). Elsewhere a colon is a name's. */
bool writable::names_a_stream(const std::string &path)
{
#ifdef _WIN32
  const size_t from = (path.size() > 1 && path[1] == ':') ? 2 : 0;
  return path.find(':', from) != std::string::npos;
#else
  (void)path;
  return false;
#endif
}

/** Whether a folder is too wide to name whole: the file system's root or a top-level folder (`/Users`,
 * `C:\\Users`), or the person's home folder or one above it. */
bool too_wide(const std::string &key)
{
  size_t parts = 0;
  for (size_t i = 0; i < key.size(); i++) {
    if (key[i] == SEP && i + 1 < key.size()) {
      parts++;
    }
  }
#ifdef _WIN32
  const char *home_env = std::getenv("USERPROFILE");
#else
  const char *home_env = std::getenv("HOME");
#endif
  if (parts <= 1) { /* "/" or "/Users"; "c:\\" or "c:\\users". */
    return true;
  }
  if (home_env == nullptr || home_env[0] == '\0') {
    return false;
  }
  const std::string home = key_of(home_env, true);
  return !home.empty() && (key == home || write_inside(home, key));
}

/** Whether `path` names a parent folder (`..`) anywhere: one that came from Python state (a module value changed in
 * place, p10c-3-library) would otherwise be normalized onto a folder of the person's. */
bool writable::names_a_parent(const std::string &path)
{
  size_t start = 0;
  while (start <= path.size()) {
    size_t end = path.find_first_of("/\\", start);
    if (end == std::string::npos) {
      end = path.size();
    }
    if (path.compare(start, end - start, "..") == 0) {
      return true;
    }
    start = end + 1;
  }
  return false;
}

/** Whether a script made `plain` or any folder above it (C's change record holds the links it made too). */
bool write_script_made_on_the_way(const std::string &plain)
{
  std::string current = plain;
  while (!current.empty()) {
    if (folders().agent_made(current)) {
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

namespace {

bool same_plain_destination(const char *path,
                            const char *previous,
                            const bool folder,
                            const char *blendfile)
{
  char now_abs[FILE_MAX];
  STRNCPY(now_abs, path);
  BLI_path_abs(now_abs, blendfile);
  BLI_path_abs_from_cwd(now_abs, sizeof(now_abs));

  char prev_abs[FILE_MAX];
  STRNCPY(prev_abs, previous);
  BLI_path_abs(prev_abs, blendfile);
  BLI_path_abs_from_cwd(prev_abs, sizeof(prev_abs));

  const std::string now_plain = windows_plain(now_abs);
  const std::string prev_plain = windows_plain(prev_abs);
  if (now_plain.empty() || prev_plain.empty()) {
    return false;
  }
  if (now_plain == prev_plain) {
    return true;
  }
  /* For non-folder output patterns (such as RenderSettings.filepath), a trailing separator switches
   * between a filename prefix (`shots/take` -> `shots/take0001.png`) and a directory (`shots/take/`
   * -> `shots/take/0001.png`, image_format.cc). Preserve that distinction before normalizing keys. */
  const bool now_is_dir = BLI_path_slash_is_native_compat(now_plain.back());
  const bool prev_is_dir = BLI_path_slash_is_native_compat(prev_plain.back());
  if (!folder && now_is_dir != prev_is_dir) {
    return false;
  }
  const bool compare_as_folder = folder || now_is_dir;
  const std::string now_key = key_of(now_plain, compare_as_folder);
  const std::string prev_key = key_of(prev_plain, compare_as_folder);
  return !prev_key.empty() && now_key == prev_key;
}

bool expand_template_path(const char *raw,
                          const bke::path_templates::VariableMap &variables,
                          char *r_expanded,
                          const size_t r_expanded_size)
{
  BLI_strncpy(r_expanded, raw, r_expanded_size);
  if (!BKE_path_contains_template_syntax(raw)) {
    return true;
  }
  return BKE_path_apply_template(r_expanded, r_expanded_size, variables).is_empty();
}

bool same_expanded_destination(const char *path,
                               const char *previous,
                               const bool folder,
                               const char *blendfile,
                               const bke::path_templates::VariableMap &variables)
{
  char now_expanded[FILE_MAX];
  char prev_expanded[FILE_MAX];
  if (!expand_template_path(path, variables, now_expanded, sizeof(now_expanded)) ||
      !expand_template_path(previous, variables, prev_expanded, sizeof(prev_expanded)))
  {
    return false;
  }
  return same_plain_destination(now_expanded, prev_expanded, folder, blendfile);
}

bool same_render_scene_destination(const char *path,
                                   const char *previous,
                                   const bool folder,
                                   const char *blendfile,
                                   const bke::path_templates::VariableMap &base,
                                   const Scene &render_scene)
{
  bke::path_templates::VariableMap vars = base;
  BKE_add_template_variables_for_render_path(vars, render_scene);
  if (same_expanded_destination(path, previous, folder, blendfile, vars)) {
    return true;
  }
  for (const TimeMarker &marker : render_scene.markers) {
    if (marker.camera != nullptr) {
      bke::path_templates::VariableMap marker_vars = vars;
      marker_vars.remove("camera_name");
      marker_vars.add_string("camera_name", marker.camera->id.name + 2);
      if (same_expanded_destination(path, previous, folder, blendfile, marker_vars)) {
        return true;
      }
    }
  }
  return false;
}

bool node_tree_uses_target(const bNodeTree *root,
                           const bNodeTree *target,
                           Set<const bNodeTree *> &visited)
{
  if (root == nullptr || target == nullptr) {
    return false;
  }
  if (root == target ||
      (root->id.session_uid != 0 && root->id.session_uid == target->id.session_uid))
  {
    return true;
  }
  if (!visited.add(root)) {
    return false;
  }
  for (const bNode &n : root->nodes) {
    if (n.id != nullptr && GS(n.id->name) == ID_NT &&
        node_tree_uses_target(reinterpret_cast<const bNodeTree *>(n.id), target, visited))
    {
      return true;
    }
  }
  return false;
}

bool strips_can_execute_node_tree(const ListBaseT<Strip> &strips,
                                  const bNodeTree *target,
                                  Set<const bNodeTree *> &visited)
{
  for (const Strip &strip : strips) {
    for (const StripModifierData &smd : strip.modifiers) {
      if (smd.type == eSeqModifierType_Compositor) {
        const auto &cmd = reinterpret_cast<const SequencerCompositorModifierData &>(smd);
        if (node_tree_uses_target(cmd.node_group, target, visited)) {
          return true;
        }
      }
    }
    if (strips_can_execute_node_tree(strip.seqbase, target, visited)) {
      return true;
    }
  }
  return false;
}

bool scene_can_execute_node_tree(const Scene &scene, const bNodeTree *target)
{
  if (target == nullptr) {
    return false;
  }
  Set<const bNodeTree *> visited;
  for (const SceneCompositorEffect &effect : scene.compositor_effects) {
    if (node_tree_uses_target(effect.node_group, target, visited)) {
      return true;
    }
  }
  return scene.ed != nullptr && strips_can_execute_node_tree(scene.ed->seqbase, target, visited);
}

}  // namespace

bool writable::same_typed_destination(const char *path,
                                      const char *previous,
                                      const bool folder,
                                      const char *blendfile,
                                      const ID *owner,
                                      const Scene *scene,
                                      const bNode *node,
                                      const bool supports_templates)
{
  if (same_plain_destination(path, previous, folder, blendfile)) {
    return true;
  }
  if (!supports_templates ||
      (!BKE_path_contains_template_syntax(path) && !BKE_path_contains_template_syntax(previous)))
  {
    return false;
  }
  bke::path_templates::VariableMap base;
  if (G_MAIN != nullptr) {
    BKE_blender_project_read_callback(G_MAIN, [&](const bke::BlenderProject *project) {
      BKE_add_template_variables_general(base, owner, project);
    });
  }
  else {
    BKE_add_template_variables_general(base, owner, nullptr);
  }
  if (node != nullptr) {
    BKE_add_template_variables_for_node(base, *node);
  }
  if (owner != nullptr && GS(owner->name) == ID_SCE) {
    return same_render_scene_destination(
        path, previous, folder, blendfile, base, *reinterpret_cast<const Scene *>(owner));
  }
  if (node != nullptr || (owner != nullptr && GS(owner->name) == ID_NT)) {
    const bNodeTree *target_tree = (owner != nullptr && GS(owner->name) == ID_NT) ?
                                       reinterpret_cast<const bNodeTree *>(owner) :
                                       nullptr;
    bool any_executing_scene = false;
    auto check_scene = [&](const Scene &candidate) -> bool {
      if (target_tree != nullptr && !scene_can_execute_node_tree(candidate, target_tree)) {
        return false;
      }
      any_executing_scene = true;
      return same_render_scene_destination(path, previous, folder, blendfile, base, candidate);
    };
    if (scene != nullptr && check_scene(*scene)) {
      return true;
    }
    if (G_MAIN != nullptr) {
      for (const Scene &main_scene : G_MAIN->scenes) {
        if (&main_scene != scene && check_scene(main_scene)) {
          return true;
        }
      }
    }
    if (!any_executing_scene) {
      if (scene != nullptr) {
        return same_render_scene_destination(path, previous, folder, blendfile, base, *scene);
      }
      return same_expanded_destination(path, previous, folder, blendfile, base);
    }
    return false;
  }
  return same_expanded_destination(path, previous, folder, blendfile, base);
}

}  // namespace blender::angelo_guard
