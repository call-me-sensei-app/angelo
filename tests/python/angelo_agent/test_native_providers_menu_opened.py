# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers ⋯ menu's "the person opened this popover" mark lives exactly as long as the menu and never under a
sheet, and a sheet's Return with nothing focused runs its default through grant_hints.answer_at: the sheet's own checks
speak, and a grant it reaches refuses quietly with the Tab hint whose promise the next Tab keeps (Claude reviews of
72ebe387242, SHOULD-1 and NIT-3, and of bbbb8729d75, NIT-2 and NIT-3). Without Blender: C's calls are recorded."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import grant_guard, grant_hints  # noqa: E402

WINDOW = SimpleNamespace(as_pointer=lambda: 7, session_uid=7)
REGION = SimpleNamespace(x=100, y=50, width=400, height=300, type='WINDOW', as_pointer=lambda: 9, session_uid=9)
actions = None


class StandInBpy(unittest.TestCase):
    """The page's modules import ``bpy``: each test imports them on a stand-in, and every module imported then is
    dropped again afterwards (``patch.dict`` restores ``sys.modules``), so no later test sees it."""

    def setUp(self):
        global actions
        from angelo_agent import ui_text
        stub = MagicMock()
        stub.types.Operator = object
        stub.app.handlers.persistent = lambda fn: fn
        stub.app.translations.pgettext_iface = lambda msg, *_a, **_k: msg
        names = ("bpy", "bpy.props", "bpy.types", "bpy.app", "bpy.app.handlers", "bpy.utils", "bpy_extras", "gpu",
                 "blf", "mathutils")
        real_blender = isinstance(getattr(sys.modules.get("bpy"), "app", None), tuple)
        package = sys.modules["angelo_agent"]
        before = set(sys.modules)
        reloadable = ("providers_sheet", "providers_page_host", "providers_page_actions")
        saved = {name: getattr(package, name) for name in reloadable if hasattr(package, name)}
        overrides = {name: (stub.types if name == "bpy.types" else stub.app.handlers if name == "bpy.app.handlers"
                            else stub.app if name == "bpy.app" else stub)
                     for name in names} if not real_blender else {}
        patcher = patch.dict(sys.modules, overrides)
        patcher.start()
        self.addCleanup(patcher.stop)
        text_cache = patch.dict(ui_text._pgettext, clear=True)
        text_cache.start()
        self.addCleanup(text_cache.stop)
        if not real_blender:
            for name in reloadable:
                sys.modules.pop("angelo_agent." + name, None)

        def forget():   # Runs first (cleanups run last-in first-out): restore the package's attributes too.
            for name in set(sys.modules) - before:
                if name.startswith("angelo_agent.") and name.count(".") == 1 and hasattr(package, name[13:]):
                    delattr(package, name[13:])
            for name, value in saved.items():
                setattr(package, name, value)
        self.addCleanup(forget)
        actions = importlib.import_module("angelo_agent.providers_page_actions")


class MenuMarkTests(StandInBpy):
    def test_every_draw_tells_c_whether_the_persons_menu_is_the_open_popover(self):
        said = []
        plan = SimpleNamespace(hits=[])
        with patch.object(grant_guard, "canvas_regions", lambda *a, **k: said.append(k.get("popover"))), \
                patch.object(actions, "sheet_focus", lambda sheet, ui: ("", None)):
            for menu, sheet in ((None, None), (SimpleNamespace(hits=[]), None), (None, SimpleNamespace(hits=[])),
                                (SimpleNamespace(hits=[]), SimpleNamespace(hits=[]))):
                actions.register(WINDOW, REGION, plan, menu, sheet, SimpleNamespace(focus=None))
        self.assertEqual(said, [False, True, False, False], "a sheet over the page is never the menu's popover")

    def test_a_closing_menu_closes_cs_mark_at_once(self):
        closed = []
        with patch.object(actions, "close_menu", closed.append):
            opened = actions.next_menu(None, "a", WINDOW)
            self.assertEqual((opened["id"], closed), ("a", []))
            self.assertEqual(actions.next_menu(opened, "b", WINDOW)["id"], "b", "another record's menu")
            self.assertEqual(closed, [])
            self.assertIsNone(actions.next_menu(opened, None, WINDOW), "closed (Replace key… opens a sheet)")
            self.assertIsNone(actions.next_menu(opened, "a", WINDOW), "its own ⋯ again: closed")
        self.assertEqual(closed, [WINDOW, WINDOW])

    def test_close_menu_tells_c_and_never_for_a_script(self):
        from angelo_agent import grant_authority
        told = []
        guard = SimpleNamespace(close_surface=lambda *args: told.append(args))
        with patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", guard), \
                patch.object(grant_guard, "script_running", lambda: False):
            actions.close_menu(WINDOW)
        self.assertEqual(told, [(7, "providers")])
        with patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", guard), \
                patch.object(grant_guard, "script_running", lambda: True):
            actions.close_menu(WINDOW)
        self.assertEqual(told, [(7, "providers")], "an agent's script never closes the person's mark")

    def test_a_sheet_opened_closes_the_menu(self):
        host = importlib.import_module("angelo_agent.providers_page_host")
        closed = []
        card = SimpleNamespace(opened=lambda h: None, closed=lambda why: None)
        with patch.object(host, "_open_menu", closed.append), patch.object(host, "_sheet", None), \
                patch.object(host.preferences_ui, "redraw", lambda: None):
            host.open_sheet(card)
        self.assertEqual(closed, [None], "an operator's sheet (endpoints, personal endpoints) closes it too")

    def test_register_does_not_hash_hits_for_keep_visible_when_no_promise_is_pending(self):
        """r14 SHOULD 3: scrolling/redrawing with no pending Tab promise must not hash hits a second time."""
        from angelo_agent import grant_focus
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        hits = [((0, 0, 40, 20), "cancel", None), ((0, 30, 80, 20), "field", "name"),
                ((0, 60, 80, 20), "submit", None)]
        sheet = SimpleNamespace(hits=hits)
        hashed = []
        real_digest = grant_guard.value_digest

        def spy_digest(value):
            hashed.append(value)
            return real_digest(value)

        with patch.object(grant_guard, "canvas_regions", lambda *a, **k: None), \
                patch.object(grant_guard, "value_digest", spy_digest), \
                patch.object(actions, "sheet_focus", lambda _sheet, _ui: ("", None)):
            actions.register(WINDOW, REGION, SimpleNamespace(hits=[]), None, sheet, SimpleNamespace(focus=None))
            self.assertEqual(hashed, [], "no promise pending: zero value_digest calls before canvas_regions")
            grant_focus.promise(WINDOW, "providers", "sheet.submit", real_digest(None))
            hashed.clear()
            actions.register(WINDOW, REGION, SimpleNamespace(hits=[]), None, sheet, SimpleNamespace(focus=None))
            self.assertEqual(hashed, [None], "only the promised action's hit value is hashed")


