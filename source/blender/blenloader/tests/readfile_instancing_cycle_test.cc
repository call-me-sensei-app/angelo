/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Angelo: no dependency cycle among collections survives reading a file or a remap. The collection
 * API refuses one (bl_collection_instancing_cycles.py), but a file saved before that check, or
 * written by other software, can hold one, and evaluating it recursed without end (the process
 * stopped in the dependency graph builder). Reading breaks every cycle
 * (#BKE_main_collections_instancing_cycles_fix, users not yet counted), and the remap's own call
 * accounts for the users of the links it breaks. The cycles here are built through raw pointers:
 * no API makes one any more.
 */

#include <chrono>
#include <filesystem>
#include <string>
#include <thread>

#include "DNA_collection_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_tempfile.hh"

#include "BKE_collection.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"

#include "BLO_readfile.hh"
#include "BLO_writefile.hh"

#include "blendfile_loading_base_test.h"

namespace blender {
namespace {

class ReadfileInstancingCycleTest : public BlendfileLoadingBaseTest {
 protected:
  Main *main_ = nullptr;
  std::filesystem::path directory_;

  void SetUp() override
  {
    char temporary[FILE_MAX];
    BLI_temp_directory_path_get(temporary, sizeof(temporary));
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    directory_ = std::filesystem::path(temporary) /
                 ("blender_instancing_cycle_test_" + std::to_string(nonce));
    std::filesystem::create_directories(directory_);
    main_ = BKE_main_new();
  }

  void TearDown() override
  {
    BKE_main_free(main_);
    std::error_code ignored;
    std::filesystem::remove_all(directory_, ignored);
    BlendfileLoadingBaseTest::TearDown();
  }

  /** An empty instancing `instanced`, in `holder`. Links counted as the API counts them. */
  Object *instancer(const char *name, Collection *holder, Collection *instanced)
  {
    Object *ob = BKE_object_add_only_object(main_, OB_EMPTY, name);
    BKE_collection_object_add_notest(main_, holder, ob);
    ob->instance_collection = instanced;
    ob->transflag |= OB_DUPLICOLLECTION;
    id_us_plus(&instanced->id);
    return ob;
  }

  /** Scene > A > (EA instancing B); B > (EB instancing A): A shows B shows A. */
  void make_cycle(Collection **r_a, Collection **r_b)
  {
    Scene *scene = BKE_scene_add(main_, "Scene");
    Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
    Collection *b = BKE_collection_add(main_, nullptr, "B");
    instancer("EA", a, b);
    instancer("EB", b, a);
    *r_a = a;
    *r_b = b;
  }

  static int links_of(const Collection *collection, const Object *ob)
  {
    int links = 0;
    for (const CollectionObject &cob : collection->gobject) {
      links += (cob.ob == ob);
    }
    return links;
  }

  static bool any_instance_cleared(Main *bmain)
  {
    int cleared = 0;
    for (Object &ob : bmain->objects) {
      cleared += (ob.instance_collection == nullptr);
    }
    return cleared == 1;
  }
};

TEST_F(ReadfileInstancingCycleTest, reading_a_file_breaks_an_instancing_cycle)
{
  Collection *a, *b;
  make_cycle(&a, &b);
  const std::string path = (directory_ / "cycle.blend").string();
  BlendFileWriteParams params{};
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  ASSERT_TRUE(BLO_write_file(main_, path.c_str(), 0, &params, &reports));
  BKE_reports_free(&reports);

  BlendFileReadReport read_reports = {};
  BlendFileData *bfd = BLO_read_from_file(path.c_str(), BLO_READ_SKIP_NONE, &read_reports);
  ASSERT_NE(bfd, nullptr);
  EXPECT_TRUE(any_instance_cleared(bfd->main)); /* Exactly one link of the two went. */
  for (Collection &collection : bfd->main->collections) {
    EXPECT_FALSE(BKE_collection_cycle_find(&collection, nullptr)) << collection.id.name;
  }
  BLO_blendfiledata_free(bfd);
}

TEST_F(ReadfileInstancingCycleTest, a_repair_keeps_a_detached_kit_through_the_next_save)
{
  /* Review r11 SHOULD 5. Two collections outside every scene, each instancing the other, keep each
   * other alive. Reading the file breaks one link; the collection it pointed at had no other user
   * and the next save dropped it. Both survive a second save. */
  BKE_scene_add(main_, "Scene");
  Collection *c = BKE_collection_add(main_, nullptr, "C");
  Collection *d = BKE_collection_add(main_, nullptr, "D");
  instancer("EC", c, d);
  instancer("ED", d, c);
  const std::string first = (directory_ / "detached.blend").string();
  const std::string second = (directory_ / "detached-again.blend").string();
  BlendFileWriteParams params{};
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  ASSERT_TRUE(BLO_write_file(main_, first.c_str(), 0, &params, &reports));
  BlendFileReadReport read_reports = {};
  BlendFileData *bfd = BLO_read_from_file(first.c_str(), BLO_READ_SKIP_NONE, &read_reports);
  ASSERT_NE(bfd, nullptr);
  EXPECT_TRUE(any_instance_cleared(bfd->main));
  ASSERT_TRUE(BLO_write_file(bfd->main, second.c_str(), 0, &params, &reports));
  BLO_blendfiledata_free(bfd);
  BKE_reports_free(&reports);

  BlendFileReadReport again_reports = {};
  BlendFileData *again = BLO_read_from_file(second.c_str(), BLO_READ_SKIP_NONE, &again_reports);
  ASSERT_NE(again, nullptr);
  int kept = 0;
  for (Collection &collection : again->main->collections) {
    const std::string name = collection.id.name + 2;
    kept += (name == "C" || name == "D");
  }
  EXPECT_EQ(kept, 2);
  BLO_blendfiledata_free(again);
}

TEST_F(ReadfileInstancingCycleTest, a_counted_repair_releases_the_users_of_the_links_it_breaks)
{
  Collection *a, *b;
  make_cycle(&a, &b);
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 1);
  EXPECT_TRUE(any_instance_cleared(main_));
  /* What the repair left equals a full recount. */
  const int a_users = a->id.us, b_users = b->id.us;
  BKE_main_id_refcount_recompute(main_, false);
  EXPECT_EQ(a->id.us, a_users);
  EXPECT_EQ(b->id.us, b_users);
  /* Nothing left to break. */
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 0);
}

TEST_F(ReadfileInstancingCycleTest, a_child_link_closing_a_cycle_is_removed_with_its_user)
{
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  instancer("EA", a, kit);
  /* Kit > A as a raw child link (the API refuses it): A shows Kit, which holds A. */
  CollectionChild *child = MEM_new<CollectionChild>(__func__);
  child->collection = a;
  BLI_addtail(&kit->children, child);
  id_us_plus(&a->id);
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 1);
  const int a_users = a->id.us, kit_users = kit->id.us;
  BKE_main_id_refcount_recompute(main_, false);
  EXPECT_EQ(a->id.us, a_users);
  EXPECT_EQ(kit->id.us, kit_users);
}

