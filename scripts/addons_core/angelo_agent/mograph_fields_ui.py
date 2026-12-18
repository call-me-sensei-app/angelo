# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal Fields & Motion Graphics Blender operators, card adapter, and registration."""

import json

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    mograph_fields_card as card_mod,
    mograph_fields_ops as fops,
    mograph_fx_ops as fx,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Fields & Motion Graphics")
WHY = n_("Stackable 3D falloff fields, Cloner & Effectors, Voronoi fracture, and 3D Motion Text")
GLYPH = "mograph_fields"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated Fields / Motion Graphics on '{name}'.")
_MSG_ERR = n_("Could not run Motion Graphics action: {reason}")


class _MoGraphFieldsSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return card_mod.Snapshot()
        raw = obj.data.get(fops.FIELDS_PROP) or obj.get(fops.FIELDS_PROP)
        cnt = len(json.loads(raw)) if isinstance(raw, str) and raw.startswith("[") else 0
        return card_mod.Snapshot(obj.name, cnt, card_keep_clear.view_screen([obj]))

    def apply(self, action, cloner_mode, host=None, params=None):
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        cnt = max(2, int(p.get("clone_count", 6)))
        f_rad = max(0.25, float(p.get("field_radius", 3.0)))
        f_type = str(p.get("field_type") or "SPHERICAL")
        eff_type = str(p.get("effector_type") or "PLAIN")
        m_text = str(p.get("motion_text") or "ANGELO").strip() or "ANGELO"
        show_giz = bool(p.get("show_gizmos", True))
        try:
            if action == "eval_fields":
                fops.apply_mograph_field_stack(ctx, obj, {
                    "kind": "mograph_field_stack", "target": None,
                    "parameters": {"operation": "SET_STACK", "fields": [
                        {"name": f"Field_{f_type.title()}", "field_type": f_type, "mix_mode": "NORMAL", "strength": 1.0,
                         "center": list(obj.location), "inner_radius": min(0.2, f_rad * 0.2), "outer_radius": f_rad}
                    ], "attribute_name": "angelo_field_weight", "vertex_group": "AngeloFieldMask",
                        "show_gizmos": show_giz},
                })
            elif action == "build_cloner":
                grid_n = max(2, int(round(cnt ** 0.5))) if cloner_mode in {"GRID", "HONEYCOMB"} else cnt
                fops.apply_mograph_cloner_effector(ctx, obj, {
                    "kind": "mograph_cloner_effector", "target": None,
                    "parameters": {"mode": cloner_mode, "count_x": grid_n, "count_y": grid_n if cloner_mode in {"GRID", "HONEYCOMB"} else 1, "count_z": 1,
                                   "spacing": [1.5, 1.5, 1.5], "radius": f_rad, "effector": eff_type,
                                   "effector_offset": [0.0, 0.0, 0.8], "effector_rotation_deg": [0.0, 0.0, 35.0],
                                   "effector_scale": [1.4, 1.4, 1.4], "field_center": list(obj.location), "field_radius": f_rad},
                })
            elif action == "fracture":
                fx.apply_voronoi_fracture(ctx, obj, {
                    "kind": "voronoi_fracture", "target": None,
                    "parameters": {"cell_count": max(4, cnt), "seed": 7, "distribution": "UNIFORM", "explode_gap": 0.03},
                })
            elif action == "motion_text":
                fx.apply_motion_text_3d(ctx, obj, {
                    "kind": "motion_text_3d", "target": None,
                    "parameters": {"text": m_text, "font_size": 1.0, "extrude_depth": 0.25, "character_spacing": 1.05,
                                   "effector_offset_z": 0.35, "field_center": list(obj.location), "field_radius": f_rad},
                })
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK, name=obj.name), "")


class ANGELO_OT_mograph_fields_card(bpy.types.Operator):
    """Open the Fields & Motion Graphics card"""

    bl_idname = "angelo.mograph_fields_card"
    bl_label = "Fields & Motion Graphics"
    bl_description = "Open the Fields and Motion Graphics card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _MoGraphFieldsSource(scope)
        card = card_mod.MoGraphFieldsCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_mograph_fields_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "mograph_fields", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.mograph_fields_card", owner="mograph_fields_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("mograph_fields")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
