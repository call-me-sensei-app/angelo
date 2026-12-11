# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits on real rigs, in a background Blender (doc/angelo/rigging.rst, "Twist limits"; gap RG4 of the 2.2.0
add-on comparison: the auto-rig's joints were bounded in swing only).

A source walks with its forearms turned 120 degrees and its hands a further 50 about their own length, and its head
turned 100 degrees: past every body's range. On three unlike targets:

* **Mixamo-style** (procedural, other names, A pose, clavicles, a root): retargeted, every limited joint's twist on
  every frame lies within its range, while every limb still points where the source's does (5 degrees); the receipt
  names the forearms. With
  ``limits=False`` the forearm carries the source's twist (the clamp is what holds it). A range the person narrowed
  (forearm 20 degrees) is the one kept, and a forearm whose limit the person switched off carries the source's twist.
* **Rigify-generated** (Rigify's human metarig, generated): Set Twist Limits stores a range on each role bone; the
  arms and head are paired and held, and the retarget, written through Rigify's controls, leaves the evaluated
  deforming bones within their ranges with nothing left over in the receipt; the same bake onto a second Rigify rig
  without limits carries the turn (so the first one moved and was held).
* **Rig from Markers** (a held-out procedural character, A pose at 50 degrees, facing -X): the build stores the twist
  limits itself and its receipt says so; the panel lists the joints.

Also: Pose Body on a rig whose forearm is already turned past its range brings it back and the evaluated hand still
reaches; on a forearm whose wrist sits off its axis it leaves the twist as solved and names it, the hand still
reaching; Set Twist Limits run as a click runs it is one Undo step (range and role mark both gone); an artist's own IK
Y limit on an unmarked rig is the range where the forearm hangs from the upper arm itself and ignored with a twist bone
between. The retarget's time with and without the limits is recorded (``seconds``), not judged.

Run through ``run_native_suites.py --include test_blender_twist_limits``; check ``twist-limits.json`` for ``success``.
Expected to fail on b6edc4dae33: ``angelo.set_twist_limits`` and ``rig_twist`` do not exist there.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Euler, Quaternion, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-twist-limits-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
from qa_humanoid import FRAMES, angle, humanoid, walk, world_dir  # noqa: E402
import rig_auto_shapes  # noqa: E402
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "twist-limits.json"
SLACK = math.radians(0.5)    # Written values read back through Blender's own pose evaluation.
DRIVEN_SLACK = math.radians(3.0)   # Through a control rig's constraints (Rigify): the controls carry the pose.
SAMPLES = (1, 7, 14, 21, 28, 35)
LIMBS = [side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
EXPECTED = 65   # operator, source, Mixamo 7, Rigify 4, reversed, driven, invalid, native, settings 5, constrained
#                parent, seam read-back, Pose Body 6, clamp hierarchy, cross branch, cycle, joint bone, ORG- proof,
#                native swing-twist elbow, native spaces, refusal 2, visibility, bias, posing limits 3, posing
#                ownership 4, seam ends, read-back agreement, Undo, Clear Undo, cleanup Reset, oversized Reset, winding,
#                settle, references, markers 4
state = {"success": False, "checks": {}, "details": {}, "seconds": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


SOURCE = {role: "src_" + role.lower() for role in ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]}
MIXAMO = {role: "mixamorig:" + role for role in list(SOURCE) + ["Root"]}


def twisted_walk(src):
    """The walk, plus forearms turned 120 degrees, hands 50 more and the head 100, about their own lengths."""
    return twisted_walk_names(src, SOURCE)


def twisted_walk_names(src, names):
    action = walk(src, names)
    pb = src.pose.bones
    for f in FRAMES:
        ramp = min(1.0, (f - 1) / 10.0)
        for role, twist in (("LeftLowerArm", 120.0), ("RightLowerArm", -120.0), ("LeftHand", 50.0),
                            ("RightHand", -50.0), ("Head", 100.0), ("LeftUpperArm", 70.0)):
            bone = pb[names[role]]
            bone.rotation_mode = 'YXZ'   # The twist first, then the walk's bend.
            bend = {"LowerArm": 0.25, "UpperArm": 0.4 * math.sin(2 * math.pi * (f - 1) / 20)}.get(role[-8:], 0.0) \
                if role.endswith("Arm") else 0.0
            bone.rotation_euler = Euler((bend, math.radians(twist) * ramp, 0.0), 'YXZ')
            bone.keyframe_insert("rotation_euler", frame=f)
    return action


# A generated Rigify limb's whole joints, named by Rigify's own layout (the ORG- bones its DEF- twist segments follow):
# the oracle picks them by name, independently of the code under test (rig_twist.joint_bone).
RIGIFY_JOINTS = {side + role: "ORG-%s.%s" % (bone, side[0]) for side in ("Left", "Right")
                 for role, bone in (("UpperArm", "upper_arm"), ("LowerArm", "forearm"), ("Hand", "hand"),
                                    ("UpperLeg", "thigh"), ("LowerLeg", "shin"), ("Foot", "foot"))}


# What the code reads for each Rigify limb joint (own, frame below): on a generated rig every DEF- role bone is read on
# its ORG- original, the joint its FK and IK controls turn (rig_twist_read.joint_bones).
RIGIFY_READ = {bone: (lambda j: (j, j)) for bone in ("upper_arm", "thigh", "forearm", "shin", "hand", "foot")}


def twists(obj, roles=None, joints=None):
    """{role: twist radians} of every role bone, measured from its role parent (the evaluated pose), by Blender's own
    swing-twist (``Quaternion.to_swing_twist``): an oracle independent of the code under test."""
    from angelo_agent import rig_twist
    from angelo_agent.game_rig import role_map
    if roles is None:
        roles, _, _ = role_map(obj)
    roles = {r: n for r, n in roles.items() if r != "Root"}
    # ``joints``: {role: bone} read instead (a generated rig's twist segments carry part of a turn by design: measured,
    # an upper arm's FK turn of 60 read 56.5 on the forearm against Rigify's first DEF segment, 0 against ORG-).
    roles = dict(roles, **(joints or {}))
    order, parent = rig_twist.tree(roles)
    bones, out = obj.data.bones, {}
    for role in order:
        p = parent.get(role)
        if p is None:
            continue
        rest_rel = bones[roles[p]].matrix_local.inverted() @ bones[roles[role]].matrix_local
        rigid = obj.pose.bones[roles[p]].matrix.to_3x3().normalized() @ rest_rel.to_3x3().normalized()
        local = (rigid.inverted() @ obj.pose.bones[roles[role]].matrix.to_3x3().normalized()).to_quaternion()
        out[role] = local.to_swing_twist('Y')[1]
    return out


def _in(theta, low, high):
    """Whether some turn equal to ``theta`` (theta + 2 pi k) lies in [low, high]."""
    return any(low <= theta + 2 * math.pi * k <= high for k in (-2, -1, 0, 1, 2))


def _past(theta, low, high):
    return 0.0 if _in(theta, low, high) else min(abs(theta + 2 * math.pi * k - b) for k in (-2, -1, 0, 1, 2)
                                                 for b in (low, high))


def worst_outside(obj, frames, slack, joints=None):
    """(the largest twist past a joint's range, in degrees; where) over ``frames``."""
    from angelo_agent import rig_twist
    from angelo_agent.game_rig import role_map
    roles, _, _ = role_map(obj)
    ranges = rig_twist.limits(obj, {r: n for r, n in roles.items() if r != "Root"})
    worst, where = 0.0, None
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        now = twists(obj, roles, joints)
        for role, (low, high) in ranges.items():
            if role in now:
                past = _past(now[role], low, high)
                if past > worst:
                    worst, where = past, (frame, role, round(math.degrees(now[role]), 1))
    return math.degrees(max(worst - slack, 0.0)), where


def limbs_follow(src, tgt, t_names):
    worst = 0.0
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        for role in LIMBS + ["Spine"]:
            worst = max(worst, angle(world_dir(src, SOURCE[role])[0], world_dir(tgt, t_names[role])[0]))
    return worst


def explicit(obj, names, ranges):
    """Set Twist Limits on ``obj``, then the person's own ranges (degrees each way) on the named roles: enforcement is
    tested against known ranges, never against defaults a calibration may widen."""
    from angelo_agent import rig_twist
    rig_twist.write(obj)
    for role, degrees in ranges.items():
        pb = obj.pose.bones[names[role]]
        pb[rig_twist.MIN_KEY], pb[rig_twist.MAX_KEY] = -math.radians(degrees), math.radians(degrees)


def mixamo_case(src):
    from angelo_agent import retarget
    tgt = humanoid("Mixamo", MIXAMO, 1.6, 40, clavicles=True, root=True, arm_scale=1.1)
    tgt.location.x = 2.0
    explicit(tgt, MIXAMO, {side + part: 80.0 for side in ("Left", "Right") for part in ("LowerArm", "Hand")})
    started = time.perf_counter()
    receipt = retarget.retarget(src, tgt, limits=True)
    state["seconds"]["retarget_limits"] = round(time.perf_counter() - started, 3)
    past, where = worst_outside(tgt, FRAMES, SLACK)
    check("mixamo_twist_within_ranges", past == 0.0, {"past_degrees": round(past, 2), "where": where})
    worst = limbs_follow(src, tgt, MIXAMO)
    check("mixamo_limbs_still_follow", worst < 5.0, {"worst_degrees": round(worst, 2)})
    check("mixamo_receipt_names_forearms", {"LeftLowerArm", "RightLowerArm", "Head"} <= set(receipt["twist_held"])
          and MIXAMO["LeftLowerArm"] in receipt["twist_bones"] and receipt["twist_left"] == []
          and receipt["twist_read"] == "bones",
          {"held": receipt["twist_held"], "left": receipt["twist_left"]})
    from angelo_agent import rig_twist
    # Only a parentless role (the hips) has a range: nothing can be measured, so nothing is sampled, counted or said.
    hips_only = humanoid("HipsOnly", MIXAMO, 1.6, 40, clavicles=True, root=True)
    hips_only.location.x = 8.0
    rig_twist.write(hips_only)
    for name, _role in rig_twist.marked(hips_only):
        hips_only.pose.bones[name][rig_twist.ON_KEY] = False
    hb = hips_only.pose.bones[MIXAMO["Hips"]]
    hb[rig_twist.ROLE_KEY], hb[rig_twist.ON_KEY], hb[rig_twist.CHECK_KEY] = "Hips", True, False
    hb[rig_twist.MIN_KEY], hb[rig_twist.MAX_KEY] = -math.radians(20.0), math.radians(20.0)
    lone = retarget.retarget(src, hips_only, limits=True)
    check("parentless_range_reads_nothing", lone["twist_sampled"] == 0 and lone["twist_checked"] == []
          and lone["twist_left"] == [] and lone["twist_read"] == "none" and not lone["twist_unverified"]
          and not rig_twist.read_note(hips_only, lone["twist_read"]),
          {k: lone[k] for k in ("twist_sampled", "twist_checked", "twist_left", "twist_read", "twist_unverified")})
    plain = humanoid("Straight", {role: "st_" + role for role in MIXAMO}, 1.6, 0, clavicles=True, root=True)
    plain.location.x = 30.0
    rig_twist.write(plain)
    fore = plain.pose.bones["st_LeftLowerArm"]
    check("straight_elbow_forearm_is_the_marked_whole_arc", bool(fore[rig_twist.CHECK_KEY])
          and abs(math.degrees(fore[rig_twist.MAX_KEY]) - 160.0) < 1e-6
          and not plain.pose.bones["st_LeftUpperArm"][rig_twist.CHECK_KEY],
          {"max": round(math.degrees(fore[rig_twist.MAX_KEY]), 3)})
    free = humanoid("MixamoFree", MIXAMO, 1.6, 40, clavicles=True, root=True, arm_scale=1.1)
    free.location.x = 4.0
    started = time.perf_counter()
    receipt = retarget.retarget(src, free, limits=False)
    state["seconds"]["retarget_no_limits"] = round(time.perf_counter() - started, 3)
    bpy.context.scene.frame_set(FRAMES[-1])
    carried = math.degrees(twists(free)["LeftLowerArm"])
    check("without_limits_the_twist_is_carried", carried > 100.0 and receipt["twist_held"] == [],
          {"left_forearm_degrees": round(carried, 1)})
    # The person narrows a forearm's range: that range is the one kept.
    narrow = humanoid("MixamoNarrow", MIXAMO, 1.6, 40, clavicles=True, root=True)
    narrow.location.x = 6.0
    from angelo_agent import rig_twist
    bpy.ops.angelo.set_twist_limits(armature=narrow.name)
    pb = narrow.pose.bones[MIXAMO["LeftLowerArm"]]
    pb[rig_twist.MIN_KEY], pb[rig_twist.MAX_KEY] = -math.radians(20.0), math.radians(20.0)
    narrow.pose.bones[MIXAMO["RightLowerArm"]][rig_twist.ON_KEY] = False   # The panel's switch, off.
    retarget.retarget(src, narrow)
    bpy.context.scene.frame_set(FRAMES[-1])
    now = twists(narrow)
    kept = math.degrees(abs(now["LeftLowerArm"]))
    check("edited_range_is_kept", kept <= 20.5, {"left_forearm_degrees": round(kept, 2)})
    free_right = math.degrees(abs(now["RightLowerArm"]))
    check("switched_off_is_not_limited", free_right > 100.0, {"right_forearm_degrees": round(free_right, 2)})
    return tgt


def rigify_case(src):
    from angelo_agent import retarget, rig_twist
    bpy.ops.preferences.addon_enable(module="rigify")
    for other in bpy.context.selected_objects:
        other.select_set(False)
    bpy.ops.object.armature_human_metarig_add()
    metarig = bpy.context.view_layer.objects.active
    metarig.location.x = -3.0
    bpy.ops.pose.rigify_generate()
    rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id") and o is not metarig)
    bpy.ops.object.mode_set(mode='OBJECT')
    result = bpy.ops.angelo.set_twist_limits(armature=rig.name)
    stored = [n for n, _ in rig_twist.marked(rig)]
    state["details"]["rigify_forearm_default"] = {role: (round(math.degrees(rig.pose.bones[n][rig_twist.MIN_KEY]), 1),
                                                         round(math.degrees(rig.pose.bones[n][rig_twist.MAX_KEY]), 1),
                                                         bool(rig.pose.bones[n][rig_twist.CHECK_KEY]))
                                                  for n, role in rig_twist.marked(rig)
                                                  if "Arm" in role or "Hand" in role}
    for n, role in rig_twist.marked(rig):   # Known ranges for the enforcement check.
        if role in ("LeftLowerArm", "LeftHand", "RightLowerArm", "RightHand"):
            rig.pose.bones[n][rig_twist.MIN_KEY], rig.pose.bones[n][rig_twist.MAX_KEY] = (-math.radians(80.0),
                                                                                         math.radians(80.0))
    check("rigify_limits_stored", result == {'FINISHED'} and len(stored) >= 14
          and all(rig_twist.joint_bones(rig, "DEF-" + j[4:]) == RIGIFY_READ[j.split("-")[1].split(".")[0]](j)
                  for j in RIGIFY_JOINTS.values())
          and all(rig.pose.bones[n].get(rig_twist.ON_KEY) for n in stored), sorted(stored))
    receipt = retarget.retarget(src, rig)
    arms = {"LeftLowerArm", "RightLowerArm", "LeftHand", "RightHand", "Head"}
    note = " ".join(rig_twist.read_note(rig, receipt["twist_read"]))   # The report's line (English here).
    check("rigify_arms_paired_and_held", arms <= set(receipt["paired"]) and "LeftLowerArm" in receipt["twist_held"]
          and receipt["twist_read"] == "controls" and "tweak control" in note and "deforming bone" in note,
          {"held": receipt["twist_held"], "left": receipt["twist_left"]})
    past, where = worst_outside(rig, SAMPLES, DRIVEN_SLACK, RIGIFY_JOINTS)
    bpy.context.scene.frame_set(FRAMES[-1])
    now = twists(rig, joints=RIGIFY_JOINTS)
    edge = max(math.degrees(abs(now.get(r, 0.0))) for r in ("LeftLowerArm", "LeftHand"))
    # The source turns past every range, so the held forearm or hand ends at its range's edge (80), not at rest.
    check("rigify_twist_within_ranges", past == 0.0 and receipt["twist_left"] == [] and 75.0 <= edge <= 80.0 + 3.0,
          {"past_degrees": round(past, 2), "where": where, "left": receipt["twist_left"],
           "left_forearm_or_hand_degrees": round(edge, 2), "checked": receipt["twist_checked"]})
    # The same bake without limits carries the source's turn through Rigify's controls: the clamp is what held it.
    for other in bpy.context.selected_objects:
        other.select_set(False)
    bpy.ops.object.armature_human_metarig_add()
    metarig2 = bpy.context.view_layer.objects.active
    metarig2.location.x = -6.0
    bpy.ops.pose.rigify_generate()
    free = next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id") and o is not rig
                and o is not metarig and o is not metarig2)
    bpy.ops.object.mode_set(mode='OBJECT')
    retarget.retarget(src, free, limits=False)
    bpy.context.scene.frame_set(FRAMES[-1])
    now = twists(free, joints=RIGIFY_JOINTS)
    carried = math.degrees(abs(now["LeftLowerArm"] + now.get("LeftHand", 0.0)))
    check("rigify_without_limits_carries_the_turn", carried > 100.0,
          {"left_forearm_and_hand_degrees": round(carried, 1)})
    return rig


def rig_roles(obj):
    from angelo_agent.game_rig import role_map
    roles, _, _ = role_map(obj)
    return {r: n for r, n in roles.items() if r != "Root"}


def reversed_hand_case(src):
    """A hand bone pointing back up the forearm (its Y the forearm's -Y): its twist reads about its own axis, and it
    stays within its range like any other."""
    from angelo_agent import retarget
    names = {role: "rev_" + role for role in MIXAMO}
    tgt = humanoid("Reversed", names, 1.6, 40, clavicles=True, root=True)
    tgt.location.x = 12.0
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    for side in ("Left", "Right"):
        hand = tgt.data.edit_bones[names[side + "Hand"]]
        head, tail = hand.head.copy(), hand.tail.copy()
        hand.tail = head - (tail - head)   # Same joint, pointing back toward the elbow.
    bpy.ops.object.mode_set(mode='OBJECT')
    explicit(tgt, names, {side + part: 80.0 for side in ("Left", "Right") for part in ("LowerArm", "Hand")})
    receipt = retarget.retarget(src, tgt)
    past, where = worst_outside(tgt, FRAMES, SLACK)
    check("reversed_hand_within", past == 0.0 and receipt["twist_left"] == [] and "LeftHand" in receipt["paired"],
          {"past_degrees": round(past, 2), "where": where})


def pose_body_keyed_case():
    """Pose Body keyed at another time of a rig already keyed at rest, whose hand a Copy Location constraint pulls to
    an anchor with an influence keyed 0 at frame 10 and 1 at 11: solved and reached at frame 1 and a quarter, the pose
    keyed at 10.5 is read there, where the constraint holds the hand half way (sampling 10 would read it reached), and
    the scene's time is put back. Keyed at the current frame (11, the influence's live value set to 0 and not keyed),
    the animation is evaluated (the hand held at the anchor), not the live values read."""
    from angelo_agent import body_pose
    names = {role: "kf_" + role for role in SOURCE}
    obj = humanoid("KeyedPoser", names, 1.7, 0, clavicles=True, root=False)
    obj.location.y = 9.0
    scene = bpy.context.scene
    scene.frame_set(1)
    for name in names.values():
        pb = obj.pose.bones[name]
        pb.rotation_mode = 'QUATERNION'
        pb.keyframe_insert("rotation_quaternion", frame=1)
    bpy.context.view_layer.update()
    hand = obj.matrix_world @ obj.pose.bones[names["LeftHand"]].head
    anchor = bpy.data.objects.new("KeyedAnchor", None)
    bpy.context.scene.collection.objects.link(anchor)
    anchor.location = hand
    c = obj.pose.bones[names["LeftHand"]].constraints.new('COPY_LOCATION')
    c.target = anchor
    c.influence = 0.0
    c.keyframe_insert("influence", frame=10)
    c.influence = 1.0
    c.keyframe_insert("influence", frame=11)
    scene.frame_set(1, subframe=0.25)
    target = tuple(hand + Vector((0.0, -0.2, 0.15)))
    solved = body_pose.pose_body(obj, {"LeftHand": target})
    body_pose.apply(obj, solved, frame=10.5)
    back = (scene.frame_current, round(scene.frame_subframe, 4))
    miss = solved["evaluated_errors"].get(names["LeftHand"], 0.0)
    check("pose_body_keyed_reads_its_time", back == (1, 0.25) and solved["reached"]
          and solved["evaluated_reached"] is False and 0.08 < miss < 0.17,
          {"time_after": back, "evaluated_distance": round(miss, 4)})
    scene.frame_set(11)
    c.influence = 0.0   # A live value the animation overrides when it plays.
    bpy.context.view_layer.update()
    solved = body_pose.pose_body(obj, {"LeftHand": target})
    body_pose.apply(obj, solved, frame=11)
    miss = solved["evaluated_errors"].get(names["LeftHand"], 0.0)
    check("pose_body_keyed_at_the_current_frame_plays_its_animation", solved["reached"]
          and solved["evaluated_reached"] is False and miss > 0.2 and scene.frame_current == 11,
          {"evaluated_distance": round(miss, 4)})


def driven_residual_case(src):
    """A forearm a constraint turns over anything written (Copy Rotation from an empty turned 150 degrees about the
    forearm's length; no bone of the rig moves it, so no control can be posed instead): the retarget cannot hold it,
    and its receipt says so from the evaluated rig, the first and last frames among those read back."""
    from mathutils import Matrix
    from angelo_agent import retarget
    names = {role: "drv_" + role for role in MIXAMO}
    tgt = humanoid("Driven", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 14.0
    bpy.context.view_layer.update()
    rest = (tgt.matrix_world @ tgt.data.bones[names["LeftLowerArm"]].matrix_local).to_3x3().normalized()
    turner = bpy.data.objects.new("DrivenTurner", None)
    bpy.context.scene.collection.objects.link(turner)
    turner.rotation_euler = (Matrix.Rotation(math.radians(150.0), 3, rest.col[1]) @ rest).to_euler()
    c = tgt.pose.bones[names["LeftLowerArm"]].constraints.new('COPY_ROTATION')
    c.target = turner
    explicit(tgt, names, {"LeftLowerArm": 60.0})
    receipt = retarget.retarget(src, tgt)
    bpy.context.scene.frame_set(FRAMES[-1])
    seen = math.degrees(abs(twists(tgt)["LeftLowerArm"]))   # Blender's own swing-twist: the oracle.
    said = receipt["twist_left_degrees"].get(names["LeftLowerArm"], 0.0)   # The most past on a frame read back.
    check("driven_residual_reported", "LeftLowerArm" in receipt["twist_left"] and seen > 61.0
          and names["LeftLowerArm"] in receipt["twist_left_bones"] and FRAMES[-1] in receipt["twist_checked"]
          and FRAMES[0] in receipt["twist_checked"] and said >= seen - 60.0 - 0.5
          and "LeftLowerArm" in receipt["unpaired"] and "LeftLowerArm" not in receipt["paired"],
          {"left": receipt["twist_left"], "evaluated_degrees": round(seen, 2), "said_past": said,
           "checked": receipt["twist_checked"]})


def bias_case():
    """A forearm whose constraint adds a fixed -50 degree roll to whatever it is given. Twist limits shape the pose
    asked for, never what a constraint makes of it: the 120-degree request is held at its range's end (20), the rig
    turns that to -30, and the read-back names the forearm (the same constraint without limits gives 70)."""
    from angelo_agent import retarget
    s_names = {role: "bs_" + role.lower() for role in SOURCE}
    source = humanoid("BiasSource", s_names, 1.8, 0, clavicles=True, root=False)
    source.location.y = 24.0
    walk(source, s_names)
    for f in FRAMES:
        pb = source.pose.bones[s_names["LeftLowerArm"]]
        pb.rotation_mode = 'YXZ'
        pb.rotation_euler = Euler((0.25, math.radians(120.0), 0.0), 'YXZ')
        pb.keyframe_insert("rotation_euler", frame=f)
    out = {}
    for limited in (True, False):
        names = {role: "b%d_" % limited + role for role in MIXAMO}
        tgt = humanoid("Bias%d" % limited, names, 1.6, 0, clavicles=True, root=True)
        tgt.location.x = 34.0 + 2.0 * limited
        bpy.context.view_layer.objects.active = tgt
        bpy.ops.object.mode_set(mode='EDIT')
        lower = tgt.data.edit_bones[names["LeftLowerArm"]]
        roller = tgt.data.edit_bones.new("roller")
        roller.head, roller.tail, roller.roll = lower.head.copy(), lower.tail.copy(), lower.roll
        roller.parent, roller.use_deform = lower.parent, False
        bpy.ops.object.mode_set(mode='OBJECT')
        # A Transformation constraint (no control rig: retarget writes the forearm itself) adds a constant -50
        # degree roll in the forearm's own space, whatever its own values.
        c = tgt.pose.bones[names["LeftLowerArm"]].constraints.new('TRANSFORM')
        c.target, c.subtarget = tgt, "roller"
        c.owner_space = c.target_space = 'LOCAL'
        c.map_from, c.map_to = 'LOCATION', 'ROTATION'
        c.to_min_y_rot = c.to_max_y_rot = math.radians(-50.0)
        c.mix_mode_rot = 'AFTER'
        explicit(tgt, names, {"LeftLowerArm": 20.0})
        receipt = retarget.retarget(source, tgt, limits=limited)
        bpy.context.scene.frame_set(FRAMES[-1])
        out[limited] = (math.degrees(twists(tgt)["LeftLowerArm"]), receipt, names)
    seen, receipt, names = out[True]
    said = receipt["twist_left_degrees"].get(names["LeftLowerArm"], 0.0)
    check("bias_request_held_and_rig_read_back", -31.0 <= seen <= -29.0 and "LeftLowerArm" in receipt["twist_held"]
          and "LeftLowerArm" in receipt["twist_left"] and names["LeftLowerArm"] in receipt["twist_left_bones"]
          and 69.0 <= out[False][0] <= 71.0 and 9.0 <= said <= 11.0,
          {"limited_degrees": round(seen, 2), "unlimited_degrees": round(out[False][0], 2), "said_past": said,
           "held": receipt["twist_held"], "left": receipt["twist_left"]})


def _column(name, parents, helper_twist=0.0):
    """A vertical chain (hips, chest, a helper, neck, head; every Y axis straight up, so twists add) with the given
    parents; the helper (no role) turned ``helper_twist`` degrees about its length."""
    from mathutils import Matrix
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = -12.0 - len(bpy.data.armatures)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    spans = {"h": (0.0, 0.2), "c": (0.2, 0.5), "aux": (0.5, 0.55), "n": (0.55, 0.7), "hd": (0.7, 0.9)}
    for bone, (a, b) in spans.items():
        eb = arm.edit_bones.new(bone)
        eb.head, eb.tail, eb.roll = (0.0, 0.0, a), (0.0, 0.0, b), 0.0
    for bone, parent in parents.items():
        arm.edit_bones[bone].parent = arm.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = obj.pose.bones["aux"]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Matrix.Rotation(math.radians(helper_twist), 3, 'Y').to_quaternion()
    bpy.context.view_layer.update()
    return obj


def clamp_hierarchy_case():
    """The request clamp reads an unwritten role where the armature's own hierarchy puts it, and holds a bone by
    rolling the requested basis about its own length. Chest asked at +80 (range 45), head at 0 in the armature
    (range 20), the neck unwritten: hanging loose from the hips, the neck stays at 0 whatever the chest's hold, so the
    head's request is valid and kept (a neck that followed its role parent would have moved to -35 and the head been
    cut to 20); under a helper turned 10 about its length below the chest, the neck sits at 45 + 10 after the chest's
    hold, so the head is held to -20 from it (35 in the armature). A sheared head request keeps its length axis,
    position and scale when held."""
    from mathutils import Matrix
    from angelo_agent import rig_twist
    roles = {"Hips": "h", "Chest": "c", "Neck": "n", "Head": "hd"}
    ranges = {"Chest": (-math.radians(45.0), math.radians(45.0)), "Neck": (-math.radians(80.0), math.radians(80.0)),
              "Head": (-math.radians(20.0), math.radians(20.0))}

    def request(obj, head=None):
        bones = obj.data.bones
        return {"h": ("rotation", bones["h"].matrix_local.copy()),
                "c": ("rotation", bones["c"].matrix_local @ Matrix.Rotation(math.radians(80.0), 4, 'Y')),
                "hd": head if head is not None else ("rotation", bones["hd"].matrix_local.copy())}

    def head_twist(obj, desired):
        m = desired["hd"][1] if isinstance(desired["hd"], tuple) else desired["hd"]
        local = (obj.data.bones["hd"].matrix_local.to_3x3().inverted() @ m.to_3x3().normalized()).to_quaternion()
        return math.degrees(local.to_swing_twist('Y')[1])
    out = {}
    for tag, parents, helper in (("loose", {"c": "h", "aux": "c", "n": "h", "hd": "n"}, 0.0),
                                 ("helper", {"c": "h", "aux": "c", "n": "aux", "hd": "n"}, 10.0)):
        obj = _column("Column_" + tag, parents, helper)
        prepared = rig_twist.Prepared(obj, roles, ranges, write={"Hips", "Chest", "Head"})
        desired = request(obj)
        held = rig_twist.clamp_desired(prepared, desired)
        out[tag] = (sorted(held), round(head_twist(obj, desired), 3))
    obj = _column("Column_shear", {"c": "h", "aux": "c", "n": "h", "hd": "n"})
    sheared = Matrix.Diagonal((2.0, 1.0, 1.0)).to_4x4() @ Matrix.Rotation(math.radians(45.0), 4, 'Z') \
        @ Matrix.Rotation(math.radians(90.0), 4, 'Y')
    sheared.translation = obj.data.bones["hd"].head_local
    prepared = rig_twist.Prepared(obj, roles, dict(ranges, Head=(-0.01, 0.01)), write={"Hips", "Chest", "Head"})
    desired = request(obj, head=sheared.copy())
    held = rig_twist.clamp_desired(prepared, desired)
    new = desired["hd"]
    kept = ((new.col[1] - sheared.col[1]).length < 1e-6 and (new.translation - sheared.translation).length < 1e-9
            and all(abs(new.col[k].length - sheared.col[k].length) < 1e-6 for k in (0, 2)))
    check("clamp_follows_the_hierarchy_and_keeps_the_axis", out["loose"] == (["Chest"], 0.0)
          and out["helper"][0] == ["Chest", "Head"] and abs(out["helper"][1] - 35.0) < 0.01
          and "Head" in held and kept, {"out": out, "shear_held": sorted(held), "shear_kept": kept})


def refusal_case(src):
    """An agent's Retarget refused by the turn budget leaves the scene as it was: with Plant Feet on a rig with no IK
    controls (they are added only once the bake is admitted), the playhead at a negative fractional time, and a value
    set on a keyed channel and not keyed (pricing measures in place: nothing seeks or re-plays the animation). An
    admitted bake puts that time back."""
    from angelo_agent import grant_guard, retarget, rig_drive
    from angelo_agent.rig_edit import RigError
    names = {role: "ref_" + role for role in MIXAMO}
    tgt = humanoid("Refused", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 40.0
    scene = bpy.context.scene
    # An unrelated animated cloth whose cache holds frames 1-4: pricing must not reset it (nothing is tagged).
    mesh = bpy.data.meshes.new("RefusalCloth")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    cloth = bpy.data.objects.new("RefusalCloth", mesh)
    scene.collection.objects.link(cloth)
    cloth.location = (50.0, 0.0, 2.0)
    cloth.keyframe_insert("location", frame=1)
    sim = cloth.modifiers.new("Cloth", 'CLOTH')
    for f in range(1, 5):
        scene.frame_set(f)
    pb = tgt.pose.bones[names["Spine"]]
    pb.rotation_mode = 'QUATERNION'
    pb.keyframe_insert("rotation_quaternion", frame=1)
    keyed_action = tgt.animation_data.action
    scene.frame_set(-3, subframe=0.5)
    pb.rotation_quaternion = Quaternion((0.0, 0.0, 1.0), 0.4)   # Not keyed: playing the animation would undo it.
    bpy.context.view_layer.update()

    def state():
        return (sorted(b.name for b in tgt.data.bones),
                sorted((pb.name, c.name) for pb in tgt.pose.bones for c in pb.constraints),
                tgt.animation_data.action.name if tgt.animation_data and tgt.animation_data.action else None,
                len(bpy.data.actions), (scene.frame_current, round(scene.frame_subframe, 4)),
                tuple(round(v, 5) for v in tgt.pose.bones[names["Spine"]].rotation_quaternion),
                sim.point_cache.is_outdated, sim.point_cache.info)
    before = state()
    real = rig_drive.seconds
    rig_drive.seconds = lambda *args, **kwargs: 1.0e9
    try:
        with grant_guard.agent_script():
            try:
                retarget.retarget(src, tgt, plant_feet=True)
                code = None
            except RigError as error:
                code = error.args[0]
    finally:
        rig_drive.seconds = real
    check("refused_bake_leaves_the_rig_as_it_was", code == "too_long" and state() == before,
          {"code": code, "same": state() == before, "time": state()[4]})
    from angelo_agent import wrapped_op_budget
    rig_drive.seconds = lambda *args, **kwargs: 0.0
    real_eval = rig_drive.evaluation_seconds   # A slow rig: the read-back is sized to the turn, never a refusal.
    rig_drive.evaluation_seconds = lambda target, trials=3: 1.0
    try:
        with grant_guard.agent_script():
            receipt = retarget.retarget(src, tgt)
    finally:
        rig_drive.seconds, rig_drive.evaluation_seconds = real, real_eval
    sampled = len(receipt["twist_checked"]) + len(receipt["twist_skipped"])
    # A bake that leaves the turn no room for one sample (9.5 of 10 seconds, 1 a sample), then room for one: still
    # admitted, reading none (said so) and then the clip's last frame alone.
    narrow = {}
    for spent in (wrapped_op_budget.TURN_BUDGET_S - 0.5, wrapped_op_budget.TURN_BUDGET_S - 1.5):
        rig_drive.seconds = lambda *args, spent=spent, **kwargs: spent
        rig_drive.evaluation_seconds = lambda target, trials=3: 1.0
        try:
            with grant_guard.agent_script():
                got = retarget.retarget(src, tgt)
        finally:
            rig_drive.seconds, rig_drive.evaluation_seconds = real, real_eval
        narrow[round(spent, 1)] = (got["twist_sampled"], got["twist_checked"], got["twist_out_of_time"],
                                   got["twist_unverified"])
    after = scene.frame_current + scene.frame_subframe   # Blender keeps -2.5 as frame -2, subframe -0.5.
    tgt.animation_data.action = keyed_action
    none, one = narrow.values()
    check("admitted_bake_puts_the_time_back", abs(after - (-2.5)) < 1e-6 and receipt["action"] is not None
          and 2 <= sampled <= int(wrapped_op_budget.TURN_BUDGET_S) and none[0] == 0 and not none[1] and none[2]
          and one[0] == 1 and one[1] == [FRAMES[-1]] and not one[2] and none[3],
          {"time_after": round(after, 4), "sampled": sampled, "narrow": narrow})


def cross_branch_case():
    """A hold that moves a frame another role is read against comes first: a left clavicle with no request of its own
    hangs below the right upper arm, whose 55-degree request is held to 20 (its range). The left upper arm, asked at
    55 in the armature (0 from the clavicle as requested), is read against the clavicle after that hold (35 past it):
    held to 20 from it, 40 in the armature. Measured once in role order (left before right), it would be left at 55.
    The same with a written bone between: a left upper arm hanging below a written forearm-like bone (its own limit
    off) whose child is the clavicle: the written bone fixes the clavicle, so the arm's hold lands (80 held to 20)."""
    from mathutils import Matrix
    from angelo_agent import rig_twist
    arm = bpy.data.armatures.new("CrossBranch")
    obj = bpy.data.objects.new("CrossBranch", arm)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = -30.0
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    spans = (("h", None, 0.0, 0.2), ("c", "h", 0.2, 0.5), ("rua", "c", 0.5, 0.6), ("ls", "rua", 0.6, 0.7),
             ("lua", "ls", 0.7, 0.9))
    for bone, parent, a, b in spans:
        eb = arm.edit_bones.new(bone)
        eb.head, eb.tail, eb.roll = (0.0, 0.0, a), (0.0, 0.0, b), 0.0
        if parent:
            eb.parent = arm.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    bones = obj.data.bones
    roles = {"Hips": "h", "Chest": "c", "RightUpperArm": "rua", "LeftShoulder": "ls", "LeftUpperArm": "lua"}
    twenty = (-math.radians(20.0), math.radians(20.0))
    prepared = rig_twist.Prepared(obj, roles, {"Chest": (-math.pi / 2, math.pi / 2), "RightUpperArm": twenty,
                                               "LeftUpperArm": twenty},
                                  write={"Hips", "Chest", "RightUpperArm", "LeftUpperArm"})
    turned = Matrix.Rotation(math.radians(55.0), 4, 'Y')
    desired = {"h": ("rotation", bones["h"].matrix_local.copy()), "c": ("rotation", bones["c"].matrix_local.copy()),
               "rua": ("rotation", bones["rua"].matrix_local @ turned),
               "lua": ("rotation", bones["lua"].matrix_local @ turned)}
    held = rig_twist.clamp_desired(prepared, desired)
    local = (bones["lua"].matrix_local.to_3x3().inverted() @ desired["lua"][1].to_3x3().normalized()).to_quaternion()
    lua = math.degrees(local.to_swing_twist('Y')[1])
    # A written bone ("mid", no limit of its own) between the upper arm and the clavicle it is read against.
    arm2 = bpy.data.armatures.new("WrittenBetween")
    obj2 = bpy.data.objects.new("WrittenBetween", arm2)
    bpy.context.scene.collection.objects.link(obj2)
    obj2.location.x = -32.0
    bpy.context.view_layer.objects.active = obj2
    bpy.ops.object.mode_set(mode='EDIT')
    for bone, parent2, a, b in (("h", None, 0.0, 0.2), ("c", "h", 0.2, 0.5), ("lua", "c", 0.5, 0.7),
                                ("mid", "lua", 0.7, 0.8), ("ls", "mid", 0.8, 0.9)):
        eb = arm2.edit_bones.new(bone)
        eb.head, eb.tail, eb.roll = (0.0, 0.0, a), (0.0, 0.0, b), 0.0
        if parent2:
            eb.parent = arm2.edit_bones[parent2]
    bpy.ops.object.mode_set(mode='OBJECT')
    bones2 = obj2.data.bones
    roles2 = {"Hips": "h", "Chest": "c", "LeftShoulder": "ls", "LeftUpperArm": "lua", "LeftLowerArm": "mid"}
    prepared2 = rig_twist.Prepared(obj2, roles2, {"LeftUpperArm": twenty},
                                   write={"Hips", "Chest", "LeftUpperArm", "LeftLowerArm"})
    desired2 = {"h": ("rotation", bones2["h"].matrix_local.copy()), "c": ("rotation", bones2["c"].matrix_local.copy()),
                "lua": ("rotation", bones2["lua"].matrix_local @ Matrix.Rotation(math.radians(80.0), 4, 'Y')),
                "mid": ("rotation", bones2["mid"].matrix_local.copy())}
    held2 = rig_twist.clamp_desired(prepared2, desired2)
    local2 = (bones2["lua"].matrix_local.to_3x3().inverted()
              @ desired2["lua"][1].to_3x3().normalized()).to_quaternion()
    lua2 = math.degrees(local2.to_swing_twist('Y')[1])   # The clavicle stays at rest under the written bone.
    check("hold_waits_for_the_holds_that_move_its_frame", sorted(held) == ["LeftUpperArm", "RightUpperArm"]
          and abs(lua - 40.0) < 0.01 and held2 == ["LeftUpperArm"] and abs(lua2 - 20.0) < 0.01,
          {"held": sorted(held), "left_upper_arm_degrees": round(lua, 3), "held_below_written": held2,
           "upper_arm_below_written_degrees": round(lua2, 3)})


def cycle_case():
    """A clavicle with no request of its own hanging below its own upper arm: the arm's twist from it can't change
    by turning the arm (the clavicle turns with it), so the arm is only checked, left as asked and named (35 past a
    range of 20); its forearm, asked at 80, is held to 20 from the arm as it stays (not from a turn later undone)."""
    from mathutils import Matrix
    from angelo_agent import rig_twist
    arm = bpy.data.armatures.new("CycleClavicle")
    obj = bpy.data.objects.new("CycleClavicle", arm)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = -38.0
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    for bone, parent, a, b in (("h", None, 0.0, 0.2), ("c", "h", 0.2, 0.5), ("lua", "c", 0.5, 0.7),
                               ("ls", "lua", 0.7, 0.8), ("lla", "lua", 0.7, 0.9)):
        eb = arm.edit_bones.new(bone)
        eb.head, eb.tail, eb.roll = (0.0, 0.0, a), (0.0, 0.0, b), 0.0
        if parent:
            eb.parent = arm.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = obj.pose.bones["ls"]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Matrix.Rotation(math.radians(35.0), 3, 'Y').to_quaternion()
    bones = obj.data.bones
    roles = {"Hips": "h", "Chest": "c", "LeftShoulder": "ls", "LeftUpperArm": "lua", "LeftLowerArm": "lla"}
    twenty = (-math.radians(20.0), math.radians(20.0))
    prepared = rig_twist.Prepared(obj, roles, {"LeftUpperArm": twenty, "LeftLowerArm": twenty},
                                  write={"Hips", "Chest", "LeftUpperArm", "LeftLowerArm"})
    asked = bones["lua"].matrix_local.copy()
    desired = {"h": ("rotation", bones["h"].matrix_local.copy()), "c": ("rotation", bones["c"].matrix_local.copy()),
               "lua": ("rotation", asked.copy()),
               "lla": ("rotation", bones["lla"].matrix_local @ Matrix.Rotation(math.radians(80.0), 4, 'Y'))}
    left = []
    held = rig_twist.clamp_desired(prepared, desired, left=left)
    kept = max(abs(a - b) for row_a, row_b in zip(desired["lua"][1], asked) for a, b in zip(row_a, row_b))

    def twist(name):   # Blender's own swing-twist of the request, from rest (the oracle).
        rest = bones[name].matrix_local.to_3x3()
        return math.degrees((rest.inverted() @ desired[name][1].to_3x3().normalized()).to_quaternion()
                            .to_swing_twist('Y')[1])
    forearm = twist("lla") - twist("lua")   # Collinear: twists add.
    check("futile_hold_put_back_and_named", "LeftUpperArm" not in held and "LeftUpperArm" in left and kept < 1e-6
          and held == ["LeftLowerArm"] and "LeftLowerArm" not in left and abs(forearm - 20.0) < 0.01,
          {"held": held, "left": left, "changed": kept, "forearm_from_upper_arm": round(forearm, 3)})


def visibility_case(src):
    """A target hidden before frame 20 by a driver on its visibility (it outlives the bake's new action): Retarget
    reads back only the frames where it is evaluated, names the others as skipped, still finds the residual of a
    forearm a constraint turns past its range on the visible ones, and says the coverage was partial."""
    from mathutils import Matrix
    from angelo_agent import retarget
    names = {role: "vis_" + role for role in MIXAMO}
    tgt = humanoid("Hidden", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 48.0
    bpy.context.view_layer.update()
    rest = (tgt.matrix_world @ tgt.data.bones[names["LeftLowerArm"]].matrix_local).to_3x3().normalized()
    turner = bpy.data.objects.new("HiddenTurner", None)
    bpy.context.scene.collection.objects.link(turner)
    turner.rotation_euler = (Matrix.Rotation(math.radians(150.0), 3, rest.col[1]) @ rest).to_euler()
    c = tgt.pose.bones[names["LeftLowerArm"]].constraints.new('COPY_ROTATION')
    c.target = turner
    explicit(tgt, names, {"LeftLowerArm": 60.0})
    driver = tgt.driver_add("hide_viewport").driver
    driver.type, driver.expression = 'SCRIPTED', "frame < 20"
    bpy.context.scene.frame_set(1)
    receipt = retarget.retarget(src, tgt)
    checked, skipped = receipt["twist_checked"], receipt["twist_skipped"]
    check("hidden_frames_skipped_visible_ones_read", checked and skipped and min(checked) >= 20 and max(skipped) < 20
          and receipt["twist_unverified"] and "LeftLowerArm" in receipt["twist_left"],
          {"checked": checked, "skipped": skipped, "left": receipt["twist_left"]})


def native_constraint_case():
    """Limit Rotation's Swing Twist (Y) mode on a forearm bent 150 degrees at the elbow and twisted 120 (range 80 each
    way): the evaluated twist is 80 and the bend is kept (its Y axis unchanged). The same limit in its Euler mode reads
    this pose's Y angle half a turn away, and moves the forearm's axis."""
    from mathutils import Matrix
    arm = bpy.data.armatures.new("ElbowLimit")
    obj = bpy.data.objects.new("ElbowLimit", arm)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = -40.0
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    upper = arm.edit_bones.new("upper")
    upper.head, upper.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 0.3)
    fore = arm.edit_bones.new("fore")
    fore.head, fore.tail, fore.parent, fore.use_connect = (0.0, 0.0, 0.3), (0.0, 0.0, 0.55), upper, True
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = obj.pose.bones["fore"]
    pb.rotation_mode = 'QUATERNION'
    pose = (Matrix.Rotation(math.radians(150.0), 3, 'X') @ Matrix.Rotation(math.radians(120.0), 3, 'Y'))
    pb.rotation_quaternion = pose.to_quaternion()
    c = pb.constraints.new('LIMIT_ROTATION')
    c.owner_space = 'LOCAL'
    c.use_limit_y, c.min_y, c.max_y = True, -math.radians(80.0), math.radians(80.0)
    out = {}
    # Euler with only Y limited (the control), Swing Twist (Y), then Swing Twist (Y) with X and Z limits and the legacy
    # behavior set too, which that mode ignores: only the twist about Y is limited.
    for mode in ("euler_y", "swing_twist", "swing_twist_flags"):
        c.use_swing_twist_y = mode != "euler_y"
        c.use_limit_x = c.use_limit_z = c.use_legacy_behavior = mode == "swing_twist_flags"
        c.min_x = c.max_x = c.min_z = c.max_z = 0.0
        bpy.context.view_layer.update()
        bones, pose_bones = obj.data.bones, obj.pose.bones   # The forearm against its parent as posed, from rest.
        base = pose_bones["upper"].matrix.to_3x3() @ bones["upper"].matrix_local.to_3x3().inverted() \
            @ bones["fore"].matrix_local.to_3x3()
        local = base.inverted() @ pose_bones["fore"].matrix.to_3x3()
        twist = math.degrees(local.to_quaternion().to_swing_twist('Y')[1])
        axis = (local @ Vector((0.0, 1.0, 0.0))) - (pose @ Vector((0.0, 1.0, 0.0)))
        out[mode] = (round(twist, 3), round(axis.length, 6))
    c.use_swing_twist_y, c.use_limit_y = True, False   # Y cleared: in this mode nothing else is limited.
    bpy.context.view_layer.update()
    free = obj.pose.bones["fore"].matrix.copy()
    c.mute = True
    bpy.context.view_layer.update()
    unlimited = obj.pose.bones["fore"].matrix.copy()
    c.mute = False
    untouched = max(abs(a - b) for ra, rb in zip(free, unlimited) for a, b in zip(ra, rb)) < 1e-6
    held = out["swing_twist"]
    check("native_swing_twist_holds_a_bent_elbow", untouched and abs(held[0] - 80.0) < 0.01 and held[1] < 1e-5
          and out["swing_twist_flags"] == held and (abs(out["euler_y"][0] - 80.0) > 1.0 or out["euler_y"][1] > 1e-3),
          out)


def native_frames_case():
    """Limit Rotation's Swing Twist (Y) mode as an artist adds it, in Local space, judged against the same pose with the
    constraint muted (Blender's own Local frame). (1) Inherit Rotation off, the parent keyed from 0 to a 90 degree roll
    about its length, the child neutral, range 10: the child is not rolled at either frame (its Local twist is 0);
    turned 30 by hand it evaluates as the muted pose turned 10. Under Full scale inheritance from a parent with a
    collapsed axis (no Local space), the child is left as it came, at 30 and at 60. (2) A parent scaled (0, 1, 1),
    (1e-4, 1, 1) and (-0.5, 1, 1), the child in range or the Y limit off: the evaluated pose is the muted one exactly
    (nothing rolled, no space round trip). (3) The eligibility of Limit While Posing follows Angelo's read-back: on a
    copy of the generated Rigify rig whose forearm is re-parented to the first upper arm segment (read through
    ORG-upper_arm), the forearm is skipped and named."""
    from mathutils import Matrix
    from angelo_agent import rig_twist_pose

    def limit(obj, bone, degrees, y=True):
        c = obj.pose.bones[bone].constraints.new('LIMIT_ROTATION')
        c.owner_space, c.use_swing_twist_y, c.use_limit_y = 'LOCAL', True, y
        c.min_y, c.max_y = -math.radians(degrees), math.radians(degrees)
        return c

    def muted_gap(obj, bone, c, roll=None):
        """Largest difference between the evaluated pose with ``c`` on and muted (the channel set to ``roll``
        degrees about Y for the muted one, when given)."""
        bpy.context.view_layer.update()
        on = obj.pose.bones[bone].matrix.copy()
        pb = obj.pose.bones[bone]
        kept = pb.rotation_quaternion.copy()
        c.mute = True
        if roll is not None:
            pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(roll))
        bpy.context.view_layer.update()
        off = obj.pose.bones[bone].matrix.copy()
        c.mute = False
        pb.rotation_quaternion = kept
        bpy.context.view_layer.update()
        return max(abs(a - b) for ra, rb in zip(on, off) for a, b in zip(ra, rb))

    # (1) Inherit Rotation off, the parent animated.
    hinge = _bones("TwistHinge", {"up": (None, 0.0, 0.3, 0.0), "fore": ("up", 0.3, 0.6, 0.0)}, -60.0, generated=False)
    hinge.data.bones["fore"].use_inherit_rotation = False
    for name in ("up", "fore"):
        hinge.pose.bones[name].rotation_mode = 'QUATERNION'
    up = hinge.pose.bones["up"]
    for frame, degrees in ((1, 0.0), (10, 90.0)):
        up.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(degrees))
        up.keyframe_insert("rotation_quaternion", frame=frame)
    c = limit(hinge, "fore", 10.0)
    gaps = {}
    for frame in (1, 10):
        bpy.context.scene.frame_set(frame)
        gaps["neutral_%d" % frame] = round(muted_gap(hinge, "fore", c), 6)
    hinge.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(30.0))
    gaps["turned_30_vs_10"] = round(muted_gap(hinge, "fore", c, roll=10.0), 6)
    # Inherit Rotation off under a non-uniform parent scale: Blender's Local channel is what is limited.
    up.scale = (2.0, 1.0, 1.0)
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    hinge.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    gaps["scaled_parent_60_vs_45"] = round(muted_gap(hinge, "fore", c, roll=45.0), 6)
    hinge.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(40.0))
    gaps["scaled_parent_40_untouched"] = round(muted_gap(hinge, "fore", c), 6)
    # Aligned scale inheritance applies the parent's scale separately (post-scale): Local space divides it out.
    hinge.data.bones["fore"].inherit_scale = 'ALIGNED'
    hinge.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    for tag, scale in (("y_1e-9", (1.0, 1e-9, 1.0)), ("y_1e-13", (1.0, 1e-13, 1.0)), ("x_0", (0.0, 1.0, 1.0)),
                       ("z_0", (1.0, 1.0, 0.0))):
        up.scale = scale   # A collapsed axis included: the surviving ones still define the twist.
        gaps["aligned_%s_60_vs_45" % tag] = round(muted_gap(hinge, "fore", c, roll=45.0), 6)
    hinge.data.bones["fore"].inherit_scale = 'FULL'
    # Full scale inheritance from a parent with a collapsed axis: Blender's Local space has no inverse, so there is
    # no Local twist to limit and the pose is left as it came, in range (30) and out of it (60) alike.
    for tag, scale in (("x_0", (0.0, 1.0, 1.0)), ("z_0", (1.0, 1.0, 0.0))):
        up.scale = scale
        for degrees in (30.0, 60.0):
            hinge.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(degrees))
            gaps["full_%s_%d_untouched" % (tag, degrees)] = round(muted_gap(hinge, "fore", c), 6)
    up.scale = (1.0, 1.0, 1.0)
    bpy.context.scene.frame_set(1)
    # A tilted parent and an off-axis, rolled child, Inherit Rotation off, Full scale: a parent scale of zero on an
    # axis composed with those rest turns leaves a transform singular only up to rounding; the child is left as it
    # came. At a small but real scale (1e-3) the Local twist is still held at 45.
    arm = bpy.data.armatures.new("TwistTilt")
    tilt = bpy.data.objects.new("TwistTilt", arm)
    bpy.context.scene.collection.objects.link(tilt)
    tilt.location.x = -66.0
    bpy.context.view_layer.objects.active = tilt
    bpy.ops.object.mode_set(mode='EDIT')
    eb_up, eb_fore = arm.edit_bones.new("up"), arm.edit_bones.new("fore")
    eb_up.head, eb_up.tail, eb_up.roll = (0.0, 0.0, 0.0), (0.2, 0.1, 0.3), 0.3
    eb_fore.head, eb_fore.tail, eb_fore.roll = (0.2, 0.1, 0.3), (0.5, -0.1, 0.45), 0.7
    eb_fore.parent = eb_up
    bpy.ops.object.mode_set(mode='OBJECT')
    arm.bones["fore"].use_inherit_rotation = False
    tilt.pose.bones["fore"].rotation_mode = 'QUATERNION'
    tilt.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    ct = limit(tilt, "fore", 45.0)
    tilted = {}
    for tag, scale in (("x_0", (0.0, 1.0, 1.0)), ("y_0", (1.0, 0.0, 1.0)), ("z_0", (1.0, 1.0, 0.0))):
        tilt.pose.bones["up"].scale = scale
        tilted["tilted_%s_60_untouched" % tag] = round(muted_gap(tilt, "fore", ct), 6)
    tilt.pose.bones["up"].scale = (1e-3, 1.0, 1.0)
    small = muted_gap(tilt, "fore", ct, roll=45.0)
    tilt.pose.bones["up"].scale = (1.0, 1.0, 1.0)
    # An unrotated parent and an aligned child with 45 degrees of rest roll, turned 60: at a parent scale of 1e-4 the
    # Local twist is held at 45; under 1e-5 (degenerate, a stated limit) the pose is left exactly as it came. Decided
    # from the scale factors Blender inherits, not from the composed matrix's volume.
    rolled = _bones("TwistRolled", {"up": (None, 0.0, 0.3, 0.0), "fore": ("up", 0.3, 0.6, 0.0)}, -70.0,
                    generated=False)
    bpy.context.view_layer.objects.active = rolled
    bpy.ops.object.mode_set(mode='EDIT')
    rolled.data.edit_bones["fore"].roll = math.radians(45.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    rolled.data.bones["fore"].use_inherit_rotation = False
    rolled.pose.bones["fore"].rotation_mode = 'QUATERNION'
    rolled.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    cr = limit(rolled, "fore", 45.0)
    rolled.pose.bones["up"].scale = (1e-4, 1.0, 1.0)
    held_small = muted_gap(rolled, "fore", cr, roll=45.0)
    rolled.pose.bones["up"].scale = (1e-6, 1.0, 1.0)
    tiny = muted_gap(rolled, "fore", cr)
    # The reviewer's sheared world: the armature parented to an empty through a matrix_parent_inverse that shears
    # X by Z, the parent scaled 1e-10, the child neutral with a +-10 limit: left exactly as it came.
    holder = bpy.data.objects.new("TwistShearHolder", None)
    bpy.context.scene.collection.objects.link(holder)
    holder.location.x = -70.0
    rolled.parent = holder
    rolled.matrix_parent_inverse = Matrix(((1.0, 0.0, 1.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0),
                                           (0.0, 0.0, 0.0, 1.0)))
    rolled.pose.bones["up"].scale = (1e-10, 1.0, 1.0)
    rolled.pose.bones["fore"].rotation_quaternion = Quaternion()
    cr.min_y, cr.max_y = -math.radians(10.0), math.radians(10.0)
    sheared = muted_gap(rolled, "fore", cr)
    hinge_ok = (all(v < 1e-5 for v in gaps.values()) and all(v == 0.0 for v in tilted.values()) and small < 1e-3
                and held_small < 1e-3 and tiny == 0.0 and sheared == 0.0)
    gaps.update(tilted)
    gaps["tilted_x_1e-3_60_vs_45"] = round(small, 6)
    gaps["rolled_x_1e-4_60_vs_45"] = round(held_small, 6)
    gaps["rolled_x_1e-6_untouched"] = tiny
    gaps["sheared_world_1e-10_untouched"] = sheared
    # (2) Degenerate and near-degenerate parent scales: in range or Y off, the pose is the muted one exactly.
    flat = _bones("TwistFlat", {"up": (None, 0.0, 0.3, 0.0), "fore": ("up", 0.3, 0.6, 0.0)}, -62.0, generated=False)
    flat.pose.bones["fore"].rotation_mode = 'QUATERNION'
    flat.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(5.0))
    c = limit(flat, "fore", 45.0)
    flat_gaps = {}
    for sx in (0.0, 1e-4, -0.5, 1.0):
        flat.pose.bones["up"].scale = (sx, 1.0, 1.0)
        c.use_limit_y = False   # Y off: whatever the scale, nothing is limited.
        flat_gaps["%g_off" % sx] = muted_gap(flat, "fore", c)
        c.use_limit_y = True   # Y on: only where the pose is verified within range (or the twist undefined).
        c.mute = True
        bpy.context.view_layer.update()
        seen = _anchored_twist(flat, "fore", "up") if sx != 0.0 else None
        c.mute = False
        if seen is not None and abs(seen) < 44.0:
            flat_gaps["%g_y_in_range" % sx] = muted_gap(flat, "fore", c)
    # Inheriting rotation from a parent whose frame is undefined (its length scaled to nothing): left as it came.
    flat.pose.bones["up"].scale = (1.0, 1e-9, 1.0)
    flat.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    c.use_limit_y = True
    flat_gaps["undefined_parent_y"] = muted_gap(flat, "fore", c)
    flat.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(5.0))
    flat.pose.bones["up"].scale = (1.0, 1.0, 1.0)
    flat_ok = (all(v == 0.0 for v in flat_gaps.values())
               and "-0.5_y_in_range" in flat_gaps and "1_y_in_range" in flat_gaps)
    # An armature object scaled to nothing on an axis (no inverse): a constraint that changes nothing (zero influence,
    # muted, or the pose already in range) leaves the bone's pose exactly as with no constraint at all.
    zero = _bones("TwistZeroObject", {"up": (None, 0.0, 0.3, 0.0), "fore": ("up", 0.3, 0.6, 0.0)}, -64.0,
                  generated=False)
    zero.pose.bones["fore"].rotation_mode = 'QUATERNION'
    zero.pose.bones["fore"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(20.0))
    zero_gaps = {}
    for tag, scale in (("x_0", (0.0, 1.0, 1.0)), ("z_0", (1.0, 1.0, 0.0))):
        zero.scale = scale
        bpy.context.view_layer.update()
        bare = zero.pose.bones["fore"].matrix.copy()
        c = limit(zero, "fore", 45.0)
        for state_tag, influence, mute in (("zero_influence", 0.0, False), ("muted", 1.0, True),
                                           ("in_range", 1.0, False)):
            c.influence, c.mute = influence, mute
            bpy.context.view_layer.update()
            got = zero.pose.bones["fore"].matrix
            zero_gaps["%s_%s" % (tag, state_tag)] = max(abs(a - b) for ra, rb in zip(got, bare) for a, b in zip(ra, rb))
        zero.pose.bones["fore"].constraints.remove(c)
        # In World space too: a root bone turned 60 with a +-45 limit is left exactly as with no constraint (a roll
        # would be written back through the object's zero inverse).
        zero.pose.bones["up"].rotation_mode = 'QUATERNION'
        zero.pose.bones["up"].rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
        bpy.context.view_layer.update()
        bare_up = zero.pose.bones["up"].matrix.copy()
        cw = limit(zero, "up", 45.0)
        cw.owner_space = 'WORLD'
        bpy.context.view_layer.update()
        got = zero.pose.bones["up"].matrix
        zero_gaps["%s_world_active" % tag] = max(abs(a - b) for ra, rb in zip(got, bare_up) for a, b in zip(ra, rb))
        zero.pose.bones["up"].constraints.remove(cw)
        zero.pose.bones["up"].rotation_quaternion = Quaternion()
    zero.scale = (1.0, 1.0, 1.0)
    flat_gaps.update(("zero_object_" + k, v) for k, v in zero_gaps.items())
    flat_ok &= len(zero_gaps) == 8 and all(v == 0.0 for v in zero_gaps.values())
    # (3) Eligibility through the read-back pair, on a re-parented copy of the generated Rigify rig.
    from angelo_agent import rig_twist
    rigify = next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id")
                  and "DEF-forearm.L" in o.data.bones and "DEF-forearm.L" in dict(rig_twist.marked(o)))
    copy = rigify.copy()
    copy.data = rigify.data.copy()
    copy.name = "RigifyReparented"
    bpy.context.scene.collection.objects.link(copy)
    for other in bpy.context.selected_objects:
        other.select_set(False)
    bpy.context.view_layer.objects.active = copy
    bpy.ops.object.mode_set(mode='EDIT')
    copy.data.edit_bones["DEF-forearm.L"].parent = copy.data.edit_bones["DEF-upper_arm.L"]
    copy.data.edit_bones["DEF-forearm.L"].use_connect = False
    bpy.ops.object.mode_set(mode='OBJECT')
    ok, skipped = rig_twist_pose.eligible(copy)
    ctrl_ok = "forearm_fk.L" in [b for b, _ in ok] and "DEF-forearm.L" not in [b for b, _ in ok]
    # Without an aligned FK control on ORG-forearm.L, DEF-forearm.L is skipped (never limited directly).
    org_fore = copy.pose.bones.get("ORG-forearm.L")
    if org_fore is not None:
        for con in list(org_fore.constraints):
            org_fore.constraints.remove(con)
    ok2, skipped2 = rig_twist_pose.eligible(copy)
    pair_ok = ctrl_ok and "DEF-forearm.L" in skipped2 and "DEF-forearm.L" not in [b for b, _ in ok2]
    check("native_twist_frames_follow_blender_local", hinge_ok and flat_ok,
          {"hinge": gaps, "flat": {k: round(v, 9) for k, v in flat_gaps.items()}})
    check("posing_limit_needs_the_readback_pair", pair_ok, {"ok": [b for b, _ in ok], "skipped2": sorted(skipped2)})


