# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic VRM 1.0 SpringBone baker (fixed <= 1/60 s substeps, 1 s preroll, exact bone-local rotations).

Uses ``vrm_spring_solver`` data structures and Verlet + collider equations in parent-before-child
order without wall-clock timing, converting VRM Y-up gravity to Blender Z-up, carrying each spring
bone's rest direction by its animated parent, converting world deltas to exact pose-bone-local
quaternions, and keying ONLY spring bones. Running twice on the same animated armature produces
bit-for-bit identical keyframes.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .vrm_spring_solver import SpringBoneWorld, SpringCollider, SpringJoint, _quat_from_two_vecs, _v_norm


def vrm_yup_to_blender_zup_dir(vec) -> tuple[float, float, float]:
    """Convert VRM Y-up direction ``(x, y, z)`` (where ``-Y`` is gravity down) to Blender Z-up ``(x, -z, y)``."""
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    return (x, -z, y)


def _collect_spring_chain(arm_obj, root_name: str) -> list[str]:
    """Return ``root_name`` and all descendant bones in parent-before-child BFS order."""
    if not root_name or root_name not in arm_obj.data.bones:
        return []
    out: list[str] = []
    queue = [arm_obj.data.bones[root_name]]
    seen = set()
    while queue:
        b = queue.pop(0)
        if b.name in seen:
            continue
        seen.add(b.name)
        out.append(b.name)
        for ch in sorted(b.children, key=lambda c: c.name):
            queue.append(ch)
    return out


