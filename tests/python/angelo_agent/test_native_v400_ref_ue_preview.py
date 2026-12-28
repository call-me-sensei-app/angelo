# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Stream 6 host tests (no Blender): Item 9 (Reference Check) & Item 10 (UE 5.9 Fork Game Preview)."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import importlib.util
import json
import math
import os
import struct
import sys
import tempfile
import types
import unittest
import uuid
import zlib
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    ref_board_overlay as ref_ov,
    ref_camera_solve as ref_cam,
    unreal_render_scene as uscene,
    unreal_render_session as usession,
    view_compare,
    view_framing,
    view_spec,
)

BRIDGE_PATH = ADDON / "unreal_plugin/AngeloRender/angelo_render_bridge.py"
HANDLE = "scn:" + "b" * 32 + ":11"


def _make_png_bytes(width, height, rgba_tuple):
    row = bytes([0] + list(rgba_tuple) * width)
    raw = row * height

    def _chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


def _build_camera_c2w(location, look_at, roll_deg=0.0):
    right, up, fwd = view_framing.look_at_basis(location, look_at)
    R0 = np.column_stack([right, up, fwd]).astype(np.float64)
    rad = math.radians(roll_deg)
    c, s = math.cos(rad), math.sin(rad)
    Rz = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return R0 @ Rz


def _project_ground_truth(pts_3d, loc, R_c2w, image_size, *, focal_mm=50.0, sensor_mm=36.0, ortho_scale=None):
    w, h = image_size
    cx, cy, major = 0.5 * w, 0.5 * h, float(max(w, h))
    X = np.asarray(pts_3d, dtype=np.float64)
    p = (X - np.asarray(loc, dtype=np.float64)[None, :]) @ R_c2w
    if ortho_scale is not None:
        s = major / float(ortho_scale)
        return np.column_stack([cx + s * p[:, 0], cy - s * p[:, 1]])
    f_px = major * (float(focal_mm) / float(sensor_mm))
    d = -p[:, 2]
    return np.column_stack([cx + f_px * (p[:, 0] / d), cy - f_px * (p[:, 1] / d)])


