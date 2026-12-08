/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Reading a file whose collection holds the same object or the same child collection twice keeps
 * one of each, with an object map that matches the list (reading recomputes user counts, so they
 * are not what this checks).
 *
 * Upstream d3c650aa17d (Blender 5.1 to 5.3) inverted the test that tags a remap's duplicate
 * object for repair, so files saved then can hold an object twice; read as is, the object map
 * built later keeps one entry while the list keeps both, and removing the object leaves the other.
 * The fixture makes such a file with a raw remap and no repair.
 */

#include <chrono>
#include <filesystem>
#include <string>

#include "DNA_collection_types.h"
#include "DNA_object_types.h"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_tempfile.hh"

#include "BKE_collection.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_report.hh"

#include "BLO_readfile.hh"
#include "BLO_writefile.hh"

#include "blendfile_loading_base_test.h"

namespace blender {
namespace {

class ReadfileCollectionDuplicatesTest : public BlendfileLoadingBaseTest {
 protected:
  std::string filepath_;
  ReportList reports_{};

  void SetUp() override
  {
    BKE_reports_init(&reports_, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);
    char directory[FILE_MAX];
    BLI_temp_directory_path_get(directory, sizeof(directory));
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    char filepath[FILE_MAX];
    BLI_path_join(filepath,
                  sizeof(filepath),
                  directory,
                  ("blender_collection_duplicates_" + std::to_string(nonce) + ".blend").c_str());
    filepath_ = filepath;
  }

  void TearDown() override
  {
    std::error_code error;
    std::filesystem::remove(std::filesystem::path(filepath_), error);
    BKE_reports_free(&reports_);
    BlendfileLoadingBaseTest::TearDown();
  }

  /**
   * Save a collection "Holder" that lists object B and child collection Y twice. It is kept by a
   * fake user, in no scene: the remaps that left such duplicates resynced the view layers, so a
   * saved file holds them in the collection only (a raw remap would also repoint view-layer bases).
   */
  void write_file_with_duplicates()
  {
    Main *bmain = BKE_main_new();
    Collection *holder = BKE_collection_add(bmain, nullptr, "Holder");
    id_fake_user_set(&holder->id);
    Collection *x = BKE_collection_add(bmain, holder, "X");
    Collection *y = BKE_collection_add(bmain, holder, "Y");
    Object *a = BKE_object_add_only_object(bmain, OB_EMPTY, "A");
    Object *b = BKE_object_add_only_object(bmain, OB_EMPTY, "B");
    ASSERT_TRUE(BKE_collection_object_add(bmain, holder, a));
    ASSERT_TRUE(BKE_collection_object_add(bmain, holder, b));

    bke::id::IDRemapper mappings;
    mappings.add(&a->id, &b->id);
    mappings.add(&x->id, &y->id);
    BKE_libblock_remap_multiple_raw(bmain, mappings, 0);
    ASSERT_EQ(holder->gobject.count(), 2);
    ASSERT_EQ(holder->children.count(), 2);

    BlendFileWriteParams params{};
    const bool written = BLO_write_file(bmain, filepath_.c_str(), 0, &params, &reports_);
    BKE_main_free(bmain);
    ASSERT_TRUE(written);
  }
};

TEST_F(ReadfileCollectionDuplicatesTest, a_read_collection_lists_each_object_and_child_once)
{
  write_file_with_duplicates();
  if (HasFatalFailure()) {
    return;
  }

  BlendFileReadReport read_reports{};
  read_reports.reports = &reports_;
  BlendFileData *loaded = BLO_read_from_file(filepath_.c_str(), BLO_READ_SKIP_NONE, &read_reports);
  ASSERT_NE(loaded, nullptr);
  Main *bmain = loaded->main;
  Collection *holder = reinterpret_cast<Collection *>(
      BKE_libblock_find_name(bmain, ID_GR, "Holder"));
  Object *b = reinterpret_cast<Object *>(BKE_libblock_find_name(bmain, ID_OB, "B"));
  Collection *y = reinterpret_cast<Collection *>(BKE_libblock_find_name(bmain, ID_GR, "Y"));
  ASSERT_NE(holder, nullptr);
  ASSERT_NE(b, nullptr);
  ASSERT_NE(y, nullptr);

  /* The read drops the duplicate object entry (this fails without the read-time drop). Reading
   * recomputes user counts, so counts are not what this checks. */
  EXPECT_EQ(holder->gobject.count(), 1);
  /* A guard: the parent-relations rebuild after reading already drops duplicate children. */
  EXPECT_EQ(holder->children.count(), 1);
  EXPECT_EQ(holder->children.first()->collection, y);

  /* The object map matches the list (building it asserts otherwise), and removing the object
   * removes it. */
  EXPECT_TRUE(BKE_collection_has_object(holder, b));
  EXPECT_TRUE(BKE_collection_object_remove(bmain, holder, b, false));
  EXPECT_FALSE(BKE_collection_has_object(holder, b));
  EXPECT_EQ(holder->gobject.count(), 0);

  BLO_blendfiledata_free(loaded);
}

}  // namespace
}  // namespace blender
