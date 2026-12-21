/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * This file is the main interface between Python and Blender's data API (RNA),
 * exposing RNA to Python so blender data can be accessed in a Python like way.
 *
 * The two main types are #BPy_StructRNA and #BPy_PropertyRNA - the base
 * classes for most of the data Python accesses in blender.
 */

#include <Python.h>

#include <cfloat> /* FLT_MIN/MAX */
#include <cmath>
#include <cstddef>
#include <optional>
#include <type_traits>

#include "DNA_listBase.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "RNA_path.hh"
#include "RNA_types.hh"

#include "BLI_alloca.hh"
#include "BLI_dynstr.hh"
#include "BLI_fileops.hh" /* BLI_fileops_confine_possible. */
#include "BLI_listbase.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_memory_utils.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_threads.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "BLT_translation.hh"

#include "BPY_extern.hh"
#include "BPY_extern_clog.hh"

#include "bpy_angelo_fingerprint.hh"
#include "bpy_angelo_fingerprint_wrapper.hh"
#include "bpy_angelo_renamed_api.hh"
#include "bpy_capi_utils.hh"
#include "bpy_intern_string.hh"
#include "bpy_props.hh"
#include "bpy_angelo_guard_authority.hh" /* Typed paths (writable.cc). */
#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_rna.hh"
#include "bpy_rna.hh"
#include "bpy_rna_anim.hh"
#include "bpy_rna_callback.hh"

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
#  include "BLI_ghash.hh"
#endif

#include "RNA_access.hh"
#include "RNA_define.hh" /* RNA_def_property_free_identifier */
#include "RNA_enum_types.hh"
#include "RNA_prototypes.hh"

#include "CLG_log.h"

#include "MEM_guardedalloc.h"

#include "DNA_windowmanager_types.h"

#include "BKE_angelo_id_ownership.hh"
#include "BKE_attribute.h"
#include "BKE_attribute_storage.hh"
#include "BKE_context.hh"
#include "BKE_global.hh" /* evil G.* */
#include "BKE_idprop.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_mesh_types.hh"
#include "BKE_report.hh"
#include "BKE_screen.hh"
#include "BKE_undo_system.hh"
#include "BKE_workspace.hh"

/* Only for types. */
#include "BKE_node.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "../generic/idprop_py_api.hh" /* For IDprop lookups. */
#include "../generic/idprop_py_ui_api.hh"
#include "../generic/py_capi_rna.hh"
#include "../generic/py_capi_utils.hh"
#include "../generic/python_compat.hh" /* IWYU pragma: keep. */
#include "../generic/python_utildefines.hh"

namespace blender {

#define USE_PEDANTIC_WRITE
#define USE_MATHUTILS
#define USE_STRING_COERCE

/**
 * This _must_ be enabled to support Python 3.10's postponed annotations,
 * `from __future__ import annotations`.
 *
 * This has the disadvantage of evaluating strings at run-time, in the future we might be able to
 * reinstate the older, more efficient logic using descriptors, see: pep-0649
 */
#define USE_POSTPONED_ANNOTATIONS

/* Unfortunately Python needs to hold a global reference to the context.
 * If we remove this is means `bpy.context` won't be usable from some parts of the code:
 * `bpy.app.handler` callbacks for example.
 * Even though this is arguably "correct", it's going to cause problems for existing scripts,
 * so accept having this for the time being. */

BPy_StructRNA *bpy_context_module = nullptr; /* for fast access */

/* Angelo: the exact readers reuse results only within a callback-free span. The Python fence
 * enables this check on its thread and translates a refusal at its boundary. */
static thread_local bool angelo_exact_read_active = false;
static thread_local bool angelo_program_read_active = false;
static PyObject *angelo_exact_read_exception = nullptr;

ScopedAngeloProgramReadPause::ScopedAngeloProgramReadPause()
    : previous_(angelo_program_read_active)
{
  angelo_program_read_active = false;
}

ScopedAngeloProgramReadPause::~ScopedAngeloProgramReadPause()
{
  angelo_program_read_active = previous_;
}

static bool angelo_exact_read_refuse(const StructRNA *type, const char *property = nullptr)
{
  PyObject *args = Py_BuildValue("(sz)", RNA_struct_identifier(type), property);
  if (args) {
    PyErr_SetObject(angelo_exact_read_exception, args);
    Py_DECREF(args);
  }
  return false;
}

static bool angelo_rna_has_storage(PropertyRNA *prop)
{
  return RNA_property_is_runtime(prop) && (RNA_property_flag(prop) & PROP_IDPROPERTY);
}

static IDProperty *angelo_stored_rna_property(PointerRNA *ptr, PropertyRNA *prop)
{
  const IDProperty *group = RNA_struct_system_idprops(ptr, false);
  return group && group->type == IDP_GROUP ?
             IDP_GetPropertyFromGroup(group, RNA_property_identifier(prop)) :
             nullptr;
}

static bool angelo_rna_read_guard_active()
{
  return angelo_exact_read_active || angelo_program_read_active;
}

static bool angelo_exact_property_read_allowed(StructRNA *type, PropertyRNA *prop)
{
  if (angelo_rna_read_guard_active() && prop &&
      (BPY_rna_property_has_python_getter(prop) ||
       (angelo_exact_read_active && BPY_rna_property_has_python_enum_items(prop) &&
        !angelo_rna_has_storage(prop))))
  {
    const char *name = RNA_property_identifier(prop);
    const UString identifier(name);
    for (StructRNA *owner = type; owner; owner = RNA_struct_base(owner)) {
      if (RNA_struct_type_find_property_no_base(owner, identifier) == prop) {
        return angelo_exact_read_refuse(owner, name);
      }
    }
    return angelo_exact_read_refuse(type, name);
  }
  return true;
}

static bool angelo_rna_name_read_allowed(StructRNA *type)
{
  return !angelo_rna_read_guard_active() || !type ||
         angelo_exact_property_read_allowed(type, RNA_struct_name_property(type));
}

/**
 * 'Name' identifier for PyCapsule objects used internally by `bpy_rna.cc` to pass a #PointerRNA
 * pointer as argument when creating #BPy_StructRNA objects.
 */
static const char *BPy_capsule_PointerRNA_identifier = "BPy_PointerRNA_PyCapsule";

/** Basic container for a PropertyRNA and its PointerRNA. */
struct BPy_PropertyPointerRNA_Reference {
  const PointerRNA *ptr;
  PropertyRNA *prop;
};
/**
 * 'Name' identifier for PyCapsule objects used internally by `bpy_rna.cc` to pass a
 * #BPy_PropertyPointerRNA_Reference pointer as argument when creating #BPy_PropertyRNA and similar
 * objects.
 */
static const char *BPy_PropertyPointerRNA_capsule_identifier = "BPy_PropertyPointerRNA_PyCapsule";

/**
 * Return a new #BPy_FunctionRNA wrapping `ptr` & `func`.
 */
static PyObject *pyrna_func_CreatePyObject(const PointerRNA *ptr, FunctionRNA *func);

static PyObject *pyrna_struct_CreatePyObject_from_type(const PointerRNA *ptr,
                                                       PyTypeObject *tp,
                                                       bool *source_removed = nullptr,
                                                       PyObject **construction_capsule = nullptr);

static PyObject *pyrna_struct_CreatePyObject_ex(PointerRNA *ptr, bool *r_python_called);

static PyObject *pyrna_srna_Subtype(StructRNA *srna);
static StructRNA *srna_from_ptr(const PointerRNA *ptr);
static PyObject *pyrna_struct_Subtype(PointerRNA *ptr);
static PyObject *pyrna_prop_collection_values(BPy_PropertyRNA *self);

static PyObject *pyrna_register_class(PyObject *self, PyObject *py_class);
static PyObject *pyrna_unregister_class(PyObject *self, PyObject *py_class);


/* -------------------------------------------------------------------- */
/** \name Generic Python Utilities
 *
 * Could be moved to the `PyC_*` API, currently they're only needed locally.
 * \{ */

/**
 * Wrapper for #PyWeakref_GetRef that reports and clears errors.
 *
 * \return The referent (new strong reference) or nullptr if dead.
 *
 * \note This should only be used where the chance of an error is very low.
 * Otherwise it is better to call #PyWeakref_GetRef directly and handle the error
 * in a less generic way (possibly forwarding it to the caller).
 */
static PyObject *pyweakref_get_ref(PyObject *ref)
{
  PyObject *result = nullptr;
  if (PyWeakref_GetRef(ref, &result) == -1) [[unlikely]] {
    /* This hints at a bug, it's not expected so being noisy is OK. */
    CLOG_WARN(BPY_LOG_RNA, "unexpected error accessing weak-reference");
    /* Prints and clears the error. */
    PyErr_Print();
  }
  return result;
}

/** \} */

/**
 * The `bpy_types-custom_properties` references is created as part of API doc generation.
 * When expanded line reads: "Limited to: Types with Custom Property Support".
 */
#define BPY_DOC_ID_PROP_TYPE_NOTE \
  "   .. note::\n" \
  "\n" \
  "      Limited to: :ref:`bpy_types-custom_properties`.\n"

int pyrna_struct_validity_check_only(const BPy_StructRNA *pysrna)
{
  pyrna_dependent_check(const_cast<BPyRNA_DependentLink &>(pysrna->dependent));
  if (pysrna->ptr->has_type()) {
    return 0;
  }
  return -1;
}

void pyrna_struct_validity_exception_only(const BPy_StructRNA *pysrna)
{
  PyErr_Format(
      PyExc_ReferenceError, "StructRNA of type %.200s has been removed", Py_TYPE(pysrna)->tp_name);
}

int pyrna_struct_validity_check(const BPy_StructRNA *pysrna)
{
  pyrna_dependent_check(const_cast<BPyRNA_DependentLink &>(pysrna->dependent));
  if (pysrna->ptr->has_type()) {
    return 0;
  }
  pyrna_struct_validity_exception_only(pysrna);
  return -1;
}

/** Angelo: false with ReferenceError set when the function's struct has been freed. */
static bool pyrna_func_validity_check(const BPy_FunctionRNA *self)
{
  pyrna_dependent_check(const_cast<BPyRNA_DependentLink &>(self->dependent));
  if (self->ptr.has_value() && self->ptr->type) {
    return true;
  }
  PyErr_Format(
      PyExc_ReferenceError, "Function %.200s of a removed struct", Py_TYPE(self)->tp_name);
  return false;
}

int pyrna_prop_validity_check(const BPy_PropertyRNA *self)
{
  pyrna_dependent_check(const_cast<BPyRNA_DependentLink &>(self->dependent));
  if (self->ptr->has_type()) {
    /* Also covers an RNA-backed array or mathutils view acquired before the fence opened. */
    return angelo_exact_property_read_allowed(self->ptr->type, self->prop) ? 0 : -1;
  }
  PyErr_Format(
      PyExc_ReferenceError, "PropertyRNA of type %.200s has been removed", Py_TYPE(self)->tp_name);
  return -1;
}

void pyrna_invalidate(BPy_DummyPointerRNA *self)
{
  self->ptr->invalidate();
}

/* -------------------------------------------------------------------- */
/** \name Dependent Wrappers (Angelo)
 *
 * A struct with a shared Python instance (#RNA_struct_instance: IDs, the dependency graph and its
 * instances iterator, operators, gizmos, render engines) has one wrapper Blender invalidates when
 * the struct is freed: the one its instance slot holds (#BPY_DECREF_RNA_INVALIDATE). Stock Blender
 * leaves every other wrapper and iterator over the struct's memory pointing at freed memory, and
 * reading or writing through one crashes (SIGSEGV) or reads whatever took the memory. Every such
 * "dependent" is linked to the shared wrapper of the struct that owns its memory
 * (#BPy_StructRNA::dependent) and invalidated with it, so it raises the usual ReferenceError:
 *
 * - Aliases, other wrappers of a struct with a slot: a type change that refines to another RNA
 *   type (a light's `type`) makes the next lookup replace the shared wrapper and the script's old
 *   one becomes an alias (#pyrna_struct_CreatePyObject); `type_recast()` goes the same way; and
 *   `Sub(obj)` or `bpy.types.ID(obj)` makes one (#pyrna_struct_init).
 * - Every other `bpy_struct`, `bpy_prop`, `bpy_prop_array` and `bpy_func` (and so every mathutils
 *   value that reads through one), linked when it is made to its root
 *   (#pyrna_root_shared_wrapper): the struct's own slot, else its owner ID, else its nearest
 *   ancestor with a shared wrapper.
 * - Collection iterators, linked to the same root as the collection; invalidating one ends its
 *   iteration while the memory is still valid.
 * - `IDPropertyGroup`, `IDPropertyArray` and `IDPropertyUIManager`, linked to their owner ID
 *   (`idprop_py_api.cc`).
 *
 * A wrapper is made from a valid one (its accessors check validity first), so linking reads only
 * live memory. A dependent unlinks itself when it is deallocated. Every list change holds the GIL.
 * \{ */

static void pyrna_prop_collection_iter_owner_freed(BPy_PropertyCollectionIterRNA *self);

static bool pyrna_dependent_is_linked(const BPyRNA_DependentLink &node)
{
  return node.prev != nullptr;
}

static void pyrna_dependent_unlink(BPyRNA_DependentLink *node)
{
  BLI_assert(node->prev != nullptr);
  node->prev->next = node->next;
  if (node->next) {
    node->next->prev = node->prev;
  }
  node->prev = nullptr;
  node->next = nullptr;
  node->head = nullptr;
}

/** Link `node`, which is in no list, right after the head of `shared`. */
static void pyrna_dependent_link(BPy_StructRNA *shared, BPyRNA_DependentLink *node)
{
  BPyRNA_DependentLink *head = &shared->dependent;
  BLI_assert(node != head && node->prev == nullptr && node->next == nullptr);
  BLI_assert(head->prev == nullptr);
  node->prev = head;
  node->next = head->next;
  node->head = reinterpret_cast<PyObject *>(shared);
  if (head->next) {
    head->next->prev = node;
  }
  head->next = node;
}

/** `replaced` was the shared wrapper until `shared` took its slot: it and its dependents move. */
static void pyrna_struct_dependents_adopt(BPy_StructRNA *shared, BPy_StructRNA *replaced)
{
  BLI_assert(replaced->dependent.prev == nullptr);
  while (BPyRNA_DependentLink *node = replaced->dependent.next) {
    pyrna_dependent_unlink(node);
    pyrna_dependent_link(shared, node);
  }
  replaced->dependent.object = reinterpret_cast<PyObject *>(replaced);
  replaced->dependent.kind = BPyRNA_DependentLink::Kind::Pointer;
  pyrna_dependent_link(shared, &replaced->dependent);
}

/** Link `self` (a wrapper or iterator object) to `shared` with its own `node`. */
static void pyrna_dependent_attach(BPy_StructRNA *shared,
                                   PyObject *self,
                                   BPyRNA_DependentLink *node,
                                   const BPyRNA_DependentLink::Kind kind)
{
  if (pyrna_dependent_is_linked(*node)) {
    pyrna_dependent_unlink(node);
  }
  if (shared == nullptr || reinterpret_cast<PyObject *>(shared) == self) {
    return;
  }
  node->object = self;
  node->kind = kind;
  pyrna_dependent_link(shared, node);
}

static void pyrna_extra_watches_clear(BPyRNA_DependentLink &node)
{
  if (node.extra_watches) {
    mem_lifetime::clear(node.extra_watches->runtime_type);
    mem_lifetime::clear(node.extra_watches->detail);
    delete node.extra_watches;
    node.extra_watches = nullptr;
  }
}

static void pyrna_dependent_watches_clear(BPyRNA_DependentLink &node)
{
  node.attribute_mode_sensitive = false;
  mem_lifetime::clear(node.data_watch);
  mem_lifetime::clear(node.detail_watch);
  pyrna_extra_watches_clear(node);
}

void pyrna_dependent_detach(BPyRNA_DependentLink *node)
{
  pyrna_dependent_watches_clear(*node);
  if (pyrna_dependent_is_linked(*node)) {
    pyrna_dependent_unlink(node);
  }
}

/**
 * Whether a shared wrapper may be made for a struct of `type` here: an ID's always, another
 * struct's only when it is not registerable (the dependency graph). A registerable struct's
 * instance (an operator, a gizmo) is its Python class instance, which #bpy_class_call makes.
 */
static bool pyrna_struct_instance_may_create(StructRNA *type)
{
  return RNA_struct_is_ID(type) || RNA_struct_register(type) == nullptr;
}

/** The wrapper in `instance` (the slot of `ptr`'s struct), made if allowed and missing. */
static BPy_StructRNA *pyrna_shared_wrapper_ensure(PointerRNA &ptr, void **instance)
{
  if (*instance == nullptr && pyrna_struct_instance_may_create(ptr.type)) {
    PyObject *made = pyrna_struct_CreatePyObject(&ptr);
    if (made == nullptr) {
      PyErr_Clear(); /* No link: the wrapper behaves as in stock. */
      return nullptr;
    }
    Py_DECREF(made); /* The instance slot keeps its own reference. */
  }
  return static_cast<BPy_StructRNA *>(*instance);
}

/**
 * Whether Blender moves data this ID owns in RNA to another ID instance, so that freeing the ID
 * does not free it: no wrapper of that data is rooted on the ID (only the ID's own wrappers, as in
 * stock). The transfers, by owner:
 *
 * - The window manager: a file read with UI keeps the running WM's address
 *   (#BKE_lib_id_swap_full in `blendfile.cc`, so add-ons can hold key-maps, #86431) and moves the
 *   key configurations, key-maps and key-map items into the WM it keeps (`wm_files.cc`,
 *   #wm_file_read_setup_wm_use_new) before the other one is freed; the windows' runtime moves
 *   into the file's windows (#wm_window_substitute_old). Add-ons keep `(km, kmi)` from register
 *   to unregister across loads.
 * - Screens: maximize and full screen move an area's space data and regions into a temporary
 *   screen and back (#ED_area_data_swap), and free the temporary screen afterwards.
 *
 * Every other owner frees what its RNA owns with it. Work-spaces and kept UI move between mains
 * as whole IDs (`blendfile.cc`, #swap_old_bmain_data_for_blendfile), which keeps their wrappers
 * valid; an ID swap that moves contents and an evaluated copy's in-place update invalidate the
 * moved data where they happen (#BKE_libblock_py_sub_data_invalidate).
 */
static bool pyrna_id_data_is_transferred(const ID *id)
{
  return ELEM(GS(id->name), ID_WM, ID_SCR);
}

/** The ID `ptr` wraps when its struct is an ID, else null. */
static ID *pyrna_ptr_as_id(const PointerRNA &ptr)
{
  return (ptr.type && ptr.data && RNA_struct_is_ID(ptr.type)) ? static_cast<ID *>(ptr.data) :
                                                                nullptr;
}

/**
 * The shared wrapper whose struct owns `ptr`'s memory: the struct's own instance slot (the
 * dependency graph, whatever owner its pointer names), else its owner ID's, else its nearest
 * ancestor's existing one. Null when there is none, or when that root is an ID whose data the
 * window manager transfers (#pyrna_id_data_is_transferred): the wrapper then stays unlinked, as
 * in stock. The returned wrapper is borrowed: the instance slot owns it.
 */
static BPy_StructRNA *pyrna_root_shared_wrapper(PointerRNA &ptr)
{
  if (ptr.type == nullptr || ptr.data == nullptr) {
    return nullptr;
  }
  if (void **instance = RNA_struct_instance(&ptr)) {
    if (const ID *id = pyrna_ptr_as_id(ptr)) {
      if (pyrna_id_data_is_transferred(id)) {
        return nullptr;
      }
    }
    if (BPy_StructRNA *shared = pyrna_shared_wrapper_ensure(ptr, instance)) {
      return shared;
    }
  }
  if (ID *owner = ptr.owner_id) {
    if (pyrna_id_data_is_transferred(owner)) {
      return nullptr;
    }
    if (owner->py_instance) {
      return static_cast<BPy_StructRNA *>(owner->py_instance);
    }
    PointerRNA owner_ptr = RNA_id_pointer_create(owner);
    return pyrna_shared_wrapper_ensure(owner_ptr, &owner->py_instance);
  }
  for (int64_t i = ptr.ancestors.size() - 1; i >= 0; i--) {
    PointerRNA ancestor(nullptr, ptr.ancestors[i].type, ptr.ancestors[i].data);
    if (ancestor.type && ancestor.data) {
      if (const ID *id = pyrna_ptr_as_id(ancestor)) {
        if (pyrna_id_data_is_transferred(id)) {
          return nullptr;
        }
      }
      if (void **instance = RNA_struct_instance(&ancestor)) {
        if (*instance) {
          return static_cast<BPy_StructRNA *>(*instance);
        }
      }
    }
  }
  return nullptr;
}

void pyrna_dependent_attach_to_id(PyObject *object,
                                  BPyRNA_DependentLink *node,
                                  ID *owner,
                                  const BPyRNA_DependentLink::Kind kind)
{
  node->object = object;
  node->kind = kind;
  if (owner == nullptr || pyrna_id_data_is_transferred(owner)) {
    return;
  }
  BPy_StructRNA *shared = static_cast<BPy_StructRNA *>(owner->py_instance);
  if (shared == nullptr) {
    PointerRNA owner_ptr = RNA_id_pointer_create(owner);
    shared = pyrna_shared_wrapper_ensure(owner_ptr, &owner->py_instance);
  }
  pyrna_dependent_attach(shared, object, node, kind);
}

static bool pyrna_watch_pointer(mem_lifetime::Watch &watch, PointerRNA &ptr)
{
  const void *data = ptr.data;
  const void *scope = nullptr;
  if (ptr.owner_id && data) {
    /* Embedded ID state already goes away with the owner. The common ID itself needs
     * neither a registry lookup nor a mutex. */
    if (ptr.type == RNA_MeshPolygon) {
      /* A face is indexed relative to this mesh's offset array. Another mesh can
       * keep the old shared array allocated after this slot changes. */
      const Mesh *mesh = reinterpret_cast<const Mesh *>(ptr.owner_id);
      data = &mesh->face_offset_indices;
      scope = data;
    }
    else if (ptr.type == RNA_MaterialSlot) {
      /* MaterialSlot encodes its index as an offset from the object's ID, not a
       * data address. Its backing storage for the link property is matbits. */
      const Object *object = reinterpret_cast<const Object *>(ptr.owner_id);
      const uintptr_t index = uintptr_t(data) - uintptr_t(object);
      data = object->matbits && index < size_t(object->totcol) ? &object->matbits[index] : nullptr;
    }
    else if (data == ptr.owner_id && !pyrna_id_data_is_transferred(ptr.owner_id)) {
      data = nullptr;
    }
    else if (!pyrna_id_data_is_transferred(ptr.owner_id)) {
      const IDTypeInfo *info = BKE_idtype_get_info_from_id(ptr.owner_id);
      if (info && uintptr_t(data) - uintptr_t(ptr.owner_id) < info->struct_size) {
        data = nullptr;
      }
      else {
        AttributeOwner owner = AttributeOwner::from_id(ptr.owner_id);
        if (owner.is_valid() && owner.type() == AttributeOwnerType::GreasePencil) {
          for (const auto &ancestor : ptr.ancestors) {
            if (ancestor.type == RNA_GreasePencilDrawing) {
              owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, ancestor.data);
            }
          }
        }
        const bke::AttributeStorage *storage = owner.is_valid() ? owner.get_storage() : nullptr;
        scope = storage ? storage->runtime : nullptr;
      }
    }
  }
  /* Edit-mode Mesh attributes are CustomDataLayer entries, freed by the
   * guarded allocator; object-mode descriptors are C++ bke::Attribute objects. */
  const bool is_attribute = ptr.type && RNA_struct_is_a(ptr.type, RNA_Attribute);
  const bool mesh_attribute = is_attribute && ptr.owner_id && GS(ptr.owner_id->name) == ID_ME;
  const bool cpp_attribute = is_attribute && ptr.owner_id &&
                             (!mesh_attribute ||
                              !reinterpret_cast<Mesh *>(ptr.owner_id)->runtime->edit_mesh);
  if (is_attribute) {
    /* Descriptor identity survives a C++ storage move; its data buffer has a
     * separate watch scoped to the storage runtime. */
    scope = data;
  }
  const mem_lifetime::Source source = (ELEM(ptr.type, RNA_Struct, RNA_Function) || cpp_attribute) ?
                                          mem_lifetime::Source::Explicit :
                                          mem_lifetime::Source::Allocation;
  mem_lifetime::set(watch, data, scope, source);
  return data && mesh_attribute;
}

static bool pyrna_attribute_backing_matches(const ID *owner,
                                            const mem_lifetime::Watch &watch,
                                            const bool mode_sensitive)
{
  if (!mode_sensitive || !owner || GS(owner->name) != ID_ME) {
    return true;
  }
  const Mesh *mesh = reinterpret_cast<const Mesh *>(owner);
  return bool(mesh->runtime->edit_mesh) == (watch.source == mem_lifetime::Source::Allocation);
}

/* Non-runtime RNA descriptors live throughout Python's use of RNA. */
static PropertyRNA *pyrna_dynamic_property(PropertyRNA *prop)
{
  return prop && (RNA_property_is_idprop(prop) || RNA_property_is_runtime(prop)) ? prop : nullptr;
}

/* A transfer expires the association with a Screen, not the live UI allocation. */
static const char screen_owner_scope = 0;

static bool pyrna_ui_pointer_matches(const PointerRNA &ptr, const void *data)
{
  if (!data) {
    return false;
  }
  if (ptr.data == data) {
    return true;
  }
  for (const auto &ancestor : ptr.ancestors) {
    if (ancestor.type != RNA_Area && ancestor.type != RNA_Screen &&
        ancestor.data != ptr.owner_id && ancestor.data == data)
    {
      return true;
    }
  }
  return false;
}

static bool pyrna_ui_allocation_contains(const PointerRNA &ptr,
                                         const void *allocation,
                                         const bool include_ancestors)
{
  if (!allocation) {
    return false;
  }
  /* Only callers' live Main/list members are passed here, never a stored owner. */
  const uintptr_t begin = uintptr_t(allocation);
  const size_t size = MEM_allocN_len(allocation);
  const auto contains = [&](const void *data) { return uintptr_t(data) - begin < size; };
  if (contains(ptr.data)) {
    return true;
  }
  if (include_ancestors) {
    for (const auto &ancestor : ptr.ancestors) {
      /* Areas and Screens stay put when their Space/Region contents move. */
      if (ancestor.type != RNA_Area && ancestor.type != RNA_Screen &&
          ancestor.data != ptr.owner_id && contains(ancestor.data))
      {
        return true;
      }
    }
  }
  return false;
}

static bool pyrna_ui_area_contains(const PointerRNA &ptr, const ScrArea &area)
{
  if (pyrna_ui_allocation_contains(ptr, &area, false)) {
    return true;
  }
  const auto region_contains = [&](const ARegion &region) {
    return pyrna_ui_allocation_contains(ptr, &region, true) ||
           pyrna_ui_pointer_matches(ptr, region.regiondata);
  };
  for (const SpaceLink &space : area.spacedata) {
    if (pyrna_ui_allocation_contains(ptr, &space, true)) {
      return true;
    }
    for (const ARegion &region : space.regionbase) {
      if (region_contains(region)) {
        return true;
      }
    }
  }
  for (const ARegion &region : area.regionbase) {
    if (region_contains(region)) {
      return true;
    }
  }
  return false;
}

static void pyrna_ui_owner_assign(PointerRNA &ptr, bScreen &screen, ScrArea *area)
{
  const ID *old_owner = ptr.owner_id;
  ptr.owner_id = &screen.id;
  for (auto &ancestor : ptr.ancestors) {
    if (ancestor.type == RNA_Screen || ancestor.data == old_owner) {
      ancestor.type = RNA_Screen;
      ancestor.data = &screen;
    }
    else if (ancestor.type == RNA_Area && area) {
      ancestor.data = area;
    }
  }
}

static bool pyrna_ui_owner_refresh(PointerRNA &ptr)
{
  /* This rare path follows native membership, without RNA getters that can mutate data. */
  if (!G_MAIN) {
    return false;
  }
  for (bScreen &screen : G_MAIN->screens) {
    if (pyrna_ui_allocation_contains(ptr, &screen, false)) {
      pyrna_ui_owner_assign(ptr, screen, nullptr);
      return true;
    }
    for (ScrArea &area : screen.areabase) {
      if (pyrna_ui_area_contains(ptr, area)) {
        pyrna_ui_owner_assign(ptr, screen, &area);
        return true;
      }
    }
    for (const ARegion &region : screen.regionbase) {
      if (pyrna_ui_allocation_contains(ptr, &region, true) ||
          pyrna_ui_pointer_matches(ptr, region.regiondata))
      {
        pyrna_ui_owner_assign(ptr, screen, nullptr);
        return true;
      }
    }
    bool owns_property = false;
    const auto match_property = [&](IDProperty *property) {
      if (ptr.data == property) {
        owns_property = true;
      }
      for (const auto &ancestor : ptr.ancestors) {
        if (ancestor.data == property) {
          owns_property = true;
        }
      }
    };
    IDP_foreach_property(screen.id.properties, 0, match_property);
    IDP_foreach_property(screen.id.system_properties, 0, match_property);
    if (owns_property) {
      pyrna_ui_owner_assign(ptr, screen, nullptr);
      return true;
    }
  }
  for (wmWindowManager &wm : G_MAIN->wm) {
    for (wmWindow &window : wm.windows) {
      bScreen *screen = BKE_workspace_active_screen_get(window.workspace_hook);
      if (!screen) {
        continue;
      }
      for (ScrArea &area : window.global_areas.areabase) {
        if (pyrna_ui_area_contains(ptr, area)) {
          pyrna_ui_owner_assign(ptr, *screen, &area);
          return true;
        }
      }
    }
  }
  return false;
}

void BPY_rna_ui_owners_changed(const ScrArea *area_a, const ScrArea *area_b)
{
  if (!G_MAIN || !mem_lifetime::watch_count[0].load(std::memory_order_relaxed)) {
    return;
  }
  for (bScreen &screen : G_MAIN->screens) {
    for (const ScrArea &area : screen.areabase) {
      if (&area == area_a || &area == area_b) {
        mem_lifetime::invalidate(&screen, sizeof(screen), &screen_owner_scope);
        break;
      }
    }
  }
}

void BPyRNA_ConversionGuard::arm(PointerRNA &ptr, PropertyRNA *prop)
{
  Watches &watches = watches_.emplace();
  watches.attribute_mode_sensitive = pyrna_watch_pointer(watches.data, ptr);
  mem_lifetime::set(watches.property, pyrna_dynamic_property(prop));
  const bool screen_owner = ptr.owner_id && GS(ptr.owner_id->name) == ID_SCR;
  mem_lifetime::set(watches.owner, ptr.owner_id, screen_owner ? &screen_owner_scope : nullptr);
  if (ptr.type && (ptr.type->flag & STRUCT_RUNTIME)) {
    mem_lifetime::set(watches.type, ptr.type, nullptr, mem_lifetime::Source::Explicit);
  }
}

BPyRNA_ConversionGuard::Watches::~Watches()
{
  mem_lifetime::clear(data);
  mem_lifetime::clear(property);
  mem_lifetime::clear(owner);
  mem_lifetime::clear(type);
}

bool BPyRNA_ConversionGuard::check_watched()
{
  if (!ptr_->type) {
    PyErr_SetString(PyExc_ReferenceError, "RNA destination was removed during Python conversion");
    return false;
  }
  if (!watches_) {
    return true;
  }
  Watches &watches = *watches_;
  if (mem_lifetime::expired(watches.data) || mem_lifetime::expired(watches.property) ||
      mem_lifetime::expired(watches.type))
  {
    PyErr_SetString(PyExc_ReferenceError, "RNA destination was removed during Python conversion");
    return false;
  }
  if (mem_lifetime::expired(watches.owner)) {
    if (watches.owner.scope != &screen_owner_scope || !pyrna_ui_owner_refresh(*ptr_)) {
      PyErr_SetString(PyExc_ReferenceError, "RNA owner was removed during Python conversion");
      return false;
    }
    mem_lifetime::set(watches.owner, ptr_->owner_id, &screen_owner_scope);
  }
  if (!pyrna_attribute_backing_matches(
          ptr_->owner_id, watches.data, watches.attribute_mode_sensitive))
  {
    PyErr_SetString(PyExc_ReferenceError, "RNA backing changed during Python conversion");
    return false;
  }
  return true;
}

static bool pyrna_conversion_is_primitive(PyObject *value)
{
  return PyFloat_CheckExact(value) || PyLong_CheckExact(value) || PyBool_Check(value) ||
         PyUnicode_CheckExact(value) || PyBytes_CheckExact(value) || value == Py_None;
}

static BPyRNA_ExtraWatches &pyrna_extra_watches_ensure(BPyRNA_DependentLink &node)
{
  if (!node.extra_watches) {
    node.extra_watches = new BPyRNA_ExtraWatches{};
  }
  return *node.extra_watches;
}

static void pyrna_pointer_watches_set(BPyRNA_DependentLink &node, PointerRNA &ptr)
{
  mem_lifetime::clear(node.detail_watch);
  pyrna_extra_watches_clear(node);
  node.attribute_mode_sensitive = pyrna_watch_pointer(node.data_watch, ptr);
  if (ptr.owner_id && GS(ptr.owner_id->name) == ID_SCR) {
    mem_lifetime::set(node.detail_watch, ptr.owner_id, &screen_owner_scope);
  }
  if (ptr.type && (ptr.type->flag & STRUCT_RUNTIME)) {
    mem_lifetime::set(pyrna_extra_watches_ensure(node).runtime_type,
                      ptr.type,
                      nullptr,
                      mem_lifetime::Source::Explicit);
  }
}

static void pyrna_watch_detail(
    BPyRNA_DependentLink &node,
    const void *detail,
    const mem_lifetime::Source source = mem_lifetime::Source::Allocation)
{
  if (node.detail_watch.address && node.detail_watch.scope == &screen_owner_scope) {
    /* Most UI descriptors are static, so their embedded detail watch can track
     * the Screen without allocating. Dynamic descriptors need a second watch. */
    if (detail || node.extra_watches) {
      mem_lifetime::set(pyrna_extra_watches_ensure(node).detail, detail, nullptr, source);
    }
  }
  else {
    mem_lifetime::set(node.detail_watch, detail, nullptr, source);
  }
}

/** Link a new wrapper (`bpy_struct`, `bpy_prop`, `bpy_func`) holding `ptr` to its root. */
static void pyrna_pointer_wrapper_attach(PyObject *self,
                                         BPyRNA_DependentLink *node,
                                         PointerRNA &ptr)
{
  pyrna_dependent_attach(
      pyrna_root_shared_wrapper(ptr), self, node, BPyRNA_DependentLink::Kind::Pointer);
  /* The owner list already covers the ID itself. Watch interior and ownerless data too. */
  node->object = self;
  node->kind = BPyRNA_DependentLink::Kind::Pointer;
  pyrna_pointer_watches_set(*node, ptr);
}

/**
 * Link a wrapper made from another one (#pyrna_struct_init) to its struct's shared wrapper, when
 * the struct has one, or else to its root.
 */
static void pyrna_struct_alias_attach(BPy_StructRNA *self)
{
  pyrna_dependent_detach(&self->dependent);
  if (!self->ptr.has_value() || self->ptr->type == nullptr || self->ptr->data == nullptr) {
    return;
  }
  PointerRNA &ptr = *self->ptr;
  void **instance = RNA_struct_instance(&ptr);
  if (instance && *instance && *instance != self) {
    pyrna_dependent_attach(static_cast<BPy_StructRNA *>(*instance),
                           reinterpret_cast<PyObject *>(self),
                           &self->dependent,
                           BPyRNA_DependentLink::Kind::Pointer);
    return;
  }
  if (instance == nullptr) {
    pyrna_pointer_wrapper_attach(reinterpret_cast<PyObject *>(self), &self->dependent, ptr);
  }
}

static void pyrna_dependent_invalidate(BPyRNA_DependentLink *node)
{
  pyrna_dependent_watches_clear(*node);
  switch (node->kind) {
    case BPyRNA_DependentLink::Kind::Pointer: {
      BPy_DummyPointerRNA *wrapper = reinterpret_cast<BPy_DummyPointerRNA *>(node->object);
      if (wrapper->ptr.has_value()) {
        wrapper->ptr->invalidate();
      }
      break;
    }
    case BPyRNA_DependentLink::Kind::CollectionIterator:
      pyrna_prop_collection_iter_owner_freed(
          reinterpret_cast<BPy_PropertyCollectionIterRNA *>(node->object));
      break;
    case BPyRNA_DependentLink::Kind::IDProperty:
      BPy_IDProperty_owner_freed(node->object);
      break;
    case BPyRNA_DependentLink::Kind::IDPropertyUIManager:
      BPy_IDPropertyUIManager_owner_freed(node->object);
      break;
  }
}

void pyrna_dependent_check_slow(BPyRNA_DependentLink &node)
{
  const bool detail_expired = mem_lifetime::expired(node.detail_watch);
  bool removed = mem_lifetime::expired(node.data_watch) ||
                 (node.extra_watches && (mem_lifetime::expired(node.extra_watches->runtime_type) ||
                                         mem_lifetime::expired(node.extra_watches->detail))) ||
                 (detail_expired && node.detail_watch.scope != &screen_owner_scope);
  if (!removed && node.attribute_mode_sensitive) {
    ID *owner = nullptr;
    if (node.kind == BPyRNA_DependentLink::Kind::Pointer) {
      auto *wrapper = reinterpret_cast<BPy_DummyPointerRNA *>(node.object);
      if (wrapper->ptr) {
        owner = wrapper->ptr->owner_id;
      }
    }
    else if (node.kind == BPyRNA_DependentLink::Kind::CollectionIterator) {
      auto *wrapper = reinterpret_cast<BPy_PropertyCollectionIterRNA *>(node.object);
      if (wrapper->iter) {
        owner = wrapper->iter->parent.owner_id;
      }
    }
    removed = !pyrna_attribute_backing_matches(owner, node.data_watch, true);
  }
  if (!removed && detail_expired) {
    ID *owner = nullptr;
    if (node.kind == BPyRNA_DependentLink::Kind::Pointer) {
      auto *wrapper = reinterpret_cast<BPy_DummyPointerRNA *>(node.object);
      if (wrapper->ptr.has_value() && pyrna_ui_owner_refresh(*wrapper->ptr)) {
        owner = wrapper->ptr->owner_id;
      }
    }
    else if (node.kind == BPyRNA_DependentLink::Kind::CollectionIterator) {
      auto *wrapper = reinterpret_cast<BPy_PropertyCollectionIterRNA *>(node.object);
      if (wrapper->iter.has_value() && pyrna_ui_owner_refresh(wrapper->iter->parent)) {
        owner = wrapper->iter->parent.owner_id;
        if (wrapper->iter->valid &&
            wrapper->iter->ptr.owner_id == reinterpret_cast<ID *>(node.detail_watch.address) &&
            !pyrna_ui_owner_refresh(wrapper->iter->ptr))
        {
          owner = nullptr;
        }
      }
    }
    removed = !owner;
    if (owner) {
      mem_lifetime::set(node.detail_watch, owner, &screen_owner_scope);
    }
  }
  if (removed) {
    if (pyrna_dependent_is_linked(node)) {
      pyrna_dependent_unlink(&node);
    }
    pyrna_dependent_invalidate(&node);
  }
}

void pyrna_struct_dependents_invalidate(BPy_StructRNA *shared)
{
  while (BPyRNA_DependentLink *node = shared->dependent.next) {
    pyrna_dependent_unlink(node);
    pyrna_dependent_invalidate(node);
  }
}

void pyrna_struct_pointer_retarget(BPy_StructRNA *self, const PointerRNA &ptr)
{
  const BPyRNA_DependentLink &node = self->dependent;
  if (self->ptr.has_value() && self->ptr->type == ptr.type && self->ptr->data == ptr.data &&
      self->ptr->owner_id == ptr.owner_id && !mem_lifetime::expired(node.data_watch) &&
      !mem_lifetime::expired(node.detail_watch) &&
      (!node.extra_watches || (!mem_lifetime::expired(node.extra_watches->runtime_type) &&
                               !mem_lifetime::expired(node.extra_watches->detail))))
  {
    return;
  }
  /* Blender deliberately keeps bpy.data and bpy.context while replacing their target.
   * A mark from the previous target must not invalidate the newly installed pointer. */
  pyrna_struct_dependents_invalidate(self);
  pyrna_dependent_detach(&self->dependent);
  self->ptr = ptr;
  pyrna_pointer_wrapper_attach(reinterpret_cast<PyObject *>(self), &self->dependent, *self->ptr);
}

void pyrna_struct_sub_data_dependents_invalidate(BPy_StructRNA *shared)
{
  const void *data = shared->ptr.has_value() ? shared->ptr->data : nullptr;
  /* Unlink first and hold each one: ending an iterator can release other wrappers. */
  Vector<BPyRNA_DependentLink *> stale;
  for (BPyRNA_DependentLink *node = shared->dependent.next; node; node = node->next) {
    /* A wrapper of the struct itself (an alias, a view, a property of the struct) reads it anew;
     * everything else points into the data being replaced. */
    if (node->kind == BPyRNA_DependentLink::Kind::Pointer) {
      BPy_DummyPointerRNA *wrapper = reinterpret_cast<BPy_DummyPointerRNA *>(node->object);
      if (wrapper->ptr.has_value() && wrapper->ptr->data == data) {
        continue;
      }
    }
    stale.append(node);
  }
  for (BPyRNA_DependentLink *node : stale) {
    Py_INCREF(node->object);
    pyrna_dependent_unlink(node);
  }
  for (BPyRNA_DependentLink *node : stale) {
    pyrna_dependent_invalidate(node);
    Py_DECREF(node->object);
  }
}

/** \} */

static void pyrna_prop_warn_deprecated(const PointerRNA *ptr,
                                       const PropertyRNA *prop,
                                       const DeprecatedRNA *deprecated)
{
  PyErr_WarnFormat(PyExc_DeprecationWarning,
                   1,
                   "'%s.%s' is expected to be removed in Blender %d.%d",
                   RNA_struct_identifier(ptr->type),
                   RNA_property_identifier(prop),
                   deprecated->removal_version / 100,
                   deprecated->removal_version % 100,
                   deprecated->note);
}

static bool pyrna_status_ok_or_error(eRNAStatus status, const char *error_prefix)
{
  switch (status) {
    case eRNAStatus::Success: {
      return true;
    }
    case eRNAStatus::IndexOutOfRange: {
      PyErr_Format(PyExc_IndexError, "%.200s: index out of range", error_prefix);
      return false;
    }
    case eRNAStatus::Immutable: {
      PyErr_Format(PyExc_TypeError, "%.200s: is not editable", error_prefix);
      return false;
    }
    case eRNAStatus::Unsupported: {
      PyErr_Format(PyExc_TypeError, "%.200s: not supported for this collection", error_prefix);
      return false;
    }
  }

  BLI_assert_unreachable();
  return true;
}

#ifdef USE_PYRNA_INVALIDATE_GC
#  define FROM_GC(g) ((PyObject *)(((PyGC_Head *)g) + 1))

/* Only for sizeof(). */
struct gc_generation {
  PyGC_Head head;
  int threshold;
  int count;
} gc_generation;

static void id_release_gc(struct ID *id)
{
  uint j;
  // uint i = 0;
  for (j = 0; j < 3; j++) {
    /* Hack below to get the 2 other lists from _PyGC_generation0 that are normally not exposed. */
    PyGC_Head *gen = (PyGC_Head *)(((char *)_PyGC_generation0) + (sizeof(gc_generation) * j));
    PyGC_Head *g = gen->gc.gc_next;
    while ((g = g->gc.gc_next) != gen) {
      PyObject *ob = FROM_GC(g);
      if (PyType_IsSubtype(Py_TYPE(ob), &pyrna_struct_Type) ||
          PyType_IsSubtype(Py_TYPE(ob), &pyrna_prop_Type))
      {
        BPy_DummyPointerRNA *ob_ptr = (BPy_DummyPointerRNA *)ob;
        if (ob_ptr->ptr->owner_id == id) {
          pyrna_invalidate(ob_ptr);
          // printf("freeing: %p %s, %.200s\n", (void *)ob, id->name, Py_TYPE(ob)->tp_name);
          // i++;
        }
      }
    }
  }
  // printf("id_release_gc freed '%s': %d\n", id->name, i);
}
#endif

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
// #define DEBUG_RNA_WEAKREF

struct GHash *id_weakref_pool = nullptr;
static PyObject *id_free_weakref_cb(PyObject *weakinfo_pair, PyObject *weakref);
static PyMethodDef id_free_weakref_cb_def = {
    "id_free_weakref_cb", (PyCFunction)id_free_weakref_cb, METH_O, nullptr};

/**
 * Only used when there are values left on exit (causing memory leaks).
 */
static void id_weakref_pool_free_value_fn(void *p)
{
  GHash *weakinfo_hash = static_cast<GHash *>(p);
  BLI_ghash_free(weakinfo_hash, nullptr, nullptr);
}

/* Adds a reference to the list, remember to decref. */
static GHash *id_weakref_pool_get(ID *id)
{
  GHash *weakinfo_hash = static_cast<GHash *>(BLI_ghash_lookup(id_weakref_pool, (void *)id));
  if (weakinfo_hash == nullptr) {
    /* This could be a set, values are used to keep a reference back to the ID
     * (all of them are the same). */
    weakinfo_hash = BLI_ghash_ptr_new("rna_id");
    BLI_ghash_insert(id_weakref_pool, id, weakinfo_hash);
  }
  return weakinfo_hash;
}

/* Called from pyrna_struct_CreatePyObject() and pyrna_prop_CreatePyObject(). */
static void id_weakref_pool_add(ID *id, BPy_DummyPointerRNA *pyrna)
{
  PyObject *weakref;
  PyObject *weakref_capsule;
  PyObject *weakref_cb_py;

  /* Create a new function instance and insert the list as 'self'
   * so we can remove ourself from it. */
  GHash *weakinfo_hash = id_weakref_pool_get(id); /* New or existing. */

  weakref_capsule = PyCapsule_New(weakinfo_hash, nullptr, nullptr);
  weakref_cb_py = PyCFunction_New(&id_free_weakref_cb_def, weakref_capsule);
  Py_DECREF(weakref_capsule);

  /* Add weakref to weakinfo_hash list. */
  weakref = PyWeakref_NewRef((PyObject *)pyrna, weakref_cb_py);

  Py_DECREF(weakref_cb_py); /* Function owned by the weakref now. */

  /* Important to add at the end of the hash, since first removal looks at the end. */

  /* Using a hash table as a set, all 'id's are the same. */
  BLI_ghash_insert(weakinfo_hash, weakref, id);
  /* weakinfo_hash owns the weakref */
}

/* Workaround to get the last id without a lookup. */
static ID *_id_tmp_ptr;
static void value_id_set(void *id)
{
  _id_tmp_ptr = (ID *)id;
}

static void id_release_weakref_list(struct ID *id, GHash *weakinfo_hash);
static PyObject *id_free_weakref_cb(PyObject *weakinfo_pair, PyObject *weakref)
{
  /* Important to search backwards. */
  GHash *weakinfo_hash = static_cast<GHash *>(PyCapsule_GetPointer(weakinfo_pair, nullptr));

  if (BLI_ghash_len(weakinfo_hash) > 1) {
    BLI_ghash_remove(weakinfo_hash, weakref, nullptr, nullptr);
  }
  else { /* Get the last id and free it. */
    BLI_ghash_remove(weakinfo_hash, weakref, nullptr, value_id_set);
    id_release_weakref_list(_id_tmp_ptr, weakinfo_hash);
  }

  Py_DECREF(weakref);

  Py_RETURN_NONE;
}

static void id_release_weakref_list(struct ID *id, GHash *weakinfo_hash)
{
  GHashIterator weakinfo_hash_iter;

  BLI_ghashIterator_init(&weakinfo_hash_iter, weakinfo_hash);

#  ifdef DEBUG_RNA_WEAKREF
  fprintf(stdout, "id_release_weakref: '%s', %d items\n", id->name, BLI_ghash_len(weakinfo_hash));
#  endif

  while (!BLI_ghashIterator_done(&weakinfo_hash_iter)) {
    PyObject *weakref = (PyObject *)BLI_ghashIterator_getKey(&weakinfo_hash_iter);
    PyObject *item = pyweakref_get_ref(weakref);
    if (item) {
#  ifdef DEBUG_RNA_WEAKREF
      PyC_ObSpit("id_release_weakref item ", item);
#  endif
      pyrna_invalidate((BPy_DummyPointerRNA *)item);
      Py_DECREF(item);
    }

    Py_DECREF(weakref);

    BLI_ghashIterator_step(&weakinfo_hash_iter);
  }

  BLI_ghash_remove(id_weakref_pool, (void *)id, nullptr, nullptr);
  BLI_ghash_free(weakinfo_hash, nullptr, nullptr);
}

static void id_release_weakref(struct ID *id)
{
  GHash *weakinfo_hash = static_cast<GHash *>(BLI_ghash_lookup(id_weakref_pool, (void *)id));
  if (weakinfo_hash) {
    id_release_weakref_list(id, weakinfo_hash);
  }
}

#endif /* USE_PYRNA_INVALIDATE_WEAKREF */

struct BPy_NamePropAsPyObject_Cache {
  PyObject *(*nameprop_as_py_object_fn)(const char *, Py_ssize_t);
  PropertyRNA *nameprop;
};

/**
 * Wrapper for #RNA_struct_name_get_alloc_ex that handles non UTF8 names, see #142909.
 */
static PyObject *pyrna_struct_get_nameprop_as_pyobject(
    PointerRNA *ptr, BPy_NamePropAsPyObject_Cache &nameprop_cache)
{
  char fixedbuf[256];
  int name_len;
  PropertyRNA *nameprop;
  char *name_ptr = RNA_struct_name_get_alloc_ex(
      ptr, fixedbuf, sizeof(fixedbuf), &name_len, &nameprop);
  if (name_ptr) [[likely]] {
    /* In most cases this only runs once. */
    if (nameprop != nameprop_cache.nameprop) [[unlikely]] {
      nameprop_cache.nameprop = nameprop;
      const PropertySubType subtype = RNA_property_subtype(nameprop);
      if (ELEM(subtype, PROP_FILEPATH, PROP_DIRPATH, PROP_FILENAME)) {
        nameprop_cache.nameprop_as_py_object_fn = PyC_UnicodeFromBytesAndSize;
      }
      else {
        nameprop_cache.nameprop_as_py_object_fn = PyUnicode_FromStringAndSize;
      }
    }
    PyObject *result = nameprop_cache.nameprop_as_py_object_fn(name_ptr, name_len);
    /* The string data may be corrupt if this asserts,
     * or not using a file-path sub-type when it should.. */
    BLI_assert(result != nullptr);
    if (name_ptr != fixedbuf) {
      MEM_delete(name_ptr);
    }
    return result;
  }
  return nullptr;
}

void BPY_id_release(ID *id)
{
#ifdef USE_PYRNA_INVALIDATE_GC
  id_release_gc(id);
#endif

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
  /* Check for nullptr since this may run before Python has been started. */
  if (id_weakref_pool != nullptr) {
    PyGILState_STATE gilstate = PyGILState_Ensure();

    id_release_weakref(id);

    PyGILState_Release(gilstate);
  }
#endif /* USE_PYRNA_INVALIDATE_WEAKREF */

  (void)id;
}

/** Angelo: a confined agent script may not change Preferences or the keymap (doc/angelo/script_confinement.rst). */
static bool angelo_write_refused(const PointerRNA *ptr, const char *what)
{
  if (!BLI_fileops_confine_possible()) {
    return false; /* Refused only while confined: no thread is (every set from Python; BLI_fileops.hh). */
  }
  if (const char *refusal = BPY_angelo_guard_write_refusal(ptr)) {
    BPY_angelo_guard_raise(refusal, what);
    return true;
  }
  return false;
}

/** Angelo: nor bring Python into the project (a driver expression, a style module). */
static bool angelo_value_refused(const PointerRNA *ptr,
                                 PropertyRNA *prop,
                                 const char *string_value,
                                 int int_value,
                                 bool pointer_set)
{
  if (!BLI_fileops_confine_possible()) {
    return false; /* As angelo_write_refused. */
  }
  if (const char *refusal = BPY_angelo_guard_value_refusal(
          ptr, prop, string_value, int_value, pointer_set))
  {
    BPY_angelo_guard_raise(refusal, RNA_property_identifier(prop));
    return true;
  }
  return false;
}

#ifdef USE_PEDANTIC_WRITE
/* Thread local as e.g. Python handlers in the render thread should not be
 * affected by Python UI drawing method in the main thread. */
static thread_local bool rna_disallow_writes = false;
#endif

/**
 * Angelo: held while Blender is inside a read-only function (a panel's or menu's draw, a poll, a list's draw_item:
 * instance construction, the call, releasing its objects, converting its result, reporting its error) of an agent
 * script's class, and from the rejection of any class's call (releasing its objects, reporting it) to the end of
 * that dispatch. Any Python running there (an `__init__`, a `__del__`, an exception hook, a nested list draw, an
 * `update=` callback the draw triggered, a gizmo's writable `setup` nested in its group's) can't register or
 * unregister a class or run an operator: Blender's caller may still be using a class's type (`ed_panel_draw` reads
 * `pt` after the draw). A count, so nested dispatches nest.
 * Independent of `rna_disallow_writes`, which stock clears for instance construction and nested writable calls.
 */
static thread_local int bpy_class_lifetime_lock = 0;
/**
 * Angelo: every read-only dispatch in progress, of any class. While it is non-zero, a confined agent script (an
 * `update=` it gave, reached from a stock panel's draw; a child panel of a stock parent) can't register or unregister
 * a class or run an operator either. Ordinary add-ons are not affected (upstream's behaviour).
 */
static thread_local int bpy_read_only_dispatch_depth = 0;

const char *pyrna_class_lifetime_refusal()
{
  if (bpy_class_lifetime_lock > 0 ||
      (bpy_read_only_dispatch_depth > 0 && BPY_angelo_guard_confined()))
  {
    return "cannot run while Blender is calling a class's read-only function";
  }
  return nullptr;
}

#ifdef USE_PEDANTIC_WRITE

static bool rna_id_write_error(PointerRNA *ptr, PyObject *key)
{
  ID *id = ptr->owner_id;
  if (id) {
    const short idcode = id->id_type();
    /* May need more ID types added here. */
    if (!ELEM(idcode, ID_WM, ID_SCR, ID_WS)) {
      const char *idtype = BKE_idtype_idcode_to_name(idcode);
      const char *pyname;
      if (key && PyUnicode_Check(key)) {
        pyname = PyUnicode_AsUTF8(key);
      }
      else {
        pyname = "<UNKNOWN>";
      }

      /* Make a nice string error. */
      BLI_assert(idtype != nullptr);
      PyErr_Format(PyExc_AttributeError,
                   "Writing to ID classes in this context is not allowed: "
                   "%.200s, %.200s data-block, error setting %.200s.%.200s",
                   id->name + 2,
                   idtype,
                   RNA_struct_identifier(ptr->type),
                   pyname);

      return true;
    }
  }
  return false;
}
#endif /* USE_PEDANTIC_WRITE */

#ifdef USE_PEDANTIC_WRITE

/* NOTE: Without the GIL, this can cause problems when called from threads, see: #127767. */

bool pyrna_write_check()
{
  BLI_assert(PyGILState_Check());

  return !rna_disallow_writes;
}

void pyrna_write_set(bool val)
{
  BLI_assert(PyGILState_Check());

  rna_disallow_writes = !val;
}

void pyrna_context_init(bContext *C)
{
  CTX_rna_disallow_write_set_p(C, &rna_disallow_writes);
}

void pyrna_context_clear(bContext *C)
{
  CTX_rna_disallow_write_set_p(C, nullptr);
}
#else  /* USE_PEDANTIC_WRITE */
bool pyrna_write_check()
{
  BLI_assert(PyGILState_Check());

  return true;
}
void pyrna_write_set(bool /*val*/)
{
  BLI_assert(PyGILState_Check());

  /* pass */
}
void pyrna_context_init(bContext * /*C*/) {}
void pyrna_context_clear(bContext * /*C*/) {}
#endif /* USE_PEDANTIC_WRITE */

static Py_ssize_t pyrna_prop_collection_length(BPy_PropertyRNA *self);
static Py_ssize_t pyrna_prop_array_length(BPy_PropertyArrayRNA *self);
static int pyrna_py_to_prop(PointerRNA *ptr,
                            PropertyRNA *prop,
                            void *data,
                            PyObject *value,
                            const char *error_prefix,
                            PyObject **r_value_coerce);
static int deferred_register_prop(StructRNA *srna, PyObject *key, PyObject *item);

}  // namespace blender

#ifdef USE_MATHUTILS
#  include "../mathutils/mathutils.hh" /* So we can have mathutils callbacks. */

namespace blender {

static PyObject *pyrna_prop_array_subscript_slice(BPy_PropertyArrayRNA *self,
                                                  PointerRNA *ptr,
                                                  PropertyRNA *prop,
                                                  Py_ssize_t start,
                                                  Py_ssize_t step,
                                                  Py_ssize_t slice_length,
                                                  Py_ssize_t array_length);
static short pyrna_rotation_euler_order_get(PointerRNA *ptr,
                                            const short order_fallback,
                                            PropertyRNA **r_prop_eul_order);

/* `bpyrna` vector/euler/quaternion callbacks. */
static uchar mathutils_rna_array_cb_index = -1; /* Index for our callbacks. */

/* Sub-type not used much yet. */
#  define MATHUTILS_CB_SUBTYPE_EUL 0
#  define MATHUTILS_CB_SUBTYPE_VEC 1
#  define MATHUTILS_CB_SUBTYPE_QUAT 2
#  define MATHUTILS_CB_SUBTYPE_COLOR 3

static int mathutils_rna_generic_check(BaseMathObject *bmo)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  return self->prop ? 0 : -1;
}

static int mathutils_rna_vector_get(BaseMathObject *bmo, int subtype)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }

  RNA_property_float_get_array(&self->ptr.value(), self->prop, bmo->data);

  /* Euler order exception. */
  if (subtype == MATHUTILS_CB_SUBTYPE_EUL) {
    EulerObject *eul = reinterpret_cast<EulerObject *>(bmo);
    PropertyRNA *prop_eul_order = nullptr;
    eul->order = pyrna_rotation_euler_order_get(&self->ptr.value(), eul->order, &prop_eul_order);
  }

  return 0;
}

static int mathutils_rna_vector_set(BaseMathObject *bmo, int subtype)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);
  float min, max;

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return -1;
  }
  if (BLI_fileops_confine_possible()) {
    const int len = RNA_property_array_length(&self->ptr.value(), self->prop);
    if (BPY_angelo_guard_rna_write_target_refused(&self->ptr.value(), self->prop) ||
        BPY_angelo_guard_rna_float_array_refused(&self->ptr.value(), self->prop, bmo->data, len, true))
    {
      RNA_property_float_get_array(&self->ptr.value(), self->prop, bmo->data);
      return -1;
    }
  }

#  ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return -1;
  }
#  endif /* USE_PEDANTIC_WRITE */

  if (!RNA_property_editable_flag(&self->ptr.value(), self->prop)) {
    PyErr_Format(PyExc_AttributeError,
                 "bpy_prop \"%.200s.%.200s\" is read-only",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(self->prop));
    return -1;
  }

  RNA_property_float_range(&self->ptr.value(), self->prop, &min, &max);

  if (min != -FLT_MAX || max != FLT_MAX) {
    int i, len = RNA_property_array_length(&self->ptr.value(), self->prop);
    for (i = 0; i < len; i++) {
      CLAMP(bmo->data[i], min, max);
    }
  }

  RNA_property_float_set_array(&self->ptr.value(), self->prop, bmo->data);
  if (RNA_property_update_check(self->prop)) {
    RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
  }

  /* Euler order exception. */
  if (subtype == MATHUTILS_CB_SUBTYPE_EUL) {
    EulerObject *eul = reinterpret_cast<EulerObject *>(bmo);
    PropertyRNA *prop_eul_order = nullptr;
    const short order = pyrna_rotation_euler_order_get(
        &self->ptr.value(), eul->order, &prop_eul_order);
    if (order != eul->order) {
      RNA_property_enum_set(&self->ptr.value(), prop_eul_order, eul->order);
      if (RNA_property_update_check(prop_eul_order)) {
        RNA_property_update(BPY_context_get(), &self->ptr.value(), prop_eul_order);
      }
    }
  }
  return 0;
}

static int mathutils_rna_vector_get_index(BaseMathObject *bmo, int /*subtype*/, int index)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }

  bmo->data[index] = RNA_property_float_get_index(&self->ptr.value(), self->prop, index);
  return 0;
}

static int mathutils_rna_vector_set_index(BaseMathObject *bmo, int /*subtype*/, int index)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return -1;
  }
  if (BLI_fileops_confine_possible()) {
    if (BPY_angelo_guard_rna_write_target_refused(&self->ptr.value(), self->prop, index) ||
        BPY_angelo_guard_rna_float_refused(
            &self->ptr.value(), self->prop, double(bmo->data[index]), true))
    {
      bmo->data[index] = RNA_property_float_get_index(&self->ptr.value(), self->prop, index);
      return -1;
    }
  }

#  ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return -1;
  }
#  endif /* USE_PEDANTIC_WRITE */

  if (!RNA_property_editable_flag(&self->ptr.value(), self->prop)) {
    PyErr_Format(PyExc_AttributeError,
                 "bpy_prop \"%.200s.%.200s\" is read-only",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(self->prop));
    return -1;
  }

  RNA_property_float_clamp(&self->ptr.value(), self->prop, &bmo->data[index]);
  RNA_property_float_set_index(&self->ptr.value(), self->prop, index, bmo->data[index]);

  if (RNA_property_update_check(self->prop)) {
    RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
  }

  return 0;
}

static Mathutils_Callback mathutils_rna_array_cb = {
    static_cast<BaseMathCheckFunc>(mathutils_rna_generic_check),
    static_cast<BaseMathGetFunc>(mathutils_rna_vector_get),
    static_cast<BaseMathSetFunc>(mathutils_rna_vector_set),
    static_cast<BaseMathGetIndexFunc>(mathutils_rna_vector_get_index),
    static_cast<BaseMathSetIndexFunc>(mathutils_rna_vector_set_index),
};

/* BPY/RNA matrix callbacks. */
static uchar mathutils_rna_matrix_cb_index = -1; /* Index for our callbacks. */

static int mathutils_rna_matrix_get(BaseMathObject *bmo, int /*subtype*/)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }

  RNA_property_float_get_array(&self->ptr.value(), self->prop, bmo->data);
  return 0;
}

static int mathutils_rna_matrix_set(BaseMathObject *bmo, int /*subtype*/)
{
  BPy_PropertyRNA *self = reinterpret_cast<BPy_PropertyRNA *>(bmo->cb_user);

  PYRNA_PROP_CHECK_INT(self);

  if (self->prop == nullptr) {
    return -1;
  }
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return -1;
  }
  if (BLI_fileops_confine_possible()) {
    const int len = RNA_property_array_length(&self->ptr.value(), self->prop);
    if (BPY_angelo_guard_rna_write_target_refused(&self->ptr.value(), self->prop) ||
        BPY_angelo_guard_rna_float_array_refused(
            &self->ptr.value(), self->prop, bmo->data, len, false))
    {
      RNA_property_float_get_array(&self->ptr.value(), self->prop, bmo->data);
      return -1;
    }
  }

#  ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return -1;
  }
#  endif /* USE_PEDANTIC_WRITE */

  if (!RNA_property_editable_flag(&self->ptr.value(), self->prop)) {
    PyErr_Format(PyExc_AttributeError,
                 "bpy_prop \"%.200s.%.200s\" is read-only",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(self->prop));
    return -1;
  }

  /* Can ignore clamping here. */
  RNA_property_float_set_array(&self->ptr.value(), self->prop, bmo->data);

  if (RNA_property_update_check(self->prop)) {
    RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
  }
  return 0;
}

static Mathutils_Callback mathutils_rna_matrix_cb = {
    mathutils_rna_generic_check,
    mathutils_rna_matrix_get,
    mathutils_rna_matrix_set,
    nullptr,
    nullptr,
};

static short pyrna_rotation_euler_order_get(PointerRNA *ptr,
                                            const short order_fallback,
                                            PropertyRNA **r_prop_eul_order)
{
  /* Attempt to get order. */
  if (*r_prop_eul_order == nullptr) {
    *r_prop_eul_order = RNA_struct_find_property(ptr, "rotation_mode");
  }

  if (*r_prop_eul_order) {
    const short order = RNA_property_enum_get(ptr, *r_prop_eul_order);
    /* Could be quaternion or axis-angle. */
    if (order >= EULER_ORDER_XYZ && order <= EULER_ORDER_ZYX) {
      return order;
    }
  }

  return order_fallback;
}

#endif /* USE_MATHUTILS */

/**
 * Note that #PROP_NONE is included as a vector subtype. this is because it is handy to
 * have x/y access to fcurve keyframes and other fixed size float arrays of length 2-4.
 */
#define PROP_ALL_VECTOR_SUBTYPES \
  PROP_COORDS: \
  case PROP_TRANSLATION: \
  case PROP_DIRECTION: \
  case PROP_VELOCITY: \
  case PROP_ACCELERATION: \
  case PROP_XYZ: \
  case PROP_XYZ_LENGTH

PyObject *pyrna_math_object_from_array(PointerRNA *ptr, PropertyRNA *prop)
{
  PyObject *ret = nullptr;

#ifdef USE_MATHUTILS
  int subtype, totdim;
  int len;
  const int flag = RNA_property_flag(prop);
  const int type = RNA_property_type(prop);
  const bool is_thick = (flag & PROP_THICK_WRAP) != 0;

  /* disallow dynamic sized arrays to be wrapped since the size could change
   * to a size mathutils does not support */
  if (flag & PROP_DYNAMIC) {
    return nullptr;
  }

  len = RNA_property_array_length(ptr, prop);
  if (type == PROP_FLOAT) {
    /* pass */
  }
  else if (type == PROP_INT) {
    if (is_thick) {
      goto thick_wrap_slice;
    }
    else {
      return nullptr;
    }
  }
  else {
    return nullptr;
  }

  subtype = RNA_property_subtype(prop);
  totdim = RNA_property_array_dimension(ptr, prop, nullptr);

  if (totdim == 1 || (totdim == 2 && subtype == PROP_MATRIX)) {
    if (!is_thick) {
      /* Owned by the mathutils PyObject. */
      ret = pyrna_prop_CreatePyObject(ptr, prop);
    }

    switch (subtype) {
      case PROP_ALL_VECTOR_SUBTYPES:
        if (len >= 2 && len <= 4) {
          if (is_thick) {
            ret = Vector_CreatePyObject(nullptr, len, nullptr);
            RNA_property_float_get_array(ptr, prop, (reinterpret_cast<VectorObject *>(ret))->vec);
          }
          else {
            PyObject *vec_cb = Vector_CreatePyObject_cb(
                ret, len, mathutils_rna_array_cb_index, MATHUTILS_CB_SUBTYPE_VEC);
            Py_DECREF(ret); /* The vector owns 'ret' now. */
            ret = vec_cb;   /* Return the vector instead. */
          }
        }
        break;
      case PROP_MATRIX:
        if (len == 16) {
          if (is_thick) {
            ret = Matrix_CreatePyObject(nullptr, 4, 4, nullptr);
            RNA_property_float_get_array(
                ptr, prop, (reinterpret_cast<MatrixObject *>(ret))->matrix);
          }
          else {
            PyObject *mat_cb = Matrix_CreatePyObject_cb(
                ret, 4, 4, mathutils_rna_matrix_cb_index, 0);
            Py_DECREF(ret); /* The matrix owns 'ret' now. */
            ret = mat_cb;   /* Return the matrix instead. */
          }
        }
        else if (len == 9) {
          if (is_thick) {
            ret = Matrix_CreatePyObject(nullptr, 3, 3, nullptr);
            RNA_property_float_get_array(
                ptr, prop, (reinterpret_cast<MatrixObject *>(ret))->matrix);
          }
          else {
            PyObject *mat_cb = Matrix_CreatePyObject_cb(
                ret, 3, 3, mathutils_rna_matrix_cb_index, 0);
            Py_DECREF(ret); /* The matrix owns 'ret' now. */
            ret = mat_cb;   /* Return the matrix instead. */
          }
        }
        break;
      case PROP_EULER:
      case PROP_QUATERNION:
        if (len == 3) { /* Euler. */
          if (is_thick) {
            /* Attempt to get order,
             * only needed for thick types since wrapped with update via callbacks. */
            PropertyRNA *prop_eul_order = nullptr;
            const short order = pyrna_rotation_euler_order_get(
                ptr, EULER_ORDER_XYZ, &prop_eul_order);

            ret = Euler_CreatePyObject(nullptr, order, nullptr); /* TODO: get order from RNA. */
            RNA_property_float_get_array(ptr, prop, (reinterpret_cast<EulerObject *>(ret))->eul);
          }
          else {
            /* Order will be updated from callback on use. */
            /* TODO: get order from RNA. */
            PyObject *eul_cb = Euler_CreatePyObject_cb(
                ret, EULER_ORDER_XYZ, mathutils_rna_array_cb_index, MATHUTILS_CB_SUBTYPE_EUL);
            Py_DECREF(ret); /* The euler owns 'ret' now. */
            ret = eul_cb;   /* Return the euler instead. */
          }
        }
        else if (len == 4) {
          if (is_thick) {
            ret = Quaternion_CreatePyObject(nullptr, nullptr);
            RNA_property_float_get_array(
                ptr, prop, (reinterpret_cast<QuaternionObject *>(ret))->quat);
          }
          else {
            PyObject *quat_cb = Quaternion_CreatePyObject_cb(
                ret, mathutils_rna_array_cb_index, MATHUTILS_CB_SUBTYPE_QUAT);
            Py_DECREF(ret); /* The quat owns 'ret' now. */
            ret = quat_cb;  /* Return the quat instead. */
          }
        }
        break;
      case PROP_COLOR:
      case PROP_COLOR_GAMMA:
        if (len == 3) { /* Color. */
          if (is_thick) {
            ret = Color_CreatePyObject(nullptr, nullptr);
            RNA_property_float_get_array(ptr, prop, (reinterpret_cast<ColorObject *>(ret))->col);
          }
          else {
            PyObject *col_cb = Color_CreatePyObject_cb(
                ret, mathutils_rna_array_cb_index, MATHUTILS_CB_SUBTYPE_COLOR);
            Py_DECREF(ret); /* The color owns 'ret' now. */
            ret = col_cb;   /* Return the color instead. */
          }
        }
        break;
      default:
        break;
    }
  }

  if (ret == nullptr) {
    if (is_thick) {
    /* This is an array we can't reference (since it is not thin wrappable)
     * and cannot be coerced into a mathutils type, so return as a list. */
    thick_wrap_slice:
      ret = pyrna_prop_array_subscript_slice(nullptr, ptr, prop, 0, 1, len, len);
    }
    else {
      ret = pyrna_prop_CreatePyObject(ptr, prop); /* Owned by the mathutils PyObject. */
    }
  }
#else  /* USE_MATHUTILS */
  (void)ptr;
  (void)prop;
#endif /* USE_MATHUTILS */

  return ret;
}

/* NOTE(@ideasman42): Regarding comparison `__cmp__`:
 * checking the 'ptr->data' matches works in almost all cases,
 * however there are a few RNA properties that are fake sub-structs and
 * share the pointer with the parent, in those cases this happens 'a.b == a'
 * see: r43352 for example.
 *
 * So compare the 'ptr->type' as well to avoid this problem.
 * It's highly unlikely this would happen that 'ptr->data' and 'ptr->prop' would match,
 * but _not_ 'ptr->type' but include this check for completeness. */

static int pyrna_struct_compare(BPy_StructRNA *a, BPy_StructRNA *b)
{
  return (((a->ptr->data == b->ptr->data) && (a->ptr->type == b->ptr->type)) ? 0 : -1);
}

static int pyrna_prop_compare(BPy_PropertyRNA *a, BPy_PropertyRNA *b)
{
  return (
      ((a->prop == b->prop) && (a->ptr->data == b->ptr->data) && (a->ptr->type == b->ptr->type)) ?
          0 :
          -1);
}

static PyObject *pyrna_struct_richcmp(PyObject *a, PyObject *b, int op)
{
  PyObject *res;
  int ok = -1; /* Zero is true. */

  if (BPy_StructRNA_Check(a) && BPy_StructRNA_Check(b)) {
    ok = pyrna_struct_compare(reinterpret_cast<BPy_StructRNA *>(a),
                              reinterpret_cast<BPy_StructRNA *>(b));
  }

  switch (op) {
    case Py_NE:
      ok = !ok;
      ATTR_FALLTHROUGH;
    case Py_EQ:
      res = ok ? Py_False : Py_True;
      break;

    case Py_LT:
    case Py_LE:
    case Py_GT:
    case Py_GE:
      res = Py_NotImplemented;
      break;
    default:
      PyErr_BadArgument();
      return nullptr;
  }

  return Py_NewRef(res);
}

static PyObject *pyrna_prop_richcmp(PyObject *a, PyObject *b, int op)
{
  PyObject *res;
  int ok = -1; /* Zero is true. */

  if (BPy_PropertyRNA_Check(a) && BPy_PropertyRNA_Check(b)) {
    ok = pyrna_prop_compare(reinterpret_cast<BPy_PropertyRNA *>(a),
                            reinterpret_cast<BPy_PropertyRNA *>(b));
  }

  switch (op) {
    case Py_NE:
      ok = !ok;
      ATTR_FALLTHROUGH;
    case Py_EQ:
      res = ok ? Py_False : Py_True;
      break;

    case Py_LT:
    case Py_LE:
    case Py_GT:
    case Py_GE:
      res = Py_NotImplemented;
      break;
    default:
      PyErr_BadArgument();
      return nullptr;
  }

  return Py_NewRef(res);
}

/*----------------------repr--------------------------------------------*/
static PyObject *pyrna_struct_str(BPy_StructRNA *self)
{
  PyObject *ret;
  const char *name;
  const char *extra_info = "";

  if (!PYRNA_STRUCT_IS_VALID(self)) {
    return PyUnicode_FromFormat("<bpy_struct, %.200s invalid>", Py_TYPE(self)->tp_name);
  }

  ID *id = self->ptr->owner_id;
  if (id && id != DEG_get_original(id)) {
    extra_info = ", evaluated";
  }

  /* Print name if available.
   *
   * Always include the pointer address since it can help identify unique data,
   * or when data is re-allocated internally. */
  name = RNA_struct_name_get_alloc(&self->ptr.value(), nullptr, 0, nullptr);
  if (name) {
    ret = PyUnicode_FromFormat("<bpy_struct, %.200s(\"%.200s\") at %p%s>",
                               RNA_struct_identifier(self->ptr->type),
                               name,
                               self->ptr->data,
                               extra_info);
    MEM_delete(name);
    return ret;
  }

  return PyUnicode_FromFormat("<bpy_struct, %.200s at %p%s>",
                              RNA_struct_identifier(self->ptr->type),
                              self->ptr->data,
                              extra_info);
}

static PyObject *pyrna_struct_repr(BPy_StructRNA *self)
{
  ID *id = self->ptr->owner_id;
  PyObject *tmp_str;
  PyObject *ret;

  if (id == nullptr || !PYRNA_STRUCT_IS_VALID(self) || (DEG_get_original(id) != id)) {
    /* fallback */
    return pyrna_struct_str(self);
  }

  tmp_str = PyUnicode_FromString(id->name + 2);

  if (RNA_struct_is_ID(self->ptr->type) && (id->flag & ID_FLAG_EMBEDDED_DATA) == 0) {
    ret = PyUnicode_FromFormat(
        "bpy.data.%s[%R]", BKE_idtype_idcode_to_name_plural(id->id_type()), tmp_str);
  }
  else {
    ID *real_id = nullptr;
    const std::optional<std::string> path = RNA_path_from_real_ID_to_struct(
        G_MAIN, &self->ptr.value(), &real_id);
    if (path) {
      /* 'real_id' may be nullptr in some cases, although the only valid one is evaluated data,
       * which should have already been caught above.
       * So assert, but handle it without crashing for release builds. */
      BLI_assert(real_id != nullptr);

      if (real_id != nullptr) {
        Py_DECREF(tmp_str);
        tmp_str = PyUnicode_FromString(real_id->name + 2);
        ret = PyUnicode_FromFormat("bpy.data.%s[%R].%s",
                                   BKE_idtype_idcode_to_name_plural(real_id->id_type()),
                                   tmp_str,
                                   path->c_str());
      }
      else {
        /* Can't find the path, print something useful as a fallback. */
        ret = PyUnicode_FromFormat("bpy.data.%s[%R]...%s",
                                   BKE_idtype_idcode_to_name_plural(id->id_type()),
                                   tmp_str,
                                   RNA_struct_identifier(self->ptr->type));
      }
    }
    else {
      /* Can't find the path, print something useful as a fallback. */
      ret = PyUnicode_FromFormat("bpy.data.%s[%R]...%s",
                                 BKE_idtype_idcode_to_name_plural(id->id_type()),
                                 tmp_str,
                                 RNA_struct_identifier(self->ptr->type));
    }
  }

  Py_DECREF(tmp_str);

  return ret;
}

static PyObject *pyrna_prop_str(BPy_PropertyRNA *self)
{
  PyObject *ret;
  PointerRNA ptr;
  const char *name;
  const char *type_id = nullptr;
  char type_lower[64];
  char type_count[16];
  int type;

  PYRNA_PROP_CHECK_OBJ(self);

  type = RNA_property_type(self->prop);

  if (RNA_enum_id_from_value(rna_enum_property_type_items, type, &type_id) == 0) {
    /* Should never happen. */
    PyErr_SetString(PyExc_RuntimeError, "could not use property type, internal error");
    return nullptr;
  }

  STRNCPY_UTF8(type_lower, type_id);
  BLI_str_tolower_ascii(type_lower, sizeof(type_lower));

  int len = -1;
  if (type == PROP_COLLECTION) {
    len = pyrna_prop_collection_length(self);
  }
  else if (RNA_property_array_check(self->prop)) {
    len = pyrna_prop_array_length(reinterpret_cast<BPy_PropertyArrayRNA *>(self));
  }

  if (len != -1) {
    SNPRINTF_UTF8(type_count, "[%d]", len);
  }
  else {
    type_count[0] = '\0';
  }

  /* If a pointer, try to print name of pointer target too. */
  if (type == PROP_POINTER) {
    ptr = RNA_property_pointer_get(&self->ptr.value(), self->prop);
    name = RNA_struct_name_get_alloc(&ptr, nullptr, 0, nullptr);

    if (name) {
      ret = PyUnicode_FromFormat("<bpy_%.200s%.200s, %.200s.%.200s(\"%.200s\")>",
                                 type_lower,
                                 type_count,
                                 RNA_struct_identifier(self->ptr->type),
                                 RNA_property_identifier(self->prop),
                                 name);
      MEM_delete(name);
      return ret;
    }
  }
  if (type == PROP_COLLECTION) {
    if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(&self->ptr.value(),
                                                                           self->prop))
    {
      return PyUnicode_FromFormat("<bpy_%.200s%.200s, %.200s>",
                                  type_lower,
                                  type_count,
                                  RNA_struct_identifier(c_ptr->type));
    }
  }

  return PyUnicode_FromFormat("<bpy_%.200s%.200s, %.200s.%.200s>",
                              type_lower,
                              type_count,
                              RNA_struct_identifier(self->ptr->type),
                              RNA_property_identifier(self->prop));
}

static PyObject *pyrna_prop_repr_ex(BPy_PropertyRNA *self, const int index_dim, const int index)
{
  ID *id = self->ptr->owner_id;
  PyObject *tmp_str;
  PyObject *ret;

  PYRNA_PROP_CHECK_OBJ(self);

  if (id == nullptr) {
    /* Fallback. */
    return pyrna_prop_str(self);
  }

  tmp_str = PyUnicode_FromString(id->name + 2);

  /* Note that using G_MAIN is absolutely not ideal, but we have no access to actual Main DB from
   * here. */
  ID *real_id = nullptr;
  const std::optional<std::string> path = RNA_path_from_real_ID_to_property_index(
      G_MAIN, &self->ptr.value(), self->prop, index_dim, index, &real_id);

  if (path) {
    if (real_id != id) {
      Py_DECREF(tmp_str);
      tmp_str = PyUnicode_FromString(real_id->name + 2);
    }
    const char *data_delim = ((*path)[0] == '[') ? "" : ".";
    ret = PyUnicode_FromFormat("bpy.data.%s[%R]%s%s",
                               BKE_idtype_idcode_to_name_plural(real_id->id_type()),
                               tmp_str,
                               data_delim,
                               path->c_str());
  }
  else {
    /* Can't find the path, print something useful as a fallback. */
    ret = PyUnicode_FromFormat("bpy.data.%s[%R]...%s",
                               BKE_idtype_idcode_to_name_plural(id->id_type()),
                               tmp_str,
                               RNA_property_identifier(self->prop));
  }

  Py_DECREF(tmp_str);

  return ret;
}

static PyObject *pyrna_prop_repr(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  return pyrna_prop_repr_ex(self, 0, -1);
}

static PyObject *pyrna_prop_array_repr(BPy_PropertyArrayRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(reinterpret_cast<BPy_PropertyRNA *>(self));
  return pyrna_prop_repr_ex(
      reinterpret_cast<BPy_PropertyRNA *>(self), self->arraydim, self->arrayoffset);
}

static PyObject *pyrna_func_repr(BPy_FunctionRNA *self)
{
  if (!pyrna_func_validity_check(self)) {
    return nullptr;
  }
  return PyUnicode_FromFormat("<%.200s %.200s.%.200s()>",
                              Py_TYPE(self)->tp_name,
                              RNA_struct_identifier(self->ptr->type),
                              RNA_function_identifier(self->func));
}

static Py_hash_t pyrna_struct_hash(BPy_StructRNA *self)
{
  return Py_HashPointer(self->ptr->data);
}

/* From Python's meth_hash v3.1.2. */
static long pyrna_prop_hash(BPy_PropertyRNA *self)
{
  long x, y;
  if (!*self->ptr) {
    x = 0;
  }
  else {
    x = Py_HashPointer(self->ptr->data);
    if (x == -1) {
      return -1;
    }
  }
  y = Py_HashPointer(static_cast<void *>(self->prop));
  if (y == -1) {
    return -1;
  }
  x ^= y;
  if (x == -1) {
    x = -2;
  }
  return x;
}

#ifdef USE_PYRNA_STRUCT_REFERENCE
static int pyrna_struct_traverse(BPy_StructRNA *self, visitproc visit, void *arg)
{
  Py_VISIT(self->reference);
  return 0;
}

static int pyrna_struct_clear(BPy_StructRNA *self)
{
  Py_CLEAR(self->reference);
  return 0;
}
#endif /* !USE_PYRNA_STRUCT_REFERENCE */

#ifdef USE_PYRNA_STRUCT_REFERENCE
static void pyrna_struct_reference_set(BPy_StructRNA *self, PyObject *reference)
{
  if (self->reference) {
    PyObject_GC_UnTrack(self);
    Py_CLEAR(self->reference);
  }
  /* Reference is now nullptr. */

  if (reference) {
    self->reference = reference;
    Py_INCREF(reference);
    BLI_assert(!PyObject_GC_IsTracked((PyObject *)self));
    PyObject_GC_Track(self);
  }
}
#endif /* !USE_PYRNA_STRUCT_REFERENCE */

/* These dynamic enums evaluate the context graph even when only reading a value. The item
 * callback has no error return, so reject at the Python boundary before calling it. */
static bool pyrna_enum_restore_admit(PointerRNA *ptr, PropertyRNA *prop)
{
  if (!BLI_thread_is_main() && BKE_undosys_restore_protects_main() &&
      RNA_struct_is_a(ptr->type, RNA_DataTransferModifier) &&
      STR_ELEM(RNA_property_identifier(prop),
               "layers_uv_select_src",
               "layers_vcol_vert_select_src",
               "layers_vcol_loop_select_src") &&
      RNA_pointer_get(ptr, "object").data != nullptr)
  {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return false;
  }
  return true;
}

static const char *pyrna_enum_as_string(PointerRNA *ptr, PropertyRNA *prop)
{
  const EnumPropertyItem *item;
  const char *result;
  bool free = false;

  RNA_property_enum_items(BPY_context_get(), ptr, prop, &item, nullptr, &free);
  if (item) {
    result = pyrna_enum_repr(item);
  }
  else {
    result = "";
  }

  if (free) {
    MEM_delete(item);
  }

  return result;
}

static int pyrna_string_to_enum(
    PyObject *item, PointerRNA *ptr, PropertyRNA *prop, int *r_value, const char *error_prefix)
{
  if (!pyrna_enum_restore_admit(ptr, prop)) {
    return -1;
  }

  const char *param = PyUnicode_AsUTF8(item);

  if (param == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s expected a string enum, not %.200s",
                 error_prefix,
                 Py_TYPE(item)->tp_name);
    return -1;
  }

  if (!RNA_property_enum_value(BPY_context_get(), ptr, prop, param, r_value)) {
    const char *enum_str = pyrna_enum_as_string(ptr, prop);
    /* Angelo: a value Blender renamed or removed also names its replacement. */
    const char *renamed = BPY_angelo_renamed_api_hint(
        BPyRenamedUse::EnumItem, ptr->type, RNA_property_identifier(prop), param);
    PyErr_Format(PyExc_TypeError,
                 "%.200s enum \"%.200s\" not found in (%s)%s%s",
                 error_prefix,
                 param,
                 enum_str,
                 renamed ? ". " : "",
                 renamed ? renamed : "");
    MEM_delete(enum_str);
    return -1;
  }

  return 0;
}

static int pyrna_prop_to_enum_bitfield(
    PointerRNA *ptr, PropertyRNA *prop, PyObject *value, int *r_value, const char *error_prefix)
{
  const EnumPropertyItem *item;
  int ret;
  bool free = false;

  *r_value = 0;

  if (!PyAnySet_Check(value)) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s, %.200s.%.200s expected a set, not a %.200s",
                 error_prefix,
                 RNA_struct_identifier(ptr->type),
                 RNA_property_identifier(prop),
                 Py_TYPE(value)->tp_name);
    return -1;
  }

  RNA_property_enum_items(BPY_context_get(), ptr, prop, &item, nullptr, &free);

  if (item) {
    ret = pyrna_enum_bitfield_from_set(item, value, r_value, error_prefix);
  }
  else {
    if (PySet_GET_SIZE(value)) {
      PyErr_Format(PyExc_TypeError,
                   "%.200s: empty enum \"%.200s\" could not have any values assigned",
                   error_prefix,
                   RNA_property_identifier(prop));
      ret = -1;
    }
    else {
      ret = 0;
    }
  }

  if (free) {
    MEM_delete(item);
  }

  return ret;
}

static PyObject *pyrna_enum_to_py(PointerRNA *ptr, PropertyRNA *prop, int val)
{
  if (!pyrna_enum_restore_admit(ptr, prop)) {
    return nullptr;
  }

  PyObject *item, *ret = nullptr;

  if (RNA_property_flag(prop) & PROP_ENUM_FLAG) {
    const char *identifier[RNA_ENUM_BITFLAG_SIZE + 1];

    ret = PySet_New(nullptr);

    if (RNA_property_enum_bitflag_identifiers(BPY_context_get(), ptr, prop, val, identifier)) {
      int index;

      for (index = 0; identifier[index]; index++) {
        item = PyUnicode_FromString(identifier[index]);
        PySet_Add(ret, item);
        Py_DECREF(item);
      }
    }
  }
  else {
    const char *identifier;
    if (RNA_property_enum_identifier(BPY_context_get(), ptr, prop, val, &identifier)) {
      ret = PyUnicode_FromString(identifier);
    }
    else {
      /* Static, no need to free. */
      const EnumPropertyItem *enum_item;
      bool free_dummy;
      RNA_property_enum_items_ex(nullptr, ptr, prop, true, &enum_item, nullptr, &free_dummy);
      BLI_assert(!free_dummy);

      /* Do not print warning in case of #rna_enum_dummy_NULL_items,
       * this one will never match any value... */
      if (enum_item != rna_enum_dummy_NULL_items && !angelo_rna_read_guard_active()) {
        const char *ptr_name = RNA_struct_name_get_alloc(ptr, nullptr, 0, nullptr);

        /* Prefer not to fail silently in case of API errors, maybe disable it later. */
        CLOG_WARN(BPY_LOG_RNA,
                  "current value '%d' "
                  "matches no enum in '%s', '%s', '%s'",
                  val,
                  RNA_struct_identifier(ptr->type),
                  ptr_name,
                  RNA_property_identifier(prop));

#if 0 /* Gives Python decoding errors while generating docs :( */
        char error_str[256];
        BLI_snprintf_utf8(error_str,
                     sizeof(error_str),
                     "RNA Warning: Current value \"%d\" "
                     "matches no enum in '%s', '%s', '%s'",
                     val,
                     RNA_struct_identifier(ptr->type),
                     ptr_name,
                     RNA_property_identifier(prop));

        PyErr_Warn(PyExc_RuntimeWarning, error_str);
#endif

        if (ptr_name) {
          MEM_delete(ptr_name);
        }
      }

      ret = PyUnicode_FromString("");
#if 0
      PyErr_Format(PyExc_AttributeError, "RNA Error: Current value \"%d\" matches no enum", val);
      ret = nullptr;
#endif
    }
  }

  return ret;
}

PyObject *pyrna_prop_to_py(PointerRNA *ptr, PropertyRNA *prop)
{
  if (!angelo_exact_property_read_allowed(ptr->type, prop)) {
    return nullptr;
  }
  PyObject *ret;
  const int type = RNA_property_type(prop);

  if (!angelo_exact_read_active) {
    /* A Python warnings hook can run when a deprecated property is read. */
    if (const DeprecatedRNA *deprecated = RNA_property_deprecated(prop)) {
      pyrna_prop_warn_deprecated(ptr, prop, deprecated);
    }
  }

  if (RNA_property_array_check(prop)) {
    return pyrna_py_from_array(ptr, prop);
  }

  /* See if we can coerce into a Python type - 'PropertyType'. */
  switch (type) {
    case PROP_BOOLEAN:
      ret = PyBool_FromLong(RNA_property_boolean_get(ptr, prop));
      break;
    case PROP_INT:
      ret = PyLong_FromLong(RNA_property_int_get(ptr, prop));
      break;
    case PROP_FLOAT:
      ret = PyFloat_FromDouble(RNA_property_float_get(ptr, prop));
      break;
    case PROP_STRING: {
      const int subtype = RNA_property_subtype(prop);
      if (subtype == PROP_BYTESTRING) {
        /* Angelo: a plain getter fills the bytes object directly (one copy). The empty bytes
         * object is a shared singleton, so an empty string is read into a local byte. */
        PyObject *bytes = nullptr;
        bool allocation_failed = false;
        char empty[1];
        const bool direct = RNA_property_string_get_direct(
            ptr, prop, [&](const int length) -> char * {
              if (length == 0) {
                return empty;
              }
              bytes = PyBytes_FromStringAndSize(nullptr, length);
              if (bytes == nullptr) {
                /* The exception is set; the getter is not called. */
                allocation_failed = true;
                return nullptr;
              }
              return PyBytes_AS_STRING(bytes);
            });
        if (direct) {
          if (allocation_failed) {
            return nullptr;
          }
          /* Only this allocation's failure is an error: an exception raised earlier is not. */
          ret = bytes ? bytes : PyBytes_FromStringAndSize(nullptr, 0);
          break;
        }
      }
      const char *buf;
      int buf_len;
      char buf_fixed[32];

      buf = RNA_property_string_get_alloc(ptr, prop, buf_fixed, sizeof(buf_fixed), &buf_len);
#ifdef USE_STRING_COERCE
      /* Only file paths get special treatment, they may contain non UTF8 chars. */
      if (subtype == PROP_BYTESTRING) {
        ret = PyBytes_FromStringAndSize(buf, buf_len);
      }
      else if (ELEM(subtype, PROP_FILEPATH, PROP_DIRPATH, PROP_FILENAME)) {
        ret = PyC_UnicodeFromBytesAndSize(buf, buf_len);
      }
      else {
        ret = PyUnicode_FromStringAndSize(buf, buf_len);
      }
#else  /* USE_STRING_COERCE */
      if (subtype == PROP_BYTESTRING) {
        ret = PyBytes_FromStringAndSize(buf, buf_len);
      }
      else {
        ret = PyUnicode_FromStringAndSize(buf, buf_len);
      }
#endif /* USE_STRING_COERCE */
      if (buf_fixed != buf) {
        MEM_delete(buf);
      }
      break;
    }
    case PROP_ENUM: {
      if (angelo_exact_read_active && BPY_rna_property_has_python_enum_items(prop)) {
        /* Read the system property without mapping its number through the items callback.
         * An unset or obsolete property uses its declared default without changing the ID. */
        const IDProperty *stored = angelo_stored_rna_property(ptr, prop);
        const int value = stored && stored->type == IDP_INT ?
                              IDP_int_get(stored) :
                              RNA_property_enum_get_declared_default(prop);
        return PyLong_FromLong(value);
      }
      ret = pyrna_enum_to_py(ptr, prop, RNA_property_enum_get(ptr, prop));
      break;
    }
    case PROP_POINTER: {
      PointerRNA newptr;
      newptr = RNA_property_pointer_get(ptr, prop);
      if (newptr) {
        ret = pyrna_struct_CreatePyObject(&newptr);
      }
      else {
        ret = Py_None;
        Py_INCREF(ret);
      }
      break;
    }
    case PROP_COLLECTION:
      ret = pyrna_prop_CreatePyObject(ptr, prop);
      break;
    default:
      PyErr_Format(PyExc_TypeError,
                   "bpy_struct internal error: unknown type '%d' (pyrna_prop_to_py)",
                   type);
      ret = nullptr;
      break;
  }

  return ret;
}

int pyrna_pydict_to_props(PointerRNA *ptr,
                          PyObject *kw,
                          const bool all_args,
                          const char *error_prefix)
{
  int error_val = 0;
  int totkw;
  const char *arg_name = nullptr;
  PyObject *item;

  totkw = kw ? PyDict_Size(kw) : 0;

  RNA_STRUCT_BEGIN (ptr, prop) {
    arg_name = RNA_property_identifier(prop);

    if (STREQ(arg_name, "rna_type")) {
      continue;
    }

    if (kw == nullptr) {
      PyErr_Format(
          PyExc_TypeError, "%.200s: no keywords, expected \"%.200s\"", error_prefix, arg_name);
      error_val = -1;
      break;
    }

    item = PyDict_GetItemString(kw, arg_name); /* Won't set an error. */

    if (item == nullptr) {
      if (all_args) {
        PyErr_Format(PyExc_TypeError,
                     "%.200s: keyword \"%.200s\" missing",
                     error_prefix,
                     arg_name ? arg_name : "<UNKNOWN>");
        error_val = -1; /* pyrna_py_to_prop sets the error. */
        break;
      }
    }
    else {
      if (pyrna_py_to_prop(ptr, prop, nullptr, item, error_prefix, nullptr)) {
        error_val = -1;
        break;
      }
      totkw--;
    }
  }
  RNA_STRUCT_END;

  if (error_val == 0 && totkw > 0) { /* Some keywords were given that were not used :/. */
    PyObject *key, *value;
    Py_ssize_t pos = 0;

    while (PyDict_Next(kw, &pos, &key, &value)) {
      arg_name = PyUnicode_AsUTF8(key);
      if (RNA_struct_find_property(ptr, arg_name) == nullptr) {
        break;
      }
      arg_name = nullptr;
    }

    PyErr_Format(PyExc_TypeError,
                 "%.200s: keyword \"%.200s\" unrecognized",
                 error_prefix,
                 arg_name ? arg_name : "<UNKNOWN>");
    error_val = -1;
  }

  return error_val;
}

static int pyrna_py_to_prop(PointerRNA *ptr,
                            PropertyRNA *prop,
                            void *data,
                            PyObject *value,
                            const char *error_prefix,
                            PyObject **r_value_coerce)
{
  /* XXX hard limits should be checked here. */
  const int type = RNA_property_type(prop);
  const DeprecatedRNA *deprecated = RNA_property_deprecated(prop);
  BPyRNA_ConversionGuard guard(
      *ptr,
      prop,
      !pyrna_conversion_is_primitive(value) || deprecated || RNA_property_is_runtime(prop) ||
          ELEM(type, PROP_STRING, PROP_ENUM, PROP_POINTER, PROP_COLLECTION));

  if (angelo_write_refused(ptr, RNA_property_identifier(prop))) {
    return -1;
  }
  if (data == nullptr && BLI_fileops_confine_possible() &&
      BPY_angelo_guard_rna_write_target_refused(ptr, prop))
  {
    return -1;
  }

  if (deprecated) {
    pyrna_prop_warn_deprecated(ptr, prop, deprecated);
    if (!guard.check()) {
      return -1;
    }
  }

  if (RNA_property_array_check(prop)) {
    /* Done getting the length. */
    if (pyrna_py_to_array(ptr, prop, static_cast<char *>(data), value, error_prefix) == -1) {
      return -1;
    }
  }
  else {
    /* Normal Property (not an array). */

    /* See if we can coerce into a Python type - 'PropertyType'. */
    switch (type) {
      case PROP_BOOLEAN: {
        int param;
        /* Prefer not to have an exception here
         * however so many poll functions return None or a valid Object.
         * It's a hassle to convert these into a bool before returning. */
        if (RNA_parameter_flag(prop) & PARM_OUTPUT) {
          param = PyObject_IsTrue(value);
        }
        else {
          param = PyC_Long_AsI32(value);

          if (param & ~1) [[unlikely]] { /* Only accept 0/1. */
            param = -1;                  /* Error out below. */
          }
        }

        if (!guard.check()) {
          return -1;
        }
        if (param == -1) {
          PyErr_Format(PyExc_TypeError,
                       "%.200s %.200s.%.200s expected True/False or 0/1, not %.200s",
                       error_prefix,
                       RNA_struct_identifier(ptr->type),
                       RNA_property_identifier(prop),
                       Py_TYPE(value)->tp_name);
          return -1;
        }
        /* A confined agent script may not make code run when a file opens (a text's "Register"). */
        if (param) {
          if (const char *refusal = BPY_angelo_guard_load_time_refusal(ptr, prop)) {
            BPY_angelo_guard_raise(refusal, RNA_property_identifier(prop));
            return -1;
          }
          if (angelo_value_refused(ptr, prop, nullptr, param, false)) {
            return -1;
          }
        }

        if (data) {
          *(static_cast<bool *>(data)) = param;
        }
        else {
          RNA_property_boolean_set(ptr, prop, param);
        }

        break;
      }
      case PROP_INT: {
        int overflow;
        const long param = PyLong_AsLongAndOverflow(value, &overflow);
        if (!guard.check()) {
          return -1;
        }
        if (overflow || (param > INT_MAX) || (param < INT_MIN)) {
          PyErr_Format(PyExc_ValueError,
                       "%.200s %.200s.%.200s value not in 'int' range "
                       "(" STRINGIFY(INT_MIN) ", " STRINGIFY(INT_MAX) ")",
                       error_prefix,
                       RNA_struct_identifier(ptr->type),
                       RNA_property_identifier(prop));
          return -1;
        }
        if (param == -1 && PyErr_Occurred()) {
          PyErr_Format(PyExc_TypeError,
                       "%.200s %.200s.%.200s expected an int type, not %.200s",
                       error_prefix,
                       RNA_struct_identifier(ptr->type),
                       RNA_property_identifier(prop),
                       Py_TYPE(value)->tp_name);
          return -1;
        }

        int param_i = int(param);
        if (BLI_fileops_confine_possible() &&
            BPY_angelo_guard_rna_int_refused(ptr, prop, param_i, data == nullptr))
        {
          return -1;
        }
        if (data) {
          RNA_property_int_clamp(ptr, prop, &param_i);
          *(static_cast<int *>(data)) = param_i;
        }
        else {
          RNA_property_int_set(ptr, prop, param_i);
        }

        break;
      }
      case PROP_FLOAT: {
        const double param_d = PyFloat_AsDouble(value);
        if (!guard.check()) {
          return -1;
        }
        if (PyErr_Occurred()) {
          PyErr_Format(PyExc_TypeError,
                       "%.200s %.200s.%.200s expected a float type, not %.200s",
                       error_prefix,
                       RNA_struct_identifier(ptr->type),
                       RNA_property_identifier(prop),
                       Py_TYPE(value)->tp_name);
          return -1;
        }
        if (BLI_fileops_confine_possible() &&
            BPY_angelo_guard_rna_float_refused(ptr, prop, param_d, data == nullptr))
        {
          return -1;
        }
        const float param = float(param_d);

        if (data) {
          RNA_property_float_clamp(ptr, prop, const_cast<float *>(&param));
          *(static_cast<float *>(data)) = param;
        }
        else {
          RNA_property_float_set(ptr, prop, param);
        }

        break;
      }
      case PROP_STRING: {
        const int flag = RNA_property_flag(prop);
        const int subtype = RNA_property_subtype(prop);
        const char *param;

        if (value == Py_None) {
          if ((flag & PROP_NEVER_NULL) == 0) {
            if (data) {
              if (flag & PROP_THICK_WRAP) {
                *static_cast<char *>(data) = 0;
              }
              else {
                *(static_cast<char **>(data)) = static_cast<char *>(nullptr);
              }
            }
            else {
              RNA_property_string_set(ptr, prop, nullptr);
            }
          }
          else {
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s doesn't support None from string types",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop));
            return -1;
          }
        }
        else if (subtype == PROP_BYTESTRING) {

          /* Byte String. */

          param = PyBytes_AsString(value);

          if (param == nullptr) {
            if (PyBytes_Check(value)) {
              /* there was an error assigning a string type,
               * rather than setting a new error, prefix the existing one
               */
              PyC_Err_Format_Prefix(PyExc_TypeError,
                                    "%.200s %.200s.%.200s error assigning bytes",
                                    error_prefix,
                                    RNA_struct_identifier(ptr->type),
                                    RNA_property_identifier(prop));
            }
            else {
              PyErr_Format(PyExc_TypeError,
                           "%.200s %.200s.%.200s expected a bytes type, not %.200s",
                           error_prefix,
                           RNA_struct_identifier(ptr->type),
                           RNA_property_identifier(prop),
                           Py_TYPE(value)->tp_name);
            }

            return -1;
          }

          /* Angelo: a byte string can name a place too (the file browser's folder): judged as the text form is,
           * below (bpy_angelo_guard_confine_ops.cc, PLACE_STRINGS). */
          if (const char *refusal = BPY_angelo_guard_path_property_refusal(prop, param)) {
            BPY_angelo_guard_raise(refusal, param);
            return -1;
          }

          if (data) {
            if (flag & PROP_THICK_WRAP) {
              BLI_strncpy(static_cast<char *>(data), param, RNA_property_string_maxlength(prop));
            }
            else {
              *(static_cast<char **>(data)) = const_cast<char *>(param);
            }
          }
          else {
            RNA_property_string_set_bytes(ptr, prop, param, PyBytes_Size(value));
          }
        }
        else {
/* Unicode String. */
#ifdef USE_STRING_COERCE
          PyObject *value_coerce = nullptr;
          if (ELEM(subtype, PROP_FILEPATH, PROP_DIRPATH, PROP_FILENAME)) {
            /* TODO: get size. */
            param = PyC_UnicodeAsBytes(value, &value_coerce);
          }
          else {
            param = PyUnicode_AsUTF8(value);
          }
#else  /* USE_STRING_COERCE */
          param = PyUnicode_AsUTF8(value);
#endif /* USE_STRING_COERCE */

          if (param == nullptr) {
            if (PyUnicode_Check(value)) {
              /* there was an error assigning a string type,
               * rather than setting a new error, prefix the existing one
               */
              PyC_Err_Format_Prefix(PyExc_TypeError,
                                    "%.200s %.200s.%.200s error assigning string",
                                    error_prefix,
                                    RNA_struct_identifier(ptr->type),
                                    RNA_property_identifier(prop));
            }
            else {
              PyErr_Format(PyExc_TypeError,
                           "%.200s %.200s.%.200s expected a string type, not %.200s",
                           error_prefix,
                           RNA_struct_identifier(ptr->type),
                           RNA_property_identifier(prop),
                           Py_TYPE(value)->tp_name);
            }

            return -1;
          }

          if ((flag & PROP_PATH_SUPPORTS_BLEND_RELATIVE) == 0) {
            if (ELEM(subtype, PROP_FILEPATH, PROP_DIRPATH)) {
              if (BLI_path_is_rel(param)) {
                char warning_buf[256];
                SNPRINTF_UTF8(warning_buf,
                              "%.200s.%.200s: does not support blend relative \"//\" prefix",
                              RNA_struct_identifier(ptr->type),
                              RNA_property_identifier(prop));
                PyErr_WarnEx(PyExc_RuntimeWarning, warning_buf, 1);
                if (!guard.check()) {
#ifdef USE_STRING_COERCE
                  Py_XDECREF(value_coerce);
#endif
                  return -1;
                }
              }
            }
          }

          /* A confined agent script may not point a file or folder path at Angelo's private or startup
           * folders: every Blender writer that later uses the path is covered when it is set
           * (doc/angelo/script_confinement.rst). */
          /* Set from Python (a script, or Angelo's code on the agent's behalf): what the person typed into this
           * file or folder property no longer names a target for Angelo's writers (writable.cc, "typed"). */
          if (const char *refusal = BPY_angelo_guard_path_property_refusal(prop, param)) {
            BPY_angelo_guard_raise(refusal, param);
#ifdef USE_STRING_COERCE
            Py_XDECREF(value_coerce);
#endif
            return -1;
          }
          /* Data a Blender writer reads when it writes (a function's parameter is judged by what it does): only
           * where Angelo may write, or what the person typed there (the re-read of 9dcfb883ebb, MUST-1). Judged
           * before what the person typed is forgotten, so setting it again is allowed. */
          if (data == nullptr) {
            if (const char *refusal = BPY_angelo_guard_output_path_refusal(ptr, prop, param)) {
              BPY_angelo_guard_raise(refusal, param);
#ifdef USE_STRING_COERCE
              Py_XDECREF(value_coerce);
#endif
              return -1;
            }
          }
          if (ELEM(RNA_property_subtype(prop), PROP_FILEPATH, PROP_DIRPATH)) {
            BPY_angelo_guard_forget_typed(ptr->owner_id, ptr->data, RNA_property_identifier(prop));
          }
          if (angelo_value_refused(ptr, prop, param, 0, false)) {
#ifdef USE_STRING_COERCE
            Py_XDECREF(value_coerce);
#endif
            return -1;
          }

          /* Same as bytes (except for UTF8 string copy). */
          /* NOTE: a function parameter without #PROP_THICK_WRAP only stores a pointer to
           * `param`, which must then outlive the call, see #pyrna_func_vectorcall. */
          bool param_is_ref = false;
          if (data) {
            if (flag & PROP_THICK_WRAP) {
              BLI_strncpy_utf8(
                  static_cast<char *>(data), param, RNA_property_string_maxlength(prop));
            }
            else {
              *(static_cast<char **>(data)) = const_cast<char *>(param);
              param_is_ref = true;
            }
          }
          else {
            RNA_property_string_set(ptr, prop, param);
          }

#ifdef USE_STRING_COERCE
          if (value_coerce) [[unlikely]] {
            if (param_is_ref && r_value_coerce) [[unlikely]] {
              /* `value` doesn't own `param`, hand the only reference to the caller. */
              *r_value_coerce = value_coerce;
            }
            else {
              /* A reference without `r_value_coerce` is only reachable for string return
               * values, which must be thick wrapped. */
              BLI_assert(!param_is_ref);
              Py_DECREF(value_coerce);
            }
          }
#else  /* USE_STRING_COERCE */
          UNUSED_VARS(param_is_ref);
#endif /* USE_STRING_COERCE */
        }
        break;
      }
      case PROP_ENUM: {
        /* Resolving an identifier for assignment may call the registered items function.
         * Leave the guard in force when an enum is read by the staged kernel. */
        const ScopedAngeloProgramReadPause program_reads;
        int val = 0;

        /* Type checking is done by each function. */
        if (RNA_property_flag(prop) & PROP_ENUM_FLAG) {
          /* Set of enum items, concatenate all values with OR. */
          if (pyrna_prop_to_enum_bitfield(ptr, prop, value, &val, error_prefix) == -1) {
            return -1;
          }
        }
        else {
          /* Simple enum string. */
          if (pyrna_string_to_enum(value, ptr, prop, &val, error_prefix) == -1) {
            return -1;
          }
        }

        if (!guard.check()) {
          return -1;
        }
        if (angelo_value_refused(ptr, prop, nullptr, val, false)) {
          return -1;
        }
        if (data) {
          *(static_cast<int *>(data)) = val;
        }
        else {
          RNA_property_enum_set(ptr, prop, val);
        }

        break;
      }
      case PROP_POINTER: {
        PyObject *value_new = nullptr;

        if (angelo_value_refused(ptr, prop, nullptr, 0, value != Py_None)) {
          return -1;
        }

        StructRNA *ptr_type = RNA_property_pointer_type(ptr, prop);
        const int flag = RNA_property_flag(prop);
        const int flag_parameter = RNA_parameter_flag(prop);

        /* This is really nasty! Done so we can fake the operator having direct properties, eg:
         * layout.prop(self, "filepath")
         * ... which in fact should be:
         * layout.prop(self.properties, "filepath")
         *
         * we need to do this trick.
         * if the prop is not an operator type and the PyObject is an operator,
         * use its properties in place of itself.
         *
         * This is so bad that it is almost a good reason to do away with fake
         * 'self.properties -> self'
         * class mixing. If this causes problems in the future it should be removed.
         */
        if ((ptr_type == RNA_AnyType) && BPy_StructRNA_Check(value)) {
          const StructRNA *base_type = RNA_struct_base_child_of(
              (reinterpret_cast<const BPy_StructRNA *>(value))->ptr->type, nullptr);
          if (ELEM(base_type, RNA_Operator, RNA_Gizmo)) {
            value = PyObject_GetAttr(value, bpy_intern_str_properties);
            value_new = value;
            if (!guard.check() || !value) {
              Py_XDECREF(value_new);
              return -1;
            }
          }
        }

        /* if property is an OperatorProperties/GizmoProperties/PropertyGroup pointer and value
         * is a map, forward back to pyrna_pydict_to_props */
        if (PyDict_Check(value)) {
          const StructRNA *base_type = RNA_struct_base_child_of(ptr_type, nullptr);
          if (ELEM(base_type, RNA_OperatorProperties, RNA_GizmoProperties, RNA_PropertyGroup)) {
            PointerRNA opptr = RNA_property_pointer_get(ptr, prop);
            if (opptr.has_type()) {
              return pyrna_pydict_to_props(&opptr, value, false, error_prefix);
            }
            /* Converting a dictionary to properties is not supported
             * for function arguments, this would be nice to support but is complicated
             * because the operator type needs to be read from another function argument
             * and allocated data needs to be freed. See #135245. */

            /* This is only expected to happen for RNA functions. */
            BLI_assert(ptr->type == RNA_Function);
            if (ptr->type != RNA_Function) {
              PyErr_Format(PyExc_TypeError,
                           "%.200s %.200s.%.200s internal error coercing a dict for %.200s type",
                           error_prefix,
                           RNA_struct_identifier(ptr->type),
                           RNA_property_identifier(prop),
                           RNA_struct_identifier(ptr_type));
              return -1;
            }
          }
        }

        /* Another exception, allow passing a collection as an RNA property. */
        if (Py_TYPE(value) == &pyrna_prop_collection_Type) { /* Ok to ignore idprop collections. */
          BPy_PropertyRNA *value_prop = reinterpret_cast<BPy_PropertyRNA *>(value);
          if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(
                  &value_prop->ptr.value(), value_prop->prop))
          {
            value = pyrna_struct_CreatePyObject(&c_ptr.value());
            value_new = value;
          }
          else {
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s collection has no type, "
                         "cannot be used as a %.200s type",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         RNA_struct_identifier(ptr_type));
            return -1;
          }
        }

        BPy_StructRNA *param;
        if (value == Py_None) {
          if (flag & PROP_NEVER_NULL) {
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s does not support a 'None' assignment %.200s type",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         RNA_struct_identifier(ptr_type));
            Py_XDECREF(value_new);
            return -1;
          }
          param = nullptr;
        }
        else {
          if (!BPy_StructRNA_Check(value)) {
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s expected a %.200s type, not %.200s",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         RNA_struct_identifier(ptr_type),
                         Py_TYPE(value)->tp_name);
            Py_XDECREF(value_new);
            return -1;
          }
          param = reinterpret_cast<BPy_StructRNA *>(value);
          if (pyrna_struct_validity_check(param) == -1) {
            Py_XDECREF(value_new);
            return -1;
          }

          const ID *value_owner_id = (reinterpret_cast<BPy_StructRNA *>(value))->ptr->owner_id;
          if (value_owner_id != nullptr) {
            if ((flag & PROP_ID_SELF_CHECK) && (ptr->owner_id == value_owner_id)) {
              PyErr_Format(PyExc_TypeError,
                           "%.200s %.200s.%.200s ID type does not support assignment to itself",
                           error_prefix,
                           RNA_struct_identifier(ptr->type),
                           RNA_property_identifier(prop));
              Py_XDECREF(value_new);
              return -1;
            }

            if (value_owner_id->tag & ID_TAG_TEMP_MAIN) {
              /* Allow passing temporary ID's to functions, but not attribute assignment. */
              if (ptr->type != RNA_Function) {
                PyErr_Format(PyExc_TypeError,
                             "%.200s %.200s.%.200s ID type assignment is temporary, cannot assign",
                             error_prefix,
                             RNA_struct_identifier(ptr->type),
                             RNA_property_identifier(prop));
                Py_XDECREF(value_new);
                return -1;
              }
            }
          }
        }

        bool raise_error = false;
        if (data) {

          if (flag_parameter & PARM_RNAPTR) {
            if (flag & PROP_THICK_WRAP) {
              if (param == nullptr) {
                *reinterpret_cast<PointerRNA *>(data) = {};
              }
              else if (RNA_struct_is_a(param->ptr->type, ptr_type)) {
                *reinterpret_cast<PointerRNA *>(data) = *param->ptr;
              }
              else {
                raise_error = true;
              }
            }
            else {
              /* For function calls, we sometimes want to pass the 'ptr' directly,
               * but watch out that it remains valid!
               * We could possibly support this later if needed. */
              BLI_assert(value_new == nullptr);
              if (param == nullptr) {
                *(static_cast<void **>(data)) = nullptr;
              }
              else if (RNA_struct_is_a(param->ptr->type, ptr_type)) {
                *(static_cast<PointerRNA **>(data)) = &param->ptr.value();
              }
              else {
                raise_error = true;
              }
            }
          }
          else if (param == nullptr) {
            *(static_cast<void **>(data)) = nullptr;
          }
          else if (RNA_struct_is_a(param->ptr->type, ptr_type)) {
            *(static_cast<void **>(data)) = param->ptr->data;
          }
          else {
            raise_error = true;
          }
        }
        else {
          /* Data == nullptr, assign to RNA. */
          if ((param == nullptr) || RNA_struct_is_a(param->ptr->type, ptr_type)) {
            ReportList reports;
            BKE_reports_init(&reports, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);
            RNA_property_pointer_set(
                ptr, prop, (param == nullptr) ? PointerRNA() : *param->ptr, &reports);
            const int err = BPy_reports_to_error(&reports, PyExc_RuntimeError, true);
            if (err == -1) {
              Py_XDECREF(value_new);
              return -1;
            }
          }
          else {
            raise_error = true;
          }
        }

        if (raise_error) {
          if (pyrna_struct_validity_check(param) == -1) {
            /* Error set. */
          }
          else {
            PointerRNA tmp = RNA_pointer_create_discrete(nullptr, ptr_type, nullptr);
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s expected a %.200s type, not %.200s",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         RNA_struct_identifier(tmp.type),
                         RNA_struct_identifier(param->ptr->type));
          }
          Py_XDECREF(value_new);
          return -1;
        }

        Py_XDECREF(value_new);

        break;
      }
      case PROP_COLLECTION: {
        Py_ssize_t seq_len, i;
        PyObject *item;
        PointerRNA itemptr;
        CollectionVector *lb;

        lb = (data) ? static_cast<CollectionVector *>(data) : nullptr;

        /* Convert a sequence of dict's into a collection. */
        if (!PySequence_Check(value)) {
          PyErr_Format(
              PyExc_TypeError,
              "%.200s %.200s.%.200s expected a sequence for an RNA collection, not %.200s",
              error_prefix,
              RNA_struct_identifier(ptr->type),
              RNA_property_identifier(prop),
              Py_TYPE(value)->tp_name);
          return -1;
        }

        seq_len = PySequence_Size(value);
        if (!guard.check() || seq_len < 0) {
          return -1;
        }
        for (i = 0; i < seq_len; i++) {
          item = PySequence_GetItem(value, i);
          if (!guard.check()) {
            Py_XDECREF(item);
            return -1;
          }

          if (item == nullptr) {
            PyErr_Format(
                PyExc_TypeError,
                "%.200s %.200s.%.200s failed to get sequence index '%d' for an RNA collection",
                error_prefix,
                RNA_struct_identifier(ptr->type),
                RNA_property_identifier(prop),
                i);
            Py_XDECREF(item);
            return -1;
          }

          if (PyDict_Check(item) == 0) {
            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s expected a each sequence "
                         "member to be a dict for an RNA collection, not %.200s",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         Py_TYPE(item)->tp_name);
            Py_XDECREF(item);
            return -1;
          }

          if (lb) {
            lb->items.append(itemptr);
          }
          else {
            RNA_property_collection_add(ptr, prop, &itemptr);
          }

          if (pyrna_pydict_to_props(
                  &itemptr, item, true, "Converting a Python list to an RNA collection") == -1)
          {
            if (!guard.check()) {
              Py_DECREF(item);
              return -1;
            }
            PyObject *msg = PyC_ExceptionBuffer();
            const char *msg_char = PyUnicode_AsUTF8(msg);
            PyErr_Clear();

            PyErr_Format(PyExc_TypeError,
                         "%.200s %.200s.%.200s error converting a member of a collection "
                         "from a dicts into an RNA collection, failed with: %s",
                         error_prefix,
                         RNA_struct_identifier(ptr->type),
                         RNA_property_identifier(prop),
                         msg_char);

            Py_DECREF(item);
            Py_DECREF(msg);
            return -1;
          }
          Py_DECREF(item);
          if (!guard.check()) {
            return -1;
          }
        }

        break;
      }
      default:
        PyErr_Format(PyExc_AttributeError,
                     "%.200s %.200s.%.200s unknown property type (pyrna_py_to_prop)",
                     error_prefix,
                     RNA_struct_identifier(ptr->type),
                     RNA_property_identifier(prop));
        return -1;
    }
  }

  /* Run RNA property functions. */
  if (!guard.check()) {
    return -1;
  }
  if (RNA_property_update_check(prop)) {
    RNA_property_update(BPY_context_get(), ptr, prop);
  }

  return 0;
}

static PyObject *pyrna_prop_array_to_py_index(BPy_PropertyArrayRNA *self, int index)
{
  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);
  return pyrna_py_from_array_index(self, &self->ptr.value(), self->prop, index);
}

static int pyrna_py_to_prop_array_index(BPy_PropertyArrayRNA *self, int index, PyObject *value)
{
  int ret = 0;
  PointerRNA *ptr = &self->ptr.value();
  PropertyRNA *prop = self->prop;

  if (angelo_write_refused(ptr, RNA_property_identifier(prop))) {
    return -1;
  }

  const int totdim = RNA_property_array_dimension(ptr, prop, nullptr);
  if (BLI_fileops_confine_possible() &&
      BPY_angelo_guard_rna_write_target_refused(ptr, prop, (totdim > 1) ? -1 : index))
  {
    return -1;
  }

  if (totdim > 1) {
    // char error_str[512];
    if (pyrna_py_to_array_index(
            &self->ptr.value(), self->prop, self->arraydim, self->arrayoffset, index, value, "") ==
        -1)
    {
      /* Error is set. */
      ret = -1;
    }
  }
  else {
    /* See if we can coerce into a Python type - 'PropertyType'. */
    switch (RNA_property_type(prop)) {
      case PROP_BOOLEAN: {
        const int param = PyC_Long_AsBool(value);
        PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));

        if (param == -1) {
          /* Error is set. */
          ret = -1;
        }
        else {
          RNA_property_boolean_set_index(ptr, prop, index, param);
        }
        break;
      }
      case PROP_INT: {
        int param = PyC_Long_AsI32(value);
        PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
        if (param == -1 && PyErr_Occurred()) {
          PyErr_SetString(PyExc_TypeError, "expected an int type");
          ret = -1;
        }
        else if (BLI_fileops_confine_possible() &&
                 BPY_angelo_guard_rna_int_refused(ptr, prop, param, true))
        {
          ret = -1;
        }
        else {
          RNA_property_int_clamp(ptr, prop, &param);
          RNA_property_int_set_index(ptr, prop, index, param);
        }
        break;
      }
      case PROP_FLOAT: {
        const double param_d = PyFloat_AsDouble(value);
        PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
        if (PyErr_Occurred()) {
          PyErr_SetString(PyExc_TypeError, "expected a float type");
          ret = -1;
        }
        else if (BLI_fileops_confine_possible() &&
                 BPY_angelo_guard_rna_float_refused(ptr, prop, param_d, true))
        {
          ret = -1;
        }
        else {
          float param = float(param_d);
          RNA_property_float_clamp(ptr, prop, &param);
          RNA_property_float_set_index(ptr, prop, index, param);
        }
        break;
      }
      default:
        PyErr_SetString(PyExc_AttributeError, "not an array type");
        ret = -1;
        break;
    }
  }

  /* Run RNA property functions. */
  if (ret == -1) {
    return -1;
  }
  PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
  if (RNA_property_update_check(prop)) {
    RNA_property_update(BPY_context_get(), ptr, prop);
  }

  return ret;
}

/* ---------------sequence------------------------------------------- */
static Py_ssize_t pyrna_prop_array_length(BPy_PropertyArrayRNA *self)
{
  PYRNA_PROP_CHECK_INT((BPy_PropertyRNA *)self);

  if (RNA_property_array_dimension(&self->ptr.value(), self->prop, nullptr) > 1) {
    return RNA_property_multi_array_length(&self->ptr.value(), self->prop, self->arraydim);
  }

  return RNA_property_array_length(&self->ptr.value(), self->prop);
}

static Py_ssize_t pyrna_prop_collection_length(BPy_PropertyRNA *self)
{
  PYRNA_PROP_CHECK_INT(self);

  return RNA_property_collection_length(&self->ptr.value(), self->prop);
}

/* bool functions are for speed, so we can avoid getting the length
 * of 1000's of items in a linked list for eg. */
static int pyrna_prop_array_bool(BPy_PropertyRNA *self)
{
  PYRNA_PROP_CHECK_INT(self);

  return RNA_property_array_length(&self->ptr.value(), self->prop) ? 1 : 0;
}

static int pyrna_prop_collection_bool(BPy_PropertyRNA *self)
{
  PYRNA_PROP_CHECK_INT(self);

  return !RNA_property_collection_is_empty(&self->ptr.value(), self->prop);
}

/* notice getting the length of the collection is avoided unless negative
 * index is used or to detect internal error with a valid index.
 * This is done for faster lookups. */
#define PYRNA_PROP_COLLECTION_ABS_INDEX(ret_err) \
  if (keynum < 0) { \
    keynum_abs += RNA_property_collection_length(&self->ptr.value(), self->prop); \
    if (keynum_abs < 0) { \
      PyErr_Format(PyExc_IndexError, "bpy_prop_collection[%d]: out of range.", keynum); \
      return ret_err; \
    } \
  } \
  (void)0

/**
 * \param value: The result of calling a subscription operation on a collection (never nullptr).
 */
static int pyrna_prop_collection_subscript_is_valid_or_error(const PyObject *value)
{
  if (value != Py_None) {
    BLI_assert(BPy_StructRNA_Check(value));
    const BPy_StructRNA *value_pyrna = reinterpret_cast<const BPy_StructRNA *>(value);
    if (!value_pyrna->ptr->has_type()) [[unlikely]] {
      /* It's important to use a `TypeError` as that is what's returned when `__getitem__` is
       * called on an object that doesn't support item access. */
      PyErr_Format(PyExc_TypeError,
                   "'%.200s' object is not subscriptable (only iteration is supported)",
                   Py_TYPE(value)->tp_name);
      return -1;
    }
  }
  return 0;
}

static void pyrna_prop_collection_string_subscript_unsupported_error(BPy_PropertyRNA *self,
                                                                     const char *error_prefix)
{
  PyErr_Format(PyExc_TypeError,
               "%.200s: %.200s.%.200s does not support string lookups",
               error_prefix,
               RNA_struct_identifier(self->ptr->type),
               RNA_property_identifier(self->prop));
}

static int pyrna_prop_collection_string_subscript_supported_or_error(BPy_PropertyRNA *self,
                                                                     const char *error_prefix)
{
  BLI_assert(BPy_PropertyRNA_Check(self));
  if (RNA_property_collection_lookup_string_supported(self->prop)) {
    return 0;
  }
  pyrna_prop_collection_string_subscript_unsupported_error(self, error_prefix);
  return -1;
}

/* Internal use only. */
static PyObject *pyrna_prop_collection_subscript_int(BPy_PropertyRNA *self, Py_ssize_t keynum)
{
  PointerRNA newptr;
  Py_ssize_t keynum_abs = keynum;

  PYRNA_PROP_CHECK_OBJ(self);

  PYRNA_PROP_COLLECTION_ABS_INDEX(nullptr);

  if (RNA_property_collection_lookup_int_has_fn(self->prop)) {
    if (RNA_property_collection_lookup_int(&self->ptr.value(), self->prop, keynum_abs, &newptr)) {
      return pyrna_struct_CreatePyObject(&newptr);
    }
  }
  else {
    /* No callback defined, just iterate and find the nth item. */
    const int key = int(keynum_abs);
    PyObject *result = nullptr;
    bool found = false;
    CollectionPropertyIterator iter;
    RNA_property_collection_begin(&self->ptr.value(), self->prop, &iter);
    for (int i = 0; iter.valid; RNA_property_collection_next(&iter), i++) {
      if (i == key) {
        result = pyrna_struct_CreatePyObject(&iter.ptr);
        found = true;
        break;
      }
    }
    /* It's important to end the iterator after `result` has been created
     * so iterators may optionally invalidate items that were iterated over, see: #100286. */
    RNA_property_collection_end(&iter);
    if (found) {
      if (result && (pyrna_prop_collection_subscript_is_valid_or_error(result) == -1)) {
        Py_DECREF(result);
        result = nullptr; /* The exception has been set. */
      }
      return result;
    }
  }

  const int len = RNA_property_collection_length(&self->ptr.value(), self->prop);
  if (keynum_abs >= len) {
    PyErr_Format(PyExc_IndexError,
                 "bpy_prop_collection[index]: "
                 "index %d out of range, size %d",
                 keynum,
                 len);
  }
  else {
    PyErr_Format(PyExc_RuntimeError,
                 "bpy_prop_collection[index]: internal error, "
                 "valid index %d given in %d sized collection, but value not found",
                 keynum_abs,
                 len);
  }

  return nullptr;
}

/* Values type must have been already checked. */
static int pyrna_prop_collection_ass_subscript_int(BPy_PropertyRNA *self,
                                                   Py_ssize_t keynum,
                                                   PyObject *value)
{
  Py_ssize_t keynum_abs = keynum;
  static const PointerRNA null_ptr;
  const PointerRNA *ptr = (value == Py_None) ?
                              &null_ptr :
                              &(reinterpret_cast<BPy_StructRNA *>(value))->ptr.value();

  PYRNA_PROP_CHECK_INT(self);

  PYRNA_PROP_COLLECTION_ABS_INDEX(-1);

  if (!RNA_property_collection_assign_int(&self->ptr.value(), self->prop, keynum_abs, ptr)) {
    const int len = RNA_property_collection_length(&self->ptr.value(), self->prop);
    if (keynum_abs >= len) {
      PyErr_Format(PyExc_IndexError,
                   "bpy_prop_collection[index] = value: "
                   "index %d out of range, size %d",
                   keynum,
                   len);
    }
    else {
      PyErr_Format(PyExc_IndexError,
                   "bpy_prop_collection[index] = value: "
                   "index %d failed assignment (unknown reason)",
                   keynum);
    }
    return -1;
  }

  return 0;
}

static PyObject *pyrna_prop_array_subscript_int(BPy_PropertyArrayRNA *self, Py_ssize_t keynum)
{
  int len;

  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);

  len = pyrna_prop_array_length(self);

  if (keynum < 0) {
    keynum += len;
  }

  if (keynum >= 0 && keynum < len) {
    return pyrna_prop_array_to_py_index(self, keynum);
  }

  PyErr_Format(PyExc_IndexError, "bpy_prop_array[index]: index %d out of range", keynum);
  return nullptr;
}

/** Find a member by its RNA name. When requested, construct the wrapper before ending the iterator. */
static int pyrna_prop_collection_lookup_name(BPy_PropertyRNA *self,
                                             const char *key,
                                             PyObject **r_object)
{
  const int key_len = strlen(key);
  int found = 0;
  RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
    if (!itemptr) {
      continue;
    }
    PropertyRNA *nameprop = RNA_struct_name_property(itemptr.type);
    if (!nameprop) {
      continue;
    }
    if (!angelo_exact_property_read_allowed(itemptr.type, nameprop)) {
      found = -1;
      break;
    }
    char name_buf[256];
    int name_len;
    char *name = RNA_property_string_get_alloc(
        &itemptr, nameprop, name_buf, sizeof(name_buf), &name_len);
    const bool matches = key_len == name_len && STREQ(key, name);
    if (name != name_buf) {
      MEM_delete(name);
    }
    if (matches) {
      if (r_object) {
        *r_object = pyrna_struct_CreatePyObject(&itemptr);
      }
      found = 1;
      break;
    }
  }
  RNA_PROP_END;

  /* Ending an iterator can invalidate an item that was iterated over, see #100286. */
  if (found == 1 && r_object &&
      (!*r_object || pyrna_prop_collection_subscript_is_valid_or_error(*r_object) == -1))
  {
    Py_CLEAR(*r_object);
    return -1;
  }
  return found;
}

static PyObject *pyrna_prop_collection_subscript_str(BPy_PropertyRNA *self, const char *keyname)
{
  PointerRNA newptr;

  PYRNA_PROP_CHECK_OBJ(self);

  if (RNA_property_collection_lookup_string_has_fn(self->prop)) {
    if (RNA_property_collection_lookup_string(&self->ptr.value(), self->prop, keyname, &newptr)) {
      return pyrna_struct_CreatePyObject(&newptr);
    }
  }
  else if (RNA_property_collection_lookup_string_has_nameprop(self->prop)) {
    PyObject *result = nullptr;
    if (pyrna_prop_collection_lookup_name(self, keyname, &result) != 0) {
      return result;
    }
  }
  else {
    pyrna_prop_collection_string_subscript_unsupported_error(self, "bpy_prop_collection[key]");
    return nullptr;
  }

  /* Angelo: a key Blender renamed also names its replacement. */
  const char *renamed = BPY_angelo_renamed_api_hint(
      BPyRenamedUse::CollectionKey, self->ptr->type, RNA_property_identifier(self->prop), keyname);
  PyErr_Format(PyExc_KeyError,
               "bpy_prop_collection[key]: key \"%.200s\" not found%s%s",
               keyname,
               renamed ? ". " : "",
               renamed ? renamed : "");
  return nullptr;
}
// static PyObject *pyrna_prop_array_subscript_str(BPy_PropertyRNA *self, char *keyname)

/**
 * Special case: `bpy.data.objects["some_id_name", "//some_lib_name.blend"]`
 * also for:     `bpy.data.objects.get(("some_id_name", "//some_lib_name.blend"), fallback)`
 *
 * \note
 * error codes since this is not to be called directly from Python,
 * this matches Python's `__contains__` values C-API.
 * - -1: exception set
 * -  0: not found
 * -  1: found
 */
static int pyrna_prop_collection_subscript_str_lib_pair_ptr(BPy_PropertyRNA *self,
                                                            PyObject *key,
                                                            const char *err_prefix,
                                                            const short err_not_found,
                                                            PointerRNA *r_ptr)
{
  const char *keyname;

  /* First validate the args, all we know is that they are a tuple. */
  if (PyTuple_GET_SIZE(key) != 2) {
    PyErr_Format(PyExc_KeyError,
                 "%s: tuple key must be a pair, not size %d",
                 err_prefix,
                 PyTuple_GET_SIZE(key));
    return -1;
  }
  if (self->ptr->type != RNA_BlendData) {
    PyErr_Format(PyExc_KeyError,
                 "%s: is only valid for bpy.data collections, not %.200s",
                 err_prefix,
                 RNA_struct_identifier(self->ptr->type));
    return -1;
  }
  if ((keyname = PyUnicode_AsUTF8(PyTuple_GET_ITEM(key, 0))) == nullptr) {
    PyErr_Format(PyExc_KeyError,
                 "%s: id must be a string, not %.200s",
                 err_prefix,
                 Py_TYPE(PyTuple_GET_ITEM(key, 0))->tp_name);
    return -1;
  }

  PyObject *keylib = PyTuple_GET_ITEM(key, 1);
  Library *lib;
  bool found = false;

  if (keylib == Py_None) {
    lib = nullptr;
  }
  else if (PyUnicode_Check(keylib)) {
    Main *bmain = static_cast<Main *>(self->ptr->data);
    const char *keylib_str = PyUnicode_AsUTF8(keylib);
    lib = static_cast<Library *>(
        BLI_findstring(&bmain->libraries, keylib_str, offsetof(Library, filepath)));
    if (lib == nullptr) {
      if (err_not_found) {
        PyErr_Format(PyExc_KeyError,
                     "%s: lib filepath '%.1024s' "
                     "does not reference a valid library",
                     err_prefix,
                     keylib_str);
        return -1;
      }

      return 0;
    }
  }
  else {
    PyErr_Format(PyExc_KeyError,
                 "%s: lib must be a string or None, not %.200s",
                 err_prefix,
                 Py_TYPE(keylib)->tp_name);
    return -1;
  }

  /* lib is either a valid pointer or nullptr,
   * either way can do direct comparison with id.lib */
  Main *bmain = static_cast<Main *>(self->ptr->data);
  StructRNA *item_type = RNA_property_pointer_type(&self->ptr.value(), self->prop);
  const short id_code = item_type ? RNA_type_to_ID_code(item_type) : 0;
  if (id_code != 0) {
    if (ID *id = BKE_libblock_find_name(bmain, id_code, keyname, lib)) {
      found = true;
      if (r_ptr) {
        *r_ptr = RNA_id_pointer_create(id);
      }
    }
  }
  else {
    RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
      ID *id = static_cast<ID *>(itemptr.data); /* Always an ID. */
      if (id->lib == lib && STREQLEN(keyname, id->name + 2, sizeof(id->name) - 2)) {
        found = true;
        if (r_ptr) {
          *r_ptr = itemptr;
        }
        break;
      }
    }
    RNA_PROP_END;
  }

  /* We may want to fail silently as with collection.get(). */
  if ((found == false) && err_not_found) {
    /* Only runs for getitem access so use fixed string. */
    PyErr_SetString(PyExc_KeyError, "bpy_prop_collection[key, lib]: not found");
    return -1;
  }

  return found; /* 1 / 0, no exception. */
}

static PyObject *pyrna_prop_collection_subscript_str_lib_pair(BPy_PropertyRNA *self,
                                                              PyObject *key,
                                                              const char *err_prefix,
                                                              const bool err_not_found)
{
  PointerRNA ptr;
  const int contains = pyrna_prop_collection_subscript_str_lib_pair_ptr(
      self, key, err_prefix, err_not_found, &ptr);

  if (contains == 1) {
    return pyrna_struct_CreatePyObject(&ptr);
  }

  return nullptr;
}

static PyObject *pyrna_prop_collection_subscript_slice(BPy_PropertyRNA *self,
                                                       Py_ssize_t start,
                                                       Py_ssize_t stop)
{
  CollectionPropertyIterator rna_macro_iter;
  int count;

  PyObject *list;
  PyObject *item;

  PYRNA_PROP_CHECK_OBJ(self);

  list = PyList_New(0);

  /* Skip to start. */
  RNA_property_collection_begin(&self->ptr.value(), self->prop, &rna_macro_iter);
  RNA_property_collection_skip(&rna_macro_iter, start);

  /* Add items until stop. */
  for (count = start; rna_macro_iter.valid; RNA_property_collection_next(&rna_macro_iter)) {
    item = pyrna_struct_CreatePyObject(&rna_macro_iter.ptr);
    PyList_APPEND(list, item);

    count++;
    if (count == stop) {
      break;
    }
  }

  RNA_property_collection_end(&rna_macro_iter);

  return list;
}

/**
 * TODO: dimensions
 * \note Could also use pyrna_prop_array_to_py_index(self, count) in a loop, but it's much slower
 * since at the moment it reads (and even allocates) the entire array for each index.
 */
static PyObject *pyrna_prop_array_subscript_slice(BPy_PropertyArrayRNA *self,
                                                  PointerRNA *ptr,
                                                  PropertyRNA *prop,
                                                  Py_ssize_t start,
                                                  Py_ssize_t step,
                                                  Py_ssize_t slice_length,
                                                  Py_ssize_t array_length)
{
  Py_ssize_t count, index;
  int totdim;
  PyObject *tuple;

  /* Isn't needed, internal use only. */
  // PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);

  tuple = PyTuple_New(slice_length);

  totdim = RNA_property_array_dimension(ptr, prop, nullptr);

  if (totdim > 1) {
    for (count = 0, index = start; count < slice_length; count++, index += step) {
      PyTuple_SET_ITEM(tuple, count, pyrna_prop_array_to_py_index(self, int(index)));
    }
  }
  else {
    switch (RNA_property_type(prop)) {
      case PROP_FLOAT: {
        float values_stack[PYRNA_STACK_ARRAY];
        float *values;
        if (array_length > PYRNA_STACK_ARRAY) {
          values = static_cast<float *>(PyMem_MALLOC(sizeof(float) * array_length));
        }
        else {
          values = values_stack;
        }
        RNA_property_float_get_array(ptr, prop, values);

        for (count = 0, index = start; count < slice_length; count++, index += step) {
          PyTuple_SET_ITEM(tuple, count, PyFloat_FromDouble(values[index]));
        }

        if (values != values_stack) {
          PyMem_FREE(values);
        }
        break;
      }
      case PROP_BOOLEAN: {
        bool values_stack[PYRNA_STACK_ARRAY];
        bool *values;
        if (array_length > PYRNA_STACK_ARRAY) {
          values = static_cast<bool *>(PyMem_MALLOC(sizeof(bool) * array_length));
        }
        else {
          values = values_stack;
        }

        RNA_property_boolean_get_array(ptr, prop, values);
        for (count = 0, index = start; count < slice_length; count++, index += step) {
          PyTuple_SET_ITEM(tuple, count, PyBool_FromLong(values[index]));
        }

        if (values != values_stack) {
          PyMem_FREE(values);
        }
        break;
      }
      case PROP_INT: {
        int values_stack[PYRNA_STACK_ARRAY];
        int *values;
        if (array_length > PYRNA_STACK_ARRAY) {
          values = static_cast<int *>(PyMem_MALLOC(sizeof(int) * array_length));
        }
        else {
          values = values_stack;
        }

        RNA_property_int_get_array(ptr, prop, values);
        for (count = 0, index = start; count < slice_length; count++, index += step) {
          PyTuple_SET_ITEM(tuple, count, PyLong_FromLong(values[index]));
        }

        if (values != values_stack) {
          PyMem_FREE(values);
        }
        break;
      }
      default:
        BLI_assert_msg(0, "Invalid array type");

        PyErr_SetString(PyExc_TypeError, "not an array type");
        Py_DECREF(tuple);
        tuple = nullptr;
        break;
    }
  }
  return tuple;
}

static PyObject *pyrna_prop_collection_subscript(BPy_PropertyRNA *self, PyObject *key)
{
  PYRNA_PROP_CHECK_OBJ(self);

  if (PyUnicode_Check(key)) {
    return pyrna_prop_collection_subscript_str(self, PyUnicode_AsUTF8(key));
  }
  if (PyIndex_Check(key)) {
    const Py_ssize_t i = PyNumber_AsSsize_t(key, PyExc_IndexError);
    if (i == -1 && PyErr_Occurred()) {
      return nullptr;
    }

    return pyrna_prop_collection_subscript_int(self, i);
  }
  if (PySlice_Check(key)) {
    PySliceObject *key_slice = reinterpret_cast<PySliceObject *>(key);
    Py_ssize_t step = 1;

    if (key_slice->step != Py_None && !_PyEval_SliceIndex(key_slice->step, &step)) {
      return nullptr;
    }
    if (step != 1) {
      PyErr_SetString(PyExc_TypeError, "bpy_prop_collection[slice]: slice steps not supported");
      return nullptr;
    }
    if (key_slice->start == Py_None && key_slice->stop == Py_None) {
      return pyrna_prop_collection_subscript_slice(self, 0, PY_SSIZE_T_MAX);
    }

    Py_ssize_t start = 0, stop = PY_SSIZE_T_MAX;

    /* Avoid PySlice_GetIndicesEx because it needs to know the length ahead of time. */
    if (key_slice->start != Py_None && !_PyEval_SliceIndex(key_slice->start, &start)) {
      return nullptr;
    }
    if (key_slice->stop != Py_None && !_PyEval_SliceIndex(key_slice->stop, &stop)) {
      return nullptr;
    }

    if (start < 0 || stop < 0) {
      /* Only get the length for negative values. */
      const Py_ssize_t len = Py_ssize_t(
          RNA_property_collection_length(&self->ptr.value(), self->prop));
      if (start < 0) {
        start += len;
        CLAMP_MIN(start, 0);
      }
      if (stop < 0) {
        stop += len;
        CLAMP_MIN(stop, 0);
      }
    }

    if (stop - start <= 0) {
      return PyList_New(0);
    }

    return pyrna_prop_collection_subscript_slice(self, start, stop);
  }
  if (PyTuple_Check(key)) {
    /* Special case, for ID data-blocks. */
    return pyrna_prop_collection_subscript_str_lib_pair(
        self, key, "bpy_prop_collection[id, lib]", true);
  }

  PyErr_Format(PyExc_TypeError,
               "bpy_prop_collection[key]: invalid key, "
               "must be a string or an int, not %.200s",
               Py_TYPE(key)->tp_name);
  return nullptr;
}

/* generic check to see if a PyObject is compatible with a collection
 * -1 on failure, 0 on success, sets the error */
static int pyrna_prop_collection_type_check(BPy_PropertyRNA *self, PyObject *value)
{
  StructRNA *prop_srna;

  if (value == Py_None) {
    if (RNA_property_flag(self->prop) & PROP_NEVER_NULL) {
      PyErr_SetString(PyExc_TypeError,
                      "bpy_prop_collection[key] = value: invalid, "
                      "this collection doesn't support None assignment");
      return -1;
    }

    return 0; /* None is OK. */
  }
  if (BPy_StructRNA_Check(value) == 0) {
    PyErr_Format(PyExc_TypeError,
                 "bpy_prop_collection[key] = value: invalid, "
                 "expected a StructRNA type or None, not a %.200s",
                 Py_TYPE(value)->tp_name);
    return -1;
  }
  if ((prop_srna = RNA_property_pointer_type(&self->ptr.value(), self->prop))) {
    StructRNA *value_srna = (reinterpret_cast<BPy_StructRNA *>(value))->ptr->type;
    if (RNA_struct_is_a(value_srna, prop_srna) == 0) {
      PyErr_Format(PyExc_TypeError,
                   "bpy_prop_collection[key] = value: invalid, "
                   "expected a '%.200s' type or None, not a '%.200s'",
                   RNA_struct_identifier(prop_srna),
                   RNA_struct_identifier(value_srna));
      return -1;
    }

    return 0; /* OK, this is the correct type! */
  }

  PyErr_SetString(PyExc_TypeError,
                  "bpy_prop_collection[key] = value: internal error, "
                  "failed to get the collection type");
  return -1;
}

/* NOTE: currently this is a copy of 'pyrna_prop_collection_subscript' with
 * large blocks commented, we may support slice/key indices later */
static int pyrna_prop_collection_ass_subscript(BPy_PropertyRNA *self,
                                               PyObject *key,
                                               PyObject *value)
{
  PYRNA_PROP_CHECK_INT(self);

  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return -1;
  }

  /* Validate the assigned value. */
  if (value == nullptr) {
    PyErr_SetString(PyExc_TypeError, "del bpy_prop_collection[key]: not supported");
    return -1;
  }
  if (pyrna_prop_collection_type_check(self, value) == -1) {
    return -1; /* Exception is set. */
  }

#if 0
  if (PyUnicode_Check(key)) {
    return pyrna_prop_collection_subscript_str(self, PyUnicode_AsUTF8(key));
  }
  else
#endif
  if (PyIndex_Check(key)) {
    const Py_ssize_t i = PyNumber_AsSsize_t(key, PyExc_IndexError);
    if (i == -1 && PyErr_Occurred()) {
      return -1;
    }

    return pyrna_prop_collection_ass_subscript_int(self, i, value);
  }
#if 0 /* TODO: fake slice assignment. */
  else if (PySlice_Check(key)) {
    PySliceObject *key_slice = (PySliceObject *)key;
    Py_ssize_t step = 1;

    if (key_slice->step != Py_None && !_PyEval_SliceIndex(key_slice->step, &step)) {
      return nullptr;
    }
    else if (step != 1) {
      PyErr_SetString(PyExc_TypeError, "bpy_prop_collection[slice]: slice steps not supported");
      return nullptr;
    }
    else if (key_slice->start == Py_None && key_slice->stop == Py_None) {
      return pyrna_prop_collection_subscript_slice(self, 0, PY_SSIZE_T_MAX);
    }
    else {
      Py_ssize_t start = 0, stop = PY_SSIZE_T_MAX;

      /* Avoid PySlice_GetIndicesEx because it needs to know the length ahead of time. */
      if (key_slice->start != Py_None && !_PyEval_SliceIndex(key_slice->start, &start)) {
        return nullptr;
      }
      if (key_slice->stop != Py_None && !_PyEval_SliceIndex(key_slice->stop, &stop)) {
        return nullptr;
      }

      if (start < 0 || stop < 0) {
        /* Only get the length for negative values. */
        Py_ssize_t len = (Py_ssize_t)RNA_property_collection_length(&self->ptr.value(), self->prop);
        if (start < 0) {
          start += len;
          CLAMP_MIN(start, 0);
        }
        if (stop < 0) {
          stop += len;
          CLAMP_MIN(stop, 0);
        }
      }

      if (stop - start <= 0) {
        return PyList_New(0);
      }
      else {
        return pyrna_prop_collection_subscript_slice(self, start, stop);
      }
    }
  }
#endif

  PyErr_Format(PyExc_TypeError,
               "bpy_prop_collection[key]: invalid key, "
               "must be an int, not %.200s",
               Py_TYPE(key)->tp_name);
  return -1;
}

static PyObject *pyrna_prop_array_subscript(BPy_PropertyArrayRNA *self, PyObject *key)
{
  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);

#if 0
  if (PyUnicode_Check(key)) {
    return pyrna_prop_array_subscript_str(self, PyUnicode_AsUTF8(key));
  }
  else
#endif
  if (PyIndex_Check(key)) {
    const Py_ssize_t i = PyNumber_AsSsize_t(key, PyExc_IndexError);
    if (i == -1 && PyErr_Occurred()) {
      return nullptr;
    }
    return pyrna_prop_array_subscript_int(self, i);
  }
  if (PySlice_Check(key)) {
    const Py_ssize_t len = pyrna_prop_array_length(self);
    Py_ssize_t start, stop, step, slice_length;

    if (PySlice_GetIndicesEx(key, len, &start, &stop, &step, &slice_length) < 0) {
      return nullptr;
    }

    if (slice_length <= 0) {
      return PyTuple_New(0);
    }

    return pyrna_prop_array_subscript_slice(
        self, &self->ptr.value(), self->prop, start, step, slice_length, len);
  }

  PyErr_SetString(PyExc_AttributeError, "bpy_prop_array[key]: invalid key, key must be an int");
  return nullptr;
}

/**
 * Helpers for #prop_subscript_ass_array_slice
 */

static PyObject *prop_subscript_ass_array_slice__as_seq_fast(PyObject *value, int length)
{
  PyObject *value_fast;
  if (!(value_fast = PySequence_Fast(value,
                                     "bpy_prop_array[slice] = value: "
                                     "element in assignment is not a sequence type")))
  {
    return nullptr;
  }
  if (PySequence_Fast_GET_SIZE(value_fast) != length) {
    Py_DECREF(value_fast);
    PyErr_SetString(PyExc_ValueError,
                    "bpy_prop_array[slice] = value: "
                    "re-sizing bpy_struct element in arrays isn't supported");
    return nullptr;
  }

  return value_fast;
}

static int prop_subscript_ass_array_slice__float_recursive(
    PyObject **value_items, float *value, int totdim, const int dimsize[], const float range[2])
{
  const int length = dimsize[0];
  if (totdim > 1) {
    int index = 0;
    int i;
    for (i = 0; i != length; i++) {
      PyObject *subvalue = prop_subscript_ass_array_slice__as_seq_fast(value_items[i], dimsize[1]);
      if (subvalue == nullptr) [[unlikely]] {
        return 0;
      }

      index += prop_subscript_ass_array_slice__float_recursive(
          PySequence_Fast_ITEMS(subvalue), &value[index], totdim - 1, &dimsize[1], range);

      Py_DECREF(subvalue);
    }
    return index;
  }

  BLI_assert(totdim == 1);
  const float min = range[0], max = range[1];
  int i;
  for (i = 0; i != length; i++) {
    float v = PyFloat_AsDouble(value_items[i]);
    CLAMP(v, min, max);
    value[i] = v;
  }
  return i;
}

static int prop_subscript_ass_array_slice__int_recursive(
    PyObject **value_items, int *value, int totdim, const int dimsize[], const int range[2])
{
  const int length = dimsize[0];
  if (totdim > 1) {
    int index = 0;
    int i;
    for (i = 0; i != length; i++) {
      PyObject *subvalue = prop_subscript_ass_array_slice__as_seq_fast(value_items[i], dimsize[1]);
      if (subvalue == nullptr) [[unlikely]] {
        return 0;
      }

      index += prop_subscript_ass_array_slice__int_recursive(
          PySequence_Fast_ITEMS(subvalue), &value[index], totdim - 1, &dimsize[1], range);

      Py_DECREF(subvalue);
    }
    return index;
  }

  BLI_assert(totdim == 1);
  const int min = range[0], max = range[1];
  int i;
  for (i = 0; i != length; i++) {
    int v = PyLong_AsLong(value_items[i]);
    CLAMP(v, min, max);
    value[i] = v;
  }
  return i;
}

static int prop_subscript_ass_array_slice__bool_recursive(PyObject **value_items,
                                                          bool *value,
                                                          int totdim,
                                                          const int dimsize[])
{
  const int length = dimsize[0];
  if (totdim > 1) {
    int index = 0;
    int i;
    for (i = 0; i != length; i++) {
      PyObject *subvalue = prop_subscript_ass_array_slice__as_seq_fast(value_items[i], dimsize[1]);
      if (subvalue == nullptr) [[unlikely]] {
        return 0;
      }

      index += prop_subscript_ass_array_slice__bool_recursive(
          PySequence_Fast_ITEMS(subvalue), &value[index], totdim - 1, &dimsize[1]);

      Py_DECREF(subvalue);
    }
    return index;
  }

  BLI_assert(totdim == 1);
  int i;
  for (i = 0; i != length; i++) {
    const int v = PyLong_AsLong(value_items[i]);
    value[i] = v;
  }
  return i;
}

/* Could call `pyrna_py_to_prop_array_index(self, i, value)` in a loop, but it is slow. */
static int prop_subscript_ass_array_slice(PointerRNA *ptr,
                                          PropertyRNA *prop,
                                          int arraydim,
                                          int arrayoffset,
                                          int start,
                                          int step,
                                          int slice_length,
                                          int array_length,
                                          PyObject *value_orig)
{
  BPyRNA_ConversionGuard guard(*ptr, prop);
  if (angelo_write_refused(ptr, RNA_property_identifier(prop))) {
    return -1;
  }
  /* For `step == 1` the targeted chunks are contiguous in memory,
   * so a single recursive call with `dimsize[arraydim] = slice_length` writes the whole range
   * in one descent. Otherwise each chunk is written individually with `dimsize[arraydim] = 1`,
   * stepping the destination by `step * span` between calls.
   *
   * The asymmetry vs. the read counterpart `pyrna_prop_array_subscript_slice`
   * is intentional - read has no recursive helper to amortize,
   * so its loop is already minimal. */

  const int length_flat = RNA_property_array_length(ptr, prop);
  int dimsize[3];
  const int totdim = RNA_property_array_dimension(ptr, prop, dimsize);
  PyObject *value;
  void *values_alloc = nullptr;
  int ret = 0;

  if (value_orig == nullptr) {
    PyErr_SetString(
        PyExc_TypeError,
        "bpy_prop_array[slice] = value: deleting with list types is not supported by bpy_struct");
    return -1;
  }

  value = pyrna_array_snapshot(value_orig, totdim - arraydim);
  if (!guard.check() || !value) {
    Py_XDECREF(value);
    return -1;
  }

  if (PySequence_Fast_GET_SIZE(value) != slice_length) {
    Py_DECREF(value);
    PyErr_SetString(PyExc_TypeError,
                    "bpy_prop_array[slice] = value: re-sizing bpy_struct arrays isn't supported");
    return -1;
  }

  if (totdim > 1) {
    BLI_assert(dimsize[arraydim] == array_length);
  }

  int span = 1;
  if (totdim > 1) {
    for (int i = arraydim + 1; i < totdim; i++) {
      span *= dimsize[i];
    }
  }

  /* Assigning a subset of the whole array.
   *
   * RNA can only set a property's full array, so for any partial assignment we must first read the
   * existing array into `values`, mutate the targeted positions, then write the whole array back.
   *
   * The pre-read is only safe to skip when every position in the backing
   * array is overwritten by the loop below, which requires:
   * - `slice_length == length`: the slice covers every index of this dimension
   *   (only possible when step is +1 or -1),
   * - `arraydim == 0` and `arrayoffset == 0`: this is the top of the backing array, not a
   *   sub-array view (in which case the surrounding positions belong to other dimensions).
   */
  const bool is_subset = (slice_length != array_length) || (arrayoffset != 0) || (arraydim != 0);

  PyObject **value_items = PySequence_Fast_ITEMS(value);
  switch (RNA_property_type(prop)) {
    case PROP_FLOAT: {
      float values_stack[PYRNA_STACK_ARRAY];
      float *values = static_cast<float *>(
          (length_flat > PYRNA_STACK_ARRAY) ?
              (values_alloc = PyMem_MALLOC(sizeof(*values) * length_flat)) :
              values_stack);
      if (is_subset) {
        RNA_property_float_get_array(ptr, prop, values);
      }

      float range[2];
      RNA_property_float_range(ptr, prop, &range[0], &range[1]);

      if (step == 1) {
        dimsize[arraydim] = slice_length;
        prop_subscript_ass_array_slice__float_recursive(value_items,
                                                        &values[arrayoffset + (start * span)],
                                                        totdim - arraydim,
                                                        &dimsize[arraydim],
                                                        range);
      }
      else {
        dimsize[arraydim] = 1;
        for (int i = 0; i < slice_length; i++) {
          prop_subscript_ass_array_slice__float_recursive(
              value_items + i,
              &values[arrayoffset + ((start + (i * step)) * span)],
              totdim - arraydim,
              &dimsize[arraydim],
              range);
          if (PyErr_Occurred()) {
            break;
          }
        }
      }

      if (!guard.check() || PyErr_Occurred()) {
        ret = -1;
      }
      else if (BLI_fileops_confine_possible() &&
               (BPY_angelo_guard_rna_write_target_refused(ptr, prop) ||
                BPY_angelo_guard_rna_float_array_refused(ptr, prop, values, length_flat, true)))
      {
        ret = -1;
      }
      else {
        RNA_property_float_set_array(ptr, prop, values);
      }
      break;
    }
    case PROP_INT: {
      int values_stack[PYRNA_STACK_ARRAY];
      int *values = static_cast<int *>(
          (length_flat > PYRNA_STACK_ARRAY) ?
              (values_alloc = PyMem_MALLOC(sizeof(*values) * length_flat)) :
              values_stack);
      if (is_subset) {
        RNA_property_int_get_array(ptr, prop, values);
      }

      int range[2];
      RNA_property_int_range(ptr, prop, &range[0], &range[1]);

      if (step == 1) {
        dimsize[arraydim] = slice_length;
        prop_subscript_ass_array_slice__int_recursive(value_items,
                                                      &values[arrayoffset + (start * span)],
                                                      totdim - arraydim,
                                                      &dimsize[arraydim],
                                                      range);
      }
      else {
        dimsize[arraydim] = 1;
        for (int i = 0; i < slice_length; i++) {
          prop_subscript_ass_array_slice__int_recursive(
              value_items + i,
              &values[arrayoffset + ((start + (i * step)) * span)],
              totdim - arraydim,
              &dimsize[arraydim],
              range);
          if (PyErr_Occurred()) {
            break;
          }
        }
      }

      if (!guard.check() || PyErr_Occurred()) {
        ret = -1;
      }
      else if (BLI_fileops_confine_possible() &&
               (BPY_angelo_guard_rna_write_target_refused(ptr, prop) ||
                BPY_angelo_guard_rna_int_array_refused(ptr, prop, values, length_flat, true)))
      {
        ret = -1;
      }
      else {
        RNA_property_int_set_array(ptr, prop, values);
      }
      break;
    }
    case PROP_BOOLEAN: {
      bool values_stack[PYRNA_STACK_ARRAY];
      bool *values = static_cast<bool *>(
          (length_flat > PYRNA_STACK_ARRAY) ?
              (values_alloc = PyMem_MALLOC(sizeof(bool) * length_flat)) :
              values_stack);

      if (is_subset) {
        RNA_property_boolean_get_array(ptr, prop, values);
      }

      if (step == 1) {
        dimsize[arraydim] = slice_length;
        prop_subscript_ass_array_slice__bool_recursive(value_items,
                                                       &values[arrayoffset + (start * span)],
                                                       totdim - arraydim,
                                                       &dimsize[arraydim]);
      }
      else {
        dimsize[arraydim] = 1;
        for (int i = 0; i < slice_length; i++) {
          prop_subscript_ass_array_slice__bool_recursive(
              value_items + i,
              &values[arrayoffset + ((start + (i * step)) * span)],
              totdim - arraydim,
              &dimsize[arraydim]);
          if (PyErr_Occurred()) {
            break;
          }
        }
      }

      if (!guard.check() || PyErr_Occurred()) {
        ret = -1;
      }
      else {
        RNA_property_boolean_set_array(ptr, prop, values);
      }
      break;
    }
    default:
      PyErr_SetString(PyExc_TypeError, "not an array type");
      ret = -1;
      break;
  }

  Py_DECREF(value);

  if (values_alloc) {
    PyMem_FREE(values_alloc);
  }

  return ret;
}

static int prop_subscript_ass_array_int(BPy_PropertyArrayRNA *self,
                                        Py_ssize_t keynum,
                                        PyObject *value)
{
  PYRNA_PROP_CHECK_INT((BPy_PropertyRNA *)self);

  int len = pyrna_prop_array_length(self);

  if (keynum < 0) {
    keynum += len;
  }

  if (keynum >= 0 && keynum < len) {
    return pyrna_py_to_prop_array_index(self, keynum, value);
  }

  PyErr_SetString(PyExc_IndexError, "bpy_prop_array[index] = value: index out of range");
  return -1;
}

static int pyrna_prop_array_ass_subscript(BPy_PropertyArrayRNA *self,
                                          PyObject *key,
                                          PyObject *value)
{
  // char *keyname = nullptr; /* Not supported yet. */
  int ret = -1;

  PYRNA_PROP_CHECK_INT((BPy_PropertyRNA *)self);

  if (!RNA_property_editable_flag(&self->ptr.value(), self->prop)) {
    PyErr_Format(PyExc_AttributeError,
                 "bpy_prop_collection: attribute \"%.200s\" from \"%.200s\" is read-only",
                 RNA_property_identifier(self->prop),
                 RNA_struct_identifier(self->ptr->type));
    ret = -1;
  }

  else if (PyIndex_Check(key)) {
    const Py_ssize_t i = PyNumber_AsSsize_t(key, PyExc_IndexError);
    PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
    if (i == -1 && PyErr_Occurred()) {
      ret = -1;
    }
    else {
      ret = prop_subscript_ass_array_int(self, i, value);
    }
  }
  else if (PySlice_Check(key)) {
    Py_ssize_t start, stop, step, slice_length;

    if (PySlice_Unpack(key, &start, &stop, &step) < 0) {
      ret = -1;
    }
    else {
      PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
      const Py_ssize_t len = pyrna_prop_array_length(self);
      slice_length = PySlice_AdjustIndices(len, &start, &stop, step);
      ret = slice_length <= 0 ? 0 :
                                prop_subscript_ass_array_slice(&self->ptr.value(),
                                                               self->prop,
                                                               self->arraydim,
                                                               self->arrayoffset,
                                                               start,
                                                               step,
                                                               slice_length,
                                                               len,
                                                               value);
    }
  }
  else {
    PyErr_SetString(PyExc_AttributeError, "invalid key, key must be an int");
    ret = -1;
  }

  if (ret != -1) {
    PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(self));
    if (RNA_property_update_check(self->prop)) {
      RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
    }
  }

  return ret;
}

/* For slice only. */
static PyMappingMethods pyrna_prop_array_as_mapping = {
    /*mp_length*/ reinterpret_cast<lenfunc>(pyrna_prop_array_length),
    /*mp_subscript*/ reinterpret_cast<binaryfunc>(pyrna_prop_array_subscript),
    /*mp_ass_subscript*/ reinterpret_cast<objobjargproc>(pyrna_prop_array_ass_subscript),
};

static PyMappingMethods pyrna_prop_collection_as_mapping = {
    /*mp_length*/ reinterpret_cast<lenfunc>(pyrna_prop_collection_length),
    /*mp_subscript*/ reinterpret_cast<binaryfunc>(pyrna_prop_collection_subscript),
    /*mp_ass_subscript*/ reinterpret_cast<objobjargproc>(pyrna_prop_collection_ass_subscript),
};

/* Only for fast bool's, large structs, assign nb_bool on init. */
static PyNumberMethods pyrna_prop_array_as_number = {
    /*nb_add*/ nullptr,
    /*nb_subtract*/ nullptr,
    /*nb_multiply*/ nullptr,
    /*nb_remainder*/ nullptr,
    /*nb_divmod*/ nullptr,
    /*nb_power*/ nullptr,
    /*nb_negative*/ nullptr,
    /*nb_positive*/ nullptr,
    /*nb_absolute*/ nullptr,
    /*nb_bool*/ reinterpret_cast<inquiry>(pyrna_prop_array_bool),
};
static PyNumberMethods pyrna_prop_collection_as_number = {
    /*nb_add*/ nullptr,
    /*nb_subtract*/ nullptr,
    /*nb_multiply*/ nullptr,
    /*nb_remainder*/ nullptr,
    /*nb_divmod*/ nullptr,
    /*nb_power*/ nullptr,
    /*nb_negative*/ nullptr,
    /*nb_positive*/ nullptr,
    /*nb_absolute*/ nullptr,
    /*nb_bool*/ reinterpret_cast<inquiry>(pyrna_prop_collection_bool),
    /*nb_invert*/ nullptr,
    /*nb_lshift*/ nullptr,
    /*nb_rshift*/ nullptr,
    /*nb_and*/ nullptr,
    /*nb_xor*/ nullptr,
    /*nb_or*/ nullptr,
    /*nb_int*/ nullptr,
    /*nb_reserved*/ nullptr,
    /*nb_float*/ nullptr,
    /*nb_inplace_add*/ nullptr,
    /*nb_inplace_subtract*/ nullptr,
    /*nb_inplace_multiply*/ nullptr,
    /*nb_inplace_remainder*/ nullptr,
    /*nb_inplace_power*/ nullptr,
    /*nb_inplace_lshift*/ nullptr,
    /*nb_inplace_rshift*/ nullptr,
    /*nb_inplace_and*/ nullptr,
    /*nb_inplace_xor*/ nullptr,
    /*nb_inplace_or*/ nullptr,
    /*nb_floor_divide*/ nullptr,
    /*nb_true_divide*/ nullptr,
    /*nb_inplace_floor_divide*/ nullptr,
    /*nb_inplace_true_divide*/ nullptr,
    /*nb_index*/ nullptr,
    /*nb_matrix_multiply*/ nullptr,
    /*nb_inplace_matrix_multiply*/ nullptr,
};

static int pyrna_prop_array_contains(BPy_PropertyRNA *self, PyObject *value)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_INT(self);
  return pyrna_array_contains_py(&self->ptr.value(), self->prop, value);
}

static int pyrna_prop_collection_contains(BPy_PropertyRNA *self, PyObject *key)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_INT(self);
  PointerRNA newptr; /* Not used, just so RNA_property_collection_lookup_string runs. */

  if (PyTuple_Check(key)) {
    /* Special case, for ID data-blocks. */
    return pyrna_prop_collection_subscript_str_lib_pair_ptr(
        self, key, "(id, lib) in bpy_prop_collection", false, nullptr);
  }

  /* Key in dict style check. */
  const char *keyname = PyUnicode_AsUTF8(key);

  if (keyname == nullptr) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_prop_collection.__contains__: expected a string or a tuple of strings");
    return -1;
  }

  const bool guarded_lookup = angelo_rna_read_guard_active() &&
                              !RNA_property_collection_lookup_string_has_fn(self->prop);
  const int found = guarded_lookup ? pyrna_prop_collection_lookup_name(self, keyname, nullptr) :
                                     int(RNA_property_collection_lookup_string(
                                         &self->ptr.value(), self->prop, keyname, &newptr));
  if (found != 0) {
    return found;
  }
  if (pyrna_prop_collection_string_subscript_supported_or_error(
          self, "bpy_prop_collection.__contains__") == -1)
  {
    return -1;
  }

  return 0;
}

static int pyrna_struct_contains(BPy_StructRNA *self, PyObject *value)
{
  const char *name = PyUnicode_AsUTF8(value);

  PYRNA_STRUCT_CHECK_INT(self);

  if (!name) {
    PyErr_SetString(PyExc_TypeError, "bpy_struct.__contains__: expected a string");
    return -1;
  }

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "bpy_struct: this type doesn't support IDProperties");
    return -1;
  }

  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), false);

  if (!group) {
    return 0;
  }

  return IDP_GetPropertyFromGroup(group, name) ? 1 : 0;
}

static PySequenceMethods pyrna_prop_array_as_sequence = {
    /*sq_length*/ reinterpret_cast<lenfunc>(pyrna_prop_array_length),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /* Only set this so `PySequence_Check()` returns True. */
    /*sq_item*/ reinterpret_cast<ssizeargfunc>(pyrna_prop_array_subscript_int),
    /*was_sq_slice*/ nullptr, /* DEPRECATED. */
    /*sq_ass_item*/ reinterpret_cast<ssizeobjargproc>(prop_subscript_ass_array_int),
    /*was_sq_ass_slice*/ nullptr, /* DEPRECATED. */
    /*sq_contains*/ reinterpret_cast<objobjproc>(pyrna_prop_array_contains),
    /*sq_inplace_concat*/ nullptr,
    /*sq_inplace_repeat*/ nullptr,
};

static PySequenceMethods pyrna_prop_collection_as_sequence = {
    /*sq_length*/ reinterpret_cast<lenfunc>(pyrna_prop_collection_length),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /* Only set this so PySequence_Check() returns True */
    /*sq_item*/ reinterpret_cast<ssizeargfunc>(pyrna_prop_collection_subscript_int),
    /*was_sq_slice*/ nullptr, /* DEPRECATED. */
    /* Let mapping take this one: #pyrna_prop_collection_ass_subscript_int */
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr, /* DEPRECATED. */
    /*sq_contains*/ reinterpret_cast<objobjproc>(pyrna_prop_collection_contains),
    /*sq_inplace_concat*/ nullptr,
    /*sq_inplace_repeat*/ nullptr,
};

static PySequenceMethods pyrna_struct_as_sequence = {
    /*sq_length*/ nullptr, /* Can't set the len otherwise it can evaluate as false */
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /* Only set this so `PySequence_Check()` returns True. */
    /*sq_item*/ nullptr,
    /*was_sq_slice*/ nullptr, /* DEPRECATED. */
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr, /* DEPRECATED. */
    /*sq_contains*/ reinterpret_cast<objobjproc>(pyrna_struct_contains),
    /*sq_inplace_concat*/ nullptr,
    /*sq_inplace_repeat*/ nullptr,
};

static PyObject *pyrna_struct_subscript(BPy_StructRNA *self, PyObject *key)
{
  /* Mostly copied from BPy_IDGroup_Map_GetItem. */
  const char *name = PyC_UnicodeAsUTF8(key);

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "this type doesn't support IDProperties");
    return nullptr;
  }

  if (name == nullptr) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_struct[key]: only strings are allowed as keys of ID properties");
    return nullptr;
  }

  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), false);

  if (group == nullptr) {
    PyErr_Format(PyExc_KeyError, "bpy_struct[key]: key \"%s\" not found", name);
    return nullptr;
  }

  IDProperty *idprop = IDP_GetPropertyFromGroup(group, name);

  if (idprop == nullptr) {
    PyErr_Format(PyExc_KeyError, "bpy_struct[key]: key \"%s\" not found", name);
    return nullptr;
  }

  return BPy_IDGroup_WrapData(self->ptr->owner_id, idprop, group);
}

static int pyrna_struct_ass_subscript(BPy_StructRNA *self, PyObject *key, PyObject *value)
{
  PYRNA_STRUCT_CHECK_INT(self);
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), value ? "bpy_struct[key]" : "del bpy_struct[key]"))
  {
    return -1;
  }

  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), true);

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), key)) {
    return -1;
  }
#endif /* USE_PEDANTIC_WRITE */

  if (group == nullptr) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_struct[key] = val: id properties not supported for this type");
    return -1;
  }

  if (value && BPy_StructRNA_Check(value)) {
    BPy_StructRNA *val = reinterpret_cast<BPy_StructRNA *>(value);
    if (val && self->ptr->type && val->ptr->type) {
      if (!RNA_struct_idprops_datablock_allowed(self->ptr->type) &&
          RNA_struct_idprops_contains_datablock(val->ptr->type))
      {
        PyErr_SetString(
            PyExc_TypeError,
            "bpy_struct[key] = val: data-block id properties not supported for this type");
        return -1;
      }
    }
  }

  const char *subscript_key_name = nullptr;
  if (key && PyUnicode_Check(key)) {
    subscript_key_name = PyUnicode_AsUTF8(key);
    if (subscript_key_name == nullptr) {
      return -1;
    }
    if (BLI_fileops_confine_possible() && value != nullptr &&
        BPY_angelo_guard_rna_custom_value_refused(&self->ptr.value(), subscript_key_name, value))
    {
      return -1;
    }
    if (BLI_fileops_confine_possible() && value && PyUnicode_Check(value)) {
      const char *str_val = PyUnicode_AsUTF8(value);
      if (str_val == nullptr) {
        return -1;
      }
      if (const char *refusal = BPY_angelo_guard_subscript_path_refusal(
              &self->ptr.value(), subscript_key_name, str_val))
      {
        BPY_angelo_guard_raise(refusal, str_val);
        return -1;
      }
    }
  }

  const int result = BPy_Wrap_SetMapItem(group, key, value);
  if (result == 0 && subscript_key_name != nullptr && self->ptr->owner_id != nullptr &&
      BLI_fileops_agent_origin_possible() && BLI_angelo_agent_origin_active())
  {
    if (const BLI_FileGate *file_gate = BLI_fileops_gate_get();
        file_gate != nullptr && file_gate->script_property_set != nullptr)
    {
      file_gate->script_property_set(self->ptr.value(), subscript_key_name);
    }
    if (self->ptr->type != nullptr && self->ptr->owner_id->id_type() == ID_GR &&
        (RNA_struct_is_a(self->ptr->type, RNA_OperatorProperties) ||
         RNA_struct_is_a(self->ptr->type, RNA_IDPropertyWrapPtr)) &&
        (STREQ(subscript_key_name, "filepath") || STREQ(subscript_key_name, "directory")))
    {
      BLI_angelo_propagate_property_provenance(
          0, self->ptr->owner_id->session_uid, "CollectionExport", subscript_key_name);
    }
  }
  return result;
}

static PyMappingMethods pyrna_struct_as_mapping = {
    /*mp_length*/ static_cast<lenfunc>(nullptr),
    /*mp_subscript*/ reinterpret_cast<binaryfunc>(pyrna_struct_subscript),
    /*mp_ass_subscript*/ reinterpret_cast<objobjargproc>(pyrna_struct_ass_subscript),
};

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_keys_doc,
    ".. method:: keys()\n"
    "\n"
    "   Returns the keys of this objects custom properties (matches Python's\n"
    "   dictionary function of the same name).\n"
    "\n"
    "   :return: custom property keys.\n"
    "   :rtype: :class:`idprop.types.IDPropertyGroupViewKeys`\n"
    "\n" BPY_DOC_ID_PROP_TYPE_NOTE);
static PyObject *pyrna_struct_keys(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "bpy_struct.keys(): this type doesn't support IDProperties");
    return nullptr;
  }

  /* `group` may be nullptr. */
  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), false);
  return BPy_Wrap_GetKeys_View_WithID(self->ptr->owner_id, group);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_items_doc,
    ".. method:: items()\n"
    "\n"
    "   Returns the items of this objects custom properties (matches Python's\n"
    "   dictionary function of the same name).\n"
    "\n"
    "   :return: custom property key, value pairs.\n"
    "   :rtype: :class:`idprop.types.IDPropertyGroupViewItems`\n"
    "\n" BPY_DOC_ID_PROP_TYPE_NOTE);
static PyObject *pyrna_struct_items(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "bpy_struct.items(): this type doesn't support IDProperties");
    return nullptr;
  }

  /* `group` may be nullptr. */
  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), false);
  return BPy_Wrap_GetItems_View_WithID(self->ptr->owner_id, group);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_values_doc,
    ".. method:: values()\n"
    "\n"
    "   Returns the values of this objects custom properties (matches Python's\n"
    "   dictionary function of the same name).\n"
    "\n"
    "   :return: custom property values.\n"
    "   :rtype: :class:`idprop.types.IDPropertyGroupViewValues`\n"
    "\n" BPY_DOC_ID_PROP_TYPE_NOTE);
static PyObject *pyrna_struct_values(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_struct.values(): this type doesn't support IDProperties");
    return nullptr;
  }

  /* `group` may be nullptr. */
  IDProperty *group = RNA_struct_idprops(&self->ptr.value(), false);
  return BPy_Wrap_GetValues_View_WithID(self->ptr->owner_id, group);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_is_property_set_doc,
    ".. method:: is_property_set(property, /, *, ghost=True)\n"
    "\n"
    "   Check if a property is set, use for testing operator properties.\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n"
    "   :param ghost: Used for operators that re-run with previous settings.\n"
    "      In this case the property is not marked as set,\n"
    "      yet the value from the previous execution is used.\n"
    "\n"
    "      In rare cases you may want to set this option to false.\n"
    "\n"
    "   :type ghost: bool\n"
    "   :return: True when the property has been set.\n"
    "   :rtype: bool\n");
static PyObject *pyrna_struct_is_property_set(BPy_StructRNA *self, PyObject *args, PyObject *kw)
{
  PropertyRNA *prop;
  const char *name;
  bool use_ghost = true;

  PYRNA_STRUCT_CHECK_OBJ(self);

  static const char *_keywords[] = {"", "ghost", nullptr};
  static _PyArg_Parser _parser = {
      "s"  /* `name` (positional). */
      "|$" /* Optional, keyword only arguments. */
      "O&" /* `ghost` */
      ":is_property_set",
      _keywords,
      nullptr,
  };
  if (!_PyArg_ParseTupleAndKeywordsFast(args, kw, &_parser, &name, PyC_ParseBool, &use_ghost)) {
    return nullptr;
  }

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.is_property_set(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  return PyBool_FromLong(RNA_property_is_set_ex(&self->ptr.value(), prop, use_ghost));
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_property_unset_doc,
    ".. method:: property_unset(property, /)\n"
    "\n"
    "   Unset a property, will use default value afterward.\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n");
static PyObject *pyrna_struct_property_unset(BPy_StructRNA *self, PyObject *args)
{
  PropertyRNA *prop;
  const char *name;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `property` */
                        ":property_unset",
                        &name))
  {
    return nullptr;
  }
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), name)) {
    return nullptr;
  }

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.property_unset(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  /* Angelo: a reset that removes a stored value gives the depsgraph exactly the tags an assignment of
   * the same property gives it (RNA_property_update_depsgraph, shared with rna_property_update: the
   * owner's evaluated copy, the transform/geometry/parameters tag, a relations rebuild for an ID
   * pointer), and only where an assignment updates at all (RNA_property_update_check), so a plain
   * registered property stays as quiet as its assignment. Without it the evaluated copy, and with it
   * a Persistent Data render, kept the old value (a Cycles setting reset from Python stayed on,
   * cycles-parity review r2). A reset is not an assignment: the update callback, notifiers and
   * messages do not run (callers clear storage on purpose). A raw custom property (`["name"]`) is not
   * tagged, as assigning one from Python (`id["name"] = v`) tags nothing; its reset frees the
   * descriptor `prop` itself, so it is decided before the unset. DNA-backed properties have nothing
   * to remove, and nothing is tagged where writes are refused (a draw, a poll).
   * Tests: bl_pyapi_prop.py TestPropUnsetTag; Cycles: test_blender_cycles_reset_render. */
  PointerRNA *ptr = &self->ptr.value();
  const bool tag = !RNA_property_is_idprop(prop) && (RNA_property_flag(prop) & PROP_IDPROPERTY) &&
                   RNA_property_update_check(prop) && pyrna_write_check() &&
                   RNA_property_is_set_ex(ptr, prop, false);
  RNA_property_unset(ptr, prop);
  if (tag) {
    /* G_MAIN, not CTX_data_main(): a context lookup can run Python (a `temp_override` member), which
     * could unregister `prop` before it is read (review r6). The tags are an assignment's; only the
     * graphs a relations tag reaches can differ: an assignment inside `temp_override(blend_data=...)`
     * tags that Main's graphs, a reset always G_MAIN's (the file's). */
    RNA_property_update_depsgraph(G_MAIN, ptr, prop);
  }

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_is_property_hidden_doc,
    ".. method:: is_property_hidden(property, /)\n"
    "\n"
    "   Check if a property is hidden.\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n"
    "   :return: True when the property is hidden.\n"
    "   :rtype: bool\n");
static PyObject *pyrna_struct_is_property_hidden(BPy_StructRNA *self, PyObject *args)
{
  PropertyRNA *prop;
  const char *name;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `property` */
                        ":is_property_hidden",
                        &name))
  {
    return nullptr;
  }

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.is_property_hidden(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  return PyBool_FromLong(RNA_property_flag(prop) & PROP_HIDDEN);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_is_property_readonly_doc,
    ".. method:: is_property_readonly(property, /)\n"
    "\n"
    "   Check if a property is readonly.\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n"
    "   :return: True when the property is readonly (not writable).\n"
    "   :rtype: bool\n");
static PyObject *pyrna_struct_is_property_readonly(BPy_StructRNA *self, PyObject *args)
{
  PropertyRNA *prop;
  const char *name;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `property` */
                        ":is_property_readonly",
                        &name))
  {
    return nullptr;
  }

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.is_property_readonly(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  return PyBool_FromLong(!RNA_property_editable(&self->ptr.value(), prop));
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_is_property_overridable_library_doc,
    ".. method:: is_property_overridable_library(property, /)\n"
    "\n"
    "   Check if a property is overridable.\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n"
    "   :return: True when the property is overridable.\n"
    "   :rtype: bool\n");
static PyObject *pyrna_struct_is_property_overridable_library(BPy_StructRNA *self, PyObject *args)
{
  PropertyRNA *prop;
  const char *name;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `property` */
                        ":is_property_overridable_library",
                        &name))
  {
    return nullptr;
  }

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.is_property_overridable_library(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  return PyBool_FromLong(long(RNA_property_overridable_get(&self->ptr.value(), prop)));
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_property_overridable_library_set_doc,
    ".. method:: property_overridable_library_set(property, overridable, /)\n"
    "\n"
    "   Define a property as overridable or not (only for custom properties!).\n"
    "\n"
    "   :param property: Property name.\n"
    "   :type property: str\n"
    "   :param overridable: Overridable status to set.\n"
    "   :type overridable: bool\n"
    "   :return: True when the overridable status of the property was successfully set.\n"
    "   :rtype: bool\n");
static PyObject *pyrna_struct_property_overridable_library_set(BPy_StructRNA *self, PyObject *args)
{
  PropertyRNA *prop;
  const char *name;
  int is_overridable;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `property` */
                        "p" /* `overridable` */
                        ":property_overridable_library_set",
                        &name,
                        &is_overridable))
  {
    return nullptr;
  }
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), name)) {
    return nullptr;
  }
  PYRNA_STRUCT_CHECK_OBJ(self);

  if ((prop = RNA_struct_find_property(&self->ptr.value(), name)) == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.property_overridable_library_set(\"%.200s\") not found",
                 RNA_struct_identifier(self->ptr->type),
                 name);
    return nullptr;
  }

  return PyBool_FromLong(
      long(RNA_property_overridable_library_set(&self->ptr.value(), prop, bool(is_overridable))));
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_path_resolve_doc,
    ".. method:: path_resolve(path, coerce=True, /)\n"
    "\n"
    "   Returns the property from the path, raise an exception when not found.\n"
    "\n"
    "   :param path: path which this property resolves.\n"
    "   :type path: str\n"
    "   :param coerce: optional argument, when True, the property will be converted\n"
    "      into its Python representation.\n"
    "   :type coerce: bool\n"
    "   :return: Property value or property object.\n"
    "   :rtype: Any | :class:`bpy.types.bpy_prop`\n");
static PyObject *pyrna_struct_path_resolve(BPy_StructRNA *self, PyObject *args)
{
  const char *path;
  PyObject *coerce = Py_True;
  PointerRNA r_ptr;
  PropertyRNA *r_prop;
  int index = -1;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s"  /* `path` */
                        "|"  /* Optional arguments. */
                        "O!" /* `coerce` */
                        ":path_resolve",
                        &path,
                        &PyBool_Type,
                        &coerce))
  {
    return nullptr;
  }

  if (RNA_path_resolve_full_maybe_null(&self->ptr.value(), path, &r_ptr, &r_prop, &index)) {
    if (r_prop) {
      if (index != -1) {
        if (!angelo_exact_property_read_allowed(r_ptr.type, r_prop)) {
          return nullptr;
        }
        if (index >= RNA_property_array_length(&r_ptr, r_prop) || index < 0) {
          PyErr_Format(PyExc_IndexError,
                       "%.200s.path_resolve(\"%.200s\") index out of range",
                       RNA_struct_identifier(self->ptr->type),
                       path);
          return nullptr;
        }

        return pyrna_array_index(&r_ptr, r_prop, index);
      }

      if (coerce == Py_False) {
        return pyrna_prop_CreatePyObject(&r_ptr, r_prop);
      }

      return pyrna_prop_to_py(&r_ptr, r_prop);
    }

    return pyrna_struct_CreatePyObject(&r_ptr);
  }

  PyErr_Format(PyExc_ValueError,
               "%.200s.path_resolve(\"%.200s\") could not be resolved",
               RNA_struct_identifier(self->ptr->type),
               path);
  return nullptr;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_path_from_module_doc,
    ".. method:: path_from_module(property=\"\", index=-1, /)\n"
    "\n"
    "   Returns the full data path to this struct (as a string) from the bpy module.\n"
    "\n"
    "   :param property: Optional property name to get the full path from\n"
    "   :type property: str\n"
    "   :param index: Optional index of the property.\n"
    "      \"-1\" means that the property has no indices.\n"
    "   :type index: int\n"
    "   :return: The full path to the data.\n"
    "   :rtype: str\n"
    "\n"
    "   :raises ValueError:\n"
    "      if the input data cannot be converted into a full data path.\n"
    "\n"
    "      .. note:: Even if all input data is correct, this function might\n"
    "         error out because Blender cannot derive a valid path.\n"
    "         The incomplete path will be printed in the error message.\n");
static PyObject *pyrna_struct_path_from_module(BPy_StructRNA *self, PyObject *args)
{
  const char *error_prefix = "path_from_module(...)";
  const char *name = nullptr;
  PropertyRNA *prop;
  int index = -1;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "|" /* Optional arguments. */
                        "s" /* `property` */
                        "i" /* `index` */
                        ":path_from_module",
                        &name,
                        &index))
  {
    return nullptr;
  }
  if (index < -1) {
    PyErr_Format(PyExc_ValueError, "%s: indices below -1 are not supported", error_prefix);
    return nullptr;
  }

  std::optional<std::string> path;
  if (name) {
    prop = RNA_struct_find_property(&self->ptr.value(), name);
    if (prop == nullptr) {
      PyErr_Format(PyExc_AttributeError,
                   "%.200s.path_from_module(\"%.200s\") not found",
                   RNA_struct_identifier(self->ptr->type),
                   name);
      return nullptr;
    }
    path = RNA_path_full_property_py_ex(&self->ptr.value(), prop, index, true);
  }
  else {
    if (RNA_struct_is_ID(self->ptr->type)) {
      path = RNA_path_full_ID_py(self->ptr->owner_id);
    }
    else {
      path = RNA_path_full_struct_py(&self->ptr.value());
    }
  }

  if (!path) {
    if (name) {
      PyErr_Format(PyExc_ValueError,
                   "%.200s.path_from_module(\"%s\", %d) found, but does not support path creation",
                   RNA_struct_identifier(self->ptr->type),
                   name,
                   index);
    }
    else {
      PyErr_Format(PyExc_ValueError,
                   "%.200s.path_from_module() does not support path creation for this type",
                   RNA_struct_identifier(self->ptr->type));
    }
    return nullptr;
  }

  if (path.value().back() == '.') {
    PyErr_Format(PyExc_ValueError,
                 "%.200s.path_from_module() could not derive a complete path for this type.\n"
                 "Only got \"%.200s\" as an incomplete path",
                 RNA_struct_identifier(self->ptr->type),
                 path.value().c_str());
    return nullptr;
  }

  return PyC_UnicodeFromStdStr(path.value());
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_path_from_module_doc,
    ".. method:: path_from_module()\n"
    "\n"
    "   Returns the full data path to this struct (as a string) from the bpy module.\n"
    "\n"
    "   :return: The full path to the data.\n"
    "   :rtype: str\n"
    "\n"
    "   :raises ValueError:\n"
    "      if the input data cannot be converted into a full data path.\n"
    "\n"
    "      .. note:: Even if all input data is correct, this function might\n"
    "         error out because Blender cannot derive a valid path.\n"
    "         The incomplete path will be printed in the error message.\n");
static PyObject *pyrna_prop_path_from_module(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  PropertyRNA *prop = self->prop;

  const std::optional<std::string> path = RNA_path_full_property_py_ex(
      &self->ptr.value(), prop, -1, true);

  if (!path) {
    PyErr_Format(PyExc_ValueError,
                 "%.200s.%.200s.path_from_module() does not support path creation for this type",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(prop));
    return nullptr;
  }

  if (path.value().back() == '.') {
    PyErr_Format(
        PyExc_ValueError,
        "%.200s.%.200s.path_from_module() could not derive a complete path for this type.\n"
        "Only got \"%.200s\" as an incomplete path",
        RNA_struct_identifier(self->ptr->type),
        RNA_property_identifier(prop),
        path.value().c_str());
    return nullptr;
  }

  return PyC_UnicodeFromStdStr(path.value());
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_path_from_id_doc,
    ".. method:: path_from_id(property=\"\", /)\n"
    "\n"
    "   Returns the data path from the ID to this object (string).\n"
    "\n"
    "   :param property: Optional property name which can be used if the path is\n"
    "      to a property of this object.\n"
    "   :type property: str\n"
    "   :return: The path from :class:`bpy.types.bpy_struct.id_data`\n"
    "      to this struct and property (when given).\n"
    "   :rtype: str\n");
static PyObject *pyrna_struct_path_from_id(BPy_StructRNA *self, PyObject *args)
{
  const char *name = nullptr;
  PropertyRNA *prop;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "|" /* Optional arguments. */
                        "s" /* `property` */
                        ":path_from_id",
                        &name))
  {
    return nullptr;
  }

  std::optional<std::string> path;
  if (name) {
    prop = RNA_struct_find_property(&self->ptr.value(), name);
    if (prop == nullptr) {
      PyErr_Format(PyExc_AttributeError,
                   "%.200s.path_from_id(\"%.200s\") not found",
                   RNA_struct_identifier(self->ptr->type),
                   name);
      return nullptr;
    }

    path = RNA_path_from_ID_to_property(&self->ptr.value(), prop);
  }
  else {
    path = RNA_path_from_ID_to_struct(&self->ptr.value());
  }

  if (!path) {
    if (name) {
      PyErr_Format(PyExc_ValueError,
                   "%.200s.path_from_id(\"%s\") found, but does not support path creation",
                   RNA_struct_identifier(self->ptr->type),
                   name);
    }
    else {
      PyErr_Format(PyExc_ValueError,
                   "%.200s.path_from_id() does not support path creation for this type",
                   RNA_struct_identifier(self->ptr->type));
    }
    return nullptr;
  }

  return PyC_UnicodeFromStdStr(path.value());
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_path_from_id_doc,
    ".. method:: path_from_id()\n"
    "\n"
    "   Returns the data path from the ID to this property (string).\n"
    "\n"
    "   :return: The path from :class:`bpy.types.bpy_struct.id_data` to this property.\n"
    "   :rtype: str\n");
static PyObject *pyrna_prop_path_from_id(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  PropertyRNA *prop = self->prop;

  const std::optional<std::string> path = RNA_path_from_ID_to_property(&self->ptr.value(),
                                                                       self->prop);

  if (!path) {
    PyErr_Format(PyExc_ValueError,
                 "%.200s.%.200s.path_from_id() does not support path creation for this type",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(prop));
    return nullptr;
  }

  return PyC_UnicodeFromStdStr(path.value());
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_as_bytes_doc,
    ".. method:: as_bytes()\n"
    "\n"
    "   Returns this string property as a byte rather than a Python string.\n"
    "\n"
    "   :return: The string as bytes.\n"
    "   :rtype: bytes\n");
static PyObject *pyrna_prop_as_bytes(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);

  if (RNA_property_type(self->prop) != PROP_STRING) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s.%.200s.as_bytes() must be a string",
                 RNA_struct_identifier(self->ptr->type),
                 RNA_property_identifier(self->prop));
    return nullptr;
  }

  PyObject *ret;
  char buf_fixed[256], *buf;
  int buf_len;

  buf = RNA_property_string_get_alloc(
      &self->ptr.value(), self->prop, buf_fixed, sizeof(buf_fixed), &buf_len);

  ret = PyBytes_FromStringAndSize(buf, buf_len);

  if (buf_fixed != buf) {
    MEM_delete(buf);
  }

  return ret;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_update_doc,
    ".. method:: update()\n"
    "\n"
    "   Execute the properties update callback.\n"
    "\n"
    "   .. note::\n"
    "      This is called when assigning a property,\n"
    "      however in rare cases it's useful to call explicitly.\n");
static PyObject *pyrna_prop_update(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_type_recast_doc,
    ".. method:: type_recast()\n"
    "\n"
    "   Return a new instance, this is needed because types\n"
    "   such as textures can be changed at runtime.\n"
    "\n"
    "   :return: a new instance of this object with the type initialized again.\n"
    "   :rtype: :class:`bpy.types.bpy_struct`\n");
static PyObject *pyrna_struct_type_recast(BPy_StructRNA *self)
{

  PYRNA_STRUCT_CHECK_OBJ(self);

  PointerRNA r_ptr = RNA_pointer_recast(&self->ptr.value());
  return pyrna_struct_CreatePyObject(&r_ptr);
}

/**
 * \note Return value is borrowed, caller must #Py_INCREF.
 */
static PyObject *pyrna_struct_bl_rna_find_subclass_recursive(PyObject *cls, const char *id)
{
  PyObject *ret_test = nullptr;
  PyObject *subclasses = static_cast<PyObject *>(
      (reinterpret_cast<PyTypeObject *>(cls))->tp_subclasses);
  if (subclasses) {
    /* Unfortunately we can't use the dict key because Python class names
     * don't match the bl_idname used internally. */
    BLI_assert(PyDict_CheckExact(subclasses));
    PyObject *key = nullptr;
    Py_ssize_t pos = 0;
    PyObject *value = nullptr;
    while (PyDict_Next(subclasses, &pos, &key, &value)) {
      BLI_assert(PyWeakref_CheckRef(value));
      PyObject *value_ref = pyweakref_get_ref(value);
      if (!value_ref) {
        continue;
      }

      BPy_StructRNA *py_srna = reinterpret_cast<BPy_StructRNA *>(PyDict_GetItem(
          (reinterpret_cast<PyTypeObject *>(value_ref))->tp_dict, bpy_intern_str_bl_rna));
      if (py_srna && PYRNA_STRUCT_IS_VALID(py_srna)) {
        StructRNA *srna = static_cast<StructRNA *>(py_srna->ptr->data);
        if (STREQ(id, RNA_struct_identifier(srna))) {
          ret_test = value_ref;
        }
      }
      if (!ret_test) {
        ret_test = pyrna_struct_bl_rna_find_subclass_recursive(value_ref, id);
      }
      /* NOTE: `ret_test` is now a borrowed reference,
       * Acceptable since the type is kept alive by its instances and defining module. */
      Py_DECREF(value_ref);

      if (ret_test) {
        break;
      }
    }
  }
  return ret_test;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_bl_rna_get_subclass_py_doc,
    ".. classmethod:: bl_rna_get_subclass_py(id, default=None, /)\n"
    "\n"
    "   :param id: The RNA type identifier.\n"
    "   :type id: str\n"
    "   :param default: The value to return when not found.\n"
    "   :type default: type | None\n"
    "   :return: The class or default when not found.\n"
    "   :rtype: type\n");
static PyObject *pyrna_struct_bl_rna_get_subclass_py(PyObject *cls, PyObject *args)
{
  char *id;
  PyObject *ret_default = Py_None;

  if (!PyArg_ParseTuple(args,
                        "s" /* `id` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":bl_rna_get_subclass_py",
                        &id,
                        &ret_default))
  {
    return nullptr;
  }
  PyObject *ret = pyrna_struct_bl_rna_find_subclass_recursive(cls, id);
  if (ret == nullptr) {
    ret = ret_default;
  }
  return Py_NewRef(ret);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_bl_rna_get_subclass_doc,
    ".. classmethod:: bl_rna_get_subclass(id, default=None, /)\n"
    "\n"
    "   :param id: The RNA type identifier.\n"
    "   :type id: str\n"
    "   :param default: The value to return when not found.\n"
    "   :type default: :class:`bpy.types.Struct` | None\n"
    "   :return: The RNA type or default when not found.\n"
    "   :rtype: :class:`bpy.types.Struct`\n");
static PyObject *pyrna_struct_bl_rna_get_subclass(PyObject *cls, PyObject *args)
{
  const char *id;
  PyObject *ret_default = Py_None;

  if (!PyArg_ParseTuple(args,
                        "s" /* `id` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":bl_rna_get_subclass",
                        &id,
                        &ret_default))
  {
    return nullptr;
  }

  const BPy_StructRNA *py_srna = reinterpret_cast<BPy_StructRNA *>(
      PyDict_GetItem((reinterpret_cast<PyTypeObject *>(cls))->tp_dict, bpy_intern_str_bl_rna));
  if (py_srna == nullptr) {
    PyErr_SetString(PyExc_ValueError, "Not a registered class");
    return nullptr;
  }
  PYRNA_STRUCT_CHECK_OBJ(py_srna);
  const StructRNA *srna_base = static_cast<const StructRNA *>(py_srna->ptr->data);

  if (srna_base == RNA_Node) {
    /* If the given idname is an alias, translate it to the proper idname. */
    const UString idname = bke::node_type_find_alias(UString(id));

    bke::bNodeType *nt = bke::node_type_find(idname);
    if (nt) {
      PointerRNA ptr = RNA_pointer_create_discrete(nullptr, RNA_Struct, nt->rna_ext.srna);
      return pyrna_struct_CreatePyObject(&ptr);
    }
  }
  else {
    /* TODO: panels, menus etc. */
    PyErr_Format(
        PyExc_ValueError, "Class type \"%.200s\" not supported", RNA_struct_identifier(srna_base));
    return nullptr;
  }

  return Py_NewRef(ret_default);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_get_ancestors_doc,
    ".. method:: rna_ancestors()\n"
    "\n"
    "   Return the chain of data containing this struct, if known.\n"
    "   The first item is the root (typically an ID), the last one is the immediate parent.\n"
    "   May be empty.\n"
    "\n"
    "   :return: a list of this object's ancestors.\n"
    "   :rtype: list[:class:`bpy.types.bpy_struct`]\n");
static PyObject *pyrna_struct_get_ancestors(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);

  PyObject *ret;
  const int ancestors_num(self->ptr->ancestors.size());

  ret = PyList_New(ancestors_num);

  for (int i = 0; i < ancestors_num; i++) {
    PointerRNA ancestor_ptr = RNA_pointer_create_from_ancestor(self->ptr.value(), i);
    PyObject *ancestor = pyrna_struct_CreatePyObject(&ancestor_ptr);
    PyList_SET_ITEM(ret, i, ancestor);
  }

  return ret;
}

static void pyrna_dir_members_py__add_keys(PyObject *list, PyObject *dict)
{
  PyObject *list_tmp;

  list_tmp = PyDict_Keys(dict);
  PyList_SetSlice(list, INT_MAX, INT_MAX, list_tmp);
  Py_DECREF(list_tmp);
}

static void pyrna_dir_members_py(PyObject *list, PyObject *self)
{
  PyObject *dict;
  PyObject **dict_ptr;

  dict_ptr = _PyObject_GetDictPtr(self);

  if (dict_ptr && (dict = *dict_ptr)) {
    pyrna_dir_members_py__add_keys(list, dict);
  }

  dict = (static_cast<PyTypeObject *>(Py_TYPE(self)))->tp_dict;
  if (dict) {
    pyrna_dir_members_py__add_keys(list, dict);
  }

  /* Since this is least common case, handle it last. */
  if (BPy_PropertyRNA_Check(self)) {
    BPy_PropertyRNA *self_prop = reinterpret_cast<BPy_PropertyRNA *>(self);
    if (RNA_property_type(self_prop->prop) == PROP_COLLECTION) {
      if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(
              &self_prop->ptr.value(), self_prop->prop))
      {
        PyObject *cls = pyrna_struct_Subtype(&c_ptr.value()); /* borrows */
        dict = (reinterpret_cast<PyTypeObject *>(cls))->tp_dict;
        pyrna_dir_members_py__add_keys(list, dict);
        Py_DECREF(cls);
      }
    }
  }
}

static void pyrna_dir_members_rna(PyObject *list, PointerRNA *ptr)
{
  const char *idname;

  /* For looping over attributes and functions. */
  PropertyRNA *iterprop;

  {
    PointerRNA tptr = RNA_pointer_create_discrete(nullptr, RNA_Struct, ptr->type);
    iterprop = RNA_struct_find_property(&tptr, "functions");

    RNA_PROP_BEGIN (&tptr, itemptr, iterprop) {
      FunctionRNA *func = static_cast<FunctionRNA *>(itemptr.data);
      if (RNA_function_defined(func)) {
        idname = RNA_function_identifier(static_cast<FunctionRNA *>(itemptr.data));
        PyList_APPEND(list, PyUnicode_FromString(idname));
      }
    }
    RNA_PROP_END;
  }

  {
    /*
     * Collect RNA attributes
     */
    iterprop = RNA_struct_iterator_property(ptr->type);

    BPy_NamePropAsPyObject_Cache nameprop_cache = {nullptr};
    RNA_PROP_BEGIN (ptr, itemptr, iterprop) {
      /* Custom-properties are exposed using `__getitem__`, exclude from `__dir__`. */
      if (RNA_property_is_idprop(static_cast<const PropertyRNA *>(itemptr.data))) {
        continue;
      }
      if (PyObject *name_py = pyrna_struct_get_nameprop_as_pyobject(&itemptr, nameprop_cache)) {
        PyList_APPEND(list, name_py);
      }
    }
    RNA_PROP_END;
  }
}

static PyObject *pyrna_struct_dir(BPy_StructRNA *self)
{
  PyObject *ret;

  PYRNA_STRUCT_CHECK_OBJ(self);

  /* Include this in case this instance is a subtype of a Python class
   * In these instances we may want to return a function or variable provided by the subtype. */
  ret = PyList_New(0);

  if (!BPy_StructRNA_CheckExact(self)) {
    pyrna_dir_members_py(ret, reinterpret_cast<PyObject *>(self));
  }

  pyrna_dir_members_rna(ret, &self->ptr.value());

  if (self->ptr->type == RNA_Context) {
    ListBaseT<LinkData> lb = CTX_data_dir_get(static_cast<const bContext *>(self->ptr->data));

    for (LinkData &link : lb) {
      PyList_APPEND(ret, PyUnicode_FromString(static_cast<const char *>(link.data)));
    }

    lb.free_no_destruct();
  }

  {
    /* set(), this is needed to remove-doubles because the deferred
     * register-props will be in both the Python __dict__ and accessed as RNA */

    PyObject *set = PySet_New(ret);

    Py_DECREF(ret);
    ret = PySequence_List(set);
    Py_DECREF(set);
  }

  return ret;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_id_properties_ensure_doc,
    ".. method:: id_properties_ensure()\n"
    "\n"
    "   :return: the parent group for an RNA struct's custom IDProperties.\n"
    "   :rtype: :class:`idprop.types.IDPropertyGroup`\n");
static PyObject *pyrna_struct_id_properties_ensure(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), "id_properties_ensure")) {
    return nullptr;
  }

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "This type doesn't support IDProperties");
    return nullptr;
  }

  IDProperty *idprops = RNA_struct_idprops(&self->ptr.value(), true);

  /* This is a paranoid check that theoretically might not be necessary.
   * It allows the possibility that some structs can't ensure IDProperties. */
  if (idprops == nullptr) {
    Py_RETURN_NONE;
  }

  return BPy_IDGroup_CreatePyObject(self->ptr->owner_id, idprops, nullptr);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_id_properties_ui_doc,
    ".. method:: id_properties_ui(key, /)\n"
    "\n"
    "   :param key: String name of the property.\n"
    "   :type key: str\n"
    "   :return: An object used to manage an IDProperty's UI data.\n"
    "   :rtype: :class:`idprop.types.IDPropertyUIManager` | None\n");
static PyObject *pyrna_struct_id_properties_ui(BPy_StructRNA *self, PyObject *args)
{
  PYRNA_STRUCT_CHECK_OBJ(self);

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "This type doesn't support IDProperties");
    return nullptr;
  }

  const char *key;
  if (!PyArg_ParseTuple(args,
                        "s" /* `key` */
                        ":id_properties_ui",
                        &key))
  {
    return nullptr;
  }

  IDProperty *parent_group = RNA_struct_idprops(&self->ptr.value(), true);

  /* This is a paranoid check that theoretically might not be necessary.
   * It allows the possibility that some structs can't ensure IDProperties. */
  if (parent_group == nullptr) {
    Py_RETURN_NONE;
  }

  IDProperty *property = IDP_GetPropertyFromGroup(parent_group, key);
  if (property == nullptr) {
    PyErr_SetString(PyExc_KeyError, "Property not found in IDProperty group");
    return nullptr;
  }

  if (!IDP_ui_data_supported(property)) {
    PyErr_Format(PyExc_TypeError, "IDProperty \"%s\" does not support UI data", property->name);
    return nullptr;
  }

  BPy_IDPropertyUIManager *ui_manager = PyObject_New(BPy_IDPropertyUIManager,
                                                     &BPy_IDPropertyUIManager_Type);
  ui_manager->property = property;
  ui_manager->dependent = {};
  /* Angelo: cleared when the owner is freed ("Dependent Wrappers"). */
  pyrna_dependent_attach_to_id(reinterpret_cast<PyObject *>(ui_manager),
                               &ui_manager->dependent,
                               self->ptr->owner_id,
                               BPyRNA_DependentLink::Kind::IDPropertyUIManager);
  mem_lifetime::set(ui_manager->dependent.data_watch, property);
  return reinterpret_cast<PyObject *>(ui_manager);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_id_properties_clear_doc,
    ".. method:: id_properties_clear()\n"
    "\n"
    "   Remove the parent group for an RNA struct's custom IDProperties.\n");
static PyObject *pyrna_struct_id_properties_clear(BPy_StructRNA *self)
{
  PYRNA_STRUCT_CHECK_OBJ(self);
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), "id_properties_clear")) {
    return nullptr;
  }

  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "This type doesn't support IDProperties");
    return nullptr;
  }

  IDProperty **idprops = RNA_struct_idprops_p(&self->ptr.value());

  if (*idprops) {
    /* Angelo: like #IDPropertyGroup.clear (idprop_py_api.cc). */
    BPy_IDProperty_tag_relations_if_holds_id(*idprops);
    IDP_FreeProperty(*idprops);
    *idprops = nullptr;
  }

  Py_RETURN_NONE;
}

/* Borrowed dictionary of the bundled _bpy_types classes. */
static PyObject *bpy_types_dict = nullptr;

/* ---------------getattr-------------------------------------------- */
PyTypeObject *angelo_exact_compiled_base(StructRNA *type)
{
  for (; type; type = RNA_struct_base(type)) {
    if (!(type->flag & STRUCT_RUNTIME)) {
      if (void *py_type = RNA_struct_py_type_get(type)) {
        return static_cast<PyTypeObject *>(py_type);
      }
      /* Registering a subclass can clear the base's RNA-to-Python cache. Use the bundled
       * class's own declaration without rebuilding the type or dispatching a Python lookup. */
      if (bpy_types_dict) {
        PyObject *base = PyDict_GetItemString(bpy_types_dict, RNA_struct_identifier(type));
        if (base && PyType_Check(base)) {
          auto *cls = reinterpret_cast<PyTypeObject *>(base);
          PyObject *metadata = PyDict_GetItem(cls->tp_dict, bpy_intern_str_bl_rna);
          if (metadata && BPy_StructRNA_Check(metadata)) {
            const auto &ptr = reinterpret_cast<BPy_StructRNA *>(metadata)->ptr;
            if (ptr && ptr->type == RNA_Struct && ptr->data == type) {
              return cls;
            }
          }
        }
      }
    }
  }
  return &pyrna_struct_Type;
}

static PyObject *pyrna_struct_getattr_generic(BPy_StructRNA *self, PyObject *name)
{
  StructRNA *type = angelo_exact_read_active && self->ptr ? srna_from_ptr(&*self->ptr) : nullptr;
  if (type && (type->flag & STRUCT_RUNTIME)) {
    /* Registered classes can supply descriptors or replace methods such as keys(). Resolve the
     * descriptor without calling it. Methods inherited from Blender and plain values are safe. */
    PyObject *descriptor = _PyType_Lookup(Py_TYPE(self), name);
    if (descriptor && (Py_TYPE(descriptor)->tp_descr_get || PyCallable_Check(descriptor)) &&
        descriptor != _PyType_Lookup(angelo_exact_compiled_base(type), name))
    {
      angelo_exact_read_refuse(type);
      return nullptr;
    }
  }
  return PyObject_GenericGetAttr(reinterpret_cast<PyObject *>(self), name);
}

static PyObject *pyrna_struct_getattro(BPy_StructRNA *self, PyObject *pyname)
{
  const char *name = PyC_UnicodeAsUTF8(pyname);
  PyObject *ret;
  PropertyRNA *prop;
  FunctionRNA *func;

  /* Allow `__class__` so `isinstance(ob, cls)` can be used without raising an exception. */
  PYRNA_STRUCT_CHECK_OBJ_UNLESS(self, name && STREQ(name, "__class__"));

  if (name == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy_struct: __getattr__ must be a string");
    ret = nullptr;
  }
  else if (
      /* RNA can't start with a "_", so for __dict__ and similar we can skip using RNA lookups. */
      name[0] == '_')
  {
    /* Annoying exception, maybe we need to have different types for this... */
    if (STR_ELEM(name, "__getitem__", "__setitem__") && !RNA_struct_idprops_check(self->ptr->type))
    {
      PyErr_SetString(PyExc_AttributeError, "bpy_struct: no __getitem__ support for this type");
      ret = nullptr;
    }
    else {
      ret = pyrna_struct_getattr_generic(self, pyname);
    }
  }
  else if ((prop = RNA_struct_find_property(&self->ptr.value(), name))) {
    ret = pyrna_prop_to_py(&self->ptr.value(), prop);
  }
  /* RNA function only if callback is declared (no optional functions). */
  else if ((func = RNA_struct_find_function(self->ptr->type, name)) && RNA_function_defined(func))
  {
    ret = pyrna_func_CreatePyObject(&self->ptr.value(), func);
  }
  else if (self->ptr->type == RNA_Context) {
    bContext *C = static_cast<bContext *>(self->ptr->data);
    if (C == nullptr) {
      PyErr_Format(PyExc_AttributeError,
                   "bpy_struct: Context is 'null', cannot get \"%.200s\" from context",
                   name);
      ret = nullptr;
    }
    else {
      PointerRNA newptr;
      Vector<PointerRNA> newlb;
      PropertyRNA *newprop;
      int newindex;
      StringRef newstr;
      std::optional<int64_t> newint;
      ContextDataType newtype;

      /* An empty string is used to implement #CTX_data_dir_get,
       * without this check `getattr(context, "")` succeeds. */
      eContextResult done;
      if (name[0]) {
        done = eContextResult(CTX_data_get(
            C, name, &newptr, &newlb, &newprop, &newindex, &newstr, &newint, &newtype));
      }
      else {
        /* Fall through to built-in `getattr`. */
        done = CTX_RESULT_MEMBER_NOT_FOUND;
      }

      if (done == CTX_RESULT_OK) {
        switch (newtype) {
          case ContextDataType::Pointer:
            if (!newptr) {
              ret = Py_None;
              Py_INCREF(ret);
            }
            else {
              ret = pyrna_struct_CreatePyObject(&newptr);
            }
            break;
          case ContextDataType::String: {
            if (newstr.is_empty()) {
              ret = Py_None;
              Py_INCREF(ret);
            }
            else {
              ret = PyUnicode_FromStringAndSize(newstr.data(), newstr.size());
            }
            break;
          }
          case ContextDataType::Int64: {
            if (!newint.has_value()) {
              ret = Py_None;
              Py_INCREF(ret);
            }
            else {
              ret = PyLong_FromLong(*newint);
            }
            break;
          }
          case ContextDataType::Collection: {
            ret = PyList_New(0);
            for (PointerRNA &ptr : newlb) {
              PyList_APPEND(ret, pyrna_struct_CreatePyObject(&ptr));
            }
            break;
          }
          case ContextDataType::Property: {
            if (newprop != nullptr) {
              /* Create pointer to parent ID, and path from ID to property. */
              PointerRNA idptr;

              PointerRNA *base_ptr;
              std::optional<std::string> path_str;

              if (newptr.owner_id) {
                path_str = RNA_path_from_ID_to_property(&newptr, newprop);
                idptr = RNA_id_pointer_create(newptr.owner_id);
                base_ptr = &idptr;
              }
              else {
                path_str = RNA_path_from_ptr_to_property_index(&newptr, newprop, 0, -1);
                base_ptr = &newptr;
              }

              if (path_str) {
                ret = PyTuple_New(3);
                PyTuple_SET_ITEMS(ret,
                                  pyrna_struct_CreatePyObject(base_ptr),
                                  PyC_UnicodeFromStdStr(path_str.value()),
                                  PyLong_FromLong(newindex));
              }
              else {
                ret = Py_None;
                Py_INCREF(ret);
              }
            }
            else {
              ret = Py_None;
              Py_INCREF(ret);
            }
            break;
          }
          default:
            /* Should never happen. */
            BLI_assert_msg(0, "Invalid context type");

            PyErr_Format(PyExc_AttributeError,
                         "bpy_struct: Context type invalid %d, cannot get \"%.200s\" from context",
                         newtype,
                         name);
            ret = nullptr;
            break;
        }
      }
      else if (done == CTX_RESULT_NO_DATA) {
        ret = Py_None;
        Py_INCREF(ret);
      }
      else { /* Not found in the context. */
        /* Lookup the subclass. raise an error if it's not found. */
        ret = PyObject_GenericGetAttr(reinterpret_cast<PyObject *>(self), pyname);
      }
    }
  }
  else {
#if 0
    PyErr_Format(PyExc_AttributeError, "bpy_struct: attribute \"%.200s\" not found", name);
    ret = nullptr;
#endif
    /* Include this in case this instance is a subtype of a Python class
     * In these instances we may want to return a function or variable provided by the subtype
     *
     * Also needed to return methods when it's not a subtype.
     */

    /* The error raised here will be displayed */
    ret = pyrna_struct_getattr_generic(self, pyname);
    if (ret == nullptr) {
      /* Angelo: an attribute Blender renamed or removed also names its replacement. */
      BPY_angelo_renamed_api_attribute_error(self->ptr->type, name);
    }
  }

  return ret;
}

#if 0
static int pyrna_struct_pydict_contains(PyObject *self, PyObject *pyname)
{
  PyObject *dict = *(_PyObject_GetDictPtr((PyObject *)self));
  if (dict == nullptr) [[unlikely]] {
    return 0;
  }

  return PyDict_Contains(dict, pyname);
}
#endif

/* --------------- setattr------------------------------------------- */

#if 0
static PyObject *pyrna_struct_meta_idprop_getattro(PyObject *cls, PyObject *attr)
{
  PyObject *ret = PyType_Type.tp_getattro(cls, attr);

/* Allows:
 * >>> bpy.types.Scene.foo = BoolProperty()
 * >>> bpy.types.Scene.foo
 * <bpy_struct, BoolProperty("foo")>
 * ...rather than returning the deferred class register tuple
 * as checked by BPy_PropDeferred_CheckTypeExact()
 *
 * Disable for now,
 * this is faking internal behavior in a way that's too tricky to maintain well. */
#  if 0
  if ((ret == nullptr) /* || BPy_PropDeferred_CheckTypeExact(ret) */) {
    PyErr_Clear(); /* Clear error from tp_getattro. */
    StructRNA *srna = srna_from_self(cls, "StructRNA.__getattr__");
    if (srna) {
      PropertyRNA *prop = RNA_struct_type_find_property_no_base(srna, UString(PyUnicode_AsUTF8(attr)));
      if (prop) {
        PointerRNA tptr = RNA_pointer_create_discrete(nullptr, RNA_Property, prop);
        ret = pyrna_struct_CreatePyObject(&tptr);
      }
    }
    if (ret == nullptr) {
      PyErr_Format(PyExc_AttributeError,
                   "StructRNA.__getattr__: attribute \"%.200s\" not found",
                   PyUnicode_AsUTF8(attr));
    }
  }
#  endif

  return ret;
}
#endif

static int pyrna_struct_meta_idprop_setattro(PyObject *cls, PyObject *attr, PyObject *value)
{
  StructRNA *srna = srna_from_self(cls, "StructRNA.__setattr__");
  const bool is_deferred_prop = (value && BPy_PropDeferred_CheckTypeExact(value));
  const char *attr_str = PyUnicode_AsUTF8(attr);

  /* Angelo: a confined script redefines, removes or replaces nothing on a preferences type (the review of a121c9a,
   * M2: a redefined property loses its update, so the person's later change never reaches what it guards). */
  if (srna) {
    if (const char *refusal = BPY_angelo_guard_definition_refusal(srna)) {
      BPY_angelo_guard_raise(refusal, attr_str ? attr_str : "__setattr__");
      return -1;
    }
  }

  if (srna && !pyrna_write_check() &&
      (is_deferred_prop || RNA_struct_type_find_property_no_base(srna, UString(attr_str))))
  {
    PyErr_Format(PyExc_AttributeError,
                 "pyrna_struct_meta_idprop_setattro() "
                 "cannot set in readonly state '%.200s.%S'",
                 (reinterpret_cast<PyTypeObject *>(cls))->tp_name,
                 attr);
    return -1;
  }

  if (srna == nullptr) {
/* Allow setting on unregistered classes which can be registered later on. */
#if 0
    if (value && is_deferred_prop) {
      PyErr_Format(PyExc_AttributeError,
                   "pyrna_struct_meta_idprop_setattro() unable to get srna from class '%.200s'",
                   ((PyTypeObject *)cls)->tp_name);
      return -1;
    }
#endif
    /* srna_from_self may set an error. */
    PyErr_Clear();
    return PyType_Type.tp_setattro(cls, attr, value);
  }

  if (value) {
    /* Check if the value is a property. */
    if (is_deferred_prop) {
      const int ret = deferred_register_prop(srna, attr, value);
      if (ret == -1) {
        /* Error set. */
        return ret;
      }

      /* pass through and assign to the classes __dict__ as well
       * so when the value isn't assigned it still creates the RNA property,
       * but gets confusing from script writers POV if the assigned value can't be read back. */
    }
    else {
      /* Remove existing property if it's set or we also end up with confusion. */
      RNA_def_property_free_identifier(srna, attr_str); /* Ignore on failure. */
    }
  }
  else { /* __delattr__ */
    /* First find if this is a registered property. */
    const int ret = RNA_def_property_free_identifier(srna, attr_str);
    if (ret == -1) {
      PyErr_Format(
          PyExc_TypeError, "struct_meta_idprop.detattr(): '%s' not a dynamic property", attr_str);
      return -1;
    }
  }

  /* Fall back to standard Python's `delattr/setattr`. */
  return PyType_Type.tp_setattro(cls, attr, value);
}

static int pyrna_struct_setattro(BPy_StructRNA *self, PyObject *pyname, PyObject *value)
{
  const char *name = PyC_UnicodeAsUTF8(pyname);
  PropertyRNA *prop = nullptr;
  FunctionRNA *func = nullptr;

  PYRNA_STRUCT_CHECK_INT(self);

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), pyname)) {
    return -1;
  }
#endif /* USE_PEDANTIC_WRITE */

  if (name == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy_struct: __setattr__ must be a string");
    return -1;
  }
  if (name[0] != '_' && (prop = RNA_struct_find_property(&self->ptr.value(), name))) {
    if (!RNA_property_editable_flag(&self->ptr.value(), prop)) {
      PyErr_Format(PyExc_AttributeError,
                   "bpy_struct: attribute \"%.200s\" from \"%.200s\" is read-only",
                   RNA_property_identifier(prop),
                   RNA_struct_identifier(self->ptr->type));
      return -1;
    }
  }
  else if (name[0] != '_' && (func = RNA_struct_find_function(self->ptr->type, name)) &&
           RNA_function_defined(func))
  {
    /* Python differentiates between non-existent and read-only for values in __dict__ which covers
     * PyMethodDef and PyGetSetDef. This is only needed because RNA functions are not part of the
     * __dict__. */
    PyErr_Format(PyExc_AttributeError,
                 "bpy_struct: attribute \"%.200s\" from \"%.200s\" is read-only",
                 RNA_function_identifier(func),
                 RNA_struct_identifier(self->ptr->type));
    return -1;
  }
  else if (self->ptr->type == RNA_Context) {
    /* Code just raises correct error, context prop's can't be set,
     * unless it's a part of the py class. */
    bContext *C = static_cast<bContext *>(self->ptr->data);
    if (C == nullptr) {
      PyErr_Format(PyExc_AttributeError,
                   "bpy_struct: Context is 'null', cannot set \"%.200s\" from context",
                   name);
      return -1;
    }

    PointerRNA newptr;
    Vector<PointerRNA> newlb;
    PropertyRNA *newprop;
    int newindex;
    StringRef newstr;
    std::optional<int64_t> newint;
    ContextDataType newtype;

    const eContextResult done = eContextResult(
        CTX_data_get(C, name, &newptr, &newlb, &newprop, &newindex, &newstr, &newint, &newtype));

    if (done == CTX_RESULT_OK) {
      PyErr_Format(
          PyExc_AttributeError, "bpy_struct: Context property \"%.200s\" is read-only", name);
      return -1;
    }
  }

  /* pyrna_py_to_prop sets its own exceptions */
  if (prop) {
    if (value == nullptr) {
      PyErr_SetString(PyExc_AttributeError, "bpy_struct: del not supported");
      return -1;
    }
    return pyrna_py_to_prop(
        &self->ptr.value(), prop, nullptr, value, "bpy_struct: item.attr = val:", nullptr);
  }

  const int result = PyObject_GenericSetAttr(reinterpret_cast<PyObject *>(self), pyname, value);
  if (result == -1) {
    /* Angelo: an attribute Blender renamed or removed also names its replacement. */
    BPY_angelo_renamed_api_attribute_error(self->ptr->type, name);
    if (value != nullptr && BLI_fileops_confine_possible()) {
      BPY_angelo_guard_rna_typo_attribute_error(
          self->ptr->type, reinterpret_cast<PyObject *>(self), name);
    }
  }
  return result;
}

static PyObject *pyrna_prop_dir(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  PyObject *ret;

  /* Include this in case this instance is a subtype of a Python class
   * In these instances we may want to return a function or variable provided by the subtype. */
  ret = PyList_New(0);

  if (!BPy_PropertyRNA_CheckExact(self)) {
    pyrna_dir_members_py(ret, reinterpret_cast<PyObject *>(self));
  }

  if (RNA_property_type(self->prop) == PROP_COLLECTION) {
    if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(&self->ptr.value(),
                                                                           self->prop))
    {
      pyrna_dir_members_rna(ret, &c_ptr.value());
    }
  }

  return ret;
}

static PyObject *pyrna_prop_array_getattro(BPy_PropertyRNA *self, PyObject *pyname)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  return PyObject_GenericGetAttr(reinterpret_cast<PyObject *>(self), pyname);
}

static PyObject *pyrna_prop_collection_getattro(BPy_PropertyRNA *self, PyObject *pyname)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  const char *name = PyC_UnicodeAsUTF8(pyname);

  if (name == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy_prop_collection: __getattr__ must be a string");
    return nullptr;
  }
  if (name[0] != '_') {
    PyObject *ret;
    PropertyRNA *prop;
    FunctionRNA *func;

    if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(&self->ptr.value(),
                                                                           self->prop))
    {
      if ((prop = RNA_struct_find_property(&c_ptr.value(), name))) {
        ret = pyrna_prop_to_py(&c_ptr.value(), prop);

        return ret;
      }
      if ((func = RNA_struct_find_function(c_ptr->type, name))) {
        PyObject *self_collection = pyrna_struct_CreatePyObject(&c_ptr.value());
        ret = pyrna_func_CreatePyObject(
            &(reinterpret_cast<BPy_DummyPointerRNA *>(self_collection))->ptr.value(), func);
        Py_DECREF(self_collection);

        return ret;
      }
    }
  }

#if 0
  return PyObject_GenericGetAttr((PyObject *)self, pyname);
#else
  {
    /* Could just do this except for 1 awkward case.
     * `PyObject_GenericGetAttr((PyObject *)self, pyname);`
     * so as to support `bpy.data.libraries.load()` */

    PyObject *ret = _PyObject_GenericGetAttrWithDict(
        reinterpret_cast<PyObject *>(self), pyname, nullptr, 1);

    /* Check the '_' prefix to avoid inheriting `__call__` and similar. */
    if ((ret == nullptr) && (name[0] != '_')) {
      /* Since this is least common case, handle it last. */
      if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(&self->ptr.value(),
                                                                             self->prop))
      {
        PyObject *cls = pyrna_struct_Subtype(&c_ptr.value());
        ret = _PyObject_GenericGetAttrWithDict(cls, pyname, nullptr, 1);
        Py_DECREF(cls);

        if (ret != nullptr) {
          if (Py_TYPE(ret) == &PyMethodDescr_Type) {
            PyMethodDef *m = (reinterpret_cast<PyMethodDescrObject *>(ret))->d_method;
            /* TODO: #METH_CLASS */
            if (m->ml_flags & METH_STATIC) {
              /* Keep 'ret' as-is. */
            }
            else {
              Py_DECREF(ret);
              ret = PyCMethod_New(m, reinterpret_cast<PyObject *>(self), nullptr, nullptr);
            }
          }
        }
      }
    }

    if (ret == nullptr) {
      PyErr_Format(
          PyExc_AttributeError, "bpy_prop_collection: attribute \"%.200s\" not found", name);
    }

    return ret;
  }
#endif
}

/* --------------- setattr------------------------------------------- */
static int pyrna_prop_collection_setattro(BPy_PropertyRNA *self, PyObject *pyname, PyObject *value)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_INT(self);
  const char *name = PyC_UnicodeAsUTF8(pyname);
  PropertyRNA *prop;

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), pyname)) {
    return -1;
  }
#endif /* USE_PEDANTIC_WRITE */

  if (name == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy_prop: __setattr__ must be a string");
    return -1;
  }
  if (value == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy_prop: del not supported");
    return -1;
  }
  if (std::optional<PointerRNA> c_ptr = RNA_property_collection_type_get(&self->ptr.value(),
                                                                         self->prop))
  {
    if ((prop = RNA_struct_find_property(&c_ptr.value(), name))) {
      /* pyrna_py_to_prop sets its own exceptions. */
      return pyrna_py_to_prop(
          &c_ptr.value(), prop, nullptr, value, "BPy_PropertyRNA - Attribute (setattr):", nullptr);
    }
  }

  PyErr_Format(PyExc_AttributeError, "bpy_prop_collection: attribute \"%.200s\" not found", name);
  return -1;
}

/**
 * Odd case, we need to be able return a Python method from a #PyTypeObject.tp_getset.
 */
PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_idprop_add_doc,
    ".. method:: add()\n"
    "\n"
    "   This is a function to add a new item to a collection.\n"
    "\n"
    "   :return: A newly created item.\n"
    "   :rtype: Any\n");
static PyObject *pyrna_prop_collection_idprop_add(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }
  PointerRNA r_ptr;

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return nullptr;
  }
#endif /* USE_PEDANTIC_WRITE */

  RNA_property_collection_add(&self->ptr.value(), self->prop, &r_ptr);
  if (!r_ptr) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_prop_collection.add(): not supported for this collection");
    return nullptr;
  }

  return pyrna_struct_CreatePyObject(&r_ptr);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_idprop_remove_doc,
    ".. method:: remove(index)\n"
    "\n"
    "   This is a function to remove an item from a collection.\n"
    "\n"
    "   :param index: Index of the item to be removed.\n"
    "   :type index: int\n");
static PyObject *pyrna_prop_collection_idprop_remove(BPy_PropertyRNA *self, PyObject *value)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }
  const int key = PyLong_AsLong(value);
  PYRNA_PROP_CHECK_OBJ(self);

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return nullptr;
  }
#endif /* USE_PEDANTIC_WRITE */

  if (key == -1 && PyErr_Occurred()) {
    PyErr_SetString(PyExc_TypeError, "bpy_prop_collection.remove(): expected one int argument");
    return nullptr;
  }

  if (!RNA_property_collection_remove(&self->ptr.value(), self->prop, key)) {
    PyErr_SetString(PyExc_TypeError,
                    "bpy_prop_collection.remove() not supported for this collection");
    return nullptr;
  }

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_idprop_clear_doc,
    ".. method:: clear()\n"
    "\n"
    "   This is a function to remove all items from a collection.\n");
static PyObject *pyrna_prop_collection_idprop_clear(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }
#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return nullptr;
  }
#endif /* USE_PEDANTIC_WRITE */

  RNA_property_collection_clear(&self->ptr.value(), self->prop);

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_idprop_move_doc,
    ".. method:: move(src_index, dst_index)\n"
    "\n"
    "   This is a function to move an item in a collection.\n"
    "\n"
    "   :param src_index: Source item index.\n"
    "   :type src_index: int\n"
    "   :param dst_index: Destination item index.\n"
    "   :type dst_index: int\n");
static PyObject *pyrna_prop_collection_idprop_move(BPy_PropertyRNA *self, PyObject *args)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }
  int src_index = 0, dst_index = 0;

#ifdef USE_PEDANTIC_WRITE
  if (rna_disallow_writes && rna_id_write_error(&self->ptr.value(), nullptr)) {
    return nullptr;
  }
#endif /* USE_PEDANTIC_WRITE */

  if (!PyArg_ParseTuple(args,
                        "i" /* `src_index` */
                        "i" /* `dst_index` */
                        ":move",
                        &src_index,
                        &dst_index))
  {
    PyErr_SetString(PyExc_TypeError, "bpy_prop_collection.move(): expected two ints as arguments");
    return nullptr;
  }
  PYRNA_PROP_CHECK_OBJ(self);

  eRNAStatus status = RNA_property_collection_move(
      &self->ptr.value(), self->prop, src_index, dst_index);
  if (!pyrna_status_ok_or_error(status, "bpy_prop_collection.move")) {
    return nullptr;
  }

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_get_id_data_doc,
    "The :class:`bpy.types.ID` object this data-block is from or None, "
    "(not available for all data types) (readonly)\n"
    "\n"
    ":type: :class:`bpy.types.ID`\n");
static PyObject *pyrna_struct_get_id_data(BPy_DummyPointerRNA *self, void * /*closure*/)
{
  /* Used for struct and pointer since both have a ptr. */
  if (BPy_StructRNA_Check(reinterpret_cast<PyObject *>(self))) {
    PYRNA_STRUCT_CHECK_OBJ(reinterpret_cast<BPy_StructRNA *>(self));
  }
  else {
    PYRNA_PROP_CHECK_OBJ(reinterpret_cast<BPy_PropertyRNA *>(self));
  }
  if (self->ptr->owner_id) {
    PointerRNA id_ptr = RNA_id_pointer_create(id_cast<ID *>(self->ptr->owner_id));
    return pyrna_struct_CreatePyObject(&id_ptr);
  }

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_get_data_doc,
    "The data this property is using, (readonly)\n"
    "\n"
    ":type: :class:`bpy.types.bpy_struct`\n");
static PyObject *pyrna_struct_get_data(BPy_PropertyRNA *self, void * /*closure*/)
{
  PYRNA_PROP_CHECK_OBJ(self);
  return pyrna_struct_CreatePyObject(&self->ptr.value());
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_get_rna_type_doc,
    "The property type for introspection.\n"
    "\n"
    ":type: :class:`bpy.types.Property`\n");
static PyObject *pyrna_struct_get_rna_type(BPy_PropertyRNA *self, void * /*closure*/)
{
  PYRNA_PROP_CHECK_OBJ(self);
  PointerRNA tptr = RNA_pointer_create_discrete(nullptr, RNA_Property, self->prop);
  return pyrna_struct_Subtype(&tptr);
}

/*****************************************************************************/
/* Python attributes get/set structure:                                      */
/*****************************************************************************/

static PyGetSetDef pyrna_prop_getseters[] = {
    {"id_data",
     reinterpret_cast<getter>(pyrna_struct_get_id_data),
     static_cast<setter>(nullptr),
     pyrna_struct_get_id_data_doc,
     nullptr},
    {"data",
     reinterpret_cast<getter>(pyrna_struct_get_data),
     static_cast<setter>(nullptr),
     pyrna_struct_get_data_doc,
     nullptr},
    {"rna_type",
     reinterpret_cast<getter>(pyrna_struct_get_rna_type),
     static_cast<setter>(nullptr),
     pyrna_struct_get_rna_type_doc,
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr} /* Sentinel */
};

static PyGetSetDef pyrna_struct_getseters[] = {
    {"id_data",
     reinterpret_cast<getter>(pyrna_struct_get_id_data),
     static_cast<setter>(nullptr),
     pyrna_struct_get_id_data_doc,
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr} /* Sentinel */
};

static PyObject *pyrna_func_doc_get(BPy_FunctionRNA *self, void *closure);

static PyGetSetDef pyrna_func_getseters[] = {
    {"__doc__",
     reinterpret_cast<getter>(pyrna_func_doc_get),
     static_cast<setter>(nullptr),
     nullptr,
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr} /* Sentinel */
};

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_keys_doc,
    ".. method:: keys()\n"
    "\n"
    "   Return the identifiers of collection members\n"
    "   (matching Python's dict.keys() functionality).\n"
    "\n"
    "   :return: the identifiers for each member of this collection.\n"
    "   :rtype: list[str]\n");
static PyObject *pyrna_prop_collection_keys(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  PyObject *ret = PyList_New(0);

  BPy_NamePropAsPyObject_Cache nameprop_cache = {nullptr};
  RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
    if (!angelo_rna_name_read_allowed(itemptr.type)) {
      Py_CLEAR(ret);
      break;
    }
    if (PyObject *name_py = pyrna_struct_get_nameprop_as_pyobject(&itemptr, nameprop_cache)) {
      PyList_APPEND(ret, name_py);
    }
  }
  RNA_PROP_END;

  return ret;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_items_doc,
    ".. method:: items()\n"
    "\n"
    "   Return the identifiers of collection members\n"
    "   (matching Python's dict.items() functionality).\n"
    "\n"
    "   :return: (key, value) pairs for each member of this collection.\n"
    "   :rtype: list[tuple[str, :class:`bpy.types.bpy_struct`]]\n");
static PyObject *pyrna_prop_collection_items(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  PyObject *ret = PyList_New(0);
  int i = 0;

  BPy_NamePropAsPyObject_Cache nameprop_cache = {nullptr};
  RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
    if (!itemptr) [[unlikely]] {
      continue;
    }
    if (!angelo_rna_name_read_allowed(itemptr.type)) {
      Py_CLEAR(ret);
      break;
    }
    PyObject *name_py = pyrna_struct_get_nameprop_as_pyobject(&itemptr, nameprop_cache);
    PyObject *value = pyrna_struct_CreatePyObject(&itemptr);
    if (!value) {
      Py_XDECREF(name_py);
      Py_CLEAR(ret);
      break;
    }
    /* Add to Python list. */
    PyObject *item = PyTuple_New(2);
    /* Strange to use an index `i` when `name_py` is null, better than excluding it's value.
     * In practice this should not happen. */
    PyTuple_SET_ITEM(item, 0, name_py ? name_py : PyLong_FromLong(i));
    PyTuple_SET_ITEM(item, 1, value);

    PyList_APPEND(ret, item);

    i++;
  }
  RNA_PROP_END;

  return ret;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_values_doc,
    ".. method:: values()\n"
    "\n"
    "   Return the values of collection\n"
    "   (matching Python's dict.values() functionality).\n"
    "\n"
    "   :return: The members of this collection.\n"
    "   :rtype: list[:class:`bpy.types.bpy_struct` | None]\n");
static PyObject *pyrna_prop_collection_values(BPy_PropertyRNA *self)
{
  /* Angelo: the owner may have been freed. */
  PYRNA_PROP_CHECK_OBJ(self);
  /* Re-use slice. */
  return pyrna_prop_collection_subscript_slice(self, 0, PY_SSIZE_T_MAX);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_get_doc,
    ".. method:: get(key, default=None, /)\n"
    "\n"
    "   Returns the value of the custom property assigned to key or default\n"
    "   when not found (matches Python's dictionary function of the same name).\n"
    "\n"
    "   :param key: The key associated with the custom property.\n"
    "   :type key: str\n"
    "   :param default: Optional argument for the value to return if\n"
    "      *key* is not found.\n"
    "   :type default: Any\n"
    "   :return: Custom property value or default.\n"
    "   :rtype: Any\n"
    "\n" BPY_DOC_ID_PROP_TYPE_NOTE);
static PyObject *pyrna_struct_get(BPy_StructRNA *self, PyObject *args)
{
  IDProperty *group, *idprop;

  const char *key;
  PyObject *def = Py_None;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `key` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":get",
                        &key,
                        &def))
  {
    return nullptr;
  }

  /* Mostly copied from BPy_IDGroup_Map_GetItem. */
  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "this type doesn't support IDProperties");
    return nullptr;
  }

  group = RNA_struct_idprops(&self->ptr.value(), false);
  if (group) {
    idprop = IDP_GetPropertyFromGroup(group, key);

    if (idprop) {
      return BPy_IDGroup_WrapData(self->ptr->owner_id, idprop, group);
    }
  }

  return Py_NewRef(def);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_pop_doc,
    ".. method:: pop(key, default=None, /)\n"
    "\n"
    "   Remove and return the value of the custom property assigned to key or default\n"
    "   when not found (matches Python's dictionary function of the same name).\n"
    "\n"
    "   :param key: The key associated with the custom property.\n"
    "   :type key: str\n"
    "   :param default: Optional argument for the value to return if\n"
    "      *key* is not found.\n"
    "   :type default: Any\n"
    "   :return: Custom property value or default.\n"
    "   :rtype: Any\n"
    "\n" BPY_DOC_ID_PROP_TYPE_NOTE);
static PyObject *pyrna_struct_pop(BPy_StructRNA *self, PyObject *args)
{
  IDProperty *group, *idprop;

  const char *key;
  PyObject *def = nullptr;

  PYRNA_STRUCT_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "s" /* `key` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":pop",
                        &key,
                        &def))
  {
    return nullptr;
  }
  /* Angelo: nor through this (a confined script's preference reset: the review of 93ef5b1, M1). */
  if (angelo_write_refused(&self->ptr.value(), key)) {
    return nullptr;
  }

  /* Mostly copied from BPy_IDGroup_Map_GetItem. */
  if (RNA_struct_idprops_check(self->ptr->type) == 0) {
    PyErr_SetString(PyExc_TypeError, "this type doesn't support IDProperties");
    return nullptr;
  }

  group = RNA_struct_idprops(&self->ptr.value(), false);
  if (group) {
    idprop = IDP_GetPropertyFromGroup(group, key);

    if (idprop) {
      /* Don't use #BPy_IDGroup_WrapData as the id-property is being removed from the ID. */
      PyObject *ret = BPy_IDGroup_MapDataToPy(idprop);
      /* Internal error. */
      if (ret == nullptr) [[unlikely]] {
        return nullptr;
      }
      /* Angelo: like #IDPropertyGroup.pop (idprop_py_api.cc). */
      BPy_IDProperty_tag_relations_if_holds_id(idprop);
      IDP_FreeFromGroup(group, idprop);
      return ret;
    }
  }

  if (def == nullptr) {
    PyErr_SetString(PyExc_KeyError, "key not found");
    return nullptr;
  }
  return Py_NewRef(def);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_struct_as_pointer_doc,
    ".. method:: as_pointer()\n"
    "\n"
    "   Returns the memory address which holds a pointer to Blender's internal data\n"
    "\n"
    "   :return: int (memory address).\n"
    "   :rtype: int\n"
    "\n"
    "   .. note:: This is intended only for advanced script writers who need to\n"
    "      pass blender data to their own C/Python modules.\n");
static PyObject *pyrna_struct_as_pointer(BPy_StructRNA *self)
{
  return PyLong_FromVoidPtr(self->ptr->data);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_get_doc,
    ".. method:: get(key, default=None)\n"
    "\n"
    "   Returns the value of the item assigned to key or default when not found\n"
    "   (matches Python's dictionary function of the same name).\n"
    "\n"
    "   :param key: The identifier for the collection member.\n"
    "\n"
    "      For ``bpy.data`` collections a ``(name, library)`` tuple can also be used.\n"
    "      *library* is the library filepath or ``None`` for data in the current file.\n"
    "   :type key: str | tuple[str, str | None]\n"
    "   :param default: Optional argument for the value to return if\n"
    "      *key* is not found.\n"
    "   :type default: Any\n"
    "   :return: The collection member or default.\n"
    "   :rtype: :class:`bpy_struct`\n");
static PyObject *pyrna_prop_collection_get(BPy_PropertyRNA *self, PyObject *args)
{
  PointerRNA newptr;

  PyObject *key_ob;
  PyObject *def = Py_None;

  PYRNA_PROP_CHECK_OBJ(self);

  if (!PyArg_ParseTuple(args,
                        "O" /* `key` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":get",
                        &key_ob,
                        &def))
  {
    return nullptr;
  }

  if (PyUnicode_Check(key_ob)) {
    const char *key = PyUnicode_AsUTF8(key_ob);

    if (key && angelo_rna_read_guard_active() &&
        !RNA_property_collection_lookup_string_has_fn(self->prop))
    {
      PyObject *result = nullptr;
      if (pyrna_prop_collection_lookup_name(self, key, &result) != 0) {
        return result;
      }
    }
    else if (RNA_property_collection_lookup_string(&self->ptr.value(), self->prop, key, &newptr)) {
      return pyrna_struct_CreatePyObject(&newptr);
    }
    if (pyrna_prop_collection_string_subscript_supported_or_error(self,
                                                                  "bpy_prop_collection.get") == -1)
    {
      return nullptr;
    }
  }
  else if (PyTuple_Check(key_ob)) {
    PyObject *ret = pyrna_prop_collection_subscript_str_lib_pair(
        self, key_ob, "bpy_prop_collection.get((id, lib))", false);
    if (ret) {
      return ret;
    }
  }
  else {
    PyErr_Format(PyExc_KeyError,
                 "bpy_prop_collection.get(key, ...): key must be a string or tuple, not %.200s",
                 Py_TYPE(key_ob)->tp_name);
  }

  return Py_NewRef(def);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_find_doc,
    ".. method:: find(key)\n"
    "\n"
    "   Returns the index of a key in a collection or -1 when not found\n"
    "   (matches Python's string find function of the same name).\n"
    "\n"
    "   :param key: The identifier for the collection member.\n"
    "   :type key: str\n"
    "   :return: index of the key.\n"
    "   :rtype: int\n");
static PyObject *pyrna_prop_collection_find(BPy_PropertyRNA *self, PyObject *key_ob)
{
  Py_ssize_t key_len_ssize;
  const char *key = PyUnicode_AsUTF8AndSize(key_ob, &key_len_ssize);
  const int key_len = int(key_len_ssize); /* Compare with same type. */

  char name[256], *name_ptr;
  int name_len;
  int i = 0;
  int index = -1;
  bool allowed = true;

  PYRNA_PROP_CHECK_OBJ(self);

  RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
    if (!angelo_rna_name_read_allowed(itemptr.type)) {
      allowed = false;
      break;
    }
    name_ptr = RNA_struct_name_get_alloc(&itemptr, name, sizeof(name), &name_len);

    if (name_ptr) {
      const bool found = (key_len == name_len) && (memcmp(name_ptr, key, key_len) == 0);
      if (name != name_ptr) {
        MEM_delete(name_ptr);
      }
      if (found) {
        index = i;
        break;
      }
    }

    i++;
  }
  RNA_PROP_END;

  return allowed ? PyLong_FromLong(index) : nullptr;
}

static bool foreach_attr_type(BPy_PropertyRNA *self,
                              const char *attr,
                              /* Values to assign. */
                              RawPropertyType *r_raw_type,
                              int *r_attr_tot,
                              bool *r_attr_signed,
                              bool *r_is_empty)
{
  PropertyRNA *prop;
  bool attr_ok = true;
  *r_raw_type = PROP_RAW_UNSET;
  *r_attr_tot = 0;
  *r_attr_signed = false;
  *r_is_empty = true;

  if (angelo_rna_read_guard_active()) {
    /* The raw reader uses the item declaration when it can, and the refined item otherwise. */
    StructRNA *type = RNA_property_pointer_type(&self->ptr.value(), self->prop);
    PropertyRNA *declared = RNA_struct_type_find_property(type, attr);
    if (declared && !angelo_exact_property_read_allowed(type, declared)) {
      return false;
    }
    if (!declared || (RNA_property_flag(declared) & PROP_DYNAMIC)) {
      RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
        PropertyRNA *item = RNA_struct_find_property(&itemptr, attr);
        if (item && !angelo_exact_property_read_allowed(itemptr.type, item)) {
          attr_ok = false;
          break;
        }
      }
      RNA_PROP_END;
      if (!attr_ok) {
        return false;
      }
    }
  }

  /* NOTE: this is fail with zero length lists, so don't let this get called in that case. */
  RNA_PROP_BEGIN (&self->ptr.value(), itemptr, self->prop) {
    prop = RNA_struct_find_property(&itemptr, attr);
    if (prop) {
      if (!angelo_exact_property_read_allowed(itemptr.type, prop)) {
        attr_ok = false;
        break;
      }
      *r_raw_type = RNA_property_raw_type(prop);
      *r_attr_tot = RNA_property_array_length(&itemptr, prop);
      *r_attr_signed = (RNA_property_subtype(prop) != PROP_UNSIGNED);
    }
    else {
      attr_ok = false;
    }
    *r_is_empty = false;
    break;
  }
  RNA_PROP_END;

  return attr_ok;
}

/* pyrna_prop_collection_foreach_get/set both use this. */
static int foreach_parse_args(BPy_PropertyRNA *self,
                              PyObject *args,
                              const char *function_name,

                              /* Values to assign. */
                              const char **r_attr,
                              PyObject **r_seq,
                              int *r_tot,
                              size_t *r_size,
                              RawPropertyType *r_raw_type,
                              int *r_attr_tot,
                              bool *r_attr_signed)
{
  *r_size = *r_attr_tot = 0;
  *r_attr_signed = false;
  *r_raw_type = PROP_RAW_UNSET;

  if (!PyArg_ParseTuple(args,
                        "s" /* `attr` */
                        "O" /* `seq` */
                        ":foreach_get/set",
                        r_attr,
                        r_seq))
  {
    return -1;
  }

  if (!PySequence_Check(*r_seq) && PyObject_CheckBuffer(*r_seq)) {
    PyErr_Format(PyExc_TypeError,
                 "%s(..) expected second argument to be a sequence or buffer, not a %.200s",
                 function_name,
                 Py_TYPE(*r_seq)->tp_name);
    return -1;
  }

  /* TODO: buffer may not be a sequence! array.array() is though. */
  *r_tot = PySequence_Size(*r_seq);
  PYRNA_PROP_CHECK_INT(self);
  if (*r_tot < 0) {
    return -1;
  }

  if (*r_tot > 0) {
#if 0
    /* Avoid a full collection count when all that's needed is to check it's empty. */
    int array_tot;

    if (RNA_property_type(self->prop) == PROP_COLLECTION) {
      array_tot = RNA_property_collection_length(&self->ptr.value(), self->prop);
    }
    else {
      array_tot = RNA_property_array_length(&self->ptr.value(), self->prop);
    }
    if (array_tot == 0) {
      PyErr_Format(PyExc_TypeError,
                   "%s(..) sequence length mismatch given %d, needed 0",
                   function_name,
                   *r_tot);
      return -1;
    }
#endif

    bool is_empty = false; /* `array_tot == 0`. */
    if (!foreach_attr_type(self, *r_attr, r_raw_type, r_attr_tot, r_attr_signed, &is_empty)) {
      if (!PyErr_Occurred()) {
        PyErr_Format(PyExc_AttributeError,
                     "%s(..) '%.200s.%200s[...]' elements have no attribute '%.200s'",
                     function_name,
                     RNA_struct_identifier(self->ptr->type),
                     RNA_property_identifier(self->prop),
                     *r_attr);
      }
      return -1;
    }

    if (is_empty) {
      PyErr_Format(PyExc_TypeError,
                   "%s(..) sequence length mismatch given %d, needed 0",
                   function_name,
                   *r_tot);
      return -1;
    }

    *r_size = RNA_raw_type_sizeof(*r_raw_type);

#if 0
    /* This size check does not work as the size check is based on the size of the
     * first element and elements in the collection/array can have different sizes
     * (i.e. for mixed quad/triangle meshes). See for example issue #111117. */

    if ((*r_attr_tot) < 1) {
      *r_attr_tot = 1;
    }

    const int target_tot = array_tot * (*r_attr_tot);

    /* rna_access.cc - rna_raw_access(...) uses this same method. */
    if (target_tot != (*r_tot)) {
      PyErr_Format(PyExc_TypeError,
                   "%s(..) sequence length mismatch given %d, needed %d",
                   function_name,
                   *r_tot,
                   target_tot);
      return -1;
    }
#endif
  }

  /* Check 'r_attr_tot' otherwise we don't know if any values were set.
   * This isn't ideal because it means running on an empty list may
   * fail silently when it's not compatible. */
  if (*r_size == 0 && *r_attr_tot != 0) {
    PyErr_Format(
        PyExc_AttributeError, "%s(..): attribute does not support foreach method", function_name);
    return -1;
  }
  return 0;
}

static bool foreach_compat_buffer(RawPropertyType raw_type, int attr_signed, const char *format)
{
  const char f = format ? *format : 'B'; /* B is assumed when not set */

  switch (raw_type) {
    case PROP_RAW_INT8:
      if (attr_signed) {
        return (f == 'b') ? true : false;
      }
      else {
        return (f == 'B') ? true : false;
      }
    case PROP_RAW_CHAR:
    case PROP_RAW_UINT8:
      return (f == 'B') ? true : false;
    case PROP_RAW_SHORT:
      if (attr_signed) {
        return (f == 'h') ? true : false;
      }
      else {
        return (f == 'H') ? true : false;
      }
    case PROP_RAW_UINT16:
      return (f == 'H') ? true : false;
    case PROP_RAW_INT:
      if (attr_signed) {
        return (f == 'i') ? true : false;
      }
      else {
        return (f == 'I') ? true : false;
      }
    case PROP_RAW_BOOLEAN:
      return (f == '?') ? true : false;
    case PROP_RAW_FLOAT:
      return (f == 'f') ? true : false;
    case PROP_RAW_DOUBLE:
      return (f == 'd') ? true : false;
    case PROP_RAW_INT64:
      if (attr_signed) {
        return (f == 'q') ? true : false;
      }
      else {
        return (f == 'Q') ? true : false;
      }
    case PROP_RAW_UINT64:
      return (f == 'Q') ? true : false;
    case PROP_RAW_UNSET:
      return false;
  }

  return false;
}

static PyObject *foreach_getset(BPy_PropertyRNA *self, PyObject *args, int set)
{
  BPyRNA_ConversionGuard guard(self->ptr.value(), self->prop);
  PyObject *item = nullptr;
  int i = 0, ok = 0;
  bool buffer_is_compat;
  void *array = nullptr;

  /* Get/set both take the same args currently. */
  const char *attr;
  PyObject *seq;
  int tot, attr_tot;
  size_t size;
  bool attr_signed;
  RawPropertyType raw_type;

  if (foreach_parse_args(self,
                         args,
                         set ? "foreach_set" : "foreach_get",
                         &attr,
                         &seq,
                         &tot,
                         &size,
                         &raw_type,
                         &attr_tot,
                         &attr_signed) == -1)
  {
    return nullptr;
  }

  if (tot == 0) {
    Py_RETURN_NONE;
  }

  if (set) { /* Get the array from python. */
    buffer_is_compat = false;
    if (PyObject_CheckBuffer(seq)) {
      Py_buffer buf;
      if (PyObject_GetBuffer(seq, &buf, PyBUF_ND | PyBUF_FORMAT) == -1) {
        /* Request failed. A `PyExc_BufferError` will have been raised,
         * so clear it to silently fall back to accessing as a sequence. */
        PyErr_Clear();
      }
      else {
        /* Check if the buffer matches. */

        buffer_is_compat = foreach_compat_buffer(raw_type, attr_signed, buf.format);

        if (!guard.check()) {
          PyBuffer_Release(&buf);
          return nullptr;
        }
        if (buffer_is_compat) {
          if (BLI_fileops_confine_possible() &&
              BPY_angelo_guard_rna_collection_raw_set_refused(
                  &self->ptr.value(), self->prop, attr, buf.buf, int(raw_type), tot))
          {
            PyBuffer_Release(&buf);
            return nullptr;
          }
          ok = RNA_property_collection_raw_set(
              nullptr, &self->ptr.value(), self->prop, attr, buf.buf, raw_type, tot);
        }

        PyBuffer_Release(&buf);
      }
    }

    /* Could not use the buffer, fall back to sequence. */
    if (!buffer_is_compat) {
      array = PyMem_Malloc(size * tot);

      for (; i < tot; i++) {
        item = PySequence_GetItem(seq, i);
        if (!item) {
          break;
        }
        switch (raw_type) {
          case PROP_RAW_CHAR:
            (static_cast<char *>(array))[i] = char(PyC_Long_AsU8(item));
            break;
          case PROP_RAW_INT8:
            (static_cast<int8_t *>(array))[i] = PyC_Long_AsI8(item);
            break;
          case PROP_RAW_UINT8:
            (static_cast<uint8_t *>(array))[i] = PyC_Long_AsU8(item);
            break;
          case PROP_RAW_SHORT:
            (static_cast<short *>(array))[i] = short(PyC_Long_AsI16(item));
            break;
          case PROP_RAW_UINT16:
            (static_cast<uint16_t *>(array))[i] = PyC_Long_AsU16(item);
            break;
          case PROP_RAW_INT:
            (static_cast<int *>(array))[i] = int(PyC_Long_AsI32(item));
            break;
          case PROP_RAW_BOOLEAN:
            (static_cast<bool *>(array))[i] = bool(PyC_Long_AsBool(item));
            break;
          case PROP_RAW_FLOAT:
            (static_cast<float *>(array))[i] = float(PyFloat_AsDouble(item));
            break;
          case PROP_RAW_DOUBLE:
            (static_cast<double *>(array))[i] = PyFloat_AsDouble(item);
            break;
          case PROP_RAW_INT64:
            (static_cast<int64_t *>(array))[i] = PyC_Long_AsI64(item);
            break;
          case PROP_RAW_UINT64:
            (static_cast<uint64_t *>(array))[i] = PyC_Long_AsU64(item);
            break;
          case PROP_RAW_UNSET:
            /* Should never happen. */
            BLI_assert_msg(0, "Invalid array type - set");
            break;
        }

        Py_DECREF(item);
        if (PyErr_Occurred()) {
          break;
        }
      }

      if (guard.check() && !PyErr_Occurred()) {
        if (BLI_fileops_confine_possible() &&
            BPY_angelo_guard_rna_collection_raw_set_refused(
                &self->ptr.value(), self->prop, attr, array, int(raw_type), tot))
        {
          PyMem_Free(array);
          return nullptr;
        }
        ok = RNA_property_collection_raw_set(
            nullptr, &self->ptr.value(), self->prop, attr, array, raw_type, tot);
      }
    }
  }
  else {
    buffer_is_compat = false;
    if (PyObject_CheckBuffer(seq)) {
      Py_buffer buf;
      /* Writable, the buffer is filled in below. */
      if (PyObject_GetBuffer(seq, &buf, PyBUF_ND | PyBUF_FORMAT | PyBUF_WRITABLE) == -1) {
        /* Request failed. A `PyExc_BufferError` will have been raised,
         * so clear it to silently fall back to accessing as a sequence. */
        PyErr_Clear();
      }
      else {
        /* Check if the buffer matches. */

        buffer_is_compat = foreach_compat_buffer(raw_type, attr_signed, buf.format);

        if (!guard.check()) {
          PyBuffer_Release(&buf);
          return nullptr;
        }
        if (buffer_is_compat) {
          ok = RNA_property_collection_raw_get(
              nullptr, &self->ptr.value(), self->prop, attr, buf.buf, raw_type, tot);
        }

        PyBuffer_Release(&buf);
      }
    }

    /* Could not use the buffer, fall back to sequence. */
    if (!buffer_is_compat) {
      array = PyMem_Malloc(size * tot);

      if (!guard.check()) {
        PyMem_Free(array);
        return nullptr;
      }
      ok = RNA_property_collection_raw_get(
          nullptr, &self->ptr.value(), self->prop, attr, array, raw_type, tot);

      if (!ok) {
        /* Skip the loop. */
        i = tot;
      }

      for (; i < tot; i++) {

        switch (raw_type) {
          case PROP_RAW_CHAR:
            item = PyLong_FromLong(long((static_cast<char *>(array))[i]));
            break;
          case PROP_RAW_INT8:
            item = PyLong_FromLong(long((static_cast<int8_t *>(array))[i]));
            break;
          case PROP_RAW_UINT8:
            item = PyLong_FromLong(long((static_cast<uint8_t *>(array))[i]));
            break;
          case PROP_RAW_SHORT:
            item = PyLong_FromLong(long((static_cast<short *>(array))[i]));
            break;
          case PROP_RAW_UINT16:
            item = PyLong_FromLong(long((static_cast<uint16_t *>(array))[i]));
            break;
          case PROP_RAW_INT:
            item = PyLong_FromLong(long((static_cast<int *>(array))[i]));
            break;
          case PROP_RAW_FLOAT:
            item = PyFloat_FromDouble(double((static_cast<float *>(array))[i]));
            break;
          case PROP_RAW_DOUBLE:
            item = PyFloat_FromDouble((static_cast<double *>(array))[i]);
            break;
          case PROP_RAW_BOOLEAN:
            item = PyBool_FromLong(long((static_cast<bool *>(array))[i]));
            break;
          case PROP_RAW_INT64:
            item = PyLong_FromLongLong((static_cast<int64_t *>(array))[i]);
            break;
          case PROP_RAW_UINT64:
            item = PyLong_FromUnsignedLongLong((static_cast<uint64_t *>(array))[i]);
            break;
          default: /* PROP_RAW_UNSET */
            /* Should never happen. */
            BLI_assert_msg(0, "Invalid array type - get");
            item = Py_None;
            Py_INCREF(item);
            break;
        }

        PySequence_SetItem(seq, i, item);
        Py_DECREF(item);
      }
    }
  }

  if (array) {
    PyMem_Free(array);
  }

  if (!guard.check()) {
    return nullptr;
  }
  if (PyErr_Occurred()) {
    /* Maybe we could make our own error. */
    PyErr_Print();
    PyErr_SetString(PyExc_TypeError, "couldn't access the py sequence");
    return nullptr;
  }
  if (!ok) {
    PyErr_SetString(PyExc_RuntimeError, "internal error setting the array");
    return nullptr;
  }

  if (set) {
    RNA_property_update(BPY_context_get(), &self->ptr.value(), self->prop);
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_foreach_get_doc,
    ".. method:: foreach_get(attr, seq)\n"
    "\n"
    "   Fast access to a basic-type attribute within a collection.\n"
    "\n"
    "   :param attr: Name of the item attribute to read (for example ``co``, ``normal`` or\n"
    "      ``select``). The attribute must be a basic type (bool, int or float).\n"
    "\n"
    "      For geometry attribute types, see :attr:`Attribute.data_type`.\n"
    "   :type attr: str\n"
    "   :param seq: Writable sequence or buffer receiving flattened values.\n"
    "      For array attributes, the length must be ``len(collection) * array_length``.\n"
    "   :type seq: MutableSequence[bool | int | float] | Buffer\n");
static PyObject *pyrna_prop_collection_foreach_get(BPy_PropertyRNA *self, PyObject *args)
{
  PYRNA_PROP_CHECK_OBJ(self);

  return foreach_getset(self, args, 0);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_collection_foreach_set_doc,
    ".. method:: foreach_set(attr, seq)\n"
    "\n"
    "   Fast access to a basic-type attribute within a collection.\n"
    "\n"
    "   :param attr: Name of the item attribute to write (for example ``co`` or\n"
    "      ``select``). The attribute must be a basic type (bool, int or float).\n"
    "\n"
    "      For geometry attribute types, see :attr:`Attribute.data_type`.\n"
    "   :type attr: str\n"
    "   :param seq: Sequence or buffer containing flattened values.\n"
    "      For array attributes, the length must be ``len(collection) * array_length``.\n"
    "   :type seq: Sequence[bool | int | float] | Buffer\n");
static PyObject *pyrna_prop_collection_foreach_set(BPy_PropertyRNA *self, PyObject *args)
{
  PYRNA_PROP_CHECK_OBJ(self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }

  return foreach_getset(self, args, 1);
}

static PyObject *pyprop_array_foreach_getset(BPy_PropertyArrayRNA *self,
                                             PyObject *args,
                                             const bool do_set)
{
  BPyRNA_ConversionGuard guard(self->ptr.value(), self->prop);
  PyObject *item = nullptr;
  Py_ssize_t i, seq_size, size;
  void *array = nullptr;
  const PropertyType prop_type = RNA_property_type(self->prop);

  /* Get/set both take the same args currently. */
  PyObject *seq;

  if (!ELEM(prop_type, PROP_INT, PROP_FLOAT)) {
    PyErr_SetString(PyExc_TypeError, "foreach_get/set available only for int and float");
    return nullptr;
  }

  if (!PyArg_ParseTuple(args,
                        "O" /* `seq` */
                        ":foreach_get/set",
                        &seq))
  {
    return nullptr;
  }

  if (!PySequence_Check(seq) && PyObject_CheckBuffer(seq)) {
    PyErr_Format(
        PyExc_TypeError,
        "foreach_get/set expected second argument to be a sequence or buffer, not a %.200s",
        Py_TYPE(seq)->tp_name);
    return nullptr;
  }

  /* NOTE: in this case it's important to use the flat-array size and *not* the result of
   * `len()`, which uses #pyrna_prop_array_length, see !116457 for details. */
  size = RNA_property_array_length(&self->ptr.value(), self->prop);
  seq_size = PySequence_Size(seq);
  if (!guard.check()) {
    return nullptr;
  }

  if (size != seq_size) {
    PyErr_Format(PyExc_TypeError, "expected sequence size %d, got %d", size, seq_size);
    return nullptr;
  }

  Py_buffer buf;
  /* Writable when reading into the buffer, `do_set` only reads from it. */
  if (PyObject_GetBuffer(seq, &buf, PyBUF_ND | PyBUF_FORMAT | (do_set ? 0 : PyBUF_WRITABLE)) == -1)
  {
    PyErr_Clear();
    if (!guard.check()) {
      return nullptr;
    }

    switch (prop_type) {
      case PROP_INT:
        array = PyMem_Malloc(sizeof(int) * size);
        if (do_set) {
          for (i = 0; i < size; i++) {
            item = PySequence_GetItem(seq, i);
            if (!item) {
              break;
            }
            (static_cast<int *>(array))[i] = int(PyLong_AsLong(item));
            Py_DECREF(item);
            if (PyErr_Occurred()) {
              break;
            }
          }

          if (guard.check() && !PyErr_Occurred()) {
            if (BLI_fileops_confine_possible() &&
                BPY_angelo_guard_rna_int_array_refused(
                    &self->ptr.value(), self->prop, static_cast<const int *>(array), int(size), true))
            {
              PyMem_Free(array);
              return nullptr;
            }
            RNA_property_int_set_array(
                &self->ptr.value(), self->prop, static_cast<const int *>(array));
          }
        }
        else {
          RNA_property_int_get_array(&self->ptr.value(), self->prop, static_cast<int *>(array));

          for (i = 0; i < size; i++) {
            item = PyLong_FromLong(long((static_cast<int *>(array))[i]));
            PySequence_SetItem(seq, i, item);
            Py_DECREF(item);
          }
        }

        break;
      case PROP_FLOAT:
        array = PyMem_Malloc(sizeof(float) * size);
        if (do_set) {
          for (i = 0; i < size; i++) {
            item = PySequence_GetItem(seq, i);
            if (!item) {
              break;
            }
            (static_cast<float *>(array))[i] = float(PyFloat_AsDouble(item));
            Py_DECREF(item);
            if (PyErr_Occurred()) {
              break;
            }
          }

          if (guard.check() && !PyErr_Occurred()) {
            if (BLI_fileops_confine_possible() &&
                BPY_angelo_guard_rna_float_array_refused(
                    &self->ptr.value(), self->prop, static_cast<const float *>(array), int(size), true))
            {
              PyMem_Free(array);
              return nullptr;
            }
            RNA_property_float_set_array(
                &self->ptr.value(), self->prop, static_cast<const float *>(array));
          }
        }
        else {
          RNA_property_float_get_array(
              &self->ptr.value(), self->prop, static_cast<float *>(array));

          for (i = 0; i < size; i++) {
            item = PyFloat_FromDouble(double((static_cast<float *>(array))[i]));
            PySequence_SetItem(seq, i, item);
            Py_DECREF(item);
          }
        }
        break;
      case PROP_BOOLEAN:
      case PROP_STRING:
      case PROP_ENUM:
      case PROP_POINTER:
      case PROP_COLLECTION:
        /* Should never happen. */
        BLI_assert_unreachable();
        break;
    }

    PyMem_Free(array);

    if (!guard.check()) {
      return nullptr;
    }
    if (PyErr_Occurred()) {
      /* Maybe we could make our own error. */
      PyErr_Print();
      PyErr_SetString(PyExc_TypeError, "couldn't access the py sequence");
      return nullptr;
    }
  }
  else {
    if (!guard.check()) {
      PyBuffer_Release(&buf);
      return nullptr;
    }
    const char f = buf.format ? buf.format[0] : 0;
    if ((prop_type == PROP_INT && (buf.itemsize != sizeof(int) || !ELEM(f, 'l', 'i'))) ||
        (prop_type == PROP_FLOAT && (buf.itemsize != sizeof(float) || f != 'f')))
    {
      PyBuffer_Release(&buf);
      PyErr_Format(PyExc_TypeError, "incorrect sequence item type: %s", buf.format);
      return nullptr;
    }

    switch (prop_type) {
      case PROP_INT:
        if (do_set) {
          if (BLI_fileops_confine_possible() &&
              BPY_angelo_guard_rna_int_array_refused(
                  &self->ptr.value(), self->prop, static_cast<const int *>(buf.buf), int(size), true))
          {
            PyBuffer_Release(&buf);
            return nullptr;
          }
          RNA_property_int_set_array(
              &self->ptr.value(), self->prop, static_cast<const int *>(buf.buf));
        }
        else {
          RNA_property_int_get_array(&self->ptr.value(), self->prop, static_cast<int *>(buf.buf));
        }
        break;
      case PROP_FLOAT:
        if (do_set) {
          if (BLI_fileops_confine_possible() &&
              BPY_angelo_guard_rna_float_array_refused(
                  &self->ptr.value(), self->prop, static_cast<const float *>(buf.buf), int(size), true))
          {
            PyBuffer_Release(&buf);
            return nullptr;
          }
          RNA_property_float_set_array(
              &self->ptr.value(), self->prop, static_cast<const float *>(buf.buf));
        }
        else {
          RNA_property_float_get_array(
              &self->ptr.value(), self->prop, static_cast<float *>(buf.buf));
        }
        break;
      case PROP_BOOLEAN:
      case PROP_STRING:
      case PROP_ENUM:
      case PROP_POINTER:
      case PROP_COLLECTION:
        /* Should never happen. */
        BLI_assert_unreachable();
        break;
    }

    PyBuffer_Release(&buf);
  }

  if (!guard.check()) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_array_foreach_get_doc,
    ".. method:: foreach_get(seq)\n"
    "\n"
    "   This is a function to give fast access to array data.\n"
    "\n"
    "   :param seq: Buffer to read element values into, must match the length of this array.\n"
    "   :type seq: MutableSequence[Any]\n");
static PyObject *pyrna_prop_array_foreach_get(BPy_PropertyArrayRNA *self, PyObject *args)
{
  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);

  return pyprop_array_foreach_getset(self, args, false);
}

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_prop_array_foreach_set_doc,
    ".. method:: foreach_set(seq)\n"
    "\n"
    "   This is a function to give fast access to array data.\n"
    "\n"
    "   :param seq: Element values to write, must match the length of this array.\n"
    "   :type seq: Sequence[Any]\n");
static PyObject *pyrna_prop_array_foreach_set(BPy_PropertyArrayRNA *self, PyObject *args)
{
  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);
  if (angelo_write_refused(&self->ptr.value(), RNA_property_identifier(self->prop))) {
    return nullptr;
  }
  if (BLI_fileops_confine_possible() &&
      BPY_angelo_guard_rna_write_target_refused(&self->ptr.value(), self->prop))
  {
    return nullptr;
  }

  return pyprop_array_foreach_getset(self, args, true);
}

/* A bit of a kludge, make a list out of a collection or array,
 * then return the list's iter function, not especially fast, but convenient for now. */
static PyObject *pyrna_prop_array_iter(BPy_PropertyArrayRNA *self)
{
  /* Try get values from a collection. */
  PyObject *ret;
  PyObject *iter = nullptr;
  int len;

  PYRNA_PROP_CHECK_OBJ((BPy_PropertyRNA *)self);

  len = pyrna_prop_array_length(self);
  ret = pyrna_prop_array_subscript_slice(self, &self->ptr.value(), self->prop, 0, 1, len, len);

  /* we know this is a list so no need to PyIter_Check
   * otherwise it could be nullptr (unlikely) if conversion failed */
  if (ret) {
    iter = PyObject_GetIter(ret);
    Py_DECREF(ret);
  }

  return iter;
}

static PyObject *pyrna_prop_collection_iter(PyObject *self);

#ifndef USE_PYRNA_ITER
static PyObject *pyrna_prop_collection_iter(PyObject *self)
{
  BPy_PropertyRNA *self_property = reinterpret_cast<BPy_PropertyRNA *>(self);

  /* Try get values from a collection. */
  PyObject *ret;
  PyObject *iter = nullptr;
  ret = pyrna_prop_collection_values(self_property);

  /* we know this is a list so no need to PyIter_Check
   * otherwise it could be nullptr (unlikely) if conversion failed */
  if (ret) {
    iter = PyObject_GetIter(ret);
    Py_DECREF(ret);
  }

  return iter;
}
#endif /* # !USE_PYRNA_ITER */

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef pyrna_struct_methods[] = {

    /* Only for PointerRNA's with ID'props. */
    {"keys", reinterpret_cast<PyCFunction>(pyrna_struct_keys), METH_NOARGS, pyrna_struct_keys_doc},
    {"values",
     reinterpret_cast<PyCFunction>(pyrna_struct_values),
     METH_NOARGS,
     pyrna_struct_values_doc},
    {"items",
     reinterpret_cast<PyCFunction>(pyrna_struct_items),
     METH_NOARGS,
     pyrna_struct_items_doc},

    {"get", reinterpret_cast<PyCFunction>(pyrna_struct_get), METH_VARARGS, pyrna_struct_get_doc},
    {"pop", reinterpret_cast<PyCFunction>(pyrna_struct_pop), METH_VARARGS, pyrna_struct_pop_doc},

    {"as_pointer",
     reinterpret_cast<PyCFunction>(pyrna_struct_as_pointer),
     METH_NOARGS,
     pyrna_struct_as_pointer_doc},

    /* `bpy_rna_anim.cc` */
    {"keyframe_insert",
     reinterpret_cast<PyCFunction>(pyrna_struct_keyframe_insert),
     METH_VARARGS | METH_KEYWORDS,
     pyrna_struct_keyframe_insert_doc},
    {"keyframe_delete",
     reinterpret_cast<PyCFunction>(pyrna_struct_keyframe_delete),
     METH_VARARGS | METH_KEYWORDS,
     pyrna_struct_keyframe_delete_doc},
    {"driver_add",
     reinterpret_cast<PyCFunction>(pyrna_struct_driver_add),
     METH_VARARGS,
     pyrna_struct_driver_add_doc},
    {"driver_remove",
     reinterpret_cast<PyCFunction>(pyrna_struct_driver_remove),
     METH_VARARGS,
     pyrna_struct_driver_remove_doc},

    {"is_property_set",
     reinterpret_cast<PyCFunction>(pyrna_struct_is_property_set),
     METH_VARARGS | METH_KEYWORDS,
     pyrna_struct_is_property_set_doc},
    {"property_unset",
     reinterpret_cast<PyCFunction>(pyrna_struct_property_unset),
     METH_VARARGS,
     pyrna_struct_property_unset_doc},
    {"is_property_hidden",
     reinterpret_cast<PyCFunction>(pyrna_struct_is_property_hidden),
     METH_VARARGS,
     pyrna_struct_is_property_hidden_doc},
    {"is_property_readonly",
     reinterpret_cast<PyCFunction>(pyrna_struct_is_property_readonly),
     METH_VARARGS,
     pyrna_struct_is_property_readonly_doc},
    {"is_property_overridable_library",
     reinterpret_cast<PyCFunction>(pyrna_struct_is_property_overridable_library),
     METH_VARARGS,
     pyrna_struct_is_property_overridable_library_doc},
    {"property_overridable_library_set",
     reinterpret_cast<PyCFunction>(pyrna_struct_property_overridable_library_set),
     METH_VARARGS,
     pyrna_struct_property_overridable_library_set_doc},
    {"path_resolve",
     reinterpret_cast<PyCFunction>(pyrna_struct_path_resolve),
     METH_VARARGS,
     pyrna_struct_path_resolve_doc},
    {"path_from_id",
     reinterpret_cast<PyCFunction>(pyrna_struct_path_from_id),
     METH_VARARGS,
     pyrna_struct_path_from_id_doc},
    {"path_from_module",
     reinterpret_cast<PyCFunction>(pyrna_struct_path_from_module),
     METH_VARARGS,
     pyrna_struct_path_from_module_doc},
    {"type_recast",
     reinterpret_cast<PyCFunction>(pyrna_struct_type_recast),
     METH_NOARGS,
     pyrna_struct_type_recast_doc},
    {"bl_rna_get_subclass_py",
     static_cast<PyCFunction>(pyrna_struct_bl_rna_get_subclass_py),
     METH_VARARGS | METH_CLASS,
     pyrna_struct_bl_rna_get_subclass_py_doc},
    {"bl_rna_get_subclass",
     static_cast<PyCFunction>(pyrna_struct_bl_rna_get_subclass),
     METH_VARARGS | METH_CLASS,
     pyrna_struct_bl_rna_get_subclass_doc},
    {"rna_ancestors",
     reinterpret_cast<PyCFunction>(pyrna_struct_get_ancestors),
     METH_NOARGS,
     pyrna_struct_get_ancestors_doc},
    {"__dir__", reinterpret_cast<PyCFunction>(pyrna_struct_dir), METH_NOARGS, nullptr},
    {"id_properties_ensure",
     reinterpret_cast<PyCFunction>(pyrna_struct_id_properties_ensure),
     METH_NOARGS,
     pyrna_struct_id_properties_ensure_doc},
    {"id_properties_clear",
     reinterpret_cast<PyCFunction>(pyrna_struct_id_properties_clear),
     METH_NOARGS,
     pyrna_struct_id_properties_clear_doc},
    {"id_properties_ui",
     reinterpret_cast<PyCFunction>(pyrna_struct_id_properties_ui),
     METH_VARARGS,
     pyrna_struct_id_properties_ui_doc},

/* experimental */
/* unused for now */
#if 0
    {"callback_add", (PyCFunction)pyrna_callback_add, METH_VARARGS, nullptr},
    {"callback_remove", (PyCFunction)pyrna_callback_remove, METH_VARARGS, nullptr},

    {"callback_add",
     (PyCFunction)pyrna_callback_classmethod_add,
     METH_VARARGS | METH_CLASS,
     nullptr},
    {"callback_remove",
     (PyCFunction)pyrna_callback_classmethod_remove,
     METH_VARARGS | METH_CLASS,
     nullptr},
#endif
    {nullptr, nullptr, 0, nullptr},
};

static PyMethodDef pyrna_prop_methods[] = {
    {"path_from_id",
     reinterpret_cast<PyCFunction>(pyrna_prop_path_from_id),
     METH_NOARGS,
     pyrna_prop_path_from_id_doc},
    {"path_from_module",
     reinterpret_cast<PyCFunction>(pyrna_prop_path_from_module),
     METH_NOARGS,
     pyrna_prop_path_from_module_doc},
    {"as_bytes",
     reinterpret_cast<PyCFunction>(pyrna_prop_as_bytes),
     METH_NOARGS,
     pyrna_prop_as_bytes_doc},
    {"update",
     reinterpret_cast<PyCFunction>(pyrna_prop_update),
     METH_NOARGS,
     pyrna_prop_update_doc},
    {"__dir__", reinterpret_cast<PyCFunction>(pyrna_prop_dir), METH_NOARGS, nullptr},
    {nullptr, nullptr, 0, nullptr},
};

static PyMethodDef pyrna_prop_array_methods[] = {
    {"foreach_get",
     reinterpret_cast<PyCFunction>(pyrna_prop_array_foreach_get),
     METH_VARARGS,
     pyrna_prop_array_foreach_get_doc},
    {"foreach_set",
     reinterpret_cast<PyCFunction>(pyrna_prop_array_foreach_set),
     METH_VARARGS,
     pyrna_prop_array_foreach_set_doc},

    {nullptr, nullptr, 0, nullptr},
};

static PyMethodDef pyrna_prop_collection_methods[] = {
    {"foreach_get",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_foreach_get),
     METH_VARARGS,
     pyrna_prop_collection_foreach_get_doc},
    {"foreach_set",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_foreach_set),
     METH_VARARGS,
     pyrna_prop_collection_foreach_set_doc},

    {"keys",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_keys),
     METH_NOARGS,
     pyrna_prop_collection_keys_doc},
    {"items",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_items),
     METH_NOARGS,
     pyrna_prop_collection_items_doc},
    {"values",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_values),
     METH_NOARGS,
     pyrna_prop_collection_values_doc},

    {"get",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_get),
     METH_VARARGS,
     pyrna_prop_collection_get_doc},
    {"find",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_find),
     METH_O,
     pyrna_prop_collection_find_doc},
    {nullptr, nullptr, 0, nullptr},
};

static PyMethodDef pyrna_prop_collection_idprop_methods[] = {
    {"add",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_idprop_add),
     METH_NOARGS,
     pyrna_prop_collection_idprop_add_doc},
    {"remove",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_idprop_remove),
     METH_O,
     pyrna_prop_collection_idprop_remove_doc},
    {"clear",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_idprop_clear),
     METH_NOARGS,
     pyrna_prop_collection_idprop_clear_doc},
    {"move",
     reinterpret_cast<PyCFunction>(pyrna_prop_collection_idprop_move),
     METH_VARARGS,
     pyrna_prop_collection_idprop_move_doc},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static PyObject *pyrna_param_to_py(PointerRNA *ptr, PropertyRNA *prop, void *data)
{
  PyObject *ret;
  const int type = RNA_property_type(prop);
  const int flag = RNA_property_flag(prop);
  const int flag_parameter = RNA_parameter_flag(prop);

  if (RNA_property_array_check(prop)) {
    int a, len;

    if (flag & PROP_DYNAMIC) {
      ParameterDynAlloc *data_alloc = static_cast<ParameterDynAlloc *>(data);
      len = data_alloc->array_tot;
      data = data_alloc->array;
    }
    else {
      len = RNA_property_array_length(ptr, prop);
    }

    /* Resolve the array from a new Python type. */

    /* TODO(Kazanbas): make multi-dimensional sequences here. */

    switch (type) {
      case PROP_BOOLEAN:
        ret = PyTuple_New(len);
        for (a = 0; a < len; a++) {
          PyTuple_SET_ITEM(ret, a, PyBool_FromLong(((bool *)data)[a]));
        }
        break;
      case PROP_INT:
        ret = PyTuple_New(len);
        for (a = 0; a < len; a++) {
          PyTuple_SET_ITEM(ret, a, PyLong_FromLong(((int *)data)[a]));
        }
        break;
      case PROP_FLOAT:
        switch (RNA_property_subtype(prop)) {
#ifdef USE_MATHUTILS
          case PROP_ALL_VECTOR_SUBTYPES:
            ret = Vector_CreatePyObject(static_cast<const float *>(data), len, nullptr);
            break;
          case PROP_MATRIX:
            if (len == 16) {
              ret = Matrix_CreatePyObject(static_cast<const float *>(data), 4, 4, nullptr);
              break;
            }
            else if (len == 9) {
              ret = Matrix_CreatePyObject(static_cast<const float *>(data), 3, 3, nullptr);
              break;
            }
            ATTR_FALLTHROUGH;
#endif
          default:
            ret = PyTuple_New(len);
            for (a = 0; a < len; a++) {
              PyTuple_SET_ITEM(ret, a, PyFloat_FromDouble(((float *)data)[a]));
            }
            break;
        }
        break;
      default:
        PyErr_Format(
            PyExc_TypeError, "RNA Error: unknown array type \"%d\" (pyrna_param_to_py)", type);
        ret = nullptr;
        break;
    }
  }
  else {
    /* See if we can coerce into a python type - PropertyType. */
    switch (type) {
      case PROP_BOOLEAN:
        ret = PyBool_FromLong(*static_cast<bool *>(data));
        break;
      case PROP_INT:
        ret = PyLong_FromLong(*static_cast<int *>(data));
        break;
      case PROP_FLOAT:
        ret = PyFloat_FromDouble(*static_cast<float *>(data));
        break;
      case PROP_STRING: {
        const char *data_ch;
        const int subtype = RNA_property_subtype(prop);
        size_t data_ch_len;

        if (flag & PROP_DYNAMIC) {
          ParameterDynAlloc *data_alloc = static_cast<ParameterDynAlloc *>(data);
          data_ch = static_cast<const char *>(data_alloc->array);
          data_ch_len = data_alloc->array_tot;
          BLI_assert((data_ch == nullptr) || strlen(data_ch) == data_ch_len);
        }
        else {
          data_ch = (flag & PROP_THICK_WRAP) ? static_cast<char *>(data) :
                                               *static_cast<char **>(data);
          data_ch_len = data_ch ? strlen(data_ch) : 0;
        }

        if (data_ch == nullptr) [[unlikely]] {
          BLI_assert((flag & PROP_NEVER_NULL) == 0);
          ret = Py_None;
          Py_INCREF(ret);
        }
#ifdef USE_STRING_COERCE
        else if (subtype == PROP_BYTESTRING) {
          ret = PyBytes_FromStringAndSize(data_ch, data_ch_len);
        }
        else if (ELEM(subtype, PROP_FILEPATH, PROP_DIRPATH, PROP_FILENAME)) {
          ret = PyC_UnicodeFromBytesAndSize(data_ch, data_ch_len);
        }
        else {
          ret = PyUnicode_FromStringAndSize(data_ch, data_ch_len);
        }
#else
        else if (subtype == PROP_BYTESTRING) {
          ret = PyBytes_FromString(buf);
        }
        else {
          ret = PyUnicode_FromString(data_ch);
        }
#endif

        break;
      }
      case PROP_ENUM: {
        ret = pyrna_enum_to_py(ptr, prop, *static_cast<int *>(data));
        break;
      }
      case PROP_POINTER: {
        PointerRNA newptr;
        PointerRNA *newptr_p = nullptr;
        StructRNA *ptype = RNA_property_pointer_type(ptr, prop);

        if (flag_parameter & PARM_RNAPTR) {
          if (flag & PROP_THICK_WRAP) {
            /* `data` points to a PointerRNA. */
            newptr_p = static_cast<PointerRNA *>(data);
          }
          else {
            /* `data` points to a pointer to a PointerRNA. */
            newptr_p = *reinterpret_cast<PointerRNA **>(data);
          }
        }
        else {
          if (RNA_struct_is_ID(ptype)) {
            newptr = RNA_id_pointer_create(static_cast<ID *>(*static_cast<void **>(data)));
          }
          else {
            /* NOTE: this is taken from the function's ID pointer
             * and will break if a function returns a pointer from
             * another ID block, watch this! - it should at least be
             * easy to debug since they are all ID's */
            newptr = RNA_pointer_create_discrete(
                ptr->owner_id, ptype, *static_cast<void **>(data));
          }
          newptr_p = &newptr;
        }

        if (*newptr_p) {
          ret = pyrna_struct_CreatePyObject(newptr_p);
        }
        else {
          ret = Py_None;
          Py_INCREF(ret);
        }
        break;
      }
      case PROP_COLLECTION: {
        CollectionVector *lb = static_cast<CollectionVector *>(data);
        ret = PyList_New(0);
        for (PointerRNA &ptr_iter : lb->items) {
          PyList_APPEND(ret, pyrna_struct_CreatePyObject(&ptr_iter));
        }
        break;
      }
      default:
        PyErr_Format(PyExc_TypeError, "RNA Error: unknown type \"%d\" (pyrna_param_to_py)", type);
        ret = nullptr;
        break;
    }
  }

  return ret;
}

inline static PyObject *kwnames_get_item_string(PyObject *const *args,
                                                Py_ssize_t nargs,
                                                PyObject *kwnames,
                                                Py_ssize_t nkw,
                                                const char *parm_name)
{
  const Py_ssize_t parm_name_len = strlen(parm_name);

  for (Py_ssize_t i = 0; i < nkw; i++) {
    PyObject *key = PyTuple_GET_ITEM(kwnames, i); /* Borrow reference. */
    if (PyUnicode_Check(key)) {
      Py_ssize_t key_buf_len;
      const char *key_buf = PyUnicode_AsUTF8AndSize(key, &key_buf_len);
      if ((parm_name_len == key_buf_len) && (memcmp(parm_name, key_buf, parm_name_len) == 0)) {
        return args[nargs + i]; /* Borrow reference. */
      }
    }
  }

  return nullptr;
}

/**
 * \param parm_index: The argument index or -1 for keyword arguments.
 */
static void pyrna_func_error_prefix(BPy_FunctionRNA *self,
                                    PropertyRNA *parm,
                                    const int parm_index,
                                    char *error,
                                    const size_t error_maxncpy)
{
  PointerRNA *self_ptr = &self->ptr.value();
  FunctionRNA *self_func = self->func;
  if (parm_index == -1) {
    BLI_snprintf_utf8(error,
                      error_maxncpy,
                      "%.200s.%.200s(): error with keyword argument \"%.200s\" - ",
                      RNA_struct_identifier(self_ptr->type),
                      RNA_function_identifier(self_func),
                      RNA_property_identifier(parm));
  }
  else {
    BLI_snprintf_utf8(error,
                      error_maxncpy,
                      "%.200s.%.200s(): error with argument %d, \"%.200s\" - ",
                      RNA_struct_identifier(self_ptr->type),
                      RNA_function_identifier(self_func),
                      parm_index + 1,
                      RNA_property_identifier(parm));
  }
}

/**
 * Vectorcall implementation for BPy_FunctionRNA instances.
 *
 * Required by PEP 590 to support tp_vectorcall_offset.
 */
static PyObject *pyrna_func_vectorcall(PyObject *callable,
                                       PyObject *const *args,
                                       size_t nargsf,
                                       PyObject *kwnames)
{
  /* NOTE: both BPy_StructRNA and BPy_PropertyRNA can be used here. */
  BPy_FunctionRNA *self = reinterpret_cast<BPy_FunctionRNA *>(callable);
  PointerRNA *self_ptr = &self->ptr.value();
  FunctionRNA *self_func = self->func;

  /* Angelo: a function of Preferences or the keymap changes them (`autoexec_paths.new`, `keymaps.new`…). */
  if (angelo_write_refused(self_ptr, RNA_function_identifier(self_func))) {
    return nullptr;
  }
  /* Angelo: an agent script never moves the person's pointer or opens a popup under it. */
  if (const char *refusal = BPY_angelo_guard_input_refusal(self_ptr,
                                                           RNA_function_identifier(self_func)))
  {
    BPY_angelo_guard_raise(refusal, RNA_function_identifier(self_func));
    return nullptr;
  }

  ParameterList parms;
  ParameterIterator iter;
  PropertyRNA *parm;
  PyObject *ret, *item;
  int i, parms_len, ret_len, flag_parameter, err = 0, kw_tot = 0;
  bool kw_arg;

  PropertyRNA *pret_single = nullptr;
  void *retdata_single = nullptr;

  /* enable this so all strings are copied and freed after calling.
   * this exposes bugs where the pointer to the string is held and re-used */
  // #define DEBUG_STRING_FREE

#ifdef DEBUG_STRING_FREE
  PyObject *string_free_ls = PyList_New(0);
#endif

  /* Should never happen, but it does in rare cases. */
  BLI_assert(self_ptr != nullptr);

  /* Angelo: the struct the function is bound to may have been freed ("Dependent Wrappers"). */
  if (!pyrna_func_validity_check(self)) {
    return nullptr;
  }

  if (self_ptr == nullptr) {
    PyErr_SetString(PyExc_RuntimeError,
                    "RNA functions internal RNA pointer is null, this is a bug. aborting");
    return nullptr;
  }

  if (self_func == nullptr) {
    PyErr_Format(
        PyExc_RuntimeError,
        "%.200s.<unknown>(): RNA function internal function is null, this is a bug. aborting",
        RNA_struct_identifier(self_ptr->type));
    return nullptr;
  }

/* For testing. */
#if 0
  {
    const char *fn;
    int lineno;
    PyC_FileAndNum(&fn, &lineno);
    printf("pyrna_func_call > %.200s.%.200s : %.200s:%d\n",
           RNA_struct_identifier(self_ptr->type),
           RNA_function_identifier(self_func),
           fn,
           lineno);
  }
#endif

  /* include the ID pointer for pyrna_param_to_py() so we can include the
   * ID pointer on return values, this only works when returned values have
   * the same ID as the functions. */
  /* Keep the bound data's ancestry so a conversion that transfers a live UI
   * allocation can refresh its Screen owner, just like the bound wrapper. */
  PointerRNA funcptr = self_ptr->owner_id && GS(self_ptr->owner_id->name) == ID_SCR ?
                           RNA_pointer_create_with_parent(*self_ptr, RNA_Function, self_func) :
                           RNA_pointer_create_discrete(
                               self_ptr->owner_id, RNA_Function, self_func);

  const Py_ssize_t pyargs_len = PyVectorcall_NARGS(nargsf);
  const Py_ssize_t pykw_len = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;

  /* Temporary strings parameters point into, see #pyrna_py_to_prop.
   * Allocated in this functions stack frame so they out-live #RNA_function_call. */
  struct PyObjectLink {
    PyObjectLink *next;
    PyObject *ob;
  };
  PyObjectLink *py_coerce_ls = nullptr;

  std::optional<mem_lifetime::Watch> function_watch;
  if (self_func->flag & FUNC_RUNTIME) {
    mem_lifetime::set(
        function_watch.emplace(), self_func, nullptr, mem_lifetime::Source::Explicit);
  }
  BLI_SCOPED_DEFER([&]() {
    if (function_watch) {
      mem_lifetime::clear(*function_watch);
    }
  });
  RNA_parameter_list_create(&parms, self_ptr, self_func);
  /* A conversion can unregister a runtime function. Parameter destruction must
   * retain its layout independently of that function's descriptor lifetime. */
  FunctionRNA cleanup_func;
  Vector<StringPropertyRNA, 0> cleanup_properties;
  if (self_func->flag & FUNC_RUNTIME) {
    cleanup_properties.resize(BLI_listbase_count(&self_func->cont.properties));
    int cleanup_index = 0;
    for (PropertyRNA &parameter : self_func->cont.properties) {
      StringPropertyRNA &copy = cleanup_properties[cleanup_index++];
      copy = {};
      static_cast<PropertyRNA &>(copy) = parameter;
      if (parameter.type == PROP_STRING) {
        copy.maxlength = RNA_property_string_maxlength(&parameter);
      }
      BLI_addtail(&cleanup_func.cont.properties, &copy);
    }
  }
  RNA_parameter_list_begin(&parms, &iter);
  parms_len = RNA_parameter_list_arg_count(&parms);
  ret_len = 0;

  if (pyargs_len + pykw_len > parms_len) {
    RNA_parameter_list_end(&iter);
    PyErr_Format(PyExc_TypeError,
                 "%.200s.%.200s(): takes at most %d arguments, got %d",
                 RNA_struct_identifier(self_ptr->type),
                 RNA_function_identifier(self_func),
                 parms_len,
                 pyargs_len + pykw_len);
    err = -1;
  }

  /* Parse function parameters. */
  for (i = 0; iter.valid && err == 0; RNA_parameter_list_next(&iter)) {
    parm = iter.parm;
    flag_parameter = RNA_parameter_flag(parm);
    /* Only useful for single argument returns, we'll need another list loop for multiple. */
    if (flag_parameter & PARM_OUTPUT) {
      ret_len++;
      if (pret_single == nullptr) {
        pret_single = parm;
        retdata_single = iter.data;
      }

      continue;
    }

    item = nullptr;

    if (i < pyargs_len) {
      /* New in 2.8x, optional arguments must be keywords. */
      if ((flag_parameter & PARM_REQUIRED) == 0) [[unlikely]] {
        PyErr_Format(PyExc_TypeError,
                     "%.200s.%.200s(): required parameter \"%.200s\" to be a keyword argument!",
                     RNA_struct_identifier(self_ptr->type),
                     RNA_function_identifier(self_func),
                     RNA_property_identifier(parm));
        err = -1;
        break;
      }

      item = args[i];
      kw_arg = false;
    }
    else if (kwnames != nullptr) {
      item = kwnames_get_item_string(args,
                                     pyargs_len,
                                     kwnames,
                                     pykw_len,
                                     RNA_property_identifier(parm)); /* Borrow reference. */

      if (item) {
        kw_tot++; /* Make sure invalid keywords are not given. */
      }

      kw_arg = true;
    }

    if (item == nullptr) {
      if (flag_parameter & PARM_REQUIRED) {
        PyErr_Format(PyExc_TypeError,
                     "%.200s.%.200s(): required parameter \"%.200s\" not specified",
                     RNA_struct_identifier(self_ptr->type),
                     RNA_function_identifier(self_func),
                     RNA_property_identifier(parm));
        err = -1;
        break;
      }
      /* PyDict_GetItemString won't raise an error. */
    }
    else {

#ifdef DEBUG_STRING_FREE
      if (item) {
        if (PyUnicode_Check(item)) {
          PyList_APPEND(string_free_ls, PyUnicode_FromString(PyUnicode_AsUTF8(item)));
        }
      }
#endif

      /* the error generated isn't that useful, so generate it again with a useful prefix
       * could also write a function to prepend to error messages */
      char error_prefix[512];

      PyObject *value_coerce = nullptr;
      err = pyrna_py_to_prop(&funcptr, parm, iter.data, item, "", &value_coerce);

      if (value_coerce) [[unlikely]] {
        PyObjectLink *link = static_cast<PyObjectLink *>(alloca(sizeof(*link)));
        link->next = py_coerce_ls;
        link->ob = value_coerce;
        py_coerce_ls = link;
      }

      if (!pyrna_func_validity_check(self)) {
        err = -1;
        break;
      }
      if (err != 0) {
        PyErr_Clear(); /* Re-raise. */
        pyrna_func_error_prefix(self, parm, kw_arg ? -1 : i, error_prefix, sizeof(error_prefix));
        pyrna_py_to_prop(&funcptr, parm, iter.data, item, error_prefix, nullptr);

        break;
      }
    }

    i++; /* Current argument. */
  }

  RNA_parameter_list_end(&iter);

  /* Check if we gave args that don't exist in the function
   * Printing the error is slow, but it should only happen when developing.
   * The "if" below is quick check to make sure less keyword args were passed than we gave.
   * (Don't overwrite the error if we have one,
   * otherwise can skip important messages and confuse with args).
   */
  if (err == 0 && kwnames && (pykw_len > kw_tot)) [[unlikely]] {
    DynStr *bad_args = BLI_dynstr_new();
    DynStr *good_args = BLI_dynstr_new();

    const char *arg_name, *bad_args_str, *good_args_str;
    bool found = false, first = true;

    for (Py_ssize_t i = 0; i < pykw_len; i++) {
      PyObject *key = PyTuple_GET_ITEM(kwnames, i); /* Borrow reference. */

      arg_name = PyUnicode_AsUTF8(key);
      found = false;

      /* Unlikely the `arg_name` is not a string, but ignore if it is. */
      if (arg_name == nullptr) {
        PyErr_Clear();
      }
      else {
        /* Search for arg_name. */
        RNA_parameter_list_begin(&parms, &iter);
        for (; iter.valid; RNA_parameter_list_next(&iter)) {
          parm = iter.parm;
          if (STREQ(arg_name, RNA_property_identifier(parm))) {
            found = true;
            break;
          }
        }

        RNA_parameter_list_end(&iter);

        if (found == false) {
          BLI_dynstr_appendf(bad_args, first ? "%s" : ", %s", arg_name);
          first = false;
        }
      }
    }

    /* List good args. */
    first = true;

    RNA_parameter_list_begin(&parms, &iter);
    for (; iter.valid; RNA_parameter_list_next(&iter)) {
      parm = iter.parm;
      if (RNA_parameter_flag(parm) & PARM_OUTPUT) {
        continue;
      }

      BLI_dynstr_appendf(good_args, first ? "%s" : ", %s", RNA_property_identifier(parm));
      first = false;
    }
    RNA_parameter_list_end(&iter);

    bad_args_str = BLI_dynstr_get_cstring(bad_args);
    good_args_str = BLI_dynstr_get_cstring(good_args);

    PyErr_Format(
        PyExc_TypeError,
        "%.200s.%.200s(): was called with invalid keyword argument(s) (%s), expected (%s)",
        RNA_struct_identifier(self_ptr->type),
        RNA_function_identifier(self_func),
        bad_args_str,
        good_args_str);

    BLI_dynstr_free(bad_args);
    BLI_dynstr_free(good_args);
    MEM_delete(bad_args_str);
    MEM_delete(good_args_str);

    err = -1;
  }

  ret = nullptr;
  if (err == 0 && !pyrna_func_validity_check(self)) {
    err = -1;
  }
  if (err == 0) {
    /* Call function. */
    ReportList reports;
    bContext *C = BPY_context_get();

    /* No need to print any reports. We will turn errors into Python exceptions, and
     * Python API calls should be silent and not print info or warning messages. */
    BKE_reports_init(&reports, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);
    RNA_function_call(C, &reports, self_ptr, self_func, &parms);

    err = BPy_reports_to_error(&reports, PyExc_RuntimeError, false);
    /* Angelo: a function whose side effects a script must not miss reports them as warnings
     * (in English: the reports keep the untranslated text). An error raised above wins. */
    if (err == 0 && (RNA_function_flag(self_func) & FUNC_PYTHON_WARNINGS)) {
      for (const Report *report = reports.list.first(); report; report = report->next) {
        if (report->type >= RPT_WARNING && report->type < RPT_ERROR) {
          const char *text = report->message_untranslated ? report->message_untranslated :
                                                            report->message;
          if (PyErr_WarnEx(PyExc_RuntimeWarning, text, 1) == -1) {
            err = -1; /* Warnings turned into errors: the exception stands. */
            break;
          }
        }
      }
    }
    BKE_reports_free(&reports);
    /* A successful operation may retire its own bound sub-struct (override.reset).
     * Only return conversion still needs the function's descriptor afterwards. */
    if (ret_len > 0 && function_watch && mem_lifetime::expired(*function_watch)) {
      PyErr_SetString(PyExc_ReferenceError, "RNA function was removed before return conversion");
      err = -1;
    }

    /* Return value. */
    if (err != -1) {
      if (ret_len > 0) {
        if (ret_len > 1) {
          ret = PyTuple_New(ret_len);
          i = 0; /* Arg index. */

          RNA_parameter_list_begin(&parms, &iter);

          for (; iter.valid; RNA_parameter_list_next(&iter)) {
            parm = iter.parm;

            if (RNA_parameter_flag(parm) & PARM_OUTPUT) {
              PyTuple_SET_ITEM(ret, i++, pyrna_param_to_py(&funcptr, parm, iter.data));
            }
          }

          RNA_parameter_list_end(&iter);
        }
        else {
          ret = pyrna_param_to_py(&funcptr, pret_single, retdata_single);
        }

        /* Possible there is an error in conversion. */
        if (ret == nullptr) {
          err = -1;
        }
      }
    }
  }

#ifdef DEBUG_STRING_FREE
#  if 0
  if (PyList_GET_SIZE(string_free_ls)) {
    printf("%.200s.%.200s(): has %d strings\n",
           RNA_struct_identifier(self_ptr->type),
           RNA_function_identifier(self_func),
           int(PyList_GET_SIZE(string_free_ls)));
  }
#  endif
  Py_DECREF(string_free_ls);
#  undef DEBUG_STRING_FREE
#endif

  /* Cleanup. */
  RNA_parameter_list_end(&iter);
  if (!cleanup_properties.is_empty()) {
    parms.func = &cleanup_func;
  }
  RNA_parameter_list_free(&parms);

  if (py_coerce_ls) [[unlikely]] {
    for (PyObjectLink *link = py_coerce_ls; link; link = link->next) {
      Py_DECREF(link->ob);
    }
  }

  if (ret) {
    return ret;
  }

  if (err == -1) {
    return nullptr;
  }

  Py_RETURN_NONE;
}

static PyObject *pyrna_func_doc_get(BPy_FunctionRNA *self, void * /*closure*/)
{
  if (!pyrna_func_validity_check(self)) {
    return nullptr;
  }
  PyObject *ret;

  std::string args = RNA_function_as_string_keywords(nullptr, self->func, true, true, INT_MAX);

  ret = PyUnicode_FromFormat("%.200s.%.200s(%.200s)\n%s",
                             RNA_struct_identifier(self->ptr->type),
                             RNA_function_identifier(self->func),
                             args.c_str(),
                             RNA_function_ui_description(self->func));

  return ret;
}

PyTypeObject pyrna_struct_meta_idprop_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_struct_meta_idprop",
    /* NOTE: would be `sizeof(PyTypeObject)`,
     * but sub-types of Type must be #PyHeapTypeObject's. */
    /*tp_basicsize*/ sizeof(PyHeapTypeObject),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ nullptr,
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr, /* Subclassed: #pyrna_struct_meta_idprop_getattro. */
    /*tp_setattro*/ static_cast<setattrofunc>(pyrna_struct_meta_idprop_setattro),
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
    /*tp_weaklistoffset*/ 0,
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ nullptr,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr,
#if defined(_MSC_VER)
    /*tp_base*/ nullptr, /* Defer assignment. */
#else
    /*tp_base*/ &PyType_Type,
#endif
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/*-----------------------BPy_StructRNA method def------------------------------*/

/* -------------------------------------------------------------------- */
/** \name BPY RNA Struct Type
 *
 * These BPy_StructRNA objects should be created the standard way (calling their type objects
 * using #PyObject_CallOneArg or similar). One and only one arg is expected currently.
 *
 * This special handling allows to construct an object from a python-defined derived type of
 * `bpy_struct`, using an existing base struct object as source of data.
 *
 * It also allows internal bpy_rna.cc code to pass the private #BPy_RNANoInit_object token to
 * create property objects without initializing them, which avoids double-initialization from
 * functions like #pyrna_struct_CreatePyObject etc.
 *
 * \note: Subclassing from Python isn't common since it's NOT related to registerable sub-classes.
 * eg:
 *
 * \code{.unparsed}
 * >>> class MyObSubclass(bpy.types.Object):
 * ...     def test_func(self):
 * ...         print(100)
 * ...
 * >>> myob = MyObSubclass(bpy.context.object)
 * >>> myob.test_func()
 * 100
 * \endcode
 *
 * \{ */

static PyObject *pyrna_struct_new(PyTypeObject *type, PyObject *args, PyObject * /*kwds*/);
/** Custom constructors may retire their input before or after calling the base initializer. */
struct BPyRNA_ConstructionContext {
  PointerRNA ptr;
  BPyRNA_ConversionGuard guard;
  explicit BPyRNA_ConstructionContext(const PointerRNA &source) : ptr(source), guard(ptr, nullptr)
  {
  }
};

static void pyrna_construction_capsule_free(PyObject *capsule)
{
  delete static_cast<BPyRNA_ConstructionContext *>(PyCapsule_GetContext(capsule));
}

static int pyrna_struct_init(PyObject *self, PyObject *args, PyObject * /*kwds*/);
static void pyrna_struct_dealloc(PyObject *self);

PyTypeObject pyrna_struct_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_struct",
    /*tp_basicsize*/ sizeof(BPy_StructRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ pyrna_struct_dealloc,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(pyrna_struct_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ &pyrna_struct_as_sequence,
    /*tp_as_mapping*/ &pyrna_struct_as_mapping,
    /*tp_hash*/ reinterpret_cast<hashfunc>(pyrna_struct_hash),
    /*tp_call*/ nullptr,
    /*tp_str*/ reinterpret_cast<reprfunc>(pyrna_struct_str),
    /*tp_getattro*/ reinterpret_cast<getattrofunc>(pyrna_struct_getattro),
    /*tp_setattro*/ reinterpret_cast<setattrofunc>(pyrna_struct_setattro),
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE
#ifdef USE_PYRNA_STRUCT_REFERENCE
        | Py_TPFLAGS_HAVE_GC
#endif
    ,
    /*tp_doc*/ nullptr,
#ifdef USE_PYRNA_STRUCT_REFERENCE
    /*tp_traverse*/ (traverseproc)pyrna_struct_traverse,
    /*tp_clear*/ (inquiry)pyrna_struct_clear,
#else
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
#endif /* !USE_PYRNA_STRUCT_REFERENCE */
    /*tp_richcompare*/ static_cast<richcmpfunc>(pyrna_struct_richcmp),
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_StructRNA, in_weakreflist),
#else
    0,
#endif
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ pyrna_struct_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ pyrna_struct_getseters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ pyrna_struct_init,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ pyrna_struct_new,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

static PyObject *pyrna_struct_new(PyTypeObject *type, PyObject *args, PyObject * /*kwds*/)
{
  if (PyTuple_GET_SIZE(args) != 1) {
    PyErr_Format(PyExc_TypeError, "bpy_struct.__new__(struct): expected a single argument");
    return nullptr;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);

  /* Ignore the special 'PyCapsule' argument used only by internal bpy_rna code. */
  if (!PyCapsule_CheckExact(arg_1)) {
    BPy_StructRNA *base = reinterpret_cast<BPy_StructRNA *>(arg_1);
    /* Error, invalid type given. */
    if (!PyType_IsSubtype(Py_TYPE(base), &pyrna_struct_Type)) {
      PyErr_Format(
          PyExc_TypeError,
          "bpy_struct.__new__(struct): struct type '%.200s' is not a subtype of bpy_struct",
          Py_TYPE(base)->tp_name);
      return nullptr;
    }
    /* Same type, simply use the given data. */
    if (Py_TYPE(base) == type) {
      BLI_assert(base->ptr.has_value());
      Py_INCREF(base);
      return reinterpret_cast<PyObject *>(base);
    }
    /* NOTE: Further copy of the 'base' content into the new object will happen in
     * #pyrna_struct_init. */
  }

  /* Only allocate the #PyObject data, do not construct/initialize anything else. */
  PyObject *self = type->tp_alloc(type, 0);
  BPy_StructRNA *self_struct = reinterpret_cast<BPy_StructRNA *>(self);
  if (self) {
#ifdef USE_PYRNA_STRUCT_REFERENCE
    /* #PyType_GenericAlloc will have set tracking.
     * We only want tracking when `StructRNA.reference` has been set. */
    PyObject_GC_UnTrack(self);
#endif
    self_struct->ptr = std::nullopt;
  }
  /* Pass on exception & nullptr if tp_alloc fails. */
  return self;
}

static int pyrna_struct_init(PyObject *self, PyObject *args, PyObject * /*kwds*/)
{
  BPy_StructRNA *self_struct = reinterpret_cast<BPy_StructRNA *>(self);

  size_t args_num = PyTuple_GET_SIZE(args);
  if (args_num != 1) {
    PyErr_Format(PyExc_TypeError, "bpy_struct.__init__(self, struct): expected a single argument");
    return -1;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);
  const PointerRNA *ptr = nullptr;
  if (PyCapsule_CheckExact(arg_1)) {
    /* `bpy_rna` internal code will call object creation with a PyCapsule argument wrapping up a
     * PointerRNA pointer. */
    ptr = static_cast<PointerRNA *>(
        PyCapsule_GetPointer(arg_1, BPy_capsule_PointerRNA_identifier));
    if (!ptr) {
      return -1;
    }
    auto *context = static_cast<BPyRNA_ConstructionContext *>(PyCapsule_GetContext(arg_1));
    if (context && !context->guard.check()) {
      return -1;
    }
  }
  else {
    BPy_StructRNA *base_struct = reinterpret_cast<BPy_StructRNA *>(arg_1);

    /* Error, invalid type given. */
    if (!PyType_IsSubtype(Py_TYPE(base_struct), &pyrna_struct_Type)) {
      PyErr_Format(PyExc_TypeError,
                   "bpy_struct.__init__(self, struct): struct type '%.200s' is not a subtype of "
                   "bpy_struct",
                   Py_TYPE(base_struct)->tp_name);
      return -1;
    }
    /* Same object as the 'base' argument (see #pyrna_struct_new), nothing to do . */
    if (base_struct == self_struct) {
      BLI_assert(self_struct->ptr.has_value());
      return 0;
    }

    /* Else, use data from the base to initialize this object. */
    PYRNA_STRUCT_CHECK_INT(base_struct);
    pyrna_dependent_check(self_struct->dependent);
    ptr = &base_struct->ptr.value();
  }

  if (ptr == nullptr) {
    PyErr_Format(PyExc_TypeError,
                 "bpy_struct.__init__(self, struct): failed to get a valid PointerRNA data "
                 "from the given `struct` argument");
    return -1;
  }

  pyrna_dependent_check(self_struct->dependent);
  /* Angelo: a shared wrapper (the one an instance slot holds) heads its struct's dependents and
   * is what that struct invalidates when freed; pointing it at another struct (`a.__init__(b)`)
   * would leave the slot holding a wrapper of the wrong data. */
  if (self_struct->ptr.has_value() && self_struct->ptr->type && self_struct->ptr->data) {
    void **instance = RNA_struct_instance(&self_struct->ptr.value());
    const bool heads_dependents = !pyrna_dependent_is_linked(self_struct->dependent) &&
                                  self_struct->dependent.next != nullptr;
    if ((instance && *instance == self_struct) || heads_dependents) {
      PyErr_SetString(PyExc_TypeError,
                      "bpy_struct.__init__(self, struct): cannot re-initialize the shared "
                      "wrapper of a struct");
      return -1;
    }
  }
  pyrna_dependent_detach(&self_struct->dependent);

  self_struct->ptr.reset();
  self_struct->ptr = *ptr;

  if (!PyCapsule_CheckExact(arg_1)) {
    /* Angelo: `Sub(obj)` is another wrapper of the struct, invalidated with its shared one. */
    pyrna_struct_alias_attach(self_struct);
  }
  else {
    /* Protect self before returning to Python. Do not create its shared root recursively
     * while that root's own constructor is still running. The factory attaches it later. */
    BPyRNA_DependentLink &node = self_struct->dependent;
    node.object = self;
    node.kind = BPyRNA_DependentLink::Kind::Pointer;
    pyrna_pointer_watches_set(node, *self_struct->ptr);
    if (!node.data_watch.address) {
      mem_lifetime::set(node.data_watch, ptr->data);
    }
    if (ptr->owner_id && !node.detail_watch.address) {
      mem_lifetime::set(node.detail_watch, ptr->owner_id);
    }
  }

  return 0;
}

/* Own dealloc so that the PointerRNA can be destructed, and the IDProperty storage can be freed if
 * needed.
 *
 * Note: This should rather be in `tp_finalize` (aka `__del__`), but static types default dealloc
 * never calls this. */
static void pyrna_struct_dealloc(PyObject *self)
{
  /* Save the current exception, if any. */
  PyObject *error_type, *error_value, *error_traceback;
  PyErr_Fetch(&error_type, &error_value, &error_traceback);

  BPy_StructRNA *self_struct = reinterpret_cast<BPy_StructRNA *>(self);

#ifdef PYRNA_FREE_SUPPORT
  if (self_struct->freeptr && *self_struct->ptr) {
    IDP_FreeProperty(self_struct->ptr->data);
    self_struct->ptr->data = nullptr;
  }
#endif /* PYRNA_FREE_SUPPORT */

#ifdef USE_WEAKREFS
  if (self_struct->in_weakreflist != nullptr) {
    PyObject_ClearWeakRefs(self);
  }
#endif

#ifdef USE_PYRNA_STRUCT_REFERENCE
  if (self_struct->reference) {
    PyObject_GC_UnTrack(self);
    pyrna_struct_clear(self_struct);
  }
  else {
    PyTypeObject *base = Py_TYPE(self)->tp_base;
    /* Python temporarily tracks these types when freeing, see Python bug 26617. */
    if (base && PyType_IS_GC(base)) {
      PyObject_GC_UnTrack(self);
    }
    BLI_assert(!PyObject_GC_IsTracked(self));
  }
#endif /* !USE_PYRNA_STRUCT_REFERENCE */

  /* Angelo: an alias leaves its list. A shared wrapper is only released when its struct is freed
   * (a replaced one has been adopted as an alias first), so its aliases are invalidated. */
  if (pyrna_dependent_is_linked(self_struct->dependent)) {
    pyrna_dependent_unlink(&self_struct->dependent);
  }
  else if (self_struct->dependent.next) {
    pyrna_struct_dependents_invalidate(self_struct);
  }

  pyrna_dependent_watches_clear(self_struct->dependent);
  self_struct->ptr.~optional();

  Py_TYPE(self)->tp_free(self);

  /* Restore the saved exception. */
  PyErr_Restore(error_type, error_value, error_traceback);
}

/** \} */

/*-----------------------BPy_PropertyRNA method def------------------------------*/

/* -------------------------------------------------------------------- */
/** \name BPY RNA Property Types
 *
 * These BPy_PropertyRNA objects should be created the standard way (calling their type objects
 * using #PyObject_CallOneArg or similar). One and only one arg is expected currently.
 *
 * This special handling allows to construct an object from a python-defined derived type of
 * `bpy_property`, using an existing base property object as source of data.
 *
 * It also allows internal bpy_rna.cc code to pass the private #BPy_RNANoInit_object token to
 * create property objects without initializing them, which avoids double-initialization from
 * functions like #pyrna_prop_CreatePyObject etc.
 *
 * \note: This isn't common since it's NOT related to registerable subclasses. eg:
 *
 * TODO Add python code example of using this overriding feature.
 *
 * \{ */

static PyObject *pyrna_property_new(PyTypeObject *type, PyObject *args, PyObject * /*kwds*/);
static int pyrna_property_init(PyObject *self, PyObject *args, PyObject * /*kwds*/);
static void pyrna_property_dealloc(PyObject *self);
static int pyrna_property_array_init(PyObject *self, PyObject *args, PyObject * /*kwds*/);

PyTypeObject pyrna_prop_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_prop",
    /*tp_basicsize*/ sizeof(BPy_PropertyRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ pyrna_property_dealloc,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(pyrna_prop_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ reinterpret_cast<hashfunc>(pyrna_prop_hash),
    /*tp_call*/ nullptr,
    /*tp_str*/ reinterpret_cast<reprfunc>(pyrna_prop_str),
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ static_cast<richcmpfunc>(pyrna_prop_richcmp),
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyRNA, in_weakreflist),
#else
    /*tp_weaklistoffset*/ 0,
#endif
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ pyrna_prop_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ pyrna_prop_getseters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ pyrna_property_init,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ pyrna_property_new,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

PyTypeObject pyrna_prop_array_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_prop_array",
    /*tp_basicsize*/ sizeof(BPy_PropertyArrayRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(pyrna_prop_array_repr),
    /*tp_as_number*/ &pyrna_prop_array_as_number,
    /*tp_as_sequence*/ &pyrna_prop_array_as_sequence,
    /*tp_as_mapping*/ &pyrna_prop_array_as_mapping,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ reinterpret_cast<getattrofunc>(pyrna_prop_array_getattro),
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyArrayRNA, in_weakreflist),
#else
    /*tp_weaklistoffset*/ 0,
#endif
    /*tp_iter*/ reinterpret_cast<getiterfunc>(pyrna_prop_array_iter),
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ pyrna_prop_array_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr /* Subclassed: #pyrna_prop_getseters. */,
    /*tp_base*/ &pyrna_prop_Type,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ pyrna_property_array_init,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

PyTypeObject pyrna_prop_collection_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_prop_collection",
    /*tp_basicsize*/ sizeof(BPy_PropertyRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ nullptr, /* Subclassed, no need to define. */
    /*tp_as_number*/ &pyrna_prop_collection_as_number,
    /*tp_as_sequence*/ &pyrna_prop_collection_as_sequence,
    /*tp_as_mapping*/ &pyrna_prop_collection_as_mapping,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ reinterpret_cast<getattrofunc>(pyrna_prop_collection_getattro),
    /*tp_setattro*/ reinterpret_cast<setattrofunc>(pyrna_prop_collection_setattro),
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyRNA, in_weakreflist),
#else
    /*tp_weaklistoffset*/ 0,
#endif
    /*tp_iter*/ static_cast<getiterfunc>(pyrna_prop_collection_iter),
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ pyrna_prop_collection_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr /* Subclassed: see #pyrna_prop_getseters. */,
    /*tp_base*/ &pyrna_prop_Type,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/* only for add/remove/move methods */
static PyTypeObject pyrna_prop_collection_idprop_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_prop_collection_idprop",
    /*tp_basicsize*/ sizeof(BPy_PropertyRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_compare*/ nullptr, /* DEPRECATED. */
    /*tp_repr*/ nullptr,    /* Subclassed, no need to define. */
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyRNA, in_weakreflist),
#else
    /*tp_weaklistoffset*/ 0,
#endif
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ pyrna_prop_collection_idprop_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr /* Subclassed: #pyrna_prop_getseters. */,
    /*tp_base*/ &pyrna_prop_collection_Type,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr, /* Inherited from #pyrna_prop_Type. */
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

static PyObject *pyrna_property_new(PyTypeObject *type, PyObject *args, PyObject * /*kwds*/)
{
  if (PyTuple_GET_SIZE(args) != 1) {
    PyErr_Format(PyExc_TypeError, "bpy_prop.__new__(property): expected a single argument");
    return nullptr;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);

  /* Ignore the special 'PyCapsule' argument used only by internal bpy_rna code. */
  if (!PyCapsule_CheckExact(arg_1)) {
    BPy_PropertyRNA *base = reinterpret_cast<BPy_PropertyRNA *>(arg_1);
    /* Error, invalid type given. */
    if (!PyType_IsSubtype(Py_TYPE(base), &pyrna_prop_Type)) {
      PyErr_Format(
          PyExc_TypeError,
          "bpy_prop.__new__(property): property type '%.200s' is not a subtype of bpy_prop",
          Py_TYPE(base)->tp_name);
      return nullptr;
    }
    /* Same type, simply use the given data. */
    if (Py_TYPE(base) == type) {
      BLI_assert(base->ptr.has_value());
      Py_INCREF(base);
      return reinterpret_cast<PyObject *>(base);
    }
    /* NOTE: Further copy of the 'base' content into the new object will happen in
     * #pyrna_property_init. */
  }

  /* Only allocate the #PyObject data, do not construct/initialize anything else. */
  PyObject *self = type->tp_alloc(type, 0);
  BPy_PropertyRNA *self_property = reinterpret_cast<BPy_PropertyRNA *>(self);
  if (self) {
    self_property->ptr = std::nullopt;
  }
  /* Pass on exception & nullptr if tp_alloc fails. */
  return self;
}

static int pyrna_property_init(PyObject *self, PyObject *args, PyObject * /*kwds*/)
{
  BPy_PropertyRNA *self_property = reinterpret_cast<BPy_PropertyRNA *>(self);

  size_t args_num = PyTuple_GET_SIZE(args);
  if (args_num != 1) {
    PyErr_Format(PyExc_TypeError, "bpy_prop.__init__(self, property): expected a single argument");
    return -1;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);
  const PointerRNA *ptr = nullptr;
  PropertyRNA *prop = nullptr;
  if (PyCapsule_CheckExact(arg_1)) {
    /* `bpy_rna` internal code will call object creation with a PyCapsule argument wrapping up a
     * PointerRNA and PropertyRNA pointers. */
    BPy_PropertyPointerRNA_Reference *pypropptr_rna =
        static_cast<BPy_PropertyPointerRNA_Reference *>(
            PyCapsule_GetPointer(arg_1, BPy_PropertyPointerRNA_capsule_identifier));
    if (pypropptr_rna) {
      ptr = pypropptr_rna->ptr;
      prop = pypropptr_rna->prop;
    }
  }
  else {
    BPy_PropertyRNA *base_property = reinterpret_cast<BPy_PropertyRNA *>(arg_1);

    /* Error, invalid type given. */
    if (!PyType_IsSubtype(Py_TYPE(base_property), &pyrna_prop_Type)) {
      PyErr_Format(
          PyExc_TypeError,
          "bpy_prop.__init__(self, property): property type '%.200s' is not a subtype of bpy_prop",
          Py_TYPE(base_property)->tp_name);
      return -1;
    }
    /* Same object as the 'base' argument (see #pyrna_property_new), nothing to do . */
    if (base_property == self_property) {
      BLI_assert(self_property->ptr.has_value());
      return 0;
    }
    PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(base_property));
    ptr = &base_property->ptr.value();
    prop = base_property->prop;
  }

  self_property->ptr = *ptr;
  self_property->prop = prop;

  if (!PyCapsule_CheckExact(arg_1)) {
    /* Angelo: a property wrapper made from another goes with the same struct. */
    pyrna_pointer_wrapper_attach(self, &self_property->dependent, *self_property->ptr);
    pyrna_watch_detail(self_property->dependent, pyrna_dynamic_property(prop));
  }

  return 0;
}

static void pyrna_property_dealloc(PyObject *self)
{
  /* Save the current exception, if any. */
  PyObject *error_type, *error_value, *error_traceback;
  PyErr_Fetch(&error_type, &error_value, &error_traceback);

  BPy_PropertyRNA *self_property = reinterpret_cast<BPy_PropertyRNA *>(self);
#ifdef USE_WEAKREFS
  if (self_property->in_weakreflist != nullptr) {
    PyObject_ClearWeakRefs(self);
  }
#endif

  pyrna_dependent_detach(&self_property->dependent); /* Angelo: see "Dependent Wrappers". */
  self_property->ptr.~optional();

  Py_TYPE(self)->tp_free(self);

  /* Restore the saved exception. */
  PyErr_Restore(error_type, error_value, error_traceback);
}

static int pyrna_property_array_init(PyObject *self, PyObject *args, PyObject * /*kwds*/)
{
  BPy_PropertyArrayRNA *self_property = reinterpret_cast<BPy_PropertyArrayRNA *>(self);

  size_t args_num = PyTuple_GET_SIZE(args);
  if (args_num != 1) {
    PyErr_Format(PyExc_TypeError,
                 "bpy_prop_array.__init__(self, property): expected a single argument");
    return -1;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);
  const PointerRNA *ptr = nullptr;
  PropertyRNA *prop = nullptr;
  if (PyCapsule_CheckExact(arg_1)) {
    /* `bpy_rna` internal code will call object creation with a PyCapsule argument wrapping up a
     * PointerRNA and PropertyRNA pointers. */
    BPy_PropertyPointerRNA_Reference *pypropptr_rna =
        static_cast<BPy_PropertyPointerRNA_Reference *>(
            PyCapsule_GetPointer(arg_1, BPy_PropertyPointerRNA_capsule_identifier));
    if (pypropptr_rna) {
      ptr = pypropptr_rna->ptr;
      prop = pypropptr_rna->prop;
    }
  }
  else {
    BPy_PropertyArrayRNA *base_property = reinterpret_cast<BPy_PropertyArrayRNA *>(arg_1);

    /* Error, invalid type given. */
    if (!PyType_IsSubtype(Py_TYPE(base_property), &pyrna_prop_array_Type)) {
      PyErr_Format(PyExc_TypeError,
                   "bpy_prop_array.__init__(self, property): property type '%.200s' is not a "
                   "subtype of bpy_prop_array",
                   Py_TYPE(base_property)->tp_name);
      return -1;
    }
    /* Same object as the 'base' argument (see #pyrna_property_new), nothing to do . */
    if (base_property == self_property) {
      BLI_assert(self_property->ptr.has_value());
      return 0;
    }
    PYRNA_PROP_CHECK_INT(reinterpret_cast<BPy_PropertyRNA *>(base_property));
    ptr = &base_property->ptr.value();
    prop = base_property->prop;
  }

  self_property->prop = prop;
  self_property->arraydim = 0;
  self_property->arrayoffset = 0;
  self_property->ptr = *ptr;

  if (!PyCapsule_CheckExact(arg_1)) {
    /* Angelo: an array wrapper made from another goes with the same struct. */
    pyrna_pointer_wrapper_attach(self, &self_property->dependent, *self_property->ptr);
    pyrna_watch_detail(self_property->dependent, pyrna_dynamic_property(prop));
  }

  return 0;
}

#ifdef USE_PYRNA_ITER
/* --- collection iterator: start --- */
/* Wrap RNA collection iterator functions. */
/*
 * RNA_property_collection_begin(...)
 * RNA_property_collection_next(...)
 * RNA_property_collection_end(...)
 */

static PyObject *pyrna_prop_collection_iter_new(PyTypeObject *type,
                                                PyObject * /*args*/,
                                                PyObject * /*kwds*/);
static int pyrna_prop_collection_iter_init(PyObject *self,
                                           PyObject * /*args*/,
                                           PyObject * /*kwds*/);
static void pyrna_prop_collection_iter_dealloc(PyObject *self);

static PyObject *pyrna_prop_collection_iter_next(PyObject *self);

static PyTypeObject pyrna_prop_collection_iter_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_prop_collection_iter",
    /*tp_basicsize*/ sizeof(BPy_PropertyCollectionIterRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ pyrna_prop_collection_iter_dealloc,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ nullptr, /* No need to define, sub-classed. */
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ PyObject_GenericGetAttr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
#  ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyCollectionIterRNA, in_weakreflist),
#  else
    /*tp_weaklistoffset*/ 0,
#  endif
    /*tp_iter*/ PyObject_SelfIter,
    /*tp_iternext*/ pyrna_prop_collection_iter_next,
    /*tp_methods*/ nullptr,
    /*tp_members*/ nullptr,
    /*tp_getset*/ nullptr,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ pyrna_prop_collection_iter_init,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ pyrna_prop_collection_iter_new,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

static PyObject *pyrna_prop_collection_iter_new(PyTypeObject *type,
                                                PyObject *args,
                                                PyObject * /*kwds*/)
{
  if (PyTuple_GET_SIZE(args) != 1) {
    PyErr_Format(PyExc_TypeError,
                 "bpy_prop_collection_iter.__new__(arg): expected a single argument");
    return nullptr;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);
  /* Only accept the special 'PyCapsule' argument used by internal bpy_rna code. */
  if (!PyCapsule_CheckExact(arg_1)) {
    PyErr_Format(PyExc_TypeError,
                 "bpy_prop_collection_iter.__new__(arg): arg type '%.200s' is not a PyCapsule",
                 Py_TYPE(arg_1)->tp_name);
    return nullptr;
  }

  /* Only allocate the #PyObject data, do not construct/initialize anything else. */
  PyObject *self = type->tp_alloc(type, 0);
  BPy_PropertyCollectionIterRNA *self_prop_iter =
      reinterpret_cast<BPy_PropertyCollectionIterRNA *>(self);
  if (self_prop_iter) {
    self_prop_iter->iter = std::nullopt;
  }

  return self;
}

static int pyrna_prop_collection_iter_init(PyObject *self, PyObject *args, PyObject * /*kwds*/)
{
  BPy_PropertyCollectionIterRNA *self_prop_iter =
      reinterpret_cast<BPy_PropertyCollectionIterRNA *>(self);

  size_t args_num = PyTuple_GET_SIZE(args);
  if (args_num != 1) {
    PyErr_Format(
        PyExc_TypeError,
        "bpy_prop_collection_iter.__init__(self, arg): expected at most a single argument");
    return -1;
  }

  PyObject *arg_1 = PyTuple_GET_ITEM(args, 0);
  const PointerRNA *ptr = nullptr;
  PropertyRNA *prop = nullptr;
  if (PyCapsule_CheckExact(arg_1)) {
    /* `bpy_rna` internal code will call object creation with a PyCapsule argument wrapping up a
     * PointerRNA and PropertyRNA pointers. */
    BPy_PropertyPointerRNA_Reference *pypropptr_rna =
        static_cast<BPy_PropertyPointerRNA_Reference *>(
            PyCapsule_GetPointer(arg_1, BPy_PropertyPointerRNA_capsule_identifier));
    if (pypropptr_rna) {
      ptr = pypropptr_rna->ptr;
      prop = pypropptr_rna->prop;
    }
  }
  else {
    PyErr_Format(
        PyExc_TypeError,
        "bpy_prop_collection_iter.__init__(self, arg): arg type '%.200s' is not a PyCapsule",
        Py_TYPE(arg_1)->tp_name);
  }

  if (!ptr || !prop) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_TypeError, "invalid RNA collection");
    }
    return -1;
  }
  if (self_prop_iter->iter.has_value()) {
    RNA_property_collection_end(&self_prop_iter->iter.value());
    self_prop_iter->iter.reset();
  }
  self_prop_iter->iter = CollectionPropertyIterator();
  RNA_property_collection_begin(
      const_cast<PointerRNA *>(ptr), prop, &self_prop_iter->iter.value());

  return 0;
}

static void pyrna_prop_collection_iter_dealloc(PyObject *self)
{
  /* Save the current exception, if any. */
  PyObject *error_type, *error_value, *error_traceback;
  PyErr_Fetch(&error_type, &error_value, &error_traceback);

  BPy_PropertyCollectionIterRNA *self_property = reinterpret_cast<BPy_PropertyCollectionIterRNA *>(
      self);
#  ifdef USE_WEAKREFS
  if (self_property->in_weakreflist != nullptr) {
    PyObject_ClearWeakRefs(self);
  }
#  endif

  pyrna_dependent_detach(&self_property->dependent);
  mem_lifetime::clear(self_property->cursor_watch);
  mem_lifetime::clear(self_property->storage_watch);
  mem_lifetime::clear(self_property->yielded_watch);

  if (self_property->iter.has_value()) {
    RNA_property_collection_end(&self_property->iter.value());
    self_property->iter.reset();
  }

  Py_TYPE(self)->tp_free(self);

  /* Restore the saved exception. */
  PyErr_Restore(error_type, error_value, error_traceback);
}

/**
 * Angelo: watch an item an iterator will read or has handed out: #pyrna_watch_pointer, and an ID too (that helper
 * leaves IDs to their shared wrapper, which an iterator about to make a wrapper of a freed ID never reaches).
 * Returns whether the item's attribute layout matters, as #pyrna_watch_pointer does.
 */
static bool pyrna_watch_iter_item(mem_lifetime::Watch &watch, PointerRNA &item)
{
  const bool mode_sensitive = pyrna_watch_pointer(watch, item);
  if (!watch.address && item.data && item.data == item.owner_id &&
      !pyrna_id_data_is_transferred(item.owner_id))
  {
    mem_lifetime::set(watch, item.data);
  }
  return mode_sensitive;
}

/**
 * Angelo: watch what the next step reads (#BPy_PropertyCollectionIterRNA): the cursor item, and the
 * native iterator's storage when it is not the cursor's own address (a link before its item, an array
 * slot holding a pointer to it). Called whenever the native cursor moves.
 */
static void pyrna_prop_collection_iter_watch_cursor(BPy_PropertyCollectionIterRNA *self)
{
  if (!self->iter || !self->iter->valid) {
    self->cursor_attribute_mode_sensitive = false;
    mem_lifetime::clear(self->cursor_watch);
    mem_lifetime::clear(self->storage_watch);
    mem_lifetime::clear(self->yielded_watch);
    return;
  }
  self->cursor_attribute_mode_sensitive = pyrna_watch_iter_item(self->cursor_watch, self->iter->ptr);
  const void *storage = self->iter->storage;
  if (storage && self->cursor_watch.address == uintptr_t(storage)) {
    storage = nullptr; /* Already watched as the cursor. */
  }
  mem_lifetime::set(self->storage_watch, storage);
}

/**
 * \param head: the shared wrapper the collection's wrapper depends on (its validity was checked),
 * so the iterator goes with the same struct without reading its owner again.
 */
static PyObject *pyrna_prop_collection_iter_CreatePyObject(PointerRNA *ptr,
                                                           PropertyRNA *prop,
                                                           PyObject *head)
{
  /* Pass the PointerRNA and PropertyRNA to `__new__`/`__init__` functions as an opaque PyCapsule
   * object. */
  BPy_PropertyPointerRNA_Reference prop_ptr{ptr, prop};
  PyObject *pypropptr_rna = PyCapsule_New(
      &prop_ptr, BPy_PropertyPointerRNA_capsule_identifier, nullptr);

  PyObject *self = PyObject_CallOneArg(
      reinterpret_cast<PyObject *>(&pyrna_prop_collection_iter_Type), pypropptr_rna);
  Py_DECREF(pypropptr_rna);
  if (self == nullptr) {
    return nullptr;
  }
  BPy_PropertyCollectionIterRNA *self_property = reinterpret_cast<BPy_PropertyCollectionIterRNA *>(
      self);
  BLI_assert(self_property->iter.has_value());

  /* Angelo: the iteration ends when the collection's owner is freed ("Dependent Wrappers"). */
  pyrna_dependent_attach(head ? reinterpret_cast<BPy_StructRNA *>(head) :
                                pyrna_root_shared_wrapper(*ptr),
                         self,
                         &self_property->dependent,
                         BPyRNA_DependentLink::Kind::CollectionIterator);
  self_property->dependent.object = self;
  self_property->dependent.kind = BPyRNA_DependentLink::Kind::CollectionIterator;
  pyrna_pointer_watches_set(self_property->dependent, *ptr);
  pyrna_watch_detail(self_property->dependent, pyrna_dynamic_property(prop));
  pyrna_prop_collection_iter_watch_cursor(self_property);

#  ifdef USE_WEAKREFS
  self_property->in_weakreflist = nullptr;
#  else
  UNUSED_VARS_NDEBUG(self_property);
#  endif

  return self;
}

/**
 * Angelo: the collection's owner is being freed (its memory is still valid): end the iteration
 * now, so the next step raises ReferenceError instead of reading freed memory.
 */
static void pyrna_prop_collection_iter_owner_freed(BPy_PropertyCollectionIterRNA *self)
{
  /* An iteration that already ended reads nothing more: it stays ended (StopIteration), as in stock.
   * A loop body that removes the last item can free its owner (an Action group left empty). */
  const bool finished = !self->iter.has_value() || !self->iter->valid;
  self->cursor_attribute_mode_sensitive = false;
  mem_lifetime::clear(self->cursor_watch);
  mem_lifetime::clear(self->storage_watch);
  mem_lifetime::clear(self->yielded_watch);
  if (self->iter.has_value()) {
    RNA_property_collection_end(&self->iter.value());
    self->iter.reset();
  }
  self->owner_freed = !finished;
}

static PyObject *pyrna_prop_collection_iter(PyObject *self)
{
  BPy_PropertyRNA *self_property = reinterpret_cast<BPy_PropertyRNA *>(self);
  PYRNA_PROP_CHECK_OBJ(self_property);
  return pyrna_prop_collection_iter_CreatePyObject(
      &self_property->ptr.value(), self_property->prop, self_property->dependent.head);
}

/**
 * Angelo: the native iterator's storage was retired while the item under its cursor may live (a
 * pointer array that `remove()` reallocated, the link of an item unlinked from a list). The old
 * storage is never read again: a fresh walk of the live collection finds the cursor item by identity
 * (address and type, compared, never dereferenced) and the iteration continues from it. False, so the
 * iterator raises, when the storage was the cursor item itself, or the item is not in the collection
 * now, or is in it more than once (a pointer array may hold an ID twice: which one is ambiguous).
 */
static bool pyrna_prop_collection_iter_reseek(BPy_PropertyCollectionIterRNA *self)
{
  CollectionPropertyIterator &old = self->iter.value();
  if (old.storage == old.ptr.data) {
    return false;
  }
  const void *data = old.ptr.data;
  const StructRNA *type = old.ptr.type;
  PointerRNA parent = old.parent;
  PropertyRNA *prop = old.prop;
  if (old.ptr.owner_id == data) {
    /* Only an ID can be in a collection twice (a pointer array's slots): count first. Any other
     * struct has one place, so the walk below stops at it, and a loop that removes every item
     * re-finds its cursor near the start each time instead of walking the whole collection. */
    int matches = 0;
    CollectionPropertyIterator walk;
    for (RNA_property_collection_begin(&parent, prop, &walk); walk.valid && matches < 2;
         RNA_property_collection_next(&walk))
    {
      matches += (walk.ptr.data == data && walk.ptr.type == type);
    }
    RNA_property_collection_end(&walk);
    if (matches != 1) {
      return false;
    }
  }
  CollectionPropertyIterator fresh;
  RNA_property_collection_begin(&parent, prop, &fresh);
  while (fresh.valid && !(fresh.ptr.data == data && fresh.ptr.type == type)) {
    RNA_property_collection_next(&fresh);
  }
  if (!fresh.valid) {
    RNA_property_collection_end(&fresh);
    return false; /* Not in the collection now. */
  }
  RNA_property_collection_end(&old);
  self->iter = fresh;
  mem_lifetime::clear(self->yielded_watch);
  pyrna_prop_collection_iter_watch_cursor(self);
  return true;
}

static bool pyrna_prop_collection_iter_valid(BPy_PropertyCollectionIterRNA *self_property)
{
  pyrna_dependent_check(self_property->dependent);
  /* Only what the next step reads ends the iteration: the owner (above), the cursor item and the
   * storage the native iterator reads to reach it. The item already returned may be gone (applied
   * or removed in the loop body): the cursor moved past it before it was returned, so the iteration
   * goes on from the cursor, as in stock. */
  const bool backing_changed = self_property->iter &&
                               !pyrna_attribute_backing_matches(
                                   self_property->iter->parent.owner_id,
                                   self_property->cursor_watch,
                                   self_property->cursor_attribute_mode_sensitive);
  if (mem_lifetime::expired(self_property->cursor_watch) || backing_changed ||
      ((mem_lifetime::expired(self_property->storage_watch) ||
        mem_lifetime::expired(self_property->yielded_watch)) &&
       !(self_property->iter && pyrna_prop_collection_iter_reseek(self_property))))
  {
    pyrna_dependent_detach(&self_property->dependent);
    pyrna_dependent_invalidate(&self_property->dependent);
    self_property->owner_freed = true; /* Retired here: it raises, also once its cursor ended. */
  }
  if (self_property->owner_freed) {
    PyErr_SetString(PyExc_ReferenceError,
                    "bpy_prop_collection_iter: the collection's data has been removed");
    return false;
  }
  return true;
}

static PyObject *pyrna_prop_collection_iter_next(PyObject *self)
{
  BPy_PropertyCollectionIterRNA *self_property = reinterpret_cast<BPy_PropertyCollectionIterRNA *>(
      self);
  if (!pyrna_prop_collection_iter_valid(self_property)) {
    return nullptr;
  }
  /* A finished iteration has already been ended (below): it stays finished. */
  if (!self_property->iter.has_value() || self_property->iter->valid == false) {
    /* Free collection iterator immediately before tp_dealloc, to break cycles the GC can not
     * solve, between e.g. USE_PYRNA_STRUCT_REFERENCE and RNA_DepsgraphIterator.py_instance. */
    if (self_property->iter.has_value()) {
      pyrna_dependent_detach(&self_property->dependent);
      mem_lifetime::clear(self_property->cursor_watch);
      mem_lifetime::clear(self_property->storage_watch);
      mem_lifetime::clear(self_property->yielded_watch);
      self_property->cursor_attribute_mode_sensitive = false;
      RNA_property_collection_end(&self_property->iter.value());
      self_property->iter.reset();
    }
    PyErr_SetNone(PyExc_StopIteration);
    return nullptr;
  }

  const void *cursor_data = self_property->iter->ptr.data;
  const StructRNA *cursor_type = self_property->iter->ptr.type;
  bool python_called = false;
  PyObject *iter_data = pyrna_struct_CreatePyObject_ex(&self_property->iter->ptr, &python_called);
  if (!iter_data) {
    return nullptr;
  }
  if (python_called) {
    if (!pyrna_prop_collection_iter_valid(self_property)) {
      Py_DECREF(iter_data);
      return nullptr;
    }
    if (!self_property->iter || !self_property->iter->valid ||
        self_property->iter->ptr.data != cursor_data ||
        self_property->iter->ptr.type != cursor_type)
    {
      /* A custom constructor can reenter and advance or exhaust this same iterator. */
      pyrna_dependent_detach(&self_property->dependent);
      pyrna_dependent_invalidate(&self_property->dependent);
      self_property->owner_freed = true; /* Retired: later steps raise too, even once drained. */
      Py_DECREF(iter_data);
      PyErr_SetString(PyExc_ReferenceError, "RNA collection cursor changed during construction");
      return nullptr;
    }
  }

#  ifdef USE_PYRNA_STRUCT_REFERENCE
  if (iter_data) { /* Unlikely, but may fail. */
    BPy_StructRNA *iter_data_struct = reinterpret_cast<BPy_StructRNA *>(iter_data);
    if (iter_data != Py_None) {
      /* hold a reference to the iterator since it may have
       * allocated memory `pyrna` needs. eg: introspecting dynamic enum's. */
      /* TODO: we could have an API call to know if this is
       * needed since most collections don't */
      pyrna_struct_reference_set(iter_data_struct, self);
    }
  }
#  endif /* !USE_PYRNA_STRUCT_REFERENCE */

  /* An iterator that tracks its storage has it set at every valid position; one that does not (a
   * custom iterator, a snapshot it owns) can read items ahead that go with this one, so the returned
   * item is watched. Known before the step, so tracked iterators copy nothing. */
  std::optional<PointerRNA> returned;
  if (!self_property->iter->storage) {
    returned = self_property->iter->ptr;
  }
  RNA_property_collection_next(&self_property->iter.value());
  pyrna_prop_collection_iter_watch_cursor(self_property);
  if (returned && self_property->iter->valid) {
    pyrna_watch_iter_item(self_property->yielded_watch, *returned);
  }
  else {
    mem_lifetime::clear(self_property->yielded_watch);
  }

  return iter_data;
}

/* --- collection iterator: end --- */
#endif /* !USE_PYRNA_ITER */

/** \} */

/*-----------------------BPy_PropertyRNA method def------------------------------*/

/* -------------------------------------------------------------------- */
/** \name BPY RNA Function
 * \{ */

static void pyrna_func_dealloc(PyObject *self);

PyTypeObject pyrna_func_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "bpy_func",
    /*tp_basicsize*/ sizeof(BPy_FunctionRNA),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ pyrna_func_dealloc,
    /*tp_vectorcall_offset*/ offsetof(BPy_FunctionRNA, vectorcall),
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(pyrna_func_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ PyVectorcall_Call,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_VECTORCALL,
    /*tp_doc*/ nullptr,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
#ifdef USE_WEAKREFS
    /*tp_weaklistoffset*/ offsetof(BPy_PropertyRNA, in_weakreflist),
#else
    /*tp_weaklistoffset*/ 0,
#endif
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ nullptr,
    /*tp_members*/ nullptr,
    /*tp_getset*/ pyrna_func_getseters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

static PyObject *pyrna_func_CreatePyObject(const PointerRNA *ptr, FunctionRNA *func)
{
  PyObject *self = pyrna_func_Type.tp_alloc(&pyrna_func_Type, 0);
  BPy_FunctionRNA *pyfunc = reinterpret_cast<BPy_FunctionRNA *>(self);
  if (pyfunc) {
    pyfunc->func = func;
    pyfunc->ptr = *ptr;
    pyfunc->vectorcall = pyrna_func_vectorcall;
  }

  if (!pyfunc) {
    PyErr_SetString(PyExc_MemoryError, "couldn't create bpy_func object");
    return nullptr;
  }

  BLI_assert(pyfunc->ptr.has_value());
  /* Angelo: a bound function goes with the struct it is bound to. */
  pyrna_pointer_wrapper_attach(self, &pyfunc->dependent, *pyfunc->ptr);
  pyrna_watch_detail(
      pyfunc->dependent,
      pyfunc->func && (RNA_function_flag(pyfunc->func) & FUNC_RUNTIME) ? pyfunc->func : nullptr,
      mem_lifetime::Source::Explicit);

  return reinterpret_cast<PyObject *>(pyfunc);
}

static void pyrna_func_dealloc(PyObject *self)
{
  /* Save the current exception, if any. */
  PyObject *error_type, *error_value, *error_traceback;
  PyErr_Fetch(&error_type, &error_value, &error_traceback);

  BPy_FunctionRNA *self_func = reinterpret_cast<BPy_FunctionRNA *>(self);

#ifdef USE_WEAKREFS
  if (self_func->in_weakreflist != nullptr) {
    PyObject_ClearWeakRefs(self);
  }
#endif

  pyrna_dependent_detach(&self_func->dependent); /* Angelo: see "Dependent Wrappers". */
  self_func->ptr.~optional();

  Py_TYPE(self)->tp_free(self);

  /* Restore the saved exception. */
  PyErr_Restore(error_type, error_value, error_traceback);
}

/** \} */

static void pyrna_subtype_set_rna(PyObject *newclass, StructRNA *srna)
{
  Py_INCREF(newclass);

  if (PyObject *oldclass = static_cast<PyObject *>(RNA_struct_py_type_get(srna))) {
    PyC_ObSpit("RNA WAS SET - ", oldclass);
    Py_DECREF(oldclass);
  }
  RNA_struct_py_type_set(srna, static_cast<void *>(newclass)); /* Store for later use */

  /* Not 100% needed, but useful,
   * having an instance within a type looks wrong, but this instance _is_ an RNA type. */

  /* Python deals with the circular reference. */
  PointerRNA ptr = RNA_pointer_create_discrete(nullptr, RNA_Struct, srna);

  /* NOTE: using `pyrna_struct_CreatePyObject(&ptr)` is close to what is needed,
   * however the it isn't correct because the result of:
   * `type(bpy.types.Object.bl_rna) == bpy.types.Object`.
   * In this case the type of `bl_rna` should be `bpy.types.Struct`.
   * This is passed in explicitly, while #pyrna_struct_CreatePyObject could
   * take this as an argument it's such a corner case that using a lower level
   * function that takes the type is preferable. */
  {
    BLI_assert(RNA_struct_instance(&ptr) == nullptr);
    PyTypeObject *tp = reinterpret_cast<PyTypeObject *>(pyrna_srna_Subtype(RNA_Struct));
    PyObject *item = pyrna_struct_CreatePyObject_from_type(&ptr, tp, nullptr);
    Py_DECREF(tp); /* `srna` owns, can't hold a reference. */

    /* NOTE: must set the class not the `__dict__`
     * else the internal slots are not updated correctly. */
    if (item && (srna->flag & STRUCT_RUNTIME)) {
      auto *wrapper = reinterpret_cast<BPy_StructRNA *>(item);
      pyrna_pointer_wrapper_attach(item, &wrapper->dependent, *wrapper->ptr);
    }
    PyObject_SetAttr(newclass, bpy_intern_str_bl_rna, item);
    Py_DECREF(item);
  }

  /* Add `staticmethod` and `classmethod` functions. */
  {
    const PointerRNA func_ptr = {nullptr, srna, nullptr};
    Span<std::unique_ptr<FunctionRNA>> lb = RNA_struct_type_functions(srna);
    for (const std::unique_ptr<FunctionRNA> &link : lb) {
      FunctionRNA *func = link.get();
      const int flag = RNA_function_flag(func);
      if ((flag & FUNC_NO_SELF) &&         /* Is `staticmethod` or `classmethod`. */
          (flag & FUNC_REGISTER) == false) /* Is not for registration. */
      {
        /* We may want to set the type of this later. */
        PyObject *func_py = pyrna_func_CreatePyObject(&func_ptr, func);
        PyObject_SetAttrString(newclass, RNA_function_identifier(func), func_py);
        Py_DECREF(func_py);
      }
    }
  }

  /* Done with RNA instance. */
}

/**
 * \return borrowed reference.
 */
static PyObject *pyrna_srna_PyBase(StructRNA *srna)
{
  /* Assume RNA_struct_py_type_get(srna) was already checked. */
  StructRNA *base;

  PyObject *py_base = nullptr;

  /* Get the base type. */
  base = RNA_struct_base(srna);

  if (base && base != srna) {
    // printf("debug subtype %s %p\n", RNA_struct_identifier(srna), srna);
    py_base = pyrna_srna_Subtype(base);  //, bpy_types_dict);
    if (!py_base) {
      return nullptr;
    }
    Py_DECREF(py_base);                  /* `srna` owns, this is only to pass as an argument. */
  }

  if (py_base == nullptr) {
    py_base = reinterpret_cast<PyObject *>(&pyrna_struct_Type);
  }

  return py_base;
}

/**
 * Check if we have a native Python subclass, use it when it exists
 * return a borrowed reference.
 */
void BPY_rna_types_dict_set(PyObject *dict)
{
  bpy_types_dict = dict; /* Borrow. */
}

/**
 * Return the #PyTypeObject or null,
 *
 * \return borrowed reference.
 */
static PyObject *pyrna_srna_ExternalType(StructRNA *srna)
{
  BLI_assert(bpy_types_dict);

  const char *idname = RNA_struct_identifier(srna);
  PyObject *newclass = PyDict_GetItemString(bpy_types_dict, idname);

  /* Sanity check, could skip this unless in debug mode. */
  if (newclass) {
    PyObject *base_compare = pyrna_srna_PyBase(srna);
    if (!base_compare) {
      return nullptr;
    }
    /* Can't do this because it gets super-classes values! */
    // PyObject *slots = PyObject_GetAttrString(newclass, "__slots__");
    /* Can do this, but faster not to. */
    // PyObject *bases = PyObject_GetAttrString(newclass, "__bases__");
    PyObject *tp_bases = (reinterpret_cast<PyTypeObject *>(newclass))->tp_bases;
    PyObject *tp_slots = PyDict_GetItem((reinterpret_cast<PyTypeObject *>(newclass))->tp_dict,
                                        bpy_intern_str___slots__);

    if (tp_slots == nullptr) {
      CLOG_ERROR(
          BPY_LOG_RNA, "expected class '%s' to have __slots__ defined, see _bpy_types.py", idname);
      newclass = nullptr;
    }
    else if (PyTuple_GET_SIZE(tp_bases)) {
      PyObject *base = PyTuple_GET_ITEM(tp_bases, 0);

      if (base_compare != base) {
        char pyob_info[256];
        PyC_ObSpitStr(pyob_info, sizeof(pyob_info), base_compare);
        CLOG_ERROR(BPY_LOG_RNA,
                   "incorrect subclassing of SRNA '%s', expected '%s', see _bpy_types.py",
                   idname,
                   pyob_info);
        newclass = nullptr;
      }
      else {
        CLOG_TRACE(BPY_LOG_RNA, "SRNA sub-classed: '%s'", idname);
      }
    }
  }

  return newclass;
}

static bool angelo_exact_hook_changed(PyTypeObject *type, PyTypeObject *base, const char *hook)
{
  PyObject *name = PyUnicode_InternFromString(hook);
  if (!name) {
    return true;
  }
  const bool changed = _PyType_Lookup(type, name) != _PyType_Lookup(base, name);
  Py_DECREF(name);
  return changed;
}

/**
 * Return the #PyTypeObject or null with an exception set.
 *
 * \return new reference.
 */
static PyObject *pyrna_srna_Subtype(StructRNA *srna)
{
  PyObject *newclass = nullptr;

  /* Stupid/simple case. */
  if (srna == nullptr) {
    newclass = nullptr; /* Nothing to do. */
  } /* The class may have already been declared & allocated. */
  else if ((newclass = static_cast<PyObject *>(RNA_struct_py_type_get(srna)))) {
    /* Add a reference for the return value. */
    Py_INCREF(newclass);
  } /* Check if `_bpy_types.py` module has the class defined in it. */
  else if ((newclass = pyrna_srna_ExternalType(srna))) {
    pyrna_subtype_set_rna(newclass, srna);
    /* Add a reference for the return value. */
    Py_INCREF(newclass);
  } /* Create a new class instance with the C API
     * mainly for the purposing of matching the C/RNA type hierarchy. */
  else {
    /* subclass equivalents
     * - class myClass(myBase):
     *     some = 'value' # or ...
     * - myClass = type(
     *       name='myClass',
     *       bases=(myBase,), dict={'__module__': 'bpy.types', '__slots__': ()}
     *   )
     */

    /* Assume `RNA_struct_py_type_get(srna)` was already checked. */
    PyObject *py_base = PyErr_Occurred() ? nullptr : pyrna_srna_PyBase(srna);
    if (!py_base) {
      return nullptr;
    }
    StructRNA *base = angelo_exact_read_active ? RNA_struct_base(srna) : nullptr;
    if (base && (base->flag & STRUCT_RUNTIME)) {
      auto *base_type = reinterpret_cast<PyTypeObject *>(py_base);
      PyTypeObject *compiled_base = angelo_exact_compiled_base(base);
      PyTypeObject *meta = Py_TYPE(base_type);
      PyTypeObject *compiled_meta = Py_TYPE(compiled_base);
      if (meta->tp_new != compiled_meta->tp_new ||
          angelo_exact_hook_changed(meta, compiled_meta, "__new__") ||
          meta->tp_setattro != compiled_meta->tp_setattro ||
          angelo_exact_hook_changed(meta, compiled_meta, "__setattr__") ||
          angelo_exact_hook_changed(base_type, compiled_base, "__init_subclass__"))
      {
        if (!PyErr_Occurred()) {
          angelo_exact_read_refuse(srna);
        }
        return nullptr;
      }
    }
    PyObject *metaclass;
    const char *idname = RNA_struct_identifier(srna);

/* Remove `__doc__` for now because we don't need it to generate docs. */
#if 0
    const char *descr = RNA_struct_ui_description(srna);
    if (!descr) {
      descr = "(no docs)";
    }
#endif

    if (RNA_struct_system_idprops_check(srna) &&
        !PyObject_IsSubclass(py_base,
                             reinterpret_cast<PyObject *>(&pyrna_struct_meta_idprop_Type)))
    {
      metaclass = reinterpret_cast<PyObject *>(&pyrna_struct_meta_idprop_Type);
    }
    else {
      metaclass = reinterpret_cast<PyObject *>(&PyType_Type);
    }

/* Always use O not N when calling, N causes refcount errors. */
#if 0
    newclass = PyObject_CallFunction(
        metaclass, "s(O) {sss()}", idname, py_base, "__module__", "bpy.types", "__slots__");
#else
    {
      /* Longhand of the call above. */
      PyObject *args, *item, *value;
      int ok;

      args = PyTuple_New(3);

      /* arg[0] (name=...) */
      PyTuple_SET_ITEM(args, 0, PyUnicode_FromString(idname));

      /* arg[1] (bases=...) */
      PyTuple_SET_ITEM(args, 1, item = PyTuple_New(1));
      PyTuple_SET_ITEM(item, 0, Py_NewRef(py_base));

      /* arg[2] (dict=...) */
      PyTuple_SET_ITEM(args, 2, item = PyDict_New());
      ok = PyDict_SetItem(item, bpy_intern_str___module__, bpy_intern_str_bpy_types);
      BLI_assert(ok != -1);
      ok = PyDict_SetItem(item, bpy_intern_str___slots__, value = PyTuple_New(0));
      Py_DECREF(value);
      BLI_assert(ok != -1);

      newclass = PyObject_CallObject(metaclass, args);
      Py_DECREF(args);

      (void)ok;
    }
#endif

    /* Newclass will now have 2 ref's, ???,
     * probably 1 is internal since #Py_DECREF here segfaults. */

    // PyC_ObSpit("new class ref", newclass);

    if (newclass) {
      /* srna owns one, and the other is owned by the caller. */
      pyrna_subtype_set_rna(newclass, srna);
    }
    else {
      /* This should not happen. */
      CLOG_ERROR(BPY_LOG_RNA, "failed to register '%s'", idname);
      PyErr_Print();
    }
  }

  return newclass;
}

/**
 * Use for sub-typing so we know which SRNA is used for a #PointerRNA.
 */
static StructRNA *srna_from_ptr(const PointerRNA *ptr)
{
  if (ptr->type == RNA_Struct) {
    return static_cast<StructRNA *>(ptr->data);
  }

  return ptr->type;
}

/**
 * \return new reference.
 */
static PyObject *pyrna_struct_Subtype(PointerRNA *ptr)
{
  return pyrna_srna_Subtype(srna_from_ptr(ptr));
}

/*-----------------------CreatePyObject---------------------------------*/

static bool angelo_exact_wrapper_slots_allowed(StructRNA *type,
                                              PyTypeObject *py_type,
                                              PyTypeObject *compiled_base)
{
  if (compiled_base && !program_wrapper_slots_readable(py_type, compiled_base)) {
    if (!PyErr_Occurred()) {
      angelo_exact_read_refuse(type);
    }
    return false;
  }
  return true;
}

/**
 * A lower level version of #pyrna_struct_CreatePyObject,
 * use this when type (`tp`) needs to be set to a non-standard value.
 *
 * \return new reference.
 */
static PyObject *pyrna_struct_CreatePyObject_from_type(const PointerRNA *ptr,
                                                       PyTypeObject *tp,
                                                       bool *source_removed,
                                                       PyObject **construction_capsule)
{
  BPy_StructRNA *pyrna = nullptr;
  /* RNA_Struct wrappers can use the class of the declaration they describe (e.g. fixed_type).
   * Its native provenance is what matters, including for Blender's bundled Python classes. */
  StructRNA *type = angelo_exact_read_active ? srna_from_ptr(ptr) : nullptr;
  PyTypeObject *compiled_base = type && (type->flag & STRUCT_RUNTIME) ?
                                    angelo_exact_compiled_base(type) :
                                    nullptr;
  if (tp && !angelo_exact_wrapper_slots_allowed(type, tp, compiled_base)) {
    return nullptr;
  }
  if (tp && (compiled_base ||
             (ELEM(Py_TYPE(tp), &PyType_Type, &pyrna_struct_meta_idprop_Type) &&
              tp->tp_new == pyrna_struct_new && tp->tp_init == pyrna_struct_init &&
              tp->tp_alloc == PyType_GenericAlloc && !(tp->tp_flags & Py_TPFLAGS_IS_ABSTRACT))))
  {
    /* Python 3.13's generic allocator schedules GC; it does not call Python.
     * Custom allocators, constructors and metaclasses use the guarded capsule path. */
    pyrna = reinterpret_cast<BPy_StructRNA *>(tp->tp_alloc(tp, 0));
    if (pyrna) {
      std::construct_at(&pyrna->ptr, *ptr);
    }
  }
  else {
    if (angelo_exact_read_active && (!tp || compiled_base)) {
      if (!PyErr_Occurred()) {
        angelo_exact_read_refuse(type ? type : ptr->type);
      }
      return nullptr;
    }
    if (!tp) {
      CLOG_WARN(BPY_LOG_RNA, "could not make type '%s'", RNA_struct_identifier(ptr->type));
      tp = &pyrna_struct_Type;
    }
    auto *context = new BPyRNA_ConstructionContext(*ptr);
    PyObject *capsule = PyCapsule_New(
        &context->ptr, BPy_capsule_PointerRNA_identifier, pyrna_construction_capsule_free);
    if (!capsule) {
      delete context;
      return nullptr;
    }
    PyCapsule_SetContext(capsule, context);
    pyrna = reinterpret_cast<BPy_StructRNA *>(
        PyObject_CallOneArg(reinterpret_cast<PyObject *>(tp), capsule));
    /* A constructor can return normally after retiring its input. Never publish that
     * wrapper or touch its old instance slot, even when it did not access self again. */
    if (!context->guard.check()) {
      if (source_removed) {
        *source_removed = true;
      }
      Py_CLEAR(pyrna);
    }
    else if (pyrna) {
      if (!BPy_StructRNA_Check(pyrna) || !pyrna->ptr.has_value()) {
        PyErr_SetString(PyExc_TypeError, "RNA constructor did not initialize a bpy_struct");
        Py_CLEAR(pyrna);
      }
      else if (pyrna_struct_validity_check(pyrna) == -1) {
        Py_CLEAR(pyrna);
      }
    }
    if (pyrna && construction_capsule) {
      *construction_capsule = capsule;
    }
    else {
      Py_DECREF(capsule);
    }
  }

#ifdef USE_PYRNA_STRUCT_REFERENCE
  /* #PyType_GenericAlloc will have set tracking.
   * We only want tracking when `StructRNA.reference` has been set. */
  if (pyrna != nullptr) {
    PyObject_GC_UnTrack(pyrna);
  }
#endif

#ifdef USE_WEAKREFS
  if (pyrna != nullptr) {
    pyrna->in_weakreflist = nullptr;
  }
#endif

  BLI_assert(pyrna == nullptr || pyrna->ptr.has_value());
  if (pyrna == nullptr) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_MemoryError, "couldn't create bpy_struct object");
    }
    return nullptr;
  }

#ifdef PYRNA_FREE_SUPPORT
  pyrna->freeptr = false;
#endif

#ifdef USE_PYRNA_STRUCT_REFERENCE
  pyrna->reference = nullptr;
#endif

  // PyC_ObSpit("NewStructRNA: ", (PyObject *)pyrna);

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
  if (ptr->owner_id) {
    id_weakref_pool_add(ptr->owner_id, (BPy_DummyPointerRNA *)pyrna);
  }
#endif

  return reinterpret_cast<PyObject *>(pyrna);
}

static PyObject *pyrna_struct_CreatePyObject_ex(PointerRNA *ptr, bool *r_python_called)
{
  /* NOTE: don't rely on this to return None since nullptr data with a valid type can often crash.
   * Operator RNA can have null data with a type set; only treat untyped pointers as None. */
  if (!ptr->has_type()) {
    Py_RETURN_NONE;
  }

  BPy_StructRNA *pyrna = nullptr;
  BPy_StructRNA *replaced = nullptr;
  std::optional<mem_lifetime::Watch> replaced_slot;
  BLI_SCOPED_DEFER([&]() {
    if (replaced_slot) {
      mem_lifetime::clear(*replaced_slot);
    }
  });

  /* NOTE(@ideasman42): New in 2.8x, since not many types support instancing
   * we may want to use a flag to avoid looping over all classes. */
  void **instance = *ptr ? RNA_struct_instance(ptr) : nullptr;
  if (instance && *instance) {
    pyrna = static_cast<BPy_StructRNA *>(*instance);
    if (angelo_exact_read_active) {
      StructRNA *type = srna_from_ptr(&*pyrna->ptr);
      if (type && (type->flag & STRUCT_RUNTIME) &&
          !angelo_exact_wrapper_slots_allowed(
              type, Py_TYPE(pyrna), angelo_exact_compiled_base(type)))
      {
        return nullptr;
      }
    }

    /* Refine may have changed types after the first instance was created. */
    if (ptr->type == pyrna->ptr->type) {
      Py_INCREF(pyrna);
      return reinterpret_cast<PyObject *>(pyrna);
    }

    /* Existing users will need to use 'type_recast' method.
     * Angelo: the replaced wrapper becomes an alias of the new one ("Dependent Wrappers"), so
     * the slot keeps its reference until the new one exists. */
    replaced = pyrna;
    mem_lifetime::set(replaced_slot.emplace(), instance);
    *instance = nullptr;
    /* Continue as if no instance was available. */
  }

  /* Lazy type creation can invoke a base class's __init_subclass__ before the
   * instance constructor. Keep a guarded pointer copy across that rare callback too. */
  std::optional<BPyRNA_ConstructionContext> subtype_context;
  PyObject *existing_type = static_cast<PyObject *>(RNA_struct_py_type_get(srna_from_ptr(ptr)));
  if (!existing_type) {
    subtype_context.emplace(*ptr);
    ptr = &subtype_context->ptr;
  }
  PyTypeObject *tp;
  if (existing_type) {
    /* The common path needs the same new reference as #pyrna_struct_Subtype without repeating
     * its RNA type lookup for every wrapper. */
    Py_INCREF(existing_type);
    tp = reinterpret_cast<PyTypeObject *>(existing_type);
  }
  else {
    tp = reinterpret_cast<PyTypeObject *>(pyrna_struct_Subtype(ptr));
  }
  bool source_removed = subtype_context && !subtype_context->guard.check();
  PyObject *construction_capsule = nullptr;
  BLI_SCOPED_DEFER([&]() { Py_XDECREF(construction_capsule); });
  pyrna = nullptr;
  if (!source_removed) {
    pyrna = reinterpret_cast<BPy_StructRNA *>(
        pyrna_struct_CreatePyObject_from_type(ptr, tp, &source_removed, &construction_capsule));
  }
  BPy_StructRNA *nested = nullptr;
  if (pyrna && replaced_slot && mem_lifetime::expired(*replaced_slot)) {
    source_removed = true;
    PyErr_SetString(PyExc_ReferenceError, "RNA instance was removed during construction");
    Py_CLEAR(pyrna);
  }
  if (pyrna && instance) {
    /* A reentrant lookup can have installed another shared wrapper while Python ran. */
    if (*instance && *instance != pyrna) {
      nested = static_cast<BPy_StructRNA *>(*instance);
      pyrna_struct_dependents_adopt(pyrna, nested);
    }
    /* Publish only after custom Python construction has validated its input. */
    *instance = pyrna;
    Py_INCREF(pyrna);
    pyrna_dependent_watches_clear(pyrna->dependent);
  }
  /* pyrna keeps its type alive on success. On failure the rare slot watch
   * also covers callbacks from destruction of the requested type. */
  Py_XDECREF(tp); /* `srna` owns, can't hold a reference. */

  if (replaced) {
    if (pyrna) {
      pyrna_struct_dependents_adopt(pyrna, replaced);
      /* Release its old slot reference after all native attachment below. */
    }
    else {
      if (source_removed || mem_lifetime::expired(*replaced_slot)) {
        /* The constructor freed the instance slot while it was temporarily empty. */
        BPY_DECREF_RNA_INVALIDATE(replaced);
      }
      else if (*instance) {
        pyrna_struct_dependents_adopt(static_cast<BPy_StructRNA *>(*instance), replaced);
        Py_DECREF(replaced);
      }
      else {
        /* Creation failed while its input stayed live: restore the previous shared wrapper. */
        *instance = replaced;
      }
    }
  }
  if (r_python_called) {
    /* Built-in construction does not execute Python. Root creation and release
     * of replaced roots are rare paths that may invoke custom callbacks too. */
    *r_python_called = subtype_context.has_value() || construction_capsule || replaced || nested ||
                       (pyrna && instance == nullptr && pyrna->ptr->owner_id &&
                        !pyrna->ptr->owner_id->py_instance);
  }
  if (pyrna && instance == nullptr) {
    /* Angelo: a wrapper of a struct without a slot goes with the struct that owns it. */
    pyrna_pointer_wrapper_attach(
        reinterpret_cast<PyObject *>(pyrna), &pyrna->dependent, *pyrna->ptr);
  }
  else if (pyrna && *instance == pyrna && !RNA_struct_is_ID(pyrna->ptr->type) &&
           RNA_struct_register(pyrna->ptr->type) == nullptr)
  {
    /* Angelo: a struct with its own slot (the dependency graph) is its own root. The path that
     * made its one wrapper first must not decide its owner or ancestors: a view layer's graph
     * names the scene as owner, and both outlive the graph (or not) on their own. */
    pyrna->ptr->owner_id = nullptr;
    pyrna->ptr->ancestors.clear();
  }

  Py_XDECREF(nested);
  if (pyrna && replaced) {
    Py_DECREF(replaced);
  }
  if (pyrna && subtype_context && !subtype_context->guard.check()) {
    pyrna_dependent_invalidate(&pyrna->dependent);
    Py_CLEAR(pyrna);
  }
  if (pyrna && construction_capsule) {
    auto *context = static_cast<BPyRNA_ConstructionContext *>(
        PyCapsule_GetContext(construction_capsule));
    if (!context->guard.check() || pyrna_struct_validity_check(pyrna) == -1) {
      pyrna_dependent_invalidate(&pyrna->dependent);
      Py_CLEAR(pyrna);
    }
  }

  return reinterpret_cast<PyObject *>(pyrna);
}

PyObject *pyrna_struct_CreatePyObject(PointerRNA *ptr)
{
  return pyrna_struct_CreatePyObject_ex(ptr, nullptr);
}

PyObject *pyrna_struct_CreatePyObject_with_primitive_support(PointerRNA *ptr)
{
  if (ptr->type == RNA_PrimitiveString) {
    const PrimitiveStringRNA *data = static_cast<const PrimitiveStringRNA *>(ptr->data);
    return PyC_UnicodeFromBytes(data->value);
  }
  if (ptr->type == RNA_PrimitiveInt) {
    const PrimitiveIntRNA *data = static_cast<const PrimitiveIntRNA *>(ptr->data);
    return PyLong_FromLong(data->value);
  }
  if (ptr->type == RNA_PrimitiveFloat) {
    const PrimitiveFloatRNA *data = static_cast<const PrimitiveFloatRNA *>(ptr->data);
    return PyFloat_FromDouble(data->value);
  }
  if (ptr->type == RNA_PrimitiveBoolean) {
    const PrimitiveBooleanRNA *data = static_cast<const PrimitiveBooleanRNA *>(ptr->data);
    return PyBool_FromLong(data->value);
  }
  return pyrna_struct_CreatePyObject(ptr);
}

PyObject *pyrna_prop_CreatePyObject(PointerRNA *ptr, PropertyRNA *prop)
{
  PyTypeObject *type;
  if (RNA_property_array_check(prop)) {
    type = &pyrna_prop_array_Type;
  }
  else if (RNA_property_type(prop) == PROP_COLLECTION) {
    if (RNA_property_flag(prop) & PROP_IDPROPERTY) {
      type = &pyrna_prop_collection_idprop_Type;
    }
    else {
      type = &pyrna_prop_collection_Type;
    }
  }
  else {
    type = &pyrna_prop_Type;
  }

  /* These are fixed built-in types: initialize the same state as their
   * capsule constructors without a Python type call for each temporary view. */
  BPy_PropertyRNA *pyrna = reinterpret_cast<BPy_PropertyRNA *>(type->tp_alloc(type, 0));
  if (pyrna == nullptr) {
    PyErr_SetString(PyExc_MemoryError, "couldn't create BPy_rna object");
    return nullptr;
  }
  std::construct_at(&pyrna->ptr, *ptr);
  pyrna->prop = prop;

#ifdef USE_WEAKREFS
  pyrna->in_weakreflist = nullptr;
#endif

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
  if (ptr->owner_id) {
    id_weakref_pool_add(ptr->owner_id, (BPy_DummyPointerRNA *)pyrna);
  }
#endif

  /* Angelo: a property wrapper (and the mathutils value reading through it) goes with the struct
   * that owns the property ("Dependent Wrappers"). */
  pyrna_pointer_wrapper_attach(
      reinterpret_cast<PyObject *>(pyrna), &pyrna->dependent, *pyrna->ptr);
  pyrna_watch_detail(pyrna->dependent, pyrna_dynamic_property(prop));

  return reinterpret_cast<PyObject *>(pyrna);
}

PyObject *pyrna_id_CreatePyObject(ID *id)
{
  if (id) {
    PointerRNA ptr = RNA_id_pointer_create(id);
    return pyrna_struct_CreatePyObject(&ptr);
  }

  Py_RETURN_NONE;
}

bool pyrna_id_FromPyObject(PyObject *obj, ID **id)
{
  if (pyrna_id_CheckPyObject(obj)) {
    *id = (reinterpret_cast<BPy_StructRNA *>(obj))->ptr->owner_id;
    return true;
  }

  *id = nullptr;
  /* Removed data has a cleared pointer: raise the usual `ReferenceError`. */
  if (BPy_StructRNA_Check(obj)) {
    (void)pyrna_struct_validity_check(reinterpret_cast<BPy_StructRNA *>(obj));
  }
  return false;
}

bool pyrna_id_CheckPyObject(PyObject *obj)
{
  return BPy_StructRNA_Check(obj) && PYRNA_STRUCT_IS_VALID(obj) &&
         RNA_struct_is_ID((reinterpret_cast<BPy_StructRNA *>(obj))->ptr->type);
}

/** #PyC_RNA_AsPointer's check: `value` is a real `bpy_struct` of the RNA type `type_name` or a subtype. */
static void *pyrna_as_pointer_resolve(PyObject *value, const char *type_name)
{
  /* PyC_RNA_AsPointer has already checked the exact Python type name. */
  const StructRNA *srna = RNA_struct_find(type_name);
  if (srna == nullptr) {
    PyErr_Format(PyExc_TypeError, "Invalid %.200s pointer", type_name);
    return nullptr;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(value, srna);
  if (ptr == nullptr) {
    return nullptr;
  }
  if (ptr->data == nullptr) {
    PyErr_Format(PyExc_SystemError, "Missing %.200s RNA data", type_name);
    return nullptr;
  }
  return ptr->data;
}

void BPY_rna_init()
{
  PyC_RNA_AsPointer_set_resolver(pyrna_as_pointer_resolve);
#ifdef USE_MATHUTILS /* Register mathutils callbacks, ok to run more than once. */
  mathutils_rna_array_cb_index = Mathutils_RegisterCallback(&mathutils_rna_array_cb);
  mathutils_rna_matrix_cb_index = Mathutils_RegisterCallback(&mathutils_rna_matrix_cb);
#endif

/* For some reason MSVC complains of these. */
#if defined(_MSC_VER)
  pyrna_struct_meta_idprop_Type.tp_base = &PyType_Type;
#endif

  /* metaclass */
  if (PyType_Ready(&pyrna_struct_meta_idprop_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_struct_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_prop_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_prop_array_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_prop_collection_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_prop_collection_idprop_Type) < 0) {
    return;
  }

  if (PyType_Ready(&pyrna_func_Type) < 0) {
    return;
  }

#ifdef USE_PYRNA_ITER
  if (PyType_Ready(&pyrna_prop_collection_iter_Type) < 0) {
    return;
  }
#endif

#ifdef USE_PYRNA_INVALIDATE_WEAKREF
  BLI_assert(id_weakref_pool == nullptr);
  id_weakref_pool = BLI_ghash_ptr_new("rna_global_pool");
#endif
}

void BPY_rna_exit()
{
#ifdef USE_PYRNA_INVALIDATE_WEAKREF
  /* This can help track down which kinds of data were not released.
   * If they were in fact freed by Blender, printing their names
   * will crash giving a useful error with address sanitizer. The likely cause
   * for this list not being empty is a missing call to: #BKE_libblock_free_data_py. */
  const int id_weakref_pool_len = BLI_ghash_len(id_weakref_pool);
  if (id_weakref_pool_len != 0) {
    printf("Found %d unreleased ID's\n", id_weakref_pool_len);
    GHashIterator gh_iter;
    GHASH_ITER (gh_iter, id_weakref_pool) {
      ID *id = static_cast<ID *>(BLI_ghashIterator_getKey(&gh_iter));
      printf("ID: %s\n", id->name);
    }
  }
  BLI_ghash_free(id_weakref_pool, nullptr, id_weakref_pool_free_value_fn);
  id_weakref_pool = nullptr;
#endif
}

/* 'bpy.data' from Python. */
static BPy_StructRNA *rna_module = nullptr;
PyObject *BPY_rna_module()
{
  BPy_StructRNA *pyrna;

  /* For now, return the base RNA type rather than a real module. */
  PointerRNA ptr = RNA_main_pointer_create(G_MAIN);
  pyrna = reinterpret_cast<BPy_StructRNA *>(pyrna_struct_CreatePyObject(&ptr));

  rna_module = pyrna;
  return reinterpret_cast<PyObject *>(pyrna);
}

void BPY_update_rna_module()
{
  if (rna_module) {
    pyrna_struct_pointer_retarget(rna_module, RNA_main_pointer_create(G_MAIN));
  }
}

#if 0
/* This is a way we can access docstrings for RNA types
 * without having the data-types in Blender. */
PyObject *BPY_rna_doc()
{

  /* For now, return the base RNA type rather than a real module. */
  PointerRNA ptr = RNA_blender_rna_pointer_create();

  return pyrna_struct_CreatePyObject(&ptr);
}
#endif

/* -------------------------------------------------------------------- */
/** \name RNA Types Module `bpy.types`
 * \{ */

/**
 * This could be a static variable as we only have one `bpy.types` module,
 * it just keeps the data isolated to store in the module itself.
 *
 * This data doesn't change once initialized.
 */
struct BPy_TypesModule_State {
  /** `RNA_BlenderRNA`. */
  std::optional<PointerRNA> ptr;
  /** `RNA_BlenderRNA.structs`, exposed as `bpy.types` */
  PropertyRNA *prop;
};

static PyObject *bpy_types_module_getattro(PyObject *self, PyObject *pyname)
{
  BPy_TypesModule_State *state = static_cast<BPy_TypesModule_State *>(PyModule_GetState(self));
  BLI_assert(state->ptr.has_value());

  PointerRNA newptr;
  PyObject *ret;
  const char *name = PyC_UnicodeAsUTF8(pyname);

  if (name == nullptr) {
    PyErr_SetString(PyExc_AttributeError, "bpy.types: __getattr__ must be a string");
    ret = nullptr;
  }
  else if (RNA_property_collection_lookup_string(&state->ptr.value(), state->prop, name, &newptr))
  {
    ret = pyrna_struct_Subtype(&newptr);
    if (ret == nullptr && !PyErr_Occurred()) {
      PyErr_Format(PyExc_RuntimeError,
                   "bpy.types.%.200s subtype could not be generated, this is a bug!",
                   PyUnicode_AsUTF8(pyname));
    }
  }
  else {
#if 0
    PyErr_Format(PyExc_AttributeError,
                 "bpy.types.%.200s RNA_Struct does not exist",
                 PyUnicode_AsUTF8(pyname));
    return nullptr;
#endif
    /* The error raised here will be displayed. */
    ret = PyObject_GenericGetAttr(self, pyname);
  }

  return ret;
}

static PyObject *angelo_read_scope_set(PyObject *enabled, bool &active, const char *method)
{
  if (BPY_angelo_guard_confined()) {
    BPY_angelo_guard_raise(N_("A confined script cannot set the native RNA read guard."), method);
    return nullptr;
  }
  if (!PyBool_Check(enabled)) {
    PyErr_SetString(PyExc_TypeError, "Expected a Boolean");
    return nullptr;
  }
  const bool previous = active;
  active = (enabled == Py_True);
  return PyBool_FromLong(previous);
}

static PyObject *bpy_types_exact_read_scope(PyObject * /*self*/, PyObject *enabled)
{
  return angelo_read_scope_set(
      enabled, angelo_exact_read_active, "bpy.types._angelo_exact_read_scope");
}

static PyObject *bpy_types_program_read_scope(PyObject * /*self*/, PyObject *enabled)
{
  if (enabled == Py_None && !BPY_angelo_guard_confined()) {
    /* Capture the caller's state before arming, including in nested program kernels. */
    return PyBool_FromLong(angelo_program_read_active);
  }
  return angelo_read_scope_set(
      enabled, angelo_program_read_active, "bpy.types._angelo_program_read_scope");
}

static PyObject *bpy_types_storage_less_getter(PyObject * /*self*/, PyObject *value)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(value, RNA_Property);
  if (!ptr) {
    return nullptr;
  }
  auto *prop = static_cast<PropertyRNA *>(ptr->data);
  return PyBool_FromLong(BPY_rna_property_has_python_getter(prop) && !angelo_rna_has_storage(prop));
}

static PyObject *bpy_types_walk_pointer(PyObject * /*self*/, PyObject *args)
{
  PyObject *owner;
  const char *name;
  if (!PyArg_ParseTuple(args, "Os:_angelo_walk_pointer", &owner, &name)) {
    return nullptr;
  }
  const PointerRNA *owner_ptr = pyrna_struct_as_ptr(owner, RNA_AnyType);
  if (!owner_ptr) {
    return nullptr;
  }
  PointerRNA ptr = *owner_ptr;
  PropertyRNA *prop = RNA_struct_find_property(&ptr, UString(name));
  if (!prop || RNA_property_type(prop) != PROP_POINTER) {
    PyErr_Format(PyExc_AttributeError,
                 "%.200s.%.200s is not an RNA pointer",
                 RNA_struct_identifier(ptr.type),
                 name);
    return nullptr;
  }
  if (!angelo_exact_property_read_allowed(ptr.type, prop)) {
    return nullptr;
  }
  if (!angelo_rna_has_storage(prop)) {
    return pyrna_prop_to_py(&ptr, prop);
  }

  StructRNA *type = RNA_property_pointer_type(&ptr, prop);
  const bool is_group = RNA_struct_is_a(type, RNA_PropertyGroup);
  const bool is_id = RNA_struct_is_ID(type);
  if (!is_group && (!is_id || static_cast<PointerPropertyRNA *>(prop)->get)) {
    return pyrna_prop_to_py(&ptr, prop);
  }

  /* The ordinary accessor can allocate storage even for an unset ID pointer.
   * Check the backing type before reading, since RNA may also repair it. */
  IDProperty *stored = angelo_stored_rna_property(&ptr, prop);
  if (!stored) {
    Py_RETURN_NONE;
  }
  if (is_id) {
    if (stored->type == IDP_GROUP) { /* Legacy storage for a null ID pointer. */
      Py_RETURN_NONE;
    }
    if (stored->type == IDP_ID) {
      return pyrna_prop_to_py(&ptr, prop);
    }
  }
  else if (stored->type == IDP_GROUP) {
    PointerRNA target = RNA_pointer_create_with_parent(ptr, type, stored);
    return pyrna_struct_CreatePyObject(&target);
  }
  PyErr_Format(PyExc_TypeError,
               "%.200s.%.200s has incompatible RNA pointer storage",
               RNA_struct_identifier(ptr.type),
               name);
  return nullptr;
}

enum class AngeloGroupMember { Value, Default, Group, Collection, Invalid };

static bool angelo_same_float_default(const double stored, const double declared)
{
  /* Keep the sign of zero and leave non-finite storage to the fingerprint's validation. */
  return std::isfinite(stored) && stored == declared && std::signbit(stored) == std::signbit(declared);
}

template<typename Stored, typename Declaration>
static AngeloGroupMember angelo_group_array_member(const Stored *stored,
                                                  const Declaration &declaration)
{
  const int length = int(declaration.totarraylength);
  for (int index = 0; index < length; index++) {
    const auto value = declaration.defaultarray ? declaration.defaultarray[index] :
                                                   declaration.defaultvalue;
    if constexpr (std::is_floating_point_v<decltype(declaration.defaultvalue)>) {
      if (!angelo_same_float_default(stored[index], value)) {
        return AngeloGroupMember::Value;
      }
    }
    else if (stored[index] != value) {
      return AngeloGroupMember::Value;
    }
  }
  return AngeloGroupMember::Default;
}

static AngeloGroupMember angelo_group_array_member(PropertyRNA *prop, const IDProperty &stored)
{
  if (stored.type != IDP_ARRAY || stored.len != int(prop->totarraylength) ||
      stored.totallen < stored.len || !stored.data.pointer)
  {
    return AngeloGroupMember::Invalid;
  }
  switch (RNA_property_type(prop)) {
    case PROP_BOOLEAN: {
      const auto &declaration = *static_cast<BoolPropertyRNA *>(prop);
      if (stored.subtype == IDP_BOOLEAN) {
        return angelo_group_array_member(IDP_array_bool_get(&stored), declaration);
      }
      if (stored.subtype == IDP_INT) { /* Legacy boolean arrays. */
        return angelo_group_array_member(IDP_array_int_get(&stored), declaration);
      }
      break;
    }
    case PROP_INT: {
      if (stored.subtype == IDP_INT) {
        return angelo_group_array_member(IDP_array_int_get(&stored),
                                         *static_cast<IntPropertyRNA *>(prop));
      }
      break;
    }
    case PROP_FLOAT: {
      const auto &declaration = *static_cast<FloatPropertyRNA *>(prop);
      if (stored.subtype == IDP_FLOAT) {
        return angelo_group_array_member(IDP_array_float_get(&stored), declaration);
      }
      if (stored.subtype == IDP_DOUBLE) {
        return angelo_group_array_member(IDP_array_double_get(&stored), declaration);
      }
      break;
    }
    default:
      break;
  }
  return AngeloGroupMember::Invalid;
}

static AngeloGroupMember angelo_group_member(PointerRNA &owner,
                                            PropertyRNA *prop,
                                            const IDProperty &stored)
{
  if (RNA_property_array_check(prop)) {
    return angelo_group_array_member(prop, stored);
  }
  /* The owner is a PropertyGroup. Its IDProperty declarations take their defaults from RNA
   * metadata. No instance getter, transform, or dynamic enum items function is needed. */
  bool matches_default;
  switch (RNA_property_type(prop)) {
    case PROP_BOOLEAN:
      if (!ELEM(stored.type, IDP_BOOLEAN, IDP_INT)) {
        return AngeloGroupMember::Invalid;
      }
      matches_default = IDP_int_or_bool_get(&stored) ==
                        static_cast<BoolPropertyRNA *>(prop)->defaultvalue;
      break;
    case PROP_INT:
    case PROP_ENUM:
      if (stored.type != IDP_INT) {
        return AngeloGroupMember::Invalid;
      }
      matches_default = IDP_int_get(&stored) == (RNA_property_type(prop) == PROP_ENUM ?
                                                   RNA_property_enum_get_declared_default(prop) :
                                                   static_cast<IntPropertyRNA *>(prop)->defaultvalue);
      break;
    case PROP_FLOAT:
      if (!ELEM(stored.type, IDP_FLOAT, IDP_DOUBLE)) {
        return AngeloGroupMember::Invalid;
      }
      matches_default = angelo_same_float_default(
          stored.type == IDP_FLOAT ? IDP_float_get(&stored) : IDP_double_get(&stored),
          static_cast<FloatPropertyRNA *>(prop)->defaultvalue);
      break;
    case PROP_STRING: {
      if (stored.type != IDP_STRING || !stored.data.pointer) {
        return AngeloGroupMember::Invalid;
      }
      const int stored_length = stored.len - (stored.subtype != IDP_STRING_SUB_BYTE);
      if (stored_length < 0) {
        return AngeloGroupMember::Invalid;
      }
      const StringRef value(IDP_string_get(&stored), stored_length);
      matches_default = value == static_cast<StringPropertyRNA *>(prop)->defaultvalue;
      break;
    }
    case PROP_POINTER: {
      StructRNA *type = RNA_property_pointer_type(&owner, prop);
      if (RNA_struct_is_a(type, RNA_PropertyGroup)) {
        return stored.type == IDP_GROUP ? AngeloGroupMember::Group : AngeloGroupMember::Invalid;
      }
      if (RNA_struct_is_ID(type) && stored.type == IDP_ID) {
        matches_default = IDP_ID_get(&stored) == nullptr;
        break;
      }
      if (RNA_struct_is_ID(type) && stored.type == IDP_GROUP) {
        /* A legacy null ID. Keep any custom data carried by the group. */
        matches_default = stored.len == 0;
        break;
      }
      return AngeloGroupMember::Invalid;
    }
    case PROP_COLLECTION:
      if (stored.type != IDP_IDPARRAY) {
        return AngeloGroupMember::Invalid;
      }
      return stored.len ? AngeloGroupMember::Collection : AngeloGroupMember::Default;
    default:
      return AngeloGroupMember::Value;
  }
  return matches_default ? AngeloGroupMember::Default : AngeloGroupMember::Value;
}

static PyObject *bpy_types_group_member(PyObject * /*self*/, PyObject *args)
{
  PyObject *owner, *declaration;
  if (!PyArg_ParseTuple(args, "OO:_angelo_group_member", &owner, &declaration)) {
    return nullptr;
  }
  const PointerRNA *owner_ptr = pyrna_struct_as_ptr(owner, RNA_PropertyGroup);
  if (!owner_ptr) {
    return nullptr;
  }
  const PointerRNA *declaration_ptr = pyrna_struct_as_ptr(declaration, RNA_Property);
  if (!declaration_ptr) {
    return nullptr;
  }
  auto *prop = static_cast<PropertyRNA *>(declaration_ptr->data);
  if (RNA_property_is_idprop(prop) || (RNA_property_flag(prop) & PROP_IDPROPERTY) == 0) {
    return PyUnicode_FromString("VALUE");  /* A custom key can share a computed field's name. */
  }
  PointerRNA ptr = *owner_ptr;
  const char *name = RNA_property_identifier(prop);
  if (RNA_struct_find_property(&ptr, UString(name)) != prop) {
    PyErr_SetString(PyExc_TypeError, "Expected the effective PropertyGroup declaration");
    return nullptr;
  }
  const IDProperty *stored = angelo_stored_rna_property(&ptr, prop);
  switch (stored ? angelo_group_member(ptr, prop, *stored) : AngeloGroupMember::Default) {
    case AngeloGroupMember::Value:
      return PyUnicode_FromString("VALUE");
    case AngeloGroupMember::Default:
      return PyUnicode_FromString("DEFAULT");
    case AngeloGroupMember::Group:
      return PyUnicode_FromString("GROUP");
    case AngeloGroupMember::Collection:
      return PyUnicode_FromString("COLLECTION");
    case AngeloGroupMember::Invalid:
      PyErr_Format(PyExc_TypeError,
                   "%.200s.%.200s has incompatible PropertyGroup storage",
                   RNA_struct_identifier(ptr.type),
                   name);
      return nullptr;
  }
  BLI_assert_unreachable();
  return nullptr;
}

static PyObject *bpy_types_declared_enum_default(PyObject * /*self*/, PyObject *declaration)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(declaration, RNA_Property);
  if (!ptr) {
    return nullptr;
  }
  auto *prop = static_cast<PropertyRNA *>(ptr->data);
  if (RNA_property_is_idprop(prop) || RNA_property_type(prop) != PROP_ENUM) {
    PyErr_SetString(PyExc_TypeError, "Expected an RNA enum declaration");
    return nullptr;
  }
  return PyLong_FromLong(RNA_property_enum_get_declared_default(prop));
}

static PyObject *bpy_types_registered_group(PyObject * /*self*/, PyObject *declaration)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(declaration, RNA_Struct);
  if (!ptr) {
    return nullptr;
  }
  const auto *type = static_cast<const StructRNA *>(ptr->data);
  if (type == RNA_PropertyGroup) {
    Py_RETURN_TRUE;
  }
  if (RNA_struct_is_a(type, RNA_PropertyGroup)) {
    /* bpy.utils.register_class adds these declarations to the global registry.
     * Data-specific generated structs have their own registry and storage contract. */
    for (const std::unique_ptr<StructRNA> &registered : RNA_blender_rna_get().structs) {
      if (registered.get() == type) {
        Py_RETURN_TRUE;
      }
    }
  }
  Py_RETURN_FALSE;
}

static PyObject *bpy_types_module_dir(PyObject *self)
{
  BPy_TypesModule_State *state = static_cast<BPy_TypesModule_State *>(PyModule_GetState(self));
  BLI_assert(state->ptr.has_value());

  PyObject *ret = PyList_New(0);

  RNA_PROP_BEGIN (&state->ptr.value(), itemptr, state->prop) {
    StructRNA *srna = static_cast<StructRNA *>(itemptr.data);
    PyList_APPEND(ret, PyUnicode_FromString(RNA_struct_identifier(srna)));
  }
  RNA_PROP_END;

  /* Include the modules `__dict__` for Python only types. */
  PyObject *submodule_dict = PyModule_GetDict(self);
  PyObject *key, *value;
  Py_ssize_t pos = 0;
  while (PyDict_Next(submodule_dict, &pos, &key, &value)) {
    PyList_Append(ret, key);
  }
  return ret;
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef bpy_types_module_methods[] = {
    {"__getattr__", static_cast<PyCFunction>(bpy_types_module_getattro), METH_O, nullptr},
    {"__dir__", reinterpret_cast<PyCFunction>(bpy_types_module_dir), METH_NOARGS, nullptr},
    {"_angelo_exact_read_scope", bpy_types_exact_read_scope, METH_O, nullptr},
    {"_angelo_program_read_scope", bpy_types_program_read_scope, METH_O, nullptr},
    {"_angelo_storage_less_getter", bpy_types_storage_less_getter, METH_O, nullptr},
    {"_angelo_walk_pointer", bpy_types_walk_pointer, METH_VARARGS, nullptr},
    {"_angelo_group_member", bpy_types_group_member, METH_VARARGS, nullptr},
    {"_angelo_declared_enum_default", bpy_types_declared_enum_default, METH_O, nullptr},
    {"_angelo_registered_group", bpy_types_registered_group, METH_O, nullptr},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static void bpy_types_module_free(void *self)
{
  /* Module's `m_free` is quite different from `PyTypeObject` `tp_free`. It does not have to free
   * python-allocated memory (like the module state itself), but only memory managed outside of
   * Python. In that sense, it is way closer to `tp_finalize`. */

  PyObject *submodule = static_cast<PyObject *>(self);
  BPy_TypesModule_State *state = static_cast<BPy_TypesModule_State *>(
      PyModule_GetState(submodule));

  state->ptr.~optional();
  Py_CLEAR(angelo_exact_read_exception);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_types_module_doc,
    "Access to internal Blender types.");
static PyModuleDef bpy_types_module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "bpy.types",
    /*m_doc*/ bpy_types_module_doc,
    /*m_size*/ sizeof(BPy_TypesModule_State),
    /*m_methods*/ bpy_types_module_methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ bpy_types_module_free,
};

PyObject *BPY_rna_types()
{
  PyObject *submodule = PyModule_Create(&bpy_types_module_def);
  if (!submodule) {
    return nullptr;
  }
  BPy_TypesModule_State *state = static_cast<BPy_TypesModule_State *>(
      PyModule_GetState(submodule));

  state->ptr = RNA_blender_rna_pointer_create();
  state->prop = RNA_struct_find_property(&state->ptr.value(), "structs");

  angelo_exact_read_exception = PyErr_NewException(
      "bpy.types._AngeloExactReadRefused", PyExc_BaseException, nullptr);
  if (!angelo_exact_read_exception ||
      PyModule_AddObjectRef(submodule, "_AngeloExactReadRefused", angelo_exact_read_exception) < 0)
  {
    Py_DECREF(submodule);
    return nullptr;
  }

  /* Internal base types we have no other accessors for. */
  {
    static PyTypeObject *pyrna_types[] = {
        &pyrna_struct_meta_idprop_Type,
        &pyrna_struct_Type,
        &pyrna_prop_Type,
        &pyrna_prop_array_Type,
        &pyrna_prop_collection_Type,
        &pyrna_prop_collection_idprop_Type,
        &pyrna_func_Type,
    };

    PyObject *submodule_dict = PyModule_GetDict(submodule);
    for (int i = 0; i < ARRAY_SIZE(pyrna_types); i += 1) {
      PyDict_SetItemString(
          submodule_dict, pyrna_types[i]->tp_name, reinterpret_cast<PyObject *>(pyrna_types[i]));
    }
  }

  return submodule;
}

void BPY_rna_types_finalize_external_types(PyObject *submodule)
{
  /* NOTE: Blender is generally functional without running this logic
   * however failure set the classes `bl_rna` (via `pyrna_subtype_set_rna`)
   * means *partially* initialized classes exist.
   * It's simpler to avoid this altogether as it's a corner case Python developers should
   * not have to concern themselves with as it could cause errors with RNA introspection.
   *
   * If the classes are accessed via `bpy.types` they will be initialized correctly
   * however classes can also be accessed via `bpy.types.ID.__subclasses__()`
   * which doesn't ensure the `bl_rna` is set. See: #127127. */

  BPy_TypesModule_State *state = static_cast<BPy_TypesModule_State *>(
      PyModule_GetState(submodule));
  BLI_assert(state->ptr.has_value());

  PyObject *arg_key, *arg_value;
  Py_ssize_t arg_pos = 0;
  while (PyDict_Next(bpy_types_dict, &arg_pos, &arg_key, &arg_value)) {
    const char *key_str = PyUnicode_AsUTF8(arg_key);
    if (key_str[0] == '_') {
      continue;
    }

    BLI_assert_msg(
        PyObject_IsSubclass(arg_value, (PyObject *)&pyrna_struct_Type),
        "Members of _bpy_types.py which are not StructRNA sub-classes must use a \"_\" prefix!");

    PointerRNA newptr;
    if (RNA_property_collection_lookup_string(&state->ptr.value(), state->prop, key_str, &newptr))
    {
      StructRNA *srna = srna_from_ptr(&newptr);
      /* Within the Python logic of `./scripts/modules/_bpy_types.py`
       * it's possible this was already initialized. */
      if (RNA_struct_py_type_get(srna) == nullptr) {
        pyrna_subtype_set_rna(arg_value, srna);
      }
    }
#ifndef NDEBUG
    else {
      /* Avoid noisy warnings based on build-options. */
#  ifndef WITH_USD
      if (STREQ(key_str, "USDHook")) {
        continue;
      }
#  endif
      CLOG_WARN(
          BPY_LOG_RNA, "_bpy_types.py defines \"%.200s\" which is not a known RNA type!", key_str);
    }
#endif
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Struct Access: #StructRNA
 *
 * Utilities for accessing & creating #StructRNA on demand.
 * \{ */

StructRNA *pyrna_struct_as_srna(PyObject *self, const bool parent, const char *error_prefix)
{
  BPy_StructRNA *py_srna = nullptr;
  StructRNA *srna;

  /* Unfortunately PyObject_GetAttrString won't look up this types tp_dict first :/ */
  if (PyType_Check(self)) {
    PyTypeObject *py_type = reinterpret_cast<PyTypeObject *>(self);
    if (py_type->tp_dict) {
      py_srna = reinterpret_cast<BPy_StructRNA *>(
          PyDict_GetItem(py_type->tp_dict, bpy_intern_str_bl_rna));
      Py_XINCREF(py_srna);
    }
  }

  if (parent) {
    /* be very careful with this since it will return a parent classes srna.
     * modifying this will do confusing stuff! */
    if (py_srna == nullptr) {
      py_srna = reinterpret_cast<BPy_StructRNA *>(PyObject_GetAttr(self, bpy_intern_str_bl_rna));
    }
  }

  if (py_srna == nullptr) {
    PyErr_Format(PyExc_RuntimeError,
                 "%.200s, missing bl_rna attribute from '%.200s' instance (may not be registered)",
                 error_prefix,
                 Py_TYPE(self)->tp_name);
    return nullptr;
  }

  if (!BPy_StructRNA_Check(py_srna)) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s, bl_rna attribute wrong type '%.200s' on '%.200s'' instance",
                 error_prefix,
                 Py_TYPE(py_srna)->tp_name,
                 Py_TYPE(self)->tp_name);
    Py_DECREF(py_srna);
    return nullptr;
  }

  if (pyrna_struct_validity_check(py_srna) == -1) {
    Py_DECREF(py_srna);
    return nullptr;
  }
  if (py_srna->ptr->type != RNA_Struct) {
    PyErr_Format(PyExc_TypeError,
                 "%.200s, bl_rna attribute not a RNA_Struct, on '%.200s'' instance",
                 error_prefix,
                 Py_TYPE(self)->tp_name);
    Py_DECREF(py_srna);
    return nullptr;
  }

  srna = static_cast<StructRNA *>(py_srna->ptr->data);
  Py_DECREF(py_srna);

  return srna;
}

const PointerRNA *pyrna_struct_as_ptr(PyObject *py_obj, const StructRNA *srna)
{
  BPy_StructRNA *bpy_srna = reinterpret_cast<BPy_StructRNA *>(py_obj);
  if (BPy_StructRNA_Check(py_obj) && pyrna_struct_validity_check(bpy_srna) == -1) {
    return nullptr;
  }
  if (!BPy_StructRNA_Check(py_obj) || !RNA_struct_is_a(bpy_srna->ptr->type, srna)) {
    PyErr_Format(PyExc_TypeError,
                 "Expected a \"bpy.types.%.200s\" not a \"%.200s\"",
                 RNA_struct_identifier(srna),
                 Py_TYPE(py_obj)->tp_name);
    return nullptr;
  }
  PYRNA_STRUCT_CHECK_OBJ(bpy_srna);
  return &bpy_srna->ptr.value();
}

const PointerRNA *pyrna_struct_as_ptr_or_null(PyObject *py_obj, const StructRNA *srna)
{
  if (py_obj == Py_None) {
    static const PointerRNA null_ptr;
    return &null_ptr;
  }
  return pyrna_struct_as_ptr(py_obj, srna);
}

int pyrna_struct_as_ptr_parse(PyObject *o, void *p)
{
  BPy_StructRNA_Parse *srna_parse = static_cast<BPy_StructRNA_Parse *>(p);
  BLI_assert(srna_parse->type != nullptr);
  srna_parse->ptr = pyrna_struct_as_ptr(o, srna_parse->type);
  if (srna_parse->ptr == nullptr) {
    return 0;
  }
  return 1;
}

int pyrna_struct_as_ptr_or_null_parse(PyObject *o, void *p)
{
  BPy_StructRNA_Parse *srna_parse = static_cast<BPy_StructRNA_Parse *>(p);
  BLI_assert(srna_parse->type != nullptr);
  srna_parse->ptr = pyrna_struct_as_ptr_or_null(o, srna_parse->type);
  if (srna_parse->ptr == nullptr) {
    return 0;
  }
  return 1;
}

/* Orphan functions, not sure where they should go. */

StructRNA *srna_from_self(PyObject *self, const char *error_prefix)
{
  if (self == nullptr) {
    return nullptr;
  }
  if (PyCapsule_CheckExact(self)) {
    return static_cast<StructRNA *>(PyCapsule_GetPointer(self, nullptr));
  }
  if (PyType_Check(self) == 0) {
    return nullptr;
  }

  /* These cases above not errors, they just mean the type was not compatible
   * After this any errors will be raised in the script. */
  return pyrna_struct_as_srna(self, false, error_prefix);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Class Registration: Deferred
 * \{ */

static int deferred_register_prop(StructRNA *srna, PyObject *key, PyObject *item)
{
  if (!BPy_PropDeferred_CheckTypeExact(item)) {
    /* No error, ignoring. */
    return 0;
  }

  /* We only care about results from C which
   * are for sure types, save some time with error */
  PyObject *py_func = static_cast<PyObject *>((reinterpret_cast<BPy_PropDeferred *>(item))->fn);
  PyObject *py_kw = (reinterpret_cast<BPy_PropDeferred *>(item))->kw;

  /* Show the function name in errors to help give context. */
  BLI_assert(PyCFunction_CheckExact(py_func));
  PyMethodDef *py_func_method_def = (reinterpret_cast<PyCFunctionObject *>(py_func))->m_ml;
  const char *func_name = py_func_method_def->ml_name;

  const char *key_str = PyUnicode_AsUTF8(key);

  if (*key_str == '_') {
    PyErr_Format(PyExc_ValueError,
                 "bpy_struct \"%.200s\" registration error: "
                 "'%.200s' %.200s could not register because it starts with an '_'",
                 RNA_struct_identifier(srna),
                 key_str,
                 func_name);
    return -1;
  }

  PyObject *type = PyDict_GetItemString(py_kw, "type");
  StructRNA *type_srna = srna_from_self(type, "");
  if (type_srna) {
    if (!RNA_struct_idprops_datablock_allowed(srna)) {
      PyCFunctionWithKeywords py_func_ref = *(
          PyCFunctionWithKeywords)(void *)PyCFunction_GET_FUNCTION(py_func);
      if (ELEM(py_func_ref, BPy_PointerProperty, BPy_CollectionProperty)) {
        if (RNA_struct_idprops_contains_datablock(type_srna)) {

          PyErr_Format(PyExc_ValueError,
                       "bpy_struct \"%.200s\" registration error: "
                       "'%.200s' %.200s could not register because "
                       "this type doesn't support data-block properties",
                       RNA_struct_identifier(srna),
                       key_str,
                       func_name);
          return -1;
        }
      }
    }
  }

  PyObject *py_srna_cobject = PyCapsule_New(srna, nullptr, nullptr);

  /* Not 100% nice :/, modifies the dict passed, should be ok. */
  PyDict_SetItem(py_kw, bpy_intern_str_attr, key);

  PyObject *args_fake = PyTuple_New(1);
  PyTuple_SET_ITEM(args_fake, 0, py_srna_cobject);

  PyObject *py_ret = PyObject_Call(py_func, args_fake, py_kw);

  if (py_ret) {
    Py_DECREF(py_ret);
    Py_DECREF(args_fake); /* Free's py_srna_cobject too. */
  }
  else {
    /* _must_ print before decrefing args_fake. */
    PyErr_Print();

    Py_DECREF(args_fake); /* Free's py_srna_cobject too. */

    PyErr_Format(PyExc_ValueError,
                 "bpy_struct \"%.200s\" registration error: "
                 "'%.200s' %.200s could not register (see previous error)",
                 RNA_struct_identifier(srna),
                 key_str,
                 func_name);
    return -1;
  }

  return 0;
}

/**
 * Extract `__annotations__` using `typing.get_type_hints` which handles the delayed evaluation.
 */
static int pyrna_deferred_register_class_from_type_hints(StructRNA *srna, PyTypeObject *py_class)
{
  PyObject *annotations_dict = nullptr;

  /* `typing.get_type_hints(py_class)` */
  {
    PyObject *typing_mod = PyImport_ImportModuleLevel("typing", nullptr, nullptr, nullptr, 0);
    if (typing_mod != nullptr) {
      PyObject *get_type_hints_fn = PyObject_GetAttrString(typing_mod, "get_type_hints");
      if (get_type_hints_fn != nullptr) {
        PyObject *args = PyTuple_New(1);

        PyTuple_SET_ITEM(args, 0, (PyObject *)py_class);
        Py_INCREF(py_class);

        annotations_dict = PyObject_CallObject(get_type_hints_fn, args);

        Py_DECREF(args);
        Py_DECREF(get_type_hints_fn);
      }
      Py_DECREF(typing_mod);
    }
  }

  int ret = 0;
  if (annotations_dict != nullptr) {
    if (PyDict_CheckExact(annotations_dict)) {
      PyObject *item, *key;
      Py_ssize_t pos = 0;

      while (PyDict_Next(annotations_dict, &pos, &key, &item)) {
        ret = deferred_register_prop(srna, key, item);
        if (ret != 0) {
          break;
        }
      }
    }
    else {
      /* Should never happen, an error won't have been raised, so raise one. */
      PyErr_Format(PyExc_TypeError,
                   "typing.get_type_hints returned: %.200s, expected dict\n",
                   Py_TYPE(annotations_dict)->tp_name);
      ret = -1;
    }

    Py_DECREF(annotations_dict);
  }
  else {
    BLI_assert(PyErr_Occurred());
    fprintf(stderr, "typing.get_type_hints failed with: %.200s\n", py_class->tp_name);
    ret = -1;
  }

  return ret;
}

static int pyrna_deferred_register_props(StructRNA *srna, PyObject *class_dict)
{
  PyObject *annotations_dict;
  PyObject *item, *key;
  Py_ssize_t pos = 0;
  int ret = 0;

  /* in both cases PyDict_CheckExact(class_dict) will be true even
   * though Operators have a metaclass dict namespace */
  if ((annotations_dict = PyDict_GetItem(class_dict, bpy_intern_str___annotations__)) &&
      PyDict_CheckExact(annotations_dict))
  {
    while (PyDict_Next(annotations_dict, &pos, &key, &item)) {
      ret = deferred_register_prop(srna, key, item);

      if (ret != 0) {
        break;
      }
    }
  }

  return ret;
}

static int pyrna_deferred_register_class_recursive(StructRNA *srna, PyTypeObject *py_class)
{
  const int len = PyTuple_GET_SIZE(py_class->tp_bases);
  int i, ret;

  /* First scan base classes for registerable properties. */
  for (i = 0; i < len; i++) {
    PyTypeObject *py_superclass = reinterpret_cast<PyTypeObject *> PyTuple_GET_ITEM(
        py_class->tp_bases, i);

    /* the rules for using these base classes are not clear,
     * 'object' is of course not worth looking into and
     * existing subclasses of RNA would cause a lot more dictionary
     * looping then is needed (SomeOperator would scan Operator.__dict__)
     * which is harmless, but not at all useful.
     *
     * So only scan base classes which are not subclasses if blender types.
     * This best fits having 'mix-in' classes for operators and render engines.
     */
    if (py_superclass != &PyBaseObject_Type &&
        !PyObject_IsSubclass(reinterpret_cast<PyObject *>(py_superclass),
                             reinterpret_cast<PyObject *>(&pyrna_struct_Type)))
    {
      ret = pyrna_deferred_register_class_recursive(srna, py_superclass);

      if (ret != 0) {
        return ret;
      }
    }
  }

  /* Not register out own properties. */
  /* getattr(..., "__dict__") returns a proxy. */
  return pyrna_deferred_register_props(srna, py_class->tp_dict);
}

/**
 * Fast path for `pyrna_deferred_register_class` avoiding `typing.get_type_hints` (and importing
 * `typing`) when all MRO `__annotations__` are already evaluated (no strings or `ForwardRef`s).
 * Sets `*r_handled = true` if registration was handled in C; otherwise leaves `*r_handled = false`
 * so the caller falls back to `typing.get_type_hints`.
 */
static int pyrna_deferred_register_class_fast(StructRNA *srna,
                                              PyTypeObject *py_class,
                                              bool *r_handled)
{
  *r_handled = false;

  PyObject *mro = py_class->tp_mro;
  if (mro == nullptr || !PyTuple_CheckExact(mro)) {
    return 0;
  }

  const Py_ssize_t mro_len = PyTuple_GET_SIZE(mro);
  PyObject *single_ann = nullptr;
  int non_empty_count = 0;

  /* First pass (reverse MRO): fast-path ONLY when no class in the MRO is marked
   * `__no_type_check__` and every `__annotations__` value is an exact deferred property object
   * (`BPy_PropDeferred`). Fall back to `typing.get_type_hints` for strings, `ForwardRef`,
   * `typing.Annotated`, or any other annotation object. */
  for (Py_ssize_t i = mro_len - 1; i >= 0; i--) {
    PyObject *base_obj = PyTuple_GET_ITEM(mro, i);
    if (!PyType_Check(base_obj)) {
      return 0;
    }
    PyTypeObject *base = reinterpret_cast<PyTypeObject *>(base_obj);
    if (base->tp_dict == nullptr || !PyDict_CheckExact(base->tp_dict)) {
      continue;
    }
    if (PyDict_GetItemString(base->tp_dict, "__no_type_check__") != nullptr) {
      return 0;
    }
    PyObject *ann = PyDict_GetItem(base->tp_dict, bpy_intern_str___annotations__);
    if (ann == nullptr || ann == Py_None) {
      continue;
    }
    if (!PyDict_CheckExact(ann)) {
      return 0;
    }
    if (PyDict_GET_SIZE(ann) == 0) {
      continue;
    }

    PyObject *key, *item;
    Py_ssize_t pos = 0;
    while (PyDict_Next(ann, &pos, &key, &item)) {
      if (!BPy_PropDeferred_CheckTypeExact(item)) {
        return 0;
      }
    }

    single_ann = ann;
    non_empty_count++;
  }

  *r_handled = true;

  if (non_empty_count == 0) {
    return 0;
  }

  if (non_empty_count == 1) {
    PyObject *key, *item;
    Py_ssize_t pos = 0;
    while (PyDict_Next(single_ann, &pos, &key, &item)) {
      const int ret = deferred_register_prop(srna, key, item);
      if (ret != 0) {
        return ret;
      }
    }
    return 0;
  }

  /* Multiple MRO classes have non-empty annotations: merge in reverse MRO order so subclass
   * overrides match `typing.get_type_hints` semantics identically. */
  PyObject *merged = PyDict_New();
  if (merged == nullptr) {
    return -1;
  }
  for (Py_ssize_t i = mro_len - 1; i >= 0; i--) {
    PyTypeObject *base = reinterpret_cast<PyTypeObject *>(PyTuple_GET_ITEM(mro, i));
    if (base->tp_dict == nullptr || !PyDict_CheckExact(base->tp_dict)) {
      continue;
    }
    PyObject *ann = PyDict_GetItem(base->tp_dict, bpy_intern_str___annotations__);
    if (ann != nullptr && ann != Py_None && PyDict_GET_SIZE(ann) > 0) {
      if (PyDict_Update(merged, ann) == -1) {
        Py_DECREF(merged);
        return -1;
      }
    }
  }

  int ret = 0;
  PyObject *key, *item;
  Py_ssize_t pos = 0;
  while (PyDict_Next(merged, &pos, &key, &item)) {
    ret = deferred_register_prop(srna, key, item);
    if (ret != 0) {
      break;
    }
  }
  Py_DECREF(merged);
  return ret;
}

int pyrna_deferred_register_class(StructRNA *srna, PyTypeObject *py_class)
{
  /* Panels and Menus don't need this
   * save some time and skip the checks here */
  if (!RNA_struct_system_idprops_register_check(srna)) {
    return 0;
  }

#ifdef USE_POSTPONED_ANNOTATIONS
  const bool use_postponed_annotations = true;
#else
  const bool use_postponed_annotations = false;
#endif

  if (use_postponed_annotations) {
    bool handled = false;
    const int fast_ret = pyrna_deferred_register_class_fast(srna, py_class, &handled);
    if (handled) {
      return fast_ret;
    }
    return pyrna_deferred_register_class_from_type_hints(srna, py_class);
  }
  return pyrna_deferred_register_class_recursive(srna, py_class);
}

static int rna_function_register_arg_count(FunctionRNA *func, int *min_count)
{
  const ListBaseT<PropertyRNA> *lb = RNA_function_defined_parameters(func);
  const int flag = RNA_function_flag(func);
  const bool is_staticmethod = (flag & FUNC_NO_SELF) && !(flag & FUNC_USE_SELF_TYPE);
  int count = is_staticmethod ? 0 : 1;
  bool done_min_count = false;

  for (const Link &link : lb->cast<Link>()) {
    PropertyRNA *parm = reinterpret_cast<PropertyRNA *>(const_cast<Link *>(&link));
    if (!(RNA_parameter_flag(parm) & PARM_OUTPUT)) {
      if (!done_min_count && (RNA_parameter_flag(parm) & PARM_PYFUNC_REGISTER_OPTIONAL)) {
        /* From now on, the following parameters are optional in a Python function. */
        if (min_count) {
          *min_count = count;
        }
        done_min_count = true;
      }
      count++;
    }
  }

  if (!done_min_count && min_count) {
    *min_count = count;
  }
  return count;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Class Registration: Utilities
 *
 * Mainly helpers for `register_class` & `unregister_class`.
 * \{ */

static int bpy_class_validate_recursive(PointerRNA *dummy_ptr,
                                        StructRNA *srna,
                                        void *py_data,
                                        bool *have_function)
{
  const char *class_type = RNA_struct_identifier(srna);
  StructRNA *srna_base = RNA_struct_base(srna);
  PyObject *py_class = static_cast<PyObject *>(py_data);
  PyObject *base_class = static_cast<PyObject *>(RNA_struct_py_type_get(srna));
  int i, arg_count, func_arg_count, func_arg_min_count = 0;
  const char *py_class_name = (reinterpret_cast<PyTypeObject *>(py_class))->tp_name; /* __name__ */

  if (srna_base) {
    if (bpy_class_validate_recursive(dummy_ptr, srna_base, py_data, have_function) != 0) {
      return -1;
    }
  }

  if (base_class) {
    if (!PyObject_IsSubclass(py_class, base_class)) {
      PyErr_Format(PyExc_TypeError,
                   "expected %.200s subclass of class \"%.200s\"",
                   class_type,
                   py_class_name);
      return -1;
    }
  }

  /* Verify callback functions. */
  Span<std::unique_ptr<FunctionRNA>> lb_func = RNA_struct_type_functions(srna);
  i = 0;
  for (const std::unique_ptr<FunctionRNA> &link : lb_func) {
    FunctionRNA *func = link.get();
    const int flag = RNA_function_flag(func);
    if (!(flag & FUNC_REGISTER)) {
      continue;
    }

    PyObject *item;
    switch (PyObject_GetOptionalAttrString(py_class, RNA_function_identifier(func), &item)) {
      case 1: {
        break;
      }
      case 0: {
        if ((flag & (FUNC_REGISTER_OPTIONAL & ~FUNC_REGISTER)) == 0) {
          PyErr_Format(PyExc_AttributeError,
                       "expected %.200s, %.200s class to have an \"%.200s\" attribute",
                       class_type,
                       py_class_name,
                       RNA_function_identifier(func));
          return -1;
        }
        break;
      }
      case -1: { /* Unexpected error, an exception will have been raise. */
        return -1;
      }
    }

    have_function[i] = (item != nullptr);
    i++;

    if (item == nullptr) {
      continue;
    }

    /* TODO(@ideasman42): this is used for classmethod's too,
     * even though class methods should have 'FUNC_USE_SELF_TYPE' set, see Operator.poll for eg.
     * Keep this as-is since it's working, but we should be using
     * 'FUNC_USE_SELF_TYPE' for many functions. */
    const bool is_staticmethod = (flag & FUNC_NO_SELF) && !(flag & FUNC_USE_SELF_TYPE);

    /* Store original so we can decrement its reference before returning. */
    PyObject *item_orig = item;
    /* A confined agent script's method is held in its confined form once the script ended (its class's methods
     * became `ConfinedAttr`, read here as the trampoline): its kind and argument count are those of the callable it
     * runs (doc/angelo/script_confinement.rst). Only checked here; nothing is stored. */
    if (PyObject *runs = BPY_angelo_guard_deferred_function(item)) {
      item = runs;
    }

    if (is_staticmethod) {
      if (PyMethod_Check(item) == 0) {
        PyErr_Format(PyExc_TypeError,
                     "expected %.200s, %.200s class \"%.200s\" "
                     "attribute to be a static/class method, not a %.200s",
                     class_type,
                     py_class_name,
                     RNA_function_identifier(func),
                     Py_TYPE(item)->tp_name);
        Py_DECREF(item_orig);
        return -1;
      }
      item = (reinterpret_cast<PyMethodObject *>(item))->im_func;
      /* Its code is read below: a method of anything other than a Python function (a trampoline, a callable object)
       * has none. */
      if (PyFunction_Check(item) == 0) {
        PyErr_Format(PyExc_TypeError,
                     "expected %.200s, %.200s class \"%.200s\" "
                     "attribute to be a static/class method of a function, not of a %.200s",
                     class_type,
                     py_class_name,
                     RNA_function_identifier(func),
                     Py_TYPE(item)->tp_name);
        Py_DECREF(item_orig);
        return -1;
      }
    }
    else {
      if (PyFunction_Check(item) == 0) {
        PyErr_Format(PyExc_TypeError,
                     "expected %.200s, %.200s class \"%.200s\" "
                     "attribute to be a function, not a %.200s",
                     class_type,
                     py_class_name,
                     RNA_function_identifier(func),
                     Py_TYPE(item)->tp_name);
        Py_DECREF(item_orig);
        return -1;
      }
    }

    func_arg_count = rna_function_register_arg_count(func, &func_arg_min_count);

    if (func_arg_count >= 0) { /* -1 if we don't care. */
      arg_count = (reinterpret_cast<PyCodeObject *>(PyFunction_GET_CODE(item))->co_argcount);

      /* NOTE: the number of args we check for and the number of args we give to
       * `@staticmethods` are different (quirk of Python),
       * this is why #rna_function_register_arg_count() doesn't return the value -1. */
      if (is_staticmethod) {
        func_arg_count++;
        func_arg_min_count++;
      }

      if (arg_count < func_arg_min_count || arg_count > func_arg_count) {
        if (func_arg_min_count != func_arg_count) {
          PyErr_Format(
              PyExc_ValueError,
              "expected %.200s, %.200s class \"%.200s\" function to have between %d and %d "
              "args, found %d",
              class_type,
              py_class_name,
              RNA_function_identifier(func),
              func_arg_count,
              func_arg_min_count,
              arg_count);
        }
        else {
          PyErr_Format(
              PyExc_ValueError,
              "expected %.200s, %.200s class \"%.200s\" function to have %d args, found %d",
              class_type,
              py_class_name,
              RNA_function_identifier(func),
              func_arg_count,
              arg_count);
        }
        Py_DECREF(item_orig);
        return -1;
      }
    }
    Py_DECREF(item_orig);
  }

  /* Allow Python `__name__` to be used for `bl_idname` for convenience. */
  struct {
    const char *rna_attr;
    PyObject *py_attr;
  } bpy_property_substitutions[] = {
      {"bl_idname", bpy_intern_str___name__},
      {"bl_description", bpy_intern_str___doc__},
  };

  /* Verify properties. */
  const ListBaseT<PropertyRNA> *lb_prop = RNA_struct_type_properties(srna);
  for (Link &link : *reinterpret_cast<const ListBaseT<Link> *>(lb_prop)) {
    PropertyRNA *prop = reinterpret_cast<PropertyRNA *>(&link);
    const int flag = RNA_property_flag(prop);

    if (!(flag & PROP_REGISTER)) {
      continue;
    }

    const char *identifier = RNA_property_identifier(prop);
    PyObject *item = nullptr;
    switch (PyObject_GetOptionalAttrString(py_class, identifier, &item)) {
      case 1: { /* Found. */
        if (pyrna_py_to_prop(dummy_ptr, prop, nullptr, item, "validating class:", nullptr) != 0) {
          Py_DECREF(item);
          return -1;
        }
        Py_DECREF(item);
        break;
      }
      case -1: { /* Not found (an unexpected error). */
        /* Typically the attribute will exist or not, in previous releases all errors
         * were assumed to be missing attributes, so print the error and move on. */
        PyErr_Print();
        [[fallthrough]];
      }
      case 0: { /* Not found, check for fallbacks. */

        /* Sneaky workaround to use the class name as the `bl_idname`. */
        int i;
        for (i = 0; i < ARRAY_SIZE(bpy_property_substitutions); i += 1) {
          if (STREQ(identifier, bpy_property_substitutions[i].rna_attr)) {
            break;
          }
        }

        if (i < ARRAY_SIZE(bpy_property_substitutions)) {
          PyObject *py_attr = bpy_property_substitutions[i].py_attr;
          switch (PyObject_GetOptionalAttr(py_class, py_attr, &item)) {
            case 1: { /* Found. */
              if (item == Py_None) [[unlikely]] {
                Py_DECREF(item);
                item = nullptr;
              }
              else {
                if (pyrna_py_to_prop(
                        dummy_ptr, prop, nullptr, item, "validating class:", nullptr) != 0)
                {
                  Py_DECREF(item);
                  return -1;
                }
                Py_DECREF(item);
              }
              break;
            }
            case -1: { /* Not found (an unexpected error). */
              PyErr_Print();
              break;
            }
          }
        }

        if (item == nullptr && ((flag & PROP_REGISTER_OPTIONAL) != PROP_REGISTER_OPTIONAL)) {
          PyErr_Format(PyExc_AttributeError,
                       "expected %.200s, %.200s class to have an \"%.200s\" attribute",
                       class_type,
                       py_class_name,
                       identifier);
          return -1;
        }
        break;
      }
    }
  }

  return 0;
}

static int bpy_class_validate(PointerRNA *dummy_ptr, void *py_data, bool *have_function)
{
  return bpy_class_validate_recursive(dummy_ptr, dummy_ptr->type, py_data, have_function);
}

/* TODO: multiple return values like with RNA functions. */
static int bpy_class_call(bContext *C, PointerRNA *ptr, FunctionRNA *func, ParameterList *parms)
{
  PyObject *args;
  PyObject *ret = nullptr, *py_srna = nullptr, *py_class_instance = nullptr, *parmitem;
  PyTypeObject *py_class;
  PropertyRNA *parm;
  ParameterIterator iter;
  PointerRNA funcptr;
  int err = 0, i, ret_len = 0;
  const int flag = RNA_function_flag(func);
  const bool is_staticmethod = (flag & FUNC_NO_SELF) && !(flag & FUNC_USE_SELF_TYPE);
  const bool is_classmethod = (flag & FUNC_NO_SELF) && (flag & FUNC_USE_SELF_TYPE);

  PropertyRNA *pret_single = nullptr;
  void *retdata_single = nullptr;

  PyGILState_STATE gilstate;

#ifdef USE_PEDANTIC_WRITE
  const bool is_readonly_init = !(RNA_struct_is_a(ptr->type, RNA_Operator) ||
                                  RNA_struct_is_a(ptr->type, RNA_Gizmo));
  // const char *func_id = RNA_function_identifier(func);  /* UNUSED */
  /* Testing, for correctness, not operator and not draw function. */
  const bool is_readonly = !(RNA_function_flag(func) & FUNC_ALLOW_WRITE);
#endif

  py_class = static_cast<PyTypeObject *>(RNA_struct_py_type_get(ptr->type));
  /* Rare case. can happen when registering subclasses. */
  if (py_class == nullptr) {
    CLOG_WARN(BPY_LOG_RNA,
              "unable to get Python class for RNA struct '%.200s'",
              RNA_struct_identifier(ptr->type));
    return -1;
  }

  /* XXX, this is needed because render engine calls without a context
   * this should be supported at some point, but at the moment it's not! */
  if (C == nullptr) {
    C = BPY_context_get();
  }

  bpy_context_set(C, &gilstate);
  const ScopedAngeloProgramReadPause program_reads;
  /* Angelo: the whole dispatch into a script's class, from making its instance to converting its result, is the
   * script's (bpy_angelo_guard_confine_render.cc); ended on every return below (the counter needs no GIL). */
  struct GuardDispatch {
    bool began;
    ~GuardDispatch()
    {
      BPY_angelo_guard_class_dispatch_end(began);
    }
  } guard_dispatch{BPY_angelo_guard_class_dispatch_begin(reinterpret_cast<PyObject *>(py_class))};
  /* Angelo: a registered class's method is a callback for an open ownership span, unless it is the sealed operator
   * the runner is dispatching now (BKE_angelo_id_ownership.hh): the default for any Python entry is the document's. */
  std::optional<blender::bke::angelo::ScopedIDOwnershipCallback> owned_by_callback;
  if (!blender::bke::angelo::id_ownership_is_own_class(py_class)) {
    owned_by_callback.emplace();
  }
  /* Both counts are held from here (before the instance is made) to the end of the dispatch; `is_readonly` exists
   * under USE_PEDANTIC_WRITE (defined at the top of this file). */
  struct ClassLifetimeHold {
    bool held = false;
    bool counted = false;
    void hold()
    {
      if (!held) {
        held = true;
        bpy_class_lifetime_lock++;
      }
    }
    void count()
    {
      if (!counted) {
        counted = true;
        bpy_read_only_dispatch_depth++;
      }
    }
    ~ClassLifetimeHold()
    {
      if (held) {
        bpy_class_lifetime_lock--;
      }
      if (counted) {
        bpy_read_only_dispatch_depth--;
      }
    }
  } class_lifetime_hold;
  const bool agent_class = guard_dispatch.began; /* An agent script's class (bpy_angelo_guard_confine_render.cc). */
#ifdef USE_PEDANTIC_WRITE
  if (is_readonly) {
    class_lifetime_hold.count();
    if (agent_class) {
      class_lifetime_hold.hold(); /* The whole read-only dispatch, construction included (see the lock). */
    }
  }
#endif

  /* Annoying! We need to check if the screen gets set to nullptr which is a
   * hint that the file was actually re-loaded. */
  const bool is_valid_wm = (CTX_wm_manager(C) != nullptr);

  if (!(is_staticmethod || is_classmethod)) {
    /* Some data-types (operator, render engine) can store PyObjects for re-use. */
    if (*ptr) {
      void **instance = RNA_struct_instance(ptr);

      if (instance) {
        if (*instance) {
          py_class_instance = static_cast<PyObject *>(*instance);
          Py_INCREF(py_class_instance);
        }
      }
    }
    /* End exception. */

    if (py_class_instance == nullptr) {
      py_srna = pyrna_struct_CreatePyObject(ptr);
    }

    if (py_class_instance) {
      /* Special case, instance is cached. */
    }
    else if (py_srna == nullptr) {
      py_class_instance = nullptr;
      if (PyErr_Occurred()) {
        err = -1; /* So the error is not overridden below. */
      }
    }
    else if (py_srna == Py_None) { /* Probably won't ever happen, but possible. */
      Py_DECREF(py_srna);
      py_class_instance = nullptr;
      if (PyErr_Occurred()) {
        err = -1; /* So the error is not overridden below. */
      }
    }
    else {
#if 0
      /* Skip the code below and call init directly on the allocated 'py_srna'
       * otherwise __init__() always needs to take a second self argument, see pyrna_struct_new().
       * Although this is annoying to have to implement a part of Python's
       * typeobject.c:type_call().
       */
      if (py_class->tp_init) {
#  ifdef USE_PEDANTIC_WRITE
        const int prev_write = rna_disallow_writes;
        rna_disallow_writes = is_readonly_init ? false :
                                                 true; /* Only operators can write on __init__. */
#  endif

        /* True in most cases even when the class itself doesn't define an __init__ function. */
        args = PyTuple_New(0);
        if (py_class->tp_init(py_srna, args, nullptr) < 0) {
          Py_DECREF(py_srna);
          py_srna = nullptr;
          /* Err set below. */
        }
        Py_DECREF(args);
#  ifdef USE_PEDANTIC_WRITE
        rna_disallow_writes = prev_write;
#  endif
      }
      py_class_instance = py_srna;

#else
#  ifdef USE_PEDANTIC_WRITE
      const int prev_write = rna_disallow_writes;
      rna_disallow_writes = is_readonly_init ? false :
                                               true; /* Only operators can write on __init__. */
#  endif

/* 'almost' all the time calling the class isn't needed.
 * We could just do... */
#  if 0
      py_class_instance = py_srna;
      Py_INCREF(py_class_instance);
#  endif
      /*
       * This would work fine, but means __init__ functions wouldn't run.
       * None of Blender's default scripts use __init__ but it's nice to call it
       * for general correctness. just to note why this is here when it could be safely removed.
       */
      py_class_instance = PyObject_CallOneArg(reinterpret_cast<PyObject *>(py_class), py_srna);

#  ifdef USE_PEDANTIC_WRITE
      rna_disallow_writes = prev_write;
#  endif

#endif

      if (py_class_instance == nullptr) {
        if (PyErr_Occurred()) {
          err = -1; /* So the error is not overridden below. */
        }
      }

      Py_DECREF(py_srna);
    }
  }

  /* Initializing the class worked, now run its invoke function. */
  if (err != -1 && (is_staticmethod || is_classmethod || py_class_instance)) {
    PyObject *item = PyObject_GetAttrString(reinterpret_cast<PyObject *>(py_class),
                                            RNA_function_identifier(func));

    /* A confined agent script's method is read as its trampoline: its kind and argument count are those of the
     * callable it runs, and the call goes through the trampoline, so it still runs confined. */
    PyObject *item_runs = item ? BPY_angelo_guard_deferred_function(item) : nullptr;
    PyObject *item_checked = item_runs ? item_runs : item;
    const bool item_type_valid =
        (item != nullptr) &&
        (is_staticmethod ? (PyMethod_Check(item_checked) &&
                            PyFunction_Check(((PyMethodObject *)item_checked)->im_func)) :
                           PyFunction_Check(item_checked));
    /* The function is read again at each call (a class attribute can change after registration), so before any
     * argument is packed its count must fit what this call can fill: slot 0 (the instance or class) and at most the
     * registration's upper bound. A shorter signature is called with the prefix, as before. */
    int code_count = 0;
    bool arity_valid = false;
    if (item_type_valid) {
      code_count = (reinterpret_cast<PyCodeObject *>(PyFunction_GET_CODE(
                        is_staticmethod ? ((PyMethodObject *)item_checked)->im_func : item_checked)))
                       ->co_argcount;
      int min_count;
      int max_count = rna_function_register_arg_count(func, &min_count);
      if (max_count >= 0 && is_staticmethod) {
        max_count++;
        min_count++;
      }
      /* Slot 0 is the instance or class, or the class a static/class method is bound to. */
      UNUSED_VARS(min_count);
      arity_valid = code_count >= 1 && (max_count < 0 || code_count <= max_count);
    }
    if (item_type_valid && arity_valid) {
      funcptr = RNA_pointer_create_discrete(nullptr, RNA_Function, func);
      const int arg_count = is_staticmethod ? code_count - 1 : code_count;
      args = PyTuple_New(arg_count); /* First arg is included in 'item'. */

      if (is_staticmethod) {
        i = 0;
      }
      else if (is_classmethod) {
        /* The tuple owns its items: `py_class` is borrowed (from the RNA type), so the tuple takes its own
         * reference, released with the tuple below (upstream stored the borrowed one). Latent today: the only
         * registrable FUNC_USE_SELF_TYPE function, NodeSocketStandard.draw_color_simple (rna_node_socket.cc), is
         * on a type with no register functions; Python sockets dispatch through NodeSocket.draw_color_simple,
         * which is FUNC_NO_SELF. */
        PyTuple_SET_ITEM(args, 0, Py_NewRef(reinterpret_cast<PyObject *>(py_class)));
        i = 1;
      }
      else {
        PyTuple_SET_ITEM(args, 0, py_class_instance); /* The tuple takes the instance's reference. */
        i = 1;
      }

      RNA_parameter_list_begin(parms, &iter);

      /* Parse function parameters. */
      for (; iter.valid; RNA_parameter_list_next(&iter)) {
        parm = iter.parm;

        /* Only useful for single argument returns, we'll need another list loop for multiple. */
        if (RNA_parameter_flag(parm) & PARM_OUTPUT) {
          ret_len++;
          if (pret_single == nullptr) {
            pret_single = parm;
            retdata_single = iter.data;
          }

          continue;
        }

        if (i < arg_count) {
          parmitem = pyrna_param_to_py(&funcptr, parm, iter.data);
          PyTuple_SET_ITEM(args, i, parmitem);
          i++;
        }
      }

#ifdef USE_PEDANTIC_WRITE
      /* Handle nested draw calls, see: #89253. */
      const bool rna_disallow_writes_prev = rna_disallow_writes;
      rna_disallow_writes = is_readonly ? true : false;
#endif
      /* *** Main Caller *** */

      /* The function is read again at each call: one whose argument count changed since its class was registered
       * would leave argument slots unfilled. */
      if (i == arg_count) {
        const bool guard_entered = BPY_angelo_guard_class_call_enter(
            reinterpret_cast<PyObject *>(py_class), item, RNA_function_identifier(func), ptr->data);
        ret = PyObject_Call(item, args, nullptr);
        BPY_angelo_guard_class_call_leave(guard_entered);
      }
      else {
        /* A rejection like those below (unreachable while the count check above holds): the lock from here. */
        class_lifetime_hold.hold();
        PyErr_Format(PyExc_TypeError,
                     "%.200s.%.200s(): the function now takes %d arguments, not the %d it was registered "
                     "with",
                     RNA_struct_identifier(ptr->type),
                     RNA_function_identifier(func),
                     arg_count,
                     i);
        ret = nullptr;
      }

      /* *** Done Calling *** */

#ifdef USE_PEDANTIC_WRITE
      rna_disallow_writes = rna_disallow_writes_prev;
#endif

      RNA_parameter_list_end(&iter);
      Py_DECREF(item);
      Py_DECREF(args);
    }
    else if (item_type_valid) {
      PyErr_Format(PyExc_TypeError,
                   "%.200s.%.200s(): the function takes %d arguments, more than this call can pass, or none",
                   RNA_struct_identifier(ptr->type),
                   RNA_function_identifier(func),
                   code_count);
      err = -1;
      /* A rejected call releases what the call would have consumed (its method, and its instance, which the
       * argument tuple would have taken), for every class: otherwise each rejected redraw of a panel keeps one.
       * The release runs under the lifetime lock, held from here to the end of the dispatch, so a finalizer (or the
       * error report below) can't unregister the class whose type is read below and by Blender's caller. */
      class_lifetime_hold.hold();
      Py_DECREF(item);
      if (!is_staticmethod && !is_classmethod) {
        Py_XDECREF(py_class_instance);
      }
    }
    else {
      /* As above, for every class (upstream released nothing here). */
      class_lifetime_hold.hold();
      Py_XDECREF(item);
      if (!is_staticmethod && !is_classmethod) {
        Py_XDECREF(py_class_instance);
      }
      PyErr_Print();
      PyErr_Format(PyExc_TypeError,
                   "could not find function %.200s in %.200s to execute callback",
                   RNA_function_identifier(func),
                   RNA_struct_identifier(ptr->type));
      err = -1;
    }
  }
  else {
    /* The error may be already set if the class instance couldn't be created. */
    if (err != -1) {
      PyErr_Format(PyExc_RuntimeError,
                   "could not create instance of %.200s to call callback function '%.200s'",
                   RNA_struct_identifier(ptr->type),
                   RNA_function_identifier(func));
      err = -1;
    }
  }

  if (ret == nullptr) { /* Covers py_class_instance failing too. */
    err = -1;
  }
  else {
    if (ret_len == 0 && ret != Py_None) {
      PyErr_Format(PyExc_RuntimeError,
                   "expected class %.200s, function %.200s to return None, not %.200s",
                   RNA_struct_identifier(ptr->type),
                   RNA_function_identifier(func),
                   Py_TYPE(ret)->tp_name);
      err = -1;
    }
    else if (ret_len == 1) {
      err = pyrna_py_to_prop(&funcptr, pret_single, retdata_single, ret, "", nullptr);

      /* When calling operator functions only gives `Function.result` with no line number
       * since the function has finished calling on error, re-raise the exception with more
       * information since it would be slow to create prefix on every call
       * (when there are no errors). */
      if (err == -1) {
        PyC_Err_Format_Prefix(PyExc_RuntimeError,
                              "class %.200s, function %.200s: incompatible return value ",
                              RNA_struct_identifier(ptr->type),
                              RNA_function_identifier(func));
      }
    }
    else if (ret_len > 1) {

      if (PyTuple_Check(ret) == 0) {
        PyErr_Format(
            PyExc_RuntimeError,
            "expected class %.200s, function %.200s to return a tuple of size %d, not %.200s",
            RNA_struct_identifier(ptr->type),
            RNA_function_identifier(func),
            ret_len,
            Py_TYPE(ret)->tp_name);
        err = -1;
      }
      else if (PyTuple_GET_SIZE(ret) != ret_len) {
        PyErr_Format(PyExc_RuntimeError,
                     "class %.200s, function %.200s to returned %d items, expected %d",
                     RNA_struct_identifier(ptr->type),
                     RNA_function_identifier(func),
                     PyTuple_GET_SIZE(ret),
                     ret_len);
        err = -1;
      }
      else {

        RNA_parameter_list_begin(parms, &iter);

        /* Parse function parameters. */
        for (i = 0; iter.valid; RNA_parameter_list_next(&iter)) {
          parm = iter.parm;

          /* Only useful for single argument returns, we'll need another list loop for multiple. */
          if (RNA_parameter_flag(parm) & PARM_OUTPUT) {
            err = pyrna_py_to_prop(&funcptr,
                                   parm,
                                   iter.data,
                                   PyTuple_GET_ITEM(ret, i++),
                                   "calling class function:",
                                   nullptr);
            if (err) {
              break;
            }
          }
        }

        RNA_parameter_list_end(&iter);
      }
    }
    Py_DECREF(ret);
  }

  if (err != 0) {
    ReportList *reports;
    /* Alert the user, else they won't know unless they see the console. */
    if ((!is_staticmethod) && (!is_classmethod) && (*ptr) &&
        RNA_struct_is_a(ptr->type, RNA_Operator) &&
        (is_valid_wm == (CTX_wm_manager(C) != nullptr)))
    {
      wmOperator *op = static_cast<wmOperator *>(ptr->data);
      reports = op->reports;
    }
    else {
      /* Won't alert users, but they can view in 'info' space. */
      reports = CTX_wm_reports(C);
    }

    if (reports) {
      BPy_errors_to_report(reports);
    }

    /* Also print in the console for Python. */
    PyErr_Print();
    /* Print a small line at ERROR level so that tests that rely on --debug-exit-on-error can
     * fail. This assumes that the majority of the information is already seen in the console via
     * PyErr_Print and should not be duplicated */
    CLOG_ERROR(BPY_LOG_RNA,
               "Python script error in %.200s.%.200s",
               RNA_struct_identifier(ptr->type),
               RNA_function_identifier(func));
  }

  bpy_context_clear(C, &gilstate);

  return err;
}

/**
 * \param decref: When true, decrease the reference.
 */
static void bpy_class_free_ex(PyObject *self, bool decref)
{
#ifdef WITH_PYTHON_MODULE
  /* This can happen when Python has exited before all Blender's RNA types have been freed.
   * In this Python memory management can't run.
   *
   * NOTE(@ideasman42): While I wasn't able to redo locally, it resolves the problem.
   * This happens:
   * - With AUDASPACE on macOS, see: #125376.
   * - With the build-bot on Linux, see: #135195.
   * Ideally this would be resolved
   * by correcting the order classes are freed (before Python exits). */
  if (!Py_IsInitialized()) {
    return;
  }
#endif

  PyGILState_STATE gilstate = PyGILState_Ensure();

  /* Its RNA extension goes (unregistered, replaced by another class of the same id, or freed at exit): the callbacks
   * recorded for this registration go with it (render internals). */
  BPY_angelo_guard_class_unregistered(self);

  /* Breaks re-registering classes. */
  // PyDict_Clear(((PyTypeObject *)self)->tp_dict);

  /* Remove the RNA attribute instead. */

  /* NOTE: it's important to use `delattr` instead of `PyDict_DelItem`
   * to ensure the internal slots are updated (which is also used for assignment). */
  if (PyObject_DelAttr(self, bpy_intern_str_bl_rna) == -1) {
    PyErr_Clear();
  }

#if 0 /* Needs further investigation, too annoying so quiet for now. */
  if (G.debug & G_DEBUG_PYTHON) {
    if (self->ob_refcnt > 1) {
      PyC_ObSpit("zombie class - reference should be 1", self);
    }
  }
#endif

  if (decref) {
    Py_DECREF(self);
  }

  PyGILState_Release(gilstate);
}

static void bpy_class_free(void *pyob_ptr)
{
  /* Don't remove a reference because the argument passed in is from #ExtensionRNA::data
   * which doesn't own the reference.
   * This value is typically stored in #StructRNA::py_type which is handled separately. */
  bool decref = false;
  bpy_class_free_ex(static_cast<PyObject *>(pyob_ptr), decref);
}

/**
 * \return the first base-class which is already registered or null.
 */
static PyTypeObject *bpy_class_check_any_bases_registered(PyTypeObject *cls)
{
  if (PyObject *bases = cls->tp_bases) {
    const int bases_num = PyTuple_GET_SIZE(bases);
    for (int i = 0; i < bases_num; i++) {
      PyTypeObject *base_cls = reinterpret_cast<PyTypeObject *> PyTuple_GET_ITEM(bases, i);
      BLI_assert(PyType_Check(base_cls));
      if (base_cls->tp_dict) {
        if (BPy_StructRNA *py_srna = reinterpret_cast<BPy_StructRNA *>(
                PyDict_GetItem(base_cls->tp_dict, bpy_intern_str_bl_rna)))
        {
          if (PYRNA_STRUCT_IS_VALID(py_srna)) {
            const auto *srna = static_cast<const StructRNA *>(py_srna->ptr->data);
            if (srna->flag & STRUCT_RUNTIME) {
              return base_cls;
            }
          }
        }
      }

      if (PyTypeObject *base_cls_test = bpy_class_check_any_bases_registered(base_cls)) {
        return base_cls_test;
      }
    }
  }
  return nullptr;
}

/**
 * \return the first sub-class which is already registered or null.
 */
static PyTypeObject *bpy_class_check_any_subclasses_registered(PyTypeObject *cls)
{
  PyTypeObject *result = nullptr;
  PyObject *subclasses = static_cast<PyObject *>(cls->tp_subclasses);
  if (subclasses) {
    BLI_assert(PyDict_CheckExact(subclasses));
    PyObject *key = nullptr;
    Py_ssize_t pos = 0;
    PyObject *value = nullptr;
    while (PyDict_Next(subclasses, &pos, &key, &value)) {
      BLI_assert(PyWeakref_CheckRef(value));
      PyObject *value_ref = pyweakref_get_ref(value);
      if (!value_ref) {
        continue;
      }

      PyTypeObject *sub_cls = reinterpret_cast<PyTypeObject *>(value_ref);
      if (sub_cls->tp_dict) {
        if (BPy_StructRNA *py_srna = reinterpret_cast<BPy_StructRNA *>(
                PyDict_GetItem(sub_cls->tp_dict, bpy_intern_str_bl_rna)))
        {
          if (PYRNA_STRUCT_IS_VALID(py_srna)) {
            const auto *srna = static_cast<const StructRNA *>(py_srna->ptr->data);
            if (srna->flag & STRUCT_RUNTIME) {
              result = sub_cls;
            }
          }
        }
      }

      if (!result) {
        result = bpy_class_check_any_subclasses_registered(sub_cls);
      }
      /* NOTE: `result` is now a borrowed reference,
       * Acceptable since the type is kept alive by its instances and defining module. */
      Py_DECREF(value_ref);

      if (result) {
        break;
      }
    }
  }
  return result;
}

void pyrna_alloc_types()
{
  /* NOTE: This isn't essential to run on startup, since sub-types will lazy initialize.
   * But keep running in debug mode so we get immediate notification of bad class hierarchy
   * or any errors in `_bpy_types.py` at load time, so errors don't go unnoticed. */

#ifndef NDEBUG
  PyGILState_STATE gilstate = PyGILState_Ensure();

  PropertyRNA *prop;

  /* Avoid doing this lookup for every getattr. */
  PointerRNA ptr = RNA_blender_rna_pointer_create();
  prop = RNA_struct_find_property(&ptr, "structs");

  RNA_PROP_BEGIN (&ptr, itemptr, prop) {
    PyObject *item = pyrna_struct_Subtype(&itemptr);
    if (item == nullptr) {
      if (PyErr_Occurred()) {
        PyErr_Print();
      }
    }
    else {
      Py_DECREF(item);
    }
  }
  RNA_PROP_END;

  PyGILState_Release(gilstate);
#endif /* !NDEBUG */
}

void BPY_free_srna_pytype(StructRNA *srna)
{
  PyObject *py_ptr = static_cast<PyObject *>(RNA_struct_py_type_get(srna));

  if (py_ptr) {
    /* Remove a reference because `srna` owns it. */
    bool decref = true;
    bpy_class_free_ex(py_ptr, decref);
    RNA_struct_py_type_set(srna, nullptr);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Class Register Method
 * \{ */

#define BPY_TYPEDEF_REGISTERABLE_DOC \
  "type[" \
  ":class:`bpy.types.Panel` | " \
  ":class:`bpy.types.UIList` | " \
  ":class:`bpy.types.Menu` | " \
  ":class:`bpy.types.Header` | " \
  ":class:`bpy.types.Operator` | " \
  ":class:`bpy.types.KeyingSetInfo` | " \
  ":class:`bpy.types.RenderEngine` | " \
  ":class:`bpy.types.AssetShelf` | " \
  ":class:`bpy.types.FileHandler` | " \
  ":class:`bpy.types.PropertyGroup` | " \
  ":class:`bpy.types.AddonPreferences` | " \
  ":class:`bpy.types.NodeTree` | " \
  ":class:`bpy.types.Node` | " \
  ":class:`bpy.types.NodeSocket` | " \
  ":class:`bpy.types.Gizmo` | " \
  ":class:`bpy.types.GizmoGroup`" \
  "]"

/**
 * \warning memory leak!
 *
 * NOTE(@ideasman42): There is currently a bug where moving the registration of a Python class does
 * not properly manage reference-counts from the Python class. As the `srna` owns
 * the Python class this should not be so tricky, but changing the references as
 * you'd expect when changing ownership crashes blender on exit so I had to comment out
 * the #Py_DECREF. This is not so bad because the leak only happens when re-registering
 * (continuously running `SCRIPT_OT_reload`).
 * This should still be fixed.
 */
PyDoc_STRVAR(
    /* Wrap. */
    pyrna_register_class_doc,
    ".. function:: register_class(cls)\n"
    "\n"
    "   Register a subclass of a Blender type class.\n"
    "\n"
    "   :param cls: Registerable Blender class type.\n"
    "   :type cls: " BPY_TYPEDEF_REGISTERABLE_DOC
    "\n"
    "\n"
    "   :raises ValueError:\n"
    "      if the class is not a subclass of a registerable blender class.\n"
    "\n"
    "   .. note::\n"
    "\n"
    "      If the class has a *register* class method it will be called\n"
    "      before registration.\n");
PyMethodDef meth_bpy_register_class = {
    "register_class", pyrna_register_class, METH_O, pyrna_register_class_doc};
static PyObject *pyrna_register_class(PyObject * /*self*/, PyObject *py_class)
{
  bContext *C = nullptr;
  ReportList reports;
  StructRegisterFunc reg;
  StructRNA *srna;
  StructRNA *srna_new;
  const char *identifier;
  PyObject *py_cls_meth;
  const char *error_prefix = "register_class(...):";

  if (!PyType_Check(py_class)) {
    PyErr_Format(PyExc_ValueError,
                 "%s expected a class argument, not '%.200s'",
                 error_prefix,
                 Py_TYPE(py_class)->tp_name);
    return nullptr;
  }

  if (PyDict_GetItem((reinterpret_cast<PyTypeObject *>(py_class))->tp_dict, bpy_intern_str_bl_rna))
  {
    PyErr_Format(PyExc_ValueError,
                 "%s already registered as a subclass '%.200s'",
                 error_prefix,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }

  if (!pyrna_write_check()) {
    PyErr_Format(PyExc_RuntimeError,
                 "%s cannot run in readonly state '%.200s'",
                 error_prefix,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }
  if (const char *refusal = pyrna_class_lifetime_refusal()) {
    PyErr_Format(PyExc_RuntimeError,
                 "%s %s '%.200s'",
                 error_prefix,
                 refusal,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }

  /* WARNING: gets parent classes srna, only for the register function. */
  srna = pyrna_struct_as_srna(py_class, true, "register_class(...):");
  if (srna == nullptr) {
    return nullptr;
  }
  /* Angelo: a confined script registers no preferences class (the review of a121c9a, M2). */
  if (const char *refusal = BPY_angelo_guard_definition_refusal(srna)) {
    BPY_angelo_guard_raise(refusal, "register_class");
    return nullptr;
  }
  /* Refuse before class hooks and before unregister can remove the class's bl_rna. */
  if (BKE_undosys_restore_protects_main() && RNA_struct_is_a(srna, RNA_RenderEngine)) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }

  if (G.debug & G_DEBUG_PYTHON) [[unlikely]] {
    /* Warn if a class being registered uses an already registered base-class or sub-class,
     * both checks are needed otherwise the order of registering could suppress the warning.
     *
     * NOTE(@ideasman42) This is mainly to ensure good practice.
     * Mix-in classes are preferred when sharing functionality is needed,
     * otherwise changes to an Operator for example could unintentionally
     * break another operator that sub-classes it. */
    if (PyTypeObject *base_cls_test = bpy_class_check_any_bases_registered(
            reinterpret_cast<PyTypeObject *>(py_class)))
    {
      fprintf(stderr,
              "%s warning, %.200s: references and already registered base-class %.200s\n",
              error_prefix,
              (reinterpret_cast<PyTypeObject *>(py_class))->tp_name,
              base_cls_test->tp_name);
    }
    if (PyTypeObject *sub_cls_test = bpy_class_check_any_subclasses_registered(
            reinterpret_cast<PyTypeObject *>(py_class)))
    {
      fprintf(stderr,
              "%s warning, %.200s: references and already registered sub-class %.200s\n",
              error_prefix,
              (reinterpret_cast<PyTypeObject *>(py_class))->tp_name,
              sub_cls_test->tp_name);
    }

    /* In practice it isn't useful to manipulate Python properties for `PropertyGroup`
     * instances since the Python objects themselves are not shared,
     * meaning a new Python instance is returned on each attribute access.
     * It may be useful to include other classes in this check - extend as needed.
     * See #141948. */
    if (RNA_struct_is_a(srna, RNA_PropertyGroup)) {
      if (!PyDict_GetItem((reinterpret_cast<PyTypeObject *>(py_class))->tp_dict,
                          bpy_intern_str___slots__))
      {
        fprintf(stderr,
                "%s warning, %.200s: is expected to contain a \"__slots__\" member "
                "to prevent arbitrary assignments.\n",
                error_prefix,
                (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
      }
    }
  }

/* Fails in some cases, so can't use this check, but would like to :| */
#if 0
  if (RNA_struct_py_type_get(srna)) {
    PyErr_Format(PyExc_ValueError,
                 "%s %.200s's parent class %.200s is already registered, this is not allowed",
                 error_prefix,
                 ((PyTypeObject *)py_class)->tp_name,
                 RNA_struct_identifier(srna));
    return nullptr;
  }
#endif

  /* Check that we have a register callback for this type. */
  reg = RNA_struct_register(srna);

  if (!reg) {
    PyErr_Format(PyExc_ValueError,
                 "%s expected a subclass of a registerable "
                 "RNA type (%.200s does not support registration)",
                 error_prefix,
                 RNA_struct_identifier(srna));
    return nullptr;
  }

  /* Get the context, so register callback can do necessary refreshes. */
  C = BPY_context_get();

  /* Call the register callback with reports & identifier. */
  BKE_reports_init(&reports, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);

  identifier = (reinterpret_cast<PyTypeObject *>(py_class))->tp_name;

  /* A confined script's own class is its from before RNA publishes it (render internals). */
  const bool guard_marked = BPY_angelo_guard_class_registering(py_class);

  srna_new = reg(CTX_data_main(C),
                 &reports,
                 py_class,
                 identifier,
                 bpy_class_validate,
                 bpy_class_call,
                 bpy_class_free);

  if (!reports.list.is_empty()) {
    const bool has_error = (BPy_reports_to_error(&reports, PyExc_RuntimeError, false) == -1);
    if (!has_error) {
      BKE_report_print_level_set(&reports, CLG_quiet_get() ? RPT_WARNING : RPT_DEBUG);
      BPy_reports_write_stdout(&reports, error_prefix);
    }
    if (has_error) {
      BKE_reports_free(&reports);
      if (srna_new == nullptr) {
        BPY_angelo_guard_class_register_failed(py_class, guard_marked);
      }
      return nullptr;
    }
  }
  BKE_reports_free(&reports);

  /* Python errors validating are not converted into reports so the check above will fail.
   * the cause for returning nullptr will be printed as an error */
  if (srna_new == nullptr) {
    BPY_angelo_guard_class_register_failed(py_class, guard_marked);
    return nullptr;
  }

  /* Takes a reference to 'py_class'. */
  pyrna_subtype_set_rna(py_class, srna_new);
  BPY_angelo_guard_class_registered(py_class, srna_new); /* A stock class's callbacks (render internals). */

  /* Old srna still references us, keep the check in case registering somehow can free it. */
  if (PyObject *old_py_class = static_cast<PyObject *>(RNA_struct_py_type_get(srna))) {
    RNA_struct_py_type_set(srna, nullptr);
    Py_DECREF(old_py_class);
  }

  /* Can't use this because it returns a dict proxy
   *
   * item = PyObject_GetAttrString(py_class, "__dict__");
   */
  if (pyrna_deferred_register_class(srna_new, reinterpret_cast<PyTypeObject *>(py_class)) != 0) {
    return nullptr;
  }

  /* Update 'struct name property' of the new type, in case:
   *  - it already has a `name_property` defined;
   *  - the current type has a different string property using the same identifier.
   *
   * This allows to keep using the default PropertyGroup `name` property (see the call to
   * #RNA_def_struct_name_property on 'PropertyGroup' StructRNA, in #rna_def_ID_properties), while
   * allowing to override it by another `name` string property in Python sub-types when required.
   */
  PropertyRNA *parent_name_prop = RNA_struct_name_property(srna_new);
  if (parent_name_prop) {
    PropertyRNA *name_prop = RNA_struct_type_find_property(
        srna_new, RNA_property_identifier(parent_name_prop));
    if (name_prop && name_prop != parent_name_prop && RNA_property_type(name_prop) == PROP_STRING)
    {
      RNA_def_struct_name_property(srna_new, name_prop, true);
    }
    else if (name_prop == RNA_struct_name_property(RNA_PropertyGroup)) {
      /* The `name` property inherited from 'PropertyGroup' is read-only, to avoid issues
       * with types that have a fixed set of ID properties. For backwards compatibility,
       * add a writable property here. */
      name_prop = RNA_def_property(srna_new, "name", PROP_STRING, PROP_NONE);
      RNA_def_property_ui_text(name_prop, "Name", "Unique name used in the code and scripting");
      RNA_def_property_duplicate_pointers(srna_new, name_prop);
      RNA_def_struct_name_property(srna_new, name_prop, true);
    }
  }

  /* Call classed register method.
   * Note that zero falls through, no attribute, no error. */
  switch (PyObject_GetOptionalAttr(py_class, bpy_intern_str_register, &py_cls_meth)) {
    case 1: {
      PyObject *ret = PyObject_CallObject(py_cls_meth, nullptr);
      Py_DECREF(py_cls_meth);
      if (ret) {
        Py_DECREF(ret);
      }
      else {
        return nullptr;
      }
      break;
    }
    case -1: {
      return nullptr;
    }
  }

  Py_RETURN_NONE;
}

static int pyrna_srna_contains_pointer_prop_srna(StructRNA *srna_props,
                                                 StructRNA *srna,
                                                 const char **r_prop_identifier)
{
  PropertyRNA *prop;

  /* Verify properties. */
  const ListBaseT<PropertyRNA> *lb = RNA_struct_type_properties(srna);

  for (const Link &link : lb->cast<Link>()) {
    prop = reinterpret_cast<PropertyRNA *>(const_cast<Link *>(&link));
    if (RNA_property_type(prop) == PROP_POINTER && !RNA_property_builtin(prop)) {
      PointerRNA tptr = RNA_pointer_create_discrete(nullptr, RNA_Struct, srna_props);

      if (RNA_property_pointer_type(&tptr, prop) == srna) {
        *r_prop_identifier = RNA_property_identifier(prop);
        return 1;
      }
    }
  }

  return 0;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Class Unregister Method
 * \{ */

PyDoc_STRVAR(
    /* Wrap. */
    pyrna_unregister_class_doc,
    ".. function:: unregister_class(cls)\n"
    "\n"
    "   Unload the Python class from blender.\n"
    "\n"
    "   :param cls: Blender type class, \n"
    "      see :func:`bpy.utils.register_class` for classes which can \n"
    "      be registered.\n"
    "   :type cls: " BPY_TYPEDEF_REGISTERABLE_DOC
    "\n"
    "\n"
    "   .. note::\n"
    "\n"
    "      If the class has an *unregister* class method it will be called\n"
    "      before unregistering.\n");
PyMethodDef meth_bpy_unregister_class = {
    "unregister_class",
    pyrna_unregister_class,
    METH_O,
    pyrna_unregister_class_doc,
};
static PyObject *pyrna_unregister_class(PyObject * /*self*/, PyObject *py_class)
{
  bContext *C = nullptr;
  StructUnregisterFunc unreg;
  StructRNA *srna;
  PyObject *py_cls_meth;
  const char *error_prefix = "unregister_class(...):";

  if (!PyType_Check(py_class)) {
    PyErr_Format(PyExc_ValueError,
                 "%s expected a class argument, not '%.200s'",
                 error_prefix,
                 Py_TYPE(py_class)->tp_name);
    return nullptr;
  }

#if 0
  if (PyDict_GetItem(((PyTypeObject *)py_class)->tp_dict, bpy_intern_str_bl_rna) == nullptr) {
    PyErr_Format(PyExc_ValueError, "%s not a registered as a subclass", error_prefix);
    return nullptr;
  }
#endif

  if (!pyrna_write_check()) {
    PyErr_Format(PyExc_RuntimeError,
                 "%s cannot run in readonly state '%.200s'",
                 error_prefix,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }
  if (const char *refusal = pyrna_class_lifetime_refusal()) {
    PyErr_Format(PyExc_RuntimeError,
                 "%s %s '%.200s'",
                 error_prefix,
                 refusal,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }

  srna = pyrna_struct_as_srna(py_class, false, error_prefix);
  if (srna == nullptr) {
    return nullptr;
  }
  /* Angelo: nor unregisters one, which takes its preferences away (the review of a121c9a, M2). */
  if (const char *refusal = BPY_angelo_guard_definition_refusal(srna)) {
    BPY_angelo_guard_raise(refusal, "unregister_class");
    return nullptr;
  }
  /* Refuse before class hooks and before unregister can remove the class's bl_rna. */
  if (BKE_undosys_restore_protects_main() && RNA_struct_is_a(srna, RNA_RenderEngine)) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }

  if ((srna->flag & STRUCT_RUNTIME) == 0) {
    PyErr_Format(PyExc_RuntimeError,
                 "%s can't unregister a built-in class '%.200s'",
                 error_prefix,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }

  /* Check that we have a unregister callback for this type. */
  unreg = RNA_struct_unregister(srna);

  if (!unreg) {
    PyErr_Format(PyExc_ValueError,
                 "%s expected type '%.200s' subclassed from a registerable RNA type "
                 "(unregister not supported)",
                 error_prefix,
                 (reinterpret_cast<PyTypeObject *>(py_class))->tp_name);
    return nullptr;
  }

  /* Call classed unregister method.
   * Note that zero falls through, no attribute, no error. */
  switch (PyObject_GetOptionalAttr(py_class, bpy_intern_str_unregister, &py_cls_meth)) {
    case 1: {
      PyObject *ret = PyObject_CallObject(py_cls_meth, nullptr);
      Py_DECREF(py_cls_meth);
      if (ret) {
        Py_DECREF(ret);
      }
      else {
        return nullptr;
      }
      break;
    }
    case -1: {
      return nullptr;
    }
  }

  /* Should happen all the time, however it's very slow. */
  if (G.debug & G_DEBUG_PYTHON) {
    /* Remove all properties using this class. */
    StructRNA *srna_iter;
    PropertyRNA *prop_rna;
    const char *prop_identifier = nullptr;

    PointerRNA ptr_rna = RNA_blender_rna_pointer_create();
    prop_rna = RNA_struct_find_property(&ptr_rna, "structs");

    /* Loop over all structs. */
    RNA_PROP_BEGIN (&ptr_rna, itemptr, prop_rna) {
      srna_iter = static_cast<StructRNA *>(itemptr.data);
      if (pyrna_srna_contains_pointer_prop_srna(srna_iter, srna, &prop_identifier)) {
        break;
      }
    }
    RNA_PROP_END;

    if (prop_identifier) {
      PyErr_Format(PyExc_RuntimeError,
                   "%s cannot unregister %s because %s.%s pointer property is using this",
                   error_prefix,
                   RNA_struct_identifier(srna),
                   RNA_struct_identifier(srna_iter),
                   prop_identifier);
      return nullptr;
    }
  }

  /* Get the context, so register callback can do necessary refreshes. */
  C = BPY_context_get();

  /* Call unregister. */
  unreg(CTX_data_main(C), srna); /* Calls bpy_class_free, this decref's py_class. */

  /* Typically `bpy_class_free` will have removed, remove here just in case. */
  if (PyDict_Contains(((PyTypeObject *)py_class)->tp_dict, bpy_intern_str_bl_rna)) [[unlikely]] {
    if (PyDict_DelItem((reinterpret_cast<PyTypeObject *>(py_class))->tp_dict,
                       bpy_intern_str_bl_rna) == -1)
    {
      PyErr_Clear();
    }
  }

  Py_RETURN_NONE;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name RNA Support for extended via the C-API
 * \{ */

void pyrna_struct_type_extend_capi(StructRNA *srna, PyMethodDef *method, PyGetSetDef *getset)
{
  /* See 'add_methods' in Python's 'typeobject.c'. */
  PyTypeObject *type = reinterpret_cast<PyTypeObject *>(pyrna_srna_Subtype(srna));
  PyObject *dict = type->tp_dict;
  if (method != nullptr) {
    for (; method->ml_name != nullptr; method++) {
      PyObject *py_method;

      if (method->ml_flags & METH_CLASS) {
        PyObject *cfunc = PyCFunction_New(method, (PyObject *)type);
        py_method = PyClassMethod_New(cfunc);
        Py_DECREF(cfunc);
      }
      else if (method->ml_flags & METH_STATIC) {
        py_method = PyCFunction_New(method, nullptr);
      }
      else {
        py_method = PyDescr_NewMethod(type, method);
      }

      const int err = PyDict_SetItemString(dict, method->ml_name, py_method);
      Py_DECREF(py_method);
      BLI_assert(!(err < 0));
      UNUSED_VARS_NDEBUG(err);
    }
  }

  if (getset != nullptr) {
    for (; getset->name != nullptr; getset++) {
      PyObject *descr = PyDescr_NewGetSet(type, getset);
      /* Ensure we're not overwriting anything that already exists. */
      BLI_assert(PyDict_GetItem(dict, PyDescr_NAME(descr)) == nullptr);
      PyDict_SetItem(dict, PyDescr_NAME(descr), descr);
      Py_DECREF(descr);
    }
  }
  Py_DECREF(type);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Exported Methods
 * \{ */

/* Access to the 'owner_id' so work-spaces can filter by add-on. */

static PyObject *pyrna_bl_owner_id_get(PyObject * /*self*/)
{
  const char *name = RNA_struct_state_owner_get();
  if (name) {
    return PyUnicode_FromString(name);
  }
  Py_RETURN_NONE;
}

static PyObject *pyrna_bl_owner_id_set(PyObject * /*self*/, PyObject *value)
{
  const char *name;
  if (value == Py_None) {
    name = nullptr;
  }
  else if (PyUnicode_Check(value)) {
    name = PyUnicode_AsUTF8(value);
  }
  else {
    PyErr_Format(PyExc_ValueError,
                 "owner_set(...): "
                 "expected None or a string, not '%.200s'",
                 Py_TYPE(value)->tp_name);
    return nullptr;
  }
  RNA_struct_state_owner_set(name);
  Py_RETURN_NONE;
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

PyMethodDef meth_bpy_owner_id_get = {
    "_bl_owner_id_get",
    reinterpret_cast<PyCFunction>(pyrna_bl_owner_id_get),
    METH_NOARGS,
    nullptr,
};
PyMethodDef meth_bpy_owner_id_set = {
    "_bl_owner_id_set",
    static_cast<PyCFunction>(pyrna_bl_owner_id_set),
    METH_O,
    nullptr,
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

/** \} */

}  // namespace blender
