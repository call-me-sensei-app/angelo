/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup eduv
 *
 * UV > Select > Inspection: select the faces the UV inspection flags (doc/angelo/uv_inspect.rst).
 */

#include "BLT_translation.hh"

#include "DNA_scene_types.h"
#include "DNA_space_types.h"

#include "BKE_context.hh"
#include "BKE_layer.hh"
#include "BKE_report.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_screen.hh"
#include "ED_uv_inspect.hh"
#include "ED_uvedit.hh"

#include "bmesh.hh"

#include "uvedit_intern.hh"

namespace blender {

static const EnumPropertyItem inspect_type_items[] = {
    {geometry::UV_INSPECT_OVERLAP,
     "OVERLAP",
     0,
     "Overlapping",
     "Faces whose UVs cover part of another face"},
    {geometry::UV_INSPECT_PADDING,
     "PADDING",
     0,
     "Too Close",
     "Faces closer to another island than the padding the texture size and mip levels need"},
    {geometry::UV_INSPECT_FLIPPED, "FLIPPED", 0, "Flipped", "Faces whose UVs are mirrored"},
    {geometry::UV_INSPECT_BOUNDS,
     "BOUNDS",
     0,
     "Out of Bounds",
     "Faces of islands outside their UDIM tile, or outside 0 to 1 without UDIM tiles"},
    {0, nullptr, 0, nullptr, nullptr},
};

static wmOperatorStatus uv_inspect_select_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  const SpaceImage *sima = CTX_wm_space_image(C);
  const int mask = RNA_enum_get(op->ptr, "type");
  const bool extend = RNA_boolean_get(op->ptr, "extend");

  /* Unset sizes follow the editor's overlay, so the selection matches what it shows. */
  PropertyRNA *prop_size = RNA_struct_find_property(op->ptr, "texture_size");
  PropertyRNA *prop_mips = RNA_struct_find_property(op->ptr, "mips");
  if (!RNA_property_is_set(op->ptr, prop_size)) {
    RNA_property_int_set(op->ptr, prop_size, sima ? sima->uv_inspect.texture_size : 1024);
  }
  if (!RNA_property_is_set(op->ptr, prop_mips)) {
    RNA_property_int_set(op->ptr, prop_mips, sima ? sima->uv_inspect.mips : 4);
  }
  const int texture_size = RNA_property_int_get(op->ptr, prop_size);
  const int mips = RNA_property_int_get(op->ptr, prop_mips);

  Vector<Object *> objects = BKE_view_layer_array_from_objects_in_edit_mode_unique_data_with_uvs(
      *bmain, scene, view_layer, nullptr);

  /* The faces the editor shows, as the overlay inspects them. */
  ed::uv_inspect::Settings settings;
  settings.gap = (mask & geometry::UV_INSPECT_PADDING) ? geometry::uv_inspect_gap(texture_size, mips) : 0.0f;
  settings.tiles = ed::uv_inspect::tiles_from_image(sima ? sima->image : nullptr);
  settings.editor_visibility = true;
  settings.uv_sync_select = (scene->toolsettings->uv_flag & UV_FLAG_SELECT_SYNC) != 0;
  const ed::uv_inspect::Result result = ed::uv_inspect::inspect_objects(objects, settings);

  int selected = 0;
  uvedit_select_faces_by_tag_multi(C, objects, extend, [&](Object &obedit, BMesh &bm) {
    const int index = objects.first_index_of(&obedit);
    const Span<uint8_t> flags = result.face_flags[index];
    if (flags.size() != bm.totface) {
      return false;
    }
    BM_mesh_elem_table_ensure(&bm, BM_FACE);
    bool any = false;
    for (const int f : flags.index_range()) {
      BMFace *efa = bm.ftable[f];
      if ((flags[f] & mask) && uvedit_face_visible_test(scene, efa)) {
        BM_elem_flag_enable(efa, BM_ELEM_TAG);
        selected++;
        any = true;
      }
    }
    return any;
  });

  BKE_reportf(op->reports, RPT_INFO, RPT_("Faces selected: %d"), selected);
  return OPERATOR_FINISHED;
}

void UV_OT_inspect_select(wmOperatorType *ot)
{
  ot->name = "Select Inspected";
  ot->description =
      "Select faces whose UVs overlap, sit closer to another island than the padding, are mirrored, or leave "
      "their tile";
  ot->idname = "UV_OT_inspect_select";
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  ot->exec = uv_inspect_select_exec;
  ot->poll = ED_operator_uvedit;

  RNA_def_enum_flag(ot->srna,
                                        "type",
                                        inspect_type_items,
                                        geometry::UV_INSPECT_OVERLAP,
                                        "Type",
                                        "Which problems to select");
  RNA_def_boolean(ot->srna,
                  "extend",
                  false,
                  "Extend",
                  "Extend selection rather than clearing the existing selection");
  RNA_def_int(ot->srna,
              "texture_size",
              1024,
              16,
              65536,
              "Texture Size",
              "Texture width in pixels the padding is measured for (the editor's overlay setting when unset)",
              64,
              16384);
  RNA_def_int(ot->srna,
              "mips",
              4,
              0,
              16,
              "Mip Levels",
              "Mip levels the padding must survive: islands closer than 2^(levels+1) texels are too close (the "
              "editor's overlay setting when unset)",
              0,
              12);
}

}  // namespace blender
