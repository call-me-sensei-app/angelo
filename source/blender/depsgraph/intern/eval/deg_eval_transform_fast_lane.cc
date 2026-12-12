/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_transform_fast_lane.hh"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <thread>

#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_threads.hh"

#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_debug.hh"

#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/depsgraph_update.hh"
#include "intern/eval/deg_eval.h"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_factory.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

namespace blender::deg {

namespace {

constexpr uint kFastLaneAllowedRecalc = ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL |
                                        ID_RECALC_PARAMETERS | ID_RECALC_SELECT |
                                        ID_RECALC_EDITORS | ID_RECALC_TAG_FOR_UNDO;

/**
 * Verify that the transitive component-wide flushable outgoing closure of `start_comps` stays
 * strictly within `owner_id_node` and only reaches all-NOOP components (or, if `allow_self_sync`,
 * `owner_id_node`'s own `SYNCHRONIZATION` component with no further outgoing links).
 *
 * Mirrors `flush_handle_component_node` in `deg_eval_flush.cc`, which marks every sibling
 * operation in a reached component dirty and ORs `factory->id_recalc_tag()` into `id_cow->recalc`.
 * When `out_flushed_recalc_mask` is non-null, accumulates the exact recalc tag bitmask for every
 * reached self component.
 */
bool closure_is_self_contained_noop(const IDNode *owner_id_node,
                                    Span<const ComponentNode *> start_comps,
                                    const bool allow_self_sync,
                                    uint32_t *out_flushed_recalc_mask = nullptr)
{
  Vector<const ComponentNode *, 8> visited_comps;
  Vector<const OperationNode *, 16> stack;
  int visited_ops_count = 0;

  auto enqueue_comp = [&](const ComponentNode *comp) -> bool {
    if (comp == nullptr || comp->owner != owner_id_node) {
      return false;
    }
    if (comp->type == NodeType::SYNCHRONIZATION) {
      if (!allow_self_sync) {
        return false;
      }
      for (const OperationNode *op : comp->operations) {
        if (!op->outlinks.is_empty()) {
          return false;
        }
      }
      return true;
    }
    if (comp->type == NodeType::BONE) {
      return false;
    }
    if (visited_comps.contains(comp)) {
      return true;
    }
    visited_comps.append(comp);
    if (out_flushed_recalc_mask != nullptr) {
      const DepsNodeFactory *factory = type_get_factory(comp->type);
      if (factory != nullptr) {
        *out_flushed_recalc_mask |= uint32_t(factory->id_recalc_tag());
      }
    }
    for (const OperationNode *op : comp->operations) {
      if (!op->is_noop()) {
        return false;
      }
      if (++visited_ops_count > 64) {
        return false;
      }
      stack.append(op);
    }
    return true;
  };

  for (const ComponentNode *comp : start_comps) {
    if (comp != nullptr && !enqueue_comp(comp)) {
      return false;
    }
  }

  while (!stack.is_empty()) {
    const OperationNode *cur = stack.pop_last();
    for (const Relation *rel : cur->outlinks) {
      if (rel->flag & RELATION_FLAG_NO_FLUSH) {
        continue;
      }
      if (rel->to->type != NodeType::OPERATION) {
        return false;
      }
      const OperationNode *to_op = static_cast<const OperationNode *>(rel->to);
      if (!enqueue_comp(to_op->owner)) {
        return false;
      }
    }
  }
  return true;
}

bool object_passes_runtime_guards(const FastLaneNode &n)
{
  const Object *ob_orig = n.ob_orig;
  const Object *ob_cow = n.ob_cow;
  if (!n.tfm_comp->affects_visible_id) {
    return false;
  }
  if (n.id_node->is_cow_explicitly_tagged ||
      n.id_node->need_full_cow_sync.load(std::memory_order_acquire))
  {
    return false;
  }
  if (!deg_eval_copy_is_expanded(n.id_node->id_cow)) {
    return false;
  }
  if ((n.id_node->id_cow->recalc & ~kFastLaneAllowedRecalc) != 0) {
    return false;
  }
  if (ob_orig->mode != OB_MODE_OBJECT || ob_cow->mode != OB_MODE_OBJECT) {
    return false;
  }
  if (ob_orig->runtime->sculpt_session != nullptr || ob_cow->runtime->sculpt_session != nullptr) {
    return false;
  }
  if ((ob_orig->transflag & OB_DUPLI) != 0 || (ob_cow->transflag & OB_DUPLI) != 0) {
    return false;
  }
  if (ob_orig->parent != n.expected_parent_orig || ob_cow->parent != n.expected_parent_cow) {
    return false;
  }
  if (ob_orig->parent != nullptr &&
      ((ob_orig->partype & PARTYPE) != PAROBJECT || (ob_cow->partype & PARTYPE) != PAROBJECT ||
       ob_orig->parent->type == OB_CURVES_LEGACY))
  {
    return false;
  }
  if (n.expected_parent_cow != nullptr && !deg_eval_copy_is_expanded(&n.expected_parent_cow->id)) {
    return false;
  }
  if (!ob_orig->constraints.is_empty() || ob_orig->adt != nullptr ||
      ob_orig->rigidbody_object != nullptr || !ob_orig->particlesystem.is_empty())
  {
    return false;
  }
  return true;
}

void delta_sync_object_transform(Object *ob_cow, const Object *ob_orig)
{
  BKE_object_tfm_copy(ob_cow, ob_orig);
  ob_cow->rotmode = ob_orig->rotmode;
  memcpy(ob_cow->parentinv, ob_orig->parentinv, sizeof(ob_cow->parentinv));
  ob_cow->flag = ob_orig->flag;
  ob_cow->protectflag = ob_orig->protectflag;
  ob_cow->trackflag = ob_orig->trackflag;
  ob_cow->upflag = ob_orig->upflag;
  ob_cow->par1 = ob_orig->par1;
  ob_cow->par2 = ob_orig->par2;
  ob_cow->par3 = ob_orig->par3;
  ob_cow->parent_bone_head_tail_factor = ob_orig->parent_bone_head_tail_factor;
  constexpr int kEvalTransflags = OB_NEG_SCALE | OB_DUPLIPARTS;
  ob_cow->transflag = eObject_TransFlag((ob_cow->transflag & kEvalTransflags) |
                                        (ob_orig->transflag & ~kEvalTransflags));
}

bool graph_allows_fast_lane(const Depsgraph *graph, const bool check_is_evaluating = true)
{
  if (!BLI_thread_is_main()) {
    return false;
  }
  /* Only the active viewport graph is strictly main-thread-owned; render, preview, compositor,
   * and sequencer graphs can be evaluated by worker threads and stay on standard entry_tags. */
  if (graph->bmain == nullptr || !graph->is_active || graph->mode != DAG_EVAL_VIEWPORT) {
    return false;
  }
  if (graph->need_update_relations || graph->need_update_nodes_visibility ||
      graph->need_tag_id_on_graph_visibility_update ||
      graph->need_tag_id_on_graph_visibility_time_update)
  {
    return false;
  }
  if ((check_is_evaluating && graph->is_evaluating.load(std::memory_order_acquire)) ||
      graph->has_pending_off_thread_entry_tags.load(std::memory_order_acquire) ||
      graph->has_untracked_dirty_ops.load(std::memory_order_acquire))
  {
    return false;
  }
  if (graph->time_source != nullptr && graph->time_source->tagged_for_update) {
    return false;
  }
  if (!graph->entry_tags.is_empty() || !graph->dirty_operations.is_empty()) {
    return false;
  }
  if (DEG_checkpoint_runtime_is_active(graph->bmain)) {
    return false;
  }
  const int debug_flags = DEG_debug_flags_get(reinterpret_cast<const ::blender::Depsgraph *>(graph));
  if (debug_flags & (G_DEBUG_DEPSGRAPH_TAG | G_DEBUG_DEPSGRAPH_EVAL | G_DEBUG_DEPSGRAPH_TIME)) {
    return false;
  }
  return true;
}

}  // namespace

void compile_transform_fast_lane(Depsgraph *graph)
{
  BLI_assert(BLI_thread_is_main());
  graph->transform_fast_lane.reset();
  graph->transform_fast_lane_compiled = true;

  if (graph->need_update_relations || graph->bmain == nullptr || !graph->is_active ||
      graph->mode != DAG_EVAL_VIEWPORT)
  {
    return;
  }

  /* Verify no ID has left `graph->bmain` since the graph was built before dereferencing any
   * `id_node->id_orig` pointer (eliminates lazy-compile UAF if an ID was removed without
   * tagging relations update). */
  const uint64_t current_gen =
      graph->bmain->angelo_id_free_generation.load(std::memory_order_acquire);
  if (current_gen != graph->built_id_free_generation) {
    return;
  }

  struct Candidate {
    IDNode *id_node = nullptr;
    Object *ob_orig = nullptr;
    Object *ob_cow = nullptr;
    ComponentNode *tfm_comp = nullptr;
    OperationNode *tfm_op = nullptr;
    OperationNode *cow_op = nullptr;
    ComponentNode *params_comp = nullptr;
    Object *expected_parent_orig = nullptr;
    Object *expected_parent_cow = nullptr;
    uint32_t propagated_recalc_flags = ID_RECALC_TRANSFORM;
    bool has_parameters_comp = false;
    bool has_sync_comp = false;
    bool eligible = false;
    int32_t parent_cand_idx = -1;
    Vector<int32_t, 4> child_cand_indices;
  };

  Vector<Candidate> cands;
  Map<const ID *, int32_t> id_to_cand;
  cands.reserve(graph->id_nodes.size());

  /* Pass 1: identify locally eligible collapsed-transform Objects. */
  for (IDNode *id_node : graph->id_nodes) {
    if (id_node->id_type != ID_OB || id_node->id_orig == nullptr || id_node->id_cow == nullptr) {
      continue;
    }
    Object *ob_orig = id_cast<Object *>(id_node->id_orig);
    Object *ob_cow = id_cast<Object *>(id_node->id_cow);

    if (!ob_orig->constraints.is_empty() || ob_orig->adt != nullptr ||
        ob_orig->rigidbody_object != nullptr || !ob_orig->particlesystem.is_empty())
    {
      continue;
    }
    if (ob_orig->mode != OB_MODE_OBJECT || ob_orig->runtime->sculpt_session != nullptr ||
        (ob_orig->transflag & OB_DUPLI) != 0)
    {
      continue;
    }
    if (ob_orig->parent != nullptr) {
      if ((ob_orig->partype & PARTYPE) != PAROBJECT ||
          ob_orig->parent->type == OB_CURVES_LEGACY)
      {
        continue;
      }
    }
    if (id_node->find_component(NodeType::POINT_CACHE) != nullptr) {
      continue;
    }

    ComponentNode *tfm_comp = id_node->find_component(NodeType::TRANSFORM);
    if (tfm_comp == nullptr || !tfm_comp->is_collapsed || tfm_comp->operations.size() != 1 ||
        tfm_comp->entry_operation == nullptr)
    {
      continue;
    }

    /* Verify COPY_ON_EVAL exists with a single operation and has no flushable cross-ID or
     * non-NOOP/non-transform outlinks (e.g. a downstream ID depending directly on ob:COPY_ON_EVAL). */
    ComponentNode *cow_comp = id_node->find_component(NodeType::COPY_ON_EVAL);
    OperationNode *cow_op = (cow_comp != nullptr && cow_comp->operations.size() == 1) ?
                                cow_comp->find_operation(OperationCode::COPY_ON_EVAL) :
                                nullptr;
    if (cow_op == nullptr) {
      continue;
    }
    {
      bool cow_ok = true;
      for (const Relation *rel : cow_op->outlinks) {
        if (rel->flag & RELATION_FLAG_NO_FLUSH) {
          continue;
        }
        if (rel->to->type != NodeType::OPERATION) {
          cow_ok = false;
          break;
        }
        const OperationNode *to_op = static_cast<const OperationNode *>(rel->to);
        if (to_op->owner->owner != id_node) {
          cow_ok = false;
          break;
        }
        if (to_op == tfm_comp->entry_operation ||
            (to_op->owner->type == NodeType::SYNCHRONIZATION && to_op->outlinks.is_empty()))
        {
          continue;
        }
        if (!closure_is_self_contained_noop(id_node, {to_op->owner}, true)) {
          cow_ok = false;
          break;
        }
      }
      if (!cow_ok) {
        continue;
      }
    }

    /* Verify PARAMETERS component (if present) has only NOOP ops with self-contained NOOP closure
     * (automatically rejects any object read by a SINGLE_PROP driver variable). */
    ComponentNode *params_comp = id_node->find_component(NodeType::PARAMETERS);
    if (params_comp != nullptr &&
        !closure_is_self_contained_noop(id_node, {params_comp}, false))
    {
      continue;
    }

    Object *expected_parent_cow = nullptr;
    if (ob_orig->parent != nullptr) {
      IDNode *parent_id_node = graph->find_id_node(&ob_orig->parent->id);
      if (parent_id_node == nullptr || parent_id_node->id_type != ID_OB ||
          parent_id_node->id_cow == nullptr)
      {
        continue;
      }
      expected_parent_cow = id_cast<Object *>(parent_id_node->id_cow);
    }

    Candidate cand;
    cand.id_node = id_node;
    cand.ob_orig = ob_orig;
    cand.ob_cow = ob_cow;
    cand.tfm_comp = tfm_comp;
    cand.tfm_op = tfm_comp->entry_operation;
    cand.cow_op = cow_op;
    cand.params_comp = params_comp;
    cand.expected_parent_orig = ob_orig->parent;
    cand.expected_parent_cow = expected_parent_cow;
    cand.has_parameters_comp = (params_comp != nullptr);
    cand.has_sync_comp = (id_node->find_component(NodeType::SYNCHRONIZATION) != nullptr);
    cand.eligible = true;

    const int32_t cand_idx = int32_t(cands.size());
    id_to_cand.add_new(id_node->id_orig, cand_idx);
    cands.append(std::move(cand));
  }

  if (cands.is_empty()) {
    return;
  }

  /* Pass 2: validate `tfm_op->outlinks` for every candidate. Every flushable outlink must go ONLY
   * to: (a) self SYNCHRONIZATION, (b) self NOOP closure, or (c) a direct PAROBJECT child's
   * TRANSFORM that is also a candidate. Any other consumer marks this candidate ineligible. */
  Vector<int32_t> prune_stack;
  for (int32_t i = 0; i < int32_t(cands.size()); i++) {
    Candidate &cand = cands[i];
    if (cand.expected_parent_orig != nullptr) {
      cand.parent_cand_idx = id_to_cand.lookup_default(&cand.expected_parent_orig->id, -1);
    }

    bool outlinks_ok = true;
    for (const Relation *rel : cand.tfm_op->outlinks) {
      if (rel->flag & RELATION_FLAG_NO_FLUSH) {
        continue;
      }
      if (rel->to->type != NodeType::OPERATION) {
        outlinks_ok = false;
        break;
      }
      const OperationNode *to_op = static_cast<const OperationNode *>(rel->to);
      const ComponentNode *to_comp = to_op->owner;
      const IDNode *to_id_node = to_comp->owner;

      if (to_id_node == cand.id_node) {
        if (to_comp->type == NodeType::SYNCHRONIZATION) {
          for (const OperationNode *sync_op : to_comp->operations) {
            if (!sync_op->outlinks.is_empty()) {
              outlinks_ok = false;
              break;
            }
          }
          if (!outlinks_ok) {
            break;
          }
          continue;
        }
        if (closure_is_self_contained_noop(
                cand.id_node, {to_comp}, true, &cand.propagated_recalc_flags))
        {
          continue;
        }
        outlinks_ok = false;
        break;
      }

      /* Cross-ID outlink: allowed ONLY if `to_id_node` is a candidate direct PAROBJECT child. */
      if (to_comp->type != NodeType::TRANSFORM) {
        outlinks_ok = false;
        break;
      }
      const int32_t child_idx = id_to_cand.lookup_default(to_id_node->id_orig, -1);
      if (child_idx < 0 || cands[child_idx].expected_parent_orig != cand.ob_orig ||
          to_op != cands[child_idx].tfm_op)
      {
        outlinks_ok = false;
        break;
      }
      if (!cand.child_cand_indices.contains(child_idx)) {
        cand.child_cand_indices.append(child_idx);
      }
    }

    if (!outlinks_ok) {
      cand.eligible = false;
      prune_stack.append(i);
    }
  }

  /* Pass 3: fixed-point bottom-up pruning. If a child became ineligible, its parent MUST also be
   * ineligible so moving the parent runs the full depsgraph to reach the ineligible child. */
  while (!prune_stack.is_empty()) {
    const int32_t bad_idx = prune_stack.pop_last();
    const int32_t p_idx = cands[bad_idx].parent_cand_idx;
    if (p_idx >= 0 && cands[p_idx].eligible) {
      cands[p_idx].eligible = false;
      prune_stack.append(p_idx);
    }
  }

  /* Pass 4: lay out all surviving eligible trees in DFS preorder. Detect/reject any cycle. */
  auto lane = std::make_unique<TransformFastLane>();
  Vector<uint8_t> visit_state(cands.size(), 0); /* 0=unvisited, 1=on-stack, 2=done */

  auto dfs_emit = [&](auto &self, const int32_t cand_idx, const int32_t parent_lane_idx) -> void {
    BLI_assert(visit_state[cand_idx] == 0);
    visit_state[cand_idx] = 1;

    const Candidate &cand = cands[cand_idx];
    const uint32_t my_idx = uint32_t(lane->nodes.size());

    FastLaneNode node;
    node.id_node = cand.id_node;
    node.ob_orig = cand.ob_orig;
    node.ob_cow = cand.ob_cow;
    node.tfm_comp = cand.tfm_comp;
    node.tfm_op = cand.tfm_op;
    node.cow_op = cand.cow_op;
    node.params_comp = cand.params_comp;
    node.expected_parent_orig = cand.expected_parent_orig;
    node.expected_parent_cow = cand.expected_parent_cow;
    node.parent_idx = parent_lane_idx;
    node.subtree_begin = my_idx;
    node.subtree_end = my_idx + 1;
    node.propagated_recalc_flags = cand.propagated_recalc_flags;
    node.has_parameters_comp = cand.has_parameters_comp;
    node.has_sync_comp = cand.has_sync_comp;

    lane->nodes.append(node);
    lane->id_to_index.add_new(cand.id_node->id_orig, my_idx);
    cand.id_node->fast_lane_tfm_comp = cand.tfm_comp;

    for (const int32_t child_cand_idx : cand.child_cand_indices) {
      if (cands[child_cand_idx].eligible && visit_state[child_cand_idx] == 0) {
        self(self, child_cand_idx, int32_t(my_idx));
      }
    }

    lane->nodes[my_idx].subtree_end = uint32_t(lane->nodes.size());
    visit_state[cand_idx] = 2;
  };

  /* Emit roots first (either unparented or parented to a non-eligible parent). */
  for (int32_t i = 0; i < int32_t(cands.size()); i++) {
    if (!cands[i].eligible || visit_state[i] != 0) {
      continue;
    }
    const int32_t p_idx = cands[i].parent_cand_idx;
    if (p_idx < 0 || !cands[p_idx].eligible) {
      dfs_emit(dfs_emit, i, -1);
    }
  }

  if (lane->nodes.is_empty()) {
    return;
  }

  lane->dirty_mark.resize(lane->nodes.size(), 0);
  lane->built_id_free_generation = current_gen;
  graph->transform_fast_lane = std::move(lane);
}

void invalidate_transform_fast_lane_local_cache(Depsgraph *graph)
{
  if (graph->transform_fast_lane != nullptr) {
    graph->transform_fast_lane->valid_local_mat_epoch++;
  }
}

bool transform_fast_lane_id_is_dirty(const Depsgraph *graph, const ID *id_orig)
{
  if (graph == nullptr || id_orig == nullptr || !graph->has_fast_lane_dirty()) {
    return false;
  }
  if (!BLI_thread_is_main()) {
    return true;
  }
  const TransformFastLane *lane = graph->transform_fast_lane.get();
  if (lane == nullptr) {
    return false;
  }
  uint32_t lane_idx;
  if (lane->last_id == id_orig) {
    lane_idx = lane->last_index;
  }
  else {
    lane_idx = lane->id_to_index.lookup_default(id_orig, UINT32_MAX);
    if (lane_idx == UINT32_MAX) {
      return false;
    }
  }
  for (int32_t cur = int32_t(lane_idx); cur >= 0; cur = lane->nodes[cur].parent_idx) {
    if (lane->dirty_mark[cur] != 0) {
      return true;
    }
  }
  return false;
}

void promote_transform_fast_lane_to_entry_tags(Depsgraph *graph)
{
  if (!BLI_thread_is_main()) {
    return;
  }
  TransformFastLane *lane = graph->transform_fast_lane.get();
  if (lane == nullptr || lane->dirty_roots.is_empty()) {
    return;
  }
  graph->id_type_updated[INDEX_ID_OB] = 1;
  /* Move pending dirty roots into standard `entry_tags` using ONLY graph-owned node pointers
   * (never dereferencing `ob_orig`, which may have been freed prior to `begin_build()`). */
  for (const uint32_t idx : lane->dirty_roots) {
    FastLaneNode &n = lane->nodes[idx];
    lane->dirty_mark[idx] = 0;
    if (n.id_node->id_cow != nullptr) {
      n.id_node->id_cow->recalc |= ID_RECALC_TRANSFORM;
    }
    n.tfm_op->tag_update(graph, DEG_UPDATE_SOURCE_USER_EDIT);
    if (n.cow_op != nullptr) {
      n.cow_op->tag_update(graph, DEG_UPDATE_SOURCE_USER_EDIT);
    }
    if (n.params_comp != nullptr) {
      if (n.id_node->id_cow != nullptr) {
        n.id_node->id_cow->recalc |= ID_RECALC_PARAMETERS;
      }
      n.params_comp->tag_update(graph, DEG_UPDATE_SOURCE_USER_EDIT);
    }
    graph->mark_id_node_dirty(n.id_node);
  }
  lane->dirty_roots.clear();
}

bool try_tag_transform_fast_lane(Main * /*bmain*/, Depsgraph *graph, ID *id)
{
  if (graph == nullptr || id == nullptr || id->id_type() != ID_OB) {
    return false;
  }
  if (!graph_allows_fast_lane(graph)) {
    return false;
  }
  if (!graph->transform_fast_lane_compiled) {
    compile_transform_fast_lane(graph);
  }
  TransformFastLane *lane = graph->transform_fast_lane.get();
  if (lane == nullptr) {
    return false;
  }
  if (graph->bmain == nullptr ||
      graph->bmain->angelo_id_free_generation.load(std::memory_order_acquire) !=
          lane->built_id_free_generation)
  {
    promote_transform_fast_lane_to_entry_tags(graph);
    graph->transform_fast_lane.reset();
    return false;
  }

  uint32_t lane_idx;
  if (lane->last_id == id) {
    lane_idx = lane->last_index;
  }
  else {
    lane_idx = lane->id_to_index.lookup_default(id, UINT32_MAX);
    if (lane_idx == UINT32_MAX) {
      promote_transform_fast_lane_to_entry_tags(graph);
      return false;
    }
    lane->last_id = id;
    lane->last_index = lane_idx;
  }

  const FastLaneNode &node = lane->nodes[lane_idx];
  if (!object_passes_runtime_guards(node)) {
    promote_transform_fast_lane_to_entry_tags(graph);
    return false;
  }

  graph->id_type_updated[INDEX_ID_OB] = 1;
  if (graph->is_active) {
    id->recalc |= ID_RECALC_TRANSFORM;
  }
  graph->mark_id_node_dirty(node.id_node);

  if (lane->dirty_mark[lane_idx] == 0) {
    lane->dirty_mark[lane_idx] = 1;
    lane->dirty_roots.append(lane_idx);
  }
  return true;
}

bool try_evaluate_transform_fast_lane(Depsgraph *graph)
{
  TransformFastLane *lane = graph->transform_fast_lane.get();
  if (lane == nullptr || lane->dirty_roots.is_empty()) {
    return false;
  }

  if (graph->bmain == nullptr ||
      graph->bmain->angelo_id_free_generation.load(std::memory_order_acquire) !=
          lane->built_id_free_generation)
  {
    promote_transform_fast_lane_to_entry_tags(graph);
    graph->transform_fast_lane.reset();
    return false;
  }

  if (!graph_allows_fast_lane(graph, true) || graph->scene_cow == nullptr ||
      !deg_eval_copy_is_expanded(&graph->scene_cow->id) ||
      (graph->scene_cow->id.recalc & ID_RECALC_SYNC_TO_EVAL) != 0)
  {
    promote_transform_fast_lane_to_entry_tags(graph);
    return false;
  }

  /* Publish `is_evaluating = true` before inspecting/mutating `ob_cow` and `id_cow->recalc` so
   * any concurrent off-main-thread `DEG_id_tag_update` takes its `is_evaluating` early-return
   * instead of racing on `id_cow->recalc` or `need_full_cow_sync`. Drain any tagger that had
   * already passed its `is_evaluating` check before our seq_cst store, then re-check off-thread
   * flags so both the pre-publish and in-flight race windows are closed. */
  graph->is_evaluating.store(true, std::memory_order_seq_cst);
  while (graph->active_tag_writers.load(std::memory_order_acquire) != 0) {
    std::this_thread::yield();
  }
  if (graph->has_pending_off_thread_entry_tags.load(std::memory_order_seq_cst) ||
      graph->has_untracked_dirty_ops.load(std::memory_order_seq_cst) ||
      graph->has_untracked_recalc_ids.load(std::memory_order_seq_cst))
  {
    graph->is_evaluating.store(false, std::memory_order_release);
    promote_transform_fast_lane_to_entry_tags(graph);
    return false;
  }

  /* Sort multiple dirty roots in ascending DFS-preorder index so any edited parent is always
   * processed before its edited descendants. */
  if (lane->dirty_roots.size() > 1) {
    std::sort(lane->dirty_roots.begin(), lane->dirty_roots.end());
  }

  /* Phase 1: atomic read-only runtime guard check over all dirty subtrees. Coalesce overlapping
   * DFS intervals so nested dirty roots never re-validate already-checked descendants. If ANY
   * node fails, promote all roots back to `entry_tags` before mutating anything. */
  uint32_t validated_end = 0;
  for (const uint32_t root_idx : lane->dirty_roots) {
    const FastLaneNode &root = lane->nodes[root_idx];
    if (root.subtree_end <= validated_end) {
      continue;
    }
    const uint32_t check_begin = std::max(root.subtree_begin, validated_end);
    for (uint32_t i = check_begin; i < root.subtree_end; i++) {
      if (!object_passes_runtime_guards(lane->nodes[i])) {
        graph->is_evaluating.store(false, std::memory_order_release);
        promote_transform_fast_lane_to_entry_tags(graph);
        return false;
      }
    }
    validated_end = root.subtree_end;
  }

  /* Phase 2: execute flat contiguous DFS-preorder evaluation. */
  graph->checkpoint_evaluation_aborted = false;
  ::blender::Depsgraph *deg_ptr = reinterpret_cast<::blender::Depsgraph *>(graph);
  const uint64_t update_count = deg_next_update_count();
  graph->update_count = update_count;
  const uint64_t local_epoch = lane->valid_local_mat_epoch;
  const bool is_active = graph->is_active;

  DEGEditorUpdateContext update_ctx{};
  update_ctx.bmain = graph->bmain;
  update_ctx.depsgraph = deg_ptr;
  update_ctx.scene = graph->scene;
  update_ctx.view_layer = graph->view_layer;
  const bool run_editor_id_cb = is_active && deg_editors_id_update_is_set();
  Vector<ID *, 32> editor_update_ids;

  graph->id_type_updated[INDEX_ID_OB] = 1;

  for (const uint32_t root_idx : lane->dirty_roots) {
    const FastLaneNode &root = lane->nodes[root_idx];
    if (root.last_eval_count == update_count) {
      /* Already evaluated as part of an ancestor root's subtree in this pass. */
      continue;
    }

    for (uint32_t i = root.subtree_begin; i < root.subtree_end; i++) {
      FastLaneNode &n = lane->nodes[i];
      n.last_eval_count = update_count;

      const bool is_directly_dirty = (lane->dirty_mark[i] != 0);
      Object *ob_orig = n.ob_orig;
      Object *ob_cow = n.ob_cow;

      if (is_directly_dirty) {
        delta_sync_object_transform(ob_cow, ob_orig);
      }

      if (n.expected_parent_cow == nullptr) {
        /* Unparented root: check pure-translation fast-path (zero trig, zero multiply, exact
         * analytical inverse T(-tx, -ty, -tz)). */
        const bool pure_translation =
            (ob_cow->rotmode > 0) &&
            (ob_cow->rot[0] == 0.0f && ob_cow->rot[1] == 0.0f && ob_cow->rot[2] == 0.0f) &&
            (ob_cow->drot[0] == 0.0f && ob_cow->drot[1] == 0.0f && ob_cow->drot[2] == 0.0f) &&
            (ob_cow->scale[0] == 1.0f && ob_cow->scale[1] == 1.0f && ob_cow->scale[2] == 1.0f) &&
            (ob_cow->dscale[0] == 1.0f && ob_cow->dscale[1] == 1.0f &&
             ob_cow->dscale[2] == 1.0f);
        if (pure_translation) {
          const float tx = ob_cow->loc[0] + ob_cow->dloc[0];
          const float ty = ob_cow->loc[1] + ob_cow->dloc[1];
          const float tz = ob_cow->loc[2] + ob_cow->dloc[2];
          float (*mat)[4] = ob_cow->runtime->object_to_world.ptr();
          float (*inv)[4] = ob_cow->runtime->world_to_object.ptr();
          unit_m4(mat);
          mat[3][0] = tx;
          mat[3][1] = ty;
          mat[3][2] = tz;
          unit_m4(inv);
          if (std::isfinite(tx) && std::isfinite(ty) && std::isfinite(tz)) {
            inv[3][0] = -tx;
            inv[3][1] = -ty;
            inv[3][2] = -tz;
          }
          ob_cow->transflag &= ~OB_NEG_SCALE;
          ob_cow->runtime->last_update_transform = update_count;
        }
        else {
          BKE_object_to_mat4(ob_cow, ob_cow->runtime->object_to_world.ptr());
          BKE_object_eval_transform_final(deg_ptr, ob_cow);
        }
      }
      else {
        /* Plain PAROBJECT child: reuse cached local_mat when the child itself was not edited. */
        if (is_directly_dirty || n.local_mat_epoch != local_epoch) {
          BKE_object_to_mat4(ob_cow, n.cached_local_mat);
          n.local_mat_epoch = local_epoch;
        }
        const float (*par_mat)[4] = n.expected_parent_cow->object_to_world().ptr();
        float tmat[4][4];
        mul_m4_m4m4(tmat, par_mat, ob_cow->parentinv);
        mul_m4_m4m4(ob_cow->runtime->object_to_world.ptr(), tmat, n.cached_local_mat);
        copy_v3_v3(ob_cow->runtime->parent_display_origin, par_mat[3]);
        BKE_object_eval_transform_final(deg_ptr, ob_cow);
      }

      if (is_active && n.has_sync_comp) {
        ob_orig->base_flag = ob_cow->base_flag;
        ob_orig->base_local_view_bits = ob_cow->base_local_view_bits;
        copy_m4_m4(ob_orig->runtime->object_to_world.ptr(), ob_cow->object_to_world().ptr());
        copy_m4_m4(ob_orig->runtime->world_to_object.ptr(), ob_cow->world_to_object().ptr());
        ob_orig->transflag = ob_cow->transflag;
        ob_orig->flag = ob_cow->flag;
      }

      /* Maintain exact recalc flags & user-modified tracking matching standard flush+eval. */
      IDNode *id_node = n.id_node;
      if (!id_node->is_user_modified) {
        id_node->fast_lane_only_tfm_modified = true;
      }
      id_node->is_user_modified = true;
      n.tfm_comp->is_user_modified = true;

      if (is_directly_dirty) {
        ob_cow->id.recalc |= ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL |
                             (n.has_parameters_comp ? ID_RECALC_PARAMETERS : 0) |
                             n.propagated_recalc_flags;
      }
      else {
        ob_cow->id.recalc |= n.propagated_recalc_flags;
      }

      if (!id_node->in_dirty_ids) {
        id_node->in_dirty_ids = true;
        graph->dirty_id_nodes.append(id_node);
      }

      if (run_editor_id_cb) {
        editor_update_ids.append(&ob_orig->id);
      }

      /* Record evaluated Object* into the monotonic delta ring for O(K) downstream render sync. */
      const uint32_t ring_slot = uint32_t(graph->transform_delta_write_seq &
                                          (Depsgraph::kTransformFastLaneDeltaRingSize - 1));
      graph->transform_delta_ring[ring_slot] = {ob_cow, update_count};
      graph->transform_delta_write_seq++;
    }
  }

  for (const uint32_t root_idx : lane->dirty_roots) {
    lane->dirty_mark[root_idx] = 0;
  }
  lane->dirty_roots.clear();
  graph->is_evaluating.store(false, std::memory_order_release);

  /* Invoke editor ID update callbacks AFTER clearing `dirty_roots` and releasing `is_evaluating`
   * so re-entrant callbacks (e.g. VSE `relations_invalidate_cache` tagging `ID_RECALC_SEQUENCER_STRIPS`)
   * never invalidate the `dirty_roots` iterator or drop sibling updates. */
  for (ID *updated_id : editor_update_ids) {
    deg_editors_id_update(&update_ctx, updated_id);
  }

  return true;
}

}  // namespace blender::deg
