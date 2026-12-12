# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the generated joints and independently labelled skin from head to toe."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import traceback
from itertools import product
from collections import Counter

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from rig_motion_fixture import OUT, angle, body, rotate, skin, update  # noqa: E402
from rig_motion_contact import rigid_contact, separation  # noqa: E402
import rig_motion_regions  # noqa: E402
from angelo_agent import rig_auto, rig_auto_limits  # noqa: E402
from angelo_agent.rig_transfer_studio_weights import (  # noqa: E402
    ALL_FINGER_FSET_IDS, HEAD_FSETS, TOE_FSETS)

REPORT = OUT / "rig-auto-body-motion.json"
state = {"success": False, "checks": {}, "details": {}}
SIDES = ("L", "R")
REGIONS = {"head": HEAD_FSETS, "neck": {6}, "torso": {258, 259}, "shoulder": {260},
           "upper": {263}, "forearm": {262}, "palm": {273}, "digits": ALL_FINGER_FSET_IDS,
           "thigh": {256}, "shin": {257}, "heel": {288, 316}, "toes": {317} | TOE_FSETS}


def check(label, ok, detail=None):
    state["checks"][label] = bool(ok)
    if detail is not None:
        state["details"][label] = detail


class Surface:
    def __init__(self, obj):
        self.rest = skin(obj)
        self.height = float(np.ptp(self.rest[:, 2]))
        mesh = obj.data
        self.source = np.empty_like(self.rest)
        mesh.vertices.foreach_get("co", self.source.ravel())
        self.bind_error = float(np.linalg.norm(self.rest - self.source, axis=1).max())
        mesh.calc_loop_triangles()
        self.faces = [tuple(t.vertices) for t in mesh.loop_triangles]
        labels = mesh.attributes[".sculpt_face_set"].data
        names = {fid: name for name, ids in REGIONS.items() for fid in ids}
        self.labels = np.array([labels[t.polygon_index].value for t in mesh.loop_triangles])
        self.regions = [names.get(labels[t.polygon_index].value, str(labels[t.polygon_index].value))
                        for t in mesh.loop_triangles]
        self.ids = {}
        for name in set(self.regions):
            ids = np.unique([face for face, role in zip(self.faces, self.regions) if role == name])
            for side, sign in (("L", 1), ("R", -1)):
                self.ids[name + "." + side] = ids[self.rest[ids, 0] * sign > 0]
            self.ids[name] = ids
        self.edges = np.array([tuple(e.vertices) for e in mesh.edges])
        self.lengths = self.length(self.rest)
        self.baseline = self.intersections(self.rest)

    def length(self, points):
        return np.linalg.norm(points[self.edges[:, 0]] - points[self.edges[:, 1]], axis=1)

    def intersections(self, points):
        tree = BVHTree.FromPolygons(points.tolist(), self.faces, all_triangles=True)
        return {(i, j) for i, j in tree.overlap(tree) if i < j and set(self.faces[i]).isdisjoint(self.faces[j])}


    def regions_in_contact(self, pairs):
        return dict(Counter("/".join(sorted((self.regions[i], self.regions[j]))) for i, j in pairs))

    def measure(self, points):
        hits = self.intersections(points) - self.baseline
        # At contact, float32 evaluation of a rigid turn can toggle the BVH result.
        # Keep single-step touches separate from the multi-bone solver's
        # independently measured bind error. Record all larger contacts.
        eps = np.spacing(np.float32(self.height))
        touching, unresolved = set(), {}
        for pair in sorted(hits):
            ids = [self.faces[idx] for idx in pair]
            original, posed = self.rest[ids], points[ids]
            if separation(original) <= eps and separation(posed) >= -eps:
                touching.add(pair)
                continue
            detail = rigid_contact(self.source[ids], original, posed, self.bind_error)
            if detail is not None:
                unresolved[pair] = detail
        hits = hits.difference(touching, unresolved)
        ratio = self.length(points) / np.maximum(self.lengths, 1e-8)
        return {"rest_contacts": len(touching), "crossings": self.regions_in_contact(hits),
                "unresolved": [dict(pair=pair, **v) for pair, v in unresolved.items()],
                "samples": sorted(hits)[:3], "edge": np.round(np.percentile(ratio, [0, 1, 99, 100]), 3).tolist()}


