# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Retargeted feet across foot shapes (retarget ``GROUND_ROLES``, ``STANDING_PITCH``; 2.2.0 break-it S9), in a real
background Blender. A source standing still (every bone at rest) is retargeted onto targets whose feet differ; on a
sampled frame each target foot is measured: its pitch (ankle to the toe joint, degrees below horizontal), its yaw and
its toe joint's height above the rig's floor.

* **Different slopes** (a target foot shallower, then steeper, than the source's): the target keeps its own rest
  slope (pitch within ``PITCH_DEG``) and its toes their rest height (within ``HEIGHT_M``).
* **A high heel** (target foot 65 degrees steep): kept, as above.
* **Toe direction**: a source whose rest toes turn out 15 degrees gives the target's toes that direction (yaw within
  ``PITCH_DEG`` of the source's): the turn's yaw is kept.
* **A source whose rest isn't standing** (its foot points straight down along the shin at rest, a BVH's zero pose)
  and stands with the foot rotated forward: the target foot gets the source's standing pitch (within ``PITCH_DEG``),
  not its rest rotation added on top (toes pointing at the sky).
* **A toe-less target foot whose tail points up**: finite pose, the ankle where it stands at rest.
* **Held out**: a T-pose rig with long, low feet and names of its own, never used to develop the change.

Run through ``run_native_suites.py --include test_blender_retarget_feet``; check ``retarget-feet.json``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-retarget-feet-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
from qa_humanoid import humanoid  # noqa: E402

bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "retarget-feet.json"
PITCH_DEG, HEIGHT_M = 1.5, 0.003
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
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
    for data in (bpy.data.armatures, bpy.data.actions):
        for item in list(data):
            data.remove(item)


def make(prefix, height=1.6, arm_drop=40, foot=None, toe_out=0.0, toeless_up=False):
    """A humanoid whose feet are reshaped: ``foot`` = (ankle height, toe joint forward, toe joint height, toe tip
    forward), in meters at 1.8 m (scaled with the rig); ``toe_out`` turns both feet outward (degrees)."""
    names = {r: prefix + r for r in ROLES}
    obj = humanoid(prefix.rstrip("_"), names, height, arm_drop, clavicles=True, root=False)
    if foot or toe_out or toeless_up:
        s = height / 1.8
        ankle, fwd, toe_z, tip = foot or (0.1, 0.12, 0.02, 0.2)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')
        eb = obj.data.edit_bones
        for side, x in (("Left", 1), ("Right", -1)):
            turn = math.radians(toe_out) * x

            def at(forward, z):
                return Vector((x * 0.1 + math.sin(turn) * forward, -math.cos(turn) * forward, z)) * s
            f, t = eb[names[side + "Foot"]], eb[names[side + "Toes"]]
            f.head = Vector((x * 0.1, 0.0, ankle)) * s
            if toeless_up:
                eb.remove(t)
                f.tail = Vector((x * 0.1, 0.0, ankle + 0.1)) * s
                continue
            f.tail = at(fwd, toe_z)
            t.head, t.tail = at(fwd, toe_z), at(tip, 0.0)
            eb[names[side + "LowerLeg"]].tail = f.head
        bpy.ops.object.mode_set(mode='OBJECT')
    return obj, names


def standing(obj, frames=(1, 2, 3)):
    """An action with every bone at rest, keyed on ``frames``."""
    for frame in frames:
        for pb in obj.pose.bones:
            pb.rotation_mode = 'QUATERNION'
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.location = (0, 0, 0)
            pb.keyframe_insert("rotation_quaternion", frame=frame)
            pb.keyframe_insert("location", frame=frame)


def foot_facts(obj, names, side, frame=None):
    """(pitch below horizontal, yaw, toe joint height above the floor, ankle height) of a foot, posed or at rest."""
    if frame is not None:
        bpy.context.scene.frame_set(frame)
        head = obj.matrix_world @ obj.pose.bones[names[side + "Foot"]].head
        toe_name = names[side + "Toes"]
        end = (obj.matrix_world @ obj.pose.bones[toe_name].head) if toe_name in obj.pose.bones else \
            (obj.matrix_world @ obj.pose.bones[names[side + "Foot"]].tail)
    else:
        bone = obj.data.bones[names[side + "Foot"]]
        head = obj.matrix_world @ bone.head_local
        toe = obj.data.bones.get(names[side + "Toes"])
        end = obj.matrix_world @ (toe.head_local if toe else bone.tail_local)
    d = end - head
    pitch = math.degrees(math.atan2(-d.z, math.hypot(d.x, d.y)))
    yaw = math.degrees(math.atan2(d.x, -d.y))
    return pitch, yaw, end.z, head.z


