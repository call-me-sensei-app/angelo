/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Angelo: a read bound to one file (#BLO_read_from_file's `expected`, a document load the engine
 * link asked for: #BlendFileReadParams::angelo_expected) fails on any other file, or one that can't
 * be identified, before any of it is read. The files here are not blend files: a read that got as
 * far as their contents reports their format instead, so the report says which check stopped it.
 */

#include <chrono>
#include <filesystem>
#include <fstream>
#include <string>

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_tempfile.hh"

#include "BKE_report.hh"

#include "BLO_readfile.hh"

#include "MEM_guardedalloc.h"

#include "blendfile_loading_base_test.h"

namespace blender {
namespace {

constexpr const char *NOT_CHECKED = "it is not the file that was checked";

/** The read got as far as the file's format (its first bytes): the reader's own refusal of them. */
bool reached_format(const std::string &text)
{
  return text.find("not a blend file") != std::string::npos ||
         text.find("Unrecognized file format") != std::string::npos;
}

class ReadfileExpectedIdentityTest : public BlendfileLoadingBaseTest {
 protected:
  std::filesystem::path directory_;

  void SetUp() override
  {
    char temporary[FILE_MAX];
    BLI_temp_directory_path_get(temporary, sizeof(temporary));
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    directory_ = std::filesystem::path(temporary) /
                 ("blender_expected_read_test_" + std::to_string(nonce));
    std::filesystem::create_directories(directory_);
  }

  void TearDown() override
  {
    std::error_code error;
    std::filesystem::remove_all(directory_, error);
    BlendfileLoadingBaseTest::TearDown();
  }

  std::string file(const char *name)
  {
    const std::filesystem::path path = directory_ / name;
    std::ofstream(path, std::ios::binary) << "not a blend file: its bytes are never parsed";
    return path.string();
  }

  /** The read's error reports, joined; whether it returned no data. */
  std::string read(const std::string &path, const FileIdentity *expected, bool *r_failed)
  {
    ReportList reports;
    BKE_reports_init(&reports, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);
    BlendFileReadReport read_reports{};
    read_reports.reports = &reports;
    BlendFileData *data = BLO_read_from_file(
        path.c_str(), BLO_READ_SKIP_NONE, &read_reports, expected);
    *r_failed = data == nullptr;
    char *joined = BKE_reports_string(&reports, RPT_WARNING);
    const std::string text = joined ? joined : "";
    MEM_delete(joined);
    BKE_reports_free(&reports);
    return text;
  }
};

TEST_F(ReadfileExpectedIdentityTest, AnotherFileFailsBeforeItsContentsAreRead)
{
  const std::string checked = file("checked.blend");
  const std::string other = file("other.blend");
  FileIdentity identity;
  ASSERT_TRUE(BLI_file_identity(checked.c_str(), &identity));
  bool failed = false;
  const std::string refused = read(other, &identity, &failed);
  EXPECT_TRUE(failed);
  EXPECT_NE(refused.find(NOT_CHECKED), std::string::npos) << refused;
  EXPECT_FALSE(reached_format(refused)) << refused;
}

TEST_F(ReadfileExpectedIdentityTest, TheCheckedFileIsReadOnToItsFormat)
{
  const std::string checked = file("checked.blend");
  FileIdentity identity;
  ASSERT_TRUE(BLI_file_identity(checked.c_str(), &identity));
  bool failed = false;
  const std::string reached = read(checked, &identity, &failed);
  EXPECT_TRUE(failed); /* Not a blend file: its format check is what stops it. */
  EXPECT_EQ(reached.find(NOT_CHECKED), std::string::npos) << reached;
  EXPECT_TRUE(reached_format(reached)) << reached;
}

TEST_F(ReadfileExpectedIdentityTest, AnUnnumberedIdentityNeverMatches)
{
  /* Windows says "no file ID" with a zero: two such files must never read as the same. */
  const std::string checked = file("checked.blend");
  FileIdentity identity;
  ASSERT_TRUE(BLI_file_identity(checked.c_str(), &identity));
  identity.index_low = 0;
  identity.index_high = 0;
  bool failed = false;
  const std::string refused = read(checked, &identity, &failed);
  EXPECT_TRUE(failed);
  EXPECT_NE(refused.find(NOT_CHECKED), std::string::npos) << refused;
}

TEST_F(ReadfileExpectedIdentityTest, NoExpectationReadsAsBefore)
{
  const std::string any = file("any.blend");
  bool failed = false;
  const std::string reached = read(any, nullptr, &failed);
  EXPECT_TRUE(failed);
  EXPECT_EQ(reached.find(NOT_CHECKED), std::string::npos) << reached;
  EXPECT_TRUE(reached_format(reached)) << reached;
}

}  // namespace
}  // namespace blender
