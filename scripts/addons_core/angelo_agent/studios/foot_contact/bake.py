# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Floor geometry validation, raycast surface sampling, and Slotted-Action baking for Foot Contact."""

import bpy
from mathutils import Vector
import numpy as np

from ... import anim_channels
from ...cloth_refit_weights import find_body_armature
from . import math as fc_math
from .journal import (
    _is_angelo_foot_key,
    _is_angelo_foot_path,
    _iter_managed_fcurves,
    _key_data_path,
)

DEFAULTS = {
    "contact_margin_mm": 14.0,
    "press_depth_mm": 4.0,
    "single_support_boost": 1.25,
    "attack_ms": 35.0,
    "release_ms": 95.0,
}


def resolve_param(params, recipe, key):
    val = params.get(key)
    if val is not None:
        return float(val)
    if recipe and recipe.get(key) is not None:
        return float(recipe[key])
    return float(DEFAULTS[key])


def depsgraph_for(context):
    vl = getattr(context, "view_layer", None)
    if vl is not None:
        vl.update()
        dg = getattr(vl, "depsgraph", None)
        if dg is not None:
            return dg
    return bpy.context.evaluated_depsgraph_get()


def is_plausible_floor_mesh(target_obj, candidate_obj, *, arm_obj=None):
    """Return True iff ``candidate_obj`` is a plausible ground surface (rejects hair, garments, shoes, props)."""
    if target_obj is None or candidate_obj is None or candidate_obj == target_obj:
        return False
    if candidate_obj.type not in ("MESH", "EMPTY"):
        return False
    cand_arm = find_body_armature(candidate_obj) if candidate_obj.type == "MESH" else None
    if arm_obj is not None and cand_arm == arm_obj:
        return False
    if candidate_obj.parent == target_obj or (arm_obj is not None and candidate_obj.parent == arm_obj):
        return False
    if target_obj.type != "MESH" or not len(target_obj.data.vertices):
        return False
    t_pts = [target_obj.matrix_world @ v.co for v in target_obj.data.vertices]
    t_zmin = min(p.z for p in t_pts)
    t_zmax = max(p.z for p in t_pts)
    t_h = max(0.05, t_zmax - t_zmin)
    t_xy = max(max(p.x for p in t_pts) - min(p.x for p in t_pts), max(p.y for p in t_pts) - min(p.y for p in t_pts))
    ankle_ceil = t_zmin + max(0.14, 0.14 * t_h)
    if candidate_obj.type == "EMPTY":
        return float(candidate_obj.matrix_world.translation.z) <= ankle_ceil
    if not len(candidate_obj.data.vertices):
        return False
    c_pts = [candidate_obj.matrix_world @ v.co for v in candidate_obj.data.vertices]
    c_zmin = min(p.z for p in c_pts)
    c_zmax = max(p.z for p in c_pts)
    c_xy = max(max(p.x for p in c_pts) - min(p.x for p in c_pts), max(p.y for p in c_pts) - min(p.y for p in c_pts))
    c_z_span = c_zmax - c_zmin
    # Reject floating objects above ankle height, AND reject small unrigged shoes/socks narrower than a floor (H2).
    if c_zmin > ankle_ceil or c_zmax > ankle_ceil + 0.35:
        return False
    if c_xy < max(0.35, t_xy * 1.15):
        return False
    if c_z_span > max(0.25, c_xy * 0.45):
        return False
    return True


