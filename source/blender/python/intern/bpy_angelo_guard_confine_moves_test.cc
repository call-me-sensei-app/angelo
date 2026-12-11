/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What a confined move may carry (`Folders::move_refusal`, bpy_angelo_guard_confine_moves.cc): a folder holding a
 * private, startup or tool-output root at any depth, a family's parent, or (below the folder of the chat the
 * region runs for) a folder with a private name is refused; a plain folder, a file, a protected root's sibling or a name that only starts like a
 * private one is not. Real folders on every system, no links.
 */

#include "testing/testing.h"

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <initializer_list>
#include <iterator>
#include <memory>
#include <string>

#ifndef _WIN32
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_test_names.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard::tests {

static const std::string CHAT = "0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6b";
static const std::string OTHER_CHAT = "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b";

class ConfinementMovesTest : public testing::Test {
 protected:
  std::string root_, state_, workspace_;
  Folders folders_;
  /* The region runs for CHAT: its folder is the one open folder (doc: "Each chat's own folder"). */
  std::unique_ptr<RunChat> run_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = base + "angelo-confine-moves-" + unique_test_name();
    state_ = root_ + "/home/state";
    workspace_ = state_ + "/workspaces/" + CHAT;
    for (const char *folder : {"/vault/a/b/private", "/config/5.2/scripts/startup", "/tmp/angelo-downloads",
                               "/scratch/angelo-fam-1", "/plain/project/textures", "/vault-copy/a",
                               "/tmp-old/angelo-downloads", "/plain/mine/claude-profile"})
    {
      BLI_dir_create_recursive((root_ + folder).c_str());
    }
    for (const char *folder : {"/proj/claude-profile", "/deep/a/b/c/codex-profile", "/near/claude-profile-notes",
                               "/renders/frames"})
    {
      BLI_dir_create_recursive((workspace_ + folder).c_str());
    }
    std::ofstream(root_ + "/plain/project/textures/a.png") << "x";
    std::ofstream(root_ + "/tmp/note.txt") << "x";
    folders_.private_roots.add(state_);
    folders_.private_roots.add(root_ + "/vault/a/b/private");
    folders_.startup_roots.add(root_ + "/config/5.2/scripts/startup");
    folders_.tool_roots.add(root_ + "/tmp/angelo-downloads");
    folders_.families.add(root_ + "/scratch", "angelo-fam-");
    folders_.open_private_names.add("claude-profile");
    folders_.open_private_names.add("codex-profile");
    folders_.chat_parents.add(state_ + "/workspaces");
    run_ = std::make_unique<RunChat>(chat_handle(CHAT));
  }

  void TearDown() override
  {
    run_.reset();
    publish_write_roots("", {});
    BLI_delete(root_.c_str(), true, true);
  }

  /** S1: the fixture's folder is a work folder for a confined thread's native writes (`write_allowed`); what these
   * tests refuse is refused inside it too (startup names, executables, a destination above a startup root). */
  void publish_fixture_root()
  {
    publish_write_roots("", {{WriteRootKind::Workspace, root_, true, folder_identity(root_)}});
  }

  bool refused(const std::string &path)
  {
    return folders_.move_refusal(path) != nullptr;
  }

  void expect_cross_mount_rename_only(const char *variable, const bool same_device)
  {
    const char *mount = std::getenv(variable);
    if (!mount) {
      GTEST_SKIP() << "Set " << variable << " to a writable directory on the requested local mount";
    }
    const auto origin = folder_identity(root_);
    const auto other = folder_identity(mount);
    ASSERT_TRUE(origin);
    ASSERT_TRUE(other);
    ASSERT_EQ(origin->first == other->first, same_device);
    const std::string destination = std::string(mount) + "/angelo-move-" + unique_test_name();
    ASSERT_FALSE(BLI_exists(destination.c_str()));
    const std::string checkout = root_ + "/cross-mount-project";
    ASSERT_TRUE(BLI_dir_create_recursive((checkout + "/.git/hooks").c_str()));
    std::ofstream(checkout + "/ordinary.txt") << "fixture";
#ifndef _WIN32
    /* A control rename proves that equal device IDs can still yield a cross-mount error. */
    const std::string control = root_ + "/rename-control";
    ASSERT_TRUE(BLI_dir_create_recursive(control.c_str()));
    const int control_result = rename(control.c_str(), destination.c_str());
    const int control_error = errno;
    if (control_result == 0) {
      EXPECT_EQ(rmdir(destination.c_str()), 0);
    }
    ASSERT_EQ(control_result, -1);
    ASSERT_EQ(control_error, EXDEV);
#endif
    bool rename_only = false;
    ASSERT_EQ(folders_.move_refusal(checkout, -1, destination, -1, nullptr, &rename_only), nullptr);
    EXPECT_TRUE(rename_only);
    ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
    BLI_FileGate gate = {};
    gate.path_refused = BPY_angelo_guard_path_refused;
    gate.confined = BPY_angelo_guard_thread_confined;
    BLI_fileops_gate_set(&gate, BPY_angelo_guard_move_destination_refused);
    BPY_angelo_guard_thread_enter(1);
    const int moved = BLI_path_move(checkout.c_str(), destination.c_str());
#ifndef _WIN32
    const int move_error = errno;
#endif
    BPY_angelo_guard_thread_leave(1);
    BLI_fileops_gate_set(nullptr);
    EXPECT_NE(moved, 0);
#ifndef _WIN32
    EXPECT_EQ(move_error, control_error);
#endif
    EXPECT_TRUE(BLI_exists((checkout + "/ordinary.txt").c_str()));
    EXPECT_TRUE(BLI_is_dir((checkout + "/.git/hooks").c_str()));
    EXPECT_FALSE(BLI_exists(destination.c_str()));
  }
};

