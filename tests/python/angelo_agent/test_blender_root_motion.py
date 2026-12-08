# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Root motion from the hips on rigs animated the way people animate, in a background Blender.

Each rig is a procedural humanoid with a root (``qa_humanoid``) walking with Euler-keyed limbs (the way most hand-made
and imported animation is keyed), plus a non-deforming prop bone under the root. Checked (doc/angelo/rigging.rst,
"Root motion"):

* ``IN_PLACE`` on a rig *with* a root: the hips stay over their rest place, and the root is left alone (it is
  neither moved nor keyed).
* ``ROOT``: the root travels as the hips did, the hips stay over the root, the prop under the root keeps its place
  in the world.
* Either way every limb points where it pointed before (within 0.5 degrees) and keeps its Euler rotation mode: the
  limbs' own curves still play.
* Running ``ROOT`` again changes nothing.
* ``yaw``: a walk that turns 90 degrees about the vertical turns the root by 90 degrees (within 3), and the hips
  face where they faced before.
* A click (no armature named) after a call that named another rig acts on the active rig.
* What it samples or sets and does not leave to playback comes back as it was: a limb edited by hand (not keyed yet)
  keeps the edit; where the clip plays (active, an NLA strip, at -1.75 and at 12.5) the hips show their new keys;
  where nothing plays them (the NLA off, a muted strip) the hips keep the hand-set pose and their keys were rewritten,
  and a root keyed for the first time in a muted clip shows what Blender's evaluation gives it; the time comes back.

Run through ``run_native_suites.py --include test_blender_root_motion``; check ``root-motion.json`` for ``success``.
Expected to fail on 2.0.0 (06259fa5bb0): the operator does not exist there.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-root-motion-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from qa_humanoid import angle, humanoid, walk, world_dir  # noqa: E402

