/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "MEM_guardedalloc.h"

#include "BKE_pose.hh"
#include "BKE_pose_backup.h"
#include "BKE_idprop.hh"
#include "BLI_listbase.hh"
#include "BLI_math_matrix_c.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_memory_utils.hh"
#include "BLI_string.hh"

#include "BKE_action.hh"
#include "BKE_anim_data.hh"
#include "BKE_animsys.hh"
#include "BKE_armature.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"

#include "DEG_depsgraph.hh"

#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_object_types.h"

#include "ANIM_action.hh"
#include "ANIM_pose.hh"
#include "ANIM_rna.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"

#include "testing/testing.h"

namespace blender {

constexpr char msg_unexpected_modification[] =
    "Properties not stored in the pose are expected to not be modified.";

namespace animrig::tests {

class PoseTest : public bke::BlenderGTestBase {
 public:
  Main *bmain;
  Action *pose_action;
  Object *obj_empty;
  Object *obj_armature_a;
  Object *obj_armature_b;
  StripKeyframeData *keyframe_data;
  const animrig::KeyframeSettings key_settings = {BEZT_KEYTYPE_KEYFRAME, HD_AUTO, BEZT_IPO_BEZ};

  void SetUp() override
  {
    bmain = BKE_main_new();
    pose_action = BKE_id_new<Action>(bmain, "pose_data");
    Layer &layer = pose_action->layer_add("first_layer");
    Strip &strip = layer.strip_add(*pose_action, Strip::Type::Keyframe);
    keyframe_data = &strip.data<StripKeyframeData>(*pose_action);

    obj_empty = BKE_object_add_only_object(bmain, OB_EMPTY, "obj_empty");
    obj_armature_a = BKE_object_add_only_object(bmain, OB_ARMATURE, "obj_armature_a");
    obj_armature_b = BKE_object_add_only_object(bmain, OB_ARMATURE, "obj_armature_b");

    bArmature *armature = BKE_armature_add(bmain, "ArmatureA");
    obj_armature_a->data = id_cast<ID *>(armature);

    Bone *bone = MEM_new<Bone>("BONE");
    STRNCPY(bone->name, "BoneA");
    BLI_addtail(&armature->bonebase, bone);

    bone = MEM_new<Bone>("BONE");
    STRNCPY(bone->name, "BoneB");
    BLI_addtail(&armature->bonebase, bone);

    BKE_pose_ensure(bmain, obj_armature_a, armature, false);

    armature = BKE_armature_add(bmain, "ArmatureB");
    obj_armature_b->data = id_cast<ID *>(armature);

    bone = MEM_new<Bone>("BONE");
    STRNCPY(bone->name, "BoneA");
    BLI_addtail(&armature->bonebase, bone);

    bone = MEM_new<Bone>("BONE");
    STRNCPY(bone->name, "BoneB");
    BLI_addtail(&armature->bonebase, bone);

    BKE_pose_ensure(bmain, obj_armature_b, armature, false);
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
  }
};

TEST_F(PoseTest, get_best_slot)
{
  Slot &first_slot = pose_action->slot_add();
  Slot &second_slot = pose_action->slot_add_for_id(obj_empty->id);

  EXPECT_EQ(&get_best_pose_slot_for_id(obj_empty->id, *pose_action), &second_slot);
  EXPECT_EQ(&get_best_pose_slot_for_id(obj_armature_a->id, *pose_action), &first_slot);
}

TEST_F(PoseTest, apply_action_object)
{
  /* Since pose bones live on the object, the code is already set up to handle objects
   * transforms, even though the name suggests it only applies to bones. */
  Slot &first_slot = pose_action->slot_add();
  EXPECT_EQ(obj_empty->loc[0], 0.0f);
  keyframe_data->keyframe_insert(bmain, first_slot, {"location", 0}, {1, 10}, key_settings);
  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action_all_bones(obj_empty, pose_action, first_slot.handle, &eval_context);
  EXPECT_EQ(obj_empty->loc[0], 10.0f);
}

TEST_F(PoseTest, apply_action_all_bones_single_slot)
{
  Slot &first_slot = pose_action->slot_add();

  keyframe_data->keyframe_insert(
      bmain, first_slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, first_slot, {"pose.bones[\"BoneB\"].location", 1}, {1, 5}, key_settings);

  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");

  bone_a->loc[1] = 1.0;
  bone_a->loc[2] = 2.0;

  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action_all_bones(
      obj_armature_a, pose_action, first_slot.handle, &eval_context);
  EXPECT_EQ(bone_a->loc[0], 10.0);
  EXPECT_EQ(bone_b->loc[1], 5.0);

  EXPECT_EQ(bone_a->loc[1], 1.0) << msg_unexpected_modification;
  EXPECT_EQ(bone_a->loc[2], 2.0);
}

TEST_F(PoseTest, apply_action_all_bones_multiple_slots)
{
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);
  Slot &slot_b = pose_action->slot_add_for_id(obj_armature_b->id);

  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].location", 0}, {1, 5}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneB\"].location", 0}, {1, 5}, key_settings);

  keyframe_data->keyframe_insert(
      bmain, slot_b, {"pose.bones[\"BoneA\"].location", 1}, {1, 10}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_b, {"pose.bones[\"BoneB\"].location", 1}, {1, 10}, key_settings);

  bPoseChannel *arm_a_bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *arm_a_bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");

  bPoseChannel *arm_b_bone_a = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneA");
  bPoseChannel *arm_b_bone_b = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneB");

  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action_all_bones(obj_armature_a, pose_action, slot_a.handle, &eval_context);

  EXPECT_EQ(arm_a_bone_a->loc[0], 5.0);
  EXPECT_EQ(arm_a_bone_a->loc[1], 0.0) << msg_unexpected_modification;
  EXPECT_EQ(arm_a_bone_a->loc[2], 0.0) << msg_unexpected_modification;

  EXPECT_EQ(arm_a_bone_b->loc[0], 5.0);

  EXPECT_EQ(arm_b_bone_a->loc[1], 0.0) << "Other armature should not be affected yet.";

  animrig::pose_apply_action_all_bones(obj_armature_b, pose_action, slot_b.handle, &eval_context);

  EXPECT_EQ(arm_b_bone_b->loc[0], 0.0) << msg_unexpected_modification;
  EXPECT_EQ(arm_b_bone_b->loc[1], 10.0);
  EXPECT_EQ(arm_b_bone_b->loc[2], 0.0) << msg_unexpected_modification;

  EXPECT_EQ(arm_a_bone_a->loc[0], 5.0) << "Other armature should not be affected.";

  /* Any slot can be applied, even if it hasn't been added for the ID. */
  animrig::pose_apply_action_all_bones(obj_armature_a, pose_action, slot_b.handle, &eval_context);

  EXPECT_EQ(arm_b_bone_b->loc[1], arm_b_bone_a->loc[1])
      << "Applying the same pose should result in the same values.";
}

