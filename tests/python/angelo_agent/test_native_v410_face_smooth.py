# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Adaptive Zero-Phase Facial Temporal Smoothing & GNM Stabilization."""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    agent_catalog_data_v410,
    agent_discovery_guides_v410,
    animator_pack_card as ap_card,
    char_studio_card as cs_card,
    face_rig_capture as capture,
    feature_guide,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS  # noqa: E402
from angelo_agent.studios.manifest import V400_STUDIO_EXTENSIONS  # noqa: E402
from angelo_agent.studios.mocap_studio.solve.face_glr import GLRHeadRig  # noqa: E402
from angelo_agent.studios.mocap_studio.solve.face_smooth import (  # noqa: E402
    classify_face_channel,
    compare_face_jitter,
    gaussian_smooth_1d,
    load_external_gnm_params_npz,
    max_dilate_1d,
    measure_face_jitter,
    savgol_1d,
    stabilize_eye_quaternions,
    stabilize_face_curves,
    stabilize_gaze_rad,
    stabilize_head_quaternions,
    stabilize_head_rotations,
    stabilize_openxr68,
)
from angelo_agent.studios.mocap_studio.solve.quat import q_from_matrix, q_to_matrix, rotvec_to_q  # noqa: E402
from angelo_agent.studios.mocap_studio.spec import CLEAN_MODES, VIDEO_ALLOWED_ARGS, validate_video_args  # noqa: E402

SCENE = "scn:" + "a" * 32 + ":0"
OXR_IDX = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}


class _FakeHost:
    def __init__(self):
        self.redraws = 0

    def redraw(self):
        self.redraws += 1

    def close(self, _reason):
        pass


class _FakeCharSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return cs_card.Snapshot(object_name="Angelo_GNM_Head", body_name="HeroBody", tri_count=2000)

    def apply(self, action, host, params=None):
        self.calls.append((action, dict(params or {})))
        return (True, "info", f"Ran {action}", "")


