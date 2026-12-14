/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <cstdio>
#include <initializer_list>
#include <iterator>
#include <string>

#ifndef _WIN32
#  include <unistd.h>
#endif

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_function_ref.hh"
#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_tempfile.hh"

#include "BKE_angelo_writer_inputs.hh"
#include "BKE_global.hh"
#include "BKE_image_format.hh"
#include "BKE_main.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_path_templates.hh"

#include "DNA_ID.h"
#include "DNA_dynamicpaint_types.h"
#include "DNA_fluid_types.h"
#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "SEQ_sequencer.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"

#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard::tests {

using namespace angelo_writers;

static const std::string chat_a = "d09d5898-4d41-46b0-b0d7-134ad4a65866";
static const std::string chat_b = "90566b08-76b5-494a-a166-2830cc388080";
static const char refusal_message[] = "The writer refused the path";
static Folders *test_folders;

static const Gate test_gate = {
    [] { return 0; },
    [] { return false; },
    [](const Input &input, FunctionRef<const void *()> original_data) {
      return BPY_angelo_guard_script_setter(static_cast<const ID *>(input.owner), input, original_data);
    },
    [](const char *path, const Input &, const int steering, bool, const DerivedPath *, bool) {
      return steering == NOT_STEERED ||
                     test_folders->steered(path, chat_for_steered_write(steering, run_chat())) == Refusal::None ?
                 PathAccess::Allowed : PathAccess::Refused;
    },
    refusal_message,
    nullptr,
    nullptr,
};

class ConfinementWritersTest : public testing::Test {
 protected:
  Folders folders_;
  std::string root_, a_, b_;
  const Gate *previous_ = nullptr;

  /* Whether this suite started RNA, so it frees what it made (blender_test fails on leaked memory). */
  static inline bool owns_rna_ = false;
  static inline Main *previous_main_ = nullptr;

  static void SetUpTestSuite()
  {
    previous_main_ = G_MAIN;
    G_MAIN = BKE_main_new();
    if (RNA_struct_find("ID") == nullptr) {
      RNA_init();
      owns_rna_ = true;
    }
  }

  static void TearDownTestSuite()
  {
    if (owns_rna_) {
      RNA_exit();
      owns_rna_ = false;
    }
    BKE_main_free(G_MAIN);
    G_MAIN = previous_main_;
  }

  static void record(ID &owner, void *data, StructRNA *type, const char *property)
  {
    const PointerRNA ptr(&owner, type, data);
    void *edit = script_property_edit_begin(ptr, property, PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    script_property_edit_end(edit, ptr, true);
  }

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = base + "angelo-confine-writers-" + unique_test_name();
    const std::string chats = root_ + "/workspaces";
    a_ = chats + "/" + chat_a;
    b_ = chats + "/" + chat_b;
    BLI_dir_create_recursive(a_.c_str());
    BLI_dir_create_recursive(b_.c_str());
    folders_.private_roots.add(root_);
    folders_.chat_parents.add(chats);
    test_folders = &folders_;
    previous_ = gate_get();
    gate_set(&test_gate);
  }

  void TearDown() override
  {
    gate_set(previous_);
    test_folders = nullptr;
    BLI_delete(root_.c_str(), true, true);
  }
};

TEST_F(ConfinementWritersTest, LastSetterSupersedesMaker)
{
  Image image{};
  image.id.session_uid = 0xffff0001;
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(image.id.session_uid, nullptr);
    STRNCPY(image.filepath, "//chat-a.png");
    record(image.id, &image, RNA_Image, "filepath");
  }
  Image unset_image{};
  unset_image.id.session_uid = 0xffff0002;
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(unset_image.id.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  /* Assigning a different value gives B its own vote. The registry tests cover votes for a shared value. */
  STRNCPY(image.filepath, "//chat-b.png");
  record(image.id, &image, RNA_Image, "filepath_raw");
  const Input overridden[] = {{InputKind::Location, &image.id, &image, Property::Image_filepath}};
  const Input unset[] = {{InputKind::Location, &unset_image.id, &unset_image, Property::Image_filepath}};
  const std::string target = b_ + "/image.png";
  EXPECT_EQ(refusal_for(target.c_str(), overridden), nullptr);
  EXPECT_STREQ(refusal_for(target.c_str(), unset), refusal_message);
}

TEST_F(ConfinementWritersTest, AnotherChatsRenderFormatDoesNotSteerThePath)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCScene");
  scene.id.session_uid = 0xffff0003;
  {
    const RunChat run(chat_handle(chat_a));
    record(scene.id, &scene.r.im_format, RNA_ImageFormatSettings, "file_format");
  }
  const RunChat writing(chat_handle(chat_b));
  const std::string target = b_ + "/frame.png";
  const Input inputs[] = {{InputKind::Location, &scene.id, &scene.r, Property::RenderSettings_filepath},
                          {InputKind::Refinement, &scene.id, &scene.r.im_format, Property::ImageFormatSettings_file_format}};
  /* A format alone still requires a judgement and supplies no chat authority. */
  EXPECT_STREQ(refusal_for(target.c_str(), inputs), refusal_message);
  record(scene.id, &scene.r, RNA_RenderSettings, "filepath");
  EXPECT_EQ(refusal_for(target.c_str(), inputs), nullptr);
  EXPECT_STREQ(refusal_for((a_ + "/frame.png").c_str(), inputs), refusal_message);
}

