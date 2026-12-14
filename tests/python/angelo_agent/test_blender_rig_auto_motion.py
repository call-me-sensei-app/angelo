# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluated movement on actual skinned hands and body rigs made by Rig from Markers."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import traceback

import bpy
import numpy as np
from mathutils import Matrix, Vector

from rig_motion_fixture import OUT, angle, body, local, rotate, skin, update  # noqa: E402
from angelo_agent import rig_auto, rig_auto_fingers, rig_auto_limits, rig_twist_pose  # noqa: E402
from angelo_agent.rig_transfer_studio_weights import FINGER_FSETS  # noqa: E402

REPORT = OUT / "rig-auto-motion.json"
state = {"success": False, "checks": {}, "details": {}}


def check(label, value, detail=None):
    state["checks"][label] = bool(value)
    if detail is not None:
        state["details"][label] = detail


SIDES = ("L", "R")
STEMS = tuple(rig_auto_fingers.CHAINS.values())


def labelled_tips(obj):
    """Independent ground truth. The finder sees geometry only. Face sets label skin on both fixtures."""
    data = obj.data
    labels = data.attributes[".sculpt_face_set"].data
    by_id = {ids[2]: rig_auto_fingers.CHAINS[digit.upper()] for digit, ids in FINGER_FSETS.items()}
    groups = {(stem, side): set() for stem in STEMS for side in SIDES}
    for face in data.polygons:
        stem = by_id.get(labels[face.index].value)
        if stem:
            for i in face.vertices:
                side = "L" if data.vertices[i].co.x > 0 else "R"
                groups[stem, side].add(i)
    return {key: sorted(ids) for key, ids in groups.items()}


def independent(obj, rig, tips, tag):
    bones = rig.pose.bones
    rest = skin(obj)
    ratios, travel, weights = {}, {}, {}
    for (stem, side), ids in tips.items():
        key = stem + "." + side
        groups = {obj.vertex_groups["DEF-%s.%02d.%s" % (stem, i, side)].index for i in range(1, 4)}
        weights[key] = float(np.mean([sum(g.weight for g in obj.data.vertices[v].groups if g.group in groups)
                                     for v in ids]))
        master = bones[stem + ".01_master." + side]
        master.scale.y = 0.8
        rotate(master, 'X', 20)
        update(rig)
        dist = np.linalg.norm(skin(obj) - rest, axis=1)
        moved = {k: float(np.median(dist[vi])) for k, vi in tips.items()}
        own = moved.pop((stem, side))
        span = sum(bones["ORG-%s.%02d.%s" % (stem, i, side)].bone.length for i in range(1, 4))
        travel[key] = round(own / span, 4)
        ratios[key] = round(max(moved.values()) / max(own, 1e-9), 5)
        master.matrix_basis = Matrix.Identity(4)
        update(rig)
    check(tag + "_every_tip_weighted_to_its_digit", min(weights.values()) > 0.9, weights)
    check(tag + "_each_digit_moves_its_own_tip", min(travel.values()) > 0.25, travel)
    check(tag + "_other_tips_stay_still", max(ratios.values()) < 0.04, ratios)
    check(tag + "_restored_after_individual_curls", np.max(np.abs(skin(obj) - rest)) < 1e-5)


