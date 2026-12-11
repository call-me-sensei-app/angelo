# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One Tab takes back the control a Tab hint was shown on, and only that (grant_focus.promise / retakes,
canvas_focus.tab_retakes / take_tab; Claude reviews of 0f143cd8ea6 SHOULD-1 and 50c4356acce MUST-1, SHOULD-A,
SHOULD-B). A focus C merely dropped (an agent's tool call, the window left) never holds Tab back; a field being typed
in has no ring; the promise is spent by the Tab or by any other key on the surface. Without Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_focus, grant_focus, grant_hints, live_windows  # noqa: E402
from angelo_agent.grant_guard import value_digest  # noqa: E402

WINDOW = 7   # The session number grant_focus stores for the window.
W = live_windows.Session(WINDOW)   # How a caller names it: a window key says its kind.
LIVE_W = SimpleNamespace(session_uid=WINDOW, as_pointer=lambda: 0x7000)
A = ((10, 100, 200, 40), "approve", "call")
B = ((10, 50, 200, 40), "review", "call")
HITS = [A, B]


def key(kind, shift=False, value='PRESS'):
    return SimpleNamespace(type=kind, value=value, shift=shift, ctrl=False, oskey=False, alt=False, unicode="")


class PromiseTests(unittest.TestCase):
    def setUp(self):
        grant_focus._promised.clear()
        grant_focus._promise_regions.clear()
        self.addCleanup(grant_focus._promised.clear)
        self.addCleanup(grant_focus._promise_regions.clear)

    def test_only_the_hinted_control_is_taken_back_and_only_once(self):
        grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"))
        self.assertTrue(grant_focus.retakes(W, "chat:1", "canvas.approve", value_digest("call")))
        self.assertFalse(grant_focus.retakes(W, "chat:1", "canvas.approve", value_digest("call")), "spent")

    def test_a_dropped_focus_with_no_hint_never_holds_tab(self):
        self.assertFalse(grant_focus.retakes(W, "chat:1", "canvas.approve", value_digest("call")))

    def test_another_ring_or_a_field_moves_on_and_spends_the_promise(self):
        for ring in (("canvas.review", value_digest("call")), (None, None)):
            with self.subTest(ring=ring):
                grant_focus.promise(W, "card", "card.approve", value_digest("call"))
                self.assertFalse(grant_focus.retakes(W, "card", *ring))
                self.assertFalse(grant_focus.retakes(W, "card", "card.approve", value_digest("call")))

    def test_any_other_key_on_the_surface_spends_it_and_other_surfaces_keep_theirs(self):
        grant_focus.promise(W, "providers", "page.add", value_digest(None))
        grant_focus.promise(W, "card", "card.approve", value_digest("call"))
        self.assertFalse(canvas_focus.tab_retakes(W, "providers", key('DOWN_ARROW'), ("page.add", None)))
        self.assertFalse(canvas_focus.tab_retakes(W, "providers", key('TAB'), ("page.add", None)), "spent")
        self.assertTrue(canvas_focus.tab_retakes(W, "card", key('TAB'), ("card.approve", "call")))

    def test_a_modifier_or_a_release_keeps_it(self):
        grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"))
        for event in (key('LEFT_SHIFT'), key('RET', value='RELEASE')):
            self.assertFalse(canvas_focus.tab_retakes(W, "chat:1", event, ("canvas.approve", "call")))
        self.assertTrue(canvas_focus.tab_retakes(W, "chat:1", key('TAB'), ("canvas.approve", "call")))

    def test_take_tab_answers_then_hands_the_tab_to_c(self):
        grant_focus.promise(W, "card", "card.approve", value_digest("call"))
        with patch.object(canvas_focus, "tab_taken") as taken:
            self.assertTrue(canvas_focus.take_tab(W, "card", ("card.approve", "call")))
            self.assertFalse(canvas_focus.take_tab(W, "card", ("card.approve", "call")), "the next Tab moves")
        self.assertEqual(taken.call_count, 2, "C takes every Tab as the surface's")

    def test_a_tab_hint_shown_promises_and_a_click_hint_does_not(self):
        with patch.object(grant_hints, "show"):
            grant_hints.shown((WINDOW, 1, 2, 3, 4), (W, "studio:1", "studio.focus", "prompt"))
            self.assertFalse(grant_focus.retakes(W, "studio:1", "studio.focus", value_digest("prompt")))
            grant_hints.shown((WINDOW, 1, 2, 3, 4, "tab"), (W, "studio:1", "studio.go", None))
            self.assertTrue(grant_focus.retakes(W, "studio:1", "studio.go", value_digest(None)))

    def test_a_new_key_question_spends_an_old_promise(self):
        grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"))
        grant_focus.spot(W, "chat:1", "canvas.approve", value_digest("call"))   # Return asks C again.
        self.assertFalse(grant_focus.retakes(W, "chat:1", "canvas.approve", value_digest("call")))

    def test_forgetting_a_surface_across_windows_clears_only_that_surface(self):
        grant_focus.promise(W, "providers", "sheet.submit", value_digest(None))
        grant_focus.promise(live_windows.Session(8), "providers", "sheet.submit", value_digest(None))
        grant_focus.promise(W, "card", "card.submit", value_digest((1, None)))
        grant_focus.forget(None, "providers")
        self.assertFalse(grant_focus.retakes(W, "providers", "sheet.submit", value_digest(None)))
        self.assertFalse(grant_focus.retakes(live_windows.Session(8), "providers", "sheet.submit", value_digest(None)))
        self.assertTrue(grant_focus.retakes(W, "card", "card.submit", value_digest((1, None))))

    @staticmethod
    def _fake_hint_bpy(windows):
        class FakeTimers:
            def __init__(self):
                self.now = 0.0
                self.entries = {}   # fn -> [due_time, persistent]

            def is_registered(self, fn):
                return fn in self.entries

            def register(self, fn, first_interval=0.0, persistent=False):
                self.entries[fn] = [self.now + float(first_interval), bool(persistent)]

            def unregister(self, fn):
                self.entries.pop(fn, None)

            def on_file_load(self):
                """Matches Blender's BLI_timer_on_file_load: drops every non-persistent timer."""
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
        fake_app = type("FakeApp", (tuple,), {"timers": timers})()
        wm = SimpleNamespace(windows=list(windows))
        return SimpleNamespace(app=fake_app, context=SimpleNamespace(window_manager=wm)), wm, timers

    def test_invalidating_or_consuming_a_promise_dismisses_only_that_surfaces_visible_hint(self):
        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: None),
        })
        region_a = SimpleNamespace(x=0, y=0, width=100, height=100, type='WINDOW', as_pointer=lambda: 101, session_uid=101,
                                   tag_redraw=lambda: None)
        region_b = SimpleNamespace(x=200, y=0, width=100, height=100, type='WINDOW', as_pointer=lambda: 202, session_uid=202,
                                   tag_redraw=lambda: None)
        area = SimpleNamespace(regions=[region_a, region_b], spaces=SimpleNamespace(active=space()),
                               tag_redraw=lambda: None)
        window = SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW, screen=SimpleNamespace(areas=[area]))
        fake_bpy, _wm, _timers = self._fake_hint_bpy([window])
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            grant_hints.unregister()
            try:
                grant_hints.shown((WINDOW, 10, 10, 40, 20, "tab"), (W, "providers", "sheet.submit", None))
                grant_hints.shown((WINDOW, 210, 10, 40, 20, "tab"), (W, "card", "card.submit", (1, None)))
                self.assertEqual(grant_hints.showing(), [101, 202])
                grant_focus.forget(W, "providers")
                self.assertEqual(grant_hints.showing(), [202], "only providers' visible hint is dismissed")
                self.assertTrue(grant_focus.retakes(W, "card", "card.submit", value_digest((1, None))))
                self.assertEqual(grant_hints.showing(), [], "consuming card's promise dismisses card's visible hint too")
            finally:
                grant_hints.unregister()

    def test_pruning_closed_floating_window_during_draw_defers_draw_handler_remove_to_timer(self):
        """MUST 1 & r14 SHOULD 4: pruning a closed floating window during a docked redraw must clear the hint state
        immediately WITHOUT calling draw_handler_remove synchronously during draw, and advancing the timer registry
        to its next immediate tick (not HINT_SECONDS) must invoke _expire and remove the handler cleanly."""
        removed = []
        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: removed.append((h, rt))),
        })
        reg_dock = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 101, session_uid=101,
                                   tag_redraw=lambda: None)
        area_dock = SimpleNamespace(regions=[reg_dock], spaces=SimpleNamespace(active=space()), tag_redraw=lambda: None)
        win_dock = SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW, screen=SimpleNamespace(areas=[area_dock]))
        reg_flt = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 202, session_uid=202,
                                  tag_redraw=lambda: None)
        area_flt = SimpleNamespace(regions=[reg_flt], spaces=SimpleNamespace(active=space()), tag_redraw=lambda: None)
        win_flt = SimpleNamespace(as_pointer=lambda: 8, session_uid=8, screen=SimpleNamespace(areas=[area_flt]))
        fake_bpy, wm, timers = self._fake_hint_bpy([win_dock, win_flt])
        guard = SimpleNamespace(focus=lambda *args: False)
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            grant_hints.unregister()
            try:
                grant_hints.shown((8, 20, 20, 80, 24, "tab"), (win_flt, "providers", "sheet.submit", None))
                self.assertEqual(grant_hints.showing(), [202])
                self.assertEqual(timers.tick(0.0), [], "shown() timer is not due immediately")
                self.assertEqual(removed, [])
                wm.windows = [win_dock]   # Floating Preferences window closed before the hint expires.
                grant_focus.report(guard, W, "providers", "", "", [], False)   # Docked redraw prunes window 8.
                self.assertEqual(grant_hints.showing(), [], "hint state cleared immediately")
                self.assertNotIn((8, "providers"), grant_focus._promised)
                self.assertEqual(removed, [], "never call draw_handler_remove synchronously inside a draw callback")
                self.assertEqual(timers.tick(0.0), [grant_hints._expire],
                                 "deferred cleanup must run on the very next timer tick, not wait for HINT_SECONDS")
                self.assertFalse(timers.is_registered(grant_hints._expire))
                self.assertEqual(removed, [("h", 'WINDOW')], "timer tick removes native draw handler cleanly")
            finally:
                grant_hints.unregister()

    def test_draw_time_held_focus_and_keep_visible_also_defer_draw_handler_remove(self):
        removed = []
        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: removed.append((h, rt))),
        })
        region = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 101, session_uid=101,
                                 tag_redraw=lambda: None)
        area = SimpleNamespace(regions=[region], spaces=SimpleNamespace(active=space()), tag_redraw=lambda: None)
        window = SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW, screen=SimpleNamespace(areas=[area]))
        fake_bpy, _wm, timers = self._fake_hint_bpy([window])
        digest = value_digest(None)
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            grant_hints.unregister()
            try:
                grant_hints.shown((WINDOW, 20, 20, 80, 24, "tab"), (window, "providers", "sheet.submit", None))
                grant_focus.report(SimpleNamespace(focus=lambda *a: True), W, "providers",
                                   "sheet.submit", digest, [(20, 20, 80, 24, "sheet.submit", digest, False)], False)
                self.assertEqual((grant_hints.showing(), removed), ([], []))
                self.assertEqual(timers.tick(0.0), [grant_hints._expire])
                self.assertEqual(len(removed), 1)

                grant_hints.shown((WINDOW, 20, 20, 80, 24, "tab"), (window, "providers", "sheet.submit", None))
                grant_focus.keep_visible(window, "providers", set())
                self.assertEqual((grant_hints.showing(), len(removed)), ([], 1))
                self.assertNotIn((WINDOW, "providers"), grant_focus._promised)
                self.assertEqual(timers.tick(0.0), [grant_hints._expire])
                self.assertEqual(len(removed), 2)
            finally:
                grant_hints.unregister()

    def test_deferred_cleanup_timer_survives_file_load_and_removes_draw_handler_on_first_tick(self):
        """r14 SHOULD 2: opening a .blend runs load_pre (closing the sheet and scheduling deferred hint cleanup) and
        then Blender drops non-persistent timers (BLI_timer_on_file_load). Cleanup must stay persistent so the first
        timer tick after file load removes the native draw callback."""
        removed = []
        space = type("FakeSpace", (), {
            "draw_handler_add": classmethod(lambda cls, *a: "h"),
            "draw_handler_remove": classmethod(lambda cls, h, rt: removed.append((h, rt))),
        })
        region = SimpleNamespace(x=0, y=0, width=400, height=300, type='WINDOW', as_pointer=lambda: 101, session_uid=101,
                                 tag_redraw=lambda: None)
        area = SimpleNamespace(regions=[region], spaces=SimpleNamespace(active=space()), tag_redraw=lambda: None)
        window = SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW, screen=SimpleNamespace(areas=[area]))
        fake_bpy, _wm, timers = self._fake_hint_bpy([window])
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            grant_hints.unregister()
            try:
                grant_hints.shown((WINDOW, 20, 20, 80, 24, "tab"), (window, "providers", "sheet.submit", None))
                self.assertEqual(grant_hints.showing(), [101])
                grant_focus.forget(None, "providers")   # What load_pre -> close_sheet() calls.
                self.assertEqual((grant_hints.showing(), removed), ([], []))
                timers.on_file_load()   # Blender removes non-persistent timers before the next tick.
                self.assertEqual(timers.tick(0.0), [grant_hints._expire],
                                 "persistent deferred cleanup timer must survive file load")
                self.assertEqual(removed, [("h", 'WINDOW')])
                self.assertFalse(timers.is_registered(grant_hints._expire))
            finally:
                grant_hints.unregister()

    def test_keep_visible_skips_hashing_without_promise_and_hashes_only_promised_action(self):
        """r14 SHOULD 3: keep_visible checks for a promise before traversing hits, and hashes only candidates whose
        action matches the promised control."""
        from angelo_agent import grant_guard
        hits = [((0, 0, 40, 20), "cancel", None), ((0, 30, 80, 20), "field", "name"),
                ((0, 60, 80, 20), "field", "key"), ((0, 90, 80, 20), "submit", None)]
        hashed = []
        real_digest = grant_guard.value_digest

        def spy_digest(value):
            hashed.append(value)
            return real_digest(value)

        with patch.object(grant_guard, "value_digest", spy_digest):
            grant_focus.keep_visible(W, "providers", hits, "sheet.")
            self.assertEqual(hashed, [], "no promise pending: zero digests computed")
            grant_focus.promise(W, "providers", "sheet.submit", real_digest(None))
            grant_focus.keep_visible(W, "providers", hits, "sheet.")
            self.assertEqual(hashed, [None], "only candidates for the promised action are hashed")
            self.assertIn((WINDOW, "providers"), grant_focus._promised)


