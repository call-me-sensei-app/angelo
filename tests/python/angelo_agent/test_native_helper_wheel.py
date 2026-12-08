# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Quick Helpers wheel's contents and geometry (``helper_wheel_spec``), without Blender.

Contract: doc/angelo/helpers.rst. Every wheel is well formed (at most eight choices, unique ids, each runs an operator
or opens a wheel, every wheel reachable from the first, what each choice needs is a known need); a pointer toward a
pill's middle picks that pill and the dead zone picks nothing; the first choice is straight up and the rest go
clockwise. In every language Angelo ships, measured with the canvas font's advances and the real catalogues, at UI
scales 1 and 2, no two pills touch, none covers the hub, and the radial and compact layouts keep their choices and hint inside a small 3D view.
Each label is a translatable message (``n_``). Shift+Q is the wheel's key, over the 3D view only.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import helper_wheel_layout as layout, helper_wheel_spec as spec, shortcuts  # noqa: E402
from i18n import languages, po  # noqa: E402

ADVANCES = json.loads((HERE / "fixtures/menu_font_advances.json").read_text(encoding="utf-8"))["advances"]
REGION = (640, 420)   # A small 3D view: a laptop split with the chat beside it.


def advance(character):
    found = ADVANCES.get(format(ord(character), "x"))
    if found is not None:
        return found
    if 0xAC00 <= ord(character) <= 0xD7AF:
        return ADVANCES["hangul"]
    import unicodedata
    if unicodedata.combining(character) or unicodedata.category(character) in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(character) in ("W", "F"):
        return ADVANCES["han"]
    return 650


def catalogue(code):
    path = ROOT / "locale/angelo/po" / ("%s.po" % languages.BY_CODE[code].po)
    if not path.exists() or path.read_bytes().startswith(b"version https://git-lfs"):
        return {}
    _header, entries = po.read(str(path))
    return {entry.id: entry.str for entry in entries if entry.str and not entry.obsolete and not entry.ctxt}


def measurer(table):
    def measure(label, size):
        text = table.get(label, label)
        return sum(math.ceil(size * advance(c) / 1000) for c in text)
    return measure


def overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def distance_to_rect(point, rect):
    x, y, w, h = rect
    dx = max(x - point[0], 0, point[0] - (x + w))
    dy = max(y - point[1], 0, point[1] - (y + h))
    return math.hypot(dx, dy)


