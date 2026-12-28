# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden-window session, the launcher's side (``headless_window.HiddenWindow``) and its MCP wiring
(``external_mcp.Server``): the real Angelo app on a working copy, its window off screen, refused while the person's
Angelo runs, its life and relayed answers on one pipe. Contract: doc/angelo/mcp_headless_window.rst."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_test_policy import environment_skip
from angelo_agent import headless_window
from angelo_agent import external_mcp_hidden
from angelo_agent.external_mcp_hidden import HIDDEN_NAMES, HiddenTools
from angelo_agent.external_mcp_tools import AGENT_NAMES, AGENT_TOOLS
from angelo_agent.headless_window import HeadlessUnavailable
from angelo_agent.headless_window import (DEFAULT_CAPS, ENV_CAPS, ENV_CLIENT, ENV_FLAG, ENV_PIPE, ENV_SESSION,
                                          ENV_SOURCE, HiddenWindow, caps_from, hidden_environment)

SOURCE_BYTES = b"BLENDER-v502 source scene"


class FakeChild:
    """The started app: alive until it reads the pipe's ``close`` (or is ended); records what the pipe carried."""

    def __init__(self, command, env, pass_fds, quits=True, pid=900001):
        self.command, self.env, self.pass_fds, self.pid = command, env, pass_fds, pid
        self.read = _inherit(int(env[ENV_PIPE]))   # The child's own end, as an inherited fd or handle would be.
        self.code, self.quits, self.lines, self.ended, self.first = None, quits, [], None, None

    def poll(self):
        return self.code

    def _drain(self):
        with os.fdopen(self.read, "r", encoding="utf-8") as pipe:
            lines = [json.loads(line) for line in pipe]
        self.first, self.lines = (lines[0], lines[1:]) if lines else (None, [])

    def wait(self, timeout=None):
        if self.code is None and not self.quits:
            raise subprocess.TimeoutExpired("angelo", timeout)
        if self.code is None:
            self._drain()
            self.code = 0
        return self.code

    def send_signal(self, number):
        import signal
        self.ended = {signal.SIGTERM: "terminate", getattr(signal, "SIGKILL", None): "kill"}.get(number, number)
        self.quits = True
        self.wait()

    def kill(self):
        self.ended, self.quits = "kill", True
        self.wait()


