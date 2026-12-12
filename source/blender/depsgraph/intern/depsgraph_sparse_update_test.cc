/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <memory>
#include <string>
#include <thread>

#include "BLI_math_matrix_c.hh"

#include "BKE_anim_data.hh"
#include "BKE_collection.hh"
#include "BKE_constraint.h"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_modifier.hh"
#include "BKE_node.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"
#include "BKE_world.h"

#include "DNA_camera_types.h"
#include "DNA_constraint_types.h"
#include "DNA_layer_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_world_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_debug.hh"
#include "DEG_depsgraph_query.hh"

#include "testing/testing.h"

/* Include `BLI_threads.hh` (and `intern/depsgraph.hh`) after `testing/testing.h` because
 * `BLI_threads.hh` defines the `ThreadLocal(type)` macro which collides with gtest's
 * `testing::internal::ThreadLocal`. */
#include "BLI_threads.hh"

#include "intern/depsgraph.hh"
#include "intern/eval/deg_eval_flush.h"
#include "intern/eval/deg_eval_transform_fast_lane.hh"
#include "intern/eval/deg_eval_visibility.h"
#include "intern/node/deg_node_component.hh"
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

TEST_F(DegSparseUpdateTest, compact_node_memory_footprints)
{
  /* Lock in the compact per-node memory budget for massive-scene scaling. */
  static_assert(sizeof(Node) <= 32, "Node footprint regressed");
  static_assert(sizeof(LinkedNode) <= 80, "LinkedNode footprint regressed");
  static_assert(sizeof(ComponentNode) <= 96, "ComponentNode footprint regressed");
  static_assert(sizeof(OperationNode) <= 128, "OperationNode footprint regressed");
  static_assert(sizeof(CompactEvalCb) <= 16, "CompactEvalCb footprint regressed");
  EXPECT_LE(sizeof(Node), 32u);
  EXPECT_LE(sizeof(ComponentNode), 96u);
  EXPECT_LE(sizeof(OperationNode), 128u);
}

TEST_F(DegSparseUpdateTest, incremental_remove_standalone_objects_and_shifted_base_flags)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Collection *child_col = BKE_collection_add(bmain.get(), scene->master_collection, "ChildCol");
  Mesh *shared_mesh = BKE_mesh_add(bmain.get(), "SharedMesh");

  constexpr int kNumObjects = 120;
  Vector<Object *> objects;
  objects.reserve(kNumObjects);
  for (int i = 0; i < kNumObjects; i++) {
    std::string name = "IncObj_" + std::to_string(i);
    const ObjectType ob_type = (i % 5 == 0) ? OB_EMPTY : OB_MESH;
    Object *ob = BKE_object_add_only_object(bmain.get(), ob_type, name.c_str());
    if (ob_type == OB_MESH) {
      ob->data = &shared_mesh->id;
      id_us_plus(&shared_mesh->id);
    }
    ob->loc[0] = float(i);
    Collection *target_col = (i % 2 == 0) ? scene->master_collection : child_col;
    BKE_collection_object_add(bmain.get(), target_col, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  EXPECT_EQ(deg_graph->full_build_count, 1u);
  EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
  EXPECT_FALSE(DEG_view_layer_base_indices_shifted(graph.get()));

  /* Verify Layer 3 slimming on plain OB_EMPTY and unmodified OB_MESH. */
  const Object *empty_eval = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &objects[0]->id));
  ASSERT_NE(empty_eval, nullptr);
  EXPECT_EQ(empty_eval->runtime->geometry_set_eval, nullptr);

  const Object *mesh_eval = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &objects[1]->id));
  ASSERT_NE(mesh_eval, nullptr);
  EXPECT_NE(BKE_object_get_evaluated_mesh(mesh_eval), nullptr);
  EXPECT_EQ(BKE_object_get_mesh_deform_eval(mesh_eval), BKE_object_get_evaluated_mesh(mesh_eval));

  /* Verify collapsed simple components exist on standalone object. */
  IDNode *ob1_node = deg_graph->find_id_node(&objects[1]->id);
  ASSERT_NE(ob1_node, nullptr);
  ComponentNode *tf_comp = ob1_node->find_component(NodeType::TRANSFORM);
  ASSERT_NE(tf_comp, nullptr);
  EXPECT_TRUE(tf_comp->is_collapsed);
  EXPECT_EQ(tf_comp->operations.size(), 1);

  /* Batch-delete 40 standalone objects from head, middle, and tail. */
  BKE_main_id_tag_all(bmain.get(), ID_TAG_DOIT, false);
  Set<Object *> deleted_set;
  for (int i = 0; i < 15; i++) {
    objects[i]->id.tag |= ID_TAG_DOIT;
    deleted_set.add(objects[i]);
  }
  for (int i = 50; i < 65; i++) {
    objects[i]->id.tag |= ID_TAG_DOIT;
    deleted_set.add(objects[i]);
  }
  for (int i = 110; i < 120; i++) {
    objects[i]->id.tag |= ID_TAG_DOIT;
    deleted_set.add(objects[i]);
  }
  const size_t deleted_count = BKE_id_multi_tagged_delete(bmain.get());
  EXPECT_EQ(deleted_count, 40u);

  /* Relations update must execute incrementally without a full rebuild. */
  DEG_graph_relations_update(graph.get());
  EXPECT_EQ(deg_graph->incremental_remove_count, 1u);
  EXPECT_EQ(deg_graph->full_build_count, 1u);
  EXPECT_TRUE(DEG_view_layer_base_indices_shifted(graph.get()));
  EXPECT_TRUE(DEG_id_type_updated(graph.get(), ID_OB));
  EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));

  DEG_evaluate_on_refresh(graph.get());

  /* Verify exact surviving object count in DEG_OBJECT_ITER and no stale entries. */
  int iter_count = 0;
  DEGObjectIterSettings iter_settings{};
  iter_settings.depsgraph = graph.get();
  iter_settings.flags = DEG_ITER_OBJECT_FLAG_LINKED_DIRECTLY;
  DEG_OBJECT_ITER_BEGIN (&iter_settings, ob_eval) {
    iter_count++;
    EXPECT_FALSE(deleted_set.contains(reinterpret_cast<Object *>(ob_eval->id.orig_id)));
  }
  DEG_OBJECT_ITER_END;
  EXPECT_EQ(iter_count, kNumObjects - 40);

  DEG_ids_clear_recalc(graph.get(), false);

  /* Shifted base_index flags evaluation must still accurately resolve surviving objects. */
  Object *shifted_ob = objects[90]; /* After deleted indices 0..14 and 50..64. */
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);
  Base *shifted_base = BKE_view_layer_base_find(view_layer, shifted_ob);
  ASSERT_NE(shifted_base, nullptr);
  shifted_base->flag |= BASE_SELECTED;
  DEG_id_tag_update_ex(bmain.get(), &scene->id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_BASE_FLAGS);
  DEG_evaluate_on_refresh(graph.get());
  const Object *shifted_eval = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &shifted_ob->id));
  ASSERT_NE(shifted_eval, nullptr);
  EXPECT_NE(shifted_eval->base_flag & BASE_SELECTED, 0);
  DEG_ids_clear_recalc(graph.get(), false);

  /* Subsequent O(dirty) transform edit on a surviving object still stays sparse and accurate. */
  shifted_ob->loc[2] = 321.5f;
  DEG_id_tag_update_ex(bmain.get(), &shifted_ob->id, ID_RECALC_TRANSFORM);
  DEG_evaluate_on_refresh(graph.get());
  EXPECT_FLOAT_EQ(shifted_eval->object_to_world().location().z, 321.5f);
  EXPECT_LT(deg_graph->dirty_id_nodes.size(), 16);
  DEG_ids_clear_recalc(graph.get(), false);
}

