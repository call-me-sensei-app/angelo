# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Foliage system lifecycle, rename-proof atomic palette sync, and structured inspection."""

import json

import bpy
import numpy as np

from . import foliage_points, foliage_spec, scatter_bounds, scatter_nodes, scatter_paint
from . import scatter_realize, scatter_spec, scatter_system, scatter_wind
from .foliage_points import (  # noqa: F401
    apply_snapshot_transform,
    clear_all_selections,
    delete_selected_points,
    painted_world_positions,
    place_single,
    restore_snapshot,
    selected_indices,
    selected_world_positions,
    set_selected_indices,
    snapshot_selected,
    transform_selected_points,
)
from .ui_text import n_

NO_SURFACE = n_("Select or create a mesh surface to paint foliage onto")
NO_PLANTS = n_("Add at least one valid plant object to the Foliage palette")
NO_SYSTEM_SURFACE = n_("{system} has no surface assigned")
AT_LEAST_ONE = n_("A foliage system needs at least one species")
SELECT_PLANTS = n_("Select one or more plant objects to add to the palette")
MAX_SPECIES_ERR = n_("A foliage system supports at most {limit} species layers")
KEEP_ONE_ERR = n_("Keep at least one species in the palette, or delete the foliage object")


def list_systems(scene=None):
    """Return every current Scatter/Foliage system object in ``scene`` (or all objects)."""
    pool = scene.objects if scene is not None else bpy.data.objects
    return [obj for obj in pool if scatter_wind.system_of(obj) is obj and scatter_system.current(obj)]


def find_target_system(context):
    """Active Scatter/Foliage system (or its wind), else the first valid Scatter system in the view layer."""
    active = getattr(context, "active_object", None)
    sys_obj = scatter_wind.system_of(active) if active is not None else None
    if sys_obj is not None and scatter_system.current(sys_obj):
        return sys_obj
    vl = getattr(context, "view_layer", None)
    if vl is not None:
        for obj in vl.objects:
            if scatter_wind.system_of(obj) is obj and scatter_system.current(obj):
                return obj
    return None


def read_palette(system):
    """Strictly read-only Foliage Palette reader (safe to call from ``Panel.draw()`` and draw handlers)."""
    if system is None:
        return []
    raw = system.get(foliage_spec.PALETTE_PROPERTY)
    palette = foliage_spec.load_palette(raw) if raw else []
    layers = scatter_system._layers(system)
    if len(palette) == len(layers) and palette:
        return palette
    return foliage_spec.species_from_scatter_layers(layers)


def save_palette(system, palette):
    """Persist ``palette`` metadata onto ``system`` without rebuilding the node group."""
    norm = [foliage_spec.normalize_species(sp, i) for i, sp in enumerate(palette)]
    system[foliage_spec.PALETTE_PROPERTY] = foliage_spec.dump_palette(norm)
    return norm


def _resolve_species_objects(palette, surface, existing_drawn=None):
    """Resolve valid Blender objects for each species, preferring rename-proof ``drawn_assets`` pointers."""
    kept_palette, assets_per_layer, old_indices = [], [], []
    existing_drawn = existing_drawn or []
    for old_idx, sp in enumerate(palette):
        objs, weights = [], []
        drawn_row = existing_drawn[old_idx] if old_idx < len(existing_drawn) else []
        for slot_i, name in enumerate(sp["objects"]):
            obj = bpy.data.objects.get(name)
            if obj is None and slot_i < len(drawn_row):
                cand = drawn_row[slot_i]
                if cand is not None and cand.name in bpy.data.objects:
                    obj = cand
            if obj is not None and obj != surface and max(scatter_system.footprint(obj)[:2]) > 0.0:
                objs.append(obj)
                w = sp["asset_weights"][slot_i] if slot_i < len(sp.get("asset_weights", ())) else 1.0
                weights.append(w)
        if objs:
            copy_sp = dict(sp)
            copy_sp["objects"] = [o.name for o in objs]
            copy_sp["asset_weights"] = weights
            kept_palette.append(copy_sp)
            assets_per_layer.append(objs)
            old_indices.append(old_idx)
    return kept_palette, assets_per_layer, old_indices


