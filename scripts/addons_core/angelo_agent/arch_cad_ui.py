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

    def _resolve_pointcloud(self, scene):
        if scene is None:
            return None
        act = self.scope.active() if self.scope else getattr(bpy.context, "active_object", None)
        if act is not None and act.name in scene.objects and act.type == "POINTCLOUD":
            return act
        pcs = [o for o in scene.objects if o.type == "POINTCLOUD"]
        for pc in pcs:
            if pc.name.startswith("Angelo_LiDAR"):
                return pc
        return pcs[0] if pcs else None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        cloud = self._resolve_pointcloud(scene)
        sel = _selected_meshes(self.scope)
        tracked = sel or ([o for o in (mesh, cloud) if o is not None])
        kc = card_keep_clear.view_screen(tracked)
        out_dir = pal.resolve_project_output_dir("Exports/ArchCAD")
        is_cad = False
        if mesh is not None:
            prop = "angelo_cad_feature_tree_v1"
            is_cad = bool(mesh.get(prop) or (getattr(mesh, "data", None) is not None and mesh.data.get(prop)))
        scene_meshes = 0
        sync_rev = ""
        sync_tracked = 0
        sync_remodeled = 0
        if scene is not None:
            for o in scene.objects:
                if o.type == "MESH" and o.data is not None and not o.name.startswith("__Angelo_"):
                    scene_meshes += 1
                    if o.get("angelo_remodel_state") in {"CLEANED", "REMODELED", "LOCKED"}:
                        sync_remodeled += 1
            raw_sum = scene.get("angelo_bim_sync_summary_v1")
            if isinstance(raw_sum, str) and raw_sum.startswith("{"):
                cache_key = ("sum", scene.as_pointer(), raw_sum)
                cached = getattr(self, "_sync_ledger_cache", None)
                if cached and cached[0] == cache_key:
                    sync_rev, sync_tracked = cached[1]
                else:
                    import json
                    try:
                        sd = json.loads(raw_sum)
                        sync_rev = str(sd.get("revision_id") or "")
                        sync_tracked = int(sd.get("tracked") or 0)
                    except ValueError:
                        pass
                    self._sync_ledger_cache = (cache_key, (sync_rev, sync_tracked))
            else:
                raw_led = scene.get("angelo_bim_sync_v1")
                if isinstance(raw_led, str) and raw_led.startswith("{"):
                    cache_key = ("led", scene.as_pointer(), len(raw_led), hash(raw_led))
                    cached = getattr(self, "_sync_ledger_cache", None)
                    if cached and cached[0] == cache_key:
                        sync_rev, sync_tracked = cached[1]
                    else:
                        import json
                        try:
                            led = json.loads(raw_led)
                            sync_rev = str(led.get("revision_id") or "")
                            sync_tracked = len(led.get("elements") or {})
                        except ValueError:
                            pass
                        self._sync_ledger_cache = (cache_key, (sync_rev, sync_tracked))
        return card_mod.Snapshot(
            mesh.name if mesh else "", len(sel), out_dir, kc, is_cad, cloud.name if cloud else "",
            scene_meshes, sync_rev, sync_tracked, sync_remodeled,
        )

    def browse_file(self, _host=None):
        global _ACTIVE_CARD
        _ACTIVE_CARD = self.card
        try:
            tab = getattr(self.card, "tab", "") if self.card is not None else ""
            if tab == "SCAN":
                fglob = "*.las;*.laz;*.e57;*.xyz;*.pts"  # i18n: file extension filter glob
            elif tab == "REMODEL":
                fglob = "*.ifc;*.fbx;*.obj;*.glb;*.gltf;*.stl;*.dxf;*.step;*.stp;*.iges;*.igs;*.3dm"  # i18n: file extension filter glob
            else:
                fglob = "*.step;*.stp;*.iges;*.igs;*.dxf;*.dwg;*.3dm;*.ifc;*.fbx;*.obj;*.glb;*.gltf;*.stl;*.las;*.laz;*.e57;*.xyz;*.pts"  # i18n: file extension filter glob
            bpy.ops.angelo.arch_cad_pick_file("INVOKE_DEFAULT", filter_glob=fglob)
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
                        "unit_scale_m": 0.001, "auto_detect_units": True,
                        "tessellation_segments": 32,
                        "object_name": stem[:48],
                        "preserve_assembly": True,
                        "create_live_dimensions": bool(p.get("live_dims", True)),
                    },
                })
                if res.get("collection"):
                    ctx.scene["angelo_last_cad_import_collection"] = str(res["collection"])
                else:
                    ctx.scene.pop("angelo_last_cad_import_collection", None)
                if res.get("import_batch_id"):
                    ctx.scene["angelo_last_cad_import_batch_id"] = str(res["import_batch_id"])
                ctx.scene["angelo_last_cad_import_path"] = fp
                card_ctx.push_undo(iface_(TITLE))
                msg = rpt_(_MSG_CAD_OK, fmt=res.get("format", ""), name=res.get("object_name", stem), verts=res.get("vertices", 0))
                miss = res.get("missing_blocks") or []
                if miss:
                    msg += " " + rpt_("(missing blocks skipped: {blocks})", blocks=", ".join(miss[:6]))
                return (True, ("warn" if miss else "success"), msg, "")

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
                ctx.scene["angelo_last_cad_import_path"] = fp
                ctx.scene.pop("angelo_last_cad_import_collection", None)
                if res.get("import_batch_id"):
                    ctx.scene["angelo_last_cad_import_batch_id"] = str(res["import_batch_id"])
                imp_cnt = int(res.get("imported_count", len(res.get("created", ()))))
                return (True, "success", rpt_(_MSG_IFC_IN_OK, count=imp_cnt), "")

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

            if action in {"floor_plan_bim", "interior_shot", "cutaway_restore", "floor_gen", "molding_millwork", "ffe_schedule", "takes_360"}:
                from .studios.arch_interior.ops import apply_arch_interior_suite
                op_map = {
                    "floor_plan_bim": "FLOOR_PLAN_TO_BIM",
                    "interior_shot": "ONE_CLICK_INTERIOR_SHOT",
                    "cutaway_restore": "CUTAWAY_RESTORE",
                    "floor_gen": "FLOOR_GENERATOR",
                    "molding_millwork": "MOLDING_MILLWORK",
                    "ffe_schedule": "FFE_SCHEDULE",
                    "takes_360": "DESIGN_TAKES_360",
                }
                raw_fp = str(p.get("filepath") or "").strip()
                dxf_only = raw_fp if raw_fp.lower().endswith(".dxf") else None
                rec = apply_arch_interior_suite(ctx, {
                    "kind": "arch_interior_suite", "target": None,
                    "parameters": {
                        "operation": op_map[action],
                        "floor_pattern": str(p.get("floor_pattern") or "HERRINGBONE"),
                        "millwork_type": str(p.get("millwork_type") or "BASE_CABINET"),
                        "kelvin_preset": str(p.get("kelvin_preset") or "WARM_2700K"),
                        "dxf_path": dxf_only,
                        "output_dir": out_dir,
                    },
                })
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed", True):
                    card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_("Completed {op}", op=op_map[action]), "")

            if action in {"bim_diagnose", "bim_clean_planar", "bim_zfight", "bim_auto_instance", "bim_metric_uv", "bim_rebuild", "bim_reg_baseline", "bim_diff_rev", "bim_apply_sync", "bim_clear_overlay"}:
                from .studios.cad_bim_remodel.ops import apply_cad_bim_remodel_ops

                op_map = {
                    "bim_diagnose": {"operation": "DIAGNOSE"},
                    "bim_clean_planar": {"operation": "CLEAN_PLANAR", "dry_run": False},
                    "bim_zfight": {"operation": "RESOLVE_ZFIGHTING", "dry_run": False},
                    "bim_auto_instance": {"operation": "AUTO_INSTANCE", "dry_run": False},
                    "bim_metric_uv": {"operation": "METRIC_UV", "tile_size_m": 1.0, "dry_run": False},
                    "bim_rebuild": {"operation": "REBUILD_ARCHITECTURAL", "role": "AUTO", "dry_run": False},
                    "bim_reg_baseline": {"operation": "REGISTER_BASELINE", "dry_run": False},
                    "bim_diff_rev": {"operation": "INSPECT_REVISION_DIFF", "show_overlay": True},
                    "bim_apply_sync": {"operation": "APPLY_REVISION_SYNC", "dry_run": False},
                    "bim_clear_overlay": {"operation": "CLEAR_DIFF_OVERLAY"},
                }
                req = dict(op_map[action])
                if action == "bim_reg_baseline":
                    # Expand deliberate CAD/BIM selection by import batch ID so clicking 1 wall of a multi-collection
                    # IFC or 1 part of LevelA (even if linked to 2 collections!) registers that entire import batch
                    # cleanly while leaving other imports (e.g. LevelB) and unrelated Cubes untouched!
                    from .studios.cad_bim_remodel.sync import _is_cad_bim_tagged, is_internal_sync_object
                    last_col = str(ctx.scene.get("angelo_last_cad_import_collection") or "")
                    last_bid = str(ctx.scene.get("angelo_last_cad_import_batch_id") or "")
                    sel_cad = [o for o in sel if _is_cad_bim_tagged(o)]
                    scene_meshes = [o for o in ctx.scene.objects if o.type == "MESH" and not is_internal_sync_object(o)]
                    raw_fp_box = str(p.get("filepath") or "").strip()
                    if sel_cad:
                        bids = {str(o.get("angelo_import_batch_id") or "") for o in sel_cad if o.get("angelo_import_batch_id")}
                        if bids:
                            expanded = [
                                o.name for o in scene_meshes
                                if str(o.get("angelo_import_batch_id") or "") in bids
                            ]
                            req["target_objects"] = expanded or [o.name for o in sel_cad]
                        else:
                            owner_cols = []
                            for o in sel_cad:
                                for c in getattr(o, "users_collection", ()):
                                    if c != ctx.scene.collection and not c.name.startswith("_BIM_Sync_") and c not in owner_cols:
                                        owner_cols.append(c)
                            if len(owner_cols) == 1 and all(o.name in owner_cols[0].all_objects for o in sel_cad):
                                req["collection"] = owner_cols[0].name
                            else:
                                req["target_objects"] = [o.name for o in sel_cad]
                    else:
                        # No CAD/BIM object selected (e.g. empty selection or default Cube): if the file field names
                        # a previously imported file, track that file's import batch; else track the last import batch!
                        fp_matched = []
                        if raw_fp_box:
                            try:
                                norm_fp = str(Path(raw_fp_box).resolve())
                            except Exception:
                                norm_fp = raw_fp_box
                            fp_bids = {
                                str(o.get("angelo_import_batch_id") or "")
                                for o in scene_meshes
                                if o.get("angelo_import_source_path") and (
                                    str(o["angelo_import_source_path"]) == norm_fp
                                    or str(o["angelo_import_source_path"]) == raw_fp_box
                                )
                            }
                            fp_bids.discard("")
                            if fp_bids:
                                fp_matched = [
                                    o.name for o in scene_meshes
                                    if str(o.get("angelo_import_batch_id") or "") in fp_bids
                                ]
                        if fp_matched:
                            req["target_objects"] = fp_matched
                        elif last_bid and any(str(o.get("angelo_import_batch_id") or "") == last_bid for o in scene_meshes):
                            req["target_objects"] = [
                                o.name for o in scene_meshes
                                if str(o.get("angelo_import_batch_id") or "") == last_bid
                            ]
                        elif last_col and bpy.data.collections.get(last_col) is not None and any(
                            o.type == "MESH" for o in bpy.data.collections[last_col].all_objects
                        ):
                            req["collection"] = last_col
                        elif sel and not any(_is_cad_bim_tagged(o) for o in scene_meshes):
                            req["target_objects"] = [o.name for o in sel]
                elif sel and action not in {"bim_diff_rev", "bim_apply_sync", "bim_clear_overlay"}:
                    req["target_objects"] = [o.name for o in sel]
                raw_fp = str(p.get("filepath") or "").strip()
                if action == "bim_reg_baseline":
                    raw_fp = raw_fp or str(ctx.scene.get("angelo_last_cad_import_path") or "")
                if action in {"bim_reg_baseline", "bim_diff_rev", "bim_apply_sync"} and raw_fp:
                    req["source_path"] = raw_fp
                rec = apply_cad_bim_remodel_ops(ctx, {"kind": "cad_bim_remodel_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                m = rec.get("measured") or {}
                if action == "bim_diagnose":
                    return (True, "info", iface_(
                        "CAD/BIM Audit: {n} meshes · {ts} tri-soup · {zf} z-fighting · {ui} uninstanced families",
                        n=int(m.get("object_count", 0)), ts=int(m.get("tri_soup_count", 0)),
                        zf=len(m.get("zfighting_pairs") or ()), ui=len(m.get("uninstanced_family_groups") or ()),
                    ), "")
                if action in {"bim_diff_rev", "bim_apply_sync"}:
                    c = m.get("counts") or {}
                    return (True, "success", iface_(
                        "Revision Sync: {u} unchanged · {mv} moved · {g} geom-changed · {a} added · {d} deleted ({pr} remodeled preserved)",
                        u=int(c.get("UNCHANGED", 0)), mv=int(c.get("MOVED_ONLY", 0)), g=int(c.get("GEOMETRY_CHANGED", 0)),
                        a=int(c.get("ADDED", 0)), d=int(c.get("DELETED", 0)), pr=int(m.get("preserved_remodeled_count", 0)),
                    ), "")
                if action == "bim_clean_planar":
                    return (True, "success", iface_(
                        "Planar Clean: {p0} -> {p1} polys · {rb} origins rebased · {bv} bevels added",
                        p0=int(m.get("polygons_before", 0)), p1=int(m.get("polygons_after", 0)),
                        rb=int(m.get("origins_rebased", 0)), bv=int(m.get("arch_bevels_added", 0)),
                    ), "")
                if action == "bim_zfight":
                    return (True, "success", iface_(
                        "Z-Fighting: resolved {n} / {p} overlapping pairs.",
                        n=int(m.get("objects_resolved", 0)), p=int(m.get("zfighting_pairs_detected", 0)),
                    ), "")
                if action == "bim_auto_instance":
                    return (True, "success", iface_(
                        "Auto-Instance: {g} family groups, {n} instances linked to shared masters.",
                        g=int(m.get("family_groups", 0)), n=int(m.get("instances_linked", 0)),
                    ), "")
                if action == "bim_metric_uv":
                    return (True, "success", iface_("Metric 1m UVs projected on {n} meshes.", n=int(m.get("objects_uv_mapped", 0))), "")
                if action == "bim_rebuild":
                    sk = int(m.get("skipped_count", 0))
                    return (True, ("warn" if sk and not m.get("rebuilt_count") else "success"), iface_(
                        "Architectural Rebuild: {r} rebuilt · {s} skipped (non-box/openings).",
                        r=int(m.get("rebuilt_count", 0)), s=sk,
                    ), "")
                if action == "bim_reg_baseline":
                    return (True, "success", iface_(
                        "Registered baseline '{rev}' ({n} tracked elements).",
                        rev=str(m.get("revision_id") or "rev_1"), n=int(m.get("registered_count", 0)),
                    ), "")
                if action == "bim_clear_overlay":
                    return (True, "info", iface_("Cleared diff overlay on {n} objects.", n=int(m.get("restored_colors", 0))), "")
                return (True, "success", iface_("CAD/BIM Remodel: {op} complete.", op=req["operation"]), "")

            if action in {"cad_sketch_new", "cad_sketch_solve", "cad_sketch_extrude"}:
                from .studios.cad_sketcher.ops import apply_cad_sketcher_ops

                if action == "cad_sketch_new":
                    req = {
                        "operation": "SKETCH_EDIT", "part_name": "Angelo_CAD_Part",
                        "entities": [{"id": "r0", "type": "RECT", "width_mm": 60.0, "height_mm": 40.0}],
                    }
                elif action == "cad_sketch_solve":
                    req = {"operation": "SOLVE", "part_name": "Angelo_CAD_Part"}
                else:
                    req = {"operation": "FEATURE", "part_name": "Angelo_CAD_Part", "feature_type": "EXTRUDE", "depth_mm": 20.0}
                rec = apply_cad_sketcher_ops(ctx, {"kind": "cad_sketcher_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_("CAD Sketcher: {op} complete.", op=req["operation"]), "")

            if action in {"lidar_inspect", "lidar_import", "lidar_downsample", "lidar_clean", "lidar_planes", "lidar_to_bim", "lidar_commit"}:
                from .studios.lidar_scan.ops import apply_lidar_scan_ops

                cloud = self._resolve_pointcloud(ctx.scene)
                cloud_tgt = cloud.name if cloud is not None else (mesh.name if mesh is not None else None)
                scan_fp = str(p.get("scan_filepath") or p.get("filepath") or "").strip()
                if action == "lidar_import":
                    if not scan_fp:
                        return (False, "warn", rpt_(_MSG_NEED_FILE), "")
                    req = {"operation": "IMPORT", "filepath": scan_fp}
                elif action == "lidar_inspect":
                    if scan_fp and not cloud_tgt:
                        req = {"operation": "INSPECT", "filepath": scan_fp}
                    else:
                        req = {"operation": "INSPECT", **({"target_object": cloud_tgt} if cloud_tgt else {}), **({"filepath": scan_fp} if scan_fp else {})}
                elif action == "lidar_downsample":
                    req = {"operation": "DOWNSAMPLE", **({"target_object": cloud_tgt} if cloud_tgt else {})}
                elif action == "lidar_clean":
                    req = {"operation": "CLEAN", **({"target_object": cloud_tgt} if cloud_tgt else {})}
                elif action == "lidar_commit":
                    req = {"operation": "COMMIT", **({"target_object": cloud_tgt} if cloud_tgt else {})}
                elif action == "lidar_planes":
                    req = {"operation": "EXTRACT_PLANES", **({"target_object": cloud_tgt} if cloud_tgt else {})}
                else:
                    req = {"operation": "TO_BIM", **({"target_object": cloud_tgt} if cloud_tgt else {})}
                rec = apply_lidar_scan_ops(ctx, {"kind": "lidar_scan_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                m = rec.get("measured") or {}
                if action == "lidar_import":
                    created_name = m.get("target")
                    created_ob = ctx.scene.objects.get(created_name) if created_name else None
                    if created_ob is not None and getattr(ctx, "view_layer", None) is not None:
                        for ob in ctx.view_layer.objects:
                            try:
                                ob.select_set(ob == created_ob)
                            except Exception:
                                pass
                        ctx.view_layer.objects.active = created_ob
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                warns = rec.get("warnings") or []
                warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
                if action == "lidar_import":
                    title = iface_("Imported LiDAR '{name}' ({n} points).", name=str(m.get("target") or "Cloud"), n=int(m.get("points_kept", 0)))
                elif action == "lidar_downsample":
                    title = iface_("Downsampled cloud: {a} -> {b} points.", a=int(m.get("points_before", 0)), b=int(m.get("points_after", 0)))
                elif action == "lidar_clean":
                    title = iface_("SOR Clean: flagged {rm} / {tot} points (click Commit to apply).", rm=int(m.get("masked_for_removal", 0)), tot=int(m.get("points_before", 0)))
                elif action == "lidar_commit":
                    title = iface_("Committed mask: removed {rm}, kept {kept} points.", rm=int(m.get("removed", 0)), kept=int(m.get("points_remaining", 0)))
                elif action == "lidar_planes":
                    title = iface_("Extracted {n} architectural planes.", n=int(m.get("plane_count", 0)))
                elif action == "lidar_to_bim":
                    title = iface_("Created {n} BIM wall/slab elements.", n=int(m.get("bim_elements_created", 0)))
                else:
                    pts_n = m.get("point_count", m.get("points_before", m.get("points_kept", 0)))
                    title = iface_("LiDAR Inspect: {n} points ({fmt}).", n=int(pts_n or 0), fmt=str(m.get("format") or "CLOUD"))
                return (True, ("warn" if warn_body else "success"), title, warn_body)

            if action in {"maker_bolt", "maker_nut", "maker_insert", "maker_snap", "maker_hinge", "maker_gf_bin", "maker_gf_plate"}:
                from .studios.print_prep.ops import apply_print_prep_ops
                op_map = {
                    "maker_bolt": ("THREADED_BOLT", n_("Created ISO metric bolt.")),
                    "maker_nut": ("THREADED_NUT", n_("Created ISO metric nut.")),
                    "maker_insert": ("INSERT_POCKET", n_("Created heat-set brass insert pocket.")),
                    "maker_snap": ("SNAP_FIT", n_("Created cantilever snap-fit clip.")),
                    "maker_hinge": ("LIVING_HINGE", n_("Created living hinge.")),
                    "maker_gf_bin": ("GRIDFINITY_BIN", n_("Created parametric Gridfinity bin.")),
                    "maker_gf_plate": ("GRIDFINITY_BASEPLATE", n_("Created parametric Gridfinity baseplate.")),
                }
                op_code, ok_lbl = op_map[action]
                gf_parts = str(p.get("maker_gf_size") or "2x1").split("x")
                gx = int(gf_parts[0]) if len(gf_parts) >= 1 and gf_parts[0].isdigit() else 1
                gy = int(gf_parts[1]) if len(gf_parts) >= 2 and gf_parts[1].isdigit() else 1
                req = {
                    "operation": op_code,
                    "size": str(p.get("maker_size") or "M6"),
                    "process": str(p.get("maker_proc") or "FDM"),
                    "material": "PP" if action == "maker_hinge" else "PETG",
                    "units": [gx, gy, 3] if action == "maker_gf_bin" else [gx, gy],
                }
                if action == "maker_insert" and mesh is not None:
                    req["target_object"] = mesh.name
                    req["apply_boolean_to_target"] = True
                rec = apply_print_prep_ops(ctx, {"kind": "print_prep_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                card_ctx.push_undo(iface_(TITLE))
                det = rec.get("details") or {}
                warns = det.get("warnings") or []
                warn_body = str(warns[0].get("hint") or "") if (warns and isinstance(warns[0], dict)) else ""
                return (True, ("warn" if warn_body else "success"), iface_(ok_lbl), warn_body)

            if action in {"pack_create", "pack_fold_static", "pack_fold_apply", "pack_explode", "pack_reset"}:
                from .studios.product_viz.ops import apply_product_viz_ops
                if action == "pack_explode" and not sel:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                op_map = {
                    "pack_create": ("CREATE_DIELINE", n_("Created packaging dieline.")),
                    "pack_fold_static": ("SET_FOLD", n_("Updated static packaging fold.")),
                    "pack_fold_apply": ("SET_FOLD", n_("Animated packaging fold sequence.")),
                    "pack_explode": ("EXPLODE", n_("Created exploded assembly view.")),
                    "pack_reset": ("RESET", n_("Reset exploded assembly offsets.")),
                }
                op_code, ok_lbl = op_map[action]
                rec = apply_product_viz_ops(ctx, {
                    "kind": "product_viz_ops", "target": None,
                    "parameters": {
                        "operation": op_code,
                        "template": str(p.get("pack_template") or "FEFCO_0201_RSC"),
                        "fold": float(p.get("pack_fold", 0.0)),
                        "animate_fold": (action == "pack_fold_apply"),
                        "explode_mode": str(p.get("pack_explode_mode") or "RADIAL"),
                        "target_object": mesh.name if mesh else None,
                        "target_objects": [o.name for o in sel] if sel else [],
                    },
                })
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                # Auto-select & activate newly created dieline so clicking Set Fold / Animate Fold immediately works!
                if action == "pack_create":
                    created_name = (rec.get("measured") or {}).get("object")
                    created_ob = ctx.scene.objects.get(created_name) if created_name else None
                    if created_ob is not None and getattr(ctx, "view_layer", None) is not None:
                        for ob in ctx.view_layer.objects:
                            try:
                                ob.select_set(ob == created_ob)
                            except Exception:
                                pass
                        ctx.view_layer.objects.active = created_ob
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_(ok_lbl), "")

            if action in {"print_overhang", "print_clear_heatmap", "print_hollow", "print_split", "print_3mf"}:
                if mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                from .studios.print_prep.ops import apply_print_prep_ops
                from .v300_path_guard import safe_filename
                op_map = {
                    "print_overhang": ("OVERHANG_HEATMAP", n_("Computed overhang heatmap on '{name}'.")),
                    "print_clear_heatmap": ("HEATMAP_CLEAR", n_("Cleared overhang heatmap on '{name}'.")),
                    "print_hollow": ("HOLLOW_AND_DRAIN", n_("Hollowed '{name}' with drain holes.")),
                    "print_split": ("KEYED_CUT_SPLIT", n_("Split '{name}' with alignment key.")),
                    "print_3mf": ("EXPORT_MULTIFILAMENT_3MF", n_("Exported multi-filament .3mf for '{name}'.")),
                }
                op_code, ok_tpl = op_map[action]
                stem = safe_filename(mesh.name, fallback="print")
                rec = apply_print_prep_ops(ctx, {
                    "kind": "print_prep_ops", "target": None,
                    "parameters": {
                        "operation": op_code,
                        "target_object": mesh.name,
                        "key_type": str(p.get("print_key_type") or "DOWEL_PIN"),
                        "output_path": pal.resolve_project_output_dir("Exports/3DPrint", custom_path=p.get("output_dir", ""), filename=f"{stem}_MultiFilament.3mf"),
                    },
                })
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed", True):
                    card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_(ok_tpl, name=mesh.name), "")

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
    filter_glob: bpy.props.StringProperty(
        default="*.step;*.stp;*.iges;*.igs;*.dxf;*.dwg;*.3dm;*.ifc;*.las;*.laz;*.e57;*.xyz;*.pts",
        options={"HIDDEN"},
    )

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
    bl_description = "Open the CAD & Architecture Studio card for STEP/DXF/3DM import, BIM, IFC, 3D Print Maker Kit, Packaging & Sun Study"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _ArchCadSource(scope)
        card = card_mod.ArchCadCard(src)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("arch_cad")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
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