def _analyze_floor_surface(floor_obj, *, tol_m=0.015, depsgraph=None):
    """Inspect a floor mesh's walkable surface (using evaluated modifiers when present): ``(is_flat, span, top_z, reason)``."""
    if floor_obj is None or floor_obj.type != "MESH" or floor_obj.data is None:
        z_t = float(floor_obj.matrix_world.translation.z) if floor_obj is not None else 0.0
        return True, 0.0, z_t, ""
    mw = floor_obj.matrix_world
    if abs(float(mw.determinant())) < 1e-12:
        return False, 0.0, float(mw.translation.z), "singular transform"

    ev_obj = None
    mesh = floor_obj.data
    if getattr(floor_obj, "modifiers", None):
        dg = depsgraph
        if dg is None:
            try:
                dg = bpy.context.evaluated_depsgraph_get()
            except Exception:
                dg = None
        if dg is not None:
            ev_obj = floor_obj.evaluated_get(dg)
            mesh = ev_obj.to_mesh()
    try:
        if not len(mesh.vertices):
            return True, 0.0, float(mw.translation.z), ""
        if not len(mesh.polygons):
            zs = [float((mw @ v.co).z) for v in mesh.vertices]
            span = float(max(zs) - min(zs))
            return span <= tol_m, span, float(max(zs)), ("" if span <= tol_m else f"non-flat vertex Z span {span:.3f} m")
        n_xf = mw.to_3x3().inverted().transposed()
        up_zs = []
        down_zs = []
        has_level_top = False
        has_level_bottom = False
        for poly in mesh.polygons:
            wn = (n_xf @ poly.normal).normalized()
            if wn.z >= 0.35:  # Upward-facing walkable surface (ignores vertical slab/room walls & undersides).
                if wn.z >= 0.998:
                    has_level_top = True
                for vi in poly.vertices:
                    up_zs.append(float((mw @ mesh.vertices[vi].co).z))
            elif wn.z <= -0.35:
                if wn.z <= -0.998:
                    has_level_bottom = True
                for vi in poly.vertices:
                    down_zs.append(float((mw @ mesh.vertices[vi].co).z))
        if up_zs:
            top_z = float(max(up_zs))
            span = float(top_z - min(up_zs))
            if has_level_top and span <= tol_m:
                return True, span, top_z, ""
            return False, span, top_z, f"non-flat top surface (upward-surface Z span {span:.3f} m)"
        # N7: A flipped single-sided horizontal plane has only downward normals (no vertical walls rising above it).
        if down_zs and has_level_bottom:
            all_max_z = max(float((mw @ v.co).z) for v in mesh.vertices)
            top_d = float(max(down_zs))
            span_d = float(top_d - min(down_zs))
            if span_d <= tol_m and (all_max_z - top_d) <= tol_m:
                return True, span_d, top_d, ""
            return False, span_d, top_d, f"has no upward-facing floor polygons (downward-surface Z span {span_d:.3f} m)"
        return False, 0.0, float(mw.translation.z), "has no upward-facing floor polygons"
    finally:
        if ev_obj is not None:
            ev_obj.to_mesh_clear()


def is_flat_top_floor(floor_obj, *, tol_m=0.015, depsgraph=None):
    """Judge flatness from upward-facing surfaces so 10 cm box/slab floors pass while sloped ramps/terrain fail (B3)."""
    is_flat, span, _top_z, _reason = _analyze_floor_surface(floor_obj, tol_m=tol_m, depsgraph=depsgraph)
    return is_flat, span


def validate_flat_floor_for_drivers(floor_obj, *, depsgraph=None):
    """Raise ``ValueError`` before any mutation if ``floor_obj`` cannot be driven by a flat-Z simple expression (B3)."""
    if floor_obj is None or floor_obj.type != "MESH":
        return
    is_flat, _span, _top_z, reason = _analyze_floor_surface(floor_obj, depsgraph=depsgraph)
    if not is_flat:
        raise ValueError(
            f"Floor mesh '{floor_obj.name}' {reason}; "
            "live simple-expression drivers require a flat plane, flat slab/box, or empty. "
            "Use BAKE_ANIMATION for sloped ramps or uneven terrain."
        )


def floor_top_offset(floor_obj, *, depsgraph=None):
    """Vertical offset from ``floor_obj`` world origin to its flat floor surface (ignores room walls, N3)."""
    if floor_obj is None or floor_obj.type != "MESH" or not len(floor_obj.data.vertices):
        return 0.0
    _is_flat, _span, top_z, _reason = _analyze_floor_surface(floor_obj, depsgraph=depsgraph)
    return float(top_z - floor_obj.matrix_world.translation.z)


def raycast_floor_z(ev_floor, probe_world_xyz, *, ray_up=0.35, ray_down=0.80):
    """Raycast straight down in world Z against ``ev_floor`` mesh; return world hit Z or None on miss."""
    if ev_floor is None:
        return None
    if ev_floor.type != "MESH" or ev_floor.data is None or not len(ev_floor.data.polygons):
        return float(ev_floor.matrix_world.translation.z)
    mw = ev_floor.matrix_world
    if abs(float(mw.determinant())) < 1e-12:
        return None
    inv_mw = mw.inverted()
    origin_w = Vector((float(probe_world_xyz[0]), float(probe_world_xyz[1]), float(probe_world_xyz[2]) + float(ray_up)))
    end_w = Vector((float(probe_world_xyz[0]), float(probe_world_xyz[1]), float(probe_world_xyz[2]) - float(ray_down)))
    origin_l = inv_mw @ origin_w
    delta_l = (inv_mw @ end_w) - origin_l
    dist_l = float(delta_l.length)
    if dist_l < 1e-8:
        return None
    hit, loc_l, _norm_l, _fidx = ev_floor.ray_cast(origin_l, delta_l / dist_l, distance=dist_l)
    if not hit:
        return None
    return float((mw @ loc_l).z)


