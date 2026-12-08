/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Unit tests for pinned native file ownership retirement (`retire_owned_file`,
 * `bpy_angelo_guard_confine_owned.cc`).
 */

#include "testing/testing.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <string>
#include <vector>

#ifndef _WIN32
#  include <dirent.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard::tests {

namespace {

#ifndef _WIN32
class ConfinementOwnedFileTest : public testing::Test {
 protected:
  std::string root_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/') {
      base += '/';
    }
    root_ = base + "angelo-owned-" + std::to_string(std::rand());
    ASSERT_TRUE(BLI_dir_create_recursive(root_.c_str()));
  }

  void TearDown() override
  {
    BLI_delete(root_.c_str(), true, true);
  }

  std::string make_file(const std::string &name, const char *text)
  {
    const std::string path = root_ + "/" + name;
    std::ofstream(path, std::ios::binary) << text;
    return path;
  }

  static int open_fd_count()
  {
#  ifdef __APPLE__
    const char *fd_dir = "/dev/fd";
#  else
    const char *fd_dir = "/proc/self/fd";
#  endif
    DIR *dir = opendir(fd_dir);
    if (dir == nullptr) {
      return -1;
    }
    int count = 0;
    while (struct dirent *entry = readdir(dir)) {
      if (entry->d_name[0] >= '0' && entry->d_name[0] <= '9') {
        count++;
      }
    }
    closedir(dir);
    return count;
  }
};

TEST_F(ConfinementOwnedFileTest, retires_unlinked_and_displaced_files_and_keeps_live_records)
{
  const std::string live = make_file("live.gpl", "GIMP Palette\n");
  struct stat live_stat;
  ASSERT_EQ(lstat(live.c_str(), &live_stat), 0);

  const int fd_before = open_fd_count();
  ASSERT_GT(fd_before, 0);

  ASSERT_TRUE(record_owned(live));
  EXPECT_TRUE(owned_exactly(live));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Live file and zero inode must not be retired. */
  EXPECT_FALSE(retire_owned_file(live_stat.st_dev, 0));
  EXPECT_FALSE(retire_owned_file(live_stat.st_dev, live_stat.st_ino));
  EXPECT_TRUE(owned_exactly(live));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Replace `live` with a new owned file: retire displaced old identity while keeping the new one owned. */
  const std::string replacement = make_file("next.part", "GIMP Palette\nName: Next\n");
  struct stat repl_stat;
  ASSERT_EQ(lstat(replacement.c_str(), &repl_stat), 0);
  ASSERT_TRUE(record_owned(replacement));
  EXPECT_EQ(open_fd_count(), fd_before + 2);

  ASSERT_EQ(std::rename(replacement.c_str(), live.c_str()), 0);
  EXPECT_TRUE(retire_owned_file(live_stat.st_dev, live_stat.st_ino));
  EXPECT_FALSE(retire_owned_file(live_stat.st_dev, live_stat.st_ino));
  EXPECT_TRUE(owned_exactly(live));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Unlink the remaining file and retire its identity: descriptor count returns to baseline. */
  ASSERT_EQ(unlink(live.c_str()), 0);
  EXPECT_TRUE(retire_owned_file(repl_stat.st_dev, repl_stat.st_ino));
  EXPECT_FALSE(retire_owned_file(repl_stat.st_dev, repl_stat.st_ino));
  EXPECT_EQ(open_fd_count(), fd_before);
}