def switches(rig, fk):
    for side in SIDES:
        for name in ("thigh_parent.", "upper_arm_parent."):
            rig.pose.bones[name + side]["IK_FK"] = float(fk)
    update(rig)


def controls():
    # Test controls and expected regions are independent of rig weights. Side sign mirrors abduction.
    for name in ("hips", "chest", "spine_fk", "spine_fk.001", "spine_fk.002", "spine_fk.003", "neck", "head"):
        for axis in "XYZ":
            yield name, name, axis, 14, "head" if name == "head" else "neck" if name == "neck" else "torso", None
    for side, sign in (("L", 1), ("R", -1)):
        for bone, region, angles, still in (
                ("shoulder", "shoulder", (12, 9 * sign, -8 * sign), "thigh"),
                ("upper_arm", "upper", (25, 25 * sign, 30 * sign), "thigh"),
                ("forearm", "forearm", (55, 30 * sign, 0), "thigh"),
                ("hand", "palm", (18, -30 * sign, 28 * sign), "upper"),
                ("palm", "digits", (12, 10 * sign, -10 * sign), "upper"),
                ("thigh", "thigh", (-35, 15 * sign, -20 * sign), "head"),
                ("shin", "shin", (55, 12 * sign, 0), "head"),
                ("foot", "heel", (22, 10 * sign, 12 * sign), "thigh"),
                ("toe", "toes", (30, 6 * sign, 6 * sign), "shin")):
            suffix = "." + side
            ctrl = bone in ("palm", "shoulder")
            name = bone + ("" if ctrl else "_fk") + suffix
            target = ("" if ctrl else "ORG-") + bone + suffix
            for axis, amount in zip("XYZ", angles):
                if amount:
                    yield name, target, axis, amount, region + suffix, still + suffix
                    if bone == "toe":
                        yield name, target, axis, -amount, region + suffix, still + suffix


def individual(obj, rig, tag, s):
    bones = rig.pose.bones
    for name, target, axis, degrees, region, still in controls():
        ctrl = bones[name]
        rotate(ctrl, axis, degrees)
        update(rig)
        p = skin(obj)
        v = np.linalg.norm(p - s.rest, axis=1) / s.height
        moved = float(np.percentile(v[s.ids[region]], 75))
        quiet = float(np.max(v[s.ids[still]])) if still else 0.0
        turn = angle(rig, target, "XYZ".index(axis))
        expected = max(degrees, -12) if name.startswith("toe_fk.") and axis == "X" else degrees
        metrics = s.measure(p)
        metrics.update(turn=round(turn, 3), moved=round(moved, 6), unrelated=round(quiet, 6))
        label = f"{tag}_{name}_{axis}_{degrees:+d}"
        check(label, np.isfinite(p).all() and abs(turn - expected) < 0.15
              and moved > 1e-4 and quiet < 0.001 and not metrics["crossings"], metrics)
        ctrl.matrix_basis = Matrix.Identity(4)
        update(rig)
    for side, sign in (("L", 1), ("R", -1)):
        name = "palm." + side
        rotate(bones[name], 'Z', 10 * sign)
        update(rig)
        p = skin(obj)
        check(tag + "_palm_inward_" + side, abs(angle(rig, name, 2)) < 0.1 and
              np.max(np.abs(p - s.rest)) < s.height * 1e-5 and not s.measure(p)["crossings"])
        bones[name].matrix_basis = Matrix.Identity(4)
        update(rig)
    check(tag + "_reset", np.max(np.abs(s.rest - skin(obj))) < s.height * 1e-5)


