# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card's open list takes the keyboard (``ui_kit_select.list_key``, routed for every host by
``card_list_input.route``: ``card_host`` over the view and its overlapping regions, ``providers_page_host``'s sheets).

Found by the review of the sky star merge (e1714b8b216, MUST-3): ``select_key`` had no caller, so no card's open list
answered the arrow keys. Its own review (r1 of a58d486777d) then asked for one lit row drawn, scrolled and acted on;
input metadata kept out of drawing; the plan laid out again when the keys move; the list owning the keyboard while open
(a text field stops editing, Tab closes it); a list kept per control (siblings sharing an option action);
two queued Escapes never reopening it; Return closing an empty list; nothing acting on a row that is not drawn; both
hosts. Checked on every card in the gallery that draws a select (as built and in its named states), at 1x and 2x.
Contract: doc/angelo/ui_kit.rst, "Using the kit".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import inspect
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from test_native_every_surface_scrolls import HOST, NAMED, REGION, Built, card_gallery, kit, ui_kit_select
from angelo_agent import card_list_input


def _dotted(node):
    """``a.b.c`` for a Name/Attribute chain, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id] + parts[::-1]) if isinstance(node, ast.Name) else None


def _called(call):
    return _dotted(call.func)


ROOT = Path(__file__).resolve().parents[3]


def popover(plan):
    return next((op for op in reversed(plan.ops) if op[0] == "kit" and op[1] == "select_popover"), None)


def press(kind):
    return SimpleNamespace(type=kind, value='PRESS')


def check(name, built):
    """Problems with each select ``built`` draws, and how many lists were checked."""
    found, checked = [], 0
    plan = built.plan(kit.UiState())
    for op in plan.ops:   # r8: every select's params reach its renderer (input metadata included) without a TypeError.
        if op[0] == "kit" and op[1] == "select":
            try:
                inspect.signature(ui_kit_select.draw_select).bind(None, op[2], 1.0, None, **op[3])
            except TypeError as error:
                found.append("%s: draw_select refuses the control's params: %s" % (op[3].get("action"), error))
    selects = [op[3] for op in plan.ops if op[0] == "kit" and op[1] == "select" and op[3].get("action")
               and op[3].get("enabled", True)]
    for params in selects:
        opener = next(((a, v) for _r, a, v in plan.hits if a == params["action"] and v == params.get("value")), None)
        if opener is None:
            continue
        built.card.act(opener[0], opener[1], HOST)
        ui = kit.UiState()
        opened = built.plan(ui)
        op = popover(opened)
        if op is None or not op[3].get("kit_keys", True):
            if op is not None:
                built.card.act(opener[0], opener[1], HOST)
            continue
        options, action = [o[0] for o in op[3]["options"]], op[3]["action"]
        try:   # Input metadata never reaches drawing (r1 MUST-1: a TypeError on every open select).
            inspect.signature(ui_kit_select.draw_popover).bind(None, op[2], 1.0, None, **op[3])
        except TypeError as error:
            found.append("%s: draw_popover refuses the popover's params: %s" % (opener, error))
        if len(options) < 2:
            built.card.act(opener[0], opener[1], HOST)
            continue
        checked += 1
        start = options.index(op[3]["selected"]) if op[3].get("selected") in options else -1
        target, lit = ui_kit_select.list_key(opened, ui, 'DOWN_ARROW')
        if (target, lit) != (None, options[(start + 1) % len(options)]):
            found.append("%s: Down lit %r, not the option after the chosen one" % (opener, lit))
        relaid = built.plan(ui)
        if popover(relaid) is None or popover(relaid)[3].get("highlighted") != lit:
            found.append("%s: the lit option is not the one drawn lit" % (opener,))
        target, lit = ui_kit_select.list_key(relaid, ui, 'END')
        relaid = built.plan(ui)
        if lit != options[-1] or options[-1] not in [v for _r, a, v in relaid.hits if a == action]:
            found.append("%s: End's option %r is not in the list's view" % (opener, lit))
        target, _lit = ui_kit_select.list_key(relaid, ui, 'RET')
        if target != (action, options[-1]):
            found.append("%s: Return chose %r" % (opener, target))
        try:   # Dispatched as the host does; a choice that writes Blender data (Lights' temperature) needs Blender.
            built.card.act(target[0], target[1], HOST)
        except ImportError:
            built.card.act(opener[0], opener[1], HOST)   # Closed as a click on its control would, to go on.
        after = built.plan(kit.UiState())
        chosen = next((op[3] for op in after.ops if op[0] == "kit" and op[1] == "select"
                       and op[3].get("action") == opener[0] and op[3].get("value") == opener[1]), None)
        if popover(after) is not None and popover(after)[3].get("list") == op[3].get("list"):
            built.card.act(opener[0], opener[1], HOST)   # A card that keeps its list open after a choice.
        elif chosen is None:
            found.append("%s: the control is gone after its choice" % (opener,))
        # Escape closes through the control that opened it; a second queued Escape does nothing.
        built.card.act(opener[0], opener[1], HOST)
        ui = kit.UiState()
        opened = built.plan(ui)
        if popover(opened) is None:
            continue
        first, _lit = ui_kit_select.list_key(opened, ui, 'ESC')
        second = ui_kit_select.list_key(opened, ui, 'ESC')
        if first != opener or second != (None, None):
            found.append("%s: Escape acted on %r then %r" % (opener, first, second))
        built.card.act(first[0], first[1], HOST)
        if popover(built.plan(kit.UiState())) is not None:
            found.append("%s: Escape left the list open" % (opener,))
    return ["%s: %s" % (name, line) for line in found], checked


class EveryCardTests(unittest.TestCase):
    def test_every_cards_open_list_takes_the_keyboard(self):
        problems, checked = [], 0
        for key in sorted(card_gallery.FACTORIES):
            with card_gallery.built(key) as probe:
                names = ["as built"] + [name for name, _change in NAMED.get(type(probe).__name__, ())]
            for name in names:
                for scale in (1.0, 2.0):
                    with card_gallery.built(key) as card:
                        change = dict(NAMED.get(type(card).__name__, ())).get(name)
                        if change is not None:
                            change(card)
                        built = Built(card, scale, REGION)
                        built.expand()
                        found, count = check("%s %s %gx" % (key[1], name, scale), built)
                        problems += found
                        checked += count
        self.assertEqual([], problems)
        self.assertGreaterEqual(checked, 4, "too few cards in the gallery opened a list: the test checks too little")


class Plan(SimpleNamespace):
    """A stand-in plan; the kit holds a closed list's plan weakly, as it does card_kit.Plan."""