TEST_F(PoseTest, apply_action_blend_single_slot)
{
  Slot &first_slot = pose_action->slot_add();
  keyframe_data->keyframe_insert(
      bmain, first_slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, first_slot, {"pose.bones[\"BoneB\"].location", 1}, {1, 5}, key_settings);

  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");

  bone_a->loc[0] = 0.0;
  bone_b->loc[1] = 0.0;

  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action_blend_all_bones(
      obj_armature_a, pose_action, first_slot.handle, &eval_context, 1.0);

  EXPECT_NEAR(bone_a->loc[0], 10.0, 0.001);
  EXPECT_NEAR(bone_b->loc[1], 5.0, 0.001);

  bone_a->loc[0] = 0.0;
  bone_b->loc[1] = 0.0;

  animrig::pose_apply_action_blend_all_bones(
      obj_armature_a, pose_action, first_slot.handle, &eval_context, 0.5);

  EXPECT_NEAR(bone_a->loc[0], 5.0, 0.001);
  EXPECT_NEAR(bone_b->loc[1], 2.5, 0.001);

  bone_a->loc[0] = 0.0;
  bone_b->loc[1] = 0.0;

  bone_a->flag |= POSE_SELECTED;
  bone_b->flag &= ~POSE_SELECTED;

  /* This should only affect the selected bone. */
  animrig::pose_apply_action_blend(
      obj_armature_a, pose_action, first_slot.handle, &eval_context, 0.5);

  EXPECT_NEAR(bone_a->loc[0], 5.0, 0.001);
  EXPECT_NEAR(bone_b->loc[1], 0.0, 0.001);
}

TEST_F(PoseTest, apply_action_multiple_objects)
{
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);
  Slot &slot_b = pose_action->slot_add_for_id(obj_armature_b->id);

  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].location", 0}, {1, 5}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneB\"].location", 0}, {1, 5}, key_settings);

  keyframe_data->keyframe_insert(
      bmain, slot_b, {"pose.bones[\"BoneA\"].location", 1}, {1, 10}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_b, {"pose.bones[\"BoneB\"].location", 1}, {1, 10}, key_settings);

  bPoseChannel *arm_a_bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *arm_a_bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");

  bPoseChannel *arm_b_bone_a = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneA");
  bPoseChannel *arm_b_bone_b = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneB");

  Vector<bPoseChannel *> all_bones = {arm_a_bone_a, arm_a_bone_b, arm_b_bone_a, arm_b_bone_b};

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->flag &= ~POSE_SELECTED;
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 1.0);

  /* No bones are selected, this should affect all bones. */
  EXPECT_NEAR(arm_a_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[1], 10, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[1], 10, 0.001);

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  arm_a_bone_a->flag |= POSE_SELECTED;

  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 1.0);

  /* Only the one selected bone should be affected. */
  EXPECT_NEAR(arm_a_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 0, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[1], 0, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[1], 0, 0.001);

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  arm_a_bone_a->flag |= POSE_SELECTED;
  arm_b_bone_a->flag |= POSE_SELECTED;

  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 1.0);

  /* Only the two selected bones from different armatures should be affected. */
  EXPECT_NEAR(arm_a_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 0, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[1], 10, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[1], 0, 0.001);

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 0.5);

  /* Blending half way. */
  EXPECT_NEAR(arm_a_bone_a->loc[0], 2.5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 0, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[1], 5, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[1], 0, 0.001);

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  arm_a_bone_a->flag |= POSE_SELECTED;
  arm_a_bone_b->flag |= POSE_SELECTED;
  arm_b_bone_a->flag |= POSE_SELECTED;

  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 1.0);

  EXPECT_NEAR(arm_a_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[1], 10, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[1], 0, 0.001);
}

