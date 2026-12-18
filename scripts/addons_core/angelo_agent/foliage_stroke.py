# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless-safe multi-species Foliage stroke engine and ``angelo.foliage_stroke`` operator.

Shared by the interactive ``angelo.foliage_brush`` modal tool and programmatic/agent callers (``EXEC_DEFAULT``).
Contains zero ``gpu`` or viewport-overlay imports so it runs identically in headless and GUI Angelo sessions.
"""

import json
import math

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import foliage_points, foliage_spec, foliage_system, scatter_paint, scatter_paint_ui
from . import scatter_spec, scatter_system, scatter_wind
from .ui_text import n_

RECEIPT = "angelo_foliage_stroke"
STROKE_MODE_ITEMS = (
    ("PAINT", n_("Paint"), n_("Paint checked palette species by Mix % along a world path")),
    ("ERASE", n_("Erase"), n_("Erase painted instances along a world path, optionally down to a target density")),
    ("SINGLE", n_("Single"), n_("Stamp one hero instance at each point along the path")),
    ("FILL", n_("Fill"), n_("Fill the system's surface (or a mask) with checked species")),
    ("REAPPLY", n_("Reapply"), n_("Reapply scale, rotation, Z-offset, or relax clumps along a world path")),
)
SURFACE_FILTER_ITEMS = (
    ("ALL_VISIBLE", n_("All Visible"), n_("Cast rays onto any visible non-scatter mesh")),
    ("ACTIVE_ONLY", n_("Target Surface Only"), n_("Cast rays only onto the foliage system's target surface")),
)
NO_SYSTEM = n_("No foliage system found; create one first or pass system=<name>")
NO_SPECIES_ENABLED = n_("Enable at least one species in the foliage palette before painting")
BAD_JSON = n_("Expected a JSON list for {field}")


def tangent_basis(normal):
    """Two orthonormal vectors ``(u, v)`` spanning the tangent plane perpendicular to ``normal``."""
    n = np.asarray(normal, dtype=np.float64)
    length = float(np.linalg.norm(n))
    n = n / length if length > 1e-9 else np.array((0.0, 0.0, 1.0))
    helper = np.array((1.0, 0.0, 0.0)) if abs(n[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
    u = np.cross(n, helper)
    u /= max(float(np.linalg.norm(u)), 1e-9)
    return u, np.cross(n, u), n


def excluded_for(depsgraph, system, surface_filter="ALL_VISIBLE"):
    """Objects skipped by foliage raycasts (all scatter systems/winds, plus non-surface meshes if filtered)."""
    excluded = [obj for obj in depsgraph.view_layer.objects
                if scatter_system.modifier(obj) is not None or scatter_wind.modifier(obj) is not None]
    if surface_filter == "ACTIVE_ONLY":
        surface = scatter_system.get_input(system, "Surface")
        if surface is not None:
            excl_set = set(excluded)
            excluded.extend(obj for obj in depsgraph.view_layer.objects if obj != surface and obj not in excl_set)
    return excluded


def cast_center(context, pointer, excluded, space):
    """Cast a single viewport ray at region pixel ``pointer``; returns ``(world_pos, world_normal)`` or None."""
    region, rv3d = context.region, context.region_data
    xy = np.array(pointer, dtype=np.float64)[None, :]
    origins, dirs, lengths = scatter_paint_ui.rays(region, rv3d, xy, lengths=True, space=space)
    depsgraph = context.evaluated_depsgraph_get()
    pos, nrm, found = scatter_paint._core().cast(
        depsgraph, origins.ravel().tolist(), dirs.ravel().tolist(), excluded, space, lengths.ravel().tolist())
    pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
    nrm = np.asarray(nrm, dtype=np.float64).reshape(-1, 3)
    if not bool(np.asarray(found, dtype=bool)[0]):
        return None
    if float(np.dot(nrm[0], dirs[0])) > 0.0:
        nrm[0] *= -1.0
    return pos[0], nrm[0]


def open_stroke(system, first_layer, seed, keep_apart=True, spacing_pct=100.0):
    """Open a C++ ``scatter_paint.Stroke`` applying ``keep_apart`` and ``spacing_pct`` spacing scale."""
    stroke = scatter_paint.Stroke(system, first_layer, int(seed))
    if not keep_apart:
        scatter_paint._core().end(system.data)
        scatter_paint._core().begin(system.data, [0.0] * len(stroke.radii))
    elif abs(float(spacing_pct) - 100.0) > 1e-3:
        factor = max(0.0, float(spacing_pct) / 100.0)
        scatter_paint._core().end(system.data)
        scatter_paint._core().begin(system.data, [r * factor for r in stroke.radii])
    return stroke


def pick_weighted_asset(layer_spec, rng):
    """Pick a random variant index for ``layer_spec`` honoring asset weights."""
    assets = layer_spec.get("assets") or []
    if len(assets) <= 1:
        return 0
    weights = np.asarray(scatter_paint.normalized_weights(assets), dtype=np.float64)
    total = float(weights.sum())
    if total <= 0.0:
        return int(rng.integers(0, len(assets)))
    return int(rng.choice(len(assets), p=weights / total))


def paint_multi_species_dab(context, stroke, system, palette, center, normal, radius_m, *,
                            density=None, use_brush_density=False, strength=0.75, hardness=0.5,
                            surface_filter="ALL_VISIBLE", rng, fresh=False, view=None, rv3d=None):
    """Cast rays over a brush disc and distribute candidates across enabled species honoring per-species rules."""
    shares = foliage_spec.mix_shares(palette)
    if not shares:
        return 0
    local_r = stroke.local_radius(radius_m)
    area = math.pi * local_r * local_r if fresh else 2.0 * scatter_paint.DAB_SPACING * local_r * local_r
    alloc, _capped, _req = foliage_spec.species_sample_counts(
        palette, shares, area, density, bool(use_brush_density), rng, max_total=scatter_paint.MAX_SAMPLES)
    total_samples = sum(c for _, c in alloc)
    if total_samples <= 0:
        return 0
    offsets, dist_frac = scatter_paint.disc(total_samples, rng)
    u, v, n = tangent_basis(normal)
    lift = max(float(radius_m) * 1.5, 0.5)
    origins = center[None, :] + (offsets[:, :1] * u + offsets[:, 1:] * v) * float(radius_m) + n[None, :] * lift
    directions = np.tile(-n, (total_samples, 1))
    depths = np.full(total_samples, lift * 2.5, dtype=np.float64)
    if rv3d is not None:
        origins, depths = scatter_paint_ui.clipped(rv3d, origins, directions, depths, view)
        live = depths > 0.0
        if not live.any():
            return 0
        origins, directions, depths, dist_frac = origins[live], directions[live], depths[live], dist_frac[live]
    depsgraph = context.evaluated_depsgraph_get()
    stroke.excluded = excluded_for(depsgraph, system, surface_filter)
    hits, hit_nrm, found = stroke.cast(context.scene, depsgraph, origins, directions, depths)
    if not found.any():
        return 0
    w_hits, w_nrms = hits[found], hit_nrm[found]
    falloffs = scatter_paint.falloff(dist_frac[found], float(hardness))
    # Allocate hits proportionally to each species' planned sample count.
    hit_shares = [(idx, c / max(total_samples, 1)) for idx, c in alloc]
    hit_alloc = foliage_spec.allocate_samples(len(w_hits), hit_shares, rng)
    placed_total, offset = 0, 0
    unit = max(float(stroke.unit), 1e-9)
    for layer_idx, count in hit_alloc:
        sp = palette[layer_idx]
        sub_p, sub_n, sub_w = w_hits[offset:offset + count], w_nrms[offset:offset + count], falloffs[offset:offset + count]
        offset += count
        local = (np.c_[sub_p, np.ones(len(sub_p))] @ stroke.to_local.T)[:, :3]
        turned = sub_n @ stroke.normal_to_local.T
        turned /= np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-12)
        slope = np.degrees(np.arccos(np.clip(turned[:, 2], -1.0, 1.0)))
        keep = (slope >= sp["slope_min"]) & (slope <= sp["slope_max"])
        if sp["use_height"]:
            keep &= (local[:, 2] >= sp["height_min"]) & (local[:, 2] <= sp["height_max"])
        if not keep.any():
            continue
        final_local = foliage_spec.apply_z_offset(
            local[keep], turned[keep], float(sp["z_offset"]) / unit, align=sp["align"])
        samples = np.c_[final_local, turned[keep], sub_w[keep]].astype(np.float32)
        w_assets = scatter_paint.normalized_weights(stroke.layers[layer_idx]["assets"])
        inst_cfg = {
            "scale_min": float(sp["scale_min"]), "scale_max": float(sp["scale_max"]),
            "align": float(sp["align"]), "yaw": 2.0 * math.pi if sp["yaw"] else 0.0,
            "tilt": math.radians(float(sp["tilt"])),
        }
        placed = scatter_paint._core().paint(
            system.data, samples.ravel().tolist(), layer_idx, float(strength), w_assets,
            seed=stroke._dab_seed(), **inst_cfg)
        placed_total += placed
        stroke.placed += placed
    return placed_total


def _screen_mask(w_pos, screen_circle):
    if screen_circle is None or not len(w_pos):
        return np.ones(len(w_pos), dtype=bool)
    pmat, w, h, cx, cy, r_px = screen_circle
    clip = np.c_[w_pos, np.ones(len(w_pos))] @ np.asarray(pmat, dtype=np.float64).T
    ok = clip[:, 3] > 1e-6
    px = np.zeros(len(w_pos), dtype=np.float64)
    py = np.zeros(len(w_pos), dtype=np.float64)
    px[ok] = (clip[ok, 0] / clip[ok, 3] + 1.0) * 0.5 * float(w)
    py[ok] = (clip[ok, 1] / clip[ok, 3] + 1.0) * 0.5 * float(h)
    return ok & (((px - float(cx)) ** 2 + (py - float(cy)) ** 2) <= float(r_px) ** 2)


def erase_dab(stroke, system, palette, center, radius_m, *, strength=0.75, hardness=0.5,
              every_layer=False, erase_target_density=0.0, clip_planes=None, screen_circle=None):
    """Erase checked species (or every layer), honoring Erase-to-Target-Density, Alt+B clips & screen circle."""
    target_layers = None if every_layer else [i for i, sp in enumerate(palette) if sp.get("enabled", True)]
    if target_layers is not None and not target_layers:
        return 0
    w_pos, lay = foliage_system.painted_world_positions(system)
    base_mask = None
    if erase_target_density > 0.0 and len(w_pos):
        base_mask = np.linalg.norm(w_pos - np.asarray(center, dtype=np.float64), axis=1) <= float(radius_m)
        if clip_planes is not None and len(clip_planes):
            for pl in np.asarray(clip_planes, dtype=np.float64).reshape(-1, 4):
                base_mask &= (w_pos @ pl[:3] + pl[3]) > 0.0
        if screen_circle is not None:
            base_mask &= _screen_mask(w_pos, screen_circle)
    area = math.pi * max(float(radius_m), 1e-4) ** 2
    removed_total = 0
    for layer_idx in ([-1] if every_layer else target_layers):
        if erase_target_density > 0.0 and base_mask is not None:
            in_r = base_mask if layer_idx < 0 else (base_mask & (lay == layer_idx))
            eff_strength = foliage_spec.effective_erase_strength(
                int(in_r.sum()), area, float(erase_target_density), float(strength))
            if eff_strength <= 0.0:
                continue
        else:
            eff_strength = float(strength)
        brush = scatter_paint.Brush("ERASE", eff_strength, float(hardness), every_layer=(layer_idx < 0))
        stroke.layer = max(0, layer_idx)
        removed_total += stroke.remove(center, radius_m, brush, clip_planes=clip_planes, screen_circle=screen_circle)
    return removed_total


def reapply_in_sphere(context, system, palette, world_center, world_radius, strength=0.6, do_scale=True,
                      do_rotation=True, do_z_offset=False, target_layers=None, seed=0,
                      view=None, surface_filter="ALL_VISIBLE", clip_planes=None):
    """Brush-reapply scale/rotation/Z-offset in-place onto painted points within ``world_radius``."""
    scatter_paint.check(system)
    world, to_local, nrm_to_local, unit = foliage_points._system_transforms(system)
    pos, lay, _ass, rot, scl, _pid = foliage_points.read_point_cloud(system.data)
    if not len(pos):
        return 0
    w_pos = (np.c_[pos.astype(np.float64), np.ones(len(pos))] @ world.T)[:, :3]
    mask = np.linalg.norm(w_pos - np.asarray(world_center, dtype=np.float64), axis=1) <= float(world_radius)
    if target_layers is not None:
        mask &= np.isin(lay, list(target_layers))
    if clip_planes is not None and len(clip_planes):
        for pl in np.asarray(clip_planes, dtype=np.float64).reshape(-1, 4):
            mask &= (w_pos @ pl[:3] + pl[3]) > 0.0
    idx = np.nonzero(mask)[0]
    if not len(idx):
        return 0
    rng = np.random.default_rng(int(seed))
    local_up = foliage_spec.rotated_up_axis(rot[idx].astype(np.float64))
    world_up = local_up @ world[:3, :3].T
    world_up /= np.maximum(np.linalg.norm(world_up, axis=1, keepdims=True), 1e-12)
    hits, nrms, found = foliage_points._cast_local_surface(
        context, system, w_pos[idx] + world_up * 0.6, -world_up, depths=np.full(len(idx), 1.4, dtype=np.float64),
        view=view, surface_filter=surface_filter)
    local_nrm = np.where(found[:, None], nrms, world_up) @ nrm_to_local.T
    local_nrm /= np.maximum(np.linalg.norm(local_nrm, axis=1, keepdims=True), 1e-12)
    rot_f, scl_f = rot.astype(np.float64), scl.astype(np.float64)
    for layer_idx in sorted({int(v) for v in lay[idx]}):
        sp = palette[layer_idx] if 0 <= layer_idx < len(palette) else foliage_spec.DEFAULT_SPECIES
        sub = np.nonzero(lay[idx] == layer_idx)[0]
        rot_f, scl_f = foliage_spec.reapply_attributes(
            rot_f, scl_f, idx[sub], local_nrm[sub], sp, rng,
            do_scale=do_scale, do_rotation=do_rotation, blend=strength)
        if do_z_offset:
            valid_sub = sub[found[sub]]
            if len(valid_sub):
                lp = (np.c_[hits[valid_sub], np.ones(len(valid_sub))] @ to_local.T)[:, :3]
                adj = foliage_spec.apply_z_offset(
                    lp, local_nrm[valid_sub], float(sp["z_offset"]) / max(unit, 1e-9), align=sp["align"])
                pos[idx[valid_sub]] = adj.astype(np.float32)
    foliage_points.write_in_place(system.data, pos=pos if do_z_offset else None,
                                  rot=rot_f.astype(np.float32) if do_rotation else None,
                                  scale=scl_f.astype(np.float32) if do_scale else None)
    system.update_tag()
    return int(len(idx))


def run_stroke(context, system, mode="PAINT", path=None, *, radius=1.5, direction=(0.0, 0.0, -1.0),
               density=None, use_brush_density=False, strength=0.75, hardness=0.5, relax=1.5,
               every_layer=False, erase_target_density=0.0, keep_apart=True, spacing_pct=100.0,
               surface_filter="ALL_VISIBLE", species="", scale=None, yaw_deg=None,
               do_scale=True, do_rotation=True, do_z_offset=False, do_smooth=False,
               mask_attr="", max_samples=40000, seed=0):
    """Run a programmatic Foliage stroke (``PAINT``, ``ERASE``, ``SINGLE``, ``FILL``, ``REAPPLY``) with receipt."""
    if system is None or not scatter_paint_ui._in_view_layer(system, context.view_layer):
        raise scatter_spec.refusal(NO_SYSTEM, code="STALE_CONTEXT")
    scatter_paint.check(system)
    mode = str(mode or "PAINT").upper()
    palette = foliage_system.read_palette(system)
    rng = np.random.default_rng(int(seed))
    placed = removed = reapplied = dabs = 0
    if mode == "FILL":
        surface = scatter_system.get_input(system, "Surface")
        res = foliage_points.fill_surface(
            context, system, surface, palette, density_override=density, mask_attr=mask_attr,
            seed=int(seed), max_samples=int(max_samples), keep_apart=bool(keep_apart),
            spacing_pct=float(spacing_pct), strength=float(strength))
        placed = int(res["placed"])
        dabs = 1
    else:
        pts = scatter_paint._path(path)
        vec = np.asarray(direction, dtype=np.float64)
        if vec.shape != (3,) or not np.isfinite(vec).all() or np.linalg.norm(vec) < 1e-12:
            raise scatter_spec.refusal(scatter_paint.BAD_DIRECTION, code="VALIDATION")
        vec = vec / np.linalg.norm(vec)
        depsgraph = context.evaluated_depsgraph_get()
        excluded = excluded_for(depsgraph, system, surface_filter)
        if mode == "SINGLE":
            idx = foliage_spec.resolve_species_index(palette, species) if species else next(
                (i for i, sp in enumerate(palette) if sp.get("enabled", True)), -1)
            if idx < 0 or idx >= len(palette):
                raise scatter_spec.refusal(NO_SPECIES_ENABLED, code="VALIDATION")
            sp = palette[idx]
            layers = scatter_system._layers(system)
            for pt in pts:
                origin = pt - vec * max(float(radius) * 2.0, 2.0)
                hit, nrm, found = scatter_paint._core().cast(
                    depsgraph, origin.tolist(), vec.tolist(), excluded, None, None)
                if not bool(np.asarray(found, dtype=bool)[0]):
                    continue
                h = np.asarray(hit, dtype=np.float64).reshape(3)
                n = np.asarray(nrm, dtype=np.float64).reshape(3)
                if float(np.dot(n, vec)) > 0.0:
                    n *= -1.0
                sc = float(scale) if (scale is not None and float(scale) > 0.0) else float(
                    rng.uniform(sp["scale_min"], sp["scale_max"]))
                yw = math.radians(float(yaw_deg)) if yaw_deg is not None else (
                    float(rng.uniform(0.0, 2.0 * math.pi)) if sp["yaw"] else 0.0)
                asset_idx = pick_weighted_asset(layers[idx], rng) if idx < len(layers) else 0
                foliage_points.place_single(
                    system, idx, h, n, scale=sc, yaw_rad=yw, z_offset=sp["z_offset"], align=sp["align"],
                    asset_idx=asset_idx, seed=int(rng.integers(0, 2 ** 31)))
                placed += 1
                dabs += 1
        elif mode in {"PAINT", "ERASE"}:
            first_layer = next((i for i, sp in enumerate(palette) if sp.get("enabled", True)), 0)
            if mode == "PAINT" and not foliage_spec.mix_shares(palette):
                raise scatter_spec.refusal(NO_SPECIES_ENABLED, code="VALIDATION")
            with open_stroke(system, first_layer, int(seed), keep_apart=keep_apart, spacing_pct=spacing_pct) as st:
                st.excluded = excluded
                for i, c_pt in enumerate(scatter_paint.dab_centres(pts, float(radius))):
                    origin = c_pt - vec * max(float(radius) * 2.0, 2.0)
                    hit, nrm, found = st.cast(context.scene, depsgraph, [origin], [vec])
                    if not found[0]:
                        continue
                    dabs += 1
                    if mode == "PAINT":
                        placed += paint_multi_species_dab(
                            context, st, system, palette, hit[0], nrm[0], float(radius),
                            density=density, use_brush_density=use_brush_density, strength=strength,
                            hardness=hardness, surface_filter=surface_filter, rng=rng, fresh=(i == 0))
                    else:
                        removed += erase_dab(
                            st, system, palette, hit[0], float(radius), strength=strength, hardness=hardness,
                            every_layer=every_layer, erase_target_density=erase_target_density)
        elif mode == "REAPPLY":
            layers = None if every_layer else [i for i, sp in enumerate(palette) if sp.get("enabled", True)]
            for c_pt in scatter_paint.dab_centres(pts, float(radius)):
                origin = c_pt - vec * max(float(radius) * 2.0, 2.0)
                hit, _nrm, found = scatter_paint._core().cast(
                    depsgraph, origin.tolist(), vec.tolist(), excluded, None, None)
                if not bool(np.asarray(found, dtype=bool)[0]):
                    continue
                center = np.asarray(hit, dtype=np.float64).reshape(3)
                dabs += 1
                if do_smooth:
                    first = layers[0] if layers else 0
                    with open_stroke(system, first, int(rng.integers(0, 2 ** 31)),
                                     keep_apart=keep_apart, spacing_pct=spacing_pct) as st:
                        b = scatter_paint.Brush("SMOOTH", float(strength), float(hardness), float(relax),
                                                every_layer=bool(every_layer))
                        removed += st.remove(center, float(radius), b)
                if do_scale or do_rotation or do_z_offset:
                    reapplied += foliage_points.reapply_in_sphere(
                        context, system, palette, center, float(radius), strength=float(strength),
                        do_scale=bool(do_scale), do_rotation=bool(do_rotation), do_z_offset=bool(do_z_offset),
                        target_layers=layers, seed=int(rng.integers(0, 2 ** 31)), surface_filter=surface_filter)
        else:
            raise scatter_spec.refusal(n_("Unknown foliage stroke mode {mode}"), code="VALIDATION", mode=mode)
    system.update_tag()
    counts = scatter_paint.painted_counts(system)
    return {
        "system": system.name, "mode": mode, "dabs": int(dabs), "placed": int(placed),
        "removed": int(removed), "reapplied": int(reapplied),
        "counts": counts, "total_painted": int(sum(counts.values())),
    }


def _parse_json_list(raw, field):
    try:
        return json.loads(raw)
    except ValueError:
        raise scatter_spec.refusal(BAD_JSON, code="VALIDATION", field=field) from None


class ANGELO_OT_foliage_stroke(bpy.types.Operator):
    """Run a programmatic multi-species Foliage stroke (Paint, Erase, Single, Fill, Reapply)"""
    bl_idname = "angelo.foliage_stroke"
    bl_label = "Foliage Stroke"
    bl_description = "Programmatically paint, erase, stamp, fill, or reapply multi-species foliage along a path"
    bl_options = {"REGISTER", "UNDO"}

    system: StringProperty(name="System", default="")
    mode: EnumProperty(name="Mode", items=STROKE_MODE_ITEMS, default="PAINT")
    path: StringProperty(name="Path", default="[]")
    direction: StringProperty(name="Direction", default="")
    radius: FloatProperty(name="Radius", default=1.5, min=0.05, max=100.0, subtype="DISTANCE")
    density: FloatProperty(name="Density", default=0.0, min=0.0, max=500.0)
    use_brush_density: BoolProperty(name="Override Density", default=False)
    strength: FloatProperty(name="Strength", default=0.75, min=0.0, max=1.0, subtype="FACTOR")
    hardness: FloatProperty(name="Hardness", default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    relax: FloatProperty(name="Relax", default=1.5, min=1.0, max=10.0)
    every_layer: BoolProperty(name="Every Species", default=False)
    erase_target_density: FloatProperty(name="Erase Target Density", default=0.0, min=0.0, max=500.0)
    keep_apart: BoolProperty(name="Keep Apart", default=True)
    spacing_pct: FloatProperty(name="Spacing %", default=100.0, min=0.0, max=500.0)
    surface_filter: EnumProperty(name="Surface Filter", items=SURFACE_FILTER_ITEMS, default="ALL_VISIBLE")
    species: StringProperty(name="Species", default="")
    scale: FloatProperty(name="Scale", default=0.0, min=0.0, max=100.0)
    yaw_deg: FloatProperty(name="Yaw Degrees", default=-9999.0)
    do_scale: BoolProperty(name="Reapply Scale", default=True)
    do_rotation: BoolProperty(name="Reapply Rotation", default=True)
    do_z_offset: BoolProperty(name="Reapply Z-Offset", default=False)
    do_smooth: BoolProperty(name="Smooth Clumps", default=False)
    mask_attr: StringProperty(name="Mask Attribute", default="")
    seed: IntProperty(name="Seed", default=0, min=0)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        try:
            sys_obj = (bpy.data.objects.get(self.system) if self.system
                       else foliage_system.find_target_system(context))
            path = None if self.mode == "FILL" else _parse_json_list(self.path, "path")
            direction = _parse_json_list(self.direction, "direction") if self.direction else (0.0, 0.0, -1.0)
            receipt = run_stroke(
                context, sys_obj, self.mode, path, radius=self.radius, direction=direction,
                density=self.density if self.density > 0.0 else None,
                use_brush_density=self.use_brush_density, strength=self.strength, hardness=self.hardness,
                relax=self.relax, every_layer=self.every_layer, erase_target_density=self.erase_target_density,
                keep_apart=self.keep_apart, spacing_pct=self.spacing_pct, surface_filter=self.surface_filter,
                species=self.species, scale=self.scale if self.scale > 0.0 else None,
                yaw_deg=self.yaw_deg if self.yaw_deg > -9000.0 else None,
                do_scale=self.do_scale, do_rotation=self.do_rotation, do_z_offset=self.do_z_offset,
                do_smooth=self.do_smooth, mask_attr=self.mask_attr, seed=self.seed)
        except scatter_spec.ScatterError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        sys_obj[RECEIPT] = json.dumps(receipt, sort_keys=True)
        self.report({"INFO"}, json.dumps(receipt, sort_keys=True))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_foliage_stroke,)
