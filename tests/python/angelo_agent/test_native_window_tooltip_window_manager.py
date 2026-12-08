# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Window tooltip contracts for platform calls the GUI fixture cannot force."""

import suite_isolation  # noqa: F401  First: no real provider login.

import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "source/blender"


class WindowTooltipWindowManagerTests(unittest.TestCase):
    def test_external_drop_cursor_refresh_is_tagged_before_enqueue(self):
        window = (SOURCE / "windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        drop = window.split("case GHOST_kEventDraggingDropDone: {", 1)[1]
        refresh, drop_event = drop.split("event.type = EVT_DROP;", 1)
        self.assertIn("event.type = MOUSEMOVE;", refresh)
        self.assertLess(refresh.index("event.flag = WM_EVENT_CURSOR_REFRESH;"),
                        refresh.index("WM_event_add(win, &event);"))
        self.assertIn("event.flag = eWM_EventFlag(0);", drop_event.split("WM_event_add(win, &event);", 1)[0])

    def test_tooltip_resize_returns_the_window_backends_status(self):
        wm_api = (SOURCE / "makesrna/intern/rna_wm_api.cc").read_text(encoding="utf-8")
        resize = wm_api.split("static bool rna_Window_tooltip_resize_simulate(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("return wm_window_set_size(win, width, height);", resize)
        window = (SOURCE / "windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        set_size = window.split("bool wm_window_set_size(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("return ghost_window->setClientSize(width, height) == GHOST_kSuccess;", set_size)


if __name__ == "__main__":
    unittest.main()
