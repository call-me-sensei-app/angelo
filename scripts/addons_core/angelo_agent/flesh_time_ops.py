# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dynamic Soft-Tissue Inertia & Sliding on Flesh + Clip-Based Non-Linear Time Editor (v3.0.0)."""

import math
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .refusal_codes import RefusalError
from .v30_anim_comp_spec import TISSUE_PRESETS
from . import mesh_buffers


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _mesh_world_coords(obj):
    n = len(obj.data.vertices)
    co = np.empty(n * 3, dtype=np.float64)
    mesh_buffers.read_positions(obj.data, co)
    co = co.reshape((n, 3))
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return co @ mw[:3, :3].T + mw[:3, 3]


def _closest_point_segment(pts, a, b):
    """Vectorized closest point on segment (a, b) for pts (N, 3)."""
    ab = b - a
    len_sq = float(np.dot(ab, ab))
    if len_sq < 1e-12:
        return np.broadcast_to(a, pts.shape).copy()
    t = np.clip(((pts - a) @ ab) / len_sq, 0.0, 1.0)
    return a[None, :] + t[:, None] * ab[None, :]


def _bone_capsules_world(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return []
    mw = arm_obj.matrix_world
    caps = []
    for pb in arm_obj.pose.bones:
        ha = np.array(mw @ pb.head, dtype=np.float64)
        hb = np.array(mw @ pb.tail, dtype=np.float64)
        blen = float(np.linalg.norm(hb - ha))
        rad = max(0.015, min(0.08, 0.14 * blen))
        caps.append((ha, hb, rad))
    return caps


def _build_collider_bvhs(objs, deps=None):
    bvhs = []
    for o in objs:
        if o is None or o.type != "MESH":
            continue
        eo = o.evaluated_get(deps) if deps is not None else o
        bm = bmesh.new()
        bm.from_mesh(eo.data)
        bmesh.ops.transform(bm, matrix=eo.matrix_world, verts=bm.verts)
        bvhs.append(BVHTree.FromBMesh(bm))
        bm.free()
    return bvhs


def apply_flesh_dynamic_sim(context, obj, operation):
    """Simulate second-order viscoelastic soft-tissue inertia & tangential sliding over bone/collider capsules."""
    _mesh(context, obj)
    t0 = time.perf_counter()
    p = operation["parameters"]
    scene = context.scene
    preset = TISSUE_PRESETS[p["tissue_preset"]]
    mass = float(preset["mass"])
    stiff = float(preset["stiffness"])
    damp = float(preset["damping"])
    slide_lim = float(preset["slide_limit_m"])
    inertia_scale = float(p["inertia_scale"])
    slide_str = float(p["slide_strength"])
    frames = int(p["frames"])
    substeps = int(p["substeps"])

    arm_obj = _resolve_obj(context, scene, p.get("armature"))
    colliders = [_resolve_obj(context, scene, h) for h in p.get("collider_objects", ())]
    colliders = [c for c in colliders if c is not None and c.type == "MESH" and c != obj]

    n_v = len(obj.data.vertices)
    if n_v == 0:
        return _readback(obj, operation, flesh_dynamic={"frames_simulated": 0, "max_lag_mm": 0.0})

    # Per-vertex compliance weights (from vertex group or anatomical surface-distance envelope)
    weights = np.ones(n_v, dtype=np.float64)
    vg_name = p.get("vertex_group")
    if vg_name and vg_name in obj.vertex_groups:
        vg_idx = obj.vertex_groups[vg_name].index
        weights[:] = 0.0
        for v in obj.data.vertices:
            for g in v.groups:
                if g.group == vg_idx:
                    weights[v.index] = float(g.weight)
                    break
    else:
        co_local = np.empty(n_v * 3, dtype=np.float64)
        mesh_buffers.read_positions(obj.data, co_local)
        co_local = co_local.reshape((n_v, 3))
        z_min, z_max = float(co_local[:, 2].min()), float(co_local[:, 2].max())
        z_span = max(1e-4, z_max - z_min)
        # Pin top attachment collar softly while letting mid/lower tissue carry inertia
        z_norm = (co_local[:, 2] - z_min) / z_span
        weights = np.clip(1.0 - np.maximum(0.0, (z_norm - 0.85) / 0.15), 0.05, 1.0)

    # Sample kinematic trajectory, bone capsules & animated collider BVHs across frames
    orig_frame = scene.frame_current
    start_f = int(orig_frame)
    targets = []
    frame_caps = []
    frame_bvhs = []
    final_mw = obj.matrix_world.copy()
    deps = bpy.context.evaluated_depsgraph_get()
    try:
        for fi in range(frames):
            scene.frame_set(start_f + fi)
            deps.update()
            eval_obj = obj.evaluated_get(deps)
            final_mw = eval_obj.matrix_world.copy()
            eval_me = eval_obj.to_mesh()
            if len(eval_me.vertices) == n_v:
                co = np.empty(n_v * 3, dtype=np.float64)
                mesh_buffers.read_positions(eval_me, co)
                co = co.reshape((n_v, 3))
                mw = np.array(final_mw, dtype=np.float64)
                targets.append(co @ mw[:3, :3].T + mw[:3, 3])
            else:
                targets.append(_mesh_world_coords(obj))
            eval_obj.to_mesh_clear()
            frame_caps.append(_bone_capsules_world(arm_obj.evaluated_get(deps) if arm_obj is not None else None))
            frame_bvhs.append(_build_collider_bvhs(colliders, deps=deps) if colliders else [])
    finally:
        scene.frame_set(orig_frame)

    if abs(final_mw.determinant()) < 1e-12:
        raise RefusalError("flesh_dynamic_sim: target object has singular (zero-scale) transform", code="VALIDATION")
    fps = float(max(1, scene.render.fps))
    dt = 1.0 / (fps * float(substeps))
    grav = np.array([0.0, 0.0, -9.80665], dtype=np.float64)

    u = np.zeros((n_v, 3), dtype=np.float64)
    vel = np.zeros((n_v, 3), dtype=np.float64)
    max_lag_m = 0.0
    max_slide_m = 0.0
    contacts = 0

    for fi in range(frames):
        x_t = targets[fi]
        if fi < 2:
            a_kin = np.zeros_like(x_t)
        else:
            a_kin = (x_t - 2.0 * targets[fi - 1] + targets[fi - 2]) * (fps * fps)
        caps = frame_caps[fi]
        bvhs = frame_bvhs[fi]
        for _s in range(substeps):
            # Viscoelastic Kelvin-Voigt soft tissue: m*u'' + c*u' + k*u = w * (-m*a_kin + m*g_tissue)
            f_ext = (weights[:, None] * inertia_scale) * (-mass * a_kin + mass * 0.12 * grav[None, :])
            f_int = -stiff * u - damp * vel
            acc = (f_ext + f_int) / max(0.05, mass)
            vel += acc * dt
            u += vel * dt
            u_norm = np.linalg.norm(u, axis=1)
            lim = max(slide_lim * 2.5, 0.05)
            over = u_norm > lim
            if np.any(over):
                u[over] *= (lim / u_norm[over])[:, None]
                vel[over] *= 0.5

            pos = x_t + u
            for ha, hb, rad in caps:
                cp = _closest_point_segment(pos, ha, hb)
                diff = pos - cp
                dist = np.linalg.norm(diff, axis=1)
                hit = dist < rad
                if np.any(hit):
                    contacts += int(np.count_nonzero(hit))
                    d_hit = dist[hit]
                    safe_n = np.where((d_hit > 1e-6)[:, None], diff[hit] / np.maximum(d_hit, 1e-6)[:, None], np.array([[0.0, 0.0, 1.0]]))
                    pos_out = cp[hit] + safe_n * rad
                    du = pos_out - x_t[hit]
                    u_n = np.sum(du * safe_n, axis=1, keepdims=True) * safe_n
                    u_tan = (du - u_n) * slide_str
                    tan_len = np.linalg.norm(u_tan, axis=1)
                    if tan_len.size:
                        max_slide_m = max(max_slide_m, float(tan_len.max()))
                    clip_t = np.minimum(1.0, slide_lim / np.maximum(tan_len, 1e-9))
                    u[hit] = u_n + u_tan * clip_t[:, None]
                    vn = np.sum(vel[hit] * safe_n, axis=1, keepdims=True)
                    vel[hit] = vel[hit] - np.minimum(0.0, vn) * safe_n
                    pos = x_t + u

            if bvhs:
                for bvh in bvhs:
                    for vi in range(n_v):
                        pt = Vector((float(pos[vi, 0]), float(pos[vi, 1]), float(pos[vi, 2])))
                        loc, nrm_v, _fidx, dist = bvh.find_nearest(pt, 0.04)
                        if loc is not None and dist < 0.015:
                            to_p = pt - loc
                            if to_p.dot(nrm_v) < 0.008:
                                contacts += 1
                                n_arr = np.array([nrm_v.x, nrm_v.y, nrm_v.z], dtype=np.float64)
                                n_arr /= max(1e-6, float(np.linalg.norm(n_arr)))
                                push = (0.008 - float(to_p.dot(nrm_v))) * n_arr
                                u[vi] += push
                                u_n = float(np.dot(u[vi], n_arr)) * n_arr
                                u_tan = (u[vi] - u_n) * slide_str
                                tlen = float(np.linalg.norm(u_tan))
                                max_slide_m = max(max_slide_m, tlen)
                                if tlen > slide_lim:
                                    u_tan *= slide_lim / tlen
                                u[vi] = u_n + u_tan
                                vel[vi] *= 0.7

        cur_lag = float(np.linalg.norm(u, axis=1).max())
        max_lag_m = max(max_lag_m, cur_lag)

    # Convert final world displacement back into object-local space using final-frame matrix_world
    inv_mw = np.array(final_mw.inverted(), dtype=np.float64)
    u_local = u @ inv_mw[:3, :3].T
    base_co = np.empty(n_v * 3, dtype=np.float64)
    mesh_buffers.read_positions(obj.data, base_co)
    base_co = base_co.reshape((n_v, 3))
    final_co = (base_co + u_local).astype(np.float32)

    sk_name = None
    if p.get("bake_shape_key", True):
        if obj.data.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        if hasattr(context, "track_id") and obj.data.shape_keys is not None:
            context.track_id(obj.data.shape_keys)
        sk_name = "Angelo_FleshDynamic"
        sk = obj.data.shape_keys.key_blocks.get(sk_name) or obj.shape_key_add(name=sk_name, from_mix=False)
        sk.data.foreach_set("co", final_co.ravel())
        sk.value = 1.0
    else:
        mesh_buffers.write_positions(obj.data, final_co.ravel())
    obj.data.update()
    _update_stage(context)
    return _readback(obj, operation, flesh_dynamic={
        "tissue_preset": p["tissue_preset"],
        "frames_simulated": frames,
        "max_lag_mm": round(max_lag_m * 1000.0, 3),
        "max_slide_mm": round(max_slide_m * 1000.0, 3),
        "collider_contacts": contacts,
        "shape_key": sk_name,
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    })


from .time_editor_ops import apply_time_editor_clips, execute_time_editor_live  # noqa: F401
