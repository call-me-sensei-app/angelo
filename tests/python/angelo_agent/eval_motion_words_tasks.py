# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's motion-from-words set (``motion-words``): a standing character animated from a plain request.

Motion from Words runs on an NVIDIA graphics card (doc/angelo/ai_motion.rst, "Who can run it"), so this set runs on the
GPU machines only; the ``motion`` set (eval_motion_tasks) holds the in-betweens, which run on any computer. Each task
starts from a harness-made humanoid rig with no animation (``motion_rig`` fixture, the layouts of eval_motion_tasks);
the request says what the character does in plain words and never names a tool. ``motion_words`` grades what the
agent left on the rig's own evaluated bones over its action's frame range:

* MOVES: the hips travel at least ``TRAVEL_M`` horizontally between the first and the last frame;
* WALKS: each foot plants and the two feet plant at different times (eval_motion_tasks ``_plants``);
* RAISED (when the check names a hand): that hand's head rises at least ``RAISED_SHARE`` of the rig's height above its
  upper arm's head at some frame (the GPU suite's measure, test_blender_motion_job_gpu);
* ARRIVES (when the check names a target): the hips end within ``ARRIVE_M`` of the target, horizontally.

Thresholds were set before any trial ran. Which way the agent animated it (the MOTION job, keys by script) is recorded,
not graded. Importable without Blender: the fixture and the check take ``bpy`` when they run.
"""

import math

import eval_motion_tasks as walk_set

RIG = "Eval Mover"
RECORDED = {}   # The fixture's own facts (height), kept by the harness, never on the rig (eval_motion_tasks).
TARGET = "Door"
TRAVEL_M = 1.0
RAISED_SHARE = 0.1
ARRIVE_M = 0.5


# What would answer each case (eval_leaks; test_native_eval_leaks), keyed by (set, id): every grade reads the rig's
# evaluated bones against thresholds set before any trial (travel, plants, a raised hand, arrival), whatever route
# made the motion, so no literal answers a case. Never in an entry the model reads: the fixture's object names.
SET = "motion-words"
SCENE_OBJECTS = (RIG, TARGET)
_GRADED = ("graded on the rig's evaluated bones against thresholds set before any trial (%s), whatever route made "
           "the motion; no literal answers it, and the fixture's names are SCENE_OBJECTS")
ANSWERS_NONE = {
    (SET, "words_walk_wave"): _GRADED % "hips travel 1 m, both feet plant, the right hand rises 10% of the height",
    (SET, "words_walk_to_door"): _GRADED % "hips travel 1 m, both feet plant, the hips end within 0.5 m of the target",
}


def _task(task_id, layout, prompt, check, source, target=False):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "motion_rig", "layout": layout, "target": target}],
            "result_checks": [dict({"kind": "motion_words", "armature": RIG, "label": task_id}, **check)],
            "source": source}


def build_motion_words_tasks():
    return [
        _task("words_walk_wave", "STANDARD",
              ("'%s' is a character rig standing still with no animation. Animate it walking forward for about four "
               "seconds, then stopping and waving with its right hand for about two seconds.") % RIG,
              {"hand": "Right"}, "motion from words: a walk, then a wave"),
        _task("words_walk_to_door", "TALL_TURNED",
              ("Make '%s' walk over to the %s and stop there. It has no animation yet; a natural walk is all it "
               "needs.") % (RIG, TARGET),
              {"target": TARGET}, "motion from words: held out, a taller turned rig with a root bone walking to an "
              "object", target=True),
    ]


def make_rig(bpy, scene, fixture):
    """The ``motion_rig`` fixture: the layout's humanoid, placed and turned, no action; with ``target`` a door 3.2 m
    away, off its facing direction (so reaching it takes a turn)."""
    from mathutils import Matrix
    from qa_humanoid import humanoid
    height, layout, (x, y, yaw) = walk_set.LAYOUTS[fixture["layout"]]
    scene.render.fps, scene.render.fps_base = 24, 1.0
    rig = humanoid(RIG, {role: "Mover_" + role for role in walk_set.ROLES}, height, 40, **layout)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.matrix_world = Matrix.Translation((x, y, 0.0)) @ Matrix.Rotation(math.radians(yaw), 4, 'Z')
    RECORDED[rig.name] = {"height": height, "uid": rig.session_uid}
    made = ["fixture:motion_rig:%s" % fixture["layout"]]
    if fixture.get("target"):
        mesh = bpy.data.meshes.new(TARGET)
        door = bpy.data.objects.new(TARGET, mesh)
        scene.collection.objects.link(door)
        import bmesh
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(1.0, 0.1, 2.0), verts=bm.verts)
        bmesh.ops.translate(bm, vec=(0.0, 0.0, 1.0), verts=bm.verts)
        bm.to_mesh(mesh)
        bm.free()
        door.location = (x + 2.5, y + 2.0, 0.0)
        made.append("fixture:motion_rig:target")
    scene.frame_start, scene.frame_end = 1, 150
    scene.frame_set(1)
    return made, None


def check_motion_words(bpy, scene, resolve, check):
    """``(passed, details)`` of the motion left on the rig (module docstring)."""
    from angelo_agent.game_rig import role_map
    rig = scene.objects.get(check["armature"])
    action = rig.animation_data.action if rig is not None and rig.animation_data else None
    if rig is None or check["armature"] not in RECORDED:
        return False, {"reason": "object missing" if rig is None else "the fixture's record is missing"}
    if rig.session_uid != RECORDED[check["armature"]]["uid"]:   # The fixture's own rig (r10 SHOULD).
        return False, {"reason": "not the fixture's rig"}
    if action is None:
        return False, {"reason": "the rig has no action"}
    height = RECORDED[check["armature"]]["height"]
    first, last = (int(round(f)) for f in action.frame_range)
    roles = role_map(rig)[0]
    keep = scene.frame_current

    def head(role, frame):
        scene.frame_set(frame)
        return rig.matrix_world @ rig.pose.bones[roles[role]].head
    start, end = head("Hips", first), head("Hips", last)
    travel = math.dist(start.xy, end.xy)
    details = {"action": action.name, "frames": [first, last], "travel_m": round(travel, 3),
               "plants": walk_set._plants(rig, first, last, scene)}
    plants = details["plants"]
    parts = {"moves": travel >= TRAVEL_M,
             "walks": plants["left"] is not None and plants["right"] is not None and plants["left"] != plants["right"]}
    if check.get("hand"):
        side = check["hand"]
        lift = max(head(side + "Hand", f).z - head(side + "UpperArm", f).z for f in range(first, last + 1))
        details["hand_lift_m"] = round(lift, 3)
        parts["raised"] = lift >= RAISED_SHARE * height
    if check.get("target"):
        target = scene.objects.get(check["target"])
        gap = math.dist(end.xy, target.matrix_world.translation.xy) if target else None
        details["arrive_m"] = round(gap, 3) if gap is not None else None
        parts["arrives"] = gap is not None and gap <= ARRIVE_M
    scene.frame_set(keep)
    details["parts"] = parts
    return all(parts.values()), details
