/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 *
 * The Edit Bevels drag in Edit Mode (`doc/angelo/bevel_edit.rst`, "In Edit Mode"): the pointer's
 * distance from the bevels scales each bevel's own width, the wheel changes the segments and P
 * the profile. Every step puts the meshes back as they were and rebuilds from there.
 */

#include <algorithm>
#include <memory>
#include <optional>
#include <string>

#include <fmt/format.h>

#include "MEM_guardedalloc.h"

#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_theme_types.h"

#include "BLI_math_matrix.hh"
#include "BLI_math_vector.hh"
#include "BLI_vector.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_editmesh.hh"
#include "BKE_report.hh"

#include "RNA_access.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"
#include "ED_view3d.hh"

#include "UI_interface.hh"
#include "UI_resources.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"

namespace blender {

struct BevelEditMesh {
  Object *ob = nullptr;
  BMBackup backup;
  /** The surface at the start, read once: every step measures nothing, the confirm measures it. */
  std::unique_ptr<SurfaceBefore> before;
  /** Facts of the last apply, written on the object when the drag is confirmed. */
  std::optional<EditFacts> last;
  Vector<int> parent_vertices;
};

struct BevelEditModal {
  Vector<BevelEditMesh> meshes;
  be::DetectParams detect;
  float2 centre_px = float2(0.0f);
  float2 last_mouse = float2(0.0f);
  float initial_distance_px = 1.0f;
  /** What the drag scales: Width when it was set, else Width Scale (each bevel's own width). */
  bool scales_width = false;
  float initial_value = 1.0f;
  /** Over the bevels found: the counts and profile the wheel and P start from. */
  int measured_segments = 1;
  float measured_profile = 0.5f;
  bool profile_mode = false;
  float profile_anchor_px = 0.0f;
  float profile_at_anchor = 0.5f;
};

/** Put every mesh back as it was at the start and run the edit with the current properties. */
static void bevel_edit_modal_apply(bContext *C, wmOperator *op)
{
  BevelEditModal *data = static_cast<BevelEditModal *>(op->customdata);
  for (BevelEditMesh &mesh : data->meshes) {
    BMEditMesh *em = BKE_editmesh_from_object(mesh.ob);
    BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh.ob);
    const bool had_preview = mesh.last && mesh.last->changed();
    if (had_preview) {
      EDBM_redo_state_restore(&mesh.backup, em, bm, false);
      bm->uv_select_sync_valid = mesh.backup.bmcopy->uv_select_sync_valid;
    }
    be::RebevelParams settings = rebevel_params_from(op);
    settings.parent_vertices = mesh.parent_vertices;
    mesh.last = run_edit(bm,
                         data->detect,
                         BEVEL_EDIT_REBUILD,
                         settings,
                         false,
                         true,
                         0.523599f,
                         mesh.before.get());
    if (had_preview || mesh.last->changed()) {
      update_edit_mesh(mesh.ob);
      WM_event_add_notifier(C, NC_GEOM | ND_DATA, mesh.ob->data);
    }
  }
}

static void bevel_edit_status(bContext *C, wmOperator *op)
{
  const BevelEditModal *data = static_cast<const BevelEditModal *>(op->customdata);
  const float width = RNA_float_get(op->ptr, "width");
  const int segments = RNA_int_get(op->ptr, "segments");
  const float profile = RNA_float_get(op->ptr, "profile");
  /* One translated part per value, each whole: no word is joined into a translated sentence. */
  const std::string parts[3] = {
      width > 0.0f ?
          fmt::format(fmt::runtime(IFACE_("Width: {width}")),
                      fmt::arg("width", fmt::format("{:.4g}", width))) :
          fmt::format(fmt::runtime(IFACE_("Width: each bevel's own × {scale}")),
                      fmt::arg("scale", fmt::format("{:.3g}", RNA_float_get(op->ptr, "width_scale")))),
      segments > 0 ? fmt::format(fmt::runtime(IFACE_("Segments: {segments}")),
                                 fmt::arg("segments", segments)) :
                     std::string(IFACE_("Segments: each bevel's own")),
      profile >= 0.0f ? fmt::format(fmt::runtime(IFACE_("Profile: {profile}")),
                                    fmt::arg("profile", fmt::format("{:.2f}", profile))) :
                        std::string(IFACE_("Profile: each bevel's own")),
  };
  const std::string text = parts[0] + "    " + parts[1] + "    " + parts[2];
  ED_area_status_text(CTX_wm_area(C), text.c_str());
  WorkspaceStatus status(C);
  status.item(IFACE_("Confirm"), ICON_MOUSE_LMB);
  status.item(IFACE_("Cancel"), ICON_MOUSE_RMB);
  status.item(IFACE_("Segments"), ICON_MOUSE_MMB_SCROLL);
  status.item_bool(IFACE_("Profile"), data->profile_mode, ICON_EVENT_P);
}