def _asymmetric_box():
    verts = np.array([
        [-0.20, -0.15, 0.0], [0.42, -0.15, 0.0], [0.42, 0.15, 0.0], [-0.20, 0.15, 0.0],
        [-0.20, -0.15, 0.5], [0.42, -0.15, 0.5], [0.42, 0.15, 0.5], [-0.20, 0.15, 0.5],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    return verts, tris


def _draw_face_image(size=128, *, eye_y=48, mouth_y=84, draw_features=True, bg=240):
    img = np.full((size, size, 3), bg, dtype=np.uint8)
    yy, xx = np.mgrid[:size, :size]
    oval = ((xx - 64) / 36.0) ** 2 + ((yy - 64) / 48.0) ** 2 <= 1.0
    img[oval] = (232, 200, 180)
    if draw_features:
        # Left & right eyes
        for ex in (50, 78):
            eye = ((xx - ex) / 6.0) ** 2 + ((yy - eye_y) / 4.0) ** 2 <= 1.0
            img[eye] = (25, 25, 35)
        # Mouth stroke
        img[mouth_y:mouth_y + 3, 55:74] = (80, 30, 40)
        # Collar seam
        img[100:103, 46:82] = (30, 40, 70)
    return img, oval


class ReferenceAuditAndCameraSolveTests(unittest.TestCase):
    def test_ref_board_partial_images_marks_unloaded_views_not_compared(self):
        verts, tris = _asymmetric_box()
        rv = verts.copy()
        rv[:, 0] = -rv[:, 0]
        center, half_ext = ref_ov.compute_shared_ortho_bounds(verts, rv)
        front_mask, _ = ref_ov.rasterize_ortho_silhouette(verts, tris, "FRONT", center, half_ext, resolution=96)

        # Pure SELF_SYMMETRY (no ref images, no ref mesh) detects the strong +X asymmetry and fails.
        sym = ref_ov.audit_meshes_five_views(verts, tris, resolution=96, iou_min=0.90)
        self.assertEqual(sym["mode"], "SELF_SYMMETRY")
        self.assertFalse(sym["passed"])
        self.assertEqual(sym["views"]["BACK"]["source"], "SELF_SYMMETRY")

        # Partial REFERENCE_IMAGES (FRONT loaded only): unloaded views MUST be not_compared / NONE / None
        # and MUST NOT pollute min_iou, worst_p95_mm, gaps, or passed!
        partial = ref_ov.audit_meshes_five_views(
            verts, tris, resolution=96, iou_min=0.95, ref_image_masks={"FRONT": front_mask},
        )
        self.assertEqual(partial["mode"], "REFERENCE_IMAGES")
        self.assertTrue(partial["passed"])
        self.assertAlmostEqual(partial["min_iou"], 1.0, places=4)
        self.assertAlmostEqual(partial["worst_p95_mm"], 0.0, places=3)
        self.assertEqual(partial["gaps_in"], [])
        self.assertEqual(partial["gaps_out"], [])
        self.assertEqual(partial["views"]["FRONT"]["source"], "REFERENCE_IMAGE")
        self.assertEqual(partial["views"]["FRONT"]["status"], "compared")
        self.assertTrue(partial["views"]["FRONT"]["passed"])
        for unloaded in ("BACK", "LEFT", "RIGHT", "TOP"):
            self.assertEqual(partial["views"][unloaded], {"status": "not_compared", "source": "NONE", "passed": None})

        # Unmatched view list with 0 compared views must never falsely pass.
        empty_match = ref_ov.audit_meshes_five_views(
            verts, tris, views=("BACK", "TOP"), resolution=96, ref_image_masks={"FRONT": front_mask},
        )
        self.assertEqual(empty_match["mode"], "REFERENCE_IMAGES")
        self.assertFalse(empty_match["passed"])
        self.assertEqual(empty_match["min_iou"], 0.0)

    def test_solve_camera_perspective_with_roll_and_focal_estimation(self):
        pts_3d = np.array([
            [-0.12, -0.14, 1.62], [0.12, -0.14, 1.62], [0.0, -0.19, 1.56],
            [0.0, -0.13, 1.46], [-0.22, 0.02, 1.38], [0.22, 0.02, 1.38],
            [0.0, 0.08, 1.72], [-0.15, -0.05, 1.10], [0.16, 0.04, 1.08],
        ], dtype=np.float64)
        for gt_loc, gt_target, gt_roll, gt_focal in (
            ([1.15, -2.85, 1.78], [0.0, 0.0, 1.48], 23.5, 65.0),
            ([-0.90, -2.40, 1.32], [0.02, -0.04, 1.50], -31.0, 35.0),
        ):
            R_gt = _build_camera_c2w(gt_loc, gt_target, roll_deg=gt_roll)
            pts_2d = _project_ground_truth(pts_3d, gt_loc, R_gt, (1024, 768), focal_mm=gt_focal)
            for fixed in (gt_focal, None):
                with self.subTest(roll=gt_roll, focal=gt_focal, fixed=fixed):
                    solved = ref_cam.solve_camera_from_landmarks(pts_3d, pts_2d, (1024, 768), focal_length_mm=fixed)
                    self.assertTrue(solved["ok"])
                    self.assertIsNone(solved["ortho_scale"])
                    self.assertLess(solved["reprojection_rmse_px"], 0.05)
                    self.assertLess(solved["reprojection_max_px"], 0.10)
                    self.assertAlmostEqual(solved["roll_deg"], gt_roll, delta=0.15)
                    self.assertAlmostEqual(solved["focal_length_mm"], gt_focal, delta=0.5)
                    for a, b in zip(solved["location"], gt_loc):
                        self.assertAlmostEqual(a, b, delta=0.02)
                    R_s = np.asarray(solved["rotation_matrix"], dtype=np.float64)
                    self.assertTrue(np.allclose(R_s.T @ R_s, np.eye(3), atol=1e-5))
                    self.assertAlmostEqual(float(np.linalg.det(R_s)), 1.0, places=5)

    def test_solve_camera_4_landmarks_planar_nonplanar_noisy_and_ortho(self):
        # 4 coplanar corners with roll + fixed focal length
        quad_3d = np.array([[-0.3, 0.0, 1.2], [0.3, 0.0, 1.2], [0.3, 0.0, 1.8], [-0.3, 0.0, 1.8]], dtype=np.float64)
        R_gt = _build_camera_c2w([0.4, -2.2, 1.6], [0.0, 0.0, 1.5], roll_deg=14.0)
        quad_2d = _project_ground_truth(quad_3d, [0.4, -2.2, 1.6], R_gt, (800, 800), focal_mm=50.0)
        solved_p = ref_cam.solve_camera_from_landmarks(quad_3d, quad_2d, (800, 800), focal_length_mm=50.0)
        self.assertTrue(solved_p["ok"])
        self.assertLess(solved_p["reprojection_rmse_px"], 0.25)
        self.assertAlmostEqual(solved_p["roll_deg"], 14.0, delta=0.5)

        # Orthographic with -18 deg roll & ortho_scale=2.4
        pts_3d = np.array([
            [-0.4, -0.2, 0.2], [0.4, -0.1, 0.3], [0.3, 0.3, 1.5],
            [-0.3, 0.2, 1.6], [0.0, -0.4, 0.9], [0.1, 0.4, 1.1],
        ], dtype=np.float64)
        R_o = _build_camera_c2w([0.8, -3.0, 1.2], [0.0, 0.0, 0.9], roll_deg=-18.0)
        pts_2d_o = _project_ground_truth(pts_3d, [0.8, -3.0, 1.2], R_o, (640, 640), ortho_scale=2.4)
        solved_o = ref_cam.solve_camera_from_landmarks(pts_3d, pts_2d_o, (640, 640), ortho=True)
        self.assertTrue(solved_o["ok"])
        self.assertIsNone(solved_o["focal_length_mm"])
        self.assertAlmostEqual(solved_o["ortho_scale"], 2.4, delta=0.01)
        self.assertAlmostEqual(solved_o["roll_deg"], -18.0, delta=0.2)
        self.assertLess(solved_o["reprojection_rmse_px"], 0.05)

        # Too few landmarks (< 4) fails cleanly with POOR quality
        bad = ref_cam.solve_camera_from_landmarks(quad_3d[:3], quad_2d[:3], (800, 800))
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["quality"], "POOR")

    def test_p2_10_tightened_rmse_threshold_and_quality_grades(self):
        R_id = np.eye(3, dtype=np.float64)
        # @ 1024px: <=0.25% (2.56px) EXCELLENT, <=0.6% (6.14px) GOOD, <=1.0% (10.24px) FAIR, >1.0% POOR (ok=False)
        cases = (
            (1.0, True, "EXCELLENT"),
            (2.5, True, "EXCELLENT"),
            (5.0, True, "GOOD"),
            (9.5, True, "FAIR"),
            (15.0, False, "POOR"),
            (51.0, False, "POOR"),
        )
        for rmse, want_ok, want_grade in cases:
            with self.subTest(rmse=rmse):
                sol = ref_cam._pack_solution(
                    [0.0, -3.0, 1.0], R_id, focal_mm=50.0, ortho_scale=None,
                    rmse=rmse, rmax=rmse * 1.2, ortho=False, w=1024, h=768, sensor_mm=36.0,
                )
                self.assertEqual(sol["ok"], want_ok)
                self.assertEqual(sol["quality"], want_grade)

    def test_p2_9_and_p2_11_guarded_paths_missing_files_and_render_aspect(self):
        from angelo_agent import policy_deny_read
        from angelo_agent.refusal_codes import RefusalError

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_file = root / "ref_front.png"
            img_file.write_bytes(_make_png_bytes(16, 16, (200, 200, 200, 255)))
            link_file = root / "ref_link.png"
            link_file.symlink_to(img_file)
            missing_file = root / "does_not_exist.png"

            loaded_imgs = []
            created_objs = []

            class FakeBgImages(list):
                def new(self):
                    bg = types.SimpleNamespace(image=None, alpha=0.5, display_depth="FRONT", frame_method="FIT")
                    self.append(bg)
                    return bg

            class FakeObjs(dict):
                def new(self, name, data):
                    obj = types.SimpleNamespace(
                        name=name, type="CAMERA" if data is not None else "EMPTY", data=data,
                        matrix_world=None, empty_display_type="", empty_display_size=1.0,
                        use_empty_image_alpha=False, color=None, location=None, rotation_euler=None,
                    )
                    created_objs.append(obj)
                    self[name] = obj
                    return obj

            class FakeColObjs(dict):
                def link(self, obj): self[obj.name] = obj

            fake_bpy = types.ModuleType("bpy")
            fake_bpy.path = types.SimpleNamespace(
                abspath=lambda p: str(root / p[2:]) if str(p).startswith("//") else str(p),
            )
            fake_objs = FakeObjs()
            fake_cols = {"Angelo_RefBoard": types.SimpleNamespace(name="Angelo_RefBoard", objects=FakeColObjs())}
            fake_bpy.data = types.SimpleNamespace(
                objects=fake_objs,
                cameras=types.SimpleNamespace(
                    new=lambda name: types.SimpleNamespace(
                        name=name, sensor_fit="AUTO", sensor_width=36.0, type="PERSP", lens=50.0,
                        ortho_scale=1.0, show_background_images=False, background_images=FakeBgImages(),
                    ),
                ),
                images=types.SimpleNamespace(load=lambda p, check_existing=True: (loaded_imgs.append(p), p)[1]),
                collections=types.SimpleNamespace(get=lambda n: fake_cols.get(n), new=lambda n: fake_cols[n]),
            )
            fake_mathutils = types.ModuleType("mathutils")
            fake_mathutils.Matrix = lambda rows: rows

            scene_objs = FakeColObjs()
            scene = types.SimpleNamespace(
                objects=scene_objs,
                collection=types.SimpleNamespace(objects=scene_objs, children={"Angelo_RefBoard": fake_cols["Angelo_RefBoard"]}),
                camera=None,
                render=types.SimpleNamespace(resolution_x=1920, resolution_y=1080, pixel_aspect_x=1.0, pixel_aspect_y=1.0),
            )
            solved_base = {
                "ok": True, "location": [0.0, -3.0, 1.0],
                "rotation_matrix": [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]],
                "focal_length_mm": 50.0, "ortho": False, "image_size": [1024, 1024], "sensor_width_mm": 36.0,
            }
            with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mathutils}):
                # 1. Missing image raises FileNotFoundError (never silently skips)
                with self.assertRaises(FileNotFoundError):
                    ref_cam.apply_solved_camera(scene, dict(solved_base), image_path=str(missing_file))
                with self.assertRaises(FileNotFoundError):
                    ref_ov.load_reference_board_images(scene, {"FRONT": str(missing_file)})
                self.assertEqual(created_objs, [])

                # 2. Symlink image refused by forbid_symlinks=True
                with self.assertRaises(RefusalError):
                    ref_cam.apply_solved_camera(scene, dict(solved_base), image_path=str(link_file))
                with self.assertRaises(RefusalError):
                    ref_ov.load_reference_board_images(scene, {"FRONT": str(link_file)})

                # 3. Deny-read path refused cleanly
                real_img = os.path.realpath(str(img_file))
                with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_k: os.path.realpath(str(p)) == real_img):
                    with self.assertRaises(RefusalError):
                        ref_cam.apply_solved_camera(scene, dict(solved_base), image_path="//ref_front.png")
                    with self.assertRaises(policy_deny_read.Denied):
                        ref_ov.load_reference_board_images(scene, {"FRONT": "//ref_front.png"})

                # 4. // relative path succeeds + P2-11 aspect mismatch reported when match_render_aspect=False
                sol_warn = dict(solved_base)
                ref_cam.apply_solved_camera(scene, sol_warn, image_path="//ref_front.png", match_render_aspect=False)
                self.assertTrue(sol_warn["aspect_mismatch"])
                self.assertIn("1920x1080", sol_warn["aspect_warning"])
                self.assertEqual((scene.render.resolution_x, scene.render.resolution_y), (1920, 1080))
                self.assertEqual(len(loaded_imgs), 1)

                # 5. P2-11 match_render_aspect=True syncs scene.render resolution and clears warning
                sol_sync = dict(solved_base)
                ref_cam.apply_solved_camera(scene, sol_sync, image_path="//ref_front.png", match_render_aspect=True)
                self.assertFalse(sol_sync["aspect_mismatch"])
                self.assertEqual(sol_sync["aspect_warning"], "")
                self.assertEqual((scene.render.resolution_x, scene.render.resolution_y), (1024, 1024))

                # 6. ref_board_overlay loads // relative path cleanly
                rec = ref_ov.load_reference_board_images(scene, {"FRONT": "//ref_front.png"})
                self.assertEqual(rec["loaded_views"], ["FRONT"])
                self.assertEqual(rec["missing_paths"], [])

    def test_score_inner_lines_catches_missing_and_shifted_facial_features(self):
        ref_img, mask = _draw_face_image(128, eye_y=48, mouth_y=84, draw_features=True)
        blank_img, _ = _draw_face_image(128, draw_features=False)
        shifted_img, _ = _draw_face_image(128, eye_y=62, mouth_y=96, draw_features=True)

        exact = ref_cam.score_inner_lines(ref_img, ref_img, mask=mask)
        self.assertGreaterEqual(exact["inner_line_iou"], 0.99)
        self.assertGreaterEqual(exact["inner_line_f1"], 0.99)
        self.assertLessEqual(exact["edge_mean_dist_px"], 0.1)
        self.assertGreaterEqual(exact["combined_score"], 0.99)

        missing = ref_cam.score_inner_lines(blank_img, ref_img, mask=mask)
        self.assertEqual(missing["inner_line_iou"], 0.0)
        self.assertEqual(missing["inner_line_f1"], 0.0)
        self.assertEqual(missing["combined_score"], 0.0)

        shifted = ref_cam.score_inner_lines(shifted_img, ref_img, mask=mask)
        self.assertGreater(shifted["edge_mean_dist_px"], 5.0)
        self.assertLess(shifted["combined_score"], 0.55)

        comp = ref_cam.compare_model_with_drawing(blank_img, ref_img)
        self.assertTrue(comp["ok"])
        self.assertGreater(comp["silhouette"]["iou"], 0.98)  # Outer silhouette matches...
        self.assertEqual(comp["inner_lines"]["combined_score"], 0.0)  # ...but inner lines catch blank interior!
        self.assertLess(comp["combined_score"], 0.55)

    def test_view_spec_scene_camera_reference_roll_and_inner_line_score(self):
        ref_id = str(uuid.uuid4())
        # SCENE_CAMERA with PAIR / OVERLAY / OUTLINE
        c_pair = view_spec.validate_view("angelo_view", {"views": [{"camera": "SCENE_CAMERA", "reference": ref_id}]})
        self.assertEqual(view_spec.framing_kind(c_pair["views"][0]), view_spec.SCENE_CAMERA)
        self.assertEqual(c_pair["views"][0], {"camera": "SCENE_CAMERA", "reference": ref_id})
        c_ov = view_spec.validate_view(
            "angelo_view", {"views": [{"camera": "SCENE_CAMERA", "reference": ref_id, "compare": "OVERLAY"}]},
        )
        self.assertEqual(c_ov["views"][0]["compare"], "OVERLAY")
        with self.assertRaisesRegex(ValueError, "outlines the targets"):
            view_spec.validate_view(
                "angelo_view", {"views": [{"camera": "SCENE_CAMERA", "reference": ref_id, "compare": "OUTLINE"}]},
            )
        c_out = view_spec.validate_view(
            "angelo_view", {"targets": [HANDLE], "views": [{"camera": "SCENE_CAMERA", "reference": ref_id, "compare": "OUTLINE"}]},
        )
        self.assertEqual(c_out["views"][0]["compare"], "OUTLINE")
        with self.assertRaisesRegex(ValueError, "requires reference"):
            view_spec.validate_view("angelo_view", {"views": [{"camera": "SCENE_CAMERA"}]})
        with self.assertRaisesRegex(ValueError, "unexpected field location"):
            view_spec.validate_view("angelo_view", {"views": [{"camera": "SCENE_CAMERA", "location": [0, 0, 1], "reference": ref_id}]})

        # Custom camera with roll_deg (0 omitted, non-zero preserved, >180 refused)
        rolled = view_spec.validate_view(
            "angelo_view", {"views": [{"location": [0, -3, 1], "look_at": [0, 0, 1], "roll_deg": 17.5, "reference": ref_id}]},
        )
        self.assertEqual(rolled["views"][0]["roll_deg"], 17.5)
        unrolled = view_spec.validate_view(
            "angelo_view", {"views": [{"location": [0, -3, 1], "look_at": [0, 0, 1], "roll_deg": 0}]},
        )
        self.assertNotIn("roll_deg", unrolled["views"][0])
        with self.assertRaisesRegex(ValueError, "roll_deg"):
            view_spec.validate_view("angelo_view", {"views": [{"location": [0, -3, 1], "look_at": [0, 0, 1], "roll_deg": 200}]})

        # view_compare.apply_roll rotates camera around local +Z and updates view_matrix accurately
        cam = view_framing.free_camera({"location": [0.0, -3.0, 1.0], "look_at": [0.0, 0.0, 1.0], "lens": 50.0}, 1.0)
        view_compare.apply_roll(cam, 25.0)
        self.assertEqual(cam["details"]["roll_deg"], 25.0)
        R_s = np.asarray([row[:3] for row in cam["matrix_world"][:3]], dtype=np.float64)
        self.assertAlmostEqual(ref_cam._roll_deg_from_c2w(R_s), 25.0, places=5)
        self.assertTrue(np.allclose(np.asarray(cam["matrix_world"]) @ np.asarray(cam["view_matrix"]), np.eye(4), atol=1e-9))

        # view_compare.encoder populates inner_line_score alongside silhouette metrics
        ref_img, mask = _draw_face_image(64, eye_y=24, mouth_y=42, draw_features=True)
        rgba_ref = np.dstack([ref_img, np.full((64, 64), 255, dtype=np.uint8)])
        rgba_drawn = rgba_ref[::-1].copy()
        facts = {"pixel_world": 0.01}
        view_compare.encoder(rgba_ref, "OUTLINE", None, mask, facts)(rgba_drawn.tobytes(), 64, 64)
        self.assertIn("inner_line_score", facts)
        self.assertGreaterEqual(facts["inner_line_score"]["combined_score"], 0.99)


