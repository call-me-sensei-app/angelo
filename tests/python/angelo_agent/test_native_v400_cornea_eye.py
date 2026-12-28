# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit, optics property sweep, emitter, security, discovery & Character Studio UX tests for v4.0.0 cornea_eye."""

import suite_isolation  # noqa: F401

import builtins
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card,
    action_v400_registry as v4r,
    agent_catalog_examples,
    agent_catalog_ux,
    agent_discovery_guides,
    char_studio_card,
    external_mcp_tools,
    feature_guide,
    studio_command_palette as pal,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.ui_shell import projections as ui_proj  # noqa: E402
from angelo_agent.v300_path_guard import server_confinement  # noqa: E402
from angelo_agent.studios.cornea_eye import emitters, optics, spec  # noqa: E402


def _rot_matrix_zyx(yaw: float, pitch: float, roll: float):
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def _mul_mv(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


class CorneaEyeOpticsPropertyTests(unittest.TestCase):
    def test_no_numpy_no_bpy_pure_python_imports(self):
        real_import = builtins.__import__

        def _guarded(name, *args, **kwargs):
            root = name.split(".", 1)[0]
            if root in ("bpy", "bmesh", "mathutils", "numpy"):
                raise ImportError(f"Blocked {name}")
            return real_import(name, *args, **kwargs)

        saved = {}
        for mod in list(sys.modules):
            if mod.startswith("angelo_agent.studios.cornea_eye.") and mod.rsplit(".", 1)[-1] in (
                "spec", "optics", "emitters", "emit_unity", "emit_engines", "emit_three", "card_section"
            ):
                saved[mod] = sys.modules.pop(mod)
        try:
            builtins.__import__ = _guarded
            for sub in ("spec", "optics", "emitters", "emit_unity", "emit_engines", "emit_three", "card_section"):
                __import__(f"angelo_agent.studios.cornea_eye.{sub}")
        finally:
            builtins.__import__ = real_import
            sys.modules.update(saved)

    def test_module_line_hygiene_and_gaze_uv_gltf_roundtrip(self):
        pkg_dir = ROOT / "scripts/addons_core/angelo_agent/studios/cornea_eye"
        for pyf in sorted(pkg_dir.glob("*.py")):
            lines = len(pyf.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, 500, f"{pyf.name} has {lines} lines (> 500)")

        # Packed [0, 1] UV1 gaze round-trip for OpenGL and glTF/DirectX V-flipped coordinates
        for gx, gy in ((0.0, 0.0), (0.62, -0.41), (-0.95, 0.25), (0.998, -0.998)):
            u, v = optics.encode_gaze_uv(gx, gy)
            self.assertTrue(0.001 <= u <= 0.999 and 0.001 <= v <= 0.999)
            rx, ry = optics.decode_gaze_uv(u, v, flip_v=False)
            self.assertAlmostEqual(rx, gx, places=6)
            self.assertAlmostEqual(ry, gy, places=6)
            fx, fy = optics.decode_gaze_uv(u, 1.0 - v, flip_v=True)
            self.assertAlmostEqual(fx, gx, places=6)
            self.assertAlmostEqual(fy, gy, places=6)

        # Sign-stable concave bowl quadratic across B < 0 and B >= 0 transition
        anat = optics.eye_anatomy_meters()
        taus = []
        for ta in (-0.95, -0.5, -0.2, -0.05, 0.0, 0.05, 0.25):
            tau, _, _, _, _ = optics.intersect_concave_bowl(
                0.004, 0.0, 0.0025, ta, -0.8, 0.0, anat["r_l"], 0.0018, anat["tau_max"],
            )
            self.assertTrue(math.isfinite(tau) and 0.0 <= tau <= anat["tau_max"] + 1e-9)
            taus.append(tau)
        # B < 0 case must produce strictly positive root, never collapse to 0 or jump to NaN
        self.assertGreater(taus[-1], 0.0)

    def test_partial_update_param_preservation(self):
        base = spec.resolve_eye_params({"preset": "FELINE", "iris_image_weight": 0.85, "eyeball_radius_mm": 14.0})
        self.assertEqual(base["preset"], "FELINE")
        self.assertEqual(base["pupil_shape"], "SLIT_V")
        # Partial update with preset=None preserves FELINE, SLIT_V, dims & iris_image_weight
        patched = spec.resolve_eye_params({"preset": None, "pupil_dilation": 0.62}, base_params=base)
        self.assertEqual(patched["preset"], "FELINE")
        self.assertEqual(patched["pupil_shape"], "SLIT_V")
        self.assertAlmostEqual(patched["pupil_dilation"], 0.62, places=6)
        self.assertAlmostEqual(patched["iris_image_weight"], 0.85, places=6)
        self.assertAlmostEqual(patched["eyeball_radius_mm"], 14.0, places=6)
        # Explicit preset switch resets optical style to GOAT/SLIT_H while keeping dims & image weight
        switched = spec.resolve_eye_params({"preset": "GOAT"}, base_params=base)
        self.assertEqual(switched["preset"], "GOAT")
        self.assertEqual(switched["pupil_shape"], "SLIT_H")
        self.assertAlmostEqual(switched["iris_image_weight"], 0.85, places=6)
        self.assertAlmostEqual(switched["eyeball_radius_mm"], 14.0, places=6)

    def test_seeded_optics_sweep_finite_and_grazing_safe(self):
        rng = random.Random(20261225)
        anat = optics.eye_anatomy_meters()
        for _ in range(400):
            ior = rng.uniform(1.0, 1.6)
            bowl_c = rng.uniform(0.0, 1.5)
            dil = rng.uniform(0.0, 1.0)
            shape = rng.choice(spec.EYE_PUPIL_SHAPES)
            theta = rng.uniform(0.0, math.pi)
            phi = rng.uniform(0.0, 2.0 * math.pi)
            pos, nrm = optics.cornea_profile_point_and_normal(theta, phi, anat)
            # Include extreme 89.99 deg grazing & slightly back-facing perturbed normals
            elev = rng.choice([0.00017, 0.005, 0.2, 0.8, 1.5])
            az = rng.uniform(0.0, 2.0 * math.pi)
            view = (math.cos(elev) * math.cos(az), -math.sin(elev), math.cos(elev) * math.sin(az))
            if rng.random() < 0.15:
                nrm = (-nrm[0], -nrm[1], -nrm[2])
            res = optics.evaluate_eye_sample(
                pos, nrm, view, ior=ior, bowl_curvature=bowl_c, pupil_dilation=dil, pupil_shape=shape,
            )
            for k in ("tau", "rho", "r_p", "q", "rho_tex", "pupil_mask", "sclera_mask", "fresnel"):
                val = res[k]
                self.assertTrue(math.isfinite(val), f"Non-finite {k}={val}")
            self.assertGreaterEqual(res["tau"], 0.0)
            self.assertLessEqual(res["tau"], anat["tau_max"] + 1e-9)
            self.assertTrue(all(math.isfinite(x) for x in res["n_eff"]))
            self.assertAlmostEqual(math.sqrt(sum(x * x for x in res["n_eff"])), 1.0, places=5)

    def test_concave_bowl_plane_limit_exact(self):
        anat = optics.eye_anatomy_meters()
        tau, hu, hv, rho, _ = optics.intersect_concave_bowl(
            0.002, -0.001, 0.003, -0.85, 0.35, -0.25, anat["r_l"], 0.0, anat["tau_max"],
        )
        expected_tau = 0.003 / 0.85
        self.assertAlmostEqual(tau, expected_tau, places=7)
        self.assertAlmostEqual(hu, 0.002 + expected_tau * 0.35, places=7)
        self.assertAlmostEqual(hv, -0.001 - expected_tau * 0.25, places=7)
        self.assertGreater(rho, 0.0)

    def test_vesica_pupil_boundaries_and_stability(self):
        # Circle limit a == b
        for ang in (0.0, 0.4, 1.1, math.pi / 2.0):
            r = optics.pupil_boundary_radius(math.cos(ang), math.sin(ang), 0.35, 0.35, "SLIT_V")
            self.assertAlmostEqual(r, 0.35, places=6)
        # Vertical slit: r(0 deg) == a, r(90 deg) == b
        self.assertAlmostEqual(optics.pupil_boundary_radius(1.0, 0.0, 0.08, 0.68, "SLIT_V"), 0.08, places=6)
        self.assertAlmostEqual(optics.pupil_boundary_radius(0.0, 1.0, 0.08, 0.68, "SLIT_V"), 0.68, places=6)
        # Horizontal slit swaps axes
        self.assertAlmostEqual(optics.pupil_boundary_radius(1.0, 0.0, 0.08, 0.68, "SLIT_H"), 0.68, places=6)
        self.assertAlmostEqual(optics.pupil_boundary_radius(0.0, 1.0, 0.08, 0.68, "SLIT_H"), 0.08, places=6)
        # Extreme closing slit a -> 0 remains finite and positive
        r_tiny = optics.pupil_boundary_radius(0.7071, 0.7071, 1e-6, 0.70, "SLIT_V")
        self.assertTrue(math.isfinite(r_tiny) and r_tiny > 0.0)

        # Exact conjugate Euclidean vesica SDF: zero on boundary, -a at origin, |grad| ~ 1, circle limit
        self.assertAlmostEqual(optics.vesica_signed_distance(0.08, 0.0, 0.08, 0.68, "SLIT_V"), 0.0, places=6)
        self.assertAlmostEqual(optics.vesica_signed_distance(0.0, 0.68, 0.08, 0.68, "SLIT_V"), 0.0, places=6)
        self.assertAlmostEqual(optics.vesica_signed_distance(0.0, 0.0, 0.08, 0.68, "SLIT_V"), -0.08, places=6)
        self.assertAlmostEqual(optics.vesica_signed_distance(0.68, 0.0, 0.08, 0.68, "SLIT_H"), 0.0, places=6)
        self.assertAlmostEqual(optics.vesica_signed_distance(0.0, 0.08, 0.08, 0.68, "SLIT_H"), 0.0, places=6)
        self.assertGreater(optics.vesica_signed_distance(0.18, 0.0, 0.08, 0.68, "SLIT_V"), 0.09)
        # Circle limit a == b reduces to Euclidean rho - b
        self.assertAlmostEqual(optics.vesica_signed_distance(0.3, 0.4, 0.35, 0.35, "SLIT_V"), 0.15, places=6)
        # Unit-gradient check along vertical slit wall (eliminates equator pinch)
        eps = 1e-5
        s0 = optics.vesica_signed_distance(0.08, 0.20, 0.08, 0.68, "SLIT_V")
        gx = (optics.vesica_signed_distance(0.08 + eps, 0.20, 0.08, 0.68, "SLIT_V") - s0) / eps
        gy = (optics.vesica_signed_distance(0.08, 0.20 + eps, 0.08, 0.68, "SLIT_V") - s0) / eps
        self.assertAlmostEqual(math.hypot(gx, gy), 1.0, places=3)
        # Stable as a -> 1e-6
        self.assertTrue(math.isfinite(optics.vesica_signed_distance(0.05, 0.2, 1e-6, 0.70, "SLIT_V")))

    def test_dilation_continuity_and_analytic_profile_normals(self):
        q0, rt0 = optics.dilation_remap(0.32, 0.32, 0.30)
        self.assertAlmostEqual(q0, 0.0, places=7)
        self.assertAlmostEqual(rt0, 0.30, places=7)
        q1, rt1 = optics.dilation_remap(1.0, 0.32, 0.30)
        self.assertAlmostEqual(q1, 1.0, places=7)
        self.assertAlmostEqual(rt1, 1.0, places=7)

        anat = optics.eye_anatomy_meters()
        eps = 1e-5
        for theta in (0.12, 0.35, 0.51, 0.85, 1.80):
            p0, n_ana = optics.cornea_profile_point_and_normal(theta, 0.7, anat)
            pt, _ = optics.cornea_profile_point_and_normal(theta + eps, 0.7, anat)
            pp, _ = optics.cornea_profile_point_and_normal(theta, 0.7 + eps, anat)
            dpt = tuple((pt[i] - p0[i]) / eps for i in range(3))
            dpp = tuple((pp[i] - p0[i]) / eps for i in range(3))
            # Outward normal from cross(dpp, dpt)
            n_fd = optics._norm(optics._cross(dpp, dpt))
            if optics._dot(n_fd, n_ana) < 0:
                n_fd = tuple(-x for x in n_fd)
            ang_err = math.degrees(math.acos(max(-1.0, min(1.0, optics._dot(n_fd, n_ana)))))
            self.assertLess(ang_err, 0.15, f"Normal error {ang_err:.3f} deg at theta={theta}")

    def test_uv_non_overlap_and_skinned_gaze_reconstruction(self):
        anat = optics.eye_anatomy_meters()
        prev_r = -1.0
        for step in range(40):
            theta = (math.pi * step) / 39.0
            pos, _ = optics.cornea_profile_point_and_normal(theta, 0.3, anat)
            u, v = optics.encode_uv_planar_polar(pos[0], pos[2], -pos[1], anat)
            self.assertTrue(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0)
            uv_r = math.hypot(u - 0.5, v - 0.5)
            self.assertGreaterEqual(uv_r, prev_r - 1e-7)
            prev_r = uv_r

        # Random 3D rigid rotations of a skinned eye preserve reconstructed gaze < 0.1 deg for both handednesses
        rng = random.Random(77)
        f_rest = (0.0, -1.0, 0.0)
        for sign in (1.0, -1.0):
            for _ in range(50):
                theta = rng.uniform(0.05, 0.60)
                phi = rng.uniform(0.0, 2.0 * math.pi)
                _, n_rest = optics.cornea_profile_point_and_normal(theta, phi, anat)
                t_raw = (1.0, 0.0, 0.0)
                td = optics._dot(t_raw, n_rest)
                t_rest = optics._norm(tuple(t_raw[i] - td * n_rest[i] for i in range(3)))
                b_raw = optics._cross(n_rest, t_rest)
                b_rest = optics._norm(tuple(sign * b_raw[i] for i in range(3)))
                gxy = (optics._dot(f_rest, t_rest), optics._dot(f_rest, b_rest))

                rm = _rot_matrix_zyx(rng.uniform(-3, 3), rng.uniform(-1.5, 1.5), rng.uniform(-3, 3))
                f_rot = _mul_mv(rm, f_rest)
                n_rot = _mul_mv(rm, n_rest)
                t_rot = _mul_mv(rm, t_rest)
                f_rec, eu_rec, ev_rec = optics.reconstruct_eye_frame_from_uv(n_rot, t_rot, sign, gxy)
                err_deg = math.degrees(math.acos(max(-1.0, min(1.0, optics._dot(f_rot, f_rec)))))
                self.assertLess(err_deg, 0.1)
                self.assertLess(abs(optics._dot(f_rec, eu_rec)), 1e-5)
                self.assertLess(abs(optics._dot(f_rec, ev_rec)), 1e-5)
                self.assertLess(abs(optics._dot(eu_rec, ev_rec)), 1e-5)


class CorneaEyeEmittersTests(unittest.TestCase):
    def test_emitters_mit_deterministic_and_target_contracts(self):
        b1 = emitters.generate_runtime_bundle({"preset": "FELINE"}, tier="DESKTOP")
        b2 = emitters.generate_runtime_bundle({"preset": "FELINE"}, tier="DESKTOP")
        self.assertEqual(b1["manifest"], b2["manifest"])
        self.assertEqual(set(b1["targets"]), set(spec.EYE_RUNTIME_TARGETS))

        for rel, content in b1["files"].items():
            if rel.endswith((".shader", ".gdshader", ".hlsl", ".py", ".js")):
                self.assertIn("SPDX-License-Identifier: MIT", content, f"{rel} missing MIT SPDX")
                self.assertNotIn("GPL", content, f"{rel} leaked GPL token")
            self.assertNotIn("50 ALU", content)

        vrc = b1["files"]["vrchat_builtin/AngeloCorneaEye_VRChat.shader"]
        for tok in (
            "ForwardBase", "ForwardAdd", "UNITY_VERTEX_OUTPUT_STEREO", "VRCFallback", "ShadowCaster",
            "UNITY_INITIALIZE_OUTPUT", "unity_SpecCube0", "AngeloRefractCornea", "AngeloShadeIris",
        ):
            self.assertIn(tok, vrc)
        self.assertIn("VRChat Quest", b1["files"]["vrchat_builtin/QUEST_README.md"])

        urp = b1["files"]["unity_urp/AngeloCorneaEye_URP.shader"]
        for tok in (
            "UniversalForwardOnly", "LIGHT_LOOP_BEGIN", "LIGHT_LOOP_END", "DepthOnly", "DepthNormals",
            "ShadowCaster", "HLSLINCLUDE", "CBUFFER_START(UnityPerMaterial)",
            "GetNormalizedScreenSpaceUV(IN.positionCS.xy)", "GlossyEnvironmentReflection",
            "_MAIN_LIGHT_SHADOWS_SCREEN", "_CASTING_PUNCTUAL_LIGHT_SHADOW",
        ):
            self.assertIn(tok, urp)

        gd = b1["files"]["godot4/AngeloCorneaEye.gdshader"]
        for tok in ("void light()", "UV2", "flip_gltf_v", "source_color", "CLEARCOAT", "front_m"):
            self.assertIn(tok, gd)

        ue_hlsl = b1["files"]["ue5/AngeloCorneaEye_UE5.hlsl"]
        ue_py = b1["files"]["ue5/build_angelo_cornea_eye_ue5.py"]
        for tok in ("OutIrisNormal", "OutPupilMask", "OutKeyLightRetro", "sdfSlit"):
            self.assertIn(tok, ue_hlsl)
        for tok in ("MSM_EYE", "CustomInput", "CustomOutput", "MP_BASE_COLOR", "MP_NORMAL", "MP_EMISSIVE_COLOR"):
            self.assertIn(tok, ue_py)
        self.assertNotIn("eval(", ue_py)

        tsl = b1["files"]["three_tsl/AngeloCorneaEye_TSL.js"]
        for tok in (
            "three/tsl", "LightingModel", "setupLightingModel",
            "normalView", "tangentView", "bitangentView", "positionViewDirection",
            "limbalColor", "scleraRedness", "frontMask",
        ):
            self.assertIn(tok, tsl)

        # DESKTOP vs MOBILE tier divergence across all 5 runtime targets
        b_mob = emitters.generate_runtime_bundle({"preset": "FELINE"}, tier="MOBILE")
        for target_prefix in ("vrchat_builtin/", "unity_urp/", "godot4/", "ue5/", "three_tsl/"):
            desk_src = {k: v for k, v in b1["files"].items() if k.startswith(target_prefix)}
            mob_src = {k: v for k, v in b_mob["files"].items() if k.startswith(target_prefix)}
            self.assertNotEqual(desk_src, mob_src, f"{target_prefix} DESKTOP and MOBILE outputs identical")

        with tempfile.TemporaryDirectory() as td:
            res = emitters.write_runtime_bundle(td, {"preset": "HUMAN_BLUE"}, targets=["VRCHAT_BUILTIN", "GODOT_4"], tier="MOBILE")
            self.assertEqual(res["tier"], "MOBILE")
            manifest = json.loads((Path(td) / "manifest.json").read_text(encoding="utf-8"))
            for rel, meta in manifest["files"].items():
                self.assertTrue((Path(td) / rel).is_file())
                self.assertEqual(meta["sha256"], res["files"][rel])

            # Symlinked subdirectory refusal (Windows-safe)
            outside = Path(td) / "outside_dir"
            outside.mkdir()
            out_root = Path(td) / "export_root"
            out_root.mkdir()
            sym_sub = out_root / "vrchat_builtin"
            try:
                os.symlink(outside, sym_sub, target_is_directory=True)
            except OSError:
                sym_sub = None
            if sym_sub is not None:
                with self.assertRaises(ValueError):
                    emitters.write_runtime_bundle(out_root, {"preset": "HUMAN_BLUE"}, targets=["VRCHAT_BUILTIN"])


class CorneaEyeContractDiscoveryAndUITests(unittest.TestCase):
    def test_schema_spec_rules_and_staging_guards(self):
        self.assertIn("cornea_eye_ops", action_catalog.ACTION_SCHEMAS)
        self.assertEqual(action_signature_card.classify_domain("cornea_eye_ops"), "Materials, Shaders & Compositor")
        scn_h = "s:00000001"
        v_insp = action_catalog.validate_operation({"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}})
        self.assertEqual(v_insp["parameters"]["operation"], "INSPECT")

        rules = v4r.v400_spec_rules()
        with self.assertRaises(ValueError):
            rules["cornea_eye_ops"]({"parameters": {"operation": "APPLY_MATERIAL", "ior": 2.1}}, {})
        with self.assertRaises(ValueError):
            rules["cornea_eye_ops"]({"parameters": {"operation": "BAKE_FALLBACK", "bake_size": 300}}, {})
        with self.assertRaises(ValueError):
            rules["cornea_eye_ops"]({"parameters": {"operation": "SET_IRIS_IMAGE"}}, {})
        with self.assertRaises(ValueError):
            rules["cornea_eye_ops"]({"parameters": {"operation": "EXPORT_RUNTIME", "dry_run": False}}, {})
        # Schema validation produces explicit None on nullable fields; dry_run=True needs no output_dir
        v_exp_dry = action_catalog.validate_operation(
            {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "EXPORT_RUNTIME", "dry_run": True}}
        )
        self.assertTrue(v_exp_dry["parameters"]["dry_run"])
        self.assertIsNone(v_exp_dry["parameters"]["preset"])
        v_img = action_catalog.validate_operation(
            {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "SET_IRIS_IMAGE", "iris_image": "Img"}}
        )
        self.assertIsNone(v_img["parameters"]["iris_pupil_ref"])

        # Read-only classification parity between action_v400_registry & agent_catalog_examples
        for op_d, exp_ro in (
            ({"kind": "cornea_eye_ops", "parameters": {"operation": "INSPECT"}}, True),
            ({"kind": "cornea_eye_ops", "parameters": {"operation": "DETECT"}}, True),
            ({"kind": "cornea_eye_ops", "parameters": {"operation": "EXPORT_RUNTIME", "dry_run": True}}, True),
            ({"kind": "cornea_eye_ops", "parameters": {"operation": "EXPORT_RUNTIME", "dry_run": False, "output_dir": "out"}}, False),
            ({"kind": "cornea_eye_ops", "parameters": {"operation": "BUILD_PAIR"}}, False),
        ):
            self.assertEqual(v4r.v400_read_only_target(op_d), exp_ro, str(op_d))
            self.assertEqual(agent_catalog_examples.is_read_only_operation(op_d), exp_ro, str(op_d))

        # Refusal code mapping for LINKED_DATA and PATH_REFUSED -> READ_ONLY
        for raw_code in ("LINKED_DATA", "PATH_REFUSED"):
            with self.assertRaises(RefusalError) as ctx_err:
                v4r._raise_if_failed("cornea_eye_ops", {"parameters": {}}, {"ok": False, "code": raw_code, "message": "blocked"})
            self.assertEqual(ctx_err.exception.code, "READ_ONLY")

        self.assertEqual(v4r.v400_work_counts("cornea_eye_ops", {"operation": "INSPECT"}, (0, 0, 0)), (0, 0, 0))
        self.assertGreater(v4r.v400_work_counts("cornea_eye_ops", {"operation": "BUILD_PAIR"}, (0, 0, 0))[0], 2000)

        # Staged PREVIEW queueing & name_prefix + path refusal
        ctx = SimpleNamespace(scene=SimpleNamespace(objects={}), extras={}, aliases={}, track_id=lambda _x: None)
        qrec = v4r.v400_apply_scene_or_create_kernel(ctx, {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "BUILD_PAIR"}})
        self.assertTrue(qrec["preview_only"])
        self.assertEqual(qrec["estimated"]["will_create"], ["Angelo_Eye_L", "Angelo_Eye_R"])
        qrec2 = v4r.v400_apply_scene_or_create_kernel(
            ctx, {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "BUILD_PAIR", "name_prefix": "Cat_Eye"}}
        )
        self.assertEqual(qrec2["estimated"]["will_create"], ["Cat_Eye_L", "Cat_Eye_R"])

        with tempfile.TemporaryDirectory() as td:
            real_f = Path(td) / "iris.png"
            real_f.write_bytes(b"not a valid png header")
            with server_confinement(td):
                # Corrupt image file header rejected at staging time via probe_image_header
                with self.assertRaises(RefusalError):
                    v4r.v400_apply_scene_or_create_kernel(
                        ctx,
                        {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "SET_IRIS_IMAGE", "iris_image_path": str(real_f)}},
                    )
                with self.assertRaises(RefusalError):
                    v4r.v400_apply_scene_or_create_kernel(
                        ctx,
                        {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "EXPORT_RUNTIME", "output_dir": "../../etc/evil"}},
                    )
            link_f = Path(td) / "sym_iris.png"
            try:
                os.symlink(real_f, link_f)
            except OSError:
                link_f = None
            if link_f is not None:
                with self.assertRaises(RefusalError):
                    v4r.v400_apply_scene_or_create_kernel(
                        ctx,
                        {"kind": "cornea_eye_ops", "target": scn_h, "parameters": {"operation": "SET_IRIS_IMAGE", "iris_image_path": str(link_f)}},
                    )

    def test_discovery_palette_guide_and_deferred_payload(self):
        for q in ("cornea", "eye", "iris", "pupil", "caustics", "eye shader", "iris parallax", "eyeshine", "tapetum", "vrchat", "slit pupil"):
            res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)
            self.assertIn("cornea_eye_ops", [m["kind"] for m in res["matches"]], f"ACTION search missed {q!r}")
        for q in ("cornea", "slit", "pupil", "refraction", "caustics", "eyeball"):
            feat_res = v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 5})
            self.assertIn("cornea_eye", [m["id"] for m in feat_res["matches"]], f"FEATURE search missed {q!r}")
        self.assertIn("cornea_eye", {g.id for g in feature_guide.GUIDES})
        self.assertIn("cornea_eye_ops", agent_discovery_guides.BUILTIN_STUDIO_SUMMARY)
        self.assertTrue(any("cornea" in " ".join(e.get("keywords", ())) for e in ui_proj.V400_MIGRATOR_ENTRIES))

        for q in ("cornea", "eyeshine", "vrchat"):
            hits = [c["id"] for c in pal.search_studio_commands(q)]
            self.assertIn("char_studio", hits, f"Palette missed char_studio for {q!r}")

        payload_bytes = len(json.dumps(external_mcp_tools.app_tools("deferred"), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(payload_bytes, 16384)
        for topic in ("beyond-blender", "anime-and-vroid", "unreal-and-engines"):
            self.assertIn("cornea_eye_ops", agent_discovery_guides.render_guide(topic), f"Guide {topic} missed cornea_eye_ops")
        for mode in ("compact", "deferred", "full"):
            self.assertIn("cornea_eye_ops", external_mcp_tools.app_tools(mode)["instructions"])

    def test_char_studio_card_eyes_tab(self):
        calls = []

        class _Src:
            def snapshot(self):
                return char_studio_card.Snapshot(object_name="Angelo_Eye_L", tri_count=1200)

            def apply(self, action, _host, params=None):
                calls.append((action, dict(params or {})))
                return True, char_studio_card.INFO_KIND, "OK", action

        class _Host:
            def redraw(self):
                pass

            def close(self, _r):
                pass

        card = char_studio_card.CharStudioCard(_Src())
        self.assertFalse(card.eyes_open)
        card.select_target_tab("head")
        self.assertTrue(card.head_open)
        card.select_target_tab("eyes")
        self.assertTrue(card.eyes_open)
        self.assertFalse(card.head_open)  # Accordion collapse!
        card.act("eye_preset", "FELINE", _Host())
        self.assertEqual(card.eye_preset, "FELINE")
        self.assertEqual(card.eye_pupil_shape, "SLIT_V")
        self.assertAlmostEqual(card.eye_retro, 1.4, places=3)
        self.assertAlmostEqual(card.eye_bowl, 0.65, places=3)
        card.act("eye_preset", "GOAT", _Host())
        self.assertEqual(card.eye_pupil_shape, "SLIT_H")
        card.act("eye_runtime_target", "UNITY_URP", _Host())
        card.act("eye_runtime_tier", "MOBILE", _Host())
        card.act("eye_build_pair", None, _Host())
        self.assertEqual(calls[-1][0], "eye_build_pair")
        self.assertEqual(calls[-1][1]["eye_preset"], "GOAT")
        self.assertEqual(calls[-1][1]["eye_pupil_shape"], "SLIT_H")
        self.assertEqual(calls[-1][1]["eye_runtime_target"], "UNITY_URP")
        self.assertEqual(calls[-1][1]["eye_runtime_tier"], "MOBILE")


if __name__ == "__main__":
    unittest.main()