def stops(obj, rig, tag, s):
    """Exercise both ends of each installed limit through its actual FK input, including all finger joints."""
    bones = rig.pose.bones
    limits = {}
    details = set()
    for pb in bones:
        for c in pb.constraints:
            if c.type != 'LIMIT_ROTATION' or not (c.name == rig_auto_limits.NAME or c.is_twist_posing_limit):
                continue
            if pb.name.startswith("DEF-toe_"):
                # These are driven by the two additive sliders. Both stops
                # are exercised through those inputs in the toe suite.
                details.add(pb.name)
                continue
            ctrl = pb.name.removeprefix("ORG-")
            if pb.name.startswith("ORG-") and ctrl.split(".")[0] in (*rig_auto_limits.LIMB, "toe"):
                ctrl = ctrl[:-2] + "_fk" + ctrl[-2:]
            for axis in "xyz":
                if getattr(c, "use_limit_" + axis):
                    bounds = tuple(math.degrees(getattr(c, end + axis)) for end in ("min_", "max_"))
                    limits[pb.name, axis] = (bones[ctrl], bounds)
    # Exercise a pair of corresponding FK controls at a time. A simultaneous
    # request beyond the parent's stop changes the child's available travel.
    seen = set()
    for part in sorted({n.split(".")[0] for n, _ in limits}):
        for axis, (end, delta) in product("xyz", ((0, -8), (1, 8))):
            tests = []
            for (name, channel), (ctrl, bounds) in limits.items():
                if name.split(".")[0] != part or axis != channel:
                    continue
                cap = bounds[end]
                request = min(179., max(-179., cap + delta))
                if abs(request) < abs(cap):
                    continue
                rotate(ctrl, axis.upper(), request)
                tests.append((name, ctrl, cap))
            if not tests:
                continue
            update(rig)
            if part == "ORG-toe":
                result = s.measure(skin(obj))
                low, _, _, high = result["edge"]
                check(f"{tag}_toe_stop_skin_{axis}_{end}", not result["crossings"] and low >= .25 and high <= 3.,
                      result)
            for name, ctrl, cap in tests:
                actual = angle(rig, name, "xyz".index(axis))
                seen.add(name)
                # Rigify points the root phalanx at the next control with Stretch To.
                # Its axial detail turn never gets through, even inside the stored range.
                expected = 0.0 if axis == "y" and ".01." in name else cap
                check(f"{tag}_{name}_{axis}_{end}", abs(actual - expected) < 0.2,
                      [round(actual, 3), round(expected, 3)])
                ctrl.matrix_basis = Matrix.Identity(4)
            update(rig)
    check(tag + "_joint_coverage", len(seen) == 56, sorted(seen))
    check(tag + "_toe_detail_coverage", len(details) == 28, sorted(details))
    # An artist can narrow one foot's travel without changing the other.
    limit = bones["ORG-toe.L"].constraints[rig_auto_limits.NAME]
    original = limit.min_x
    limit.min_x = math.radians(-5)
    for side in SIDES:
        rotate(bones["toe_fk." + side], "X", -30)
    update(rig)
    check(tag + "_toe_edit", abs(angle(rig, "ORG-toe.L") + 5) < 0.1 and
          abs(angle(rig, "ORG-toe.R") + 12) < 0.1)
    limit.min_x = original
    for side in SIDES:
        bones["toe_fk." + side].matrix_basis = Matrix.Identity(4)
    update(rig)



def sequences(obj, rig, tag, s, capture):
    """Multi-joint FK moves with the whole mesh evaluated at each sample."""
    b = rig.pose.bones
    for movement in ("bend", "reach", "stride", "turn", "spread", "roll"):
        for i in range(17):
            t = i / 16
            posed = {}
            if movement == "bend":
                for side in SIDES:
                    for name in ("forearm", "shin"):
                        joint = b["ORG-" + name + "." + side]
                        u, v = joint.parent.bone, joint.bone
                        start = math.degrees((u.tail_local - u.head_local).angle(v.tail_local - v.head_local))
                        posed[name + "_fk." + side] = ('X', 120 - start)
            if movement == "reach":
                for side, sign in (("L", 1), ("R", -1)):
                    posed["shoulder." + side] = ("X", 14)
                    posed["upper_arm_fk." + side] = ("Z", 76 * sign)
                    posed["forearm_fk." + side] = ("X", 22)
                    posed["hand_fk." + side] = ("Z", -10 * sign)
            if movement == "stride":
                posed = {"thigh_fk.L": ("X", -50), "shin_fk.L": ("X", 65), "foot_fk.L": ("X", -12),
                         "upper_arm_fk.R": ("X", 20), "forearm_fk.R": ("X", 36),
                         "upper_arm_fk.L": ("X", -20), "forearm_fk.L": ("X", 12)}
            if movement == "turn":
                posed = {"head": ("Y", 34), "neck": ("Y", 15), "chest": ("Y", 16),
                         "upper_arm_fk.L": ("Z", 14), "upper_arm_fk.R": ("Z", -14),
                         "forearm_fk.L": ("X", 35), "forearm_fk.R": ("X", 35)}
            if movement == "spread":
                posed = {"palm.L": ("Z", -15), "palm.R": ("Z", 15)}
            if movement == "roll":
                # Run from the lower stop through neutral, then into extension.
                # The individual and stop tests also push past the limits.
                posed = {"toe_fk." + side: ("X", 12 if i < 8 else 30) for side in SIDES}
                t = 2 * t - 1
            for name, (axis, value) in posed.items():
                rotate(b[name], axis, t * value)
            update(rig)
            p = skin(obj)
            if movement == "bend":
                for side in SIDES:
                    for name in ("forearm", "shin"):
                        joint = b["ORG-" + name + "." + side]
                        u, v = joint.parent.bone, joint.bone
                        start = math.degrees((u.tail_local - u.head_local).angle(v.tail_local - v.head_local))
                        actual = math.degrees(joint.parent.vector.angle(joint.vector))
                        check(f"{tag}_{name}_{side}_curve_{i}", abs(actual - (start + (120 - start) * t)) < 0.2, actual)
            capture.save(movement + str(i), p)
            if i == 16:
                capture.transforms(movement, rig)
            m = s.measure(p)
            if movement in ("spread", "roll"):
                for name, (axis, value) in posed.items():
                    target = name.replace("toe_fk.", "ORG-toe.")
                    actual = angle(rig, target, "XYZ".index(axis))
                    check(f"{tag}_{name}_curve_{i}", abs(actual - t * value) < 0.2, actual)
            if movement == "roll" and i in (0, 16):
                toe_motion(tag, s, p, i)
            check(f"{tag}_{movement}_{i}", np.isfinite(p).all() and not m["crossings"], m)
            for name in posed:
                b[name].matrix_basis = Matrix.Identity(4)
        update(rig)
        check(tag + "_" + movement + "_reset", np.max(np.abs(s.rest - skin(obj))) < s.height * 1e-5)