def digit_limits(rig, tag):
    bones = rig.pose.bones
    for side in SIDES:
        suffix = "." + side
        detail = bones["f_index.02" + suffix]
        master = bones["f_index.01_master" + suffix]
        master.scale.y = 0.5
        rotate(detail, 'X', 45)
        update(rig)
        pip = "ORG-f_index.02" + suffix
        dip = "ORG-f_index.03" + suffix
        limit = bones[pip].constraints[rig_auto_limits.NAME]
        held = angle(rig, pip)
        check(tag + "_sum_held" + suffix, abs(held - 110) < 0.1, held)
        limit.max_x = math.radians(67)
        update(rig)
        check(tag + "_edited_ceiling" + suffix, abs(angle(rig, pip) - 67) < 0.1, angle(rig, pip))
        limit.enabled = False
        update(rig)
        check(tag + "_joint_bypass" + suffix, abs(angle(rig, pip) - 135) < 0.1, angle(rig, pip))
        limit.enabled = True
        limit.max_x = math.radians(110)
        detail.matrix_basis = Matrix.Identity(4)
        master[rig_auto_limits.FOLLOW] = 0.4
        update(rig)
        check(tag + "_editable_follow" + suffix, abs(angle(rig, dip) - 36) < 0.1, angle(rig, dip))
        master[rig_auto_limits.FOLLOW] = 0.67
        master.scale.y = 0.05
        update(rig)
        check(tag + "_master_overtravel" + suffix, abs(angle(rig, pip) - 110) < 0.1 and
              abs(angle(rig, dip) - 73.7) < 0.1, [angle(rig, pip), angle(rig, dip)])
        master.scale.y = 1.0
        for axis, amount, ix in (('X', -60, 0), ('Z', 65, 2), ('Y', -70, 1)):
            rotate(detail, axis, amount)
            update(rig)
            check(tag + "_hinge_blocks_" + axis + suffix, abs(angle(rig, pip, ix)) < 0.1, angle(rig, pip, ix))
        rig[rig_auto_limits.SWITCH] = False
        update(rig)
        check(tag + "_all_off" + suffix, abs(angle(rig, pip, 1) + 70) < 0.1 and
              all(c.influence < 0.001 for _, c in rig_twist_pose.owned(rig)), angle(rig, pip, 1))
        detail.matrix_basis = Matrix.Identity(4)
        master.scale.y = 0.60
        update(rig)
        check(tag + "_uncoupled_rigify" + suffix, abs(angle(rig, dip) - 72) < 0.1, angle(rig, dip))
        master.scale.y = 1.0
        rig[rig_auto_limits.SWITCH] = True
        thumb = bones["thumb.01_master" + suffix]
        rotate(thumb, 'X', 95)
        update(rig)
        value = angle(rig, "ORG-thumb.01" + suffix)
        check(tag + "_thumb_base" + suffix, abs(value - 50) < 0.1, value)
        thumb.matrix_basis = Matrix.Identity(4)
        update(rig)


