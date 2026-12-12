# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional toe detail on freshly skinned Rigify feet. No handlers at playback.

Add the chains after the heat solve. This keeps the shared hinge and its
IK compensation intact and avoids solving weights across adjacent toes.
Only split weight already assigned to that foot's toe bone.
"""

import numpy as np

from . import rig_auto_skin, rig_auto_toes

# Curl and lift in degrees per local hinge. Most of a curl happens beyond
# the ball, while lifting a toe moves mainly its proximal phalanx.
BIG = ((6, 24), (30, 4))
LESSER = ((5, 16), (30, 4), (14, 2))


def key(side, digit="all"):
    return "angelo_toe_%s_%s" % (digit, side)


def joints(side, digit):
    for i, angles in enumerate(BIG if digit == "big" else LESSER, 1):
        yield "DEF-toe_%s.%02d.%s" % (digit, i, side), angles


def _measure(obj, rig):
    """Measure the base mesh in rig space, independently on the two sides."""
    mesh = obj.data
    matrix = np.asarray(rig.matrix_world.inverted() @ obj.matrix_world)
    edges = None
    records = rig_auto_skin._weight_records(mesh)
    fits = {}
    for side in ("L", "R"):
        name = "DEF-toe." + side
        group = obj.vertex_groups.get(name)
        bone = rig.data.bones.get(name)
        if group is None or bone is None:
            continue
        # Do not reuse an artist's group or a bone owned by another rig feature.
        if any(n in obj.vertex_groups or n in rig.data.bones
               for digit in rig_auto_toes.DIGITS for n, _ in joints(side, digit)):
            continue
        if records is not None:
            ids = records["v"][(records["g"] == group.index) & (records["w"] >= 0.5)]
        else:
            ids = np.array([v.index for v in mesh.vertices
                            if any(g.group == group.index and g.weight >= 0.5 for g in v.groups)], dtype=int)
        if not 50 <= len(ids) <= rig_auto_toes.MAX_VERTICES:
            continue
        if edges is None:
            edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
            mesh.edges.foreach_get("vertices", edges.ravel())
        index = np.full(len(mesh.vertices), -1, dtype=np.int32)
        index[ids] = np.arange(len(ids))
        local_edges = index[edges]
        local_edges = local_edges[(local_edges >= 0).all(axis=1)]
        co = np.array([mesh.vertices[int(i)].co for i in ids])
        points = co @ matrix[:3, :3].T + matrix[:3, 3]
        digits = rig_auto_toes.measure(points, local_edges, np.array(bone.head_local), np.array(bone.tail_local),
                                       np.array([0., 0., 1.]), side)
        if digits:
            for digit in digits.values():
                digit.indices = ids[digit.indices]
            fits[side] = digits
    return fits


def _add_bones(context, rig, fits):
    import bpy
    from mathutils import Vector

    rig_auto_skin.select_only(context, rig)
    rig_auto_skin.op("mode", bpy.ops.object.mode_set, mode='EDIT')
    try:
        bones = rig.data.edit_bones
        for side, digits in fits.items():
            for label, digit in digits.items():
                parent = bones["DEF-toe." + side]
                for i, (name, _) in enumerate(joints(side, label)):
                    bone = bones.new(name)
                    bone.head, bone.tail = digit.joints[i], digit.joints[i + 1]
                    bone.parent, bone.use_connect = parent, i > 0
                    bone.align_roll(Vector((0., 0., 1.)))
                    bone.use_deform = True
                    parent = bone
    finally:
        rig_auto_skin.op("mode", bpy.ops.object.mode_set, mode='OBJECT')


def _weights(obj, rig, fits):
    deform = rig_auto_skin.deform_names(rig)
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    for side, digits in fits.items():
        base = obj.vertex_groups["DEF-toe." + side]
        for label, digit in digits.items():
            chain = [base] + [obj.vertex_groups.new(name=n) for n, _ in joints(side, label)]
            for vertex, shares in zip(digit.indices.tolist(), digit.shares):
                mass = base.weight(vertex)
                # Share only the old toe weight. Keep all other influences
                # unchanged and leave the skin within its four-bone budget.
                active = np.flatnonzero(shares > 0.)
                other = sum(g.group in groups and g.group != base.index and g.weight > 0.
                            for g in obj.data.vertices[vertex].groups)
                if len(active) + other > 4:
                    active = np.argsort(-shares, kind="stable")[:max(1, 4 - other)]
                scale = mass / shares[active].sum()
                if 0 not in active:
                    base.remove([vertex])
                for i in active:
                    chain[i].add([vertex], float(scale * shares[i]), 'REPLACE')


def _slider(rig, prop):
    rig[prop] = 0.
    rig.id_properties_ui(prop).update(min=-1., max=1., default=0.,
                                      description="Lift at negative values and curl at positive values")


def _controls(rig, fits):
    from . import rig_auto_limits

    for side, digits in fits.items():
        _slider(rig, key(side))
        for label in digits:
            _slider(rig, key(side, label))
            for name, (curl, lift) in joints(side, label):
                pb = rig.pose.bones[name]
                pb.bone.hide = True
                pb.rotation_mode = 'XYZ'
                pb.lock_rotation = (False, True, True)
                driver = pb.driver_add("rotation_euler", 0).driver
                driver.type = 'SCRIPTED'
                for var, prop in (("group", key(side)), ("digit", key(side, label))):
                    rig_auto_limits.variable(driver, rig, var, '["%s"]' % prop)
                driver.expression = "-(max(0,group+digit)*%d+min(0,group+digit)*%d)*pi/180" % (curl, lift)
                rig_auto_limits._make(rig, pb, ((-curl, lift), None, None))
    rig.update_tag(refresh={'DATA'})


def install(context, obj, rig):
    """Inside the build transaction. Unreadable and shod feet keep the common hinge."""
    fits = _measure(obj, rig)
    if fits:
        _add_bones(context, rig, fits)
        _weights(obj, rig, fits)
        _controls(rig, fits)
        context.view_layer.update()
    return sorted(fits)