class SheetDefaultTests(StandInBpy):
    PLAN = SimpleNamespace(hits=[((20, 30, 80, 24), "submit", None), ((120, 30, 80, 24), "cancel", None)])

    def run_default(self, act, rtl=False):
        shown, ran = [], []

        def ticketed(prefix, action, value, function, *args):
            ran.append((prefix, action, value) + args[:2])
            return function(*args)
        card = SimpleNamespace(default_action="submit", act=act)
        area = SimpleNamespace(regions=[REGION])
        with patch.object(grant_hints, "shown", lambda spot, promise=None: shown.append((spot, promise))), \
                patch.object(grant_guard, "ticketed", ticketed), patch.object(actions, "is_rtl", lambda: rtl):
            actions.sheet_default(WINDOW, area, self.PLAN, card, "host")
        return ran, shown

    def test_the_sheets_own_checks_speak_and_no_hint_shows(self):
        said = []
        ran, shown = self.run_default(lambda action, value, host: said.append("Enter an API key"))
        self.assertEqual((ran, said, shown), ([("sheet.", "", None, "submit", None)], ["Enter an API key"], []))

    def test_a_grant_the_default_reaches_refuses_quietly_with_the_tab_hint_and_promise(self):
        def refused(action, value, host):
            grant_hints._answering.refused = True   # What a guarded operator does under answer_at.
        _ran, shown = self.run_default(refused)
        self.assertEqual(shown, [((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers", "sheet.submit", None))])
        _ran, shown = self.run_default(refused, rtl=True)
        self.assertEqual(shown[0][0], (7, 400, 80, 80, 24, "tab"), "mirrored in a right-to-left language")

    def test_the_promise_is_the_ring_the_sheets_next_tab_takes(self):
        from angelo_agent import canvas_focus, grant_focus
        card = SimpleNamespace(default_action="submit")
        ring = actions.default_ring(card, self.PLAN)
        self.assertEqual(ring, ("sheet.submit", None))
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        with patch.object(grant_hints, "show", lambda spot: None):
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers") + ring)
        self.assertTrue(canvas_focus.tab_retakes(WINDOW, "providers", None, ring))
        self.assertIsNone(actions.default_ring(card, SimpleNamespace(hits=[])), "not drawn: no ring")


class ConnectionSheetProtectionTests(StandInBpy):
    """Real ConnectionSheet under Preferences' sheet_default, card_host, and sheet close/replace (r10 MUST-1, MUST-2,
    SHOULD-1)."""

    PLAN = SimpleNamespace(hits=[((20, 30, 80, 24), "submit", None), ((120, 30, 80, 24), "cancel", None)],
                           focus_order=[("field", "key"), ("submit", None), ("cancel", None)],
                           hit_actions=lambda: {"submit", "cancel"})

    @staticmethod
    def _event(kind, value='PRESS'):
        return SimpleNamespace(type=kind, value=value, shift=False, ctrl=False, oskey=False, alt=False, unicode="")

    @staticmethod
    def _stub_card():
        return SimpleNamespace(default_action="submit", opened=lambda h: None, closed=lambda why: None)

    def _sheet_plan(self, focus_order=(("cancel", None), ("submit", None))):
        from angelo_agent import card_kit as kit
        return kit.Plan(card=(0, 0, 400, 300), hits=list(self.PLAN.hits), focus_order=list(focus_order))

    def make_sheet(self, new_connection=None, *, provider="OPENAI", method="API_KEY", reuse_existing=None,
                   connection_signin=None):
        import tempfile
        import angelo_agent
        from angelo_agent import api_connections, connections, grant_focus, provider_registry, saved_keys_ui
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        store = connections.ConnectionStore(scratch.name)
        fake_ui = SimpleNamespace(
            connections=lambda: store,
            methods=provider_registry.methods,
            spec_for=provider_registry.spec_for,
            clean_key=api_connections.clean_key, shown=str,
            connection_status=lambda record: "Checking", connection_ready=lambda record: False,
            _api_connections=SimpleNamespace(running=set()), _authentication=SimpleNamespace(running=set(), status={}),
        )
        stubs = {"angelo_agent.ui": fake_ui,
                 "angelo_agent.saved_keys_ui": SimpleNamespace(is_remembered=lambda _i: True, available=lambda: True,
                                                               TEXT=saved_keys_ui.TEXT),
                 "angelo_agent.connection_access": SimpleNamespace(personal_refusal_now=lambda _group=None: None)}
        for patcher in (patch.dict(sys.modules, stubs),
                        patch.multiple(angelo_agent, create=True, **{k.split(".")[1]: v for k, v in stubs.items()})):
            patcher.start()
            self.addCleanup(patcher.stop)
        providers_sheet = importlib.import_module("angelo_agent.providers_sheet")
        providers_sheet.bpy.context.window_manager.clipboard = "sk-test-valid-key-1234"
        if new_connection is not None:
            providers_sheet.bpy.ops.angelo.new_connection = new_connection
        if connection_signin is not None:
            providers_sheet.bpy.ops.angelo.connection_signin = connection_signin
        sheet = providers_sheet.ConnectionSheet(group="CODING", provider=provider, method=method,
                                                reuse_existing=reuse_existing)
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None, after=lambda s, fn: None)
        return providers_sheet, sheet, host, store

    def test_unfocused_return_after_paste_keeps_key_and_retries_after_tab(self):
        from angelo_agent import canvas_focus
        captured = []

        def refused_new_connection(*_args, **kwargs):
            captured.append(("refused", kwargs["api_key"]))
            self.assertTrue(grant_hints.refused("angelo.new_connection"))
            return {'CANCELLED'}

        _mod, sheet, host, store = self.make_sheet(refused_new_connection)
        sheet.act("paste", "key", host)
        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234")
        self.assertFalse(sheet.key.editing, "Paste fills the field without starting text editing")

        shown = []
        area = SimpleNamespace(regions=[REGION])
        with patch.object(grant_hints, "show", lambda spot: shown.append(spot)), \
                patch.object(actions, "is_rtl", lambda: False):
            actions.sheet_default(WINDOW, area, self.PLAN, sheet, host)

        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234", "declined save must keep the unsaved key")
        self.assertIsNone(sheet.status, "no save error alongside the Tab hint")
        self.assertEqual(shown, [(7, 120, 80, 80, 24, "tab")])
        ring = actions.default_ring(sheet, self.PLAN)
        self.assertTrue(canvas_focus.tab_retakes(WINDOW, "providers", None, ring), "Tab takes Connect")

        def admitted_new_connection(*_args, **kwargs):
            captured.append(("admitted", kwargs["api_key"]))
            store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                      kwargs.get("model", ""), group=kwargs["group"])
            return {'FINISHED'}

        _mod.bpy.ops.angelo.new_connection = admitted_new_connection
        sheet.act("submit", None, host)
        self.assertEqual(captured[-1], ("admitted", "sk-test-valid-key-1234"), "Tab then Return saves the original key")
        self.assertEqual(sheet.key.text, "", "wiped once admitted and saved")
        self.assertEqual(len(store.records), 1)

    def test_unarmed_click_and_lost_focus_return_also_keep_unsaved_key(self):
        def refused_new_connection(*_args, **_kwargs):
            self.assertTrue(grant_hints.refused("angelo.new_connection"))
            return {'CANCELLED'}

        _mod, sheet, host, _records = self.make_sheet(refused_new_connection)
        sheet.act("paste", "key", host)
        shown = []
        with patch.object(grant_hints, "show", shown.append), \
                patch.object(grant_hints, "take", lambda _id, _d: (7, 120, 80, 80, 24)):
            grant_hints.answer("sheet.submit", "", sheet.act, "submit", None, host)
        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234", "unarmed click refusal keeps the unsaved key")
        self.assertIsNone(sheet.status, "no save error alongside the click hint")
        self.assertEqual(shown, [(7, 120, 80, 80, 24)])

        sheet.key.editing = True
        ret = SimpleNamespace(type='RET', value='PRESS', shift=False, ctrl=False, oskey=False, alt=False, unicode="")
        with patch.object(grant_hints, "show", shown.append), \
                patch.object(grant_hints, "focus_lost", lambda *_a, **_k: (7, 120, 80, 80, 24)):
            grant_hints.key_answer(WINDOW, "providers", "sheet.field", "key", sheet.key_event, ret, host, hint=None)
        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234", "lost-focus Return in field keeps the unsaved key")
        self.assertIsNone(sheet.status, "no save error alongside the field click hint")
        self.assertEqual(len(shown), 2)

    def test_unfocused_return_still_validates_empty_and_bad_keys(self):
        called = []
        _mod, sheet, host, _records = self.make_sheet(lambda *a, **k: called.append(k) or {'FINISHED'})
        shown = []
        area = SimpleNamespace(regions=[REGION])
        with patch.object(grant_hints, "show", shown.append), patch.object(actions, "is_rtl", lambda: False):
            actions.sheet_default(WINDOW, area, self.PLAN, sheet, host)
        self.assertEqual(called, [])
        self.assertEqual(shown, [])
        self.assertTrue(sheet.key.editing)
        self.assertIsNotNone(sheet.status)
        self.assertIn("Enter an API key", sheet.status[1])

        sheet.key.editing = False
        sheet.key.text = "bad\nkey"
        sheet.status = None
        with patch.object(grant_hints, "show", shown.append), patch.object(actions, "is_rtl", lambda: False):
            actions.sheet_default(WINDOW, area, self.PLAN, sheet, host)
        self.assertEqual(called, [])
        self.assertEqual(shown, [])
        self.assertEqual(sheet.key.text, "bad\nkey")
        self.assertIn("can't be used", sheet.status[1])

    def test_chat_api_key_card_keeps_submit_shielded_and_never_runs_as_default(self):
        from angelo_agent import card_host_input as card_input, card_kit as kit
        providers_sheet, sheet, host, _records = self.make_sheet()
        self.assertIn("submit", providers_sheet.ConnectionSheet.grants)
        self.assertIsNone(card_input.default(sheet), "card_host never treats ConnectionSheet submit as a default")
        sheet.act("paste", "key", host)
        state = SimpleNamespace(card=sheet, window=7, area=9, ui=kit.UiState(), plan=self.PLAN,
                                keyboard=False, arming=None, axis=None)
        acted = []
        ret = SimpleNamespace(type='RET', value='PRESS', shift=False)
        area = SimpleNamespace(tag_redraw=lambda: None)
        card_input.key(ret, state, area, lambda action, value: acted.append((action, value)))
        self.assertEqual(acted, [], "unfocused Return over chat card does not submit")
        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234", "unfocused Return does not wipe the key")
        self.assertFalse(card_input.key_lands(state, ("submit", None)), "submit is armed in card_host")

    def test_closing_or_replacing_a_sheet_expires_the_tab_promise(self):
        from angelo_agent import canvas_focus, grant_focus
        host = importlib.import_module("angelo_agent.providers_page_host")
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        card1, card2, card3 = self._stub_card(), self._stub_card(), self._stub_card()
        with patch.object(host, "_open_menu", lambda _v: None), patch.object(host, "_sheet", None), \
                patch.object(host.preferences_ui, "redraw", lambda: None), \
                patch.object(grant_hints, "show", lambda spot: None):
            host.open_sheet(card1)
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers", "sheet.submit", None))
            host.close_sheet("cancel")
            self.assertNotIn((7, "providers"), grant_focus._promised, "close_sheet itself expires the promise")
            self.assertFalse(canvas_focus.tab_retakes(WINDOW, "providers", None, actions.default_ring(card1, self.PLAN)))
            host.open_sheet(card2)
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers", "sheet.submit", None))
            host.open_sheet(card3)
            self.assertNotIn((7, "providers"), grant_focus._promised, "open_sheet expires replaced sheet's promise")
            self.assertFalse(canvas_focus.tab_retakes(WINDOW, "providers", None, actions.default_ring(card3, self.PLAN)))
            host.close_sheet("done")

    def test_closing_menu_or_card_also_expires_its_tab_promise(self):
        from angelo_agent import canvas_focus, card_host_input as card_input, grant_focus
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        with patch.object(grant_hints, "show", lambda spot: None):
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers", "page.menu_remove", "c1"))
        with patch.object(grant_guard, "script_running", lambda: False):
            actions.close_menu(WINDOW)
        self.assertFalse(canvas_focus.tab_retakes(WINDOW, "providers", None, ("page.menu_remove", "c1")))
        with patch.object(grant_hints, "show", lambda spot: None):
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "card", "card.submit", (1, None)))
        card_input.released(WINDOW, SimpleNamespace(regions=[]))
        self.assertFalse(canvas_focus.tab_retakes(WINDOW, "card", None, ("card.submit", (1, None))))

    def test_tab_from_an_edited_field_never_jumps_back_to_an_earlier_default_promise(self):
        from angelo_agent import card_kit as kit
        host = importlib.import_module("angelo_agent.providers_page_host")
        _mod, sheet, _sheet_host, _records = self.make_sheet()
        plan = self._sheet_plan((("field", "name"), ("field", "key"), ("submit", None)))
        op = object.__new__(host.ANGELO_OT_providers_page_input)
        area = SimpleNamespace(tag_redraw=lambda: None, regions=[REGION])
        sheet.name.editing = True   # User is typing in Name while ui.focus is still None.
        with patch.object(host, "_sheet", sheet), patch.object(host, "_sheet_plan", plan), \
                patch.object(host, "_sheet_keyboard", False), patch.object(host, "_sheet_ui", kit.UiState()), \
                patch.object(grant_hints, "show", lambda spot: None):
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (WINDOW, "providers", "sheet.submit", None))
            op._sheet_event(self._event('TAB'), WINDOW, area, 0, 0)
            self.assertEqual(host._sheet_ui.focus, ("field", "name"))

    def test_tab_then_return_through_sheet_event_saves_retained_key_with_single_use_ticket(self):
        """Codex r11 MUST-1: Tab then Return in _sheet_event must not spend the single-use sheet.submit ticket on a
        no-op card.key_event() call before reaching card.act('submit')."""
        from angelo_agent import card_kit as kit, grant_authority
        host = importlib.import_module("angelo_agent.providers_page_host")
        tickets, scope, grant_calls, saved = set(), [False], [], []

        def take_grant(idname, digest, function, *args, **kwargs):
            grant_calls.append((idname, digest))
            if (idname, digest) not in tickets:
                raise PermissionError("not clicked")
            tickets.remove((idname, digest))
            scope[0] = True
            try:
                return function(*args, **kwargs)
            finally:
                scope[0] = False

        guard = SimpleNamespace(peek=lambda i, d: (i, d) in tickets, grant=take_grant,
                                unarmed=lambda _i, _d: None, focus=lambda *_a: True)

        def guarded_new_connection(*_args, **kwargs):
            if not scope[0]:
                if grant_hints.refused("angelo.new_connection"):
                    return {'CANCELLED'}
                raise RuntimeError("Error: Only your own click in Angelo can do this.")
            store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                      kwargs.get("model", ""), group=kwargs["group"])
            saved.append(kwargs["api_key"])
            return {'FINISHED'}

        _mod, sheet, _sheet_host, store = self.make_sheet(guarded_new_connection)
        sheet.act("paste", "key", _sheet_host)
        op, plan = object.__new__(host.ANGELO_OT_providers_page_input), self._sheet_plan()
        area, shown = SimpleNamespace(tag_redraw=lambda: None, regions=[REGION]), []
        with patch.object(host, "_sheet", sheet), patch.object(host, "_sheet_plan", plan), \
                patch.object(host, "_sheet_keyboard", False), patch.object(host, "_sheet_ui", kit.UiState()), \
                patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", guard), \
                patch.object(grant_hints, "show", shown.append), patch.object(actions, "is_rtl", lambda: False):
            op._sheet_event(self._event('RET'), WINDOW, area, 0, 0)
            self.assertEqual((sheet.key.text, sheet.status, shown),
                             ("sk-test-valid-key-1234", None, [(7, 120, 80, 80, 24, "tab")]))
            op._sheet_event(self._event('TAB'), WINDOW, area, 0, 0)
            self.assertEqual((host._sheet_ui.focus, host._sheet_keyboard), (("submit", None), True))
            tickets.add(("sheet.submit", grant_guard.value_digest(None)))
            op._sheet_event(self._event('RET'), WINDOW, area, 0, 0)
        self.assertEqual(len(grant_calls), 1, "single-use ticket spent once, not wasted on card.key_event")
        self.assertEqual((saved, sheet.key.text), (["sk-test-valid-key-1234"], ""))

    def test_stale_tab_hint_is_dismissed_on_empty_space_click_and_sheet_close_or_replace(self):
        """Codex r11 MUST-2 & r13 SHOULD-2: clicking empty space or closing/replacing the sheet dismisses the visible
        Tab hint immediately alongside its promise (created via public shown() without reading private _owners)."""
        from angelo_agent import card_kit as kit, grant_focus
        host = importlib.import_module("angelo_agent.providers_page_host")
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        redraws = []
        space = type("FakeSpace", (), {"draw_handler_add": classmethod(lambda cls, *a: "h"),
                                       "draw_handler_remove": classmethod(lambda cls, h, rt: None)})
        region = SimpleNamespace(x=100, y=50, width=400, height=300, type='WINDOW', as_pointer=lambda: 9,
                                 session_uid=9, tag_redraw=lambda: redraws.append("region"))
        area = SimpleNamespace(type='PREFERENCES', regions=[region], spaces=SimpleNamespace(active=space()),
                               tag_redraw=lambda: redraws.append("area"))
        window = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, screen=SimpleNamespace(areas=[area]))
        sys.modules["bpy"].context.window_manager.windows = [window]
        grant_hints.unregister()
        self.addCleanup(grant_hints.unregister)

        _mod, sheet, _sheet_host, _store = self.make_sheet(
            lambda *_a, **_k: grant_hints.refused("angelo.new_connection") and {'CANCELLED'})
        sheet.act("paste", "key", _sheet_host)
        op, plan = object.__new__(host.ANGELO_OT_providers_page_input), self._sheet_plan()
        with patch.object(host, "_sheet", sheet), patch.object(host, "_sheet_plan", plan), \
                patch.object(host, "_sheet_keyboard", False), patch.object(host, "_sheet_ui", kit.UiState()), \
                patch.object(actions, "is_rtl", lambda: False):
            op._sheet_event(self._event('RET'), window, area, 0, 0)
            self.assertEqual((grant_hints.showing(), grant_hints._texts.get(9)), ([9], grant_hints.TAB_HINT))
            op._sheet_event(self._event('LEFTMOUSE'), window, area, 5, 5)
            self.assertNotIn((7, "providers"), grant_focus._promised)
            self.assertEqual(grant_hints.showing(), [], "visible Tab hint dismissed on empty-space click")

        card1, card2, card3 = self._stub_card(), self._stub_card(), self._stub_card()
        with patch.object(host, "_open_menu", lambda _v: None), patch.object(host, "_sheet", None), \
                patch.object(host.preferences_ui, "redraw", lambda: None):
            host.open_sheet(card1)
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (window, "providers", "sheet.submit", None))
            self.assertEqual(grant_hints.showing(), [9])
            host.close_sheet("cancel")
            self.assertEqual(grant_hints.showing(), [], "visible Tab hint dismissed on close_sheet")
            host.open_sheet(card2)
            grant_hints.shown((7, 120, 80, 80, 24, "tab"), (window, "providers", "sheet.submit", None))
            self.assertEqual(grant_hints.showing(), [9])
            host.open_sheet(card3)
            self.assertEqual(grant_hints.showing(), [], "visible Tab hint dismissed on sheet replacement")
            host.close_sheet("done")

    def test_docked_preferences_redraw_pruning_closed_floating_window_defers_handler_remove(self):
        """MUST 1 & r14 SHOULD 2/4: AI Providers in docked + floating Preferences windows. Showing the only Tab hint in
        the floating window, closing it, and redrawing the docked editor must clear hint state immediately WITHOUT
        calling draw_handler_remove synchronously during draw; advancing the timer registry to its next tick removes
        the native handler cleanly, and deferred cleanup scheduled from load_pre survives Blender's file-load purge."""
        from angelo_agent import card_kit as kit, grant_authority, grant_focus
        host = importlib.import_module("angelo_agent.providers_page_host")
        grant_focus._promised.clear()
        grant_focus._shown.clear()
        grant_focus._promise_regions.clear()
        host._sheet_regions.clear()
        self.addCleanup(grant_focus._promised.clear)
        self.addCleanup(grant_focus._shown.clear)
        self.addCleanup(grant_focus._promise_regions.clear)
        self.addCleanup(host._sheet_regions.clear)
        removed = []

        class FakeTimers:
            def __init__(self):
                self.now, self.entries = 0.0, {}

            def is_registered(self, fn):
                return fn in self.entries

            def register(self, fn, first_interval=0.0, persistent=False):
                self.entries[fn] = [self.now + float(first_interval), bool(persistent)]

            def unregister(self, fn):
                self.entries.pop(fn, None)

            def on_file_load(self):
                for fn in [fn for fn, (_due, persistent) in self.entries.items() if not persistent]:
                    del self.entries[fn]

            def tick(self, dt=0.0):
                self.now += float(dt)
                ran = []
                for fn, (due, persistent) in list(self.entries.items()):
                    if due <= self.now:
                        del self.entries[fn]
                        ran.append(fn)
                        nxt = fn()
                        if nxt is not None:
                            self.entries[fn] = [self.now + float(nxt), persistent]
                return ran

        timers = FakeTimers()
        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: removed.append((h, rt))),
        })
        reg_dock = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 101,
                                   session_uid=101, tag_redraw=lambda: None)
        area_dock = SimpleNamespace(type='PREFERENCES', regions=[reg_dock], spaces=SimpleNamespace(active=space()),
                                    tag_redraw=lambda: None)
        win_dock = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, screen=SimpleNamespace(areas=[area_dock]))
        reg_flt = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 202,
                                  session_uid=202, tag_redraw=lambda: None)
        area_flt = SimpleNamespace(type='PREFERENCES', regions=[reg_flt], spaces=SimpleNamespace(active=space()),
                                   tag_redraw=lambda: None)
        win_flt = SimpleNamespace(as_pointer=lambda: 8, session_uid=8, screen=SimpleNamespace(areas=[area_flt]))
        fake_app = type("FakeApp", (tuple,), {"timers": timers})()
        wm = SimpleNamespace(windows=[win_dock, win_flt])
        fake_bpy = SimpleNamespace(app=fake_app, context=SimpleNamespace(window_manager=wm))
        guard = SimpleNamespace(consent_regions=lambda *a: None, close_surface=lambda *a: None, focus=lambda *a: False)
        with patch.dict(sys.modules, {"bpy": fake_bpy}), \
                patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", guard):
            grant_hints.unregister()
            try:
                grant_hints.shown((8, 20, 20, 80, 24, "tab"), (win_flt, "providers", "sheet.submit", None))
                self.assertEqual(grant_hints.showing(), [202])
                self.assertEqual(timers.tick(0.0), [], "shown() timer waits HINT_SECONDS")
                wm.windows = [win_dock]   # Close floating Preferences window before hint expires.
                actions.register(win_dock, reg_dock, SimpleNamespace(hits=[]), None, None, kit.UiState())
                self.assertEqual(grant_hints.showing(), [], "closed floating window hint cleared during docked redraw")
                self.assertNotIn((8, "providers"), grant_focus._promised)
                self.assertEqual(removed, [], "draw_handler_remove must never run synchronously inside draw")
                self.assertEqual(timers.tick(0.0), [grant_hints._expire],
                                 "next immediate timer tick removes native handler outside draw")
                self.assertEqual(removed, [("h", 'WINDOW')], "timer tick tears down native draw callback cleanly")

                # Closing a Preferences window also clears its hint via modal cancel() without synchronous remove.
                wm.windows = [win_dock, win_flt]
                grant_hints.shown((8, 20, 20, 80, 24, "tab"), (win_flt, "providers", "sheet.submit", None))
                op = object.__new__(host.ANGELO_OT_providers_page_input)
                op.window = 8
                with patch.object(host.providers_page_model, "hide_art", lambda: None):
                    op.cancel(None)
                self.assertEqual((grant_hints.showing(), len(removed)), ([], 1))
                self.assertEqual(timers.tick(0.0), [grant_hints._expire])
                self.assertEqual(len(removed), 2)

                # Opening a .blend runs _load_pre (closing the sheet) and then purges non-persistent timers.
                card = self._stub_card()
                with patch.object(host, "_open_menu", lambda _v: None), patch.object(host, "_sheet", None), \
                        patch.object(host.preferences_ui, "redraw", lambda: None), patch.object(host, "bpy", fake_bpy):
                    host.open_sheet(card)
                    grant_hints.shown((7, 20, 20, 80, 24, "tab"), (win_dock, "providers", "sheet.submit", None))
                    self.assertEqual(grant_hints.showing(), [101])
                    host._load_pre()
                    self.assertEqual((host._sheet, grant_hints.showing(), len(removed)), (None, [], 2))
                    timers.on_file_load()
                    self.assertEqual(timers.tick(0.0), [grant_hints._expire],
                                     "persistent deferred cleanup survives file load and tears down callback")
                    self.assertEqual(len(removed), 3)
            finally:
                grant_hints.unregister()

    def test_early_mkstemp_enospc_failure_preserves_unsaved_key_and_unbound_sheet_for_retry(self):
        """MUST 2: if mkstemp raises OSError(ENOSPC) before commit, ConnectionStore rolls back, the sheet stays
        unbound and keeps the typed API key intact, and retrying once space returns saves the real key."""
        import errno
        from angelo_agent import connections
        saved_keys = []

        def real_store_new_connection(*_args, **kwargs):
            try:
                store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                          kwargs.get("model", ""), group=kwargs["group"])
            except OSError as error:
                raise RuntimeError("Error: %s" % error) from error
            saved_keys.append(kwargs["api_key"])
            return {'FINISHED'}

        _mod, sheet, host, store = self.make_sheet(real_store_new_connection)
        sheet.act("paste", "key", host)
        with patch.object(connections.tempfile, "mkstemp",
                          side_effect=OSError(errno.ENOSPC, "No space left on device")):
            sheet.act("submit", None, host)
        self.assertEqual(store.records, {}, "store rolled back on pre-commit ENOSPC")
        self.assertEqual((sheet.connection_id, sheet.record_id), ("", ""), "sheet must not bind an uncommitted ID")
        self.assertEqual(sheet.key.text, "sk-test-valid-key-1234", "unsaved API key preserved for retry")
        self.assertEqual(sheet.status[0], "error")

        sheet.act("submit", None, host)
        self.assertEqual(len(store.records), 1)
        self.assertEqual(saved_keys, ["sk-test-valid-key-1234"], "retry saves the real key, never an empty one")
        self.assertEqual(sheet.key.text, "", "wiped only after the save actually committed")

    def test_concurrent_external_add_never_hijacks_sheets_committed_connection_id(self):
        """SHOULD 1: if another Angelo process commits a record to the shared store between sheet open and submit,
        a post-persistence setup error binds ONLY this submission's exact committed ID, never the external one."""
        from angelo_agent import connections
        calls = []

        def setup_failing_new_connection(*_args, **kwargs):
            calls.append(dict(kwargs))
            if not kwargs["connection_id"]:
                store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                          kwargs.get("model", ""), group=kwargs["group"])
                raise RuntimeError("Error: Codex CLI was not found on PATH")
            return {'FINISHED'}

        _mod, sheet, host, store = self.make_sheet(setup_failing_new_connection)
        other_process = connections.ConnectionStore(store.directory)
        external = other_process.add("ANTHROPIC", "API_KEY", "Other Process")
        sheet.act("paste", "key", host)
        sheet.act("submit", None, host)
        self.assertEqual(len(store.records), 2)
        own_id = next(rid for rid in store.records if rid != external["id"])
        self.assertEqual((sheet.connection_id, sheet.record_id), (own_id, own_id))
        self.assertNotEqual(sheet.connection_id, external["id"])
        sheet.act("submit", None, host)
        self.assertEqual(calls[-1]["connection_id"], own_id)

    def test_scrolling_connect_out_of_view_dismisses_tab_hint_and_never_routes_return_to_close(self):
        """MUST 3: in a short Preferences window where Connect scrolls with the form, scrolling Connect out of view
        after unfocused Return dismisses the Tab hint and promise immediately, and resizing/clipping Connect out on
        redraw does too, so a stale hint never directs Tab -> Return onto Close (x)."""
        from angelo_agent import card_kit as kit, grant_focus
        from test_native_notice_cards import FakeView
        host = importlib.import_module("angelo_agent.providers_page_host")
        grant_focus._promised.clear()
        self.addCleanup(grant_focus._promised.clear)
        space = type("FakeSpace", (), {"draw_handler_add": classmethod(lambda cls, *a: "h"),
                                       "draw_handler_remove": classmethod(lambda cls, h, rt: None)})
        region = SimpleNamespace(x=0, y=0, width=900, height=180, type='WINDOW', as_pointer=lambda: 9,
                                 session_uid=9, tag_redraw=lambda: None)
        area = SimpleNamespace(type='PREFERENCES', regions=[region], spaces=SimpleNamespace(active=space()),
                               tag_redraw=lambda: None)
        window = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, screen=SimpleNamespace(areas=[area]),
                                 cursor_set=lambda _c: None)
        sys.modules["bpy"].context.window_manager.windows = [window]
        grant_hints.unregister()
        self.addCleanup(grant_hints.unregister)

        closed = []
        _mod, sheet, _sheet_host, _store = self.make_sheet(
            lambda *_a, **_k: grant_hints.refused("angelo.new_connection") and {'CANCELLED'})
        sheet.advanced = True
        sheet.act("paste", "key", SimpleNamespace(redraw=lambda: None, close=closed.append, after=lambda s, f: None))
        short_h = next(h for h in range(240, 60, -10)
                       if "submit" not in sheet._plan(FakeView(), 900, h, 1.0, kit.UiState()).hit_actions())
        region.height = short_h
        ui_state = kit.UiState()
        plan = sheet._plan(FakeView(), 900, short_h, 1.0, ui_state)
        box = plan.scroll["card"]["rect"]
        wx, wy = box[0] + box[2] / 2, box[1] + box[3] / 2
        wheel_down = SimpleNamespace(type='WHEELDOWNMOUSE', value='PRESS', mouse_prev_y=0, mouse_y=0,
                                     shift=False, ctrl=False, alt=False, oskey=False)
        wheel_up = SimpleNamespace(type='WHEELUPMOUSE', value='PRESS', mouse_prev_y=0, mouse_y=0,
                                   shift=False, ctrl=False, alt=False, oskey=False)
        while kit.turn(plan, ui_state, wheel_down, wx, wy):
            plan = sheet._plan(FakeView(), 900, short_h, 1.0, ui_state)
        self.assertIn("submit", plan.hit_actions())

        op = object.__new__(host.ANGELO_OT_providers_page_input)
        with patch.object(host, "_sheet", sheet), patch.object(host, "_sheet_plan", plan), \
                patch.object(host, "_sheet_keyboard", False), patch.object(host, "_sheet_ui", ui_state), \
                patch.object(host, "close_sheet", lambda how="done", card=None: closed.append(how)), \
                patch.object(actions, "is_rtl", lambda: False):
            # 1) Wheel scroll dismisses Tab hint & promise IMMEDIATELY (before any redraw / register()); Return never hits Close.
            op._sheet_event(self._event('RET'), window, area, 0, 0)
            self.assertEqual(grant_hints.showing(), [9])
            op._sheet_event(wheel_up, window, area, wx, wy)
            self.assertEqual(grant_hints.showing(), [], "wheel event itself clears the Tab hint before any redraw")
            self.assertNotIn((7, "providers"), grant_focus._promised, "promise cleared before redraw")
            plan = sheet._plan(FakeView(), 900, short_h, 1.0, ui_state)
            host._sheet_plan = plan
            for _ in range(50):
                if "submit" not in plan.hit_actions():
                    break
                op._sheet_event(wheel_up, window, area, wx, wy)
                plan = sheet._plan(FakeView(), 900, short_h, 1.0, ui_state)
                host._sheet_plan = plan
            self.assertNotIn("submit", plan.hit_actions())
            actions.register(window, region, SimpleNamespace(hits=[]), None, plan, ui_state)
            op._sheet_event(self._event('RET'), window, area, 0, 0)
            self.assertEqual((closed, sheet.key.text), ([], "sk-test-valid-key-1234"))

            # 2) Redraw clipping Connect out without wheel (e.g. window resize): register() clears hint & promise too.
            while kit.turn(plan, ui_state, wheel_down, wx, wy):
                plan = sheet._plan(FakeView(), 900, short_h, 1.0, ui_state)
            host._sheet_plan = plan
            self.assertIn("submit", plan.hit_actions())
            op._sheet_event(self._event('RET'), window, area, 0, 0)
            self.assertEqual(grant_hints.showing(), [9])
            clipped = sheet._plan(FakeView(), 900, short_h, 1.0, kit.UiState())
            self.assertNotIn("submit", clipped.hit_actions())
            actions.register(window, region, SimpleNamespace(hits=[]), None, clipped, kit.UiState())
            self.assertEqual(grant_hints.showing(), [], "clipping Connect out on redraw clears the Tab hint")
            self.assertNotIn((7, "providers"), grant_focus._promised)

            # 3) With Connect back in view, unfocused Return -> Tab focuses Connect (never Close x).
            op._sheet_event(self._event('RET'), window, area, 0, 0)
            self.assertEqual(grant_hints.showing(), [9])
            op._sheet_event(self._event('TAB'), window, area, 0, 0)
            self.assertEqual(ui_state.focus, ("submit", None))
            self.assertEqual((closed, sheet.key.text), ([], "sk-test-valid-key-1234"))

    def test_retry_after_post_persistence_credential_setup_error_does_not_duplicate_connection(self):
        """Codex r11 MUST-3: if new_connection persists a record and then reports a credential setup error (raising
        RuntimeError via bpy.ops), the sheet binds to the committed record, wipes the key, reports the setup error,
        and retrying updates that record instead of creating a duplicate."""
        calls = []

        def setup_failing_new_connection(*_args, **kwargs):
            calls.append(dict(kwargs))
            if not kwargs["connection_id"]:
                store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                          kwargs.get("model", ""), group=kwargs["group"])
                raise RuntimeError("Error: Codex CLI was not found on PATH")
            return {'FINISHED'}

        _mod, sheet, host, store = self.make_sheet(setup_failing_new_connection)
        sheet.act("paste", "key", host)
        sheet.act("submit", None, host)
        self.assertEqual(len(store.records), 1)
        cid = next(iter(store.records))
        self.assertEqual((sheet.connection_id, sheet.record_id, sheet.key.text), (cid, cid, ""))
        self.assertNotEqual(sheet.status[1], "The connection was not saved")
        self.assertIn("Codex CLI was not found", sheet.status[2])
        sheet.act("submit", None, host)
        self.assertEqual((list(store.records), calls[-1]["connection_id"]), ([cid], cid))

    def test_post_commit_lock_release_error_binds_sheet_and_retry_never_duplicates(self):
        """r14 SHOULD 1: if connections.json replacement and reload succeed and releasing metadata_lock then raises,
        ConnectionSheet still binds the exact committed ID, reports the setup/cleanup error rather than 'not saved',
        and retrying Connect updates that record instead of creating a duplicate."""
        import errno
        from contextlib import contextmanager
        from angelo_agent import connections
        calls = []

        def real_store_new_connection(*_args, **kwargs):
            calls.append(dict(kwargs))
            if not kwargs["connection_id"]:
                try:
                    store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                              kwargs.get("model", ""), group=kwargs["group"])
                except OSError as error:
                    raise RuntimeError("Error: %s" % error) from error
            return {'FINISHED'}

        _mod, sheet, host, store = self.make_sheet(real_store_new_connection)
        real_lock = connections.metadata_lock

        @contextmanager
        def failing_release(directory, name="connections.lock"):
            with real_lock(directory, name):
                yield
            raise OSError(errno.EIO, "Lock release failed after commit")

        sheet.act("paste", "key", host)
        with patch.object(connections, "metadata_lock", failing_release):
            sheet.act("submit", None, host)
        self.assertEqual(len(store.records), 1)
        cid = next(iter(store.records))
        self.assertEqual((sheet.connection_id, sheet.record_id), (cid, cid),
                         "sheet must bind the record committed before lock release failed")
        self.assertEqual(sheet.status[0], "error")
        self.assertNotEqual(sheet.status[1], "The connection was not saved")
        self.assertIn("Lock release failed", sheet.status[2])
        sheet.act("submit", None, host)
        self.assertEqual((list(store.records), calls[-1]["connection_id"]), ([cid], cid),
                         "retrying Connect must reuse the bound ID, never create a duplicate")

    def test_two_preferences_windows_keep_region_owned_sheet_plan_so_tab_return_saves_not_closes(self):
        """r14 MUST: AI Providers open in a tall docked editor and a short floating window whose sheet clips Connect.
        Paste a key, show the Tab hint in the docked editor, redraw BOTH windows with the floating window drawing LAST
        (wm_draw.cc:1852), then send Tab -> Return to the docked editor. Input must use the docked region's own plan,
        focus Connect, and save the key — never move to header Close (x) and wipe the unsaved key."""
        import angelo_guard_twin as twin
        from angelo_agent import card_kit as kit, grant_authority, grant_focus
        from test_native_notice_cards import FakeView
        host = importlib.import_module("angelo_agent.providers_page_host")
        twin.strict_for(self)
        twin.reset()
        self.addCleanup(twin.reset)
        grant_focus._promised.clear()
        grant_focus._shown.clear()
        grant_focus._promise_regions.clear()
        host._sheet_regions.clear()
        self.addCleanup(grant_focus._promised.clear)
        self.addCleanup(grant_focus._shown.clear)
        self.addCleanup(grant_focus._promise_regions.clear)
        self.addCleanup(host._sheet_regions.clear)
        grant_hints.unregister()
        self.addCleanup(grant_hints.unregister)

        closed, saved_keys = [], []

        def guarded_new_connection(*_args, **kwargs):
            if not twin.admitted("angelo.new_connection"):
                if grant_hints.refused("angelo.new_connection"):
                    return {'CANCELLED'}
                raise RuntimeError("Error: " + grant_guard.NOT_YOURS)
            store.add(kwargs["provider"], kwargs["method"], kwargs.get("connection_name", ""),
                      kwargs.get("model", ""), group=kwargs["group"])
            saved_keys.append(kwargs["api_key"])
            return {'FINISHED'}

        _mod, sheet, _sheet_host, store = self.make_sheet(guarded_new_connection)
        sheet.advanced = True
        sheet.act("paste", "key", SimpleNamespace(redraw=lambda: None, close=closed.append, after=lambda s, f: None))
        short_h = next(h for h in range(240, 60, -10)
                       if "submit" not in sheet._plan(FakeView(), 900, h, 1.0, kit.UiState()).hit_actions())
        tall_h = 760
        self.assertIn("submit", sheet._plan(FakeView(), 900, tall_h, 1.0, kit.UiState()).hit_actions())

        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: None),
        })
        reg_dock = SimpleNamespace(x=0, y=0, width=900, height=tall_h, type='WINDOW', as_pointer=lambda: 101,
                                   session_uid=101, tag_redraw=lambda: None)
        area_dock = SimpleNamespace(type='PREFERENCES', regions=[reg_dock], spaces=SimpleNamespace(active=space()),
                                    tag_redraw=lambda: None)
        win_dock = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, screen=SimpleNamespace(areas=[area_dock]),
                                   cursor_set=lambda _c: None)
        reg_flt = SimpleNamespace(x=0, y=0, width=900, height=short_h, type='WINDOW', as_pointer=lambda: 202,
                                  session_uid=202, tag_redraw=lambda: None)
        area_flt = SimpleNamespace(type='PREFERENCES', regions=[reg_flt], spaces=SimpleNamespace(active=space()),
                                   tag_redraw=lambda: None)
        win_flt = SimpleNamespace(as_pointer=lambda: 8, session_uid=8, screen=SimpleNamespace(areas=[area_flt]),
                                  cursor_set=lambda _c: None)
        fake_bpy = sys.modules["bpy"]
        fake_bpy.context.window_manager.windows = [win_dock, win_flt]
        fake_bpy.context.preferences.system.ui_scale = 1.0
        page_plan = SimpleNamespace(card=(0, 0, 900, 400), hits=[], animated=False)
        op = object.__new__(host.ANGELO_OT_providers_page_input)

        def draw_window(window, region):
            fake_bpy.context.window = window
            fake_bpy.context.region = region
            host._draw_themed()

        from angelo_agent import card_draw, card_tips
        with patch.object(host, "_open_menu", lambda _v: None), patch.object(host, "_sheet", None), \
                patch.object(host, "_menu", None), patch.object(host.preferences_ui, "redraw", lambda: None), \
                patch.object(host.preferences_ui, "is_selected", lambda: True), \
                patch.object(host, "_top", lambda _r: 0.0), \
                patch.object(host, "_plan", lambda *_a: (page_plan, {})), \
                patch.object(host, "_follow_jump", lambda *_a: None), \
                patch.object(host, "_remember", lambda *_a: None), \
                patch.object(host, "_canvas_view", FakeView), \
                patch.object(host, "_menu_plan", lambda *_a: None), \
                patch.object(host.providers_page_draw, "draw", lambda *_a: None), \
                patch.object(card_draw, "draw", lambda *_a: None), \
                patch.object(card_tips, "draw", lambda *_a: None), \
                patch.object(host, "close_sheet", lambda how="done", card=None: closed.append(how)), \
                patch.object(grant_authority, "available", lambda: True), \
                patch.object(grant_authority, "GUARD", twin), \
                patch.object(actions, "is_rtl", lambda: False):
            host.open_sheet(sheet)
            closed.clear()
            # Draw short floating window then tall docked editor so docked editor shows the Tab hint on Return.
            draw_window(win_flt, reg_flt)
            draw_window(win_dock, reg_dock)

            # Unfocused Return in the tall docked editor shows the Tab hint on Connect without wiping the key.
            op._sheet_event(self._event('RET'), win_dock, area_dock, 0, 0)
            self.assertEqual((grant_hints.showing(), sheet.key.text, closed), ([101], "sk-test-valid-key-1234", []))

            # Submitting redraws both windows; floating window draws LAST and clips Connect.
            draw_window(win_dock, reg_dock)
            draw_window(win_flt, reg_flt)
            self.assertEqual(grant_hints.showing(), [101], "docked hint stays while Connect is drawn in docked window")
            self.assertIn((7, "providers"), grant_focus._promised)

            # Tab in the docked editor must use the docked plan (focus Connect, NOT header Close x).
            op._sheet_event(self._event('TAB'), win_dock, area_dock, 0, 0)
            self.assertEqual(grant_hints.showing(), [])
            self.assertEqual(host._sheet_regions[101]["ui"].focus, ("submit", None))
            self.assertFalse(host._sheet_regions[202]["keyboard"])

            # Redraw both windows again (floating LAST), then Return in the docked editor with its Connect ticket.
            draw_window(win_dock, reg_dock)
            draw_window(win_flt, reg_flt)
            self.assertEqual(host._sheet_regions[101]["ui"].focus, ("submit", None))
            self.assertIsNone(host._sheet_regions[202]["ui"].focus)
            twin.press("sheet.submit", grant_guard.value_digest(None))
            op._sheet_event(self._event('RET'), win_dock, area_dock, 0, 0)

        self.assertEqual(closed, [], "hinted Tab -> Return must never route to header Close (x)")
        self.assertEqual((saved_keys, sheet.key.text), (["sk-test-valid-key-1234"], ""),
                         "Tab -> Return must submit Connect and save the retained API key")
        self.assertEqual(len(store.records), 1)

    def test_retry_after_subscription_setup_error_invokes_signin_for_same_connection_id(self):
        """MUST 4 & r14 NIT: adding a Claude subscription before Claude Code is installed commits the record and leaves
        Connect enabled; after installing the runtime, retrying Connect through the ticketed sheet input passes real
        grant_guard admission for both new_connection and connection_signin (with angelo_guard_twin strict), starts
        sign-in for that exact same connection_id without duplicating, and normal Edit Save never triggers sign-in."""
        import ast
        import angelo_guard_twin as twin
        from angelo_agent import card_kit as kit, grant_authority, provider_registry
        page_host = importlib.import_module("angelo_agent.providers_page_host")
        ui_path = ROOT / "scripts/addons_core/angelo_agent/ui.py"
        tree = ast.parse(ui_path.read_text(encoding="utf-8"))
        op_nodes = [n for n in tree.body if isinstance(n, ast.ClassDef)
                    and n.name in {"ANGELO_OT_new_connection", "ANGELO_OT_connection_signin"}]
        runtime_installed = [False]
        signin_starts, signin_op_calls = [], []

        class FakeAuth:
            def __init__(self):
                self.running = set()
                self.status = {}

            def start(self, mode, settings, state_dir, login=False, identity=None, api_key=None):
                if not runtime_installed[0]:
                    raise RuntimeError("Claude Code was not found on PATH")
                signin_starts.append((mode, identity, login))
                self.running.add(identity)
                self.status[identity] = "Complete sign-in in your browser…"

        auth = FakeAuth()
        _mod, sheet, host, store = self.make_sheet(provider="ANTHROPIC", method="SUBSCRIPTION", reuse_existing=False)
        fake_ui = sys.modules["angelo_agent.ui"]
        fake_ui._authentication = auth
        fake_ui.connection_status = lambda r: auth.status.get(r["id"], "Not connected")

        class FakeOp:
            def report(self, level, message):
                self._reports.append((level, message))

        from angelo_agent import connection_form
        op_globals = {
            "Operator": FakeOp, "StringProperty": lambda **_k: "", "EnumProperty": lambda **_k: "",
            "BoolProperty": lambda **_k: False, "GROUPS": (), "CODING": provider_registry.CODING,
            "MODE_BY_CONNECTION": provider_registry.MODE_BY_CONNECTION, "HTTP_MODES": (),
            "connection_form": connection_form,
            "new_connection_providers": None, "new_connection_methods": None,
            "shared_keys_ui": SimpleNamespace(key_source_items=None, chosen_source=lambda *_a: None),
            "saved_keys_ui": sys.modules["angelo_agent.saved_keys_ui"],
            "report_refusal": lambda _op: None, "connections": lambda: store,
            "spec_for": provider_registry.spec_for, "methods": provider_registry.methods,
            "uses_key": provider_registry.uses_key, "is_native_signin": provider_registry.is_native_signin,
            "migrate_model": lambda m, _mode: m,
            "is_coding": lambda r: r["group"] == provider_registry.CODING,
            "runtime_kind": lambda mode: "claude" if "claude" in mode else "codex",
            "preferences": lambda: None, "preferences_ui": SimpleNamespace(redraw=lambda: None),
            "connection_in_use": lambda _id: False,
            "connection_settings": lambda mode, record: {"connection_id": record["id"]},
            "state_directory": lambda: str(store.directory), "_authentication": auth,
            "_controllers": {}, "_memory_keys": {}, "_api_connections": SimpleNamespace(start=lambda *a: None),
            "Text": lambda s: s, "n_": lambda s: s, "rpt_": lambda s: s, "error_message": str,
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=op_nodes, type_ignores=[])), str(ui_path), "exec"),
             op_globals)
        saved_registry = dict(grant_guard.REGISTRY)
        self.addCleanup(lambda: (grant_guard.REGISTRY.clear(), grant_guard.REGISTRY.update(saved_registry)))
        twin.strict_for(self)
        twin.reset()
        self.addCleanup(twin.reset)
        with patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", twin):
            grant_guard.guard(op_globals["ANGELO_OT_new_connection"], op_globals["ANGELO_OT_connection_signin"])

        def run_new_connection(_how='EXEC_DEFAULT', **kwargs):
            op = op_globals["ANGELO_OT_new_connection"]()
            op._reports = []
            defaults = {"connection_id": "", "group": "CODING", "provider": "ANTHROPIC", "method": "SUBSCRIPTION",
                        "connection_name": "", "api_key": "", "remember_key": True, "model": "",
                        "reuse_existing": False, "extended_context_1m": False, "runtime_path": ""}
            defaults.update(kwargs)
            op.__dict__.update(defaults)
            result = op.execute(SimpleNamespace())
            errors = [msg for lvl, msg in op._reports if 'ERROR' in lvl]
            if errors:
                raise RuntimeError("Error: " + errors[-1])
            return result

        def run_signin(_how='EXEC_DEFAULT', **kwargs):
            signin_op_calls.append(kwargs["connection_id"])
            op = op_globals["ANGELO_OT_connection_signin"]()
            op._reports = []
            op.connection_id = kwargs["connection_id"]
            result = op.execute(SimpleNamespace())
            errors = [msg for lvl, msg in op._reports if 'ERROR' in lvl]
            if errors:
                raise RuntimeError("Error: " + errors[-1])
            return result

        _mod.bpy.ops.angelo.new_connection = run_new_connection
        _mod.bpy.ops.angelo.connection_signin = run_signin
        page_op, plan = object.__new__(page_host.ANGELO_OT_providers_page_input), self._sheet_plan()
        area = SimpleNamespace(tag_redraw=lambda: None, regions=[REGION])
        ui_state = kit.UiState()
        ui_state.focus = ("submit", None)

        def ticketed_return(target_sheet, *, mint_ticket=True):
            if mint_ticket:
                twin.press("sheet.submit", grant_guard.value_digest(None))
            with patch.object(page_host, "_sheet", target_sheet), patch.object(page_host, "_sheet_plan", plan), \
                    patch.object(page_host, "_sheet_regions", {}), \
                    patch.object(page_host, "_sheet_keyboard", True), patch.object(page_host, "_sheet_ui", ui_state), \
                    patch.object(page_host.preferences_ui, "redraw", lambda: None):
                page_op._sheet_event(self._event('RET'), WINDOW, area, 0, 0)

        with patch.object(grant_authority, "available", lambda: True), patch.object(grant_authority, "GUARD", twin):
            # 0) Unticketed Connect is refused by grant_guard (no record created, no sign-in started).
            ticketed_return(sheet, mint_ticket=False)
            self.assertEqual((len(store.records), signin_op_calls, signin_starts), (0, [], []))

            # 1) Initial ticketed Connect before Claude Code is installed: commits record, reports missing runtime.
            ticketed_return(sheet)
            self.assertEqual(len(store.records), 1)
            cid = next(iter(store.records))
            self.assertEqual((sheet.connection_id, sheet.record_id, sheet.editing), (cid, cid, False))
            self.assertEqual(sheet.status[0], "error")
            self.assertIn("Claude Code was not found", sheet.status[2])
            self.assertEqual(signin_starts, [])

            # 2) Retrying before installing still keeps the same record and error state (no duplicate).
            ticketed_return(sheet)
            self.assertEqual((len(store.records), signin_op_calls, signin_starts), (1, [cid], []))
            self.assertEqual(sheet.status[0], "error")
            self.assertIn("Claude Code was not found", sheet.status[2])

            # 3) Install runtime: unticketed retry is still refused, then ticketed retry admits BOTH new_connection
            #    and connection_signin under one person grant scope for the exact same connection_id.
            runtime_installed[0] = True
            ticketed_return(sheet, mint_ticket=False)
            self.assertEqual(signin_starts, [], "unticketed retry must be refused by grant_guard")
            ticketed_return(sheet)
            self.assertEqual(len(store.records), 1, "retry must never duplicate the saved subscription")
            self.assertEqual(signin_op_calls[-1], cid)
            self.assertEqual(signin_starts, [("claude_subscription", cid, True)],
                             "retry must pass grant admission and start subscription sign-in for the same ID")
            self.assertEqual(sheet.status[0], "info")
            self.assertTrue(sheet.animated)

            # 4) Normal ticketed Edit -> Save on that subscription must NOT start sign-in.
            signin_op_calls.clear()
            signin_starts.clear()
            auth.running.clear()
            edit_sheet = _mod.ConnectionSheet(connection_id=cid)
            self.assertTrue(edit_sheet.editing)
            edit_sheet.name.text = "Renamed Claude"
            ticketed_return(edit_sheet)
            self.assertEqual((signin_op_calls, signin_starts), ([], []), "Edit Save must not restart sign-in")
            self.assertEqual(store.records[cid]["name"], "Renamed Claude")


if __name__ == "__main__":
    unittest.main()