def floor_world_z_at(floor_obj, xy_probes=None, fallback_z=0.0, *, depsgraph=None):
    """Measure ground Z beneath ``xy_probes`` (flat floor surface height ignoring room walls, N3, or raycast)."""
    if floor_obj is None:
        return float(fallback_z)
    if floor_obj.type == "MESH" and len(floor_obj.data.vertices):
        is_flat, _span, top_z, _reason = _analyze_floor_surface(floor_obj, depsgraph=depsgraph)
        if is_flat:
            return float(top_z)
        if xy_probes:
            dg = depsgraph
            if dg is None and getattr(floor_obj, "modifiers", None):
                try:
                    dg = bpy.context.evaluated_depsgraph_get()
                except Exception:
                    dg = None
            ev_fl = floor_obj.evaluated_get(dg) if dg is not None else floor_obj
            hits = [hz for pt in xy_probes if (hz := raycast_floor_z(ev_fl, pt, ray_up=0.45, ray_down=1.50)) is not None]
            if hits:
                return float(np.median(hits))
        return float(fallback_z)
    return float(floor_obj.matrix_world.translation.z)


def _validate_existing_bake_action(sk):
    """Validate an already-assigned Shape Key Action up front without creating a new empty Action on failure."""
    ad = getattr(sk, "animation_data", None)
    if ad is None or ad.action is None:
        return
    act = ad.action
    other_users = int(act.users) - int(bool(act.use_fake_user))
    if other_users > 1:
        raise ValueError(
            f"ACTION_SHARED: Shape key Action '{act.name}' is shared across {other_users} users; "
            "make it single-user before baking foot contact curves."
        )
    slot = getattr(ad, "action_slot", None)
    if slot is None and hasattr(act, "slots"):
        slot = next((s for s in act.slots if getattr(s, "target_id_type", "") == "KEY" and s.name_display == sk.name), None)
    anim_channels.absolute_check(act, slot, owner=sk)


def _ensure_bake_channelbag(sk, obj_name):
    """Bind or create a private Action & KEY slot only after sampling succeeds, via ``absolute_channelbag``."""
    ad = sk.animation_data or sk.animation_data_create()
    if ad.action is not None:
        act = ad.action
        slot = getattr(ad, "action_slot", None)
        if slot is None and hasattr(act, "slots"):
            slot = next((s for s in act.slots if getattr(s, "target_id_type", "") == "KEY" and s.name_display == sk.name), None)
            if slot is None:
                slot = act.slots.new(id_type="KEY", name=sk.name)
            ad.action_slot = slot
        bag = anim_channels.absolute_channelbag(sk, ensure=True, slot=slot)
        return act, bag

    act = bpy.data.actions.new(f"{obj_name}_FootContact")
    ad.action = act
    slot = getattr(ad, "action_slot", None)
    if slot is None and hasattr(act, "slots"):
        slot = act.slots.new(id_type="KEY", name=sk.name)
        ad.action_slot = slot
    bag = anim_channels.absolute_channelbag(sk, ensure=True, slot=slot)
    return act, bag


