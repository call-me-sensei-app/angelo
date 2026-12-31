# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.1.0 GNM Portrait PBR Bake, 31-mm Sliders, Coupled Decoupling & Anchored Facial Hair."""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v400_registry as v400,
    agent_catalog_data,
    agent_discovery_guides,
    card_kit as kit,
    char_studio_card as cs_card,
    feature_guide,
    ui_text,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.gnm_head.facial_hair import (  # noqa: E402
    build_strand_ribbon_mesh,
    encode_barycentric_anchors,
    generate_anchored_facial_hair,
    refit_strands_from_anchors,
)
from angelo_agent.studios.gnm_head.facial_hair_spec import (  # noqa: E402
    FACIAL_HAIR_PRESETS,
    FACIAL_HAIR_REGIONS,
    resolve_facial_hair_config,
)
from angelo_agent.studios.gnm_head.model import (  # noqa: E402
    _GNM_Y_CENTER_OFFSET,
    _gnm_to_blender_coords,
    build_gnm_head_data,
)
from angelo_agent.studios.gnm_head.skin_pbr import (  # noqa: E402
    _lab_to_srgb,
    _srgb_to_lab,
    estimate_multiview_fallback_cameras,
    gnm_camera_to_blender_camera,
    synthesize_multiview_skin_pbr,
)
from angelo_agent.studios.gnm_head.sliders_mm import apply_millimeter_sliders  # noqa: E402
from angelo_agent.studios.gnm_head.sliders_spec import (  # noqa: E402
    SLIDER_NAMES,
    SLIDER_SPECS,
    UNILATERAL_SLIDERS,
    append_history_snapshot,
    normalize_slider_name,
    resolve_history_version,
    slider_catalog_summary,
    validate_sliders_mm,
)
from angelo_agent.studios.gnm_head.spec import GNM_OPERATIONS  # noqa: E402
from angelo_agent.studios.mocap_studio.solve.face_glr import GLRHeadRig, _rodrigues  # noqa: E402

SCENE = "scn:" + "b" * 32 + ":0"


def _make_synthetic_gnm_head_with_vgroups():
    """Build a realistic quad head + synthetic GNM-like anatomical vertex groups for math verification."""
    data = build_gnm_head_data({"preset": "NEUTRAL_ADULT"})
    v = np.asarray(data["verts"], dtype=np.float64)
    faces = np.asarray(data["faces"], dtype=np.int32)
    nv = len(v)

    # Append two small rigid eyeball spheres (left +X, right -X) and teeth cluster to test internal anatomy protection!
    eye_l_ctr = np.array((0.032, -0.072, 0.052), dtype=np.float64)
    eye_r_ctr = np.array((-0.032, -0.072, 0.052), dtype=np.float64)
    ang = np.linspace(0.0, 2.0 * math.pi, 8, endpoint=False)
    ring = np.column_stack((0.010 * np.cos(ang), 0.010 * np.sin(ang), np.zeros(8)))
    el_pts = eye_l_ctr[None, :] + ring
    er_pts = eye_r_ctr[None, :] + ring
    teeth_pts = np.array(((0.0, -0.055, -0.004), (0.01, -0.055, -0.004), (-0.01, -0.055, -0.004)), dtype=np.float64)

    all_v = np.vstack((v, el_pts, er_pts, teeth_pts))
    n_tot = len(all_v)
    vg = {
        "skin": np.zeros(n_tot, dtype=np.float32),
        "left_eye": np.zeros(n_tot, dtype=np.float32),
        "right_eye": np.zeros(n_tot, dtype=np.float32),
        "teeth": np.zeros(n_tot, dtype=np.float32),
        "ears": np.zeros(n_tot, dtype=np.float32),
        "nose_region": np.zeros(n_tot, dtype=np.float32),
        "upper_lip": np.zeros(n_tot, dtype=np.float32),
        "lower_lip": np.zeros(n_tot, dtype=np.float32),
    }
    vg["skin"][:nv] = 1.0
    vg["left_eye"][nv : nv + 8] = 1.0
    vg["right_eye"][nv + 8 : nv + 16] = 1.0
    vg["teeth"][nv + 16 :] = 1.0
    x, y, z = all_v[:nv, 0], all_v[:nv, 1], all_v[:nv, 2]
    vg["ears"][:nv] = ((np.abs(x) > 0.062) & (z > 0.01) & (z < 0.085) & (y > -0.02)).astype(np.float32)
    vg["nose_region"][:nv] = ((np.abs(x) < 0.020) & (z > 0.015) & (z < 0.060) & (y < -0.060)).astype(np.float32)
    vg["upper_lip"][:nv] = ((np.abs(x) < 0.028) & (z > -0.004) & (z < 0.012) & (y < -0.055)).astype(np.float32)
    vg["lower_lip"][:nv] = ((np.abs(x) < 0.028) & (z > -0.018) & (z <= -0.004) & (y < -0.055)).astype(np.float32)
    return all_v, faces, vg, data["uvs"]


