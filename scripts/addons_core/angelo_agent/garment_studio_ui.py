# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment Studio card launcher, live scene bridge, and + menu / F3 registration
(``GarmentStudioCard`` via ``angelo.garment_studio_card``)."""

import contextlib
import json

import bpy

from . import (
    card_identity, card_keep_clear as keep, garment_pattern_ops as pat_ops,
    garment_sewing_section as sew_sec, garment_studio_card as card_mod, garment_studio_ops as ops, live_windows,
)
from .cloth_refit_weights import find_body_armature
from .display_text import operator_reason
from .garment_pattern_graph_spec import PATTERN_GRAPH_PROP
from .garment_studio_spec import GARMENT_BLOCK_LIBRARY, PATTERN_META_PROP
from .ui_text import iface_, n_, plural_
from .studios.flex_folds import card_section as flex_sec, gizmos as flex_giz, operators as flex_ops_ui
from .studios.parametric_character import card_section as param_sec
from .studios.yarn_tailoring import card_section as tailor_sec
from .wrinkle_maps_spec import WRINKLE_MOD_NAME, WRINKLE_PACK_PROP

TITLE = n_("Garment Studio")
WHY = n_("Draft 2D patterns, sew and drape cloth physics, bake wrinkle maps, and polish stylized garments")
GLYPH = "garment_studio"
FAILED = n_("Garment Studio action could not run")
DRAFT_DONE = n_("Drafted {name}: {quads} quads ({tris} tris)")
DRAPE_DONE = n_("Draped {name}: {clips} body clips")
FINAL_DONE = n_("Finalized {name}: {quads} quads, metric UVs & smooth normals")
TRIM_DONE = n_("Styled {name}: {tris} tris, shader {mat}")
DRAW_STARTED = n_("Click points on the avatar surface to draw a panel, then press Enter")
FOLDS_STARTED = n_("Sketch Peak (P) or Valley (V) fold lines on the mesh, then press Enter")
FOLDS_DONE = n_("Applied planar folds to {name}: {bevels} beveled faces")
WRINKLES_DONE = n_("Dynamic wrinkle maps ready on {name}: {imgs} maps ({res}px)")
WRINKLES_EXPORT_STARTED = n_("Choose an export folder for the dynamic wrinkle texture pack")
IMPORT_PATTERN_STARTED = n_("Choose a DXF-AAMA (.dxf) or SVG (.svg) pattern file to import")
EXPORT_PATTERN_STARTED = n_("Choose a DXF-AAMA (.dxf) or SVG (.svg) path to export the 2D pattern")
EXTRACT_DONE = n_("Extracted {islands} and {seams}")
PATTERN_EDIT_DONE = n_("Applied {op} on {name}")
ARRANGE_DONE = n_("Arranged {name} onto {region} guide")
LIVE_DRAPE_STARTED = n_("Live Drape active: LMB grab, Shift+LMB smooth, P pin, Enter commit")
EASE_DONE = n_("Height {h} mm | Chest ease {c} mm | Waist ease {w} mm")
DIAG_DONE = n_("Max stretch {s}x | {pen} body penetrating verts")
RETOPO_DONE = n_("2D Flat Retopo: {step} complete")
PROC_DONE = n_("Applied {step}")
DAT_SIM_DONE = n_("{frames} frames · Peak stretch {peak_stretch_ratio}× at frame {peak_stretch_frame}")
IPC_SIM_DONE = n_("Exact IPC {frames} frames · {device} · {cross} crossings · {unsolved} unsolved")
IPC_RESET_DONE = n_("Restored pre-simulation rest pose on {name}")
_MEASURED_TO_KES = {
    "MEASURED_COTTON": "COTTON_POPLIN", "MEASURED_DENIM": "HEAVY_DENIM", "MEASURED_JERSEY": "COTTON_JERSEY",
    "MEASURED_SILK": "SILK_CHIFFON", "MEASURED_LEATHER": "FAUX_LEATHER", "MEASURED_RUBBER": "TECHNICAL_NYLON",
}
SWAPPED_ROLES = n_("Swapped Body and Active Garment")
CLEARED_DIAG = n_("Cleared cloth diagnosis overlay")
SHELL_DONE = n_("Extracted Body Shell '{name}' as active garment")

_PROC_LABELS = {
    "body_shell": card_mod.BODY_SHELL, "proc_edge_grow": card_mod.PROC_EDGE_GROW,
    "proc_zipper": card_mod.PROC_ZIPPER, "proc_rips": card_mod.PROC_RIPS,
    "proc_hide_body": card_mod.PROC_HIDE_BODY, "proc_sew_gather": card_mod.SEW_GATHER_FOLDS,
}
_RETOPO_LABELS = {
    "retopo_prepare": card_mod.RETOPO_PREPARE, "retopo_build": card_mod.RETOPO_BUILD,
    "retopo_sync": card_mod.RETOPO_SYNC, "retopo_finalize": card_mod.RETOPO_FINALIZE, "retopo_bake_maps": card_mod.RETOPO_BAKE_MAPS,
}
_PATTERN_EDIT_LABELS = dict(card_mod.PATTERN_EDIT_CHOICES)
_REGION_LABELS = {
    "AUTO": n_("Auto"), "TORSO": n_("Torso"), "NECK": n_("Neck"),
    "ARM_L": n_("Left Arm"), "ARM_R": n_("Right Arm"),
    "LEG_L": n_("Left Leg"), "LEG_R": n_("Right Leg"), "GROUND": n_("Ground"),
}


def _wrinkle_status(obj):
    if obj is None or obj.type != "MESH" or obj.data is None:
        return False, 0
    has_tension = WRINKLE_MOD_NAME in obj.modifiers
    raw = obj.data.get(WRINKLE_PACK_PROP) or obj.get(WRINKLE_PACK_PROP)
    if not raw:
        return has_tension, 0
    try:
        meta = json.loads(str(raw))
        textures = meta.get("textures") or meta.get("maps") or {}
        return has_tension, sum(1 for v in textures.values() if v)
    except (ValueError, TypeError):
        return has_tension, 0


def _detect_body_and_garment(view_layer):
    if view_layer is None: return None, None
    raw_sel = [o for o in view_layer.objects if o.type == "MESH" and o.library is None and o.select_get(view_layer=view_layer)]
    active = getattr(view_layer.objects, "active", None)
    if active is not None and active.type == "MESH" and active.library is None and active not in raw_sel: raw_sel.insert(0, active)
    if not raw_sel: return None, None
    selected, extra_props = tailor_sec.resolve_garment_selection_objects(raw_sel, view_layer)
    if not selected: return None, None
    selected.sort(key=lambda o: o == active)
    garments = [o for o in selected if o.data is not None and (PATTERN_META_PROP in o.data or PATTERN_GRAPH_PROP in o.data or param_sec.is_param_garment(o) or any(k in o.data for k in extra_props))]
    rigged = [o for o in selected if find_body_armature(o) is not None and o not in garments]
    body = rigged[0] if rigged else next((o for o in selected if o not in garments), None)
    garment = garments[-1] if garments else next((o for o in reversed(selected) if o != body), None)
    return body, garment


class Live:
    """Reads live scene state and dispatches Undoable Garment Studio operators in the bound scene."""

    def __init__(self, body, garment, scope=None):
        self._body = card_identity.Ref(body)
        self._garment = card_identity.Ref(garment)
        self._manual_sel_sig = None
        self.card = None
        self.scope = scope

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    @staticmethod
    def _sel_sig(layer):
        if layer is None:
            return ()
        sel = tuple(sorted(o.name for o in layer.objects if o.type == "MESH" and o.select_get(view_layer=layer)))
        act = getattr(layer.objects, "active", None)
        return sel, (act.name if act is not None else "")

    def _resolve(self, layer):
        body, garment = self._body.get(), self._garment.get()
        if not (body is not None and body.type == "MESH" and (layer is None or layer.objects.get(body.name) == body)): body = None
        if not (garment is not None and garment.type == "MESH" and (layer is None or layer.objects.get(garment.name) == garment)): garment = None
        cur_sig = self._sel_sig(layer)
        if self._manual_sel_sig is not None and cur_sig == self._manual_sel_sig:
            return body, (None if (body is not None and garment == body) else garment)
        self._manual_sel_sig = None
        live_b, live_g = _detect_body_and_garment(layer)
        if live_b is not None and (body is None or (live_g is not None and live_b != body)):
            self._body, body = card_identity.Ref(live_b), live_b
        if live_g is not None:
            self._garment, garment = card_identity.Ref(live_g), live_g
        return body, (None if (body is not None and garment == body) else garment)

    def snapshot(self):
        _w, _s, layer = self._scene_and_layer()
        body, garment = self._resolve(layer)
        tracked = [o for o in (body, garment) if o is not None]
        screen = keep.view_screen(tracked) if tracked else keep.NOTHING
        target = garment or body
        tris = sum(max(1, len(p.vertices) - 2) for p in garment.data.polygons) if garment is not None else 0
        has_tension, map_count = _wrinkle_status(target)
        has_flex, flex_info = flex_sec.read_flex_snapshot(target)
        badge = ""
        try:
            from .ipc_physics_bridge import ipc_backend_info
            ipc_info = ipc_backend_info()
            if ipc_info.get("available"):
                if ipc_info.get("has_metal"): badge = iface_(n_("Metal GPU · {name}"), name=ipc_info.get("gpu_name") or "Apple Silicon")
                elif ipc_info.get("has_cuda"): badge = iface_(n_("CUDA GPU · {name}"), name=ipc_info.get("gpu_name") or "NVIDIA")
                else: badge = iface_(n_("CPU SIMD · Exact IPC"))
        except Exception:
            badge = ""
        if not badge:
            try:
                from .deformable_native_bridge import native_backend_info
                bi = native_backend_info()
                if bi.get("available"): badge = iface_(n_("Metal GPU · {name}"), name=bi["device_name"]) if bi.get("has_metal") else bi.get("device_name", "")
            except Exception:
                badge = ""
        active_obj = getattr(layer.objects, "active", None) if layer is not None else None
        ts = tailor_sec.read_tailoring_snapshot(garment, scene=_s, active_obj=active_obj)
        return card_mod.Snapshot(
            body_name=body.name if body is not None else "", garment_name=garment.name if garment is not None else "",
            tri_count=tris, has_live_tension=has_tension, wrinkle_map_count=map_count,
            has_flex_folds=has_flex, flex_info=flex_info, has_yarn_weave=tailor_sec.has_active_yarn_weave(garment),
            has_finished_view=tailor_sec.has_active_finished_view(garment), has_coarse_backup=tailor_sec.has_saved_coarse_backup(garment),
            is_pleated=ts["is_pleated"], has_sweep=ts["has_sweep"], has_sweep_grid=ts["has_sweep_grid"],
            sweep_summary=ts["sweep_summary"], sweep_choices=ts["sweep_choices"], sweep_active_variant=ts["sweep_active_variant"],
            compute_badge=badge, keep_clear=screen,
        )

    def apply(self, action, options, host):
        from . import card_scene

        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        body, garment = self._resolve(layer)
        if action == "spawn_mannequin":
            bpy.ops.angelo.ref_sandbox_quick_mannequin("EXEC_DEFAULT")
            if layer is not None and getattr(layer.objects, "active", None) is not None:
                self._body, self._manual_sel_sig = card_identity.Ref(layer.objects.active), self._sel_sig(layer)
            return True, card_mod.SUCCESS_KIND, iface_(n_("Spawned rigged studio mannequin")), ""
        if action == "open_ref_sandbox":
            if host is not None and hasattr(host, "close"): host.close("done")
            bpy.ops.angelo.ref_sandbox_card("EXEC_DEFAULT")
            return True, card_mod.INFO_KIND, "", ""
        if action == "swap_roles":
            if body is None and garment is None: return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_BODY_HINT), ""
            self._body, self._garment, self._manual_sel_sig = card_identity.Ref(garment), card_identity.Ref(body), self._sel_sig(layer)
            return True, card_mod.INFO_KIND, iface_(SWAPPED_ROLES), ""
        if action == "clear_diagnosis":
            bpy.ops.angelo.garment_diagnose("EXEC_DEFAULT", clear_overlay=True)
            return True, card_mod.INFO_KIND, iface_(CLEARED_DIAG), ""
        _garment_only = (
            "sketch_folds", "planar_folds", "export_pattern", "extract_patterns", "pattern_edit_apply",
            "live_drape", "diagnose_cloth", "dat_physics", "ipc_physics", "ipc_physics_bake", "deformable_reset", "fabric_physics",
            "retopo_prepare", "retopo_build", "retopo_sync", "retopo_finalize", "retopo_bake_maps",
            "proc_edge_grow", "proc_zipper", "proc_rips", "proc_sew_gather", "proc_sew_gather_live", "trim_shade",
            *tailor_sec.YARN_SWEEP_CARD_ACTIONS, *param_sec.GARMENT_PARAM_CHAIN_ACTIONS,
        )
        wrinkle_target = garment if str(options.get("wrinkle_mode", "CLOTHING")) == "CLOTHING" else (garment or body)
        if action in ("import_pattern", "pattern_editor", "tailor_open_node_graph"):
            pass
        elif action in _garment_only:
            if garment is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
        elif action in ("wrinkle_maps", "wrinkle_export"):
            if wrinkle_target is None: return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
        elif action in flex_sec.FLEX_CARD_ACTIONS or action in param_sec.GARMENT_PARAM_TRIM_ACTIONS:
            if (garment or body) is None: return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
        elif action in ("measure_ease", "body_shell") or action in param_sec.GARMENT_PARAM_BODY_ACTIONS:
            if body is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_BODY_HINT), ""
        elif body is None:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_BODY_HINT), ""
        elif action in ("drape", "finalize", "auto_arrange", "proc_hide_body") and garment is None:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""

        outer = {"window": window} if window is not None else {}
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None:
            outer["area"] = area
            if (win_reg := next((r for r in area.regions if r.type == "WINDOW"), None)) is not None:
                outer["region"] = win_reg
        inner = {"scene": scene, "view_layer": layer}
        if (act_obj := garment or body) is not None:
            inner["active_object"] = inner["object"] = act_obj

        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as err:
            stack.close()
            return False, card_mod.ERROR_KIND, operator_reason(err), ""

        bevel_mm = float(options.get("fold_bevel_mm", 5.0))
        bake_norms = bool(options.get("bake_fold_normals", False))
        apply_sub = bool(options.get("apply_subdiv_for_game", False)) and bake_norms

        with stack:
            def _modal_reply(res, started_msg):
                return (True, card_mod.INFO_KIND, iface_(started_msg), "") if (res & {"RUNNING_MODAL", "FINISHED"}) else (False, card_mod.ERROR_KIND, iface_(FAILED), "")

            try:
                if action == "fabric_physics":
                    from .cloth_fabric_ops import open_fabric

                    kes_fab = _MEASURED_TO_KES.get(options["fabric_preset"], options["fabric_preset"])
                    return _modal_reply(open_fabric(garment, kes_fab), "")
                if options.get("fabric_preset") == "AUTO" and action in {
                        "draft", "import_pattern", "wrinkle_maps", "live_drape", "dat_physics", "ipc_physics", "ipc_physics_bake", "drape", "trim_shade"}:
                    from .cloth_fabric_settings import garment_controls

                    fabric = GARMENT_BLOCK_LIBRARY[options["block"]].default_fabric
                    if garment is not None and action not in {"draft", "import_pattern"}:
                        fabric, _ = garment_controls(garment, fallback=fabric)
                    options = dict(options, fabric_preset=fabric)
                elif action not in {"dat_physics", "ipc_physics", "ipc_physics_bake"} and options.get("fabric_preset") in _MEASURED_TO_KES:
                    options = dict(options, fabric_preset=_MEASURED_TO_KES[options["fabric_preset"]])
                if action == "pattern_editor":
                    from . import garment_pattern_editor_modal as pem
                    bn = body.name if body is not None else ""
                    is_pat = (garment is not None and garment.data is not None
                              and (PATTERN_GRAPH_PROP in garment.data or PATTERN_META_PROP in garment.data))
                    gn = garment.name if is_pat else ""
                    if window is not None and area is not None and not bpy.app.background:
                        if host is not None and hasattr(host, "close"):
                            host.close("done")
                        pem.start(window, area, body_name=bn, garment_name=gn)
                        return True, card_mod.INFO_KIND, iface_(n_("2D Pattern CAD Editor opened — drag vertices, sew edges, Space to simulate")), ""
                    return _modal_reply(bpy.ops.angelo.garment_pattern_editor("EXEC_DEFAULT", body_name=bn, garment_name=gn), n_("2D Pattern CAD Editor applied"))
                if action == "draw_panel": return _modal_reply(bpy.ops.angelo.garment_draw_panel("INVOKE_DEFAULT"), DRAW_STARTED)
                if action == "sketch_folds":
                    return _modal_reply(bpy.ops.angelo.garment_sketch_folds("INVOKE_DEFAULT", bevel_width_mm=bevel_mm, bake_game_normals=bake_norms, apply_subdiv_for_game=apply_sub), FOLDS_STARTED)
                if action == "planar_folds":
                    res = bpy.ops.angelo.garment_stylized_folds("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name if (body is not None and body != garment) else "", mode="PHYSICS_PLANAR_FINISH", bevel_width_mm=bevel_mm, bake_game_normals=bake_norms, apply_subdiv_for_game=apply_sub)
                elif action == "wrinkle_maps":
                    res = bpy.ops.angelo.wrinkle_tension_maps("EXEC_DEFAULT", True, target_name=wrinkle_target.name, operation="FULL_PIPELINE", target_mode=str(options.get("wrinkle_mode", "CLOTHING")), resolution=int(options.get("wrinkle_res", 512)), fabric_preset=options["fabric_preset"])
                elif action == "wrinkle_export":
                    return _modal_reply(bpy.ops.angelo.wrinkle_export_pack("INVOKE_DEFAULT", target_name=wrinkle_target.name), WRINKLES_EXPORT_STARTED)
                elif action == "import_pattern":
                    return _modal_reply(bpy.ops.angelo.garment_import_pattern("INVOKE_DEFAULT", fabric_preset=options["fabric_preset"]), IMPORT_PATTERN_STARTED)
                elif action == "export_pattern":
                    return _modal_reply(bpy.ops.angelo.garment_export_pattern("INVOKE_DEFAULT"), EXPORT_PATTERN_STARTED)
                elif action == "extract_patterns":
                    res = bpy.ops.angelo.garment_extract_patterns("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name if (body is not None and body != garment) else "")
                elif action == "pattern_edit_apply":
                    res = bpy.ops.angelo.garment_pattern_edit("EXEC_DEFAULT", True, garment_name=garment.name, operation=str(options.get("pattern_edit", "ADD_DART")))
                elif action == "auto_arrange":
                    res = bpy.ops.angelo.garment_auto_arrange("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name, guide_region="AUTO")
                elif action == "live_drape":
                    return _modal_reply(bpy.ops.angelo.garment_live_drape("INVOKE_DEFAULT", garment_name=garment.name, body_name=body.name if (body is not None and body != garment) else "", fabric_preset=options["fabric_preset"]), LIVE_DRAPE_STARTED)
                elif action == "measure_ease":
                    res = bpy.ops.angelo.garment_measure_ease("EXEC_DEFAULT", True, garment_name=garment.name if garment is not None else "", body_name=body.name if body is not None else "")
                elif action == "diagnose_cloth":
                    res = bpy.ops.angelo.garment_diagnose("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name if (body is not None and body != garment) else "", install_overlay=True)
                elif action in ("retopo_prepare", "retopo_build", "retopo_sync", "retopo_finalize", "retopo_bake_maps"):
                    op_map = {"retopo_prepare": "PREPARE_GUIDE", "retopo_build": "BUILD_2D_RETOPO", "retopo_sync": "SYNC_3D_MIRROR", "retopo_finalize": "FINALIZE_3D", "retopo_bake_maps": "BAKE_GUIDE_MAPS"}
                    retopo_name = garment.name
                    if action in ("retopo_sync", "retopo_finalize", "retopo_bake_maps"):
                        base = garment.name
                        for sfx in ("_3DMirror", "_Final", "_Retopo2D", "_FlatGuide"):
                            if base.endswith(sfx): base = base[:-len(sfx)]
                        if (cand := scene.objects.get(f"{base}_Retopo2D")) is not None and cand.type == "MESH": retopo_name = cand.name
                    res = bpy.ops.angelo.garment_flat_retopo("EXEC_DEFAULT", True, garment_name=retopo_name, operation=op_map[action])
                elif action in sew_sec.SEW_GATHER_CARD_ACTIONS:
                    sel_meshes = [o for o in self.scope.selected() if o.type == "MESH" and o not in (garment, body)]
                    return sew_sec.dispatch_sewing_card_action(garment, body, sel_meshes[0] if sel_meshes else None, action, options, card_mod, _modal_reply)
                elif action in ("body_shell", "proc_edge_grow", "proc_zipper", "proc_rips", "proc_hide_body"):
                    pmap = {"body_shell": "EXTRACT_BODY_SHELL", "proc_edge_grow": "EDGE_GROW", "proc_zipper": "ADD_ZIPPER", "proc_rips": "BROKEN_AND_THREAD", "proc_hide_body": "HIDE_COVERED_BODY"}
                    tgt = body if action == "body_shell" else garment
                    res = bpy.ops.angelo.garment_procedural_shell("EXEC_DEFAULT", True, target_name=tgt.name, body_name=body.name if (body is not None and body != tgt) else "", operation=pmap[action])
                elif action == "dat_physics":
                    is_pleated = garment.vertex_groups.get("angelo_pleat") is not None
                    eff_fh = float(options.get("fold_hold", 0.75)) if is_pleated else 0.0
                    res = bpy.ops.angelo.deformable_simulate(
                        "EXEC_DEFAULT", True, target_name=garment.name, role="CLOTH", body_name=body.name if (body is not None and body != garment) else "",
                        pin_group="angelo_pin" if garment.vertex_groups.get("angelo_pin") else "", fabric_preset=options["fabric_preset"], frames=8, enable_dat=True, preserve_rest_shape=True, fold_memory=eff_fh,
                    )
                elif action in ("ipc_physics", "ipc_physics_bake"):
                    is_pleated, is_anim = garment.vertex_groups.get("angelo_pleat") is not None, action == "ipc_physics_bake"
                    eff_fh = float(options.get("fold_hold", 0.75)) if is_pleated else 0.0
                    res = bpy.ops.angelo.deformable_simulate(
                        "EXEC_DEFAULT", True, target_name=garment.name, role="CLOTH", body_name=body.name if (body is not None and body != garment) else "",
                        pin_group="angelo_pin" if garment.vertex_groups.get("angelo_pin") else "", fabric_preset=options["fabric_preset"], solver_mode="IPC_EXACT",
                        frames=24 if is_anim else 12, bake_mode="SHAPE_KEYS" if is_anim else "APPLY_FRAME", enable_dat=True, preserve_rest_shape=(is_pleated and eff_fh > 0.0), fold_memory=eff_fh,
                    )
                elif action == "deformable_reset":
                    res = bpy.ops.angelo.deformable_reset("EXEC_DEFAULT", True, target_name=garment.name)
                elif action in tailor_sec.YARN_SWEEP_CARD_ACTIONS:
                    return tailor_sec.dispatch_tailoring_card_action(scene, body, garment, action, options, card_mod)
                elif action in param_sec.GARMENT_PARAM_CARD_ACTIONS:
                    return param_sec.dispatch_garment_param_action(scene, body, garment, action, options, card_mod, live=self, layer=layer)
                elif action in flex_sec.FLEX_CARD_ACTIONS:
                    return flex_sec.dispatch_flex_card_action(scene, garment or body, action, options, card_mod, _modal_reply, body_only=(garment is None and body is not None))
                elif action == "draft":
                    res = bpy.ops.angelo.garment_pattern_create("EXEC_DEFAULT", True, body_name=body.name, garment_name=options["block"].replace("_", " ").title(), block=options["block"], fabric_preset=options["fabric_preset"], pleat_style=options.get("pleat_style", "AUTO"))
                elif action == "drape":
                    res = bpy.ops.angelo.garment_sew_drape("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name, fabric_preset=options["fabric_preset"], tag_spring_chains=bool(options["tag_spring_chains"]))
                elif action == "finalize":
                    res = bpy.ops.angelo.garment_quad_finalize("EXEC_DEFAULT", True, garment_name=garment.name, body_name=body.name)
                else:
                    res = bpy.ops.angelo.garment_trim_shade("EXEC_DEFAULT", True, garment_name=garment.name, fabric_preset=options["fabric_preset"], add_collar=bool(options["add_collar"]), add_hardware=options["hardware"])
            except (ValueError, ReferenceError, RuntimeError) as err:
                return False, card_mod.ERROR_KIND, operator_reason(err), ""

        if not (res & {"FINISHED"}):
            return False, card_mod.ERROR_KIND, iface_(FAILED), ""

        rec = ops.last_studio_receipt()
        if action == "draft":
            new_obj = scene.objects.get(rec.get("name", ""))
            if new_obj is not None:
                self._garment = card_identity.Ref(new_obj)
            return True, card_mod.SUCCESS_KIND, iface_(DRAFT_DONE, name=rec.get("name", ""), quads=rec.get("quads", 0), tris=rec.get("tri_count", 0)), ""
        if action == "drape":
            return True, card_mod.SUCCESS_KIND, iface_(DRAPE_DONE, name=garment.name, clips=rec.get("post_body_clipped_verts", 0)), ""
        if action == "finalize":
            return True, card_mod.SUCCESS_KIND, iface_(FINAL_DONE, name=garment.name, quads=rec.get("quads", 0)), ""
        if action == "planar_folds":
            return True, card_mod.SUCCESS_KIND, iface_(FOLDS_DONE, name=garment.name, bevels=rec.get("beveled_faces", 0)), ""
        if action == "wrinkle_maps":
            from . import wrinkle_maps_ops as wops
            wrec = wops.last_wrinkle_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(WRINKLES_DONE, name=wrinkle_target.name, imgs=wrec.get("images_baked", 0), res=wrec.get("resolution", 512)), ""
        if action == "body_shell":
            from . import garment_procedural_ops as pops
            sname = pops.last_procedural_receipt().get("shell_name", "")
            new_shell = scene.objects.get(sname) if sname else None
            if new_shell is not None:
                self._garment = card_identity.Ref(new_shell)
                layer.objects.active = new_shell
                self._manual_sel_sig = self._sel_sig(layer)
                return True, card_mod.SUCCESS_KIND, iface_(SHELL_DONE, name=new_shell.name), ""
            return True, card_mod.SUCCESS_KIND, iface_(PROC_DONE, step=iface_(card_mod.BODY_SHELL)), ""
        if action in ("extract_patterns", "pattern_edit_apply", "auto_arrange", "measure_ease", "diagnose_cloth",
                      "retopo_prepare", "retopo_build", "retopo_sync", "retopo_finalize", "retopo_bake_maps",
                      "proc_edge_grow", "proc_zipper", "proc_rips", "proc_hide_body", "proc_sew_gather",
                      "dat_physics", "ipc_physics", "ipc_physics_bake", "deformable_reset"):
            return self._pattern_status(action, garment or body, pat_ops.last_pattern_receipt())
        return True, card_mod.SUCCESS_KIND, iface_(TRIM_DONE, name=garment.name, tris=rec.get("tri_count", 0), mat=rec.get("material", "")), ""

    @staticmethod
    def _pattern_status(action, target, prec):
        tname = target.name if target is not None else ""
        if action == "dat_physics":
            from . import deformable_solver_ops as dops
            return True, card_mod.SUCCESS_KIND, iface_(DAT_SIM_DONE, **dops.last_deformable_receipt()), ""
        if action in ("ipc_physics", "ipc_physics_bake"):
            from . import deformable_solver_ops as dops
            rec = dops.last_deformable_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(IPC_SIM_DONE, frames=rec.get("frames", 0), device=str(rec.get("ipc_device") or rec.get("backend") or "CPU").upper(), cross=rec.get("ipc_crossing_pairs_final", rec.get("crossing_edges_final", 0)), unsolved=rec.get("ipc_unsolved_steps", 0)), ""
        if action == "deformable_reset":
            return True, card_mod.INFO_KIND, iface_(IPC_RESET_DONE, name=tname), ""
        if action in _PROC_LABELS:
            return True, card_mod.SUCCESS_KIND, iface_(PROC_DONE, step=iface_(_PROC_LABELS[action])), ""
        if action == "extract_patterns":
            islands_txt = plural_(int(prec.get("island_count", 0)), "{count} 2D pattern island", "{count} 2D pattern islands")
            seams_txt = plural_(int(prec.get("seam_edge_count", 0)), "{count} seam edge", "{count} seam edges")
            return True, card_mod.SUCCESS_KIND, iface_(EXTRACT_DONE, islands=islands_txt, seams=seams_txt), ""
        if action == "pattern_edit_apply":
            raw_op = str(prec.get("operation", "")).upper()
            op_lbl = iface_(_PATTERN_EDIT_LABELS[raw_op]) if raw_op in _PATTERN_EDIT_LABELS else raw_op.replace("_", " ").title()
            return True, card_mod.SUCCESS_KIND, iface_(PATTERN_EDIT_DONE, op=op_lbl, name=tname), ""
        if action == "auto_arrange":
            reg = str(prec.get("guide_region", "TORSO")).upper()
            reg_lbl = iface_(_REGION_LABELS[reg]) if reg in _REGION_LABELS else reg.replace("_", " ").title()
            return True, card_mod.SUCCESS_KIND, iface_(ARRANGE_DONE, name=tname, region=reg_lbl), ""
        if action == "measure_ease":
            lvls = prec.get("levels") or {}
            c = (lvls.get("chest_bust") or {}).get("ease_mm")
            w = (lvls.get("waist") or {}).get("ease_mm")
            return True, card_mod.SUCCESS_KIND, iface_(EASE_DONE, h=prec.get("body_height_mm", 0.0), c=c if c is not None else 0.0, w=w if w is not None else 0.0), ""
        if action == "diagnose_cloth":
            return True, card_mod.INFO_KIND, iface_(DIAG_DONE, s=prec.get("max_stretch_ratio", 1.0), pen=prec.get("penetrating_verts", 0)), ""
        step_lbl = iface_(_RETOPO_LABELS[action]) if action in _RETOPO_LABELS else action.replace("retopo_", "").replace("_", " ").title()
        return True, card_mod.SUCCESS_KIND, iface_(RETOPO_DONE, step=step_lbl), ""


class ANGELO_OT_garment_studio_card(bpy.types.Operator):
    bl_idname = "angelo.garment_studio_card"
    bl_label = "Garment Studio"
    bl_description = "Author clean tailored garments from parametric 2D patterns or 3D surface panels"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        from . import card_host, card_scene

        if card_host.is_active(card_mod.KIND):
            if (active := card_host.active_card()) is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            body, garment = _detect_body_and_garment(scope.view_layer())
            scope.take([o for o in (body, garment) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(body, garment, scope)
        card = card_mod.GarmentStudioCard(source)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_garment_studio_card,
    flex_giz.ANGELO_OT_flex_folds_place_zone,
    *flex_ops_ui.CLASSES,
)


def register():
    from . import chat_destinations

    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "garment_studio", TITLE, WHY, glyph=GLYPH, order=58,
        operator="angelo.garment_studio_card", owner="garment_studio_ui", opens="card",
        keywords=("garment", "pattern", "sewing", "gather", "gathered skirt", "sewing folds", "pleats", "knife pleats", "box pleats", "accordion pleats", "fold memory", "yarn weave", "3d yarn", "warp", "weft", "woven threads", "cloth sweep", "drape sweep", "ruffles", "tucks", "ruching", "shirring", "drape", "cloth", "physics", "ipc", "exact ipc", "inflatable", "simulate", "soft body", "wrinkle", "tension", "flat retopo", "marvelous", "2d pattern", "kes", "hoodie", "flex folds", "creases", "stockings", "sheer tights", "multi tier skirt", "idol skirt", "petticoat", "costume trim", "ribbon bow", "braided cord", "epaulette", "lace ruffle", "star ornament", "skirt bones", "spring bones", "tailor", "seam picker", "seam allowance", "topstitch", "trim tack", "finished view", "waist hold", "fit slide", "adaptive refine", "refine folds", "coarse mesh", "simulation nodes"),  # i18n: search keywords
    ))


def unregister():
    from . import card_host, chat_destinations

    chat_destinations.unregister("garment_studio")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
