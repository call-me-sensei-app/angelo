# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host test suite for Angelo v3.3.0 Image to PBR Studio (math, archetypes, perf, card & hygiene)."""

import suite_isolation  # noqa: F401

import ast
import struct
import subprocess
import sys
import time
import tracemalloc
import unittest
from pathlib import Path
from types import SimpleNamespace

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
    card_kit as kit,
    image_to_pbr_card as card_mod,
    image_to_pbr_spec as pspec,
)
if np is not None:
    from angelo_agent import (  # noqa: E402
        image_to_pbr_filters as pfilt,
        image_to_pbr_math as pmath,
    )
from angelo_agent.action_catalog import validate_operation  # noqa: E402


def build_glazed_tile_photo(size=256, grid=6):
    """Synthesize a realistic glazed dark-teal ceramic tile wall photo with bright off-white grout,
    directional top-left studio lighting gradient, a baked specular glare spot, and a cast shadow band.

    Returns ``(rgba_srgb, tile_mask, grout_mask, glare_mask, shadow_mask)``.
    """
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, size, endpoint=False, dtype=np.float32),
                         np.linspace(0.0, 1.0, size, endpoint=False, dtype=np.float32), indexing="ij")
    u = (xx * grid) % 1.0
    v = (yy * grid) % 1.0
    grout_w = 0.085
    grout = (u < grout_w) | (u > 1.0 - grout_w) | (v < grout_w) | (v > 1.0 - grout_w)
    tile = ~grout

    rng = np.random.default_rng(7)
    tx = np.floor(xx * grid).astype(np.int32)
    ty = np.floor(yy * grid).astype(np.int32)
    tile_var = 0.85 + 0.30 * rng.random((grid, grid)).astype(np.float32)[ty, tx]
    ripple = 0.015 * np.sin(xx * 28.0 + yy * 19.0)
    base_lin = np.zeros((size, size, 3), dtype=np.float32)
    base_lin[..., 0] = np.where(tile, 0.025 * tile_var, 0.56)
    base_lin[..., 1] = np.where(tile, 0.140 * tile_var + ripple, 0.54)
    base_lin[..., 2] = np.where(tile, 0.135 * tile_var + ripple, 0.49)
    grain = rng.normal(0.0, 0.06, size=(size, size)).astype(np.float32)
    base_lin[grout] = np.clip(base_lin[grout] + grain[grout, None], 0.05, 0.95)

    illum = (1.38 - 0.72 * xx - 0.45 * (1.0 - yy)).astype(np.float32)
    shadow_region = (xx > 0.58) & (yy < 0.42) & tile
    shadow_mul = np.where(shadow_region, 0.48, 1.0).astype(np.float32)
    lit_lin = base_lin * (illum * shadow_mul)[..., None]

    r2 = (xx - 0.25) ** 2 + (yy - 0.75) ** 2
    glare = np.exp(-r2 / (2.0 * 0.045 ** 2)).astype(np.float32) * tile.astype(np.float32)
    glare_mask = glare > 0.45
    lit_lin = np.clip(lit_lin + 0.72 * glare[..., None], 0.0, 1.0)

    rgba = np.ones((size, size, 4), dtype=np.float32)
    rgba[..., :3] = pfilt.linear_to_srgb(lit_lin)
    return rgba, tile, grout, glare_mask, shadow_region


