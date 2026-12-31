# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared parent-aware VRM 1.0 SpringBone simulation driver & transactional baker.

Both the live VTuber viewport preview (:class:`vrm_sandbox.VTuberSandbox`) and offline
deterministic animation baking (:func:`bake_vrm_springs`) share :class:`ArmatureSpringDriver`
so collider geometry, gravity direction, center-bone inertia, parent-carried rest axes, and
bone-local quaternion conversion are 100% identical across preview, bake, overlay, and export.
"""

from __future__ import annotations

import json
import math
from types import SimpleNamespace
from typing import Any

import numpy as np

from . import vrm_coords
from .vrm_spring_solver import SpringBoneWorld, SpringCollider, SpringJoint, _quat_from_two_vecs, _v_norm


def vrm_yup_to_blender_zup_dir(g_vrm: tuple[float, float, float]) -> tuple[float, float, float]:
    """Convert canonical VRM 1.0 Y-up gravity vector ``(x, y, z)`` into Blender Z-up ``(x, -z, y)``."""
    return vrm_coords.vrm1_vec_to_blender(g_vrm, facing_plus_y=False)


def _humanoid_bone_set(arm_obj) -> set[str]:
    """Return every humanoid bone name mapped on ``arm_obj`` so SpringBones never overwrite humanoid rigs."""
    try:
        from . import vrm_gather
        return {b for b in vrm_gather._read_user_humanoid(arm_obj).values() if b}
    except Exception:
        return set()


def _collect_spring_chain(arm_obj, root_name: str, humanoid_set: set[str] | None = None) -> list[str]:
    """Return ``root_name`` and non-humanoid descendant bones in parent-before-child BFS order."""
    if not root_name or root_name not in arm_obj.data.bones:
        return []
    hset = humanoid_set if humanoid_set is not None else _humanoid_bone_set(arm_obj)
    if root_name in hset:
        return []
    out: list[str] = []
    queue = [arm_obj.data.bones[root_name]]
    seen = set()
    while queue:
        b = queue.pop(0)
        if b.name in seen or b.name in hset:
            continue
        seen.add(b.name)
        out.append(b.name)
        for ch in sorted(b.children, key=lambda c: c.name):
            if ch.name not in hset:
                queue.append(ch)
    return out


def _read_spring_and_collider_configs(arm_obj):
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
    return springs_cfg, colliders_cfg


def resolve_spring_bones(arm_obj):
    """Resolve ordered non-humanoid spring bones, per-bone config, colliders, and skipped humanoid warnings."""
    springs_cfg, colliders_cfg = _read_spring_and_collider_configs(arm_obj)
    humanoid_set = _humanoid_bone_set(arm_obj)
    ordered_bones: list[str] = []
    bone_cfg: dict[str, Any] = {}
    skipped_humanoid: list[str] = []

    for item in springs_cfg:
        item_joints = list(getattr(item, "joints", ()) or ())
        if item_joints:
            for j in item_joints:
                bn = str(getattr(j, "bone", "") or "")
                if not bn or bn not in arm_obj.data.bones:
                    continue
                if bn in humanoid_set:
                    skipped_humanoid.append(bn)
                    continue
                if bn not in bone_cfg:
                    bone_cfg[bn] = SimpleNamespace(
                        root_bone=bn,
                        center_bone=str(getattr(item, "center_bone", "") or ""),
                        stiffness=float(getattr(j, "stiffness", 1.0)),
                        drag_force=float(getattr(j, "drag_force", 0.4)),
                        gravity_power=float(getattr(j, "gravity_power", 0.1)),
                        gravity_dir=tuple(getattr(j, "gravity_dir", (0.0, -1.0, 0.0))),
                        hit_radius=float(getattr(j, "hit_radius", 0.02)),
                        collider_groups=str(getattr(item, "collider_groups", "") or ""),
                    )
                    ordered_bones.append(bn)
            continue
        rb = str(getattr(item, "root_bone", "") or "")
        if rb in humanoid_set:
            skipped_humanoid.append(rb)
            continue
        for bn in _collect_spring_chain(arm_obj, rb, humanoid_set=humanoid_set):
            if bn not in bone_cfg:
                bone_cfg[bn] = item
                ordered_bones.append(bn)

    # Guarantee strict parent-before-child ordering even if explicit joint arrays were authored out of order.
    bone_set = set(ordered_bones)
    depth_cache: dict[str, int] = {}

    def _depth(bn: str) -> int:
        if bn in depth_cache:
            return depth_cache[bn]
        b = arm_obj.data.bones.get(bn)
        d = 0
        cur = b.parent if b is not None else None
        seen = {bn}
        while cur is not None and cur.name not in seen:
            seen.add(cur.name)
            if cur.name in bone_set:
                d += 1
            cur = cur.parent
        depth_cache[bn] = d
        return d

    ordered_bones.sort(key=_depth)
    return ordered_bones, bone_cfg, colliders_cfg, skipped_humanoid


class ArmatureSpringDriver:
    """Shared parent-before-child SpringBone Verlet driver used by both live sandbox and deterministic baker."""

    def __init__(self, arm_obj):
        from mathutils import Vector

        self.arm_obj = arm_obj
        self.ordered_bones, self.bone_cfg, self.colliders_cfg, self.skipped_humanoid = resolve_spring_bones(arm_obj)
        self.basis_local = vrm_coords.infer_armature_local_basis(arm_obj)
        self.world = SpringBoneWorld()
        self.rest_rel_dir: dict[str, np.ndarray] = {}
        self.rest_parent_name: dict[str, str | None] = {}
        self.rest_bone_q_in_parent: dict[str, Any] = {}
        self.rest_head_offset_in_parent: dict[str, Any] = {}
        self.bone_center: dict[str, str] = {}
        self.unique_centers: set[str] = set()
        self.last_center_pos: dict[str, np.ndarray] = {}
        self.joints_by_name: dict[str, SpringJoint] = {}

        if not self.ordered_bones or arm_obj.pose is None:
            return

        for bn in self.ordered_bones:
            b = arm_obj.data.bones[bn]
            if b.parent is not None:
                self.rest_parent_name[bn] = b.parent.name
                p_mat = b.parent.matrix_local
                p_inv = p_mat.inverted()
                rel_mat = p_inv @ b.matrix_local
                d_rel = rel_mat.to_3x3() @ Vector((0.0, 1.0, 0.0))
                d_rel.normalize()
                self.rest_rel_dir[bn] = np.array((d_rel.x, d_rel.y, d_rel.z), dtype=np.float64)
                self.rest_bone_q_in_parent[bn] = rel_mat.to_quaternion().normalized()
                self.rest_head_offset_in_parent[bn] = p_inv @ b.head_local
            else:
                self.rest_parent_name[bn] = None
                d_rel = b.matrix_local.to_3x3() @ Vector((0.0, 1.0, 0.0))
                d_rel.normalize()
                self.rest_rel_dir[bn] = np.array((d_rel.x, d_rel.y, d_rel.z), dtype=np.float64)
                self.rest_bone_q_in_parent[bn] = b.matrix_local.to_quaternion().normalized()
                self.rest_head_offset_in_parent[bn] = Vector((0.0, 0.0, 0.0))

        # Initialize world joints cleanly from current parent pose + rest offset (immune to stale spring keys).
        mw0 = arm_obj.matrix_world
        mw0_r = mw0.to_3x3().normalized()
        mw0_scale = vrm_coords.armature_mean_world_scale(arm_obj)
        init_heads: dict[str, np.ndarray] = {}
        init_world_q: dict[str, Any] = {}
        for bn in self.ordered_bones:
            item = self.bone_cfg[bn]
            b = arm_obj.data.bones[bn]
            p_name = self.rest_parent_name[bn]
            if p_name is not None and p_name in init_world_q:
                pq = init_world_q[p_name]
                off_w = pq @ (self.rest_head_offset_in_parent[bn] * mw0_scale)
                h_w = init_heads[p_name] + np.array((off_w.x, off_w.y, off_w.z), dtype=np.float64)
            elif p_name is not None and p_name in arm_obj.pose.bones:
                p_pb = arm_obj.pose.bones[p_name]
                pq = (mw0_r @ p_pb.matrix.to_3x3()).to_quaternion().normalized()
                p_h = mw0 @ p_pb.head
                off_w = pq @ (self.rest_head_offset_in_parent[bn] * mw0_scale)
                h_w = np.array((p_h.x + off_w.x, p_h.y + off_w.y, p_h.z + off_w.z), dtype=np.float64)
            else:
                h_v = mw0 @ b.head_local
                h_w = np.array((h_v.x, h_v.y, h_v.z), dtype=np.float64)
                pq = mw0_r.to_quaternion().normalized()

            q0 = (pq @ self.rest_bone_q_in_parent[bn]).normalized()
            r_vec = pq @ Vector(tuple(self.rest_rel_dir[bn]))
            r_vec.normalize()
            bone_len_w = max(1e-4, float((b.tail_local - b.head_local).length) * mw0_scale)
            t_w = h_w + np.array((r_vec.x, r_vec.y, r_vec.z), dtype=np.float64) * bone_len_w
            init_heads[bn] = h_w
            init_world_q[bn] = q0

            g_vrm = tuple(getattr(item, "gravity_dir", (0.0, -1.0, 0.0)))
            g_w = vrm_coords.gravity_world_dir(arm_obj, g_vrm, basis_local=self.basis_local)
            cgroups = vrm_coords.parse_collider_groups(getattr(item, "collider_groups", ""))
            joint = SpringJoint(
                bn, tuple(h_w), tuple(t_w),
                stiffness=float(getattr(item, "stiffness", 1.0)),
                drag_force=float(getattr(item, "drag_force", getattr(item, "drag", 0.4))),
                gravity_power=float(getattr(item, "gravity_power", 0.25)),
                gravity_dir=g_w,
                hit_radius=float(getattr(item, "hit_radius", 0.02)),
                collider_groups=cgroups,
            )
            self.world.add_joint(joint)
            self.joints_by_name[bn] = joint

            cb = str(getattr(item, "center_bone", "") or "")
            if cb and cb in arm_obj.pose.bones:
                self.bone_center[bn] = cb
                self.unique_centers.add(cb)

        for col in self.colliders_cfg:
            self.world.add_collider(
                SpringCollider(
                    shape=str(getattr(col, "shape", "sphere")),
                    radius=float(getattr(col, "radius", 0.08)),
                    group=str(getattr(col, "group", "Head")),
                    bone=str(getattr(col, "bone", "") or ""),
                    local_offset=tuple(getattr(col, "offset", (0.0, 0.0, 0.0))),
                    local_tail=tuple(getattr(col, "tail", (0.0, -0.15, 0.0))),
                )
            )

    def step(self, dt: float) -> dict[str, Any]:
        """Advance all spring joints parent-before-child and return ``{bone_name: Quaternion}`` (pose-bone local)."""
        from mathutils import Quaternion, Vector

        arm_obj = self.arm_obj
        if not self.ordered_bones or arm_obj is None or arm_obj.pose is None:
            return {}
        dt_c = float(max(1e-4, min(0.05, dt)))
        mw = arm_obj.matrix_world
        mw_r = mw.to_3x3().normalized()
        mw_scale = vrm_coords.armature_mean_world_scale(arm_obj)

        # Update colliders in world space via canonical vrm_coords (identical to overlay & export!).
        for col in self.world.colliders:
            h_w, t_w, rad_w = vrm_coords.collider_world_geometry(
                arm_obj, col.bone, col.shape, col.local_offset, col.local_tail, col.radius,
                basis_local=self.basis_local, posed=True,
            )
            col.head = np.array(h_w, dtype=np.float64)
            col.tail = np.array(t_w, dtype=np.float64)
            col.radius = rad_w

        # Recompute gravity world directions in case the armature object itself rotated mid-animation.
        for bn in self.ordered_bones:
            item = self.bone_cfg[bn]
            g_vrm = tuple(getattr(item, "gravity_dir", (0.0, -1.0, 0.0)))
            g_w = vrm_coords.gravity_world_dir(arm_obj, g_vrm, basis_local=self.basis_local)
            self.joints_by_name[bn].gravity_dir = np.array(g_w, dtype=np.float64)

        center_deltas: dict[str, np.ndarray] = {}
        for cb in self.unique_centers:
            cp_pb = arm_obj.pose.bones.get(cb)
            if cp_pb is None:
                continue
            cp_v = mw @ cp_pb.head
            cp = np.array((cp_v.x, cp_v.y, cp_v.z), dtype=np.float64)
            if cb in self.last_center_pos:
                center_deltas[cb] = cp - self.last_center_pos[cb]
            else:
                center_deltas[cb] = np.zeros(3, dtype=np.float64)
            self.last_center_pos[cb] = cp

        zero3 = np.zeros(3, dtype=np.float64)
        local_quats: dict[str, Quaternion] = {}
        sim_world_q: dict[str, Quaternion] = {}
        sim_heads: dict[str, np.ndarray] = {}

        for bn in self.ordered_bones:
            p_name = self.rest_parent_name[bn]
            pb = arm_obj.pose.bones.get(bn)
            if pb is None:
                continue
            if p_name is not None and p_name in sim_world_q:
                pq = sim_world_q[p_name]
                off_w = pq @ (self.rest_head_offset_in_parent[bn] * mw_scale)
                h_w = sim_heads[p_name] + np.array((off_w.x, off_w.y, off_w.z), dtype=np.float64)
            elif p_name is not None and p_name in arm_obj.pose.bones:
                p_pb = arm_obj.pose.bones[p_name]
                pq = (mw_r @ p_pb.matrix.to_3x3()).to_quaternion().normalized()
                p_h = mw @ p_pb.head
                off_w = pq @ (self.rest_head_offset_in_parent[bn] * mw_scale)
                h_w = np.array((p_h.x + off_w.x, p_h.y + off_w.y, p_h.z + off_w.z), dtype=np.float64)
            else:
                h_v = mw @ pb.head
                h_w = np.array((h_v.x, h_v.y, h_v.z), dtype=np.float64)
                pq = mw_r.to_quaternion().normalized()

            q0 = (pq @ self.rest_bone_q_in_parent[bn]).normalized()
            r_vec = pq @ Vector(tuple(self.rest_rel_dir[bn]))
            r_vec.normalize()
            r_dir = np.array((r_vec.x, r_vec.y, r_vec.z), dtype=np.float64)

            j = self.joints_by_name[bn]
            c_delta = center_deltas.get(self.bone_center.get(bn, ""), zero3)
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
            active_cols = self.world._active_colliders(j)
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

            qw, qx, qy, qz = _quat_from_two_vecs(r_dir, dir_v)
            q_world = Quaternion((qw, qx, qy, qz)).normalized()
            q_local = (q0.conjugated() @ q_world @ q0).normalized()
            local_quats[bn] = q_local
            sim_world_q[bn] = (q_world @ q0).normalized()
            sim_heads[bn] = h_w
        return local_quats


def _ensure_bake_channelbag(arm_obj, *, bake_mode="REPLACE_RANGE"):
    """Return ``(action, slot, channelbag)`` for committing baked spring keys."""
    from .studios._shared.fcurve_io import ensure_channelbag

    act, slot, bag = ensure_channelbag(arm_obj, action_name=f"{arm_obj.name}_Springs")
    if str(bake_mode or "REPLACE_RANGE").upper() == "NEW_LAYER":
        layer = next((ly for ly in act.layers if ly.name == "SpringBones"), None)
        if layer is None:
            layer = act.layers.new("SpringBones")
        strip = layer.strips[0] if len(layer.strips) > 0 else layer.strips.new(type="KEYFRAME")
        bag = strip.channelbag(slot, ensure=True)
    return act, slot, bag


def _merge_range_fcurve(fcurves, data_path, index, frames, values):
    """Write ``(frames, values)`` into ``(data_path, index)`` while preserving keys strictly outside ``[f0, f1]``."""
    f0, f1 = float(frames[0]), float(frames[-1])
    existing = next((c for c in fcurves if c.data_path == data_path and c.array_index == index), None)
    kept_before: list[tuple[float, float]] = []
    kept_after: list[tuple[float, float]] = []
    if existing is not None:
        for kp in existing.keyframe_points:
            x, y = float(kp.co[0]), float(kp.co[1])
            if x < f0 - 1e-4:
                kept_before.append((x, y))
            elif x > f1 + 1e-4:
                kept_after.append((x, y))
        fcurves.remove(existing)

    merged = kept_before + [(float(fr), float(val)) for fr, val in zip(frames, values)] + kept_after
    n_tot = len(merged)
    fc = fcurves.new(data_path=data_path, index=index)
    fc.keyframe_points.add(n_tot)
    co_buf = np.empty(2 * n_tot, dtype=np.float64)
    co_buf[0::2] = [p[0] for p in merged]
    co_buf[1::2] = [p[1] for p in merged]
    fc.keyframe_points.foreach_set("co", co_buf)
    lin_interp = [1] * n_tot
    try:
        fc.keyframe_points.foreach_set("interpolation", lin_interp)
    except Exception:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    fc.update()
    return fc


def bake_vrm_springs(
    scene,
    arm_obj,
    *,
    frame_start: int | None = None,
    frame_end: int | None = None,
    preroll_s: float = 1.0,
    substep_hz: float = 60.0,
    bake_mode: str = "REPLACE_RANGE",
) -> dict[str, Any]:
    """Deterministically and transactionally simulate & bake VRM SpringBone chains on ``arm_obj``.

    * Never includes or overwrites humanoid bones (even if a spring root mistakenly targets one).
    * Never deletes F-Curves before simulation succeeds; mid-bake errors leave existing animation untouched.
    * Preserves existing keyframes outside ``[frame_start, frame_end]`` in ``REPLACE_RANGE`` mode, or
      writes into an isolated ``SpringBones`` layered-Action layer in ``NEW_LAYER`` mode.
    """
    import bpy
    from mathutils import Euler, Quaternion
    from .studios._shared.fcurve_io import iter_fcurves

    if arm_obj is None or arm_obj.type != "ARMATURE":
        return {"baked": False, "reason": "not_armature", "spring_bones": 0, "frames": 0}

    ordered_bones, _bone_cfg, _colliders_cfg, skipped_humanoid = resolve_spring_bones(arm_obj)
    if not ordered_bones:
        return {
            "baked": False,
            "reason": "no_valid_spring_bones" if skipped_humanoid else "no_vrm_springs",
            "spring_bones": 0,
            "frames": 0,
            "skipped_humanoid_bones": skipped_humanoid,
        }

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

    # Snapshot existing spring-bone poses & mute states WITHOUT deleting any F-Curves yet!
    saved_poses = {}
    if arm_obj.pose is not None:
        for bn in ordered_bones:
            pb = arm_obj.pose.bones.get(bn)
            if pb is not None:
                saved_poses[bn] = (pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler))

    escaped_paths = {}
    for bn in ordered_bones:
        esc = bpy.utils.escape_identifier(bn)
        escaped_paths[bn] = (
            f'pose.bones["{esc}"].rotation_quaternion',
            f'pose.bones["{esc}"].rotation_euler',
        )
    target_dp_set = {dp for pair in escaped_paths.values() for dp in pair}

    muted_curves = []
    for fc in list(iter_fcurves(arm_obj)):
        if fc.data_path in target_dp_set:
            muted_curves.append((fc, bool(fc.mute)))
            fc.mute = True

    orig_frame = scene.frame_current
    baked_quats: dict[str, np.ndarray] = {bn: np.zeros((n_f, 4), dtype=np.float64) for bn in ordered_bones}
    substeps_per_frame = max(1, int(math.ceil(float(substep_hz) / max(1.0, fps))))
    n_preroll = max(0, int(round(float(preroll_s) * float(substep_hz))))
    succeeded = False
    try:
        scene.frame_set(f0)
        if hasattr(bpy.context, "view_layer") and bpy.context.view_layer is not None:
            bpy.context.view_layer.update()

        driver = ArmatureSpringDriver(arm_obj)
        sub_dt_preroll = 1.0 / max(30.0, float(substep_hz))
        for _ in range(n_preroll):
            driver.step(sub_dt_preroll)

        sub_dt = (1.0 / max(1.0, fps)) / float(substeps_per_frame)
        for fi, fr in enumerate(frames):
            scene.frame_set(fr)
            last_lq = None
            for _ in range(substeps_per_frame):
                last_lq = driver.step(sub_dt)
            for bn in ordered_bones:
                q = last_lq[bn]
                arr = np.array((q.w, q.x, q.y, q.z), dtype=np.float64)
                if fi > 0 and float(np.dot(arr, baked_quats[bn][fi - 1])) < 0.0:
                    arr = -arr
                baked_quats[bn][fi] = arr
        succeeded = True
    finally:
        for fc, old_mute in muted_curves:
            try:
                fc.mute = old_mute
            except Exception:
                pass
        if not succeeded and arm_obj.pose is not None:
            for bn, (rmode, rq, re) in saved_poses.items():
                pb = arm_obj.pose.bones.get(bn)
                if pb is not None:
                    pb.rotation_mode = rmode
                    pb.rotation_quaternion = Quaternion(rq)
                    pb.rotation_euler = Euler(re)
        scene.frame_set(orig_frame)

    # Atomic commit ONLY after full simulation succeeds.
    _act, _slot, bag = _ensure_bake_channelbag(arm_obj, bake_mode=bake_mode)
    fcurves = bag.fcurves
    for bn in ordered_bones:
        pb = arm_obj.pose.bones.get(bn)
        if pb is not None:
            pb.rotation_mode = "QUATERNION"
        dp_q, dp_e = escaped_paths[bn]
        arr = baked_quats[bn]
        for ci in range(4):
            _merge_range_fcurve(fcurves, dp_q, ci, frames, arr[:, ci])
        # Remove Euler rotation curves on spring bones ONLY if they have no keys outside [f0, f1].
        if str(bake_mode or "REPLACE_RANGE").upper() != "NEW_LAYER":
            for fc in [c for c in fcurves if c.data_path == dp_e]:
                has_outside = any(kp.co[0] < f0 - 1e-4 or kp.co[0] > f1 + 1e-4 for kp in fc.keyframe_points)
                if not has_outside:
                    fcurves.remove(fc)

    return {
        "baked": True,
        "spring_bones": len(ordered_bones),
        "bones": ordered_bones[:16],
        "frames": n_f,
        "frame_start": f0,
        "frame_end": f1,
        "bake_mode": str(bake_mode or "REPLACE_RANGE").upper(),
        "substeps_per_frame": substeps_per_frame,
        "preroll_steps": n_preroll,
        **({"skipped_humanoid_bones": skipped_humanoid} if skipped_humanoid else {}),
    }
