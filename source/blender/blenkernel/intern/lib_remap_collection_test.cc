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

#include <atomic>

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

namespace {

struct ScopedBakeDrainHooks {
  using DrainFn = void (*)(Main *, const ID &, id::BakeInputEdit, void *);

  static ScopedBakeDrainHooks *active;

  const ID *held = nullptr;
  DrainFn on_drain = nullptr;
  void *user_data = nullptr;
  const id::BakeInputHooks *previous = nullptr;

  static void noop_tag(Main * /*bmain*/, const ID & /*id*/) {}
  static void noop_tag_rename(Main * /*bmain*/, const ID & /*id*/) {}
  static bool holds_id(Main * /*bmain*/, const ID &id)
  {
    return active != nullptr && active->held == &id;
  }
  static bool before_id_edit(Main *bmain, const ID &id, const id::BakeInputEdit edit)
  {
    if (active != nullptr && active->on_drain != nullptr) {
      active->on_drain(bmain, id, edit, active->user_data);
    }
    return true;
  }
  static bool noop_before_export(id::BakeExportIDs /*visit*/,
                                 const Main * /*bmain*/,
                                 ReportList * /*reports*/)
  {
    return true;
  }
  static void noop_before_layer_edit(const ViewLayer & /*layer*/, id::BakeInputEdit /*edit*/) {}
  static void noop_after_main_replacement(const Main & /*bmain*/) {}

  static constexpr id::BakeInputHooks hooks = {
      noop_tag,
      noop_tag_rename,
      holds_id,
      before_id_edit,
      noop_before_export,
      noop_before_layer_edit,
      noop_after_main_replacement,
  };

  ScopedBakeDrainHooks(const ID *held_id, DrainFn drain_fn, void *data)
      : held(held_id), on_drain(drain_fn), user_data(data)
  {
    active = this;
    previous = id::bake_input_hooks.exchange(&hooks, std::memory_order_acq_rel);
  }

  ~ScopedBakeDrainHooks()
  {
    id::bake_input_hooks.store(previous, std::memory_order_release);
    active = nullptr;
  }
};

ScopedBakeDrainHooks *ScopedBakeDrainHooks::active = nullptr;

}  // namespace

TEST_F(LibRemapCollectionTest, bake_drain_runs_before_remap_rewrites_held_id)
{
  TwoObjectCollection scene;
  struct State {
    TwoObjectCollection *scene;
    int calls = 0;
    bool had_old_before_remap = false;
    bool had_new_before_remap = false;
    id::BakeInputEdit edit = id::BakeInputEdit::Remove;
  } state{&scene};

  ScopedBakeDrainHooks guard(
      &scene.a->id,
      [](Main * /*bmain*/, const ID &id, const id::BakeInputEdit edit, void *data) {
        State *s = static_cast<State *>(data);
        s->calls++;
        s->edit = edit;
        EXPECT_EQ(&id, &s->scene->a->id);
        s->had_old_before_remap = BKE_collection_has_object(s->scene->collection, s->scene->a);
        s->had_new_before_remap = BKE_collection_has_object(s->scene->collection,
                                                            s->scene->outside);
      },
      &state);

  BKE_libblock_remap(scene.bmain, scene.a, scene.outside, ID_REMAP_SKIP_INDIRECT_USAGE);

  EXPECT_EQ(state.calls, 1);
  EXPECT_EQ(state.edit, id::BakeInputEdit::Remap);
  EXPECT_TRUE(state.had_old_before_remap);
  EXPECT_FALSE(state.had_new_before_remap);
  EXPECT_TRUE(BKE_collection_has_object(scene.collection, scene.outside));
  EXPECT_FALSE(BKE_collection_has_object(scene.collection, scene.a));
}

TEST_F(LibRemapCollectionTest,
       nested_teardown_remap_during_bake_drain_does_not_poison_outer_cycle_repair)
{
  /* Test both collection creation orders: BKE_main_collections_instancing_cycles_fix picks the
   * last edge on the cycle present in remap_changed_links(). If remap_changed_links_clear() ran
   * before the bake drain, the nested teardown remap (b_old -> b, rewriting inst_a -> b) would
   * stay in remap_changed_links() and cause at least one orientation to cut inst_a instead of
   * inst_b (the link rewritten by the outer remap a_old -> a). */
  for (const bool reverse_creation : {false, true}) {
    Main *bmain = BKE_main_new();
    G.main = bmain;
    Collection *a = nullptr;
    Collection *b = nullptr;
    if (reverse_creation) {
      b = BKE_collection_add(bmain, nullptr, "B");
      a = BKE_collection_add(bmain, nullptr, "A");
    }
    else {
      a = BKE_collection_add(bmain, nullptr, "A");
      b = BKE_collection_add(bmain, nullptr, "B");
    }
    Collection *a_old = BKE_collection_add(bmain, nullptr, "A_Old");
    Collection *b_old = BKE_collection_add(bmain, nullptr, "B_Old");

    Object *inst_a = BKE_object_add_only_object(bmain, OB_EMPTY, "InstA");
    inst_a->transflag |= OB_DUPLICOLLECTION;
    inst_a->instance_collection = b_old;
    EXPECT_TRUE(BKE_collection_object_add(bmain, a, inst_a));

    Object *inst_b = BKE_object_add_only_object(bmain, OB_EMPTY, "InstB");
    inst_b->transflag |= OB_DUPLICOLLECTION;
    inst_b->instance_collection = a_old;
    EXPECT_TRUE(BKE_collection_object_add(bmain, b, inst_b));

    BKE_main_id_refcount_recompute(bmain, false);

    struct DrainState {
      Collection *b_old;
      Collection *b;
      Object *inst_b;
      Collection *a_old;
      int calls = 0;
      ScopedBakeDrainHooks *guard = nullptr;
    } state{b_old, b, inst_b, a_old};

    {
      ScopedBakeDrainHooks guard(
          &a_old->id,
          [](Main *drain_main, const ID & /*id*/, const id::BakeInputEdit edit, void *data) {
            DrainState *s = static_cast<DrainState *>(data);
            s->calls++;
            EXPECT_EQ(edit, id::BakeInputEdit::Remap);
            EXPECT_EQ(s->inst_b->instance_collection, s->a_old);
            /* Disarm before the nested teardown remap so it does not re-enter the drain hook. */
            s->guard->held = nullptr;
            BKE_libblock_remap(drain_main, s->b_old, s->b, ID_REMAP_SKIP_INDIRECT_USAGE);
          },
          &state);
      state.guard = &guard;

      BKE_libblock_remap(bmain, a_old, a, ID_REMAP_SKIP_INDIRECT_USAGE);
    }

    EXPECT_EQ(state.calls, 1) << "reverse_creation=" << reverse_creation;
    EXPECT_EQ(inst_b->instance_collection, nullptr) << "reverse_creation=" << reverse_creation;
    EXPECT_EQ(inst_a->instance_collection, b) << "reverse_creation=" << reverse_creation;

    const int a_users = a->id.us;
    const int b_users = b->id.us;
    BKE_main_id_refcount_recompute(bmain, false);
    EXPECT_EQ(a->id.us, a_users) << "reverse_creation=" << reverse_creation;
    EXPECT_EQ(b->id.us, b_users) << "reverse_creation=" << reverse_creation;

    BKE_main_free(bmain);
    G.main = nullptr;
  }
}

}  // namespace blender::bke::tests
