# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Multi-Pass 3D Blockout Reference Video Guide specs, passes, and card UI (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.blockout_video_card import BlockoutGuideCard, Snapshot  # noqa: E402
from angelo_agent.blockout_video_spec import (  # noqa: E402
    BLOCKOUT_PASSES,
    BLOCKOUT_PRESETS,
    plan_blockout_manifest,
    resolve_passes,
)
from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from unittest import mock  # noqa: E402

from test_native_cloth_refit import VIEW  # noqa: E402

try:
    import numpy as np
    from angelo_agent import blockout_video_passes as vp
except ImportError:
    np = None
    vp = None

SCENE = "scn:" + "a" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeBlockoutSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return Snapshot(camera_name="MainCam", frame_start=1, frame_end=24, fps=24, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, value, opts, _host=None):
        self.calls.append((action, value, opts))
        return (True, "success", f"Exported {len(opts['passes'])} passes", "")


class BlockoutSpecAndCardTests(unittest.TestCase):
    def test_explicit_worker_device_is_optional_and_validated(self):
        self.assertEqual(plan_blockout_manifest({})["cycles_device"], "SCENE")
        for name in ("CPU", "GPU"):
            self.assertEqual(plan_blockout_manifest({"cycles_device": name})["cycles_device"], name)
        with self.assertRaisesRegex(ValueError, "cycles_device"):
            plan_blockout_manifest({"cycles_device": "invalid"})

    def test_schema_and_validation(self):
        op = validate_operation({
            "kind": "blockout_video_render",
            "target": SCENE,
            "parameters": {"preset": "VIDEO_GEN_4PASS", "camera_move": "ORBIT", "width": 640, "height": 360},
        })
        self.assertEqual(op["target"], SCENE)
        self.assertEqual(tuple(op["parameters"]["passes"]), BLOCKOUT_PRESETS["VIDEO_GEN_4PASS"])
        self.assertEqual(resolve_passes("ANIME_LINE_CONTROL"), BLOCKOUT_PRESETS["ANIME_LINE_CONTROL"])

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "blockout_video_render",
                "target": SCENE,
                "parameters": {"frame_start": 10, "frame_end": 4},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "blockout_video_render",
                "target": SCENE,
                "parameters": {"depth_near": 5.0, "depth_far": 2.0},
            })
        with self.assertRaises(ValueError):
            resolve_passes("CUSTOM", ["NOT_A_PASS"])

        plan = plan_blockout_manifest({"preset": "VIDEO_GEN_5PASS", "camera_move": "DOLLY"}, 1, 12, 24)
        self.assertEqual(tuple(plan["passes"]), BLOCKOUT_PRESETS["VIDEO_GEN_5PASS"])
        self.assertEqual(plan["frame_count"], 12)
        cel_plan = plan_blockout_manifest({"preset": "COLOR_CLAY_CEL"}, 1, 6, 24)
        self.assertEqual(tuple(cel_plan["passes"]), BLOCKOUT_PRESETS["COLOR_CLAY_CEL"])

    def test_card_layout_ltr_and_rtl(self):
        src = FakeBlockoutSource()
        card = BlockoutGuideCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
                self.assertGreater(plan.card[3], 150)
        card.act("preset", "CLAY_AND_DEPTH", host)
        self.assertEqual(card.passes, set(BLOCKOUT_PRESETS["CLAY_AND_DEPTH"]))
        card.act("export", None, host)
        self.assertEqual(len(src.calls), 1)
        self.assertIsNotNone(card.status)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


@unittest.skipIf(np is None, "numpy unavailable in host interpreter")
class BlockoutPassesMathTests(unittest.TestCase):
    def test_depth_bounds_normals_and_edges(self):
        d1 = np.full((32, 32), 1e10, dtype=np.float32)
        d1[8:24, 8:24] = 4.0
        d1[10:18, 10:18] = 2.0
        near, far = vp.compute_global_depth_bounds([d1])
        self.assertLess(near, 2.0)
        self.assertGreater(far, 4.0)

        d_rgb = vp.normalize_linear_depth(d1, near, far, invert=True)
        # Background zeroed, closer rect brighter than further rect
        self.assertAlmostEqual(float(d_rgb[0, 0, 0]), 0.0, places=4)
        self.assertGreater(float(d_rgb[12, 12, 0]), float(d_rgb[20, 20, 0]))

        # Camera rotated +90 deg around Z: world +X becomes camera +Z (or check identity vs yawed)
        world_n = np.zeros((32, 32, 3), dtype=np.float32)
        world_n[8:24, 8:24] = (0.0, 0.0, 1.0)
        cam_rot = np.eye(3, dtype=np.float32)
        cam_n = vp.world_normals_to_camera_space(world_n, cam_rot, depth_hw=d1)
        self.assertAlmostEqual(float(cam_n[12, 12, 0]), 0.5, places=4)
        self.assertAlmostEqual(float(cam_n[12, 12, 1]), 0.5, places=4)
        self.assertAlmostEqual(float(cam_n[12, 12, 2]), 1.0, places=4)
        self.assertAlmostEqual(float(cam_n[0, 0, 2]), 0.0, places=4)

        idx = np.zeros((32, 32), dtype=np.float32)
        idx[8:24, 8:24] = 1.0
        idx[10:18, 10:18] = 2.0
        pal = vp.assign_id_palette(["Char", "Prop"])
        self.assertEqual(len(pal), 2)
        self.assertNotEqual(pal["Char"]["color"], pal["Prop"]["color"])

        edges = vp.compute_crisp_edge_map(d1, cam_n, index_hw=idx, near=near, far=far, threshold=0.18, invert=True)
        # Edge present along silhouette border and object boundary, zero in sky corner
        self.assertGreater(float(edges[8, 8, 0]), 0.7)
        self.assertGreater(float(edges[10, 10, 0]), 0.7)
        self.assertAlmostEqual(float(edges[1, 1, 0]), 0.0, places=4)


if __name__ == "__main__":
    unittest.main()
