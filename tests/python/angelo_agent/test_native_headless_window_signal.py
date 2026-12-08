# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The hand-over requests a hidden-window session's app takes (``headless_window_signal``): POSIX signals on macOS,
the session's named events on Windows, one interface. Real signals and real events on the platform that has them,
the mapping everywhere. Contract: doc/angelo/mcp_headless_window.rst, "Hand-over"."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import queue
import secrets
import signal
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

from host_test_policy import environment_skip
from host_waits import CAP_S, until

ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDONS))
from angelo_agent import headless_window_signal as requests  # noqa: E402
from angelo_agent import process_identity  # noqa: E402

POSIX = unittest.skipIf(sys.platform == "win32", environment_skip("SIGUSR1/SIGUSR2 are POSIX"))
WINDOWS = unittest.skipUnless(sys.platform == "win32", environment_skip("named events are Windows'"))


class MappingTest(unittest.TestCase):
    def test_each_request_is_one_message_of_the_session(self):
        self.assertEqual(requests.MESSAGES[requests.REVEAL], {"show": True, "by": "person"})
        self.assertEqual(requests.MESSAGES[requests.CANCEL], {"cancel_show": True})
        self.assertEqual(requests.MESSAGES[requests.END], {"close": True, "by": "terminated"})
        self.assertNotIn(requests.KILL, requests.MESSAGES, "a kill is never a message: the process just ends")

    def test_an_event_name_needs_the_sessions_id_and_a_request(self):
        session = secrets.token_hex(16)
        self.assertEqual(requests.event_name(session, requests.REVEAL), "Local\\AngeloHidden-%s-reveal" % session)
        for bad in ("", "s" * 32, session.upper(), session + "0", None, 5, "..\\" + session[3:]):
            with self.subTest(session=bad), self.assertRaises(ValueError):
                requests.event_name(bad, requests.REVEAL)
        with self.assertRaises(ValueError):
            requests.event_name(session, requests.KILL)

    def test_windows_sends_through_its_own_route_with_the_session_and_start(self):
        seen = []
        self.assertTrue(requests.send(4242, requests.END, "s", "t0", platform="win32",
                                      kill=lambda *a: self.fail("os.kill is TerminateProcess on Windows"),
                                      windows=lambda *args: seen.append(args) or True))
        self.assertEqual(seen, [(4242, requests.END, "s", "t0")])

    def test_a_request_that_cannot_be_sent_is_not_sent(self):
        for error in (ProcessLookupError(), PermissionError(), OverflowError("signed integer is greater than maximum"),
                      OSError(2, "no such event")):
            def fail(*args, error=error):
                raise error
            self.assertFalse(requests.send(2 ** 40, requests.REVEAL, "s", platform="linux", kill=fail))
            self.assertFalse(requests.send(2 ** 40, requests.REVEAL, "s", platform="win32", windows=fail))
        self.assertFalse(requests.send(1, requests.REVEAL, "s", platform="win32", windows=lambda *a: False))


@POSIX
class PosixTest(unittest.TestCase):
    def setUp(self):
        saved = {number: signal.getsignal(number) for number in requests.numbers().values()
                 if number != getattr(signal, "SIGKILL", None)}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in saved.items()])

    def test_the_requests_are_the_signals_macos_sessions_took(self):
        sent = []
        for request in (requests.REVEAL, requests.CANCEL, requests.END, requests.KILL):
            self.assertTrue(requests.send(7, request, "s", kill=lambda pid, number: sent.append(number)))
        self.assertEqual(sent, [signal.SIGUSR2, signal.SIGUSR1, signal.SIGTERM, signal.SIGKILL])

    def test_listen_queues_each_signal_as_its_message_and_stop_ignores_a_second_reveal(self):
        inbox = queue.Queue()
        requests.listen("s" * 32, inbox.put)
        os.kill(os.getpid(), signal.SIGUSR2)
        os.kill(os.getpid(), signal.SIGUSR1)
        self.assertEqual([inbox.get(timeout=CAP_S), inbox.get(timeout=CAP_S)],
                         [{"show": True, "by": "person"}, {"cancel_show": True}])
        requests.stop(keep_end=True)
        self.assertEqual(signal.getsignal(signal.SIGUSR2), signal.SIG_IGN)
        self.assertNotEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL, "the record still names the session")
        requests.stop()
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL, "Blender's own again")


