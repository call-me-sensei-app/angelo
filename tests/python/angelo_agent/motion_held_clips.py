# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edited motions for the control-rig suite (test_blender_motion_control_rig; 2.2.0 break-it v5 S2): the real walk
(motion_walk_fixture.json) edited so the body bends between frames differently from a cut (the walk joined to itself,
``cut_walk``). The every-frame measurement (motion_control_bake) was developed on the cut AND these four (they were
in the lane's runs while the bake was tuned, 2026-11-27), so they are development cases:

* ``spread_bend``: from the middle on, every spine and neck joint bent a little further at once, each under 2 degrees
  (a clip edit spread over the torso).
* ``ramp_bow``: a bow that starts slowly and speeds up (1, 2, 3, 4.5, 6 degrees a frame per joint), then holds.
* ``beat_sway``: the chest and neck swaying with a period of exactly 8 frames of the scene (at ``scene_fps``).
* ``blended_twice``: the walk, then the walk again from where it ends, cross-faded over 12 frames, at 60 fps: over
  300 frames of the scene (a long clip measured on every frame).

Held out (written 2026-11-30 before the bake ran on the v6 tree, never tuned on; each a different kind of change
from the above, which all bend the spine about its sideways axis):

* ``slow_arm_pop``: the walk played 4x slower (rotations interpolated along the shortest turn, the root linearly), so
  over 300 frames at 30 fps, with one frame (an odd one, off any regular sampling) where both arms' shoulder, upper
  arm, forearm and hand are each bent 1.5 degrees about their own Z axis and back the next: a one-frame glitch in the
  limbs only.
* ``jitter``: every joint turned by a seeded random 1.2 degrees about a random axis on every frame (capture noise),
  so what was learned on one frame never holds exactly on the next.
* ``twist_turn``: the hips turning steadily to 90 degrees over the clip (the travel turned with them) while the chest
  and neck twist back up to 10 degrees about their own long axis (Y): a twist, not a bend.
"""

import json
from pathlib import Path

import numpy as np

from motion_clip_fixtures import C, _rot, _rot_vec, fk

SPINE = ("Spine1", "Spine2", "Chest", "Neck1", "Neck2")


def _walk():
    data = json.loads((Path(__file__).resolve().parent / "motion_walk_fixture.json").read_text(encoding="utf-8"))
    local = np.array([[_rot_vec(v) for v in frame] for frame in data["local_axis_angle"]])
    bits = np.array(data["contact_bits"])
    contacts = np.stack([(bits >> i) & 1 for i in range(len(data["contacts"]))], axis=1).astype(bool)
    return data, local, np.array(data["root"], dtype=float), contacts


def _clip(data, local, root, contacts, fps=None):
    from angelo_agent import motion_clip
    pos, rot = fk(data["parents"], np.array(data["offsets"]), local, root)
    header = {"joints": data["joints"], "parents": data["parents"], "fps": fps or data["fps"], "up": data["up"],
              "forward": data["forward"], "units_per_meter": 1, "contacts": data["contacts"],
              "format": C.FORMAT, "version": C.VERSION, "source": data["source"]}
    return motion_clip.from_data(header, {"positions": pos.astype(np.float32), "rotations": rot.astype(np.float32),
                                          "contacts": contacts})


def _bend(local, data, frame, joints, degrees):
    """Each of ``joints`` at ``frame`` bent forward (about its local X axis) by ``degrees`` more."""
    for name in joints:
        j = data["joints"].index(name)
        local[frame, j] = local[frame, j] @ _rot((1.0, 0.0, 0.0), np.radians(degrees))


def spread_bend(degrees=1.8):
    data, local, root, contacts = _walk()
    for t in range(len(local) // 2, len(local)):
        _bend(local, data, t, SPINE, degrees)
    return _clip(data, local, root, contacts)


def ramp_bow(steps=(1.0, 2.0, 3.0, 4.5, 6.0)):
    data, local, root, contacts = _walk()
    start, total = len(local) // 3, 0.0
    for t in range(start, len(local)):
        if t - start < len(steps):
            total += steps[t - start]
        _bend(local, data, t, ("Spine2", "Chest", "Neck1"), total)
    return _clip(data, local, root, contacts)


def beat_sway(scene_fps=24, period=8, degrees=6.0):
    """The clip plays at the scene's rate (its frames are the scene's), so the sway repeats every ``period`` frames."""
    data, local, root, contacts = _walk()
    for t in range(len(local)):
        _bend(local, data, t, ("Chest", "Neck1"), degrees * np.sin(2.0 * np.pi * t / period))
    return _clip(data, local, root, contacts, fps=scene_fps)


def blended_twice(fade=12):
    """Two walks cross-faded: the second starts where the first ends (along the ground), its first ``fade`` frames
    blended from the first's last pose (rotations by normalized linear blend, positions linearly)."""
    data, local, root, contacts = _walk()
    step = root[-1] - root[0]
    step[1] = 0.0   # Y is up in the fixture: along the ground only.
    second_local, second_root = local.copy(), root + step
    for k in range(fade):
        w = (k + 1) / (fade + 1)
        for j in range(local.shape[1]):
            m = (1 - w) * local[-1, j] + w * local[k, j]
            u, _, vt = np.linalg.svd(m)   # Back to the nearest rotation.
            second_local[k, j] = u @ vt
        second_root[k] = (1 - w) * root[-1] + w * second_root[k]
    return _clip(data, np.concatenate([local, second_local]), np.concatenate([root, second_root]),
                 np.concatenate([contacts, contacts]))



