# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native tests for Angelo v4.1.0 Entry #7: Layered Realistic Snow & Winter Environment System."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

import numpy as np  # noqa: E402

from angelo_agent import gpu_sim_v41_bridge, sky_ice_halo, sky_looks, sky_spec  # noqa: E402
from angelo_agent.studios.snow_env import drifts, spec as snow_spec  # noqa: E402
from angelo_agent.studios.weathering import presets as w_presets, spec as w_spec  # noqa: E402


class TestSnowEnvV410(unittest.TestCase):
    def test_wobble_fx_mit_license_and_cross_platform_gpu_abi_v3(self):
        lic = ROOT / "scripts/addons_core/angelo_agent/assets/wobble_fx_LICENSE.txt"
        self.assertTrue(lic.is_file())
        txt = lic.read_text(encoding="utf-8")
        self.assertIn("MIT License", txt)
        self.assertIn("David Xu", txt)

        # Verify ABI v3 lockstep across ALL 5 GPU/CPU backends (macOS Metal, CUDA, HIP, oneAPI, CPU).
        internal_h = (ROOT / "intern/angelo_gpu_sim/gpu_sim_internal.h").read_text(encoding="utf-8")
        loader = (ROOT / "intern/angelo_gpu_sim/gpu_sim_plugin_loader.cpp").read_text(encoding="utf-8")
        hip = (ROOT / "intern/angelo_gpu_sim/gpu_sim_hip.hip").read_text(encoding="utf-8")
        oneapi = (ROOT / "intern/angelo_gpu_sim/gpu_sim_oneapi.cpp").read_text(encoding="utf-8")
        metal_mm = (ROOT / "intern/angelo_gpu_sim/gpu_sim_metal.mm").read_text(encoding="utf-8")
        cuda_cu = (ROOT / "intern/angelo_gpu_sim/gpu_sim_cuda.cu").read_text(encoding="utf-8")
        cpu_cpp = (ROOT / "intern/angelo_gpu_sim/gpu_sim_v41_cpu.cpp").read_text(encoding="utf-8")

        self.assertIn("#define ANGELO_GPUSIM_VTABLE_ABI_VERSION 3u", internal_h)
        self.assertIn("angelo_gpu_sim_hip_get_vtable_v3", loader)
        self.assertIn("angelo_gpu_sim_oneapi_get_vtable_v3", loader)
        self.assertIn("angelo_gpu_sim_hip_get_vtable_v3", hip)
        self.assertIn("angelo_gpu_sim_oneapi_get_vtable_v3", oneapi)
        self.assertIn("angelo_gpu_sim_metal_snow_tracks", metal_mm)
        self.assertIn("angelo_gpu_sim_cuda_snow_tracks", cuda_cu)
        self.assertIn("angelo_gpu_sim_snow_tracks_run", cpu_cpp)

    def test_sky_whiteout_and_22_degree_ice_halo_optics(self):
        self.assertIn("WHITEOUT", sky_looks.LOOKS)
        self.assertIn("WHITEOUT", sky_looks.LOOK_ORDER)
        resolved = sky_spec.resolve({"sun": {"elevation": 18.0, "azimuth": 180.0}, "look": "CRISP", "ice_halo": 0.9})
        self.assertAlmostEqual(resolved["ice_halo"], 0.9)
        wo = sky_spec.resolve({"sun": {"elevation": 18.0, "azimuth": 180.0}, "look": "WHITEOUT"})
        self.assertEqual(wo["clouds"], 1.0)
        self.assertLess(wo["haze"]["visibility"], 0.2)

        # Verify 22-degree chromatic ice-crystal ring peaks sharply around 22 deg from sun with red inner edge!
        sun_el = math.radians(20.0)
        sun = (0.0, math.cos(sun_el), math.sin(sun_el))
        # Test angles 10 deg (inside ring), 21.75 deg (red inner edge), 22.3 deg (ring peak), 45 deg (outside).
        def _ray_at_el_offset(deg_off):
            el = sun_el + math.radians(deg_off)
            return (0.0, math.cos(el), math.sin(el))
        val_10 = sky_ice_halo.eval_ice_halo_analytic(_ray_at_el_offset(10.0), sun, strength=1.0)
        val_inner = sky_ice_halo.eval_ice_halo_analytic(_ray_at_el_offset(21.75), sun, strength=1.0)
        val_45 = sky_ice_halo.eval_ice_halo_analytic(_ray_at_el_offset(45.0), sun, strength=1.0)
        self.assertGreater(val_inner[0], val_inner[2], "Inner 22-deg edge must be red-shifted (R > B)")
        self.assertGreater(sum(val_inner), sum(val_10) * 5.0)
        self.assertGreater(sum(val_inner), sum(val_45) * 10.0)
        # Parhelia (sundogs) at +/- 22 deg azimuth at sun elevation must brighten sharply!
        az = math.radians(22.2 / math.cos(sun_el))
        dog_ray = (math.sin(az) * math.cos(sun_el), math.cos(az) * math.cos(sun_el), math.sin(sun_el))
        val_dog = sky_ice_halo.eval_ice_halo_analytic(dog_ray, sun, strength=1.0)
        self.assertGreater(sum(val_dog), sum(val_inner) * 1.4)

    def test_aeolian_snowdrifts_and_tree_well_leeward_tail(self):
        # Grid around an obstacle at (0, 0, radius=0.8) with wind blowing along +X (angle=0).
        xs = np.linspace(-6.0, 6.0, 61, dtype=np.float32)
        ys = np.linspace(-6.0, 6.0, 61, dtype=np.float32)
        gx, gy = np.meshgrid(xs, ys)
        xy = np.stack([gx.ravel(), gy.ravel()], axis=-1)
        h_clean = drifts.evaluate_aeolian_drifts(xy, wind_angle_deg=0.0, amplitude_m=0.5, obstacles=(), seed=7)
        h_tree = drifts.evaluate_aeolian_drifts(xy, wind_angle_deg=0.0, amplitude_m=0.5, obstacles=((0.0, 0.0, 0.8),), seed=7)
        delta = (h_tree - h_clean).reshape(61, 61)
        # Upwind moat near (-0.8, 0) must be scooped NEGATIVE; leeward tail near (+2.0, 0) must be POSITIVE!
        mid_row = 30
        upwind_val = float(delta[mid_row, 26])  # x = -0.8
        leeward_val = float(delta[mid_row, 40])  # x = +2.0
        self.assertLess(upwind_val, -0.02, f"Expected windward moat depression, got {upwind_val}")
        self.assertGreater(leeward_val, 0.02, f"Expected leeward drift tail, got {leeward_val}")

    def test_snow_tracks_boot_sphere_rims_slumping_and_refill(self):
        res = 128
        state = np.zeros((res, res, 4), dtype=np.float32)
        stamps = [
            {"start_xyz": [0.0, 0.0, -0.08], "end_xyz": [0.0, 0.0, -0.08], "radius": -1.0, "yaw_rad": 0.0, "pressure": 1.2},
            {"start_xyz": [1.2, -1.0, 0.16], "end_xyz": [2.2, -1.0, 0.16], "radius": 0.25, "yaw_rad": 0.0, "pressure": 1.0},
        ]
        # Verify sparse dirty-tile bounding works tightly on a 512x512 field (256 tiles).
        dtiles = gpu_sim_v41_bridge.compute_dirty_tiles_for_stamps(512, 32, stamps, (0.0, 0.0), 16.0)
        self.assertGreater(dtiles.shape[0], 0)
        self.assertLess(dtiles.shape[0], 64)

        after_press, _bk = gpu_sim_v41_bridge.run_snow_tracks_numpy(
            state, stamps, area_center_xy=(0.0, 0.0), area_size_m=8.0, slump_steps=2, refill_amount=0.0,
        )
        # Pressed depressions must be negative, displaced rims positive, compaction & loose snow > 0!
        min_h = float(after_press[..., 0].min())
        max_h = float(after_press[..., 0].max())
        self.assertLess(min_h, -0.05, f"Expected snow track depression, got {min_h}")
        self.assertGreater(max_h, 0.002, f"Expected displaced snow rim, got {max_h}")
        self.assertGreater(float(after_press[..., 1].max()), 0.5)
        self.assertGreater(float(after_press[..., 2].max()), 0.2)

        # Wind-sheltered refill must reduce track depth monotonically and decay loose snow.
        after_refill, _bk2 = gpu_sim_v41_bridge.run_snow_tracks_numpy(
            after_press, (), area_center_xy=(0.0, 0.0), area_size_m=8.0, slump_steps=0, refill_amount=0.35,
        )
        self.assertGreater(float(after_refill[..., 0].min()), min_h + 0.005)
        self.assertLess(float(after_refill[..., 2].max()), float(after_press[..., 2].max()))

    def test_snow_env_spec_12_layers_and_weathering_winter_preset(self):
        self.assertEqual(len(snow_spec.SNOW_LAYER_NAMES), 12)
        cfg = snow_spec.resolve_snow_env_config({"preset": "ARCTIC_ICE_HALO", "layers": {"glints": False}})
        self.assertAlmostEqual(cfg["ice_halo"], 0.95)
        self.assertFalse(cfg["layers"]["glints"])
        self.assertTrue(cfg["layers"]["snowdrifts"])
        self.assertIn("WINTER_SNOWFALL", w_spec.WEATHERING_PRESETS)
        knobs = w_presets.resolve_preset_knobs("WINTER_SNOWFALL")
        self.assertGreater(knobs["snow"], 0.8)
        self.assertGreater(knobs["frost"], 0.4)

    def test_snow_tracks_ctypes_abi_and_backend_enum_lock(self):
        import ctypes
        self.assertEqual(ctypes.sizeof(gpu_sim_v41_bridge._SnowStampC), 48)
        self.assertEqual(gpu_sim_v41_bridge._SnowStampC.radius.offset, 12)
        self.assertEqual(gpu_sim_v41_bridge._SnowStampC.end_xyz.offset, 16)
        self.assertEqual(gpu_sim_v41_bridge._SnowStampC.yaw_rad.offset, 28)
        self.assertEqual(gpu_sim_v41_bridge._SnowStampC.pressure.offset, 32)
        self.assertEqual(ctypes.sizeof(gpu_sim_v41_bridge._SnowTracksDescC), 64)
        self.assertEqual(gpu_sim_v41_bridge._SnowTracksDescC.area_center_xy.offset, 20)
        self.assertEqual(gpu_sim_v41_bridge._SnowTracksDescC.repose_scale.offset, 48)
        self.assertEqual(
            gpu_sim_v41_bridge.BACKEND_NAMES,
            {1: "METAL", 2: "CUDA", 3: "CPU", 4: "HIP", 5: "ONEAPI"},
        )


if __name__ == "__main__":
    unittest.main()