TEST_F(ConfinementWritersTest, AnotherChatsDataCanBeWrittenAfterChoosingTheTag)
{
  Object object{};
  STRNCPY(object.id.name, "OBObject");
  object.id.session_uid = 0xffff0006;
  NodesModifierData modifier{};
  modifier.modifier.type = eModifierType_Nodes;
  modifier.modifier.persistent_uid = 7;
  NodesModifierBake bake{};
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(object.id.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  const Input inputs[] = {{InputKind::Location, &object.id, &modifier, Property::NodesModifier_bake_directory},
                          {InputKind::Refinement, &object.id, &modifier, Property::NodesModifier_bake_target},
                          {InputKind::Refinement, &object.id, &bake, Property::NodesModifierBake_use_custom_path}};
  const std::string target = b_ + "/bake";
  EXPECT_STREQ(refusal_folder(target.c_str(), inputs), refusal_message);
  record(object.id, &modifier, RNA_NodesModifier, "bake_directory");
  EXPECT_EQ(refusal_folder(target.c_str(), inputs), nullptr);
}

TEST_F(ConfinementWritersTest, SiblingBakeDirectoriesHaveSeparateProvenance)
{
  Object object{};
  STRNCPY(object.id.name, "OBObject");
  object.id.session_uid = 0xffff0007;
  NodesModifierBake bakes[2]{};
  bakes[0].id = 31;
  bakes[1].id = 52;
  NodesModifierData modifier{};
  modifier.modifier.type = eModifierType_Nodes;
  modifier.modifier.persistent_uid = 7;
  modifier.bakes = bakes;
  modifier.bakes_num = 2;
  object.modifiers = {&modifier.modifier, &modifier.modifier};
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(object.id.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  record(object.id, &bakes[1], RNA_NodesModifierBake, "directory");
  const Input first_bake[] = {{InputKind::Location, &object.id, &bakes[0], Property::NodesModifierBake_directory}};
  const Input second_bake[] = {{InputKind::Location, &object.id, &bakes[1], Property::NodesModifierBake_directory}};
  const std::string target = b_ + "/bakes";
  EXPECT_STREQ(refusal_folder(target.c_str(), first_bake), refusal_message);
  EXPECT_EQ(refusal_folder(target.c_str(), second_bake), nullptr);
  {
    const RunChat run(chat_handle(chat_a));
    record(object.id, &bakes[0], RNA_NodesModifierBake, "directory");
  }
  EXPECT_EQ(refusal_folder(target.c_str(), second_bake), nullptr);
}

TEST_F(ConfinementWritersTest, BakeDirectorySurvivesArrayReplacementAndStaysWithItsModifier)
{
  Object object{};
  STRNCPY(object.id.name, "OBSimulation");
  object.id.session_uid = 0xffff0010;
  NodesModifierBake old_bake{}, relocated{}, sibling{};
  old_bake.id = relocated.id = sibling.id = 52;
  NodesModifierData modifier{}, other{};
  modifier.modifier.type = other.modifier.type = eModifierType_Nodes;
  modifier.modifier.persistent_uid = 7;
  other.modifier.persistent_uid = 18;
  modifier.modifier.next = &other.modifier;
  other.modifier.prev = &modifier.modifier;
  modifier.bakes = &old_bake;
  other.bakes = &sibling;
  modifier.bakes_num = other.bakes_num = 1;
  object.modifiers = {&modifier.modifier, &other.modifier};

  const RunChat writing(chat_handle(chat_b));
  record(object.id, modifier.bakes, RNA_NodesModifierBake, "directory");
  modifier.bakes = &relocated;
  const Input moved[] = {{InputKind::Location, &object.id, &relocated, Property::NodesModifierBake_directory}};
  const Input separate[] = {{InputKind::Location, &object.id, &sibling, Property::NodesModifierBake_directory}};
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, moved[0], nullptr), chat_identity_of(run_chat()));
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, separate[0], nullptr), NOT_STEERED);
}

TEST_F(ConfinementWritersTest, FileOutputNameStillSteersItsFile)
{
  bNodeTree tree{};
  STRNCPY(tree.id.name, "NTCompositor");
  tree.id.session_uid = 0xffff0008;
  bNode node{};
  node.type_legacy = CMP_NODE_OUTPUT_FILE;
  node.identifier = 85;
  NodeCompositorFileOutput storage{};
  NodeCompositorFileOutputItem items[2]{}, moved[2]{};
  char former[] = "Former Pass", replacement[] = "New Pass";
  items[0].name = moved[0].name = former;
  items[0].identifier = moved[0].identifier = 4;
  items[1].identifier = moved[1].identifier = 8;
  storage.items = items;
  storage.items_count = 2;
  node.storage = &storage;
  tree.nodes = {&node, &node};
  {
    const RunChat run(chat_handle(chat_a));
    record(tree.id, &items[0], RNA_NodeCompositorFileOutputItem, "name");
  }
  const RunChat writing(chat_handle(chat_b));
  record(tree.id, &node, RNA_CompositorNodeOutputFile, "directory");
  bNode relocated = node;
  tree.nodes = {&relocated, &relocated};
  storage.items = moved;
  const Input directory{InputKind::Location, &tree.id, &relocated, Property::CompositorNodeOutputFile_directory};
  const Input mixed[] = {directory, {InputKind::NamePart, &tree.id, &moved[0], Property::NodeCompositorFileOutputItem_name}};
  const Input separate[] = {directory, {InputKind::NamePart, &tree.id, &moved[1], Property::NodeCompositorFileOutputItem_name}};
  EXPECT_STREQ(refusal_for((b_ + "/mixed.png").c_str(), mixed), refusal_message);
  EXPECT_EQ(refusal_for((b_ + "/separate.png").c_str(), separate), nullptr);
  moved[0].name = replacement;
  EXPECT_EQ(refusal_for((b_ + "/replacement.png").c_str(), mixed), nullptr);
}

