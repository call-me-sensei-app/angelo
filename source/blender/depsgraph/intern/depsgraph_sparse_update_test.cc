/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <atomic>
#include <memory>
#include <string>
#include <thread>

#include "BKE_collection.hh"
#include "BKE_gtest_base.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_node.hh"
#include "BKE_object.hh"
#include "BKE_world.h"

#include "DNA_layer_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_world_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "testing/testing.h"

/* Include `BLI_threads.hh` (and `intern/depsgraph.hh`) after `testing/testing.h` because
 * `BLI_threads.hh` defines the `ThreadLocal(type)` macro which collides with gtest's
 * `testing::internal::ThreadLocal`. */
#include "BLI_threads.hh"

#include "intern/depsgraph.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::tests {

class DegSparseUpdateTest : public bke::BlenderGTestBase {};

using MainPtr = std::unique_ptr<Main, decltype(&BKE_main_free)>;
using GraphPtr = std::unique_ptr<blender::Depsgraph, decltype(&DEG_graph_free)>;

TEST_F(DegSparseUpdateTest, sparse_transform_updates_and_recalc_backup_restore)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *shared_mesh = BKE_mesh_add(bmain.get(), "SharedMesh");
  Material *mat = BKE_material_add(bmain.get(), "SharedMat");
  BKE_id_material_eval_assign(&shared_mesh->id, 1, mat);

  constexpr int kNumObjects = 200;
  Vector<Object *> objects;
  objects.reserve(kNumObjects);
  for (int i = 0; i < kNumObjects; i++) {
    std::string name = "Obj_" + std::to_string(i);
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    ob->data = &shared_mesh->id;
    ob->loc[0] = float(i);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  EXPECT_TRUE(DEG_graph_can_preserve_relations_on_undo(graph.get(), scene, view_layer));

  /* Initial evaluation establishes sparse invariants. */
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FALSE(deg_graph->has_untracked_dirty_ops);
  EXPECT_FALSE(deg_graph->has_untracked_recalc_ids);
  EXPECT_FALSE(deg_graph->flush_state_dirty);
  EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
  EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());

  /* Repeated sparse single-object transform edits must only touch O(1) nodes/ops. */
  for (int step = 1; step <= 10; step++) {
    Object *target = objects[step * 7 % kNumObjects];
    const float new_x = 100.0f + float(step) * 2.5f;
    target->loc[0] = new_x;
    DEG_id_tag_update_ex(bmain.get(), &target->id, ID_RECALC_TRANSFORM);

    DEG_evaluate_on_refresh(graph.get());

    const Object *eval_target = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &target->id));
    ASSERT_NE(eval_target, nullptr);
    EXPECT_FLOAT_EQ(eval_target->object_to_world().location().x, new_x);

    /* Only a tiny fraction of IDs should be in dirty_id_nodes (far below kNumObjects). */
    EXPECT_GT(deg_graph->dirty_id_nodes.size(), 0);
    EXPECT_LT(deg_graph->dirty_id_nodes.size(), 16);

    DEG_ids_clear_recalc(graph.get(), false);
    EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());
    EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
    EXPECT_EQ(eval_target->id.recalc & ID_RECALC_ALL, 0);
    EXPECT_EQ(target->id.recalc & ID_RECALC_ALL, 0);
  }

  /* Verify backup + restore recalc preserves sparse dirty tracking cleanly. */
  Object *ob_backup = objects[3];
  ob_backup->loc[1] = 42.0f;
  DEG_id_tag_update_ex(bmain.get(), &ob_backup->id, ID_RECALC_TRANSFORM);
  DEG_evaluate_on_refresh(graph.get());
  const Object *eval_backup = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &ob_backup->id));
  ASSERT_NE(eval_backup, nullptr);
  EXPECT_NE(eval_backup->id.recalc & ID_RECALC_TRANSFORM, 0);

  DEG_ids_clear_recalc(graph.get(), true);
  EXPECT_EQ(eval_backup->id.recalc & ID_RECALC_ALL, 0);

  DEG_ids_restore_recalc(graph.get());
  EXPECT_NE(eval_backup->id.recalc & ID_RECALC_TRANSFORM, 0);
  EXPECT_FALSE(deg_graph->dirty_id_nodes.is_empty());

  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_EQ(eval_backup->id.recalc & ID_RECALC_ALL, 0);
  EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());

  /* Verify visibility toggle keeps pending ops tracked until visible again. */
  Object *ob_vis = objects[5];
  Base *base_vis = BKE_view_layer_base_find(view_layer, ob_vis);
  ASSERT_NE(base_vis, nullptr);
  base_vis->flag &= ~BASE_ENABLED_VIEWPORT;
  ob_vis->base_flag &= ~BASE_ENABLED_VIEWPORT;
  DEG_id_tag_update_ex(bmain.get(), &ob_vis->id, ID_RECALC_BASE_FLAGS);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  ob_vis->loc[2] = 77.0f;
  DEG_id_tag_update_ex(bmain.get(), &ob_vis->id, ID_RECALC_TRANSFORM);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  /* Re-enable object visibility: pending transform MUST evaluate to 77.0f! */
  base_vis->flag |= BASE_ENABLED_VIEWPORT;
  ob_vis->base_flag |= BASE_ENABLED_VIEWPORT;
  DEG_id_tag_update_ex(bmain.get(), &ob_vis->id, ID_RECALC_BASE_FLAGS);
  DEG_evaluate_on_refresh(graph.get());
  const Object *eval_vis = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &ob_vis->id));
  ASSERT_NE(eval_vis, nullptr);
  EXPECT_FLOAT_EQ(eval_vis->object_to_world().location().z, 77.0f);
  DEG_ids_clear_recalc(graph.get(), false);

  /* Verify relations-preservation guard rejects mismatched scene or dirty relations. */
  Scene *other_scene = BKE_id_new<Scene>(bmain.get(), "OtherScene");
  EXPECT_FALSE(DEG_graph_can_preserve_relations_on_undo(graph.get(), other_scene, view_layer));
  DEG_graph_tag_relations_update(graph.get());
  EXPECT_FALSE(DEG_graph_can_preserve_relations_on_undo(graph.get(), scene, view_layer));
}

