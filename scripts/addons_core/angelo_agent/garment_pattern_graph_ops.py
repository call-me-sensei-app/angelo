# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged v3.0.0 action kernel & Blender operators for Declarative 2D Pattern Graph Garments."""

import copy
import json

import bpy

from . import card_scene
from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .cloth_fabric_kes import read_panel_fabrics, resolve_directional_fabric, write_panel_fabrics
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_spec import MAX_BODY_VERTS, MAX_GARMENT_VERTS
from .cloth_refit_weights import find_body_armature, repaint_garment_weights
from .display_text import Text, error_message
from .garment_pattern_graph import build_template_graph, inspect_pattern_graph_summary
from .garment_pattern_graph_mesh import (
    _body_frame_for,
    build_garment_mesh_from_graph,
    manage_pattern_snapshots,
    simulate_pattern_graph_garment,
    sync_garment_fabric_materials,
)
from .garment_pattern_graph_spec import PATTERN_GRAPH_PROP, PATTERN_TEMPLATES
from .program_names import name_created
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_

_LAST_GRAPH_RECEIPT = {}


def last_graph_receipt():
    return dict(_LAST_GRAPH_RECEIPT)


def _unique_seam_id(seams, prefix="seam"):
    used = {str(s.get("id") or "") for s in seams}
    idx = len(seams)
    while f"{prefix}_{idx}" in used:
        idx += 1
    return f"{prefix}_{idx}"


def read_garment_graph(obj, *, allow_fallback=False):
    """Return stored 2D Pattern Graph on ``obj``. Never silently fabricates a hoodie unless ``allow_fallback=True``."""
    raw = obj.data.get(PATTERN_GRAPH_PROP) if (obj is not None and obj.type == "MESH" and obj.data is not None) else None
    if raw:
        try:
            g = json.loads(str(raw))
            if isinstance(g, dict) and g.get("panels"):
                return g
        except (ValueError, TypeError):
            pass
    if not allow_fallback:
        raise ValueError(
            "Object %r has no stored 2D pattern graph; create one with PRESET_TEMPLATE or BUILD first"
            % (getattr(obj, "name", obj),)
        )
    return build_template_graph("PULLOVER_HOODIE")


def _transfer_pattern_weights(garment_obj, body_obj, armature_obj):
    """Transfer bone weights and bind ARMATURE modifier after Pattern Graph drape when body is rigged."""
    if garment_obj is None or body_obj is None:
        return None
    arm = armature_obj or find_body_armature(body_obj)
    if arm is None:
        return None
    try:
        meta = json.loads(str(garment_obj.data.get("angelo_garment_pattern", "{}")))
    except (TypeError, ValueError):
        meta = {}
    seams = meta.get("seam_pairs") or None
    return repaint_garment_weights(
        body_obj, garment_obj, arm,
        smooth_iters=4, preserve_rigid_islands=True, max_influences=4,
        weight_transfer_mode="GEODESIC", seam_pairs=seams,
    )


