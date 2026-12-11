# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose-battery application, evaluated BVH penetration queries, and damped inverse-LBS push.

Sibling helper for ``cloth_refit_clipping``; delegates Mask classification and writing to
``cloth_refit_mask`` (re-exporting ``update_covered_body_mask``) so every module stays under 500 lines.
"""

import math

from .cloth_refit_mask import (  # noqa: F401
    active_mask_specs,
    classify_masked_tris,
    is_smooth_masked_hit,
    mask_viewport_driver_fcurves,
    update_covered_body_mask,
)
from .cloth_refit_spec import POSE_DEFINITIONS
from .cloth_refit_state import check_invertible_matrix, first_topology_modifier


def armature_bones_world(armature_obj):
    if armature_obj is None or armature_obj.type != "ARMATURE":
        return []
    mw = armature_obj.matrix_world
    out = []
    for b in armature_obj.data.bones:
        h, t = mw @ b.head_local, mw @ b.tail_local
        out.append({
            "name": b.name,
            "head": (float(h.x), float(h.y), float(h.z)),
            "tail": (float(t.x), float(t.y), float(t.z)),
            "parent": b.parent.name if b.parent else None,
            "deform": bool(b.use_deform),
        })
    return out


def snapshot_pose(armature_obj, scene):
    snap = {}
    if armature_obj is not None and armature_obj.pose is not None:
        for pb in armature_obj.pose.bones:
            snap[pb.name] = (
                pb.location.copy(), pb.rotation_mode, pb.rotation_quaternion.copy(),
                pb.rotation_euler.copy(), tuple(pb.rotation_axis_angle), pb.scale.copy(),
            )
    saved_time = (
        (int(scene.frame_current), float(getattr(scene, "frame_subframe", 0.0)))
        if scene is not None else None
    )
    return snap, saved_time


def restore_pose(armature_obj, scene, saved, *, restore_frame=False):
    """Restore timeline frame/subframe (only if changed) FIRST, then restore captured pose channels."""
    snap, saved_time = saved
    if scene is not None and saved_time is not None:
        if isinstance(saved_time, tuple):
            sf, ssub = int(saved_time[0]), float(saved_time[1])
        else:
            sf, ssub = int(saved_time), 0.0
        cur_f = int(scene.frame_current)
        cur_sub = float(getattr(scene, "frame_subframe", 0.0))
        if restore_frame or cur_f != sf or abs(cur_sub - ssub) > 1e-6:
            scene.frame_set(sf, subframe=ssub)
    if armature_obj is not None and armature_obj.pose is not None:
        for name, (loc, mode, quat, euler, aa, scl) in snap.items():
            pb = armature_obj.pose.bones.get(name)
            if pb is None:
                continue
            pb.location, pb.rotation_mode = loc, mode
            pb.rotation_quaternion, pb.rotation_euler = quat, euler
            pb.rotation_axis_angle, pb.scale = aa, scl


def _world_axis_for_action(role, axis_code):
    from mathutils import Vector

    is_left = role.endswith("_l")
    if axis_code in ("ABDUCT", "SHRUG"):
        return Vector((0.0, -1.0, 0.0)) if is_left else Vector((0.0, 1.0, 0.0))
    if axis_code == "FLEX_FWD":
        if "arm" in role or "clavicle" in role:
            return Vector((0.0, 0.0, -1.0)) if is_left else Vector((0.0, 0.0, 1.0))
        if "thigh" in role or "shin" in role:
            return Vector((-1.0, 0.0, 0.0))
        return Vector((1.0, 0.0, 0.0))
    if axis_code == "BEND_KNEE":
        return Vector((1.0, 0.0, 0.0))
    if axis_code == "BEND_ELBOW":
        return Vector((0.0, 0.0, -1.0)) if is_left else Vector((0.0, 0.0, 1.0))
    if axis_code == "TWIST":
        return Vector((0.0, 0.0, 1.0))
    return Vector((1.0, 0.0, 0.0))


def _set_pb_local_quat(pb, q_local):
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        pb.rotation_quaternion = q_local
    elif mode == "AXIS_ANGLE":
        axis, angle = q_local.to_axis_angle()
        pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
    else:
        pb.rotation_euler = q_local.to_euler(mode)


def apply_pose_definition(armature_obj, bone_roles, pose_id, saved_pose):
    """Apply a profile-free pose definition to ``armature_obj``; return primary ``(bone_name, q_local)``."""
    from mathutils import Quaternion

    restore_pose(armature_obj, None, (saved_pose, None))
    if armature_obj is None or armature_obj.pose is None or pose_id not in POSE_DEFINITIONS:
        return None, None

    _cat, primary_role, rotations = POSE_DEFINITIONS[pose_id]
    mw = armature_obj.matrix_world
    primary_info = (None, None)

    for role, axis_code, degrees in rotations:
        bone_name = bone_roles.get(role)
        if not bone_name:
            continue
        pb = armature_obj.pose.bones.get(bone_name)
        rest_b = armature_obj.data.bones.get(bone_name)
        if pb is None or rest_b is None:
            continue
        w_axis = _world_axis_for_action(role, axis_code)
        r_world = (mw @ rest_b.matrix_local).to_3x3().normalized()
        try:
            local_axis = (r_world.inverted() @ w_axis).normalized()
        except ValueError:
            local_axis = w_axis
        q_local = Quaternion(local_axis, math.radians(float(degrees)))
        _set_pb_local_quat(pb, q_local)
        if role == primary_role or primary_info[0] is None:
            primary_info = (bone_name, q_local)
    return primary_info


def eval_world_bvh(obj, depsgraph):
    """Build world-space BVH of ``obj`` with winding fix, muted Mask drivers, and Smooth-Mask classification."""
    from mathutils.bvhtree import BVHTree

    mask_specs = active_mask_specs(obj)
    muted_fcs = []
    saved_vp = []
    if mask_specs:
        mods = [m for m, *_rest in mask_specs]
        for fc in mask_viewport_driver_fcurves(obj, mods):
            muted_fcs.append((fc, bool(fc.mute)))
            fc.mute = True
        for mod in mods:
            saved_vp.append((mod, bool(mod.show_viewport)))
            mod.show_viewport = False
        obj.update_tag()
        depsgraph.update()

    try:
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        try:
            mesh.calc_loop_triangles()
            mw = obj.matrix_world
            verts = [mw @ v.co for v in mesh.vertices]
            tris = [tuple(t.vertices) for t in mesh.loop_triangles]
            if tris and float(mw.to_3x3().determinant()) < 0.0:
                tris = [t[::-1] for t in tris]
            topo_matches = (
                first_topology_modifier(obj) is None
                and len(mesh.vertices) == len(obj.data.vertices)
                and len(mesh.polygons) == len(obj.data.polygons)
            )
            hidden_tris, smooth_mask_tris = classify_masked_tris(mesh, tris, mask_specs)
            if not verts or not tris:
                return None, [], [], hidden_tris, smooth_mask_tris, topo_matches
            return BVHTree.FromPolygons(verts, tris, all_triangles=True), verts, tris, hidden_tris, smooth_mask_tris, topo_matches
        finally:
            ev.to_mesh_clear()
    finally:
        if saved_vp or muted_fcs:
            for fc, prev_mute in muted_fcs:
                fc.mute = prev_mute
            for mod, prev_vp in saved_vp:
                mod.show_viewport = prev_vp
            obj.update_tag()
            depsgraph.update()


def eval_garment_world(garment_obj, depsgraph):
    import numpy as np

    ev = garment_obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    try:
        mesh.calc_loop_triangles()
        mw = garment_obj.matrix_world
        verts = np.array([tuple(mw @ v.co) for v in mesh.vertices], dtype=np.float64)
        tris = np.array([tuple(t.vertices) for t in mesh.loop_triangles], dtype=np.int32)
        return verts, tris
    finally:
        ev.to_mesh_clear()


def measure_pose_penetration(
    body_bvh, g_verts, g_tris, clearance_m,
    hidden_body_tris=None, *, body_verts=None, body_tris=None, smooth_mask_tris=None,
):
    """Measure exact vertex & triangle-centroid penetration against evaluated posed ``body_bvh``."""
    import numpy as np
    from mathutils import Vector

    n = len(g_verts)
    pen_depth = np.zeros(n, dtype=np.float64)
    push_world = np.zeros((n, 3), dtype=np.float64)
    hit_body_tris = set()

    if n == 0:
        return 0, 0.0, pen_depth, push_world, hit_body_tris
    if body_bvh is None:
        raise ValueError("Target body has no evaluated surface faces to measure clipping")

    find = body_bvh.find_nearest
    for i in range(n):
        p = g_verts[i]
        pv = Vector((float(p[0]), float(p[1]), float(p[2])))
        loc, norm, tri_idx, _dist = find(pv)
        if loc is None or norm.length < 1e-6:
            continue
        ti = int(tri_idx)
        if (hidden_body_tris and ti in hidden_body_tris) or is_smooth_masked_hit(loc, ti, body_verts, body_tris, smooth_mask_tris):
            continue
        nn = norm.normalized()
        signed = float((pv - loc).dot(nn))
        if signed < -1e-4:
            pen_depth[i] = -signed
            hit_body_tris.add(ti)
        if signed < clearance_m:
            need = clearance_m - signed
            push_world[i] = (nn.x * need, nn.y * need, nn.z * need)

    max_tri_pen = 0.0
    for tri in g_tris:
        i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
        c = (g_verts[i0] + g_verts[i1] + g_verts[i2]) / 3.0
        cv = Vector((float(c[0]), float(c[1]), float(c[2])))
        loc, norm, tri_idx, _dist = find(cv)
        if loc is None or norm.length < 1e-6:
            continue
        ti = int(tri_idx)
        if (hidden_body_tris and ti in hidden_body_tris) or is_smooth_masked_hit(loc, ti, body_verts, body_tris, smooth_mask_tris):
            continue
        nn = norm.normalized()
        signed = float((cv - loc).dot(nn))
        if signed < -1e-4:
            max_tri_pen = max(max_tri_pen, -signed)
            hit_body_tris.add(ti)
        if signed < clearance_m * 0.85:
            need = clearance_m - signed
            delta = np.array([nn.x * need, nn.y * need, nn.z * need], dtype=np.float64)
            dnorm = float(np.linalg.norm(delta))
            for idx in (i0, i1, i2):
                if dnorm > float(np.linalg.norm(push_world[idx])):
                    push_world[idx] = delta

    clipped = int(np.count_nonzero(pen_depth > 1e-4))
    max_pen_m = max(float(np.max(pen_depth)) if n else 0.0, max_tri_pen)
    return clipped, max_pen_m, pen_depth, push_world, hit_body_tris


def world_push_to_rest_local(garment_obj, armature_obj, push_world):
    """Map posed world-space push vectors into garment rest local space via damped SVD inverse LBS."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if len(push_world) != n:
        return np.zeros((n, 3), dtype=np.float64)

    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    gw_inv3 = np.array(garment_obj.matrix_world.to_3x3().inverted(), dtype=np.float64)
    out = np.zeros((n, 3), dtype=np.float64)
    nz_idx = np.flatnonzero(np.linalg.norm(push_world, axis=1) > 1e-6)
    if len(nz_idx) == 0:
        return out

    if armature_obj is None or armature_obj.pose is None:
        out[nz_idx] = push_world[nz_idx] @ gw_inv3.T
        return out

    check_invertible_matrix(armature_obj.matrix_world, armature_obj.name)
    arm_w = armature_obj.matrix_world
    arm_w_inv = arm_w.inverted()
    vg_to_deform = {}
    for vg in garment_obj.vertex_groups:
        pb = armature_obj.pose.bones.get(vg.name)
        rb = armature_obj.data.bones.get(vg.name)
        if pb is not None and rb is not None and rb.use_deform:
            try:
                rb_inv = rb.matrix_local.inverted()
            except ValueError:
                continue
            mat = arm_w @ pb.matrix @ rb_inv @ arm_w_inv
            vg_to_deform[vg.index] = np.array(mat.to_3x3(), dtype=np.float64)

    eye3 = np.eye(3, dtype=np.float64)
    verts = garment_obj.data.vertices
    for i in nz_idx:
        v = verts[int(i)]
        m = np.zeros((3, 3), dtype=np.float64)
        wsum = 0.0
        for g in v.groups:
            dm = vg_to_deform.get(g.group)
            if dm is not None and g.weight > 1e-6:
                m += dm * float(g.weight)
                wsum += float(g.weight)
        m = (m / wsum) if wsum > 1e-6 else eye3
        try:
            u, s, vt = np.linalg.svd(m)
            s_inv = np.where(s > 0.1, 1.0 / s, 0.0)
            m_inv = (vt.T * s_inv[None, :]) @ u.T
        except np.linalg.LinAlgError:
            m_inv = eye3
        rest_v = gw_inv3 @ (m_inv @ push_world[int(i)])
        ref_norm = float(np.linalg.norm(gw_inv3 @ push_world[int(i)]))
        r_norm = float(np.linalg.norm(rest_v))
        max_norm = 3.0 * ref_norm
        if r_norm > max_norm and r_norm > 1e-12:
            rest_v = rest_v * (max_norm / r_norm)
        out[int(i)] = rest_v
    return out