def _anchored_twist(obj, child, parent):
    """Degrees of ``child``'s twist against ``parent`` from their rest turn, each frame taken along its own Y axis
    (X with its Y part removed, Z = X x Y): the measurement Angelo reads back, written out here independently."""
    from mathutils import Matrix

    def frame(m):
        y = m.col[1].to_3d().normalized()
        x = m.col[0].to_3d() - y * m.col[0].to_3d().dot(y)
        x = x.normalized() if x.length > 1e-12 else y.cross(m.col[2].to_3d()).normalized()
        return Matrix((x, y, x.cross(y))).transposed()
    bones, pose = obj.data.bones, obj.pose.bones
    rest = frame(bones[parent].matrix_local.inverted() @ bones[child].matrix_local)
    local = (frame(pose[parent].matrix) @ rest).inverted() @ frame(pose[child].matrix)
    return math.degrees(local.to_quaternion().to_swing_twist('Y')[1])


def posing_ownership_case():
    """Limit While Posing as Angelo reads it back, owned by its mark, reconciled in place. (1) A forearm turned 120 by
    hand, range 45, its upper arm's scale animated non-uniformly (0.5, 1, 1) to (1, 0.6, 1.4): on every sampled frame
    the forearm reads 45 against the upper arm, each frame along its own length (Blender's native mode matching
    Angelo's measurement, not the parent's scale). (2) The generated limit with its Swing Twist (Y) box cleared is
    still the feature's and goes with Off; an artist's Limit Rotation given the very same drivers is not, and stays.
    (3) Reset keeps a surviving limit in its slot (before the artist's Copy Rotation), with its new name and an extra
    driver, and Undo takes the Reset back. (4) A deleted endpoint or a deleted switch
    turns the limit off (the drivers' fallbacks); restored, it holds again."""
    from angelo_agent import rig_twist, rig_twist_pose
    names = {role: "own_" + role for role in MIXAMO}
    rig = humanoid("PosingOwn", names, 1.6, 0, clavicles=True, root=True)
    rig.location.x = 80.0
    explicit(rig, names, {"LeftLowerArm": 45.0})
    bpy.context.view_layer.objects.active = rig
    rig_twist_pose.add(rig)
    upper, fore = rig.pose.bones[names["LeftUpperArm"]], rig.pose.bones[names["LeftLowerArm"]]
    fore.rotation_mode = 'QUATERNION'
    fore.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(120.0))
    upper.scale = (0.5, 1.0, 1.0)
    upper.keyframe_insert("scale", frame=1)
    upper.scale = (1.0, 0.6, 1.4)
    upper.keyframe_insert("scale", frame=21)
    read = []
    for f in (1, 7, 14, 21):
        bpy.context.scene.frame_set(f)
        read.append(round(_anchored_twist(rig, fore.name, upper.name), 2))
    bpy.context.scene.frame_set(1)
    scale_ok = all(abs(t - 45.0) < 0.05 for t in read)
    # (2) Ownership by mark.
    spine = rig.pose.bones[names["Spine"]]
    artist = spine.constraints.new('LIMIT_ROTATION')
    rig_twist_pose._drive(rig, spine.name, artist)   # Identical bindings, no mark: the artist's own.
    generated = next(c for pb, c in rig_twist_pose.owned(rig) if pb == fore)
    generated.use_swing_twist_y = False
    still_owned = any(c == generated for _pb, c in rig_twist_pose.owned(rig))
    # A copy of the constraint alone (as Duplicate and Copy to Selected make it: no drivers) is the person's own.
    copied = fore.constraints.copy(generated)
    copied.name = "Artist duplicate"
    copy_unmarked = not copied.is_twist_posing_limit
    # Copy Constraints to Selected Bones (in Pose Mode, as the person runs it) replaces the hand's stack with copies of
    # the forearm's. (a) Over the hand's own generated limit: its feature drivers go with it, and the copies (which
    # land on the same names) are unmarked and undriven. (b) Over an artist's unmarked Limit Rotation of that name with
    # its own influence driver: the copies are unmarked, and the artist's driver stays, through Off too.
    hand = rig.pose.bones[names["LeftHand"]]
    if not any(pb == hand for pb, _c in rig_twist_pose.owned(rig)):
        rig_twist_pose.add(rig)
    feature_paths = {c.path_from_id(prop) for pb, c in rig_twist_pose.owned(rig) if pb == hand
                     for prop, _k, _e, _f in rig_twist_pose.DRIVEN}

    def bulk_copy():
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='POSE')
        with bpy.context.temp_override(object=rig, active_object=rig, active_pose_bone=fore,
                                       selected_pose_bones=[hand]):
            done = bpy.ops.pose.constraints_copy()
        bpy.ops.object.mode_set(mode='OBJECT')
        return done

    def driven(paths):
        return {f.data_path for f in rig.animation_data.drivers if f.data_path in paths}

    def refetch():
        """The pose bones again by name: the copy and clear operators rebuild the pose, so older references die."""
        return (rig.pose.bones[names["LeftLowerArm"]], rig.pose.bones[names["LeftHand"]],
                rig.pose.bones[names["Spine"]])
    generated_name, artist_name = generated.name, artist.name
    all_bound = len(feature_paths) == 3 and driven(feature_paths) == feature_paths   # Before: the hand's limit bound.
    expected_stack = [(c.name, c.type) for c in fore.constraints]
    copied_over_marked = bulk_copy()
    fore, hand, spine = refetch()
    retired = (all_bound and not driven(feature_paths)
               and [(c.name, c.type) for c in hand.constraints] == expected_stack
               and not any(getattr(c, "is_twist_posing_limit", False) for c in hand.constraints))
    for c in list(hand.constraints):
        hand.constraints.remove(c)
    occupied = hand.constraints.new('LIMIT_ROTATION')
    occupied.name = generated_name   # The artist's own, unmarked, with its own driver on influence.
    artist_path = occupied.path_from_id("influence")
    occupied.driver_add("influence").driver.expression = "1"
    copied_over_artist = bulk_copy()
    fore, hand, spine = refetch()
    generated, artist = fore.constraints[generated_name], spine.constraints[artist_name]
    bulk_unmarked = (copied_over_marked == {'FINISHED'} and copied_over_artist == {'FINISHED'} and retired
                     and [(c.name, c.type) for c in hand.constraints] == expected_stack
                     and not any(getattr(c, "is_twist_posing_limit", False) for c in hand.constraints))
    copy_unmarked &= bulk_unmarked
    # The generated limit with every one of its drivers removed is still the feature's: Off finds and removes it.
    for prop, _key, _expr, _fallback in rig_twist_pose.DRIVEN:
        generated.driver_remove(prop)
    still_owned &= any(c == generated for _pb, c in rig_twist_pose.owned(rig))
    bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', armature=rig.name, enable=False)
    drivers = [f.data_path for f in rig.animation_data.drivers]
    artist_driver = [f for f in rig.animation_data.drivers if f.data_path == artist_path]
    try:
        rig.path_resolve(artist_path)   # The artist's driver still drives a constraint after Off.
        resolves = True
    except ValueError:
        resolves = False
    hand_after_off = [(c.name, c.type) for c in rig.pose.bones[names["LeftHand"]].constraints]   # Copies kept.
    owner_ok = (still_owned and copy_unmarked and "Artist duplicate" in [c.name for c in fore.constraints]
                and hand_after_off == expected_stack
                and len(artist_driver) == 1 and artist_driver[0].driver.expression == "1" and resolves
                and not rig_twist_pose.owned(rig) and artist.name in [c.name for c in spine.constraints]
                and sum(1 for d in drivers if artist.name in d) == 3 and not any(fore.name in d for d in drivers))
    fore.constraints.remove(fore.constraints["Artist duplicate"])
    # Clear Pose Constraints on a bone carrying a generated limit, then a constraint of that very name: the feature's
    # bindings leave with the cleared limit (checked right after Clear), so the newcomer is unbound and unmarked, and
    # Off leaves it alone.
    rig_twist_pose.add(rig)
    hand_limit = next(c for pb, c in rig_twist_pose.owned(rig) if pb == hand)
    limit_name = hand_limit.name   # Whatever the hand's stack made of it (a copy may already hold the plain name).
    hand_paths = {hand_limit.path_from_id(prop) for prop, _k, _e, _f in rig_twist_pose.DRIVEN}
    bound_before = len(hand_paths) == 3 and driven(hand_paths) == hand_paths
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='POSE')
    with bpy.context.temp_override(object=rig, active_object=rig, selected_pose_bones=[hand]):
        cleared_ok = bpy.ops.pose.constraints_clear() == {'FINISHED'}
    bpy.ops.object.mode_set(mode='OBJECT')
    fore, hand, spine = refetch()
    emptied = len(hand.constraints) == 0
    retired_at_clear = not driven(hand_paths)
    same = hand.constraints.new('LIMIT_ROTATION')
    same.name = limit_name
    same_named = same.name == limit_name
    bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', armature=rig.name, enable=False)
    fore, hand, spine = refetch()
    clear_ok = (cleared_ok and bound_before and emptied and retired_at_clear and same_named
                and [c.name for c in hand.constraints] == [limit_name] and not driven(hand_paths)
                and not hand.constraints[0].is_twist_posing_limit)
    # Copy Constraints to Selected Objects over an object whose marked constraint has a driver: that driver goes with
    # it, and the source's own stack (told apart by its values and an extra constraint) lands unmarked.
    src_empty = bpy.data.objects.new("TwistSourceEmpty", None)
    dst_empty = bpy.data.objects.new("TwistDestEmpty", None)
    for empty in (src_empty, dst_empty):
        bpy.context.scene.collection.objects.link(empty)
        mark = empty.constraints.new('LIMIT_ROTATION')
        mark.name, mark.is_twist_posing_limit = rig_twist_pose.NAME, True
    src_empty.constraints[0].max_y = 0.25
    src_empty.constraints.new('COPY_LOCATION').name = "Source own"
    dst_path = dst_empty.constraints[0].path_from_id("influence")
    dst_empty.constraints[0].driver_add("influence").driver.expression = "v != 0"
    with bpy.context.temp_override(object=src_empty, active_object=src_empty,
                                   selected_editable_objects=[dst_empty]):
        object_copied = bpy.ops.object.constraints_copy() == {'FINISHED'}
    dst_stack = [(c.name, c.type, getattr(c, "is_twist_posing_limit", False)) for c in dst_empty.constraints]
    object_ok = (object_copied and not any(
        f.data_path == dst_path for f in (dst_empty.animation_data.drivers if dst_empty.animation_data else ()))
        and dst_stack == [(rig_twist_pose.NAME, 'LIMIT_ROTATION', False), ("Source own", 'COPY_LOCATION', False)]
        and abs(dst_empty.constraints[0].max_y - 0.25) < 1e-6 and src_empty.constraints[0].is_twist_posing_limit)
    owner_ok &= clear_ok and object_ok
    state["details"]["posing_clear_and_object_copy"] = {
        "clear": clear_ok, "object": object_ok, "cleared_ok": cleared_ok, "bound_before": bound_before,
        "emptied": emptied, "retired_at_clear": retired_at_clear, "limit_name": limit_name,
        "hand_paths": sorted(hand_paths), "still_driven": sorted(driven(hand_paths)),
        "hand_stack": [c.name for c in hand.constraints], "object_copied": object_copied,
        "dst_drivers": [f.data_path for f in (dst_empty.animation_data.drivers if dst_empty.animation_data else ())],
        "dst_stack": dst_stack}
    for c in list(hand.constraints):   # The bulk copies (and the artist's driver) out of the way of the later cases.
        hand.constraints.remove(c)
    for f in [f for f in rig.animation_data.drivers if f.data_path == artist_path]:
        rig.animation_data.drivers.remove(f)
    # (3) Reset in place.
    rig_twist_pose.add(rig)
    mine = next(c for pb, c in rig_twist_pose.owned(rig) if pb == fore)
    mine.name = "Renamed in place"
    copy = fore.constraints.new('COPY_ROTATION')
    copy.name, copy.mix_mode, copy.influence = "Artist copy", 'ADD', 0.0
    extra = mine.driver_add("max_x").driver
    extra.type, extra.expression = 'SCRIPTED', "0.5"
    mine.driver_remove("min_y")   # A binding lost before Reset: Reset restores it in place.
    before = [c.name for c in fore.constraints]
    bpy.ops.ed.undo_push(message="Before Reset")
    reset = bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True, armature=rig.name)
    rig = bpy.data.objects["PosingOwn"]
    fore = rig.pose.bones[names["LeftLowerArm"]]
    after = [c.name for c in fore.constraints]
    paths = [f.data_path for f in rig.animation_data.drivers]
    kept = (reset == {'FINISHED'} and after == before and 'constraints["Renamed in place"].max_x' in
            "".join(paths) and 'constraints["Renamed in place"].min_y' in "".join(paths)
            and sum(1 for p in paths if "Renamed in place" in p) == 4)
    bpy.ops.ed.undo()
    rig = bpy.data.objects["PosingOwn"]
    fore = rig.pose.bones[names["LeftLowerArm"]]
    undone = ([c.name for c in fore.constraints] == before
              and abs(fore[rig_twist.MAX_KEY] - math.radians(45.0)) < 1e-6)   # Reset gave it a body's 80.
    # (4) Fallbacks, against the same bone with the limit muted (its parent's scale still keyed at this frame).
    limit = next(c for pb, c in rig_twist_pose.owned(rig) if pb == fore)
    limit.mute = True
    bpy.context.view_layer.update()
    free = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
    limit.mute = False
    bpy.context.view_layer.update()
    held = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
    saved_max, saved_on = fore[rig_twist.MAX_KEY], fore[rig_twist.ON_KEY]
    del fore[rig_twist.MAX_KEY]
    rig.update_tag()
    bpy.context.view_layer.update()
    opened = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
    fore[rig_twist.MAX_KEY] = saved_max
    del fore[rig_twist.ON_KEY]
    rig.update_tag()
    bpy.context.view_layer.update()
    switched_off = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
    fore[rig_twist.ON_KEY] = saved_on
    rig.update_tag()
    bpy.context.view_layer.update()
    again = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
    fallback_ok = (abs(held - 45.0) < 0.05 and free > 50.0 and abs(opened - free) < 0.05
                   and abs(switched_off - free) < 0.05 and abs(again - 45.0) < 0.05)
    check("posing_limit_reads_as_angelo_under_parent_scale", scale_ok, {"read": read})
    state["details"]["posing_bulk_copy"] = {"feature_paths": sorted(feature_paths), "all_bound": all_bound,
                                            "retired": retired, "expected_stack": expected_stack,
                                            "copied": [sorted(copied_over_marked), sorted(copied_over_artist)],
                                            "artist_driver": len(artist_driver), "resolves": resolves}
    check("posing_limit_is_owned_by_its_mark", owner_ok, {"still_owned": still_owned, "drivers": len(drivers),
                                                           "copy_unmarked": copy_unmarked})
    check("posing_reset_keeps_limits_in_place", kept and undone, {"before": before, "after": after, "undone": undone})
    check("posing_limit_drivers_fall_back_open", fallback_ok,
          {"free": round(free, 2), "held": round(held, 2), "opened": round(opened, 2),
           "switched_off": round(switched_off, 2),
           "again": round(again, 2)})


