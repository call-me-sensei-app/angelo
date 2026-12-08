# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden-window session's lifecycle under concurrency and hand-over (Codex review of b54b5e18e7b, MUSTs 1-6):
one lifecycle lock on the launcher, ownership read back from the lock record, the person's answer on their launch's
card speaking last for that launch's reveal only, a closed busy launch withdrawing its reveal, the warden that ends
an orphan without the app's Python lock, and the launcher's state folder reaching the app. Contract:
doc/angelo/mcp_headless_window.rst."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import os
import subprocess
import sys
import threading
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_headless_window as base  # noqa: E402  Its fixtures only (Launch, the window helper).
from host_waits import CAP_S, until  # noqa: E402  Every completion wait's cap (test_native_host_waits).
from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import headless_window, headless_window_app, headless_window_warden  # noqa: E402
from angelo_agent.headless_window import HeadlessUnavailable, hidden_environment  # noqa: E402


class LauncherLifecycleTest(unittest.TestCase):
    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_two_opens_at_once_start_one_session_and_share_it(self):
        """MUST 1: tool calls run on threads of their own; two opens of one file start one app, never two that
        overwrite one session's process, pipe and copy."""
        launch = base.Launch()
        window = self.window(launch)
        gate, results, errors = threading.Barrier(2), [], []

        def open_it():
            gate.wait()
            try:
                results.append(window.open(str(self.source)))
            except Exception as error:   # noqa: BLE001
                errors.append(error)
        threads = [threading.Thread(target=open_it) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(CAP_S)
        self.assertEqual(errors, [])
        self.assertEqual(len(launch.children), 1, "one app")
        self.assertEqual(sorted(bool(result.get("reused")) for result in results), [False, True])
        self.assertEqual({result["file"] for result in results}, {str(self.source)})

    def test_the_caps_timer_ends_only_the_session_it_was_started_for(self):
        """MUST 1: a timer of an earlier session never closes the one that replaced it."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        first = window.epoch
        window.timer.cancel()
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        window.open(str(other))
        self.assertNotEqual(window.epoch, first)
        window._expire(first)
        self.assertTrue(window.opened, "the newer session runs on")
        self.assertIsNone(launch.children[-1].poll())
        window._expire(window.epoch)
        self.assertFalse(window.opened)

    def test_a_show_the_app_never_read_is_a_failed_hand_over(self):
        """MUST 1: a show line that couldn't be written never reports the window as the person's."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))

        class Broken:
            def write(self, *_text):
                raise OSError("the pipe broke")
            flush = close = write
        window.pipe.close()   # The real end goes (the stand-in app reads to its end); writes now fail.
        window.pipe = Broken()
        child, alive = launch.children[0], []
        real_wait = child.wait

        def wait(timeout=None):   # Still running when the line failed: its first wait times out.
            if not alive:
                alive.append(timeout)
                raise subprocess.TimeoutExpired("angelo", timeout)
            return real_wait(timeout)
        child.wait = wait
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.show()
        self.assertEqual(caught.exception.code, "handoff_failed")
        self.assertFalse(window.opened)
        self.assertEqual(window.released, [], "never kept as the person's window")
        self.assertIsNotNone(launch.children[0].poll(), "it ended, as a close ends it")

    def test_a_session_the_person_took_over_is_never_reported_or_reused_as_hidden(self):
        """MUST 2: the person's launch revealed it (or they opened another file): the record names no session, so
        the launcher lets it go; a second open of the same file is the ordinary window-running answer."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        self.record(session=None)   # As _become_window marks it.
        self.assertFalse(window.opened)
        self.assertEqual(window.taken_over, self.source)
        self.assertEqual(window.released, [launch.children[0]])
        self.assertIsNone(launch.children[0].poll(), "never ended: the person's window")
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))
        self.assertEqual(caught.exception.code, "window_running")

    def test_a_take_over_is_reported_while_that_window_runs_and_survives_a_refused_open(self):
        """r2 MUST 3: a refused open never clears it, and it ends with the person's window."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        self.record(session=None)
        self.assertFalse(window.opened)
        with self.assertRaises(HeadlessUnavailable):
            window.open(str(self.source))
        self.assertEqual(window.taken_over, self.source, "still the person's window")
        launch.children[0].kill()
        self.assertIsNone(window.taken_over, "gone with that window")

    def test_an_unreadable_record_is_never_a_take_over(self):
        """r2 SHOULD 2: only a readable record naming that very process with no session is the person's."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        (self.root / "state" / "gui.lock").write_text("not json")
        self.assertTrue(window.opened)
        self.assertIsNone(window.taken_over)

    def test_a_call_bound_to_a_session_never_acts_on_the_one_that_replaced_it(self):
        """r2 MUST 2: a close that read file A acts on A or reports the change, never ends B."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        epoch, source = window.ticket()
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        window.open(str(other))   # Replaced A while the close waited.
        self.assertIsNone(window.close(epoch))
        self.assertTrue(window.opened, "B runs on")
        with self.assertRaises(HeadlessUnavailable):
            window.show(epoch)
        with self.assertRaises(HeadlessUnavailable):
            window.decline("0" * 16, epoch)
        self.assertEqual(window.close(window.ticket()[0]), "ended")

    def test_a_tool_close_that_lost_its_session_says_so(self):
        from angelo_agent import external_mcp_hidden
        hidden = base.FakeHidden(opened=True)
        hidden.close = lambda epoch=None: None
        tools = SimpleNamespace(hidden=hidden, state=Path("/state"), client="claude-code")
        with unittest.mock.patch.object(external_mcp_hidden, "policy_refusal", return_value=None):
            reply = external_mcp_hidden.HiddenTools.hidden_tool(tools, "angelo_close_file", {})
        self.assertIn("closed or changed while this call waited", json.dumps(reply))

    def test_a_close_whose_app_came_up_instead_is_not_closed(self):
        """r2 MUST 5: a final save that failed brings the window up; the close says so, never "closed"."""
        launch = base.Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        self.record(session=None)   # _become_window("save_failed") marks it so.
        self.assertEqual(window._end(window._detach()), "kept")
        self.assertEqual(window.released, [launch.children[0]])
        from angelo_agent import external_mcp_hidden
        hidden = base.FakeHidden(opened=True)
        hidden.outcome = "kept"
        tools = SimpleNamespace(hidden=hidden, state=Path("/state"), client="claude-code")
        reply = json.dumps(external_mcp_hidden.HiddenTools.hidden_tool(tools, "angelo_close_file", {}))
        self.assertIn("not_closed", reply)
        self.assertIn("its window is up for the person", reply)

    def test_show_stops_the_warden_first_and_a_failed_show_is_watched_again(self):
        """r2 MUST 1: the hand-over is the launcher's word; a warden that outlived it could end the person's window."""
        launch = base.Launch()
        window = self.window(launch)
        events = []

        class Warden:
            def __init__(self, *args):
                events.append("start")

            def terminate(self):
                events.append("stop")
        window.warden = Warden
        window.open(str(self.source))
        window.pipe.close()

        class Broken:
            def write(self, *_text):
                events.append("show line")
                raise OSError("the pipe broke")
            flush = close = write
        window.pipe = Broken()
        with self.assertRaises(HeadlessUnavailable):
            window.show()
        self.assertEqual(events[:2], ["start", "show line"], "the warden stays while nothing was handed over")
        launch2 = base.Launch()
        good = self.window(launch2)
        events.clear()
        good.warden = Warden
        good.open(str(self.source))
        good.show()
        self.assertEqual(events[:2], ["start", "stop"], "stopped once the app accepted the hand-over")
        self.assertIsNone(good.warden_process)

    def test_an_app_that_exits_before_its_first_line_is_cleaned_up(self):
        """r2 MUST 6: a damaged file can make the app exit during its load; the start fails and its copy goes."""
        launch = base.Launch(answers=False)
        window = self.window(launch)
        real = launch.popen

        def dies(command, **options):
            child = real(command, **options)
            child.code = 1   # Gone before the launcher's first line.
            return child
        launch.popen = dies
        window.popen = dies
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertFalse(window.opened)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"],
                         "its untouched copy is gone")

    def test_the_tools_say_the_person_has_the_window(self):
        from angelo_agent import external_mcp_hidden
        tools = SimpleNamespace(hidden=SimpleNamespace(ticket=lambda starting=False: None,
                                                       taken_over=Path("/f/scene.blend")),
                                state=Path("/state"), client="claude-code")
        for name in ("angelo_file_status", "angelo_show", "angelo_close_file"):
            reply = external_mcp_hidden.HiddenTools.hidden_tool(tools, name, {})
            text = json.dumps(reply)
            self.assertIn("window_running", text, name)
            self.assertIn("their window now", text)

    def test_the_launchers_state_folder_reaches_the_app(self):
        """MUST 6: Copy Setup's ``--state-dir`` is the folder the launcher waits on; the app must use it too."""
        given = hidden_environment({"HOME": "/h"}, "7", "a" * 32, "/f.blend", {}, "codex", Path("/iso/state"))
        self.assertEqual(given["ANGELO_STATE_DIR"], str(Path("/iso/state")))
        found = hidden_environment({"HOME": "/h", "ANGELO_STATE_DIR": "/env"}, "7", "a" * 32, "/f.blend", {}, "codex")
        self.assertEqual(found["ANGELO_STATE_DIR"], "/env", "without --state-dir the app finds it as the launcher did")
        self.assertNotIn("ANGELO_STATE_DIR", hidden_environment({}, "7", "a" * 32, "/f.blend", {}, "codex"))
        launch = base.Launch()
        window = self.window(launch)
        window.state_override = self.root / "state"
        window.open(str(self.source))
        self.assertEqual(launch.children[0].env["ANGELO_STATE_DIR"], str(self.root / "state"))
        server = (ADDON / "external_mcp.py").read_text(encoding="utf-8")
        self.assertIn("server.state_override = state if options.state_dir else None", server)

    def test_a_show_is_promised_only_once_the_app_accepts_it(self):
        """r3 MUST 5: rejected (its end had begun) or undecided, the window is never promised or released."""
        for decision, code in (("rejected", "ending"), (None, "show_pending")):
            with self.subTest(decision=decision):
                self.handover = decision
                launch = base.Launch()
                window = self.window(launch)
                window.open(str(self.source))
                with self.assertRaises(HeadlessUnavailable) as caught:
                    window.show()
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(window.released, [], "never the person's window on the app's say-so it didn't give")
                if decision is None:
                    self.assertTrue(window.opened, "undecided: still this launcher's hidden session")
                else:
                    self.assertFalse(window.opened)
                    self.assertIsNotNone(launch.children[0].poll(), "rejected: it ends as a close ends it")
        self.handover = "accepted"

    def test_close_binds_to_a_start_still_coming_up(self):
        """r3 MUST 2: a close during a slow start cancels it instead of answering no_file."""
        launch = base.Launch(answers=False)
        window = self.window(launch)
        gate = threading.Event()
        window.status = lambda: (gate.wait(CAP_S), None)[1]   # Blender still loading: the endpoint doesn't answer yet.
        self.addCleanup(gate.set)
        results = []
        opener = threading.Thread(target=lambda: results.append(self._open_quietly(window)))
        opener.start()
        until(lambda: window.ticket(starting=True) is not None and window.child is not None,
              what="the start installed and still coming up")
        epoch, _source = window.ticket(starting=True)
        self.assertEqual(window.phase_of(epoch), "starting")
        self.assertIsNone(window.ticket(), "not ready: no show or decline binds to it")
        self.assertEqual(window.close(epoch), "ended")
        gate.set()
        opener.join(CAP_S)
        self.assertEqual(results, ["unavailable"])
        self.assertIsNone(window.ticket(starting=True))

    def _open_quietly(self, window):
        try:
            window.open(str(self.source))
        except HeadlessUnavailable as error:
            return error.code
        return "opened"

    def test_each_attempt_has_its_own_event(self):
        """r3 MUST 1: a superseded start can never wake or mark the attempt that replaced it."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        first = window.ready
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        window.open(str(other))
        self.assertIsNot(window.ready, first, "a new attempt, a new event")
        self.assertTrue(first.is_set(), "the replaced attempt's waiters were woken")
        self.assertEqual(window.phase, "ready")
        epoch = window.epoch
        first.set()   # What a superseded attempt's failure epilogue does to its own event: never this one's state.
        self.assertEqual((window.epoch, window.phase), (epoch, "ready"))

    def test_a_replacing_open_reads_a_take_over_first(self):
        """r3 MUST 4: the person's window is never detached as hidden by an open of another file."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        self.record(session=None)
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(other))
        self.assertEqual(caught.exception.code, "window_running")
        self.assertEqual(window.taken_over, self.source)
        self.assertIsNone(launch.children[0].poll(), "the person's window runs on")

    def test_a_real_launch_starts_the_warden_and_a_stand_in_none(self):
        launch = base.Launch()
        window = self.window(launch)
        self.assertIsNone(window.warden, "a test's stand-in child gets no warden process")
        started = []
        window.warden = lambda *args: started.append(args)
        window.open(str(self.source))
        child, session, state, binary, _platform = started[0]
        self.assertIs(child, launch.children[0])
        self.assertEqual((session, state, binary), (window.session, window.state, "/Apps/Angelo"))
        real = headless_window.HiddenWindow("c", self.root / "s")
        self.assertIs(real.warden, headless_window.start_warden)


