# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only Hair Dynamics inspection, cache staleness checks & post-bake physical telemetry."""

import json
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .graph import (
    assets_digest,
    get_mod_input,
    is_child_strand_modifier,
    is_hair_dynamics_modifier,
    socket_id_map,
)
from .math import compute_hair_cache_hash
from .proxies import analyze_collider
from .spec import HAIR_DYNAMICS_MOD_NAME, HAIR_DYNAMICS_PROP


def read_recipe(groom_obj):
    if groom_obj is None:
        return None
    raw = groom_obj.get(HAIR_DYNAMICS_PROP)
    if not raw:
        return None
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _guide_digest(groom_obj):
    if groom_obj is None or groom_obj.type != "CURVES" or groom_obj.data is None:
        return "none"
    cd = groom_obj.data
    n_c = len(cd.curves)
    n_p = len(cd.points)
    if n_p == 0:
        return f"{n_c}:0"
    buf = np.empty(n_p * 3, dtype=np.float32)
    cd.attributes["position"].data.foreach_get("vector", buf)
    # Lightweight deterministic fingerprint of guide coordinates
    step = max(1, len(buf) // 256)
    sample = [round(float(x), 4) for x in buf[::step]]
    return compute_hair_cache_hash({"c": n_c, "p": n_p, "s": sample})


def _anim_signature(obj):
    if obj is None:
        return "none"
    ad = getattr(obj, "animation_data", None)
    act_name = ad.action.name if (ad is not None and ad.action is not None) else ""
    arm = next((m.object for m in getattr(obj, "modifiers", ()) if m.type == "ARMATURE" and m.object), None)
    arm_act = ""
    if arm is not None and arm.animation_data is not None and arm.animation_data.action is not None:
        arm_act = arm.animation_data.action.name
    nv = len(obj.data.vertices) if (obj.type == "MESH" and obj.data is not None) else 0
    return f"{obj.name}:{nv}:{act_name}:{arm_act}"


def compute_scene_staleness_hash(groom_obj, scene, recipe):
    """Compute staleness hash spanning settings, guide coords, scalp/collider anim, frame range, fps & asset digest."""
    surf_name = (recipe or {}).get("surface_object") or (
        groom_obj.data.surface.name if (groom_obj.type == "CURVES" and groom_obj.data and groom_obj.data.surface) else ""
    )
    surf_obj = scene.objects.get(surf_name) if (scene and surf_name) else None
    col_sigs = []
    for entry in (recipe or {}).get("colliders", ()):
        cname = entry.get("source_object") or entry.get("object")
        co = scene.objects.get(cname) if (scene and cname) else None
        col_sigs.append({
            "src": cname,
            "role": entry.get("role"),
            "sig": _anim_signature(co),
        })
    payload = {
        "params": (recipe or {}).get("params", {}),
        "guides": _guide_digest(groom_obj),
        "surface": _anim_signature(surf_obj),
        "colliders": col_sigs,
        "frame_start": int((recipe or {}).get("frame_start") or (scene.frame_start if scene else 1)),
        "frame_end": int((recipe or {}).get("frame_end") or (scene.frame_end if scene else 250)),
        "fps": round(float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)), 4) if scene else 24.0,
        "assets": assets_digest(),
    }
    return compute_hair_cache_hash(payload)


def _inspect_simulation_bakes(mod):
    """Inspect Blender 5.3 Simulation Zone bake state on ``mod`` without stepping any frames."""
    bakes = list(getattr(mod, "bakes", ()))
    bake_target = str(getattr(mod, "bake_target", "PACKED"))
    bake_dir = str(getattr(mod, "bake_directory", "") or "")
    disk_files = 0
    if bake_dir:
        bp = Path(bpy.path.abspath(bake_dir))
        if bp.is_dir():
            disk_files = sum(1 for p in bp.rglob("*") if p.is_file() and p.suffix.lower() in {".blob", ".json"})
    frame_ranges = []
    for bk in bakes:
        frame_ranges.append({
            "bake_id": int(getattr(bk, "bake_id", 0)),
            "target": str(getattr(bk, "bake_target", "INHERIT")),
            "custom_range": bool(getattr(bk, "use_custom_simulation_frame_range", False)),
            "frame_start": int(getattr(bk, "frame_start", 1)),
            "frame_end": int(getattr(bk, "frame_end", 1)),
        })
    # Count .blob files as baked frames when on disk
    blob_frames = 0
    if bake_dir:
        bp = Path(bpy.path.abspath(bake_dir))
        if bp.is_dir():
            blob_frames = sum(1 for p in bp.rglob("*.blob") if p.is_file())
    return {
        "bake_zones": len(bakes),
        "bake_target": bake_target,
        "bake_directory": bake_dir,
        "disk_files": int(disk_files),
        "baked_frames": int(blob_frames),
        "has_disk_bake": blob_frames > 0,
        "zones": frame_ranges,
    }


