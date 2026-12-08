/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included by bpy_angelo_guard_confine_writer_registry_test.cc, the registered test source. */
#include "testing/testing.h"

#include <cstdint>
#include <initializer_list>
#include <string>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_string.hh"

#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_scene_types.h"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_value_history.hh"

namespace blender::angelo_guard::tests {
namespace {

using namespace angelo_writers;

class ConfinementWriterRegistryTest : public testing::Test {
 protected:
  /* Whether this suite started RNA, so it frees what it made (blender_test fails on leaked memory). */
  static inline bool owns_rna_ = false;

  static void SetUpTestSuite()
  {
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
  }
};

static const char *const first_chat = "872d5516-479d-4d93-a3b9-c5a26f352c34";
static const char *const second_chat = "5b3ac4ed-e8b3-4644-9aef-f7ff525437dd";

struct RenderPathHistory {
  Scene scene{};
  const PointerRNA ptr{&scene.id, RNA_RenderSettings, &scene.r};
  const Input input{InputKind::Location, &scene.id, &scene.r, Property::RenderSettings_filepath};

  explicit RenderPathHistory(const unsigned int uid)
  {
    STRNCPY(scene.id.name, "SCPath History");
    scene.id.session_uid = uid;
    change("//artist/frame.png");
  }

  void change(const char *path)
  {
    STRNCPY(scene.r.pic, path);
  }

  void store(const int handle, const char *path)
  {
    const RunChat chat(handle);
    void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    change(path);
    script_property_edit_end(edit, ptr, true);
  }

  void store_with_update(const int handle, const char *stored, const char *effective)
  {
    const RunChat chat(handle);
    void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::StoreWithUpdate);
    ASSERT_NE(edit, nullptr);
    change(stored);
    EXPECT_TRUE(script_property_edit_end(edit, ptr, true));
    EXPECT_EQ(vote(), 0);
    edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Update);
    ASSERT_NE(edit, nullptr);
    change(effective);
    EXPECT_EQ(vote(), 0);
    script_property_edit_end(edit, ptr, true);
  }

  int vote() const
  {
    return BPY_angelo_guard_script_setter(&scene.id, input, nullptr);
  }
};

TEST_F(ConfinementWriterRegistryTest, AFirstSameValueAssignmentVotes)
{
  RenderPathHistory path(0xffff0110);
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  {
    const RunChat maker(second);
    script_id_made(path.scene.id.session_uid, nullptr);
  }
  EXPECT_EQ(path.vote(), chat_identity_of(second));
  path.store(first, "//artist/frame.png");
  EXPECT_EQ(path.vote(), chat_identity_of(first));
  path.store(second, "//artist/frame.png");
  EXPECT_EQ(path.vote(), 0);
}

TEST_F(ConfinementWriterRegistryTest, ASecondStoreSettlesTheFirstBeforeALateUpdate)
{
  RenderPathHistory first(0xffff0130), second(0xffff0131);
  const int chat = chat_handle(first_chat);
  const RunChat writing(chat);
  void *edit = script_property_edit_begin(first.ptr, "filepath", PropertyEditKind::StoreWithUpdate);
  ASSERT_NE(edit, nullptr);
  first.change("//shots/intermediate");
  ASSERT_TRUE(script_property_edit_end(edit, first.ptr, true));
  edit = script_property_edit_begin(second.ptr, "filepath", PropertyEditKind::StoreWithUpdate);
  ASSERT_NE(edit, nullptr);
  second.change("//other/cache");
  ASSERT_TRUE(script_property_edit_end(edit, second.ptr, true));
  EXPECT_EQ(first.vote(), chat_identity_of(chat));

  EXPECT_EQ(script_property_edit_begin(first.ptr, "filepath", PropertyEditKind::Update), nullptr);
  first.change("//shots/late-callback");
  EXPECT_EQ(first.vote(), NOT_STEERED);
  EXPECT_EQ(second.vote(), chat_identity_of(chat));
  first.change("//shots/intermediate");
  EXPECT_EQ(first.vote(), chat_identity_of(chat));
}

