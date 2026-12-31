# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy VRM 1.0 SpringBone Verlet physics solver (shared by ``vrm_sandbox``)."""

import math
import numpy as np


def _v_norm(v):
    n = float(math.sqrt(float(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])))
    return (v / n, n) if n > 1e-9 else (np.array([0.0, 0.0, -1.0], dtype=np.float64), 0.0)


def _quat_from_two_vecs(u, v):
    """Shortest-arc unit quaternion ``(w, x, y, z)`` rotating unit vector ``u`` onto ``v``."""
    u_n, _ = _v_norm(u)
    v_n, _ = _v_norm(v)
    dot = float(np.clip(np.dot(u_n, v_n), -1.0, 1.0))
    if dot > 0.999999:
        return (1.0, 0.0, 0.0, 0.0)
    if dot < -0.999999:
        ortho = np.cross(np.array([1.0, 0.0, 0.0]), u_n)
        if np.linalg.norm(ortho) < 1e-4:
            ortho = np.cross(np.array([0.0, 1.0, 0.0]), u_n)
        ortho, _ = _v_norm(ortho)
        return (0.0, float(ortho[0]), float(ortho[1]), float(ortho[2]))
    c = np.cross(u_n, v_n)
    q = np.array([1.0 + dot, c[0], c[1], c[2]], dtype=np.float64)
    q /= np.linalg.norm(q)
    return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))


class SpringCollider:
    """Sphere or capsule collider attached to a bone in world space."""

    __slots__ = ("shape", "head", "tail", "radius", "group", "bone", "local_offset", "local_tail")

    def __init__(self, shape="sphere", head=(0.0, 0.0, 0.0), tail=(0.0, 0.0, 0.0), radius=0.05,
                 group="default", bone="", local_offset=(0.0, 0.0, 0.0), local_tail=(0.0, 0.0, 0.0)):
        self.shape = str(shape).lower()
        self.head = np.array(head, dtype=np.float64)
        self.tail = np.array(tail, dtype=np.float64)
        self.radius = float(max(0.0, radius))
        self.group = str(group)
        self.bone = str(bone or "")
        self.local_offset = tuple(float(x) for x in local_offset[:3])
        self.local_tail = tuple(float(x) for x in local_tail[:3])

    def resolve(self, point, hit_radius):
        """Push ``point`` outside this collider + ``hit_radius`` if intersecting."""
        min_d = self.radius + float(hit_radius)
        if self.shape == "capsule":
            ab = self.tail - self.head
            ab_sq = float(np.dot(ab, ab))
            t = float(np.clip(np.dot(point - self.head, ab) / ab_sq, 0.0, 1.0)) if ab_sq > 1e-12 else 0.0
            closest = self.head + t * ab
        else:
            closest = self.head
        diff = point - closest
        dist = float(np.linalg.norm(diff))
        if dist < min_d:
            n = diff / dist if dist > 1e-9 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
            return closest + n * min_d
        return point


class SpringJoint:
    """Single VRM 1.0 SpringBone joint simulated via Verlet integration."""

    __slots__ = (
        "bone_name", "rest_dir", "length", "stiffness", "drag_force",
        "gravity_power", "gravity_dir", "hit_radius", "collider_groups",
        "prev_tail", "curr_tail", "initialized",
    )

    def __init__(self, bone_name, head, tail, *, stiffness=1.0, drag_force=0.4,
                 gravity_power=0.25, gravity_dir=(0.0, 0.0, -1.0), hit_radius=0.02, collider_groups=None):
        self.bone_name = str(bone_name)
        h = np.asarray(head, dtype=np.float64)
        t = np.asarray(tail, dtype=np.float64)
        rest_d, length = _v_norm(t - h)
        self.rest_dir = rest_d
        self.length = max(1e-4, length)
        self.stiffness = float(max(0.0, stiffness))
        self.drag_force = float(max(0.0, min(1.0, drag_force)))
        self.gravity_power = float(gravity_power)
        g_dir, _ = _v_norm(np.asarray(gravity_dir, dtype=np.float64))
        self.gravity_dir = g_dir
        self.hit_radius = float(max(0.0, hit_radius))
        self.collider_groups = None if collider_groups is None else tuple(str(g) for g in collider_groups)
        self.prev_tail = t.copy()
        self.curr_tail = t.copy()
        self.initialized = True


class SpringBoneWorld:
    """Multi-chain VRM 1.0 SpringBone Verlet physics solver (pure NumPy, >500 FPS)."""

    def __init__(self):
        self.joints = []
        self.colliders = []
        self._by_group = {}
        self._last_center = None

    def add_joint(self, joint):
        self.joints.append(joint)
        return joint

    def add_collider(self, collider):
        self.colliders.append(collider)
        groups = [g.strip() for g in str(collider.group or "").split(",") if g.strip()] or ["default"]
        for grp in groups:
            self._by_group.setdefault(grp, []).append(collider)
        return collider

    def _active_colliders(self, joint):
        if not self.colliders:
            return ()
        if joint.collider_groups is None:
            # Wildcard only when caller explicitly omitted group filtering (legacy standalone solver tests).
            return self.colliders
        if not joint.collider_groups:
            # Per VRMC_springBone 1.0 spec, an empty colliderGroups list collides with NO colliders.
            return ()
        out = []
        seen = set()
        for grp in joint.collider_groups:
            for col in self._by_group.get(grp, ()):
                cid = id(col)
                if cid not in seen:
                    seen.add(cid)
                    out.append(col)
        return out

    def step(self, dt, head_positions, rest_dirs=None, center_pos=None):
        """Advance all SpringBone joints by ``dt`` seconds."""
        dt = float(max(1e-4, min(0.05, dt)))
        center_delta = np.zeros(3, dtype=np.float64)
        if center_pos is not None:
            cp = np.asarray(center_pos, dtype=np.float64)
            if self._last_center is not None:
                center_delta = cp - self._last_center
            self._last_center = cp.copy()

        results = {}
        for j in self.joints:
            h = np.asarray(head_positions.get(j.bone_name, j.curr_tail - j.rest_dir * j.length), dtype=np.float64)
            r_dir = np.asarray(rest_dirs[j.bone_name], dtype=np.float64) if (rest_dirs and j.bone_name in rest_dirs) else j.rest_dir
            r_dir, _ = _v_norm(r_dir)

            prev_t = j.prev_tail + center_delta
            curr_t = j.curr_tail + center_delta
            next_t = curr_t + (curr_t - prev_t) * (1.0 - j.drag_force) + r_dir * (j.stiffness * dt) + j.gravity_dir * (j.gravity_power * dt)

            dir_v, _ = _v_norm(next_t - h)
            next_t = h + dir_v * j.length
            active_cols = self._active_colliders(j)
            for _ in range(4 if active_cols else 0):
                moved = False
                for col in active_cols:
                    pushed = col.resolve(next_t, j.hit_radius)
                    if pushed is not next_t:
                        next_t = pushed
                        moved = True
                if not moved:
                    break
                dir_v, _ = _v_norm(next_t - h)
                next_t = h + dir_v * j.length

            j.prev_tail = curr_t
            j.curr_tail = next_t
            quat = _quat_from_two_vecs(r_dir, dir_v)
            results[j.bone_name] = {"tail": [float(next_t[0]), float(next_t[1]), float(next_t[2])], "quat_wxyz": quat}
        return results
