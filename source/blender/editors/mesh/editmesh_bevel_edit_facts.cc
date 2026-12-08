/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 *
 * The facts an Edit Bevels edit writes for the agent (`_angelo_bevel_edit` on the object) and
 * reports to the person (`doc/angelo/bevel_edit.rst`).
 */

#include "DNA_object_types.h"

#include "BLT_translation.hh"

#include "BKE_idprop.hh"
#include "BKE_report.hh"

#include "DEG_depsgraph.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Facts for the agent
 * \{ */

void store_facts(Object &ob, const EditFacts &facts, const bool tag_for_undo)
{
  namespace idprop = bke::idprop;
  const be::UnbevelResult &u = facts.rebevel.unbevel;
  auto group = idprop::create_group("_angelo_bevel_edit");
  IDProperty *g = group.get();
  auto add = [&](std::unique_ptr<IDProperty, bke::idprop::IDPropertyDeleter> prop) {
    IDP_AddToGroup(g, prop.release());
  };
  add(idprop::create("action",
                     facts.action == BEVEL_EDIT_REMOVE  ? "REMOVE" :
                     facts.action == BEVEL_EDIT_MEASURE ? "MEASURE" :
                     facts.action == BEVEL_EDIT_SOFTEN  ? "SOFTEN" :
                                                          "REBUILD"));
  add(idprop::create("strips", int32_t(u.strips)));
  add(idprop::create("softened_edges", int32_t(facts.softened_edges)));
  add(idprop::create("groups", int32_t(u.groups)));
  add(idprop::create("groups_refused", int32_t(u.groups_refused)));
  /* Why: too few faces to meet at, parallel faces, too far away, or faces that disagree. */
  add(idprop::create("refused_few_supports", int32_t(u.refused_by[int(be::Refusal::FewSupports)])));
  add(idprop::create("refused_parallel", int32_t(u.refused_by[int(be::Refusal::Parallel)])));
  add(idprop::create("refused_too_far", int32_t(u.refused_by[int(be::Refusal::TooFar)])));
  add(idprop::create("refused_planes_disagree", int32_t(u.refused_by[int(be::Refusal::PlanesDisagree)])));
  add(idprop::create("refused_rebuild_settings", int32_t(u.refused_by[int(be::Refusal::RebuildSettings)])));
  add(idprop::create("refused_vertex_parent", int32_t(u.refused_by[int(be::Refusal::VertexParent)])));
  add(idprop::create("refused_not_reproduced", int32_t(u.refused_by[int(be::Refusal::NotReproduced)])));
  add(idprop::create("sharp_edges", int32_t(u.restored_edges)));
  add(idprop::create("groups_hidden", int32_t(facts.groups_hidden)));
  add(idprop::create("faces_before", int32_t(u.faces_before)));
  add(idprop::create("faces_after", int32_t(u.faces_after)));
  add(idprop::create("faces_made", int32_t(facts.rebevel.faces_made)));
  add(idprop::create("non_manifold_before", int32_t(u.non_manifold_before)));
  add(idprop::create("non_manifold_after", int32_t(u.non_manifold_after)));
  add(idprop::create("max_plane_error", u.max_plane_error));
  add(idprop::create("max_move", u.max_move));
  add(idprop::create("measured_width", facts.mean_width));
  add(idprop::create("measured_width_min", facts.width_min));
  add(idprop::create("measured_width_max", facts.width_max));
  add(idprop::create("measured_segments", int32_t(facts.segments)));
  add(idprop::create("measured_segments_min", int32_t(facts.segments_min)));
  add(idprop::create("measured_segments_max", int32_t(facts.segments_max)));
  add(idprop::create("measured_profile", facts.profile));
  add(idprop::create("measured_profile_min", facts.profile_min));
  add(idprop::create("measured_profile_max", facts.profile_max));
  add(idprop::create("deviation_max_of_size", facts.deviation_of_size));
  add(idprop::create("size", facts.size));
  if (facts.action == BEVEL_EDIT_REBUILD && facts.changed()) {
    /* What the rebuilt bevels were made with; measured_* stay what the bevels measured before. */
    add(idprop::create("rebuilt_segments_min", int32_t(facts.rebevel.segments_min)));
    add(idprop::create("rebuilt_segments_max", int32_t(facts.rebevel.segments_max)));
    add(idprop::create("rebuilt_profile_min", facts.rebevel.profile_min));
    add(idprop::create("rebuilt_profile_max", facts.rebevel.profile_max));
  }
  add(idprop::create("milliseconds", facts.milliseconds));
  IDP_ReplaceInGroup(IDP_EnsureProperties(&ob.id), group.release());
  if (tag_for_undo && facts.changed()) {
    /* Mesh Undo records the BMesh. Include the committed Object receipt in its memfile step. */
    DEG_id_tag_update(&ob.id, ID_RECALC_SYNC_TO_EVAL);
  }
}

void report_facts(ReportList *reports, const EditFacts &facts, const char *object_name)
{
  if (object_name != nullptr) {
    BKE_reportf(reports,
                RPT_INFO,
                facts.changed() ? RPT_("Edit Bevels changed %s") : RPT_("Edit Bevels checked %s"),
                object_name);
  }
  const be::UnbevelResult &u = facts.rebevel.unbevel;
  if (facts.action == BEVEL_EDIT_SOFTEN) {
    const int protected_edges = u.refused_by[int(be::Refusal::VertexParent)];
    if (protected_edges > 0) {
      BKE_report(reports, RPT_WARNING, RPT_("Bevels left as they were to preserve vertex parents"));
    }
    if (facts.softened_edges == 0 && protected_edges == 0) {
      BKE_report(reports, RPT_WARNING, RPT_("No sharp edges without a bevel to soften"));
    }
    else if (facts.softened_edges > 0) {
      BKE_reportf(reports, RPT_INFO, RPT_("Sharp edges softened: %d"), facts.softened_edges);
    }
    return;
  }
  if (u.strips == 0 && u.groups_refused == 0) {
    BKE_report(reports, RPT_WARNING, RPT_("No bevels found"));
    return;
  }
  if (facts.action == BEVEL_EDIT_MEASURE) {
    BKE_reportf(reports, RPT_INFO, RPT_("Bevel strips found: %d"), u.strips);
    return;
  }
  if (u.strips > 0 && facts.action == BEVEL_EDIT_REMOVE) {
    BKE_reportf(reports,
                RPT_INFO,
                RPT_("Bevel strips removed: %d (faces: %d before, %d after)"),
                u.strips,
                u.faces_before,
                u.faces_after);
  }
  else if (facts.action == BEVEL_EDIT_REBUILD && facts.changed()) {
    BKE_reportf(reports,
                RPT_INFO,
                RPT_("Bevel strips rebuilt: %d (faces: %d before, %d after)"),
                u.strips,
                u.faces_before,
                u.faces_after);
  }
  else if (u.strips > 0) {
    BKE_report(reports, RPT_WARNING, RPT_("Rebuild produced no bevel faces"));
  }
  const int settings = u.refused_by[int(be::Refusal::RebuildSettings)];
  const int parents = u.refused_by[int(be::Refusal::VertexParent)];
  const int unreproduced = u.refused_by[int(be::Refusal::NotReproduced)];
  if (u.groups_refused > settings + parents + unreproduced) {
    BKE_reportf(reports,
                RPT_WARNING,
                RPT_("Bevels left as they were, because their faces do not meet at a clear edge: %d"),
                u.groups_refused - settings - parents - unreproduced);
  }
  if (unreproduced > 0) {
    BKE_report(reports,
               RPT_WARNING,
               RPT_("Some bevels can't be rebuilt exactly as they are, so they were left unchanged. "
                    "Remove them and bevel the edges again."));
  }
  if (parents > 0) {
    BKE_report(reports, RPT_WARNING, RPT_("Bevels left as they were to preserve vertex parents"));
  }
  if (settings > 0) {
    BKE_report(reports,
               RPT_WARNING,
               RPT_("Some bevels need a shared segment count or profile. Choose Segments or Shape "
                    "to rebuild them."));
  }
}

/** \} */

}  // namespace blender