class R4Test(unittest.TestCase):
    """Codex review of 75588369fc2."""

    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_an_accepted_hand_over_is_never_force_ended(self):
        """MUST 1: live_session, the one check before every forced end, honours the acceptance until the record
        says the same; the launcher leaves the decision on disk for the app to retire."""
        import tempfile
        from angelo_agent import headless_window_handover as handover, headless_window_lock as lock
        state = Path(tempfile.mkdtemp(prefix="sho-"))
        self.addCleanup(__import__("shutil").rmtree, state, True)
        (state / "gui.lock").write_text(json.dumps({"pid": 7, "start": "t0", "session": "a" * 32}))
        verify = lambda pid, start: True   # noqa: E731
        self.assertTrue(lock.live_session(state, "a" * 32, 7, "/A", is_verified=verify))
        handover.decide({"ending": None}, state, "a" * 32)
        self.assertFalse(lock.live_session(state, "a" * 32, 7, "/A", is_verified=verify), "accepted: no forced end")
        source = (ADDON / "headless_window.py").read_text(encoding="utf-8")
        accepted = source[source.index("if decision == handover.ACCEPTED:"):source.index("elif decision in")]
        self.assertNotIn("forget", accepted, "the launcher never retires an accepted decision")
        app = (ADDON / "headless_window_app.py").read_text(encoding="utf-8")
        self.assertIn("atexit.register(headless_window_handover.forget, state_directory, session())", app,
                      "kept for the app's life (r5 MUST 3, 5): every forced end and the launcher's poll read it")
        become = app[app.index("def _become_window("):app.index("def _loaded(")]
        self.assertNotIn("forget", become)

    def test_a_slow_copy_holds_no_lock(self):
        """MUST 2: status and close answer while a large file is still being copied."""
        launch = base.Launch()
        window = self.window(launch)
        from angelo_agent import hidden_copy
        gate, copying = threading.Event(), threading.Event()
        real = hidden_copy.claim

        def slow(source):
            copying.set()
            gate.wait(CAP_S)
            return real(source)
        results = []
        with unittest.mock.patch.object(hidden_copy, "claim", slow):
            opener = threading.Thread(target=lambda: results.append(window.open(str(self.source))))
            opener.start()
            self.assertTrue(copying.wait(CAP_S))
            epoch, _source = window.ticket(starting=True)   # Answers at once: no lock held through the copy.
            self.assertEqual(window.phase_of(epoch), "starting")
            gate.set()
            opener.join(CAP_S)
        self.assertTrue(results and results[0]["hidden"])

    def test_a_close_before_the_app_claimed_its_record_still_discards_its_copy(self):
        """MUST 3: closed before the app wrote its lock record: it ends with its pipe, and its untouched copy goes."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        (self.root / "state" / "gui.lock").unlink()   # As before the app's register took it.
        self.assertEqual(window.close(), "ended")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"])

    def test_a_rejected_show_whose_final_save_failed_says_its_window_is_up(self):
        """MUST 5: the end that followed a rejected show kept the window up with the unsaved work."""
        self.handover = "rejected"
        self.addCleanup(lambda: setattr(self, "handover", "accepted"))
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        ended = []
        window._end = lambda detached: ended.append(detached["source"]) or "kept"   # Its final save failed meanwhile.
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.show()
        self.assertEqual(caught.exception.code, "not_closed")
        self.assertIn("unsaved work", str(caught.exception))
        self.assertEqual(ended, [self.source])


class R5Test(unittest.TestCase):
    """Codex review of 08a6c51b8bd."""

    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_a_close_during_a_slow_copy_starts_nothing_and_leaves_no_copy(self):
        """MUST 1: the reservation is read again before the app is spawned."""
        launch = base.Launch()
        window = self.window(launch)
        from angelo_agent import hidden_copy
        gate, copying = threading.Event(), threading.Event()
        real = hidden_copy.claim

        def slow(source):
            copying.set()
            gate.wait(CAP_S)
            return real(source)
        errors = []

        def open_it():
            try:
                window.open(str(self.source))
            except HeadlessUnavailable as error:
                errors.append(error.code)
        with unittest.mock.patch.object(hidden_copy, "claim", slow):
            opener = threading.Thread(target=open_it)
            opener.start()
            self.assertTrue(copying.wait(CAP_S))
            epoch, _source = window.ticket(starting=True)
            self.assertEqual(window.close(epoch), "ended", "the reservation is cancelled at once")
            gate.set()
            opener.join(CAP_S)
        self.assertEqual(errors, ["unavailable"])
        self.assertEqual(launch.children, [], "nothing was started for a closed open")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"])

    def test_a_missed_receipt_is_read_back_from_the_record(self):
        """MUST 3: the app accepted and marked its record before the launcher's poll: it is accepted."""
        self.handover = None
        self.addCleanup(lambda: setattr(self, "handover", "accepted"))
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        session = window.session
        self.record(session=None)   # _become_window marked it.
        from angelo_agent import headless_window_handover as handover
        self.assertEqual(window._decision(session), handover.ACCEPTED)

    def test_an_accepted_show_is_reported_as_the_persons_window_while_it_runs(self):
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        window.show()
        self.assertEqual(window.taken_over, self.source)
        launch.children[0].kill()
        self.assertIsNone(window.taken_over)

    def test_a_person_launch_during_an_accepted_show_waits_for_its_reveal(self):
        """MUST 4: an accepted show is a reveal under way for the person's launch, never "can't reach it"."""
        source = (ADDON / "headless_window_lock.py").read_text(encoding="utf-8")
        self.assertIn("sent = accepted or (live() and send(requests.REVEAL))", source)
        self.assertNotIn("revealed if sent else None", source, "the holder is followed however the reveal went")

    def test_an_untouched_copy_goes_when_a_child_ends_late(self):
        """MUST 2: a detached child that runs on, neither this session's nor the person's, is reaped later."""
        from angelo_agent import hidden_copy
        copy, identity = hidden_copy.claim(self.source)
        ended = threading.Event()
        child = SimpleNamespace(wait=lambda timeout=None: ended.wait(CAP_S), pid=4242)
        window = self.window(base.Launch())
        window._reap_later(child, {"working": (copy, identity), "source": self.source})
        reaper = window.reapers[-1]   # Taken before the child ends: independent of the thread's schedule.
        self.assertTrue(Path(copy).exists(), "kept while it runs")
        ended.set()
        reaper.join(CAP_S)
        self.assertFalse(Path(copy).exists(), "gone once it ended, untouched")


