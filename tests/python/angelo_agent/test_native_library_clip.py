# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Library overlay's scissor is region-local, wherever the 3D view stands in the window. No Blender.

Blender draws a region into its own frame-buffer and copies it to the window (``wm_draw.cc``; ``wm_subwindow.cc`` sets
the scissor to the draw rect less the region's origin). ``library_overlay_draw.Painter.clip`` added the region's
place in the window to its scissor, so in a 3D view right of or above another editor the grid's clip slid off its
tiles (the review of bcf643173f3)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))


class ClipTests(unittest.TestCase):
    def clipped(self, state, rect):
        calls, held = [], {"rect": (0, 0, 800, 600)}
        state_module = types.SimpleNamespace(scissor_test_set=lambda on: calls.append(("test", on)),
                                             scissor_set=lambda *r: (calls.append(("set",) + tuple(r)),
                                                                     held.__setitem__("rect", tuple(r))),
                                             scissor_get=lambda: held["rect"], viewport_get=lambda: (0, 0, 800, 600),
                                             color_mask_set=lambda *m: None, depth_mask_get=lambda: True, depth_mask_set=lambda value: None)
        gpu = types.ModuleType("gpu")
        gpu.state = state_module
        with patch.dict(sys.modules, {"gpu": gpu}):
            from angelo_agent import library_overlay_draw as look, scissor_rect
            with scissor_rect.host():
                painter = look.Painter.__new__(look.Painter)
                painter.clipped = None
                with painter.clip(state, rect):
                    inside, clipped = list(calls), painter.clipped
        return inside, clipped

    def test_the_scissor_ignores_where_the_region_stands(self):
        from angelo_agent import canvas_rtl
        for origin in ((0, 0), (612, 0), (0, 380), (812, 240)):
            with self.subTest(origin=origin):
                calls, clipped = self.clipped({"region_x": origin[0], "region_y": origin[1]}, (40, 60, 500, 300))
                self.assertEqual(calls, [("test", True), ("set",) + tuple(canvas_rtl.scissor(40, 60, 500, 300))])
                self.assertEqual(clipped, (40, 60, 500, 300))


if __name__ == "__main__":
    unittest.main()
