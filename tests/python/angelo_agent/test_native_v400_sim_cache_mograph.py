# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 2: Unified Sim Cache, Whitewater, Animated VDB & 10K MoGraph."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v300_registry as v300,
    action_v400_registry as v400,
    gpu_sim_v40_bridge as v40_gpu,
    mograph_fields_card as mg_card,
    mograph_fields_spec as mg_spec,
    v30_fluids_card as fl_card,
)
from angelo_agent.studios.sim_cache.spec import CACHE_DOMAINS, compute_params_hash  # noqa: E402
from angelo_agent.studios.sim_cache.store import SimCacheStore, format_bytes  # noqa: E402


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class _FakeSource:
    def __init__(self, snap):
        self._snap = snap
        self.calls = []

    def snapshot(self):
        return self._snap

    def apply(self, action, preset, host=None, params=None):
        self.calls.append((action, preset, dict(params or {})))
        return (True, "done", f"Applied {action}", "")


class SimCacheStoreTests(unittest.TestCase):
    def test_format_bytes_and_params_hash_determinism(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2.0 KB")
        self.assertEqual(format_bytes(3 * 1024 * 1024), "3.0 MB")
        h1 = compute_params_hash("SMOKE", {"grid_res": 64, "frames": 24, "buoyancy": 3.5})
        h2 = compute_params_hash("smoke", {"buoyancy": 3.5, "frames": 24, "grid_res": 64})
        h3 = compute_params_hash("SMOKE", {"grid_res": 128, "frames": 24, "buoyancy": 3.5})
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)
        self.assertEqual(len(h1), 16)
        self.assertIn("LIQUID", CACHE_DOMAINS)
        self.assertIn("FRACTURE", CACHE_DOMAINS)

    def test_manifest_inspect_staleness_relocate_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_a = Path(tmp) / "cache_a"
            root_b = Path(tmp) / "cache_b"
            store = SimCacheStore(root_a)

            smoke_dir = store.domain_dir("SMOKE", "Plume01")
            smoke_dir.mkdir(parents=True, exist_ok=True)
            f1 = smoke_dir / "Plume01_0001.vdb"
            f2 = smoke_dir / "Plume01_0002.vdb"
            f1.write_bytes(b"VDB1" * 256)
            f2.write_bytes(b"VDB2" * 256)
            man = store.write_manifest(
                "SMOKE", "Plume01",
                params={"grid_res": 32, "frames": 2},
                frame_files=[f1, f2], frame_start=1, fps=24.0, backend="METAL",
            )
            self.assertEqual(man["frame_count"], 2)
            self.assertEqual(man["total_bytes"], 2048)

            # Matching hash -> fresh.
            rep_ok = store.inspect("SMOKE", expected_hashes={("SMOKE", "Plume01"): man["params_hash"]})
            self.assertEqual(len(rep_ok["entries"]), 1)
            self.assertEqual(rep_ok["stale_count"], 0)
            self.assertEqual(rep_ok["total_bytes"], 2048)

            # Changed parameter hash -> stale.
            rep_stale = store.inspect("SMOKE", expected_hashes={("SMOKE", "Plume01"): "deadbeef00000000"})
            self.assertEqual(rep_stale["stale_count"], 1)
            self.assertTrue(rep_stale["entries"][0]["stale"])

            # Missing frame file on disk -> stale even with matching hash.
            f2.unlink()
            rep_missing = store.inspect("SMOKE", expected_hashes={("SMOKE", "Plume01"): man["params_hash"]})
            self.assertEqual(rep_missing["stale_count"], 1)
            self.assertEqual(rep_missing["entries"][0]["missing_files"], 1)

            # Relocate to root_b cleanly.
            rel = store.relocate(root_b, domain="SMOKE")
            self.assertEqual(rel["moved_domains"], ["SMOKE"])
            self.assertTrue((root_b / "smoke" / "Plume01" / "Plume01_0001.vdb").is_file())
            self.assertFalse((root_a / "smoke").exists())

            # Clear deletes files and reports freed bytes.
            clr = store.clear(domain="SMOKE", sim_name="Plume01")
            self.assertGreaterEqual(clr["freed_bytes"], 1024)
            self.assertEqual(store.inspect("ALL")["total_files"], 0)