def posing_case():
    """Limit While Posing on Mixamo-style rigs with and without clavicles: every marked bone hanging from its role
    parent's bone (the whole role map: hips and clavicles too) gets the native limit, a bone that does not inherit its
    parent's rotation is skipped and named; a forearm with a range of 80 turned 150 by hand evaluates at 80; an edit of
    the range in the panel's property holds at once (a driver, no Python); a constraint is the feature's by its mark,
    not its name (an artist's own "Angelo Twist Limit" stays, a renamed generated one is still found); an armature
    with nothing to limit changes nothing; the limit sits before Angelo's IK whichever was added first, and the hand
    evaluates the same either way; turning it off removes every constraint and driver; the operator is one Undo step.
    Its cost is the rig's evaluation time with and without it."""
    from angelo_agent import ik_controls, rig_twist, rig_twist_pose
    sets = {}
    for clavicles in (True, False):
        names = {role: "pose%d_" % clavicles + role for role in MIXAMO}
        rig = humanoid("PosingSet%d" % clavicles, names, 1.6, 0, clavicles=clavicles, root=True)
        rig.location.x = 60.0 + 3.0 * clavicles
        rig_twist.write(rig)
        if not clavicles:
            rig.data.bones[names["LeftLowerArm"]].use_inherit_rotation = False
        bones, skipped = rig_twist_pose.add(rig)
        marked = {n for n, _ in rig_twist.marked(rig)}
        installed = {pb.name for pb, _c in rig_twist_pose.owned(rig)}   # The constraints really there.
        sets[clavicles] = (installed == set(bones) == marked - set(skipped), sorted(skipped))
    sets_ok = sets[True] == (True, []) and sets[False] == (True, ["pose0_LeftLowerArm"])
    names = {role: "pose_" + role for role in MIXAMO}
    tgt = humanoid("Posing", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 44.0
    explicit(tgt, names, {"LeftLowerArm": 80.0})   # Known (this straight elbow's own is the provisional arc).
    artist = tgt.pose.bones[names["Spine"]].constraints.new('LIMIT_ROTATION')
    artist.name = rig_twist_pose.NAME   # The artist's own, same name, no drivers: never the feature's.
    bpy.context.view_layer.objects.active = tgt

    def seconds():
        import time
        spent = []
        for _ in range(40):
            tgt.update_tag(refresh={'DATA'})
            started = time.perf_counter()
            bpy.context.view_layer.update()
            spent.append(time.perf_counter() - started)
        return sorted(spent)[len(spent) // 2]
    without = seconds()
    empty = bpy.data.objects.new("PosingEmpty", bpy.data.armatures.new("PosingEmpty"))
    bpy.context.scene.collection.objects.link(empty)
    nothing = rig_twist_pose.add(empty) == ([], [])
    bpy.ops.ed.undo_push(message="Before posing limits")
    result = bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', True, armature=tgt.name, enable=True)
    tgt = bpy.data.objects["Posing"]
    on = [pb.name for pb, _c in rig_twist_pose.owned(tgt)]
    pb = tgt.pose.bones[names["LeftLowerArm"]]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(150.0))
    bpy.context.view_layer.update()
    held = math.degrees(abs(twists(tgt)["LeftLowerArm"]))
    pb[rig_twist.MAX_KEY], pb[rig_twist.MIN_KEY] = math.radians(30.0), -math.radians(30.0)
    tgt.update_tag()
    bpy.context.view_layer.update()
    edited = math.degrees(abs(twists(tgt)["LeftLowerArm"]))
    with_limits = seconds()
    state["seconds"]["evaluate_without_posing_limits"] = round(without * 1000.0, 3)
    state["seconds"]["evaluate_with_posing_limits"] = round(with_limits * 1000.0, 3)
    generated = next(c for c in pb.constraints if (pb, c) in [(p, c2) for p, c2 in rig_twist_pose.owned(tgt)])
    generated.name = "Renamed by the artist"
    renamed_found = any(c.name == "Renamed by the artist" for _p, c in rig_twist_pose.owned(tgt))
    check("posing_limits_hold_and_follow_the_panel", result == {'FINISHED'} and names["LeftLowerArm"] in on
          and names["Hips"] not in on and abs(held - 80.0) < 0.6 and abs(edited - 30.0) < 0.6 and sets_ok
          and nothing and renamed_found,
          {"limited": len(on), "held": round(held, 2), "edited": round(edited, 2), "sets": sets,
           "ms": [state["seconds"]["evaluate_without_posing_limits"], state["seconds"]["evaluate_with_posing_limits"]]})
    # Angelo's IK added after the posing limits, and before them on a twin: the limit first either way, the same hand.
    hands = {}
    for order in ("posing_first", "ik_first"):
        tn = {role: order + "_" + role for role in MIXAMO}
        twin = humanoid("IKOrder_" + order, tn, 1.6, 0, clavicles=True, root=True)
        twin.location.x = 70.0 + (4.0 if order == "ik_first" else 0.0)
        explicit(twin, tn, {"LeftHand": 20.0})
        bpy.context.view_layer.objects.active = twin
        if order == "posing_first":
            rig_twist_pose.add(twin)
            ik_controls.add_ik_controls(twin)
        else:
            ik_controls.add_ik_controls(twin)
            rig_twist_pose.add(twin)
        hand = twin.pose.bones[tn["LeftHand"]]
        kinds = [c.name for c in hand.constraints]
        owned = [o for _p, o in rig_twist_pose.owned(twin)]
        limit_at = next(i for i, c in enumerate(hand.constraints) if any(c == o for o in owned))
        ik_at = [i for i, c in enumerate(hand.constraints) if c.name in ik_controls.OURS]
        effector = twin.pose.bones["IK_" + tn["LeftHand"]]
        effector.rotation_mode = 'QUATERNION'
        effector.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(120.0))
        ik_controls.set_ik_fk(twin, 'IK', snap=False)
        bpy.context.view_layer.update()
        hands[order] = (all(limit_at < i for i in ik_at), kinds,
                        (hand.matrix.to_3x3() @ twin.data.bones[tn["LeftHand"]].matrix_local.to_3x3().inverted()))
    same = max(abs(a - b) for ra, rb in zip(hands["posing_first"][2], hands["ik_first"][2]) for a, b in zip(ra, rb))
    check("posing_limit_before_ik_either_order", hands["posing_first"][0] and hands["ik_first"][0] and same < 1e-5,
          {"orders": {k: v[1] for k, v in hands.items()}, "hand_difference": round(same, 7)})
    off = bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', True, armature=tgt.name, enable=False)
    drivers = tgt.animation_data.drivers if tgt.animation_data else ()
    kept_artist = any(c.name == rig_twist_pose.NAME for c in tgt.pose.bones[names["Spine"]].constraints)
    gone = not rig_twist_pose.enabled(tgt) and not any(
        "Renamed by the artist" in f.data_path or rig_twist_pose.NAME in f.data_path for f in drivers)
    bpy.ops.ed.undo()
    back = rig_twist_pose.enabled(bpy.data.objects["Posing"])
    check("posing_limits_come_off_and_undo", off == {'FINISHED'} and gone and back and kept_artist,
          {"gone": gone, "back_after_undo": back, "artist_constraint_kept": kept_artist})


