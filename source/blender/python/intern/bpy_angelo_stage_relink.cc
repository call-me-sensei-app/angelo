/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * ``_angelo_stage.relink``, ``unrelink``, ``links``, ``reach``, ``stand_in`` and ``copy_plain``:
 * a private stage's own links (BKE_angelo_stage_links.hh; doc/angelo/agent_execution.rst,
 * "Links between staged copies"). Main thread only; refused while Undo restores Main.
 */

#include <Python.h>

#include <cstring>
#include <string>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "DNA_ID.h"

#include "BKE_angelo_stage_links.hh"
#include "BKE_colortools.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_image_format.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_scene.hh"
#include "BKE_undo_system.hh"

#include "DNA_scene_types.h"

#include "RNA_access.hh"
#include "RNA_enum_types.hh"

#include "bpy_angelo_stage.hh"
#include "bpy_angelo_stage_relink.hh"
#include "bpy_rna.hh"

namespace blender {

static constexpr const char *journal_capsule = "angelo.stage_relink_journal";
static constexpr Py_ssize_t max_ids = 65536;

static bool allowed()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "Native stage ownership requires Blender's main thread");
    return false;
  }
  /* Never while an Undo restore replaces Main; a native commit's own capture scope is the commit
   * itself (stage_links.commit relinks inside it). */
  if (BKE_undosys_restore_protects_main() && !BKE_undosys_capture_scope_active()) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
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

PyObject *BPY_angelo_stage_seed_scene_settings(PyObject * /*self*/, PyObject *args)
{
  if (!allowed()) {
    return nullptr;
  }
  if (BKE_undosys_restore_protects_main()) {
    PyErr_SetString(PyExc_RuntimeError, BKE_undosys_restore_refusal_message());
    return nullptr;
  }
  PyObject *py_source, *py_stage, *py_camera, *py_cage;
  int copy_custom_properties = 0;
  if (!PyArg_ParseTuple(args, "OOOO|p:seed_scene_settings", &py_source, &py_stage, &py_camera,
                        &py_cage, &copy_custom_properties)) {
    return nullptr;
  }
  ID *source_id, *stage_id, *camera_id = nullptr, *cage_id = nullptr;
  if (!id_from_python(py_source, &source_id) || !id_from_python(py_stage, &stage_id) ||
      (py_camera != Py_None && !id_from_python(py_camera, &camera_id)) ||
      (py_cage != Py_None && !id_from_python(py_cage, &cage_id)))
  {
    return nullptr;
  }
  if (GS(source_id->name) != ID_SCE || GS(stage_id->name) != ID_SCE || stage_id->lib ||
      !BKE_angelo_stage_in_main(*G_MAIN, {source_id, stage_id}) ||
      (camera_id && GS(camera_id->name) != ID_OB) || (cage_id && GS(cage_id->name) != ID_OB))
  {
    PyErr_SetString(PyExc_ValueError, "Expected an artist Scene and a private stage in Main");
    return nullptr;
  }
  const Scene &source = *reinterpret_cast<const Scene *>(source_id);
  Scene &stage = *reinterpret_cast<Scene *>(stage_id);
  auto *camera = reinterpret_cast<Object *>(camera_id);
  auto *cage = reinterpret_cast<Object *>(cage_id);
  if (BKE_angelo_is_stage_scene(source) || !BKE_angelo_stage_held(stage) ||
      (camera && !BKE_scene_object_find(*G_MAIN, &stage, camera)) ||
      (cage && !BKE_scene_object_find(*G_MAIN, &stage, cage)))
  {
    PyErr_SetString(PyExc_ValueError, "Expected a held stage with its own camera and bake cage");
    return nullptr;
  }
  /* Follow the Scene ID copy's ownership rules for RenderData, including
   * backing storage that has no writable RNA declaration. The graph, view
   * layer and tool settings belong to the already isolated destination. */
  stage.r.views.free_no_destruct();
  BKE_image_format_free(&stage.r.im_format);
  BKE_image_format_free(&stage.r.bake.im_format);
  BKE_curvemapping_free_data(&stage.r.mblur_shutter_curve);
  stage.r = dna::shallow_copy(source.r);
  stage.r.layers.clear_no_delete();
  BLI_duplicatelist(&stage.r.views, &source.r.views);
  BKE_image_format_copy(&stage.r.im_format, &source.r.im_format);
  BKE_image_format_copy(&stage.r.bake.im_format, &source.r.bake.im_format);
  BKE_curvemapping_copy_data(&stage.r.mblur_shutter_curve, &source.r.mblur_shutter_curve);
  stage.r.bake.cage_object = cage;

  stage.camera = camera;
  stage.flag = source.flag;
  stage.safe_areas = source.safe_areas;
  stage.audio = source.audio;
  stage.playback_loop_mode = source.playback_loop_mode;
  stage.unit = source.unit;
  stage.physics_settings = source.physics_settings;
  stage.simulation_frame_start = source.simulation_frame_start;
  stage.simulation_frame_end = source.simulation_frame_end;
  stage.grease_pencil_settings = source.grease_pencil_settings;
  stage.hydra = source.hydra;
  BKE_scene_copy_data_eevee(&stage, &source);
  /* Byte copies, as for the settings above: the seal compares stored bytes, and the BKE copies
   * reproduce only the fields they name (never a string's bytes after its terminator), so a stage
   * seeded through them differed from the Scene it copies before any edit. The view's curve
   * mapping is the one owned pointer. */
  BKE_color_managed_view_settings_free(&stage.view_settings);
  std::memcpy(&stage.view_settings, &source.view_settings, sizeof(stage.view_settings));
  stage.view_settings.curve_mapping = source.view_settings.curve_mapping ?
                                          BKE_curvemapping_copy(source.view_settings.curve_mapping) :
                                          nullptr;
  std::memcpy(&stage.display_settings, &source.display_settings, sizeof(stage.display_settings));
  std::memcpy(&stage.sequencer_colorspace_settings, &source.sequencer_colorspace_settings,
              sizeof(stage.sequencer_colorspace_settings));
  if (stage.id.system_properties) {
    IDP_FreeProperty(stage.id.system_properties);
  }
  stage.id.system_properties = source.id.system_properties ?
                                   IDP_CopyProperty(source.id.system_properties) : nullptr;
  if (copy_custom_properties && source.id.properties) {
    IDP_MergeGroup(IDP_EnsureProperties(&stage.id), source.id.properties, false);
  }
  Py_RETURN_NONE;
}

