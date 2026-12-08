/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 *
 * Select Bevels (`doc/angelo/bevel_edit.rst`): select the applied chamfers and fillets, changing
 * no geometry.
 */

#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_editmesh.hh"
#include "BKE_report.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"
#include "mesh_intern.hh" /* own include */

namespace blender {

static wmOperatorStatus select_bevels_exec(bContext *C, wmOperator *op)
{
  Object *active = CTX_data_edit_object(C);
  bool only_selected;
  const Vector<Object *> objects = bevel_edit_objects(C, active, only_selected);
  int strips = 0, faces = 0;
  for (Object *ob : objects) {
    BMesh *bm = BKE_editmesh_bmesh_get_for_write(ob);
    const be::BevelFaces found = be::find_bevel_faces(bm, detect_params_from(op, only_selected, true));
    if (found.faces.is_empty()) {
      continue;
    }
    EDBM_flag_disable_all(bm, BM_ELEM_SELECT);
    for (BMFace *f : found.faces) {
      BM_face_select_set(bm, f, true);
    }
    faces += found.faces.size();
    strips += found.strips;
    EDBM_selectmode_flush(bm, BKE_editmesh_from_object(ob)->selectmode);
    EDBMUpdate_Params update{};
    EDBM_update(id_cast<Mesh *>(ob->data), &update);
    WM_event_add_notifier(C, NC_GEOM | ND_SELECT, ob->data);
  }
  if (strips == 0) {
    BKE_report(op->reports, RPT_WARNING, RPT_("No bevels found"));
    return OPERATOR_CANCELLED;
  }
  BKE_reportf(op->reports, RPT_INFO, RPT_("Bevel strips selected: %d (faces: %d)"), strips, faces);
  return OPERATOR_FINISHED;
}

void MESH_OT_select_bevels(wmOperatorType *ot)
{
  ot->name = "Select Bevels";
  ot->description =
      "Select the applied bevels (chamfers and fillets) touching the selection, or all of them "
      "when nothing is selected";
  ot->idname = "MESH_OT_select_bevels";
  ot->exec = select_bevels_exec;
  ot->poll = ED_operator_editmesh;
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO | OPTYPE_INTERNAL; /* Reached from Select > Select Bevels. */
  bevel_edit_common_props(ot);
}

}  // namespace blender
