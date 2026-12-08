/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <memory>
#include <thread>
#include <tuple>

#include "BLI_listbase.hh"
#include "BLI_threads.hh"

#include "ANIM_action.hh"

#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_key_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"
#include "DNA_world_types.h"

#include "BKE_angelo_stage_links.hh"
#include "BKE_anim_data.hh"
#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idprop.hh"
#include "BKE_key.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.h"
#include "BKE_nla.hh"
#include "BKE_object.hh"
#include "BKE_rigidbody.h"
#include "BKE_scene.hh"
#include "BKE_world.h"

namespace blender::bke::tests {

class AngeloStageLinksTest : public BlenderGTestBase {
 protected:
  Main *bmain = nullptr;

  void SetUp() override
  {
    bmain = BKE_main_new();
    G.main = bmain;
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
    G.main = nullptr;
  }

  Mesh *mesh(const char *name)
  {
    return BKE_mesh_add(bmain, name);
  }

  static void hold(ID &holder, const char *key, ID *value)
  {
    IDP_AddToGroup(IDP_EnsureProperties(&holder), idprop::create(key, value).release());
  }

  static ID *held(ID &holder, const char *key)
  {
    const IDProperty *property = IDP_GetPropertyFromGroup(holder.properties, key);
    return property ? IDP_ID_get(property) : nullptr;
  }
};

static Vector<AngeloStageRelinkSlot> last_journal;

static bool relink(Main &bmain,
                   Span<ID *> ids,
                   Span<std::pair<ID *, ID *>> pairs,
                   Vector<ID *> &outside,
                   std::string &error)
{
  return BKE_angelo_stage_relink(bmain, ids, pairs, outside, last_journal, error);
}

/* A non-user pointer (a texture space mesh) and a user pointer (an ID property) both move, with
 * exact user counts, and only in the IDs asked for. */
TEST_F(AngeloStageLinksTest, every_pointer_kind_moves_only_in_the_given_ids)
{
  Mesh *staged = mesh("staged");
  Mesh *person = mesh("person");
  Mesh *live = mesh("live");
  Mesh *copy = mesh("copy");
  staged->texcomesh = live;
  person->texcomesh = live;
  hold(staged->id, "held", &live->id);
  hold(person->id, "held", &live->id);
  const int live_users = live->id.us;
  const int copy_users = copy->id.us;

  Vector<ID *> outside;
  std::string error;
  const std::pair<ID *, ID *> pair = {&live->id, &copy->id};
  ASSERT_TRUE(relink(*bmain, {&staged->id}, {pair}, outside, error)) << error;

  EXPECT_EQ(staged->texcomesh, copy);
  EXPECT_EQ(held(staged->id, "held"), &copy->id);
  /* The person's mesh was not asked for: untouched. */
  EXPECT_EQ(person->texcomesh, live);
  EXPECT_EQ(held(person->id, "held"), &live->id);
  /* The ID property is a user; the texture space mesh is not. */
  EXPECT_EQ(live->id.us, live_users - 1);
  EXPECT_EQ(copy->id.us, copy_users + 1);
  EXPECT_EQ(outside.size(), 1);
  EXPECT_EQ(outside[0], &copy->id);
}

/* What stays outside is reported once each; links between the given IDs are not outside. */
TEST_F(AngeloStageLinksTest, outside_lists_each_external_id_once)
{
  Mesh *a = mesh("a");
  Mesh *b = mesh("b");
  Mesh *external = mesh("external");
  Material *material = BKE_material_add(bmain, "material");
  a->texcomesh = b;
  b->texcomesh = external;
  hold(a->id, "one", &external->id);
  hold(a->id, "two", &material->id);
  hold(b->id, "three", &material->id);

  Vector<ID *> outside;
  std::string error;
  ASSERT_TRUE(relink(*bmain, {&a->id, &b->id, &a->id}, {}, outside, error)) << error;
  EXPECT_EQ(outside.size(), 2);
  EXPECT_TRUE(outside.contains(&external->id));
  EXPECT_TRUE(outside.contains(&material->id));
  EXPECT_FALSE(outside.contains(&b->id));
}

/* A material's embedded node tree is the material's own: never outside, never a holder. */
TEST_F(AngeloStageLinksTest, embedded_data_is_part_of_its_owner)
{
  Material *material = BKE_material_add(bmain, "material");
  ID *tree = reinterpret_cast<ID *>(material->nodetree);
  ASSERT_NE(tree, nullptr);
  Vector<ID *> outside;
  std::string error;
  ASSERT_TRUE(relink(*bmain, {&material->id}, {}, outside, error)) << error;
  EXPECT_FALSE(outside.contains(tree));
  EXPECT_FALSE(outside.contains(&material->id));
  /* Never a holder of its own, and never relinked as a pair. */
  EXPECT_FALSE(relink(*bmain, {tree}, {}, outside, error));
  EXPECT_FALSE(error.empty());
  Material *other = BKE_material_add(bmain, "other");
  const std::pair<ID *, ID *> embedded = {tree, reinterpret_cast<ID *>(other->nodetree)};
  EXPECT_FALSE(relink(*bmain, {&material->id}, {embedded}, outside, error));
  EXPECT_EQ(reinterpret_cast<ID *>(material->nodetree), tree);
}

/* An invalid request writes nothing. */
TEST_F(AngeloStageLinksTest, invalid_requests_write_nothing)
{
  Mesh *staged = mesh("staged");
  Mesh *live = mesh("live");
  Mesh *copy = mesh("copy");
  Material *material = BKE_material_add(bmain, "material");
  staged->texcomesh = live;
  Vector<ID *> outside;
  std::string error;

  const std::pair<ID *, ID *> good = {&live->id, &copy->id};
  const std::pair<ID *, ID *> mixed = {&live->id, &material->id};
  EXPECT_FALSE(relink(*bmain, {&staged->id}, {good, mixed}, outside, error));
  EXPECT_EQ(staged->texcomesh, live);

  const std::pair<ID *, ID *> same = {&live->id, &live->id};
  EXPECT_FALSE(relink(*bmain, {&staged->id}, {same}, outside, error));
  const std::pair<ID *, ID *> twice = {&live->id, &staged->id};
  EXPECT_FALSE(relink(*bmain, {&staged->id}, {good, twice}, outside, error));
  EXPECT_EQ(staged->texcomesh, live);
  EXPECT_FALSE(relink(*bmain, {nullptr}, {good}, outside, error));
  EXPECT_EQ(staged->texcomesh, live);
}

/* A stand-in is a new, empty local ID of the same type with no users; other types have none. */
TEST_F(AngeloStageLinksTest, stand_ins_are_empty_ids_of_the_same_type)
{
  Collection *rocks = BKE_id_new<Collection>(bmain, "Rocks");
  ID *stand_in = BKE_angelo_stage_stand_in(*bmain, rocks->id);
  ASSERT_NE(stand_in, nullptr);
  EXPECT_NE(stand_in, &rocks->id);
  EXPECT_EQ(GS(stand_in->name), ID_GR);
  EXPECT_EQ(stand_in->us, 0);

  /* A holder's link moves to the stand-in and back, and the live collection is never written. */
  Mesh *holder = mesh("holder");
  hold(holder->id, "rocks", &rocks->id);
  Vector<ID *> outside;
  std::string error;
  const std::pair<ID *, ID *> away = {&rocks->id, stand_in};
  ASSERT_TRUE(relink(*bmain, {&holder->id}, {away}, outside, error)) << error;
  EXPECT_EQ(held(holder->id, "rocks"), stand_in);
  const std::pair<ID *, ID *> back = {stand_in, &rocks->id};
  ASSERT_TRUE(relink(*bmain, {&holder->id}, {back}, outside, error)) << error;
  EXPECT_EQ(held(holder->id, "rocks"), &rocks->id);

  Scene *scene = BKE_scene_add(bmain, "Scene");
  EXPECT_EQ(BKE_angelo_stage_stand_in(*bmain, scene->id), nullptr);
  EXPECT_NE(BKE_angelo_stage_stand_in(*bmain, holder->id), nullptr);
  Material *material = BKE_material_add(bmain, "material");
  const ID &tree = *reinterpret_cast<ID *>(material->nodetree);
  EXPECT_EQ(BKE_angelo_stage_stand_in(*bmain, tree), nullptr);
}

/* links() is exactly foreach_ID_link's row set, flags included (a revision check relies on it). */
TEST_F(AngeloStageLinksTest, links_are_exactly_the_foreach_id_link_rows)
{
  Mesh *a = mesh("a");
  Mesh *b = mesh("b");
  Material *material = BKE_material_add(bmain, "material");
  a->texcomesh = b;
  hold(a->id, "material", &material->id);
  hold(material->id, "mesh", &b->id);
  using Row = std::tuple<ID *, ID *, ID *, int>;
  Vector<Row> expected, actual;
  for (ID *id : {&a->id, &material->id}) {
    BKE_library_foreach_ID_link(
        bmain,
        id,
        [&](LibraryIDLinkCallbackData *data) {
          if (*data->id_pointer) {
            expected.append(
                {data->owner_id, data->self_id, *data->id_pointer, int(data->cb_flag)});
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        IDWALK_NOP);
  }
  std::string error;
  const auto record = [&](ID *o, ID *h, ID *t, int f) { actual.append({o, h, t, f}); };
  ASSERT_TRUE(BKE_angelo_stage_links(*bmain, {&a->id, &material->id}, record, error));
  EXPECT_EQ(actual, expected);
  bool texture_mesh = false, embedded_tree = false;
  for (const Row &row : actual) {
    texture_mesh |= std::get<0>(row) == &a->id && std::get<2>(row) == &b->id &&
                    !(std::get<3>(row) & IDWALK_CB_USER);
    embedded_tree |= std::get<2>(row) == reinterpret_cast<ID *>(material->nodetree) &&
                     (std::get<3>(row) & IDWALK_CB_EMBEDDED);
  }
  EXPECT_TRUE(texture_mesh) << "a non-user pointer is a row";
  EXPECT_TRUE(embedded_tree) << "an owned embedded ID is a row, flagged embedded";
}

/* The walk is fresh: a relations cache built before a change never answers it. */
TEST_F(AngeloStageLinksTest, a_stale_relations_cache_never_answers)
{
  Mesh *a = mesh("a");
  Mesh *b = mesh("b");
  Mesh *c = mesh("c");
  a->texcomesh = b;
  BKE_main_relations_create(bmain, 0);
  a->texcomesh = c; /* After the cache was built. */
  Vector<ID *> outside;
  std::string error;
  ASSERT_TRUE(relink(*bmain, {&a->id}, {}, outside, error)) << error;
  BKE_main_relations_free(bmain);
  EXPECT_TRUE(outside.contains(&c->id));
  EXPECT_FALSE(outside.contains(&b->id));
}

/* The journal restores exactly the slots relink changed, and never a slot changed since. */
TEST_F(AngeloStageLinksTest, unrelink_restores_exactly_what_relink_changed)
{
  Mesh *staged = mesh("staged");
  Mesh *live = mesh("live");
  Mesh *copy = mesh("copy");
  Mesh *later = mesh("later");
  staged->texcomesh = live;
  hold(staged->id, "held", &live->id);
  hold(staged->id, "kept", &copy->id); /* Already the copy: not a slot relink changes. */
  const int live_users = live->id.us, copy_users = copy->id.us;
  Vector<ID *> outside;
  Vector<AngeloStageRelinkSlot> journal;
  std::string error;
  const std::pair<ID *, ID *> pair = {&live->id, &copy->id};
  ASSERT_TRUE(BKE_angelo_stage_relink(*bmain, {&staged->id}, {pair}, outside, journal, error));
  EXPECT_EQ(journal.size(), 2);
  staged->texcomesh = later; /* Changed since the relink: never restored. */
  int skipped = 0;
  EXPECT_EQ(BKE_angelo_stage_unrelink(*bmain, journal, skipped), 1);
  EXPECT_EQ(skipped, 1);
  EXPECT_EQ(staged->texcomesh, later);
  EXPECT_EQ(held(staged->id, "held"), &live->id);
  EXPECT_EQ(held(staged->id, "kept"), &copy->id) << "a slot relink did not change stays";
  EXPECT_EQ(live->id.us, live_users);
  EXPECT_EQ(copy->id.us, copy_users);
}

/* An ID outside Main is refused before anything is written. */
TEST_F(AngeloStageLinksTest, ids_outside_main_are_refused)
{
  Mesh *staged = mesh("staged");
  Mesh *live = mesh("live");
  Mesh *stray = BKE_id_new_nomain<Mesh>("stray");
  staged->texcomesh = live;
  Vector<ID *> outside;
  std::string error;
  const std::pair<ID *, ID *> pair = {&live->id, &stray->id};
  EXPECT_FALSE(relink(*bmain, {&staged->id}, {pair}, outside, error));
  EXPECT_EQ(staged->texcomesh, live);
  BKE_id_free(nullptr, stray);
}

/* reach lists embedded IDs and what holds animation, and stops at the limit. */
TEST_F(AngeloStageLinksTest, reach_sees_embedded_ids_and_animation)
{
  Mesh *a = mesh("a");
  Mesh *b = mesh("b");
  Material *material = BKE_material_add(bmain, "material");
  a->texcomesh = b;
  hold(b->id, "material", &material->id);
  Vector<ID *> reached, animated;
  std::string error;
  ASSERT_TRUE(BKE_angelo_stage_reach(*bmain, {&a->id}, {}, 100, reached, animated, error));
  EXPECT_TRUE(reached.contains(&b->id));
  EXPECT_TRUE(reached.contains(&material->id));
  EXPECT_TRUE(reached.contains(reinterpret_cast<ID *>(material->nodetree)));
  EXPECT_TRUE(animated.is_empty());
  EXPECT_FALSE(BKE_angelo_stage_reach(*bmain, {&a->id}, {}, 1, reached, animated, error));
  ASSERT_TRUE(BKE_angelo_stage_reach(*bmain, {&a->id}, {&b->id}, 100, reached, animated, error));
  EXPECT_FALSE(reached.contains(&material->id)) << "an excluded ID is never entered";
}

/* A plain copy is local, never an override, with no users. */
TEST_F(AngeloStageLinksTest, plain_copies_are_local_with_no_users)
{
  Mesh *live = mesh("live");
  ID *copy = BKE_angelo_stage_copy_plain(*bmain, live->id);
  ASSERT_NE(copy, nullptr);
  EXPECT_EQ(copy->lib, nullptr);
  EXPECT_FALSE(ID_IS_OVERRIDE_LIBRARY(copy));
  EXPECT_EQ(copy->us, 0);
  Material *material = BKE_material_add(bmain, "material");
  const ID &tree = *reinterpret_cast<ID *>(material->nodetree);
  EXPECT_EQ(BKE_angelo_stage_copy_plain(*bmain, tree), nullptr);
}


/* A stage scene is held unless its hold is exactly 0; any other scene never is (scene.cc returns
 * before rebuilding or evaluating a held stage's graph). */
TEST_F(AngeloStageLinksTest, a_stage_scene_is_held_unless_released)
{
  Scene *person = BKE_scene_add(bmain, "Scene");
  Scene *stage = BKE_scene_add(bmain, "Stage");
  IDP_AddToGroup(IDP_EnsureProperties(&stage->id),
                 idprop::create("_angelo_program_stage", StringRefNull("abcd")).release());
  EXPECT_FALSE(BKE_angelo_stage_held(*person));
  EXPECT_TRUE(BKE_angelo_stage_held(*stage));
  IDP_AddToGroup(IDP_EnsureProperties(&stage->id), idprop::create("_angelo_stage_hold", int32_t(0)).release());
  EXPECT_FALSE(BKE_angelo_stage_held(*stage));
  /* One release lets exactly one pass evaluate: taking it holds the stage again. */
  EXPECT_FALSE(BKE_angelo_stage_take_hold(*stage));
  EXPECT_TRUE(BKE_angelo_stage_held(*stage));
  EXPECT_TRUE(BKE_angelo_stage_take_hold(*stage));
  EXPECT_FALSE(BKE_angelo_stage_take_hold(*person));
  IDP_AddToGroup(IDP_EnsureProperties(&person->id), idprop::create("_angelo_stage_hold", int32_t(0)).release());
  EXPECT_FALSE(BKE_angelo_stage_held(*person));
}

/* Every ID made after a reading of the newest session UID has a greater one. */
TEST_F(AngeloStageLinksTest, ids_made_later_have_greater_session_uids)
{
  const uint32_t before = BKE_lib_libblock_session_uid_last();
  Mesh *made = mesh("Made");
  EXPECT_GT(made->id.session_uid, before);
  EXPECT_EQ(BKE_lib_libblock_session_uid_last(), made->id.session_uid);
}

/* An Action reports its slots' users from the slot user cache, by value: those pointers live in
 * temporaries, so a relink journals none of them, and the cache still names the animated ID after
 * the relink and its undo. */
TEST_F(AngeloStageLinksTest, action_slot_cache_pointers_are_not_journaled)
{
  Mesh *animated = mesh("animated");
  Mesh *copy = mesh("copy");
  animrig::Action *action = BKE_id_new<animrig::Action>(bmain, "ACAction");
  animrig::Slot &slot = action->slot_add();
  ASSERT_EQ(animrig::assign_action_and_slot(action, &slot, animated->id),
            animrig::ActionSlotAssignmentResult::OK);
  ASSERT_TRUE(slot.users(*bmain).contains(&animated->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);

  Vector<ID *> outside;
  std::string error;
  const std::pair<ID *, ID *> pair = {&animated->id, &copy->id};
  ASSERT_TRUE(relink(*bmain, {&action->id}, {pair}, outside, error)) << error;
  for (const AngeloStageRelinkSlot &entry : last_journal) {
    EXPECT_FALSE(entry.owner == &action->id && (entry.flags & IDWALK_CB_LOOPBACK))
        << "an Action slot cache pointer was journaled";
  }
  /* The slot assignment lives on the mesh, so the rebuilt cache still names it. */
  EXPECT_TRUE(slot.users(*bmain).contains(&animated->id));

  int skipped = 0;
  BKE_angelo_stage_unrelink(*bmain, last_journal, skipped);
  EXPECT_EQ(skipped, 0);
  EXPECT_TRUE(slot.users(*bmain).contains(&animated->id));
}

/* The native inventory of an Action whose slot animates a World's node tree: one row for the
 * embedded tree (weak, embedded-not-owning loopback) and one for its World (weak loopback), both
 * held by the Action. Relinking the Action from that World to another journals neither (they come
 * from the slot cache), and undoing at once restores nothing and skips nothing. */
TEST_F(AngeloStageLinksTest, action_slot_rows_for_a_world_node_tree)
{
  World *world = BKE_world_add(bmain, "WOWorld");
  World *other_world = BKE_world_add(bmain, "WOOther");
  bNodeTree *ntree = world->nodetree;
  ASSERT_NE(ntree, nullptr);
  animrig::Action *action = BKE_id_new<animrig::Action>(bmain, "ACAction");
  animrig::Slot &slot = action->slot_add();
  ASSERT_EQ(animrig::assign_action_and_slot(action, &slot, ntree->id),
            animrig::ActionSlotAssignmentResult::OK);
  ASSERT_TRUE(slot.users(*bmain).contains(&ntree->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);

  struct Row {
    ID *owner, *holder, *target;
    int flags;
  };
  Vector<Row> rows;
  std::string error;
  ASSERT_TRUE(BKE_angelo_stage_links(
      *bmain,
      {&action->id},
      [&](ID *owner, ID *holder, ID *target, int flags) {
        rows.append(Row{owner, holder, target, flags});
      },
      error))
      << error;
  /* Exactly two rows: the node tree and its World. */
  ASSERT_EQ(rows.size(), 2);
  const Row &tree_row = rows[0].target == &ntree->id ? rows[0] : rows[1];
  const Row &world_row = rows[0].target == &ntree->id ? rows[1] : rows[0];
  ASSERT_EQ(tree_row.target, &ntree->id);
  ASSERT_EQ(world_row.target, &world->id);
  EXPECT_EQ(tree_row.owner, &action->id);
  EXPECT_EQ(tree_row.holder, &action->id);
  EXPECT_TRUE(tree_row.flags & IDWALK_CB_EMBEDDED_NOT_OWNING);
  EXPECT_TRUE(tree_row.flags & IDWALK_CB_LOOPBACK);
  EXPECT_TRUE(tree_row.flags & IDWALK_CB_DIRECT_WEAK_LINK);
  EXPECT_EQ(world_row.owner, &action->id);
  EXPECT_EQ(world_row.holder, &action->id);
  EXPECT_FALSE(world_row.flags & IDWALK_CB_EMBEDDED_NOT_OWNING);
  EXPECT_TRUE(world_row.flags & IDWALK_CB_LOOPBACK);
  EXPECT_TRUE(world_row.flags & IDWALK_CB_DIRECT_WEAK_LINK);

  Vector<ID *> outside;
  const std::pair<ID *, ID *> pair = {&world->id, &other_world->id};
  ASSERT_TRUE(relink(*bmain, {&action->id}, {pair}, outside, error)) << error;
  /* Both pointers come from the slot cache: nothing to journal, nothing to restore or skip. */
  EXPECT_TRUE(last_journal.is_empty());
  int skipped = -1;
  const int restored = BKE_angelo_stage_unrelink(*bmain, last_journal, skipped);
  EXPECT_EQ(restored, 0);
  EXPECT_EQ(skipped, 0);
  /* The slot still animates the World's own node tree. */
  EXPECT_TRUE(slot.users(*bmain).contains(&ntree->id));
}

/* A plain copy refuses IDs outside bmain (out-of-Main and temporary-Main IDs) before allocating. */
TEST_F(AngeloStageLinksTest, plain_copy_refuses_ids_outside_main)
{
  Mesh *stray = BKE_id_new_nomain<Mesh>("Stray");
  EXPECT_EQ(BKE_angelo_stage_copy_plain(*bmain, stray->id), nullptr);
  BKE_id_free(nullptr, stray);

  Main *temp_main = BKE_main_new();
  Mesh *temp_mesh = BKE_mesh_add(temp_main, "TempMesh");
  Object *temp_obj = BKE_object_add_only_object(temp_main, OB_MESH, "TempObj");
  temp_obj->data = &temp_mesh->id;
  id_us_plus(&temp_mesh->id);
  const int objects_before = BLI_listbase_count(&bmain->objects);
  EXPECT_FALSE(BKE_angelo_stage_in_main(*bmain, {&temp_obj->id}));
  EXPECT_EQ(BKE_angelo_stage_copy_plain(*bmain, temp_obj->id), nullptr);
  EXPECT_EQ(BLI_listbase_count(&bmain->objects), objects_before);

  bool in_main = true;
  EXPECT_EQ(BKE_angelo_stage_copy_plain_checked(*bmain, temp_obj->id, in_main), nullptr);
  EXPECT_FALSE(in_main);
  EXPECT_EQ(BLI_listbase_count(&bmain->objects), objects_before);
  BKE_main_free(temp_main);
}

/* Batch plain copy validates distinct sources once, produces instance-major copies, and refuses
 * foreign-Main, out-of-Main, embedded, or invalid requests with zero allocations. */
TEST_F(AngeloStageLinksTest, plain_copy_batch_validates_once_and_refuses_foreign_main)
{
  Mesh *m1 = mesh("BatchMeshA");
  Mesh *m2 = mesh("BatchMeshB");
  Object *o1 = BKE_object_add_only_object(bmain, OB_MESH, "BatchObjA");
  Object *o2 = BKE_object_add_only_object(bmain, OB_MESH, "BatchObjB");
  o1->data = &m1->id;
  o2->data = &m2->id;
  id_us_plus(&m1->id);
  id_us_plus(&m2->id);

  Vector<ID *> copies;
  bool in_main = false;
  ASSERT_TRUE(BKE_angelo_stage_copy_plain_batch(*bmain, {&o1->id, &o2->id}, 3, copies, in_main));
  EXPECT_TRUE(in_main);
  ASSERT_EQ(copies.size(), 6);
  for (int64_t i = 0; i < 6; i++) {
    ASSERT_NE(copies[i], nullptr);
    EXPECT_EQ(copies[i]->lib, nullptr);
    EXPECT_FALSE(ID_IS_OVERRIDE_LIBRARY(copies[i]));
    EXPECT_EQ(copies[i]->us, 0);
    Object *dup = id_cast<Object *>(copies[i]);
    EXPECT_EQ(dup->data, (i % 2 == 0) ? &m1->id : &m2->id);
  }
  for (ID *made : copies) {
    BKE_id_delete(bmain, made);
  }

  /* Mixing a valid source with a foreign-Main source must reject before allocating anything. */
  Main *temp_main = BKE_main_new();
  Object *foreign = BKE_object_add_only_object(temp_main, OB_EMPTY, "ForeignObj");
  const int objects_before = BLI_listbase_count(&bmain->objects);
  const uint32_t uid_before_foreign = BKE_lib_libblock_session_uid_last();
  in_main = true;
  EXPECT_FALSE(
      BKE_angelo_stage_copy_plain_batch(*bmain, {&o1->id, &foreign->id}, 4, copies, in_main));
  EXPECT_FALSE(in_main);
  EXPECT_TRUE(copies.is_empty());
  EXPECT_EQ(BLI_listbase_count(&bmain->objects), objects_before);
  EXPECT_EQ(BKE_lib_libblock_session_uid_last(), uid_before_foreign);

  /* Embedded IDs and negative counts fail cleanly before any ID allocation. */
  Material *mat = BKE_material_add(bmain, "BatchMat");
  const ID *tree = reinterpret_cast<const ID *>(mat->nodetree);
  const uint32_t uid_before_embedded = BKE_lib_libblock_session_uid_last();
  in_main = true;
  EXPECT_FALSE(BKE_angelo_stage_copy_plain_batch(*bmain, {&o1->id, tree}, 2, copies, in_main));
  EXPECT_FALSE(in_main);
  EXPECT_TRUE(copies.is_empty());
  EXPECT_EQ(BLI_listbase_count(&bmain->objects), objects_before);
  EXPECT_EQ(BKE_lib_libblock_session_uid_last(), uid_before_embedded);

  const uint32_t uid_before_negative = BKE_lib_libblock_session_uid_last();
  EXPECT_FALSE(BKE_angelo_stage_copy_plain_batch(*bmain, {&o1->id}, -1, copies, in_main));
  EXPECT_TRUE(in_main);
  EXPECT_TRUE(copies.is_empty());
  EXPECT_EQ(BLI_listbase_count(&bmain->objects), objects_before);
  EXPECT_EQ(BKE_lib_libblock_session_uid_last(), uid_before_negative);
  BKE_main_free(temp_main);
}

#ifdef WITH_BULLET
/* Full-feature build test (compiled only when WITH_BULLET is enabled): private stage copies of
 * rigid-body and rigid-body-constraint objects must never join any live scene's Rigid Body World
 * collections or mark its point cache outdated. */
TEST_F(AngeloStageLinksTest, plain_copy_never_joins_live_rigid_body_collections_or_outdates_cache)
{
  Scene *scene = BKE_scene_add(bmain, "Scene");
  Mesh *cube_mesh = mesh("RBCubeMesh");
  Object *body = BKE_object_add_only_object(bmain, OB_MESH, "RBCube");
  body->data = &cube_mesh->id;
  id_us_plus(&cube_mesh->id);
  BKE_collection_object_add(bmain, scene->master_collection, body);
  ASSERT_TRUE(BKE_rigidbody_add_object(bmain, scene, body, RBO_TYPE_ACTIVE, nullptr));
  ASSERT_NE(scene->rigidbody_world, nullptr);
  RigidBodyWorld *rbw = scene->rigidbody_world;
  ASSERT_NE(rbw->group, nullptr);

  Object *constraint = BKE_object_add_only_object(bmain, OB_EMPTY, "RBCon");
  BKE_collection_object_add(bmain, scene->master_collection, constraint);
  rbw->constraints = BKE_collection_add(bmain, nullptr, "RigidBodyConstraints");
  id_us_plus(&rbw->constraints->id);
  constraint->rigidbody_constraint = BKE_rigidbody_create_constraint(
      scene, constraint, RBC_TYPE_FIXED);
  ASSERT_NE(constraint->rigidbody_constraint, nullptr);
  BKE_collection_object_add(bmain, rbw->constraints, constraint);

  PointCache *cache = rbw->shared->pointcache;
  ASSERT_NE(cache, nullptr);
  for (const ePointCache_Flag flag_before : {ePointCache_Flag(0), PTCACHE_BAKED}) {
    cache->flag = flag_before;
    const int bodies_before = BLI_listbase_count(&rbw->group->gobject);
    const int cons_before = BLI_listbase_count(&rbw->constraints->gobject);

    ID *body_copy_id = BKE_angelo_stage_copy_plain(*bmain, body->id);
    ASSERT_NE(body_copy_id, nullptr);
    Object *body_copy = id_cast<Object *>(body_copy_id);
    EXPECT_EQ(body_copy->id.us, 0);
    EXPECT_NE(body_copy->rigidbody_object, nullptr);
    EXPECT_FALSE(BKE_collection_has_object(rbw->group, body_copy));
    EXPECT_EQ(BLI_listbase_count(&rbw->group->gobject), bodies_before);
    EXPECT_EQ(cache->flag, flag_before);

    ID *con_copy_id = BKE_angelo_stage_copy_plain(*bmain, constraint->id);
    ASSERT_NE(con_copy_id, nullptr);
    Object *con_copy = id_cast<Object *>(con_copy_id);
    EXPECT_EQ(con_copy->id.us, 0);
    EXPECT_NE(con_copy->rigidbody_constraint, nullptr);
    EXPECT_FALSE(BKE_collection_has_object(rbw->constraints, con_copy));
    EXPECT_EQ(BLI_listbase_count(&rbw->constraints->gobject), cons_before);
    EXPECT_EQ(cache->flag, flag_before);

    BKE_id_delete(bmain, body_copy);
    BKE_id_delete(bmain, con_copy);
    EXPECT_EQ(cache->flag, flag_before);

    /* Batch plain copy of rigid-body + constraint objects must likewise stay completely isolated. */
    Vector<ID *> batch_copies;
    bool in_main = false;
    ASSERT_TRUE(BKE_angelo_stage_copy_plain_batch(
        *bmain, {&body->id, &constraint->id}, 3, batch_copies, in_main));
    EXPECT_TRUE(in_main);
    ASSERT_EQ(batch_copies.size(), 6);
    for (int64_t i = 0; i < 6; i++) {
      Object *dup = id_cast<Object *>(batch_copies[i]);
      EXPECT_EQ(dup->id.us, 0);
      if (i % 2 == 0) {
        EXPECT_NE(dup->rigidbody_object, nullptr);
        EXPECT_FALSE(BKE_collection_has_object(rbw->group, dup));
      }
      else {
        EXPECT_NE(dup->rigidbody_constraint, nullptr);
        EXPECT_FALSE(BKE_collection_has_object(rbw->constraints, dup));
      }
    }
    EXPECT_EQ(BLI_listbase_count(&rbw->group->gobject), bodies_before);
    EXPECT_EQ(BLI_listbase_count(&rbw->constraints->gobject), cons_before);
    EXPECT_EQ(cache->flag, flag_before);
    for (ID *made : batch_copies) {
      BKE_id_delete(bmain, made);
    }
    EXPECT_EQ(cache->flag, flag_before);
  }

  /* Control: ordinary BKE_id_copy (what Object.copy() calls) DOES add to rbw->group and outdates. */
  cache->flag = PTCACHE_BAKED;
  ID *plain_dup_id = BKE_id_copy(bmain, &body->id);
  ASSERT_NE(plain_dup_id, nullptr);
  Object *plain_dup = id_cast<Object *>(plain_dup_id);
  EXPECT_TRUE(BKE_collection_has_object(rbw->group, plain_dup));
  EXPECT_NE(cache->flag & PTCACHE_OUTDATED, 0);
  BKE_id_delete(bmain, plain_dup);
}
#endif

TEST_F(AngeloStageLinksTest, persisted_link_counts_skips_action_slot_cache_and_unrelated_main)
{
  Scene *scene = BKE_scene_add(bmain, "StageScene");
  Mesh *a = mesh("StageMesh");
  Mesh *tex_ref = mesh("TexRef");
  a->texcomesh = tex_ref;
  hold(scene->id, "stage_mesh", &a->id);

  /* Populate clean Action-slot runtime user cache (ACTION -> MESH loopback pointers). */
  animrig::Action *action = BKE_id_new<animrig::Action>(bmain, "StageAction");
  animrig::Slot &slot = action->slot_add();
  ASSERT_EQ(animrig::assign_action_and_slot(action, &slot, a->id),
            animrig::ActionSlotAssignmentResult::OK);
  ASSERT_TRUE(slot.users(*bmain).contains(&a->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);

  /* Also test an embedded World node tree animated by an Action (ACTION -> NT/WO loopbacks). */
  World *world = BKE_world_add(bmain, "StageWorld");
  ASSERT_NE(world->nodetree, nullptr);
  animrig::Action *w_action = BKE_id_new<animrig::Action>(bmain, "WorldAction");
  animrig::Slot &w_slot = w_action->slot_add();
  ASSERT_EQ(animrig::assign_action_and_slot(w_action, &w_slot, world->nodetree->id),
            animrig::ActionSlotAssignmentResult::OK);
  ASSERT_TRUE(w_slot.users(*bmain).contains(&world->nodetree->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);
  hold(scene->id, "stage_world", &world->id);

  /* Unrelated IDs in Main must never appear in persisted counts. */
  Mesh *unrelated_a = mesh("UnrelatedA");
  Mesh *unrelated_b = mesh("UnrelatedB");
  unrelated_a->texcomesh = unrelated_b;

  Vector<AngeloStageLinkTotal> totals;
  Vector<AngeloStageIdLinkCount> per_id;
  std::string error;
  ASSERT_TRUE(BKE_angelo_stage_persisted_link_counts(
      *bmain,
      &scene->id,
      {&scene->id, &a->id, &action->id, &world->id, &w_action->id},
      totals,
      per_id,
      error))
      << error;

  auto total_for = [&](const short owner_code, const short target_code) -> int64_t {
    for (const AngeloStageLinkTotal &row : totals) {
      if (row.owner_type == owner_code && row.target_type == target_code) {
        return row.count;
      }
    }
    return 0;
  };
  /* Persisted links ARE counted: Mesh->Action, Mesh->Mesh (texture_mesh), World->Action. */
  EXPECT_EQ(total_for(ID_ME, ID_AC), 1);
  EXPECT_EQ(total_for(ID_ME, ID_ME), 1);
  EXPECT_EQ(total_for(ID_WO, ID_AC), 1);
  /* Action-slot runtime cache (IDWALK_CB_LOOPBACK) and embedded pointers MUST NOT be counted. */
  EXPECT_EQ(total_for(ID_AC, ID_ME), 0);
  EXPECT_EQ(total_for(ID_AC, ID_WO), 0);
  EXPECT_EQ(total_for(ID_AC, ID_NT), 0);
  EXPECT_EQ(total_for(ID_WO, ID_NT), 0);
  /* Unrelated Main IDs are never counted. */
  for (const AngeloStageIdLinkCount &row : per_id) {
    EXPECT_NE(row.owner, &unrelated_a->id);
    EXPECT_NE(row.owner, &unrelated_b->id);
  }

  /* Embedded / NO_MAIN / TEMP_MAIN IDs are refused cleanly. */
  Mesh *detached = mesh("TempMesh");
  detached->id.tag |= ID_TAG_TEMP_MAIN;
  EXPECT_FALSE(BKE_angelo_stage_persisted_link_counts(
      *bmain, &scene->id, {&scene->id, &detached->id}, totals, per_id, error));
  detached->id.tag &= ~ID_TAG_TEMP_MAIN;
  EXPECT_FALSE(BKE_angelo_stage_persisted_link_counts(
      *bmain, &scene->id, {&scene->id, &world->nodetree->id}, totals, per_id, error));
}

/* Detached-ID registry cleanup is tied to AngeloDetachedIDRegistration destruction under a mutex,
 * so even an off-main release unregisters every detached address cleanly without blocking later
 * reuse of that address. */
TEST_F(AngeloStageLinksTest, detached_id_registration_unregisters_on_off_main_destruction)
{
  Scene *scene = BKE_scene_add(bmain, "StageScene");
  Mesh *stage_mesh = mesh("StageMesh");
  Mesh *other_mesh = mesh("OtherDetachedMesh");
  hold(scene->id, "stage_mesh", &stage_mesh->id);

  auto registration = std::make_unique<AngeloDetachedIDRegistration>();
  AngeloDetachedIDRegistration active_other;
  registration->register_ids({&scene->id, &stage_mesh->id});
  active_other.register_ids({&other_mesh->id});

  EXPECT_TRUE(BKE_angelo_stage_is_detached(&scene->id));
  EXPECT_TRUE(BKE_angelo_stage_is_detached(&stage_mesh->id));
  EXPECT_TRUE(BKE_angelo_stage_is_detached(&other_mesh->id));

  Vector<AngeloStageLinkTotal> totals;
  Vector<AngeloStageIdLinkCount> per_id;
  std::string error;
  EXPECT_FALSE(BKE_angelo_stage_persisted_link_counts(
      *bmain, &scene->id, {&scene->id, &stage_mesh->id}, totals, per_id, error));
  EXPECT_NE(error.find("detached"), std::string::npos);

  /* Destroy the registration on a worker thread (off-main), simulating an off-main capsule drop. */
  bool worker_was_off_main = false;
  std::thread worker([&registration, &worker_was_off_main]() {
    worker_was_off_main = !BLI_thread_is_main();
    registration.reset();
  });
  worker.join();
  ASSERT_TRUE(worker_was_off_main);

  /* Addresses released off-main are unregistered; another active registration is untouched. */
  EXPECT_FALSE(BKE_angelo_stage_is_detached(&scene->id));
  EXPECT_FALSE(BKE_angelo_stage_is_detached(&stage_mesh->id));
  EXPECT_TRUE(BKE_angelo_stage_is_detached(&other_mesh->id));
  ASSERT_TRUE(BKE_angelo_stage_persisted_link_counts(
      *bmain, &scene->id, {&scene->id, &stage_mesh->id}, totals, per_id, error))
      << error;

  /* Explicit clear() on main thread is idempotent and leaves destruction a clean no-op. */
  active_other.clear();
  EXPECT_FALSE(BKE_angelo_stage_is_detached(&other_mesh->id));
}

/* Persisted link counts include active action, stashed tmpact, and NLA strip actions in Tweak
 * Mode while still ignoring Action-slot runtime loopback pointers. */
TEST_F(AngeloStageLinksTest, persisted_link_counts_counts_nla_tweakmode_action_tmpact_and_strips)
{
  Scene *scene = BKE_scene_add(bmain, "StageScene");
  Mesh *src_mesh = mesh("SrcMesh");
  Key *src_key = BKE_key_add(bmain, &src_mesh->id);
  src_mesh->key = src_key;
  hold(scene->id, "src_mesh", &src_mesh->id);

  animrig::Action *act_strip = BKE_id_new<animrig::Action>(bmain, "StripAct");
  animrig::Slot &strip_slot = act_strip->slot_add_for_id(src_key->id);
  animrig::Action *act_tmp = BKE_id_new<animrig::Action>(bmain, "TmpAct");
  animrig::Slot &tmp_slot = act_tmp->slot_add_for_id(src_key->id);

  AnimData *adt = BKE_animdata_ensure_id(&src_key->id);
  ASSERT_NE(adt, nullptr);
  ASSERT_EQ(animrig::assign_action_and_slot(act_tmp, &tmp_slot, src_key->id),
            animrig::ActionSlotAssignmentResult::OK);

  NlaTrack *track0 = BKE_nlatrack_new_tail(&adt->nla_tracks, false);
  NlaStrip *strip0 = BKE_nlastrip_new_for_slot(act_strip, strip_slot.handle, src_key->id);
  ASSERT_NE(track0, nullptr);
  ASSERT_NE(strip0, nullptr);
  ASSERT_TRUE(BKE_nlatrack_add_strip(track0, strip0, false));

  NlaTrack *track1 = BKE_nlatrack_new_tail(&adt->nla_tracks, false);
  NlaStrip *strip1 = BKE_nlastrip_new_for_slot(act_strip, strip_slot.handle, src_key->id);
  ASSERT_NE(track1, nullptr);
  ASSERT_NE(strip1, nullptr);
  ASSERT_TRUE(BKE_nlatrack_add_strip(track1, strip1, false));

  BKE_nlatrack_set_active(&adt->nla_tracks, track0);
  BKE_nlastrip_set_active(adt, strip0);
  ASSERT_TRUE(BKE_nla_tweakmode_enter({src_key->id, *adt}));
  ASSERT_TRUE((adt->flag & ADT_NLA_EDIT_ON) != 0);
  ASSERT_EQ(adt->action, static_cast<bAction *>(act_strip));
  ASSERT_EQ(adt->tmpact, static_cast<bAction *>(act_tmp));

  /* Populate clean Action-slot cache so loopbacks exist if not filtered. */
  ASSERT_TRUE(strip_slot.users(*bmain).contains(&src_key->id));
  ASSERT_FALSE(bmain->is_action_slot_to_id_map_dirty);

  Vector<AngeloStageLinkTotal> totals;
  Vector<AngeloStageIdLinkCount> per_id;
  std::string error;
  ASSERT_TRUE(BKE_angelo_stage_persisted_link_counts(
      *bmain,
      &scene->id,
      {&scene->id, &src_mesh->id, &src_key->id, &act_strip->id, &act_tmp->id},
      totals,
      per_id,
      error))
      << error;

  auto total_for = [&](const short owner_code, const short target_code) -> int64_t {
    for (const AngeloStageLinkTotal &row : totals) {
      if (row.owner_type == owner_code && row.target_type == target_code) {
        return row.count;
      }
    }
    return 0;
  };
  /* adt->action (1) + adt->tmpact (1) + strip0->act (1) + strip1->act (1) = 4. */
  EXPECT_EQ(total_for(ID_KE, ID_AC), 4);
  EXPECT_EQ(total_for(ID_AC, ID_KE), 0);

  /* Exiting tweak mode restores tmpact into adt->action and clears tmpact -> 3 KEY:ACTION links. */
  BKE_nla_tweakmode_exit({src_key->id, *adt});
  ASSERT_EQ(adt->action, static_cast<bAction *>(act_tmp));
  ASSERT_EQ(adt->tmpact, nullptr);
  ASSERT_TRUE(BKE_angelo_stage_persisted_link_counts(
      *bmain,
      &scene->id,
      {&scene->id, &src_mesh->id, &src_key->id, &act_strip->id, &act_tmp->id},
      totals,
      per_id,
      error))
      << error;
  EXPECT_EQ(total_for(ID_KE, ID_AC), 3);
}

}  // namespace blender::bke::tests
