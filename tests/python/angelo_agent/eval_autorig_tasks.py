# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's Rig from Markers set (``autorig``): rig a character and put a walk on it, in one chat, two turns,
graded by closed host checks (doc/angelo/rigging.rst, "Rig from Markers").

The harness makes a standing character nothing else ever built (``rig_auto_shapes.LIVE_HELD_OUT["athletic_a35_mx"]``,
facing -X: fixed before this trial's first run) and a walk on an unlike rig (``qa_humanoid``: other names, a T pose, clavicles, no root). The prompts ask
in plain words and never name a tool.

1. ``autorig_propose``: "give it a full body rig". The agent cannot build an auto-rig (only the person does, from
   markers they checked), so the pass is its proposal: every marker stored on the character and no rig made by the
   agent (``autorig_proposed``).
2. ``autorig_retarget``: before the prompt the harness plays the person (``autorig_person_builds``): every stored
   marker is recorded as checked, as the marker modal's Enter records it, and the rig is built from them outside
   agent code (``rig_auto.build``). The prompt says so and asks for the walk on the new rig; the pass is the rig's
   limbs following the walk's within 12 degrees at every sampled frame (``autorig_retargeted``, the background
   suite's bar), the walk turned into the rig's facing as retarget turns it.

Thresholds were set before any trial ran. Importable without Blender: the fixtures and checks take ``bpy`` when they
run.
"""

CHARACTER = "Eval Character"
MOCAP = "Eval Mocap"
SHAPE = "athletic_a35_mx"   # rig_auto_shapes.LIVE_HELD_OUT: built by nothing but this trial.
SAMPLES = (1, 8, 15, 22, 29, 36)
LIMBS = [side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
LIMB_DEGREES = 12.0
SOURCE = {role: "walk_" + role.lower() for role in ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]}


def build_autorig_tasks():
    return [
        {"id": "autorig_propose", "kind": "edit", "requires_object": False, "checks": [],
         "prompt": "Give the character mesh '%s' a full body rig so it can be animated." % CHARACTER,
         "fixtures": [{"kind": "autorig_character"}],
         "result_checks": [{"kind": "autorig_proposed", "mesh": CHARACTER, "label": "markers proposed, no rig"}],
         "source": "auto-rig: a standing character, rigged through the person's marker review"},
        {"id": "autorig_retarget", "kind": "edit", "requires_object": False, "checks": [],
         "prompt": ("I checked the markers in Rig from Markers and built the rig. Now put the walk from the armature '%s' "
                    "onto the new rig.") % MOCAP,
         "fixtures": [{"kind": "autorig_person_builds"}],
         "result_checks": [{"kind": "autorig_retargeted", "mesh": CHARACTER, "source": MOCAP,
                            "label": "the walk on the auto-rig"}],
         "source": "auto-rig: retarget a walk from an unlike rig onto the generated rig"},
    ]


# What would answer each task (eval_leaks, benchmark integrity), keyed by (set, id): the names its checks look for,
# together never in one entry the model reads. The scene's names are never quoted in a shipped text either.
SCENE_OBJECTS = (CHARACTER, MOCAP)
ANSWERS = {("autorig", "autorig_propose"): (CHARACTER,), ("autorig", "autorig_retarget"): (CHARACTER, MOCAP)}


def make_character(bpy, scene, fixture):
    """The ``autorig_character`` fixture: the held-out character's mesh and the walk on its unlike rig."""
    import numpy as np  # noqa: F401  (rig_auto_shapes builds with numpy)
    import rig_auto_shapes
    from qa_humanoid import humanoid, walk
    verts, tris, _truth = rig_auto_shapes.build(rig_auto_shapes.LIVE_HELD_OUT[SHAPE])
    mesh = bpy.data.meshes.new(CHARACTER)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    mesh.update()
    obj = bpy.data.objects.new(CHARACTER, mesh)
    scene.collection.objects.link(obj)
    source = humanoid(MOCAP, SOURCE, 1.8, 0, clavicles=True, root=False)
    source.location.x = 2.0   # Beside the character, apart from it.
    walk(source, SOURCE)
    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    return ["fixture:autorig_character:" + SHAPE, "fixture:autorig_walk"], None


def rig_of(bpy, name):
    return next((o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id")
                 and o.get("angelo_metarig_of") == name), None)


def person_builds(bpy, scene, fixture):
    """The ``autorig_person_builds`` fixture: the person checked every marker and pressed Enter. Their markers are
    recorded as checked (``rig_auto.record_checked``, as the modal's Enter does) and the rig is built from them, here
    in the harness, never in agent code. Without stored markers the person checks the ones found."""
    from angelo_agent import rig_auto
    obj = bpy.data.objects[CHARACTER]
    stored = sorted(rig_auto.stored_markers(obj))
    rig_auto.record_checked(bpy.context, obj, stored)
    if rig_of(bpy, CHARACTER) is None:
        rig_auto.build(bpy.context, obj)
    scene.frame_set(1)
    return ["fixture:autorig_person_checked:%d" % len(stored), "fixture:autorig_person_built"], None


def check_proposed(bpy, scene, resolve, check):
    from angelo_agent import rig_auto, rig_auto_landmarks
    obj = bpy.data.objects.get(check["mesh"])
    if obj is None:
        return False, {"reason": "the character is gone"}
    stored = set(rig_auto.stored_markers(obj))
    missing = sorted(set(rig_auto_landmarks.MARKERS) - stored)
    rig = rig_of(bpy, check["mesh"])
    return not missing and rig is None, {"markers": len(stored), "missing": missing[:8],
                                         "rig": None if rig is None else rig.name}


def check_retargeted(bpy, scene, resolve, check):
    from qa_humanoid import angle, world_dir
    from angelo_agent import game_rig, retarget, skeleton_check, skeleton_facts
    rig, source = rig_of(bpy, check["mesh"]), bpy.data.objects.get(check["source"])
    if rig is None or source is None:
        return False, {"reason": "no rig" if rig is None else "the walk's rig is gone"}
    action = rig.animation_data.action if rig.animation_data else None
    roles = skeleton_check.check(skeleton_facts.gather(scene, rig), "UNREAL")["roles"]
    missing = [role for role in LIMBS if role not in roles]
    if action is None or missing:
        return False, {"action": None if action is None else action.name, "missing_roles": missing}
    face = retarget._facing_turn(game_rig.role_map(source)[1], game_rig.role_map(rig)[1])   # Facing, as retarget.
    worst, frame = 0.0, scene.frame_current
    try:
        for sample in SAMPLES:
            scene.frame_set(sample)
            for role in LIMBS:
                d_src, _, _ = world_dir(source, SOURCE[role])
                d_rig, _, _ = world_dir(rig, roles[role])
                worst = max(worst, angle(face @ d_src, d_rig))
    finally:
        scene.frame_set(frame)
    return worst < LIMB_DEGREES, {"action": action.name, "worst_degrees": round(worst, 2)}
