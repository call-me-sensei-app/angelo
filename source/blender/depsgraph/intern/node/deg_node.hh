/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#pragma once

#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <type_traits>

#include "MEM_guardedalloc.h"

#include "intern/depsgraph_type.hh"

#include "DEG_depsgraph_build.hh"

#include "BLI_linear_allocator.hh"
#include "BLI_span.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

namespace blender {

struct ID;
struct Scene;

namespace deg {

struct Depsgraph;
struct OperationNode;
struct Relation;

/* Meta-type of Nodes - The general "level" in the graph structure
 * the node serves. */
enum class NodeClass {
  /* Types generally unassociated with user-visible entities,
   * but needed for graph functioning. */
  GENERIC = 0,
  /* [Outer Node] An "aspect" of evaluating/updating an ID-Block, requiring
   * certain types of evaluation behavior. */
  COMPONENT = 1,
  /* [Inner Node] A glorified function-pointer/callback for scheduling up
   * evaluation operations for components, subject to relationship
   * requirements. */
  OPERATION = 2,
};
const char *nodeClassAsString(NodeClass node_class);

/* Types of Nodes */
enum class NodeType : uint8_t {
  /* Fallback type for invalid return value */
  UNDEFINED = 0,
  /* Inner Node (Operation) */
  OPERATION,

  /* **** Generic Types **** */

  /* Time-Source */
  TIMESOURCE,
  /* ID-Block reference - used as landmarks/collection point for components,
   * but not usually part of main graph. */
  ID_REF,

  /* **** Outer Types **** */

  /* Parameters Component - Default when nothing else fits
   * (i.e. just SDNA property setting). */
  PARAMETERS,
  /* Animation Component */
  ANIMATION,
  /* Transform Component (Parenting/Constraints) */
  TRANSFORM,
  /* Geometry Component (#Mesh, #Curves, etc.) */
  GEOMETRY,
  /* Sequencer Component (Scene Only) */
  SEQUENCER,
  /* Compositor Component (Scene Only) */
  COMPOSITOR,
  /* Component which contains all operations needed for layer collections
   * evaluation. */
  LAYER_COLLECTIONS,
  /* Entry component of majority of ID nodes: prepares evaluated pointers for
   * execution. */
  COPY_ON_EVAL,
  /* Used by all operations which are updating object when something is
   * changed in view layer. */
  OBJECT_FROM_LAYER,
  /* Hierarchy of objects and collections */
  HIERARCHY,
  /* Audio-related evaluation. */
  AUDIO,
  ARMATURE,
  /* Un-interesting data-block, which is a part of dependency graph, but does
   * not have very distinctive update procedure. */
  GENERIC_DATABLOCK,

  /* Scene evaluation, for dependencies to other evaluation which might require accumulated custom
   * data masks. */
  SCENE,

  /* Component which is used to define visibility relation between IDs, on the ID level.
   *
   * Consider two ID nodes NodeA and NodeB, with the relation between visibility components going
   * as NodeA -> NodeB. If NodeB is considered visible on screen, then the relation will ensure
   * that NodeA is also visible. The way how relation is oriented could be seen as a inverted from
   * visibility dependency point of view, but it follows the same direction as data dependency
   * which simplifies common algorithms which are dealing with relations and visibility.
   *
   * The fact that the visibility operates on the ID level basically means that all components in
   * the NodeA will be considered as affecting directly visible when NodeB's visibility is
   * affecting directly visible ID.
   *
   * This is the way to ensure objects needed for visualization without any actual data dependency
   * properly evaluated. Example of this is custom shapes for bones. */
  VISIBILITY,

  /* **** Evaluation-Related Outer Types (with Sub-data) **** */