TEST_F(ConfinementWritersTest, FileOutputJudgesTheJoinedName)
{
  Scene scene{};
  bNodeTree tree{};
  STRNCPY(tree.id.name, "NTJoined Output");
  tree.id.session_uid = 0xffff0015;
  bNode node{};
  STRNCPY(node.name, "Shot");
  node.type_legacy = CMP_NODE_OUTPUT_FILE;
  node.identifier = 63;
  NodeCompositorFileOutput storage{};
  NodeCompositorFileOutputItem item{};
  storage.items = &item;
  storage.items_count = 1;
  storage.format.imtype = R_IMF_IMTYPE_PNG;
  item.identifier = 2;
  node.storage = &storage;
  tree.nodes = {&node, &node};
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(tree.id.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  const PointerRNA ptr(&tree.id, RNA_CompositorNodeOutputFile, &node);
  void *edit = script_property_edit_begin(ptr, "directory", PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  STRNCPY(storage.directory, (b_ + "/passes").c_str());
  script_property_edit_end(edit, ptr, true);

  const auto check_name = [&](char *prefix, char *name, const bool expected_escape) {
    storage.file_name = prefix;
    item.name = name;
    bke::path_templates::VariableMap variables;
    BKE_add_template_variables_general(variables, &tree.id, nullptr);
    BKE_add_template_variables_for_node(variables, node);

    char base_path[FILE_MAX], image_path[FILE_MAX];
    STRNCPY(base_path, storage.directory);
    BLI_path_append(base_path, sizeof(base_path), (std::string(prefix) + name).c_str());
    const char *blendfile_path = BKE_main_blendfile_path_from_global();
    ASSERT_TRUE(BKE_image_path_from_imformat(
        image_path, base_path, blendfile_path, &variables, 1, &storage.format, true, false, "").is_empty());
    const bool escapes = BKE_angelo_file_output_directory_prefix(
                             storage.directory, blendfile_path, variables, image_path) < 0;
    EXPECT_EQ(escapes, expected_escape) << image_path;
    const auto inputs = BKE_angelo_file_output_inputs(scene, tree, node, 0, item.identifier, "", escapes);
    EXPECT_STREQ(refusal_for(image_path, inputs), expected_escape ? refusal_message : nullptr);
  };

  char dot[] = ".", slash_dot[] = "./joined", empty[] = "", safe[] = "sub/../local";
  char node_template[] = "{node_name}.png", expanded_parent[] = ".{blend_dir}", beauty[] = "Beauty";
  check_name(dot, slash_dot, true);
  check_name(empty, safe, false);
  check_name(empty, node_template, false);
  /* Unsaved {blend_dir} is "./", so only substitution forms the parent component. */
  check_name(expanded_parent, beauty, true);
#ifndef _WIN32
  STRNCPY(G_MAIN->filepath, (root_ + "/fixture.blend").c_str());
  char saved_prefix[] = "{blend_dir}/";
  check_name(saved_prefix, beauty, false);
  G_MAIN->filepath[0] = '\0';
#endif
}

TEST_F(ConfinementWritersTest, EvaluatedDataUsesTheOriginalInstanceOnlyWhenNeeded)
{
  Object owner{};
  STRNCPY(owner.id.name, "OBFluid");
  owner.id.session_uid = 0xffff0009;
  FluidDomainSettings before_undo{}, original{}, evaluated{};
  FluidModifierData before{}, after{};
  before.modifier.persistent_uid = after.modifier.persistent_uid = 14;
  before_undo.fmd = &before;
  STRNCPY(before_undo.cache_directory, "//relative-fluid");
  STRNCPY(original.cache_directory, "//relative-fluid");
  STRNCPY(evaluated.cache_directory, "/expanded/relative-fluid");
  original.fmd = evaluated.fmd = &after;
  int resolutions = 0;
  auto original_data = [&]() -> const void * {
    resolutions++;
    return &original;
  };
  const Input inputs[] = {{InputKind::Location, &owner.id, &evaluated, Property::FluidDomainSettings_cache_directory},
                          {InputKind::Refinement, &owner.id, &evaluated, Property::FluidDomainSettings_cache_data_format}};
  const Span<Input> declarations(inputs, std::size(inputs));
  const std::string target = b_ + "/fluid";
  EXPECT_EQ(refusal_folder(target.c_str(), declarations, original_data), nullptr);
  EXPECT_EQ(resolutions, 0);
  const RunChat writing(chat_handle(chat_b));
  record(owner.id, &before_undo, RNA_FluidDomainSettings, "cache_directory");
  record(owner.id, &before_undo, RNA_FluidDomainSettings, "cache_data_format");
  EXPECT_EQ(refusal_folder(target.c_str(), declarations, original_data), nullptr);
  EXPECT_EQ(resolutions, 1);
  EXPECT_STREQ(refusal_folder((a_ + "/fluid").c_str(), declarations, original_data), refusal_message);
}

TEST_F(ConfinementWritersTest, OnlyEscapingNamePartsInheritTheirMaker)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCShared Scene");
  scene.id.session_uid = 0xffff0011;
  ID named{};
  STRNCPY(named.name, "OBLocal Name");
  named.session_uid = 0xffff0012;
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(named.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  record(scene.id, &scene.r, RNA_RenderSettings, "filepath");
  const Input inputs[] = {{InputKind::Location, &scene.id, &scene.r, Property::RenderSettings_filepath},
                          {InputKind::NamePart, &named, &named, Property::ID_name}};
  const std::string target = b_ + "/frame.png";
  EXPECT_EQ(refusal_for(target.c_str(), inputs), nullptr);
  STRNCPY(named.name, "OBsubfolder/Local Name");
  EXPECT_EQ(refusal_for(target.c_str(), inputs), nullptr);
  for (const char *name : {"OB../escape", "OBnested/../peer", "OBC:drive", "OB\\\\share\\file"}) {
    STRNCPY(named.name, name);
    EXPECT_STREQ(refusal_for(target.c_str(), inputs), refusal_message) << name;
  }
}

TEST_F(ConfinementWritersTest, CameraSuffixAliasSteersTheSameViewAfterReplacement)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCViews");
  scene.id.session_uid = 0xffff0013;
  SceneRenderView original{}, moved{}, sibling{};
  STRNCPY(original.name, "left");
  STRNCPY(moved.name, "left");
  STRNCPY(sibling.name, "right");
  {
    const RunChat run(chat_handle(chat_a));
    record(scene.id, &original, RNA_SceneRenderView, "camera_suffix");
  }
  const RunChat writing(chat_handle(chat_b));
  record(scene.id, &scene.r, RNA_RenderSettings, "filepath");
  const Input filepath{InputKind::Location, &scene.id, &scene.r, Property::RenderSettings_filepath};
  const Input left[] = {filepath, {InputKind::NamePart, &scene.id, &moved, Property::SceneRenderView_file_suffix}};
  const Input right[] = {filepath, {InputKind::NamePart, &scene.id, &sibling, Property::SceneRenderView_file_suffix}};
  EXPECT_STREQ(refusal_for((b_ + "/left.png").c_str(), left), refusal_message);
  EXPECT_EQ(refusal_for((b_ + "/right.png").c_str(), right), nullptr);
}

TEST_F(ConfinementWritersTest, ArgumentPathHasNoDataProvenance)
{
  Image image{};
  image.id.session_uid = 0xffff0004;
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(image.id.session_uid, nullptr);
  }
  const RunChat writing(chat_handle(chat_b));
  const int options = 0, other_options = 0;
  const std::string target = b_ + "/copy.png";
  const Input inputs[] = {{InputKind::Location, &image.id, &image, Property::Image_filepath}};
  const InputScope data(inputs);
  EXPECT_STREQ(refusal(target.c_str()), refusal_message);
  {
    const ArgumentPath argument(&options);
    ASSERT_TRUE(ArgumentPath::is_for(&options));
    EXPECT_FALSE(ArgumentPath::is_for(&other_options));
    const Input refinements[] = {{InputKind::Refinement, &image.id, &image, Property::Image_source}};
    {
      const RunChat run(chat_handle(chat_a));
      record(image.id, &image, RNA_Image, "source");
    }
    const InputScope explicit_path(refinements, true);
    EXPECT_EQ(refusal(target.c_str()), nullptr);
  }
  EXPECT_FALSE(ArgumentPath::is_for(&options));
  EXPECT_STREQ(refusal(target.c_str()), refusal_message);
}

TEST_F(ConfinementWritersTest, RestoreKeepsDataProvenanceAndRetiresTheOldWriter)
{
  Image image{};
  image.id.session_uid = 0xffff0005;
  const int old = chat_handle(chat_a);
  const RunChat writing(old);
  script_id_made(image.id.session_uid, nullptr);
  record(image.id, &image, RNA_Image, "filepath_raw");
  const Input inputs[] = {{InputKind::Location, &image.id, &image, Property::Image_filepath}};
  const Input inherited[] = {{InputKind::Location, &image.id, &image, Property::ID_name}};
  const std::string target = a_ + "/image.png";
  ASSERT_EQ(refusal_for(target.c_str(), inputs), nullptr);
  chat_retire(chat_a);
  EXPECT_STREQ(refusal_for(target.c_str(), inputs), refusal_message);
  EXPECT_EQ(chat_for_steered_write(BPY_angelo_guard_script_setter(&image.id, inputs[0], nullptr), old), 0);
  {
    const int restored = chat_handle(chat_a);
    ASSERT_NE(restored, old);
    const RunChat restored_writer(restored);
    EXPECT_EQ(refusal_for(target.c_str(), inputs), nullptr);
    EXPECT_EQ(refusal_for(target.c_str(), inherited), nullptr);
  }
  EXPECT_STREQ(refusal_for(target.c_str(), inputs), refusal_message);
}

