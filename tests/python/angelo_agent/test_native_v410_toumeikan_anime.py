# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Translucent Anime Film ('Toumeikan'), Through-Bangs & Bone-Radial GN Normals."""

import suite_isolation  # noqa: F401

import json
import math
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card,
    action_v400_registry as v4r,
    agent_catalog_data_v410,
    agent_catalog_ux,
    agent_discovery_guides_v400,
    anime_bone_normals,
    anime_card,
    anime_char_sdf,
    card_kit as kit,
    external_mcp_tools,
    feature_guide,
    hair_card,
    hair_sculpt_spec,
    studio_command_palette as pal,
    studio_profiles,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios import manifest as studio_manifest  # noqa: E402
from angelo_agent.studios.puppet_25d.card_section import (  # noqa: E402
    infer_tb_fade,
    infer_tb_opacity,
    parse_tb_fade,
)
from angelo_agent.studios.puppet_25d.through_bangs_math import (  # noqa: E402
    THROUGH_BANGS_PARTS,
    compute_profile_fade,
    generate_engine_through_bangs_shaders,
    is_bangs_hair_name,
    is_eye_lash_brow_name,
    match_overlay_part_name,
    solve_camera_ray_through_bangs,
)
from angelo_agent.studios.puppet_25d.through_bangs_nodes import (  # noqa: E402
    verify_through_bangs_tree_policy,
)
from test_native_w3_ui_cards import FakeAnimeSource, FakeHost, FakeView, _hits, _notices, _patch_locale  # noqa: E402


def _make_fake_link(from_node, from_sock_name, to_node, to_sock_name):
    to_sock = next((s for s in getattr(to_node, "inputs", ()) if getattr(s, "name", "") == to_sock_name), None)
    if to_sock is None:
        to_sock = SimpleNamespace(name=to_sock_name)
    from_sock = next((s for s in getattr(from_node, "outputs", ()) if getattr(s, "name", "") == from_sock_name), None)
    if from_sock is None:
        from_sock = SimpleNamespace(name=from_sock_name)
    return SimpleNamespace(
        from_node=from_node,
        from_socket=from_sock,
        to_node=to_node,
        to_socket=to_sock,
    )


