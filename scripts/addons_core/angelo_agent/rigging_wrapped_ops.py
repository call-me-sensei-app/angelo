# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rigging operators as typed wrapped operations (doc/angelo/wrapped_ops.rst; doc/angelo/rigging.rst, "Owed").

Plain data and plain functions, no Blender: ``wrapped_ops.registry()`` imports this module to register
``WRAPPED_OPS``. Each declaration wraps one operator of ``rigging_ops`` or ``ik_controls``; its parameters are a
closed JSON Schema whose names are the operator's own properties.

* **Not wrapped**: ``angelo.export_action_clips`` writes files (the picked file and clips beside it). The pattern has
  no output-path parameter yet, so it stays the person's, from its save browser, until one exists and a break-it
  review passes it.
* **measure**, **input_bound** and **cost** (``wrapped_op_cost``): a measure counts the call's work as ``bones`` (every
  bone of every staged rig, summed) and ``frames`` (the frames it steps, times its passes over them); ``input_bound``
  is the bench grid's largest cell, past which a call is refused, never extrapolated; ``cost`` holds the operator's
  calibrated seconds per bone, per frame and per bone-frame (``COSTS``). The runner adds what it measures live
  (snapshots, ID scans, one stage evaluation per stepped frame) and admits the call against what the program's turn
  has left. The bakes refuse a program holding any other object (each frame step evaluates all of them). No
  Background Job kind exists for these bakes; over the turn a call is refused with nothing to shrink in its
  parameters (a shorter action or a smaller rig is the person's step).
* **target_property**: the armature the operation acts on is the program operation's ``target`` (a handle); the
  runner passes its staged copy's name in this property. Retarget's ``source`` is a read handle, staged and checked
  unchanged.
* **checks** read the runner's before/after snapshots: the rig facts of Part E revision 7 (``SNAPSHOT_FACTS``). A fact
  a snapshot lacks is reported ``unknown`` (never a pass).
"""

SNAPSHOT_FACTS = {   # Part E revision 7's rig facts (v210-features, 2026-11-18), names as agreed.
    "objects": "{name: {'type', 'digest', 'parent', 'collections'}}: every object; its data digest (never the frame)",
    "actions": "{name: {'digest', 'users'}}: every action",
    "collections": "[name]: every collection",
    "armatures": "{name: {'bones', 'constraints'}}: each armature's bone and pose-constraint counts",
}

PROVISIONAL_TIMINGS = "linux-vm c2d-highcpu-56, 2026-11-18, v210-rigging timings.json"

ARMATURE_NAME = {"type": "string", "minLength": 1, "maxLength": 63}
READ_ARMATURE = dict(ARMATURE_NAME, handle={"object_type": "ARMATURE", "role": "read"})   # Staged, passed by name.
# World positions within the native kinds' coordinate limit (action_context): a float near float32's limit would
# clamp into the operator's property and drive the solver off to infinity (break-it S5).
VECTOR = {"type": "array", "items": {"type": "number", "minimum": -100000, "maximum": 100000}, "minItems": 3,
          "maxItems": 3}


def _schema(properties, required=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(required)}


def _identity(schema):
    return {name: name for name in schema["properties"]}


def _check(name, ok, why):
    return {"check": name, "status": "unknown" if ok is None else ("pass" if ok else "fail"), "why": why}


def _fact(snapshot, key):
    return snapshot.get(key) if isinstance(snapshot, dict) else None


def _unchanged(name, before, after, label):
    objects_b, objects_a = _fact(before, "objects"), _fact(after, "objects")
    if objects_b is None or objects_a is None or name not in objects_b:
        return _check(label, None, "the snapshot lacks %r's digest" % name)
    return _check(label, objects_a.get(name, {}).get("digest") == objects_b[name].get("digest"),
                  "%s is read, never changed" % name)


def _new_actions(before, after):
    actions_b, actions_a = _fact(before, "actions"), _fact(after, "actions")
    if actions_b is None or actions_a is None:
        return None
    return sorted(set(actions_a) - set(actions_b))


def _same_objects(before, after, label):
    objects_b, objects_a = _fact(before, "objects"), _fact(after, "objects")
    if objects_b is None or objects_a is None:
        return _check(label, None, "the snapshot lacks the objects")
    return _check(label, set(objects_a) == set(objects_b), "no object is added or removed")


def retarget_checks(parameters, before, after):
    new = _new_actions(before, after)
    return [_unchanged(parameters["source"], before, after, "source_unchanged"),
            _check("one_new_action", None if new is None else len(new) == 1, "the target gets one new action"),
            _same_objects(before, after, "no_objects_added")]


def game_rig_checks(parameters, before, after):
    objects_b, objects_a = _fact(before, "objects"), _fact(after, "objects")
    added = None if objects_b is None or objects_a is None else sorted(set(objects_a) - set(objects_b))
    armatures = None if added is None else [n for n in added if objects_a[n].get("type") == "ARMATURE"]
    collections = (None if _fact(before, "collections") is None or _fact(after, "collections") is None
                   else sorted(set(after["collections"]) - set(before["collections"])))
    return [_unchanged(parameters["source"], before, after, "control_rig_unchanged"),
            _check("one_game_rig", None if armatures is None else len(armatures) == 1, "one new armature"),
            _check("one_collection", None if collections is None else len(collections) == 1,
                   "the game rig and its meshes in one new collection")]


def edits_one_armature(parameters, before, after):
    """The operation edits the armature it names and adds no object."""
    objects_b, objects_a = _fact(before, "objects"), _fact(after, "objects")
    others = (None if objects_b is None or objects_a is None else
              [n for n in objects_b if n != parameters["armature"]
               and objects_a.get(n, {}).get("digest") != objects_b[n].get("digest")])
    return [_same_objects(before, after, "no_objects_added"),
            _check("only_the_armature", None if others is None else not others, "no other object changes")]


def _counts(snapshot, name):
    armatures = _fact(snapshot, "armatures")
    return None if armatures is None or name not in armatures else armatures[name]


def ik_add_checks(parameters, before, after):
    b, a = _counts(before, parameters["armature"]), _counts(after, parameters["armature"])
    grew = None if b is None or a is None else (a.get("bones", 0) > b.get("bones", 0)
                                                 and a.get("constraints", 0) > b.get("constraints", 0))
    return edits_one_armature(parameters, before, after) + [
        _check("controls_added", grew, "effectors, poles and their constraints added to the armature")]


def ik_fk_checks(parameters, before, after):
    b, a = _counts(before, parameters["armature"]), _counts(after, parameters["armature"])
    same = None if b is None or a is None else (a.get("bones") == b.get("bones")
                                                 and a.get("constraints") == b.get("constraints"))
    return edits_one_armature(parameters, before, after) + [
        _check("no_bones_or_constraints_added", same, "the switch changes influences and keys only")]


def auto_rig_propose_checks(parameters, before, after):
    """Proposing rigs nothing: no object (no metarig, no rig) is added, no armature changes, the mesh's data is as it
    was and no other object changes. The markers are a property of the mesh object (never its data), which the person
    checks in Rig from Markers before anything is built."""
    armatures_b, armatures_a = _fact(before, "armatures"), _fact(after, "armatures")
    same = None if armatures_b is None or armatures_a is None else armatures_a == armatures_b
    objects_b, objects_a = _fact(before, "objects"), _fact(after, "objects")
    others = (None if objects_b is None or objects_a is None else
              [n for n in objects_b if n != parameters.get("mesh") and objects_a.get(n) != objects_b[n]])
    return [_same_objects(before, after, "nothing_rigged"),
            _check("no_armature_changed", same, "no armature is added or changed"),
            _unchanged(parameters.get("mesh", ""), before, after, "mesh_unchanged"),
            _check("only_the_mesh", None if others is None else not others,
                   "no other object's data, parent or collections change")]


def _frames(action):
    return int(round(action.frame_range[1] - action.frame_range[0])) + 1 if action is not None else 0


def _played_frames(obj):
    """The frames of every Action ``obj`` plays: its active one and each NLA strip's, once each (as
    ``rig_edit.played_actions`` steps them, muted and stashed strips included)."""
    data = obj.animation_data
    if data is None:
        return 0
    actions = [data.action] if data.action else []
    for track in data.nla_tracks:
        actions += [strip.action for strip in track.strips if strip.action and strip.action not in actions]
    return sum(_frames(action) for action in actions)


def _bones(objects):
    """Every bone of every armature the program staged for this call (at least one): each is staged, snapshotted and
    role-mapped, so the work is their sum, never the largest rig's (break-it M1-R3)."""
    return max(1, sum(len(obj.data.bones) for obj in objects["staged"] if obj.type == "ARMATURE"))


