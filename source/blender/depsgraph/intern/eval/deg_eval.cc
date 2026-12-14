/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Evaluation engine entry-points for Depsgraph Engine.
 */

#include <atomic>
#include <cstdint>

#include "intern/eval/deg_eval.h"

#include "BLI_function_ref.hh"
#include "BLI_gsqueue.hh"
#include "BLI_task_c.hh"
#include "BLI_time.hh"

#include "BKE_global.hh"
#include "BKE_callbacks.hh"

#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#ifdef WITH_PYTHON
#  include "BPY_extern.hh"
#endif

#include "atomic_ops.h"

#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/depsgraph_tag.hh"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/eval/deg_eval_flush.h"
#include "intern/eval/deg_eval_stats.h"
#include "intern/eval/deg_eval_transform_fast_lane.hh"
#include "intern/eval/deg_eval_visibility.h"
#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg {

namespace {

struct DepsgraphEvalState;

void deg_task_run_func(TaskPool *pool, void *taskdata);

void schedule_children(DepsgraphEvalState *state,
                       OperationNode *node,
                       FunctionRef<void(OperationNode *node)> schedule_fn);

/* Denotes which part of dependency graph is being evaluated. */
enum class EvaluationStage {
  /* Stage 1: Only Copy-on-Write operations are to be evaluated, prior to anything else.
   * This allows other operations to access its dependencies when there is a dependency cycle
   * involved. */
  COPY_ON_EVAL,

  /* Evaluate actual ID nodes visibility based on the current state of animation and drivers. */
  DYNAMIC_VISIBILITY,

  /* Threaded evaluation of all possible operations. */
  THREADED_EVALUATION,

