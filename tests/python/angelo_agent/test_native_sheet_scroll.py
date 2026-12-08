# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A sheet taller than its view scrolls wherever it shows (``card_kit.turn``, ``card_kit_fit.auto_scroll``), on
stand-ins. 2.2.0: the AI Providers page's Add connection sheet, with Advanced open on an API-key form, ran below the
Preferences window's bottom and took no wheel (its host never routed one), Model ID out of reach.

Covered: the sheet at 1x in a short region and at 2x keeps the interface scale, stays inside the region, keeps its
heading and its Cancel / Connect row in view and draws a scroll bar; the wheel (and a trackpad pan) scrolls it, clamped
at both ends, and brings the controls below the fold into view, each hit where it is drawn; Tab to a field below the
fold scrolls it into view, and Tab walks every stop by place, Connect last; any other event scrolls nothing. Source
level: every host that hit-tests a kit plan routes the wheel through ``card_kit.turn`` (the locked host, which takes
only Stop, excepted)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.modules.setdefault("bpy", SimpleNamespace(context=None, ops=None, app=None,
                                              types=SimpleNamespace(Operator=object)))
from angelo_agent import card_kit as kit, providers_sheet, saved_keys_ui, ui_kit_field as field  # noqa: E402
from angelo_agent import ui_tokens as tk  # noqa: E402
from test_native_notice_cards import FakeView  # noqa: E402

SOURCES = ROOT / "scripts/addons_core/angelo_agent"
PROVIDERS = [("ANTHROPIC", "Anthropic"), ("OPENAI", "OpenAI"), ("GOOGLE", "Google")]


def sheet(**values):
    """The Add connection sheet on an API-key form with Advanced open and an error notice: its tallest state."""
    card = object.__new__(providers_sheet.ConnectionSheet)
    card.__dict__.update(connection_id="", editing=False, group="CODING", provider="ANTHROPIC", method="API_KEY",
                         name=field.FieldState(), key=field.FieldState(secret=True), model=field.FieldState(),
                         remember=True, reuse_chosen=True, reuse=False, advanced=True, select_open=False,
                         highlight=None, status=("error", "The key didn't work", "Paste a new key and connect again."),
                         _version=0, _providers=lambda: PROVIDERS, _methods=lambda: ["SUBSCRIPTION", "API_KEY"],
                         _default_reuse=lambda: None, _key_url=lambda: "https://example.invalid/keys",
                         _subscription_note=lambda: "")
    card.__dict__.update(values)
    return card


def plan_of(card, region, scale, ui):
    with mock.patch.object(saved_keys_ui, "available", lambda: True):
        return card._plan(FakeView(), region[0], region[1], scale, ui)


def hit(plan, action, value=None):
    """The last control ``(action, value)`` (Cancel: the action row's, not the heading's x)."""
    return next((rect for rect, name, found in reversed(plan.hits) if name == action and found == value), None)


def wheel(kind, up=0):
    """A wheel event, or a trackpad pan moving the view ``up`` pixels (as view2d reads it: previous y minus y)."""
    return SimpleNamespace(type=kind, value='PRESS', mouse_prev_y=up, mouse_y=0, shift=False, ctrl=False, alt=False,
                           oskey=False)


def inside(rect, outer):
    return (rect[0] >= outer[0] - 1e-6 and rect[1] >= outer[1] - 1e-6 and rect[0] + rect[2] <= outer[0] + outer[2] + 1e-6
            and rect[1] + rect[3] <= outer[1] + outer[3] + 1e-6)


CASES = (((900, 500), 1.0), ((1400, 700), 2.0))