def execute_pattern_graph_op(
    scene, *, operation="INSPECT", garment_obj=None, body_obj=None, armature_obj=None,
    name=None, template="PULLOVER_HOODIE", mesh_resolution_mm=None, panels=(), seams=(),
    panel_id=None, seam_id=None, fabric_preset=None, behavior=None, fabric_overrides=None,
    clear_overrides=False, simulate=False, sim_frames=36, substeps=4, iterations=6,
    thicken_collision_only=False, snapshot_mode="LIST", snapshot_name=None, detail="STANDARD",
    max_ease_pct=35.0, max_gap_m=0.45,
    suggestion_handle=None, expected_revision=None, verts_a=(), verts_b=(), seam_pairs=(),
    reversed_b=False, seam_kind="STITCH", allowance_mode=None, allowance_width_mm=None,
    allowance_side="BOTH", seam_fold_deg=None, fold_direction="OUTWARD", fold_stiffness_mult=10.0,
    collection=None, link_to_collection=True, track_id=None, view_layer=None,
):
    """Execute one Pattern Graph operation cleanly on Blender scene objects."""
    op = str(operation or "INSPECT").upper()
    if op in ("BUILD", "PRESET_TEMPLATE"):
        if op == "PRESET_TEMPLATE":
            b_frame = _body_frame_for(body_obj, armature_obj) if body_obj is not None else None
            graph = build_template_graph(template, body_frame=b_frame)
            if name:
                graph["name"] = str(name)[:64]
            if mesh_resolution_mm is not None:
                graph["mesh_resolution_mm"] = float(mesh_resolution_mm)
        else:
            graph = {
                "name": str(name or "Custom_Garment")[:64],
                "mesh_resolution_mm": float(mesh_resolution_mm or 18.0),
                "panels": [copy.deepcopy(p) for p in panels],
                "seams": [copy.deepcopy(s) for s in seams],
            }
        obj, res = build_garment_mesh_from_graph(
            graph, scene, body_obj=body_obj, armature_obj=armature_obj, name=graph["name"],
            collection=collection, link_to_collection=link_to_collection, track_id=track_id, view_layer=view_layer,
        )
        if simulate:
            res["simulation"] = simulate_pattern_graph_garment(
                obj, body_obj, scene, frames=sim_frames, substeps=substeps, iterations=iterations,
                thicken_collision_only=thicken_collision_only, view_layer=view_layer,
            )
            w_res = _transfer_pattern_weights(obj, body_obj, armature_obj)
            if w_res is not None:
                res["weights_written"] = w_res
        return obj, res

    if garment_obj is None or garment_obj.type != "MESH":
        raise ValueError("Pattern graph %s requires a valid garment mesh" % op)

    if op == "INSPECT":
        graph = read_garment_graph(garment_obj, allow_fallback=False)
        summary = inspect_pattern_graph_summary(graph, detail=detail)
        summary["graph_source"] = "STORED"
        summary["panel_fabrics"] = read_panel_fabrics(garment_obj.data)
        summary["snapshots"] = manage_pattern_snapshots(garment_obj, "LIST")["snapshots"]
        return garment_obj, summary

    if op == "SUGGEST_SEAMS":
        from .studios.tailor.ops import run_suggest_seams
        return garment_obj, run_suggest_seams(garment_obj, max_ease_pct=max_ease_pct, max_gap_m=max_gap_m)

    if op == "TAILOR_INSPECT":
        from .studios.tailor.seam_service import inspect_tailor_state
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        return garment_obj, inspect_tailor_state(garment_obj, depsgraph=dg)

    if op == "APPLY_SEAM":
        from .studios.tailor.seam_service import apply_seam_canonical
        return garment_obj, apply_seam_canonical(
            garment_obj, seam_pairs=seam_pairs, verts_a=verts_a, verts_b=verts_b,
            reversed_b=reversed_b, suggestion_handle=suggestion_handle,
            expected_revision=expected_revision, seam_id=seam_id, seam_kind=seam_kind,
            allowance_mode=allowance_mode, allowance_width_mm=allowance_width_mm,
            allowance_side=allowance_side, seam_fold_deg=seam_fold_deg,
            fold_direction=fold_direction, fold_stiffness_mult=fold_stiffness_mult,
        )

    if op == "SNAPSHOT":
        res = manage_pattern_snapshots(
            garment_obj, snapshot_mode, snapshot_name, scene=scene, body_obj=body_obj, track_id=track_id,
        )
        return garment_obj, res

    if op == "SIMULATE":
        sim_res = simulate_pattern_graph_garment(
            garment_obj, body_obj, scene, frames=sim_frames, substeps=substeps, iterations=iterations,
            thicken_collision_only=thicken_collision_only, view_layer=view_layer,
        )
        w_res = _transfer_pattern_weights(garment_obj, body_obj, armature_obj)
        if w_res is not None:
            sim_res["weights_written"] = w_res
        return garment_obj, sim_res

    if op == "REMOVE_SEAM" and (PATTERN_GRAPH_PROP not in garment_obj.data):
        from .studios.tailor.seam_service import remove_seam_canonical
        return garment_obj, remove_seam_canonical(garment_obj, seam_id=seam_id, seam_pairs=seam_pairs)

    graph = read_garment_graph(garment_obj, allow_fallback=False)
    if op == "EDIT_PANEL":
        for upd in (panels or ()):
            pid = str(upd["id"])
            idx = next((i for i, p in enumerate(graph["panels"]) if p["id"] == pid), None)
            clean_upd = {k: copy.deepcopy(v) for k, v in upd.items() if v is not None}
            if idx is None:
                if len(graph["panels"]) >= 24:
                    raise ValueError("Pattern graph limit of 24 panels reached")
                if "outline_mm" not in clean_upd:
                    raise ValueError("New panel %r requires outline_mm" % (pid,))
                graph["panels"].append(clean_upd)
            else:
                merged = copy.deepcopy(graph["panels"][idx])
                merged.update(clean_upd)
                graph["panels"][idx] = merged
        if mesh_resolution_mm is not None:
            graph["mesh_resolution_mm"] = float(mesh_resolution_mm)
    elif op == "DELETE_PANEL":
        if len(graph["panels"]) <= 1:
            raise ValueError("Cannot delete the last remaining panel in the pattern graph")
        before = len(graph["panels"])
        graph["panels"] = [p for p in graph["panels"] if p["id"] != panel_id]
        if len(graph["panels"]) == before:
            raise ValueError("Panel %r not found in pattern graph (valid: %s)" % (panel_id, [p["id"] for p in graph["panels"]]))
        graph["seams"] = [s for s in graph["seams"] if s.get("panel_a") != panel_id and s.get("panel_b") != panel_id]
        if isinstance(graph.get("tailor_mesh_seams"), list):
            graph["tailor_mesh_seams"] = [
                ts for ts in graph["tailor_mesh_seams"]
                if not (isinstance(ts, dict) and any(
                    isinstance(a, dict) and (str(a.get("pa") or "") == str(panel_id) or str(a.get("pb") or "") == str(panel_id))
                    for a in (ts.get("pair_anchors") or ())
                ))
            ]
    elif op == "ADD_SEAM":
        for s in seams:
            if len(graph["seams"]) >= 64:
                raise ValueError("Pattern graph limit of 64 seams reached")
            s_copy = {k: copy.deepcopy(v) for k, v in s.items() if v is not None}
            if not s_copy.get("id"):
                s_copy["id"] = _unique_seam_id(graph["seams"])
            elif any(str(ex.get("id")) == str(s_copy["id"]) for ex in graph["seams"]):
                raise ValueError("Duplicate seam id %r" % (s_copy["id"],))
            graph["seams"].append(s_copy)
    elif op == "EDIT_SEAM":
        for s in seams:
            sid = str(s.get("id") or "")
            idx = next((i for i, ex in enumerate(graph["seams"]) if str(ex.get("id") or f"seam_{i}") == sid), None)
            if idx is None:
                raise ValueError("Seam %r not found in pattern graph" % (sid,))
            merged = copy.deepcopy(graph["seams"][idx])
            merged.update({k: copy.deepcopy(v) for k, v in s.items() if v is not None})
            graph["seams"][idx] = merged
    elif op == "REMOVE_SEAM":
        idx = next((i for i, s in enumerate(graph["seams"]) if str(s.get("id") or f"seam_{i}") == seam_id), None)
        if idx is None:
            from .studios.tailor.seam_service import remove_seam_canonical
            rm_res = remove_seam_canonical(garment_obj, seam_id=seam_id, seam_pairs=seam_pairs)
            if rm_res.get("seam_removed") or rm_res.get("removed_pairs", 0) > 0:
                return garment_obj, rm_res
            raise ValueError("Seam %r not found in pattern graph or Tailor seams" % (seam_id,))
        graph["seams"].pop(idx)
    elif op == "SET_PANEL_FABRIC":
        pfabs = read_panel_fabrics(garment_obj.data)
        targets = [p for p in graph["panels"] if (not panel_id or p["id"] == panel_id)]
        if not targets:
            raise ValueError("Panel %r not found in pattern graph (valid: %s)" % (panel_id, [p["id"] for p in graph["panels"]]))
        clean_ov = {k: v for k, v in (fabric_overrides or {}).items() if v is not None}
        for p in targets:
            eff_preset = fabric_preset or p.get("fabric_preset") or "COTTON_JERSEY"
            eff_beh = behavior or p.get("behavior") or "LINEAR"
            p["fabric_preset"] = eff_preset
            p["behavior"] = eff_beh
            if clear_overrides:
                p.pop("fabric_overrides", None)
            if clean_ov.get("color") is not None:
                p["color"] = list(clean_ov["color"])
            if clean_ov.get("elastic_shrink") is not None:
                p["elastic_shrink"] = float(clean_ov["elastic_shrink"])
            if clean_ov.get("puckering") is not None:
                p["puckering"] = float(clean_ov["puckering"])
            if clean_ov:
                p.setdefault("fabric_overrides", {}).update(clean_ov)
            ov_eff = dict(p.get("fabric_overrides") or {})
            for k in ("color", "elastic_shrink", "puckering"):
                if k not in ov_eff and p.get(k) is not None:
                    ov_eff[k] = p[k]
            pfabs[p["id"]] = resolve_directional_fabric(eff_preset, behavior=eff_beh, overrides=ov_eff)
        write_panel_fabrics(garment_obj.data, pfabs)
        garment_obj.data[PATTERN_GRAPH_PROP] = json.dumps(graph)
        sync_garment_fabric_materials(garment_obj, [p["id"] for p in graph["panels"]], pfabs, track_id=track_id)
        res = {
            "name": garment_obj.name, "graph_operation": op, "panel_count": len(graph["panels"]),
            "updated_panels": [p["id"] for p in targets],
            "fabrics": {p["id"]: pfabs[p["id"]] for p in targets},
        }
        if simulate:
            res["simulation"] = simulate_pattern_graph_garment(
                garment_obj, body_obj, scene, frames=sim_frames, substeps=substeps, iterations=iterations,
                thicken_collision_only=thicken_collision_only, view_layer=view_layer,
            )
            w_res = _transfer_pattern_weights(garment_obj, body_obj, armature_obj)
            if w_res is not None:
                res["weights_written"] = w_res
        return garment_obj, res
    else:
        raise ValueError("Unsupported garment_pattern_graph operation %r" % (op,))

    obj, res = build_garment_mesh_from_graph(
        graph, scene, body_obj=body_obj, armature_obj=armature_obj,
        existing_obj=garment_obj, name=garment_obj.name, track_id=track_id, view_layer=view_layer,
    )
    if simulate:
        res["simulation"] = simulate_pattern_graph_garment(
            obj, body_obj, scene, frames=sim_frames, substeps=substeps, iterations=iterations,
            thicken_collision_only=thicken_collision_only, view_layer=view_layer,
        )
        w_res = _transfer_pattern_weights(obj, body_obj, armature_obj)
        if w_res is not None:
            res["weights_written"] = w_res
    return obj, res