def _constraints(objects):
    """Every constraint of every staged rig (its pose bones' and its own): each one the call's writes make every
    evaluation solve. Timed live; bounded by the grid's largest stack, since the calibrated terms were fitted on
    rigs no heavier (break-it M1-R4)."""
    return sum(len(obj.constraints) + sum(len(bone.constraints) for bone in obj.pose.bones)
               for obj in objects["staged"] if obj.type == "ARMATURE" and obj.pose is not None)


def _only_its_armatures(objects):
    others = sorted(obj.name for obj in objects["stage"] if obj not in objects["staged"])
    if others:
        raise ValueError("it steps through every frame, and each step evaluates every object in the program: run it "
                         "in a program of its own, with only its armatures (this one also holds %s)"
                         % ", ".join(others[:3]))


def needs_ik(parameters, ik_limbs, roles):
    """Whether the bake needs IK controls the target lacks: IK limbs on a rig with none (it would bake FK), or
    planting feet no IK limb ends at (retarget's own rule, ``skeleton_profiles.adds_foot_ik``; ``roles`` None: not a
    humanoid, which retarget refuses with its own reason)."""
    from .skeleton_profiles import adds_foot_ik
    if parameters.get("limbs") == "IK" and not ik_limbs:
        return True
    return bool(parameters.get("plant_feet")) and roles is not None and adds_foot_ik(ik_limbs, roles)


