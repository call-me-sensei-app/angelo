# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 3: GPU Dirty-Tile 3D PBR Layer Painter v2."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import time
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    pbr_paint_card as card_mod,
    pbr_paint_spec as spec,
    pbr_udim_stream as udim,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.pbr_paint_v2.engine import (  # noqa: E402
    DirtyTileTracker,
    composite_dirty_tiles_v2,
    evaluate_procedural_layer,
    generate_alpha_stencil,
)
from angelo_agent.studios.pbr_paint_v2.presets import (  # noqa: E402
    ALPHA_STENCILS,
    PROCEDURAL_PATTERNS,
    SMART_MATERIAL_PRESETS_V2,
)

MESH = "obj:" + "b" * 32 + ":0"


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class _FakeSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return card_mod.Snapshot(object_name="HeroHelmet", layer_count=3)

    def apply(self, action, preset, host=None, params=None):
        self.calls.append((action, preset, dict(params or {})))
        return (True, "done", f"Applied {action}", "")


class PbrPaintV2HostTests(unittest.TestCase):
    def test_20_smart_materials_and_v2_schema_validation(self):
        self.assertEqual(len(SMART_MATERIAL_PRESETS_V2), 20)
        self.assertEqual(len(spec.SMART_MATERIAL_PRESETS), 20)
        self.assertIn("HEIGHT_BLEND", spec.PBR_BLEND_MODES)
        for m in ("EDGE_WEAR", "DUST", "GRUNGE", "DRIP"):
            self.assertIn(m, spec.PBR_MASK_SOURCES)
        for p in ("OXIDIZED_COPPER", "SCIFI_PAINTED_ARMOR", "CARRARA_MARBLE", "WEATHERED_OAK"):
            op = validate_operation({
                "kind": "pbr_paint_layer",
                "target": MESH,
                "parameters": {
                    "operation": "APPLY_SMART_MATERIAL",
                    "smart_preset": p,
                    "resolution": 4096,
                    "blend_mode": "HEIGHT_BLEND",
                    "mask_source": "EDGE_WEAR",
                    "triplanar": True,
                    "stencil": "RIVET_BOLT",
                },
            })
            self.assertEqual(op["parameters"]["smart_preset"], p)
            self.assertEqual(op["parameters"]["resolution"], 4096)

    def test_dirty_tile_tracker_and_4k_incremental_latency(self):
        tracker = DirtyTileTracker(tile_size=128)
        tiles = tracker.mark_bbox("Helmet:1001", 10, 10, 180, 140, 4096)
        self.assertEqual(set(tiles), {(0, 0), (1, 0), (0, 1), (1, 1)})
        consumed = tracker.consume("Helmet:1001", 4096)
        self.assertEqual(len(consumed), 4)

        # Warm 4K dirty-tile stroke benchmark: 4 tiles out of 1024!
        rng = np.random.default_rng(7)
        res = 4096
        bufs, _ = tracker.get_or_alloc_buffers("Helmet:1001", res)
        curv = rng.uniform(0.0, 1.0, size=(res, res)).astype(np.float32)
        ao = rng.uniform(0.3, 1.0, size=(res, res)).astype(np.float32)
        world_up = rng.uniform(0.0, 1.0, size=(res, res)).astype(np.float32)
        layers = [
            {"layer_type": "FILL", "blend_mode": "MIX", "mask_source": "NONE", "opacity": 1.0, "visible": True,
             "base_color": [0.42, 0.45, 0.48, 1.0], "roughness": 0.4, "metallic": 0.9, "height_offset": 0.0},
            {"layer_type": "FILL", "blend_mode": "HEIGHT_BLEND", "mask_source": "EDGE_WEAR", "mask_threshold": 0.5,
             "mask_contrast": 2.0, "height_blend_contrast": 0.12, "opacity": 0.8, "visible": True,
             "base_color": [0.82, 0.84, 0.86, 1.0], "roughness": 0.18, "metallic": 0.96, "height_offset": 0.2},
            {"layer_type": "FILL", "blend_mode": "MIX", "mask_source": "DUST", "mask_threshold": 0.6,
             "mask_contrast": 2.0, "opacity": 0.45, "visible": True,
             "base_color": [0.7, 0.68, 0.63, 1.0], "roughness": 0.92, "metallic": 0.0, "height_offset": 0.05},
        ]
        # Warm-up call
        col, rgh, mtl, hgt, nrm, st0 = composite_dirty_tiles_v2(
            res, layers, dirty_tiles=consumed, curv=curv, ao=ao, world_up=world_up, buffers=bufs,
        )
        t0 = time.perf_counter()
        col, rgh, mtl, hgt, nrm, st = composite_dirty_tiles_v2(
            res, layers, dirty_tiles=consumed, curv=curv, ao=ao, world_up=world_up, buffers=bufs,
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st["dirty_tiles"], 4)
        self.assertEqual(st["total_tiles"], 1024)
        self.assertLess(dt_ms, 50.0, f"4K 4-tile dirty composite too slow: {dt_ms:.2f} ms ({st})")
        # Untouched far tile (31, 31) remained untouched default while (0, 0) changed.
        self.assertTrue(np.allclose(col[4000:, 4000:, :], (0.55, 0.55, 0.58), atol=1e-4))
        self.assertGreater(float(np.mean(mtl[:128, :128])), 0.5)

    def test_procedural_patterns_triplanar_and_alpha_stencils(self):
        for pat in PROCEDURAL_PATTERNS:
            arr = evaluate_procedural_layer(pat, 64, scale=5.0, seed=11)
            self.assertEqual(arr.shape, (64, 64))
            self.assertGreater(float(arr.max() - arr.min()), 0.05, f"Pattern {pat} looks flat")

        # Triplanar world-space projection produces valid non-flat output across axes.
        lin = np.linspace(-1.0, 1.0, 64, dtype=np.float32)
        yy, xx = np.meshgrid(lin, lin, indexing="ij")
        wpos = np.stack([xx, yy, np.sin(xx * 2.0)], axis=-1)
        wnrm = np.stack([xx, yy, np.ones_like(xx)], axis=-1)
        tri = evaluate_procedural_layer("WOOD_GRAIN", 64, world_pos=wpos, world_nrm=wnrm, triplanar=True)
        self.assertEqual(tri.shape, (64, 64))
        self.assertGreater(float(tri.max() - tri.min()), 0.1)

        # All 8 alpha stencils generate distinct non-empty brush masks and stamp cleanly onto UDIM buffer.
        buf = np.zeros((128, 128, 4), dtype=np.float32)
        for st_name in ALPHA_STENCILS:
            m = generate_alpha_stencil(st_name, 32, 32, angle_rad=0.35, hardness=0.5)
            self.assertEqual(m.shape, (32, 32))
            self.assertGreater(float(m.max()), 0.25, f"Stencil {st_name} empty")
            rect = udim.dab_elliptical_tile(buf, 0.5, 0.5, (0.9, 0.2, 0.1, 1.0), radius=0.12, stencil=st_name)
            self.assertIsNotNone(rect)
        self.assertGreater(float(buf[..., 3].max()), 0.5)

    def test_pbr_paint_card_v2_tabs_and_controls(self):
        src = _FakeSource()
        card = card_mod.PbrPaintCard(src)
        host = _FakeHost()
        self.assertEqual(len(card_mod.SMART_CHOICES), 20)
        card.act("tex_res", "4096", host)
        card.act("blend_mode", "HEIGHT_BLEND", host)
        card.act("mask_source", "DUST", host)
        card.act("smart_preset", "SCIFI_PAINTED_ARMOR", host)
        card.act("tab_select", "BRUSH", host)
        self.assertEqual(card.active_tab, "BRUSH")
        card.act("stencil", "CRACK_STAMP", host)
        card.act("toggle_triplanar", None, host)
        card.act("paint_brush", None, host)
        self.assertEqual(src.calls[-1][0], "paint_brush")
        self.assertEqual(src.calls[-1][2]["resolution"], 4096)
        self.assertEqual(src.calls[-1][2]["stencil"], "CRACK_STAMP")
        self.assertTrue(src.calls[-1][2]["triplanar"])
        self.assertEqual(src.calls[-1][2]["blend_mode"], "HEIGHT_BLEND")
        self.assertEqual(src.calls[-1][2]["mask_source"], "DUST")


if __name__ == "__main__":
    unittest.main()
