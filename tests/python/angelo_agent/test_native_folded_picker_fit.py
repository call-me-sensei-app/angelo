# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draw and drive the folded popovers at the launcher size, without credentials or Blender."""

import suite_isolation  # noqa: F401

import ast
import math
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import canvas_controls, canvas_rtl, chat_cover_input, chat_fast_confirm, chat_picker_draw, composer_keys
from angelo_agent import chat_popovers as picker
from angelo_agent import scissor_rect, scroll_input, text_layout
from angelo_agent.chat_hit_testing import clip_rect, contains, release_active
from angelo_agent.chat_settings import APPROVALS


class View:
    _font = 0
    _scale = 1

    def ui_scale(self):
        return self._scale

    def measure(self, value, size, font=None):
        return len(value) * size / 2

    def elide(self, value, width, size):
        return canvas_rtl.elide(value, lambda part: self.measure(part, size), width)

    def wrap(self, value, width, size, font):
        return text_layout.ltr_row_slices(value, lambda part: self.measure(part, size), width)

    def _scissor(self, *rect):
        return rect

    def __init__(self):
        self.texts = []

    def shape(self, *args):
        pass

    def text(self, value, *args):
        self.texts.append((value, args))

    icon = stroke = shape


def model_catalog():
    return [{"id": model, "name": name, "connection_id": account, "connection_name": account.capitalize(),
             "billing": "API", "provider_id": provider, "provider_name": provider.capitalize()}
            for model, name, account, provider in (("opal-pro", "Opal Pro", "render", "orion"),
                                                    ("opal-lite", "Opal Lite", "sketch", "orion"),
                                                    ("birch", "Birch Preview", "terrain", "marsh"))]