TEST_F(PoseTest, apply_action_multiple_objects_single_slot)
{
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);

  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].location", 0}, {1, 5}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneB\"].location", 0}, {1, 5}, key_settings);

  bPoseChannel *arm_a_bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *arm_a_bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");

  bPoseChannel *arm_b_bone_a = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneA");
  bPoseChannel *arm_b_bone_b = BKE_pose_channel_find_name(obj_armature_b->pose, "BoneB");

  Vector<bPoseChannel *> all_bones = {arm_a_bone_a, arm_a_bone_b, arm_b_bone_a, arm_b_bone_b};

  for (bPoseChannel *pose_bone : all_bones) {
    pose_bone->flag &= ~POSE_SELECTED;
    pose_bone->loc[0] = 0.0;
    pose_bone->loc[1] = 0.0;
  }

  AnimationEvalContext eval_context = {nullptr, 1.0f};
  animrig::pose_apply_action({obj_armature_a, obj_armature_b}, *pose_action, &eval_context, 1.0);

  /* No bones are selected, this should affect all bones. Armature B has no slot, it should fall
   * back to slot 0. */
  EXPECT_NEAR(arm_a_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_a_bone_b->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_b_bone_a->loc[0], 5, 0.001);
  EXPECT_NEAR(arm_b_bone_b->loc[0], 5, 0.001);
}

static void reset_pose_bone_rotations(bPoseChannel &pose_bone)
{
  pose_bone.eul[0] = 0;
  pose_bone.eul[1] = 0;
  pose_bone.eul[2] = 0;

  pose_bone.quat[0] = 1;
  pose_bone.quat[1] = 0;
  pose_bone.quat[2] = 0;
  pose_bone.quat[3] = 0;

  pose_bone.rotAngle = 0;
  pose_bone.rotAxis[0] = 0;
  pose_bone.rotAxis[1] = 0;
  pose_bone.rotAxis[2] = 0;
}

TEST_F(PoseTest, apply_action_differing_rotation_mode_from_euler)
{
  /* When the pose has a different rotation mode than the data it is being applied to, the system
   * should convert the rotation. */
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);

  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_euler", 0}, {1, 3.14}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_euler", 1}, {1, 1}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_euler", 2}, {1, 0}, key_settings);

  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  const bke::PChanBone pchanbone_a{bone_a, bone_a->bone_get(*obj_armature_a)};
  AnimationEvalContext eval_context = {nullptr, 1.0f};

  /* First check that applying works if the rotation mode matches. */
  bone_a->rotmode = ROT_MODE_XYZ;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  EXPECT_NEAR(bone_a->eul[0], 3.14, 0.001);
  EXPECT_NEAR(bone_a->eul[1], 1, 0.001);
  EXPECT_NEAR(bone_a->eul[2], 0, 0.001);

  BKE_pchan_calc_mat(pchanbone_a);
  float expected_matrix[4][4];
  copy_m4_m4(expected_matrix, bone_a->chan_mat);

  /* Check that other rotation modes work the same as applying euler directly. */
  bone_a->rotmode = ROT_MODE_QUAT;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  bone_a->rotmode = ROT_MODE_AXISANGLE;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  /* Not doing blend testing here since the rotation matrix will not align. Component wise
   * interpolation of euler angles and matrix interpolation is expected to yield different
   * results. */
}