  /* Workaround for areas which can not be evaluated in threads.
   *
   * For example, meta-balls, which are iterating over all bases and are requesting dupli-lists
   * to see whether there are meta-balls inside. */
  SINGLE_THREADED_WORKAROUND,
};

struct DepsgraphEvalState {
  Depsgraph *graph;
  bool do_stats;
  EvaluationStage stage;
  bool need_update_pending_parents = true;
  bool need_single_thread_pass = false;
};

void evaluate_node(const DepsgraphEvalState *state, OperationNode *operation_node)
{
  blender::Depsgraph *depsgraph = reinterpret_cast<blender::Depsgraph *>(state->graph);

  if (DEG_checkpoint_runtime_is_active(state->graph->bmain) &&
      !BKE_checkpoint_callback_observation_valid()) {
    state->graph->checkpoint_evaluation_aborted = true;
    return;
  }
  /* Sanity checks. */
  BLI_assert_msg(!operation_node->is_noop(), "NOOP nodes should not actually be scheduled");
  /* Perform operation. */
  if (state->do_stats) {
    const double start_time = BLI_time_now_seconds();
    operation_node->evaluate(depsgraph);
    const double elapsed = BLI_time_now_seconds() - start_time;
    BLI_spin_lock(&state->graph->lock);
    if (!state->graph->node_eval_times) {
      state->graph->node_eval_times = std::make_unique<Map<const Node *, double>>();
    }
    state->graph->node_eval_times->lookup_or_add(operation_node, 0.0) += elapsed;
    BLI_spin_unlock(&state->graph->lock);
  }
  else {
    operation_node->evaluate(depsgraph);
  }

  /* An individual callback inside this operation may have edited live Sculpt runtime.
   * Restore its prepared values after native work returns, before a containing Python
   * callback resumes and records a later witness. The hook requires the actual no-worker
   * receipt and invokes no evaluation or callbacks. Ordinary evaluation has no hook. */
  if (!DEG_checkpoint_runtime_operation_boundary(state->graph->bmain)) {
    state->graph->checkpoint_evaluation_aborted = true;
    return;
  }

  /* Clear the flag early on, allowing partial updates without re-evaluating the same node multiple
   * times.
   * This is a thread-safe modification as the node's flags are only read for a non-scheduled nodes
   * and this node has been scheduled. */
  if (DEG_checkpoint_runtime_is_active(state->graph->bmain) &&
      !BKE_checkpoint_callback_observation_valid()) {
    state->graph->checkpoint_evaluation_aborted = true;
    return; /* Preserve pending tags and stop every subsequent scheduled operation. */
  }
  operation_node->flag &= ~DEPSOP_FLAG_CLEAR_ON_EVAL;
}

void deg_task_run_func(TaskPool *pool, void *taskdata)
{
  void *userdata_v = BLI_task_pool_user_data(pool);
  DepsgraphEvalState *state = static_cast<DepsgraphEvalState *>(userdata_v);

  /* Evaluate node. */
  OperationNode *operation_node = reinterpret_cast<OperationNode *>(taskdata);
  evaluate_node(state, operation_node);

  /* Schedule children. */
  schedule_children(state, operation_node, [&](OperationNode *node) {
    BLI_task_pool_push(pool, deg_task_run_func, node, false, nullptr);
  });
}

bool check_operation_node_visible(const DepsgraphEvalState *state, OperationNode *op_node)
{
  const ComponentNode *comp_node = op_node->owner;
  /* Special case for copy-on-eval component: it is to be always evaluated, to keep copied
   * "database" in a consistent state. */
  if (comp_node->type == NodeType::COPY_ON_EVAL) {
    return true;
  }

  /* Special case for dynamic visibility pass: the actual visibility is not yet known, so limit to
   * only operations which affects visibility. */
  if (state->stage == EvaluationStage::DYNAMIC_VISIBILITY) {
    return op_node->flag & OperationFlag::DEPSOP_FLAG_AFFECTS_VISIBILITY;
  }

  return comp_node->affects_visible_id;
}

void calculate_pending_parents_for_node(const DepsgraphEvalState *state, OperationNode *node)
{
  /* Update counters, applies for both visible and invisible IDs. */
  node->num_links_pending = 0;
  node->scheduled = false;
  /* No need to bother with anything if node is not tagged for update. */
  if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
    return;
  }
  /* Check visibility after the update flag to avoid accessing the owning component for the many
   * operations that stay unchanged during a sparse update. */
  if (!check_operation_node_visible(state, node)) {
    return;
  }
  for (Relation *rel : node->inlinks) {
    if (rel->from->type == NodeType::OPERATION && (rel->flag & RELATION_FLAG_CYCLIC) == 0) {
      OperationNode *from = static_cast<OperationNode *>(rel->from);
      /* TODO(sergey): This is how old layer system was checking for the
       * calculation, but how is it possible that visible object depends
       * on an invisible? This is something what is prohibited after
       * deg_graph_build_flush_layers(). */
      if (!check_operation_node_visible(state, from)) {
        continue;
      }
      /* No need to wait for operation which is up to date. */
      if ((from->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
        continue;
      }
      ++node->num_links_pending;
    }
  }
}

void calculate_pending_parents_if_needed(DepsgraphEvalState *state)
{
  if (!state->need_update_pending_parents) {
    return;
  }

  for (OperationNode *node : state->graph->dirty_operations) {
    calculate_pending_parents_for_node(state, node);
  }

  state->need_update_pending_parents = false;
}

void initialize_execution(DepsgraphEvalState *state, Depsgraph *graph)
{
  /* Clear tags and other things which needs to be clear. */
  if (state->do_stats) {
    if (graph->node_eval_times) {
      graph->node_eval_times->clear();
    }
  }
}

bool is_metaball_object_operation(const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  const IDNode *id_node = component_node->owner;
  /* This runs after the COPY_ON_EVAL stage which creates id_cow. */
  BLI_assert(id_node->id_cow);
  if (GS(id_node->id_cow->name) != ID_OB) {
    return false;
  }
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);
  return object->type == OB_MBALL;
}

/* Simulation modifiers with sub-frames (fluid domain, dynamic paint canvas) perform direct updates
 * of other objects, which can cause race conditions over certain data (#115636). Unless and until
 * sub-steps are fully supported in depsgraph evaluation such objects must use single-threaded
 * evaluation. */
