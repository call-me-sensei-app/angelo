# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated Game Dev Studio Blender operator and backend adapter (Cage Bake, UV, LOD, Hulls, Preflight & Live Link)."""

import json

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
        from . import splat_mesh as smesh
        from .studios.gsplat_rig.gn_rig_builder import read_rig_modifier_params
        from .studios.gsplat_rig.spec import RIG_MODIFIER_NAME

        mesh = card_ctx.scope_active_mesh(self.scope)
        active_obj = self.scope.active() if self.scope is not None else getattr(bpy.context, "active_object", None)
        selected = card_ctx.scope_selected(self.scope)
        splat = active_obj if smesh.is_splat_cloud(active_obj) else None
        if splat is None:
            splat = next((o for o in selected if smesh.is_splat_cloud(o)), None)
        if mesh is None and splat is not None:
            mesh = next((o for o in selected if o is not splat and getattr(o, "type", None) == "MESH"), None)

        gn_mod = ""
        mesh_has_uv = False
        mesh_tex_count = 0
        if mesh is not None:
            found = next((m.name for m in mesh.modifiers if m.type == "NODES" and m.node_group is not None), "")
            gn_mod = found
            mesh_has_uv = bool(getattr(mesh.data, "uv_layers", None) and len(mesh.data.uv_layers) > 0)
            tex_names = set()
            for mat in (getattr(mesh.data, "materials", None) or ()):
                if mat is not None and getattr(mat, "use_nodes", False) and mat.node_tree is not None:
                    for nd in mat.node_tree.nodes:
                        if getattr(nd, "type", "") == "TEX_IMAGE" and getattr(nd, "image", None) is not None:
                            tex_names.add(nd.image.name)
            mesh_tex_count = len(tex_names)

        splat_name = splat.name if splat is not None else ""
        splat_count = len(splat.data.points) if splat is not None else 0
        splat_bound_mesh = ""
        splat_has_rig = False
        splat_heatmap_on = False
        splat_topology_ok = True
        splat_sh_degree = 0
        splat_scale_mode = ""
        splat_scale_mult = 1.0
        splat_opacity_mult = 1.0
        if splat is not None:
            splat_heatmap_on = bool(splat.get("angelo_gsplat_heatmap_on", False))
            attrs = getattr(splat.data, "attributes", None)
            if attrs is not None:
                sh_cnt = 0
                while f"radiance:sh_{sh_cnt}" in attrs:
                    sh_cnt += 1
                splat_sh_degree = 3 if sh_cnt >= 15 else (2 if sh_cnt >= 8 else (1 if sh_cnt >= 3 else 0))
            rmod = splat.modifiers.get(RIG_MODIFIER_NAME)
            if rmod is not None and rmod.type == "NODES" and rmod.node_group is not None:
                splat_has_rig = True
                rp = read_rig_modifier_params(rmod)
                splat_bound_mesh = str(rp.get("source_mesh") or "")
                splat_scale_mode = str(rp.get("deform_scale_mode") or "ANISOTROPIC")
                splat_scale_mult = float(rp.get("splat_scale_mult", 1.0) or 1.0)
                splat_opacity_mult = float(rp.get("opacity_mult", 1.0) or 1.0)
                bverts = int(splat.get("angelo_gsplat_bound_verts", 0) or rp.get("bound_verts", 0) or 0)
                if splat_bound_mesh:
                    src_m = bpy.data.objects.get(splat_bound_mesh)
                    if src_m is None or src_m.type != "MESH":
                        splat_topology_ok = False
                    elif bverts > 0 and len(src_m.modifiers) == 0:
                        splat_topology_ok = len(src_m.data.vertices) == bverts

        sc = getattr(self.scope, "scene", None) if self.scope is not None else getattr(bpy.context, "scene", None)
        f_start = int(getattr(sc, "frame_start", 1) or 1)
        f_end = int(getattr(sc, "frame_end", 24) or 24)
        focus_objs = [o for o in (mesh, splat) if o is not None]
        kc = card_keep_clear.view_screen(focus_objs)
        out_dir = pal.resolve_project_output_dir("Exports/GameDev")
        gs_out_dir = pal.resolve_project_output_dir("Exports/4DGS")
        return card_mod.Snapshot(
            mesh.name if mesh else "", gn_mod, out_dir, kc,
            splat_name=splat_name, splat_count=splat_count, splat_bound_mesh=splat_bound_mesh,
            splat_has_rig=splat_has_rig, splat_heatmap_on=splat_heatmap_on,
            splat_topology_ok=splat_topology_ok, splat_sh_degree=splat_sh_degree,
            splat_scale_mode=splat_scale_mode, splat_scale_mult=splat_scale_mult,
            splat_opacity_mult=splat_opacity_mult, mesh_has_uv=mesh_has_uv, mesh_tex_count=mesh_tex_count,
            scene_frame_start=f_start, scene_frame_end=f_end, default_gs_output_dir=gs_out_dir,
        )

    def apply(self, action, params, host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        if action in {
            "gs_mesh_to_anim", "gs_bind_captured", "gs_update_rig", "gs_heatmap",
            "gs_optimize", "gs_unbind", "gs_remove", "gs_export_4dgs",
        }:
            return self._apply_gsplat_action(ctx, action, p)
        mesh = card_ctx.scope_active_mesh(self.scope)
        out_dir = pal.resolve_project_output_dir("Exports/GameDev", custom_path=p.get("output_dir", ""))
        try:
            if action in {"cage_match", "cage_init", "cage_auto_unskew", "cage_preview_rays"}:
                if action != "cage_match" and mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                from .studios.bake_skew_cage.ops import apply_bake_skew_cage_ops

                op_map = {
                    "cage_match": "MATCH_BY_NAME",
                    "cage_init": "AUTO_CAGE",
                    "cage_auto_unskew": "AUTO_UNSKEW",
                    "cage_preview_rays": "BAKE_PREVIEW",
                }
                req = {"operation": op_map[action]}
                if mesh is not None and action != "cage_match":
                    req["target_object"] = mesh.name
                rec = apply_bake_skew_cage_ops(ctx, {"kind": "bake_skew_cage_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed"):
                    card_ctx.push_undo(iface_(TITLE))
                m = rec.get("measured") or {}
                warns = rec.get("warnings") or []
                warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
                if action == "cage_match":
                    title = iface_("Matched {n} _low/_high pairs.", n=len(m.get("pairs") or ()))
                elif action == "cage_init":
                    title = iface_("Initialized paintable cage (max {mm:.1f} mm).", mm=float(m.get("max_offset_mm", 0.0)))
                elif action == "cage_preview_rays":
                    title = iface_("Bake ray preview: {hit:.1f}% hit ({miss} miss).", hit=float(m.get("hit_rate_pct", 0.0)), miss=int(m.get("miss_count", 0)))
                else:
                    title = iface_("Auto-unskewed cage normals on '{name}'.", name=mesh.name)
                return (True, ("warn" if warn_body else "success"), title, warn_body)

            if action in {"shader_inspect", "shader_translate", "shader_bake", "shader_export"}:
                if action != "shader_inspect" and mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                from .studios.shader_translate.ops import apply_shader_translate_ops

                op_map = {
                    "shader_inspect": "INSPECT",
                    "shader_translate": "TRANSLATE",
                    "shader_bake": "BAKE_FALLBACKS",
                    "shader_export": "EXPORT_BUNDLE",
                }
                mat_name = mesh.active_material.name if (mesh is not None and mesh.active_material is not None) else None
                req = {"operation": op_map[action], "targets": ["UE5", "UNITY_URP", "UNITY_HDRP", "GODOT", "THREE_TSL"]}
                if mat_name:
                    req["material_name"] = mat_name
                if action in {"shader_bake", "shader_export"}:
                    req["output_dir"] = out_dir
                if action == "shader_translate":
                    req["receipt"] = "FULL"
                rec = apply_shader_translate_ops(ctx, {"kind": "shader_translate_ops", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                m = rec.get("measured") or {}
                warns = rec.get("warnings") or []
                warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
                if action == "shader_translate":
                    written = 0
                    for tr in (m.get("translations") or ()):
                        mname = str(tr.get("material") or mat_name or "Material")
                        tgt = str(tr.get("target") or "SHADER")
                        code = tr.get("code") or tr.get("hlsl") or tr.get("python_recipe")
                        if isinstance(code, str) and code.strip():
                            tname = f"Angelo_{mname}_{tgt}"[:60]
                            txt = bpy.data.texts.get(tname) or bpy.data.texts.new(tname)
                            txt.clear()
                            txt.write(code)
                            written += 1
                    title = iface_("Translated {n} targets ({w} text blocks in Text Editor · grey risk {g}).", n=int(m.get("translations_total", 0)), w=written, g=int(m.get("grey_risk", 0)))
                elif action == "shader_inspect":
                    title = iface_("Shader Audit: {n} materials, {g} grey-risk nodes.", n=int(m.get("materials_total", 0)), g=int(m.get("grey_risk", 0)))
                elif action == "shader_bake":
                    if rec.get("scene_changed"):
                        card_ctx.push_undo(iface_(TITLE))
                    title = iface_("Baked {n} fallback maps (residual grey risk {g}).", n=len(m.get("bakes") or ()), g=int(m.get("grey_risk", 0)))
                else:
                    title = iface_("Exported {n} shader bundle files to {folder}.", n=int(m.get("emitted_files_total", 0)), folder=str(m.get("output_dir") or out_dir))
                return (True, ("warn" if warn_body else "success"), title, warn_body)

            if action in {"ld_spawn_dummy", "ld_create_shape", "ld_check_traversal", "ld_sync_booleans",
                          "ld_apply_grid", "ld_place_marker", "ld_toggle_walkability"}:
                from .studios.level_blockout import ops as ld_ops
                if action == "ld_check_traversal":
                    scene = ctx.scene
                    stairs_obj = next(
                        (o for o in scene.objects if o.type == "MESH" and ("Stairs" in o.name or o.get("angelo_ld_shape"))),
                        None,
                    )
                    if stairs_obj is not None:
                        loc = stairs_obj.matrix_world.translation
                        pa = [float(loc.x), float(loc.y), float(loc.z)]
                        pb = [float(loc.x), float(loc.y + max(1.0, float(stairs_obj.dimensions.y))),
                              float(loc.z + max(0.3, float(stairs_obj.dimensions.z)))]
                    else:
                        pa, pb = [0.0, 0.0, 0.0], [1.5, 0.0, 0.35]
                    res = ld_ops.apply_level_blockout_ops(ctx, {
                        "kind": "level_blockout_ops",
                        "parameters": {
                            "action": "CHECK_TRAVERSAL",
                            "point_a": pa,
                            "point_b": pb,
                            "continuous_surface": True,
                            "player_profile": "FPS_STANDARD",
                        },
                    })
                    verdict = str(res.get("verdict") or "WALKABLE")
                    scene["angelo_ld_last_traversal"] = json.dumps({"verdict": verdict, "point_a": pa, "point_b": pb})
                    return (True, "success", iface_("Traversal check: {verdict}", verdict=verdict), "")
                act_map = {
                    "ld_spawn_dummy": {"action": "SPAWN_SCALE_DUMMY", "name": "Angelo_LD_ScaleDummy"},
                    "ld_create_shape": {"action": "CREATE_SHAPE", "shape": "STAIRS_STRAIGHT", "name": "Angelo_LD_Stairs"},
                    "ld_sync_booleans": {"action": "SYNC_BOOLEANS"},
                    "ld_apply_grid": {"action": "APPLY_GRID_MATERIAL", "target": mesh.name if mesh else None, "category": "FLOOR"},
                    "ld_place_marker": {"action": "PLACE_MARKER", "marker_type": "PLAYER_SPAWN", "name": "Angelo_LD_PlayerSpawn"},
                    "ld_toggle_walkability": {"action": "TOGGLE_OVERLAY", "overlay_mode": "WALKABILITY"},
                }
                base_p = {"location": [0.0, 0.0, 0.0], "player_profile": "FPS_STANDARD", **act_map[action]}
                ld_ops.apply_level_blockout_ops(ctx, {"kind": "level_blockout_ops", "parameters": base_p})
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_("Level Blockout: {act} complete.", act=base_p["action"]), "")

            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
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

            if action in {"game_ready_run", "game_ready_restore"}:
                from .studios.game_ready.ops import apply_game_ready_pipeline
                gr_eng = str(p.get("gr_engine") or "UNREAL").upper()
                op_nm = "RUN" if action == "game_ready_run" else "RESTORE"
                req = {
                    "operation": op_nm,
                    "source": mesh.name,
                    "target_tris": max(200, int(p.get("target_faces", 2500)) * 2),
                    "texture_size": max(128, min(2048, int(p.get("bake_res", 512)))),
                    "engine": gr_eng,
                    "delight": bool(p.get("gr_delight", True)),
                    "output_dir": out_dir,
                    "overwrite": True,
                }
                rec = apply_game_ready_pipeline(ctx, {"kind": "game_ready_pipeline", "target": None, "parameters": req})
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                card_ctx.push_undo(iface_(TITLE))
                m = rec.get("measured") or {}
                if action == "game_ready_run":
                    body = iface_(
                        "{tin} -> {tout} tris · UV {cov}% · {nfiles} maps",
                        tin=m.get("tris_in", 0), tout=m.get("tris_out", 0),
                        cov=round(float(m.get("uv_coverage", 0.0)) * 100.0, 1),
                        nfiles=len(m.get("files") or ()),
                    )
                    return (True, "success", iface_("Built game-ready asset for '{name}'.", name=mesh.name), body)
                return (True, "success", iface_("Restored source mesh '{name}'.", name=mesh.name), "")

            if action in {"vat_bake", "flipbook_pack", "livelink_v2", "ai_mesh_cleanup"}:
                from .studios.vat_livelink.ops import apply_vat_livelink_ops
                op_map = {
                    "vat_bake": ("VAT_BAKE", n_("Baked VAT textures and shaders for '{name}'.")),
                    "flipbook_pack": ("FLIPBOOK_PACK", n_("Packed flipbook sprite sheet for '{name}'.")),
                    "livelink_v2": ("LIVE_LINK_V2_EXPORT", n_("Exported Live Link v2 bundle for '{name}'.")),
                    "ai_mesh_cleanup": ("AI_MESH_CLEANUP", n_("Cleaned AI mesh '{name}'.")),
                }
                op_code, ok_tpl = op_map[action]
                rec = apply_vat_livelink_ops(ctx, {
                    "kind": "vat_livelink_ops", "target": None,
                    "parameters": {
                        "operation": op_code,
                        "target_object": mesh.name,
                        "vat_mode": str(p.get("vat_mode") or "SOFT_BODY"),
                        "engine": str(p.get("link_engine") or "ALL"),
                        "frame_start": 1,
                        "frame_end": max(2, int(p.get("vat_frames", 24))),
                        "target_faces": max(100, int(p.get("target_faces", 2500))),
                        "output_dir": out_dir,
                    },
                })
                if not rec.get("ok"):
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
                if rec.get("scene_changed", True):
                    card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_(ok_tpl, name=mesh.name), "")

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

    def _apply_gsplat_action(self, ctx, action, p):
        from . import splat_mesh as smesh
        from .studios.gsplat_rig.ops import apply_gsplat_rig_ops

        snap = self.snapshot()
        mesh_nm = snap.mesh_name or None
        splat_nm = snap.splat_name or None
        active_obj = self.scope.active() if self.scope is not None else getattr(bpy.context, "active_object", None)
        if not splat_nm and active_obj is not None and smesh.is_splat_cloud(active_obj):
            splat_nm = active_obj.name
        try:
            if action == "gs_mesh_to_anim":
                if not mesh_nm:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {
                        "operation": "MESH_TO_ANIMATED_SPLATS",
                        "target_object": mesh_nm,
                        "target_splats": int(p.get("gs_target_splats", 35000)),
                        "sampling_mode": str(p.get("gs_sampling") or "ADAPTIVE"),
                        "silhouette_sharpness": float(p.get("gs_silhouette", 0.75)),
                        "deform_scale_mode": str(p.get("gs_scale_mode") or "ANISOTROPIC"),
                        "attach_rig": bool(p.get("gs_attach_rig", True)),
                        "relight": bool(p.get("gs_relight", True)),
                        "hide_source": bool(p.get("gs_hide_source", False)),
                        "_select_new": True,
                    },
                })
            elif action == "gs_bind_captured":
                if not splat_nm or not mesh_nm:
                    return (False, "warn", iface_("Select both a 3DGS cloud and a proxy/rigged Mesh."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {
                        "operation": "BIND_CAPTURED_SPLATS",
                        "target_object": splat_nm,
                        "source_mesh": mesh_nm,
                        "deform_scale_mode": str(p.get("gs_scale_mode") or "ANISOTROPIC"),
                        "rotate_sh_l1": True,
                    },
                })
            elif action == "gs_update_rig":
                if not splat_nm:
                    return (False, "warn", iface_("Select a rigged 3DGS PointCloud first."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {
                        "operation": "UPDATE_RIG_PARAMS",
                        "target_object": splat_nm,
                        "deform_scale_mode": str(p.get("gs_scale_mode") or "ANISOTROPIC"),
                        "splat_scale_mult": float(p.get("gs_scale_mult", 1.0)),
                        "opacity_mult": float(p.get("gs_opacity_mult", 1.0)),
                    },
                })
            elif action == "gs_heatmap":
                if not splat_nm:
                    return (False, "warn", iface_("Select a 3DGS PointCloud first."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {"operation": "DENSITY_HEATMAP", "target_object": splat_nm},
                })
            elif action == "gs_optimize":
                if not splat_nm:
                    return (False, "warn", iface_("Select a 3DGS PointCloud first."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {
                        "operation": "OPTIMIZE_SPLATS",
                        "target_object": splat_nm,
                        "keep_ratio": float(p.get("gs_keep_ratio", 0.50)),
                        "preserve_detail_weight": 0.85,
                        "hide_source": bool(p.get("gs_hide_source", False)),
                        "_select_new": True,
                    },
                })
            elif action == "gs_unbind":
                if not splat_nm:
                    return (False, "warn", iface_("Select a rigged 3DGS PointCloud first."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {"operation": "UNBIND_RIG", "target_object": splat_nm, "bake_current_pose": True},
                })
            elif action == "gs_remove":
                if not splat_nm:
                    return (False, "warn", iface_("Select a 3DGS PointCloud to remove."), "")
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {"operation": "REMOVE", "target_object": splat_nm},
                })
            elif action == "gs_export_4dgs":
                if not splat_nm:
                    return (False, "warn", iface_("Select a 3DGS PointCloud first."), "")
                out_dir = pal.resolve_project_output_dir("Exports/4DGS", custom_path=p.get("gs_output_dir", ""))
                f_start = int(p.get("gs_frame_start", 1))
                f_end = max(f_start, int(p.get("gs_frame_end", 24)))
                rec = apply_gsplat_rig_ops(ctx, {
                    "kind": "gsplat_rig_ops",
                    "parameters": {
                        "operation": "BAKE_4DGS_SEQUENCE",
                        "target_object": splat_nm,
                        "output_dir": out_dir,
                        "export_format": str(p.get("gs_export_fmt") or "SPZ_V2"),
                        "frame_start": f_start,
                        "frame_end": f_end,
                        "overwrite": bool(p.get("gs_overwrite", False)),
                    },
                })
            else:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(action)), "")
            if not rec.get("ok"):
                return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
            if rec.get("scene_changed", True):
                card_ctx.push_undo(iface_(TITLE))
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or ()
            warn_line = str(warns[0]) if warns else ""
            if action == "gs_mesh_to_anim":
                ntex = len(m.get("textures_sampled") or ())
                tex_s = iface_("{n} UV textures", n=ntex) if m.get("has_uv_textures") else iface_("shader/vertex colors")
                body = warn_line or iface_("{tex} · rig {r}", tex=tex_s, r="ON" if m.get("rig_attached") else "OFF")
                return (True, "success", iface_("Created 3DGS '{name}' ({n:,} splats).",
                                                name=m.get("splat_object", ""), n=int(m.get("splat_count", 0))), body)
            if action == "gs_bind_captured":
                body = warn_line or iface_(
                    "Mean dist {d:.4f}m · SH L1 {sh}",
                    d=float(m.get("mean_bind_distance", 0.0) or 0.0),
                    sh="live" if m.get("sh_l1_rotation_active") else "off",
                )
                return (True, "success", iface_("Bound {n:,} splats to '{mesh}'.",
                                                n=int(m.get("bound_count", 0)), mesh=m.get("source_mesh", "")), body)
            if action == "gs_update_rig":
                rp = m.get("rig_params") or {}
                body = iface_("Mode {mode} · Scale {sc:.2f}x · Opacity {op:.2f}x",
                              mode=rp.get("deform_scale_mode", ""),
                              sc=float(rp.get("splat_scale_mult", 1.0)),
                              op=float(rp.get("opacity_mult", 1.0)))
                return (True, "success", iface_("Updated live rig on '{name}'.", name=m.get("splat_object", "")), body)
            if action == "gs_heatmap":
                st = iface_("enabled") if m.get("heatmap_enabled") else iface_("disabled")
                return (True, "success", iface_("Density heatmap {st}.", st=st), "")
            if action == "gs_optimize":
                body = warn_line or (iface_("Live triangle rig preserved.") if m.get("rig_preserved") else "")
                return (True, "success", iface_("Optimized splats: {a:,} -> {b:,} (-{pct}%).",
                                                a=int(m.get("splats_before", 0)), b=int(m.get("splats_after", 0)),
                                                pct=m.get("reduction_pct", 0)), body)
            if action == "gs_unbind":
                return (True, "success", iface_("Baked & unbound rig on '{name}'.", name=m.get("splat_object", "")), warn_line)
            if action == "gs_remove":
                return (True, "success", iface_("Removed 3DGS cloud '{name}'.", name=m.get("removed_object", "")), "")
            mb = round(float(m.get("total_bytes", 0)) / (1024.0 * 1024.0), 2)
            body = warn_line or iface_("{mb} MB · {d}", mb=mb, d=m.get("output_dir", ""))
            return (True, "success", iface_("Exported {n} 4DGS {fmt} frames.",
                                            n=m.get("frame_count", 0), fmt=m.get("format", "")), body)
        except (RefusalError, ValueError, RuntimeError) as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")


class ANGELO_OT_game_dev_card(bpy.types.Operator):
    """Open the dedicated Game Dev Studio card"""

    bl_idname = "angelo.game_dev_card"
    bl_label = "Game Dev Studio"
    bl_description = "Open the Game Dev Studio card for AI->Game-Ready, Cage Bake, UV/Trim, LODs, Colliders, Preflight & Live Engine Link"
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
        src = _GameDevSource(scope)
        card = card_mod.GameDevCard(src)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("game_dev")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_game_dev_card,)


def register():
    from .studios.level_blockout import booleans as ld_bool, viewport as ld_vp
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    ld_bool.register()
    ld_vp.register()
    chat_destinations.register(chat_destinations.Feature(
        "game_dev", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.game_dev_card", owner="game_dev_ui", opens="card",
    ))


def unregister():
    from .studios.level_blockout import booleans as ld_bool, viewport as ld_vp
    clear_session_auth_token()
    ld_vp.unregister()
    ld_bool.unregister()
    chat_destinations.unregister("game_dev")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
