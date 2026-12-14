/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Core routines for how the Depsgraph works.
 */

#include "intern/eval/deg_eval_flush.h"

#include <algorithm>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_task_c.hh"
#include "BLI_threads.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "BKE_global.hh"
#include "BKE_key.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"

#include "DRW_engine.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_debug.hh"

#include "intern/debug/deg_debug.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/depsgraph_update.hh"
#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_factory.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/eval/deg_eval_transform_fast_lane.hh"

/* Invalidate data-block data when update is flushed on it.
 *
 * The idea of this is to help catching cases when area is accessing data which
 * is not yet evaluated, which could happen due to missing relations. The issue
 * is that usually that data will be kept from previous frame, and it looks to
 * be plausible.
 *
 * This ensures that data does not look plausible, making it much easier to
 * catch usage of invalid state. */
#undef INVALIDATE_ON_FLUSH

namespace blender::deg {

enum {
  ID_STATE_NONE = 0,
  ID_STATE_MODIFIED = 1,
};

enum {
  COMPONENT_STATE_NONE = 0,
  COMPONENT_STATE_SCHEDULED = 1,
  COMPONENT_STATE_DONE = 2,
};

/* Stack-buffered ring-buffer deque to avoid per-flush heap allocations on sparse updates while
 * preserving exact push_front / push_back / pop_front traversal order. */
class FlushQueue {
  static constexpr size_t kInlineCap = 64;
  static_assert((kInlineCap & (kInlineCap - 1)) == 0, "kInlineCap must be a power of two");
  OperationNode *inline_buf_[kInlineCap];
  OperationNode **data_ = inline_buf_;
  size_t cap_ = kInlineCap;
  size_t head_ = 0;
  size_t size_ = 0;

  void grow()
  {
    const size_t new_cap = cap_ * 2;
    OperationNode **new_data = MEM_new_array_uninitialized<OperationNode *>(new_cap, __func__);
    const size_t mask = cap_ - 1;
    for (size_t i = 0; i < size_; i++) {
      new_data[i] = data_[(head_ + i) & mask];
    }
    if (data_ != inline_buf_) {
      MEM_delete(data_);
    }
    data_ = new_data;
    cap_ = new_cap;
    head_ = 0;
  }

 public:
  FlushQueue() = default;
  ~FlushQueue()
  {
    if (data_ != inline_buf_) {
      MEM_delete(data_);
    }
  }
  FlushQueue(const FlushQueue &) = delete;
  FlushQueue &operator=(const FlushQueue &) = delete;

  bool empty() const
  {
    return size_ == 0;
  }

  OperationNode *front() const
  {
    BLI_assert(size_ > 0);
    return data_[head_];
  }

  void pop_front()
  {
    BLI_assert(size_ > 0);
    head_ = (head_ + 1) & (cap_ - 1);
    size_--;
  }

  void push_back(OperationNode *node)
  {
    if (size_ == cap_) {
      grow();
    }
    data_[(head_ + size_) & (cap_ - 1)] = node;
    size_++;
  }