static void bevel_edit_modal_exit(bContext *C, wmOperator *op, const bool cancel)
{
  BevelEditModal *data = static_cast<BevelEditModal *>(op->customdata);
  for (BevelEditMesh &mesh : data->meshes) {
    if (cancel && mesh.last && mesh.last->changed()) {
      BMEditMesh *em = BKE_editmesh_from_object(mesh.ob);
      BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh.ob);
      EDBM_redo_state_restore_and_free(&mesh.backup, em, bm, true);
      update_edit_mesh(mesh.ob);
    }
    else {
      EDBM_redo_state_free(&mesh.backup);
    }
  }
  ED_area_status_text(CTX_wm_area(C), nullptr);
  ED_workspace_status_text(C, nullptr);
  MEM_delete(data);
  op->customdata = nullptr;
  ED_region_tag_redraw(CTX_wm_region(C));
}

void bevel_edit_modal_cancel(bContext *C, wmOperator *op)
{
  bevel_edit_modal_exit(C, op, true);
}

/** What the bevels of `ob` measure (on a copy): their faces' centre in region pixels (summed into
 * `centre_px` with `count`), and their segment counts and profiles. */
static void measure_for_drag(Object *ob,
                             const be::DetectParams &detect,
                             ARegion *region,
                             RegionView3D *rv3d,
                             float2 &centre_px,
                             int &count,
                             Vector<int> &segments,
                             Vector<float> &profiles)
{
  BMesh *bm = BKE_editmesh_bmesh_get_for_write(ob);
  BMesh *copy = BM_mesh_copy(bm);
  BM_mesh_normals_update(copy);
  const be::Detection found = be::detect(copy, detect);
  const float4x4 project = ED_view3d_ob_project_mat_get(rv3d, ob);
  for (const be::Strip &strip : found.strips) {
    for (BMFace *f : strip.faces) {
      float c[3];
      BM_face_calc_center_median(f, c);
      centre_px += ED_view3d_project_float_v2_m4(region, c, project);
      count++;
    }
  }
  const be::UnbevelResult measured = be::unbevel(copy, found, {});
  for (const be::Strip &strip : measured.measured) {
    segments.append(std::max(strip.segments, 1));
    if (strip.profile >= 0.0f) {
      profiles.append(strip.profile);
    }
  }
  BM_mesh_free(copy);
}

wmOperatorStatus bevel_edit_invoke(bContext *C, wmOperator *op, const wmEvent *event)
{
  Object *active = CTX_data_active_object(C);
  ARegion *region = CTX_wm_region(C);
  RegionView3D *rv3d = CTX_wm_region_view3d(C);
  if (active->mode != OB_MODE_EDIT || RNA_enum_get(op->ptr, "action") != BEVEL_EDIT_REBUILD ||
      rv3d == nullptr)
  {
    return bevel_edit_exec(C, op);
  }
  if (RNA_float_get(op->ptr, "width") <= 0.0f && RNA_float_get(op->ptr, "width_scale") <= 0.0f) {
    return bevel_edit_exec(C, op); /* Reports the same refusal as the redo panel and scripts. */
  }
  /* Use the same scope and preflight as exec before preparing any preview. */
  bool only_selected;
  const Vector<Object *> objects = bevel_edit_objects(C, active, only_selected);
  if (!bevel_edit_preflight(op, objects, BEVEL_EDIT_REBUILD)) {
    return OPERATOR_CANCELLED;
  }
  const be::DetectParams detect = detect_params_from(op, only_selected, true);
  float2 centre_px(0.0f);
  int count = 0;
  Vector<int> segments;
  Vector<float> profiles;
  for (Object *ob : objects) {
    measure_for_drag(ob, detect, region, rv3d, centre_px, count, segments, profiles);
  }
  if (count == 0) {
    BKE_report(op->reports, RPT_WARNING, RPT_("No bevels found"));
    return OPERATOR_CANCELLED;
  }
  std::sort(segments.begin(), segments.end());
  std::sort(profiles.begin(), profiles.end());

  BevelEditModal *data = MEM_new<BevelEditModal>(__func__);
  data->detect = detect;
  for (Object *ob : objects) {
    BMesh *bm = BKE_editmesh_bmesh_get_for_write(ob);
    BevelEditMesh mesh;
    mesh.ob = ob;
    mesh.parent_vertices = bevel_edit_parent_vertices(*CTX_data_main(C), *ob);
    mesh.backup = EDBM_redo_state_store(bm);
    mesh.backup.bmcopy->uv_select_sync_valid = bm->uv_select_sync_valid;
    mesh.before = std::make_unique<SurfaceBefore>(bm);
    data->meshes.append(std::move(mesh));
  }
  data->centre_px = centre_px / float(count);
  data->last_mouse = float2(event->mval[0], event->mval[1]);
  data->initial_distance_px = std::max(
      math::distance(data->centre_px, data->last_mouse), 8.0f * UI_SCALE_FAC);
  data->scales_width = RNA_float_get(op->ptr, "width") > 0.0f;
  data->initial_value = RNA_float_get(op->ptr, data->scales_width ? "width" : "width_scale");
  data->measured_segments = segments.is_empty() ? 1 : segments[segments.size() / 2];
  data->measured_profile = profiles.is_empty() ? 0.5f : profiles[profiles.size() / 2];
  op->customdata = data;

  bevel_edit_status(C, op);
  WM_event_add_modal_handler(C, op);
  return OPERATOR_RUNNING_MODAL;
}

