# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One keyable grip for each separated hand. Measure its travel once on the newly skinned character.

Scale a common pose, preserving each digit's proportion and keeping master and detail controls
additive. Stop at the last clear sample before new skin intersections. The stored travel is an
editable starting point for this gesture, not collision detection during arbitrary animation.
"""

import math

import numpy as np
from . import mesh_buffers

GRIP = "angelo_grip_"
TRAVEL = "angelo_grip_travel_"
# Knuckle flexion, middle flexion, thumb opposition (degrees). The little side closes
# further than the index. The thumb moves out of the fingers' path as it comes across.
CLOSE = {"f_index": (54, 75, 0), "f_middle": (58, 78, 0), "f_ring": (62, 81, 0),
         "f_pinky": (66, 84, 0), "thumb": (26, 25, 25)}
STEPS = 16
MAX_VERTS = 150000
MAX_FACES = 12000


def _variables(driver, rig, side):
    from .rig_auto_limits import variable
    for key, name in ((GRIP, "grip"), (TRAVEL, "travel")):
        variable(driver, rig, name, '["%s"]' % (key + side))


def wire(rig, stem, side, pair):
    """Blend into Rigify's internal bend chain. Never drive an animator's channels."""
    from .rig_auto_limits import variable
    root = rig.pose.bones.get("MCH-%s.01_drv.%s" % (stem, side))
    if not root:
        return 0
    master = "%s.01_master.%s" % (stem, side)
    copy = next((c for c in root.constraints if c.type == 'COPY_ROTATION' and c.subtarget == master), None)
    if not copy:
        return 0
    base, middle, opposition = CLOSE[stem]
    # One swing about an axis across the bone. Two Euler turns would add a roll,
    # especially on the thumb, which then tilts the next joint's bend plane.
    root.rotation_mode = 'AXIS_ANGLE'
    copy.mix_mode = 'AFTER'
    turn = math.hypot(base, opposition)
    sign = 1 if side == "L" else -1
    root.rotation_axis_angle = (0.0, base / turn, 0.0, sign * opposition / turn)
    driver = root.driver_add("rotation_axis_angle", 0).driver
    driver.type = 'SCRIPTED'
    variable(driver, rig)
    _variables(driver, rig, side)
    driver.expression = "%.9g*grip*travel if active else 0" % math.radians(turn)
    for driver in pair:
        _variables(driver, rig, side)
    return middle


def _faces(obj, side):
    """The base mesh's hand triangles by deform groups only. Do not rely on face sets or names of assets."""
    groups = {g.index for g in obj.vertex_groups if g.name.endswith("." + side) and
              g.name.startswith(("DEF-f_", "DEF-thumb.", "DEF-palm.", "DEF-hand."))}
    mesh = obj.data
    hand = np.fromiter((any(g.group in groups and g.weight > 0.1 for g in v.groups)
                        for v in mesh.vertices), dtype=bool, count=len(mesh.vertices))
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    triangles = triangles[np.all(hand[triangles], axis=1)]
    if not 1 <= len(triangles) <= MAX_FACES:
        return None
    ids, faces = np.unique(triangles, return_inverse=True)
    return ids, faces.reshape(-1, 3).tolist()


def _intersections(points, surface):
    from mathutils.bvhtree import BVHTree
    ids, faces = surface
    tree = BVHTree.FromPolygons(points[ids].tolist(), faces, all_triangles=True)
    return {(i, j) for i, j in tree.overlap(tree) if i < j and set(faces[i]).isdisjoint(faces[j])}


def prepare(obj, sides):
    """The calibration needs stable vertex order through the armature."""
    if not sides or len(obj.data.vertices) > MAX_VERTS or any(
            m.show_viewport and m.type != 'ARMATURE' for m in obj.modifiers):
        return {}
    obj.data.calc_loop_triangles()
    return {side: region for side in sides if (region := _faces(obj, side)) is not None}


def properties(rig, sides):
    for side in sides:
        for key, value, label in ((GRIP, 0.0, "Close this hand"), (TRAVEL, 1.0, "Maximum fraction of a full curl")):
            rig[key + side] = value
            rig.id_properties_ui(key + side).update(min=0.0, max=1.0, default=value, subtype='FACTOR', description=label)


def calibrate(context, obj, rig, surfaces):
    """Both hands share each evaluation. Always restore the open pose before returning."""
    if not surfaces:
        return {}
    active = set(surfaces)
    baseline, stops = {}, {}
    points = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
    try:
        for step in range(STEPS + 1):
            for side in active:
                rig[GRIP + side] = step / STEPS
            rig.update_tag(refresh={'DATA'})
            evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
            if len(evaluated.data.vertices) != len(points):
                break
            mesh_buffers.read_positions(evaluated.data, points.ravel())
            for side in sorted(active):
                hits = _intersections(points, surfaces[side])
                if step == 0:
                    baseline[side] = hits
                elif hits - baseline[side]:
                    stops[side] = (step - 1) / STEPS
                    active.remove(side)
                elif step == STEPS:
                    stops[side] = 1.0
            if not active:
                break
    finally:
        for side in surfaces:
            rig[GRIP + side] = 0.0
            rig[TRAVEL + side] = stops.get(side, 0.0)
        rig.update_tag(refresh={'DATA'})
        context.view_layer.update()
    return stops
