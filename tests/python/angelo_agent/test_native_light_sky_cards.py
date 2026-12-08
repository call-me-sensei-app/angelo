# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card and the Lights card without Blender (``sky_card``, ``light_card``): their layouts (the place,
date, moment, a time only for At a Time, clouds and haze, the sun's height as the choices change, Apply only for a
place it knows, Take Off only with a sky on; the light list, a light's controls once picked, the World with power
only), the requests they hand the systems, and layouts that fit with no overlapping controls at several region sizes
and scales. Contracts: doc/angelo/sky_atmosphere.rst and doc/angelo/light_tools.rst, "The card".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import sys
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, light_card, light_place_card, light_spec, sky_card  # noqa: E402
from angelo_agent import sky_spec  # noqa: E402
from test_native_look_card import VIEW, Host, hits, overlap  # noqa: E402  The same fake view and helpers.

TODAY = dt.date(2026, 6, 21)
# The open When list's options: a popover over the content, whose hits win.
OVERLAY = {"moment", "until", "look", "star", "gobo", "ies", "world", "temperature"}
ROWS = [{"name": "Key Light", "type": "AREA", "energy": 113.1, "on": True, "solo": False, "color": [1, 0.9, 0.8],
         "temperature": 3200.0, "role": "KEY/RIGHT", "gobo": "BLINDS", "ies": None},
        {"name": "Rim Light", "type": "SPOT", "energy": 40.0, "on": False, "solo": False, "color": [1, 1, 1],
         "temperature": None, "role": None, "gobo": None, "ies": "NARROW"},
        {"name": "Moon", "type": "SUN", "energy": 0.3, "on": True, "solo": False, "color": [1, 1, 1],
         "temperature": 4100.0, "role": None, "gobo": None, "ies": None},
        {"name": "World", "type": "WORLD", "energy": 1.0, "on": True, "solo": False, "color": None,
         "temperature": None, "role": None, "gobo": None, "ies": None}]
WORLDS = ["Angelo Sky", "Studio", "World"]


def overlap_area(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def texts(plan):
    """The words the card draws: its text and its kit controls' (titles, subtitles, labels, captions, notices)."""
    words = []
    for op in plan.ops:
        if op[0] in {"text", "mono"}:
            words.append(op[1])
        elif op[0] == "kit":
            words.extend(str(op[3][key]) for key in ("title", "subtitle", "body", "label", "caption", "text")
                         if op[3].get(key))
    return " ".join(words)


class Layout(unittest.TestCase):
    def setUp(self):
        sky_card.SESSION["folded"] = light_card.SESSION["folded"] = None   # No fold choice from another test.

    def layout(self, card, region=(1200, 900), scale=1.0):
        plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState())
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, region[0] + 1e-6)
        self.assertLessEqual(h, region[1] + 1e-6)
        rects = [rect for rect, name, _value in plan.hits if name not in OVERLAY]
        for index, first in enumerate(rects):
            for second in rects[index + 1:]:
                self.assertFalse(overlap(first, second), (first, second))
        return plan