TEST_F(ConfinementWriterRegistryTest, PuttingBackAnotherChatsValueMakesItMixed)
{
  /* No restoration is inferred (orchestrator ruling after the r9 review): a put-back value is the setting chat's. */
  RenderPathHistory path(0xffff0111);
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  path.store(first, "//delivery/final.png");
  path.store(second, "//comparison/preview.png");
  EXPECT_EQ(path.vote(), chat_identity_of(second));
  path.store(second, "//delivery/final.png");
  EXPECT_EQ(path.vote(), 0);
}

TEST_F(ConfinementWriterRegistryTest, AValueAChatChoseAfterAChangeIsItsOwnUntilAnotherChatChoosesIt)
{
  RenderPathHistory path(0xffff0112);
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  path.store(first, "//comparison/preview.png");
  path.change("//artist/another-take.png");
  path.store(first, "//artist/frame.png");
  EXPECT_EQ(path.vote(), chat_identity_of(first));

  path.store(second, "//comparison/lighting.png");
  path.store(first, "//comparison/reframe.png");
  path.store(second, "//artist/frame.png");
  EXPECT_EQ(path.vote(), 0);
}

TEST_F(ConfinementWriterRegistryTest, InterleavedChatsKeepTheirOwnVotes)
{
  RenderPathHistory path(0xffff0113);
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  path.store(first, "//draft/blocking.png");
  path.store(second, "//draft/materials.png");
  path.store(second, "//draft/blocking.png");
  EXPECT_EQ(path.vote(), 0);
  path.store(first, "//artist/frame.png");
  EXPECT_EQ(path.vote(), chat_identity_of(first));
}

TEST_F(ConfinementWriterRegistryTest, UnidentifiedSiblingsShareOneJudgedHistory)
{
  Object object{};
  STRNCPY(object.id.name, "OBUnidentified Caches");
  object.id.session_uid = 0xffff0114;
  PointCache first{}, second{};
  first.index = 11;
  second.index = 20;
  const auto store = [&](PointCache &cache, const int value) {
    const PointerRNA ptr(&object.id, RNA_PointCache, &cache);
    ASSERT_EQ(writer_instance_key(ptr), unidentified_writer_instance);
    void *edit = script_property_edit_begin(ptr, "index", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    cache.index = value;
    script_property_edit_end(edit, ptr, true);
  };
  const RunChat chat(chat_handle(first_chat));
  store(first, 20);
  store(second, 11);

  ClothModifierData cloth{};
  cloth.modifier.type = eModifierType_Cloth;
  cloth.modifier.persistent_uid = 1;
  object.modifiers = {&cloth.modifier, &cloth.modifier};
  cloth.point_cache = &second;
  cloth.ptcaches = {&second, &second};
  const Input input{InputKind::Refinement, &object.id, &second, Property::PointCache_index};
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, input, nullptr), 0);
}

TEST_F(ConfinementWriterRegistryTest, PointCacheItemAliasStaysWithTheClothModifier)
{
  Object object{};
  STRNCPY(object.id.name, "OBCloth");
  object.id.session_uid = 0xffff0014;
  ClothModifierData cloth{};
  cloth.modifier.type = eModifierType_Cloth;
  cloth.modifier.persistent_uid = 23;
  object.modifiers = {&cloth.modifier, &cloth.modifier};
  PointCache before{}, after{};
  cloth.point_cache = &before;
  cloth.ptcaches = {&before, &before};

  const int handle = chat_handle(second_chat);
  const RunChat writing(handle);
  const PointerRNA ptr(&object.id, RNA_PointCacheItem, &before);
  void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  STRNCPY(before.path, "//cloth-simulation");
  script_property_edit_end(edit, ptr, true);
  STRNCPY(after.path, before.path);
  cloth.point_cache = &after;
  cloth.ptcaches = {&after, &after};
  STRNCPY(cloth.modifier.name, "Renamed Cloth");
  after.index = 3;  /* The disk index can be assigned after the path was chosen. */
  const Input input{InputKind::Location, &object.id, &after, Property::PointCache_filepath};
  EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, input, nullptr), chat_identity_of(handle));
}

