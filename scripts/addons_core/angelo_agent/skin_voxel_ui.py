# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geodesic Voxel Skinning, Weight Layers & Cached Playback Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    skin_voxel_card as card_mod,
    skin_voxel_ops as sv,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Geodesic Skinning & Playback")
WHY = n_("Solid geodesic voxel skin binding, skin weight layers & cached playback")
GLYPH = "skin_voxel"
_MSG_NO_SEL = n_("Select a mesh object (and armature to bind).")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated geodesic skin weights / playback cache.")
_MSG_ERR = n_("Could not run skinning action: {reason}")


def _find_mesh_and_arm(scope):
    sel = card_ctx.scope_selected(scope)
    active = scope.active() if scope else bpy.context.active_object
    if active and active not in sel:
        sel.append(active)
    mesh = next((o for o in sel if o.type == "MESH"), None)
    arm = next((o for o in sel if o.type == "ARMATURE"), None)
    if arm is None and mesh is not None:
        mod = next((m for m in mesh.modifiers if m.type == "ARMATURE" and m.object), None)
        arm = mod.object if mod else None
    return mesh, arm


class _SkinVoxelSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh, arm = _find_mesh_and_arm(self.scope)
        cnt = len(sv._load_skin_layers(mesh)["layers"]) if mesh else 0
        kc = card_keep_clear.view_screen([o for o in (mesh, arm) if o is not None])
        from .playback_cache_live import playback_cache_status
        st = playback_cache_status()
        span = max(1, int(st["frame_end"]) - int(st["frame_start"]) + 1)
        frac = min(1.0, float(st["cached_count"]) / float(span)) if st["cached_count"] > 0 else 0.0
        return card_mod.Snapshot(mesh.name if mesh else "", arm.name if arm else "", cnt, kc, frac)

    def apply(self, action, voxel_res, host=None, params=None):
        mesh, arm = _find_mesh_and_arm(self.scope)
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        falloff = float(p.get("falloff", 4.0))
        bind_mode = str(p.get("bind_mode") or "GEODESIC_VOXEL")
        max_inf = max(1, min(8, int(p.get("max_influences", 4))))
        cache_step = max(1, min(16, int(p.get("cache_step", 1))))
        bg_cache = bool(p.get("bg_cache", True))
        try:
            if action == "warm_cache":
                sv.apply_playback_cache_manage(ctx, {
                    "kind": "playback_cache_manage", "target": None,
                    "parameters": {"operation": "ENABLE_BACKGROUND" if bg_cache else "ENABLE_AND_WARM",
                                   "step": cache_step, "cache_physics": True},
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            if action == "voxel_bind":
                if arm is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                sv.apply_skin_voxel_bind(ctx, mesh, {
                    "kind": "skin_voxel_bind", "target": None,
                    "parameters": {"armature": arm.name, "voxel_resolution": int(voxel_res),
                                   "falloff": falloff, "max_influences": max_inf, "bind_mode": bind_mode,
                                   "add_armature_modifier": True},
                })
            elif action == "init_bake":
                sv.apply_skin_weight_layer(ctx, mesh, {
                    "kind": "skin_weight_layer", "target": None,
                    "parameters": {"operation": "INIT_BASE", "weight_value": 0.5},
                })
            elif action == "mirror_x":
                sv.apply_skin_weight_layer(ctx, mesh, {
                    "kind": "skin_weight_layer", "target": None,
                    "parameters": {"operation": "MIRROR_X", "weight_value": 0.5},
                })
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_skin_voxel_card(bpy.types.Operator):
    """Open the Geodesic Skinning & Playback card"""

    bl_idname = "angelo.skin_voxel_card"
    bl_label = "Geodesic Skinning & Playback"
    bl_description = "Open the Geodesic Skinning and Playback card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _SkinVoxelSource(scope)
        card = card_mod.SkinVoxelCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_skin_voxel_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "skin_voxel", TITLE, WHY, glyph=GLYPH, order=64,
        operator="angelo.skin_voxel_card", owner="skin_voxel_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("skin_voxel")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
