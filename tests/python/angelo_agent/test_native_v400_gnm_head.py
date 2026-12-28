# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 4: Google GNM Parametric Head Studio & OpenXR 68 Bridge."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v300_registry as v300,
    action_v400_registry as v400,
    char_studio_card as cs_card,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.gnm_head.model import (  # noqa: E402
    UDIM_TILES,
    build_gnm_head_data,
    resolve_gnm_pack_status,
    solve_photo_identity_gauss_newton,
)
from angelo_agent.studios.gnm_head.openxr_bridge import (  # noqa: E402
    ARKIT_52_EXPRESSIONS,
    OPENXR_68_EXPRESSIONS,
    arkit52_to_openxr68,
    openxr68_to_arkit52,
)

SCENE = "scn:" + "a" * 32 + ":0"


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class _FakeCharSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return cs_card.Snapshot(object_name="Angelo_GNM_Head", body_name="HeroBody", tri_count=2000)

    def apply(self, action, host, params=None):
        self.calls.append((action, dict(params or {})))
        return (True, "info", f"Ran {action}", "")


class GnmHeadStudioHostTests(unittest.TestCase):
    def test_openxr68_arkit52_bidirectional_bridge_exactness(self):
        self.assertEqual(len(OPENXR_68_EXPRESSIONS), 68)
        self.assertEqual(len(set(OPENXR_68_EXPRESSIONS)), 68)
        self.assertEqual(len(ARKIT_52_EXPRESSIONS), 52)

        # OpenXR -> ARKit preserves smile, jaw, blink, and tongue channels cleanly.
        oxr_in = {
            "LipCornerPullerL": 0.9,
            "LipCornerPullerR": 0.75,
            "JawDrop": 0.6,
            "EyesClosedL": 1.0,
            "TongueOut": 0.8,
            "LipFunnelerLB": 0.8, "LipFunnelerLT": 0.8, "LipFunnelerRB": 0.8, "LipFunnelerRT": 0.8,
        }
        ark = openxr68_to_arkit52(oxr_in)
        self.assertEqual(len(ark), 52)
        self.assertAlmostEqual(ark["mouthSmileLeft"], 0.9, places=4)
        self.assertAlmostEqual(ark["mouthSmileRight"], 0.75, places=4)
        self.assertAlmostEqual(ark["jawOpen"], 0.6, places=4)
        self.assertAlmostEqual(ark["eyeBlinkLeft"], 1.0, places=4)
        self.assertAlmostEqual(ark["mouthFunnel"], 0.8, places=4)
        self.assertGreater(ark["tongueOut"], 0.65)

        # Round-trip back ARKit -> OpenXR recovers primary expressions.
        oxr_back = arkit52_to_openxr68(ark)
        self.assertEqual(len(oxr_back), 68)
        self.assertAlmostEqual(oxr_back["LipCornerPullerL"], 0.9, places=4)
        self.assertAlmostEqual(oxr_back["JawDrop"], 0.6, places=4)
        self.assertAlmostEqual(oxr_back["EyesClosedL"], 1.0, places=4)
        self.assertGreater(oxr_back["TongueOut"], 0.65)

    def test_parametric_head_udim_topology_identity_and_npz_pack_loader(self):
        d_neutral = build_gnm_head_data({"preset": "NEUTRAL_ADULT"})
        d_masc = build_gnm_head_data({"preset": "MATURE_MASCULINE"})
        self.assertEqual(len(UDIM_TILES), 7)
        self.assertEqual(len(d_neutral["openxr68_deltas"]), 68)
        self.assertEqual(len(d_neutral["arkit52_deltas"]), 52)
        # Clean all-quad topology
        self.assertTrue(all(len(f) == 4 for f in d_neutral["faces"]))
        # UDIM 1001 + UDIM 1007 coordinates present
        self.assertLess(float(d_neutral["uvs"][:, 0].min()), 1.0)
        self.assertGreater(float(d_neutral["uvs"][:, 0].max()), 6.0)
        # Identity presets measurably deform vertex geometry
        max_diff = float(np.max(np.abs(d_masc["verts"] - d_neutral["verts"])))
        self.assertGreater(max_diff, 0.005)
        # Every single OpenXR 68 expression has non-zero displacement
        for ename, delta in d_neutral["openxr68_deltas"].items():
            self.assertGreater(float(np.max(np.abs(delta))), 1e-5, f"Expression {ename} has zero delta")

        # External Apache-2.0 .npz pack loading with SHA-256 verification
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "gnm_openxr_head.npz"
            np.savez(p, verts_mean=d_neutral["verts"], faces=np.array(d_neutral["faces"], dtype=np.int32),
                     uvs=d_neutral["uvs"], neck_ring=np.array(d_neutral["neck_ring"], dtype=np.int32))
            st = resolve_gnm_pack_status(str(p))
            self.assertTrue(st["installed"])
            self.assertEqual(len(st["sha256"]), 64)
            d_ext = build_gnm_head_data({"preset": "NEUTRAL_ADULT"}, pack_path=str(p))
            self.assertEqual(d_ext["tier"], "EXTERNAL_NPZ_PACK")

    def test_gauss_newton_photo_solver_and_schema_registration(self):
        # Wider jaw + longer nose landmarks should solve to positive jaw_width & nose_bridge
        lms = [
            [-0.20, 0.16], [0.20, 0.16],   # eyes (iod = 0.40)
            [0.0, -0.22],                  # longer nose (nose_h = 0.38/0.40 = 0.95 vs 0.68)
            [-0.20, -0.35], [0.20, -0.35], # wider mouth
            [0.0, -0.58],                  # chin
            [-0.36, -0.20], [0.36, -0.20], # wider jaw (jaw_est = 0.72/0.40 = 1.80 vs 1.18)
        ]
        solved, resid = solve_photo_identity_gauss_newton(lms)
        self.assertGreater(solved["jaw_width"], 0.2)
        self.assertGreater(solved["nose_bridge"], 0.2)
        self.assertLess(resid, 0.5)

        self.assertIn("gnm_head_studio", v400.V400_SCHEMAS)
        self.assertIn("gnm_head_studio", v300.V300_SCHEMAS)
        op = validate_operation({
            "kind": "gnm_head_studio",
            "target": SCENE,
            "parameters": {"operation": "GENERATE_HEAD", "preset": "YOUNG_FEMININE", "shape_standard": "BOTH"},
        })
        self.assertEqual(op["parameters"]["preset"], "YOUNG_FEMININE")

    def test_char_studio_card_hosts_gnm_head_controls(self):
        src = _FakeCharSource()
        card = cs_card.CharStudioCard(src)
        host = _FakeHost()
        card.act("toggle_head", None, host)
        self.assertTrue(card.head_open)
        card.act("gnm_preset", "ELDER_CHARACTER", host)
        card.act("gnm_generate_head", None, host)
        self.assertEqual(src.calls[-1][0], "gnm_generate_head")
        self.assertEqual(src.calls[-1][1]["gnm_preset"], "ELDER_CHARACTER")
        card.act("gnm_sync_openxr", None, host)
        card.act("gnm_stitch_neck", None, host)
        self.assertEqual(src.calls[-1][0], "gnm_stitch_neck")
        card.act("gnm_download_pack", None, host)
        self.assertEqual(src.calls[-1][0], "gnm_download_pack")

    def test_google_gnm_v4_schema_and_pinned_checksums(self):
        from angelo_agent.studios.gnm_head.model import (
            GNM_V4_OPENXR_SHA256,
            TRUSTED_GNM_PACK_SHA256S,
            load_external_gnm_npz,
        )

        self.assertIn(GNM_V4_OPENXR_SHA256, TRUSTED_GNM_PACK_SHA256S)
        # Validate DOWNLOAD_PACK operation schema
        op = validate_operation({
            "kind": "gnm_head_studio",
            "target": SCENE,
            "parameters": {"operation": "DOWNLOAD_PACK"},
        })
        self.assertEqual(op["parameters"]["operation"], "DOWNLOAD_PACK")

        # Synthetic mini Google GNM v4.0 schema .npz round-trip
        nv, nq = 120, 40
        rng = np.random.default_rng(7)
        tv = rng.uniform(-0.1, 0.1, size=(nv, 3)).astype(np.float32)
        tv[:, 1] += 0.25
        quads = rng.integers(0, nv, size=(nq, 4), dtype=np.int32)
        quv = rng.uniform(0.05, 0.95, size=(nq, 4, 2)).astype(np.float32)
        ib = rng.normal(0.0, 0.002, size=(8, nv, 3)).astype(np.float32)
        eb = rng.normal(0.0, 0.004, size=(2, nv, 3)).astype(np.float32)
        vg = np.zeros((3, nv), dtype=np.float32)
        vg[0, :80] = 1.0  # skin
        vg[1, 80:100] = 1.0  # left_eye
        vg[2, 80:100] = 1.0  # eye_interiors
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "gnm_openxr_head.npz"
            np.savez(
                p,
                template_vertex_positions=tv,
                quads=quads,
                quad_uvs=quv,
                vertex_identity_basis=ib,
                expression_basis=eb,
                expression_names=np.array(["brow_lowerer_l", "jaw_drop"]),
                vertex_groups=vg,
                vertex_group_names=np.array(["skin", "left_eye", "eye_interiors"]),
                template_joint_positions=np.zeros((4, 3), dtype=np.float32),
                joint_names=np.array(["neck", "head", "left_eye", "right_eye"]),
                skinning_weights=np.full((4, nv), 0.25, dtype=np.float32),
            )
            ext = load_external_gnm_npz(str(p))
            self.assertIsNotNone(ext)
            self.assertEqual(ext["schema"], "GOOGLE_GNM_V4")
            self.assertIn("BrowLowererL", ext["openxr_expr_deltas"])
            self.assertIn("JawDrop", ext["openxr_expr_deltas"])
            data = build_gnm_head_data({"preset": "MATURE_MASCULINE"}, pack_path=str(p))
            self.assertEqual(data["schema"], "GOOGLE_GNM_V4")
            self.assertEqual(len(data["openxr68_deltas"]), 68)
            self.assertEqual(len(data["arkit52_deltas"]), 52)

    def test_gnm_body_quad_walk_isomorphism_and_corruption_refusal(self):
        from angelo_agent.studios.gnm_head.body_model import compute_head_to_body_vertex_map

        # Build a clean 5x5 quad grid head (25 verts, 16 quads) plus an attached 5x4 body skirt
        # and permute body vertex indices arbitrarily to verify exact topology isomorphism!
        nx, ny_h, ny_b = 5, 5, 8
        verts_full = []
        for j in range(ny_b):
            for i in range(nx):
                verts_full.append((i * 0.04, 1.5 + j * 0.04, 0.05 * np.sin(i * 0.4)))
        verts_full = np.asarray(verts_full, dtype=np.float32)
        head_quads = []
        for j in range(ny_h - 1):
            for i in range(nx - 1):
                a = j * nx + i
                head_quads.append((a, a + 1, a + nx + 1, a + nx))
        body_quads_orig = []
        for j in range(ny_b - 1):
            for i in range(nx - 1):
                a = j * nx + i
                body_quads_orig.append((a, a + 1, a + nx + 1, a + nx))
        head_verts = verts_full[: nx * ny_h].copy()
        head_quads = np.asarray(head_quads, dtype=np.int32)
        body_quads_orig = np.asarray(body_quads_orig, dtype=np.int32)

        rng = np.random.default_rng(123)
        perm = rng.permutation(len(verts_full))
        inv_perm = np.empty_like(perm)
        inv_perm[perm] = np.arange(len(perm))
        body_verts = verts_full[perm]
        body_quads = inv_perm[body_quads_orig]

        vmap = compute_head_to_body_vertex_map(head_verts, head_quads, body_verts, body_quads)
        self.assertEqual(vmap.shape, (len(head_verts),))
        np.testing.assert_array_equal(vmap, inv_perm[: len(head_verts)])

        # Corrupted body quad topology MUST fail closed with PACK_TOPOLOGY_MISMATCH
        bad_quads = body_quads.copy()
        bad_quads[0] = bad_quads[0, ::-1]  # flip winding on one quad
        with self.assertRaises(ValueError) as ctx:
            compute_head_to_body_vertex_map(head_verts, head_quads, body_verts, bad_quads)
        self.assertIn("PACK_TOPOLOGY_MISMATCH", str(ctx.exception))

    def test_xr_android_tongue_names_arkit_delta_transpose_and_body_schema(self):
        from angelo_agent.studios.gnm_head.openxr_bridge import (
            ARKIT_52_EXPRESSIONS,
            OPENXR_68_EXPRESSIONS,
            normalize_openxr_name,
        )
        from angelo_agent.studios.gnm_head.model import derive_arkit52_deltas
        from angelo_agent.studios.gnm_head.spec import GNM_OPERATIONS

        for tname in ("TongueOut", "TongueLeft", "TongueRight", "TongueUp", "TongueDown"):
            self.assertIn(tname, OPENXR_68_EXPRESSIONS)
        # Legacy FB aliases normalize cleanly to XR_ANDROID_face_tracking canonical names
        self.assertEqual(normalize_openxr_name("TongueTipAlveolar"), "TongueUp")
        self.assertEqual(normalize_openxr_name("TongueFrontDorsalPalate"), "TongueUp")
        self.assertEqual(normalize_openxr_name("tongue_out"), "TongueOut")

        # ARKit delta transpose gives full 4-quadrant mouthFunnel amplitude (not quartered!)
        fake_oxr = {nm: np.zeros((4, 3), dtype=np.float32) for nm in OPENXR_68_EXPRESSIONS}
        for vi, qk in enumerate(("LipFunnelerLB", "LipFunnelerLT", "LipFunnelerRB", "LipFunnelerRT")):
            fake_oxr[qk][vi, 2] = 0.015
        ark_deltas = derive_arkit52_deltas(fake_oxr, np.zeros((4, 3), dtype=np.float32))
        self.assertEqual(len(ark_deltas), len(ARKIT_52_EXPRESSIONS))
        for vi in range(4):
            self.assertAlmostEqual(float(ark_deltas["mouthFunnel"][vi, 2]), 0.015, places=4)

        # Schema validates GENERATE_BODY and UPDATE_BODY with body height/build controls
        for op_name in ("GENERATE_BODY", "UPDATE_BODY"):
            op = validate_operation({
                "kind": "gnm_head_studio",
                "target": SCENE,
                "parameters": {
                    "operation": op_name,
                    "body_object": "Angelo_GNM_Body",
                    "body": {"height_m": 1.82, "build": 0.4},
                },
            })
            self.assertEqual(op["parameters"]["operation"], op_name)

        # Parity check: every GNM_OPERATIONS enum appears in native_coverage.rst and gnm_body.rst
        cov_txt = (ROOT / "doc/angelo/native_coverage.rst").read_text(encoding="utf-8")
        doc_txt = (ROOT / "doc/angelo/gnm_body.rst").read_text(encoding="utf-8")
        for op_name in GNM_OPERATIONS:
            self.assertIn(op_name, cov_txt, f"{op_name} missing from native_coverage.rst")
            self.assertIn(op_name, doc_txt, f"{op_name} missing from gnm_body.rst")

    def test_char_studio_card_gnm_body_mode_ltr_and_rtl(self):
        from unittest import mock
        from angelo_agent import card_kit as kit, ui_text

        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        src = _FakeCharSource()
        card = cs_card.CharStudioCard(src)
        host = _FakeHost()
        card.select_target_tab("body")
        self.assertTrue(card.head_open)
        self.assertEqual(card.gnm_mode, "BODY")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
        card.act("toggle_gnm_licence", None, host)
        self.assertTrue(card.gnm_accept_licence)
        card.act("gnm_generate_body", None, host)
        card.act("gnm_update_body", None, host)
        card.act("gnm_download_body", None, host)
        self.assertEqual([c[0] for c in src.calls[-3:]], ["gnm_generate_body", "gnm_update_body", "gnm_download_body"])
        self.assertTrue(src.calls[-1][1]["gnm_accept_licence"])

    def test_glr_small_roi_and_closed_mouth_tongue_gate(self):
        from angelo_agent.studios.mocap_studio.solve.face_glr import (
            GLRHeadRig,
            compute_square_face_roi,
            roi_to_full_image,
        )

        # 448x448 square ROI round-trip accuracy
        pts_in = np.array([[420.0, 220.0], [560.0, 220.0], [490.0, 340.0]], dtype=np.float64)
        roi = compute_square_face_roi(pts_in, img_w=1280, img_h=720, roi_size=448, expansion_factor=0.2)
        self.assertEqual(roi["roi_size"], 448)
        u_roi = (pts_in[:, 0] - roi["x0"]) * roi["scale"]
        v_roi = (pts_in[:, 1] - roi["y0"]) * roi["scale"]
        back_uv, back_var = roi_to_full_image(np.stack((u_roi, v_roi), axis=-1), np.ones((3, 2)), roi)
        np.testing.assert_allclose(back_uv, pts_in, atol=1e-6)
        self.assertTrue(bool(np.all(back_var > 0.0)))

        # Synthetic 40-landmark GLR rig verifies closed-mouth tongue gate zeroes all 5 tongue weights
        n_lm = 40
        rng = np.random.default_rng(42)
        t_lm = rng.uniform(-0.07, 0.07, size=(n_lm, 3)).astype(np.float64)
        t_lm[:, 1] += 0.20
        t_lm[:, 2] += 0.08
        # Put upper lip (idx 0) and lower lip (idx 1) 1 mm apart (closed mouth <= 4 mm!)
        t_lm[0] = (0.0, 0.1905, 0.11)
        t_lm[1] = (0.0, 0.1895, 0.11)
        tongue_mask = np.zeros(n_lm, dtype=bool)
        tongue_mask[-6:] = True
        expr60 = np.zeros((60, n_lm, 3), dtype=np.float64)
        # Give tongue expressions strong displacement on tongue landmarks
        expr60[55:, tongue_mask, 2] = 0.03
        rig = GLRHeadRig(
            landmark_indices=np.arange(n_lm, dtype=np.int32),
            template_lm=t_lm,
            id_basis_lm=np.zeros((4, n_lm, 3), dtype=np.float64),
            expr_basis_60_lm=expr60,
            sw_left_eye=np.zeros(n_lm, dtype=np.float64),
            sw_right_eye=np.zeros(n_lm, dtype=np.float64),
            eye_center_l=np.array((0.03, 0.25, 0.08)),
            eye_center_r=np.array((-0.03, 0.25, 0.08)),
            tongue_mask=tongue_mask,
            upper_lip_idx=np.array([0], dtype=np.int32),
            lower_lip_idx=np.array([1], dtype=np.int32),
        )
        # Project closed mouth with fake noisy tongue landmarks (right-handed OpenCV camera facing GNM +Z: diag(1, -1, -1))
        R_cam = np.diag((1.0, -1.0, -1.0))
        t_cam = np.array((0.0, 0.20, 0.80))
        pts_cam = (t_lm @ R_cam.T) + t_cam[None, :]
        pts_cam[tongue_mask, 2] -= 0.025  # simulate spurious tongue pull while lips are sealed
        f = 900.0
        uv = np.stack((f * pts_cam[:, 0] / pts_cam[:, 2] + 640.0, f * pts_cam[:, 1] / pts_cam[:, 2] + 360.0), axis=-1)
        sig = np.full(n_lm, 1.5, dtype=np.float64)
        st = rig.solve_frame(uv, sig, beta=np.zeros(4), focal_px=f, cx=640.0, cy=360.0, n_iters=6)
        self.assertFalse(st["tongue_accepted"])
        self.assertAlmostEqual(float(np.max(st["oxr68"][63:68])), 0.0, places=6)

        # 2. Central finite-difference Jacobian verification (< 1e-5 error on pose, w60, beta, focal!)
        import math
        from angelo_agent.studios.mocap_studio.solve.face_glr import _rodrigues, _rot_to_rodrigues

        # _rot_to_rodrigues exact round-trip at theta = pi (all 3 principal half-turns!)
        for R_pi in (np.diag((1.0, -1.0, -1.0)), np.diag((-1.0, 1.0, -1.0)), np.diag((-1.0, -1.0, 1.0))):
            rv = _rot_to_rodrigues(R_pi)
            np.testing.assert_allclose(_rodrigues(rv), R_pi, atol=1e-7)

        # Check analytic Jacobian in _linearize_frame matches central finite difference on un-clamped Huber residuals
        id_b = rng.normal(0.0, 0.005, size=(4, n_lm, 3)).astype(np.float64)
        ex_b = np.zeros((60, n_lm, 3), dtype=np.float64)
        ex_b[:5] = rng.normal(0.0, 0.008, size=(5, n_lm, 3))
        rig_fd = GLRHeadRig(
            landmark_indices=np.arange(n_lm, dtype=np.int32),
            template_lm=t_lm, id_basis_lm=id_b, expr_basis_60_lm=ex_b,
            sw_left_eye=np.zeros(n_lm, dtype=np.float64), sw_right_eye=np.zeros(n_lm, dtype=np.float64),
            eye_center_l=np.array((0.03, 0.25, 0.08)), eye_center_r=np.array((-0.03, 0.25, 0.08)),
            tongue_mask=tongue_mask, upper_lip_idx=np.array([0], dtype=np.int32), lower_lip_idx=np.array([1], dtype=np.int32),
        )
        rvec0 = np.array((math.pi - 0.12, 0.08, -0.05), dtype=np.float64)
        tvec0 = np.array((0.03, 0.18, 0.85), dtype=np.float64)
        beta0 = np.array((0.2, -0.1, 0.05, 0.0), dtype=np.float64)
        w0 = np.zeros(60, dtype=np.float64)
        w0[0] = 0.25
        g0 = np.zeros(4, dtype=np.float64)
        uv_ref, _ = rig_fd.project(rig_fd.eval_local_landmarks(beta0, w0, g0), rvec0, tvec0, f, 640.0, 360.0)
        # Tiny perturbation keeps Huber weight == 1.0 everywhere so H_ll = J^T J + prior matches FD exactly!
        obs_uv = uv_ref + rng.normal(0.0, 0.3, size=uv_ref.shape)
        obs_sig = np.full(n_lm, 2.0, dtype=np.float64)

        def _data_cost(rv, tv, bt, ww, foc):
            pred, _ = rig_fd.project(rig_fd.eval_local_landmarks(bt, ww, g0), rv, tv, foc, 640.0, 360.0)
            diff = (pred - obs_uv) / obs_sig[:, None]
            return 0.5 * float(np.sum(diff * diff))

        lin = rig_fd._linearize_frame(
            obs_uv, obs_sig, beta0, w0, g0, rvec0, tvec0, f, 640.0, 360.0,
            include_beta=True, n_beta_active=4, include_focal=True,
        )
        eps = 1e-6
        R0 = _rodrigues(rvec0)
        # Pose gradient (first 6 entries have zero prior gradient, pure data gradient!)
        for k in range(3):
            e = np.zeros(3)
            e[k] = eps
            cp = _data_cost(_rot_to_rodrigues(_rodrigues(e) @ R0), tvec0, beta0, w0, f)
            cm = _data_cost(_rot_to_rodrigues(_rodrigues(-e) @ R0), tvec0, beta0, w0, f)
            fd_g = (cp - cm) / (2.0 * eps)
            self.assertLess(abs(lin["g_l"][k] - fd_g) / max(1.0, abs(fd_g)), 1e-5, f"rot grad mismatch axis {k}")
        for k in range(3):
            e = np.zeros(3)
            e[k] = eps
            fd_g = (_data_cost(rvec0, tvec0 + e, beta0, w0, f) - _data_cost(rvec0, tvec0 - e, beta0, w0, f)) / (2.0 * eps)
            self.assertLess(abs(lin["g_l"][3 + k] - fd_g) / max(1.0, abs(fd_g)), 1e-5, f"trans grad mismatch axis {k}")
        # Focal gradient (scaled by 1000.0)
        fd_f = (_data_cost(rvec0, tvec0, beta0, w0, f + 1000.0 * eps) - _data_cost(rvec0, tvec0, beta0, w0, f - 1000.0 * eps)) / (2.0 * eps)
        self.assertLess(abs(lin["g_g"][4] - fd_f) / max(1.0, abs(fd_f)), 1e-5, "focal grad mismatch")

        # 3. NaN sigma immunity + right-handed frontal face returns near-identity Blender head rotation
        obs_sig_nan = obs_sig.copy()
        obs_sig_nan[2] = float("nan")
        obs_uv_nan = uv.copy()
        obs_uv_nan[3, 0] = float("nan")
        seq = rig.solve_sequence(obs_uv_nan[None, ...], obs_sig_nan[None, ...], img_w=1280, img_h=720, focal_init=f, calibrate=False)
        self.assertTrue(bool(np.all(np.isfinite(seq["oxr68"]))))
        self.assertTrue(bool(seq["head_rot_valid"][0]))
        np.testing.assert_allclose(seq["head_rot_bl"][0], np.eye(3), atol=0.05)

    def test_audit_registry_body_chaining_and_model_catalogue_urls(self):
        import importlib.util
        from angelo_agent import action_v400_registry, motion_models

        # 1. Staged GENERATE_BODY -> UPDATE_BODY validates cleanly without requiring 'Angelo_GNM_Head'
        import types
        gen_op = validate_operation({
            "kind": "gnm_head_studio", "target": SCENE,
            "parameters": {"operation": "GENERATE_BODY", "body_object": "HeroBody"},
        })
        upd_op = validate_operation({
            "kind": "gnm_head_studio", "target": SCENE,
            "parameters": {"operation": "UPDATE_BODY", "body_object": "HeroBody", "body": {"height_m": 1.80}},
        })
        fake_ctx = types.SimpleNamespace(extras={}, aliases={}, objects={})
        action_v400_registry._validate_and_queue_staged(fake_ctx, gen_op)
        self.assertIn("HeroBody", fake_ctx.extras["v400_live_ops"][0]["will_create"])
        action_v400_registry._validate_and_queue_staged(fake_ctx, upd_op)
        self.assertIn("HeroBody", action_v400_registry.v400_written_extra(upd_op))

        # 2. Apache-2.0 LICENSE pinned on all 4 new models & MediaPipe GCS bucket URL has no invalid prefix
        lic_bytes = (ROOT / "scripts/angelo/model_licences/apache-2.0.txt").read_bytes()
        import hashlib
        lic_sha = hashlib.sha256(lic_bytes).hexdigest()
        for mid in ("gnm-v4-openxr-head", "gnm-v4-body", "glr-v4-small", "mediapipe-tasks-vision"):
            mod = motion_models.MODELS[mid]
            lic_f = next((f for f in mod.files if f.path == "LICENSE"), None)
            self.assertIsNotNone(lic_f, f"{mid} missing Apache-2.0 LICENSE entry")
            self.assertEqual(lic_f.size, len(lic_bytes))
            self.assertEqual(lic_f.sha256, lic_sha)
        pub_spec = importlib.util.spec_from_file_location("publish_models", ROOT / "scripts/angelo/publish_models.py")
        pub_mod = importlib.util.module_from_spec(pub_spec)
        pub_spec.loader.exec_module(pub_mod)
        mp_mod = motion_models.MODELS["mediapipe-tasks-vision"]
        mp_url = pub_mod.upstream_urls(mp_mod, mp_mod.files[0])[0]
        self.assertTrue(
            mp_url.startswith("https://storage.googleapis.com/mediapipe-models/pose_landmarker/"),
            mp_url,
        )

    def test_xhigh_audit_twist_double_cover_partial_update_schema_and_card_ux(self):
        import importlib.util
        import math
        import types
        from unittest import mock
        from angelo_agent import card_kit as kit, char_studio_card, ui_text
        from angelo_agent.studios.gnm_head.body_model import resolve_gnm_body_pack_status

        # 1. Twist-driver double-cover invariance: q and -q evaluate to the exact same twist angle!
        # Formula from body_rig.py: s2 * atan2(-(dot) if w < 0 else (dot), abs(w))
        rng = np.random.default_rng(7)
        for _ in range(30):
            ax = rng.normal(size=3)
            ax /= np.linalg.norm(ax)
            ang = float(rng.uniform(-math.pi, math.pi))
            q = np.array([math.cos(ang * 0.5), *(math.sin(ang * 0.5) * ax)])
            twist_axis = rng.normal(size=3)
            twist_axis /= np.linalg.norm(twist_axis)
            s2 = 2.0 * 0.5

            def _eval_driver(qv):
                w, x, y, z = float(qv[0]), float(qv[1]), float(qv[2]), float(qv[3])
                dot = twist_axis[0] * x + twist_axis[1] * y + twist_axis[2] * z
                return s2 * math.atan2(-dot if w < 0.0 else dot, abs(w))

            self.assertAlmostEqual(_eval_driver(q), _eval_driver(-q), places=10)

        # 2. Schema canonicalization preserves partial UPDATE_BODY fields, nullable frame_count & pack="BOTH"
        upd = validate_operation({
            "kind": "gnm_head_studio", "target": SCENE,
            "parameters": {"operation": "UPDATE_BODY", "body_object": "HeroBody", "body": {"legs": 0.6}},
        })
        body_p = upd["parameters"]["body"]
        self.assertAlmostEqual(body_p["legs"], 0.6, places=5)
        for omitted in ("height_m", "build", "arms", "shoulders", "twist_rig", "preview_green"):
            self.assertIsNone(body_p[omitted], f"omitted body.{omitted} should stay None")

        vfc = validate_operation({
            "kind": "gnm_head_studio", "target": SCENE,
            "parameters": {"operation": "VIDEO_FACE_CAPTURE", "video_path": "clip.mp4"},
        })
        self.assertIsNone(vfc["parameters"]["frame_count"])
        self.assertIsNone(vfc["parameters"]["shape_standard"])

        both_pack = validate_operation({
            "kind": "gnm_head_studio", "target": SCENE,
            "parameters": {"operation": "PACK_STATUS", "pack": "BOTH"},
        })
        self.assertEqual(both_pack["parameters"]["pack"], "BOTH")

        # 3. CharStudioCard GNM Body UX: default OPENXR_68, preview_green toggle, pack chips, Retry & animated
        class _View:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                raw = str(text or "")
                return [(raw, None)] if raw else []

        class _Host:
            def close(self, _r): pass
            def redraw(self): pass

        calls = []
        state = {
            "snap": char_studio_card.Snapshot(
                object_name="HeroBody", tri_count=37105,
                gnm_head_installed=False, gnm_body_installed=False,
                gnm_setup_running=True, gnm_setup_failed=False,
                gnm_setup_status="Downloading GNM Body (45%)…",
            ),
        }
        src = types.SimpleNamespace(
            snapshot=lambda: state["snap"],
            apply=lambda action, host, params=None: (calls.append((action, params)) or True, "info", action, ""),
        )
        card = char_studio_card.CharStudioCard(src)
        card.select_target_tab("body")
        self.assertEqual(card.gnm_mode, "BODY")
        self.assertEqual(card.gnm_standard, "OPENXR_68")
        card.version()
        self.assertTrue(card.animated)
        card.act("toggle_gnm_preview_green", None, _Host())
        self.assertTrue(card.gnm_preview_green)
        card.act("gnm_generate_body", None, _Host())
        self.assertTrue(calls[-1][1]["gnm_preview_green"])
        # Failed download stops animation & enables Retry once licence accepted
        state["snap"] = char_studio_card.Snapshot(
            object_name="HeroBody", tri_count=37105,
            gnm_head_installed=False, gnm_body_installed=False,
            gnm_setup_running=False, gnm_setup_failed=True,
            gnm_setup_status="GNM Body download failed (network error)",
        )
        card.version()
        self.assertFalse(card.animated)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(_View(), 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)

        # 4. Fast readiness check avoids SHA-256 hashing while remaining symlink-safe
        with tempfile.TemporaryDirectory() as td:
            fake_body = Path(td) / "gnm_body.npz"
            fake_body.write_bytes(b"NPZ_STUB")
            st_fast = resolve_gnm_body_pack_status(str(fake_body), verify_hash=False)
            self.assertTrue(st_fast["installed"])
            self.assertEqual(st_fast["sha256"], "")

        # 5. publish_models.check_mirror classifies 200 vs 404 cleanly
        pub_spec = importlib.util.spec_from_file_location("publish_models", ROOT / "scripts/angelo/publish_models.py")
        pub_mod = importlib.util.module_from_spec(pub_spec)
        pub_spec.loader.exec_module(pub_mod)
        models = pub_mod.catalogue()
        import urllib.error

        def _fake_open(req, timeout=30):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

        with mock.patch.object(pub_mod.urllib.request, "urlopen", side_effect=_fake_open):
            rep = pub_mod.check_mirror(models, ["gnm-v4-body"])
        self.assertFalse(rep["ok"])
        self.assertGreaterEqual(len(rep["missing"]), 3)


if __name__ == "__main__":
    unittest.main()
