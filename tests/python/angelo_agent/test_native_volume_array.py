# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Volume Builder SDF, Parametric Array, Metric UV & 2.5D Snap (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_kit as kit, ui_text, volume_array_card, volume_array_spec as spec  # noqa: E402
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class VolumeArraySpecTests(unittest.TestCase):
    def test_parametric_array_modes_and_determinism(self):
        grid = spec.generate_array_transforms("GRID", count=3, count_y=2, count_z=2, spacing=(1.0, 2.0, 0.5))
        self.assertEqual(len(grid), 12)
        self.assertEqual(grid[-1][0], (2.0, 2.0, 0.5))

        rad = spec.generate_array_transforms("RADIAL", count=8, radius=2.0)
        self.assertEqual(len(rad), 8)
        for pos, _rot, _scl in rad:
            self.assertAlmostEqual(math.hypot(pos[0], pos[1]), 2.0, places=5)

        phy1 = spec.generate_array_transforms("PHYLLOTAXIS", count=20, radius=1.5, jitter_scale=0.2, seed=77)
        phy2 = spec.generate_array_transforms("PHYLLOTAXIS", count=20, radius=1.5, jitter_scale=0.2, seed=77)
        self.assertEqual(phy1, phy2)
        self.assertAlmostEqual(math.hypot(phy1[-1][0][0], phy1[-1][0][1]), 1.5, places=5)

        spl = spec.generate_array_transforms(
            "SPLINE", count=5, spline_points=[(0, 0, 0), (2, 0, 0), (4, 0, 0)], align_to_tangent=True,
        )
        self.assertEqual(len(spl), 5)
        self.assertAlmostEqual(spl[2][0][0], 2.0, places=5)
        self.assertAlmostEqual(spl[2][1][2], 0.0, places=5)

    def test_metric_uv_scale_and_25d_snap(self):
        # 4 m^2 mesh currently spanning 1.0 UV^2 => at tile_size=1.0m, UV must scale by 2.0x; at 0.5m, by 4.0x
        self.assertAlmostEqual(spec.compute_metric_uv_scale_factor([2.0, 2.0], [0.5, 0.5], 1.0), 2.0, places=5)
        self.assertAlmostEqual(spec.compute_metric_uv_scale_factor([2.0, 2.0], [0.5, 0.5], 0.5), 4.0, places=5)

        self.assertEqual(spec.snap_25d_project((1.0, 2.0, 9.0), (4.0, 5.0, 0.0), "XY"), (4.0, 5.0, 9.0))
        self.assertEqual(spec.snap_25d_project((1.0, 2.0, 9.0), (4.0, 5.0, 0.0), "XZ"), (4.0, 2.0, 0.0))
        self.assertEqual(spec.snap_25d_project((1.0, 2.0, 9.0), (4.0, 5.0, 0.0), "YZ"), (1.0, 5.0, 0.0))

    def test_schemas_validation_and_learn_routes(self):
        for k in ("volume_sdf_build", "parametric_array_build", "uv_real_world_scale"):
            self.assertIn(k, ACTION_SCHEMAS)

        op_sdf = validate_operation({
            "kind": "volume_sdf_build", "target": "o1",
            "parameters": {"operation": "DIFFERENCE", "operand": "o2", "dilate_mm": 5.0},
        })
        self.assertIn("o2", affected_references(op_sdf))

        op_arr = validate_operation({
            "kind": "parametric_array_build", "target": "o1",
            "parameters": {"mode": "SPLINE", "count": 10, "source": "o3", "non_destructive": True},
        })
        self.assertIn("o3", affected_references(op_arr))
        self.assertTrue(op_arr["parameters"]["non_destructive"])

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "parametric_array_build", "target": "o1",
                "parameters": {"mode": "GRID", "count": 64, "count_y": 16, "count_z": 4},
            })

        for k, p in (
            ("volume_sdf_build", {"operation": "UNION"}),
            ("parametric_array_build", {"mode": "RADIAL"}),
            ("uv_real_world_scale", {"tile_size_m": 1.0}),
        ):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)
            self.assertEqual(r.routes[0].angelo_path[0], "+")


class VolumeArrayCardTests(unittest.TestCase):
    def test_card_ltr_rtl_and_actions(self):
        calls = []
        snap = volume_array_card.Snapshot(mesh_name="CubeA", other_name="CubeB")
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, opts, host: (calls.append((action, opts)) or True, "success", action, ""),
        )
        card = volume_array_card.VolumeArrayCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 640)
        card.act("sdf_op", "DIFFERENCE", host)
        self.assertTrue(card.sdf_live)
        card.act("build_sdf", None, host)
        self.assertTrue(calls[-1][1]["sdf_live"])
        self.assertFalse(calls[-1][1]["bake_mesh"])
        card.act("toggle_sdf_live", None, host)
        self.assertFalse(card.sdf_live)
        card.act("build_sdf", None, host)
        self.assertFalse(calls[-1][1]["sdf_live"])
        self.assertTrue(calls[-1][1]["bake_mesh"])
        card.act("toggle_array", None, host)
        self.assertTrue(card.non_destructive)
        card.act("array_mode", "PHYLLOTAXIS", host)
        card.act("build_array", None, host)
        card.act("toggle_uv", None, host)
        card.act("toggle_real_world_uv", None, host)
        card.act("uv_1m", None, host)
        card.act("snap_plane", "XZ", host)
        card.act("snap_25d", None, host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(len(calls), 6)


if __name__ == "__main__":
    unittest.main()
