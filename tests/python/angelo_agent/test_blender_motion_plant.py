# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion onto the person's rig with planted feet leaves the rig as it was (motion_plant; 2.2.0 break-it M1),
in a real background Blender, from Kimodo's own walk with its contact labels (motion_clip_fixtures.real_walk).

* **A plain FK rig** (no IK; it already has an action of its own): no bone and no constraint is added; the new action
  keys no bone the rig didn't have; switched back, the previous action plays exactly as before (every bone within
  1e-5 on sampled frames, the channels it never keys held at their values from before the job: in Blender those keep
  whatever was last evaluated after any action switch); the planted feet: the baked FK result slides exactly as the
  same planting through IK does (each joint's worst drift over its contact frames within ``SAME_PLANT`` of the IK
  rig's), and within the job's own bound (``motion_checks.SLIDE_TOLERANCE`` of the height). Retargeting plants the
  stretches it finds still on the floor; Kimodo's labels also cover lift-off frames, where an ankle moves (reported).
* **A rig with Angelo IK on its limbs**: planted through its own IK; its controls stay, nothing is added.
* **A rig whose leg another controller drives** (a Copy Rotation of the person's, no control to animate): refused
  before generating (``job_motion.refuse_driven``). Control rigs Angelo can work out (a generated Rigify rig) take the
  motion on their controls: test_blender_motion_control_rig.
* **A rig without feet**: no planting, nothing added.
* **A failure partway** (break-it S1): retargeting with planting has made a new action active and added IK controls;
  ``motion_job_safety.Rollback.undo`` puts the previous action, its slot and fake-user flag, the bones, the
  constraints and every pose value back, removes the new actions, and reports nothing it couldn't undo.
* **Held out**: a taller rig turned 90 degrees with a root bone and no clavicles, the FK checks again.

Run through ``run_native_suites.py --include test_blender_motion_plant``; check ``motion-plant.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Matrix  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-plant-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
from qa_humanoid import humanoid, walk  # noqa: E402
from motion_clip_fixtures import real_walk  # noqa: E402

bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "motion-plant.json"
SAME_PLANT = 0.001    # Meters: the FK bake's per-joint slide against the same planting through IK.
FEW_FRAMES_BETWEEN_M = 0.01   # A whole bake's interpolation between keys, against the key at that time.
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
state = {"success": False, "checks": {}, "details": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def clear():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for data in (bpy.data.armatures, bpy.data.actions, bpy.data.collections):
        for item in list(data):
            data.remove(item)


def rig(label, height, layout, turn=0.0, place=(0.0, 0.0)):
    obj = humanoid(label, {r: label + "_" + r for r in ROLES}, height, 40, **layout)
    bpy.ops.object.mode_set(mode='OBJECT')
    obj.matrix_world = Matrix.Translation((place[0], place[1], 0.0)) @ Matrix.Rotation(turn, 4, 'Z')
    return obj


def source():
    from angelo_agent import motion_clip
    clip = motion_clip.from_data(*real_walk())
    motion_clip.settle_on_floor(clip)
    motion_clip.keep_on_floor(clip)
    collection = bpy.data.collections.new("src")
    bpy.context.scene.collection.children.link(collection)
    return clip, motion_clip.build_source(clip, "Src", collection, bpy.context.scene, start_frame=1)


def pose(obj, frames):
    scene, out = bpy.context.scene, {}
    for frame in frames:
        scene.frame_set(frame)
        out[frame] = {pb.name: pb.matrix.copy() for pb in obj.pose.bones}
    return out


def same(a, b):
    worst = 0.0
    for frame in a:
        for name, m in a[frame].items():
            n = b[frame].get(name)
            worst = max(worst, 9.0 if n is None else max(abs(x - y) for r1, r2 in zip(m, n) for x, y in zip(r1, r2)))
    return worst


def planted_slide(obj, clip, src, label):
    """Worst horizontal drift of each foot over the clip's contact runs, on the target (motion_checks)."""
    from angelo_agent import motion_checks, motion_clip
    from angelo_agent.game_rig import role_map
    scene = bpy.context.scene
    frames = list(range(1, motion_clip.end_frame(clip, scene, 1) + 1))
    roles = role_map(obj)[0]
    hips, feet = motion_checks.sample(obj, roles, frames)
    floor, height = motion_checks.rest_floor_and_height(obj)
    contacts = {role: motion_checks.contacts_on_frames(clip.contacts[:, col], clip.fps, 24, len(frames))
                for role, col in motion_checks.contact_columns(role_map(src)[0], clip.contact_joints, feet).items()}
    report = motion_checks.measure(feet, contacts, hips, height, floor, 24,
                                   clearance=motion_checks.rest_clearance(obj, roles, floor))
    per_role = {role: motion_checks.measure({role: feet[role]}, {role: on}, hips, height, floor, 24)["foot_slide"]["worst"]
                for role, on in contacts.items()}
    state["details"][label + "_measure"] = {"report": report, "per_role_slide": per_role}
    return per_role, report["foot_slide"]["worst"], height


def fk_case(label, height, layout, turn=0.0, place=(0.0, 0.0)):
    from angelo_agent import motion_plant
    clear()
    obj = rig(label, height, layout, turn, place)
    walk(obj, {r: label + "_" + r for r in ROLES})
    previous = obj.animation_data.action
    previous.use_fake_user = True
    frames = (1, 9, 17, 25)
    before_pose = pose(obj, frames)
    channels = {pb.name: (tuple(pb.location), tuple(pb.rotation_quaternion), tuple(pb.rotation_euler), tuple(pb.scale))
                for pb in obj.pose.bones}
    bones = {b.name for b in obj.data.bones}
    constraints = sum(len(pb.constraints) for pb in obj.pose.bones)
    clip, src = source()
    result = motion_plant.retarget_planted(src, obj, 'KEEP', plant=True)
    check(label + "_no_bone_added", {b.name for b in obj.data.bones} == bones)
    check(label + "_no_constraint_added", sum(len(pb.constraints) for pb in obj.pose.bones) == constraints)
    from angelo_agent import anim_channels
    keyed = {c.data_path.split('"')[1] for c in anim_channels.channelbag(obj).fcurves if c.data_path.startswith("pose.bones")}
    check(label + "_keys_only_its_own_bones", keyed <= bones, sorted(keyed - bones)[:6])
    per_role, worst, h = planted_slide(obj, clip, src, label)
    from angelo_agent.motion_checks import SLIDE_TOLERANCE
    check(label + "_feet_within_the_jobs_bound", worst <= SLIDE_TOLERANCE * h, {"worst": worst, "bound": SLIDE_TOLERANCE * h})
    state.setdefault("slides", {})[label] = per_role
    state["details"][label + "_notes"] = result["notes"]
    obj.animation_data.action = previous
    for pb in obj.pose.bones:   # Channels the previous action never keys: back to their values from before the job.
        loc, quat, euler, scale = channels[pb.name]
        pb.location, pb.rotation_quaternion, pb.rotation_euler, pb.scale = loc, quat, euler, scale
    worst = same(before_pose, pose(obj, frames))
    check(label + "_previous_action_plays_as_before", worst <= 1e-5, {"worst": worst})


def ik_case():
    from angelo_agent import ik_controls, motion_plant
    clear()
    obj = rig("ik", 1.6, dict(clavicles=True, root=False))
    walk(obj, {r: "ik_" + r for r in ROLES})
    ik_controls.add_ik_controls(obj)
    bones = {b.name for b in obj.data.bones}
    limbs = len(ik_controls.limbs(obj))
    clip, src = source()
    motion_plant.retarget_planted(src, obj, 'KEEP', plant=True)
    check("ik_rig_keeps_its_controls", len(ik_controls.limbs(obj)) == limbs and limbs >= 4, limbs)
    check("ik_rig_nothing_added", {b.name for b in obj.data.bones} == bones)
    # Angelo IK's constraints are known by where and how they were installed, never by name (r13 MUST 1): the rig's
    # own are exempt from the In-between's takeover check; one of the person's named "Angelo IK" isn't.
    from angelo_agent import motion_control_rig
    from angelo_agent.motion_world import takes_over
    own = ik_controls.own_constraints(obj)
    upper = ik_controls.limbs(obj)[0]["upper"]
    before = (len(own), bool(takes_over(obj)), motion_control_rig._own_driven(obj, upper))
    fake = obj.pose.bones[upper].constraints.new('COPY_ROTATION')
    fake.name, fake.influence = ik_controls.IK_NAME, 0.0
    obj.keyframe_insert('pose.bones["%s"].constraints["%s"].influence' % (upper, fake.name), frame=1)
    after = (bool(takes_over(obj)), motion_control_rig._own_driven(obj, upper))
    obj.pose.bones[upper].constraints.remove(fake)
    check("angelo_ik_is_known_by_how_it_was_installed", before == (4 * limbs, False, False) and after == (True, False),
          {"before": before, "after": after})
    per_role, worst, h = planted_slide(obj, clip, src, "ik")
    fk = state.get("slides", {}).get("fk", {})
    check("fk_bake_plants_as_ik_does", fk and set(fk) == set(per_role)
          and all(abs(fk[r] - per_role[r]) <= SAME_PLANT for r in per_role), {"fk": fk, "ik": per_role})


def travelling_contact_case():
    """A moving armature on a turned rig. Both soles must meet their targets in world space."""
    import numpy as np
    from mathutils import Vector
    from angelo_agent import ik_controls, motion_checks, motion_ik_contacts
    from angelo_agent.game_rig import role_map
    from angelo_agent.motion_steps import drain
    clear()
    obj = rig("Orbit", 1.81, dict(clavicles=False, root=True), turn=.79, place=(-2., 3., 0.))
    ik_controls.add_ik_controls(obj)
    roles = role_map(obj)[0]
    hips = obj.pose.bones[roles["Hips"]]
    hips.location = hips.bone.matrix_local.inverted().to_3x3() @ Vector((0., 0., -.08))
    frames = list(range(10, 39))
    for f, dx in ((1, -.03), (10, 0.), (22, .16), (38, 0.), (51, .07)):
        obj.location.x = -2. + dx
        obj.keyframe_insert("location", index=0, frame=f)
    exterior = [1, 6, 10, 38, 44, 51]
    _, original = motion_checks.sample(obj, roles, exterior)
    _, before = motion_checks.sample(obj, roles, frames)
    contacts = {role: np.ones(len(frames), dtype=bool) for role in before}
    drain(motion_ik_contacts.plant_steps(obj, roles, frames, contacts, 30.))
    _, after = motion_checks.sample(obj, roles, frames)
    _, replay = motion_checks.sample(obj, roles, exterior)
    dense = {role: [] for role in after}
    for tick in range(frames[0] * 4, frames[-1] * 4 + 1):
        bpy.context.scene.frame_set(tick // 4, subframe=tick % 4 * .25)
        for role in dense:
            dense[role].append(tuple(obj.matrix_world @ obj.pose.bones[roles[role]].head))

    def slide(feet):
        return max(float(np.linalg.norm(p - p[0], axis=1).max()) for p in feet.values())

    subframe = slide({role: np.asarray(points) for role, points in dense.items()})
    error = max(float(np.abs(original[k] - replay[k]).max()) for k in original)
    check("world_plant_on_travelling_rig",
          slide(before) > .15 and max(slide(after), subframe) < SAME_PLANT and error < 1e-5,
          dict(before=slide(before), after=slide(after), subframe=subframe, exterior=error))
    leg = next(limb for limb in ik_controls.limbs(obj) if limb["end"] == roles["LeftFoot"])
    constraints = obj.pose.bones[leg["upper"]].constraints
    constraints.remove(constraints[ik_controls.FOLLOW_NAME])
    check("incomplete_leg_skips_contact_pass",
          not list(motion_ik_contacts.plant_steps(obj, roles, frames, contacts, 30.)))


def driven_case():
    from angelo_agent import job_motion
    from angelo_agent.job_spec import JobRequestError
    clear()
    obj = rig("driven", 1.6, dict(clavicles=True, root=False))
    helper = bpy.data.objects.new("Helper", None)
    bpy.context.scene.collection.objects.link(helper)
    c = obj.pose.bones["driven_LeftUpperLeg"].constraints.new('COPY_ROTATION')
    c.target = helper
    try:
        job_motion.refuse_driven(obj)
        check("driven_leg_refused", False)
    except JobRequestError as error:
        check("driven_leg_refused", error.code == "UNSUPPORTED" and error.template == job_motion.DRIVEN, str(error))


def rollback_case():
    from angelo_agent import motion_job_safety, retarget
    clear()
    obj = rig("rb", 1.6, dict(clavicles=True, root=False))
    walk(obj, {r: "rb_" + r for r in ROLES})
    previous, slot = obj.animation_data.action, obj.animation_data.action_slot
    fake, bones = previous.use_fake_user, {b.name for b in obj.data.bones}
    constraints = sum(len(pb.constraints) for pb in obj.pose.bones)
    actions = {a.name for a in bpy.data.actions}
    clip, src = source()   # Building it moves the playhead: the pose to compare with is taken after, as the job's.
    actions.add(src.animation_data.action.name)
    values = motion_job_safety.snapshot(obj)
    rollback = motion_job_safety.Rollback(obj)
    previous.use_fake_user = True
    retarget.retarget(src, obj, root_motion='KEEP', limbs='FK', plant_feet=True)   # Partway: controls, new action.
    changed = ({b.name for b in obj.data.bones} != bones, obj.animation_data.action is not previous)
    failed = rollback.undo()
    check("rollback_had_something_to_undo", all(changed), changed)
    now = motion_job_safety.snapshot(obj)
    parts = {"nothing_unrestored": not failed, "action": obj.animation_data.action == previous,
             "slot": obj.animation_data.action_slot == slot, "fake_user": previous.use_fake_user == fake,
             "bones": {b.name for b in obj.data.bones} == bones,
             "constraints": sum(len(pb.constraints) for pb in obj.pose.bones) == constraints,
             "actions": {a.name for a in bpy.data.actions} == actions,
             "pose_values": all(abs(now.get(k, 9e9) - v) < 1e-6 for k, v in values.items())}
    off = [k for k, v in values.items() if abs(now.get(k, 9e9) - v) >= 1e-6][:6]
    check("rollback_puts_everything_back", all(parts.values()),
          {"parts": parts, "unrestored": failed, "values_off": [(k, values[k], now.get(k)) for k in off],
           "actions": sorted({a.name for a in bpy.data.actions} ^ actions)})


def few_frames_case():
    """Poses read from a bake of only the asked times (break-it S14): each time is baked as a key, so it is read
    exactly (``few_frames_whole_times_match``: at whole frames the whole action's bake gives the same; between frames
    the whole bake interpolates, so within ``FEW_FRAMES_BETWEEN_M``), and reading a time never depends on the others
    (``few_frames_each_time_alone``: every time read alone gives the same pose as all eight together)."""
    import time
    import numpy as np
    from angelo_agent import motion_poses
    from angelo_agent.job_motion_between import skeleton
    clear()
    obj = rig("fp", 1.6, dict(clavicles=True, root=False))
    walk(obj, {r: "fp_" + r for r in ROLES})
    soma, scene = skeleton(), bpy.context.scene
    times = [7.2, 8.0, 8.8, 9.6, 30.0, 30.8, 31.6, 32.4]   # An in-between's context and target poses at 24 fps.
    t0 = time.perf_counter()
    few = motion_poses.world_poses(obj, soma, times, scene)
    few_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    with motion_poses._ModelRig(obj, soma, scene) as whole:   # The whole action, as before.
        full = [whole.pose(f) for f in times]
    full_s = time.perf_counter() - t0

    def gap(i, rotations, positions):
        return max(float(np.abs(few[0][i] - rotations).max()), float(np.abs(few[1][i] - positions).max()))
    at_whole = max(gap(i, *full[i]) for i, t in enumerate(times) if t == int(t))
    between = max(gap(i, *full[i]) for i, t in enumerate(times) if t != int(t))
    check("few_frames_whole_times_match", at_whole <= 1e-5 and between <= FEW_FRAMES_BETWEEN_M,
          {"whole_worst": at_whole, "between_worst": between, "few_s": round(few_s, 3), "full_bake_s": round(full_s, 3)})
    alone = 0.0
    for i, t in enumerate(times):
        rotations, positions = motion_poses.world_poses(obj, soma, [t], scene)
        alone = max(alone, gap(i, rotations[0], positions[0]))
    check("few_frames_each_time_alone", alone <= 1e-5, {"worst": alone})


def no_feet_case():
    from angelo_agent import motion_plant
    from angelo_agent.rig_edit import edit_bones
    clear()
    obj = rig("nofeet", 1.6, dict(clavicles=True, root=False))
    walk(obj, {r: "nofeet_" + r for r in ROLES})
    with edit_bones(obj) as edit:
        for side in ("Left", "Right"):
            for part in ("Toes", "Foot"):
                name = "nofeet_%s%s" % (side, part)
                if name in edit:
                    edit.remove(edit[name])
    bones = {b.name for b in obj.data.bones}
    clip, src = source()
    motion_plant.retarget_planted(src, obj, 'KEEP', plant=True)
    check("no_feet_nothing_added", {b.name for b in obj.data.bones} == bones)


def seam_case():
    """An in-between's merge keeps the curve's playback outside the gap exactly (motion_seam; 2.2.0 v6 review r5
    MUST 4): auto-clamped keys either side, a gap whose ends are keys and one whose ends aren't, new keys inside; the
    outside sampled densely before and after. A curve with an active modifier is refused."""
    from angelo_agent import anim_channels, motion_seam
    action = bpy.data.actions.new("SeamCase")
    holder = bpy.data.objects.new("SeamHolder", None)
    bpy.context.scene.collection.objects.link(holder)
    holder.animation_data_create().action = action
    worst = {}
    for label, (first, last) in (("on_keys", (20, 40)), ("between_keys", (23, 37))):
        holder.location = (0.0, 0.0, 0.0)
        for frame, value in ((1, 0.0), (10, 2.0), (20, 1.0), (30, -1.5), (40, 0.5), (50, 3.0), (60, 0.0)):
            holder.location.x = value
            holder.keyframe_insert("location", index=0, frame=frame)
        curve = next(c for c in anim_channels.channelbag(holder).fcurves if c.array_index == 0)
        outside = [f / 8.0 for f in range(8, 480) if not first * 8 < f < last * 8]
        before = [curve.evaluate(f) for f in outside]
        exterior = motion_seam.Exterior(curve, first, last)
        for frame in (first, last):
            curve.keyframe_points.insert(frame, curve.evaluate(frame), options={'FAST'})
        for point in reversed([k for k in curve.keyframe_points if first < k.co.x < last]):
            curve.keyframe_points.remove(point, fast=True)
        for frame in range(first + 2, last - 1, 3):   # The fill's own keys.
            curve.keyframe_points.insert(frame, 5.0 * ((frame % 2) - 0.5), options={'FAST'})
        curve.update()
        exterior.restore()
        exterior.check()
        worst[label] = max(abs(curve.evaluate(f) - v) for f, v in zip(outside, before))
        anim_channels.channelbag(holder).fcurves.remove(curve)
    check("merge_keeps_the_outside_exactly", all(v < 1e-5 for v in worst.values()), worst)
    holder.keyframe_insert("location", index=1, frame=1)
    curve = next(c for c in anim_channels.channelbag(holder).fcurves if c.array_index == 1)
    curve.modifiers.new('NOISE')
    try:
        motion_seam.refuse_modifiers(curve)
        refused = False
    except ValueError:
        refused = True
    check("a_curve_with_a_modifier_is_refused", refused, None)


def consecutive_gap_case():
    """A subsequent fill must not recalculate the outer tangent of an older, distant join."""
    from angelo_agent import anim_channels, motion_seam
    holder = bpy.data.objects.new("RepeatedGap", None)
    bpy.context.scene.collection.objects.link(holder)
    for t, v in ((-17, .1), (4, .6), (25, -.2), (38, -.8), (57, .3), (78, .1), (95, -.6)):
        holder.location.x = v
        holder.keyframe_insert("location", index=0, frame=t)
    curve = anim_channels.channelbag(holder).fcurves[0]
    errors = []
    for a, b in ((4, 25), (57, 78), (38, 57), (4, 25)):
        outside = [i / 4 for i in range(-80, 400) if not a < i / 4 < b]
        before = [curve.evaluate(f) for f in outside]
        guard = motion_seam.Exterior(curve, a, b)
        for t in range(a + 1, b):
            curve.keyframe_points.insert(t, 1.0 - (t - a) * .09, options={'FAST'})
        curve.update()
        guard.restore()
        guard.check()
        curve.update()
        errors.append(max(abs(curve.evaluate(f) - y) for f, y in zip(outside, before)))
    check("successive_fills_keep_distant_gaps", max(errors) < 1e-5, errors)


def seam_extrapolation_case():
    """Beyond the curve's ends it plays by its extrapolation, and the merge keeps it (r6 MUST 1, r7 MUST 1): the r6
    case (Linear keys (20, 0) and (50, 3), Linear extrapolation, the gap [20, 50] filled with a motion that holds near
    its start), a Bezier curve whose gap starts before its first key, Constant extrapolation, the r7 case (a Linear
    last key kept outside the gap [20, 47], whose slope came from the key the gap replaces) and, held out, the r6
    case at frame 1001; sampled 100 frames beyond each end and everywhere outside the gap."""
    from angelo_agent import anim_channels, motion_seam
    holder = bpy.data.objects.new("ExtrapolationHolder", None)
    bpy.context.scene.collection.objects.link(holder)
    holder.animation_data_create().action = bpy.data.actions.new("ExtrapolationCase")
    worst = {}
    def retained_end(curve):   # r7 MUST 1: the last key, outside the gap, is Linear: its slope is its neighbour's.
        a, b = sorted(curve.keyframe_points, key=lambda k: k.co.x)
        a.interpolation, b.interpolation = 'BEZIER', 'LINEAR'
        a.handle_right_type = b.handle_left_type = 'FREE'
        a.handle_right, b.handle_left = (32.0, 0.0), (44.0, 3.0)

    cases = (("linear_both_open", 'LINEAR', 'LINEAR', ((20, 0.0), (50, 3.0)), (20, 50), None),
             ("bezier_open_before_first_key", 'BEZIER', 'LINEAR', ((20, 0.0), (35, 1.0), (50, 3.0), (70, 2.0)),
              (15, 50), None),
             ("constant_extrapolation", 'LINEAR', 'CONSTANT', ((20, 0.0), (50, 3.0)), (20, 50), None),
             ("retained_linear_last_key", 'BEZIER', 'LINEAR', ((20, 0.0), (56, 3.0)), (20, 47), retained_end),
             ("late_timeline", 'LINEAR', 'LINEAR', ((1001, 0.0), (1031, 3.0)), (1001, 1031), None))   # Held out.
    for label, interpolation, extrapolation, keys, (first, last), setup in cases:
        for frame, value in keys:
            holder.location.y = value
            holder.keyframe_insert("location", index=1, frame=frame)
        curve = next(c for c in anim_channels.channelbag(holder).fcurves if c.array_index == 1)
        for key in curve.keyframe_points:
            key.interpolation = interpolation
        curve.extrapolation = extrapolation
        if setup is not None:
            setup(curve)
        curve.update()
        low, high = min(first, keys[0][0]), max(last, keys[-1][0])   # The curve's ends: extrapolation beyond.
        outside = [low - f / 4.0 for f in range(1, 400)] + [high + f / 4.0 for f in range(1, 400)] + \
                  [f / 4.0 for f in range(int(low * 4), int(high * 4) + 1) if not first < f / 4.0 < last]
        before = [curve.evaluate(f) for f in outside]
        exterior = motion_seam.Exterior(curve, first, last)
        for frame in (first, last):
            curve.keyframe_points.insert(frame, curve.evaluate(frame), options={'FAST'})
        for point in reversed([k for k in curve.keyframe_points if first < k.co.x < last]):
            curve.keyframe_points.remove(point, fast=True)
        start, end = curve.evaluate(first), curve.evaluate(last)
        for frame in range(first + 1, last):   # Holds through the start, then rises to the end's value.
            value = start if frame < first + 2 else start + (end - start) * (frame - first) / (last - first)
            curve.keyframe_points.insert(frame, value, options={'FAST'})
        curve.update()
        exterior.restore()
        try:
            exterior.check()
            refused = None
        except ValueError as error:
            refused = str(error)
        worst[label] = {"refused": refused,
                        "worst": max(abs(curve.evaluate(f) - v) for f, v in zip(outside, before))}
        anim_channels.channelbag(holder).fcurves.remove(curve)
    check("merge_keeps_the_extrapolation_outside_open_ends",
          all(v["refused"] is None and v["worst"] < 1e-4 for v in worst.values()), worst)
    # r8 MUST 1: a steep far tail never widens what the seam may change. An eased segment the gap splits changes
    # (frame 15: 0.035 -> 0.045) while the tail reaches 2000 at frame 160: refused, as each sample is judged alone.
    for frame, value in ((10, 0.0), (30, 0.08), (50, 0.0), (60, 0.0)):
        holder.location.z = value
        holder.keyframe_insert("location", index=2, frame=frame)
    curve = next(c for c in anim_channels.channelbag(holder).fcurves if c.array_index == 2)
    curve.extrapolation = 'LINEAR'   # First: changing it recalculates the curve, so keys are read after.
    keys = sorted(curve.keyframe_points, key=lambda k: k.co.x)
    keys[0].interpolation, keys[0].easing = 'QUAD', 'EASE_OUT'
    keys[-1].handle_right_type = 'FREE'
    keys[-1].handle_right = (61.0, 20.0)
    exterior = motion_seam.Exterior(curve, 20, 50)
    for frame in (20, 50):
        curve.keyframe_points.insert(frame, curve.evaluate(frame), options={'FAST'})
    for point in reversed([k for k in curve.keyframe_points if 20 < k.co.x < 50]):
        curve.keyframe_points.remove(point, fast=True)
    curve.update()
    exterior.restore()
    try:
        exterior.check()
        caught = False
    except ValueError:
        caught = True
    check("a_far_tail_never_hides_a_seam_change", caught, None)


def admission_refusals_case():
    """Refused before anything runs, each naming the cause and the way forward (r5 MUST 7, 8, the coordinator's
    ruling): a scene whose Time Stretching plays frames at another time; an In-between on an action with a curve that
    has a modifier or baked samples. A plain keyed action passes."""
    from angelo_agent import anim_channels, job_motion, job_motion_between
    scene = bpy.context.scene
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200
    try:
        job_motion.refuse_stretched_time(scene)
        stretched = None
    except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
        stretched = getattr(error, "template", None)
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 100
    job_motion.refuse_stretched_time(scene)   # Equal: passes.
    check("time_stretching_is_refused_with_its_way_forward", stretched == job_motion.TIME_STRETCHED, stretched)
    clear()
    obj = rig("cf", 1.6, dict(clavicles=True, root=False))
    walk(obj, {r: "cf_" + r for r in ROLES})
    outcomes = {}
    job_motion_between._refuse_curve_forms(obj, obj.name)   # Plain keys: passes.
    curve = anim_channels.channelbag(obj).fcurves[0]
    for label, change, undo in (("modifier", lambda: curve.modifiers.new('NOISE'),
                                 lambda m: curve.modifiers.remove(m)),
                                ("samples", lambda: curve.convert_to_samples(1, 40), None)):
        made = change()
        try:
            job_motion_between._refuse_curve_forms(obj, obj.name)
            outcomes[label] = None
        except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
            outcomes[label] = getattr(error, "template", None)
        if undo is not None:
            undo(made)
    check("in_between_refuses_curves_it_cant_fill", all(v == job_motion_between.CURVE_FORMS
                                                        for v in outcomes.values()), outcomes)


def main():
    try:
        bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 24, 1.0
        fk_case("fk", 1.6, dict(clavicles=True, root=False))
        ik_case()
        travelling_contact_case()
        driven_case()
        no_feet_case()
        rollback_case()
        few_frames_case()
        seam_case()
        consecutive_gap_case()
        seam_extrapolation_case()
        admission_refusals_case()
        import math
        fk_case("tall", 1.9, dict(clavicles=False, root=True), turn=math.pi / 2, place=(-2.0, 3.0))   # Held out.
        state["success"] = len(state["checks"]) >= 20 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_PLANT", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