class V400RegistryAndCardsTests(unittest.TestCase):
    def test_v400_actions_registered_in_v300_registry_and_work_counts(self):
        for kind in ("sim_cache_manage", "fluid_whitewater_sim", "fluid_vdb_sequence"):
            self.assertIn(kind, v400.V400_SCHEMAS)
            self.assertIn(kind, v300.V300_SCHEMAS)
            self.assertIn(kind, v300.V300_SCENE_KINDS)
            self.assertIsNotNone(v300.v300_work_counts(kind, {}, (10, 10, 10)))

        refs = v300.v300_references({"kind": "fluid_whitewater_sim", "parameters": {"liquid_object": "Angelo_Liquid"}})
        self.assertEqual(refs, ["Angelo_Liquid"])

    def test_v30_fluids_card_sim_and_cache_tabs(self):
        src = _FakeSource(fl_card.Snapshot(mesh_name="Angelo_Liquid", cache_summary="2 cached sims · 4.2 MB · 0 stale"))
        card = fl_card.V30FluidsCard(src)
        host = _FakeHost()

        # Toggle animated VDB sequence and run smoke_sim.
        card.act("toggle_vdb_seq", None, host)
        self.assertTrue(card.vdb_sequence)
        card.act("smoke_sim", None, host)
        self.assertEqual(src.calls[-1][0], "smoke_sim")
        self.assertTrue(src.calls[-1][2]["vdb_sequence"])

        # Whitewater action.
        card.act("whitewater_sim", None, host)
        self.assertEqual(src.calls[-1][0], "whitewater_sim")

        # Switch to Sim Cache tab and exercise inspect, queue bake, clear.
        card.act("tab_select", "CACHE", host)
        self.assertEqual(card.active_tab, "CACHE")
        card.act("toggle_server", None, host)
        card.act("cache_queue_bake", None, host)
        self.assertEqual(src.calls[-1][0], "cache_queue_bake")
        self.assertTrue(src.calls[-1][2]["offload_server"])
        card.act("cache_inspect", None, host)
        card.act("cache_clear", None, host)
        self.assertTrue(card.confirm_clear)
        self.assertEqual(src.calls[-1][0], "cache_inspect")
        card.act("cache_clear", None, host)
        self.assertFalse(card.confirm_clear)
        self.assertEqual(src.calls[-1][0], "cache_clear")

    def test_mograph_10k_spec_and_card_presets(self):
        cloner_props = mg_spec.CLONER_EFFECTOR_SCHEMA["properties"]
        self.assertEqual(cloner_props["count_x"]["maximum"], 512)
        self.assertEqual(cloner_props["count_y"]["maximum"], 512)
        self.assertEqual(cloner_props["count_z"]["maximum"], 128)
        self.assertEqual(cloner_props["total_clones"]["maximum"], 100000)
        for dist in ("SURFACE", "SPLINE_BEAD", "PARTITION"):
            self.assertIn(dist, mg_spec.CLONER_MODES)
        for eff in ("PUSH_APART", "SHADER", "FORMULA"):
            self.assertIn(eff, mg_spec.EFFECTOR_TYPES)
        self.assertIn("OBJECT", mg_spec.FIELD_TYPES)

        src = _FakeSource(mg_card.Snapshot(object_name="Cube", field_count=2))
        card = mg_card.MoGraphFieldsCard(src)
        host = _FakeHost()
        card.act("count_preset", 10000, host)
        self.assertEqual(card.clone_count, 10000)
        card.act("cloner_mode", "SURFACE", host)
        card.act("effector_type", "PUSH_APART", host)
        card.act("field_type", "OBJECT", host)
        card.act("build_cloner", None, host)
        self.assertEqual(src.calls[-1][0], "build_cloner")
        self.assertEqual(src.calls[-1][1], "SURFACE")
        self.assertEqual(src.calls[-1][2]["clone_count"], 10000)
        self.assertEqual(src.calls[-1][2]["effector_type"], "PUSH_APART")


