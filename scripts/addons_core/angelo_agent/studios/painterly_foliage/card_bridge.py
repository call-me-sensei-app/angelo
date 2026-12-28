# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender bridge connecting ``AnimeCard`` Painterly Foliage tab actions to ``painterly_foliage.ops``."""

import contextlib

import bpy

from ...display_text import operator_reason
from ...ui_text import iface_, n_
from . import build_ops, gn_builder, look_math, ops as pf_ops, presets
from .ops_helpers import resolve_canopy_object
from .spec import MAX_CARDS_CEILING, MODIFIER_NAME

FAILED = n_("Painterly Foliage action could not run")
CREATED_TREE = n_("Created {name} ({cards:,} cards)")
DRESSED_PROXY = n_("Dressed {name} ({cards:,} cards)")
RESTYLED_MESH = n_("Restyled {name} ({verts:,} smooth-normal verts)")
TUNED_PF = n_("Updated {name} ({cards:,} cards)")
REROLLED_SEED = n_("Re-rolled seed ({seed}) on {name}")
BAKED_GAME = n_("Baked {lods} game-ready LODs from {name}")
FIXED_BOUNCES = n_("Raised Cycles transparent bounces to {n}")
REMOVED_PF = n_("Removed painterly foliage from {name}")

_GEOM_CACHE = {}
_GEOM_CACHE_MAX = 64


def _err_msg(res):
    return str(res.get("message") or res.get("error") or iface_(FAILED))


def _cached_mesh_metrics(mesh):
    if mesh is None:
        return 0.0, 1.0
    key = (mesh.as_pointer(), len(mesh.vertices), len(mesh.polygons))
    hit = _GEOM_CACHE.get(key)
    if hit is not None:
        return hit
    area = build_ops.mesh_surface_area(mesh)
    radius = build_ops.mesh_bounding_radius(mesh)
    if len(_GEOM_CACHE) >= _GEOM_CACHE_MAX:
        _GEOM_CACHE.clear()
    _GEOM_CACHE[key] = (area, radius)
    return area, radius


def _nearest_tier(value, mapping, default):
    best_k, best_d = default, float("inf")
    for k, target in mapping.items():
        d = abs(float(value) - float(target))
        if d < best_d:
            best_k, best_d = k, d
    return best_k


def _find_active_canopy(scene, layer, meshes):
    active = getattr(layer.objects, "active", None) if layer is not None else None
    for cand in (active, *(meshes or ())):
        if cand is None:
            continue
        c = resolve_canopy_object(cand)
        if c is not None and (c.modifiers.get(MODIFIER_NAME) is not None or build_ops.read_meta(c)):
            return c
    return None


