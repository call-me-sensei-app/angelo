# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Auto-tracked airflow domain planner, closed-mesh/analytic nozzle extraction & collider mesh sampling."""

import math

from .spec import MAX_AIRFLOW_AXIS, MAX_AIRFLOW_CELLS


def _mat_to_row_major_12(mw):
    return [
        float(mw[0][0]), float(mw[0][1]), float(mw[0][2]), float(mw[0][3]),
        float(mw[1][0]), float(mw[1][1]), float(mw[1][2]), float(mw[1][3]),
        float(mw[2][0]), float(mw[2][1]), float(mw[2][2]), float(mw[2][3]),
    ]


def _lookup_scene_obj(scene, ref_name, resolver=None):
    if not ref_name:
        return None
    if resolver is not None:
        o = resolver(ref_name)
        if o is not None:
            return o
    if scene is None:
        return None
    o = scene.objects.get(ref_name)
    if o is not None:
        return o
    if isinstance(ref_name, str) and ref_name.startswith("obj:"):
        return scene.objects.get(ref_name[4:])
    return None


def _direction_xform_12(pos, direction):
    """Build a 3x4 row-major transform with local +Z aligned to ``direction`` at ``pos``."""
    import numpy as np

    p = np.asarray(pos, dtype=np.float64).reshape(3)
    z = np.asarray(direction, dtype=np.float64).reshape(3)
    zn = float(np.linalg.norm(z))
    z = (z / zn) if zn > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    up = np.array([0.0, 1.0, 0.0], dtype=np.float64) if abs(z[1]) < 0.9 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    x = np.cross(up, z)
    x /= max(1e-12, float(np.linalg.norm(x)))
    y = np.cross(z, x)
    return [
        float(x[0]), float(y[0]), float(z[0]), float(p[0]),
        float(x[1]), float(y[1]), float(z[1]), float(p[1]),
        float(x[2]), float(y[2]), float(z[2]), float(p[2]),
    ]


def extract_closed_mesh_triangles(obj, *, depsgraph=None, world_space=False):
    """Extract triangulated mesh, validating closed positive-volume winding (fixes mirrored transforms)."""
    import bmesh
    import numpy as np

    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError(f"Airflow mesh source {getattr(obj, 'name', None)!r} must be a MESH object")
    if world_space and abs(float(obj.matrix_world.determinant())) < 1e-12:
        raise ValueError(f"Airflow object {obj.name!r} has a singular transform")
    eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
    me = eval_obj.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(me)
        if world_space:
            bm.transform(eval_obj.matrix_world)
            if float(eval_obj.matrix_world.determinant()) < 0.0:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.ensure_lookup_table()
        bm.faces.index_update()
        bm.faces.ensure_lookup_table()
        non_manifold = sum(1 for e in bm.edges if len(e.link_faces) != 2)
        non_contiguous = sum(1 for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous)
        # Validate per-component consistent positive signed volume across all face shells.
        visited = set()
        comp_volumes = []
        for f in bm.faces:
            if f.index in visited:
                continue
            stack = [f]
            visited.add(f.index)
            comp_faces = []
            c_vol6 = 0.0
            while stack:
                cf = stack.pop()
                comp_faces.append(cf)
                v0, v1, v2 = cf.verts[0].co, cf.verts[1].co, cf.verts[2].co
                c_vol6 += float(v0.dot(v1.cross(v2)))
                for e in cf.edges:
                    for nf in e.link_faces:
                        if nf.index not in visited:
                            visited.add(nf.index)
                            stack.append(nf)
            if c_vol6 < 0.0:
                bmesh.ops.reverse_faces(bm, faces=comp_faces)
                c_vol6 = -c_vol6
            comp_volumes.append(c_vol6 / 6.0)
        bm.faces.ensure_lookup_table()
        tris = np.empty((len(bm.faces), 9), dtype=np.float32)
        vol6 = 0.0
        for fi, f in enumerate(bm.faces):
            v0, v1, v2 = f.verts[0].co, f.verts[1].co, f.verts[2].co
            tris[fi] = (v0.x, v0.y, v0.z, v1.x, v1.y, v1.z, v2.x, v2.y, v2.z)
            vol6 += float(v0.dot(v1.cross(v2)))
        bm.free()
    finally:
        eval_obj.to_mesh_clear()

    if len(tris) < 4:
        raise ValueError(f"Airflow mesh {obj.name!r} has fewer than 4 triangles")
    all_pos = bool(comp_volumes) and all(cv > 1e-10 for cv in comp_volumes)
    return {
        "tris": tris,
        "num_tris": int(len(tris)),
        "closed": bool(non_manifold == 0 and non_contiguous == 0 and all_pos),
        "non_manifold_edges": int(non_manifold),
        "non_contiguous_edges": int(non_contiguous),
        "component_count": len(comp_volumes),
        "volume_m3": float(vol6 / 6.0),
    }