def measure_baked_hair_quality(groom_obj, scene, recipe, *, max_sample_frames=8):
    """Compute quantitative root drift, collider penetration & segment stretch strictly from a baked cache.

    Never called unless a completed bake exists (so INSPECT never triggers live simulation stepping).
    Restores ``scene.frame_current`` after sampling.
    """
    if groom_obj is None or groom_obj.type != "CURVES" or scene is None:
        return None
    cd = groom_obj.data
    n_c = len(cd.curves)
    n_p = len(cd.points)
    if n_c == 0 or n_p == 0:
        return None

    # Compute rest segment lengths & root indices
    pos_rest = np.empty(n_p * 3, dtype=np.float32)
    cd.attributes["position"].data.foreach_get("vector", pos_rest)
    pos_rest = pos_rest.reshape(n_p, 3).astype(np.float64)

    offsets = []
    cur = 0
    rest_segs = []
    for c in cd.curves:
        ln = len(c.points)
        offsets.append((cur, ln))
        if ln >= 2:
            rest_segs.append(np.linalg.norm(pos_rest[cur + 1:cur + ln] - pos_rest[cur:cur + ln - 1], axis=1))
        cur += ln
    rest_seg_all = np.concatenate(rest_segs) if rest_segs else np.zeros(0, dtype=np.float64)

    fs = int((recipe or {}).get("frame_start") or scene.frame_start)
    fe = int((recipe or {}).get("frame_end") or scene.frame_end)
    frames = sorted({
        int(round(fs + (fe - fs) * (i / float(max(1, max_sample_frames - 1)))))
        for i in range(max(2, min(max_sample_frames, max(2, fe - fs + 1))))
    })

    # Resolve collider proxy objects for penetration sampling
    eff_col_name = (recipe or {}).get("effectors_collection") or ""
    eff_col = bpy.data.collections.get(eff_col_name) if eff_col_name else None
    col_objs = [
        o for o in (eff_col.objects if eff_col is not None else ())
        if o.type == "MESH" and not o.get("angelo_hair_wind_for") and len(o.data.polygons) > 0
    ]

    # Mute child modifiers briefly so we measure guide strands cleanly
    muted_children = []
    for m in groom_obj.modifiers:
        if is_child_strand_modifier(m) or m.name == "Angelo_HairChildPushout":
            if m.show_viewport:
                m.show_viewport = False
                muted_children.append(m)

    saved_frame = scene.frame_current
    saved_sub = getattr(scene, "frame_subframe", 0.0)
    stretch_p99 = 0.0
    stretch_max = 0.0
    pen_vals = []
    nan_count = 0
    try:
        for f in frames:
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = groom_obj.evaluated_get(dg)
            if ev.type != "CURVES" or len(ev.data.points) != n_p:
                continue
            buf = np.empty(n_p * 3, dtype=np.float32)
            ev.data.attributes["position"].data.foreach_get("vector", buf)
            mw = np.array(ev.matrix_world, dtype=np.float64)
            pw = buf.reshape(n_p, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
            nan_count += int(np.sum(~np.isfinite(pw)))

            if len(rest_seg_all) > 0:
                cur_segs = [
                    np.linalg.norm(pw[s + 1:s + ln] - pw[s:s + ln - 1], axis=1)
                    for s, ln in offsets if ln >= 2
                ]
                cur_seg_all = np.concatenate(cur_segs)
                rel = np.abs(cur_seg_all - rest_seg_all) / np.maximum(rest_seg_all, 1e-6) * 100.0
                stretch_p99 = max(stretch_p99, float(np.percentile(rel, 99.0)))
                stretch_max = max(stretch_max, float(rel.max()))

            if col_objs:
                # Sample non-root guide points against evaluated collider BVHs
                free_pts = np.vstack([pw[s + 1:s + ln] for s, ln in offsets if ln >= 2])
                step = max(1, len(free_pts) // 400)
                sample_pts = free_pts[::step]
                for co in col_objs:
                    ec = co.evaluated_get(dg)
                    cm = ec.to_mesh()
                    try:
                        cmw = ec.matrix_world
                        verts = [cmw @ v.co for v in cm.vertices]
                        polys = [list(p.vertices) for p in cm.polygons]
                        if not polys:
                            continue
                        bvh = BVHTree.FromPolygons(verts, polys)
                        for pt in sample_pts:
                            loc, nrm, idx, dist = bvh.find_nearest(Vector((float(pt[0]), float(pt[1]), float(pt[2]))))
                            if idx is not None and dist < 0.05:
                                sd = (Vector((float(pt[0]), float(pt[1]), float(pt[2]))) - loc).dot(nrm)
                                pen_vals.append(max(0.0, -float(sd)))
                            else:
                                pen_vals.append(0.0)
                    finally:
                        ec.to_mesh_clear()
    finally:
        for m in muted_children:
            m.show_viewport = True
        scene.frame_set(saved_frame, subframe=saved_sub)

    pen_arr = np.asarray(pen_vals, dtype=np.float64) if pen_vals else np.zeros(1, dtype=np.float64)
    return {
        "sampled_frames": len(frames),
        "stretch_p99_pct": round(float(stretch_p99), 3),
        "stretch_max_pct": round(float(stretch_max), 3),
        "collider_pen_p999_mm": round(float(np.percentile(pen_arr, 99.9) * 1000.0), 3),
        "collider_pen_max_mm": round(float(pen_arr.max() * 1000.0), 3),
        "nan_points": int(nan_count),
    }


def inspect_hair_dynamics(groom_obj, scene):
    """Read-only inspection of Strand Hair Dynamics setup, colliders, cache & post-bake metrics.

    Never steps live frames (only samples frames when a completed disk bake is present).
    """
    recipe = read_recipe(groom_obj)
    dyn_mod = next((m for m in getattr(groom_obj, "modifiers", ()) if is_hair_dynamics_modifier(m)), None)
    child_mods = [m for m in getattr(groom_obj, "modifiers", ()) if is_child_strand_modifier(m)]

    mode_is_physics = False
    substeps = 0
    constraint_steps = 0
    if dyn_mod is not None and dyn_mod.node_group is not None:
        smap = socket_id_map(dyn_mod.node_group)
        mval = get_mod_input(dyn_mod, smap.get("Mode", ""), 0)
        mode_is_physics = (mval == 1 or str(mval).startswith("Phys"))
        substeps = int(get_mod_input(dyn_mod, smap.get("Substeps", ""), 0) or 0)
        constraint_steps = int(get_mod_input(dyn_mod, smap.get("Constraint Steps", ""), 0) or 0)

    mod_names = [m.name for m in getattr(groom_obj, "modifiers", ())]
    child_after_dyn = True
    if dyn_mod is not None and child_mods:
        dyn_i = mod_names.index(dyn_mod.name)
        child_after_dyn = all(mod_names.index(cm.name) > dyn_i for cm in child_mods)

    cd = groom_obj.data if (groom_obj is not None and groom_obj.type == "CURVES") else None
    guide_count = len(cd.curves) if cd is not None else 0
    point_count = len(cd.points) if cd is not None else 0
    surface_name = cd.surface.name if (cd is not None and cd.surface is not None) else ""
    uv_map = str(cd.surface_uv_map or "") if cd is not None else ""
    has_uv_coord = (cd is not None and cd.attributes.get("surface_uv_coordinate") is not None)

    colliders_info = []
    for entry in (recipe or {}).get("colliders", ()):
        src_name = entry.get("source_object") or ""
        proxy_names = list(entry.get("proxy_objects") or ())
        src_obj = scene.objects.get(src_name) if (scene and src_name) else None
        probe_obj = (bpy.data.objects.get(proxy_names[0]) if proxy_names else None) or src_obj
        if probe_obj is not None:
            info = analyze_collider(probe_obj, role=entry.get("role", "BODY"), scene=scene, sample_motion=False)
            info["source_object"] = src_name
            info["proxy_objects"] = proxy_names
            info["is_proxy"] = bool(entry.get("is_proxy", False))
            if "peak_speed_m_s" in entry:
                info["peak_speed_m_s"] = entry["peak_speed_m_s"]
                info["required_substeps"] = entry.get("required_substeps", info["required_substeps"])
            colliders_info.append(info)

    cache_info = _inspect_simulation_bakes(dyn_mod) if dyn_mod is not None else {
        "bake_zones": 0, "bake_target": "NONE", "bake_directory": "",
        "disk_files": 0, "baked_frames": 0, "has_disk_bake": False, "zones": [],
    }
    cur_hash = compute_scene_staleness_hash(groom_obj, scene, recipe) if (groom_obj is not None and recipe) else ""
    baked_hash = str((recipe or {}).get("baked_hash") or "")
    cache_info["current_hash"] = cur_hash
    cache_info["baked_hash"] = baked_hash
    cache_info["is_stale"] = bool(cache_info["has_disk_bake"] and baked_hash and baked_hash != cur_hash)

    measurements = None
    if cache_info["has_disk_bake"] and not cache_info["is_stale"]:
        measurements = measure_baked_hair_quality(groom_obj, scene, recipe)

    return {
        "configured": bool(dyn_mod is not None and recipe is not None),
        "groom_object": groom_obj.name if groom_obj is not None else "",
        "groom_type": groom_obj.type if groom_obj is not None else "",
        "mode_is_physics": bool(mode_is_physics),
        "preset": (recipe or {}).get("preset", ""),
        "quality": (recipe or {}).get("quality", ""),
        "substeps": int(substeps),
        "constraint_steps": int(constraint_steps),
        "guide_count": int(guide_count),
        "point_count": int(point_count),
        "surface_object": surface_name,
        "surface_uv_map": uv_map,
        "surface_attached": bool(surface_name and has_uv_coord),
        "child_modifier_count": len(child_mods),
        "child_modifier_after_dynamics": bool(child_after_dyn),
        "has_child_pushout": bool(groom_obj is not None and groom_obj.modifiers.get("Angelo_HairChildPushout") is not None),
        "wind": list((recipe or {}).get("params", {}).get("wind", [0.0, 0.0, 0.0])),
        "colliders": colliders_info,
        "cache": cache_info,
        "measurements": measurements,
    }
