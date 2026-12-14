/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Data-types for internal use in the Depsgraph
 *
 * All of these data-types are only really used within the "core" depsgraph.
 * In particular, node types declared here form the structure of operations
 * in the graph.
 */

#pragma once

#include <atomic>
#include <cstdlib>
#include <functional>
#include <memory>

#include "MEM_guardedalloc.h"

#include "DNA_ID.h" /* for ID_Type and INDEX_ID_MAX */

#include "BLI_linear_allocator.hh"
#include "BLI_mutex.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh" /* for SpinLock */

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_physics.hh"

#include "intern/debug/deg_debug.h"
#include "intern/depsgraph_light_linking.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender {

struct ID;
struct Object;
struct Scene;
struct ViewLayer;

namespace deg {

struct IDNode;
struct LinkedNode;
struct Node;
struct OperationNode;
struct Relation;
struct TimeSourceNode;
struct TransformFastLane;

/* Dependency Graph object */
struct Depsgraph {
  using OperationNodes = Vector<OperationNode *>;
  using IDDepsNodes = Vector<IDNode *>;

  Depsgraph(Main *bmain, Scene *scene, ViewLayer *view_layer, eEvaluationMode mode);
  ~Depsgraph();

  TimeSourceNode *add_time_source();
  TimeSourceNode *find_time_source() const;
  void tag_time_source();

  IDNode *find_id_node(const ID *id) const;
  IDNode *add_id_node(ID *id, ID *id_cow_hint = nullptr);
  void clear_id_nodes();

  /** Add new relationship between two linked nodes (OperationNode / TimeSourceNode). */
  Relation *add_new_relation(LinkedNode *from,
                             LinkedNode *to,
                             const char *description,
                             int flags = 0);

  /* Check whether two nodes are connected by relation with given
   * description. Description might be nullptr to check ANY relation between
   * given nodes. */
  Relation *check_nodes_connected(const LinkedNode *from,
                                  const LinkedNode *to,
                                  const char *description);

  /* Tag a specific node as needing updates. */
  void add_entry_tag(OperationNode *node);
  /* Merge any off-main-thread / during-evaluation entry tags into `entry_tags`. */
  void drain_pending_entry_tags();
  /* True if either `entry_tags`, staged off-thread entry tags, or fast-lane dirty roots are
   * non-empty. */
  bool has_entry_tags() const;
  bool has_fast_lane_dirty() const;

  /* Track operations/ID nodes touched by sparse updates to avoid O(N) full-graph scans. */
  void mark_operation_dirty(OperationNode *node);
  /* Exclusive-owner helper used only by `deg_evaluate_on_refresh` (before worker tasks)
   * and the main-thread fast path of `mark_operation_dirty`. */
  void mark_operation_dirty_direct(OperationNode *node);
  void mark_id_node_dirty(IDNode *id_node);
  void reset_sparse_tracking();

  /* Clear storage used by all nodes. */
  void clear_all_nodes();

  /* Copy-on-Write Functionality ........ */

  /* For given original ID get ID which is created by copy-on-evaluation system. */
  ID *get_cow_id(const ID *id_orig) const;

  /* Core Graph Functionality ........... */

  /**
   * Used to decrease the cost of allocating many small structs when building the graph. This is a
   * viable strategy because the graph is rebuilt from scratch rather than changed in-place.
   */
  LinearAllocator<> build_allocator;

  /* <ID : IDNode> mapping from ID blocks to nodes representing these
   * blocks, used for quick lookups. */
  Map<const ID *, IDNode *> id_hash;

  /* Ordered list of ID nodes, order matches ID allocation order.
   * Used for faster iteration, especially for areas which are critical to
   * keep exact order of iteration. */
  IDDepsNodes id_nodes;

  /* Top-level time source node. */
  TimeSourceNode *time_source;

  /* The graph contains data-blocks whose visibility depends on evaluation (driven or animated). */
  bool has_animated_visibility;