TEST_F(ConfinementMovesTest, a_folder_holding_a_protected_root_at_any_depth_is_refused)
{
  EXPECT_TRUE(refused(root_ + "/vault/a/b")); /* The private root's parent. */
  EXPECT_TRUE(refused(root_ + "/vault"));     /* Three levels up. */
  EXPECT_TRUE(refused(root_ + "/config/5.2"));
  EXPECT_TRUE(refused(root_ + "/config"));
  EXPECT_TRUE(refused(root_ + "/tmp"));
  EXPECT_TRUE(refused(root_ + "/home")); /* Holds the private state folder (and the workspace in it). */
  EXPECT_TRUE(refused(root_));
}

TEST_F(ConfinementMovesTest, a_familys_parent_is_refused)
{
  EXPECT_TRUE(refused(root_ + "/scratch"));
}

TEST_F(ConfinementMovesTest, a_privately_named_folder_below_the_workspace_is_carried_by_no_move)
{
  EXPECT_TRUE(refused(workspace_ + "/proj"));
  EXPECT_TRUE(refused(workspace_ + "/deep")); /* Four levels down. */
  EXPECT_FALSE(refused(workspace_ + "/near")); /* Only the exact name is private. */
  EXPECT_FALSE(refused(workspace_ + "/renders"));
}

TEST_F(ConfinementMovesTest, ordinary_moves_are_free)
{
  EXPECT_FALSE(refused(root_ + "/plain/project"));
  EXPECT_FALSE(refused(root_ + "/plain/project/textures/a.png"));
  EXPECT_FALSE(refused(root_ + "/tmp/note.txt"));    /* Beside a root, not holding it. */
  EXPECT_FALSE(refused(root_ + "/vault-copy"));      /* Starts with a root's folder's letters. */
  EXPECT_FALSE(refused(root_ + "/tmp-old"));         /* Another folder with a root's last name. */
  EXPECT_FALSE(refused(root_ + "/plain/mine"));      /* A private name counts only below the workspace. */
  EXPECT_FALSE(refused(root_ + "/plain/missing"));   /* Nothing there: the move itself fails. */
}

TEST_F(ConfinementMovesTest, cross_volume_move_attempts_only_rename_and_creates_no_destination)
{
  expect_cross_mount_rename_only("ANGELO_STARTUP_TEST_SECOND_VOLUME", false);
}

#ifndef _WIN32
TEST_F(ConfinementMovesTest, same_device_cross_mount_move_returns_the_rename_error_without_copying)
{
  expect_cross_mount_rename_only("ANGELO_STARTUP_TEST_SAME_DEVICE_MOUNT", true);
}
#endif