class PickerCanvas:
    def __init__(self, kind, width, height, *, busy=True):
        self.view = View()
        self.kind, self.width, self.height = kind, width, height
        self.popup = dict(kind=kind, scroll=0, cursor=0)
        self.state = dict(popover=self.popup)
        self.options = dict(approval="ASK", model="", effort="", fast=False)
        self.controller = NS(busy=busy, state={}, selection_connection_id="render")
        self.catalog = model_catalog()
        self.model = dict(self.catalog[0], efforts=("low", "high"), fast_tier="fast")
        self.dispatched = []
        self.ring = mock.Mock()
        self.tip = None
        self.tip_texts = []
        source = Path(picker.__file__).with_name("chat_view.py")
        handler = next(node for node in ast.parse(source.read_text()).body
                       if isinstance(node, ast.FunctionDef) and node.name == "popover_event")
        grant = NS(by_click=lambda _action, _value, fn, *args: fn(*args))
        namespace = dict(__package__="angelo_agent", math=math, chat_fast_confirm=chat_fast_confirm,
                         scroll_input=scroll_input, composer_keys=composer_keys,
                         ui_scale=lambda: 1.0, grant_guard=grant, inside=contains,
                         release_active=release_active,
                         dispatch_popup=lambda _c, _controller, _state, *action: self.dispatched.append(action))
        exec(compile(ast.Module(body=[handler], type_ignores=[]), str(source), "exec"), namespace)
        self.handle = namespace["popover_event"]

    @contextmanager
    def input_dependencies(self):
        import angelo_agent
        ui = NS(model_choices=lambda _controller: self.catalog)
        with mock.patch.dict(sys.modules, {"angelo_agent.ui": ui}), mock.patch.object(angelo_agent, "ui", ui, create=True):
            yield

    @contextmanager
    def clip(self, *rect):
        old = self.clipping
        self.clipping = clip_rect(rect, old) if old else None
        try:
            yield NS(rect=self.clipping or (0, 0, 0, 0))
        finally:
            self.clipping = old

    def hit(self, rect, action, value=None):
        # The host checks the outer panel. The picker must explicitly clip a scrolling hit to its own list.
        visible = clip_rect(rect, self.popup["layout"]["rect"])
        if visible is not None:
            self.state["popup_hits"].append((visible, action, value))

    def draw(self, *, paint_tip=False):
        popup, view = self.popup, self.view
        view.texts.clear()
        rows = picker.model_rows(self.catalog, "", "render", popup.get("query", ""), popup.get("collapsed", ()))
        if self.kind == "models":
            popup["cursor"] = picker.keep_cursor(popup, rows)
        choices, heights, rule = chat_picker_draw.approval_content(view, self.controller, "ASK", self.width)
        footer = chat_picker_draw.model_footer_content(view, "Model discovery is paused", True, False,
                                                      self.controller.busy, self.width, self.height)
        layout = picker.popup_layout(
            self.kind, self.width, self.height, (15, 28, 28, 28), scroll=popup["scroll"], rows=rows,
            floor=126, search=True, busy=self.controller.busy, claude=True, notice=True,
            approval_heights=heights, approval_footer=len(rule) * 15 + 12,
            model_footer=chat_picker_draw.model_footer_size(footer))
        self.clipping = layout["rect"]
        popup.update(layout=layout, scroll=layout["scroll"])
        self.state["popup_hits"] = []
        self.state["popup_rect"] = layout["rect"]
        self.state.pop("popup_tip_rect", None)
        self.tip_texts = []
        with mock.patch.object(scissor_rect, "clip", self.clip), mock.patch.object(canvas_controls, "ring", self.ring):
            if self.kind == "models":
                self.tip = chat_picker_draw.models(view, popup, rows, footer, self.hit)
                if paint_tip and self.tip:
                    gpu = NS(state=NS(blend_set=lambda mode: None))
                    before_tip = len(view.texts)
                    with mock.patch.dict(sys.modules, {"gpu": gpu}):
                        result = canvas_controls.tip(view, *self.tip, 1.0, self.width, self.height, keep_anchor=True)
                    self.tip_texts = [text for text, _args in view.texts[before_tip:]]
                    chat_cover_input.popover_tip(self.state, result)
            elif self.kind == "approval":
                chat_picker_draw.approvals(view, popup, "ASK", choices, rule, self.hit)
            else:
                with mock.patch.object(chat_picker_draw, "adaptive_enabled", return_value=False), \
                        mock.patch.object(chat_picker_draw, "last_turn_effort", return_value=None):
                    chat_picker_draw.reasoning(view, popup, self.controller, self.model, self.options, self.hit, True)
        return layout

    def draw_native(self):
        """Run the picker's actual tooltip caller, with only the provider catalogue and drawing surface stubbed."""
        self.view.texts.clear()
        self.state.update(popup_hits=[], popup_tip_rect=None)
        self.controller.state["options"] = self.options
        self.controller.selection_provider = "claude_direct"
        ui = NS(model_choices=lambda _: self.catalog, model_catalog_notice=lambda _: (False, ""))
        context = NS(region=NS(width=self.width, height=self.height), preferences=NS(view=NS(use_reduce_motion=True)))
        gpu = NS(state=NS(blend_set=lambda mode: None))
        self.clipping = (0, 0, self.width, self.height)
        with mock.patch.dict(sys.modules, {"gpu": gpu}), mock.patch.object(scissor_rect, "clip", self.clip), \
                mock.patch.object(canvas_controls, "ring", self.ring), \
                mock.patch.object(canvas_controls, "tip", wraps=canvas_controls.tip) as tip, \
                mock.patch.object(chat_picker_draw, "selected_model", return_value=self.model), \
                mock.patch.object(chat_picker_draw, "adaptive_enabled", return_value=False), \
                mock.patch.object(chat_picker_draw, "last_turn_effort", return_value=None):
            chat_picker_draw.draw(self.view, self.state, self.controller, self.width, self.height, ui, context)
        return tip

    def key(self, kind, **fields):
        event = NS(**(dict(type=kind, value="PRESS", shift=False, unicode="", ctrl=False, oskey=False, alt=False) | fields))
        context = NS(region=None, window=NS(as_pointer=lambda: 1, session_uid=1),
                     area=NS(as_pointer=lambda: 2, session_uid=2))
        with self.input_dependencies():
            chat_cover_input.popover_event(self.handle, context, self.controller, self.state, event, 0, 0)

    def pointer_targets(self):
        return {(action, value) for _, action, value in self.state["popup_hits"]}

    def click(self, target):
        x, y, w, h = next(rect for rect, action, value in self.state["popup_hits"] if (action, value) == target)
        for value in ("PRESS", "RELEASE"):
            chat_cover_input.popover_event(self.handle, NS(region=None), self.controller, self.state,
                                           NS(type="LEFTMOUSE", value=value), x + w / 2, y + h / 2)