TEST_F(DegSparseUpdateTest, incremental_remove_fails_closed_on_dependencies_and_cameras)
{
  /* 1. Parent of surviving child must fail closed to full rebuild. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *parent = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Parent");
    Object *child = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Child");
    child->parent = parent;
    BKE_collection_object_add(bmain.get(), scene->master_collection, parent);
    BKE_collection_object_add(bmain.get(), scene->master_collection, child);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());

    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    ASSERT_EQ(deg_graph->full_build_count, 1u);

    BKE_id_delete(bmain.get(), parent);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 2. Constraint target of surviving object must fail closed to full rebuild. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *target = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Target");
    Object *follower = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Follower");
    bConstraint *con = BKE_constraint_add_for_object(
        follower, "CopyLoc", CONSTRAINT_TYPE_LOCLIKE);
    reinterpret_cast<bLocateLikeConstraint *>(con->data)->tar = target;
    BKE_collection_object_add(bmain.get(), scene->master_collection, target);
    BKE_collection_object_add(bmain.get(), scene->master_collection, follower);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());

    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    ASSERT_EQ(deg_graph->full_build_count, 1u);

    BKE_id_delete(bmain.get(), target);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 3. Active scene camera deletion must fail closed to full rebuild. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Camera *cam_data = BKE_id_new<Camera>(bmain.get(), "CamData");
    Object *cam = BKE_object_add_only_object(bmain.get(), OB_CAMERA, "Camera");
    cam->data = &cam_data->id;
    scene->camera = cam;
    BKE_collection_object_add(bmain.get(), scene->master_collection, cam);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());

    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    ASSERT_EQ(deg_graph->full_build_count, 1u);

    BKE_id_delete(bmain.get(), cam);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 4. Mixing delete + full relations tag (e.g. add) must fail closed to full rebuild. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *ob1 = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Ob1");
    Object *ob2 = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Ob2");
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob1);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob2);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());

    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    ASSERT_EQ(deg_graph->full_build_count, 1u);

    BKE_id_delete(bmain.get(), ob1);
    Object *ob3 = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "Ob3");
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob3);
    DEG_relations_tag_update(bmain.get());

    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_NE(deg_graph->find_id_node(&ob3->id), nullptr);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }
}

TEST_F(DegSparseUpdateTest, incremental_remove_audit_regression_guards)
{
  /* 1. Embedded bNodeTree deletion (Material with nodetree) must fail closed without UAF. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    struct ScopedGlobalMain {
      Main *prev = G.main;
      explicit ScopedGlobalMain(Main *m)
      {
        G.main = m;
      }
      ~ScopedGlobalMain()
      {
        G.main = prev;
      }
    } global_main_guard(bmain.get());
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
    Material *mat = BKE_material_add(bmain.get(), "MatWithTree");
    ASSERT_NE(mat->nodetree, nullptr);
    BKE_id_material_eval_assign(&mesh->id, 1, mat);
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "MatObj");
    ob->data = &mesh->id;
    id_us_plus(&mesh->id);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
    ASSERT_EQ(deg_graph->full_build_count, 1u);

    /* Delete object incrementally, then delete material (embedded nodetree) -> must full rebuild. */
    BKE_id_delete(bmain.get(), ob);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->incremental_remove_count, 1u);
    EXPECT_EQ(deg_graph->full_build_count, 1u);

    BKE_id_delete(bmain.get(), mat);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 2. Direct `BKE_id_free` after `BKE_id_delete` must force a full rebuild (no dangling IDNode). */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Mesh *mesh = BKE_mesh_add(bmain.get(), "FreedMesh");
    id_us_min(&mesh->id); /* Transfer initial user solely to `ob`. */
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "Ob");
    ob->data = &mesh->id;
    id_us_plus(&mesh->id);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

    BKE_id_delete(bmain.get(), ob);
    BKE_id_free_ex(bmain.get(), mesh, 0, true);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 3. Surviving IDProperty (`IDP_ID`) pointing to deleted standalone object must fail closed. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *ob_a = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "TargetA");
    Object *ob_b = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "HolderB");
    IDProperty *group = IDP_EnsureProperties(&ob_b->id);
    IDP_AddToGroup(group, bke::idprop::create("ref", &ob_a->id).release());
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob_a);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob_b);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

    BKE_id_delete(bmain.get(), ob_a);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    DEG_evaluate_on_refresh(graph.get());
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 4. Multi-ViewLayer scene + deleting ALL objects across 2 consecutive incremental removals. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *vl1 = static_cast<ViewLayer *>(scene->view_layers.first());
    ViewLayer *vl2 = BKE_view_layer_add(bmain.get(), scene, "VL2", nullptr, VIEWLAYER_ADD_NEW);
    ASSERT_NE(vl2, nullptr);
    Object *ob1 = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "MultiVL1");
    Object *ob2 = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "MultiVL2");
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob1);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob2);
    BKE_scene_view_layers_synced_ensure(*bmain, scene);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, vl1, DAG_EVAL_VIEWPORT), DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

    BKE_id_delete(bmain.get(), ob1);
    /* Intentionally skip BKE_main_view_layers_synced_ensure to verify multi-VL sync in S3. */
    DEG_graph_relations_update(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    EXPECT_EQ(deg_graph->incremental_remove_count, 1u);
    EXPECT_EQ(deg_graph->full_build_count, 1u);
    EXPECT_TRUE(BKE_view_layer_is_synced(*vl2));

    /* Delete the final remaining object -> 0 objects left, `id_type_exist[ID_OB]` becomes 0. */
    BKE_id_delete(bmain.get(), ob2);
    DEG_graph_relations_update(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    EXPECT_EQ(deg_graph->incremental_remove_count, 2u);
    EXPECT_EQ(deg_graph->full_build_count, 1u);
    EXPECT_FALSE(DEG_id_type_any_exists(graph.get(), ID_OB));
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 5. Non-OB_CAMERA (`OB_EMPTY`) bound as `scene->camera` must fail closed. */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *fake_cam = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "EmptyCam");
    scene->camera = fake_cam;
    BKE_collection_object_add(bmain.get(), scene->master_collection, fake_cam);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                   DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

    BKE_id_delete(bmain.get(), fake_cam);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }

  /* 6. DAG_EVAL_RENDER graph must fail closed (viewport-only incremental removal). */
  {
    MainPtr bmain(BKE_main_new(), BKE_main_free);
    Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
    ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "RenderOb");
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

    GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_RENDER), DEG_graph_free);
    DEG_graph_build_from_view_layer(graph.get());
    DEG_evaluate_on_refresh(graph.get());
    Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

    BKE_id_delete(bmain.get(), ob);
    DEG_graph_relations_update(graph.get());
    EXPECT_EQ(deg_graph->full_build_count, 2u);
    EXPECT_EQ(deg_graph->incremental_remove_count, 0u);
    EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
  }
}