TEST_F(PoseTest, apply_action_differing_rotation_mode_from_quaternion)
{
  /* When the pose has a different rotation mode than the data it is being applied to, the system
   * should convert the rotation. */
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);

  float quaternion[4] = {0.877, 0.11, -0.483, -0.164};
  /* We have to have a normalized quaternion otherwise the resulting matrix will be off between
   * different rotation modes. */
  normalize_qt(quaternion);
  keyframe_data->keyframe_insert(bmain,
                                 slot_a,
                                 {"pose.bones[\"BoneA\"].rotation_quaternion", 0},
                                 {1, quaternion[0]},
                                 key_settings);
  keyframe_data->keyframe_insert(bmain,
                                 slot_a,
                                 {"pose.bones[\"BoneA\"].rotation_quaternion", 1},
                                 {1, quaternion[1]},
                                 key_settings);
  keyframe_data->keyframe_insert(bmain,
                                 slot_a,
                                 {"pose.bones[\"BoneA\"].rotation_quaternion", 2},
                                 {1, quaternion[2]},
                                 key_settings);
  keyframe_data->keyframe_insert(bmain,
                                 slot_a,
                                 {"pose.bones[\"BoneA\"].rotation_quaternion", 3},
                                 {1, quaternion[3]},
                                 key_settings);

  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  const bke::PChanBone pchanbone_a{bone_a, bone_a->bone_get(*obj_armature_a)};
  AnimationEvalContext eval_context = {nullptr, 1.0f};

  /* First check that applying works if the rotation mode matches. */
  bone_a->rotmode = ROT_MODE_QUAT;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  EXPECT_NEAR(bone_a->quat[0], quaternion[0], 0.001);
  EXPECT_NEAR(bone_a->quat[1], quaternion[1], 0.001);
  EXPECT_NEAR(bone_a->quat[2], quaternion[2], 0.001);
  EXPECT_NEAR(bone_a->quat[3], quaternion[3], 0.001);

  BKE_pchan_calc_mat(pchanbone_a);
  float expected_matrix[4][4];
  copy_m4_m4(expected_matrix, bone_a->chan_mat);

  /* Check that other rotation modes work the same as applying quaternion directly. */
  bone_a->rotmode = ROT_MODE_XYZ;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  bone_a->rotmode = ROT_MODE_AXISANGLE;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  reset_pose_bone_rotations(*bone_a);

  /* Also test with blend factor other than 1. */
  bone_a->rotmode = ROT_MODE_QUAT;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  copy_m4_m4(expected_matrix, bone_a->chan_mat);

  bone_a->rotmode = ROT_MODE_AXISANGLE;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  bone_a->rotmode = ROT_MODE_XYZ;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);
}

TEST_F(PoseTest, apply_action_differing_rotation_mode_from_axisangle)
{
  /* When the pose has a different rotation mode than the data it is being applied to, the system
   * should convert the rotation. */
  Slot &slot_a = pose_action->slot_add_for_id(obj_armature_a->id);

  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_axis_angle", 0}, {1, 0.66}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_axis_angle", 1}, {1, -0.3}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_axis_angle", 2}, {1, 0.86}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot_a, {"pose.bones[\"BoneA\"].rotation_axis_angle", 3}, {1, -0.42}, key_settings);

  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  const bke::PChanBone pchanbone_a{bone_a, bone_a->bone_get(*obj_armature_a)};
  AnimationEvalContext eval_context = {nullptr, 1.0f};

  /* First check that applying works if the rotation mode matches. */
  bone_a->rotmode = ROT_MODE_AXISANGLE;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  EXPECT_NEAR(bone_a->rotAngle, 0.66, 0.001);
  EXPECT_NEAR(bone_a->rotAxis[0], -0.3, 0.001);
  EXPECT_NEAR(bone_a->rotAxis[1], 0.86, 0.001);
  EXPECT_NEAR(bone_a->rotAxis[2], -0.42, 0.001);

  BKE_pchan_calc_mat(pchanbone_a);
  float expected_matrix[4][4];
  copy_m4_m4(expected_matrix, bone_a->chan_mat);

  /* Check that other rotation modes work the same as applying quaternion directly. */
  bone_a->rotmode = ROT_MODE_XYZ;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  bone_a->rotmode = ROT_MODE_QUAT;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 1.0);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  reset_pose_bone_rotations(*bone_a);

  /* Also test with blend factor other than 1. */
  bone_a->rotmode = ROT_MODE_AXISANGLE;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  copy_m4_m4(expected_matrix, bone_a->chan_mat);

  bone_a->rotmode = ROT_MODE_QUAT;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);

  bone_a->rotmode = ROT_MODE_XYZ;
  animrig::pose_apply_action({obj_armature_a}, *pose_action, &eval_context, 0.7);
  BKE_pchan_calc_mat(pchanbone_a);
  EXPECT_M4_NEAR(expected_matrix, bone_a->chan_mat, 0.001);
}

/* Angelo: pose blending takes the rotation path for Blender's own rotation properties only,
 * decided by the resolved property, never by a name that merely looks like a rotation. */
TEST_F(PoseTest, builtin_rotation_property_is_decided_by_the_property)
{
  bPoseChannel *pchan = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  ASSERT_NE(pchan, nullptr);
  PointerRNA bone_ptr = RNA_pointer_create_discrete(&obj_armature_a->id, RNA_PoseBone, pchan);
  PointerRNA object_ptr = RNA_id_pointer_create(&obj_empty->id);
  PointerRNA armature_ptr = RNA_id_pointer_create(static_cast<ID *>(obj_armature_a->data));

  for (const char *name : {"rotation_euler", "rotation_quaternion", "rotation_axis_angle"}) {
    EXPECT_TRUE(is_builtin_rotation_property(bone_ptr, RNA_struct_find_property(&bone_ptr, name)))
        << name;
    EXPECT_TRUE(
        is_builtin_rotation_property(object_ptr, RNA_struct_find_property(&object_ptr, name)))
        << name;
  }
  /* Same-size float arrays that are not the rotation, on the same structs. */
  for (const char *name : {"location", "scale", "custom_shape_rotation_euler"}) {
    EXPECT_FALSE(is_builtin_rotation_property(bone_ptr, RNA_struct_find_property(&bone_ptr, name)))
        << name;
  }
  for (const char *name : {"delta_rotation_euler", "delta_rotation_quaternion", "location"}) {
    EXPECT_FALSE(
        is_builtin_rotation_property(object_ptr, RNA_struct_find_property(&object_ptr, name)))
        << name;
  }
  /* A pose bone's rotation property asked of another struct, and no property at all. */
  EXPECT_FALSE(is_builtin_rotation_property(
      armature_ptr, RNA_struct_find_property(&bone_ptr, "rotation_euler")));
  EXPECT_FALSE(is_builtin_rotation_property(bone_ptr, nullptr));
}

