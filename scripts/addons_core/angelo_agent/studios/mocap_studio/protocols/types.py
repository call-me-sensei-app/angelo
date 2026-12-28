# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canonical MoCap data structures (``PoseFrame``, ``Clip``) and exact basis-matrix conversion.

Stdlib-only (no ``bpy`` or ``numpy`` required for protocol decoders).

Exact coordinate-frame conversion from any orthogonal source basis ``C`` (mapping source vectors to
Blender right-handed Z-up) and metric scale ``s``:

    p' = s * (C @ p)
    w' = w
    v' = det(C) * (C @ v)

This single algebraic rule handles both proper rotations (``det(C) == +1``) and reflections /
handedness inversions (``det(C) == -1``) without sign-flip bugs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math

# Predefined orthogonal 3x3 basis matrices C mapping source (x, y, z) -> Blender RH Z-up (X right, -Y fwd, +Z up).
BASIS_BLENDER_ZUP = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
)
# Unity / VMC / Rokoko / VRM left-handed Y-up: (x, y, z) -> (x, -z, y), det = +1
BASIS_UNITY_LH_YUP = (
    (1.0, 0.0, 0.0),
    (0.0, 0.0, -1.0),
    (0.0, 1.0, 0.0),
)
# OptiTrack Motive / OpenGL / Mocopi right-handed Y-up: (x, y, z) -> (x, -z, y), det = +1
BASIS_RH_YUP = (
    (1.0, 0.0, 0.0),
    (0.0, 0.0, -1.0),
    (0.0, 1.0, 0.0),
)
# Xsens MVN right-handed Z-up (+X forward, +Y left, +Z up) -> Blender (+X right, +Y back, +Z up): 90 deg around Z
BASIS_XSENS_ZUP = (
    (0.0, -1.0, 0.0),
    (1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0),
)
# Direct X-flipped LH Y-up (e.g. mirrored tracking streams): (-x, -z, y), det = -1
BASIS_MIRRORED_LH_YUP = (
    (-1.0, 0.0, 0.0),
    (0.0, 0.0, -1.0),
    (0.0, 1.0, 0.0),
)


def mat3_det(c):
    """Determinant of a 3x3 matrix ``c`` (sequence of 3 rows of 3 floats)."""
    return (
        c[0][0] * (c[1][1] * c[2][2] - c[1][2] * c[2][1])
        - c[0][1] * (c[1][0] * c[2][2] - c[1][2] * c[2][0])
        + c[0][2] * (c[1][0] * c[2][1] - c[1][1] * c[2][0])
    )


def mat3_mul_vec(c, v):
    """Multiply 3x3 matrix ``c`` by 3-vector ``v``."""
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return (
        c[0][0] * x + c[0][1] * y + c[0][2] * z,
        c[1][0] * x + c[1][1] * y + c[1][2] * z,
        c[2][0] * x + c[2][1] * y + c[2][2] * z,
    )


def convert_point_to_blender(pos, basis=BASIS_BLENDER_ZUP, scale=1.0):
    """Convert a 3D point from source basis to Blender RH Z-up metres: ``p' = s * (C @ p)``."""
    px, py, pz = mat3_mul_vec(basis, pos)
    s = float(scale)
    if not (math.isfinite(px) and math.isfinite(py) and math.isfinite(pz) and math.isfinite(s)):
        return None
    return (px * s, py * s, pz * s)


def convert_quat_to_blender(quat_wxyz, basis=BASIS_BLENDER_ZUP):
    """Convert unit quaternion ``(w, x, y, z)`` from source basis to Blender RH Z-up: ``w'=w, v'=det(C)*(C@v)``."""
    w, x, y, z = float(quat_wxyz[0]), float(quat_wxyz[1]), float(quat_wxyz[2]), float(quat_wxyz[3])
    if not (math.isfinite(w) and math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    det = mat3_det(basis)
    sgn = -1.0 if det < 0.0 else 1.0
    vx, vy, vz = mat3_mul_vec(basis, (x, y, z))
    nx, ny, nz = sgn * vx, sgn * vy, sgn * vz
    norm = math.sqrt(w * w + nx * nx + ny * ny + nz * nz)
    if norm < 1e-8:
        return None
    inv = 1.0 / norm
    return (w * inv, nx * inv, ny * inv, nz * inv)


@dataclass
class JointTransform:
    """Single joint sample in source or canonical space."""

    quat_wxyz: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0)
    pos: tuple[float, float, float] | None = None
    conf: float = 1.0


@dataclass
class PoseFrame:
    """Normalized frame emitted by every MoCap protocol decoder (stdlib-only)."""

    t_ns: int
    source: str
    basis: tuple[tuple[float, float, float], ...] = BASIS_BLENDER_ZUP
    scale: float = 1.0
    space: str = "world"  # "world" | "local"
    actor_id: str = "actor_0"
    joints: dict[str, JointTransform] = field(default_factory=dict)
    face: dict[str, float] = field(default_factory=dict)
    props: dict[str, JointTransform] = field(default_factory=dict)
    markers: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    trackers: dict[str, JointTransform] = field(default_factory=dict)
    frame_index: int | None = None
    conf: float = 1.0

    def to_blender_space(self) -> "PoseFrame":
        """Return a new ``PoseFrame`` converted to Blender RH Z-up metres."""
        if self.basis == BASIS_BLENDER_ZUP and abs(self.scale - 1.0) < 1e-12:
            return self
        joints_b = {}
        for role, jt in self.joints.items():
            q_b = convert_quat_to_blender(jt.quat_wxyz, self.basis) or (1.0, 0.0, 0.0, 0.0)
            p_b = convert_point_to_blender(jt.pos, self.basis, self.scale) if jt.pos is not None else None
            joints_b[role] = JointTransform(quat_wxyz=q_b, pos=p_b, conf=jt.conf)
        props_b = {}
        for pname, jt in self.props.items():
            q_b = convert_quat_to_blender(jt.quat_wxyz, self.basis) or (1.0, 0.0, 0.0, 0.0)
            p_b = convert_point_to_blender(jt.pos, self.basis, self.scale) if jt.pos is not None else None
            props_b[pname] = JointTransform(quat_wxyz=q_b, pos=p_b, conf=jt.conf)
        trackers_b = {}
        for tname, jt in self.trackers.items():
            q_b = convert_quat_to_blender(jt.quat_wxyz, self.basis) or (1.0, 0.0, 0.0, 0.0)
            p_b = convert_point_to_blender(jt.pos, self.basis, self.scale) if jt.pos is not None else None
            trackers_b[tname] = JointTransform(quat_wxyz=q_b, pos=p_b, conf=jt.conf)
        markers_b = {}
        for mname, pt in self.markers.items():
            p_b = convert_point_to_blender(pt, self.basis, self.scale)
            if p_b is not None:
                markers_b[mname] = p_b
        return PoseFrame(
            t_ns=self.t_ns,
            source=self.source,
            basis=BASIS_BLENDER_ZUP,
            scale=1.0,
            space=self.space,
            actor_id=self.actor_id,
            joints=joints_b,
            face=dict(self.face),
            props=props_b,
            markers=markers_b,
            trackers=trackers_b,
            frame_index=self.frame_index,
            conf=self.conf,
        )