TEST_F(DegSparseUpdateTest, concurrent_off_main_thread_tag_and_clear_recalc)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  World *world = BKE_world_add(bmain.get(), "World");
  ASSERT_NE(world, nullptr);
  ASSERT_NE(world->nodetree, nullptr);
  scene->world = world;

  Mesh *shared_mesh = BKE_mesh_add(bmain.get(), "SharedMesh");
  constexpr int kNumObjects = 64;
  Vector<Object *> objects;
  objects.reserve(kNumObjects);
  for (int i = 0; i < kNumObjects; i++) {
    std::string name = "Obj_" + std::to_string(i);
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    ob->data = &shared_mesh->id;
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  ASSERT_NE(deg_graph->find_id_node(&world->nodetree->id), nullptr);
  ASSERT_FALSE(deg_graph->operations.is_empty());

  std::atomic<bool> start{false};
  std::atomic<bool> worker_done{false};
  std::atomic<bool> worker_off_main{false};
  constexpr int kWorkerIterations = 4000;

  /* Mimic a background wmJob worker (e.g. USD dome-light import at `usd_light_convert.cc:404`)
   * calling `DEG_id_tag_update(&ntree->id, ID_RECALC_NTREE_OUTPUT)` concurrently with main-thread
   * tagging and `DEG_ids_clear_recalc`. */
  std::thread worker([&]() {
    worker_off_main.store(!BLI_thread_is_main(), std::memory_order_release);
    while (!start.load(std::memory_order_acquire)) {
    }
    for (int i = 0; i < kWorkerIterations; i++) {
      DEG_id_tag_update_ex(bmain.get(), &world->nodetree->id, ID_RECALC_NTREE_OUTPUT);
    }
    worker_done.store(true, std::memory_order_release);
  });

  start.store(true, std::memory_order_release);
  int main_iters = 0;
  while (!worker_done.load(std::memory_order_acquire)) {
    Object *ob = objects[main_iters % kNumObjects];
    DEG_id_tag_update_ex(bmain.get(), &ob->id, ID_RECALC_TRANSFORM);
    DEG_ids_clear_recalc(graph.get(), false);
    main_iters++;
  }
  worker.join();

  EXPECT_TRUE(worker_off_main.load(std::memory_order_acquire));
  EXPECT_GT(main_iters, 0);

  /* Final clear after worker joins must never miss any recalc flag written during the race. */
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FALSE(deg_graph->has_untracked_recalc_ids.load(std::memory_order_acquire));
  EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());
  for (IDNode *id_node : deg_graph->id_nodes) {
    EXPECT_EQ(id_node->id_cow->recalc & ID_RECALC_ALL, 0) << id_node->id_orig->name;
    EXPECT_EQ(id_node->id_orig->recalc & ID_RECALC_ALL, 0) << id_node->id_orig->name;
    EXPECT_FALSE(id_node->in_dirty_ids) << id_node->id_orig->name;
  }
  EXPECT_EQ(world->nodetree->id.recalc & ID_RECALC_ALL, 0);

  /* Subsequent evaluation must drain all staged off-thread entry tags and untracked dirty ops. */
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FALSE(deg_graph->has_entry_tags());
  EXPECT_FALSE(deg_graph->has_untracked_dirty_ops.load(std::memory_order_acquire));
  EXPECT_FALSE(deg_graph->has_untracked_recalc_ids.load(std::memory_order_acquire));
  EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
  EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());
}