/** The meshes as the last step left them: measured against where they started, and kept. */
static bool bevel_edit_confirm(bContext *C, wmOperator *op)
{
  BevelEditModal *data = static_cast<BevelEditModal *>(op->customdata);
  bool changed = false;
  for (BevelEditMesh &mesh : data->meshes) {
    if (mesh.last) {
      if (mesh.last->changed()) {
        BMesh *bm = BKE_editmesh_bmesh_get_for_write(mesh.ob);
        mesh.last->deviation_of_size = mesh.before->max_deviation_of_size(bm);
        changed = true;
      }
      store_facts(*mesh.ob, *mesh.last);
      report_facts(op->reports, *mesh.last, data->meshes.size() > 1 ? mesh.ob->id.name + 2 : nullptr);
    }
  }
  return changed;
}

wmOperatorStatus bevel_edit_modal(bContext *C, wmOperator *op, const wmEvent *event)
{
  BevelEditModal *data = static_cast<BevelEditModal *>(op->customdata);
  const float2 mouse(event->mval[0], event->mval[1]);
  bool changed = false;
  switch (event->type) {
    case MOUSEMOVE: {
      if (mouse == data->last_mouse) {
        break;
      }
      const float2 previous_mouse = data->last_mouse;
      data->last_mouse = mouse;
      if (data->profile_mode) {
        if (mouse.y == previous_mouse.y) {
          break;
        }
        /* Up rounds out towards a square, down flattens towards a chamfer. */
        const float delta = (mouse.y - data->profile_anchor_px) / (200.0f * UI_SCALE_FAC);
        RNA_float_set(op->ptr, "profile", std::clamp(data->profile_at_anchor + delta, 0.0f, 1.0f));
      }
      else {
        const float ratio = math::distance(data->centre_px, mouse) / data->initial_distance_px;
        RNA_float_set(op->ptr, data->scales_width ? "width" : "width_scale", data->initial_value * ratio);
      }
      changed = true;
      break;
    }
    case WHEELUPMOUSE:
    case EVT_PADPLUSKEY:
    case EVT_EQUALKEY:
    case WHEELDOWNMOUSE:
    case EVT_PADMINUS:
    case EVT_MINUSKEY:
      if (event->val == KM_PRESS) {
        /* From each bevel's own (0), the first step is from the count most bevels have. */
        const int current = RNA_int_get(op->ptr, "segments");
        const int from = current > 0 ? current : data->measured_segments;
        const bool more = ELEM(event->type, WHEELUPMOUSE, EVT_PADPLUSKEY, EVT_EQUALKEY);
        RNA_int_set(op->ptr, "segments", more ? from + 1 : std::max(from - 1, 1));
        changed = true;
      }
      break;
    case EVT_PKEY:
      if (event->val == KM_PRESS) {
        data->profile_mode = !data->profile_mode;
        data->last_mouse = mouse;
        data->profile_anchor_px = mouse.y;
        const float profile = RNA_float_get(op->ptr, "profile");
        data->profile_at_anchor = profile < 0.0f ? data->measured_profile : profile;
        bevel_edit_status(C, op);
      }
      break;
    case LEFTMOUSE:
    case EVT_RETKEY:
    case EVT_PADENTER:
      if (event->val == KM_PRESS) {
        const bool kept = bevel_edit_confirm(C, op);
        bevel_edit_modal_exit(C, op, false);
        return kept ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
      }
      break;
    case RIGHTMOUSE:
    case EVT_ESCKEY:
      if (event->val == KM_PRESS) {
        bevel_edit_modal_cancel(C, op);
        return OPERATOR_CANCELLED;
      }
      break;
    default:
      break;
  }
  if (changed) {
    bevel_edit_modal_apply(C, op);
    bevel_edit_status(C, op);
  }
  return OPERATOR_RUNNING_MODAL;
}

}  // namespace blender