bool is_modifier_subframe_operation(const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  const IDNode *id_node = component_node->owner;
  /* This runs after the COPY_ON_EVAL stage which creates id_cow. */
  BLI_assert(id_node->id_cow);
  if (GS(id_node->id_cow->name) != ID_OB) {
    return false;
  }
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);
  for (const ModifierData &md : object->modifiers) {
    if (md.type == eModifierType_Fluid) {
      const auto &fmd = reinterpret_cast<const FluidModifierData &>(md);
      if (fmd.type == MOD_FLUID_TYPE_DOMAIN) {
        return true;
      }
    }
    if (md.type == eModifierType_DynamicPaint) {
      const auto &dmd = reinterpret_cast<const DynamicPaintModifierData &>(md);
      if (dmd.type == MOD_DYNAMICPAINT_TYPE_CANVAS) {
        return true;
      }
    }
  }
  return false;
}

bool need_evaluate_operation_at_stage(DepsgraphEvalState *state,
                                      const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  switch (state->stage) {
    case EvaluationStage::COPY_ON_EVAL:
      return (component_node->type == NodeType::COPY_ON_EVAL);

    case EvaluationStage::DYNAMIC_VISIBILITY:
      return operation_node->flag & OperationFlag::DEPSOP_FLAG_AFFECTS_VISIBILITY;

    case EvaluationStage::THREADED_EVALUATION:
      if (is_metaball_object_operation(operation_node)) {
        state->need_single_thread_pass = true;
        return false;
      }
      if (is_modifier_subframe_operation(operation_node)) {
        state->need_single_thread_pass = true;
        return false;
      }
      return true;

    case EvaluationStage::SINGLE_THREADED_WORKAROUND:
      return true;
  }
  BLI_assert_msg(0, "Unhandled evaluation stage, should never happen.");
  return false;
}

/* Schedule a node if it needs evaluation.
 *   dec_parents: Decrement pending parents count, true when child nodes are
 *                scheduled after a task has been completed.
 */
void schedule_node(DepsgraphEvalState *state,
                   OperationNode *node,
                   bool dec_parents,
                   const FunctionRef<void(OperationNode *node)> schedule_fn)
{
  /* No need to schedule nodes of invisible ID. */
  if (!check_operation_node_visible(state, node)) {
    return;
  }
  /* No need to schedule operations which are not tagged for update, they are
   * considered to be up to date. */
  if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
    return;
  }
  /* TODO(sergey): This is not strictly speaking safe to read
   * num_links_pending. */
  if (dec_parents) {
    BLI_assert(node->num_links_pending > 0);
    atomic_sub_and_fetch_uint32(&node->num_links_pending, 1);
  }
  /* Cal not schedule operation while its dependencies are not yet
   * evaluated. */
  if (node->num_links_pending != 0) {
    return;
  }
  /* During the copy-on-eval stage only schedule copy-on-eval nodes. */
  if (!need_evaluate_operation_at_stage(state, node)) {
    return;
  }
  /* Actually schedule the node. */
  bool is_scheduled = atomic_fetch_and_or_uint8(reinterpret_cast<uint8_t *>(&node->scheduled),
                                                uint8_t(true));
  if (!is_scheduled) {
    if (node->is_noop()) {
      /* Clear flags to avoid affecting subsequent update propagation.
       * For normal nodes these are cleared when it is evaluated. */
      node->flag &= ~DEPSOP_FLAG_CLEAR_ON_EVAL;

      /* skip NOOP node, schedule children right away */
      schedule_children(state, node, schedule_fn);
    }
    else {
      /* children are scheduled once this task is completed */
      schedule_fn(node);
    }
  }
}

void schedule_graph(DepsgraphEvalState *state,
                    const FunctionRef<void(OperationNode *node)> schedule_fn)
{
  for (OperationNode *node : state->graph->dirty_operations) {
    if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
      continue;
    }
    schedule_node(state, node, false, schedule_fn);
  }
}

