# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``AllowAddOnServers``' native layer as Python's guard drives it (addon_servers, bpy_angelo_listen.hh): every
``listen()`` in the process. The layer itself is the gtest ``bpy_angelo_listen_test`` and, in a built Angelo,
``test_blender_addon_server_startup``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import socket
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import addon_servers  # noqa: E402
from angelo_agent.managed_policy import Policy  # noqa: E402


class NativeLayer:
    """A stand-in for ``_bpy._angelo_listen``: records what the guard tells it."""

    def __init__(self):
        self.calls, self.refused, self.images = [], False, []

    def set_refused(self, token, refused):
        self.calls.append(("set_refused", token, refused))
        self.refused = refused

    def allow(self, token, fd):
        self.calls.append(("allow", token, fd))
        return True

    def done(self, token, fd):
        self.calls.append(("done", token, fd))

    def rescan(self):
        self.calls.append(("rescan",))

    def refusals(self):
        taken, self.images = self.images, []
        return taken

    def installed(self):
        return True


class NativeTests(unittest.TestCase):
    """Break-it delta review M1: Python's guard drives the native layer (bpy_angelo_listen.hh), which judges every
    listen() in the process, so a library that listens in native code is refused too."""

    def setUp(self):
        self.Socket = type("Socket", (socket.socket,), {})
        self.layer, self.token = NativeLayer(), object()
        self.guard = addon_servers.build(install=lambda hook: None, socket_class=self.Socket,
                                         genuine=lambda frame: frame.f_globals.get("__name__") == __name__,
                                         native=(self.layer, self.token))

    def test_the_native_layer_refuses_and_lifts_with_the_policy(self):
        self.assertTrue(self.guard.native())
        self.guard.arm(Policy(allow_add_on_servers=False), Policy(allow_add_on_servers=False))
        self.assertEqual(self.layer.calls[-1], ("set_refused", self.token, True))
        guard = addon_servers.build(install=lambda hook: None, socket_class=self.Socket,
                                    genuine=lambda frame: True, native=(self.layer, self.token))
        guard.arm(Policy(), Policy(allow_add_on_servers=False))
        guard.follow(Policy())
        self.assertEqual(self.layer.calls[-1][:3], ("set_refused", self.token, False))

    def test_a_listen_angelo_allows_passes_the_native_layer_for_its_descriptor_only(self):
        self.guard.arm(Policy(), Policy(allow_add_on_servers=False))
        sock = self.guard.permit(self.Socket(socket.AF_INET, socket.SOCK_STREAM))
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        fd = sock.fileno()
        self.assertEqual(self.layer.calls[-2:], [("allow", self.token, fd), ("done", self.token, fd)])

    def test_unmanaged_the_native_layer_is_never_asked(self):
        self.guard.arm(Policy(), Policy())
        sock = self.Socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        self.assertEqual([call for call in self.layer.calls if call[0] in ("allow", "set_refused")], [])

    def test_a_native_refusal_reaches_the_notice_with_the_modules_of_its_library(self):
        self.guard.arm(Policy(), Policy(allow_add_on_servers=False))
        self.layer.images = [addon_servers.__file__, "/nowhere/libzmq.dylib"]
        self.guard.follow(Policy(allow_add_on_servers=False))
        self.assertEqual(self.guard.refusals[-2], (addon_servers.__name__, "angelo_agent"),
                         "its own module, then its package: never a module that only sits beside it")
        self.assertEqual(self.guard.refusals[-1], ("/nowhere/libzmq.dylib",), "no module: the library itself")
        self.assertIn(("rescan",), self.layer.calls, "Windows' backstop each tick while refused")

    def test_outside_angelo_there_is_no_native_layer(self):
        self.assertIsNone(addon_servers.native(), "host Python has no _bpy")



if __name__ == "__main__":
    unittest.main()
