# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unit & benchmark tests for MARS-06 (AETHER-TRACE) and MARS-10 (DIFF-LOOKDEV)."""

import suite_isolation  # noqa: F401

import ast
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_DIR = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import mars_aether_preview, mars_diff_lookdev  # noqa: E402


def _make_rna_props(enum_map):
    props = {}
    for name, items in enum_map.items():
        props[name] = SimpleNamespace(enum_items=[SimpleNamespace(identifier=i) for i in items])
    return SimpleNamespace(properties=props)


def _mock_cycles_scene(
    *,
    engine="CYCLES",
    device="GPU",
    denoiser_items=("OPTIX", "OPENIMAGEDENOISE"),
    preview_denoiser_items=("AUTO", "OPTIX", "OPENIMAGEDENOISE"),
    input_pass_items=("RGB", "RGB_ALBEDO", "RGB_ALBEDO_NORMAL"),
    has_early_stop=True,
    prefs=None,
):
    cycles = SimpleNamespace(
        device=device,
        samples=256,
        use_adaptive_sampling=False,
        adaptive_threshold=0.01,
        adaptive_min_samples=0,
        use_denoising=False,
        denoiser="OPENIMAGEDENOISE",
        denoising_use_gpu=False,
        denoising_input_passes="RGB_ALBEDO_NORMAL",
        denoising_prefilter="ACCURATE",
        denoising_quality="HIGH",
        preview_denoiser="AUTO",
        preview_denoising_upscale_quality="NONE",
        max_bounces=12,
        diffuse_bounces=4,
        glossy_bounces=4,
        transmission_bounces=12,
        transparent_max_bounces=8,
        volume_bounces=2,
        caustics_reflective=True,
        caustics_refractive=True,
        bl_rna=_make_rna_props({
            "denoiser": denoiser_items,
            "preview_denoiser": preview_denoiser_items,
            "denoising_input_passes": input_pass_items,
        }),
    )
    if has_early_stop:
        cycles.use_denoise_early_stop = False
    render = SimpleNamespace(
        engine=engine,
        resolution_x=1920,
        resolution_y=1080,
        resolution_percentage=100,
    )
    return SimpleNamespace(cycles=cycles, render=render, cycles_preferences=prefs)


def _snapshot_scene(scene):
    snap = {}
    for k, v in vars(scene.cycles).items():
        if k != "bl_rna":
            snap[f"cycles.{k}"] = v
    for k, v in vars(scene.render).items():
        snap[f"render.{k}"] = v
    return snap


def _write_test_png(path, rgb_u8, *, filter_type=0):
    h, w, c = rgb_u8.shape
    ct = {1: 0, 3: 2, 4: 6}[c]
    rows = bytearray()
    prev = np.zeros(w * c, dtype=np.uint8)
    for y in range(h):
        cur = rgb_u8[y].reshape(-1)
        rows.append(filter_type)
        if filter_type == 0:
            rows.extend(cur.tobytes())
        elif filter_type == 1:
            filt = bytearray(len(cur))
            for i in range(len(cur)):
                a = int(cur[i - c]) if i >= c else 0
                filt[i] = (int(cur[i]) - a) & 0xFF
            rows.extend(filt)
        elif filter_type == 2:
            rows.extend(((cur.astype(np.int16) - prev.astype(np.int16)) & 0xFF).astype(np.uint8).tobytes())
        elif filter_type == 4:
            filt = bytearray(len(cur))
            for i in range(len(cur)):
                a = int(cur[i - c]) if i >= c else 0
                b = int(prev[i])
                cc = int(prev[i - c]) if i >= c else 0
                p = a + b - cc
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - cc)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else cc)
                filt[i] = (int(cur[i]) - pr) & 0xFF
            rows.extend(filt)
        prev = cur
    ihdr = struct.pack(">IIBBBBB", w, h, 8, ct, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 1)

    def _chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))


