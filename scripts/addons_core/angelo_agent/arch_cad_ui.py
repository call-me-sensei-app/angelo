# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated CAD & Architecture Studio Blender operators and backend adapter."""

from pathlib import Path

import bpy

from . import (
    arch_cad_card as card_mod,
    arch_drawing_site_ops as draw_ops,
    arch_ifc_ops as ifc_ops,
    arch_parametric_ops as bim_ops,
    arch_sun_ops as sun_ops,
    cad_import_ops as cad_ops,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    node_graph_coauthor,
    sculpt_proc_ops as proc_ops,
    semantic_asset_agent,
    semantic_asset_index,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
    visual_3d_diff,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("CAD & Architecture Studio")
WHY = n_("STEP/IGES/DXF/3DM import, GeoNodes attribute inspector, BIM elements, IFC, section cuts & NOAA sun study")
GLYPH = "pro_scene"

WAVE2_CHAT_DESTINATION = {
    "id": "arch_cad",
    "operator": "angelo.arch_cad_card",
    "owner": "arch_cad_ui",
    "glyph": GLYPH,
    "opens": "card",
    "parent": "workflows",
}

_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NEED_SECTION_SEL = n_("Select one or more mesh objects to slice before creating a Live Section Cut.")
_MSG_NEED_FILE = n_("Choose or enter a CAD / IFC file path first.")
_MSG_CAD_OK = n_("Imported {fmt} geometry '{name}' ({verts} verts).")
_MSG_DXF_OK = n_("Exported DXF vector drawing to {folder}.")
_MSG_ATTR_OK = n_("Visualized attribute '{attr}' ({mode}) on '{name}'.")
_MSG_ATTR_CLR = n_("Cleared attribute visualizer overlay on '{name}'.")
_MSG_BIM_OK = n_("Built parametric {elem} element.")
_MSG_IFC_IN_OK = n_("Imported {count} BIM elements from IFC.")
_MSG_IFC_OUT_OK = n_("Exported IFC 4.3 model to {path}.")
_MSG_SEC_OK = n_("Created live 3D section cut at {height}m across {count} selected meshes.")
_MSG_2D_OK = n_("Exported 2D drawing ({view}) to {folder}.")
_MSG_SUN_OK = n_("Oriented NOAA physical sky (altitude {alt}°, azimuth {az}°).")
_MSG_LUX_OK = n_("Baked daylight heatmap on '{name}' (mean {hours} sun hours).")
_MSG_PICK_OPEN = n_("Select a CAD or IFC file in the file browser.")
_MSG_ERR = n_("CAD / Arch action failed: {reason}")

_ACTIVE_CARD = None


def _selected_meshes(scope):
    _w, scene, layer = card_scene.scene_and_layer(None, scope)
    if scene is None:
        return []
    out = []
    for obj in scene.objects:
        if obj.type == "MESH" and not obj.hide_viewport:
            try:
                if obj.select_get(view_layer=layer):
                    out.append(obj)
            except Exception:
                if getattr(obj, "select_get", None) and obj.select_get():
                    out.append(obj)
    return out


class _ArchCadSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        mesh = card_ctx.scope_active_mesh(self.scope)
        sel = _selected_meshes(self.scope)
        kc = card_keep_clear.view_screen(sel or ([mesh] if mesh is not None else []))
        out_dir = pal.resolve_project_output_dir("Exports/ArchCAD")
        is_cad = False
        if mesh is not None:
            prop = "angelo_cad_feature_tree_v1"
            is_cad = bool(mesh.get(prop) or (getattr(mesh, "data", None) is not None and mesh.data.get(prop)))
        return card_mod.Snapshot(mesh.name if mesh else "", len(sel), out_dir, kc, is_cad)

    def browse_file(self, _host=None):
        global _ACTIVE_CARD
        _ACTIVE_CARD = self.card
        try:
            bpy.ops.angelo.arch_cad_pick_file("INVOKE_DEFAULT")
            return (True, "done", rpt_(_MSG_PICK_OPEN), "")
        except Exception as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")

    def apply(self, action, params, host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        mesh = card_ctx.scope_active_mesh(self.scope)
        sel = _selected_meshes(self.scope)
        out_dir = pal.resolve_project_output_dir("Exports/ArchCAD", custom_path=p.get("output_dir", ""))
        try:
            if action == "import_cad":
                fp = str(p.get("filepath") or "").strip()
                if not fp:
                    return (False, "warn", rpt_(_MSG_NEED_FILE), "")
                stem = Path(fp).stem or "Imported_CAD"
                res = cad_ops.apply_cad_import_ops(ctx, {
                    "kind": "cad_import_ops", "target": None,
                    "parameters": {
                        "filepath": fp, "cad_text": None,
                        "format": str(p.get("cad_format") or "AUTO"),
                        "unit_scale_m": 0.001, "tessellation_segments": 32,
                        "object_name": stem[:48],
                        "create_live_dimensions": bool(p.get("live_dims", True)),
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_CAD_OK, fmt=res.get("format", ""), name=res.get("object_name", stem), verts=res.get("vertices", 0)), "")

            if action in {"cad_new_box", "cad_new_ring", "cad_fillet", "cad_chamfer", "cad_shell"}:
                from . import cad_brep_kernel as ckernel
                if action in {"cad_new_box", "cad_new_ring"}:
                    tree = ckernel.new_feature_tree("Parametric_Ring" if action == "cad_new_ring" else "Parametric_Box")
                    if action == "cad_new_ring":
                        ckernel.add_feature(tree, "PRIMITIVE_RING_BAND", {"inner_radius": 0.0085, "thickness": 0.002, "width": 0.004, "profile": "COMFORT"})
                    else:
                        ckernel.add_feature(tree, "PRIMITIVE_BOX", {"sx": 0.04, "sy": 0.03, "sz": 0.02})
                    obj, rep = ckernel.materialize_parametric_part(ctx.scene, tree)
                else:
                    if mesh is None:
                        return (False, "warn", rpt_(_MSG_NO_SEL), "")
                    ft_map = {"cad_fillet": ("FILLET", {"radius": 0.0015}),
                              "cad_chamfer": ("CHAMFER", {"distance": 0.0012}),
                              "cad_shell": ("SHELL", {"thickness": 0.0015, "open_top": True})}
                    ft, fp = ft_map[action]
                    obj, rep = ckernel.add_feature_to_object(ctx.scene, mesh, ft, fp)
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_CAD_OK, fmt=rep.get("backend", "BREP"), name=obj.name, verts=len(obj.data.vertices)), "")

            if action in {"export_step", "export_iges", "export_3dm"}:
                if mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                from .cad_step_iges_writer import export_object_cad
                fmt_u = action.split("_", 1)[1].upper()
                ext = {"STEP": ".step", "IGES": ".igs", "3DM": ".3dm"}[fmt_u]
                out_f = pal.resolve_project_output_dir("Exports/ArchCAD", custom_path=p.get("output_dir", ""), filename=f"{mesh.name}{ext}")
                res = export_object_cad(mesh, out_f, fmt=fmt_u, units_scale=1000.0, scene=ctx.scene)
                return (True, "success", rpt_(_MSG_IFC_OUT_OK, path=res.get("path", out_f)), "")

            if action == "export_dxf":
                targets = [o.name for o in sel]
                draw_ops.apply_arch_2d_drawing(ctx, {
                    "kind": "arch_2d_drawing", "target": None,
                    "parameters": {
                        "operation": "EXPORT_2D_VECTOR",
                        "view_type": str(p.get("drawing_view") or "FLOOR_PLAN"),
                        "cut_height_m": float(p.get("cut_height", 1.2)),
                        "scale_denom": 100, "export_format": "DXF",
                        "output_dir": out_dir, "drawing_title": "Angelo_CAD_Export",
                        "target_objects": targets,
                    },
                })
                return (True, "success", rpt_(_MSG_DXF_OK, folder=out_dir), "")

            if action in {"inspect_attr", "clear_attr"}:
                if mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                attr = str(p.get("attribute_name") or "angelo_field_weight").strip() or "angelo_field_weight"
                mode = str(p.get("attr_mode") or "HEATMAP_COLOR")
                proc_ops.apply_attribute_visualizer(ctx, mesh, {
                    "kind": "attribute_visualizer", "target": mesh.name,
                    "parameters": {
                        "attribute_name": attr, "mode": mode, "palette": "VIRIDIS",
                        "arrow_scale": 0.25, "remove_overlay": action == "clear_attr",
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                if action == "clear_attr":
                    return (True, "success", rpt_(_MSG_ATTR_CLR, name=mesh.name), "")
                return (True, "success", rpt_(_MSG_ATTR_OK, attr=attr, mode=mode, name=mesh.name), "")

            if action == "build_bim":
                elem = str(p.get("bim_element") or "WALL")
                host_wall = mesh.name if (mesh is not None and elem in {"OPENING_DOOR", "OPENING_WINDOW"}) else None
                bim_ops.apply_arch_bim_build(ctx, {
                    "kind": "arch_bim_build", "target": None,
                    "parameters": {
                        "element_type": elem, "element_name": f"Arch_{elem.title()}",
                        "host_wall": host_wall, "start_xy": [0.0, 0.0], "end_xy": [5.0, 0.0],
                        "base_z_m": 0.0, "height_m": float(p.get("bim_height", 3.0)),
                        "thickness_m": float(p.get("bim_thick", 0.22)),
                        "width_m": 4.0, "depth_m": 4.0, "sill_height_m": 0.9,
                        "opening_width_m": 1.2, "opening_height_m": 2.1, "opening_offset_m": 1.5,
                        "roof_pitch_deg": 30.0, "overhang_m": 0.45,
                        "mullion_cols": 4, "mullion_rows": 3, "stair_riser_m": 0.175,
                        "stair_tread_m": 0.28, "storey_name": "Level_01",
                        "u_value_w_m2k": 0.28, "fire_rating": "REI_60",
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_BIM_OK, elem=elem), "")

            if action == "import_ifc":
                fp = str(p.get("filepath") or "").strip()
                if not fp:
                    return (False, "warn", rpt_(_MSG_NEED_FILE), "")
                res = ifc_ops.apply_arch_ifc_io(ctx, {
                    "kind": "arch_ifc_io", "target": None,
                    "parameters": {
                        "operation": "IMPORT_IFC", "filepath": fp,
                        "project_name": "Angelo_BIM_Project",
                        "site_lat_deg": float(p.get("latitude", 35.7)),
                        "site_lon_deg": float(p.get("longitude", 139.7)),
                        "site_elev_m": 40.0, "crs_epsg": "EPSG:4326", "target_objects": [],
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_IFC_IN_OK, count=len(res.get("created", ()))), "")

            if action == "export_ifc":
                ifc_path = pal.resolve_project_output_dir("Exports/ArchCAD", custom_path=p.get("output_dir", ""), filename="Angelo_BIM_Project.ifc")
                ifc_ops.apply_arch_ifc_io(ctx, {
                    "kind": "arch_ifc_io", "target": None,
                    "parameters": {
                        "operation": "EXPORT_IFC", "filepath": ifc_path,
                        "project_name": "Angelo_BIM_Project",
                        "site_lat_deg": float(p.get("latitude", 35.7)),
                        "site_lon_deg": float(p.get("longitude", 139.7)),
                        "site_elev_m": 40.0, "crs_epsg": "EPSG:4326",
                        "target_objects": [o.name for o in sel],
                    },
                })
                return (True, "success", rpt_(_MSG_IFC_OUT_OK, path=ifc_path), "")

            if action == "section_cut":
                if not sel:
                    return (False, "warn", rpt_(_MSG_NEED_SECTION_SEL), "")
                cut_h = float(p.get("cut_height", 1.2))
                res = draw_ops.apply_arch_2d_drawing(ctx, {
                    "kind": "arch_2d_drawing", "target": None,
                    "parameters": {
                        "operation": "SECTION_CUT_POCHE",
                        "view_type": str(p.get("drawing_view") or "FLOOR_PLAN"),
                        "cut_height_m": cut_h, "scale_denom": 100, "export_format": "SVG",
                        "output_dir": None, "drawing_title": "Section_Cut",
                        "target_objects": [o.name for o in sel],
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_SEC_OK, height=round(cut_h, 2), count=len(res.get("sliced_objects", sel))), "")

            if action == "export_2d":
                view_t = str(p.get("drawing_view") or "FLOOR_PLAN")
                draw_ops.apply_arch_2d_drawing(ctx, {
                    "kind": "arch_2d_drawing", "target": None,
                    "parameters": {
                        "operation": "EXPORT_2D_VECTOR", "view_type": view_t,
                        "cut_height_m": float(p.get("cut_height", 1.2)),
                        "scale_denom": 100, "export_format": "ALL",
                        "output_dir": out_dir, "drawing_title": f"Angelo_{view_t}",
                        "target_objects": [o.name for o in sel],
                    },
                })
                return (True, "success", rpt_(_MSG_2D_OK, view=view_t, folder=out_dir), "")

            if action in {"solar_sky", "daylight_map"}:
                if action == "daylight_map" and mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                lat, lon = float(p.get("latitude", 35.7)), float(p.get("longitude", 139.7))
                tz = round(lon / 15.0)
                sun_op = "SET_SOLAR_SKY" if action == "solar_sky" else "DAYLIGHT_HEATMAP"
                res = sun_ops.apply_arch_sun_study(ctx, {
                    "kind": "arch_sun_study", "target": None,
                    "parameters": {
                        "operation": sun_op, "latitude_deg": lat, "longitude_deg": lon,
                        "utc_offset_h": float(tz), "year": 2026, "month": int(p.get("month", 6)),
                        "day": 21, "hour_local": float(p.get("hour", 14.0)),
                        "north_angle_deg": 0.0, "probe_object": mesh.name if mesh else None,
                        "study_start_h": 8.0, "study_end_h": 17.0, "sample_steps": 10,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                if action == "solar_sky":
                    return (True, "success", rpt_(_MSG_SUN_OK, alt=res.get("altitude_deg", 0), az=res.get("azimuth_deg", 0)), "")
                return (True, "success", rpt_(_MSG_LUX_OK, name=mesh.name, hours=res.get("mean_direct_sun_hours", 0)), "")
        except (RefusalError, RuntimeError, ValueError) as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        return (False, "warn", rpt_(_MSG_ERR, reason=str(action)), "")


class ANGELO_OT_arch_cad_pick_file(bpy.types.Operator):
    """Pick a STEP, IGES, DXF, DWG, 3DM, or IFC file for the CAD & Architecture Studio card"""

    bl_idname = "angelo.arch_cad_pick_file"
    bl_label = "Pick CAD or IFC File"
    bl_description = "Choose a STEP, IGES, DXF, DWG, 3DM, or IFC file"
    bl_options = {"INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.step;*.stp;*.iges;*.igs;*.dxf;*.dwg;*.3dm;*.ifc", options={"HIDDEN"})

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context):
        if _ACTIVE_CARD is not None and self.filepath:
            _ACTIVE_CARD.set_picked_file(self.filepath)
        return {"FINISHED"}


class ANGELO_OT_arch_cad_card(bpy.types.Operator):
    """Open the dedicated CAD & Architecture Studio card"""

    bl_idname = "angelo.arch_cad_card"
    bl_label = "CAD & Architecture Studio"
    bl_description = "Open the CAD & Architecture Studio card for STEP/DXF/3DM import, BIM, IFC, Section Cuts & NOAA Sun Study"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _ArchCadSource(scope)
        card = card_mod.ArchCadCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_arch_cad_pick_file, ANGELO_OT_arch_cad_card, *node_graph_coauthor.COAUTHOR_CLASSES, *visual_3d_diff.DIFF_CLASSES, *semantic_asset_index.SEMANTIC_CLASSES, *semantic_asset_agent.SEMANTIC_AGENT_CLASSES)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "arch_cad", TITLE, WHY, glyph=GLYPH, order=69,
        operator="angelo.arch_cad_card", owner="arch_cad_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("arch_cad")
    global _ACTIVE_CARD
    _ACTIVE_CARD = None
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
