/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#pragma once

#include <cstdint>
#include <cstring>
#include <functional>
#include <memory>
#include <new>
#include <string>
#include <type_traits>

#include "BLI_linear_allocator.hh"
#include "BLI_vector.hh"

#include "RNA_types.hh"

#include "intern/node/deg_node.hh"

#include "intern/depsgraph_type.hh"

namespace blender {

struct Depsgraph;

namespace deg {

struct ComponentNode;

/* Evaluation Operation for atomic operation */
/* XXX: move this to another header that can be exposed? */
using DepsEvalOperationCb = std::function<void(blender::Depsgraph *)>;

/**
 * Compact 16-byte operation callback replacing 48-byte std::function on every OperationNode.
 * - NO-OPs: vtable_ == nullptr (0 allocations).
 * - Trivially-copyable <= 8 B callables (e.g. [ob_cow], [id_node]): stored inline in storage_
 *   with 0 allocations and 0 destructors.
 * - Larger trivially-copyable callables (e.g. [scene_cow, ob_cow], base_flags): allocated in
 *   Depsgraph::build_allocator with 0 malloc/free and 0 destructors.
 * - Arbitrary/non-trivial callables or standalone tests without an arena: heap-allocated and
 *   destroyed via vtable_->destroy.
 */
struct CompactEvalCb {
  struct VTable {
    void (*invoke)(uintptr_t storage, blender::Depsgraph *depsgraph);
    void (*destroy)(uintptr_t storage);
  };

  const VTable *vtable_ = nullptr;
  uintptr_t storage_ = 0;

  CompactEvalCb() = default;
  CompactEvalCb(std::nullptr_t) {}

  ~CompactEvalCb()
  {
    reset();
  }

  CompactEvalCb(CompactEvalCb &&other) noexcept : vtable_(other.vtable_), storage_(other.storage_)
  {
    other.vtable_ = nullptr;
    other.storage_ = 0;
  }

  CompactEvalCb &operator=(CompactEvalCb &&other) noexcept
  {
    if (this != &other) {
      reset();
      vtable_ = other.vtable_;
      storage_ = other.storage_;
      other.vtable_ = nullptr;
      other.storage_ = 0;
    }
    return *this;
  }

  CompactEvalCb(const CompactEvalCb &) = delete;
  CompactEvalCb &operator=(const CompactEvalCb &) = delete;

  void reset()
  {
    if (vtable_ != nullptr && vtable_->destroy != nullptr) {
      vtable_->destroy(storage_);
    }
    vtable_ = nullptr;
    storage_ = 0;
  }

  explicit operator bool() const
  {
    return vtable_ != nullptr;
  }

  void operator()(blender::Depsgraph *depsgraph) const
  {
    BLI_assert(vtable_ != nullptr);
    vtable_->invoke(storage_, depsgraph);
  }

  void assign(std::nullptr_t, LinearAllocator<> * /*allocator*/ = nullptr)
  {
    reset();
  }

