/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Each chat's own folder (doc/angelo/script_confinement.rst, "Each chat's own folder"): inside the private state
 * folder, `<chats>/<chat id>` is open to a confined region only while it runs for that chat. Another chat's folder,
 * a region that runs for no chat, a spelling that climbs out of the folder, a private name below it and a chat id
 * that is not one are all refused. What a region leaves (a trampoline, a job) keeps its own chat and never borrows
 * the chat of a region it is called in.
 */

#include "testing/testing.h"

#include <cstdlib>
#include <fstream>
#include <string>

#ifndef _WIN32
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

namespace blender::angelo_guard::tests {

static const std::string CHAT_A = "0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6b";
static const std::string CHAT_B = "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b";

class ConfinementChatsTest : public testing::Test {
 protected:
  std::string root_, state_, chats_, a_, b_, legacy_;
  Folders folders_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = base + "angelo-confine-chats-" + unique_test_name();
    state_ = root_ + "/State";
    chats_ = state_ + "/workspaces";
    a_ = chats_ + "/" + CHAT_A;
    b_ = chats_ + "/" + CHAT_B;
    legacy_ = state_ + "/workspace";
    for (const std::string &folder : {a_ + "/claude-profile", b_, legacy_}) {
      BLI_dir_create_recursive(folder.c_str());
    }
    std::ofstream(a_ + "/notes.txt") << "chat A";
    std::ofstream(b_ + "/notes.txt") << "chat B";
    std::ofstream(state_ + "/sessions.json") << "{}";
    folders_.private_roots.add(state_);
    folders_.chat_parents.add(chats_);
    folders_.open_private_names.add("claude-profile");
  }

  void TearDown() override
  {
    BLI_delete(root_.c_str(), true, true);
  }

  Refusal judge(const std::string &path, bool write = false, bool link = false)
  {
    return folders_.judge(path, write, -1, link);
  }
};

TEST_F(ConfinementChatsTest, a_chat_id_is_a_canonical_uuid_and_nothing_else)
{
  EXPECT_GT(chat_handle(CHAT_A), 0);
  EXPECT_EQ(chat_handle(CHAT_A), chat_handle(CHAT_A)); /* Interned once. */
  EXPECT_NE(chat_handle(CHAT_A), chat_handle(CHAT_B));
  EXPECT_EQ(chat_id_of(chat_handle(CHAT_A)), CHAT_A);
  for (const std::string &not_one : {std::string(""),
                                     std::string(".."),
                                     std::string("../workspace"),
                                     std::string("0A7F1C3E-5B2D-4E6F-8A9B-1C2D3E4F5A6B"), /* Another spelling. */
                                     std::string("0a7f1c3e5b2d4e6f8a9b1c2d3e4f5a6b"),
                                     CHAT_A + "/x",
                                     std::string("0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6/")})
  {
    EXPECT_EQ(chat_handle(not_one), 0) << not_one;
  }
  EXPECT_EQ(chat_id_of(0), "");
  EXPECT_EQ(chat_id_of(1 << 20), "");
}

TEST_F(ConfinementChatsTest, no_chat_folder_is_open_to_a_region_that_runs_for_no_chat)
{
  ASSERT_EQ(run_chat(), 0);
  EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::Private);
  EXPECT_EQ(judge(b_ + "/notes.txt", true), Refusal::Private);
  EXPECT_EQ(judge(legacy_ + "/old.txt"), Refusal::Private); /* The earlier shared folder is no one's now. */
}