def foot_regions(s, side):
    """Derive foot length, heel, midfoot and five tips independently of the rig."""
    foot = np.union1d(s.ids["heel." + side], s.ids["toes." + side])
    y = s.rest[foot, 1]
    length = float(np.ptp(y))
    along = (y.max() - y) / length
    tips = []
    for label in sorted(TOE_FSETS):
        vertices = np.unique(np.asarray(s.faces)[s.labels == label])
        toe = np.intersect1d(foot, vertices)
        tips.append(toe[np.argsort(s.rest[toe, 1])[:len(toe) // 3]])
    return length, foot[along < 0.15], foot[along < 0.55], tips


def toe_motion(tag, s, p, frame):
    for side in SIDES:
        length, _, rear, tips = foot_regions(s, side)
        travel = (p - s.rest) / length
        dz = np.array([np.median(travel[tip, 2]) for tip in tips])
        drift = float(np.linalg.norm(travel[rear], axis=1).max())
        # Every tip moves in the requested direction. A downward request
        # should not drop the toes by more than 7% of the foot length.
        ok = np.all((dz < -0.005) & (dz > -0.07)) if frame == 0 else np.all(dz > 0.01)
        check(f"{tag}_toe_skin_{side}_{frame}", ok and drift < 0.005,
              {"tip_z": dz.tolist(), "rear": drift})


def heel_lift(obj, rig, tag, s, capture):
    """Test the actual IK roll with stationary toe pads and a rising heel."""
    b = rig.pose.bones
    feet = {side: foot_regions(s, side) for side in SIDES}
    for side in SIDES:
        b["thigh_parent." + side]["IK_FK"] = 0.
    update(rig)
    for i in range(17):
        for side in SIDES:
            rotate(b["foot_heel_ik." + side], "X", 24 * i / 16)
        update(rig)
        p = skin(obj)
        capture.save("lift" + str(i), p)
        m = s.measure(p)
        ok = np.isfinite(p).all() and not m["crossings"]
        for side, (length, heel, _, tips) in feet.items():
            travel = (p - s.rest) / length
            pad = float(np.max(np.linalg.norm(travel[np.concatenate(tips)], axis=1)))
            rise = float(np.median(travel[heel, 2]))
            m[side] = {"pad": pad, "heel": rise}
            ok = ok and pad < 0.01 and (i != 16 or rise > 0.15)
        check(f"{tag}_lift_{i}", ok, m)
    for side in SIDES:
        b["foot_heel_ik." + side].matrix_basis = Matrix.Identity(4)
    switches(rig, True)
    check(tag + "_lift_rest", np.max(np.abs(s.rest - skin(obj))) < 1e-5)


def hinges(obj, rig, tag, s):
    for side in SIDES:
        for lower in ("forearm", "shin"):
            ctrl = rig.pose.bones[lower + "_fk." + side]
            joint = rig.pose.bones["ORG-" + lower + "." + side]
            start = math.degrees(joint.parent.vector.angle(joint.vector))
            for degrees in (45, 90, 105, 120):
                rotate(ctrl, "X", degrees - start)
                update(rig)
                posed = skin(obj)
                a = math.degrees(joint.parent.vector.angle(joint.vector))
                result = s.measure(posed)
                result["angle"] = a
                check(tag + "_" + lower + side + str(degrees),
                      abs(a - degrees) < 0.3 and not result["crossings"], result)
            ctrl.matrix_basis = Matrix.Identity(4)
            update(rig)


def crouch(obj, rig, tag, s, capture):
    # Keep the feet in IK and let the pelvis descend behind them.
    b = rig.pose.bones
    for side in SIDES:
        b["thigh_parent." + side]["IK_FK"] = 0.
    update(rig)
    torso = b["torso"]
    rest = torso.matrix.copy()
    points = {name: b[name].head.copy() for side in SIDES for name in ("ORG-foot." + side, "ORG-toe." + side)}
    for i in range(17):
        t = i / 16
        moved = rest.copy()
        moved.translation += Vector((0, 0.11, -0.10)) * t * s.height
        torso.matrix = moved
        rotate(b["chest"], "X", 24*t)
        rotate(b["head"], "X", -10*t)
        for side in SIDES:
            rotate(b["forearm_fk." + side], "X", 55*t)
        update(rig)
        p = skin(obj)
        capture.save("squat" + str(i), p)
        if i == 16:
            capture.transforms("squat", rig)
        m = s.measure(p)
        m["errors"] = {name: round((b[name].head - a).length / s.height, 6) for name, a in points.items()}
        shins = [b["ORG-shin." + side] for side in SIDES]
        m["bends"] = [round(math.degrees(bone.parent.vector.angle(bone.vector)), 2) for bone in shins]
        feet = np.concatenate([s.ids["toes"], s.ids["heel"]])
        travel = np.linalg.norm(p[feet] - s.rest[feet], axis=1) / s.height
        m["feet"] = np.round(np.percentile(travel, [50, 90, 100]), 5).tolist()
        check(tag + "_squat_" + str(i), max(m["errors"].values()) < 0.002 and m["feet"][0] < 0.001
              and (i != 16 or min(m["bends"]) > 60.) and not m["crossings"], m)
    for name in ("torso", "chest", "head", "forearm_fk.L", "forearm_fk.R"):
        b[name].matrix_basis = Matrix.Identity(4)
    switches(rig, True)
    check(tag + "_squat_rest", np.max(np.abs(s.rest - skin(obj))) < 1e-5)


def exercise(obj, rig, tag):
    switches(rig, True)
    s = Surface(obj)
    check(tag + "_neutral_skin", s.bind_error < s.height * 1e-5, s.bind_error)
    state["details"][tag + "_rest_pairs"] = len(s.baseline)
    state["details"][tag + "_rest_regions"] = s.regions_in_contact(s.baseline)
    individual(obj, rig, tag, s)
    hinges(obj, rig, tag, s)
    capture = rig_motion_regions.Recording(s, os.environ.get("ANGELO_QA_BODY_PREVIEW"))
    capture.binding(obj, rig)
    stops(obj, rig, tag, s)
    crouch(obj, rig, tag, s, capture)
    sequences(obj, rig, tag, s, capture)
    heel_lift(obj, rig, tag, s, capture)
    rig_motion_regions.compound(obj, rig, s, tag, check, capture)
    rig_motion_regions.strain(tag, state["details"], check)
    capture.frames["labels"] = s.labels
    capture.write(tag)
    rig_motion_regions.expressions(obj, rig, s, tag, check)


def main():
    try:
        for tag in ("male", "female"):
            obj = body(tag)
            result = rig_auto.build(bpy.context, obj)
            rig = bpy.data.objects[result["rig"]]
            update(rig)
            exercise(obj, rig, tag)
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BODY_MOTION", state.get("error", ""), [k for k, ok in state["checks"].items() if not ok], flush=True)
    sys.exit(0 if state["success"] else 1)


main()