def retarget_pair(src, tgt):
    from angelo_agent import retarget
    return retarget.retarget(src, tgt, root_motion='KEEP', limbs='FK', plant_feet=False)


def keeps_own_slope(label, foot):
    clear()
    src, s_names = make("S_")
    standing(src)
    tgt, t_names = make("T_", foot=foot)
    retarget_pair(src, tgt)
    worst_pitch = worst_height = 0.0
    for side in ("Left", "Right"):
        rest = foot_facts(tgt, t_names, side)
        posed = foot_facts(tgt, t_names, side, frame=2)
        worst_pitch = max(worst_pitch, abs(posed[0] - rest[0]))
        worst_height = max(worst_height, abs(posed[2] - rest[2]))
    check(label + "_keeps_its_slope", worst_pitch <= PITCH_DEG, {"pitch_off_deg": round(worst_pitch, 3)})
    check(label + "_toes_at_rest_height", worst_height <= HEIGHT_M, {"toe_height_off_m": round(worst_height, 4)})


def toe_direction_follows():
    clear()
    src, s_names = make("S_", toe_out=15.0)
    standing(src)
    tgt, t_names = make("T_", foot=(0.06, 0.14, 0.02, 0.22))
    retarget_pair(src, tgt)
    worst = max(abs(foot_facts(tgt, t_names, side, frame=2)[1] - foot_facts(src, s_names, side, frame=2)[1])
                for side in ("Left", "Right"))
    check("toe_direction_follows_the_source", worst <= PITCH_DEG, {"yaw_off_deg": round(worst, 3)})


def non_standing_source():
    """Source rest foot along the shin (straight down); it stands with the foot rotated to a 34 degree slope."""
    clear()
    src, s_names = make("S_", foot=(0.2, 0.0, 0.02, 0.1))   # Ankle above the toe joint: the foot points down.
    bpy.context.view_layer.objects.active = src
    standing(src)
    want = Vector((0.0, -0.12, -0.08)).normalized()           # The standing direction, 33.7 degrees below horizontal.
    for side in ("Left", "Right"):
        pb = src.pose.bones[s_names[side + "Foot"]]
        rest_dir = (pb.bone.tail_local - pb.bone.head_local).normalized()
        pb.rotation_quaternion = (pb.bone.matrix_local.to_3x3().inverted() @ rest_dir).rotation_difference(
            pb.bone.matrix_local.to_3x3().inverted() @ want)
        for frame in (1, 2, 3):
            pb.keyframe_insert("rotation_quaternion", frame=frame)
    tgt, t_names = make("T_", foot=(0.06, 0.14, 0.02, 0.22))   # A standing target foot of a different slope.
    retarget_pair(src, tgt)
    s_pitch = foot_facts(src, s_names, "Left", frame=2)[0]
    worst = max(abs(foot_facts(tgt, t_names, side, frame=2)[0] - s_pitch) for side in ("Left", "Right"))
    check("non_standing_source_gives_its_standing_pitch", worst <= PITCH_DEG,
          {"source_pitch_deg": round(s_pitch, 2), "pitch_off_deg": round(worst, 3)})


def toeless_up_target():
    clear()
    src, s_names = make("S_")
    standing(src)
    tgt, t_names = make("T_", toeless_up=True)
    retarget_pair(src, tgt)
    ok, worst = True, 0.0
    for side in ("Left", "Right"):
        pitch, yaw, end_z, ankle = foot_facts(tgt, t_names, side, frame=2)
        ok = ok and all(math.isfinite(v) for v in (pitch, yaw, end_z, ankle))
        worst = max(worst, abs(ankle - foot_facts(tgt, t_names, side)[3]))
    check("toeless_up_target_finite_and_standing", ok and worst <= HEIGHT_M, {"ankle_off_m": round(worst, 4)})


