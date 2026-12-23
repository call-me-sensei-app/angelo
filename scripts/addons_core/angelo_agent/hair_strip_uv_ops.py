# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators for Pillar 1 & 2: Hair Strip UV Rectifier, Flow Checker, Optimizer, Rhythm & Silhouette Split."""

import json

import bmesh
import bpy

from . import (
    hair_optimize_math as omath,
    hair_sculpt_curve_ops as curve_ops,
    hair_strand_ops as sops,
    hair_strip_uv_math as uvmath,
    live_windows,
)
from .hair_strand_spec import POLICY_OPTIMIZE, POLICY_RHYTHM, POLICY_STRIP_UV
from .hair_strip_uv_ops_helpers import (  # noqa: F401
    _FLOW_CHECKER_MAT_NAME,
    _FLOW_CHECKER_SAVED,
    _SILHOUETTE_SPLIT_STATE,
    _get_or_create_flow_checker_material,
    clear_flow_checker,
    clear_silhouette_split,
    is_flow_checker_active,
    toggle_flow_checker,
    toggle_silhouette_split,
)
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


# ---------------------------------------------------------------------------
# Pillar 2: Native Hair Strip UV Rectifier (短冊UV)
# ---------------------------------------------------------------------------

def run_hair_strip_uv(
    obj,
    *,
    head_obj=None,
    mode="STRIP",
    uv_name="UVMap_HairStrip",
    arc_length_weight=0.75,
    padding_px=8,
    resolution=2048,
    flip_v=False,
    separate_accessories=True,
    mark_seams=True,
    activate_uv=True,
):
    """Apply canonical Strip or Standard UV rectification to ``obj`` and return receipt."""
    sops.check_hair_mutation_policy(obj, POLICY_STRIP_UV, in_place=True)
    analysis, verts, faces, _existing_uvs = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=True)
    result = uvmath.compute_strip_uvs(
        verts, faces, analysis,
        mode=mode,
        arc_length_weight=arc_length_weight,
        padding_px=padding_px,
        resolution=resolution,
        flip_v=flip_v,
        separate_accessories=separate_accessories,
    )
    mesh = obj.data
    target_uv = mesh.uv_layers.get(uv_name)
    if target_uv is None:
        if len(mesh.uv_layers) >= 8:
            raise ValueError(f"hair_strip_uv: '{obj.name}' already has 8 UV maps; free one or pass an existing uv_name")
        target_uv = mesh.uv_layers.new(name=uv_name, do_init=False)

    # Write per-corner UVs cleanly
    uv_data = target_uv.uv
    face_uvs = result["face_uvs"]
    for fi, poly in enumerate(mesh.polygons):
        coords = face_uvs[fi]
        for li, (u, v) in zip(poly.loop_indices, coords):
            uv_data[li].vector = (float(u), float(v))

    if activate_uv:
        mesh.uv_layers.active = target_uv

    # Optional separate accessory UV map
    acc_uv_name = None
    if result["accessory_face_uvs"] is not None and len(mesh.uv_layers) < 8:
        acc_uv_name = f"{uv_name}_Accessories"[:63]
        acc_uv = mesh.uv_layers.get(acc_uv_name) or mesh.uv_layers.new(name=acc_uv_name, do_init=False)
        acc_data = acc_uv.uv
        for fi, poly in enumerate(mesh.polygons):
            for li, (u, v) in zip(poly.loop_indices, result["accessory_face_uvs"][fi]):
                acc_data[li].vector = (float(u), float(v))

    # Mark consistent lateral seam edges on thickened strips/tubes
    if mark_seams and result["seam_edges"]:
        seam_set = set(result["seam_edges"])
        for e in mesh.edges:
            a, b = e.vertices[0], e.vertices[1]
            ek = (a, b) if a < b else (b, a)
            if ek in seam_set:
                e.use_seam = True

    mesh.update()
    sops.store_strand_receipt(obj, analysis)
    receipt = {
        "action": "hair_strip_uv",
        "object": obj.name,
        "uv_map": target_uv.name,
        "accessory_uv_map": acc_uv_name,
        "analysis": analysis.to_receipt(),
        **result["metrics"],
    }
    _set_receipt(receipt)
    return receipt