def _inherit(token):
    """The child's own copy of the pipe's read end: a dup of the descriptor (POSIX) or of the handle (Windows), as
    inheritance gives it; the launcher closes its own after the start."""
    if os.name != "nt":
        return os.dup(token)
    import _winapi
    import msvcrt
    process = _winapi.GetCurrentProcess()
    copy = _winapi.DuplicateHandle(process, token, process, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
    return msvcrt.open_osfhandle(copy, os.O_RDONLY)


class Launch:
    """A stand-in ``Popen`` and the endpoint's ``status``: answers as the session once the app ``answers``."""

    def __init__(self, answers=True, quits=True, shown=None):
        self.children, self.answers, self.quits, self.state = [], answers, quits, None
        self.shown = shown   # {"visible", "front"} the app reports once shown (headless_window_reveal), or None.

    def popen(self, command, **options):
        self.options = options
        child = FakeChild(command, options["env"], options.get("pass_fds"), self.quits,
                          pid=900001 + len(self.children))
        self.children.append(child)
        if self.state is not None:   # The hidden app's lock record: its session and its pid (headless_window_lock).
            self.state.mkdir(parents=True, exist_ok=True)
            (self.state / "gui.lock").write_text(json.dumps({"pid": child.pid, "start": "t0", "app": "claude-code",
                                                              "session": options["env"][ENV_SESSION]}))
        return child

    def status(self):
        child = self.children[-1] if self.children else None
        if child is None or child.poll() is not None:
            return None
        if self.shown is not None and child.env.get("shown"):
            return {"file": "digest", "shown": dict(self.shown, session=child.env[ENV_SESSION])}
        if not self.answers:
            return None
        return {"file": "digest", "hidden_session": child.env[ENV_SESSION]}


# The launcher's process control runs on this host's own terms: a POSIX host as macOS does (pass_fds, signals), a
# Windows host as Windows does (a handle list, named events), so both run every test here.
HOST = "win32" if os.name == "nt" else "darwin"


class HiddenWindowTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="shw-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "state").mkdir()   # The state folder exists wherever a session runs (its lock is there).
        self.source = self.root / "scene.blend"
        self.source.write_bytes(SOURCE_BYTES)
        self.clock = [0.0]
        verified = unittest.mock.patch("angelo_agent.headless_window_lock.verified", return_value=True)
        verified.start()
        self.addCleanup(verified.stop)

    def record(self, **fields):
        path = self.root / "state" / "gui.lock"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), **fields)))

    def window(self, launch, others=False, platform=HOST, environ=None):
        def sleep(seconds):
            self.clock[0] += seconds
        launch.state = self.root / "state"
        children = launch.children

        def windows_send(pid, request, session, start):   # The session's END event, as its listener takes it.
            child = next(child for child in children if child.pid == pid)
            child.send_signal(__import__("signal").SIGTERM)
            return True
        patcher = unittest.mock.patch("angelo_agent.headless_window_signal._windows_send", windows_send)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The app's hand-over decision on a show line (headless_window_handover), as its pipe thread makes it: accepted
        # unless a test says otherwise (self.handover), read only for a session this launch started.
        shown_sessions = set()
        send = HiddenWindow._send

        def sending(window, message):   # The show lines this launch sent: only those sessions decide (as the app).
            if message.get("show"):
                shown_sessions.add(window.session)
            return send(window, message)
        sends = unittest.mock.patch.object(HiddenWindow, "_send", sending)
        sends.start()
        self.addCleanup(sends.stop)
        decided = unittest.mock.patch(
            "angelo_agent.headless_window_handover.read",
            lambda state, session: getattr(self, "handover", "accepted") if session in shown_sessions else None)
        decided.start()
        self.addCleanup(decided.stop)
        window = HiddenWindow("claude-code", self.root / "state", status=launch.status, binary="/Apps/Angelo",
                              environ={"HOME": "/home/person"} if environ is None else environ, platform=platform,
                              popen=launch.popen, clock=lambda: self.clock[0], sleep=sleep,
                              others_running=lambda binary: others, desktop=lambda platform: True)
        self.addCleanup(window.close)
        return window

    @unittest.skipUnless(sys.platform == "win32", environment_skip("a window station is Windows'"))
    def test_the_desktop_check_reads_this_window_station(self):
        from angelo_agent import headless_window_win32
        self.assertIsInstance(headless_window_win32.interactive_desktop(), bool)
        self.assertIs(headless_window._desktop("win32"), headless_window_win32.interactive_desktop())

    def test_no_start_where_no_person_sees_a_window(self):
        launch = Launch()
        window = self.window(launch)
        window.desktop = lambda platform: False   # An SSH or service session's launcher (break-it MUST-1).
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))
        self.assertEqual(caught.exception.code, "no_desktop")
        self.assertEqual(launch.children, [], "nothing started that could never show")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"])
        self.assertTrue(headless_window._desktop("darwin"))

    def test_starts_the_real_app_on_a_working_copy_with_the_sessions_environment(self):
        launch = Launch()
        window = self.window(launch)
        ready = window.open(str(self.source), {"usd": 2})
        self.assertTrue(ready["hidden"])
        self.assertEqual(ready["caps"], dict(DEFAULT_CAPS, usd=2))
        child = launch.children[0]
        self.assertEqual(child.command[:2], ["/Apps/Angelo", "--disable-autoexec"], "never the file's own Python")
        copy = Path(child.command[-1])
        self.assertNotEqual(copy, self.source, "the app opens a working copy, never the source")
        self.assertEqual(copy.parent, self.source.parent)
        self.assertEqual(copy.read_bytes(), SOURCE_BYTES)
        self.assertEqual(child.env[ENV_FLAG], "1")
        self.assertEqual(child.env[ENV_SOURCE], str(self.source))
        self.assertEqual(child.env[ENV_CLIENT], "claude-code")
        self.assertEqual(json.loads(child.env[ENV_CAPS])["usd"], 2)
        self.assertEqual(child.env["HOME"], "/home/person", "the person's own environment: it is the window's app")
        if HOST == "win32":
            self.assertEqual(launch.options["startupinfo"].lpAttributeList["handle_list"], [int(child.env[ENV_PIPE])])
            self.assertTrue(launch.options["creationflags"] & headless_window.CREATE_NO_WINDOW)
        else:
            self.assertEqual(child.pass_fds, (int(child.env[ENV_PIPE]),))
            self.assertTrue(launch.options["start_new_session"])
        self.assertEqual(launch.options["stdin"], subprocess.DEVNULL)
        self.assertTrue(window.opened)

    def test_refused_while_the_persons_angelo_runs_and_nothing_starts(self):
        launch = Launch()
        window = self.window(launch, others=True)
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))
        self.assertEqual(caught.exception.code, "window_running")
        self.assertEqual(launch.children, [])
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"],
                         "no working copy left")

    def test_macos_and_windows_only_in_this_build(self):
        with self.assertRaises(HeadlessUnavailable):
            self.window(Launch(), platform="linux").open(str(self.source))

    def test_a_start_that_never_answers_as_this_session_ends_and_leaves_nothing(self):
        launch = Launch(answers=False)
        window = self.window(launch)
        with self.assertRaises(HeadlessUnavailable):
            window.open(str(self.source))
        self.assertFalse(window.opened)
        self.assertIsNotNone(launch.children[0].code)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"])

    def never_registered(self, shows=False, seen=False):
        """A Windows app that never runs its session (break-it MUST-1): no lock record, never reads its pipe."""
        launch = Launch(answers=seen, quits=False)
        window = self.window(launch)
        launch.state = None   # It never takes the state folder's lock.
        with unittest.mock.patch.object(HiddenWindow, "shows", return_value=shows), \
                unittest.mock.patch.object(headless_window, "HIDES_FROM_START", (HOST,)):   # As GHOST does on Windows.
            if seen:
                window.open(str(self.source))
                launch.answers = False
                window.close()
            else:
                with self.assertRaises(HeadlessUnavailable) as caught:
                    window.open(str(self.source))
                self.assertEqual(caught.exception.code, "unavailable")
        return launch.children[0], window

    def test_an_app_that_never_runs_its_session_is_ended_not_orphaned(self):
        child, window = self.never_registered()
        self.assertEqual(child.ended, "kill", "through the child's own handle")
        self.assertEqual(window.released, [], "nothing left that blocks every later open")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "state"), ["scene.blend"],
                         "its working copy is discarded")
        self.assertIsNone(window.timer, "never ready: no cap timer was started (break-it delta2 NIT-8)")

    def test_a_window_that_comes_up_during_the_grace_is_never_ended(self):
        """Break-it delta2 NIT-2: read again after the grace, right before the end."""
        launch = Launch(answers=False, quits=False)
        window = self.window(launch)
        launch.state = None
        with unittest.mock.patch.object(HiddenWindow, "shows", side_effect=[False, True]), \
                unittest.mock.patch.object(headless_window, "HIDES_FROM_START", (HOST,)):
            with self.assertRaises(HeadlessUnavailable):
                window.open(str(self.source))
        child = launch.children[0]
        self.assertIsNone(child.ended, "it showed meanwhile: someone can see it now")
        self.assertEqual(window.released, [child])
        child.quits = True
        child.wait()

    def test_one_that_answered_or_shows_a_window_is_never_ended_that_way(self):
        child, window = self.never_registered(seen=True)
        self.assertIsNone(child.ended, "it ran its session once: the lock record decides, and it names no session")
        self.assertEqual(window.released, [child])
        self.setUp()
        child, window = self.never_registered(shows=True)
        self.assertIsNone(child.ended, "a window shows: someone can see and use it")
        self.assertEqual(window.released, [child])

    def test_hidden_start_is_the_flag_and_a_session_as_the_launcher_makes_it(self):
        good = "0123456789abcdef" * 2
        self.assertTrue(headless_window.hidden_start({ENV_FLAG: "1", ENV_SESSION: good}))
        for environ in ({ENV_FLAG: "1"}, {ENV_FLAG: "1", ENV_SESSION: ""}, {ENV_FLAG: "1", ENV_SESSION: good[:-1]},
                        {ENV_FLAG: "1", ENV_SESSION: good.upper()}, {ENV_FLAG: "1", ENV_SESSION: "g" * 32},
                        {ENV_FLAG: "0", ENV_SESSION: good}, {ENV_SESSION: good}):
            with self.subTest(environ=environ):
                self.assertFalse(headless_window.hidden_start(environ))
        ghost = (Path(__file__).resolve().parents[3] / "intern/ghost/intern/GHOST_SystemWin32.cc").read_text("utf-8")
        rule = ghost[ghost.index("static bool hidden_start_from_environment("):]
        rule = rule[:rule.index("\n}\n")]
        # GHOST hides by the same rule, part by part (break-it delta2 NIT-1): the flag "1", the session read whole
        # (no longer than its buffer), exactly 32 characters, each 0-9 or a-f, lowercase only.
        for part in ('L"ANGELO_HIDDEN_AGENT"', "length != 1 || value[0] != L'1'", 'L"ANGELO_HIDDEN_SESSION"',
                     "session_length != 32", "(c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f')"):
            self.assertIn(part, rule)
        self.assertNotIn("L'A'", rule, "never upper case: the launcher's ids are lowercase hex")
        self.assertEqual(len(re.findall(r"return true;", rule)), 1, "one way to hide")

    def test_an_unclaimed_hidden_start_ends_itself_after_the_launchers_own_wait(self):
        """Break-it delta2 S1: GHOST's watchdog acts only once a living launcher would already have."""
        ghost = (Path(__file__).resolve().parents[3] / "intern/ghost/intern/GHOST_SystemWin32.cc").read_text("utf-8")
        wait_ms = int(re.search(r"HIDDEN_CLAIM_WAIT_MS = (\d+);", ghost).group(1))
        self.assertGreaterEqual(wait_ms / 1000, headless_window.START_SECONDS + headless_window.UNCLAIMED_SECONDS + 30)
        from angelo_agent import headless_window_win32
        prefix = headless_window_win32.CLAIM_EVENT.split("%s")[0]
        self.assertIn('L"%s" + hidden_session' % prefix.replace("\\", "\\\\"), ghost, "one claim event's name")
        self.assertIn("hidden_start_pending.load()", ghost, "a window shown meanwhile ended the hidden start")
        watch = ghost[ghost.index("static void watch_hidden_start("):ghost.index("GHOST_SystemWin32::endHiddenStart()")]
        self.assertNotIn("*", watch.split("{")[0], "the thread holds no pointer into the system it may outlive")
        ending = ghost[ghost.index("void GHOST_SystemWin32::endHiddenStart()"):][:200]
        self.assertIn("hidden_start_pending = false", ending, "every way a window is shown stands the watchdog down")
        source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/headless_window_app.py")
        register = source.read_text("utf-8").split("def register(")[1]
        self.assertLess(register.index("display().claim(session())"), register.index("headless_window_lock.take("),
                        "claimed before anything else can fail")

    def test_a_session_that_cannot_start_shows_its_window(self):
        shown = []
        with unittest.mock.patch.object(headless_window, "display",
                                        return_value=SimpleNamespace(show_app=lambda: shown.append(True))):
            headless_window.fail_visible(RuntimeError("register failed"), platform="win32")
            headless_window.fail_visible(RuntimeError("register failed"), platform="darwin")
        self.assertEqual(shown, [True], "Windows reveals; a macOS app was never hidden yet")
        source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/__init__.py").read_text(
            encoding="utf-8")
        self.assertIn("headless_window_reveal.abandon(error)", source, "as the person's window, no session left")

    def test_the_persons_window_answering_is_not_this_session(self):
        window = self.window(Launch())
        self.assertFalse(window.ours({"file": "x"}), "the person's window has no hidden session")
        self.assertFalse(window.ours({"hidden_session": None}))
        self.assertFalse(window.ours(None))

    def test_close_travels_on_the_pipe(self):
        launch = Launch()
        window = self.window(launch)
        window.open(str(self.source))
        window.close()
        self.assertEqual(launch.children[0].first, {"session": launch.children[0].env[ENV_SESSION]},
                         "the pipe's first line names the session")
        self.assertEqual(launch.children[0].lines, [{"close": True}])
        self.assertFalse(window.opened)

    def test_the_app_can_only_decline_and_only_a_card_it_read(self):
        launch = Launch()
        window = self.window(launch)
        with self.assertRaises(HeadlessUnavailable):
            window.decline("a" * 16)   # Nothing open.
        window.open(str(self.source))
        for card in ("A" * 16, "a" * 15, None, "g" * 16):
            with self.assertRaises(ValueError):
                window.decline(card)
        window.decline("0123456789abcdef")
        window.close()
        self.assertEqual(launch.children[0].lines, [{"decline": "0123456789abcdef"}, {"close": True}])
        self.assertFalse(hasattr(window, "answer"), "no approve travels to the app")

    def test_the_time_cap_has_a_timer_of_its_own(self):
        window = self.window(Launch())
        window.open(str(self.source), {"minutes": 2})
        self.assertTrue(window.timer.is_alive())
        self.assertEqual(window.timer.interval, 2 * 60 + headless_window.QUIT_SECONDS)
        window.close()
        window.timer.join(2)  # window: a cancelled threading.Timer ends at once
        self.assertFalse(window.timer.is_alive(), "cancelled with the session")

    def test_show_hands_the_app_to_the_person_and_the_launcher_lets_it_go(self):
        launch = Launch(quits=False)
        window = self.window(launch)
        with self.assertRaises(HeadlessUnavailable):
            window.show()   # Nothing open.
        window.open(str(self.source))
        copy = Path(launch.children[0].command[-1])
        self.assertEqual(window.show(), {"file": self.source, "shown": False, "front": False},
                         "nothing the app confirmed is claimed")
        self.assertFalse(window.opened)
        window.close()   # The launcher's exit: never ends the person's window nor removes its file.
        self.assertIsNone(launch.children[0].ended)
        self.assertTrue(copy.exists())
        with self.assertRaises(HeadlessUnavailable) as caught:
            window.open(str(self.source))   # The person's window now: one Angelo on their state folder at a time.
        self.assertEqual(caught.exception.code, "window_running")
        self.assertEqual(len(launch.children), 1)
        launch.children[0].quits = True
        launch.children[0].wait()
        self.assertEqual(launch.children[0].lines, [{"show": True}])

    def test_a_window_the_person_took_over_is_never_ended_by_the_launcher(self):
        launch = Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        copy = Path(launch.children[0].command[-1])
        self.record(session=None)   # Its record now names no session: the person's window.
        window.status = lambda: None   # And its endpoint doesn't answer (busy): nothing about it is a reason.
        window.close()
        self.assertIsNone(launch.children[0].ended, "never signalled")
        self.assertTrue(copy.exists(), "its file is the person's")
        with self.assertRaises(HeadlessUnavailable):
            window.open(str(self.source))   # And it still counts as an Angelo running.
        launch.children[0].quits = True
        launch.children[0].wait()

    def test_a_record_that_cant_be_read_or_verified_is_never_a_reason_to_signal(self):
        from unittest.mock import patch
        for spoil in ("unreadable", "unverified", "another session", "another pid"):
            launch = Launch(quits=False)
            window = self.window(launch)
            window.open(str(self.source))
            path = self.root / "state" / "gui.lock"
            if spoil == "unreadable":
                path.write_text("{")
            elif spoil == "another session":
                self.record(session="f" * 32)
            elif spoil == "another pid":
                self.record(pid=1)
            with patch("angelo_agent.headless_window_lock.verified", return_value=spoil != "unverified"):
                window.close()
            self.assertIsNone(launch.children[0].ended, spoil)
            launch.children[0].quits = True
            launch.children[0].wait()

    def shown_by_app(self, shown):
        launch = Launch(quits=False, shown=shown)
        window = self.window(launch)
        window.open(str(self.source))
        launch.children[0].env["shown"] = True   # The app brought its window up and says so in its status.
        result = window.show()
        launch.children[0].quits = True
        launch.children[0].wait()
        return result

    def test_show_says_what_the_app_reports_for_this_session(self):
        """Break-it SHOULD-1: shown once the app says its window is up, front only when it is in front."""
        self.assertEqual(self.shown_by_app({"visible": True, "front": True}),
                         {"file": self.source, "shown": True, "front": True})
        self.setUp()
        self.assertEqual(self.shown_by_app({"visible": True, "front": False}),
                         {"file": self.source, "shown": True, "front": False})
        self.assertGreaterEqual(self.clock[0], headless_window.SHOWN_SECONDS, "waited for it to come to the front")

    def test_show_lets_the_app_take_the_foreground_before_it_is_told_to_show(self):
        """Break-it SHOULD-4: through show() itself, before the show line reaches the pipe."""
        launch = Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        order, child, pipe = [], launch.children[0], window.pipe

        class Recorder:   # The launcher's end of the pipe, recording each line as it goes.
            def write(self, text):
                order.append(("write", text.strip()))
                return pipe.write(text)

            def flush(self):
                pipe.flush()

            def close(self):
                pipe.close()
        window.pipe = Recorder()
        with unittest.mock.patch.object(headless_window, "_allow_foreground",
                                        side_effect=lambda target, platform=None: order.append(("allow", target.pid))
                                        or True):
            window.show()
        self.assertEqual(order[0], ("allow", child.pid))
        self.assertEqual(order[1], ("write", '{"show": true}'))
        child.quits = True
        child.wait()

    def test_a_hung_session_is_ended_only_while_its_record_still_names_it(self):
        launch = Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        window.close()
        self.assertEqual(launch.children[0].ended, "terminate", "its own record, verified: a hung session ends")

    def test_a_second_close_never_discards_under_a_running_app(self):
        launch = Launch(quits=False)
        window = self.window(launch)
        window.open(str(self.source))
        copy = Path(launch.children[0].command[-1])
        detached = window._detach()   # The first close() took the session out; its waits run outside the lock.
        self.assertIsNone(window.close(), "a second close (the cap's timer) finds nothing of that session")
        self.assertTrue(copy.exists(), "the first close() owns the end and the copy")
        launch.children[0].quits = True
        self.assertEqual(window._end(detached), "ended")
        self.assertFalse(copy.exists(), "the untouched copy goes with its end")

    def test_a_read_only_folder_is_refused_before_anything_starts(self):
        from unittest.mock import patch
        from angelo_agent import hidden_copy
        launch = Launch()
        with patch.object(hidden_copy, "claim", return_value=(None, None)):
            with self.assertRaises(HeadlessUnavailable) as caught:
                self.window(launch).open(str(self.source))
        self.assertEqual(caught.exception.code, "read_only")
        self.assertEqual(launch.children, [])

    def test_past_its_time_cap_the_session_is_overdue_for_the_launcher(self):
        window = self.window(Launch())
        window.open(str(self.source), {"minutes": 1})
        self.assertFalse(window.overdue())
        self.clock[0] += 60 + headless_window.QUIT_SECONDS + 1
        self.assertTrue(window.overdue())

    def test_the_same_file_reuses_the_session_and_another_file_replaces_it(self):
        launch = Launch()
        window = self.window(launch)
        window.open(str(self.source))
        self.assertTrue(window.open(str(self.source))["reused"])
        other = self.root / "other.blend"
        other.write_bytes(SOURCE_BYTES)
        window.open(str(other))
        self.assertEqual(len(launch.children), 2)
        self.assertEqual(launch.children[0].lines[-1], {"close": True})