TEST_F(ReadfileInstancingCycleTest, shared_and_nested_kits_are_left_alone)
{
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *b = BKE_collection_add(main_, scene->master_collection, "B");
  Collection *leaf = BKE_collection_add(main_, nullptr, "Leaf");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  instancer("LeafInKit", kit, leaf);
  instancer("KitInA", a, kit);
  instancer("KitInB", b, kit);
  instancer("BInA", a, b);
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 0);
  for (Object &ob : main_->objects) {
    EXPECT_NE(ob.instance_collection, nullptr) << ob.id.name;
  }
}

TEST_F(ReadfileInstancingCycleTest, a_repair_before_the_object_lists_are_cleaned_unlinks_by_the_list)
{
  /* A remap repairs cycles before #BKE_collections_object_remove_invalids, so the owner's object
   * map may not exist yet (after a file read) and its list may hold the object twice (a batch
   * remap of two members onto one object), tagged dirty. The repair must neither build nor trust
   * that map (it asserted, and a duplicate left the cycle in place for ever), and must always
   * progress. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  Object *ob = instancer("Self", a, kit); /* Held by A, instancing Kit... */
  for (int i = 0; i < 2; i++) {           /* ...and in Kit twice: Kit shows itself. */
    CollectionObject *cob = MEM_new<CollectionObject>(__func__);
    cob->ob = ob;
    BLI_addtail(&kit->gobject, cob);
    id_us_plus(&ob->id);
  }
  MEM_delete(kit->runtime->gobject_hash);
  kit->runtime->gobject_hash = nullptr;
  kit->runtime->tag |= COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
  const CollectionLinks changed = {{&kit->id, &ob->id}}; /* The remap put it into Kit. */
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true, &changed), 1);
  EXPECT_EQ(links_of(kit, ob), 0); /* Both links went, by the list. */
  EXPECT_EQ(links_of(a, ob), 1);
  EXPECT_EQ(ob->instance_collection, kit); /* Valid where it still is. */
  BKE_collections_object_remove_invalids(main_, CollectionRepairUsers::GiveBack);
  const int users = ob->id.us;
  BKE_main_id_refcount_recompute(main_, false);
  EXPECT_EQ(ob->id.us, users);
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 0);
}

