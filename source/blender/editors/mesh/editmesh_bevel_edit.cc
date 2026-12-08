/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 *
 * Edit Bevels (`doc/angelo/bevel_edit.rst`): find applied chamfers and fillets, remove them back
 * to sharp edges, or rebuild them at another width, segment count or profile. The geometry work
 * is `bmesh/tools/bmesh_bevel_edit`; this file is the operator and its properties. One edit and
 * its facts: `editmesh_bevel_edit_run.cc`; the Edit Mode drag: `editmesh_bevel_edit_modal.cc`;
 * Select Bevels: `editmesh_bevel_edit_select.cc`.
 */

#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BLI_listbase_iterator.hh"
#include "BLI_math_constants.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_customdata.hh"
#include "BKE_editmesh.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_mesh.hh"
#include "BKE_object.hh"
#include "BKE_report.hh"

#include "DEG_depsgraph.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"
#include "mesh_intern.hh" /* own include */

namespace blender {

static const EnumPropertyItem bevel_edit_action_items[] = {
    {BEVEL_EDIT_REBUILD,
     "REBUILD",
     0,
     "Rebuild",
     "Build the bevels again with a new width, segment count or profile"},
    {BEVEL_EDIT_REMOVE, "REMOVE", 0, "Remove", "Collapse the bevels back to sharp edges"},
    {BEVEL_EDIT_SOFTEN,
     "SOFTEN",
     0,
     "Soften",
     "Bevel the sharp edges that have no bevel yet (Angle), with the width, segments and profile given"},
    {BEVEL_EDIT_MEASURE,
     "MEASURE",
     0,
     "Measure",
     "Measure the bevels on a copy and record the results on the object"},
    {0, nullptr, 0, nullptr, nullptr},
};

static bool mesh_has_selection(const BMesh *bm)
{
  return bm->totvertsel > 0 || bm->totedgesel > 0 || bm->totfacesel > 0;
}

be::DetectParams detect_params_from(wmOperator *op, const bool only_selected, const bool skip_hidden)
{
  be::DetectParams params;
  params.max_width = RNA_float_get(op->ptr, "max_width");
  params.support_ratio = RNA_float_get(op->ptr, "support_ratio");
  params.pair_triangles = true;
  params.only_selected = only_selected;
  params.skip_hidden = skip_hidden;
  return params;
}

be::RebevelParams rebevel_params_from(wmOperator *op)
{
  be::RebevelParams params;
  params.width = RNA_float_get(op->ptr, "width");
  params.width_scale = RNA_float_get(op->ptr, "width_scale");
  params.segments = RNA_int_get(op->ptr, "segments");
  params.profile = RNA_float_get(op->ptr, "profile");
  params.clamp_overlap = RNA_boolean_get(op->ptr, "clamp_overlap");
  params.harden_normals = RNA_boolean_get(op->ptr, "harden_normals");
  return params;
}

/* -------------------------------------------------------------------- */
/** \name Edit Bevels (exec, Edit Mode and Object Mode)
 * \{ */

static bool mesh_is_read_only(Object *ob)
{
  return BKE_object_obdata_is_libdata(ob) || ID_IS_OVERRIDE_LIBRARY(ob->data);
}

static bool bevel_edit_poll(bContext *C)
{
  Object *ob = CTX_data_active_object(C);
  if (ob == nullptr || ob->type != OB_MESH || !ID_IS_EDITABLE(ob)) {
    return false;
  }
  /* Linked or overridden mesh data: a change would be lost on reload. */
  if (mesh_is_read_only(ob)) {
    CTX_wm_operator_poll_msg_set(C, "A linked mesh cannot be changed");
    return false;
  }
  if (ob->mode == OB_MODE_EDIT) {
    return ED_operator_editmesh(C);
  }
  if (ob->mode != OB_MODE_OBJECT) {
    CTX_wm_operator_poll_msg_set(C, "Edit Bevels works in Object Mode and Edit Mode");
    return false;
  }
  return true;
}

void update_edit_mesh(Object *ob)
{
  EDBMUpdate_Params params{};
  params.calc_looptris = true;
  params.calc_normals = true;
  params.is_destructive = true;
  EDBM_update(id_cast<Mesh *>(ob->data), &params);
}

/** Every mesh in Edit Mode (the active first), as Blender's own Edit Mode tools edit them. */
Vector<Object *> bevel_edit_objects(bContext *C, Object *active, bool &r_only_selected)
{
  Vector<Object *> objects = {active};
  for (Object *ob : BKE_view_layer_array_from_objects_in_edit_mode_unique_data(
           *CTX_data_main(C), CTX_data_scene(C), CTX_data_view_layer(C), CTX_wm_view3d(C)))
  {
    if (ob->data != active->data) { /* One edit per mesh, however many objects share it. */
      objects.append(ob);
    }
  }
  Vector<Object *> selected;
  for (Object *ob : objects) {
    if (mesh_has_selection(BKE_editmesh_bmesh_get(ob))) {
      selected.append(ob);
    }
  }
  r_only_selected = !selected.is_empty();
  return r_only_selected ? std::move(selected) : std::move(objects);
}

/**
 * Whether `ob`'s shape keys keep it from being changed. A rebuilt or removed bevel's vertices are
 * new or welded, and a mesh's other shapes cannot follow them (Blender gives new vertices the
 * edited shape's position in every other one), so every change but Measure is refused, in both
 * modes alike.
 */
static bool refuses_shape_keys(wmOperator *op, Object *ob, const int action)
{
  if (action == BEVEL_EDIT_MEASURE || id_cast<Mesh *>(ob->data)->key == nullptr) {
    return false;
  }
  BKE_report(op->reports,
             RPT_ERROR,
             RPT_("Edit Bevels does not change a mesh with shape keys: its other shapes would not "
                  "follow the new edges"));
  return true;
}

bool bevel_edit_preflight(wmOperator *op, Span<Object *> objects, const int action)
{
  for (Object *ob : objects) {
    if (!ID_IS_EDITABLE(ob) || mesh_is_read_only(ob)) {
      BKE_report(op->reports, RPT_ERROR, RPT_("A linked mesh cannot be changed"));
      return false;
    }
    if (refuses_shape_keys(op, ob, action)) {
      return false;
    }
    if (action != BEVEL_EDIT_MEASURE &&
        CustomData_has_layer(&BKE_editmesh_bmesh_get(ob)->ldata, CD_NORMAL))
    {
      BKE_report(op->reports,
                 RPT_WARNING,
                 RPT_("Finish the current normal edit before using Edit Bevels"));
      return false;
    }
  }
  return true;
}

Vector<int> bevel_edit_parent_vertices(const Main &bmain, const Object &mesh_user)
{
  Vector<int> indices;
  for (const Object &child : bmain.objects) {
    if (child.parent == nullptr || child.parent->data != mesh_user.data ||
        !ELEM(child.partype, PARVERT1, PARVERT3))
    {
      continue;
    }
    indices.append(child.par1);
    if (child.partype == PARVERT3) {
      indices.append(child.par2);
      indices.append(child.par3);
    }
  }
  return indices;
}

static wmOperatorStatus bevel_edit_exec_on(bContext *C, wmOperator *op, Object *ob)
{
  Main *bmain = CTX_data_main(C);
  Main *document = CTX_data_main_unoverridden(C);
  const bool live = bmain == document;
  Mesh *mesh = id_cast<Mesh *>(ob->data);
  if (!live && (!BKE_id_is_in_main(bmain, &ob->id) || !BKE_id_is_in_main(bmain, &mesh->id))) {
    return OPERATOR_CANCELLED;
  }
  be::RebevelParams settings = rebevel_params_from(op);
  const int action = RNA_enum_get(op->ptr, "action");
  const bool mark_sharp = RNA_boolean_get(op->ptr, "mark_sharp");
  if (action == BEVEL_EDIT_REBUILD && settings.width <= 0.0f && settings.width_scale <= 0.0f) {
    BKE_report(op->reports, RPT_WARNING, RPT_("Rebuild requires a positive bevel width"));
    return OPERATOR_CANCELLED;
  }
  if (ob->mode == OB_MODE_EDIT) {
    bool only_selected;
    const Vector<Object *> objects = bevel_edit_objects(C, ob, only_selected);
    if (!bevel_edit_preflight(op, objects, action)) {
      return OPERATOR_CANCELLED;
    }
    const be::DetectParams detect = detect_params_from(op, only_selected, true);
    bool changed = false;
    for (Object *obedit : objects) {
      const Vector<int> parent_vertices = bevel_edit_parent_vertices(*bmain, *obedit);
      settings.parent_vertices = parent_vertices;
      BMesh *bm = BKE_editmesh_bmesh_get_for_write(obedit);
      const EditFacts facts = run_edit(bm,
                                       detect,
                                       action,
                                       settings,
                                       mark_sharp,
                                       true,
                                       RNA_float_get(op->ptr, "angle"));
      store_facts(*obedit, facts);
      report_facts(op->reports, facts, objects.size() > 1 ? obedit->id.name + 2 : nullptr);
      if (facts.changed()) {
        update_edit_mesh(obedit);
        WM_event_add_notifier(C, NC_GEOM | ND_DATA, obedit->data);
        changed = true;
      }
    }
    return changed ? OPERATOR_FINISHED : OPERATOR_CANCELLED; /* MEASURE: no Undo step. */
  }
  if (refuses_shape_keys(op, ob, action)) {
    return OPERATOR_CANCELLED;
  }
  /* The card sends an object in a temporary Main. Read the real mesh's vertex-parent indices
   * for the same group protection, without copying or changing any of its users. */
  const Object *binding_source = live ? ob : static_cast<const Object *>(
      CTX_data_pointer_get_type(C, "bevel_edit_source", RNA_Object).data);
  const Vector<int> parent_vertices = action != BEVEL_EDIT_MEASURE && binding_source != nullptr ?
                                          bevel_edit_parent_vertices(*document, *binding_source) :
                                          Vector<int>();
  settings.parent_vertices = parent_vertices;
  BMeshCreateParams create{};
  create.use_toolflags = true;
  const BMAllocTemplate allocsize = BMALLOC_TEMPLATE_FROM_ME(mesh);
  BMesh *bm = BM_mesh_create(&allocsize, &create);
  BMeshFromMeshParams from{};
  from.calc_face_normal = true;
  from.calc_vert_normal = true;
  from.add_key_index = true; /* For remapping hooks and vertex parents on the way back. */
  BM_mesh_bm_from_me(bm, mesh, &from);
  /* The scene's select mode, as Edit Mode reads the selection: in face mode a selected face picks
   * its own bevels, not every bevel around its vertices. */
  bm->selectmode = CTX_data_scene(C)->toolsettings->selectmode;
  const bool only_selected = RNA_boolean_get(op->ptr, "only_selected") && mesh_has_selection(bm);
  const EditFacts facts = run_edit(bm,
                                   detect_params_from(
                                       op, only_selected, RNA_boolean_get(op->ptr, "skip_hidden")),
                                   action,
                                   settings,
                                   mark_sharp,
                                   false,
                                   RNA_float_get(op->ptr, "angle"));
  if (!facts.changed()) {
    BM_mesh_free(bm);
    store_facts(*ob, facts, live);
    report_facts(op->reports, facts);
    return OPERATOR_CANCELLED; /* Geometry is unchanged: no Undo step. */
  }
  BMeshToMeshParams to{};
  to.calc_object_remap = live; /* Hooks and vertex parents follow their vertices. */
  BM_mesh_bm_to_me(bmain, bm, mesh, &to);
  BM_mesh_free(bm);
  if (live) {
    DEG_id_tag_update(&mesh->id, ID_RECALC_GEOMETRY);
    WM_event_add_notifier(C, NC_GEOM | ND_DATA, mesh);
  }
  store_facts(*ob, facts, live);
  report_facts(op->reports, facts);
  return OPERATOR_FINISHED;
}

wmOperatorStatus bevel_edit_exec(bContext *C, wmOperator *op)
{
  Object *ob = CTX_data_active_object(C);
  const wmOperatorStatus status = bevel_edit_exec_on(C, op, ob);
  if (CTX_data_main(C) == CTX_data_main_unoverridden(C)) {
    WM_event_add_notifier(C, NC_OBJECT | ND_DRAW, ob);
  }
  return status;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Properties
 * \{ */

void bevel_edit_common_props(wmOperatorType *ot)
{
  PropertyRNA *prop;
  prop = RNA_def_float_distance(ot->srna,
                                "max_width",
                                0.0f,
                                0.0f,
                                1e6f,
                                "Max Width",
                                "Widest bevel to find, measured across; 0 finds any width",
                                0.0f,
                                10.0f);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  prop = RNA_def_boolean(ot->srna,
                         "only_selected",
                         false,
                         "Only Selected",
                         "In Object Mode, only the bevels touching the mesh's selection (Edit Mode always uses "
                         "the selection)");
  RNA_def_property_flag(prop, PROP_SKIP_SAVE | PROP_HIDDEN);
  prop = RNA_def_float(ot->srna,
                       "support_ratio",
                       2.0f,
                       1.0f,
                       100.0f,
                       "Support Ratio",
                       "How many times wider than the bevel's faces the faces on both sides must "
                       "reach, for it to count as a bevel",
                       1.0f,
                       10.0f);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
}

void MESH_OT_bevel_edit(wmOperatorType *ot)
{
  ot->name = "Edit Bevels";
  ot->description =
      "Remove applied bevels back to sharp edges, or build them again with another width, "
      "segment count or profile (the bevels touching the selection, or all of them)";
  ot->idname = "MESH_OT_bevel_edit";

  ot->exec = bevel_edit_exec;
  ot->invoke = bevel_edit_invoke;
  ot->modal = bevel_edit_modal;
  ot->cancel = bevel_edit_modal_cancel;
  ot->poll = bevel_edit_poll;

  /* Internal: reached from its menus (Edge > Edit Bevels), the card (Edit Bevels…) and scripts. A
   * search entry beside the card's would offer a bare run that, in Object Mode, changes nothing. */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO | OPTYPE_BLOCKING | OPTYPE_GRAB_CURSOR_XY | OPTYPE_INTERNAL;

  PropertyRNA *prop = RNA_def_enum(ot->srna,
                                   "action",
                                   bevel_edit_action_items,
                                   BEVEL_EDIT_REBUILD,
                                   "Action",
                                   "Rebuild the bevels or remove them");
  /* Angelo's own words: Blender's "Soften" means blurring and its "Measure" a ruler, and Blender's
   * catalogue answers before Angelo's in the default context. */
  RNA_def_property_translation_context(prop, "Angelo");
  RNA_def_float_distance(ot->srna,
                         "width",
                         0.0f,
                         0.0f,
                         1e6f,
                         "Width",
                         "New distance from the sharp edge to the bevel's sides, the same for every "
                         "bevel; 0 keeps each bevel's own, times Width Scale",
                         0.0f,
                         1.0f);
  RNA_def_float(ot->srna,
                "width_scale",
                1.0f,
                0.0f,
                1000.0f,
                "Width Scale",
                "When Width is 0: each bevel's own width times this, so narrow and wide bevels "
                "keep their proportions",
                0.1f,
                10.0f);
  RNA_def_int(ot->srna,
              "segments",
              0,
              0,
              1000,
              "Segments",
              "New number of faces across; 0 keeps each bevel's own",
              0,
              100);
  RNA_def_float(ot->srna,
                "profile",
                -1.0f,
                -1.0f,
                1.0f,
                "Profile",
                "New shape: 0.25 straight, 0.5 round, 1 square; -1 keeps each bevel's own",
                -1.0f,
                1.0f);
  RNA_def_boolean(ot->srna,
                  "mark_sharp",
                  true,
                  "Mark Sharp",
                  "Remove: mark the restored edges Sharp");
  RNA_def_boolean(ot->srna,
                  "clamp_overlap",
                  true,
                  "Clamp Overlap",
                  "Rebuild: keep the new bevels from overlapping each other");
  RNA_def_boolean(ot->srna,
                  "harden_normals",
                  false,
                  "Harden Normals",
                  "Rebuild: match the shading of the bevels to the faces they join");
  PropertyRNA *angle = RNA_def_float_rotation(ot->srna,
                                              "angle",
                                              0,
                                              nullptr,
                                              DEG2RADF(1.0f),
                                              DEG2RADF(180.0f),
                                              "Angle",
                                              "Soften: edges whose faces meet at more than this "
                                              "angle get a bevel",
                                              DEG2RADF(1.0f),
                                              DEG2RADF(180.0f));
  RNA_def_property_float_default(angle, DEG2RADF(30.0f));
  prop = RNA_def_boolean(ot->srna, "skip_hidden", false, "", ""); /* The card's Edit Mode scope. */
  RNA_def_property_flag(prop, PROP_SKIP_SAVE | PROP_HIDDEN);
  bevel_edit_common_props(ot);
}

/** \} */

}  // namespace blender
