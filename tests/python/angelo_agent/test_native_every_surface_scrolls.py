# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every Angelo-drawn card, sheet and list taller than its window scrolls, and every control in it is reachable by the
wheel and by Tab (2.2.0, the maintainer's ruling after the AI Providers page's Add connection sheet ran below the
window: "Make sure all modal/sheet are scrollable").

Registry-driven: every card class the add-on has (``card_gallery.card_classes``: each ``kit.BaseCard`` /
``NoticeCard`` subclass, the providers page's sheets among them; ``test_native_card_rtl_corner`` fails a class with no
gallery factory, so a new card joins here by itself). Each is built in an 800 x 600 view at 1x, 2x and 4x with every
disclosure it draws opened (Advanced, More options), and:

* it stays inside the view, and every control it draws is hit inside the view;
* taller than it shows, it has a scroll window (the kit's ``auto_scroll`` or its own section);
* real wheel turns over each window (``card_kit.turn``, the one wheel helper every host routes) reach every control
  in its Tab order;
* Tab through its order (each control once) shows every control it focuses;
* every select it draws, opened, lists its options inside the view, and a list longer than the view scrolls to its
  last option by the wheel and follows the keyboard's highlight.

Also: the welcome screen (not a kit plan: it shrinks to fit, to 0.6 at most, then scrolls) reaches every control by
the wheel and by Tab;
and a lint: a module that centres a card on the view (``(region_h + height) / 2``) places it with the region, so the
kit can scroll it."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import card_kit as kit, card_kit_fit, ui_kit_select  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

REGION = (800, 600)
TALL = (1600, 6000)   # Tall enough that no card scrolls: where reading order is measured.
SCALES = (1.0, 2.0, 4.0)
HOST = SimpleNamespace(close=lambda how="done": None, redraw=lambda: None, after=lambda *a: None, window=lambda: None)


def wheel(kind, up=0):
    """A wheel turn, or a trackpad pan moving the view ``up`` pixels (as view2d reads it: previous y minus y)."""
    return SimpleNamespace(type=kind, value='PRESS', mouse_prev_y=up, mouse_y=0)


def inside(rect, outer, slack=1.0):
    return (rect[0] >= outer[0] - slack and rect[1] >= outer[1] - slack and rect[0] + rect[2] <= outer[0] + outer[2] + slack
            and rect[1] + rect[3] <= outer[1] + outer[3] + slack)


def shown_controls(plan, region):
    """The controls a click can reach now: hit inside the view (a hit cut to nothing by a scroll window is not)."""
    return {(action, value) for rect, action, value in plan.hits
            if rect[2] > 0.5 and rect[3] > 0.5 and inside(rect, (0, 0) + region)}


def visible(plan, key, region, natural):
    """Whether ``key`` is shown whole: a scrolled control's hit is cut to its window (``card_kit_fit._shown``), so its
    hit at its full height (``natural``: the tallest it was hit) inside the card and the view; a pinned one (a header
    button drawn over the window's top) keeps its whole hit."""
    for rect, action, value in reversed(plan.hits):
        if (action, value) == key and rect[3] >= natural.get(key, 0.0) - 1.0 and rect[3] > 0.5:
            return inside(rect, plan.card) and inside(rect, (0, 0) + region)
    return False


def shown_whole(plan, region, key):
    """Whether the focused copy of ``key`` (``plan.focus_rect``) is shown whole in the view: drawn inside one of its
    hits (pinned over a window's top, or wholly inside its window: a control scrolled partly out has its hit cut to the
    window), or filling a window shorter than it (a control taller than its window: as much as it holds)."""
    rect = plan.focus_rect
    if rect is None or not inside(rect, (0, 0) + region):
        return False
    hits = [hit for hit, action, value in plan.hits if (action, value) == key]
    windows = [box["rect"][3] for box in plan.scroll.values() if not box.get("over")]
    return any(inside(rect, hit) for hit in hits) or any(hit[3] >= window - 1 for hit in hits for window in windows)


def heights(plan, natural):
    for rect, action, value in plan.hits:
        natural[(action, value)] = max(natural.get((action, value), 0.0), rect[3])
    return natural


def builders(card):
    """Every copy of ``card_kit.Builder`` ``card`` may lay out with: this file's, and the one its own module was imported
    against (read from its ``BaseCard``'s functions). One process runs many files, and a product module first imported
    while another file had a fresh ``card_kit`` in ``sys.modules`` keeps that copy (``host_file_modules``), so a patch
    on this file's copy alone never saw seven cards' layouts on VM CI's Windows shard 4 of 4 at df60630bfac: no
    disclosure opened and every header button read as a Tab stop out of reading order. A patch on what the card runs
    holds in any file order."""
    found = {id(kit.Builder): kit.Builder}
    for cls in type(card).__mro__:
        for value in vars(cls).values():
            space = getattr(value, "__globals__", None)
            own = space.get("Builder") if isinstance(space, dict) and space.get("__name__") == kit.__name__ else None
            if isinstance(own, type):
                found.setdefault(id(own), own)
    return list(found.values())


class Built:
    """One card, laid out again as its host does on every redraw. ``seen`` records what its last layout placed (by
    ``Builder.place``): each disclosure's (action, expanded) and the header buttons (x, collapse)."""

    def __init__(self, card, scale, region=REGION):
        self.card, self.scale, self.region = card, scale, region
        self.disclosures, self.header = {}, set()

    def plan(self, ui, region=None):
        region = region or self.region
        ui.view_w = float(region[0])
        built, placed = self, []
        self.header = set()

        def watching(original):
            def place(builder, *args, **kwargs):
                placed.append(builder)
                for item in builder.items:
                    if item[0] == "disclosure":
                        built.disclosures[(item[7], None)] = item[6]
                    elif item[0] == "closebtn":   # The header button's own copy (card_kit_focus), not its namesakes.
                        built.header.add(((item[4], item[5] if len(item) > 5 else None),
                                          builder.item_copy.get(id(item), 0)))
                return original(builder, *args, **kwargs)
            return place
        with contextlib.ExitStack() as stack:
            for builder in builders(self.card):
                stack.enter_context(mock.patch.object(builder, "place", watching(builder.place)))
            plan = self.card.layout(VIEW, region[0], region[1], self.scale, ui)
        if not placed:   # Unwatched, no disclosure would open and every header button would read as a stop.
            raise AssertionError("%s laid out without a Builder.place this test watches" % type(self.card).__name__)
        return plan

    def expand(self):
        """Open every disclosure the card draws (Advanced, More options), by its action: wrapped over lines or below a
        scroll window, as a person would to see it all."""
        for _ in range(6):
            self.disclosures = {}
            self.plan(kit.UiState())
            closed = [key for key, expanded in self.disclosures.items() if not expanded]
            if not closed:
                return
            for action, value in closed:
                self.card.act(action, value, HOST)


LONG = ("This took longer than expected. Check the connection, then try again; the details are in the report, and "
        "nothing was changed.")


def states(key, card):
    """The card's states the guard lays out, each a change to the built card: as built, then with a long notice (its
    ``status``) and a long error line (its ``error``, set in the shape declared by ``card_gallery.error_setter``) when
    it has them, and named states of a few cards (an API-key form)."""
    yield "as built", None
    if hasattr(card, "status"):
        yield "status notice", ((lambda c: setattr(c, "status", LONG)) if isinstance(card.status, str)
                                else (lambda c: setattr(c, "status", ("error", "The check failed", LONG))))
    setter = card_gallery.error_setter(key, card)
    if setter is not None:
        yield "error line", lambda c, apply=setter: apply(c, LONG)
    for name, change in NAMED.get(type(card).__name__, ()):
        yield name, change


NAMED = {"ConnectionSheet": (("API key", lambda c: setattr(c, "method", "API_KEY")),)}


class EveryCardTests(unittest.TestCase):
    maxDiff = None
    def each(self, check):
        """``check(key, built)`` for every card at every scale; its problems (strings), card by card."""
        problems = []
        for key in sorted(card_gallery.FACTORIES):
            with card_gallery.built(key) as probe:
                names = [name for name, _change in states(key, probe)]
            for name in names:
                for scale in SCALES:
                    with card_gallery.built(key) as card:
                        change = dict(states(key, card))[name]
                        if change is not None:
                            change(card)
                        built = Built(card, scale)
                        built.expand()
                        problems += ["%s %gx %s: %s" % (key[1], scale, name, line) for line in check(key, built)]
        return problems

    def test_the_registry_has_every_card_class(self):
        self.assertEqual(set(card_gallery.FACTORIES), card_gallery.card_classes())
        self.assertLessEqual(set(card_gallery.ERROR_SETTERS), set(card_gallery.FACTORIES))
        with self.assertRaises(TypeError):
            card_gallery.error_setter(("synthetic", "Card"), SimpleNamespace(error=None))

    def test_every_card_scrolls_and_every_control_is_reachable_by_wheel_and_tab(self):
        self.assertEqual(self.each(self.check), [])

    def check(self, _key, built):
        found = []
        plan = built.plan(kit.UiState())
        if not inside(plan.card, (0, 0) + REGION):
            found.append("outside the view %s" % (tuple(round(v) for v in plan.card),))
        for rect, action, value in plan.hits:
            if rect[3] > 0.5 and not inside(rect, (0, 0) + REGION):
                found.append("control outside the view %s" % ((action, value),))
        if plan.full_height > plan.card[3] + 0.5 and not any(not b.get("over") for b in plan.scroll.values()):
            found.append("taller than it shows, no scroll window")
        order = plan.focus_order
        natural = heights(plan, {})
        unreached = set(order) - self.wheeled(built, plan, natural)
        if unreached:
            found.append("out of the wheel's reach %s" % sorted(unreached, key=str))
        missed, walked, last, stray, seen = self.tabbed(built, order, natural)
        if missed:
            found.append("Tab focused out of view %s" % missed)
        if stray or seen - set(walked) - set(last.withheld):
            found.append("Tab did not walk its order %s" % walked)
        found += self.reading_order(built)
        return found

    def reading_order(self, built):
        """Tab follows reading order: top to bottom, then along each row (the plan is laid out left to right in every
        language; a right-to-left one mirrors it as it is drawn, so its Tab runs right to left on screen). Header
        buttons (x, collapse) may come first or last. Laid out in a view tall enough that nothing scrolls."""
        plan = built.plan(kit.UiState(), TALL)
        if plan.scroll:
            plan = built.plan(kit.UiState(), (TALL[0], max(TALL[1], int(plan.full_height) + 400)))
        seen, places = {}, []
        rects = {}
        for rect, action, value in plan.hits:
            rects.setdefault((action, value), []).append(rect)
        for key in plan.focus_order:
            index = seen[key] = seen.get(key, -1) + 1
            if (key, index) in built.header or index >= len(rects.get(key, ())):   # Only the header button itself.
                continue
            places.append((key, rects[key][index]))
        found = []
        for (first, a), (then, b) in zip(places, places[1:]):
            tolerance = min(a[3], b[3]) / 2
            above = b[1] + b[3] / 2 > a[1] + a[3] / 2 + tolerance
            same_row = abs((b[1] + b[3] / 2) - (a[1] + a[3] / 2)) <= tolerance
            if above or (same_row and b[0] < a[0] - 1):
                found.append("Tab goes back from %s to %s" % (first, then))
        return found

    def wheeled(self, built, plan, natural):
        """Every control real wheel turns over each scroll window bring into view, down to each end."""
        seen = shown_controls(plan, REGION)
        for key, box in list(plan.scroll.items()):
            if box.get("over"):
                continue
            ui = kit.UiState()
            current = built.plan(ui)
            for _ in range(400):
                box = current.scroll.get(key)
                if box is None:
                    break
                x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                if not kit.turn(current, ui, wheel('WHEELDOWNMOUSE'), x, y):
                    break
                current = built.plan(ui)
                seen |= shown_controls(current, REGION)
                heights(current, natural)
        return seen

    def tabbed(self, built, order, natural):
        """Tab through the plan's order from nothing focused, as every host steps it (``card_kit.tab_step``): the
        controls it showed out of view, the stops it walked, the plan at the end, the stops it landed on that were not
        in the order as it stood (stray) and every stop any order offered on the way (seen). The order changes as Tab
        scrolls: a commit withheld while its disclosure is out of view (``disclosure_gate``) joins it once the scroll
        shows it (AI Render's bill at 2x, 2.2.0) and leaves it once scrolled away (Photo Drop's Make), so Tab goes on
        until it has walked as many stops as the order holds."""
        ui, missed, walked, stray, seen = kit.UiState(), [], [], [], set()
        plan = built.plan(ui)
        while len(walked) < len(plan.focus_order) and len(walked) < 2 * len(order) + 4:
            before = list(plan.focus_order)   # Each step lands on a stop of the order as it stood.
            seen |= set(before)
            kit.tab_step(plan, ui)
            if ui.focus not in before:
                stray.append(ui.focus)
            walked.append(ui.focus)
            plan = built.plan(ui)
            if not shown_whole(plan, REGION, ui.focus):
                missed.append(ui.focus)
            if len(RINGS(plan)) > 1:   # One copy, one ring: the heading's x and a Close are separate stops.
                missed.append(("two rings", ui.focus))
        seen |= set(plan.focus_order)
        return missed, walked, plan, stray, seen

    def test_a_reversed_footer_fails_the_reading_order(self):
        """Negative control: a card whose x and action row share ``cancel`` and whose Tab order puts Accept before the
        Cancel left of it (199bb42's last-place order on the review card) fails; built in order, it passes."""
        class Footer:
            def __init__(self, reverse):
                self.reverse = reverse

            def layout(self, view, region_w, region_h, scale, ui):
                b = kit.Builder(view, scale, 420 * scale, ui, padding=24)
                b.heading("Review", 20, width=b.inner - 40 * scale)
                b.close_button("cancel")
                b.paragraph("Read it, then accept or cancel.", 13)
                b.buttons([("cancel", None, "Cancel", "secondary", True), ("accept", None, "Accept", "primary", True)])
                if self.reverse:
                    b.focus[-2:] = b.focus[-2:][::-1]
                return b.place((region_w - b.width) / 2, region_h - 20 * scale, True, (region_w, region_h))
        self.assertEqual(self.reading_order(Built(Footer(False), 1.0)), [])
        self.assertTrue(self.reading_order(Built(Footer(True), 1.0)), "a reversed footer passed")

    def test_a_withheld_commit_joins_tab_once_scrolling_shows_its_disclosure(self):
        """AI Render at 2x in this view: its bill is out of view at the top, so Render is withheld (no Tab stop, a hint
        on it); Tab scrolls the card down, the bill shows, Render is offered and Tab lands on it (disclosure_gate)."""
        key = next(k for k in card_gallery.FACTORIES if k[1] == "AiRenderCard")
        with card_gallery.built(key) as card:
            built = Built(card, 2.0)
            built.expand()
            first = built.plan(kit.UiState())
            render = ("render", card.camera_uid)   # Render carries the camera it is drawn for.
            self.assertNotIn(render, first.focus_order, "Render offered with its bill out of view")
            missed, walked, _last, stray, _seen = self.tabbed(built, first.focus_order, {})
            self.assertIn(render, walked, "Tab never reached Render once the bill showed")
            self.assertEqual((missed, stray), ([], []))

    def test_every_select_lists_its_options_inside_the_view(self):
        self.assertEqual(self.each(self.check_selects), [])

    def check_selects(self, _key, built):
        found = []
        plan = built.plan(kit.UiState())
        for params in [op[3] for op in plan.ops if op[0] == "kit" and op[1] == "select" and op[3].get("action")]:
            opener = next(((a, v) for _r, a, v in plan.hits if a == params["action"]), None)
            if opener is None:
                continue
            built.card.act(opener[0], opener[1], HOST)
            opened = built.plan(kit.UiState())
            for op in opened.ops:
                if op[0] == "kit" and op[1] == "select_popover":
                    panel = card_kit_fit.overlay_cover("select_popover", op[2], op[3], built.scale)   # As drawn.
                    if not inside(panel, (0, 0) + REGION):
                        found.append("list %s outside the view" % params["action"])
            for rect, action, value in opened.hits:
                if rect[3] > 0.5 and not inside(rect, (0, 0) + REGION):
                    found.append("open list control outside the view %s" % ((action, value),))
            built.card.act(opener[0], opener[1], HOST)   # Closed again.
        return found


FOCUS = ("list_open", None)


def RINGS(plan):
    """The drawn controls whose focus ring shows."""
    flags = {"button": 4, "closebtn": 2, "checkbox": 3, "disclosure": 4}
    return [op for op in plan.ops if op[0] in flags and op[flags[op[0]]][2]]


class LongListTests(unittest.TestCase):
    OPTIONS = [("v%02d" % index, "Option %d" % index) for index in range(40)]
    KEY = "list:pick@list_open"

    def plan(self, ui, scale, highlighted=None, selected="v00"):
        b = kit.Builder(VIEW, scale, min(400 * scale, REGION[0] - 32 * scale), ui, padding=24)
        b.heading("Pick one", 20, width=b.inner - 40 * scale)
        b.select("list_open", None, self.OPTIONS, selected, open=True, highlighted=highlighted, label="Choice",
                 option_action="pick")
        b.buttons([("cancel", None, "Cancel", "secondary", True), ("done", None, "Done", "primary", True)])
        return b.place((REGION[0] - b.width) / 2, min(REGION[1] - 16 * scale, (REGION[1] + b.height()) / 2), True,
                       REGION)

    def test_a_list_longer_than_the_view_scrolls_to_every_option(self):
        for scale in SCALES:
            with self.subTest(scale=scale):
                ui = kit.UiState(focus=FOCUS)   # Its control brought into view (Tab), as a person would.
                plan = self.plan(ui, scale)
                box = plan.scroll.get("list:pick@list_open")
                self.assertIsNotNone(box, "a 40-row list in a 600-pixel view must scroll")
                seen = set()
                for _ in range(200):
                    picks = [(rect, value) for rect, action, value in plan.hits if action == "pick"]
                    for rect, value in picks:
                        self.assertTrue(inside(rect, (0, 0) + REGION), (value, rect))
                        seen.add(value)
                    x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                    if not kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), x, y):
                        break
                    plan = self.plan(ui, scale)
                self.assertEqual(seen, {value for value, _label in self.OPTIONS})
                self.assertTrue(any(op[0] == "shape" for op in plan.ops), "drawn")

    def test_slow_trackpad_pans_move_the_list(self):
        """A pan of a few pixels at a time (a trackpad, macOS's smooth wheel) adds up: the offset is kept in pixels
        and rounded to rows only for display."""
        for scale in SCALES:
            with self.subTest(scale=scale):
                ui = kit.UiState(focus=FOCUS)
                plan = self.plan(ui, scale)
                box = plan.scroll["list:pick@list_open"]
                x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                first = [value for _rect, action, value in plan.hits if action == "pick"][0]
                for _ in range(40):   # 6 pixels down at a time.
                    kit.turn(plan, ui, wheel('TRACKPADPAN', -6), x, y)
                    plan = self.plan(ui, scale)
                now = [value for _rect, action, value in plan.hits if action == "pick"][0]
                self.assertNotEqual(now, first, "slow pans never moved the list")
                for _ in range(40):   # And back up.
                    kit.turn(plan, ui, wheel('TRACKPADPAN', 6), x, y)
                    plan = self.plan(ui, scale)
                self.assertEqual([value for _rect, action, value in plan.hits if action == "pick"][0], first)

    def test_a_list_at_its_end_keeps_the_wheel(self):
        ui = kit.UiState(focus=FOCUS)
        plan = self.plan(ui, 1.0)
        box = plan.scroll["list:pick@list_open"]
        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
        self.assertTrue(kit.turn(plan, ui, wheel('WHEELUPMOUSE'), x, y), "at its top, the wheel went beneath it")

    def test_a_reopened_list_starts_at_its_choice(self):
        ui = kit.UiState(focus=FOCUS)
        self.plan(ui, 1.0, selected="v30")
        self.assertIn("v30", {v for _r, a, v in self.plan(ui, 1.0, selected="v30").hits if a == "pick"})

    def test_the_keyboard_highlight_scrolls_into_view_once(self):
        ui = kit.UiState(focus=FOCUS)
        plan = self.plan(ui, 2.0, highlighted="v35")
        self.assertIn("v35", {value for _rect, action, value in plan.hits if action == "pick"})
        box = plan.scroll["list:pick@list_open"]
        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
        self.assertTrue(kit.turn(plan, ui, wheel('WHEELUPMOUSE'), x, y))   # The wheel may scroll it away again.
        before = ui.scroll["list:pick@list_open"]
        self.plan(ui, 2.0, highlighted="v35")
        self.assertLess(ui.scroll["list:pick@list_open"], before + 1e-6)

    def test_the_wheel_over_an_open_list_turns_the_list_first(self):
        ui = kit.UiState(focus=FOCUS)
        plan = self.plan(ui, 4.0)
        box = plan.scroll["list:pick@list_open"]
        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
        self.assertEqual(kit.scroll_box_at(plan, x, y, 10.0), "list:pick@list_open")

    def test_keyboard_nav_scrolls_long_list_with_arrows_page_home_end_and_consumes_typing(self):
        ui = kit.UiState(focus=FOCUS)
        plan = self.plan(ui, 2.0, selected="v00")
        acted = []
        act = lambda a, v: acted.append((a, v))
        key = lambda kind, ch="": SimpleNamespace(type=kind, value='PRESS', unicode=ch)
        # Typing and Backspace are consumed while open and never act.
        for ev in (key('A', "a"), key('BACK_SPACE'), key('DEL')):
            self.assertTrue(kit.popover_key(plan, ui, ev, act))
        self.assertEqual(acted, [])
        # PageDown, End, Home, PageUp, Down, Up all scroll the highlighted option into view.
        for kind, expected in (('PAGE_DOWN', None), ('END', "v39"), ('HOME', "v00"), ('DOWN_ARROW', "v01"),
                               ('UP_ARROW', "v00")):
            self.assertTrue(kit.popover_key(plan, ui, key(kind), act))
            plan = self.plan(ui, 2.0, selected="v00")
            lit = plan.open_select["highlighted"]
            if expected is not None:
                self.assertEqual(lit, expected, kind)
            self.assertIn(lit, {v for _r, a, v in plan.hits if a == "pick"}, kind)
        # Wheeling away from END then pressing END snaps back into view.
        self.assertTrue(kit.popover_key(plan, ui, key('END'), act))
        plan = self.plan(ui, 2.0, selected="v00")
        box = plan.scroll["list:pick@list_open"]
        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
        for _ in range(20):
            kit.turn(plan, ui, wheel('WHEELUPMOUSE'), x, y)
            plan = self.plan(ui, 2.0, selected="v00")
        self.assertNotIn("v39", {v for _r, a, v in plan.hits if a == "pick"})
        self.assertTrue(kit.popover_key(plan, ui, key('END'), act))
        plan = self.plan(ui, 2.0, selected="v00")
        self.assertIn("v39", {v for _r, a, v in plan.hits if a == "pick"})
        # Return chooses the highlighted option.
        self.assertTrue(kit.popover_key(plan, ui, key('RET'), act))
        self.assertEqual(acted, [("pick", "v39")])

    def test_lights_world_picker_scrolls_by_wheel_and_keyboard_on_non_modal_card(self):
        """Lights' World picker (LightCard is non-modal) with 40 worlds scrolls by wheel and keyboard at every scale."""
        from angelo_agent import card_host_input, light_card
        worlds = ["World_%02d" % i for i in range(40)]
        rows = [{"name": "World_00", "type": "WORLD", "energy": 1.0, "on": True, "solo": False, "color": None,
                 "temperature": None, "role": None, "gobo": None, "ies": None}]
        saved_fold = light_card.SESSION["folded"]
        light_card.SESSION["folded"] = False
        self.addCleanup(light_card.SESSION.__setitem__, "folded", saved_fold)
        card = light_card.LightCard(rows=rows, worlds=worlds)
        card._adjust = lambda *_a, **_k: None
        self.assertFalse(card.modal)
        for region in (REGION, (640, 400)):
            for scale in SCALES:
                with self.subTest(region=region, scale=scale):
                    card.picked, card.open = "World_00", "world"
                    ui = kit.UiState(focus=("open", "world"))
                    plan = card.layout(VIEW, region[0], region[1], scale, ui)
                    self.assertIsNotNone(plan.open_select)
                    # Even though LightCard is non-modal, keys belong to the open dropdown.
                    self.assertTrue(card_host_input.takes(card, "VIEW_3D", plan, 0, 0, "key"))
                    key_name = plan.open_select["key"]
                    self.assertIn(key_name, plan.scroll)
                    seen = set()
                    for _ in range(250):
                        for rect, action, value in plan.hits:
                            if action == "world":
                                self.assertTrue(inside(rect, (0, 0) + region), (value, rect))
                                seen.add(value)
                        box = plan.scroll[key_name]
                        cx, cy = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                        if not kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), cx, cy):
                            break
                        plan = card.layout(VIEW, region[0], region[1], scale, ui)
                    self.assertEqual(seen, set(worlds))
                    # Keyboard END + RET selects World_39 and closes the picker.
                    self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='END', value='PRESS'),
                                                    lambda a, v: card.act(a, v, HOST)))
                    plan = card.layout(VIEW, region[0], region[1], scale, ui)
                    self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='RET', value='PRESS'),
                                                    lambda a, v: card.act(a, v, HOST)))
                    self.assertEqual(card.picked, "World_39")
                    self.assertIsNone(card.open)

    def test_sibling_selects_sharing_option_action_keep_open_scroll_and_highlight(self):
        """Regression: BakeMapsCard's 4 channel slots share option_action; closed siblings must not wipe slot 0."""
        ui = kit.UiState()
        for step in range(2):
            b = kit.Builder(VIEW, 2.0, 400, ui, padding=16)
            b.select("pack_open", "0", self.OPTIONS, "v00", open=True, option_action="pack_slot")
            b.select("pack_open", "1", self.OPTIONS, "v01", open=False, option_action="pack_slot")
            plan = b.place(20, 560, True, REGION)
            if step == 0:
                self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='END', value='PRESS'), lambda *_: None))
            else:
                self.assertEqual(plan.open_select["highlighted"], "v39")
                self.assertIn("v39", {v for _r, a, v in plan.hits if a == "pack_slot"})

    def test_setup_card_language_menu_scrolls_at_small_window_and_high_scale(self):
        from angelo_agent import setup_card
        langs = [("lang_%02d" % i, "Language %02d" % i) for i in range(21)]
        chosen = ["lang_00"]
        effects = SimpleNamespace(
            languages=lambda: langs, language=lambda: chosen[0],
            set_language=lambda v: chosen.__setitem__(0, v), look=lambda: "dark", set_look=lambda _v: None,
            import_source=lambda: (None, None), get=lambda k, d=None: d, set=lambda *_a: None,
            apps_menu_offer=lambda: False)
        for region, scale in (((640, 480), 2.0), ((800, 600), 4.0)):
            with self.subTest(region=region, scale=scale):
                chosen[0] = "lang_00"
                card = setup_card.SetupCard(effects, lambda *_a: None)
                card.menu_open = True
                ui = kit.UiState(focus=("language_menu", None))   # Scrolled so the Language control is in view.
                plan = card.layout(VIEW, region[0], region[1], scale, ui)
                self.assertIsNotNone(plan.open_select, "SetupCard must fall back to scrollable select_popover")
                key_name = plan.open_select["key"]
                self.assertIn(key_name, plan.scroll)
                seen = set()
                for _ in range(150):
                    for rect, action, value in plan.hits:
                        if action == "language":
                            self.assertTrue(inside(rect, (0, 0) + region), (value, rect))
                            seen.add(value)
                    box = plan.scroll[key_name]
                    cx, cy = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                    if not kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), cx, cy):
                        break
                    plan = card.layout(VIEW, region[0], region[1], scale, ui)
                self.assertEqual(seen, {code for code, _ in langs})
                self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='END', value='PRESS'),
                                                lambda a, v: card.act(a, v, HOST)))
                plan = card.layout(VIEW, region[0], region[1], scale, ui)
                self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='RET', value='PRESS'),
                                                lambda a, v: card.act(a, v, HOST)))
                self.assertEqual(chosen[0], "lang_20")
                self.assertFalse(card.menu_open)

    def test_setup_card_scrollable_language_menu_keeps_click_away_over_exposed_form_controls(self):
        """MUST-7: in a wide, short view at high scale where Language has a separate label column and falls back to
        the scrollable list, clicking the exposed left side of 'Use my Blender settings' closes the menu instead of
        toggling the import option."""
        from angelo_agent import setup_card
        langs = [("lang_%02d" % i, "Language %02d" % i) for i in range(21)]
        source = SimpleNamespace(app="Blender", version_label="4.5")
        effects = SimpleNamespace(
            languages=lambda: langs, language=lambda: "lang_00", set_language=lambda _v: None,
            look=lambda: "dark", set_look=lambda _v: None, import_source=lambda: (source, None),
            get=lambda k, d=None: d, set=lambda *_a: None, apps_menu_offer=lambda: False)
        region, scale = (1400, 880), 2.0
        card = setup_card.SetupCard(effects, lambda *_a: None)
        ui = kit.UiState(focus=("language_menu", None))
        # First lay out closed to locate the 'Use my Blender settings' ("import") control beside language_menu.
        closed = card.layout(VIEW, region[0], region[1], scale, ui)
        imp_rect = next((r for r, a, _v in closed.hits if a == "import"), None)
        self.assertIsNotNone(imp_rect, "expected 'import' row visible beside language control")
        self.assertTrue(any(a == "language_menu" for _r, a, _v in closed.hits))
        # Now open the language menu: must use scrollable fallback AND keep click-away over exposed left of import.
        card.menu_open = True
        opened = card.layout(VIEW, region[0], region[1], scale, ui)
        self.assertIsNotNone(opened.open_select)
        panel = opened.open_select["panel"]
        # Confirm left side of import row is exposed to the left of the right-column popover panel.
        left_x = imp_rect[0] + 10
        left_y = imp_rect[1] + imp_rect[3] / 2
        self.assertLess(left_x, panel[0], "left side of import row should lie outside the right-hand popover")
        hit = kit.hit_test(opened, left_x, left_y)
        self.assertEqual(hit, ("menu_close", None), "exposed import control must be covered by click-away layer")
        # Clicking there closes the menu and leaves use_blender unchanged.
        card.act(hit[0], hit[1], HOST)
        self.assertFalse(card.menu_open)
        self.assertFalse(card.use_blender)
        # Every hit in the opened plan stays inside the region.
        for rect, action, value in opened.hits:
            if rect[3] > 0.5:
                self.assertTrue(inside(rect, (0, 0) + region), (action, value, rect))


