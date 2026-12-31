# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Dynamic 360° Camera-Axis Perspective Flattening (Guilty Gear wide-angle correction)."""

import suite_isolation  # noqa: F401

import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v400_registry as v4r,
    agent_catalog_data_v410,
    agent_catalog_ux,
    agent_discovery_guides_v400,
    anime_card,
    card_kit as kit,
    external_mcp_tools,
    feature_guide,
    shelves_migrator_spec as sms,
    studio_command_palette as pal,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios import manifest as studio_manifest  # noqa: E402
from angelo_agent.studios.puppet_25d.camera_flatten_math import (  # noqa: E402
    FLATTEN_MAX_SAFE,
    auto_fov_focal_from_projection,
    compute_blender_sensor_long_mm,
    compute_camera_flatten_mask,
    compute_effective_flatten,
    flatten_points_world,
    generate_engine_camera_flatten_shaders,
)
from angelo_agent.studios.puppet_25d.camera_flatten_nodes import (  # noqa: E402
    verify_camera_flatten_tree_policy,
)
from angelo_agent.studios.puppet_25d.camera_flatten_ops import (  # noqa: E402
    _is_head_accessory_name,
)
from angelo_agent.studios.puppet_25d.card_section import (  # noqa: E402
    infer_cam_flatten_preset,
    parse_cam_flatten_preset,
)
from angelo_agent.studios.puppet_25d.view_cheat_math import detect_head_facial_frame  # noqa: E402
from test_native_w3_ui_cards import FakeAnimeSource, FakeHost, FakeView, _hits, _notices, _patch_locale  # noqa: E402


def _make_head_mesh_points():
    pts = []
    for iz in range(17):
        z = -0.14 + (iz / 16.0) * 0.28
        for ia in range(24):
            ang = (ia / 24.0) * 2.0 * math.pi
            r = 0.05 if z < -0.10 else 0.11 * math.sqrt(max(0.02, 1.0 - ((z - 0.02) / 0.13) ** 2))
            pts.append((r * math.sin(ang), -r * math.cos(ang), z))
    return np.array(pts, dtype=np.float32)