@WINDOWS
class WindowsEventsTest(unittest.TestCase):
    def setUp(self):
        self.session, self.inbox = secrets.token_hex(16), queue.Queue()
        self.addCleanup(requests.stop)

    def test_each_request_reaches_the_listening_session_by_its_event(self):
        requests.listen(self.session, self.inbox.put)
        for request in (requests.REVEAL, requests.CANCEL, requests.END):
            self.assertTrue(requests.send(os.getpid(), request, self.session))
            self.assertEqual(self.inbox.get(timeout=CAP_S), {"requests": [requests.MESSAGES[request]]})
        self.assertFalse(requests.send(os.getpid(), requests.REVEAL, secrets.token_hex(16)), "another session")

    def test_requests_signalled_together_arrive_as_one_batch_in_order(self):
        """Codex 5c943aa4dd4 MUST 4 / 08a6c51b8bd SHOULD: the real listener, with REVEAL, CANCEL and END all signalled
        before it wakes (its thread held until then), puts them in one message in that order, so the main thread
        drains a reveal and the person's answer together."""
        held = []

        class HeldThread(requests.threading.Thread):
            def start(self):
                held.append(self)
        with unittest.mock.patch.object(requests.threading, "Thread", HeldThread):
            requests.listen(self.session, self.inbox.put)
        for request in (requests.END, requests.REVEAL, requests.CANCEL):   # Signalled out of order, all pending.
            self.assertTrue(requests.send(os.getpid(), request, self.session))
        requests.threading.Thread.start(held[0])
        self.assertEqual(self.inbox.get(timeout=CAP_S), {"requests": [requests.MESSAGES[requests.REVEAL],
                                                                      requests.MESSAGES[requests.CANCEL],
                                                                      requests.MESSAGES[requests.END]]})
        self.assertTrue(self.inbox.empty(), "one message, not three")

    def test_a_session_whose_event_already_exists_never_listens(self):
        requests.listen(self.session, self.inbox.put)
        with self.assertRaises(OSError):
            requests._windows_listen(self.session, self.inbox.put)

    def test_stop_closes_the_events_so_no_request_reaches_the_persons_window(self):
        requests.listen(self.session, self.inbox.put)
        requests.stop()
        self.assertFalse(requests.send(os.getpid(), requests.REVEAL, self.session))

    def test_kill_needs_the_start_of_the_very_process_it_ends(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (child.kill(), child.wait()))
        start = until(lambda: process_identity.started(child.pid), what="the child's start identity")
        self.assertFalse(requests.send(child.pid, requests.KILL, self.session, "Thu Jan 1 00:00:00 1970"))
        self.assertIsNone(child.poll(), "another start: never terminated")
        self.assertFalse(requests.send(child.pid, requests.KILL, self.session, start))
        self.assertIsNone(child.poll(), "its start, but not Angelo's image (break-it NIT-2): never terminated")
        seen = []
        with unittest.mock.patch.object(requests, "_angelo", side_effect=lambda image: seen.append(image) or
                                        os.path.normcase(image) == os.path.normcase(sys.executable)):
            self.assertTrue(requests.send(child.pid, requests.KILL, self.session, start))
        self.assertEqual([os.path.normcase(image) for image in seen], [os.path.normcase(sys.executable)],
                         "the image read on the handle it terminates")
        self.assertIsNotNone(child.wait(timeout=CAP_S))

    def test_the_events_are_this_users_only_and_labelled_as_its_integrity(self):
        """Break-it SHOULD-4/NIT-1: read back from each event, not from the SDDL text that built them."""
        from angelo_agent import cli_pipe_windows, windows_private
        requests.listen(self.session, self.inbox.put)
        api = windows_private._api()
        ctypes, wintypes, advapi32, kernel32 = api
        advapi32.GetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                                             ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                             ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        advapi32.GetSecurityDescriptorControl.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.WORD),
                                                          ctypes.POINTER(wintypes.DWORD))
        open_event = ctypes.WinDLL("kernel32", use_last_error=True).OpenEventW
        open_event.restype, open_event.argtypes = wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        user = cli_pipe_windows.this_user()
        for request in requests.EVENTS:
            handle = open_event(0x00020000, False, requests.event_name(self.session, request))   # READ_CONTROL
            self.assertTrue(handle, request)
            try:
                dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
                status = advapi32.GetSecurityInfo(handle, 6, 0x4, None, None, ctypes.byref(dacl), None,
                                                  ctypes.byref(descriptor))   # SE_KERNEL_OBJECT, DACL
                self.assertEqual(status, 0)
                control, revision = wintypes.WORD(), wintypes.DWORD()
                advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision))
                aces = windows_private._ace_list(api, dacl)
                kernel32.LocalFree(descriptor)
            finally:
                kernel32.CloseHandle(handle)
            self.assertTrue(control.value & 0x1000, "protected: nothing inherited (SE_DACL_PROTECTED)")
            self.assertEqual([ace[3] for ace in aces], [user], "one entry: this user, no other principal")
        self.assertIn("S:(ML;;NWNR;;;HI)", cli_pipe_windows.user_only_sddl(user, cli_pipe_windows.HIGH_INTEGRITY),
                      "an elevated session's events refuse non-elevated processes")


if __name__ == "__main__":
    unittest.main()