  template<typename F>
  void assign(F &&fn, LinearAllocator<> *allocator = nullptr)
    requires(!std::is_same_v<std::decay_t<F>, std::nullptr_t> &&
             !std::is_same_v<std::decay_t<F>, CompactEvalCb>)
  {
    /* Construct into a temporary first so self-referential captures and throwing copies keep
     * strong exception safety before destroying the prior callable. */
    CompactEvalCb next;
    using Fn = std::decay_t<F>;
    if constexpr (std::is_same_v<Fn, DepsEvalOperationCb>) {
      if (fn) {
        Fn *heap_fn = MEM_new<Fn>(__func__, std::forward<F>(fn));
        static constexpr VTable kHeapVTable = {
            [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
              (*reinterpret_cast<const Fn *>(storage))(depsgraph);
            },
            [](const uintptr_t storage) { MEM_delete(reinterpret_cast<Fn *>(storage)); },
        };
        next.storage_ = reinterpret_cast<uintptr_t>(heap_fn);
        next.vtable_ = &kHeapVTable;
      }
    }
    else if constexpr (std::is_pointer_v<Fn>) {
      static_assert(sizeof(Fn) <= sizeof(uintptr_t),
                    "Function pointer does not fit in CompactEvalCb inline storage");
      if (fn != nullptr) {
        static constexpr VTable kInlineFnPtrVTable = {
            [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
              Fn f = nullptr;
              std::memcpy(&f, &storage, sizeof(Fn));
              f(depsgraph);
            },
            nullptr,
        };
        std::memcpy(&next.storage_, &fn, sizeof(Fn));
        next.vtable_ = &kInlineFnPtrVTable;
      }
    }
    else if constexpr (std::is_trivially_copyable_v<Fn> && std::is_trivially_destructible_v<Fn> &&
                       sizeof(Fn) <= sizeof(uintptr_t) && alignof(Fn) <= alignof(uintptr_t))
    {
      static constexpr VTable kInlineVTable = {
          [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
            alignas(Fn) unsigned char buf[sizeof(Fn)];
            std::memcpy(buf, &storage, sizeof(Fn));
            (*std::launder(reinterpret_cast<const Fn *>(buf)))(depsgraph);
          },
          nullptr,
      };
      Fn copy = std::forward<F>(fn);
      std::memcpy(&next.storage_, &copy, sizeof(Fn));
      next.vtable_ = &kInlineVTable;
    }
    else if constexpr (std::is_trivially_copyable_v<Fn> && std::is_trivially_destructible_v<Fn>) {
      if (allocator != nullptr) {
        Fn *arena_fn = allocator->construct<Fn>(std::forward<F>(fn)).release();
        static constexpr VTable kArenaVTable = {
            [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
              (*reinterpret_cast<const Fn *>(storage))(depsgraph);
            },
            nullptr,
        };
        next.storage_ = reinterpret_cast<uintptr_t>(arena_fn);
        next.vtable_ = &kArenaVTable;
      }
      else {
        Fn *heap_fn = MEM_new<Fn>(__func__, std::forward<F>(fn));
        static constexpr VTable kHeapVTable = {
            [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
              (*reinterpret_cast<const Fn *>(storage))(depsgraph);
            },
            [](const uintptr_t storage) { MEM_delete(reinterpret_cast<Fn *>(storage)); },
        };
        next.storage_ = reinterpret_cast<uintptr_t>(heap_fn);
        next.vtable_ = &kHeapVTable;
      }
    }
    else {
      Fn *heap_fn = MEM_new<Fn>(__func__, std::forward<F>(fn));
      static constexpr VTable kHeapVTable = {
          [](const uintptr_t storage, blender::Depsgraph *depsgraph) {
            (*reinterpret_cast<const Fn *>(storage))(depsgraph);
          },
          [](const uintptr_t storage) { MEM_delete(reinterpret_cast<Fn *>(storage)); },
      };
      next.storage_ = reinterpret_cast<uintptr_t>(heap_fn);
      next.vtable_ = &kHeapVTable;
    }
    *this = std::move(next);
  }

  CompactEvalCb &operator=(std::nullptr_t)
  {
    reset();
    return *this;
  }

  template<typename F>
  CompactEvalCb &operator=(F &&fn)
    requires(!std::is_same_v<std::decay_t<F>, std::nullptr_t> &&
             !std::is_same_v<std::decay_t<F>, CompactEvalCb>)
  {
    assign(std::forward<F>(fn), nullptr);
    return *this;
  }
};

/* Identifiers for common operations (as an enum). */
enum class OperationCode : uint8_t {
  /* Generic Operations. -------------------------------------------------- */

  /* Placeholder for operations which don't need special mention */
  OPERATION = 0,

  /* Generic parameters evaluation. --------------------------------------- */
  ID_PROPERTY,
  PARAMETERS_ENTRY,
  PARAMETERS_EVAL,
  PARAMETERS_EXIT,
  VISIBILITY,

  /* Hierarchy. ----------------------------------------------------------- */
  HIERARCHY,

  /* Animation, Drivers, etc. --------------------------------------------- */
  /* NLA + Action */
  ANIMATION_ENTRY,
  ANIMATION_EVAL,
  ANIMATION_EXIT,
  /* Driver */
  DRIVER,
  /* Writes to RNA properties to ensure implicitly-shared data is un-shared. */
  DRIVER_UNSHARE,

  /* Scene related. ------------------------------------------------------- */
  SCENE_EVAL,
  AUDIO_ENTRY,
  AUDIO_VOLUME,

  /* Object related. ------------------------------------------------------ */
  OBJECT_FROM_LAYER_ENTRY,
  OBJECT_BASE_FLAGS,
  OBJECT_FROM_LAYER_EXIT,
  DIMENSIONS,

  /* Transform. ----------------------------------------------------------- */
  /* Transform entry point. */
  TRANSFORM_INIT,
  /* Local transforms only */
  TRANSFORM_LOCAL,
  /* Parenting */
  TRANSFORM_PARENT,
  /* Constraints */
  TRANSFORM_CONSTRAINTS,
  /* Handle object-level updates, mainly proxies hacks and recalc flags. */
  TRANSFORM_EVAL,
  /* Initializes transformation for simulation.
   * For example, ensures point cache is properly reset before doing rigid
   * body simulation. */
  TRANSFORM_SIMULATION_INIT,
  /* Transform exit point */
  TRANSFORM_FINAL,