class SessionFactsTest(unittest.TestCase):
    def test_caps_are_only_ever_narrowed(self):
        self.assertEqual(caps_from(None), DEFAULT_CAPS)
        self.assertEqual(caps_from({"minutes": 5, "usd": 1.5, "tokens": 1000}),
                         {"minutes": 5, "usd": 1.5, "tokens": 1000})
        self.assertEqual(caps_from({"minutes": 600, "usd": 1e9}), DEFAULT_CAPS, "never widened past the defaults")
        self.assertEqual(caps_from({"minutes": -1, "usd": True, "tokens": "9"}), DEFAULT_CAPS)

    def test_the_environment_adds_session_facts_and_never_a_credential(self):
        base = {"HOME": "/h"}
        environment = hidden_environment(base, 7, "s" * 32, "/f/a.blend", DEFAULT_CAPS, "codex")
        self.assertEqual(base, {"HOME": "/h"}, "the launcher's own environment is unchanged")
        self.assertEqual(set(environment) - set(base),
                         {ENV_FLAG, ENV_PIPE, ENV_SESSION, ENV_SOURCE, ENV_CAPS, ENV_CLIENT})
        self.assertFalse(any("KEY" in name or "TOKEN" in name for name in environment))

    def test_a_process_list_that_cannot_be_read_starts_nothing_and_says_so(self):
        """Break-it delta2 S4: refused, under its own code, never as an Angelo that isn't there."""
        from unittest.mock import patch
        from angelo_agent import carry_over_processes
        with patch.object(carry_over_processes, "process_table", side_effect=OSError("ps")):
            with self.assertRaises(HeadlessUnavailable) as caught:
                headless_window._others_running("/Apps/Angelo")
        self.assertEqual(caught.exception.code, "process_list_unreadable")
        self.assertIn("list of running programs", str(caught.exception))


