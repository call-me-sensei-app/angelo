/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <ranges>

#include "testing/testing.h"

#include "BLI_array.hh"
#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "BKE_collection.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_main_namemap.hh"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_object_types.h"

namespace blender::bke::tests {

/* TODO: Move here most tests from python `bl_id_management.py`, as some lower-level advanced
 * features are not exposed to RNA/bpy. */

class BMainNameMapTest : public bke::BlenderGTestBase {
 public:
  void SetUp() override
  {
    bmain = BKE_main_new();
  }

  void TearDown() override
  {
    if (bmain) {
      BKE_main_free(bmain);
    }
  }

  Main *bmain;
};

TEST_F(BMainNameMapTest, global_map_uniqueness)
{
  EXPECT_TRUE(bmain->libraries.is_empty());
  EXPECT_TRUE(bmain->collections.is_empty());
  EXPECT_TRUE(bmain->objects.is_empty());

  Library *lib_1 = BKE_id_new<Library>(bmain, "Library");
  EXPECT_STREQ(BKE_id_name(lib_1->id), "Library");

  Library *lib_2 = BKE_id_new<Library>(bmain, "Library");
  EXPECT_STREQ(BKE_id_name(lib_2->id), "Library.001");

  Collection *coll_1 = BKE_id_new<Collection>(bmain, "IDName");
  EXPECT_STREQ(BKE_id_name(coll_1->id), "IDName");

  Collection *coll_2 = BKE_id_new<Collection>(bmain, "IDName");
  EXPECT_STREQ(BKE_id_name(coll_2->id), "IDName.001");

  Object *ob_1 = BKE_id_new<Object>(bmain, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_1->id), "IDName");

  Object *ob_2 = BKE_id_new<Object>(bmain, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_2->id), "IDName.001");

  Object *ob_1_lib_1 = BKE_id_new_in_lib<Object>(bmain, lib_1, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_1_lib_1->id), "IDName");

  Object *ob_2_lib_1 = BKE_id_new_in_lib<Object>(bmain, lib_1, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_2_lib_1->id), "IDName.001");

  Object *ob_1_lib_2 = BKE_id_new_in_lib<Object>(bmain, lib_2, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_1_lib_2->id), "IDName");

  Object *ob_2_lib_2 = BKE_id_new_in_lib<Object>(bmain, lib_2, "IDName");
  EXPECT_STREQ(BKE_id_name(ob_2_lib_2->id), "IDName.001");

  Object *ob_3_lib_2 = BKE_id_new_in_lib<Object>(bmain, lib_2, "IDName.003");
  EXPECT_STREQ(BKE_id_name(ob_3_lib_2->id), "IDName.003");

  /* Generate a globally unique name for `ob_1_lib_1`. */
  BKE_main_namemap_remove_id(*bmain, ob_1_lib_1->id);
  // BLI_strncpy(ob_1_lib_1->id.name + 2, "IDName", MAX_ID_NAME - 2);
  BKE_main_global_namemap_get_unique_name(*bmain, ob_1_lib_1->id, BKE_id_name(ob_1_lib_1->id));
  id_sort_by_name(which_libbase(bmain, GS(ob_1_lib_1->id.name)), &ob_1_lib_1->id, nullptr);
  EXPECT_STREQ(BKE_id_name(ob_1_lib_1->id), "IDName.002");

  /* Generate a globally unique name for `ob_2_lib_1`. */
  BKE_main_namemap_remove_id(*bmain, ob_2_lib_1->id);
  // BLI_strncpy(ob_2_lib_1->id.name + 2, "IDName", MAX_ID_NAME - 2);
  BKE_main_global_namemap_get_unique_name(*bmain, ob_2_lib_1->id, BKE_id_name(ob_2_lib_1->id));
  id_sort_by_name(which_libbase(bmain, GS(ob_2_lib_1->id.name)), &ob_2_lib_1->id, nullptr);
  EXPECT_STREQ(BKE_id_name(ob_2_lib_1->id), "IDName.004");
}

