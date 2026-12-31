# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural quad-disk prefab scalp generator & BVH cranial fitter (REALISTIC / ANIME / AUTO)."""

import math
import numpy as np

try:
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
except ImportError:
    bpy = None

PREFAB_SCALP_PRESETS = ("AUTO", "REALISTIC", "ANIME")

# Azimuth angles (deg from forehead=0 to nape=180) and polar hairline extents (deg from crown).
_HAIRLINE_AZ_RAD = np.radians([0.0, 24.0, 48.0, 70.0, 85.0, 103.0, 122.0, 142.0, 163.0, 180.0])
_REALISTIC_POLAR_RAD = np.radians([65.0, 68.0, 63.0, 83.0, 95.0, 78.0, 87.0, 107.0, 114.0, 116.0])
_ANIME_POLAR_RAD = np.radians([59.0, 62.0, 58.0, 77.0, 89.0, 75.0, 84.0, 103.0, 111.0, 114.0])


def _quad_disk_topology(resolution=32):
    """Build a pole-free square-core + concentric-ring quad disk with circular UV island in [0, 1]^2."""
    res = max(12, min(96, int(resolution)))
    core_seg = res // 2
    rings = max(2, res - core_seg)
    side = core_seg + 1

    u, v = np.meshgrid(np.linspace(-0.34, 0.34, side), np.linspace(-0.34, 0.34, side))
    disk_parts = [np.column_stack((u.ravel(), v.ravel()))]
    ids = np.arange(side * side, dtype=np.int32).reshape(side, side)
    face_parts = [np.stack((ids[:-1, :-1], ids[:-1, 1:], ids[1:, 1:], ids[1:, :-1]), axis=-1).reshape(-1, 4)]

    rim = np.concatenate((ids[0, :-1], ids[:-1, -1], ids[-1, :0:-1], ids[:0:-1, 0]))
    rx, ry = disk_parts[0][rim].T
    r_start = np.hypot(rx, ry)
    a_start = np.unwrap(np.arctan2(rx, ry))
    a_end = a_start[0] - np.arange(rim.size, dtype=np.float64) * (2.0 * math.pi / float(rim.size))
    for ring in range(1, rings + 1):
        frac = ring / float(rings)
        rad = r_start + frac * (1.0 - r_start)
        ang = a_start + frac * (a_end - a_start)
        disk_parts.append(rad[:, None] * np.column_stack((np.sin(ang), np.cos(ang))))
        outer = side * side + (ring - 1) * rim.size + np.arange(rim.size, dtype=np.int32)
        face_parts.append(np.column_stack((rim, outer, np.roll(outer, -1), np.roll(rim, -1))))
        rim = outer

    disk = np.concatenate(disk_parts, axis=0)
    dx, dy = disk.T
    radius = np.minimum(np.hypot(dx, dy), 1.0)
    azimuth = np.arctan2(dx, dy)
    faces = np.concatenate(face_parts, axis=0).astype(np.int32)
    uv = (disk * 0.49 + 0.5).astype(np.float32)
    return radius, azimuth, faces, uv


def _hairline_polar(azimuth, anime_blend):
    ang = np.abs(azimuth)
    prof = (1.0 - anime_blend) * _REALISTIC_POLAR_RAD + anime_blend * _ANIME_POLAR_RAD
    seg = np.clip(np.searchsorted(_HAIRLINE_AZ_RAD, ang) - 1, 0, len(prof) - 2)
    t = (ang - _HAIRLINE_AZ_RAD[seg]) / np.diff(_HAIRLINE_AZ_RAD)[seg]
    ease = 0.5 * (1.0 - np.cos(math.pi * t))
    return prof[seg] + ease * (prof[seg + 1] - prof[seg])


