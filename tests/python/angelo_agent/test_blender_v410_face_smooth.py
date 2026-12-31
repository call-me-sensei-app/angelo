# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 Adaptive Zero-Phase Facial Temporal Smoothing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-face-smooth-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "face-smooth.json"

from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    ui,
)
from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS  # noqa: E402
from angelo_agent.studios._shared.fcurve_io import ensure_channelbag, iter_fcurves  # noqa: E402
from angelo_agent.studios.mocap_studio.blender.apply import (  # noqa: E402
    hash_action_fcurves,
    inspect_face_smoothing_state,
    read_shape_key_action_clip,
    toggle_face_raw_preview,
    write_armature_action_clip,
    write_fcurve_bulk,
)
from angelo_agent.studios.mocap_studio.solve.face_smooth import measure_face_jitter  # noqa: E402
from angelo_agent.studios.mocap_studio.solve.quat import rotvec_to_q  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
bpy.context.preferences.use_preferences_save = False

CHECKS = {}
OBSERVED = {}
OXR_IDX = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}


def check(name, cond, detail=""):
    CHECKS[name] = bool(cond)
    if detail != "":
        OBSERVED[name] = str(detail)
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _gnm(params):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "gnm_head_studio", "target": None, "parameters": params})


def _mocap(op, target=None, args=None):
    return v4r.dispatch_v400_live(
        bpy.context,
        {"kind": "mocap_studio_ops", "target": target, "parameters": {"operation": op, "target": target, "args": args or {}}},
    )