/** Sequence items as live IDs; false with a Python error set. */
static bool ids_from_sequence(PyObject *py_sequence, const char *message, Vector<ID *> &r_ids)
{
  PyObject *sequence = PySequence_Fast(py_sequence, message);
  if (!sequence) {
    return false;
  }
  const Py_ssize_t size = PySequence_Fast_GET_SIZE(sequence);
  if (size > max_ids) {
    Py_DECREF(sequence);
    PyErr_SetString(PyExc_ValueError, "Too many IDs in one call");
    return false;
  }
  for (Py_ssize_t i = 0; i < size; i++) {
    ID *id;
    if (!id_from_python(PySequence_Fast_GET_ITEM(sequence, i), &id)) {
      Py_DECREF(sequence);
      return false;
    }
    r_ids.append(id);
  }
  Py_DECREF(sequence);
  return true;
}

static PyObject *id_list(const Span<ID *> ids)
{
  PyObject *result = PyList_New(ids.size());
  if (result == nullptr) {
    return nullptr;
  }
  for (const int64_t i : ids.index_range()) {
    PyObject *item = pyrna_id_CreatePyObject(ids[i]);
    if (item == nullptr) {
      Py_DECREF(result);
      return nullptr;
    }
    PyList_SET_ITEM(result, i, item);
  }
  return result;
}

static void journal_free(PyObject *capsule)
{
  MEM_delete(static_cast<Vector<AngeloStageRelinkSlot> *>(
      PyCapsule_GetPointer(capsule, journal_capsule)));
}