  void push_front(OperationNode *node)
  {
    if (size_ == cap_) {
      grow();
    }
    head_ = (head_ - 1) & (cap_ - 1);
    data_[head_] = node;
    size_++;
  }
};

namespace {

void flush_init_id_node_func(void *__restrict data_v,
                             const int i,
                             const TaskParallelTLS *__restrict /*tls*/)
{
  Depsgraph *graph = static_cast<Depsgraph *>(data_v);
  IDNode *id_node = graph->id_nodes[i];
  id_node->custom_flags = ID_STATE_NONE;
  for (ComponentNode *comp_node : id_node->components.values()) {
    comp_node->custom_flags = COMPONENT_STATE_NONE;
  }
}

inline void flush_prepare(Depsgraph *graph)
{
  for (OperationNode *node : graph->operations) {
    node->scheduled = false;
  }

  {
    const int num_id_nodes = graph->id_nodes.size();
    TaskParallelSettings settings;
    BLI_parallel_range_settings_defaults(&settings);
    settings.min_iter_per_thread = 1024;
    BLI_task_parallel_range(0, num_id_nodes, graph, flush_init_id_node_func, &settings);
  }
}

inline void flush_schedule_entrypoints(Depsgraph *graph,
                                       FlushQueue *queue,
                                       Vector<OperationNode *, 64> &flushed_ops)
{
  for (OperationNode *op_node : graph->entry_tags) {
    queue->push_back(op_node);
    if (!op_node->scheduled) {
      op_node->scheduled = true;
      flushed_ops.append(op_node);
    }
    DEG_DEBUG_PRINTF((::blender::Depsgraph *)graph,
                     EVAL,
                     "Operation is entry point for update: %s\n",
                     op_node->identifier().c_str());
  }
}

inline void flush_handle_id_node(IDNode *id_node, Vector<IDNode *, 64> &flushed_ids)
{
  if (id_node->custom_flags != ID_STATE_MODIFIED) {
    id_node->custom_flags = ID_STATE_MODIFIED;
    flushed_ids.append(id_node);
  }
}

/* TODO(sergey): We can reduce number of arguments here. */
inline void flush_handle_component_node(IDNode *id_node,
                                        ComponentNode *comp_node,
                                        FlushQueue *queue,
                                        Vector<ComponentNode *, 64> &flushed_comps,
                                        Vector<OperationNode *, 64> &dirty_ops_to_track)
{
  /* We only handle component once. */
  if (comp_node->custom_flags == COMPONENT_STATE_DONE) {
    return;
  }
  if (comp_node->custom_flags == COMPONENT_STATE_NONE) {
    flushed_comps.append(comp_node);
  }
  comp_node->custom_flags = COMPONENT_STATE_DONE;
  /* Tag all required operations in component for update, unless this is a
   * special component where we don't want all operations to be tagged.
   *
   * TODO(sergey): Make this a more generic solution. */
  if (!ELEM(comp_node->type, NodeType::PARTICLE_SETTINGS, NodeType::PARTICLE_SYSTEM)) {
    const bool is_geometry_component = comp_node->type == NodeType::GEOMETRY;
    for (OperationNode *op : comp_node->operations) {
      /* Special case for the visibility operation in the geometry component.
       *
       * This operation is a part of the geometry component so that manual tag for geometry recalc
       * ensures that the visibility is re-evaluated. This operation is not to be re-evaluated when
       * an update is flushed to the geometry component via a time dependency or a driver targeting
       * a modifier. Skipping update in this case avoids CPU time unnecessarily spent looping over
       * modifiers and looking up operations by name in the visibility evaluation function. */
      if (is_geometry_component && op->opcode == OperationCode::VISIBILITY) {
        continue;
      }
      op->flag |= DEPSOP_FLAG_NEEDS_UPDATE;
      dirty_ops_to_track.append(op);
    }
  }
  /* when some target changes bone, we might need to re-run the
   * whole IK solver, otherwise result might be unpredictable. */
  if (comp_node->type == NodeType::BONE) {
    ComponentNode *pose_comp = id_node->find_component(NodeType::EVAL_POSE);
    BLI_assert(pose_comp != nullptr);
    if (pose_comp->custom_flags == COMPONENT_STATE_NONE) {
      queue->push_front(pose_comp->get_entry_operation());
      pose_comp->custom_flags = COMPONENT_STATE_SCHEDULED;
      flushed_comps.append(pose_comp);
    }
  }
}

/* Schedule children of the given operation node for traversal.
 *
 * One of the children will bypass the queue and will be returned as a function
 * return value, so it can start being handled right away, without building too
 * much of a queue.
 */
inline OperationNode *flush_schedule_children(OperationNode *op_node,
                                              FlushQueue *queue,
                                              Vector<OperationNode *, 64> &flushed_ops)
{
  if (op_node->flag & DEPSOP_FLAG_USER_MODIFIED) {
    ComponentNode *component_node = op_node->owner;
    component_node->is_user_modified = true;
    component_node->owner->is_user_modified = true;
    component_node->owner->fast_lane_only_tfm_modified = false;
  }

  OperationNode *result = nullptr;
  for (Relation *rel : op_node->outlinks) {
    /* Flush is forbidden, completely. */
    if (rel->flag & RELATION_FLAG_NO_FLUSH) {
      continue;
    }
    /* Relation only allows flushes on user changes, but the node was not
     * affected by user. */
    if ((rel->flag & RELATION_FLAG_FLUSH_USER_EDIT_ONLY) &&
        (op_node->flag & DEPSOP_FLAG_USER_MODIFIED) == 0)
    {
      continue;
    }
    OperationNode *to_node = static_cast<OperationNode *>(rel->to);
    /* Any upstream flush entering COPY_ON_EVAL (e.g., ob->data:COPY_ON_EVAL -> ob:COPY_ON_EVAL)
     * requires a full datablock re-expansion, not delta transform COW. */
    if (to_node->owner->type == NodeType::COPY_ON_EVAL) {
      to_node->owner->owner->need_full_cow_sync.store(true, std::memory_order_release);
    }
    /* Always flush flushable flags, so children always know what happened
     * to their parents. */
    to_node->flag |= (op_node->flag & DEPSOP_FLAG_FLUSH);
    /* Flush update over the relation, if it was not flushed yet. */
    if (to_node->scheduled) {
      continue;
    }
    if (result != nullptr) {
      queue->push_front(to_node);
    }
    else {
      result = to_node;
    }
    to_node->scheduled = true;
    flushed_ops.append(to_node);
  }
  return result;
}

/* NOTE: It will also accumulate flags from changed components. */
void flush_editors_id_update(Depsgraph *graph,
                             const DEGEditorUpdateContext *update_ctx,
                             Span<IDNode *> flushed_ids)
{
  for (IDNode *id_node : flushed_ids) {
    BLI_assert(id_node->custom_flags == ID_STATE_MODIFIED);
    DEG_graph_id_type_tag(reinterpret_cast<::blender::Depsgraph *>(graph),
                          GS(id_node->id_orig->name));
    /* TODO(sergey): Do we need to pass original or evaluated ID here? */
    ID *id_orig = id_node->id_orig;
    ID *id_cow = id_node->id_cow;
    /* Gather recalc flags from all changed components. */
    for (ComponentNode *comp_node : id_node->components.values()) {
      if (comp_node->custom_flags != COMPONENT_STATE_DONE) {
        continue;
      }
      DepsNodeFactory *factory = type_get_factory(comp_node->type);
      BLI_assert(factory != nullptr);
      id_cow->recalc |= factory->id_recalc_tag();
    }
    DEG_DEBUG_PRINTF((blender::Depsgraph *)graph,
                     EVAL,
                     "Accumulated recalc bits for %s: %u\n",
                     id_orig->name,
                     uint(id_cow->recalc));

    /* Inform editors. Only if the data-block is being evaluated a second
     * time, to distinguish between user edits and initial evaluation when
     * the data-block becomes visible.
     *
     * TODO: image data-blocks do not use copy-on-eval, so might not be detected
     * correctly. */
    if (deg_eval_copy_is_expanded(id_cow)) {
      if (graph->is_active && id_node->is_user_modified) {
        deg_editors_id_update(update_ctx, id_orig);
      }
    }
  }
}

#ifdef INVALIDATE_ON_FLUSH
void invalidate_tagged_evaluated_transform(ID *id)
{
  const ID_Type id_type = GS(id->name);
  switch (id_type) {
    case ID_OB: {
      Object *object = (Object *)id;
      std::fill_n((float *)object->object_to_world().ptr(), 16, NAN);
      break;
    }
    default:
      break;
  }
}

void invalidate_tagged_evaluated_geometry(ID *id)
{
  const ID_Type id_type = GS(id->name);
  switch (id_type) {
    case ID_OB: {
      Object *object = (Object *)id;
      BKE_object_free_derived_caches(object);
      break;
    }
    default:
      break;
  }
}
#endif

void invalidate_tagged_evaluated_data(Depsgraph *graph)
{
#ifdef INVALIDATE_ON_FLUSH
  for (IDNode *id_node : graph->id_nodes) {
    if (id_node->custom_flags != ID_STATE_MODIFIED) {
      continue;
    }
    ID *id_cow = id_node->id_cow;
    if (!deg_eval_copy_is_expanded(id_cow)) {
      continue;
    }
    for (ComponentNode *comp_node : id_node->components.values()) {
      if (comp_node->custom_flags != COMPONENT_STATE_DONE) {
        continue;
      }
      switch (comp_node->type) {
        case ID_RECALC_TRANSFORM:
          invalidate_tagged_evaluated_transform(id_cow);
          break;
        case ID_RECALC_GEOMETRY:
          invalidate_tagged_evaluated_geometry(id_cow);
          break;
        default:
          break;
      }
    }
  }
#else
  (void)graph;
#endif
}

}  // namespace

void deg_graph_flush_updates(Depsgraph *graph)
{
  /* Sanity checks. */
  BLI_assert(graph != nullptr);
  Main *bmain = graph->bmain;

  graph->time_source->flush_update_tag(graph);

  graph->drain_pending_entry_tags();
  promote_transform_fast_lane_to_entry_tags(graph);

  /* Nothing to update, early out. */
  if (graph->entry_tags.is_empty()) {
    return;
  }
  /* Reset all flags once after a graph build; subsequent flushes restore only touched nodes. */
  if (graph->flush_state_dirty.exchange(false, std::memory_order_acq_rel)) {
    flush_prepare(graph);
  }
  Vector<OperationNode *, 64> flushed_ops;
  Vector<OperationNode *, 64> dirty_ops_to_track;
  Vector<ComponentNode *, 64> flushed_comps;
  Vector<IDNode *, 64> flushed_ids;
  /* Starting from the tagged "entry" nodes, flush outwards. */
  FlushQueue queue;
  flush_schedule_entrypoints(graph, &queue, flushed_ops);
  /* Prepare update context for editors. */
  DEGEditorUpdateContext update_ctx;
  update_ctx.bmain = bmain;
  update_ctx.depsgraph = reinterpret_cast<::blender::Depsgraph *>(graph);
  update_ctx.scene = graph->scene;
  update_ctx.view_layer = graph->view_layer;
  /* Do actual flush. */
  while (!queue.empty()) {
    OperationNode *op_node = queue.front();
    queue.pop_front();
    while (op_node != nullptr) {
      /* Tag operation as required for update. */
      op_node->flag |= DEPSOP_FLAG_NEEDS_UPDATE;
      dirty_ops_to_track.append(op_node);
      /* Inform corresponding ID and component nodes about the change. */
      ComponentNode *comp_node = op_node->owner;
      IDNode *id_node = comp_node->owner;
      flush_handle_id_node(id_node, flushed_ids);
      flush_handle_component_node(id_node, comp_node, &queue, flushed_comps, dirty_ops_to_track);
      /* Flush to nodes along links. */
      op_node = flush_schedule_children(op_node, &queue, flushed_ops);
    }
  }
  /* Inform editors and accumulate component recalc flags into `id_cow->recalc` BEFORE registering
   * dirty IDs / publishing `has_untracked_recalc_ids` (release-after-recalc-write invariant). */
  flush_editors_id_update(graph, &update_ctx, flushed_ids);
  /* Batch-register dirty ops and IDs using the exact main-thread + `!is_evaluating` guard of
   * `mark_operation_dirty` / `mark_id_node_dirty` (no spinlock: `graph->lock` only guards
   * `pending_off_thread_entry_tags`). */
  if (!dirty_ops_to_track.is_empty() || !flushed_ids.is_empty()) {
    if (!BLI_thread_is_main() || graph->is_evaluating.load(std::memory_order_acquire)) {
      if (!dirty_ops_to_track.is_empty()) {
        graph->has_untracked_dirty_ops.store(true, std::memory_order_release);
      }
      if (!flushed_ids.is_empty()) {
        graph->has_untracked_recalc_ids.store(true, std::memory_order_release);
      }
    }
    else {
      for (OperationNode *op : dirty_ops_to_track) {
        graph->mark_operation_dirty_direct(op);
      }
      for (IDNode *id_node : flushed_ids) {
        if (!id_node->in_dirty_ids) {
          id_node->in_dirty_ids = true;
          graph->dirty_id_nodes.append(id_node);
        }
      }
    }
  }
  /* Reset evaluation result tagged which is tagged for update to some state
   * which is obvious to catch. */
  invalidate_tagged_evaluated_data(graph);

  /* Clean up temporary flush flags only on touched nodes so the next flush stays O(dirty). */
  for (OperationNode *op : flushed_ops) {
    op->scheduled = false;
  }
  for (ComponentNode *comp : flushed_comps) {
    comp->custom_flags = COMPONENT_STATE_NONE;
  }
  for (IDNode *id_node : flushed_ids) {
    id_node->custom_flags = ID_STATE_NONE;
  }
}

void deg_graph_clear_tags(Depsgraph *graph)
{
  /* Clear any entry tags which haven't been flushed. */
  graph->entry_tags.clear();

  graph->time_source->tagged_for_update = false;
}

}  // namespace blender::deg