# ---------------------------------------------------------------------------
# Pillar 1: Strand-Aware Optimizer & Rhythm
# ---------------------------------------------------------------------------

def run_hair_optimize(
    context,
    obj,
    *,
    head_obj=None,
    target_tris=None,
    reduction_ratio=0.45,
    max_centerline_err_frac=0.005,
    max_angle_deg=24.0,
    duplicate=True,
):
    """Optimize ``obj`` via curvature-adaptive whole-ring removal (duplicates by default to preserve originals)."""
    sops.check_hair_mutation_policy(obj, POLICY_OPTIMIZE, in_place=(not duplicate))
    work_obj = sops.duplicate_hair_object(context, obj, suffix="_Optimized") if duplicate else obj
    analysis, verts, faces, face_uvs = sops.analyze_hair_object(work_obj, head_obj=head_obj, world_space=False)
    res = omath.optimize_hair_strands(
        verts, faces, analysis,
        face_uvs=face_uvs,
        target_tris=target_tris,
        reduction_ratio=reduction_ratio,
        max_centerline_err_frac=max_centerline_err_frac,
        max_angle_deg=max_angle_deg,
    )

    mesh = work_obj.data
    old_uv_name = mesh.uv_layers.active.name if mesh.uv_layers.active is not None else "UVMap"
    # Rebuild mesh geometry cleanly preserving vertex group names & weights for kept vertices
    old_vg_names = [vg.name for vg in work_obj.vertex_groups]
    old_weights = {}
    if old_vg_names:
        for v in mesh.vertices:
            if v.index in res["old_to_new_vert"] and v.groups:
                old_weights[res["old_to_new_vert"][v.index]] = [(g.group, float(g.weight)) for g in v.groups]

    mesh.clear_geometry()
    mesh.from_pydata(res["verts"], [], res["faces"])
    if res["face_uvs"] is not None:
        uv_layer = mesh.uv_layers.get(old_uv_name) or mesh.uv_layers.new(name=old_uv_name, do_init=False)
        uv_data = uv_layer.uv
        for fi, poly in enumerate(mesh.polygons):
            if fi < len(res["face_uvs"]):
                for li, (u, v) in zip(poly.loop_indices, res["face_uvs"][fi]):
                    uv_data[li].vector = (float(u), float(v))
        mesh.uv_layers.active = uv_layer

    if old_weights:
        for new_vi, pairs in old_weights.items():
            for gi, w in pairs:
                if gi < len(work_obj.vertex_groups) and w > 1e-6:
                    work_obj.vertex_groups[gi].add([new_vi], w, "REPLACE")

    sops.write_bmesh_normals_clean(mesh)
    receipt = {
        "action": "hair_optimize_strands",
        "source_object": obj.name,
        "object": work_obj.name,
        "duplicated": bool(duplicate),
        **res["metrics"],
    }
    _set_receipt(receipt)
    return work_obj, receipt