TEST_F(DegSparseUpdateTest, concurrent_view_layer_object_bases_hash_lookup)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());

  constexpr int kNumObjects = 128;
  Vector<Object *> objects;
  objects.reserve(kNumObjects);
  for (int i = 0; i < kNumObjects; i++) {
    Object *ob = BKE_object_add_only_object(
        bmain.get(), OB_EMPTY, ("HashOb_" + std::to_string(i)).c_str());
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());

  /* Delete half the objects incrementally so survivor base indices shift and
   * `BKE_object_eval_eval_base_flags` falls back to `BKE_view_layer_base_find` across parallel
   * eval worker threads. */
  for (int i = 0; i < kNumObjects / 2; i++) {
    objects[i]->id.tag |= ID_TAG_DOIT;
  }
  BKE_id_multi_tagged_delete(bmain.get());

  DEG_graph_relations_update(graph.get());
  DEG_evaluate_on_refresh(graph.get());

  /* Verify concurrent readers hitting `BKE_view_layer_base_find` on the evaluated view layer
   * after incremental removal exhibit zero data races under TSan. */
  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  EXPECT_EQ(deg_graph->incremental_remove_count, 1u);
  EXPECT_EQ(deg_graph->full_build_count, 1u);
  ViewLayer *vl_eval = DEG_get_evaluated_view_layer(graph.get());
  ASSERT_NE(vl_eval, nullptr);
  ASSERT_NE(vl_eval->runtime, nullptr);

  /* Ensure hash is populated before concurrent readers, then read from 8 threads in parallel. */
  Vector<Object *> eval_survivors;
  for (int i = kNumObjects / 2; i < kNumObjects; i++) {
    IDNode *id_node = deg_graph->find_id_node(&objects[i]->id);
    ASSERT_NE(id_node, nullptr);
    eval_survivors.append(reinterpret_cast<Object *>(id_node->id_cow));
  }
  EXPECT_NE(BKE_view_layer_base_find(vl_eval, eval_survivors[0]), nullptr);

  std::atomic<int> found_count{0};
  Vector<std::thread> threads;
  for (int t = 0; t < 8; t++) {
    threads.append(std::thread([&]() {
      for (int iter = 0; iter < 50; iter++) {
        for (Object *ob_eval : eval_survivors) {
          Base *base = BKE_view_layer_base_find(vl_eval, ob_eval);
          if (base != nullptr && base->object == ob_eval) {
            found_count.fetch_add(1, std::memory_order_relaxed);
          }
        }
      }
    }));
  }
  for (std::thread &th : threads) {
    th.join();
  }
  EXPECT_EQ(found_count.load(), 8 * 50 * int(eval_survivors.size()));
  EXPECT_TRUE(DEG_debug_consistency_check(graph.get()));
}

static void expect_mat4_inverse(const float mat[4][4], const float inv[4][4], const float eps)
{
  float prod[4][4];
  mul_m4_m4m4(prod, mat, inv);
  for (int c = 0; c < 4; c++) {
    for (int r = 0; r < 4; r++) {
      const float expected = (c == r) ? 1.0f : 0.0f;
      EXPECT_NEAR(prod[c][r], expected, eps) << "c=" << c << " r=" << r;
    }
  }
}