class NativeV400KernelsParityTests(unittest.TestCase):
    def test_whitewater_and_pbr_dirty_tiles_gpu_cpu_parity(self):
        rng = np.random.default_rng(42)
        n = 512
        pos = rng.uniform([-1.0, -1.0, 0.05], [1.0, 1.0, 1.4], size=(n, 3)).astype(np.float32)
        vel = rng.normal(0.0, 1.8, size=(n, 3)).astype(np.float32)
        vel[:, 2] += 0.6

        ww_cpu = v40_gpu.run_whitewater_native(pos, vel, max_whitewater=4096, backend="CPU")
        if ww_cpu is None:
            self.skipTest("bf_intern_angelo_gpu_sim native library not built in this host environment")
        ww_auto = v40_gpu.run_whitewater_native(pos, vel, max_whitewater=4096, backend="AUTO")
        self.assertIsNotNone(ww_auto)
        self.assertGreater(len(ww_cpu[0]), 0)
        self.assertEqual(len(ww_cpu[0]), len(ww_auto[0]))
        for kind_code in (0, 1, 2):
            self.assertEqual(int(np.sum(ww_cpu[2] == kind_code)), int(np.sum(ww_auto[2] == kind_code)))

        # Verify 128x128 dirty-tile PBR kernel parity (CPU vs AUTO) + zero-copy fast path for <32 tiles.
        res = 512
        tiles = np.array([[0, 0], [1, 1]], dtype=np.int32)
        curv = rng.uniform(0.0, 1.0, size=(res, res)).astype(np.float32)
        ao = rng.uniform(0.2, 1.0, size=(res, res)).astype(np.float32)
        layers = [
            {"blend_mode": "MIX", "mask_source": "NONE", "opacity": 1.0, "base_rgb": (0.4, 0.35, 0.3), "roughness": 0.6, "metallic": 0.1, "height_val": 0.4},
            {"blend_mode": "HEIGHT_BLEND", "mask_source": "EDGE_WEAR", "opacity": 0.85, "mask_threshold": 0.45, "mask_contrast": 2.5, "base_rgb": (0.85, 0.86, 0.9), "roughness": 0.22, "metallic": 0.95, "height_val": 0.8, "height_blend_contrast": 0.12},
            {"blend_mode": "MULTIPLY", "mask_source": "GRUNGE", "opacity": 0.5, "mask_threshold": 0.5, "mask_contrast": 2.0, "base_rgb": (0.2, 0.18, 0.15), "roughness": 0.85, "metallic": 0.0, "height_val": 0.35},
        ]
        out_cpu = v40_gpu.run_pbr_dirty_tiles_native(res, tiles, layers, curv_map=curv, ao_map=ao, backend="CPU")
        out_gpu = v40_gpu.run_pbr_dirty_tiles_native(res, tiles, layers, curv_map=curv, ao_map=ao, backend="METAL")
        out_auto = v40_gpu.run_pbr_dirty_tiles_native(res, tiles, layers, curv_map=curv, ao_map=ao, backend="AUTO")
        self.assertIsNotNone(out_cpu)
        self.assertIsNotNone(out_auto)
        # Untouched tile (3, 3) stays zeroed while dirty tile (0, 0) was composited.
        self.assertTrue(np.allclose(out_cpu[0][384:, 384:, :], 0.0))
        self.assertGreater(float(np.mean(out_cpu[0][:128, :128, :])), 0.1)
        self.assertLess(float(np.max(np.abs(out_cpu[0] - out_auto[0]))), 1e-5)
        if out_gpu is not None:
            self.assertLess(float(np.max(np.abs(out_cpu[0] - out_gpu[0]))), 1e-4)
            self.assertLess(float(np.max(np.abs(out_cpu[4] - out_gpu[4]))), 1e-3)


if __name__ == "__main__":
    unittest.main()
