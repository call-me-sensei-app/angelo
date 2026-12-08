# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A safety reload's suspended add-on load handlers go back exactly as a file load keeps them (restore_load_handlers
.resume): a Python function, or a method of one, whose own attributes carry Blender's persistent mark
(``BPY_app_handlers_reset``, bpy_app_handlers.cc); a callable object that carries the mark, or an unmarked function, a
load drops, so resume leaves it out too (handlers audit r3)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

from angelo_agent import restore_load_handlers


def marked(*_args):
    pass


marked._bpy_persistent = None   # What bpy.app.handlers.persistent stores.


def unmarked(*_args):
    pass


class Owner:
    def handler(self, *_args):
        pass


Owner.handler._bpy_persistent = None   # A method of a marked function.


class CallableObject:
    _bpy_persistent = True   # A class attribute: no function carries the mark.

    def __call__(self, *_args):
        pass


class Proxy:
    """A callable that only exposes a marked function as ``__func__`` (an instance attribute, so it is that function,
    not a method bound from it): Blender unwraps a real method alone."""

    def __init__(self):
        self.__func__ = marked

    def __call__(self, *_args):
        pass


class ResumeTests(unittest.TestCase):
    def test_it_puts_back_what_a_load_keeps_and_nothing_else(self):
        method, thing, proxy = Owner().handler, CallableObject(), Proxy()
        self.assertIs(proxy.__func__, marked)
        callbacks = []
        restore_load_handlers.resume([(callbacks, [marked, unmarked, method, thing, proxy])])
        self.assertEqual(callbacks, [marked, method])

    def test_one_already_there_is_not_added_twice(self):
        callbacks = [marked]
        restore_load_handlers.resume([(callbacks, [marked])])
        self.assertEqual(callbacks, [marked])


if __name__ == "__main__":
    unittest.main()
