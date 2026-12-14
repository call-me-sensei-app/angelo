/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#pragma once

#include <memory>
#include <atomic>

#include "intern/node/deg_node.hh"

#include "DNA_ID.h"

#include "BLI_map.hh"
#include "BLI_span.hh"
#include "BLI_string_ref.hh"
#include "BLI_sys_types.hh"
#include "BLI_vector.hh"

namespace blender::deg {

struct ComponentNode;

using IDComponentsMask = uint64_t;

/* NOTE: We use max comparison to mark an id node that is linked more than once
 * So keep this enum ordered accordingly. */
enum eDepsNode_LinkedState_Type {
  /* Generic indirectly linked id node. */
  DEG_ID_LINKED_INDIRECTLY = 0,
  /* Id node present in the set (background) only. */
  DEG_ID_LINKED_VIA_SET = 1,
  /* Id node directly linked via the SceneLayer. */
  DEG_ID_LINKED_DIRECTLY = 2,
};
const char *linkedStateAsString(eDepsNode_LinkedState_Type linked_state);

/* ID-Block Reference */
struct IDNode : public Node {
  struct ComponentIDKey {

    NodeType type;
    StringRef name;

    ComponentIDKey(NodeType type, StringRef name = "") : type(type), name(name) {}
    friend bool operator==(const ComponentIDKey &a, const ComponentIDKey &b) = default;
    uint64_t hash() const
    {
      return get_default_hash(type, name);
    }
  };

  /** Initialize 'id' node - from pointer data given. */
  void init(const ID *id, const char *subdata) override;
  void init_copy_on_write(ID *id_cow_hint = nullptr);
  ~IDNode() override;
  void destroy();

  std::string identifier() const override;

  ComponentNode *find_component(NodeType type, StringRef name = "") const;
  ComponentNode *add_component(NodeType type, StringRef name = "");

  void tag_update(Depsgraph *graph, eUpdateSource source) override;

  void finalize_build(Depsgraph *graph);

  IDComponentsMask get_visible_components_mask() const;

  /* Type of the ID stored separately, so it's possible to perform check whether evaluated copy is
   * needed without de-referencing the id_cow (which is not safe when ID is NOT covered by
   * copy-on-evaluation and has been deleted from the main database.) */
  ID_Type id_type;

  /* ID Block referenced. */
  ID *id_orig;

  /* Session-wide UUID of the id_orig.
   * Is used on relations update to map evaluated state from old nodes to the new ones, without
   * relying on pointers (which are not guaranteed to be unique) and without dereferencing id_orig
   * which could be "stale" pointer. */
  uint id_orig_session_uid;

  /* Compact storage for components of an IDNode. Plain objects have ~10 unnamed components,
   * so a dense pointer vector + 64-bit type bitmask avoids a ~1.1 KiB hash map per IDNode.
   * IDs with > 16 components (e.g. armatures with many bones) lazily upgrade to #lookup_map. */
  struct ComponentsMap {
    Vector<ComponentNode *, 0> all_components;
    std::unique_ptr<Map<ComponentIDKey, ComponentNode *>> lookup_map;
    uint64_t unnamed_types_mask = 0;

    Span<ComponentNode *> values() const
    {
      return all_components.as_span();
    }

    bool is_empty() const
    {
      return all_components.is_empty();
    }

    int64_t size() const
    {
      return all_components.size();
    }

    ComponentNode *lookup_default(const ComponentIDKey &key, ComponentNode *default_val) const;
    void add_new(const ComponentIDKey &key, ComponentNode *comp_node);
    void clear();
  };

  /* Owning depsgraph (null in standalone unit tests without a graph). */
  Depsgraph *owner_graph = nullptr;

  /* Evaluated data-block.
   * Will be covered by the copy-on-evaluation system if the ID Type needs it. */
  ID *id_cow;

  /* Components owned by this IDNode. */
  ComponentsMap components;

  /* Additional flags needed for scene evaluation.
   * TODO(sergey): Only needed for until really granular updates
   * of all the entities. */
  uint32_t eval_flags;
  uint32_t previous_eval_flags;

  /* Extra customdata mask which needs to be evaluated for the mesh object. */
  DEGCustomDataMeshMasks customdata_masks;
  DEGCustomDataMeshMasks previous_customdata_masks;

  eDepsNode_LinkedState_Type linked_state;

  /* Indicates the data-block is to be considered visible in the evaluated scene.
   *
   * This flag is set during dependency graph build where check for an actual visibility might not
   * be available yet due to driven or animated restriction flags. So it is more of an intent or,
   * in other words, plausibility of the data-block to be visible. */
  bool is_visible_on_build;

  /* Evaluated state of whether evaluation considered this data-block "enabled".
   *
   * For objects this is derived from the base restriction flags, which might be animated or
   * driven. It is set to `BASE_ENABLED_<VIEWPORT, RENDER>` (depending on the graph mode) after
   * the object's flags from layer were evaluated.
   *
   * For other data-types is currently always true. */
  bool is_enabled_on_eval;

  /* For the collection type of ID, denotes whether collection was fully
   * recursed into. */
  bool is_collection_fully_expanded;

  /* Is used to figure out whether object came to the dependency graph via a base. */
  bool has_base;

  /* Accumulated flag from operation. Is initialized and used during updates flush. */
  bool is_user_modified;

  /* Copy-on-Write component has been explicitly tagged for update. */
  bool is_cow_explicitly_tagged;

  /* True when any non-transform update requires full Copy-on-Eval re-expansion instead of an
   * in-place transform-channel sync. Fail-closed: initialized true, set true on any non-transform
   * tag, and cleared only after full `deg_expand_eval_copy_datablock` completes. */
  mutable std::atomic<bool> need_full_cow_sync;

  /* Present in `Depsgraph::dirty_id_nodes` for sparse recalc clearing. */
  bool in_dirty_ids;

  /* Transient marker used during O(N) single-pass incremental removal compaction. */
  bool is_being_removed = false;
  /* Fast-lane recalc clear hint: when true, only `fast_lane_tfm_comp` has `is_user_modified`
   * set, allowing `DEG_ids_clear_recalc` to skip scanning `components`. */
  bool fast_lane_only_tfm_modified;
  ComponentNode *fast_lane_tfm_comp;

  /* Accumulate recalc flags from multiple update passes. */
  int id_cow_recalc_backup;

  IDComponentsMask visible_components_mask;
  IDComponentsMask previously_visible_components_mask;

  DEG_DEPSNODE_DECLARE;
};

}  // namespace blender::deg