static bool any_cycle(Main *bmain)
{
  for (Collection &collection : bmain->collections) {
    if (BKE_collection_cycle_find(&collection, nullptr)) {
      return true;
    }
  }
  return false;
}

static bool has_child(const Collection *parent, const Collection *child)
{
  for (const CollectionChild &link : parent->children) {
    if (link.collection == child) {
      return true;
    }
  }
  return false;
}

TEST_F(ReadfileInstancingCycleTest, a_mixed_remap_repairs_without_walking_stale_parents)
{
  /* Review r10 MUST 1. A > B > C as child links; a plain object in B; an empty instancing B in
   * Home. One batch remaps A to C and the plain object to the empty: B's runtime parent becomes C
   * while C still lists B as its parent, and the object remap closes B > (empty instancing B). The
   * repair unlinks the empty from B (Home holds it too); freeing caches up the stale parents
   * recursed without end. It must end, leave no cycle and keep the empty in Home. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *b = BKE_collection_add(main_, a, "B");
  Collection *c = BKE_collection_add(main_, b, "C");
  Collection *home = BKE_collection_add(main_, scene->master_collection, "Home");
  Object *plain = BKE_object_add_only_object(main_, OB_EMPTY, "Plain");
  BKE_collection_object_add_notest(main_, b, plain);
  Object *empty = instancer("Empty", home, b);
  BKE_main_collections_parent_relations_rebuild(main_, CollectionRepairUsers::Keep);
  bke::id::IDRemapper remapper;
  remapper.add(&a->id, &c->id);
  remapper.add(&plain->id, &empty->id);
  BKE_libblock_remap_multiple(main_, remapper, 0);
  EXPECT_FALSE(any_cycle(main_));
  EXPECT_EQ(links_of(home, empty), 1);
  EXPECT_EQ(empty->instance_collection, b); /* Valid in Home. */
}

TEST_F(ReadfileInstancingCycleTest, a_batch_repair_removes_a_link_it_rewrote_never_a_kits_own)
{
  /* Review r10 MUST 3. A > Old; Kit > Leaf (the kit's own link); an empty in Leaf instancing A.
   * One batch remaps Old to Kit (closing A > Kit > Leaf > empty > A) and, elsewhere, OtherOld to
   * Leaf. Leaf and Kit are both new targets, but only A > Kit was rewritten: it goes, and the
   * kit's own Kit > Leaf stays. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *old = BKE_collection_add(main_, a, "Old");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  Collection *leaf = BKE_collection_add(main_, kit, "Leaf");
  instancer("Back", leaf, a);
  Collection *elsewhere = BKE_collection_add(main_, scene->master_collection, "Elsewhere");
  Collection *other_old = BKE_collection_add(main_, elsewhere, "OtherOld");
  id_us_plus(&kit->id); /* Kit is kept by a fake user, as a kit is. */
  BKE_main_collections_parent_relations_rebuild(main_, CollectionRepairUsers::Keep);
  bke::id::IDRemapper remapper;
  remapper.add(&old->id, &kit->id);
  remapper.add(&other_old->id, &leaf->id);
  BKE_libblock_remap_multiple(main_, remapper, 0);
  EXPECT_FALSE(any_cycle(main_));
  EXPECT_TRUE(has_child(kit, leaf)) << "the kit's own link survives";
  EXPECT_FALSE(has_child(a, kit)) << "the link the remap made goes";
}

