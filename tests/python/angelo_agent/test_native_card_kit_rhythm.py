# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's vertical rhythm (card_kit_rhythm): the kit tops the space between two emitters up to a floor by what they
are, so a label hugs its control and the next group stands clear (4.1.0: "WTF are they so crunched up together").

No Blender here: the notice cards' fake view measures text at a fixed width per character.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, card_kit_rhythm as rhythm, ui_tokens as tk  # noqa: E402
from test_native_notice_cards import VIEW  # noqa: E402

EPS = 1e-6


def builder(scale=1.0):
    return kit.Builder(VIEW, scale, 380 * scale, kit.UiState(), padding=16)


def tops(b, kind):
    """Card-relative tops of the items of ``kind`` (``text`` lines, or a ``kit`` component's name)."""
    if kind in ("text", "button", "disclosure", "rule", "checkbox"):
        index = 3 if kind == "text" else 2
        return [item[index] for item in b.items if item[0] == kind]
    return [item[3] for item in b.items if item[0] == "kit" and item[1] == kind]


class FloorTests(unittest.TestCase):
    def test_proximity_says_what_belongs_together(self):
        f = rhythm.floor
        self.assertLess(f("label", "control"), f("control", "control"))     # A label hugs what it names...
        self.assertLess(f("control", "control"), f("control", "label"))     # ...and the next group stands clear.
        self.assertGreaterEqual(f("strip", "label"), tk.GAP_GROUP)          # A tab bar or status strip breathes.
        self.assertGreaterEqual(f("control", "strip"), tk.GAP_GROUP)
        self.assertGreater(f("control", "disclosure"), f("disclosure", "control"))   # A header owns what follows.
        self.assertGreaterEqual(f("folded", "label"), tk.GAP_GROUP)        # A folded header owns nothing below it.
        self.assertEqual(f("list", "list"), 0)                             # A list's rows tile.
        self.assertEqual(f("text", "text"), 0)                             # A passage keeps its own leading.
        self.assertEqual(f(None, "control"), 0)

    def test_labels_are_told_from_hints(self):
        self.assertEqual(rhythm.paragraph_kind(11.5, tk.MUTED), "label")
        self.assertEqual(rhythm.paragraph_kind(12.5, None), "label")           # A card's own _label at leading 1.5.
        self.assertEqual(rhythm.paragraph_kind(11.5, tk.MUTED, single=False), "text")   # A description, a hint.
        self.assertEqual(rhythm.paragraph_kind(13.5, tk.MUTED), "text")
        self.assertEqual(rhythm.paragraph_kind(11.5, tk.TEXT), "text")
        self.assertEqual(rhythm.paragraph_kind(13.5, tk.TEXT), "title")               # An in-card sub-section title.
        self.assertEqual(rhythm.paragraph_kind(13.5, tk.TEXT, single=False), "text")
        self.assertEqual(rhythm.paragraph_kind(13.5, tk.TEXT, indent=True), "text")
        self.assertEqual(rhythm.paragraph_kind(11.5, tk.MUTED, indent=True, prev="control"), "caption")
        self.assertEqual(rhythm.paragraph_kind(11.5, tk.MUTED, role="caption"), "caption")
        b = builder()   # Indented by a hair (x = pad + 2): still a label, never glued under the control above.
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.paragraph("Width", 12.5, x=b.pad + 2)
        self.assertAlmostEqual(tops(b, "text")[0], b.pad + 24 + tk.GAP_GROUP)

    def test_two_bars_of_one_choice_keep_a_rows_rhythm(self):
        b = builder()
        b.segmented("tint", [("A", "A"), ("B", "B")], "A", width=b.inner)
        b.segmented("tint", [("C", "C"), ("D", "D")], "A", width=b.inner)
        b.chips([("done", "Ready")])
        first, second = tops(b, "segmented")
        self.assertAlmostEqual(second - (first + tk.SEGMENTED_HEIGHT), tk.GAP_ROW)
        self.assertAlmostEqual(tops(b, "chip")[0] - (second + tk.SEGMENTED_HEIGHT), tk.GAP_STRIP)


