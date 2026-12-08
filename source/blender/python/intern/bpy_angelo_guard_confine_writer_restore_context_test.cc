/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <string>

#include "MEM_lifetime.hh"

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_tempfile.hh"

#include "BKE_global.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_node_legacy_types.hh"

#include "DNA_ID.h"
#include "DNA_customdata_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"
#include "bpy_angelo_guard_confine_writer_restore_test.hh"

namespace blender::angelo_guard::tests {
namespace {

using namespace angelo_writers;

TEST_F(ConfinementWriterRestoreTest, FileOutputReadsTemplateVariablesFromAnotherScene)
{
  RenderPath active(0xffff0130), other(0xffff0131);
  STRNCPY(other.scene.id.name, "SCSecond Scene");
  /* Both scenes can render from this compositor tree. The first scene's variables are unchanged. */
  bNodeTree tree{};
  STRNCPY(tree.id.name, "NTShared Compositor");
  tree.id.session_uid = 0xffff0132;
  SceneCompositorEffect first_effect{}, second_effect{};
  first_effect.node_group = second_effect.node_group = &tree;
  active.scene.compositor_effects = {&first_effect, &first_effect};
  other.scene.compositor_effects = {&second_effect, &second_effect};
  bNode node{};
  node.identifier = 7;
  node.type_legacy = CMP_NODE_OUTPUT_FILE;
  tree.nodes = {&node, &node};
  NodeCompositorFileOutput storage{};
  STRNCPY(storage.directory, "//passes");
  node.storage = &storage;
  char final_name[] = "{scene_name}";
  char preview[] = "Preview";
  NodeCompositorFileOutputItem item{};
  item.identifier = 3;
  item.name = final_name;
  storage.items = &item;
  storage.items_count = 1;
  const PointerRNA ptr(&tree.id, RNA_NodeCompositorFileOutputItem, &item);
  const Input input{InputKind::NamePart, &tree.id, &item, Property::NodeCompositorFileOutputItem_name};

  BLI_addtail(&G_MAIN->scenes, &active.scene);
  BLI_addtail(&G_MAIN->scenes, &other.scene);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(ptr, "name", [&] { item.name = preview; });
    STRNCPY(other.scene.id.name, "SCRenamed Scene");
    store(ptr, "name", [&] { item.name = final_name; });
  }
  EXPECT_EQ(BPY_angelo_guard_script_setter(&tree.id, input, nullptr), chat_identity_of(first_));
  G_MAIN->scenes.clear_no_delete();
}

TEST_F(ConfinementWriterRestoreTest, ALinkedInputsLibraryBaseCanChangeWithoutSaveAs)
{
  RenderPath path(0xffff0133);
  bke::library::LibraryRuntime runtime{};
  Library library{};
  library.runtime = &runtime;
  path.scene.id.lib = &library;
  BKE_library_filepath_set(G_MAIN, &library, "//first/lighting.blend");
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    BKE_library_filepath_set(G_MAIN, &library, "//second/lighting.blend");
    path.write("//artist.png");
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

struct WorkingDirectory {
  char original[FILE_MAX] = "";
  char root[FILE_MAX] = "";

  ~WorkingDirectory()
  {
    if (original[0]) {
      EXPECT_TRUE(BLI_change_working_dir(original));
    }
    if (root[0]) {
      EXPECT_EQ(BLI_delete(root, true, true), 0);
    }
  }
};

TEST_F(ConfinementWriterRestoreTest, ARelativeInputKeepsItsVoteWhenTheWorkingDirectoryChanges)
{
  WorkingDirectory directory;
  ASSERT_NE(BLI_current_working_dir(directory.original, sizeof(directory.original)), nullptr);
  char temp[FILE_MAX];
  BLI_temp_directory_path_get(temp, sizeof(temp));
  const std::string name = "angelo-writer-restore-" + unique_test_name();
  BLI_path_join(directory.root, sizeof(directory.root), temp, name.c_str());
  char first[FILE_MAX], second[FILE_MAX];
  BLI_path_join(first, sizeof(first), directory.root, "first");
  BLI_path_join(second, sizeof(second), directory.root, "second");
  ASSERT_TRUE(BLI_dir_create_recursive(first));
  ASSERT_TRUE(BLI_dir_create_recursive(second));
  ASSERT_TRUE(BLI_change_working_dir(first));

  RenderPath path(0xffff0134);
  path.set("frames/artist.png");
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("draft/preview.png");
    /* Native code changes the working directory here. Confined Python cannot call chdir. */
    ASSERT_TRUE(BLI_change_working_dir(second));
    path.write("frames/artist.png");
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, MultiresEqualPathOnAReplacementMeshKeepsTheNewVote)
{
  Mesh original{}, replacement{};
  STRNCPY(original.id.name, "MEOriginal");
  STRNCPY(replacement.id.name, "MEReplacement");
  original.id.session_uid = 0xffff0135;
  replacement.id.session_uid = 0xffff0136;
  CustomDataExternal original_external{}, replacement_external{};
  STRNCPY(original_external.filepath, "//surface.btx");
  STRNCPY(replacement_external.filepath, "//alternate.btx");
  original.corner_data.external = &original_external;
  replacement.corner_data.external = &replacement_external;

  Object object{};
  STRNCPY(object.id.name, "OBSculpt");
  object.id.session_uid = 0xffff0137;
  object.type = OB_MESH;
  object.data = &original.id;
  MultiresModifierData modifier{};
  modifier.modifier.type = eModifierType_Multires;
  modifier.modifier.persistent_uid = 17;
  object.modifiers = {&modifier.modifier, &modifier.modifier};
  const PointerRNA ptr(&object.id, RNA_MultiresModifier, &modifier);
  const Input input{InputKind::Location, &object.id, &modifier, Property::MultiresModifier_filepath};
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(ptr, "filepath", [&] { STRNCPY(original_external.filepath, "//preview.btx"); });
    object.data = &replacement.id;
    store(ptr, "filepath", [&] { STRNCPY(replacement_external.filepath, "//surface.btx"); });
  }
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, input, nullptr), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, UndoReplacingMainPreventsRestoreEvenWithLiveOriginalRNA)
{
  RenderPath path(0xffff0138), after_undo(0xffff0139);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    path.write("//artist.png");
    /* Memfile Undo replaces Main but can reuse unchanged IDs. Keep their same allocations,
     * values and session UIDs here so only the Main boundary can stop the restore. */
    Main *old = G_MAIN;
    G_MAIN = BKE_main_new();
    STRNCPY(G_MAIN->filepath, BKE_main_blendfile_path(old));
    BKE_main_free(old);
    after_undo.write("//preview.png");
    after_undo.write("//artist.png");
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
  EXPECT_EQ(after_undo.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, MainRetirementIsDetectedEvenAtTheSameAddress)
{
  RenderPath path(0xffff013a);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    path.write("//artist.png");
    /* Model the allocator retiring and then reusing this address. */
    mem_lifetime::invalidate(G_MAIN, sizeof(Main));
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, SaveAsUsesTheBlendPathAtEachInputsFirstEdit)
{
  RenderPath before(0xffff013b), after(0xffff013c);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    before.write("//preview.png");
    STRNCPY(G_MAIN->filepath, "/new-location/shot.blend");
    after.write("//preview.png");
    before.write("//artist.png");
    after.write("//artist.png");
  }
  EXPECT_EQ(before.vote(), chat_identity_of(first_));
  EXPECT_EQ(after.vote(), NOT_STEERED);
}

}  // namespace
}  // namespace blender::angelo_guard::tests