TEST_F(BMainNameMapTest, id_name_lookup_cache_local_linked_rename_delete_and_self_heal)
{
  Library *lib_1 = BKE_id_new<Library>(bmain, "LibA");
  Library *lib_2 = BKE_id_new<Library>(bmain, "LibB");

  /* Exceed kCacheThreshold (16) so the lazy per-type O(1) lookup cache activates. */
  Vector<Object *> filler;
  for (int i = 0; i < 32; i++) {
    std::string name = "Filler_" + std::to_string(i);
    filler.append(BKE_id_new<Object>(bmain, name.c_str()));
  }

  Object *ob_local = BKE_id_new<Object>(bmain, "Target");
  Object *ob_lib1 = BKE_id_new_in_lib<Object>(bmain, lib_1, "Target");
  Object *ob_lib2 = BKE_id_new_in_lib<Object>(bmain, lib_2, "Target");
  Object *ob_other = BKE_id_new<Object>(bmain, "Other");

  /* Local-before-linked precedence for `std::nullopt`, exact match for explicit library. */
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", std::nullopt), &ob_local->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", nullptr), &ob_local->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", lib_1), &ob_lib1->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", lib_2), &ob_lib2->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Missing", std::nullopt), nullptr);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Filler_17", std::nullopt), &filler[17]->id);

  /* RenameExistingAlways swaps names with existing `ob_other`; both must stay accurately indexed. */
  BKE_id_rename(*bmain, ob_local->id, "Other", IDNewNameMode::RenameExistingAlways);
  EXPECT_STREQ(BKE_id_name(ob_local->id), "Other");
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Other", nullptr), &ob_local->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, BKE_id_name(ob_other->id), nullptr),
            &ob_other->id);

  /* With local "Target" gone, `std::nullopt` must find a linked "Target", while local-only is null. */
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", nullptr), nullptr);
  ID *linked_any = BKE_libblock_find_name(bmain, ID_OB, "Target", std::nullopt);
  EXPECT_TRUE(linked_any == &ob_lib1->id || linked_any == &ob_lib2->id);

  /* Delete `ob_lib1` and verify remaining `ob_lib2` is still found. */
  BKE_id_delete(bmain, ob_lib1);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", lib_1), nullptr);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", lib_2), &ob_lib2->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Target", std::nullopt), &ob_lib2->id);

  /* Delete `ob_local` and recreate under "Other": lookup must return the new ID. */
  BKE_id_delete(bmain, ob_local);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Other", nullptr), nullptr);
  Object *ob_recreated = BKE_id_new<Object>(bmain, "Other");
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Other", nullptr), &ob_recreated->id);

  /* Self-healing on direct rogue mutation of `id.name` bypassing BKE APIs. */
  BLI_strncpy(ob_recreated->id.name + 2, "RogueMutated", MAX_ID_NAME - 2);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "Other", nullptr), nullptr);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "RogueMutated", nullptr), &ob_recreated->id);

  /* Regression guard: moving a NO_MAIN ID into a Main whose lookup cache is already populated
   * (`BKE_libblock_management_main_add`, used by `BKE_main_merge` and staged commits) must index
   * the ID after clearing `ID_TAG_NO_MAIN`. */
  Object *ob_nomain = static_cast<Object *>(BKE_id_new_nomain(ID_OB, "AddedFromNoMain"));
  ASSERT_NE(ob_nomain, nullptr);
  EXPECT_NE(ob_nomain->id.tag & ID_TAG_NO_MAIN, 0);
  BKE_libblock_management_main_add(bmain, &ob_nomain->id);
  EXPECT_EQ(ob_nomain->id.tag & ID_TAG_NO_MAIN, 0);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "AddedFromNoMain", nullptr), &ob_nomain->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "AddedFromNoMain", std::nullopt), &ob_nomain->id);

  /* Removing back to NO_MAIN must remove it from the lookup cache too. */
  BKE_libblock_management_main_remove(bmain, &ob_nomain->id);
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "AddedFromNoMain", nullptr), nullptr);
  BKE_id_free(nullptr, &ob_nomain->id);
}

TEST_F(BMainNameMapTest, id_name_lookup_scale_25k_objects)
{
  constexpr int kCount = 25000;
  Vector<Object *> objects;
  objects.reserve(kCount);
  for (int i = 0; i < kCount; i++) {
    std::string name = "ScaleObj_" + std::to_string(i);
    objects.append(BKE_id_new<Object>(bmain, name.c_str()));
  }

  for (int i = 0; i < 2000; i++) {
    const int idx = (i * 13) % kCount;
    std::string name = "ScaleObj_" + std::to_string(idx);
    EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, name.c_str(), std::nullopt),
              &objects[idx]->id);
  }
  EXPECT_EQ(BKE_libblock_find_name(bmain, ID_OB, "ScaleObj_DoesNotExist", std::nullopt), nullptr);
}

}  // namespace blender::bke::tests