def smooth_rest_delta(delta, edges, cloth_mask, rigid_islands, *, border_verts=None, max_push_m=None):
    """Apply smooth 3-ring Gaussian/Laplacian falloff to push deltas, guarding open borders & rigid islands."""
    import numpy as np

    d = np.asarray(delta, dtype=np.float64).copy()
    n = len(d)
    if max_push_m is not None and max_push_m > 0.0 and n > 0:
        mags = np.linalg.norm(d, axis=1)
        over = mags > float(max_push_m)
        if np.any(over):
            d[over] *= (float(max_push_m) / mags[over])[:, None]

    if len(edges) > 0 and n > 0:
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        e = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
        e = e[cloth_mask[e[:, 0]] & cloth_mask[e[:, 1]]]
        if len(e) > 0:
            orig_mags = np.linalg.norm(d, axis=1)
            pushed = orig_mags > 1e-6
            if np.any(pushed):
                i0, i1 = e[:, 0], e[:, 1]
                deg = np.zeros(n, dtype=np.float64)
                np.add.at(deg, i0, 1.0)
                np.add.at(deg, i1, 1.0)
                has_deg = (deg > 0.0) & cloth_mask
                orig_dir = np.zeros_like(d)
                orig_dir[pushed] = d[pushed] / orig_mags[pushed, None]
                # 3-ring smooth falloff: non-pushed rings blend smoothly; pushed vertices keep full clearance
                for falloff in (0.65, 0.50, 0.35):
                    acc = np.zeros_like(d)
                    np.add.at(acc, i0, d[i1])
                    np.add.at(acc, i1, d[i0])
                    avg = np.zeros_like(d)
                    avg[has_deg] = acc[has_deg] / deg[has_deg, None]
                    ring = (~pushed) & has_deg
                    if np.any(ring):
                        d[ring] = (1.0 - falloff) * d[ring] + falloff * avg[ring]
                    pm = pushed & has_deg
                    if np.any(pm):
                        sm = 0.65 * d[pm] + 0.35 * avg[pm]
                        proj = np.sum(sm * orig_dir[pm], axis=1)
                        deficit = np.maximum(0.0, orig_mags[pm] - proj)
                        d[pm] = sm + orig_dir[pm] * deficit[:, None]
                if border_verts is not None and len(border_verts) > 0:
                    bmask = np.zeros(n, dtype=bool)
                    bmask[border_verts] = True
                    bm_unpushed = bmask & (~pushed) & has_deg
                    if np.any(bm_unpushed):
                        d[bm_unpushed] *= 0.55

    for comp in rigid_islands:
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        mags = np.linalg.norm(d[idx], axis=1)
        if float(np.max(mags)) > 1e-6:
            best = idx[int(np.argmax(mags))]
            d[idx] = d[best][None, :]
    return d
