/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * A yielded stage may own a separate Main, never hidden IDs in the artist Main.
 * Admission is deliberately conservative: only a closed, local ID graph with
 * no incoming references can move. Other stages use the existing bundle path.
 * Python owns binding verification, work budgets, the writer lease and Undo.
 */

#include <Python.h>

#include "MEM_guardedalloc.h"

#include "BLI_memory_utils.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "ANIM_action.hh"
#include "BKE_angelo_stage_links.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_key.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_main_idmap.hh"
#include "BKE_scene.hh"
#include "BKE_undo_system.hh"

#include "DEG_depsgraph_build.hh"

#include "DNA_curve_types.h"
#include "DNA_key_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "../../editors/undo/angelo_commit_rights.hh"

#include "bpy_angelo_stage.hh"
#include "bpy_angelo_stage_layers.hh"
#include "bpy_angelo_stage_relink.hh"
#include "bpy_angelo_undo.hh"
#include "bpy_rna.hh"

namespace blender {

static constexpr const char *capsule_name = "angelo.private_stage_main";

struct PrivateStage {
  Main main;
  /* Declared after `main` so C++ reverse-order destruction ALWAYS unregisters detached ID
   * addresses before `~Main()` frees them, even if a capsule is released off-main. */
  AngeloDetachedIDRegistration detached_registration;
  Main *source_main = nullptr;
  Scene *anchor = nullptr;
  uint anchor_uid = 0;
  bool attached = false;
};

bool BPY_angelo_stage_is_detached(const ID *id)
{
  return BKE_angelo_stage_is_detached(id);
}

static bool require_main_thread()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "Native stage ownership requires Blender's main thread");
    return false;
  }
  return true;
}

static bool id_from_python(PyObject *object, ID **id)
{
  if (BPy_StructRNA_Check(object)) {
    if (pyrna_struct_validity_check(reinterpret_cast<BPy_StructRNA *>(object)) == -1) {
      return false;
    }
    if (pyrna_id_FromPyObject(object, id) && *id) {
      return true;
    }
  }
  PyErr_SetString(PyExc_TypeError, "Expected a live Blender ID");
  return false;
}

static void capsule_free(PyObject *capsule)
{
  PrivateStage *stage = static_cast<PrivateStage *>(PyCapsule_GetPointer(capsule, capsule_name));
  /* Main-thread lifetime requirement: detached stage capsules MUST be kept and released on
   * Blender's main thread because ~Main() frees IDs and invalidates Python RNA wrappers.
   * Detached-ID registry cleanup is tied to `PrivateStage::detached_registration`'s destructor
   * (running under its mutex before `~Main()`), so even an off-main release cannot leave stale
   * detached addresses behind. */
  MEM_delete(stage);
}

static bool is_stage_scene(const ID *id)
{
  if (GS(id->name) != ID_SCE) {
    return false;
  }
  const IDProperty *tag = IDP_GetPropertyFromGroup_null(id->properties, "_angelo_program_stage");
  return tag && ((tag->type == IDP_STRING && tag->len > 1) ||
                 (ELEM(tag->type, IDP_BOOLEAN, IDP_INT) && IDP_int_or_bool_get(tag)));
}

static bool supported_id(const ID *id)
{
  /* Avoid resource, editor, library and simulation lifetimes. They remain fully
   * supported by file-backed staging. Embedded IDs are checked with their owner. */
  if (GS(id->name) == ID_OB) {
    const Object &object = *reinterpret_cast<const Object *>(id);
    /* Simulation caches contain non-ID runtime pointers outside foreach-ID's
     * ownership proof. Keep those objects, and interactive edit state, on the
     * existing serialized path. */
    if (object.mode != OB_MODE_OBJECT || object.soft || object.rigidbody_object ||
        object.rigidbody_constraint || object.lightprobe_cache != nullptr ||
        !object.particlesystem.is_empty())
    {
      return false;
    }
  }
  else if (GS(id->name) == ID_CU_LEGACY) {
    const Curve &curve = *reinterpret_cast<const Curve *>(id);
    /* Live Curve/Font edit data holds editor runtime state outside foreach-ID's proof. */
    if (curve.editnurb != nullptr || curve.editfont != nullptr) {
      return false;
    }
  }
  return ELEM(GS(id->name),
              ID_SCE,
              ID_GR,
              ID_OB,
              ID_ME,
              ID_CU_LEGACY,
              ID_CV,
              ID_GP,
              ID_LP,
              ID_MA,
              ID_NT,
              ID_AC,
              ID_AR,
              ID_KE,
              ID_CA,
              ID_LA) &&
         !ID_IS_LINKED(id) && !ID_IS_OVERRIDE_LIBRARY(id) &&
         !(id->tag & (ID_TAG_NO_MAIN | ID_TAG_NO_USER_REFCOUNT | ID_TAG_TEMP_MAIN));
}