def _make_synthetic_lighting_scene(size=128, *, exposure_offset=0.0, rot_offset_deg=0.0, moon_tint=False):
    """Vectorized 128x128 3D sphere + floor Cycles-like synthetic renderer for lookdev sweeps."""
    lin = np.linspace(-1.2, 1.2, size, dtype=np.float32)
    xx, yy = np.meshgrid(lin, lin)
    r2 = xx * xx + yy * yy
    sphere = r2 <= 0.85
    nx = np.where(sphere, xx / math.sqrt(0.85), 0.0)
    ny = np.where(sphere, -yy / math.sqrt(0.85), 0.0)
    nz = np.where(sphere, np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 1e-5)), 1.0)
    albedo = np.where(sphere[:, :, None], np.asarray([0.62, 0.56, 0.50], dtype=np.float32), np.asarray([0.24, 0.25, 0.27], dtype=np.float32))

    def _render(params):
        el = math.radians(float(params["sun_elevation_deg"]))
        rot = math.radians(float(params["sun_rotation_deg"]) + rot_offset_deg)
        exp_gain = 2.0 ** (float(params["exposure"]) + exposure_offset)
        rim = float(params["rim_energy"])

        lx, ly, lz = math.sin(rot) * math.cos(el), math.sin(el), math.cos(rot) * math.cos(el)
        ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
        # Rim/fill light from opposite hemisphere fills shadows smoothly.
        ndotrim = np.clip(nx * (-lx * 0.7) + ny * 0.45 + nz * 0.55, 0.0, 1.0)
        # Physical atmospheric Rayleigh/Mie color temperature vs sun elevation.
        low_sun = math.exp(-max(0.0, float(params["sun_elevation_deg"]) - 4.0) / 18.0)
        if moon_tint:
            sun_col = np.asarray([0.62 + 0.15 * low_sun, 0.78, 1.15 - 0.15 * low_sun], dtype=np.float32)
        else:
            sun_col = np.asarray([1.0 + 0.55 * low_sun, 0.96 + 0.02 * low_sun, 1.0 - 0.50 * low_sun], dtype=np.float32)
        sky_col = np.asarray([0.26, 0.30, 0.36], dtype=np.float32)

        key_rad = (ndotl[:, :, None] * 1.45) * sun_col[None, None, :]
        rim_rad = (ndotrim[:, :, None] * 0.22 * rim) * np.asarray([0.92, 0.95, 1.02], dtype=np.float32)[None, None, :]
        amb_rad = (0.045 + 0.03 * rim) * sky_col[None, None, :]
        linear = albedo * (key_rad + rim_rad + amb_rad) * exp_gain
        # Soft Reinhard-ish display compression with realistic highlight clipping.
        disp = np.clip(linear / (1.0 + 0.35 * linear), 0.0, 1.0)
        return disp.astype(np.float32)

    return _render


def _independent_project(points, sol):
    """Independent pinhole projection check matching Blender camera conventions."""
    loc = np.asarray(sol["location"], dtype=np.float64)
    look = np.asarray(sol["look_at"], dtype=np.float64)
    fwd = loc - look
    fwd /= np.linalg.norm(fwd)
    right = np.cross(np.asarray([0.0, 0.0, 1.0]), fwd)
    right /= np.linalg.norm(right)
    up = np.cross(fwd, right)
    sw = float(sol.get("sensor_width_mm", 36.0))
    asp = float(sol["aspect"])
    lens = float(sol["lens"])
    tx = (0.5 * sw) / lens if asp >= 1.0 else ((0.5 * sw) / lens) * asp
    ty = tx / asp if asp >= 1.0 else (0.5 * sw) / lens
    rel = np.asarray(points, dtype=np.float64) - loc[None, :]
    z = -(rel @ fwd)
    u = 0.5 * (1.0 + (rel @ right) / (z * tx))
    v = 0.5 * (1.0 + (rel @ up) / (z * ty))
    return u, v, z


class TestModuleHygiene(unittest.TestCase):
    def test_line_limits_spdx_no_stars_no_top_level_bpy(self):
        limits = {
            "mars_aether_preview.py": 460,
            "mars_diff_lookdev.py": 480,
        }
        for name, max_lines in limits.items():
            path = ADDON_DIR / name
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), max_lines, f"{name} has {len(lines)} lines (> {max_lines})")
            self.assertLessEqual(len(lines), 500)
            self.assertIn("SPDX-FileCopyrightText:", lines[0])
            self.assertIn("SPDX-License-Identifier:", lines[1])
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"Star import in {name}")
            for stmt in tree.body:
                if isinstance(stmt, ast.Import):
                    self.assertFalse(any(a.name == "bpy" for a in stmt.names), f"Top-level bpy import in {name}")
                elif isinstance(stmt, ast.ImportFrom):
                    self.assertNotEqual(stmt.module, "bpy", f"Top-level from bpy import in {name}")