class WelcomeScreenTests(unittest.TestCase):
    def test_the_welcome_scrolls_to_every_control_when_it_cannot_fit(self):
        """It shrinks to fit (``welcome_screen._fit``, to 0.6 at most); still taller than the view (800 x 600) it
        scrolls (``_scrolled``): what a click reaches is inside the view, the wheel's offsets reach every control
        (Start creating last), and Tab to any control brings it whole into view."""
        import test_native_studio_discoverability as fixtures
        welcome = fixtures.welcome_screen
        with mock.patch.object(welcome, "shortcut_keys", lambda: ["Ctrl", "Alt", "M"]):
            for region in (REGION, (1024, 600)):
                for scale in SCALES:
                    with self.subTest(region=region, scale=scale):
                        self.check(welcome, fixtures.View(), region, scale)

    def check(self, welcome, view, region, scale):
        plan = welcome.layout(view, region[0], region[1], scale)
        every = {(action, value) for _rect, action, value in plan["focus_hits"]}
        most, seen, offset = plan["scroll"]["most"], set(), 0.0
        while True:
            plan = welcome.layout(view, region[0], region[1], scale, scroll=offset)
            for rect, action, value in plan["hits"]:
                self.assertTrue(inside(rect, (0, 0) + region), (action, value, rect, plan["scale"]))
                seen.add((action, value))
            if offset >= most:
                break
            offset = min(most, offset + 54 * plan["scale"])
        self.assertEqual(every - seen, set(), "out of the wheel's reach")
        self.assertIn(("start", None), every)
        for key in every:
            plan = welcome.layout(view, region[0], region[1], scale, follow=key)
            self.assertIn(key, {(action, value) for _rect, action, value in plan["hits"]}, ("Tab", key))


