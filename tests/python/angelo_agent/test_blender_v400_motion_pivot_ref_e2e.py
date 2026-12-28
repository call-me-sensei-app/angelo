# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.0.0 Live Multi-Pivot, Offset-Layer Anti-Pop & Motion Video Ref Deck."""

import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import traceback
from types import SimpleNamespace
import zlib

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
TEST_DIR = Path(__file__).resolve().parent
for _p in (str(TEST_DIR), str(ADDON_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
for _k in [k for k in list(sys.modules) if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_k]

import suite_isolation  # noqa: E402,F401

import bpy  # noqa: E402
from mathutils import Euler, Matrix, Vector  # noqa: E402

import angelo_agent  # noqa: E402
assert str(ADDON_PARENT) in str(Path(angelo_agent.__file__).resolve()), (
    f"Expected worktree angelo_agent under {ADDON_PARENT}, got {angelo_agent.__file__}"
)

from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    anim_channels,
    anim_offset_layer as aol,
    animator_leg_antipop as antipop,
    animator_pivot_apply as papply,
    animator_pivot_core as pcore,
    animator_pivot_session as psess,
    ik_controls,
    write_roots,
)
from angelo_agent.studios.motion_ref_deck import (  # noqa: E402
    deck_doc as dd,
    frame_cache as fcache,
    frame_source as fs,
    ops as mref_ops,
    overlay as deck_ov,
)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _write_test_png(path, width=64, height=64, rgba=(60, 120, 210, 255)):
    def _chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    rows = []
    for y in range(height):
        r = min(255, rgba[0] + (y * 2) % 80)
        g = min(255, rgba[1] + (y * 3) % 80)
        rows.append(b"\x00" + bytes((r, g, rgba[2], rgba[3])) * width)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + _chunk(b"IEND", b"")
    )
    Path(path).write_bytes(data)


def _fresh_scene(frame_start=1, frame_end=20):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = frame_start
    scene.frame_end = frame_end
    scene.frame_set(frame_start)
    return scene