PyObject *BPY_angelo_stage_relink(PyObject * /*self*/, PyObject *args)
{
  if (!allowed()) {
    return nullptr;
  }
  PyObject *py_ids, *py_pairs;
  if (!PyArg_ParseTuple(args, "OO:relink", &py_ids, &py_pairs)) {
    return nullptr;
  }
  Vector<ID *> ids;
  if (!ids_from_sequence(py_ids, "Expected the stage's own IDs", ids)) {
    return nullptr;
  }
  PyObject *pairs_sequence = PySequence_Fast(py_pairs, "Expected (old, new) ID pairs");
  if (!pairs_sequence) {
    return nullptr;
  }
  Vector<std::pair<ID *, ID *>> pairs;
  const Py_ssize_t size = PySequence_Fast_GET_SIZE(pairs_sequence);
  if (size > max_ids) {
    Py_DECREF(pairs_sequence);
    PyErr_SetString(PyExc_ValueError, "Too many relink pairs in one call");
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < size; i++) {
    Vector<ID *> pair;
    PyObject *item = PySequence_Fast_GET_ITEM(pairs_sequence, i);
    if (!ids_from_sequence(item, "Expected an (old, new) ID pair", pair) || pair.size() != 2) {
      Py_DECREF(pairs_sequence);
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_ValueError, "Expected an (old, new) ID pair");
      }
      return nullptr;
    }
    pairs.append({pair[0], pair[1]});
  }
  Py_DECREF(pairs_sequence);
  Vector<ID *> outside;
  Vector<AngeloStageRelinkSlot> *journal = MEM_new<Vector<AngeloStageRelinkSlot>>(__func__);
  std::string error;
  if (!BKE_angelo_stage_relink(*G_MAIN, ids, pairs, outside, *journal, error)) {
    MEM_delete(journal);
    PyErr_SetString(PyExc_ValueError, error.c_str());
    return nullptr;
  }
  PyObject *capsule = PyCapsule_New(journal, journal_capsule, journal_free);
  if (!capsule) {
    MEM_delete(journal);
    return nullptr;
  }
  return Py_BuildValue("(NN)", id_list(outside), capsule);
}

PyObject *BPY_angelo_stage_unrelink(PyObject * /*self*/, PyObject *capsule)
{
  if (!allowed()) {
    return nullptr;
  }
  auto *journal = static_cast<Vector<AngeloStageRelinkSlot> *>(
      PyCapsule_GetPointer(capsule, journal_capsule));
  if (!journal) {
    return nullptr;
  }
  int skipped = 0;
  const int restored = BKE_angelo_stage_unrelink(*G_MAIN, *journal, skipped);
  journal->clear(); /* A journal replays once. */
  return Py_BuildValue("(ii)", restored, skipped);
}

PyObject *BPY_angelo_stage_links(PyObject * /*self*/, PyObject *py_ids)
{
  if (!allowed()) {
    return nullptr;
  }
  Vector<ID *> ids;
  if (!ids_from_sequence(py_ids, "Expected IDs", ids)) {
    return nullptr;
  }
  PyObject *result = PyList_New(0);
  bool failed = false;
  std::string error;
  const bool walked = BKE_angelo_stage_links(
      *G_MAIN,
      ids,
      [&](ID *owner, ID *holder, ID *target, const int flags) {
        if (failed) {
          return;
        }
        PyObject *row = Py_BuildValue("(NNNi)",
                                      pyrna_id_CreatePyObject(owner),
                                      pyrna_id_CreatePyObject(holder),
                                      pyrna_id_CreatePyObject(target),
                                      flags);
        failed = row == nullptr || PyList_Append(result, row) != 0;
        Py_XDECREF(row);
      },
      error);
  if (!walked) {
    PyErr_SetString(PyExc_ValueError, error.c_str());
  }
  if (failed || !walked) {
    Py_DECREF(result);
    return nullptr;
  }
  return result;
}

static const char *id_type_name(const short idcode)
{
  const char *name = nullptr;
  if (RNA_enum_identifier(rna_enum_id_type_items, int(idcode), &name) && name != nullptr) {
    return name;
  }
  return "UNKNOWN";
}

