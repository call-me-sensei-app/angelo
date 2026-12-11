/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <cerrno>
#include <climits>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <sys/stat.h>
#include <vector>
#ifdef WIN32
#  include <io.h>
#else
#  include <unistd.h>
#endif

#include "testing/testing.h"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_system.hh"
#include "BLI_tempfile.hh"
#include "BLI_threads.hh"

#include BLI_SYSTEM_PID_H

namespace blender::tests {

/*
 * General `BLI_fileops.hh` tests.
 */

class FileOpsTest : public testing::Test {
 public:
  /* The base temp directory for all tests using this helper class. Absolute path. */
  std::string temp_dir;

  void SetUp() override
  {
    char temp_dir_c[FILE_MAX];
    BLI_temp_directory_path_get(temp_dir_c, sizeof(temp_dir_c));

    temp_dir = std::string(temp_dir_c) + SEP_STR + "blender_fileops_test_" +
               std::to_string(getpid());
    if (!BLI_exists(temp_dir.c_str())) {
      BLI_dir_create_recursive(temp_dir.c_str());
    }
  }

  void TearDown() override
  {
    if (BLI_exists(temp_dir.c_str())) {
      BLI_delete(temp_dir.c_str(), true, true);
    }
  }

  /** The number of a descriptor that was open a moment ago and is closed now. */
  int closed_descriptor()
  {
    const std::string filepath = temp_dir + SEP_STR + "closed.bin";
    const int file = BLI_open(filepath.c_str(), O_BINARY | O_RDWR | O_CREAT, 0666);
    EXPECT_NE(file, -1);
    if (file != -1) {
      EXPECT_EQ(close(file), 0);
    }
    return file;
  }
};

TEST_F(FileOpsTest, rename)
{
  const std::string file_name_src = "test_file_src.txt";
  const std::string file_name_dst = "test_file_dst.txt";

  const std::string test_filepath_src = temp_dir + SEP_STR + file_name_src;
  const std::string test_filepath_dst = temp_dir + SEP_STR + file_name_dst;

  ASSERT_FALSE(BLI_exists(test_filepath_src.c_str()));
  ASSERT_FALSE(BLI_exists(test_filepath_dst.c_str()));
  BLI_file_touch(test_filepath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));

  /* `test_filepath_dst` does not exist, so regular rename should succeed. */
  ASSERT_EQ(0, BLI_rename(test_filepath_src.c_str(), test_filepath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_filepath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_filepath_dst.c_str()));

  BLI_file_touch(test_filepath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));

  /* `test_filepath_dst` does exist now, so regular rename should fail. */
  ASSERT_NE(0, BLI_rename(test_filepath_src.c_str(), test_filepath_dst.c_str()));
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_filepath_dst.c_str()));

  BLI_file_touch(test_filepath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));

  /* `test_filepath_dst` does exist now, but overwrite rename should succeed on all systems. */
  ASSERT_EQ(0, BLI_rename_overwrite(test_filepath_src.c_str(), test_filepath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_filepath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_filepath_dst.c_str()));

  BLI_file_touch(test_filepath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));

  /* Keep `test_filepath_dst` read-open before attempting to rename `test_filepath_src` to
   * `test_filepath_dst`.
   *
   * This is expected to succeed on Unix, but fail on Windows. */
  int fd_dst = BLI_open(test_filepath_dst.c_str(), O_BINARY | O_RDONLY, 0);
#ifdef WIN32
  ASSERT_NE(0, BLI_rename_overwrite(test_filepath_src.c_str(), test_filepath_dst.c_str()));
  ASSERT_TRUE(BLI_exists(test_filepath_src.c_str()));
#else
  ASSERT_EQ(0, BLI_rename_overwrite(test_filepath_src.c_str(), test_filepath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_filepath_src.c_str()));