TEST_F(ConfinementChatsTest, a_chat_uses_its_own_folder_and_never_another_chats)
{
  const RunChat scope(chat_handle(CHAT_A));
  EXPECT_EQ(run_chat(), chat_handle(CHAT_A));
  EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::None);
  EXPECT_EQ(judge(a_ + "/notes.txt", true), Refusal::None);
  EXPECT_EQ(judge(a_ + "/renders/new/frame.png", true), Refusal::None);
  EXPECT_EQ(judge(a_), Refusal::None);
  /* The folder itself: made or removed by its chat, never replaced by a move or a link (NIT-8); a writer ensuring
   * its parent exists (mkdir) is no change of it. */
  EXPECT_EQ(folders_.judge(a_, true, -1, false, Change::Metadata), Refusal::None);
  EXPECT_EQ(folders_.judge(a_, true, -1, false, Change::Moved), Refusal::Private);
  EXPECT_EQ(folders_.judge(a_ + "/", true, -1, false, Change::Linked), Refusal::Private);
  EXPECT_EQ(folders_.judge(a_ + "/renders", true, -1, false, Change::Moved), Refusal::None);
  /* Chat B's files: neither read nor written, by any spelling. */
  EXPECT_EQ(judge(b_ + "/notes.txt"), Refusal::Private);
  EXPECT_EQ(judge(b_ + "/notes.txt", true), Refusal::Private);
  EXPECT_EQ(judge(a_ + "/../" + CHAT_B + "/notes.txt"), Refusal::Private);
  EXPECT_EQ(judge(b_), Refusal::Private);
  EXPECT_EQ(judge(chats_), Refusal::Private);
  /* Beside and above it: the state folder; below it, a private name. */
  EXPECT_EQ(judge(a_ + "/../../sessions.json"), Refusal::Private);
  EXPECT_EQ(judge(a_ + "/claude-profile/auth.json"), Refusal::Private);
  EXPECT_EQ(judge(legacy_ + "/old.txt"), Refusal::Private);
  /* A new link from its folder may not point into another chat's. */
  EXPECT_EQ(judge(b_ + "/notes.txt", false, true), Refusal::Private);
}

TEST_F(ConfinementChatsTest, a_steered_write_reaches_only_the_writing_chats_folder)
{
  /* A writer on a path a script set (the break-it of 20b6e6f205f, MUST-2): judged for the chat its job began for. */
  const int a = chat_handle(CHAT_A);
  EXPECT_EQ(folders_.steered(a_ + "/renders/frame.png", a), Refusal::None);
  EXPECT_EQ(folders_.steered(b_ + "/notes.txt", a), Refusal::Private);
  EXPECT_EQ(folders_.steered(a_ + "/notes.txt", 0), Refusal::Private); /* The person's later render: no chat's. */
  EXPECT_EQ(folders_.steered(state_ + "/sessions.json", a), Refusal::Private);
  EXPECT_EQ(folders_.steered(a_ + "/claude-profile/auth.json", a), Refusal::Private);
  EXPECT_EQ(folders_.steered(legacy_ + "/old.txt", a), Refusal::Private);
}

TEST_F(ConfinementChatsTest, a_deleted_chats_leftovers_run_for_no_chat)
{
  /* What a deleted chat left (a timer, a thread, a job) holds its old handle (the break-it of 20b6e6f205f,
   * SHOULD-1); a restored chat gets a new one. Its own retired id, so no other test shares the handle. */
  const std::string gone = "5d4c3b2a-1f0e-4d9c-8b7a-6f5e4d3c2b1a";
  BLI_dir_create_recursive((chats_ + "/" + gone).c_str());
  const int old = chat_handle(gone);
  chat_retire(gone);
  EXPECT_EQ(chat_id_of(old), "");
  {
    const RunChat scope(old);
    EXPECT_EQ(run_chat(), 0);
    EXPECT_EQ(judge(chats_ + "/" + gone + "/notes.txt", true), Refusal::Private);
  }
  EXPECT_EQ(folders_.steered(chats_ + "/" + gone + "/frame.png", old), Refusal::Private);
  const int restored = chat_handle(gone);
  EXPECT_NE(restored, old);
  const RunChat scope(restored);
  EXPECT_EQ(judge(chats_ + "/" + gone + "/notes.txt", true), Refusal::None);
}