def body_limits(rig, tag):
    bones = rig.pose.bones
    for side in SIDES:
        suffix = "." + side
        for limb, mid, end, axis in (("upper_arm", "forearm", "hand", "Z"), ("thigh", "shin", "foot", "X")):
            parent = bones[limb + "_parent" + suffix]
            check(tag + "_no_stretch_" + limb + suffix, parent["IK_Stretch"] == 0)
            # Pull an IK target toward its shoulder or hip. A limit on a world-space
            # controller, or an incorrectly oriented hinge, can make a reachable goal miss.
            ik = bones[end + "_ik" + suffix]
            joint = bones["ORG-" + end + suffix]
            start = bones["ORG-" + limb + suffix].head.copy()
            wrist = joint.head.copy()
            goal = wrist.lerp(start, 0.16)
            saved = ik.matrix_basis.copy()
            moved = ik.matrix.copy()
            moved.translation += goal - wrist
            ik.matrix = moved
            update(rig)
            error = (joint.head - goal).length / (wrist - start).length
            check(tag + "_ik_reach_" + end + suffix, error < 0.015, error)
            ik.matrix_basis = saved
            update(rig)
            for mode in ("ik", "fk"):
                parent["IK_FK"] = float(mode == "fk")
                update(rig)
                ctrl = bones[end + "_" + mode + suffix]
                name = "ORG-" + end + suffix
                rest = bones[name].head.copy()
                # Ask for a known orientation relative to the solved limb, irrespective of target roll.
                posed = rig.convert_space(pose_bone=bones[name], matrix=Matrix.Rotation(math.radians(120), 4, axis),
                                           from_space='LOCAL', to_space='POSE')
                basis = ctrl.matrix.copy()
                ctrl.matrix = posed @ bones[name].matrix.inverted() @ basis
                update(rig)
                value = angle(rig, name, 2 if axis == "Z" else 0)
                target = 80 if end == "hand" else 55
                check(tag + "_" + mode + "_" + end + suffix, abs(value - target) < 0.2 and
                      (bones[name].head - rest).length < 0.001, [value, (bones[name].head - rest).length])
                ctrl.matrix_basis = Matrix.Identity(4)
                update(rig)
                # Axial turn must follow the stored range on both sides of the IK/FK switch.
                posed = rig.convert_space(pose_bone=bones[name], matrix=Matrix.Rotation(math.radians(155), 4, 'Y'),
                                           from_space='LOCAL', to_space='POSE')
                ctrl.matrix = posed @ bones[name].matrix.inverted() @ ctrl.matrix
                update(rig)
                actual = math.degrees(local(rig, name).to_quaternion().to_swing_twist('Y')[1])
                upper = math.degrees(bones["DEF-" + end + suffix]["angelo_twist_max"])
                check(tag + "_twist_" + mode + end + suffix, abs(actual - upper) < 0.2, [actual, upper])
                ctrl.matrix_basis = Matrix.Identity(4)
                update(rig)
            hinge = "ORG-" + mid + suffix
            ctrl = bones[mid + "_fk" + suffix]
            for amt in (-55, 165):
                rotate(ctrl, "X", amt)
                update(rig)
                a = bones[hinge].parent.vector.angle(bones[hinge].vector)
                expected = (150 if mid == "forearm" else 145) if amt > 0 else 0
                check(tag + "_hinge_" + mid + str(amt) + suffix,
                      abs(math.degrees(a) - expected) < 0.25, math.degrees(a))
            ctrl.matrix_basis = Matrix.Identity(4)
            parent["IK_FK"] = 0.0
            update(rig)
    for name in ("hips", "chest", "neck", "head", "spine_fk.002", "shoulder.R"):
        ctrl = bones[name]
        rotate(ctrl, 'X', 90)
        update(rig)
        cap = ctrl.constraints[rig_auto_limits.NAME].max_x
        check(tag + "_upper_body_" + name, abs(angle(rig, name) - math.degrees(cap)) < 0.1, angle(rig, name))
        ctrl.matrix_basis = Matrix.Identity(4)
        update(rig)