class R6Test(unittest.TestCase):
    """Codex review of 15a03d118e6."""

    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_a_take_over_while_it_loads_ends_the_open_as_the_persons_window(self):
        """MUST 3: the person's launch revealed it before it answered: the open says so at once, never "starting"."""
        launch = base.Launch(answers=False)
        window = self.window(launch)
        polled = []

        def status():   # The app took the person's reveal before its endpoint answered as the session.
            polled.append(1)
            if len(polled) == 2:
                self.record(session=None)
            return None
        window.status = status
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))
        self.assertEqual(caught.exception.code, "window_running")
        self.assertEqual(window.taken_over, self.source)
        self.assertIsNone(launch.children[0].poll(), "never ended: the person's window")
        self.assertFalse(window.unclaimed(launch.children[0], False), "never killed as an unclaimed start")

    def test_a_show_whose_app_ended_first_says_it_ended(self):
        """MUST 5: an idle end or a cap finishing before the show was decided: terminal, never pending."""
        self.handover = None
        self.addCleanup(lambda: setattr(self, "handover", "accepted"))
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        child = launch.children[0]
        real_send = type(window)._send

        def send_then_end(message):
            real_send(window, message)
            if message.get("show"):
                child.code = 0   # It quit before its pipe thread read the line.
        window._send = send_then_end
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.show()
        self.assertEqual(caught.exception.code, "ended")

    def test_a_new_open_waits_for_a_session_still_closing(self):
        """MUST 2: one Angelo per state folder: an open never starts while a closed one still saves and quits."""
        launch = base.Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        detached = window._detach()   # A close's waits run outside the lock: still closing.
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(other))
        self.assertEqual(caught.exception.code, "busy")
        self.assertEqual(len(launch.children), 1, "nothing started beside it")
        launch.children[0].quits = True
        window._end(detached)
        self.assertTrue(window.open(str(other))["hidden"], "once it ended, the open goes ahead")

    def test_the_launchers_end_waits_for_an_open_to_clean_up(self):
        """MUST 1: an orderly launcher end lets an open still copying finish its own cleanup."""
        launch = base.Launch()
        window = self.window(launch)
        from angelo_agent import hidden_copy
        gate, copying = threading.Event(), threading.Event()
        real = hidden_copy.claim

        def slow(source):
            copying.set()
            gate.wait(CAP_S)
            return real(source)
        with unittest.mock.patch.object(hidden_copy, "claim", slow):
            opener = threading.Thread(target=lambda: self._quiet(window), daemon=True)
            opener.start()
            self.assertTrue(copying.wait(CAP_S))
            threading.Timer(0.2, gate.set).start()
            window.shutdown(seconds=10)
            self.assertFalse(opener.is_alive(), "the launcher's end waited for the open's cleanup")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"])
        self.assertEqual(launch.children, [])

    def _quiet(self, window):
        try:
            window.open(str(self.source))
        except HeadlessUnavailable:
            pass

    def test_every_successful_open_repeats_the_job_warning(self):
        """SHOULD: a reused or joined open says the app may end with the client, as the first open did."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        window.in_job = True
        reused = window.open(str(self.source))
        self.assertTrue(reused["reused"] and reused["ends_with_app"])
        self.assertEqual(reused["warning"], headless_window.IN_JOB)


class R7Test(unittest.TestCase):
    """Codex review of 2ec8adf5408."""

    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_a_busy_answer_leaves_no_reservation_behind(self):
        """MUST 2: the closing wait fails inside the reservation's cleanup: no stranded "starting", no joiner that
        waits on an event nobody sets."""
        launch = base.Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        detached = window._detach()
        other = self.root / "other.blend"
        other.write_bytes(base.SOURCE_BYTES)
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(other))
        self.assertEqual(caught.exception.code, "busy")
        self.assertIsNone(window.ticket(starting=True), "its reservation went with the refusal")
        self.assertIsNone(window.phase)
        launch.children[0].quits = True
        window._end(detached)

    def test_a_forced_end_and_a_hand_over_exclude_each_other(self):
        """MUST 3: one published decision between processes: the first of a forced end's claim and the app's
        acceptance wins, and the other yields."""
        import tempfile
        from angelo_agent import headless_window_handover as handover
        state = Path(tempfile.mkdtemp(prefix="sho-"))
        self.addCleanup(__import__("shutil").rmtree, state, True)
        self.assertTrue(handover.claim_end(state, "a" * 32), "the end claims it first")
        app = {"ending": None}
        self.assertFalse(handover.decide(app, state, "a" * 32), "a show after it is rejected")
        self.assertEqual(handover.read(state, "a" * 32), handover.ENDING)
        self.assertTrue(handover.decide({"ending": None}, state, "b" * 32), "the show first")
        self.assertFalse(handover.claim_end(state, "b" * 32), "then no forced end holds")
        source = (ADDON / "headless_window_ending.py").read_text(encoding="utf-8")
        self.assertIn("not handover.claim_end(self.state, session)", source)
        lock = (ADDON / "headless_window_lock.py").read_text(encoding="utf-8")
        self.assertIn("elif not self._claim():", lock, "End That Work's END claims first")
        self.assertIn("if not self._claim():", lock, "and its KILL")
        warden = (ADDON / "headless_window_warden.py").read_text(encoding="utf-8")
        self.assertIn("if headless_window_handover.claim_end(facts[\"state\"], session):", warden)

    def test_the_launchers_end_waits_for_a_close_in_progress_and_admits_no_open(self):
        """MUST 1: an orderly end while a close still waits for the app lets that close finish its cleanup."""
        launch = base.Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        copy = Path(launch.children[0].command[-1])
        started = threading.Event()
        real_end = type(window)._ending

        def ending(detached):
            started.set()
            return real_end(window, detached)
        window._ending = ending
        closer = threading.Thread(target=window.close, daemon=True)
        closer.start()
        self.assertTrue(started.wait(CAP_S))
        threading.Timer(0.3, lambda: setattr(launch.children[0], "quits", True)).start()
        window.shutdown(seconds=CAP_S)
        self.assertFalse(closer.is_alive(), "the close finished before the launcher ended")
        self.assertFalse(copy.exists(), "its untouched copy went")
        with self.assertRaises(HeadlessUnavailable):
            window.open(str(self.source))

    def test_a_show_whose_line_meets_its_quit_says_ended(self):
        """SHOULD: the write failed because the app had just quit: ended, never handoff_failed."""
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        class Broken:   # The pipe its app closed as it quit: every write breaks.
            def write(self, *_text):
                raise BrokenPipeError("the app closed its end")
            flush = close = write
        window.pipe.close()   # The stand-in app reads to its end and quits.
        window.pipe = Broken()
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.show()
        self.assertEqual(caught.exception.code, "ended")
        self.assertIsNone(launch.children[0].ended, "nothing ended it: it quit on its own")


class R8Test(unittest.TestCase):
    """Codex review of 9b6d1312725."""

    setUp, record, window = base.HiddenWindowTest.setUp, base.HiddenWindowTest.record, base.HiddenWindowTest.window

    def test_an_open_reading_its_file_when_the_launcher_ends_never_starts_angelo(self):
        """MUST 1: the open registered, its reservation still to come when the end closed the session: it reads the
        end under the lock it reserves under, and nothing starts."""
        from angelo_agent import hidden_copy
        launch = base.Launch()
        window = self.window(launch)
        reading, go = threading.Event(), threading.Event()
        real_check = hidden_copy.check_source

        def slow_check(path):   # A header read on a slow volume.
            reading.set()
            go.wait(CAP_S)
            return real_check(path)
        outcome = []

        def open_it():
            try:
                outcome.append(window.open(str(self.source)))
            except HeadlessUnavailable as error:
                outcome.append(error.code)
        with unittest.mock.patch.object(hidden_copy, "check_source", slow_check):
            opener = threading.Thread(target=open_it, daemon=True)
            opener.start()
            self.assertTrue(reading.wait(CAP_S))
            ender = threading.Thread(target=window.shutdown, kwargs={"seconds": CAP_S}, daemon=True)
            ender.start()
            self.assertTrue(until(lambda: window.shutting_down))
            go.set()
            ender.join(CAP_S)
            opener.join(CAP_S)
        self.assertEqual(outcome, ["unavailable"])
        self.assertEqual(launch.children, [], "no Angelo started after the launcher's end")

    def test_a_show_that_meets_an_end_keeps_its_decision(self):
        """MUST 2: the launcher never removes a decision it read: an "ending" stays, so a show line the app reads
        after it is rejected, never accepted under a KILL already claimed."""
        from angelo_agent import headless_window_handover as handover
        on_disk = handover.read   # The fixture's stand-in answers for the app; the file is read as it is.
        launch = base.Launch()
        window = self.window(launch)
        window.open(str(self.source))
        session = window.session
        self.assertTrue(handover.claim_end(window.state, session))
        self.handover = handover.ENDING   # What the launcher reads back for its show.
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.show()
        self.assertEqual(caught.exception.code, "ending")
        self.assertEqual(on_disk(window.state, session), handover.ENDING, "still there for the app to meet")
        self.assertFalse(handover.decide({"ending": None}, window.state, session), "a late show is rejected")

    def test_a_decision_still_being_written_never_authorizes_an_end(self):
        """MUST 3: an exclusive create whose "accepted" isn't written yet reads empty: the end waits for it to settle
        and yields to it; one that never settles is no end either."""
        import shutil
        import tempfile
        from angelo_agent import headless_window_handover as handover
        state = Path(tempfile.mkdtemp(prefix="sh8-"))
        self.addCleanup(shutil.rmtree, state, True)
        target = handover.path(state, "c" * 32)
        target.write_text("", encoding="utf-8")   # Created, not yet written.
        threading.Timer(0.2, lambda: target.write_text(handover.ACCEPTED, encoding="utf-8")).start()
        self.assertFalse(handover.claim_end(state, "c" * 32), "the show it was writing holds")
        blank = handover.path(state, "d" * 32)
        blank.write_text("", encoding="utf-8")
        self.assertFalse(handover.claim_end(state, "d" * 32), "never settled: unconfirmed, no end")
        ending = handover.path(state, "e" * 32)
        ending.write_text("", encoding="utf-8")
        threading.Timer(0.2, lambda: ending.write_text(handover.ENDING, encoding="utf-8")).start()
        self.assertTrue(handover.claim_end(state, "e" * 32), "an end claimed by another end still holds")

    def test_end_that_work_that_loses_to_a_show_follows_its_window(self):
        """SHOULD: the claim yields to a show accepted between the holder check and the claim; the launch follows
        that window up (and ends as revealed), never a failed end."""
        from angelo_agent import headless_window_lock as lock
        up = [False]
        choice = lock.Choice("claude-code", True, live=lambda: True, send=lambda request: True, take=lambda: False,
                             clock=lambda: 0.0, revealed=lambda: up[0], accepted=lambda: True, claim=lambda: False)
        choice.end()
        self.assertIsNone(choice.step(), "still coming up")
        up[0] = True
        self.assertEqual(choice.step(), "revealed")

    def test_a_detached_close_is_waited_for_from_the_moment_its_slot_clears(self):
        """SHOULD: _detach registers the closing thread, before _end adds it, so no end of the launcher sees an
        empty drain in between."""
        source = (ADDON / "headless_window_ending.py").read_text(encoding="utf-8")
        detach = source[source.index("def _detach"):source.index("def _end(")]
        self.assertLess(detach.index("self.closers.add(threading.current_thread())"), detach.index("self._clear()"))


class R9Test(unittest.TestCase):
    """Codex review of 87119c412a9."""

    def test_the_orphan_watch_never_ends_a_session_a_reveal_decided_first(self):
        """MUST 1: past its deadline the pipe's orphan watch claims the session's end like every forced end; a
        reveal that won keeps the window."""
        from angelo_agent import headless_window_pipe as pipe
        exits = []
        self.assertFalse(pipe.watch(lambda: False, seconds=0, exit=exits.append, claim=lambda: False))
        self.assertEqual(exits, [], "the reveal decided first: no exit")
        self.assertTrue(pipe.watch(lambda: False, seconds=0, exit=exits.append, claim=lambda: True))
        self.assertEqual(exits, [pipe.ORPHAN_EXIT])
        app = (ADDON / "headless_window_app.py").read_text(encoding="utf-8")
        self.assertIn("kwargs=headless_window_handover.pipe_hooks(_state, state_directory, sid)", app)

    def test_the_orphan_watchs_claim_is_bound_to_the_session_the_app_started_with(self):
        """r10 MUST 1: through the real hooks, both orders: a person's reveal decided first keeps the window from the
        watch; a watch that claimed first keeps the reveal from coming up. The id is the one the app started with."""
        import shutil
        import tempfile
        from angelo_agent import headless_window_handover as handover, headless_window_pipe as pipe
        state = Path(tempfile.mkdtemp(prefix="sh10-"))
        self.addCleanup(shutil.rmtree, state, True)
        exits = []
        app = {"ending": None, "shown": False}
        hooks = handover.pipe_hooks(app, state, "a" * 32)
        self.assertTrue(handover.for_person(app, state, "a" * 32), "the person's reveal first")
        app["shown"] = True
        self.assertFalse(pipe.watch(lambda: False, seconds=0, exit=exits.append, **{"claim": hooks["claim"]}))
        self.assertEqual(exits, [], "its window stays")
        other = {"ending": None, "shown": False}
        hooks = handover.pipe_hooks(other, state, "b" * 32)
        self.assertTrue(pipe.watch(lambda: False, seconds=0, exit=exits.append, claim=hooks["claim"]))
        self.assertFalse(handover.for_person(other, state, "b" * 32), "the watch's end came first")

    def test_a_decision_that_couldnt_be_written_authorizes_nothing(self):
        """MUST 2: a failed write is unconfirmed for both sides (no forced end, no reveal over it); a passing error is
        tried again."""
        import shutil
        import tempfile
        from angelo_agent import headless_window_handover as handover
        state = Path(tempfile.mkdtemp(prefix="sh9-"))
        self.addCleanup(shutil.rmtree, state, True)
        with unittest.mock.patch.object(handover, "_publish_once", return_value=None), \
                unittest.mock.patch.object(handover.time, "sleep"):
            self.assertFalse(handover.claim_end(state, "f" * 32), "no end on an unwritten claim")
            self.assertFalse(handover.for_person({"ending": None}, state, "f" * 32), "nor a reveal")
            self.assertFalse(handover.decide({"ending": None}, state, "f" * 32), "nor an app's show")
        tries = iter([None, True])
        with unittest.mock.patch.object(handover, "_publish_once", lambda target, value: next(tries)), \
                unittest.mock.patch.object(handover.time, "sleep"):
            self.assertTrue(handover.claim_end(state, "a" * 32), "written on its second try")

    def test_end_that_work_after_an_accepted_show_follows_its_window_with_quit(self):
        """SHOULD 1: not live because the app accepted a show: this launch follows that window as its own reveal
        (the card's bringing-up phase, Quit This Launch), never "couldn't be ended"."""
        from angelo_agent import headless_window_lock as lock
        up, now = [False], [0.0]
        choice = lock.Choice("claude-code", True, live=lambda: False, send=lambda request: True, take=lambda: False,
                             clock=lambda: now[0], revealed=lambda: up[0], accepted=lambda: True)
        choice.end()
        self.assertTrue(choice.revealing)
        now[0] = 100.0
        self.assertIsNone(choice.step(), "followed past the reveal wait while the show holds")
        up[0] = True
        self.assertEqual(choice.step(), "revealed")
        busy = (ADDON / "headless_window_busy.py").read_text(encoding="utf-8")
        self.assertIn("_state[\"card\"].set_phase(headless_busy_card.REVEALING)", busy)

    def test_the_dialogs_end_keeps_following_a_winning_show_on_its_own_timer(self):
        """r10 MUST 2: after the platform dialog (no card on screen), End That Work that meets an accepted show keeps
        polling the choice, which follows the reveal itself; it never hands over to the card's stopped timer."""
        from angelo_agent import headless_window_busy as busy
        saved = dict(busy._state)
        self.addCleanup(lambda: (busy._state.clear(), busy._state.update(saved)))
        choice = SimpleNamespace(step=lambda: None, revealing=True)
        busy._state.update(choice=choice, card=SimpleNamespace(set_phase=lambda phase: self.fail("no card")),
                           fell_back=True, acted=True)
        self.assertEqual(busy._follow(), busy.STEP)

    def test_a_failed_write_without_hard_links_leaves_no_empty_decision(self):
        """r10 SHOULD: the exclusive-create fallback removes its own incomplete file, so a later try publishes whole."""
        import shutil
        import tempfile
        from angelo_agent import headless_window_handover as handover
        state = Path(tempfile.mkdtemp(prefix="sh10b-"))
        self.addCleanup(shutil.rmtree, state, True)
        real_write, real_close = handover.os.write, handover.os.close
        target = handover.path(state, "c" * 32)
        seen = []   # (what was written to the decision, what a reader saw there at its close)

        def no_links():
            return (unittest.mock.patch.object(handover.os, "link", side_effect=OSError("no hard links")),
                    unittest.mock.patch.object(handover, "_RENAME_PUBLISHES", False))

        def closing(descriptor):   # What a reader sees just before the publisher removes or keeps its create.
            seen.append(("close", handover.read(state, target.name[len("hidden-handover-"):])))
            return real_close(descriptor)

        for name, write in (("transient", lambda d, data: (_ for _ in ()).throw(OSError("disk"))),
                            ("short", lambda d, data: real_write(d, data[:3]))):
            seen.clear()

            def recording(descriptor, data, write=write):
                seen.append(("write", bytes(data)))
                return write(descriptor, data)
            links, rename = no_links()
            with links, rename, unittest.mock.patch.object(handover.os, "write", recording), \
                    unittest.mock.patch.object(handover.os, "close", closing):
                self.assertIsNone(handover._publish_once(target, handover.ENDING), name)
            self.assertFalse(target.exists(), "%s: nothing half-written stays" % name)
            self.assertEqual([kind for kind, _ in seen], ["write", "close"], "%s: written once, never again" % name)
            self.assertIsNone(seen[1][1], "%s: no reader ever saw a whole decision there (r12 MUST)" % name)
        links, rename = no_links()
        with links, rename:
            self.assertTrue(handover.claim_end(state, "c" * 32))
        self.assertEqual(handover.read(state, "c" * 32), handover.ENDING)

        def close_fails(descriptor):   # Written whole, then its close fails.
            real_close(descriptor)
            raise OSError("close")
        links, rename = no_links()
        with links, rename, unittest.mock.patch.object(handover.os, "close", close_fails):
            self.assertTrue(handover._publish_once(handover.path(state, "d" * 32), handover.ENDING))
        self.assertEqual(handover.read(state, "d" * 32), handover.ENDING, "a whole decision stands (r11 MUST)")

    @unittest.skipUnless(os.name == "nt", environment_skip("a Windows rename's no-replace rule"))
    def test_without_hard_links_a_windows_rename_publishes_whole_and_never_replaces(self):
        import shutil
        import tempfile
        from angelo_agent import headless_window_handover as handover
        state = Path(tempfile.mkdtemp(prefix="sh11-"))
        self.addCleanup(shutil.rmtree, state, True)
        with unittest.mock.patch.object(handover.os, "link", side_effect=OSError("no hard links")):
            self.assertTrue(handover._publish_once(handover.path(state, "e" * 32), handover.ACCEPTED))
            self.assertFalse(handover._publish_once(handover.path(state, "e" * 32), handover.ENDING))
        self.assertEqual(handover.read(state, "e" * 32), handover.ACCEPTED)

    def test_no_first_session_after_the_launcher_ends(self):
        """SHOULD 3: the client quit before any open made the launcher's session owner: a late open makes none."""
        from angelo_agent.external_mcp_hidden import HiddenTools
        tools = HiddenTools()
        tools.client, tools.state = "claude-code", Path("/nowhere")
        tools.end_sessions()
        with self.assertRaises(HeadlessUnavailable) as caught:
            tools.hidden
        self.assertEqual(caught.exception.code, "unavailable")


class AcceptedRevealTest(unittest.TestCase):
    def test_the_persons_launch_follows_an_accepted_show_past_the_reveal_deadline(self):
        """MUST 4: no End That Work while an accepted show's window is still coming up; ends with the app's end."""
        from angelo_agent import headless_window_lock as lock
        clock, accepted = [0.0], [True]
        choice = lock.Choice("claude-code", True, live=lambda: False, send=lambda request: True, take=lambda: False,
                             clock=lambda: clock[0], revealed=lambda: False, reveal_until=10.0,
                             accepted=lambda: accepted[0])
        clock[0] = 60.0
        self.assertIsNone(choice.reveal_step(), "still coming up: no question")
        self.assertTrue(choice.revealing)
        accepted[0] = False   # The app ended (its decision goes with it).
        self.assertEqual(choice.reveal_step(), "ask")


class DeclineOutcomeTest(unittest.TestCase):
    """MUST 4: a decline is confirmed by what the app's decline did, never by the card's absence alone."""

    def test_the_relay_records_expired_declined_and_gone(self):
        import tempfile
        from angelo_agent import headless_window_handover as handover, headless_window_relay as relay
        state = Path(tempfile.mkdtemp(prefix="shd-"))
        self.addCleanup(__import__("shutil").rmtree, state, True)
        for expires, outcome in ((True, "expired"), (False, "declined")):
            with self.subTest(outcome=outcome):
                call = SimpleNamespace(id="c/1", name="angelo_write_file", arguments={}, invocation_digest="d")
                declined, recorded = [], []
                controller = SimpleNamespace(expire_tool=lambda c: expires, decline_tool=declined.append)
                with unittest.mock.patch("angelo_agent.approval_wait.awaiting", return_value=call), \
                        unittest.mock.patch.object(relay, "record", lambda *a: recorded.append(a)):
                    card = relay.card_id(call)
                    self.assertTrue(relay.decline([controller], card, "Claude Code", state, "5" * 32))
                self.assertEqual(handover.read_decline(state, "5" * 32, card), outcome)
                self.assertEqual(bool(declined), not expires)
                self.assertEqual(bool(recorded), not expires, "no notice says it was declined when it expired")
        with unittest.mock.patch("angelo_agent.approval_wait.awaiting", return_value=None):
            self.assertFalse(relay.decline([SimpleNamespace()], "f" * 16, "Claude Code", state, "5" * 32))
        self.assertEqual(handover.read_decline(state, "5" * 32, "f" * 16), "gone")

    def test_an_expired_card_is_never_reported_declined(self):
        from angelo_agent import external_mcp_hidden
        hidden = base.FakeHidden(opened=True)
        tools = SimpleNamespace(hidden=hidden, state=Path("/state"), client="claude-code",
                                agent_request=lambda args, wait=0.0: {"code": "ok", "result": {"approval": None}})
        with unittest.mock.patch.object(external_mcp_hidden, "policy_refusal", return_value=None), \
                unittest.mock.patch("angelo_agent.headless_window_handover.read_decline", return_value="expired"), \
                unittest.mock.patch("time.sleep"):
            reply = json.dumps(external_mcp_hidden.HiddenTools.hidden_tool(
                tools, "angelo_answer_approval", {"answer": "decline", "card": "a" * 16}))
        self.assertIn("not_declined", reply)
        self.assertIn("its time ran out", reply)


class RevealAndFallbackTest(unittest.TestCase):
    def test_the_pills_reveal_brings_the_whole_action_row_into_a_short_view(self):
        """MUST 6: in a 45-point transcript the card's bottom at the view's bottom cuts its row (26-56); the reveal
        puts the row's bottom there instead."""
        from angelo_agent import approval_wait
        call = SimpleNamespace(id="chat/c1", approval=True, name="angelo_write_file", arguments={})
        controller = SimpleNamespace(state={"id": "chat"}, pending={"chat/c1": call})
        blocks = [("reply", {}, (), 300, "r1", 0), ("approval", {}, (), 200, "chat/c1", 0)]
        self.addCleanup(approval_wait._reveal.clear)
        with unittest.mock.patch.object(approval_wait, "title", return_value="Write notes.txt"):
            approval_wait.request_reveal("chat", call)
            state = {}
            scroll = approval_wait.place(state, controller, blocks, 400, 25, 45)
            self.assertEqual(scroll, approval_wait.UNDER, "the row's bottom at the view's bottom")
            self.assertIsNone(state.get("approval_pointer"), "the row is whole: no pill")

    def test_the_plain_cards_title_comes_before_what_changed(self):
        from angelo_agent import chat_guard
        import angelo_agent
        view = SimpleNamespace(_font=0, wrap=lambda text, width, size, font: tuple(
            (line, 0) for line in text.split("\n")))
        call = SimpleNamespace(name="angelo_write_file", arguments={}, id="c/1")
        with unittest.mock.patch.dict(sys.modules, {"angelo_agent.chat_view": view}), \
                unittest.mock.patch.object(angelo_agent, "chat_view", view, create=True), \
                unittest.mock.patch("angelo_agent.approval_review.preview_text", return_value="Write notes.txt\nBody"), \
                unittest.mock.patch("angelo_agent.approval_wait.until_text", return_value=""), \
                unittest.mock.patch("angelo_agent.review_again.note", return_value="Asked again: the path changed"):
            rows = chat_guard.plain_rows(call, 400, 14)
        self.assertEqual(rows[0][0], "Write notes.txt")


class DecisionWriteTest(unittest.TestCase):
    def test_a_decision_that_cant_be_written_is_no_decision(self):
        """SHOULD: the orphan watch and the warden keep the session until a readable decision exists."""
        from angelo_agent import headless_window_handover as handover
        state = {"ending": None}
        with unittest.mock.patch.object(handover, "_write", return_value=False):
            self.assertFalse(handover.decide(state, Path("/nowhere"), "a" * 32))
        self.assertIsNone(state.get("handover"))
        self.assertTrue(handover.end_as(state, "closed"), "an end can still begin")


class PersonLastTest(unittest.TestCase):
    """MUST 3: the person's Quit or End on their launch's card speaks last for that launch's reveal only."""

    def test_quit_withdraws_only_the_persons_reveal(self):
        messages = [("shown", "person"), ("shown", "app"), ("cancel_show", None), ("closed", None)]
        self.assertEqual(headless_window_app.person_last(messages),
                         [(None, None), ("shown", "app"), ("cancel_show", None), ("closed", None)])

    def test_end_supersedes_the_reveal_it_answers(self):
        messages = [("shown", "person"), ("closed", "terminated")]
        self.assertEqual(headless_window_app.person_last(messages), [(None, None), ("closed", "terminated")])

    def test_later_reveals_and_the_launchers_own_close_are_untouched(self):
        messages = [("closed", None), ("shown", "person")]
        self.assertEqual(headless_window_app.person_last(messages), messages)
        later = [("cancel_show", None), ("shown", "person")]
        self.assertEqual(headless_window_app.person_last(later), later)

    def test_a_batch_of_requests_is_one_drain_and_the_persons_answer_speaks_last(self):
        """r2 MUST 4: the Windows listener puts every signalled request in one message (REVEAL, CANCEL, END order);
        step() expands it into the same drain, so the reveal is never committed before the answer to it."""
        seen = []
        saved = dict(headless_window_app._state)
        self.addCleanup(lambda: (headless_window_app._state.clear(), headless_window_app._state.update(saved)))
        headless_window_app._inbox.put({"requests": [{"show": True, "by": "person"}, {"cancel_show": True}]})
        with unittest.mock.patch.object(headless_window_app, "step_messages",
                                        lambda bpy, controllers, clock, show, visible, messages, now: seen.append(
                                            messages)):
            headless_window_app.step(None)
        self.assertEqual(seen, [[(None, None), ("cancel_show", None)]])
        from angelo_agent import headless_window_signal
        source = (ADDON / "headless_window_signal.py").read_text(encoding="utf-8")
        self.assertIn("WaitForSingleObject(handles[other], 0) == 0", source)
        self.assertIn('put({"requests": [dict(MESSAGES[EVENTS[other]]) for other in taken]})', source)
        self.assertEqual(headless_window_signal.EVENTS, ("reveal", "cancel", "end"), "the order taken is this one")

    def test_step_applies_it_to_the_drained_batch(self):
        tree = ast.parse((ADDON / "headless_window_app.py").read_text(encoding="utf-8"))
        step = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "step")
        self.assertIn("person_last(messages)", ast.unparse(step))