def plan_with(options, selected=None, highlighted=None, opener=("pick_open", None), shown=None):
    """A plan holding one open list of ``options`` whose drawn rows are ``shown`` (default all)."""
    params = {"options": tuple((o, o) for o in options), "selected": selected, "highlighted": highlighted,
              "action": "pick", "opener": opener, "list": ui_kit_select.list_id("pick", opener[1]), "kit_keys": True}
    hits = [((0, i * 10, 10, 10), "pick", o) for i, o in enumerate(shown if shown is not None else options)]
    return Plan(ops=[("kit", "select_popover", (0, 0, 10, 10), params)], hits=hits)


class ListKeyTests(unittest.TestCase):
    def test_keys_queued_before_a_redraw_act_on_the_option_the_keys_reached(self):
        # Review r2 of 941e775f1f2, MUST-1: Blender drains queued events before drawing; End then Return on the same
        # (not yet redrawn) plan chooses End's option, never the drawn one.
        ui = kit.UiState()
        plan = plan_with("abcd", selected="a", highlighted="b")
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'END'), (None, "d"))
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'RET'), (("pick", "d"), None))
        ui = kit.UiState()
        ui_kit_select.list_key(plan, ui, 'DOWN_ARROW')
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'DOWN_ARROW'), (None, "c"),
                         "from the live row (nothing lit: the choice, a), never a row the plan drew")

    def test_the_pointer_resting_on_a_row_moves_the_lit_row(self):
        ui = kit.UiState()
        plan = plan_with("abcd", selected="a")
        card_list_input.moved(plan, ui, ("pick", "c"))
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'DOWN_ARROW'), (None, "d"))
        card_list_input.moved(plan, ui, ("other", "x"))   # Off the list: the lit row stays.
        self.assertEqual(ui.list_keys["list:pick"], "d")

    def test_a_row_not_drawn_is_scrolled_to_by_a_new_layout_never_acted_on(self):
        # Review r2, MUST-2: the off-screen Return asks for a layout (card_host's cache key) that scrolls to the row.
        ui = kit.UiState(lists_followed={"list:pick": "f"})
        plan = plan_with("abcdef", selected="a", shown="abc")
        ui_kit_select.list_key(plan, ui, 'END')
        before = dict(ui.list_keys)
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'RET'), (None, "f"))
        self.assertNotEqual(before.get("follow"), ui.list_keys.get("follow"))
        self.assertNotIn("list:pick", ui.lists_followed)
        shown = plan_with("abcdef", selected="a", shown="def")
        self.assertEqual(ui_kit_select.list_key(shown, ui, 'RET'), (("pick", "f"), None))

    def test_a_card_changed_since_its_layout_takes_nothing_from_its_lists(self):
        # r11 of 3772ef0e164, MUST-1 and MUST-2: Decals' Right (its own key_event) or UV Checker's header toggle
        # changed the card; a Return or a row's click queued before the redraw chose in the old list (a mask saved to
        # the next picture; a UV map written with the checker off). A changed card's lists wait for the next layout.
        ui = kit.UiState()
        plan = plan_with("abc", selected="a")
        self.assertFalse(card_list_input.changed(plan, ui, False), "unchanged: nothing happens")
        self.assertEqual(len(plan.hits), 3)
        acted = []
        self.assertTrue(card_list_input.changed(plan, ui, True))
        for key in ('RET', 'NUMPAD_ENTER', 'SPACE', 'DOWN_ARROW', 'END'):
            self.assertTrue(card_list_input.route(press(key), plan, ui, None, lambda a, v: acted.append((a, v))), key)
        self.assertEqual(acted, [], "nothing chosen in the old list")
        self.assertEqual(plan.hits, [], "its rows take no click")
        fresh = plan_with("abc", selected="a")   # Laid out again: its keys act as before.
        card_list_input.route(press('RET'), fresh, ui, None, lambda a, v: acted.append((a, v)))
        self.assertEqual(acted, [("pick", "a")])

    def test_a_key_the_card_takes_itself_leaves_the_old_lists_stale(self):
        # r11-r13: Decals' Right (its own key_event) moved to the next picture; the old plan's lists then take nothing
        # until the next layout. card_host and card_host_input dispatch a card's keys through card_list_input.card_key
        # (the card's own path and the one over a region drawn over the view), never card.key_event directly. The
        # providers sheet runs card.key_event in its grant ticket (providers_page_actions.sheet_key) and then calls
        # card_list_input.changed(plan, ui, True) itself, as card_key does; checked by structure, not by its text.
        taken = []

        class Card:
            def key_event(self, event, host):
                taken.append(event.type)
                return event.type == 'RIGHT_ARROW'
        ui, plan = kit.UiState(), plan_with("abc", selected="a")
        self.assertFalse(card_list_input.card_key(Card(), press('LEFT_SHIFT'), None, plan, ui))
        self.assertEqual(len(plan.hits), 3, "a key the card leaves changes nothing")
        self.assertTrue(card_list_input.card_key(Card(), press('RIGHT_ARROW'), None, plan, ui))
        self.assertEqual(plan.hits, [])
        acted = []
        self.assertTrue(card_list_input.route(press('RET'), plan, ui, None, lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [], "Return after Right chooses nothing in the old list")
        root = Path(card_list_input.__file__).parent
        actions_tree = ast.parse((root / "providers_page_actions.py").read_text(encoding="utf-8"))
        sheet_key = next(n for n in ast.walk(actions_tree) if isinstance(n, ast.FunctionDef) and n.name == "sheet_key")
        ticketed = [[ast.unparse(a) for a in n.args] for n in ast.walk(sheet_key)
                    if isinstance(n, ast.Call) and _called(n) == "grant_guard.ticketed"]
        self.assertIn(["'sheet.'", "action", "value", "card.key_event", "event", "host"], ticketed,
                      "providers_page_actions.sheet_key runs card.key_event in the sheet's own ticket (prefix, "
                      "action, value, then the callback and its arguments)")
        sheet_tree = ast.parse((root / "providers_page_host.py").read_text(encoding="utf-8"))
        def sheet_answer(call):   # key_answer(window, "providers", "sheet." + kf[0], kf[1], sheet_key, *kf, card, ...)
            if not isinstance(call, ast.Call):
                return False
            args = [ast.unparse(a) for a in call.args]
            return (_called(call) == "grant_hints.key_answer"
                    and args[:5] == ["window", "'providers'", "'sheet.' + kf[0]", "kf[1]",
                                     "providers_page_actions.sheet_key"]
                    and args[5:] == ["*kf", "card", "event", "host"])
        branches = [n for n in ast.walk(sheet_tree) if isinstance(n, ast.If)
                    and any(sheet_answer(c) for c in ast.walk(n.test))]
        self.assertEqual(len(branches), 1, "the sheet's keys run in their \"sheet.\" ticket through "
                                           "grant_hints.key_answer, with the focused action, value and sheet_key")
        first = branches[0].body[0]
        self.assertTrue(isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
                        and _called(first.value) == "card_list_input.changed"
                        and [ast.unparse(a) for a in first.value.args] == ["plan", "ui", "True"],
                        "a key the sheet took leaves its drawn lists stale first, as card_key does")
        for host in ("card_host.py", "card_host_input.py"):
            tree = ast.parse((root / host).read_text(encoding="utf-8"))
            names = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "")
                     == "key_event"]
            self.assertEqual(names, [], "%s calls key_event directly at %s" % (host, names))
            refs = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "key_event"
                    and isinstance(n.value, ast.Name) and n.value.id == "card"]
            self.assertEqual(refs, [], "%s hands card.key_event on at %s" % (host, refs))

    def test_uv_map_sets_nothing_once_the_checker_is_off(self):
        # r11 MUST-2, at the card: a row chosen after the view's header turned the checker off writes nothing.
        from angelo_agent import uv_checker_card
        settings = SimpleNamespace(show=False, uv_map="ACTIVE", uv_map_name="")
        class Card(uv_checker_card.UVCheckerCard):   # Its view's settings, without a view.
            settings = property(lambda self: settings)
        card = Card.__new__(Card)
        card.select_open, card._version = True, 0
        card.act("uv_map", "named:Extra", SimpleNamespace(redraw=lambda: None, close=lambda how: None))
        self.assertEqual((settings.uv_map, settings.uv_map_name, card.select_open), ("ACTIVE", "", False))
        settings.show = True   # On: the row sets the map (held-out: the guard is the checker's state, not the row).
        card.select_open = True
        with unittest.mock.patch.object(uv_checker_card, "_redraw_views", lambda: None), \
                unittest.mock.patch.object(Card, "_recount", lambda self: None, create=True):
            card.act("uv_map", "named:Extra", SimpleNamespace(redraw=lambda: None, close=lambda how: None))
        self.assertEqual((settings.uv_map, settings.uv_map_name), ("NAMED", "Extra"))

    def test_a_plan_acted_on_takes_no_more_keys(self):
        # Review r2, MUST-3: a pointer press (or a key that closed the list) before the next layout leaves the old
        # plan's list stale: a queued Escape never reopens it, a queued Return never chooses in it.
        ui = kit.UiState()
        plan = plan_with("abc", selected="a")
        card_list_input.pressed(plan, ui)
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'ESC'), (None, None))
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'RET'), (None, None))
        self.assertEqual(ui_kit_select.list_key(plan_with("abc", selected="a"), ui, 'RET'), (("pick", "a"), None))

    def test_the_list_opened_last_takes_the_keys(self):
        # Review r4 of 129c0c33fda, MUST-1: Sky and Sun keeps When and Until open together; the keys went to the
        # last-painted list. The one whose control acted last takes them (r6: by a click or a key alike).
        until = {"options": (("a", "a"), ("b", "b")), "selected": "a", "highlighted": None, "action": "until",
                 "opener": ("until_open", None), "list": "list:until", "kit_keys": True}
        when = dict(until, action="moment", opener=("moment_open", None), list="list:moment")
        select = {"action": "moment_open", "value": None, "list": "list:moment"}
        plan = Plan(ops=[("kit", "select", (0, 0, 9, 9), select), ("kit", "select_popover", (0, 0, 9, 9), when),
                         ("kit", "select_popover", (0, 0, 9, 9), until)], hits=[])
        ui = kit.UiState()
        self.assertEqual(ui_kit_select.open_list(plan, ui)["action"], "until", "nothing acted: the topmost")
        card_list_input.acted(Plan(ops=plan.ops, hits=[]), ui, "moment_open", None, lambda a, v: None)
        self.assertEqual(ui_kit_select.open_list(plan, ui)["action"], "moment")

    def host(self, plan, ui, log):
        """The hosts' act: its lists' transition first (card_list_input.acted), then the card's act (``log``)."""
        def act(a, v):
            if not card_list_input.acted(plan, ui, a, v, act):   # A dismissal with a list open: the list only.
                log.append((a, v))
        return act

    def test_keys_wait_until_the_card_shows_what_its_control_did(self):
        # Review r4, MUST-2: a Return queued with the release that opens a list reached the card's default action
        # (Pixel Art's Make). r5 MUST-1: a redraw while the button was held dropped the guard. r6: the guard follows the
        # control's act (a click's release or a key), never the press: a release outside the sheet never strands it,
        # and a key opening the list (Decals: Return, Shift+Tab, Return) is guarded too.
        plan = Plan(ops=[("kit", "select", (0, 0, 9, 9), {"action": "palette_open", "value": None,
                                                           "list": "list:palette"})], hits=[])
        ui, log = kit.UiState(), []
        card_list_input.pressed(plan, ui, ("palette_open", None))
        self.assertFalse(card_list_input.route(press('RET'), plan, ui, None, None), "a press alone guards nothing")
        held = Plan(ops=list(plan.ops), hits=[])   # Redrawn while the button is down; released there: it acts.
        self.host(held, ui, log)("palette_open", None)
        for kind in ('RET', 'TAB', 'ESC'):
            self.assertTrue(card_list_input.route(press(kind), held, ui, None, None), kind + " waits")
        fresh = Plan(ops=list(plan.ops), hits=[])
        self.assertFalse(card_list_input.route(press('RET'), fresh, ui, None, None),
                         "laid out again (no list): Return is the card's as before")
        self.assertNotIn("opening", ui.list_keys)

    def test_one_open_list_is_drawn_hit_and_keyed(self):
        # Unified with providers-cardkit-polish: multiple open selects stay independently tracked in plan.open_selects
        # with paint-order covers/above_covers and distinct list_key identities; open_list still drives the active
        # (last-opened) list else topmost, and Escape closes through the host transition.
        from angelo_agent import card_kit_fit
        ui = kit.UiState()
        moment_key = card_kit_fit.list_key("moment", None, "moment_open")
        for active, driven in ((None, "until"), (moment_key, "moment")):
            ui.list_keys = {"active": active} if active else None
            b = kit.Builder(None, 1.0, 400, ui)
            b.select("moment_open", None, (("a", "A"), ("b", "B")), "a", open=True, option_action="moment")
            b.select("until_open", None, (("a", "A"), ("b", "B")), "a", open=True, option_action="until")
            plan = b.place(10, 300, False, (800, 600))
            lists = [op[3] for op in plan.ops if op[0] == "kit" and op[1] == "select_popover"]
            self.assertEqual([p["action"] for p in lists], ["moment", "until"])
            self.assertEqual(len(plan.open_selects), 2)
            self.assertEqual(ui_kit_select.open_list(plan, ui)["action"], driven)
            other = "until" if driven == "moment" else "moment"
            log, keys = [], kit.UiState(list_keys=dict(ui.list_keys or {}))
            card_list_input.route(press('ESC'), plan, keys, None, self.host(plan, keys, log))
            self.assertEqual([a for a, _v in log], [other + "_open", driven + "_open"],
                             "Escape closes both through card_list_input.acted")

    def test_another_lists_control_replaces_the_open_list_once(self):
        until = {"options": (("a", "a"),), "selected": "a", "highlighted": None, "action": "until",
                 "opener": ("until_open", None), "list": "list:until", "kit_keys": True}
        ops = [("kit", "select", (0, 0, 9, 9), {"action": "moment_open", "value": None, "list": "list:moment"}),
               ("kit", "select", (0, 0, 9, 9), {"action": "until_open", "value": None, "list": "list:until",
                                                "card_open": True}),
               ("kit", "select", (0, 0, 9, 9), {"action": "x_open", "value": 1, "list": "list:x:1",
                                                "card_open": True}),
               ("kit", "select_popover", (0, 0, 9, 9), until)]
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("moment_open", None)   # By a click's release or a key alike.
        self.assertEqual(log, [("until_open", None), ("x_open", 1), ("moment_open", None)])
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("until", "a")
        self.assertEqual(log, [("x_open", 1), ("until", "a")], "a choice in the drawn list closes the ones behind it")
        # r6 SHOULD: Escape closed Until; a press on Moment before the redraw never toggles Until open again.
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        act = self.host(plan, ui, log)
        act("until_open", None)
        act("moment_open", None)
        self.assertEqual(log, [("x_open", 1), ("until_open", None), ("moment_open", None)])
        # r7 SHOULD: a choice closed Until; a Moment click queued before the redraw never reopens it.
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        act = self.host(plan, ui, log)
        act("until", "a")
        act("moment_open", None)
        self.assertEqual(log, [("x_open", 1), ("until", "a"), ("moment_open", None)])

    def test_a_list_scrolled_out_of_view_is_closed_by_its_own_state(self):
        # r7 MUST-2: Unwrap's list open but its control scrolled out (no popover placed); a click on Palette closes it
        # through its control, read from the card's own state, so the next click on Unwrap opens it at once.
        ops = [("kit", "select", (0, 0, 9, 9), {"action": "unwrap_open", "value": None, "list": "list:unwrap",
                                                "card_open": True, "open": True}),
               ("kit", "select", (0, 0, 9, 9), {"action": "palette_open", "value": None, "list": "list:palette",
                                                "card_open": False})]
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("palette_open", None)
        self.assertEqual(log, [("unwrap_open", None), ("palette_open", None)])

    def test_any_other_action_closes_the_open_lists_first(self):
        # r8 MUST-2: Unwrap open, UVs collapsed (its control gone, its flag kept), a Palette choice, UVs expanded:
        # Unwrap came back open. Any action that is not a list's own closes the open lists first.
        ops = [("kit", "select", (0, 0, 9, 9), {"action": "unwrap_open", "value": None, "list": "list:unwrap",
                                                "card_open": True}),
               ("kit", "select", (0, 0, 9, 9), {"action": "palette_open", "value": None, "list": "list:palette"})]
        plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("uvs", None)
        self.assertEqual(log, [("unwrap_open", None), ("uvs", None)])
        plan, ui, log = Plan(ops=ops[1:], hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("uvs", None)
        self.assertEqual(log, [("uvs", None)], "nothing open: the action alone")

    def test_a_closed_lists_rows_take_no_queued_click(self):
        # r8 MUST-3: Escape closed Where it shows; a click queued before the redraw wrote another mask row.
        params = {"options": (("a", "a"), ("b", "b")), "selected": "a", "highlighted": None, "action": "where",
                  "opener": ("where_open", None), "list": "list:where", "kit_keys": True}
        ops = [("kit", "select", (0, 0, 9, 9), {"action": "where_open", "value": None, "list": "list:where",
                                                "card_open": True}),
               ("kit", "select_popover", (0, 0, 9, 9), params)]
        plan = Plan(ops=ops, hits=[((0, 0, 9, 9), "where", "a"), ((0, 9, 9, 9), "where", "b"),
                                   ((0, 20, 9, 9), "apply", None)])
        ui, log = kit.UiState(), []
        card_list_input.route(press('ESC'), plan, ui, None, self.host(plan, ui, log))
        self.assertEqual([h[1] for h in plan.hits], ["apply"], "the closed list's rows are gone until the redraw")

    def test_a_dismissal_with_a_list_open_closes_the_list_only(self):
        # r9: Cancel with Palette open discarded Pixel Art's set-up; Tension Map's Done likewise. Each card's own
        # two-step dismissal holds through the host: the first closes the list, the next leaves the card.
        ops = [("kit", "select", (0, 0, 9, 9), {"action": "palette_open", "value": None, "list": "list:palette",
                                                "card_open": True})]
        for word in ("cancel", "close", "dismiss", "done"):
            plan, ui, log = Plan(ops=ops, hits=[]), kit.UiState(), []
            self.host(plan, ui, log)(word, None)
            self.assertEqual(log, [("palette_open", None)], word)
        plan, ui, log = Plan(ops=[], hits=[]), kit.UiState(), []
        self.host(plan, ui, log)("cancel", None)
        self.assertEqual(log, [("cancel", None)], "no list open: the card's own")

    def test_a_disabled_controls_open_list_still_closes(self):
        # r9: UV Checker's UV Map open, the checker turned off (its select disabled), then Show: the list came back.
        b = kit.Builder(None, 1.0, 400, kit.UiState())
        b.select("uv_open", None, (("a", "A"),), "a", open=True, enabled=False, option_action="uv")
        control = next(op[3] for op in b.place(10, 300, False, (800, 600)).ops if op[1:2] == ("select",))
        self.assertEqual((control["open"], control["card_open"]), (False, True), "drawn closed, held open")

    def test_a_key_the_card_acts_on_ends_a_held_press(self):
        # r9: a mask row held on one Decals picture, Right to the next, the release wrote the next picture's mask.
        ui = kit.UiState()
        ui.pressed = ("where", "a")
        self.assertFalse(card_list_input.route(press('RIGHT_ARROW'), Plan(ops=[], hits=[]), ui, None, None))
        self.assertIsNone(ui.pressed)
        ui.pressed = ("where", "a")
        card_list_input.route(press('LEFT_SHIFT'), Plan(ops=[], hits=[]), ui, None, None)
        self.assertEqual(ui.pressed, ("where", "a"), "a modifier alone ends nothing")
        for kind in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'MIDDLEMOUSE'):   # r11: Blender sends a notch as
            card_list_input.route(press(kind), Plan(ops=[], hits=[]), ui, None, None)   # a PRESS: the pointer's own.
            self.assertEqual(ui.pressed, ("where", "a"), kind)

    def test_any_card_action_leaves_the_old_layouts_list_without_keys(self):
        # r10: Right moved Decals to the next picture; a Return queued before the redraw chose in the old list.
        ui = kit.UiState()
        plan = plan_with("abc", selected="a")
        card_list_input.acted(plan, ui, "next_picture", None, lambda a, v: None)
        self.assertEqual(ui_kit_select.list_key(plan, ui, 'RET'), (None, None))

    def test_the_sheet_honours_a_dismissal_on_keys(self):
        sheet = HostTests.body(None, "providers_page_host.py", "_sheet_event")
        self.assertIn("if focused[0] in card_list_input.DISMISSALS and kit.has_live_popover(plan, ui):", sheet)
        self.assertIn("kit.dismiss_popover(plan, ui, _pop_act)", sheet)

    def test_keys_wait_while_a_lists_control_is_held(self):
        # r7 MUST-1: Return pressed before the release of a press on Palette ran Make Pixel Art.
        plan = Plan(ops=[("kit", "select", (0, 0, 9, 9), {"action": "palette_open", "value": None,
                                                           "list": "list:palette"})], hits=[])
        ui = kit.UiState()
        ui.pressed = ("palette_open", None)   # As the hosts hold it until the release, a drag away or leaving.
        self.assertTrue(card_list_input.route(press('RET'), plan, ui, None, None))
        ui.pressed = ("make", None)
        self.assertFalse(card_list_input.route(press('RET'), plan, ui, None, None), "another control's press")
        ui.pressed = None
        self.assertFalse(card_list_input.route(press('RET'), plan, ui, None, None), "the gesture ended")

    def test_real_motion_lights_a_row_and_asks_for_a_redraw(self):
        # Review r5, MUST-3: same-row motion lit the row without a redraw; Blender's motionless refresh took it too.
        ui = kit.UiState()
        plan = plan_with("abcd", selected="a")
        move = SimpleNamespace(type='MOUSEMOVE', mouse_x=5, mouse_y=5, mouse_prev_x=4, mouse_prev_y=5)
        self.assertTrue(card_list_input.moved(plan, ui, ("pick", "b"), move))
        self.assertFalse(card_list_input.moved(plan, ui, ("pick", "b"), move), "the same row: nothing to redraw")
        ui_kit_select.list_key(plan, ui, 'DOWN_ARROW')
        still = SimpleNamespace(type='MOUSEMOVE', mouse_x=5, mouse_y=5, mouse_prev_x=5, mouse_prev_y=5)
        self.assertFalse(card_list_input.moved(plan, ui, ("pick", "b"), still))
        self.assertEqual(ui.list_keys["list:pick"], "c", "a motionless refresh keeps the keys' row")
        self.assertTrue(card_list_input.moved(plan, ui, ("pick", "b"), move), "real motion takes it back, redrawn")

    def test_nothing_lit_is_not_the_none_option(self):
        # Review r5, SHOULD: with None an option and another chosen, nothing lit started the keys at None.
        ui = kit.UiState()
        self.assertEqual(ui_kit_select.list_key(plan_with([None, "b", "c"], selected="b"), ui, 'DOWN_ARROW'),
                         (None, "c"))
        b = kit.Builder(None, 1.0, 400, kit.UiState())
        b.select("pick_open", None, ((None, "None"), ("b", "B")), "b", open=True, option_action="pick")
        params = next(op[3] for op in b.place(10, 300, False, (800, 600)).ops if op[1:2] == ("select_popover",))
        self.assertFalse(params["has_lit"])
        b = kit.Builder(None, 1.0, 400, kit.UiState())
        b.select("pick_open", None, (("a", "A"), ("b", "B")), "a", open=True, enabled=False, option_action="pick")
        control = next(op[3] for op in b.place(10, 300, False, (800, 600)).ops if op[1:2] == ("select",))
        self.assertFalse(control["open"], "a disabled control never draws open")

    def test_a_disabled_selects_list_is_not_drawn(self):
        # Review r4, MUST-3: UV Checker turned off with its list open kept the rows clickable.
        b = kit.Builder(None, 1.0, 400, kit.UiState())
        b.select("map_open", None, (("a", "A"), ("b", "B")), "a", open=True, enabled=False, option_action="map")
        plan = b.place(10, 300, False, (800, 600))
        self.assertFalse([op for op in plan.ops if op[0] == "kit" and op[1] == "select_popover"])
        self.assertFalse([h for h in plan.hits if h[1] == "map"])

    def test_a_none_option_is_chosen_by_return(self):
        ui = kit.UiState()
        self.assertEqual(ui_kit_select.list_key(plan_with([None, "b"], selected=None), ui, 'RET'), (("pick", None), None))

    def test_moving_within_a_row_takes_the_highlight_back(self):
        ui = kit.UiState()
        plan = plan_with("abcd", selected="a")
        card_list_input.moved(plan, ui, ("pick", "b"))
        ui_kit_select.list_key(plan, ui, 'DOWN_ARROW')
        self.assertEqual(ui.list_keys["list:pick"], "c")
        card_list_input.moved(plan, ui, ("pick", "b"))   # The pointer moves again, still within B.
        self.assertEqual(ui.list_keys["list:pick"], "b")

    def test_a_stale_plan_is_laid_out_again_and_lets_tab_through(self):
        # Review r3 of f31a9aab959: a press that left the list open (its padding) must not freeze its keys: marking
        # it stale changes the host's layout key; a queued Tab on a stale list moves the focus.
        ui = kit.UiState()
        plan = plan_with("abc", selected="a")
        card_list_input.pressed(plan, ui)
        first = ui.list_keys.get("layouts")
        card_list_input.pressed(plan, ui)
        self.assertNotEqual(first, ui.list_keys.get("layouts"))
        self.assertIsNone(ui_kit_select.list_key(plan, ui, 'TAB'))

    def test_a_press_on_a_lists_own_control_ends_typing(self):
        # Review r3, MUST-4: a release that opens the list and a Backspace in one batch: typing ends at the press.
        plan = Plan(ops=[("kit", "select", (0, 0, 9, 9), {"action": "when_open", "value": None})], hits=[])
        ended = []
        card_list_input.pressed(plan, kit.UiState(), ("when_open", None), lambda: ended.append(1))
        card_list_input.pressed(plan, kit.UiState(), ("apply", None), lambda: ended.append(2))
        self.assertEqual(ended, [1])

    def test_the_drawn_lit_row_is_the_keys_row(self):
        # Review r3, MUST-1: the renderer drew the hovered row while the keys acted on another. A list the kit's keys
        # drive draws only the keys' row (the pointer moves it: moved).
        import inspect as _inspect
        source = _inspect.getsource(ui_kit_select.draw_popover)
        self.assertIn("lit = (has_lit and value == highlighted) if kit_keys else", source)

    def test_a_none_option_value_with_nothing_lit(self):
        self.assertEqual(ui_kit_select.list_key(plan_with([None, "b"], selected=None), kit.UiState(), 'DOWN_ARROW'),
                         (None, "b"))

    def test_any_key_while_a_list_is_open_ends_a_fields_typing(self):
        # Review r2, MUST-4: a field left editing when a list opened would take Backspace.
        ended = []
        taken = card_list_input.route(press('BACK_SPACE'), plan_with("abc"), kit.UiState(), "card", None, ended.append)
        self.assertEqual((taken, ended), (False, ["card"]))
        self.assertFalse(card_list_input.route(press('BACK_SPACE'), Plan(ops=[], hits=[]), kit.UiState(), "card",
                                               None, ended.append))
        self.assertEqual(ended, ["card"], "no list open: typing goes on")

    def test_a_field_a_card_declares_from_its_editors_is_found(self):
        # Only the fields a card declares (editor_fields), while it takes their keys: never a scan of its objects.
        from angelo_agent import card_host_input
        from angelo_agent.bake_maps_card_pack import PackEditor
        editor = PackEditor()
        editor.name.editing = True
        undeclared = SimpleNamespace(pack=editor)
        self.assertFalse(card_host_input.editing(undeclared))
        declared = SimpleNamespace(pack=editor, editor_fields=lambda: (editor.name,))
        self.assertTrue(card_host_input.editing(declared))
        self.assertTrue(card_host_input.end_editing(declared))
        self.assertFalse(editor.name.editing)

    def test_return_closes_an_empty_list_and_tab_closes_the_list(self):
        self.assertEqual(ui_kit_select.list_key(plan_with(""), kit.UiState(), 'RET'), (("pick_open", None), None))
        acted = []
        taken = card_list_input.route(press('TAB'), plan_with("abc"), kit.UiState(), None,
                                      lambda a, v: acted.append((a, v)))
        self.assertEqual((taken, acted), (True, [("pick_open", None)]), "Tab closes; a second Tab moves the focus")

    def test_sibling_lists_keep_their_own_keys(self):
        self.assertNotEqual(ui_kit_select.list_id("pack_slot", "R"), ui_kit_select.list_id("pack_slot", "G"))
        self.assertEqual(ui_kit_select.list_id("pick"), "list:pick")
        ui = kit.UiState()
        ui_kit_select.list_key(plan_with("abc", opener=("slot", "R")), ui, 'DOWN_ARROW')
        self.assertEqual(set(k for k in ui.list_keys if k not in {"closed", "follow"}), {"list:pick:R"})

    def test_a_grant_option_keeps_its_key_arming(self):
        acted, refused = [], []
        taken = card_list_input.route(press('RET'), plan_with("ab", selected="a"), kit.UiState(), SimpleNamespace(),
                                      lambda a, v: acted.append((a, v)), None, lambda t: False, refused.append)
        self.assertEqual((taken, acted, refused), (True, [], [("pick", "a")]))

    def test_no_open_list_takes_nothing(self):
        plan = Plan(ops=[("kit", "select", (0, 0, 9, 9), {"action": "pick"})], hits=[])
        self.assertIsNone(ui_kit_select.list_key(plan, kit.UiState(), 'DOWN_ARROW'))
        self.assertFalse(card_list_input.route(press('DOWN_ARROW'), plan, kit.UiState(), None, None))
        own = plan_with("abc")
        own.ops[0][3]["kit_keys"] = False   # A card lighting its own row (the kit gallery's fields) keeps its keys.
        self.assertIsNone(ui_kit_select.list_key(own, kit.UiState(), 'DOWN_ARROW'))
        for kind in ('LEFT_ARROW', 'A', 'F'):
            self.assertNotIn(kind, ui_kit_select.LIST_KEYS)


