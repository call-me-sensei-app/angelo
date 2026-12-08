# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job's in-between in the running app with the real model (doc/angelo/ai_motion.rst, "In-between").

Real default startup, the real job manager and admission, Angelo's private runtime and MotionBricks on the CPU through
Angelo's own worker (``motion_worker/motionbricks_worker.py``): nothing is a stand-in. Needs ``ANGELO_MOTION_DIR`` with
the motionbricks pack and runtime installed (motion_install), so it runs on machines that have them, never in the
default suite run.

Two unlike characters, each walking (a real walk, ``motion_clip_fixtures.real_walk``, retargeted onto it the way
generated motion is): a 1.4 m rig with clavicles and no root, and a 1.9 m rig with a root bone, turned a quarter turn
and away from the origin. For each, ``between`` [31, 55] (one second at 24 fps) replaces the walk's keys strictly
inside the gap with generated motion and nothing else: the job is done; the new action is active and the walk is kept
with a fake user and named in the receipt; every joint lands where the walk had it at frames 31 and 55
(``checks.ends``); the pose at frames outside the gap is unchanged; the gap's keys changed; the receipt's foot check
passes, its ground check too (or, where the character's own walk sinks there, the in-between sinks no deeper) and
every number is finite; the worker's own time is recorded. A two-second gap is refused before anything runs, and
changes nothing.

Then control rigs (generated Rigify rigs, Rigify's Human and, held out, its Basic Human, and a hand-built rig that
isn't Rigify, qa_control_rig, its own IK/FK switch keyed to change outside the gap; each walk put on its own controls
by the MOTION job's apply): each filled
through its controls with every check above (a job is done only when the merged action, played through the rig's own
solve, stays within what its two ends allow at every frame of the gap: doc/angelo/ai_motion.rst, "In-between on a
control rig"), and its receipt carries that measure (``control``: inside, ends, worst). The animator's own heel roll,
keyed differently at the two poses, keeps playing through the fill, and both knees never bend backward past
10 degrees (a flip through the limb) at any frame of the gap (measured on the body bones, apart from the job's own
measure). Then its IK/FK switch keyed to change inside the gap: refused as such (``SWITCHES``), its action, slot and
every key as they were.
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

import bpy
from mathutils import Matrix

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from motion_clip_fixtures import real_walk  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-between-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-between.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measured": {}, "trials": []}
checks = state["checks"]
started = time.monotonic()
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
GAP = (31, 55)               # One second at 24 fps, inside the walk's keys (frames 1 to 84).
OUTSIDE = (20, 31, 55, 70)   # Frames compared before and after (the gap's own ends included).
# (name, height, layout, placement, planted): an FK rig whose walk was retargeted as is, and a rig whose walk was
# retargeted with its feet planted (retargeting gives it IK controls, so its in-between runs the IK path).
RIGS = (("Hero", 1.4, dict(clavicles=True, root=False), Matrix.Translation((2.0, 1.0, 0.0)), False),
        ("Tall", 1.9, dict(clavicles=False, root=True),
         Matrix.Translation((-3.0, 4.0, 0.0)) @ Matrix.Rotation(math.pi / 2, 4, 'Z'), True),
        ("RigifyHero", None, "human", Matrix.Translation((0.0, -4.0, 0.0)), None),   # A control rig (build_rigify),
        ("RigifyBasic", None, "basic", Matrix.Translation((4.0, -4.0, 0.0)), None),   # and a held-out one,
        ("CustomIK", None, "custom", Matrix.Translation((-4.0, -4.0, 0.0)), None))   # and one that isn't Rigify.
SINK_ALLOWANCE = 0.01   # Meters: an in-between may sink no more than the character's own walk there, plus this.


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    for working in ("before", "keys_before", "snapshot", "heel_before", "current_rig"):   # Working values, not report.
        state.pop(working, None)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_BETWEEN", json.dumps({"success": state["success"], "phase": state["phase"],
                                              "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def names(prefix):
    return {role: prefix + "_" + role for role in ROLES}


def build(prefix, height, layout, place, planted):
    from angelo_agent import motion_clip, retarget
    rig = humanoid(prefix, names(prefix), height, 40, **layout)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.matrix_world = place
    scene = bpy.context.scene
    collection = bpy.data.collections.new("Base walk")
    scene.collection.children.link(collection)
    source = motion_clip.build_source(motion_clip.from_data(*real_walk()), "BaseWalk", collection, scene,
                                      start_frame=1)
    action = retarget.retarget(source, rig, root_motion='KEEP', limbs='FK', plant_feet=planted)["action"]
    old = source.animation_data.action
    data = source.data
    bpy.data.objects.remove(source)
    bpy.data.armatures.remove(data)
    bpy.data.actions.remove(old)
    bpy.data.collections.remove(collection)
    action.name = prefix + "Walk"
    scene.frame_set(1)
    return rig


def build_rigify(prefix, place, kind):
    """A generated Rigify rig (``kind``: Rigify's Human metarig, or its Basic Human, a held-out layout) walking on its
    own controls: the real walk put there by the MOTION job's apply (motion_job_harness), as a person would have made
    it with Motion from Words."""
    import motion_job_harness as harness
    from angelo_agent import motion_clip
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        rig, _ = harness.generate_rigify(kind)
        bpy.ops.object.mode_set(mode='OBJECT')
    rig.name, rig.matrix_world = prefix, place
    bpy.context.scene.frame_set(1)
    runner = harness.rig_stage(rig)
    receipt, error, _ = harness.apply(runner, motion_clip.from_data(*real_walk()))
    assert error is None and runner.plan is not None, "the walk didn't go on the control rig: %s" % error
    rig.animation_data.action.name = prefix + "Walk"
    heel = rig.pose.bones["foot_heel_ik.L"]   # The animator's own heel roll, keyed differently at the two poses.
    for frame, angle in ((GAP[0], 0.0), (GAP[1], 0.35)):
        turn = Matrix.Rotation(angle, 4, 'X')
        if heel.rotation_mode == 'QUATERNION':
            heel.rotation_quaternion = turn.to_quaternion()
            heel.keyframe_insert("rotation_quaternion", frame=frame)
        else:
            heel.rotation_euler = turn.to_euler(heel.rotation_mode)
            heel.keyframe_insert("rotation_euler", frame=frame)
    bpy.context.scene.frame_set(1)
    return rig


def build_custom(prefix, place):
    """A hand-built control rig that is not Rigify (qa_control_rig: deforming bones copying their controls, IK legs
    without poles, its own IK/FK switch), walking on its controls (the MOTION job's apply), its switch keyed IK at
    frame 1 and FK from frame 70 (Constant): it changes, but only outside the gap, so the In-between fills."""
    import motion_job_harness as harness
    from angelo_agent import motion_clip
    from qa_control_rig import custom_ik_rig
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        rig = custom_ik_rig(prefix)
        bpy.ops.object.mode_set(mode='OBJECT')
    rig.matrix_world = place
    bpy.context.scene.frame_set(1)
    runner = harness.rig_stage(rig)
    receipt, error, _ = harness.apply(runner, motion_clip.from_data(*real_walk()))
    assert error is None and runner.plan is not None, "the walk didn't go on the custom rig: %s" % error
    rig.animation_data.action.name = prefix + "Walk"
    props = rig.pose.bones["props"]
    for frame, value in ((1, 0.0), (70, 1.0)):
        props["ik_fk"] = value
        props.keyframe_insert('["ik_fk"]', frame=frame)
    from angelo_agent import anim_channels
    for curve in anim_channels.channelbag(rig).fcurves:
        if curve.data_path == 'pose.bones["props"]["ik_fk"]':
            for point in curve.keyframe_points:
                point.interpolation = 'CONSTANT'
    bpy.context.scene.frame_set(1)
    return rig


KNEE_BACK_DEG = 10.0   # Genu recurvatum: a knee bent backward past this is abnormal (a straight one may pass 0 a bit).
SEAMED_REF = {}        # {rig name: (height, roles, desired)}: captured from matches_steps for independent knee check.


def catch_seamed():
    """Record each control rig's seamed reference pose from ``matches_steps`` so published knees are checked against
    it independently of the job's own measure (allowing the rig's measured stretch)."""
    from angelo_agent import motion_control_transfer as transfer
    if getattr(transfer.matches_steps, "_angelo_live_wrapped", False):
        return
    real = transfer.matches_steps

    def wrapped(plan, desired, frames, baked):
        current = state.get("current_rig")
        if current:
            SEAMED_REF[current] = (plan.height, dict(plan.roles), desired)
        return (yield from real(plan, desired, frames, baked))
    wrapped._angelo_live_wrapped = True
    transfer.matches_steps = wrapped


def knees_forward(rig):
    """Per frame of the gap, each knee's bend in degrees, forward positive (the shin's turn from the thigh's line,
    signed by whether the knee sits in front of its hip-to-ankle line; body bones as the motion jobs map them, armature
    space; the rigs face -Y). Gross-flip check (``KNEE_BACK_DEG``); accuracy against the seamed reference is measured
    alongside by ``knees_vs_reference``."""
    import math
    from angelo_agent.game_rig import role_map
    roles = role_map(rig)[0]
    scene, keep, out = bpy.context.scene, bpy.context.scene.frame_current, {}
    for frame in range(GAP[0], GAP[1] + 1):
        scene.frame_set(frame)
        bones = rig.pose.bones
        for side in ("Left", "Right"):
            hip, knee, ankle = (bones[roles[side + part]].head for part in ("UpperLeg", "LowerLeg", "Foot"))
            thigh, shin = (knee - hip).normalized(), (ankle - knee).normalized()
            axis = (ankle - hip).normalized()
            off = (knee - hip) - axis * (knee - hip).dot(axis)
            bend = math.degrees(thigh.angle(shin)) if thigh.length and shin.length else 0.0
            out.setdefault(side, []).append(round(bend if -off.y >= 0.0 else -bend, 2))
    scene.frame_set(keep)
    return out


def knees_vs_reference(rig, ref_entry):
    """Independent signed comparison of the published knees against the seamed reference, allowing the rig's measured
    stretch: signed plane angle about each limb's own axis when both offsets clear 1% of height, else positional
    fallback (full opposite-side displacement, or lateral distance off the reference ray on the same side), plus limb
    root offset."""
    height, roles, desired = ref_entry
    straight = 0.01 * height
    scene, keep = bpy.context.scene, bpy.context.scene.frame_current
    worst_plane = worst_fb = worst_root = 0.0
    signed_planes = {"Left": [], "Right": []}
    for frame in range(GAP[0], GAP[1] + 1):
        scene.frame_set(frame)
        bones = rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones
        want = desired[frame]
        for side in ("Left", "Right"):
            upper, lower, end = (roles[side + part] for part in ("UpperLeg", "LowerLeg", "Foot"))
            gr, gm, gt = (bones[n].matrix.translation for n in (upper, lower, end))
            wr, wm, wt = (want[n].translation for n in (upper, lower, end))
            worst_root = max(worst_root, (gr - wr).length)
            g_line, w_line = gt - gr, wt - wr
            if g_line.length < 1e-9 or w_line.length < 1e-9:
                worst_fb = max(worst_fb, (gm - wm).length)
                continue
            ga, wa = g_line.normalized(), w_line.normalized()
            u = (gm - gr) - ga * (gm - gr).dot(ga)
            v = wa.rotation_difference(ga) @ ((wm - wr) - wa * (wm - wr).dot(wa))
            if u.length >= straight and v.length >= straight:
                signed = math.degrees(math.atan2(ga.dot(v.cross(u)), v.dot(u)))
                signed_planes[side].append(round(signed, 2))
                worst_plane = max(worst_plane, abs(signed))
            elif u.dot(v) <= 0.0:
                worst_fb = max(worst_fb, (u - v).length)
            else:
                vh, uh = v.normalized(), u.normalized()
                worst_fb = max(worst_fb, (u - vh * u.dot(vh)).length, (v - uh * v.dot(uh)).length)
    scene.frame_set(keep)
    return {"worst_plane_deg": round(worst_plane, 3), "worst_fallback_m": round(worst_fb, 5),
            "worst_root_m": round(worst_root, 5), "signed_range_deg": {
                s: (min(vals) if vals else 0.0, max(vals) if vals else 0.0) for s, vals in signed_planes.items()}}


def heel_roll_angles(rig):
    """Published local X rotation (radians) of Rigify's ``foot_heel_ik.L`` at gap start, midpoint, and end, or None."""
    if "foot_heel_ik.L" not in rig.pose.bones:
        return None
    scene, keep = bpy.context.scene, bpy.context.scene.frame_current
    samples = (GAP[0], (GAP[0] + GAP[1]) // 2, GAP[1])
    out = []
    for frame in samples:
        scene.frame_set(frame)
        pb = rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["foot_heel_ik.L"]
        out.append(round(pb.matrix_basis.to_euler('XYZ').x, 5))
    scene.frame_set(keep)
    return out


def positions(rig, frames):
    scene, keep = bpy.context.scene, bpy.context.scene.frame_current
    out = {}
    for frame in frames:
        scene.frame_set(frame)
        out[frame] = [tuple(rig.matrix_world @ b.head) for b in rig.pose.bones]
    scene.frame_set(keep)
    return out


def largest_move(before, after):
    return max(math.dist(a, b) for frame in before for a, b in zip(before[frame], after[frame]))


def snapshot(rig):
    """The rig's animation exactly: its action (by identity), slot, fake user, every curve's every key and handle."""
    from angelo_agent import anim_channels
    ad = rig.animation_data
    action = ad.action if ad is not None else None
    bag = anim_channels.channelbag(rig)
    return (action.as_pointer() if action else None, action.name if action else None,
            ad.action_slot.identifier if ad is not None and ad.action_slot else None,
            action.use_fake_user if action else None,
            sorted(("%s[%d]" % (c.data_path, c.array_index), tuple((tuple(k.co), tuple(k.handle_left),
                                                                    tuple(k.handle_right), k.interpolation)
                                                                   for k in c.keyframe_points))
                   for c in (bag.fcurves if bag is not None else ())))


def keys_inside(rig):
    from angelo_agent import anim_channels
    bag = anim_channels.channelbag(rig)
    return {"%s[%d]" % (c.data_path, c.array_index): [tuple(k.co) for k in c.keyframe_points
                                                      if GAP[0] < k.co[0] < GAP[1]] for c in bag.fcurves}


def ground(rig):
    """The character's own ground measure over the gap (what its walk does there), the receipt's way."""
    from angelo_agent import motion_checks
    from angelo_agent.game_rig import role_map
    frames = list(range(GAP[0], GAP[1] + 1))
    roles, _, _ = role_map(rig)
    hips, feet = motion_checks.sample(rig, roles, frames)
    floor, height = motion_checks.rest_floor_and_height(rig)
    clearance = motion_checks.rest_clearance(rig, roles, floor)
    scene = bpy.context.scene
    return motion_checks.measure(feet, {}, hips, height, floor, scene.render.fps / scene.render.fps_base,
                                 clearance=clearance)["ground"]


def submit(arguments):
    from angelo_agent import job_host, job_spec, job_ui, ui
    request = job_spec.validate_job("angelo_job_start", dict(arguments))
    controller = ui.get_controller()
    window = bpy.context.window_manager.windows[0]
    request, runner = job_host._admit(controller, window, arguments, person=True)
    return job_ui.manager().submit(controller.state["id"], "", request, runner)


def capture(rig, frame, name):
    scene = bpy.context.scene
    keep = scene.frame_current
    scene.frame_set(frame)
    window = bpy.context.window_manager.windows[0]
    area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    if area is not None:
        region = next(r for r in area.regions if r.type == 'WINDOW')
        for obj in scene.objects:
            obj.select_set(obj == rig)
        bpy.context.view_layer.objects.active = rig
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.view3d.view_selected()
    path = OUT / ("motion-between-%s.png" % name)
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    scene.frame_set(keep)
    return path.name


def tick():
    from angelo_agent import job_ui, motion_checks
    from angelo_agent.job_store import TERMINAL
    from angelo_agent.scene_queries import object_handle
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 600 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .2
            catch_seamed()
            bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 24, 1.0
            for rig in RIGS:
                if rig[2] == "custom":
                    build_custom(rig[0], rig[3])
                elif rig[1] is None:
                    build_rigify(rig[0], rig[3], rig[2])
                else:
                    build(*rig)
            state["phase"] = "submit"
            return .2
        if phase == "submit":
            prefix = RIGS[len(state["trials"])][0]
            rig = bpy.data.objects[prefix]
            state["current_rig"] = prefix
            state["before"] = positions(rig, OUTSIDE)
            state["keys_before"] = keys_inside(rig)
            state["snapshot"] = snapshot(rig)
            state["walk_ground"] = ground(rig)
            state["heel_before"] = heel_roll_angles(rig)
            state["t0"] = time.monotonic()
            state["job"] = submit({"kind": "MOTION", "target": object_handle(rig), "between": list(GAP)})["id"]
            state["phase"] = "running"
            return .2
        if phase == "running":
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            prefix = RIGS[len(state["trials"])][0]
            rig = bpy.data.objects[prefix]
            receipt = record.get("receipt") or {}
            got = receipt.get("checks") or {}
            action = rig.animation_data.action if rig.animation_data else None
            walk_action = bpy.data.actions.get(prefix + "Walk")
            after = positions(rig, OUTSIDE)
            keys_after = keys_inside(rig)
            before_keys = state["keys_before"]
            changed = [c for c in before_keys if keys_after.get(c) and keys_after[c] != before_keys[c]]
            trial = {"rig": prefix, "status": record["status"], "reason": record.get("reason"),
                     "wall_s": round(time.monotonic() - state["t0"], 2), "timing": receipt.get("timing"),
                     "ends": got.get("ends"), "foot_slide": got.get("foot_slide"), "ground": got.get("ground"),
                     "notes": receipt.get("notes"), "walk_ground": state["walk_ground"],
                     "outside_moved_m": round(largest_move({f: state["before"][f] for f in (20, 70)},
                                                           {f: after[f] for f in (20, 70)}), 6),
                     "ends_moved_m": round(largest_move({f: state["before"][f] for f in GAP},
                                                        {f: after[f] for f in GAP}), 4),
                     "channels_changed": len(changed),
                     "action_new": bool(action) and action.name == receipt.get("action") and action != walk_action,
                     "walk_kept": bool(walk_action and walk_action.use_fake_user) and any(
                         prefix + "Walk" in n for n in receipt.get("notes", [])),
                     "finite": bool(got) and motion_checks.finite(got), "refusal": receipt.get("refusal"),
                     "control": RIGS[len(state["trials"])][1] is None, "solve": receipt.get("control"),
                     "untouched": snapshot(rig) == state["snapshot"]}
            if record["status"] == "done":
                trial["capture"] = capture(rig, (GAP[0] + GAP[1]) // 2, prefix.lower())
                if trial["control"]:
                    trial["knees"] = knees_forward(rig)
                    if prefix in SEAMED_REF:
                        trial["knee_vs_ref"] = knees_vs_reference(rig, SEAMED_REF[prefix])
                    if state.get("heel_before") is not None:
                        trial["heel_roll"] = {"before": state["heel_before"], "after": heel_roll_angles(rig)}
            state["trials"].append(trial)
            if len(state["trials"]) < len(RIGS):
                state["phase"] = "submit"
                return .2
            controlled = [t for t in state["trials"] if t["control"]]   # The control rig: filled through its solve.
            checks["a_control_rig_fills_through_its_own_solve"] = bool(controlled) and all(
                t["status"] == "done" and t["solve"] and {"inside", "ends", "worst"} <= set(t["solve"])
                for t in controlled)
            checks["fk_rigs_carry_no_control_measure"] = all(t["solve"] is None for t in state["trials"]
                                                            if not t["control"])
            # Gross-flip check (10 deg) alongside signed accuracy against the seamed reference (allowing rig stretch).
            checks["control_rig_knees_stay_forward_inside_the_gap"] = all(
                t.get("knees") and all(min(v) > -KNEE_BACK_DEG for v in t["knees"].values()) for t in controlled)
            checks["control_rig_knees_match_seamed_reference"] = all(
                t.get("knee_vs_ref") and t["knee_vs_ref"]["worst_plane_deg"] <= 1.5
                and t["knee_vs_ref"]["worst_fallback_m"] <= 0.012 and t["knee_vs_ref"]["worst_root_m"] <= 0.012
                for t in controlled)
            rigify_trials = [t for t in controlled if "heel_roll" in t]
            checks["control_rig_keeps_authored_heel_roll"] = bool(rigify_trials) and all(
                t["heel_roll"]["after"] is not None
                and max(abs(a - b) for a, b in zip(t["heel_roll"]["before"], t["heel_roll"]["after"])) < 0.005
                and abs((t["heel_roll"]["after"][-1] - t["heel_roll"]["after"][0]) - 0.35) < 0.02
                for t in rigify_trials)
            trials = state["trials"]   # Every rig, the control rig too: filled, every check.
            checks["every_job_done"] = all(t["status"] == "done" for t in trials)
            checks["new_action_active_walk_kept"] = all(t["action_new"] and t["walk_kept"] for t in trials)
            checks["ends_land_on_the_walk"] = all(t["ends"] and t["ends"]["ok"] for t in trials)
            checks["outside_the_gap_unchanged"] = all(t["outside_moved_m"] < 1e-4 for t in trials)
            checks["the_gap_is_filled"] = all(t["channels_changed"] > 0 for t in trials)
            checks["feet_planted"] = all(t["foot_slide"] and t["foot_slide"]["ok"] for t in trials)
            # The receipt's own bound, or, where the character's walk itself sinks there (an FK retarget of a
            # different body), no deeper than the walk: the in-between continues the character's motion.
            checks["on_the_ground"] = all(t["ground"] and (t["ground"]["ok"] or t["ground"]["penetration"] <=
                                                           t["walk_ground"]["penetration"] + SINK_ALLOWANCE)
                                          for t in trials)
            checks["checks_finite"] = all(t["finite"] for t in trials)
            # Too long a gap: refused at admission, nothing changes.
            rig = bpy.data.objects[RIGS[0][0]]
            keep = rig.animation_data.action
            try:
                submit({"kind": "MOTION", "target": object_handle(rig), "between": [1, 49]})
                checks["a_two_second_gap_is_refused"] = False
            except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
                state["measured"]["refusal"] = str(error)
                checks["a_two_second_gap_is_refused"] = "apart" in str(error) and rig.animation_data.action == keep
            # A control rig whose IK/FK switch is keyed to change inside the gap: refused (SWITCHES), and its own
            # action and slot stay exactly as they were (r4 SHOULD).
            rig = bpy.data.objects[RIGS[2][0]]
            switch = rig.pose.bones["thigh_parent.L"]
            for frame, value in ((GAP[0], switch["IK_FK"]), (GAP[1], 1.0 - switch["IK_FK"])):
                switch["IK_FK"] = value
                switch.keyframe_insert('["IK_FK"]', frame=frame)
            bpy.context.scene.frame_set(1)
            state["snapshot"] = snapshot(rig)
            state["job"] = submit({"kind": "MOTION", "target": object_handle(rig), "between": list(GAP)})["id"]
            state["phase"] = "switch"
            return .2
        if phase == "switch":
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            from angelo_agent.job_motion_between import SWITCHES
            rig = bpy.data.objects[RIGS[2][0]]
            refusal = (record.get("receipt") or {}).get("refusal") or {}
            state["measured"]["switch_refusal"] = {"status": record["status"], "refusal": refusal,
                                                   "reason": record.get("reason")}
            checks["a_switch_changing_inside_the_gap_is_refused_untouched"] = (
                record["status"] == "failed" and refusal.get("template") == SWITCHES
                and snapshot(rig) == state["snapshot"])
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