def _build_pivot_rig(scene, *, base_x=5.0):
    arm_data = bpy.data.armatures.new("PivotRig")
    arm = bpy.data.objects.new("PivotRig", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    root = eb.new("Root")
    root.head = (0.0, 0.0, 0.0)
    root.tail = (0.0, 0.0, 0.3)
    foot = eb.new("Foot_IK.L")
    foot.head = (base_x, 0.0, 0.1)
    foot.tail = (base_x, 0.2, 0.1)
    foot.parent = root
    foot.use_connect = False
    conn = eb.new("ConnectedChild")
    conn.head = root.tail
    conn.tail = (0.0, 0.0, 0.6)
    conn.parent = root
    conn.use_connect = True
    bpy.ops.object.mode_set(mode="OBJECT")

    pb = arm.pose.bones["Foot_IK.L"]
    pb.rotation_mode = "QUATERNION"
    for f in (1, 10, 20):
        scene.frame_set(f)
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.keyframe_insert("location", frame=f)
        pb.keyframe_insert("rotation_quaternion", frame=f)
    scene.frame_set(1)
    bpy.context.view_layer.update()
    return arm


def _build_popping_ik_leg_rig(scene):
    arm_data = bpy.data.armatures.new("PopRig")
    arm = bpy.data.objects.new("PopRig", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _b(name, head, tail, parent=None, connect=False):
        b = eb.new(name)
        b.head = head
        b.tail = tail
        if parent is not None:
            b.parent = parent
            b.use_connect = connect
        return b

    pelvis = _b("Hips", (0.0, 0.0, 0.90), (0.0, 0.0, 1.05))
    thigh_l = _b("Thigh.L", (0.12, 0.0, 0.90), (0.12, -0.02, 0.48), pelvis, False)
    shin_l = _b("Shin.L", (0.12, -0.02, 0.48), (0.12, 0.0, 0.08), thigh_l, True)
    _b("Foot.L", (0.12, 0.0, 0.08), (0.12, -0.15, 0.02), shin_l, True)
    thigh_r = _b("Thigh.R", (-0.12, 0.0, 0.90), (-0.12, -0.02, 0.48), pelvis, False)
    shin_r = _b("Shin.R", (-0.12, -0.02, 0.48), (-0.12, 0.0, 0.08), thigh_r, True)
    _b("Foot.R", (-0.12, 0.0, 0.08), (-0.12, -0.15, 0.02), shin_r, True)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Add Angelo IK controls for legs (so we get real 2-bone IK + Shin IK constraint + Foot_IK).
    ik_controls.add_ik_controls(arm, limb="LEGS")
    bpy.context.view_layer.update()

    # Key Hips rising upward around frame 10 so both IK legs hyperextend straight (pop!),
    # while Foot_IK stays planted on the floor.
    pb_hips = arm.pose.bones["Hips"]
    pb_hips.rotation_mode = "XYZ"
    for f, dz in ((1, -0.08), (6, -0.06), (10, 0.14), (14, -0.06), (20, -0.08)):
        scene.frame_set(f)
        pb_hips.location = (0.0, 0.0, dz)
        pb_hips.keyframe_insert("location", frame=f)
    for bname in arm.pose.bones.keys():
        if "IK" in bname and "Foot" in bname:
            pb_ik = arm.pose.bones[bname]
            for f in (1, 10, 20):
                scene.frame_set(f)
                pb_ik.location = (0.0, 0.0, 0.0)
                pb_ik.keyframe_insert("location", frame=f)
    scene.frame_set(1)
    bpy.context.view_layer.update()
    return arm


def test_capability_a_pivots():
    # 1. Off-origin TEMP_PIVOT falloff + helper Action cleanup + CONNECTED_BONE refusal.
    scene = _fresh_scene(1, 20)
    arm = _build_pivot_rig(scene, base_x=5.0)
    actions_before = set(bpy.data.actions)

    # Connected bone refusal.
    refused = False
    try:
        psess.create_pivot_session(scene, arm, bone_name="ConnectedChild", pivot_xyz=(0.0, 0.0, 0.3))
    except Exception as exc:
        refused = "CONNECTED_BONE" in str(exc) or "connected" in str(exc).lower()
    check("pivot_connected_bone_refused", refused, "ConnectedChild must be refused")

    # Off-origin TEMP_PIVOT create & bake with falloff.
    piv_info = pcore.create_temp_pivot(scene, arm, bone_name="Foot_IK.L", pivot_xyz=(5.0, 0.0, 0.0))
    piv_obj = bpy.data.objects[piv_info["pivot_object"]]
    for f in range(5, 13):
        scene.frame_set(f)
        t = (f - 5) / 7.0
        piv_obj.rotation_euler = Euler((0.0, 0.0, math.radians(45.0 * t)), "XYZ")
        piv_obj.keyframe_insert("rotation_euler", frame=f)
    res_tp = pcore.bake_temp_pivot(
        scene, piv_obj, frame_start=5, frame_end=12, falloff_frames=2,
        cleanup=True, view_layer=bpy.context.view_layer,
    )
    check("temp_pivot_off_origin_pos_err", res_tp["max_err_mm"] < 0.1, f"pos_err={res_tp['max_err_mm']}")
    check("temp_pivot_off_origin_rot_err", res_tp["max_rot_err_deg"] < 0.05, f"rot_err={res_tp['max_rot_err_deg']}")
    check("temp_pivot_helper_removed", piv_info["pivot_object"] not in bpy.data.objects)
    # Only target's own action exists — zero leaked helper actions!
    new_actions = [a.name for a in bpy.data.actions if a not in actions_before and a != arm.animation_data.action]
    check("temp_pivot_zero_leaked_actions", len(new_actions) == 0, f"leaked={new_actions}")

    # 2. Live Multi-Pivot session: create -> live rotate P1 -> add P2 -> live rotate P2 -> bake BASE & OFFSET_LAYER + cancel.
    scene = _fresh_scene(1, 20)
    arm = _build_pivot_rig(scene, base_x=2.0)
    sess = psess.create_pivot_session(scene, arm, bone_name="Foot_IK.L", pivot_xyz=(2.0, -0.1, 0.0), frame_start=1, frame_end=20)
    sess_base = bpy.data.objects[sess["session_base"]]
    p1 = bpy.data.objects[sess["pivot_object"]]
    # Rotate P1 live at frame 6 and confirm bone actually moved live in depsgraph!
    scene.frame_set(6)
    p1.rotation_euler = Euler((math.radians(25.0), 0.0, 0.0), "XYZ")
    p1.keyframe_insert("rotation_euler", frame=6)
    bpy.context.view_layer.update()
    live_m = pcore._read_world_matrix(arm, bone_name="Foot_IK.L")
    live_ang_deg = math.degrees(live_m.to_quaternion().angle)
    check("live_session_moves_bone_live", live_ang_deg > 20.0, f"live_ang={live_ang_deg:.2f}")

    # Add second pivot P2 (Toe) and key it at frame 12.
    add_info = psess.add_pivot_to_session(scene, sess_base, pivot_xyz=(2.0, 0.2, 0.0), name="Toe")
    p2 = bpy.data.objects[add_info["pivot_object"]]
    scene.frame_set(12)
    p2.rotation_euler = Euler((math.radians(30.0), 0.0, 0.0), "XYZ")
    p2.keyframe_insert("rotation_euler", frame=12)
    bpy.context.view_layer.update()

    # Bake live session to OFFSET_LAYER.
    bake_res = psess.bake_pivot_session(
        scene, sess_base, frame_start=1, frame_end=20, output_mode="OFFSET_LAYER", layer_name="Multi-Pivot",
        view_layer=bpy.context.view_layer,
    )
    check("live_session_bake_offset_pos", bake_res["max_err_mm"] < 0.1, f"res={bake_res}")
    check("live_session_bake_offset_half", bake_res["half_frame_max_err_mm"] < 0.5, f"half={bake_res['half_frame_max_err_mm']}")
    check("live_session_zero_residue", psess.find_active_pivot_session(scene) is None)
    layer_names = [ly.name for ly in arm.animation_data.action.layers]
    check("live_session_created_offset_layer", "Multi-Pivot" in layer_names, f"layers={layer_names}")

    # Cancel live session restores clean state with zero residue.
    sess2 = psess.create_pivot_session(scene, arm, bone_name="Foot_IK.L", pivot_xyz=(2.0, 0.0, 0.0))
    sess2_base = bpy.data.objects[sess2["session_base"]]
    check("live_session_active_before_cancel", psess.find_active_pivot_session(scene) is not None)
    psess.cancel_pivot_session(scene, sess2_base)
    check("live_session_clean_after_cancel", psess.find_active_pivot_session(scene) is None)

    # 3. Staged MULTI_PIVOT_INSPECT (read-only) & MULTI_PIVOT_APPLY (heel -> toe roll).
    scene = _fresh_scene(1, 20)
    arm = _build_pivot_rig(scene, base_x=1.0)
    insp = papply.inspect_multi_pivot(scene, arm, bone_name="Foot_IK.L")
    sug_names = [s["name"] for s in insp["suggested_pivots"]]
    check("multi_pivot_inspect_ok", "heel" in sug_names and "toe" in sug_names, f"sugs={sug_names}")
    applied = papply.apply_multi_pivot_chain(
        scene, arm,
        pivots=[
            {"name": "Heel", "at": (1.0, -0.1, 0.0), "space": "WORLD",
             "keys": [{"frame": 4, "rotation_deg": (0.0, 0.0, 0.0)},
                      {"frame": 10, "rotation_deg": (20.0, 0.0, 0.0)}]},
            {"name": "Toe", "at": (1.0, 0.2, 0.0), "space": "WORLD",
             "keys": [{"frame": 11, "rotation_deg": (0.0, 0.0, 0.0)},
                      {"frame": 16, "rotation_deg": (35.0, 0.0, 0.0)}]},
        ],
        bone_name="Foot_IK.L", frame_start=1, frame_end=20,
        base_motion="HOLD", falloff_frames=0,
        output_mode="OFFSET_LAYER", layer_name="RollLayer",
        view_layer=bpy.context.view_layer,
    )
    check("multi_pivot_apply_exit_step_warn", "EXIT_STEP" in applied["warnings"], f"warns={applied['warnings']}")
    check("multi_pivot_apply_pos_err", applied["max_err_mm"] < 0.1, f"pos={applied['max_err_mm']}")
    check("multi_pivot_apply_rot_err", applied["max_rot_err_deg"] < 0.05, f"rot={applied['max_rot_err_deg']}")

    # 4. Opus Regression (P0-1 + P1-8): OFFSET_LAYER pivot on a NEVER-KEYED prop!
    scene = _fresh_scene(1, 12)
    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(1.5, -0.5, 0.25))
    prop = bpy.context.active_object
    prop.rotation_mode = "XYZ"
    bpy.context.view_layer.update()
    prop_res = papply.apply_multi_pivot_chain(
        scene, prop,
        pivots=[{
            "name": "Corner", "at": (1.7, -0.5, 0.05), "space": "WORLD",
            "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 10, "rotation_deg": (0.0, 45.0, 0.0)}],
        }],
        frame_start=1, frame_end=12, base_motion="HOLD", falloff_frames=2,
        output_mode="OFFSET_LAYER", layer_name="PropPivot", view_layer=bpy.context.view_layer,
    )
    check("p0_unkeyed_prop_offset_verdict", prop_res["verdict"] == "SOLVED", f"res={prop_res}")
    check("p0_unkeyed_prop_offset_pos_err", prop_res["max_err_mm"] < 0.1, f"pos={prop_res['max_err_mm']}")
    check("p0_unkeyed_prop_offset_rot_err", prop_res["max_rot_err_deg"] < 0.05, f"rot={prop_res['max_rot_err_deg']}")
    check("p0_unkeyed_prop_base_anchors", prop_res["base_anchors_added"] >= 6, f"anchors={prop_res['base_anchors_added']}")

    # 5. Opus Regression (P0-1): OFFSET_LAYER pivot on a bone keyed ONLY on rotation (location unkeyed)!
    scene = _fresh_scene(1, 12)
    arm_ro = _build_pivot_rig(scene, base_x=2.0)
    # Remove location curves from Foot_IK.L so only rotation is keyed and location stays static!
    bag_ro = anim_channels.absolute_channelbag(arm_ro, ensure=False)
    for fc in list(bag_ro.fcurves):
        if fc.data_path.endswith(".location"):
            bag_ro.fcurves.remove(fc)
    pb_ro = arm_ro.pose.bones["Foot_IK.L"]
    pb_ro.location = (0.35, -0.15, 0.25)
    bpy.context.view_layer.update()
    ro_res = papply.apply_multi_pivot_chain(
        scene, arm_ro,
        pivots=[{
            "name": "Heel", "at": (2.35, -0.25, 0.0), "space": "WORLD",
            "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 10, "rotation_deg": (35.0, 0.0, 0.0)}],
        }],
        bone_name="Foot_IK.L", frame_start=1, frame_end=12, base_motion="HOLD", falloff_frames=2,
        output_mode="OFFSET_LAYER", layer_name="RotOnlyPivot", view_layer=bpy.context.view_layer,
    )
    check("p0_rot_only_bone_offset_verdict", ro_res["verdict"] == "SOLVED", f"res={ro_res}")
    check("p0_rot_only_bone_offset_pos_err", ro_res["max_err_mm"] < 0.1, f"pos={ro_res['max_err_mm']}")
    check("p0_rot_only_bone_offset_rot_err", ro_res["max_rot_err_deg"] < 0.05, f"rot={ro_res['max_rot_err_deg']}")

    # 6. Opus Regression (P1-9 + P1-8): 360-degree HOLD tumble in OFFSET_LAYER checked on HALF FRAMES!
    # Both Quaternion bone AND Euler object must stay continuous across 180 deg with zero subframe spin-back.
    scene = _fresh_scene(1, 26)
    arm_t = _build_pivot_rig(scene, base_x=1.0)
    tumble_q = papply.apply_multi_pivot_chain(
        scene, arm_t,
        pivots=[{
            "name": "Spin", "at": (1.0, 0.0, 0.1), "space": "WORLD", "ease": "LINEAR",
            "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 25, "rotation_deg": (0.0, 360.0, 0.0)}],
        }],
        bone_name="Foot_IK.L", frame_start=1, frame_end=25, base_motion="HOLD", falloff_frames=0,
        output_mode="OFFSET_LAYER", layer_name="TumbleQuat", view_layer=bpy.context.view_layer,
    )
    check("p1_9_tumble_quat_verdict", tumble_q["verdict"] == "SOLVED", f"res={tumble_q}")
    check("p1_9_tumble_quat_half_rot", tumble_q["half_frame_max_rot_deg"] < 0.5, f"half_rot={tumble_q['half_frame_max_rot_deg']}")

    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0.0, 0.0, 0.5))
    cube_t = bpy.context.active_object
    cube_t.rotation_mode = "XYZ"
    tumble_e = papply.apply_multi_pivot_chain(
        scene, cube_t,
        pivots=[{
            "name": "SpinE", "at": (0.0, 0.0, 0.5), "space": "WORLD", "ease": "LINEAR",
            "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 25, "rotation_deg": (360.0, 0.0, 0.0)}],
        }],
        frame_start=1, frame_end=25, base_motion="HOLD", falloff_frames=0,
        output_mode="OFFSET_LAYER", layer_name="TumbleEuler", view_layer=bpy.context.view_layer,
    )
    check("p1_9_tumble_euler_verdict", tumble_e["verdict"] == "SOLVED", f"res={tumble_e}")
    check("p1_9_tumble_euler_half_rot", tumble_e["half_frame_max_rot_deg"] < 0.5, f"half_rot={tumble_e['half_frame_max_rot_deg']}")

    # 7. Opus Regression (P1-10, P1-11, P1-12): huge key range refused, keyed relocate refused, HOLD frame preserved!
    refused_budget = False
    try:
        papply.apply_multi_pivot_chain(
            scene, cube_t,
            pivots=[{"name": "Huge", "at": (0.0, 0.0, 0.0), "space": "WORLD",
                     "keys": [{"frame": -10000, "rotation_deg": (0.0, 0.0, 0.0)},
                              {"frame": 100000, "rotation_deg": (0.0, 0.0, 90.0)}]}],
        )
    except Exception as exc:
        refused_budget = "FRAME_BUDGET_EXCEEDED" in str(exc) or "exceeds" in str(exc).lower()
    check("p1_10_huge_key_range_refused", refused_budget)

    scene = _fresh_scene(1, 20)
    arm_h = _build_pivot_rig(scene, base_x=1.0)
    pb_h = arm_h.pose.bones["Foot_IK.L"]
    for f, yv in ((1, 0.0), (10, 1.5), (20, 3.0)):
        scene.frame_set(f)
        pb_h.location = (0.0, yv, 0.0)
        pb_h.keyframe_insert("location", frame=f)
    scene.frame_set(10)
    bpy.context.view_layer.update()
    sess_h = psess.create_pivot_session(scene, arm_h, bone_name="Foot_IK.L", pivot_xyz=(1.0, 1.5, 0.0), base_motion="HOLD", frame_start=1, frame_end=20)
    sb_h = bpy.data.objects[sess_h["session_base"]]
    p1_h = bpy.data.objects[sess_h["pivot_object"]]
    # Relocating an UNKEYED pivot to TARGET succeeds; relocating a KEYED pivot is refused!
    psess.relocate_pivot(scene, p1_h, pivot_source="TARGET")
    p1_h.rotation_euler = Euler((0.0, 0.0, math.radians(20.0)), "XYZ")
    p1_h.keyframe_insert("rotation_euler", frame=10)
    refused_reloc = False
    try:
        psess.relocate_pivot(scene, p1_h, pivot_xyz=(0.0, 0.0, 0.0))
    except Exception as exc:
        refused_reloc = "PIVOT_ALREADY_KEYED" in str(exc)
    check("p1_11_relocate_keyed_pivot_refused", refused_reloc)
    # Edit target's frame 20 key while HOLD session is open -> stale-base rebake MUST still hold frame 10 (y=1.5), NOT frame 1 (y=0.0)!
    scene.frame_set(20)
    pb_h.location = (0.0, 4.0, 0.0)
    pb_h.keyframe_insert("location", frame=20)
    bake_h = psess.bake_pivot_session(scene, sb_h, frame_start=1, frame_end=20, output_mode="BASE", view_layer=bpy.context.view_layer)
    scene.frame_set(10)
    bpy.context.view_layer.update()
    y_after_hold = pcore._read_world_matrix(arm_h, bone_name="Foot_IK.L").translation.y
    check("p1_12_hold_frame_preserved_on_stale_rebake", bake_h["verdict"] == "SOLVED" and abs(y_after_hold - 1.5) < 0.05,
          f"y={y_after_hold:.4f}, bake={bake_h}")