def _lacks_ik(target, parameters):
    if not (parameters.get("plant_feet") or parameters.get("limbs") == "IK"):
        return False
    from . import ik_controls
    from .game_rig import role_map
    from .rig_edit import RigError
    try:
        roles = role_map(target)[0]
    except RigError:
        roles = None
    return needs_ik(parameters, ik_controls.limbs(target), roles)


def _can_take_ik(target):
    """Whether ``ik_controls.add_ik_controls`` would take ``target`` (``ik_controls.can_add``); its refusal's reason,
    in the model's English, is kept on the function for the message."""
    from . import ik_controls
    from .rig_edit import RigError
    try:
        ik_controls.can_add(target)
        return True
    except RigError as error:
        code, bones = error.args[0], ", ".join(str(n) for n in error.args[1:4])
        _can_take_ik.reason = ("its own constraints drive %s" % bones if code == "constrained"
                               else "it has no arm or leg chains" if code == "no_limbs" else str(code))
        return False


def bake_measure(objects):
    """``bones`` (every staged rig's) and ``frames``: the source's active Action, the one retarget steps, times its
    passes over it (plant_feet steps every frame twice more; break-it N6: the target's own clip is never stepped).
    Only its own armatures may be in the program: each frame step evaluates everything staged."""
    _only_its_armatures(objects)
    parameters = objects.get("parameters") or {}
    if _lacks_ik(objects["target"], parameters):
        # Retarget would add IK controls first, an Edit Mode change a program's stage cannot make (Mac 2 audit PB-02).
        if not _can_take_ik(objects["target"]):   # Its own controls drive its legs (Rigify): no IK to add (Codex r9).
            raise ValueError("planting feet or IK limbs needs Angelo's IK controls, which this rig cannot take (%s): "
                             "bake it with plant_feet off and limbs='FK'" % _can_take_ik.reason)
        raise ValueError("planting feet or IK limbs needs IK controls on the target, which a program cannot add while "
                         "it bakes: add them first with bpy.ops.angelo.add_ik_controls in a script of its own (the "
                         "person: + menu > Rig > IK controls), then bake again")
    passes = 3 if parameters.get("plant_feet") else 1
    named = dict(objects["handles"], **{objects["target"].name: objects["target"]})   # Staged names (the parameters').
    source = named.get(parameters.get("source"), objects["target"])
    action = source.animation_data.action if source is not None and source.animation_data else None
    return {"bones": _bones(objects), "frames": _frames(action) * passes, "constraints": _constraints(objects)}


