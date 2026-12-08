# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's chips and its notices' actions never reach past the card, and a closed card's cover never outlives an
agent script (the break-it reviews of card-rtl-corner 1d7aaec1bc0 N2/N3 and e959718f024 N5).

``card_room.fit_labels`` cut only ``buttons()`` and disclosures; a chip's label and a notice action's label kept
their whole width in a narrowed card (240 px at the narrowest), in a long translation reaching past its edge. They
are cut with "…" in reading order too (``ui_kit_status._capped``). A cover clear refused while an agent script runs
(``GUARD.cover`` raises SCRIPT_RUNS) is tried again from a timer once it ends.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_host_input, ui_kit_status  # noqa: E402

LONG = "Wartet auf Ihre Bestätigung der Änderungen"   # A long German label: wider than a narrow card.


class View:
    """Measures text as 6 px a character at size 10, scaled by size: enough for widths, no fonts."""
    _font = _mono = 0

    def measure(self, text, size, font):
        return len(text) * 0.6 * size

    def wrap(self, text, width, size, font):   # One line: the notice's title and body are not what is checked.
        return [(text, None)]


class CapTests(unittest.TestCase):
    def test_a_chip_wider_than_its_room_is_cut_to_fit(self):
        view, scale, room = View(), 1.0, 160.0
        label = ui_kit_status.chip_label(view, "running", scale, LONG, room)
        width, _height = ui_kit_status.chip_size(view, "running", scale, label)
        self.assertLessEqual(width, room + 0.5)
        self.assertTrue(label.endswith("…"), label)
        self.assertEqual(ui_kit_status.chip_label(view, "running", scale, "Done", room), "Done", "a short one stays")
        self.assertEqual(ui_kit_status.chip_label(view, "running", scale, LONG), LONG, "no room given: whole")

    def test_a_notice_action_never_reaches_past_the_notice(self):
        view, width = View(), 240.0
        _height, hits = ui_kit_status.notice(view, 0, 0, width, 1.0, draw=False, title="Title",
                                             actions=(("ok", None, LONG, "primary"),))
        (x, _y, w, _h), _action, _value = hits[0]
        self.assertLessEqual(x + w, width - 14 + 0.5, "inside the notice's padding")

    def test_the_builders_chips_are_cut_to_the_cards_inner_width(self):
        from angelo_agent import ui_kit_builder
        builder = SimpleNamespace(view=View(), s=1.0, pad=16.0, inner=120.0, y=0.0, items=[], hits=[], focus=[])
        ui_kit_builder.KitBuilder.chips(builder, [("running", LONG), ("done", "Done")])
        for item in builder.items:
            self.assertLessEqual(item[2] + item[4], builder.pad + builder.inner + 0.5, item)
        builder.items, builder.y = [], 0.0
        builder.kit = lambda name, height, params, x=None, width=None: builder.items.append((name, x, width, params))
        ui_kit_builder.KitBuilder.chip(builder, "running", LONG)
        self.assertLessEqual(builder.items[0][2], builder.inner + 0.5)


class CoverTests(unittest.TestCase):
    def test_a_cover_clear_refused_under_a_script_is_done_once_the_script_ends(self):
        from angelo_agent import grant_guard
        calls, timers, script = [], [], [True]

        def cover(window, name, rect, region):
            calls.append((window, name, rect, region))
            if script[0]:
                raise PermissionError("SCRIPT_RUNS")
        authority = SimpleNamespace(available=lambda: True, GUARD=SimpleNamespace(cover=cover))
        region = SimpleNamespace(as_pointer=lambda: 2, session_uid=12)
        area = SimpleNamespace(regions=[region])
        window = SimpleNamespace(as_pointer=lambda: 1, session_uid=11, screen=SimpleNamespace(areas=[area]))
        bpy = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(
            register=lambda f, first_interval: timers.append(f))),
            context=SimpleNamespace(window_manager=SimpleNamespace(windows=[window])))
        with mock.patch.dict(sys.modules, {"bpy": bpy}), \
                mock.patch.object(grant_guard, "_authority", lambda: authority):
            card_host_input._cover(window, region, None)
            self.assertEqual(len(timers), 1, "refused under the script: tried again from a timer")
            self.assertEqual(timers[0](), 0.25, "still under the script: again shortly")
            script[0] = False
            self.assertIsNone(timers[0](), "cleared once the script ended")
            card_host_input._cover(window, region, (0, 0, 10, 10))
            self.assertEqual(calls[-2], (1, "card", None, 2))
            self.assertEqual(len(timers), 1, "a cover set is never retried")
            # The script closed the card's region, and a new region took its address: nothing is cleared there.
            script[0], before = True, len(calls)
            card_host_input._cover(window, region, None)
            area.regions = [SimpleNamespace(as_pointer=lambda: 2, session_uid=13)]
            self.assertIsNone(timers[1](), "its region is gone: C dropped the cover with it")
            self.assertEqual(len(calls), before + 1, "no cover call for the region now at that address")


if __name__ == "__main__":
    unittest.main()