void schedule_children(DepsgraphEvalState *state,
                       OperationNode *node,
                       const FunctionRef<void(OperationNode *node)> schedule_fn)
{
  for (Relation *rel : node->outlinks) {
    OperationNode *child = static_cast<OperationNode *>(rel->to);
    BLI_assert(child->type == NodeType::OPERATION);
    if (child->scheduled) {
      /* Happens when having cyclic dependencies. */
      continue;
    }
    schedule_node(state, child, (rel->flag & RELATION_FLAG_CYCLIC) == 0, schedule_fn);
  }
}

void schedule_node_serial(DepsgraphEvalState *state,
                          OperationNode *node,
                          bool dec_parents,
                          Vector<OperationNode *, 64> &queue);

void schedule_children_serial(DepsgraphEvalState *state,
                              OperationNode *node,
                              Vector<OperationNode *, 64> &queue)
{
  for (Relation *rel : node->outlinks) {
    OperationNode *child = static_cast<OperationNode *>(rel->to);
    BLI_assert(child->type == NodeType::OPERATION);
    if (child->scheduled) {
      /* Happens when having cyclic dependencies. */
      continue;
    }
    schedule_node_serial(state, child, (rel->flag & RELATION_FLAG_CYCLIC) == 0, queue);
  }
}

void schedule_node_serial(DepsgraphEvalState *state,
                          OperationNode *node,
                          bool dec_parents,
                          Vector<OperationNode *, 64> &queue)
{
  if (!check_operation_node_visible(state, node)) {
    return;
  }
  if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
    return;
  }
  if (dec_parents) {
    BLI_assert(node->num_links_pending > 0);
    node->num_links_pending -= 1;
  }
  if (node->num_links_pending != 0) {
    return;
  }
  if (!need_evaluate_operation_at_stage(state, node)) {
    return;
  }
  if (!node->scheduled) {
    node->scheduled = true;
    if (node->is_noop()) {
      node->flag &= ~DEPSOP_FLAG_CLEAR_ON_EVAL;
      schedule_children_serial(state, node, queue);
    }
    else {
      queue.append(node);
    }
  }
}

void evaluate_graph_serial_stage(DepsgraphEvalState *state, const EvaluationStage stage)
{
  state->stage = stage;

  calculate_pending_parents_if_needed(state);

  Vector<OperationNode *, 64> queue;
  for (OperationNode *node : state->graph->dirty_operations) {
    if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0) {
      continue;
    }
    schedule_node_serial(state, node, false, queue);
  }

  for (int64_t head = 0; head < queue.size(); head++) {
    OperationNode *operation_node = queue[head];
    evaluate_node(state, operation_node);
    schedule_children_serial(state, operation_node, queue);
  }
}