class FakeHidden:
    """HiddenWindow's surface as the tools use it: a ticket binds each call to the session it began on."""

    def __init__(self, opened=False, overdue=False, refuse=None, shown=None):
        self.opened, self._overdue, self.refuse, self.calls = opened, overdue, refuse, []
        self.shown = shown or {"shown": True, "front": True}
        self.source, self.epoch, self.taken_over, self.outcome = Path("/f/scene.blend"), 1, None, "ended"

    def ticket(self, starting=False):
        return (self.epoch, self.source) if self.opened else None

    def phase_of(self, epoch):
        return "ready" if self.opened and epoch == self.epoch else None

    def session_of(self, epoch):
        return "s" * 32

    def open(self, path, caps):
        self.calls.append(("open", path, caps))
        if self.refuse:
            raise HeadlessUnavailable("refused here", code=self.refuse)
        self.opened = True
        return {"ok": True, "file": path, "hidden": True, "caps": caps}

    def show(self, epoch=None):
        self.calls.append(("show",))
        self.opened = False
        return dict(self.shown, file=self.source)

    def close(self, epoch=None):
        self.calls.append(("close",))
        if epoch is not None and epoch != self.epoch:
            return None
        self.opened = False
        return self.outcome

    def close_if_overdue(self):
        if self.opened and self._overdue:
            return self.close()
        return None

    def decline(self, card, epoch=None):
        self.calls.append(("decline", card))

    def overdue(self):
        return self._overdue