def _bones(name, spans, x, generated=True):
    """An armature of vertical bones (twists add): {name: (parent, head z, tail z, head x)}; ``generated``: marked as
    a Rigify-generated rig (``rig_id``), where an ``ORG-`` original can stand in at all."""
    arm = bpy.data.armatures.new(name)
    if generated:
        arm["rig_id"] = "angelo-test"
    obj = bpy.data.objects.new(name, arm)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = x
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    for bone, (parent, a, b, hx) in spans.items():
        eb = arm.edit_bones.new(bone)
        eb.head, eb.tail, eb.roll = (hx, 0.0, a), (hx, 0.0, b), 0.0
    for bone, (parent, _a, _b, _x) in spans.items():
        if parent:
            arm.edit_bones[bone].parent = arm.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    return obj


def _pair_twist(obj, child, parent):
    """Degrees of ``child``'s twist about its length against ``parent`` from their rest turn, by Blender's own
    swing-twist (each frame normalized): the oracle for the pair the read-back rule names."""
    bones, pose = obj.data.bones, obj.pose.bones
    base = pose[parent].matrix.to_3x3().normalized() @ (bones[parent].matrix_local.to_3x3().inverted()
                                                        @ bones[child].matrix_local.to_3x3())
    return math.degrees((base.inverted() @ pose[child].matrix.to_3x3().normalized()).to_quaternion()
                        .to_swing_twist('Y')[1])


