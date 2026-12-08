# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's Stop reaches it while a job locks the interface, and nothing else does (``card_host_locked``). No Blender.

The bake check renders its pictures with Lock Interface, and Blender skips a modal handler without ``LOCK_BYPASS``
while the lock holds: the Bake Maps card's Stop did nothing until the picture ended (b6edc4dae33 recheck 3,
bake_maps_job@default; the review of aa21d6542bd). The card host now bypasses the lock and, while it holds, takes
only a press and release on the Stop of a card whose own job runs; every other event passes through."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import card_host_locked as locked  # noqa: E402

STOP = (100, 100, 80, 30)


class Card:
    def __init__(self, running=True):
        self.job = "job-1" if running else None

    def stops_while_locked(self):
        return self.job


def state(card):
    plan = SimpleNamespace(hits=[(STOP, "stop", None), ((300, 100, 80, 30), "close", None)])
    return SimpleNamespace(card=card, plan=plan, window=1, area=2, axis=None, ui=SimpleNamespace(pressed=None),
                           locked_stop=None, drag=None)


class LockedTests(unittest.TestCase):
    def run_events(self, card, events, x=120, y=110, host=None):
        """``events``: (type, value) or (type, value, x) to move the pointer for that event."""
        region = SimpleNamespace(type='WINDOW', x=0, y=0)
        area = SimpleNamespace(as_pointer=lambda: 2, session_uid=2, regions=[region])
        context = SimpleNamespace(window=SimpleNamespace(as_pointer=lambda: 1, session_uid=1))
        acted, results, host = [], [], host or state(card)
        with patch.object(locked.live_windows, "areas", lambda _window: [area]), \
                patch.object(locked.view_overlap, "owns", lambda *_args: True), \
                patch.object(locked.canvas_rtl, "layout_x", lambda value, _axis: value):
            for item in events:
                kind, value, at = (item + (x,))[:3]
                if callable(kind):   # A step between events: the job ends or changes.
                    kind(host)
                    continue
                event = SimpleNamespace(type=kind, value=value, mouse_x=at, mouse_y=y)
                results.append(locked.modal(host, context, event, lambda a, v, s: acted.append((a, v))))
        self.assertIsNone(host.ui.pressed)   # The card's own press is never set under the lock.
        return acted, results

    def test_a_stop_click_on_a_running_job_stops_it(self):
        acted, results = self.run_events(Card(), [('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')])
        self.assertEqual(acted, [("stop", None)])
        self.assertEqual(results, [{'RUNNING_MODAL'}, {'RUNNING_MODAL'}])

    def test_everything_else_passes_through(self):
        for card, events, x in ((Card(running=False), [('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')], 120),
                                (Card(), [('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')], 320),   # Close.
                                (Card(), [('MOUSEMOVE', 'NOTHING'), ('WHEELDOWNMOUSE', 'PRESS'),
                                          ('ESC', 'PRESS'), ('RET', 'PRESS'), ('TIMER', 'NOTHING')], 120),
                                (SimpleNamespace(), [('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')], 120)):
            with self.subTest(events=events, x=x):
                acted, results = self.run_events(card, events, x=x)
                self.assertEqual(acted, [])
                self.assertTrue(all(result == {'PASS_THROUGH'} for result in results), results)

    def test_a_release_without_its_press_does_nothing(self):
        acted, results = self.run_events(Card(), [('LEFTMOUSE', 'RELEASE')])
        self.assertEqual((acted, results), ([], [{'PASS_THROUGH'}]))

    def test_an_abandoned_press_never_stops_on_a_later_click(self):
        # The review of 3ebfb6d2fba: Stop pressed, released elsewhere; then a press elsewhere released over Stop.
        acted, _results = self.run_events(Card(), [('LEFTMOUSE', 'PRESS', 120), ('LEFTMOUSE', 'RELEASE', 320),
                                                   ('LEFTMOUSE', 'PRESS', 320), ('LEFTMOUSE', 'RELEASE', 120)])
        self.assertEqual(acted, [])

    def test_a_job_that_ends_or_changes_between_press_and_release_is_not_stopped(self):
        for step in (lambda host: setattr(host.card, "job", None), lambda host: setattr(host.card, "job", "job-2")):
            with self.subTest(step=step):
                acted, _results = self.run_events(Card(), [('LEFTMOUSE', 'PRESS'), (step, None),
                                                           ('LEFTMOUSE', 'RELEASE')])
                self.assertEqual(acted, [])

    def test_a_release_under_the_lock_ends_a_drag_begun_before_it(self):
        # The review of a428a4e5999: the title bar pressed before a check render, released under its lock; after the
        # lock a move with the button up dragged the card.
        for x in (120, 320, 500):   # Over Stop, over another control, off the card.
            with self.subTest(x=x):
                host = state(Card())
                host.ui.pressed, host.drag = ("drag", None), {"pressed": ("drag", None), "moved": True}
                acted, _results = self.run_events(Card(), [('LEFTMOUSE', 'RELEASE', x)], host=host)
                self.assertEqual((acted, host.drag), ([], None))   # ui.pressed: run_events asserts it is None.

    def test_a_press_under_the_lock_is_forgotten_out_of_it(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/card_host.py").read_text(encoding="utf-8")
        modal = source[source.index("    def modal(self, context, event):"):]
        lock = modal.index("card_host_locked.modal(")
        self.assertIn("if event.type == 'LEFTMOUSE':\n            state.locked_stop = None", modal[lock:lock + 200])

    def test_the_host_bypasses_the_lock_and_checks_it_first(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/card_host.py").read_text(encoding="utf-8")
        host = source[source.index("class ANGELO_OT_card_host("):]
        self.assertIn("bl_options = {'INTERNAL', 'LOCK_BYPASS'}", host)
        modal = host[host.index("    def modal(self, context, event):"):]
        modal = modal[:modal.index("\n    def ", 10)]
        lock = modal.index('getattr(context.window_manager, "is_interface_locked", False)')
        self.assertLess(lock, modal.index("input_policy.overlay_passes"))   # Before any other handling.
        self.assertIn("card_host_locked.modal(", modal[lock:lock + 200])

    def test_only_the_managers_running_bake_job_stops_while_locked(self):
        # Read from the job manager, never the card's last poll (the review of 3ebfb6d2fba).
        import contextlib
        import card_gallery
        with contextlib.ExitStack() as stack:   # The card under the stand-in Blender its module imports.
            card = card_gallery.FACTORIES[("bake_maps_card", "BakeMapsCard")](stack)
            from angelo_agent import job_ui
            card.phase, card.job = "running", "job-1"
            for active, wanted in (({"id": "job-1", "status": "running"}, "job-1"),
                                   ({"id": "job-1", "status": "stopping"}, None),
                                   ({"id": "job-2", "status": "running"}, None), (None, None)):
                with self.subTest(active=active), patch.object(
                        job_ui, "manager", lambda create=True, a=active: SimpleNamespace(active=lambda: a)):
                    self.assertEqual(card.stops_while_locked(), wanted)
            with patch.object(job_ui, "manager", lambda create=True: None):
                self.assertIsNone(card.stops_while_locked())
            card.phase = "stopping"
            with patch.object(job_ui, "manager", lambda create=True: SimpleNamespace(
                    active=lambda: {"id": "job-1", "status": "running"})):
                self.assertIsNone(card.stops_while_locked())


if __name__ == "__main__":
    unittest.main()