class Launcher(HiddenTools):
    """The launcher's hidden-session half (``external_mcp_hidden.HiddenTools``) with stand-ins for the server."""

    def __init__(self, hidden):
        self._hidden, self.client, self.reads = hidden, "claude-code", []
        self.state = Path(tempfile.mkdtemp(prefix="shwt-"))


    def agent_request(self, args, wait=0.0):
        """The read after a decline: the card is gone once the app applied it."""
        self.reads.append(args)
        return {"code": "ok", "result": {"turn": "idle", "approval": None}}


class ForegroundTest(unittest.TestCase):
    def test_show_lets_the_hidden_app_take_the_foreground_on_windows_only(self):
        """As the person's own launch does: without it Windows may refuse and flash the taskbar (2026-11-27)."""
        from angelo_agent import headless_window
        user32 = unittest.mock.Mock()
        user32.AllowSetForegroundWindow.return_value = 1
        child = SimpleNamespace(pid=4242)
        with unittest.mock.patch("ctypes.WinDLL", create=True, return_value=user32):
            self.assertTrue(headless_window._allow_foreground(child, platform="win32"))
            self.assertFalse(headless_window._allow_foreground(child, platform="darwin"))
            self.assertFalse(headless_window._allow_foreground(None, platform="win32"))
        self.assertEqual(user32.AllowSetForegroundWindow.call_count, 1)
        self.assertEqual(user32.AllowSetForegroundWindow.call_args.args[0].value, 4242)