def generator_mark_case():
    """Which bones are read is decided by the generator's mark and names alone (rig_twist_read.joint_bones): on an
    armature marked as Rigify-generated (``rig_id``) a DEF- role bone with an ORG- original is read on it, on any
    other armature each role bone is read itself. The review layouts (r14, r15) are built twice, marked and unmarked,
    and every reading equals Blender's swing-twist of the pair the rule names (limit 20): a helper rolled 70 copied in
    full by the first segment (sibling, then as its parent); a place-only original turned 70 with a neutral helper; a
    forearm hanging from the first segment with the second rolled 40. Stated: on a marked rig whose DEF- bones were
    edited away from their ORG- originals, the read-back reports the ORG- joint (the sibling: nothing past, though the
    deforming bone turns 70); unmarked, the deforming bone itself (50 past)."""
    from angelo_agent import rig_twist
    twenty = (-math.radians(20.0), math.radians(20.0))
    results, ok = {}, True
    layouts = {
        "sibling": dict(helper=70.0, org=0.0, helper_parent=False, forearm_on_first=False, second=0.0),
        "parent": dict(helper=70.0, org=0.0, helper_parent=True, forearm_on_first=False, second=0.0),
        "place_only": dict(helper=0.0, org=70.0, helper_parent=False, forearm_on_first=False, second=0.0),
        "forearm_on_first": dict(helper=70.0, org=0.0, helper_parent=False, forearm_on_first=True, second=40.0)}
    x = -66.0
    for tag, lay in layouts.items():
        for generated in (True, False):
            x -= 2.0
            spans = {"sh": (None, 0.0, 0.1, 0.0), "ORG-upper_arm.L": ("sh", 0.1, 0.5, 0.0),
                     "helper": ("sh", 0.1, 0.3, 0.0),
                     "DEF-upper_arm.L": ("helper" if lay["helper_parent"] else "sh", 0.1, 0.3, 0.0),
                     "DEF-upper_arm.L.001": ("DEF-upper_arm.L", 0.3, 0.5, 0.0),
                     "DEF-forearm.L": ("DEF-upper_arm.L" if lay["forearm_on_first"] else "DEF-upper_arm.L.001",
                                       0.5, 0.8, 0.0)}
            obj = _bones("Mark%s%d" % (tag.title().replace("_", ""), generated), spans, x, generated)
            for bone, degrees in (("helper", lay["helper"]), ("ORG-upper_arm.L", lay["org"]),
                                  ("DEF-upper_arm.L.001", lay["second"])):
                pb = obj.pose.bones[bone]
                pb.rotation_mode = 'QUATERNION'
                pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(degrees))
            c = obj.pose.bones["DEF-upper_arm.L"].constraints.new('COPY_TRANSFORMS')
            c.target, c.subtarget = obj, "helper"
            c = obj.pose.bones["DEF-upper_arm.L"].constraints.new('COPY_LOCATION')
            c.target, c.subtarget = obj, "ORG-upper_arm.L"
            bpy.context.view_layer.update()
            roles = {"LeftShoulder": "sh", "LeftUpperArm": "DEF-upper_arm.L", "LeftLowerArm": "DEF-forearm.L"}
            said = rig_twist.past(rig_twist.Prepared(obj, roles, {"LeftUpperArm": twenty, "LeftLowerArm": twenty}))
            said = {r: round(d, 2) for r, d in (said or {}).items()}
            upper = "ORG-upper_arm.L" if generated else "DEF-upper_arm.L"   # The rule, written out by name.
            expected = {}
            for role, child, parent in (("LeftUpperArm", upper, "sh"), ("LeftLowerArm", "DEF-forearm.L", upper)):
                past_by = abs(_pair_twist(obj, child, parent)) - 20.0
                if past_by > 0.5:
                    expected[role] = round(past_by, 2)
            agree = set(said) == set(expected) and all(abs(said[r] - expected[r]) < 0.6 for r in said)
            kind = rig_twist.Prepared(obj, roles, {"LeftUpperArm": twenty, "LeftLowerArm": twenty}).read_kind()
            agree &= kind == ("controls" if generated else "bones")   # Marked: upper arm on ORG-, forearm itself.
            # Only the forearm measured: marked, its reference alone is an original, and that is said.
            fore_only = rig_twist.Prepared(obj, roles, {"LeftLowerArm": twenty}).read_kind()
            agree &= fore_only == ("controls" if generated else "bones")
            ok &= agree and rig_twist.joint_bones(obj, "DEF-upper_arm.L") == (upper, upper)
            results["%s_%s" % (tag, "marked" if generated else "unmarked")] = {"said": said, "oracle": expected}
    stated = (results["sibling_marked"]["said"].get("LeftUpperArm") is None
              and 49.0 < results["sibling_unmarked"]["said"].get("LeftUpperArm", 0.0) < 51.0
              and 49.0 < results["place_only_marked"]["said"].get("LeftUpperArm", 0.0) < 51.0
              and results["place_only_unmarked"]["said"].get("LeftUpperArm") is None)
    check("joint_read_by_generator_mark", ok and stated, results)


def rigify_controls_case():
    """On generated Rigify rigs (the human and the basic human metarigs), the read-back is the joint the FK
    controls turn: with the upper arm's FK control turned 70 about its length and a range of 20, the upper arm reads
    50 past (Blender's swing-twist of ORG-upper_arm against ORG-shoulder minus 20) whether its tweak control is
    rolled 0, 1 or 30 degrees (either side of any small cutoff: the reading never switches bones), and the receipt
    and report say what was read ("controls"); a Mixamo-style rig reads its bones ("bones", mixamo_case)."""
    from angelo_agent import rig_twist
    found = {}
    for kind, add in (("human", bpy.ops.object.armature_human_metarig_add),
                      ("basic", bpy.ops.object.armature_basic_human_metarig_add)):
        for other in bpy.context.selected_objects:
            other.select_set(False)
        before = {o.name for o in bpy.data.objects}
        add()
        meta = bpy.context.view_layer.objects.active
        meta.location.x = 90.0 + (4.0 if kind == "basic" else 0.0)
        bpy.ops.pose.rigify_generate()
        rig = next(o for o in bpy.data.objects if o.name not in before and o is not meta and o.type == 'ARMATURE')
        bpy.ops.object.mode_set(mode='OBJECT')
        roles = {"LeftShoulder": "DEF-shoulder.L", "LeftUpperArm": "DEF-upper_arm.L"}
        prepared = rig_twist.Prepared(rig, roles, {"LeftUpperArm": (-math.radians(20.0), math.radians(20.0))})
        for pb in rig.pose.bones:
            if "IK_FK" in pb.keys():
                pb["IK_FK"] = 1.0
        fk = rig.pose.bones["upper_arm_fk.L"]
        fk.rotation_mode = 'QUATERNION'
        fk.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(70.0))
        tweak = rig.pose.bones["upper_arm_tweak.L"]
        tweak.rotation_mode = 'QUATERNION'
        readings = {}
        for degrees in (0.0, 1.0, 30.0):
            tweak.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(degrees))
            bpy.context.view_layer.update()
            said = (rig_twist.past(prepared) or {}).get("LeftUpperArm", 0.0)
            oracle = abs(_pair_twist(rig, "ORG-upper_arm.L", "ORG-shoulder.L")) - 20.0
            readings[degrees] = (round(said, 2), round(oracle, 2))
        from angelo_agent import body_pose
        bare = rig_twist.Prepared(rig, roles, {}).read_kind()   # No range: nothing measured, nothing said.
        bpy.context.view_layer.objects.active = rig
        hand = tuple(rig.matrix_world @ rig.pose.bones["DEF-hand.L"].head)
        posed = {}
        for case in ("defaults", "all_off"):   # Range of Motion on both times; the second with every range off.
            if case == "all_off":
                rig_twist.write(rig)
                for name, _role in rig_twist.marked(rig):
                    rig.pose.bones[name][rig_twist.ON_KEY] = False
            solved = body_pose.pose_body(rig, {"LeftHand": hand})
            body_pose.apply(rig, solved)
            posed[case] = (solved.get("twist_read"), len(rig_twist.read_note(rig, solved.get("twist_read"))))
        found[kind] = {"readings": readings, "reads": rig_twist.reads_controls(rig), "bare": bare,
                       "pose_body_read": posed,
                       "note": len(rig_twist.read_note(rig, "controls")) == 1 and not rig_twist.read_note(rig, "bones")
                       and not rig_twist.read_note(rig, "none") and prepared.read_kind() == "controls"}
    ok = all(v["reads"] and v["note"] and v["bare"] == "none"
             and v["pose_body_read"] == {"defaults": ("controls", 1), "all_off": ("none", 0)}
             and all(49.0 < s < 51.0 and abs(s - o) < 0.6 for s, o in v["readings"].values()) for v in found.values())
    check("rigify_reads_the_joint_its_controls_turn", ok, found)


def _reported(operator, **properties):
    """Run ``operator`` (from bpy.ops) as a click runs it; (result, [(level, line)] of what it reported, in order)."""
    import contextlib
    import io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        result = operator('EXEC_DEFAULT', True, **properties)
    levels = ("Debug", "Info", "Operator", "Property", "Warning", "Error Invalid Input", "Error Invalid Context",
              "Error Out of Memory", "Error")   # Every report type Blender prints (longest first where one prefixes).
    lines = []
    for line in buffer.getvalue().splitlines():
        level = next((name for name in levels if line.startswith(name + ": ")), None)
        if level is not None:
            lines.append((level, line[len(level) + 2:]))
    return result, lines


def operator_reports_case(src, rigify):
    """What the person sees, through the operators themselves (English; every report level captured): on the generated
    Rigify rig ``rigify`` (rigify_case's, its ranges set) Retarget and Pose Body report the disclosure exactly once, as
    the first information line, worded as expected here (both scoped limits), and Retarget's outcome names the action
    it just baked; a hand with no original measured against the forearm's original is disclosed too; nothing is
    disclosed once neither bone of the measured pair uses an original, nor with every range off; Retarget onto a rig
    whose only range is on its hips reports only its outcome."""
    from angelo_agent import rig_twist
    from angelo_agent.game_rig import role_map

    def expected(rig):
        return ("%s's twist was read on the joints its FK and IK controls turn, wherever a joint has a Rigify "
                "original: on those, neither a tweak control's own roll nor a deforming bone edited to turn apart "
                "from its original is included" % rig.name)

    def disclosed_once_first(lines, rig):
        return sum(1 for _level, text in lines if text == expected(rig)) == 1 and lines[0] == ("Info", expected(rig))

    def retarget_onto(target):
        before = target.animation_data.action if target.animation_data else None
        result, lines = _reported(bpy.ops.angelo.retarget_animation, source=src.name, target=target.name)
        action = target.animation_data.action if target.animation_data else None
        baked = action is not None and action is not before
        outcome = ("Info", "Retargeted onto %s as %s" % (target.name, action.name if action else ""))
        return result, lines, baked, outcome

    out, ok = {}, True
    result, lines, baked, outcome = retarget_onto(rigify)
    ok &= (result == {'FINISHED'} and baked and disclosed_once_first(lines, rigify) and len(lines) >= 2
           and lines[1] == outcome and all(level == "Warning" for level, _text in lines[2:]))
    out["retarget"] = {"result": sorted(result), "lines": lines, "baked": baked}

    def pose(rig, tag):
        bpy.context.view_layer.objects.active = rig
        hand = tuple(rig.matrix_world @ rig.pose.bones["DEF-hand.L"].head)
        result, lines = _reported(bpy.ops.angelo.pose_body, armature=rig.name, targets={'LEFT_HAND'}, left_hand=hand)
        out[tag] = {"result": sorted(result), "lines": lines}
        return result, lines

    only = rigify.copy()
    only.data = rigify.data.copy()
    only.name = "RigifyHandOnly"
    bpy.context.scene.collection.objects.link(only)
    # Every range off (Range of Motion on), the rig's originals all there: only the ordinary outcome.
    for name, _role in rig_twist.marked(only):
        only.pose.bones[name][rig_twist.ON_KEY] = False
    result, lines = pose(only, "pose_body_all_off")
    ok &= result == {'FINISHED'} and lines == [("Info", "Posed; every target reached")]
    # The hand's own range back on and the hand's original renamed away: the hand alone is measured, on itself,
    # against the forearm's original (only its reference is an original): disclosed.
    only.pose.bones["DEF-hand.L"][rig_twist.ON_KEY] = True
    only.data.bones["ORG-hand.L"].name = "kept_hand.L"
    roles = {r: n for r, n in role_map(only)[0].items() if r != "Root" and n in only.pose.bones}
    prepared = rig_twist.Prepared(only, roles, rig_twist.limits(only, roles))
    own, frame, _rest = prepared.reading()
    measured = rig_twist.measurable(roles, prepared.ranges)
    pair = (own.get("LeftHand"), frame.get(prepared.parent.get("LeftHand")))
    ok &= measured == {"LeftHand"} and pair == ("DEF-hand.L", "ORG-forearm.L")
    result, lines = pose(only, "pose_body_reference_only")
    ok &= result == {'FINISHED'} and disclosed_once_first(lines, only)
    # The forearm's original renamed away too: neither bone of the measured pair uses an original: nothing said.
    only.data.bones["ORG-forearm.L"].name = "kept_forearm.L"
    result, lines = pose(only, "pose_body_pair_without_originals")
    ok &= result == {'FINISHED'} and not any(text == expected(only) for _level, text in lines)
    hips_only = bpy.data.objects["HipsOnly"]
    result, lines, baked, outcome = retarget_onto(hips_only)
    ok &= result == {'FINISHED'} and baked and lines == [outcome]
    out["retarget_hips_only"] = {"result": sorted(result), "lines": lines, "baked": baked}
    out["reference_only_pair"] = {"measured": sorted(measured), "pair": pair}
    check("operators_disclose_what_they_read", ok, out)


