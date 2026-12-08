/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup fbx
 */

#include <algorithm>
#include <cmath>
#include <limits>
#include <optional>

#include "BKE_action.hh"
#include "BKE_armature.hh"
#include "BKE_lib_id.hh"
#include "BKE_object.hh"
#include "BKE_report.hh"

#include "BLI_math_matrix_c.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_math_vector.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_string.hh"

#include "DNA_object_types.h"

#include "ED_armature.hh"

#include "IO_fbx.hh"

#include "fbx_import_anim.hh"
#include "fbx_import_armature.hh"

namespace blender::io::fbx {

static constexpr double bone_connect_distance = 1.0e-4;

static bool usable_bone_position(const ufbx_vec3 &position)
{
  /* Edit bones use single-precision positions and squared distances. */
  return std::hypot(position.x, position.y, position.z) <
         std::sqrt(std::numeric_limits<float>::max()) / 4.0;
}

static bool normalize_bone_matrix(ufbx_matrix &matrix)
{
  if (!usable_bone_position(matrix.cols[3])) {
    return false;
  }
  for (int axis = 0; axis < 3; axis++) {
    ufbx_vec3 &column = matrix.cols[axis];
    const double length = std::hypot(column.x, column.y, column.z);
    if (!(length >= std::numeric_limits<float>::min() && length <= std::numeric_limits<float>::max()))
    {
      return false;
    }
    /* Normalize as Blender's importer always has, so usable matrices keep its exact values (ufbx only zeroes a
     * length below its epsilon, far under the float minimum checked above). */
    column = ufbx_vec3_normalize(column);
  }
  /* The normalized determinant measures how close the axes are to being coplanar, including
   * collinear axes. Keep enough precision for Blender's single-precision matrix operations. */
  return std::abs(ufbx_matrix_determinant(&matrix)) > std::numeric_limits<float>::epsilon();
}

static bool usable_bone_matrix(ufbx_matrix matrix)
{
  return normalize_bone_matrix(matrix);
}

static bool apply_bone_pose(bPoseChannel &pchan, const ufbx_matrix &pose)
{
  if (!matrix_fits_float(pose)) {
    return false;
  }

  /* Use Blender's pose decomposition, but keep its results off the channel until checked.
   * Even a float-representable matrix can overflow when computing its scale. */
  float matrix[4][4], location[3], rotation[3][3], scale[3], quaternion[4];
  matrix_to_m44(pose, matrix);
  mat4_to_loc_rot_size(location, rotation, scale, matrix);
  if (!std::ranges::all_of(scale, fits_float)) {
    return false;
  }
  BLI_assert(pchan.rotmode == ROT_MODE_QUAT);
  mat3_normalized_to_quat(quaternion, rotation);
  if (!std::ranges::all_of(quaternion, fits_float)) {
    return false;
  }
  copy_v3_v3(pchan.loc, location);
  copy_v3_v3(pchan.scale, scale);
  copy_qt_qt(pchan.quat, quaternion);
  return true;
}

struct ArmatureImportContext {
  Main &bmain;
  const ufbx_scene &fbx;
  const FBXImportParams &params;
  FbxElementMapping &mapping;

  struct NodeTransformAnim {
    const ufbx_anim_layer *layer;
    const ufbx_anim_prop *prop;
  };
  Map<const ufbx_node *, Vector<NodeTransformAnim>> node_transform_anims;
  bool used_fallback_orientation = false;
  bool kept_bind_pose = false;

  ArmatureImportContext(Main &main,
                        const ufbx_scene &fbx,
                        const FBXImportParams &params,
                        FbxElementMapping &mapping)
      : bmain(main), fbx(fbx), params(params), mapping(mapping)
  {
  }