class ThroughBangsMathAndSecurityTests(unittest.TestCase):
    def test_camera_ray_projection_zero_pixel_screen_space_shift(self):
        """Pulling occluded eye/lash vertices strictly along the camera pinhole ray causes 0.0 px screen shift."""
        eye_pts = np.array([
            [-0.032, -0.095, 1.565],
            [-0.020, -0.098, 1.572],
            [0.032, -0.095, 1.565],
            [0.020, -0.098, 1.572],
        ], dtype=np.float64)
        pivot = np.array([0.0, 0.0, 1.56], dtype=np.float64)

        for yaw_deg, pitch_deg, focal_mm in ((0, 0, 50.0), (22, 8, 35.0), (-30, -10, 85.0)):
            yw, pt = math.radians(yaw_deg), math.radians(pitch_deg)
            fwd = np.array([-math.sin(yw) * math.cos(pt), math.cos(yw) * math.cos(pt), -math.sin(pt)], dtype=np.float64)
            fwd /= np.linalg.norm(fwd)
            right = np.cross(fwd, np.array([0.0, 0.0, 1.0]))
            right /= np.linalg.norm(right)
            up = np.cross(right, fwd)
            cam_pos = pivot - fwd * 1.2

            ray_vecs = eye_pts - cam_pos[None, :]
            d_eye = np.linalg.norm(ray_vecs, axis=1)
            # Simulate bangs 2.5 cm in front of left eye (verts 0, 1), right eye clear (verts 2, 3)
            hit_flags = np.array([True, True, False, False])
            hit_dists = np.array([d_eye[0] - 0.025, d_eye[1] - 0.028, 0.0, 0.0], dtype=np.float64)

            new_pts, alpha = solve_camera_ray_through_bangs(
                eye_pts, cam_pos, hit_flags, hit_dists,
                opacity=0.52, surface_offset_m=0.0015, max_hair_depth_m=0.14,
                head_forward_w=np.array([0.0, -1.0, 0.0]),
                fade_start_deg=45.0, fade_end_deg=78.0,
            )

            # Screen-space coordinates must be mathematically identical (0.0 px shift)
            rel_orig = eye_pts - cam_pos[None, :]
            rel_new = new_pts - cam_pos[None, :]
            u_orig = focal_mm * ((rel_orig @ right) / (rel_orig @ fwd))
            v_orig = focal_mm * ((rel_orig @ up) / (rel_orig @ fwd))
            u_new = focal_mm * ((rel_new @ right) / (rel_new @ fwd))
            v_new = focal_mm * ((rel_new @ up) / (rel_new @ fwd))
            max_err = max(float(np.abs(u_new - u_orig).max()), float(np.abs(v_new - v_orig).max()))
            self.assertLess(max_err, 1e-10, f"Non-zero screen shift at yaw={yaw_deg}: {max_err}")

            # Occluded vertices pulled in front of hair; unoccluded vertices untouched & zero alpha
            self.assertTrue(np.all(alpha[:2] > 0.45))
            self.assertTrue(np.allclose(alpha[2:], 0.0))
            self.assertTrue(np.allclose(new_pts[2:], eye_pts[2:]))
            new_d = np.linalg.norm(new_pts[:2] - cam_pos[None, :], axis=1)
            self.assertTrue(np.allclose(new_d, hit_dists[:2] - 0.0015, atol=1e-9))

        # Orthographic camera mode: ray pulls strictly along -cam_forward_w with 0.0 px ortho shift
        ortho_fwd = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        ortho_dist_v = -0.095 - (-1.2)  # 1.105 m from camera plane
        ortho_pts, ortho_alpha = solve_camera_ray_through_bangs(
            np.array([[-0.032, -0.095, 1.565], [0.032, -0.095, 1.565]], dtype=np.float64),
            np.array([0.0, -1.2, 1.56], dtype=np.float64),
            np.array([True, False]),
            np.array([ortho_dist_v - 0.025, 0.0], dtype=np.float64),
            opacity=0.60, surface_offset_m=0.0015, max_hair_depth_m=0.14,
            head_forward_w=np.array([0.0, -1.0, 0.0]),
            is_orthographic=True, cam_forward_w=ortho_fwd,
        )
        self.assertAlmostEqual(float(ortho_pts[0, 0]), -0.032, places=8)
        self.assertAlmostEqual(float(ortho_pts[0, 2]), 1.565, places=8)
        self.assertAlmostEqual(float(ortho_pts[0, 1]), -0.095 - 0.025 - 0.0015, places=8)
        self.assertAlmostEqual(float(ortho_alpha[0]), 0.60, places=5)
        self.assertEqual(float(ortho_alpha[1]), 0.0)

        # Panoramic camera disables projection cleanly
        pano_pts, pano_alpha = solve_camera_ray_through_bangs(
            np.array([[-0.032, -0.095, 1.565]], dtype=np.float64),
            np.array([0.0, -1.2, 1.56], dtype=np.float64),
            np.array([True]), np.array([1.08], dtype=np.float64),
            opacity=0.60, is_panoramic=True,
        )
        self.assertEqual(float(pano_alpha[0]), 0.0)
        self.assertTrue(np.allclose(pano_pts, [[-0.032, -0.095, 1.565]]))

    def test_depth_gap_cutoff_and_profile_fade(self):
        eye_pts = np.array([[0.0, -0.10, 1.56]], dtype=np.float64)
        cam_pos = np.array([0.0, -1.10, 1.56], dtype=np.float64)
        # Hair hit 0.45 m in front (a wall or background object, beyond max_hair_depth_m=0.14) -> ignored!
        new_pts, alpha = solve_camera_ray_through_bangs(
            eye_pts, cam_pos, np.array([True]), np.array([0.55]),
            opacity=0.60, max_hair_depth_m=0.14,
        )
        self.assertEqual(float(alpha[0]), 0.0)
        self.assertTrue(np.allclose(new_pts, eye_pts))

        # Profile fade curve: 0° -> 1.0, 45° -> 1.0, 62° -> ~0.5, 78° -> 0.0, 85° -> 0.0
        self.assertAlmostEqual(
            float(compute_profile_fade(np.array([0.0, -1.0, 0.0]), np.array([0.0, -1.0, 0.0]), fade_start_deg=45.0, fade_end_deg=78.0)),
            1.0, places=5,
        )
        v_45 = np.array([math.sin(math.radians(45.0)), -math.cos(math.radians(45.0)), 0.0])
        self.assertAlmostEqual(
            float(compute_profile_fade(np.array([0.0, -1.0, 0.0]), v_45, fade_start_deg=45.0, fade_end_deg=78.0)),
            1.0, places=5,
        )
        v_62 = np.array([math.sin(math.radians(62.0)), -math.cos(math.radians(62.0)), 0.0])
        mid_fade = float(compute_profile_fade(np.array([0.0, -1.0, 0.0]), v_62, fade_start_deg=45.0, fade_end_deg=78.0))
        self.assertTrue(0.15 < mid_fade < 0.85, mid_fade)
        v_85 = np.array([math.sin(math.radians(85.0)), -math.cos(math.radians(85.0)), 0.0])
        self.assertAlmostEqual(
            float(compute_profile_fade(np.array([0.0, -1.0, 0.0]), v_85, fade_start_deg=45.0, fade_end_deg=78.0)),
            0.0, places=5,
        )

    def test_word_boundary_and_cjk_part_matchers(self):
        self.assertTrue(is_bangs_hair_name("AnimeHair_Bangs"))
        self.assertTrue(is_bangs_hair_name("前髪メッシュ"))
        self.assertFalse(is_bangs_hair_name("Chair_Leg"))
        self.assertTrue(is_eye_lash_brow_name("Hero_Eyelashes"))
        self.assertTrue(is_eye_lash_brow_name("眉毛_L"))
        self.assertFalse(is_eye_lash_brow_name("Eyelet_Shoe"))
        self.assertTrue(match_overlay_part_name("UpperLash_L", "LASHES_ONLY"))
        self.assertFalse(match_overlay_part_name("Eyebrow_L", "LASHES_ONLY"))
        self.assertTrue(match_overlay_part_name("Eyebrow_L", "LASHES_BROWS"))
        self.assertTrue(match_overlay_part_name("Iris_L", "EYES_AND_BROWS"))

    def test_mit_shader_generation_and_injection_sanitization(self):
        bundle = generate_engine_through_bangs_shaders(
            "Hero*/\nEvil;__Hack",
            opacity=0.52,
            fade_start_deg=45.0,
            fade_end_deg=78.0,
            max_hair_depth_m=0.16,
            surface_offset_mm=2.0,
            parts="EYES_AND_BROWS",
        )
        expected = {
            "AngeloThroughBangs_UnityURP.shader",
            "AngeloThroughBangs_UE5.hlsl",
            "angelo_through_bangs.gdshader",
            "angeloThroughBangs.js",
            "angelo_through_bangs_manifest.json",
        }
        self.assertEqual(set(bundle.keys()), expected)
        for fname, text in bundle.items():
            if not fname.endswith(".json"):
                self.assertIn("SPDX-License-Identifier: MIT", text)
                self.assertIn("Target Rig: Hero", text)
            self.assertNotIn("Evil;__Hack", text)
            self.assertNotIn("Hero*/", text)
        manifest = json.loads(bundle["angelo_through_bangs_manifest.json"])
        self.assertEqual(manifest["license"], "MIT")
        self.assertAlmostEqual(manifest["defaults"]["opacity"], 0.52, places=3)
        self.assertAlmostEqual(manifest["defaults"]["max_hair_depth_m"], 0.16, places=3)
        self.assertAlmostEqual(manifest["defaults"]["surface_offset_mm"], 2.0, places=3)
        self.assertEqual(manifest["defaults"]["parts"], "EYES_AND_BROWS")
        self.assertIn("CustomStencil", bundle["AngeloThroughBangs_UE5.hlsl"])
        self.assertIn("CameraVectorWS", bundle["AngeloThroughBangs_UE5.hlsl"])
        self.assertIn("CustomDepthCm", bundle["AngeloThroughBangs_UE5.hlsl"])
        self.assertIn("Comp Equal", bundle["AngeloThroughBangs_UnityURP.shader"])
        self.assertIn("ZTest Greater", bundle["AngeloThroughBangs_UnityURP.shader"])
        self.assertIn("_MaxHairDepth", bundle["AngeloThroughBangs_UnityURP.shader"])
        self.assertIn("AngeloHairStencilWrite", bundle["AngeloThroughBangs_UnityURP.shader"])
        self.assertIn("RENDERER_COMPATIBILITY", bundle["angelo_through_bangs.gdshader"])
        self.assertIn("hair_mask_tex", bundle["angelo_through_bangs.gdshader"])
        self.assertIn("stencilRef", bundle["angeloThroughBangs.js"])
        self.assertIn("GreaterDepth", bundle["angeloThroughBangs.js"])
        self.assertIn("uAngeloBaseOpacity", bundle["angeloThroughBangs.js"])

    def test_fail_closed_through_bangs_gn_policy(self):
        gin = SimpleNamespace(bl_idname="NodeGroupInput", name="Group Input", inputs=[], outputs=[])
        cam = SimpleNamespace(bl_idname="GeometryNodeInputActiveCamera", name="Active Camera", inputs=[], outputs=[])
        oi_hair = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="HairInfo",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=True)],
        )
        ci_hair = SimpleNamespace(
            bl_idname="GeometryNodeCollectionInfo", name="HairColInfo",
            inputs=[SimpleNamespace(name="Collection", default_value=None)],
            outputs=[SimpleNamespace(name="Instances", is_linked=True)],
        )
        realize = SimpleNamespace(bl_idname="GeometryNodeRealizeInstances", name="RealizeHair", inputs=[], outputs=[])
        join = SimpleNamespace(bl_idname="GeometryNodeJoinGeometry", name="JoinHair", inputs=[], outputs=[])
        rc = SimpleNamespace(bl_idname="GeometryNodeRaycast", name="HairRaycast", inputs=[], outputs=[])
        oi_piv = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="PivotInfo",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=False)],
        )
        good_tree = SimpleNamespace(
            nodes=[gin, cam, oi_hair, ci_hair, realize, join, rc, oi_piv],
            links=[
                _make_fake_link(gin, "Hair", oi_hair, "Object"),
                _make_fake_link(gin, "Hair Collection", ci_hair, "Collection"),
                _make_fake_link(gin, "Head Pivot", oi_piv, "Object"),
                _make_fake_link(ci_hair, "Instances", realize, "Geometry"),
                _make_fake_link(oi_hair, "Geometry", join, "Geometry"),
                _make_fake_link(realize, "Geometry", join, "Geometry"),
                _make_fake_link(join, "Geometry", rc, "Target Geometry"),
            ],
        )
        ok, reason = verify_through_bangs_tree_policy(good_tree, {"source": "through_bangs"})
        self.assertTrue(ok, reason)

        # Missing GeometryNodeRaycast -> DENIED
        no_rc_tree = SimpleNamespace(
            nodes=[gin, cam, oi_piv],
            links=[_make_fake_link(gin, "Head Pivot", oi_piv, "Object")],
        )
        ok_nr, reason_nr = verify_through_bangs_tree_policy(no_rc_tree, {"source": "through_bangs"})
        self.assertFalse(ok_nr)
        self.assertIn("missing_through_bangs_raycast", reason_nr)

        # Hair Collection geometry escaping Raycast Target Geometry to Group Output -> DENIED
        gout = SimpleNamespace(bl_idname="NodeGroupOutput", name="Group Output", inputs=[], outputs=[])
        escape_tree = SimpleNamespace(
            nodes=[gin, cam, oi_hair, ci_hair, realize, join, rc, gout],
            links=[
                _make_fake_link(gin, "Hair", oi_hair, "Object"),
                _make_fake_link(gin, "Hair Collection", ci_hair, "Collection"),
                _make_fake_link(ci_hair, "Instances", realize, "Geometry"),
                _make_fake_link(realize, "Geometry", join, "Geometry"),
                _make_fake_link(join, "Geometry", gout, "Geometry"),
            ],
        )
        ok_esc, reason_esc = verify_through_bangs_tree_policy(escape_tree, {"source": "through_bangs"})
        self.assertFalse(ok_esc)
        self.assertIn("hair_collection_escape", reason_esc)

        # Spoofed Geometry read from Head Pivot ObjectInfo -> DENIED
        oi_piv_bad = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="PivotInfo",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=True)],
        )
        bad_tree_1 = SimpleNamespace(
            nodes=[gin, oi_hair, oi_piv_bad, rc],
            links=[
                _make_fake_link(gin, "Hair", oi_hair, "Object"),
                _make_fake_link(oi_hair, "Geometry", rc, "Target Geometry"),
                _make_fake_link(gin, "Head Pivot", oi_piv_bad, "Object"),
            ],
        )
        ok1, reason1 = verify_through_bangs_tree_policy(bad_tree_1, {"source": "through_bangs"})
        self.assertFalse(ok1)
        self.assertIn("non_hair_geometry", reason1)

        # Amplifying node (Subdivision Surface) -> DENIED
        subd = SimpleNamespace(bl_idname="GeometryNodeSubdivisionSurface", name="Subd", inputs=[], outputs=[])
        ok2, reason2 = verify_through_bangs_tree_policy(SimpleNamespace(nodes=[gin, subd], links=[]), {"source": "through_bangs"})
        self.assertFalse(ok2)
        self.assertIn("denied_node", reason2)