  /* Indicates whether relations needs to be updated. */
  bool need_update_relations;

  /* Angelo: fail-closed incremental removal state. */
  bool has_built_graph = false;
  bool need_full_relations_rebuild = true;
  bool has_shifted_base_indices = false;
  Vector<DEGRemovedID> pending_removed_ids;
  uint64_t incremental_remove_count = 0;
  uint64_t full_build_count = 0;

  /* Lazy evaluation timing storage allocated only when stats profiling is active. */
  std::unique_ptr<Map<const Node *, double>> node_eval_times;

  /* Angelo: driver RNA path reads stored per operation node (empty for non-driver graphs). */
  Map<const OperationNode *, Vector<AngeloPathRead>> angelo_path_reads;

  /* Indicates whether indirect effect of nodes on a directly visible ones needs to be updated. */
  bool need_update_nodes_visibility;

  /* Indicated whether IDs in this graph are to be tagged as if they first appear visible, with
   * an optional tag for their animation (time) update. */
  bool need_tag_id_on_graph_visibility_update;
  bool need_tag_id_on_graph_visibility_time_update;

  /* Indicates which ID types were updated. */
  char id_type_updated[INDEX_ID_MAX];
  /* Accumulate id type updates from multiple update passes. */
  char id_type_updated_backup[INDEX_ID_MAX];

  /* Indicates type of IDs present in the depsgraph. */
  char id_type_exist[INDEX_ID_MAX];

  /* Quick-Access Temp Data ............. */

  /* Nodes which have been tagged as "directly modified". */
  Set<OperationNode *> entry_tags;
  /* Off-main-thread or during-evaluation entry tags staged under `lock` so `entry_tags`
   * itself is only mutated by the graph's owning flush/eval path. */
  OperationNodes pending_off_thread_entry_tags;
  std::atomic<bool> has_pending_off_thread_entry_tags;

  /* Sparse tracking lists for O(dirty) update flushing, evaluation scheduling, and recalc clear. */
  OperationNodes dirty_operations;
  IDDepsNodes dirty_id_nodes;
  std::atomic<bool> has_untracked_dirty_ops;
  std::atomic<bool> has_untracked_recalc_ids;
  std::atomic<bool> flush_state_dirty;

  /* Compiled fail-closed flat transform fast-lane (lazily built on first opt-in transform edit,
   * invalidated on graph clear, deactivation, owner swap, or relations rebuild). */
  std::unique_ptr<TransformFastLane> transform_fast_lane;
  bool transform_fast_lane_compiled = false;
  uint64_t built_id_free_generation = 0;

  /* Monotonic ring buffer recording evaluated Object* transforms performed exclusively by
   * `try_evaluate_transform_fast_lane`, allowing downstream render/draw caches (including
   * multiple viewports reading at independent cadences) to perform O(K) delta updates without
   * mutating depsgraph state or relying on `dirty_id_nodes` (cleared before wm_draw_update). */
  struct TransformFastLaneDeltaEntry {
    Object *ob_cow = nullptr;
    uint64_t update_count = 0;
  };
  static constexpr uint32_t kTransformFastLaneDeltaRingSize = 256;
  TransformFastLaneDeltaEntry transform_delta_ring[kTransformFastLaneDeltaRingSize] = {};
  uint64_t transform_delta_write_seq = 0;
  uint64_t transform_delta_structural_epoch = 1;
  uint64_t last_non_fast_lane_update_count = 0;

  void invalidate_transform_delta_ring()
  {
    transform_delta_structural_epoch++;
    last_non_fast_lane_update_count = update_count;
  }

  /* Convenience Data ................... */

  /* XXX: should be collected after building (if actually needed?) */
  /* All operation nodes, sorted in order of single-thread traversal order. */
  OperationNodes operations;

  /* Spin lock for threading-critical operations.
   * Mainly used by graph evaluation. */
  SpinLock lock;

