/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Where a path really is, for the agent-script confinement (`bpy_angelo_guard_confine_paths`): every alias of a
 * file in a private folder is that folder's (a link to the file, a link to the folder, `..`, a folder descriptor,
 * `/dev/fd`, case on macOS and Windows), a new file inside a private folder is private, a startup folder refuses
 * changes but not reads, a link may not point into or above a private folder, a family's members are private, and
 * an ordinary folder is free.
 */

#include "testing/testing.h"

#include <cctype>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <initializer_list>
#include <optional>
#include <string>

#ifndef _WIN32
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"
#include "bpy_angelo_guard_confine_write_parent.hh"

namespace blender::angelo_guard {
/* `bpy_angelo_guard_confine_writable.cc` (declared in the internal header, which needs Python's). */
bool vouch(const std::string &path, bool folder, bool persist);
}  // namespace blender::angelo_guard

namespace blender::angelo_guard::tests {

class ConfinementPathsTest : public testing::Test {
 protected:
  std::string root_, secret_, plain_, startup_, tool_;
  Folders folders_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = base + "angelo-confine-paths-" + unique_test_name();
    secret_ = root_ + "/State Folder";
    plain_ = root_ + "/plain";
    startup_ = root_ + "/startup";
    tool_ = root_ + "/angelo-downloads";
    BLI_dir_create_recursive((secret_ + "/keys").c_str());
    BLI_dir_create_recursive(plain_.c_str());
    BLI_dir_create_recursive(startup_.c_str());
    BLI_dir_create_recursive(tool_.c_str());
    std::ofstream(secret_ + "/keys/provider.key") << "sk-original";
    folders_.private_roots.add(secret_);
    folders_.startup_roots.add(startup_);
    folders_.tool_roots.add(tool_);
    folders_.families.add(root_, "angelo-worker-");
  }

  void TearDown() override
  {
    BLI_delete(root_.c_str(), true, true);
  }

  Refusal judge(const std::string &path, bool write = false, int dir_fd = -1, bool link = false)
  {
    return folders_.judge(path, write, dir_fd, link);
  }
  /** A change of `change`'s kind at `path`: a move or a link put there. */
  Refusal put(const std::string &path, const Change change)
  {
    return folders_.judge(path, true, -1, false, change);
  }
};

TEST_F(ConfinementPathsTest, a_place_the_system_runs_is_said_as_such)
{
  /* Review of 9e10d3476f3 S1: a shell's or the system's place is no folder Angelo loads at startup. */
  const std::string shells = root_ + "/shell-config";
  BLI_dir_create_recursive(shells.c_str());
  folders_.os_startup_roots.add(shells);
  EXPECT_EQ(judge(shells + "/rc.sh", true), Refusal::OsStartup);
  EXPECT_EQ(judge(startup_ + "/evil.py", true), Refusal::Startup);
  EXPECT_EQ(judge(shells + "/rc.sh"), Refusal::None); /* Read freely. */
}

TEST_F(ConfinementPathsTest, a_folder_put_above_a_protected_place_is_refused)
{
  /* M2: a folder moved onto a missing parent of a protected place carries what it holds there whole. */
  const std::string units = root_ + "/config/systemd/user"; /* Its parents don't exist. */
  folders_.startup_roots.add(units);
  EXPECT_EQ(put(root_ + "/config/systemd", Change::Moved), Refusal::Startup);
  EXPECT_EQ(put(root_ + "/config", Change::Moved), Refusal::Startup);
  EXPECT_EQ(put(root_ + "/config/systemd", Change::Linked), Refusal::Startup);
  EXPECT_EQ(put(root_ + "/config/other", Change::Moved), Refusal::None); /* Beside it. */
  EXPECT_EQ(judge(root_ + "/config/systemd/notes.txt", true), Refusal::None); /* A file there: not above it. */
}