class SheetScrollTests(unittest.TestCase):
    def window(self, plan):
        return plan.scroll["card"]["rect"]

    def test_a_tall_sheet_scrolls_inside_its_region_at_the_interface_scale(self):
        for region, scale in CASES:
            with self.subTest(region=region, scale=scale):
                plan = plan_of(sheet(), region, scale, kit.UiState())
                self.assertEqual(plan.scale, scale)
                self.assertIn("card", plan.scroll)
                self.assertGreater(plan.full_height, plan.card[3])
                self.assertTrue(inside(plan.card, (0, 0) + region), plan.card)
                for action in ("submit", "cancel"):   # The action row stays in view, below the window.
                    self.assertTrue(inside(hit(plan, action), plan.card), action)
                    self.assertLessEqual(hit(plan, action)[1] + hit(plan, action)[3], self.window(plan)[1] + 1e-6)
                self.assertIsNone(hit(plan, "field", "model"), "Model ID is below the fold before scrolling")
                self.assertTrue(any(op[0] == "shape" and op[2] == tk.SCROLL_THUMB for op in plan.ops), "no scroll bar")

    def test_the_wheel_scrolls_to_every_control_and_clamps(self):
        for region, scale in CASES:
            with self.subTest(region=region, scale=scale):
                card, ui = sheet(), kit.UiState()
                plan = plan_of(card, region, scale, ui)
                window = self.window(plan)
                x, y = window[0] + window[2] / 2, window[1] + window[3] / 2
                self.assertFalse(kit.turn(plan, ui, wheel('WHEELUPMOUSE'), x, y), "scrolled above the top")
                self.assertFalse(kit.turn(plan, ui, wheel('MOUSEMOVE'), x, y))
                self.assertFalse(kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), plan.card[0] - 5, y), "outside the sheet")
                turns = 0
                while kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), x, y):
                    turns += 1
                    self.assertLess(turns, 200)
                    plan = plan_of(card, region, scale, ui)
                box = plan.scroll["card"]
                self.assertGreater(turns, 0)
                self.assertAlmostEqual(ui.scroll["card"], box["content"] - box["visible"])   # Clamped at the end.
                model = hit(plan, "field", "model")
                self.assertIsNotNone(model, "Model ID never came into view")
                self.assertTrue(inside(model, self.window(plan)), (model, self.window(plan)))
                pan = wheel('TRACKPADPAN', 40)   # A pan the other way brings the top back.
                self.assertTrue(kit.turn(plan, ui, pan, x, y))

    def test_in_a_very_short_window_the_wheel_reaches_connect_at_the_end(self):
        """Too short for the heading, the action row and a row's window: everything below the padding scrolls, Cancel
        and Connect at its end (``auto_scroll``'s fallback), reachable only by the wheel or Tab."""
        card, ui = sheet(), kit.UiState()
        region = next(((900, h) for h in range(240, 60, -10)   # The tallest window where the fallback applies.
                       if hit(plan_of(card, (900, h), 1.0, kit.UiState()), "submit") is None), None)
        self.assertIsNotNone(region, "no window short enough for the fallback")
        plan = plan_of(card, region, 1.0, ui)
        window = self.window(plan)
        x, y = window[0] + window[2] / 2, window[1] + window[3] / 2
        for _ in range(200):
            if not kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), x, y):
                break
            plan = plan_of(card, region, 1.0, ui)
        self.assertTrue(inside(hit(plan, "submit"), self.window(plan)), "the wheel never reached Connect")

    def test_every_hit_is_where_it_is_drawn_after_scrolling(self):
        card, ui = sheet(), kit.UiState(scroll={"card": 120.0})
        plan = plan_of(card, (900, 500), 1.0, ui)
        buttons = {(op[1][0], op[1][1]) for op in plan.ops if op[0] in {"button", "kit"}}
        window = self.window(plan)
        for rect, action, value in plan.hits:
            if action in {"submit", "cancel"} or rect[1] >= window[1] + window[3] - 1e-6:
                continue   # The footer, and the heading's x above the window.
            self.assertTrue(inside(rect, window), (action, value, rect, window))
        self.assertTrue(buttons)

    def test_tab_to_a_field_below_the_fold_scrolls_it_into_view(self):
        for region, scale in CASES:
            with self.subTest(region=region, scale=scale):
                card, ui = sheet(), kit.UiState()
                plan = plan_of(card, region, scale, ui)
                self.assertIn(("field", "model"), plan.focus_order)
                ui.focus = ("field", "model")
                plan = plan_of(card, region, scale, ui)
                self.assertGreater(ui.scroll.get("card", 0.0), 0.0)
                self.assertTrue(inside(hit(plan, "field", "model"), self.window(plan)))
                ui.focus = ("submit", None)   # Then the primary action: in view, wherever the window is.
                plan = plan_of(card, region, scale, ui)
                self.assertTrue(inside(hit(plan, "submit"), plan.card))

    def test_tab_walks_every_stop_and_reaches_the_primary(self):
        """Every host steps Tab by place (``card_kit.tab_step``): the heading's x and the Cancel button share
        ``cancel``, and stepping by identity sent Tab from Cancel back to the top, so Connect after it was never
        reached. The sheet's own order is kept (x first, Connect last)."""
        plan = plan_of(sheet(), (900, 500), 1.0, kit.UiState())
        order, ui, seen = plan.focus_order, kit.UiState(), []
        self.assertEqual(order.count(("cancel", None)), 2)
        for _ in order:
            kit.tab_step(plan, ui)
            seen.append(ui.focus)
        self.assertEqual(seen, list(order))
        self.assertEqual(seen[-1], ("submit", None))
        kit.tab_step(plan, ui)
        self.assertEqual((ui.focus, ui.focus_at), (order[0], 0))   # Round to the start.
        kit.tab_step(plan, ui, back=True)
        self.assertEqual(ui.focus, ("submit", None))   # And Shift+Tab back.

    def rings(self, plan):
        """The drawn controls whose focus ring shows: (op kind, rect)."""
        flags = {"button": 4, "closebtn": 2, "checkbox": 3, "disclosure": 4}
        return [(op[0], op[1]) for op in plan.ops if op[0] in flags and op[flags[op[0]]][2]]

    def test_each_copy_of_a_control_is_its_own_stop_with_its_own_ring(self):
        card, ui = sheet(), kit.UiState()
        plan = plan_of(card, (900, 900), 1.0, ui)
        x_rect, cancel_rect = [rect for rect, action, _v in plan.hits if action == "cancel"]
        kit.tab_step(plan, ui)   # The heading's x.
        plan = plan_of(card, (900, 900), 1.0, ui)
        self.assertEqual(self.rings(plan), [("closebtn", x_rect)])
        kit.tab_step(plan, ui, back=True)
        kit.tab_step(plan, ui, back=True)   # Back past Connect: the action row's Cancel.
        plan = plan_of(card, (900, 900), 1.0, ui)
        self.assertEqual((ui.focus, ui.focus_k), (("cancel", None), 1))
        self.assertEqual(self.rings(plan), [("button", cancel_rect)])
        plan = plan_of(card, (900, 900), 1.0, ui)   # Laid out again: the same copy keeps focus.
        self.assertEqual((ui.focus, ui.focus_k), (("cancel", None), 1))

    def test_shift_tab_walks_the_same_stops_backwards(self):
        plan = plan_of(sheet(), (900, 900), 1.0, kit.UiState())
        forward, back, ui = [], [], kit.UiState()
        for _ in plan.focus_order:
            kit.tab_step(plan, ui)
            forward.append((ui.focus, ui.focus_k))
        ui = kit.UiState()
        for _ in plan.focus_order:
            kit.tab_step(plan, ui, back=True)
            back.append((ui.focus, ui.focus_k))
        self.assertEqual(back, forward[::-1])

    def test_focus_survives_a_section_opening_and_folding(self):
        """Opening Advanced while it is focused keeps focus on Advanced at its new place, and Tab goes on to Model ID;
        folding it while Model ID is focused moves focus to the stop that followed Model ID, never to whatever
        control took Model ID's old index."""
        card, ui = sheet(advanced=False), kit.UiState()
        plan = plan_of(card, (900, 900), 1.0, ui)
        while ui.focus != ("advanced", None):
            kit.tab_step(plan, ui)
        card.advanced = True
        plan = plan_of(card, (900, 900), 1.0, ui)
        self.assertEqual(ui.focus, ("advanced", None))
        self.assertEqual(plan.focus_order[ui.focus_at], ("advanced", None))
        kit.tab_step(plan, ui)
        self.assertEqual(ui.focus, ("field", "model"))
        plan = plan_of(card, (900, 900), 1.0, ui)
        following = plan.focus_order[ui.focus_at + 1]
        card.advanced = False
        plan = plan_of(card, (900, 900), 1.0, ui)
        self.assertEqual(ui.focus, following)
        self.assertEqual(plan.focus_order[ui.focus_at], following)

    def test_a_stale_copy_falls_back_to_the_nearest_copy(self):
        from angelo_agent import card_kit_focus as by_place
        x, cancel = ("cancel", None), ("cancel", None)
        order = [x, ("a", None), ("b", None), cancel, ("submit", None)]
        ui = kit.UiState(focus=cancel)
        ui.focus_k, ui.focus_at = 4, 4   # A copy that no longer exists, last seen near the end.
        by_place.settle(order, ui)
        self.assertEqual((ui.focus_at, ui.focus_k), (3, 1))   # The footer copy, not the heading's x.

    def test_a_covered_copy_drops_only_its_own_stop(self):
        from angelo_agent import card_kit_focus as by_place
        cancel = ("cancel", None)
        order = [cancel, ("a", None), cancel]
        rects = {(cancel, 0): (0, 100, 10, 10), (("a", None), 0): (0, 50, 10, 10), (cancel, 1): (0, 0, 10, 10)}
        self.assertEqual(by_place.uncovered(order, rects, [(-1, -1, 20, 20)], set()), ([cancel, ("a", None)], [0, 0]))
        self.assertEqual(by_place.uncovered(order, rects, [], set()), (order, [0, 0, 1]))
        # Its first copy covered: Tab onto the second numbers it as the second copy (its ring is not the covered one).
        plan = SimpleNamespace(focus_order=[("a", None), cancel], focus_copies=[0, 1])
        ui = kit.UiState()
        kit.tab_step(plan, ui)
        kit.tab_step(plan, ui)
        self.assertEqual((ui.focus, ui.focus_k, ui.focus_at), (cancel, 1, 1))

    def test_a_tab_stop_is_never_inserted_out_of_build_order(self):
        from angelo_agent import card_kit_focus as by_place
        hits = by_place.Tagged(by_place.hit_key)
        hits.append((0, 0, 1, 1, "cancel", None))
        with self.assertRaises(ValueError):
            hits.insert(0, (0, 0, 1, 1, "cancel", None))
        items = by_place.Tagged(by_place.item_key)
        items.insert(0, ("text", "A heading", 0, 0, 12, 18, None, False))   # No stop: fine.

    def test_every_host_of_kit_plans_routes_the_wheel_through_one_helper(self):
        """The class, not one sheet: a host that hit-tests a kit plan takes the wheel with ``kit.turn`` (the AI Providers
        page's sheets took none). The locked host passes every event but Stop's press (card_host_locked)."""
        hosts = {path.name for path in SOURCES.glob("*.py")
                 if re.search(r"\bkit\.hit_test\(", path.read_text(encoding="utf-8")) and path.name != "card_kit.py"}
        self.assertIn("providers_page_host.py", hosts)
        for name in sorted(hosts - {"card_host_locked.py"}):
            with self.subTest(host=name):
                self.assertIn("kit.turn(", (SOURCES / name).read_text(encoding="utf-8"))
        for path in SOURCES.glob("*.py"):   # Nothing else writes a scroll box's offset from a wheel.
            if path.name != "card_kit.py":
                self.assertNotIn("clamp_scroll(", path.read_text(encoding="utf-8"), path.name)