def root_motion_measure(objects):
    """``bones`` and ``frames``: every frame of every Action the rig plays, refused before it bakes when NLA strips
    play some: root motion edits each played Action, and a program commits only the active one (break-it round 2)."""
    _only_its_armatures(objects)
    data = objects["target"].animation_data
    if data is not None and any(strip.action for track in data.nla_tracks for strip in track.strips):
        raise ValueError("its NLA strips (stashed tracks too) play Actions a program would not carry back: remove or "
                         "bake the NLA strips first, or run Root Motion from the Rig menu")
    return {"bones": _bones(objects), "frames": _played_frames(objects["target"]), "constraints": _constraints(objects)}


def pose_measure(objects):
    """``bones``: every staged rig's (the posed one's role map and solve; the snapshots of any other); no frames."""
    return {"bones": _bones(objects), "frames": 0, "constraints": _constraints(objects)}


def pose_price(view):
    """Extra seconds Pose Body spends on a rig whose own controls drive its role bones (control probing plus
    worst-case multi-pass writes, IK snaps, restores and read-backs); 0.0 on plain or Angelo-IK-only rigs, which
    ``COSTS`` already covers (Codex r26 SHOULD 1, r27 SHOULD 2)."""
    from . import body_pose, body_pose_turn, ik_controls, rig_drive
    from .game_rig import role_map
    from .rig_edit import RigError
    target = view["target"]
    if getattr(target, "type", None) != "ARMATURE" or target.pose is None:
        return 0.0
    has_drivers = bool(target.animation_data and target.animation_data.drivers)
    if not has_drivers and not any(pb.constraints for pb in target.pose.bones):
        return 0.0
    try:
        roles = role_map(target)[0]
    except RigError:
        return 0.0
    names = [bone for role, bone in roles.items() if role != "Root"]
    if not body_pose._own_driven(target, names):
        return 0.0
    params = view.get("parameters") or {}
    role_of = {"HIPS": "Hips", "HEAD": "Head", "LEFT_HAND": "LeftHand", "RIGHT_HAND": "RightHand",
               "LEFT_FOOT": "LeftFoot", "RIGHT_FOOT": "RightFoot"}
    asked_roles = {role_of[t] for t in (params.get("targets") or ()) if t in role_of}
    if params.get("pin_feet", True):
        asked_roles |= {"LeftFoot", "RightFoot"}
    asked_bones = {roles[r] for r in asked_roles if r in roles}
    has_snapped = any(limb["end"] in asked_bones
                      and any(c.influence > 0.0 for c in ik_controls.switches(target, limb))
                      for limb in ik_controls.limbs(target))
    passes, extra = body_pose_turn.write_budget(len(asked_bones), snapped=has_snapped, keyed=False)
    height = max(target.dimensions.z, 0.1)
    managed = body_pose._managed(target, names)
    evaluation = rig_drive.evaluation_seconds(target)
    return 1.6 * rig_drive.seconds(target, names, passes, height, managed, evaluation, extra_updates=extra)


def _receipt(after):
    return {"actions": len(_fact(after, "actions") or ()), "objects": len(_fact(after, "objects") or ())}


RETARGET = _schema({
    "source": READ_ARMATURE, "target": ARMATURE_NAME,
    "root_motion": {"enum": ["KEEP", "IN_PLACE", "ROOT"], "default": "KEEP"},
    "limbs": {"enum": ["FK", "IK"], "default": "FK"},
    "plant_feet": {"type": "boolean", "default": False}, "limits": {"type": "boolean", "default": True}},
    required=("source", "target"))