class BusyLaunchClosedTest(unittest.TestCase):
    def test_closing_the_busy_launch_withdraws_its_reveal_before_its_choice_goes(self):
        """MUST 4: the window's own close button unregisters the add-on, whose end() cleared the choice before
        anything withdrew the reveal; it now quits first, once."""
        from angelo_agent import headless_window_busy as busy
        choice = unittest.mock.Mock()
        saved = dict(busy._state)
        self.addCleanup(lambda: (busy._state.clear(), busy._state.update(saved)))
        busy._state.update(choice=choice, acted=False, handle=None)
        host = SimpleNamespace(unregister=lambda: None)
        with unittest.mock.patch.dict(sys.modules, {"angelo_agent.card_host": host}), \
                unittest.mock.patch("angelo_agent.card_host", host, create=True):
            busy.end()
            busy.end()
        choice.quit.assert_called_once_with()
        self.assertIsNone(busy._state["choice"])


class FailedStartTest(unittest.TestCase):
    def test_a_failed_start_tries_its_window_as_every_reveal_does_then_ends(self):
        """SHOULD 1: the fallback window of a start whose claim failed is tried until it takes; a window that never
        comes up ends that start (nothing is in it yet), never a hidden app nobody can see."""
        from angelo_agent import headless_window_reveal as reveal
        gave, display = [], SimpleNamespace(front=lambda: False, request_attention=lambda: None)
        self.assertFalse(reveal.bring_up(None, lambda: False, tries=1, display=display, give_up=lambda: gave.append(1)))
        self.assertEqual(gave, [1])
        self.assertTrue(reveal.bring_up(None, lambda: True, tries=1, display=display, give_up=lambda: gave.append(2)))
        self.assertEqual(gave, [1], "a window that came up is never given up")
        source = (ADDON / "headless_window_reveal.py").read_text(encoding="utf-8")
        self.assertIn("bring_up(None, window_display.show_app, display=window_display, give_up=_unseen)", source)
        self.assertIs(headless_window.fail_visible, reveal.fail_visible)