PLACED = r"\.place\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*(\(region_w, region_h\)|region)\)"
_ROW_DRAW_CALLS = frozenset({"text", "icon"})


def _centres_card(source):
    """Whether ``source`` vertically centres a card on a region (``(region_h|room|height + ...) / 2``), skipping
    expressions inside text/icon draw calls that centre a label inside a row."""
    tree = ast.parse(source)

    def walk(node):
        if isinstance(node, ast.Call):
            callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if callee in _ROW_DRAW_CALLS:
                return False
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                and isinstance(node.right, ast.Constant) and node.right.value == 2
                and isinstance(node.left, ast.BinOp) and isinstance(node.left.op, ast.Add)
                and isinstance(node.left.left, ast.Name) and node.left.left.id in ("region_h", "room", "height")):
            return True
        return any(walk(child) for child in ast.iter_child_nodes(node))

    return walk(tree)


class CentredClampLint(unittest.TestCase):
    OWN_FIT = {"welcome_screen.py": "not a kit plan: shrinks to fit, WelcomeScreenTests proves nothing leaves the view"}

    def test_a_centred_card_is_placed_with_its_region(self):
        """A card centred on the view and clamped under its top (``min(region_h - 16 * s, (region_h + h) / 2)``) is
        placed by ``Builder.place`` with the region, where the kit scrolls one taller than the room it has."""
        checked = 0
        for path in sorted(ADDON.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            if not _centres_card(text) or path.name in self.OWN_FIT:
                continue
            checked += 1
            with self.subTest(module=path.name):
                self.assertTrue(re.search(PLACED, text), "centres a card without placing it with its region")
        self.assertGreaterEqual(checked, 15, "lint must still inspect every centred card module")

    def test_the_lint_catches_centred_cards_and_skips_text_centred_in_a_row(self):
        self.assertTrue(_centres_card("top = min(region_h - 16 * s, (region_h + b.height()) / 2)\n"))
        self.assertTrue(_centres_card("top = (height + card_h) / 2\n"))
        self.assertFalse(_centres_card("view.text(line, x, top + (height + len(lines) * 12) / 2 - 12, 11, color)\n"))


if __name__ == "__main__":
    unittest.main()