def extract_collider_triangles_world(colliders, *, depsgraph=None):
    """Merge arbitrary collider mesh objects into a contiguous world-space [N, 9] float32 triangle buffer."""
    import bmesh
    import numpy as np

    chunks = []
    for co in (colliders or ()):
        if co is None or co.type != "MESH" or co.data is None:
            continue
        if abs(float(co.matrix_world.determinant())) < 1e-12:
            continue
        ev = co.evaluated_get(depsgraph) if depsgraph is not None else co
        me = ev.to_mesh()
        try:
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.transform(ev.matrix_world)
            if float(ev.matrix_world.determinant()) < 0.0:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
            if bm.faces:
                arr = np.empty((len(bm.faces), 9), dtype=np.float32)
                for fi, f in enumerate(bm.faces):
                    v0, v1, v2 = f.verts[0].co, f.verts[1].co, f.verts[2].co
                    arr[fi] = (v0.x, v0.y, v0.z, v1.x, v1.y, v1.z, v2.x, v2.y, v2.z)
                chunks.append(arr)
            bm.free()
        finally:
            ev.to_mesh_clear()
    if not chunks:
        return np.zeros((0, 9), dtype=np.float32)
    return np.ascontiguousarray(np.vstack(chunks), dtype=np.float32)


def estimate_airflow_domain(
    *,
    points_list=(),
    nozzles=(),
    scene=None,
    resolver=None,
    cell_size_m=0.04,
    max_cells=262144,
    padding_m=0.35,
    domain_bounds=None,
):
    """Compute integer-snapped tight world AABB, grid dimensions, and exact RAM/VRAM budget."""
    import numpy as np

    if domain_bounds is not None and len(domain_bounds) == 6:
        bmin = np.array(domain_bounds[:3], dtype=np.float64)
        bmax = np.array(domain_bounds[3:6], dtype=np.float64)
    else:
        pts = []
        for arr in (points_list or ()):
            if arr is not None and len(arr) > 0:
                a = np.asarray(arr, dtype=np.float64).reshape(-1, 3)
                pts.append(a.min(axis=0))
                pts.append(a.max(axis=0))
        for noz in (nozzles or ()):
            if not isinstance(noz, dict):
                continue
            dx_est = max(0.005, min(0.5, float(cell_size_m)))
            rad = max(dx_est * 0.6, float(noz.get("radius_m", 0.08)))
            length = max(dx_est, float(noz.get("length_m", 0.45)))
            spread = min(1.35, max(0.0, float(noz.get("spread_rad", 0.2))))
            shape_u = str(noz.get("shape") or "CONE").upper()
            slot_h = max(dx_est * 0.6, float(noz.get("slot_height_m", 0.04)))
            ref_obj = _lookup_scene_obj(scene, noz.get("object"), resolver=resolver)
            if ref_obj is not None and ref_obj.type == "MESH" and shape_u == "MESH" and getattr(ref_obj, "bound_box", None):
                mw = np.array(ref_obj.matrix_world, dtype=np.float64)
                bb_l = np.asarray([tuple(c) for c in ref_obj.bound_box], dtype=np.float64)
                bb_w = bb_l @ mw[:3, :3].T + mw[:3, 3]
                pts.append(bb_w.min(axis=0))
                pts.append(bb_w.max(axis=0))
                continue
            # Build exact local AABB matching native rasterization (DISK is symmetric [-half_t, +half_t]!)
            if shape_u == "DISK":
                half_t = max(dx_est * 0.75, 0.5 * length)
                lo_l = np.array([-rad, -rad, -half_t], dtype=np.float64)
                hi_l = np.array([rad, rad, half_t], dtype=np.float64)
            elif shape_u == "SLOT":
                lo_l = np.array([-rad, -slot_h, 0.0], dtype=np.float64)
                hi_l = np.array([rad, slot_h, length], dtype=np.float64)
            else:  # CONE
                r_tip = rad + length * math.tan(spread)
                lo_l = np.array([-r_tip, -r_tip, 0.0], dtype=np.float64)
                hi_l = np.array([r_tip, r_tip, length], dtype=np.float64)
            corners_l = np.array(
                [[x, y, z] for x in (lo_l[0], hi_l[0]) for y in (lo_l[1], hi_l[1]) for z in (lo_l[2], hi_l[2])],
                dtype=np.float64,
            )
            if ref_obj is not None:
                # Transform exact local corners with full affine matrix_world (matching native inverse transform!).
                mw = np.array(ref_obj.matrix_world, dtype=np.float64)
                corners_w = corners_l @ mw[:3, :3].T + mw[:3, 3]
            else:
                origin_w = (
                    np.asarray(noz["position"], dtype=np.float64).reshape(3)
                    if noz.get("position") is not None
                    else np.array([0.0, 0.0, 0.5], dtype=np.float64)
                )
                d_raw = noz.get("direction")
                if d_raw is not None:
                    xf12 = _direction_xform_12(origin_w, d_raw)
                else:
                    xf12 = _direction_xform_12(origin_w, noz.get("velocity_mps") or (0.0, 0.0, 1.0))
                mat3 = np.array([[xf12[0], xf12[1], xf12[2]], [xf12[4], xf12[5], xf12[6]], [xf12[8], xf12[9], xf12[10]]], dtype=np.float64)
                tvec = np.array([xf12[3], xf12[7], xf12[11]], dtype=np.float64)
                corners_w = corners_l @ mat3.T + tvec
            pts.append(corners_w.min(axis=0))
            pts.append(corners_w.max(axis=0))
        if not pts:
            bmin = np.array([-0.6, -0.6, 0.0], dtype=np.float64)
            bmax = np.array([0.6, 0.6, 1.2], dtype=np.float64)
        else:
            stacked = np.vstack(pts)
            bmin = stacked.min(axis=0) - float(padding_m)
            bmax = stacked.max(axis=0) + float(padding_m)

    span = np.maximum(bmax - bmin, 0.16)
    req_dx = max(0.005, min(0.5, float(cell_size_m)))
    cap = max(512, min(MAX_AIRFLOW_CELLS, int(max_cells)))

    def _raw_dims_and_snap(dx_val):
        s_min = [math.floor(float(bmin[d]) / dx_val) * dx_val for d in range(3)]
        dims = [max(8, int(math.ceil((float(bmax[d]) - s_min[d]) / dx_val))) for d in range(3)]
        return dims[0], dims[1], dims[2], s_min

    # Grow dx BEFORE any axis clamping so large domains are never silently clipped.
    min_dx_axis = float(np.max(span)) / float(MAX_AIRFLOW_AXIS - 1)
    min_dx_vol = (float(span[0] * span[1] * span[2]) / float(cap)) ** (1.0 / 3.0)
    adjusted_dx = max(req_dx, min_dx_axis, min_dx_vol)
    if adjusted_dx > 0.5:
        raise ValueError(
            f"Requested airflow domain span ({span.round(2).tolist()} m) exceeds native max coverage "
            f"({MAX_AIRFLOW_AXIS * 0.5:.1f} m at max cell size 0.5 m)"
        )
    nx, ny, nz, snapped_min = _raw_dims_and_snap(adjusted_dx)
    while (max(nx, ny, nz) > MAX_AIRFLOW_AXIS or nx * ny * nz > cap) and adjusted_dx < 0.5:
        adjusted_dx = min(0.5, adjusted_dx * 1.04)
        nx, ny, nz, snapped_min = _raw_dims_and_snap(adjusted_dx)
    # Round outward to float32-safe bounds (ceil dx, floor domain_min) so native float32 grid ALWAYS covers requested bounds!
    adjusted_dx = min(0.5, float(np.nextafter(np.float32(math.ceil(adjusted_dx * 1e5) / 1e5), np.float32(1.0))))
    nx, ny, nz, snapped_min = _raw_dims_and_snap(adjusted_dx)
    snapped_min = [float(np.nextafter(np.float32(math.floor(v * 1e5) / 1e5), np.float32(-np.inf))) for v in snapped_min]
    nx, ny, nz = [max(8, int(math.ceil((float(bmax[d]) - snapped_min[d]) / adjusted_dx))) for d in range(3)]
    while (max(nx, ny, nz) > MAX_AIRFLOW_AXIS or nx * ny * nz > cap) and adjusted_dx < 0.5:
        adjusted_dx = min(0.5, float(np.nextafter(np.float32(math.ceil(adjusted_dx * 1.04 * 1e5) / 1e5), np.float32(1.0))))
        snapped_min = [
            float(np.nextafter(np.float32(math.floor(math.floor(float(bmin[d]) / adjusted_dx) * adjusted_dx * 1e5) / 1e5), np.float32(-np.inf)))
            for d in range(3)
        ]
        nx, ny, nz = [max(8, int(math.ceil((float(bmax[d]) - snapped_min[d]) / adjusted_dx))) for d in range(3)]
    if max(nx, ny, nz) > MAX_AIRFLOW_AXIS or nx * ny * nz > cap:
        raise ValueError(
            f"Airflow domain ({nx}x{ny}x{nz} at dx={adjusted_dx:.4f} m) exceeds axis/cell limits "
            f"(max_axis={MAX_AIRFLOW_AXIS}, max_cells={cap})"
        )
    total = nx * ny * nz
    budget_adjusted = bool(adjusted_dx > req_dx + 1e-6)
    snapped_max = [snapped_min[d] + float((nx, ny, nz)[d]) * adjusted_dx for d in range(3)]
    # Host RAM: persistent (121 B/cell) + snapshot (57) + reaction/scratch (25) + touched/incremental-p (12) = 215 B/cell (excl. GPU mirror).
    pers_mb = round((total * 121.0) / (1024.0 * 1024.0), 2)
    peak_mb = round((total * 215.0) / (1024.0 * 1024.0), 2)
    return {
        "nx": int(nx), "ny": int(ny), "nz": int(nz),
        "total_cells": int(total),
        "requested_cell_size_m": round(req_dx, 5),
        "cell_size_m": float(adjusted_dx),
        "budget_adjusted": budget_adjusted,
        "domain_min": [float(v) for v in snapped_min],
        "domain_max": [float(v) for v in snapped_max],
        "persistent_memory_mb": pers_mb,
        "peak_memory_mb": peak_mb,
        "estimated_memory_mb": peak_mb,
    }