TEST_F(ConfinementWritersTest, RealClassifierWithholdsReselectWhenRetryCannotAuthorize)
{
  const std::string state = root_ + "/real-state";
  const std::string chats = state + "/chats";
  const std::string chat_dir = chats + "/" + chat_a;
  const std::string artist_dir = root_ + "/artist-passes";
  const std::string real_sub = artist_dir + "/real";
  const std::string outside_dir = root_ + "/elsewhere";
  BLI_dir_create_recursive(chat_dir.c_str());
  BLI_dir_create_recursive(real_sub.c_str());
  BLI_dir_create_recursive(outside_dir.c_str());

  const auto touch = [](const std::string &path) {
    FILE *file = std::fopen(path.c_str(), "wb");
    ASSERT_NE(file, nullptr) << path;
    std::fputs("artist", file);
    std::fclose(file);
  };
  const std::string real_target = real_sub + "/pass0001.png";
  const std::string outside_target = outside_dir + "/pass0001.png";
  const std::string chat_target = chat_dir + "/pass0001.png";
  touch(real_target);
  touch(outside_target);
  touch(chat_target);

  const bool prev_any_region = writable::any_region.load(std::memory_order_relaxed);
  folders().private_roots.add(state, true);
  folders().chat_parents.add(chats);
  writable::any_region.store(true, std::memory_order_relaxed);
  writers_install();
  struct RestoreGuard {
    const Gate *gate;
    bool any_region;
    ~RestoreGuard()
    {
      publish_write_roots("", {});
      vouches::forget_scope(vouches::Scope::Session);
      vouches::forget_scope(vouches::Scope::Typed);
      writable::any_region.store(any_region, std::memory_order_relaxed);
      gate_set(gate);
    }
  } restore{&test_gate, prev_any_region};

  bNodeTree tree{};
  STRNCPY(tree.id.name, "NTRealClassifier");
  tree.id.session_uid = 0xffff0019;
  bNode node{};
  node.type_legacy = CMP_NODE_OUTPUT_FILE;
  node.identifier = 91;
  NodeCompositorFileOutput storage{};
  STRNCPY(storage.directory, artist_dir.c_str());
  node.storage = &storage;
  tree.nodes = {&node, &node};
  {
    const RunChat run(chat_handle(chat_a));
    record(tree.id, &node, RNA_CompositorNodeOutputFile, "directory");
  }

  const Input input_list[] = {
      {InputKind::Location, &tree.id, &node, Property::CompositorNodeOutputFile_directory}};
  const Span<Input> inputs(input_list, std::size(input_list));
  const DerivedPath valid_derived{storage.directory, artist_dir, true};
  const OwnJob person_job;

  /* 1. An agent-chosen File Output Directory is never confirmed, so no reselect guidance: the person sets another. */
  EXPECT_STREQ(refusal_for(real_target.c_str(), inputs, nullptr, &valid_derived), WRITE);

  /* 2. Valid Directory + escaped relative path: reselecting CANNOT authorize, so withhold guidance. */
  EXPECT_STREQ(refusal_for(outside_target.c_str(), inputs, nullptr, &valid_derived), WRITE);

  /* 3. Closed chat workspace: ask for a destination outside chat workspaces. */
  const DerivedPath chat_derived{chat_dir.c_str(), chat_dir, true};
  const char *workspace_msg = refusal_for(chat_target.c_str(), inputs, nullptr, &chat_derived);
  ASSERT_NE(workspace_msg, nullptr);
  EXPECT_STRNE(workspace_msg, WRITE_STEERED);
  EXPECT_NE(std::string(workspace_msg).find("Choose a destination outside chat workspaces"),
            std::string::npos)
      << workspace_msg;

#ifndef _WIN32
  /* 4. Valid Directory + filename routed through a symlink subfolder: containment fails, so do NOT
   * tell the artist to choose the same Directory again, and confirm retrying still refuses. */
  const std::string linked_sub = artist_dir + "/linked";
  ASSERT_EQ(symlink(outside_dir.c_str(), linked_sub.c_str()), 0);
  const std::string linked_target = linked_sub + "/pass0001.png";
  EXPECT_STREQ(refusal_for(linked_target.c_str(), inputs, nullptr, &valid_derived), WRITE);

  /* Retyping the agent's Directory confirms neither the real subfolder nor the linked one. */
  BPY_angelo_guard_note_typed(artist_dir.c_str(), true, &tree.id, &node, "directory");
  EXPECT_STREQ(refusal_for(real_target.c_str(), inputs, nullptr, &valid_derived), WRITE);
  EXPECT_STREQ(refusal_for(linked_target.c_str(), inputs, nullptr, &valid_derived), WRITE);

  /* 5. A symlink Directory itself cannot be confirmed by reselecting it. */
  const std::string linked_dir = root_ + "/linked-root";
  ASSERT_EQ(symlink(outside_dir.c_str(), linked_dir.c_str()), 0);
  const std::string via_linked_dir = linked_dir + "/pass0001.png";
  const DerivedPath linked_root_derived{linked_dir.c_str(), linked_dir, true};
  EXPECT_STREQ(refusal_for(via_linked_dir.c_str(), inputs, nullptr, &linked_root_derived), WRITE);
#endif

  /* 6. Under S1 write-roots confinement, non-creating and writer folder checks both refuse a missing
   * folder outside published write roots (and a lone file vouch does not bypass write-roots), AND
   * permit a missing folder below an authorized write root while leaving it absent on disk until the
   * writer itself creates it. */
  const std::string non_existent_dir = outside_dir + "/should-not-exist";
  EXPECT_NE(refusal_folder_check(non_existent_dir.c_str(), inputs, nullptr, &valid_derived),
            nullptr);
  EXPECT_FALSE(BLI_exists(non_existent_dir.c_str()));

  ASSERT_TRUE(vouches::add(write_key(outside_target, false),
                           vouches::facts_of(outside_target),
                           false,
                           false,
                           vouches::Scope::Session,
                           ""));
  const std::string eligible_parent = outside_dir + "/eligible-missing";
  const std::string eligible_missing = eligible_parent + "/nested";
  EXPECT_NE(refusal_folder_check(eligible_missing.c_str(), inputs, nullptr, &valid_derived),
            nullptr);
  EXPECT_FALSE(BLI_exists(eligible_parent.c_str()));

  publish_write_roots(
      "", {{WriteRootKind::Grant, outside_dir, true, folder_identity(outside_dir)}});
  EXPECT_EQ(refusal_folder_check(eligible_missing.c_str(), inputs, nullptr, &valid_derived),
            nullptr);
  EXPECT_FALSE(BLI_exists(eligible_parent.c_str()));
  EXPECT_FALSE(BLI_exists(eligible_missing.c_str()));
  EXPECT_EQ(refusal_folder(eligible_missing.c_str(), inputs, nullptr, &valid_derived), nullptr);
  EXPECT_FALSE(BLI_exists(eligible_missing.c_str()));
}