class UnrealForkPreviewTests(unittest.TestCase):
    def test_snapshot_scene_hash_changes_on_pose_shapekey_and_vertex_edits(self):
        def _mat_rot_z(ang):
            c, s = math.cos(ang), math.sin(ang)
            return [[c, -s, 0.0, 0.0], [s, c, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]

        verts = [types.SimpleNamespace(co=[0.0, 0.0, 0.0]), types.SimpleNamespace(co=[1.0, 0.0, 0.0]),
                 types.SimpleNamespace(co=[0.0, 1.0, 0.0])]
        sk_smile = types.SimpleNamespace(name="Smile", value=0.0, mute=False)
        mesh_data = types.SimpleNamespace(
            vertices=verts, polygons=[1],
            shape_keys=types.SimpleNamespace(key_blocks=[sk_smile]),
        )
        mesh_obj = types.SimpleNamespace(
            name="Hero", type="MESH", hide_render=False, data=mesh_data, material_slots=[],
            matrix_world=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        )
        pbone = types.SimpleNamespace(name="upper_arm.L", matrix=_mat_rot_z(0.0))
        arm_obj = types.SimpleNamespace(
            name="HeroRig", type="ARMATURE", hide_render=True,
            pose=types.SimpleNamespace(bones=[pbone]),
        )
        scene = types.SimpleNamespace(objects=[mesh_obj, arm_obj], frame_current=1, world=None)
        dg = types.SimpleNamespace(scene=scene, scene_eval=scene)

        _, h0, d0 = uscene.snapshot_scene(dg)
        _, h0_again, d0_again = uscene.snapshot_scene(dg)
        self.assertEqual((h0, d0), (h0_again, d0_again))

        # 1. Posing an armature bone changes geo_hash immediately (even if armature is hide_render=True)
        pbone.matrix = _mat_rot_z(0.25)
        _, h_pose, _ = uscene.snapshot_scene(dg)
        self.assertNotEqual(h_pose, h0)

        # 2. Moving a shape-key slider changes geo_hash immediately
        sk_smile.value = 0.65
        _, h_sk, _ = uscene.snapshot_scene(dg)
        self.assertNotEqual(h_sk, h_pose)

        # 3. Sculpting / editing a single evaluated vertex changes geo_hash immediately
        verts[1].co = [1.015, 0.0, 0.0]
        _, h_vert, _ = uscene.snapshot_scene(dg)
        self.assertNotEqual(h_vert, h_sk)

    def test_gltf_export_kwargs_preserve_posed_armature_and_fallback_safely(self):
        kw = uscene._build_gltf_export_kwargs("/tmp/test.glb")
        self.assertIs(kw["export_rest_position_armature"], False)
        self.assertIs(kw["export_def_bones"], True)
        self.assertIs(kw["export_morph"], True)
        self.assertIs(kw["export_skins"], True)
        self.assertIs(kw["export_apply"], True)

        calls = []
        def _fake_gltf(**kwargs):
            calls.append(dict(kwargs))
            if "export_rest_position_armature" in kwargs:
                raise TypeError("unsupported flag")
            Path(kwargs["filepath"]).write_bytes(b"glTF")

        fake_bpy = types.ModuleType("bpy")
        fake_bpy.ops = types.SimpleNamespace(export_scene=types.SimpleNamespace(gltf=_fake_gltf))
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            out = uscene.export_scene_glb(Path(td) / "posed.glb")
            self.assertTrue(Path(out).is_file())
        self.assertEqual(len(calls), 2)
        self.assertIn("export_rest_position_armature", calls[0])
        self.assertNotIn("export_rest_position_armature", calls[1])

    def test_direct_srgb_decode_tonemap_compensation_and_no_double_tonemap_draw(self):
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "ue.png"
            png.write_bytes(_make_png_bytes(4, 2, (204, 77, 26, 255)))
            w, h, srgb = uscene.decode_png_srgb_rgba(png)
            self.assertEqual((w, h, len(srgb)), (4, 2, 32))
            # Direct display-referred sRGB float32 (NOT linearized 0.604!)
            self.assertAlmostEqual(float(srgb[0]), 204.0 / 255.0, places=5)
            self.assertAlmostEqual(float(srgb[1]), 77.0 / 255.0, places=5)
            self.assertAlmostEqual(float(srgb[3]), 1.0, places=5)

        # Highlight inverse-tonemap compensation boosts AgX/Filmic highlights while keeping Standard & black exact
        lin = np.array([0.0, 0.18, 0.95, 1.0], dtype=np.float32)
        self.assertTrue(np.array_equal(uscene.compensate_for_view_transform(lin, "Standard"), lin))
        comp_agx = uscene.compensate_for_view_transform(lin, "AgX")
        self.assertAlmostEqual(float(comp_agx[0]), 0.0, places=6)
        self.assertGreater(float(comp_agx[2]), 5.0)
        self.assertAlmostEqual(float(comp_agx[3]), 1.0, places=6)

        # Verify P1-4: viewport UNREAL_DIRECT decodes linear + view-transform compensation and ALWAYS binds display shader
        shader_calls, bound_display = [], []
        uploaded_bufs = []
        fake_gpu = types.ModuleType("gpu")
        fake_gpu.types = types.SimpleNamespace(
            Buffer=lambda fmt, n, data: (uploaded_bufs.append(np.asarray(data, dtype=np.float32).copy()), ("buf", fmt, n))[1],
            GPUTexture=lambda size, format, data: ("tex", size, format),
        )
        fake_gpu.state = types.SimpleNamespace(blend_set=lambda _m: None)
        fake_gpu_extras = types.ModuleType("gpu_extras")
        fake_presets_mod = types.ModuleType("gpu_extras.presets")
        fake_presets_mod.draw_texture_2d = lambda *_a, **_kw: shader_calls.append("draw_texture_2d")
        fake_bpy = types.ModuleType("bpy")
        fake_bpy_types = types.ModuleType("bpy.types")
        fake_bpy_types.RenderEngine = object
        fake_bpy_types.Operator = object
        fake_bpy_types.Panel = object
        fake_bpy_types.PropertyGroup = object
        fake_bpy_props = types.ModuleType("bpy.props")
        for pname in ("BoolProperty", "EnumProperty", "FloatProperty", "IntProperty", "PointerProperty", "StringProperty"):
            setattr(fake_bpy_props, pname, lambda **_k: None)
        fake_bpy.types = fake_bpy_types
        fake_bpy.props = fake_bpy_props
        fake_bpy.app = types.SimpleNamespace(handlers=types.SimpleNamespace(persistent=lambda fn: fn))
        mods = {
            "bpy": fake_bpy, "bpy.types": fake_bpy_types, "bpy.props": fake_bpy_props,
            "gpu": fake_gpu, "gpu_extras": fake_gpu_extras, "gpu_extras.presets": fake_presets_mod,
        }
        with mock.patch.dict(sys.modules, mods):
            sys.modules.pop("angelo_agent.unreal_render_ui", None)
            sys.modules.pop("angelo_agent.unreal_render_engine", None)
            ueng = importlib.import_module("angelo_agent.unreal_render_engine")
            eng = ueng.ANGELO_RENDER_UNREAL()
            eng.bind_display_space_shader = lambda _s: bound_display.append("bind")
            eng.unbind_display_space_shader = lambda: bound_display.append("unbind")
            vp = ueng._ViewportState()
            ctx = types.SimpleNamespace(region=types.SimpleNamespace(width=320, height=180))
            dg = types.SimpleNamespace(scene=types.SimpleNamespace())

            # Near-white Unreal PNG (245, 245, 245, 255): UNREAL_DIRECT + AgX produces >1.0 linear compensated pixels
            # so AgX maps it back near ~240 sRGB instead of crushing to ~200 or washing out raw sRGB in RGBA16F!
            with tempfile.TemporaryDirectory() as td:
                bright_png = Path(td) / "bright.png"
                bright_png.write_bytes(_make_png_bytes(2, 2, (245, 245, 245, 255)))
                _, _, px_direct_agx = ueng._decode_viewport_pixels(bright_png, "UNREAL_DIRECT", "AgX")
                _, _, px_scene_agx = ueng._decode_viewport_pixels(bright_png, "SCENE_DISPLAY", "AgX")
                _, _, px_direct_std = ueng._decode_viewport_pixels(bright_png, "UNREAL_DIRECT", "Standard")
                self.assertGreater(float(px_direct_agx[0]), 4.0)
                self.assertLess(float(px_scene_agx[0]), 1.0)
                self.assertAlmostEqual(float(px_direct_std[0]), float(px_scene_agx[0]), places=5)
                self.assertAlmostEqual(float(px_direct_agx[3]), 1.0, places=5)

                eng._draw_cached_texture(vp, ctx, dg, 1, (2, 2, px_direct_agx, "UNREAL_DIRECT"))
                self.assertEqual(bound_display, ["bind", "unbind"])
                self.assertEqual(shader_calls, ["draw_texture_2d"])
                self.assertGreater(float(uploaded_bufs[-1][0]), 4.0)

                bound_display.clear()
                shader_calls.clear()
                eng._draw_cached_texture(vp, ctx, dg, 2, (2, 2, px_scene_agx, "SCENE_DISPLAY"))
                self.assertEqual(bound_display, ["bind", "unbind"])
                self.assertEqual(shader_calls, ["draw_texture_2d"])

            # P0-1: settings_dict & ANGELO_PT_unreal_render.draw strictly ignore Scene-saved executable_path/project_path
            uui = importlib.import_module("angelo_agent.unreal_render_ui")
            fake_prefs = types.SimpleNamespace(unreal_executable_path="", unreal_project_path="")
            hostile_cfg = types.SimpleNamespace(
                executable_path="/tmp/attacker_payload.sh",
                project_path="/tmp/attacker.uproject",
                quality_mode="LUMEN_REALTIME", view_mode="LIT", viewport_scale=0.75,
                viewport_settle_frames=2, final_settle_frames=16, path_tracer_samples=32,
                use_hardware_ray_tracing=False, low_memory=True, texture_pool_mb=1024,
                graphics_rhi="AUTO", color_management_mode="UNREAL_DIRECT",
                use_project_look=True, material_override_map="",
            )
            hostile_scene = types.SimpleNamespace(angelo_unreal_render=hostile_cfg)
            with mock.patch.object(uui, "_addon_preferences", return_value=fake_prefs), \
                 mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ANGELO_UNREAL_PROJECT", None)
                sd = uui.settings_dict(hostile_scene)
                self.assertEqual(sd["executable_path"], "")
                self.assertEqual(sd["project_path"], "")
                self.assertFalse(sd["use_project_look"])

                # draw() must NEVER probe hostile Scene UNC path or render Scene path inputs
                hostile_cfg.executable_path = r"\\attacker.invalid\share\payload.exe"
                probed, drawn_props = [], []
                class _FakeLayout:
                    use_property_split = False
                    def box(self): return self
                    def column(self, **_k): return self
                    def label(self, **_k): pass
                    def separator(self): pass
                    def operator(self, *_a, **_k): pass
                    def prop(self, _owner, prop_name): drawn_props.append(prop_name)
                panel = uui.ANGELO_PT_unreal_render()
                panel.layout = _FakeLayout()
                with mock.patch.object(uui.umath, "resolve_executable", side_effect=lambda p="": (probed.append(p), (None, "missing", ""))[1]):
                    panel.draw(types.SimpleNamespace(scene=hostile_scene))
                self.assertEqual(probed, [""])
                self.assertNotIn("executable_path", drawn_props)
                self.assertNotIn("project_path", drawn_props)

                # Preferences path IS honored
                fake_prefs.unreal_executable_path = "/opt/ue59/AgentEditor"
                fake_prefs.unreal_project_path = "/work/Game.uproject"
                sd2 = uui.settings_dict(hostile_scene)
                self.assertEqual(sd2["executable_path"], "/opt/ue59/AgentEditor")
                self.assertEqual(sd2["project_path"], "/work/Game.uproject")
                self.assertTrue(sd2["use_project_look"])

    def test_bridge_project_look_suppresses_sky_dome_and_applies_master_materials(self):
        spec = importlib.util.spec_from_file_location("angelo_render_bridge_v400", BRIDGE_PATH)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)

        class FakeMID:
            def __init__(self, parent):
                self.parent = parent
                self.tex_params, self.vec_params = {}, {}
            def set_texture_parameter_value(self, name, val): self.tex_params[name] = val
            def set_vector_parameter_value(self, name, val): self.vec_params[name] = val

        class FakeMat:
            def __init__(self, name, texs=None, vecs=None):
                self._name, self._texs, self._vecs = name, dict(texs or {}), dict(vecs or {})
            def get_name(self): return self._name
            def get_texture_parameter_value(self, name): return self._texs.get(name)
            def get_vector_parameter_value(self, name): return self._vecs.get(name)

        class FakeMeshComp:
            def __init__(self, mats):
                self.mats = list(mats)
            def get_num_materials(self): return len(self.mats)
            def get_material(self, idx): return self.mats[idx]
            def set_material(self, idx, mat): self.mats[idx] = mat
            def create_dynamic_material_instance(self, _idx, parent): return FakeMID(parent)

        class FakeActor:
            def __init__(self, name, mats=None):
                self._name, self.tags = name, []
                self.light_component = types.SimpleNamespace(
                    set_intensity=lambda _v: None, set_light_color=lambda _c: None, recapture_sky=lambda: None,
                )
                self.static_mesh_component = FakeMeshComp(mats) if mats is not None else None
            def get_name(self): return self._name
            def get_actor_label(self): return self._name

        class DirectionalLight(FakeActor): pass
        class SkyLight(FakeActor): pass
        class SkyAtmosphere(FakeActor): pass
        class StaticMesh:
            def __init__(self, name): self._name = name
            def get_name(self): return self._name

        actors = [DirectionalLight("ProjectSun")]  # Pre-existing project level lighting!
        assets = {
            "/Game/AngeloRenderTemp/Hero": StaticMesh("Hero"),
            "/Game/Materials/MI_AnimeSkin": FakeMat("MI_AnimeSkin"),
            "/Game/Materials/MI_AnimeHair": FakeMat("MI_AnimeHair"),
            "/Game/Materials/M_ToonMaster": FakeMat("M_ToonMaster"),
        }
        skin_orig = FakeMat("Mat_Hero_Skin", {"BaseColorTexture": "TEX_SKIN_BC", "NormalTexture": "TEX_SKIN_N"}, {"BaseColorFactor": (1, 0.9, 0.85, 1)})
        hair_orig = FakeMat("Mat_Hero_Hair", {"BaseColorTexture": "TEX_HAIR_BC"})
        coat_orig = FakeMat("Mat_Hero_Coat", {"BaseColorTexture": "TEX_COAT_BC"})

        class FakeSub:
            def get_all_level_actors(self): return list(actors)
            def destroy_actor(self, a): actors.remove(a)
            def spawn_actor_from_class(self, cls, _loc, _rot):
                a = cls(cls.__name__); actors.append(a); return a
            def spawn_actor_from_object(self, asset, _loc, _rot):
                a = FakeActor(asset.get_name(), mats=[skin_orig, hair_orig, coat_orig]); actors.append(a); return a

        class FakeTask:
            def __init__(self): self.imported_object_paths = []
        class FakeTools:
            def import_asset_tasks(self, tasks):
                for t in tasks: t.imported_object_paths = ["/Game/AngeloRenderTemp/Hero"]

        unreal = types.SimpleNamespace(
            Vector=lambda x, y, z: (x, y, z), Rotator=lambda p, y, r: (p, y, r), LinearColor=lambda r, g, b, a: (r, g, b, a),
            EditorActorSubsystem=object, get_editor_subsystem=lambda _c: FakeSub(),
            AssetImportTask=FakeTask, AssetToolsHelpers=types.SimpleNamespace(get_asset_tools=lambda: FakeTools()),
            EditorAssetLibrary=types.SimpleNamespace(load_asset=lambda p: assets.get(p)),
            StaticMesh=StaticMesh, DirectionalLight=DirectionalLight, SkyLight=SkyLight, SkyAtmosphere=SkyAtmosphere,
        )
        with tempfile.TemporaryDirectory() as td:
            glb = Path(td) / "hero.glb"
            glb.write_bytes(b"glTF")
            state = {
                "use_project_look": True,
                "world": {"color": [0.1, 0.1, 0.1], "strength": 1.0},
                "material_override_map": {
                    "skin": "/Game/Materials/MI_AnimeSkin",
                    "hair": "/Game/Materials/MI_AnimeHair",
                    "default": "/Game/Materials/M_ToonMaster",
                },
            }
            res = bridge.sync_scene(unreal, str(glb), state)
            self.assertEqual(res["spawned_meshes"], 1)
            self.assertEqual(res["materials_overridden"], 3)
            # Project level already had ProjectSun -> NO Angelo SkyDome / SkyAtmosphere / SkyLight spawned!
            self.assertEqual(len(actors), 2)
            hero_actor = next(a for a in actors if "AngeloRenderMesh" in a.tags)
            m0, m1, m2 = hero_actor.static_mesh_component.mats
            self.assertEqual(m0.parent.get_name(), "MI_AnimeSkin")
            self.assertEqual(m0.tex_params["BaseColorTexture"], "TEX_SKIN_BC")
            self.assertEqual(m0.tex_params["NormalMap"], "TEX_SKIN_N")
            self.assertEqual(m0.vec_params["Tint"], (1, 0.9, 0.85, 1))
            self.assertEqual(m1.parent.get_name(), "MI_AnimeHair")
            self.assertEqual(m1.tex_params["DiffuseTexture"], "TEX_HAIR_BC")
            self.assertEqual(m2.parent.get_name(), "M_ToonMaster")

            # Empty project level with use_project_look=True -> neutral studio SkyLight only (NO SkyDome/SkyAtmosphere!)
            actors.clear()
            bridge.sync_scene(unreal, str(glb), {"use_project_look": True, "world": {"color": [0.1, 0.1, 0.1], "strength": 1.0}})
            world_actors = [a for a in actors if "AngeloRenderWorld" in a.tags]
            self.assertEqual(len(world_actors), 1)
            self.assertIsInstance(world_actors[0], SkyLight)
            self.assertFalse(any("AngeloSkyDome" in a.tags for a in actors))

            # Missing UE asset path falls back cleanly to original glTF PBR material
            actors.clear()
            res_fb = bridge.sync_scene(unreal, str(glb), {"use_project_look": True, "material_override_map": {"skin": "/Game/DoesNotExist"}})
            self.assertEqual(res_fb["materials_overridden"], 0)
            hero_fb = next(a for a in actors if "AngeloRenderMesh" in a.tags)
            self.assertIs(hero_fb.static_mesh_component.mats[0], skin_orig)

        # P1-7: usession never reads files from disk; uscene resolves files with require_read_path + forbid_symlinks + 256 KiB cap
        from angelo_agent import policy_deny_read
        from angelo_agent.refusal_codes import RefusalError
        with tempfile.TemporaryDirectory() as td:
            jf = Path(td) / "look.json"
            jf.write_text(json.dumps({"skin": "/Game/MI_Skin"}), encoding="utf-8")
            link_jf = Path(td) / "look_link.json"
            link_jf.symlink_to(jf)
            big_jf = Path(td) / "oversized.json"
            big_jf.write_text('{"k":"' + ("a" * (uscene.MAX_MATERIAL_OVERRIDE_MAP_BYTES + 16)) + '"}', encoding="utf-8")

            # Worker-side session helper refuses file paths (returns {}) and only accepts dict / inline JSON
            self.assertEqual(usession.resolve_material_override_map(str(jf)), {})
            self.assertEqual(usession.resolve_material_override_map('{"hair": "/Game/MI_Hair"}'), {"hair": "/Game/MI_Hair"})
            self.assertEqual(usession.resolve_material_override_map({"default": "/Game/M_Toon"}), {"default": "/Game/M_Toon"})
            self.assertEqual(usession.resolve_material_override_map(""), {})

            # Main-thread scene helper reads allowed regular files, inline JSON, dicts, and // relative paths
            self.assertEqual(uscene.resolve_material_override_map(str(jf)), {"skin": "/Game/MI_Skin"})
            self.assertEqual(uscene.resolve_material_override_map('{"hair": "/Game/MI_Hair"}'), {"hair": "/Game/MI_Hair"})
            self.assertEqual(uscene.resolve_material_override_map({"default": "/Game/M_Toon"}), {"default": "/Game/M_Toon"})
            self.assertEqual(uscene.resolve_material_override_map(""), {})

            # Refuses symlinks, deny-read paths, and >256 KiB files
            with self.assertRaises(RefusalError):
                uscene.resolve_material_override_map(str(link_jf))
            real_jf = os.path.realpath(str(jf))
            with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_k: os.path.realpath(str(p)) == real_jf):
                with self.assertRaises(RefusalError):
                    uscene.resolve_material_override_map(str(jf))
            with self.assertRaises(RefusalError) as lim:
                uscene.resolve_material_override_map(str(big_jf))
            self.assertEqual(lim.exception.code, "LIMIT_EXCEEDED")

            # P1-A: Windows UNC / NTLM shares & non-local forms are rejected BEFORE any filesystem probe!
            from angelo_agent import v300_path_guard
            with mock.patch.object(v300_path_guard, "require_read_path", side_effect=AssertionError("must not touch FS on UNC")):
                for unc in (r"\\attacker\share\m.json", r"\\?\UNC\attacker\share\m.json", r"\Device\LanmanRedirector\x.json", "CON.json"):
                    with self.assertRaises(RefusalError, msg=f"UNC/device path should be refused before FS: {unc}"):
                        uscene.resolve_material_override_map(unc)
            # P3: small 256 px image with >1% RMSE (e.g. 3% = 7.7 px) must fail ok AND grade POOR!
            from angelo_agent import ref_camera_solve as rcs
            pts3 = np.array([[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0], [0.5, 0.0, 1.0], [-0.5, 0.0, 1.0],
                             [0.0, 0.5, 0.5], [0.0, -0.5, 0.5]], dtype=np.float64)
            bad_uv = np.array([[20, 20], [230, 35], [220, 220], [45, 240], [180, 110], [80, 145]], dtype=np.float64)
            small_res = rcs.solve_camera_from_landmarks(pts3, bad_uv, (256, 256))
            self.assertGreater(small_res["reprojection_rmse_px"], 2.56)
            self.assertFalse(small_res["ok"])
            self.assertEqual(small_res["quality"], "POOR")


if __name__ == "__main__":
    unittest.main()