def key_event(kind, text="", *, ctrl=False, oskey=False, shift=False, value='PRESS', is_repeat=False):
    return SimpleNamespace(type=kind, value=value, unicode=text, ctrl=ctrl, oskey=oskey, shift=shift, alt=False,
                           is_repeat=is_repeat, mouse_x=200, mouse_y=200, mouse_prev_x=200, mouse_prev_y=200)


class OpenDropdownFocusTests(unittest.TestCase):
    """While a sheet's or card's own dropdown is open, keyboard input belongs to the dropdown — never editing a
    focused/covered text field — and closing the dropdown restores sheet focus cleanly."""

    def test_open_dropdown_blocks_field_editing_and_navigates_or_closes(self):
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            providers_page_actions = card_gallery._blender(stack, "providers_page_actions")
            card = sheet()
            host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None, after=lambda *a: None)
            card.name.text, card.name.editing = "Work", True
            card.key.text = "sk-secret"
            card.model.text = "claude-sonnet"

            # Opening the dropdown via act blurs active text fields.
            card.act("provider_open", None, host)
            self.assertTrue(card.select_open)
            self.assertFalse(card.name.editing)

            # Even if a field is forced back into editing while select_open is True, direct key_event MUST NOT edit it.
            card.name.editing = True
            with mock.patch.object(providers_sheet.bpy, "context",
                                   SimpleNamespace(window_manager=SimpleNamespace(clipboard="PASTED")), create=True):
                for ev in (key_event('A', "a"), key_event('ONE', "1"), key_event('BACK_SPACE'), key_event('DEL'),
                           key_event('LEFT_ARROW'), key_event('RIGHT_ARROW'), key_event('V', "v", ctrl=True),
                           key_event('V', "v", oskey=True)):
                    self.assertTrue(card.key_event(ev, host), ev.type)
            self.assertEqual((card.name.text, card.key.text, card.model.text), ("Work", "sk-secret", "claude-sonnet"))

            # Host path via kit.popover_key + providers_page_actions.sheet_focus:
            ui = kit.UiState(focus=("provider_open", None))
            plan = plan_of(card, (900, 700), 1.0, ui)
            self.assertIsNotNone(plan.open_select)
            # sheet_focus reports the open dropdown's choice, never the covered field.
            self.assertEqual(providers_page_actions.sheet_focus(card, kit.UiState(), plan), ("provider", "ANTHROPIC"))

            # Typing/Backspace/Delete/paste via popover_key is consumed and never touches any field or submits.
            acted = []
            act = lambda a, v: (acted.append((a, v)), card.act(a, v, host))
            for ev in (key_event('X', "x"), key_event('BACK_SPACE'), key_event('DEL'), key_event('V', "v", ctrl=True)):
                self.assertTrue(kit.popover_key(plan, ui, ev, act), ev.type)
            self.assertEqual(acted, [])
            self.assertEqual(card.name.text, "Work")

            # Arrow / PageDown / End / Home navigation updates highlight; Return picks and does NOT submit the sheet.
            self.assertTrue(kit.popover_key(plan, ui, key_event('DOWN_ARROW'), act))
            plan = plan_of(card, (900, 700), 1.0, ui)
            self.assertEqual(plan.open_select["highlighted"], "OPENAI")
            self.assertTrue(kit.popover_key(plan, ui, key_event('END'), act))
            plan = plan_of(card, (900, 700), 1.0, ui)
            self.assertEqual(plan.open_select["highlighted"], "GOOGLE")
            self.assertTrue(kit.popover_key(plan, ui, key_event('HOME'), act))
            plan = plan_of(card, (900, 700), 1.0, ui)
            self.assertEqual(plan.open_select["highlighted"], "ANTHROPIC")
            self.assertTrue(kit.popover_key(plan, ui, key_event('PAGE_DOWN'), act))
            plan = plan_of(card, (900, 700), 1.0, ui)
            self.assertEqual(plan.open_select["highlighted"], "GOOGLE")
            self.assertTrue(kit.popover_key(plan, ui, key_event('RET'), act))
            self.assertFalse(card.select_open)
            self.assertEqual(card.provider, "GOOGLE")
            self.assertEqual(acted, [("provider", "GOOGLE")])

            # Escape and Tab close the dropdown and restore sheet keyboard focus cleanly.
            for closer in ('ESC', 'TAB'):
                with self.subTest(closer=closer):
                    card.act("provider_open", None, host)
                    ui = kit.UiState(focus=("provider_open", None))
                    plan = plan_of(card, (900, 700), 1.0, ui)
                    self.assertTrue(kit.popover_key(plan, ui, key_event(closer), lambda a, v: card.act(a, v, host)))
                    self.assertFalse(card.select_open)
                    self.assertEqual(ui.focus, ("provider_open", None))
                    closed_plan = plan_of(card, (900, 700), 1.0, ui)
                    self.assertIsNone(closed_plan.open_select)
                    self.assertIn(("field", "name"), closed_plan.focus_order)
                    # After close, normal field typing works again.
                    card.act("field", "name", host)
                    self.assertTrue(card.key_event(key_event('TWO', "2"), host))
                    self.assertTrue(card.name.text.endswith("2"))
                    card.name.text = "Work"

    def test_providers_page_host_sheet_event_routes_keys_to_open_dropdown_not_covered_field(self):
        """End-to-end through providers_page_host._sheet_event: typing/Backspace/Delete/Return/arrows/Esc/Tab
        and click-away while the sheet's dropdown is open never edit a covered focused field or submit the sheet."""
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            card = sheet()
            card.name.text, card.name.editing = "Work", True
            card.select_open = True
            ui = kit.UiState(focus=("provider_open", None))
            submitted = []
            card.submit = lambda: submitted.append(True)
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=900, height=700, as_pointer=lambda: 1, session_uid=1)
            area = SimpleNamespace(tag_redraw=lambda: None, regions=[region])
            window = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)

            def send(ev, x=10, y=10):
                plan = plan_of(card, (900, 700), 1.0, ui)
                with mock.patch.object(host_mod, "_sheet", card), \
                        mock.patch.object(host_mod, "_sheet_plan", plan), \
                        mock.patch.object(host_mod, "_sheet_ui", ui), \
                        mock.patch.object(host_mod, "_sheet_keyboard", True), \
                        mock.patch.object(host_mod.grant_guard, "ticketed",
                                          lambda _p, _a, _v, fn, *args: fn(*args)), \
                        mock.patch.object(host_mod.preferences_ui, "redraw", lambda: None):
                    return op._sheet_event(ev, window, area, x, y)

            # Typing, Backspace, Delete while dropdown is open never mutate focused field or submit.
            for ev in (key_event('A', "a"), key_event('BACK_SPACE'), key_event('DEL')):
                self.assertEqual(send(ev), {'RUNNING_MODAL'})
            self.assertEqual(card.name.text, "Work")
            self.assertEqual(submitted, [])
            # Down arrow + Return picks OpenAI and closes the dropdown without submitting.
            self.assertEqual(send(key_event('DOWN_ARROW')), {'RUNNING_MODAL'})
            self.assertEqual(send(key_event('RET')), {'RUNNING_MODAL'})
            self.assertFalse(card.select_open)
            self.assertEqual(card.provider, "OPENAI")
            self.assertEqual(submitted, [])
            # Reopen and click outside the popover (in empty card margin): closes the dropdown cleanly.
            card.select_open = True
            self.assertEqual(send(key_event('LEFTMOUSE', value='PRESS'), x=2, y=2), {'RUNNING_MODAL'})
            self.assertFalse(card.select_open)

    def test_holding_return_after_provider_choice_does_not_submit_or_wipe_key_across_redraw(self):
        """MUST-2: holding Return to confirm a provider closes the picker on the first press; repeats and key-up from
        that gesture after redraw MUST be consumed so default Connect never runs and never wipes an entered API key."""
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            card = sheet()
            card.key.text = "sk-live-secret-123"
            card.key.editing = False
            card.select_open = True
            ui = kit.UiState()   # Nothing keyboard-focused (pointer opened Provider picker -> default Connect active).
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=900, height=700, as_pointer=lambda: 1, session_uid=1)
            area = SimpleNamespace(tag_redraw=lambda: None, regions=[region])
            window = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)
            submitted = []
            real_submit = card.submit

            def spy_submit(h):
                submitted.append(card.key.text)
                card.wipe()
            card.submit = spy_submit

            def send_after_redraw(ev):
                # Rebuilds plan every event (simulating Blender redrawing between initial press and key repeats).
                plan = plan_of(card, (900, 700), 1.0, ui)
                with mock.patch.object(host_mod, "_sheet", card), \
                        mock.patch.object(host_mod, "_sheet_plan", plan), \
                        mock.patch.object(host_mod, "_sheet_ui", ui), \
                        mock.patch.object(host_mod, "_sheet_keyboard", False), \
                        mock.patch.object(host_mod.grant_guard, "ticketed",
                                          lambda _p, _a, _v, fn, *args: fn(*args)), \
                        mock.patch.object(host_mod.preferences_ui, "redraw", lambda: None):
                    return op._sheet_event(ev, window, area, 10, 10)

            # 1. Initial Return press confirms provider and closes picker.
            self.assertEqual(send_after_redraw(key_event('RET')), {'RUNNING_MODAL'})
            self.assertFalse(card.select_open)
            self.assertEqual(card.key.text, "sk-live-secret-123")
            self.assertEqual(submitted, [])
            # 2. Key repeats across redraws while Return stays held: consumed, never submits, key intact!
            for _ in range(3):
                self.assertEqual(send_after_redraw(key_event('RET', is_repeat=True)), {'RUNNING_MODAL'})
            self.assertEqual(submitted, [], "held Return repeat must not trigger default Connect")
            self.assertEqual(card.key.text, "sk-live-secret-123", "entered API key must not be wiped")
            # 3. Key release ends the swallowed gesture cleanly.
            self.assertEqual(send_after_redraw(key_event('RET', value='RELEASE')), {'RUNNING_MODAL'})
            self.assertIsNone(ui.popover_swallow)
            # 4. A fresh Return press now reaches default Connect normally.
            self.assertEqual(send_after_redraw(key_event('RET')), {'RUNNING_MODAL'})
            self.assertEqual(submitted, ["sk-live-secret-123"])
            del real_submit

    def test_held_out_cards_with_fields_and_dropdowns_never_edit_fields_while_dropdown_open(self):
        """SHOULD-2 & MUST-6: class check using each card's ACTUAL fields/state (Sky place/date/time, AI Render style,
        Bake Maps real PackEditor pack.name, Decal item), asserting input changes state when closed, NEVER while an
        open dropdown is shown, and passes viewport keys through after leaving compose phase or folding."""
        import contextlib
        import card_gallery
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None, after=lambda *a: None)
        with contextlib.ExitStack() as stack:
            sky_card = card_gallery._blender(stack, "sky_card")
            ai_render_card = card_gallery._blender(stack, "ai_render_card")
            bake_maps_card = card_gallery._blender(stack, "bake_maps_card")
            bake_maps_card_pack = card_gallery._blender(stack, "bake_maps_card_pack")
            decal_card = card_gallery._blender(stack, "decal_card")

            # SkyCard: actual place / date / time fields + moment_open / until_open / open_choice dropdowns.
            sky = object.__new__(sky_card.SkyCard)
            sky.__dict__.update(
                phase="compose", fold=SimpleNamespace(folded=False), live=SimpleNamespace(changed=lambda: None),
                place=field.FieldState(text="Tokyo", editing=True), date=field.FieldState(text="2026-06-21"),
                time=field.FieldState(text="12:00"), moment_open=False, until_open=False, open_choice=None, _version=0)
            self.assertTrue(sky.key_event(key_event('ONE', "1"), host))
            self.assertEqual(sky.place.text, "Tokyo1", "control: real place field edits normally when dropdown closed")
            sky.moment_open = True
            for ev in (key_event('NINE', "9"), key_event('BACK_SPACE'), key_event('DEL'), key_event('RET')):
                self.assertTrue(sky.key_event(ev, host))
            self.assertEqual(sky.place.text, "Tokyo1", "open dropdown must block edits to real place field")
            self.assertTrue(sky.key_event(key_event('ESC'), host))
            self.assertFalse(sky.moment_open)
            # Leaving compose phase does not swallow viewport keys even if a flag was left set.
            sky.moment_open, sky.phase = True, "done"
            self.assertFalse(sky.key_event(key_event('G', "g"), host))

            # AiRenderCard: actual style field + select_open dropdown.
            render = object.__new__(ai_render_card.AiRenderCard)
            render.__dict__.update(phase="compose", style=field.FieldState(text="studio", editing=True),
                                   select_open=False, _version=0)
            self.assertTrue(render.key_event(key_event('ONE', "1"), host))
            self.assertEqual(render.style.text, "studio1", "control: real style field edits normally when closed")
            render.select_open = True
            for ev in (key_event('Z', "z"), key_event('BACK_SPACE'), key_event('RET')):
                self.assertTrue(render.key_event(ev, host))
            self.assertEqual(render.style.text, "studio1", "open dropdown must block edits to real style field")
            self.assertTrue(render.key_event(key_event('TAB'), host))
            self.assertFalse(render.select_open)

            # BakeMapsCard: actual PackEditor (pack.name FieldState) + SHOULD-2 Packing open with pack.open unset
            # + MUST-6 phase leave closes pickers!
            pack = bake_maps_card_pack.PackEditor()
            pack.expanded = True
            pack.name.text, pack.name.editing = "Hero", True
            light = SimpleNamespace(expanded=False, open=False, node=None)
            bake = object.__new__(bake_maps_card.BakeMapsCard)
            bake.__dict__.update(phase="compose", fold=SimpleNamespace(folded=False), objects=("obj-1",),
                                 packing="STANDARD", select_open=False, pack=pack, light=light, _version=0)
            self.assertTrue(bake.key_event(key_event('ONE', "1"), host))
            self.assertEqual(pack.name.text, "Hero1", "control: real pack.name edits normally when dropdown closed")
            # SHOULD-1: assert text, caret, and editing state after EACH key while Packing is open (pack.open unset).
            self.assertIsNone(pack.open)
            bake.select_open = True
            for ev in (key_event('X', "x"), key_event('BACK_SPACE'), key_event('RET')):
                self.assertTrue(bake.key_event(ev, host))
                self.assertEqual((pack.name.text, pack.name.caret(), pack.name.editing), ("Hero1", 5, True),
                                 f"open Packing picker must block {ev.type} from mutating pack.name")
            self.assertTrue(bake.key_event(key_event('ESC'), host))
            self.assertFalse(bake.select_open)
            self.assertEqual((pack.name.text, pack.name.caret(), pack.name.editing), ("Hero1", 5, True))
            # Reset pack.name independently before testing the custom pack slot picker.
            pack.name.text, pack.name.cursor, pack.name.editing = "Hero1", None, True
            pack.open = 1
            for ev in (key_event('X', "x"), key_event('BACK_SPACE'), key_event('RET')):
                self.assertTrue(bake.key_event(ev, host))
                self.assertEqual((pack.name.text, pack.name.caret(), pack.name.editing), ("Hero1", 5, True),
                                 f"open pack slot picker must block {ev.type} from mutating pack.name")
            self.assertTrue(bake.key_event(key_event('ESC'), host))
            self.assertIsNone(pack.open)
            self.assertEqual((pack.name.text, pack.name.caret(), pack.name.editing), ("Hero1", 5, True))
            # MUST-6: starting a bake leaves compose phase -> _bake closes pickers and passes viewport keys through!
            bake.select_open = True
            pack.open = 2
            self.assertTrue(bake.key_event(key_event('G', "g"), host), "shown Packing picker owns keys in compose")
            import angelo_agent
            from angelo_agent import job_host, job_ui
            ui_mod = SimpleNamespace(get_controller=lambda: SimpleNamespace(state={"id": "c1"}))
            bake.__dict__.update(blocks=lambda _o: {"obj-1": SimpleNamespace(name="Cube")},
                                 request=lambda: {"size": 1024}, error="", refused=False, job=None, record=None)
            host_bake = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None, after=lambda *a: None,
                                        window=lambda: SimpleNamespace())
            with mock.patch.dict(sys.modules, {"angelo_agent.ui": ui_mod}), \
                    mock.patch.object(angelo_agent, "ui", ui_mod, create=True), \
                    mock.patch.object(bake_maps_card.target_options, "fields", lambda *_a: {}), \
                    mock.patch.object(job_host, "_admit", lambda *_a, **_k: ({"req": 1}, SimpleNamespace())), \
                    mock.patch.object(job_ui, "manager",
                                      lambda: SimpleNamespace(submit=lambda *_a: {"id": "job-1", "status": "running"})), \
                    mock.patch.object(job_ui, "redraw", lambda: None):
                bake._bake(host_bake, None)
            self.assertEqual(bake.phase, "running")
            self.assertFalse(bake.select_open, "_bake must close open Packing picker when leaving compose")
            self.assertIsNone(pack.open, "_bake must close open custom pack picker when leaving compose")
            self.assertFalse(pack.name.editing)
            self.assertFalse(bake.key_event(key_event('G', "g"), host), "running phase must pass viewport keys")
            bake.select_open = True   # Even if a flag stayed set while not in compose, key_event passes through.
            self.assertFalse(bake.key_event(key_event('G', "g"), host))
            bake.phase, bake.fold = "compose", SimpleNamespace(folded=True)
            self.assertFalse(bake.key_event(key_event('G', "g"), host), "folded card must pass viewport keys")
            # Collapsing Custom Packed Map while pack.open was set passes keys through (picker not shown).
            bake.fold, bake.select_open, pack.expanded, pack.open = SimpleNamespace(folded=False), False, False, 1
            pack.name.editing = False
            self.assertFalse(bake.key_event(key_event('G', "g"), host))

            # DecalCard: actual item choice + items() list + select_open mask dropdown.
            decal = object.__new__(decal_card.DecalCard)
            items = [SimpleNamespace(id="decal_a"), SimpleNamespace(id="decal_b")]
            decal.__dict__.update(phase="pick", fold=SimpleNamespace(folded=False), item="decal_a",
                                  select_open=False, _version=0, items=lambda: items)
            self.assertTrue(decal.key_event(key_event('RIGHT_ARROW'), host))
            self.assertEqual(decal.item, "decal_b", "control: arrow moves real item when dropdown closed")
            decal.select_open = True
            for ev in (key_event('LEFT_ARROW'), key_event('RIGHT_ARROW'), key_event('UP_ARROW'), key_event('DOWN_ARROW')):
                self.assertTrue(decal.key_event(ev, host))
            self.assertEqual(decal.item, "decal_b", "open mask dropdown must not change real decal item")
            self.assertTrue(decal.key_event(key_event('ESC'), host))
            self.assertFalse(decal.select_open)
            decal.select_open, decal.phase = True, "baking"
            self.assertFalse(decal.key_event(key_event('G', "g"), host), "baking phase must pass viewport keys")

    def test_all_providers_sheets_and_menu_scroll_at_small_window_and_max_scale(self):
        """Every AI Providers sheet and the row menu stay inside a small window at 1x, 2x and 4x, scroll to reach
        controls below the fold, and keep an explicitly partially-clipped select trigger's dropdown open inside view."""
        from angelo_agent import endpoint_sheet, personal_endpoint_sheet, providers_menu
        from angelo_agent.endpoint_check import Finding, Report
        view = FakeView()
        form = SimpleNamespace(header="Authorization", scheme="Bearer")
        fake_ep = SimpleNamespace(id="ep-1", name="Studio Server", base_url="https://llm.example.invalid/v1",
                                  origin="https://llm.example.invalid", host="llm.example.invalid",
                                  credential="member_key", personal=False, formats=[("openai-responses", form)],
                                  extra_headers=(), url=lambda _n: "https://llm.example.invalid/v1/responses",
                                  models=[SimpleNamespace(id="m-%d" % i, label="Model %d" % i, profile="default")
                                          for i in range(6)],
                                  models_in=lambda _f: [SimpleNamespace(id="m-0", label="Model 0", profile="default")])
        long_report = Report(findings=tuple(Finding("error", "Finding %d failed on server" % i) for i in range(12))
                             + (Finding("ok", "Passed tool check"),))

        def wheel_reach(build_plan, ui, region):
            plan = build_plan(ui)
            initial = {(a, v) for r, a, v in plan.hits if r[3] > 0.5 and inside(r, (0, 0) + region)}
            seen = set(initial)
            for key_name, box in list(plan.scroll.items()):
                if box.get("over"):
                    continue
                x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                for _ in range(120):
                    if not kit.turn(plan, ui, wheel('WHEELDOWNMOUSE'), x, y):
                        break
                    plan = build_plan(ui)
                    seen |= {(a, v) for r, a, v in plan.hits if r[3] > 0.5 and inside(r, (0, 0) + region)}
            return plan, initial, seen

        for region in ((640, 400), (800, 600)):
            for scale in (1.0, 2.0, 4.0):
                with self.subTest(surface="ConnectionSheet", region=region, scale=scale):
                    ui_scroll = kit.UiState()
                    scroll_plan, initial, seen = wheel_reach(
                        lambda u: plan_of(sheet(select_open=False), region, scale, u), ui_scroll, region)
                    self.assertTrue(inside(scroll_plan.card, (0, 0) + region), scroll_plan.card)
                    self.assertNotIn(("field", "model"), initial, "Model ID must start below the fold")
                    self.assertIn(("field", "model"), seen, "Model ID must become reachable by wheel")
                    ui = kit.UiState(focus=("provider_open", None))   # Provider trigger scrolled into view before opening.
                    card = sheet(select_open=True)
                    plan = plan_of(card, region, scale, ui)
                    self.assertTrue(inside(plan.card, (0, 0) + region), plan.card)
                    self.assertIsNotNone(plan.open_select)
                    opts = [r for r, a, _v in plan.hits if a == "provider"]
                    self.assertTrue(opts)
                    for r in opts:
                        self.assertTrue(inside(r, (0, 0) + region), r)
                with self.subTest(surface="EndpointSheet", region=region, scale=scale):
                    ep = object.__new__(endpoint_sheet.EndpointSheet)
                    ep.__dict__.update(endpoint_id="ep-1", key=field.FieldState(secret=True), remember=True,
                                       status=None, findings_open=False, _version=0, _endpoint=lambda: fake_ep)
                    with mock.patch.object(endpoint_sheet.endpoint_ui, "source", lambda: ("console", False)), \
                            mock.patch.object(endpoint_sheet.endpoint_ui, "has_key", lambda _id: True), \
                            mock.patch.object(endpoint_sheet.endpoint_ui, "checking", lambda _id: False), \
                            mock.patch.object(endpoint_sheet.endpoint_ui, "check_report", lambda _id: long_report), \
                            mock.patch.object(saved_keys_ui, "available", lambda: True):
                        plan, initial, seen = wheel_reach(lambda u: ep.layout(view, region[0], region[1], scale, u),
                                                          kit.UiState(), region)
                    self.assertTrue(inside(plan.card, (0, 0) + region), plan.card)
                    self.assertNotIn(("findings", None), initial, "Passed checks disclosure must start out of view")
                    self.assertIn(("findings", None), seen, "Passed checks disclosure must become reachable by wheel")
                with self.subTest(surface="PersonalEndpointSheet_add", region=region, scale=scale):
                    pe = personal_endpoint_sheet.PersonalEndpointSheet()
                    pe.address.text = "http://localhost:11434"
                    pe.found = ["model-%02d" % i for i in range(24)]
                    pe.chosen = ["model-00"]
                    with mock.patch.object(personal_endpoint_sheet.personal, "discovery", lambda _t: None), \
                            mock.patch.object(personal_endpoint_sheet.personal, "endpoints", lambda: ()), \
                            mock.patch.object(saved_keys_ui, "available", lambda: True):
                        plan, initial, seen = wheel_reach(lambda u: pe.layout(view, region[0], region[1], scale, u),
                                                          kit.UiState(), region)
                    self.assertTrue(inside(plan.card, (0, 0) + region), plan.card)
                    self.assertNotIn(("model", "model-23"), initial, "Last model checkbox must start out of view")
                    self.assertIn(("model", "model-23"), seen, "Last model checkbox must become reachable by wheel")
                with self.subTest(surface="providers_menu", region=region, scale=scale):
                    rows = [("Action %d" % i, "act_%d" % i, "id") for i in range(8)]
                    plan, initial, seen = wheel_reach(
                        lambda u: providers_menu.layout(view, (region[0] - 40, region[1] - 40, 28, 28), rows, None,
                                                        region, scale, u),
                        kit.UiState(), region)
                    self.assertTrue(inside(plan.card, (0, 0) + region), plan.card)
                    if plan.scroll:
                        self.assertNotIn(("act_6", "id"), initial, "Overflowing menu row must start out of view")
                    self.assertIn(("act_0", "id"), seen)
                    self.assertIn(("act_6", "id"), seen)
                    self.assertIn(("act_7", "id"), seen)

        # SHOULD-2: explicitly partially clipped select trigger (scroll offset clips half the trigger height) still
        # places its open dropdown inside the region!
        ui = kit.UiState(focus=("provider_open", None))
        closed = plan_of(sheet(select_open=False), (640, 400), 2.0, ui)
        trig0 = hit(closed, "provider_open")
        win = closed.scroll["card"]["rect"]
        full_h = trig0[3]
        # Clear focus so follow_focus doesn't snap back, then scroll up so top half of trigger is clipped by window.
        ui.focus = None
        delta = (win[1] + win[3] - trig0[1]) - full_h * 0.5
        ui.scroll["card"] = ui.scroll.get("card", 0.0) + delta
        clipped_closed = plan_of(sheet(select_open=False), (640, 400), 2.0, ui)
        trig = hit(clipped_closed, "provider_open")
        self.assertIsNotNone(trig)
        self.assertLess(trig[3], full_h - 1.0, "trigger must actually be partially clipped for this check")
        self.assertGreater(trig[3], 1.0)
        clipped_open = plan_of(sheet(select_open=True), (640, 400), 2.0, ui)
        self.assertIsNotNone(clipped_open.open_select, "partially clipped trigger must still open its dropdown")
        opts = [r for r, a, _v in clipped_open.hits if a == "provider"]
        self.assertTrue(opts)
        for r in opts:
            self.assertTrue(inside(r, (0, 0, 640, 400)), r)

    def test_hidden_provider_picker_blocks_selection_and_escape_repeat_keeps_api_key(self):
        """MUST-1: wheeling an open Provider picker out of view hides its popover; Down/Return must not change
        provider or submit, and Escape + Escape repeats must close the hidden picker without reaching Cancel."""
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            card = sheet(select_open=True)
            card.key.text = "sk-keep-my-secret-42"
            card.key.editing = False
            ui = kit.UiState()
            closed_how = []
            submitted = []
            card.submit = lambda _h: submitted.append(True)
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=900, height=700, as_pointer=lambda: 1, session_uid=1)
            area = SimpleNamespace(tag_redraw=lambda: None, regions=[region])
            window = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)

            def send(ev, x=None, y=None, rebuild=True, state_plan=None):
                plan = plan_of(card, (640, 400), 1.0, ui) if rebuild else state_plan
                if x is None or y is None:
                    box = plan.scroll["card"]["rect"]
                    x, y = box[0] + 4.0, box[1] + box[3] / 2   # Sheet side padding outside the popover cover.
                with mock.patch.object(host_mod, "_sheet", card), \
                        mock.patch.object(host_mod, "_sheet_plan", plan), \
                        mock.patch.object(host_mod, "_sheet_ui", ui), \
                        mock.patch.object(host_mod, "_sheet_keyboard", False), \
                        mock.patch.object(host_mod, "close_sheet", lambda how="done", c=None: closed_how.append(how)), \
                        mock.patch.object(host_mod.grant_guard, "ticketed",
                                          lambda _p, _a, _v, fn, *args: fn(*args)), \
                        mock.patch.object(host_mod.preferences_ui, "redraw", lambda: None):
                    return op._sheet_event(ev, window, area, x, y), plan

            # Wheel over the sheet's side padding until the Provider trigger scrolls wholly out of view.
            plan = plan_of(card, (640, 400), 1.0, ui)
            self.assertIsNotNone(plan.open_select)
            for _ in range(30):
                send(wheel('WHEELDOWNMOUSE'))
                plan = plan_of(card, (640, 400), 1.0, ui)
                if plan.open_select is None:
                    break
            self.assertIsNone(plan.open_select, "Provider popover must be hidden once its trigger scrolls out of view")
            self.assertTrue(card.select_open)

            # Down + Return while hidden must NEVER change the provider or submit the sheet.
            send(key_event('DOWN_ARROW'))
            send(key_event('RET'))
            self.assertEqual(card.provider, "ANTHROPIC", "hidden picker must not change provider")
            self.assertEqual(submitted, [])
            self.assertEqual(card.key.text, "sk-keep-my-secret-42")

            # Escape closes the hidden picker and records the gesture so Escape repeats never Cancel or wipe the key.
            send(key_event('ESC'))
            self.assertFalse(card.select_open)
            self.assertEqual(closed_how, [])
            for _ in range(3):
                send(key_event('ESC', is_repeat=True))
            self.assertEqual(closed_how, [], "Escape repeat after closing hidden picker must not reach Cancel")
            self.assertEqual(card.key.text, "sk-keep-my-secret-42", "API key must survive Escape repeat")
            send(key_event('ESC', value='RELEASE'))
            self.assertEqual(closed_how, [])
            # A fresh Escape after key-up now cancels normally.
            send(key_event('ESC'))
            self.assertEqual(closed_how, ["cancel"])

    def test_mouse_closed_provider_picker_invalidates_plan_and_idempotent_close_never_reopens(self):
        """MUST-2: clicking a provider option in providers_page_host invalidates Plan.open_select immediately so a
        queued Escape or Return on the SAME plan never reopens the picker or re-applies, and close is idempotent."""
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=900, height=700, as_pointer=lambda: 1, session_uid=1)
            area = SimpleNamespace(tag_redraw=lambda: None, regions=[region])
            window = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)

            def dispatch_on(card, plan, ui, ev, x, y, closed_how):
                with mock.patch.object(host_mod, "_sheet", card), \
                        mock.patch.object(host_mod, "_sheet_plan", plan), \
                        mock.patch.object(host_mod, "_sheet_ui", ui), \
                        mock.patch.object(host_mod, "_sheet_keyboard", False), \
                        mock.patch.object(host_mod, "close_sheet", lambda how="done", c=None: closed_how.append(how)), \
                        mock.patch.object(host_mod.grant_guard, "ticketed",
                                          lambda _p, _a, _v, fn, *args: fn(*args)), \
                        mock.patch.object(host_mod.preferences_ui, "redraw", lambda: None):
                    return op._sheet_event(ev, window, area, x, y)

            # Sequence 1: click OPENAI, then queue ESC on the SAME plan before redraw -> must NOT reopen picker!
            card, ui, closed_how = sheet(select_open=True), kit.UiState(), []
            plan = plan_of(card, (900, 700), 1.0, ui)
            opt = next(r for r, a, v in plan.hits if (a, v) == ("provider", "OPENAI"))
            cx, cy = opt[0] + opt[2] / 2, opt[1] + opt[3] / 2
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='PRESS'), cx, cy, closed_how)
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='RELEASE'), cx, cy, closed_how)
            self.assertEqual(card.provider, "OPENAI")
            self.assertFalse(card.select_open)
            self.assertIsNone(plan.open_select, "mouse release must invalidate Plan.open_select immediately")
            dispatch_on(card, plan, ui, key_event('ESC'), cx, cy, closed_how)
            self.assertFalse(card.select_open, "Escape immediately after provider click must never reopen the picker")

            # Sequence 2: double-click GOOGLE + queue RET on the SAME plan before redraw -> single act, cover blocks!
            card2, ui2, closed_how2 = sheet(select_open=True), kit.UiState(), []
            submitted = []
            card2.submit = lambda _h: submitted.append(True)
            acts = []
            real_act = card2.act
            card2.act = lambda a, v, h: (acts.append((a, v)), real_act(a, v, h))
            plan2 = plan_of(card2, (900, 700), 1.0, ui2)
            opt2 = next(r for r, a, v in plan2.hits if (a, v) == ("provider", "GOOGLE"))
            cx2, cy2 = opt2[0] + opt2[2] / 2, opt2[1] + opt2[3] / 2
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='PRESS'), cx2, cy2, closed_how2)
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='RELEASE'), cx2, cy2, closed_how2)
            self.assertIsNone(kit.hit_test(plan2, cx2, cy2), "closed picker option hits must be disabled immediately")
            self.assertTrue(plan2.covers, "painted popover cover must keep blocking controls beneath until redraw")
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='PRESS'), cx2, cy2, closed_how2)
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='RELEASE'), cx2, cy2, closed_how2)
            dispatch_on(card2, plan2, ui2, key_event('RET'), cx2, cy2, closed_how2)
            self.assertEqual(acts, [("provider", "GOOGLE")], "double-click / queued Return must not re-apply or submit")
            self.assertEqual(submitted, [])
            self.assertFalse(card2.select_open)

            # Sequence 2b: press down on an option, close picker with ESC, then release -> pending press cleared!
            card2b, ui2b, closed_how2b = sheet(select_open=True), kit.UiState(), []
            acts2b = []
            real_act2b = card2b.act
            card2b.act = lambda a, v, h: (acts2b.append((a, v)), real_act2b(a, v, h))
            plan2b = plan_of(card2b, (900, 700), 1.0, ui2b)
            opt2b = next(r for r, a, v in plan2b.hits if (a, v) == ("provider", "OPENAI"))
            bx, by = opt2b[0] + opt2b[2] / 2, opt2b[1] + opt2b[3] / 2
            dispatch_on(card2b, plan2b, ui2b, key_event('LEFTMOUSE', value='PRESS'), bx, by, closed_how2b)
            self.assertEqual(ui2b.pressed, ("provider", "OPENAI"))
            dispatch_on(card2b, plan2b, ui2b, key_event('ESC'), bx, by, closed_how2b)
            self.assertIsNone(ui2b.pressed)
            dispatch_on(card2b, plan2b, ui2b, key_event('LEFTMOUSE', value='RELEASE'), bx, by, closed_how2b)
            self.assertEqual(acts2b, [("provider_close", None)])

            # Sequence 3: dismissal itself is idempotent even if invoked when already closed.
            card3 = sheet(select_open=True)
            plan3 = plan_of(card3, (900, 700), 1.0, kit.UiState())
            host_stub = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
            card3.act("provider", "OPENAI", host_stub)
            self.assertFalse(card3.select_open)
            kit.popover_key(plan3, kit.UiState(), key_event('ESC'), lambda a, v: card3.act(a, v, host_stub))
            self.assertFalse(card3.select_open, "idempotent close callback must never toggle a closed picker open")

    def test_provider_picker_to_model_field_handoff_delivers_home_before_redraw_and_keeps_cover(self):
        """MUST-2 (r5): in Add Connection with Advanced expanded and Provider open, clicking the exposed Model ID
        field closes Provider and releases dismissal ownership at once while keeping the painted cover until redraw,
        so pressing Home before redraw moves the Model ID caret to 0 instead of being swallowed by the closed picker."""
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=900, height=700, as_pointer=lambda: 1, session_uid=1)
            area = SimpleNamespace(tag_redraw=lambda: None, regions=[region])
            window = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)

            def dispatch_on(card, plan, ui, ev, x, y, closed_how):
                with mock.patch.object(host_mod, "_sheet", card), \
                        mock.patch.object(host_mod, "_sheet_plan", plan), \
                        mock.patch.object(host_mod, "_sheet_ui", ui), \
                        mock.patch.object(host_mod, "_sheet_keyboard", False), \
                        mock.patch.object(host_mod.grant_guard, "ticketed",
                                          lambda _p, _a, _v, fn, *args: fn(*args)), \
                        mock.patch.object(host_mod, "close_sheet",
                                          lambda how="done", _c=None: closed_how.append(how)), \
                        mock.patch.object(host_mod.preferences_ui, "redraw", lambda: None):
                    return op._sheet_event(ev, window, area, x, y)

            # 1. Picker -> exposed Model ID field handoff + Home BEFORE redraw.
            card = sheet(select_open=True)
            card.advanced = True
            card.model.text, card.model.cursor = "claude-sonnet", None
            ui, closed_how = kit.UiState(), []
            plan = plan_of(card, (1000, 1200), 1.0, ui)
            model_hit = next(r for r, a, v in plan.hits if (a, v) == ("field", "model"))
            opt_hit = next(r for r, a, v in plan.hits if (a, v) == ("provider", "GOOGLE"))
            mx, my = model_hit[0] + model_hit[2] / 2, model_hit[1] + model_hit[3] / 2
            ox, oy = opt_hit[0] + opt_hit[2] / 2, opt_hit[1] + opt_hit[3] / 2
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='PRESS'), mx, my, closed_how)
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='RELEASE'), mx, my, closed_how)
            self.assertFalse(card.select_open)
            self.assertTrue(card.model.editing)
            # User-visible behaviour FIRST: Home before redraw moves caret to 0!
            dispatch_on(card, plan, ui, key_event('HOME'), mx, my, closed_how)
            self.assertEqual(card.model.caret(), 0, "Home in Model ID must not be swallowed by closed Provider picker")
            # Painted cover stays blocking controls beneath and old option hits stay retired until redraw.
            self.assertTrue(plan.covers, "painted cover must stay independently until redraw")
            self.assertIsNone(kit.hit_test(plan, ox, oy), "closed Provider option hits must be retired")
            before_provider = card.provider
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='PRESS'), ox, oy, closed_how)
            dispatch_on(card, plan, ui, key_event('LEFTMOUSE', value='RELEASE'), ox, oy, closed_how)
            self.assertEqual(card.provider, before_provider)
            self.assertIsNone(plan.hidden_select)
            self.assertIsNone(ui.live_selects)

            # 2. Non-field closing action (remember toggle) also releases dismissal ownership at once so Escape cancels.
            card2 = sheet(select_open=True)
            ui2, closed_how2 = kit.UiState(), []
            plan2 = plan_of(card2, (1000, 1200), 1.0, ui2)
            rem = next(r for r, a, v in plan2.hits if a == "remember")
            rx, ry = rem[0] + rem[2] / 2, rem[1] + rem[3] / 2
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='PRESS'), rx, ry, closed_how2)
            dispatch_on(card2, plan2, ui2, key_event('LEFTMOUSE', value='RELEASE'), rx, ry, closed_how2)
            self.assertFalse(card2.select_open)
            dispatch_on(card2, plan2, ui2, key_event('ESC'), rx, ry, closed_how2)
            self.assertEqual(closed_how2, ["cancel"], "Escape after non-field picker close must cancel sheet")


if __name__ == "__main__":
    unittest.main()
