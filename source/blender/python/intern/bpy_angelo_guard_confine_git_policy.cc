/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file The bounded Git pathname reader and its dependency observations. */

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <iterator>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_tree.hh"

namespace blender::angelo_guard {

using git_config::join;
using git_config::parent;
using git_config::separator;

namespace {

using git_config::Directive;

constexpr size_t config_limit = 64;
constexpr size_t target_limit = 256;
constexpr size_t alias_limit = 4096;
/* Git itself limits nested includes to ten levels. */
constexpr int include_depth = 10;

std::string_view leaf(const std::string_view path)
{
  const auto folder = parent(path);
  return path.substr(folder.size() + (folder.empty() || folder.back() == separator ? 0 : 1));
}

GitPathObservation observe(const std::string &name, const bool known_parent)
{
  /* The caller checked a direct .git directory before reading its config. Both missing and regular inputs
   * take one no-follow metadata query. A link gets the same walk as any external path. */
  if (known_parent && !names_a_remote_file(name)) {
    const PathInfo info = path_info(name, false, true);
    if (info.kind != EntryKind::Link) {
      return {info, name};
    }
  }
  ResolveTrace trace;
  trace.parent_identities = false;
  const auto resolved = resolve_git_path(name, &trace);
  GitPathObservation observation;
  if (resolved) {
    observation.info = path_info(*resolved, false, true);
    observation.resolved = *resolved;
  }
  observation.spelling = std::move(trace.spelling);
  for (auto &entry : trace.links) {
    observation.links.push_back(std::move(entry.path));
  }
  return observation;
}

bool known_backing(const EntryKind kind)
{
  return kind == EntryKind::File || kind == EntryKind::Directory || kind == EntryKind::Missing;
}

bool has_worktree(const EntryKind marker)
{
  return marker == EntryKind::Directory || marker == EntryKind::File || marker == EntryKind::Link;
}

std::string_view one_line(std::string_view text)
{
  text = text.substr(0, text.find_first_of("\r\n"));
  while (!text.empty() && (text.back() == ' ' || text.back() == '\t')) {
    text.remove_suffix(1);
  }
  while (!text.empty() && (text.front() == ' ' || text.front() == '\t')) {
    text.remove_prefix(1);
  }
  return text;
}

class ConfigReader {
 public:
  ConfigReader(const GitStartupSettings &settings,
               const GitConfigHistory &previous,
               const GitRepository *repository,
               const bool reuse_inputs)
      : settings_(settings), previous_(previous), repository_(repository), reuse_inputs_(reuse_inputs)
  {
  }
  GitStartupPolicy load(const GitStartupPolicy *global);

 private:
  GitPathObservation record(const std::string &name, bool known_parent = false, bool watch_self = true);
  std::optional<std::string> read(const std::string &name,
                                  GitPathObservation &file,
                                  bool known_parent,
                                  bool cached_declaration);
  std::optional<std::string> selector(const std::string &name);
  void hold_entry(const std::string &name, const GitPathObservation &file);
  void hold_hooks(const std::string &name, bool known_parent = false);
  void hold_program(const std::string &path, Directive directive);
  void hold_aliases(const std::string &folder, bool narrow);
  bool broad(const std::string &folder, bool hooks = false) const;
  void apply(Directive directive, const std::string &value);
  bool config(const std::string &name, bool known_parent, int depth, bool common = false);