class PickerFit(unittest.TestCase):
    def test_a_visible_picker_anchor_with_no_tooltip_room_keeps_its_hit(self):
        for kind in ("models", "controls"):
            with self.subTest(kind=kind):
                canvas = PickerCanvas(kind, 84, 104, busy=False)
                canvas.draw_native()
                layout = canvas.popup["layout"]
                if kind == "models":
                    target = ("popup_select_model", ("render", "opal-pro"))
                    index = next(i for i, row in enumerate(canvas.popup["rows"]) if row["value"] == target[1])
                    y = picker.model_row_rect(layout, index)[1]
                    canvas.popup["scroll"] += 30 - y
                else:
                    target = ("popup_fast", None)
                    y = layout["controls_top"] - 34 - picker.CONTROL_SLOT
                    canvas.popup["scroll"] += 38 - y
                canvas.popup.update(hover=target, hover_time=0)
                try:
                    painted = canvas.draw_native()
                except TypeError as error:
                    self.fail(f"an unpainted tooltip must never reach cover registration: {error}")
                painted.assert_called_once()
                anchor = painted.call_args.args[1]
                self.assertLess(max(anchor[1] - 14, 104 - anchor[1] - anchor[3] - 14), 27)
                self.assertIsNone(canvas.state["popup_tip_rect"], "there are no tooltip pixels to register")
                self.assertIn(target, canvas.pointer_targets(), "the real picker keeps the anchor usable")
                self.assertIs(canvas.state["popover"], canvas.popup)

    def test_a_keyboard_asked_model_tip_stays_in_the_picker(self):
        # Window tooltip r7, MUST 3 & r8, MUST 6: a model row's tip shows for keyboard focus too. The window's own
        # tooltip follows the pointer, which may rest on another row, so a keyboard tip is never handed to it.
        target = ("popup_select_model", ("render", "opal-pro"))
        other = ("popup_select_model", ("sketch", "opal-lite"))
        for keyboard in (True, False):
            with self.subTest(keyboard=keyboard):
                canvas = PickerCanvas("models", 84, 104, busy=False)   # Narrow: the row's account is elided.
                canvas.draw_native()
                if keyboard:
                    # Leave pointer hover on a different model row while Tab drives focus to Opal Pro.
                    canvas.popup.update(hover=other, hover_time=0)
                    painted = None
                    for _ in range(len(canvas.popup["picker_stops"]) + 2):
                        canvas.key("TAB")
                        painted = canvas.draw_native()
                        if picker.key_focus(canvas.state) == target:
                            break
                    self.assertEqual(picker.key_focus(canvas.state), target)
                else:
                    index = next(i for i, row in enumerate(canvas.popup["rows"]) if row["value"] == target[1])
                    canvas.popup["scroll"] += 30 - picker.model_row_rect(canvas.popup["layout"], index)[1]
                    canvas.popup.update(hover=target, hover_time=0, keyboard=False)
                    painted = canvas.draw_native()
                painted.assert_called_once()
                hit = next(rect for rect, action, value in canvas.state["popup_hits"] if (action, value) == target)
                self.assertEqual(painted.call_args.args[1], hit)
                self.assertEqual(painted.call_args.args[2], "Render")
                self.assertEqual(painted.call_args.kwargs.get("allow_window"), not keyboard)

    def test_live_tooltip_owns_scroll_and_mouse_buttons_inside_and_outside_the_panel(self):
        canvas = PickerCanvas("add", 240, 200)
        canvas.popup.update(scroll=25, layout={"max_scroll": 150})
        canvas.state.update(popup_hits=[], popup_rect=(8, 8, 160, 100))
        chat_cover_input.popover_tip(canvas.state, (40, 90, 100, 46))
        for y in (95, 118):
            for kind, value in (("WHEELDOWNMOUSE", "PRESS"), ("TRACKPADPAN", "NOTHING"),
                                ("LEFTMOUSE", "PRESS"), ("LEFTMOUSE", "RELEASE"), ("RIGHTMOUSE", "PRESS")):
                with self.subTest(event=kind, y=y):
                    event = NS(type=kind, value=value, mouse_y=y, mouse_prev_y=y + 15)
                    if value == "RELEASE":
                        canvas.popup["pending"] = ((40, 90, 100, 46), "popup_add_group", "render")
                    self.assertTrue(canvas.handle(NS(region=None), canvas.controller, canvas.state, event, 60, y))
                    self.assertEqual(canvas.popup["scroll"], 25, "the live tip consumes the menu's scroll input")
                    self.assertIsNone(canvas.popup.get("pending"), "the live tip takes the mouse gesture")
                    self.assertIs(canvas.state.get("popover"), canvas.popup, "the painted tip takes outside presses")
        self.assertEqual(canvas.dispatched, [])

    def test_approval_choices_and_model_list_footer_are_reachable_at_the_launcher_size(self):
        for width, height in ((84, 117), (68, 93), (109, 148.5), (131, 171)):
            for kind in ("approval", "models", "controls"):
                with self.subTest(width=width, height=height, kind=kind):
                    view = PickerCanvas(kind, width, height)
                    layout = view.draw()
                    self.assertEqual(clip_rect(layout["rect"], (0, 0, width, height)), layout["rect"])
                    x, y, w, h = layout["list_rect"]
                    self.assertGreater(h, 0)
                    self.assertEqual(clip_rect((x, y, w, h), layout["rect"]), (x, y, w, h))
                    self.assertGreaterEqual(h + .001, max(layout.get("row_heights", (0,))))
                    targets = {stop[0] for stop in view.popup["picker_stops"]}
                    if kind == "approval":
                        self.assertEqual(targets, {("popup_approval", mode) for mode in APPROVALS})
                    elif kind == "models":
                        self.assertTrue({("popup_search", None), ("popup_refresh", None), ("popup_custom_model", None),
                                         ("popup_select_model", ("terrain", "birch"))} <= targets)
                    else:
                        self.assertTrue({("popup_models", None), ("popup_slider", None),
                                         ("popup_reset", None), ("popup_fast", None)} <= targets)
                    tabbed = set()
                    for _ in targets:
                        view.key("TAB")
                        view.draw()
                        focus = picker.key_focus(view.state)
                        self.assertIn(focus, view.pointer_targets())
                        rect = next(rect for target, rect, _ in view.popup["picker_stops"] if target == focus)
                        self.assertIn((rect, *focus), view.state["popup_hits"], "the entire focused control is visible")
                        tabbed.add(focus)
                    self.assertEqual(tabbed, targets)
                    if kind == "controls":
                        view.ring.assert_called_once()
                    # Independently wheel from the start to every row, as a pointer user can.
                    view.popup.update(scroll=0, tab_focus=None, keyboard=False)
                    view.draw()
                    seen = view.pointer_targets()
                    for _ in range(100):
                        if view.popup["scroll"] >= layout["max_scroll"]:
                            break
                        view.key("WHEELDOWNMOUSE")
                        view.draw()
                        for target, rect, scrolls in view.popup["picker_stops"]:
                            if scrolls:
                                hits = [hit for hit, action, value in view.state["popup_hits"] if (action, value) == target]
                                expected = clip_rect(rect, view.popup["layout"]["list_rect"])
                                self.assertEqual(hits, [expected] if expected else [])
                        seen |= view.pointer_targets()
                    self.assertEqual(seen, targets)

    def test_tab_return_uses_the_native_popup_dispatch_target(self):
        for kind, target in (("approval", ("popup_approval", "READ_ONLY")),
                             ("models", ("popup_select_model", ("sketch", "opal-lite")))):
            view = PickerCanvas(kind, 92, 122)
            view.draw()
            for _ in view.popup["picker_stops"]:
                view.key("TAB")
                view.draw()
                if picker.key_focus(view.state) == target:
                    break
            view.key("RET")
            self.assertEqual(view.dispatched, [target])

    def test_wheel_and_pointer_activate_the_choice_below_the_fold(self):
        for kind, target in (("approval", ("popup_approval", "READ_ONLY")), ("models", ("popup_custom_model", None))):
            view = PickerCanvas(kind, 89, 114)
            view.draw()
            self.assertNotIn(target, view.pointer_targets())
            for _ in range(30):
                view.key("WHEELDOWNMOUSE")
                view.draw()
                if target in view.pointer_targets():
                    break
            view.click(target)
            self.assertEqual(view.dispatched, [target])

    def test_search_and_collapsed_groups_keep_search_and_footer_as_independent_stops(self):
        view = PickerCanvas("models", 97, 126)
        view.popup.update(query="birch", collapsed={"marsh"})
        view.draw()
        targets = {stop[0] for stop in view.popup["picker_stops"]}
        self.assertIn(("popup_select_model", ("terrain", "birch")), targets)
        self.assertNotIn(("popup_select_model", ("render", "opal-pro")), targets)
        view.popup["query"] = "no matches"
        view.draw()
        self.assertEqual({stop[0] for stop in view.popup["picker_stops"]},
                         {("popup_search", None), ("popup_refresh", None), ("popup_custom_model", None)})

    def test_refresh_losing_a_keyboard_choice_cannot_activate_default(self):
        for navigation, size, account, model in (("TAB", (84, 117), "sketch", "opal-lite"),
                                                   ("TAB", (124, 161), "terrain", "birch"),
                                                   ("DOWN_ARROW", (109, 148.5), "render", "opal-pro")):
            with self.subTest(navigation=navigation, size=size, account=account):
                canvas = PickerCanvas("models", *size)
                canvas.draw()
                target = ("popup_select_model", (account, model))
                for _ in canvas.popup["picker_stops"]:
                    canvas.key(navigation)
                    canvas.draw()
                    if picker.key_focus(canvas.state) == target:
                        break
                self.assertEqual(picker.key_focus(canvas.state), target)
                catalog = canvas.catalog[:]
                canvas.catalog = [row for row in catalog if row["connection_id"] != account]
                canvas.popup["scroll"] = 0
                for refreshed in (canvas.catalog, list(reversed(canvas.catalog)), catalog):
                    canvas.catalog = refreshed
                    layout = canvas.draw()
                    canvas.popup["scroll"] = picker.reveal_model(layout, 0)
                    canvas.draw()
                    self.assertIn(("popup_select_model", ("render", "")), canvas.pointer_targets())
                    self.assertEqual(picker.key_focus(canvas.state), ("", None))
                    canvas.key("RET")
                self.assertEqual(canvas.dispatched, [])
                canvas.key("DOWN_ARROW")
                canvas.draw()
                canvas.key("RET")
                self.assertEqual(canvas.dispatched, [("popup_select_model", ("render", ""))])

    def test_equal_model_names_keep_both_account_labels_on_hover_and_tab(self):
        for size, labels in (((84, 117), ("Design team Alpha", "Design team Beta")),
                             ((92, 125), ("Animation lab East", "Animation lab West"))):
            with self.subTest(size=size, labels=labels):
                canvas = PickerCanvas("models", *size)
                model = canvas.catalog[0]
                canvas.catalog = [dict(model, connection_id=account, connection_name=label)
                                  for account, label in zip(("render", "sketch"), labels)]
                canvas.draw()
                painted_by_account = {"tab": {}, "hover": {}}
                for account, label in zip(("render", "sketch"), labels):
                    target = ("popup_select_model", (account, model["id"]))
                    for _ in canvas.popup["picker_stops"]:
                        canvas.key("TAB")
                        canvas.draw(paint_tip=True)
                        if picker.key_focus(canvas.state) == target:
                            break
                    self.assertEqual(picker.key_focus(canvas.state), target)
                    self.assertIn(label, canvas.popup["names"][target])
                    rect = next(rect for rect, action, value in canvas.state["popup_hits"] if (action, value) == target)
                    self.assertEqual(canvas.tip, (rect, label))
                    self.assertTrue(canvas.tip_texts)
                    painted_by_account["tab"][account] = " ".join(canvas.tip_texts)
                    self.assertIsNone(clip_rect(rect, canvas.state["popup_tip_rect"]))
                    canvas.key("RET")
                    self.assertEqual(canvas.dispatched[-1], target)
                    canvas.popup.update(keyboard=False, hover=target)
                    canvas.draw(paint_tip=True)
                    self.assertEqual(canvas.tip, (rect, label))
                    self.assertTrue(canvas.tip_texts)
                    painted_by_account["hover"][account] = " ".join(canvas.tip_texts)
                    self.assertIsNone(clip_rect(rect, canvas.state["popup_tip_rect"]))
                    canvas.click(target)
                if size == (92, 125):
                    for mode in ("tab", "hover"):
                        self.assertEqual(painted_by_account[mode], dict(zip(("render", "sketch"), labels)),
                                         f"{mode} tooltip must paint each account's distinguishing label")
                self.assertEqual(canvas.dispatched, [("popup_select_model", (account, model["id"]))
                                                     for account in ("render", "render", "sketch", "sketch")])

    def test_tab_reaches_a_model_and_return_never_activates_it_scrolled_away(self):
        canvas = PickerCanvas("models", 84, 117)
        canvas.draw()
        target = ("popup_select_model", ("render", ""))
        for _ in canvas.popup["picker_stops"]:
            canvas.key("TAB")
            canvas.draw()
            if picker.key_focus(canvas.state) == target:
                break
        self.assertIn(target, canvas.pointer_targets())
        for _ in range(30):
            canvas.key("WHEELDOWNMOUSE")
            canvas.draw()
        self.assertNotIn(target, canvas.pointer_targets())
        # Return acts only on a control the popover still shows (chat_cover_input.popover_event, as on R2; whether a
        # first Return should bring it back into view is team-chat-230's Tab-reach work, not this branch's).
        canvas.key("RET")
        canvas.draw()
        self.assertEqual(canvas.dispatched, [])


if __name__ == "__main__":
    unittest.main()