class TestAetherPreview(unittest.TestCase):
    def test_cross_platform_denoiser_matrix(self):
        # 1. macOS Metal -> OIDN GPU + MetalFX upscaler
        mac_prefs = SimpleNamespace(
            compute_device_type="METAL",
            devices=[SimpleNamespace(type="METAL", name="Apple M3 Max", use=True, meets_driver_requirement=True)],
        )
        mac_scene = _mock_cycles_scene(denoiser_items=("OPENIMAGEDENOISE",), prefs=mac_prefs)
        cfg = mars_aether_preview.select_aether_preview_config(mac_scene, quality="FAST", platform="darwin", environ={})
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["backend"], "METAL")
        self.assertEqual(cfg["denoiser"], "OPENIMAGEDENOISE")
        self.assertTrue(cfg["denoising_use_gpu"])
        self.assertEqual(cfg["upscaler"], "METALFX")
        self.assertEqual(cfg["settings"]["samples"], 4)
        self.assertAlmostEqual(cfg["settings"]["adaptive_threshold"], 0.15)
        self.assertTrue(cfg["settings"]["use_denoise_early_stop"])
        self.assertEqual(cfg["settings"]["denoising_prefilter"], "FAST")
        self.assertEqual(cfg["settings"]["max_bounces"], 4)
        self.assertFalse(cfg["settings"]["caustics_reflective"])

        # 2. Linux & Windows NVIDIA RTX with DLSS-RR in cycles.denoiser RNA
        for plat in ("linux", "win32"):
            nv_prefs = SimpleNamespace(
                compute_device_type="OPTIX",
                devices=[SimpleNamespace(type="OPTIX", name="RTX 4090", use=True, meets_driver_requirement=True)],
            )
            nv_scene = _mock_cycles_scene(denoiser_items=("DLSS", "OPTIX", "OPENIMAGEDENOISE"), prefs=nv_prefs)
            nv_cfg = mars_aether_preview.select_aether_preview_config(nv_scene, quality="BALANCED", platform=plat, environ={})
            self.assertEqual(nv_cfg["backend"], "OPTIX")
            self.assertEqual(nv_cfg["denoiser"], "DLSS")
            self.assertTrue(nv_cfg["denoising_use_gpu"])
            self.assertEqual(nv_cfg["upscaler"], "DLSS_RR")
            self.assertEqual(nv_cfg["settings"]["samples"], 12)
            self.assertAlmostEqual(nv_cfg["settings"]["adaptive_threshold"], 0.06)

            # Without DLSS in cycles.denoiser -> OptiX fallback
            optix_scene = _mock_cycles_scene(denoiser_items=("OPTIX", "OPENIMAGEDENOISE"), prefs=nv_prefs)
            optix_cfg = mars_aether_preview.select_aether_preview_config(optix_scene, quality="FAST", platform=plat, environ={})
            self.assertEqual(optix_cfg["denoiser"], "OPTIX")
            self.assertTrue(optix_cfg["denoising_use_gpu"])

            # AMD HIP -> OIDN GPU (never OPTIX/DLSS)
            hip_prefs = SimpleNamespace(
                compute_device_type="HIP",
                devices=[SimpleNamespace(type="HIP", name="Radeon RX 7900 XTX", use=True, meets_driver_requirement=True)],
            )
            hip_scene = _mock_cycles_scene(denoiser_items=("OPTIX", "OPENIMAGEDENOISE"), prefs=hip_prefs)
            hip_cfg = mars_aether_preview.select_aether_preview_config(hip_scene, quality="FAST", platform=plat, environ={})
            self.assertEqual(hip_cfg["backend"], "HIP")
            self.assertEqual(hip_cfg["denoiser"], "OPENIMAGEDENOISE")
            self.assertTrue(hip_cfg["denoising_use_gpu"])
            self.assertEqual(hip_cfg["settings"]["denoising_prefilter"], "FAST")

            # Intel oneAPI -> OIDN GPU
            arc_prefs = SimpleNamespace(
                compute_device_type="ONEAPI",
                devices=[SimpleNamespace(type="ONEAPI", name="Intel Arc A770", use=True, meets_driver_requirement=True)],
            )
            arc_scene = _mock_cycles_scene(denoiser_items=("OPENIMAGEDENOISE",), prefs=arc_prefs)
            arc_cfg = mars_aether_preview.select_aether_preview_config(arc_scene, quality="FAST", platform=plat, environ={})
            self.assertEqual(arc_cfg["backend"], "ONEAPI")
            self.assertEqual(arc_cfg["denoiser"], "OPENIMAGEDENOISE")
            self.assertTrue(arc_cfg["denoising_use_gpu"])

        # 3. CPU fallback (device=CPU or ANGELO_CPU_ONLY=1)
        cpu_scene = _mock_cycles_scene(device="CPU", denoiser_items=("OPENIMAGEDENOISE",))
        cpu_cfg = mars_aether_preview.select_aether_preview_config(cpu_scene, quality="FAST", platform="linux", environ={})
        self.assertEqual(cpu_cfg["backend"], "CPU")
        self.assertEqual(cpu_cfg["denoiser"], "OPENIMAGEDENOISE")
        self.assertFalse(cpu_cfg["denoising_use_gpu"])

        cpu_override = mars_aether_preview.select_aether_preview_config(
            mac_scene, quality="FAST", platform="darwin", environ={"ANGELO_CPU_ONLY": "1"},
        )
        self.assertEqual(cpu_override["backend"], "CPU")
        self.assertFalse(cpu_override["denoising_use_gpu"])

    def test_context_manager_restores_100pct_normal_and_on_exception(self):
        nv_prefs = SimpleNamespace(
            compute_device_type="OPTIX",
            devices=[SimpleNamespace(type="OPTIX", name="RTX 4090", use=True, meets_driver_requirement=True)],
        )
        scene = _mock_cycles_scene(denoiser_items=("DLSS", "OPTIX", "OPENIMAGEDENOISE"), prefs=nv_prefs)
        before = _snapshot_scene(scene)

        # Normal exit
        with mars_aether_preview.aether_preview_context(
            scene, quality="FAST", platform="linux", resolution=(128, 128), purpose="VIEW", environ={},
        ) as cfg:
            self.assertTrue(cfg["enabled"])
            self.assertEqual(scene.cycles.samples, 4)
            self.assertEqual(scene.cycles.denoiser, "DLSS")
            self.assertTrue(scene.cycles.use_denoise_early_stop)
            self.assertEqual(scene.cycles.max_bounces, 4)
            self.assertEqual(scene.render.resolution_x, 128)
            self.assertEqual(scene.render.resolution_y, 128)
        self.assertEqual(_snapshot_scene(scene), before)
        self.assertFalse(scene.cycles.use_denoise_early_stop)
        self.assertEqual(scene.cycles.samples, 256)

        # Exception inside context MUST still restore 100% of original F12 settings
        with self.assertRaisesRegex(RuntimeError, "abort preview"):
            with mars_aether_preview.aether_preview_context(
                scene, quality="BALANCED", platform="win32", resolution=(256, 256), purpose="DIFF_LOOKDEV", environ={},
            ):
                self.assertEqual(scene.cycles.samples, 12)
                self.assertTrue(scene.cycles.use_denoise_early_stop)
                raise RuntimeError("abort preview")
        self.assertEqual(_snapshot_scene(scene), before)
        self.assertFalse(scene.cycles.use_denoise_early_stop)
        self.assertEqual(scene.cycles.samples, 256)

    def test_final_f12_purpose_refused_and_flag_off_is_noop(self):
        scene = _mock_cycles_scene()
        before = _snapshot_scene(scene)
        for bad in ("FINAL", "F12", "DELIVERABLE"):
            with self.assertRaises(ValueError):
                mars_aether_preview.select_aether_preview_config(scene, purpose=bad, environ={})
        self.assertEqual(_snapshot_scene(scene), before)

        with mars_aether_preview.aether_preview_context(
            scene, quality="FAST", platform="darwin", resolution=(128, 128),
            environ={"ANGELO_MARS_AETHER_PREVIEW": "0"},
        ) as cfg:
            self.assertFalse(cfg["enabled"])
            self.assertTrue(cfg["disabled"])
            self.assertEqual(_snapshot_scene(scene), before)
        self.assertEqual(_snapshot_scene(scene), before)

        # Non-Cycles engine is a clean no-op and missing use_denoise_early_stop is tolerated
        eevee_scene = _mock_cycles_scene(engine="BLENDER_EEVEE")
        eevee_before = _snapshot_scene(eevee_scene)
        with mars_aether_preview.aether_preview_context(eevee_scene, quality="FAST", platform="darwin", environ={}) as ecfg:
            self.assertFalse(ecfg["enabled"])
            self.assertIn("non_cycles_engine", ecfg["reason"])
        self.assertEqual(_snapshot_scene(eevee_scene), eevee_before)

        no_es_scene = _mock_cycles_scene(has_early_stop=False)
        no_es_before = _snapshot_scene(no_es_scene)
        with mars_aether_preview.aether_preview_context(no_es_scene, quality="FAST", platform="darwin", environ={}) as ncfg:
            self.assertTrue(ncfg["enabled"])
            self.assertNotIn("use_denoise_early_stop", ncfg["settings"])
            self.assertEqual(no_es_scene.cycles.samples, 4)
        self.assertEqual(_snapshot_scene(no_es_scene), no_es_before)

    def test_frame_telemetry_oracle_accuracy_png_and_speed(self):
        # Overexposed
        over = np.clip(np.linspace(0.75, 1.0, 128 * 128, dtype=np.float32).reshape(128, 128, 1), 0, 1)
        over_rgb = np.repeat(over, 3, axis=2)
        t_over = mars_aether_preview.analyze_frame_telemetry(over_rgb, environ={})
        self.assertIn("OVEREXPOSED", t_over["warnings"])
        self.assertGreater(t_over["clipped_white_pct"], 5.0)

        # Underexposed
        under_rgb = np.repeat(np.linspace(0.0, 0.08, 128 * 128, dtype=np.float32).reshape(128, 128, 1), 3, axis=2)
        t_under = mars_aether_preview.analyze_frame_telemetry(under_rgb, environ={})
        self.assertIn("UNDEREXPOSED", t_under["warnings"])
        self.assertGreater(t_under["mean_luma"], -1e-6)
        self.assertLess(t_under["mean_luma"], 0.12)

        # Flat contrast (non-blank)
        flat_rgb = np.repeat(np.linspace(0.45, 0.55, 128 * 128, dtype=np.float32).reshape(128, 128, 1), 3, axis=2)
        t_flat = mars_aether_preview.analyze_frame_telemetry(flat_rgb, environ={})
        self.assertIn("FLAT_CONTRAST", t_flat["warnings"])
        self.assertNotIn("BLANK", t_flat["warnings"])

        # Blank
        blank_rgb = np.full((64, 64, 3), 0.5, dtype=np.float32)
        t_blank = mars_aether_preview.analyze_frame_telemetry(blank_rgb, environ={})
        self.assertIn("BLANK", t_blank["warnings"])

        # Balanced frame + < 5 ms benchmark
        grad = np.linspace(0.10, 0.86, 256, dtype=np.float32)[None, :, None]
        bal = np.broadcast_to(grad, (256, 256, 3)).copy()
        bal[:, :, 0] = np.clip(bal[:, :, 0] * 1.08, 0.0, 0.94)
        bal[:, :, 2] = np.clip(bal[:, :, 2] * 0.90, 0.04, 0.88)
        # Warm call then timed check
        mars_aether_preview.analyze_frame_telemetry(bal, environ={})
        t0 = time.perf_counter()
        t_bal = mars_aether_preview.analyze_frame_telemetry(bal, environ={})
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(t_bal["warnings"], [])
        self.assertGreater(t_bal["contrast_ratio"], 3.0)
        self.assertLess(dt_ms, 5.0, f"analyze_frame_telemetry took {dt_ms:.3f} ms (expected < 5 ms)")

        # PNG decoding across None (0), Sub (1), Up (2), Paeth (4)
        rgb_u8 = (bal[:64, :64] * 255.0).round().astype(np.uint8)
        ref = mars_aether_preview.analyze_frame_telemetry(rgb_u8, environ={})
        with tempfile.TemporaryDirectory() as td:
            for ft in (0, 1, 2, 4):
                p = Path(td) / f"frame_f{ft}.png"
                _write_test_png(p, rgb_u8, filter_type=ft)
                got = mars_aether_preview.analyze_frame_telemetry(p, environ={})
                self.assertAlmostEqual(got["mean_luma"], ref["mean_luma"], places=4)
                self.assertAlmostEqual(got["contrast_ratio"], ref["contrast_ratio"], places=3)