def _log(m):
    """A rotation matrix's axis-angle vector."""
    angle = float(np.arccos(np.clip((np.trace(m) - 1.0) / 2.0, -1.0, 1.0)))
    if angle < 1e-9:
        return np.zeros(3)
    axis = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]]) / (2.0 * np.sin(angle))
    return axis * angle


def _between(a, b, w):
    """The rotation ``w`` of the way from ``a`` to ``b`` along the shortest turn."""
    return a @ _rot_vec(_log(a.T @ b) * w)


def slow_arm_pop(factor=4, pop_degrees=1.5, scene_fps=30):
    data, local, root, contacts = _walk()
    n = len(local)
    count = (n - 1) * factor + 1
    slow_local = np.empty((count,) + local.shape[1:])
    slow_root = np.empty((count, 3))
    for k in range(count):
        i, w = divmod(k, factor)
        w = w / factor
        j = min(i + 1, n - 1)
        for b in range(local.shape[1]):
            slow_local[k, b] = _between(local[i, b], local[j, b], w)
        slow_root[k] = (1 - w) * root[i] + w * root[j]
    slow_contacts = np.repeat(contacts, factor, axis=0)[:count]
    pop = count // 2 + (1 - (count // 2) % 2)   # An odd frame near the middle.
    for side in ("Left", "Right"):
        for part in ("Shoulder", "Arm", "ForeArm", "Hand"):
            j = data["joints"].index(side + part)
            slow_local[pop, j] = slow_local[pop, j] @ _rot((0.0, 0.0, 1.0), np.radians(pop_degrees))
    return _clip(data, slow_local, slow_root, slow_contacts, fps=scene_fps)


def jitter(degrees=1.2, seed=7):
    data, local, root, contacts = _walk()
    rng = np.random.default_rng(seed)
    for t in range(len(local)):
        for j in range(local.shape[1]):
            axis = rng.normal(size=3)
            local[t, j] = local[t, j] @ _rot(axis, np.radians(degrees))
    return _clip(data, local, root, contacts)


def twist_turn(turn_degrees=90.0, twist_degrees=10.0):
    data, local, root, contacts = _walk()
    n = len(local)
    up = np.array((0.0, 1.0, 0.0))   # Y is up in the fixture.
    start = root[0].copy()
    hips, chest, neck = (data["joints"].index(name) for name in ("Hips", "Chest", "Neck1"))
    for t in range(n):
        w = t / (n - 1)
        yaw = _rot(up, np.radians(turn_degrees * w))
        local[t, hips] = yaw @ local[t, hips]   # The root joint's rotation is in the world: turned about the up axis.
        offset = root[t] - start
        root[t] = start + yaw @ offset
        for j in (chest, neck):
            local[t, j] = local[t, j] @ _rot((0.0, 1.0, 0.0), np.radians(-twist_degrees * w))
    return _clip(data, local, root, contacts)
