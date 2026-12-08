# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Wayland window's surface-local state held back with a configure's ACK goes out whole when the ACK does: the
buffer scale always, a viewport's destination too (GHOST_WindowWayland.cc). A viewport made while an ACK was held sets
the buffer scale to 1 and holds that; sending only the destination left the surface at its old integer scale under the
viewport, an ``invalid_size`` buffer on compositors that check it, which ends the connection (r2 review SHOULD-4).

Source-level: lane D's wltrace step proves the held ACK on the GPUs; this keeps the release whole in builds no step runs.
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WINDOW = ROOT / "intern/ghost/intern/GHOST_WindowWayland.cc"


def _function(source, signature):
    start = source.index(signature)
    body = source.index("{", start)
    depth, i = 0, body
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[body:i + 1]
        i += 1


class HeldSurfaceState(unittest.TestCase):
    def setUp(self):
        self.source = re.sub(r"/\*.*?\*/", "", WINDOW.read_text(encoding="utf-8"), flags=re.S)

    def test_the_release_sends_the_buffer_scale_whether_or_not_a_viewport_exists(self):
        send = _function(self.source, "static void gwl_window_surface_state_send(GWL_Window *win)\n{")
        scale = send.index("gwl_window_buffer_scale_send(win);")
        viewport = send.index("if (win->wp.viewport)")
        self.assertLess(scale, viewport, "the buffer scale must not sit in a branch the viewport skips")
        self.assertNotRegex(send[:scale], r"\bif\b|\belse\b")

    def test_the_hold_is_cleared_before_the_state_goes_out(self):
        release = _function(self.source, "static void gwl_window_ack_configure_held_send(GWL_Window *win)")
        self.assertLess(release.index("decor.ack_on_present = {};"), release.index("gwl_window_surface_state_send(win)"))

    def test_the_frame_update_keeps_its_own_comment(self):
        raw = WINDOW.read_text(encoding="utf-8")
        update = raw.index("static void gwl_window_frame_update_from_pending_no_lock(GWL_Window *win)")
        self.assertIn("Update the window's #GWL_WindowFrame.", raw[raw.rindex("/**", 0, update):update])


if __name__ == "__main__":
    unittest.main()
