# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden session whose launcher is gone ends even when Angelo's main thread never takes that in.

Break-it delta3 SHOULD-1: a hang after the add-on registered (another add-on's register, an unreachable library, a
load_post handler) left a hidden process nobody owned once the client killed its launcher: the pipe's end waited in
the inbox for a tick that never came. ``headless_window_pipe.watch`` ends it from the pipe's thread after what a living
launcher gives it, unless the main loop took the end or the session is the person's window. Real pipes; the exit is
recorded, never taken.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import queue
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import headless_window, headless_window_pipe as pipe  # noqa: E402


class OrphanTests(unittest.TestCase):
    def setUp(self):
        self.exits = []

    def launcher(self, *messages):
        """A pipe like the launcher's: the session line, ``messages``, then its end (closed, or the launcher gone)."""
        read, write = os.pipe()
        with os.fdopen(write, "w", encoding="utf-8") as out:
            for message in ({"session": "s1"},) + messages:
                out.write(json.dumps(message) + "\n")
        return read

    def read(self, *messages, shown=lambda: False, seconds=0.2, expected="s1"):
        inbox = queue.Queue()
        ended = pipe.read(self.launcher(*messages), expected, inbox, shown, seconds=seconds, exit=self.exits.append)
        return ended, [inbox.get_nowait() for _ in range(inbox.qsize())]

    def test_the_wait_is_what_a_living_launcher_gives(self):
        self.assertEqual(pipe.ORPHAN_SECONDS, headless_window.QUIT_SECONDS + headless_window.TERMINATE_SECONDS)

    def test_a_main_thread_that_never_ticks_is_ended_once_the_launcher_is_gone(self):
        ended, queued = self.read({"close": True})
        self.assertTrue(ended)
        self.assertEqual(self.exits, [pipe.ORPHAN_EXIT])
        self.assertEqual(queued, [{"close": True}, {"pipe_end": True}])

    def test_a_shown_session_is_never_ended_after_its_launcher_lets_go(self):
        """Break-it delta4 SHOULD-A: show writes its line and closes the pipe at once; a main thread busy for longer
        than the watch (a heavy import, a modifier apply) must still come up as the person's window."""
        ended, queued = self.read({"show": True}, seconds=0.05)
        self.assertFalse(ended)
        self.assertEqual(self.exits, [], "no ticks at all, and still never ended")
        self.assertEqual(queued, [{"show": True}, {"pipe_end": True}])
        self.assertEqual(self.read({"decline": "x"}, {"show": True}, seconds=0.05)[0], False)

    def test_an_end_that_hangs_after_the_main_loop_took_it_is_still_ended(self):
        """Break-it delta4 NIT-A: the deadline holds while the session stops and saves; a living launcher would KILL."""
        ended, _ = self.read({"close": True}, seconds=0.2)   # Taken or not: only the session's end stops the clock.
        self.assertTrue(ended)

    def test_the_persons_window_is_never_ended_from_here(self):
        self.assertFalse(pipe.watch(lambda: True, seconds=0.2, exit=self.exits.append))
        became = iter([False, False, True])
        self.assertFalse(pipe.watch(lambda: next(became, True), seconds=5, exit=self.exits.append,
                                    sleep=lambda _s: None, clock=iter(range(100)).__next__))
        self.assertEqual(self.exits, [])

    def test_a_pipe_from_another_launcher_counts_nothing_and_still_ends(self):
        ended, queued = self.read({"show": True}, expected="another", seconds=0.1)
        self.assertEqual(queued, [{"pipe_end": True}], "its messages never count, its show line included")
        self.assertTrue(ended)
        self.assertEqual(self.exits, [pipe.ORPHAN_EXIT])

    def test_the_exit_says_only_what_is_true(self):
        source = Path(pipe.__file__).read_text(encoding="utf-8")
        self.assertIn("only its edits up to its last save are beside the source", source)

    def test_the_app_wires_it(self):
        source = (Path(pipe.__file__).parent / "headless_window_app.py").read_text(encoding="utf-8")
        self.assertIn("target=headless_window_pipe.read", source)


if __name__ == "__main__":
    unittest.main()
