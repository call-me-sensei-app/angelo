# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A lost display connection (the compositor or X server ends under a running Angelo) keeps the session for
File > Recover > Last Session and ends the process without its destructors, on Wayland and on X11, and its GPU start
record is released only when the server ended the connection (r2 review MUST-2): a connection this process's side
closed (a Wayland protocol error, xcb closing it for an extension the server lacks) can be the GPU stack's doing, and
then a start that never presented falls back to OpenGL as after a crash. On X11 the main thread alone keeps the
session and no other thread ends the process while it does (SHOULD-3).

Source-level: the GPU QA kit's lostconn step proves it on the GPUs; this keeps the wiring from going dead in a build no
step runs. On X11 the handler must be installed for the whole session: upstream installs it only around a few calls
(``USE_X11_ERROR_HANDLERS`` is off), so a lost X server reached Xlib's own handler, whose ``exit()`` runs destructors
against the lost connection, and the X11 path never ran (2.2.0 lane D, b1c7c846f0c: both GPUs).
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GHOST = ROOT / "intern/ghost/intern"


def _source(name):
    return (GHOST / name).read_text(encoding="utf-8")


def _active(source):
    """``source`` without comments and without the bodies of ``#ifdef``/``#if`` blocks whose macro no build defines
    (``USE_X11_ERROR_HANDLERS``, commented out upstream)."""
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"//[^\n]*", "", source)
    return re.sub(r"#ifdef USE_X11_ERROR_HANDLERS.*?#endif", "", source, flags=re.S)


def _function(source, signature):
    start = source.index(signature)
    body = source.index("{", start)
    depth, i = 0, body
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[body:i + 1]
        i += 1


class DisplayLost(unittest.TestCase):
    def test_x11_installs_its_io_error_handler_for_the_whole_session(self):
        source = _active(_source("GHOST_SystemX11.cc"))
        # The constructor's initializer list has braces of its own: everything up to the destructor.
        constructor = source[source.index("GHOST_SystemX11::GHOST_SystemX11()"):
                             source.index("GHOST_SystemX11::~GHOST_SystemX11()")]
        self.assertIn("XSetIOErrorHandler(GHOST_X11_ApplicationIOErrorHandler)", constructor)

    def test_each_backend_keeps_the_session_then_ends_without_destructors(self):
        for name, signature in (("GHOST_SystemX11.cc", "int GHOST_X11_ApplicationIOErrorHandler(Display *"),
                                ("GHOST_SystemWayland.cc", "static void ghost_wl_display_report_error(")):
            with self.subTest(name):
                handler = _function(_active(_source(name)), signature)
                kept = handler.index("display_lost_fn(")
                self.assertLess(kept, handler.index("_exit(1)"))
                self.assertNotRegex(handler, r"(?<![_\w])exit\(")

    def test_each_backend_says_whether_the_server_ended_it(self):
        wayland = _function(_active(_source("GHOST_SystemWayland.cc")), "static void ghost_wl_display_report_error(")
        self.assertRegex(wayland, r"display_lost_fn\(ELEM\(ecode, EPIPE, ECONNRESET[^)]*\)\)")
        self.assertNotIn("EPROTO", re.search(r"display_lost_fn\([^;]*;", wayland).group(0))
        x11 = _active(_source("GHOST_SystemX11.cc"))
        gone = _function(x11, "static bool ghost_x11_server_gone(Display *")
        self.assertRegex(gone, r"has_error\(connection\) == 1")   # XCB_CONN_ERROR only: the socket failed
        handler = _function(x11, "int GHOST_X11_ApplicationIOErrorHandler(Display *")
        self.assertIn("display_lost_fn(ghost_x11_server_gone(display))", handler)

    def test_x11_keeps_the_session_on_the_main_thread_and_no_thread_ends_it_mid_write(self):
        x11 = _active(_source("GHOST_SystemX11.cc"))
        handler = _function(x11, "int GHOST_X11_ApplicationIOErrorHandler(Display *")
        self.assertIn("std::this_thread::get_id() == ghost_x11_main_thread", handler)
        self.assertNotIn("SYS_gettid", x11)   # Linux-only; the BSDs build this backend too (NIT-1)
        self.assertIn("compare_exchange_strong", handler)
        other = handler[handler.index("else {"):handler.index("_exit(1)")]
        self.assertIn("GHOST_X11_LOST_IDLE", other)
        self.assertIn("GHOST_X11_LOST_KEEPING", other)   # waits while the main thread writes
        self.assertRegex(other, r"ms < \d+")             # bounded either way
        self.assertIn("said.exchange(true)", handler)    # the reason is printed once, whichever threads fail

    def test_the_window_manager_registers_what_keeps_the_session(self):
        source = (ROOT / "source/blender/windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        self.assertIn("setDisplayLostFn(wm_ghost_display_lost)", source.replace(" ", ""))
        lost = _function(source, "static void wm_ghost_display_lost(const bool server_gone)")
        self.assertIn("wm_exit_session_recovery_write", lost)
        self.assertLess(lost.index("wm_exit_project_data_store(bmain)"), lost.index("wm_exit_session_recovery_write"))
        # First, before anything that can return, with the cause.
        self.assertLess(lost.index("WM_angelo_gpu_startup_display_lost(server_gone);"), lost.index("return"))

    def test_the_gpu_record_is_released_only_when_the_server_ended_it(self):
        source = _active((ROOT / "source/blender/windowmanager/intern/wm_angelo_gpu_startup.cc").read_text(
            encoding="utf-8"))
        released = _function(source, "void WM_angelo_gpu_startup_display_lost(const bool server_gone)")
        self.assertRegex(released, r"if \(server_gone\) \{\s*wm::angelo::stop_watching\(\);\s*\}")
        self.assertEqual(released.count("stop_watching"), 1)


if __name__ == "__main__":
    unittest.main()