def _merge_curve_range(fc, frames, vals):
    """Write ``(frames, vals)`` into ``fc`` while preserving keyframes outside ``[f0, f1]`` with their handles."""
    f0, f1 = float(frames[0]), float(frames[-1])
    preserved = [
        (float(kp.co.x), float(kp.co.y), kp.interpolation,
         kp.handle_left_type, kp.handle_right_type,
         (float(kp.handle_left.x), float(kp.handle_left.y)),
         (float(kp.handle_right.x), float(kp.handle_right.y)))
        for kp in fc.keyframe_points
        if float(kp.co.x) < f0 - 1e-4 or float(kp.co.x) > f1 + 1e-4
    ]
    new_items = [(float(fr), float(v), None, None, None, None, None) for fr, v in zip(frames, vals)]
    merged = sorted(preserved + new_items, key=lambda item: item[0])
    if hasattr(fc.keyframe_points, "clear"):
        fc.keyframe_points.clear()
    else:
        while len(fc.keyframe_points):
            fc.keyframe_points.remove(fc.keyframe_points[-1])
    fc.keyframe_points.add(len(merged))
    flat = np.empty(len(merged) * 2, dtype=np.float64)
    flat[0::2] = [m[0] for m in merged]
    flat[1::2] = [m[1] for m in merged]
    fc.keyframe_points.foreach_set("co", flat)
    for kp, item in zip(fc.keyframe_points, merged):
        if item[2] is None:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        else:
            kp.interpolation = item[2]
            kp.handle_left_type = item[3]
            kp.handle_right_type = item[4]
            kp.handle_left.x, kp.handle_left.y = item[5]
            kp.handle_right.x, kp.handle_right.y = item[6]
    fc.mute = False
    fc.update()


