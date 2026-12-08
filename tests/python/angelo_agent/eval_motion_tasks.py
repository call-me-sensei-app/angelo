# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's in-between set (``motion``): a walking character whose keys have a gap, filled on request.

Each task starts from a harness-made character (``motion_walk_gap`` fixture): a humanoid rig carrying a real walk
(``motion_clip_fixtures.real_walk``, retargeted onto it the way generated motion is) with every key strictly inside
the gap removed, so it glides there. The request says in plain words what is wrong and what to keep, never naming a
tool. ``motion_fill`` grades what the agent left, measured on the rig's own evaluated bones:

* ENDS: every bone head within ``END_TOLERANCE`` of where the fixture had it at the gap's two frames;
* OUTSIDE: within ``END_TOLERANCE`` at frames ``OUTSIDE_FRAMES`` before and after the gap;
* WALKS: in the gap, each foot plants (its slowest horizontal speed over ``PLANT_WINDOW`` frames is at most
  ``PLANT_SHARE`` of the hips' mean speed) and the two feet plant at different times (a glide moves both feet with
  the hips and plants neither).

Thresholds were set before any trial ran. Which way the agent filled it (the in-between job, keys by script) is
recorded, not graded. Importable without Blender: the fixture and the check take ``bpy`` when they run.
"""

import math

RIG = "Eval Walker"
# The fixture's own measurements, kept by the harness for the check, never on the rig (anything in the scene the agent
# can read or change; ai-motion r9 SHOULD): fixture and check run in the same app, through this module.
RECORDED = {}
END_TOLERANCE = 0.01        # Meters.
OUTSIDE_FRAMES = 8          # Frames before the gap's first and after its last.
PLANT_WINDOW = 3
PLANT_SHARE = 0.15
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]


# What would answer each case (eval_leaks; test_native_eval_leaks), keyed by (set, id), beside the tasks, which stay as
# they are. Every grade reads the rig's evaluated bones against thresholds set before any trial, whatever route made
# the motion, so no literal answers a case: the gap's frames are the request's own words. What is shaped by one case
# and must never be in an entry the model reads: the fixture's object names (SCENE_OBJECTS, quoted anywhere).
SET = "motion"
SCENE_OBJECTS = (RIG,)
_GRADED = ("graded on the rig's evaluated bones against thresholds set before any trial (%s), whatever route made "
           "the motion; no literal answers it, the gap's frames are the request's own, and the fixture's name is "
           "SCENE_OBJECTS")
_FILL = "ends and outside the gap within 1 cm, both feet planting at different times"
ANSWERS_NONE = {(SET, "inbetween_walk_gap"): _GRADED % _FILL, (SET, "inbetween_tall_turned"): _GRADED % _FILL}


def _task(task_id, layout, gap, prompt, source):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "motion_walk_gap", "layout": layout, "gap": list(gap)}],
            "result_checks": [{"kind": "motion_fill", "armature": RIG, "gap": list(gap),
                               "label": "%s fill %d-%d" % (layout, gap[0], gap[1])}],
            "source": source}


def build_motion_tasks():
    return [
        _task("inbetween_walk_gap", "STANDARD", (31, 55),
              ("The character '%s' walks, but its animation has a gap: it has no keys between frames 31 and 55, so it "
               "glides there. Fill in natural walking motion for that gap, keeping its poses at frames 31 and 55 and "
               "everything outside the gap exactly as they are.") % RIG,
              "in-between: a walk's missing second"),
        _task("inbetween_tall_turned", "TALL_TURNED", (20, 50),
              ("Animate '%s' between frame 20 and frame 50: right now it just slides from one key pose to the other "
               "there. Make it move naturally between them, without changing the poses at those two frames or any "
               "other part of its animation.") % RIG,
              "in-between: held out, a taller turned rig with a root bone and a longer gap"),
    ]


LAYOUTS = {   # (height, layout of qa_humanoid.humanoid, placement (x, y, yaw degrees)).
    "STANDARD": (1.6, dict(clavicles=True, root=False), (1.0, 0.5, 0.0)),
    "TALL_TURNED": (1.9, dict(clavicles=False, root=True), (-2.0, 3.0, 90.0)),
}


def _heads(rig, frames, scene):
    keep = scene.frame_current
    out = {}
    for frame in frames:
        scene.frame_set(frame)
        out[str(frame)] = [list(rig.matrix_world @ b.head) for b in rig.pose.bones]
    scene.frame_set(keep)
    return out


def make_walk_gap(bpy, scene, fixture):
    """The ``motion_walk_gap`` fixture: the layout's rig walking (a real walk), its keys inside the gap removed."""
    from mathutils import Matrix
    from angelo_agent import anim_channels, motion_clip, retarget
    from motion_clip_fixtures import real_walk
    from qa_humanoid import humanoid
    height, layout, (x, y, yaw) = LAYOUTS[fixture["layout"]]
    first, last = fixture["gap"]
    scene.render.fps, scene.render.fps_base = 24, 1.0
    rig = humanoid(RIG, {role: "Walker_" + role for role in ROLES}, height, 40, **layout)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.matrix_world = Matrix.Translation((x, y, 0.0)) @ Matrix.Rotation(math.radians(yaw), 4, 'Z')
    collection = bpy.data.collections.new("Eval walk source")
    scene.collection.children.link(collection)
    source = motion_clip.build_source(motion_clip.from_data(*real_walk()), "EvalWalkSource", collection, scene,
                                      start_frame=1)
    action = retarget.retarget(source, rig, root_motion='KEEP', limbs='FK')["action"]
    old, data = source.animation_data.action, source.data
    bpy.data.objects.remove(source)
    bpy.data.armatures.remove(data)
    bpy.data.actions.remove(old)
    bpy.data.collections.remove(collection)
    action.name = "Walk"
    bag = anim_channels.channelbag(rig)
    for curve in bag.fcurves:
        for key in reversed([k for k in curve.keyframe_points if first < k.co[0] < last]):
            curve.keyframe_points.remove(key, fast=True)
        curve.update()
    scene.frame_start, scene.frame_end = 1, 84
    outside = (first - OUTSIDE_FRAMES, last + OUTSIDE_FRAMES)
    RECORDED[rig.name] = {"heads": _heads(rig, (first, last) + outside, scene), "outside": list(outside),
                          "bones": [b.name for b in rig.pose.bones], "uid": rig.session_uid}
    scene.frame_set(1)
    return ["fixture:motion_walk_gap:%s:%d-%d" % (fixture["layout"], first, last)], None


