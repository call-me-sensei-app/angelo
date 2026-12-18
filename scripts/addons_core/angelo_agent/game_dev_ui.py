# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated Game Dev Studio Blender operator and backend adapter (Cage Bake, UV, LOD, Hulls, Preflight & Live Link)."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    engine_asset_ops as eng_ops,
    game_cage_bake_ops as bake_ops,
    game_dev_card as card_mod,
    game_lod_hulls_ops as lod_ops,
    game_uv_engine_ops as uv_ops,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Game Dev Studio")
WHY = n_("Cage PBR bake, UV/trim prep, LOD chains, collision hulls, preflight & live engine link")
GLYPH = "engine_export"

WAVE2_CHAT_DESTINATION = {
    "id": "game_dev",
    "operator": "angelo.game_dev_card",
    "owner": "game_dev_ui",
    "glyph": GLYPH,
    "opens": "card",
    "parent": "workflows",
}

_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_BAKE_OK = n_("Baked cage PBR maps ({res}px) for '{name}' into {folder}.")
_MSG_UV_OK = n_("Applied UV/Trim prep ({op}) on '{name}'.")
_MSG_LOD_OK = n_("Generated {count} LOD meshes for '{name}'.")
_MSG_HULL_OK = n_("Created {count} collision hulls ({mode}) for '{name}'.")
_MSG_PREFLIGHT_OK = n_("Preflight check for '{name}': {tris} triangles, {issues} issues.")
_MSG_INSPECT_OK = n_("Found {count} Geometry Nodes parameters on modifier '{mod}'.")
_MSG_LINK_OK = n_("Exported {engine} live controls for '{name}' to {folder}.")
_MSG_LINK_AUTH = n_("Session auth token configured for Angelo Link live recook.")
_MSG_ERR = n_("Game Dev action failed: {reason}")

_HULL_NAMING_BY_PROFILE = {
    "UE5_HUMANOID": "UNREAL_UCX",
    "UNITY_HUMANOID": "UNITY_COLLIDER",
    "GODOT_HUMANOID": "GODOT_COLONLY",
    "VRM_HUMANOID": "UNITY_COLLIDER",
}

_SESSION_AUTH_TOKEN = ""


def session_auth_token():
    """Return the process-private Angelo Link session token (never exported to os.environ)."""
    return _SESSION_AUTH_TOKEN


def clear_session_auth_token():
    global _SESSION_AUTH_TOKEN
    _SESSION_AUTH_TOKEN = ""