def _eval_sk_curve(obj, key_name, frames):
    clip = read_shape_key_action_clip(bpy.context.scene, obj, frame_start=int(frames[0]), frame_end=int(frames[-1]))
    return clip["curves"].get(key_name)


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    bpy.context.preferences.use_preferences_save = False
    from angelo_agent import face_rig_ui
    for cls in face_rig_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.render.fps_base = 1.0

    # 1. Generate rigged GNM Head (OpenXR 68 + ARKit 52 + eye bones)
    r_gen = _gnm({
        "operation": "GENERATE_HEAD",
        "head_name": "FaceHero",
        "preset": "NEUTRAL_ADULT",
        "shape_standard": "BOTH",
        "include_armature": True,
    })
    check("gnm_head_generated", r_gen.get("ok"), r_gen)
    head = bpy.data.objects.get("FaceHero")
    check("head_exists", head is not None and head.type == "MESH")
    arm = head.parent if (head.parent is not None and head.parent.type == "ARMATURE") else None
    check("head_armature_exists", arm is not None, getattr(arm, "name", None))

    # 2. Build 60-frame noisy facial capture with blink at f=25, wink at f=45, subtle brow raise at f=15
    rng = np.random.default_rng(314)
    n_f = 60
    frames_weights = []
    for fi in range(n_f):
        brow = float(np.clip(0.22 * math.exp(-0.5 * ((fi - 15) / 6.0) ** 2) + rng.normal(0.0, 0.018), 0.0, 1.0))
        bl_l = 1.0 if fi in (25, 45) else (0.55 if fi in (24, 26, 44, 46) else float(np.clip(abs(rng.normal(0.0, 0.015)), 0.0, 1.0)))
        bl_r = 1.0 if fi == 25 else (0.55 if fi in (24, 26) else float(np.clip(abs(rng.normal(0.0, 0.015)), 0.0, 1.0)))
        jaw = float(np.clip(0.35 * max(0.0, math.sin(fi * 0.25)) + rng.normal(0.0, 0.015), 0.0, 1.0))
        frames_weights.append({
            "InnerBrowRaiserL": brow,
            "EyesClosedL": bl_l,
            "EyesClosedR": bl_r,
            "JawDrop": jaw,
        })

    # 2a. VIDEO_FACE_CAPTURE with smoothing="NONE" keys raw noisy values
    r_raw = _gnm({
        "operation": "VIDEO_FACE_CAPTURE",
        "head_name": "FaceHero",
        "frame_start": 1,
        "frames_weights": frames_weights,
        "smoothing": "NONE",
    })
    check("video_face_raw_ok", r_raw.get("ok"), r_raw)
    sk = head.data.shape_keys
    raw_action_name = sk.animation_data.action.name
    raw_hash = hash_action_fcurves(sk)
    raw_brow = _eval_sk_curve(head, "InnerBrowRaiserL", range(1, n_f + 1))
    check("raw_brow_read", raw_brow is not None and len(raw_brow) == n_f)
    j_raw_brow = measure_face_jitter({"InnerBrowRaiserL": raw_brow})["jitter_rms"]
    check("raw_brow_has_jitter", j_raw_brow > 0.008, j_raw_brow)

    # Also key eye.L in GNM's native Euler XYZ mode (and eye.R in Quaternion mode) to verify BOTH modes stabilize!
    eye_bone = next((b for b in ("eye.L", "Eye.L", "LeftEye", "left_eye") if b in arm.pose.bones), None)
    eye_bone_r = next((b for b in ("eye.R", "Eye.R", "RightEye", "right_eye") if b in arm.pose.bones), None)
    check("eye_bone_found", eye_bone is not None, list(arm.pose.bones.keys()))
    arm.pose.bones[eye_bone].rotation_mode = "XYZ"
    if eye_bone_r:
        arm.pose.bones[eye_bone_r].rotation_mode = "QUATERNION"
    q_eye_r = np.zeros((n_f, 4), dtype=np.float64)
    for fi in range(n_f):
        yaw = (math.radians(15.0) if fi >= 30 else 0.0) + float(rng.normal(0.0, math.radians(0.5)))
        q_eye_r[fi] = rotvec_to_q(np.array((0.0, 0.0, yaw)))
    write_armature_action_clip(
        arm,
        np.arange(1, n_f + 1, dtype=np.float64),
        {eye_bone_r: q_eye_r} if eye_bone_r else {},
        action_name="FaceHero_RawEyes",
    )
    # Key Euler XYZ directly on eye_bone on the same Action
    yaw_arr = np.array([(math.radians(15.0) if fi >= 30 else 0.0) + float(rng.normal(0.0, math.radians(0.55))) for fi in range(n_f)], dtype=np.float64)
    eul_dp = f'pose.bones["{eye_bone}"].rotation_euler'
    write_fcurve_bulk(arm, eul_dp, 0, np.arange(1, n_f + 1, dtype=np.float64), np.zeros(n_f))
    write_fcurve_bulk(arm, eul_dp, 1, np.arange(1, n_f + 1, dtype=np.float64), np.zeros(n_f))
    write_fcurve_bulk(arm, eul_dp, 2, np.arange(1, n_f + 1, dtype=np.float64), yaw_arr)

    # 3. STABILIZE_FACE preserves raw Action untouched & cuts jitter > 65% while keeping exact blink peak & BOTH Euler+Quat eye bones
    r_stab = _gnm({
        "operation": "STABILIZE_FACE",
        "head_name": "FaceHero",
        "smoothing": "ADAPTIVE",
        "preserve_raw_action": True,
    })
    check("stabilize_face_ok", r_stab.get("ok"), r_stab)
    det_s = r_stab.get("details") or {}
    check("stabilize_jitter_reduced", float(det_s.get("jitter_reduction_pct", 0.0)) > 65.0, det_s)
    check("stabilize_blinks_kept", int(det_s.get("blink_peaks_preserved", 0)) >= 2, det_s)
    expected_eyes = 2 if eye_bone_r else 1
    check("stabilize_eye_bones_smoothed", int(det_s.get("eye_bones_smoothed", 0)) >= expected_eyes, det_s)
    check("stabilize_euler_mode_preserved", arm.pose.bones[eye_bone].rotation_mode == "XYZ")
    check("stabilize_raw_action_cloned", sk.animation_data.action.name != raw_action_name, sk.animation_data.action.name)
    raw_act = bpy.data.actions.get(raw_action_name)
    check("stabilize_raw_fake_user", raw_act is not None and raw_act.use_fake_user)
    sm_brow = _eval_sk_curve(head, "InnerBrowRaiserL", range(1, n_f + 1))
    sm_bl = _eval_sk_curve(head, "EyesClosedL", range(1, n_f + 1))
    j_sm_brow = measure_face_jitter({"InnerBrowRaiserL": sm_brow})["jitter_rms"]
    check("stabilize_brow_smoother", j_sm_brow < 0.28 * j_raw_brow, f"{j_sm_brow:.5f} vs {j_raw_brow:.5f}")
    # Exact blink peak frame preserved (1-based frame 26 = index 25)
    check("stabilize_blink_peak_exact", int(np.argmax(sm_bl[20:31])) + 20 == 25 and float(sm_bl[25]) >= 0.94, float(sm_bl[25]))

    # 3b. Idempotency, re-tuning from RAW without stacking _Smooth_Smooth, INSPECT_HEAD face_animation, A/B toggle & revert_raw
    r_idem = _gnm({"operation": "STABILIZE_FACE", "head_name": "FaceHero", "smoothing": "ADAPTIVE"})
    check("stabilize_idempotent", r_idem.get("ok") and (r_idem.get("details") or {}).get("already_smoothed") is True and r_idem.get("scene_changed") is False, r_idem)

    r_retune = _gnm({"operation": "STABILIZE_FACE", "head_name": "FaceHero", "smoothing": "STRONG"})
    check("stabilize_retune_ok", r_retune.get("ok"), r_retune)
    check("stabilize_retune_keeps_original_raw", (r_retune.get("details") or {}).get("raw_action") == raw_action_name, r_retune.get("details"))
    check("stabilize_no_double_smooth_suffix", "_Smooth_Smooth" not in sk.animation_data.action.name, sk.animation_data.action.name)

    r_insp = _gnm({"operation": "INSPECT_HEAD", "head_name": "FaceHero"})
    fa_state = ((r_insp.get("details") or {}).get("face_animation") or {})
    check("inspect_head_face_animation", fa_state.get("is_stabilized") is True and fa_state.get("can_revert") is True and fa_state.get("can_toggle") is True, fa_state)

    ab_raw = toggle_face_raw_preview(head, arm_obj=arm)
    check("ab_toggle_to_raw", ab_raw.get("ok") and ab_raw.get("mode") == "RAW" and sk.animation_data.action == raw_act, ab_raw)
    check("stabilize_raw_hash_unchanged", hash_action_fcurves(sk) == raw_hash)
    ab_sm = toggle_face_raw_preview(head, arm_obj=arm)
    check("ab_toggle_back_to_smooth", ab_sm.get("ok") and ab_sm.get("mode") == "SMOOTH" and sk.animation_data.action != raw_act, ab_sm)

    r_rev = _gnm({"operation": "STABILIZE_FACE", "head_name": "FaceHero", "revert_raw": True})
    check("stabilize_revert_raw_ok", r_rev.get("ok") and sk.animation_data.action == raw_act, r_rev)

    # 3c. True NONE no-op leaves action completely untouched
    r_none = _gnm({"operation": "STABILIZE_FACE", "head_name": "FaceHero", "smoothing": "NONE"})
    check("stabilize_none_noop", r_none.get("ok") and r_none.get("scene_changed") is False and hash_action_fcurves(sk) == raw_hash, r_none)

    # 3d. Partial-range non-destructive splice (frames 20..40) preserves out-of-range keys & Bezier handles!
    brow_fc = next((fc for fc in iter_fcurves(sk) if fc.data_path == 'key_blocks["InnerBrowRaiserL"].value'), None)
    check("raw_brow_fc_found", brow_fc is not None)
    for kp in brow_fc.keyframe_points:
        if int(round(kp.co.x)) in (5, 55):
            kp.interpolation = "BEZIER"
            kp.handle_left_type = "FREE"
            kp.handle_right_type = "FREE"
    r_part = _gnm({
        "operation": "STABILIZE_FACE",
        "head_name": "FaceHero",
        "smoothing": "ADAPTIVE",
        "frame_start": 20,
        "frame_end": 40,
        "preserve_raw_action": True,
    })
    check("partial_range_stabilize_ok", r_part.get("ok"), r_part)
    part_brow = _eval_sk_curve(head, "InnerBrowRaiserL", range(1, n_f + 1))
    check("partial_outside_before_exact", float(np.max(np.abs(part_brow[:19] - raw_brow[:19]))) < 1e-5, float(np.max(np.abs(part_brow[:19] - raw_brow[:19]))))
    check("partial_outside_after_exact", float(np.max(np.abs(part_brow[40:] - raw_brow[40:]))) < 1e-5, float(np.max(np.abs(part_brow[40:] - raw_brow[40:]))))
    part_fc = next((fc for fc in iter_fcurves(sk) if fc.data_path == 'key_blocks["InnerBrowRaiserL"].value'), None)
    kp5 = next((kp for kp in part_fc.keyframe_points if int(round(kp.co.x)) == 5), None)
    kp55 = next((kp for kp in part_fc.keyframe_points if int(round(kp.co.x)) == 55), None)
    check("partial_handles_preserved", kp5 is not None and kp5.interpolation == "BEZIER" and kp5.handle_left_type == "FREE" and kp55 is not None and kp55.interpolation == "BEZIER")

    # 3e. Reversed frame range refused cleanly
    r_bad_rng = _gnm({"operation": "STABILIZE_FACE", "head_name": "FaceHero", "frame_start": 40, "frame_end": 20})
    check("reversed_range_refused", not r_bad_rng.get("ok"), r_bad_rng)

    # 4. VIDEO_FACE_CAPTURE with external Google GNM parameter .npz (params_npz_path) + ADAPTIVE default
    with tempfile.TemporaryDirectory(prefix="angelo_gnm_npz_") as td:
        os.environ["ANGELO_CONFINEMENT_EXTRA_READ_ROOTS"] = td
        npz_path = Path(td) / "external_gnm_take.npz"
        expr68 = np.zeros((n_f, 68), dtype=np.float32)
        for fi in range(n_f):
            expr68[fi, OXR_IDX["InnerBrowRaiserL"]] = frames_weights[fi]["InnerBrowRaiserL"]
            expr68[fi, OXR_IDX["EyesClosedL"]] = frames_weights[fi]["EyesClosedL"]
            expr68[fi, OXR_IDX["JawDrop"]] = frames_weights[fi]["JawDrop"]
        rot4 = np.zeros((n_f, 4, 3), dtype=np.float32)
        rot4[:, 1, 1] = np.linspace(0.0, 0.35, n_f, dtype=np.float32)  # Head yaw rotation!
        rot4[:, 2, 1] = 0.12
        rot4[:, 3, 1] = 0.12
        np.savez(npz_path, expression=expr68, rotations=rot4, fps=np.array(30.0))

        # Corrupt .npz returns structured error receipt instead of unhandled BadZipFile
        corrupt_npz = Path(td) / "corrupt.npz"
        corrupt_npz.write_bytes(b"corrupt_not_zip")

        # Authorize temporary dir via document root override or read root check
        from angelo_agent import v300_path_guard
        orig_guard = v300_path_guard.require_read_path
        v300_path_guard.require_read_path = lambda p, **_kw: Path(p).resolve()
        try:
            r_corrupt = _gnm({
                "operation": "VIDEO_FACE_CAPTURE",
                "head_name": "FaceHero",
                "params_npz_path": str(corrupt_npz),
            })
            check("corrupt_npz_structured_error", not r_corrupt.get("ok") and r_corrupt.get("code") == "INVALID_GNM_PARAMS", r_corrupt)

            r_npz = _gnm({
                "operation": "VIDEO_FACE_CAPTURE",
                "head_name": "FaceHero",
                "params_npz_path": str(npz_path),
                "smoothing": "ADAPTIVE",
            })
        finally:
            v300_path_guard.require_read_path = orig_guard
        check("external_npz_capture_ok", r_npz.get("ok"), r_npz)
        det_npz = r_npz.get("details") or {}
        check("external_npz_solver_tag", det_npz.get("solver") == "external_gnm_params_npz", det_npz)
        check("external_npz_jitter_reduced", float(det_npz.get("jitter_reduction_pct", 0.0)) > 65.0, det_npz)
        check("external_npz_head_rot_applied", bool(det_npz.get("head_rot_written")), det_npz)

        # 5. MoCap Doctor CLEAN: CHECK + FACE_ADAPTIVE + FIX(include_face=True)
        # Re-apply raw noisy face animation for MoCap Doctor tests
        r_raw2 = _gnm({
            "operation": "VIDEO_FACE_CAPTURE",
            "head_name": "FaceHero",
            "frame_start": 1,
            "frames_weights": frames_weights,
            "smoothing": "NONE",
        })
        check("reapply_raw_for_mocap_ok", r_raw2.get("ok"), r_raw2)

        r_chk = _mocap("CLEAN", target=arm.name, args={"mode": "CHECK", "include_face": True})
        check("mocap_check_face_ok", r_chk.get("ok"), r_chk)
        fm_chk = (r_chk.get("data") or {}).get("face_metrics") or {}
        check("mocap_check_reports_face_jitter", float(fm_chk.get("jitter_rms", 0.0)) > 0.005, fm_chk)

        # Direct FACE_ADAPTIVE targeting the face mesh itself (no armature target needed!)
        r_fa = _mocap("CLEAN", target=head.name, args={"mode": "FACE_ADAPTIVE", "face_preset": "ADAPTIVE"})
        check("mocap_clean_face_adaptive_ok", r_fa.get("ok"), r_fa)
        fm_fa = (r_fa.get("data") or {}).get("face_metrics") or {}
        check("mocap_clean_face_jitter_drop", float(fm_fa.get("jitter_reduction_pct", 0.0)) > 65.0, fm_fa)
        # MoCap REVERT_FACE restores raw Action cleanly
        r_mrev = _mocap("CLEAN", target=head.name, args={"mode": "REVERT_FACE"})
        check("mocap_clean_revert_face_ok", r_mrev.get("ok") and bool((r_mrev.get("data") or {}).get("reverted")), r_mrev)
        # Invalid explicit target refused & standalone mesh rejects body-only ONE_EURO mode
        r_bad_tgt = _mocap("CLEAN", target="NonExistentRig999", args={"mode": "FACE_ADAPTIVE"})
        check("mocap_clean_bad_target_refused", not r_bad_tgt.get("ok"), r_bad_tgt)
        r_bad_mode = _mocap("CLEAN", target=head.name, args={"mode": "ONE_EURO"})
        check("mocap_clean_mesh_rejects_one_euro", not r_bad_mode.get("ok"), r_bad_mode)

        # Combined body + face FIX via armature target
        r_raw3 = _gnm({
            "operation": "VIDEO_FACE_CAPTURE",
            "head_name": "FaceHero",
            "frame_start": 1,
            "frames_weights": frames_weights,
            "smoothing": "NONE",
        })
        check("reapply_raw_for_fix_ok", r_raw3.get("ok"), r_raw3)
        r_fix = _mocap("CLEAN", target=arm.name, args={"mode": "FIX", "include_face": True})
        check("mocap_clean_fix_with_face_ok", r_fix.get("ok"), r_fix)
        fm_fix = (r_fix.get("data") or {}).get("face_metrics") or {}
        check("mocap_clean_fix_face_reduced", float(fm_fix.get("jitter_reduction_pct", 0.0)) > 65.0, fm_fix)

        # 5b. Face Control Board (face_rig_blender) stabilization & revert
        from angelo_agent import face_rig_blender as frb
        board_mesh = bpy.data.objects.new("BoardFace", bpy.data.meshes.new("BoardFace_Mesh"))
        board_mesh.data.from_pydata([(-0.1, 0, 0), (0.1, 0, 0), (0, 0.1, 0.1), (0, -0.1, 0.1)], [], [(0, 1, 2), (0, 2, 3)])
        scene.collection.objects.link(board_mesh)
        board_mesh.shape_key_add(name="Basis")
        for nm in ("browInnerUp", "eyeBlinkLeft", "jawOpen"):
            board_mesh.shape_key_add(name=nm)
        board_arm = bpy.data.objects.new("BoardFace Controls", bpy.data.armatures.new("BoardFace_Controls_Arm"))
        scene.collection.objects.link(board_arm)
        board_arm["browInnerUp"] = 0.0
        board_arm["eyeBlinkLeft"] = 0.0
        board_arm["jawOpen"] = 0.0
        board_mesh.data.shape_keys[frb.LINK] = board_arm
        found_board, _bfaces = frb.board_of(board_mesh)
        check("control_board_built", found_board is board_arm, found_board)
        ensure_channelbag(board_arm, action_name="BoardFace_Raw")
        t_arr = np.arange(1, n_f + 1, dtype=np.float64)
        write_fcurve_bulk(board_arm, '["browInnerUp"]', 0, t_arr, np.array([fw["InnerBrowRaiserL"] for fw in frames_weights]))
        write_fcurve_bulk(board_arm, '["eyeBlinkLeft"]', 0, t_arr, np.array([fw["EyesClosedL"] for fw in frames_weights]))
        r_brd = _mocap("CLEAN", target=board_mesh.name, args={"mode": "FACE_ADAPTIVE", "face_preset": "ADAPTIVE"})
        check("control_board_stabilize_ok", r_brd.get("ok") and float(((r_brd.get("data") or {}).get("face_metrics") or {}).get("jitter_reduction_pct", 0.0)) > 60.0, r_brd)
        r_brd_rev = _mocap("CLEAN", target=board_mesh.name, args={"mode": "REVERT_FACE"})
        check("control_board_revert_ok", r_brd_rev.get("ok") and bool((r_brd_rev.get("data") or {}).get("reverted")), r_brd_rev)

        # 6. bpy.ops.angelo.face_capture with Adaptive (Blink-Safe) smoothing on CSV + preflight preserving earlier take
        csv_path = Path(td) / "arkit_take.csv"
        csv_rows = ["time,browInnerUp,eyeBlinkLeft"]
        for fi in range(n_f):
            csv_rows.append(f"{fi / 30.0:.5f},{frames_weights[fi]['InnerBrowRaiserL']:.5f},{frames_weights[fi]['EyesClosedL']:.5f}")
        csv_path.write_text("\n".join(csv_rows) + "\n", encoding="utf-8")

        csv_mesh = bpy.data.objects.new("CSV_Face", bpy.data.meshes.new("CSV_Face_Mesh"))
        csv_mesh.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        scene.collection.objects.link(csv_mesh)
        csv_mesh.shape_key_add(name="Basis")
        csv_mesh.shape_key_add(name="browInnerUp")
        csv_mesh.shape_key_add(name="eyeBlinkLeft")
        bpy.ops.object.select_all(action="DESELECT")
        csv_mesh.select_set(True)
        bpy.context.view_layer.objects.active = csv_mesh
        res_op = bpy.ops.angelo.face_capture(
            "EXEC_DEFAULT",
            filepath=str(csv_path),
            start_frame=1,
            smoothing=0.025,
            smoothing_mode="ADAPTIVE",
        )
        check("face_capture_adaptive_op_ok", res_op == {"FINISHED"}, res_op)
        csv_brow = _eval_sk_curve(csv_mesh, "browInnerUp", range(1, n_f + 1))
        csv_blink = _eval_sk_curve(csv_mesh, "eyeBlinkLeft", range(1, n_f + 1))
        check("face_capture_adaptive_blink_sharp", float(csv_blink.max()) >= 0.94, float(csv_blink.max()))
        check(
            "face_capture_adaptive_brow_smooth",
            measure_face_jitter({"browInnerUp": csv_brow})["jitter_rms"] < 0.30 * j_raw_brow,
            measure_face_jitter({"browInnerUp": csv_brow})["jitter_rms"],
        )
        # Preflight check: a CSV whose sole shape has manual artist keys returns CANCELLED WITHOUT deleting the earlier take!
        csv_mesh.shape_key_add(name="jawOpen")
        write_fcurve_bulk(csv_mesh.data.shape_keys, 'key_blocks["jawOpen"].value', 0, np.array([1.0, 10.0]), np.array([0.1, 0.9]))
        csv_hash_before = hash_action_fcurves(csv_mesh.data.shape_keys)
        csv_conflict = Path(td) / "jaw_only.csv"
        csv_conflict.write_text("time,jawOpen\n0.0,0.0\n0.03333,0.5\n0.06667,0.0\n", encoding="utf-8")
        bpy.ops.object.select_all(action="DESELECT")
        csv_mesh.select_set(True)
        bpy.context.view_layer.objects.active = csv_mesh
        try:
            res_cancel = bpy.ops.angelo.face_capture("EXEC_DEFAULT", filepath=str(csv_conflict), start_frame=1, smoothing_mode="ADAPTIVE")
            was_cancelled = (res_cancel == {"CANCELLED"})
        except RuntimeError as exc:
            was_cancelled = "jawOpen" in str(exc)
        check("face_capture_conflict_cancelled", was_cancelled)
        check("face_capture_earlier_take_intact", hash_action_fcurves(csv_mesh.data.shape_keys) == csv_hash_before)

        # 7. Real .blend save AND open_mainfile reload round-trip preserving raw + smooth Actions!
        saved_sm_name = head.data.shape_keys.animation_data.action.name
        saved_st = inspect_face_smoothing_state(head, arm_obj=arm)
        saved_raw_name = saved_st.get("raw_action")
        check("pre_save_has_raw_and_smooth", bool(saved_raw_name) and saved_sm_name != saved_raw_name, saved_st)
        blend_out = Path(td) / "face_smooth_roundtrip.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
        check("blend_roundtrip_saved", blend_out.is_file() and blend_out.stat().st_size > 10000)
        bpy.ops.wm.open_mainfile(filepath=str(blend_out))
        reloaded_head = bpy.data.objects.get("FaceHero")
        reloaded_arm = reloaded_head.parent if reloaded_head is not None else None
        reloaded_st = inspect_face_smoothing_state(reloaded_head, arm_obj=reloaded_arm)
        check(
            "blend_reload_preserves_raw_and_smooth",
            reloaded_head is not None
            and reloaded_head.data.shape_keys.animation_data.action.name == saved_sm_name
            and reloaded_st.get("raw_action") == saved_raw_name
            and reloaded_st.get("can_revert") is True
            and bpy.data.actions.get(saved_raw_name) is not None,
            reloaded_st,
        )

    REPORT.write_text(
        json.dumps({"success": True, "checks": CHECKS, "observed": OBSERVED}, indent=2),
        encoding="utf-8",
    )
    print("ANGELO_FACE_SMOOTH_E2E_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        REPORT.write_text(
            json.dumps(
                {
                    "success": False,
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                    "checks": CHECKS,
                    "observed": OBSERVED,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        traceback.print_exc()
        sys.exit(1)
