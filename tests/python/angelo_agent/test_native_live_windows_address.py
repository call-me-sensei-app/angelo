# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Window lookups take a tagged key: ``angelo_live_windows.Session`` or ``Address``, never a bare number.

2.3.0 R12 modules still hold some windows by address (the address-identity gate's baseline, converted in 2.4.0). They
pass ``Address(pointer)``; every other key is ``Session(session_uid)``. A lookup compares an address only with
addresses and a session number only with session numbers, so a session number equal to some window's address finds
nothing, an untagged number is refused (``test_native_window_key_kinds``), and after a window closes its address
(even one a new window took) finds only that new window, which is the old reuse risk the tag keeps visible. Areas and regions have no shared key lookup: each
module compares its own keys. Without Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/modules"))
import angelo_live_windows as live  # noqa: E402


class Window:
    def __init__(self, uid, address, screen=True):
        self.session_uid, self._address = uid, address
        self.screen = object() if screen else None

    def as_pointer(self):
        return self._address


class Manager:
    def __init__(self, *windows):
        self.windows = list(windows)


class AddressKeyTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = Window(7, 0x7F00_1000), Window(8, 0x7F00_2000)
        self.manager = Manager(self.a, self.b)

    def test_a_session_number_finds_its_window(self):
        self.assertIs(live.find(self.manager, live.Session(8)), self.b)

    def test_an_address_caller_finds_its_window(self):
        self.assertIs(live.find(self.manager, live.Address(0x7F00_1000)), self.a)

    def test_the_kinds_are_never_compared_with_each_other(self):
        self.assertIsNone(live.find(self.manager, live.Session(0x7F00_1000)))   # A session number, not an address.
        clash = Window(0x7F00_2000, 0x7F00_3000)   # A session number equal to another window's address.
        manager = Manager(self.b, clash)
        self.assertIs(live.find(manager, live.Address(0x7F00_2000)), self.b)
        self.assertIs(live.find(manager, live.Session(0x7F00_2000)), clash)
        self.assertIsNone(live.find(self.manager, live.Address(7)))
        self.assertNotEqual(live.Address(7), 7)
        self.assertEqual(len({live.Address(7), 7}), 2)

    def test_a_stale_address_after_its_window_closes_finds_nothing(self):
        key = live.Address(self.a.as_pointer())
        self.manager.windows.remove(self.a)
        self.assertIsNone(live.find(self.manager, key))
        self.assertIsNone(live.find(self.manager, key, live=False))
        self.assertFalse(live.between_screens(self.manager, key))

    def test_a_window_that_takes_a_closed_ones_address_is_what_the_address_finds(self):
        key = live.Address(self.a.as_pointer())
        self.manager.windows.remove(self.a)
        reuse = Window(11, 0x7F00_1000)   # A new window at the closed one's address: the risk the tag keeps visible.
        self.manager.windows.append(reuse)
        self.assertIs(live.find(self.manager, key), reuse)
        self.assertIsNone(live.find(self.manager, live.Session(7)))   # Its session number never comes back.

    def test_deferred_and_between_screens_keep_the_kind(self):
        opening = Window(9, 0x7F00_4000, screen=False)
        manager = Manager(self.a, opening)
        self.assertTrue(live.between_screens(manager, live.Address(0x7F00_4000)))
        self.assertFalse(live.between_screens(manager, live.Session(0x7F00_4000)))
        seen = []
        step = live.deferred(lambda: manager, live.Address(0x7F00_1000), lambda window: seen.append(window))
        step()
        self.assertEqual(seen, [self.a])

    def test_prune_keeps_each_kind_apart(self):
        tracked = {live.Session(8), live.Address(0x7F00_1000), live.Address(0x1234), live.Session(0x7F00_2000)}
        first = live.prune(self.manager.windows, tracked, lambda window: True)
        self.assertEqual(tracked, {live.Session(8), live.Address(0x7F00_1000)})
        self.assertIn(first, (self.a, self.b))


if __name__ == "__main__":
    unittest.main()
