# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D PBR Layer Painter Blender operators, card adapter, and menu registration."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    pbr_brush_tool,
    pbr_paint_card as card_mod,
    pbr_paint_ops as eng,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("3D PBR Layer Painter")
WHY = n_("Non-destructive multi-channel PBR paint, fill, and material-preset stack wired to baked mesh maps")
GLYPH = "pbr_paint"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated PBR layer stack on '{name}'.")
_MSG_ERR = n_("Could not update PBR stack: {reason}")


class _PbrPaintSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return card_mod.Snapshot()
        st = eng.load_pbr_stack(obj)
        layers = st["layers"]
        top = layers[-1] if layers else {}
        return card_mod.Snapshot(
            obj.name, len(layers), card_keep_clear.view_screen([obj]),
            str(top.get("name", "")), str(top.get("blend_mode", "MIX")),
            bool(top.get("visible", True)), float(top.get("opacity", 1.0)),
        )

    def apply(self, action, preset, host=None, params=None):
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        opacity = float(p.get("opacity", 1.0))
        brush_radius = max(0.005, float(p.get("brush_radius", 0.15)))
        mirror_x = bool(p.get("mirror_x", False))
        resolution = max(64, min(2048, int(p.get("resolution", 512))))
        mask_source = str(p.get("mask_source") or "NONE")
        blend_mode = str(p.get("blend_mode") or "MIX")
        obj["angelo_pbr_brush_radius"] = brush_radius
        obj["angelo_pbr_mirror_x"] = mirror_x
        ip = getattr(getattr(bpy.context, "tool_settings", None), "image_paint", None)
        if ip is not None:
            ip.use_symmetry_x = mirror_x
            if getattr(ip, "brush", None) is not None:
                ip.brush.size = max(4, min(500, int(round(brush_radius * 240.0))))
        try:
            if action == "paint_brush":
                if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "pbr_brush_paint"):
                    bpy.ops.angelo.pbr_brush_paint("INVOKE_DEFAULT", brush_radius=brush_radius, brush_flow=opacity, mirror_x=mirror_x)
                return (True, "success", rpt_(_MSG_OK, name=obj.name), "")
            if action == "bake_maps":
                eng.bake_support_maps(obj, resolution=resolution)
            elif action == "add_fill":
                st = eng.load_pbr_stack(obj)
                st["resolution"] = resolution
                st["layers"].append({
                    "name": f"Fill_{len(st['layers']) + 1:02d}", "layer_type": "FILL", "blend_mode": blend_mode,
                    "opacity": opacity, "visible": True, "mask_source": mask_source,
                    "base_color": [0.65, 0.25, 0.25, 1.0], "roughness": 0.45, "metallic": 0.0, "height_offset": 0.0,
                })
                eng.save_pbr_stack(obj, st)
                eng.compile_pbr_stack(obj)
            elif action == "apply_smart":
                eng.apply_pbr_paint_layer(ctx, obj, {
                    "kind": "pbr_paint_layer", "target": None,
                    "parameters": {"operation": "APPLY_SMART_MATERIAL", "smart_preset": preset, "resolution": resolution,
                                   "blend_mode": blend_mode, "opacity": opacity, "visible": True, "mask_source": mask_source,
                                   "mask_threshold": 0.52, "mask_invert": False, "base_color": [0.5, 0.5, 0.5, 1.0],
                                   "roughness": 0.5, "metallic": 0.0, "height_offset": 0.0},
                })
            elif action == "compile":
                eng.compile_pbr_stack(obj)
            elif action in {"layer_vis", "layer_up", "layer_down", "layer_remove"}:
                st = eng.load_pbr_stack(obj)
                lays = st["layers"]
                if lays:
                    if action == "layer_vis":
                        lays[-1]["visible"] = not bool(lays[-1].get("visible", True))
                    elif action == "layer_remove":
                        lays.pop()
                    elif action == "layer_down" and len(lays) >= 2:
                        lays[-1], lays[-2] = lays[-2], lays[-1]
                    elif action == "layer_up" and len(lays) >= 2:
                        lays.append(lays.pop(0))
                    eng.save_pbr_stack(obj, st)
                    eng.compile_pbr_stack(obj)
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK, name=obj.name), "")


class ANGELO_OT_pbr_paint_card(bpy.types.Operator):
    """Open the Layered 3D PBR Texture Painter card"""

    bl_idname = "angelo.pbr_paint_card"
    bl_label = "3D PBR Layer Painter"
    bl_description = "Open the Layered 3D PBR Texture Painter card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _PbrPaintSource(scope)
        card = card_mod.PbrPaintCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_pbr_paint_card, pbr_brush_tool.ANGELO_OT_pbr_brush_paint)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "pbr_paint", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.pbr_paint_card", owner="pbr_paint_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("pbr_paint")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