TEST_F(ReadfileInstancingCycleTest, a_remapped_runtime_parent_is_no_rewritten_link)
{
  /* Review r11 SHOULD 1. The batch above, with Kit also a child of OtherOld. Remapping OtherOld
   * to Leaf rewrites Kit's runtime parent pointer, a loop-back field that is no link of the graph;
   * read as a rewritten Kit > Leaf it made the repair delete the kit's own child. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *old = BKE_collection_add(main_, a, "Old");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  Collection *leaf = BKE_collection_add(main_, kit, "Leaf");
  instancer("Back", leaf, a);
  Collection *elsewhere = BKE_collection_add(main_, scene->master_collection, "Elsewhere");
  Collection *other_old = BKE_collection_add(main_, elsewhere, "OtherOld");
  BKE_collection_child_add(main_, other_old, kit);
  BKE_main_collections_parent_relations_rebuild(main_, CollectionRepairUsers::Keep);
  ASSERT_FALSE(any_cycle(main_));
  bke::id::IDRemapper remapper;
  remapper.add(&old->id, &kit->id);
  remapper.add(&other_old->id, &leaf->id);
  BKE_libblock_remap_multiple(main_, remapper, 0);
  EXPECT_FALSE(any_cycle(main_));
  EXPECT_TRUE(has_child(kit, leaf)) << "the kit's own link survives";
  EXPECT_FALSE(has_child(a, kit)) << "the link the remap made goes";
}

TEST_F(ReadfileInstancingCycleTest, a_move_into_an_importers_collection_lands_in_its_editable_parent)
{
  /* Review r12 MUST 2. A collection with an importer takes no objects itself: an add goes to its
   * nearest editable parent. The move must count that as done (the object leaves its source, and
   * with no source given, every other collection), never as a cycle refusal. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *parent = BKE_collection_add(main_, scene->master_collection, "Parent");
  Collection *imported = BKE_collection_add(main_, parent, "Imported");
  BKE_collection_importer_add(imported, "IO_FH_obj");
  Collection *source = BKE_collection_add(main_, scene->master_collection, "Source");
  Object *plain = BKE_object_add_only_object(main_, OB_EMPTY, "Plain");
  BKE_collection_object_add_notest(main_, source, plain);
  BKE_main_collections_parent_relations_rebuild(main_, CollectionRepairUsers::Keep);
  BKE_collection_object_move(main_, scene, imported, source, plain);
  EXPECT_EQ(links_of(parent, plain), 1);
  EXPECT_EQ(links_of(source, plain), 0);
  Object *other = BKE_object_add_only_object(main_, OB_EMPTY, "Other");
  BKE_collection_object_add_notest(main_, source, other);
  BKE_collection_object_move(main_, scene, imported, nullptr, other);
  EXPECT_EQ(links_of(parent, other), 1);
  EXPECT_EQ(links_of(source, other), 0);
}

TEST_F(ReadfileInstancingCycleTest, an_object_only_relink_is_repaired)
{
  /* Review r10 MUST 2. An empty in A instancing Leaf, relinked by itself from Leaf to A
   * (#BKE_libblock_relink_ex on the object alone): the object branch of the relink scheduled no
   * repair, and the self-cycle reached the depsgraph builder. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *a = BKE_collection_add(main_, scene->master_collection, "A");
  Collection *leaf = BKE_collection_add(main_, scene->master_collection, "Leaf");
  Object *empty = instancer("Empty", a, leaf);
  BKE_main_collections_parent_relations_rebuild(main_, CollectionRepairUsers::Keep);
  BKE_libblock_relink_ex(main_, empty, leaf, a, 0);
  EXPECT_FALSE(any_cycle(main_));
  EXPECT_EQ(empty->instance_collection, nullptr);
  EXPECT_EQ(links_of(a, empty), 1); /* It keeps its place. */
}