TEST_F(ConfinementPathsTest, startup_configuration_by_name)
{
  /* S6: git, and the programs that run it on their own, run what .git/hooks and .git/config say. */
  EXPECT_EQ(judge(plain_ + "/repo/.git/hooks/pre-commit", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/repo/.git/config", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/repo/.git/config.worktree", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/repo/.git/worktrees/another checkout/config.worktree", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/repo/.git/worktrees/another checkout/commondir", true), Refusal::OsStartup);
  EXPECT_EQ(put(plain_ + "/repo/.git/worktrees/another checkout/config.lock", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(put(plain_ + "/repo/.git", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/worktree/.git", true), Refusal::OsStartup); /* `gitdir: <another folder>`. */
  const std::string submodule = plain_ + "/repo/.git/modules/libraries/physics";
  const std::string nested = submodule + "/modules/vendor/parser";
  EXPECT_EQ(judge(submodule + "/config", true), Refusal::OsStartup);
  EXPECT_EQ(put(submodule + "/hooks/pre-commit", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(judge(nested + "/config", true), Refusal::OsStartup);
  EXPECT_EQ(put(nested + "/CONFIG.LOCK", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(put(nested + "/config.worktree.lock", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/repo/.GIT/HoOkS/post-checkout", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/workspace/.NPMRC", true), Refusal::OsStartup);
  EXPECT_EQ(put(nested + "/hooks/post-checkout", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(judge(nested + "/config"), Refusal::None);
  EXPECT_EQ(judge(nested + "/index", true), Refusal::None);
  EXPECT_EQ(judge(nested + "/hooks-notes.txt", true), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/workspace/subproject/.npmrc", true), Refusal::OsStartup);
  EXPECT_EQ(put(plain_ + "/workspace/.npmrc", Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(put(plain_ + "/workspace/.yarnrc.bak", Change::Metadata), Refusal::None);
  EXPECT_EQ(put(plain_ + "/repo/.git/config.lock", Change::Moved), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/workspace/subproject/.npmrc"), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/repo/.git/config"), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/repo/.gitignore", true), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/repo/.git/objects/ab/cd", true), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/repo/.git/worktrees/another checkout/index", true), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/workspace/subproject/.npmrc.example", true), Refusal::None);
  for (const char *name : {".yarnrc", ".yarnrc.yml", ".pnpmfile.cjs"}) {
    const std::string profile = plain_ + "/workspace/subproject/" + name;
    EXPECT_EQ(judge(profile, true), Refusal::OsStartup);
    EXPECT_EQ(judge(profile), Refusal::None);
    EXPECT_EQ(judge(profile + ".example", true), Refusal::None);
  }
}

#ifndef _WIN32
TEST_F(ConfinementPathsTest, a_link_inside_a_protected_folder_also_protects_its_backing_file)
{
  /* M1: a search-path folder full of links into another folder (Homebrew's bin into Cellar), or dotfiles a manager
   * links into a protected folder: a write through the link, or a move onto it, changes what the protected folder
   * runs. */
  const std::string cellar = plain_ + "/Cellar";
  BLI_dir_create_recursive(cellar.c_str());
  std::ofstream(cellar + "/tool") << "fixture";
  ASSERT_EQ(symlink((cellar + "/tool").c_str(), (startup_ + "/tool").c_str()), 0);
  folders_.startup_roots.add(startup_);
  EXPECT_EQ(judge(startup_ + "/tool", true), Refusal::Startup);          /* Written through. */
  EXPECT_EQ(put(startup_ + "/tool", Change::Moved), Refusal::Startup);   /* Replaced. */
  EXPECT_EQ(put(startup_ + "/tool", Change::Metadata), Refusal::Startup); /* Removed, or its mode changed. */
  EXPECT_EQ(judge(cellar + "/tool", true), Refusal::Startup);
  EXPECT_EQ(put(cellar + "/tool", Change::Metadata), Refusal::Startup);
  EXPECT_EQ(judge(cellar + "/tool-notes.txt", true), Refusal::None);
  EXPECT_EQ(judge(startup_ + "/tool"), Refusal::None);
}

TEST_F(ConfinementPathsTest, an_intermediate_link_is_checked_even_after_registration)
{
  const std::string settings = plain_ + "/settings";
  ASSERT_TRUE(BLI_dir_create_recursive(settings.c_str()));
  ASSERT_EQ(symlink(settings.c_str(), (startup_ + "/conf.d").c_str()), 0);
  ASSERT_EQ(symlink((startup_ + "/conf.d").c_str(), (plain_ + "/shortcut").c_str()), 0);
  EXPECT_EQ(judge(startup_ + "/conf.d/./new.conf", true), Refusal::Startup);
  EXPECT_EQ(put(plain_ + "/shortcut/new.conf", Change::Metadata), Refusal::Startup);
  EXPECT_EQ(judge(startup_ + "/conf.d/new.conf"), Refusal::None);

  folders_.startup_roots.add(startup_);
  EXPECT_EQ(judge(settings + "/new.conf", true), Refusal::Startup);
  EXPECT_EQ(judge(plain_ + "/other/new.conf", true), Refusal::None);
}

TEST_F(ConfinementPathsTest, a_descriptor_write_keeps_the_parent_that_passed_the_verdict)
{
  const std::string alias = root_ + "/output-folder";
  const std::string file = "/frame.dat";
  ASSERT_EQ(symlink(plain_.c_str(), alias.c_str()), 0);
  std::ofstream(plain_ + file) << "old frame";
  std::ofstream(startup_ + file) << "fixture contents";

  OpenFileParent output(O_WRONLY | O_CREAT | O_TRUNC, 0666);
  ASSERT_EQ(folders_.prepare_write_open(alias + file, output), Refusal::None);
  ASSERT_EQ(unlink(alias.c_str()), 0);
  ASSERT_EQ(symlink(startup_.c_str(), alias.c_str()), 0);

  const int fd = output.open_file();
  ASSERT_GE(fd, 0);
  EXPECT_EQ(write(fd, "new", 3), 3);
  EXPECT_EQ(close(fd), 0);
  EXPECT_EQ(std::filesystem::file_size(plain_ + file), 3);
  EXPECT_EQ(std::filesystem::file_size(startup_ + file), sizeof("fixture contents") - 1);

  OpenFileParent later(O_WRONLY | O_CREAT | O_TRUNC, 0666);
  EXPECT_EQ(folders_.prepare_write_open(alias + file, later), Refusal::Startup);
  EXPECT_EQ(later.open_file(), -1);
  EXPECT_EQ(errno, EACCES);
}

TEST_F(ConfinementPathsTest, a_descriptor_write_checks_a_replaced_leaf_before_truncating)
{
  const std::string path = plain_ + "/output.dat";
  const std::string later = plain_ + "/incoming.dat";
  std::ofstream(path) << "original contents";
  std::ofstream(later) << "replacement contents";
  OpenFileParent output(O_WRONLY | O_CREAT | O_TRUNC, 0666);
  ASSERT_EQ(folders_.prepare_write_open(path, output), Refusal::None);
  ASSERT_EQ(rename(later.c_str(), path.c_str()), 0);
  EXPECT_EQ(output.open_file(), -1);
  EXPECT_EQ(errno, EACCES);
  EXPECT_EQ(std::filesystem::file_size(path), sizeof("replacement contents") - 1);
}

TEST_F(ConfinementPathsTest, a_declared_root_is_held_after_its_parent_alias_is_retargeted)
{
  const std::string parent = root_ + "/linked-parent";
  ASSERT_EQ(symlink(plain_.c_str(), parent.c_str()), 0);
  folders_.os_startup_roots.add(parent + "/settings");
  ASSERT_EQ(unlink(parent.c_str()), 0);
  const std::string other = root_ + "/other";
  ASSERT_TRUE(BLI_dir_create_recursive(other.c_str()));
  ASSERT_EQ(symlink(other.c_str(), parent.c_str()), 0);
  EXPECT_EQ(judge(parent + "/settings/new.conf", true), Refusal::OsStartup);
  EXPECT_EQ(judge(plain_ + "/settings/new.conf", true), Refusal::OsStartup);
  EXPECT_EQ(judge(parent + "/neighbor/new.conf", true), Refusal::None);
}

TEST_F(ConfinementPathsTest, another_name_of_a_protected_file_is_it_too)
{
  /* M1: a file root held by identity: a hard link to ~/.zshrc elsewhere is the same file. */
  const std::string rc = root_ + "/rc-file", alias = plain_ + "/rc-alias";
  std::ofstream(rc) << "export A=1";
  folders_.startup_roots.add(rc);
  ASSERT_EQ(link(rc.c_str(), alias.c_str()), 0);
  EXPECT_EQ(judge(alias, true), Refusal::Startup);
  EXPECT_EQ(judge(alias), Refusal::None);
}
#endif

TEST_F(ConfinementPathsTest, an_existing_hard_link_to_a_startup_child_is_protected)
{
  const std::string settings = root_ + "/settings";
  ASSERT_TRUE(BLI_dir_create_recursive(settings.c_str()));
  const std::string child = settings + "/options.txt";
  const std::string alias = plain_ + "/alias.txt";
  std::ofstream(child) << "fixture";
  std::error_code error;
  std::filesystem::create_hard_link(child, alias, error);
  ASSERT_FALSE(error) << error.message();
  folders_.os_startup_roots.add(settings);

  EXPECT_EQ(judge(alias, true), Refusal::OsStartup);
  EXPECT_EQ(put(alias, Change::Metadata), Refusal::OsStartup);
  EXPECT_EQ(judge(alias), Refusal::None);
  EXPECT_EQ(judge(plain_ + "/other.txt", true), Refusal::None);
}

TEST_F(ConfinementPathsTest, tagged_writers_refuse_the_startup_path_even_under_private)
{
  const std::string parent = secret_ + "/output";
  const std::string profiles = parent + "/profiles";
  folders_.os_startup_roots.add(profiles);
  EXPECT_EQ(folders_.judge(profiles + "/new.png", true, -1, false, Change::Content, PathUse::WriterFile),
            Refusal::OsStartup);
  EXPECT_EQ(folders_.judge(parent, true, -1, false, Change::Content, PathUse::WriterFolder), Refusal::OsStartup);
  EXPECT_EQ(folders_.judge(parent + "/renders", true, -1, false, Change::Content, PathUse::WriterFolder),
            Refusal::Private); /* A sealed sibling can still hold authorized writer output. */
}

TEST_F(ConfinementPathsTest, fluid_writer_checks_its_cache_children_in_documents)
{
  const std::string documents = plain_ + "/Documents";
  folders_.os_startup_roots.add(documents + "/PowerShell");
  for (const char *name : {"config", "data", "mesh", "noise", "particles", "guiding", "script"}) {
    EXPECT_EQ(folders_.judge(documents + "/" + name, true, -1, false, Change::Content, PathUse::WriterFolder),
              Refusal::None);
  }
  folders_.os_startup_roots.add(documents + "/data/session");
  EXPECT_EQ(folders_.judge(documents + "/data", true, -1, false, Change::Content, PathUse::WriterFolder),
            Refusal::OsStartup);
}

TEST_F(ConfinementPathsTest, direct_and_new_files)
{
  EXPECT_EQ(judge(secret_ + "/keys/provider.key"), Refusal::Private);
  EXPECT_EQ(judge(secret_ + "/keys/new.json", true), Refusal::Private);
  EXPECT_EQ(judge(secret_ + "/not/yet/made.json", true), Refusal::Private);
  EXPECT_EQ(judge(secret_), Refusal::Private);
  EXPECT_EQ(judge(plain_ + "/scene.png", true), Refusal::None);
  EXPECT_EQ(judge(root_ + "/State Folder Copy/x", true), Refusal::None); /* A sibling sharing a prefix. */
}

TEST_F(ConfinementPathsTest, dotdot)
{
  EXPECT_EQ(judge(plain_ + "/../State Folder/keys/provider.key"), Refusal::Private);
  EXPECT_EQ(judge(secret_ + "/keys/missing/../provider.key"), Refusal::Private);
}

TEST_F(ConfinementPathsTest, startup_folders_refuse_changes_only)
{
  EXPECT_EQ(judge(startup_ + "/evil.py", true), Refusal::Startup);
  EXPECT_EQ(judge(startup_ + "/readme.txt", false), Refusal::None);
}

TEST_F(ConfinementPathsTest, incomplete_startup_publications_keep_holds_learned_since_the_last_complete_scan)
{
  const std::string previous = root_ + "/previous-config";
  const std::string partial = root_ + "/first-observed";
  const std::string current = root_ + "/current-config";
  const auto publish = [&](const std::string &path, const bool incomplete) {
    Roots scanned(Roots::Startup::System);
    scanned.add(path, true);
    folders_.publish_os_startup(scanned, true, incomplete);
  };
  publish(previous, false);
  publish(partial, true);
  publish(current, true);
  EXPECT_EQ(judge(previous, true), Refusal::OsStartup);
  EXPECT_EQ(judge(partial, true), Refusal::OsStartup);
  EXPECT_EQ(judge(current, true), Refusal::OsStartup);

  publish(current, false);
  EXPECT_EQ(judge(previous, true), Refusal::None);
  EXPECT_EQ(judge(partial, true), Refusal::None);
  EXPECT_EQ(judge(current, true), Refusal::OsStartup);
}

TEST_F(ConfinementPathsTest, tool_output_folders_are_read_never_changed_or_trusted)
{
  EXPECT_EQ(judge(tool_ + "/chair.glb", false), Refusal::None);
  EXPECT_EQ(judge(tool_ + "/chair.glb", true), Refusal::ToolOutput);
  EXPECT_EQ(judge(tool_ + "/new/folder/x.py", true), Refusal::ToolOutput);
  EXPECT_EQ(judge(plain_ + "/../angelo-downloads/x", true), Refusal::ToolOutput);
  EXPECT_EQ(judge(tool_ + "/chair.glb", false, -1, true), Refusal::ToolOutput); /* A new link's target. */
  EXPECT_EQ(judge(root_, false, -1, true), Refusal::Private);                   /* A link above it. */
  EXPECT_FALSE(folders_.trusted(tool_ + "/evil.py"));
}

TEST_F(ConfinementPathsTest, a_chats_folder_inside_a_private_one_is_used_freely_but_not_below)
{
  const std::string chats = secret_ + "/workspaces";
  const std::string chat_id = "3c1d2e4f-6a7b-4c8d-9e0f-1a2b3c4d5e6f";
  const std::string workspace = chats + "/" + chat_id;
  BLI_dir_create_recursive((workspace + "/claude-profile").c_str());
  BLI_dir_create_recursive((workspace + "/inner").c_str());
  std::ofstream(workspace + "/notes.json") << "{}";
  folders_.open_private_names.add("claude-profile");
  folders_.chat_parents.add(chats);
  folders_.private_roots.add(workspace + "/inner"); /* A private folder registered inside it. */
  const RunChat scope(chat_handle(chat_id));        /* A region that runs for that chat (run_confined). */
  EXPECT_EQ(judge(workspace + "/notes.json"), Refusal::None);
  EXPECT_EQ(judge(workspace + "/notes.json", true), Refusal::None);
  EXPECT_EQ(judge(workspace + "/new/deeper/file.txt", true), Refusal::None);
  EXPECT_EQ(judge(workspace), Refusal::None);
  EXPECT_EQ(judge(workspace + "/claude-profile/auth.json"), Refusal::Private);
  EXPECT_EQ(judge(workspace + "/inner/x"), Refusal::Private);
  EXPECT_EQ(judge(chats + "/session.json"), Refusal::Private); /* Beside it: still the private folder. */
  EXPECT_EQ(judge(workspace + "/../session.json"), Refusal::Private);
  EXPECT_EQ(judge(secret_ + "/keys/provider.key", false, -1, true), Refusal::Private); /* A link out of it. */
}

TEST_F(ConfinementPathsTest, a_private_folder_that_is_the_chats_folder_stays_private)
{
  const std::string chats = secret_ + "/workspaces";
  const std::string chat_id = "7d6c5b4a-3f2e-4d1c-8b0a-9f8e7d6c5b4a";
  const std::string workspace = chats + "/" + chat_id;
  BLI_dir_create_recursive(workspace.c_str());
  folders_.chat_parents.add(chats);
  folders_.private_roots.add(workspace);
  const RunChat scope(chat_handle(chat_id));
  EXPECT_EQ(judge(workspace + "/x.json"), Refusal::Private);
}

TEST_F(ConfinementPathsTest, families)
{
  EXPECT_EQ(judge(root_ + "/angelo-worker-abc123/state/x.json"), Refusal::Private);
  EXPECT_EQ(judge(root_ + "/angelo-workers.txt"), Refusal::None);
}

#ifndef _WIN32
TEST_F(ConfinementPathsTest, links)
{
  ASSERT_EQ(symlink((secret_ + "/keys/provider.key").c_str(), (plain_ + "/alias").c_str()), 0);
  ASSERT_EQ(symlink((secret_ + "/keys").c_str(), (plain_ + "/folder-link").c_str()), 0);
  ASSERT_EQ(symlink("../State Folder", (plain_ + "/relative-link").c_str()), 0);
  EXPECT_EQ(judge(plain_ + "/alias"), Refusal::Private);
  EXPECT_EQ(judge(plain_ + "/folder-link/provider.key"), Refusal::Private);
  EXPECT_EQ(judge(plain_ + "/relative-link/keys/provider.key"), Refusal::Private);
  /* A new link may not point into a private folder, nor above one. */
  EXPECT_EQ(judge(secret_ + "/keys/provider.key", false, -1, true), Refusal::Private);
  EXPECT_EQ(judge(root_, false, -1, true), Refusal::Private);
  EXPECT_EQ(judge(plain_ + "/scene.png", false, -1, true), Refusal::None);
}

TEST_F(ConfinementPathsTest, descriptors)
{
  const int folder = open((secret_ + "/keys").c_str(), O_RDONLY);
  ASSERT_GE(folder, 0);
  EXPECT_EQ(judge("provider.key", false, folder), Refusal::Private);
  const int file = open((secret_ + "/keys/provider.key").c_str(), O_RDONLY);
  ASSERT_GE(file, 0);
#  ifdef __APPLE__
  EXPECT_EQ(judge("/dev/fd/" + std::to_string(file)), Refusal::Private);
#  else
  EXPECT_EQ(judge("/proc/self/fd/" + std::to_string(file)), Refusal::Private);
#  endif
  const std::optional<std::string> path = descriptor_path(file);
  ASSERT_TRUE(path.has_value());
  EXPECT_EQ(folders_.judge(*path, false), Refusal::Private);
  close(file);
  close(folder);
}

TEST_F(ConfinementPathsTest, working_folder)
{
  char before[4096];
  ASSERT_NE(getcwd(before, sizeof(before)), nullptr);
  ASSERT_EQ(chdir((secret_ + "/keys").c_str()), 0);
  EXPECT_EQ(judge("provider.key"), Refusal::Private);
  ASSERT_EQ(chdir(before), 0);
}
#endif

#if defined(__APPLE__) || defined(_WIN32)
TEST_F(ConfinementPathsTest, case)
{
  std::string other = secret_;
  for (char &c : other) {
    c = char(std::toupper(c));
  }
  EXPECT_EQ(judge(other + "/KEYS/PROVIDER.KEY"), Refusal::Private);
}
#endif

TEST_F(ConfinementPathsTest, a_root_added_twice_and_resolved_is_one)
{
  folders_.private_roots.add(secret_ + "/");
  folders_.private_roots.add(plain_ + "/../State Folder");
  EXPECT_EQ(folders_.private_roots.size(), 1u);
}

/* A vouch naming a parent folder (`..`, either separator, anywhere) is refused before anything is recorded: one that
 * came from a module value changed in place would otherwise land on a folder of the person's (p10c-3-library). */
TEST(ConfinementVouchTest, a_path_naming_a_parent_folder_is_never_vouched_for)
{
  for (const char *path : {"/tmp/document/../..", "/tmp/a/../b/assets", "..", "../x", "C:\\x\\..\\y",
                           "/tmp/a/..\\b"})
  {
    EXPECT_FALSE(vouch(path, true, false)) << path;
    EXPECT_FALSE(vouch(path, false, false)) << path;
  }
}

TEST(ConfinementRemoteNames, a_remote_name_is_known_by_its_text)
{
#ifdef _WIN32
  for (const char *remote : {"\\\\host\\share\\x", "//host/share/x", "\\\\?\\UNC\\host\\share\\x",
                             "\\??\\UNC\\host\\share\\x", "\\\\.\\UNC\\host\\x", "\\\\host@SSL\\DavWWWRoot\\x",
                             "\\\\.\\pipe\\name", "\\\\?\\GLOBALROOT\\Device\\x", "/\\host\\x"})
  {
    EXPECT_TRUE(names_a_remote_file(remote)) << remote;
  }
  for (const char *local : {"C:\\x", "c:/x", "\\\\?\\C:\\x", "\\\\.\\D:\\x", "\\??\\C:\\x", "relative\\x", "\\x"}) {
    EXPECT_FALSE(names_a_remote_file(local)) << local;
  }
#else
  for (const char *local : {"//host/share/x", "/x", "relative/x"}) {
    EXPECT_FALSE(names_a_remote_file(local)) << local;
  }
#endif
}

}  // namespace blender::angelo_guard::tests