def create_paint_system(context, surface, species_list, name="Foliage", procedural_density_scale=0.0):
    """Create a paint-first Foliage system (standard Angelo Scatter v4 with Density Scale = 0 by default)."""
    if surface is None or surface.type != "MESH":
        raise scatter_spec.refusal(NO_SURFACE, code="VALIDATION")
    with scatter_bounds.cached():
        ordered, _map = foliage_spec.sort_palette_by_group(species_list)
        kept, assets, _old = _resolve_species_objects(ordered, surface)
        if not kept:
            raise scatter_spec.refusal(NO_PLANTS, code="VALIDATION")
        layers = foliage_spec.palette_to_scatter_layers(kept)
        for sp, layer in zip(kept, layers):
            sp["name"] = layer["name"]
            sp["seed"] = layer["seed"]
        system, _radii = scatter_system.create(context, surface, layers, assets, name=name)
        scatter_system.set_inputs(system, {"Density Scale": float(procedural_density_scale)})
        save_palette(system, kept)
        return system


def sync_palette(context, system, new_palette, old_to_new=None):
    """Atomically rebuild ``system``'s node group for ``new_palette``, preserving painted points, inputs & wind."""
    scatter_paint.check(system)
    surface = scatter_system.get_input(system, "Surface")
    if surface is None:
        raise scatter_spec.refusal(NO_SYSTEM_SURFACE, code="VALIDATION", system=system.name)
    mod = scatter_system.modifier(system)
    old_group = mod.node_group
    old_layers = scatter_system._layers(system)
    existing_drawn = scatter_system.drawn_assets(old_group) if old_group is not None else []
    keep_rules = {i: layer.get("rules", {}) for i, layer in enumerate(old_layers)}

    with scatter_bounds.cached():
        # Resolve objects first (rename-proof), then stably sort by GROUP_ORDER (TREES -> SHRUBS -> GROUND).
        kept, assets, surviving_in_new = _resolve_species_objects(new_palette, surface, existing_drawn)
        if not kept:
            raise scatter_spec.refusal(AT_LEAST_ONE, code="VALIDATION")
        sorted_kept, sort_map = foliage_spec.sort_palette_by_group(kept)
        sorted_assets = [None] * len(sorted_kept)
        sorted_rules = {}
        for k_idx, new_idx in sort_map.items():
            sorted_assets[new_idx] = assets[k_idx]
            src_new_idx = surviving_in_new[k_idx]
            if old_to_new is None:
                if src_new_idx in keep_rules:
                    sorted_rules[new_idx] = keep_rules[src_new_idx]
            else:
                orig_old = next((oi for oi, ni in old_to_new.items() if ni == src_new_idx), None)
                if orig_old is not None and orig_old in keep_rules:
                    sorted_rules[new_idx] = keep_rules[orig_old]
        layers = foliage_spec.palette_to_scatter_layers(sorted_kept, keep_rules=sorted_rules)
        for sp, layer in zip(sorted_kept, layers):
            sp["name"] = layer["name"]
            sp["seed"] = layer["seed"]

        # Build the new node group BEFORE mutating wind or modifier (atomic on failure!).
        slopes = scatter_system.layer_slopes(surface, layers, system)
        radii = [scatter_system.asset_radius(objs, layer, slope) for objs, layer, slope in zip(sorted_assets, layers, slopes)]
        extents = [scatter_system.asset_extent(objs, layer) for objs, layer in zip(sorted_assets, layers)]
        new_group = scatter_nodes.build(layers, sorted_assets, radii, name=scatter_nodes.GROUP_NAME,
                                        extents=extents, render_open=scatter_system.render_open(sorted_assets))

    saved_inputs = {}
    for key in scatter_nodes.INPUTS:
        try:
            saved_inputs[key] = scatter_system.get_input(system, key)
        except KeyError:
            pass
    wind_obj = scatter_wind.wind_of(system)
    wind_cfg = None
    if wind_obj is not None:
        try:
            wind_cfg = scatter_wind.settings(wind_obj, system)
        except scatter_spec.ScatterError:
            wind_cfg = None

    # Compute effective old_layer -> final_layer map across deletion, dropped assets, and group sort.
    surviving_to_final = {src_idx: sort_map[k_idx] for k_idx, src_idx in enumerate(surviving_in_new)}
    if old_to_new is None:
        eff_map = {oi: surviving_to_final[oi] for oi in range(len(old_layers)) if oi in surviving_to_final}
    else:
        eff_map = {oi: surviving_to_final[ni] for oi, ni in old_to_new.items() if ni in surviving_to_final}
    is_identity = (len(eff_map) == len(old_layers) and all(k == v for k, v in eff_map.items()))

    try:
        mod.node_group = new_group
        for key, value in saved_inputs.items():
            if value is not None or key in {"Surface", "Cull Camera"}:
                try:
                    scatter_system.set_inputs(system, {key: value})
                except (KeyError, TypeError):
                    pass
        system[scatter_system.LAYERS_PROPERTY] = json.dumps(layers)
        save_palette(system, sorted_kept)
        if not is_identity and len(system.data.vertices) > 0:
            pos, lay, ass, rot, scl, pid = foliage_points.read_point_cloud(system.data)
            remapped, keep = foliage_spec.remap_layer_indices(lay, eff_map)
            # Clamp asset indices to surviving asset counts per layer.
            kept_lay = remapped[keep]
            kept_ass = ass[keep].copy()
            for l_idx, objs in enumerate(sorted_assets):
                m = kept_lay == l_idx
                if m.any():
                    kept_ass[m] = np.clip(kept_ass[m], 0, max(0, len(objs) - 1)) if len(objs) else 0
            foliage_points.write_point_cloud(
                system.data, pos[keep], kept_lay, kept_ass, rot[keep], scl[keep], pid[keep])
            set_selected_indices(system, (), mode="CLEAR")
        if wind_obj is not None:
            scatter_wind.off(system)
            if wind_cfg is not None and wind_cfg.get("strength", 0.0) > 0.0:
                sway_map = {sp["name"]: sp["wind"] for sp in sorted_kept}
                scatter_wind.apply(context, system, sway=sway_map, **wind_cfg)
    except Exception:
        mod.node_group = old_group
        if new_group.users == 0:
            bpy.data.node_groups.remove(new_group)
        raise
    if old_group is not None and old_group != new_group and old_group.users == 0:
        bpy.data.node_groups.remove(old_group)
    system.update_tag()
    return sorted_kept