def hand_surface(obj):
    """Label triangles independently from bone weights. The hand fixtures share face-set semantics."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    labels = mesh.attributes[".sculpt_face_set"].data
    digits = {fid: digit for digit, sets in FINGER_FSETS.items() for fid in sets}
    digits[273] = "palm"
    faces, roles = [], []
    for tri in mesh.loop_triangles:
        role = digits.get(labels[tri.polygon_index].value)
        if role:
            faces.append(tuple(tri.vertices))
            roles.append(role)
    return faces, roles


def crossings(points, surface):
    """Intersecting triangle pairs between digits or a digit and the palm, excluding shared edges or vertices."""
    from mathutils.bvhtree import BVHTree
    faces, roles = surface
    tree = BVHTree.FromPolygons(points.tolist(), faces, all_triangles=True)
    contacts = {}
    for a, b in tree.overlap(tree):
        if a < b and roles[a] != roles[b] and set(faces[a]).isdisjoint(faces[b]):
            key = "/".join(sorted((roles[a], roles[b])))
            contacts[key] = contacts.get(key, 0) + 1
    return contacts


def animate(obj, rig, tag):
    """One full open, curl and release, using the two calibrated Grip sliders."""
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 65
    scene.render.fps = 24
    rest = skin(obj)
    for side in SIDES:
        key = "angelo_grip_" + side
        for frame, strength in ((1, 0.0), (29, 1.0), (37, 1.0), (65, 0.0)):
            rig[key] = strength
            rig.keyframe_insert('["%s"]' % key, frame=frame)
    closure, curves, gaps = [], [], {}
    worst = {}
    bones = rig.pose.bones
    surface, contacts = hand_surface(obj), {}
    for frame in range(1, 66):
        scene.frame_set(frame)
        samples = []
        for side in SIDES:
            for stem in STEMS:
                names = ["ORG-%s.%02d.%s" % (stem, j, side) for j in range(1, 4)]
                samples.append(angle(rig, names[1]))
                factor = 1.0 if stem == "thumb" else 0.67
                gap = abs(angle(rig, names[2]) - factor * samples[-1])
                if gap > gaps.get(names[2], -1):
                    gaps[names[2]] = gap
                    worst[names[2]] = (frame, samples[-1], angle(rig, names[2]), gap)
                if frame == 32:
                    # The fingertip must move toward the palm (thumb toward the fingers).
                    first, last = bones[names[0]], bones[names[-1]]
                    toward = first.bone.matrix_local.to_3x3().col[2]
                    closure.append((last.tail - last.bone.tail_local).dot(toward))
        curves.append(samples)
        hits = crossings(skin(obj), surface)
        if hits:
            contacts[frame] = hits
    check(tag + "_no_intersections", not contacts, contacts)
    curves = np.array(curves)
    check(tag + "_smooth_close_and_release", curves[32, 1:5].min() > 20 and curves[32, 6:].min() > 20 and np.diff(curves[:33], axis=0).min() > -0.01
          and np.diff(curves[32:], axis=0).max() < 0.01 and np.max(np.abs(np.diff(curves, axis=0))) < 8)
    check(tag + "_curl_direction", min(closure) > 0.005, closure)
    check(tag + "_tip_coupling_degrees", max(gaps.values()) < 0.1, worst)
    check(tag + "_skin_returns_to_rest", np.max(np.abs(rest - skin(obj))) < 1e-5,
          float(np.max(np.abs(rest - skin(obj)))))
    scene.frame_set(32)


def round_trip(obj, rig, tag):
    path = OUT / (tag + "-hand-motion.blend")
    rig_name, obj_name = rig.name, obj.name
    before = skin(obj)
    pb = rig.pose.bones["ORG-f_ring.02.R"]
    pb.constraints[rig_auto_limits.NAME].max_x = math.radians(100)
    rig.pose.bones["palm.L"].constraints[rig_auto_limits.NAME].min_z = math.radians(-6)
    bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False, copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    rig, obj = bpy.data.objects[rig_name], bpy.data.objects[obj_name]
    bpy.context.scene.frame_set(32)
    pb = rig.pose.bones["ORG-f_ring.02.R"]
    check(tag + "_saved_limits", abs(math.degrees(pb.constraints[rig_auto_limits.NAME].max_x) - 100) < 0.001 and
          rig[rig_auto_limits.SWITCH] and len(rig_twist_pose.owned(rig)) == 17)
    expected = 75 * 0.67 * rig["angelo_grip_travel_L"]
    check(tag + "_saved_motion", np.max(np.abs(before - skin(obj))) < 1e-5 and
          abs(angle(rig, "ORG-f_index.03.L") - expected) < 0.1)
    bpy.context.scene.frame_set(1)
    palm = rig.pose.bones["palm.L"]
    rotate(palm, "Z", -10)
    update(rig)
    check(tag + "_saved_palm_stop", abs(angle(rig, palm.name, 2) + 6) < 0.1 and
          abs(math.degrees(rig.pose.bones["palm.R"].constraints[rig_auto_limits.NAME].max_z) - 15) < 0.001)


def preview(obj, rig, tag):
    """Optional native Workbench review of the same keyed, skinned hand. No pose edits."""
    frames = os.environ.get("ANGELO_QA_HAND_PREVIEW")
    if not frames:
        return
    scene = bpy.context.scene
    others = [o for o in scene.objects if o != obj and o.type == 'MESH' and not o.hide_render]
    for other in others:
        other.hide_render = True
    old_color = tuple(obj.color)
    obj.color = (0.36, 0.59, 0.77, 1) if tag == "male" else (0.90, 0.57, 0.32, 1)
    b = rig.data.bones
    wrist = rig.matrix_world @ b["ORG-hand.L"].head_local
    span = rig.matrix_world @ b["ORG-f_middle.03.L"].tail_local - wrist
    length = span.length
    # Exclude occlusion from the thigh only for these close-ups.
    group = obj.vertex_groups.new(name="Preview")
    keep = {g.index for g in obj.vertex_groups if g.name.startswith(
        ("DEF-forearm.L", "DEF-hand.L", "DEF-palm.", "DEF-f_", "DEF-thumb."))}
    group.add([v.index for v in obj.data.vertices if any(g.group in keep and g.weight > 0 for g in v.groups)],
              1.0, 'REPLACE')
    mask = obj.modifiers.new("Preview", 'MASK')
    mask.vertex_group = group.name
    data = bpy.data.cameras.new("Review")
    data.type = 'ORTHO'
    data.ortho_scale = 1.43 * length
    cam = bpy.data.objects.new("Review", data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    toward = Vector((-0.55, -1, -0.22) if tag == "male" else (1, -0.56, -0.4)).normalized()
    centre = wrist + 0.46 * span + Vector((-0.08, 0, 0)) * length
    cam.location = centre + toward * (3 * length)
    cam.rotation_euler = (-toward).to_track_quat('-Z', 'Y').to_euler()
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 600, 720
    scene.render.image_settings.file_format = 'PNG'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'OBJECT'
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = 'BOTH'
    scene.world.color = (0.022, 0.031, 0.046)
    for frame in (range(1, 66) if frames == "all" else (1, 17, 32)):
        scene.frame_set(frame)
        scene.render.filepath = str(OUT / ("%s-%03d.png" % (tag, frame)))
        bpy.ops.render.render(write_still=True)
    scene.frame_set(32)
    obj.modifiers.remove(mask)
    obj.vertex_groups.remove(group)
    obj.color = old_color
    bpy.data.objects.remove(cam, do_unlink=True)
    bpy.data.cameras.remove(data)
    for other in others:
        other.hide_render = False


def run():
    for tag in ("male", "female"):
        obj = body(tag)
        tips = labelled_tips(obj)
        result = rig_auto.build(bpy.context, obj)
        rig = bpy.data.objects[result["rig"]]
        update(rig)
        limits = result["joint_limits"]
        check(tag + "_defaults", rig[rig_auto_limits.SWITCH] and not limits["skipped"] and
              len(limits["limited"]) == 56 and len(limits["twist"]) == 17, limits)
        drivers = [fc for fc in rig.animation_data.drivers
                   if any(v.targets[0].data_path == '["angelo_joint_limits"]' for v in fc.driver.variables)]
        check(tag + "_grips", set(limits["grip"]) == set(SIDES) and min(limits["grip"].values()) > 0,
              {"travel": limits["grip"], "modifiers": [(m.type, m.show_viewport) for m in obj.modifiers]})
        check(tag + "_toe_controls", limits["toes"] == list(SIDES))
        check(tag + "_native_drivers", len(drivers) == 56 + 17 + 20 + 10 + 28 and all(fc.is_valid and (
            fc.driver.type != 'SCRIPTED' or fc.driver.is_simple_expression) for fc in drivers), len(drivers))
        independent(obj, rig, tips, tag)
        digit_limits(rig, tag)
        body_limits(rig, tag)
        animate(obj, rig, tag)
        preview(obj, rig, tag)
        if tag == "female":
            round_trip(obj, rig, tag)
        REPORT.write_text(json.dumps(state, default=str))


def main():
    try:
        run()
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RIG_MOTION", state.get("error", ""), [n for n, ok in state["checks"].items() if not ok], flush=True)
    sys.exit(0 if state["success"] else 1)


main()