TEST_F(ConfinementWritersTest, NewArtistPathConfirmedOverOriginOrRefinement)
{
  using namespace angelo_guard;
  using namespace angelo_writers;

  const std::string state = root_ + "/real-state";
  const std::string inherited_dir = root_ + "/inherited-frames";
  const std::string preview_dir = root_ + "/agent-preview";
  const std::string artist_dir = root_ + "/artist-new-frames";
  ASSERT_TRUE(BLI_dir_create_recursive(state.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(inherited_dir.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(preview_dir.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(artist_dir.c_str()));
  const std::string inherited_target = inherited_dir + "/frame_0001.png";
  const std::string preview_target = preview_dir + "/frame_0001.png";
  const std::string artist_target = artist_dir + "/frame_0001.png";
  const auto touch = [](const std::string &path) {
    FILE *file = std::fopen(path.c_str(), "wb");
    ASSERT_NE(file, nullptr) << path;
    std::fputs("existing", file);
    std::fclose(file);
  };
  touch(inherited_target);
  touch(preview_target);
  touch(artist_target);

  const bool prev_any_region = writable::any_region.exchange(true, std::memory_order_relaxed);
  folders().private_roots.add(state, true);
  writers_install();
  struct RestoreGuard {
    const Gate *gate;
    bool any_region;
    ~RestoreGuard()
    {
      publish_write_roots("", {});
      vouches::forget_scope(vouches::Scope::Session);
      vouches::forget_scope(vouches::Scope::Typed);
      writable::any_region.store(any_region, std::memory_order_relaxed);
      gate_set(gate);
    }
  } restore{&test_gate, prev_any_region};

  const OwnJob person_job;
  const std::string inherited_setting = inherited_dir + "/frame_";
  const std::string preview_setting = preview_dir + "/frame_";
  const std::string artist_setting = artist_dir + "/frame_";

  /* 1. Agent-copied scene with an inherited render path (maker vote, no setter vote): retyping the
   * unchanged inherited path stays refused with the plain message; changing to a genuinely new path
   * confirms and allows writing. */
  Scene copied_scene{};
  STRNCPY(copied_scene.id.name, "SCCopied");
  copied_scene.id.session_uid = 0xffff0020;
  STRNCPY(copied_scene.r.pic, inherited_setting.c_str());
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(copied_scene.id.session_uid, nullptr);
  }
  const Input copied_inputs[] = {
      {InputKind::Location, &copied_scene.id, &copied_scene.r, Property::RenderSettings_filepath}};
  const DerivedPath inherited_derived{copied_scene.r.pic, inherited_target, false};
  BPY_angelo_guard_note_typed(inherited_setting.c_str(),
                              false,
                              &copied_scene.id,
                              &copied_scene.r,
                              "filepath",
                              inherited_setting.c_str());
  EXPECT_STREQ(
      refusal_for(inherited_target.c_str(), Span<Input>(copied_inputs, 1), nullptr, &inherited_derived),
      WRITE);

  STRNCPY(copied_scene.r.pic, artist_setting.c_str());
  const DerivedPath copied_new_derived{copied_scene.r.pic, artist_target, false};
  BPY_angelo_guard_note_typed(artist_setting.c_str(),
                              false,
                              &copied_scene.id,
                              &copied_scene.r,
                              "filepath",
                              inherited_setting.c_str());
  EXPECT_EQ(
      refusal_for(artist_target.c_str(), Span<Input>(copied_inputs, 1), nullptr, &copied_new_derived),
      nullptr);

  /* 2. Agent-created scene with an agent-chosen preview path: retyping or switching back to that
   * preview path stays refused with the plain message, whereas changing to a genuinely new artist path
   * confirms and allows writing. */
  Scene agent_scene{};
  STRNCPY(agent_scene.id.name, "SCAgentMade");
  agent_scene.id.session_uid = 0xffff0021;
  STRNCPY(agent_scene.r.pic, preview_setting.c_str());
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(agent_scene.id.session_uid, nullptr);
    record(agent_scene.id, &agent_scene.r, RNA_RenderSettings, "filepath");
  }
  const Input agent_inputs[] = {
      {InputKind::Location, &agent_scene.id, &agent_scene.r, Property::RenderSettings_filepath}};
  const DerivedPath preview_derived{agent_scene.r.pic, preview_target, false};
  BPY_angelo_guard_note_typed(preview_setting.c_str(),
                              false,
                              &agent_scene.id,
                              &agent_scene.r,
                              "filepath",
                              preview_setting.c_str());
  EXPECT_STREQ(refusal_for(preview_target.c_str(), Span<Input>(agent_inputs, 1), nullptr, &preview_derived),
               WRITE);

  STRNCPY(agent_scene.r.pic, artist_setting.c_str());
  const DerivedPath artist_derived{agent_scene.r.pic, artist_target, false};
  EXPECT_STREQ(refusal_for(artist_target.c_str(), Span<Input>(agent_inputs, 1), nullptr, &artist_derived),
               WRITE);
  BPY_angelo_guard_note_typed(artist_setting.c_str(),
                              false,
                              &agent_scene.id,
                              &agent_scene.r,
                              "filepath",
                              preview_setting.c_str());
  EXPECT_EQ(refusal_for(artist_target.c_str(), Span<Input>(agent_inputs, 1), nullptr, &artist_derived),
            nullptr);

  /* Changing back to the agent-chosen preview path still stays refused with the plain message. */
  STRNCPY(agent_scene.r.pic, preview_setting.c_str());
  BPY_angelo_guard_note_typed(preview_setting.c_str(),
                              false,
                              &agent_scene.id,
                              &agent_scene.r,
                              "filepath",
                              artist_setting.c_str());
  EXPECT_STREQ(refusal_for(preview_target.c_str(), Span<Input>(agent_inputs, 1), nullptr, &preview_derived),
               WRITE);

  /* 3. Artist-created scene with a refinement-only agent edit (file_format): retyping the unchanged
   * initial path stays refused, whereas changing to a genuinely new path confirms and allows writing. */
  Scene artist_scene{};
  STRNCPY(artist_scene.id.name, "SCArtistMade");
  artist_scene.id.session_uid = 0xffff0022;
  STRNCPY(artist_scene.r.pic, inherited_setting.c_str());
  artist_scene.r.im_format.imtype = R_IMF_IMTYPE_PNG;
  {
    const RunChat run(chat_handle(chat_a));
    record(artist_scene.id, &artist_scene.r.im_format, RNA_ImageFormatSettings, "file_format");
  }
  const Input refinement_inputs[] = {
      {InputKind::Location, &artist_scene.id, &artist_scene.r, Property::RenderSettings_filepath},
      {InputKind::Refinement,
       &artist_scene.id,
       &artist_scene.r.im_format,
       Property::ImageFormatSettings_file_format}};
  const DerivedPath initial_refinement_derived{artist_scene.r.pic, inherited_target, false};
  BPY_angelo_guard_note_typed(inherited_setting.c_str(),
                              false,
                              &artist_scene.id,
                              &artist_scene.r,
                              "filepath",
                              inherited_setting.c_str());
  EXPECT_STREQ(refusal_for(inherited_target.c_str(),
                           Span<Input>(refinement_inputs, 2),
                           nullptr,
                           &initial_refinement_derived),
               WRITE);

  STRNCPY(artist_scene.r.pic, artist_setting.c_str());
  const DerivedPath artist_scene_derived{artist_scene.r.pic, artist_target, false};
  BPY_angelo_guard_note_typed(artist_setting.c_str(),
                              false,
                              &artist_scene.id,
                              &artist_scene.r,
                              "filepath",
                              inherited_setting.c_str());
  EXPECT_EQ(
      refusal_for(artist_target.c_str(), Span<Input>(refinement_inputs, 2), nullptr, &artist_scene_derived),
      nullptr);

  /* 4. Agent-copied compositor group with a templated File Output directory (`{scene_name}`):
   * accepting the expanded literal folder from the picker stays refused (same destination in the
   * writer's template context), whereas changing to a different directory confirms and allows writing. */
  const std::string comp_base = root_ + "/comp-passes";
  const std::string comp_scene_dir = comp_base + "/MainScene";
  const std::string comp_other_dir = comp_base + "/OtherScene";
  BLI_dir_create_recursive(comp_scene_dir.c_str());
  BLI_dir_create_recursive(comp_other_dir.c_str());
  const std::string comp_scene_file = comp_scene_dir + "/pass0001.png";
  const std::string comp_other_file = comp_other_dir + "/pass0001.png";
  touch(comp_scene_file);
  touch(comp_other_file);

  Scene template_scene{};
  STRNCPY(template_scene.id.name, "SCMainScene");
  template_scene.id.session_uid = 0xffff0023;
  template_scene.r.xsch = 16;
  template_scene.r.ysch = 16;
  template_scene.r.size = 100;
  template_scene.r.frs_sec = 24;
  template_scene.r.frs_sec_base = 1.0f;

  bNodeTree comp_tree{};
  STRNCPY(comp_tree.id.name, "NTCopiedComp");
  comp_tree.id.session_uid = 0xffff0024;
  bNode comp_node{};
  STRNCPY(comp_node.name, "File Output");
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(comp_tree.id.session_uid, nullptr);
  }
  const std::string comp_template = comp_base + "/{scene_name}/";
  const std::string comp_literal = comp_scene_dir + "/";
  const std::string comp_new_dir = comp_other_dir + "/";
  const Input comp_inputs[] = {
      {InputKind::Location, &comp_tree.id, &comp_node, Property::CompositorNodeOutputFile_directory}};
  const DerivedPath comp_literal_derived{comp_literal.c_str(), comp_scene_dir, true};
  BPY_angelo_guard_note_typed(comp_literal.c_str(),
                              true,
                              &comp_tree.id,
                              &comp_node,
                              "directory",
                              comp_template.c_str(),
                              &template_scene,
                              &comp_node,
                              true);
  EXPECT_STREQ(refusal_for(comp_scene_file.c_str(), Span<Input>(comp_inputs, 1), nullptr, &comp_literal_derived),
               WRITE);

  const DerivedPath comp_other_derived{comp_new_dir.c_str(), comp_other_dir, true};
  BPY_angelo_guard_note_typed(comp_new_dir.c_str(),
                              true,
                              &comp_tree.id,
                              &comp_node,
                              "directory",
                              comp_literal.c_str(),
                              &template_scene,
                              &comp_node,
                              true);
  EXPECT_EQ(refusal_for(comp_other_file.c_str(), Span<Input>(comp_inputs, 1), nullptr, &comp_other_derived),
            nullptr);

  /* 5. Agent-copied scene moving animation output from filename prefix (`shots/take`) into folder
   * (`shots/take/`): trailing separator changes output semantics (`take0001.png` vs `take/0001.png`),
   * so moving into the folder confirms overwriting an existing frame there, while equivalent spellings
   * of the same folder (`shots/take/` vs `shots/take//`) stay refused. */
  const std::string shots_dir = root_ + "/shots";
  const std::string take_dir = shots_dir + "/take";
  BLI_dir_create_recursive(take_dir.c_str());
  const std::string take_prefix_frame = shots_dir + "/take0001.png";
  const std::string take_folder_frame = take_dir + "/0001.png";
  touch(take_prefix_frame);
  touch(take_folder_frame);

  Scene prefix_scene{};
  STRNCPY(prefix_scene.id.name, "SCPrefixCopy");
  prefix_scene.id.session_uid = 0xffff0025;
  const std::string take_prefix = shots_dir + "/take";
  const std::string take_folder = shots_dir + "/take/";
  STRNCPY(prefix_scene.r.pic, take_prefix.c_str());
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(prefix_scene.id.session_uid, nullptr);
  }
  const Input prefix_inputs[] = {
      {InputKind::Location, &prefix_scene.id, &prefix_scene.r, Property::RenderSettings_filepath}};
  const DerivedPath prefix_derived{prefix_scene.r.pic, take_prefix_frame, false};
  BPY_angelo_guard_note_typed(take_prefix.c_str(),
                              false,
                              &prefix_scene.id,
                              &prefix_scene.r,
                              "filepath",
                              take_prefix.c_str());
  EXPECT_STREQ(refusal_for(take_prefix_frame.c_str(), Span<Input>(prefix_inputs, 1), nullptr, &prefix_derived),
               WRITE);

  STRNCPY(prefix_scene.r.pic, take_folder.c_str());
  const DerivedPath folder_derived{prefix_scene.r.pic, take_folder_frame, false};
  BPY_angelo_guard_note_typed(take_folder.c_str(),
                              false,
                              &prefix_scene.id,
                              &prefix_scene.r,
                              "filepath",
                              take_prefix.c_str());
  EXPECT_EQ(refusal_for(take_folder_frame.c_str(), Span<Input>(prefix_inputs, 1), nullptr, &folder_derived),
            nullptr);

  /* Equivalent directory spelling on an unconfirmed copied scene (`shots/take/` -> `shots/take//`)
   * keeps the same output semantics and stays refused. */
  Scene folder_scene{};
  STRNCPY(folder_scene.id.name, "SCFolderCopy");
  folder_scene.id.session_uid = 0xffff0026;
  const std::string take_folder_dup = shots_dir + "/take//";
  STRNCPY(folder_scene.r.pic, take_folder_dup.c_str());
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(folder_scene.id.session_uid, nullptr);
  }
  const Input folder_inputs[] = {
      {InputKind::Location, &folder_scene.id, &folder_scene.r, Property::RenderSettings_filepath}};
  const DerivedPath folder_dup_derived{folder_scene.r.pic, take_folder_frame, false};
  BPY_angelo_guard_note_typed(take_folder_dup.c_str(),
                              false,
                              &folder_scene.id,
                              &folder_scene.r,
                              "filepath",
                              take_folder.c_str());
  EXPECT_STREQ(refusal_for(take_folder_frame.c_str(), Span<Input>(folder_inputs, 1), nullptr, &folder_dup_derived),
               WRITE);

  /* 6. Save As with `{blend_name}`: a confirmation recorded for `Shot-v1.blend` must NOT be carried
   * across Save As to `Shot-v2.blend` by an equivalent text edit (`//renders/{blend_name}//`). */
  const std::string save_as_dir = root_ + "/save-as-project";
  const std::string v1_dir = save_as_dir + "/renders/Shot-v1";
  const std::string v2_dir = save_as_dir + "/renders/Shot-v2";
  ASSERT_TRUE(BLI_dir_create_recursive(v1_dir.c_str()));
  ASSERT_TRUE(BLI_dir_create_recursive(v2_dir.c_str()));
  const std::string v1_frame = v1_dir + "/0001.png";
  const std::string v2_frame = v2_dir + "/0001.png";
  touch(v1_frame);
  touch(v2_frame);

  STRNCPY(G_MAIN->filepath, (save_as_dir + "/Shot-v1.blend").c_str());
  Scene save_as_scene{};
  STRNCPY(save_as_scene.id.name, "SCSaveAs");
  save_as_scene.id.session_uid = 0xffff0027;
  save_as_scene.r.xsch = 16;
  save_as_scene.r.ysch = 16;
  save_as_scene.r.size = 100;
  save_as_scene.r.frs_sec = 24;
  save_as_scene.r.frs_sec_base = 1.0f;
  STRNCPY(save_as_scene.r.pic, "//renders/{blend_name}/");
  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(save_as_scene.id.session_uid, nullptr);
  }
  const Input save_as_inputs[] = {
      {InputKind::Location, &save_as_scene.id, &save_as_scene.r, Property::RenderSettings_filepath}};
  BPY_angelo_guard_note_typed("//renders/{blend_name}/",
                              false,
                              &save_as_scene.id,
                              &save_as_scene.r,
                              "filepath",
                              "//initial/",
                              &save_as_scene,
                              nullptr,
                              true);
  const DerivedPath v1_derived{save_as_scene.r.pic, v1_frame, false};
  EXPECT_EQ(refusal_for(v1_frame.c_str(), Span<Input>(save_as_inputs, 1), nullptr, &v1_derived),
            nullptr);

  /* Control before Save As: equivalent edit in the same document keeps confirmation. */
  STRNCPY(save_as_scene.r.pic, "//renders/{blend_name}//");
  const DerivedPath v1_dup_derived{save_as_scene.r.pic, v1_frame, false};
  BPY_angelo_guard_note_typed("//renders/{blend_name}//",
                              false,
                              &save_as_scene.id,
                              &save_as_scene.r,
                              "filepath",
                              "//renders/{blend_name}/",
                              &save_as_scene,
                              nullptr,
                              true);
  EXPECT_EQ(refusal_for(v1_frame.c_str(), Span<Input>(save_as_inputs, 1), nullptr, &v1_dup_derived),
            nullptr);

  /* Reset to single slash, Save As `Shot-v2.blend`, then add second slash: must stay refused. */
  STRNCPY(save_as_scene.r.pic, "//renders/{blend_name}/");
  BPY_angelo_guard_note_typed("//renders/{blend_name}/",
                              false,
                              &save_as_scene.id,
                              &save_as_scene.r,
                              "filepath",
                              "//renders/{blend_name}//",
                              &save_as_scene,
                              nullptr,
                              true);
  STRNCPY(G_MAIN->filepath, (save_as_dir + "/Shot-v2.blend").c_str());
  STRNCPY(save_as_scene.r.pic, "//renders/{blend_name}//");
  const DerivedPath v2_derived{save_as_scene.r.pic, v2_frame, false};
  BPY_angelo_guard_note_typed("//renders/{blend_name}//",
                              false,
                              &save_as_scene.id,
                              &save_as_scene.r,
                              "filepath",
                              "//renders/{blend_name}/",
                              &save_as_scene,
                              nullptr,
                              true);
  EXPECT_STREQ(refusal_for(v2_frame.c_str(), Span<Input>(save_as_inputs, 1), nullptr, &v2_derived),
               WRITE);
  G_MAIN->filepath[0] = '\0';

  /* 7. Compositor group scene scope: an unrelated scene (`Delivery` with its own compositor) must
   * not block moving `Shot`'s group from `{scene_name}` to `Delivery`, whereas a scene that shares
   * the group (including via a nested group node) must keep `Delivery`'s inherited folder refused. */
  const std::string delivery_dir = comp_base + "/Delivery";
  ASSERT_TRUE(BLI_dir_create_recursive(delivery_dir.c_str()));
  const std::string delivery_file = delivery_dir + "/pass0001.png";
  touch(delivery_file);

  Scene shot_scene{};
  STRNCPY(shot_scene.id.name, "SCShot");
  shot_scene.id.session_uid = 0xffff0028;
  shot_scene.r.xsch = 16;
  shot_scene.r.ysch = 16;
  shot_scene.r.size = 100;
  shot_scene.r.frs_sec = 24;
  shot_scene.r.frs_sec_base = 1.0f;

  Scene delivery_scene{};
  STRNCPY(delivery_scene.id.name, "SCDelivery");
  delivery_scene.id.session_uid = 0xffff0029;
  delivery_scene.r.xsch = 16;
  delivery_scene.r.ysch = 16;
  delivery_scene.r.size = 100;
  delivery_scene.r.frs_sec = 24;
  delivery_scene.r.frs_sec_base = 1.0f;

  bNodeTree shot_only_tree{};
  STRNCPY(shot_only_tree.id.name, "NTShotOnly");
  shot_only_tree.id.session_uid = 0xffff002a;
  bNode shot_only_node{};
  STRNCPY(shot_only_node.name, "File Output");

  bNodeTree delivery_own_tree{};
  STRNCPY(delivery_own_tree.id.name, "NTDeliveryOwn");
  delivery_own_tree.id.session_uid = 0xffff002b;

  bNodeTree shared_inner_tree{};
  STRNCPY(shared_inner_tree.id.name, "NTSharedInner");
  shared_inner_tree.id.session_uid = 0xffff002c;
  bNode shared_inner_node{};
  STRNCPY(shared_inner_node.name, "File Output");

  bNodeTree delivery_outer_tree{};
  STRNCPY(delivery_outer_tree.id.name, "NTDeliveryOuter");
  delivery_outer_tree.id.session_uid = 0xffff002d;
  bNode nested_group_node{};
  nested_group_node.id = &shared_inner_tree.id;
  BLI_addtail(&delivery_outer_tree.nodes, &nested_group_node);

  {
    const RunChat run(chat_handle(chat_a));
    script_id_made(shot_only_tree.id.session_uid, nullptr);
    script_id_made(shared_inner_tree.id.session_uid, nullptr);
  }

  SceneCompositorEffect shot_effect{};
  shot_effect.node_group = &shot_only_tree;
  BLI_addtail(&shot_scene.compositor_effects, &shot_effect);
  SceneCompositorEffect delivery_effect{};
  delivery_effect.node_group = &delivery_own_tree;
  BLI_addtail(&delivery_scene.compositor_effects, &delivery_effect);

  BLI_addtail(&G_MAIN->scenes, &shot_scene);
  BLI_addtail(&G_MAIN->scenes, &delivery_scene);
  struct UnlinkScenes {
    Scene *a;
    Scene *b;
    ~UnlinkScenes()
    {
      BLI_remlink(&G_MAIN->scenes, a);
      BLI_remlink(&G_MAIN->scenes, b);
    }
  } unlink_scenes{&shot_scene, &delivery_scene};

  const std::string delivery_setting = delivery_dir + "/";
  const DerivedPath delivery_derived{delivery_setting.c_str(), delivery_dir, true};
  const Input shot_only_inputs[] = {
      {InputKind::Location, &shot_only_tree.id, &shot_only_node, Property::CompositorNodeOutputFile_directory}};
  BPY_angelo_guard_note_typed(delivery_setting.c_str(),
                              true,
                              &shot_only_tree.id,
                              &shot_only_node,
                              "directory",
                              comp_template.c_str(),
                              &shot_scene,
                              &shot_only_node,
                              true);
  EXPECT_EQ(refusal_for(delivery_file.c_str(), Span<Input>(shot_only_inputs, 1), nullptr, &delivery_derived),
            nullptr);

  /* Now attach `shared_inner_tree` to `Shot` directly and to `Delivery` via nested `delivery_outer_tree`:
   * moving from `{scene_name}` to `Delivery` matches `Delivery`'s own execution and stays refused. */
  shot_effect.node_group = &shared_inner_tree;
  delivery_effect.node_group = &delivery_outer_tree;
  const Input shared_inner_inputs[] = {
      {InputKind::Location, &shared_inner_tree.id, &shared_inner_node, Property::CompositorNodeOutputFile_directory}};
  BPY_angelo_guard_note_typed(delivery_setting.c_str(),
                              true,
                              &shared_inner_tree.id,
                              &shared_inner_node,
                              "directory",
                              comp_template.c_str(),
                              &shot_scene,
                              &shared_inner_node,
                              true);
  EXPECT_STREQ(
      refusal_for(delivery_file.c_str(), Span<Input>(shared_inner_inputs, 1), nullptr, &delivery_derived),
      WRITE);
}

