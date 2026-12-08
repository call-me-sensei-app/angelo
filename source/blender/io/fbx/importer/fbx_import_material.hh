/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup fbx
 */

#pragma once

#include <string>
struct ufbx_scene;
namespace blender {

struct FBXImportParams;
struct Main;
namespace io::fbx {

struct FbxElementMapping;
class TextureFolder;
/** False (nothing imported) when the texture folder held is not the one expected
 * (#FBXImportParams::texture_root_identity). `held`: a folder the import already held and checked
 * (textures are read through it), or null to hold one here. */
bool import_materials(Main *bmain,
                      const std::string &base_dir,
                      const ufbx_scene &fbx,
                      const FBXImportParams &params,
                      FbxElementMapping &mapping,
                      const TextureFolder *held = nullptr);

}  // namespace io::fbx
}  // namespace blender