  /* Main, scene, layer, mode this dependency graph is built for. */
  Main *bmain;
  Scene *scene;
  ViewLayer *view_layer;
  eEvaluationMode mode;

  /* Time at which dependency graph is being or was last evaluated.
   * frame is the value before, and ctime the value after time remapping. */
  float frame;
  float ctime;

  /* Evaluated version of datablocks we access a lot.
   * Stored here to save us form doing hash lookup. */
  Scene *scene_cow;

  /* Active dependency graph is a dependency graph which is used by the
   * currently active window. When dependency graph is active, it is allowed
   * for evaluation functions to write animation f-curve result, drivers
   * result and other selective things (object matrix?) to original object.
   *
   * This way we simplify operators, which don't need to worry about where
   * to read stuff from. */
  bool is_active;

  /* Optimize out evaluation of operations which affect hidden objects or disabled modifiers. */
  bool use_visibility_optimization;

  DepsgraphDebug debug;

  std::atomic<bool> is_evaluating;
  /* Count of threads currently executing `graph_id_tag_update` against this graph. Paired with
   * `is_evaluating` via seq_cst to serialize fast-lane evaluation admission against concurrent
   * off-main-thread taggers that may write non-atomic `ID::recalc`. */
  std::atomic<uint32_t> active_tag_writers;

  /**
   * Angelo: the Python wrapper of this graph (#RNA_struct_instance), invalidated with the
   * wrappers and iterators that depend on it when the graph is freed (`bpy_rna.cc`, "Dependent
   * Wrappers"). Owned by the graph (one reference).
   */
  void *py_instance = nullptr;
  /* Private checkpoint-only evaluation receipt and selected Object visibility. Empty/inactive
   * outside its synchronous lease; modifier eligibility still follows the ordinary profile. */
  bool checkpoint_pool_has_no_workers = false;
  bool checkpoint_evaluation_aborted = false;
  Set<uint32_t> checkpoint_visible_objects;
  uint64_t checkpoint_materialize_cookie = 0;

  /* Is set to truth for dependency graph which are used for post-processing (compositor and
   * sequencer).
   * Such dependency graph needs all view layers (so render pipeline can access names), but it
   * does not need any bases. */
  bool is_render_pipeline_depsgraph;

  /* Notify editors about changes to IDs in this depsgraph. */
  bool use_editors_update;

  /* Cached list of colliders/effectors for collections and the scene
   * created along with relations, for fast lookup during evaluation. */
  Map<const ID *, ListBaseT<EffectorRelation> *> *physics_relations_effector;
  Map<const ID *, ListBaseT<CollisionRelation> *>
      *physics_relations_collision[DEG_PHYSICS_COLLISION_NUM];

  light_linking::Cache light_linking_cache;

  /* Original camera objects in the graph, for the Angelo autofocus pass that runs after each
   * evaluation (BKE_camera_autofocus.hh). Filled by the node builder. */
  Set<Object *> camera_objects;
  /* Whether any of those cameras can use autofocus: it asks now, or its camera data is animated or
   * driven (an animated toggle). Without one the post-evaluation pass does nothing at all. Toggling
   * autofocus rebuilds relations (rna_camera.cc), which recomputes it. */
  bool has_autofocus_camera = false;

  /* The number of times this graph has been evaluated. */
  uint64_t update_count;

  /* If this mode does not allow writing back to original data any callbacks will be discarded. */
  DepsgraphEvaluateSyncWriteback sync_writeback;
  /**
   * Stores functions that can be called after depsgraph evaluation to writeback some changes to
   * original data. Also see `DEG_depsgraph_writeback_sync.hh`.
   */
  Vector<std::function<void()>> sync_writeback_callbacks;
  /** Needs to be locked when adding a writeback callback during evaluation. */
  Mutex sync_writeback_callbacks_mutex;

  MEM_CXX_CLASS_ALLOC_FUNCS("Depsgraph");
};

}  // namespace deg
}  // namespace blender