def apply_garment_pattern_graph(context, operation):
    """Staged v3.0.0 scene kernel for ``garment_pattern_graph``."""
    params = operation["parameters"]
    op = params["operation"]
    is_readonly = (op in ("INSPECT", "SUGGEST_SEAMS", "TAILOR_INSPECT")) or (op == "SNAPSHOT" and params["snapshot_mode"] == "LIST")
    garment_obj = context.resolve(params["garment_object"]) if params.get("garment_object") is not None else None
    body_obj = context.resolve(params["body_object"]) if params.get("body_object") is not None else None
    arm_obj = context.resolve(params["armature"]) if params.get("armature") is not None else None

    if garment_obj is not None:
        _mesh(context, garment_obj, readonly=is_readonly, max_vertices=MAX_GARMENT_VERTS)
    if body_obj is not None:
        _mesh(context, body_obj, readonly=True, max_vertices=MAX_BODY_VERTS)
        if arm_obj is None:
            arm_obj = find_body_armature(body_obj)
    elif arm_obj is not None and arm_obj.type != "ARMATURE":
        raise RefusalError("garment_pattern_graph armature must resolve to an ARMATURE", code="VALIDATION")

    try:
        obj, res = execute_pattern_graph_op(
            context.scene,
            operation=op, garment_obj=garment_obj, body_obj=body_obj, armature_obj=arm_obj,
            name=params["name"], template=params["template"], mesh_resolution_mm=params["mesh_resolution_mm"],
            panels=params["panels"], seams=params["seams"], panel_id=params["panel_id"], seam_id=params["seam_id"],
            fabric_preset=params["fabric_preset"], behavior=params["behavior"],
            fabric_overrides=params["fabric_overrides"], clear_overrides=params["clear_overrides"],
            simulate=params["simulate"], sim_frames=params["sim_frames"], substeps=params["substeps"],
            iterations=params["iterations"], thicken_collision_only=params["thicken_collision_only"],
            snapshot_mode=params["snapshot_mode"], snapshot_name=params["snapshot_name"], detail=params["detail"],
            max_ease_pct=params.get("max_ease_pct", 35.0), max_gap_m=params.get("max_gap_m", 0.45),
            suggestion_handle=params.get("suggestion_handle"), expected_revision=params.get("expected_revision"),
            verts_a=params.get("verts_a") or (), verts_b=params.get("verts_b") or (),
            seam_pairs=params.get("seam_pairs") or (), reversed_b=bool(params.get("reversed_b", False)),
            seam_kind=params.get("seam_kind", "STITCH"), allowance_mode=params.get("allowance_mode"),
            allowance_width_mm=params.get("allowance_width_mm"), allowance_side=params.get("allowance_side", "BOTH"),
            seam_fold_deg=params.get("seam_fold_deg"), fold_direction=params.get("fold_direction", "OUTWARD"),
            fold_stiffness_mult=params.get("fold_stiffness_mult", 10.0),
            collection=None, link_to_collection=False, track_id=context.track_id, view_layer=context.view_layer,
        )
    except (ValueError, OverflowError, RuntimeError) as err:
        raise RefusalError("garment_pattern_graph: %s" % err, code="VALIDATION") from err

    alias_str = None
    if op in ("BUILD", "PRESET_TEMPLATE"):
        alias_raw = params.get("alias")
        context.add_object(obj, alias_raw)
        alias_str = ("$" + alias_raw) if alias_raw else None
        committed = name_created(context, obj, obj.name, alias_str, bpy.data.objects.get)
        res["name"] = committed
    writes = {}
    g_ref = params.get("garment_object")
    if not is_readonly and op not in ("BUILD", "PRESET_TEMPLATE") and isinstance(g_ref, str) and not g_ref.startswith("$"):
        writes[g_ref] = ["object", "mesh", "materials", "modifiers", "vertex_groups", "kind:garment_pattern_graph"]  # i18n: staged program mutation token
    if arm_obj is not None and obj is not None and (op == "SIMULATE" or params["simulate"]):
        _modifier_bound(context, obj, prospective=True)
    mutated_topo = (
        op in ("EDIT_PANEL", "DELETE_PANEL", "ADD_SEAM", "EDIT_SEAM", "REMOVE_SEAM")
        or (op == "SNAPSHOT" and params["snapshot_mode"] == "RESTORE")
    )
    if mutated_topo and obj is not None and hasattr(context, "topology_versions"):
        context.topology_versions[obj] = int(context.topology_versions.get(obj, 0)) + 1
    _update_stage(context)
    extra = {}
    if writes:
        extra["writes"] = writes
    if alias_str:
        extra["alias"] = alias_str
    return _readback(obj, operation, created=(op in ("BUILD", "PRESET_TEMPLATE")), **extra, **res)


