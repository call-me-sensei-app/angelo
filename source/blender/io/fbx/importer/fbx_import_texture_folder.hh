/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup fbx
 */

#pragma once

#include <memory>
#include <string_view>

namespace blender {
struct Image;
struct Main;

namespace io::fbx {

/** One held texture root per FOLDER import. Images own packed bytes from the checked file. */
class TextureFolder {
  struct Root;
  std::unique_ptr<Root> root_;
  bool refused_ = false;

 public:
  /**
   * \param expected_identity: Angelo: the root folder's identity as a check found it ("device:low:high",
   * #FBXImportParams::texture_root_identity), or empty. The root held here must be that very folder:
   * another (or one that can't be identified) holds nothing and is #refused.
   */
  TextureFolder(std::string_view basedir,
                std::string_view root,
                std::string_view expected_identity = {});
  ~TextureFolder();

  /** Angelo: the root held was not the folder #TextureFolder was told to expect. */
  bool refused() const
  {
    return refused_;
  }

  Image *load(Main *bmain, std::string_view reference, bool search_suffixes = false) const;
};

}  // namespace io::fbx
}  // namespace blender
