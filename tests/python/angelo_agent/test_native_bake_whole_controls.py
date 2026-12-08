# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``bake_card_qa.whole_controls``, the Bake card suites' judgement of which controls a draw showed whole, and the
label boxes it judges by (``text_box``). No Blender.

Review 7 of 556aedb8eaa: a segmented control drawn with an empty label for one option still counted that option as
shown (the recorder made a 1 x 1 box at the label's anchor). A label now paints its measured, inked box, blank text
paints none, and a label counts only whole inside the scissor it was submitted under.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import bake_card_qa  # noqa: E402

CLIP = (0, 0, 200, 40)


class FakeView:
    _font = _mono = 0

    def measure(self, text, size, _font):
        return 0.5 * size * len(text)


NAMED = {"each": "Each object", "high": "High to low"}   # The card's own words for its parts (its segments).


def segmented(labels, clip=CLIP, named=None):
    """A two-option segmented control's plan and its last draw: the track, the chosen fill and each option's label
    as drawn (blank: no box)."""
    plan = SimpleNamespace(hits=[((0, 10, 50, 20), "mode", "each"), ((50, 10, 50, 20), "mode", "high")])
    boxes = [(0, 10, 100, 20, "shape", clip, None), (0, 10, 50, 20, "shape", clip, None)]
    for x, label in zip((10, 60), labels):
        box = bake_card_qa.text_box(FakeView(), (label, x, 16, 12))
        if box is not None:
            boxes.append((*box, "text", clip, label))
    bake_card_qa.FRAMES[id(plan)] = (plan, [((0, 10, 100, 20), clip, tuple(boxes), dict(named or NAMED))])
    return plan


class WholeControlsTests(unittest.TestCase):
    def test_both_labelled_options_are_whole(self):
        plan = segmented(("Each object", "High to low"))
        self.assertEqual(bake_card_qa.whole_controls(plan, 400, 400), {("mode", "each"), ("mode", "high")})

    def test_an_option_drawn_with_an_empty_label_is_not_shown(self):
        for blank in ("", "   "):
            with self.subTest(label=repr(blank)):
                plan = segmented(("Each object", blank))
                self.assertEqual(bake_card_qa.whole_controls(plan, 400, 400), {("mode", "each")})

    def test_an_option_drawn_with_another_options_label_is_not_shown(self):
        # Review 8: the renderer drew "Each" for both options; both boxes fit their hits and clips.
        self.assertEqual(bake_card_qa.whole_controls(segmented(("Each object", "Each object")), 400, 400),
                         {("mode", "each")})
        swapped = segmented(("High to low", "Each object"))
        self.assertEqual(bake_card_qa.whole_controls(swapped, 400, 400), set())
        # Review 9: the definitions themselves swapped (High to low now selects "each"), drawn as defined.
        backwards = segmented(("High to low", "Each object"), named={"each": "High to low", "high": "Each object"})
        self.assertEqual(bake_card_qa.whole_controls(backwards, 400, 400), set())

    def test_a_label_cut_for_a_narrow_control_still_counts(self):
        self.assertEqual(bake_card_qa.whole_controls(segmented(("Each o…", "High t…")), 400, 400),
                         {("mode", "each"), ("mode", "high")})
        # Review 9: a cut label from another part ("Ea…" drawn for "high") is not its own.
        self.assertEqual(bake_card_qa.whole_controls(segmented(("Each o…", "Ea…")), 400, 400), {("mode", "each")})
        op = ("kit", "segmented", (0, 0, 1, 1), {"segments": [("a", "A"), ("b", "B", None)]})
        self.assertEqual(bake_card_qa.labels(op), {"a": "A", "b": "B"})

    def test_a_blank_text_inks_no_box_and_a_label_its_measured_width(self):
        self.assertIsNone(bake_card_qa.text_box(FakeView(), ("", 5, 5, 12)))
        self.assertEqual(bake_card_qa.text_box(FakeView(), ("High", 60, 16, 12)), (60, 13.0, 24.0, 12))


class ExpectedLabelTests(unittest.TestCase):
    """Review 10 of 21b0c4ee01b: in Tamil the card drew "PNG" and "OpenEXR" as they are, while the check translated
    them through Blender's catalogue (which has entries for both) and failed the correctly drawn names."""

    def translating(self):
        from unittest import mock
        from angelo_agent import ui_text
        return mock.patch.object(ui_text, "iface_", lambda message, *a, **k: "<%s>" % message)

    def test_names_are_never_translated_and_words_always_are(self):
        with self.translating():   # A catalogue that has an entry for every string, the names included.
            for value, name in (("PNG", "PNG"), ("OPEN_EXR", "OpenEXR")):
                self.assertEqual(bake_card_qa.expected_label("format", value, {}), name)
                self.assertTrue(bake_card_qa.says(name, value, {"PNG": "PNG", "OPEN_EXR": "OpenEXR"}, "format"))
            self.assertEqual(bake_card_qa.expected_label("mode", "each", NAMED), "<Each object>")
            self.assertEqual(bake_card_qa.expected_label("mode", "high", NAMED), "<High to low>")
            # Held out: a built label is drawn as built, and an unpinned part reads as the card names it.
            self.assertEqual(bake_card_qa.expected_label("size", "2048", {}), "2K")
            self.assertEqual(bake_card_qa.expected_label("other", "x", {"x": "X"}), "X")

    def test_the_card_draws_each_pinned_label_the_way_the_check_expects(self):
        # Every pinned part is in exactly one table, and the card translates exactly the PINNED words: a name passed
        # through iface_ in the card, or a word drawn raw, would make the check disagree with a correct draw.
        import ast
        # Every module of the card, not one file name: a card split for the module size limit keeps the same
        # controls in its parts (bake_maps_card_output.py, bake_maps_card_targets.py; integrator-220, trial 1150).
        cards = sorted((HERE.parents[2] / "scripts/addons_core/angelo_agent").glob("bake_maps_card*.py"))
        self.assertTrue(cards)
        source = "\n".join(path.read_text(encoding="utf-8") for path in cards)
        self.assertFalse(set(bake_card_qa.PINNED) & set(bake_card_qa.NAMES))
        segments = {}
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.List) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "formats":
                segments["format"] = node.value
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "segmented" and node.args \
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value == "mode":
                segments["mode"] = node.args[1]
        self.assertEqual(set(segments), {"format", "mode"})
        for action, listing in segments.items():
            for pair in listing.elts:
                value, label = pair.elts[0].value, pair.elts[1]
                with self.subTest(action=action, value=value):
                    if action in bake_card_qa.NAMES:
                        self.assertIsInstance(label, ast.Constant)
                        self.assertEqual(label.value, bake_card_qa.NAMES[action][value])
                    else:
                        self.assertEqual(getattr(label.func, "id", None), "iface_")
                        self.assertIn(value, bake_card_qa.PINNED[action])


if __name__ == "__main__":
    unittest.main()