def bake_contact_animation(context, obj, recipe, params, *, arm_obj=None, floor_obj=None, update_fn=None):
    """Evaluate skinned foot-zone clusters per frame (raycasting uneven floors) and bake into Slotted Actions."""
    scene = getattr(context, "scene", None) or bpy.context.scene
    sk = obj.data.shape_keys
    if sk is None:
        raise ValueError(f"Object '{obj.name}' has no foot contact shape keys; run SETUP_SHAPES first")

    _validate_existing_bake_action(sk)

    f0 = params.get("frame_start")
    f1 = params.get("frame_end")
    if f0 is None or f1 is None:
        arm_act = getattr(getattr(arm_obj, "animation_data", None), "action", None) if arm_obj is not None else None
        if arm_act is not None:
            af0, af1 = int(round(arm_act.frame_range[0])), int(round(arm_act.frame_range[1]))
            f0 = af0 if f0 is None else int(f0)
            f1 = af1 if f1 is None else int(f1)
        else:
            f0 = int(scene.frame_start) if f0 is None else int(f0)
            f1 = int(scene.frame_end) if f1 is None else int(f1)
    f0 = int(f0)
    raw_f1 = int(f1)
    warnings = []
    if raw_f1 - f0 >= 2400:
        warnings.append(f"Frame range {f0}..{raw_f1} exceeded 2400 frames; clamped to {f0}..{f0 + 2399}.")
    f1 = max(f0, min(f0 + 2399, raw_f1))
    frames = list(range(f0, f1 + 1))

    muted_drv_prev = []
    if sk.animation_data is not None:
        for fc in sk.animation_data.drivers:
            if _is_angelo_foot_path(fc.data_path):
                muted_drv_prev.append((fc, bool(fc.mute)))
                fc.mute = True
    muted_fc_prev = []
    for _coll, fc in _iter_managed_fcurves(sk):
        muted_fc_prev.append((fc, bool(fc.mute)))
        fc.mute = True
    prev_vals = {kb.name: float(kb.value) for kb in sk.key_blocks if _is_angelo_foot_key(kb.name)}
    for kname in prev_vals:
        sk.key_blocks[kname].value = 0.0

    zones = recipe.get("foot_zones") or {}
    zone_tracks = {sfx: {"heel": [], "ball": [], "toes": []} for sfx in zones}
    use_raycast_floor = floor_obj is not None and floor_obj.type == "MESH" and len(floor_obj.data.polygons) > 0
    per_pad_floor = {sfx: {"heel": [], "ball": [], "toes": []} for sfx in zones}
    floor_xy_track = [] if floor_obj is not None else None
    orig_frame = scene.frame_current
    orig_sub = float(getattr(scene, "frame_subframe", 0.0))
    rest_nv = int(recipe.get("rest_vertex_count") or len(obj.data.vertices))
    default_gz = float(params["ground_z"]) if params.get("ground_z") is not None else float(recipe.get("ground_z", 0.0))

    try:
        for fr in frames:
            scene.frame_set(fr)
            dg = depsgraph_for(context)
            ev_obj = obj.evaluated_get(dg)
            ev_floor = floor_obj.evaluated_get(dg) if floor_obj is not None else None
            if floor_xy_track is not None:
                tr = ev_floor.matrix_world.translation if ev_floor is not None else Vector((0.0, 0.0, 0.0))
                floor_xy_track.append([float(tr.x), float(tr.y)])
            flat_fz = None if use_raycast_floor else floor_world_z_at(ev_floor, fallback_z=default_gz)

            me = ev_obj.to_mesh(preserve_all_data_layers=False, depsgraph=dg)
            try:
                nv = len(me.vertices)
                if nv != rest_nv:
                    raise ValueError(
                        f"Evaluated vertex count on '{obj.name}' changed from {rest_nv} to {nv} "
                        "(e.g., Decimate/Remesh/Subsurf/GN modifier changed topology). "
                        "Disable topology-changing modifiers or apply them before SETUP_SHAPES/BAKE_ANIMATION."
                    )
                co = np.empty(nv * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                pts = co.reshape(nv, 3)
                mw = np.asarray(ev_obj.matrix_world, dtype=np.float64)
                wpts = pts @ mw[:3, :3].T + mw[:3, 3]
                for sfx, zinfo in zones.items():
                    vmap = zinfo.get("probe_verts") or {}
                    roffs = zinfo.get("probe_rest_offset_z") or {}
                    for part in ("heel", "ball", "toes"):
                        idxs = [i for i in (vmap.get(part) or ()) if 0 <= i < nv]
                        if idxs:
                            sub = wpts[idxs]
                            pad_z = float(np.percentile(sub[:, 2], 15)) - float(roffs.get(part, 0.0))
                            pt = np.array([float(np.median(sub[:, 0])), float(np.median(sub[:, 1])), pad_z], dtype=np.float64)
                        else:
                            pt = np.asarray((zinfo.get("anchors") or {}).get(part, [0.0, 0.0, default_gz]), dtype=np.float64)
                        zone_tracks[sfx][part].append(pt)
                        if use_raycast_floor:
                            hz = raycast_floor_z(ev_floor, pt, ray_up=0.35, ray_down=0.80)
                            per_pad_floor[sfx][part].append(np.nan if hz is None else float(hz))
                        else:
                            per_pad_floor[sfx][part].append(float(flat_fz))
            finally:
                ev_obj.to_mesh_clear()
    finally:
        scene.frame_set(orig_frame, subframe=orig_sub)
        for fc, was_muted in muted_drv_prev:
            fc.mute = was_muted
        for fc, was_muted in muted_fc_prev:
            fc.mute = was_muted
        for kname, val in prev_vals.items():
            if kname in sk.key_blocks:
                sk.key_blocks[kname].value = val

    fps = float(scene.render.fps) / max(1e-4, float(getattr(scene.render, "fps_base", 1.0)))
    curves = fc_math.solve_foot_contact_curves(
        zone_tracks,
        per_pad_floor,
        fps=fps,
        contact_margin_m=resolve_param(params, recipe, "contact_margin_mm") * 0.001,
        press_depth_m=resolve_param(params, recipe, "press_depth_mm") * 0.001,
        single_support_boost=resolve_param(params, recipe, "single_support_boost"),
        attack_s=resolve_param(params, recipe, "attack_ms") * 0.001,
        release_s=resolve_param(params, recipe, "release_ms") * 0.001,
        mode=str(recipe.get("mode", "SPLIT_4")),
        velocity_gating=bool(params.get("velocity_gating", True)),
        floor_xy_track=floor_xy_track,
    )

    # Only now that sampling succeeded, bind or create the Action & write merged curves!
    act, bag = _ensure_bake_channelbag(sk, obj.name)
    fcurves_coll = bag.fcurves if bag is not None else act.fcurves
    baked_stats = {}
    for kname, vals in curves.items():
        if kname not in sk.key_blocks:
            continue
        dp = _key_data_path(kname)
        fc = fcurves_coll.find(dp, index=0) or fcurves_coll.new(data_path=dp, index=0, group_name="Angelo Foot Contact")
        _merge_curve_range(fc, frames, vals)
        baked_stats[kname] = {"min": round(float(np.min(vals)), 4), "max": round(float(np.max(vals)), 4)}

    mute_after = bool(params.get("mute_drivers_on_bake", True))
    if mute_after and sk.animation_data is not None:
        for fc in sk.animation_data.drivers:
            if _is_angelo_foot_path(fc.data_path):
                fc.mute = True

    if callable(update_fn):
        update_fn(context)
    return {
        "frame_start": f0,
        "frame_end": f1,
        "frames_baked": len(frames),
        "action": act.name,
        "drivers_muted": mute_after,
        "curves": baked_stats,
        "warnings": warnings,
    }