class TestHygieneAndContracts(unittest.TestCase):
    def test_pure_modules_have_no_numpy_or_blender(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.image_to_pbr_spec\n"
            "import angelo_agent.image_to_pbr_card\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_line_limits_and_no_star_imports(self):
        files = sorted(ADDON.glob("image_to_pbr_*.py"))
        self.assertGreaterEqual(len(files), 9)
        for path in files:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{path.name} has {len(lines)} lines (>500)")
            header = "\n".join(lines[:4])
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", header)
            self.assertTrue(
                "SPDX-License-Identifier: GPL-2.0-or-later" in header or "SPDX-License-Identifier: MPL-2.0" in header,
                f"unexpected SPDX license in {path.name}",
            )
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")

    def test_schema_validation_and_symmetric_roughness_base(self):
        op = validate_operation({
            "kind": "image_to_pbr",
            "target": "doc:object:wall",
            "parameters": {"operation": "GENERATE", "filepath": "tiles.png", "surface_type": "CERAMIC_TILE"},
        })
        self.assertEqual(op["parameters"]["resolution"], 1024)
        self.assertEqual(op["parameters"]["displacement_mode"], "DISPLACEMENT")
        self.assertEqual(op["parameters"]["normal_format"], "OPENGL")

        with self.assertRaises(ValueError):
            validate_operation({"kind": "image_to_pbr", "target": "doc:object:wall", "parameters": {"operation": "GENERATE"}})
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "image_to_pbr", "target": "doc:object:wall",
                "parameters": {"operation": "GENERATE", "filepath": "a.png", "resolution": 12},
            })
        rt = validate_operation({
            "kind": "image_to_pbr", "target": "doc:object:wall",
            "parameters": {"operation": "RETUNE", "normal_strength": 2.0},
        })
        self.assertEqual(rt["parameters"]["normal_strength"], 2.0)

        # Symmetric roughness_base midpoint clamping (Audit #1 P2-1) & ao_in_albedo=0 in DISPLACEMENT
        cfg_disp = pspec.resolved_pbr_params({"surface_type": "CERAMIC_TILE", "roughness_base": 0.10, "displacement_mode": "DISPLACEMENT"})
        self.assertAlmostEqual(0.5 * (cfg_disp["roughness_min"] + cfg_disp["roughness_max"]), 0.10, places=3)
        self.assertEqual(cfg_disp["ao_in_albedo"], 0.0)
        cfg_bump = pspec.resolved_pbr_params({"surface_type": "CERAMIC_TILE", "displacement_mode": "BUMP_ONLY"})
        self.assertGreater(cfg_bump["ao_in_albedo"], 0.0)