class GnmPortraitHeadV410Tests(unittest.TestCase):
    def test_slider_catalog_normalization_and_history_lifecycle(self):
        cat = slider_catalog_summary()
        self.assertEqual(cat["count"], 31)
        self.assertEqual(cat["unilateral_count"], 10)
        self.assertEqual(cat["addressable_controls"], 51)
        self.assertEqual(len(SLIDER_SPECS), 31)
        self.assertEqual(len(UNILATERAL_SLIDERS), 10)

        # Accepts both hyphen and underscore forms, including unilateral suffixes
        self.assertEqual(normalize_slider_name("jaw-width-left"), ("jaw_width_left", "jaw_width", "LEFT"))
        self.assertEqual(normalize_slider_name("EAR_SIZE_RIGHT"), ("ear_size_right", "ear_size", "RIGHT"))
        self.assertEqual(normalize_slider_name("chin-length"), ("chin_length", "chin_length", "BOTH"))

        # Rejects unknown slider and unilateral suffix on bilateral-only slider
        with self.assertRaises(ValueError):
            normalize_slider_name("nonexistent_slider")
        with self.assertRaises(ValueError):
            normalize_slider_name("chin_length_left")

        # Clamping & relative accumulation
        s1 = validate_sliders_mm({"jaw-width": -99.0, "chin_length": 4.0})
        self.assertEqual(s1["jaw_width"], -12.0)
        self.assertEqual(s1["chin_length"], 4.0)
        s2 = validate_sliders_mm({"chin_length": 2.5}, base_values=s1, relative=True)
        self.assertAlmostEqual(s2["chin_length"], 6.5, places=3)

        # History snapshots & rollback resolution
        hist, e1 = append_history_snapshot([], label="Base", preset="NEUTRAL_ADULT", params={}, sliders_mm={})
        hist, e2 = append_history_snapshot(hist, label="Jaw edit", preset="NEUTRAL_ADULT", params={}, sliders_mm={"jaw_width": -8.0})
        hist, e3 = append_history_snapshot(hist, label="Chin edit", preset="NEUTRAL_ADULT", params={}, sliders_mm={"jaw_width": -8.0, "chin_length": 5.0})
        self.assertEqual([e1["version_id"], e2["version_id"], e3["version_id"]], ["v001", "v002", "v003"])
        self.assertEqual(resolve_history_version(hist, "PREV")["version_id"], "v002")
        self.assertEqual(resolve_history_version(hist, "BASE")["version_id"], "v001")
        self.assertEqual(resolve_history_version(hist, "v003")["version_id"], "v003")

    def test_gnm_to_blender_camera_basis_and_multiview_glr_identity_fit(self):
        # 1. Exact algebraic camera basis conversion (< 1e-6 px!)
        rng = np.random.default_rng(11)
        p_gnm = rng.uniform(-0.08, 0.08, size=(32, 3))
        p_gnm[:, 1] += _GNM_Y_CENTER_OFFSET
        p_bl = _gnm_to_blender_coords(p_gnm, translate=True).astype(np.float64)

        R_gnm = _rodrigues(np.array((math.pi - 0.12, 0.35, -0.08), dtype=np.float64))
        t_gnm = np.array((0.02, 0.14, 0.88), dtype=np.float64)
        cam_bl = gnm_camera_to_blender_camera(R_gnm, t_gnm, 920.0, 512.0, 512.0, 1024, 1024)

        xc_gnm = p_gnm @ R_gnm.T + t_gnm[None, :]
        xc_bl = p_bl @ cam_bl["R"].T + cam_bl["t"][None, :]
        np.testing.assert_allclose(xc_bl, xc_gnm, atol=1e-6)

        # 2. Multi-view GLR Schur-complement fit across 3 valid angles + 1 corrupted outlier view
        n_lm = 48
        t_lm = rng.uniform(-0.07, 0.07, size=(n_lm, 3))
        t_lm[:, 1] += 0.22
        t_lm[:, 2] += 0.06
        id_b = rng.normal(0.0, 0.008, size=(6, n_lm, 3))
        expr60 = np.zeros((60, n_lm, 3), dtype=np.float64)
        expr60[0] = rng.normal(0.0, 0.004, size=(n_lm, 3))
        rig = GLRHeadRig(
            landmark_indices=np.arange(n_lm, dtype=np.int32),
            template_lm=t_lm,
            id_basis_lm=id_b,
            expr_basis_60_lm=expr60,
            sw_left_eye=np.zeros(n_lm),
            sw_right_eye=np.zeros(n_lm),
            eye_center_l=np.array((0.03, 0.25, 0.08)),
            eye_center_r=np.array((-0.03, 0.25, 0.08)),
            tongue_mask=np.zeros(n_lm, dtype=bool),
            upper_lip_idx=np.array([0], dtype=np.int32),
            lower_lip_idx=np.array([1], dtype=np.int32),
        )
        beta_gt = np.array((1.1, -0.8, 0.6, -0.4, 0.3, -0.2), dtype=np.float64)
        R_neutral = np.diag((1.0, -1.0, -1.0))

        views_in = []
        for yaw_deg, (w, h, f) in ((0.0, (800, 800, 950.0)), (48.0, (640, 720, 820.0)), (-46.0, (700, 700, 880.0))):
            ang = math.radians(yaw_deg)
            Ry = np.array(((math.cos(ang), 0.0, math.sin(ang)), (0.0, 1.0, 0.0), (-math.sin(ang), 0.0, math.cos(ang))))
            R_v = R_neutral @ Ry
            rv = np.zeros(3)
            # Extract exact rvec via rig's rodrigues inverse
            from angelo_agent.studios.mocap_studio.solve.face_glr import _rot_to_rodrigues
            rv = _rot_to_rodrigues(R_v)
            tv = np.array((0.0, 0.22, 0.85), dtype=np.float64)
            X_gt = rig.eval_local_landmarks(beta_gt, np.zeros(60), np.zeros(4))
            uv_v, _ = rig.project(X_gt, rv, tv, f, 0.5 * w, 0.5 * h)
            views_in.append({
                "obs_uv": uv_v + rng.normal(0.0, 0.25, size=uv_v.shape),
                "obs_sigma": np.full(n_lm, 1.2, dtype=np.float64),
                "img_w": w, "img_h": h, "focal_init": f * 0.95,
            })

        # Add a 4th severely corrupted outlier view -> MUST be rejected cleanly!
        views_in.append({
            "obs_uv": rng.uniform(50.0, 750.0, size=(n_lm, 2)),
            "obs_sigma": np.full(n_lm, 1.5, dtype=np.float64),
            "img_w": 800, "img_h": 800, "focal_init": 900.0,
        })

        res = rig.calibrate_multiview_photos(views_in, n_beta_active=6, n_rounds=5)
        self.assertEqual(res["accepted_count"], 3)
        self.assertEqual(res["rejected_indices"], [3])
        self.assertLess(float(np.linalg.norm(res["beta"] - beta_gt)), 0.35)
        self.assertAlmostEqual(res["views"][0]["yaw_deg"], 0.0, delta=6.0)
        self.assertGreater(res["views"][1]["yaw_deg"], 30.0)
        self.assertLess(res["views"][2]["yaw_deg"], -30.0)

    def test_cie_lab_roundtrip_and_multiview_4map_skin_pbr_bake(self):
        # 1. CIE Lab roundtrip exactness
        samples = np.array([[[0.78, 0.58, 0.46], [0.32, 0.19, 0.14], [0.91, 0.82, 0.76], [0.12, 0.08, 0.06]]], dtype=np.float32)
        lab = _srgb_to_lab(samples)
        back = _lab_to_srgb(lab)
        np.testing.assert_allclose(back, samples, atol=1e-3)

        # 2. Multi-photo (front + left + right) 4-map PBR skin bake strictly on UDIM 1001
        data = build_gnm_head_data({"preset": "NEUTRAL_ADULT"})
        verts = np.asarray(data["verts"], dtype=np.float64)
        quads = np.asarray(data["faces"], dtype=np.int32)
        tris = np.vstack((quads[:, (0, 1, 2)], quads[:, (0, 2, 3)]))
        uvs = np.asarray(data["uvs"], dtype=np.float64)
        tri_uvs = uvs[tris]

        # Synthetic 3 photos (frontal warm skin, slightly brighter left profile, slightly cooler right profile)
        h, w = 160, 160
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        grad = 0.05 * np.sin(xx * 0.25) * np.cos(yy * 0.25)
        p_front = np.clip(np.stack((0.72 + grad, 0.54 + grad * 0.8, 0.44 + grad * 0.7), axis=-1), 0.0, 1.0).astype(np.float32)
        p_left = np.clip(p_front * 1.08, 0.0, 1.0).astype(np.float32)
        p_right = np.clip(p_front * 0.92, 0.0, 1.0).astype(np.float32)

        cams, _lm3 = estimate_multiview_fallback_cameras(verts, [(h, w), (h, w), (h, w)])
        # Verify 478-point MediaPipe FaceMesh landmark arrays map cleanly without UnboundLocalError
        mp478 = np.full((478, 2), 0.5, dtype=np.float64)
        mp478[362] = mp478[263] = (0.60, 0.42)
        mp478[33] = mp478[133] = (0.40, 0.42)
        mp478[1] = (0.50, 0.54)
        mp478[291] = (0.58, 0.68)
        mp478[61] = (0.42, 0.68)
        mp478[152] = (0.50, 0.84)
        cams_mp, _ = estimate_multiview_fallback_cameras(verts, [(h, w)], landmarks_2d=mp478)
        self.assertEqual(len(cams_mp), 1)
        pbr = synthesize_multiview_skin_pbr(
            verts, tris, tri_uvs, [p_front, p_left, p_right], cams, resolution=128, ao_strength=0.5,
        )
        self.assertEqual(pbr["views_used"], 3)
        self.assertGreater(pbr["visible_uv_frac"], 0.35)
        self.assertGreater(pbr["side_contrib_frac"], 0.05)
        for key, shape in (("albedo_srgb", (128, 128, 3)), ("normal_gl", (128, 128, 3)), ("roughness", (128, 128)), ("ao", (128, 128))):
            arr = pbr[key]
            self.assertEqual(arr.shape, shape)
            self.assertTrue(bool(np.all(np.isfinite(arr))))
            self.assertGreaterEqual(float(arr.min()), 0.0)
            self.assertLessEqual(float(arr.max()), 1.0)
        # Tangent normal Z channel faces outward (> 0.5)
        self.assertGreater(float(np.mean(pbr["normal_gl"][..., 2])), 0.90)
        # AO has real crevice darkening (< 0.99) without black crush (>= 0.25)
        self.assertLess(float(pbr["ao"].min()), 0.98)
        self.assertGreaterEqual(float(pbr["ao"].min()), 0.24)

    def test_31_millimeter_sliders_unilateral_rigid_eyes_and_coupled_keep(self):
        all_v, faces, vg, _uvs = _make_synthetic_gnm_head_with_vgroups()
        # 1. Every single one of the 31 base sliders produces finite, smooth, non-zero millimeter deformation
        for sname in SLIDER_NAMES:
            res = apply_millimeter_sliders(all_v, {sname: 2.0}, faces=faces, vgroups=vg)
            self.assertTrue(bool(np.all(np.isfinite(res["verts"]))), f"NaN in slider {sname}")
            self.assertGreater(res["max_vertex_shift_mm"], 0.2, f"Slider {sname} had negligible shift")
            self.assertAlmostEqual(res["achieved_mm"][sname], 2.0, delta=0.35, msg=f"Gauge calibration off on {sname}")

        # 2. Exact millimeter calibration on iconic edits (+6 mm chin_length, -10 mm jaw_width, +7 mm ear_size)
        r_multi = apply_millimeter_sliders(
            all_v, {"chin_length": 6.0, "jaw_width": -10.0, "ear_size": 7.0}, faces=faces, vgroups=vg,
        )
        self.assertAlmostEqual(r_multi["achieved_mm"]["chin_length"], 6.0, delta=0.4)
        self.assertAlmostEqual(r_multi["achieved_mm"]["jaw_width"], -10.0, delta=0.5)
        self.assertAlmostEqual(r_multi["achieved_mm"]["ear_size"], 7.0, delta=0.4)

        # 3. Unilateral _left edit shifts +X left jaw while keeping -X right jaw nearly stationary
        r_left = apply_millimeter_sliders(all_v, {"jaw_width_left": 8.0}, faces=faces, vgroups=vg)
        d_left = r_left["delta"]
        skin_b = vg["skin"] > 0.5
        l_shift = float(np.max(np.abs(d_left[skin_b & (all_v[:, 0] > 0.03), 0]))) * 1000.0
        r_shift = float(np.max(np.abs(d_left[skin_b & (all_v[:, 0] < -0.03), 0]))) * 1000.0
        self.assertGreater(l_shift, 4.0)
        self.assertLess(r_shift, 0.35 * l_shift)

        # 4. Rigid eyeball safety & oral cavity protection
        r_eye = apply_millimeter_sliders(all_v, {"eye_distance": 4.0}, faces=faces, vgroups=vg)
        el_m = vg["left_eye"] > 0.5
        er_m = vg["right_eye"] > 0.5
        # Every vertex on left_eye shifts identically (zero eyeball squashing!)
        el_shifts = r_eye["delta"][el_m]
        self.assertLess(float(np.max(np.ptp(el_shifts, axis=0))), 1e-6)
        self.assertGreater(float(r_eye["eye_l_delta"][0]), 0.001)
        self.assertLess(float(r_eye["eye_r_delta"][0]), -0.001)
        # Teeth stay undisturbed by eye sliders
        self.assertAlmostEqual(float(np.max(np.abs(r_eye["delta"][vg["teeth"] > 0.5]))), 0.0, places=6)

        # 5. Coupled keep_sliders decoupling holds chin_width & cheek_width steady while narrowing jaw_width -10 mm
        r_keep = apply_millimeter_sliders(
            all_v, {"jaw_width": -10.0}, keep_sliders=["chin_width", "cheek_width"], faces=faces, vgroups=vg,
        )
        self.assertAlmostEqual(r_keep["achieved_mm"]["jaw_width"], -10.0, delta=0.5)
        self.assertLess(abs(r_keep["keep_drift_mm"]["chin_width"]), 0.35)
        self.assertLess(abs(r_keep["keep_drift_mm"]["cheek_width"]), 0.35)

        # 6. Mixed tri+quad inhomogeneous face list (matching real GNM head meshes) works safely in fold guard
        mixed_faces = [tuple(int(i) for i in f) for f in faces[:12]] + [
            (int(f[0]), int(f[1]), int(f[2]), int(f[2])) for f in faces[12:24]
        ]
        r_mixed = apply_millimeter_sliders(all_v, {"nose_length": 3.0}, faces=mixed_faces, vgroups=vg)
        self.assertAlmostEqual(r_mixed["achieved_mm"]["nose_length"], 3.0, delta=0.5)

    def test_anchored_3d_facial_hair_barriers_and_zero_drift_refit(self):
        all_v, faces, vg, _uvs = _make_synthetic_gnm_head_with_vgroups()
        # Verify preset config merging
        cfg = resolve_facial_hair_config("FULL_BEARD", region_overrides={"beard": {"length_mm": 42.0}})
        self.assertTrue(cfg["eyebrows"]["enabled"] and cfg["eyelashes"]["enabled"] and cfg["beard"]["enabled"])
        self.assertAlmostEqual(cfg["beard"]["length_mm"], 42.0)
        self.assertEqual(len(FACIAL_HAIR_REGIONS), 5)
        self.assertIn("FULL_BEARD", FACIAL_HAIR_PRESETS)

        # Generate FULL_BEARD directly on head mesh (zero hair shell!)
        gen = generate_anchored_facial_hair(all_v, faces, vgroups=vg, preset="FULL_BEARD", segments=6, seed=23)
        self.assertGreater(gen["total_strands"], 400)
        for r in ("eyebrows", "eyelashes", "mustache", "beard", "stubble"):
            self.assertGreater(gen["region_counts"][r], 0, f"Expected strands in region {r}")

        # Exact undeformed Darboux roundtrip (< 1e-6 m)
        rebuilt = refit_strands_from_anchors(all_v, gen["anchor_vidx"], gen["anchor_bary"], gen["local_offsets"])
        np.testing.assert_allclose(rebuilt, gen["strands"], atol=1e-6)

        # Apply heavy jaw + chin millimeter deformation -> refit strands must stay 0.000 mm locked to host triangles!
        deformed = apply_millimeter_sliders(
            all_v, {"jaw_width": 10.0, "chin_length": 7.0, "chin_forward": 5.0}, faces=faces, vgroups=vg,
        )["verts"].astype(np.float64)
        refit = refit_strands_from_anchors(deformed, gen["anchor_vidx"], gen["anchor_bary"], gen["local_offsets"])
        # Verify beard roots actually moved with the deformed jaw/chin AND kept exact local Darboux offset!
        beard_m = gen["region_ids"] == 3
        root_motion_mm = float(np.max(np.linalg.norm(refit[beard_m, 0] - gen["strands"][beard_m, 0], axis=-1))) * 1000.0
        self.assertGreater(root_motion_mm, 3.0)
        re_encoded = encode_barycentric_anchors(deformed, refit, gen["anchor_vidx"], gen["anchor_bary"])
        np.testing.assert_allclose(re_encoded, gen["local_offsets"], atol=1e-6)

        # Ribbon mesh builder produces clean tapered quads & UVs
        mv, mq, muv = build_strand_ribbon_mesh(refit[:40], gen["strand_radii"][:40])
        self.assertEqual(mv.shape, (40 * 6 * 2, 3))
        self.assertEqual(mq.shape, (40 * 5, 4))
        self.assertTrue(bool(np.all(np.isfinite(mv))))
        self.assertGreaterEqual(float(muv.min()), 0.0)
        self.assertLessEqual(float(muv.max()), 1.0)

    def test_registry_readonly_staged_ui_and_full_discovery_parity(self):
        # 1. Read-only guards & schema validation for all 6 new operations
        self.assertIn(("gnm_head_studio", "LIST_SLIDERS"), v400._READ_ONLY_V400_OPS)
        self.assertIn(("gnm_head_studio", "INSPECT_HEAD"), v400._READ_ONLY_V400_OPS)
        for ro_op in ("LIST_SLIDERS", "INSPECT_HEAD"):
            op = validate_operation({"kind": "gnm_head_studio", "target": SCENE, "parameters": {"operation": ro_op}})
            self.assertEqual(v400.v400_written_extra(op), [])

        # Staged chaining: GENERATE_HEAD -> EDIT_SLIDERS_MM -> GROOM_FACIAL_HAIR -> HISTORY_REVERT -> INSPECT_HEAD
        fake_ctx = types.SimpleNamespace(extras={}, aliases={}, objects={})
        chain = [
            {"operation": "GENERATE_HEAD", "head_name": "HeroHead"},
            {"operation": "EDIT_SLIDERS_MM", "head_name": "HeroHead", "sliders_mm": {"jaw_width": -8.0}, "keep_sliders": ["chin_width"]},
            {"operation": "GROOM_FACIAL_HAIR", "head_name": "HeroHead", "facial_hair_preset": "SHORT_BEARD"},
            {"operation": "HISTORY_REVERT", "head_name": "HeroHead", "version_id": "v001"},
            {"operation": "INSPECT_HEAD", "head_name": "HeroHead"},
            {"operation": "LIST_SLIDERS"},
        ]
        for params in chain:
            op = validate_operation({"kind": "gnm_head_studio", "target": SCENE, "parameters": params})
            v400._validate_and_queue_staged(fake_ctx, op)

        # Invalid slider fails closed during schema canonicalization
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "gnm_head_studio", "target": SCENE,
                "parameters": {"operation": "EDIT_SLIDERS_MM", "sliders_mm": {"fake_slider_xyz": 4.0}},
            })

        # 2. Character Studio card hosts mm sculpt & facial hair actions in LTR & RTL
        calls = []
        src = types.SimpleNamespace(
            snapshot=lambda: cs_card.Snapshot(object_name="Angelo_GNM_Head", tri_count=17662),
            apply=lambda action, host, params=None: (calls.append((action, dict(params or {}))) or True, "info", action, ""),
        )
        host = types.SimpleNamespace(redraw=lambda: None, close=lambda _r: None)
        card = cs_card.CharStudioCard(src)
        card.act("toggle_head", None, host)
        card.act("gnm_mm_slider", "chin_length", host)
        card.gnm_mm_val = 6.0
        card.act("gnm_apply_mm", None, host)
        card.act("gnm_revert_head", None, host)
        card.act("gnm_facial_hair_preset", "SHORT_BEARD", host)
        card.act("gnm_groom_facial_hair", None, host)
        self.assertEqual([c[0] for c in calls], ["gnm_apply_mm", "gnm_revert_head", "gnm_groom_facial_hair"])
        self.assertEqual(calls[0][1]["gnm_mm_slider"], "chin_length")
        self.assertAlmostEqual(calls[0][1]["gnm_mm_val"], 6.0)
        self.assertEqual(calls[2][1]["gnm_facial_hair_preset"], "SHORT_BEARD")

        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)

        # 3. Full Discovery & Documentation Parity
        guide_ids = {g.id for g in feature_guide.GUIDES}
        self.assertIn("gnm_portrait_head", guide_ids)
        for syn in ("snaphead", "skin_pbr_bake", "millimeter_sliders", "groom_facial_hair", "history_revert"):
            self.assertIn(syn, agent_discovery_guides._FEATURE_SYNONYMS)
            self.assertIn(syn, agent_catalog_data.ACTION_ALIASES)
            self.assertIn("gnm_head_studio", agent_catalog_data.ACTION_ALIASES[syn])

        feat_txt = (ROOT / "doc/angelo/features.rst").read_text(encoding="utf-8")
        cov_txt = (ROOT / "doc/angelo/native_coverage.rst").read_text(encoding="utf-8")
        doc_txt = (ROOT / "doc/angelo/gnm_body.rst").read_text(encoding="utf-8")
        self.assertIn("Portrait-to-Head PBR Bake, 31-mm Sliders & Anchored 3D Facial Hair", feat_txt)
        for op_name in GNM_OPERATIONS:
            self.assertIn(op_name, cov_txt, f"{op_name} missing from native_coverage.rst")
            self.assertIn(op_name, doc_txt, f"{op_name} missing from gnm_body.rst")

    def test_audit_p0_identity_beta_multiview_exposure_and_front_hemisphere_pnp(self):
        from angelo_agent.studios.gnm_head.model import merge_gnm_params, solve_photo_identity_gauss_newton
        from angelo_agent.studios.gnm_head.skin_pbr import _is_front_hemisphere_camera

        # 1. merge_gnm_params preserves finite clamped identity_beta (P0-01)
        _preset, merged = merge_gnm_params({"identity_beta": [1.25, -5.0, float("nan"), 0.45]})
        self.assertEqual(merged["identity_beta"], [1.25, -3.5, 0.0, 0.45])

        # 2. solve_photo_identity_gauss_newton accepts MediaPipe 478 landmark arrays (P1-06)
        mp478 = np.full((478, 2), 0.5, dtype=np.float64)
        mp478[362] = mp478[263] = (0.60, 0.42)
        mp478[33] = mp478[133] = (0.40, 0.42)
        mp478[1] = (0.50, 0.54)
        mp478[291] = (0.58, 0.68)
        mp478[61] = (0.42, 0.68)
        mp478[152] = (0.50, 0.84)
        mp478[234], mp478[454] = (0.28, 0.62), (0.72, 0.62)
        solved_mp, resid_mp = solve_photo_identity_gauss_newton(mp478.tolist())
        self.assertTrue(all(math.isfinite(float(v)) for v in solved_mp.values()))
        self.assertLess(resid_mp, 1.0)

        # 3. Viewer-left-first landmarks NEVER produce a 180-deg skull-back PnP pose (Neon P0-3)
        data = build_gnm_head_data({"preset": "NEUTRAL_ADULT"})
        verts = np.asarray(data["verts"], dtype=np.float64)
        quads = np.asarray(data["faces"], dtype=np.int32)
        tris = np.vstack((quads[:, (0, 1, 2)], quads[:, (0, 2, 3)]))
        uvs = np.asarray(data["uvs"], dtype=np.float64)
        tri_uvs = uvs[tris]

        viewer_left_first = [
            [-0.18, 0.16], [0.18, 0.16],
            [0.0, -0.10],
            [-0.15, -0.32], [0.15, -0.32],
            [0.0, -0.54],
            [-0.32, -0.20], [0.32, -0.20],
        ]
        cams_vl, _ = estimate_multiview_fallback_cameras(verts, [(160, 160), (160, 160), (160, 160)], landmarks_2d=viewer_left_first)
        self.assertTrue(_is_front_hemisphere_camera(cams_vl[0], verts))
        cam_pos = -cams_vl[0]["R"].T @ cams_vl[0]["t"]
        self.assertLess(float(cam_pos[1]), float(np.mean(verts[:, 1])) - 0.1)

        # 4. 3-view uniform skin color does NOT darken/collapse on 3rd view (Neon P0-2 / Astra P1-10)
        flat = np.full((128, 128, 3), (0.70, 0.52, 0.42), dtype=np.float32)
        pbr_flat = synthesize_multiview_skin_pbr(verts, tris, tri_uvs, [flat, flat, flat], cams_vl, resolution=128)
        self.assertGreater(float(np.mean(pbr_flat["albedo_srgb"][..., 0])), 0.62)
        self.assertGreater(float(np.mean(pbr_flat["albedo_srgb"][..., 1])), 0.45)
        self.assertIn("observed_uv_frac", pbr_flat)
        self.assertIn("synthesized_uv_frac", pbr_flat)
        self.assertGreater(pbr_flat["observed_uv_frac"], 0.20)

    def test_audit_p0_eyeball_1to1_maxilla_stillness_stepped_history_and_hair_edge_cases(self):
        all_v, faces, vg, _uvs = _make_synthetic_gnm_head_with_vgroups()
        # Add split upper/lower teeth vgroups matching Google GNM v4.0 to verify upper maxilla stays stationary
        vg_split = dict(vg)
        ntot = len(all_v)
        vg_split["upper_teeth_and_gums"] = np.zeros(ntot, dtype=np.float32)
        vg_split["lower_teeth_and_gums"] = np.zeros(ntot, dtype=np.float32)
        vg_split["upper_teeth_and_gums"][-3:-1] = 1.0
        vg_split["lower_teeth_and_gums"][-1:] = 1.0

        # 1. Exact 1:1 rigid eyeball displacement (Neon P0-4: +4.0 mm eye_distance -> 4.0 mm IPD delta, NOT 9.5 mm!)
        r_eye = apply_millimeter_sliders(all_v, {"eye_distance": 4.0}, faces=faces, vgroups=vg_split)
        ipd_delta_mm = float(r_eye["eye_l_delta"][0] - r_eye["eye_r_delta"][0]) * 1000.0
        self.assertAlmostEqual(ipd_delta_mm, 4.0, delta=0.15)
        self.assertAlmostEqual(float(r_eye["eye_l_delta"][0]) * 1000.0, 2.0, delta=0.1)
        self.assertAlmostEqual(float(r_eye["eye_r_delta"][0]) * 1000.0, -2.0, delta=0.1)

        # 2. Upper maxilla teeth stay 0.00 mm stationary under jaw_width_left=+12 mm (Neon P0-11)
        r_jaw = apply_millimeter_sliders(all_v, {"jaw_width_left": 12.0}, faces=faces, vgroups=vg_split)
        up_shift = float(np.max(np.abs(r_jaw["delta"][vg_split["upper_teeth_and_gums"] > 0.5]))) * 1000.0
        self.assertLess(up_shift, 1e-4)

        # 3. Nonzero keep_targets_mm holds pinned chin_length=+5.0 mm steady during jaw_width=-10.0 mm (Astra P1-14)
        r_pin = apply_millimeter_sliders(
            all_v,
            {"jaw_width": -10.0, "chin_length": 5.0},
            keep_sliders=["chin_length"],
            keep_targets_mm={"chin_length": 5.0},
            faces=faces,
            vgroups=vg_split,
        )
        self.assertAlmostEqual(r_pin["achieved_mm"]["chin_length"], 5.0, delta=0.45)
        self.assertAlmostEqual(r_pin["achieved_mm"]["jaw_width"], -10.0, delta=0.6)

        # 4. Stepped PREV history traverses v003 -> v002 -> v001 -> v001 cleanly (Astra P0-05 / Neon P0-6)
        hist = []
        hist, _ = append_history_snapshot(hist, label="Base", preset="NEUTRAL_ADULT", params={}, sliders_mm={})
        hist, _ = append_history_snapshot(hist, label="Edit 1", preset="NEUTRAL_ADULT", params={}, sliders_mm={"jaw_width": -5.0})
        hist, _ = append_history_snapshot(hist, label="Edit 2", preset="NEUTRAL_ADULT", params={}, sliders_mm={"jaw_width": -5.0, "chin_length": 4.0})
        self.assertEqual(resolve_history_version(hist, "PREV", active_version="v003")["version_id"], "v002")
        self.assertEqual(resolve_history_version(hist, "PREV", active_version="v002")["version_id"], "v001")
        self.assertEqual(resolve_history_version(hist, "PREV", active_version="v001")["version_id"], "v001")

        # 5. Facial hair empty-tris safety & X-aligned parallel-transport ribbon nonzero area (P1-22)
        empty_gen = generate_anchored_facial_hair(all_v, [], vgroups=vg, preset="FULL_BEARD")
        self.assertEqual(empty_gen["total_strands"], 0)
        x_strand = np.array([[[0.0, 0.0, 0.0], [0.01, 0.0, 0.0], [0.02, 0.0, 0.0], [0.03, 0.0, 0.0]]], dtype=np.float64)
        mv, mq, _muv = build_strand_ribbon_mesh(x_strand, np.array([0.001], dtype=np.float64))
        p0, p1, p2 = mv[mq[0, 0]], mv[mq[0, 1]], mv[mq[0, 2]]
        area = float(0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0)))
        self.assertGreater(area, 1e-8)

    def test_audit_mcp_read_only_signature_card_readiness_and_4tab_artist_card(self):
        import json
        from angelo_agent import agent_catalog_examples, headless_mcp_contract, system_readiness
        from angelo_agent.studios.gnm_head import card_section as gnm_sec

        # 1. Read-only parity in agent_catalog_examples (P0-7)
        self.assertEqual(
            agent_catalog_examples.READ_ONLY_OP_VALUES["gnm_head_studio"],
            ("operation", frozenset({"PACK_STATUS", "LIST_SLIDERS", "INSPECT_HEAD"})),
        )

        # 2. Compact Tier-2 signature card <= 600 B with priority params visible (P1-1 / P1-29)
        entry = headless_mcp_contract.compact_kind_signature_entry("gnm_head_studio")
        raw_bytes = len(json.dumps(entry, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(raw_bytes, 600)
        for req_p in ("operation", "head_name", "photo_paths", "sliders_mm"):
            self.assertIn(req_p, entry["params"])

        # 3. Unified server MCP respects include_schema=True on kinds lookup (P1-30)
        sys.path.insert(0, str(ROOT / "scripts/angelo"))
        import angelo_server_mcp_unified as srv_mcp
        bridge = srv_mcp.UnifiedServerBridge(lambda *a, **kw: {"ok": False})
        res_full = bridge.call(
            "angelo_action_catalog_search",
            {"kinds": ["gnm_head_studio"], "include_schema": True},
            "http://127.0.0.1:0",
        )
        self.assertTrue(res_full.get("ok"))
        self.assertIs(res_full.get("compact"), False)
        self.assertIn("parameters_schema", res_full["matches"][0])
        res_compact = bridge.call(
            "angelo_action_catalog_search",
            {"kinds": ["gnm_head_studio"]},
            "http://127.0.0.1:0",
        )
        self.assertTrue(res_compact.get("compact"))

        # 4. System readiness exposes gnm_head_ready
        mr = system_readiness.mocap_readiness()
        self.assertIn("gnm_head_ready", mr)

        # 5. Character Studio 4-tab Head UX: all 31 sliders reachable with dynamic bounds, LTR & RTL clean
        all_ui_sliders = {k for grp in gnm_sec.GNM_MM_CHOICES_BY_GROUP.values() for k, _ in grp}
        self.assertEqual(all_ui_sliders, set(SLIDER_NAMES))

        calls = []
        src = types.SimpleNamespace(
            snapshot=lambda: cs_card.Snapshot(
                object_name="HeroHead", tri_count=17662, gnm_is_head=True,
                gnm_active_version="v002", gnm_slider_count=2,
                gnm_sliders_mm=(("jaw_width", -8.0), ("chin_length", 5.0)),
                gnm_pbr_res=1024, gnm_facial_hair_summary="Short Beard · Hair Curves",
            ),
            apply=lambda action, host, params=None: (calls.append((action, dict(params or {}))) or True, "info", action, ""),
        )
        host = types.SimpleNamespace(redraw=lambda: None, close=lambda _r: None)
        card = cs_card.CharStudioCard(src)
        card.act("toggle_head", None, host)
        card.add_gnm_portrait_photos(["/tmp/front.png", "/tmp/side.png"])
        self.assertEqual(card.gnm_head_tab, "PORTRAIT")
        self.assertEqual(len(card.gnm_portrait_paths), 2)
        card.act("gnm_photo_to_head", None, host)
        self.assertEqual(calls[-1][0], "gnm_photo_to_head")
        self.assertEqual(calls[-1][1]["gnm_portrait_paths"], ["/tmp/front.png", "/tmp/side.png"])

        card.act("gnm_head_tab", "SCULPT", host)
        card.act("gnm_mm_group", "eyes", host)
        card.act("gnm_mm_slider", "eye_distance", host)
        dyn = gnm_sec.dynamic_gnm_slider_specs(card)["gnm_mm_val"]
        self.assertEqual((dyn[1], dyn[2]), (-5.0, 5.0))
        card.act("gnm_mm_group", "jaw_neck", host)
        card.act("gnm_mm_slider", "jaw_width", host)
        self.assertAlmostEqual(card.gnm_mm_val, -8.0)
        card.act("gnm_mm_side", "LEFT", host)
        card.act("toggle_gnm_pin_neighbors", None, host)
        card.gnm_mm_val = 6.0
        card.act("gnm_apply_mm", None, host)
        self.assertEqual(calls[-1][1]["gnm_mm_side"], "LEFT")
        self.assertTrue(calls[-1][1]["gnm_pin_neighbors"])
        card.act("gnm_reset_base", None, host)
        self.assertEqual(calls[-1][0], "gnm_reset_base")

        card.act("gnm_head_tab", "HAIR", host)
        card.act("gnm_facial_hair_output", "MESH_STRANDS", host)
        card.act("gnm_facial_hair_tone", "AUBURN", host)
        card.act("gnm_groom_facial_hair", None, host)
        self.assertEqual(calls[-1][1]["gnm_facial_hair_output"], "MESH_STRANDS")
        self.assertEqual(calls[-1][1]["gnm_facial_hair_tone"], "AUBURN")
        card.act("gnm_clear_facial_hair", None, host)
        self.assertEqual(calls[-1][0], "gnm_clear_facial_hair")

        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        for tab in ("IDENTITY", "PORTRAIT", "SCULPT", "HAIR"):
            card.act("gnm_head_tab", tab, host)
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                    plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 200)


if __name__ == "__main__":
    unittest.main()