#endif
  ASSERT_TRUE(BLI_exists(test_filepath_dst.c_str()));

  close(fd_dst);

  /*
   * Check directory renaming.
   */

  const std::string dir_name_src = "test_dir_src";
  const std::string dir_name_dst = "test_dir_dst";

  const std::string test_dirpath_src = temp_dir + SEP_STR + dir_name_src;
  const std::string test_dirpath_dst = temp_dir + SEP_STR + dir_name_dst;

  BLI_dir_create_recursive(test_dirpath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));

  /* `test_dirpath_dst` does not exist, so regular rename should succeed. */
  ASSERT_EQ(0, BLI_rename(test_dirpath_src.c_str(), test_dirpath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_dirpath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_dst.c_str()));

  BLI_dir_create_recursive(test_dirpath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));

  /* `test_dirpath_dst` now exists, so regular rename should fail. */
  ASSERT_NE(0, BLI_rename(test_dirpath_src.c_str(), test_dirpath_dst.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_dst.c_str()));

  /* `test_dirpath_dst` now exists, but is empty, so overwrite rename should succeed. */
  ASSERT_EQ(0, BLI_rename_overwrite(test_dirpath_src.c_str(), test_dirpath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_dirpath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_dst.c_str()));

  BLI_dir_create_recursive(test_dirpath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));

  const std::string test_dir_filepath_src = test_dirpath_src + SEP_STR + file_name_src;
  const std::string test_dir_filepath_dst = test_dirpath_dst + SEP_STR + file_name_dst;

  ASSERT_FALSE(BLI_exists(test_dir_filepath_src.c_str()));
  ASSERT_FALSE(BLI_exists(test_dir_filepath_dst.c_str()));
  BLI_file_touch(test_dir_filepath_src.c_str());
  ASSERT_TRUE(BLI_exists(test_dir_filepath_src.c_str()));

  /* `test_dir_filepath_src` does not exist, so regular rename should succeed. */
  ASSERT_EQ(0, BLI_rename(test_dir_filepath_src.c_str(), test_dir_filepath_dst.c_str()));
  ASSERT_FALSE(BLI_exists(test_dir_filepath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dir_filepath_dst.c_str()));

  /* `test_dirpath_dst` exists and is not empty, so regular rename should fail. */
  ASSERT_NE(0, BLI_rename(test_dirpath_src.c_str(), test_dirpath_dst.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_dst.c_str()));

  /* `test_dirpath_dst` exists and is not empty, so even overwrite rename should fail. */
  ASSERT_NE(0, BLI_rename_overwrite(test_dirpath_src.c_str(), test_dirpath_dst.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_src.c_str()));
  ASSERT_TRUE(BLI_exists(test_dirpath_dst.c_str()));
}