TEST_F(DegSparseUpdateTest, delta_transform_cow_preserves_runtime_and_fails_closed)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "DeltaCowObj");
  ob->data = &mesh->id;
  ob->color[0] = 0.1f;
  ob->color[1] = 0.2f;
  BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  IDNode *id_node = deg_graph->find_id_node(&ob->id);
  ASSERT_NE(id_node, nullptr);
  EXPECT_FALSE(id_node->need_full_cow_sync.load(std::memory_order_acquire));

  Object *eval_ob = reinterpret_cast<Object *>(DEG_get_evaluated(graph.get(), &ob->id));
  ASSERT_NE(eval_ob, nullptr);

  /* Plant a non-transform sentinel directly on eval_ob: delta-COW must preserve it (proving full
   * datablock re-expansion did NOT run, independent of allocator address reuse), whereas full COW
   * overwrites it from ob->color[1]. */
  eval_ob->color[1] = 0.777f;

  /* Opt-in pure transform edits must sync in-place via delta-COW AND preserve ob_orig->flag
   * across SYNCHRONIZE_TO_ORIGINAL. */
  ob->flag |= eObject_Flag(SELECT);
  ob->loc[0] = 7.5f;
  ob->dloc[1] = -2.25f;
  ob->rot[2] = 0.7f;
  ob->drot[0] = 0.25f;
  ob->scale[0] = -2.0f;
  ob->scale[1] = 3.0f;
  ob->scale[2] = 0.5f;
  ob->protectflag = OB_LOCK_LOCX;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  EXPECT_FALSE(id_node->need_full_cow_sync.load(std::memory_order_acquire));

  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.777f);
  EXPECT_NE(ob->flag & SELECT, 0);
  EXPECT_FLOAT_EQ(eval_ob->object_to_world().location().x, 7.5f);
  EXPECT_FLOAT_EQ(eval_ob->object_to_world().location().y, -2.25f);
  EXPECT_EQ(eval_ob->protectflag, OB_LOCK_LOCX);
  EXPECT_NE(eval_ob->transflag & OB_NEG_SCALE, 0);
  expect_mat4_inverse(eval_ob->object_to_world().ptr(), eval_ob->world_to_object().ptr(), 1e-4f);

  /* Quaternion mode including degenerate dquat=(0,0,0,0) (180-deg X rotation parity with
   * normalize_qt) must sync cleanly via delta-COW. */
  ob->rotmode = ROT_MODE_QUAT;
  ob->quat[0] = 1.0f;
  ob->quat[1] = 0.0f;
  ob->quat[2] = 0.0f;
  ob->quat[3] = 0.0f;
  ob->dquat[0] = 0.0f;
  ob->dquat[1] = 0.0f;
  ob->dquat[2] = 0.0f;
  ob->dquat[3] = 0.0f;
  ob->scale[0] = 1.0f;
  ob->scale[1] = 1.0f;
  ob->scale[2] = 1.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.777f);
  EXPECT_EQ(eval_ob->rotmode, ROT_MODE_QUAT);
  EXPECT_NEAR(eval_ob->object_to_world()[0][0], 1.0f, 1e-5f);
  EXPECT_NEAR(eval_ob->object_to_world()[1][1], -1.0f, 1e-5f);
  EXPECT_NEAR(eval_ob->object_to_world()[2][2], -1.0f, 1e-5f);
  EXPECT_EQ(eval_ob->transflag & OB_NEG_SCALE, 0);
  expect_mat4_inverse(eval_ob->object_to_world().ptr(), eval_ob->world_to_object().ptr(), 1e-4f);

  /* Axis-Angle mode must also sync cleanly via delta-COW. */
  ob->dquat[0] = 1.0f;
  ob->rotmode = ROT_MODE_AXISANGLE;
  ob->rotAxis[0] = 0.0f;
  ob->rotAxis[1] = 0.0f;
  ob->rotAxis[2] = 1.0f;
  ob->rotAngle = float(M_PI_2);
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.777f);
  EXPECT_EQ(eval_ob->rotmode, ROT_MODE_AXISANGLE);
  EXPECT_NEAR(eval_ob->object_to_world()[0][1], 1.0f, 1e-5f);
  EXPECT_NEAR(eval_ob->object_to_world()[1][0], -1.0f, 1e-5f);
  expect_mat4_inverse(eval_ob->object_to_world().ptr(), eval_ob->world_to_object().ptr(), 1e-4f);

  /* Default DEG_id_tag_update_ex(..., ID_RECALC_TRANSFORM) must fail closed to full COW
   * (protecting C operators and Python update_tag(refresh={'OBJECT'})). */
  ob->color[0] = 0.875f;
  ob->loc[0] = 15.0f;
  DEG_id_tag_update_ex(bmain.get(), &ob->id, ID_RECALC_TRANSFORM);
  EXPECT_TRUE(id_node->need_full_cow_sync.load(std::memory_order_acquire));

  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  EXPECT_FLOAT_EQ(eval_ob->color[0], 0.875f);
  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.2f);
  EXPECT_FLOAT_EQ(eval_ob->object_to_world().location().x, 15.0f);
  EXPECT_FALSE(id_node->need_full_cow_sync.load(std::memory_order_acquire));

  /* Upstream flush from ob->data:COPY_ON_EVAL -> ob:COPY_ON_EVAL must also fail closed to full
   * COW rather than taking delta-COW. */
  eval_ob->color[1] = 0.666f;
  DEG_id_tag_update_ex(bmain.get(), &mesh->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.2f);

  /* Subsequent opt-in transform-only edit resumes using delta-COW. */
  eval_ob->color[1] = 0.555f;
  ob->loc[2] = -4.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FLOAT_EQ(eval_ob->color[1], 0.555f);
  EXPECT_FLOAT_EQ(eval_ob->object_to_world().location().z, -4.0f);

  /* Non-finite translation must fall back safely to finite identity inverse (matching
   * invert_m4_m4_safe). */
  ob->loc[0] = NAN;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  const float (*nan_inv)[4] = eval_ob->world_to_object().ptr();
  for (int c = 0; c < 4; c++) {
    for (int r = 0; r < 4; r++) {
      EXPECT_TRUE(std::isfinite(nan_inv[c][r])) << "c=" << c << " r=" << r;
    }
  }
}

TEST_F(DegSparseUpdateTest, collapsed_transform_rebuild_preserves_pending_update_when_uncollapsed)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, "HiddenCollapsedObj");
  ob->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  IDNode *id_node = deg_graph->find_id_node(&ob->id);
  ASSERT_NE(id_node, nullptr);
  ComponentNode *tfm_comp = id_node->find_component(NodeType::TRANSFORM);
  ASSERT_NE(tfm_comp, nullptr);
  EXPECT_TRUE(tfm_comp->is_collapsed);

  /* Simulate dynamic visibility disabling the object (e.g. animated hide_viewport), then edit
   * its transform: COPY_ON_EVAL runs, entry_tags are cleared, and TRANSFORM_FINAL stays
   * DEPSOP_FLAG_NEEDS_UPDATE because `affects_visible_id == false`. */
  id_node->is_enabled_on_eval = false;
  deg_graph_flush_visibility_flags(deg_graph);
  ASSERT_FALSE(tfm_comp->affects_visible_id);

  ob->loc[0] = 42.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  ASSERT_NE(tfm_comp->entry_operation->flag & DEPSOP_FLAG_NEEDS_UPDATE, 0);

  /* Re-enable AND trigger a relations rebuild where TRANSFORM becomes uncollapsed (anim data
   * added) without re-tagging ob->loc: begin_build() must expand the collapsed TRANSFORM_FINAL
   * pending flag onto TRANSFORM_LOCAL/PARENT/EVAL/SIMULATION_INIT/FINAL so evaluation produces
   * loc[0]=42. */
  BKE_animdata_ensure_id(&ob->id);
  DEG_graph_build_from_view_layer(graph.get());

  id_node = deg_graph->find_id_node(&ob->id);
  ASSERT_NE(id_node, nullptr);
  tfm_comp = id_node->find_component(NodeType::TRANSFORM);
  ASSERT_NE(tfm_comp, nullptr);
  EXPECT_FALSE(tfm_comp->is_collapsed);
  OperationNode *local_op = tfm_comp->find_operation(OperationCode::TRANSFORM_LOCAL);
  OperationNode *final_op = tfm_comp->find_operation(OperationCode::TRANSFORM_FINAL);
  ASSERT_NE(local_op, nullptr);
  ASSERT_NE(final_op, nullptr);
  EXPECT_NE(local_op->flag & DEPSOP_FLAG_NEEDS_UPDATE, 0);
  EXPECT_NE(final_op->flag & DEPSOP_FLAG_NEEDS_UPDATE, 0);

  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  const Object *eval_ob = reinterpret_cast<const Object *>(DEG_get_evaluated(graph.get(), &ob->id));
  ASSERT_NE(eval_ob, nullptr);
  EXPECT_FLOAT_EQ(eval_ob->object_to_world().location().x, 42.0f);
}