class BoneRadialNormalsTests(unittest.TestCase):
    def test_bone_radial_normals_track_head_rotation_and_stay_smooth(self):
        # Hair points around a head centered at (0, 0, 1.6)
        local_pts = np.array([
            [0.0, -0.11, 0.0],
            [0.10, -0.04, 0.05],
            [-0.10, -0.04, 0.05],
            [0.0, 0.11, 0.02],
        ], dtype=np.float64)
        base_n = np.array([
            [0.2, -0.9, 0.3],
            [0.9, -0.2, 0.3],
            [-0.9, -0.2, 0.3],
            [0.1, 0.9, 0.3],
        ], dtype=np.float64)
        base_n /= np.linalg.norm(base_n, axis=1, keepdims=True)

        # Rotate head bone 45 deg around Z
        th = math.radians(45.0)
        rz = np.array([
            [math.cos(th), -math.sin(th), 0.0, 0.0],
            [math.sin(th), math.cos(th), 0.0, 0.0],
            [0.0, 0.0, 1.0, 1.6],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        pts_w = (np.concatenate([local_pts, np.ones((4, 1))], axis=1) @ rz.T)[:, :3]
        ident = np.eye(4, dtype=np.float64)

        blended, smooth = anime_bone_normals.compute_bone_radial_normals_local(
            pts_w, rz, ident, radii=(0.11, 0.11, 0.11), base_normals_local=base_n, mix_factor=1.0,
        )
        # Unit-length normals
        self.assertTrue(np.allclose(np.linalg.norm(smooth, axis=1), 1.0, atol=1e-7))
        self.assertTrue(np.allclose(blended, smooth, atol=1e-7))
        # First point was at local (0, -0.11, 0), rotated +45° Z -> world normal should point along (+sin45, -cos45, 0)
        expected_0 = np.array([math.sin(th), -math.cos(th), 0.0])
        self.assertTrue(np.allclose(smooth[0], expected_0, atol=1e-6), (smooth[0], expected_0))

        # Partial blend & mask preserves unmasked vertices
        blended_half, _ = anime_bone_normals.compute_bone_radial_normals_local(
            pts_w, rz, ident, radii=(0.11, 0.11, 0.11), base_normals_local=base_n,
            mix_factor=0.5, mask=np.array([1.0, 0.0, 1.0, 0.0]),
        )
        self.assertTrue(np.allclose(blended_half[1], base_n[1], atol=1e-6))
        self.assertTrue(np.allclose(blended_half[3], base_n[3], atol=1e-6))

        # Covariant inverse-transpose normal transport under non-uniform (2, 1, 1) and negative (-1, 1, 1) scales!
        for sx in (2.0, -1.0):
            s_mat = np.diag([sx, 1.0, 1.0, 1.0])
            p_local = np.array([[0.3, -0.4, 0.2]], dtype=np.float64)
            p_world = (np.concatenate([p_local, [[1.0]]], axis=1) @ s_mat.T)[:, :3]
            _, n_cov = anime_bone_normals.compute_bone_radial_normals_local(
                p_world, np.eye(4), s_mat, radii=(0.1, 0.1, 0.1), mix_factor=1.0,
            )
            # In world space, normal of world sphere x^2+y^2+z^2=R^2 is p_world / ||p_world||.
            # Transformed back to local space via S^T (covariant), n_local = normalize(S^T @ n_world)
            n_world_expected = p_world[0] / np.linalg.norm(p_world[0])
            n_local_expected = s_mat[:3, :3].T @ n_world_expected
            n_local_expected /= np.linalg.norm(n_local_expected)
            ang_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(n_cov[0], n_local_expected))))))
            self.assertLess(ang_deg, 1e-4, f"Covariant scale sx={sx} angular error {ang_deg} deg")

    def test_fail_closed_bone_radial_policy(self):
        gin = SimpleNamespace(bl_idname="NodeGroupInput", name="Group Input", inputs=[], outputs=[])
        so = SimpleNamespace(bl_idname="GeometryNodeSelfObject", name="Self", inputs=[], outputs=[])
        set_n = SimpleNamespace(bl_idname="GeometryNodeSetMeshNormal", name="SetNormal", inputs=[], outputs=[])
        oi_orig = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="Orig",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=False)],
        )
        oi_self = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="SelfInfo",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=False)],
        )
        good_tree = SimpleNamespace(
            nodes=[gin, so, set_n, oi_orig, oi_self],
            links=[
                _make_fake_link(gin, "Origin", oi_orig, "Object"),
                _make_fake_link(so, "Self Object", oi_self, "Object"),
            ],
        )
        ok, reason = anime_bone_normals.verify_bone_radial_tree_policy(good_tree, {"source": "bone_radial_normals"})
        self.assertTrue(ok, reason)

        # Missing SetMeshNormal -> DENIED
        ok_m, reason_m = anime_bone_normals.verify_bone_radial_tree_policy(
            SimpleNamespace(nodes=[gin, so, oi_orig, oi_self], links=good_tree.links),
            {"source": "bone_radial_normals"},
        )
        self.assertFalse(ok_m)
        self.assertIn("missing_bone_radial_set_normal", reason_m)

        # Geometry output linked -> DENIED
        oi_bad = SimpleNamespace(
            bl_idname="GeometryNodeObjectInfo", name="OrigBad",
            inputs=[SimpleNamespace(name="Object", default_value=None)],
            outputs=[SimpleNamespace(name="Geometry", is_linked=True)],
        )
        ok_b, reason_b = anime_bone_normals.verify_bone_radial_tree_policy(
            SimpleNamespace(nodes=[gin, set_n, oi_bad], links=[_make_fake_link(gin, "Origin", oi_bad, "Object")]),
            {"source": "bone_radial_normals"},
        )
        self.assertFalse(ok_b)
        self.assertIn("object_info_geometry", reason_b)