GAME_RIG = _schema({"source": ARMATURE_NAME, "target_engine": {"enum": ["GODOT", "UNITY", "UNREAL"],
                                                               "default": "UNREAL"}}, required=("source",))
ROOT_MOTION = _schema({"armature": ARMATURE_NAME, "mode": {"enum": ["ROOT", "IN_PLACE"], "default": "ROOT"},
                       "yaw": {"type": "boolean", "default": False}}, required=("armature",))
IK_ADD = _schema({
    "armature": ARMATURE_NAME,
    "limb": {"enum": ["ALL", "ARMS", "LEGS", "AUTO"], "default": "ALL"},
}, required=("armature",))
IK_FK = _schema({
    "armature": ARMATURE_NAME,
    "mode": {"enum": ["IK", "FK"], "default": "IK"},
    "limb": {"enum": ["ALL", "ARMS", "LEGS"], "default": "ALL"},
    "snap": {"type": "boolean", "default": True},
    "key": {"type": "boolean", "default": False},
    "bake_range": {"type": "boolean", "default": False},
    "frame_start": {"type": "integer", "minimum": -100000, "maximum": 100000, "default": 1},
    "frame_end": {"type": "integer", "minimum": -100000, "maximum": 100000, "default": 24},
    "step": {"type": "integer", "minimum": 1, "maximum": 60, "default": 1},
    "hide_inactive_ik": {"type": "boolean", "default": False},
}, required=("armature",))
PROPOSE = _schema({
    "mesh": {"type": "string", "minLength": 1, "maxLength": 63},
    # rig_auto_review.given_markers reads it: marker names (rig_auto_landmarks.MARKERS) to world [x, y, z].
    "markers": {"type": "string", "maxLength": 4096, "default": "",
                "description": "JSON object: marker name to a world position [x, y, z] where the agent saw that joint "
                               "(on a render); the person checks every marker before anything is built"}},
    required=("mesh",))
POSE = _schema({
    "armature": ARMATURE_NAME,
    "targets": {"type": "array", "uniqueItems": True, "minItems": 1, "items": {
        "enum": ["HIPS", "HEAD", "LEFT_HAND", "RIGHT_HAND", "LEFT_FOOT", "RIGHT_FOOT"]}},
    "hips": VECTOR, "head": VECTOR, "left_hand": VECTOR, "right_hand": VECTOR, "left_foot": VECTOR,
    "right_foot": VECTOR,
    "pin_feet": {"type": "boolean", "default": True}, "limits": {"type": "boolean", "default": True},
    "balance": {"type": "boolean", "default": True}}, required=("armature", "targets"))

# Time (wrapped_op_cost, doc/angelo/wrapped_ops.rst "Time"): each enabled kind's calibrated terms and the grid's
# largest cell, fitted by tests/python/angelo_agent/wrapped_cost_fit.py from the bench grid
# (benchmark_blender_wrapped_op_bounds.py) on the Linux and Windows VMs, every trial kept; test_native_wrapped_op_cost
# recomputes them from the committed runs and fails on any difference.
COSTS = {
    "rig_retarget": {"cost": {"fixed": 0.3122, "per_bone": 0.0, "per_frame": 0.01101, "per_bone_frame": 1.419e-05,
                              "reference_s": 0.003518, "margin": 1.5},
                     "bound": {"bones": 2048, "frames": 2000, "constraints": 192}},
    "root_motion_extract": {"cost": {"fixed": 0.03807, "per_bone": 0.0, "per_frame": 0.0,
                                     "per_bone_frame": 4.274e-05, "reference_s": 0.003518, "margin": 1.5},
                            "bound": {"bones": 1024, "frames": 2000, "constraints": 176}},
    "body_pose": {"cost": {"fixed": 0.02542, "per_bone": 0.0, "per_frame": 0.0, "per_bone_frame": 0.0,
                           "reference_s": 0.003518, "margin": 1.5},
                  "bound": {"bones": 1024, "constraints": 176}},   # It steps no frame.
}
GAME_RIG_BOUND = {"bone_frames": 66000}   # Operator-only, measured before the runner; the game rig is not enabled.