TEST_F(DegSparseUpdateTest, collapsed_parent_hierarchy_and_affine_inverse_accuracy)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  constexpr int kChainLen = 4;
  Object *chain[kChainLen];
  for (int i = 0; i < kChainLen; i++) {
    std::string name = "Chain_" + std::to_string(i);
    chain[i] = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    chain[i]->data = &mesh->id;
    chain[i]->loc[0] = 2.0f;
    chain[i]->rot[2] = (i == 1) ? 0.5f : 0.0f;
    chain[i]->scale[0] = (i == 0) ? 2.0f : 1.0f;
    chain[i]->scale[1] = (i == 0) ? -1.5f : 1.0f;
    if (i > 0) {
      chain[i]->parent = chain[i - 1];
      unit_m4(chain[i]->parentinv);
      chain[i]->parentinv[3][1] = 1.0f;
    }
    BKE_collection_object_add(bmain.get(), scene->master_collection, chain[i]);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  for (int i = 0; i < kChainLen; i++) {
    IDNode *id_node = deg_graph->find_id_node(&chain[i]->id);
    ASSERT_NE(id_node, nullptr);
    ComponentNode *tfm_comp = id_node->find_component(NodeType::TRANSFORM);
    ASSERT_NE(tfm_comp, nullptr);
    EXPECT_TRUE(tfm_comp->is_collapsed) << "chain index " << i;
    EXPECT_EQ(tfm_comp->operations.size(), 1);
  }

  /* Move root and verify propagation, shear inverse, and OB_NEG_SCALE down the entire chain. */
  chain[0]->loc[0] = 10.0f;
  chain[0]->loc[2] = -3.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &chain[0]->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  for (int i = 0; i < kChainLen; i++) {
    const Object *eval_ob = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &chain[i]->id));
    ASSERT_NE(eval_ob, nullptr);
    EXPECT_NE(eval_ob->transflag & OB_NEG_SCALE, 0) << "chain index " << i;
    expect_mat4_inverse(eval_ob->object_to_world().ptr(), eval_ob->world_to_object().ptr(), 1e-4f);
  }
  const Object *eval_leaf = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &chain[kChainLen - 1]->id));
  EXPECT_FLOAT_EQ(eval_leaf->object_to_world().location().z, -3.0f);

  /* Degenerate zero-scale matrix must fall back safely to invert_m4_m4_safe without NaN/Inf. */
  chain[kChainLen - 1]->scale[0] = 0.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &chain[kChainLen - 1]->id);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  const float (*deg_inv)[4] = eval_leaf->world_to_object().ptr();
  for (int c = 0; c < 4; c++) {
    for (int r = 0; r < 4; r++) {
      EXPECT_TRUE(std::isfinite(deg_inv[c][r]));
    }
  }
}

TEST_F(DegSparseUpdateTest, wide_fanout_exercises_flush_queue_growth_and_threaded_eval)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *root = BKE_object_add_only_object(bmain.get(), OB_MESH, "FanoutRoot");
  root->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, root);

  constexpr int kNumChildren = 150;
  Vector<Object *> children;
  children.reserve(kNumChildren);
  for (int i = 0; i < kNumChildren; i++) {
    std::string name = "FanoutChild_" + std::to_string(i);
    Object *child = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    child->data = &mesh->id;
    child->loc[0] = float(i);
    child->parent = root;
    unit_m4(child->parentinv);
    BKE_collection_object_add(bmain.get(), scene->master_collection, child);
    children.append(child);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  root->loc[0] = 50.0f;
  root->loc[1] = -12.5f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &root->id);
  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());
  deg_graph_flush_updates(deg_graph);
  /* Explicitly assert the fanout exceeds both FlushQueue inline cap (64) and serial threshold
   * (256) so both heap queue growth and multi-threaded TBB evaluation are exercised. */
  EXPECT_GT(deg_graph->dirty_operations.size(), 256);
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  for (int i = 0; i < kNumChildren; i++) {
    const Object *eval_child = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &children[i]->id));
    ASSERT_NE(eval_child, nullptr);
    EXPECT_FLOAT_EQ(eval_child->object_to_world().location().x, 50.0f + float(i));
    EXPECT_FLOAT_EQ(eval_child->object_to_world().location().y, -12.5f);
    expect_mat4_inverse(
        eval_child->object_to_world().ptr(), eval_child->world_to_object().ptr(), 1e-4f);
  }
}

TEST_F(DegSparseUpdateTest, native_cpp_single_object_edit_latency_report)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  constexpr int kNumObjects = 5000;
  Vector<Object *> objects;
  objects.reserve(kNumObjects);
  for (int i = 0; i < kNumObjects; i++) {
    std::string name = "BenchObj_" + std::to_string(i);
    Object *ob = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    ob->data = &mesh->id;
    ob->loc[0] = float(i);
    BKE_collection_object_add(bmain.get(), scene->master_collection, ob);
    objects.append(ob);
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Object *hot = objects[kNumObjects / 2];
  for (int k = 0; k < 200; k++) {
    hot->loc[0] = float(k);
    DEG_id_tag_update_ex_transform_only(bmain.get(), &hot->id);
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);
  }

  constexpr int kIters = 10000;
  const auto t0 = std::chrono::steady_clock::now();
  for (int k = 0; k < kIters; k++) {
    hot->loc[0] = 10.0f + float(k) * 0.01f;
    DEG_id_tag_update_ex_transform_only(bmain.get(), &hot->id);
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);
  }
  const auto t1 = std::chrono::steady_clock::now();
  for (int k = 0; k < kIters; k++) {
    Object *ob = objects[(k * 7) % kNumObjects];
    ob->loc[0] = 10.0f + float(k) * 0.01f;
    DEG_id_tag_update_ex_transform_only(bmain.get(), &ob->id);
    DEG_evaluate_on_refresh(graph.get());
    DEG_ids_clear_recalc(graph.get(), false);
  }
  const auto t2 = std::chrono::steady_clock::now();

  const double hot_ns = double(std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count()) /
                        kIters;
  const double rot_ns = double(std::chrono::duration_cast<std::chrono::nanoseconds>(t2 - t1).count()) /
                        kIters;
  printf("[Tier1 Native C++ 5000 objs] hot=%.1f ns/edit | rotating=%.1f ns/edit\n", hot_ns, rot_ns);

  const Object *eval_hot = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &hot->id));
  ASSERT_NE(eval_hot, nullptr);
  EXPECT_FLOAT_EQ(eval_hot->object_to_world().location().x, hot->loc[0]);
}

