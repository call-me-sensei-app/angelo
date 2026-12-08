/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup fbx
 */

#pragma once

#include <string>

#include "BLI_path_utils.hh"

#include "DNA_ID.h"

#include "IO_orientation.hh"

namespace blender {

struct Mesh;
struct bContext;
struct ReportList;

/**
 * Behavior when the name of an imported material
 * conflicts with an existing material.
 */
enum class eFBXMtlNameCollisionMode {
  MakeUnique = 0,
  ReferenceExisting = 1,
};

/**
 * How imported bones are oriented. FBX joints carry no bone direction: Blender bones point along +Y of the
 * joint's frame (#Node), which is right for files written by Blender and wrong for applications whose joints
 * point along X (Maya, MotionBuilder, many engines) or Z. #Children turns each bone, by a constant 90 or 180
 * degree rotation of its own frame, to point at its children; the pose and animation are converted with it, so
 * the posed and skinned result is identical either way.
 */
enum class eFBXBoneOrientation {
  Node = 0,
  Children = 1,
};

enum class eFBXVertexColorMode {
  None = 0,
  sRGB = 1,
  Linear = 2,
};

enum class eFBXTextureAccess {
  All = 0,
  Folder = 1,
  Embedded = 2,
  References = 3,
};

struct FBXImportParams {
  char filepath[FILE_MAX] = "";
  float global_scale = 1.0f;
  eFBXMtlNameCollisionMode mtl_name_collision_mode = eFBXMtlNameCollisionMode::MakeUnique;
  eFBXVertexColorMode vertex_colors = eFBXVertexColorMode::sRGB;
  bool validate_meshes = true;
  bool use_custom_normals = true;
  bool import_subdivision = false;
  bool use_custom_props = true;
  bool props_enum_as_string = true;
  bool ignore_leaf_bones = false;
  eFBXBoneOrientation bone_orientation = eFBXBoneOrientation::Node;

  eFBXTextureAccess texture_access = eFBXTextureAccess::All;
  std::string texture_root;
  /** Angelo: the folder textures are looked up beside (empty: the FBX's own). A held copy of an FBX
   * imports with its original's folder, so its textures resolve as beside the original. */
  std::string texture_base;
  /** Angelo: the texture root's identity as a check found it ("device:low:high"), or empty: the root
   * the import holds must be that folder, or nothing is imported (an error). */
  std::string texture_root_identity;

  bool use_anim = true;
  float anim_offset = 1.0f;

  ReportList *reports = nullptr;
};

bool FBX_import(bContext *C, const FBXImportParams &params);

}  // namespace blender
