# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Scatter card without Blender (``scatter_card``): every shipped biome and layer has a translatable label; the
card's layout for a selection and for a biome (one Use Selection and one Find in Library per layer, Scatter off
until every layer has objects), Library results (at most four, Add per item, a notice when there are none), a new
biome starting empty, and the request it hands ``angelo.scatter``. On an existing system: wind strengths, then
a three-row compass, speed and one switch per layer, Make Editable (off above the cap), Bring Back Scatter once
editable, a wind whose layers changed, each action's values, the editable result, refusals from their templates and
the card held to the window it was opened in. Its layouts fit the region with no overlapping controls. Contract: doc/angelo/scatter.rst,
"The card".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, scatter_card, scatter_card_system, scatter_spec, scatter_text  # noqa: E402


class FakeView:
    _font, _mono = 1, 2

    @staticmethod
    def measure(text, size, font):
        return len(text) * size * (0.60 if font == 2 else 0.52)

    def wrap(self, value, width, size, font):
        out, offset = [], 0
        for paragraph in value.split("\n"):
            line = ""
            for word in paragraph.split(" "):
                trial = (line + " " + word) if line else word
                if line and self.measure(trial, size, font) > width:
                    out.append((line + " ", offset))
                    offset += len(line) + 1
                    line = word
                else:
                    line = trial
            out.append((line, offset))
            offset += len(line) + 1
        return tuple(out)


VIEW = FakeView()


class Host:
    def __init__(self):
        self.redraws, self.closed, self.later = 0, None, []

    def redraw(self):
        self.redraws += 1

    def close(self, how="done"):
        self.closed = how

    def after(self, seconds, function):
        self.later.append(function)

    def window(self):
        return None


def hits(plan, action=None):
    return [(value, rect) for rect, name, value in plan.hits if action is None or name == action]


def texts(plan):
    """The words the card draws: its text, and its kit controls' (a notice's title and body)."""
    words = []
    for op in plan.ops:
        if op[0] in {"text", "mono"}:
            words.append(op[1])
        elif op[0] == "kit":
            words.extend(str(op[3][key]) for key in ("title", "body", "label", "caption") if op[3].get(key))
    return " ".join(words)


EDGE = 1e-6   # Controls that only touch (a segmented control's neighbours) do not overlap.
OVERLAY = {"biome"}   # The open Biome list's options: a popover drawn over the content, whose hits win.


def overlap(a, b):
    return (a[0] < b[0] + b[2] - EDGE and b[0] < a[0] + a[2] - EDGE and a[1] < b[1] + b[3] - EDGE
            and b[1] < a[1] + a[3] - EDGE)


class LabelTests(unittest.TestCase):
    def test_every_preset_and_layer_has_a_label(self):
        presets = scatter_card.presets()
        self.assertEqual(set(presets), set(scatter_text.BIOME_LABELS))
        for stem, biome in presets.items():
            self.assertEqual(scatter_text.BIOME_LABELS[stem][0], biome["name"], stem)
            self.assertEqual(scatter_text.BIOME_LABELS[stem][1], biome["description"], stem)
            for layer in biome["layers"]:
                self.assertEqual(scatter_text.LAYER_LABELS.get(layer["name"]), layer["name"], (stem, layer["name"]))
                self.assertTrue(scatter_card.layer_words(layer), (stem, layer["name"]))   # Find in Library has words.


class Fits:
    def layout(self, card, region=(1200, 900), scale=1.0):
        plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState())
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, region[0] + 1e-6)
        rects = [rect for rect, name, _value in plan.hits if name not in OVERLAY]
        for index, first in enumerate(rects):
            for second in rects[index + 1:]:
                self.assertFalse(overlap(first, second), (first, second))
        return plan