class EndThatWorkTest(unittest.TestCase):
    def test_a_window_up_before_end_was_sent_is_revealed_too(self):
        """r3 MUST 6: END unnecessary (the holder is no longer hidden): still revealed, never a failure."""
        from angelo_agent import headless_window_lock as lock
        choice = lock.Choice("claude-code", True, live=lambda: False, send=lambda request: True, take=lambda: False,
                             clock=lambda: 0.0, revealed=lambda: True)
        choice.end()
        self.assertEqual(choice.step(), "revealed")

    def test_a_session_that_came_up_instead_of_ending_is_revealed_not_still_working(self):
        """r2 MUST 5: End That Work, then a final save that failed brings the window up: this launch ends."""
        from angelo_agent import headless_window_lock as lock
        shown = [False]
        choice = lock.Choice("claude-code", True, live=lambda: True, send=lambda request: True, take=lambda: False,
                             clock=lambda: 0.0, revealed=lambda: shown[0])
        choice.end()
        self.assertIsNone(choice.step(), "still ending")
        shown[0] = True
        self.assertEqual(choice.step(), "revealed")
        busy = (ADDON / "headless_window_busy.py").read_text(encoding="utf-8")
        self.assertIn('if outcome == "revealed":', busy)

    def test_a_failed_reveal_retries_on_one_timer_that_never_repeats(self):
        """r2 SHOULD 1: each retry's timer function returns None (Blender reads False as "again at once")."""
        from angelo_agent import headless_window_reveal as reveal
        registered = []
        fake_bpy = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(
            register=lambda function, first_interval=0: registered.append(function))))
        display = SimpleNamespace(front=lambda: False, request_attention=lambda: None)
        with unittest.mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            reveal.bring_up(None, lambda: False, tries=3, display=display)
            self.assertEqual(len(registered), 1)
            self.assertIsNone(registered[0]())
            self.assertEqual(len(registered), 2, "one next try per try")
            self.assertIsNone(registered[1]())
            self.assertEqual(len(registered), 2, "the last try schedules none")


