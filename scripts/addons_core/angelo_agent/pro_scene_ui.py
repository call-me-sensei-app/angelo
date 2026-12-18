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
_MSG_NO_MESH = n_("Select a mesh object to rebuild as a live primitive.")
_MSG_NEED_TWO = n_("Select at least two objects to sync modifiers.")
_MSG_NO_CURVE = n_("Select a curve object to offset its spline.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated scene groups / primitives / splines.")
_MSG_ERR = n_("Could not run scene tool: {reason}")


class _ProSceneSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = self.scope.active() if self.scope else bpy.context.active_object
        sel = card_ctx.scope_selected(self.scope)
        return card_mod.Snapshot(
            obj.name if obj else "", obj.type if obj else "", len(sel),
            card_keep_clear.view_screen(sel or ([obj] if obj else [])),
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
    bl_description = "Open the Scene Groups, Primitives, and Splines card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _ProSceneSource(scope)
        card = card_mod.ProSceneCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_pro_scene_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "pro_scene", TITLE, WHY, glyph=GLYPH, order=70,
        operator="angelo.pro_scene_card", owner="pro_scene_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("pro_scene")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