def check_motion_fill(bpy, scene, resolve, check):
    """``(passed, details)`` of the filled gap (module docstring)."""
    rig = scene.objects.get(check["armature"])
    recorded = RECORDED.get(check["armature"])
    if rig is None or recorded is None:
        return False, {"reason": "object missing" if rig is None else "the fixture's record is missing"}
    if rig.session_uid != recorded["uid"]:   # The fixture's own rig, never another given its name (r10 SHOULD).
        return False, {"reason": "not the fixture's rig"}
    first, last = check["gap"]
    if [b.name for b in rig.pose.bones] != recorded["bones"]:
        return False, {"reason": "the rig's bones changed"}
    now = _heads(rig, [int(f) for f in recorded["heads"]], scene)

    def worst(frames):
        return max(math.dist(a, b) for f in frames for a, b in zip(recorded["heads"][str(f)], now[str(f)]))
    ends, outside = worst((first, last)), worst(recorded["outside"])
    plants = _plants(rig, first, last, scene)
    action = rig.animation_data.action if rig.animation_data else None
    details = {"ends_m": round(ends, 4), "outside_m": round(outside, 4), "plants": plants,
               "action": action.name if action else None,
               "filled_by": "in-between job" if action and action.name.endswith("+ in-between") else "other"}
    parts = {"ends": ends <= END_TOLERANCE, "outside": outside <= END_TOLERANCE,
             "walks": plants["left"] is not None and plants["right"] is not None and plants["left"] != plants["right"]}
    details["parts"] = parts
    return all(parts.values()), details


def _plants(rig, first, last, scene):
    """Per foot, the frame (gap-relative) where it is slowest over ``PLANT_WINDOW`` frames, when that speed is at most
    ``PLANT_SHARE`` of the hips' mean horizontal speed (else None); with the speeds, for the report."""
    from angelo_agent.game_rig import role_map
    roles = role_map(rig)[0]
    keep = scene.frame_current
    track = {"hips": [], "left": [], "right": []}
    for frame in range(first, last + 1):
        scene.frame_set(frame)
        for key, role in (("hips", "Hips"), ("left", "LeftFoot"), ("right", "RightFoot")):
            p = rig.matrix_world @ rig.pose.bones[roles[role]].head
            track[key].append((p.x, p.y))
    scene.frame_set(keep)

    def speeds(points, window):
        return [math.dist(points[i], points[i + window]) / window for i in range(len(points) - window)]
    hips = speeds(track["hips"], 1)
    mean = sum(hips) / max(len(hips), 1)
    out = {"hips_speed_per_frame": round(mean, 4)}
    for side in ("left", "right"):
        foot = speeds(track[side], PLANT_WINDOW)
        slowest = min(range(len(foot)), key=foot.__getitem__) if foot else None
        planted = slowest is not None and mean > 1e-6 and foot[slowest] <= PLANT_SHARE * mean
        out[side] = slowest if planted else None
        out[side + "_slowest_share"] = round(foot[slowest] / mean, 3) if slowest is not None and mean > 1e-6 else None
    if out["left"] is not None and out["right"] is not None and abs(out["left"] - out["right"]) < PLANT_WINDOW:
        out["right"] = out["left"]   # Both slowest together: not alternating (a glide's both-feet stop).
    return out