TEST_F(ConfinementWriterRegistryTest, EveryStoredValueKeepsItsVoteAndEqualValuesCanDisagree)
{
  RenderPathHistory path(0xffff0101);
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  const int first_vote = chat_identity_of(first);
  path.store(first, "//earlier");
  path.store(first, "//later");
  path.change("//earlier");
  EXPECT_EQ(path.vote(), first_vote);
  path.change("//by-the-person");
  EXPECT_EQ(path.vote(), NOT_STEERED);
  /* Many values (a turntable) leave unrecorded values unsteered. */
  for (int i = 0; i < 12; ++i) {
    path.store(first, ("//take-" + std::to_string(i)).c_str());
  }
  EXPECT_EQ(path.vote(), first_vote);
  path.change("//earlier");
  EXPECT_EQ(path.vote(), first_vote);
  path.change("//by-the-person");
  EXPECT_EQ(path.vote(), NOT_STEERED);

  path.store(second, "//second-chat-own");
  EXPECT_EQ(path.vote(), chat_identity_of(second));
  path.store(second, "//take-11");
  EXPECT_EQ(path.vote(), 0);
  path.store(first, "//take-11");
  EXPECT_EQ(path.vote(), 0);
  path.change("//take-3");
  EXPECT_EQ(path.vote(), first_vote);
}

TEST_F(ConfinementWriterRegistryTest, DeclinedStoreJudgesOnlyTheValueItLeftBehind)
{
  /* Held out on another declared input than the render path: a bake directory. */
  Scene scene{};
  STRNCPY(scene.id.name, "SCDeclined Store");
  scene.id.session_uid = 0xffff0109;
  const PointerRNA ptr(&scene.id, RNA_BakeSettings, &scene.r.bake);
  const Input input{InputKind::Location, &scene.id, &scene.r.bake, Property::BakeSettings_filepath};
  const int handle = chat_handle(first_chat);
  const auto store = [&](const char *value, const bool accepted) {
    const RunChat run(handle);
    void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Store);
    ASSERT_NE(edit, nullptr);
    STRNCPY(scene.r.bake.filepath, value);
    script_property_edit_end(edit, ptr, accepted);
  };
  STRNCPY(scene.r.bake.filepath, "//person-bakes/");
  /* Declined with the value unchanged: nothing was steered, the person's value stays theirs. */
  store("//person-bakes/", false);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), NOT_STEERED);
  /* Changed but reported as not accepted: that value is judged, and only that value. */
  store("//unknown-effect/", false);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), 0);
  store("//chat-preview/", true);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), chat_identity_of(handle));
  store("//unknown-effect/", true);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), 0);
  STRNCPY(scene.r.bake.filepath, "//person-later/");
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), NOT_STEERED);
  store("//chat-bakes/", true);
  EXPECT_EQ(BPY_angelo_guard_script_setter(&scene.id, input, nullptr), chat_identity_of(handle));
}

TEST_F(ConfinementWriterRegistryTest, PuttingThePersonsValueBackMakesItTheChats)
{
  /* Fail closed: the person's later write there is judged and refused with how to choose the path again. */
  RenderPathHistory path(0xffff010a);
  const int handle = chat_handle(first_chat);
  const RunChat call(handle);
  path.store(handle, "//comparison/preview.png");
  EXPECT_EQ(path.vote(), chat_identity_of(handle));
  path.store(handle, "//artist/frame.png");
  EXPECT_EQ(path.vote(), chat_identity_of(handle));
}