class PlainFallbackTest(unittest.TestCase):
    def test_a_standard_card_whose_draw_fails_keeps_its_title_or_offers_decline_alone(self):
        """r2 SHOULD 3: the standard card's rows are its body alone; its draw fallback rebuilds the plain card's own
        text, title first, and offers Approve only when that text was built."""
        from angelo_agent import chat_guard
        source = (ADDON / "chat_guard.py").read_text(encoding="utf-8")
        draw = source[source.index("def draw_row_fallback") if "def draw_row_fallback" in source else 0:]
        self.assertIn('if role == "approval":', draw)
        self.assertIn("rows = plain_rows(call_, width, size)", draw)
        self.assertIn("rows, approvable = [(_title(call_), 0)], False", draw)
        call = SimpleNamespace(name="angelo_write_file", arguments={}, id="c/1")
        view = SimpleNamespace(_font=0, wrap=lambda text, width, size, font: tuple(   # chat_view without Blender.
            (line, 0) for line in text.split("\n")))
        import angelo_agent   # Its lazy __getattr__ answers no stand-in by name: patched on the package itself.
        with unittest.mock.patch.dict(sys.modules, {"angelo_agent.chat_view": view}), \
                unittest.mock.patch.object(angelo_agent, "chat_view", view, create=True), \
                unittest.mock.patch("angelo_agent.approval_review.preview_text", return_value="Write notes.txt\nBody"), \
                unittest.mock.patch("angelo_agent.approval_wait.until_text", return_value=""), \
                unittest.mock.patch("angelo_agent.review_again.note", return_value=""):
            self.assertEqual(chat_guard.plain_rows(call, 400, 14)[0][0], "Write notes.txt", "its title first")