class TestDiffLookdev(unittest.TestCase):
    def test_optimize_lighting_mood_reduces_loss_over_50pct_within_8_evals(self):
        cases = (
            ("GOLDEN_HOUR", {"sun_elevation_deg": 76.0, "sun_rotation_deg": -120.0, "exposure": 2.1, "rim_energy": 6.5}, 0.0, 0.0, False),
            ("STUDIO", {"sun_elevation_deg": 6.0, "sun_rotation_deg": 135.0, "exposure": -2.2, "rim_energy": 0.0}, 0.0, 0.0, False),
            ("DRAMATIC", {"sun_elevation_deg": 72.0, "sun_rotation_deg": 0.0, "exposure": 1.6, "rim_energy": 6.0}, 0.0, 0.0, False),
            # Shifted renderer proving closed-loop adaptation (not hardcoded anchor luck)
            ("STUDIO", {"sun_elevation_deg": 8.0, "sun_rotation_deg": -90.0, "exposure": 1.9, "rim_energy": 0.1}, 0.85, 50.0, False),
            ("MOONLIT", {"sun_elevation_deg": 70.0, "sun_rotation_deg": 10.0, "exposure": 1.8, "rim_energy": 5.0}, 0.0, 0.0, True),
        )
        for mood, init, exp_off, rot_off, moon_tint in cases:
            with self.subTest(mood=mood, exp_off=exp_off):
                render_fn = _make_synthetic_lighting_scene(
                    128, exposure_offset=exp_off, rot_offset_deg=rot_off, moon_tint=moon_tint,
                )
                res = mars_diff_lookdev.optimize_lighting_mood(
                    render_fn, mood=mood, initial_params=init, budget_evals=8, environ={},
                )
                self.assertFalse(res["disabled"])
                self.assertLessEqual(res["evals"], 8)
                self.assertLess(res["best_loss"], res["initial_loss"])
                self.assertGreaterEqual(
                    res["improved_pct"], 50.0,
                    f"{mood} improved only {res['improved_pct']}% ({res['initial_loss']} -> {res['best_loss']})",
                )

        # PNG-file callback path (mirrors live Cycles persistent preview writes)
        base_fn = _make_synthetic_lighting_scene(64)
        with tempfile.TemporaryDirectory() as td:
            idx_box = [0]

            def _png_render_fn(params):
                idx_box[0] += 1
                img = base_fn(params)
                out = Path(td) / f"sweep_{idx_box[0]}.png"
                _write_test_png(out, (img * 255.0).round().astype(np.uint8), filter_type=0)
                return out

            png_res = mars_diff_lookdev.optimize_lighting_mood(
                _png_render_fn, mood="GOLDEN_HOUR",
                initial_params={"sun_elevation_deg": 75.0, "sun_rotation_deg": -100.0, "exposure": 2.0, "rim_energy": 6.0},
                budget_evals=8, environ={},
            )
            self.assertLessEqual(png_res["evals"], 8)
            self.assertGreaterEqual(png_res["improved_pct"], 50.0)

    def test_fit_principled_material_accuracy_and_speed(self):
        targets = (
            ("gold_metal", {"Base Color": [0.92, 0.72, 0.24, 1.0], "Roughness": 0.18, "Metallic": 0.96, "IOR": 1.5, "Specular IOR Level": 0.5, "Coat Weight": 0.0}, None),
            ("matte_clay", {"Base Color": [0.68, 0.30, 0.20, 1.0], "Roughness": 0.82, "Metallic": 0.0, "IOR": 1.45, "Specular IOR Level": 0.5, "Coat Weight": 0.0}, None),
            ("glossy_plastic", {"Base Color": [0.14, 0.36, 0.82, 1.0], "Roughness": 0.16, "Metallic": 0.0, "IOR": 1.49, "Specular IOR Level": 0.5, "Coat Weight": 0.0}, None),
        )
        # Warm import/NumPy paths once
        mars_diff_lookdev.fit_principled_material(np.full((8, 8, 3), 0.5, dtype=np.float32), environ={})
        for label, true_p, hint in targets:
            with self.subTest(material=label):
                img = mars_diff_lookdev.render_principled_swatch(true_p, size=32)
                res = mars_diff_lookdev.fit_principled_material(img, material_hint=hint, environ={})
                self.assertFalse(res["disabled"])
                self.assertLess(res["elapsed_ms"], 50.0, f"{label} took {res['elapsed_ms']} ms (>= 50 ms)")
                self.assertLess(res["rmse"], 0.06, f"{label} RMSE too high: {res['rmse']}")
                got = res["params"]
                self.assertAlmostEqual(got["Metallic"], true_p["Metallic"], delta=0.16, msg=f"{label}: {got}")
                self.assertAlmostEqual(got["Roughness"], true_p["Roughness"], delta=0.12, msg=f"{label}: {got}")
                for c in range(3):
                    self.assertAlmostEqual(got["Base Color"][c], true_p["Base Color"][c], delta=0.12, msg=f"{label}: {got}")

        # Independent micro-texture Noise Scale sensitivity + flat RGB swatch + hint
        smooth = mars_diff_lookdev.render_principled_swatch(targets[1][1], size=32)
        rng = np.random.default_rng(42)
        grainy = np.clip(smooth + rng.normal(0.0, 0.06, smooth.shape).astype(np.float32), 0.0, 1.0)
        r_smooth = mars_diff_lookdev.fit_principled_material(smooth, environ={})
        r_grainy = mars_diff_lookdev.fit_principled_material(grainy, environ={})
        self.assertGreater(r_grainy["params"]["Noise Scale"], r_smooth["params"]["Noise Scale"])

        swatch_res = mars_diff_lookdev.fit_principled_material((0.85, 0.42, 0.22), material_hint="copper", environ={})
        self.assertAlmostEqual(swatch_res["params"]["Base Color"][0], 0.85, places=2)
        self.assertGreater(swatch_res["params"]["Metallic"], 0.8)

        # Brushed neutral steel + PNG input round-trip
        steel_p = {"Base Color": [0.78, 0.80, 0.82, 1.0], "Roughness": 0.34, "Metallic": 0.95, "IOR": 1.5, "Specular IOR Level": 0.5, "Coat Weight": 0.0}
        steel_img = mars_diff_lookdev.render_principled_swatch(steel_p, size=32)
        with tempfile.TemporaryDirectory() as td:
            png_path = Path(td) / "steel.png"
            _write_test_png(png_path, (steel_img * 255.0).round().astype(np.uint8), filter_type=0)
            r_steel = mars_diff_lookdev.fit_principled_material(png_path, environ={})
        self.assertLess(r_steel["elapsed_ms"], 50.0)
        self.assertGreater(r_steel["params"]["Metallic"], 0.80)
        self.assertAlmostEqual(r_steel["params"]["Roughness"], 0.34, delta=0.10)

        # Independent synthetic Lambertian diffuse sphere (not from render_principled_swatch)
        lin = np.linspace(-1.0, 1.0, 32, dtype=np.float32)
        xx, yy = np.meshgrid(lin, lin)
        mask = (xx * xx + yy * yy) <= 0.92
        nz = np.sqrt(np.maximum(0.92 - xx * xx - yy * yy, 0.0))
        ndotl = np.clip((xx * 0.4 + (-yy) * 0.5 + nz * 0.76) * mask, 0.0, 1.0)
        indep = np.zeros((32, 32, 3), dtype=np.float32)
        indep[mask] = np.clip(np.asarray([0.25, 0.65, 0.35], dtype=np.float32)[None, :] * (ndotl[mask, None] * 0.82 + 0.14), 0.0, 1.0)
        r_indep = mars_diff_lookdev.fit_principled_material(indep, environ={})
        self.assertLess(r_indep["elapsed_ms"], 50.0)
        self.assertLess(r_indep["params"]["Metallic"], 0.25)
        self.assertGreater(r_indep["params"]["Roughness"], 0.55)
        self.assertGreater(r_indep["params"]["Base Color"][1], r_indep["params"]["Base Color"][0] + 0.2)

    def test_solve_camera_composition_exact_screen_bounds(self):
        cases = (
            ("thirds_cube_square", ((-1.0, -1.0, 0.0), (1.0, 1.0, 2.0)), "THIRDS", 1.0, 50.0, 0.12, 0.62, 20.0, 12.0),
            ("thirds_tall_16x9", {"min": (-0.4, -0.4, 0.0), "max": (0.4, 0.4, 1.8)}, "THIRDS", 16.0 / 9.0, 50.0, 0.10, 0.68, 25.0, 10.0),
            ("thirds_neg_az", {"center": (2.0, -1.0, 1.0), "size": (0.8, 0.8, 1.6)}, "THIRDS", 1.5, 35.0, 0.12, 0.60, -30.0, 15.0),
            ("center_wide_car", ((-2.2, -0.9, 0.0), (2.2, 0.9, 1.3)), "CENTER", 16.0 / 9.0, 50.0, 0.14, 0.65, 22.0, 14.0),
            ("center_portrait", ((-0.5, -0.5, 0.0), (0.5, 0.5, 1.9)), "CENTER", 9.0 / 16.0, 85.0, 0.12, 0.62, 15.0, 8.0),
        )
        for name, bbox, rule, aspect, lens, hr, fill, az, el in cases:
            with self.subTest(case=name):
                sol = mars_diff_lookdev.solve_camera_composition(
                    bbox, rule=rule, aspect=aspect, lens_mm=lens, headroom=hr,
                    fill=fill, azimuth_deg=az, elevation_deg=el, environ={},
                )
                self.assertFalse(sol["disabled"])
                self.assertGreater(sol["dof_distance"], 0.0)
                self.assertTrue(2.0 <= sol["fstop"] <= 16.0)
                pts = mars_diff_lookdev._bbox_corners(bbox)
                u, v, z = _independent_project(pts, sol)
                self.assertTrue(np.all(z > 0.0))
                u_min, u_max = float(np.min(u)), float(np.max(u))
                v_min, v_max = float(np.min(v)), float(np.max(v))
                self.assertGreaterEqual(u_min, -1e-4)
                self.assertLessEqual(u_max, 1.0 + 1e-4)
                self.assertGreaterEqual(v_min, -1e-4)
                self.assertLessEqual(v_max, 1.0 + 1e-4)
                self.assertAlmostEqual(1.0 - v_max, hr, delta=0.005)
                self.assertAlmostEqual(max(u_max - u_min, v_max - v_min), fill, delta=0.01)
                expected_u = 0.5 if rule == "CENTER" else ((1.0 / 3.0) if az >= 0.0 else (2.0 / 3.0))
                self.assertAlmostEqual(0.5 * (u_min + u_max), expected_u, delta=0.005)

    def test_flag_off_and_trace_telemetry(self):
        calls = []

        def _should_not_run(params):
            calls.append(params)
            return np.zeros((16, 16, 3), dtype=np.float32)

        off_env = {"ANGELO_MARS_DIFF_LOOKDEV": "0"}
        r_light = mars_diff_lookdev.optimize_lighting_mood(_should_not_run, mood="STUDIO", environ=off_env)
        self.assertTrue(r_light["disabled"])
        self.assertEqual(r_light["evals"], 0)
        self.assertEqual(calls, [])

        r_mat = mars_diff_lookdev.fit_principled_material((0.9, 0.2, 0.1), environ=off_env)
        self.assertTrue(r_mat["disabled"])
        self.assertIsNone(r_mat["rmse"])

        r_cam = mars_diff_lookdev.solve_camera_composition(((-1, -1, 0), (1, 1, 2)), environ=off_env)
        self.assertTrue(r_cam["disabled"])

        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "mars_trace.jsonl"
            env = {"ANGELO_TRACE_LOG": str(log_file), "ANGELO_TRACE_TELEMETRY": "1"}
            scene = _mock_cycles_scene()
            with mars_aether_preview.aether_preview_context(scene, quality="FAST", platform="darwin", environ=env):
                pass
            mars_diff_lookdev.solve_camera_composition(((-1, -1, 0), (1, 1, 2)), environ=env)
            stages = [json.loads(line)["stage"] for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertIn("mars_aether_preview", stages)
            self.assertIn("mars_diff_lookdev", stages)


if __name__ == "__main__":
    unittest.main()
