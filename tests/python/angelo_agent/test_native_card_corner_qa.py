# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The GUI suites' corner judge (``card_corner_qa``) fails every placement the corner rule forbids. No Blender.

The review of f4a849770ff (MUST 8) found the earlier comparator read only how much of the objects a card hid, so a
centred card that missed an off-centre face passed, a folded card passed whatever it would have hidden open, and a card
that kept its corner within the documented tolerance failed. Each case here is a placement on a 1000 x 700 view with a
300 x 200 card and its four corners (bottom-right, bottom-left, top-right, top-left)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(HERE))
import card_corner_qa as qa  # noqa: E402

W, H = 300, 200
POSITIONS = [(680, 220), (20, 220), (680, 680), (20, 680)]   # (x, top): BR, BL, TR, TL.
TOP_BAND = (0, 460, 1000, 240)   # An overlay over both top corners.
ANCHORS = qa.anchors(W, H, 1.0, 1000, 700, (0, 0), 0, 0.0, [])   # Margins of 20, no strips, shelf or overlays.


def call(at, targets, overlays=(), previous=None, size=(W, H), folded=False, positions=POSITIONS):
    width, height = size
    x, top = positions[at] if isinstance(at, int) else at
    return {"folded": folded, "previous": previous, "size": size, "card": (x, top - height, width, height),
            "corners": qa.corners(positions, width, height, list(overlays), list(targets)),
            "target_area": sum(t[2] * t[3] for t in targets), "anchors": ANCHORS}


class CornerTests(unittest.TestCase):
    def test_a_centred_card_stands_in_no_corner(self):
        face = (700, 30, 200, 150)   # Off centre, under the bottom-right corner; the centre misses it.
        why = qa.judge(call((350, 450), [face]))
        self.assertTrue(why and "none of its corners" in why[0], why)

    def test_the_least_hiding_corner_passes(self):
        face = (700, 30, 200, 150)
        self.assertEqual(qa.judge(call(3, [face])), [])
        self.assertTrue(qa.judge(call(0, [face])))   # The corner over the face, where three hide none.

    def test_a_kept_corner_passes_within_the_tolerance_only(self):
        wide = (250, 30, 600, 100)   # Bottom-left hides 7000 px², bottom-right 17000; the top corners are overlaid.
        self.assertEqual(qa.judge(call(1, [wide], [TOP_BAND])), [])
        self.assertTrue(qa.judge(call(0, [wide], [TOP_BAND])))   # First placement: the best, exactly.
        self.assertEqual(qa.judge(call(0, [wide], [TOP_BAND], previous=0)), [])   # Kept: 10000 within 15000.
        small = (300, 30, 600, 20)   # Objects smaller than the card: the tolerance is a quarter of them (3000).
        self.assertTrue(qa.judge(call(0, [small], [TOP_BAND], previous=0)))   # 4400 vs 400: beyond it.

    def test_a_switch_to_a_worse_corner_gets_no_tolerance(self):
        # The review of bcf643173f3: standing bottom-left (7000 px² hidden), a switch to bottom-right (17000) is
        # within the 15000 tolerance, which belongs only to the corner the card keeps.
        wide = (250, 30, 600, 100)
        why = qa.judge(call(0, [wide], [TOP_BAND], previous=1))
        self.assertTrue(why and "corner hides" in why[0], why)
        self.assertEqual(qa.judge(call(0, [wide], [TOP_BAND], previous=0)), [])

    def test_a_corner_list_holding_the_centre_fails(self):
        # The corners are measured apart from the product's list: a list that offered the centre as a corner and
        # put the card there fails, even where the centre hides least.
        face = (700, 30, 200, 150)
        self.assertEqual(sorted(ANCHORS), sorted(POSITIONS))   # The measured corners are the fixture's own.
        for wrong in ((350, 450), (680, 450), POSITIONS[1]):   # Centre; a side's midpoint; a duplicate (3ebfb6d2fba).
            with self.subTest(wrong=wrong):
                why = qa.judge(call(0, [face], positions=[wrong] + POSITIONS[1:]))
                self.assertTrue(why and "not the view's corners" in why[0], why)
        self.assertEqual(qa.judge(call(3, [face])), [])
        raised = qa.anchors(W, H, 1.0, 1000, 700, (0, 0), 0, 0.0, [(600, 0, 100, 60)])   # A pill under the right.
        self.assertEqual(raised[:2], [(680, 268), (20, 220)])   # Its bottom 8 px over the pill (60 + 8); left unmoved.

    def test_a_short_view_holds_the_card_down_and_it_still_stands_in_its_corner(self):
        # The review of 3ebfb6d2fba: the kit's final placement lowers a top it cannot hold; judged after it.
        face = (700, 30, 200, 150)
        held = call(3, [face])
        held["placed"] = [(x, top - (2 if i == 3 else 0)) for i, (x, top) in enumerate(POSITIONS)]
        held["card"] = (20, 680 - 2 - H, W, H)
        self.assertEqual(qa.judge(held), [])
        held["placed"] = None   # Without the clamp the lowered card is in no corner.
        self.assertTrue(qa.judge(held))

    def test_corners_the_clamp_brings_together_are_each_the_cards(self):
        # The review of a428a4e5999: in a short view the kit brings bottom-right and top-right to one place; the card
        # there is top-right when that ranks best, never judged as the worse bottom-right that comes first.
        near_bottom = (680, 30, 300, 150)   # Under bottom-right only: top-right hides none.
        card = call(2, [near_bottom])
        card["placed"] = [(680, 600), (20, 220), (680, 600), (20, 680)]   # Both right corners clamped to one place.
        card["card"] = (680, 600 - H, W, H)
        self.assertEqual(qa.judge(card), [])

    def test_overlays_come_before_objects(self):
        face = (700, 30, 200, 150)
        shelf_pill = (20, 20, 100, 50)   # Over the bottom-left corner only.
        why = qa.judge(call(1, [face], [shelf_pill, TOP_BAND]))
        self.assertTrue(why and "overlays" in why[0], why)   # Clear of the face, but over a pill.
        self.assertEqual(qa.judge(call(0, [face], [shelf_pill, TOP_BAND])), [])   # The one corner clear of overlays.


