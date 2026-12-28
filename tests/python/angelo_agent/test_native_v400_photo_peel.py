# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host test suite for Angelo v4.0.0 Photo Peel Studio (perspective homography, Stitch/Stamp, surfaces, atlas, AI prompt & card)."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

try:
    import numpy as np
except ImportError:
    np = None

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
ADDON = ADDON_PARENT / "angelo_agent"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_signature_card as asc,
    agent_catalog_ux,
    card_kit as kit,
    image_to_pbr_card as card_mod,
    image_to_pbr_spec as pspec,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.photo_peel import ai_enhance  # noqa: E402

if np is not None:
    from angelo_agent import image_to_pbr_math as pmath  # noqa: E402
    from angelo_agent.studios.photo_peel import (  # noqa: E402
        atlas as atlas_mod,
        geometry as geom,
        seamless as seam_mod,
        surfaces as surf_mod,
    )


def _synth_pinhole_warped_photo(pattern_hw4, width=384, height=384, aspect_3d=1.0, pitch_deg=26.0, yaw_deg=22.0):
    """Project a 3D textured rectangle of size ``(aspect_3d, 1.0)`` through a pinhole camera into a photo."""
    f = 1.15 * max(width, height)
    cx, cy = 0.5 * width, 0.5 * height
    rx = math.radians(pitch_deg)
    ry = math.radians(yaw_deg)
    Rx = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]], dtype=np.float64)
    Ry = np.array([[math.cos(ry), 0, math.sin(ry)], [0, 1, 0], [-math.sin(ry), 0, math.cos(ry)]], dtype=np.float64)
    R = Rx @ Ry
    hw, hh = 0.5 * aspect_3d, 0.5
    # 3D corners in camera-looking +Z space: TL, TR, BR, BL (y down in camera coords)
    pts_3d = np.array([[-hw, -hh, 0.0], [hw, -hh, 0.0], [hw, hh, 0.0], [-hw, hh, 0.0]], dtype=np.float64)
    cam = (pts_3d @ R.T) + np.array([0.0, 0.0, 2.3], dtype=np.float64)
    proj = np.stack([cx + f * cam[:, 0] / cam[:, 2], cy + f * cam[:, 1] / cam[:, 2]], axis=1)
    corners_norm = np.stack([proj[:, 0] / width, proj[:, 1] / height], axis=1)

    # Render synthetic photo by inverting homography from photo pixels -> pattern [0, 1]^2
    H, ok = geom.square_to_quad_homography(corners_norm)
    assert ok and H is not None
    H_inv = np.linalg.inv(H)
    xs = (np.arange(width, dtype=np.float64) + 0.5) / width
    ys_top = (np.arange(height, dtype=np.float64) + 0.5) / height
    # Build bottom-up image to match Blender convention
    ys = ys_top[::-1]
    xx, yy = np.meshgrid(xs, ys)
    denom = H_inv[2, 0] * xx + H_inv[2, 1] * yy + H_inv[2, 2]
    u = (H_inv[0, 0] * xx + H_inv[0, 1] * yy + H_inv[0, 2]) / np.maximum(denom, 1e-6)
    v = (H_inv[1, 0] * xx + H_inv[1, 1] * yy + H_inv[1, 2]) / np.maximum(denom, 1e-6)
    inside = (u >= 0.0) & (u <= 1.0) & (v >= 0.0) & (v <= 1.0)
    ph, pw = pattern_hw4.shape[:2]
    px = np.clip((u * (pw - 1)).astype(np.int32), 0, pw - 1)
    py = np.clip(((1.0 - v) * (ph - 1)).astype(np.int32), 0, ph - 1)  # bottom-up pattern
    photo = np.full((height, width, 4), (0.12, 0.14, 0.16, 1.0), dtype=np.float32)
    photo[inside] = pattern_hw4[py[inside], px[inside]]
    return photo, corners_norm