class HandoverTest(unittest.TestCase):
    """r3 MUST 5: one decision on a show, off the main thread, read by the launcher, the warden and the orphan watch."""

    def setUp(self):
        import tempfile
        self.state = Path(tempfile.mkdtemp(prefix="sho-"))
        self.addCleanup(__import__("shutil").rmtree, self.state, True)

    def test_a_show_before_any_end_is_accepted_and_no_end_begins_after_it(self):
        from angelo_agent import headless_window_handover as handover
        state = {"ending": None}
        self.assertTrue(handover.decide(state, self.state, "a" * 32))
        self.assertEqual(handover.read(self.state, "a" * 32), handover.ACCEPTED)
        self.assertFalse(handover.end_as(state, "cap_minutes"), "the cap no longer ends it: the person's window")
        self.assertIsNone(state["ending"])
        handover.forget(self.state, "a" * 32)
        self.assertIsNone(handover.read(self.state, "a" * 32))

    def test_a_show_after_the_end_began_is_rejected(self):
        from angelo_agent import headless_window_handover as handover
        state = {"ending": None}
        self.assertTrue(handover.end_as(state, "closed"))
        self.assertFalse(handover.decide(state, self.state, "b" * 32))
        self.assertEqual(handover.read(self.state, "b" * 32), handover.REJECTED)

    def test_the_pipe_queues_only_an_accepted_show_and_watches_a_rejected_one(self):
        import os
        import queue
        from angelo_agent import headless_window_pipe
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                read, write = os.pipe()
                with os.fdopen(write, "w") as pipe:
                    pipe.write(json.dumps({"session": "s"}) + "\n" + json.dumps({"show": True}) + "\n")
                inbox, exits = queue.Queue(), []
                clock = [0.0]
                headless_window_pipe.read(read, "s", inbox, lambda: False, seconds=1, exit=exits.append,
                                          clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + 1),
                                          decide=lambda: accepted)
                queued = [inbox.get_nowait() for _ in range(inbox.qsize())]
                self.assertEqual(any(m.get("show") for m in queued), accepted)
                self.assertEqual(exits, [] if accepted else [headless_window_pipe.ORPHAN_EXIT],
                                 "an accepted hand-over is never ended by the watch; a rejected show is no hand-over")

    def test_every_end_goes_through_end_as(self):
        source = (ADDON / "headless_window_app.py").read_text(encoding="utf-8")
        self.assertNotIn('_state["ending"] = "', source)
        self.assertIn("headless_window_handover.pipe_hooks(_state, state_directory, sid)", source)