TEST_F(DegSparseUpdateTest, transform_fast_lane_compiles_evaluates_and_matches_recalc_bits)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *solo = BKE_object_add_only_object(bmain.get(), OB_MESH, "SoloRoot");
  solo->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, solo);

  Object *parent = BKE_object_add_only_object(bmain.get(), OB_MESH, "FastParent");
  parent->data = &mesh->id;
  parent->scale[0] = -2.0f;
  parent->scale[1] = 1.5f;
  parent->scale[2] = 0.5f;
  BKE_collection_object_add(bmain.get(), scene->master_collection, parent);

  constexpr int kNumChildren = 50;
  Vector<Object *> children;
  children.reserve(kNumChildren);
  for (int i = 0; i < kNumChildren; i++) {
    std::string name = "FastChild_" + std::to_string(i);
    Object *child = BKE_object_add_only_object(bmain.get(), OB_MESH, name.c_str());
    child->data = &mesh->id;
    child->loc[0] = float(i + 1);
    child->parent = parent;
    unit_m4(child->parentinv);
    child->parentinv[3][1] = 0.5f;
    BKE_collection_object_add(bmain.get(), scene->master_collection, child);
    children.append(child);
  }
  Object *empty_child = BKE_object_add_only_object(bmain.get(), OB_EMPTY, "FastEmptyChild");
  empty_child->loc[0] = 3.0f;
  empty_child->parent = parent;
  unit_m4(empty_child->parentinv);
  BKE_collection_object_add(bmain.get(), scene->master_collection, empty_child);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

  /* Pure translation fast-path on solo root. */
  solo->loc[0] = 12.25f;
  solo->loc[1] = -3.5f;
  solo->loc[2] = 7.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &solo->id);
  ASSERT_NE(deg_graph->transform_fast_lane, nullptr);
  EXPECT_TRUE(deg_graph->has_fast_lane_dirty());
  EXPECT_FALSE(DEG_is_fully_evaluated(graph.get()));
  EXPECT_FALSE(DEG_id_is_fully_evaluated(graph.get(), &solo->id));
  EXPECT_FALSE(DEG_object_transform_is_evaluated(*reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &solo->id))));
  EXPECT_TRUE(deg_graph->entry_tags.is_empty());

  const uint64_t count_before = DEG_get_update_count(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  EXPECT_GT(DEG_get_update_count(graph.get()), count_before);
  EXPECT_TRUE(deg_graph->entry_tags.is_empty());
  EXPECT_TRUE(deg_graph->dirty_operations.is_empty());
  EXPECT_TRUE(DEG_is_fully_evaluated(graph.get()));
  EXPECT_TRUE(DEG_id_is_fully_evaluated(graph.get(), &solo->id));
  EXPECT_TRUE(DEG_object_transform_is_evaluated(*reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &solo->id))));

  const Object *eval_solo = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &solo->id));
  EXPECT_FLOAT_EQ(eval_solo->object_to_world().location().x, 12.25f);
  EXPECT_FLOAT_EQ(eval_solo->object_to_world().location().y, -3.5f);
  EXPECT_FLOAT_EQ(eval_solo->object_to_world().location().z, 7.0f);
  EXPECT_FLOAT_EQ(solo->object_to_world().location().x, 12.25f);
  expect_mat4_inverse(eval_solo->object_to_world().ptr(), eval_solo->world_to_object().ptr(), 1e-5f);
  EXPECT_EQ(eval_solo->id.recalc & (ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL),
            ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL);
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_EQ(eval_solo->id.recalc, 0u);

  /* Overlapping parent + child edit in a single fast-lane refresh (51 objects total). */
  parent->loc[0] = 10.0f;
  parent->loc[2] = -4.0f;
  children[5]->loc[2] = 2.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &children[5]->id);
  DEG_id_tag_update_ex_transform_only(bmain.get(), &parent->id);
  EXPECT_TRUE(deg_graph->has_fast_lane_dirty());
  EXPECT_TRUE(deg_graph->entry_tags.is_empty());
  /* Both edited root and propagated descendant must report not-yet-evaluated before refresh. */
  EXPECT_FALSE(DEG_id_is_fully_evaluated(graph.get(), &children[0]->id));
  EXPECT_FALSE(DEG_object_transform_is_evaluated(*reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &children[0]->id))));

  DEG_evaluate_on_refresh(graph.get());
  EXPECT_TRUE(deg_graph->entry_tags.is_empty());
  EXPECT_TRUE(deg_graph->dirty_operations.is_empty());

  const Object *eval_parent = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &parent->id));
  EXPECT_NE(eval_parent->transflag & OB_NEG_SCALE, 0);
  EXPECT_EQ(eval_parent->id.recalc & (ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL),
            ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL);

  for (int i = 0; i < kNumChildren; i++) {
    const Object *ec = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &children[i]->id));
    /* parent scale=(-2, 1.5, 0.5), parentinv=(0, 0.5, 0), child loc=(i+1, 0, i==5 ? 2 : 0) */
    EXPECT_FLOAT_EQ(ec->object_to_world().location().x, 10.0f - 2.0f * float(i + 1));
    EXPECT_FLOAT_EQ(ec->object_to_world().location().y, 1.5f * 0.5f);
    const float expected_z = -4.0f + ((i == 5) ? (0.5f * 2.0f) : 0.0f);
    EXPECT_FLOAT_EQ(ec->object_to_world().location().z, expected_z);
    EXPECT_NE(ec->transflag & OB_NEG_SCALE, 0);
    expect_mat4_inverse(ec->object_to_world().ptr(), ec->world_to_object().ptr(), 1e-4f);
    if (i == 5) {
      /* Directly edited child gets SYNC_TO_EVAL + TRANSFORM + PARAMETERS. */
      EXPECT_EQ(ec->id.recalc,
                uint(ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS));
    }
    else {
      /* Propagated-only OB_MESH child gets TRANSFORM | PARAMETERS (via Transform -> Dimensions),
       * matching standard deg_graph_flush_updates bit-for-bit. */
      EXPECT_EQ(ec->id.recalc, uint(ID_RECALC_TRANSFORM | ID_RECALC_PARAMETERS));
    }
  }
  const Object *eval_empty_child = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &empty_child->id));
  EXPECT_FLOAT_EQ(eval_empty_child->object_to_world().location().x, 10.0f - 2.0f * 3.0f);
  /* Propagated-only OB_EMPTY child has no Dimensions op, so it gets TRANSFORM only. */
  EXPECT_EQ(eval_empty_child->id.recalc, uint(ID_RECALC_TRANSFORM));

  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_EQ(eval_empty_child->id.recalc, 0u);
  for (int i = 0; i < kNumChildren; i++) {
    const Object *ec = reinterpret_cast<const Object *>(
        DEG_get_evaluated(graph.get(), &children[i]->id));
    EXPECT_EQ(ec->id.recalc, 0u);
  }
}