def test_capability_b_antipop():
    # 1. OFFSET_LAYER mode: base untouched, owned layer added, idempotent re-run, ownership/stack guards.
    scene = _fresh_scene(1, 20)
    arm = _build_popping_ik_leg_rig(scene)

    # Inspect first to confirm real knee pop exists!
    diag = antipop.inspect_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, soft_ratio=0.955,
        view_layer=bpy.context.view_layer,
    )
    check("antipop_detects_pop_before_fix", diag["max_extension_ratio"] > 0.96, f"before={diag['max_extension_ratio']}")

    # Capture base Hips Z keyframe at frame 10 before OFFSET_LAYER apply.
    act = arm.animation_data.action
    base_bag = anim_channels.absolute_channelbag(arm, ensure=False)
    fc_z_before = base_bag.fcurves.find('pose.bones["Hips"].location', index=2)
    base_keys_before = [(kp.co.x, kp.co.y) for kp in fc_z_before.keyframe_points]

    res1 = antipop.soften_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, soft_ratio=0.955,
        output_mode="OFFSET_LAYER", key_mode="DENSE", layer_name="Leg Anti-Pop",
        view_layer=bpy.context.view_layer,
    )
    check("antipop_offset_softened", res1["max_extension_after"] < res1["max_extension_before"],
          f"before={res1['max_extension_before']:.4f}, after={res1['max_extension_after']:.4f}")
    check("antipop_offset_layer_created", "Leg Anti-Pop" in [ly.name for ly in act.layers])
    # Verify Base Hips Z keyframes at existing keyed frames were NOT mutated!
    fc_z_after = base_bag.fcurves.find('pose.bones["Hips"].location', index=2)
    base_keys_after = [(kp.co.x, kp.co.y) for kp in fc_z_after.keyframe_points]
    check("antipop_base_untouched_in_offset_mode", base_keys_before == base_keys_after,
          f"before={base_keys_before}, after={base_keys_after}")

    # Re-run identically -> idempotent keys!
    ly_owned = next(ly for ly in act.layers if ly.name == "Leg Anti-Pop")
    bag_owned = ly_owned.strips[0].channelbag(arm.animation_data.action_slot)
    fc_off1 = bag_owned.fcurves.find('pose.bones["Hips"].location', index=2)
    keys_run1 = [(round(kp.co.x, 4), round(kp.co.y, 6)) for kp in fc_off1.keyframe_points]
    antipop.soften_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, soft_ratio=0.955,
        output_mode="OFFSET_LAYER", key_mode="DENSE", layer_name="Leg Anti-Pop",
        view_layer=bpy.context.view_layer,
    )
    fc_off2 = bag_owned.fcurves.find('pose.bones["Hips"].location', index=2)
    keys_run2 = [(round(kp.co.x, 4), round(kp.co.y, 6)) for kp in fc_off2.keyframe_points]
    check("antipop_offset_idempotent_rerun", keys_run1 == keys_run2, f"n1={len(keys_run1)}, n2={len(keys_run2)}")

    # Stack guard: add a manual layer ABOVE our owned layer animating Hips -> LAYER_NOT_TOP refusal.
    top_manual = act.layers.new(name="ArtistTweak")
    top_strip = top_manual.strips.new(type="KEYFRAME")
    top_bag = top_strip.channelbag(arm.animation_data.action_slot, ensure=True)
    top_fc = top_bag.fcurves.new('pose.bones["Hips"].location', index=2)
    top_fc.keyframe_points.insert(10.0, 0.05)
    top_fc.update()
    refused_top = False
    try:
        antipop.soften_leg_knee_pop(
            scene, arm, frame_start=1, frame_end=20,
            output_mode="OFFSET_LAYER", layer_name="Leg Anti-Pop", view_layer=bpy.context.view_layer,
        )
    except Exception as exc:
        refused_top = "LAYER_NOT_TOP" in str(exc) or "top" in str(exc).lower()
    check("antipop_layer_not_top_refused", refused_top)

    # Ownership guard: attempt to write into unowned layer "ArtistTweak" -> LAYER_OWNED_BY_OTHER refusal.
    refused_owner = False
    try:
        antipop.soften_leg_knee_pop(
            scene, arm, frame_start=1, frame_end=20,
            output_mode="OFFSET_LAYER", layer_name="ArtistTweak", view_layer=bpy.context.view_layer,
        )
    except Exception as exc:
        refused_owner = "LAYER_OWNED_BY_OTHER" in str(exc) or "owned" in str(exc).lower()
    check("antipop_layer_owned_by_other_refused", refused_owner)

    # 2. KEYFRAMES_ONLY mode (sparse keys updated, no dense bake).
    scene = _fresh_scene(1, 20)
    arm = _build_popping_ik_leg_rig(scene)
    res_kf = antipop.soften_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, soft_ratio=0.955,
        output_mode="BASE", key_mode="KEYFRAMES_ONLY", view_layer=bpy.context.view_layer,
    )
    check("antipop_keyframes_only_mode", res_kf["key_mode"] == "KEYFRAMES_ONLY")
    base_bag_kf = anim_channels.absolute_channelbag(arm, ensure=False)
    fc_kf = base_bag_kf.fcurves.find('pose.bones["Hips"].location', index=2)
    check("antipop_keyframes_only_stays_sparse", len(fc_kf.keyframe_points) <= 6,
          f"count={len(fc_kf.keyframe_points)}")

    # 3. CURRENT_FRAME mode in OFFSET_LAYER writes neighbor zero guard keys at f-1 and f+1.
    scene = _fresh_scene(1, 20)
    arm = _build_popping_ik_leg_rig(scene)
    scene.frame_set(10)
    res_cf = antipop.soften_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, soft_ratio=0.955,
        output_mode="OFFSET_LAYER", key_mode="CURRENT_FRAME", layer_name="CF Anti-Pop",
        view_layer=bpy.context.view_layer,
    )
    check("antipop_current_frame_mode", res_cf["key_mode"] == "CURRENT_FRAME")
    ly_cf = next(ly for ly in arm.animation_data.action.layers if ly.name == "CF Anti-Pop")
    bag_cf = ly_cf.strips[0].channelbag(arm.animation_data.action_slot)
    cf_axes = [
        {int(round(kp.co.x)): float(kp.co.y) for kp in bag_cf.fcurves.find('pose.bones["Hips"].location', index=ax).keyframe_points}
        for ax in range(3)
        if bag_cf.fcurves.find('pose.bones["Hips"].location', index=ax) is not None
    ]
    # Vertical Hips bone maps world Z drop into local Y (index 1); check guard keys at 6 & 14 are 0 and peak at 10 is non-zero.
    has_peak = any(abs(m.get(10, 0.0)) > 1e-4 for m in cf_axes)
    guards_zero = all(abs(m.get(6, 1.0)) < 1e-6 and abs(m.get(14, 1.0)) < 1e-6 for m in cf_axes)
    check("antipop_current_frame_guard_keys", has_peak and guards_zero, f"cf_axes={cf_axes}")

    # 4. Opus Regression (P1-4): CURRENT_FRAME run on CONSECUTIVE popping keys must preserve earlier fixes!
    scene = _fresh_scene(1, 24)
    arm_cf2 = _build_popping_ik_leg_rig(scene)
    pb_hips2 = arm_cf2.pose.bones["Hips"]
    # Clear and write consecutive popping keys at frames 8 and 14 (with non-popping neighbors at 4 and 18).
    bag_cf2 = anim_channels.absolute_channelbag(arm_cf2, ensure=False)
    for fc in list(bag_cf2.fcurves):
        if fc.data_path == 'pose.bones["Hips"].location':
            bag_cf2.fcurves.remove(fc)
    for f, dz in ((1, -0.08), (4, -0.06), (8, 0.14), (14, 0.14), (18, -0.06), (24, -0.08)):
        scene.frame_set(f)
        pb_hips2.location = (0.0, 0.0, dz)
        pb_hips2.keyframe_insert("location", frame=f)
    scene.frame_set(8)
    bpy.context.view_layer.update()
    antipop.soften_leg_knee_pop(
        scene, arm_cf2, frame_start=1, frame_end=24, soft_ratio=0.955,
        output_mode="OFFSET_LAYER", key_mode="CURRENT_FRAME", layer_name="ConsecCF",
        view_layer=bpy.context.view_layer,
    )
    ly_c2 = next(ly for ly in arm_cf2.animation_data.action.layers if ly.name == "ConsecCF")
    bag_c2 = ly_c2.strips[0].channelbag(arm_cf2.animation_data.action_slot)
    f8_before = [bag_c2.fcurves.find('pose.bones["Hips"].location', index=ax).evaluate(8.0) for ax in range(3)]
    # Now fix consecutive key at frame 14 (whose left neighbor guard is frame 8!).
    scene.frame_set(14)
    bpy.context.view_layer.update()
    antipop.soften_leg_knee_pop(
        scene, arm_cf2, frame_start=1, frame_end=24, soft_ratio=0.955,
        output_mode="OFFSET_LAYER", key_mode="CURRENT_FRAME", layer_name="ConsecCF",
        view_layer=bpy.context.view_layer,
    )
    f8_after = [bag_c2.fcurves.find('pose.bones["Hips"].location', index=ax).evaluate(8.0) for ax in range(3)]
    f14_after = [bag_c2.fcurves.find('pose.bones["Hips"].location', index=ax).evaluate(14.0) for ax in range(3)]
    preserved_f8 = max(abs(a - b) for a, b in zip(f8_before, f8_after)) < 1e-5 and max(abs(v) for v in f8_after) > 1e-4
    fixed_f14 = max(abs(v) for v in f14_after) > 1e-4
    check("p1_4_consecutive_current_frame_preserves_prev_fix", preserved_f8 and fixed_f14,
          f"f8_before={f8_before}, f8_after={f8_after}, f14_after={f14_after}")

    # 5. Opus Regression (P1-5): SOFT_IK_EFFECTOR -> AUTO (PELVIS) re-run on same layer MUST wipe old effector offsets!
    scene = _fresh_scene(1, 20)
    arm_sw = _build_popping_ik_leg_rig(scene)
    antipop.soften_leg_knee_pop(
        scene, arm_sw, frame_start=1, frame_end=20, soft_ratio=0.955,
        solve_mode="SOFT_IK_EFFECTOR", output_mode="OFFSET_LAYER", key_mode="DENSE",
        layer_name="Leg Anti-Pop", view_layer=bpy.context.view_layer,
    )
    ly_sw = next(ly for ly in arm_sw.animation_data.action.layers if ly.name == "Leg Anti-Pop")
    bag_sw = ly_sw.strips[0].channelbag(arm_sw.animation_data.action_slot)
    eff_curves_before = [fc.data_path for fc in bag_sw.fcurves if "Foot" in fc.data_path]
    check("p1_5_soft_ik_wrote_effector_curves", len(eff_curves_before) > 0, f"eff={eff_curves_before}")
    # Mute layer first to also verify restore_after_verify leaves the newly written layer playing (unmuted, infl=1).
    ly_sw.mute = True
    antipop.soften_leg_knee_pop(
        scene, arm_sw, frame_start=1, frame_end=20, soft_ratio=0.955,
        solve_mode="AUTO", output_mode="OFFSET_LAYER", key_mode="DENSE",
        layer_name="Leg Anti-Pop", view_layer=bpy.context.view_layer,
    )
    eff_curves_after = [fc.data_path for fc in bag_sw.fcurves if "Foot" in fc.data_path and len(fc.keyframe_points) > 0]
    check("p1_5_pelvis_rerun_cleared_old_effector_offsets", len(eff_curves_after) == 0, f"stale={eff_curves_after}")
    check("p2_verified_layer_stays_unmuted", (not ly_sw.mute) and abs(ly_sw.influence - 1.0) < 1e-6)