  /* Pose Component - Owner/Container of Bones Eval */
  EVAL_POSE,
  /* Bone Component - Child/Subcomponent of Pose */
  BONE,
  /* Particle Systems Component */
  PARTICLE_SYSTEM,
  PARTICLE_SETTINGS,
  /* Material Shading Component */
  SHADING,
  /* Point cache Component */
  POINT_CACHE,
  /* Image Animation Component */
  IMAGE_ANIMATION,
  /* Cache Component */
  /* TODO(sergey); Verify that we really need this. */
  CACHE,
  /* Batch Cache Component.
   * TODO(dfelinto/sergey): rename to make it more generic. */
  BATCH_CACHE,
  /* Instancing system.
   * Used to control visibility flags of dependencies. */
  INSTANCING,
  /* Synchronization back to original datablock. */
  SYNCHRONIZATION,
  /* Node tree output component. */
  NTREE_OUTPUT,
  /* Preprocessing for geometry node trees before they can be evaluated. */
  NTREE_GEOMETRY_PREPROCESS,

  /* Total number of meaningful node types. */
  NUM_TYPES,
};
const char *nodeTypeAsString(NodeType type);

NodeType nodeTypeFromSceneComponent(eDepsSceneComponentType component_type);
eDepsSceneComponentType nodeTypeToSceneComponent(NodeType type);

NodeType nodeTypeFromObjectComponent(eDepsObjectComponentType component_type);
eDepsObjectComponentType nodeTypeToObjectComponent(NodeType type);

/* Compact 8-byte NUL-terminated node name (empty string uses static literal, non-empty strings
 * are interned in Depsgraph::build_allocator or heap-duplicated in standalone tests). */
struct CompactName {
  const char *ptr_ = "";

  const char *c_str() const
  {
    return ptr_;
  }
  bool empty() const
  {
    return ptr_[0] == '\0';
  }
  char operator[](const size_t i) const
  {
    return ptr_[i];
  }
  operator StringRef() const
  {
    return StringRef(ptr_);
  }
  operator StringRefNull() const
  {
    return StringRefNull(ptr_);
  }
  friend bool operator==(const CompactName &a, const CompactName &b)
  {
    return (a.ptr_ == b.ptr_) || (std::strcmp(a.ptr_, b.ptr_) == 0);
  }
  friend bool operator!=(const CompactName &a, const CompactName &b)
  {
    return !(a == b);
  }
  friend bool operator==(const CompactName &a, const StringRef b)
  {
    return StringRef(a.ptr_) == b;
  }
  friend bool operator==(const StringRef a, const CompactName &b)
  {
    return a == StringRef(b.ptr_);
  }
};

/* Compact pointer container with inline storage and 8-byte header (24 B for InlineCap=2,
 * 16 B for InlineCap=1) replacing 56-byte Vector<T *, 4> on every depsgraph node. */
template<typename T, uint32_t InlineCap = 2> class CompactPtrList {
  static_assert(std::is_pointer_v<T>);
  static_assert(InlineCap >= 1);

  uint32_t size_ = 0;
  uint32_t capacity_ = InlineCap;
  union {
    T inline_data_[InlineCap];
    T *heap_data_;
  };

 public:
  CompactPtrList() = default;
  ~CompactPtrList()
  {
    if (capacity_ > InlineCap) {
      MEM_delete(heap_data_);
    }
  }
  CompactPtrList(const CompactPtrList &) = delete;
  CompactPtrList &operator=(const CompactPtrList &) = delete;

  T *data()
  {
    return (capacity_ <= InlineCap) ? inline_data_ : heap_data_;
  }
  const T *data() const
  {
    return (capacity_ <= InlineCap) ? inline_data_ : heap_data_;
  }

  int64_t size() const
  {
    return int64_t(size_);
  }
  bool is_empty() const
  {
    return size_ == 0;
  }

  T *begin()
  {
    return data();
  }
  T *end()
  {
    return data() + size_;
  }
  const T *begin() const
  {
    return data();
  }
  const T *end() const
  {
    return data() + size_;
  }

  T &operator[](const int64_t index)
  {
    BLI_assert(index >= 0 && index < int64_t(size_));
    return data()[index];
  }
  const T &operator[](const int64_t index) const
  {
    BLI_assert(index >= 0 && index < int64_t(size_));
    return data()[index];
  }

  Span<T> as_span() const
  {
    return Span<T>(data(), int64_t(size_));
  }
  operator Span<T>() const
  {
    return as_span();
  }

  void reserve(const int64_t min_cap)
  {
    if (min_cap <= int64_t(capacity_)) {
      return;
    }
    uint64_t new_cap = (size_ == 0) ? uint64_t(min_cap) : uint64_t(capacity_) * 2;
    while (new_cap < uint64_t(min_cap)) {
      new_cap *= 2;
    }
    T *new_buf = MEM_new_array_uninitialized<T>(size_t(new_cap), "CompactPtrList");
    if (size_ > 0) {
      std::memcpy(new_buf, data(), size_t(size_) * sizeof(T));
    }
    if (capacity_ > InlineCap) {
      MEM_delete(heap_data_);
    }
    BLI_assert(new_cap <= UINT32_MAX);
    heap_data_ = new_buf;
    capacity_ = uint32_t(new_cap);
  }

  void append(T value)
  {
    if (size_ == capacity_) {
      reserve(int64_t(capacity_) * 2);
    }
    data()[size_++] = value;
  }

  void clear()
  {
    size_ = 0;
  }

  void resize(const int64_t new_size)
  {
    BLI_assert(new_size >= 0 && new_size <= int64_t(size_));
    size_ = uint32_t(new_size);
  }

  void remove_first_occurrence_and_reorder(const T value)
  {
    T *ptr = data();
    for (uint32_t i = 0; i < size_; i++) {
      if (ptr[i] == value) {
        ptr[i] = ptr[--size_];
        return;
      }
    }
    BLI_assert_unreachable();
  }
};

/* All nodes in Depsgraph are descended from this. */
struct Node {
  /* Helper class for static typeinfo in subclasses. */
  struct TypeInfo {
    TypeInfo(NodeType type, const char *type_name, int id_recalc_tag = 0);
    NodeType type;
    const char *type_name;
    int id_recalc_tag;
  };