bool can_evaluate_serially(const Depsgraph *graph)
{
  if (DEG_checkpoint_runtime_is_active(graph->bmain) || (G.debug & G_DEBUG_DEPSGRAPH_NO_THREADS)) {
    return true;
  }
  /* Count non-NOOP dirty ops (NOOP parameter/instancing wrappers take nanoseconds and should not
   * trigger multi-threaded TBB spinup for small transform hierarchies). Allow up to 256
   * lightweight non-NOOP ops (~128 objects of transform+sync propagation) serially, or up to 64
   * ops when at most one heavy op (geometry/pose/particles/compositor/sequencer) is dirty. */
  constexpr int64_t kMaxSerialLightOps = 256;
  constexpr int64_t kMaxSerialWithHeavy = 64;
  constexpr int64_t kMaxTotalDirtyEntries = 1024;
  if (graph->dirty_operations.size() > kMaxTotalDirtyEntries) {
    return false;
  }
  constexpr uint kDeltaAllowedRecalc = ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL |
                                       ID_RECALC_PARAMETERS | ID_RECALC_SELECT |
                                       ID_RECALC_EDITORS | ID_RECALC_TAG_FOR_UNDO;
  int64_t active_ops = 0;
  int heavy_ops = 0;
  for (const OperationNode *op : graph->dirty_operations) {
    if ((op->flag & DEPSOP_FLAG_NEEDS_UPDATE) == 0 || op->is_noop()) {
      continue;
    }
    active_ops++;
    const NodeType comp_type = op->owner->type;
    bool is_lightweight = false;
    switch (comp_type) {
      case NodeType::TRANSFORM:
        /* Exclude heavy constraint evaluation (Shrinkwrap/Follow Path/IK) and Bullet rigid-body
         * ops so multi-object constraint/physics graphs keep parallel TBB evaluation. */
        is_lightweight = ELEM(op->opcode,
                              OperationCode::TRANSFORM_INIT,
                              OperationCode::TRANSFORM_LOCAL,
                              OperationCode::TRANSFORM_PARENT,
                              OperationCode::TRANSFORM_EVAL,
                              OperationCode::TRANSFORM_SIMULATION_INIT,
                              OperationCode::TRANSFORM_FINAL);
        break;
      case NodeType::COPY_ON_EVAL: {
        /* Only treat Object COPY_ON_EVAL as lightweight when it will take the in-place delta-COW
         * fast path; full datablock teardowns/re-expansions benefit from TBB parallelism. */
        const IDNode *id_node = op->owner->owner;
        is_lightweight = (id_node->id_type == ID_OB) && !id_node->is_cow_explicitly_tagged &&
                         !id_node->need_full_cow_sync.load(std::memory_order_acquire) &&
                         deg_eval_copy_is_expanded(id_node->id_cow) &&
                         (id_node->id_cow->recalc & ID_RECALC_TRANSFORM) != 0 &&
                         (id_node->id_cow->recalc & ~kDeltaAllowedRecalc) == 0;
        break;
      }
      case NodeType::SYNCHRONIZATION:
      case NodeType::SHADING:
      case NodeType::OBJECT_FROM_LAYER:
      case NodeType::INSTANCING:
      case NodeType::VISIBILITY:
      case NodeType::HIERARCHY:
        is_lightweight = true;
        break;
      default:
        /* Non-NOOP PARAMETERS ops (DRIVER, MASK_EVAL, MOVIECLIP_EVAL, PARAMETERS_EVAL) and
         * GEOMETRY/POSE/PARTICLES/COMPOSITOR/SEQUENCER ops are treated as heavy. */
        is_lightweight = false;
        break;
    }
    if (!is_lightweight) {
      heavy_ops++;
      if (heavy_ops > 1) {
        return false;
      }
    }
    if (active_ops > (heavy_ops == 0 ? kMaxSerialLightOps : kMaxSerialWithHeavy)) {
      return false;
    }
  }
  return true;
}

/* Evaluate given stage of the dependency graph evaluation using multiple threads.
 *
 * NOTE: Will assign the `state->stage` to the given stage. */
void evaluate_graph_threaded_stage(DepsgraphEvalState *state,
                                   TaskPool *task_pool,
                                   const EvaluationStage stage)
{
  state->stage = stage;

  calculate_pending_parents_if_needed(state);

  schedule_graph(state, [&](OperationNode *node) {
    BLI_task_pool_push(task_pool, deg_task_run_func, node, false, nullptr);
  });
  BLI_task_pool_work_and_wait(task_pool);
}

/* Evaluate remaining operations of the dependency graph in a single threaded manner. */
void evaluate_graph_single_threaded_if_needed(DepsgraphEvalState *state)
{
  if (!state->need_single_thread_pass) {
    return;
  }

  BLI_assert(!state->need_update_pending_parents);

  state->stage = EvaluationStage::SINGLE_THREADED_WORKAROUND;

  GSQueue *evaluation_queue = BLI_gsqueue_new(sizeof(OperationNode *));
  auto schedule_node_to_queue = [&](OperationNode *node) {
    BLI_gsqueue_push(evaluation_queue, &node);
  };
  schedule_graph(state, schedule_node_to_queue);

  while (!BLI_gsqueue_is_empty(evaluation_queue)) {
    OperationNode *operation_node;
    BLI_gsqueue_pop(evaluation_queue, &operation_node);

    evaluate_node(state, operation_node);
    schedule_children(state, operation_node, schedule_node_to_queue);
  }

  BLI_gsqueue_free(evaluation_queue);
}