class ReportTests(unittest.TestCase):
    """What ``grant_focus.report`` does with a promise outstanding (Claude review of bbbb8729d75, NIT-3)."""

    def setUp(self):
        for records in (grant_focus._promised, grant_focus._shown):
            records.clear()
            self.addCleanup(records.clear)

    def report(self, idname, digest, held=True):
        guard = SimpleNamespace(focus=lambda *args: held)
        return grant_focus.report(guard, LIVE_W, "chat:1", idname, digest, [(10, 100, 200, 40, idname, digest, False)],
                                  False)

    def test_c_holding_the_hinted_control_again_spends_its_promise(self):
        grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"))
        self.report("canvas.review", value_digest("call"))
        self.assertIn((WINDOW, "chat:1"), grant_focus._promised, "another control held: the promise stays")
        self.report("canvas.approve", value_digest("call"), held=False)
        self.assertIn((WINDOW, "chat:1"), grant_focus._promised, "the hinted control, not held: it stays")
        self.report("canvas.approve", value_digest("call"))
        self.assertNotIn((WINDOW, "chat:1"), grant_focus._promised, "held again (a click or Tab on it): spent")

    def test_a_closed_windows_records_are_pruned(self):
        grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"))
        grant_focus.promise(live_windows.Session(8), "chat:2", "canvas.approve", value_digest("call"))
        grant_focus._shown[(8, "chat:2")] = ("canvas.approve", value_digest("call"), None, False)
        live = SimpleNamespace(app=(), context=SimpleNamespace(window_manager=SimpleNamespace(
            windows=[SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW)])))
        with patch.dict(sys.modules, {"bpy": live}):
            self.report("canvas.review", value_digest("call"))
        self.assertEqual(set(grant_focus._promised), {(WINDOW, "chat:1")}, "window 8 is gone: its promise too")
        self.assertNotIn((8, "chat:2"), grant_focus._shown)

    def test_forget_closed_skips_region_scan_without_pending_region_promise_and_prunes_through_live_windows(self):
        from angelo_agent import live_windows
        self.addCleanup(grant_focus._promise_regions.clear)
        reg_live = SimpleNamespace(as_pointer=lambda: 101, session_uid=101)
        region_reads = []

        class TrackedArea:
            @property
            def regions(self):
                region_reads.append(True)
                return [reg_live]

        area_live = TrackedArea()
        win_live = SimpleNamespace(as_pointer=lambda: WINDOW, session_uid=WINDOW, screen=SimpleNamespace(areas=[area_live]))
        win_between = SimpleNamespace(as_pointer=lambda: 9, session_uid=9, screen=None)   # Opening/closing: screen is None.
        fake_bpy = SimpleNamespace(app=(), context=SimpleNamespace(
            window_manager=SimpleNamespace(windows=[win_live, win_between])))
        area_calls = []
        real_areas = live_windows.areas

        def spy_areas(window):
            area_calls.append(window.as_pointer())
            return real_areas(window)

        with patch.dict(sys.modules, {"bpy": fake_bpy}), patch.object(live_windows, "areas", spy_areas):
            # 1. No pending region promise: closed window 8 is pruned, window 9 (between screens) is kept,
            #    and neither live_windows.areas nor area.regions is touched (zero per-frame region inventory rebuild).
            grant_focus._shown[(8, "chat:8")] = ("canvas.approve", value_digest("call"), None, False)
            grant_focus._shown[(9, "chat:9")] = ("canvas.approve", value_digest("call"), None, False)
            self.report("canvas.review", value_digest("call"))
            self.assertEqual((area_calls, region_reads), ([], []),
                             "must not rebuild region inventory when no region promise is pending")
            self.assertNotIn((8, "chat:8"), grant_focus._shown)
            self.assertIn((9, "chat:9"), grant_focus._shown, "window between screens stays tracked")

            # 2. Pending region promises present: region inventory IS checked via live_windows.areas;
            #    vanished region 202 on settled window is pruned, live region 101 stays, and screenless
            #    window 9's promise stays until it settles.
            grant_focus.promise(W, "chat:1", "canvas.approve", value_digest("call"), region=101)
            grant_focus.promise(W, "providers", "sheet.submit", value_digest(None), region=202)
            grant_focus.promise(live_windows.Session(9), "providers", "sheet.submit", value_digest(None), region=909)
            self.report("canvas.review", value_digest("call"))
            self.assertEqual(area_calls, [WINDOW, 9], "region promises trigger live_windows.areas scan")
            self.assertEqual(len(region_reads), 1, "region inventory read once when a region promise exists")
            self.assertIn((WINDOW, "chat:1"), grant_focus._promised)
            self.assertIn((WINDOW, "chat:1"), grant_focus._promise_regions)
            self.assertNotIn((WINDOW, "providers"), grant_focus._promised, "vanished region's promise is pruned")
            self.assertNotIn((WINDOW, "providers"), grant_focus._promise_regions)
            self.assertIn((9, "providers"), grant_focus._promised, "screenless window keeps its promise")
            self.assertIn((9, "providers"), grant_focus._promise_regions)


