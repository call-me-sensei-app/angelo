/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#ifndef _WIN32
#  include <sys/stat.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

namespace blender::angelo_guard::tests {
namespace {

namespace fs = std::filesystem;

class ConfinementStartupTest : public testing::Test {
 protected:
  fs::path root_;
  Folders folders_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    root_ = fs::u8path(temp) / ("angelo-startup-" + unique_test_name());
    ASSERT_TRUE(fs::create_directories(root_));
  }

  void TearDown() override
  {
    BLI_delete(path(root_).c_str(), true, true);
  }

  static std::string path(const fs::path &path)
  {
    const auto utf8 = path.u8string();
    return {utf8.begin(), utf8.end()};
  }

  Refusal write(const fs::path &file, const Change change = Change::Content)
  {
    return folders_.judge(path(file), true, -1, false, change);
  }
};

TEST_F(ConfinementStartupTest, a_linked_addon_checkout_keeps_its_work_files_writable)
{
  const fs::path scripts = root_ / "scripts";
  const fs::path checkout = root_ / "source" / "addon";
  ASSERT_TRUE(fs::create_directories(scripts / "addons"));
  ASSERT_TRUE(fs::create_directories(checkout));
  std::ofstream(checkout / ".git") << "worktree marker";
  std::ofstream(checkout / "__init__.py") << "# add-on entry";
  std::ofstream(checkout / "runtime.py") << "# observed module";
  std::ofstream(checkout / "fixture.py") << "# ordinary work";
  const fs::path link = scripts / "addons" / checkout.filename();
  std::error_code error;
  fs::create_directory_symlink(checkout, link, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  StartupRegistration registration;
  registration.add(folders_.startup_roots, path(scripts), true);
  registration.add_trusted(folders_.trusted_roots, path(link));
  registration.hold_loaded_blender_file(path(link / "runtime.py"));

  EXPECT_EQ(write(checkout / "README.md"), Refusal::None);
  EXPECT_EQ(write(checkout / "fixture.py"), Refusal::None);
  EXPECT_FALSE(folders_.trusted(path(checkout / "fixture.py")));
  EXPECT_EQ(write(link, Change::Metadata), Refusal::Startup);
  EXPECT_EQ(write(checkout / "__init__.py"), Refusal::Startup);
  EXPECT_EQ(write(checkout / "runtime.py"), Refusal::Startup);
}

TEST_F(ConfinementStartupTest, a_link_selecting_registered_paths_is_held_as_an_entry)
{
  const fs::path checkout = root_ / "dotfiles";
  ASSERT_TRUE(fs::create_directories(checkout / "fish"));
  std::ofstream(checkout / ".git") << "worktree marker";
  std::ofstream(checkout / "fish" / "config.fish") << "# configuration";
  const fs::path config = root_ / ".config";
  std::error_code error;
  fs::create_directory_symlink(checkout, config, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  StartupRegistration registration;
  registration.add(folders_.os_startup_roots, path(config / "fish"), true);
  registration.add(folders_.os_startup_roots, path(config / "fish" / "config.fish"), true);

  EXPECT_EQ(write(config, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(config, Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(write(checkout / "fish" / "config.fish"), Refusal::OsStartup);
  EXPECT_EQ(write(checkout / "notes.txt"), Refusal::None);
  EXPECT_EQ(write(config / "notes.txt"), Refusal::None);
}

TEST_F(ConfinementStartupTest, narrowed_blender_script_roots_hold_future_loader_entries)
{
  const fs::path checkout = root_ / "script repository";
  ASSERT_TRUE(fs::create_directories(checkout / ".git"));
  StartupRegistration registration;
  registration.add_blender_script_root(path(checkout));
  registration.add(folders_.startup_roots, path(checkout), true);
  EXPECT_EQ(write(checkout / "startup/future.py"), Refusal::Startup);
  EXPECT_EQ(write(checkout / "modules/tools.py"), Refusal::Startup);
  EXPECT_EQ(write(checkout / "README.md"), Refusal::None);
}

TEST_F(ConfinementStartupTest, only_declared_os_startup_roots_get_the_checkout_exception)
{
  const fs::path declared = root_ / "listed commands";
  const fs::path inferred = root_ / "inferred commands";
  const fs::path work = root_ / "redirected work";
  const fs::path home = root_ / "home";
  for (const fs::path &folder : {declared, inferred, work, home}) {
    ASSERT_TRUE(fs::create_directories(folder / ".git"));
  }
  const std::string home_name = path(home);
  StartupRegistration registration(home_name.c_str());
  registration.add_work_folder(path(work));
  registration.add_declared_command(path(declared));
  registration.add_conventional_path(path(work));   /* Both declarations still honor the work boundary. */
  registration.add(folders_.startup_roots, path(declared), true);
  registration.add_trusted(folders_.trusted_roots, path(declared));
  EXPECT_EQ(write(declared / "ordinary.py"), Refusal::None);
  EXPECT_FALSE(folders_.trusted(path(declared / "ordinary.py")));

  for (const fs::path &folder : {work, home, root_}) {
    registration.add_declared_command(path(folder));
  }
  for (const fs::path &folder : {declared, inferred, work, home, root_}) {
    registration.add(folders_.os_startup_roots, path(folder), true);
  }
  EXPECT_EQ(write(declared / "new.exe"), Refusal::OsStartup);
  std::ofstream(declared / "README.md") << "project notes";
  EXPECT_EQ(write(declared / "README.md"), Refusal::None);
  EXPECT_EQ(write(inferred / "ordinary.py"), Refusal::None);
  EXPECT_EQ(write(work / "next.exe"), Refusal::OsStartup);
  std::ofstream(work / "ordinary.py") << "ordinary work";
  EXPECT_EQ(write(work / "ordinary.py"), Refusal::None);
  EXPECT_EQ(write(home / "ordinary.py"), Refusal::None);
  EXPECT_EQ(write(root_ / "ordinary.py"), Refusal::None);
}

TEST_F(ConfinementStartupTest, declared_commands_are_held_without_freezing_work_files)
{
  const fs::path work = root_ / "work";
  const fs::path bin = work / "tools";
  ASSERT_TRUE(fs::create_directories(bin / "internal"));
  const fs::path executable = bin / "validate.exe";
  const fs::path readme = bin / "README.md";
  std::ofstream(executable) << "fixture";
  std::ofstream(readme) << "fixture";
  std::ofstream(bin / "internal" / "x.sh") << "fixture";
#ifndef _WIN32
  fs::permissions(executable, fs::perms::owner_exec, fs::perm_options::add);
  const fs::path alternate = root_ / "alternate-notes";
  fs::create_hard_link(readme, alternate);
#endif
  StartupRegistration registration;
  registration.add_work_folder(path(work));
  registration.add_declared_command(path(bin));
  registration.add(folders_.os_startup_roots, path(bin), true);

  EXPECT_EQ(write(executable), Refusal::OsStartup);
  EXPECT_EQ(write(bin / "future.exe"), Refusal::OsStartup);
  EXPECT_EQ(write(bin / "future.exe", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(write(readme), Refusal::OsStartup);
  EXPECT_EQ(write(bin / "data" / "results.txt"), Refusal::OsStartup);
  EXPECT_EQ(write(bin / "internal" / "x.sh"), Refusal::OsStartup);
  EXPECT_EQ(write(work / "README.md"), Refusal::None);
#ifndef _WIN32
  EXPECT_EQ(write(readme, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(alternate, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(alternate), Refusal::OsStartup);
#else
  EXPECT_EQ(write(readme, Change::Metadata), Refusal::OsStartup);
#endif
}

TEST_F(ConfinementStartupTest, narrowed_commands_follow_equivalent_directory_spellings)
{
  const auto bin = root_ / fs::u8path(u8"\u00c9tage");
  ASSERT_TRUE(fs::create_directory(bin));
  StartupRegistration registration;
  registration.add_work_folder(path(bin));
  registration.add_declared_command(path(bin));
  registration.add(folders_.os_startup_roots, path(bin), true);
  for (const auto spelling : {u8"\u00c9tage", u8"E\u0301tage", u8"\u00e9TAGE"}) {
    const auto alias = root_ / fs::u8path(spelling);
    if (!fs::exists(alias)) {
      GTEST_LOG_(INFO) << "The fixture filesystem does not resolve the alternate spelling " << alias;
      continue;
    }
    ASSERT_TRUE(fs::equivalent(alias, bin));
    EXPECT_EQ(write(alias / "future.exe"), Refusal::OsStartup);
    EXPECT_EQ(write(alias / "missing" / "future.exe"), Refusal::None);
  }
}

TEST_F(ConfinementStartupTest, path_declarations_keep_the_link_and_work_folder_boundaries)
{
  const fs::path checkout = root_ / "checkout";
  const fs::path dependency = root_ / "dependency checkout";
  const fs::path work = root_ / "redirected work";
  const fs::path outside = root_ / "outside work";
  for (const fs::path &folder : {checkout / ".git", dependency / ".git", work / "tools", outside}) {
    ASSERT_TRUE(fs::create_directories(folder));
  }
  const fs::path selector = root_ / "commands";
  std::error_code error;
  fs::create_directory_symlink(checkout, selector, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows directory symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_directory_symlink(dependency, checkout / "dependency");
  fs::create_directory_symlink(work / "tools", root_ / "from-outside");
  fs::create_directory_symlink(outside, work / "from-inside");
  std::ofstream(work / "tools" / "ordinary.txt") << "ordinary work";
  std::ofstream(outside / "ordinary.txt") << "ordinary work";

  StartupRegistration registration;
  registration.add_work_folder(path(work));
  for (const fs::path &folder : {selector, root_ / "from-outside", work / "from-inside"}) {
    registration.add_declared_command(path(folder));
    registration.add(folders_.os_startup_roots, path(folder), true);
  }
  EXPECT_EQ(write(checkout / "tool.exe"), Refusal::OsStartup);
  EXPECT_EQ(write(checkout / "dependency", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(dependency / "README.md"), Refusal::None);
  EXPECT_EQ(write(root_ / "from-outside", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(work / "from-inside", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(work / "tools" / "ordinary.txt"), Refusal::None);
  EXPECT_EQ(write(outside / "ordinary.txt"), Refusal::None);
}

TEST_F(ConfinementStartupTest, file_aliases_hold_one_eligible_package_prefix)
{
#ifdef _WIN32
  constexpr const char *bin = "Scripts";
#else
  constexpr const char *bin = "bin";
#endif
  const fs::path startup = root_ / "startup";
  const fs::path work = root_ / "redirected work";
  const fs::path home = root_ / "home";
  const fs::path packages = root_ / "environments";
  const fs::path package = packages / "format";
  const fs::path external = packages / "source" / "tools";
  const fs::path project_package = home / "project" / "tools";
  const fs::path shared = root_ / "shared config";
  const fs::path checkout = root_ / "checkout";
  const fs::path indirect = root_ / "indirect package";
  const fs::path personal = home / "code" / "tool";
  ASSERT_TRUE(fs::create_directories(startup));
  ASSERT_TRUE(fs::create_directories(checkout / ".git"));
  ASSERT_TRUE(fs::create_directories(external.parent_path() / ".git"));
  ASSERT_TRUE(fs::create_directories(project_package.parent_path() / ".git"));
  for (const fs::path &prefix : {package, external, personal, shared, work / "tools", checkout,
                                project_package, root_, indirect}) {
    ASSERT_TRUE(fs::create_directories(prefix / bin));
    std::ofstream program(prefix / bin / "tool");
    ASSERT_TRUE(program);
  }
  std::ofstream(package / "pyvenv.cfg") << "fixture";
  std::ofstream(external / "pyvenv.cfg") << "fixture";
  std::error_code error;
  fs::create_symlink(package / bin / "tool", startup / "package", error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating a Windows file symlink requires Developer Mode or privilege: " << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  fs::create_symlink(shared / bin / "tool", startup / "shared");
  fs::create_symlink(work / "tools" / bin / "tool", startup / "work");
  fs::create_symlink(checkout / bin / "tool", startup / "checkout");
  fs::create_symlink(project_package / bin / "tool", startup / "project");
  fs::create_symlink(external / bin / "tool", startup / "external");
  fs::create_symlink(personal / bin / "tool", startup / "personal");
  fs::create_symlink(root_ / bin / "tool", startup / "ancestor");
  fs::create_symlink(indirect / bin / "tool", package / "indirect");

  const std::string home_name = path(home);
  StartupRegistration registration(home_name.c_str());
  registration.add_work_folder(path(work));
  registration.add_program_base(path(shared));
  registration.add_package_base(path(packages));
  registration.add(folders_.os_startup_roots, path(startup), true);
  ASSERT_EQ(registration.walk_stats().size(), 1u);
  EXPECT_EQ(registration.walk_stats()[0].entries, 8u);
  EXPECT_EQ(write(package / "lib" / "runtime"), Refusal::OsStartup);
  for (const fs::path &prefix : {shared, work / "tools", checkout, project_package, external, personal, root_}) {
    EXPECT_EQ(write(prefix / bin / "tool"), Refusal::OsStartup) << prefix;
    EXPECT_EQ(write(prefix / "ordinary.txt"), Refusal::None) << prefix;
  }
  EXPECT_EQ(write(package.parent_path() / "ordinary.txt"), Refusal::None);
  EXPECT_EQ(write(indirect / bin / "tool"), Refusal::None);
}

TEST_F(ConfinementStartupTest, a_narrowed_path_finds_every_package_beyond_the_python_sample)
{
  constexpr size_t package_count = 80;
  const fs::path home = root_ / "home";
  const fs::path work = root_ / "project";
  const fs::path commands = work / "commands";
  const fs::path listed = root_ / "listed";
  ASSERT_TRUE(fs::create_directories(commands));
  ASSERT_TRUE(fs::create_directory(work / ".git"));
  std::error_code error;
  fs::create_directory_symlink(commands, listed, error);
#ifdef _WIN32
  if (error) {
    GTEST_SKIP() << "Creating Windows directory and file symlinks requires Developer Mode or privilege: "
                 << error.message();
  }
#endif
  ASSERT_FALSE(error) << error.message();
  std::vector<fs::path> packages;
  for (size_t i = 0; i < package_count; i++) {
    const std::string name = "tool-" + std::to_string(i);
    const auto prefix = i % 2 ? root_ / "Cellar" / name / "1.0" : home / "pipx/venvs" / name;
    packages.push_back(prefix);
    ASSERT_TRUE(fs::create_directories(prefix / "bin"));
    ASSERT_TRUE(fs::create_directory(prefix / "libexec"));
    std::ofstream(prefix / (i % 2 ? "INSTALL_RECEIPT.json" : "pyvenv.cfg")) << "fixture";
    std::ofstream(prefix / "bin" / name) << "fixture";
    std::ofstream(prefix / "libexec" / "runtime") << "fixture";
    fs::create_symlink(prefix / "bin" / name, commands / (name + ".exe"));
  }
  const std::string registered_home = path(home);
  StartupRegistration registration(registered_home.c_str());
  registration.add_work_folder(path(work));
  registration.add_program_base(path(home));
  registration.add_package_base(path(home / "pipx/venvs"));
  registration.add_package_base(path(root_ / "Cellar"));
  registration.add_declared_command(path(listed));
  registration.add(folders_.os_startup_roots, path(listed), true);
  ASSERT_EQ(registration.walk_stats().size(), 1u);
  EXPECT_EQ(registration.walk_stats().front().entries, package_count);
  EXPECT_FALSE(registration.walk_stats().front().cap_hit);
  for (const fs::path &prefix : packages) {
    EXPECT_EQ(write(prefix / "libexec/runtime"), Refusal::OsStartup) << prefix;
  }
  EXPECT_EQ(write(work / "ordinary.txt"), Refusal::None);
  EXPECT_EQ(write(work / "README.md"), Refusal::None);
}

#ifndef _WIN32
TEST_F(ConfinementStartupTest, a_systemd_mask_holds_only_the_selector)
{
  const fs::path units = root_ / "systemd/user";
  const fs::path mask = units / "sync.service";
  const fs::path device = "/dev/null";
  ASSERT_TRUE(fs::is_character_file(device));
  ASSERT_TRUE(fs::create_directories(units));
  fs::create_symlink(device, mask);

  StartupRegistration registration;
  registration.add(folders_.os_startup_roots, path(units), true);
  EXPECT_EQ(write(mask, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(mask, Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(write(device), Refusal::None);
}

TEST_F(ConfinementStartupTest, selectors_are_held_without_reserving_a_special_backing_file)
{
  const fs::path startup = root_ / "startup";
  const fs::path channel = root_ / "tools" / "bin" / "channel";
  const fs::path named = root_ / "named profile";
  ASSERT_TRUE(fs::create_directories(startup));
  ASSERT_TRUE(fs::create_directories(channel.parent_path()));
  ASSERT_EQ(mkfifo(path(channel).c_str(), 0600), 0);
  fs::create_symlink(channel, startup / "profile");
  fs::create_symlink(channel, named);

  StartupRegistration registration;
  registration.add_program_base(path(root_ / "shared config"));
  registration.add(folders_.os_startup_roots, path(startup), true);
  registration.add(folders_.os_startup_roots, path(named), true);
  EXPECT_EQ(write(startup / "profile", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(named, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(write(channel), Refusal::None);
  EXPECT_EQ(write(root_ / "tools" / "ordinary.txt"), Refusal::None);
}
#endif

TEST_F(ConfinementStartupTest, the_file_identity_expires_when_the_protected_name_changes)
{
  const fs::path startup = root_ / "init";
  const fs::path other = root_ / "former-init";
  std::ofstream(startup) << "original";
  folders_.os_startup_roots.add(path(startup));
  /* Keep the old identity available for a deterministic stale-hit check on every filesystem. */
  fs::rename(startup, other);
  std::ofstream(startup) << "replacement";
  EXPECT_EQ(write(other), Refusal::None);
  EXPECT_EQ(write(startup), Refusal::OsStartup);
}

TEST_F(ConfinementStartupTest, repeated_startup_spellings_share_one_walk_per_registration)
{
  constexpr size_t file_count = 512;
  const fs::path startup = root_ / "runtime";
  ASSERT_TRUE(fs::create_directories(startup / "bin"));
  for (size_t i = 0; i < file_count; i++) {
    std::ofstream out(startup / "bin" / ("component-" + std::to_string(i)));
    ASSERT_TRUE(out);
  }
  const fs::path alias = root_ / "alias";
  fs::create_hard_link(startup / "bin/component-0", alias);

  auto sample = [&](const char *label, bool duplicates) {
    using Clock = std::chrono::steady_clock;
#ifdef _WIN32
    const uint64_t before = lookups_opened();
#endif
    const auto start = Clock::now();
    StartupRegistration registration;
    registration.add(folders_.startup_roots, path(startup), true);
    if (duplicates) {
      registration.add(folders_.startup_roots, path(startup / "."), true);
      registration.add(folders_.os_startup_roots, path(startup / "."), true);
    }
    const auto duration = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
    const auto &walks = registration.walk_stats();
    ASSERT_EQ(walks.size(), 1u);
    const auto &stats = walks.front();
    EXPECT_EQ(key(stats.root), key(path(fs::canonical(startup))));
    EXPECT_EQ(stats.entries, file_count + 1); /* The bin folder also counts as an entry. */
    EXPECT_EQ(stats.file_probes, file_count);
    EXPECT_FALSE(stats.cap_hit);
    std::printf("Startup registration %s: %lld ns, %zu walks, %zu entries, %zu file probes\n",
                label, static_cast<long long>(duration.count()), walks.size(), stats.entries, stats.file_probes);
    RecordProperty(std::string(label) + "_ns", std::to_string(duration.count()));
    RecordProperty(std::string(label) + "_file_probes", std::to_string(stats.file_probes));
#ifdef _WIN32
    const uint64_t opens = lookups_opened() - before;
    std::printf("Startup registration %s: %llu Windows lookup open requests\n", label,
                static_cast<unsigned long long>(opens));
    RecordProperty(std::string(label) + "_windows_lookup_requests", std::to_string(opens));
#endif
  };
  sample("duplicate_spellings", true);
  EXPECT_EQ(write(alias), Refusal::OsStartup); /* The shared walk supplied the identity to both sets. */
  sample("next_registration_one_root", false);
}

TEST_F(ConfinementStartupTest, counts_only_processed_entries_and_marks_overflow)
{
  constexpr size_t limit = 4096;
  const fs::path startup = root_ / "runtime";
  ASSERT_TRUE(fs::create_directories(startup));
  for (size_t i = 0; i < limit; i++) {
    std::ofstream file(startup / std::to_string(i));
    ASSERT_TRUE(file);
  }
  auto check = [&](bool cap_hit) {
    StartupRegistration registration;
    registration.add(folders_.os_startup_roots, path(startup), true);
    registration.add(folders_.os_startup_roots, path(startup / "."), true);
    const auto &walks = registration.walk_stats();
    ASSERT_EQ(walks.size(), 1u);
    EXPECT_EQ(walks.front().entries, limit);
    EXPECT_EQ(walks.front().file_probes, limit);
    EXPECT_EQ(walks.front().cap_hit, cap_hit);
  };
  check(false);
  {
    std::ofstream overflow(startup / "overflow");
    ASSERT_TRUE(overflow);
  }
  check(true);
}

}  // namespace
}  // namespace blender::angelo_guard::tests