@unittest.skipIf(np is None, "requires NumPy")
class TestImageToPbrMath(unittest.TestCase):
    def test_glazed_ceramic_tiles_delight_grout_height_roughness_normal_ao(self):
        rgba, tile, grout, glare_mask, shadow_mask = build_glazed_tile_photo(size=256, grid=6)
        out = pmath.generate_pbr_maps(rgba, {"surface_type": "AUTO", "resolution": 256, "normal_format": "OPENGL"})
        diag = out["diagnostics"]
        self.assertEqual(diag["detected_surface"], "CERAMIC_TILE")
        self.assertTrue(diag["bright_grout_detected"], f"Expected bright grout polarity: {diag}")

        raw_lin = pfilt.srgb_to_linear(rgba[..., :3])
        alb_lin = pfilt.srgb_to_linear(out["base_color"][..., :3])
        raw_luma, alb_luma = pfilt.luminance(raw_lin), pfilt.luminance(alb_lin)

        left_t = tile & (np.arange(256)[None, :] < 96) & (~glare_mask) & (~shadow_mask)
        right_t = tile & (np.arange(256)[None, :] > 160) & (~glare_mask) & (~shadow_mask)
        raw_grad_gap = abs(float(raw_luma[left_t].mean() - raw_luma[right_t].mean()))
        alb_grad_gap = abs(float(alb_luma[left_t].mean() - alb_luma[right_t].mean()))
        self.assertLess(alb_grad_gap, raw_grad_gap * 0.55)

        self.assertLess(float(alb_luma[glare_mask].mean()), float(raw_luma[glare_mask].mean()) * 0.72)

        raw_sh_ratio = float(raw_luma[shadow_mask].mean()) / max(1e-4, float(raw_luma[right_t].mean()))
        alb_sh_ratio = float(alb_luma[shadow_mask].mean()) / max(1e-4, float(alb_luma[right_t].mean()))
        self.assertGreater(alb_sh_ratio, raw_sh_ratio + 0.12)

        h = out["height"]
        self.assertGreater(float(h[tile].mean()), float(h[grout].mean()) + 0.25)

        r = out["roughness"]
        self.assertLess(float(r[tile].mean()), float(r[grout].mean()) - 0.20)

        nrm = out["normal"]
        vec = nrm * 2.0 - 1.0
        self.assertTrue(np.allclose(np.linalg.norm(vec, axis=-1), 1.0, atol=0.02))
        self.assertGreater(float(vec[..., 2].min()), 0.05)
        self.assertGreater(float(np.std(vec[..., 0])), 0.04)

        ao = out["ao"]
        self.assertLess(float(ao[grout].mean()), float(ao[tile].mean()) - 0.08)

    def test_seven_surface_archetypes_classification_and_physics(self):
        n = 256
        yy, xx = np.mgrid[0:n, 0:n].astype(np.float32) / float(n)
        rng = np.random.default_rng(42)

        # 1. White subway tile + dark charcoal grout
        row = np.floor(yy * 6.0)
        dgrout = (((xx * 3.0 + 0.5 * (row % 2.0)) % 1.0) < 0.045) | (((xx * 3.0 + 0.5 * (row % 2.0)) % 1.0) > 0.955) | ((yy * 6.0) % 1.0 < 0.06) | ((yy * 6.0) % 1.0 > 0.94)
        wtile = np.ones((n, n, 4), dtype=np.float32)
        wtile[..., :3] = np.where(dgrout[..., None], 0.16, 0.88)
        r_wt = pmath.generate_pbr_maps(wtile, {"resolution": 0, "surface_type": "AUTO"})
        self.assertEqual(r_wt["diagnostics"]["detected_surface"], "CERAMIC_TILE")
        self.assertFalse(r_wt["diagnostics"]["bright_grout_detected"])

        # 2. Red brick + sandy mortar
        row3 = np.floor(yy * 8.0)
        mortar = (((xx * 4.0 + 0.5 * (row3 % 2.0)) % 1.0) < 0.05) | (((xx * 4.0 + 0.5 * (row3 % 2.0)) % 1.0) > 0.95) | ((yy * 8.0) % 1.0 < 0.08) | ((yy * 8.0) % 1.0 > 0.92)
        n3 = rng.normal(0.0, 0.05, (n, n)).astype(np.float32)
        brick = np.ones((n, n, 4), dtype=np.float32)
        brick[..., 0] = np.where(mortar, 0.68, 0.54) + n3
        brick[..., 1] = np.where(mortar, 0.65, 0.22) + n3 * 0.7
        brick[..., 2] = np.where(mortar, 0.60, 0.16) + n3 * 0.5
        r_br = pmath.generate_pbr_maps(np.clip(brick, 0.0, 1.0), {"resolution": 0, "surface_type": "AUTO"})
        self.assertEqual(r_br["diagnostics"]["detected_surface"], "BRICK_STONE")
        self.assertTrue(r_br["diagnostics"]["bright_grout_detected"])

        # 3. Wood planks
        grain = 0.5 + 0.5 * np.sin((yy * 42.0 + 0.6 * np.sin(xx * 9.0)) * np.pi)
        seam = (yy * 5.0) % 1.0 < 0.025
        wood = np.ones((n, n, 4), dtype=np.float32)
        wood[..., 0] = np.where(seam, 0.12, 0.45 + 0.14 * grain)
        wood[..., 1] = np.where(seam, 0.08, 0.28 + 0.10 * grain)
        wood[..., 2] = np.where(seam, 0.05, 0.14 + 0.06 * grain)
        self.assertEqual(pmath.generate_pbr_maps(np.clip(wood, 0.0, 1.0), {"resolution": 0, "surface_type": "AUTO"})["diagnostics"]["detected_surface"], "WOOD")

        # 4. Woven fabric
        weave = (0.5 + 0.5 * np.sin(xx * n * 0.45) * np.sin(yy * n * 0.45)).astype(np.float32)
        fab = np.ones((n, n, 4), dtype=np.float32)
        fab[..., 0], fab[..., 1], fab[..., 2] = 0.16 + 0.10 * weave, 0.24 + 0.14 * weave, 0.44 + 0.20 * weave
        self.assertEqual(pmath.generate_pbr_maps(np.clip(fab, 0.0, 1.0), {"resolution": 0, "surface_type": "AUTO"})["diagnostics"]["detected_surface"], "FABRIC")

        # 5. Concrete plaster
        conc = np.ones((n, n, 4), dtype=np.float32)
        pits = rng.normal(0.0, 0.035, (n, n)).astype(np.float32)
        for c, v in enumerate((0.56, 0.55, 0.53)):
            conc[..., c] = v + pits + 0.06 * np.sin(xx * 6.0) * np.cos(yy * 5.0)
        self.assertEqual(pmath.generate_pbr_maps(np.clip(conc, 0.0, 1.0), {"resolution": 0, "surface_type": "AUTO"})["diagnostics"]["detected_surface"], "CONCRETE_PLASTER")

        # 6. Brushed steel with rust patch -> METAL with bimodal metallic separation
        rust = ((xx - 0.3) ** 2 + (yy - 0.7) ** 2) < 0.03
        brush = 0.04 * np.sin(yy * n * 0.8)
        metal = np.ones((n, n, 4), dtype=np.float32)
        metal[..., 0] = np.where(rust, 0.48, 0.74 + brush)
        metal[..., 1] = np.where(rust, 0.18, 0.76 + brush)
        metal[..., 2] = np.where(rust, 0.08, 0.79 + brush)
        r_m = pmath.generate_pbr_maps(np.clip(metal, 0.0, 1.0), {"resolution": 0, "surface_type": "AUTO"})
        self.assertEqual(r_m["diagnostics"]["detected_surface"], "METAL")
        self.assertIsNotNone(r_m["metallic"])
        self.assertGreater(float(r_m["metallic"][~rust].mean()), float(r_m["metallic"][rust].mean()) + 0.35)

    def test_resolution_invariance_and_orientation_conventions(self):
        tilts = []
        for sz in (256, 512, 1024):
            rgba, *_ = build_glazed_tile_photo(size=sz, grid=6)
            out = pmath.generate_pbr_maps(rgba, {"resolution": 0, "surface_type": "AUTO"})
            self.assertEqual(out["diagnostics"]["detected_surface"], "CERAMIC_TILE")
            self.assertTrue(out["diagnostics"]["bright_grout_detected"])
            tilts.append(float(np.mean(np.hypot(out["normal"][..., 0] - 0.5, out["normal"][..., 1] - 0.5))))
        self.assertLess(max(tilts) / max(1e-5, min(tilts)), 1.20, f"Normal slopes drifted across 256..1024: {tilts}")

        rgba128, *_ = build_glazed_tile_photo(size=128, grid=4)
        gl = pmath.generate_pbr_maps(rgba128, {"surface_type": "CERAMIC_TILE", "resolution": 128, "normal_format": "OPENGL"}, bottom_up=True)
        dx = pmath.generate_pbr_maps(rgba128, {"surface_type": "CERAMIC_TILE", "resolution": 128, "normal_format": "DIRECTX"}, bottom_up=True)
        td = pmath.generate_pbr_maps(rgba128, {"surface_type": "CERAMIC_TILE", "resolution": 128, "normal_format": "OPENGL"}, bottom_up=False)
        self.assertTrue(np.allclose(gl["normal"][..., 1] + dx["normal"][..., 1], 1.0, atol=1e-4))
        self.assertTrue(np.allclose(gl["normal"][..., 1] + td["normal"][..., 1], 1.0, atol=1e-4))

        inv = pmath.generate_pbr_maps(rgba128, {"surface_type": "CERAMIC_TILE", "resolution": 128, "invert_height": True})
        self.assertTrue(np.allclose(gl["height"] + inv["height"], 1.0, atol=1e-4))

    def test_edge_cases_nan_inf_hdr_flat_nonsquare_alpha(self):
        # Pure white & flat gray must NEVER classify as METAL!
        for val in (0.0, 0.5, 1.0):
            flat = np.full((128, 128, 4), [val, val, val, 1.0], dtype=np.float32)
            out = pmath.generate_pbr_maps(flat, {"resolution": 0, "surface_type": "AUTO"})
            self.assertNotEqual(out["diagnostics"]["detected_surface"], "METAL")
            self.assertTrue(np.allclose(out["height"], 0.5, atol=1e-3))

        # Single NaN & Inf pixel must NOT poison outputs
        rgba, *_ = build_glazed_tile_photo(size=128, grid=4)
        rgba[10, 10, :3] = np.nan
        rgba[20, 20, :3] = np.inf
        rgba[30, 30, :3] = -np.inf
        out_nan = pmath.generate_pbr_maps(rgba, {"resolution": 0, "surface_type": "AUTO"})
        for k in ("base_color", "roughness", "normal", "height", "ao"):
            self.assertTrue(bool(np.all(np.isfinite(out_nan[k]))), f"Non-finite value in {k}")

        # Linear HDR input (>1.0) must keep relief instead of clipping white
        yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
        hdr = np.ones((128, 128, 4), dtype=np.float32)
        hdr[..., :3] = (1.5 + 3.5 * np.sin(xx * 24.0) * np.sin(yy * 24.0))[..., None]
        hdr[..., :3] = np.maximum(hdr[..., :3], 0.2)
        out_hdr = pmath.generate_pbr_maps(hdr, {"resolution": 0, "surface_type": "AUTO"}, is_linear=True)
        self.assertGreater(float(np.std(out_hdr["height"])), 0.12)

        # Extreme non-square trim sheet & alpha cutout
        trim = np.ones((32, 512, 4), dtype=np.float32)
        trim[..., 0] = 0.5 + 0.3 * np.sin(np.linspace(0, 30, 512))[None, :]
        trim[:, :16, 3] = 0.0
        out_trim = pmath.generate_pbr_maps(trim, {"resolution": 0, "surface_type": "AUTO"})
        self.assertEqual(out_trim["height"].shape, (32, 512))
        self.assertAlmostEqual(float(out_trim["base_color"][:, :8, 3].mean()), 0.0, places=3)

    def test_seamless_dp_16bit_png_and_2k_budget(self):
        yy, xx = np.meshgrid(np.linspace(0.0, 1.0, 128, dtype=np.float32),
                             np.linspace(0.0, 1.0, 128, dtype=np.float32), indexing="ij")
        raw = np.ones((128, 128, 4), dtype=np.float32)
        rng = np.random.default_rng(11)
        tex = 0.08 * np.sin(xx * 32.0) * np.cos(yy * 28.0) + rng.normal(0.0, 0.04, (128, 128)).astype(np.float32)
        raw[..., 0] = np.clip(0.25 + 0.55 * xx + tex, 0.0, 1.0)
        raw[..., 1] = np.clip(0.25 + 0.50 * yy + tex, 0.0, 1.0)
        raw[..., 2] = np.clip(0.35 + 0.35 * (xx * yy) + tex, 0.0, 1.0)

        non_tile = pmath.generate_pbr_maps(raw, {"surface_type": "METAL", "resolution": 128, "make_seamless": False})
        tiled = pmath.generate_pbr_maps(raw, {"surface_type": "METAL", "resolution": 128, "make_seamless": True})
        self.assertLess(tiled["diagnostics"]["seam_error"], non_tile["diagnostics"]["seam_error"] * 0.35)
        self.assertGreater(tiled["diagnostics"]["seamless_variance_ratio"], 0.75)
        self.assertTrue(tiled["diagnostics"]["has_metallic"])

        png8 = pfilt.encode_png_rgba(tiled["base_color"], flip_y=True, bit_depth=8)
        png16 = pfilt.encode_png_rgba(tiled["height"], flip_y=True, bit_depth=16)
        self.assertTrue(png8.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(png8[24], 8)
        self.assertEqual(png16[24], 16)
        self.assertEqual(struct.unpack(">II", png16[16:24]), (128, 128))

        # 2K performance & memory regression gate (prevents 8192x8192 FFT blowup regressions)
        rgba512, *_ = build_glazed_tile_photo(size=512, grid=6)
        tracemalloc.start()
        t0 = time.perf_counter()
        out2k = pmath.generate_pbr_maps(rgba512, {"resolution": 2048, "surface_type": "AUTO"})
        dt_ms = (time.perf_counter() - t0) * 1000.0
        _, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual(out2k["diagnostics"]["detected_surface"], "CERAMIC_TILE")
        self.assertLess(dt_ms, 5500.0, f"2K generation too slow: {dt_ms:.1f} ms")
        self.assertLess(peak_b / 1e6, 850.0, f"2K peak memory too high: {peak_b / 1e6:.1f} MB")


class FakeView:
    _font = _mono = 0

    def measure(self, text, size, font=None):
        return len(text) * size * 0.5

    def wrap(self, value, width, size, font):
        return [(value, None)]


class TestImageToPbrCard(unittest.TestCase):
    def test_card_sliders_hydration_disclosures_and_preview(self):
        calls = []
        state = {
            "snap": card_mod.Snapshot(
                object_name="TileWall", material_name="TileWall_PBR",
                has_recipe=True, detected_surface="CERAMIC_TILE",
                source_filepath="/tmp/old_tiles.png",
                recipe_sig="sig1",
                recipe_items=(
                    ("requested_surface", "CERAMIC_TILE"),
                    ("resolution", 2048),
                    ("displacement_mode", "POM"),
                    ("normal_format", "DIRECTX"),
                    ("delight_strength", 0.8),
                    ("normal_strength", 1.8),
                    ("displacement_scale", 0.04),
                    ("make_seamless", True),
                    ("invert_height", True),
                    ("generate_metallic", True),
                ),
                preview_channel="FINAL",
                has_metallic=True,
                default_output_dir="/tmp/Exports/PBR",
            )
        }

        class _Src:
            def snapshot(self):
                return state["snap"]

            def apply(self, action, _host, params=None):
                calls.append((action, dict(params or {})))
                return (True, "success", "OK", "")

        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": calls.append(("close", how)))
        card = card_mod.ImageToPbrCard(_Src())
        plan = card.layout(FakeView(), 1280, 775, 1.0, kit.UiState())
        self.assertFalse(card.fold.folded)
        # Kit rhythm (4.1.0): on a laptop the options may scroll a little; the actions stay pinned, in view.
        self.assertLessEqual(plan.card[3], 755.0, f"Card height overflowed laptop viewport: {plan.card[3]}")
        self.assertLessEqual({"generate", "done"}, plan.hit_actions())
        full = card.layout(FakeView(), 1280, 1000, 1.0, kit.UiState())
        self.assertLess(full.card[3], 800.0)
        self.assertFalse(full.scroll)

        # Recipe hydration verified (Audit #3 P0-2)
        self.assertEqual(card.surface_type, "CERAMIC_TILE")
        self.assertEqual(card.resolution, "2048")
        self.assertEqual(card.displacement_mode, "POM")
        self.assertEqual(card.normal_format, "DIRECTX")
        self.assertAlmostEqual(card.delight_strength, 0.8)
        self.assertTrue(card.make_seamless)
        self.assertTrue(card.invert_height)
        self.assertTrue(card.generate_metallic)

        # Retune omits filepath when user didn't edit photo_field (so packed I2PBR_SOURCE is used!)
        card.act("retune", None, host)
        self.assertEqual(calls[-1][0], "retune")
        self.assertNotIn("filepath", calls[-1][1])

        # Every slider action works cleanly (Audit #3 P0-1 regression check!)
        prev_delight = card.delight_strength
        card.act("slider_dec", "delight_strength", host)
        self.assertLess(card.delight_strength, prev_delight)
        card.act("slider_inc", "delight_strength", host)
        self.assertAlmostEqual(card.delight_strength, prev_delight, places=3)
        card.act("slider_set", ("normal_strength", 0.5), host)
        self.assertAlmostEqual(card.normal_strength, 1.8, delta=0.15)

        # Live shader fast-path fires on displacement_scale & uv_scale!
        card.act("slider_inc", "displacement_scale", host)
        self.assertEqual(calls[-1][0], "live_shader")

        # Disclosures & 1-click channel preview
        card.act("toggle_finetune", None, host)
        self.assertTrue(card.finetune_open)
        card.act("toggle_export", None, host)
        self.assertTrue(card.export_open)
        card.act("preview_channel", "ROUGHNESS", host)
        self.assertEqual(calls[-1], ("preview_channel", {"channel": "ROUGHNESS"}))

        card.act("surface", "METAL", host)
        self.assertEqual(card.surface_type, "METAL")
        self.assertTrue(card.generate_metallic)
        card.act("export_maps", None, host)
        self.assertEqual(calls[-1][0], "export_maps")


if __name__ == "__main__":
    unittest.main()