class LauncherWiringTest(unittest.TestCase):
    def launcher(self, hidden, connected=True):
        """A launcher for this app, connected or not (a stand-in key: Windows refuses a real one until its named
        pipe, external_mcp's APP_KEYS, and these tests are about the hidden-session tools, not keys)."""
        launcher = Launcher(hidden)
        self.addCleanup(shutil.rmtree, launcher.state, True)
        keyed = unittest.mock.patch("angelo_agent.external_clients.AppRegistry.key",
                                    return_value="k" * 32 if connected else None)
        keyed.start()
        self.addCleanup(keyed.stop)
        # What the app's decline did, as it records it beside the lock record (headless_window_handover): declined.
        outcome = unittest.mock.patch("angelo_agent.headless_window_handover.read_decline", return_value="declined")
        outcome.start()
        self.addCleanup(outcome.stop)
        return launcher

    def test_approve_answers_needs_person_and_decline_goes_to_the_hidden_app(self):
        hidden = FakeHidden(opened=True)
        declined = []
        hidden.decline = lambda card, epoch=None: declined.append(card)
        launcher = self.launcher(hidden)
        refused = launcher.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "approve"})
        self.assertEqual(refused["structuredContent"]["code"], "needs_person")
        self.assertIn("angelo_show", refused["structuredContent"]["message"])
        self.assertEqual(declined, [])
        result = launcher.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "decline"})
        self.assertTrue(result["structuredContent"]["declined"], "read back: the card is gone")
        self.assertEqual(declined, ["a" * 16])
        closed = self.launcher(FakeHidden())
        self.assertTrue(closed.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "decline"})["isError"])

    def test_a_decline_no_read_confirmed_is_unknown_not_untrue(self):
        hidden = FakeHidden(opened=True)
        hidden.decline = lambda card, epoch=None: None
        launcher = self.launcher(hidden)
        launcher.agent_request = lambda args, wait=0.0: {"code": "busy", "message": "Too many calls"}
        with unittest.mock.patch("time.sleep"):
            result = launcher.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "decline"})
        self.assertEqual(result["structuredContent"]["code"], "unknown")

    def test_a_decline_is_read_back_for_its_time_not_a_number_of_reads(self):
        """Reads that return early (the running turn's rows) still show the card until the app's next tick applies
        the decline: six of them, then it is gone, is declined (four reads gave up first on a Windows test machine,
        2026-11-26)."""
        hidden = FakeHidden(opened=True)
        hidden.decline = lambda card, epoch=None: None
        launcher = self.launcher(hidden)
        answers = iter([{"code": "ok", "result": {"turn": "running", "approval": {"card": "a" * 16}}}] * 6)
        launcher.agent_request = lambda args, wait=0.0: next(answers, {"code": "ok", "result": {"turn": "idle"}})
        with unittest.mock.patch("time.sleep"):
            result = launcher.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "decline"})
        self.assertTrue(result["structuredContent"]["declined"])
        stuck = self.launcher(FakeHidden(opened=True))
        stuck._hidden.decline = lambda card, epoch=None: None
        stuck.agent_request = lambda args, wait=0.0: {"code": "ok", "result": {"approval": {"card": "a" * 16}}}
        with unittest.mock.patch("time.sleep"):
            kept = stuck.hidden_tool("angelo_answer_approval", {"card": "a" * 16, "answer": "decline"})
        self.assertEqual(kept["structuredContent"]["code"], "not_declined", "still there when the time is up")

    def test_open_says_what_to_do_next(self):
        launcher = self.launcher(FakeHidden())
        result = launcher.hidden_tool("angelo_open_file", {"file": "/f/scene.blend", "caps": {"usd": 1}})
        self.assertFalse(result["isError"])
        self.assertEqual(launcher._hidden.calls, [("open", "/f/scene.blend", {"usd": 1})])
        self.assertIn("angelo_show", result["structuredContent"]["next"])

    def test_an_app_not_connected_or_a_kill_switch_starts_nothing(self):
        launcher = self.launcher(FakeHidden(), connected=False)
        self.assertEqual(launcher.hidden_tool("angelo_open_file", {"file": "/f/s.blend"})["structuredContent"]["code"],
                         "not_connected")
        launcher = self.launcher(FakeHidden())
        with unittest.mock.patch.object(external_mcp_hidden, "access_refusal", return_value="off here"):
            result = launcher.hidden_tool("angelo_open_file", {"file": "/f/s.blend"})
        self.assertEqual(result["structuredContent"]["code"], "refused")
        self.assertEqual(launcher._hidden.calls, [])

    def test_a_refused_open_carries_its_code(self):
        result = self.launcher(FakeHidden(refuse="window_running")).hidden_tool("angelo_open_file",
                                                                              {"file": "/f/scene.blend"})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["code"], "window_running")

    def test_show_only_when_hidden_and_then_the_window_is_the_persons(self):
        launcher = self.launcher(FakeHidden())
        self.assertTrue(launcher.hidden_tool("angelo_show", {})["isError"], "nothing hidden: nothing to show")
        launcher._hidden.opened = True
        result = launcher.hidden_tool("angelo_show", {})
        self.assertFalse(result["isError"])
        self.assertTrue(result["structuredContent"]["shown"])
        self.assertTrue(result["structuredContent"]["front"])
        self.assertIn("person's window", result["structuredContent"]["next"])
        for shown, says in (({"shown": True, "front": False}, "taskbar button"),
                            ({"shown": False, "front": False}, "current step finishes")):
            launcher = self.launcher(FakeHidden(opened=True, shown=shown))
            told = launcher.hidden_tool("angelo_show", {})["structuredContent"]
            self.assertEqual((told["shown"], told["front"]), (shown["shown"], False))
            self.assertIn(says, told["next"], "said plainly, never claimed as up and in front")

    def test_the_launchers_end_ends_the_hidden_session(self):
        launcher = self.launcher(FakeHidden(opened=True))
        launcher.end_sessions()
        self.assertEqual(launcher._hidden.calls, [("close",)])

    def test_a_session_past_its_time_cap_is_ended_by_the_launcher(self):
        launcher = self.launcher(FakeHidden(opened=True, overdue=True))
        _ = launcher.hidden   # Every use of the session checks its cap.
        self.assertEqual(launcher._hidden.calls, [("close",)])

    def test_file_status_and_close_name_the_hidden_sessions_file(self):
        # The tools name the session's file as its OS spells it (str of its Path): both spellings checked on every
        # host, so Windows CI's "\\f\\scene.blend" is covered on a Mac too (2.0.1 CI win-4 red at f9f749b4af7).
        for source in (PurePosixPath("/f/scene.blend"), PureWindowsPath("/f/scene.blend")):
            with self.subTest(spelling=type(source).__name__):
                hidden = FakeHidden(opened=True)
                hidden.source = source
                launcher = self.launcher(hidden)
                expected = str(source)   # What the tool returns: the OS's own spelling of the file.
                self.assertEqual(launcher.hidden_tool("angelo_file_status", {})["structuredContent"],
                                 {"file": expected, "hidden": True})
                self.assertEqual(launcher.hidden_tool("angelo_close_file", {})["structuredContent"]["closed"],
                                 expected)
                self.assertEqual(launcher._hidden.calls, [("close",)])