class CameraFlattenOpticalMathTests(unittest.TestCase):
    def test_exact_telephoto_projective_equivalence_and_360_orbit(self):
        """A 20mm wide-angle lens with AUTO_FOV(85mm) projects pixel-for-pixel identically to an 85mm lens."""
        pts = _make_head_mesh_points().astype(np.float64)
        pivot = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        mask = np.ones((len(pts),), dtype=np.float64)

        f_wide = 20.0
        f_tele = 85.0
        k = compute_effective_flatten(
            flatten_mode="AUTO_FOV",
            target_focal_mm=f_tele,
            camera_focal_mm=f_wide,
            camera_sensor_width_mm=36.0,
            strength=1.0,
        )
        self.assertAlmostEqual(k, 1.0 - f_wide / f_tele, places=6)

        d_wide = 0.65
        d_tele = d_wide * (f_tele / f_wide)

        for yaw_deg, pitch_deg in ((0, 0), (45, 0), (90, 0), (180, 0), (-60, 25), (30, -20)):
            yw, pt = math.radians(yaw_deg), math.radians(pitch_deg)
            fwd = np.array([
                -math.sin(yw) * math.cos(pt),
                math.cos(yw) * math.cos(pt),
                -math.sin(pt),
            ], dtype=np.float64)
            fwd /= np.linalg.norm(fwd)
            up_ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            right = np.cross(fwd, up_ref)
            right /= np.linalg.norm(right)
            up = np.cross(right, fwd)

            cam_wide = pivot - fwd * d_wide
            cam_tele = pivot - fwd * d_tele

            pts_flat = flatten_points_world(
                pts, pivot, cam_wide, fwd, mask, effective_flatten=k, axis_mode="CAMERA_Z",
            )

            rel_w = pts_flat - cam_wide[None, :]
            u_wide = f_wide * ((rel_w @ right) / (rel_w @ fwd))
            v_wide = f_wide * ((rel_w @ up) / (rel_w @ fwd))

            rel_t = pts - cam_tele[None, :]
            u_tele = f_tele * ((rel_t @ right) / (rel_t @ fwd))
            v_tele = f_tele * ((rel_t @ up) / (rel_t @ fwd))

            max_err = max(float(np.abs(u_wide - u_tele).max()), float(np.abs(v_wide - v_tele).max()))
            self.assertLess(max_err, 1e-6, f"Telephoto equivalence broke at yaw={yaw_deg}, pitch={pitch_deg}: err={max_err}")

            orig_z = (pts - pivot[None, :]) @ fwd
            flat_z = (pts_flat - pivot[None, :]) @ fwd
            np.testing.assert_allclose(flat_z, (1.0 - k) * orig_z, atol=1e-6)

    def test_unified_long_edge_auto_fov_across_all_aspect_ratios_and_engines(self):
        """Blender GN, Python receipt & all 4 engine shaders (18 * min(|P00|, |P11|)) agree across ALL aspect ratios!"""
        lens = 18.0
        target = 85.0
        expected_k = 1.0 - lens / target  # 0.788235...

        for name, aspect, fit in (
            ("16:9", 16.0 / 9.0, "AUTO"),
            ("3:2", 3.0 / 2.0, "AUTO"),
            ("1:1", 1.0, "AUTO"),
            ("9:16_portrait", 9.0 / 16.0, "AUTO"),
            ("2.39:1_scope", 2.39, "AUTO"),
            ("16:9_horiz", 16.0 / 9.0, "HORIZONTAL"),
        ):
            s_long = compute_blender_sensor_long_mm(sensor_fit=fit, sensor_width_mm=36.0, sensor_height_mm=24.0, aspect=aspect)
            k_bl = compute_effective_flatten(
                flatten_mode="AUTO_FOV", target_focal_mm=target, camera_focal_mm=lens, camera_sensor_long_mm=s_long,
            )
            self.assertAlmostEqual(k_bl, expected_k, places=6, msg=f"Blender long-edge mismatch on {name}")

            # Simulate engine perspective projection matrix P[0][0], P[1][1] for matching long-edge FOV:
            if aspect >= 1.0:
                p00 = (2.0 * lens) / 36.0
                p11 = p00 * aspect
            else:
                p11 = (2.0 * lens) / 36.0
                p00 = p11 / aspect
            f_eq_shader = auto_fov_focal_from_projection(p00, p11)
            k_shader = max(0.0, min(FLATTEN_MAX_SAFE, 1.0 - f_eq_shader / target))
            self.assertAlmostEqual(k_shader, k_bl, places=6, msg=f"Engine shader mismatch vs Blender on {name}")

        # VERTICAL sensor_fit with 24mm height on 16:9 -> horizontal sensor is 24 * 16/9 = 42.667mm -> long edge 42.667mm
        s_vert = compute_blender_sensor_long_mm(sensor_fit="VERTICAL", sensor_width_mm=36.0, sensor_height_mm=24.0, aspect=16.0 / 9.0)
        self.assertAlmostEqual(s_vert, 24.0 * 16.0 / 9.0, places=4)

    def test_auto_fov_edge_cases_ortho_pano_missing_pivot_distance_and_manual_cap(self):
        self.assertEqual(compute_effective_flatten(flatten_mode="AUTO_FOV", camera_is_ortho=True), 0.0)
        self.assertEqual(compute_effective_flatten(flatten_mode="AUTO_FOV", camera_is_pano=True), 0.0)
        self.assertEqual(compute_effective_flatten(flatten_mode="MANUAL", flatten_amount=0.80, has_pivot=False), 0.0)
        self.assertAlmostEqual(
            compute_effective_flatten(flatten_mode="MANUAL", flatten_amount=0.80, camera_is_ortho=True), 0.80, places=5,
        )
        self.assertEqual(compute_effective_flatten(flatten_mode="AUTO_FOV", camera_focal_mm=100.0, target_focal_mm=85.0), 0.0)
        k_s35 = compute_effective_flatten(
            flatten_mode="AUTO_FOV", camera_focal_mm=16.0, camera_sensor_width_mm=24.0, target_focal_mm=85.0,
        )
        self.assertAlmostEqual(k_s35, 1.0 - 24.0 / 85.0, places=6)
        self.assertEqual(compute_effective_flatten(enabled=False, flatten_mode="MANUAL", flatten_amount=0.9), 0.0)
        self.assertEqual(compute_effective_flatten(has_camera=False, flatten_mode="MANUAL", flatten_amount=0.9), 0.0)
        self.assertLessEqual(
            compute_effective_flatten(flatten_mode="MANUAL", flatten_amount=1.0, strength=2.0),
            FLATTEN_MAX_SAFE + 1e-9,
        )
        # Optional distance-aware falloff attenuates distant wide-angle shots cleanly
        k_close = compute_effective_flatten(
            flatten_mode="AUTO_FOV", camera_focal_mm=18.0, target_focal_mm=85.0,
            distance_falloff_m=1.5, camera_pivot_dist_m=0.8,
        )
        k_far = compute_effective_flatten(
            flatten_mode="AUTO_FOV", camera_focal_mm=18.0, target_focal_mm=85.0,
            distance_falloff_m=1.5, camera_pivot_dist_m=4.5,
        )
        self.assertAlmostEqual(k_close, 1.0 - 18.0 / 85.0, places=6)
        self.assertLess(k_far, 0.25 * k_close)

    def test_to_camera_radial_axis_and_degenerate_camera_guard(self):
        pts = np.array([[0.1, 0.0, 0.0], [-0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], dtype=np.float64)
        pivot = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        pts_w = pts + pivot[None, :]
        cam_pos = np.array([0.0, -1.0, 0.0], dtype=np.float64)
        cam_fwd = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        mask = np.ones((3,), dtype=np.float64)

        out_cam_z = flatten_points_world(pts_w, pivot, cam_pos, cam_fwd, mask, effective_flatten=0.8, axis_mode="CAMERA_Z")
        out_radial = flatten_points_world(pts_w, pivot, cam_pos, cam_fwd, mask, effective_flatten=0.8, axis_mode="TO_CAMERA")
        self.assertGreater(float(np.abs(out_cam_z - out_radial).max()), 0.02)

        out_deg = flatten_points_world(pts_w, pivot, pivot, cam_fwd, mask, effective_flatten=0.8, axis_mode="TO_CAMERA")
        self.assertTrue(np.isfinite(out_deg).all())
        np.testing.assert_allclose(out_deg, out_cam_z, atol=1e-6)


class CameraFlattenMaskAndShaderTests(unittest.TestCase):
    def test_unified_head_collar_linked_seam_parity_and_whole_body_masks(self):
        head = _make_head_mesh_points()
        head[:, 2] += 1.56
        collar = np.array([[0.09 * math.sin(a), 0.09 * math.cos(a), 1.50] for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)], dtype=np.float32)
        torso = np.array([[0.16 * math.sin(a), 0.10 * math.cos(a), z] for z in np.linspace(0.0, 1.40, 12) for a in np.linspace(0, 2 * math.pi, 8, endpoint=False)], dtype=np.float32)
        arms = np.array([[x, 0.0, 1.38] for x in (-0.75, -0.55, 0.55, 0.75)], dtype=np.float32)

        full = np.vstack([head, collar, torso, arms])
        head_w = np.zeros((len(full),), dtype=np.float32)
        head_w[:len(head)] = 1.0

        frame = detect_head_facial_frame(
            full,
            landmarks={
                "part": "FULL_BODY",
                "head_center": [0.0, 0.0, 1.58],
                "head_radii": [0.11, 0.11, 0.13],
                "neck_base": [0.0, 0.0, 1.44],
            },
        )
        m_head = compute_camera_flatten_mask(full, frame, region_mode="HEAD", neck_feather=0.35, head_weights=head_w)
        self.assertGreater(float(m_head[:len(head)].max()), 0.99)
        n_h, n_c = len(head), len(collar)
        self.assertLess(float(m_head[n_h:n_h + n_c].max()), 1e-6)
        self.assertLess(float(m_head[n_h + n_c:].max()), 1e-6)

        # Seam parity: linked hair & primary mesh evaluated at exact neck_z MUST have identical mask (0.0 -> zero neck tear!)
        seam_pt = np.array([[0.0, -0.05, 1.44], [0.0, -0.08, 1.62], [0.0, 0.12, 1.20]], dtype=np.float32)
        m_hair = compute_camera_flatten_mask(seam_pt, frame, region_mode="HEAD", neck_feather=0.35, is_linked_part=True)
        self.assertAlmostEqual(float(m_hair[0]), 0.0, places=5)
        self.assertAlmostEqual(float(m_hair[1]), 1.0, places=5)
        self.assertLess(float(m_hair[2]), 1e-5)

        # Linked skinned part with collar vertices weighted to Spine (hw=0) keeps collar strictly 0.0!
        m_hair_rigged = compute_camera_flatten_mask(
            seam_pt, frame, region_mode="HEAD", neck_feather=0.35,
            head_weights=np.array([0.0, 1.0, 0.0], dtype=np.float32), is_linked_part=True,
        )
        self.assertAlmostEqual(float(m_hair_rigged[1]), 1.0, places=5)
        self.assertAlmostEqual(float(m_hair_rigged[0]), 0.0, places=5)

        m_whole = compute_camera_flatten_mask(full, frame, region_mode="WHOLE")
        np.testing.assert_array_equal(m_whole, np.ones((len(full),), dtype=np.float32))

    def test_word_boundary_and_cjk_accessory_matcher(self):
        # Must NOT false-match Outerwear / Footwear / Gear_Belt / Beard via 'ear' substring!
        for bad in ("Outerwear", "Footwear_L", "Gear_Belt", "Beard_Mesh", "JacketCollar", "Pants"):
            self.assertFalse(_is_head_accessory_name(bad), f"False-matched garment {bad!r} as head accessory!")
        for good in ("HeroHair", "FrontBangs", "Ear_L", "Earring_R", "Eye_Iris_L", "前髪", "後ろ髪", "左目", "Horn_01"):
            self.assertTrue(_is_head_accessory_name(good), f"Missed valid head accessory {good!r}!")

    def test_mit_cross_engine_shaders_drivers_lwc_shadow_guards_and_sanitization(self):
        evil = "Hero\n*/ system('rm -rf /'); //"
        shaders = generate_engine_camera_flatten_shaders(
            evil, flatten_mode="AUTO_FOV", flatten_amount=0.80, target_focal_mm=135.0, strength=1.0, axis_mode="CAMERA_Z",
        )
        self.assertEqual(set(shaders.keys()), {
            "AngeloCameraFlatten.hlsl",
            "AngeloCameraFlattenDriver.cs",
            "AngeloCameraFlatten_UE5.hlsl",
            "angelo_camera_flatten.gdshader",
            "angelo_camera_flatten_driver.gd",
            "angeloCameraFlatten.js",
            "angelo_camera_flatten_manifest.json",
        })
        for fname, txt in shaders.items():
            self.assertNotIn("rm -rf", txt, f"{fname} allowed comment/code injection!")
            if not fname.endswith(".json"):
                self.assertIn("SPDX-License-Identifier: MIT", txt)

        # Unity: Object-Space output + _half overload + shadow-caster guard + unified long-edge formula + C# driver
        u_hlsl = shaders["AngeloCameraFlatten.hlsl"]
        self.assertIn("out float3 OutPositionOS", u_hlsl)
        self.assertIn("AngeloCameraFlatten_half", u_hlsl)
        self.assertIn("SHADERPASS_SHADOWCASTER", u_hlsl)
        self.assertIn("18.0 * min(abs(UNITY_MATRIX_P[0][0]), abs(UNITY_MATRIX_P[1][1]))", u_hlsl)
        self.assertIn("AngeloCameraFlattenDriver", shaders["AngeloCameraFlattenDriver.cs"])

        # UE5: LWC-safe CameraPosWS input (NO ResolvedView.WorldCameraOrigin compile error!) + shadow guard + unified formula
        ue = shaders["AngeloCameraFlatten_UE5.hlsl"]
        self.assertNotIn("ResolvedView.WorldCameraOrigin", ue)
        self.assertIn("PivotWS - CameraPosWS", ue)
        self.assertIn("SHADOW_DEPTH_SHADER", ue)
        self.assertIn("18.0 * min(abs(ResolvedView.ViewToClip[0][0]), abs(ResolvedView.ViewToClip[1][1]))", ue)

        # Godot 4: MAIN_CAM_INV_VIEW_MATRIX (shadow-safe!) + determinant guard + default unmasked + GDScript driver
        gd = shaders["angelo_camera_flatten.gdshader"]
        self.assertIn("MAIN_CAM_INV_VIEW_MATRIX", gd)
        self.assertIn("determinant(mat3(MODEL_MATRIX))", gd)
        self.assertIn("uniform bool use_vertex_color_mask = false;", gd)
        self.assertIn("18.0 * min(abs(PROJECTION_MATRIX[0][0]), abs(PROJECTION_MATRIX[1][1]))", gd)
        self.assertIn("pivot_world", shaders["angelo_camera_flatten_driver.gd"])

        # Three.js: default unmasked (no silent 0% no-op!) + customProgramCacheKey + onBeforeCompile chain + zero allocs
        tjs = shaders["angeloCameraFlatten.js"]
        self.assertIn("customProgramCacheKey", tjs)
        self.assertIn("prevCompile", tjs)
        self.assertIn("18.0 * Math.min(Math.abs(e[0]), Math.abs(e[5]))", tjs)
        fn_body = tjs.split("export function updateAngeloCameraFlattenUniforms")[1]
        self.assertNotIn("new THREE.", fn_body)

        mf = json.loads(shaders["angelo_camera_flatten_manifest.json"])
        self.assertEqual(mf["license"], "MIT")
        self.assertEqual(mf["defaults"]["target_focal_mm"], 135.0)
        self.assertEqual(mf["mask_attribute"]["blender_point_attribute"], "angelo_cam_flatten_mask")