class AdaptiveFaceSmoothHostTests(unittest.TestCase):
    def test_pure_numpy_primitives_zero_phase_and_exact_cubic_boundaries(self):
        # 1. Gaussian smooth handles short arrays (including sigma > length) and has zero phase shift
        for length in (1, 2, 3, 4, 10):
            arr = np.linspace(0.0, 1.0, length)
            out = gaussian_smooth_1d(arr, 4.5)
            self.assertEqual(out.shape, arr.shape)
            self.assertTrue(np.all(np.isfinite(out)))

        pulse = np.zeros(41, dtype=np.float64)
        pulse[20] = 1.0
        sm_pulse = gaussian_smooth_1d(pulse, 2.0)
        self.assertEqual(int(np.argmax(sm_pulse)), 20)
        np.testing.assert_allclose(sm_pulse, sm_pulse[::-1], atol=1e-12)

        # 2. Symmetric morphological max dilation widens a single impulse by +/- r
        dil = max_dilate_1d(pulse, 2)
        self.assertEqual(list(np.flatnonzero(dil > 0.5)), [18, 19, 20, 21, 22])

        # 3. Savitzky-Golay cubic fit reproduces exact cubic polynomials at interior AND clip ends
        t = np.linspace(-2.0, 3.0, 35)
        cubic = 0.25 * t**3 - 0.7 * t**2 + 1.4 * t + 0.5
        sg = savgol_1d(cubic, window=9, polyorder=3)
        np.testing.assert_allclose(sg, cubic, atol=1e-10)

    def test_semantic_channel_classification(self):
        self.assertEqual(classify_face_channel("EyesClosedL"), "BLINK_L")
        self.assertEqual(classify_face_channel("eyeBlinkRight"), "BLINK_R")
        self.assertEqual(classify_face_channel("blink"), "BLINK_BOTH")
        self.assertEqual(classify_face_channel("EyesLookUpL"), "GAZE_LID")
        self.assertEqual(classify_face_channel("JawDrop"), "MOUTH")
        self.assertEqual(classify_face_channel("TongueOut"), "MOUTH")
        self.assertEqual(classify_face_channel("aa"), "MOUTH")
        self.assertEqual(classify_face_channel("InnerBrowRaiserL"), "UPPER_FACE")
        self.assertEqual(classify_face_channel("customForeheadCrease"), "UPPER_FACE")

    def test_openxr68_jitter_reduction_with_exact_blink_wink_and_subtle_brow_preservation(self):
        rng = np.random.default_rng(42)
        n_f = 300
        t = np.arange(n_f, dtype=np.float64)
        clean_gt = np.zeros((n_f, 68), dtype=np.float64)

        # Two crisp bilateral blinks peaking at frames 60 and 180
        for p in (60, 180):
            for offset, val in ((-2, 0.25), (-1, 0.72), (0, 1.0), (1, 0.68), (2, 0.20)):
                clean_gt[p + offset, OXR_IDX["EyesClosedL"]] = val
                clean_gt[p + offset, OXR_IDX["EyesClosedR"]] = val

        # Unilateral left-eye wink peaking at frame 120 (right eye stays calm & open!)
        for offset, val in ((-2, 0.22), (-1, 0.68), (0, 0.96), (1, 0.62), (2, 0.18)):
            clean_gt[120 + offset, OXR_IDX["EyesClosedL"]] = val

        # 1-frame snap blink on right eye at frame 240 to test abrupt jump cut reflection
        clean_gt[240, OXR_IDX["EyesClosedR"]] = 0.95

        # Subtle slow brow raise (0 -> 0.24 over 30 frames centered at frame 90)
        brow_bump = 0.24 * np.exp(-0.5 * ((t - 90.0) / 8.0) ** 2)
        clean_gt[:, OXR_IDX["InnerBrowRaiserL"]] = brow_bump
        clean_gt[:, OXR_IDX["InnerBrowRaiserR"]] = brow_bump

        # Speech burst with fast jaw/lip plosive dip around frame 150
        speech = 0.55 * np.exp(-0.5 * ((t - 150.0) / 3.0) ** 2)
        clean_gt[:, OXR_IDX["JawDrop"]] = speech

        # Inject realistic GNM tracking jitter across all 68 channels (std = 0.014)
        noisy = np.clip(clean_gt + rng.normal(0.0, 0.014, size=clean_gt.shape), 0.0, 1.0).astype(np.float32)

        stab, stats = stabilize_openxr68(noisy, fps=30.0, preset="ADAPTIVE", strength=1.0)
        self.assertEqual(stab.shape, (n_f, 68))
        self.assertTrue(np.all(np.isfinite(stab)))

        # 1. Strong overall & upper-face jitter reduction (> 80%)
        self.assertGreater(stats["jitter_reduction_pct"], 80.0, stats)
        self.assertGreater(stats["by_group_before"]["upper_face"], 0.005)
        self.assertLess(stats["by_group_after"]["upper_face"], 0.20 * stats["by_group_before"]["upper_face"])

        # 2. Every blink & wink peaks on the EXACT same frame with >= 95% peak amplitude
        self.assertGreaterEqual(stats["blink_peaks_total"], 4)
        self.assertEqual(stats["blink_peaks_preserved"], stats["blink_peaks_total"], stats)
        for p in (60, 120, 180):
            self.assertEqual(int(np.argmax(stab[p - 4: p + 5, OXR_IDX["EyesClosedL"]])) + (p - 4), p)
            self.assertGreaterEqual(float(stab[p, OXR_IDX["EyesClosedL"]]), 0.92)

        # 3. Left wink does NOT leak noise into right eye (frames 110..130 stay smooth on R)
        r_raw_j = measure_face_jitter({"EyesClosedR": noisy[105:135, OXR_IDX["EyesClosedR"]]})["jitter_rms"]
        r_stb_j = measure_face_jitter({"EyesClosedR": stab[105:135, OXR_IDX["EyesClosedR"]]})["jitter_rms"]
        self.assertLess(r_stb_j, 0.25 * r_raw_j)

        # 4. 1-frame snap blink at frame 240 does NOT bleed into open-eye neighbors 2 frames away
        self.assertGreaterEqual(float(stab[240, OXR_IDX["EyesClosedR"]]), 0.90)
        self.assertLess(float(stab[238, OXR_IDX["EyesClosedR"]]), 0.08)
        self.assertLess(float(stab[242, OXR_IDX["EyesClosedR"]]), 0.08)

        # 5. Subtle slow brow raise preserves peak height (> 92%) and stays centered near frame 90
        brow_peak_f = 75 + int(np.argmax(stab[75:106, OXR_IDX["InnerBrowRaiserL"]]))
        self.assertLessEqual(abs(brow_peak_f - 90), 1)
        self.assertGreater(float(stab[brow_peak_f, OXR_IDX["InnerBrowRaiserL"]]), 0.21)

        # 6. Presets ordering & exact NONE / strength=0 bypass
        bypass, _ = stabilize_openxr68(noisy, fps=30.0, preset="NONE", strength=1.0)
        np.testing.assert_array_equal(bypass, noisy)
        zero_s, _ = stabilize_openxr68(noisy, fps=30.0, preset="ADAPTIVE", strength=0.0)
        np.testing.assert_array_equal(zero_s, noisy)

        light_o, light_st = stabilize_openxr68(noisy, fps=30.0, preset="LIGHT")
        strong_o, strong_st = stabilize_openxr68(noisy, fps=30.0, preset="STRONG")
        self.assertLess(strong_st["jitter_after"], light_st["jitter_after"])
        self.assertTrue(np.all(np.isfinite(light_o)) and np.all(np.isfinite(strong_o)))

        # 7. FPS scaling works identically at 24 fps & 60 fps
        for fps_val in (24.0, 60.0):
            s_fps, st_fps = stabilize_openxr68(noisy, fps=fps_val, preset="ADAPTIVE")
            self.assertGreater(st_fps["jitter_reduction_pct"], 75.0)
            self.assertTrue(np.all(np.isfinite(s_fps)))

    def test_saccade_preserving_gaze_and_eye_quaternions(self):
        rng = np.random.default_rng(7)
        n_f = 120
        gaze_gt = np.zeros((n_f, 2, 2), dtype=np.float64)
        # Fixation 0..59, rapid 16-deg saccade at frame 60, fixation 60..119
        gaze_gt[60:, :, 0] = math.radians(16.0)
        gaze_noisy = gaze_gt + rng.normal(0.0, math.radians(0.45), size=gaze_gt.shape)

        gaze_clean = stabilize_gaze_rad(gaze_noisy, fps=30.0, preset="ADAPTIVE")
        # Fixation jitter (frames 10..50) drops sharply (both std and high-frequency 2nd-diff jitter)
        fix_before = np.std(gaze_noisy[10:50, 0, 0])
        fix_after = np.std(gaze_clean[10:50, 0, 0])
        self.assertLess(fix_after, 0.50 * fix_before)
        fj_before = measure_face_jitter({"gaze_yaw": gaze_noisy[10:50, 0, 0]})["jitter_rms"]
        fj_after = measure_face_jitter({"gaze_yaw": gaze_clean[10:50, 0, 0]})["jitter_rms"]
        self.assertLess(fj_after, 0.18 * fj_before)
        # Saccade jump at frame 60 stays razor-sharp (no smearing across frames 58 and 60)
        self.assertLess(abs(float(gaze_clean[58, 0, 0])), math.radians(2.0))
        self.assertGreater(float(gaze_clean[60, 0, 0]), math.radians(14.0))

        # Saccade-preserving eye-bone quaternions behave identically
        q_raw = np.stack([rotvec_to_q(np.array((0.0, 0.0, gaze_noisy[i, 0, 0]))) for i in range(n_f)], axis=0)
        q_clean = stabilize_eye_quaternions(q_raw, fps=30.0, preset="ADAPTIVE")
        self.assertEqual(q_clean.shape, (n_f, 4))
        ang_before = np.rad2deg(2.0 * np.arccos(np.clip(np.abs(q_raw[10:50, 0]), 0.0, 1.0)))
        ang_after = np.rad2deg(2.0 * np.arccos(np.clip(np.abs(q_clean[10:50, 0]), 0.0, 1.0)))
        self.assertLess(float(np.std(ang_after)), 0.55 * float(np.std(ang_before)))
        ang_60 = math.degrees(2.0 * math.acos(min(1.0, abs(float(q_clean[60, 0])))))
        self.assertGreater(ang_60, 14.0)

    def test_activity_gated_head_rotations_still_and_turning(self):
        rng = np.random.default_rng(11)
        n_f = 150
        t = np.arange(n_f, dtype=np.float64) / 30.0
        # Still 0..50, smooth +/-30 deg head turn 50..120, linear drift 120..150
        yaw_gt = np.zeros(n_f, dtype=np.float64)
        yaw_gt[50:120] = math.radians(30.0) * np.sin(math.pi * (np.arange(70) / 35.0))
        yaw_gt[120:] = math.radians(25.0) * (np.arange(30) / 30.0)
        yaw_noisy = yaw_gt + rng.normal(0.0, math.radians(0.55), size=n_f)

        R_noisy = np.stack([q_to_matrix(rotvec_to_q(np.array((0.0, 0.0, yaw_noisy[i])))) for i in range(n_f)], axis=0)
        R_clean = stabilize_head_rotations(R_noisy, fps=30.0, preset="ADAPTIVE")
        self.assertEqual(R_clean.shape, (n_f, 3, 3))

        # Check proper SO(3) orthogonality & det == +1
        for i in (0, 30, 67, 149):
            np.testing.assert_allclose(R_clean[i] @ R_clean[i].T, np.eye(3), atol=1e-6)
            self.assertAlmostEqual(float(np.linalg.det(R_clean[i])), 1.0, places=5)

        yaw_clean = np.array([math.atan2(R_clean[i, 1, 0], R_clean[i, 0, 0]) for i in range(n_f)])
        # Still segment jitter drops strongly (both std and high-frequency jitter)
        self.assertLess(float(np.std(yaw_clean[5:45])), 0.50 * float(np.std(yaw_noisy[5:45])))
        hj_before = measure_face_jitter({"head_yaw": yaw_noisy[5:45]})["jitter_rms"]
        hj_after = measure_face_jitter({"head_yaw": yaw_clean[5:45]})["jitter_rms"]
        self.assertLess(hj_after, 0.18 * hj_before)
        # Turning peak at frame 67 (+30 deg) preserved within 1.5 deg!
        self.assertAlmostEqual(math.degrees(float(yaw_clean[67])), 30.0, delta=1.5)
        # Boundary travel at final frame 149 preserved without reflection stall
        self.assertAlmostEqual(math.degrees(float(yaw_clean[149])), math.degrees(float(yaw_gt[149])), delta=1.8)

    def test_glr_solve_sequence_adaptive_smoothing_reduces_jitter_and_keeps_blink(self):
        # Synthetic mini 36-landmark GLRHeadRig with real eye, brow, lip, and jaw basis
        rng = np.random.default_rng(101)
        n_lm = 36
        T_lm = rng.uniform(-0.07, 0.07, size=(n_lm, 3)).astype(np.float64)
        T_lm[:, 1] += 0.22
        T_lm[:, 2] += 0.08
        I_lm = rng.normal(0.0, 0.002, size=(4, n_lm, 3)).astype(np.float64)
        E_lm = np.zeros((60, n_lm, 3), dtype=np.float64)
        # Distinct orthogonal displacements for EyesClosedL, InnerBrowRaiserL, JawDrop
        from angelo_agent.studios.mocap_studio.solve.face_glr import _SOLVED_EXPR_NAMES
        bl_pos = _SOLVED_EXPR_NAMES.index("EyesClosedL")
        br_pos = _SOLVED_EXPR_NAMES.index("InnerBrowRaiserL")
        jw_pos = _SOLVED_EXPR_NAMES.index("JawDrop")
        E_lm[bl_pos, 0:6, 1] = -0.015
        E_lm[br_pos, 6:12, 1] = 0.012
        E_lm[jw_pos, 12:20, 1] = -0.025

        sw_l = np.zeros(n_lm, dtype=np.float64)
        sw_r = np.zeros(n_lm, dtype=np.float64)
        sw_l[20:24] = 1.0
        sw_r[24:28] = 1.0
        rig = GLRHeadRig(
            landmark_indices=np.arange(n_lm, dtype=np.int32),
            template_lm=T_lm,
            id_basis_lm=I_lm,
            expr_basis_60_lm=E_lm,
            sw_left_eye=sw_l,
            sw_right_eye=sw_r,
            eye_center_l=np.array((-0.03, 0.23, 0.06)),
            eye_center_r=np.array((0.03, 0.23, 0.06)),
            tongue_mask=np.zeros(n_lm, dtype=bool),
            upper_lip_idx=np.array([12, 13], dtype=np.int32),
            lower_lip_idx=np.array([14, 15], dtype=np.int32),
        )
        n_f = 45
        f_px = 1000.0
        cx, cy = 640.0, 360.0
        rvec_neutral = np.array((math.pi, 0.0, 0.0), dtype=np.float64)
        tvec = np.array((0.0, 0.22, 0.65), dtype=np.float64)
        obs_uv = np.zeros((n_f, n_lm, 2), dtype=np.float64)
        obs_sig = np.full((n_f, n_lm), 1.2, dtype=np.float64)
        for fi in range(n_f):
            w60 = np.zeros(60, dtype=np.float64)
            if fi == 22:
                w60[bl_pos] = 0.95
            elif fi in (21, 23):
                w60[bl_pos] = 0.45
            w60[br_pos] = 0.25 + (0.04 if (fi % 2 == 0) else -0.04)
            X_loc = rig.eval_local_landmarks(np.zeros(4), w60, np.zeros(4))
            uv_clean, _xc = rig.project(X_loc, rvec_neutral, tvec, f_px, cx, cy)
            obs_uv[fi] = uv_clean + rng.normal(0.0, 0.9, size=(n_lm, 2))

        res_raw = rig.solve_sequence(obs_uv, obs_sig, img_w=1280, img_h=720, focal_init=f_px, calibrate=False, smoothing="NONE")
        res_sm = rig.solve_sequence(obs_uv, obs_sig, img_w=1280, img_h=720, focal_init=f_px, calibrate=False, smoothing="ADAPTIVE", fps=30.0)
        self.assertEqual(res_sm["smoothing"], "ADAPTIVE")
        self.assertGreater(res_sm["face_jitter_reduction_pct"], 50.0, res_sm)
        # Blink peak at frame 22 stays sharp and on the exact frame
        self.assertEqual(int(np.argmax(res_sm["oxr68"][18:27, OXR_IDX["EyesClosedL"]])) + 18, 22)
        self.assertGreater(float(res_sm["oxr68"][22, OXR_IDX["EyesClosedL"]]), 0.70)
        # Upper-face brow jitter dropped clearly vs raw
        j_raw = measure_face_jitter({"InnerBrowRaiserL": res_raw["oxr68"][:, OXR_IDX["InnerBrowRaiserL"]]})["jitter_rms"]
        j_sm = measure_face_jitter({"InnerBrowRaiserL": res_sm["oxr68"][:, OXR_IDX["InnerBrowRaiserL"]]})["jitter_rms"]
        self.assertLess(j_sm, 0.35 * j_raw)

    def test_external_gnm_params_npz_loader_and_refusals(self):
        n_f = 24
        expr = np.zeros((n_f, 68), dtype=np.float32)
        expr[:, OXR_IDX["JawDrop"]] = np.linspace(0.0, 0.6, n_f)
        expr[12, OXR_IDX["EyesClosedL"]] = 1.0
        rot = np.zeros((n_f, 4, 3), dtype=np.float32)
        rot[:, 2, 1] = 0.15  # left eye yaw
        rot[:, 3, 1] = 0.15  # right eye yaw
        rot[:, 1, 1] = 0.25  # head yaw
        with tempfile.TemporaryDirectory() as tmp:
            p_ok = Path(tmp) / "gnm_fit.npz"
            np.savez(p_ok, expression=expr, rotations=rot, fps=np.array(24.0))
            loaded = load_external_gnm_params_npz(p_ok)
            self.assertEqual(loaded["frames"], n_f)
            self.assertAlmostEqual(loaded["fps"], 24.0)
            self.assertEqual(loaded["oxr68"].shape, (n_f, 68))
            self.assertEqual(loaded["gaze"].shape, (n_f, 2, 2))
            self.assertEqual(loaded["head_rot_bl"].shape, (n_f, 3, 3))
            self.assertAlmostEqual(float(loaded["gaze"][0, 0, 0]), 0.15, places=3)

            # Unmapped 383-dim GNM head expression without names fails cleanly with guidance
            p_bad = Path(tmp) / "gnm_383.npz"
            np.savez(p_bad, expression=np.zeros((10, 383), dtype=np.float32))
            with self.assertRaisesRegex(ValueError, "68 OpenXR"):
                load_external_gnm_params_npz(p_bad)

            # Symlink refused
            p_sym = Path(tmp) / "sym.npz"
            p_sym.symlink_to(p_ok)
            with self.assertRaises(ValueError):
                load_external_gnm_params_npz(p_sym)

    def test_face_rig_capture_adaptive_mode_preserves_blinks_better_than_gaussian(self):
        rng = np.random.default_rng(19)
        n_f = 90
        rows = ["time,browInnerUp,eyeBlinkLeft"]
        for i in range(n_f):
            t_s = i / 30.0
            brow = float(np.clip(0.2 + rng.normal(0.0, 0.02), 0.0, 1.0))
            blink = 1.0 if i == 45 else (0.55 if i in (44, 46) else float(np.clip(abs(rng.normal(0.0, 0.01)), 0.0, 1.0)))
            rows.append(f"{t_s:.5f},{brow:.5f},{blink:.5f}")
        take = capture.read("\n".join(rows) + "\n")
        c_adapt = capture.curves(take, 30.0, smoothing=0.025, tolerance=0.0, smoothing_mode="ADAPTIVE")
        c_gauss = capture.curves(take, 30.0, smoothing=0.06, tolerance=0.0, smoothing_mode="GAUSSIAN")
        c_raw = capture.curves(take, 30.0, smoothing=0.0, tolerance=0.0)

        # Adaptive keeps blink peak >= 0.95 (sharper than strong uniform Gaussian!) while crushing brow jitter
        self.assertGreaterEqual(float(c_adapt["eyeBlinkLeft"][1].max()), 0.95)
        self.assertGreater(float(c_adapt["eyeBlinkLeft"][1].max()), float(c_gauss["eyeBlinkLeft"][1].max()) + 0.15)
        j_raw_brow = measure_face_jitter({"browInnerUp": c_raw["browInnerUp"][1]})["jitter_rms"]
        j_ad_brow = measure_face_jitter({"browInnerUp": c_adapt["browInnerUp"][1]})["jitter_rms"]
        self.assertLess(j_ad_brow, 0.25 * j_raw_brow)

    def test_schemas_cards_and_discovery_parity(self):
        self.assertIn("FACE_ADAPTIVE", CLEAN_MODES)
        self.assertIn("face_smoothing", VIDEO_ALLOWED_ARGS)
        self.assertIn("face_smoothing_strength", VIDEO_ALLOWED_ARGS)
        self.assertIsNone(validate_video_args({"filepath": "a.mp4", "face_smoothing": "ADAPTIVE", "face_smoothing_strength": 0.9}))

        op_stab = validate_operation({
            "kind": "gnm_head_studio",
            "target": SCENE,
            "parameters": {"operation": "STABILIZE_FACE", "head_name": "Angelo_GNM_Head", "smoothing": "ADAPTIVE", "smoothing_strength": 0.9},
        })
        self.assertEqual(op_stab["parameters"]["operation"], "STABILIZE_FACE")

        op_npz = validate_operation({
            "kind": "gnm_head_studio",
            "target": SCENE,
            "parameters": {"operation": "VIDEO_FACE_CAPTURE", "params_npz_path": "take.npz", "smoothing": "STRONG"},
        })
        self.assertEqual(op_npz["parameters"]["smoothing"], "STRONG")

        op_cl = validate_operation({
            "kind": "mocap_studio_ops",
            "target": SCENE,
            "parameters": {"operation": "CLEAN", "args": {"mode": "FACE_ADAPTIVE", "face_preset": "ADAPTIVE", "face_strength": 1.0}},
        })
        self.assertEqual(op_cl["parameters"]["args"]["mode"], "FACE_ADAPTIVE")

        # Feature guide, synonyms, catalog aliases, and studio manifest parity
        guide_ids = {g.id for g in feature_guide.GUIDES}
        self.assertIn("face_temporal_smooth", guide_ids)
        self.assertIn("face_jitter", agent_discovery_guides_v410.V410_FEATURE_SYNONYMS)
        self.assertIn("gnm_jitter", agent_catalog_data_v410.V410_ACTION_ALIASES)
        by_id = {s.id: s for s in V400_STUDIO_EXTENSIONS}
        self.assertIn("face jitter", by_id["gnm_head"].keywords)
        self.assertIn("face jitter", by_id["mocap_studio"].keywords)

        # Character Studio & Animator Pack card wiring
        src = _FakeCharSource()
        card = cs_card.CharStudioCard(src)
        card.act("toggle_head", None, _FakeHost())
        card.act("gnm_stabilize_face", None, _FakeHost())
        self.assertEqual(src.calls[-1][0], "gnm_stabilize_face")
        card.act("gnm_toggle_face_raw", None, _FakeHost())
        self.assertEqual(src.calls[-1][0], "gnm_toggle_face_raw")
        card.act("gnm_revert_face", None, _FakeHost())
        self.assertEqual(src.calls[-1][0], "gnm_revert_face")
        self.assertIn("REVERT_FACE", CLEAN_MODES)
        self.assertIn("mocap_clean_face", ap_card.AnimatorPackCard.scene_actions)
        self.assertIn("mocap_face_toggle_raw", ap_card.AnimatorPackCard.scene_actions)
        self.assertIn("mocap_face_revert", ap_card.AnimatorPackCard.scene_actions)

    def test_high_fps_gating_nyquist_blinks_gaze_and_eye_quats(self):
        rng = np.random.default_rng(2026)
        for fps in (24.0, 25.0, 30.0, 60.0, 120.0):
            n_f = int(round(fps * 4.0))
            alt = np.where(np.arange(n_f) % 2 == 0, 0.04, -0.04)
            brow = np.clip(0.30 + alt, 0.0, 1.0)
            blink = np.clip(0.02 + rng.normal(0.0, 0.012, size=n_f), 0.0, 1.0)
            p = n_f // 2
            span = max(1, int(round(fps / 30.0)))
            blink[p] = 1.0
            for d in range(1, span + 1):
                if p - d >= 0:
                    blink[p - d] = 0.65
                if p + d < n_f:
                    blink[p + d] = 0.65

            curves = {"InnerBrowRaiserL": brow, "EyesClosedL": blink}
            sm, _ = stabilize_face_curves(curves, fps=fps, preset="ADAPTIVE")
            self.assertLess(float(np.std(sm["InnerBrowRaiserL"][10:-10])), 0.004, f"fps={fps}")
            cmp_st = compare_face_jitter(curves, sm)
            self.assertEqual(cmp_st["blink_peaks_preserved"], cmp_st["blink_peaks_total"], f"fps={fps}: {cmp_st}")
            self.assertEqual(cmp_st["max_blink_peak_drift_frames"], 0, f"fps={fps}")
            self.assertGreaterEqual(float(sm["EyesClosedL"][p]), 0.94, f"fps={fps}")

            # Gaze & eye quaternion idle stabilization scales across 24..120 fps
            gaze_gt = np.zeros((n_f, 2, 2), dtype=np.float64)
            gaze_gt[p:, :, 0] = math.radians(15.0)
            gaze_n = gaze_gt + rng.normal(0.0, math.radians(0.45), size=gaze_gt.shape)
            gaze_s = stabilize_gaze_rad(gaze_n, fps=fps, preset="ADAPTIVE")
            self.assertLess(float(np.std(gaze_s[10:p - 5, 0, 0])), 0.60 * float(np.std(gaze_n[10:p - 5, 0, 0])), f"fps={fps}")
            self.assertLess(
                measure_face_jitter({"g": gaze_s[10:p - 5, 0, 0]})["jitter_rms"],
                0.25 * measure_face_jitter({"g": gaze_n[10:p - 5, 0, 0]})["jitter_rms"],
                f"fps={fps}",
            )
            self.assertGreater(float(gaze_s[p + 1, 0, 0]), math.radians(12.5), f"fps={fps}")

            q_raw = np.stack([rotvec_to_q(np.array((0.0, 0.0, gaze_n[i, 0, 0]))) for i in range(n_f)], axis=0)
            q_clean = stabilize_eye_quaternions(q_raw, fps=fps, preset="ADAPTIVE")
            ang_b = np.rad2deg(2.0 * np.arccos(np.clip(np.abs(q_raw[10:p - 5, 0]), 0.0, 1.0)))
            ang_a = np.rad2deg(2.0 * np.arccos(np.clip(np.abs(q_clean[10:p - 5, 0]), 0.0, 1.0)))
            self.assertLess(float(np.std(ang_a)), 0.60 * float(np.std(ang_b)), f"fps={fps}")

    def test_head_quaternion_hemisphere_dropout_slerp_and_shot_cut(self):
        # 1. 179 deg -> dropout -> -179 deg crosses +/-180 cleanly via shortest-arc SLERP (zero flip!)
        n_f = 30
        yaws = np.deg2rad(np.concatenate([np.full(12, 179.0), np.zeros(4), np.full(14, -179.0)]))
        q_in = np.stack([rotvec_to_q(np.array((0.0, 0.0, y))) for y in yaws], axis=0)
        q_in[16:] = -q_in[16:]  # Opposite quaternion hemisphere sign!
        valid = np.ones(n_f, dtype=bool)
        valid[12:16] = False
        q_out = stabilize_head_quaternions(q_in, valid=valid, fps=30.0, preset="ADAPTIVE")
        for idx in range(n_f):
            R = q_to_matrix(q_out[idx])
            yaw_deg = abs(math.degrees(math.atan2(R[1, 0], R[0, 0])))
            self.assertGreater(yaw_deg, 177.0, f"Flip at frame {idx}: {yaw_deg}")

        # 2. 0 deg -> 45 deg shot cut stays crisp with zero bleed across the cut
        yaws_cut = np.deg2rad(np.concatenate([np.zeros(20), np.full(20, 45.0)]))
        q_cut = np.stack([rotvec_to_q(np.array((0.0, 0.0, y))) for y in yaws_cut], axis=0)
        q_cut_out = stabilize_head_quaternions(q_cut, fps=30.0, preset="ADAPTIVE")
        for idx in (18, 19):
            R = q_to_matrix(q_cut_out[idx])
            self.assertAlmostEqual(math.degrees(math.atan2(R[1, 0], R[0, 0])), 0.0, delta=0.5)
        for idx in (20, 21):
            R = q_to_matrix(q_cut_out[idx])
            self.assertAlmostEqual(math.degrees(math.atan2(R[1, 0], R[0, 0])), 45.0, delta=0.5)

        # 3. Malformed quaternion shapes fail fast with ValueError
        with self.assertRaises(ValueError):
            stabilize_head_quaternions(np.zeros((10, 3), dtype=np.float64))
        with self.assertRaises(ValueError):
            stabilize_eye_quaternions(np.zeros((10, 3), dtype=np.float64))

    def test_plateau_blinks_vrm_mmd_classes_dropouts_and_strict_presets(self):
        # 1. Flat-top plateau blink [0, 0, 1, 1, 0, 0] counts as 1 blink with 0 drift and +0.0%
        plateau = np.array([0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0], dtype=np.float64)
        st = compare_face_jitter({"EyesClosedL": plateau}, {"EyesClosedL": plateau})
        self.assertEqual(st["blink_peaks_total"], 1)
        self.assertEqual(st["blink_peaks_preserved"], 1)
        self.assertEqual(st["max_blink_peak_drift_frames"], 0)
        self.assertEqual(st["jitter_reduction_pct"], 0.0)
        self.assertFalse(math.copysign(1.0, st["jitter_reduction_pct"]) < 0.0)

        # 2. Short low-confidence dropout gap repair on JawDrop
        jaw = np.full(30, 0.6, dtype=np.float64)
        jaw[14:16] = 0.0
        conf = np.ones(30, dtype=np.float64)
        conf[14:16] = 0.0
        sm_j, _ = stabilize_face_curves({"JawDrop": jaw}, fps=30.0, preset="ADAPTIVE", confidence=conf)
        self.assertGreater(float(sm_j["JawDrop"][14]), 0.50)
        self.assertGreater(float(sm_j["JawDrop"][15]), 0.50)

        # 3. VRM / VRoid / VRChat / MMD / GENERIC classification
        self.assertEqual(classify_face_channel("Fcl_EYE_Close_L"), "BLINK_L")
        self.assertEqual(classify_face_channel("Fcl_EYE_Close_R"), "BLINK_R")
        self.assertEqual(classify_face_channel("Wink_L"), "BLINK_L")
        self.assertEqual(classify_face_channel("Fcl_MTH_A"), "MOUTH")
        self.assertEqual(classify_face_channel("vrc.v_aa"), "MOUTH")
        self.assertEqual(classify_face_channel("まばたき"), "BLINK_BOTH")
        self.assertEqual(classify_face_channel("あ"), "MOUTH")
        self.assertEqual(classify_face_channel("custom_slider_42"), "GENERIC")

        # 4. Strict preset resolution (SUBTLE alias, OFF alias, invalid preset raises ValueError)
        sm_sub, _ = stabilize_face_curves({"JawDrop": jaw}, fps=30.0, preset="SUBTLE")
        sm_lgt, _ = stabilize_face_curves({"JawDrop": jaw}, fps=30.0, preset="LIGHT")
        np.testing.assert_allclose(sm_sub["JawDrop"], sm_lgt["JawDrop"])
        sm_off, _ = stabilize_face_curves({"JawDrop": jaw}, fps=30.0, preset="OFF")
        np.testing.assert_array_equal(sm_off["JawDrop"], jaw)
        with self.assertRaises(ValueError):
            stabilize_face_curves({"JawDrop": jaw}, fps=30.0, preset="NOT_A_REAL_PRESET")

    def test_hardened_npz_loader_corrupt_bytes_duplicates_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Corrupt non-zip file fails cleanly
            p_corrupt = Path(tmp) / "corrupt.npz"
            p_corrupt.write_bytes(b"not a valid npz archive at all")
            with self.assertRaises(Exception):
                load_external_gnm_params_npz(p_corrupt)

            # 2. Byte-string expression_names, non-finite values, and invalid fps emit warnings
            expr = np.zeros((8, 2), dtype=np.float32)
            expr[2, 0] = np.nan
            expr[3, 1] = 0.8
            names = np.array([b"JawDrop", b"EyesClosedL"])
            p_bytes = Path(tmp) / "bytes_names.npz"
            np.savez(p_bytes, expression=expr, expression_names=names, fps=np.array(-5.0))
            loaded = load_external_gnm_params_npz(p_bytes)
            self.assertAlmostEqual(loaded["fps"], 30.0)
            self.assertTrue(np.all(np.isfinite(loaded["oxr68"])))
            self.assertAlmostEqual(float(loaded["oxr68"][3, OXR_IDX["EyesClosedL"]]), 0.8, places=4)
            self.assertTrue(loaded.get("warnings"))

            # 3. Duplicate canonical expression names refused
            p_dup = Path(tmp) / "dup_names.npz"
            np.savez(p_dup, expression=np.zeros((6, 2), dtype=np.float32), expression_names=np.array(["JawDrop", "jaw_drop"]))
            with self.assertRaisesRegex(ValueError, "[Dd]uplicate"):
                load_external_gnm_params_npz(p_dup)

            # 4. Invalid joint rotation array cardinality refused
            p_badrot = Path(tmp) / "bad_rot.npz"
            np.savez(p_badrot, expression=np.zeros((6, 68), dtype=np.float32), rotations=np.zeros((6, 2, 3), dtype=np.float32))
            with self.assertRaises(ValueError):
                load_external_gnm_params_npz(p_badrot)

            # 5. Frame cap trims gracefully with warning
            p_many = Path(tmp) / "many.npz"
            np.savez(p_many, expression=np.zeros((40, 68), dtype=np.float32))
            trimmed = load_external_gnm_params_npz(p_many, max_frames=20)
            self.assertEqual(trimmed["frames"], 20)
            self.assertTrue(any("Trimmed" in w for w in (trimmed.get("warnings") or ())))

    def test_face_rig_capture_60_to_30_blink_retention_and_monotonic_smoothing(self):
        rng = np.random.default_rng(77)
        n_f = 120  # 2 seconds at 60 fps
        rows = ["time,browInnerUp,eyeBlinkLeft"]
        for i in range(n_f):
            t_s = i / 60.0
            brow = float(np.clip(0.25 + rng.normal(0.0, 0.025), 0.0, 1.0))
            # Single-frame blink spike at 60 fps odd index (between 30 fps sample points!)
            blink = 1.0 if i == 61 else (0.45 if i in (60, 62) else float(np.clip(abs(rng.normal(0.0, 0.01)), 0.0, 1.0)))
            rows.append(f"{t_s:.5f},{brow:.5f},{blink:.5f}")
        take = capture.read("\n".join(rows) + "\n")
        c30 = capture.curves(take, 30.0, smoothing=0.02, tolerance=0.0, smoothing_mode="ADAPTIVE")
        self.assertGreaterEqual(float(c30["eyeBlinkLeft"][1].max()), 0.85)

        # Monotonic smoothing strength: higher smoothing seconds => lower brow jitter
        c_lo = capture.curves(take, 30.0, smoothing=0.008, tolerance=0.0, smoothing_mode="ADAPTIVE")
        c_hi = capture.curves(take, 30.0, smoothing=0.060, tolerance=0.0, smoothing_mode="ADAPTIVE")
        j_lo = measure_face_jitter({"browInnerUp": c_lo["browInnerUp"][1]})["jitter_rms"]
        j_hi = measure_face_jitter({"browInnerUp": c_hi["browInnerUp"][1]})["jitter_rms"]
        self.assertLess(j_hi, j_lo)

    def test_natural_language_discovery_and_compact_live_receipts(self):
        from angelo_agent import agent_catalog_ux, agent_discovery_guides, external_direct_format

        for q in ("face smoothing", "stabilize face animation", "remove jitter from my face", "params_npz_path"):
            f_res = agent_discovery_guides.search_feature_catalog(q, limit=3)
            self.assertTrue(f_res["matches"], q)
            self.assertEqual(f_res["matches"][0]["id"], "face_temporal_smooth", f"query={q!r}: {f_res['matches']}")
            # Routing tree for both studios fits inside truncated compact agent string (360 chars)
            ag = f_res["matches"][0]["agent"]
            self.assertIn("gnm_head_studio", ag)
            self.assertIn("mocap_studio_ops", ag)

            a_res = agent_catalog_ux.search_action_catalog(q, limit=4)
            top_kinds = [m["kind"] for m in a_res["matches"][:2]]
            self.assertTrue(
                "gnm_head_studio" in top_kinds or "mocap_studio_ops" in top_kinds,
                f"query={q!r} top={top_kinds}",
            )

        # Compact live receipt preserves face_metrics and priority telemetry even past 8 keys & with 0 values
        verbose_row = {
            "kind": "gnm_head_studio",
            "ok": True,
            "elapsed_ms": 14.2,
            "details": {
                "head_name": "FaceHero",
                "k1": "a", "k2": "b", "k3": "c", "k4": "d", "k5": "e", "k6": "f", "k7": "g", "k8": "h",
                "jitter_reduction_pct": 84.51234,
                "blink_peaks_total": 3,
                "blink_peaks_preserved": 3,
                "max_blink_peak_drift_frames": 0,
                "eye_bones_smoothed": 2,
                "raw_action": "FaceHero_Raw",
                "can_revert": True,
                "face_metrics": {"jitter_before": 0.015, "jitter_after": 0.002, "max_blink_peak_drift_frames": 0},
            },
        }
        compact = external_direct_format._compact_live_receipt_row(verbose_row)
        cd = compact["details"]
        self.assertEqual(cd["jitter_reduction_pct"], 84.5123)
        self.assertEqual(cd["blink_peaks_preserved"], 3)
        self.assertEqual(cd["max_blink_peak_drift_frames"], 0)
        self.assertEqual(cd["eye_bones_smoothed"], 2)
        self.assertEqual(cd["raw_action"], "FaceHero_Raw")
        self.assertTrue(cd["can_revert"])
        self.assertIn("face_metrics", cd)
        self.assertEqual(cd["face_metrics"]["max_blink_peak_drift_frames"], 0)


if __name__ == "__main__":
    unittest.main()
