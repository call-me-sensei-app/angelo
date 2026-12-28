# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Multi-Physics, Material Fracture, Sculpt Layers & Terrain Erosion Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    material_fracture_ops as mf,
    multiphysics_ops as mp,
    pro_dcc_ops as pd,
    sculpt_proc_ops as sp,
    terrain_crowd_ops as tc,
    v260_card_ctx as card_ctx,
    v27_physics_card as card_mod,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Multi-Physics, Fracture & World")
WHY = n_("Coupled cloth/hair/rigid solver, material fracture, sculpt layers & terrain erosion")
GLYPH = "v27_physics"
_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated physics / fracture / world simulation.")
_MSG_ERR = n_("Could not run physics action: {reason}")


class _V27PhysicsSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        kc = card_keep_clear.view_screen([mesh] if mesh is not None else [])
        return card_mod.Snapshot(mesh.name if mesh else "", len(card_ctx.scope_selected(self.scope)), kc)

    def apply(self, action, material, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        sim_f = max(4, int(p.get("sim_frames", 16)))
        shards = max(4, int(p.get("shard_count", 16)))
        substeps = max(1, min(16, int(p.get("substeps", 2))))
        grid_sz = max(16, min(192, int(p.get("grid_size", 24))))
        cloth_mat = str(p.get("cloth_material") or "COTTON_DENIM")
        brush_t = str(p.get("brush_type") or "INFLATE")
        brush_str = float(p.get("brush_strength", 0.12))
        mpm_mat = str(p.get("mpm_material") or "SNOW")
        tear = bool(p.get("enable_tearing", True))
        try:
            if action == "open_crowd_rvo":
                bpy.ops.angelo.pro_scene_card("INVOKE_DEFAULT", target_tab="crowd_rvo")
                return (True, "success", iface_("Opened Procedural Crowds (RVO2 Simulation)."), "")
            if action == "mpm_sim":
                pd.apply_mpm_continuum_sim(ctx, {
                    "kind": "mpm_continuum_sim", "target": None,
                    "parameters": {
                        "continuum_material": mpm_mat, "sim_name": f"Angelo_MPM_{mpm_mat}",
                        "particle_count": 512, "grid_res": min(48, grid_sz),
                        "frames": min(60, sim_f), "substeps": max(2, substeps),
                        "domain_size_m": 3.0, "emitter_center": [0.0, 0.0, 1.2],
                        "emitter_radius": 0.35, "initial_velocity": [0.0, 0.0, 0.0],
                        "youngs_modulus": 1.4e5, "friction_angle_deg": 32.0,
                        "yield_stress": 2000.0, "seed": 42,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            mesh = card_ctx.scope_active_mesh(self.scope)
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            if action == "multiphysics":
                mp.apply_multiphysics_coupled_sim(ctx, {
                    "kind": "multiphysics_coupled_sim", "target": None,
                    "parameters": {
                        "cloth_objects": [mesh.name], "strand_objects": [], "rigid_objects": [],
                        "soft_body_objects": [], "material_preset": cloth_mat,
                        "frames": sim_f, "substeps": substeps, "gravity_z": -9.80665,
                        "wind_vec": [0.0, 0.0, 0.0], "ground_z": 0.0,
                        "enable_tearing": tear, "tear_strain_override": None, "bake_keyframes": False,
                    },
                })
            elif action == "fracture":
                mf.apply_material_fracture_sim(ctx, mesh, {
                    "kind": "material_fracture_sim", "target": None,
                    "parameters": {
                        "material_type": material, "shard_count": shards, "seed": 42,
                        "impact_point": [0.0, 0.0, 0.5], "impact_impulse_ns": 140.0,
                        "field_radius": 0.8, "glue_strength_mpa": None,
                        "sim_frames": sim_f, "ground_z": 0.0, "explode_preview": 0.02,
                        "separate_shards": False,
                    },
                })
            elif action == "erosion":
                tc.apply_terrain_erosion_sim(ctx, mesh, {
                    "kind": "terrain_erosion_sim", "target": None,
                    "parameters": {
                        "grid_size": grid_sz, "terrain_size_m": 20.0, "height_scale": 4.0,
                        "hydraulic_steps": sim_f, "thermal_steps": max(4, sim_f // 2), "rain_rate": 0.02,
                        "evaporation": 0.15, "talus_angle_deg": 35.0, "seed": 7, "bake_masks": True,
                    },
                })
            elif action == "sculpt":
                sp.apply_sculpt_layer_ops(ctx, mesh, {
                    "kind": "sculpt_layer_ops", "target": None,
                    "parameters": {
                        "operation": "STAMP_BRUSH", "layer_name": "Detail_01",
                        "strength": 1.0, "muted": False, "solo": False, "invert": False,
                        "mask_vertex_group": None, "brush_type": brush_t,
                        "center": [0.0, 0.0, 0.0], "radius": 0.6, "brush_strength": brush_str,
                    },
                })
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_v27_physics_card(bpy.types.Operator):
    """Open the Multi-Physics, Fracture & World card"""

    bl_idname = "angelo.v27_physics_card"
    bl_label = "Multi-Physics, Fracture & World"
    bl_description = "Open the Multi-Physics, Fracture, and World card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _V27PhysicsSource(scope)
        card = card_mod.V27PhysicsCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_v27_physics_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "v27_physics", TITLE, WHY, glyph=GLYPH, order=71,
        operator="angelo.v27_physics_card", owner="v27_physics_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("v27_physics")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