class CameraFlattenSecurityStagingDiscoveryAndCardTests(unittest.TestCase):
    def test_spoofed_live_gn_policy_blocks_amplifiers_and_geometry_reads(self):
        # Craft a fake tree trying to spoof source="camera_flatten" with ObjectInfo.Geometry linked -> MUST REFUSE!
        geo_out = SimpleNamespace(name="Geometry", is_linked=True)
        obj_in = SimpleNamespace(name="Object", default_value=None)
        oi_node = SimpleNamespace(bl_idname="GeometryNodeObjectInfo", node_tree=None, inputs=[obj_in], outputs=[geo_out])
        fake_tree = SimpleNamespace(nodes=[oi_node], links=[])
        ok, detail = verify_camera_flatten_tree_policy(fake_tree, {"source": "camera_flatten"})
        self.assertFalse(ok)
        self.assertIn("geometry", detail)

        # Craft a fake tree with SubdivisionSurface amplifier -> MUST REFUSE!
        sub_node = SimpleNamespace(bl_idname="GeometryNodeSubdivisionSurface", node_tree=None, inputs=[], outputs=[])
        ok2, detail2 = verify_camera_flatten_tree_policy(SimpleNamespace(nodes=[sub_node], links=[]), {"source": "camera_flatten"})
        self.assertFalse(ok2)
        self.assertIn("denied_node:GeometryNodeSubdivisionSurface", detail2)

        # Craft a fake tree with hardcoded ObjectInfo.Object default -> MUST REFUSE!
        geo_out2 = SimpleNamespace(name="Geometry", is_linked=False)
        obj_in2 = SimpleNamespace(name="Object", default_value=SimpleNamespace(name="EvilMesh"))
        oi2 = SimpleNamespace(bl_idname="GeometryNodeObjectInfo", node_tree=None, inputs=[obj_in2], outputs=[geo_out2])
        ok3, detail3 = verify_camera_flatten_tree_policy(SimpleNamespace(nodes=[oi2], links=[]), {"source": "camera_flatten"})
        self.assertFalse(ok3)
        self.assertIn("hardcoded_object", detail3)

    def test_staged_preview_validation_active_camera_and_discovery_parity(self):
        scn_h = "scn:" + "0" * 32 + ":1"
        v_setup = action_catalog.validate_operation({
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {
                "operation": "SETUP_CAMERA_FLATTEN",
                "target_object": "AnimeHead",
                "linked_objects": ["AnimeHair", "AnimeEyes"],
                "flatten_mode": "AUTO_FOV",
                "target_focal_mm": 85.0,
                "distance_falloff_m": 2.5,
                "region_mode": "HEAD",
            },
        })
        self.assertEqual(v_setup["parameters"]["operation"], "SETUP_CAMERA_FLATTEN")
        self.assertEqual(v_setup["parameters"]["distance_falloff_m"], 2.5)

        v_set = action_catalog.validate_operation({
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {"operation": "SET_PARAMS", "target_object": "AnimeHead", "param_scope": "CAMERA_FLATTEN", "strength": 0.7},
        })
        self.assertEqual(v_set["parameters"]["param_scope"], "CAMERA_FLATTEN")

        # Staged PREVIEW must validate SETUP_CAMERA_FLATTEN, linked_objects, envelope target, and camera_object="ACTIVE"!
        fake_head = SimpleNamespace(name="HeroHead", type="MESH", library=None, override_library=None, data=SimpleNamespace(library=None))
        fake_hair = SimpleNamespace(name="HeroHair", type="MESH", library=None, override_library=None, data=SimpleNamespace(library=None))
        fake_cam = SimpleNamespace(name="Cam1", type="CAMERA", library=None, override_library=None)
        staged_ctx = SimpleNamespace(
            track_id="t1", extras={},
            scene=SimpleNamespace(objects={"HeroHead": fake_head, "HeroHair": fake_hair, "Cam1": fake_cam}),
            objects={"HeroHead": fake_head, "HeroHair": fake_hair, "Cam1": fake_cam},
            aliases={},
        )
        # Missing target refused in PREVIEW!
        with self.assertRaises(RefusalError):
            v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
                "kind": "puppet_25d_ops", "target": scn_h,
                "parameters": {"operation": "SETUP_CAMERA_FLATTEN", "target_object": "NonExistent"},
            })
        # Missing linked_object refused in PREVIEW!
        with self.assertRaises(RefusalError):
            v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
                "kind": "puppet_25d_ops", "target": scn_h,
                "parameters": {"operation": "SETUP_CAMERA_FLATTEN", "target_object": "HeroHead", "linked_objects": ["GhostHair"]},
            })
        # Non-MESH target refused in PREVIEW!
        with self.assertRaises(RefusalError):
            v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
                "kind": "puppet_25d_ops", "target": scn_h,
                "parameters": {"operation": "SETUP_CAMERA_FLATTEN", "target_object": "Cam1"},
            })
        # Valid envelope target + linked_objects + will_create pivot!
        q_ok = v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
            "kind": "puppet_25d_ops", "target": "HeroHead",
            "parameters": {"operation": "SETUP_CAMERA_FLATTEN", "linked_objects": ["HeroHair"]},
        })
        self.assertTrue(q_ok["ok"] and q_ok["preview_only"])
        self.assertIn("HeroHead_AngeloFlatten_Pivot", q_ok["estimated"]["will_create"])
        # SET_PARAMS(camera_object="ACTIVE") MUST pass PREVIEW cleanly (not STALE_DEPENDENCY!)
        q_act = v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {"operation": "SET_PARAMS", "target_object": "HeroHead", "camera_object": "ACTIVE"},
        })
        self.assertTrue(q_act["ok"] and q_act["preview_only"])
        self.assertNotIn("ACTIVE", v4r.v400_references({
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {"operation": "SET_PARAMS", "target_object": "HeroHead", "camera_object": "ACTIVE"},
        }))

        # Deferred MCP payload stays strictly <= 16 KiB
        enc = json.dumps(external_mcp_tools.app_tools("deferred"), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(enc), 16384, f"Deferred MCP payload {len(enc)} B > 16384 B")

        # Full discovery parity
        self.assertIn("SETUP_CAMERA_FLATTEN", agent_discovery_guides_v400.guide_anime_and_vroid())
        self.assertIn("puppet_25d_ops", agent_catalog_data_v410.V410_ROUTING_HINTS)
        self.assertIn("camera_flatten", studio_manifest.V400_STUDIO_IDS)
        for q in ("camera_flatten", "wide_angle", "uso_parse", "face_distortion", "guilty_gear"):
            act_res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)
            self.assertIn("puppet_25d_ops", [m["kind"] for m in act_res["matches"]], f"ACTION search missed {q!r}")
            feat_res = v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 5})
            self.assertIn("puppet_25d", [m["id"] for m in feat_res["matches"]], f"FEATURE search missed {q!r}")
        self.assertIn("anime_toolkit", [c["id"] for c in pal.search_studio_commands("wide angle")])
        self.assertTrue(sms.search_migrator_guide("guilty gear"))
        self.assertTrue(sms.search_migrator_guide("camera flatten"))
        self.assertIn("puppet_25d", {g.id for g in feature_guide.GUIDES})

    def test_anime_card_hydration_partial_tune_armature_selection_and_ltr_rtl(self):
        # 1. Snapshot hydration preserves existing Manual 80% + Whole Body + To Camera + Recompute Normals (ZERO clobbering!)
        source = FakeAnimeSource(
            names=("AnimeHead", "AnimeHair"), engine="BLENDER_EEVEE",
            flatten_name="AnimeHead", flatten_target="AnimeHead", flatten_enabled=True,
            flatten_effective=0.80, flatten_linked=1, flatten_mode="MANUAL",
            flatten_amount=0.80, flatten_region="WHOLE", flatten_axis="TO_CAMERA",
            flatten_feather=0.65, flatten_preserve_normals=False, flatten_camera_focal=18.0,
        )
        card = anime_card.AnimeCard(source)
        host = FakeHost()
        self.assertEqual(card.flatten_preset, "MANUAL_80")
        self.assertEqual(card.flatten_region, "WHOLE")
        self.assertEqual(card.flatten_axis, "TO_CAMERA")
        self.assertEqual(card.flatten_feather, "0.65")
        self.assertEqual(card.flatten_normals, "RECOMPUTE")
        self.assertEqual(infer_cam_flatten_preset("AUTO_FOV", 105.0, 0.8), "CUSTOM")
        self.assertEqual(parse_cam_flatten_preset("AUTO_135")["target_focal_mm"], 135.0)

        # Target-tab aliases route to VIEW_CHEAT + FLATTEN subtab
        for tok in ("camera_flatten", "wide_angle", "guilty_gear", "uso_parse"):
            card.select_target_tab(tok)
            self.assertEqual(card.active_tab, "VIEW_CHEAT")
            self.assertEqual(card.cheat_subtab, "FLATTEN")

        # Zero overflow in LTR, RTL, and narrow HiDPI viewports across BOTH subtabs!
        for sub in ("FLATTEN", "ANGLE_CHEAT"):
            card.cheat_subtab = sub
            for loc, rw, rh, sc in (("en_US", 1600, 900, 1.0), ("ar_EG", 1600, 900, 1.0), ("en_US", 1024, 700, 2.0)):
                with _patch_locale(loc):
                    plan = card.layout(FakeView(), rw, rh, sc, kit.UiState())
                    self.assertLessEqual(plan.card[0] + plan.card[2], rw + 1)
                    self.assertLessEqual(plan.card[1] + plan.card[3], rh + 1)
                    if sc == 1.0 and sub == "FLATTEN":
                        hits = _hits(plan)
                        self.assertTrue({
                            "flatten_apply", "flatten_toggle", "flatten_paint_mask",
                            "flatten_export_shaders", "flatten_remove",
                        } <= hits)

        card.cheat_subtab = "FLATTEN"
        # Partial tuning sends exact changed_field so switching region never clobbers preset!
        card.act("flatten_region", "HEAD", host)
        self.assertEqual(source.calls[-1][0], "flatten_tune")
        self.assertEqual(source.calls[-1][1]["changed_field"], "flatten_region")
        self.assertEqual(source.calls[-1][1]["flatten_region"], "HEAD")

        card.act("flatten_axis", "CAMERA_Z", host)
        self.assertEqual(source.calls[-1][1]["changed_field"], "flatten_axis")

        card.act("flatten_paint_mask", None, host)
        self.assertEqual(source.calls[-1][0], "flatten_paint_mask")

        # Warning 3-tuple surfaces WARN_KIND notice instead of green SUCCESS_KIND
        source.reply = (True, "Installed — no active camera yet", "warn")
        card.act("flatten_apply", None, host)
        self.assertEqual(card.status[0], anime_card.WARN_KIND)

        # Armature-only selection (names=(), flatten_target="HeroBody") STILL enables Apply Flatten!
        source.state = anime_card.Snapshot(names=(), has_armature=True, flatten_target="HeroBody", has_camera=True)
        with _patch_locale("en_US"):
            plan_arm = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertIn("flatten_apply", _hits(plan_arm))

        # Two-step destructive Remove confirmation
        source.state = anime_card.Snapshot(names=("AnimeHead",), flatten_name="AnimeHead", flatten_target="AnimeHead")
        source.reply = (True, "Removed")
        n_before = len(source.calls)
        card.act("flatten_remove", None, host)
        self.assertEqual(card.confirm_remove, "flatten_remove")
        self.assertEqual(len(source.calls), n_before)
        card.act("flatten_remove", None, host)
        self.assertIsNone(card.confirm_remove)
        self.assertEqual(source.calls[-1][0], "flatten_remove")


if __name__ == "__main__":
    unittest.main()
