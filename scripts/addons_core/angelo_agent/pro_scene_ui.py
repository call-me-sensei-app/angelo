# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Group Objects, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Spline Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    pro_dcc_ops as pd,
    pro_scene_card as card_mod,
    pro_scene_ops as ps,
    spline_pro_ops as sp_ops,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Scene Groups, Primitives & Splines")
WHY = n_("Transformable groups, live parametric primitives, synced modifiers & Pro Splines")
GLYPH = "pro_scene"
_MSG_NO_OBJ = n_("Select one or more objects first.")
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NEED_TWO = n_("Select at least two objects to sync modifiers.")
_MSG_NEED_CUTTER = n_("Select a cutter mesh and an active target mesh.")
_MSG_NO_MODS = n_("Active mesh has no modifiers to reorder.")
_MSG_NO_CURVE = n_("Select a curve object to offset its spline.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated scene groups / primitives / splines.")
_MSG_PARITY_OK = n_("Updated {tool}.")
_MSG_ERR = n_("Could not run scene tool: {reason}")


class _ProSceneSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = self.scope.active() if self.scope else bpy.context.active_object
        sel = card_ctx.scope_selected(self.scope)
        ts = getattr(scene, "tool_settings", None) if scene is not None else None
        p_uvs = bool(getattr(ts, "use_transform_correct_face_attributes", False)) if ts is not None else False
        from .studios.hard_surface.ops import has_active_node_preview
        from .studios.crowd_studio.host import read_crowd_spec
        from .studios.crowd_studio.spec import CROWD_SPEC_PROP
        crowd_o = obj if (obj is not None and CROWD_SPEC_PROP in obj) else None
        if crowd_o is None and scene is not None:
            crowd_o = next((o for o in scene.objects if CROWD_SPEC_PROP in o), None)
        has_road = bool(scene is not None and any("angelo_road_network_v1" in o for o in scene.objects))
        cp_tuple = ()
        if crowd_o is not None:
            sp = read_crowd_spec(crowd_o) or {}
            pr = sp.get("params") or {}
            _UI_KEYS = ("formation", "clip", "palette", "count", "rows", "columns", "radius", "speed", "teams", "viewport_fraction", "cull")
            cp_tuple = tuple((k, pr[k]) for k in _UI_KEYS if k in pr)
        return card_mod.Snapshot(
            obj.name if obj else "", obj.type if obj else "", len(sel),
            card_keep_clear.view_screen(sel or ([obj] if obj else [])),
            p_uvs, has_active_node_preview(),
            crowd_o.name if crowd_o else "",
            len(crowd_o.data.vertices) if (crowd_o and crowd_o.type == "MESH") else 0,
            has_road,
            cp_tuple,
        )

    def apply(self, action, prim_type, host=None, params=None):
        obj = self.scope.active() if self.scope else bpy.context.active_object
        sel = card_ctx.scope_selected(self.scope)
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        sz = max(0.001, float(p.get("prim_size", 1.5)))
        segs = max(6, min(64, int(p.get("segments", 24))))
        ch_w = max(0.002, min(2.0, float(p.get("chamfer_width", 0.04))))
        twist = float(p.get("sweep_twist", 0.0))
        grp_open = bool(p.get("group_open", False))
        try:
            if action in {"hs_cutter_add", "hs_cutter_apply", "hs_mod_top", "hs_node_preview", "hs_basepoint_snap", "apply_mods_shapes"}:
                from .studios.dcc_parity.ops import apply_dcc_parity_tools
                from .studios.hard_surface.ops import has_active_node_preview
                if action == "hs_cutter_add":
                    cutters = [o for o in sel if o != obj and o.type == "MESH"]
                    if obj is None or obj.type != "MESH" or not cutters:
                        return (False, "warn", rpt_(_MSG_NEED_CUTTER), "")
                    cmode = str(p.get("cutter_mode") or "DIFFERENCE").upper()
                    rec = None
                    for cut in cutters:
                        rec = apply_dcc_parity_tools(ctx, {
                            "kind": "dcc_parity_tools", "target": None,
                            "parameters": {"operation": "CUTTER_ADD", "target_object": obj.name, "cutter": cut.name, "cutter_mode": cmode, "auto_bevel": True},
                        })
                        if not rec.get("ok"):
                            break
                    lbl = iface_("Live Boolean Cutter")
                elif action == "hs_cutter_apply":
                    if obj is None or obj.type != "MESH":
                        return (False, "warn", rpt_(_MSG_NO_MESH), "")
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": {"operation": "CUTTER_APPLY", "target_object": obj.name},
                    })
                    lbl = iface_("Apply Cutters")
                elif action == "hs_mod_top":
                    if obj is None:
                        return (False, "warn", rpt_(_MSG_NO_MESH), "")
                    if not obj.modifiers:
                        return (False, "warn", rpt_(_MSG_NO_MODS), "")
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": {"operation": "MODIFIER_MOVE", "target_object": obj.name, "modifier_name": obj.modifiers[-1].name, "modifier_move": "TOP"},
                    })
                    lbl = iface_("Modifier -> Top")
                elif action == "hs_basepoint_snap":
                    targets = [o.name for o in (sel or ([obj] if obj is not None else []))]
                    if not targets:
                        return (False, "warn", rpt_(_MSG_NO_OBJ), "")
                    anchor = obj if obj is not None else sel[0]
                    src_pt = [float(v) for v in anchor.matrix_world.translation]
                    cur_pt = [float(v) for v in ctx.scene.cursor.location]
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": {"operation": "MOVE_BY_BASEPOINT", "target_objects": targets, "source_point": src_pt, "target_point": cur_pt},
                    })
                    lbl = iface_("Basepoint Snap")
                elif action == "apply_mods_shapes":
                    if obj is None or obj.type != "MESH":
                        return (False, "warn", rpt_(_MSG_NO_MESH), "")
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": {"operation": "APPLY_MODIFIERS_KEEP_SHAPE_KEYS", "target_object": obj.name},
                    })
                    lbl = iface_("Apply Modifiers Keeping Shape Keys")
                else:
                    currently_on = has_active_node_preview()
                    np_params = {
                        "operation": "NODE_PREVIEW",
                        "enabled": bool(p["enabled"]) if "enabled" in p else (not currently_on),
                    }
                    if p.get("material_name"):
                        np_params["material_name"] = str(p["material_name"])
                    if "force_preview" in p:
                        np_params["force_preview"] = bool(p["force_preview"])
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": np_params,
                    })
                    if rec.get("ok") and np_params["enabled"] and not (rec.get("measured") or {}).get("preview_active"):
                        return (False, "warn", iface_("Node Wrangler is active; disable it or use Node Wrangler preview."), "")
                    lbl = iface_("Restored Material Output") if not np_params["enabled"] else iface_("Shader Node Preview")
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_PARITY_OK, tool=lbl), "")
            if action in {"preserve_uvs", "soft_heatmap", "surface_inspect", "surface_clear"}:
                from .studios.dcc_parity.ops import apply_dcc_parity_tools
                if action == "preserve_uvs":
                    rec = apply_dcc_parity_tools(ctx, {
                        "kind": "dcc_parity_tools", "target": None,
                        "parameters": {"operation": "PRESERVE_UVS", "enabled": bool(p.get("preserve_uvs", True)), "keep_connected": True},
                    })
                    lbl = iface_("Preserve UVs")
                else:
                    if obj is None or obj.type != "MESH":
                        return (False, "warn", rpt_(_MSG_NO_MESH), "")
                    if action == "soft_heatmap":
                        rec = apply_dcc_parity_tools(ctx, {
                            "kind": "dcc_parity_tools", "target": None,
                            "parameters": {"operation": "SOFT_SELECTION_HEATMAP", "target_object": obj.name, "enabled": True, "soft_radius": max(0.1, sz * 0.5)},
                        })
                        lbl = iface_("Soft Selection Heatmap")
                    else:
                        imode = "CLEAR" if action == "surface_clear" else str(p.get("inspect_mode") or "ZEBRA_STRIPES")
                        rec = apply_dcc_parity_tools(ctx, {
                            "kind": "dcc_parity_tools", "target": None,
                            "parameters": {"operation": "SURFACE_INSPECTION", "target_object": obj.name, "inspection_mode": imode},
                        })
                        lbl = iface_("Surface Inspection")
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_PARITY_OK, tool=lbl), "")
            if action in {"subd_audit", "subd_reconstruct", "subd_holding", "subd_bevel_wt", "subd_crease", "subd_convert_bevel"}:
                from .studios.subd_cage.ops import apply_subd_cage_ops
                if obj is None or obj.type != "MESH":
                    return (False, "warn", rpt_(_MSG_NO_MESH), "")
                subd_bw = float(p.get("subd_bevel_width", 0.008))
                subd_es = str(p.get("subd_edge_support") or "BEVEL_WEIGHT")
                op_map = {
                    "subd_audit": ("AUDIT", {"target_object": obj.name}),
                    "subd_reconstruct": ("RECONSTRUCT_CAGE", {"target_object": obj.name, "target_faces": int(p.get("subd_faces", 1500)), "edge_support": subd_es, "bevel_width_m": subd_bw, "holding_offset_m": float(p.get("holding_offset", 0.015)), "dry_run": False}),
                    "subd_holding": ("ADD_HOLDING_LOOPS", {"target_object": obj.name, "holding_offset_m": float(p.get("holding_offset", 0.015)), "dry_run": False}),
                    "subd_bevel_wt": ("SET_BEVEL_WEIGHT", {"target_object": obj.name, "bevel_width_m": subd_bw, "dry_run": False}),
                    "subd_crease": ("SET_CREASE", {"target_object": obj.name, "dry_run": False}),
                    "subd_convert_bevel": ("CONVERT_BAKED_BEVEL", {"target_object": obj.name, "bevel_width_m": subd_bw, "dry_run": False}),
                }
                sop, sparams = op_map[action]
                rec = apply_subd_cage_ops(ctx, {"kind": "subd_cage_ops", "target": None, "parameters": {"operation": sop, **sparams}})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                m = rec.get("measured") or {}
                if action == "subd_audit":
                    st = (m.get("subd_stack") or {}).get("gpu_subdivision_status", "NO_SUBSURF")
                    title = iface_("SubD Score {s}/100 · {q:.0%} quads · {ng} curved N-gons", s=int(m.get("subd_score", 0)), q=float(m.get("quad_ratio", 0.0)), ng=int(m.get("curved_ngons", 0)))
                    body = iface_("GPU SubD: {st} · Poles 6+: {p6} · Unsupported sharp: {us}", st=st, p6=int((m.get("poles") or {}).get("6+", 0)), us=int(m.get("unsupported_sharp_edges", 0)))
                    return (True, "info", title, body)
                if action == "subd_reconstruct":
                    title = iface_("Rebuilt SubD Cage ({m}): {f0} → {f1} faces ({r:.0f}% saved)", m=str(m.get("method", "")), f0=int(m.get("faces_before", 0)), f1=int(m.get("faces_after_cage", 0)), r=float(m.get("reduction_pct", 0.0)))
                    body = iface_("Score {s0} → {s1}/100 · GPU SubD: {st}", s0=int(m.get("subd_score_before", 0)), s1=int(m.get("subd_score_after", 0)), st=str(m.get("gpu_subdivision_status", "")))
                    return (True, "success", title, body)
                if not rec.get("scene_changed"):
                    return (True, "warn", iface_("No sharp edges matched on '{name}' ({op}) — nothing changed.", name=obj.name, op=sop), "")
                title = iface_("Updated SubD Cage ({op}) on '{name}'.", op=sop, name=obj.name)
                return (True, "success", title, "")
            if action in {"urban_road", "urban_facade", "urban_grade"}:
                from .studios.roads_facades.ops import apply_roads_facades_ops

                if action == "urban_road":
                    existing = ctx.scene.objects.get("Angelo_Road_Network")
                    if existing is not None and existing.get("angelo_roads_graph_v1"):
                        req = {"operation": "REBUILD", "network_name": existing.name}
                    else:
                        req = {
                            "operation": "BUILD_ROADS",
                            "nodes": [{"id": "n0", "position": [-12, 0, 0]}, {"id": "n1", "position": [0, 0, 0]}, {"id": "n2", "position": [12, 0, 0]}, {"id": "n3", "position": [0, 12, 0]}],
                            "edges": [{"id": "e0", "start": "n0", "end": "n1"}, {"id": "e1", "start": "n1", "end": "n2"}, {"id": "e2", "start": "n1", "end": "n3"}],
                        }
                elif action == "urban_facade":
                    req = {"operation": "BIND_FACADE", "footprint": [[0, 0], [10, 0], [10, 8], [0, 8]], "floors": 4}
                else:
                    if obj is None or obj.type != "MESH" or obj.name == "Angelo_Road_Network":
                        return (False, "warn", iface_("Select a terrain mesh first (not the road network)."), "")
                    req = {"operation": "GRADE", "terrain_object": obj.name}
                rec = apply_roads_facades_ops(ctx, {"kind": "roads_facades_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                m = rec.get("measured") or {}
                warns = rec.get("warnings") or []
                warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
                if action == "urban_road":
                    title = iface_("Roads: built {e} edges (max grade {g:.1f}%).", e=int(m.get("edges_built", 0)), g=float(m.get("max_grade_pct", 0.0)))
                elif action == "urban_facade":
                    title = iface_("Facade: {f} floors, {b} bays (max stretch {s:.1f}%).", f=int(m.get("floors", 0)), b=int(m.get("total_bays", 0)), s=float(m.get("max_stretch_pct", 0.0)))
                else:
                    title = iface_("Graded '{name}': cut {c:.1f} m³, fill {f:.1f} m³.", name=str(m.get("terrain") or obj.name), c=float(m.get("cut_m3", 0.0)), f=float(m.get("fill_m3", 0.0)))
                return (True, ("warn" if warn_body else "success"), title, warn_body)
            if action in {"crowd_create", "crowd_update", "crowd_sim_rvo", "crowd_realize", "crowd_export", "crowd_remove"}:
                from .studios.crowd_studio.ops import apply_crowd_studio_ops
                from .studios.crowd_studio.host import read_crowd_spec
                from .studio_command_palette import resolve_project_output_dir

                fm = str(p.get("crowd_formation") or "AUDIENCE").upper()
                crowd_o = obj if (obj is not None and read_crowd_spec(obj) is not None) else next(
                    (o for o in ctx.scene.objects if read_crowd_spec(o) is not None), None
                )
                if action == "crowd_create":
                    req = {
                        "operation": "CREATE_CROWD",
                        "formation": fm,
                        "count": int(p.get("crowd_count", 80)),
                        "rows": int(p.get("crowd_rows", 8)),
                        "columns": int(p.get("crowd_cols", 10)),
                        "radius": float(p.get("crowd_radius", 6.0)),
                        "clip": str(p.get("crowd_clip") or "IDLE"),
                        "speed": float(p.get("crowd_speed", 1.35)),
                        "palette": str(p.get("crowd_palette") or "CASUAL"),
                        "teams": int(p.get("crowd_teams", 1)),
                        "viewport_fraction": float(p.get("crowd_vp_frac", 1.0)),
                        "cull": bool(p.get("crowd_cull", True)),
                    }
                    if obj is not None and obj.type == "MESH" and read_crowd_spec(obj) is None and not obj.get("angelo_road_network_v1"):
                        req["surface"] = obj.name
                        if fm == "WEIGHT_PAINT":
                            vg = getattr(obj.vertex_groups, "active", None)
                            if vg is None:
                                return (False, "warn", iface_("Select a mesh with an active vertex group for Weight Paint crowds."), "")
                            req["weight_group"] = vg.name
                    elif fm == "WEIGHT_PAINT":
                        return (False, "warn", iface_("Select a mesh with an active vertex group for Weight Paint crowds."), "")
                    if obj is not None and obj.type == "CURVE" and fm == "FOLLOW_CURVE":
                        req["path"] = obj.name
                    if fm == "SIDEWALK":
                        road_o = obj if (obj is not None and obj.get("angelo_road_network_v1")) else ctx.scene.objects.get("Angelo_Road_Network")
                        if road_o is not None:
                            req["path"] = road_o.name
                elif action == "crowd_update":
                    if crowd_o is None:
                        return (False, "warn", iface_("Create a crowd first."), "")
                    dirty_fields = set(p.get("crowd_dirty") or ())
                    all_card_vals = {
                        "formation": fm,
                        "count": int(p.get("crowd_count", 80)),
                        "rows": int(p.get("crowd_rows", 8)),
                        "columns": int(p.get("crowd_cols", 10)),
                        "radius": float(p.get("crowd_radius", 6.0)),
                        "clip": str(p.get("crowd_clip") or "IDLE"),
                        "speed": float(p.get("crowd_speed", 1.35)),
                        "palette": str(p.get("crowd_palette") or "CASUAL"),
                        "teams": int(p.get("crowd_teams", 1)),
                        "viewport_fraction": float(p.get("crowd_vp_frac", 1.0)),
                        "cull": bool(p.get("crowd_cull", True)),
                    }
                    req = {"operation": "UPDATE_CROWD", "crowd": crowd_o.name}
                    for fk in (dirty_fields if dirty_fields else set(all_card_vals.keys())):
                        if fk in all_card_vals:
                            req[fk] = all_card_vals[fk]
                elif action == "crowd_sim_rvo":
                    if crowd_o is not None:
                        req = {"operation": "SIMULATE_RVO", "crowd": crowd_o.name, "speed": float(p.get("crowd_speed", 1.35))}
                        if obj is not None and obj.type == "MESH" and obj != crowd_o:
                            req["surface"] = obj.name
                    else:
                        if obj is None or obj.type != "MESH":
                            return (False, "warn", iface_("Select a terrain mesh first for RVO2 crowd simulation."), "")
                        req = {
                            "operation": "CREATE_CROWD", "formation": "RVO2_SIM", "surface": obj.name,
                            "count": min(2000, int(p.get("crowd_count", 48))),
                            "speed": float(p.get("crowd_speed", 1.35)),
                            "palette": str(p.get("crowd_palette") or "CASUAL"),
                        }
                elif action == "crowd_realize":
                    if crowd_o is None:
                        return (False, "warn", iface_("No crowd selected to realize."), "")
                    req = {"operation": "REALIZE", "crowd": crowd_o.name}
                elif action == "crowd_export":
                    if crowd_o is None:
                        return (False, "warn", iface_("No crowd selected to export."), "")
                    from .v300_path_guard import safe_filename
                    out_dir = str(resolve_project_output_dir(f"Exports/Crowds/{safe_filename(crowd_o.name)}"))
                    req = {"operation": "EXPORT_CROWD", "crowd": crowd_o.name, "output_dir": out_dir, "engine": "ALL", "overwrite": True}
                else:
                    if crowd_o is None:
                        return (False, "warn", iface_("No crowd selected to remove."), "")
                    req = {"operation": "REMOVE", "crowd": crowd_o.name}
                rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_("Procedural Crowds"))
                m = rec.get("measured") or {}
                if action == "crowd_export":
                    return (True, "success", iface_("Exported crowd ({n} files).", n=int(m.get("files_written", 0))), str(m.get("output_dir", "")))
                if action == "crowd_realize":
                    return (True, "success", iface_("Realized {n} crowd agents.", n=int(m.get("realized_count", 0))), "")
                if action == "crowd_remove":
                    return (True, "success", iface_("Removed crowd '{name}'.", name=str(m.get("removed_crowd", ""))), "")
                return (True, "success", iface_("Crowd '{name}': {n:,} agents ({fm}).", name=str(m.get("crowd_object", "")), n=int(m.get("agent_count", 0)), fm=str(m.get("formation", fm))), "")
            if action == "rail_sweep":
                pd.apply_modular_rail_sweep(ctx, {
                    "kind": "modular_rail_sweep", "target": None,
                    "parameters": {
                        "path_points": [[0.0, 0.0, 0.0], [max(1.0, sz * 2.5), 0.0, 0.0], [max(1.0, sz * 2.5), max(1.0, sz * 2.5), 0.0]],
                        "rail_name": "Angelo_ModularRail", "segment_length_m": max(0.3, sz * 0.6),
                        "rail_height_m": max(0.3, sz * 0.75), "rail_thickness_m": 0.08,
                        "post_radius_m": 0.07, "corner_angle_deg": 25.0, "add_end_caps": True,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            if obj is None and not sel:
                return (False, "warn", rpt_(_MSG_NO_OBJ), "")
            if action == "group_sel":
                grp_op = "OPEN_GROUP" if (grp_open and obj is not None and obj.get("angelo_is_group")) else "GROUP_SELECTION"
                ps.apply_scene_group_object(ctx, {
                    "kind": "scene_group_object", "target": None,
                    "parameters": {"operation": grp_op, "group_name": obj.name if grp_op == "OPEN_GROUP" else "Angelo_Group",
                                   "member_objects": [o.name for o in (sel or [obj])],
                                   "pivot": [0.0, 0.0, 0.0], "center_pivot": True,
                                   "modifier_type": "BEVEL", "modifier_params": {}},
                })
            elif action == "live_prim":
                if obj is None or obj.type != "MESH":
                    return (False, "warn", rpt_(_MSG_NO_MESH), "")
                ps.apply_live_primitive_update(ctx, obj, {
                    "kind": "live_primitive_update", "target": None,
                    "parameters": {"primitive_type": prim_type, "size": sz, "radius": sz * 0.4, "minor_radius": sz * 0.14,
                                   "depth": sz * 0.93, "segments": segs, "rings": max(6, segs // 2), "teeth": max(6, segs // 2),
                                   "steps": max(4, segs // 3), "smooth_shade": True},
                })
            elif action in {"quad_chamfer", "weighted_normals"}:
                if obj is None or obj.type != "MESH":
                    return (False, "warn", rpt_(_MSG_NO_MESH), "")
                pd.apply_edit_poly_stack(ctx, obj, {
                    "kind": "edit_poly_stack", "target": obj.name,
                    "parameters": {
                        "operation": "QUAD_CHAMFER" if action == "quad_chamfer" else "WEIGHTED_NORMALS",
                        "selection_name": "EdgeSel_01", "selection_criteria": "SHARP_EDGES",
                        "angle_deg": 35.0, "chamfer_width_m": ch_w,
                        "chamfer_segments": max(1, min(8, segs // 10)),
                        "extrude_distance_m": 0.15, "keep_sharp": True,
                    },
                })
            elif action == "sync_mods":
                if obj is None or len(sel) < 2:
                    return (False, "warn", rpt_(_MSG_NEED_TWO), "")
                targets = [o.name for o in sel if o != obj]
                if not targets:
                    return (False, "warn", rpt_(_MSG_NEED_TWO), "")
                ps.apply_instanced_modifier_sync(ctx, {
                    "kind": "instanced_modifier_sync", "target": None,
                    "parameters": {"operation": "LINK_MODIFIER", "source_object": obj.name,
                                   "target_objects": targets},
                })
            elif action == "offset_spline":
                if obj is None or obj.type != "CURVE":
                    return (False, "warn", rpt_(_MSG_NO_CURVE), "")
                if abs(twist) > 1e-3:
                    prof = next((o for o in sel if o != obj and o.type == "CURVE"), None)
                    if prof is None:
                        prof = ctx.scene.objects.get("Angelo_SweepProfile")
                        if prof is None or prof.type != "CURVE":
                            cd = bpy.data.curves.new("Angelo_SweepProfile_Curve", type="CURVE")
                            cd.dimensions = "2D"
                            sp = cd.splines.new("POLY")
                            sp.points.add(3)
                            for pt_i, (px, py) in enumerate(((-0.04, -0.04), (0.04, -0.04), (0.04, 0.04), (-0.04, 0.04))):
                                sp.points[pt_i].co = (px, py, 0.0, 1.0)
                            sp.use_cyclic_u = True
                            prof = bpy.data.objects.new("Angelo_SweepProfile", cd)
                            ctx.scene.collection.objects.link(prof)
                    sp_params = {"operation": "SWEEP", "sweep_profile_object": prof.name, "sweep_twist_deg": twist}
                else:
                    off_d = float(p.get("offset_distance", 0.002 if sz < 0.05 else 0.15))
                    sp_params = {"operation": "OFFSET_OUTLINE", "offset_distance": off_d}
                sp_ops.apply_spline_pro_ops(ctx, obj, {
                    "kind": "spline_pro_ops", "target": None, "parameters": sp_params,
                })
            else:
                return (False, "warn", rpt_(_MSG_NO_OBJ), "")
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_pro_scene_card(bpy.types.Operator):
    """Open the Scene Groups, Primitives & Splines card"""

    bl_idname = "angelo.pro_scene_card"
    bl_label = "Scene Groups, Primitives & Splines"
    bl_description = "Open the Scene Groups, Primitives, Hard-Surface Quick-Stack & DCC Parity card"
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
        src = _ProSceneSource(scope)
        card = card_mod.ProSceneCard(src)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_crowd_create(bpy.types.Operator):
    """Create a Procedural Crowd Studio system in the active scene"""

    bl_idname = "angelo.crowd_create"
    bl_label = "Create Procedural Crowd"
    bl_description = "Generate a Geometry Nodes instanced crowd with looping actors, teams, and culling"
    bl_options = {"REGISTER", "UNDO"}

    formation: bpy.props.StringProperty(default="AUDIENCE", options={"SKIP_SAVE"})
    count: bpy.props.IntProperty(default=80, min=1, max=10000, options={"SKIP_SAVE"})

    def execute(self, context):
        from .studios.crowd_studio.ops import apply_crowd_studio_ops
        from types import SimpleNamespace

        obj = getattr(context, "active_object", None)
        req = {"operation": "CREATE_CROWD", "formation": str(self.formation or "AUDIENCE").upper(), "count": int(self.count)}
        if obj is not None and obj.type == "MESH" and not obj.get("angelo_road_network_v1") and not obj.get("angelo_crowd_spec_v1"):
            req["surface"] = obj.name
        elif obj is not None and obj.type == "CURVE" and req["formation"] == "FOLLOW_CURVE":
            req["path"] = obj.name
        ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
        rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": req})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "Crowd creation failed"))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        self.report({"INFO"}, rpt_("Created crowd '{name}' ({count} agents)", name=m.get("crowd_object"), count=m.get("agent_count", 0)))
        return {"FINISHED"}


class ANGELO_OT_crowd_from_roads(bpy.types.Operator):
    """Populate Procedural Roads sidewalks with opposing pedestrian crowd lanes"""

    bl_idname = "angelo.crowd_from_roads"
    bl_label = "Populate Road Sidewalks"
    bl_description = "Create a walking pedestrian crowd directly on Angelo Road Network sidewalks"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from .studios.crowd_studio.ops import apply_crowd_studio_ops
        from types import SimpleNamespace

        obj = getattr(context, "active_object", None)
        road_nm = obj.name if (obj is not None and obj.get("angelo_road_network_v1")) else "Angelo_Road_Network"
        ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
        rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": {
            "operation": "CREATE_CROWD", "formation": "SIDEWALK", "path": road_nm, "count": 80,
        }})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "Sidewalk crowd failed"))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        self.report({"INFO"}, rpt_("Created sidewalk crowd '{name}' ({count} pedestrians)", name=m.get("crowd_object"), count=m.get("agent_count", 0)))
        return {"FINISHED"}


class ANGELO_OT_crowd_sim_rvo(bpy.types.Operator):
    """Run GPU/CPU RVO2 NavMesh crowd simulation on the active terrain or crowd"""

    bl_idname = "angelo.crowd_sim_rvo"
    bl_label = "Simulate RVO2 Crowd"
    bl_description = "Build walkable slope NavMesh, flow fields, and GPU/CPU RVO2 collision-free pedestrian crowd"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from .studios.crowd_studio.ops import apply_crowd_studio_ops
        from .studios.crowd_studio.host import read_crowd_spec
        from types import SimpleNamespace

        obj = getattr(context, "active_object", None)
        ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
        if obj is not None and read_crowd_spec(obj) is not None:
            req = {"operation": "SIMULATE_RVO", "crowd": obj.name}
        elif obj is not None and obj.type == "MESH":
            req = {"operation": "CREATE_CROWD", "formation": "RVO2_SIM", "surface": obj.name, "count": 48}
        else:
            self.report({"ERROR"}, rpt_("Select a terrain mesh or existing crowd first."))
            return {"CANCELLED"}
        rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": req})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "RVO2 simulation failed"))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        self.report({"INFO"}, rpt_("RVO2 crowd '{name}' ({count} agents)", name=m.get("crowd_object"), count=m.get("agent_count", 0)))
        return {"FINISHED"}


class ANGELO_OT_crowd_realize(bpy.types.Operator):
    """Realize visible crowd instances into editable mesh objects"""

    bl_idname = "angelo.crowd_realize"
    bl_label = "Realize Crowd Instances"
    bl_description = "Convert crowd instances at current frame to editable objects preserving Instancer colors"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from .studios.crowd_studio.ops import apply_crowd_studio_ops
        from types import SimpleNamespace

        ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
        rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": {"operation": "REALIZE"}})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "Realize failed"))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        self.report({"INFO"}, rpt_("Realized {count} crowd objects", count=m.get("realized_count", 0)))
        return {"FINISHED"}


class ANGELO_OT_crowd_export(bpy.types.Operator):
    """Export engine-ready glTF + VAT + binary crowd tracks"""

    bl_idname = "angelo.crowd_export"
    bl_label = "Export Crowd Package (VAT/glTF)"
    bl_description = "Export crowd.json, agents.csv, tracks.bin, actor .glb, VAT EXR textures, and engine shaders"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from .studios.crowd_studio.ops import apply_crowd_studio_ops, _find_crowd_obj
        from .studio_command_palette import resolve_project_output_dir
        from .v300_path_guard import safe_filename
        from types import SimpleNamespace

        ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
        crowd_o = _find_crowd_obj(ctx, context.scene, None, mutating=False)
        slug = safe_filename(crowd_o.name) if crowd_o is not None else "Angelo_Crowd"
        out_dir = str(resolve_project_output_dir(f"Exports/Crowds/{slug}"))
        req = {"operation": "EXPORT_CROWD", "output_dir": out_dir, "engine": "ALL", "overwrite": True}
        if crowd_o is not None:
            req["crowd"] = crowd_o.name
        rec = apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "target": None, "parameters": req})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "Crowd export failed"))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        self.report({"INFO"}, rpt_("Exported crowd to {output_dir} ({count} files)", output_dir=m.get("output_dir"), count=m.get("files_written", 0)))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_pro_scene_card,
    ANGELO_OT_crowd_create,
    ANGELO_OT_crowd_from_roads,
    ANGELO_OT_crowd_sim_rvo,
    ANGELO_OT_crowd_realize,
    ANGELO_OT_crowd_export,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "pro_scene", TITLE, WHY, glyph=GLYPH, order=70,
        operator="angelo.pro_scene_card", owner="pro_scene_ui", opens="card",
        keywords=("group", "primitive", "spline", "chamfer", "preserve uvs", "soft selection", "heatmap", "zebra", "curvature", "draft angle", "dcc parity", "subd", "low lod", "holding loops", "crease", "bevel weight", "bought asset", "retopo", "crowd", "pedestrians", "audience", "stadium", "sidewalk", "rvo2"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("pro_scene")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
