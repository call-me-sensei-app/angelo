/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Compiled fail-closed flat transform fast-lane for pure Object transform edits and plain
 * PAROBJECT hierarchies. Compiles eligible collapsed TRANSFORM subtrees into DFS-preorder
 * contiguous storage; any non-transform tag, external consumer (driver, constraint, modifier,
 * geometry, physics, audio, instancing), visibility/time/relations change, or runtime guard
 * failure promotes pending roots back into standard depsgraph `entry_tags` and falls back to full
 * flush + evaluation.
 */

#pragma once

#include <cstdint>
#include <memory>

#include "BLI_map.hh"
#include "BLI_vector.hh"

namespace blender {

struct ID;
struct Main;
struct Object;

namespace deg {

struct ComponentNode;
struct Depsgraph;
struct IDNode;
struct OperationNode;

struct FastLaneNode {
  IDNode *id_node = nullptr;
  Object *ob_orig = nullptr;
  Object *ob_cow = nullptr;
  ComponentNode *tfm_comp = nullptr;
  OperationNode *tfm_op = nullptr;
  OperationNode *cow_op = nullptr;
  ComponentNode *params_comp = nullptr;
  Object *expected_parent_orig = nullptr;
  Object *expected_parent_cow = nullptr;
  int32_t parent_idx = -1;
  uint32_t subtree_begin = 0;
  uint32_t subtree_end = 0;
  float cached_local_mat[4][4] = {{0.0f}};
  uint64_t local_mat_epoch = 0;
  uint64_t last_eval_count = 0;
  uint32_t propagated_recalc_flags = 0;
  bool has_parameters_comp = false;
  bool has_sync_comp = false;
};

struct TransformFastLane {
  Vector<FastLaneNode> nodes;
  Map<const ID *, uint32_t> id_to_index;
  Vector<uint8_t> dirty_mark;
  Vector<uint32_t, 16> dirty_roots;

  /* 1-entry MRU cache avoids hashing on repeated edits to the same object. */
  const ID *last_id = nullptr;
  uint32_t last_index = UINT32_MAX;

  /* Snapshot of `bmain->angelo_id_free_generation` at compile time: any ID freed in Main
   * immediately invalidates fast-lane execution (fail-closed, zero UAF risk). */
  uint64_t built_id_free_generation = 0;

  /* Monotonic epoch bumped whenever non-fast-lane depsgraph evaluation runs, invalidating cached
   * `cached_local_mat` entries in O(1). */
  uint64_t valid_local_mat_epoch = 1;

  bool has_dirty() const
  {
    return !dirty_roots.is_empty();
  }
};

/**
 * Compile (once per graph build) the flat DFS-preorder transform fast-lane from the graph's actual
 * built topology. Safe to call only on main thread when `!graph->need_update_relations`.
 */
void compile_transform_fast_lane(Depsgraph *graph);

/**
 * Attempt to enqueue an opt-in pure `Object` transform edit into `graph->transform_fast_lane`.
 * Returns `true` if handled entirely by the fast-lane; returns `false` if the caller must fall
 * back to normal `graph_id_tag_update`.
 */
bool try_tag_transform_fast_lane(Main *bmain, Depsgraph *graph, ID *id);

/**
 * Promote all pending fast-lane dirty roots into standard `graph->entry_tags` without
 * dereferencing `ob_orig` (safe even if an ID was freed prior to `begin_build()`).
 * Main-thread only; off-main-thread callers rely on `has_pending_off_thread_entry_tags` to force
 * promotion on the main thread before fast-lane evaluation.
 */
void promote_transform_fast_lane_to_entry_tags(Depsgraph *graph);

/**
 * Attempt to evaluate all pending fast-lane dirty subtrees directly without `FlushQueue`,
 * `entry_tags`, or `dirty_operations` scheduling. Returns `true` if fast-lane evaluation ran and
 * completed; returns `false` (after promoting any pending dirty roots to `entry_tags`) so the
 * caller falls through to standard flush + evaluation.
 */
bool try_evaluate_transform_fast_lane(Depsgraph *graph);

/**
 * Invalidate cached descendant local matrices in O(1) whenever normal evaluation runs.
 */
void invalidate_transform_fast_lane_local_cache(Depsgraph *graph);

/**
 * Return true if `id_orig` (or any ancestor in `transform_fast_lane`) currently has a pending
 * fast-lane dirty root awaiting evaluation.
 */
bool transform_fast_lane_id_is_dirty(const Depsgraph *graph, const ID *id_orig);

}  // namespace deg
}  // namespace blender