def add_species(context, system, objects, name=None, surface=None, **overrides):
    """Append a new species (one or more variant objects) to ``system`` (creating ``system`` if None)."""
    objs = [o for o in objects if o is not None and o.type in {"MESH", "CURVES", "EMPTY"}]
    if not objs:
        raise scatter_spec.refusal(SELECT_PLANTS, code="VALIDATION")
    if system is None:
        surf = surface if (surface is not None and surface.type == "MESH" and surface not in objs) else context.active_object
        if surf is None or surf.type != "MESH" or surf in objs:
            surf = next((o for o in context.view_layer.objects if o.type == "MESH" and o not in objs
                         and scatter_wind.system_of(o) is None), None)
        sp_name = name or objs[0].name
        sp = foliage_spec.normalize_species({"name": sp_name, "objects": [o.name for o in objs], **overrides}, 0)
        return create_paint_system(context, surf, [sp]), 0
    palette = read_palette(system)
    if len(palette) >= scatter_spec.MAX_LAYERS:
        raise scatter_spec.refusal(MAX_SPECIES_ERR, code="LIMIT_EXCEEDED", limit=scatter_spec.MAX_LAYERS)
    sp_name = foliage_spec.unique_species_name([sp["name"] for sp in palette], name or objs[0].name)
    new_sp = foliage_spec.normalize_species({"name": sp_name, "objects": [o.name for o in objs],
                                             "seed": len(palette) * 13 + 1, **overrides}, len(palette))
    palette.append(new_sp)
    old_to_new = {i: i for i in range(len(palette) - 1)}
    kept = sync_palette(context, system, palette, old_to_new=old_to_new)
    idx = foliage_spec.resolve_species_index(kept, species=sp_name)
    return system, max(0, idx if idx >= 0 else len(kept) - 1)


