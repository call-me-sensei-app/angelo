# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card without Blender (``detail_card``): its three pages, what each says without a mesh or
anchors and which button waits for one, the parameters each page's choices hand the operators, the seed button, the
result card, and layouts that fit the region with no overlapping controls at several sizes and scales.
Contract: doc/angelo/detail_kit.rst, "The card".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, detail_card, detail_spec  # noqa: E402
from test_native_scatter_card import VIEW, Host, hits, overlap, texts  # noqa: E402  The shared fake view and host.


def layout(test, card, region=(1200, 900), scale=1.0):
    plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState())
    x, y, w, h = plan.card
    test.assertGreaterEqual(x, 0)
    test.assertLessEqual(x + w, region[0] + 1e-6)
    rects = [rect for rect, _name, _value in plan.hits]
    for index, first in enumerate(rects):
        for second in rects[index + 1:]:
            test.assertFalse(overlap(first, second), (first, second))
    return plan


def enabled(plan, action, value=None):
    return any(name == action and (value is None or got == value) for _rect, name, got in plan.hits)


class PageTests(unittest.TestCase):
    def test_it_opens_on_cables_for_a_selection_and_panels_for_a_mesh(self):
        self.assertEqual(detail_card.DetailCard(None, "Hull", ["A", "B"]).page, "panels")
        self.assertEqual(detail_card.DetailCard(None, None, ["A", "B"]).page, "cables")
        self.assertEqual(detail_card.DetailCard("kit", "Hull", []).page, "kit")

    def test_panels_wait_for_a_mesh(self):
        plan = layout(self, detail_card.DetailCard("panels", None, []))
        self.assertIn("Make a mesh active", texts(plan))
        self.assertFalse(enabled(plan, "apply", "panels"))
        plan = layout(self, detail_card.DetailCard("panels", "Hull", []))
        self.assertIn("On Hull", texts(plan))
        self.assertTrue(enabled(plan, "apply", "panels"))

    def test_cables_wait_for_two_anchors(self):
        plan = layout(self, detail_card.DetailCard("cables", None, ["A"]))
        self.assertIn("Select two or more objects", texts(plan))
        self.assertFalse(enabled(plan, "apply", "cables"))
        plan = layout(self, detail_card.DetailCard("cables", None, ["A", "B", "C"]))
        self.assertIn("Between A, B, C", texts(plan))
        self.assertTrue(enabled(plan, "apply", "cables"))

    def test_pipes_show_a_route_and_cables_a_sag(self):
        card = detail_card.DetailCard("cables", None, ["A", "B"])
        self.assertTrue(hits(layout(self, card), "sag"))
        card.act("style", "PIPE", Host())
        plan = layout(self, card)
        self.assertTrue(hits(plan, "route"))
        self.assertFalse(hits(plan, "sag"))

    def test_new_seed_is_on_the_result_of_what_was_added(self):
        card, host = detail_card.DetailCard("panels", "Hull", []), Host()
        self.assertFalse(hits(layout(self, card), "seed") or hits(layout(self, card), "reseed"))   # Nothing to see yet.
        card.result = "40 panels and 9 greebles on Hull"
        self.assertFalse(hits(layout(self, card), "reseed"))   # The kit's groups, or a result with nothing to reseed.
        card.made = ("Hull", "Angelo Panels")
        self.assertTrue(enabled(layout(self, card), "reseed"))

    def test_pages_switch_and_close(self):
        card, host = detail_card.DetailCard("panels", "Hull", []), Host()
        card.act("page", "kit", host)
        self.assertTrue(enabled(layout(self, card), "apply", "kit"))
        card.act("close", None, host)
        self.assertEqual(host.closed, "done")

    def test_small_regions_and_scales_fit(self):
        for page in ("panels", "cables", "kit"):
            card = detail_card.DetailCard(page, "Hull", ["A", "B"])
            for region, scale in (((900, 700), 1.0), ((1400, 1000), 1.5), ((700, 560), 0.8), ((1800, 1400), 2.0),
                                  ((3600, 2800), 4.0), ((900, 700), 2.0)):
                layout(self, card, region, scale)

    def test_return_adds_when_the_page_can_and_is_done_on_the_result(self):
        self.assertEqual(detail_card.DetailCard("panels", "Hull", []).default_action, "apply")
        self.assertIsNone(detail_card.DetailCard("panels", None, []).default_action)
        self.assertIsNone(detail_card.DetailCard("cables", None, ["A"]).default_action)
        self.assertEqual(detail_card.DetailCard("kit", None, []).default_action, "apply")
        card = detail_card.DetailCard("cables", None, ["A"])
        card.act("apply", None, Host())   # Return on a page that cannot run does nothing.
        self.assertIsNone(card.result)
        card.result = "done"
        self.assertEqual(card.default_action, "close")

    def test_a_narrow_window_fits(self):
        for page in ("panels", "cables", "kit"):
            layout(self, detail_card.DetailCard(page, "Hull", ["A", "B", "C", "D", "E", "F"]), (480, 520), 1.0)

    def test_refusals_the_card_meets_are_its_own_sentences(self):
        error = detail_spec.DetailError("no faces of Hull are chosen (facing)", code="VALIDATION",
                                        details={"reason": "no_faces"})
        self.assertTrue(detail_card.refusal_text(error, "Hull").startswith("Hull has no faces of that kind"))
        other = detail_spec.DetailError("radius is from 0 to 1000, not -1", code="VALIDATION")
        self.assertEqual(detail_card.refusal_text(other, "Hull"), detail_card.REFUSED)   # Never the agent's English.
        linked = detail_spec.DetailError("Crate is linked", details={"reason": "not_editable"})
        self.assertTrue(detail_card.refusal_text(linked, "Crate").startswith("Crate is linked from another file"))
        card = detail_card.DetailCard("panels", "Hull", [])
        card.error = detail_card.refusal_text(error, "Hull")
        self.assertIn("choose All Faces", texts(layout(self, card)))

    def test_too_many_anchors_turn_add_off_with_a_reason(self):
        names = ["Post %d" % i for i in range(detail_spec.MAX_ANCHORS + 1)]
        card = detail_card.DetailCard("cables", None, names)
        plan = layout(self, card)
        self.assertFalse(enabled(plan, "apply", "cables"))
        self.assertIn("Select %d objects or fewer to connect" % detail_spec.MAX_ANCHORS, texts(plan))
        self.assertIsNone(card.default_action)

    def test_the_result_is_a_corner_card(self):
        card = detail_card.DetailCard("panels", "Hull", [])
        card.result = "40 panels and 9 greebles on Hull"
        plan = layout(self, card)
        self.assertIn("40 panels", texts(plan))
        self.assertTrue(enabled(plan, "close"))


