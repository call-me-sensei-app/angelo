# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Docked 3D Viewport Foliage Studio sidebar (Paint, Generate, Biomes) and add-on registration."""

import bpy
from bpy.app.handlers import persistent

from . import (
    chat_destinations,
    foliage_brush,
    foliage_gen_ops,
    foliage_gen_spec,
    foliage_library,
    foliage_ops,
    foliage_points,
    foliage_spec,
    foliage_system,
    scatter_paint,
    scatter_realize,
    scatter_spec,
    scatter_system,
    scatter_wind,
)
from .studios.treegen import ops as _treegen_ops
from .studios.treegen import ui as _treegen_ui
from .ui_text import iface_, n_, rpt_

TAB_CATEGORY = n_("Foliage")
TITLE = n_("Foliage Studio")
WHY = n_("Paint multi-species foliage or turn one photo into a plant")
LABEL_START = n_("Start Painting")
LABEL_STOP = n_("Stop Painting")
LABEL_MAKE_EDITABLE = n_("Make Editable")
LABEL_BRING_BACK = n_("Bring Back")
LABEL_FREE_GEN = n_("Generate — Free (Local Cutout)")
LABEL_PAID_GEN = n_("Generate — ≈ ${cost:.2f}")
LABEL_UNKNOWN_GEN = n_("Generate — price unknown")
LABEL_ATLAS_PROVIDER = n_("Atlas: {name}")
LABEL_BUDS_PROVIDER = n_("3D Buds: {name}")


@persistent
def _clear_foliage_selection(_dummy=None):
    foliage_points.clear_all_selections()


def _draw_tool_grid(layout, settings):
    grid = layout.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
    for key, label, _tip in foliage_spec.TOOL_ITEMS:
        op = grid.operator("wm.context_set_enum", text=iface_(label), depress=(settings.tool == key), translate=False)
        op.data_path = "window_manager.angelo_foliage_studio.tool"
        op.value = key


def _draw_library_drawer(layout, system, settings):
    box = layout.box()
    head = box.row(align=True)
    head.prop(settings, "show_library",
              icon="TRIA_DOWN" if settings.show_library else "TRIA_RIGHT",
              text=iface_("My Foliage Library"), emboss=False, translate=False)
    if system is not None:
        op_save = head.operator("angelo.foliage_species_op", text=iface_("Save"), icon="FILE_TICK", translate=False)
        op_save.action = "SAVE_TO_LIBRARY"
    if not settings.show_library:
        return
    items = foliage_library.list_library_plants()
    if not items:
        box.label(text=iface_("No saved plants yet. Generate one from a photo or click Save."), translate=False)
        return
    for item in items[:12]:
        row = box.row(align=True)
        icon_id = foliage_library.thumbnail_icon_id(item.get("thumb_path", ""))
        info = f"{item['name']} ({item['tris']} tris)" if item["tris"] else item["name"]
        if icon_id:
            row.label(text=info, icon_value=icon_id, translate=False)
        else:
            row.label(text=info, icon="OUTLINER_OB_CURVES", translate=False)
        op_add = row.operator("angelo.foliage_species_op", text=iface_("Add"), icon="ADD", translate=False)
        op_add.action, op_add.value_str = "ADD_LIBRARY", item["id"]
        op_del = row.operator("angelo.foliage_species_op", text="", icon="TRASH", emboss=False)
        op_del.action, op_del.value_str = "DELETE_LIBRARY", item["id"]


