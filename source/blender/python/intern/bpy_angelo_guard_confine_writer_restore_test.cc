/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <string>
#include <thread>

#include "MEM_lifetime.hh"

#include "BLI_angelo_writers.hh"
#include "BLI_string.hh"
#include "BLI_string_ref.hh"

#include "BKE_blender_project.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_node_legacy_types.hh"

#include "DNA_ID.h"
#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"
#include "bpy_angelo_guard_confine_writer_restore_test.hh"

namespace blender::angelo_guard::tests {
namespace {

using namespace angelo_writers;

struct UdimTiles {
  Image image{};
  ImageTile first{}, second{};

  explicit UdimTiles(const unsigned int uid)
  {
    STRNCPY(image.id.name, "IMWriter Tiles");
    image.id.session_uid = uid;
    image.source = IMA_SRC_TILED;
    first.tile_number = 1001;
    second.tile_number = 1002;
    first.next = &second;
    second.prev = &first;
    image.tiles = {&first, &second};
  }

  void number(ImageTile &tile, const int number)
  {
    const PointerRNA ptr(&image.id, RNA_UDIMTile, &tile);
    store(ptr, "number", [&] { tile.tile_number = number; });
  }

  int vote(const ImageTile &tile) const
  {
    const Input input{InputKind::Refinement, &image.id, &tile, Property::UDIMTile_number};
    return BPY_angelo_guard_script_setter(&image.id, input, nullptr);
  }
};

TEST_F(ConfinementWriterRestoreTest, UdimRoundTripFollowsTheStoreBackToItsOriginalKey)
{
  UdimTiles tiles(0xffff012b);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    tiles.number(tiles.first, 1003);
    EXPECT_EQ(tiles.vote(tiles.first), chat_identity_of(first_));
    tiles.number(tiles.first, 1001);
    EXPECT_EQ(tiles.vote(tiles.first), chat_identity_of(first_));
  }
  EXPECT_EQ(tiles.vote(tiles.first), NOT_STEERED);
  tiles.first.tile_number = 1003;
  EXPECT_EQ(tiles.vote(tiles.first), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, SwappedUdimTilesKeepBothVotes)
{
  UdimTiles tiles(0xffff012c);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    tiles.number(tiles.first, 1003);
    tiles.number(tiles.second, 1001);
    tiles.number(tiles.first, 1002);
  }
  EXPECT_EQ(tiles.vote(tiles.first), chat_identity_of(first_));
  EXPECT_EQ(tiles.vote(tiles.second), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, StripNameRoundTripReturnsToItsOriginalRNAPath)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCSequencer");
  scene.id.session_uid = 0xffff012d;
  Editing editing{};
  Strip strip{};
  scene.ed = &editing;
  editing.seqbase = {&strip, &strip};
  STRNCPY(strip.name, "SQCut");
  const PointerRNA ptr(&scene.id, RNA_Strip, &strip);
  const Input input{InputKind::NamePart, &scene.id, &strip, Property::Strip_name};
  const std::string entry_key = writer_instance_key(ptr);
  ASSERT_NE(entry_key, unidentified_writer_instance);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(ptr, "name", [&] { STRNCPY(strip.name, "SQAssembly"); });
    EXPECT_NE(writer_instance_key(ptr), entry_key);
    EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), chat_identity_of(first_));
    store(ptr, "name", [&] { STRNCPY(strip.name, "SQCut"); });
    EXPECT_EQ(writer_instance_key(ptr), entry_key);
    EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), chat_identity_of(first_));
  }
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), NOT_STEERED);
}

TEST_F(ConfinementWriterRestoreTest, OwnershipCheckAcceptsOnlyPointersWithOwnerAndData)
{
  Scene scene{};
  EXPECT_FALSE(writer_instance_still_owned(PointerRNA{}));
  EXPECT_FALSE(writer_instance_still_owned(PointerRNA(nullptr, RNA_RenderSettings, &scene.r)));
  EXPECT_FALSE(writer_instance_still_owned(PointerRNA(&scene.id, RNA_RenderSettings, nullptr)));
}