static void move_ids(Main &source, Main &destination, const Span<ID *> ids)
{
  BKE_main_relations_free(&source);
  BKE_main_relations_free(&destination);
  animrig::Slot::users_invalidate(source);
  animrig::Slot::users_invalidate(destination);
  for (ID *id : ids) {
    if (source.id_map) {
      BKE_main_idmap_remove_id(source.id_map, id);
    }
    BKE_libblock_management_main_remove(&source, id);
  }
  for (ID *id : ids) {
    BKE_libblock_management_main_add(&destination, id);
    if (destination.id_map) {
      BKE_main_idmap_insert_id(destination.id_map, id);
    }
  }
  /* No references cross this boundary, so user counts and collection links stay
   * exact. No artist depsgraph uses these IDs; its topology is unchanged. */
}

static PyObject *stage_detach(PyObject * /*self*/, PyObject *args)
{
  if (!require_main_thread()) {
    return nullptr;
  }
  if (BKE_undosys_restore_protects_main()) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }
  PyObject *py_scene, *py_ids, *py_anchor;
  if (!PyArg_ParseTuple(args, "OOO:detach", &py_scene, &py_ids, &py_anchor)) {
    return nullptr;
  }
  ID *scene_id, *anchor_id;
  if (!id_from_python(py_scene, &scene_id) || !id_from_python(py_anchor, &anchor_id)) {
    return nullptr;
  }
  if (!is_stage_scene(scene_id) || GS(anchor_id->name) != ID_SCE || anchor_id == scene_id) {
    PyErr_SetString(PyExc_ValueError, "Expected a private stage and a distinct artist scene");
    return nullptr;
  }
  PyObject *sequence = PySequence_Fast(py_ids, "Expected owned stage IDs");
  if (!sequence) {
    return nullptr;
  }
  const Py_ssize_t size = PySequence_Fast_GET_SIZE(sequence);
  if (size < 1 || size > 2048) {
    Py_DECREF(sequence);
    Py_RETURN_NONE;
  }
  Set<ID *> owned;
  for (Py_ssize_t i = 0; i < size; i++) {
    ID *id;
    if (!id_from_python(PySequence_Fast_GET_ITEM(sequence, i), &id)) {
      Py_DECREF(sequence);
      return nullptr;
    }
    if (!supported_id(id) || (GS(id->name) == ID_SCE && id != scene_id)) {
      Py_DECREF(sequence);
      Py_RETURN_NONE;
    }
    owned.add(id);
  }
  Py_DECREF(sequence);
  if (!owned.contains(scene_id) || owned.contains(anchor_id)) {
    Py_RETURN_NONE;
  }

  Main *source = G_MAIN;
  Vector<ID *> ids;
  bool has_anchor = false;
  ID *id;
  FOREACH_MAIN_ID_BEGIN (source, id) {
    if (owned.contains(id)) {
      ids.append(id);
    }
    has_anchor |= id == anchor_id;
  }
  FOREACH_MAIN_ID_END;
  if (ids.size() != owned.size() || !has_anchor) {
    PyErr_SetString(PyExc_ValueError, "Stage IDs and artist scene must belong to current Main");
    return nullptr;
  }

  const auto walk_flags = IDWALK_READONLY | IDWALK_INCLUDE_UI |
                          IDWALK_DO_INTERNAL_RUNTIME_POINTERS | IDWALK_DO_LIBRARY_POINTER;
  /* Include owned embedded node trees and the master collection. Non-owning
   * embedded references must pass the same closure test as any other link. */
  Set<ID *> closure = owned;
  for (ID *item : ids) {
    BKE_library_foreach_ID_link(
        source,
        item,
        [&closure](LibraryIDLinkCallbackData *data) {
          if ((data->cb_flag & IDWALK_CB_EMBEDDED) && *data->id_pointer) {
            closure.add(*data->id_pointer);
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        walk_flags);
  }
  bool closed = true;
  FOREACH_MAIN_ID_BEGIN (source, id) {
    const bool inside = owned.contains(id);
    BKE_library_foreach_ID_link(
        source,
        id,
        [&](LibraryIDLinkCallbackData *data) {
          ID *target = *data->id_pointer;
          if (target && closure.contains(target) != inside) {
            closed = false;
            return IDWALK_RET_STOP_ITER;
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        walk_flags);
    if (!closed) {
      break;
    }
  }
  FOREACH_MAIN_ID_END;
  if (!closed) {
    Py_RETURN_NONE; /* No mutation: use the existing serialized path. */
  }

  PrivateStage *stage = MEM_new<PrivateStage>(__func__);
  PyObject *capsule = PyCapsule_New(stage, capsule_name, capsule_free);
  if (!capsule) {
    MEM_delete(stage);
    return nullptr;
  }
  stage->source_main = source;
  stage->anchor = reinterpret_cast<Scene *>(anchor_id);
  stage->anchor_uid = anchor_id->session_uid;
  BKE_main_init_from_reference(stage->main, *source);
  /* Evaluated IDs and graphs belong to their original Main. Release them before
   * moving the original stage IDs; resume rebuilds after the usual preflight. */
  Scene *stage_scene = reinterpret_cast<Scene *>(scene_id);
  DEG_relations_tag_update_for_scene(source, stage_scene);
  BKE_scene_free_depsgraph_hash(stage_scene);
  move_ids(*source, stage->main, ids);
  stage->detached_registration.register_ids(ids);
  return capsule;
}

static PyObject *stage_attach(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (!require_main_thread()) {
    return nullptr;
  }
  PyObject *capsule;
  PyObject *operation_scope = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : Py_None;
  if (kwargs) {
    Py_ssize_t position = 0;
    PyObject *key, *value;
    while (PyDict_Next(kwargs, &position, &key, &value)) {
      if (PyUnicode_Check(key) && PyUnicode_CompareWithASCIIString(key, "commit_scope") == 0) {
        operation_scope = value;
        break;
      }
    }
  }
  /* Native tuple/Unicode reads above do not invoke caller conversions. Own the operation before
   * normal keyword parsing, including possible equality methods of unusual keyword objects. */
  if (operation_scope != Py_None && !BPY_angelo_undo_operation_begin(operation_scope)) {
    return nullptr;
  }
  Py_INCREF(operation_scope);
  BLI_SCOPED_DEFER([&]() {
    if (operation_scope != Py_None) {
      BPY_angelo_undo_operation_end(operation_scope);
    }
    Py_DECREF(operation_scope);
  });
  PyObject *commit_scope = Py_None;
  static const char *keywords[] = {"stage_capsule", "commit_scope", nullptr};
  if (!PyArg_ParseTupleAndKeywords(
          args, kwargs, "O|O:attach", const_cast<char **>(keywords), &capsule, &commit_scope))
  {
    return nullptr;
  }
  if (commit_scope != operation_scope) {
    PyErr_SetString(PyExc_RuntimeError, "The native stage commit scope changed during parsing");
    return nullptr;
  }
  if (commit_scope != Py_None &&
      !BPY_angelo_undo_register_stage_ids(commit_scope, G_MAIN, {}))
  {
    return nullptr;
  }
  PrivateStage *stage = static_cast<PrivateStage *>(PyCapsule_GetPointer(capsule, capsule_name));
  if (!stage) {
    return nullptr;
  }
  if (stage->attached) {
    PyErr_SetString(PyExc_RuntimeError, "The native stage has already been consumed");
    return nullptr;
  }
  bool same_document = false;
  if (stage->source_main == G_MAIN) {
    for (Scene &scene : G_MAIN->scenes) {
      if (&scene == stage->anchor && scene.id.session_uid == stage->anchor_uid) {
        same_document = true;
        break;
      }
    }
  }
  if (!same_document) {
    PyErr_SetString(PyExc_RuntimeError, "The native stage belongs to a previous document");
    return nullptr;
  }
  Vector<ID *> ids;
  Vector<AngeloCommitIDIdentity> native_identities;
  const Scene *stage_scene = nullptr;
  ID *id;
  FOREACH_MAIN_ID_BEGIN (&stage->main, id) {
    ids.append(id);
    if (stage_scene == nullptr && is_stage_scene(id)) {
      stage_scene = reinterpret_cast<const Scene *>(id);
    }
    if (commit_scope != Py_None) {
      /* Capture from the actually owned private Main before the move consumes it. These rows
       * remain provenance observations even if later admission refuses deletion authority. */
      native_identities.append({id, id->session_uid, short(GS(id->name))});
    }
  }
  FOREACH_MAIN_ID_END;
  stage->detached_registration.clear();
  move_ids(stage->main, *G_MAIN, ids);
  if (stage_scene != nullptr) {
    /* Only the private stage scene needs relations tagged; artist scenes are untouched. */
    DEG_relations_tag_update_for_scene(G_MAIN, stage_scene);
  }
  stage->attached = true;
  /* This is the actual detached Main inventory, including non-linkable Main IDs such as Keys.
   * Never reconstruct authority from the caller's old list, stage name or custom-property tag.
   * Registration retains these original observations before checking deletion eligibility. A
   * refusal after move leaves the stage attached; it cannot be retried as another transfer. */
  if (commit_scope != Py_None &&
      !BPY_angelo_undo_register_stage_ids(commit_scope, G_MAIN, native_identities))
  {
    PyObject *registration_error = PyErr_GetRaisedException();
    PyErr_SetString(PyExc_RuntimeError,
                    "Native stage IDs were attached but cleanup ownership registration failed; "
                    "the stage remains attached to Main");
    PyObject *error = PyErr_GetRaisedException();
    if (registration_error) {
      PyException_SetCause(error, registration_error); /* Steals the original exception. */
    }
    PyErr_SetRaisedException(error);
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyObject *stage_discard(PyObject * /*self*/, PyObject *capsule)
{
  if (!require_main_thread()) {
    return nullptr;
  }
  PrivateStage *stage = static_cast<PrivateStage *>(PyCapsule_GetPointer(capsule, capsule_name));
  if (!stage) {
    return nullptr;
  }
  stage->detached_registration.clear();
  BKE_main_clear(stage->main);
  stage->attached = true;
  Py_RETURN_NONE;
}

/**
 * Prove strict native ownership for a resident private stage.
 *
 * Returns true and populates `out_ids` (including automatically discovered locally owned `Key`
 * datablocks for staged meshes/curves/lattices) when every eligibility and isolation invariant
 * holds. Returns false WITHOUT setting a Python exception when the stage is ineligible so callers
 * cleanly fall back to suspend/rehydrate; returns false WITH a Python exception set only on API
 * misuse (e.g., freed/invalid Python wrapper).
 */
static bool verify_resident_stage(Main *source,
                                  ID *scene_id,
                                  ID *anchor_id,
                                  PyObject *py_ids,
                                  Vector<ID *> &out_ids)
{
  out_ids.clear();
  if (!is_stage_scene(scene_id) || GS(anchor_id->name) != ID_SCE || anchor_id == scene_id ||
      scene_id->session_uid == 0 || !supported_id(scene_id) ||
      (scene_id->flag & ID_FLAG_FAKEUSER) != 0)
  {
    return false;
  }
  PyObject *sequence = PySequence_Fast(py_ids, "Expected owned stage IDs");
  if (!sequence) {
    return false;
  }
  const Py_ssize_t size = PySequence_Fast_GET_SIZE(sequence);
  if (size < 1 || size > 2048) {
    Py_DECREF(sequence);
    return false;
  }
  Set<ID *> owned;
  for (Py_ssize_t i = 0; i < size; i++) {
    ID *id;
    if (!id_from_python(PySequence_Fast_GET_ITEM(sequence, i), &id)) {
      Py_DECREF(sequence);
      return false;
    }
    if (!supported_id(id) || (id->flag & ID_FLAG_FAKEUSER) != 0 ||
        (GS(id->name) == ID_SCE && id != scene_id) || id->session_uid == 0 ||
        id->session_uid < scene_id->session_uid)
    {
      Py_DECREF(sequence);
      return false;
    }
    owned.add(id);
  }
  Py_DECREF(sequence);
  if (!owned.contains(scene_id) || owned.contains(anchor_id)) {
    return false;
  }

  /* Verify every candidate ID and the anchor scene live in current Main. */
  Set<ID *> main_ids;
  bool has_anchor = false;
  ID *id;
  FOREACH_MAIN_ID_BEGIN (source, id) {
    main_ids.add(id);
    if (owned.contains(id)) {
      out_ids.append(id);
    }
    has_anchor |= id == anchor_id;
  }
  FOREACH_MAIN_ID_END;
  if (out_ids.size() != owned.size() || !has_anchor) {
    out_ids.clear();
    return false;
  }

  /* Prove strict native reachability from `scene_id` via outgoing non-UI links, and automatically
   * expand with owned `Key` datablocks for staged ID_ME/ID_CU_LEGACY/ID_LT. Any external-origin or
   * fake-user Key causes a clean decline so the stage falls back to suspend/rehydrate. */
  const auto reach_flags = IDWALK_READONLY | IDWALK_DO_INTERNAL_RUNTIME_POINTERS |
                           IDWALK_DO_LIBRARY_POINTER;
  Set<ID *> reachable;
  Vector<ID *> worklist;
  reachable.add(scene_id);
  worklist.append(scene_id);
  bool key_declined = false;

  auto admit_owned_key = [&](ID *owner_id) {
    if (!ELEM(GS(owner_id->name), ID_ME, ID_CU_LEGACY, ID_LT)) {
      return;
    }
    Key *key = BKE_key_from_id(owner_id);
    if (key == nullptr) {
      return;
    }
    ID *key_id = &key->id;
    if (!main_ids.contains(key_id) || !supported_id(key_id) ||
        (key_id->flag & ID_FLAG_FAKEUSER) != 0 || key_id->session_uid == 0 ||
        key_id->session_uid < scene_id->session_uid)
    {
      key_declined = true;
      return;
    }
    if (owned.add(key_id)) {
      out_ids.append(key_id);
    }
    if (reachable.add(key_id)) {
      worklist.append(key_id);
    }
  };

  while (!worklist.is_empty() && !key_declined) {
    ID *curr = worklist.pop_last();
    admit_owned_key(curr);
    if (key_declined || out_ids.size() > 2048) {
      key_declined = true;
      break;
    }
    BKE_library_foreach_ID_link(
        source,
        curr,
        [&](LibraryIDLinkCallbackData *data) {
          ID *target = *data->id_pointer;
          if (target == nullptr) {
            return IDWALK_RET_NOP;
          }
          if (data->cb_flag & IDWALK_CB_EMBEDDED) {
            if (reachable.add(target)) {
              worklist.append(target);
            }
            return IDWALK_RET_NOP;
          }
          if (owned.contains(target) && reachable.add(target)) {
            worklist.append(target);
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        reach_flags);
  }
  if (key_declined || out_ids.size() > 2048) {
    out_ids.clear();
    return false;
  }
  for (ID *item : out_ids) {
    if (!reachable.contains(item)) {
      out_ids.clear();
      return false;
    }
  }

  /* Collect embedded IDs owned by `out_ids` and prove zero incoming references from any external
   * ID in Main (including UI screens/workspaces/areas via IDWALK_INCLUDE_UI). */
  const auto walk_flags = IDWALK_READONLY | IDWALK_INCLUDE_UI |
                          IDWALK_DO_INTERNAL_RUNTIME_POINTERS | IDWALK_DO_LIBRARY_POINTER;
  Set<ID *> closure = owned;
  for (ID *item : out_ids) {
    BKE_library_foreach_ID_link(
        source,
        item,
        [&closure](LibraryIDLinkCallbackData *data) {
          if ((data->cb_flag & IDWALK_CB_EMBEDDED) && *data->id_pointer) {
            closure.add(*data->id_pointer);
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        walk_flags);
  }
  bool incoming = false;
  FOREACH_MAIN_ID_BEGIN (source, id) {
    if (owned.contains(id)) {
      continue;
    }
    BKE_library_foreach_ID_link(
        source,
        id,
        [&](LibraryIDLinkCallbackData *data) {
          ID *target = *data->id_pointer;
          if (target && closure.contains(target)) {
            incoming = true;
            return IDWALK_RET_STOP_ITER;
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        walk_flags);
    if (incoming) {
      break;
    }
  }
  FOREACH_MAIN_ID_END;
  if (incoming) {
    out_ids.clear();
    return false;
  }
  return true;
}

/**
 * Register a single-poll resident private stage with the active native commit Undo scope without
 * detaching and re-attaching IDs or tearing down its depsgraph.
 *
 * When `commit_scope` is None, runs the exact native ownership & isolation proof read-only as a
 * preflight probe before `commit_started` is journaled (returning True if eligible, None if the
 * caller should fall back to suspend/rehydrate). When `commit_scope` is provided, binds cleanup
 * authority on success (True) or returns None on any proof/eligibility decline.
 */
static PyObject *stage_register_resident(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (!require_main_thread()) {
    return nullptr;
  }
  PyObject *operation_scope = PyTuple_GET_SIZE(args) > 3 ? PyTuple_GET_ITEM(args, 3) : Py_None;
  if (kwargs) {
    Py_ssize_t position = 0;
    PyObject *key, *value;
    while (PyDict_Next(kwargs, &position, &key, &value)) {
      if (PyUnicode_Check(key) && PyUnicode_CompareWithASCIIString(key, "commit_scope") == 0) {
        operation_scope = value;
        break;
      }
    }
  }
  /* Outside an active commit scope (`commit_scope=None` preflight), refuse while Sculpt recovery
   * or another native commit protects Main (matching `stage_detach`). When `commit_scope` is
   * provided, `BPY_angelo_undo_operation_begin` verifies that this exact scope owns Main. */
  if (operation_scope == Py_None && BKE_undosys_restore_protects_main()) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }
  if (operation_scope != Py_None && !BPY_angelo_undo_operation_begin(operation_scope)) {
    return nullptr;
  }
  Py_INCREF(operation_scope);
  BLI_SCOPED_DEFER([&]() {
    if (operation_scope != Py_None) {
      BPY_angelo_undo_operation_end(operation_scope);
    }
    Py_DECREF(operation_scope);
  });
  PyObject *py_scene, *py_ids, *py_anchor, *commit_scope = Py_None;
  static const char *keywords[] = {
      "stage_scene", "owned_ids", "anchor_scene", "commit_scope", nullptr};
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwargs,
                                   "OOO|O:register_resident",
                                   const_cast<char **>(keywords),
                                   &py_scene,
                                   &py_ids,
                                   &py_anchor,
                                   &commit_scope))
  {
    return nullptr;
  }
  if (commit_scope != operation_scope) {
    PyErr_SetString(PyExc_RuntimeError, "The native stage commit scope changed during parsing");
    return nullptr;
  }
  if (commit_scope != Py_None && !BPY_angelo_undo_register_stage_ids(commit_scope, G_MAIN, {})) {
    return nullptr;
  }
  ID *scene_id, *anchor_id;
  if (!id_from_python(py_scene, &scene_id) || !id_from_python(py_anchor, &anchor_id)) {
    return nullptr;
  }
  Main *source = G_MAIN;
  Vector<ID *> ids;
  if (!verify_resident_stage(source, scene_id, anchor_id, py_ids, ids)) {
    if (PyErr_Occurred()) {
      return nullptr;
    }
    Py_RETURN_NONE;
  }
  if (commit_scope == Py_None) {
    Py_RETURN_TRUE;
  }

  Vector<AngeloCommitIDIdentity> native_identities;
  native_identities.reserve(ids.size());
  for (ID *item : ids) {
    native_identities.append({item, item->session_uid, short(GS(item->name))});
  }
  if (!BPY_angelo_undo_register_stage_ids(commit_scope, source, native_identities)) {
    return nullptr;
  }
  Py_RETURN_TRUE;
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

static PyMethodDef methods[] = {
    {"detach",
     stage_detach,
     METH_VARARGS,
     "Move a closed private stage out of Main, or return None without modifying it. "
     "Returned capsules must be kept and released on Blender's main thread."},
    {"attach",
     reinterpret_cast<PyCFunction>(stage_attach),
     METH_VARARGS | METH_KEYWORDS,
     "Consume private ownership and restore the stage to Main, optionally binding commit ownership."},
    {"register_resident",
     reinterpret_cast<PyCFunction>(stage_register_resident),
     METH_VARARGS | METH_KEYWORDS,
     "Bind commit cleanup ownership for a single-poll resident private stage without detach/attach."},
    {"discard",
     stage_discard,
     METH_O,
     "Free detached IDs; never free IDs already restored to Main."},
    {"relink",
     BPY_angelo_stage_relink,
     METH_VARARGS,
     "(outside, journal): point the given stage IDs' links at the second ID of each (old, new) "
     "pair, users and non-users alike; outside: the IDs they still name outside themselves."},
    {"unrelink",
     BPY_angelo_stage_unrelink,
     METH_O,
     "(restored, skipped): restore exactly the slots a relink journal changed, once."},
    {"reach",
     BPY_angelo_stage_reach,
     METH_VARARGS,
     "(roots, exclude, limit[, provenance]) -> (reached or None past the limit, animated): every "
     "ID the roots reach by any link; a false fourth positional argument skips a library "
     "override's links to what it overrides."},
    {"copy_plain",
     BPY_angelo_stage_copy_plain,
     METH_O,
     "A plain local copy (never linked, never an override, never in live RBW collections) with no "
     "users, or None."},
    {"copy_isolated",
     BPY_angelo_stage_copy_isolated,
     METH_O,
     "A private stage copy of a non-embedded original ID in the current document Main (raises "
     "ValueError for embedded, temp_data(), evaluated, or out-of-Main IDs) with no users that "
     "never joins live scene-system collections or resets live simulation caches, or None for an "
     "uncopyable in-Main ID type."},
    {"copy_isolated_batch",
     BPY_angelo_stage_copy_isolated_batch,
     METH_VARARGS,
     "Private stage copies of non-embedded original IDs in the current document Main: validates "
     "distinct sources once against Main (raises ValueError for embedded, temp_data(), evaluated, "
     "or out-of-Main IDs) and returns count copies per source in instance-major order, or None "
     "for an uncopyable in-Main ID type."},
    {"links",
     BPY_angelo_stage_links,
     METH_O,
     "[(owner, holder, target, flags)]: every ID pointer foreach_ID_link visits on the given IDs, "
     "read only (flags: the LINK_* constants)."},
    {"persisted_link_counts",
     BPY_angelo_stage_persisted_link_counts,
     METH_VARARGS,
     "(totals, per_id): aggregate persisted forward-reachable ID pointer counts from root across "
     "owned_ids without scanning unrelated Main IDs."},
    {"session_uid_last",
     BPY_angelo_stage_session_uid_last,
     METH_NOARGS,
     "The newest session UID given so far: IDs made later have greater ones."},
    {"stand_in",
     BPY_angelo_stage_stand_in,
     METH_O,
     "A new, empty local ID of the given ID's type with no users, or None for a type with none."},
    {"seed_scene_settings",
     BPY_angelo_stage_seed_scene_settings,
     METH_VARARGS,
     "Copy stored Scene settings into a held stage, with its private camera and bake cage."},
    {"layer_flags",
     BPY_angelo_stage_layer_flags,
     METH_VARARGS,
     "(depth, name, exclude (1) and previously-excluded (2) bits, linked, session UID) of each "
     "layer collection, depth first."},
    {"set_layer_flags",
     BPY_angelo_stage_set_layer_flags,
     METH_VARARGS,
     "Write back every layer collection's exclude and previously-excluded bits, depth first."},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_stage",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_stage_module()
{
  PyObject *result = PyModule_Create(&module);
  if (result != nullptr && !BPY_angelo_stage_add_link_flags(result)) {
    Py_DECREF(result);
    return nullptr;
  }
  return result;
}

}  // namespace blender