class MultiElevationSDFAndSchemaTests(unittest.TestCase):
    def test_3_elevation_rgb_sdf_png_channels_differ_and_legacy_grayscale_preserved(self):
        # 3-elevation RGB SDF (flat float32 RGBA reshaped to 64x64x4)
        rgba = anime_char_sdf.generate_face_sdf_pixels(64, multi_elevation=True).reshape(64, 64, 4)
        self.assertEqual(rgba.dtype, np.float32)
        r, g, b = rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2]
        # Eye-level (R), overhead (G), and under-lit (B) channels must be genuinely distinct
        self.assertGreater(float(np.abs(r - g).mean()), 0.015)
        self.assertGreater(float(np.abs(r - b).mean()), 0.015)
        self.assertGreater(float(np.abs(g - b).mean()), 0.025)
        # Overhead light (G) casts darker brow/under-nose shadows than eye-level (R)
        self.assertLess(float(g.mean()), float(r.mean()))
        # Valid RGB PNG (color_type=2)
        png_rgb = anime_char_sdf._encode_sdf_png(rgba[:, :, :3])
        self.assertEqual(png_rgb[:8], b"\x89PNG\r\n\x1a\n")
        ihdr_w, ihdr_h, bit_depth, color_type = struct.unpack(">IIBB", png_rgb[16:26])
        self.assertEqual((ihdr_w, ihdr_h, bit_depth, color_type), (64, 64, 8, 2))

        # Legacy single-elevation grayscale parity (R == G == B == mid)
        rgba_gray = anime_char_sdf.generate_face_sdf_pixels(64, multi_elevation=False).reshape(64, 64, 4)
        self.assertTrue(np.allclose(rgba_gray[:, :, 0], r, atol=1e-6))
        self.assertTrue(np.allclose(rgba_gray[:, :, 0], rgba_gray[:, :, 1], atol=1e-6))
        self.assertTrue(np.allclose(rgba_gray[:, :, 0], rgba_gray[:, :, 2], atol=1e-6))
        png_gray = anime_char_sdf._encode_sdf_png(rgba_gray[:, :, 0])
        _, _, _, ct_gray = struct.unpack(">IIBB", png_gray[16:26])
        self.assertEqual(ct_gray, 0)

        # Frontal overhead light (az=0°, el=+70°): brow/under-nose MUST darken while forehead stays lit!
        el = math.radians(70.0)
        ldir_top = np.array([0.0, -math.cos(el), math.sin(el)], dtype=np.float64)
        lit_top = anime_char_sdf.evaluate_face_sdf_lit(rgba[:, :, :3], ldir_top, shadow_softness=0.02)
        # Under-brow / upper-eye band around fy ~ 0.48..0.54 (row ~ 31..35) vs forehead (row ~ 52)
        brow_band = float(lit_top[28:34, 24:40].min())
        forehead = float(lit_top[50:56, 26:38].mean())
        self.assertLess(brow_band, 0.35, f"Overhead frontal light failed to darken brow/under-nose: {brow_band}")
        self.assertGreater(forehead, 0.75, f"Overhead frontal light darkened forehead: {forehead}")
        # Zenith continuity: az=0° vs az=180° at el=88° must differ minimally (no jump across zenith!)
        el_z = math.radians(88.0)
        lit_z0 = anime_char_sdf.evaluate_face_sdf_lit(rgba[:, :, :3], np.array([0.0, -math.cos(el_z), math.sin(el_z)]))
        lit_z1 = anime_char_sdf.evaluate_face_sdf_lit(rgba[:, :, :3], np.array([0.0, math.cos(el_z), math.sin(el_z)]))
        self.assertLess(float(np.abs(lit_z0 - lit_z1).mean()), 0.12)

    def test_canonical_schemas_and_validation(self):
        # 1. puppet_25d_ops SETUP_THROUGH_BANGS & profile_fade validation
        op_tb = action_catalog.validate_operation({
            "kind": "puppet_25d_ops", "target": "s1",
            "parameters": {
                "operation": "SETUP_THROUGH_BANGS",
                "target_object": "HeroHead",
                "hair_object": "HeroHair",
                "eye_object": "HeroEyes",
                "through_bangs_parts": "LASHES_BROWS",
                "through_bangs_opacity": 0.48,
                "profile_fade_start_deg": 45.0,
                "profile_fade_end_deg": 78.0,
            },
        })
        self.assertEqual(op_tb["parameters"]["operation"], "SETUP_THROUGH_BANGS")
        self.assertIn("HeroHair", v4r.v400_references(op_tb))
        self.assertIn("HeroEyes", v4r.v400_references(op_tb))

        with self.assertRaises((ValueError, RefusalError)):
            action_catalog.validate_operation({
                "kind": "puppet_25d_ops", "target": "s1",
                "parameters": {
                    "operation": "SETUP_THROUGH_BANGS",
                    "profile_fade_start_deg": 80.0,
                    "profile_fade_end_deg": 60.0,
                },
            })

        # 2. anime_face_normals mode='BONE_RADIAL'
        op_bn = action_catalog.validate_operation({
            "kind": "anime_face_normals", "target": "o1",
            "parameters": {"mode": "BONE_RADIAL", "armature": "o2", "bone_name": "Head", "store_smooth_rim": True},
        })
        self.assertEqual(op_bn["parameters"]["mode"], "BONE_RADIAL")

        # 3. anime_cel_shader style='TOUMEIKAN'
        op_cel = action_catalog.validate_operation({
            "kind": "anime_cel_shader", "target": "o1",
            "parameters": {"style": "TOUMEIKAN", "bands": 3, "ridge_safe_rim": True, "backlit_strength": 0.45},
        })
        self.assertEqual(op_cel["parameters"]["style"], "TOUMEIKAN")

        # 4. stylized_hair_highlight preset='TOUMEIKAN_POM'
        op_hl = action_catalog.validate_operation({
            "kind": "stylized_hair_highlight", "target": "o1",
            "parameters": {"preset": "TOUMEIKAN_POM", "parallax_depth": 0.05, "skin_bleed_strength": 0.35},
        })
        self.assertEqual(op_hl["parameters"]["preset"], "TOUMEIKAN_POM")
        pom_defaults = hair_sculpt_spec.highlight_preset_params("TOUMEIKAN_POM")
        self.assertGreater(pom_defaults["parallax_depth"], 0.0)
        self.assertGreater(pom_defaults["skin_bleed_strength"], 0.0)
        self.assertTrue(pom_defaults["ridge_safe_rim"])

        # 5. anime_face_sdf_shader multi_elevation + look_preset='TOUMEIKAN'
        op_sdf = action_catalog.validate_operation({
            "kind": "anime_face_sdf_shader", "target": "o1",
            "parameters": {"multi_elevation": True, "look_preset": "TOUMEIKAN"},
        })
        self.assertTrue(op_sdf["parameters"]["multi_elevation"])
        self.assertEqual(op_sdf["parameters"]["look_preset"], "TOUMEIKAN")

        # 6. Ergonomics: lowercase enum normalization + 3-float & #hex RGBA normalization
        op_erg_cel = action_catalog.validate_operation({
            "kind": "anime_cel_shader", "target": "o1",
            "parameters": {"style": "toumeikan", "backlit_color": "#ffc8e0"},
        })
        self.assertEqual(op_erg_cel["parameters"]["style"], "TOUMEIKAN")
        self.assertEqual(len(op_erg_cel["parameters"]["backlit_color"]), 4)
        op_erg_bn = action_catalog.validate_operation({
            "kind": "anime_face_normals", "target": "o1",
            "parameters": {"mode": "bone_radial"},
        })
        self.assertEqual(op_erg_bn["parameters"]["mode"], "BONE_RADIAL")
        op_erg_hl = action_catalog.validate_operation({
            "kind": "stylized_hair_highlight", "target": "o1",
            "parameters": {"preset": "toumeikan_pom", "skin_bleed_color": [0.95, 0.80, 0.72]},
        })
        self.assertEqual(op_erg_hl["parameters"]["preset"], "TOUMEIKAN_POM")
        self.assertEqual(op_erg_hl["parameters"]["skin_bleed_color"], [0.95, 0.80, 0.72, 1.0])
        op_erg_sdf = action_catalog.validate_operation({
            "kind": "anime_face_sdf_shader", "target": "o1",
            "parameters": {"look_preset": "toumeikan"},
        })
        self.assertEqual(op_erg_sdf["parameters"]["look_preset"], "TOUMEIKAN")