def _draw_palette(layout, system, settings):
    box = layout.box()
    header = box.row(align=True)
    header.label(text=iface_("Palette"), icon="OUTLINER_OB_GREASEPENCIL", translate=False)
    if system is None:
        box.label(text=iface_("Get Started — add your first plant:"), translate=False)
        grow = box.row(align=True)
        op_p = grow.operator("angelo.foliage_studio", text=iface_("+ Photo"), icon="IMAGE_DATA", translate=False)
        op_p.tab = "GENERATE"
        grow.prop(settings, "show_library", text=iface_("+ Library"), icon="ASSET_MANAGER", toggle=True, translate=False)
        op_s = grow.operator("angelo.foliage_species_op", text=iface_("+ Selection"), icon="ADD", translate=False)
        op_s.action = "ADD_SELECTION"
        _draw_library_drawer(layout, system, settings)
        return []

    op_add = header.operator("angelo.foliage_species_op", text=iface_("+ Selection"), icon="ADD", translate=False)
    op_add.action = "ADD_SELECTION"
    op_photo = header.operator("angelo.foliage_studio", text=iface_("+ Photo"), icon="IMAGE_DATA", translate=False)
    op_photo.tab = "GENERATE"

    palette = foliage_system.read_palette(system)
    counts = scatter_paint.painted_counts(system)
    pcts = foliage_spec.mix_percentages(palette)
    active_idx = min(settings.active_species, max(0, len(palette) - 1))

    if len(palette) >= 2:
        trow = box.row(align=True)
        op_all = trow.operator("angelo.foliage_species_op", text=iface_("All"), emboss=False, translate=False)
        op_all.action = "CHECK_ALL"
        op_none = trow.operator("angelo.foliage_species_op", text=iface_("None"), emboss=False, translate=False)
        op_none.action = "UNCHECK_ALL"

    lib_thumbs = {it["name"]: it.get("thumb_path", "") for it in foliage_library.list_library_plants()}
    for i, sp in enumerate(palette):
        row = box.row(align=True)
        enabled = bool(sp.get("enabled", True))
        op_chk = row.operator("angelo.foliage_species_op", text="",
                              icon="CHECKBOX_HLT" if enabled else "CHECKBOX_DEHLT", emboss=False)
        op_chk.action, op_chk.index = "TOGGLE_ENABLE", i
        cnt = counts.get(sp["name"], 0)
        label = f"{sp['name']} ({cnt})" if cnt else sp["name"]
        icon_id = foliage_library.thumbnail_icon_id(lib_thumbs.get(sp["name"], ""))
        if icon_id:
            op_sel = row.operator("angelo.foliage_species_op", text=label, icon_value=icon_id,
                                  depress=(i == active_idx), translate=False)
        else:
            op_sel = row.operator("angelo.foliage_species_op", text=label, depress=(i == active_idx), translate=False)
        op_sel.action, op_sel.index = "SELECT", i
        op_solo = row.operator("angelo.foliage_species_op", text="", icon="SOLO_ON", emboss=False)
        op_solo.action, op_solo.index = "SOLO", i
        if len(palette) > 1:
            op_rm = row.operator("angelo.foliage_species_op", text="", icon="X", emboss=False)
            op_rm.action, op_rm.index = "REMOVE", i

    checked = [i for i, sp in enumerate(palette) if sp.get("enabled", True)]
    if len(checked) >= 2:
        mix_box = box.box()
        mix_box.label(text=iface_("Mix Share"), translate=False)
        for i in checked:
            if i < foliage_spec.MAX_SPECIES:
                mrow = mix_box.row(align=True)
                mrow.prop(settings, f"mix_{i}", text=f"{palette[i]['name']} ({pcts.get(i, 0)}%)",
                          slider=True, translate=False)
    _draw_library_drawer(layout, system, settings)
    return palette


def _draw_brush_controls(layout, system, settings):
    box = layout.box()
    box.label(text=iface_("Brush"), icon="BRUSH_DATA", translate=False)
    if settings.tool == "SINGLE":
        box.label(text=iface_("Click to stamp; drag left/right for yaw, up/down for scale."), translate=False)
        box.label(text=iface_("Alt+Wheel rotates, Shift+Wheel scales, Tab switches species."), translate=False)
        return
    if settings.tool == "SELECT":
        if system is not None:
            sel_n = len(foliage_system.selected_indices(system))
            box.label(text=iface_("{count} selected (G move · R rotate · S scale · X delete)", count=sel_n),
                      translate=False)
            srow = box.row(align=True)
            for act, lbl, ic in (("SELECT_ALL", n_("All"), "SELECT_EXTEND"),
                                 ("SNAP_SELECTED", n_("Snap"), "SNAP_ON"),
                                 ("DELETE_SELECTED", n_("Delete"), "TRASH"),
                                 ("CLEAR_SELECTION", n_("Clear"), "X")):
                op = srow.operator("angelo.foliage_edit_op", text=iface_(lbl), icon=ic, translate=False)
                op.action = act
        return
    col = box.column(align=True)
    col.use_property_split = True
    if settings.tool in {"PAINT", "ERASE", "REAPPLY"}:
        row = col.row(align=True)
        if settings.use_world_radius:
            row.prop(settings, "radius_m", text=iface_("Size (m)"), translate=False)
        else:
            row.prop(settings, "radius_px", text=iface_("Size (px)"), translate=False)
        row.prop(settings, "use_world_radius", text="", icon="WORLD")
    if settings.tool in {"PAINT", "FILL"}:
        col.prop(settings, "density")
        col.prop(settings, "use_brush_density")
        col.prop(settings, "strength", slider=True)
        if settings.tool == "PAINT":
            col.prop(settings, "hardness", slider=True)
        col.prop(settings, "keep_apart")
        if settings.keep_apart:
            col.prop(settings, "spacing_pct", slider=True)
    elif settings.tool == "ERASE":
        col.prop(settings, "strength", slider=True)
        col.prop(settings, "hardness", slider=True)
        col.prop(settings, "erase_target_density")
        col.prop(settings, "every_layer")
    elif settings.tool == "REAPPLY":
        col.prop(settings, "strength", slider=True)
        col.prop(settings, "reapply_scale")
        col.prop(settings, "reapply_rotation")
        col.prop(settings, "reapply_z_offset")
        col.prop(settings, "reapply_smooth")
        if settings.reapply_smooth:
            col.prop(settings, "relax")
        col.prop(settings, "every_layer")
    if settings.tool == "FILL" and system is not None:
        op = box.operator("angelo.foliage_edit_op", text=iface_("Fill Surface Now"), icon="MOD_ARRAY", translate=False)
        op.action = "FILL_SURFACE"