def build_prefab_scalp_geometry(preset="REALISTIC", *, resolution=32, aspect=0.92,
                                axes=None, forward_axis="-Y"):
    """Pure-NumPy canonical quad-disk scalp ``(verts, faces, uv)`` in meters (zero bpy)."""
    key = str(preset or "AUTO").upper()
    if key == "AUTO":
        blend = float(np.clip((float(aspect) - 0.83) / 0.24, 0.0, 1.0))
    elif key == "REALISTIC":
        blend = 0.0
    elif key == "ANIME":
        blend = 1.0
    else:
        raise ValueError(f"Unknown prefab scalp preset: {preset!r}")

    radius, azimuth, faces, uv = _quad_disk_topology(resolution)
    limit = _hairline_polar(azimuth, blend)
    prog = np.clip((radius - 0.30) / 0.70, 0.0, 1.0)
    prog = prog * prog * (3.0 - 2.0 * prog)
    half_chord = 0.64 + prog * (np.sin(limit * 0.5) - 0.64)
    polar = 2.0 * np.arcsin(np.clip(radius * half_chord, -1.0, 1.0))
    lat = np.sin(polar) * np.sin(azimuth)
    ant = np.sin(polar) * np.cos(azimuth)
    hgt = np.cos(polar)
    lat = lat * (1.0 - 0.24 * np.maximum(-hgt, 0.0) * np.maximum(-np.cos(azimuth), 0.0))

    if axes is None:
        w_ax, f_ax, b_ax, h_ax = (0.091 + blend * 0.012, 0.103, 0.109, 0.094 + blend * 0.008)
    else:
        w_ax, f_ax, b_ax, h_ax = (float(axes[0]), float(axes[1]), float(axes[2]), float(axes[3]))

    # Canonical coordinates: +Y anterior, +X right, +Z up; rotate to requested Blender forward axis.
    x_c = lat * w_ax
    y_c = ant * np.where(ant >= 0.0, f_ax, b_ax)
    z_c = hgt * h_ax
    fa = str(forward_axis or "-Y").upper().strip()
    if fa in ("-Y", "NEG_Y", "AUTO", ""):
        verts = np.column_stack((-x_c, -y_c, z_c))
    elif fa in ("+X", "X", "POS_X"):
        verts = np.column_stack((y_c, -x_c, z_c))
    elif fa in ("-X", "NEG_X"):
        verts = np.column_stack((-y_c, x_c, z_c))
    else:  # +Y
        verts = np.column_stack((x_c, y_c, z_c))
    return verts.astype(np.float32), faces, uv


def _laplacian_smooth(verts, faces, iterations=2, factor=0.35):
    """Smooth interior quad vertices while preserving rim shape."""
    n = len(verts)
    adj = [set() for _ in range(n)]
    edge_cnt = {}
    for q in faces:
        for a, b in ((q[0], q[1]), (q[1], q[2]), (q[2], q[3]), (q[3], q[0])):
            a, b = int(a), int(b)
            adj[a].add(b)
            adj[b].add(a)
            ek = (a, b) if a < b else (b, a)
            edge_cnt[ek] = edge_cnt.get(ek, 0) + 1
    boundary = {v for (a, b), c in edge_cnt.items() if c == 1 for v in (a, b)}
    pts = verts.astype(np.float64).copy()
    for _ in range(int(iterations)):
        nxt = pts.copy()
        for i in range(n):
            if i in boundary or not adj[i]:
                continue
            nbrs = list(adj[i])
            nxt[i] = (1.0 - factor) * pts[i] + factor * pts[nbrs].mean(axis=0)
        pts = nxt
    return pts.astype(np.float32)


def materialize_prefab_scalp(scene, snapped, faces, uv, *, obj_name, source_name, preset, on_alloc=None):
    """Create and link a Blender quad-disk prefab scalp mesh object from pre-fitted arrays."""
    me = bpy.data.meshes.new(f"{obj_name}_Mesh")
    if on_alloc is not None:
        on_alloc("mesh", me)
    me.from_pydata(np.asarray(snapped, dtype=np.float64).tolist(), [], np.asarray(faces, dtype=np.int32).tolist())
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    uv_layer = me.uv_layers.new(name="UVMap", do_init=False)
    uv_layer.active = True
    uv_layer.active_render = True
    uv_arr = np.asarray(uv, dtype=np.float32)
    f_arr = np.asarray(faces, dtype=np.int32)
    uv_layer.uv.foreach_set("vector", uv_arr[f_arr].ravel())
    s_obj = bpy.data.objects.new(obj_name, me)
    if on_alloc is not None:
        on_alloc("object", s_obj)
    scene.collection.objects.link(s_obj)
    s_obj["angelo_prefab_scalp"] = True
    s_obj["angelo_prefab_source"] = str(source_name or "")
    s_obj["angelo_prefab_preset"] = str(preset).upper()
    return s_obj