class UIAndDiscoveryParityTests(unittest.TestCase):
    def test_anime_card_through_bangs_toumeikan_bone_radial_ltr_rtl(self):
        source = FakeAnimeSource(
            names=("HeroHead", "HeroHair"), engine="CYCLES",
            tb_name="HeroHead", tb_enabled=True, tb_parts="EYES_AND_BROWS",
            tb_opacity=0.70, tb_fade_start=55.0, tb_fade_end=85.0,
            tb_hair="HeroHair", tb_eye="HeroEyes", tb_overlay="HeroEyes_ThroughBangsOverlay",
        )
        card = anime_card.AnimeCard(source)
        host = FakeHost()

        # Hydrated from snapshot cleanly
        self.assertEqual(card.tb_parts, "EYES_AND_BROWS")
        self.assertEqual(card.tb_opacity, "0.7")
        self.assertEqual(card.tb_fade, "WIDE")
        self.assertEqual(parse_tb_fade("WIDE"), (55.0, 85.0))
        self.assertEqual(infer_tb_fade(30.0, 65.0), "SUBTLE")
        self.assertEqual(infer_tb_opacity(0.31), "0.3")
        self.assertEqual(infer_tb_opacity(0.0), "0.3")

        # TOUMEIKAN in Cycles shows ZERO Cycles-only warning!
        card.select_target_tab("toumeikan")
        self.assertEqual(card.active_tab, "SHADING")
        self.assertEqual(card.style, "TOUMEIKAN")
        with _patch_locale("en_US"):
            plan_t = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertFalse(any("EEVEE-only" in n for n in _notices(plan_t)))

        # Bone-Radial GN normal mode forwards normal_mode="BONE_RADIAL" and apply_bake=False
        card.act("normals_mode", "bone_radial", host)
        card.act("apply_normals", None, host)
        self.assertEqual(source.calls[-1][0], "apply_normals")
        self.assertEqual(source.calls[-1][1]["normal_mode"], "BONE_RADIAL")
        self.assertFalse(source.calls[-1][1]["apply_bake"])

        # Hair highlight auto-picks TOUMEIKAN_POM when Translucent Film style is active
        card.act("apply_hair_highlight", None, host)
        self.assertEqual(source.calls[-1][0], "apply_hair_highlight")
        self.assertEqual(source.calls[-1][1]["hair_preset"], "TOUMEIKAN_POM")

        # Face SDF button dispatches TOUMEIKAN look_preset when Translucent Film style is active
        card.act("apply_face_sdf", None, host)
        self.assertEqual(source.calls[-1][0], "apply_face_sdf")
        self.assertEqual(source.calls[-1][1]["look_preset"], "TOUMEIKAN")
        self.assertTrue(source.calls[-1][1]["multi_elevation"])

        # Stylized Hair card exposes TOUMEIKAN_POM
        self.assertIn("TOUMEIKAN_POM", [k for k, _ in hair_card.HIGHLIGHT_PRESETS])

        # Through-Bangs target tab routes cleanly & renders in LTR, RTL, HiDPI without overflow
        card.select_target_tab("through_bangs")
        self.assertEqual(card.active_tab, "VIEW_CHEAT")
        self.assertEqual(card.cheat_subtab, "THROUGH_BANGS")
        for loc, rw, rh, sc in (("en_US", 1600, 900, 1.0), ("ar_EG", 1600, 900, 1.0), ("en_US", 1024, 700, 2.0)):
            with _patch_locale(loc):
                plan = card.layout(FakeView(), rw, rh, sc, kit.UiState())
                self.assertLessEqual(plan.card[0] + plan.card[2], rw + 1)
                self.assertLessEqual(plan.card[1] + plan.card[3], rh + 1)
                if sc == 1.0:
                    hits = _hits(plan)
                    self.assertTrue({"tb_apply", "tb_toggle", "tb_export_shaders", "tb_remove"} <= hits)

        # Live partial tuning & two-click confirm remove
        card.act("tb_opacity", "0.3", host)
        self.assertEqual(source.calls[-1][0], "tb_tune")
        self.assertEqual(source.calls[-1][1]["changed_field"], "tb_opacity")

        n_before = len(source.calls)
        card.act("tb_remove", None, host)
        self.assertEqual(card.confirm_remove, "tb_remove")
        self.assertEqual(len(source.calls), n_before)
        card.act("tb_remove", None, host)
        self.assertIsNone(card.confirm_remove)
        self.assertEqual(source.calls[-1][0], "tb_remove")

    def test_full_discovery_and_mcp_budget_parity(self):
        # Deferred MCP payload stays <= 16 KiB
        enc = json.dumps(external_mcp_tools.app_tools("deferred"), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(enc), 16384, f"Deferred MCP payload {len(enc)} B > 16384 B")

        self.assertIn("toumeikan_anime", {g.id for g in feature_guide.GUIDES})
        self.assertIn("toumeikan_anime", studio_manifest.V400_STUDIO_IDS)
        self.assertIn("SETUP_THROUGH_BANGS", agent_discovery_guides_v400.guide_anime_and_vroid())
        self.assertIn("TOUMEIKAN_POM", agent_discovery_guides_v400.guide_hair_studio())

        for q, expected_action in (
            ("through_bangs", "puppet_25d_ops"),
            ("bone_radial_normals", "anime_face_normals"),
            ("toumeikan", "anime_cel_shader"),
            ("toumeikan_pom", "stylized_hair_highlight"),
            ("multi_elevation_sdf", "anime_face_sdf_shader"),
            ("透過前髪", "puppet_25d_ops"),
            ("透明感", "anime_cel_shader"),
        ):
            act_res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)
            self.assertIn(expected_action, [m["kind"] for m in act_res["matches"]], f"ACTION search missed {q!r}")
            feat_res = v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 5})
            self.assertIn("toumeikan_anime", [m["id"] for m in feat_res["matches"]], f"FEATURE search missed {q!r}")

        # Signature card & anime studio profile expose v4.1.0 params without truncation
        self.assertIn("TOUMEIKAN", action_signature_card.signature_for_kind("anime_cel_shader"))
        self.assertIn("BONE_RADIAL", action_signature_card.signature_for_kind("anime_face_normals"))
        self.assertIn("TOUMEIKAN_POM", action_signature_card.signature_for_kind("stylized_hair_highlight"))
        self.assertIn("multi_elevation", action_signature_card.signature_for_kind("anime_face_sdf_shader"))
        p25_sig = action_signature_card.signature_for_kind("puppet_25d_ops")
        self.assertIn("SETUP_THROUGH_BANGS", p25_sig)
        self.assertIn("hair_object", p25_sig)
        anime_kinds = set(studio_profiles.STUDIO_PROFILES["anime"]["kinds"])
        self.assertTrue({"anime_face_normals", "stylized_hair_highlight", "anime_face_sdf_shader", "puppet_25d_ops"} <= anime_kinds)
        self.assertNotIn("apply_bake=True", agent_discovery_guides_v400.guide_anime_and_vroid())

        self.assertIn("anime_toolkit", [c["id"] for c in pal.search_studio_commands("through bangs")])


if __name__ == "__main__":
    unittest.main()
