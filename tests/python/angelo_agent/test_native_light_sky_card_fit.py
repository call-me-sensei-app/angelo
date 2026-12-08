# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card and the Lights card in views too short for them (FR-12: a card never shrinks below the
interface scale; it folds or scrolls), without Blender. Split from test_native_light_sky_cards by the 500-line rule.

- A scroll starts below the heading's icon, never through it (break-it review of ab463e585ef, MUST-1: scrolled content
  ran into the icon, Location drawn over it, because the heading never set ``Builder.header_bottom``).
- The Lights card gives up room in steps: compact (no subtitle, only the list scrolls, the picked light's controls in
  view, N2), then the kit's own scroll under the heading (Builder.place drops the list's section, card_kit_fit's
  auto_scroll), its action row a footer that never scrolls away.
- The Sky card's Apply and Take Off are that footer too: whole at any scroll offset.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, light_card, sky_card  # noqa: E402
from test_native_light_sky_cards import ROWS, TODAY, Layout, texts  # noqa: E402
from test_native_look_card import VIEW, Host, hits  # noqa: E402

SHORT = (((663, 620), 1.0), ((663, 640), 1.0), ((663, 560), 1.0), ((900, 480), 1.0), ((663, 671), 2.0),
         ((900, 600), 2.0), ((900, 600), 4.0), ((663, 671), 4.0))


def long_list():
    return [dict(ROWS[1], name="Lamp %02d" % i) for i in range(40)]


class HeaderTests(Layout):
    def assert_icon_clear_of_the_scroll(self, plan, label):
        icon = next((op[2] for op in plan.ops if op[0] == "icon"), None)
        self.assertIsNotNone(icon, label)
        for key, section in plan.scroll.items():
            if section["whole"]:   # Too short for the heading and a row: all of it scrolls, the icon with it.
                continue
            top = section["rect"][1] + section["rect"][3]   # y up: the window's top edge.
            self.assertGreaterEqual(icon[1], top - 0.5, (label, key, icon, section["rect"]))

    def test_the_sky_cards_scroll_starts_below_its_icon(self):
        scrolled = 0
        for region, scale in SHORT:
            card = sky_card.SkyCard(today=TODAY)
            card.fold.folded = False
            for offset in (0.0, 80.0, 10000.0):   # At the start, part way and at the end.
                plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState(scroll={"card": offset}))
                scrolled += bool(plan.scroll)
                self.assert_icon_clear_of_the_scroll(plan, ("sky", region, scale, offset))
        self.assertGreater(scrolled, 0, "no short view scrolled: the check would prove nothing")

    def test_the_lights_cards_scroll_starts_below_its_icon(self):
        scrolled = 0
        for region, scale in SHORT:
            card = light_card.LightCard(long_list())
            card.act("pick", "Lamp 03", Host())
            for offset in (0.0, 80.0, 10000.0):
                ui = kit.UiState(scroll={"card": offset, "lights": offset})
                plan = card.layout(VIEW, region[0], region[1], scale, ui)
                scrolled += bool(plan.scroll)
                self.assert_icon_clear_of_the_scroll(plan, ("lights", region, scale, offset))
        self.assertGreater(scrolled, 0)


