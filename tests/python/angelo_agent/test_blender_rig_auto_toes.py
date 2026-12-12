# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise each toe on both sides using skin labels unavailable to the fitter."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from rig_motion_fixture import OUT, angle, body, skin, update  # noqa: E402
from angelo_agent import game_rig, rig_auto, rig_auto_limits, rig_auto_toe_controls as controls  # noqa: E402

REPORT = OUT / "rig-auto-toes.json"
state = {"success": False, "checks": {}, "details": {}}
SIDES = ("L", "R")
DIGITS = ("big", "second", "middle", "fourth", "little")


def check(label, ok, detail=None):
    state["checks"][label] = bool(ok)
    if detail is not None:
        state["details"][label] = detail


class Foot:
    def __init__(self, obj, rest, side, *, standalone=False):
        mesh = obj.data
        mesh.calc_loop_triangles()
        self.side = side
        self.faces, self.labels, self.tips = [], [], {}
        if standalone:
            self.faces = [tuple(t.vertices) for t in mesh.loop_triangles]
            self.labels = list(range(len(self.faces)))
        else:
            labels = mesh.attributes[".sculpt_face_set"].data
            for tri in mesh.loop_triangles:
                label = labels[tri.polygon_index].value
                if 316 <= label <= 322 and (rest[tri.vertices[0], 0] > 0) == (side == "L"):
                    self.faces.append(tuple(tri.vertices))
                    self.labels.append(label)
            for digit, label in zip(DIGITS, range(318, 323)):
                ids = np.unique(np.asarray(self.faces)[np.array(self.labels) == label])
                self.tips[digit] = ids[np.argsort(rest[ids, 1])[:len(ids) // 3]]
        self.ids = np.unique(self.faces)
        self.length = float(np.ptp(rest[self.ids, 1]))
        self.arch = self.ids[rest[self.ids, 1] > rest[self.ids, 1].max() - 0.55 * self.length]
        self.baseline = self.contacts(rest)
        self.edges = np.array([edge for i, j, k in self.faces for edge in ((i, j), (j, k), (k, i))])
        self.lengths = self.edge_lengths(rest)

    def edge_lengths(self, points):
        return np.linalg.norm(points[self.edges[:, 0]] - points[self.edges[:, 1]], axis=1)

    def contacts(self, points):
        bvh = BVHTree.FromPolygons(points.tolist(), self.faces, all_triangles=True)
        return {(i, j) for i, j in bvh.overlap(bvh) if i < j and set(self.faces[i]).isdisjoint(self.faces[j])}

    def regions(self, pairs):
        return {tuple(sorted((self.labels[i], self.labels[j]))) for i, j in pairs}


def independent(obj, rig, tag, rest, feet):
    for side, foot in feet.items():
        for label in DIGITS:
            for amount in (-1., 1.):
                prop = controls.key(side, label)
                rig[prop] = amount
                update(rig)
                p = skin(obj)
                delta = (p - rest) / foot.length
                tip = foot.tips[label]
                own = float(np.median(delta[tip, 2]))
                quiet = max(float(np.max(np.linalg.norm(delta[ids], axis=1)))
                            for other in feet.values() for digit, ids in other.tips.items()
                            if other != foot or digit != label)
                arch = float(np.max(np.linalg.norm(delta[foot.arch], axis=1)))
                contacts = foot.contacts(p)
                new_regions = foot.regions(contacts) - foot.regions(foot.baseline)
                detail = {"dz": own, "others": quiet, "arch": arch, "pairs": len(contacts),
                          "initial": len(foot.baseline), "new": len(contacts - foot.baseline),
                          "new_regions": sorted(new_regions)}
                if new_regions:
                    detail["faces"] = [(foot.faces[i], foot.faces[j]) for i, j in contacts
                                       if foot.regions([(i, j)]) & new_regions][:5]
                check(f"{tag}_{side}_{label}_{amount:+g}", -own * amount > 0.01 and quiet < 0.001
                      and arch < 0.001 and np.isfinite(p).all() and not new_regions, detail)
                rig[prop] = 0.
                update(rig)
    check(tag + "_back_to_rest", np.max(np.abs(skin(obj) - rest)) < 1e-5)


def stops(rig, tag):
    b = rig.pose.bones
    for side in SIDES:
        for amount in (-1., 1.):
            rig[controls.key(side)] = amount
            for label in DIGITS:
                rig[controls.key(side, label)] = amount
            update(rig)
            for label in DIGITS:
                for name, (curl, lift) in controls.joints(side, label):
                    c = b[name].constraints[rig_auto_limits.NAME]
                    expected = -curl if amount > 0 else lift
                    actual = angle(rig, name)
                    check(f"{tag}_{name}_{amount:+g}", c.enabled and abs(actual - expected) < .1, actual)
            for label in DIGITS:
                rig[controls.key(side, label)] = 0.
            rig[controls.key(side)] = 0.
            update(rig)


def sequences(obj, rig, tag, rest, feet):
    """Exercise individual and opposing gestures at intermediate positions, including the return to rest."""
    preview = os.environ.get("ANGELO_QA_TOE_PREVIEW")
    saved = {"rest": rest}
    if preview:
        ts = obj.data.loop_triangles
        saved["triangles"] = np.array([tuple(t.vertices) for t in ts])
        saved["labels"] = np.zeros(len(ts), dtype=int)
    motions = {"big": 17, "curl": 17, "oppose": 17, "wave": 41}
    for motion, count in motions.items():
        new, contacts, movement = set(), 0, 0.
        shortest, longest = 1., 1.
        for frame in range(count):
            t = .5 - .5 * math.cos(math.pi * frame / (count - 1))
            for side in feet:
                rig[controls.key(side)] = t if motion == "curl" else 0.
                for i, digit in enumerate(DIGITS):
                    value = 0.
                    if motion == "wave" and 0 <= frame - 8 * i <= 8:
                        value = -math.sin(math.pi * (frame - 8 * i) / 8) ** 2
                    elif motion == "big" and not i:
                        value = -t
                    elif motion == "oppose":
                        value = -t if not i else 0.7 * t
                    rig[controls.key(side, digit)] = value
            update(rig)
            p = skin(obj)
            if preview:
                saved[motion + str(frame)] = p
            for foot in feet.values():
                pairs = foot.contacts(p)
                contacts = max(contacts, len(pairs - foot.baseline))
                extra = foot.regions(pairs) - foot.regions(foot.baseline)
                new.update((foot.side, frame, *pair) for pair in extra)
                ratio = foot.edge_lengths(p) / foot.lengths
                shortest, longest = min(shortest, float(ratio.min())), max(longest, float(ratio.max()))
                movement = max(movement, float(np.max(np.abs(p[foot.arch] - rest[foot.arch]))))
        check(tag + "_" + motion, not new and movement < 1e-5 and shortest > 0.5 and longest < 1.5,
              {"new_pairs": contacts, "new_regions": sorted(new)[:10], "arch": movement,
               "edges": (shortest, longest)})
    check(tag + "_returned", np.max(np.abs(skin(obj) - rest)) < 1e-5)
    if preview:
        np.savez(OUT / (tag + "-toes.npz"), **saved)
        if preview == "render":
            from rig_motion_fixture import render_body
            foot = feet["L"]
            y = rest[foot.ids, 1]
            focus = foot.ids[y < y.min() + 0.50 * foot.length]
            render_body(saved, tag, {m: focus for m in motions}, movements=motions)


def round_trip(obj, rig, feet):
    """Check edited stops and keys on the evaluated skin with scripts disabled, and after a bake."""
    path = OUT / "toe-controls.blend"
    name, mesh_name = rig.name, obj.name
    bone = "DEF-toe_big.01.L"
    limit = rig.pose.bones[bone].constraints[rig_auto_limits.NAME]
    limit.max_x = math.radians(10)
    for prop, peak in ((controls.key("L", "big"), -0.8), (controls.key("R", "fourth"), 0.9)):
        for frame, value in ((1, 0.), (5, peak), (9, 0.)):
            rig[prop] = value
            rig.keyframe_insert(data_path='["%s"]' % prop, frame=frame)
    samples = {}
    for frame in (1, 3, 5, 9):
        bpy.context.scene.frame_set(frame)
        samples[frame] = skin(obj)
    delta = samples[5] - samples[1]
    check("keyed_toes", np.median(delta[feet["L"].tips["big"], 2]) > .002 and
          np.median(delta[feet["R"].tips["fourth"], 2]) < -.002 and
          np.max(np.abs(samples[9] - samples[1])) < 1e-5)
    bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False, copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    rig, obj = bpy.data.objects[name], bpy.data.objects[mesh_name]
    for frame, points in samples.items():
        bpy.context.scene.frame_set(frame)
        check("reopened_%d" % frame, np.max(np.abs(points - skin(obj))) < 1e-5)
    bpy.context.scene.frame_set(5)
    check("edited_stop", abs(angle(rig, bone) - 10) < .01)
    rig[rig_auto_limits.SWITCH] = False
    update(rig)
    check("bypass", abs(angle(rig, bone) - 19.2) < .01)
    rig[rig_auto_limits.SWITCH] = True
    update(rig)
    check("restore", abs(angle(rig, bone) - 10) < .01)
    ids = np.concatenate([foot.ids for foot in feet.values()])
    for engine in ("UNITY", "UNREAL", "GODOT"):
        result = game_rig.make_game_rig(rig, engine)
        check(engine + "_baked", len(result["actions"]) == len(result["meshes"]) == 1 and
              not result["check"]["counts"]["fail"], result["check"])
        baked = bpy.data.objects[result["meshes"][0]]
        for frame, points in samples.items():
            bpy.context.scene.frame_set(frame)
            err = float(np.max(np.abs(points[ids] - skin(baked)[ids])))
            check("%s_motion_%d" % (engine, frame), err < 1e-5, err)


def separate_foot():
    """Measure a third foot without relying on the stylized bodies' face labels or heat weights."""
    from angelo_agent import human_base_meshes, rig_auto_foot, rig_auto_landmarks, rig_edit

    folder = bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE)
    with bpy.data.libraries.load(str(Path(folder) / "foot_realistic.blend")) as (source, dest):
        dest.objects = list(source.objects)
    mesh = max((o.data for o in dest.objects if o and o.type == 'MESH'), key=lambda m: len(m.vertices))
    p = np.array([v.co for v in mesh.vertices])
    p[:, 2] -= p[:, 2].min()
    ankle = np.median(p[p[:, 2] > 0.6 * p[:, 2].max()], axis=0)
    front, heel = np.percentile(p[:, 1], [1, 99])
    y = heel - rig_auto_landmarks.BALL_AT * (heel - front)
    cross = p[np.abs(p[:, 1] - y) < 0.07 * (heel - front)]
    ball = np.array([np.median(cross[:, 0]), y, 0.5 * (cross[:, 2].min() + cross[:, 2].max())])
    tip = rig_auto_foot.toe_endpoint(p, ankle, ball, front)
    ids = np.flatnonzero((p[:, :2] - ball[:2]) @ (tip[:2] - ball[:2]) > 0)
    # Supply just the two bones and the pre-existing weight that a new
    # Rigify rig would provide. Measure the actual skinned result.
    rig = bpy.data.objects.new("Foot rig", bpy.data.armatures.new("Foot rig"))
    obj = bpy.data.objects.new("Foot", mesh.copy())
    obj.data.vertices.foreach_set("co", p.astype(np.float32).ravel())
    for item in (rig, obj):
        bpy.context.scene.collection.objects.link(item)
    rig[rig_auto_limits.SWITCH] = True
    with rig_edit.edit_bones(rig) as edit:
        foot = edit.new("DEF-foot.L")
        foot.head, foot.tail = ankle, ball
        toe = edit.new("DEF-toe.L")
        toe.head, toe.tail, toe.parent = ball, tip, foot
    mod = obj.modifiers.new("Foot rig", 'ARMATURE')
    mod.object, mod.use_deform_preserve_volume = rig, True
    obj.vertex_groups.new(name="DEF-toe.L").add(ids.tolist(), 1., 'REPLACE')
    obj.vertex_groups.new(name="DEF-foot.L").add(np.setdiff1d(np.arange(len(p)), ids).tolist(), 1., 'REPLACE')
    owned = obj.vertex_groups.new(name="DEF-toe_middle.02.L")
    owned.add([0], 0.75, 'REPLACE')
    update(rig)
    check("artist_group_kept", not controls.install(bpy.context, obj, rig) and owned.weight(0) == 0.75 and
          len(rig.data.bones) == 2 and controls.key("L") not in rig)
    obj.vertex_groups.remove(owned)
    fitted = controls.install(bpy.context, obj, rig)
    update(rig)
    check("separate_foot", fitted == ["L"] and len(rig.data.bones) == 16 and controls.key("R") not in rig)
    if fitted:
        rest = skin(obj)
        foot = Foot(obj, rest, "L", standalone=True)
        check("standalone_rest", np.max(np.abs(rest - p)) < 1e-5, {"pairs": len(foot.baseline)})
        for digit in DIGITS:
            rig[controls.key("L", digit)] = -1.
            update(rig)
            delta = skin(obj) - rest
            check("standalone_" + digit, np.max(delta[:, 2]) > .002 and np.max(abs(delta[foot.arch])) < 1e-5)
            rig[controls.key("L", digit)] = 0.
        sequences(obj, rig, "realistic", rest, {"L": foot})
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.objects.remove(rig, do_unlink=True)


def exercise(obj, rig, tag):
    rest = skin(obj)
    feet = {side: Foot(obj, rest, side) for side in SIDES}
    roles = game_rig.role_map(rig)[0]
    toes = [roles.get(side + "Toes") for side in ("Left", "Right")]
    check(tag + "_shared_roles", toes == ["DEF-toe.L", "DEF-toe.R"], toes)
    deform = {g.index for g in obj.vertex_groups if g.name in rig.data.bones and rig.data.bones[g.name].use_deform}
    valid = True
    for v in obj.data.vertices:
        weights = [g.weight for g in v.groups if g.group in deform and g.weight > 0]
        valid &= 1 <= len(weights) <= 4 and abs(sum(weights) - 1) < 1e-5
    check(tag + "_skin", valid)
    independent(obj, rig, tag, rest, feet)
    stops(rig, tag)
    sequences(obj, rig, tag, rest, feet)
    if tag == "female":
        round_trip(obj, rig, feet)


def main():
    try:
        separate_foot()
        for tag in ("male", "female"):
            obj = body(tag)
            start = time.monotonic()
            result = rig_auto.build(bpy.context, obj)
            state["details"][tag + "_build"] = round(time.monotonic() - start, 3)
            rig = bpy.data.objects[result["rig"]]
            update(rig)
            fitted = result["joint_limits"]["toes"]
            check(tag + "_both_feet", fitted == list(SIDES), fitted)
            if fitted == list(SIDES):
                exercise(obj, rig, tag)
            REPORT.write_text(json.dumps(state, default=str))
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_TOES", state.get("error", ""), [k for k, ok in state["checks"].items() if not ok], flush=True)
    sys.exit(0 if state["success"] else 1)


main()