def run_hair_rhythm(
    obj,
    *,
    head_obj=None,
    width_var=0.22,
    bend_var=0.18,
    splay_var=0.14,
    seed=42,
):
    """Apply deterministic 大・中・小 strand rhythm variation with root pinning."""
    sops.check_hair_mutation_policy(obj, POLICY_RHYTHM, in_place=True)
    analysis, verts, _faces, _uvs = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=False)
    pre_audit = omath.audit_hair_rhythm(analysis)
    res = omath.apply_hair_rhythm(
        verts, analysis,
        width_var=width_var,
        bend_var=bend_var,
        splay_var=splay_var,
        seed=seed,
    )
    mesh = obj.data
    for vi, co in enumerate(res["verts"]):
        mesh.vertices[vi].co = co
    mesh.update()
    post_analysis, _, _, _ = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=False)
    post_audit = omath.audit_hair_rhythm(post_analysis)
    receipt = {
        "action": "hair_rhythm_vary",
        "object": obj.name,
        "rhythm_before": pre_audit,
        "rhythm_after": post_audit,
        **res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


# ---------------------------------------------------------------------------
# Blender Operators
# ---------------------------------------------------------------------------

class ANGELO_OT_hair_strip_uv(bpy.types.Operator):
    bl_idname = "angelo.hair_strip_uv"
    bl_label = "Rectify Hair Strip UVs"
    bl_description = "Auto-seam thickened hair locks and rectify quad and tri-tip strands into vertical UV strips"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(
        name="UV Layout Mode",
        items=(("STRIP", n_("Strip (Equal Columns)"), n_("Straighten strands into vertical rectangular strips")),
               ("STANDARD", n_("Standard (Proportional)"), n_("Keep proportional strand widths for hand painting"))),
        default="STRIP",
    )
    uv_name: bpy.props.StringProperty(name="UV Map", default="UVMap_HairStrip", maxlen=63)
    arc_length_weight: bpy.props.FloatProperty(name="Arc-Length Weight", default=0.75, min=0.0, max=1.0)
    padding_px: bpy.props.IntProperty(name="Gutter (px)", default=8, min=2, max=64)
    resolution: bpy.props.IntProperty(name="Target Resolution", default=2048, min=256, max=8192)
    flip_v: bpy.props.BoolProperty(name="Flip V (Root at Top)", default=False)
    separate_accessories: bpy.props.BoolProperty(name="Separate Accessory UV Map", default=True)
    mark_seams: bpy.props.BoolProperty(name="Mark Lateral Seams", default=True)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            receipt = run_hair_strip_uv(
                obj, head_obj=head, mode=self.mode, uv_name=self.uv_name,
                arc_length_weight=self.arc_length_weight, padding_px=self.padding_px,
                resolution=self.resolution, flip_v=self.flip_v,
                separate_accessories=self.separate_accessories, mark_seams=self.mark_seams,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Rectified {count} strands into {uv} ({inv} inverted tris)",
                 count=receipt["strands_packed"], uv=receipt["uv_map"], inv=receipt["inverted_tris"]),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_flow_checker(bpy.types.Operator):
    bl_idname = "angelo.hair_flow_checker"
    bl_label = "Toggle Hair Flow Stripe Checker"
    bl_description = "Temporarily preview vertical strand flow stripes and root-to-tip direction without modifying materials permanently"
    bl_options = {"REGISTER"}

    uv_name: bpy.props.StringProperty(name="UV Map", default="", maxlen=63)

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        sel = [o for o in (context.selected_objects or []) if o.type == "MESH"]
        if not sel and context.active_object and context.active_object.type == "MESH":
            sel = [context.active_object]
        res = toggle_flow_checker(sel, uv_name=self.uv_name)
        _set_receipt({"action": "hair_flow_checker", **res})
        msg = rpt_("Hair Flow Checker ON ({count} mesh)", count=res.get("count", 0)) if res["active"] else rpt_("Hair Flow Checker OFF (materials restored)")
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_hair_optimize_strands(bpy.types.Operator):
    bl_idname = "angelo.hair_optimize_strands"
    bl_label = "Optimize Hair Strands"
    bl_description = "Curvature-adaptive whole-ring hair loop reduction preserving roots, tips, and strip UVs"
    bl_options = {"REGISTER", "UNDO"}

    target_tris: bpy.props.IntProperty(name="Target Triangles (0=Ratio)", default=0, min=0, max=250000)
    reduction_ratio: bpy.props.FloatProperty(name="Reduction Ratio", default=0.45, min=0.05, max=0.90)
    max_centerline_err_frac: bpy.props.FloatProperty(name="Max Centerline Error", default=0.005, min=0.0005, max=0.05)
    max_angle_deg: bpy.props.FloatProperty(name="Protect Bends Above (deg)", default=24.0, min=5.0, max=65.0)
    duplicate: bpy.props.BoolProperty(name="Duplicate Mesh (Non-Destructive)", default=True)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            new_obj, receipt = run_hair_optimize(
                context, obj, head_obj=head,
                target_tris=(self.target_tris if self.target_tris > 0 else None),
                reduction_ratio=self.reduction_ratio,
                max_centerline_err_frac=self.max_centerline_err_frac,
                max_angle_deg=self.max_angle_deg,
                duplicate=self.duplicate,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Optimized {name}: {pre} → {post} tris (-{pct}%)",
                 name=new_obj.name, pre=receipt["pre_tris"], post=receipt["post_tris"], pct=receipt["reduction_pct"]),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_rhythm_vary(bpy.types.Operator):
    bl_idname = "angelo.hair_rhythm_vary"
    bl_label = "Vary Hair Strand Rhythm (L/M/S)"
    bl_description = "Break uniform 3D hair monotony with Large/Medium/Small width contrast, curve-height shifts, and pinned roots"
    bl_options = {"REGISTER", "UNDO"}

    width_var: bpy.props.FloatProperty(name="Width Contrast", default=0.22, min=0.0, max=0.65)
    bend_var: bpy.props.FloatProperty(name="Curve Height Variation", default=0.18, min=0.0, max=0.50)
    splay_var: bpy.props.FloatProperty(name="Tip Splay Variation", default=0.14, min=0.0, max=0.50)
    seed: bpy.props.IntProperty(name="Seed", default=42, min=0, max=65535)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            receipt = run_hair_rhythm(
                obj, head_obj=head, width_var=self.width_var,
                bend_var=self.bend_var, splay_var=self.splay_var, seed=self.seed,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Applied L/M/S rhythm to {name} (score {before} → {after})",
                 name=obj.name, before=receipt["rhythm_before"]["rhythm_score"],
                 after=receipt["rhythm_after"]["rhythm_score"]),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_silhouette_split(bpy.types.Operator):
    bl_idname = "angelo.hair_silhouette_split"
    bl_label = "Toggle Dual-View Silhouette Split"
    bl_description = "Open or close a flat high-contrast Front/Back silhouette viewport alongside your 3D editing view"
    bl_options = {"REGISTER"}

    axis: bpy.props.EnumProperty(
        name="Silhouette View",
        items=(("FRONT", n_("Front"), ""), ("BACK", n_("Back"), ""), ("RIGHT", n_("Side"), "")),
        default="FRONT",
    )

    @classmethod
    def poll(cls, context):
        return context.window is not None and not bpy.app.background

    def execute(self, context):
        area = context.area if (context.area and context.area.type == "VIEW_3D") else next(
            (a for a in live_windows.areas(context.window) if a.type == "VIEW_3D"), None,
        )
        res = toggle_silhouette_split(context.window, area, axis=self.axis)
        _set_receipt({"action": "hair_silhouette_split", **res})
        if res.get("active"):
            self.report({"INFO"}, rpt_("Opened {axis} Silhouette Split viewport", axis=self.axis))
        else:
            self.report({"INFO"}, rpt_("Closed Silhouette Split viewport"))
        return {"FINISHED"}


@bpy.app.handlers.persistent
def _on_load_pre(*_args):
    clear_flow_checker()
    clear_silhouette_split()


CLASSES = (
    ANGELO_OT_hair_strip_uv,
    ANGELO_OT_hair_flow_checker,
    ANGELO_OT_hair_optimize_strands,
    ANGELO_OT_hair_rhythm_vary,
    ANGELO_OT_hair_silhouette_split,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_flow_checker()
    clear_silhouette_split()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