def game_rig_measure(objects):
    """``bone_frames``: its bones times every frame it bakes (the game rig is not an enabled kind)."""
    _only_its_armatures(objects)
    return {"bone_frames": _bones(objects) * max(1, _played_frames(objects["target"]))}

WRAPPED_OPS = (
    dict(kind="rig_retarget", operator="angelo.retarget_animation", source="angelo", target="ARMATURE",
         mode="OBJECT", parameters=RETARGET, map=_identity(RETARGET), target_property="target", reads_only=False,
         creates=None,
         new_ids={"ACTION"}, mutates={"animation", "pose", "pose_constraints"},
         input_bound=COSTS["rig_retarget"]["bound"], cost=COSTS["rig_retarget"]["cost"], measure=bake_measure,
         checks=retarget_checks, receipt=_receipt, guide="rigging"),
    dict(kind="game_rig_make", operator="angelo.make_game_rig", source="angelo", target="ARMATURE", mode="OBJECT",
         parameters=GAME_RIG, map=_identity(GAME_RIG), target_property="source", reads_only=False,
         creates={"object_with_children"},
         new_ids={"ARMATURE", "ACTION", "COLLECTION", "MESH"}, mutates=set(),
         input_bound=GAME_RIG_BOUND, measure=game_rig_measure, checks=game_rig_checks, receipt=_receipt,
         guide="rigging"),
    dict(kind="root_motion_extract", operator="angelo.extract_root_motion", source="angelo", target="ARMATURE",
         mode="OBJECT", parameters=ROOT_MOTION, map=_identity(ROOT_MOTION), target_property="armature",
         reads_only=False, creates=None,
         mutates={"animation", "pose"}, input_bound=COSTS["root_motion_extract"]["bound"],
         cost=COSTS["root_motion_extract"]["cost"], measure=root_motion_measure,
         checks=edits_one_armature, receipt=_receipt, guide="rigging"),
    dict(kind="ik_controls_add", operator="angelo.add_ik_controls", source="angelo", target="ARMATURE",
         mode="OBJECT", parameters=IK_ADD, map=_identity(IK_ADD), target_property="armature", reads_only=False,
         creates=None,
         mutates={"armature", "pose"}, input_bound=None, checks=ik_add_checks, guide="rigging"),
    dict(kind="ik_fk_set", operator="angelo.set_ik_fk", source="angelo", target="ARMATURE", mode="OBJECT",
         parameters=IK_FK, map=_identity(IK_FK), target_property="armature", reads_only=False, creates=None,
         mutates={"pose", "animation"},
         input_bound=None, checks=ik_fk_checks, guide="rigging"),
    # Finding the joints evaluates the mesh once and measures at most 40 000 of its vertices plus 60 000 samples
    # (rig_auto_body.VERTEX_CAP), so past the evaluation and the area sampling its cost does not grow. Nearest-rank
    # p95 of 20 trials on the Linux lane VM (2026-11-27, native-autorig r11): 0.23 / 0.39 / 0.53 / 1.10 / 3.57 s at
    # 2.5k / 59k / 237k / 949k / 3.8M evaluated vertices, every size measured inside the shared turn budget, so no
    # input bound (Mac 1 and the Windows VM owed, as for the bakes). It never rigs: the person builds from the
    # markers in Rig from Markers.
    dict(kind="auto_rig_propose", operator="angelo.auto_rig_propose", source="angelo", target="MESH", mode="OBJECT",
         parameters=PROPOSE, map=_identity(PROPOSE), reads_only=False, creates=None, mutates={"properties"},
         input_bound=None, checks=auto_rig_propose_checks, guide="rigging"),
    dict(kind="body_pose", operator="angelo.pose_body", source="angelo", target="ARMATURE", mode="OBJECT",
         parameters=POSE, map=_identity(POSE), target_property="armature", reads_only=False, creates=None,
         mutates={"pose"},
         input_bound=COSTS["body_pose"]["bound"], cost=COSTS["body_pose"]["cost"], measure=pose_measure,
         price=pose_price, checks=edits_one_armature, guide="rigging"),
)