class OffMacTest(unittest.TestCase):
    """Off macOS and Windows nothing of a hidden session starts: the launcher refuses before anything, and the add-on
    never registers one even when its environment says so (a forged or inherited environment)."""

    def test_only_macos_and_windows_are_supported(self):
        self.assertTrue(headless_window.supported("darwin"))
        self.assertTrue(headless_window.supported("win32"))
        for platform in ("linux", "cygwin", "freebsd14"):
            self.assertFalse(headless_window.supported(platform), platform)

    def test_the_launcher_refuses_elsewhere_before_anything_starts(self):
        started = []
        window = HiddenWindow("claude-code", tempfile.gettempdir(), binary="Angelo", platform="linux",
                              popen=lambda *a, **k: started.append(a), others_running=lambda binary: False)
        with self.assertRaises(HeadlessUnavailable):
            window.open(str(Path(tempfile.gettempdir()) / "scene.blend"))
        self.assertEqual(started, [])
        self.assertFalse(window.opened)

    def test_the_add_on_registers_a_hidden_session_only_where_it_is_supported(self):
        source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/__init__.py").read_text(
            encoding="utf-8")
        self.assertIn("if headless_window_app.active() and headless_window.supported():", source)


class WindowsLaunchTest(unittest.TestCase):
    """How the hidden app starts on Windows (``launch_options``), with stand-ins for the handle calls: the pipe's read
    end is its one inherited handle, and nothing shows (no console, no busy cursor)."""

    def options(self):
        marked = []
        info = lambda: SimpleNamespace(dwFlags=0, wShowWindow=1, lpAttributeList=None)
        options, token = headless_window.launch_options(7, "win32", handle_of=lambda fd: 1000 + fd,
                                                        inheritable=lambda *args: marked.append(args),
                                                        startupinfo=info)
        return options, token, marked

    def test_the_pipe_is_the_one_inherited_handle_and_its_token(self):
        options, token, marked = self.options()
        self.assertEqual(token, 1007, "the app finds the pipe by its handle")
        self.assertEqual(marked, [(1007, True)], "handle_list admits inheritable handles only")
        self.assertEqual(options["startupinfo"].lpAttributeList, {"handle_list": [1007]})
        self.assertTrue(options["close_fds"])
        self.assertNotIn("pass_fds", options)

    def test_nothing_shows_and_the_client_can_neither_interrupt_nor_end_it(self):
        options, _token, _marked = self.options()
        info, flags = options["startupinfo"], options["creationflags"]
        self.assertTrue(info.dwFlags & headless_window.STARTF_FORCEOFFFEEDBACK, "no busy cursor")
        self.assertEqual(info.wShowWindow, 0, "SW_HIDE")
        for flag in (headless_window.CREATE_NO_WINDOW, headless_window.CREATE_NEW_PROCESS_GROUP,
                     headless_window.CREATE_BREAKAWAY_FROM_JOB):
            self.assertTrue(flags & flag, hex(flag))

    def test_a_job_that_forbids_breaking_away_starts_it_inside_the_job(self):
        options, _token, _marked = self.options()
        calls = []

        def popen(command, **given):
            calls.append(given["creationflags"])
            if given["creationflags"] & headless_window.CREATE_BREAKAWAY_FROM_JOB:
                error = OSError("access denied")
                error.winerror = 5
                raise error
            return "child"
        self.assertEqual(headless_window._popen_windows(popen, ["Angelo.exe"], options), ("child", True),
                         "inside the client's job: said to the app (break-it NIT-5)")
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[1] & headless_window.CREATE_BREAKAWAY_FROM_JOB)
        self.assertEqual(headless_window._popen_windows(lambda command, **given: "free", ["Angelo.exe"], options),
                         ("free", False))
        hidden = FakeHidden(opened=True, shown={"shown": True, "front": True, "ends_with_app": True,
                                                "warning": headless_window.IN_JOB})
        launcher = LauncherWiringTest.launcher(self, hidden)
        told = launcher.hidden_tool("angelo_show", {})["structuredContent"]
        self.assertTrue(told["ends_with_app"])
        self.assertIn("save in Angelo", told["warning"])

        def missing(command, **given):
            raise FileNotFoundError(2, "no such file")
        with self.assertRaises(FileNotFoundError):
            headless_window._popen_windows(missing, ["Angelo.exe"], options)

    def test_posix_passes_the_descriptor_in_a_session_of_its_own(self):
        self.assertEqual(headless_window.launch_options(7, "darwin"),
                         ({"pass_fds": (7,), "start_new_session": True}, 7))

    def test_the_app_finds_the_pipe_by_its_token(self):
        self.assertEqual(headless_window.pipe_descriptor("12", "darwin"), 12)
        self.assertEqual(headless_window.pipe_descriptor("1007", "win32", open_handle=lambda h, mode: h - 1000), 7)
        for token in (None, "", "x", "-1", "1.5"):
            self.assertIsNone(headless_window.pipe_descriptor(token, "win32", open_handle=lambda h, mode: 1), token)
        self.assertIsNone(headless_window.pipe_descriptor("1007", "win32",
                                                          open_handle=lambda h, mode: (_ for _ in ()).throw(OSError())))

    def test_the_executable_is_angelo_exe_in_the_install_folder(self):
        root = Path(tempfile.mkdtemp(prefix="shwin-")).resolve()
        self.addCleanup(shutil.rmtree, root, True)
        python = root / "2.2" / "python" / "bin" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"")
        (root / headless_window.windows_executable_name()).write_bytes(b"")
        (root / headless_window.windows_executable_name()).chmod(0o755)
        self.assertEqual(headless_window.windows_executable_name(), "Angelo.exe", "angelo_identity.json")
        self.assertEqual(headless_window.angelo_binary(python, "win32"), root / "Angelo.exe")


class ToolContractTest(unittest.TestCase):
    def test_the_hidden_tools_are_agent_tools_and_the_app_can_never_approve(self):
        self.assertTrue(HIDDEN_NAMES <= AGENT_NAMES)
        answer = next(tool for tool in AGENT_TOOLS if tool["name"] == "angelo_answer_approval")
        self.assertIn("You can only decline", answer["description"])

    def test_open_file_takes_a_file_and_caps(self):
        tool = next(tool for tool in AGENT_TOOLS if tool["name"] == "angelo_open_file")
        properties = tool["inputSchema"]["properties"]
        self.assertEqual(
            set(properties),
            {"file", "mode", "output", "in_place", "preview", "include_signatures", "caps", "profile", "studios"},
        )
        self.assertEqual(properties["mode"]["enum"], ["background", "hidden", "auto"])
        self.assertEqual(set(properties["caps"]["properties"]), {"minutes", "usd", "tokens"})


if __name__ == "__main__":
    unittest.main()