TEST_F(DegSparseUpdateTest, transform_fast_lane_excludes_ineligible_and_promotes_safely)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *eligible_a = BKE_object_add_only_object(bmain.get(), OB_MESH, "EligibleA");
  eligible_a->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, eligible_a);

  Object *eligible_b = BKE_object_add_only_object(bmain.get(), OB_MESH, "EligibleB");
  eligible_b->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, eligible_b);

  /* Parent with an ineligible (animated) child -> BOTH must be pruned from fast-lane. */
  Object *pruned_parent = BKE_object_add_only_object(bmain.get(), OB_MESH, "PrunedParent");
  pruned_parent->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, pruned_parent);
  Object *ineligible_child = BKE_object_add_only_object(bmain.get(), OB_MESH, "IneligibleChild");
  ineligible_child->data = &mesh->id;
  ineligible_child->parent = pruned_parent;
  unit_m4(ineligible_child->parentinv);
  BKE_animdata_ensure_id(&ineligible_child->id);
  BKE_collection_object_add(bmain.get(), scene->master_collection, ineligible_child);

  /* Eligible leaf child of an ineligible (animated) parent -> child IS eligible. */
  Object *anim_parent = BKE_object_add_only_object(bmain.get(), OB_MESH, "AnimParent");
  anim_parent->data = &mesh->id;
  anim_parent->loc[0] = 5.0f;
  BKE_animdata_ensure_id(&anim_parent->id);
  BKE_collection_object_add(bmain.get(), scene->master_collection, anim_parent);
  Object *leaf_child = BKE_object_add_only_object(bmain.get(), OB_MESH, "LeafChild");
  leaf_child->data = &mesh->id;
  leaf_child->parent = anim_parent;
  unit_m4(leaf_child->parentinv);
  BKE_collection_object_add(bmain.get(), scene->master_collection, leaf_child);

  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  GraphPtr graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT), DEG_graph_free);
  DEG_make_active(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  Depsgraph *deg_graph = reinterpret_cast<Depsgraph *>(graph.get());

  /* Trigger compilation via eligible_a. */
  eligible_a->loc[0] = 3.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &eligible_a->id);
  ASSERT_NE(deg_graph->transform_fast_lane, nullptr);
  EXPECT_TRUE(deg_graph->transform_fast_lane->id_to_index.contains(&eligible_a->id));
  EXPECT_TRUE(deg_graph->transform_fast_lane->id_to_index.contains(&eligible_b->id));
  EXPECT_TRUE(deg_graph->transform_fast_lane->id_to_index.contains(&leaf_child->id));
  EXPECT_FALSE(deg_graph->transform_fast_lane->id_to_index.contains(&pruned_parent->id));
  EXPECT_FALSE(deg_graph->transform_fast_lane->id_to_index.contains(&ineligible_child->id));
  EXPECT_FALSE(deg_graph->transform_fast_lane->id_to_index.contains(&anim_parent->id));

  /* Mix fast-lane tag (eligible_a) + non-fast-lane tag (eligible_b color): must promote eligible_a
   * into standard entry_tags and evaluate BOTH cleanly. */
  eligible_b->color[0] = 0.625f;
  DEG_id_tag_update_ex(bmain.get(), &eligible_b->id, ID_RECALC_SYNC_TO_EVAL);
  EXPECT_FALSE(deg_graph->has_fast_lane_dirty());
  EXPECT_FALSE(deg_graph->entry_tags.is_empty());

  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);

  const Object *ea = reinterpret_cast<const Object *>(DEG_get_evaluated(graph.get(), &eligible_a->id));
  const Object *eb = reinterpret_cast<const Object *>(DEG_get_evaluated(graph.get(), &eligible_b->id));
  EXPECT_FLOAT_EQ(ea->object_to_world().location().x, 3.0f);
  EXPECT_FLOAT_EQ(eb->color[0], 0.625f);

  /* Move eligible leaf_child via fast-lane, then move ineligible anim_parent via normal eval
   * (verifying valid_local_mat_epoch invalidation and accurate parent->child propagation). */
  leaf_child->loc[1] = 4.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &leaf_child->id);
  EXPECT_TRUE(deg_graph->has_fast_lane_dirty());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  const Object *elc = reinterpret_cast<const Object *>(
      DEG_get_evaluated(graph.get(), &leaf_child->id));
  EXPECT_FLOAT_EQ(elc->object_to_world().location().x, 5.0f);
  EXPECT_FLOAT_EQ(elc->object_to_world().location().y, 4.0f);

  anim_parent->loc[0] = 20.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &anim_parent->id);
  EXPECT_FALSE(deg_graph->has_fast_lane_dirty());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_FLOAT_EQ(elc->object_to_world().location().x, 20.0f);
  EXPECT_FLOAT_EQ(elc->object_to_world().location().y, 4.0f);

  /* Fast-lane tag followed by ID deletion + relations rebuild must NEVER UAF. */
  const ID *freed_id = &eligible_a->id;
  eligible_a->loc[0] = 99.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &eligible_a->id);
  EXPECT_TRUE(deg_graph->has_fast_lane_dirty());
  BKE_collection_object_remove(bmain.get(), scene->master_collection, eligible_a, false);
  BKE_id_free(bmain.get(), eligible_a);
  BKE_view_layer_need_resync_tag(view_layer);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);
  DEG_graph_tag_relations_update(graph.get());
  DEG_graph_build_from_view_layer(graph.get());
  DEG_evaluate_on_refresh(graph.get());
  DEG_ids_clear_recalc(graph.get(), false);
  EXPECT_EQ(deg_graph->find_id_node(freed_id), nullptr);
}

