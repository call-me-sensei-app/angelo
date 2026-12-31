# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shape extraction, automatic multi-hull convex decomposition, constraint mapping & bond-graph builders for Jolt."""

import math

import bmesh
from mathutils import Matrix, Vector
import numpy as np

from . import collision_fit
from .jolt_physics_bridge import (
    CON_FIXED, CON_GENERIC, CON_GENERIC_SPRING, CON_HINGE, CON_MOTOR,
    CON_PISTON, CON_POINT, CON_SLIDER,
    DOF_RX, DOF_RY, DOF_RZ, DOF_TX, DOF_TY, DOF_TZ,
    JoltConstraintDescC, LIMIT_FREE, LIMIT_LIMITED, LIMIT_LOCKED, MOTION_DYNAMIC,
)

# Effective stress-concentration factor for pre-cracked / Voronoi-notched fracture interfaces
# relative to unnotched bulk tensile strength (SI: F_max = K_notch * (glue_mpa * 1e6 Pa) * area_m2).
NOTCH_STRESS_FACTOR = 0.0025

_BLENDER_CON_MAP = {
    "FIXED": CON_FIXED, "POINT": CON_POINT, "HINGE": CON_HINGE, "SLIDER": CON_SLIDER,
    "PISTON": CON_PISTON, "GENERIC": CON_GENERIC, "GENERIC_SPRING": CON_GENERIC_SPRING, "MOTOR": CON_MOTOR,
}


def _object_shape_linear_matrix(obj):
    """Return signed 3x3 linear matrix S such that R * S == obj.matrix_world[:3,:3] with det(R) == +1."""
    mw = obj.matrix_world
    _loc, rot, _scale = mw.decompose()
    rot_inv = rot.to_matrix().to_4x4().inverted()
    return (rot_inv @ mw).to_3x3()