TEST_F(ConfinementWriterRegistryTest, RevertedUpdateLeavesBothValuesUnsteered)
{
  RenderPathHistory path(0xffff010b);
  const int handle = chat_handle(first_chat);
  path.store_with_update(handle, "//briefly", "//artist/frame.png");
  EXPECT_EQ(path.vote(), NOT_STEERED);
  path.change("//briefly");
  EXPECT_EQ(path.vote(), NOT_STEERED);
}

TEST_F(ConfinementWriterRegistryTest, OnlyTheEffectiveValueAfterNormalizationVotes)
{
  RenderPathHistory path(0xffff0115);
  const int handle = chat_handle(first_chat);
  path.store_with_update(handle, "//raw/value", "//effective-value");
  EXPECT_EQ(path.vote(), chat_identity_of(handle));
  path.change("//raw/value");
  EXPECT_EQ(path.vote(), NOT_STEERED);
}

TEST_F(ConfinementWriterRegistryTest, OnlyCommittedValuesAdvanceHistoryAtTheCap)
{
  const int first = chat_handle(first_chat), second = chat_handle(second_chat);
  for (const bool identified : {true, false}) {
    SCOPED_TRACE(identified ? "identified instance" : "unidentified instance");
    Object object{};
    STRNCPY(object.id.name, "OBCache History Cap");
    object.id.session_uid = identified ? 0xffff0116 : 0xffff0117;
    ClothModifierData cloth{};
    cloth.modifier.type = eModifierType_Cloth;
    cloth.modifier.persistent_uid = 25;
    object.modifiers = {&cloth.modifier, &cloth.modifier};
    PointCache attached{}, unlinked{};
    cloth.point_cache = &attached;
    cloth.ptcaches = {&attached, &attached};
    const PointerRNA probe(&object.id, RNA_PointCache, &attached);
    const Input input{InputKind::Location, &object.id, &attached, Property::PointCache_filepath};
    PointCache &recorded = identified ? attached : unlinked;
    const PointerRNA ptr(&object.id, RNA_PointCache, &recorded);
    ASSERT_EQ(writer_instance_key(ptr) != unidentified_writer_instance, identified);

    const auto store = [](const PointerRNA &target, const char *path) {
      void *edit = script_property_edit_begin(target, "filepath", PropertyEditKind::Store);
      ASSERT_NE(edit, nullptr);
      STRNCPY(target.data_as<PointCache>()->path, path);
      script_property_edit_end(edit, target, true);
    };
    const auto expect_vote_for = [&](const char *path, const int expected) {
      STRNCPY(attached.path, path);
      EXPECT_EQ(BPY_angelo_guard_script_setter(&object.id, input, nullptr), expected) << path;
    };
    if (!identified) {
      const RunChat chat(second);
      store(probe, "//identified-elsewhere");
    }
    const auto revert_update = [&](const int handle, const char *path) {
      const RunChat chat(handle);
      const std::string last = recorded.path;
      void *edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::StoreWithUpdate);
      ASSERT_NE(edit, nullptr);
      STRNCPY(recorded.path, path);
      EXPECT_TRUE(script_property_edit_end(edit, ptr, true));
      edit = script_property_edit_begin(ptr, "filepath", PropertyEditKind::Update);
      ASSERT_NE(edit, nullptr);
      STRNCPY(recorded.path, last.c_str());
      script_property_edit_end(edit, ptr, true);
    };
    {
      const RunChat chat(first);
      for (int64_t i = 0; i < ValueHistory::max_values; ++i) {
        store(ptr, ("//sample-" + std::to_string(i)).c_str());
      }
    }
    revert_update(first, "//reverted");
    revert_update(second, "//sample-0");
    const int retained = identified ? chat_identity_of(first) : 0;
    expect_vote_for("//sample-0", retained);
    expect_vote_for("//reverted", NOT_STEERED);
    expect_vote_for("//artist", NOT_STEERED);
    if (!identified) {
      expect_vote_for("//identified-elsewhere", chat_identity_of(second));
    }
    {
      const RunChat chat(first);
      store(ptr, "//one-past-the-cap");
    }
    expect_vote_for("//one-past-the-cap", 0);
    expect_vote_for("//artist", 0);
    {
      const RunChat chat(second);
      store(ptr, "//fresh-from-another-chat");
    }
    expect_vote_for("//fresh-from-another-chat", 0);
    expect_vote_for("//sample-0", retained);
    if (!identified) {
      expect_vote_for("//identified-elsewhere", 0);
    }
  }
}