  /* Rigid body. ---------------------------------------------------------- */
  /* Perform Simulation */
  RIGIDBODY_REBUILD,
  RIGIDBODY_SIM,
  /* Copy results to object */
  RIGIDBODY_TRANSFORM_COPY,

  /* Geometry. ------------------------------------------------------------ */

  /* Initialize evaluation of the geometry. Is an entry operation of geometry
   * component. */
  GEOMETRY_EVAL_INIT,
  /* Modifier. */
  MODIFIER,
  /* Evaluate the whole geometry, including modifiers. */
  GEOMETRY_EVAL,
  /* Evaluation of geometry is completely done. */
  GEOMETRY_EVAL_DONE,
  /* Evaluation of a shape key.
   * NOTE: Currently only for object data data-blocks. */
  GEOMETRY_SHAPEKEY,

  /* Object data. --------------------------------------------------------- */
  LIGHT_PROBE_EVAL,
  SPEAKER_EVAL,
  SOUND_EVAL,
  ARMATURE_EVAL,

  /* Pose. ---------------------------------------------------------------- */
  /* Init pose, clear flags, etc. */
  POSE_INIT,
  /* Initialize IK solver related pose stuff. */
  POSE_INIT_IK,
  /* Pose is evaluated, and runtime data can be freed. */
  POSE_CLEANUP,
  /* Pose has been fully evaluated and ready to be used by others. */
  POSE_DONE,
  /* IK/Spline Solvers */
  POSE_IK_SOLVER,
  POSE_SPLINE_IK_SOLVER,

  /* Bone. ---------------------------------------------------------------- */
  /* Bone local transforms - entry point */
  BONE_LOCAL,
  /* Pose-space conversion (includes parent + rest-pose). */
  BONE_POSE_PARENT,
  /* Constraints */
  BONE_CONSTRAINTS,
  /* Bone transforms are ready
   *
   * - "READY"  This (internal, noop) is used to signal that all pre-IK
   *            operations are done. Its role is to help mediate situations
   *            where cyclic relations may otherwise form (i.e. one bone in
   *            chain targeting another in same chain),
   *
   * - "DONE"   This noop is used to signal that the bone's final pose
   *            transform can be read by others. */
  /* TODO: deform mats could get calculated in the final_transform ops... */
  BONE_READY,
  BONE_DONE,
  /* B-Bone segment shape computation (after DONE) */
  BONE_SEGMENTS,
  /* Getting the visibility doesn't need evaluation of the pose. */
  BONE_VISIBILITY,

  /* Particle System. ----------------------------------------------------- */
  PARTICLE_SYSTEM_INIT,
  PARTICLE_SYSTEM_EVAL,
  PARTICLE_SYSTEM_DONE,

  /* Particle Settings. --------------------------------------------------- */
  PARTICLE_SETTINGS_INIT,
  PARTICLE_SETTINGS_EVAL,
  PARTICLE_SETTINGS_RESET,

  /* Point Cache. --------------------------------------------------------- */
  POINT_CACHE_RESET,

  /* File cache. ---------------------------------------------------------- */
  FILE_CACHE_UPDATE,

  /* Collections. --------------------------------------------------------- */
  VIEW_LAYER_EVAL,

  /* Copy on Write. ------------------------------------------------------- */
  COPY_ON_EVAL,

  /* Shading. ------------------------------------------------------------- */
  SHADING,
  SHADING_DONE,
  MATERIAL_UPDATE,
  LIGHT_UPDATE,
  WORLD_UPDATE,

  /* Light linking. ------------------------------------------------------- */
  LIGHT_LINKING_UPDATE,

  /* Node Tree. ----------------------------------------------------------- */
  NTREE_OUTPUT,
  NTREE_GEOMETRY_PREPROCESS,

  /* Batch caches. -------------------------------------------------------- */
  GEOMETRY_SELECT_UPDATE,

  /* Masks. --------------------------------------------------------------- */
  MASK_ANIMATION,
  MASK_EVAL,

  /* Movie clips. --------------------------------------------------------- */
  MOVIECLIP_EVAL,

  /* Images. -------------------------------------------------------------- */
  IMAGE_ANIMATION,

  /* Synchronization. ----------------------------------------------------- */
  SYNCHRONIZE_TO_ORIGINAL,

  /* Generic data-block --------------------------------------------------- */
  GENERIC_DATABLOCK_UPDATE,

  /* Sequencer. ----------------------------------------------------------- */

  SEQUENCES_EVAL,

  /* Compositor. ---------------------------------------------------------- */
  COMPOSITOR_EVAL,

  /* instancing system. --------------------------------------------------- */

  /* Operation on an instancer object. Relations from instanced objects go here. */
  INSTANCER,

