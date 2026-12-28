# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 VFX Shot Studio (all 6 pure-native cross-platform pillars)."""

import suite_isolation  # noqa: F401

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
TEST_DIR = Path(__file__).resolve().parent
for _p in (str(ADDON_PARENT), str(TEST_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card,
    action_v400_registry,
    agent_catalog_examples,
)
from angelo_agent.studios.vfx_shot import (  # noqa: E402
    color_math,
    comp_bridge_emit,
    lens_stmap_math,
    lookdev_hdri_math,
    plate_grain_math,
    projection_dailies,
    spec as vfx_spec,
)
import test_native_color_spaces  # noqa: E402


class VfxPillar1ColorAndMacbethTests(unittest.TestCase):
    def test_macbeth_24_calibration_recovers_exact_3x3_matrix(self):
        ref = np.asarray(color_math.MACBETH_24_LINEAR_SRGB, dtype=np.float64)
        self.assertEqual(ref.shape, (24, 3))
        cast = np.array([
            [0.82, 0.06, -0.02],
            [0.04, 1.12, 0.03],
            [-0.01, 0.05, 0.78],
        ], dtype=np.float64)
        observed = np.clip(ref @ cast.T, 1e-4, 10.0)
        sol = color_math.solve_macbeth_calibration(observed, ridge=1e-9)
        self.assertEqual(sol["patch_count"], 24)
        self.assertLess(sol["rms_after"], 1e-3)
        self.assertLess(sol["rms_after"], sol["rms_before"] * 0.05)
        M = np.asarray(sol["matrix_3x3"], dtype=np.float64)
        recovered = observed @ M.T
        self.assertLess(float(np.max(np.abs(recovered - ref))), 3e-3)

    def test_macbeth_grid_sampler_asc_cdl_cube_lut_and_texture_role_classifier(self):
        img = np.zeros((80, 120, 3), dtype=np.float64)
        ref = np.asarray(color_math.MACBETH_24_LINEAR_SRGB, dtype=np.float64)
        for r in range(4):
            for c in range(6):
                y0, y1 = r * 20, (r + 1) * 20
                x0, x1 = c * 20, (c + 1) * 20
                img[y0:y1, x0:x1, :] = ref[r * 6 + c]
        sampled = color_math.sample_macbeth_grid_from_image(
            img, [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        )
        self.assertEqual(sampled.shape, (24, 3))
        self.assertLess(float(np.max(np.abs(sampled - ref))), 1e-6)

        # ASC CDL exactness: slope * x + offset, power, saturation.
        rgb = np.array([[0.25, 0.5, 0.75]], dtype=np.float64)
        graded = color_math.apply_asc_cdl(rgb, slope=(1.2, 1.0, 0.8), offset=(0.05, 0.0, -0.05), power=(1.0, 1.0, 1.0), saturation=1.0)
        np.testing.assert_allclose(graded[0], [0.35, 0.5, 0.55], atol=1e-6)

        # Valid 2x2x2 .cube 3D LUT header parsing, real trilinear evaluation + truncated LUT refusal.
        with tempfile.TemporaryDirectory() as tmp:
            lut = Path(tmp) / "show_look.cube"
            rows = "\n".join(f"{r * 0.5} {g * 0.8} {b * 1.0}" for b in (0, 1) for g in (0, 1) for r in (0, 1))
            lut.write_text(
                f'TITLE "Show Rec709"\nLUT_3D_SIZE 2\nDOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n{rows}\n',
                encoding="utf-8",
            )
            info = color_math.parse_cube_lut_header(lut)
            self.assertEqual(info["title"], "Show Rec709")
            self.assertEqual(info["kind"], "3D")
            self.assertEqual(info["size"], 2)
            self.assertEqual(info["entries"], 8)
            eval_rgb, _meta = color_math.apply_cube_lut(np.array([[0.5, 0.5, 0.5]]), lut)
            np.testing.assert_allclose(eval_rgb[0], [0.25, 0.40, 0.50], atol=1e-6)

            bad_lut = Path(tmp) / "truncated.cube"
            bad_lut.write_text("LUT_3D_SIZE 33\n0 0 0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                color_math.parse_cube_lut_header(bad_lut)

        # Data vs color texture role classifier (zero false positives on substrings like platform/storm/metal albedo!).
        self.assertEqual(color_math.classify_texture_role("hero_normal_4k.png", ())[0], "data")
        self.assertEqual(color_math.classify_texture_role("metal_roughness.exr", ())[0], "data")
        self.assertEqual(color_math.classify_texture_role("tex_01.png", ("roughness",))[0], "data")
        self.assertEqual(color_math.classify_texture_role("hero_albedo.png", ("base color",))[0], "color")
        self.assertEqual(color_math.classify_texture_role("platform.png", ())[0], "color")
        self.assertEqual(color_math.classify_texture_role("storm.png", ())[0], "color")
        self.assertEqual(color_math.classify_texture_role("rusty_metal_02_diff_4k.jpg", ())[0], "color")
        self.assertEqual(color_math.classify_texture_role("brushed_metal.png", ("base color", "roughness"))[0], "color")

        # 6-neutral patch Macbeth calibration + zero EV bias check (exp_gain * wb == ch_gains).
        neut_ref = ref[18:24]
        neut_obs = neut_ref * np.array([[0.5, 0.5, 0.5]])
        sol6 = color_math.solve_macbeth_calibration(neut_obs)
        self.assertEqual(sol6["patch_count"], 6)
        self.assertAlmostEqual(sol6["exposure_ev"], 1.0, places=4)
        np.testing.assert_allclose(
            np.asarray(sol6["wb_gains"]) * sol6["exposure_gain"],
            sol6["channel_gains"],
            atol=1e-4,
        )
        with self.assertRaises(ValueError):
            color_math.solve_macbeth_calibration(ref[:10])  # Ambiguous count without explicit reference_rgb!

        # Perspective-tilted homography grid sampling recovers all 24 patches accurately.
        h_img, w_img = 160, 240
        tilted_corners = [(0.12, 0.08), (0.86, 0.16), (0.94, 0.90), (0.06, 0.84)]
        H = color_math._solve_homography_unit_to_quad(tilted_corners)
        H_inv = np.linalg.inv(H)
        persp_img = np.zeros((h_img, w_img, 3), dtype=np.float64)
        for py in range(h_img):
            for px in range(w_img):
                v_n = py / float(h_img - 1)
                u_n = px / float(w_img - 1)
                q = H_inv @ np.array([u_n, v_n, 1.0])
                su, sv = q[0] / q[2], q[1] / q[2]
                if 0.0 <= su < 1.0 and 0.0 <= sv < 1.0:
                    c = min(5, int(su * 6.0))
                    r = min(3, int(sv * 4.0))
                    persp_img[py, px] = ref[r * 6 + c]
        sampled_persp = color_math.sample_macbeth_grid_from_image(persp_img, tilted_corners)
        self.assertLess(float(np.max(np.abs(sampled_persp - ref))), 1e-6)


class VfxPillar2OverscanLensStmapCameraTests(unittest.TestCase):
    def test_overscan_preserves_exact_fov_and_exr_display_window(self):
        geom = lens_stmap_math.compute_overscan_geometry(1920, 1080, 36.0, 10.0)
        self.assertEqual(geom["overscan_width"] % 2, 0)
        self.assertEqual(geom["overscan_height"] % 2, 0)
        self.assertGreater(geom["overscan_width"], 1920)
        self.assertAlmostEqual(
            geom["overscan_sensor_mm"] / 36.0,
            geom["overscan_width"] / 1920.0,
            places=6,
        )
        dw = geom["display_window"]
        self.assertEqual(dw[2] - dw[0] + 1, 1920)
        self.assertEqual(dw[3] - dw[1] + 1, 1080)

        # Sensor-fit VERTICAL, lens shift compensation, and ortho_scale scaling.
        geom_v = lens_stmap_math.compute_overscan_geometry(
            1080, 1920, 36.0, 10.0, base_sensor_h_mm=24.0, sensor_fit="VERTICAL",
            shift_x=0.1, shift_y=-0.05, ortho_scale=6.0,
        )
        self.assertTrue(geom_v["is_vertical_fit"])
        self.assertAlmostEqual(geom_v["overscan_sensor_h_mm"] / 24.0, geom_v["overscan_height"] / 1920.0, places=5)
        self.assertAlmostEqual(geom_v["overscan_shift"][0], 0.1 / geom_v["scale_y"], places=5)
        self.assertAlmostEqual(geom_v["overscan_ortho_scale"], 6.0 * geom_v["scale_y"], places=4)

        # Aspect-preserving verification grid & extreme fold-over detection.
        rt_fold = lens_stmap_math.verify_stmap_roundtrip(1920, 1080, k1=-0.65, overscan_percent=10.0)
        self.assertTrue(rt_fold["foldover_detected"])
        self.assertFalse(rt_fold["passed"])
        self.assertNotEqual(rt_fold["verification_grid"][0], rt_fold["verification_grid"][1])

    def test_brown_conrady_lens_grid_solver_and_stmap_roundtrip_under_half_pixel(self):
        w, h = 1920, 1080
        true_k1, true_k2, true_p1, true_p2 = -0.14, 0.032, 0.0018, -0.0012
        xs = np.linspace(160.0, w - 160.0, 11)
        ys = np.linspace(120.0, h - 120.0, 8)
        gx, gy = np.meshgrid(xs, ys)
        ideal_pts = np.stack([gx.ravel(), gy.ravel()], axis=-1)
        cx, cy = w * 0.5, h * 0.5
        s = max(w, h) * 0.5
        xn = (ideal_pts[:, 0] - cx) / s
        yn = (ideal_pts[:, 1] - cy) / s
        xd, yd = lens_stmap_math.distort_normalized(xn, yn, true_k1, true_k2, true_p1, true_p2)
        obs_pts = np.stack([xd * s + cx, yd * s + cy], axis=-1)

        sol = lens_stmap_math.solve_lens_grid_distortion(obs_pts, ideal_pts, w, h, iterations=25)
        self.assertEqual(sol["point_count"], len(ideal_pts))
        self.assertLess(sol["rms_error_px"], 0.05)
        self.assertAlmostEqual(sol["k1"], true_k1, places=3)
        self.assertAlmostEqual(sol["k2"], true_k2, places=3)
        self.assertAlmostEqual(sol["p1"], true_p1, places=3)
        self.assertAlmostEqual(sol["p2"], true_p2, places=3)

        # Under-sized overscan (10%) on strong barrel lens (k1=-0.14) flags recommended_overscan_needed!
        rt_tight = lens_stmap_math.verify_stmap_roundtrip(
            128, 72, k1=true_k1, k2=true_k2, p1=true_p1, p2=true_p2, overscan_percent=10.0,
        )
        self.assertTrue(rt_tight["recommended_overscan_needed"])
        # Proper overscan (18%) achieves full 100% coverage & sub-pixel round-trip accuracy.
        rt = lens_stmap_math.verify_stmap_roundtrip(
            128, 72, k1=true_k1, k2=true_k2, p1=true_p1, p2=true_p2, overscan_percent=18.0,
        )
        self.assertTrue(rt["passed"], rt)
        self.assertGreaterEqual(rt["overscan_coverage_pct"], 99.5)
        self.assertLess(rt["mean_roundtrip_error_px"], 0.25)
        self.assertLess(rt["max_roundtrip_error_px"], 0.75)

        # Write float32 OpenEXR STMap and verify OpenEXR magic header (0x76 0x2f 0x31 0x01).
        undist, redist, _ov = lens_stmap_math.build_stmap_pair(
            64, 36, k1=true_k1, k2=true_k2, p1=true_p1, p2=true_p2, overscan_percent=5.0,
        )
        self.assertEqual(undist.dtype, np.float32)
        self.assertEqual(redist.dtype, np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            exr_path = Path(tmp) / "test_stmap.exr"
            res = lens_stmap_math.write_float32_exr(exr_path, undist, metadata={"angelo_stmap": "undistort"})
            self.assertGreater(res["bytes"], 100)
            self.assertTrue(exr_path.is_file())
            self.assertEqual(exr_path.read_bytes()[:4], b"\x76\x2f\x31\x01")

    def test_dcc_camera_coordinate_conversion_z_up_to_y_up(self):
        # Blender camera at (1, -5, 2) looking along +Y (Euler X=90 deg).
        mat = np.array([
            [1.0, 0.0, 0.0, 1.0],
            [0.0, 0.0, -1.0, -5.0],
            [0.0, 1.0, 0.0, 2.0],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        nuke = lens_stmap_math.convert_camera_transform_for_dcc(mat, "NUKE")
        maya = lens_stmap_math.convert_camera_transform_for_dcc(mat, "MAYA")
        np.testing.assert_allclose(nuke["translation"], [1.0, 2.0, 5.0], atol=1e-5)
        np.testing.assert_allclose(maya["translation"], [100.0, 200.0, 500.0], atol=1e-4)
        np.testing.assert_allclose(nuke["rotation_zxy_deg"], [0.0, 0.0, 0.0], atol=1e-4)

        # Exact vertical FOV for 50mm lens on 36x24 sensor at 16:9 (1920x1080) == 22.8952 deg.
        vfov = lens_stmap_math.compute_vertical_fov_deg(50.0, 36.0, 24.0, 1920, 1080)
        self.assertAlmostEqual(vfov, 22.8952, places=3)

        # Combined-angle Nuke ZXY rotation round-trip: R = Ry(ry) @ Rx(rx) @ Rz(rz).
        import math
        rx_t, ry_t, rz_t = math.radians(20.0), math.radians(30.0), math.radians(15.0)
        Rx = np.array([[1, 0, 0], [0, math.cos(rx_t), -math.sin(rx_t)], [0, math.sin(rx_t), math.cos(rx_t)]])
        Ry = np.array([[math.cos(ry_t), 0, math.sin(ry_t)], [0, 1, 0], [-math.sin(ry_t), 0, math.cos(ry_t)]])
        Rz = np.array([[math.cos(rz_t), -math.sin(rz_t), 0], [math.sin(rz_t), math.cos(rz_t), 0], [0, 0, 1]])
        R_nuke = Ry @ Rx @ Rz
        # Map back to Blender Z-up: c_basis^T @ R_nuke
        c_basis = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=np.float64)
        M_bl = np.eye(4)
        M_bl[:3, :3] = c_basis.T @ R_nuke
        conv = lens_stmap_math.convert_camera_transform_for_dcc(M_bl, "NUKE")
        np.testing.assert_allclose(conv["rotation_zxy_deg"], [20.0, 30.0, 15.0], atol=1e-4)

        # After Effects left-handed -Y up basis check.
        ae = lens_stmap_math.convert_camera_transform_for_dcc(mat, "AFTER_EFFECTS")
        self.assertEqual(ae["handedness"], "LEFT")
        self.assertEqual(ae["up_axis"], "-Y")
        np.testing.assert_allclose(ae["translation"], [100.0, -200.0, 500.0], atol=1e-4)


class VfxPillar3LookdevHdriTests(unittest.TestCase):
    def test_clipped_hdri_sun_extraction_and_hotspot_suppression(self):
        h, w = 64, 128
        env = np.full((h, w, 3), 0.25, dtype=np.float32)
        # Blender images are bottom-up: row 46..50 is upper hemisphere (+Z, ~+45 deg elevation).
        env[46:51, 30:35, :] = 250.0
        unclipped, rep = lookdev_hdri_math.analyze_and_unclip_hdri(env, clip_threshold=10.0, sun_boost=6.0)
        self.assertTrue(rep["detected_clipped"])
        self.assertGreater(rep["sun_direction"][2], 0.5)  # Upper hemisphere (+Z)
        self.assertGreater(rep["sun_energy"], 1.0)
        self.assertEqual(unclipped.shape, env.shape)
        self.assertLess(float(np.max(unclipped)), 20.0)

        layout = lookdev_hdri_math.lookdev_rig_layout(0.12, 1.5, focal_mm=85.0, sensor_width_mm=36.0, aspect=16.0 / 9.0)
        self.assertAlmostEqual(layout["grey_18_albedo"], 0.18, places=6)
        self.assertLess(layout["radius"], 0.12)  # Auto-clamped inside 85mm telephoto frustum!
        self.assertIn("chrome_mirror_pos", layout)
        self.assertIn("chrome_real_pos", layout)
        self.assertIn("macbeth_pos", layout)

        # Cycles azimuth sign check (projection.h: u = 0.5 - atan2(y, x)/(2*pi)):
        # u = 0.25 -> phi = +pi/2 -> dir = (0, +1, 0) (+Y!).
        env_q = np.full((64, 128, 3), 0.1, dtype=np.float32)
        env_q[31:33, 31:33, :] = 100.0  # u ≈ 0.25, v ≈ 0.5 -> +Y equator
        _u, rep_q = lookdev_hdri_math.analyze_and_unclip_hdri(env_q, clip_threshold=10.0)
        self.assertGreater(rep_q["sun_direction"][1], 0.9)
        self.assertAlmostEqual(rep_q["sun_direction"][0], 0.0, places=1)

        # Two separated lamps (at u=0.33 and u=0.67): connected-component extraction MUST pick the brighter lamp,
        # NEVER average them into a phantom sun at u=0.5 (phi=0)!
        env_two = np.full((64, 128, 3), 0.1, dtype=np.float32)
        env_two[40:44, 40:44, :] = 200.0  # Brighter lamp at +60 deg
        env_two[40:44, 84:88, :] = 140.0  # Second lamp at -60 deg
        _u2, rep_two = lookdev_hdri_math.analyze_and_unclip_hdri(env_two, clip_threshold=10.0)
        self.assertGreater(abs(rep_two["sun_azimuth_deg"]), 40.0, rep_two)


class VfxPillar4PlateIntegrationAndGrainTests(unittest.TestCase):
    def test_shadow_catcher_pro_zero_background_brightening_invariant(self):
        h, w = 32, 32
        plate = np.full((h, w, 3), [0.35, 0.42, 0.50], dtype=np.float32)
        cg_rgba = np.zeros((h, w, 4), dtype=np.float32)
        shadow_ratio = np.ones((h, w, 3), dtype=np.float32)
        shadow_ratio[8:24, 8:24, :] = 0.4
        comp = plate_grain_math.compose_shadow_catcher_pro(
            plate, cg_rgba, shadow_ratio,
            ao_pass=np.ones((h, w, 3), dtype=np.float32),
            shadow_tint=(0.9, 0.95, 1.0),
            shadow_density=1.0,
            ao_strength=0.35,
            gi_bounce_rgb=np.zeros((h, w, 3), dtype=np.float32),
            gi_bounce_gain=1.0,
            black_floor_rgb=(0.0, 0.0, 0.0),
        )
        np.testing.assert_allclose(comp[:6, :6, :], plate[:6, :6, :], atol=1e-6)
        self.assertLess(float(np.mean(comp[10:20, 10:20, :])), float(np.mean(plate[10:20, 10:20, :])) * 0.5)

    def test_immerkaer_plate_grain_recovery_and_temporal_median_clean_plate(self):
        rng = np.random.default_rng(42)
        base = np.full((128, 128, 3), 0.5, dtype=np.float64)
        sigmas = np.array([0.015, 0.010, 0.022], dtype=np.float64)
        noisy = base + rng.normal(0.0, sigmas, size=base.shape)
        est = plate_grain_math.analyze_plate_grain(noisy)
        np.testing.assert_allclose(est["sigma_rgb"], sigmas, rtol=0.25, atol=0.003)

        # Temporal median removes a moving bright occluder across 7 frames.
        bg = np.full((32, 32, 3), 0.25, dtype=np.float32)
        frames = []
        for idx in range(7):
            fr = bg.copy()
            fr[4:12, idx * 4 : idx * 4 + 4, :] = 0.95
            frames.append(fr)
        clean, stats = plate_grain_math.extract_temporal_median_clean_plate(frames)
        np.testing.assert_allclose(clean, bg, atol=1e-6)
        self.assertEqual(stats["frame_count"], 7)


class VfxPillar5AovAndCompBridgeTests(unittest.TestCase):
    def test_aov_memory_beauty_parity_and_nuke_fusion_scripts(self):
        mem = comp_bridge_emit.estimate_aov_memory_mb(
            2048, 1080, comp_bridge_emit.AOV_PRESET_PASSES["VFX_COMP_STANDARD"],
            light_groups=["Key", "Fill"], half_float=True,
        )
        self.assertGreaterEqual(mem["total_channels"], 80)  # Includes 24 Cryptomatte channels (2 * depth 6 * 2 passes)
        self.assertGreater(mem["uncompressed_exr_mb"], 40.0)
        mem_crypto = comp_bridge_emit.estimate_aov_memory_mb(
            1000, 1000, ["use_pass_cryptomatte_object"], crypto_levels=6,
        )
        self.assertEqual(mem_crypto["total_channels"], 12)

        diff = np.full((16, 16, 3), 0.3, dtype=np.float32)
        gloss = np.full((16, 16, 3), 0.2, dtype=np.float32)
        emit = np.full((16, 16, 3), 0.1, dtype=np.float32)
        comb = diff + gloss + emit
        parity_ok = comp_bridge_emit.verify_aov_beauty_parity({
            "Image": comb,
            "Diffuse Direct": diff,
            "Diffuse Color": np.ones_like(diff),
            "Glossy Direct": gloss,
            "Glossy Color": np.ones_like(gloss),
            "Emission": emit,
        })
        self.assertTrue(parity_ok["passed"])
        self.assertLess(parity_ok["max_abs_error"], 1e-5)

        # Negative parity check MUST fail when beauty doesn't match sum of AOVs!
        parity_bad = comp_bridge_emit.verify_aov_beauty_parity({
            "Image": comb + 0.25,
            "Diffuse Direct": diff,
            "Diffuse Color": np.ones_like(diff),
            "Glossy Direct": gloss,
            "Glossy Color": np.ones_like(gloss),
            "Emission": emit,
        })
        self.assertFalse(parity_bad["passed"])
        self.assertGreater(parity_bad["max_abs_error"], 0.2)

        # 1. LightGroup relighting branch: Copy takes A=$N_CG_MAIN, B=$N_LG_RGB.
        nk_lg = comp_bridge_emit.emit_nuke_script(
            exr_path="renders/SH010.%04d.exr",
            out_path="comp/SH010_v001.%04d.exr",
            view_layer="HERO_CG",
            width=1920, height=1080, fps=24.0, frame_start=1001, frame_end=1100,
            light_groups=["Key", "Rim"], has_aov_split=True, has_shadow_catcher=True,
            has_cryptomatte=True, plate_path="plates/SH010.%04d.exr",
            redistort_stmap_path="stmaps/SH010_redistort.exr",
        )
        for token in (
            "Root {", "Read {", "Shuffle2 {", "STMap {", "Cryptomatte {", "Write {", "Clamp {",
            "HERO_CG_Combined_Key", "HERO_CG_Combined_Rim", "push $N_CG_MAIN", "push $N_LG_RGB",
        ):
            self.assertIn(token, nk_lg)
        self.assertLess(nk_lg.index("push $N_CG_MAIN\npush $N_LG_RGB"), nk_lg.index("Copy_LG_Alpha"))

        # 2. Full AOV beauty-rebuild branch (no LightGroups): Foundry layer names + Volume + Env + Copy B=$N_BEAUTY_RGB!
        nk = comp_bridge_emit.emit_nuke_script(
            exr_path="renders/SH010.%04d.exr",
            out_path="comp/SH010_v001.%04d.exr",
            view_layer="HERO_CG",
            width=1920, height=1080, fps=24.0, frame_start=1001, frame_end=1100,
            light_groups=(), has_aov_split=True, has_shadow_catcher=True,
            has_cryptomatte=True, has_volume=True, has_environment=True,
            plate_path="plates/SH010.%04d.exr",
            redistort_stmap_path="stmaps/SH010_redistort.exr",
        )
        for token in (
            "HERO_CG_Diffuse_Direct", "HERO_CG_Volume_Direct", "HERO_CG_Environment",
            "push $N_CG_MAIN\npush $N_BEAUTY_RGB", "Copy_CG_Alpha",
        ):
            self.assertIn(token, nk)

        # Strict TCL injection guard MUST refuse brackets/braces/dollar/newlines in Nuke paths.
        with self.assertRaises(ValueError):
            comp_bridge_emit.emit_nuke_script(
                exr_path="renders/[python os.system('id')].exr", out_path="out.exr",
            )

        fusion = comp_bridge_emit.emit_fusion_comp(
            exr_path="renders/SH010.%04d.exr",
            out_path="comp/SH010_v001.%04d.exr",
            view_layer="HERO_CG",
            width=1920, height=1080, fps=24.0, frame_start=1001, frame_end=1100,
            light_groups=['Key"\nEvil'], has_shadow_catcher=True,
            plate_path="plates/SH010.%04d.exr",
            redistort_stmap_path="stmaps/SH010_redistort.exr",
        )
        for token in ("Composition {", "Loader", "Merge", "Saver", "Texture", "ChannelBoolean", "SH010.1001.exr"):
            self.assertIn(token, fusion)
        self.assertNotIn('Key"\nEvil', fusion)  # Escaped cleanly against Lua injection!


class VfxPillar6TimelineDailiesAndGovernanceTests(unittest.TestCase):
    def test_otio_edl_parsers_bitmap_slate_png_publish_manifest_and_preflight(self):
        self.assertEqual(projection_dailies.timecode_to_frames("01:00:00:00", 24.0), 86400)
        self.assertEqual(projection_dailies.frames_to_timecode(86400, 24.0), "01:00:00:00")
        # Exact SMPTE 29.97 drop-frame ';' and exact NTSC Blender fps_base mapping.
        self.assertEqual(projection_dailies.timecode_to_frames("00:01:00;02", 29.97), 1800)
        self.assertEqual(projection_dailies.fps_to_blender_rate(23.976), (24, 1.001))
        self.assertEqual(projection_dailies.fps_to_blender_rate(29.97), (30, 1.001))
        self.assertEqual(projection_dailies.fps_to_blender_rate(24.0), (24, 1.0))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            otio_path = root / "cut.otio"
            otio_doc = {
                "OTIO_SCHEMA": "Timeline.1",
                "name": "SQ010_Cut",
                "tracks": {
                    "OTIO_SCHEMA": "Stack.1",
                    "children": [
                        {
                            "OTIO_SCHEMA": "Track.1",
                            "kind": "Audio",
                            "children": [{
                                "OTIO_SCHEMA": "Clip.1",
                                "name": "AUDIO_STEM_SKIP",
                                "source_range": {"start_time": {"value": 0, "rate": 24.0}, "duration": {"value": 100, "rate": 24.0}},
                            }],
                        },
                        {
                            "OTIO_SCHEMA": "Track.1",
                            "kind": "Video",
                            "children": [
                                {
                                    "OTIO_SCHEMA": "Clip.1",
                                    "name": "SH010",
                                    "source_range": {
                                        "start_time": {"value": 1001, "rate": 24.0},
                                        "duration": {"value": 48, "rate": 24.0},
                                    },
                                    "media_reference": {"target_url": "file:///plates/SH010.exr"},
                                },
                                {
                                    "OTIO_SCHEMA": "Clip.2",
                                    "name": "SH015_ZERO",
                                    "source_range": {
                                        "start_time": {"value": 0, "rate": 23.976},
                                        "duration": {"value": 24, "rate": 23.976},
                                    },
                                    "active_media_reference_key": "DEFAULT_MEDIA",
                                    "media_references": {"DEFAULT_MEDIA": {"target_url": "file:///plates/SH015.exr"}},
                                },
                            ],
                        },
                    ],
                },
            }
            otio_path.write_text(json.dumps(otio_doc), encoding="utf-8")
            parsed_otio = projection_dailies.parse_otio_timeline(otio_path, default_fps=24.0, handles=8)
            self.assertEqual(parsed_otio["format"], "OTIO")
            self.assertEqual(parsed_otio["shot_count"], 2)  # Audio stem skipped!
            sh = parsed_otio["shots"][0]
            self.assertEqual((sh["name"], sh["cut_in"], sh["cut_out"], sh["frame_start"], sh["frame_end"]),
                             ("SH010", 1001, 1048, 993, 1056))
            sh0 = parsed_otio["shots"][1]
            self.assertEqual(sh0["cut_in"], 0)  # Frame 0 preserved!
            self.assertEqual(sh0["media_url"], "file:///plates/SH015.exr")

            edl_path = root / "cut.edl"
            edl_path.write_text(
                "TITLE: SQ010\n"
                "001  AX       V     C        01:00:00:00 01:00:02:00 01:00:00:00 01:00:02:00\n"
                "* FROM CLIP NAME: SH020_plate.mov\n"
                "002  AX       B     D    012 01:00:02:00 01:00:04:00 01:00:02:00 01:00:04:00\n"
                "* FROM CLIP NAME: SH030_dissolve.mov\n",
                encoding="utf-8",
            )
            parsed_edl = projection_dailies.parse_edl_timeline(edl_path, fps=24.0, handles=4)
            self.assertEqual(parsed_edl["format"], "EDL")
            self.assertEqual(parsed_edl["shot_count"], 2)
            self.assertEqual(parsed_edl["shots"][0]["name"], "SH020_plate")
            self.assertEqual(parsed_edl["shots"][1]["name"], "SH030_dissolve")

            # Zero-dependency bitmap VFX Slate + Burn-in PNG write.
            slate = projection_dailies.render_vfx_slate_rgb_u8(
                640, 360, show="DEMO", sequence="SQ010", shot="SH010", version=3,
                artist="Artist", frame_start=1001, frame_end=1048, handles=8, fps=24.0,
                ocio_view="ACES 2.0", focal_mm=35.0, notes="Test slate",
            )
            self.assertEqual(slate.shape, (360, 640, 3))
            self.assertEqual(slate.dtype, np.uint8)
            self.assertGreater(int(slate.max()), 150)
            burned = projection_dailies.apply_burnin_bar_rgb_u8(
                slate, shot="SH010", version=3, frame=1001, fps=24.0, ocio_view="ACES 2.0", focal_mm=35.0,
            )
            png_path = root / "SH010_slate.png"
            wres = projection_dailies.write_png_rgb_u8(png_path, burned)
            self.assertGreater(wres["bytes"], 100)
            raw_png = png_path.read_bytes()
            self.assertEqual(raw_png[:8], b"\x89PNG\r\n\x1a\n")
            w_read, h_read = struct.unpack(">II", raw_png[16:24])
            self.assertEqual((w_read, h_read), (640, 360))

            manifest = projection_dailies.build_publish_manifest(
                show="DEMO", sequence="SQ010", shot="SH010", version=3, artist="Artist",
                frame_start=1001, frame_end=1048, handles=8, fps=24.0, ocio_view="ACES 2.0",
                files=[str(png_path)], camera_focal_mm=35.0, overscan_percent=10.0,
            )
            self.assertEqual(manifest["shot"], "SH010")
            self.assertIn("kitsu", manifest["trackers"])
            self.assertIn("ayon", manifest["trackers"])
            self.assertIn("shotgrid", manifest["trackers"])
            # Short range (2 frames, handles=8) keeps cut_in <= cut_out cleanly!
            m_short = projection_dailies.build_publish_manifest(
                show="DEMO", sequence="SQ010", shot="SH010", version=1, artist="Artist",
                frame_start=1, frame_end=2, handles=8, fps=24.0, ocio_view="ACES 2.0", files=[],
            )
            self.assertLessEqual(m_short["frame_range"]["cut_in"], m_short["frame_range"]["cut_out"])
            html_out = projection_dailies.render_dailies_review_html(
                manifest=manifest,
                slate_png_bytes=projection_dailies.encode_png_rgb_u8_bytes(slate),
                burnin_png_bytes=projection_dailies.encode_png_rgb_u8_bytes(burned),
            )
            self.assertIn("<!doctype html>", html_out)
            self.assertIn("data:image/png;base64,", html_out)

        pre = projection_dailies.compute_vfx_queue_preflight(
            width=4096, height=2160, frame_count=100, aov_channels=32,
            texture_bytes=4 * 1024 ** 3, total_polygons=2_000_000, max_subsurf_levels=4,
            vram_budget_gb=12.0,
        )
        self.assertGreater(pre["estimated_peak_vram_gb"], 4.0)
        self.assertTrue(pre["warnings"])

    def test_schema_read_only_domain_no_numpy_and_zero_color_space_ast_violations(self):
        self.assertIn("vfx_shot_ops", action_v400_registry.V400_SCHEMAS)
        self.assertIn("vfx_shot_ops", action_v400_registry.V400_SCENE_KINDS)
        self.assertEqual(action_signature_card.classify_domain("vfx_shot_ops"), "Camera, Lights, World & Render")

        for ro_op in vfx_spec.VFX_READ_ONLY_OPS:
            self.assertTrue(
                agent_catalog_examples.is_read_only_operation({"kind": "vfx_shot_ops", "parameters": {"operation": ro_op}}),
                ro_op,
            )
        self.assertTrue(
            agent_catalog_examples.is_read_only_operation({
                "kind": "vfx_shot_ops", "parameters": {"operation": "MANAGE_LAYERS", "layer_action": "LIST"},
            })
        )
        for mut_op in ("FIX_COLOR", "SET_OVERSCAN", "SPAWN_LOOKDEV_RIG", "SETUP_SHADOW_CATCHER_PRO", "MANAGE_LAYERS", "EXPORT_DAILIES"):
            self.assertFalse(
                agent_catalog_examples.is_read_only_operation({"kind": "vfx_shot_ops", "parameters": {"operation": mut_op}}),
                mut_op,
            )

        validated = action_catalog.validate_operation({
            "kind": "vfx_shot_ops",
            "target": "scn:" + "a" * 32 + ":1",
            "parameters": {"operation": "AUDIT_COLOR"},
        })
        self.assertEqual(validated["parameters"]["operation"], "AUDIT_COLOR")

        # NO_NUMPY_OK on spec.py and comp_bridge_emit.py.
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.studios.vfx_shot.spec\n"
            "import angelo_agent.studios.vfx_shot.comp_bridge_emit\n"
            "print('VFX_NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("VFX_NO_NUMPY_OK", proc.stdout)

        # Zero color-space literal AST violations across ALL our new/modified modules!
        addon_dir = ADDON_PARENT / "angelo_agent"
        checked_paths = [
            addon_dir / "workspace_focus.py",
            addon_dir / "setup_card.py",
            addon_dir / "shelves_migrator_card.py",
            addon_dir / "shelves_migrator_spec.py",
            addon_dir / "shelves_migrator_ui.py",
            addon_dir / "light_mixer_card.py",
            addon_dir / "light_mixer_ui.py",
            addon_dir / "takes_card.py",
            addon_dir / "takes_ui.py",
            addon_dir / "v30_pipeline_card.py",
            addon_dir / "v30_pipeline_ui.py",
            addon_dir / "studio_command_palette.py",
            addon_dir / "first_run.py",
            addon_dir / "system_readiness.py",
            addon_dir / "action_v400_registry.py",
            addon_dir / "agent_discovery_guides.py",
            addon_dir / "feature_guide_v400.py",
            *sorted((addon_dir / "studios/vfx_shot").glob("*.py")),
        ]
        all_violations = []
        for path in checked_paths:
            all_violations.extend(test_native_color_spaces.violations(path))
        self.assertEqual(all_violations, [], f"Color-space literal violations: {all_violations}")


if __name__ == "__main__":
    unittest.main()