def fit_prefab_scalp_to_mesh(scene, target_obj, *, head_obj=None, preset="AUTO",
                             resolution=32, forward_axis="-Y", inset_m=0.0015,
                             name=None, on_alloc=None, depsgraph=None, materialize=True):
    """Fit a pole-free, seam-free quad-disk scalp mesh onto a head or hair mesh via Blender BVH."""
    if bpy is None:
        raise RuntimeError("fit_prefab_scalp_to_mesh requires Blender (bpy)")
    ref_obj = head_obj if (head_obj is not None and head_obj.type == "MESH") else target_obj
    if ref_obj is None or ref_obj.type != "MESH" or ref_obj.data is None:
        raise ValueError("fit_prefab_scalp_to_mesh: expected a valid MESH object")
    if getattr(ref_obj, "mode", "OBJECT") != "OBJECT":
        raise ValueError("fit_prefab_scalp_to_mesh: switch to Object Mode before fitting a prefab scalp")

    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    ev = ref_obj.evaluated_get(dg)
    mw = (ev.matrix_world if ev is not None else ref_obj.matrix_world).copy()
    if abs(float(mw.determinant())) < 1e-12:
        raise ValueError("fit_prefab_scalp_to_mesh: target mesh has singular (zero-scale) transform")
    inv_mw = mw.inverted()
    inv_lin = inv_mw.to_3x3()
    me_ev = ev.to_mesh(preserve_all_data_layers=False, depsgraph=dg) if ev is not None else None
    src_me = me_ev if (me_ev is not None and len(me_ev.polygons) > 0) else ref_obj.data
    try:
        if len(src_me.polygons) == 0 or len(src_me.vertices) < 4:
            raise ValueError("fit_prefab_scalp_to_mesh: target mesh has no faces")
        v_raw = np.empty(len(src_me.vertices) * 3, dtype=np.float32)
        src_me.vertices.foreach_get("co", v_raw)
        v_local = v_raw.reshape(-1, 3)
        src_me.calc_loop_triangles()
        t_raw = np.empty(len(src_me.loop_triangles) * 3, dtype=np.int32)
        src_me.loop_triangles.foreach_get("vertices", t_raw)
        bvh = BVHTree.FromPolygons(v_local.tolist(), t_raw.reshape(-1, 3).tolist())
    finally:
        if me_ev is not None and ev is not None:
            ev.to_mesh_clear()
    mw_np = np.asarray(mw, dtype=np.float64)
    w_pts = v_raw.reshape(-1, 3).astype(np.float64) @ mw_np[:3, :3].T + mw_np[:3, 3][None, :]
    lo, hi = w_pts.min(axis=0), w_pts.max(axis=0)
    span = np.maximum(hi - lo, 1e-4)

    # Full-body character meshes (> 0.35 m tall): isolate the cranial crown vertices near hi[2].
    if span[2] > 0.35:
        head_band = max(0.22, min(0.30, span[2] * 0.16))
        top_pts = w_pts[w_pts[:, 2] >= (hi[2] - head_band)]
        if len(top_pts) < 16:
            raise ValueError("fit_prefab_scalp_to_mesh: unable to isolate cranial crown on tall mesh (<16 top vertices)")
        lo = top_pts.min(axis=0)
        hi = top_pts.max(axis=0)
        span = np.maximum(hi - lo, 1e-4)

    aspect = float(span[0] / max(span[1], 1e-4))
    cx, cy = 0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1])
    if head_obj is not None:
        cz = hi[2] - 0.38 * span[2]
        w_ax, f_ax, b_ax, h_ax = 0.48 * span[0], 0.48 * span[1], 0.50 * span[1], 0.42 * span[2]
    else:
        cz = hi[2] - 0.32 * min(span[2], max(span[0], span[1]) * 1.15)
        r_xy = 0.38 * min(span[0], span[1])
        w_ax, f_ax, b_ax, h_ax = r_xy, r_xy * 1.05, r_xy * 1.08, r_xy * 1.02

    verts, faces, uv = build_prefab_scalp_geometry(
        preset=preset, resolution=resolution, aspect=aspect,
        axes=(w_ax, f_ax, b_ax, h_ax), forward_axis=forward_axis,
    )
    center = np.array([cx, cy, cz], dtype=np.float64)
    world_v = verts.astype(np.float64) + center[None, :]
    snapped = world_v.copy()
    ray_hits = 0
    near_hits = 0
    fit_errs = []
    for i, pt in enumerate(world_v):
        ray_dir = pt - center
        rl = float(np.linalg.norm(ray_dir))
        if rl < 1e-6:
            continue
        d_unit = ray_dir / rl
        d_w = Vector(d_unit.tolist())
        o_l = inv_mw @ Vector(center.tolist())
        d_l = inv_lin @ d_w
        loc, _nrm, _idx, _dist = bvh.ray_cast(o_l, d_l, rl * 2.2 * d_l.length)
        if loc is not None:
            w_hit = mw @ loc
            snapped[i] = np.array([w_hit.x, w_hit.y, w_hit.z]) - d_unit * float(inset_m)
            ray_hits += 1
            fit_errs.append(abs(float(np.linalg.norm(snapped[i] - pt))))
        else:
            p_l = inv_mw @ Vector(pt.tolist())
            n_loc, _nrm, _idx, _dist = bvh.find_nearest(p_l)
            if n_loc is not None:
                w_hit = mw @ n_loc
                cand = np.array([w_hit.x, w_hit.y, w_hit.z]) - d_unit * float(inset_m)
                err = float(np.linalg.norm(cand - pt))
                if err <= max(w_ax, f_ax, b_ax, h_ax) * 1.5:
                    snapped[i] = cand
                    near_hits += 1
                    fit_errs.append(err)

    hit_ratio = float(ray_hits + near_hits) / float(max(1, len(world_v)))
    if hit_ratio < 0.70:
        raise ValueError(f"fit_prefab_scalp_to_mesh: poor BVH fit coverage ({hit_ratio * 100.0:.1f}% < 70%)")

    snapped = _laplacian_smooth(snapped, faces, iterations=2, factor=0.32).astype(np.float64)
    # Lightly re-project smoothed vertices onto target surface, then measure TRUE final surface distance.
    for i, pt in enumerate(snapped):
        p_l = inv_mw @ Vector(pt.tolist())
        n_loc, _nrm, _idx, _dist = bvh.find_nearest(p_l)
        if n_loc is not None:
            w_hit = mw @ n_loc
            ray_d = pt - center
            rl = float(np.linalg.norm(ray_d))
            d_u = ray_d / rl if rl > 1e-6 else np.array([0.0, 0.0, 1.0])
            target_pt = np.array([w_hit.x, w_hit.y, w_hit.z]) - d_u * float(inset_m)
            snapped[i] = 0.5 * pt + 0.5 * target_pt
    surf_errs = []
    for pt in snapped:
        n_loc, _nrm, _idx, _dist = bvh.find_nearest(inv_mw @ Vector(pt.tolist()))
        if n_loc is not None:
            w_hit = mw @ n_loc
            surf_errs.append(float(np.linalg.norm(pt - np.array([w_hit.x, w_hit.y, w_hit.z]))))
    if not surf_errs:
        raise ValueError("fit_prefab_scalp_to_mesh: final surface distance verification failed")
    mean_err_m, max_err_m = float(np.mean(surf_errs)), float(np.max(surf_errs))
    head_scale = max(w_ax, f_ax, b_ax, h_ax, 1e-3)
    mean_lim_m = max(0.010, head_scale * 0.10)
    max_lim_m = max(0.018, head_scale * 0.18)
    if mean_err_m > mean_lim_m or max_err_m > max_lim_m:
        raise ValueError(
            f"fit_prefab_scalp_to_mesh: final surface separation too large "
            f"(mean={mean_err_m * 1000.0:.2f} mm, max={max_err_m * 1000.0:.2f} mm; limits {mean_lim_m * 1000.0:.1f}/{max_lim_m * 1000.0:.1f} mm)"
        )
    snapped = snapped.astype(np.float32)

    # Validate strictly non-degenerate output quads before allocating Blender datablocks.
    p0, p1, p2, p3 = snapped[faces[:, 0]], snapped[faces[:, 1]], snapped[faces[:, 2]], snapped[faces[:, 3]]
    q_area = 0.5 * (np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1) + np.linalg.norm(np.cross(p2 - p0, p3 - p0), axis=1))
    if bool(np.any(q_area <= 1e-9)):
        bad = int(np.sum(q_area <= 1e-9))
        raise ValueError(f"fit_prefab_scalp_to_mesh: projected scalp has {bad} degenerate quad(s)")

    obj_name = str(name or f"{ref_obj.name[:40]}_PrefabScalp")
    info = {
        "object": obj_name, "verts": int(len(snapped)), "quads": int(len(faces)),
        "bvh_hits": int(ray_hits + near_hits), "ray_hits": int(ray_hits),
        "hit_ratio": round(hit_ratio, 4),
        "mean_surface_error_mm": round(float(np.mean(surf_errs) * 1000.0), 3) if surf_errs else 0.0,
        "max_surface_error_mm": round(float(np.max(surf_errs) * 1000.0), 3) if surf_errs else 0.0,
        "mean_fit_delta_mm": round(float(np.mean(fit_errs) * 1000.0), 3) if fit_errs else 0.0,
        "preset": str(preset).upper(),
    }
    if not materialize:
        info["_payload"] = {
            "snapped": snapped, "faces": faces, "uv": uv,
            "obj_name": obj_name, "source_name": ref_obj.name, "preset": str(preset).upper(),
        }
        return None, info
    s_obj = materialize_prefab_scalp(
        scene, snapped, faces, uv, obj_name=obj_name, source_name=ref_obj.name,
        preset=preset, on_alloc=on_alloc,
    )
    info["object"] = s_obj.name
    return s_obj, info