def oversized_case():
    """Reset on a rig that grew past the bones Angelo reads roles from (2,049 here) after its ranges were saved: the
    role scan fails, so the operator refuses before any change and every saved range stays (audit #304); turning the
    posing limits on refuses the same way, and the ones already on stay."""
    from angelo_agent import rig_twist, rig_twist_pose
    from angelo_agent.skeleton_facts import MAX_BONES
    names = {role: "big_" + role for role in MIXAMO}
    big = humanoid("Oversized", names, 1.6, 0, clavicles=True, root=True)
    big.location.x = -60.0
    explicit(big, names, {"LeftLowerArm": 33.0})
    bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', armature=big.name, enable=True)
    posing = sorted(pb.name for pb, _ in rig_twist_pose.owned(big))
    before = {pb.name: {k: pb[k] for k in rig_twist.KEYS if k in pb.keys()} for pb in big.pose.bones}
    bpy.context.view_layer.objects.active = big
    bpy.ops.object.mode_set(mode='EDIT')
    for i in range(MAX_BONES + 1 - len(big.data.edit_bones)):
        eb = big.data.edit_bones.new("extra_%04d" % i)
        eb.head, eb.tail = (0.0, 2.0 + i * 1e-3, 0.0), (0.0, 2.0 + i * 1e-3, 0.05)
    bpy.ops.object.mode_set(mode='OBJECT')
    try:   # Refused with an error report (which raises when run from a script).
        result, said = bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', armature=big.name), ""
    except RuntimeError as error:
        result, said = {'CANCELLED'}, str(error)
    try:
        on, on_said = bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', armature=big.name, enable=True), ""
    except RuntimeError as error:
        on, on_said = {'CANCELLED'}, str(error)
    after = {pb.name: {k: pb[k] for k in rig_twist.KEYS if k in pb.keys()} for pb in big.pose.bones
             if pb.name in before}
    kept = sorted(pb.name for pb, _ in rig_twist_pose.owned(big))
    check("oversized_reset_refuses_and_keeps_every_range", result == {'CANCELLED'} and after == before
          and "more bones" in said and len(big.data.bones) == MAX_BONES + 1 and on == {'CANCELLED'}
          and "more bones" in on_said and posing and kept == posing,
          {"result": sorted(result), "said": said[:120], "bones": len(big.data.bones), "posing": len(posing),
           "kept": len(kept), "posing_said": on_said[:120]})


def winding_case():
    """A source forearm winding steadily to 292.5 degrees (7.5 a frame) retargeted onto a forearm with a range of 20:
    the request is read on from frame to frame (past the half-turn seam), so the baked twist rises to 20 and stays
    there; it never jumps to the other end (a history of the held value would flip it to -20 past 200)."""
    from angelo_agent import retarget
    s_names = {role: "wind_" + role.lower() for role in SOURCE}
    source = humanoid("WindSource", s_names, 1.8, 0, clavicles=True, root=False)
    source.location.y = 30.0
    walk(source, s_names)
    pb = source.pose.bones[s_names["LeftLowerArm"]]
    pb.rotation_mode = 'YXZ'
    for f in FRAMES:
        pb.rotation_euler = Euler((0.25, math.radians(7.5 * (f - 1)), 0.0), 'YXZ')
        pb.keyframe_insert("rotation_euler", frame=f)
    names = {role: "wnd_" + role for role in MIXAMO}
    tgt = humanoid("Winding", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 64.0
    explicit(tgt, names, {"LeftLowerArm": 20.0})
    retarget.retarget(source, tgt)
    seen = []
    for f in FRAMES:
        bpy.context.scene.frame_set(f)
        seen.append(math.degrees(twists(tgt)["LeftLowerArm"]))
    jump = max(abs((b - a + 180.0) % 360.0 - 180.0) for a, b in zip(seen, seen[1:]))
    check("winding_request_saturates_without_a_jump", jump <= 8.0 and abs(seen[-1] - 20.0) < 0.6 and min(seen) > -0.6,
          {"largest_step": round(jump, 2), "last": round(seen[-1], 2), "lowest": round(min(seen), 2)})


def settle_case():
    """Holds settle whatever order they are made in, and only changes that stand are kept. (1) Three written roles
    each read against an unwritten clavicle hanging below the next one processed (a chain in reverse order), all asked
    at 100 with ranges of 20: they settle at 20, 40 and 60 in the armature, every one within range. (2) Two arms whose
    clavicles (a local roll of 30) hang below the other arm, asked at 130 and 0: whatever is kept, every role the
    result calls held is within range when the request is written and evaluated (Blender's own swing-twist), and
    every other role keeps its request exactly."""
    from mathutils import Matrix
    from angelo_agent import rig_pose_write, rig_twist
    twenty = (-math.radians(20.0), math.radians(20.0))
    turn = lambda d: Matrix.Rotation(math.radians(d), 4, 'Y')   # noqa: E731
    obj = _bones("SettleChain", {"h": (None, 0.0, 0.2, 0.0), "lul": ("h", 0.2, 0.3, 0.0),
                                 "rs": ("lul", 0.3, 0.4, 0.0), "rua": ("h", 0.2, 0.3, 0.2),
                                 "ls": ("rua", 0.3, 0.4, 0.2), "lua": ("h", 0.2, 0.3, 0.4)}, -64.0)
    bones = obj.data.bones
    roles = {"Hips": "h", "LeftUpperLeg": "lul", "RightShoulder": "rs", "RightUpperArm": "rua",
             "LeftShoulder": "ls", "LeftUpperArm": "lua"}
    prepared = rig_twist.Prepared(obj, roles, {r: twenty for r in ("LeftUpperLeg", "RightUpperArm", "LeftUpperArm")},
                                  write={"Hips", "LeftUpperLeg", "RightUpperArm", "LeftUpperArm"})
    desired = {"h": ("rotation", bones["h"].matrix_local.copy())}
    for b in ("lul", "rua", "lua"):
        desired[b] = ("rotation", bones[b].matrix_local @ turn(100.0))
    rig_twist.clamp_desired(prepared, desired)

    def absolute(name, entry):
        rest = bones[name].matrix_local.to_3x3()
        return math.degrees((rest.inverted() @ entry[1].to_3x3().normalized()).to_quaternion().to_swing_twist('Y')[1])
    chain = [round(absolute(b, desired[b]), 3) for b in ("lul", "rua", "lua")]
    chain_ok = all(abs(a - e) < 0.01 for a, e in zip(chain, (20.0, 40.0, 60.0)))
    cyc = _bones("SettleCycle", {"c": (None, 0.0, 0.2, 0.0), "rua": ("c", 0.2, 0.4, 0.0), "lua": ("c", 0.2, 0.4, 0.3),
                                 "ls": ("rua", 0.4, 0.5, 0.0), "rs": ("lua", 0.4, 0.5, 0.3)}, -68.0)
    for b in ("ls", "rs"):
        pb = cyc.pose.bones[b]
        pb.rotation_mode = 'QUATERNION'
        pb.rotation_quaternion = turn(30.0).to_quaternion()
    cb = cyc.data.bones
    croles = {"Chest": "c", "LeftShoulder": "ls", "LeftUpperArm": "lua", "RightShoulder": "rs", "RightUpperArm": "rua"}
    cprep = rig_twist.Prepared(cyc, croles, {"LeftUpperArm": twenty, "RightUpperArm": twenty},
                               write={"Chest", "LeftUpperArm", "RightUpperArm"})
    asked = {"c": ("rotation", cb["c"].matrix_local.copy()), "lua": ("rotation", cb["lua"].matrix_local @ turn(130.0)),
             "rua": ("rotation", cb["rua"].matrix_local @ turn(0.0))}
    cdesired = dict(asked)
    held = rig_twist.clamp_desired(cprep, cdesired)
    rig_pose_write.write(cyc, cdesired)   # The request as the rig plays it: measured by Blender, not the code.
    bpy.context.view_layer.update()
    now = twists(cyc, croles)
    held_ok = all(abs(math.degrees(now[r])) <= 20.5 for r in held)
    untouched = all(cdesired[croles[r]] is asked[croles[r]] for r in ("LeftUpperArm", "RightUpperArm") if r not in held)
    check("holds_settle_and_only_standing_changes_stay", chain_ok and held_ok and untouched,
          {"chain": chain, "held": held, "evaluated": {r: round(math.degrees(v), 2) for r, v in now.items()}})


def _write_and_read(obj, desired, roles):
    """Blender's swing-twist of every role once ``desired`` is written and the rig evaluated (the oracle)."""
    from angelo_agent import rig_pose_write
    rig_pose_write.write(obj, desired)
    bpy.context.view_layer.update()
    return {r: math.degrees(v) for r, v in twists(obj, roles).items()}


def references_case():
    """Holds follow the references the request really has. (1) Both clavicles hang below the right upper arm, the
    right one rolled 30 by itself: the right arm's reference turns with it (a cycle of one), so asked 0 it cannot be
    held and goes back as asked; the left arm's reference moves with the right arm, so once that is settled, its
    request of -50 is held at -20 (both measured on the rig by Blender). (2) Clavicles below the opposite arms rolled
    +30 and -20, two frames asked (130, 0) then (130, -155): after each frame every role's history is its request's
    twist against the reference the request ends with (measured on the rig with only that role put back as asked),
    every held role reads on the rig as its request read on from that history and clamped, and every other role keeps
    its request exactly."""
    from mathutils import Matrix
    from angelo_agent import rig_twist
    twenty = (-math.radians(20.0), math.radians(20.0))
    turn = lambda d: Matrix.Rotation(math.radians(d), 4, 'Y')   # noqa: E731
    roles = {"Chest": "c", "LeftShoulder": "ls", "LeftUpperArm": "lua", "RightShoulder": "rs", "RightUpperArm": "rua"}

    def rig(name, spans, rolls, x):
        obj = _bones(name, spans, x)
        for bone, degrees in rolls.items():
            pb = obj.pose.bones[bone]
            pb.rotation_mode = 'QUATERNION'
            pb.rotation_quaternion = turn(degrees).to_quaternion()
        return obj, rig_twist.Prepared(obj, roles, {"LeftUpperArm": twenty, "RightUpperArm": twenty},
                                       write={"Chest", "LeftUpperArm", "RightUpperArm"})

    def ask(obj, left, right):
        b = obj.data.bones
        return {"c": ("rotation", b["c"].matrix_local.copy()), "lua": ("rotation", b["lua"].matrix_local @ turn(left)),
                "rua": ("rotation", b["rua"].matrix_local @ turn(right))}
    one, prep = rig("UnderRight", {"c": (None, 0.0, 0.2, 0.0), "rua": ("c", 0.2, 0.4, 0.0), "lua": ("c", 0.2, 0.4, 0.3),
                                   "rs": ("rua", 0.4, 0.5, 0.0), "ls": ("rua", 0.4, 0.5, 0.1)}, {"rs": 30.0}, -72.0)
    asked = ask(one, -50.0, 0.0)
    desired, left = dict(asked), []
    held = rig_twist.clamp_desired(prep, desired, left=left)
    seen = _write_and_read(one, desired, roles)
    first_held = held
    first_ok = (held == ["LeftUpperArm"] and left == ["RightUpperArm"] and desired["rua"] is asked["rua"]
                and abs(seen["LeftUpperArm"] + 20.0) < 0.05 and abs(seen["RightUpperArm"] + 30.0) < 0.05)
    two, prep = rig("Opposite", {"c": (None, 0.0, 0.2, 0.0), "rua": ("c", 0.2, 0.4, 0.0), "lua": ("c", 0.2, 0.4, 0.3),
                                 "ls": ("rua", 0.4, 0.5, 0.0), "rs": ("lua", 0.4, 0.5, 0.3)},
                    {"ls": 30.0, "rs": -20.0}, -76.0)
    frames, history_ok, held_ok = [], True, True
    bone = {"LeftUpperArm": "lua", "RightUpperArm": "rua"}
    for left_deg, right_deg in ((130.0, 0.0), (130.0, -155.0)):
        before = dict(prep.previous)
        asked = ask(two, left_deg, right_deg)
        desired = dict(asked)
        held = rig_twist.clamp_desired(prep, desired)
        result = _write_and_read(two, desired, roles)
        for role, b in bone.items():
            raw = _write_and_read(two, dict(desired, **{b: asked[b]}), roles)[role]   # Its request, final reference.
            history = math.degrees(prep.previous[role])
            history_ok &= abs((history - raw + 180.0) % 360.0 - 180.0) < 0.05
            if role in held:
                read_on = raw if role not in before else raw + 360.0 * round((math.degrees(before[role]) - raw) / 360.0)
                held_ok &= abs(result[role] - max(-20.0, min(20.0, read_on))) < 0.05
            else:
                held_ok &= desired[b] is asked[b]
        frames.append({"held": held, "result": {r: round(v, 2) for r, v in result.items() if r in bone},
                       "history": {r: round(math.degrees(prep.previous[r]), 2) for r in bone}})
    # (3) The right clavicle below the left arm (the left's own reference fixed): no cycle; the left arm, asked 130, is
    # held at 20, which turns the right arm's reference; the right arm is held against that final reference, and its
    # history is the signed, unwrapped request: 140 then 190 (asked -150 next, -170 read on from 140), held +20 both.
    three, prep = rig("Chained", {"c": (None, 0.0, 0.2, 0.0), "lua": ("c", 0.2, 0.4, 0.0), "rua": ("c", 0.2, 0.4, 0.3),
                                  "ls": ("c", 0.2, 0.25, 0.1), "rs": ("lua", 0.4, 0.5, 0.0)}, {}, -80.0)
    chained = []
    for right_deg, history_deg in ((160.0, 140.0), (-150.0, 190.0)):
        desired = ask(three, 130.0, right_deg)
        held = rig_twist.clamp_desired(prep, desired)
        result = _write_and_read(three, desired, roles)
        chained.append((held, round(result["LeftUpperArm"], 2), round(result["RightUpperArm"], 2),
                        round(math.degrees(prep.previous["RightUpperArm"]), 2), history_deg))
    chain_ok = all(h == ["LeftUpperArm", "RightUpperArm"] and abs(lu - 20.0) < 0.05 and abs(ru - 20.0) < 0.05
                   and abs(hist - want) < 0.05 for h, lu, ru, hist, want in chained)
    check("holds_follow_their_final_references", first_ok and history_ok and held_ok and chain_ok,
          {"under_right": {"held": first_held, "left": left, "seen": {r: round(v, 2) for r, v in seen.items()}},
           "opposite": frames, "chained": chained})


def cleanup_reset_case():
    """Reset on an armature with no humanoid joint but stale twist settings removes them, finishes, and is one Undo
    step (a cancelled operator would push none)."""
    from angelo_agent import rig_twist
    arm = bpy.data.armatures.new("Stick")
    obj = bpy.data.objects.new("Stick", arm)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bone = arm.edit_bones.new("pole")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = obj.pose.bones["pole"]
    pb[rig_twist.ROLE_KEY], pb[rig_twist.ON_KEY], pb[rig_twist.MIN_KEY], pb[rig_twist.MAX_KEY] = "Neck", True, -1.0, 1.0
    bpy.ops.ed.undo_push(message="Stale settings")
    result = bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True, armature="Stick")
    gone = not any(key in bpy.data.objects["Stick"].pose.bones["pole"].keys() for key in rig_twist.KEYS)
    bpy.ops.ed.undo()
    back = bpy.data.objects["Stick"].pose.bones["pole"].get(rig_twist.ROLE_KEY) == "Neck"
    check("cleanup_only_reset_finishes_and_undoes", result == {'FINISHED'} and gone and back,
          {"result": sorted(result), "gone": gone, "back_after_undo": back})


def invalid_range_case(src):
    """A range the Custom Properties editor left unusable is refused before the target changes at all."""
    from angelo_agent import retarget, rig_twist
    from angelo_agent.rig_edit import RigError
    names = {role: "bad_" + role for role in MIXAMO}
    tgt = humanoid("BadRange", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 16.0
    rig_twist.write(tgt)
    tgt.pose.bones[names["LeftLowerArm"]][rig_twist.MIN_KEY] = "abc"
    actions = len(bpy.data.actions)
    try:
        retarget.retarget(src, tgt)
        code = None
    except RigError as error:
        code = error.args[0]
    unchanged = len(bpy.data.actions) == actions and (tgt.animation_data is None or tgt.animation_data.action is None)
    check("invalid_range_refused_before_any_change", code == "twist_range" and unchanged,
          {"code": code, "unchanged": unchanged})


def readback_seam_case():
    """The read-back counts any representation of an angle: against [0, 200] degrees a twist read as +190 (principal
    -170) is inside and +210 (principal -150) is not; a check of the principal angle alone fails both ways."""
    from angelo_agent import rig_twist
    names = {role: "seam_" + role for role in SOURCE}
    obj = humanoid("Seam", names, 1.6, 0, clavicles=True, root=False)
    obj.location.y = -4.0
    prepared = rig_twist.Prepared(obj, rig_roles(obj), {"LeftLowerArm": (0.0, math.radians(200.0))})
    pb = obj.pose.bones[names["LeftLowerArm"]]
    pb.rotation_mode = 'QUATERNION'
    seen = {}
    for degrees in (190.0, 210.0, 100.0):
        pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(degrees))
        bpy.context.view_layer.update()
        seen[degrees] = "LeftLowerArm" in rig_twist.outside(prepared)
    check("readback_counts_every_representation", seen == {190.0: False, 210.0: True, 100.0: False}, seen)


def unresolved_case():
    """A clavicle the source lacks (unpaired: it keeps its values) that a constraint turns 40 degrees about the arm.
    The request sees the upper arm 70 degrees from the clavicle's own values (a range of 50), so it is held at 50
    there; the writer writes it relative to its parent, so the constraint's turn of the clavicle carries it along and
    the rig shows the held 50 from the turned clavicle, inside the range: the read-back reports nothing."""
    from mathutils import Matrix
    from angelo_agent import retarget
    src_names = {role: "nc_" + role.lower() for role in SOURCE}
    src2 = humanoid("SourceNoClavicles", src_names, 1.8, 0, clavicles=False, root=False)
    src2.location.y = -8.0
    twisted_walk_names(src2, src_names)
    out = {}
    for limited in (True, False):
        names = {role: ("un%d_" % limited) + role for role in MIXAMO}
        tgt = humanoid("Unresolved%d" % limited, names, 1.6, 0, clavicles=True, root=True)
        tgt.location.x = 18.0 + 2.0 * limited
        # The upper arm's 70-degree request is 30 from the turned clavicle: valid under 50 each way, though 70 from
        # the clavicle a prediction without its constraint would see.
        explicit(tgt, names, {"LeftUpperArm": 50.0})
        bpy.context.view_layer.update()
        rest = (tgt.matrix_world @ tgt.data.bones[names["LeftShoulder"]].matrix_local).to_3x3().normalized()
        turner = bpy.data.objects.new("ShoulderTurner%d" % limited, None)
        bpy.context.scene.collection.objects.link(turner)
        turner.rotation_euler = (Matrix.Rotation(math.radians(40.0), 3, rest.col[1]) @ rest).to_euler()
        c = tgt.pose.bones[names["LeftShoulder"]].constraints.new('COPY_ROTATION')
        c.target = turner
        receipt = retarget.retarget(src2, tgt, limits=limited)
        out[limited] = (tgt, names, receipt)
    worst = 0.0
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        a = out[True][0].pose.bones[out[True][1]["LeftUpperArm"]].matrix.to_quaternion()
        b = out[False][0].pose.bones[out[False][1]["LeftUpperArm"]].matrix.to_quaternion()
        worst = max(worst, math.degrees(a.rotation_difference(b).angle))
    receipt = out[True][2]
    tgt, names = out[True][0], out[True][1]
    within = 0.0
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        within = max(within, math.degrees(abs(twists(tgt)["LeftUpperArm"])))
    bpy.context.scene.frame_set(FRAMES[-1])
    last = math.degrees(twists(tgt)["LeftUpperArm"])   # Held at +50, carried along by the turned clavicle.
    check("constrained_parent_request_held_and_read_back", "LeftUpperArm" in receipt["twist_held"]
          and "LeftUpperArm" not in receipt["twist_left"] and "LeftShoulder" in receipt["unpaired"]
          and within <= 50.5 and 49.5 <= last <= 50.5,
          {"held": receipt["twist_held"], "left": receipt["twist_left"], "evaluated_degrees": round(within, 2),
           "last_frame_degrees": round(last, 2),
           "degrees_from_unlimited": round(worst, 4)})