class ContentsTests(unittest.TestCase):
    def test_every_wheel_is_well_formed(self):
        self.assertEqual(spec.check(), [])

    def test_the_root_wheel_holds_the_helpers(self):
        ids = [choice.id for choice in spec.WHEELS[spec.ROOT].choices]
        self.assertEqual(ids[:2], ["focus", "set_down"])
        self.assertIn("tidy_mesh", ids)

    def test_needs(self):
        self.assertTrue(spec.satisfied(None, 0, False))
        self.assertFalse(spec.satisfied("selected", 0, False))
        self.assertFalse(spec.satisfied("two", 2, False))
        self.assertTrue(spec.satisfied("two", 2, True))

    def test_labels_are_translatable(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/helper_wheel_spec.py").read_text(encoding="utf-8")
        for wheel in spec.WHEELS.values():
            for label in [wheel.title] + [choice.label for choice in wheel.choices]:
                self.assertIn('n_("%s")' % label, source)


class HintTests(unittest.TestCase):
    def test_every_need_has_a_reason_and_texts_are_translatable(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/helper_wheel_spec.py").read_text(encoding="utf-8")
        for need in spec.NEEDS[1:]:
            self.assertIn(need, spec.REASONS)
        for text in list(spec.REASONS.values()) + [spec.HOW, spec.COMPACT_HOW, spec.TOO_SMALL, spec.OPENS] + [
                c.hint for w in spec.WHEELS.values() for c in w.choices if c.hint]:
            self.assertIn('n_("%s")' % text, source)

    def test_keyboard_walks_the_ring(self):
        self.assertEqual(spec.step(None, 8, 1), 0)
        self.assertEqual(spec.step(None, 8, -1), 7)
        self.assertEqual(spec.step(7, 8, 1), 0)
        self.assertEqual(spec.step(0, 6, -1), 5)


class GeometryTests(unittest.TestCase):
    def test_layout_holds_choices_and_hint_between_viewport_bars(self):
        root = spec.WHEELS[spec.ROOT]
        view = layout.place(root, (320, 60), 1.0, measurer({}), (0, 120, 640, 380))
        self.assertIsNotNone(view)
        self.assertGreaterEqual(min(p.rect[1] for p in view["pills"]), 120)
        self.assertLessEqual(max(p.rect[1] + p.rect[3] for p in view["pills"]), 380)
        self.assertTrue(120 < view["hint_edge"] < 380)

    def test_a_short_viewport_uses_all_compact_choices_or_a_refusal_hint(self):
        root = spec.WHEELS[spec.ROOT]
        view = layout.place(root, (20, 20), 1.0, measurer({}), (0, 0, 455, 112))
        self.assertEqual(view["layout"], "compact")
        self.assertEqual(len(view["pills"]), 8)
        self.assertGreater(view["hint_edge"], 0)
        for pill in view["pills"]:
            x, y, w, h = pill.rect
            self.assertTrue(0 <= x < x + w <= 455 and 0 <= y < y + h <= 112, pill)
            self.assertEqual(layout.pick(view, (x + w / 2, y + h / 2)), pill.index)
        narrow = layout.place(root, (0, 0), 1.0, measurer({}), (0, 0, 75, 71))
        self.assertEqual(narrow["layout"], "refusal")
        self.assertEqual(narrow["pills"], [])
        self.assertIsNone(layout.place(root, (0, 0), 1.0, measurer({}), (0, 0, 20, 20)))

    def test_first_up_then_clockwise(self):
        self.assertAlmostEqual(spec.direction(0, 8), math.pi / 2)
        self.assertAlmostEqual(spec.direction(2, 8), 0.0)   # Right.
        self.assertAlmostEqual(spec.direction(4, 8), -math.pi / 2)   # Down.

    def test_picks_inside_the_drawn_pill_and_ignores_empty_space(self):
        wheel = spec.WHEELS[spec.ROOT]
        for scale in (1.0, 2.0):
            state = layout.place(wheel, (450, 525), scale, measurer({}), (0, 0, 900, 1050))
            cx, cy = state["centre"]
            self.assertEqual(state["layout"], "radial")
            for progress in (0.0, 0.4, 1.0):
                self.assertIsNone(layout.pick(state, (cx, cy - 60 * state["scale"]), progress))
                self.assertTrue(layout.over_hub(state, (cx, cy), progress))
                for pill in state["pills"]:
                    x, y, w, h = layout.pill_rect(state, pill, progress)
                    self.assertEqual(layout.pick(state, (x + w / 2, y + h / 2), progress), pill.index)
                    self.assertNotEqual(layout.pick(state, (x + w, y + h / 2), progress), pill.index)

    def test_every_language_and_scale(self):
        codes = ["en_US"] + [language.code for language in languages.LANGUAGES]
        for code in codes:
            table = {} if code == "en_US" else catalogue(code)
            measure = measurer(table)
            for scale in (1.0, 2.0):
                for wheel in spec.WHEELS.values():
                    with self.subTest(language=code, scale=scale, wheel=wheel.id):
                        centre = (REGION[0] * scale / 2, REGION[1] * scale / 2)
                        pills = spec.layout(wheel, centre, scale, measure)
                        for i, a in enumerate(pills):
                            self.assertGreater(distance_to_rect(centre, a.rect), spec.HUB * scale / 2 + 4 * scale)
                            for b in pills[i + 1:]:
                                self.assertFalse(overlaps(a.rect, b.rect), (wheel.choices[a.index].id,
                                                                            wheel.choices[b.index].id))
                            middle = (a.rect[0] + a.rect[2] / 2, a.rect[1] + a.rect[3] / 2)
                            state = {"centre": centre, "pills": pills, "layout": "radial"}
                            self.assertEqual(layout.pick(state, middle), a.index,
                                             wheel.choices[a.index].id)


class ShortcutTests(unittest.TestCase):
    def test_shift_q_over_the_3d_view(self):
        self.assertEqual(shortcuts.HELPER_WHEEL.idname, "angelo.helper_wheel")
        self.assertEqual((shortcuts.HELPER_WHEEL.keymap, shortcuts.HELPER_WHEEL.space_type), ("3D View", 'VIEW_3D'))
        self.assertEqual(shortcuts.HELPER_WHEEL.chord, {"type": 'Q', "shift": True})

    def test_registered_in_the_addon_keyconfig_never_in_c(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/helpers_ui.py").read_text(encoding="utf-8")
        self.assertIn("keyconfigs.addon", source)
        self.assertIn("shortcuts.add(keyconfig, shortcuts.HELPER_WHEEL)", source)


if __name__ == "__main__":
    unittest.main()