class TestPhotoPeelHygieneAndSchemas(unittest.TestCase):
    def test_pure_modules_import_without_numpy_or_blender(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.studios.photo_peel.spec\n"
            "import angelo_agent.studios.photo_peel.ai_enhance\n"
            "import angelo_agent.image_to_pbr_card_tabs\n"
            "import angelo_agent.image_to_pbr_card\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_headers_line_limits_and_no_star_imports(self):
        peel_dir = ADDON / "studios" / "photo_peel"
        files = sorted(peel_dir.glob("*.py"))
        self.assertGreaterEqual(len(files), 12)
        for path in files:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{path.name} has {len(lines)} lines (>500)")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            for node in ast.walk(ast.parse(text, filename=str(path))):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")

    def test_schema_validation_and_discovery_routing(self):
        op = validate_operation({
            "kind": "photo_peel_ops",
            "target": "scn:scene:abc",
            "parameters": {
                "operation": "EXTRACT_SWATCH",
                "swatch_name": "brick",
                "filepath": "/tmp/wall.jpg",
                "quad_corners": [[0.1, 0.2], [0.8, 0.15], [0.85, 0.8], [0.12, 0.82]],
                "seamless_mode": "STITCH",
            },
        })
        self.assertEqual(op["parameters"]["operation"], "EXTRACT_SWATCH")
        self.assertEqual(op["parameters"]["seamless_mode"], "STITCH")

        # EXTRACT_SWATCH requires filepath or image_name
        with self.assertRaises(ValueError):
            validate_operation({"kind": "photo_peel_ops", "target": "scn:scene:abc", "parameters": {"operation": "EXTRACT_SWATCH"}})
        # DELETE_SWATCH requires swatch_name
        with self.assertRaises(ValueError):
            validate_operation({"kind": "photo_peel_ops", "target": "scn:scene:abc", "parameters": {"operation": "DELETE_SWATCH"}})
        # turn_degrees must be a 90-degree multiple
        with self.assertRaises(ValueError):
            validate_operation({"kind": "photo_peel_ops", "target": "scn:scene:abc", "parameters": {"operation": "PAINT_SURFACE", "turn_degrees": 45}})

        # Upgraded image_to_pbr backward compatibility + new quad/Stamp fields
        i2 = validate_operation({
            "kind": "image_to_pbr",
            "target": "doc:object:wall",
            "parameters": {
                "operation": "GENERATE",
                "filepath": "wall.jpg",
                "quad_corners": [[0.1, 0.1], [0.9, 0.15], [0.88, 0.85], [0.12, 0.88]],
                "seamless_mode": "STAMP",
            },
        })
        cfg = pspec.resolved_pbr_params(i2["parameters"])
        self.assertEqual(cfg["seamless_mode"], "STAMP")
        self.assertTrue(cfg["make_seamless"])

        # Discovery classification & catalog search
        self.assertEqual(asc.classify_domain("photo_peel_ops"), "Materials, Shaders & Compositor")
        hits = agent_catalog_ux.search_action_catalog(query="peel", scope="ACTION")
        self.assertIn("photo_peel_ops", [m["kind"] for m in hits["matches"]])
        feat_hits = agent_catalog_ux.search_action_catalog(query="peel", scope="FEATURE")
        self.assertIn("image_to_pbr", [m["id"] for m in feat_hits["matches"]])