TEST_F(ConfinementWriterRegistryTest, ScalarStoreStaysPendingUntilItsClampedValueIsRecorded)
{
  Scene scene{};
  STRNCPY(scene.id.name, "SCScalar Store");
  scene.id.session_uid = 0xffff0102;
  scene.r.xsch = 64;
  PointerRNA ptr(&scene.id, RNA_RenderSettings, &scene.r);
  PropertyRNA *property = RNA_struct_type_find_property(ptr.type, "resolution_x");
  ASSERT_NE(property, nullptr);
  const auto vote = [](const PointerRNA &value) {
    const Input input{InputKind::Refinement, value.owner_id, value.data, Property::RenderSettings_resolution_x};
    return BPY_angelo_guard_script_setter(value.owner_id, input, nullptr);
  };
  const BLI_FileGate file_gate = [] {
    BLI_FileGate gate{};
    gate.confined = [] { return true; };
    return gate;
  }();
  Gate gate{};
  gate.property_edit_begin = [](const PointerRNA &value, const char *name, PropertyEditKind kind) {
    EXPECT_EQ(value.data_as<RenderData>()->xsch, 64);
    void *edit = script_property_edit_begin(value, name, kind);
    const Input input{InputKind::Refinement, value.owner_id, value.data, Property::RenderSettings_resolution_x};
    EXPECT_EQ(BPY_angelo_guard_script_setter(value.owner_id, input, nullptr), 0);
    return edit;
  };
  gate.property_edit_end = [](void *edit, const PointerRNA &value, bool accepted, const PropertyValue *requested) {
    const Input input{InputKind::Refinement, value.owner_id, value.data, Property::RenderSettings_resolution_x};
    EXPECT_EQ(value.data_as<RenderData>()->xsch, 4);
    EXPECT_EQ(BPY_angelo_guard_script_setter(value.owner_id, input, nullptr), 0);
    return script_property_edit_end(edit, value, accepted, requested);
  };
  const BLI_FileGate *previous_file = BLI_fileops_gate_get();
  const Gate *previous_writer = gate_get();
  const int handle = chat_handle(first_chat);
  {
    const RunChat chat(handle);
    BLI_fileops_gate_set(&file_gate);
    gate_set(&gate);
    ConfineState<bool> region;
    region = true;
    RNA_property_int_set(&ptr, property, -50);
    region = false;
    gate_set(previous_writer);
    BLI_fileops_gate_set(previous_file);
    /* This native caller omits the update. The scope exit settles its store. */
    EXPECT_EQ(vote(ptr), 0);
  }
  EXPECT_EQ(scene.r.xsch, 4);
  EXPECT_EQ(vote(ptr), chat_identity_of(handle));

  const RunChat chat(handle);
  void *edit = script_property_edit_begin(ptr, "resolution_x", PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  EXPECT_EQ(vote(ptr), 0);
  script_property_edit_end(edit, ptr, false);
  /* Declined with the value unchanged: the history stays exact (the chat stored 4 above). */
  EXPECT_EQ(vote(ptr), chat_identity_of(handle));
  edit = script_property_edit_begin(ptr, "resolution_x", PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  const PropertyValue declined{5};
  script_property_edit_end(edit, ptr, true, &declined);
  EXPECT_EQ(vote(ptr), chat_identity_of(handle));
  edit = script_property_edit_begin(ptr, "resolution_x", PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  const PropertyValue same_value{4};
  script_property_edit_end(edit, ptr, true, &same_value);
  EXPECT_EQ(vote(ptr), chat_identity_of(handle));
}

}  // namespace
}  // namespace blender::angelo_guard::tests