def scaled_mesh_verts_and_tris(obj, depsgraph=None, *, mesh_source="FINAL"):
    """Extract vertices in ``obj``'s orthonormal rigid frame (preserving scale, reflection & shear) and outward tris."""
    shape_lin = _object_shape_linear_matrix(obj)
    det = float(shape_lin.determinant())
    mat_np = np.asarray(shape_lin, dtype=np.float32)

    use_eval = (mesh_source != "BASE") and (depsgraph is not None)
    ev = obj.evaluated_get(depsgraph) if use_eval else None
    me = ev.to_mesh() if ev is not None else obj.data
    try:
        if me is None or len(me.vertices) == 0:
            return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
        n_v = len(me.vertices)
        co = np.empty(n_v * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        verts = (co.reshape(n_v, 3) @ mat_np.T).astype(np.float32, copy=False)
        me.calc_loop_triangles()
        n_t = len(me.loop_triangles)
        if n_t > 0:
            tris = np.empty(n_t * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", tris)
            tris = tris.reshape(n_t, 3)
            if det < 0.0:
                tris = tris[:, [0, 2, 1]].copy()
        else:
            tris = np.zeros((0, 3), dtype=np.int32)
        return verts, tris
    finally:
        if ev is not None and me is not None:
            ev.to_mesh_clear()


def _bbox_dims_from_verts(verts):
    if len(verts) == 0:
        return (0.1, 0.1, 0.1), (0.0, 0.0, 0.0)
    mn = verts.min(axis=0)
    mx = verts.max(axis=0)
    dims = np.maximum(1e-3, mx - mn)
    ctr = 0.5 * (mn + mx)
    return (float(dims[0]), float(dims[1]), float(dims[2])), (float(ctr[0]), float(ctr[1]), float(ctr[2]))


def _decompose_concave_to_hulls(verts, tris, max_hulls=8):
    """Decompose a concave dynamic triangle mesh into convex sub-hulls using Angelo's voxel decomposer."""
    if len(verts) < 8 or len(tris) < 4:
        return [verts]
    bm = bmesh.new()
    try:
        bvs = [bm.verts.new((float(v[0]), float(v[1]), float(v[2]))) for v in verts]
        for i0, i1, i2 in tris:
            try:
                bm.faces.new((bvs[int(i0)], bvs[int(i1)], bvs[int(i2)]))
            except ValueError:
                pass
        if len(bm.faces) < 4:
            return [verts]
        is_closed = all(len(e.link_faces) == 2 for e in bm.edges)
        parts = collision_fit._decompose(bm, max(2, int(max_hulls))) if is_closed else collision_fit._loose_parts(bm)
        if not parts or len(parts) <= 1:
            parts = collision_fit._loose_parts(bm)
        if len(parts) > 1:
            hulls = []
            for pts in parts[:max(2, int(max_hulls))]:
                arr = np.asarray(pts, dtype=np.float32)
                if arr.ndim == 2 and arr.shape[1] == 3 and len(arr) >= 4:
                    hulls.append(arr)
            if len(hulls) > 1:
                return hulls
    except Exception:
        pass
    finally:
        bm.free()
    return [verts]


def _wrap_offset_shape(session, inner_sid, center):
    if abs(center[0]) < 1e-5 and abs(center[1]) < 1e-5 and abs(center[2]) < 1e-5:
        return inner_sid
    return session.shape_compound([inner_sid], sub_pos_xyz=[center], sub_rot_wxyz=[(1.0, 0.0, 0.0, 0.0)])


def _rigid_frame_matrix(obj):
    loc, rot, _ = obj.matrix_world.decompose()
    return Matrix.Translation(loc) @ rot.to_matrix().to_4x4()


def build_jolt_shape_for_object(
    session,
    obj,
    *,
    is_dynamic=True,
    shape_override=None,
    depsgraph=None,
    decompose_concave=True,
    max_hulls=8,
    shape_cache=None,
):
    """Create the optimal Jolt collision shape for ``obj`` and return ``(shape_id, meta_dict)``."""
    rbo = getattr(obj, "rigid_body", None)
    shape_kind = str(shape_override or (getattr(rbo, "collision_shape", None) if rbo else None) or "CONVEX_HULL").upper()
    if rbo is None:
        margin = 0.002
    elif getattr(rbo, "use_margin", False):
        margin = max(0.0, min(0.5, float(getattr(rbo, "collision_margin", 0.0))))
    else:
        margin = 0.0
    mesh_src = str(getattr(rbo, "mesh_source", "FINAL")) if rbo else "FINAL"

    if shape_kind == "COMPOUND":
        children = [
            c for c in getattr(obj, "children", ())
            if c.type == "MESH" and getattr(c, "rigid_body", None) is not None
        ]
        if children:
            parent_rigid = _rigid_frame_matrix(obj)
            parent_rigid_inv = parent_rigid.inverted()
            sub_ids, sub_pos, sub_rot = [], [], []
            any_fb = False
            for ch in children:
                cid, cmeta = build_jolt_shape_for_object(
                    session, ch, is_dynamic=is_dynamic, depsgraph=depsgraph,
                    decompose_concave=False, max_hulls=4, shape_cache=shape_cache,
                )
                any_fb = any_fb or bool(cmeta.get("fallback"))
                rel = parent_rigid_inv @ _rigid_frame_matrix(ch)
                loc, rot, _ = rel.decompose()
                sub_ids.append(cid)
                sub_pos.append((float(loc.x), float(loc.y), float(loc.z)))
                sub_rot.append((float(rot.w), float(rot.x), float(rot.y), float(rot.z)))
            sid = session.shape_compound(sub_ids, sub_pos_xyz=sub_pos, sub_rot_wxyz=sub_rot)
            fb = any_fb or session.shape_was_fallback(sid)
            return sid, {"shape": "COMPOUND", "sub_shapes": len(sub_ids), "decomposed": False, "fallback": fb}
        shape_kind = "CONVEX_HULL"

    cache_key = None
    if shape_cache is not None and getattr(obj, "data", None) is not None:
        has_mods = bool(getattr(obj, "modifiers", ())) and mesh_src != "BASE"
        if not has_mods:
            lin = _object_shape_linear_matrix(obj)
            lin_q = tuple(round(float(lin[r][c]), 4) for r in range(3) for c in range(3))
            cache_key = (
                obj.data.as_pointer(), shape_kind, lin_q, round(margin, 5),
                bool(is_dynamic), bool(decompose_concave), int(max_hulls), mesh_src,
            )
            cached = shape_cache.get(cache_key)
            if cached is not None:
                return cached[0], dict(cached[1])

    verts, tris = scaled_mesh_verts_and_tris(obj, depsgraph=depsgraph, mesh_source=mesh_src)
    dims, ctr = _bbox_dims_from_verts(verts)
    hx, hy, hz = 0.5 * dims[0], 0.5 * dims[1], 0.5 * dims[2]

    def _finish(sid, shape_label, *, sub_shapes=1, decomposed=False, extra_fb=False):
        meta = {
            "shape": shape_label,
            "sub_shapes": sub_shapes,
            "decomposed": decomposed,
            "fallback": bool(extra_fb or session.shape_was_fallback(sid)),
        }
        if cache_key is not None:
            shape_cache[cache_key] = (sid, dict(meta))
        return sid, meta

    if shape_kind == "BOX":
        inner = session.shape_box(hx, hy, hz, convex_radius=margin)
        return _finish(_wrap_offset_shape(session, inner, ctr), "BOX", extra_fb=session.shape_was_fallback(inner))
    if shape_kind == "SPHERE":
        inner = session.shape_sphere(max(hx, hy, hz))
        return _finish(_wrap_offset_shape(session, inner, ctr), "SPHERE", extra_fb=session.shape_was_fallback(inner))
    if shape_kind == "CAPSULE":
        rad = max(hx, hy)
        inner = session.shape_capsule(rad, max(0.0, hz - rad))
        return _finish(_wrap_offset_shape(session, inner, ctr), "CAPSULE", extra_fb=session.shape_was_fallback(inner))
    if shape_kind == "CYLINDER":
        inner = session.shape_cylinder(max(hx, hy), hz, convex_radius=margin)
        return _finish(_wrap_offset_shape(session, inner, ctr), "CYLINDER", extra_fb=session.shape_was_fallback(inner))
    if shape_kind == "CONE":
        inner = session.shape_cone(max(hx, hy), dims[2], convex_radius=margin)
        return _finish(_wrap_offset_shape(session, inner, ctr), "CONE", extra_fb=session.shape_was_fallback(inner))

    if shape_kind == "MESH":
        if not is_dynamic and len(tris) > 0:
            sid = session.shape_static_mesh(verts, tris)
            return _finish(sid, "STATIC_MESH")
        if decompose_concave and len(tris) >= 12 and len(verts) >= 10:
            hulls = _decompose_concave_to_hulls(verts, tris, max_hulls=max_hulls)
            if len(hulls) > 1:
                sub_ids = [session.shape_convex_hull(h, convex_radius=margin) for h in hulls]
                any_fb = any(session.shape_was_fallback(s) for s in sub_ids)
                sid = session.shape_compound(sub_ids)
                return _finish(sid, "COMPOUND_HULLS", sub_shapes=len(sub_ids), decomposed=True, extra_fb=any_fb)
        if len(verts) >= 4:
            return _finish(session.shape_convex_hull(verts, convex_radius=margin), "CONVEX_HULL")
        return _finish(session.shape_box(hx, hy, hz, margin), "BOX", extra_fb=True)

    if len(verts) >= 4:
        return _finish(session.shape_convex_hull(verts, convex_radius=margin), "CONVEX_HULL")
    return _finish(session.shape_box(hx, hy, hz, margin), "BOX", extra_fb=True)


def collision_mask_from_rbo(rbo):
    """Encode Blender's 20-element ``rbo.collision_collections`` boolean array into a uint32 mask (preserving 0)."""
    if rbo is None:
        return 1
    cols = getattr(rbo, "collision_collections", None)
    if cols is None:
        return 1
    mask = 0
    for i, enabled in enumerate(cols):
        if i < 32 and bool(enabled):
            mask |= (1 << i)
    return mask


def allowed_dofs_from_object(obj):
    """Map Blender ``lock_location`` / ``lock_rotation`` onto ``(allowed_dofs_mask, all_locked)``."""
    lock_loc = getattr(obj, "lock_location", (False, False, False))
    lock_rot = getattr(obj, "lock_rotation", (False, False, False))
    flags = (DOF_TX, DOF_TY, DOF_TZ, DOF_RX, DOF_RY, DOF_RZ)
    locks = (
        bool(lock_loc[0]), bool(lock_loc[1]), bool(lock_loc[2]),
        bool(lock_rot[0]), bool(lock_rot[1]), bool(lock_rot[2]),
    )
    mask = 0
    for bit, is_locked in zip(flags, locks):
        if not is_locked:
            mask |= bit
    return mask, (mask == 0)


def _lookup_body_idx(body_index_map, obj):
    if obj is None:
        return None
    if hasattr(obj, "as_pointer"):
        idx = body_index_map.get(obj.as_pointer())
        if idx is not None:
            return idx
    return body_index_map.get(obj.name)


def constraint_desc_from_blender(con_obj, body_index_map, *, motion_by_body=None, diagnostics=None):
    """Convert a Blender ``RigidBodyConstraint`` object into ``JoltConstraintDescC`` (or ``None``)."""
    def _skip(reason):
        if diagnostics is not None:
            diagnostics.append({"constraint": getattr(con_obj, "name", "<unknown>"), "reason": reason})
        return None

    rbc = getattr(con_obj, "rigid_body_constraint", None)
    if rbc is None:
        return _skip("no_constraint_component")
    if not getattr(rbc, "enabled", True):
        return _skip("disabled")
    ob1 = getattr(rbc, "object1", None)
    ob2 = getattr(rbc, "object2", None)
    if ob1 is None or ob2 is None:
        return _skip("missing_endpoint")
    b1 = _lookup_body_idx(body_index_map, ob1)
    b2 = _lookup_body_idx(body_index_map, ob2)
    if b1 is None or b2 is None:
        return _skip("endpoint_not_in_world")
    if b1 == b2:
        return _skip("same_body")
    if motion_by_body is not None:
        if motion_by_body.get(b1) != MOTION_DYNAMIC and motion_by_body.get(b2) != MOTION_DYNAMIC:
            return _skip("both_bodies_non_dynamic")

    ctype_str = str(getattr(rbc, "type", "FIXED")).upper()
    desc = JoltConstraintDescC()
    desc.type = _BLENDER_CON_MAP.get(ctype_str, CON_FIXED)
    desc.body1_idx = int(b1)
    desc.body2_idx = int(b2)
    desc.disable_collisions = 1 if getattr(rbc, "disable_collisions", True) else 0
    desc.is_bond = 0
    # Respect the artist's constraint Empty world pivot for all user-authored constraints.
    desc.auto_detect_point = 0

    mw = con_obj.matrix_world
    loc, rot, _ = mw.decompose()
    rot3 = rot.to_matrix()
    ax = rot3 @ Vector((1.0, 0.0, 0.0))
    ay = rot3 @ Vector((0.0, 1.0, 0.0))
    az = rot3 @ Vector((0.0, 0.0, 1.0))
    desc.pivot[0], desc.pivot[1], desc.pivot[2] = float(loc.x), float(loc.y), float(loc.z)
    desc.axis_x[0], desc.axis_x[1], desc.axis_x[2] = float(ax.x), float(ax.y), float(ax.z)
    desc.axis_y[0], desc.axis_y[1], desc.axis_y[2] = float(ay.x), float(ay.y), float(ay.z)
    desc.axis_z[0], desc.axis_z[1], desc.axis_z[2] = float(az.x), float(az.y), float(az.z)

    if ctype_str == "HINGE":
        if getattr(rbc, "use_limit_ang_z", False):
            desc.limit_mode[5] = LIMIT_LIMITED
            desc.limit_min[5] = float(getattr(rbc, "limit_ang_z_lower", -math.pi))
            desc.limit_max[5] = float(getattr(rbc, "limit_ang_z_upper", math.pi))
        else:
            desc.limit_mode[5] = LIMIT_FREE
    elif ctype_str == "SLIDER":
        if getattr(rbc, "use_limit_lin_x", False):
            desc.limit_mode[0] = LIMIT_LIMITED
            desc.limit_min[0] = float(getattr(rbc, "limit_lin_x_lower", -1.0))
            desc.limit_max[0] = float(getattr(rbc, "limit_lin_x_upper", 1.0))
        else:
            desc.limit_mode[0] = LIMIT_FREE
    elif ctype_str == "PISTON":
        for a in range(6):
            desc.limit_mode[a] = LIMIT_LOCKED
        if getattr(rbc, "use_limit_lin_x", False):
            desc.limit_mode[0] = LIMIT_LIMITED
            desc.limit_min[0] = float(getattr(rbc, "limit_lin_x_lower", -1.0))
            desc.limit_max[0] = float(getattr(rbc, "limit_lin_x_upper", 1.0))
        else:
            desc.limit_mode[0] = LIMIT_FREE
        if getattr(rbc, "use_limit_ang_x", False):
            desc.limit_mode[3] = LIMIT_LIMITED
            desc.limit_min[3] = float(getattr(rbc, "limit_ang_x_lower", -math.pi))
            desc.limit_max[3] = float(getattr(rbc, "limit_ang_x_upper", math.pi))
        else:
            desc.limit_mode[3] = LIMIT_FREE
    elif ctype_str in ("GENERIC", "GENERIC_SPRING"):
        spring_type = str(getattr(rbc, "spring_type", "SPRING2")).upper()
        axes = (
            ("lin_x", 0), ("lin_y", 1), ("lin_z", 2),
            ("ang_x", 3), ("ang_y", 4), ("ang_z", 5),
        )
        for suffix, idx in axes:
            if getattr(rbc, f"use_limit_{suffix}", False):
                lo = float(getattr(rbc, f"limit_{suffix}_lower", 0.0))
                hi = float(getattr(rbc, f"limit_{suffix}_upper", 0.0))
                if abs(hi - lo) < 1e-6 and abs(lo) < 1e-6:
                    desc.limit_mode[idx] = LIMIT_LOCKED
                else:
                    desc.limit_mode[idx] = LIMIT_LIMITED
                    desc.limit_min[idx] = lo
                    desc.limit_max[idx] = hi
            else:
                desc.limit_mode[idx] = LIMIT_FREE
            if ctype_str == "GENERIC_SPRING":
                ch = suffix[-1]
                use_attr = f"use_spring_{ch}" if idx < 3 else f"use_spring_ang_{ch}"
                stiff_attr = f"spring_stiffness_{ch}" if idx < 3 else f"spring_stiffness_ang_{ch}"
                damp_attr = f"spring_damping_{ch}" if idx < 3 else f"spring_damping_ang_{ch}"
                if getattr(rbc, use_attr, False):
                    desc.spring_enabled[idx] = 1
                    desc.spring_stiffness[idx] = max(0.0, float(getattr(rbc, stiff_attr, 10.0)))
                    raw_d = float(getattr(rbc, damp_attr, 0.5))
                    desc.spring_damping[idx] = max(0.0, min(1.0, 1.0 - raw_d)) if spring_type == "SPRING1" else max(0.0, raw_d)
    elif ctype_str == "MOTOR":
        for a in range(6):
            desc.limit_mode[a] = LIMIT_FREE
        if getattr(rbc, "use_motor_lin", False):
            desc.motor_lin_enabled = 1
            desc.motor_lin_target_vel = float(getattr(rbc, "motor_lin_target_velocity", 1.0))
            desc.motor_lin_max_impulse = max(0.0, float(getattr(rbc, "motor_lin_max_impulse", 1.0)))
        if getattr(rbc, "use_motor_ang", False):
            desc.motor_ang_enabled = 1
            desc.motor_ang_target_vel = float(getattr(rbc, "motor_ang_target_velocity", 1.0))
            desc.motor_ang_max_impulse = max(0.0, float(getattr(rbc, "motor_ang_max_impulse", 1.0)))

    if getattr(rbc, "use_breaking", False):
        desc.breaking_impulse_ns = max(1e-4, float(getattr(rbc, "breaking_threshold", 10.0)))
    return desc


def _make_bond_desc(b1, b2, mid, contact_area, r_ref, glue_mpa):
    max_force_n = max(1.0, float(glue_mpa) * 1.0e6 * NOTCH_STRESS_FACTOR * max(1e-4, float(contact_area)))
    max_torque_nm = max(0.5, max_force_n * max(0.01, float(r_ref)))
    desc = JoltConstraintDescC()
    desc.type = CON_FIXED
    desc.body1_idx = int(b1)
    desc.body2_idx = int(b2)
    desc.disable_collisions = 1
    desc.is_bond = 1
    desc.auto_detect_point = 1
    desc.pivot[0], desc.pivot[1], desc.pivot[2] = float(mid.x), float(mid.y), float(mid.z)
    desc.axis_x[0], desc.axis_y[1], desc.axis_z[2] = 1.0, 1.0, 1.0
    desc.breaking_force_n = float(max_force_n)
    desc.breaking_torque_nm = float(max_torque_nm)
    return desc


def build_bonded_fracture_graph(
    centers_w,
    radii_w,
    body_indices,
    *,
    glue_mpa=3.2,
    neighbor_scale=1.18,
    bboxes_w=None,
    shared_face_pairs=None,
):
    """Build adjacent shard tensile/shear bond descriptors using exact shared faces or O(N) spatial AABB grid."""
    n = len(body_indices)
    if n < 2 or glue_mpa <= 0.0:
        return []
    if shared_face_pairs:
        bonds = []
        for i, j, area_m2, mid in shared_face_pairs:
            r_ref = min(float(radii_w[i]), float(radii_w[j]))
            bonds.append(_make_bond_desc(body_indices[i], body_indices[j], mid, area_m2, r_ref, glue_mpa))
        return bonds

    use_aabb = bboxes_w is not None and len(bboxes_w) == n
    if use_aabb:
        cell_size = max(0.05, float(np.median([max(1e-3, (mx - mn).length) for mn, mx in bboxes_w])) * 0.75)
    else:
        cell_size = max(0.05, float(np.median([max(1e-3, float(r)) for r in radii_w])) * 2.0 * float(neighbor_scale))

    grid = {}
    for i in range(n):
        if use_aabb:
            mn, mx = bboxes_w[i]
            pad = max(0.01, 0.08 * float(radii_w[i]))
            x0, y0, z0 = int(math.floor((mn.x - pad) / cell_size)), int(math.floor((mn.y - pad) / cell_size)), int(math.floor((mn.z - pad) / cell_size))
            x1, y1, z1 = int(math.floor((mx.x + pad) / cell_size)), int(math.floor((mx.y + pad) / cell_size)), int(math.floor((mx.z + pad) / cell_size))
        else:
            ci = centers_w[i]
            rad = float(radii_w[i]) * float(neighbor_scale)
            x0, y0, z0 = int(math.floor((ci.x - rad) / cell_size)), int(math.floor((ci.y - rad) / cell_size)), int(math.floor((ci.z - rad) / cell_size))
            x1, y1, z1 = int(math.floor((ci.x + rad) / cell_size)), int(math.floor((ci.y + rad) / cell_size)), int(math.floor((ci.z + rad) / cell_size))
        # Clamp per-body cell span to avoid huge slabs flooding the hash table.
        if (x1 - x0) > 8 or (y1 - y0) > 8 or (z1 - z0) > 8:
            x0 = x1 = int(math.floor(centers_w[i].x / cell_size))
            y0 = y1 = int(math.floor(centers_w[i].y / cell_size))
            z0 = z1 = int(math.floor(centers_w[i].z / cell_size))
        for gx in range(x0, x1 + 1):
            for gy in range(y0, y1 + 1):
                for gz in range(z0, z1 + 1):
                    grid.setdefault((gx, gy, gz), []).append(i)

    tested = set()
    bonds = []
    for bucket in grid.values():
        m = len(bucket)
        if m < 2:
            continue
        for a in range(m):
            i = bucket[a]
            for b in range(a + 1, m):
                j = bucket[b]
                pair = (i, j) if i < j else (j, i)
                if pair in tested:
                    continue
                tested.add(pair)
                ci, cj = centers_w[i], centers_w[j]
                ri, rj = float(radii_w[i]), float(radii_w[j])
                r_min = max(0.01, min(ri, rj))
                if use_aabb:
                    mni, mxi = bboxes_w[i]
                    mnj, mxj = bboxes_w[j]
                    pad = max(0.02, 0.12 * r_min)
                    ov_x = min(mxi.x, mxj.x) - max(mni.x, mnj.x) + pad
                    ov_y = min(mxi.y, mxj.y) - max(mni.y, mnj.y) + pad
                    ov_z = min(mxi.z, mxj.z) - max(mni.z, mnj.z) + pad
                    if ov_x <= 0.0 or ov_y <= 0.0 or ov_z <= 0.0:
                        continue
                    dims_ov = sorted((max(0.01, ov_x), max(0.01, ov_y), max(0.01, ov_z)))
                    contact_area = max(1e-4, min(dims_ov[1] * dims_ov[2], math.pi * (0.4 * r_min) ** 2))
                else:
                    if (cj - ci).length > (ri + rj) * float(neighbor_scale):
                        continue
                    contact_area = max(1e-4, math.pi * (0.35 * r_min) ** 2)
                bonds.append(_make_bond_desc(body_indices[i], body_indices[j], (ci + cj) * 0.5, contact_area, r_min, glue_mpa))
    return bonds