TEST_F(ConfinementOwnedFileTest, refuses_hard_linked_file_until_last_link_is_removed)
{
  const std::string original = make_file("orig.gpl", "palette");
  const std::string alias = root_ + "/alias.gpl";
  ASSERT_EQ(link(original.c_str(), alias.c_str()), 0);
  struct stat st;
  ASSERT_EQ(lstat(original.c_str(), &st), 0);
  ASSERT_EQ(st.st_nlink, 2u);

  const int fd_before = open_fd_count();
  ASSERT_TRUE(record_owned(original));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Removing one link leaves a surviving link: must NOT retire. */
  ASSERT_EQ(unlink(original.c_str()), 0);
  EXPECT_FALSE(retire_owned_file(st.st_dev, st.st_ino));
  EXPECT_TRUE(owned_exactly(alias));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Removing the last link drops st_nlink to 0: now retirement closes the fd and erases the record. */
  ASSERT_EQ(unlink(alias.c_str()), 0);
  EXPECT_TRUE(retire_owned_file(st.st_dev, st.st_ino));
  EXPECT_EQ(open_fd_count(), fd_before);
}

TEST_F(ConfinementOwnedFileTest, refuses_to_retire_directories)
{
  const std::string dir = root_ + "/owned-dir";
  ASSERT_TRUE(BLI_dir_create_recursive(dir.c_str()));
  struct stat dir_stat;
  ASSERT_EQ(lstat(dir.c_str(), &dir_stat), 0);

  const int fd_before = open_fd_count();
  ASSERT_TRUE(record_owned(dir));
  EXPECT_TRUE(owned_exactly(dir));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Neither a live directory nor an unlinked directory may retire via retire_owned_file. */
  EXPECT_FALSE(retire_owned_file(dir_stat.st_dev, dir_stat.st_ino));
  EXPECT_TRUE(owned_exactly(dir));
  ASSERT_EQ(rmdir(dir.c_str()), 0);
  EXPECT_FALSE(retire_owned_file(dir_stat.st_dev, dir_stat.st_ino));
  EXPECT_EQ(open_fd_count(), fd_before + 1);

  /* Directory retirement/release frees the held descriptor cleanly. */
  ASSERT_TRUE(release_owned_directory(dir_stat.st_dev, dir_stat.st_ino));
  EXPECT_EQ(open_fd_count(), fd_before);
}

TEST_F(ConfinementOwnedFileTest, refuses_unpinned_identity_only_records)
{
  EXPECT_TRUE(test_retire_file_refuses_unpinned());
}

TEST_F(ConfinementOwnedFileTest, latches_close_uncertain_on_close_error)
{
  const std::string victim = make_file("latch.part", "payload");
  EXPECT_TRUE(test_retire_file_close_error_latch(victim));
}