class ANGELO_OT_garment_pattern_template(bpy.types.Operator):
    bl_idname = "angelo.garment_pattern_template"
    bl_label = "Create Pattern Graph Template"
    bl_description = "Build a complete multi-panel, multi-fabric 2D pattern garment template ready for GPU simulation"
    bl_options = {"REGISTER", "UNDO"}

    template: bpy.props.EnumProperty(
        name="Template",
        items=[(t, t.replace("_", " ").title(), "") for t in PATTERN_TEMPLATES],
        default="PULLOVER_HOODIE",
    )
    body_name: bpy.props.StringProperty(name="Body", default="")
    mesh_resolution_mm: bpy.props.FloatProperty(name="Mesh Resolution (mm)", default=18.0, min=4.0, max=45.0)
    simulate: bpy.props.BoolProperty(name="Simulate Immediately", default=True)

    def execute(self, context):
        try:
            scope = card_scene.resolve(context)
            scene, layer = scope.scene, scope.view_layer()
            body = scene.objects.get(self.body_name) if self.body_name else next(
                (o for o in scope.selected() if o.type == "MESH"), None,
            )
            if body is not None:
                scope.take([body])
                check_readable_meshes([body])
            obj, res = execute_pattern_graph_op(
                scene, operation="PRESET_TEMPLATE", body_obj=body, template=self.template,
                mesh_resolution_mm=self.mesh_resolution_mm, simulate=self.simulate,
                collection=scene.collection, link_to_collection=True, view_layer=layer,
            )
            if layer is not None:
                layer.objects.active = obj
                layer.update()
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_GRAPH_RECEIPT.clear()
        _LAST_GRAPH_RECEIPT.update(res)
        sim_res = res.get("simulation") if isinstance(res.get("simulation"), dict) else None
        sim_q = (sim_res.get("quality") or {}) if sim_res is not None else {}
        sim_warns = list(sim_q.get("warnings") or (sim_res.get("warnings") if sim_res else ()) or ())
        if sim_res is not None and (sim_res.get("ok") is False or sim_q.get("ok") is False or sim_warns):
            detail = "; ".join(sim_warns[:3]) if sim_warns else str(sim_res.get("status") or "quality warning")
            self.report({"WARNING"}, rpt_("Built pattern graph '{name}' with warnings: {detail}",
                                          name=obj.name, detail=detail))
        else:
            self.report({"INFO"}, rpt_("Built pattern graph '{name}': {panels} panels, {seams} seams",
                                       name=obj.name, panels=res["panel_count"], seams=res["seam_count"]))
        return {"FINISHED"}


