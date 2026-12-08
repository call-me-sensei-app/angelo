/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * A batch deletion of objects tags the same meta-ball bases for a geometry update as the per-object scan it replaced
 * (lib_remap.cc, #libblock_remap_data_postprocess_mball_bases): for each removed object, whatever its type, the first
 * basis in Main of its name family. The reference below is that per-object rule, evaluated before the deletion.
 */

#include "testing/testing.h"

#include <set>
#include <string>

#include "DNA_ID.h"
#include "DNA_mesh_types.h"
#include "DNA_meta_types.h"
#include "DNA_object_types.h"


#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_mball.hh"
#include "BKE_mesh.h"
#include "BKE_object.hh"

#include "BLI_vector.hh"

namespace blender::bke::tests {

namespace {

class LibRemapMballTest : public BlenderGTestBase {};

struct Scene {
  Main *bmain;
  Scene()
  {
    bmain = BKE_main_new();
    G.main = bmain;
  }
  ~Scene()
  {
    BKE_main_free(bmain);
    G.main = nullptr;
  }
  Object *add(const char *name, const bool metaball)
  {
    Object *ob = BKE_object_add_only_object(bmain, metaball ? OB_MBALL : OB_MESH, name);
    ob->data = metaball ? id_cast<ID *>(BKE_mball_add(bmain, name)) : id_cast<ID *>(BKE_mesh_add(bmain, name));
    return ob;
  }
};

std::string name_of(const Object *ob)
{
  return ob->id.name + 2;
}

/** The names of the bases the per-object scan tagged: per removed object, the first meta-ball basis of its family
 * among the objects that stay. */
std::set<std::string> reference(Main *bmain, const Span<Object *> removed)
{
  std::set<std::string> tagged;
  for (const Object *gone : removed) {
    for (Object *ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
      if (ob->id.tag & ID_TAG_DOIT) {
        continue;
      }
      if (ob->type == OB_MBALL && BKE_mball_is_basis_for(ob, gone)) {
        tagged.insert(name_of(ob));
        break;
      }
    }
  }
  return tagged;
}

/** Delete `removed` in one batch (as `bpy.data.batch_remove`) and return the names of the objects tagged for a
 * geometry update. */
std::set<std::string> delete_and_read_tags(Main *bmain, const Span<Object *> removed)
{
  for (Object *ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    ob->id.recalc = 0;
  }
  BKE_id_multi_tagged_delete(bmain);
  std::set<std::string> tagged;
  for (Object *ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (ob->id.recalc & ID_RECALC_GEOMETRY) {
      tagged.insert(name_of(ob));
    }
  }
  return tagged;
}

void tag_removed(const Span<Object *> removed)
{
  for (Object *ob : removed) {
    ob->id.tag |= ID_TAG_DOIT;
  }
}

}  // namespace

TEST_F(LibRemapMballTest, batch_deletion_tags_each_removed_family_basis_once)
{
  Scene scene;
  Object *cloud = nullptr;
  for (const char *name : {"Ball", "Blob", "Cloud", "Drop", "Ball.abc", "Cart"}) {
    Object *basis = scene.add(name, true);
    cloud = name_of(basis) == "Cloud" ? basis : cloud;
  }
  Vector<Object *> removed;
  removed.append(scene.add("Ball.001", true));
  removed.append(scene.add("Ball.002", true)); /* Two of one family: its basis tagged once. */
  removed.append(scene.add("Blob.007", true));
  removed.append(scene.add("Cloud.003", true));
  removed.append(cloud); /* A basis removed with its member: nothing of its family stays to tag. */
  removed.append(scene.add("Cart.002", false)); /* A mesh named in a meta-ball family: its basis is tagged too. */
  removed.append(scene.add("Rock", false));
  removed.append(scene.add("Spark.5", true)); /* A family with no basis. */
  scene.add("Drop.004", true);                /* A family nothing removed belongs to. */
  scene.add("Ball.010", false);
  ASSERT_NE(cloud, nullptr);
  tag_removed(removed);
  const std::set<std::string> expected = reference(scene.bmain, removed);
  EXPECT_EQ(expected, (std::set<std::string>{"Ball", "Blob", "Cart"}));
  EXPECT_EQ(delete_and_read_tags(scene.bmain, removed), expected);
}

/** The objects tagged for a geometry update, by ID. */
static std::set<const Object *> tagged_objects(Main *bmain)
{
  std::set<const Object *> tagged;
  for (Object *ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (ob->id.recalc & ID_RECALC_GEOMETRY) {
      tagged.insert(ob);
    }
  }
  return tagged;
}

TEST_F(LibRemapMballTest, same_named_bases_of_two_libraries_tag_the_first_only)
{
  /* Two bases named "Ball" (one local, one from a library; names are unique per library only): the per-object scan
   * stopped at the first in Main, so only that one is tagged, by ID. */
  Scene scene;
  Library *library = static_cast<Library *>(BKE_id_new(scene.bmain, ID_LI, "Kit"));
  Object *local = scene.add("Ball", true);
  Object *linked = BKE_id_new_in_lib<Object>(scene.bmain, library, "Ball");
  linked->type = OB_MBALL;
  linked->data = id_cast<ID *>(BKE_id_new_in_lib<MetaBall>(scene.bmain, library, "Ball"));
  ASSERT_STREQ(linked->id.name + 2, "Ball");
  Vector<Object *> removed = {scene.add("Ball.004", true), scene.add("Ball.009", false)};
  Object *first = nullptr;
  for (Object *ob = scene.bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (ob == local || ob == linked) {
      first = first ? first : ob;
    }
  }
  ASSERT_NE(first, nullptr);
  ASSERT_EQ(reference(scene.bmain, removed), (std::set<std::string>{"Ball"}));
  tag_removed(removed);
  for (Object *ob = scene.bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    ob->id.recalc = 0;
  }
  BKE_id_multi_tagged_delete(scene.bmain);
  EXPECT_EQ(tagged_objects(scene.bmain), (std::set<const Object *>{first}));
}

TEST_F(LibRemapMballTest, one_removed_object_tags_its_basis)
{
  /* A single object deleted (it keeps the per-object scan, lib_remap.cc) tags its family's basis and no other. */
  Scene scene;
  Object *basis = scene.add("Drop", true);
  scene.add("Ball", true);
  Vector<Object *> removed = {scene.add("Drop.002", true)};
  tag_removed(removed);
  for (Object *ob = scene.bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    ob->id.recalc = 0;
  }
  BKE_id_multi_tagged_delete(scene.bmain);
  EXPECT_EQ(tagged_objects(scene.bmain), (std::set<const Object *>{basis}));
}

TEST_F(LibRemapMballTest, batch_deletion_matches_the_per_object_scan_on_random_scenes)
{
  /* Held out: names from a few families with and without numbers (a trailing number makes a name no basis), both
   * types, random removals; never used to develop the change. */
  const char *families[] = {"A", "B", "AB", "Ball", "Ball.x"};
  const char *suffixes[] = {"", ".001", ".002", ".017", ".5", ".x", "1"};
  uint32_t state = 20261203u;
  auto next = [&](const uint32_t n) {
    state = state * 1664525u + 1013904223u;
    return (state >> 8) % n;
  };
  int tagged_trials = 0;
  for (int trial = 0; trial < 150; trial++) {
    Scene scene;
    Vector<Object *> objects;
    const int count = 5 + int(next(40));
    for (int i = 0; i < count; i++) {
      const char *family = families[next(5)];
      const char *suffix = suffixes[next(7)];
      const std::string name = std::string(family) + suffix;
      objects.append(scene.add(name.c_str(), next(3) != 0));
    }
    Vector<Object *> removed;
    for (Object *ob : objects) {
      if (next(3) == 0) {
        removed.append(ob);
      }
    }
    tag_removed(removed);
    const std::set<std::string> expected = reference(scene.bmain, removed);
    EXPECT_EQ(delete_and_read_tags(scene.bmain, removed), expected) << "trial " << trial;
    tagged_trials += expected.empty() ? 0 : 1;
    if (HasFailure()) {
      break;
    }
  }
  EXPECT_GT(tagged_trials, 50); /* Bases were tagged in many scenes, not only in a few. */
}

}  // namespace blender::bke::tests