PyObject *BPY_angelo_stage_persisted_link_counts(PyObject * /*self*/, PyObject *args)
{
  if (!allowed()) {
    return nullptr;
  }
  PyObject *py_root, *py_ids;
  if (!PyArg_ParseTuple(args, "OO:persisted_link_counts", &py_root, &py_ids)) {
    return nullptr;
  }
  ID *root = nullptr;
  if (!id_from_python(py_root, &root)) {
    return nullptr;
  }
  Vector<ID *> ids;
  if (!ids_from_sequence(py_ids, "Expected owned stage IDs", ids)) {
    return nullptr;
  }
  if (BPY_angelo_stage_is_detached(root)) {
    PyErr_SetString(PyExc_ValueError, "stage root is detached from Main");
    return nullptr;
  }
  for (const ID *id : ids) {
    if (BPY_angelo_stage_is_detached(id)) {
      PyErr_SetString(PyExc_ValueError, "an ID to count is detached from Main");
      return nullptr;
    }
  }
  Vector<AngeloStageLinkTotal> totals;
  Vector<AngeloStageIdLinkCount> per_id;
  std::string error;
  if (!BKE_angelo_stage_persisted_link_counts(*G_MAIN, root, ids, totals, per_id, error)) {
    PyErr_SetString(PyExc_ValueError, error.c_str());
    return nullptr;
  }
  PyObject *py_totals = PyDict_New();
  PyObject *py_per_id = PyDict_New();
  if (py_totals == nullptr || py_per_id == nullptr) {
    Py_XDECREF(py_totals);
    Py_XDECREF(py_per_id);
    return nullptr;
  }
  for (const AngeloStageLinkTotal &row : totals) {
    const std::string key = std::string(id_type_name(row.owner_type)) + ":" +
                            id_type_name(row.target_type);
    PyObject *val = PyLong_FromLongLong(static_cast<long long>(row.count));
    if (val == nullptr || PyDict_SetItemString(py_totals, key.c_str(), val) != 0) {
      Py_XDECREF(val);
      Py_DECREF(py_totals);
      Py_DECREF(py_per_id);
      return nullptr;
    }
    Py_DECREF(val);
  }
  for (const AngeloStageIdLinkCount &row : per_id) {
    PyObject *ptr_key = PyLong_FromVoidPtr(const_cast<ID *>(row.owner));
    if (ptr_key == nullptr) {
      Py_DECREF(py_totals);
      Py_DECREF(py_per_id);
      return nullptr;
    }
    PyObject *bucket = PyDict_GetItemWithError(py_per_id, ptr_key);
    if (bucket == nullptr) {
      if (PyErr_Occurred()) {
        Py_DECREF(ptr_key);
        Py_DECREF(py_totals);
        Py_DECREF(py_per_id);
        return nullptr;
      }
      PyObject *created = PyDict_New();
      if (created == nullptr || PyDict_SetItem(py_per_id, ptr_key, created) != 0) {
        Py_XDECREF(created);
        Py_DECREF(ptr_key);
        Py_DECREF(py_totals);
        Py_DECREF(py_per_id);
        return nullptr;
      }
      bucket = created;
      Py_DECREF(created);
    }
    Py_DECREF(ptr_key);
    PyObject *val = PyLong_FromLongLong(static_cast<long long>(row.count));
    if (val == nullptr || PyDict_SetItemString(bucket, id_type_name(row.target_type), val) != 0) {
      Py_XDECREF(val);
      Py_DECREF(py_totals);
      Py_DECREF(py_per_id);
      return nullptr;
    }
    Py_DECREF(val);
  }
  return Py_BuildValue("(NN)", py_totals, py_per_id);
}

PyObject *BPY_angelo_stage_reach(PyObject * /*self*/, PyObject *args)
{
  if (!allowed()) {
    return nullptr;
  }
  PyObject *py_roots, *py_exclude;
  Py_ssize_t limit;
  int provenance = 1;
  if (!PyArg_ParseTuple(args, "OOn|p:reach", &py_roots, &py_exclude, &limit, &provenance)) {
    return nullptr;
  }
  Vector<ID *> roots, exclude;
  if (!ids_from_sequence(py_roots, "Expected IDs", roots) ||
      !ids_from_sequence(py_exclude, "Expected IDs", exclude))
  {
    return nullptr;
  }
  Vector<ID *> reached, animated;
  std::string error;
  if (!BKE_angelo_stage_reach(
          *G_MAIN, roots, exclude, limit, reached, animated, error, provenance != 0))
  {
    if (!error.empty()) {
      PyErr_SetString(PyExc_ValueError, error.c_str());
      return nullptr;
    }
    return Py_BuildValue("(ON)", Py_None, id_list(animated));
  }
  return Py_BuildValue("(NN)", id_list(reached), id_list(animated));
}

bool BPY_angelo_stage_add_link_flags(PyObject *module)
{
  const std::pair<const char *, int> flags[] = {
      {"LINK_USER", IDWALK_CB_USER},
      {"LINK_NEVER_NULL", IDWALK_CB_NEVER_NULL},
      {"LINK_NEVER_SELF", IDWALK_CB_NEVER_SELF},
      {"LINK_LOOPBACK", IDWALK_CB_LOOPBACK},
      {"LINK_EMBEDDED", IDWALK_CB_EMBEDDED},
      {"LINK_EMBEDDED_NOT_OWNING", IDWALK_CB_EMBEDDED_NOT_OWNING},
      {"LINK_INTERNAL", IDWALK_CB_INTERNAL},
      {"LINK_READFILE_IGNORE", IDWALK_CB_READFILE_IGNORE},
      {"LINK_WRITEFILE_IGNORE", IDWALK_CB_WRITEFILE_IGNORE},
      {"LINK_HASH_IGNORE", IDWALK_CB_HASH_IGNORE},
      {"LINK_DIRECT_WEAK", IDWALK_CB_DIRECT_WEAK_LINK},
      {"LINK_OVERRIDE_LIBRARY_REFERENCE", IDWALK_CB_OVERRIDE_LIBRARY_REFERENCE},
  };
  for (const std::pair<const char *, int> &flag : flags) {
    if (PyModule_AddIntConstant(module, flag.first, flag.second) != 0) {
      return false;
    }
  }
  return true;
}