def snapshot_fields(scene, layer, meshes):
    """Return extra ``Snapshot`` fields for ``AnimeCard``'s Painterly Foliage tab (cached geometry metrics)."""
    canopy = _find_active_canopy(scene, layer, meshes)
    defaults = {
        "pf_name": "",
        "pf_can_bake": False,
        "pf_cards": 0,
        "pf_bounces_low": False,
        "pf_cur_bounces": 8,
        "pf_rec_bounces": 32,
        "pf_brush": "",
        "pf_palette": "",
        "pf_density": "",
        "pf_card_mode": "",
        "pf_wind": "",
        "pf_normal_blend": "",
        "pf_shadow_source": "",
        "pf_seed": 7,
    }
    if canopy is None:
        return defaults

    meta = build_ops.read_meta(canopy) or {}
    mod = canopy.modifiers.get(MODIFIER_NAME)
    can_bake = bool(mod is not None and mod.type == "NODES" and canopy.type == "MESH" and canopy.data is not None)
    est_cards, bounces_low, cur_b, rec_b = 0, False, 8, 32
    pf_density, pf_card_mode, pf_wind, pf_nblend = "MEDIUM", "FANNED", "BREEZE", "PAINTERLY"
    pf_seed = int(meta.get("seed", 7))

    if can_bake:
        vals = gn_builder.read_modifier_inputs(mod)
        area, radius = _cached_mesh_metrics(canopy.data)
        dens = float(vals.get("Density", 48.0))
        csize = float(vals.get("Card Size", 0.46))
        est_cards = look_math.estimate_card_count(area, dens, int(meta.get("max_cards", MAX_CARDS_CEILING)))
        crossings = look_math.estimate_transparent_crossings(est_cards, csize, radius)
        rec_b = look_math.recommended_transparent_bounces(crossings)
        cycles = getattr(scene, "cycles", None)
        if cycles is not None and hasattr(cycles, "transparent_max_bounces"):
            cur_b = int(cycles.transparent_max_bounces)
            bounces_low = (getattr(scene.render, "engine", "") == "CYCLES" and cur_b < rec_b)

        cfg = presets.resolve_tree_preset(meta.get("preset") or "BROADLEAF")
        base_d = max(float(cfg.get("card_density", 48.0)), 1.0)
        pf_density = _nearest_tier(dens / base_d, presets.DENSITY_TIERS, "MEDIUM")
        pf_card_mode = "BILLBOARD" if bool(vals.get("Billboard", False)) else "FANNED"
        w_str = float(vals.get("Wind Strength", 0.28))
        pf_wind = "OFF" if w_str <= 0.05 else ("GUST" if w_str >= 0.48 else "BREEZE")
        pf_nblend = _nearest_tier(float(vals.get("Normal Blend", 0.88)), presets.NORMAL_BLEND_TIERS, "PAINTERLY")
        pf_seed = int(vals.get("Seed", pf_seed))

    return {
        "pf_name": canopy.name,
        "pf_can_bake": can_bake,
        "pf_cards": int(est_cards),
        "pf_bounces_low": bool(bounces_low),
        "pf_cur_bounces": int(cur_b),
        "pf_rec_bounces": int(rec_b),
        "pf_brush": str(meta.get("brush_style") or ""),
        "pf_palette": str(meta.get("palette") or ""),
        "pf_density": pf_density if can_bake else "",
        "pf_card_mode": pf_card_mode if can_bake else "",
        "pf_wind": pf_wind if can_bake else "",
        "pf_normal_blend": pf_nblend if can_bake else "",
        "pf_shadow_source": str(meta.get("shadow_source") or "PROXY") if can_bake else "",
        "pf_seed": pf_seed,
    }