TEST_F(ConfinementOwnedFileTest, retires_many_unlinked_files_in_one_batch_pass_and_keeps_live_and_dirs)
{
  const int fd_before = open_fd_count();
  ASSERT_GT(fd_before, 0);

  std::vector<std::string> paths;
  std::vector<FileIdentity> ids;
  for (int i = 0; i < 20; ++i) {
    const std::string path = make_file("batch-" + std::to_string(i) + ".png", "pixel");
    struct stat st;
    ASSERT_EQ(lstat(path.c_str(), &st), 0);
    ASSERT_TRUE(record_owned(path));
    paths.push_back(path);
    ids.push_back(FileIdentity{static_cast<long long>(st.st_dev), static_cast<uint64_t>(st.st_ino)});
  }

  /* Add a hard-linked file (unlink 1 of 2 links) and two directories (1 live, 1 rmdir'd). */
  const std::string linked = make_file("batch-linked.gpl", "pal");
  const std::string alias = root_ + "/batch-alias.gpl";
  ASSERT_EQ(link(linked.c_str(), alias.c_str()), 0);
  struct stat linked_st;
  ASSERT_EQ(lstat(linked.c_str(), &linked_st), 0);
  ASSERT_TRUE(record_owned(linked));
  ASSERT_EQ(unlink(linked.c_str()), 0);
  const FileIdentity linked_id{static_cast<long long>(linked_st.st_dev),
                               static_cast<uint64_t>(linked_st.st_ino)};

  const std::string live_dir = root_ + "/batch-live-dir";
  const std::string dead_dir = root_ + "/batch-dead-dir";
  ASSERT_TRUE(BLI_dir_create_recursive(live_dir.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(dead_dir.c_str()));
  struct stat live_dir_st, dead_dir_st;
  ASSERT_EQ(lstat(live_dir.c_str(), &live_dir_st), 0);
  ASSERT_EQ(lstat(dead_dir.c_str(), &dead_dir_st), 0);
  ASSERT_TRUE(record_owned(live_dir));
  ASSERT_TRUE(record_owned(dead_dir));
  ASSERT_EQ(rmdir(dead_dir.c_str()), 0);
  EXPECT_EQ(open_fd_count(), fd_before + 23);

  /* Unlink 12 of the 20 regular files; keep the remaining 8 live. */
  std::vector<FileIdentity> expected_retired;
  for (int i = 0; i < 12; ++i) {
    ASSERT_EQ(unlink(paths[i].c_str()), 0);
    expected_retired.push_back(ids[i]);
  }
  std::sort(expected_retired.begin(), expected_retired.end());

  /* Include duplicates, zero inode, unknown identity, hard-linked file, and both directories. */
  std::vector<FileIdentity> query = ids;
  query.push_back(ids[0]);
  query.push_back(FileIdentity{ids[0].dev, 0});
  query.push_back(FileIdentity{ids[0].dev, 999999999ULL});
  query.push_back(linked_id);
  query.push_back(FileIdentity{static_cast<long long>(live_dir_st.st_dev),
                               static_cast<uint64_t>(live_dir_st.st_ino)});
  query.push_back(FileIdentity{static_cast<long long>(dead_dir_st.st_dev),
                               static_cast<uint64_t>(dead_dir_st.st_ino)});

  std::vector<FileIdentity> retired = retire_owned_files(query);
  std::sort(retired.begin(), retired.end());
  EXPECT_EQ(retired, expected_retired);
  EXPECT_EQ(open_fd_count(), fd_before + 11);

  /* Second identical pass retires nothing. */
  EXPECT_TRUE(retire_owned_files(query).empty());

  /* All 8 remaining live files, the hard-linked alias, and the live directory remain owned. */
  for (int i = 12; i < 20; ++i) {
    EXPECT_TRUE(owned_exactly(paths[i]));
  }
  EXPECT_TRUE(owned_exactly(alias));
  EXPECT_TRUE(owned_exactly(live_dir));

  /* Unlink remaining regular files + alias and retire them in one batch pass, then release dirs. */
  std::vector<FileIdentity> final_expected;
  for (int i = 12; i < 20; ++i) {
    ASSERT_EQ(unlink(paths[i].c_str()), 0);
    final_expected.push_back(ids[i]);
  }
  ASSERT_EQ(unlink(alias.c_str()), 0);
  final_expected.push_back(linked_id);
  std::sort(final_expected.begin(), final_expected.end());

  std::vector<FileIdentity> final_retired = retire_owned_files(query);
  std::sort(final_retired.begin(), final_retired.end());
  EXPECT_EQ(final_retired, final_expected);
  ASSERT_TRUE(release_owned_directory(live_dir_st.st_dev, live_dir_st.st_ino));
  ASSERT_TRUE(release_owned_directory(dead_dir_st.st_dev, dead_dir_st.st_ino));
  EXPECT_EQ(open_fd_count(), fd_before);
}

TEST_F(ConfinementOwnedFileTest, batch_pass_preserves_live_unpinned_and_latched_close_error_records)
{
  const std::string retire_victim = make_file("batch-retire.part", "gone");
  const std::string latch_victim = make_file("batch-latch.part", "fail-close");
  const std::string live_file = make_file("batch-live.part", "stay");
  EXPECT_TRUE(test_retire_files_batch_mixed(retire_victim, latch_victim, live_file));
}
#endif

}  // namespace

}  // namespace blender::angelo_guard::tests