  const GitStartupSettings &settings_;
  const GitConfigHistory &previous_;
  const GitRepository *repository_;
  const bool reuse_inputs_;
  GitStartupPolicy policy_;
  root_keys::Names input_names_;
  root_keys::Names hook_folders_;
  size_t directives_ = 0;
  size_t alias_entries_left_ = alias_limit;
};

GitPathObservation ConfigReader::record(const std::string &name, const bool known_parent, const bool watch_self)
{
  GitPathObservation file = observe(name, known_parent);
  policy_.dependencies.push_back({name, known_parent, file, watch_self});
  return file;
}

std::optional<std::string> ConfigReader::read(const std::string &name,
                                              GitPathObservation &file,
                                              const bool known_parent,
                                              const bool cached_declaration)
{
  if (cached_declaration) {
    if (const auto prior = previous_.readable_inputs.find(name);
        prior != previous_.readable_inputs.end() && prior->second == file.info)
    {
      policy_.history.readable_inputs.emplace(name, file.info);
      return std::nullopt;  /* The caller uses the parsed declaration already recorded for this input. */
    }
  }
  for (int attempt = 0; file.info.kind == EntryKind::File && !file.info.offline; attempt++) {
    if (auto contents = git_config::read_text(file.resolved.empty() ? name : file.resolved, file.info.stamp)) {
      policy_.history.readable_inputs.emplace(name, file.info);
      return contents;
    }
    if (attempt == 1) {
      break;
    }
    auto now = observe(name, known_parent);
    if (file == now) {
      break;
    }
    file = std::move(now);
    policy_.dependencies.back().observation = file;
  }
  if (file.info.kind != EntryKind::Missing) {
    policy_.unreadable.insert(name);
  }
  return std::nullopt;
}

void ConfigReader::hold_entry(const std::string &name, const GitPathObservation &file)
{
  for (const std::string &link : file.links) {
    policy_.entries.insert(key(link));
  }
  if (file.info.kind != EntryKind::Other) {
    policy_.entries.insert(key(move_source_spelling(file.spelling.empty() ? name : file.spelling)));
  }
  if (file.info.kind == EntryKind::File) {
    policy_.file_origins[file.info.stamp.identity].insert(file.resolved.empty() ? name : file.resolved);
  }
  if (!file.resolved.empty() && (file.info.kind == EntryKind::File || file.info.kind == EntryKind::Missing)) {
    policy_.entries.insert(key(move_source_spelling(file.resolved)));
  }
}

std::optional<std::string> ConfigReader::selector(const std::string &name)
{
  auto file = record(name);
  auto contents = read(name, file, false, reuse_inputs_ && previous_.selectors.contains(name));
  hold_entry(name, file);
  if (contents) {
    contents = std::string(one_line(*contents));
  }
  else if (file.info.kind != EntryKind::Missing) {
    if (auto prior = previous_.selectors.find(name); prior != previous_.selectors.end()) {
      contents = prior->second;
    }
  }
  if (contents) {
    policy_.history.selectors.emplace(name, *contents);
  }
  return contents;
}

bool ConfigReader::broad(const std::string &folder, const bool hooks) const
{
  const std::string name = key(move_source_spelling(folder));
  const auto contains = [&](const std::string &path) {
    return !path.empty() && root_keys::inside(key(path), name, separator);
  };
  if (name.empty() || parent(name).empty() || parent(name) == name || contains(settings_.home) ||
      contains(settings_.home_spelling) || (repository_ && contains(repository_->worktree)))
  {
    return true;
  }
  /* A dedicated hook directory in its consuming repository can keep its whole-tree hold. A hook
   * directory shared from another work root protects only Git's entry names and their backings. */
  const bool external_hooks = hooks &&
                              (!repository_ || !root_keys::inside(name, key(repository_->worktree), separator));
  const std::string prefix = join(name, {});
  const auto overlaps_work = [&](const root_keys::Names &roots) {
    return root_keys::above(roots, name, prefix) || (external_hooks && root_keys::deepest(roots, name, separator));
  };
  return overlaps_work(settings_.work_folders) || overlaps_work(settings_.active_roots) ||
         (path_info(folder, false).kind == EntryKind::Directory && has_worktree(git_marker(folder)));
}

void ConfigReader::hold_aliases(const std::string &folder, const bool narrow)
{
  if (!alias_entries_left_) {
    return;
  }
  const StartupAlias keep = [&](const std::string &path, const std::optional<Identity> identity) {
    if (!narrow || std::find(std::begin(git_hook_names), std::end(git_hook_names), leaf(key(path))) != std::end(git_hook_names)) {
      if (identity) {
        policy_.file_origins[*identity].insert(path);
      }
      else {
        hold_entry(path, record(path));
      }
    }
  };
  size_t walked = 0;
  move_tree_verdict(folder, -1, alias_entries_left_, &walked, nullptr, &keep, nullptr, true);
  alias_entries_left_ -= std::min(walked, alias_entries_left_);
}

void ConfigReader::hold_hooks(const std::string &name, const bool known_parent)
{
  if (!hook_folders_.insert(key(name)).second) {
    return;
  }
  const auto file = record(name, known_parent);
  hold_entry(name, file);
  if (!known_backing(file.info.kind) || file.info.kind == EntryKind::File || file.resolved.empty()) {
    return;
  }
  const bool narrow = broad(file.resolved, true) || (!file.spelling.empty() && broad(file.spelling, true));
  if (narrow) {
    if (file.info.kind == EntryKind::Directory) {
      policy_.hook_parents[key(file.resolved)].insert(file.info.stamp.identity);
    }
    for (const auto hook : git_hook_names) {
      policy_.entries.insert(key(join(name, hook)));
      policy_.entries.insert(key(join(file.resolved, hook)));
    }
  }
  else {
    if (file.info.kind == EntryKind::Directory) {
      policy_.tree_ids.insert(file.info.stamp.identity);
    }
    for (const auto &path : {file.resolved, file.spelling}) {
      if (!path.empty()) {
        policy_.trees.insert(key(move_source_spelling(path)));
      }
    }
  }
  if (file.info.kind == EntryKind::Directory) {
    hold_aliases(file.resolved, narrow);
  }

  /* Husky v9 puts its dispatch stubs in .husky/_. The corresponding hook in .husky is loaded
   * by the stub. Reserve these names before their first creation as well as their current backings. */
  const std::string spelling = key(move_source_spelling(file.spelling.empty() ? file.resolved : file.spelling));
  if (leaf(spelling) == "_" && leaf(parent(spelling)) == ".husky") {
    for (const auto hook : git_hook_names) {
      const std::string script = join(parent(name), hook);
      hold_entry(script, record(script));
    }
  }
}

void ConfigReader::hold_program(const std::string &path, const Directive directive)
{
  if (directive == Directive::Hooks) {
    hold_hooks(path);
    return;
  }
  const auto file = record(path);
  hold_entry(path, file);
  if (directive == Directive::Template && !file.resolved.empty() &&
      (file.info.kind == EntryKind::Directory || file.info.kind == EntryKind::Missing))
  {
    if (!broad(file.resolved) && (file.spelling.empty() || !broad(file.spelling))) {
      if (file.info.kind == EntryKind::Directory) {
        policy_.tree_ids.insert(file.info.stamp.identity);
      }
      policy_.trees.insert(key(move_source_spelling(file.resolved)));
      if (!file.spelling.empty()) {
        policy_.trees.insert(key(move_source_spelling(file.spelling)));
      }
    }
    hold_hooks(join(file.resolved, "hooks"));
    const auto config = join(file.resolved, "config");
    hold_entry(config, record(config));
  }
}

void ConfigReader::apply(const Directive directive, const std::string &value)
{
  if (value.empty() || (directive == Directive::Fsmonitor && git_config::boolean_value(value))) {
    return;
  }
  const std::string_view base = repository_ ? std::string_view(repository_->worktree) : std::string_view();
  if (const auto path = git_config::path_value(base, value, settings_.home)) {
    hold_program(*path, directive);
  }
  else if (!repository_) {
    policy_.relative.emplace_back(directive, value);
  }
}

bool ConfigReader::config(const std::string &name, const bool known_parent, const int depth, const bool common)
{
  if (!input_names_.insert(key(name)).second) {
    return false;
  }
  auto file = record(name, known_parent);
  if (depth > include_depth || input_names_.size() > config_limit || directives_ >= target_limit) {
    hold_entry(name, file);
    policy_.unreadable.insert(name);
    policy_.limited = true;
    return false;
  }
  auto contents = read(name, file, known_parent, reuse_inputs_ && previous_.configs.contains(name));
  hold_entry(name, file);
  std::vector<git_config::PathDirective> parsed;
  if (contents) {
    parsed = git_config::read_directives(*contents, target_limit + 1);
  }
  else if (file.info.kind != EntryKind::Missing) {
    if (auto prior = previous_.configs.find(name); prior != previous_.configs.end()) {
      parsed = prior->second;
    }
  }
  const auto &inputs = policy_.history.configs.emplace(name, std::move(parsed)).first->second;
  bool worktree_config = false;
  for (const auto &[directive, value] : inputs) {
    if (++directives_ > target_limit) {
      policy_.unreadable.insert(name);
      policy_.limited = true;
      break;
    }
    if (directive == Directive::Include) {
      if (const auto target = git_config::path_value(parent(name), value, settings_.home)) {
        config(*target, false, depth + 1);
      }
    }
    else if (directive == Directive::WorktreeConfig) {
      if (common) {
        worktree_config = git_config::boolean_value(value).value_or(false);
      }
    }
    else {
      apply(directive, value);
    }
  }
  return worktree_config;
}

GitStartupPolicy ConfigReader::load(const GitStartupPolicy *global)
{
  if (!repository_) {
    for (const std::string &name : settings_.configs) {
      config(name, false, 0);
    }
    return std::move(policy_);
  }
  if (!has_worktree(repository_->marker)) {
    return std::move(policy_);
  }
  const std::string marker = join(repository_->worktree, ".git");
  std::string gitdir = marker;
  const bool direct = repository_->marker == EntryKind::Directory;
  if (direct) {
    record(marker, true, false);
  }
  if (!direct) {
    const auto file = record(marker);
    if (file.info.kind == EntryKind::Directory) {
      hold_entry(marker, file);
      gitdir = file.resolved;
    }
    else if (const auto contents = selector(marker)) {
      constexpr std::string_view prefix = "gitdir: ";
      const std::string_view line = *contents;
      if (!line.starts_with(prefix)) {
        return std::move(policy_);
      }
      const auto location = git_config::absolute_name(repository_->worktree, line.substr(prefix.size()));
      if (!location) {
        return std::move(policy_);
      }
      gitdir = *location;
    }
    else {
      return std::move(policy_);
    }
  }

  std::string common = gitdir;
  if (!direct) {
    if (const auto contents = selector(join(gitdir, "commondir"))) {
      if (const auto location = git_config::absolute_name(gitdir, *contents)) {
        common = *location;
      }
    }
  }
  /* Keep the conventional hooks' precise name rule as well as their existing independent backings.
   * A separate gitdir has no conventional spelling, so it uses the same hold as a configured folder. */
  hold_hooks(join(common, "hooks"), direct);
  if (config(join(common, "config"), direct, 0, true)) {
    config(join(gitdir, "config.worktree"), direct, 0);
  }
  if (global) {
    for (const auto &[directive, value] : global->relative) {
      apply(directive, value);
    }
  }
  return std::move(policy_);
}

}  // namespace

GitPathObservation observe_git_input(const GitDependency &dependency)
{
  return observe(dependency.path, dependency.known_parent);
}

bool GitStartupPolicy::current() const
{
  return std::all_of(dependencies.begin(), dependencies.end(), [](const GitDependency &dep) {
    auto current = observe_git_input(dep);
    if (!dep.watch_self && dep.observation.info.kind == EntryKind::Directory &&
        current.info.kind == EntryKind::Directory)
    {
      /* The direct .git marker selects a directory by identity. Its files have their own dependencies. */
      current.info.stamp.modified = dep.observation.info.stamp.modified;
      current.info.stamp.size = dep.observation.info.stamp.size;
      current.info.changed = dep.observation.info.changed;
    }
    return current == dep.observation;
  });
}

GitStartupPolicy read_git_policy(const GitStartupSettings &settings,
                                 const GitConfigHistory &previous,
                                 const GitRepository *repository,
                                 const GitStartupPolicy *global,
                                 const bool reuse_inputs)
{
  return ConfigReader(settings, previous, repository, reuse_inputs).load(global);
}

}  // namespace blender::angelo_guard