/* Angelo: Cancel on a pose blend restores each bone's property groups as backed up: a group made
 * since is freed (no leak), an entry added since is removed, a changed value comes back. */
TEST_F(PoseTest, pose_backup_restores_property_groups_exactly)
{
  Slot &slot = pose_action->slot_add();
  keyframe_data->keyframe_insert(
      bmain, slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  keyframe_data->keyframe_insert(
      bmain, slot, {"pose.bones[\"BoneB\"].location", 0}, {1, 10}, key_settings);
  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  bPoseChannel *bone_b = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneB");
  ASSERT_EQ(bone_a->system_properties, nullptr);
  /* BoneB starts with a group holding one value. */
  bone_b->system_properties = bke::idprop::create_group("system").release();
  IDP_AddToGroup(bone_b->system_properties, bke::idprop::create("kept", 1.0f).release());

  PoseBackup *backup = BKE_pose_backup_create_all_bones({obj_armature_a}, pose_action);
  /* Verify that freeing a newly materialized top-level group actually releases its allocations
   * (the pre-fix shallow copy nulled the pointer by overwriting it and leaked the group). */
  const unsigned int blocks_before = MEM_get_memory_blocks_in_use();
  const size_t bytes_before = MEM_get_memory_in_use();
  bone_a->system_properties = bke::idprop::create_group("system").release();
  IDP_AddToGroup(bone_a->system_properties,
                 bke::idprop::create("rotation_custom_euler", 2.0f).release());
  EXPECT_GT(MEM_get_memory_blocks_in_use(), blocks_before);
  EXPECT_GT(MEM_get_memory_in_use(), bytes_before);

  BKE_pose_backup_restore(backup);
  EXPECT_EQ(bone_a->system_properties, nullptr);
  EXPECT_EQ(MEM_get_memory_blocks_in_use(), blocks_before);
  EXPECT_EQ(MEM_get_memory_in_use(), bytes_before);

  /* Also verify an existing group on BoneB: added entry removed and freed, changed value back. */
  IDP_AddToGroup(bone_b->system_properties, bke::idprop::create("added", 3.0f).release());
  IDP_float_set(IDP_GetPropertyFromGroup(bone_b->system_properties, "kept"), 9.0f);
  EXPECT_GT(MEM_get_memory_blocks_in_use(), blocks_before);

  BKE_pose_backup_restore(backup);
  EXPECT_EQ(bone_a->system_properties, nullptr);
  ASSERT_NE(bone_b->system_properties, nullptr);
  EXPECT_EQ(IDP_GetPropertyFromGroup(bone_b->system_properties, "added"), nullptr);
  EXPECT_EQ(IDP_float_get(IDP_GetPropertyFromGroup(bone_b->system_properties, "kept")), 1.0f);
  EXPECT_EQ(MEM_get_memory_blocks_in_use(), blocks_before);
  EXPECT_EQ(MEM_get_memory_in_use(), bytes_before);
  BKE_pose_backup_free(backup);
}

TEST_F(PoseTest, pose_backup_restores_nested_groups_in_place_across_previews)
{
  Slot &slot = pose_action->slot_add();
  keyframe_data->keyframe_insert(
      bmain, slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  /* An add-on's registered PointerProperty group "settings" with two values. */
  bone_a->system_properties = bke::idprop::create_group("system").release();
  IDProperty *settings = bke::idprop::create_group("settings").release();
  IDP_AddToGroup(settings, bke::idprop::create("kept", 1.0f).release());
  IDP_AddToGroup(settings, bke::idprop::create("mode", 4).release());
  IDP_AddToGroup(bone_a->system_properties, settings);

  PoseBackup *backup = BKE_pose_backup_create_all_bones({obj_armature_a}, pose_action);
  /* Two partial previews, each restored before the next, then Cancel (a last restore): each
   * sets a new entry inside the existing nested group, changes, retypes and removes others. */
  for (const float gain : {0.25f, 0.75f}) {
    IDProperty *live = IDP_GetPropertyFromGroup(bone_a->system_properties, "settings");
    ASSERT_EQ(live, settings);
    EXPECT_EQ(IDP_GetPropertyFromGroup(live, "gain"), nullptr);
    IDP_AddToGroup(live, bke::idprop::create("gain", gain).release());
    IDP_float_set(IDP_GetPropertyFromGroup(live, "kept"), 9.0f);
    IDP_ReplaceInGroup(live, bke::idprop::create("mode", 2.5f).release());
    BKE_pose_backup_restore(backup);
  }
  IDProperty *mode = IDP_GetPropertyFromGroup(settings, "mode");
  IDP_FreeFromGroup(settings, IDP_GetPropertyFromGroup(settings, "kept"));
  BKE_pose_backup_restore(backup);

  /* Restored in place: the same group (RNA pointers stay valid), exactly the backed-up entries. */
  EXPECT_EQ(IDP_GetPropertyFromGroup(bone_a->system_properties, "settings"), settings);
  EXPECT_EQ(IDP_GetPropertyFromGroup(settings, "gain"), nullptr);
  ASSERT_NE(IDP_GetPropertyFromGroup(settings, "kept"), nullptr);
  EXPECT_EQ(IDP_float_get(IDP_GetPropertyFromGroup(settings, "kept")), 1.0f);
  ASSERT_EQ(mode->type, IDP_INT);
  EXPECT_EQ(IDP_int_get(mode), 4);
  int entries = 0;
  for (const IDProperty &entry : settings->data.group) {
    UNUSED_VARS(entry);
    entries++;
  }
  EXPECT_EQ(entries, 2);
  BKE_pose_backup_free(backup);
}

TEST_F(PoseTest, pose_backup_restores_deep_groups_ghost_flag_idparray_and_custom_props)
{
  Slot &slot = pose_action->slot_add();
  keyframe_data->keyframe_insert(
      bmain, slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");

  /* Deep nesting (outer.inner.keep), a ghost-flagged scalar, and an IDP_IDPARRAY element group on
   * system_properties, plus a nested group on custom properties (pchan->prop). */
  bone_a->system_properties = bke::idprop::create_group("system").release();
  IDProperty *outer = bke::idprop::create_group("outer").release();
  IDProperty *inner = bke::idprop::create_group("inner").release();
  IDProperty *ghost = bke::idprop::create("ghost", 1.5f).release();
  ghost->flag |= IDP_FLAG_GHOST;
  IDP_AddToGroup(inner, ghost);
  IDP_AddToGroup(outer, inner);
  IDP_AddToGroup(bone_a->system_properties, outer);

  IDProperty *items = IDP_NewIDPArray("items");
  IDProperty *item0 = bke::idprop::create_group("item0").release();
  IDP_AddToGroup(item0, bke::idprop::create("keep", 2.0f).release());
  IDP_AppendArray(items, item0);
  MEM_delete(item0);
  IDP_AddToGroup(bone_a->system_properties, items);

  bone_a->prop = bke::idprop::create_group("prop").release();
  IDProperty *custom_nested = bke::idprop::create_group("custom_nested").release();
  IDP_AddToGroup(custom_nested, bke::idprop::create("base", 3.0f).release());
  IDP_AddToGroup(bone_a->prop, custom_nested);

  PoseBackup *backup = BKE_pose_backup_create_all_bones({obj_armature_a}, pose_action);

  /* Simulate blend preview mutations at every level. */
  IDP_AddToGroup(inner, bke::idprop::create("val", 7.0f).release());
  ghost->flag &= ~IDP_FLAG_GHOST;
  IDP_float_set(ghost, 9.0f);
  IDProperty *live_item0 = IDP_GetIndexArray(
      IDP_GetPropertyFromGroup(bone_a->system_properties, "items"), 0);
  IDP_AddToGroup(live_item0, bke::idprop::create("added", 4.0f).release());
  IDP_AddToGroup(custom_nested, bke::idprop::create("extra", 5.0f).release());

  BKE_pose_backup_restore(backup);

  EXPECT_EQ(IDP_GetPropertyFromGroup(bone_a->system_properties, "outer"), outer);
  EXPECT_EQ(IDP_GetPropertyFromGroup(outer, "inner"), inner);
  EXPECT_EQ(IDP_GetPropertyFromGroup(inner, "val"), nullptr);
  IDProperty *restored_ghost = IDP_GetPropertyFromGroup(inner, "ghost");
  ASSERT_NE(restored_ghost, nullptr);
  EXPECT_EQ(IDP_float_get(restored_ghost), 1.5f);
  EXPECT_NE(restored_ghost->flag & IDP_FLAG_GHOST, 0);

  IDProperty *restored_items = IDP_GetPropertyFromGroup(bone_a->system_properties, "items");
  ASSERT_NE(restored_items, nullptr);
  ASSERT_EQ(restored_items->len, 1);
  IDProperty *restored_item0 = IDP_GetIndexArray(restored_items, 0);
  EXPECT_EQ(IDP_GetPropertyFromGroup(restored_item0, "added"), nullptr);
  ASSERT_NE(IDP_GetPropertyFromGroup(restored_item0, "keep"), nullptr);
  EXPECT_EQ(IDP_float_get(IDP_GetPropertyFromGroup(restored_item0, "keep")), 2.0f);

  EXPECT_EQ(IDP_GetPropertyFromGroup(bone_a->prop, "custom_nested"), custom_nested);
  EXPECT_EQ(IDP_GetPropertyFromGroup(custom_nested, "extra"), nullptr);
  ASSERT_NE(IDP_GetPropertyFromGroup(custom_nested, "base"), nullptr);
  EXPECT_EQ(IDP_float_get(IDP_GetPropertyFromGroup(custom_nested, "base")), 3.0f);

  BKE_pose_backup_free(backup);
}

/* Angelo: pose blending and Pose Library Auto Key share one curve eligibility check covering
 * muted curves, muted channel groups, disabled curves, and empty curves. */
TEST_F(PoseTest, pose_fcurve_is_evaluatable_filters_skipped_channels)
{
  Slot &slot = pose_action->slot_add();
  keyframe_data->keyframe_insert(
      bmain, slot, {"pose.bones[\"BoneA\"].location", 0}, {1, 10}, key_settings);
  Channelbag &bag = keyframe_data->channelbag_for_slot_ensure(slot);

  FCurve *fcu = bag.fcurve_find({"pose.bones[\"BoneA\"].location", 0});
  ASSERT_NE(fcu, nullptr);
  EXPECT_TRUE(pose_fcurve_is_evaluatable(*fcu));

  fcu->flag |= FCURVE_MUTED;
  EXPECT_FALSE(pose_fcurve_is_evaluatable(*fcu));
  fcu->flag &= ~FCURVE_MUTED;
  EXPECT_TRUE(pose_fcurve_is_evaluatable(*fcu));

  fcu->flag |= FCURVE_DISABLED;
  EXPECT_FALSE(pose_fcurve_is_evaluatable(*fcu));
  fcu->flag &= ~FCURVE_DISABLED;
  EXPECT_TRUE(pose_fcurve_is_evaluatable(*fcu));

  bActionGroup &group = bag.channel_group_create("MutedGroup");
  ASSERT_TRUE(bag.fcurve_assign_to_channel_group(*fcu, group));
  fcu = bag.fcurve_find({"pose.bones[\"BoneA\"].location", 0});
  ASSERT_NE(fcu, nullptr);
  EXPECT_TRUE(pose_fcurve_is_evaluatable(*fcu));

  group.flag |= AGRP_MUTED;
  EXPECT_FALSE(pose_fcurve_is_evaluatable(*fcu));
  group.flag &= ~AGRP_MUTED;
  EXPECT_TRUE(pose_fcurve_is_evaluatable(*fcu));

  FCurve *empty_fcu = bag.fcurve_create_unique(bmain, {"pose.bones[\"BoneB\"].location", 0});
  ASSERT_NE(empty_fcu, nullptr);
  EXPECT_FALSE(pose_fcurve_is_evaluatable(*empty_fcu));
}

/* Angelo: write-free RNA path validation matches BKE_animsys_rna_path_resolve's animatability
 * and array-bounds rules for direct, custom, and nested paths without allocating IDProperties. */
TEST_F(PoseTest, rna_path_writes_component_write_free_validates_nested_and_malformed_paths)
{
  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  ASSERT_NE(bone_a, nullptr);
  PointerRNA bone_ptr = RNA_pointer_create_discrete(&obj_armature_a->id, RNA_PoseBone, bone_a);

  auto resolves = [&](const char *subpath_str, const int array_index) {
    const std::optional<ParsedRNAPath<>> parsed = ParsedRNAPath<>::from_string(subpath_str);
    EXPECT_TRUE(parsed.has_value()) << subpath_str;
    return parsed.has_value() &&
           rna_path_writes_component_write_free(bone_ptr, *parsed, array_index);
  };

  /* Built-in array bounds and scalar index tolerance. */
  EXPECT_TRUE(resolves("location", 0));
  EXPECT_TRUE(resolves("location", 2));
  EXPECT_FALSE(resolves("location", -1));
  EXPECT_FALSE(resolves("location", 3));
  EXPECT_TRUE(resolves("rotation_quaternion", 3));
  EXPECT_FALSE(resolves("rotation_quaternion", 7));
  EXPECT_TRUE(resolves("bbone_easein", 0));
  EXPECT_TRUE(resolves("bbone_easein", 5));
  EXPECT_FALSE(resolves("nonexistent_prop", 0));

  /* Direct and nested custom properties (IDP_ID -> Object.location, IDP_GROUP -> float). */
  bone_a->prop = bke::idprop::create_group("prop").release();
  IDP_AddToGroup(bone_a->prop, bke::idprop::create("weight", 1.0f).release());
  IDP_AddToGroup(bone_a->prop, bke::idprop::create("target", &obj_empty->id).release());
  IDProperty *nested = bke::idprop::create_group("nested").release();
  IDP_AddToGroup(nested, bke::idprop::create("gain", 0.5f).release());
  IDP_AddToGroup(bone_a->prop, nested);

  EXPECT_TRUE(resolves("[\"weight\"]", 0));
  EXPECT_TRUE(resolves("[\"weight\"]", 3));
  EXPECT_FALSE(resolves("[\"missing\"]", 0));
  EXPECT_TRUE(resolves("[\"target\"].location", 1));
  EXPECT_FALSE(resolves("[\"target\"].location", 5));
  EXPECT_FALSE(resolves("[\"target\"].missing", 0));
  EXPECT_FALSE(resolves("[\"target\"]", 0));
  EXPECT_TRUE(resolves("[\"nested\"][\"gain\"]", 0));
  EXPECT_FALSE(resolves("[\"nested\"][\"missing\"]", 0));
  EXPECT_EQ(bone_a->system_properties, nullptr);
  EXPECT_EQ(obj_empty->id.system_properties, nullptr);
}

/* Angelo: active traversal through an unset runtime PointerProperty group validates both valid
 * leaves (including nested unset groups and array bounds) and missing leaves via StructRNA schema
 * inspection without materializing any backing IDProperty group. */
TEST_F(PoseTest, rna_path_writes_component_write_free_traverses_unset_runtime_group)
{
  bPoseChannel *bone_a = BKE_pose_channel_find_name(obj_armature_a->pose, "BoneA");
  ASSERT_NE(bone_a, nullptr);
  ASSERT_EQ(bone_a->system_properties, nullptr);
  PointerRNA bone_ptr = RNA_pointer_create_discrete(&obj_armature_a->id, RNA_PoseBone, bone_a);

  BlenderRNA &brna = RNA_blender_rna_get();
  StructRNA *inner_srna = RNA_def_struct_ptr(&brna, "PoseTestUnsetInnerGroup", RNA_PropertyGroup);
  ASSERT_NE(inner_srna, nullptr);
  PropertyRNA *inner_val = RNA_def_float(
      inner_srna, "val", 0.0f, -FLT_MAX, FLT_MAX, "", "", -100.0f, 100.0f);
  ASSERT_NE(inner_val, nullptr);
  RNA_def_property_duplicate_pointers(inner_srna, inner_val);

  StructRNA *outer_srna = RNA_def_struct_ptr(&brna, "PoseTestUnsetOuterGroup", RNA_PropertyGroup);
  ASSERT_NE(outer_srna, nullptr);
  PropertyRNA *gain_prop = RNA_def_float(
      outer_srna, "gain", 0.0f, -FLT_MAX, FLT_MAX, "", "", -100.0f, 100.0f);
  ASSERT_NE(gain_prop, nullptr);
  RNA_def_property_duplicate_pointers(outer_srna, gain_prop);
  PropertyRNA *vec_prop = RNA_def_float_vector(
      outer_srna, "vec", 3, nullptr, -FLT_MAX, FLT_MAX, "", "", -100.0f, 100.0f);
  ASSERT_NE(vec_prop, nullptr);
  RNA_def_property_duplicate_pointers(outer_srna, vec_prop);
  PropertyRNA *inner_ptr = RNA_def_pointer_runtime(outer_srna, "inner", inner_srna, "", "");
  ASSERT_NE(inner_ptr, nullptr);
  RNA_def_property_duplicate_pointers(outer_srna, inner_ptr);

  PropertyRNA *bone_group_prop = RNA_def_pointer_runtime(
      RNA_PoseBone, "qa_unset_group", outer_srna, "", "");
  ASSERT_NE(bone_group_prop, nullptr);
  RNA_def_property_duplicate_pointers(RNA_PoseBone, bone_group_prop);

  BLI_SCOPED_DEFER([&]() {
    RNA_def_property_free_identifier(RNA_PoseBone, "qa_unset_group");
    RNA_struct_free(&brna, outer_srna);
    RNA_struct_free(&brna, inner_srna);
  });

  auto resolves = [&](const char *subpath_str, const int array_index) {
    const std::optional<ParsedRNAPath<>> parsed = ParsedRNAPath<>::from_string(subpath_str);
    EXPECT_TRUE(parsed.has_value()) << subpath_str;
    return parsed.has_value() &&
           rna_path_writes_component_write_free(bone_ptr, *parsed, array_index);
  };

  EXPECT_EQ(bone_a->system_properties, nullptr);
  EXPECT_TRUE(resolves("qa_unset_group.gain", 0));
  EXPECT_TRUE(resolves("qa_unset_group.vec", 2));
  EXPECT_FALSE(resolves("qa_unset_group.vec", 5));
  EXPECT_FALSE(resolves("qa_unset_group.missing_leaf", 0));
  EXPECT_TRUE(resolves("qa_unset_group.inner.val", 0));
  EXPECT_FALSE(resolves("qa_unset_group.inner.missing_leaf", 0));
  EXPECT_EQ(bone_a->system_properties, nullptr);
}

}  // namespace animrig::tests
}  // namespace blender
