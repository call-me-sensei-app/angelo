# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An IK limb's plane control, found by evaluation for ``motion_control_rig.probe`` (doc/angelo/ai_motion.rst, "Control
rigs"): the control that, turned about the limb's root-to-end line, keeps both ends where they are and swings the middle
joint (elbow, knee) about that line by the same angle (Rigify without a pole: the limb's IK base control).

The probe works at the pose the rig is in. A limb that is straight there has no plane to see a turn in, so its end
control is first pulled toward the limb's root (``BEND`` of the limb's length) for the probe and put back after.
"""

import math

from mathutils import Matrix, Quaternion

from . import timer_jobs

PLANE_DEG = 15.0    # The probe's turn about the limb's root-to-end axis.
STRAIGHT = 0.05     # A middle joint nearer the limb's line than this share of the limb's length: too straight to probe.
BEND = 0.15         # How far (a share of the limb's length) its end control is pulled toward the root to bend it.


def free_control(rig, name, driven_transform):
    pb = rig.pose.bones[name]
    return pb.custom_shape is not None and not driven_transform(rig, name) and all(
        c.type == 'LIMIT_ROTATION' and getattr(c, "is_twist_posing_limit", False) for c in pb.constraints)


def auto_follow(rig, bone):
    return any(c.enabled and 0.0 < c.influence < 1.0 and getattr(c, "target", None) is rig
               and getattr(c, "subtarget", "") not in ("", bone) for c in rig.pose.bones[bone].constraints)


def plane_control_steps(rig, roles, chain, handles, travel, height):
    """The plane control's name, or None when no control turns the limb's plane (steps, motion_steps)."""
    from .motion_control_rig import POINT_SHARE, _about, _closure, _driven_transform, _evaluate, _Perturb
    upper, lower, end = (roles[r] for r in chain)
    evaluated = _evaluate(rig)
    names = [n for n, _ in _closure(evaluated, upper)[0]
             if free_control(rig, n, _driven_transform) and n not in handles.values() and n != travel]
    end_control = handles.get(chain[2])
    held = None
    if end_control is not None and _straight(evaluated, upper, lower, end):
        pb = rig.pose.bones[end_control]
        held = pb.matrix_basis.copy()
        bones = evaluated.pose.bones
        pull = (bones[upper].matrix.translation - bones[end].matrix.translation) * BEND
        pb.matrix = Matrix.Translation(pull) @ bones[end_control].matrix
    try:
        probe_ = _Perturb(rig, set(names) | {upper, lower, end})
        yield
        base = probe_.base
        root, tip, middle = base[upper].translation, base[end].translation, base[lower].translation
        axis = (tip - root).normalized()
        for name in names:
            local = (base[name].to_3x3().inverted() @ axis).normalized()
            moved = probe_.move(name, Quaternion(local, math.radians(PLANE_DEG)).to_matrix().to_4x4())
            yield
            if max((moved[end].translation - tip).length,
                   (moved[upper].translation - root).length) > POINT_SHARE * height:
                continue   # Both ends stay: it turns the limb about its own line (a torso control moves the root).
            if abs(_about(axis, root, middle, moved[lower].translation) - PLANE_DEG) < 0.2 * PLANE_DEG:
                return name
        return None
    finally:
        if held is not None and not timer_jobs.leaving():   # A load or quit frees the rig: touch nothing then.
            rig.pose.bones[end_control].matrix_basis = held
            _evaluate(rig)


def _straight(evaluated, upper, lower, end):
    bones = evaluated.pose.bones
    root, tip, middle = (bones[n].matrix.translation for n in (upper, end, lower))
    line = tip - root
    if line.length < 1e-9:
        return True
    axis = line.normalized()
    off = (middle - root) - axis * (middle - root).dot(axis)
    return off.length < STRAIGHT * line.length