TEST_F(ConfinementWriterRestoreTest, IdStoresShareOneMainWatchAndEachWatchTheirAllocationOnce)
{
  RenderPath left(0xffff012e), right(0xffff012f);
  const PointerRNA left_id(&left.scene.id, RNA_ID, &left.scene.id);
  const PointerRNA right_id(&right.scene.id, RNA_ID, &right.scene.id);
  const Input left_name{InputKind::NamePart, left_id.owner_id, left_id.data, Property::ID_name};
  const auto watch_count = mem_lifetime::watch_count[0].load();
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(left_id, "name", [&] { STRNCPY(left.scene.id.name, "SCDraft"); });
    store(right_id, "name", [&] { STRNCPY(right.scene.id.name, "SCAlternate"); });
    EXPECT_EQ(mem_lifetime::watch_count[0].load(), watch_count + 3);
    store(left_id, "name", [&] { STRNCPY(left.scene.id.name, "SCRestore Scene"); });
    EXPECT_EQ(BPY_angelo_guard_script_setter(left_id.owner_id, left_name, nullptr), chat_identity_of(first_));
  }
  EXPECT_EQ(mem_lifetime::watch_count[0].load(), watch_count);
  EXPECT_EQ(BPY_angelo_guard_script_setter(left_id.owner_id, left_name, nullptr), NOT_STEERED);
}

TEST_F(ConfinementWriterRestoreTest, ACallRestoresOnlyTheEntryVote)
{
  RenderPath path(0xffff0120);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    EXPECT_EQ(path.vote(), chat_identity_of(first_));
    path.write("//artist.png");
    EXPECT_EQ(path.vote(), chat_identity_of(first_));
  }
  EXPECT_EQ(path.vote(), NOT_STEERED);
  path.set("//preview.png");
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, ASecondCallChoosesItsOwnValue)
{
  RenderPath path(0xffff0121);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
  }
  {
    WriterRestoreScope scope(first_);
    path.write("//artist.png");
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, ACallRestoresAnotherChatsVote)
{
  RenderPath path(0xffff0122);
  {
    const RunChat chat(second_);
    path.write("//artist.png");
  }
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    path.write("//artist.png");
    EXPECT_EQ(path.vote(), 0);
  }
  EXPECT_EQ(path.vote(), chat_identity_of(second_));
}

TEST_F(ConfinementWriterRestoreTest, FirstSameValueStorePreservesTheEntryVote)
{
  RenderPath path(0xffff0123);
  {
    const RunChat chat(first_);
    {
      WriterRestoreScope scope(first_);
      path.write("//artist.png");
      EXPECT_EQ(path.vote(), chat_identity_of(first_));
    }
    EXPECT_EQ(path.vote(), NOT_STEERED);
    path.write("//artist.png");
  }
  const RunChat chat(second_);
  path.write("//artist.png");
  {
    WriterRestoreScope scope(second_);
    path.write("//artist.png");
    EXPECT_EQ(path.vote(), 0);
  }
  EXPECT_EQ(path.vote(), 0);
}

TEST_F(ConfinementWriterRestoreTest, EntryValueIsReadAtTheFirstWriterStore)
{
  RenderPath path(0xffff013d);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    /* An earlier operation has populated the property without a setter vote. */
    path.set("//initial-output.png");
    path.write("//preview.png");
    path.write("//initial-output.png");
    EXPECT_EQ(path.vote(), chat_identity_of(first_));
  }
  EXPECT_EQ(path.vote(), NOT_STEERED);
}