void depsgraph_ensure_view_layer(Depsgraph *graph)
{
  /* We update evaluated scene in the following cases:
   * - It was not expanded yet.
   * - It was tagged for update of evaluated component.
   * This allows us to have proper view layer pointer. */
  Scene *scene_cow = graph->scene_cow;
  if (deg_eval_copy_is_expanded(&scene_cow->id) &&
      (scene_cow->id.recalc & ID_RECALC_SYNC_TO_EVAL) == 0)
  {
    return;
  }

  const IDNode *scene_id_node = graph->find_id_node(&graph->scene->id);
  deg_update_eval_copy_datablock(graph, scene_id_node);
}

TaskPool *deg_evaluate_task_pool_create(DepsgraphEvalState *state)
{
  const bool checkpoint_serial = DEG_checkpoint_runtime_is_active(state->graph->bmain);
  if (checkpoint_serial || (G.debug & G_DEBUG_DEPSGRAPH_NO_THREADS)) {
    TaskPool *pool = BLI_task_pool_create_no_threads(state);
    state->graph->checkpoint_pool_has_no_workers = checkpoint_serial;
    return pool;
  }

  return BLI_task_pool_create_suspended(state, TASK_PRIORITY_HIGH);
}

}  // namespace

uint64_t deg_next_update_count()
{
  /* A global atomic is used as opposed to incrementing the update count per Depsgraph to protect
   * against the case where the Depsgraph is being recreated for each update and used to feed the
   * same running engine instances. This can happen when using a brute force update pattern (see
   * #135635). */
  static std::atomic<uint64_t> global_update_count = 0;
  return global_update_count.fetch_add(1, std::memory_order_relaxed) + 1;
}

