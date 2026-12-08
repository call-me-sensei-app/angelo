# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A third-party module imported on first use, for modules the wrapped-operation registry imports
(``wrapped_ops.registry``): the release gates import that registry under a bare ``python3`` with no numpy
(``test_native_codex_approval_hold``), so nothing on its import path may need a third-party package at import time
(``test_native_registry_bare_python`` guards it). ``np = lazy_import.module("numpy", globals(), "np")`` reads like
``import numpy as np``; the first attribute read imports numpy and rebinds the owner's ``np`` to it, so every later
read is the plain module."""

import importlib


class _Lazy:
    __slots__ = ("_name", "_owner", "_alias")

    def __init__(self, name, owner, alias):
        self._name, self._owner, self._alias = name, owner, alias

    def __getattr__(self, attribute):
        loaded = importlib.import_module(self._name)
        self._owner[self._alias] = loaded   # Later reads in the owner never come back here.
        return getattr(loaded, attribute)

    def __repr__(self):
        return "<%s, imported on first use>" % self._name


def module(name, owner, alias):
    """A stand-in for module ``name`` bound as ``alias`` in the ``owner`` globals, importing it on first use."""
    return _Lazy(name, owner, alias)