TEST_F(DegSparseUpdateTest, concurrent_mark_dirty_never_races_or_drops_flags)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *shared_mesh = BKE_mesh_add(bmain.get(), "SharedMesh");
  Vector<Object *> objects;
  for (int i = 0; i < 32; i++) {
    std::string name = "RaceObj_" + std::to_string(i);
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    ob->data = &shared_mesh->id;
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  IDNode *worker_id_node = deg_graph->find_id_node(&objects[0]->id);
  IDNode *main_id_node = deg_graph->find_id_node(&objects[1]->id);
  ASSERT_NE(worker_id_node, nullptr);
  ASSERT_NE(main_id_node, nullptr);
  OperationNode *worker_op = deg_graph->operations[0];
  ASSERT_NE(worker_op, nullptr);

  std::atomic<bool> start{false};
  std::atomic<bool> worker_done{false};
  constexpr int kIterations = 10000;

  std::thread worker([&]() {
    while (!start.load(std::memory_order_acquire)) {
    }
    for (int i = 0; i < kIterations; i++) {
      deg_graph->mark_id_node_dirty(worker_id_node);
      deg_graph->mark_operation_dirty(worker_op);
      deg_graph->add_entry_tag(worker_op);
    }
    worker_done.store(true, std::memory_order_release);
  });

  start.store(true, std::memory_order_release);
  while (!worker_done.load(std::memory_order_acquire)) {
    deg_graph->mark_id_node_dirty(main_id_node);
    DEG_ids_clear_recalc(graph.get(), false);
  }
  worker.join();

  /* Worker must NEVER have mutated `in_dirty_ids` or `in_dirty_ops`. */
  EXPECT_FALSE(worker_id_node->in_dirty_ids);
  EXPECT_FALSE(worker_op->in_dirty_ops);

  /* Final clear and evaluation must drain everything cleanly. */
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FALSE(deg_graph->has_untracked_recalc_ids.load(std::memory_order_acquire));
  EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());

  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FALSE(deg_graph->has_entry_tags());
  EXPECT_FALSE(deg_graph->has_untracked_dirty_ops.load(std::memory_order_acquire));
  EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
}

TEST_F(DegSparseUpdateTest, off_main_thread_private_eval_and_is_evaluating_guard)
{
  /* Part 1: `is_evaluating == true` must prevent direct vector mutation even on the main thread. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    ASSERT_NE(view_layer, nullptr);
    Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "EvalGuardObj");
    ob->data = &mesh->id;
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_make_active(graph.get());
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);

    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    IDNode *id_node = deg_graph->find_id_node(&ob->id);
    OperationNode *op_node = deg_graph->operations[0];
    ASSERT_NE(id_node, nullptr);
    ASSERT_NE(op_node, nullptr);

    deg_graph->is_evaluating.store(true, std::memory_order_release);
    id_node->id_cow->recalc |= ID_RECALC_TRANSFORM;
    deg_graph->mark_id_node_dirty(id_node);
    deg_graph->mark_operation_dirty(op_node);
    deg_graph->add_entry_tag(op_node);
    deg_graph->is_evaluating.store(false, std::memory_order_release);

    EXPECT_TRUE(deg_graph->dirty_id_nodes.is_empty());
    EXPECT_FALSE(id_node->in_dirty_ids);
    EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
    EXPECT_FALSE(op_node->in_dirty_ops);
    EXPECT_TRUE(deg_graph->entry_tags.is_empty());
    EXPECT_TRUE(deg_graph->has_entry_tags());
    EXPECT_TRUE(deg_graph->has_untracked_recalc_ids.load(std::memory_order_acquire));
    EXPECT_TRUE(deg_graph->has_untracked_dirty_ops.load(std::memory_order_acquire));

    DEG_ids_clear_recalc(graph.get(), false);
    EXPECT_EQ(id_node->id_cow->recalc & ID_RECALC_ALL, 0);
    EXPECT_FALSE(deg_graph->has_untracked_recalc_ids.load(std::memory_order_acquire));

    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);
    EXPECT_FALSE(deg_graph->has_entry_tags());
    EXPECT_FALSE(deg_graph->has_untracked_dirty_ops.load(std::memory_order_acquire));
  }

  /* Part 2: A private depsgraph built and evaluated on a worker thread (e.g. render/preview/
   * sequencer prefetch) must still evaluate all dirty operations via `has_untracked_dirty_ops`. */
  float evaluated_x = 0.0f;
  uint remaining_recalc = 0xFFFFFFFFu;
  bool worker_off_main = false;
  std::thread worker([&]() {
    worker_off_main = !BLI_thread_is_main();
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "RenderScene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Mesh *mesh = BKE_mesh_add(bmain.get(), "RenderMesh");
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "RenderObj");
    ob->data = &mesh->id;
    ob->loc[0] = 12.5f;
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_RENDER), DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);

    ob->loc[0] = 99.25f;
    DEG_id_tag_update_ex(bmain.get(), &ob->id, ID_RECALC_TRANSFORM);
    DEG_evaluate_on_refresh(graph.get());

    const Object *eval_ob = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &ob->id));
    if (eval_ob != nullptr) {
      evaluated_x = eval_ob->object_to_world().location().x;
    }
    DEG_ids_clear_recalc(graph.get(), false);
    if (eval_ob != nullptr) {
      remaining_recalc = eval_ob->id.recalc & ID_RECALC_ALL;
    }
  });
  worker.join();

  EXPECT_TRUE(worker_off_main);
  EXPECT_FLOAT_EQ(evaluated_x, 99.25f);
  EXPECT_EQ(remaining_recalc, 0u);
}

}  // namespace blender::deg::tests
