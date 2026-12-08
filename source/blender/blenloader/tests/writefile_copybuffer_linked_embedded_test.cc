/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Copying a local object whose material is linked from another file into the copy/paste buffer
 * (View3D Copy: #PartialWriteContext::id_add with dependencies, then
 * #PartialWriteContext::write_as_copypaste_buffer) keeps the material's embedded node tree in the
 * same library as the material. Before upstream 40acedf8cd8 (`bke::id::id_lib_set`, fixing
 * upstream #162800) the buffer's library was set on the material only: its node tree kept the
 * source file's library pointer (stale data in the buffer) and assert builds stopped in
 * `propagate_status_to_embedded_ids`.
 *
 * Found by an assert-enabled run of an unrelated suite (gap-scatter B7, 2026-12-04); this case is
 * held out from upstream's own tests, which only switch their fixtures to the new helper.
 */

#include <chrono>
#include <filesystem>
#include <string>

#include "DNA_ID.h"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_tempfile.hh"

#include "BKE_blendfile.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_main_namemap.hh"
#include "BKE_material.hh"
#include "BKE_mesh.h"
#include "BKE_object.hh"
#include "BKE_report.hh"

#include "blendfile_loading_base_test.h"

namespace blender {
namespace {

using bke::blendfile::PartialWriteContext;

class WritefileCopybufferLinkedEmbeddedTest : public BlendfileLoadingBaseTest {
 protected:
  Main *bmain_ = nullptr;
  std::string directory_;
  ReportList reports_{};

  void SetUp() override
  {
    BKE_reports_init(&reports_, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);
    char temporary[FILE_MAX];
    BLI_temp_directory_path_get(temporary, sizeof(temporary));
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    char directory[FILE_MAX];
    BLI_path_join(directory,
                  sizeof(directory),
                  temporary,
                  ("blender_copybuffer_linked_" + std::to_string(nonce)).c_str());
    std::filesystem::create_directory(std::filesystem::path(directory));
    directory_ = directory;
    bmain_ = BKE_main_new();
    BLI_path_join(bmain_->filepath, sizeof(bmain_->filepath), directory, "scene.blend");
  }

  void TearDown() override
  {
    BKE_main_free(bmain_);
    BKE_reports_free(&reports_);
    std::error_code error;
    std::filesystem::remove_all(std::filesystem::path(directory_), error);
    BlendfileLoadingBaseTest::TearDown();
  }

  /** A material linked from `other.blend`, as reading a file leaves it: the material and its
   * embedded node tree both in that library. */
  Material *linked_material()
  {
    Library *lib = static_cast<Library *>(BKE_id_new(bmain_, ID_LI, "other.blend"));
    char lib_path[FILE_MAX];
    BLI_path_join(lib_path, sizeof(lib_path), directory_.c_str(), "other.blend");
    BKE_library_filepath_set(bmain_, lib, lib_path);

    Material *material = BKE_material_add(bmain_, "Linked");
    EXPECT_NE(material->nodetree, nullptr);
    BKE_main_namemap_remove_id(*bmain_, material->id);
    material->id.lib = lib;
    if (material->nodetree) {
      material->nodetree->id.lib = lib;
    }
    material->id.tag |= ID_TAG_EXTERN;
    BKE_main_namemap_get_unique_name(*bmain_, material->id, BKE_id_name(material->id));
    id_us_min(&material->id);
    return material;
  }
};

TEST_F(WritefileCopybufferLinkedEmbeddedTest, embedded_node_tree_follows_its_material_into_the_buffer)
{
  Material *material = linked_material();
  Object *object = BKE_object_add_only_object(bmain_, OB_MESH, "Local");
  Mesh *mesh = BKE_mesh_add(bmain_, "LocalMesh");
  BKE_mesh_assign_object(bmain_, object, mesh);
  id_us_min(&mesh->id);
  BKE_object_material_assign(bmain_, object, material, 1, BKE_MAT_ASSIGN_OBDATA);

  PartialWriteContext copybuffer{*bmain_};
  ID *object_copy = copybuffer.id_add(
      &object->id,
      PartialWriteContext::IDAddOptions{
          (PartialWriteContext::IDAddOperations::SET_FAKE_USER |
           PartialWriteContext::IDAddOperations::SET_CLIPBOARD_MARK |
           PartialWriteContext::IDAddOperations::ADD_DEPENDENCIES)},
      nullptr);
  ASSERT_NE(object_copy, nullptr);

  Material *material_copy = nullptr;
  for (Material &ma : copybuffer.bmain.materials) {
    material_copy = &ma;
  }
  ASSERT_NE(material_copy, nullptr);
  ASSERT_NE(material_copy->id.lib, nullptr);
  EXPECT_NE(material_copy->id.lib, material->id.lib) << "the buffer has its own library";
  ASSERT_NE(material_copy->nodetree, nullptr);
  EXPECT_EQ(material_copy->nodetree->id.lib, material_copy->id.lib);

  char buffer_path[FILE_MAX];
  BLI_path_join(buffer_path, sizeof(buffer_path), directory_.c_str(), "copybuffer.blend");
  EXPECT_TRUE(copybuffer.write_as_copypaste_buffer(buffer_path, reports_));
  EXPECT_EQ(material_copy->nodetree->id.lib, material_copy->id.lib);
}

}  // namespace
}  // namespace blender