TEST_F(DegSparseUpdateTest, transform_fast_lane_audit_hardening_regressions)
{
  MainPtr bmain(BKE_main_new(), BKE_main_free);
  Scene *scene = BKE_id_new<Scene>(bmain.get(), "Scene");
  ViewLayer *view_layer = static_cast<ViewLayer *>(scene->view_layers.first());
  ASSERT_NE(view_layer, nullptr);

  Mesh *mesh = BKE_mesh_add(bmain.get(), "Mesh");
  Object *ob_a = BKE_object_add_only_object(bmain.get(), OB_MESH, "AuditObjA");
  ob_a->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, ob_a);
  Object *ob_b = BKE_object_add_only_object(bmain.get(), OB_MESH, "AuditObjB");
  ob_b->data = &mesh->id;
  BKE_collection_object_add(bmain.get(), scene->master_collection, ob_b);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);

  /* Active viewport graph + inactive render graph registered on the same Main. */
  GraphPtr active_graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_VIEWPORT),
                        DEG_graph_free);
  DEG_make_active(active_graph.get());
  DEG_graph_build_from_view_layer(active_graph.get());
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);

  GraphPtr render_graph(DEG_graph_new(bmain.get(), scene, view_layer, DAG_EVAL_RENDER),
                        DEG_graph_free);
  DEG_graph_build_from_view_layer(render_graph.get());
  DEG_evaluate_on_refresh(render_graph.get());
  DEG_ids_clear_recalc(render_graph.get(), false);

  Depsgraph *deg_active = reinterpret_cast<Depsgraph *>(active_graph.get());
  Depsgraph *deg_render = reinterpret_cast<Depsgraph *>(render_graph.get());

  /* 1. Inactive / DAG_EVAL_RENDER graph must NEVER enter TransformFastLane, so a worker thread
   * evaluating it never drops transforms (Cycles Persistent Data / Sequencer Prefetch). */
  ob_a->loc[0] = 17.5f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob_a->id);
  EXPECT_TRUE(deg_active->has_fast_lane_dirty());
  EXPECT_FALSE(deg_render->has_fast_lane_dirty());
  EXPECT_EQ(deg_render->transform_fast_lane, nullptr);
  EXPECT_FALSE(deg_render->entry_tags.is_empty());

  std::thread render_worker([&]() {
    DEG_evaluate_on_refresh(render_graph.get());
    DEG_ids_clear_recalc(render_graph.get(), false);
  });
  render_worker.join();
  const Object *render_eval_a = reinterpret_cast<const Object *>(
      DEG_get_evaluated(render_graph.get(), &ob_a->id));
  EXPECT_FLOAT_EQ(render_eval_a->object_to_world().location().x, 17.5f);
  EXPECT_TRUE(DEG_is_fully_evaluated(render_graph.get()));

  /* 2. Direct DEG_graph_build_from_view_layer() while fast-lane dirty_roots is non-empty must
   * promote BEFORE begin_build() nulls id_cow (zero SIGSEGV) and preserve the pending transform! */
  ASSERT_TRUE(deg_active->has_fast_lane_dirty());
  DEG_graph_build_from_view_layer(active_graph.get());
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);
  const Object *active_eval_a = reinterpret_cast<const Object *>(
      DEG_get_evaluated(active_graph.get(), &ob_a->id));
  EXPECT_FLOAT_EQ(active_eval_a->object_to_world().location().x, 17.5f);

  /* 3. DEG_ids_clear_recalc called while fast-lane root is pending clears ob_orig->id.recalc. */
  ob_a->loc[0] = 22.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob_a->id);
  EXPECT_NE(ob_a->id.recalc & ID_RECALC_TRANSFORM, 0u);
  DEG_ids_clear_recalc(active_graph.get(), false);
  EXPECT_EQ(ob_a->id.recalc, 0u);
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);
  EXPECT_FLOAT_EQ(active_eval_a->object_to_world().location().x, 22.0f);

  /* 4. DEG_make_inactive promotes pending fast-lane dirty roots cleanly so they are never lost. */
  ob_b->loc[1] = -9.0f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob_b->id);
  EXPECT_TRUE(deg_active->has_fast_lane_dirty());
  DEG_make_inactive(active_graph.get());
  EXPECT_FALSE(deg_active->has_fast_lane_dirty());
  EXPECT_FALSE(deg_active->entry_tags.is_empty());
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);
  const Object *active_eval_b = reinterpret_cast<const Object *>(
      DEG_get_evaluated(active_graph.get(), &ob_b->id));
  EXPECT_FLOAT_EQ(active_eval_b->object_to_world().location().y, -9.0f);

  /* 5. Re-activating + DEG_graph_replace_owners resets fast-lane and refreshes generation. */
  DEG_make_active(active_graph.get());
  ob_a->loc[2] = 5.5f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob_a->id);
  EXPECT_TRUE(deg_active->has_fast_lane_dirty());
  DEG_graph_replace_owners(active_graph.get(), bmain.get(), scene, view_layer);
  EXPECT_FALSE(deg_active->has_fast_lane_dirty());
  EXPECT_EQ(deg_active->transform_fast_lane, nullptr);
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);
  EXPECT_FLOAT_EQ(active_eval_a->object_to_world().location().z, 5.5f);

  /* 6. Fast-lane clears checkpoint_evaluation_aborted on evaluation. */
  deg_active->checkpoint_evaluation_aborted = true;
  ob_a->loc[2] = 8.25f;
  DEG_id_tag_update_ex_transform_only(bmain.get(), &ob_a->id);
  EXPECT_TRUE(deg_active->has_fast_lane_dirty());
  DEG_evaluate_on_refresh(active_graph.get());
  DEG_ids_clear_recalc(active_graph.get(), false);
  EXPECT_FALSE(deg_active->checkpoint_evaluation_aborted);
  EXPECT_FLOAT_EQ(active_eval_a->object_to_world().location().z, 8.25f);
}

}  // namespace blender::deg::tests
