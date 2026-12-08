# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card's Weather, Star and Key rows (``sky_card``), without Blender. Contract:
doc/angelo/sky_atmosphere.rst, "The card", "Looks", "The star", "Keys"."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import sky_card, sky_looks, sky_star  # noqa: E402
from test_native_light_sky_cards import Layout, texts  # noqa: E402
from test_native_look_card import Host, hits  # noqa: E402

TODAY = dt.date(2026, 6, 21)
KEYED = {"place": {"city": "Rome"}, "date": "2026-07-01",
         "keys": [{"frame": 10, "moment": "SUNRISE"}, {"frame": 50, "moment": "NOON", "look": "FOG",
                                                       "star": "RED_DWARF"}]}


class WeatherStarKeyTests(Layout):
    def test_a_look_replaces_the_clouds_and_haze_rows(self):
        card = sky_card.SkyCard(today=TODAY)
        plan = self.layout(card)
        self.assertTrue(hits(plan, "look_open") and hits(plan, "clouds") and hits(plan, "haze"))
        card.act("look_open", None, Host())
        offered = [v for v, _ in hits(self.layout(card), "look")]
        self.assertEqual(offered, ["NONE"] + list(sky_looks.LOOK_ORDER))
        card.act("look", "STORM", Host())
        plan = self.layout(card)
        self.assertFalse(hits(plan, "clouds") or hits(plan, "haze"))
        request = card.request()
        self.assertEqual(request["look"], "STORM")
        self.assertNotIn("clouds", request)
        self.assertIn("Storm", card.folded_title())

    def test_star_row(self):
        card = sky_card.SkyCard(today=TODAY)
        card.act("star_open", None, Host())
        self.assertEqual([v for v, _ in hits(self.layout(card), "star")], list(sky_star.STAR_ORDER))
        card.act("star", "ORANGE_DWARF", Host())
        self.assertEqual(card.request()["star"], "ORANGE_DWARF")
        self.assertNotIn("star", sky_card.SkyCard(today=TODAY).request())   # The sun is the default, unstated.
        line, _warning = card.preview()
        self.assertTrue(line)

    def test_key_at_frame_is_an_action(self):
        card = sky_card.SkyCard(today=TODAY, frames=(1, 96), current=33)
        plan = self.layout(card)
        self.assertTrue(hits(plan, "key") and hits(plan, "apply"))
        self.assertEqual([k["frame"] for k in card.request(key=True)["keys"]], [33])   # A still sky: keys start.
        self.assertNotIn("key", card.request())
        self.assertNotIn("key", card.preview_request())   # A still sky previews still.
        card.act("through", None, Host())
        self.assertEqual(hits(self.layout(card), "key"), [])   # A run through one day, or keys.

    def test_a_keyed_sky_opens_on_its_key(self):
        card = sky_card.SkyCard(KEYED, today=TODAY, frames=(1, 96), current=60)
        self.assertEqual((card.moment, card.look, card.star), ("NOON", "FOG", "RED_DWARF"))
        self.assertIn("10, 50", texts(self.layout(card)))
        self.assertEqual([k["frame"] for k in card.preview_request()["keys"]], [10, 50, 60])   # With this key.
        early = sky_card.SkyCard(KEYED, today=TODAY, frames=(1, 96), current=1)
        self.assertEqual(early.moment, "SUNRISE")
        between = sky_card.SkyCard(KEYED, today=TODAY, frames=(1, 96), current=49)
        self.assertEqual(between.moment, "SUNRISE")

    def test_a_keyed_sky_goes_back_whole_and_keys_join_the_opened_timeline(self):
        # Review of 4706c1cfda6, MUST-1: Cancel and the history mark put back every key, never the one shown; a key
        # joins the keys the card opened with, whatever a preview (Through the Day) left on the scene.
        keyed = dict(KEYED, keys=[dict(k, north=30.0) if k["frame"] == 50 else k for k in KEYED["keys"]])
        keyed["keys"][1]["sun_temperature"] = 4100.0
        card = sky_card.SkyCard(keyed, today=TODAY, frames=(1, 96), current=50)
        self.assertEqual(card.live.applied, keyed)
        card.act("through", None, Host())
        card.act("through", None, Host())
        joined = card.request(key=True)
        self.assertEqual([k["frame"] for k in joined["keys"]], [10, 50])
        edited = next(k for k in joined["keys"] if k["frame"] == 50)
        self.assertEqual((edited["north"], edited["sun_temperature"]), (30.0, 4100.0))   # Untouched: kept.
        card.act("star", "SUN", Host())   # A changed control replaces its group, stated in full.
        edited = next(k for k in card.request(key=True)["keys"] if k["frame"] == 50)
        self.assertEqual(edited["star"], "SUN")
        self.assertNotIn("sun_temperature", edited)
        card.act("look", "NONE", Host())
        edited = next(k for k in card.request(key=True)["keys"] if k["frame"] == 50)
        self.assertEqual((edited["look"], edited["haze"]), ("NONE", card.haze))
        from angelo_agent import sky_keys, sky_spec
        frames = dict(sky_keys.expand(card.request(key=True)))
        self.assertEqual(sky_spec.resolve(frames[50], today=TODAY)["star"]["temperature"], 5772.0)

    def test_key_at_frame_keeps_what_the_person_did_not_change(self):
        # Review of b2b2c79fc89, MUST-1: a still sky at a clock time keyed as it is keeps its time; a key whose sun is
        # stated directly stays one when only its star changes (no date or place added) and the card shows its sun;
        # changing only the haze keeps a key's fractional cover, its deck's height and its aerosols.
        still = sky_card.SkyCard({"place": {"city": "Stockholm"}, "date": "2026-02-02",
                                  "time": "08:30"}, today=TODAY, frames=(1, 96), current=12)
        key = still.request(key=True)["keys"][0]
        self.assertEqual((key.get("time"), key.get("moment")), ("08:30", None))
        stated = {"keys": [{"frame": 5, "sun": {"elevation": 30.0, "azimuth": 100.0}},
                           {"frame": 20, "place": {"city": "Rome"}, "date": "2026-07-01", "moment": "NOON",
                            "clouds": 0.3, "cloud_altitude": 900.0, "aerosols": 2.0}]}
        card = sky_card.SkyCard(stated, today=TODAY, frames=(1, 96), current=5)
        card.act("star", "RED_DWARF", Host())
        key = dict((k["frame"], k) for k in card.request(key=True)["keys"])[5]
        self.assertEqual(key["sun"], {"elevation": 30.0, "azimuth": 100.0})
        self.assertFalse({"place", "date", "time", "moment"} & set(key))
        line, warning = card.preview()
        self.assertTrue(line and "30" in line and not warning, (line, warning))
        self.assertTrue(hits(self.layout(card), "key"))
        card = sky_card.SkyCard(stated, today=TODAY, frames=(1, 96), current=20)
        card.act("haze", "FOG", Host())
        key = dict((k["frame"], k) for k in card.request(key=True)["keys"])[20]
        self.assertEqual((key["clouds"], key["cloud_altitude"], key["aerosols"], key["haze"]), (0.3, 900.0, 2.0, "FOG"))

    def test_a_key_starts_from_the_opened_sky_and_its_implicit_defaults(self):
        # Review of a746210ad52, MUST-1: the first key on a still sky starts from that sky, so a stated UTC offset and
        # a directly stated sun survive an edit of the weather or the star; an edit to a dated key with no place keeps
        # the resolver's default place (45 N, 0) rather than the card's Lisbon (held out: other offsets and fields).
        from angelo_agent import sky_keys, sky_spec
        for offset, field, value in ((9.0, "star", "RED_DWARF"), (-3.5, "look", "STORM"), (5.75, "night", None)):
            still = {"place": {"latitude": 35.0, "longitude": 139.0, "utc_offset": offset}, "date": "2026-05-01",
                     "time": "08:30"}
            card = sky_card.SkyCard(still, today=TODAY, frames=(1, 96), current=20)
            if value is not None:
                card.act(field, value, Host())
            key = card.request(key=True)["keys"][0]
            self.assertEqual((key["place"].get("utc_offset"), key["time"], key["frame"]), (offset, "08:30", 20))
            self.assertEqual(sky_spec.resolve(dict(sky_keys.expand(card.request(key=True)))[20])["utc_offset"], offset)
        card = sky_card.SkyCard({"sun": {"elevation": 30, "azimuth": 100}}, today=TODAY, frames=(1, 96), current=7)
        card.act("look", "STORM", Host())
        key = card.request(key=True)["keys"][0]
        self.assertEqual(key["sun"], {"elevation": 30, "azimuth": 100})
        self.assertFalse({"place", "date", "time", "moment"} & set(key))
        self.assertEqual(key["look"], "STORM")
        dated = {"date": "2026-05-01", "keys": [{"frame": 10, "time": "09:00"}, {"frame": 40, "moment": "NOON"}]}
        for frame, field, value in ((10, "star", "ORANGE_DWARF"), (40, "look", "FAIR")):
            card = sky_card.SkyCard(dated, today=TODAY, frames=(1, 96), current=frame)
            card.act(field, value, Host())
            key = dict((k["frame"], k) for k in card.request(key=True)["keys"])[frame]
            self.assertNotIn("place", key)
            resolved = sky_spec.resolve(dict(sky_keys.expand(card.request(key=True)))[frame], today=TODAY)
            self.assertEqual((resolved["latitude"], resolved["longitude"]), (45.0, 0.0))

    def test_apply_and_key_at_frame_are_checked_on_their_own_requests(self):
        # Review of a746210ad52, MUST-1: on a timeline already at the 500-key limit, a key at a new frame is refused
        # while Apply (a still sky in its place) stays possible; at one of its frames both stay possible.
        from angelo_agent import sky_keys
        full = {"place": {"city": "Rome"}, "date": "2026-07-01",
                "keys": [{"frame": f, "time": "%02d:%02d" % divmod(360 + f, 60)} for f in
                         range(1, sky_keys.MAX_KEYS + 1)]}
        self.assertEqual(sky_card.SkyCard(full, today=TODAY, frames=(1, 900), current=700).ready(), (True, False))
        self.assertEqual(sky_card.SkyCard(full, today=TODAY, frames=(1, 900), current=250).ready(), (True, True))

    def test_an_opened_stated_sun_is_what_apply_key_and_preview_put_on(self):
        # Review of 9caa0ca7d14 (SHOULD): a still sky with its sun stated directly, opened and left as it is: Apply,
        # the preview and Key at Frame all keep that sun; a changed place, date or when makes it a dated sky for all
        # (held out: three suns, and each of the three controls).
        from angelo_agent import sky_card_weather as weather
        for sun in ({"elevation": 30, "azimuth": 100}, {"elevation": -4, "azimuth": 250}, {"elevation": 75}):
            card = sky_card.SkyCard({"sun": sun, "clouds": "FEW"}, today=TODAY, frames=(1, 96), current=7)
            still, key = card.request(), card.request(key=True)["keys"][0]
            self.assertEqual((still["sun"], key["sun"]), (sun, sun))
            self.assertFalse({"place", "date", "time", "moment"} & (set(still) | set(key)))
            self.assertEqual(card.preview_request()["sun"], sun)
            line, _warning = card.preview()
            self.assertIn("%g" % sun["elevation"], line.replace(",", "."))
        for change in (("place", "Rome"), ("date", "2026-03-03"), ("time", "10:15")):
            card = sky_card.SkyCard({"sun": {"elevation": 30, "azimuth": 100}}, today=TODAY, frames=(1, 96),
                                    current=7)
            getattr(card, change[0]).text = change[1]
            if change[0] == "time":
                card.moment = "TIME"
            self.assertNotIn("sun", card.request(), change)
            self.assertIn("place", card.request(), change)
        del weather
        # Review of 48dc622a515 (SHOULD): what the card cannot show (north, a UTC offset, aerosols) is kept by Apply as
        # by Key at Frame: the same resolved sun either way (held out: three opened skies).
        from angelo_agent import sky_keys, sky_spec
        for opened in ({"sun": {"elevation": 30, "azimuth": 100}, "north": 90.0},
                       {"place": {"latitude": 35.0, "longitude": 139.0, "utc_offset": 9.0}, "date": "2026-05-01",
                        "time": "08:30", "north": 45.0, "aerosols": 2.0},
                       {"place": {"city": "Rome"}, "date": "2026-07-01", "moment": "NOON", "north": -30.0}):
            card = sky_card.SkyCard(opened, today=TODAY, frames=(1, 96), current=7)
            card.act("star", "ORANGE_DWARF", Host())
            still = sky_spec.resolve(card.request(), today=TODAY)
            key = sky_spec.resolve(dict(sky_keys.expand(card.request(key=True)))[7], today=TODAY)
            self.assertAlmostEqual(still["rotation"], key["rotation"], places=9, msg=opened)
            self.assertAlmostEqual(still["apparent_elevation"], key["apparent_elevation"], places=9, msg=opened)
            self.assertEqual(card.request().get("north"), opened["north"])

    def test_a_preset_picked_is_stated_even_when_it_names_what_was_shown(self):
        # Review of e00d22477a4 (MUST): a sky at 4,000 K shows Sun in Star (no named star); picking Sun is the
        # person's choice and puts on the sun, as picking Clear over a numeric cover clears it. Left alone, they are
        # kept (held out: the still Apply and a key, Clear haze over a visibility, a moment over a clock time).
        from angelo_agent import sky_keys, sky_spec
        opened = {"place": {"city": "Rome"}, "date": "2026-07-01", "time": "09:00", "sun_temperature": 4000.0,
                  "clouds": 0.3, "visibility": 8.0}
        for key in (False, True):
            card = sky_card.SkyCard(opened, today=TODAY, frames=(1, 96), current=7)
            self.assertEqual((card.star, card.clouds, card.haze), ("SUN", "CLEAR", "CLEAR"))   # As they open.
            kept = card.request(key=key)
            kept = dict(sky_keys.expand(kept))[7] if key else kept
            self.assertEqual((kept.get("sun_temperature"), kept.get("clouds")), (4000.0, 0.3), key)
            card.act("star", "SUN", Host())
            card.act("clouds", "CLEAR", Host())
            card.act("haze", "CLEAR", Host())
            card.act("moment", "NOON", Host())
            picked = card.request(key=key)
            picked = dict(sky_keys.expand(picked))[7] if key else picked
            self.assertNotIn("sun_temperature", picked, key)
            self.assertEqual((picked.get("clouds"), picked.get("moment")), ("CLEAR", "NOON"), key)
            self.assertNotIn("visibility", picked, key)
            self.assertEqual(sky_spec.resolve(picked, today=TODAY)["star"]["temperature"], 5772.0)

    def test_a_haze_picked_at_a_key_overrides_the_timelines_haze(self):
        # Review of 52aec06d66b (MUST): a timeline whose defaults carry a visibility, a key edited to Clear haze: the
        # key's haze is clear (its group replaces the defaults'), the other keys keep the defaults' (held out: clouds
        # over a default deck height, aerosols kept, a look in the defaults).
        from angelo_agent import sky_keys, sky_spec
        # (Clouds: the cover alone is the person's choice; the deck's height is kept, as edited() keeps it.)
        for defaults, action, value, gone in (({"visibility": 8.0}, "haze", "CLEAR", "visibility"),
                                              ({"visibility": 8.0, "haze_height": 400.0}, "haze", "CLEAR",
                                               "haze_height"),
                                              ({"clouds": 0.6, "cloud_altitude": 900.0}, "clouds", "CLEAR", None)):
            timeline = dict({"place": {"city": "Rome"}, "date": "2026-07-01"}, **defaults,
                            keys=[{"frame": 10, "time": "08:00"}, {"frame": 50, "time": "12:00"}])
            card = sky_card.SkyCard(timeline, today=TODAY, frames=(1, 96), current=50)
            card.act(action, value, Host())
            keys = dict(sky_keys.expand(card.request(key=True)))
            if gone is not None:
                self.assertNotIn(gone, keys[50], defaults)
                self.assertEqual(keys[10].get(gone), defaults[gone])
            else:
                self.assertEqual((keys[50]["clouds"], keys[10]["clouds"]), ("CLEAR", defaults["clouds"]))
            sky = sky_spec.resolve(keys[50], today=TODAY)
            self.assertTrue(sky["haze"] is None if action == "haze" else sky["clouds"] == 0.0, sky.get("haze"))
            shown = sky_spec.resolve(dict(sky_keys.expand(card.preview_request()))[50], today=TODAY)
            self.assertEqual((shown["haze"], shown["clouds"]), (sky["haze"], sky["clouds"]))   # The preview's key.
            if action == "clouds":   # The cover alone: the opened key's deck height is kept.
                self.assertEqual(keys[50]["cloud_altitude"], defaults["cloud_altitude"])

    def test_a_result_says_which_keys_cannot_be_shown(self):
        # Review of 9caa0ca7d14 (MUST-5): the warning reaches the person on the card's result (and the operator's
        # report, the same words), never only the agent's receipt.
        card = sky_card.SkyCard(today=TODAY)
        card.phase, card.receipt = "done", {"applied": True, "unshown": [[1, 3, 720, "frames"]], "shown": {
            "place": "Rome", "time": "12:00", "date": "2026-01-01", "local_date": "2026-01-01", "sun_elevation": 20.0}}
        words = texts(self.layout(card))
        self.assertIn("1", words)
        self.assertIn("3", words)
        from angelo_agent import sky_card_weather as weather
        self.assertIn(weather.unshown_text(card.receipt), words)
        self.assertEqual(weather.unshown_text({"unshown": []}), "")
        # Review of 48dc622a515 (MUST-5): a result without a warning is a success alone, never with a failure
        # heading; a failure shows its reason (held out: a still sky, a stated sun, a key, Take Off).
        failed_title = sky_card.iface_(sky_card.FAILED)
        for receipt in ({"applied": True, "shown": {"place": "Rome", "time": "12:00", "date": "2026-01-01",
                                                    "sun_elevation": 20.0}},
                        {"applied": True, "shown": {"sun_elevation": 30.0, "azimuth": 100.0}},
                        {"applied": True, "shown": {"place": "Rome", "time": "06:00", "date": "2026-01-01",
                                                    "sun_elevation": 1.0}, "keys": [{"frame": 1}]},
                        {"applied": False}):
            card = sky_card.SkyCard(today=TODAY)
            card.phase, card.receipt = "done", receipt
            words = texts(self.layout(card))
            self.assertNotIn(failed_title, words, receipt)
            self.assertNotIn(weather.unshown_text({"unshown": [[1, 3, 720, "frames"]]}), words)
        card = sky_card.SkyCard(today=TODAY)
        card.phase, card.error = "failed", "the reason"
        self.assertIn(failed_title, texts(self.layout(card)))

    def test_a_stated_sun_result_names_its_sun(self):
        # Review of a746210ad52, MUST-1: a key or sky with its sun stated directly has no place, date or clock; the
        # result says the sun it put on instead of a dated line with blanks.
        card = sky_card.SkyCard({"sun": {"elevation": 30, "azimuth": 100}}, today=TODAY, frames=(1, 96), current=7)
        card.phase, card.receipt = "done", {"applied": True, "shown": {"sun_elevation": 30.0, "azimuth": 100.0}}
        words = texts(self.layout(card))
        self.assertIn("30", words)
        self.assertIn("100", words)
        dated = sky_card.SkyCard(today=TODAY)
        dated.phase, dated.receipt = "done", {"applied": True, "shown": {
            "place": "Rome", "time": "06:12", "date": "2026-07-01", "local_date": "2026-07-01", "sun_elevation": 4.0}}
        self.assertIn("06:12", texts(self.layout(dated)))

    # The sky card's long lists (the When list: 13 rows; Worlds: up to 60) use the kit's shared open list
    # (``ui_kit_select.rows_shown`` + ``card_kit_fit._list_first``): a list taller than its view shows the rows that
    # fit and scrolls. Reviews of 4706c1cfda6, b2b2c79fc89, a746210ad52 and 9caa0ca7d14 asked that every option stay
    # reachable inside the view, at every scale, with the arrow keys and when the card is mirrored (right to left).

    def _open_list(self, count, scale, region, x0=10, ui=None, highlighted=None):
        from angelo_agent import card_kit
        options = tuple((str(i), "World %d" % i) for i in range(count))
        builder = card_kit.Builder(None, scale, 420 * scale, ui=ui)
        builder.select("pick", None, options, None, open=True, option_action="option", highlighted=highlighted)
        return builder.ui, builder.place(x0, region[1] - 10, False, region), options

    def test_a_list_taller_than_the_view_reaches_every_option_inside_it(self):
        from types import SimpleNamespace
        from angelo_agent import card_kit
        down = SimpleNamespace(type="WHEELDOWNMOUSE", value="PRESS", mouse_prev_y=0, mouse_y=0)
        for count, scale, region in ((13, 2.0, (1024, 700)), (11, 2.0, (1024, 600)), (40, 1.0, (1024, 900)),
                                     (13, 2.0, (1024, 500)), (40, 1.0, (1024, 700)), (60, 1.0, (1024, 400)),
                                     (200, 1.0, (700, 500)), (60, 2.0, (900, 700))):
            with self.subTest(count=count, scale=scale, region=region):
                ui, plan, options = self._open_list(count, scale, region)
                seen = set()
                for _ in range(400):
                    for rect, action, value in plan.hits:
                        if action == "option":
                            self.assertTrue(rect[0] >= -1 and rect[1] >= -1 and rect[0] + rect[2] <= region[0] + 1
                                            and rect[1] + rect[3] <= region[1] + 1, (value, rect))
                            seen.add(value)
                    box = plan.scroll.get("list:option@pick")
                    if box is None or box["offset"] >= box["content"] - box["visible"] - 1e-6:
                        break   # It fits, or the wheel has reached its end.
                    x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                    self.assertTrue(card_kit.turn(plan, ui, down, x, y), "the wheel over the list did not turn it")
                    ui, plan, _ = self._open_list(count, scale, region, ui=ui)
                self.assertEqual(seen, {value for value, _label in options})

    def test_a_highlighted_option_is_brought_into_the_list(self):
        # The kit's keyboard highlight (``highlighted``, which ``ui_kit_select.select_key`` moves) is brought into an
        # open list's view. No card routes arrow keys to ``select_key`` yet (a limit of every card's lists in the
        # 2.2.0 candidate, reported to the release, not this card's); this proves the list's half of it.
        for count, scale, region in ((40, 1.0, (360, 400)), (200, 1.0, (700, 500)), (60, 2.0, (900, 700))):
            for wanted in (str(count - 1), str(count // 3), "0"):
                with self.subTest(count=count, wanted=wanted):
                    _ui, plan, _options = self._open_list(count, scale, region, highlighted=wanted)
                    self.assertIn(wanted, [value for _rect, action, value in plan.hits if action == "option"])

    def _wheel(self, ui, plan, kind):
        from types import SimpleNamespace
        from angelo_agent import card_kit
        box = plan.scroll["list:option@pick"]
        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
        return card_kit.turn(plan, ui, SimpleNamespace(type=kind, value="PRESS", mouse_prev_y=0, mouse_y=0), x, y)

    def test_the_wheel_turns_an_open_list_that_scrolls_both_ways(self):
        from angelo_agent import card_kit_fit
        ui, plan, _options = self._open_list(120, 1.0, (440, 300))
        box = card_kit_fit.scroll_box_at(plan, *[c + 5 for c in plan.scroll["list:option@pick"]["rect"][:2]], 54.0)
        self.assertEqual(box, "list:option@pick")

        def shown(placed):
            return [value for _r, action, value in placed.hits if action == "option"]
        first = shown(plan)
        for _ in range(3):
            self.assertTrue(self._wheel(ui, plan, "WHEELDOWNMOUSE"))
            ui, plan, _ = self._open_list(120, 1.0, (440, 300), ui=ui)
        self.assertNotEqual(shown(plan)[0], first[0])
        for _ in range(3):
            self.assertTrue(self._wheel(ui, plan, "WHEELUPMOUSE"))
            ui, plan, _ = self._open_list(120, 1.0, (440, 300), ui=ui)
        self.assertEqual(shown(plan), first)

    def test_a_long_list_stays_in_the_view_when_the_card_is_mirrored(self):
        # In a right-to-left language a card is drawn mirrored about its centre (card_host_input.mirror_axis); every
        # option a press can reach must stay inside the view as drawn, at both ends of the list's scroll (held out:
        # the card at both edges and in the middle, two view widths).
        from unittest import mock
        from angelo_agent import card_room
        for region in ((1300, 400), (900, 400)):
            for x0 in (10, (region[0] - 420) / 2, region[0] - 430):
                with self.subTest(region=region, x0=x0), mock.patch("angelo_agent.ui_text.is_rtl", return_value=True):
                    ui, plan, _options = self._open_list(60, 1.0, region, x0=x0)
                    for end in ("top", "bottom"):
                        if end == "bottom":
                            box = plan.scroll["list:option@pick"]
                            ui.scroll["list:option@pick"] = box["content"] - box["visible"]
                            ui, plan, _ = self._open_list(60, 1.0, region, x0=x0, ui=ui)
                        axis = card_room.axis(plan.card)
                        rects = [rect for rect, action, _v in plan.hits if action == "option"]
                        self.assertTrue(rects, end)
                        for rect in rects:
                            drawn = (axis - rect[0] - rect[2], axis - rect[0])   # Its x extent as mirrored.
                            self.assertTrue(drawn[0] >= -1e-6 and drawn[1] <= region[0] + 1e-6,
                                            (region, x0, end, drawn))
                            self.assertTrue(rect[1] >= -1e-6 and rect[1] + rect[3] <= region[1] + 1e-6, (end, rect))

    def test_every_action_that_writes_the_scene_is_a_scene_action(self):
        # Merging the 2.2.0 candidate (card_scene: a card's scene-writing actions run only while its window shows its
        # scene) with the keyed sky: Add Key writes the scene as Apply does. Every branch of ``act`` that reaches
        # ``_apply`` (the card's one scene write) must be declared, so a new one cannot be missed.
        import ast
        import inspect
        import textwrap
        tree = ast.parse(textwrap.dedent(inspect.getsource(sky_card.SkyCard.act)))
        writing = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            calls = {c.func.attr for c in ast.walk(ast.Module(body=node.body, type_ignores=[]))
                     if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}
            test = node.test
            if "_apply" in calls and isinstance(test, ast.Compare) and isinstance(test.comparators[0], ast.Constant):
                writing.add(test.comparators[0].value)
        self.assertEqual(writing, {"apply", "key", "take_off"})
        self.assertLessEqual(writing, set(sky_card.SkyCard.scene_actions))

    def test_a_run_keeps_its_custom_star(self):
        # Review r6 of ff52fc73036 (SHOULD): reopened, a scripted run with a custom star (temperature, irradiance,
        # limb) lost them on Apply: the run took the card's flat request. It keeps what the person did not change, as
        # a still sky does; a changed Until is the run's own (held out: the still sky path is unchanged).
        applied = {"place": {"city": "Rome"}, "date": "2026-07-01", "moment": "SUNRISE", "sun_temperature": 9000.0,
                   "sun_irradiance": 900.0, "limb_darkening": 0.3, "animate": {"to": "SUNSET", "frames": [1, 96]}}
        card = sky_card.SkyCard(applied, today=TODAY, frames=(1, 96))
        self.assertTrue(card.through)
        request = card.request()
        self.assertEqual((request.get("sun_temperature"), request.get("sun_irradiance"), request.get("limb_darkening")),
                         (9000.0, 900.0, 0.3))
        self.assertEqual(request["animate"]["to"], "SUNSET")
        card.act("until", "GOLDEN_HOUR", Host())
        self.assertEqual(card.request()["animate"]["to"], "GOLDEN_HOUR")
        self.assertEqual(card.request().get("sun_temperature"), 9000.0)

    def test_a_stated_sun_switched_to_a_run_runs_from_the_cards_place_and_time(self):
        # Review r7 of d145bc3581a (SHOULD): a directly placed sky turned into a run kept "sun", which a run refuses.
        from angelo_agent import sky_animate
        card = sky_card.SkyCard({"sun": {"elevation": 30, "azimuth": 100}, "sun_temperature": 4500.0},
                                today=TODAY, frames=(1, 96))
        card.act("through", None, Host())
        request = card.request()
        self.assertNotIn("sun", request)
        self.assertEqual(request.get("sun_temperature"), 4500.0)
        self.assertIn("place", request)
        self.assertIn("animate", request)
        del sky_animate

    def test_every_size_fits_with_the_new_rows(self):
        for applied in (None, KEYED):
            card = sky_card.SkyCard(applied, today=TODAY, current=60)
            for region in ((1400, 900), (1280, 760), (1024, 700)):
                plan = self.layout(card, region)
                self.assertTrue(hits(plan, "key") and hits(plan, "apply") or hits(plan, "expand"), region)


if __name__ == "__main__":
    unittest.main()