TEST_F(FileOpsTest, dir_create_recursive)
{
  const std::string dir_path = this->temp_dir + SEP_STR + "dir-to-create";
  const std::string subdir_path = dir_path + SEP_STR + "subdir";

  ASSERT_FALSE(BLI_exists(dir_path.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(subdir_path.c_str()));
  ASSERT_TRUE(BLI_exists(subdir_path.c_str()));

  ASSERT_TRUE(BLI_dir_create_recursive(subdir_path.c_str()))
      << "Creating an already-existing directory should be fine";

  const std::string subfile_path = dir_path + SEP_STR + "some_file.txt";
  ASSERT_TRUE(BLI_file_touch(subfile_path.c_str()));
  ASSERT_FALSE(BLI_dir_create_recursive(subfile_path.c_str()))
      << "Creating a directory that already exists as file should return an error status";
}

/*
 * The confinement's file gate (Angelo): a move or a trash the gate refuses for what it would carry leaves both names
 * as they were, and is asked what it carries before either name is judged (so a refused move notes nothing).
 */

static int gate_name_checks = 0;
static int gate_carry_checks = 0;

static bool gate_test_refused(const char * /*path*/, BLI_FileOperation /*operation*/, int /*mode*/)
{
  gate_name_checks++;
  return false;
}

static bool gate_test_move_refused(const char *from)
{
  gate_carry_checks++;
  return strstr(from, "carries-protected") != nullptr;
}

TEST(fileops, gate_refuses_what_a_move_or_trash_carries)
{
  BLI_FileGate gate = {};
  gate.path_refused = gate_test_refused;
  gate.move_refused = gate_test_move_refused;
  char temp[FILE_MAX];
  BLI_temp_directory_path_get(temp, sizeof(temp));
  const std::string base = std::string(temp) + SEP_STR + "angelo-gate-move-" +
                           std::to_string(int(getpid()));
  const std::string held = base + SEP_STR + "carries-protected";
  const std::string plain = base + SEP_STR + "plain";
  ASSERT_TRUE(BLI_dir_create_recursive((held + SEP_STR + "inner").c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(plain.c_str()));

  BLI_fileops_gate_set(&gate);
  gate_name_checks = gate_carry_checks = 0;
  const int moved = BLI_rename(held.c_str(), (base + SEP_STR + "moved").c_str());
  const int names_judged = gate_name_checks;
  const char *message = nullptr;
  const int trashed = BLI_delete_soft(held.c_str(), &message);
  const int plain_moved = BLI_rename(plain.c_str(), (base + SEP_STR + "plain-moved").c_str());
  BLI_fileops_gate_set(nullptr);

  EXPECT_EQ(moved, -1);
  EXPECT_EQ(names_judged, 0) << "what the move carries is asked before either name";
  EXPECT_EQ(trashed, -1);
  EXPECT_NE(message, nullptr);
  EXPECT_TRUE(BLI_is_dir((held + SEP_STR + "inner").c_str()));
  EXPECT_FALSE(BLI_exists((base + SEP_STR + "moved").c_str()));
  EXPECT_EQ(plain_moved, 0) << "a move the gate admits goes ahead";
  EXPECT_TRUE(BLI_is_dir((base + SEP_STR + "plain-moved").c_str()));
  EXPECT_GE(gate_carry_checks, 3);
  BLI_delete(base.c_str(), true, true);
}

#ifndef WIN32
static int gate_test_open_descriptor_calls = 0;
static bool gate_test_open_descriptor_refuse = false;

static bool gate_test_confined_true()
{
  return true;
}

static int gate_test_open_descriptor_impl(const char *path, const int flags, const int mode)
{
  gate_test_open_descriptor_calls++;
  if (gate_test_open_descriptor_refuse) {
    errno = EACCES;
    return -1;
  }
  return open(path, flags, mode);
}

TEST(fileops, confined_fopen_gzopen_and_copy_use_pinned_open_descriptor)
{
  /* OP1-25: Confined POSIX BLI_fopen, BLI_gzopen, and BLI_copy route writes through
   * gate->open_descriptor rather than raw pathname fopen/gzopen. */
  BLI_FileGate gate = {};
  gate.path_refused = gate_test_refused;
  gate.confined = gate_test_confined_true;
  gate.open_descriptor = gate_test_open_descriptor_impl;

  char temp[FILE_MAX];
  BLI_temp_directory_path_get(temp, sizeof(temp));
  const std::string base = std::string(temp) + SEP_STR + "angelo-gate-pin-" +
                           std::to_string(int(getpid()));
  ASSERT_TRUE(BLI_dir_create_recursive(base.c_str()));
  const std::string f_path = base + SEP_STR + "a.txt";
  const std::string g_path = base + SEP_STR + "b.gz";
  const std::string c_path = base + SEP_STR + "c.txt";

  BLI_fileops_gate_set(&gate);
  gate_test_open_descriptor_calls = 0;
  gate_test_open_descriptor_refuse = false;

  FILE *fp = BLI_fopen(f_path.c_str(), "wb");
  ASSERT_NE(fp, nullptr);
  EXPECT_EQ(gate_test_open_descriptor_calls, 1);
  fputs("hello", fp);
  fclose(fp);

  const int copy_res = BLI_copy(f_path.c_str(), c_path.c_str());
  EXPECT_EQ(copy_res, 0);
  EXPECT_EQ(gate_test_open_descriptor_calls, 2);

  gate_test_open_descriptor_refuse = true;
  void *gz = BLI_gzopen(g_path.c_str(), "wb");
  EXPECT_EQ(gz, nullptr);
  EXPECT_EQ(gate_test_open_descriptor_calls, 3);

  BLI_fileops_gate_set(nullptr);
  gate_test_open_descriptor_refuse = false;
  BLI_delete(base.c_str(), true, true);
}
#endif

/*
 * fstream tests.
 */

TEST(fileops, fstream_open_string_filename)
{
  const std::string test_files_dir = flags_test_asset_dir();
  if (test_files_dir.empty()) {
    FAIL();
  }

  const std::string filepath = test_files_dir + "/asset_library/новый/blender_assets.cats.txt";
  fstream in(filepath, std::ios_base::in);
  ASSERT_TRUE(in.is_open()) << "could not open " << filepath;
  in.close(); /* This should not crash. */

  /* Reading the file not tested here. That's deferred to `std::fstream` anyway. */
}

TEST(fileops, fstream_open_charptr_filename)
{
  const std::string test_files_dir = flags_test_asset_dir();
  if (test_files_dir.empty()) {
    FAIL();
  }

  const std::string filepath_str = test_files_dir + "/asset_library/новый/blender_assets.cats.txt";
  const char *filepath = filepath_str.c_str();
  fstream in(filepath, std::ios_base::in);
  ASSERT_TRUE(in.is_open()) << "could not open " << filepath;
  in.close(); /* This should not crash. */

  /* Reading the file not tested here. That's deferred to `std::fstream` anyway. */
}

/*
 * Current Directory operations tests.
 */

class ChangeWorkingDirectoryTest : public testing::Test {
 public:
  std::string test_temp_dir;

  void SetUp() override
  {
    /* Must use because BLI_change_working_dir() checks that we are on the main thread. */
    BLI_threadapi_init();
  }

  void TearDown() override
  {
    if (!test_temp_dir.empty()) {
      BLI_delete(test_temp_dir.c_str(), true, false);
    }

    BLI_threadapi_exit();
  }

  /* Make a pseudo-unique file name file within the temp directory in a cross-platform manner. */
  static std::string make_pseudo_unique_temp_filename()
  {
    char temp_dir[FILE_MAX];
    BLI_temp_directory_path_get(temp_dir, sizeof(temp_dir));

    const std::string directory_name = "blender_test_" + std::to_string(getpid());

    char filepath[FILE_MAX];
    BLI_path_join(filepath, sizeof(filepath), temp_dir, directory_name.c_str());

    return filepath;
  }
};

TEST_F(ChangeWorkingDirectoryTest, change_working_directory)
{
  char original_cwd_buff[FILE_MAX];
  char *original_cwd = BLI_current_working_dir(original_cwd_buff, sizeof(original_cwd_buff));

  ASSERT_FALSE(original_cwd == nullptr) << "Unable to get the current working directory.";
  /* While some implementation of `getcwd` (or similar) may return allocated memory in some cases,
   * in the context of `BLI_current_working_dir` usages, this is not expected and should not
   * happen. */
  ASSERT_TRUE(original_cwd == original_cwd_buff)
      << "Returned CWD path unexpectedly different than given char buffer.";

  std::string temp_file_name = make_pseudo_unique_temp_filename();
  test_temp_dir = temp_file_name + "_новый";

  if (BLI_exists(test_temp_dir.c_str())) {
    BLI_delete(test_temp_dir.c_str(), true, false);
  }

  ASSERT_FALSE(BLI_change_working_dir(test_temp_dir.c_str()))
      << "changing directory to a non-existent directory is expected to fail.";

  ASSERT_TRUE(BLI_dir_create_recursive(test_temp_dir.c_str()))
      << "temporary directory should have been created successfully.";

  ASSERT_TRUE(BLI_change_working_dir(test_temp_dir.c_str()))
      << "temporary directory should succeed changing directory.";

  char new_cwd_buff[FILE_MAX];
  char *new_cwd = BLI_current_working_dir(new_cwd_buff, sizeof(new_cwd_buff));
  ASSERT_FALSE(new_cwd == nullptr) << "Unable to get the current working directory.";
  ASSERT_TRUE(new_cwd == new_cwd_buff)
      << "Returned CWD path unexpectedly different than given char buffer.";

#ifdef __APPLE__
  /* The name returned by `std::tmpnam` is fine but the Apple OS method
   * picks the true var folder, not the alias, meaning the below
   * comparison always fails unless we prepend with the correct value. */
  test_temp_dir = "/private" + test_temp_dir;
#endif  // #ifdef __APPLE__

  ASSERT_EQ(BLI_path_cmp_normalized(new_cwd, test_temp_dir.c_str()), 0)
      << "the path of the current working directory should equal the path of the temporary "
         "directory that was created.";

  ASSERT_TRUE(BLI_change_working_dir(original_cwd))
      << "changing directory back to the original working directory should succeed.";

  char final_cwd_buff[FILE_MAX];
  char *final_cwd = BLI_current_working_dir(final_cwd_buff, sizeof(final_cwd_buff));
  ASSERT_FALSE(final_cwd == nullptr) << "Unable to get the current working directory.";
  ASSERT_TRUE(final_cwd == final_cwd_buff)
      << "Returned CWD path unexpectedly different than given char buffer.";

  ASSERT_EQ(BLI_path_cmp_normalized(final_cwd, original_cwd), 0)
      << "The final CWD path should be the same as the original CWD path.";
}

/* -------------------------------------------------------------------- */
/** \name #BLI_open_replacing
 *
 * A predictable temporary name may already exist as a link planted by anyone who can create
 * files in the folder. Opening it must replace the entry, never write through it.
 * \{ */

static std::string read_whole_file(const std::string &filepath)
{
  std::ifstream stream(filepath, std::ios::binary);
  return std::string(std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>());
}

static void write_whole_file(const std::string &filepath, const std::string &bytes)
{
  std::ofstream stream(filepath, std::ios::binary | std::ios::trunc);
  stream << bytes;
}

/** Open with #BLI_open_replacing, write `bytes` and close; false when the open failed. */
static bool replace_with(const std::string &filepath, const std::string &bytes)
{
  const int file = BLI_open_replacing(filepath.c_str(), O_BINARY | O_WRONLY, 0666);
  if (file == -1) {
    return false;
  }
  EXPECT_EQ(write(file, bytes.data(), bytes.size()), int64_t(bytes.size()));
  EXPECT_EQ(close(file), 0);
  return true;
}

TEST_F(FileOpsTest, open_replacing_creates_and_replaces_stale_file)
{
  const std::string temporary = temp_dir + SEP_STR + "fresh.blend@";
  /* Removing the usual missing entry must not leave its error behind for callers that report
   * `errno` after a later failure. */
  errno = 0;
  const int file = BLI_open_replacing(temporary.c_str(), O_BINARY | O_WRONLY, 0666);
  ASSERT_NE(file, -1);
  EXPECT_EQ(errno, 0);
  EXPECT_EQ(close(file), 0);
  ASSERT_TRUE(replace_with(temporary, "first"));
  EXPECT_EQ(read_whole_file(temporary), "first");

  /* A longer stale file is replaced, not partially overwritten. */
  write_whole_file(temporary, "a much longer stale temporary file");
  ASSERT_TRUE(replace_with(temporary, "second"));
  EXPECT_EQ(read_whole_file(temporary), "second");
}

TEST_F(FileOpsTest, open_replacing_refuses_a_directory_at_the_name)
{
  const std::string temporary = temp_dir + SEP_STR + "directory.blend@";
  ASSERT_TRUE(BLI_dir_create_recursive(temporary.c_str()));
  errno = 0;
  EXPECT_EQ(BLI_open_replacing(temporary.c_str(), O_BINARY | O_WRONLY, 0666), -1);
  EXPECT_EQ(errno, EEXIST);
  EXPECT_TRUE(BLI_is_dir(temporary.c_str()));
}

#ifndef WIN32
TEST_F(FileOpsTest, open_replacing_does_not_follow_a_symbolic_link)
{
  const std::string victim = temp_dir + SEP_STR + "victim.blend";
  const std::string temporary = temp_dir + SEP_STR + "target.blend@";
  write_whole_file(victim, "victim bytes");
  ASSERT_EQ(symlink(victim.c_str(), temporary.c_str()), 0);

  ASSERT_TRUE(replace_with(temporary, "saved bytes"));
  EXPECT_EQ(read_whole_file(victim), "victim bytes");
  struct stat info;
  ASSERT_EQ(lstat(temporary.c_str(), &info), 0);
  EXPECT_TRUE(S_ISREG(info.st_mode));
  EXPECT_EQ(read_whole_file(temporary), "saved bytes");
}

TEST_F(FileOpsTest, open_replacing_does_not_create_a_dangling_link_target)
{
  const std::string missing = temp_dir + SEP_STR + "created-elsewhere";
  const std::string temporary = temp_dir + SEP_STR + "dangling.blend@";
  ASSERT_EQ(symlink(missing.c_str(), temporary.c_str()), 0);

  ASSERT_TRUE(replace_with(temporary, "saved bytes"));
  EXPECT_FALSE(BLI_exists(missing.c_str()));
  EXPECT_EQ(read_whole_file(temporary), "saved bytes");
}

TEST_F(FileOpsTest, open_replacing_detaches_a_hard_link)
{
  const std::string victim = temp_dir + SEP_STR + "victim.blend";
  const std::string temporary = temp_dir + SEP_STR + "target.blend@";
  write_whole_file(victim, "victim bytes");
  ASSERT_EQ(link(victim.c_str(), temporary.c_str()), 0);

  ASSERT_TRUE(replace_with(temporary, "saved bytes"));
  EXPECT_EQ(read_whole_file(victim), "victim bytes");
  struct stat info;
  ASSERT_EQ(stat(victim.c_str(), &info), 0);
  EXPECT_EQ(info.st_nlink, 1);
  EXPECT_EQ(read_whole_file(temporary), "saved bytes");
}
#endif

/** \} */

/* -------------------------------------------------------------------- */
/** \name #BLI_file_descriptor_is_open
 *
 * A descriptor a caller supplied is asked about here before the C runtime sees it: on Windows
 * the runtime ends the process for one that is negative, out of range or closed.
 * \{ */

TEST_F(FileOpsTest, descriptor_is_open_only_while_it_is_open)
{
  const std::string filepath = temp_dir + SEP_STR + "descriptor.bin";
  const int file = BLI_open(filepath.c_str(), O_BINARY | O_RDWR | O_CREAT, 0666);
  ASSERT_NE(file, -1);
  EXPECT_TRUE(BLI_file_descriptor_is_open(file));
  /* Asking changes nothing: the descriptor still works and `errno` is as it was. */
  errno = ENOENT;
  EXPECT_TRUE(BLI_file_descriptor_is_open(file));
  EXPECT_FALSE(BLI_file_descriptor_is_open(-1));
  EXPECT_EQ(errno, ENOENT);
  EXPECT_EQ(write(file, "x", 1), 1);
  EXPECT_EQ(close(file), 0);
  EXPECT_FALSE(BLI_file_descriptor_is_open(file));
  EXPECT_EQ(errno, ENOENT);
}

TEST_F(FileOpsTest, descriptor_is_open_refuses_numbers_that_are_no_descriptor)
{
  /* Negative, far past any table of open files, and the largest `int`: each ends the process
   * when Windows' C runtime is asked about it directly. */
  for (const int file : {-1, -2, INT_MIN, 1 << 20, INT_MAX}) {
    EXPECT_FALSE(BLI_file_descriptor_is_open(file)) << file;
  }
}

TEST_F(FileOpsTest, identity_of_a_descriptor_that_is_not_open)
{
  FileIdentity identity;
  EXPECT_FALSE(BLI_file_identity_descriptor(-1, &identity));
  EXPECT_FALSE(BLI_file_identity_descriptor(closed_descriptor(), &identity));
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name #BLI_file_sync, #BLI_dir_sync
 *
 * A save syncs its temporary file before renaming it over the old one, then the folder.
 * \{ */

TEST_F(FileOpsTest, file_sync_keeps_the_written_data)
{
  const std::string temporary = temp_dir + SEP_STR + "synced.blend@";
  const std::string bytes = "BLENDER-v502 synced bytes";
  const int file = BLI_open_replacing(temporary.c_str(), O_BINARY | O_WRONLY, 0666);
  ASSERT_NE(file, -1);
  EXPECT_EQ(write(file, bytes.data(), bytes.size()), int64_t(bytes.size()));
  EXPECT_EQ(BLI_file_sync(file), 0);
  EXPECT_EQ(close(file), 0);
  EXPECT_EQ(read_whole_file(temporary), bytes);
}

TEST_F(FileOpsTest, file_sync_barrier_keeps_the_written_data)
{
  const std::string temporary = temp_dir + SEP_STR + "ordered.blend@";
  const std::string bytes = "BLENDER-v502 ordered bytes";
  const int file = BLI_open_replacing(temporary.c_str(), O_BINARY | O_WRONLY, 0666);
  ASSERT_NE(file, -1);
  EXPECT_EQ(write(file, bytes.data(), bytes.size()), int64_t(bytes.size()));
  EXPECT_EQ(BLI_file_sync_barrier(file), 0);
  EXPECT_EQ(close(file), 0);
  EXPECT_EQ(read_whole_file(temporary), bytes);
}

TEST_F(FileOpsTest, file_sync_errors_that_mean_no_sync)
{
  /* Only these keep a save going without a sync; anything else may mean lost data. */
  for (const int error : {EINVAL, ENOTSUP, EOPNOTSUPP, ENOSYS, ENOTTY}) {
    EXPECT_TRUE(BLI_file_sync_error_is_unsupported(error)) << error;
  }
  for (const int error : {EIO, ENOSPC, ETIMEDOUT, EBADF, EACCES}) {
    EXPECT_FALSE(BLI_file_sync_error_is_unsupported(error)) << error;
  }
}

/* Fake syncs for #BLI_file_sync_with_fallback: each records that it ran and fails with its errno
 * (0: succeeds). */
static std::vector<int> fake_sync_order;
template<int Index, int Error> static int fake_sync(const int /*file*/)
{
  fake_sync_order.push_back(Index);
  if (Error) {
    errno = Error;
    return -1;
  }
  return 0;
}

TEST_F(FileOpsTest, file_sync_falls_back_only_when_unsupported)
{
  /* A file system without the strongest sync gets the next one. */
  const BLIFileSyncFn unsupported_then_ok[] = {fake_sync<0, ENOTSUP>, fake_sync<1, 0>};
  fake_sync_order.clear();
  EXPECT_EQ(BLI_file_sync_with_fallback(3, unsupported_then_ok, 2), 0);
  EXPECT_EQ(fake_sync_order, std::vector<int>({0, 1}));

  /* A real error is final, even when a weaker sync would then report success: Apple's NFS client
   * reports a failed write-back once and forgets it, so a retry would hide lost data. */
  const BLIFileSyncFn lost[] = {
      fake_sync<0, EIO>, fake_sync<0, ENOSPC>, fake_sync<0, ETIMEDOUT>, fake_sync<0, EACCES>};
  const int lost_errors[] = {EIO, ENOSPC, ETIMEDOUT, EACCES};
  for (int i = 0; i < 4; i++) {
    const BLIFileSyncFn chain[] = {lost[i], fake_sync<1, 0>};
    fake_sync_order.clear();
    errno = 0;
    EXPECT_EQ(BLI_file_sync_with_fallback(3, chain, 2), -1) << lost_errors[i];
    EXPECT_EQ(errno, lost_errors[i]);
    EXPECT_EQ(fake_sync_order, std::vector<int>({0})) << lost_errors[i];
  }

  /* Every sync unsupported: the last one's error, which the caller treats as "cannot sync". */
  const BLIFileSyncFn none[] = {fake_sync<0, ENOTSUP>, fake_sync<1, EINVAL>};
  fake_sync_order.clear();
  EXPECT_EQ(BLI_file_sync_with_fallback(3, none, 2), -1);
  EXPECT_EQ(errno, EINVAL);
  EXPECT_EQ(fake_sync_order, std::vector<int>({0, 1}));
}

TEST_F(FileOpsTest, dir_sync_of_a_folder)
{
  EXPECT_EQ(BLI_dir_sync(temp_dir.c_str()), 0);
}

/* Windows' C runtime treats an invalid descriptor as a fatal invalid parameter: the sync asks
 * #BLI_file_descriptor_is_open first, so both platforms report `EBADF`. */
TEST_F(FileOpsTest, file_sync_reports_an_invalid_descriptor)
{
  for (const int file : {-1, closed_descriptor()}) {
    errno = 0;
    EXPECT_EQ(BLI_file_sync(file), -1);
    EXPECT_EQ(errno, EBADF);
    errno = 0;
    EXPECT_EQ(BLI_file_sync_barrier(file), -1);
    EXPECT_EQ(errno, EBADF);
  }
}

#ifndef WIN32
/* Windows' #BLI_dir_sync does nothing. */
TEST_F(FileOpsTest, dir_sync_reports_a_missing_folder)
{
  const std::string missing = temp_dir + SEP_STR + "missing";
  errno = 0;
  EXPECT_EQ(BLI_dir_sync(missing.c_str()), -1);
  EXPECT_EQ(errno, ENOENT);
}
#endif

/** \} */

}  // namespace blender::tests