TEST_F(ConfinementWritersTest, bake_settings_and_dynamic_paint_agent_values_are_unconfirmable)
{
  /* OP1-24: Agent-chosen BakeSettings.filepath and DynamicPaintSurface.image_output_path are
   * never confirmable via typed vouch or operator confirmation until person changes them. */
  const std::string outside_dir = root_ + "/op1_24_outside";
  ASSERT_TRUE(BLI_dir_create_recursive(outside_dir.c_str()));
  const std::string outside_bake = outside_dir + "/bake.png";
  const std::string outside_dp = outside_dir + "/dp_0001.png";

  const bool prev_any_region = writable::any_region.exchange(true, std::memory_order_relaxed);
  writers_install();
  struct RestoreGuard {
    const Gate *gate;
    bool any_region;
    ~RestoreGuard()
    {
      publish_write_roots("", {});
      vouches::forget_scope(vouches::Scope::Session);
      vouches::forget_scope(vouches::Scope::Typed);
      writable::any_region.store(any_region, std::memory_order_relaxed);
      gate_set(gate);
    }
  } restore{&test_gate, prev_any_region};

  const OwnJob person_job;

  Scene scene{};
  STRNCPY(scene.id.name, "SCBakeUnconfirm");
  scene.id.session_uid = 0xffff1024;
  STRNCPY(scene.r.bake.filepath, outside_bake.c_str());
  {
    PointerRNA ptr(&scene.id, RNA_BakeSettings, &scene.r.bake);
    const RunChat run(chat_handle(chat_a));
    void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    script_property_edit_end(edit, ptr, true);
  }
  const Input bake_inputs[] = {
      {InputKind::Location, &scene.id, &scene.r.bake, Property::BakeSettings_filepath}};
  const DerivedPath bake_derived{outside_bake.c_str(), outside_bake, true};
  EXPECT_STREQ(refusal_for(outside_bake.c_str(), Span<Input>(bake_inputs, 1), nullptr, &bake_derived),
               WRITE);

  Object ob{};
  STRNCPY(ob.id.name, "OBDynPaintUnconfirm");
  ob.id.session_uid = 0xffff1025;
  DynamicPaintModifierData dpmd{};
  dpmd.modifier.type = eModifierType_DynamicPaint;
  STRNCPY(dpmd.modifier.name, "DynamicPaint");
  dpmd.modifier.persistent_uid = 77;
  DynamicPaintCanvasSettings canvas{};
  canvas.pmd = &dpmd;
  DynamicPaintSurface surface{};
  STRNCPY(surface.name, "Surface");
  STRNCPY(surface.image_output_path, outside_dir.c_str());
  surface.canvas = &canvas;
  BLI_addtail(&canvas.surfaces, &surface);
  dpmd.canvas = &canvas;
  BLI_addtail(&ob.modifiers, &dpmd.modifier);
  {
    PointerRNA ptr(&ob.id, RNA_DynamicPaintSurface, &surface);
    const RunChat run(chat_handle(chat_a));
    void *edit = script_property_edit_begin(ptr, "image_output_path", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    script_property_edit_end(edit, ptr, true);
  }
  const Input dp_inputs[] = {
      {InputKind::Location, &ob.id, &surface, Property::DynamicPaintSurface_image_output_path}};
  const DerivedPath dp_derived{outside_dir.c_str(), outside_dir, true};
  EXPECT_STREQ(refusal_for(outside_dp.c_str(), Span<Input>(dp_inputs, 1), nullptr, &dp_derived),
               WRITE);
}

TEST_F(ConfinementWritersTest, native_strip_provenance_steers_writer_setter)
{
  /* OP1-08: Native C strip path setters record per-strip provenance without properties_set;
   * BPY_angelo_guard_script_setter must consult per-strip provenance for strip/proxy inputs. */
  Scene scene{};
  STRNCPY(scene.id.name, "SCStripSetter");
  scene.id.session_uid = 0xffff1026;
  Editing ed{};
  scene.ed = &ed;

  Strip strip{};
  StripData data{};
  StripProxy proxy{};
  seq::StripRuntime runtime{};
  runtime.session_uid.uid_ = 0x55AA1008ULL;
  data.proxy = &proxy;
  strip.type = STRIP_TYPE_IMAGE;
  strip.data = &data;
  strip.runtime = &runtime;
  BLI_addtail(&ed.seqbase, &strip);

  const Input strip_input{InputKind::Location, &scene.id, &strip, Property::ImageStrip_directory};
  const Input proxy_input{InputKind::Location, &scene.id, &proxy, Property::StripProxy_directory};

  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, strip_input, nullptr), NOT_STEERED);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, proxy_input, nullptr), NOT_STEERED);

  strip_provenance_set(runtime.session_uid.hash(), "directory", true);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, strip_input, nullptr), 0);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, proxy_input, nullptr), NOT_STEERED);

  strip_provenance_set(runtime.session_uid.hash(), "proxy.directory", true);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, proxy_input, nullptr), 0);

  strip_provenance_set(runtime.session_uid.hash(), "directory", false);
  strip_provenance_set(runtime.session_uid.hash(), "proxy.directory", false);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, strip_input, nullptr), NOT_STEERED);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, proxy_input, nullptr), NOT_STEERED);
}

}  // namespace blender::angelo_guard::tests