  Object *create_armature_for_node(const ufbx_node *node);
  void create_armature_bones(const ufbx_node *node,
                             Object *arm_obj,
                             const Set<const ufbx_node *> &bone_nodes,
                             EditBone *parent_bone,
                             const ufbx_matrix &parent_mtx,
                             const ufbx_matrix &world_to_arm,
                             const float parent_bone_size,
                             std::optional<ufbx_matrix> parent_correction);
  void find_armatures(const ufbx_node *node);
  void calc_bone_bind_matrices();
  void gather_node_transform_anims();
  bool stays_at_rest_offset(const ufbx_node *node, const ufbx_vec3 &rest_offset) const;
};

void ArmatureImportContext::gather_node_transform_anims()
{
  Set<const ufbx_anim_layer *> seen_layers;
  for (const ufbx_anim_stack *stack : this->fbx.anim_stacks) {
    for (const ufbx_anim_layer *layer : stack->layers) {
      if (!seen_layers.add(layer)) {
        continue;
      }
      for (const ufbx_anim_prop &prop : layer->anim_props) {
        const ufbx_node *node = ufbx_as_node(prop.element);
        if (node && STR_ELEM(prop.prop_name.data,
                             UFBX_Lcl_Translation,
                             UFBX_Lcl_Rotation,
                             UFBX_Lcl_Scaling))
        {
          this->node_transform_anims.lookup_or_add_default(node).append({layer, &prop});
        }
      }
    }
  }
}

bool ArmatureImportContext::stays_at_rest_offset(const ufbx_node *node,
                                                 const ufbx_vec3 &rest_offset) const
{
  const auto at_rest = [&](const ufbx_vec3 &loc) {
    return std::hypot(loc.x - rest_offset.x, loc.y - rest_offset.y, loc.z - rest_offset.z) <
           bone_connect_distance;
  };
  if (!at_rest(node->local_transform.translation)) {
    return false;
  }
  const Vector<NodeTransformAnim> *anims = this->node_transform_anims.lookup_ptr(node);
  if (anims == nullptr) {
    return true;
  }

  /* Like animation import, sample all transform key times in each imported layer. Rotation
   * and scaling pivots can change the translation even without a translation curve. */
  Set<double> key_times;
  for (int64_t i = 0; i < anims->size();) {
    const ufbx_anim_layer *layer = (*anims)[i].layer;
    key_times.clear();
    for (; i < anims->size() && (*anims)[i].layer == layer; i++) {
      add_transform_key_times(*(*anims)[i].prop, key_times);
    }
    for (const double time : key_times) {
      const ufbx_vec3 loc = ufbx_evaluate_transform(layer->anim, node, time).translation;
      if (!at_rest(loc)) {
        return false;
      }
    }
  }
  return true;
}

Object *ArmatureImportContext::create_armature_for_node(const ufbx_node *node)
{
  BLI_assert_msg(node != nullptr, "fbx: node for armature creation should not be null");

  const char *arm_name = get_fbx_name(node->name, "Armature");
  const char *obj_name = get_fbx_name(node->name, "Armature");
#ifdef FBX_DEBUG_PRINT
  fprintf(g_debug_file, "create ARMATURE %s\n", arm_name);
#endif

  bArmature *arm = BKE_armature_add(&this->bmain, arm_name);
  Object *obj = BKE_object_add_only_object(&this->bmain, OB_ARMATURE, obj_name);
  obj->dtx |= OB_DRAW_IN_FRONT;
  obj->data = id_cast<ID *>(arm);
  this->mapping.imported_objects.add(obj);
  if (!node->is_root) {
    this->mapping.el_to_object.add(&node->element, obj);
    if (this->params.use_custom_props) {
      read_custom_properties(node->props, obj->id, this->params.props_enum_as_string);
    }
    /* Record world to fbx node matrix for the armature object. */
    ufbx_matrix world_to_arm = ufbx_identity_matrix;
    if (usable_bone_matrix(node->node_to_parent) && usable_bone_matrix(node->node_to_world)) {
      node_matrix_to_obj(node, obj, this->mapping);
      world_to_arm = ufbx_matrix_invert(&node->node_to_world);
    }
    else {
      this->used_fallback_orientation = true;
    }
    this->mapping.armature_world_to_arm_node_matrix.add(obj, world_to_arm);

    /* Record world to posed root node matrix. */
    if (node->bind_pose && node->bind_pose->is_bind_pose) {
      for (const ufbx_bone_pose &pose : node->bind_pose->bone_poses) {
        if (pose.bone_node == node) {
          if (usable_bone_matrix(pose.bone_to_world)) {
            world_to_arm = ufbx_matrix_invert(&pose.bone_to_world);
          }
          else {
            this->used_fallback_orientation = true;
          }
          break;
        }
      }
    }
    this->mapping.armature_world_to_arm_pose_matrix.add(obj, world_to_arm);
  }
  else {
    /* For armatures created at root, make them have the same rotation/scale
     * as done by ufbx for all regular nodes. */
    ufbx_matrix_to_obj(this->mapping.global_conv_matrix, obj);
    ufbx_matrix world_to_arm = ufbx_matrix_invert(&this->mapping.global_conv_matrix);
    this->mapping.armature_world_to_arm_pose_matrix.add(obj, world_to_arm);
    this->mapping.armature_world_to_arm_node_matrix.add(obj, world_to_arm);
  }
  return obj;
}

void ArmatureImportContext::create_armature_bones(const ufbx_node *node,
                                                  Object *arm_obj,
                                                  const Set<const ufbx_node *> &bone_nodes,
                                                  EditBone *parent_bone,
                                                  const ufbx_matrix &parent_mtx,
                                                  const ufbx_matrix &world_to_arm,
                                                  const float parent_bone_size,
                                                  const std::optional<ufbx_matrix> parent_correction)
{
  BLI_assert(node != nullptr && !node->is_root);
  bArmature *arm = id_cast<bArmature *>(arm_obj->data);

  /* Create an EditBone. */
  std::string name;
  if (node->is_geometry_transform_helper) {
    /* Name geometry transform adjustment helpers with parent name and _GeomAdjust suffix. */
    name = get_fbx_name(node->parent->name, "Bone") + std::string("_GeomAdjust");
  }
  else {
    name = get_fbx_name(node->name, "Bone");
  }
#ifdef FBX_DEBUG_PRINT
  fprintf(g_debug_file,
          "create BONE %s (parent %s) parent_mtx:\n",
          node->name.data,
          parent_bone ? parent_bone->name : "");
  print_matrix(parent_mtx);
#endif

  ufbx_matrix bone_mtx = this->mapping.get_node_bind_matrix(node);
  bone_mtx = ufbx_matrix_mul(&world_to_arm, &bone_mtx);
  const ufbx_matrix bind_offset = this->mapping.calc_local_bind_matrix(node, world_to_arm);
  const ufbx_matrix node_offset = ufbx_transform_to_matrix(&node->local_transform);
  /* The bone's rest offset from its parent, in the parent node's frame, as the rest matrix below is built: the
   * bind offset, or the local transform for a leaf without its own bind matrix (its rest is the parent's rest
   * times its local transform, so its current world pose must not stand in for a bind). */
  ufbx_vec3 rest_offset = bind_offset.cols[3];
  bool usable_bind = normalize_bone_matrix(bone_mtx) && usable_bone_matrix(bind_offset) &&
                     usable_bone_matrix(ufbx_matrix_invert(&bind_offset)) &&
                     usable_bone_matrix(node_offset);

#ifdef FBX_DEBUG_PRINT
  fprintf(g_debug_file, "  bone_mtx:\n");
  print_matrix(bone_mtx);
#endif

  /* Calculate bone tail position. Single precision as Blender's importer computes it, so usable rigs keep its exact
   * lengths (a usable position's squared length stays well inside float range). */
  float bone_size = 0.0f;
  int child_bone_count = 0;
  ufbx_vec3 child_direction = {0, 0, 0};
  for (const ufbx_node *fchild : node->children) {
    if (!bone_nodes.contains(fchild)) {
      continue;
    }

    /* Estimate child position from local transform, but if the child
     * is skinned/posed then use the posed transform instead. */
    ufbx_vec3 pos = fchild->local_transform.translation;
    if (this->mapping.bone_to_bind_matrix.contains(fchild)) {
      ufbx_matrix local_mtx = this->mapping.calc_local_bind_matrix(fchild, world_to_arm);
      pos = local_mtx.cols[3];
    }
    if (!usable_bone_position(pos)) {
      continue;
    }
    bone_size += math::length(float3(pos.x, pos.y, pos.z));
    child_bone_count++;
    child_direction.x += pos.x;
    child_direction.y += pos.y;
    child_direction.z += pos.z;
  }
  if (child_bone_count > 0) {
    bone_size /= child_bone_count;
  }
  else {
    /* This is leaf bone, set length to parent bone length. */
    bone_size = parent_bone_size;
    /* If we do not have actual pose/skin matrix for this bone, apply local transform onto parent
     * matrix. */
    if (usable_bind && !this->mapping.bone_to_bind_matrix.contains(node)) {
      bone_mtx = ufbx_matrix_mul(&parent_mtx, &node_offset);
      rest_offset = node_offset.cols[3];
      usable_bind = normalize_bone_matrix(bone_mtx);
#ifdef FBX_DEBUG_PRINT
      fprintf(g_debug_file, "  bone_mtx adj for non-posed bones:\n");
      print_matrix(bone_mtx);
#endif
    }
  }
  if (!usable_bind) {
    /* Keep the head when it can be represented. Use the parent's safe frame, or the armature's
     * frame at the root. Pose transforms based on the unusable bind are skipped. */
    const ufbx_vec3 head = bone_mtx.cols[3];
    bone_mtx = parent_mtx;
    if (usable_bone_position(head)) {
      bone_mtx.cols[3] = head;
    }
    this->mapping.bones_with_unusable_bind.add(node);
    this->used_fallback_orientation = true;
  }
  /* Zero length bones are automatically collapsed into their parent when you leave edit mode,
   * so enforce a minimum length. */
  bone_size = math::max(bone_size, 0.01f);
  this->mapping.bone_to_length.add(node, bone_size);

  /* Bones turned to point at their children: a bone whose children all sit at its head, or a leaf,
   * continues its parent's turn so a chain keeps one roll. The turn is held by value: a pointer into
   * #bone_to_axis_correction would dangle once a child's subtree grows the map. */
  std::optional<ufbx_matrix> correction;
  if (this->params.bone_orientation == eFBXBoneOrientation::Children) {
    if (usable_bind && child_bone_count > 0 &&
        std::hypot(child_direction.x, child_direction.y, child_direction.z) > 1e-8) {
      correction = bone_axis_correction_for(child_direction);
    }
    else {
      correction = parent_correction;
    }
    if (correction) {
      this->mapping.bone_to_axis_correction.add(node, *correction);
    }
  }

  EditBone *bone = ED_armature_ebone_add(arm, name.c_str());
  this->mapping.node_to_name.add(node, bone->name);
  this->mapping.node_is_blender_bone.add(node);
  this->mapping.bone_to_armature.add(node, arm_obj);
  bone->flag |= BONE_SELECTED;
  bone->parent = parent_bone;
  if (node->inherit_mode == UFBX_INHERIT_MODE_IGNORE_PARENT_SCALE) {
    bone->inherit_scale_mode = BONE_INHERIT_SCALE_NONE;
  }

  bone->tail[0] = 0.0f;
  bone->tail[1] = bone_size;
  bone->tail[2] = 0.0f;
  /* Set bone matrix. */
  float bone_matrix[4][4];
  if (correction) {
    const ufbx_matrix turned = ufbx_matrix_mul(&bone_mtx, &*correction);
    matrix_to_m44(turned, bone_matrix);
  }
  else {
    matrix_to_m44(bone_mtx, bone_matrix);
  }
  ED_armature_ebone_from_mat4(bone, bone_matrix);

#ifdef FBX_DEBUG_PRINT
  fprintf(g_debug_file,
          "  length %.3f head (%.3f %.3f %.3f) tail (%.3f %.3f %.3f)\n",
          adjf(bone_size),
          adjf(bone->head[0]),
          adjf(bone->head[1]),
          adjf(bone->head[2]),
          adjf(bone->tail[0]),
          adjf(bone->tail[1]),
          adjf(bone->tail[2]));
#endif

  /* A connected bone ignores pose translation. Its head must meet the actual parent tail in
   * rest and current poses, and its local offset must stay at its rest offset in every imported take. */
  if (usable_bind && parent_bone != nullptr &&
      !this->mapping.bones_with_unusable_bind.contains(node->parent))
  {
    const double connect_dist_sq = bone_connect_distance * bone_connect_distance;
    const float dist_sq_rest = math::distance_squared(float3(bone->head), float3(parent_bone->tail));
    if (dist_sq_rest < connect_dist_sq) {
      /* Bones seem connected in rest pose, now check their current transforms. */
      ufbx_vec3 self_head_cur_u = node->node_to_world.cols[3];
      ufbx_vec3 par_tail = {0, parent_bone_size, 0};
      if (parent_correction) {
        par_tail = ufbx_transform_position(&*parent_correction, par_tail);
      }
      ufbx_vec3 par_tail_cur_u = ufbx_transform_position(&node->parent->node_to_world, par_tail);
      const double distance = std::hypot(self_head_cur_u.x - par_tail_cur_u.x,
                                         self_head_cur_u.y - par_tail_cur_u.y,
                                         self_head_cur_u.z - par_tail_cur_u.z);

      if (distance < bone_connect_distance && this->stays_at_rest_offset(node, rest_offset)) {
        /* Connected in both cases. */
        bone->flag |= BONE_CONNECTED;
      }
    }
  }

  /* Recurse into child bones. */
  for (const ufbx_node *fchild : node->children) {
    if (!bone_nodes.contains(fchild)) {
      continue;
    }

    bool skip_child = false;
    if (this->params.ignore_leaf_bones) {
      if (node->children.count == 1 && fchild->children.count == 0 &&
          !mapping.bone_is_skinned.contains(fchild))
      {
        skip_child = true;
        /* We are skipping this bone, but still record it --
         * so that later code does not try to create an empty for it. */
        this->mapping.node_is_blender_bone.add(fchild);
      }
    }

    if (!skip_child) {
      create_armature_bones(
          fchild, arm_obj, bone_nodes, bone, bone_mtx, world_to_arm, bone_size, correction);
    }
  }
}

/* Need to create armature if we are root bone, or any child is a non-root bone. */
static bool need_create_armature_for_node(const ufbx_node *node)
{
  if (node->bone && node->bone->is_root) {
    return true;
  }
  for (const ufbx_node *fchild : node->children) {
    if (fchild->bone && !fchild->bone->is_root) {
      return true;
    }
  }
  return false;
}

static void find_bones(const ufbx_node *node, Set<const ufbx_node *> &r_bones)
{
  if (node->bone != nullptr) {
    r_bones.add(node);
  }
  for (const ufbx_node *child : node->children) {
    find_bones(child, r_bones);
  }
}

static void find_fake_bones(const ufbx_node *root_node,
                            const Set<const ufbx_node *> &bones,
                            Set<const ufbx_node *> &r_fake_bones)
{
  for (const ufbx_node *bone_node : bones) {
    const ufbx_node *node = bone_node->parent;
    while (!ELEM(node, nullptr, root_node)) {
      if (node->bone == nullptr) {
        r_fake_bones.add(node);
      }
      node = node->parent;
    }
  }
}

static Set<const ufbx_node *> find_all_bones(const ufbx_node *root_node)
{
  /* Find regular FBX bones nodes anywhere under our root armature node. */
  Set<const ufbx_node *> bones;
  find_bones(root_node, bones);

  /* There might be non-bone nodes in between, e.g. FBX structure being like:
   * BoneA -> MeshB -> BoneC -> MeshD. Blender Armature can only contain
   * bones, so in this case "MeshB" has to have a bone created for it as well.
   * "Fake bones" are any non-bone FBX nodes in between root armature node
   * and the actual bone node. */
  Set<const ufbx_node *> fake_bones;
  find_fake_bones(root_node, bones, fake_bones);
  for (const ufbx_node *b : fake_bones) {
    bones.add(b);
  }
  return bones;
}

void ArmatureImportContext::find_armatures(const ufbx_node *node)
{
  const bool needs_arm = need_create_armature_for_node(node);
  if (needs_arm) {
    /* Create armature. */
    Object *arm_obj = this->create_armature_for_node(node);
    ufbx_matrix world_to_arm = this->mapping.armature_world_to_arm_pose_matrix.lookup_default(
        arm_obj, ufbx_identity_matrix);

    Set<const ufbx_node *> bone_nodes = find_all_bones(node);

    /* Create bones in edit mode. */
    bArmature *arm = id_cast<bArmature *>(arm_obj->data);
    ED_armature_to_edit(arm);
    this->mapping.node_to_name.add(node, BKE_id_name(arm_obj->id));
    for (const ufbx_node *fchild : node->children) {
      if (bone_nodes.contains(fchild)) {
        create_armature_bones(
            fchild, arm_obj, bone_nodes, nullptr, ufbx_identity_matrix, world_to_arm, 1.0f, std::nullopt);
      }
    }

    ED_armature_from_edit(&this->bmain, arm);
    ED_armature_edit_free(arm);

    /* Setup pose on the object, and custom properties on the bone pose channels. */
    for (const ufbx_node *fbone : bone_nodes) {
      if (!this->mapping.node_is_blender_bone.contains(fbone)) {
        continue; /* Blender bone was not created for it (e.g. root bone in some cases). */
      }
      bPoseChannel *pchan = BKE_pose_channel_find_name(
          arm_obj->pose, this->mapping.node_to_name.lookup_default(fbone, "").c_str());
      if (pchan == nullptr) {
        continue;
      }
      read_custom_properties(fbone->props, *pchan, this->params.props_enum_as_string);

      /* For bones that have rest/bind information, put their current transform into
       * the current pose. */
      if (this->mapping.bone_to_bind_matrix.contains(fbone) &&
          !this->mapping.bones_with_unusable_bind.contains(fbone))
      {
        ufbx_matrix bind_local_mtx = this->mapping.calc_local_bind_matrix(fbone, world_to_arm);
        ufbx_matrix bind_local_mtx_inv = ufbx_matrix_invert(&bind_local_mtx);
        ufbx_transform xform = fbone->local_transform;
        if (fbone->node_depth <= 1) {
          ufbx_matrix matrix = ufbx_matrix_mul(&world_to_arm, &fbone->node_to_world);
          xform = ufbx_matrix_to_transform(&matrix);
        }
        ufbx_matrix pose_mtx = calc_bone_pose_matrix(
            xform, *fbone, bind_local_mtx_inv, this->mapping.bone_to_axis_correction.lookup_ptr(fbone));

        if (!apply_bone_pose(*pchan, pose_mtx)) {
          this->kept_bind_pose = true;
          continue;
        }

#ifdef FBX_DEBUG_PRINT
        fprintf(g_debug_file, "set POSE matrix of %s matrix_basis:\n", fbone->name.data);
        print_matrix(pose_mtx);
#endif
      }
    }
  }

  /* Recurse into children that have not been turned into bones yet. */
  for (const ufbx_node *fchild : node->children) {
    if (!this->mapping.node_is_blender_bone.contains(fchild)) {
      this->find_armatures(fchild);
    }
  }
}

void ArmatureImportContext::calc_bone_bind_matrices()
{
  /* Figure out bind matrices for bone nodes:
   * - Get them from "pose" objects in FBX that are marked as "bind pose",
   * - From all "skin deformer" objects in FBX; these override the ones from "poses".
   * - For all the bone nodes that do not have a matrix yet, record their world matrix
   *   as bind matrix. */
  for (const ufbx_pose *fpose : this->fbx.poses) {
    if (!fpose->is_bind_pose) {
      continue;
    }
    for (const ufbx_bone_pose &bone_pose : fpose->bone_poses) {
      const ufbx_matrix &bind_matrix = bone_pose.bone_to_world;
      this->mapping.bone_to_bind_matrix.add_overwrite(bone_pose.bone_node, bind_matrix);
#ifdef FBX_DEBUG_PRINT
      fprintf(g_debug_file, "bone POSE matrix %s\n", bone_pose.bone_node->name.data);
      print_matrix(bind_matrix);
#endif
    }
  }

  for (const ufbx_skin_deformer *fskin : this->fbx.skin_deformers) {
    for (const ufbx_skin_cluster *fbone : fskin->clusters) {
      const ufbx_matrix &bind_matrix = fbone->bind_to_world;
      this->mapping.bone_to_bind_matrix.add_overwrite(fbone->bone_node, bind_matrix);
      this->mapping.bone_is_skinned.add(fbone->bone_node);
#ifdef FBX_DEBUG_PRINT
      fprintf(g_debug_file, "bone SKIN matrix %s\n", fbone->bone_node->name.data);
      print_matrix(bind_matrix);
#endif
    }
  }
}

void import_armatures(Main &bmain,
                      const ufbx_scene &fbx,
                      FbxElementMapping &mapping,
                      const FBXImportParams &params)
{
  ArmatureImportContext context(bmain, fbx, params, mapping);
  context.calc_bone_bind_matrices();
  if (params.use_anim) {
    context.gather_node_transform_anims();
  }
  context.find_armatures(fbx.root_node);
  if (context.used_fallback_orientation) {
    BKE_report(
        params.reports, RPT_WARNING, "FBX used a fallback orientation for unusable bone transforms");
  }
  if (context.kept_bind_pose) {
    BKE_report(params.reports, RPT_WARNING, "FBX kept the bind pose for unusable bone poses");
  }
}

}  // namespace blender::io::fbx