def _draw_placement_drawer(layout, system, palette, settings):
    box = layout.box()
    head = box.row(align=True)
    head.prop(settings, "show_placement",
              icon="TRIA_DOWN" if settings.show_placement else "TRIA_RIGHT",
              text=iface_("Placement & Filter"), emboss=False, translate=False)
    if not settings.show_placement:
        return
    col = box.column(align=True)
    col.use_property_split = True
    col.prop(settings, "surface_filter")
    if not palette or system is None:
        return
    col.separator()
    col.prop(settings, "sp_name")
    col.prop(settings, "sp_group")
    col.prop(settings, "sp_density")
    col.prop(settings, "sp_spacing", slider=True)
    col.prop(settings, "sp_scale_min")
    col.prop(settings, "sp_scale_max")
    col.prop(settings, "sp_z_offset")
    col.prop(settings, "sp_align", slider=True)
    col.prop(settings, "sp_tilt", slider=True)
    col.prop(settings, "sp_yaw")
    col.prop(settings, "sp_slope_min", slider=True)
    col.prop(settings, "sp_slope_max", slider=True)
    col.prop(settings, "sp_use_height")
    if settings.sp_use_height:
        col.prop(settings, "sp_height_min")
        col.prop(settings, "sp_height_max")
    col.prop(settings, "sp_wind", slider=True)


def _draw_wind_footer(layout, system, settings):
    if system is None:
        return
    box = layout.box()
    head = box.row(align=True)
    head.prop(settings, "show_wind",
              icon="TRIA_DOWN" if settings.show_wind else "TRIA_RIGHT",
              text=iface_("Wind & Viewport"), emboss=False, translate=False)
    if not settings.show_wind:
        return
    wrow = box.row(align=True)
    wind_obj = scatter_wind.wind_of(system)
    cur_deg = 0.0
    if wind_obj is not None:
        try:
            cur_deg = float(scatter_wind.settings(wind_obj, system)["strength"])
        except scatter_spec.ScatterError:
            cur_deg = 0.0
    for key, lbl, deg in (("off", n_("Off"), 0.0), ("gentle", n_("Gentle"), 3.0),
                          ("moderate", n_("Moderate"), 7.0), ("strong", n_("Strong"), 14.0)):
        op = wrow.operator("angelo.foliage_edit_op", text=iface_(lbl),
                           depress=(abs(cur_deg - deg) < 0.5), translate=False)
        op.action, op.value = "WIND_PRESET", key
    col = box.column(align=True)
    col.use_property_split = True
    if wind_obj is not None and cur_deg > 0.0:
        col.prop(settings, "wind_direction", slider=True)
        col.prop(settings, "wind_gust_speed", slider=True)
    col.prop(settings, "proc_density_scale", slider=True)
    col.prop(settings, "cull_distance")
    arow = box.row(align=True)
    proxy_on = bool(scatter_system.get_input(system, "Proxy"))
    op_p = arow.operator("angelo.foliage_edit_op", text=iface_("Proxy Points"), depress=proxy_on, translate=False)
    op_p.action = "TOGGLE_PROXY"
    realized = scatter_realize.record(system) is not None
    realize_lbl = iface_(LABEL_BRING_BACK) if realized else iface_(LABEL_MAKE_EDITABLE)
    op_r = arow.operator("angelo.foliage_edit_op", text=realize_lbl, translate=False)
    op_r.action = "REALIZE"