def saved_settings_case(src):
    """A marked bone missing its role is refused before any change; Reset repairs a set whose end became a group in
    the Custom Properties editor; a stale set from a role the bone no longer plays is refused and Reset clears it; a
    write that fails (injected on its seventh angle) puts every bone's properties back exactly: values, a malformed
    group with a nested member, UI data and an override flag."""
    from angelo_agent import retarget, rig_twist
    from angelo_agent.rig_edit import RigError
    names = {role: "set_" + role for role in MIXAMO}
    tgt = humanoid("Settings", names, 1.6, 0, clavicles=True, root=True)
    tgt.location.x = 20.0
    rig_twist.write(tgt)
    pb = tgt.pose.bones[names["LeftLowerArm"]]
    del pb[rig_twist.ROLE_KEY]
    try:
        retarget.retarget(src, tgt)
        code = None
    except RigError as error:
        code = error.args[0]
    check("partial_set_refused", code == "twist_range" and (tgt.animation_data is None
                                                            or tgt.animation_data.action is None), {"code": code})
    pb[rig_twist.MIN_KEY] = {"broken": 1}
    bpy.context.view_layer.objects.active = tgt
    result = bpy.ops.angelo.set_twist_limits(armature=tgt.name)
    pb = tgt.pose.bones[names["LeftLowerArm"]]
    check("reset_repairs_a_broken_set", result == {'FINISHED'} and isinstance(pb[rig_twist.MIN_KEY], float)
          and pb[rig_twist.ROLE_KEY] == "LeftLowerArm")

    # A stale set from a role the bone no longer plays (the clavicle once marked as a forearm) blocks posing; Reset
    # clears it.
    shoulder = tgt.pose.bones[names["LeftShoulder"]]
    shoulder[rig_twist.ROLE_KEY], shoulder[rig_twist.ON_KEY] = "LeftLowerArm", True
    shoulder[rig_twist.MIN_KEY], shoulder[rig_twist.MAX_KEY] = -1.0, 1.0
    try:
        retarget.retarget(src, tgt)
        code = None
    except RigError as error:
        code = error.args[0]
    result = bpy.ops.angelo.set_twist_limits(armature=tgt.name)
    cleared = not any(key in tgt.pose.bones[names["LeftShoulder"]].keys() for key in rig_twist.KEYS)
    check("stale_set_refused_then_reset_clears_it", code == "twist_range" and result == {'FINISHED'} and cleared,
          {"code": code, "cleared": cleared})

    def state():   # Values (groups whole), UI data where the type has some, override flags.
        out = {}
        for bone in tgt.pose.bones:
            for key in bone.keys():
                value = bone[key]
                try:
                    ui = bone.id_properties_ui(key).as_dict()
                except TypeError:
                    ui = None
                out[(bone.name, key)] = (value.to_dict() if hasattr(value, "to_dict") else value, ui,
                                         bone.is_property_overridable_library('["%s"]' % key))
        return out
    neck = tgt.pose.bones[names["Neck"]]
    neck[rig_twist.MAX_KEY] = math.radians(33.0)
    neck.property_overridable_library_set('["%s"]' % rig_twist.MAX_KEY, True)
    broken = tgt.pose.bones[names["RightHand"]]
    broken[rig_twist.MIN_KEY] = {"low": -0.5, "note": {"why": "typed by hand"}}
    broken[rig_twist.MIN_KEY]["low"] = -0.5
    state()   # UI data made for every key now, so the comparison itself changes nothing later.
    before = state()
    real, calls = rig_twist._angle, []

    def failing(*args):
        calls.append(1)
        if len(calls) == 7:
            raise RuntimeError("injected")
        return real(*args)
    rig_twist._angle = failing
    try:
        rig_twist.write(tgt)
        raised = False
    except RuntimeError:
        raised = True
    finally:
        rig_twist._angle = real
    check("failed_write_restores_exactly", raised and state() == before, {"raised": raised})
    # A snapshot that fails part-way (the third bone's): nothing of the person's is touched, a property already named
    # like the scratch group included, and no scratch group stays.
    tgt.pose.bones[names["LeftHand"]][rig_twist.HOLDER] = "the person's own"
    before = state()
    real_copy, copies = rig_twist._copy_into, []

    def failing_copy(holder, group):   # The colliding bone's scratch group exists, in the ledger, half filled.
        copies.append(1)
        if rig_twist.ROLE_KEY in group and group.get(rig_twist.HOLDER) == "the person's own":
            holder[rig_twist.ROLE_KEY] = group[rig_twist.ROLE_KEY]
            raise RuntimeError("injected")
        return real_copy(holder, group)
    rig_twist._copy_into = failing_copy
    try:
        rig_twist.write(tgt)
        raised = False
    except RuntimeError:
        raised = True
    finally:
        rig_twist._copy_into = real_copy
    check("failed_snapshot_touches_nothing", raised and 1 < len(copies) < len(tgt.pose.bones) and state() == before,
          {"raised": raised, "snapshots": len(copies)})


def markers_case():
    from angelo_agent import rig_auto_receipt, rig_twist, rig_twist_ui
    shape = rig_auto_shapes.HELD_OUT["hero_a50_mx"]
    verts, tris, _ = rig_auto_shapes.build(shape)
    mesh = bpy.data.meshes.new("Hero")
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    obj = bpy.data.objects.new("Hero", mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    try:
        result = bpy.ops.angelo.auto_rig(mesh=obj.name)
    except RuntimeError as error:
        state["details"]["markers_refused"] = str(error)[:300]
        result = {'CANCELLED'}
    rig = next((o for o in bpy.data.objects if o.type == 'ARMATURE' and o.get("angelo_metarig_of") == obj.name
                and o.data.get("rig_id")), None)
    check("markers_built", result == {'FINISHED'} and rig is not None)
    if rig is None:
        return
    listed = rig_twist_ui.limited(rig)
    roles = {role for _, role in listed}
    want = {"LeftLowerArm", "RightLowerArm", "LeftUpperArm", "LeftHand", "Neck", "Head", "LeftUpperLeg",
            "LeftLowerLeg", "LeftFoot", "Spine"}
    check("markers_rig_has_twist_limits", want <= roles and all(rig.pose.bones[n].get(rig_twist.ON_KEY)
                                                                for n, _ in listed), {"missing": sorted(want - roles)})
    ranges = {role: (round(math.degrees(rig.pose.bones[n][rig_twist.MIN_KEY]), 1),
                     round(math.degrees(rig.pose.bones[n][rig_twist.MAX_KEY]), 1)) for n, role in listed}
    state["details"]["markers_ranges"] = ranges
    check("markers_rest_inside_every_range", all(lo <= 0.0 <= hi for lo, hi in ranges.values()))
    said = rig_auto_receipt.extra(obj, {"rig": rig.name, "twist_limits": sorted(roles)})
    check("markers_receipt_says_so", any("Twist Limits" in line for line in said), said)


def pose_body_case():
    from angelo_agent import body_pose
    names = {role: "pb_" + role for role in SOURCE}
    obj = humanoid("Poser", names, 1.7, 0, clavicles=True, root=False)
    obj.location.y = 3.0
    explicit(obj, names, {"LeftLowerArm": 80.0})
    pb = obj.pose.bones[names["LeftLowerArm"]]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(150.0))
    bpy.context.view_layer.update()
    hand = obj.matrix_world @ obj.pose.bones[names["LeftHand"]].head
    target = tuple(hand + Vector((0.0, -0.15, 0.1)))
    solved = body_pose.pose_body(obj, {"LeftHand": target})
    body_pose.apply(obj, solved)
    bpy.context.view_layer.update()
    now = math.degrees(twists(obj)["LeftLowerArm"])
    check("pose_body_brings_twist_back", abs(now) <= 80.5 and "LeftLowerArm" in solved["twist_held"]
          and not solved["twist_left"], {"left_forearm_degrees": round(now, 2), "held": solved["twist_held"],
                                          "left": solved["twist_left"]})
    reached = (obj.matrix_world @ obj.pose.bones[names["LeftHand"]].head - Vector(target)).length
    check("pose_body_still_reaches_on_the_evaluated_rig", solved["reached"] and reached < 2e-3 * 1.7,
          {"evaluated_distance": round(reached, 5), "errors": solved["errors"]})
    # A forearm whose wrist sits off its own axis (an imported rig's tail pointing anywhere): twisting it would move
    # the wrist the solve placed, so it is left as solved and named, and the hand still reaches.
    names2 = {role: "off_" + role for role in SOURCE}
    off = humanoid("OffAxis", names2, 1.7, 0, clavicles=True, root=False)
    off.location.y = 5.0
    explicit(off, names2, {"LeftLowerArm": 80.0})
    bpy.context.view_layer.objects.active = off
    bpy.ops.object.mode_set(mode='EDIT')
    eb = off.data.edit_bones[names2["LeftLowerArm"]]
    eb.tail = eb.tail + Vector((0.0, 0.0, 0.08))   # The wrist (the hand's head) stays; the tail points above it.
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = off.pose.bones[names2["LeftLowerArm"]]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(150.0))
    bpy.context.view_layer.update()
    hand = off.matrix_world @ off.pose.bones[names2["LeftHand"]].head
    target2 = tuple(hand + Vector((0.0, -0.1, 0.05)))
    solved = body_pose.pose_body(off, {"LeftHand": target2})
    body_pose.apply(off, solved)
    bpy.context.view_layer.update()
    reached = (off.matrix_world @ off.pose.bones[names2["LeftHand"]].head - Vector(target2)).length
    check("pose_body_leaves_an_off_axis_bone_and_names_it", "LeftLowerArm" not in solved["twist_held"]
          and "LeftLowerArm" in solved["twist_left"] and reached < 2e-3 * 1.7,
          {"held": solved["twist_held"], "left": solved["twist_left"], "evaluated_distance": round(reached, 5)})


def pose_body_constrained_case():
    """A hand a Copy Location constraint holds: the solve reaches, the evaluated hand does not, and apply says so."""
    from angelo_agent import body_pose
    names = {role: "cl_" + role for role in SOURCE}
    obj = humanoid("Held", names, 1.7, 0, clavicles=True, root=False)
    obj.location.y = 7.0
    anchor = bpy.data.objects.new("HeldAnchor", None)
    bpy.context.scene.collection.objects.link(anchor)
    bpy.context.view_layer.update()
    anchor.location = obj.matrix_world @ obj.pose.bones[names["LeftHand"]].head
    c = obj.pose.bones[names["LeftHand"]].constraints.new('COPY_LOCATION')
    c.target = anchor
    bpy.context.view_layer.update()
    target = tuple(anchor.location + Vector((0.0, -0.15, 0.1)))
    solved = body_pose.pose_body(obj, {"LeftHand": target})
    body_pose.apply(obj, solved)
    miss = solved["evaluated_errors"].get(names["LeftHand"], 0.0)
    check("pose_body_reports_an_evaluated_miss", solved["reached"] and not solved["evaluated_reached"]
          and miss > 0.1, {"evaluated_distance": round(miss, 4)})


def undo_case():
    """One Undo step, on the armature the click is about: a call that named another rig first (as a panel button or
    the agent does) is not carried into this one (an operator remembers a property's last value unless SKIP_SAVE,
    and a click runs with those remembered values: with undo=True from Python, as here)."""
    from angelo_agent import rig_twist
    decoy = humanoid("UndoDecoy", {role: "d_" + role for role in SOURCE}, 1.7, 0, clavicles=False, root=False)
    decoy.location.x = 90.0
    bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True, armature=decoy.name)
    names = {role: "u_" + role for role in SOURCE}
    obj = humanoid("Undoer", names, 1.7, 0, clavicles=False, root=False)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.ed.undo_push(message="before twist limits")
    # As a click runs it: from Python an operator pushes its Undo step only when asked (undo=True).
    result = bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True)
    pb = bpy.data.objects["Undoer"].pose.bones[names["LeftLowerArm"]]
    on = bool(pb.get(rig_twist.ON_KEY)) and pb.get(rig_twist.ROLE_KEY) == "LeftLowerArm"
    bpy.ops.ed.undo()
    pb = bpy.data.objects["Undoer"].pose.bones[names["LeftLowerArm"]]
    off = not any(key in pb.keys() for key in rig_twist.KEYS)
    decoy_kept = bool(rig_twist.marked(bpy.data.objects["UndoDecoy"]))
    check("set_twist_limits_is_one_undo_step", result == {'FINISHED'} and on and off and decoy_kept,
          {"on": on, "gone_after_undo": off, "earlier_named_rig_kept": decoy_kept})


def native_spaces_case():
    """Limit Rotation's Swing Twist (Y) mode in owner spaces other than a bone's Local one, solved by the mode itself.
    (1) Custom Space through an Empty scaled (2, 1, 1), bounds 0, influence 0.5, a root bone turned 90: the twist read
    in that space is halved and the bone keeps its volume (the roll is scaled in the owner space, never Blender's
    world-space matrix blend). (2) Custom Space through an Empty scaled (0, 1, 1): left exactly as with the limit muted.
    (3) A World Copy Location before a Local limit (a translation-only change): at unit scale the bone turned 60 is
    held at 45; under a world basis that rounds part of the frame away (an Empty parent whose matrix_parent_inverse
    shears X by Z, armature X scale 2^-30) a neutral bone with 45 degrees of rest roll and a +-10 limit is left exactly
    as with the limit muted. (4) A far origin keeps its translation exactly; a fixed endpoint across the seam is
    reached the short way at half influence; an orthogonal axis scaled 2^-30 leaves the bone as it came."""
    from mathutils import Matrix

    def frame_twist(m):
        y = m.col[1].to_3d().normalized()
        x = m.col[0].to_3d() - y * m.col[0].to_3d().dot(y)
        x = x.normalized() if x.length > 1e-12 else y.cross(m.col[2].to_3d()).normalized()
        return math.degrees(Matrix((x, y, x.cross(y))).transposed().to_quaternion().to_swing_twist('Y')[1])

    def gap(obj, bone, c, roll=None):
        bpy.context.view_layer.update()
        on = obj.pose.bones[bone].matrix.copy()
        pb = obj.pose.bones[bone]
        kept = pb.rotation_quaternion.copy()
        c.mute = True
        if roll is not None:
            pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(roll))
        bpy.context.view_layer.update()
        off = obj.pose.bones[bone].matrix.copy()
        c.mute = False
        pb.rotation_quaternion = kept
        bpy.context.view_layer.update()
        return max(abs(a - b) for ra, rb in zip(on, off) for a, b in zip(ra, rb))
    seen = {}
    rig = _bones("TwistSpaces", {"root": (None, 0.0, 0.3, 0.0)}, -72.0, generated=False)
    pb = rig.pose.bones["root"]
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(90.0))
    space = bpy.data.objects.new("TwistSpaceEmpty", None)
    bpy.context.scene.collection.objects.link(space)
    space.scale = (2.0, 1.0, 1.0)
    c = pb.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y, c.min_y, c.max_y = True, True, 0.0, 0.0
    c.owner_space, c.space_object, c.influence = 'CUSTOM', space, 0.5

    def custom_twist():
        bpy.context.view_layer.update()
        return frame_twist(space.matrix_world.inverted() @ rig.matrix_world @ rig.pose.bones["root"].matrix)
    c.mute = True
    free = custom_twist()
    c.mute = False
    held = custom_twist()
    seen["custom_half"] = (round(free, 2), round(held, 2),
                           round(rig.pose.bones["root"].matrix.to_3x3().determinant(), 5))
    custom_ok = abs(held - free / 2.0) < 0.05 and abs(seen["custom_half"][2] - 1.0) < 1e-4
    space.scale = (0.0, 1.0, 1.0)
    c.influence, c.min_y, c.max_y = 1.0, -math.radians(45.0), math.radians(45.0)
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(30.0))
    seen["custom_singular"] = gap(rig, "root", c)
    pb.constraints.remove(c)
    # (3) A translation-only change before the limit.
    target = bpy.data.objects.new("TwistSpaceTarget", None)
    bpy.context.scene.collection.objects.link(target)
    target.location = (-72.0, 0.4, 0.0)
    copy = pb.constraints.new('COPY_LOCATION')
    copy.target, copy.use_x, copy.use_z = target, False, False
    c = pb.constraints.new('LIMIT_ROTATION')
    c.owner_space, c.use_swing_twist_y, c.use_limit_y = 'LOCAL', True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    pb.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    seen["translated_60_vs_45"] = gap(rig, "root", c, roll=45.0)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    rig.data.edit_bones["root"].roll = math.radians(45.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    holder = bpy.data.objects.new("TwistSpaceHolder", None)
    bpy.context.scene.collection.objects.link(holder)
    rig.parent = holder
    rig.matrix_parent_inverse = Matrix(((1.0, 0.0, 1.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0),
                                        (0.0, 0.0, 0.0, 1.0)))
    rig.scale = (2.0 ** -30, 1.0, 1.0)
    c.min_y, c.max_y = -math.radians(10.0), math.radians(10.0)
    pb = rig.pose.bones["root"]
    pb.rotation_quaternion = Quaternion()
    seen["sheared_world_translated"] = gap(rig, "root", c)
    # (4) Bones along +Y on their own armatures: a far root (head at (0.0625, 10000, 0)) turned 60 in a Custom Space
    # 2^20 away, +-45 at half influence, keeps its origin exactly and is rolled half way (52.5); a World limit with both
    # bounds at -170 and half influence takes a bone at 170 the short way (to 180, not 0); an armature whose world
    # basis has an orthogonal axis scaled 2^-30 (parent inverse rows (1,0,1), (0,1,0), (-1,0,1)) leaves a Pose Space
    # limit's bone exactly as with the limit muted.
    def y_rig(name, head, x):
        arm = bpy.data.armatures.new(name)
        obj = bpy.data.objects.new(name, arm)
        bpy.context.scene.collection.objects.link(obj)
        obj.location.x = x
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')
        eb = arm.edit_bones.new("root")
        eb.head, eb.tail = head, (head[0], head[1] + 0.3, head[2])
        bpy.ops.object.mode_set(mode='OBJECT')
        root = obj.pose.bones["root"]
        root.rotation_mode = 'QUATERNION'
        return obj, root

    def own_twist(obj):
        return frame_twist(obj.pose.bones["root"].matrix)
    far, root = y_rig("TwistFar", (0.0625, 10000.0, 0.0), 0.0)
    root.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    away = bpy.data.objects.new("TwistFarSpace", None)
    bpy.context.scene.collection.objects.link(away)
    away.location = (-1048576.0, 0.0, 0.0)
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    c.owner_space, c.space_object, c.influence = 'CUSTOM', away, 0.5
    bpy.context.view_layer.update()
    head_on, twist_on = tuple(root.matrix.translation), own_twist(far)
    c.mute = True
    bpy.context.view_layer.update()
    head_off = tuple(root.matrix.translation)
    c.mute = False
    seen["far_custom"] = (head_on == head_off, round(twist_on, 2))
    seam, root = y_rig("TwistSeamWorld", (0.0, 0.0, 0.0), -74.0)
    root.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(170.0))
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y = c.max_y = -math.radians(170.0)
    c.owner_space, c.influence = 'WORLD', 0.5
    bpy.context.view_layer.update()
    seen["seam_half"] = round(abs(own_twist(seam)), 2)
    flat_axis, root = y_rig("TwistFlatAxis", (0.0, 0.0, 0.0), 0.0)
    flat_holder = bpy.data.objects.new("TwistFlatAxisHolder", None)
    bpy.context.scene.collection.objects.link(flat_holder)
    flat_holder.location.x = -76.0
    flat_axis.parent = flat_holder
    flat_axis.matrix_parent_inverse = Matrix(((1.0, 0.0, 1.0, 0.0), (0.0, 1.0, 0.0, 0.0), (-1.0, 0.0, 1.0, 0.0),
                                              (0.0, 0.0, 0.0, 1.0)))
    flat_axis.scale = (2.0 ** -30, 1.0, 1.0)
    root.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(30.0))
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    c.owner_space = 'POSE'
    seen["flat_axis_pose"] = gap(flat_axis, "root", c)
    # A world basis whose columns pass a length-ratio and a volume test yet is ill-conditioned (parent inverse rows
    # (s,0,1), (t,1,0), (-s,0,1), s = 2^-30, t = 2^-15, pose scale (1, 4, 1)): left exactly as with the limit muted.
    s30, t15 = 2.0 ** -30, 2.0 ** -15
    flat_axis.scale = (1.0, 1.0, 1.0)
    flat_axis.matrix_parent_inverse = Matrix(((s30, 0.0, 1.0, 0.0), (t15, 1.0, 0.0, 0.0), (-s30, 0.0, 1.0, 0.0),
                                              (0.0, 0.0, 0.0, 1.0)))
    root.scale = (1.0, 4.0, 1.0)
    seen["ill_conditioned_pose"] = gap(flat_axis, "root", c)
    # Bounds just under a half turn at half influence: a neutral bone turns +90, the short way (never -90).
    under, root = y_rig("TwistUnderHalf", (0.0, 0.0, 0.0), -78.0)
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y = c.max_y = 3.141592502593994
    c.owner_space, c.influence = 'WORLD', 0.5
    bpy.context.view_layer.update()
    seen["under_half_turn"] = round(own_twist(under), 2)
    # Distinct bounds a float hair apart in distance (135 and 225 degrees as RNA stores them), half influence: the
    # truly nearer upper end is taken (-67.5), never the lower one by a float tie.
    tie, root = y_rig("TwistTie", (0.0, 0.0, 0.0), -80.0)
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = 2.3561944961547852, 3.9269909858703613
    c.owner_space, c.influence = 'WORLD', 0.5
    bpy.context.view_layer.update()
    seen["tie_half"] = round(own_twist(tie), 2)
    # A uniformly tiny but well-conditioned armature (2^-60: its float inverse underflows to zero): left exactly as
    # with the limit muted.
    tiny_rig, root = y_rig("TwistTinyObject", (0.0, 0.0, 0.0), -82.0)
    tiny_rig.scale = (2.0 ** -60,) * 3
    root.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    c.owner_space = 'WORLD'
    seen["tiny_object_world"] = gap(tiny_rig, "root", c)
    # A twist a hair inside the half turn (quaternion (2^-28, 0, -1, 0)), World +-45 at half influence: the nearer
    # lower end is taken, so the bone reads -112.5 (never +112.5).
    hair, root = y_rig("TwistHair", (0.0, 0.0, 0.0), -84.0)
    root.rotation_quaternion = Quaternion((2.0 ** -28, 0.0, -1.0, 0.0)).normalized()
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    c.owner_space, c.influence = 'WORLD', 0.5
    bpy.context.view_layer.update()
    seen["hair_inside_half_turn"] = round(own_twist(hair), 2)
    # A far armature (scale 0.25, at x = 2^127: its inverse's translation overflows float): active and muted both
    # leave the bone exactly as it was before the limit was added, finite.
    far_rig, root = y_rig("TwistFarObject", (0.0, 0.0, 0.0), 0.0)
    far_rig.scale = (0.25, 0.25, 0.25)
    far_rig.location = (2.0 ** 127, 0.0, 0.0)
    root.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(60.0))
    bpy.context.view_layer.update()
    before = root.matrix.copy()
    c = root.constraints.new('LIMIT_ROTATION')
    c.use_swing_twist_y, c.use_limit_y = True, True
    c.min_y, c.max_y = -math.radians(45.0), math.radians(45.0)
    c.owner_space = 'WORLD'
    far_states = []
    for muted in (False, True):
        c.mute = muted
        bpy.context.view_layer.update()
        now = root.matrix
        far_states.append(all(math.isfinite(v) for row in now for v in row)
                          and max(abs(a - b) for ra, rb in zip(now, before) for a, b in zip(ra, rb)) == 0.0)
    c.mute = False
    seen["far_object_kept"] = far_states
    ok = (custom_ok and seen["custom_singular"] == 0.0 and seen["translated_60_vs_45"] < 1e-5
          and seen["sheared_world_translated"] == 0.0 and seen["far_custom"][0]
          and abs(seen["far_custom"][1] - 52.5) < 0.05 and abs(seen["seam_half"] - 180.0) < 0.05
          and seen["flat_axis_pose"] == 0.0 and seen["ill_conditioned_pose"] == 0.0
          and abs(seen["under_half_turn"] - 90.0) < 0.05 and abs(seen["tie_half"] + 67.5) < 0.05
          and seen["tiny_object_world"] == 0.0 and abs(seen["hair_inside_half_turn"] + 112.5) < 0.05
          and seen["far_object_kept"] == [True, True])
    check("native_twist_in_other_spaces", ok, seen)


