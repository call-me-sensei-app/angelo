# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a control rig's controls carry each other (motion_control_rig's "Follows"; doc/angelo/ai_motion.rst, "Control
rigs"): found by evaluation, with every control moved at once to check."""

import math

from mathutils import Matrix, Quaternion, Vector

from .motion_control_rig import (POINT_SHARE, RIGID_DEG, STILL_DEG, Unsupported, _Perturb, _rotation, _turn)


def follows_steps(rig, controls, height):
    """(the controls in the order they carry each other, {control: Follow}); checked with every control moved at
    once. A control's parent turns with one earlier control and is carried as a point by one (often the same; a
    Rigify neck's parent takes its turn from the torso and its place from the chest), or stays still."""
    parents = {h: rig.data.bones[h].parent.name for h in controls if rig.data.bones[h].parent}
    probe_ = _Perturb(rig, set(controls) | set(parents.values()))
    yield
    base = probe_.base
    turns, carries = {}, {}   # control -> the bones its move turns / displaces
    for control in controls:
        moved = probe_.move(control, _rotation(Vector((1, 0, 0))))
        yield
        turns[control] = {n for n in moved if n != control and _turn(moved[n], base[n]) > STILL_DEG}
        carries[control] = {n for n in moved if n != control and
                            (moved[n].translation - base[n].translation).length > POINT_SHARE * height}
    moves = {c: turns[c] | carries[c] for c in controls}
    order, left = [], list(controls)
    while left:   # A control comes after every control that moves it.
        ready = [c for c in left if not any(c in moves[o] for o in left if o != c)]
        if not ready:
            raise Unsupported("follow", left)
        order += ready
        left = [c for c in left if c not in ready]
    follows = {}
    for index, control in enumerate(order):
        parent = parents.get(control)
        if parent is None:
            follows[control] = Follow(None, None, base, None)
        elif parent in controls:
            follows[control] = Follow(parent, parent, base, parent)
        else:   # The deepest of each: the others move it too.
            turner = next((o for o in reversed(order[:index]) if parent in turns[o]), None)
            carrier = next((o for o in reversed(order[:index]) if parent in carries[o]), None)
            follows[control] = Follow(turner, carrier, base, parent)
    pbs = {h: rig.pose.bones[h] for h in order}
    kept = {h: pbs[h].matrix_basis.copy() for h in order}
    try:   # Every control moved at once: each parent where its follow says.
        for k, h in enumerate(order):
            pbs[h].matrix_basis = kept[h] @ Matrix.Translation((0.0, 0.002 * k * height, 0.0)) @ Quaternion(
                Vector((1, 0.5 * (k % 3), 0.3)).normalized(), math.radians(9.0 + k)).to_matrix().to_4x4()
        moved = probe_.read()
        yield
    finally:
        for h in order:
            pbs[h].matrix_basis = kept[h]
    for control in order:   # A parent no single control places (a blend of several): read from the rig.
        parent = parents.get(control)
        if parent is None:
            continue
        predicted = follows[control].place(moved)
        if _turn(predicted, moved[parent]) > RIGID_DEG or (
                predicted.translation - moved[parent].translation).length > POINT_SHARE * height:
            index = order.index(control)
            anchor = next((o for o in reversed(order[:index]) if parent in moves[o]), None)
            if anchor is None:
                raise Unsupported("follow", [control])
            follow = follows[control] = Follow(None, None, base, parent, evaluate=True)
            follow.anchor, follow.relation = anchor, base[anchor].inverted() @ base[parent]
    return order, follows


class Follow:
    """Where a control's parent is, from the controls placed before it: its turn from ``turner`` (or kept), its
    place carried by ``carrier`` as a point (or kept); both measured against the probed state ``base``. With
    ``evaluate``, no single control places it (a blend of several: Rigify's neck and shoulders): the transfer places
    it relative to ``anchor`` (the deepest earlier control that moves it) by ``relation``, learned again from the rig
    whenever it evaluates a frame (``motion_control_bake.bake_steps``).
    """

    def __init__(self, turner, carrier, base, parent, evaluate=False):
        self.turner, self.carrier, self.parent, self.evaluate = turner, carrier, parent, evaluate
        self.anchor, self.relation = None, None
        if parent is None:
            self.fixed = Matrix.Identity(4)
            return
        self.fixed = base[parent].copy()
        own = base[parent]
        self.turn = (base[turner].to_3x3().inverted() @ own.to_3x3()) if turner else None
        self.point = (base[carrier].inverted() @ own.translation.to_4d()).to_3d() if carrier else None

    def place(self, placed):
        """The parent's armature-space matrix, given {control: matrix} of the controls placed so far."""
        if self.turner is None and self.carrier is None:
            return self.fixed.copy()
        rotation = (placed[self.turner].to_3x3() @ self.turn) if self.turner else self.fixed.to_3x3()
        where = (placed[self.carrier] @ self.point.to_4d()).to_3d() if self.carrier else self.fixed.translation
        out = rotation.to_4x4()
        out.translation = where
        return out


def dynamic_follows(plan, evaluated):
    """({control: anchor}, {control: relation}) for every control in ``plan.order`` whose parent is blended
    (``follow.evaluate``) or depends on an animated bone outside ``plan.order`` (e.g. a keyed Rigify ``torso``
    playing beneath an In-between bake)."""
    import re
    from .motion_control_rig import _closure
    anchors, relations = {}, {}
    for c, f in plan.follows.items():
        if f.evaluate:
            anchors[c], relations[c] = f.anchor, f.relation
    rig = plan.rig
    ad = getattr(rig, "animation_data", None)
    action = ad.action if ad is not None else None
    slot = ad.action_slot if ad is not None else None
    if action is None or slot is None:
        return anchors, relations
    order_set = set(plan.order)
    bone_re = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')
    external = set()
    for layer in getattr(action, "layers", ()):
        if getattr(layer, "mute", False) or getattr(layer, "influence", 1.0) <= 0.0:
            continue
        for strip in getattr(layer, "strips", ()):
            bag = strip.channelbag(slot) if hasattr(strip, "channelbag") else None
            if bag is None:
                continue
            for fc in bag.fcurves:
                if getattr(fc, "mute", False):
                    continue
                match = bone_re.match(fc.data_path)
                if match:
                    bname = match.group(1).replace('\\"', '"').replace('\\\\', '\\')
                    if bname not in order_set and bname in rig.pose.bones:
                        external.add(bname)
    if not external:
        return anchors, relations
    planes = set(plan.chains.values())
    for idx, c in enumerate(plan.order):
        if c in relations:
            continue
        follow = plan.follows[c]
        parent = follow.parent
        if parent is None or parent not in evaluated.pose.bones:
            continue
        deps = {parent} | {n for n, _ in _closure(evaluated, parent)[0]}
        if not (deps & external):
            continue
        earlier = set(plan.order[:idx]) - planes
        anchor = next((a for a in (follow.carrier, follow.turner, plan.travel) if a in earlier), None)
        if anchor is None:
            continue
        anchors[c] = anchor
        relations[c] = evaluated.pose.bones[anchor].matrix.inverted() @ evaluated.pose.bones[parent].matrix
    return anchors, relations