def _draw_generate_tab(layout, settings):
    box = layout.box()
    box.label(text=iface_("One Photo → Game-Ready Foliage"), icon="IMAGE_DATA", translate=False)
    col = box.column(align=True)
    col.use_property_split = True
    col.prop(settings, "gen_photo_path", text=iface_("Photo"), translate=False)
    if settings.gen_photo_path:
        thumb_id = foliage_library.thumbnail_icon_id(bpy.path.abspath(settings.gen_photo_path))
        if thumb_id:
            box.template_icon(icon_value=thumb_id, scale=4.0)
    col.prop(settings, "gen_name")
    col.prop(settings, "gen_shape")
    col.prop(settings, "gen_budget")
    col.separator()
    img_m, mesh_m = foliage_gen_ops.discover_providers()
    col.prop(settings, "gen_use_ai")
    if settings.gen_use_ai:
        if img_m:
            col.label(text=iface_(LABEL_ATLAS_PROVIDER, name=img_m["name"]), translate=False)
        else:
            col.label(text=iface_("No image provider — will use Local Cutout"), translate=False)
            col.operator("angelo.settings", text=iface_("Connect AI Provider…"), icon="PREFERENCES", translate=False)
        vol_row = col.row()
        vol_row.enabled = settings.gen_shape in {"AUTO", "FLOWER"}
        vol_row.prop(settings, "gen_use_volumetric")
        if settings.gen_use_volumetric and settings.gen_shape in {"AUTO", "FLOWER"}:
            if mesh_m:
                col.label(text=iface_(LABEL_BUDS_PROVIDER, name=mesh_m["name"]), translate=False)
            else:
                col.label(text=iface_("No 3D provider connected"), translate=False)
    col.prop(settings, "gen_add_lods")

    want_vol = bool(settings.gen_use_volumetric and settings.gen_shape in {"AUTO", "FLOWER"} and mesh_m is not None)
    local_only = not (settings.gen_use_ai and (img_m is not None or want_vol))
    usd, breakdown = foliage_gen_spec.estimate_foliage_cost(
        img_m, mesh_m, use_volumetric=want_vol, local_only=local_only, budget=settings.gen_budget)
    if local_only:
        cost_label = iface_(LABEL_FREE_GEN)
    elif usd is not None:
        cost_label = iface_(LABEL_PAID_GEN, cost=usd)
    else:
        cost_label = iface_(LABEL_UNKNOWN_GEN)
    box.label(text=breakdown, translate=False)
    snap = foliage_gen_ops.job_snapshot()
    row = box.row(align=True)
    row.scale_y = 1.35
    if snap["running"]:
        row.alert = True
        row.operator("angelo.foliage_cancel_generate", text=iface_("Cancel"), icon="CANCEL", translate=False)
    else:
        row.enabled = bool(settings.gen_photo_path)
        op = row.operator("angelo.foliage_generate", text=cost_label, icon="PLAY", translate=False)
        op.sync = local_only

    if snap["step_index"] >= 0 or snap["error"]:
        sbox = layout.box()
        sbox.label(text=iface_("Steps"), translate=False)
        for idx, (code, label) in enumerate(foliage_gen_spec.PIPELINE_STEPS):
            done = snap["step_index"] > idx
            active = snap["running"] and snap["step_index"] == idx
            icon = "CHECKMARK" if done else ("TIME" if active else "RADIOBUT_OFF")
            secs = snap["timings"].get(code)
            suffix = f" ({secs:.1f}s)" if secs is not None else ""
            sbox.label(text=f"{iface_(label)}{suffix}", icon=icon, translate=False)
        if snap["error"]:
            sbox.label(text=snap["error"][:120], icon="ERROR", translate=False)
        elif snap["result_object"]:
            sbox.label(
                text=f"{snap['result_object']} · {snap['tris']:,} tris · {snap['height_m']:.2f}m × {snap['width_m']:.2f}m",
                translate=False)
            prow = sbox.row()
            prow.scale_y = 1.3
            prow.operator("angelo.foliage_paint_generated", text=iface_("Paint With It"),
                          icon="BRUSH_DATA", translate=False)