def test_capability_c_motion_ref_deck():
    scene = _fresh_scene(1, 20)
    with tempfile.TemporaryDirectory(prefix="angelo-mref-e2e-") as tmp:
        work = Path(tmp).resolve()
        # Confine temporary workspace by saving a temp .blend inside work so write_roots allows it.
        blend_path = work / "deck_test.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        write_roots.register(bpy)

        img_path = work / "ref_walk.png"
        _write_test_png(img_path, width=64, height=64, rgba=(40, 90, 200, 255))

        # Spoofed HLS playlist masquerading as .mp4 must be refused!
        evil_mp4 = work / "playlist.mp4"
        evil_mp4.write_bytes(b"#EXTM3U\nhttp://127.0.0.1/secret\n")
        live_ctx = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, is_live_card=True)
        bad_res = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_ADD", "filepath": str(evil_mp4)},
        })
        check("mref_rejects_spoofed_playlist", bad_res["ok"] is False, f"res={bad_res}")

        # Symlink (both absolute AND '//' blend-relative!) must be refused on non-Windows!
        if os.name != "nt":
            sym_path = work / "sym_walk.png"
            sym_path.symlink_to(img_path)
            sym_res = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "CLIP_ADD", "filepath": str(sym_path)},
            })
            check("mref_rejects_symlink", sym_res["ok"] is False, f"sym_res={sym_res}")
            rel_sym_refused = False
            try:
                fs.validate_media_path_cached("//sym_walk.png", blend_dir=str(work))
            except Exception:
                rel_sym_refused = True
            check("p1_7_rejects_blend_relative_symlink", rel_sym_refused)

        # Opus Regression (P1-6): UNC and malformed '//' network paths must be refused!
        for bad_unc in (r"\\attacker\share\evil.mp4", r"\\?\UNC\attacker\share\evil.mp4", "////attacker/share/evil.mp4"):
            unc_refused = False
            try:
                fs.validate_media_path_cached(bad_unc, blend_dir=str(work))
            except Exception:
                unc_refused = True
            check(f"p1_6_rejects_unc_{len(bad_unc)}", unc_refused, bad_unc)

        # INSPECT -> BOARD_EDIT -> CLIP_ADD -> CLIP_SET -> ANNOTATE (all 5 tools) -> CONTACT_SHEET -> EXPORT_FRAMES.
        ins = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops", "parameters": {"operation": "INSPECT"},
        })
        check("mref_inspect_ok", ins["ok"] and ins["scene_changed"] is False)

        add_b = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "BOARD_EDIT", "board_action": "CREATE", "board_name": "Walk Study", "grid_mode": "2X2"},
        })
        check("mref_board_create_ok", add_b["ok"] and add_b["measured"]["board_count"] == 2)

        add_c = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_ADD", "filepath": str(img_path), "label": "WalkFront", "tags": ["walk"]},
        })
        check("mref_clip_add_ok", add_c["ok"] and add_c["measured"]["clip"]["width"] == 64, f"res={add_c}")
        cid = add_c["measured"]["clip"]["id"]

        upd = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_SET", "clip_id": cid, "flip_h": True, "speed": 1.25},
        })
        check("mref_clip_set_ok", upd["ok"] and upd["measured"]["clip"]["flip_h"] is True)

        for tool in ("FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY"):
            an = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {
                    "operation": "ANNOTATE", "clip_id": cid, "annot_action": "ADD",
                    "tool": tool, "frame": 0, "color_rgba": [1.0, 0.9, 0.1, 1.0],
                    "points": [[0.1, 0.2], [0.5, 0.8], [0.85, 0.3]],
                },
            })
            check(f"mref_annotate_{tool.lower()}", an["ok"], f"res={an}")

        # CONTACT_SHEET -> in-memory Image readable via angelo_view!
        sheet_out = work / "sheet.png"
        sh = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "CONTACT_SHEET", "clip_id": cid, "frames": [0, 0],
                "columns": 2, "tile_size": 64, "image_name": "Angelo_RefDeck_Sheet",
                "output_path": str(sheet_out), "include_annotations": True,
            },
        })
        check("mref_contact_sheet_ok", sh["ok"] and "Angelo_RefDeck_Sheet" in bpy.data.images, f"res={sh}")
        im = bpy.data.images["Angelo_RefDeck_Sheet"]
        px = list(im.pixels[:400])
        check("mref_contact_sheet_nonempty_pixels", max(px) > 0.1 and (max(px) - min(px)) > 0.05)
        check("mref_contact_sheet_saved_png", sheet_out.is_file() and sheet_out.stat().st_size > 100)

        # EXPORT_FRAMES -> confined PNG output.
        exp_dir = work / "exported_frames"
        ex = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "EXPORT_FRAMES", "clip_id": cid, "frames": [0],
                "tile_size": 64, "output_path": str(exp_dir),
            },
        })
        check("mref_export_frames_ok", ex["ok"] and len(ex["measured"]["files"]) == 1 and Path(ex["measured"]["files"][0]).is_file())

        # Opus Regression (P1-3): CONTACT_SHEET colliding with an existing user image must NOT destroy it!
        user_img = bpy.data.images.new("Body_Diffuse", width=16, height=16, alpha=True)
        user_img.pixels[:] = [0.25, 0.75, 0.5, 1.0] * (16 * 16)
        sh_col = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "CONTACT_SHEET", "clip_id": cid, "frames": [0],
                "columns": 1, "tile_size": 64, "image_name": "Body_Diffuse",
            },
        })
        check("p1_3_contact_sheet_collision_ok", sh_col["ok"] and sh_col["measured"]["image_name"] != "Body_Diffuse", f"res={sh_col}")
        check("p1_3_user_image_intact", "Body_Diffuse" in bpy.data.images and abs(bpy.data.images["Body_Diffuse"].pixels[0] - 0.25) < 1e-3)

        # Undo-journal exact rollback test!
        snap_before = scene.get(dd.SCENE_PROP)
        journal = []
        j_ctx = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, undo_journal=journal, is_live_card=True)
        mref_ops.apply_motion_ref_deck_ops(j_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_SET", "clip_id": cid, "label": "ChangedLabel"},
        })
        check("mref_journal_mutated", scene.get(dd.SCENE_PROP) != snap_before)
        for fn in reversed(journal):
            fn()
        check("mref_journal_restored_exact_json", scene.get(dd.SCENE_PROP) == snap_before)

        # Opus Regression (P1-2): reopening deck after file load resets timer_running / modal_running cleanly!
        deck_ov.open_deck(scene)
        deck_ov._STATE.timer_running = True  # simulate GUI timer dropped by Blender file-load
        deck_ov._STATE.modal_running = True
        deck_ov.close_deck()
        check("p1_2_close_deck_resets_timer_and_modal", (not deck_ov._STATE.timer_running) and (not deck_ov._STATE.modal_running))
        deck_ov.open_deck(scene)
        check("p1_2_reopen_deck_active", deck_ov.is_open())
        deck_ov.close_deck()

        # Round 2 Regressions (Ref Deck ops, pause/resume, sheet receipt & error handling):
        # 1. PLAYBACK_SET edits grid_mode on active board even without board_id!
        pb_grid = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "PLAYBACK_SET", "grid_mode": "3X3"},
        })
        check("r2_playback_set_grid_without_board_id", pb_grid["ok"] and pb_grid["scene_changed"] is True)
        ins_after = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops", "parameters": {"operation": "INSPECT"},
        })
        act_b = next(b for b in ins_after["measured"]["boards"] if b["id"] == ins_after["measured"]["active_board_id"])
        check("r2_playback_set_grid_persisted", act_b["grid_mode"] == "3X3", f"b={act_b}")

        # 2. ANNOTATE REMOVE unknown id returns NOT_FOUND!
        rem_bad = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "ANNOTATE", "clip_id": cid, "annot_action": "REMOVE", "annot_id": "nope_999"},
        })
        check("r2_annotate_remove_unknown_not_found", rem_bad["ok"] is False and rem_bad.get("code") == "NOT_FOUND", f"res={rem_bad}")

        # 3. CONTACT_SHEET receipt includes frame_count & source_range!
        check("r2_contact_sheet_receipt_fields", sh["measured"].get("frame_count") == 2 and sh["measured"].get("source_range") == [0, 0], f"m={sh['measured']}")

        # 4. INDEPENDENT pause/resume preserves paused_elapsed (does NOT snap to frame 0)!
        deck_ov._STATE.playing = True
        deck_ov._STATE.started_at = 100.0
        deck_ov._STATE.paused_elapsed = 0.0
        deck_ov.set_playing(False)
        check("r2_independent_pause_saves_elapsed", deck_ov._STATE.paused_elapsed > 0.0, f"el={deck_ov._STATE.paused_elapsed}")
        saved_el = deck_ov._STATE.paused_elapsed
        deck_ov.set_playing(True)
        check("r2_independent_resume_preserves_elapsed", abs((deck_ov.time.monotonic() - deck_ov._STATE.started_at) - saved_el) < 0.25)

        # 5. CLIP_REMOVE clamps selected_cell!
        deck_ov._STATE.selected_cell = 5
        rm_c = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_REMOVE", "clip_id": cid},
        })
        check("r2_clip_remove_clamps_selection", rm_c["ok"] and deck_ov._STATE.selected_cell == 0, f"sel={deck_ov._STATE.selected_cell}")