class LayoutTests(unittest.TestCase):
    def layout(self, calls, folded, peeks, opening=True, main=None):
        last = calls[-1]
        return {"opening": opening, "calls": calls, "main": main, "folded": folded, "card": last["card"],
                "peeks": peeks}

    def test_an_unnecessary_fold_fails(self):
        face = (700, 30, 200, 150)
        open_call = call(3, [face])   # Open in the top-left, it hides none of the face.
        folded_call = call(3, [face], previous=3, size=(W, 40), folded=True)
        why = qa.judge_layout(self.layout([open_call, folded_call], True, False, main=face))
        self.assertTrue(any("opened folded" in reason for reason in why), why)

    def test_fold_follows_the_open_share_either_side_of_the_limit(self):
        for height, should_fold in ((1000, False), (600, True)):   # 0.2 and 0.33 of the face hidden.
            face = (680, 20, 300, height)   # Under the bottom-right corner, reaching up the right side.
            others = [(20, 20, 300, 200), (20, 480, 300, 200), (680, 480, 300, 200)]   # Each other corner too.
            targets = [face] + others
            with self.subTest(height=height):
                open_call = call(0, targets)
                hidden = qa.share(open_call["card"], face)
                self.assertEqual(hidden > 0.25, should_fold)
                calls = [open_call] + ([call(0, targets, previous=0, size=(W, 40), folded=True)] if should_fold else [])
                right = qa.judge_layout(self.layout(calls, should_fold, (not should_fold) and hidden > 0.15,
                                                    main=face))
                self.assertEqual(right, [])
                wrong = qa.judge_layout(self.layout([open_call], not should_fold, False, main=face))
                self.assertTrue(any("opened" in reason for reason in wrong), wrong)

    def test_the_fold_is_judged_only_as_it_opens(self):
        face = (700, 30, 200, 150)
        folded_call = call(3, [face], previous=3, size=(W, 40), folded=True)   # The person folded it later.
        self.assertEqual(qa.judge_layout(self.layout([folded_call], True, False, opening=False, main=face)), [])

    def test_peek_follows_what_the_open_card_hides(self):
        face = (680, 20, 300, 1000)   # The bottom-right card hides 0.2 of it: more than 0.15.
        targets = [face, (20, 20, 300, 200), (20, 480, 300, 200), (680, 480, 300, 200)]
        open_call = call(0, targets)
        self.assertEqual(qa.judge_layout(self.layout([open_call], False, True, opening=False, main=face)), [])
        why = qa.judge_layout(self.layout([open_call], False, False, opening=False, main=face))
        self.assertTrue(any("solid" in reason for reason in why), why)
        folded = call(0, targets, previous=0, size=(W, 40), folded=True)
        why = qa.judge_layout(self.layout([folded], True, True, opening=False, main=face))
        self.assertTrue(any("peeks" in reason for reason in why), why)


if __name__ == "__main__":
    unittest.main()
