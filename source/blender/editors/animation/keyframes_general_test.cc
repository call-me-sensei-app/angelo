/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "testing/testing.h"

#include "keyframes_general_intern.hh"

#include "BLI_listbase.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"

#include "BKE_armature.hh"
#include "BKE_fcurve.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"

#include "DNA_anim_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "ED_anim_api.hh"
#include "ED_keyframes_edit.hh"
#include "MEM_guardedalloc.h"

namespace blender {

using namespace blender::animrig;

namespace ed::animation::tests {

namespace {

/* std::unique_ptr for FCurve. */
struct fcurve_deleter {
  void operator()(FCurve *fcurve) const
  {
    /* If this F-Curve was registered as "bone", remove it from that registration as well. */
    keyframe_copy_buffer->bone_fcurves.remove(fcurve);

    BKE_fcurve_free(fcurve);
  }
};
using FCurvePtr = std::unique_ptr<FCurve, fcurve_deleter>;

/**
 * Create a "fake" F-Curve. It does not belong to any Action, and has no keys.
 * It just has its RNA path and array index set.
 */
FCurvePtr fake_fcurve(const char *rna_path, const int array_index)
{
  FCurve *fcurve = BKE_fcurve_create();

  if (rna_path) {
    fcurve->rna_path_set(rna_path);
  }
  fcurve->array_index = array_index;

  return FCurvePtr(fcurve);
}

/**
 * Create a fake F-Curve (see above), and pretend it's been added to the copy buffer.
 *
 * This doesn't really add the F-Curve to the copy buffer, but rather just manipulates
 * `keyframe_copy_buffer->bone_fcurves` and `keyframe_copy_buffer->slot_animated_ids` so that the
 * F-Curve matching functions can do their work.
 */
FCurvePtr fake_fcurve_in_buffer(const char *rna_path,
                                const int array_index,
                                const bool is_bone,
                                const slot_handle_t slot_handle = Slot::unassigned,
                                ID *owner_id = nullptr)
{
  FCurvePtr fcurve_ptr = fake_fcurve(rna_path, array_index);

  if (is_bone) {
    keyframe_copy_buffer->bone_fcurves.add(fcurve_ptr.get());
  }

  if (owner_id) {
    keyframe_copy_buffer->slot_animated_ids.add_overwrite(slot_handle, owner_id);
  }
  return fcurve_ptr;
}

}  // namespace

/**
 * Keyframe pasting test suite.
 *
 * Currently this just tests the name flipping & F-Curve matching, and not the actual copy-pasting.
 */
struct keyframes_paste : public testing::Test {
  static void SetUpTestSuite()
  {
    bke::gtest_setup();
    ANIM_fcurves_copybuf_reset();
  }