TEST_F(ConfinementMovesTest, native_moves_check_startup_names_in_the_carried_tree_and_its_destination)
{
  const std::string checkout = root_ + "/checkout";
  const std::string package = root_ + "/package";
  const std::string incoming = root_ + "/incoming";
  const std::string destination = root_ + "/metadata/.git/worktrees/topic";
  ASSERT_TRUE(BLI_dir_create_recursive((checkout + "/.git/hooks").c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive((package + "/tooling").c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(incoming.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive((root_ + "/metadata/.git/worktrees").c_str()));
  std::ofstream(package + "/tooling/.yarnrc.yml") << "fixture";
  std::ofstream(incoming + "/config") << "fixture";

  ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
  BLI_FileGate gate = {};
  gate.path_refused = BPY_angelo_guard_path_refused;
  gate.confined = BPY_angelo_guard_thread_confined;
  BLI_fileops_gate_set(&gate, BPY_angelo_guard_move_destination_refused);
  publish_fixture_root();
  BPY_angelo_guard_thread_enter(1);
  const int git_entry_move = BLI_rename((checkout + "/.git").c_str(), (root_ + "/git-away").c_str());
  const int package_entry_move = BLI_rename((package + "/tooling/.yarnrc.yml").c_str(),
                                           (root_ + "/config-away").c_str());
  const int repository_move = BLI_rename(checkout.c_str(), (root_ + "/other-checkout").c_str());
  const int package_move = BLI_path_move(package.c_str(), (root_ + "/other-package").c_str());
  const int into_metadata = BLI_rename(incoming.c_str(), destination.c_str());
  const int plain_move = BLI_rename((root_ + "/plain/project").c_str(), (root_ + "/other-project").c_str());
  BPY_angelo_guard_thread_leave(1);
  BLI_fileops_gate_set(nullptr);

  EXPECT_EQ(git_entry_move, -1);
  EXPECT_EQ(package_entry_move, -1);
  EXPECT_EQ(repository_move, 0);
  EXPECT_EQ(package_move, 0);
  EXPECT_EQ(into_metadata, -1);
  EXPECT_EQ(plain_move, 0);
  EXPECT_TRUE(BLI_exists((root_ + "/other-checkout/.git/hooks").c_str()));
  EXPECT_TRUE(BLI_exists((root_ + "/other-package/tooling/.yarnrc.yml").c_str()));
  EXPECT_TRUE(BLI_exists((incoming + "/config").c_str()));
  EXPECT_TRUE(BLI_exists((root_ + "/other-project/textures/a.png").c_str()));
}

#ifndef _WIN32
TEST_F(ConfinementMovesTest, native_copy_cannot_publish_an_executable_in_a_working_command_directory)
{
  const std::string checkout = root_ + "/work-tools";
  const std::string existing = checkout + "/notes.txt";
  const std::string executable = root_ + "/utility";
  const std::string notes = root_ + "/notes";
  ASSERT_TRUE(BLI_dir_create_recursive((checkout + "/.git").c_str()));
  std::ofstream(existing) << "original";
  std::ofstream(executable) << "fixture";
  std::ofstream(notes) << "ordinary copy";
  ASSERT_EQ(chmod(executable.c_str(), 0700), 0);
  const std::string existing_command = checkout + "/installed";
  std::ofstream(existing_command) << "original command";
  ASSERT_EQ(chmod(existing_command.c_str(), 0750), 0);
  const std::string source_link = root_ + "/source-link";
  ASSERT_EQ(symlink(notes.c_str(), source_link.c_str()), 0);
  StartupRegistration registration;
  registration.add_declared_command(checkout);
  registration.add(folders().os_startup_roots, checkout, true);

  ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
  BLI_FileGate gate = {};
  gate.path_refused = BPY_angelo_guard_path_refused;
  gate.confined = BPY_angelo_guard_thread_confined;
  BLI_fileops_gate_set(&gate, BPY_angelo_guard_move_destination_refused);
  publish_fixture_root();
  BPY_angelo_guard_thread_enter(1);
  const int executable_copy = BLI_copy(executable.c_str(), existing.c_str());
  const std::string fresh = checkout + "/new notes.txt";
  const int ordinary_copy = BLI_copy(notes.c_str(), fresh.c_str());
  const std::string linked_copy = checkout + "/linked notes.txt";
  const int ordinary_link_copy = BLI_copy(source_link.c_str(), linked_copy.c_str());
  const int command_copy = BLI_copy(source_link.c_str(), existing_command.c_str());
  FILE *stream = BLI_fopen(existing_command.c_str(), "r+b");
  if (stream != nullptr) {
    fclose(stream);
  }
  const int descriptor = BLI_open(existing_command.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0640);
  if (descriptor != -1) {
    close(descriptor);
  }
  const bool made_directory = BLI_dir_create_recursive((checkout + "/new directory").c_str());
  BPY_angelo_guard_thread_leave(1);
  BLI_fileops_gate_set(nullptr);

  EXPECT_EQ(executable_copy, -1);
  EXPECT_EQ(command_copy, -1);
  EXPECT_EQ(stream, nullptr);
  EXPECT_EQ(descriptor, -1);
  EXPECT_EQ(ordinary_copy, 0);
  EXPECT_EQ(ordinary_link_copy, 0);
  EXPECT_TRUE(made_directory);
  EXPECT_TRUE(BLI_exists(fresh.c_str()));
  struct stat info {};
  ASSERT_EQ(lstat(linked_copy.c_str(), &info), 0);
  EXPECT_TRUE(S_ISREG(info.st_mode));
  std::ifstream copied(linked_copy, std::ios::binary);
  EXPECT_EQ(std::string(std::istreambuf_iterator<char>(copied), {}), "ordinary copy");
  ASSERT_EQ(stat(existing_command.c_str(), &info), 0);
  EXPECT_EQ(info.st_mode & 0777, 0750);
  std::ifstream preserved(existing_command, std::ios::binary);
  EXPECT_EQ(std::string(std::istreambuf_iterator<char>(preserved), {}), "original command");
}
#endif

TEST_F(ConfinementMovesTest, a_root_angelo_moved_is_found_by_its_identity)
{
  /* Angelo's own code moves the folder holding a root: the root's path names nothing now, its identity still does. */
  ASSERT_EQ(std::rename((root_ + "/tmp").c_str(), (root_ + "/tmp-relocated").c_str()), 0);
  EXPECT_TRUE(refused(root_ + "/tmp-relocated"));
}

TEST_F(ConfinementMovesTest, a_private_name_counts_only_below_the_open_folder_that_holds_it)
{
  /* An open folder below the moved one: a privately named folder beside it is ordinary, one inside it is private. */
  const std::string project = root_ + "/project";
  BLI_dir_create_recursive((project + "/assets/claude-profile").c_str());
  /* The chat's folder below the moved one (a chat parent the test names there). */
  const std::string ws = project + "/" + CHAT;
  BLI_dir_create_recursive((ws + "/notes").c_str());
  folders_.chat_parents.add(project);
  EXPECT_FALSE(refused(project));
  BLI_dir_create_recursive((ws + "/notes/codex-profile").c_str());
  EXPECT_TRUE(refused(project));
  EXPECT_TRUE(refused(ws + "/notes"));
  EXPECT_FALSE(refused(project + "/assets"));
}

TEST_F(ConfinementMovesTest, a_private_name_counts_only_in_the_running_chats_own_folder)
{
  /* Below another chat's folder no name is private on its own: that whole folder is (judge refuses its move as a
   * write inside the private state folder); the move rule asks only where judge opens a folder, this chat's. */
  const std::string project = root_ + "/project2";
  BLI_dir_create_recursive((project + "/" + OTHER_CHAT + "/notes/codex-profile").c_str());
  folders_.chat_parents.add(project);
  EXPECT_FALSE(refused(project + "/" + OTHER_CHAT + "/notes"));
  EXPECT_TRUE(refused(workspace_ + "/proj")); /* This chat's own: the name is private there. */
  run_.reset();
  /* A region for no chat: no folder is open. Its move inside the state folder is judge's refusal (a write in a
   * private folder, ConfinementChatsTest), not a private name's. */
  EXPECT_FALSE(refused(workspace_ + "/proj"));
  EXPECT_EQ(folders_.judge(workspace_ + "/proj", true, -1, false), Refusal::Private);
}

TEST_F(ConfinementMovesTest, a_removed_roots_name_stays_protected_for_the_session)
{
  /* Roots are add-only for the process: its name keeps protecting the path, so the folder above it doesn't move,
   * until Angelo restarts (doc: "A script moves no protected folder"). Held job staging is retired instead. */
  ASSERT_EQ(BLI_delete((root_ + "/tmp/angelo-downloads").c_str(), true, true), 0);
  ASSERT_FALSE(BLI_exists((root_ + "/tmp/angelo-downloads").c_str()));
  EXPECT_TRUE(refused(root_ + "/tmp"));
}

TEST_F(ConfinementMovesTest, a_trailing_separator_names_the_entry_itself)
{
  EXPECT_TRUE(refused(root_ + "/tmp/"));
  EXPECT_FALSE(refused(root_ + "/plain/project/"));
  EXPECT_EQ(move_source_spelling(root_ + "/tmp//"), root_ + "/tmp");
  EXPECT_EQ(move_source_spelling("/"), "/");
}

TEST_F(ConfinementMovesTest, a_bare_name_is_looked_up_through_its_folder)
{
#ifdef _WIN32
  EXPECT_EQ(move_lookup_spelling("C:name", -1), "C:name"); /* Drive C's own working folder: as given. */
  EXPECT_EQ(move_lookup_spelling("name", -1), "name");
#else
  EXPECT_EQ(move_lookup_spelling("name", -1), "./name");
  EXPECT_EQ(move_lookup_spelling("name", 3), "name"); /* Relative to its descriptor's folder: as given. */
  EXPECT_EQ(move_lookup_spelling("a/name", -1), "a/name");
#endif
}

TEST_F(ConfinementMovesTest, the_refusal_says_what_it_is)
{
  const char *reason = folders_.move_refusal(root_ + "/tmp");
  ASSERT_NE(reason, nullptr);
  EXPECT_NE(std::string(reason).find("holds a folder Angelo protects"), std::string::npos);
}

TEST_F(ConfinementMovesTest, blenders_moves_refuse_a_destination_above_a_startup_root)
{
  const std::string rename_from = root_ + "/rename-from";
  const std::string move_from = root_ + "/move-from";
  const std::string protected_parent = root_ + "/destination";
  const std::string sibling = root_ + "/destination-sibling";
  ASSERT_TRUE(BLI_dir_create_recursive(rename_from.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(move_from.c_str()));
  std::ofstream(rename_from + "/note.txt") << "fixture";
  std::ofstream(move_from + "/note.txt") << "fixture";
  folders().os_startup_roots.add(protected_parent + "/profiles");

  ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
  BLI_FileGate gate = {};
  gate.path_refused = BPY_angelo_guard_path_refused;
  BLI_fileops_gate_set(&gate, BPY_angelo_guard_move_destination_refused);
  publish_fixture_root();
  BPY_angelo_guard_thread_enter(1);
  const int renamed = BLI_rename(rename_from.c_str(), protected_parent.c_str());
  const int rename_error = errno;
  const int moved = BLI_path_move(move_from.c_str(), protected_parent.c_str());
  const int move_error = errno;
  const int plain_move = BLI_rename(move_from.c_str(), sibling.c_str());
  BPY_angelo_guard_thread_leave(1);
  BLI_fileops_gate_set(nullptr);

  EXPECT_EQ(renamed, -1);
  EXPECT_EQ(rename_error, EACCES);
  EXPECT_EQ(moved, -1);
  EXPECT_EQ(move_error, EACCES);
  EXPECT_TRUE(BLI_exists((rename_from + "/note.txt").c_str()));
  EXPECT_FALSE(BLI_exists(protected_parent.c_str()));
  EXPECT_EQ(plain_move, 0);
  EXPECT_TRUE(BLI_exists((sibling + "/note.txt").c_str()));
}

}  // namespace blender::angelo_guard::tests
