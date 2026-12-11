/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstddef>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

/** Startup names Git and package managers consult, given a normalized path key. */
bool startup_name(std::string_view path);
std::string_view startup_leaf_key(std::string_view path);
bool hidden_write_path(std::string_view path);
bool protected_code_or_git_name(std::string_view name);
bool protected_write_name(std::string_view name);
bool native_loader_suffix(std::string_view name);
bool windows_command_suffix(std::string_view suffix);
void capture_startup_pathext();
void set_pathext_for_test(std::optional<std::string_view> pathext);

enum class SqliteUriStatus { Ok, Invalid, Vfs, RemoteAuthority, ProtectedRawLeaf };
/** Strictly RFC 3986 / SQLite parse and percent-decode a `file:` URI before path judgment. */
SqliteUriStatus parse_sqlite_file_uri(std::string_view uri, std::string &r_path);

/** Names Git may execute as hooks, also used by the configured hooks-directory holds. */
inline constexpr std::string_view git_hook_names[] = {
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
    "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge",
    "pre-push", "pre-receive", "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite", "sendemail-validate",
    "fsmonitor-watchman", "p4-changelist", "p4-prepare-changelist", "p4-post-changelist",
    "p4-pre-submit", "post-index-change",
};

/** One add_roots call. A boundary-only call can reuse the last discovery's alias observations. */
class StartupRegistration {
 public:
  struct Discovery;
  struct WalkStats {
    std::string root;
    size_t entries = 0;
    size_t file_probes = 0;
    bool cap_hit = false;
    bool direct_commands = false;
  };

  explicit StartupRegistration(const char *home = nullptr, Discovery *discovery = nullptr);
  void add_work_folder(const std::string &path);
  void add_active_project_key(const std::string &folder);
  void add_declared_command(const std::string &path);
  void add_conda_prefix(const std::string &path) { conda_prefixes_.insert(path); }
  void add_command_extension(const std::string &extension);
  void add_conventional_path(const std::string &path) { conventional_paths_.insert(path); }
  void add_loader_entry(const std::string &path);
  void add_loader_namespace(const std::string &path);
  void add_namespace_path(const std::string &path) { namespace_paths_.insert(path); }
  void add_blender_script_root(const std::string &path) { blender_script_roots_.insert(path); }
  void add_program_base(const std::string &path);
  void add_package_base(const std::string &path);
  void add(Roots &roots, const std::string &path, bool refusing);
  void add_trusted(Roots &roots, const std::string &path);
  bool has_narrowed_blender_folders() const;
  void hold_loaded_blender_file(const std::string &path);
  const std::vector<WalkStats> &walk_stats() const { return walk_stats_; }
  size_t walk_requests() const { return walk_requests_; }
  size_t derived_roots() const { return derived_roots_; }
  bool keep_previous() const { return keep_previous_; }
  bool work_ancestor_link_for_test(const std::string &link_path) const
  {
    return work_ancestor_link(link_path);
  }

 private:
  enum class WalkKind { Recursive, CommandEntries };
  struct FolderSource {
    bool conventional;
    bool command;
    bool loader_namespace;
    bool linked_selector;
  };
  struct Alias {
    std::string relative;
    std::optional<Identity> identity;
  };
  struct Walk {
    std::vector<Alias> aliases;
    std::vector<std::pair<std::string, PathInfo>> directories;
  };
  struct BlenderFolder {
    Roots *roots;
    std::string path;
    std::string spelling;
  };

 public:
  struct Discovery {
   private:
    friend class StartupRegistration;
    std::map<std::pair<Identity, bool>, Walk> walks;
  };

 private:
  void add_anchor(std::vector<std::string> &anchors, const std::string &path, bool record_links = false);
  FolderSource folder_source(const Roots &roots,
                             const std::string &path,
                             const std::string &resolved,
                             const std::string &spelling) const;
  bool is_checkout(const std::string &path);
  bool in_checkout(const std::string &path);
  bool within_directory_boundary(const std::string &path) const;
  bool work_ancestor_link(const std::string &link_path) const;
  bool has_path_link(const ResolveTrace &trace) const;
  bool outside_work_folders(const std::string &path, bool linked) const;
  bool in_active_project(const std::string &path) const;
  /** A folder strictly inside a work root or active project that contains no work root. */
  bool dedicated_work_child(const std::string &path) const;
  bool may_hold_folder(const std::string &path,
                       const std::string &spelling,
                       bool linked,
                       FolderSource source = {});
  void hold_backing_prefix(Roots &roots, const std::string &file);
  void hold_installed_command_prefix(Roots &roots, const std::string &bin, bool conda_root);
  void hold_loader_file(Roots &roots, const std::string &path, bool reserve_missing = false);
  void collect_aliases(Roots &roots,
                       const std::string &folder,
                       const std::string &spelling,
                       Identity directory,
                       WalkKind kind = WalkKind::Recursive);
  void hold_blender_entries(Roots &roots, const std::string &folder, const std::string &spelling);

  std::vector<std::string> home_;
  std::vector<std::string> work_;
  std::vector<std::string> active_projects_;
  std::vector<std::string> work_ancestor_links_;
  std::set<std::string> declared_commands_;
  std::set<std::string> conda_prefixes_;
  std::set<std::string, std::less<>> command_extensions_;
  std::set<std::string> conventional_paths_;
  std::map<std::string, std::set<std::string, std::less<>>> loader_entries_;
  std::multimap<std::string, std::string, std::less<>> loader_namespaces_;
  std::set<std::string> namespace_paths_;
  std::set<std::string> blender_script_roots_;
  std::set<std::string> program_bases_;
  std::set<std::string> package_bases_;
  std::set<std::pair<const Roots *, std::string>> checked_prefixes_;
  std::map<std::string, bool> checkouts_;
  Discovery local_discovery_;
  Discovery &discovery_;
  std::set<std::pair<Identity, bool>> validated_walks_;
  std::set<std::tuple<const Roots *, std::string, WalkKind>> applied_walks_;
  std::vector<WalkStats> walk_stats_;
  size_t walk_requests_ = 0;
  size_t derived_roots_ = 0;
  bool keep_previous_ = false;
  std::vector<BlenderFolder> blender_folders_;
};

}  // namespace blender::angelo_guard