def held_out():
    clear()
    src, s_names = make("S_")
    standing(src)
    tgt, t_names = make("mixamorig_", height=1.75, arm_drop=0, foot=(0.08, 0.16, 0.015, 0.26))
    retarget_pair(src, tgt)
    worst_pitch = worst_height = 0.0
    for side in ("Left", "Right"):
        rest, posed = foot_facts(tgt, t_names, side), foot_facts(tgt, t_names, side, frame=2)
        worst_pitch = max(worst_pitch, abs(posed[0] - rest[0]))
        worst_height = max(worst_height, abs(posed[2] - rest[2]))
    check("held_out_keeps_its_slope_and_toes", worst_pitch <= PITCH_DEG and worst_height <= HEIGHT_M,
          {"pitch_off_deg": round(worst_pitch, 3), "toe_height_off_m": round(worst_height, 4)})


def heel_off_and_tilted_planting():
    """MUST-8: Toe planting anchored to the played contact at both hand-offs (toe-first landing -> ankle planted ->
    heel-off) with world-floor projection so an unapplied armature tilt causes zero vertical world-Z drift."""
    from mathutils import Matrix
    from angelo_agent import retarget, retarget_feet
    clear()
    # 1. End-to-end retarget(plant_feet=True) on a full toe-landing -> flat-stance -> heel-off sequence.
    src, s_names = make("S_", height=1.8)
    tgt, t_names = make("T_", height=1.8, foot=(0.10, 0.14, 0.02, 0.22))
    frames = list(range(1, 16))
    bpy.context.view_layer.objects.active = src
    l_foot = src.pose.bones[s_names["LeftFoot"]]
    l_shin = src.pose.bones[s_names["LeftLowerLeg"]]
    l_hips = src.pose.bones[s_names["Hips"]]
    # Move source hips smoothly while pitching the left leg/foot so ankle moves before frame 5 and after frame 10
    # while the left toe joint stays stationary on the floor across all 15 frames.
    for frame in frames:
        for pb in src.pose.bones:
            pb.rotation_mode = 'QUATERNION'
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.location = (0, 0, 0)
        # Frames 1..4: heel drops into stance; frames 5..10: flat stance; frames 11..15: heel lifts off.
        if frame < 5:
            t = (5 - frame) / 4.0
            l_foot.location = (0.0, 0.0, 0.10 * t)
            l_foot.rotation_quaternion = Matrix.Rotation(math.radians(-22.0 * t), 4, 'X').to_quaternion()
        elif frame > 10:
            t = (frame - 10) / 5.0
            l_foot.location = (0.0, -0.05 * t, 0.12 * t)
            l_foot.rotation_quaternion = Matrix.Rotation(math.radians(28.0 * t), 4, 'X').to_quaternion()
        else:
            # Slight smooth roll inside flat stance so frames 5 and 10 differ slightly from the full-run mean.
            t = (frame - 5) / 5.0
            l_hips.location = (0.0, -0.04 * t, 0.0)
        for pb in (l_hips, l_shin, l_foot):
            pb.keyframe_insert("location", frame=frame)
            pb.keyframe_insert("rotation_quaternion", frame=frame)
    # Build direct plant_toes verification on both transitions (toe-landing 1..4 -> ankle 5..10 -> heel-off 11..15)
    # AND on a tilted target armature (25 deg X, -10 deg Y unapplied tilt).
    tgt.rotation_euler = (math.radians(25.0), math.radians(-10.0), 0.0)
    bpy.context.view_layer.update()
    end_name, toe_name = t_names["LeftFoot"], t_names["LeftToes"]
    base = tgt.data.bones[end_name].matrix_local
    offset = base.inverted() @ tgt.data.bones[toe_name].head_local
    t_world = tgt.matrix_world
    t_inv3 = t_world.inverted().to_3x3()
    at = {}
    for frame in frames:
        # Unplanted target ball slides 6 cm before frame 5 and 6 cm after frame 10; ankle-planted frames 5..10 hold
        # distinct played ball spots (0.0 at frame 5, -0.02 at frame 10).
        if frame < 5:
            dy = 0.06 * (5 - frame) / 4.0
        elif frame <= 10:
            dy = -0.02 * (frame - 5) / 5.0
        else:
            dy = -0.02 - 0.06 * (frame - 10) / 5.0
        at[frame] = Matrix.Translation(t_inv3 @ Vector((0.0, dy, 0.0))) @ base
    removed = {f: Vector() for f in frames}
    before_z = {f: (t_world @ (at[f] @ offset)).z for f in frames}
    retarget_feet.plant_toes(at, tgt, end_name, toe_name, removed, t_inv3, [[5, 6, 7, 8, 9, 10]], [frames])
    after = {f: t_world @ (at[f] @ offset) for f in frames}
    landing_snap = (after[5] - after[4]).xy.length
    heel_off_snap = (after[11] - after[10]).xy.length
    landing_slide = max((after[f] - after[5]).xy.length for f in (1, 2, 3, 4))
    heel_off_slide = max((after[f] - after[10]).xy.length for f in (11, 12, 13, 14, 15))
    z_drift = max(abs(after[f].z - before_z[f]) for f in frames)
    check("toe_planting_continuous_at_both_handoffs_and_world_floor_on_tilted_rig",
          landing_snap < 1e-5 and heel_off_snap < 1e-5 and landing_slide < 1e-5 and heel_off_slide < 1e-5
          and z_drift < 1e-5,
          {"landing_snap_m": round(landing_snap, 6), "heel_off_snap_m": round(heel_off_snap, 6),
           "landing_slide_m": round(landing_slide, 6), "heel_off_slide_m": round(heel_off_slide, 6),
           "z_drift_m": round(z_drift, 6)})
    # Full retarget(plant_feet=True) on an untilted target exercising the live retargeting pipeline end-to-end.
    tgt.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    # Keep source left toe world position pinned on the floor across all 15 frames while ankle lifts on 1..4 and 11..15.
    clear()
    src, s_names = make("S_", height=1.8)
    tgt, t_names = make("T_", height=1.8, foot=(0.10, 0.14, 0.02, 0.22))
    s_foot = src.pose.bones[s_names["LeftFoot"]]
    s_toe_local = src.data.bones[s_names["LeftFoot"]].matrix_local.inverted() @ src.data.bones[
        s_names["LeftToes"]].head_local
    rest_toe_w = src.data.bones[s_names["LeftToes"]].head_local.copy()
    for frame in frames:
        for pb in src.pose.bones:
            pb.rotation_mode = 'QUATERNION'
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.location = (0, 0, 0)
        pitch = (-20.0 * (5 - frame) / 4.0) if frame < 5 else (25.0 * (frame - 10) / 5.0) if frame > 10 else 0.0
        rot = Matrix.Rotation(math.radians(pitch), 4, 'X')
        # Pivot around the toe joint so the source toe stays stationary on the floor while the heel lifts.
        foot_base = src.data.bones[s_names["LeftFoot"]].matrix_local
        rotated = Matrix.Translation(rest_toe_w) @ rot @ Matrix.Translation(-rest_toe_w) @ foot_base
        basis = foot_base.inverted() @ rotated
        loc, quat, _ = basis.decompose()
        s_foot.location, s_foot.rotation_quaternion = loc, quat
        s_foot.keyframe_insert("location", frame=frame)
        s_foot.keyframe_insert("rotation_quaternion", frame=frame)
        src.pose.bones[s_names["Hips"]].keyframe_insert("location", frame=frame)
    receipt = retarget.retarget(src, tgt, root_motion='KEEP', limbs='FK', plant_feet=True)
    ball_pos = []
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        ball_pos.append((tgt.matrix_world @ tgt.pose.bones[t_names["LeftToes"]].head).copy())
    step_4_5 = (ball_pos[4] - ball_pos[3]).xy.length
    step_10_11 = (ball_pos[10] - ball_pos[9]).xy.length
    max_step = max((b - a).xy.length for a, b in zip(ball_pos, ball_pos[1:]))
    check("retarget_plant_feet_heel_off_and_toe_landing_smooth",
          receipt["planted"] >= 2 and step_4_5 < 0.008 and step_10_11 < 0.008 and max_step < 0.015,
          {"planted": receipt["planted"], "step_4_5_m": round(step_4_5, 5), "step_10_11_m": round(step_10_11, 5),
           "max_step_m": round(max_step, 5)})


def main():
    try:
        bpy.context.scene.render.fps = 24
        keeps_own_slope("shallower", (0.06, 0.14, 0.02, 0.22))   # 16 degrees, against the source's 34.
        keeps_own_slope("steeper", (0.14, 0.10, 0.02, 0.16))     # 50 degrees.
        keeps_own_slope("high_heel", (0.2, 0.09, 0.01, 0.13))    # 65 degrees.
        toe_direction_follows()
        non_standing_source()
        toeless_up_target()
        held_out()
        heel_off_and_tilted_planting()
        state["success"] = len(state["checks"]) >= 12 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RETARGET_FEET", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
