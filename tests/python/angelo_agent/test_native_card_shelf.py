# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards over the 3D view keep every control above a bottom overlay (doc/angelo/updates_and_reports.rst, cards).

Texture Paint's brush shelf and Director's shelf bar cover the 3D view's bottom. ``card_host`` measures them into
``UiState.bottom_inset``; ``card_kit.Builder.place`` lifts any card whose bottom would fall under them (never past the
region's top) and ``card_kit.fit`` scales a card to the room left above them. One place for every card kind: centred,
anchored and corner cards alike. This test checks the rule itself, that every card module places through it, and real
layouts of the card kinds that build on the host, at a tall and a short (1024 x 700) view.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import card_kit as kit  # noqa: E402
from test_native_scatter_card import VIEW, Host  # noqa: E402

SHELF = 96.0
REGIONS = ((1037, 971), (663, 671))   # The 3D view of a 1600 x 1000 and of a 1024 x 700 Director window.


def built(height, scale=1.0, inset=SHELF):
    b = kit.Builder(VIEW, scale, 400 * scale, kit.UiState(bottom_inset=inset))
    b.gap(height - 2 * 26)
    b.buttons([("ok", None, "OK", "primary", True)])
    return b


def factories():
    """Card kinds whose layout runs on the host (with their own host tests' fixtures): a centred compose card and
    corner cards."""
    import datetime
    from angelo_agent import light_card, look_card, scatter_card, sky_card, tension_map_card, update_card
    from test_native_light_sky_cards import ROWS, WORLDS
    from test_native_notice_cards import offer
    from test_native_tension_map import FakeSource
    return {
        "sky": lambda: sky_card.SkyCard(today=datetime.date(2026, 6, 21)),
        "light_list": lambda: light_card.LightCard([dict(row) for row in ROWS], WORLDS),
        "scatter": lambda: scatter_card.ScatterCard("Terrain", ["Terrain", "Rock"]),
        "look": lambda: look_card.LookCard("Camera"),
        "tension": lambda: tension_map_card.TensionCard(FakeSource()),
        "update": lambda: update_card.UpdateCard(offer(), "1.0.0", lambda *a: None),
        "bevel_edit": bevel_edit_card,
    }


def bevel_edit_card():
    """The Edit Bevels card on a crate whose 12 bevels it measured (its full layout: the tallest of its states)."""
    from types import SimpleNamespace
    from angelo_agent import bevel_edit_card as card, bevel_edit_logic as logic
    snapshot = logic.Snapshot(name="Crate", mesh=True, strips=12, refused=1, measured_width=0.12, measured_segments=3,
                              measured_profile=0.62, width=0.12, segments=3, profile=0.62)
    return card.BevelEditCard(SimpleNamespace(name="Crate", snapshot=lambda: snapshot, shape_keys=lambda: False,
                                                     has_displacement=lambda: False, refused_parents=0))


class PlaceTests(unittest.TestCase):
    def test_a_card_under_the_shelf_is_lifted_clear(self):
        b = built(300)
        plan = b.place(100, 200, True, (800, 900))   # Its bottom would be at -100.
        self.assertGreaterEqual(plan.card[1], SHELF)
        self.assertTrue(all(rect[1] >= SHELF for rect, _a, _v in plan.hits))
        self.assertEqual(plan.inset, SHELF)

    def test_a_card_above_the_shelf_stays_where_it_was_put(self):
        plan = built(300).place(100, 700, True, (800, 900))
        self.assertEqual(plan.card[1] + plan.card[3], 700)

    def test_never_past_the_regions_top(self):
        plan = built(860).place(0, 400, True, (800, 900))
        self.assertLessEqual(plan.card[1] + plan.card[3], 900)

    def test_without_a_shelf_a_card_stays_or_is_kept_inside_the_view(self):
        """Where it fits it stays where it was put; a card whose bottom would leave the view is lifted only to the
        view's bottom, never off it (nothing is lifted above a shelf that is not there)."""
        b = built(300, inset=0.0)
        self.assertEqual(b.place(100, 700, True, (800, 900)).card[1], 700 - b.height())
        plan = b.place(100, 200, True, (800, 900))
        self.assertEqual(plan.card[1], kit.card_kit_fit.EDGE)   # The kit's edge margin, not a shelf's lift.
        self.assertEqual(plan.inset, 0.0)

    def test_a_card_put_past_the_views_edges_comes_back_into_it(self):
        """Below the bottom, past a side, above the top or under the headers drawn over it (a dragged card, a view
        that shrank): its title bar and controls stay in reach (2.2.0 card kit review, SHOULD-4 and 6)."""
        for x, top in ((100, 200), (-400, 700), (700, 700), (100, 2000)):
            b = built(300, inset=0.0)
            b.ui.top_inset = 50.0
            plan = b.place(x, top, False, (800, 900))
            cx, cy, cw, ch = plan.card
            self.assertTrue(0 <= cx and cx + cw <= 800, (x, top, plan.card))
            self.assertGreaterEqual(cy, -1e-6, (x, top, plan.card))
            self.assertLessEqual(cy + ch, 900 - 50 - kit.card_room.GAP + 1e-6, (x, top, plan.card))

    def test_fit_never_draws_a_card_below_the_interface_scale(self):
        """Taller than the room above the shelf, a card keeps the person's interface scale (FR-12; the review of
        e7d89c4, MUST-1): the kit folds or scrolls it, and its top stays in the view."""
        for scale in (1.0, 2.0):
            plan = kit.fit(lambda s: built(700, s).place(0, 680, True, (800, 700)), 800, 700, scale)
            self.assertEqual(plan.scale, scale)
            self.assertIn("card", plan.scroll, "taller than its room: it scrolls, never smaller")
            self.assertLess(plan.card[3], built(700, scale).height())
            self.assertGreaterEqual(plan.card[1], -1e-6)
            self.assertLessEqual(plan.card[1] + plan.card[3], 700 + 1e-6)


class EveryCardTests(unittest.TestCase):
    def test_every_card_module_places_through_the_builder(self):
        """The lift lives in ``Builder.place``: a card that drew its own frame would skip it. Every card class with a
        ``layout`` of its own (``card_gallery``: ``BaseCard`` and ``NoticeCard`` subclasses alike) places through it or
        a shared placement that calls it (``corner_plan``; ``card_keep_clear``'s ``place_corner`` / ``place_beside``
        and ``card_fold.layout`` for cards that act on objects)."""
        import ast
        import card_gallery
        for module, name in sorted(card_gallery.card_classes()):
            source = (ADDON / (module + ".py")).read_text(encoding="utf-8")
            card = next(node for node in ast.walk(ast.parse(source))   # At any depth: a card class defined in the
                        if isinstance(node, ast.ClassDef) and node.name == name)   # function that shows it.
            if not any(isinstance(node, ast.FunctionDef) and node.name == "layout" for node in card.body):
                continue
            with self.subTest(card=name):
                self.assertTrue(any(call in source for call in (".place(", "corner_plan(", "_place(", "place_corner(",
                                                                "place_beside(", "card_fold.layout(")), name)

    def test_card_kinds_stay_above_the_shelf(self):
        for kind, make in factories().items():
            for region in REGIONS:
                with self.subTest(kind=kind, region=region):
                    card = make()
                    plan = card.layout(VIEW, region[0], region[1], 1.0, kit.UiState(bottom_inset=SHELF))
                    self.assertGreaterEqual(plan.card[1], SHELF - 1e-6)
                    self.assertLessEqual(plan.card[1] + plan.card[3], region[1] + 1e-6)
                    self.assertTrue(all(rect[1] >= SHELF - 1e-6 for rect, _a, _v in plan.hits), kind)


class UpdateNoticeCornerTests(unittest.TestCase):
    """The update notice's corner, from what is drawn under it (test_blender_update_crash measures the same way; the
    review of a8e4be4adc2, MUST 5): 20 px (times the scale) from the view's right and above the shelf
    (update_card.corner_plan), lifted GAP above a cover in its column that reaches into that place, clear of it."""

    def placed(self, scale, shelf, covers=()):
        from angelo_agent import update_card
        from test_native_notice_cards import offer
        card = update_card.UpdateCard(offer(), "1.0.0", lambda *a: None)
        return card.layout(VIEW, 1037, 971, scale, kit.UiState(bottom_inset=shelf, covers=tuple(covers)))

    def test_bare_shelf_only_and_a_pill_reaching_into_its_place(self):
        for scale in (1.0, 2.0):
            for name, shelf, covers in (("bare", 0.0, ()), ("shelf", SHELF, ()),
                                        ("pill", SHELF, ((700.0, SHELF, 337.0, 60.0 * scale),))):
                with self.subTest(case=name, scale=scale):
                    plan = self.placed(scale, shelf, covers)
                    x, y, w, h = plan.card
                    self.assertAlmostEqual(x + w, 1037 - 20 * scale, delta=1)
                    wanted = shelf + 20 * scale
                    lifted = [c for c in covers if c[0] < x + w and c[0] + c[2] > x and c[1] + c[3] > wanted]
                    expected = max(c[1] + c[3] for c in lifted) + kit.card_room.GAP * scale if lifted else wanted
                    self.assertAlmostEqual(y, expected, delta=1, msg=plan.card)
                    for c in covers:   # Clear of every cover.
                        self.assertFalse(c[0] < x + w and c[0] + c[2] > x and c[1] < y + h and c[1] + c[3] > y)


if __name__ == "__main__":
    unittest.main()