class FlowTests(unittest.TestCase):
    def jiggle(self, scale):
        """The Jiggle tab's crunched flow (gaps of 2-3 px) as the card authors it."""
        b = builder(scale)
        b.disclosure("toggle", "Poses, Jiggle, Rig & Traversal", True, size=12.5)
        b.gap(3)
        b.segmented("tab", [("P", "Poses"), ("J", "Jiggle")], "J", width=b.inner)
        b.gap(3)
        b.chips([("done", "Mode: MESH")])
        b.gap(3)
        b.paragraph("Regions", 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.buttons([("breast", None, "Breast", "selected", True)], align="left", height=24)
        b.gap(3)
        b.paragraph("Feel Preset", 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.buttons([("preset", "F", "Firm", "secondary", True)], align="left", height=24)
        return b

    def test_the_crunched_jiggle_flow_breathes(self):
        b, s = self.jiggle(1.0), 1.0
        disclosure, = tops(b, "disclosure")
        tab, = tops(b, "segmented")
        chip, = tops(b, "chip")
        regions, preset = tops(b, "text")
        breast, firm = tops(b, "button")
        line = 11.5 * 1.15 * s
        self.assertAlmostEqual(tab - (disclosure + 12.5 * 1.7), tk.GAP_HEADER)
        self.assertAlmostEqual(chip - (tab + tk.SEGMENTED_HEIGHT), tk.GAP_STRIP)
        self.assertAlmostEqual(regions - (chip + tk.CHIP_HEIGHT), tk.GAP_GROUP)
        self.assertAlmostEqual(breast - (regions + line), tk.GAP_LABEL)
        self.assertAlmostEqual(preset - (breast + 24), tk.GAP_GROUP)
        self.assertAlmostEqual(firm - (preset + line), tk.GAP_LABEL)

    def test_the_rhythm_scales_with_the_interface(self):
        one, two = self.jiggle(1.0), self.jiggle(2.0)
        for (a, b) in zip(one.items, two.items):
            self.assertAlmostEqual(a[3 if a[0] in ("text", "kit") else 2] * 2, b[3 if b[0] in ("text", "kit") else 2])

    def test_hits_are_where_controls_are_drawn(self):
        b = self.jiggle(1.5)
        drawn = {(item[7], item[8]): item[1:5] for item in b.items if item[0] == "button"}
        for x, y, w, h, action, value in b.hits:
            if (action, value) in drawn:
                self.assertEqual((x, y, w, h), drawn[(action, value)])

    def test_a_larger_authored_gap_stands_and_nothing_moves_up(self):
        b = builder()
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.gap(30)
        b.paragraph("Label", 11.5, kit.MUTED, leading=1.2)
        self.assertAlmostEqual(tops(b, "text")[0], b.pad + 24 + 30)
        b.gap(-6)   # An intended overlap: no floor undoes it.
        before = b.y
        b.buttons([("b", None, "B", "secondary", True)], align="left", height=24)
        self.assertAlmostEqual(tops(b, "button")[-1], before)

    def test_exact_gap_turns_the_floor_off(self):
        b = builder()
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.gap(2, exact=True)
        b.paragraph("Label", 11.5, kit.MUTED, leading=1.2)
        self.assertAlmostEqual(tops(b, "text")[0], b.pad + 26)

    def test_a_label_and_its_control_side_by_side_stay_level(self):
        b = builder()
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.gap(2)
        top = b.y
        b.paragraph("Space", 11.5, kit.MUTED, x=b.pad, width=80, leading=1.2)
        b.y = top
        b.segmented("space", [("W", "World"), ("L", "Local")], "W", x=b.pad + 90, width=200)
        self.assertAlmostEqual(tops(b, "text")[0], tops(b, "segmented")[0])
        b2 = builder()   # The same with no gap asked for: a rewind lands on the settled row.
        b2.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        top = b2.y
        b2.paragraph("Space", 11.5, kit.MUTED, x=b2.pad, width=80, leading=1.2)
        b2.y = top
        b2.segmented("space", [("W", "World"), ("L", "Local")], "W", x=b2.pad + 90, width=200)
        self.assertAlmostEqual(tops(b2, "text")[0], tops(b2, "segmented")[0])

    def test_the_next_group_clears_the_taller_column(self):
        b = builder()
        top = b.y
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=60)   # The taller, left column.
        left = b.y
        b.y = top
        b.buttons([("b", None, "B", "secondary", True)], align="right", height=24)
        b.y = max(left, b.y)
        b.paragraph("Next group", 11.5, kit.MUTED, leading=1.2)
        self.assertAlmostEqual(tops(b, "text")[0], left + tk.GAP_GROUP)

    def test_a_header_gives_its_first_content_room(self):
        b = builder()
        top = b.y
        b.paragraph("Title", 16.5, kit.TEXT, x=b.pad + 44, leading=1.25)
        b.header_bottom = max(b.y, top + 34)
        b.y = b.header_bottom + 4
        b.chips([("done", "Rig")])
        self.assertAlmostEqual(tops(b, "chip")[0], b.header_bottom + tk.GAP_GROUP)

    def test_a_subtitle_beside_the_icon_stays_in_the_title_block(self):
        b = builder()
        top = b.y
        b.paragraph("Stylized Hair", 16.5, kit.TEXT, x=b.pad + 46, leading=1.2)
        b.header_bottom = max(b.y, top + 36)
        b.paragraph("Head, HairGuide.001", 12, kit.MUTED, x=b.pad + 46, leading=1.3)
        subtitle_end = b.y
        b.y = max(b.y, top + 36) + 4
        b.paragraph("Guide Curves & Hair Walls", 13.5, kit.TEXT)
        title, subtitle, section = tops(b, "text")
        self.assertLess(subtitle, b.header_bottom)   # Not pushed under the icon.
        self.assertAlmostEqual(section, max(subtitle_end, top + 36) + tk.GAP_GROUP)

    def test_placing_adds_no_trailing_floor(self):
        b = builder()
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.gap(2)
        plan = b.place(0, 1000, False, (1000, 1000))
        self.assertAlmostEqual(plan.card[3], b.pad + 24 + 2 + b.pad)

    def test_the_primary_action_row_stands_apart(self):
        b = builder()
        b.pills("amount", [("L", "Low"), ("H", "High")], "H")
        b.gap(3)
        b.buttons([("update", None, "Update", "primary", True), ("test", None, "Test", "secondary", True)],
                  align="left", height=27)
        b.gap(3)
        b.buttons([("remove", None, "Remove", "secondary", True)], align="left", height=24)
        _low, pills, update, test, remove = tops(b, "button")
        self.assertAlmostEqual(update - (pills + tk.PILL_HEIGHT), tk.GAP_SECTION)
        self.assertAlmostEqual(remove - (update + 27), tk.GAP_ROW)   # Its secondary row stays in its group.
        self.assertEqual(test, update)

    def test_a_sub_section_title_sits_with_its_content(self):
        b = builder()
        b.buttons([("a", None, "A", "secondary", True)], align="left", height=24)
        b.gap(4)
        b.paragraph("Outline & Normals", 13.5, kit.TEXT)
        b.paragraph("Inverted-Hull Outline", 12.5)
        title, label = tops(b, "text")
        self.assertAlmostEqual(title - (b.pad + 24), tk.GAP_SECTION)
        self.assertAlmostEqual(label - (title + 13.5 * 1.5), tk.GAP_HEADER)

    def test_pills_mark_the_choice(self):
        b = builder()
        b.pills("amount", [("L", "Low"), ("H", "High")], "H")
        b.pills("regions", [("B", "Breast"), ("G", "Glutes")], {"B", "G"})
        styles = [item[6] for item in b.items if item[0] == "button"]
        self.assertEqual(styles, ["secondary", "selected", "selected", "selected"])
        self.assertEqual({item[4] for item in b.items if item[0] == "button"}, {tk.PILL_HEIGHT})


class Canvas:
    """Records what a component draws: shapes, strokes and texts."""
    _font, _mono = 0, 1

    def __init__(self):
        self.shapes, self.strokes, self.texts = [], [], []

    def shape(self, x, y, w, h, color, radius=0):
        self.shapes.append((x, y, w, h))

    def stroke(self, x1, y1, x2, y2, color=None, thickness=1):
        self.strokes.append((x1, y1, x2, y2))

    def text(self, value, x, y, size=14, color=None, font=None, shaped=True):
        self.texts.append((value, x, y, size))

    def measure(self, value, size=13, font=None, scale=None):
        return VIEW.measure(value, size, font)


class ComponentTests(unittest.TestCase):
    """What the first pass missed: text cut by its own component, or drawn over its panel's edge."""

    def setUp(self):
        stub = mock.patch.dict(sys.modules, {"gpu": mock.MagicMock(name="gpu")})   # Components set the blend state.
        stub.start()
        self.addCleanup(stub.stop)

    def test_a_sentence_is_not_a_label(self):
        for line in ("Rings, gems and casting.", "\u53ef\u7de8\u96c6\u3002", "\u0939\u0948\u0964"):
            self.assertTrue(rhythm.is_sentence(line), line)
        for line in ("Ring Size (e.g. 7)", "Loading...", "Every map\u2026", "What presses into it", ""):
            self.assertFalse(rhythm.is_sentence(line), line)
        b = builder()   # A card's one-line description, then its first field: two groups.
        b.paragraph("Rings, gems, casting.", 11, kit.MUTED, leading=1.25)
        b.paragraph("Ring Size", 11.5, kit.MUTED, leading=1.2)
        description, label = tops(b, "text")
        self.assertAlmostEqual(label - (description + 11 * 1.25), tk.GAP_GROUP)

    def test_a_panel_rows_note_stays_under_its_title(self):
        """Setup's and Project Folders' panels size themselves by their lines: a floor between them spilled the last."""
        b = builder()
        for text, size, color in (("Renders", 13.5, kit.TEXT), ("Still frames", 12, kit.MUTED), ("/a", 12, tk.SUBTITLE)):
            b.paragraph(text, size, color, x=b.pad + 14, leading=1.4)
        first, second, third = tops(b, "text")
        self.assertAlmostEqual(second, first + 13.5 * 1.4)
        self.assertAlmostEqual(third, second + 12 * 1.4)

    def test_segments_take_their_labels_width_before_cutting_one(self):
        from angelo_agent import ui_kit, ui_kit_controls as controls
        view, rect = Canvas(), (10.0, 0.0, 390.0, 34.0)
        short = [("a", "One"), ("b", "Two")]
        self.assertEqual([r[2] for r in controls.segment_rects(rect, short, view, 1.0)], [195.0, 195.0])
        tabs = [(name, name) for name in ("CAD", "Remodeling", "Sun", "Interior", "Print", "Product", "Go")]
        with mock.patch.object(ui_kit, "outline"):
            controls.draw_segmented(view, rect, 1.0, None, tabs, "Remodeling")
        self.assertEqual([text[0] for text in view.texts], [label for _, label in tabs])   # Whole, where equal cut one.
        hits = controls.segmented_hits(rect, tabs, "tab", view, 1.0)
        self.assertEqual(hits[1][0], view.shapes[1])   # The selected segment's fill is its hit.
        for (r, _, value), (label, x, _y, size) in zip(hits, view.texts):
            self.assertEqual(label, value)
            self.assertGreaterEqual(x, r[0])
            self.assertLessEqual(x + view.measure(label, size), r[0] + r[2] + EPS)
        for left, right in zip(hits, hits[1:]):
            self.assertAlmostEqual(left[0][0] + left[0][2], right[0][0])
        self.assertAlmostEqual(hits[-1][0][0] + hits[-1][0][2], rect[0] + rect[2])

    def test_a_sliders_label_clears_its_steppers_and_the_hits_match(self):
        from angelo_agent import ui_kit_studio as studio
        for s in (1.0, 2.0):
            b = builder(s)
            b.slider("size", "k", "Texel gap", 5, 0, 10, unit="px")
            (_, _, x, top, w, h, params), = [item for item in b.items if item[0] == "kit"]
            view, rect = Canvas(), (x, 0.0, w, h)
            studio.draw_slider(view, rect, s, None, **params)
            hits = {(a, v): (hx, h - (hy - top) - hh, hw, hh) for hx, hy, hw, hh, a, v in b.hits}
            for action, drawn in (("size_dec", view.shapes[0]), ("size_inc", view.shapes[1])):
                for got, want in zip(hits[(action, "k")], drawn):
                    self.assertAlmostEqual(got, want)
            for value, _x, baseline, size in view.texts:   # Descenders end above the steppers.
                self.assertGreaterEqual(baseline - 0.25 * size, view.shapes[0][1] + view.shapes[0][3], value)
                self.assertLessEqual(baseline + 0.8 * size, h)

    def test_scrolled_rows_never_touch_the_pinned_footer(self):
        b = builder()
        b.heading("Title")
        for index in range(12):
            b.buttons([("row", index, "Row", "secondary", True)], align="left", height=24)
        b.buttons([("done", None, "Done", "secondary", True)])
        plan = b.place(10, 240, False, (400, 250))
        window = plan.scroll["card"]["rect"]
        done = next(rect for rect, action, _ in plan.hits if action == "done")
        self.assertAlmostEqual(window[1] - (done[1] + done[3]), tk.GAP_ROW)
        self.assertGreaterEqual(done[1], plan.card[1])


if __name__ == "__main__":
    unittest.main()