@unittest.skipIf(np is None, "requires NumPy")
class TestPhotoPeelMathEngines(unittest.TestCase):
    def test_perspective_homography_and_zhang_he_aspect_recovery(self):
        # 4x4 distinct checkerboard pattern (bottom-up)
        sz = 128
        yy, xx = np.meshgrid(np.linspace(0.0, 1.0, sz, endpoint=False), np.linspace(0.0, 1.0, sz, endpoint=False), indexing="ij")
        chk = (((np.floor(xx * 4.0) + np.floor(yy * 4.0)) % 2) > 0.5).astype(np.float32)
        pat = np.ones((sz, sz, 4), dtype=np.float32)
        pat[..., 0] = 0.20 + 0.65 * chk
        pat[..., 1] = 0.25 + 0.55 * (1.0 - chk)
        pat[..., 2] = 0.30 + 0.40 * xx

        for true_aspect in (1.0, 1.5):
            photo, corners = _synth_pinhole_warped_photo(pat, width=384, height=384, aspect_3d=true_aspect)
            # Scramble corner order to verify canonical TL/TR/BR/BL ordering
            scrambled = [corners[2].tolist(), corners[0].tolist(), corners[3].tolist(), corners[1].tolist()]
            est = geom.estimate_perspective_aspect(scrambled, 384, 384)
            self.assertAlmostEqual(est, true_aspect, delta=0.10, msg=f"Zhang-He aspect failed for {true_aspect}: got {est}")

            warped, meta = geom.warp_perspective_quad(photo, scrambled, resolution=128, aspect_mode="SQUARE", bottom_up=True)
            self.assertTrue(meta["projective"])
            self.assertEqual(warped.shape, (128, 128, 4))
            # Interior correlation against original unwarped pattern must be high
            corr = float(np.corrcoef(warped[8:-8, 8:-8, 0].ravel(), pat[8:-8, 8:-8, 0].ravel())[0, 1])
            self.assertGreater(corr, 0.90, f"Rectified pattern correlation too low: {corr}")

        # Curved-edge Coons arch unwarp straightens a parabolic bow
        h, w = 128, 128
        yy2, xx2 = np.meshgrid(np.linspace(0.0, 1.0, h), np.linspace(0.0, 1.0, w), indexing="ij")
        # Horizontal stripes curved upward by 0.12*sin(pi*x) near top (v_top=0 -> bottom-up y=1)
        v_top = 1.0 - yy2
        arch_v = v_top + (1.0 - v_top) * (0.10 * np.sin(math.pi * xx2))
        striped = np.ones((h, w, 4), dtype=np.float32)
        striped[..., :3] = (0.5 + 0.45 * np.sin(2.0 * math.pi * 6.0 * arch_v))[..., None]
        straight, meta_b = geom.warp_perspective_quad(
            striped, [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
            edge_bends={"top": [[0.5, 0.0, -0.10]]},
            resolution=128, aspect_mode="SQUARE", bottom_up=True,
        )
        self.assertTrue(meta_b["has_edge_bends"])
        # Horizontal variance along top stripe rows drops sharply after curved-edge unwarping
        raw_row_std = float(np.mean(np.std(striped[-24:-8, 16:-16, 0], axis=1)))
        fix_row_std = float(np.mean(np.std(straight[-24:-8, 16:-16, 0], axis=1)))
        self.assertLess(fix_row_std, raw_row_std * 0.55)

    def test_seamless_stitch_period_align_and_organic_stamp(self):
        sz = 128
        yy, xx = np.meshgrid(np.linspace(0.0, 1.0, sz, endpoint=False, dtype=np.float32),
                             np.linspace(0.0, 1.0, sz, endpoint=False, dtype=np.float32), indexing="ij")
        # 3.45 repeating brick periods + exposure drift across edges
        brick = np.zeros((sz, sz, 3), dtype=np.float32)
        pat = 0.5 + 0.3 * np.cos(2.0 * math.pi * 3.45 * xx) * np.cos(2.0 * math.pi * 3.45 * yy)
        drift = 0.25 * xx + 0.18 * yy
        brick[..., 0] = np.clip(0.35 + 0.35 * pat + drift, 0.05, 0.95)
        brick[..., 1] = np.clip(0.20 + 0.25 * pat + 0.6 * drift, 0.05, 0.95)
        brick[..., 2] = np.clip(0.15 + 0.20 * pat + 0.4 * drift, 0.05, 0.95)

        raw_err = float(max(np.mean(np.abs(brick[:, 0] - brick[:, -1])), np.mean(np.abs(brick[0, :] - brick[-1, :]))))
        stitched, _, smeta = seam_mod.stitch_seamless_linear(brick, align_pattern=True, match_sides=True)
        st_err = float(max(np.mean(np.abs(stitched[:, 0] - stitched[:, -1])), np.mean(np.abs(stitched[0, :] - stitched[-1, :]))))
        self.assertLess(st_err, raw_err * 0.35)
        self.assertTrue(smeta["pattern_aligned"])

        # Organic grass texture -> Stamp mode (deterministic with seed)
        rng = np.random.default_rng(42)
        grass = np.clip(0.25 + 0.30 * xx[..., None] + rng.normal(0.0, 0.07, (sz, sz, 3)), 0.05, 0.95).astype(np.float32)
        g_raw = float(max(np.mean(np.abs(grass[:, 0] - grass[:, -1])), np.mean(np.abs(grass[0, :] - grass[-1, :]))))
        stamped1, _, st_meta = seam_mod.stamp_seamless_linear(grass, seed=11)
        stamped2, _, _ = seam_mod.stamp_seamless_linear(grass, seed=11)
        np.testing.assert_allclose(stamped1, stamped2, atol=1e-6)
        self.assertGreater(st_meta["stamps_placed"], 8)
        g_err = float(max(np.mean(np.abs(stamped1[:, 0] - stamped1[:, -1])), np.mean(np.abs(stamped1[0, :] - stamped1[-1, :]))))
        self.assertLess(g_err, g_raw * 0.40)

        # All 4 edge bends at t=0.2 (non-symmetric -> catches bottom/left mirror bugs) + monotone PCHIP (no overshoot)
        square = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
        for ename, u_pt, v_pt, dx, dy in (
            ("top", 0.2, 0.0, 0.0, -0.10),
            ("right", 1.0, 0.2, 0.10, 0.0),
            ("bottom", 0.2, 1.0, 0.0, 0.10),
            ("left", 0.0, 0.2, -0.10, 0.0),
        ):
            sx_b, sy_b = geom.map_uv_to_photo(
                np.array([u_pt], dtype=np.float32), np.array([v_pt], dtype=np.float32),
                square, edge_bends={ename: [[0.2, dx, dy]]}, preserve_rotation=True,
            )
            self.assertAlmostEqual(float(sx_b[0]), u_pt + dx, places=3, msg=f"Edge bend {ename} X mismatch")
            self.assertAlmostEqual(float(sy_b[0]), v_pt + dy, places=3, msg=f"Edge bend {ename} Y mismatch")
        # Dual equal bends on arch must NOT overshoot 0.20 (monotone PCHIP)
        lut = geom.build_edge_bend_lut([[0.33, 0.0, 0.20], [0.67, 0.0, 0.20]])
        self.assertLessEqual(float(np.max(lut[:, 1])), 0.2005)
        # Preserve CW rotated corner order when requested
        rot_cw = [[1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
        kept = geom.order_quad_corners(rot_cw, preserve_rotation=True)
        np.testing.assert_allclose(kept[0], [1.0, 0.0], atol=1e-6)

        # Full Image-to-PBR integration with quad + Stamp
        rgba = np.ones((sz, sz, 4), dtype=np.float32)
        rgba[..., :3] = grass
        out = pmath.generate_pbr_maps(rgba, {
            "resolution": 96,
            "quad_corners": [[0.08, 0.10], [0.92, 0.08], [0.90, 0.90], [0.10, 0.92]],
            "seamless_mode": "STAMP",
        })
        self.assertTrue(out["diagnostics"]["perspective_rectified"])
        self.assertEqual(out["diagnostics"]["seamless_mode"], "STAMP")

        # Exact pattern-period alignment (already periodic T=40 -> skip crop; mis-phased T=48 -> exact 144)
        x160 = np.arange(160, dtype=np.float32)
        p40 = np.tile((0.5 + 0.35 * np.sin(2.0 * np.pi * x160 / 40.0))[None, :, None], (64, 1, 3))
        c40, _, i40 = seam_mod.find_pattern_period_crop(p40, axis=1)
        self.assertFalse(i40)
        self.assertEqual(c40, 160)
        p48 = np.tile((0.5 + 0.35 * np.sin(2.0 * np.pi * x160 / 48.0))[None, :, None], (64, 1, 3))
        c48, _, i48 = seam_mod.find_pattern_period_crop(p48, axis=1)
        self.assertTrue(i48)
        self.assertEqual(c48, 144)

        # 4-channel RGBA match_sides_linear must not crash & must preserve alpha
        rgba4 = np.ones((64, 64, 4), dtype=np.float32) * 0.5
        rgba4[..., 3] = 0.72
        m4, _ = seam_mod.match_sides_linear(rgba4)
        self.assertEqual(m4.shape, (64, 64, 4))
        np.testing.assert_allclose(m4[..., 3], 0.72, atol=1e-5)

        # Worst-case Stamp coverage (density=0.0, scatter=1.0, ragged=1.0) leaves zero raw seam jumps
        ramp = np.tile(np.linspace(0.05, 0.95, 256, dtype=np.float32)[None, :, None], (256, 1, 3))
        st_worst, _, _ = seam_mod.stamp_seamless_linear(ramp, density=0.0, scatter=1.0, ragged_edge=1.0, match_sides=False, seed=3)
        self.assertEqual(int(np.sum(np.max(np.abs(st_worst[:, 127] - st_worst[:, 128]), axis=-1) > 0.25)), 0)

    def test_surface_segmentation_and_upright_uv_projection(self):
        # Two disconnected cubes (a house block + a separate ground plate) with split-edge vertices
        verts = np.array([
            # Cube 1: [0..2, 0..2, 0..2]
            [0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0],
            [0, 0, 2], [2, 0, 2], [2, 2, 2], [0, 2, 2],
            # Ground plate (disconnected part 2): [-1..3, -1..3, -0.1]
            [-1, -1, -0.1], [3, -1, -0.1], [3, 3, -0.1], [-1, 3, -0.1],
        ], dtype=np.float64)
        faces = [
            [0, 3, 2, 1], [4, 5, 6, 7],  # bottom, top
            [0, 1, 5, 4], [2, 3, 7, 6],  # front (-Y), back (+Y)
            [1, 2, 6, 5], [3, 0, 4, 7],  # right (+X), left (-X)
            [8, 9, 10, 11],              # ground plate
        ]
        seg = surf_mod.segment_mesh_surfaces(verts, faces, crease_degrees=25.0)
        self.assertEqual(len(seg["parts"]), 2)
        self.assertEqual(len(seg["surfaces"]), 7)
        self.assertTrue(all(s["is_flat"] for s in seg["surfaces"]))

        # Upright wall projection on front wall face 2 ([0,1,5,4]): top vertices (z=2) must have higher V than bottom (z=0)
        uvs, eff = surf_mod.project_surface_uvs(verts, faces, [2], mode="FILL", is_flat=True, repeats=1.0, turn_degrees=0)
        self.assertEqual(eff, "FILL")
        v_bot, v_top = uvs[2][0][1], uvs[2][3][1]
        self.assertGreater(v_top, v_bot + 0.5)

        # 90-degree turn rotates UV coordinates around (0.5, 0.5)
        uvs90, _ = surf_mod.project_surface_uvs(verts, faces, [2], mode="FILL", is_flat=True, repeats=1.0, turn_degrees=90)
        self.assertAlmostEqual(uvs90[2][0][0], 0.5 - (uvs[2][0][1] - 0.5), places=5)

        # WHOLE_PART + FILL on closed cube (faces 0..5) must produce non-degenerate full UV area on every wall!
        cube_uvs, _ = surf_mod.project_surface_uvs(verts, faces, list(range(6)), mode="FILL", is_flat=False)
        for fi in range(6):
            us = [p[0] for p in cube_uvs[fi]]
            vs = [p[1] for p in cube_uvs[fi]]
            self.assertGreater(max(us) - min(us), 0.5, f"Face {fi} collapsed in U")
            self.assertGreater(max(vs) - min(vs), 0.5, f"Face {fi} collapsed in V")

        # REPEAT + 90-degree turn with 2:1 texture aspect preserves physical aspect (no asp^2 distortion!)
        r0, _ = surf_mod.project_surface_uvs(verts, faces, [2], mode="REPEAT", is_flat=True, texture_aspect=2.0, repeats=1.0, turn_degrees=0, world_scale=1.0)
        r90, _ = surf_mod.project_surface_uvs(verts, faces, [2], mode="REPEAT", is_flat=True, texture_aspect=2.0, repeats=1.0, turn_degrees=90, world_scale=1.0)
        du0 = max(p[0] for p in r0[2]) - min(p[0] for p in r0[2])
        dv0 = max(p[1] for p in r0[2]) - min(p[1] for p in r0[2])
        du90 = max(p[0] for p in r90[2]) - min(p[0] for p in r90[2])
        dv90 = max(p[1] for p in r90[2]) - min(p[1] for p in r90[2])
        self.assertAlmostEqual(du0, 1.0, places=4)
        self.assertAlmostEqual(dv0, 2.0, places=4)
        self.assertAlmostEqual(du90, 1.0, places=4)
        self.assertAlmostEqual(dv90, 2.0, places=4)

    def test_maxrects_atlas_packing_padding_and_normal_rotation(self):
        items = [
            {"id": "brick", "w": 256, "h": 128},
            {"id": "roof", "w": 128, "h": 256},
            {"id": "grass", "w": 192, "h": 192},
            {"id": "win", "w": 128, "h": 96},
        ]
        plan = atlas_mod.pack_maxrects_bssf(items, max_size=1024, power_of_two=True, padding=8, allow_rotate=True)
        self.assertGreater(plan["width"], 0)
        self.assertEqual(len(plan["placements"]), 4)
        # Verify zero pairwise overlap (with padding respected!)
        pls = plan["placements"]
        for i in range(len(pls)):
            a = pls[i]
            self.assertGreaterEqual(a["x"], 8)
            self.assertLessEqual(a["x"] + a["w"], plan["width"] - 8)
            for j in range(i + 1, len(pls)):
                b = pls[j]
                sep = (
                    a["x"] + a["w"] + 16 <= b["x"]
                    or b["x"] + b["w"] + 16 <= a["x"]
                    or a["y"] + a["h"] + 16 <= b["y"]
                    or b["y"] + b["h"] + 16 <= a["y"]
                )
                self.assertTrue(sep, f"Insufficient 2*pad interior gutter between tiles: {a} vs {b}")

        # Verify 90-degree tangent-space normal vector rotation for BOTH OpenGL (+Y) & DirectX (-Y)
        n_src = np.zeros((16, 32, 3), dtype=np.float32)
        n_src[..., 0] = 0.5 + 0.5 * 0.6  # nx = +0.6
        n_src[..., 1] = 0.5              # ny = 0.0
        n_src[..., 2] = 0.5 + 0.5 * 0.8  # nz = +0.8
        n_gl = atlas_mod.rotate_normal_map_cw90(n_src, normal_format="OPENGL", bottom_up=True)
        self.assertEqual(n_gl.shape, (32, 16, 3))
        self.assertAlmostEqual(float(n_gl[4, 4, 0]), 0.5, places=4)         # nx' = +ny = 0
        self.assertAlmostEqual(float(n_gl[4, 4, 1]), 0.5 - 0.3, places=4)   # ny' = -nx = -0.6
        n_dx = atlas_mod.rotate_normal_map_cw90(n_src, normal_format="DIRECTX", bottom_up=True)
        self.assertAlmostEqual(float(n_dx[4, 4, 0]), 0.5, places=4)
        self.assertAlmostEqual(float(n_dx[4, 4, 1]), 0.5 + 0.3, places=4)   # DirectX flips green sign

        # Verify composited atlas extrudes tile edge pixels into padding band
        sw_maps = {
            it["id"]: {
                "BASE_COLOR": np.full((it["h"], it["w"], 4), (0.8, 0.2, 0.1, 1.0), dtype=np.float32),
                "NORMAL": np.full((it["h"], it["w"], 3), (0.5, 0.5, 1.0), dtype=np.float32),
                "ROUGHNESS": np.full((it["h"], it["w"]), 0.6, dtype=np.float32),
                "AO": np.full((it["h"], it["w"]), 0.9, dtype=np.float32),
                "HEIGHT": np.full((it["h"], it["w"]), 0.5, dtype=np.float32),
            }
            for it in items
        }
        comp = atlas_mod.composite_pbr_atlas(plan, sw_maps, normal_format="OPENGL", bottom_up=True)
        p0 = pls[0]
        # Pixel immediately left of tile (inside padding band) must match extruded red color, not grey background!
        self.assertAlmostEqual(float(comp["BASE_COLOR"][p0["y"], p0["x"] - 2, 0]), 0.8, places=3)

        # Adjacent-tile gutter isolation: red Tile A right bleed & blue Tile B left bleed never clobber each other!
        p2 = atlas_mod.pack_maxrects_bssf([{"id": "A", "w": 128, "h": 128}, {"id": "B", "w": 128, "h": 128}], max_size=512, padding=8)
        red = np.full((128, 128, 4), (1.0, 0.0, 0.0, 1.0), dtype=np.float32)
        blue = np.full((128, 128, 4), (0.0, 0.0, 1.0, 1.0), dtype=np.float32)
        c2 = atlas_mod.composite_pbr_atlas(p2, {"A": {"BASE_COLOR": red}, "B": {"BASE_COLOR": blue}}, normal_format="OPENGL")
        pA = next(p for p in p2["placements"] if p["id"] == "A")
        pB = next(p for p in p2["placements"] if p["id"] == "B")
        self.assertIn("y_top", pA)
        if pA["x"] < pB["x"]:
            self.assertGreater(float(c2["BASE_COLOR"][pA["y"] + 10, pA["x"] + pA["w"] + 7, 0]), 0.99)
            self.assertGreater(float(c2["BASE_COLOR"][pB["y"] + 10, pB["x"] - 8, 2]), 0.99)

        # DirectX -> OpenGL normal conversion flips green channel
        dx_n = np.full((8, 8, 3), (0.5, 0.25, 1.0), dtype=np.float32)
        gl_n = atlas_mod.convert_normal_format(dx_n, "DIRECTX", "OPENGL")
        self.assertAlmostEqual(float(gl_n[0, 0, 1]), 0.75, places=4)


class TestAiEnhancePromptAndCardTabs(unittest.TestCase):
    def test_ai_clean_prompts_user_when_no_image_gen_enabled(self):
        st = ai_enhance.inspect_image_gen_status(entries=[])
        self.assertFalse(st["ready"])
        self.assertTrue(st["requires_image_gen"])
        self.assertTrue(st["local_fallback_available"])
        self.assertIn("AI Providers", st["prompt_message"])

        plan_missing = ai_enhance.prepare_ai_clean_plan("brick", entries=[])
        self.assertFalse(plan_missing["ok"])
        self.assertEqual(plan_missing["code"], "NOT_CONFIGURED")
        self.assertTrue(plan_missing["requires_image_gen"])

        # Real Media Studio model_options entries OMIT "kind" — discovery must still detect them!
        mock_entries = [{"ready": True, "connection": "gem1", "id": "nano-banana", "name": "Nano Banana", "account": "Studio Gemini", "price_usd": 0.04}]
        plan_confirm = ai_enhance.prepare_ai_clean_plan("brick", confirm_billing=False, entries=mock_entries)
        self.assertTrue(plan_confirm["ok"])
        self.assertEqual(plan_confirm["status"], "NEEDS_CONFIRMATION")
        self.assertEqual(plan_confirm["model"], "Nano Banana")

        # Explicit connection_id mismatch MUST refuse (never silently fall back to another paid account!)
        plan_bad = ai_enhance.prepare_ai_clean_plan("brick", connection_id="other_acct", confirm_billing=True, entries=mock_entries)
        self.assertFalse(plan_bad["ok"])
        self.assertEqual(plan_bad["code"], "VALIDATION")

        plan_go = ai_enhance.prepare_ai_clean_plan("brick", confirm_billing=True, entries=mock_entries)
        self.assertTrue(plan_go["ok"])
        self.assertEqual(plan_go["status"], "APPROVED")

        # Feature discovery: "pbr atlas" ranks image_to_pbr #1
        from angelo_agent import agent_discovery_guides
        feat_hits = agent_discovery_guides.search_feature_catalog("pbr atlas")
        matches = feat_hits.get("matches") or []
        self.assertTrue(matches and matches[0]["id"] == "image_to_pbr")

        # Schema rejections: missing BUILD_ATLAS destination, missing PAINT_SURFACE selector, degenerate quad
        for bad_params in (
            {"operation": "BUILD_ATLAS"},
            {"operation": "PAINT_SURFACE", "target_object": "House"},
            {"operation": "EXTRACT_SWATCH", "filepath": "a.png", "quad_corners": [[0.2, 0.2], [0.2, 0.2], [0.5, 0.5], [0.5, 0.5]]},
        ):
            with self.assertRaises(ValueError):
                validate_operation({"kind": "photo_peel_ops", "target": "scn:scene:abc", "parameters": bad_params})

    def test_card_peel_paint_atlas_tabs_and_ai_provider_prompt(self):
        calls = []
        snap = card_mod.Snapshot(
            object_name="House",
            peel_swatches=(("brick", "512×512 · STITCH"), ("grass", "512×512 · STAMP")),
            active_swatch="brick",
            ai_image_gen_ready=False,
            ai_image_gen_label="No image gen",
            default_output_dir="/tmp/Exports/PBR",
        )

        class _Src:
            def snapshot(self):
                return snap

            def apply(self, action, _host, params=None):
                calls.append((action, dict(params or {})))
                return (True, "success", "OK", "")

        class _View:
            _font = _mono = 0
            def measure(self, t, s, f=None): return len(t) * s * 0.5
            def wrap(self, v, w, s, f): return [(v, None)]

        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": calls.append(("close", how)))
        card = card_mod.ImageToPbrCard(_Src(), initial_filepath="/tmp/wall.jpg", target_tab="peel")
        self.assertEqual(card.active_tab, "PEEL")
        card.layout(_View(), 1280, 775, 1.0, kit.UiState())
        card.set_peel_quad([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]], edge_bends={"top": [[0.5, 0.0, -0.05]]})
        card.act("open_ai_providers", None, host)
        self.assertEqual(calls[-1][0], "open_ai_providers")
        card.act("extract_swatch", None, host)
        self.assertEqual(calls[-1][0], "extract_swatch")
        self.assertEqual(calls[-1][1]["quad_corners"][0], [0.1, 0.1])

        for tab in ("PEEL", "PAINT", "ATLAS", "PBR"):
            card.act("tab_select", tab, host)
            self.assertEqual(card.active_tab, tab)
            built_b = card.layout(_View(), 1280, 775, 1.0, kit.UiState())
            self.assertLessEqual(built_b.card[3], 720.0, f"Tab {tab} overflowed 720px viewport ({built_b.card[3]:.1f}px)")

        # Regression: Solid shading notice on PBR tab must NOT crash with 3-tuple unpack error!
        solid_snap = card_mod.Snapshot(
            object_name="House", has_recipe=True, is_solid_shading=True,
            peel_swatches=(("brick", "512×512 · STITCH"),), active_swatch="brick",
            ai_image_gen_ready=True, ai_image_gen_label="Ready with Nano Banana (~$0.04)",
        )

        class _SolidSrc:
            def snapshot(self): return solid_snap
            def apply(self, action, _host, params=None):
                calls.append((action, dict(params or {})))
                if action == "ai_clean_swatch":
                    return (True, "info", "", "", {"pending_plan": {"swatch_name": "brick", "message": "Confirm ~$0.04?", "_binding_scope": "dig1"}})
                return (True, "success", "OK", "")

        c2 = card_mod.ImageToPbrCard(_SolidSrc(), initial_filepath="/tmp/wall.jpg", target_tab="PBR")
        c2.layout(_View(), 1280, 775, 1.0, kit.UiState())
        # Two-step AI Clean confirmation flow on Peel tab
        c2.act("tab_select", "PEEL", host)
        c2.act("ai_clean_swatch", None, host)
        self.assertIsNotNone(c2.ai_clean_pending)
        c2.layout(_View(), 1280, 775, 1.0, kit.UiState())
        c2.act("ai_clean_confirm", None, host)
        self.assertIsNone(c2.ai_clean_pending)
        self.assertEqual(calls[-1][0], "ai_clean_confirm")
        self.assertTrue(calls[-1][1]["confirm_billing"])
        self.assertEqual(calls[-1][1]["_binding_scope"], "dig1")


if __name__ == "__main__":
    unittest.main()