def remove_species(context, system, index):
    """Remove species ``index`` from ``system`` and remap remaining painted point layer indices."""
    palette = read_palette(system)
    if not (0 <= index < len(palette)):
        return palette
    if len(palette) <= 1:
        raise scatter_spec.refusal(KEEP_ONE_ERR, code="VALIDATION")
    new_palette = [sp for i, sp in enumerate(palette) if i != index]
    old_to_new, nxt = {}, 0
    for old_idx in range(len(palette)):
        if old_idx != index:
            old_to_new[old_idx] = nxt
            nxt += 1
    return sync_palette(context, system, new_palette, old_to_new=old_to_new)


def describe_system(system, context=None, include_library=False):
    """Single-call JSON-serializable state inspection for AI agents and UI."""
    if system is None:
        return {"ok": False, "system": None, "palette": [], "total_points": 0}
    palette = read_palette(system)
    pcts = foliage_spec.mix_percentages(palette)
    counts = scatter_paint.painted_counts(system)
    surface = scatter_system.get_input(system, "Surface")
    wind_obj = scatter_wind.wind_of(system)
    wind_info = {"enabled": False, "strength": 0.0}
    if wind_obj is not None:
        try:
            wind_info = {"enabled": True, **scatter_wind.settings(wind_obj, system)}
        except scatter_spec.ScatterError as err:
            wind_info = {"enabled": False, "error": str(err)}
    eval_count = 0
    if context is not None:
        try:
            eval_count = int(scatter_system.facts(system, context.evaluated_depsgraph_get())["instances"])
        except Exception:
            eval_count = 0
    enriched = []
    for i, sp in enumerate(palette):
        resolved = [nm for nm in sp["objects"] if bpy.data.objects.get(nm) is not None]
        missing = [nm for nm in sp["objects"] if bpy.data.objects.get(nm) is None]
        enriched.append({
            **sp, "index": i, "mix_pct": pcts.get(i, 0),
            "painted_count": counts.get(sp["name"], 0),
            "resolved_objects": resolved, "missing_objects": missing,
        })
    out = {
        "ok": True,
        "system": system.name,
        "surface": surface.name if surface is not None else "",
        "density_scale": float(scatter_system.get_input(system, "Density Scale")),
        "viewport_display": float(scatter_system.get_input(system, "Viewport Display")),
        "cull_distance": float(scatter_system.get_input(system, "Cull Distance")),
        "proxy": bool(scatter_system.get_input(system, "Proxy")),
        "realized": scatter_realize.record(system) is not None,
        "total_points": len(system.data.vertices),
        "evaluated_instances": eval_count,
        "selected_count": int(len(selected_indices(system))),
        "wind": wind_info,
        "palette": enriched,
    }
    if system.get("angelo_foliage_stroke"):
        try:
            out["last_stroke"] = json.loads(system["angelo_foliage_stroke"])
        except ValueError:
            pass
    if include_library:
        from . import foliage_library
        out["library_assets"] = foliage_library.list_library_plants()
    return out


def fill_surface(context, system, surface, density_override=None, mask_attr="", seed=0, max_samples=50000,
                 keep_apart=True, spacing_pct=100.0, strength=1.0):
    return foliage_points.fill_surface(
        context, system, surface, read_palette(system), density_override=density_override,
        mask_attr=mask_attr, seed=seed, max_samples=max_samples,
        keep_apart=keep_apart, spacing_pct=spacing_pct, strength=strength)


def snap_selected_to_surface(context, system, view=None, surface_filter="ALL_VISIBLE"):
    return foliage_points.snap_selected_to_surface(
        context, system, read_palette(system), view=view, surface_filter=surface_filter)


def reapply_in_sphere(context, system, world_center, world_radius, strength=0.6, do_scale=True,
                      do_rotation=True, do_z_offset=False, target_layers=None, seed=0,
                      view=None, surface_filter="ALL_VISIBLE", clip_planes=None):
    return foliage_points.reapply_in_sphere(
        context, system, read_palette(system), world_center, world_radius, strength=strength,
        do_scale=do_scale, do_rotation=do_rotation, do_z_offset=do_z_offset,
        target_layers=target_layers, seed=seed, view=view, surface_filter=surface_filter,
        clip_planes=clip_planes)
