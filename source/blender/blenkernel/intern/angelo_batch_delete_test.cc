/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: batch deletion clears the deleted IDs' notifiers in one pass after the remap
 * (#BKE_library_callback_free_notifier_references_set) and otherwise deletes exactly as before:
 * exactly the deleted IDs reach the batch callback, each once, cascades included (a mesh's shape
 * key, an object whose data can never be null); without the batch callback every one is cleared
 * one by one as before; and deleting in a batch leaves the same file as stock one-by-one deletion
 * (collections, parents, constraint targets, driver targets, metaball families). */

#include "testing/testing.h"

#include <algorithm>
#include <string>

#include "BLI_listbase.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_constraint_types.h"
#include "DNA_meta_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_anim_data.hh"
#include "BKE_collection.hh"
#include "BKE_constraint.h"
#include "BKE_fcurve.hh"
#include "BKE_fcurve_driver.h"
#include "BKE_key.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_mball.hh"
#include "BKE_mesh.h"
#include "BKE_object.hh"
#include "BKE_scene.hh"

#include "MEM_guardedalloc.h"

namespace blender::bke::tests {

namespace {

Vector<Set<const void *>> batch_calls;
Vector<const void *> single_calls;

void count_batch(const Set<const void *> &references)
{
  batch_calls.append(references);
}

void count_single(const void *reference)
{
  single_calls.append(reference);
}

/** A file with what deletion has to clean up after: objects in a collection, a child parented to a
 * doomed object, a constraint and a driver targeting one, and a metaball family. */
struct Scene_ {
  Main *bmain = nullptr;
  Collection *collection = nullptr;
  Vector<Object *> doomed;
  Object *child = nullptr, *constrained = nullptr, *driven = nullptr;
  Object *ball_basis = nullptr, *ball_other = nullptr;

  explicit Scene_(const int count)
  {
    bmain = BKE_main_new();
    Scene *scene = BKE_scene_add(bmain, "Scene");
    collection = BKE_collection_add(bmain, scene->master_collection, "Made");
    for (int i = 0; i < count; i++) {
      const std::string name = "Doomed." + std::to_string(i);
      Object *ob = BKE_object_add_only_object(bmain, OB_EMPTY, name.c_str());
      BKE_collection_object_add(bmain, collection, ob);
      doomed.append(ob);
    }
    child = this->keep("Child");
    child->parent = doomed[0];
    constrained = this->keep("Constrained");
    bConstraint *con = BKE_constraint_add_for_object(constrained, "Copy", CONSTRAINT_TYPE_LOCLIKE);
    static_cast<bLocateLikeConstraint *>(con->data)->tar = doomed[1];
    driven = this->keep("Driven");
    AnimData *adt = BKE_animdata_ensure_id(&driven->id);
    FCurve *fcu = BKE_fcurve_create();
    fcu->rna_path_set("location");
    fcu->driver = MEM_new<ChannelDriver>(__func__);
    DriverVar *dvar = driver_add_new_variable(fcu->driver);
    driver_change_variable_type(dvar, DVAR_TYPE_TRANSFORM_CHAN);
    dvar->targets[0].id = &doomed[2]->id;
    BLI_addtail(&adt->drivers, fcu);
    ball_basis = BKE_object_add_only_object(bmain, OB_MBALL, "Ball");
    ball_basis->data = &BKE_mball_add(bmain, "Ball")->id;
    ball_other = BKE_object_add_only_object(bmain, OB_MBALL, "Ball.001");
    ball_other->data = &BKE_mball_add(bmain, "Ball.001")->id;
    BKE_collection_object_add(bmain, collection, ball_basis);
    BKE_collection_object_add(bmain, collection, ball_other);
    doomed.append(ball_basis);
  }

  Object *keep(const char *name)
  {
    Object *ob = BKE_object_add_only_object(bmain, OB_EMPTY, name);
    BKE_collection_object_add(bmain, collection, ob);
    return ob;
  }

  /** Meshes with shape keys, each used by an object: deleting a mesh deletes its key and the
   * object (whose data can never be null) with it. */
  Vector<Mesh *> add_meshes(const int count)
  {
    Vector<Mesh *> meshes;
    for (int i = 0; i < count; i++) {
      const std::string name = "Shape." + std::to_string(i);
      Mesh *mesh = BKE_mesh_add(bmain, name.c_str());
      mesh->key = BKE_key_add(bmain, &mesh->id);
      Object *ob = BKE_object_add_only_object(bmain, OB_MESH, name.c_str());
      ob->data = &mesh->id;
      id_us_plus(&mesh->id);
      BKE_collection_object_add(bmain, collection, ob);
      meshes.append(mesh);
    }
    return meshes;
  }

  /** Every ID in the file. */
  Set<const void *> ids() const
  {
    Set<const void *> out;
    ID *id;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      out.add(id);
    }
    FOREACH_MAIN_ID_END;
    return out;
  }

  ~Scene_()
  {
    BKE_main_free(bmain);
  }

  /** What deletion left, as text: every object with its collection count, parent, constraint
   * target and driver target. */
  std::string state() const
  {
    std::string out;
    for (const Object &ob : bmain->objects) {
      out += std::string(ob.id.name + 2) + " parent=" + (ob.parent ? ob.parent->id.name + 2 : "-");
      for (const bConstraint &con : ob.constraints) {
        const Object *tar = static_cast<const bLocateLikeConstraint *>(con.data)->tar;
        out += std::string(" con=") + (tar ? tar->id.name + 2 : "-");
      }
      if (ob.adt) {
        for (const FCurve &fcu : ob.adt->drivers) {
          const ID *target = fcu.driver->variables.first()->targets[0].id;
          out += std::string(" driver=") + (target ? target->name + 2 : "-");
        }
      }
      out += "\n";
    }
    out += "in collection:";
    for (const CollectionObject &cob : collection->gobject) {
      out += std::string(" ") + (cob.ob->id.name + 2);
    }
    return out;
  }
};

class BatchDeleteTest : public BlenderGTestBase {
 protected:
  void SetUp() override
  {
    batch_calls.clear();
    single_calls.clear();
  }
  void TearDown() override
  {
    /* Freed here, not at exit: the guarded allocator reports what is still allocated after the tests. */
    batch_calls.clear_and_shrink();
    single_calls.clear_and_shrink();
    BKE_library_callback_free_notifier_references_set(nullptr);
    BKE_library_callback_free_notifier_reference_set(nullptr);
  }
};

}  // namespace

/** Each ID in ``before`` and not in ``after``. */
static Set<const void *> gone(const Set<const void *> &before, const Set<const void *> &after)
{
  Set<const void *> out;
  for (const void *id : before) {
    if (!after.contains(id)) {
      out.add(id);
    }
  }
  return out;
}

TEST_F(BatchDeleteTest, batch_callback_gets_exactly_the_deleted_ids_once)
{
  BKE_library_callback_free_notifier_reference_set(count_single);
  BKE_library_callback_free_notifier_references_set(count_batch);
  Scene_ file(200);
  const Vector<Mesh *> meshes = file.add_meshes(20);
  Set<ID *> ids;
  for (Object *ob : file.doomed) {
    ids.add(&ob->id);
  }
  for (Mesh *mesh : meshes) {
    ids.add(&mesh->id);
  }
  const Set<const void *> before = file.ids();
  const int64_t requested = ids.size(); /* The call adds what the deletion cascades to. */
  BKE_id_multi_delete(file.bmain, ids);
  const Set<const void *> deleted = gone(before, file.ids());
  /* The cascade: each mesh's key and its object went too. */
  EXPECT_EQ(deleted.size(), requested + 2 * meshes.size());
  Set<const void *> cleared;
  int64_t total = 0;
  for (const Set<const void *> &call : batch_calls) {
    total += call.size();
    for (const void *id : call) {
      cleared.add(id);
    }
  }
  EXPECT_EQ(total, cleared.size()) << "an ID was cleared by more than one batch call";
  EXPECT_EQ(cleared.size(), deleted.size());
  for (const void *id : deleted) {
    EXPECT_TRUE(cleared.contains(id)) << "a deleted ID was not cleared";
  }
  for (const void *reference : single_calls) {
    EXPECT_FALSE(deleted.contains(reference)) << "a deleted ID was also cleared one by one";
  }
}

TEST_F(BatchDeleteTest, without_the_batch_callback_each_id_is_cleared_once_as_before)
{
  BKE_library_callback_free_notifier_reference_set(count_single);
  Scene_ file(50);
  const Vector<Mesh *> meshes = file.add_meshes(5);
  Set<ID *> ids;
  for (Object *ob : file.doomed) {
    ids.add(&ob->id);
  }
  for (Mesh *mesh : meshes) {
    ids.add(&mesh->id);
  }
  const Set<const void *> before = file.ids();
  BKE_id_multi_delete(file.bmain, ids);
  const Set<const void *> deleted = gone(before, file.ids());
  EXPECT_TRUE(batch_calls.is_empty());
  for (const void *id : deleted) {
    EXPECT_EQ(std::count(single_calls.begin(), single_calls.end(), id), 1)
        << "stock per-ID clearing must reach every deleted ID once";
  }
}

TEST_F(BatchDeleteTest, batch_and_stock_one_by_one_leave_the_same_file)
{
  Scene_ batch(40), single(40);
  batch.add_meshes(3);
  single.add_meshes(3);
  BKE_library_callback_free_notifier_reference_set(count_single);
  BKE_library_callback_free_notifier_references_set(count_batch);
  Set<ID *> ids;
  for (Object *ob : batch.doomed) {
    ids.add(&ob->id);
  }
  BKE_id_multi_delete(batch.bmain, ids);
  /* The control deletes as stock Blender does: no batch callback at all. */
  BKE_library_callback_free_notifier_references_set(nullptr);
  for (Object *ob : single.doomed) {
    BKE_id_delete(single.bmain, ob);
  }
  EXPECT_EQ(batch.state(), single.state());
  EXPECT_EQ(batch.child->parent, nullptr);
  EXPECT_EQ(static_cast<bLocateLikeConstraint *>(batch.constrained->constraints.first()->data)->tar,
            nullptr);
  /* Child, Constrained, Driven, Ball.001 and the three shape objects stay in the collection. */
  EXPECT_EQ(BLI_listbase_count(&batch.collection->gobject), 7);
}

}  // namespace blender::bke::tests
