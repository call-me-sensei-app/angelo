/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Remapping an object inside a collection keeps the collection's object list and its object map honest
 * (collection.cc, #collection_gobject_hash_update_object): a remap that leaves the list holding the same object twice
 * tags the list dirty, so the remap's clean-up (#BKE_collections_object_remove_invalids) drops the duplicate; a remap
 * that leaves every entry distinct keeps the list clean and the map pointing at the new object.
 *
 * Upstream d3c650aa17d (GHash -> Map) inverted the duplicate test: `Map::add` returns false for a key already present,
 * `BLI_ghash_ensure_p` returned true. A duplicate then went untagged (the list kept the object twice, the map lost an
 * entry) and every distinct remap was tagged instead.
 */

#include "testing/testing.h"

#include "DNA_collection_types.h"
#include "DNA_object_types.h"

#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"

#include "BLI_listbase.hh"

namespace blender::bke::tests {

namespace {

class LibRemapCollectionTest : public BlenderGTestBase {};

/** A collection holding objects `a` and `b`, with its object map built; `outside` is in no collection. */
struct TwoObjectCollection {
  Main *bmain;
  Collection *collection;
  Object *a, *b, *outside;

  TwoObjectCollection()
  {
    bmain = BKE_main_new();
    G.main = bmain;
    collection = BKE_collection_add(bmain, nullptr, "Collection");
    a = BKE_object_add_only_object(bmain, OB_EMPTY, "A");
    b = BKE_object_add_only_object(bmain, OB_EMPTY, "B");
    outside = BKE_object_add_only_object(bmain, OB_EMPTY, "Outside");
    /* Adding builds the object map, so remapping updates it entry by entry. */
    EXPECT_TRUE(BKE_collection_object_add(bmain, collection, a));
    EXPECT_TRUE(BKE_collection_object_add(bmain, collection, b));
    entry_a = entry_of(a);
    entry_b = entry_of(b);
  }

  CollectionObject *entry_a = nullptr, *entry_b = nullptr;

  CollectionObject *entry_of(const Object *ob) const
  {
    for (CollectionObject &cob : collection->gobject) {
      if (cob.ob == ob) {
        return &cob;
      }
    }
    return nullptr;
  }

  /** The entry the object map holds for `ob` (a missing map fails the test, never crashes it). */
  CollectionObject *mapped(const Object *ob) const
  {
    const CollectionObjectMap *map = collection->runtime->gobject_hash;
    EXPECT_NE(map, nullptr) << "the collection has no object map";
    return map ? map->lookup_default(ob, nullptr) : nullptr;
  }

  ~TwoObjectCollection()
  {
    BKE_main_free(bmain);
    G.main = nullptr;
  }

  bool dirty() const
  {
    return collection->runtime->tag & COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
  }

  int count(const Object *ob) const
  {
    int n = 0;
    for (const CollectionObject &cob : collection->gobject) {
      n += cob.ob == ob;
    }
    return n;
  }

  /** Remaps without the clean-up, so the state the remap itself leaves can be read. */
  void remap_raw(Object *from, Object *to)
  {
    id::IDRemapper mappings;
    mappings.add(&from->id, &to->id);
    BKE_libblock_remap_multiple_raw(bmain, mappings, 0);
  }
};

}  // namespace

TEST_F(LibRemapCollectionTest, remap_onto_an_object_already_in_the_collection_tags_the_list_dirty)
{
  TwoObjectCollection scene;
  scene.remap_raw(scene.a, scene.b);

  EXPECT_EQ(scene.count(scene.b), 2);
  EXPECT_TRUE(scene.dirty());
  /* The map keeps the entry it already had for B. */
  EXPECT_EQ(scene.mapped(scene.b), scene.entry_b);

  BKE_collections_object_remove_invalids(scene.bmain, CollectionRepairUsers::Keep);

  EXPECT_FALSE(scene.dirty());
  EXPECT_EQ(scene.collection->gobject.count(), 1);
  EXPECT_EQ(scene.count(scene.b), 1);
  /* The repair keeps the first entry in list order (A's, now pointing at B, with its own settings) and the rebuilt
   * map points at it. */
  EXPECT_EQ(scene.collection->gobject.first(), scene.entry_a);
  EXPECT_EQ(scene.mapped(scene.b), scene.entry_a);
  EXPECT_TRUE(BKE_collection_has_object(scene.collection, scene.b));
  EXPECT_FALSE(BKE_collection_has_object(scene.collection, scene.a));
}

TEST_F(LibRemapCollectionTest, remap_onto_an_object_outside_the_collection_keeps_the_list_clean)
{
  TwoObjectCollection scene;
  scene.remap_raw(scene.a, scene.outside);

  EXPECT_FALSE(scene.dirty());
  EXPECT_EQ(scene.collection->gobject.count(), 2);
  EXPECT_EQ(scene.mapped(scene.outside), scene.entry_a);
  EXPECT_EQ(scene.mapped(scene.b), scene.entry_b);
  EXPECT_TRUE(BKE_collection_has_object(scene.collection, scene.outside));
  EXPECT_TRUE(BKE_collection_has_object(scene.collection, scene.b));
  EXPECT_FALSE(BKE_collection_has_object(scene.collection, scene.a));
}

TEST_F(LibRemapCollectionTest, full_remap_onto_an_object_already_in_the_collection_leaves_it_once)
{
  TwoObjectCollection scene;
  BKE_libblock_remap(scene.bmain, scene.a, scene.b, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_FALSE(scene.dirty());
  EXPECT_EQ(scene.collection->gobject.count(), 1);
  EXPECT_EQ(scene.count(scene.b), 1);
  EXPECT_TRUE(BKE_collection_has_object(scene.collection, scene.b));
  EXPECT_FALSE(BKE_collection_has_object(scene.collection, scene.a));
}

}  // namespace blender::bke::tests