class HostTests(unittest.TestCase):
    """The hosts are bpy-bound, so read as source: the list's keys first, before the card's typing and its own keys,
    over the view and its overlapping regions; the plan laid out again when the keys move."""

    def body(self, path, name):
        source = (ROOT / "scripts/addons_core/angelo_agent" / path).read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
        return ast.get_source_segment(source, node)

    def test_card_host(self):
        modal = self.body("card_host.py", "modal")
        self.assertEqual(modal.count("self._list_keys(event, state)"), 2, "the view and its overlapping regions")
        self.assertLess(modal.index("self._list_keys(event, state)"), modal.index("card_input.keeps_key("))
        last = modal.rindex("self._list_keys(event, state)")
        self.assertLess(last, modal.index("card_list_input.card_key(card, event"))
        self.assertLess(last, modal.index("card_input.key(event"))
        self.assertIn('getattr(ui, "list_keys", None)', self.body("card_host.py", "_draw"))
        self.assertIn("if card_list_input.moved(plan, ui, target, event):", modal)
        act_body = self.body("card_host.py", "_act")
        self.assertIn("action in card_list_input.DISMISSALS and kit.has_live_popover(", act_body)
        self.assertIn("kit.invalidate_popover(state.plan, state.ui, action=action, value=value", act_body)
        self.assertLess(modal.index("card_list_input.pressed(plan, ui, target"),
                        modal.index("card_input.lands(state, target"))
        self.assertIn("card_list_input.pressed(plan, ui)   # Released", modal)

    def test_card_host_draw_handles_ui_states_with_and_without_list_keys(self):
        import angelo_agent
        from test_native_light_card_closure import View, actual_functions, tk

        def run_draw(ui):
            layouts = []
            card = SimpleNamespace(version=lambda: 0, animated=False,
                                   layout=lambda *a: layouts.append(dict(getattr(ui, "list_keys", None) or {}))
                                   or SimpleNamespace(card=(0, 0, 0, 0)))
            state = SimpleNamespace(area=1, window=None, token=None, ui=ui, card=card, keyboard=False,
                                    plan=None, plan_key=None, axis=None)
            region = SimpleNamespace(type='WINDOW', width=800, height=600, as_pointer=lambda: 2, session_uid=2)
            area = SimpleNamespace(regions=[region], as_pointer=lambda: 1, session_uid=1)
            bpy = SimpleNamespace(context=SimpleNamespace(area=area, region=region, window=None,
                                       preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=1))))
            ns = actual_functions("card_host", {"_draw"}, {
                "_active": state, "_view": View(), "bpy": bpy,
                "font_watch": SimpleNamespace(checks={"reloads": 0}), "_language": lambda: ("en_US", False),
                "canvas_rtl": SimpleNamespace(begin=lambda *a: None, end=lambda: None,
                                              region_rect=lambda rect, width: rect),
                "card_draw": SimpleNamespace(draw=lambda view, plan: None),
                "gpu": SimpleNamespace(state=SimpleNamespace(blend_set=lambda value: None)),
                "card_input": SimpleNamespace(sync=lambda *a: None, measure=lambda *a: (0.0, None, (), 0.0, 800.0)),
                "card_tips": SimpleNamespace(draw=lambda *a: None),
                "card_host_area": SimpleNamespace(recheck=lambda *a: None),
                "library_overlay_ghost": SimpleNamespace(card_placed=lambda *a: None),
                "scissor_rect": SimpleNamespace(hosted=lambda function: function),
            })
            return ns["_draw"], layouts

        hero = SimpleNamespace(paint_beneath=lambda *a: None)
        with unittest.mock.patch.object(angelo_agent, "connect_hero", hero, create=True), \
                unittest.mock.patch.object(tk, "follow_theme", lambda: False):
            # Card state without list_keys: lays out once and reuses its cached plan.
            bare = SimpleNamespace(focus=None, hover=None, pressed=None, scroll={}, time=0)
            draw, layouts = run_draw(bare)
            draw()
            draw()
            self.assertEqual(len(layouts), 1)
            # Card state with list_keys: relayouts when list_keys changes, ignores "closed".
            ui = kit.UiState()
            draw, layouts = run_draw(ui)
            draw()
            draw()
            self.assertEqual(len(layouts), 1)
            ui.list_keys = {"list:pick": "b"}
            draw()
            draw()
            self.assertEqual(len(layouts), 2)
            ui.list_keys["list:pick"] = "c"
            draw()
            self.assertEqual(len(layouts), 3)
            ui.list_keys["closed"] = (object(), "list:pick")
            draw()
            self.assertEqual(len(layouts), 3, "closed alone never triggers a relayout")

    def test_list_helpers_accept_ui_state_without_list_keys_or_none(self):
        plan = plan_with("abc", selected="a")
        bare = SimpleNamespace(pressed=None)
        self.assertEqual(ui_kit_select.list_key(plan, bare, 'DOWN_ARROW'), (None, "b"))
        self.assertEqual(bare.list_keys["list:pick"], "b")
        bare_move = SimpleNamespace(pressed=None)
        self.assertTrue(card_list_input.moved(plan, bare_move, ("pick", "c")))
        self.assertEqual(bare_move.list_keys["list:pick"], "c")
        bare_act = SimpleNamespace(pressed=None)
        self.assertFalse(card_list_input.acted(plan, bare_act, "other", None, lambda a, v: None))
        self.assertIn("acted", bare_act.list_keys)
        bare_stale = SimpleNamespace(pressed=None)
        ui_kit_select.stale(plan, bare_stale)
        self.assertIn("closed", bare_stale.list_keys)
        # ui=None never raises AttributeError.
        self.assertIsNone(ui_kit_select.list_key(plan, None, 'DOWN_ARROW'))
        self.assertFalse(card_list_input.moved(plan, None, ("pick", "b")))
        self.assertFalse(card_list_input.acted(plan, None, "other", None, lambda a, v: None))
        ui_kit_select.stale(plan, None)

    def test_providers_sheet(self):
        sheet = self.body("providers_page_host.py", "_sheet_event")
        self.assertLess(sheet.index("card_list_input.popover_route("), sheet.index("providers_page_actions.sheet_key"))
        self.assertIn("if card_list_input.moved(plan, ui, target, event):", sheet)
        self.assertIn("card_list_input.pressed(plan, ui, target", sheet)
        self.assertEqual(sheet.count("card_list_input.pressed("), 2, "press and release")
        self.assertIn("card_list_input.DISMISSALS and kit.has_live_popover(plan, ui)", sheet)
        self.assertIn("kit.invalidate_popover(plan, ui, action=", sheet)
        page = self.body("providers_page_host.py", "modal")
        self.assertIn("_sheet_ui.pressed = None", page, "a sheet's press released outside the page is over")

    def test_popover_route_unifies_held_guard_grant_arming_edit_blur_and_press_clear(self):
        # Unified host routing: held select trigger guards list keys, open popover blurs editing and checks grant
        # arming on Return, and an unhandled non-modifier key clears a held pointer press (and pressed_select).
        ui = kit.UiState()
        b = kit.Builder(None, 1.0, 400, ui)
        b.select("pick_open", None, (("a", "Alpha"), ("b", "Beta")), "a", open=True, option_action="pick",
                 close_action="pick_close")
        plan = b.place(10, 300, False, (800, 600))
        acted, refused, blurred = [], [], []
        self.assertTrue(card_list_input.popover_route(
            press('RET'), plan, ui, "card", lambda a, v: acted.append((a, v)),
            end_editing=blurred.append, lands=lambda t: False, refused=refused.append))
        self.assertEqual((acted, refused, blurred), ([], [("pick", "a")], ["card"]))
        # Held press on trigger waits on list keys before release.
        closed_ui = kit.UiState(pressed=("pick_open", None))
        b_closed = kit.Builder(None, 1.0, 400, closed_ui)
        b_closed.select("pick_open", None, (("a", "Alpha"),), "a", open=False, option_action="pick",
                        close_action="pick_close")
        closed_plan = b_closed.place(10, 300, False, (800, 600))
        self.assertTrue(card_list_input.popover_route(press('RET'), closed_plan, closed_ui, None, None))
        # Non-modifier key continuing to the card ends a held press on another control.
        closed_ui.pressed, closed_ui.pressed_select = ("other", None), "sel"
        self.assertFalse(card_list_input.popover_route(press('RIGHT_ARROW'), closed_plan, closed_ui, None, None))
        self.assertEqual((closed_ui.pressed, closed_ui.pressed_select), (None, None))

    def test_opening_and_acted_refuse_non_weakref_callables_planted_in_list_keys(self):
        import gc
        import weakref

        plan = Plan(ops=[], hits=[])
        invoked = []

        class EvilRef(weakref.ref):
            def __call__(self):
                invoked.append("subclass")
                return plan

        class EvilMapping:
            def get(self, *_args):
                invoked.append("mapping_get")
                return weakref.ref(plan)

        # Plain callable planted in list_keys["opening"]: never invoked, returns False, evicted.
        ui = kit.UiState(list_keys={"opening": lambda: invoked.append("plain") or plan})
        self.assertFalse(card_list_input.opening(plan, ui))
        self.assertEqual(invoked, [])
        self.assertNotIn("opening", ui.list_keys)

        # weakref.ref subclass overriding __call__: never invoked, returns False, evicted.
        ui.list_keys["opening"] = EvilRef(plan)
        self.assertFalse(card_list_input.opening(plan, ui))
        self.assertEqual(invoked, [])
        self.assertNotIn("opening", ui.list_keys)

        # Non-dict mapping planted as ui.list_keys: .get never invoked, returns False.
        ui_map = kit.UiState(list_keys=EvilMapping())
        self.assertFalse(card_list_input.opening(plan, ui_map))
        self.assertEqual(invoked, [])

        # Dead weakref never falsely matches plan=None.
        ephemeral = Plan(ops=[], hits=[])
        ui.list_keys["opening"] = weakref.ref(ephemeral)
        del ephemeral
        gc.collect()
        self.assertFalse(card_list_input.opening(None, ui))
        self.assertNotIn("opening", ui.list_keys)

        # Genuine exact weakref.ref(plan) still matches its plan and evicts on a fresh plan.
        ui.list_keys["opening"] = weakref.ref(plan)
        self.assertTrue(card_list_input.opening(plan, ui))
        self.assertFalse(card_list_input.opening(Plan(ops=[], hits=[]), ui))
        self.assertNotIn("opening", ui.list_keys)

        # Non-weakref callable or weakref subclass planted in list_keys["acted"] is never invoked.
        for bad in (lambda: invoked.append("acted_plain") or plan, EvilRef(plan)):
            ui.list_keys["acted"] = (bad, set())
            self.assertFalse(card_list_input.acted(plan, ui, "other", None, lambda a, v: None))
            self.assertEqual(invoked, [])
            self.assertIs(type(ui.list_keys["acted"][0]), weakref.ref)
            self.assertIs(ui.list_keys["acted"][0](), plan)


if __name__ == "__main__":
    unittest.main()