class LayoutTests(Fits, unittest.TestCase):
    def test_without_a_mesh_it_says_how_to_start(self):
        plan = self.layout(scatter_card.ScatterCard(None, []))
        self.assertIn("Make a mesh active", texts(plan))
        self.assertEqual([value for value, _ in hits(plan, "scatter")], [])

    def test_the_selection_is_one_layer(self):
        card = scatter_card.ScatterCard("Terrain", ["Terrain", "Rock", "Bush"])
        self.assertEqual((card.mode, card.selected), ("selection", ["Rock", "Bush"]))
        plan = self.layout(card)
        self.assertIn("Rock, Bush", texts(plan))
        self.assertTrue(hits(plan, "scatter"))
        self.assertEqual(sorted(value for value, _ in hits(plan, "density")), sorted("%g" % d for d in
                                                                                      scatter_card.DENSITIES))

    def test_a_biome_has_one_row_per_layer_and_waits_for_every_layer(self):
        card = scatter_card.ScatterCard("Terrain", [])
        self.assertEqual(card.mode, "biome")
        host = Host()
        card.act("biome", "meadow", host)
        layers = [layer["name"] for layer in card.layers()]
        plan = self.layout(card)
        self.assertEqual([value for value, _ in hits(plan, "use_selection")], layers)
        self.assertEqual([value for value, _ in hits(plan, "find")], layers)
        self.assertEqual(hits(plan, "scatter"), [])
        self.assertFalse(card.ready())
        for name in layers[:-1]:
            card.assets[name] = ["Obj " + name]
        self.assertFalse(card.ready())
        card.assets[layers[-1]] = ["Obj last"]
        self.assertTrue(card.ready())
        self.assertTrue(hits(self.layout(card), "scatter"))

    def test_another_biome_starts_empty(self):
        card = scatter_card.ScatterCard("Terrain", [])
        card.act("biome", "meadow", Host())
        card.assets["Grass"] = ["Clump"]
        card.found = ("Grass", [])
        card.act("biome", "rocky-scree", Host())
        self.assertEqual((card.biome, card.assets, card.found), ("rocky-scree", {}, None))

    def test_library_results_are_rows_to_add(self):
        card = scatter_card.ScatterCard("Terrain", [])
        card.act("biome", "meadow", Host())
        items = [{"id": "qa:%d" % n, "title": "Grass %d" % n, "source": "fixture"} for n in range(scatter_card.RESULTS)]
        card.found = ("Grass", items)
        plan = self.layout(card)
        self.assertEqual([value for value, _ in hits(plan, "add")], [item["id"] for item in items])
        card.found = ("Grass", [])
        self.assertIn("The Library has no models for grass", texts(self.layout(card)))
        card.found = ("Grass", None)
        self.assertIn("Loading the Library", texts(self.layout(card)))
        card.found, card.fetching = None, ("Grass", "Grass 1")
        plan = self.layout(card)
        self.assertIn("Adding Grass 1", texts(plan))
        self.assertEqual(hits(plan, "find"), [])   # One download at a time.

    def test_small_regions_and_scales_fit(self):
        card = scatter_card.ScatterCard("Terrain", [])
        card.act("biome", "mixed-temperate-forest", Host())
        for region, scale in (((900, 700), 1.0), ((1400, 1000), 1.5), ((700, 500), 0.8)):
            self.layout(card, region, scale)

    def test_the_result_lists_each_layer(self):
        card = scatter_card.ScatterCard("Terrain", [])
        card.phase, card.receipt = "done", {"instances": 12, "layers": [{"name": "Grass", "instances": 12},
                                                                      {"name": "Flowers", "instances": 0}]}
        plan = card.layout(VIEW, 1200, 900, 1.0, kit.UiState())
        self.assertIn("Scattered 12 instances", texts(plan))
        self.assertIn("Nothing was placed for: Flowers", texts(plan))


def system_info(wind=True, instances=640, editable="", refusal="", problem="", outdated=False):
    return {"name": "Scatter", "instances": instances, "estimate": {"seconds": instances * 1.2e-4,
                                                                   "megabytes": instances * 0.028, "frame": 0.1},
            "editable": editable, "refusal": refusal, "problem": problem, "outdated": outdated,
            "layers": [{"name": "Grass", "wind": 1.0}, {"name": "Stones", "wind": 0.0}],
            "wind": {"strength": 7.0, "direction": 45.0, "frequency": 0.4, "gust_size": 8.0, "seed": 0} if wind
            else None, "sway": {"Grass": 1.0, "Stones": 0.0} if wind else {}}


class Window:
    def __init__(self, pointer):
        self.pointer = pointer

    def as_pointer(self):
        return self.pointer
    @property
    def session_uid(self):   # A session number, as Blender's own.
        return self.pointer


