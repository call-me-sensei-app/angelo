/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>

#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

namespace blender::angelo_guard::tests {
namespace {

namespace fs = std::filesystem;

std::string path_string(const fs::path &path)
{
  const auto utf8 = path.u8string();
  return {utf8.begin(), utf8.end()};
}

class ConfinementStartupBoundaryTest : public testing::Test {
 protected:
  fs::path root_;
  Folders folders_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    root_ = fs::canonical(fs::u8path(temp)) / ("angelo-startup-boundary-" + unique_test_name());
    ASSERT_TRUE(fs::create_directory(root_));
  }

  void TearDown() override
  {
    fs::remove_all(root_);
  }

  Refusal write(const fs::path &path, const Change change = Change::Content)
  {
    return folders_.judge(path_string(path), true, -1, false, change);
  }
};

TEST_F(ConfinementStartupBoundaryTest, fixed_startup_checkouts_respect_the_work_boundary)
{
  const fs::path shell = root_ / ".oh-my-zsh";
  const fs::path neovim = root_ / ".config" / "nvim";
  const fs::path documents = root_ / "Documents";
  const fs::path project = documents / "shell settings";
  const fs::path profile = documents / "PowerShell";
  ASSERT_TRUE(fs::create_directories(shell / ".git"));
  ASSERT_TRUE(fs::create_directories(neovim / ".git"));
  ASSERT_TRUE(fs::create_directories(project / ".git"));
  ASSERT_TRUE(fs::create_directory(profile));
  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  for (const fs::path &folder : {shell, neovim, project, profile}) {
    registration.add_conventional_path(path_string(folder));
    registration.add(folders_.os_startup_roots, path_string(folder), true);
  }

  EXPECT_EQ(write(shell / "lib/new.zsh"), Refusal::OsStartup);
  EXPECT_EQ(write(neovim / "lua/new.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(project / "README.md"), Refusal::None);
  EXPECT_EQ(write(profile / "profile.ps1"), Refusal::OsStartup);
  EXPECT_EQ(write(documents / "scene.blend"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, fixed_startup_aliases_check_the_declared_and_backing_folders)
{
  const fs::path dotfiles = root_ / "dotfiles";
  const fs::path documents = root_ / "Documents";
  ASSERT_TRUE(fs::create_directories(dotfiles / ".git"));
  ASSERT_TRUE(fs::create_directories(dotfiles / "editor"));
  ASSERT_TRUE(fs::create_directories(dotfiles / "from-work"));
  ASSERT_TRUE(fs::create_directories(documents / "checkout" / ".git"));
  const fs::path editor = root_ / "editor";
  const fs::path config = root_ / ".config";
  ASSERT_TRUE(fs::create_directory(config));
  ASSERT_TRUE(fs::create_directories(dotfiles / "git/.config/git"));
  std::error_code error;
  fs::create_directory_symlink(dotfiles / "editor", editor, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(documents / "checkout", root_ / "to-work");
  fs::create_directory_symlink(dotfiles / "from-work", documents / "from-work");
  fs::create_directory_symlink(dotfiles / "git/.config/git", config / "git");

  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  for (const fs::path &path : {editor, config / "git", root_ / "to-work", documents / "from-work"}) {
    registration.add_conventional_path(path_string(path));
    registration.add(folders_.os_startup_roots, path_string(path), true);
  }

  EXPECT_EQ(write(dotfiles / "editor/options"), Refusal::OsStartup);
  EXPECT_EQ(write(dotfiles / "README.md"), Refusal::None);
  EXPECT_EQ(write(dotfiles / "git/.config/git/config"), Refusal::OsStartup);
  EXPECT_EQ(write(dotfiles / "git/README.md"), Refusal::None);
  /* A fixed startup path the person linked to a folder inside a work root holds that folder whole (review r5 M3). */
  EXPECT_EQ(write(documents / "checkout/README.md"), Refusal::OsStartup);
  EXPECT_EQ(write(documents / "scene.blend"), Refusal::None);
  EXPECT_EQ(write(dotfiles / "from-work/README.md"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, dotfiles_linked_into_a_work_folder_hold_their_backing_whole)
{
  const fs::path repo = root_ / "Projects" / "dotfiles";
  const fs::path config = root_ / ".config";
  for (const char *child : {"nvim/lua", "ssh", "git", "oh-my-zsh/custom", ".git"}) {
    ASSERT_TRUE(fs::create_directories(repo / child));
  }
  ASSERT_TRUE(fs::create_directory(config));
  std::error_code error;
  fs::create_directory_symlink(repo / "nvim", config / "nvim", error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(repo / "ssh", root_ / ".ssh");
  fs::create_directory_symlink(repo / "git", config / "git");
  fs::create_directory_symlink(repo / "oh-my-zsh", root_ / ".oh-my-zsh");
  /* A selector pointing at a whole work root keeps the entry rules. */
  fs::create_directory_symlink(root_ / "Projects", config / "whole-work");

  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  registration.add_declared_command(path_string(config / "nvim"));
  for (const fs::path &path : {config / "nvim", root_ / ".ssh", config / "git", root_ / ".oh-my-zsh",
                               config / "whole-work"})
  {
    registration.add_conventional_path(path_string(path));
    registration.add(folders_.os_startup_roots, path_string(path), true);
  }

  EXPECT_EQ(write(repo / "nvim/init.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(repo / "nvim/lua/plugin.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(repo / "ssh/config"), Refusal::OsStartup);
  EXPECT_EQ(write(repo / "git/config"), Refusal::OsStartup);
  EXPECT_EQ(write(repo / "oh-my-zsh/custom/extra.zsh"), Refusal::OsStartup);
  /* Positive controls: the repository's own files and the rest of the work root stay writable. */
  EXPECT_EQ(write(repo / "README.md"), Refusal::None);
  EXPECT_EQ(write(root_ / "Projects" / "scene.blend"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, installed_prefixes_keep_their_libraries_when_the_project_opens)
{
  const auto project = root_ / "Documents" / "shot";
  const auto venv = project / "venv";
  const auto runtime = project / "runtime";
  const auto ordinary = project / "build";
  for (const auto &prefix : {venv, runtime, ordinary}) {
    ASSERT_TRUE(fs::create_directories(prefix / "bin"));
    ASSERT_TRUE(fs::create_directory(prefix / "lib"));
  }
  std::ofstream(venv / "pyvenv.cfg") << "environment";
  std::ofstream(venv / "bin" / "python.exe") << "interpreter";
  std::ofstream(runtime / "bin" / "node.exe") << "interpreter";
  ASSERT_TRUE(fs::create_directory(runtime / "lib/node_modules"));
  std::ofstream(ordinary / "bin" / "build.exe") << "command";
  std::ofstream(ordinary / "bin" / "python") << "build artifact";
  std::ofstream(ordinary / "bin" / "notes.txt") << "ordinary";
  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  registration.add_active_project_key(key(path_string(project)));
  for (const auto &prefix : {venv, runtime, ordinary}) {
    const std::string bin = path_string(prefix / "bin");
    registration.add_declared_command(bin);
    registration.add(folders_.os_startup_roots, bin, true);
  }
  EXPECT_EQ(write(venv / "bin/python.exe"), Refusal::OsStartup);
  EXPECT_EQ(write(venv / "lib/site-packages/new.py"), Refusal::OsStartup);
  EXPECT_EQ(write(venv / "pyvenv.cfg"), Refusal::OsStartup);
  EXPECT_EQ(write(runtime / "bin/node.exe"), Refusal::OsStartup);
  EXPECT_EQ(write(runtime / "lib/node_modules/new.js"), Refusal::OsStartup);
  EXPECT_EQ(write(ordinary / "bin/notes.txt"), Refusal::None);
  EXPECT_EQ(write(ordinary / "lib/build_tools.py"), Refusal::None);
  EXPECT_EQ(write(project / "scene.blend"), Refusal::None);
#ifdef _WIN32
  const auto conda = project / "conda-env";
  const auto tool = project / "tool-output";
  for (const auto &prefix : {conda, tool}) {
    ASSERT_TRUE(fs::create_directories(prefix / "Lib"));
    ASSERT_TRUE(fs::create_directory(prefix / "conda-meta"));
    std::ofstream(prefix / "python.exe") << "fixture";
    registration.add_declared_command(path_string(prefix));
  }
  registration.add_conda_prefix(path_string(conda));
  registration.add(folders_.os_startup_roots, path_string(conda), true);
  registration.add(folders_.os_startup_roots, path_string(tool), true);
  EXPECT_EQ(write(conda / "Lib/site.py"), Refusal::OsStartup);
  EXPECT_EQ(write(tool / "python.exe"), Refusal::OsStartup);
  EXPECT_EQ(write(tool / "Lib/source.py"), Refusal::None);
#endif
}

TEST_F(ConfinementStartupBoundaryTest, a_fixed_selector_at_or_above_work_reserves_loader_entries)
{
  const auto equality = root_ / "Projects";
  const auto container = root_ / "shared";
  const auto work = container / "work";
  const auto editor = root_ / ".config" / "nvim";
  const auto terminal = root_ / ".config" / "alacritty";
  const auto other = root_ / ".emacs.d";
  ASSERT_TRUE(fs::create_directories(equality));
  ASSERT_TRUE(fs::create_directories(work));
  ASSERT_TRUE(fs::create_directories(editor.parent_path()));
  std::error_code error;
  fs::create_directory_symlink(equality, editor, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(container, other);
  fs::create_directory_symlink(equality, terminal);
  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  registration.add_active_project_key(key(path_string(work)));
  registration.add_loader_entry(path_string(editor / "init.lua"));
  registration.add_loader_namespace(path_string(editor / "plugin"));
  registration.add_loader_entry(path_string(terminal / "alacritty.toml"));
  registration.add_loader_entry(path_string(other / "early-init.el"));
  for (const auto &selector : {editor, other, terminal}) {
    registration.add_conventional_path(path_string(selector));
    registration.add(folders_.os_startup_roots, path_string(selector), true);
  }
  EXPECT_EQ(write(editor / "init.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(equality / "init.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(equality / "plugin/new.lua"), Refusal::OsStartup);
  EXPECT_EQ(write(equality / "alacritty.toml"), Refusal::OsStartup);
  EXPECT_EQ(write(other / "early-init.el"), Refusal::OsStartup);
  EXPECT_EQ(write(container / "early-init.el"), Refusal::OsStartup);
  EXPECT_EQ(write(equality / "scene.blend"), Refusal::None);
  EXPECT_EQ(write(equality / "render-settings.json"), Refusal::None);
  EXPECT_EQ(write(container / "scene.blend"), Refusal::None);
  EXPECT_EQ(write(work / "config.json"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, cached_alias_walk_resolves_the_current_backing_at_publication)
{
  const auto project = root_ / "Projects" / "shot";
  const auto commands = project / "bin";
  const auto staging = root_ / "targets";
  ASSERT_TRUE(fs::create_directories(commands));
  ASSERT_TRUE(fs::create_directory(staging));
  const auto first = staging / "first.exe";
  const auto second = staging / "second.exe";
  const auto alias = staging / "current.exe";
  for (const auto &file : {first, second}) {
    std::ofstream(file) << "fixture";
    fs::permissions(file, fs::perms::owner_exec, fs::perm_options::add);
  }
  std::error_code error;
  fs::create_symlink(first, alias, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating Windows symlinks requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_symlink(alias, commands / "tool.exe");

  const std::string home = path_string(root_);
  StartupRegistration::Discovery cache;
  const auto publish = [&](bool boundary_changed) {
    StartupRegistration registration(home.c_str(), &cache);
    Roots discovered(Roots::Startup::System);
    registration.add_active_project_key(key(path_string(project)));
    if (boundary_changed) {
      registration.add_active_project_key(key(path_string(staging)));
    }
    registration.add_declared_command(path_string(commands));
    registration.add(discovered, path_string(commands), true);
    folders_.publish_os_startup(discovered, true);
  };
  publish(false);
  EXPECT_EQ(write(first), Refusal::OsStartup);
  ASSERT_TRUE(fs::remove(alias));
  fs::create_symlink(second, alias);
  publish(true);
  EXPECT_EQ(write(second), Refusal::OsStartup);
  EXPECT_EQ(write(first), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, linked_fish_loader_holds_future_snippets_at_both_spellings)
{
  const fs::path checkout = root_ / "Projects" / "shell settings";
  const fs::path fish = checkout / "fish";
  ASSERT_TRUE(fs::create_directories(checkout / ".git"));
  ASSERT_TRUE(fs::create_directory(fish));
  ASSERT_TRUE(fs::create_directory(fish / "conf.d"));
  const fs::path config = root_ / "config";
  std::error_code error;
  fs::create_directory_symlink(checkout, config, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();

  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  const auto loader = config / "fish";
  registration.add_conventional_path(path_string(loader));
  registration.add_namespace_path(path_string(loader / "conf.d"));
  registration.add(folders_.os_startup_roots, path_string(loader), true);
  registration.add(folders_.os_startup_roots, path_string(loader / "conf.d"), true);

  EXPECT_EQ(write(loader / "conf.d/new.fish"), Refusal::OsStartup);
  EXPECT_EQ(write(fish / "conf.d/new.fish"), Refusal::OsStartup);
  EXPECT_EQ(write(loader / "README.md"), Refusal::None);
  EXPECT_EQ(write(fish / "README.md"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, linked_blender_loader_holds_only_the_resolved_named_children)
{
  const fs::path checkout = root_ / "Projects" / "art pipeline";
  const fs::path elsewhere = root_ / "Documents" / "library";
  ASSERT_TRUE(fs::create_directories(checkout / ".git"));
  ASSERT_TRUE(fs::create_directories(elsewhere));
  const fs::path loader = root_ / "scripts";
  std::error_code error;
  fs::create_directory_symlink(checkout, loader, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(elsewhere, checkout / "modules");

  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  for (const fs::path &child : {loader / "startup", loader / "modules"}) {
    registration.add_namespace_path(path_string(child));
    registration.add(folders_.os_startup_roots, path_string(child), true);
  }
  registration.add_blender_script_root(path_string(loader));
  registration.add(folders_.startup_roots, path_string(loader), true);

  EXPECT_EQ(write(loader / "startup/new.py"), Refusal::OsStartup);
  EXPECT_EQ(write(checkout / "startup/new.py"), Refusal::OsStartup);
  EXPECT_EQ(write(loader / "addons/new_module/__init__.py"), Refusal::Startup);
  EXPECT_EQ(write(checkout / "addons/new_module/__init__.py"), Refusal::Startup);
  EXPECT_EQ(write(checkout / "renders/new.png"), Refusal::None);
  EXPECT_EQ(write(checkout / "modules", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(elsewhere / "README.md"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, environment_and_install_loader_children_keep_their_provenance)
{
  const fs::path project = root_ / "Documents" / "studio";
  const fs::path scripts = project / "scripts";
  const fs::path other = project / "other sources";
  ASSERT_TRUE(fs::create_directories(scripts / "addons"));
  ASSERT_TRUE(fs::create_directories(other));
  const fs::path environment = root_ / "environment-scripts";
  const fs::path installed = root_ / "install" / "5.3" / "scripts";
  ASSERT_TRUE(fs::create_directories(installed.parent_path()));
  std::error_code error;
  fs::create_directory_symlink(scripts, environment, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(scripts, installed);
  fs::create_directory_symlink(other, scripts / "modules");
  const std::string home = path_string(root_);
  StartupRegistration registration(home.c_str());
  for (const auto &loader : {environment, installed}) {
    for (const auto &child : {loader / "addons", loader / "modules"}) {
      registration.add_namespace_path(path_string(child));
      registration.add(folders_.os_startup_roots, path_string(child), true);
    }
  }
  EXPECT_EQ(write(installed / "addons/future.py"), Refusal::OsStartup);
  EXPECT_EQ(write(scripts / "addons/future.py"), Refusal::OsStartup);
  EXPECT_EQ(write(scripts / "modules", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(other / "README"), Refusal::None);
  EXPECT_EQ(write(environment / "readme.txt"), Refusal::None);
}

TEST_F(ConfinementStartupBoundaryTest, replacing_discovery_preserves_explicit_roots_and_policy_for_readers)
{
  const auto project = root_ / "project";
  const auto command = project / "validate.exe";
  const auto notes = project / "README.md";
  const auto explicit_hold = root_ / "settings";
  ASSERT_TRUE(fs::create_directory(project));
  std::ofstream(command) << "fixture";
  std::ofstream(notes) << "ordinary work";
#ifndef _WIN32
  fs::permissions(command, fs::perms::owner_exec, fs::perm_options::add);
#endif
  const std::string home = path_string(root_);
  const std::string directory = path_string(project);
  Roots explicit_roots(Roots::Startup::System);
  StartupRegistration(home.c_str()).add(explicit_roots, path_string(explicit_hold), true);
  folders_.publish_os_startup(explicit_roots, false);
  const auto publish = [&](bool narrow) {
    StartupRegistration registration(home.c_str());
    if (narrow) {
      registration.add_work_folder(directory);
      registration.add_declared_command(directory);
    }
    Roots scanned(Roots::Startup::System);
    registration.add(scanned, directory, true);
    folders_.publish_os_startup(scanned, true);
  };
  publish(false);
  EXPECT_EQ(write(notes), Refusal::OsStartup);
  std::atomic<bool> done = false, always_held = true;
  std::thread reader([&] {
    do {
      if (write(command) != Refusal::OsStartup) {
        always_held = false;
      }
    } while (!done);
  });
  for (int cycle = 0; cycle < 16; cycle++) {
    publish(false);
    publish(true);
  }
  done = true;
  reader.join();
  EXPECT_TRUE(always_held);
  EXPECT_EQ(write(notes), Refusal::None);
  EXPECT_EQ(write(explicit_hold / "config"), Refusal::OsStartup);
}

TEST(ConfinementStartupKeysTest, ordered_lookups_match_a_scan_at_path_boundaries)
{
  for (const char separator : {'/', '\\'}) {
    const std::string sep(1, separator);
    const std::string root = (separator == '/' ? "" : "c:") + sep;
    const std::string open = root + "docs" + sep + "open";
    const std::string inner = open + sep + "private";
    const std::string sibling = open + "-copy";
    const root_keys::Names keys{root, root + "docs", inner, inner + sep + "keys", sibling};
    for (const std::string &path : {root, root + sep, open, inner, inner + sep + sep, sibling + sep + "file",
                                   open + sep + "private-copy", root + "docs-copy", sibling + "-other"})
    {
      std::string_view deepest;
      bool above = false;
      const auto trimmed = path.substr(0, path.find_last_not_of(separator) + 1);
      const auto contain = trimmed.size() < root.size() ? root : trimmed;
      for (const std::string &candidate : keys) {
        if (root_keys::inside(path, candidate, separator) && candidate.size() > deepest.size()) {
          deepest = candidate;
        }
        above |= root_keys::inside(candidate, contain, separator);
      }
      const auto ordered = root_keys::deepest(keys, path, separator);
      EXPECT_EQ(ordered.value_or(std::string_view()), deepest) << path;
      EXPECT_EQ(root_keys::above(keys, contain, contain.back() == separator ? contain : contain + sep), above)
          << path;
      const bool any_inside_open = std::any_of(keys.begin(), keys.end(), [&](const std::string &candidate) {
        return root_keys::inside(path, candidate, separator) && root_keys::inside(candidate, open, separator);
      });
      EXPECT_EQ(ordered && root_keys::inside(*ordered, open, separator), any_inside_open) << path;
    }
  }
}

}  // namespace
}  // namespace blender::angelo_guard::tests