TEST_F(ConfinementChatsTest, a_scope_begun_before_the_delete_loses_the_folder_at_once)
{
  /* A thread whose scope began before the chat was deleted (a script's thread loop, a job's thread) drops the folder
   * at its next judgement, not when its scope ends (the review of 84b94a1a65c, S1). Its own id, as above. */
  const std::string gone = "6e5d4c3b-2a1f-4e0d-9c8b-7a6f5e4d3c2b";
  BLI_dir_create_recursive((chats_ + "/" + gone).c_str());
  const RunChat scope(chat_handle(gone));
  ASSERT_EQ(judge(chats_ + "/" + gone + "/tick.txt", true), Refusal::None);
  ASSERT_FALSE(run_chat_key().empty());
  chat_retire(gone);
  EXPECT_EQ(run_chat(), 0);
  EXPECT_TRUE(run_chat_key().empty());
  EXPECT_EQ(judge(chats_ + "/" + gone + "/tick.txt", true), Refusal::Private);
}

#ifndef _WIN32
TEST_F(ConfinementChatsTest, a_link_in_its_own_folder_does_not_reach_another_chats)
{
  ASSERT_EQ(symlink((b_ + "/notes.txt").c_str(), (a_ + "/alias").c_str()), 0);
  ASSERT_EQ(symlink(b_.c_str(), (a_ + "/folder-link").c_str()), 0);
  const RunChat scope(chat_handle(CHAT_A));
  EXPECT_EQ(judge(a_ + "/alias"), Refusal::Private);
  EXPECT_EQ(judge(a_ + "/folder-link/notes.txt", true), Refusal::Private);
}
#endif

TEST_F(ConfinementChatsTest, scopes_nest_and_end)
{
  {
    const RunChat a(chat_handle(CHAT_A));
    {
      const RunChat b(chat_handle(CHAT_B));
      EXPECT_EQ(judge(b_ + "/notes.txt"), Refusal::None);
      EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::Private);
    }
    EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::None);
    EXPECT_EQ(judge(b_ + "/notes.txt"), Refusal::Private);
  }
  EXPECT_EQ(run_chat(), 0);
  EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::Private);
  {
    const RunChat unknown(1 << 20); /* A handle nothing interned runs for no chat. */
    EXPECT_EQ(run_chat(), 0);
    EXPECT_EQ(judge(a_ + "/notes.txt"), Refusal::Private);
  }
}

TEST_F(ConfinementChatsTest, left_code_keeps_its_own_chat_and_never_borrows_anothers)
{
  const int a = chat_handle(CHAT_A), b = chat_handle(CHAT_B);
  EXPECT_EQ(run_chat_for(a, false), a); /* A timer or handler at the top of a thread: its own chat. */
  EXPECT_EQ(run_chat_for(0, false), 0);
  const RunChat scope(b);
  EXPECT_EQ(run_chat_for(b, true), b); /* Called inside a region of its own chat. */
  EXPECT_EQ(run_chat_for(a, true), 0); /* Chat A's handler called from chat B's script: neither folder. */
  EXPECT_EQ(run_chat_for(0, true), 0);
}

TEST_F(ConfinementChatsTest, a_chat_folder_is_never_recorded_whole)
{
  /* A folder recorded whole as a script's holds no root: the parent and each chat's folder are roots. */
  const auto folder_key = [](const std::string &folder) { return key(resolve(folder).value_or(folder)); };
  EXPECT_FALSE(folders_.compactable(folder_key(chats_)));
  EXPECT_FALSE(folders_.compactable(folder_key(a_)));
  EXPECT_FALSE(folders_.compactable(folder_key(state_)));
  BLI_dir_create_recursive((a_ + "/renders").c_str());
  EXPECT_TRUE(folders_.compactable(folder_key(a_ + "/renders")));
}

}  // namespace blender::angelo_guard::tests
