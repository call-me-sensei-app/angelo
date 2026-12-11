# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A window key says its kind: ``live_windows.Session`` or ``live_windows.Address``, never a bare number.

R12 modules key some windows by address and the rest by session number; a bare number does not say which, and one
read as the other reaches no window or another one (the r14 review's MUST-2: AI Providers stored its window's session
number, ``grant_focus.forget`` read it as an address, and an old Tab promise survived a page switch). So every window
lookup (``find``, ``deferred``, ``between_screens``, ``named``, ``prune``), ``grant_focus``, ``grant_hints.dismiss``
and ``flow_menu_guard.closed`` refuse an untyped number with ``TypeError``; a caller holding a stored session number
converts it with ``live_windows.session`` and finds the live window before an address consumer. The Providers
page's real ``cancel`` runs here with a window whose address and session number differ. Without Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from package_isolation import stubbed_modules

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
from angelo_agent import grant_focus, grant_hints, live_windows  # noqa: E402


class Window:
    def __init__(self, uid, address):
        self.session_uid, self._address, self.screen = uid, address, object()

    def as_pointer(self):
        return self._address


def method(module, cls, name, namespace):
    """``cls.name`` of add-on ``module``, as the source defines it, compiled as a plain function in ``namespace``."""
    tree = ast.parse((ADDON / "angelo_agent" / (module + ".py")).read_text(encoding="utf-8"))
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == cls)
    function = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[function], type_ignores=[]), module, "exec"), namespace)
    return namespace[name]


def function(module, name, namespace):
    """Top-level ``name`` of add-on ``module`` (which imports ``bpy``), compiled as a plain function in ``namespace``."""
    tree = ast.parse((ADDON / "angelo_agent" / (module + ".py")).read_text(encoding="utf-8"))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), module, "exec"), namespace)
    return namespace[name]


class UntypedNumberTests(unittest.TestCase):
    def setUp(self):
        self.window = Window(7, 0x7F00_1000)
        self.manager = SimpleNamespace(windows=[self.window])

    def test_every_lookup_refuses_an_untyped_number(self):
        for call in (lambda: live_windows.find(self.manager, 7),
                     lambda: live_windows.find(self.manager, 0x7F00_1000, live=False),
                     lambda: live_windows.between_screens(self.manager, 7),
                     lambda: live_windows.named(self.window, 7),
                     lambda: live_windows.deferred(lambda: self.manager, 7, lambda window: None),
                     lambda: live_windows.prune(self.manager.windows, {7}, lambda window: True),
                     lambda: live_windows.session(live_windows.Address(0x7F00_1000)),
                     lambda: live_windows.session("7")):
            with self.assertRaises(TypeError):
                call()

    def test_each_kind_finds_its_window(self):
        self.assertIs(live_windows.find(self.manager, live_windows.session(7)), self.window)
        self.assertIs(live_windows.find(self.manager, live_windows.uid(self.window)), self.window)
        self.assertIs(live_windows.find(self.manager, live_windows.Address(0x7F00_1000)), self.window)
        self.assertIsNone(live_windows.find(self.manager, live_windows.Session(0x7F00_1000)))
        self.assertIsNone(live_windows.find(self.manager, live_windows.Address(7)))
        self.assertIsNone(live_windows.find(self.manager, None))
        self.assertIsNone(live_windows.session(0))
        self.assertNotEqual(live_windows.Session(7), 7)
        self.assertNotEqual(live_windows.Session(7), live_windows.Address(7))

    def test_session_and_live_window_consumers_refuse_wrong_key_kinds(self):
        for number in (7, live_windows.Address(7)):
            for call in (lambda: grant_focus.forget(number, "providers"),
                         lambda: grant_focus.promise(number, "providers", "page.a", "d"),
                         lambda: grant_focus.retakes(number, "providers", "page.a", "d"),
                         lambda: grant_focus.spot(number, "providers", "page.a", "d"),
                         lambda: grant_hints.dismiss(number, "providers")):
                with self.assertRaises(TypeError):
                    call()
        for number in (7, live_windows.Session(7), live_windows.Address(7)):
            with self.assertRaises(TypeError):
                function("flow_menu_guard", "closed", {})(number)


class ProvidersPageSwitchTests(unittest.TestCase):
    """MUST-2: the page's modal holds its window's session number; its cancel spends that window's Tab promise."""

    def setUp(self):
        grant_focus._promised.clear()
        grant_focus._promise_regions.clear()
        self.addCleanup(grant_focus._promised.clear)
        self.addCleanup(grant_focus._promise_regions.clear)
        self.window = Window(7, 0x7F00_1000)
        self.other = Window(0x7F00_1000, 7)   # Each value the other kind of the first window: never reached.
        self.manager = SimpleNamespace(windows=[self.window, self.other])
        bpy = SimpleNamespace(context=SimpleNamespace(window_manager=self.manager))
        self.namespace = {"bpy": bpy, "live_windows": live_windows, "grant_focus": grant_focus, "_modals": {7},
                          "providers_page_model": SimpleNamespace(hide_art=lambda: None)}
        self.cancel = method("providers_page_host", "ANGELO_OT_providers_page_input", "cancel", self.namespace)

    def promised(self, window):
        return (window.session_uid, "providers") in grant_focus._promised

    def test_switching_pages_spends_the_promise_of_its_own_window_only(self):
        for window in (self.window, self.other):
            grant_focus.promise(window, "providers", "page.connect", "digest")
        self.cancel(SimpleNamespace(window=7), None)
        self.assertFalse(self.promised(self.window))
        self.assertTrue(self.promised(self.other))
        self.assertEqual(self.namespace["_modals"], set())

    def test_a_closed_window_spends_every_promise_on_the_page(self):
        grant_focus.promise(self.other, "providers", "page.connect", "digest")
        self.manager.windows.remove(self.window)
        self.cancel(SimpleNamespace(window=7), None)
        self.assertFalse(self.promised(self.other))