class DeclineReadBackTest(unittest.TestCase):
    def test_a_decline_whose_session_changed_is_unknown_never_declined(self):
        """r3 MUST 3: the read follows whichever endpoint serves the folder; a revealed or replaced session's read
        can't confirm the decline."""
        from angelo_agent import external_mcp_hidden
        hidden = base.FakeHidden(opened=True)
        tickets = iter([(1, hidden.source), None])
        hidden.ticket = lambda starting=False: next(tickets, None)
        tools = SimpleNamespace(hidden=hidden, state=Path("/state"), client="claude-code",
                                agent_request=lambda args, wait=0.0: {"code": "ok", "result": {"approval": None}})
        with unittest.mock.patch.object(external_mcp_hidden, "policy_refusal", return_value=None), \
                unittest.mock.patch("time.sleep"):
            reply = external_mcp_hidden.HiddenTools.hidden_tool(tools, "angelo_answer_approval",
                                                                {"answer": "decline", "card": "a" * 16})
        self.assertIn("unknown", json.dumps(reply))
        self.assertNotIn('"declined": true', json.dumps(reply))


class WardenTest(unittest.TestCase):
    """MUST 5: the warden ends an orphaned hidden session without the app's Python lock."""

    def run_warden(self, launcher_alive, child_alive, ours, orphan=65.0):
        clock, ended = [0.0], []

        def started(pid):
            alive = launcher_alive if pid == 10 else child_alive
            return ("L" if pid == 10 else "C") if alive(clock[0]) else None

        def sleep(seconds):
            clock[0] += max(seconds, 0.001)
        facts = {"launcher_pid": 10, "launcher_start": "L", "pid": 20, "start": "C", "state": "/s",
                 "session": "a" * 32, "binary": "/Apps/Angelo"}
        outcome = headless_window_warden.run(facts, started, lambda *a: ours(clock[0]),
                                             lambda *a: ended.append(a), clock=lambda: clock[0], sleep=sleep,
                                             orphan_seconds=orphan)
        return outcome, ended, clock[0]

    def test_an_orphan_the_app_could_not_end_is_ended_after_the_launchers_budget(self):
        outcome, ended, when = self.run_warden(lambda t: t < 5, lambda t: True, lambda t: True)
        self.assertEqual(outcome, "killed")
        self.assertEqual(ended, [(20, "a" * 32, "C")])
        self.assertGreaterEqual(when, 5 + 65 + headless_window_warden.GRACE)

    def test_an_app_that_ends_itself_is_left_alone(self):
        self.assertEqual(self.run_warden(lambda t: t < 5, lambda t: t < 30, lambda t: True)[:2], ("ended", []))

    def test_the_persons_window_is_never_ended(self):
        shown_before = self.run_warden(lambda t: t < 50, lambda t: True, lambda t: t < 20)
        self.assertEqual(shown_before[:2], ("let_go", []), "shown while the launcher ran: the warden stands down")
        shown_after = self.run_warden(lambda t: t < 5, lambda t: True, lambda t: t < 30)
        self.assertEqual(shown_after[:2], ("let_go", []), "shown during the grace: never ended")

    def test_a_reused_launcher_pid_reads_as_gone(self):
        outcome, ended, _ = self.run_warden(lambda t: False, lambda t: True, lambda t: True)
        self.assertEqual(outcome, "killed")

    def test_an_accepted_hand_over_is_never_ended_by_the_warden(self):
        clock, ended = [0.0], []
        facts = {"launcher_pid": 10, "launcher_start": "L", "pid": 20, "start": "C", "state": "/s",
                 "session": "a" * 32, "binary": "/Apps/Angelo"}
        outcome = headless_window_warden.run(
            facts, lambda pid: ("L" if pid == 10 else "C") if pid == 20 or clock[0] < 5 else None,
            lambda *a: True, lambda *a: ended.append(a), clock=lambda: clock[0],
            sleep=lambda s: clock.__setitem__(0, clock[0] + max(s, 0.001)), orphan_seconds=65.0,
            handed=lambda: clock[0] > 20)
        self.assertEqual((outcome, ended), ("let_go", []))

    def test_its_command_is_the_launchers_python_isolated_on_the_add_on(self):
        command = headless_window_warden.command("/py", "/addons", {"pid": 1})
        self.assertEqual(command[:3], ["/py", "-I", "-c"])
        self.assertEqual(command[4:], ["/addons", json.dumps({"pid": 1})])
        self.assertEqual(headless_window_warden.main("not json"), 2)

    def test_the_pipe_reader_starts_before_the_claim(self):
        """MUST 5: from the moment GHOST's watchdog stands down, the launcher's end is watched."""
        tree = ast.parse((ADDON / "headless_window_app.py").read_text(encoding="utf-8"))
        register = ast.unparse(next(node for node in tree.body
                                    if isinstance(node, ast.FunctionDef) and node.name == "register"))
        self.assertLess(register.index("name='AngeloHiddenPipe'"), register.index("display().claim(session())"))


if __name__ == "__main__":
    unittest.main()