class CanvasTabTests(unittest.TestCase):
    """The chat's and Studio's Tab step (canvas_focus.key)."""

    def test_a_promised_tab_keeps_the_ring_and_the_next_moves_on(self):
        state = {"hits": HITS, "focus": A[1:], "focus_index": 0, "retake_tab": True}
        canvas_focus.key(key('TAB'), state, lambda: None, wrap=True)
        self.assertEqual(state["focus"], A[1:], "taken back where it is")
        canvas_focus.key(key('TAB'), state, lambda: None, wrap=True)
        self.assertEqual(state["focus"], B[1:], "the flag is spent: the next Tab moves on")

    def test_without_a_promise_tab_moves_on_even_on_a_focus_c_dropped(self):
        state = {"hits": HITS, "focus": A[1:], "focus_index": 0, "retake_tab": False}
        canvas_focus.key(key('TAB'), state, lambda: None, wrap=True)
        self.assertEqual(state["focus"], B[1:])

    def test_a_focus_a_draw_moved_moves_on_with_tab_unless_a_hint_promised_it(self):
        state = {"hits": HITS, "focus": A[1:], "focus_index": 0, "focus_followed": True}
        canvas_focus.key(key('TAB'), state, lambda: None, wrap=True)
        self.assertEqual(state["focus"], B[1:], "no hint was shown: as before r5")
        state = {"hits": HITS, "focus": A[1:], "focus_index": 0, "focus_followed": True, "retake_tab": True}
        canvas_focus.key(key('TAB'), state, lambda: None, wrap=True)
        self.assertEqual(state["focus"], A[1:], "Studio's Tab hint on it: taken back")
        self.assertIsNone(state.get("focus_followed"), "and the person's now")


if __name__ == "__main__":
    unittest.main()