def resolve_frame_nozzles(nozzle_specs, *, scene=None, resolver=None, frame=1, depsgraph=None, prev_origins=None,
                          dt=1.0 / 24.0, mesh_slot_map=None, strength_mult=1.0, frozen_xforms=None):
    """Evaluate all configured nozzles at ``frame`` (inclusive frame gating + animated transforms)."""
    out = []
    next_origins = {}
    mesh_slots = mesh_slot_map or {}
    frozen = frozen_xforms if frozen_xforms is not None else {}

    for idx, raw in enumerate(nozzle_specs or ()):
        if not isinstance(raw, dict):
            continue
        sf = raw.get("start_frame")
        ef = raw.get("end_frame")
        active = bool(raw.get("active", True))
        if sf is not None and int(frame) < int(sf):
            active = False
        if ef is not None and int(frame) > int(ef):
            active = False
        shape = str(raw.get("shape") or "CONE").upper()
        ref_name = raw.get("object")
        if shape == "MESH" and (not isinstance(ref_name, str) or not ref_name.strip()):
            raise ValueError(f"MESH airflow nozzle #{idx} requires a non-empty 'object' reference")
        ref_obj = _lookup_scene_obj(scene, ref_name, resolver=resolver)
        if isinstance(ref_name, str) and ref_name.strip() and ref_obj is None:
            raise ValueError(f"Airflow nozzle object {ref_name!r} was not found in scene")
        key = str(raw.get("id") or ref_name or f"nozzle_{idx}")
        follow = bool(raw.get("follow_transform", True))
        vspace = str(raw.get("velocity_space") or "LOCAL").upper()
        vel_mps = [float(v) for v in (raw.get("velocity_mps") or (0.0, 0.0, 8.0))]

        if ref_obj is not None:
            ev = ref_obj.evaluated_get(depsgraph) if depsgraph is not None else ref_obj
            if abs(float(ev.matrix_world.determinant())) < 1e-12:
                raise ValueError(f"Airflow nozzle {ref_obj.name!r} has a singular transform")
            if not follow and key in frozen:
                xf12 = list(frozen[key])
            else:
                xf12 = _mat_to_row_major_12(ev.matrix_world)
                if not follow:
                    frozen[key] = list(xf12)
        else:
            pos = raw.get("position") or (0.0, 0.0, 0.5)
            explicit_dir = raw.get("direction")
            if explicit_dir is not None:
                xf12 = _direction_xform_12(pos, explicit_dir)
            else:
                # No explicit direction: orient analytic nozzle throat along velocity_mps without double-rotating LOCAL velocity!
                xf12 = _direction_xform_12(pos, vel_mps)
                if vspace == "LOCAL":
                    spd = math.sqrt(vel_mps[0] ** 2 + vel_mps[1] ** 2 + vel_mps[2] ** 2)
                    vel_mps = [0.0, 0.0, spd]

        origin = (xf12[3], xf12[7], xf12[11])
        next_origins[key] = origin
        lin_vel = [0.0, 0.0, 0.0]
        if prev_origins and key in prev_origins and dt > 1e-6:
            po = prev_origins[key]
            lin_vel = [(origin[d] - po[d]) / float(dt) for d in range(3)]

        out.append({
            "id": key,
            "shape": shape,
            "mesh_slot": int(mesh_slots.get(key, -1)),
            "velocity_space": vspace,
            "active": bool(active),
            "xform_row_major": xf12,
            "linear_vel_mps": lin_vel,
            "velocity_mps": vel_mps,
            "radius_m": float(raw.get("radius_m", 0.08)),
            "length_m": float(raw.get("length_m", 0.45)),
            "slot_height_m": float(raw.get("slot_height_m", 0.04)),
            "spread_rad": float(raw.get("spread_rad", 0.2)),
            "strength": max(0.0, min(1.0, float(raw.get("strength", 0.88)) * float(strength_mult))),
            "falloff": float(raw.get("falloff", 0.25)),
            "inherit_motion": bool(raw.get("inherit_motion", False)),
            "swirl_rad_s": float(raw.get("swirl_rad_s", 0.0)),
        })
    return out, next_origins