def _draw_biomes_tab(layout, system, settings, context):
    box = layout.box()
    box.label(text=iface_("Fill Surface or Terrain Mask"), icon="WORLD_DATA", translate=False)
    col = box.column(align=True)
    col.use_property_split = True
    col.prop(settings, "biome_mask_attr")
    col.prop(settings, "biome_density")
    surface = scatter_system.get_input(system, "Surface") if system is not None else None
    avail_masks = foliage_points.surface_mask_names(surface)
    if settings.biome_mask_attr and surface is not None and settings.biome_mask_attr not in avail_masks:
        box.label(text=iface_("Mask not found on {surface}", surface=surface.name), icon="ERROR", translate=False)
    elif avail_masks:
        box.label(text=iface_("Surface masks: {names}", names=", ".join(avail_masks[:4])), translate=False)
    if system is not None:
        op = box.operator("angelo.foliage_edit_op", text=iface_("Fill Checked Species"),
                          icon="MOD_ARRAY", translate=False)
        op.action = "FILL_SURFACE"
        op.value = settings.biome_mask_attr
        op.density = settings.biome_density
    else:
        box.label(text=iface_("Add species in Paint first, or open Scatter for a Biome preset."), translate=False)
    pbox = layout.box()
    pbox.label(text=iface_("Biome Rules Preset"), icon="PRESET", translate=False)
    pcol = pbox.column(align=True)
    pcol.use_property_split = True
    pcol.prop(settings, "biome_preset")
    if system is not None:
        op_b = pbox.operator("angelo.foliage_edit_op", text=iface_("Apply Biome Rules"),
                             icon="CHECKMARK", translate=False)
        op_b.action = "APPLY_BIOME"
        op_b.value = settings.biome_preset
    pbox.operator("angelo.scatter", text=iface_("Open Biome Scatter Card…"), icon="OUTLINER_OB_POINTCLOUD",
                  translate=False)
    gbox = layout.box()
    gbox.label(text=iface_("Botanical Vines, Ivy & Pivot Painter 2.0"), icon="CURVES_DATA", translate=False)
    grow = gbox.row(align=True)
    op_v = grow.operator("angelo.botanical_growth_quick", text=iface_("Grow Vines"), translate=False)
    op_v.action = "GROW_VINES"
    op_t = grow.operator("angelo.botanical_growth_quick", text=iface_("Custom Tree"), translate=False)
    op_t.action = "GROW_TREE"
    op_w = grow.operator("angelo.botanical_growth_quick", text=iface_("PP2 Wind"), translate=False)
    op_w.action = "ENCODE_WIND_PP2"
    from .studios.painterly_foliage import ui_ops as pf_ui_ops
    pf_ui_ops.draw_foliage_studio_box(layout, context)


class ANGELO_PT_foliage_studio(bpy.types.Panel):
    bl_label = "Foliage Studio"
    bl_idname = "ANGELO_PT_foliage_studio"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY

    def draw(self, context):
        layout = self.layout
        settings = context.window_manager.angelo_foliage_studio
        system = foliage_system.find_target_system(context)

        if context.mode != "OBJECT":
            warn = layout.box()
            warn.label(text=iface_("Foliage painting requires Object Mode."), icon="INFO", translate=False)
            warn.operator("angelo.foliage_object_mode", text=iface_("Switch to Object Mode"),
                          icon="OBJECT_DATAMODE", translate=False)

        trow = layout.row(align=True)
        trow.prop(settings, "tab", expand=True)

        if settings.tab == "PAINT":
            painting = foliage_brush.is_painting()
            prow = layout.row()
            prow.scale_y = 1.4
            prow.alert = painting
            prow.enabled = (context.mode == "OBJECT")
            btn_lbl = iface_(LABEL_STOP) if painting else iface_(LABEL_START)
            prow.operator("angelo.foliage_toggle_paint", text=btn_lbl,
                          icon="CANCEL" if painting else "BRUSH_DATA", translate=False)
            _draw_tool_grid(layout, settings)
            palette = _draw_palette(layout, system, settings)
            _draw_brush_controls(layout, system, settings)
            _draw_placement_drawer(layout, system, palette, settings)
            _draw_wind_footer(layout, system, settings)
        elif settings.tab == "BOTANY":
            _treegen_ui.draw_botany_tab(layout, context, settings)
        elif settings.tab == "GENERATE":
            _draw_generate_tab(layout, settings)
        else:
            _draw_biomes_tab(layout, system, settings, context)