class SkyCardTests(Layout):
    def test_compose_shows_the_sun_for_the_choices(self):
        card = sky_card.SkyCard(today=TODAY)
        plan = self.layout(card)
        self.assertTrue(hits(plan, "apply"))
        self.assertEqual(hits(plan, "take_off"), [])
        self.assertEqual([v for v, _ in hits(plan, "clouds")], list(sky_spec.CLOUD_ORDER))
        self.assertEqual([v for v, _ in hits(plan, "haze")], list(sky_spec.HAZE_ORDER))
        self.assertIn("above the horizon", texts(plan))   # Golden hour in Lisbon on the solstice: 3 degrees up.
        self.assertEqual([v for v, _ in hits(plan, "field")], ["place", "date"])

    def test_at_a_time_adds_the_time_field(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("moment", "TIME", Host())
        self.assertEqual([v for v, _ in hits(self.layout(card), "field")], ["place", "date", "time"])
        card.time.text = "17:40"
        self.assertEqual(card.request()["time"], "17:40")
        self.assertNotIn("moment", card.request())

    def test_blue_hour_says_below(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("moment", "BLUE_HOUR", Host())
        self.assertIn("below the horizon", texts(self.layout(card)))

    def test_an_unknown_place_cannot_apply_and_coordinates_can(self):
        card = sky_card.SkyCard(today=TODAY)
        card.place.text = "Atlantis"
        self.assertEqual(hits(self.layout(card), "apply"), [])   # Disabled: no hit.
        card.place.text = "64.1, -21.9"
        self.assertTrue(hits(self.layout(card), "apply"))
        self.assertEqual(card.request()["place"], {"latitude": 64.1, "longitude": -21.9})

    def test_applied_sky_offers_take_off_and_keeps_its_choices(self):
        card = sky_card.SkyCard({"place": {"city": "Tokyo"}, "date": "2026-12-21", "moment": "SUNRISE",
                                 "clouds": "BROKEN", "haze": "MIST"}, today=TODAY)
        plan = self.layout(card)
        self.assertTrue(hits(plan, "take_off"))
        self.assertEqual((card.place.text, card.moment, card.clouds, card.haze), ("Tokyo", "SUNRISE", "BROKEN", "MIST"))
        self.assertEqual(card.request()["haze"], "MIST")

    def test_night_and_through_the_day(self):
        card = sky_card.SkyCard(today=TODAY, frames=(1, 96))
        self.assertEqual(card.request()["night"], "AUTO")
        self.assertNotIn("animate", card.request())
        card.act("night", None, Host())
        self.assertEqual(card.request()["night"], "OFF")
        card.act("through", None, Host())
        plan = self.layout(card)
        self.assertTrue(hits(plan, "until_open"))
        self.assertIn("frames 1 to 96", texts(plan))
        card.act("until", "BLUE_HOUR", Host())
        self.assertEqual(card.request()["animate"], {"to": "BLUE_HOUR", "frames": [1, 96]})
        self.assertTrue(hits(self.layout(card), "apply"))
        card.act("until_open", None, Host())
        offered = [v for v, _ in hits(self.layout(card), "until")]
        order = sky_spec.MOMENT_ORDER   # Only moments after When (golden hour).
        self.assertEqual(offered, list(order[order.index("GOLDEN_HOUR") + 1:]))
        card.act("moment", order[-1], Host())   # Nothing after it: Until has nothing to offer, no run.
        self.assertEqual(card.later_moments(), ())
        self.assertEqual(hits(self.layout(card), "apply"), [])

    def test_dusk_disables_until_select_and_does_not_swallow_escape(self):
        """MUST 4: empty-option b.select disables the trigger at the kit level (no hit, no Tab stop, no hidden_select)
        and Sky Dusk disables Until, refuses until_open, and never swallows Escape."""
        from types import SimpleNamespace

        ui_empty = kit.UiState()
        b = kit.Builder(VIEW, 1.0, 360, ui_empty, padding=16)
        b.select("empty_open", None, [], None, open=lambda: True, option_action="empty_opt", close_action="empty_close")
        empty_plan = b.place(20, 860, False, (1200, 900))
        self.assertEqual(hits(empty_plan, "empty_open"), [], "empty-option select must have no hit")
        self.assertNotIn(("empty_open", None), empty_plan.focus_order, "empty-option select must not be a Tab stop")
        self.assertIsNone(empty_plan.open_select)
        self.assertIsNone(empty_plan.hidden_select)
        self.assertFalse(kit.has_live_popover(empty_plan, ui_empty))

        card = sky_card.SkyCard(today=TODAY)
        card.act("through", None, Host())
        card.act("moment", "DUSK", Host())
        self.assertEqual(card.later_moments(), ())
        ui = kit.UiState()
        plan = card.layout(VIEW, 1200, 900, 1.0, ui)
        self.assertEqual(hits(plan, "until_open"), [], "Dusk Until trigger must be disabled (no hit)")
        self.assertNotIn(("until_open", None), plan.focus_order, "Dusk Until trigger must not be a Tab stop")
        until_ops = [op[3] for op in plan.ops if op[0] == "kit" and op[1] == "select" and op[3].get("action") == "until_open"]
        self.assertEqual(len(until_ops), 1)
        self.assertFalse(until_ops[0]["enabled"])
        self.assertIsNone(plan.open_select)
        self.assertIsNone(plan.hidden_select)
        self.assertFalse(kit.has_live_popover(plan, ui))
        card.act("until_open", None, Host())
        self.assertFalse(card.until_open, "act('until_open') at Dusk must not set until_open")
        plan2 = card.layout(VIEW, 1200, 900, 1.0, ui)
        self.assertIsNone(plan2.open_select)
        self.assertIsNone(plan2.hidden_select)
        self.assertFalse(kit.has_live_popover(plan2, ui))
        esc = SimpleNamespace(type='ESC', value='PRESS', unicode='', ctrl=False, oskey=False, shift=False, is_repeat=False)
        actions = []
        self.assertFalse(kit.popover_key(plan2, ui, esc, lambda a, v: actions.append((a, v))),
                         "Escape must not be swallowed by popover_key at Dusk")
        self.assertFalse(card.key_event(esc, Host()), "Escape must not be swallowed by SkyCard.key_event at Dusk")
        self.assertEqual(actions, [])

    def test_a_list_near_the_bottom_opens_upward(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("through", None, Host())
        card.act("moment", "MORNING", Host())
        card.act("until_open", None, Host())
        for region in ((1400, 900), (1280, 760), (1024, 700)):
            plan = self.layout(card, region)
            window = plan.scroll.get("card")
            if window:   # A short view scrolls the card: the person has scrolled down to Until to open it.
                plan = card.layout(VIEW, region[0], region[1], 1.0,
                                   kit.UiState(scroll={"card": window["content"] - window["visible"]}))
            rows = [rect for rect, name, _v in plan.hits if name == "until"]
            self.assertEqual(len(rows), len(sky_spec.MOMENT_ORDER) - sky_spec.MOMENT_ORDER.index("MORNING") - 1)
            self.assertTrue(all(r[1] >= 0 and r[1] + r[3] <= region[1] for r in rows),
                            "every option is inside the %d x %d region" % region)

    def test_small_regions_and_scales_fit(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("through", None, Host())
        card.act("moment", "TIME", Host())
        for region, scale in (((900, 760), 1.0), ((1400, 1100), 1.5), ((760, 620), 0.8)):
            self.layout(card, region, scale)

    def test_every_choice_has_a_label(self):
        self.assertEqual(set(sky_card.MOMENT_LABELS), set(sky_spec.MOMENT_ORDER) | {"TIME"})
        self.assertEqual(set(sky_card.CLOUD_LABELS), set(sky_spec.CLOUD_ORDER))
        self.assertEqual(set(sky_card.HAZE_LABELS), set(sky_spec.HAZE_ORDER))

    def test_location_is_not_the_verb_place(self):
        """LS-1: the field is "Location" in its own context; "Place" stays the Lights card's button."""
        self.assertEqual((sky_card.LOCATION, light_card.PLACE), ("Location", "Place"))
        self.assertIn("Location", texts(self.layout(sky_card.SkyCard(today=TODAY))))

    def test_a_date_is_typed_in_the_languages_order(self):
        """LS-6: the date field follows the language's order; the request keeps ISO; a wrong date names the order."""
        card = sky_card.SkyCard(today=TODAY)
        self.assertEqual((card.date.text, card.request()["date"]), ("2026-06-21", "2026-06-21"))
        from angelo_agent import sky_card_dates   # The card's dates as typed (split out of sky_card).
        german = mock.patch.object(sky_card_dates, "date_entry_template", lambda: "{day}.{month}.{year}")
        with german:
            self.assertEqual(sky_card.date_text("2026-11-26"), "26.11.2026")
            self.assertEqual(sky_card.parse_date("26.11.2026"), "2026-11-26")
            self.assertEqual(sky_card.parse_date("3/2/2027"), "2027-02-03")   # Any separators.
            self.assertEqual(sky_card.parse_date("2026-11-26"), "2026-11-26")   # ISO in every language.
            self.assertIsNone(sky_card.parse_date("31.02.2026"))
            self.assertEqual(sky_card.date_hint(), "DD.MM.YYYY")
            card = sky_card.SkyCard({"place": {"city": "Lisbon"}, "date": "2026-12-21", "moment": "NOON"},
                                    today=TODAY)
            self.assertEqual(card.date.text, "21.12.2026")
            self.assertEqual(card.request()["date"], "2026-12-21")
            card.date.text = "21.13.2026"
            with self.assertRaises(sky_spec.SkyError) as caught:
                card.request()
            self.assertIn("DD.MM.YYYY", str(caught.exception))
        self.assertIn("21 June 2026", texts(self.layout(sky_card.SkyCard(today=TODAY))))   # The date in words.

    def test_through_the_day_names_the_chosen_times(self):
        """LS-5: the caption names the times, never the other fields' labels."""
        card = sky_card.SkyCard(today=TODAY, frames=(1, 96))
        card.act("through", None, Host())
        words = texts(self.layout(card))
        self.assertIn("from Golden Hour to Sunset across frames 1 to 96", words)
        self.assertNotIn("When to Until", words)
        card.act("moment", "TIME", Host())
        card.time.text = "15:30"
        self.assertIn("from 15:30 to Sunset", texts(self.layout(card)))

    def test_take_off_is_explained_only_beside_it(self):
        """LS-7: no sky on, no mention of Take Off; with one on, the note sits above it."""
        self.assertNotIn("Take Off", texts(self.layout(sky_card.SkyCard(today=TODAY))))
        card = sky_card.SkyCard({"place": {"city": "Tokyo"}, "date": "2026-12-21", "moment": "SUNRISE"}, today=TODAY)
        self.assertIn("Take Off puts your World back", texts(self.layout(card)))

    def test_choices_become_lists_when_a_label_would_not_fit(self):
        """LS-2: Clouds and Haze are segments while every label fits its segment, else a list; never cut."""
        card = sky_card.SkyCard(today=TODAY)
        wide = self.layout(card, (1600, 1000))
        self.assertEqual(len(hits(wide, "haze")), 5)
        long_words = {key: label * 3 for key, label in sky_card.HAZE_LABELS.items()}   # A long translation.
        with mock.patch.dict(sky_card.HAZE_LABELS, long_words):
            plan = self.layout(card, (1600, 1000))
            self.assertEqual(hits(plan, "haze"), [])
            self.assertEqual([v for v, _ in hits(plan, "choice_open")], ["haze"])
            self.assertEqual(len(hits(plan, "clouds")), 5)   # Clouds still fit: only the list that must change.
            card.act("choice_open", "haze", Host())   # The open list is a popover over the content.
            opened = card.layout(VIEW, 1600, 1000, 1.0, kit.UiState())
            self.assertEqual([v for v, _ in hits(opened, "haze")], list(sky_spec.HAZE_ORDER))
            card.act("haze", "MIST", Host())
            self.assertEqual((card.haze, card.open_choice), ("MIST", None))

    def test_the_card_keeps_clear_of_the_camera_frame(self):
        """LS-3: the card goes where it covers least of the camera frame, with no scrim over the live sky."""
        card = sky_card.SkyCard(today=TODAY)
        card.frame = (80, 150, 700, 600)   # The frame on the left of a wide view.
        plan = self.layout(card, (1800, 1000))
        self.assertEqual(overlap_area(plan.card, card.frame), 0)
        self.assertFalse([op for op in plan.ops if op[0] == "scrim"])
        card.frame = (1000, 150, 700, 600)   # Now on the right: the card moves left of it.
        card.fold.corner = None
        self.assertEqual(overlap_area(self.layout(card, (1800, 1000)).card, card.frame), 0)

    def test_where_every_corner_hides_the_frame_it_opens_folded(self):
        """CK-1 (card_fold, decided "a+1+2"): a 1024 x 700 window's 3D view with the camera frame centred hides more
        than a quarter of it in every corner, so the card opens folded to a title saying what the sky is for; it is a
        corner card then (the scene can be orbited), its title row opens it, and open over the frame it peeks."""
        from angelo_agent import card_fold, card_keep_clear as keep
        card = sky_card.SkyCard({"place": {"city": "Lisbon"}, "date": "2026-06-21", "moment": "GOLDEN_HOUR",
                                 "clouds": "SCATTERED"}, today=TODAY)
        card.frame = (20, 40, 620, 500)   # The frame of a 663 x 580 view through the camera.
        plan = self.layout(card, (663, 580))
        self.assertTrue(card.fold.folded)
        self.assertFalse(card.modal)
        self.assertLess(plan.card[3], 120)
        self.assertLessEqual(keep.covered(plan.card, card.frame), keep.COVER_LIMIT)
        self.assertIn(card_fold.title("Sky and Sun", ["Lisbon", "Golden Hour", "Scattered"]),
                      " ".join(texts(plan).split()))   # Its lines, however it wraps.
        self.assertEqual(hits(plan, "apply"), [])
        self.assertEqual([v for v, _ in hits(plan, "move")], ["expand"])   # The whole title row opens it.
        self.assertEqual([v for v, _ in hits(plan, "collapse")], [None])
        card.act("expand", None, Host())
        opened = self.layout(card, (663, 580))
        self.assertFalse(card.fold.folded)
        self.assertTrue(card.modal)
        # The card never shrinks (FR-12), so in this short view its choices scroll; Apply is the kit's footer, whole in
        # view and on the Tab order at any scroll offset, never scrolled away.
        self.assertIn(("apply", None), opened.focus_order)
        self.assertTrue(opened.scroll, "the view must be short enough to scroll, or this proves nothing")
        for offset in (0.0, 60.0, 10000.0):
            scrolled = card.layout(VIEW, 663, 580, 1.0, kit.UiState(scroll={key: offset for key in opened.scroll}))
            shown = [rect for _, rect in hits(scrolled, "apply")]
            self.assertEqual(len(shown), 1, offset)
            self.assertAlmostEqual(shown[0][3], 36, delta=0.5, msg=offset)   # Whole, not a sliver.
            for section in scrolled.scroll.values():   # Below the window, not inside it (y up).
                self.assertLessEqual(shown[0][1] + shown[0][3], section["rect"][1] + 0.5, offset)
        self.assertIsNotNone(opened.peek)   # See-through while the pointer is elsewhere.
        self.assertEqual([v for v, _ in hits(opened, "move")], [None])   # Open, the title bar only drags it.
        card.frame = (20, 40, 200, 150)   # The view orbits: the person's choice stands.
        self.layout(card, (663, 580))
        self.assertFalse(card.fold.folded)
        card.frame = (20, 40, 620, 500)   # Opened again this session: as the person left it.
        again = sky_card.SkyCard(today=TODAY)
        again.frame = card.frame
        self.layout(again, (663, 580))
        self.assertFalse(again.fold.folded)

    def test_clear_of_the_frame_it_opens_open_and_solid(self):
        card = sky_card.SkyCard(today=TODAY)
        card.frame = (80, 150, 700, 600)
        plan = self.layout(card, (1800, 1000))
        self.assertFalse(card.fold.folded)
        self.assertIsNone(plan.peek)

    def test_folding_ends_a_field_edit_and_closes_the_lists(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("field", "place", Host())
        card.act("moment_open", None, Host())
        card.act("collapse", None, Host())
        self.assertTrue(card.fold.folded)
        self.assertFalse(card.place.editing or card.moment_open)
        self.assertEqual(hits(self.layout(card), "field"), [])

    def test_its_title_bar_drags_it_and_it_stays_where_it_is_put(self):
        card = sky_card.SkyCard(today=TODAY)
        self.layout(card, (1600, 1000))
        card.drag(300, 950)
        plan = self.layout(card, (1600, 1000))
        self.assertEqual((round(plan.card[0]), round(plan.card[1] + plan.card[3])), (300, 950))
        card.frame = (250, 300, 600, 500)   # Over the frame now: it is not moved again.
        self.assertEqual(self.layout(card, (1600, 1000)).card[0], plan.card[0])

    def test_the_header_buttons_come_last_in_tab_order(self):
        order = self.layout(sky_card.SkyCard(today=TODAY)).focus_order
        self.assertEqual(order[-2:], [("collapse", None), ("close", None)])

    def test_a_short_view_is_compact(self):
        card = sky_card.SkyCard(today=TODAY)
        self.assertIn("same in EEVEE and Cycles", texts(self.layout(card, (1400, 1000))))
        words = texts(self.layout(card, (1000, 700)))
        self.assertNotIn("same in EEVEE and Cycles", words)
        self.assertNotIn("its phase and its light", words)

    def test_compass(self):
        self.assertEqual([sky_card.compass(a) for a in (0, 44, 46, 90, 181, 270, 350)],
                         ["N", "NE", "NE", "E", "S", "W", "N"])


class LightCardTests(Layout):
    def test_list_and_picked_controls(self):
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        plan = self.layout(card)
        self.assertEqual([v for v, _ in hits(plan, "pick")], ["Key Light", "Rim Light", "Moon", "World"])
        self.assertEqual(hits(plan, "stops"), [])
        self.assertIn("3200 K", texts(plan))
        self.assertIn("off", texts(plan))
        card.act("pick", "Key Light", Host())
        plan = self.layout(card)
        self.assertEqual([v for v, _ in hits(plan, "state")], ["ON", "OFF", "SOLO"])
        self.assertEqual(len(hits(plan, "stops")), 4)
        self.assertIn("Tungsten · 3200 K", texts(plan))   # No English thousands mark in any language.
        card.act("open", "colour", Host())
        self.assertEqual([v for v, _ in hits(self.layout(card), "temperature")],
                         [str(k) for k in light_card.TEMPERATURE_LABELS])
        card.act("open", "colour", Host())
        self.assertTrue(hits(plan, "place") and hits(plan, "select"))
        self.assertEqual([v for v, _ in hits(plan, "open")], ["colour", "gobo", "ies"])
        self.assertIn("Blinds", texts(plan))
        card.act("open", "gobo", Host())
        self.assertEqual([v for v, _ in hits(self.layout(card), "gobo")], list(light_card.GOBO_LABELS))

    def test_a_sun_has_no_pattern(self):
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        card.act("pick", "Moon", Host())
        plan = self.layout(card)
        self.assertEqual([v for v, _ in hits(plan, "open")], ["colour"])   # A sun has a colour, no pattern.
        self.assertIn("infinitely far", texts(plan))

    def test_place_refuses_a_pick_deleted_before_the_click(self):
        """W-20 review r7/r8 MUST: the picked light deleted between drawing Place and its click is said on the card
        (GONE), which stays; a second queued Place click before redraw stays refused too, never calling _run with
        light=""; picking another live light works again, and a stale Place click on the World or after another
        action on the deleted pick never starts Place."""
        from angelo_agent.card_identity import GONE
        from angelo_agent.ui_text import iface_

        class Deleted:   # A held pick whose object is gone (card_identity.Ref after deletion).
            last = "Key Light"

            def __bool__(self):
                return True

            def get(self):
                return None

        gone = iface_(GONE, name="Key Light")
        card, host, runs = light_card.LightCard([dict(row) for row in ROWS], WORLDS), Host(), []
        card.act("pick", "Key Light", host)
        self.assertTrue(hits(self.layout(card), "place"))   # Drawn with Place cached before the deletion.
        card._picked = Deleted()
        with mock.patch.object(card, "_run", lambda *args, **kwargs: runs.append((args, kwargs))):
            card.act("place", None, host)
            card.act("place", None, host)   # Queued second click against the cached Place button before redraw.
        self.assertEqual((runs, host.closed, card.error), ([], None, gone))
        redrawn = self.layout(card)
        self.assertEqual(hits(redrawn, "place"), [])
        self.assertIn(gone, texts(redrawn))
        # Picking another live light restores Place and starts on that light.
        card.act("pick", "Rim Light", host)
        self.assertTrue(hits(self.layout(card), "place"))
        with mock.patch.object(card, "_run", lambda *args, **kwargs: runs.append((args, kwargs)) or False):
            card.act("place", None, host)
        self.assertEqual((runs, host.closed), ([((host, "light_place"), {"light": "Rim Light"})], "done"))
        # A stale Place click after switching to the World (before redraw) never starts Place.
        card, host, runs = light_card.LightCard([dict(row) for row in ROWS], WORLDS), Host(), []
        card.act("pick", "World", host)
        with mock.patch.object(card, "_run", lambda *args, **kwargs: runs.append((args, kwargs))):
            card.act("place", None, host)
        self.assertEqual((runs, host.closed), ([], None))

    def test_cached_light_controls_keep_gone_before_redraw(self):
        """Cached adjust/shape clicks after the picked light is deleted keep GONE across repeated dispatches before
        redraw and never pass None to light_system.adjust, light_shape, or Place."""
        from types import SimpleNamespace
        import angelo_agent
        from angelo_agent.card_identity import GONE
        from angelo_agent.ui_text import iface_

        class Deleted:
            last = "Key Light"

            def __bool__(self):
                return True

            def get(self):
                return None

        gone = iface_(GONE, name="Key Light")
        adjust_calls, shape_calls, runs = [], [], []
        fake_bpy = SimpleNamespace(ops=SimpleNamespace(ed=SimpleNamespace(undo_push=lambda **_kw: None)))
        fake_system = SimpleNamespace(lights=lambda _scene: [],
                                      adjust=lambda *args: adjust_calls.append(args))
        fake_shape = SimpleNamespace(set_gobo=lambda *args: shape_calls.append(("gobo", args)),
                                     set_ies=lambda *args: shape_calls.append(("ies", args)))
        missing = object()
        swapped = {"bpy": fake_bpy, "angelo_agent.light_system": fake_system, "angelo_agent.light_shape": fake_shape}
        saved_modules = {k: sys.modules.get(k, missing) for k in swapped}
        saved_attrs = {k: getattr(angelo_agent, k, missing) for k in ("light_system", "light_shape")}
        sys.modules.update(swapped)
        angelo_agent.light_system, angelo_agent.light_shape = fake_system, fake_shape
        try:
            for first_action in (("state", "ON"), ("stops", "1"), ("temperature", "3200"),
                                 ("gobo", "BLINDS"), ("ies", "NARROW")):
                card, host = light_card.LightCard([dict(row) for row in ROWS], WORLDS), Host()
                card._picked = Deleted()
                with mock.patch.object(card, "_scene", lambda: SimpleNamespace(name="Main")), \
                        mock.patch.object(card, "_run", lambda *args, **kwargs: runs.append((args, kwargs))):
                    card.act(first_action[0], first_action[1], host)
                    card.act(first_action[0], first_action[1], host)
                    card.act("place", None, host)
                self.assertEqual((adjust_calls, shape_calls, runs, host.closed, card.error),
                                 ([], [], [], None, gone), first_action)
        finally:
            for key, value in saved_modules.items():
                if value is missing:
                    sys.modules.pop(key, None)
                else:
                    sys.modules[key] = value
            for key, value in saved_attrs.items():
                if value is missing:
                    delattr(angelo_agent, key)
                else:
                    setattr(angelo_agent, key, value)

    def test_stale_select_on_deleted_pick_keeps_gone_and_leaves_selection_untouched(self):
        """NIT: stale Select on a deleted pick asserted on its own with a live launch layer and a namesake light."""
        from types import SimpleNamespace
        from angelo_agent import launch_view
        from angelo_agent.card_identity import GONE
        from angelo_agent.ui_text import iface_

        class Deleted:
            last = "Key Light"

            def __bool__(self):
                return True

            def get(self):
                return None

        select_calls = []

        class FakeLight:
            def __init__(self, name):
                self.name = name

            def select_set(self, flag, view_layer=None):
                select_calls.append((self.name, flag, view_layer))

        class LayerObjs(list):
            pass

        other, namesake = FakeLight("Rim Light"), FakeLight("Key Light")
        objs = LayerObjs([other, namesake])
        objs.active = other
        layer = SimpleNamespace(objects=objs)
        card, host = light_card.LightCard([dict(row) for row in ROWS], WORLDS), Host()
        host.window = lambda: SimpleNamespace(view_layer=layer)
        card._picked = Deleted()
        gone = iface_(GONE, name="Key Light")
        with mock.patch.object(launch_view, "layer_of", lambda _card, _win: layer):
            card.act("select", None, host)
            self.assertEqual((card.error, card._picked, host.closed, select_calls, objs.active),
                             (gone, None, None, [], other))
            card.act("select", None, host)   # Second queued click before redraw keeps GONE and touches nothing.
            self.assertEqual((card.error, card._picked, host.closed, select_calls, objs.active),
                             (gone, None, None, [], other))

    def test_spot_to_sun_and_branching_fields_invalidate_version_and_relayout(self):
        """LightCard.version() tracks type, color, gobo, ies, and (when World is picked) worlds so Spot -> Sun
        invalidates plan_key and relayouts to SUN_NO_GOBO without draw-time card.act()."""
        rows = [dict(row, color=list(row["color"]) if row["color"] is not None else None) for row in ROWS]
        worlds = list(WORLDS)
        card = light_card.LightCard(rows, worlds)
        card.act("pick", "Rim Light", Host())
        plan1 = self.layout(card)
        v1 = card.version()
        self.assertEqual([v for v, _ in hits(plan1, "open")], ["colour", "gobo", "ies"])
        self.assertNotIn(light_card.SUN_NO_GOBO, " ".join(texts(plan1).split()))
        rows[1]["type"] = "SUN"
        v2 = card.version()
        self.assertNotEqual(v2, v1, "Spot -> Sun must change LightCard.version()")
        plan2 = self.layout(card)
        self.assertEqual([v for v, _ in hits(plan2, "open")], ["colour"])
        self.assertIn(light_card.SUN_NO_GOBO, " ".join(texts(plan2).split()))
        rows[0]["color"][0] = 0.25
        v3 = card.version()
        self.assertNotEqual(v3, v2, "in-place color change must change LightCard.version()")
        rows[0]["gobo"] = "LEAVES"
        v4 = card.version()
        self.assertNotEqual(v4, v3, "gobo change must change LightCard.version()")
        rows[0]["ies"] = "FLOOD"
        v5 = card.version()
        self.assertNotEqual(v5, v4, "ies change must change LightCard.version()")
        card.act("pick", "World", Host())
        vw1 = card.version()
        worlds.append("Dusk World")
        vw2 = card.version()
        self.assertNotEqual(vw2, vw1, "worlds change while World is picked must change LightCard.version()")

    def test_the_world_has_power_only(self):
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        card.act("pick", "World", Host())
        plan = self.layout(card)
        self.assertEqual(hits(plan, "state"), [])
        self.assertEqual(hits(plan, "temperature"), [])
        self.assertEqual(len(hits(plan, "stops")), 4)
        self.assertEqual(hits(plan, "place"), [])
        self.assertEqual([v for v, _ in hits(plan, "open")], ["world"])
        self.assertTrue(hits(plan, "hdris"))
        card.act("open", "world", Host())
        self.assertEqual([v for v, _ in hits(self.layout(card), "world")], WORLDS)

    def test_empty_scene_says_how_to_start(self):
        plan = self.layout(light_card.LightCard([]))
        self.assertIn("No lights yet", texts(plan))
        self.assertTrue(hits(plan, "rig"))

    def test_a_long_list_scrolls_inside_the_region(self):
        rows = [dict(ROWS[1], name="Lamp %02d" % i) for i in range(40)]
        card = light_card.LightCard(rows)
        card.act("pick", "Lamp 03", Host())
        for region, scale in (((900, 600), 1.0), ((1400, 1100), 1.5), ((760, 520), 0.8)):
            plan = self.layout(card, region, scale)
            self.assertTrue(hits(plan, "stops"))   # The controls stay in view below the scrolling list.

    def test_power_steps_say_stops_with_one_minus(self):
        """LS-9: the steps are labelled as stops and use one minus sign (U+2212)."""
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        card.act("pick", "Key Light", Host())
        plan = self.layout(card)
        self.assertIn("Power (stops)", texts(plan))
        labels = [label for _value, label in light_card.STEPS]
        self.assertEqual(labels, ["\u22121", "\u2212\u2153", "+\u2153", "+1"])
        self.assertFalse(any("-" in label for label in labels))

    def test_a_long_list_shows_whole_rows(self):
        """LS-11: a list cut by the region shows whole rows only, at any scroll."""
        from angelo_agent.ui_kit_rows import row_height
        rows = [dict(ROWS[1], name="Lamp %02d" % i) for i in range(12)]
        card = light_card.LightCard(rows)
        card.act("pick", "Lamp 03", Host())
        for region, scale in (((1024, 700), 1.0), ((900, 600), 1.0), ((1400, 1100), 1.5)):
            for offset in (0.0, 20.0, 80.0, 1000.0):
                ui = kit.UiState()
                ui.scroll["lights"] = offset * scale
                plan = card.layout(VIEW, region[0], region[1], scale, ui)
                box = plan.scroll.get("lights")
                if box is None:
                    continue
                step = row_height(plan.scale, True)   # The scale the card was fitted at.
                self.assertAlmostEqual(box["rect"][3] / step, round(box["rect"][3] / step), places=4)
                picks = [rect for rect, name, _v in plan.hits if name == "pick"]
                self.assertTrue(all(abs(r[3] - step) < 1e-3 for r in picks), "every row shown whole")

    def test_the_card_moves_off_a_small_light(self):
        """CK-1: a light much smaller than the card still moves it to the corner that leaves it clear, even from the
        card's usual top-right corner (the corner kept only while it covers no more than a quarter of the light)."""
        from angelo_agent import card_keep_clear as keep
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        card.act("pick", "Key Light", Host())
        region = (1024, 700)
        usual = self.layout(card, region).card
        card.body = (usual[0] + 60, usual[1] + usual[3] - 200, 160, 160)   # The light under the usual corner.
        card.fold.corner = None
        moved = self.layout(card, region).card
        self.assertGreater(keep.overlap(usual, card.body), 0)
        self.assertEqual(keep.overlap(moved, card.body), 0)

    def test_the_lights_card_folds_to_a_title_naming_the_picked_light(self):
        """CK-1 (card_fold): its chevron folds it to its title bar, which names the picked light; the title row opens
        it again. Over the picked light, it peeks."""
        from angelo_agent import card_keep_clear as keep
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        self.assertFalse(card.modal)
        card.act("pick", "Key Light", Host())
        open_plan = self.layout(card, (1024, 700))
        card.act("collapse", None, Host())
        folded = self.layout(card, (1024, 700))
        self.assertLess(folded.card[3], open_plan.card[3] / 2)
        self.assertIn("Lights · Key Light", " ".join(texts(folded).split()))
        self.assertEqual(hits(folded, "pick"), [])
        self.assertEqual([v for v, _ in hits(folded, "move")], ["expand"])
        card.act("expand", None, Host())
        self.assertIsNone(self.layout(card, (1024, 700)).peek)   # Clear of the light: solid.
        card.body = ((0, 0, 1024, 700),)   # The light's rect under the card in every corner.
        opened = self.layout(card, (1024, 700))
        self.assertFalse(card.fold.folded)   # Folding is the person's choice once the card is open.
        self.assertTrue(hits(opened, "pick"))
        self.assertGreater(keep.covered(opened.card, card.body[0]), keep.COVER_LIMIT)
        self.assertIsNotNone(opened.peek)   # See-through while the pointer is elsewhere.

    def test_the_lights_card_stays_where_it_is_dragged(self):
        card = light_card.LightCard([dict(row) for row in ROWS], WORLDS)
        self.layout(card, (1600, 1000))
        card.drag(200, 950)
        plan = self.layout(card, (1600, 1000))
        self.assertEqual((round(plan.card[0]), round(plan.card[1] + plan.card[3])), (200, 950))

    def test_rig_lights_is_a_button(self):
        """LS-12: Add rig lights has a button's shape (secondary), not a bare label's."""
        plan = self.layout(light_card.LightCard([dict(row) for row in ROWS], WORLDS))
        styles = [op[3] for op in plan.ops if op[0] == "button" and op[2] == light_card.RIG]
        self.assertEqual(styles, ["secondary"])

    def test_colours_are_light_specs(self):
        self.assertEqual(set(light_card.TEMPERATURE_LABELS) - {0}, set(light_spec.TEMPERATURES))

    def test_subtitle(self):
        self.assertEqual(light_card.subtitle(ROWS[0]), "Area · 113 W · 3200 K")
        self.assertEqual(light_card.subtitle(ROWS[2]), "Sun · strength 0.3 · 4100 K")
        self.assertEqual(light_card.subtitle(ROWS[3]), "World · strength 1")


if __name__ == "__main__":
    unittest.main()


class PlaceCardTests(Layout):
    def test_keys_and_live_values(self):
        card = light_place_card.PlaceCard("Highlight")
        plan = self.layout(card)
        self.assertIn("Point at a surface to place the light", texts(plan))
        self.assertIn("Ctrl+Wheel", texts(plan))
        self.assertIn("the point stays", texts(plan))   # LS-8: plain English ("the point stays as bright").
        self.assertEqual(plan.hits, [])   # It takes no input: the tool owns the pointer.
        card.show("Shadow", "2.4 m", "70.1 W")
        self.assertIn("2.4 m from the point · 70.1 W", texts(self.layout(card)))
        self.assertIn("Place Light · Shadow", texts(self.layout(card)))
        for region, scale in (((900, 600), 1.0), ((1400, 1100), 1.5), ((760, 520), 0.8)):
            self.layout(card, region, scale)