def bake_vrm_springs(
    scene,
    arm_obj,
    *,
    frame_start: int | None = None,
    frame_end: int | None = None,
    preroll_s: float = 1.0,
    substep_hz: float = 60.0,
) -> dict[str, Any]:
    """Deterministically simulate and bake all VRM SpringBone chains on ``arm_obj``.

    Keys are written ONLY to spring bones in ``arm_obj``'s active Action. Non-spring bones
    (hips, spine, limbs, head) are never modified.
    """
    import bpy
    from mathutils import Quaternion, Vector
    from .studios._shared.fcurve_io import ensure_channelbag, iter_fcurves

    if arm_obj is None or arm_obj.type != "ARMATURE":
        return {"baked": False, "reason": "not_armature", "spring_bones": 0, "frames": 0}

    import json
    from types import SimpleNamespace

    vrm = getattr(arm_obj.data, "angelo_vrm", None)
    springs_cfg = list(getattr(vrm, "springs", ())) if vrm is not None else []
    colliders_cfg = list(getattr(vrm, "colliders", ())) if vrm is not None else []
    if not springs_cfg:
        raw_js = arm_obj.get("angelo_vrm_springs") or arm_obj.data.get("angelo_vrm_springs")
        if isinstance(raw_js, str) and raw_js.strip().startswith("{"):
            try:
                doc = json.loads(raw_js)
                for ch in doc.get("chains") or ():
                    joints = ch.get("joints") or ()
                    rb = str(ch.get("root_bone") or (joints[0] if joints else "") or "")
                    if rb:
                        springs_cfg.append(SimpleNamespace(
                            root_bone=rb,
                            center_bone=str(ch.get("center_bone") or ""),
                            stiffness=float(ch.get("stiffness", 1.0)),
                            drag_force=float(ch.get("drag_force", ch.get("drag", 0.4))),
                            gravity_power=float(ch.get("gravity_power", 0.0)),
                            gravity_dir=tuple(ch.get("gravity_dir", (0.0, -1.0, 0.0))),
                            hit_radius=float(ch.get("hit_radius", 0.02)),
                            collider_groups=",".join(str(x) for x in (ch.get("collider_groups") or ())),
                        ))
                if not colliders_cfg:
                    for col in doc.get("colliders") or ():
                        if isinstance(col, dict):
                            colliders_cfg.append(SimpleNamespace(
                                shape=str(col.get("shape", "sphere")),
                                radius=float(col.get("radius", 0.08)),
                                group=str(col.get("group", "Head")),
                                bone=str(col.get("bone", "") or ""),
                                offset=tuple(col.get("offset", (0.0, 0.0, 0.0))),
                                tail=tuple(col.get("tail", (0.0, -0.15, 0.0))),
                            ))
            except Exception:
                springs_cfg = []
    if not springs_cfg:
        return {"baked": False, "reason": "no_vrm_springs", "spring_bones": 0, "frames": 0}

    # Collect unique spring bones BEFORE creating/mutating any Action or channelbag!
    ordered_bones: list[str] = []
    bone_cfg: dict[str, Any] = {}
    for item in springs_cfg:
        rb = str(getattr(item, "root_bone", "") or "")
        for bn in _collect_spring_chain(arm_obj, rb):
            if bn not in bone_cfg:
                bone_cfg[bn] = item
                ordered_bones.append(bn)
    if not ordered_bones:
        return {"baked": False, "reason": "no_valid_spring_bones", "spring_bones": 0, "frames": 0}

    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    if frame_start is None or frame_end is None:
        ad = arm_obj.animation_data
        has_keys = bool(ad is not None and ad.action is not None and any(len(fc.keyframe_points) > 0 for fc in iter_fcurves(arm_obj)))
        if has_keys:
            fr_lo, fr_hi = ad.action.frame_range
            f0 = int(round(fr_lo)) if frame_start is None else int(frame_start)
            f1 = int(round(fr_hi)) if frame_end is None else int(frame_end)
        else:
            f0 = int(scene.frame_start) if frame_start is None else int(frame_start)
            f1 = int(scene.frame_end) if frame_end is None else int(frame_end)
    else:
        f0, f1 = int(frame_start), int(frame_end)
    if f1 < f0:
        f1 = f0
    frames = list(range(f0, f1 + 1))
    n_f = len(frames)

    # Ensure active action & channelbag exist
    _act, _slot, bag = ensure_channelbag(arm_obj, action_name=f"{arm_obj.name}_Springs")
    fcurves = bag.fcurves

    # Clear existing spring bone rotation F-curves BEFORE evaluating parent animation so reruns are 100% deterministic!
    for bn in ordered_bones:
        pb = arm_obj.pose.bones.get(bn)
        if pb is not None:
            pb.rotation_mode = "QUATERNION"
            pb.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
        for dp in (
            f'pose.bones["{bn}"].rotation_quaternion',
            f'pose.bones["{bn}"].rotation_euler',
        ):
            for fc in [c for c in fcurves if c.data_path == dp]:
                fcurves.remove(fc)

    # Precompute each spring bone's local rest transform relative to its parent in armature space
    rest_rel_dir: dict[str, np.ndarray] = {}
    rest_len: dict[str, float] = {}
    rest_parent_name: dict[str, str | None] = {}
    rest_bone_q_in_parent: dict[str, Quaternion] = {}
    rest_head_offset_in_parent: dict[str, Vector] = {}
    for bn in ordered_bones:
        b = arm_obj.data.bones[bn]
        rest_len[bn] = max(1e-4, float((b.tail_local - b.head_local).length))
        if b.parent is not None:
            rest_parent_name[bn] = b.parent.name
            p_mat = b.parent.matrix_local
            p_inv = p_mat.inverted()
            rel_mat = p_inv @ b.matrix_local
            d_rel = rel_mat.to_3x3() @ Vector((0.0, 1.0, 0.0))
            d_rel.normalize()
            rest_rel_dir[bn] = np.array((d_rel.x, d_rel.y, d_rel.z), dtype=np.float64)
            rest_bone_q_in_parent[bn] = rel_mat.to_quaternion().normalized()
            rest_head_offset_in_parent[bn] = p_inv @ b.head_local
        else:
            rest_parent_name[bn] = None
            d_rel = b.matrix_local.to_3x3() @ Vector((0.0, 1.0, 0.0))
            d_rel.normalize()
            rest_rel_dir[bn] = np.array((d_rel.x, d_rel.y, d_rel.z), dtype=np.float64)
            rest_bone_q_in_parent[bn] = b.matrix_local.to_quaternion().normalized()
            rest_head_offset_in_parent[bn] = Vector((0.0, 0.0, 0.0))

    # Build fresh deterministic SpringBoneWorld at frame_start
    orig_frame = scene.frame_current
    try:
        scene.frame_set(f0)
        if hasattr(bpy.context, "view_layer") and bpy.context.view_layer is not None:
            bpy.context.view_layer.update()

        world = SpringBoneWorld()
        mw0 = arm_obj.matrix_world
        for bn in ordered_bones:
            item = bone_cfg[bn]
            pb = arm_obj.pose.bones[bn]
            head_w = mw0 @ pb.head
            tail_w = mw0 @ pb.tail
            g_vrm = tuple(getattr(item, "gravity_dir", (0.0, -1.0, 0.0)))
            g_bl = vrm_yup_to_blender_zup_dir(g_vrm)
            cgroups = tuple(g.strip() for g in str(getattr(item, "collider_groups", "") or "").split(",") if g.strip())
            world.add_joint(
                SpringJoint(
                    bn,
                    (head_w.x, head_w.y, head_w.z),
                    (tail_w.x, tail_w.y, tail_w.z),
                    stiffness=float(getattr(item, "stiffness", 1.0)),
                    drag_force=float(getattr(item, "drag_force", getattr(item, "drag", 0.4))),
                    gravity_power=float(getattr(item, "gravity_power", 0.25)),
                    gravity_dir=g_bl,
                    hit_radius=float(getattr(item, "hit_radius", 0.02)),
                    collider_groups=cgroups,
                )
            )

        # Register VRM colliders (from angelo_vrm OR JSON fallback) attached to their host bones
        for col in colliders_cfg:
            world.add_collider(
                SpringCollider(
                    shape=str(getattr(col, "shape", "sphere")),
                    radius=float(getattr(col, "radius", 0.08)),
                    group=str(getattr(col, "group", "Head")),
                    bone=str(getattr(col, "bone", "") or ""),
                    local_offset=tuple(getattr(col, "offset", (0.0, 0.0, 0.0))),
                    local_tail=tuple(getattr(col, "tail", (0.0, -0.15, 0.0))),
                )
            )

        # Per-chain center_bone (each spring chain uses ONLY its own center bone!)
        bone_center: dict[str, str] = {}
        unique_centers: set[str] = set()
        for bn in ordered_bones:
            cb = str(getattr(bone_cfg[bn], "center_bone", "") or "")
            if cb and cb in arm_obj.pose.bones:
                bone_center[bn] = cb
                unique_centers.add(cb)
        last_center_pos: dict[str, np.ndarray] = {}

        joints_by_name = {j.bone_name: j for j in world.joints}

        def _step_and_convert(dt: float):
            """Step all spring joints sequentially parent-before-child so multi-bone chains never spiral or lag."""
            dt_c = float(max(1e-4, min(0.05, dt)))
            mw = arm_obj.matrix_world
            mw_r = mw.to_3x3().normalized()
            mw_scale = float(mw.to_scale().length / math.sqrt(3.0))

            # Update colliders in world space from their host bones once per substep
            for col in world.colliders:
                if col.bone and col.bone in arm_obj.pose.bones:
                    bm = mw @ arm_obj.pose.bones[col.bone].matrix
                    h_v = bm @ Vector(col.local_offset)
                    t_v = bm @ Vector(col.local_tail)
                else:
                    h_v = mw @ Vector(col.local_offset)
                    t_v = mw @ Vector(col.local_tail)
                col.head = np.array((h_v.x, h_v.y, h_v.z), dtype=np.float64)
                col.tail = np.array((t_v.x, t_v.y, t_v.z), dtype=np.float64)

            center_deltas: dict[str, np.ndarray] = {}
            for cb in unique_centers:
                cp_v = mw @ arm_obj.pose.bones[cb].head
                cp = np.array((cp_v.x, cp_v.y, cp_v.z), dtype=np.float64)
                if cb in last_center_pos:
                    center_deltas[cb] = cp - last_center_pos[cb]
                else:
                    center_deltas[cb] = np.zeros(3, dtype=np.float64)
                last_center_pos[cb] = cp

            zero3 = np.zeros(3, dtype=np.float64)
            local_quats: dict[str, Quaternion] = {}
            sim_world_q: dict[str, Quaternion] = {}
            sim_heads: dict[str, np.ndarray] = {}

            # Strict parent-before-child stepping: each child sees parent's freshly stepped head & orientation!
            for bn in ordered_bones:
                p_name = rest_parent_name[bn]
                pb = arm_obj.pose.bones[bn]
                if p_name is not None and p_name in sim_world_q:
                    pq = sim_world_q[p_name]
                    off_w = pq @ (rest_head_offset_in_parent[bn] * mw_scale)
                    h_w = sim_heads[p_name] + np.array((off_w.x, off_w.y, off_w.z), dtype=np.float64)
                elif p_name is not None and p_name in arm_obj.pose.bones:
                    p_pb = arm_obj.pose.bones[p_name]
                    h_v = mw @ pb.head
                    h_w = np.array((h_v.x, h_v.y, h_v.z), dtype=np.float64)
                    pq = (mw_r @ p_pb.matrix.to_3x3()).to_quaternion().normalized()
                else:
                    h_v = mw @ pb.head
                    h_w = np.array((h_v.x, h_v.y, h_v.z), dtype=np.float64)
                    pq = mw_r.to_quaternion().normalized()

                # Parent-carried rest world orientation & rest bone axis
                q0 = (pq @ rest_bone_q_in_parent[bn]).normalized()
                r_vec = pq @ Vector(tuple(rest_rel_dir[bn]))
                r_vec.normalize()
                r_dir = np.array((r_vec.x, r_vec.y, r_vec.z), dtype=np.float64)

                # Step this single SpringJoint via exact Verlet + collider constraint
                j = joints_by_name[bn]
                c_delta = center_deltas.get(bone_center.get(bn, ""), zero3)
                prev_t = j.prev_tail + c_delta
                curr_t = j.curr_tail + c_delta
                next_t = (
                    curr_t
                    + (curr_t - prev_t) * (1.0 - j.drag_force)
                    + r_dir * (j.stiffness * dt_c)
                    + j.gravity_dir * (j.gravity_power * dt_c)
                )
                dir_v, _ = _v_norm(next_t - h_w)
                next_t = h_w + dir_v * j.length
                active_cols = world._active_colliders(j)
                for _ in range(4 if active_cols else 0):
                    moved = False
                    for col in active_cols:
                        pushed = col.resolve(next_t, j.hit_radius)
                        if pushed is not next_t:
                            next_t = pushed
                            moved = True
                    if not moved:
                        break
                    dir_v, _ = _v_norm(next_t - h_w)
                    next_t = h_w + dir_v * j.length
                j.prev_tail = curr_t
                j.curr_tail = next_t

                # World delta from parent-carried rest dir r_dir -> simulated dir_v; convert to pose-bone local
                qw, qx, qy, qz = _quat_from_two_vecs(r_dir, dir_v)
                q_world = Quaternion((qw, qx, qy, qz)).normalized()
                q_local = (q0.conjugated() @ q_world @ q0).normalized()
                local_quats[bn] = q_local
                sim_world_q[bn] = (q_world @ q0).normalized()
                sim_heads[bn] = h_w
            return local_quats

        # 1. Fixed 1/60 s preroll on frame_start pose so chains settle cleanly before frame 0
        sub_dt_preroll = 1.0 / max(30.0, float(substep_hz))
        n_preroll = max(0, int(round(float(preroll_s) * float(substep_hz))))
        for _ in range(n_preroll):
            _step_and_convert(sub_dt_preroll)

        # 2. Simulate every frame with deterministic fixed substeps (<= 1/60 s, e.g. 3 substeps @ 24 fps)
        substeps_per_frame = max(1, int(math.ceil(float(substep_hz) / max(1.0, fps))))
        sub_dt = (1.0 / max(1.0, fps)) / float(substeps_per_frame)
        baked_quats: dict[str, np.ndarray] = {bn: np.zeros((n_f, 4), dtype=np.float64) for bn in ordered_bones}

        for fi, fr in enumerate(frames):
            scene.frame_set(fr)
            last_lq = None
            for _ in range(substeps_per_frame):
                last_lq = _step_and_convert(sub_dt)
            for bn in ordered_bones:
                q = last_lq[bn]
                arr = np.array((q.w, q.x, q.y, q.z), dtype=np.float64)
                # Ensure hemisphere continuity across frames (no sign flips!)
                if fi > 0 and float(np.dot(arr, baked_quats[bn][fi - 1])) < 0.0:
                    arr = -arr
                baked_quats[bn][fi] = arr
    finally:
        scene.frame_set(orig_frame)

    # 3. Write keyframes ONLY on spring bones (vectorized via foreach_set)
    fr_f = np.asarray(frames, dtype=np.float64)
    co_buf = np.empty(2 * n_f, dtype=np.float64)
    co_buf[0::2] = fr_f
    lin_interp = [1] * n_f
    for bn in ordered_bones:
        dp = f'pose.bones["{bn}"].rotation_quaternion'
        arr = baked_quats[bn]
        for ci in range(4):
            fc = fcurves.new(data_path=dp, index=ci)
            fc.keyframe_points.add(n_f)
            co_buf[1::2] = arr[:, ci]
            fc.keyframe_points.foreach_set("co", co_buf)
            try:
                fc.keyframe_points.foreach_set("interpolation", lin_interp)
            except Exception:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
            fc.update()

    return {
        "baked": True,
        "spring_bones": len(ordered_bones),
        "bones": ordered_bones[:16],
        "frames": n_f,
        "substeps_per_frame": substeps_per_frame,
        "preroll_steps": n_preroll,
    }