class CardAndFlowsTests(unittest.TestCase):
    def test_flows_close_and_load_pre_dispatch_with_swapped_window_ids(self):
        """r14 review SHOULD-4: exercise real flow_menu.close and _load_pre with distinct session_uid and address."""
        window = Window(7, 0x7F00_1000)
        other = Window(0x7F00_1000, 7)
        fake_toggle = SimpleNamespace(redraw_top_bars=lambda: None)
        with stubbed_modules({"angelo_agent.chat_toggle": fake_toggle}):
            setattr(sys.modules["angelo_agent"], "chat_toggle", fake_toggle)
            for handler_name in ("close", "_load_pre"):
                # Case A: live window -> closed(window) receives the exact live Window, not other or bare int.
                closed_calls, forgot_calls, cursors = [], [], []
                window.cursor_modal_restore = lambda: cursors.append("window")
                other.cursor_modal_restore = lambda: cursors.append("other")
                manager = SimpleNamespace(windows=[window, other])
                bpy = SimpleNamespace(context=SimpleNamespace(window_manager=manager))
                guard = SimpleNamespace(closed=closed_calls.append, forget=forgot_calls.append)
                ns = {"__name__": "angelo_agent.flow_menu", "__package__": "angelo_agent",
                      "persistent": lambda fn: fn,
                      "_open": {"window": 7, "layout": None}, "_note": lambda *a, **k: None, "_redraw": lambda: None,
                      "bpy": bpy, "live_windows": live_windows, "flow_menu_guard": guard,
                      "_set_cursor": lambda w, h: w.cursor_modal_restore()}
                handler = function("flow_menu", handler_name, ns)
                handler()
                self.assertEqual(closed_calls, [window], handler_name)
                self.assertEqual(forgot_calls, [], handler_name)
                self.assertEqual(cursors, ["window"], handler_name)
                self.assertIsNone(ns["_open"])
                # Case B: window already closed (only other with address==7 remains) -> forget(7) drops only session 7.
                closed_calls.clear()
                regions = {7: 0x7F00_9000, 0x7F00_1000: 0x7F00_9100}
                real_forget = function("flow_menu_guard", "forget", {"_regions": regions})
                ns["_open"] = {"window": 7, "layout": None}
                manager.windows = [other]
                ns["flow_menu_guard"] = SimpleNamespace(closed=closed_calls.append, forget=real_forget)
                handler()
                self.assertEqual(closed_calls, [], handler_name)
                self.assertEqual(regions, {0x7F00_1000: 0x7F00_9100}, handler_name)

    def test_card_key_tab_resolves_live_window_with_swapped_ids(self):
        """r14 review SHOULD-4: exercise real card_host_input.key Tab dispatch with distinct session_uid and address."""
        window = Window(7, 0x7F00_1000)
        other = Window(0x7F00_1000, 7)
        bpy = SimpleNamespace(context=SimpleNamespace(window_manager=SimpleNamespace(windows=[window, other])))
        taken, stepped, redrawn = [], [], []
        fake_canvas_focus = SimpleNamespace(take_tab=lambda w, s, r: taken.append((w, s, r)) or True)
        fake_card_kit = SimpleNamespace(tab_step=lambda *a: stepped.append(a))
        held = function("card_host_input", "held_window", {"__name__": "angelo_agent.card_host_input",
                                                             "__package__": "angelo_agent"})
        key_fn = function("card_host_input", "key", {"__name__": "angelo_agent.card_host_input",
                                                     "__package__": "angelo_agent",
                                                     "PREFIX": "card.", "held_window": held,
                                                     "ident": lambda _s, v: v})
        with stubbed_modules({"bpy": bpy, "angelo_agent.canvas_focus": fake_canvas_focus,
                              "angelo_agent.card_kit": fake_card_kit}):
            pkg = sys.modules["angelo_agent"]
            pkg.canvas_focus = fake_canvas_focus
            pkg.card_kit = fake_card_kit
            state = SimpleNamespace(window=7, card=SimpleNamespace(), keyboard=True,
                                    plan=SimpleNamespace(focus_order=[("approve", "x")]),
                                    ui=SimpleNamespace(focus=("approve", "x"), focus_k=0))
            area = SimpleNamespace(tag_redraw=lambda: redrawn.append(True))
            event = SimpleNamespace(type='TAB', shift=False)
            self.assertTrue(key_fn(event, state, area, lambda *a: None))
            self.assertEqual(taken, [(window, "card", ("card.approve", "x"))])
            self.assertEqual(stepped, [])
            self.assertEqual(redrawn, [True])


if __name__ == "__main__":
    unittest.main()