TEST_F(ConfinementWriterRestoreTest, SaveAsKeepsTheNewVoteForTheSameSpelling)
{
  RenderPath path(0xffff0124);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    STRNCPY(G_MAIN->filepath, "/new-location/shot.blend");
    path.write("//artist.png");
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, AProjectVariableChangesTheContextOfABakeDirectory)
{
  ASSERT_TRUE(BKE_blender_project_init("Bake Project", "/bake-project"));
  owns_project_ = true;
  G_MAIN->is_part_of_project = true;
  BKE_blender_project_write_callback(G_MAIN, [](bke::BlenderProject *project) {
    bke::ProjectVariable *variable = project->new_variable("delivery_folder", bke::ProjectVariableType::STRING);
    variable->string_subtype_set(bke::ProjectVariableStringSubtype::FILEPATH);
  });
  const auto set_project_path = [&](const char *value) {
    BKE_blender_project_write_callback(G_MAIN, [&](bke::BlenderProject *project) {
      project->variables.first()->value_set(StringRefNull(value));
    });
  };
  set_project_path("//first");
  Object object{};
  STRNCPY(object.id.name, "OBBake Project");
  object.id.session_uid = 0xffff0125;
  NodesModifierData modifier{};
  modifier.modifier.type = eModifierType_Nodes;
  modifier.modifier.persistent_uid = 13;
  object.modifiers = {&modifier.modifier, &modifier.modifier};
  const PointerRNA ptr(&object.id, RNA_NodesModifier, &modifier);
  const Input input{InputKind::Location, &object.id, &modifier, Property::NodesModifier_bake_directory};
  /* The actual RNA property owns a heap string. Keep it alive while the getter reads. */
  char directory[] = "{delivery_folder}/sim";
  char preview[] = "//preview";
  modifier.bake_directory = directory;
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(ptr, "bake_directory", [&] { modifier.bake_directory = preview; });
    set_project_path("//second");
    store(ptr, "bake_directory", [&] { modifier.bake_directory = directory; });
  }
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, input, nullptr), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, ReplacedFileOutputItemWithTheSameIdentifierAndAddressKeepsItsVote)
{
  bNodeTree tree{};
  STRNCPY(tree.id.name, "NTFile Output");
  tree.id.session_uid = 0xffff0126;
  bNode node{};
  node.identifier = 6;
  node.type_legacy = CMP_NODE_OUTPUT_FILE;
  tree.nodes = {&node, &node};
  NodeCompositorFileOutput storage{};
  node.storage = &storage;
  char final_name[] = "Final";
  char preview[] = "Preview";
  NodeCompositorFileOutputItem item{};
  item.identifier = 2;
  item.name = final_name;
  storage.items = &item;
  storage.items_count = 1;
  const PointerRNA ptr(&tree.id, RNA_NodeCompositorFileOutputItem, &item);
  const Input input{InputKind::NamePart, &tree.id, &item, Property::NodeCompositorFileOutputItem_name};
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(ptr, "name", [&] { item.name = preview; });
    /* Model address reuse deterministically. Blender's allocator sends this notification before
     * freeing the item array. A new array may be allocated at exactly the same address. */
    mem_lifetime::invalidate(&item, sizeof(item));
    item = {};
    item.identifier = 2;
    item.name = preview;
    store(ptr, "name", [&] { item.name = final_name; });
  }
  EXPECT_EQ(BPY_angelo_guard_script_setter(&tree.id, input, nullptr), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, AJobThreadsStoreSurvivesTheCall)
{
  RenderPath path(0xffff0127);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//artist.png");
    std::thread job([&] {
      const RunChat thread_chat(first_);
      path.write("//artist.png");
    });
    job.join();
  }
  EXPECT_EQ(path.vote(), chat_identity_of(first_));
}

TEST_F(ConfinementWriterRestoreTest, AStoreWithoutAnEffectiveChatIsNeverRestored)
{
  RenderPath path(0xffff0128);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//artist.png");
    const RunChat unattributed(0);
    path.write("//artist.png");
  }
  EXPECT_EQ(path.vote(), 0);
}

TEST_F(ConfinementWriterRestoreTest, CallExitSettlesAPendingFinalStore)
{
  RenderPath path(0xffff0129);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    path.write("//preview.png");
    void *edit = script_property_edit_begin(path.ptr, "filepath", PropertyEditKind::StoreWithUpdate);
    ASSERT_NE(edit, nullptr);
    path.set("//artist.png");
    EXPECT_TRUE(script_property_edit_end(edit, path.ptr, true));
    EXPECT_EQ(path.vote(), 0);
  }
  EXPECT_EQ(path.vote(), NOT_STEERED);
}

TEST_F(ConfinementWriterRestoreTest, AChangedRejectionKeepsOnlyTheAffectedInstancesVote)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCStereo Render");
  scene.id.session_uid = 0xffff012a;
  SceneRenderView left{}, right{};
  STRNCPY(left.name, "Left");
  STRNCPY(right.name, "Right");
  STRNCPY(left.suffix, "_left");
  STRNCPY(right.suffix, "_right");
  left.next = &right;
  right.prev = &left;
  scene.r.views = {&left, &right};
  const PointerRNA left_ptr(&scene.id, RNA_SceneRenderView, &left);
  const PointerRNA right_ptr(&scene.id, RNA_SceneRenderView, &right);
  const RunChat chat(first_);
  {
    WriterRestoreScope scope(first_);
    store(left_ptr, "file_suffix", [&] { STRNCPY(left.suffix, "_left"); });
    store(right_ptr, "file_suffix", [&] { STRNCPY(right.suffix, "_preview"); });
    void *edit = script_property_edit_begin(right_ptr, "file_suffix", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    STRNCPY(right.suffix, "_right");
    script_property_edit_end(edit, right_ptr, false);
  }
  const Input left_input{InputKind::NamePart, &scene.id, &left, Property::SceneRenderView_file_suffix};
  const Input right_input{InputKind::NamePart, &scene.id, &right, Property::SceneRenderView_file_suffix};
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, left_input, nullptr), NOT_STEERED);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, right_input, nullptr), 0);
}

}  // namespace
}  // namespace blender::angelo_guard::tests