class ParameterTests(unittest.TestCase):
    def test_panel_choices_become_checked_parameters(self):
        card = detail_card.DetailCard("panels", "Hull", [])
        for action, value in (("faces", "FACING"), ("size", "large"), ("depth", "deep"), ("greebles", "none")):
            card.act(action, value, Host())
        params, size_scale, depth_share = detail_card.panel_params(card.state)
        checked = detail_spec.check_panels(params)
        self.assertEqual((checked["faces"], checked["direction"], checked["greeble_chance"]),
                         ("FACING", [0.0, 0.0, 1.0], 0.0))
        self.assertEqual((size_scale, depth_share), (2.0, 0.24))

    def test_cable_choices_become_checked_parameters(self):
        card = detail_card.DetailCard("cables", None, ["A", "B"])
        card.act("count", 5, Host())
        card.act("sag", "heavy", Host())
        self.assertEqual(detail_spec.check_cables(detail_card.cable_params(card.state), 2)["sag"], 0.2)
        card.act("style", "PIPE", Host())
        card.act("route", "BRIDGE", Host())
        checked = detail_spec.check_cables(detail_card.cable_params(card.state), 2)
        self.assertEqual((checked["style"], checked["route"], checked["count"]), ("PIPE", "BRIDGE", 5))


if __name__ == "__main__":
    unittest.main()