class ANGELO_OT_botanical_growth_quick(bpy.types.Operator):
    """Run Botanical Vines, Custom Trees, or Pivot Painter 2.0 Wind"""

    bl_idname = "angelo.botanical_growth_quick"
    bl_label = "Botanical Growth Quick Action"
    bl_description = "Run Botanical Vines, Custom Trees, or Pivot Painter 2.0 Wind"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=(
            ("GROW_VINES", "Grow Vines", "Grow surface-climbing vines/ivy"),
            ("GROW_TREE", "Custom Tree", "Grow parametric tree structure"),
            ("ENCODE_WIND_PP2", "PP2 Wind", "Bake Pivot Painter 2.0 wind maps"),
        ),
        default="GROW_VINES",
        options={"SKIP_SAVE"},
    )

    def execute(self, context):
        from types import SimpleNamespace
        from .studios.botanical_growth.ops import apply_botanical_growth_ops

        obj = context.active_object
        act = str(self.action or "GROW_VINES").upper()
        if act == "GROW_VINES":
            req = {
                "operation": "GROW", "mode": "VINE", "growth_name": "Angelo_Botanical_Vine",
                **({"host_object": obj.name} if obj and obj.type == "MESH" else {}),
            }
        elif act == "GROW_TREE":
            req = {"operation": "GROW", "mode": "TREE", "growth_name": "Angelo_Botanical_Tree"}
        else:
            req = {"operation": "BAKE_WIND", **({"target_object": obj.name} if obj and obj.type == "MESH" else {})}
        live_ctx = SimpleNamespace(scene=context.scene, view_layer=context.view_layer, active_object=obj, is_live_card=True)
        rec = apply_botanical_growth_ops(live_ctx, {"kind": "botanical_growth_ops", "target": None, "parameters": req})
        if not rec.get("ok"):
            self.report({"WARNING"}, rpt_(str(rec.get("message") or rec.get("error") or act)))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        if act in ("GROW_VINES", "GROW_TREE"):
            created_name = m.get("object") or req.get("growth_name")
            created_ob = context.scene.objects.get(created_name) if created_name else None
            if created_ob is not None and context.view_layer is not None:
                for ob in context.view_layer.objects:
                    try:
                        ob.select_set(ob == created_ob)
                    except Exception:
                        pass
                context.view_layer.objects.active = created_ob
        warns = rec.get("warnings") or []
        if warns:
            w0 = warns[0].get("message") or warns[0].get("code") if isinstance(warns[0], dict) else str(warns[0])
            self.report({"WARNING"}, rpt_("Botanical Growth ({act}): {warn}", act=act, warn=str(w0)))
        else:
            self.report({"INFO"}, rpt_("Botanical Growth: {act} complete ({n} nodes).", act=act, n=int(m.get("node_count", m.get("element_count", 0)))))
        return {"FINISHED"}


CLASSES = (*foliage_ops.CLASSES, *_treegen_ops.CLASSES, ANGELO_OT_botanical_growth_quick, ANGELO_PT_foliage_studio)


def _register_chat_destination():
    chat_destinations.register(chat_destinations.Feature(
        "foliage_studio", TITLE, WHY,
        glyph="foliage",
        order=46,
        section=chat_destinations.TOOLS,
        operator="angelo.foliage_studio",
        owner="foliage_ui",
        opens="sidebar",
        keywords=("foliage", "plant", "grass", "flower", "brushwood", "scatter"),
    ))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.angelo_foliage_studio = bpy.props.PointerProperty(
        type=foliage_ops.ANGELO_PG_foliage_studio)
    if _clear_foliage_selection not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(_clear_foliage_selection)
    if _clear_foliage_selection not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(_clear_foliage_selection)
    if _clear_foliage_selection not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_clear_foliage_selection)
    _register_chat_destination()


def unregister():
    chat_destinations.unregister("foliage_studio")
    if _clear_foliage_selection in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(_clear_foliage_selection)
    if _clear_foliage_selection in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(_clear_foliage_selection)
    if _clear_foliage_selection in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_clear_foliage_selection)
    foliage_library.clear_previews()
    if hasattr(bpy.types.WindowManager, "angelo_foliage_studio"):
        del bpy.types.WindowManager.angelo_foliage_studio
    for cls in reversed(CLASSES):
        if getattr(cls, "is_registered", False):
            bpy.utils.unregister_class(cls)