class _GameDevSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        mesh = card_ctx.scope_active_mesh(self.scope)
        gn_mod = ""
        if mesh is not None:
            found = next((m.name for m in mesh.modifiers if m.type == "NODES" and m.node_group is not None), "")
            gn_mod = found
        kc = card_keep_clear.view_screen([mesh] if mesh is not None else [])
        out_dir = pal.resolve_project_output_dir("Exports/GameDev")
        return card_mod.Snapshot(mesh.name if mesh else "", gn_mod, out_dir, kc)

    def apply(self, action, params, host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        mesh = card_ctx.scope_active_mesh(self.scope)
        if mesh is None:
            return (False, "warn", rpt_(_MSG_NO_SEL), "")
        p = params or {}
        out_dir = pal.resolve_project_output_dir("Exports/GameDev", custom_path=p.get("output_dir", ""))
        try:
            if action == "cage_bake":
                res = max(64, min(2048, int(p.get("bake_res", 512))))
                bake_ops.apply_game_cage_bake(ctx, mesh, {
                    "kind": "game_cage_bake", "target": mesh.name,
                    "parameters": {
                        "high_poly_object": None,
                        "cage_offset_m": float(p.get("cage_offset", 0.05)),
                        "resolution": res,
                        "maps": ["TANGENT_NORMAL", "AO", "CURVATURE", "THICKNESS"],
                        "ray_samples": 12,
                        "check_hard_edge_seams": True,
                        "output_dir": out_dir,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_BAKE_OK, res=res, name=mesh.name, folder=out_dir), "")

            if action == "uv_prep":
                uv_op = str(p.get("uv_op") or "LIGHTMAP_UV2")
                uv_ops.apply_game_uv_kit(ctx, mesh, {
                    "kind": "game_uv_kit", "target": mesh.name,
                    "parameters": {
                        "operation": uv_op,
                        "target_texel_density_px_per_m": 512.0,
                        "texture_resolution": max(64, min(4096, int(p.get("bake_res", 1024)))),
                        "lightmap_padding_px": 4,
                        "trim_strips": 4,
                        "trim_strip_index": 0,
                        "orm_layout": "ORM",
                        "ao_image": None,
                        "roughness_image": None,
                        "metallic_image": None,
                        "output_path": pal.resolve_project_output_dir("Exports/GameDev", custom_path=p.get("output_dir", ""), filename=f"{mesh.name}_ORM.png"),
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_UV_OK, op=uv_op, name=mesh.name), "")

            if action == "lod_chain":
                levels = max(1, min(4, int(p.get("lod_levels", 3))))
                base_ratio = max(0.15, min(0.85, float(p.get("lod_ratio", 0.50))))
                ratios = [round(max(0.05, min(0.95, base_ratio * (0.5 ** idx))), 3) for idx in range(levels)]
                res = lod_ops.apply_game_lod_impostor(ctx, mesh, {
                    "kind": "game_lod_impostor", "target": mesh.name,
                    "parameters": {
                        "lod_ratios": ratios,
                        "protect_uv_seams": True,
                        "protect_joints": True,
                        "bake_octahedral_impostor": bool(p.get("bake_impostor", False)),
                        "impostor_grid": 6,
                        "impostor_resolution": 256,
                        "output_dir": out_dir,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                info = res.get("game_lod_impostor", {}) if isinstance(res, dict) else {}
                return (True, "success", rpt_(_MSG_LOD_OK, count=len(info.get("lods", ratios)), name=mesh.name), "")

            if action == "collision_hulls":
                mode = str(p.get("hull_mode") or "CONVEX_DECOMPOSITION")
                naming = _HULL_NAMING_BY_PROFILE.get(str(p.get("engine_profile") or "UE5_HUMANOID"), "UNREAL_UCX")
                res = lod_ops.apply_game_collision_hulls(ctx, mesh, {
                    "kind": "game_collision_hulls", "target": mesh.name,
                    "parameters": {
                        "mode": mode,
                        "max_hulls": max(1, min(32, int(p.get("max_hulls", 8)))),
                        "concavity_threshold": 0.08,
                        "naming_convention": naming,
                        "clearance_check": True,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                info = res.get("game_collision_hulls", {}) if isinstance(res, dict) else {}
                return (True, "success", rpt_(_MSG_HULL_OK, count=info.get("hull_count", 1), mode=mode, name=mesh.name), "")

            if action == "preflight":
                profile = str(p.get("engine_profile") or "UE5_HUMANOID")
                res = uv_ops.apply_game_preflight_export(ctx, {
                    "kind": "game_preflight_export", "target": None,
                    "parameters": {
                        "operation": "PREFLIGHT_AUDIT",
                        "target_profile": profile,
                        "target_objects": [mesh.name],
                        "armature": None,
                        "max_triangles": 65000,
                        "max_bone_influences": 4,
                        "output_dir": out_dir,
                    },
                })
                return (True, "success", rpt_(_MSG_PREFLIGHT_OK, name=mesh.name, tris=res.get("total_triangles", 0), issues=res.get("issue_count", 0)), "")

            if action == "inspect_link":
                mod_name = str(p.get("modifier_name") or "").strip() or None
                res = eng_ops.apply_engine_asset_link(ctx, {
                    "kind": "engine_asset_link", "target": None,
                    "parameters": {
                        "operation": "INSPECT_PARAMS",
                        "target_object": mesh.name,
                        "modifier_name": mod_name,
                    },
                })
                return (True, "success", rpt_(_MSG_INSPECT_OK, count=len(res.get("params", ())), mod=res.get("modifier", "")), "")

            if action == "export_link":
                global _SESSION_AUTH_TOKEN
                token = str(p.get("auth_token") or "").strip()
                if token:
                    _SESSION_AUTH_TOKEN = token
                engine = str(p.get("link_engine") or "ALL")
                mod_name = str(p.get("modifier_name") or "").strip() or None
                eng_ops.apply_engine_asset_link(ctx, {
                    "kind": "engine_asset_link", "target": None,
                    "parameters": {
                        "operation": "EXPORT_ASSET_BRIDGE",
                        "target_object": mesh.name,
                        "modifier_name": mod_name,
                        "target_engine": engine,
                        "output_dir": out_dir,
                        "stream_glb": bool(p.get("stream_glb", True)),
                    },
                })
                body = rpt_(_MSG_LINK_AUTH) if token else ""
                return (True, "success", rpt_(_MSG_LINK_OK, engine=engine, name=mesh.name, folder=out_dir), body)
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        return (False, "warn", rpt_(_MSG_ERR, reason=str(action)), "")


class ANGELO_OT_game_dev_card(bpy.types.Operator):
    """Open the dedicated Game Dev Studio card"""

    bl_idname = "angelo.game_dev_card"
    bl_label = "Game Dev Studio"
    bl_description = "Open the Game Dev Studio card for Cage Bake, UV/Trim, LODs, Colliders, Preflight & Live Engine Link"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _GameDevSource(scope)
        card = card_mod.GameDevCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_game_dev_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "game_dev", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.game_dev_card", owner="game_dev_ui", opens="card",
    ))


def unregister():
    clear_session_auth_token()
    chat_destinations.unregister("game_dev")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