void deg_evaluate_on_refresh(Depsgraph *graph)
{
  if (DEG_checkpoint_runtime_is_active(graph->bmain) &&
      graph->is_evaluating.load(std::memory_order_acquire))
  {
    graph->checkpoint_evaluation_aborted = true;
    return; /* Private Restore forbids recursive evaluation of the same mutable graph. */
  }
  graph->drain_pending_entry_tags();
  /* Nothing to update, early out. */
  if (graph->entry_tags.is_empty()) {
    return;
  }

  /* Any normal evaluation may update Object local transforms outside the fast-lane; invalidate
   * cached descendant local matrices in O(1). */
  invalidate_transform_fast_lane_local_cache(graph);

  graph->update_count = deg_next_update_count();

  graph->debug.begin_graph_evaluation();

#ifdef WITH_PYTHON
  /* Release the GIL so that Python drivers can be evaluated. See #91046. */
  BPy_BEGIN_ALLOW_THREADS;
#endif

  /* Set `is_evaluating` under `lock` so any main-thread `mark_operation_dirty()` on a worker's
   * registered depsgraph finishes its append before we read or compact `dirty_operations`. */
  BLI_spin_lock(&graph->lock);
  graph->is_evaluating.store(true, std::memory_order_release);
  BLI_spin_unlock(&graph->lock);
  graph->checkpoint_evaluation_aborted = false;
  graph->checkpoint_pool_has_no_workers = false;
  depsgraph_ensure_view_layer(graph);

  /* Set up evaluation state. */
  DepsgraphEvalState state;
  state.graph = graph;
  state.do_stats = graph->debug.do_time_debug();

  /* Prepare all nodes for evaluation. */
  initialize_execution(&state, graph);

  /* Exchange BEFORE scanning `operations` so any concurrent off-main-thread
   * `has_untracked_dirty_ops.store(true, release)` is never lost. Use the direct helper
   * here because this thread owns `dirty_operations` before the task pool starts (including
   * for render/preview/sequencer graphs evaluated on worker threads). */
  if (graph->has_untracked_dirty_ops.exchange(false, std::memory_order_acq_rel)) {
    for (OperationNode *node : graph->operations) {
      node->scheduled = false;
      if ((node->flag & DEPSOP_FLAG_NEEDS_UPDATE) != 0) {
        graph->mark_operation_dirty_direct(node);
      }
    }
  }

  /* Evaluation happens in several incremental steps:
   *
   * - Start with the copy-on-evaluation operations which never form dependency cycles. This will
   *   ensure that if a dependency graph has a cycle evaluation functions will always "see" valid
   *   expanded datablock. It might not be evaluated yet, but at least the datablock will be valid.
   *
   * - If there is potentially dynamically changing visibility in the graph update the actual
   *   nodes visibilities, so that actual heavy data evaluation can benefit from knowledge that
   *   something heavy is not currently visible.
   *
   * - Multi-threaded evaluation of all possible nodes.
   *   Certain operations (and their subtrees) could be ignored. For example, meta-balls are not
   *   safe from threading point of view, so the threaded evaluation will stop at the metaball
   *   operation node.
   *
   * - Single-threaded pass of all remaining operations. */

  if (can_evaluate_serially(graph)) {
    if (DEG_checkpoint_runtime_is_active(graph->bmain)) {
      graph->checkpoint_pool_has_no_workers = true;
    }
    evaluate_graph_serial_stage(&state, EvaluationStage::COPY_ON_EVAL);

    if (graph->has_animated_visibility || graph->need_update_nodes_visibility) {
      state.need_update_pending_parents = true;
      evaluate_graph_serial_stage(&state, EvaluationStage::DYNAMIC_VISIBILITY);
      deg_graph_flush_visibility_flags_if_needed(graph);
      state.need_update_pending_parents = true;
    }

    evaluate_graph_serial_stage(&state, EvaluationStage::THREADED_EVALUATION);
  }
  else {
    TaskPool *task_pool = deg_evaluate_task_pool_create(&state);

    evaluate_graph_threaded_stage(&state, task_pool, EvaluationStage::COPY_ON_EVAL);

    if (graph->has_animated_visibility || graph->need_update_nodes_visibility) {
      /* Update pending parents including only the ones which are affecting operations which are
       * affecting visibility. */
      state.need_update_pending_parents = true;

      evaluate_graph_threaded_stage(&state, task_pool, EvaluationStage::DYNAMIC_VISIBILITY);

      deg_graph_flush_visibility_flags_if_needed(graph);

      /* Update parents to an updated visibility and evaluation stage.
       *
       * Need to do it regardless of whether visibility is actually changed or not: current state
       * of the pending parents are all zeroes because it was previously calculated for only
       * visibility related nodes and those are fully evaluated by now. */
      state.need_update_pending_parents = true;
    }

    evaluate_graph_threaded_stage(&state, task_pool, EvaluationStage::THREADED_EVALUATION);

    BLI_task_pool_free(task_pool);
  }

  evaluate_graph_single_threaded_if_needed(&state);

  /* Clear scheduled flags and compact dirty_operations, keeping any operations that remained
   * pending (e.g. invisible nodes waiting for a future visibility change). */
  int64_t dirty_write_idx = 0;
  for (int64_t read_idx = 0; read_idx < graph->dirty_operations.size(); read_idx++) {
    OperationNode *op = graph->dirty_operations[read_idx];
    op->scheduled = false;
    if ((op->flag & DEPSOP_FLAG_NEEDS_UPDATE) != 0) {
      graph->dirty_operations[dirty_write_idx++] = op;
    }
    else {
      op->in_dirty_ops = false;
    }
  }
  if (dirty_write_idx == 0 && graph->dirty_operations.capacity() > 4096) {
    graph->dirty_operations.clear_and_shrink();
  }
  else {
    graph->dirty_operations.resize(dirty_write_idx);
  }

  /* Finalize statistics gathering. This is because we only gather single
   * operation timing here, without aggregating anything to avoid any extra
   * synchronization. */
  if (state.do_stats) {
    deg_eval_stats_aggregate(graph);
  }

  /* Clear any uncleared tags. */
  if (!graph->checkpoint_evaluation_aborted) { deg_graph_clear_tags(graph); }
  BLI_spin_lock(&graph->lock);
  graph->is_evaluating.store(false, std::memory_order_release);
  BLI_spin_unlock(&graph->lock);
  graph->checkpoint_pool_has_no_workers = false;

#ifdef WITH_PYTHON
  BPy_END_ALLOW_THREADS;
#endif

  graph->debug.end_graph_evaluation();
}

}  // namespace blender::deg
