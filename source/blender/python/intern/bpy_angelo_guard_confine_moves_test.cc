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

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <memory>
#include <string>

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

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
    BLI_delete(root_.c_str(), true, true);
  }

  bool refused(const std::string &path)
  {
    return folders_.move_refusal(path) != nullptr;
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

}  // namespace blender::angelo_guard::tests