  static void TearDownTestSuite()
  {
    ANIM_fcurves_copybuf_free();
    bke::gtest_teardown();
  }
};

TEST_F(keyframes_paste, flip_names)
{
  EXPECT_EQ(std::nullopt, flip_names("whatever")) << "not a bone prefix";

  EXPECT_EQ("pose.bones[\"head\"]", flip_names("pose.bones[\"head\"]"))
      << "unflippable name should remain unchanged";
  EXPECT_EQ("pose.bones[\"Arm_L\"]", flip_names("pose.bones[\"Arm_R\"]"))
      << "flippable name should be flipped";

  EXPECT_EQ("pose.bones[\"Arm_L\"].rotation_euler",
            flip_names("pose.bones[\"Arm_R\"].rotation_euler"))
      << "flippable name should be flipped";
}

TEST_F(keyframes_paste, pastebuf_match_path_full)
{
  constexpr slot_handle_t unassigned = Slot::unassigned;

  { /* NULL RNA paths. */
    ANIM_fcurves_copybuf_reset();
    FCurvePtr fcurve_target = fake_fcurve(nullptr, 0);
    FCurvePtr fcurve_in_buffer = fake_fcurve_in_buffer(nullptr, 0, false);

    /* Little wrapper for #pastebuf_match_path_full() to make it easier to see
     * the differences between the test-cases. */
    auto call = [&](const bool from_single, const bool to_single, const bool flip) {
      return pastebuf_match_path_full(
          nullptr, *fcurve_target, *fcurve_in_buffer, unassigned, from_single, to_single, flip);
    };

    /* This only matches when `to_single` is true. */
    EXPECT_FALSE(call(false, false, false));
    EXPECT_FALSE(call(false, false, true));
    EXPECT_TRUE(call(false, true, false));
    EXPECT_TRUE(call(false, true, true));
    EXPECT_FALSE(call(true, false, false));
    EXPECT_FALSE(call(true, false, true));
    EXPECT_TRUE(call(true, true, false));
    EXPECT_TRUE(call(true, true, true));
  }

  { /* Many to many, no flipping. */
    ANIM_fcurves_copybuf_reset();
    FCurvePtr fcurve = fake_fcurve("location", 0);

    EXPECT_TRUE(pastebuf_match_path_full(nullptr,
                                         *fcurve,
                                         *fake_fcurve_in_buffer("location", 0, false),
                                         unassigned,
                                         false,
                                         false,
                                         false));
    EXPECT_FALSE(pastebuf_match_path_full(nullptr,
                                          *fcurve,
                                          *fake_fcurve_in_buffer("location", 1, false),
                                          unassigned,
                                          false,
                                          false,
                                          false))
        << "array index mismatch";
    EXPECT_FALSE(pastebuf_match_path_full(nullptr,
                                          *fcurve,
                                          *fake_fcurve_in_buffer("rotation_euler", 0, false),
                                          unassigned,
                                          false,
                                          false,
                                          false))
        << "rna path mismatch";
  }

  /* Many to many, Flipping bone names. */
  {
    ANIM_fcurves_copybuf_reset();
    const bool from_single = false;
    const bool to_single = false;
    const bool flip = true;

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";
    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, false),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is NOT bone";
    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, false),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is NOT bone";

    EXPECT_FALSE(pastebuf_match_path_full(nullptr,
                                          *fcurve,
                                          *fake_fcurve_in_buffer("location", 0, false),
                                          unassigned,
                                          from_single,
                                          to_single,
                                          flip))
        << "rna path mismatch";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, but array index mismatch";
  }

  /* Many to single (so only array index matters), Flipping bone names requested (but won't happen
   * because 'to single'). */
  {
    ANIM_fcurves_copybuf_reset();
    const bool from_single = false;
    const bool to_single = true;
    const bool flip = true;

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";
    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_TRUE(pastebuf_match_path_full(nullptr,
                                         *fcurve,
                                         *fake_fcurve_in_buffer("location", 0, false),
                                         unassigned,
                                         from_single,
                                         to_single,
                                         flip))
        << "rna path mismatch, ACI is NOT bone";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"nose\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "rna path mismatch, ACI is bone";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, but array index mismatch";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, but array index mismatch";
  }

  { /* Single (so array indices won't matter) to Many, Flipping bone names requested. */
    ANIM_fcurves_copybuf_reset();
    const bool from_single = true;
    const bool to_single = false;
    const bool flip = true;

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";
    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_FALSE(pastebuf_match_path_full(nullptr,
                                          *fcurve,
                                          *fake_fcurve_in_buffer("location", 0, false),
                                          unassigned,
                                          from_single,
                                          to_single,
                                          flip))
        << "rna path mismatch, ACI is NOT bone";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"nose\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "rna path mismatch, ACI is bone";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, but array index mismatch";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, but array index mismatch";
  }

  {
    /* Single (so array indices won't matter) to Many, NOT flipping bone names. */
    ANIM_fcurves_copybuf_reset();
    const bool from_single = true;
    const bool to_single = false;
    const bool flip = false;

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";
    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_FALSE(pastebuf_match_path_full(nullptr,
                                          *fcurve,
                                          *fake_fcurve_in_buffer("location", 0, false),
                                          unassigned,
                                          from_single,
                                          to_single,
                                          flip))
        << "rna path mismatch, ACI is NOT bone";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"nose\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "rna path mismatch, ACI is bone";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, but array index mismatch";

    EXPECT_FALSE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, but array index mismatch";
  }