class ANGELO_OT_garment_pattern_snapshot(bpy.types.Operator):
    bl_idname = "angelo.garment_pattern_snapshot"
    bl_label = "Garment Pattern Snapshot"
    bl_description = "Save, restore, list, or delete a named 2D pattern and 3D drape snapshot on the active garment"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[("SAVE", "Save", ""), ("RESTORE", "Restore", ""), ("LIST", "List", ""), ("DELETE", "Delete", "")],
        default="SAVE",
    )
    snapshot_name: bpy.props.StringProperty(name="Snapshot Name", default="Snapshot_1")

    def execute(self, context):
        try:
            scope = card_scene.resolve(context)
            scene = scope.scene
            obj = scene.objects.get(self.garment_name) if self.garment_name else scope.active()
            if obj is None or obj.type != "MESH":
                raise ValueError(Text(n_("Select a garment mesh first")))
            scope.take([obj])
            if self.mode != "LIST":
                check_writable_targets([obj])
            res = manage_pattern_snapshots(obj, self.mode, self.snapshot_name, scene=scene)
        except (ValueError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_GRAPH_RECEIPT.clear()
        _LAST_GRAPH_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Snapshot {mode} on '{name}' ({snap})", mode=self.mode, name=obj.name, snap=self.snapshot_name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_garment_pattern_template, ANGELO_OT_garment_pattern_snapshot)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