def test_r2_audit_regressions():
    """Round 2 correctness regressions for Anti-Pop, Multi-Pivot & Offset Layers."""
    # 1. P0 Crash Regression: un-animated armature Anti-Pop must NOT raise TypeError!
    scene = _fresh_scene(1, 10)
    arm_unanim = _build_popping_ik_leg_rig(scene)
    arm_unanim.animation_data_clear()
    res_unanim = antipop.soften_leg_knee_pop(
        scene, arm_unanim, frame_start=1, frame_end=10,
        output_mode="OFFSET_LAYER", key_mode="DENSE", view_layer=bpy.context.view_layer,
    )
    check("r2_p0_unanimated_armature_no_crash", isinstance(res_unanim, dict) and "verdict" in res_unanim, f"res={res_unanim}")

    # 2. P1 Idempotent Multi-Pivot re-run on OFFSET_LAYER must NOT double-apply!
    scene = _fresh_scene(1, 12)
    arm_idem = _build_pivot_rig(scene, base_x=1.0)
    piv_spec = [{
        "name": "Heel", "at": (1.0, -0.15, 0.0), "space": "WORLD",
        "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 10, "rotation_deg": (30.0, 0.0, 0.0)}],
    }]
    r_mp1 = papply.apply_multi_pivot_chain(
        scene, arm_idem, pivots=piv_spec, bone_name="Foot_IK.L",
        frame_start=1, frame_end=12, base_motion="HOLD", falloff_frames=2,
        output_mode="OFFSET_LAYER", layer_name="Multi-Pivot", view_layer=bpy.context.view_layer,
    )
    scene.frame_set(10)
    bpy.context.view_layer.update()
    m_after_1 = pcore._read_world_matrix(arm_idem, bone_name="Foot_IK.L").copy()
    r_mp2 = papply.apply_multi_pivot_chain(
        scene, arm_idem, pivots=piv_spec, bone_name="Foot_IK.L",
        frame_start=1, frame_end=12, base_motion="HOLD", falloff_frames=2,
        output_mode="OFFSET_LAYER", layer_name="Multi-Pivot", view_layer=bpy.context.view_layer,
    )
    scene.frame_set(10)
    bpy.context.view_layer.update()
    m_after_2 = pcore._read_world_matrix(arm_idem, bone_name="Foot_IK.L").copy()
    pos_diff_mm = (m_after_2.translation - m_after_1.translation).length * 1000.0
    rot_diff_deg = math.degrees(m_after_1.to_quaternion().rotation_difference(m_after_2.to_quaternion()).angle)
    check("r2_p1_multipivot_offset_idempotent_rerun",
          r_mp1["verdict"] == "SOLVED" and r_mp2["verdict"] == "SOLVED" and pos_diff_mm < 0.05 and rot_diff_deg < 0.05,
          f"pos_diff={pos_diff_mm:.4f}mm, rot_diff={rot_diff_deg:.4f}deg")

    # 3. Animated-scale target Multi-Pivot preserves exact animated scale on every frame!
    scene = _fresh_scene(1, 12)
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0.0, 0.0, 0.5))
    sc_obj = bpy.context.active_object
    sc_obj.rotation_mode = "XYZ"
    for f, sv in ((1, 1.0), (10, 1.6)):
        sc_obj.scale = (sv, sv, sv)
        sc_obj.keyframe_insert("scale", frame=f)
    r_sc = papply.apply_multi_pivot_chain(
        scene, sc_obj,
        pivots=[{"name": "Pivot", "at": (0.0, 0.0, 0.0), "space": "WORLD",
                 "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 10, "rotation_deg": (0.0, 0.0, 40.0)}]}],
        frame_start=1, frame_end=12, base_motion="PLAY", falloff_frames=2,
        output_mode="BASE", view_layer=bpy.context.view_layer,
    )
    scene.frame_set(10)
    bpy.context.view_layer.update()
    check("r2_animated_scale_preserved",
          r_sc["verdict"] == "SOLVED" and r_sc["max_err_mm"] < 0.05 and abs(sc_obj.scale.x - 1.6) < 1e-3,
          f"scale={tuple(sc_obj.scale)}, res={r_sc}")

    # 4. Single-leg legs="RIGHT" in OFFSET_LAYER must NOT wipe legs="LEFT" effector offsets!
    scene = _fresh_scene(1, 20)
    arm_sl = _build_popping_ik_leg_rig(scene)
    r_left = antipop.soften_leg_knee_pop(
        scene, arm_sl, frame_start=1, frame_end=20, legs="LEFT",
        solve_mode="SOFT_IK_EFFECTOR", contact_mode="ALL_FRAMES",
        output_mode="OFFSET_LAYER", key_mode="DENSE", layer_name="Leg Anti-Pop",
        view_layer=bpy.context.view_layer,
    )
    act_sl = arm_sl.animation_data.action
    ly_sl = next(l for l in act_sl.layers if l.name == "Leg Anti-Pop")
    bag_sl = ly_sl.strips[0].channelbag(arm_sl.animation_data.action_slot)
    had_left_before = any("Foot.L" in fc.data_path and len(fc.keyframe_points) > 0 for fc in bag_sl.fcurves)
    r_right = antipop.soften_leg_knee_pop(
        scene, arm_sl, frame_start=1, frame_end=20, legs="RIGHT",
        solve_mode="SOFT_IK_EFFECTOR", contact_mode="ALL_FRAMES",
        output_mode="OFFSET_LAYER", key_mode="DENSE", layer_name="Leg Anti-Pop",
        view_layer=bpy.context.view_layer,
    )
    had_left_after = any("Foot.L" in fc.data_path and len(fc.keyframe_points) > 0 for fc in bag_sl.fcurves)
    check("r2_single_leg_offset_preserves_other_leg",
          had_left_before and had_left_after,
          f"before={had_left_before}, after={had_left_after}, r_l={r_left['verdict']}, r_r={r_right['verdict']}")

    # 5. BASE mode refuses when an upper playing OFFSET layer overrides the target!
    refused_base = False
    try:
        antipop.soften_leg_knee_pop(
            scene, arm_sl, frame_start=1, frame_end=20, legs="LEFT",
            output_mode="BASE", view_layer=bpy.context.view_layer,
        )
    except Exception as exc:
        refused_base = "BASE" in str(exc) or "layer" in str(exc).lower()
    check("r2_base_mode_refuses_upper_playing_layer", refused_base)


def main():
    try:
        test_capability_a_pivots()
        test_capability_b_antipop()
        test_capability_c_motion_ref_deck()
        test_r2_audit_regressions()
    except Exception:
        traceback.print_exc()
        passed = sum(1 for r in RESULTS if r["ok"])
        print(f"E2E FAILED after {passed}/{len(RESULTS)} checks.")
        sys.exit(1)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"E2E PASSED: {passed}/{len(RESULTS)} checks.")
    for r in RESULTS:
        print(f"  [OK] {r['name']}")
    print("ANGELO_MOTION_PIVOT_REF_E2E_OK")


if __name__ == "__main__":
    main()
