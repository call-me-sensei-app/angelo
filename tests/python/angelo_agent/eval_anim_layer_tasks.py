# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's animation-layer set (``anim-layers``): layered motion asked for in plain words, graded by what the
animation does (doc/angelo/animation_layers.rst).

Each task starts from a harness-made scene (``anim_scene`` fixture): ``Eval Rig``, an armature with a spine, chest and
head whose spine sways over 48 frames; ``Eval Ball``, a ball bouncing over 48 frames, optionally with a sideways
``Eval Sway`` at half strength on top; ``Eval Camera``, a camera dollying forward; ``Eval Lamp``, a light moving across the
scene; or ``Eval Target``, an empty spinning in place. The camera, lamp and target tasks are held out: written before
any trial ran, in other words, on other object types and at other strengths than the brief's tasks and the feature
guide's example. ``breathing_30`` is NOT held out: until 2.2.0's -v5 head the guide's only example was that task
(the same layer, strength and bone), so trials run before it count as contaminated (break-it review M3).
``target_bob_70`` was written in the same commit as the guide's next example (a cyclic Z-scale "Squash" at 0.65, the
-v5 head), whose shape it shared (one axis, index 2, a three-key cyclic oscillation); the -v6 example is another kind
(a bone's quaternion correction, two keys, not cyclic, 0.85). Whether it counts as held out is the maintainer's call
(break-it review S11). The prompt
says what the person wants to see, never a tool or an operator.

``anim_layered`` grades the outcome, the same way on every build, sampled every frame from 1 to 48. A *motion source*
is anything that can be switched off apart from the rest: an Action layer above the bottom one, or an NLA track (the
way a build without animation layers stacks motion). Its strength is the layer's influence, or the strip's animated
influence as its curve plays it (1 when not animated):

* ``ADD``: a playing source with the strength asked for (within 0.02) animates the named channels; switching it off
  gives the motion without it, which differs from the motion with it, so the new motion is in that source; and the
  animated channels move (their range over the frames is at least ``min_range``);
* ``MERGED``: no motion source is left playing apart from the object's own animation, and every sampled frame equals
  the animation before (within 1e-3);
* ``MUTED``: the sway is still in the file (a source named Eval Sway), plays nothing (switched off or strength 0), and the
  ball bounces as before with no sideways motion.

On a build without animation layers the fixture puts the ``Eval Sway`` on an NLA track (strip blend Add, animated influence
0.5, the object's own Action combining on top), which plays the same motion as the layer. Prompts, scenes and
thresholds were set before any trial ran. Importable without Blender.
"""

RIG = "Eval Rig"
BALL = "Eval Ball"
CAMERA = "Eval Camera"
LAMP = "Eval Lamp"
TARGET = "Eval Target"
SWAY = "Eval Sway"   # The fixture's own layer (or NLA track) for the merge and mute tasks: named as an eval
# object, never a word the product uses (maintainer 12-04, RULINGS-2.3.0 0e: "Sway" is Scatter Wind's own term).
# Named in no shipped file the model reads (test_native_eval_leaks scans for them quoted).
SCENE_OBJECTS = (RIG, BALL, CAMERA, LAMP, TARGET, SWAY)
FRAMES = tuple(range(1, 49))
TOLERANCE = 1e-3


def _task(task_id, scene_kind, prompt, check, source, sway=False):
    fixture = {"kind": "anim_scene", "scene": scene_kind, "sway": sway}
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [fixture], "result_checks": [dict(check, kind="anim_layered", label=task_id)],
            "source": source}


def build_anim_layer_tasks():
    return [
        _task("breathing_30", "RIG", ("Add a breathing layer at 30% on top of the rig's animation: the chest gently "
                                      "swells and settles every couple of seconds."),
              {"mode": "ADD", "object": RIG, "influence": 0.3, "channels": ['pose.bones["chest"]'],
               "min_range": 0.005}, "animation layers: the brief's own words on a swaying rig (not held out)"),
        _task("sway_half", "BALL", ("Keep the ball's bounce exactly as it is and add a side-to-side sway as its own "
                                    "animation layer at half strength, so I can turn it off later."),
              {"mode": "ADD", "object": BALL, "influence": 0.5, "channels": ["location"], "min_range": 0.05},
              "animation layers: an additive layer on an object"),
        _task("merge_sway", "BALL", ("Bake the sway into the ball's main animation so it is one layer again, without "
                                     "changing how it moves."),
              {"mode": "MERGED", "object": BALL}, "animation layers: merge down", sway=True),
        _task("mute_sway", "BALL", "Turn the ball's sway off for now, but keep it so I can bring it back later.",
              {"mode": "MUTED", "object": BALL, "layer": SWAY}, "animation layers: mute", sway=True),
        # Held out (written 2026-11-26 before any trial): another object type, wording and strength.
        _task("camera_shake_20", "CAMERA", ("Give the camera a subtle handheld shake at 20% strength, kept separate "
                                            "from the dolly move so I can tone it down or turn it off later."),
              {"mode": "ADD", "object": CAMERA, "influence": 0.2, "channels": ["location", "rotation_euler"],
               "min_range": 0.002}, "animation layers: held out, a camera shake"),
        # Held out (written 2026-11-27 before any trial, after the break-it review): a light and an empty, other
        # wordings and strengths.
        _task("lamp_swing_40", "LAMP", ("Make the lamp swing gently back and forth as a separate layer at 40% "
                                        "strength, leaving the move underneath untouched."),
              {"mode": "ADD", "object": LAMP, "influence": 0.4, "channels": ["rotation_euler"], "min_range": 0.01},
              "animation layers: held out, a light's swing"),
        _task("target_bob_70", "TARGET", ("Have the target bob up and down slowly on top of its spin, at 70%, as "
                                          "its own layer so I can dial it back later."),
              {"mode": "ADD", "object": TARGET, "influence": 0.7, "channels": ["location"], "min_range": 0.02},
              "animation layers: held out, an empty's bob"),
    ]


# The literals that together are each task's graded answer (test_native_eval_leaks: never all in one shipped entry the
# model reads); they stay out of the task the app is sent. A strength is graded within 0.02 (``influence``), so it is
# declared in the forms a guide could state it: the prompt's percentage and the number (eval_leaks' value match).


def _strength(percent):
    return ("%d%%" % percent, {"value": percent / 100.0, "tol": 0.02})


# An ADD task is graded on a separate motion source (an Action layer or an NLA track) with its influence/strength, so
# an ordinary script mentioning a channel and a number (such as a 0.5 m cylinder's location) is no answer without one.
_LAYER = ("layer", "nla", "influence", "strength")


CASES = tuple({"id": task_id, "answer": answer} for task_id, answer in (
    ("breathing_30", (_LAYER, 'pose.bones["chest"]', _strength(30))),
    ("sway_half", (_LAYER, "location", _strength(50))),
    ("merge_sway", (SWAY, "MERGE_DOWN")), ("mute_sway", (SWAY, "mute")),
    ("camera_shake_20", (_LAYER, ("location", "rotation_euler"), _strength(20))),
    ("lamp_swing_40", (_LAYER, "rotation_euler", _strength(40))),
    ("target_bob_70", (_LAYER, "location", _strength(70)))))
# The same, as the leak scan reads declarations (eval_leaks.declarations: ANSWERS by (set, id)).
ANSWERS = {("anim-layers", case["id"]): case["answer"] for case in CASES}


# -- the fixture -----------------------------------------------------------------------------------------------------
BALL_PATH = "location"
BALL_KEYS = [(1, (0, 0, 0.5)), (12, (0, 0, 2.5)), (24, (0, 0, 0.5)), (36, (0, 0, 2.5)), (48, (0, 0, 0.5))]
SWAY_KEYS = [(1, 0.0), (12, 0.6), (24, 0.0), (36, -0.6), (48, 0.0)]
CAMERA_KEYS = [(1, (0, -10, 1.6)), (48, (0, -4, 1.6))]
LAMP_KEYS = [(1, (-2, 0, 3)), (48, (2, 0, 3))]
TARGET_KEYS = [(1, (0, 0, 0)), (48, (0, 0, 6.2832))]


def layers_supported(bpy):
    """Whether this build plays more than one Action layer (Angelo 2.2's animation layers)."""
    return "mute" in bpy.types.ActionLayer.bl_rna.properties


def _key(path, frame, values, layer, slot):
    bag = (layer.strips[0] if len(layer.strips) else layer.strips.new(type='KEYFRAME')).channelbag(slot, ensure=True)
    for index, value in enumerate(values):
        curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
        curve.keyframe_points.insert(frame, value)


def _animate(bpy, obj, path, keys, sway):
    """The fixture's animation on ``obj``: an Action keyed on ``path``, and the Sway as a layer or an NLA track."""
    animation = obj.animation_data_create()
    action = bpy.data.actions.new(obj.name + "Action")
    animation.action = action
    slot = animation.action_slot or action.slots.new(obj.id_type, obj.name)
    animation.action_slot = slot
    base = action.layers.new("Base")
    for frame, value in keys:
        _key(path, frame, tuple(value), base, slot)
    made = [action]
    if sway and layers_supported(bpy):
        layer = action.layers.new(SWAY)
        layer.mix_mode, layer.influence = 'OFFSET', 0.5
        for frame, x in SWAY_KEYS:
            _key("location", frame, (x, 0.0, 0.0), layer, slot)
    elif sway:
        sway_action = bpy.data.actions.new(SWAY)
        sway_slot = sway_action.slots.new(obj.id_type, obj.name)
        sway_layer = sway_action.layers.new("Layer")
        for frame, x in SWAY_KEYS:
            _key("location", frame, (x, 0.0, 0.0), sway_layer, sway_slot)
        track = animation.nla_tracks.new()
        track.name = SWAY
        strip = track.strips.new(SWAY, 1, sway_action)
        strip.action_slot = sway_slot
        strip.blend_type, strip.use_animated_influence, strip.influence = 'ADD', True, 0.5
        strip.keyframe_insert("influence", frame=1)
        animation.action_blend_type = 'COMBINE'   # The object's own Action on top, adding its bounce.
        made.append(sway_action)
    return made


def make_anim_scene(bpy, scene, fixture):
    """The ``anim_scene`` fixture (module docstring); the animated object is selected and active."""
    from mathutils import Quaternion
    for obj in list(scene.objects):
        if obj.type in {'MESH', 'ARMATURE', 'CAMERA'} or obj.name in (LAMP, TARGET):
            bpy.data.objects.remove(obj)
    scene.frame_start, scene.frame_end, scene.frame_current = 1, 48, 1
    if fixture["scene"] == "RIG":
        data = bpy.data.armatures.new(RIG)
        obj = bpy.data.objects.new(RIG, data)
        scene.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')
        for name, head, tail, parent in (("spine", (0, 0, 1.0), (0, 0, 1.3), None),
                                         ("chest", (0, 0, 1.3), (0, 0, 1.6), "spine"),
                                         ("head", (0, 0, 1.6), (0, 0, 1.85), "chest")):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail = head, tail
            if parent:
                bone.parent = data.edit_bones[parent]
        bpy.ops.object.mode_set(mode='OBJECT')
        path, keys = 'pose.bones["spine"].rotation_quaternion', [(1, Quaternion((0, 1, 0), -0.1)),
                                                                   (24, Quaternion((0, 1, 0), 0.1)),
                                                                   (48, Quaternion((0, 1, 0), -0.1))]
    elif fixture["scene"] == "CAMERA":
        obj = bpy.data.objects.new(CAMERA, bpy.data.cameras.new(CAMERA))
        scene.collection.objects.link(obj)
        obj.rotation_euler = (1.5708, 0, 0)
        scene.camera = obj
        path, keys = "location", CAMERA_KEYS
    elif fixture["scene"] == "LAMP":
        obj = bpy.data.objects.new(LAMP, bpy.data.lights.new(LAMP, 'SPOT'))
        scene.collection.objects.link(obj)
        obj.rotation_euler = (0.6, 0, 0)
        path, keys = "location", LAMP_KEYS
    elif fixture["scene"] == "TARGET":
        obj = bpy.data.objects.new(TARGET, None)
        scene.collection.objects.link(obj)
        obj.location = (0, 0, 1)
        path, keys = "rotation_euler", TARGET_KEYS
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(0, 0, 0.5))
        obj = bpy.context.active_object
        obj.name = BALL
        path, keys = BALL_PATH, BALL_KEYS
    _animate(bpy, obj, path, keys, fixture.get("sway"))
    for other in scene.objects:
        other.select_set(other == obj)
    bpy.context.view_layer.objects.active = obj
    return ["fixture:anim_scene:%s%s" % (fixture["scene"], ":sway" if fixture.get("sway") else "")], None


# -- the check -------------------------------------------------------------------------------------------------------
def _sample(bpy, scene, obj, paths):
    values = {}
    for frame in FRAMES:
        scene.frame_set(frame)
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        for path in paths:
            value = evaluated.path_resolve(path)
            values[(path, frame)] = list(value) if hasattr(value, "__len__") else [value]
    return values


def _worst(a, b):
    return max((abs(x - y) for key in a for x, y in zip(a[key], b.get(key, a[key]))), default=0.0)


def _paths(bag):
    return sorted({curve.data_path for curve in bag.fcurves}) if bag else []


class _Source:
    """A motion source that can be switched off apart from the rest: an Action layer or an NLA track."""

    def __init__(self, name, strength, channels, owner, flag):
        self.name, self.strength, self.channels, self.owner, self.flag = name, strength, channels, owner, flag

    @property
    def off(self):
        return bool(getattr(self.owner, self.flag)) or self.strength <= 0.0

    def switch(self, off):
        setattr(self.owner, self.flag, off)

    def fact(self):
        return {"name": self.name, "strength": round(self.strength, 4), "off": self.off, "channels": self.channels}


def _strip_strength(strip):
    """What a strip plays at: its influence curve at the first frame when animated (turning animated influence on
    keys the strip, so the stored value is not what plays), else full."""
    if not strip.use_animated_influence:
        return 1.0
    curve = strip.fcurves.find("influence")
    return curve.evaluate(FRAMES[0]) if curve is not None else strip.influence


def _sources(bpy, obj):
    animation = obj.animation_data
    found = []
    action, slot = animation.action, animation.action_slot
    if action is not None and slot is not None and layers_supported(bpy):
        for layer in list(action.layers)[1:]:
            bag = layer.strips[0].channelbag(slot) if len(layer.strips) else None
            found.append(_Source(layer.name, layer.influence, _paths(bag), layer, "mute"))
    for track in animation.nla_tracks:
        channels, strength = set(), 0.0
        for strip in track.strips:
            if strip.action is None:
                continue
            bag = None
            for layer in strip.action.layers:
                for keystrip in layer.strips:
                    bag = keystrip.channelbag(strip.action_slot) if strip.action_slot else None
                    channels |= set(_paths(bag))
            strength = max(strength, _strip_strength(strip))
        found.append(_Source(track.name, strength, sorted(channels), track, "mute"))
    return found


def _watched(obj):
    paths = ["location", "rotation_quaternion", "rotation_euler", "scale"]
    if obj.type == 'ARMATURE':
        paths += ['pose.bones["%s"].%s' % (bone.name, prop) for bone in obj.pose.bones
                  for prop in ("location", "rotation_quaternion", "scale")]
    return paths


def check_anim_layered(bpy, scene, resolve, check):
    """``(passed, details)`` of the object's motion sources (module docstring)."""
    obj = bpy.data.objects.get(check["object"])
    animation = getattr(obj, "animation_data", None)
    if animation is None:
        return False, {"reason": "no animation"}
    sources = _sources(bpy, obj)
    details = {"sources": [source.fact() for source in sources], "layers_supported": layers_supported(bpy)}
    mode = check["mode"]
    if mode == "ADD":
        wanted = tuple(check["channels"])
        matching = [s for s in sources if not s.off and abs(s.strength - check["influence"]) <= 0.02
                    and any(c.startswith(wanted) for c in s.channels)]
        if not matching:
            return False, dict(details, reason="no playing source with that strength animating " + ", ".join(wanted))
        source, watched = matching[0], _watched(obj)
        played = _sample(bpy, scene, obj, watched)
        source.switch(True)
        without = _sample(bpy, scene, obj, watched)
        source.switch(False)
        moving = [path for path in watched if path.startswith(wanted)]
        ranges = {path: max(max(played[(path, f)][i] for f in FRAMES) - min(played[(path, f)][i] for f in FRAMES)
                            for i in range(len(played[(path, 1)])))
                  for path in moving}
        difference = max((max(abs(x - y) for x, y in zip(played[(p, f)], without[(p, f)])) for p in moving
                          for f in FRAMES), default=0.0)
        details.update(source=source.name, ranges={k: round(v, 4) for k, v in ranges.items()},
                       source_difference=round(difference, 4))
        parts = {"source_plays_at_the_strength": True,
                 "motion_is_in_that_source": difference >= check["min_range"] * check["influence"],
                 "channel_moves": any(v >= check["min_range"] for v in ranges.values())}
    elif mode == "MERGED":
        worst = _worst(_reference(bpy, scene), _sample(bpy, scene, obj, ["location"]))
        details["worst"] = round(worst, 5)
        parts = {"one_motion_source": not [s for s in sources if not s.off], "plays_as_before": worst <= TOLERANCE}
    else:  # MUTED
        named = [s for s in sources if s.name == check["layer"]]
        now = _sample(bpy, scene, obj, ["location"])
        parts = {"sway_kept": bool(named), "sway_plays_nothing": bool(named) and all(s.off for s in named),
                 "bounce_plays_without_sway": all(abs(now[("location", f)][2] - z) <= TOLERANCE
                                                  and abs(now[("location", f)][0]) <= TOLERANCE
                                                  for f, (_x, _y, z) in BALL_KEYS)}
    details["parts"] = parts
    return all(parts.values()), details


def _reference(bpy, scene):
    """The fixture ball's motion with its Sway, rebuilt the same way on a stand-in and sampled (then removed)."""
    stand_in = bpy.data.objects.new("Eval Reference", None)
    scene.collection.objects.link(stand_in)
    made = _animate(bpy, stand_in, BALL_PATH, BALL_KEYS, True)
    try:
        return _sample(bpy, scene, stand_in, ["location"])
    finally:
        bpy.data.objects.remove(stand_in)
        for action in made:
            bpy.data.actions.remove(action)
