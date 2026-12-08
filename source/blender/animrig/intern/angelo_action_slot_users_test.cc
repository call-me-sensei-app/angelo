/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/**
 * The ID pointers an Action reports from its slot user cache (`action_foreach_id`): an embedded user
 * (a World's node tree) is a weak loopback to embedded data, its owner (the World) a plain weak
 * loopback, and an ordinary user (an Object) likewise. Regression test for the embedded flag that
 * upstream 1e972ac693f read from the Action instead of the user.
 */

#include "ANIM_action.hh"

#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_world.h"

#include "BLI_map.hh"

#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_world_types.h"

#include "testing/testing.h"

namespace blender::animrig::tests {

class AngeloActionSlotUsersTest : public bke::BlenderGTestBase {
 public:
  Main *bmain = nullptr;

  void SetUp() override
  {
    bmain = BKE_main_new();
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
  }
};

/** Every ID the Action's foreach-ID walk reports, with the union of its flags. */
static Map<ID *, LibraryForeachIDCallbackFlag> reported_flags(Main *bmain, Action &action)
{
  Map<ID *, LibraryForeachIDCallbackFlag> flags;
  BKE_library_foreach_ID_link(
      bmain,
      &action.id,
      [&](LibraryIDLinkCallbackData *cb_data) {
        if (ID *id = *cb_data->id_pointer) {
          LibraryForeachIDCallbackFlag &flag = flags.lookup_or_add(id, IDWALK_CB_NOP);
          flag |= cb_data->cb_flag;
        }
        return IDWALK_RET_NOP;
      },
      nullptr,
      IDWALK_READONLY);
  return flags;
}

TEST_F(AngeloActionSlotUsersTest, embedded_users_are_reported_as_embedded_not_owning)
{
  Action *action = BKE_id_new<Action>(bmain, "ACAction");
  /* A new World comes with its embedded shader node tree. */
  World *world = BKE_world_add(bmain, "WOWorld");
  bNodeTree *ntree = world->nodetree;
  ASSERT_NE(ntree, nullptr);
  ASSERT_TRUE(ntree->id.flag & ID_FLAG_EMBEDDED_DATA);
  Object *object = BKE_object_add_only_object(bmain, OB_EMPTY, "OBEmpty");

  Slot &slot_ntree = action->slot_add();
  ASSERT_EQ(assign_action_and_slot(action, &slot_ntree, ntree->id),
            ActionSlotAssignmentResult::OK);
  Slot &slot_object = action->slot_add();
  ASSERT_EQ(assign_action_and_slot(action, &slot_object, object->id),
            ActionSlotAssignmentResult::OK);

  /* The flags are only reported from a clean slot user cache. */
  ASSERT_TRUE(slot_ntree.users(*bmain).contains(&ntree->id));
  ASSERT_TRUE(slot_object.users(*bmain).contains(&object->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);

  const Map<ID *, LibraryForeachIDCallbackFlag> flags = reported_flags(bmain, *action);

  ASSERT_TRUE(flags.contains(&ntree->id));
  ASSERT_TRUE(flags.contains(&world->id));
  ASSERT_TRUE(flags.contains(&object->id));

  EXPECT_TRUE(flags.lookup(&ntree->id) & IDWALK_CB_EMBEDDED_NOT_OWNING);
  EXPECT_TRUE(flags.lookup(&ntree->id) & IDWALK_CB_LOOPBACK);
  EXPECT_FALSE(flags.lookup(&world->id) & IDWALK_CB_EMBEDDED_NOT_OWNING);
  EXPECT_TRUE(flags.lookup(&world->id) & IDWALK_CB_LOOPBACK);
  EXPECT_FALSE(flags.lookup(&object->id) & IDWALK_CB_EMBEDDED_NOT_OWNING);
  EXPECT_TRUE(flags.lookup(&object->id) & IDWALK_CB_LOOPBACK);
}

}  // namespace blender::animrig::tests
