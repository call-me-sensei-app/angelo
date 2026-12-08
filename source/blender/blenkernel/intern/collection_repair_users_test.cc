/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * A collection repair that frees a link gives back the user that link held when the remap that
 * made it counted users (#CollectionRepairUsers): a duplicate object entry, a duplicate child
 * collection, a child that closes a cycle. After any remap every user count equals what
 * #BKE_main_id_refcount_recompute derives from the links that are left. A remap that skips user
 * counting, and the repair as file reading calls it, leave every count as it is. A remap that
 * links a collection under its own descendant is repaired instead of overflowing the stack in
 * #BKE_collection_cycle_find.
 */

#include <string>

#include "testing/testing.h"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"

#include "BLI_listbase.hh"
#include "BLI_map.hh"

namespace blender::bke::tests {

namespace {

class CollectionRepairUsersTest : public BlenderGTestBase {};

/**
 * Parent collection `parent` holds objects `a`, `b` and child collections `x`, `y`; `x` holds
 * child `z`. Counts are normalized to the links once set up.
 */
struct Fixture {
  Main *bmain;
  Collection *parent, *x, *y, *z;
  Object *a, *b;

  Fixture()
  {
    bmain = BKE_main_new();
    G.main = bmain;
    parent = BKE_collection_add(bmain, nullptr, "Parent");
    x = BKE_collection_add(bmain, parent, "X");
    y = BKE_collection_add(bmain, parent, "Y");
    z = BKE_collection_add(bmain, x, "Z");
    a = BKE_object_add_only_object(bmain, OB_EMPTY, "A");
    b = BKE_object_add_only_object(bmain, OB_EMPTY, "B");
    EXPECT_TRUE(BKE_collection_object_add(bmain, parent, a));
    EXPECT_TRUE(BKE_collection_object_add(bmain, parent, b));
    BKE_main_id_refcount_recompute(bmain, false);
  }

  ~Fixture()
  {
    BKE_main_free(bmain);
    G.main = nullptr;
  }

  Map<std::string, int> users() const
  {
    Map<std::string, int> result;
    for (const ID *id : {&parent->id, &x->id, &y->id, &z->id, &a->id, &b->id}) {
      result.add(id->name, id->us);
    }
    return result;
  }

  /** Every count equals what the remaining links give (recomputing changes nothing). */
  void expect_counts_match_links() const
  {
    const Map<std::string, int> held = users();
    BKE_main_id_refcount_recompute(bmain, false);
    expect_unchanged(held);
  }

  /** Every count is what it was in \a before. */
  void expect_unchanged(const Map<std::string, int> &before) const
  {
    const Map<std::string, int> now = users();
    for (const auto item : now.items()) {
      EXPECT_EQ(before.lookup(item.key), item.value) << item.key;
    }
  }

  static int count(const Collection *collection, const Object *ob)
  {
    int n = 0;
    for (const CollectionObject &cob : collection->gobject) {
      n += cob.ob == ob;
    }
    return n;
  }

  static int count(const Collection *collection, const Collection *child)
  {
    int n = 0;
    for (const CollectionChild &link : collection->children) {
      n += link.collection == child;
    }
    return n;
  }
};

}  // namespace

TEST_F(CollectionRepairUsersTest, object_remapped_onto_one_already_in_the_collection)
{
  Fixture f;
  const int b_users = f.b->id.us;
  BKE_libblock_remap(f.bmain, f.a, f.b, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.parent, f.b), 1);
  EXPECT_EQ(f.b->id.us, b_users);
  EXPECT_EQ(f.a->id.us, 0);
  f.expect_counts_match_links();
}

TEST_F(CollectionRepairUsersTest, child_remapped_onto_one_already_in_the_collection)
{
  Fixture f;
  const int y_users = f.y->id.us;
  BKE_libblock_remap(f.bmain, f.x, f.y, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.parent, f.y), 1);
  EXPECT_EQ(f.parent->children.count(), 1);
  EXPECT_EQ(f.y->id.us, y_users);
  f.expect_counts_match_links();
}

TEST_F(CollectionRepairUsersTest, child_remapped_into_a_cycle)
{
  Fixture f;
  /* X's child Z becomes Parent, which holds X: the repair breaks the cycle. */
  BKE_libblock_remap(f.bmain, f.z, f.parent, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.x, f.parent) + Fixture::count(f.parent, f.x), 1);
  f.expect_counts_match_links();
}

TEST_F(CollectionRepairUsersTest, child_remapped_into_a_cycle_under_a_scene)
{
  Fixture f;
  Scene *scene = BKE_scene_add(f.bmain, "Scene");
  ASSERT_TRUE(BKE_collection_child_add(f.bmain, scene->master_collection, f.parent));
  BKE_main_id_refcount_recompute(f.bmain, false);

  BKE_libblock_remap(f.bmain, f.z, f.parent, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.x, f.parent) + Fixture::count(f.parent, f.x), 1);
  EXPECT_EQ(Fixture::count(scene->master_collection, f.parent), 1);
  f.expect_counts_match_links();
}