class SystemTests(Fits, unittest.TestCase):
    """The card on an existing system (scatter_card_system): wind and Make Editable."""

    def card(self, **info):
        card = scatter_card.ScatterCard(None, [], system="Scatter", system_uid=7, window_pointer=11)
        card.info = system_info(**info)
        return card

    def test_without_wind_it_offers_strengths_and_make_editable(self):
        plan = self.layout(self.card(wind=False))
        self.assertEqual([value for value, _ in hits(plan, "strength")],
                         [key for key, _label, _degrees in scatter_card_system.STRENGTHS])
        self.assertEqual(hits(plan, "direction"), [])
        self.assertEqual(len(hits(plan, "realize")), 1)
        self.assertEqual(hits(plan, "restore"), [])
        self.assertIn("640 instances in 2 layers", texts(plan))
        self.assertIn("one collection per layer", texts(plan))
        self.assertEqual(hits(plan, "rebuild"), [])

    def test_with_wind_it_shows_a_compass_speed_and_one_switch_per_layer(self):
        plan = self.layout(self.card())
        self.assertEqual(sorted(value for value, _ in hits(plan, "direction")),
                         sorted(key for key, _arrow in scatter_card_system.DIRECTIONS))
        self.assertEqual(len(hits(plan, "speed")), len(scatter_card_system.SPEEDS))
        self.assertEqual([value for value, _ in hits(plan, "sway")], ["Grass", "Stones"])
        card = self.card()
        self.assertEqual((scatter_card_system.strength_key(card.info), scatter_card_system.direction_key(card.info),
                          scatter_card_system.speed_key(card.info)), ("moderate", "45", "medium"))

    def test_the_compass_is_three_rows_seen_from_above(self):
        # Each row a segmented control of its own, arrows wide enough to tell apart at any card width.
        for region, scale in (((1200, 900), 1.0), ((520, 700), 1.0), ((700, 500), 0.8), ((1400, 1000), 2.0)):
            plan = self.layout(self.card(), region, scale)
            rects = {value: rect for value, rect in hits(plan, "direction")}
            rows = sorted({round(rect[1], 3) for rect in rects.values()})
            self.assertEqual(len(rows), 3, (region, scale))
            self.assertGreater(min(rect[2] for rect in rects.values()), 30 * scale, (region, scale))
            up, down, left, right = (rects[key] for key in ("90", "270", "180", "0"))
            self.assertNotEqual(round(up[1], 3), round(down[1], 3))
            self.assertLess(left[0], right[0])

    def test_every_direction_arrow_points_where_its_degrees_say(self):
        import math
        arrows = {"→": (1, 0), "↗": (1, 1), "↑": (0, 1), "↖": (-1, 1), "←": (-1, 0), "↙": (-1, -1), "↓": (0, -1),
                  "↘": (1, -1)}
        self.assertEqual(len(scatter_card_system.DIRECTIONS), 8)
        for key, arrow in scatter_card_system.DIRECTIONS:
            dx, dy = arrows[arrow]
            self.assertAlmostEqual(math.degrees(math.atan2(dy, dx)) % 360, float(key), msg=arrow)

    def test_a_large_scatter_asks_with_its_estimate_on_the_first_click(self):
        card = self.card(instances=25000)
        self.assertEqual([value for value, _ in hits(self.layout(card), "realize")], [None])
        card.act("realize", None, Host())   # Asks; makes nothing yet.
        plan = self.layout(card)
        self.assertTrue(card.confirming)
        self.assertIn("25000 objects take about", texts(plan))
        self.assertEqual([value for value, _ in hits(plan, "realize")], ["confirm"])
        self.assertIn("about 3 s and 700 MB", texts(plan))   # The measured estimate, not a guess.

    def test_a_refusal_from_the_shared_checks_disables_make_editable(self):
        plan = self.layout(self.card(refusal="Field can place the instances differently in renders"))
        self.assertIn("differently in renders", texts(plan))
        self.assertEqual([enabled for enabled in hits(plan, "realize")], [])

    def test_an_outdated_scatter_offers_rebuild_with_the_reason(self):
        plan = self.layout(self.card(outdated=True))
        self.assertIn("An earlier Angelo made this scatter", texts(plan))
        self.assertEqual(len(hits(plan, "rebuild")), 1)
        self.assertEqual(hits(plan, "realize"), [])

    def test_an_editable_system_names_its_collection_and_offers_bring_back(self):
        plan = self.layout(self.card(editable="Scatter Objects.001"))
        self.assertIn("Scatter Objects.001", texts(plan))
        self.assertEqual((hits(plan, "strength"), hits(plan, "realize")), ([], []))
        self.assertEqual(len(hits(plan, "restore")), 1)

    def test_a_wind_whose_layers_changed_says_so_instead_of_its_controls(self):
        plan = self.layout(self.card(problem="Scatter's layers changed after its wind was added"))
        self.assertIn("layers changed", texts(plan))
        self.assertEqual((hits(plan, "direction"), hits(plan, "sway")), ([], []))
        self.assertEqual(len(hits(plan, "strength")), 1)   # Only Off, which still removes it.

    def test_the_compass_keeps_its_arrows_where_they_point_in_right_to_left(self):
        # The card's draw mirrors in Arabic: each row is reversed first, so west stays on the left after mirroring.
        rows = scatter_card_system.compass_rows(True)
        self.assertEqual([arrow for _key, arrow in rows[1]], ["→", "←"])
        self.assertEqual(scatter_card_system.compass_rows(False), list(scatter_card_system.COMPASS))

    def test_a_system_no_longer_in_the_file(self):
        card = self.card()
        card.info = None
        card.window_pointer = None
        self.assertIn("no longer in this window's scene", texts(self.layout(card)))

    def test_small_regions_and_scales_fit(self):
        for region, scale in (((900, 700), 1.0), ((1400, 1000), 1.5), ((700, 500), 0.8), ((520, 640), 1.0)):
            self.layout(self.card(), region, scale)
            self.layout(self.card(wind=False), region, scale)

    def test_actions_call_the_wind_with_the_chosen_values(self):
        calls = []
        card = self.card()
        original = scatter_card_system._apply_wind
        scatter_card_system._apply_wind = lambda card, **values: calls.append(values)
        try:
            for action, value in (("strength", "off"), ("strength", "strong"), ("direction", "270"),
                                  ("speed", "fast"), ("sway", "Grass"), ("sway", "Stones")):
                card.act(action, value, Host())
        finally:
            scatter_card_system._apply_wind = original
        self.assertEqual(calls, [{"strength": 0.0}, {"strength": 14.0}, {"direction": 270.0}, {"frequency": 0.9},
                                 {"sway": {"Grass": 0.0}}, {"sway": {"Stones": 1.0}}])

    def test_the_editable_result_lists_each_layer(self):
        card = self.card()
        card.phase = "realized"
        card.receipt = {"objects": 30, "collection": "Scatter Objects",
                        "layers": [{"name": "Grass", "objects": 28}, {"name": "Stones", "objects": 2}]}
        plan = card.layout(VIEW, 1200, 900, 1.0, kit.UiState())
        self.assertIn("Made 30 objects editable", texts(plan))
        self.assertIn("Stones: 2", texts(plan))
        card.receipt["objects"] = 1
        self.assertIn("Made 1 object editable", texts(card.layout(VIEW, 1200, 900, 1.0, kit.UiState())))

    def test_a_refusal_shows_from_its_template(self):
        nested = scatter_spec.refusal("{name} differs ({why})", name="Field", why=("{modifier} is on in renders only",
                                                                                   {"modifier": "Bumps"}))
        self.assertEqual(str(nested), "Field differs (Bumps is on in renders only)")
        self.assertEqual(scatter_card_system.shown(nested), "Field differs (Bumps is on in renders only)")
        error = scatter_spec.refusal("{system} places no instances to make editable", system="Field")
        self.assertEqual((str(error), error.code), ("Field places no instances to make editable", "VALIDATION"))
        self.assertEqual(scatter_card_system.shown(error), "Field places no instances to make editable")
        self.assertEqual(scatter_card_system.shown(scatter_spec.ScatterError("plain words", code="VALIDATION")),
                         "plain words")

    def test_the_card_shows_only_in_the_window_it_was_opened_in(self):
        card = self.card()
        self.assertIsNone(card.target_area(Window(12)))   # Another window never holds it (card_host._window_for).
        unbound = scatter_card.ScatterCard("Terrain", [])
        self.assertIsNone(unbound.target_area(Window(11)))


class RequestTests(unittest.TestCase):
    def test_a_biome_request_names_every_layers_objects(self):
        card = scatter_card.ScatterCard("Terrain", [])
        card.act("biome", "dune-grass", Host())
        for layer in card.layers():
            card.assets[layer["name"]] = [layer["name"] + " A", layer["name"] + " B"]
        request = card.request()
        self.assertEqual(request["biome"], "dune-grass")
        self.assertEqual(json.loads(request["biome_assets"]),
                         {layer["name"]: [layer["name"] + " A", layer["name"] + " B"] for layer in card.layers()})

    def test_close_closes(self):
        host = Host()
        scatter_card.ScatterCard("Terrain", []).act("close", None, host)
        self.assertEqual(host.closed, "closed")

    def test_the_presets_are_the_shipped_files(self):
        self.assertEqual(sorted(scatter_card.presets()),
                         sorted(p.name.split(".")[0] for p in scatter_spec.PRESET_DIR.glob("*.angelo-biome.json")))


if __name__ == "__main__":
    unittest.main()