TEST_F(ReadfileInstancingCycleTest, a_repair_marks_what_it_changed_for_memfile_undo)
{
  /* Review r10 MUST 4. Memfile undo reuses an ID whose stored chunks match unless it was marked
   * changed in place: a repair's cleared instance pointer and removed links must be marked, or a
   * partial undo could keep them. A scene's own collection is stored in its scene. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *b = BKE_collection_add(main_, nullptr, "B");
  Object *in_master = instancer("InMaster", scene->master_collection, b);
  Object *back = BKE_object_add_only_object(main_, OB_EMPTY, "Back");
  BKE_collection_object_add_notest(main_, b, back);
  back->instance_collection = scene->master_collection; /* Raw: no API makes a cycle any more. */
  id_us_plus(&scene->master_collection->id);
  Collection *child_owner = BKE_collection_add(main_, scene->master_collection, "Owner");
  Collection *child = BKE_collection_add(main_, child_owner, "Child");
  CollectionChild *back_link = MEM_new<CollectionChild>(__func__); /* Child > Owner: a cycle. */
  back_link->collection = child_owner;
  BLI_addtail(&child->children, back_link);
  id_us_plus(&child_owner->id);
  main_->angelo_memfile_undo_recording = true;
  main_->angelo_memfile_undo_reread_session_uids.clear();
  EXPECT_EQ(BKE_main_collections_instancing_cycles_fix(main_, true), 2);
  EXPECT_FALSE(any_cycle(main_));
  const Set<uint> &marked = main_->angelo_memfile_undo_reread_session_uids;
  const bool instance_marked = (back->instance_collection == nullptr &&
                                marked.contains(back->id.session_uid)) ||
                               (in_master->instance_collection == nullptr &&
                                marked.contains(in_master->id.session_uid));
  EXPECT_TRUE(instance_marked) << "the object whose instance collection was cleared";
  EXPECT_TRUE(marked.contains(child->id.session_uid) ||
              marked.contains(child_owner->id.session_uid))
      << "the collection that lost a child link";
}

TEST_F(ReadfileInstancingCycleTest, a_check_off_the_main_thread_never_touches_the_cache)
{
  /* An icon preview's worker adds an instancer to its own scene: the check walks without the
   * main thread's cached lists and without the collections' object maps (built lazily,
   * unsynchronised), and leaves both as they were. */
  Scene *scene = BKE_scene_add(main_, "Scene");
  Collection *target = BKE_collection_add(main_, scene->master_collection, "Target");
  Collection *kit = BKE_collection_add(main_, nullptr, "Kit");
  instancer("Inner", kit, target);
  Object *outer = BKE_object_add_only_object(main_, OB_EMPTY, "Outer");
  outer->instance_collection = kit;
  Object *in_target = BKE_object_add_only_object(main_, OB_EMPTY, "In");
  BKE_collection_object_add_notest(main_, target, in_target);
  for (Collection *collection : {kit, target}) {
    collection->runtime->shown_generation = 0;
    MEM_delete(collection->runtime->gobject_hash); /* No object map yet, as after a file read. */
    collection->runtime->gobject_hash = nullptr;
  }
  bool shows = false, outer_cyclic = true, in_cyclic = false;
  std::thread worker([&]() {
    shows = BKE_collection_shows(kit, target);
    outer_cyclic = BKE_object_instance_collection_cycle_check(outer, kit);
    in_cyclic = BKE_object_instance_collection_cycle_check(in_target, kit);
  });
  worker.join();
  EXPECT_TRUE(shows);
  EXPECT_FALSE(outer_cyclic); /* `outer` is in no collection. */
  EXPECT_TRUE(in_cyclic);     /* `kit` shows `target`, which holds it. */
  for (Collection *collection : {kit, target}) {
    EXPECT_EQ(collection->runtime->shown_generation, 0) << collection->id.name;
    EXPECT_TRUE(collection->runtime->shown.is_empty()) << collection->id.name;
    EXPECT_EQ(collection->runtime->gobject_hash, nullptr) << collection->id.name;
  }
  /* On the main thread the same check fills them. */
  EXPECT_TRUE(BKE_collection_shows(kit, target));
  EXPECT_NE(kit->runtime->shown_generation, 0);
  EXPECT_TRUE(BKE_object_instance_collection_cycle_check(in_target, kit));
}

}  // namespace
}  // namespace blender