TEST_F(CollectionRepairUsersTest, a_remap_that_skips_user_counting_leaves_every_count)
{
  Fixture f;
  const Map<std::string, int> before = f.users();
  BKE_libblock_remap(
      f.bmain, f.a, f.b, ID_REMAP_SKIP_INDIRECT_USAGE | ID_REMAP_SKIP_USER_REFCOUNT);
  BKE_libblock_remap(
      f.bmain, f.x, f.y, ID_REMAP_SKIP_INDIRECT_USAGE | ID_REMAP_SKIP_USER_REFCOUNT);

  EXPECT_EQ(Fixture::count(f.parent, f.b), 1);
  EXPECT_EQ(Fixture::count(f.parent, f.y), 1);
  f.expect_unchanged(before);
}

TEST_F(CollectionRepairUsersTest, repairs_as_file_reading_calls_them_leave_every_count)
{
  Fixture f;
  id::IDRemapper objects;
  objects.add(&f.a->id, &f.b->id);
  objects.add(&f.x->id, &f.y->id);
  BKE_libblock_remap_multiple_raw(f.bmain, objects, 0);
  const Map<std::string, int> before = f.users();

  BKE_main_collections_parent_relations_rebuild(f.bmain, CollectionRepairUsers::Keep);
  BKE_collections_object_remove_invalids(f.bmain, CollectionRepairUsers::Keep);

  EXPECT_EQ(Fixture::count(f.parent, f.b), 1);
  EXPECT_EQ(Fixture::count(f.parent, f.y), 1);
  f.expect_unchanged(before);
}

TEST_F(CollectionRepairUsersTest, relink_object_onto_one_already_in_the_collection)
{
  Fixture f;
  const int b_users = f.b->id.us;
  id::IDRemapper mappings;
  mappings.add(&f.a->id, &f.b->id);
  ID *owner = &f.parent->id;
  BKE_libblock_relink_multiple(
      f.bmain, Span<ID *>(&owner, 1), ID_REMAP_TYPE_REMAP, mappings, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.parent, f.b), 1);
  EXPECT_EQ(f.b->id.us, b_users);
  f.expect_counts_match_links();
}

TEST_F(CollectionRepairUsersTest, relink_child_onto_one_already_in_the_collection)
{
  Fixture f;
  const int y_users = f.y->id.us;
  id::IDRemapper mappings;
  mappings.add(&f.x->id, &f.y->id);
  ID *owner = &f.parent->id;
  BKE_libblock_relink_multiple(
      f.bmain, Span<ID *>(&owner, 1), ID_REMAP_TYPE_REMAP, mappings, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(Fixture::count(f.parent, f.y), 1);
  EXPECT_EQ(f.y->id.us, y_users);
  f.expect_counts_match_links();
}

/* A remap counts the users of IDs outside Main only when forced; the repair gives back under the
 * same rule, so the target's count is unchanged either way. */
TEST_F(CollectionRepairUsersTest, remap_onto_an_id_outside_main_counts_only_when_forced)
{
  for (const int flags : {0, int(ID_REMAP_FORCE_USER_REFCOUNT)}) {
    Fixture f;
    f.b->id.tag |= ID_TAG_NO_MAIN;
    const int b_users = f.b->id.us;
    BKE_libblock_remap(f.bmain, f.a, f.b, ID_REMAP_SKIP_INDIRECT_USAGE | flags);
    EXPECT_EQ(f.b->id.us, b_users) << "flags " << flags;
    f.b->id.tag &= ~ID_TAG_NO_MAIN;
    EXPECT_EQ(Fixture::count(f.parent, f.b), 1) << "flags " << flags;
  }
}

/* Parent holds X and Y, both holding Z, which holds an object instancing an unrelated collection:
 * no cycle, and a remap of X onto Y keeps Z under Y. */
TEST_F(CollectionRepairUsersTest, diamond_is_not_a_cycle)
{
  Fixture f;
  ASSERT_TRUE(BKE_collection_child_add(f.bmain, f.y, f.z));
  Collection *unrelated = BKE_collection_add(f.bmain, nullptr, "Unrelated");
  Object *instancer = BKE_object_add_only_object(f.bmain, OB_EMPTY, "Instancer");
  instancer->instance_collection = unrelated;
  instancer->transflag |= OB_DUPLICOLLECTION;
  ASSERT_TRUE(BKE_collection_object_add(f.bmain, f.z, instancer));
  BKE_main_id_refcount_recompute(f.bmain, false);

  EXPECT_FALSE(BKE_collection_cycle_find(f.parent, f.x));
  EXPECT_FALSE(BKE_collection_cycle_find(f.parent, f.y));
  EXPECT_FALSE(BKE_collection_cycle_find(f.x, f.z));
  /* From the diamond's top: the walk reaches Z through X and again through Y. */
  Collection *root = BKE_collection_add(f.bmain, nullptr, "Root");
  EXPECT_FALSE(BKE_collection_cycle_find(root, f.parent));
  /* A real cycle through the shared node: Z's object instances Unrelated. */
  EXPECT_TRUE(BKE_collection_cycle_find(unrelated, f.parent));

  BKE_libblock_remap(f.bmain, f.x, f.y, ID_REMAP_SKIP_INDIRECT_USAGE);
  EXPECT_EQ(Fixture::count(f.parent, f.y), 1);
  EXPECT_EQ(Fixture::count(f.y, f.z), 1);
  f.expect_counts_match_links();
}

}  // namespace blender::bke::tests