  /* Operation on an object which is being instanced. */
  INSTANCE,
  INSTANCE_GEOMETRY,
};
const char *operationCodeAsString(OperationCode opcode);

/* Flags for Depsgraph Nodes.
 * NOTE: IS a bit shifts to allow usage as an accumulated. bitmask.
 */
enum OperationFlag {
  /* Node needs to be updated. */
  DEPSOP_FLAG_NEEDS_UPDATE = (1 << 0),

  /* Node was directly modified, causing need for update. */
  DEPSOP_FLAG_DIRECTLY_MODIFIED = (1 << 1),

  /* Node was updated due to user input. */
  DEPSOP_FLAG_USER_MODIFIED = (1 << 2),

  /* Node may not be removed, even when it has no evaluation callback and no outgoing relations.
   * This is for NO-OP nodes that are purely used to indicate a relation between components/IDs,
   * and not for connecting to an operation. */
  DEPSOP_FLAG_PINNED = (1 << 3),

  /* The operation directly or indirectly affects ID node visibility. */
  DEPSOP_FLAG_AFFECTS_VISIBILITY = (1 << 4),

  /* Evaluation of the node is temporarily disabled. */
  DEPSOP_FLAG_MUTE = (1 << 5),

  /* Angelo: the operation reads data no relation names (a driver's Python expression that is not
   * a simple expression, or a driver variable whose target did not resolve at build time). Set by
   * the relation builder, read by the upstream query (DEG_angelo_upstream.hh); never cleared by
   * evaluation, rebuilt with the relations. */
  DEPSOP_FLAG_ANGELO_UNDECLARED_READS = (1 << 6),

  /* Angelo: a driver whose variable reads its own ID's final transform, for which Blender builds
   * no relation (it would be a cycle when the driver writes that ID's own properties). The
   * upstream query adds the owner's transform component when it reaches this operation. */
  DEPSOP_FLAG_ANGELO_READS_OWNER_TRANSFORM = (1 << 7),

  /* Set of flags which gets flushed along the relations. */
  DEPSOP_FLAG_FLUSH = (DEPSOP_FLAG_USER_MODIFIED),

  /* Set of flags which get cleared upon evaluation. */
  DEPSOP_FLAG_CLEAR_ON_EVAL = (DEPSOP_FLAG_DIRECTLY_MODIFIED | DEPSOP_FLAG_NEEDS_UPDATE |
                               DEPSOP_FLAG_USER_MODIFIED),
};

/**
 * Angelo: a driver variable's RNA path as the relation builder resolved it. Its relation was built
 * from what the path named then; a write that changes what it names without tagging the relations
 * (a C write, a Python collection move or removal, a write from another thread) leaves that
 * relation wrong, so the upstream query resolves the path again and compares
 * (DEG_angelo_upstream.hh).
 */
struct AngeloPathRead {
  /** Where resolution starts: the variable's target ID or context struct. */
  PointerRNA root;
  std::string path;
  /** What the path named at build time: the owner ID and type of the struct holding the
   * property. A relation goes to a node of that ID chosen by that struct. */
  const ID *owner = nullptr;
  const StructRNA *type = nullptr;
};

/* Atomic Operation - Base type for all operations */
struct OperationNode : public LinkedNode {
  OperationNode();

  std::string identifier() const override;
  /**
   * Full node identifier, including owner name.
   * used for logging and debug prints.
   */
  std::string full_identifier() const;

  void tag_update(Depsgraph *graph, eUpdateSource source) override;

  bool is_noop() const
  {
    return bool(evaluate) == false;
  }

  OperationNode *get_entry_operation() override
  {
    return this;
  }
  OperationNode *get_exit_operation() override
  {
    return this;
  }

  /* Set this operation as component's entry/exit operation. */
  void set_as_entry();
  void set_as_exit();

  template<typename F> void set_evaluate(F &&fn, LinearAllocator<> *allocator = nullptr)
  {
    evaluate.assign(std::forward<F>(fn), allocator);
  }

  /* Component that contains the operation. */
  ComponentNode *owner;

  /* Compact 16-byte evaluation callback. */
  CompactEvalCb evaluate;

  /* How many inlinks are we still waiting on before we can be evaluated. */
  uint32_t num_links_pending;

  int name_tag;

  /* (OperationFlag) extra settings affecting evaluation. */
  int flag;

  /* Identifier for the operation being performed. */
  OperationCode opcode;

  bool scheduled;
  /* Present in `Depsgraph::dirty_operations` for sparse evaluation passes. */
  bool in_dirty_ops;
  /* Transient marker used during O(N) single-pass incremental removal compaction. */
  bool is_being_removed;

  DEG_DEPSNODE_DECLARE;
};

void deg_register_operation_depsnodes();

}  // namespace deg
}  // namespace blender
