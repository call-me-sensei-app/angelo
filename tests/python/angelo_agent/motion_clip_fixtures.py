# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic motion clips by forward kinematics, for the generated-motion tests (test_native_motion_clip,
test_blender_motion_clip): a humanoid of any up axis, facing and unit that walks with swinging legs and a turning
spine, written exactly as a motion model's clip is (world positions and rotations from rest). Pure numpy."""

import math

import numpy as np

from angelo_agent import motion_clip as C


def _rot(axis, angle):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    x, y, z = axis
    c, s, t = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    return np.array([[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
                     [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
                     [t * x * z - s * y, t * y * z + s * x, t * z * z + c]])


def skeleton(up="Y", forward="+Z", scale=1.0, arms=True, neck_joints=1):
    """A 1.66 m humanoid (names, parents, offsets in the clip's frame and units: ``scale`` units per meter) facing
    ``forward`` with ``up``; its left is up x forward (+X when it faces +Z with Y up)."""
    up_v = np.eye(3)["XYZ".index(up)]
    f_index, f_sign = C._AXES[forward]
    fwd = np.eye(3)[f_index] * f_sign
    left = np.cross(up_v, fwd)
    names, parents, offsets = [], [], []

    def add(name, parent, u=0.0, f=0.0, l=0.0):
        names.append(name)
        parents.append(names.index(parent) if parent else -1)
        offsets.append(scale * (u * up_v + f * fwd + l * left))

    add("pelvis", None, u=0.95)
    add("spine", "pelvis", u=0.2)
    add("chest", "spine", u=0.2)
    last = "chest"
    for i in range(neck_joints):
        add("neck%d" % i, last, u=0.15 / neck_joints)
        last = "neck%d" % i
    add("head", last, u=0.1)
    add("eye_a", "head", u=0.08, f=0.08, l=0.03)
    add("eye_b", "head", u=0.08, f=0.08, l=-0.03)
    for side, sign in (("a", 1.0), ("b", -1.0)):
        if arms:
            add("collar_" + side, "chest", u=0.1, l=0.05 * sign)
            add("upper_" + side, "collar_" + side, l=0.15 * sign)
            add("fore_" + side, "upper_" + side, l=0.28 * sign)
            add("wrist_" + side, "fore_" + side, l=0.26 * sign)
            add("thumb_" + side, "wrist_" + side, f=0.05, l=0.03 * sign)
            add("finger_" + side, "wrist_" + side, l=0.09 * sign)
        add("thigh_" + side, "pelvis", u=-0.05, l=0.1 * sign)
        add("knee_" + side, "thigh_" + side, u=-0.42)
        add("ankle_" + side, "knee_" + side, u=-0.4)
        add("toe_" + side, "ankle_" + side, u=-0.06, f=0.12)
    return names, parents, np.array(offsets), up_v, fwd


def fk(parents, offsets, local_rots, root_pos):
    """World positions and rotations [T, J, ...] from local rotations [T, J, 3, 3] and root positions [T, 3]."""
    t, j = local_rots.shape[:2]
    pos, rot = np.zeros((t, j, 3)), np.zeros((t, j, 3, 3))
    for i, parent in enumerate(parents):
        if parent < 0:
            rot[:, i] = local_rots[:, i]
            pos[:, i] = root_pos
        else:
            rot[:, i] = np.einsum("tab,tbc->tac", rot[:, parent], local_rots[:, i])
            pos[:, i] = pos[:, parent] + np.einsum("tab,b->ta", rot[:, parent], offsets[i])
    return pos, rot


def walk_clip(up="Y", forward="+Z", scale=1.0, frames=60, speed=1.2, turn=0.0, yaw0=0.0, **layout):
    """A walk of ``frames`` at 30 fps, ``speed`` m/s (or one speed per frame), turning ``turn`` radians per second to
    its left from a heading ``yaw0`` radians left of ``forward``: (header, arrays) as ``motion_clip.from_data`` takes
    them (format and version added by the caller)."""
    names, parents, offsets, up_v, fwd = skeleton(up, forward, scale, **layout)
    local = np.tile(np.eye(3), (frames, len(names), 1, 1))
    time = np.arange(frames) / 30.0
    left = np.cross(up_v, fwd)
    for i, name in enumerate(names):
        if name.startswith("thigh_"):
            sign = 1.0 if name.endswith("a") else -1.0
            for k, a in enumerate(time):
                local[k, i] = _rot(left, 0.5 * sign * math.sin(2 * math.pi * a))
        if name == "spine":
            for k, a in enumerate(time):
                local[k, i] = _rot(up_v, 0.1 * math.sin(2 * math.pi * a))
    yaw = yaw0 + turn * time
    for k, a in enumerate(yaw):
        local[k, 0] = _rot(up_v, a) @ local[k, 0]
    heading = np.array([_rot(up_v, a) @ fwd for a in yaw])
    speeds = np.broadcast_to(np.asarray(speed, dtype=float), (frames,))
    travel = np.concatenate([[np.zeros(3)], np.cumsum(heading[:-1] * speeds[:-1, None] / 30.0, axis=0)])
    root = scale * (travel + 0.95 * up_v)
    pos, rot = fk(parents, offsets, local, root)
    header = {"joints": names, "parents": parents, "fps": 30, "up": up, "forward": forward, "units_per_meter": scale}
    return header, {"positions": pos.astype(np.float32), "rotations": rot.astype(np.float32)}


def _rot_vec(v):
    angle = float(np.linalg.norm(v))
    if angle < 1e-12:
        return np.eye(3)
    return _rot(np.asarray(v, dtype=float) / angle, angle)


def real_walk():
    """A real walk with its foot contact labels (motion_walk_fixture.json: 3.5 s that Kimodo made for Angelo's tests,
    cut to the 30 SOMA joints and stored as rest offsets, the root's track and each joint's rotation from its parent
    as an axis-angle), as (header, arrays) for ``motion_clip.from_data``. Feet planted as people's are, unlike the
    synthetic walks above, so foot checks on motion made from it measure the motion, not the fixture."""
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parent / "motion_walk_fixture.json").read_text(encoding="utf-8"))
    parents = data["parents"]
    local = np.array([[_rot_vec(v) for v in frame] for frame in data["local_axis_angle"]])
    pos, rot = fk(parents, np.array(data["offsets"]), local, np.array(data["root"]))
    bits = np.array(data["contact_bits"])
    contacts = np.stack([(bits >> i) & 1 for i in range(len(data["contacts"]))], axis=1).astype(bool)
    header = {"joints": data["joints"], "parents": parents, "fps": data["fps"], "up": data["up"],
              "forward": data["forward"], "units_per_meter": 1, "contacts": data["contacts"],
              "format": C.FORMAT, "version": C.VERSION, "source": data["source"]}
    return header, {"positions": pos.astype(np.float32), "rotations": rot.astype(np.float32), "contacts": contacts}