REPORT = OUT / "root-motion.json"
SAMPLES = (1, 8, 15, 22, 29, 36)
LIMBS = [side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
state = {"success": False, "checks": {}, "details": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def rig(label, turn=False):
    names = {role: label + "_" + role for role in ROLES}
    obj = humanoid(label, names, 1.6, 0, clavicles=True, root=True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    prop = obj.data.edit_bones.new(label + "_Prop")
    prop.head, prop.tail, prop.parent, prop.use_deform = (0.3, 0, 0), (0.3, 0.1, 0), obj.data.edit_bones[
        names["Root"]], False
    bpy.ops.object.mode_set(mode='OBJECT')
    names["Prop"] = label + "_Prop"
    walk(obj, names)
    if turn:
        hips = obj.pose.bones[names["Hips"]]
        hips.rotation_mode = 'XYZ'
        for f in range(1, 41):
            hips.rotation_euler = (0.0, math.radians(90.0) * (f - 1) / 39, 0.0)   # The hips bone's Y is up.
            hips.keyframe_insert("rotation_euler", frame=f)
    return obj, names


def snapshot(obj, names, bones):
    out = {}
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        out[f] = {b: world_dir(obj, names.get(b, b)) for b in bones}
    return out


def limbs_kept(obj, names, before):
    worst = 0.0
    after = snapshot(obj, names, LIMBS)
    for f in SAMPLES:
        for b in LIMBS:
            worst = max(worst, angle(before[f][b][0], after[f][b][0]))
    modes = all(obj.pose.bones[names[b]].rotation_mode == 'XYZ' for b in LIMBS)
    return worst, modes


def root_keyed(obj, names):
    action = obj.animation_data.action
    path = 'pose.bones["%s"]' % names["Root"]
    return any(fc.data_path.startswith(path) for bag in _channelbags(action) for fc in bag.fcurves)


def _channelbags(action):
    for layer in action.layers:
        for strip in layer.strips:
            yield from strip.channelbags


def in_place_case():
    obj, names = rig("InPlace")
    before = snapshot(obj, names, LIMBS)
    result = bpy.ops.angelo.extract_root_motion(armature=obj.name, mode='IN_PLACE')
    rest = obj.matrix_world @ obj.data.bones[names["Hips"]].head_local
    span = 0.0
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        hips = world_dir(obj, names["Hips"])[1]
        span = max(span, Vector((hips.x - rest.x, hips.y - rest.y)).length)
    worst, modes = limbs_kept(obj, names, before)
    check("in_place_hips_stay_root_untouched", result == {'FINISHED'} and span < 0.02 * 1.6
          and not root_keyed(obj, names), {"span": round(span, 4), "root_keyed": root_keyed(obj, names)})
    check("in_place_limbs_and_euler_kept", worst < 0.5 and modes, {"worst_degrees": round(worst, 3)})


def root_case():
    obj, names = rig("OnRoot")
    before = snapshot(obj, names, LIMBS + ["Hips", "Prop"])
    result = bpy.ops.angelo.extract_root_motion(armature=obj.name, mode='ROOT')
    after = snapshot(obj, names, ["Hips", "Root", "Prop"])
    travel_error, over_root, prop_moved = 0.0, 0.0, 0.0
    for f in SAMPLES:
        h0, r1, h1 = before[f]["Hips"][1], after[f]["Root"][1], after[f]["Hips"][1]
        rest_root = obj.matrix_world @ obj.data.bones[names["Root"]].head_local
        rest_hips = obj.matrix_world @ obj.data.bones[names["Hips"]].head_local
        travel_error = max(travel_error, ((r1 - rest_root).xy - (h0 - rest_hips).xy).length)
        over_root = max(over_root, ((h1 - r1).xy - (rest_hips - rest_root).xy).length)
        prop_moved = max(prop_moved, (after[f]["Prop"][1] - before[f]["Prop"][1]).length)
    worst, modes = limbs_kept(obj, names, before)
    check("root_travels_hips_over_root_prop_still", result == {'FINISHED'} and travel_error < 0.01 * 1.6
          and over_root < 0.01 * 1.6 and prop_moved < 1e-4,
          {"travel_error": round(travel_error, 4), "over_root": round(over_root, 4), "prop": round(prop_moved, 5)})
    check("root_limbs_and_euler_kept", worst < 0.5 and modes, {"worst_degrees": round(worst, 3)})
    first = snapshot(obj, names, ["Root"])
    bpy.ops.angelo.extract_root_motion(armature=obj.name, mode='ROOT')
    second = snapshot(obj, names, ["Root"])
    drift = max((first[f]["Root"][1] - second[f]["Root"][1]).length for f in SAMPLES)
    check("root_rerun_changes_nothing", drift < 1e-4, {"drift": drift})


def hips_rotation(obj, names):
    """The hips' world orientation at each sampled frame (their direction alone is vertical, blind to a turn)."""
    out = {}
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        out[f] = (obj.matrix_world.to_3x3() @ obj.pose.bones[names["Hips"]].matrix.to_3x3()).to_quaternion()
    return out


def yaw_case():
    obj, names = rig("Turning", turn=True)
    before = hips_rotation(obj, names)
    result = bpy.ops.angelo.extract_root_motion(armature=obj.name, mode='ROOT', yaw=True)
    bpy.context.scene.frame_set(40)
    root = obj.pose.bones[names["Root"]]
    rest = obj.data.bones[names["Root"]].matrix_local.to_3x3()
    turned = (obj.matrix_world.to_3x3() @ root.matrix.to_3x3() @ rest.inverted()) @ Vector((0, -1, 0))
    degrees = math.degrees(math.atan2(turned.y, turned.x) - math.atan2(-1, 0))
    degrees = (degrees + 180) % 360 - 180
    after = hips_rotation(obj, names)
    hips_kept = max(math.degrees(before[f].rotation_difference(after[f]).angle) for f in SAMPLES)
    check("yaw_on_root_hips_kept", result == {'FINISHED'} and abs(abs(degrees) - 90.0) < 3.0 and hips_kept < 0.5,
          {"root_turn_degrees": round(degrees, 2), "hips_change_degrees": round(hips_kept, 3)})


def _hips_span(obj, names):
    """How far the hips stray over the ground from their rest place across the samples."""
    rest = obj.matrix_world @ obj.data.bones[names["Hips"]].head_local
    span = 0.0
    for f in SAMPLES:
        bpy.context.scene.frame_set(f)
        hips = world_dir(obj, names["Hips"])[1]
        span = max(span, Vector((hips.x - rest.x, hips.y - rest.y)).length)
    return span


def named_then_click_case():
    """A named call acts on the rig it names, even when another is active; a click (no name) afterwards acts on the
    active rig, never the one the earlier call named: an operator remembers a property's last value unless it is
    SKIP_SAVE, and a click (menu, F3) starts from those values, as a call with undo=True from Python does. Shipped
    bug: the click went to the rig the earlier call named."""
    named, named_names = rig("NamedFirst")
    named.location.x = 8.0
    obj, names = rig("ClickedNext")
    bpy.context.view_layer.objects.active = obj
    before_named, before_active = _hips_span(named, named_names), _hips_span(obj, names)
    first = bpy.ops.angelo.extract_root_motion('EXEC_DEFAULT', True, armature=named.name, mode='IN_PLACE')
    named_span, active_untouched = _hips_span(named, named_names), _hips_span(obj, names)
    second = bpy.ops.angelo.extract_root_motion('EXEC_DEFAULT', True, mode='IN_PLACE')
    active_span = _hips_span(obj, names)
    limit = 0.02 * 1.6
    check("a_click_after_a_named_call_acts_on_the_active_rig",
          first == {'FINISHED'} and second == {'FINISHED'} and before_named > limit and named_span < limit
          and abs(active_untouched - before_active) < 1e-6 and before_active > limit and active_span < limit,
          {"named_span": [round(before_named, 4), round(named_span, 4)],
           "active_span": [round(before_active, 4), round(active_untouched, 4), round(active_span, 4)]})

def root_keyed_in(action, slot, names):
    path = 'pose.bones["%s"]' % names["Root"]
    return any(fc.data_path.startswith(path) for bag in _channelbags(action) if bag.slot == slot for fc in bag.fcurves)


def restore_case():
    """What the extraction samples or sets and does not leave to playback comes back as it was, after the final
    evaluation (W-10's class): a limb edited by hand and not keyed yet keeps the edit; where the clip plays (the
    active action, an NLA strip, at -1.75 and inside the strip at 12.5) the rewritten hips show their new keys; where
    nothing plays them (the NLA off, a muted strip) the hips keep the pose set by hand (and their keys were rewritten),
    and a root keyed for the first time in a muted clip shows Blender's evaluation of it; the time comes back."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import scene_time, set_time
    for variant, time, mode in (("active", -1.75, 'IN_PLACE'), ("nla", -1.75, 'IN_PLACE'), ("nla_mid", 12.5, 'IN_PLACE'),
                                ("solo_muted", 12.5, 'IN_PLACE'), ("nla_off", 12.5, 'IN_PLACE'),
                                ("muted_root", 12.5, 'ROOT')):
        obj, names = rig("Kept" + variant.title().replace("_", ""))
        ad = obj.animation_data
        action, slot = ad.action, ad.action_slot
        travel_x = next(c for bag in _channelbags(action) for c in bag.fcurves
                        if c.data_path == 'pose.bones["%s"].location' % names["Hips"] and c.array_index == 0)
        for point in travel_x.keyframe_points:   # Travel from the first key on: stale playback would show it.
            for co in (point.co, point.handle_left, point.handle_right):
                co.y += 0.3
        if variant != "active":
            strip = ad.nla_tracks.new().strips.new(action.name, 1, action)
            strip.action_slot = slot
            ad.action = None
            strip.mute = variant == "muted_root"
            ad.use_nla = variant != "nla_off"
            if variant == "solo_muted":   # Blender plays a soloed track even with its mute flag set.
                track = ad.nla_tracks[0]
                track.mute, track.is_solo = True, True
        scene = bpy.context.scene
        set_time(scene, time)
        plays = variant in ("active", "nla", "nla_mid", "solo_muted")
        arm, hips = obj.pose.bones[names["LeftUpperArm"]], obj.pose.bones[names["Hips"]]
        root = obj.pose.bones[names["Root"]]
        arm.rotation_euler.x += 0.3   # Moved by hand, not keyed yet.
        if not plays:
            hips.location, root.location = (0.11, 0.22, 0.33), (0.4, 0.5, 0.0)
        edited = (arm.rotation_euler.x, tuple(hips.location), tuple(root.location))
        hips_path = 'pose.bones["%s"].location' % names["Hips"]
        keys_before = [tuple(tuple(k.co) for k in c.keyframe_points) for bag in _channelbags(action)
                       if bag.slot == slot for c in bag.fcurves if c.data_path == hips_path]
        try:
            root_motion.extract_root_motion(obj, mode)
            error = None
        except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
            error = repr(caught)
        path = 'pose.bones["%s"].location' % names["Hips"]
        curves = {c.array_index: c for bag in _channelbags(action) if bag.slot == slot for c in bag.fcurves
                  if c.data_path == path}
        check("restore_%s_pending_edit_and_time_kept" % variant, error is None
              and abs(arm.rotation_euler.x - edited[0]) < 1e-6 and abs(scene_time(scene) - time) < 1e-6,
              [error, edited[0], arm.rotation_euler.x, scene_time(scene)])
        keys_after = [tuple(tuple(k.co) for k in c.keyframe_points) for bag in _channelbags(action)
                      if bag.slot == slot for c in bag.fcurves if c.data_path == hips_path]
        if plays:   # The bake happened (keys changed) and its hips show.
            shown = (keys_after != keys_before and bool(curves)
                     and all(abs(hips.location[i] - c.evaluate(time)) < 1e-4 for i, c in curves.items()))
            rest = obj.matrix_world @ obj.data.bones[names["Hips"]].head_local
            head = world_dir(obj, names["Hips"])[1]
            travel = Vector((head.x - rest.x, head.y - rest.y)).length   # Taken out: the bake happened.
            check("restore_%s_rewritten_hips_shown" % variant, error is None and shown and travel < 0.02 * 1.6,
                  [tuple(hips.location), {i: c.evaluate(time) for i, c in curves.items()}, travel])
        else:
            hips_kept = all(abs(a - b) < 1e-6 for a, b in zip(tuple(hips.location), edited[1]))
            if mode != 'ROOT':   # In Place leaves the root alone: the hand-set root stays.
                hips_kept = hips_kept and all(abs(a - b) < 1e-6 for a, b in zip(tuple(root.location), edited[2]))
            if mode == 'ROOT':
                # The root is keyed for the first time, in a muted clip: Blender's evaluation now gives it its default
                # at every frame change, and that is what shows (never a value playback would undo).
                shown_root = tuple(root.location)
                scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
                stable = all(abs(a - b) < 1e-6 for a, b in zip(shown_root, tuple(root.location)))
                done = root_keyed_in(action, slot, names) and stable and keys_after != keys_before
            else:   # The bake happened: the hips keys changed.
                done = keys_after != keys_before
            check("restore_%s_pose_kept_where_nothing_plays" % variant, error is None and hips_kept and done,
                  [edited[1:], tuple(hips.location), tuple(root.location), done])


def two_clips_case():
    """Two clips On the Root, the root unkeyed in both: the second clip is sampled from the pose as left, never the
    first clip's last root offset, so both get the same root keys (W-10 r9)."""
    from angelo_agent import root_motion
    obj, names = rig("TwoClips")
    ad = obj.animation_data
    first, slot = ad.action, ad.action_slot
    second = first.copy()
    second.name = "SecondClip"
    strip = ad.nla_tracks.new().strips.new(second.name, 1, second)
    strip.action_slot = second.slots[0]
    try:
        root_motion.extract_root_motion(obj, 'ROOT')
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    path = 'pose.bones["%s"].location' % names["Root"]

    def root_keys(action):
        return sorted((c.array_index, tuple(tuple(k.co) for k in c.keyframe_points)) for bag in _channelbags(action)
                      for c in bag.fcurves if c.data_path == path)
    check("two_clips_get_the_same_root_keys", error is None and root_keys(first) and root_keys(first) == root_keys(second),
          [error, root_keys(first)[:1], root_keys(second)[:1]])


def pending_vertical_case():
    """A pending hips edit while the clip plays (W-10 r11): the hips' vertical curve is sparse (two keys, different
    values) and the time fractional (12.5). In Place rewrites only the travel; the vertical curve keeps its keys
    exactly (Keys(keep_played)), so its playback between frames is its own and the hand edit on it survives."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time
    obj, names = rig("PendingZ")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    path = 'pose.bones["%s"].location' % names["Hips"]
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    z = bag.fcurves.find(path, index=1) or bag.fcurves.new(path, index=1)   # The hips bone's Y is up.
    z.keyframe_points.clear()
    for frame, value in ((1, 0.0), (24, 0.2)):
        z.keyframe_points.insert(frame, value)
    z.update()
    keys_before = [tuple(k.co) for k in z.keyframe_points]
    scene = bpy.context.scene
    set_time(scene, 12.5)
    hips = obj.pose.bones[names["Hips"]]
    hips.location.y += 0.05   # Moved by hand, not keyed yet.
    edited = hips.location.y
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    z = next(b for b in _channelbags(action) if b.slot == slot).fcurves.find(path, index=1)
    check("pending_vertical_hips_edit_survives_and_its_curve_is_kept", error is None
          and [tuple(k.co) for k in z.keyframe_points] == keys_before and abs(hips.location.y - edited) < 1e-6,
          [error, keys_before, [tuple(k.co) for k in z.keyframe_points], edited, hips.location.y])


def pending_rotation_case():
    """A pending hips rotation edit over a sparse quaternion clip (W-10 r12): two keys, 0 and 90 degrees, so between
    them the curves play an unnormalized quaternion (w about 0.854 at the midpoint) that a matrix decomposition
    returns normalized (about 0.924): one rotation. In Place with Turn off changes no rotation, so the rotation curves
    keep their keys and the hand edit at 12.5 survives (rig_pose_write._keep_rotation, Keys(keep_played))."""
    from mathutils import Quaternion
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time
    obj, names = rig("PendingQuat")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    hips = obj.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    path = 'pose.bones["%s"].rotation_quaternion' % names["Hips"]
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    turned = Quaternion((1.0, 0.0, 0.0), math.radians(90.0))
    for index in range(4):
        curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
        curve.keyframe_points.clear()
        for frame, value in ((1, (1.0, 0.0, 0.0, 0.0)[index]), (24, turned[index])):
            curve.keyframe_points.insert(frame, value)
        curve.update()
    keys_before = [[tuple(k.co) for k in bag.fcurves.find(path, index=i).keyframe_points] for i in range(4)]
    scene = bpy.context.scene
    set_time(scene, 12.5)
    hips.rotation_quaternion = hips.rotation_quaternion @ Quaternion((0.0, 1.0, 0.0), math.radians(5.0))
    edited = tuple(hips.rotation_quaternion)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    keys_after = [[tuple(k.co) for k in bag.fcurves.find(path, index=i).keyframe_points] for i in range(4)]
    check("pending_hips_rotation_edit_survives_and_its_curves_are_kept", error is None and keys_after == keys_before
          and max(abs(a - b) for a, b in zip(hips.rotation_quaternion, edited)) < 1e-6,
          [error, keys_before, keys_after, edited, tuple(hips.rotation_quaternion)])


def generated_vertical_case():
    """A hips vertical curve that plays through a Generator alone, no keys (W-10 r12): it already plays every sample,
    so it is kept as it is, with no keys added for its additive modifier to add to again."""
    from angelo_agent import root_motion
    obj, names = rig("GeneratedZ")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    path = 'pose.bones["%s"].location' % names["Hips"]
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    y = bag.fcurves.find(path, index=1) or bag.fcurves.new(path, index=1)
    y.keyframe_points.clear()
    generator = y.modifiers.new('GENERATOR')
    generator.use_additive = True
    generator.coefficients = (0.1, 0.001)
    y.update()
    played = [y.evaluate(frame) for frame in (1, 12, 24)]
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    y = next(b for b in _channelbags(action) if b.slot == slot).fcurves.find(path, index=1)
    check("generator_only_vertical_curve_is_kept", error is None and len(y.keyframe_points) == 0
          and len(y.modifiers) == 1 and [y.evaluate(frame) for frame in (1, 12, 24)] == played,
          [error, len(y.keyframe_points), len(y.modifiers), played, [y.evaluate(frame) for frame in (1, 12, 24)]])


def pending_axis_angle_case():
    """A pending edit over an unchanged small axis-angle tilt (W-10 r13): the bake compares the sample with the
    decomposed rotation itself, not after the float axis-angle conversion (0.01 radians round-trips to 0.0100068), so
    the tilt's curves keep their keys and the hand edit survives."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time
    obj, names = rig("PendingAxisAngle")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    hips = obj.pose.bones[names["Hips"]]
    hips.rotation_mode = 'AXIS_ANGLE'
    path = 'pose.bones["%s"].rotation_axis_angle' % names["Hips"]
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    for index, value in enumerate((0.01, 1.0, 0.0, 0.0)):
        curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
        curve.keyframe_points.clear()
        for frame in (1, 24):
            curve.keyframe_points.insert(frame, value)
        curve.update()
    keys_before = [[tuple(k.co) for k in bag.fcurves.find(path, index=i).keyframe_points] for i in range(4)]
    set_time(bpy.context.scene, 12.5)
    hips.rotation_axis_angle[0] = 0.05   # Turned by hand, not keyed yet.
    edited = tuple(hips.rotation_axis_angle)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    keys_after = [[tuple(k.co) for k in bag.fcurves.find(path, index=i).keyframe_points] for i in range(4)]
    check("pending_axis_angle_edit_survives_over_a_small_tilt", error is None and keys_after == keys_before
          and max(abs(a - b) for a, b in zip(hips.rotation_axis_angle, edited)) < 1e-6,
          [error, keys_before, keys_after, edited, tuple(hips.rotation_axis_angle)])


def _action_snapshot(action):
    """All (slot, data_path, array_index, keyframes) of ``action`` for asserting atomic zero-mutation on refusal."""
    rows = []
    for bag in _channelbags(action):
        slot_id = getattr(bag.slot, "identifier", None)
        for fc in bag.fcurves:
            rows.append((slot_id, fc.data_path, fc.array_index, tuple(tuple(k.co) for k in fc.keyframe_points)))
    return sorted(rows)


def _pose_snapshot(obj):
    return {pb.name: (pb.rotation_mode, tuple(pb.location), tuple(pb.rotation_euler), tuple(pb.rotation_quaternion),
                      tuple(pb.rotation_axis_angle), tuple(pb.scale))
            for pb in obj.pose.bones}


def axis_angle_turn_refused_case():
    """Turn (yaw=True) refuses AXIS_ANGLE rotation on any rewritten bone (ROOT: root and its children; IN_PLACE:
    hips) — whether set currently or keyed in any destination action/slot — atomically before the first write,
    telling the person to switch to Quaternion or XYZ Euler. Non-Turn (yaw=False) and non-rewritten bones still work."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import RigError, explain, scene_time, set_time

    # 1. ROOT + Turn with Root currently AXIS_ANGLE (with an unkeyed pending edit on an arm and fractional time).
    obj, names = rig("RefuseRootAA", turn=True)
    root = obj.pose.bones[names["Root"]]
    arm = obj.pose.bones[names["LeftUpperArm"]]
    set_time(bpy.context.scene, 12.5)
    root.rotation_mode = 'AXIS_ANGLE'
    arm.rotation_euler.x += 0.35
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    before_act, before_pose = _action_snapshot(action), _pose_snapshot(obj)
    caught = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except RigError as error:
        caught = error
    op_error = None
    try:
        op_result = bpy.ops.angelo.extract_root_motion(armature=obj.name, mode='ROOT', yaw=True)
    except RuntimeError as error:
        op_result = {'CANCELLED'}
        op_error = str(error)
    msg = explain(caught) if caught is not None else ""
    refused_atomic = (_action_snapshot(action) == before_act and _pose_snapshot(obj) == before_pose
                      and not root_keyed(obj, names) and obj.animation_data.action == action
                      and obj.animation_data.action_slot == slot and abs(scene_time(bpy.context.scene) - 12.5) < 1e-6)
    # Following the refusal message by switching Root to XYZ succeeds immediately (no stale depsgraph false refusal).
    bpy.context.view_layer.update()
    root.rotation_mode = 'XYZ'
    retry_err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except Exception as error:   # noqa: BLE001 - reported as the check's detail.
        retry_err = repr(error)
    check("axis_angle_root_turn_refused_atomically",
          caught is not None and caught.args[0] == "axis_angle_turn" and names["Root"] in caught.args[1:]
          and "Quaternion" in msg and "XYZ Euler" in msg and names["Root"] in msg
          and op_result == {'CANCELLED'} and op_error is not None and msg in op_error
          and refused_atomic and retry_err is None and root_keyed(obj, names),
          {"caught": repr(caught), "msg": msg, "op": op_result, "op_error": op_error,
           "refused_atomic": refused_atomic, "retry_err": retry_err})

    # 2. ROOT + Turn with a root child (Prop, then Hips) currently AXIS_ANGLE while Root is XYZ.
    child_ok = True
    child_details = {}
    for role in ("Prop", "Hips"):
        obj, names = rig("RefuseChild" + role, turn=True)
        obj.pose.bones[names["Root"]].rotation_mode = 'XYZ'
        obj.pose.bones[names[role]].rotation_mode = 'AXIS_ANGLE'
        action = obj.animation_data.action
        before_act, before_pose = _action_snapshot(action), _pose_snapshot(obj)
        err = None
        try:
            root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
        except RigError as error:
            err = error
        ok = (err is not None and err.args[0] == "axis_angle_turn" and names[role] in err.args[1:]
              and _action_snapshot(action) == before_act and _pose_snapshot(obj) == before_pose
              and not root_keyed(obj, names))
        child_ok = child_ok and ok
        child_details[role] = {"caught": repr(err), "ok": ok}
    check("axis_angle_root_child_turn_refused_atomically", child_ok, child_details)

    # 3. IN_PLACE + Turn with Hips AXIS_ANGLE -> refused; with ONLY Root AXIS_ANGLE (unrewritten) -> succeeds.
    obj, names = rig("RefuseInPlaceHips", turn=True)
    obj.pose.bones[names["Hips"]].rotation_mode = 'AXIS_ANGLE'
    action = obj.animation_data.action
    before_act, before_pose = _action_snapshot(action), _pose_snapshot(obj)
    err = None
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE', yaw=True)
    except RigError as error:
        err = error
    refused_ok = (err is not None and err.args[0] == "axis_angle_turn" and names["Hips"] in err.args[1:]
                  and _action_snapshot(action) == before_act and _pose_snapshot(obj) == before_pose)
    obj_ok, names_ok = rig("AllowInPlaceRootAA", turn=True)
    obj_ok.pose.bones[names_ok["Root"]].rotation_mode = 'AXIS_ANGLE'
    obj_ok.pose.bones[names_ok["Hips"]].rotation_mode = 'XYZ'
    allow_err = None
    try:
        root_motion.extract_root_motion(obj_ok, 'IN_PLACE', yaw=True)
    except Exception as error:   # noqa: BLE001 - reported as the check's detail.
        allow_err = repr(error)
    check("axis_angle_in_place_hips_turn_refused_atomically",
          refused_ok and allow_err is None and not root_keyed(obj_ok, names_ok),
          {"hips_refused": repr(err), "root_only_allow_err": allow_err})

    # 4. Keyed rotation_mode switching to AXIS_ANGLE in a 2nd destination (NLA strip) -> atomic refusal leaves Clip 1
    #    completely untouched even though Clip 1 itself is pure XYZ and current rotation_mode is XYZ.
    obj, names = rig("RefuseKeyedDest", turn=True)
    ad = obj.animation_data
    clip1, slot1 = ad.action, ad.action_slot
    clip2 = clip1.copy()
    clip2.name = "SecondClipAA"
    slot2 = clip2.slots[0]
    root = obj.pose.bones[names["Root"]]
    ad.action, ad.action_slot = clip2, slot2
    root.rotation_mode = 'XYZ'
    root.keyframe_insert("rotation_mode", frame=1)
    root.rotation_mode = 'AXIS_ANGLE'
    root.keyframe_insert("rotation_mode", frame=15)
    root.rotation_mode = 'XYZ'
    ad.action, ad.action_slot = clip1, slot1
    strip = ad.nla_tracks.new().strips.new(clip2.name, 1, clip2)
    strip.action_slot = slot2
    set_time(bpy.context.scene, 1)
    before1, before2, before_pose = _action_snapshot(clip1), _action_snapshot(clip2), _pose_snapshot(obj)
    err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except RigError as error:
        err = error
    check("axis_angle_keyed_destination_turn_refused_atomically",
          err is not None and err.args[0] == "axis_angle_turn" and names["Root"] in err.args[1:]
          and root.rotation_mode == 'XYZ' and _action_snapshot(clip1) == before1
          and _action_snapshot(clip2) == before2 and _pose_snapshot(obj) == before_pose
          and ad.action == clip1 and ad.action_slot == slot1,
          {"caught": repr(err), "mode_now": root.rotation_mode,
           "clip1_unchanged": _action_snapshot(clip1) == before1,
           "clip2_unchanged": _action_snapshot(clip2) == before2})

    # 5. Non-Turn (yaw=False) with AXIS_ANGLE Root still succeeds (alongside pending_axis_angle_case for IN_PLACE).
    obj, names = rig("AllowNonTurnAA")
    obj.pose.bones[names["Root"]].rotation_mode = 'AXIS_ANGLE'
    non_turn_err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=False)
    except Exception as error:   # noqa: BLE001 - reported as the check's detail.
        non_turn_err = repr(error)
    check("axis_angle_non_turn_root_succeeds", non_turn_err is None and root_keyed(obj, names),
          {"error": non_turn_err, "root_keyed": root_keyed(obj, names)})


def spin_turn_case():
    """In Place with Turn over a continuous hips spin from +90 through 0 to -270 degrees (W-10 r13): the last source
    quaternion has a negative w, yet the baked track keeps one sign from frame to frame (no component track crosses
    zero into a half turn between frames)."""
    from angelo_agent import root_motion
    obj, names = rig("SpinTurn")
    hips = obj.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    for f in range(1, 42):   # Explicit components: the axis-angle constructor would wrap -270 to +90.
        half = math.radians(90.0 - 9.0 * (f - 1)) / 2.0   # 40 intervals: aligned (0 degrees) on frame 11.
        hips.rotation_quaternion = (math.cos(half), 0.0, math.sin(half), 0.0)   # The hips bone's Y is up.
        hips.keyframe_insert("rotation_quaternion", frame=f)
    last_w = hips.rotation_quaternion[0]
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE', yaw=True)
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    path = 'pose.bones["%s"].rotation_quaternion' % names["Hips"]
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    curves = [bag.fcurves.find(path, index=i) for i in range(4)]
    # Whole frames and the half frames between them (10.5 straddles the aligned frame 11).
    track = [[c.evaluate(f / 2.0) for c in curves] for f in range(2, 83)]
    worst = min(sum(a * b for a, b in zip(track[i], track[i + 1])) for i in range(len(track) - 1))
    norms = min(math.sqrt(sum(v * v for v in q)) for q in track)
    # The turn is removed: every whole and half frame plays (close to) no hips rotation, so the rewrite happened.
    turned = max(math.degrees(2.0 * math.acos(min(1.0, abs(q[0]) / math.sqrt(sum(v * v for v in q)))))
                 for q in track)
    check("spin_turn_keeps_one_quaternion_sign", error is None and last_w < 0.0 and worst > 0.0 and norms > 0.5
          and turned < 2.0, [error, last_w, worst, norms, turned])


def full_turn_edit_case():
    """A full 360-degree hips turn keyed from +identity to -identity, a pending hips edit on the last frame, In Place
    with Turn (W-10 r14): the bake removes the turn, so the last frame plays +identity where -identity played, the
    same rotation, and the edit there survives (keyed_snapshot: q and -q are one rotation)."""
    from mathutils import Quaternion
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time
    obj, names = rig("FullTurn")
    hips = obj.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    for f in range(1, 42):
        half = math.radians(-9.0 * (f - 1)) / 2.0   # 0 to -360 degrees: the last key is (-1, 0, 0, 0).
        hips.rotation_quaternion = (math.cos(half), 0.0, math.sin(half), 0.0)
        hips.keyframe_insert("rotation_quaternion", frame=f)
    set_time(bpy.context.scene, 41)
    hips.rotation_quaternion = hips.rotation_quaternion @ Quaternion((1.0, 0.0, 0.0), math.radians(5.0))
    edited = tuple(hips.rotation_quaternion)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    path = 'pose.bones["%s"].rotation_quaternion' % names["Hips"]
    w_curve = next(b for b in _channelbags(action) if b.slot == slot).fcurves.find(path, index=0)
    last_w_before = w_curve.evaluate(41)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE', yaw=True)
        error = None
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        error = repr(caught)
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    last_w_after = bag.fcurves.find(path, index=0).evaluate(41)
    now = Quaternion(hips.rotation_quaternion)
    same = abs(now.normalized().dot(Quaternion(edited).normalized())) > 1.0 - 1e-9
    # The edit, keyed, interpolates from frame 40 without a half turn: it is in the baked keys' hemisphere.
    hips.keyframe_insert("rotation_quaternion", frame=41)
    curves = [bag.fcurves.find(path, index=i) for i in range(4)]
    between = [Quaternion([c.evaluate(f) for c in curves]).normalized() for f in (40.0, 40.5, 41.0)]
    # Frame 41 holds the re-keyed 5-degree edit, and the midpoint stays within 6 degrees of frame 40 (a componentwise
    # average of opposite-hemisphere keys keeps positive dot products while turning about 177 degrees).
    smooth = (abs(between[2].dot(Quaternion(edited).normalized())) > 1.0 - 1e-9
              and math.degrees(between[0].rotation_difference(between[1]).angle) < 6.0)
    check("full_turn_edit_on_a_sign_flipped_frame_survives", error is None and last_w_before < 0.0
          and last_w_after > 0.0 and same and smooth,
          [error, last_w_before, last_w_after, edited, tuple(hips.rotation_quaternion), [tuple(q) for q in between]])


def euler_and_quat_turn_bakes_case():
    """Euler and Quaternion ROOT Turn bakes over a full 0 -> 360 degree spin stay continuous and preserve hips world
    orientation (unchanged vs W-10 base 00db2fda695)."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time

    # Euler ROOT Turn bake: Z unwraps cleanly 0 -> 2*pi, hips world orientation kept.
    obj, names = rig("EulerTurnSpin")
    root, hips = obj.pose.bones[names["Root"]], obj.pose.bones[names["Hips"]]
    root.rotation_mode, hips.rotation_mode = 'XYZ', 'XYZ'
    for f in range(1, 42):
        hips.rotation_euler = (0.0, math.radians(9.0 * (f - 1)), 0.0)
        hips.keyframe_insert("rotation_euler", frame=f)
    before = hips_rotation(obj, names)
    err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        err = repr(caught)
    after = hips_rotation(obj, names)
    hips_err = max(math.degrees(before[f].rotation_difference(after[f]).angle) for f in SAMPLES)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    z_curve = bag.fcurves.find('pose.bones["%s"].rotation_euler' % names["Root"], index=2)
    z_vals = [z_curve.evaluate(f / 2.0) for f in range(2, 83)] if z_curve else []
    max_step = max((abs(z_vals[i + 1] - z_vals[i]) for i in range(len(z_vals) - 1)), default=99.0)
    check("euler_root_turn_full_spin_smooth",
          err is None and z_curve is not None and abs(z_vals[0]) < 1e-3 and abs(z_vals[-1] - 2.0 * math.pi) < 1e-2
          and max_step < math.radians(6.0) and hips_err < 0.5,
          {"error": err, "z_end_deg": round(math.degrees(z_vals[-1]), 3) if z_vals else None,
           "max_step_deg": round(math.degrees(max_step), 3), "hips_err": round(hips_err, 4)})

    # Quaternion ROOT Turn bake: single continuous hemisphere, smooth fractional frames, hips world orientation kept.
    obj, names = rig("QuatTurnSpin")
    root, hips = obj.pose.bones[names["Root"]], obj.pose.bones[names["Hips"]]
    root.rotation_mode, hips.rotation_mode = 'QUATERNION', 'QUATERNION'
    for f in range(1, 42):
        half = math.radians(9.0 * (f - 1)) / 2.0
        hips.rotation_quaternion = (math.cos(half), 0.0, math.sin(half), 0.0)
        hips.keyframe_insert("rotation_quaternion", frame=f)
    before = hips_rotation(obj, names)
    err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        err = repr(caught)
    after = hips_rotation(obj, names)
    hips_err = max(math.degrees(before[f].rotation_difference(after[f]).angle) for f in SAMPLES)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    bag = next(b for b in _channelbags(action) if b.slot == slot)
    q_curves = [bag.fcurves.find('pose.bones["%s"].rotation_quaternion' % names["Root"], index=i) for i in range(4)]
    track = [[c.evaluate(f / 2.0) for c in q_curves] for f in range(2, 83)] if all(q_curves) else []
    min_dot = min((sum(a * b for a, b in zip(track[i], track[i + 1])) for i in range(len(track) - 1)), default=-1.0)
    min_norm = min((math.sqrt(sum(v * v for v in q)) for q in track), default=0.0)
    set_time(bpy.context.scene, 21)
    root_half = math.degrees(root.matrix_basis.to_quaternion().angle)
    check("quat_root_turn_full_spin_continuous",
          err is None and all(q_curves) and min_dot > 0.0 and min_norm > 0.5
          and abs(root_half - 180.0) < 1.0 and hips_err < 0.5,
          {"error": err, "min_dot": round(min_dot, 4), "min_norm": round(min_norm, 4),
           "root_half_deg": round(root_half, 3), "hips_err": round(hips_err, 4)})


def euler_over_180_untouched_edit_case():
    """An unkeyed >180-degree Euler edit on an untouched channel (X = 270 deg) while Turn unwraps Z from 0 to 360 deg:
    element-by-element restore preserves X = 270 deg verbatim (never wrapping it to -90 deg) while Z shows 360 deg."""
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import set_time
    obj, names = rig("EulerOver180Edit")
    root, hips = obj.pose.bones[names["Root"]], obj.pose.bones[names["Hips"]]
    root.rotation_mode, hips.rotation_mode = 'XYZ', 'XYZ'
    for f in (1, 41):
        root.rotation_euler = (0.0, 0.0, 0.0)
        root.keyframe_insert("rotation_euler", frame=f)
    for f in range(1, 42):
        hips.rotation_euler = (0.0, math.radians(9.0 * (f - 1)), 0.0)
        hips.keyframe_insert("rotation_euler", frame=f)
    set_time(bpy.context.scene, 41)
    root.rotation_euler = (math.radians(270.0), 0.0, 0.0)   # >180 deg edit on untouched X channel.
    err = None
    try:
        root_motion.extract_root_motion(obj, 'ROOT', yaw=True)
    except Exception as caught:   # noqa: BLE001 - reported as the check's detail.
        err = repr(caught)
    got = tuple(root.rotation_euler)
    check("euler_over_180_untouched_edit_preserved",
          err is None and abs(got[0] - math.radians(270.0)) < 1e-5 and abs(got[1]) < 1e-5
          and abs(got[2] - 2.0 * math.pi) < 1e-3,
          {"error": err, "got_deg": [round(math.degrees(v), 3) for v in got]})


def main():
    try:
        in_place_case()
        root_case()
        yaw_case()
        named_then_click_case()
        restore_case()
        two_clips_case()
        pending_vertical_case()
        pending_rotation_case()
        generated_vertical_case()
        pending_axis_angle_case()
        axis_angle_turn_refused_case()
        spin_turn_case()
        full_turn_edit_case()
        euler_and_quat_turn_bakes_case()
        euler_over_180_untouched_edit_case()
        state["success"] = len(state["checks"]) == 34 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ROOT_MOTION", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