  /* Single to Single (so nothing should matter), Flipping bone names requested. */
  {
    ANIM_fcurves_copybuf_reset();
    const bool from_single = true;
    const bool to_single = true;
    const bool flip = true;

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";
    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_TRUE(pastebuf_match_path_full(nullptr,
                                         *fcurve,
                                         *fake_fcurve_in_buffer("location", 0, false),
                                         unassigned,
                                         from_single,
                                         to_single,
                                         flip))
        << "rna path mismatch, ACI is NOT bone";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"nose\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "rna path mismatch, ACI is bone";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.R\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, but array index mismatch";

    EXPECT_TRUE(pastebuf_match_path_full(
        nullptr,
        *fcurve,
        *fake_fcurve_in_buffer("pose.bones[\"hand.L\"].location", 1, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, but array index mismatch";
  }
}

TEST_F(keyframes_paste, pastebuf_match_path_property)
{
  constexpr slot_handle_t unassigned = Slot::unassigned;

  Main *bmain = BKE_main_new();
  ID *arm_ob_id;

  { /* Set up an armature, to test matching on property names. */
    bArmature *armature = BKE_armature_add(bmain, "Armature");
    for (const auto &bone_name : {"hand.L", "hand.R", "middle"}) {
      Bone *bone = MEM_new<Bone>(__func__);
      STRNCPY_UTF8(bone->name, bone_name);
      BLI_addtail(&armature->bonebase, bone);
    }

    Object *armature_object = BKE_object_add_only_object(bmain, OB_ARMATURE, "Armature");
    armature_object->data = id_cast<ID *>(armature);
    BKE_pose_ensure(bmain, armature_object, armature, false);

    arm_ob_id = &armature_object->id;
  }

  /* Wrapper function to create an F-Curve in the copy buffer, animating the armature object. */
  const auto fake_armob_fcurve =
      [&](const char *rna_path, const int array_index, const bool is_bone) {
        return fake_fcurve_in_buffer(rna_path, array_index, is_bone, unassigned, arm_ob_id);
      };

  { /* From Single Channel, so array indices are ignored. */
    ANIM_fcurves_copybuf_reset();
    const bool from_single = true;
    const bool to_single = false; /* Doesn't matter, function under test doesn't use this. */
    const bool flip = false;      /* Doesn't matter, function under test doesn't use this. */

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 2, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, other array index";

    EXPECT_FALSE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "same bone, other property";

    /* Malformed paths shouldn't generate a match or crash Blender. */
    EXPECT_FALSE(pastebuf_match_path_property(bmain,
                                              *fcurve,
                                              *fake_armob_fcurve("pose.bones[\"hand.", 0, true),
                                              unassigned,
                                              from_single,
                                              to_single,
                                              flip))
        << "malformed rna path";

    EXPECT_FALSE(
        pastebuf_match_path_property_and_component_length(bmain,
                                                          *fcurve,
                                                          *fake_armob_fcurve("location", 0, false),
                                                          unassigned,
                                                          from_single,
                                                          to_single,
                                                          flip))
        << "other struct, same property name";

    EXPECT_TRUE(pastebuf_match_path_property(bmain,
                                             *fcurve,
                                             *fake_armob_fcurve("location", 0, false),
                                             unassigned,
                                             from_single,
                                             to_single,
                                             flip))
        << "other struct, same property name";

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"missing\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "nonexistent bone, but same property name";

    /* This just tests the current functionality. This may not necessarily be
     * correct / desired behavior. */
    FCurvePtr fcurve_with_long_rna_path = fake_fcurve(
        "pose.bones[\"hand.L\"].weirdly_long_location", 0);
    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "property name suffix-match";
  }

  { /* From Multiple Channels, so array indices matter. */
    ANIM_fcurves_copybuf_reset();
    const bool from_single = false;
    const bool to_single = false; /* Doesn't matter, function under test doesn't use this. */
    const bool flip = false;      /* Doesn't matter, function under test doesn't use this. */

    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, is bone";

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.R\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "flipped path match, is bone";

    EXPECT_FALSE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 2, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "original path match, other array index";

    EXPECT_FALSE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].rotation_euler", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "same bone, other property";

    EXPECT_FALSE(
        pastebuf_match_path_property_and_component_length(bmain,
                                                          *fcurve,
                                                          *fake_armob_fcurve("location", 0, false),
                                                          unassigned,
                                                          from_single,
                                                          to_single,
                                                          flip))
        << "other struct, same property name";

    EXPECT_TRUE(pastebuf_match_path_property(bmain,
                                             *fcurve,
                                             *fake_armob_fcurve("location", 0, false),
                                             unassigned,
                                             from_single,
                                             to_single,
                                             flip))
        << "other struct, same property name";

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_armob_fcurve("pose.bones[\"missing\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "nonexistent bone, but same property name";

    /* This just tests the current functionality. This may not necessarily be
     * correct / desired behavior. */
    FCurvePtr fcurve_with_long_rna_path = fake_fcurve(
        "pose.bones[\"hand.L\"].weirdly_long_location", 0);
    EXPECT_FALSE(pastebuf_match_path_property(
        bmain,
        *fcurve_with_long_rna_path,
        *fake_armob_fcurve("pose.bones[\"hand.L\"].location", 0, true),
        unassigned,
        from_single,
        to_single,
        flip))
        << "property name suffix-match";
  }

  { /* Resilience against deleted IDs. */
    ANIM_fcurves_copybuf_reset();
    FCurvePtr fcurve = fake_fcurve("pose.bones[\"hand.L\"].location", 0);
    Object *object_not_in_main = BKE_object_add_only_object(nullptr, OB_EMPTY, "non-main");

    EXPECT_TRUE(pastebuf_match_path_property(
        bmain,
        *fcurve,
        *fake_fcurve_in_buffer(
            "pose.bones[\"hand.L\"].location", 0, true, unassigned, &object_not_in_main->id),
        unassigned,
        false,
        false,
        false))
        << "copying from deleted ID";

    BKE_id_free(nullptr, &object_not_in_main->id);
  }

  BKE_main_free(bmain);
}

TEST_F(keyframes_paste, pastebuf_match_index_only)
{
  constexpr slot_handle_t unassigned = Slot::unassigned;
  ANIM_fcurves_copybuf_reset();
  FCurvePtr fcurve = fake_fcurve("some_prop", 1);

  EXPECT_TRUE(pastebuf_match_index_only(nullptr,
                                        *fcurve,
                                        *fake_fcurve_in_buffer("location", 1, false),
                                        unassigned,
                                        false,
                                        false,
                                        false));
  EXPECT_FALSE(pastebuf_match_index_only(nullptr,
                                         *fcurve,
                                         *fake_fcurve_in_buffer("location", 2, false),
                                         unassigned,
                                         false,
                                         false,
                                         false));
}

TEST_F(keyframes_paste, paste_into_empty_editable_fcurve_and_reject_sampled_fcurve)
{
  /* OP1-32: Pasting into an empty editable FCurve (bezt == nullptr, fpt == nullptr) must succeed
   * even with LEFT_KEY/RIGHT_KEY value offset modes, while sampled FCurves (fpt != nullptr) are
   * rejected. */
  ANIM_fcurves_copybuf_reset();

  FCurvePtr src_fcurve = fake_fcurve("location", 0);
  src_fcurve->totvert = 2;
  src_fcurve->bezt = MEM_new_array_zeroed<BezTriple>(2, __func__);
  src_fcurve->bezt[0].vec[1][0] = 1.0f;
  src_fcurve->bezt[0].vec[1][1] = 2.0f;
  src_fcurve->bezt[0].f2 = eBezTriple_Flag(SELECT);
  src_fcurve->bezt[1].vec[1][0] = 5.0f;
  src_fcurve->bezt[1].vec[1][1] = 4.0f;
  src_fcurve->bezt[1].f2 = eBezTriple_Flag(SELECT);

  Scene scene = {};
  STRNCPY(scene.id.name, "SCScene");
  scene.r.cfra = 10;
  bAnimContext ac = {};
  ac.scene = &scene;

  bAnimListElem src_ale = {};
  src_ale.type = ANIMTYPE_FCURVE;
  src_ale.datatype = ALE_FCURVE;
  src_ale.data = src_fcurve.get();
  src_ale.key_data = src_fcurve.get();
  src_ale.fcurve_owner_id = &scene.id;
  src_ale.id = &scene.id;
  ListBaseT<bAnimListElem> src_list = {};
  BLI_addtail(&src_list, &src_ale);
  ASSERT_TRUE(copy_animedit_keys(&ac, &src_list));

  /* 1. Empty editable FCurve with LEFT_KEY value offset succeeds without crashing. */
  FCurvePtr dst_left = fake_fcurve("location", 0);
  ASSERT_EQ(dst_left->bezt, nullptr);
  ASSERT_EQ(dst_left->fpt, nullptr);
  bAnimListElem dst_left_ale = {};
  dst_left_ale.type = ANIMTYPE_FCURVE;
  dst_left_ale.datatype = ALE_FCURVE;
  dst_left_ale.data = dst_left.get();
  dst_left_ale.key_data = dst_left.get();
  dst_left_ale.fcurve_owner_id = &scene.id;
  dst_left_ale.id = &scene.id;
  ListBaseT<bAnimListElem> dst_left_list = {};
  BLI_addtail(&dst_left_list, &dst_left_ale);
  const KeyframePasteContext left_ctx{
      KEYFRAME_PASTE_OFFSET_NONE, KEYFRAME_PASTE_VALUE_OFFSET_LEFT_KEY, KEYFRAME_PASTE_MERGE_MIX,
      false, 0, 1};
  EXPECT_EQ(paste_animedit_keys(&ac, &dst_left_list, left_ctx), KEYFRAME_PASTE_OK);
  EXPECT_EQ(dst_left->totvert, 2u);

  /* 2. Empty editable FCurve with RIGHT_KEY value offset succeeds without crashing. */
  FCurvePtr dst_right = fake_fcurve("location", 0);
  bAnimListElem dst_right_ale = {};
  dst_right_ale.type = ANIMTYPE_FCURVE;
  dst_right_ale.datatype = ALE_FCURVE;
  dst_right_ale.data = dst_right.get();
  dst_right_ale.key_data = dst_right.get();
  dst_right_ale.fcurve_owner_id = &scene.id;
  dst_right_ale.id = &scene.id;
  ListBaseT<bAnimListElem> dst_right_list = {};
  BLI_addtail(&dst_right_list, &dst_right_ale);
  const KeyframePasteContext right_ctx{
      KEYFRAME_PASTE_OFFSET_NONE, KEYFRAME_PASTE_VALUE_OFFSET_RIGHT_KEY, KEYFRAME_PASTE_MERGE_MIX,
      false, 0, 1};
  EXPECT_EQ(paste_animedit_keys(&ac, &dst_right_list, right_ctx), KEYFRAME_PASTE_OK);
  EXPECT_EQ(dst_right->totvert, 2u);

  /* 3. Sampled FCurve (fpt != nullptr) is still rejected. */
  FCurvePtr dst_sampled = fake_fcurve("location", 0);
  dst_sampled->fpt = MEM_new_array_zeroed<FPoint>(2, __func__);
  dst_sampled->totvert = 2;
  bAnimListElem dst_sampled_ale = {};
  dst_sampled_ale.type = ANIMTYPE_FCURVE;
  dst_sampled_ale.datatype = ALE_FCURVE;
  dst_sampled_ale.data = dst_sampled.get();
  dst_sampled_ale.key_data = dst_sampled.get();
  dst_sampled_ale.fcurve_owner_id = &scene.id;
  dst_sampled_ale.id = &scene.id;
  ListBaseT<bAnimListElem> dst_sampled_list = {};
  BLI_addtail(&dst_sampled_list, &dst_sampled_ale);
  EXPECT_EQ(paste_animedit_keys(&ac, &dst_sampled_list, left_ctx), KEYFRAME_PASTE_NOWHERE_TO_PASTE);
}

}  // namespace ed::animation::tests
}  // namespace blender