static PyObject *new_id(ID *created)
{
  if (created == nullptr) {
    Py_RETURN_NONE;
  }
  return pyrna_id_CreatePyObject(created);
}

PyObject *BPY_angelo_stage_stand_in(PyObject * /*self*/, PyObject *py_like)
{
  ID *like;
  if (!allowed() || !id_from_python(py_like, &like)) {
    return nullptr;
  }
  return new_id(BKE_angelo_stage_stand_in(*G_MAIN, *like));
}

PyObject *BPY_angelo_stage_session_uid_last(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromUnsignedLong(BKE_lib_libblock_session_uid_last());
}

PyObject *BPY_angelo_stage_copy_plain(PyObject * /*self*/, PyObject *py_id)
{
  ID *id;
  if (!allowed() || !id_from_python(py_id, &id)) {
    return nullptr;
  }
  return new_id(BKE_angelo_stage_copy_plain(*G_MAIN, *id));
}

PyObject *BPY_angelo_stage_copy_isolated(PyObject * /*self*/, PyObject *py_id)
{
  ID *id;
  if (!allowed() || !id_from_python(py_id, &id)) {
    return nullptr;
  }
  /* Precondition: source ID must be owned by the current document Main (G_MAIN), never a
   * bpy.data.temp_data() temporary Main, evaluated copy, or out-of-Main datablock. Checked once
   * inside BKE_angelo_stage_copy_plain_checked without duplicating the Main scan. */
  bool in_main = false;
  ID *copy = BKE_angelo_stage_copy_plain_checked(*G_MAIN, *id, in_main);
  if (!in_main) {
    PyErr_SetString(PyExc_ValueError, "Expected an original ID in the current document Main");
    return nullptr;
  }
  PyObject *result = new_id(copy);
  if (result == nullptr && copy != nullptr) {
    /* Known limit: error rollback assumes Python/RNA wrapper construction preserves the newly
     * copied ID and G_MAIN until cleanup (rather than a custom RNA callback deleting the copied ID
     * from Main before raising). */
    BKE_id_delete(G_MAIN, copy);
  }
  return result;
}

PyObject *BPY_angelo_stage_copy_isolated_batch(PyObject * /*self*/, PyObject *args)
{
  if (!allowed()) {
    return nullptr;
  }
  PyObject *py_sources;
  Py_ssize_t count = 1;
  if (!PyArg_ParseTuple(args, "O|n:copy_isolated_batch", &py_sources, &count)) {
    return nullptr;
  }
  if (count < 0 || count > max_ids) {
    PyErr_SetString(PyExc_ValueError, "Invalid copy count");
    return nullptr;
  }
  Vector<ID *> raw_sources;
  if (!ids_from_sequence(py_sources, "Expected source IDs", raw_sources)) {
    return nullptr;
  }
  if (!raw_sources.is_empty() && count > max_ids / raw_sources.size()) {
    PyErr_SetString(PyExc_ValueError, "Too many copies requested in one batch");
    return nullptr;
  }
  Vector<const ID *> sources;
  sources.reserve(raw_sources.size());
  for (ID *id : raw_sources) {
    sources.append(id);
  }
  Vector<ID *> copies;
  bool in_main = false;
  if (!BKE_angelo_stage_copy_plain_batch(*G_MAIN, sources, count, copies, in_main)) {
    if (!in_main) {
      PyErr_SetString(PyExc_ValueError, "Expected an original ID in the current document Main");
      return nullptr;
    }
    Py_RETURN_NONE;
  }
  PyObject *result = id_list(copies);
  if (result == nullptr) {
    /* Known limit: error rollback assumes Python/RNA wrapper construction preserves the newly
     * copied IDs and G_MAIN until cleanup (rather than a custom RNA callback deleting a copied ID
     * from Main before raising). */
    for (ID *made : copies) {
      BKE_id_delete(G_MAIN, made);
    }
    return nullptr;
  }
  return result;
}

}  // namespace blender