def run_painterly_action(window, scene, layer, meshes, action, options):
    """Execute one Painterly Foliage card action inside the card's bound scene/view_layer."""
    outer = {"window": window} if window is not None else {}
    inner = {"scene": scene, "view_layer": layer}
    active = meshes[0] if meshes else getattr(layer.objects, "active", None)
    if active is not None:
        inner["active_object"] = active
        inner["object"] = active
    stack = contextlib.ExitStack()
    try:
        if outer:
            stack.enter_context(bpy.context.temp_override(**outer))
        stack.enter_context(bpy.context.temp_override(**inner))
    except TypeError as error:
        stack.close()
        return False, operator_reason(error)

    with stack:
        try:
            preset_key = str(options.get("pf_preset") or "BROADLEAF").upper()
            cfg = presets.resolve_tree_preset(preset_key)
            dens_mult = presets.DENSITY_TIERS.get(str(options.get("pf_density") or "MEDIUM").upper(), 1.0)
            w_str, w_spd = presets.WIND_TIERS.get(str(options.get("pf_wind") or "BREEZE").upper(), (0.28, 1.2))
            n_blend = presets.NORMAL_BLEND_TIERS.get(str(options.get("pf_normal_blend") or "PAINTERLY").upper(), 0.88)
            brush = str(options.get("pf_brush") or cfg["brush_style"]).upper()
            palette = str(options.get("pf_palette") or cfg["palette"]).upper()
            card_mode = str(options.get("pf_card_mode") or "FANNED").upper()
            shadow_src = str(options.get("pf_shadow_source") or "PROXY").upper()
            seed = int(options.get("pf_seed", 7))

            if action == "pf_fix_bounces":
                cycles = getattr(scene, "cycles", None)
                if cycles is None or not hasattr(cycles, "transparent_max_bounces"):
                    return False, iface_("Cycles render settings are unavailable in this scene")
                rec = max(48, int(options.get("pf_rec_bounces") or 48))
                cycles.transparent_max_bounces = max(int(cycles.transparent_max_bounces), rec)
                bpy.ops.ed.undo_push(message=iface_("Raise Cycles Transparent Bounces"))
                return True, iface_(FIXED_BOUNCES, n=int(cycles.transparent_max_bounces))

            if action == "pf_create_tree":
                res = pf_ops.execute_painterly_foliage(bpy.context, {
                    "operation": "CREATE_TREE", "preset": preset_key, "brush_style": brush, "palette": palette,
                    "card_density": float(cfg["card_density"]) * float(dens_mult), "card_mode": card_mode,
                    "normal_blend": float(n_blend), "shadow_source": shadow_src,
                    "wind_strength": float(w_str), "wind_speed": float(w_spd), "seed": seed,
                })
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Create Painterly Tree"))
                return True, iface_(CREATED_TREE, name=res.get("root_object") or res.get("object", ""), cards=int(res.get("estimated_cards", 0)))

            if action == "pf_dress_proxy":
                if active is None or active.type != "MESH":
                    return False, iface_("Select a mesh proxy object first")
                res = pf_ops.execute_painterly_foliage(bpy.context, {
                    "operation": "DRESS_PROXY", "proxy_object": active.name, "brush_style": brush, "palette": palette,
                    "card_density": 48.0 * float(dens_mult), "card_mode": card_mode,
                    "normal_blend": float(n_blend), "shadow_source": shadow_src,
                    "wind_strength": float(w_str), "wind_speed": float(w_spd), "seed": seed,
                })
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Dress Painterly Canopy"))
                return True, iface_(DRESSED_PROXY, name=res.get("object", ""), cards=int(res.get("estimated_cards", 0)))

            if action == "pf_restyle_mesh":
                if active is None or active.type != "MESH":
                    return False, iface_("Select a tree or foliage mesh first")
                res = pf_ops.execute_painterly_foliage(bpy.context, {
                    "operation": "RESTYLE_MESH", "source_object": active.name,
                    "brush_style": brush, "palette": palette, "normal_blend": float(n_blend), "seed": seed,
                })
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Restyle Painterly Tree"))
                return True, iface_(RESTYLED_MESH, name=res.get("object", ""), verts=int(res.get("updated_vertices", 0)))

            if action in ("pf_tune", "pf_reroll_seed"):
                canopy = _find_active_canopy(scene, layer, meshes)
                if canopy is None or canopy.modifiers.get(MODIFIER_NAME) is None:
                    return False, iface_("Select a live Painterly Foliage canopy first")
                meta = build_ops.read_meta(canopy) or {}
                c_cfg = presets.resolve_tree_preset(meta.get("preset") or preset_key)
                tune_params = {"operation": "SET_PARAMS", "target_object": canopy.name}
                if action == "pf_reroll_seed":
                    tune_params["seed"] = seed
                else:
                    tune_params.update({
                        "brush_style": brush, "palette": palette,
                        "card_density": float(c_cfg["card_density"]) * float(dens_mult),
                        "card_mode": card_mode, "normal_blend": float(n_blend), "shadow_source": shadow_src,
                        "wind_strength": float(w_str), "wind_speed": float(w_spd),
                    })
                res = pf_ops.execute_painterly_foliage(bpy.context, tune_params)
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Tune Painterly Foliage"))
                if action == "pf_reroll_seed":
                    return True, iface_(REROLLED_SEED, seed=seed, name=canopy.name)
                return True, iface_(TUNED_PF, name=canopy.name, cards=int(res.get("estimated_cards", 0)))

            if action == "pf_bake_game_ready":
                canopy = _find_active_canopy(scene, layer, meshes)
                if canopy is None or canopy.modifiers.get(MODIFIER_NAME) is None:
                    return False, iface_("Select a live Painterly Foliage canopy first")
                res = pf_ops.execute_painterly_foliage(bpy.context, {
                    "operation": "BAKE_GAME_READY", "target_object": canopy.name, "lod_count": 3,
                })
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Bake Painterly Foliage"))
                return True, iface_(BAKED_GAME, lods=len(res.get("lods", ())), name=canopy.name)

            if action == "pf_remove":
                canopy = _find_active_canopy(scene, layer, meshes)
                if canopy is None:
                    return False, iface_("Select a Painterly Foliage object first")
                cname = canopy.name
                res = pf_ops.execute_painterly_foliage(bpy.context, {"operation": "REMOVE", "target_object": cname})
                if not res.get("ok"):
                    return False, _err_msg(res)
                bpy.ops.ed.undo_push(message=iface_("Remove Painterly Foliage"))
                return True, iface_(REMOVED_PF, name=cname)

            return False, iface_(FAILED)
        except Exception as error:
            return False, operator_reason(error)