class StepTests(Layout):
    def test_lights_goes_compact_before_everything_scrolls(self):
        """900 x 600 at 1x: the card with its subtitle does not fit; compact does, so only the list scrolls and the
        picked light's controls stay in view."""
        card = light_card.LightCard(long_list())
        card.act("pick", "Lamp 03", Host())
        full = card._build(VIEW, 1.0, 900, 600, kit.UiState())
        self.assertGreater(full.height(), 600 - 32 + 1, "the normal card must not fit here, or this proves nothing")
        plan = self.layout(card, (900, 600))
        self.assertNotIn(" ".join(light_card.iface_(light_card.SUBTITLE).split()[:4]), " ".join(texts(plan).split()))
        self.assertEqual(set(plan.scroll), {"lights"})
        self.assertTrue(hits(plan, "stops"))
        self.assertTrue(hits(plan, "state"))

    def test_too_short_for_compact_the_kit_scrolls_the_card_and_keeps_its_actions(self):
        """Every short view: whatever scrolls, the action row (Place) is whole and outside every scroll window; in
        the views too short for compact, the card scrolls under its heading (the kit's ``card`` section)."""
        kit_scrolled = 0
        for region, scale in SHORT:
            card = light_card.LightCard(long_list())
            card.act("pick", "Lamp 03", Host())
            for offset in (0.0, 80.0, 10000.0):
                plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState(scroll={"card": offset,
                                                                                         "lights": offset}))
                self.assertEqual(plan.scale, scale, region)   # Never below the interface scale (FR-12).
                kit_scrolled += "card" in plan.scroll
                self.assert_footer_whole(plan, "place", 36 * scale, (region, scale, offset))
        self.assertGreater(kit_scrolled, 0, "no view reached the kit's step: the check would prove nothing")

    def test_the_sky_cards_actions_stay_whole_at_any_scroll(self):
        scrolled = 0
        for region, scale in SHORT:
            card = sky_card.SkyCard(today=TODAY)
            card.fold.folded = False
            for offset in (0.0, 80.0, 10000.0):
                plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState(scroll={"card": offset}))
                scrolled += bool(plan.scroll)
                self.assert_footer_whole(plan, "close", 36 * scale, (region, scale, offset))
        self.assertGreater(scrolled, 0)

    def assert_footer_whole(self, plan, action, height, label):
        if any(section["whole"] for section in plan.scroll.values()):
            # Too short for the heading, the footer and a row: everything scrolls, the actions at its end, still on
            # the Tab order (card_kit_fit.auto_scroll's last try).
            self.assertTrue(any(name == action for name, _value in plan.focus_order), label)
            return
        shown = [rect for _value, rect in hits(plan, action) if rect[3] >= height - 0.5]
        self.assertTrue(shown, (label, action, hits(plan, action)))
        rect = shown[-1]   # The footer's (a header x is the same action: the last one Builder.buttons drew).
        for key, section in plan.scroll.items():
            top = section["rect"][1]   # y up: the window's bottom edge.
            self.assertLessEqual(rect[1] + rect[3], top + 0.5, (label, key))


class SecondLimitTests(Layout):
    def test_a_second_limit_under_an_overlay_keeps_whole_rows(self):
        """Review of cbb6b98cdbb, SHOULD-3: the card limits its list by whole rows, then ``Builder.place`` limits it
        again for an overlay it could not know (a shelf, a cover); that window keeps whole rows too, after the wheel
        and after Tab, and the row Tab moved to is in it. Review of d8fad66c626, SHOULD-4: a list that fit its bare
        view, first limited only under the overlay, keeps whole rows as well (held out: a shorter list)."""
        from angelo_agent.ui_kit_rows import row_height
        relimited, first_under_overlay = 0, 0
        for count in (30, 8):
            rows = [dict(ROWS[1], name="Lamp %02d" % i) for i in range(count)]
            for (region, scale), inset in ((view, inset) for view in (((1024, 700), 1.0), ((900, 640), 1.0),
                                                                     ((1400, 1100), 1.5), ((1024, 760), 2.0),
                                                                     ((1600, 1200), 1.0))
                                           for inset in (30.0, 60.0, 90.0, 130.0, 180.0, 300.0, 500.0, 700.0)):
                for offset, focus in ((0.0, None), (37.0, None), (130.0, None), (1e6, None),
                                      (0.0, "Lamp %02d" % (count - 2)), (1e6, "Lamp 02")):
                    card = light_card.LightCard(rows)
                    card.act("pick", "Lamp 03", Host())
                    free = card.layout(VIEW, region[0], region[1], scale, kit.UiState()).scroll.get("lights")
                    ui = kit.UiState(bottom_inset=inset * scale, scroll={"lights": offset * scale})
                    ui.focus = ("pick", focus) if focus else None   # Tab moved to a row out of the window.
                    plan = card.layout(VIEW, region[0], region[1], scale, ui)
                    box = plan.scroll.get("lights")
                    if box is None:   # No window, or the section dropped: the kit scrolls the whole card instead.
                        continue
                    if free is None:
                        first_under_overlay += 1
                    else:
                        relimited += box["rect"][3] < free["rect"][3] - 0.5
                    step = row_height(plan.scale, True)
                    label = (count, region, scale, inset, offset, focus)
                    self.assertAlmostEqual(box["rect"][3] / step, round(box["rect"][3] / step), places=4, msg=label)
                    picks = [(rect, value) for rect, name, value in plan.hits if name == "pick"]
                    self.assertTrue(picks and all(abs(r[3] - step) < 1e-3 for r, _v in picks), ("a row cut", label))
                    if focus:
                        self.assertIn(focus, [value for _r, value in picks], ("Tab's row out of view", label))
        self.assertGreater(relimited, 0, "no overlay limited the list a second time: the check would prove nothing")
        self.assertGreater(first_under_overlay, 0, "no list that fit its bare view was limited under an overlay")

if __name__ == "__main__":
    unittest.main()