def posing_seam_case():
    """Limit While Posing near the half-turn seam, range 45 each way. A deleted endpoint switches the limit off (the
    influence driver reads both endpoints, and a missing one's fallback turns it off), so no stand-in angle ever
    reaches the range: at 170 and -170 the bone is free either way. A stored half-turn endpoint is a real one, held
    cyclically as Angelo's read-back reads it: a lower end of -180 holds 170 at the half turn. An existing influence
    driver, even one shaped as an earlier build made it (the switch alone), is the person's to keep: adding the limits
    again never rewrites a binding. Each free value is checked first with the limit muted."""
    from angelo_agent import rig_twist, rig_twist_pose
    names = {role: "sm_" + role for role in MIXAMO}
    rig = humanoid("SeamEnds", names, 1.6, 0, clavicles=True, root=True)
    rig.location.x = 110.0
    explicit(rig, names, {"LeftLowerArm": 45.0})
    bpy.context.view_layer.objects.active = rig
    rig_twist_pose.add(rig)
    fore = rig.pose.bones[names["LeftLowerArm"]]
    fore.rotation_mode = 'QUATERNION'
    limit = next(c for pb, c in rig_twist_pose.owned(rig) if pb == fore)

    def twist(theta, muted=False):
        limit.mute = muted
        fore.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), math.radians(theta))
        rig.update_tag()
        bpy.context.view_layer.update()
        got = _anchored_twist(rig, fore.name, names["LeftUpperArm"])
        limit.mute = False
        return round(got, 2)
    saved = {key: fore[key] for key in (rig_twist.MIN_KEY, rig_twist.MAX_KEY)}
    seen, want = {}, {}
    for gone in (rig_twist.MIN_KEY, rig_twist.MAX_KEY):
        del fore[gone]
        for theta in (170.0, -170.0):
            tag = "%s_gone_%d" % ("min" if gone == rig_twist.MIN_KEY else "max", theta)
            seen[tag], want[tag] = (twist(theta, muted=True), twist(theta)), (theta, theta)
        fore[gone] = saved[gone]
    seen["both_kept_170"], want["both_kept_170"] = (twist(170.0, muted=True), twist(170.0)), (170.0, 45.0)
    fore[rig_twist.MIN_KEY] = -math.pi   # A real lower end at the half turn.
    seen["min_180_170"], want["min_180_170"] = (twist(170.0, muted=True), abs(twist(170.0))), (170.0, 180.0)
    fore[rig_twist.MIN_KEY] = saved[rig_twist.MIN_KEY]
    twist(0.0)
    held = all(abs(seen[k][0] - want[k][0]) < 0.05 and abs(seen[k][1] - want[k][1]) < 0.05 for k in want)
    # An earlier build's influence driver (the switch alone, unedited) is upgraded; an edited one stays.
    path = limit.path_from_id("influence")

    def influence_driver():
        return next(f.driver for f in rig.animation_data.drivers if f.data_path == path)

    def make_earlier(expression):
        limit.driver_remove("influence")
        driver = limit.driver_add("influence").driver
        driver.type, driver.expression = 'SCRIPTED', expression
        var = driver.variables.new()
        var.name, var.type = "v", 'SINGLE_PROP'
        var.targets[0].id_type, var.targets[0].id = 'OBJECT', rig
        var.targets[0].data_path = 'pose.bones["%s"]["%s"]' % (fore.name, rig_twist.ON_KEY)
    make_earlier("v != 0")
    rig_twist_pose.add(rig)
    kept = (influence_driver().expression, sorted(v.name for v in influence_driver().variables))
    limit.driver_remove("influence")
    rig_twist_pose.add(rig)
    fresh = sorted(v.name for v in influence_driver().variables)
    bindings = kept == ("v != 0", ["v"]) and fresh == ["hi", "lo", "v"]
    check("posing_endpoints_switch_off_and_stay_cyclic", held and bindings,
          {"seen (free, held)": seen, "want": want, "existing_kept": kept, "fresh_vars": fresh})


def read_back_agreement_case():
    """Angelo's read-back and the native mode agree on where twist is undefined. A frame is undefined by one rule on
    both sides (``rig_twist_read.frame_q``, constraint.cc ``twist_frame_y``): a Y column, or both X candidates, under
    a millionth of the largest component; a uniformly tiny basis keeps its frame. Where the parent's frame is undefined
    (scaled 1e-9 along its length) or the swing is a half turn, the native limit leaves the bone as it came and the
    read-back names the role unmeasured, never within or past its range; with the parent unscaled, the same pose
    reads 15 past."""
    from mathutils import Matrix
    from angelo_agent import rig_twist, rig_twist_read
    flat_y = Matrix.Diagonal((1.0, 1e-9, 1.0, 1.0))
    tiny = Matrix.Diagonal((1e-9, 1e-9, 1e-9, 1.0))
    rule = {"flat_y_undefined": rig_twist_read.frame_q(flat_y) is None,
            "tiny_defined": rig_twist_read.frame_q(tiny) is not None}
    spans = {"sh": (None, 0.0, 0.2, 0.0), "ua": ("sh", 0.2, 0.5, 0.0), "fa": ("ua", 0.5, 0.8, 0.0)}
    obj = _bones("TwistAgree", spans, -68.0, generated=False)
    for name in ("ua", "fa"):
        obj.pose.bones[name].rotation_mode = 'QUATERNION'
    roles = {"LeftShoulder": "sh", "LeftUpperArm": "ua", "LeftLowerArm": "fa"}
    forty_five = (-math.radians(45.0), math.radians(45.0))
    reads = {}
    for tag, scale, rotation in (("plain", (1.0, 1.0, 1.0), Quaternion((0.0, 1.0, 0.0), math.radians(60.0))),
                                 ("parent_y_1e-9", (1.0, 1e-9, 1.0),
                                  Quaternion((0.0, 1.0, 0.0), math.radians(60.0))),
                                 ("half_turn", (1.0, 1.0, 1.0),
                                  Quaternion((1.0, 0.0, 0.0), math.pi) @ Quaternion((0.0, 1.0, 0.0),
                                                                                   math.radians(60.0)))):
        obj.pose.bones["ua"].scale = scale
        obj.pose.bones["fa"].rotation_quaternion = rotation
        bpy.context.view_layer.update()
        unmeasured = set()
        found = rig_twist.past(rig_twist.Prepared(obj, roles, {"LeftLowerArm": forty_five},
                                                  write={"LeftLowerArm"}), unmeasured=unmeasured) or {}
        reads[tag] = {"past": {r: round(d, 1) for r, d in found.items()}, "unmeasured": sorted(unmeasured)}
    obj.pose.bones["ua"].scale = (1.0, 1.0, 1.0)
    ok = (all(rule.values()) and reads["plain"] == {"past": {"LeftLowerArm": 15.0}, "unmeasured": []}
          and reads["parent_y_1e-9"] == {"past": {}, "unmeasured": ["LeftLowerArm"]}
          and reads["half_turn"] == {"past": {}, "unmeasured": ["LeftLowerArm"]})
    check("read_back_and_native_agree_on_undefined_twist", ok, {"rule": rule, "reads": reads})


def posing_clear_undo_case():
    """Clear Pose Constraints and Clear Object Constraints are one Undo step each, as a click runs them: Undo brings
    the generated limit back marked with its bindings, Redo clears it and retires them again. Each check tells the
    step apart from the ones around it (a step pushed before the limits existed, one after)."""
    from angelo_agent import rig_twist, rig_twist_pose
    names = {role: "cu_" + role for role in MIXAMO}
    rig = humanoid("ClearUndo", names, 1.6, 0, clavicles=True, root=True)
    rig.location.x = 100.0
    explicit(rig, names, {"LeftLowerArm": 45.0})
    bpy.context.view_layer.objects.active = rig
    bpy.ops.ed.undo_push(message="Before posing limits")
    rig_twist_pose.add(rig)
    bpy.ops.object.mode_set(mode='POSE')
    bpy.ops.ed.undo_push(message="Posing limits on")

    def pose_state():
        obj = bpy.data.objects["ClearUndo"]
        pb = obj.pose.bones[names["LeftLowerArm"]]
        marked = [c.name for c in pb.constraints if getattr(c, "is_twist_posing_limit", False)]
        bound = sorted(f.data_path for f in obj.animation_data.drivers if pb.name in f.data_path)
        return obj, pb, marked, bound
    obj, pb, marked, bound = pose_state()
    before = (marked, bound)
    with bpy.context.temp_override(object=obj, active_object=obj, selected_pose_bones=[pb]):
        cleared = bpy.ops.pose.constraints_clear('EXEC_DEFAULT', True)
    obj, pb, marked, bound = pose_state()
    after_clear = (len(pb.constraints), bound)
    bpy.ops.ed.undo()
    obj, pb, marked, bound = pose_state()
    after_undo = (marked, bound)
    bpy.ops.ed.redo()
    obj, pb, marked, bound = pose_state()
    after_redo = (len(pb.constraints), bound)
    # Undone again, the restored bindings drive the restored limit: a new upper end reaches it.
    bpy.ops.ed.undo()
    obj, pb, marked, bound = pose_state()
    pb[rig_twist.MAX_KEY] = math.radians(20.0)
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[pb.name]
    driven_max = round(math.degrees(evaluated.constraints[before[0][0]].max_y), 3)
    bpy.ops.object.mode_set(mode='OBJECT')
    pose_ok = (cleared == {'FINISHED'} and len(before[0]) == 1 and len(before[1]) == 3
               and after_clear == (0, []) and after_undo == before and after_redo == (0, [])
               and driven_max == 20.0)
    # Clear Object Constraints over an object's marked, driven limit.
    empty = bpy.data.objects.new("ClearUndoEmpty", None)
    bpy.context.scene.collection.objects.link(empty)
    mark = empty.constraints.new('LIMIT_ROTATION')
    mark.name, mark.is_twist_posing_limit = rig_twist_pose.NAME, True
    mark.driver_add("influence").driver.expression = "1"
    mark_path = mark.path_from_id("influence")
    bpy.context.view_layer.objects.active = empty
    bpy.ops.ed.undo_push(message="Object limit on")

    def object_state():
        e = bpy.data.objects["ClearUndoEmpty"]
        return e, ([(c.name, getattr(c, "is_twist_posing_limit", False)) for c in e.constraints],
                   [f.data_path for f in (e.animation_data.drivers if e.animation_data else ())])
    empty, obj_before = object_state()
    with bpy.context.temp_override(object=empty, active_object=empty, selected_editable_objects=[empty]):
        obj_cleared = bpy.ops.object.constraints_clear('EXEC_DEFAULT', True)
    empty, obj_after = object_state()
    bpy.ops.ed.undo()
    empty, obj_undone = object_state()
    bpy.ops.ed.redo()
    empty, obj_redone = object_state()
    object_ok = (obj_cleared == {'FINISHED'} and obj_before == ([(rig_twist_pose.NAME, True)], [mark_path])
                 and obj_after == ([], []) and obj_undone == obj_before and obj_redone == ([], []))
    check("posing_clear_is_one_undo_step", pose_ok and object_ok,
          {"pose": {"before": before, "after_clear": after_clear, "after_undo": after_undo,
                    "after_redo": after_redo, "driven_max_after_undo": driven_max},
           "object": {"before": obj_before, "after": obj_after, "undone": obj_undone, "redone": obj_redone}})


def native_limit_case(src):
    """An artist's own IK Y limit on an unmarked rig is read as the forearm's range where its frame is the role's (the
    forearm hangs from the upper arm itself) and ignored where a twist bone sits between them."""
    from angelo_agent import retarget
    out = {}
    for between in (False, True):
        names = {role: ("nat%d_" % between) + role for role in MIXAMO}
        tgt = humanoid("Native%d" % between, names, 1.6, 40, clavicles=True, root=True)
        tgt.location.x = 8.0 + 2.0 * between
        if between:   # A twist bone between the upper arm and the forearm.
            bpy.context.view_layer.objects.active = tgt
            bpy.ops.object.mode_set(mode='EDIT')
            eb = tgt.data.edit_bones
            upper, lower = eb[names["LeftUpperArm"]], eb[names["LeftLowerArm"]]
            twist_bone = eb.new("nat_upper_twist")
            twist_bone.head, twist_bone.tail = upper.tail.copy(), upper.tail + (upper.tail - upper.head) * 0.01
            twist_bone.parent, twist_bone.use_deform = upper, False
            lower.parent = twist_bone
            bpy.ops.object.mode_set(mode='OBJECT')
        pb = tgt.pose.bones[names["LeftLowerArm"]]
        pb.use_ik_limit_y, pb.ik_min_y, pb.ik_max_y = True, -math.radians(30.0), math.radians(30.0)
        retarget.retarget(src, tgt)
        bpy.context.scene.frame_set(FRAMES[-1])
        out[between] = math.degrees(abs(twists(tgt)["LeftLowerArm"]))
    # With a twist bone between, the artist's limit is not read: the straight elbow's default (the whole arc) applies,
    # so the source's 120 degrees are carried.
    check("native_limit_read_where_frames_agree", out[False] <= 30.5 and out[True] > 100.0,
          {"own_parent": round(out[False], 2), "twist_bone_between": round(out[True], 2)})


def main():
    try:
        if not hasattr(bpy.ops.angelo, "set_twist_limits"):
            check("operator_exists", False)
        else:
            check("operator_exists", True)
            src = humanoid("Source", SOURCE, 1.8, 0, clavicles=True, root=False)
            twisted_walk(src)
            bpy.context.scene.frame_set(FRAMES[-1])
            check("source_is_past_every_range", math.degrees(abs(twists(src)["LeftLowerArm"])) > 100.0)
            mixamo_case(src)
            rigify = rigify_case(src)
            reversed_hand_case(src)
            driven_residual_case(src)
            invalid_range_case(src)
            native_limit_case(src)
            saved_settings_case(src)
            unresolved_case()
            readback_seam_case()
            pose_body_case()
            pose_body_constrained_case()
            pose_body_keyed_case()
            clamp_hierarchy_case()
            cross_branch_case()
            cycle_case()
            native_constraint_case()
            generator_mark_case()
            rigify_controls_case()
            operator_reports_case(src, rigify)
            refusal_case(src)
            visibility_case(src)
            bias_case()
            posing_case()
            posing_ownership_case()
            native_frames_case()
            native_spaces_case()
            posing_seam_case()
            read_back_agreement_case()
            undo_case()   # Undo reloads the data: nothing after it holds an earlier reference.
            posing_clear_undo_case()
            cleanup_reset_case()
            oversized_case()
            winding_case()
            settle_case()
            references_case()
            markers_case()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_TWIST_LIMITS", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