  /* Identifier to differentiate multiple nodes of the same type, can be empty. For bones
   * this matches the bone name. */
  CompactName name;
  NodeType type;                /* Structural type of node. */
  bool arena_allocated = false; /* True when constructed in Depsgraph::build_allocator. */
  bool owns_name = false;       /* True when name.ptr_ was heap-duplicated outside an arena. */
  /* Generic tags for traversal algorithms and such.
   *
   * Actual meaning of values depends on a specific area. Every area is to
   * clean this before use. */
  int custom_flags = 0;

  /* Methods. */
  Node();
  virtual ~Node();
  Node(const Node &) = delete;
  Node &operator=(const Node &) = delete;

  void set_name(StringRef new_name, LinearAllocator<> *allocator = nullptr);

  /** Generic identifier for Depsgraph Nodes. */
  virtual std::string identifier() const;

  virtual void init(const ID * /*id*/, const char * /*subdata*/) {}

  virtual void tag_update(Depsgraph * /*graph*/, eUpdateSource /*source*/) {}

  virtual OperationNode *get_entry_operation()
  {
    return nullptr;
  }
  virtual OperationNode *get_exit_operation()
  {
    return nullptr;
  }

  virtual NodeClass get_class() const;

  MEM_CXX_CLASS_ALLOC_FUNCS("Node");
};

/* Base type for nodes that participate in graph relations (OperationNode and TimeSourceNode).
 * Keeping relation vectors off IDNode and ComponentNode saves ~48 B per IDNode/ComponentNode. */
struct LinkedNode : public Node {
  using Relations = CompactPtrList<Relation *, 2>;

  Relations inlinks;  /* Nodes which this one depends on. */
  Relations outlinks; /* Nodes which depend on this one. */
};

/** Destroy a depsgraph node, invoking explicit destructor when arena-allocated or `delete` otherwise. */
inline void destroy_node(Node *node)
{
  if (node == nullptr) {
    return;
  }
  if (node->arena_allocated) {
    std::destroy_at(node);
  }
  else {
    delete node;
  }
}

/* Macros for common static typeinfo. */
#define DEG_DEPSNODE_DECLARE static const Node::TypeInfo typeinfo
#define DEG_DEPSNODE_DEFINE(NodeType, type_, tname_) \
  const Node::TypeInfo NodeType::typeinfo = Node::TypeInfo(type_, tname_)

void deg_register_base_depsnodes();

}  // namespace deg
}  // namespace blender
