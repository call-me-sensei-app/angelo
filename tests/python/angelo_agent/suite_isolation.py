# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The per-file entry: importing it first gives this process no real provider login unless it opts in.

Every Blender suite, host test and billed in-app driver starts with it (``provider_isolation.preamble_files``,
pinned by ``test_native_suite_isolation``), so a suite started by hand is isolated as ``run_native_suites.py`` isolates
it. What it does and the opt-ins are ``provider_isolation``'s docstring. In a host test (plain Python) it also installs
``thread_failures``: an uncaught exception in a thread the test starts fails that test, and it appends this checkout's
``scripts/addons_core`` to sys.path, so ``angelo_agent`` imports the same alone as in the full suite (a test's own
earlier entries still win; ``test_native_addon_path``). In every process it also stops git from looking for a
repository above this tree (``own_checkout.confine``). Inside an app it makes ``angelo_agent`` import from the source
the launcher named, the checkout's or the app's own (``eval_addon_source.install``).

A host test asks the machine's load guard before anything else (``scripts/angelo/load_guard.py``,
``guard_process``): on a machine that keeps a queue for its benchmark lock, the process exits 75 while another run
holds the lock and this one is not inside that run's slot, and says which slot command to use instead. So every way
of starting host tests (run_host_tests.py, ``python -m unittest``, the file itself) is refused alike.

Stub data-blocks take their ``session_uid`` from ``next_session_uid``: one process-wide counter, never reused, as
Blender's ``ID.session_uid`` never repeats within a session. ``id()`` does repeat once an object is freed, and
``card_identity`` remembers deleted session ids per document epoch, so a reused ``id()`` read as an earlier test's
deleted block (pinned by ``test_native_card_identity``). In a host test every test also starts with that memory empty
(``_fresh_identity_cache``): no test sees what another left there, in whatever order one process runs them.
"""

import functools
import itertools
import sys
import unittest
from pathlib import Path

import own_checkout
import provider_isolation

_HOST_TEST = not provider_isolation.in_blender()
if _HOST_TEST:   # Not beside another run's slot (load_guard), before anything else.
    _GUARD = str(Path(__file__).resolve().parents[3] / "scripts/angelo")
    if _GUARD not in sys.path:
        sys.path.append(_GUARD)   # Appended, as run_host_tests.py does: it shadows no test's import.
    import load_guard
    load_guard.guard_process("host tests")

STATE = provider_isolation.ensure()
# Git, for this process and what it starts, never finds a repository above this tree: a snapshot unpacked inside
# another checkout is not answered for by that checkout (own_checkout).
own_checkout.confine(Path(__file__).resolve().parents[3])

_SESSION_UIDS = itertools.count(1 << 40)   # Far above any literal session id a test writes by hand.


def next_session_uid():
    """A session id no other stub in this process has had or will have."""
    return next(_SESSION_UIDS)


def _fresh_identity_cache(original):
    """``unittest.TestCase.run`` with ``card_identity``'s deleted-block memory emptied before each test."""
    @functools.wraps(original)
    def run(self, result=None):
        gone = getattr(sys.modules.get("angelo_agent.card_identity"), "_GONE", None)
        if isinstance(gone, dict):
            gone.update(epoch=None, gone=set())
        return original(self, result)
    run.fresh_identity_cache = True
    return run


if not provider_isolation.in_blender():   # A host test: a thread's uncaught exception fails it (thread_failures).
    import thread_failures
    thread_failures.install()
    if not getattr(unittest.TestCase.run, "fresh_identity_cache", False):
        unittest.TestCase.run = _fresh_identity_cache(unittest.TestCase.run)
    import angelo_guard_twin  # noqa: F401  The grant authority's Python twin (no _bpy here; grant_authority).
    _ADDONS = str(Path(__file__).resolve().parents[3] / "scripts/addons_core")
    if _ADDONS not in sys.path:
        sys.path.append(_ADDONS)
else:   # Inside an app: angelo_agent imports from the source the launcher named (eval_addon_source), whatever the
    # script puts on sys.path next; a process started by hand decides it the same way (the checkout's or the app's).
    import eval_addon_source
    eval_addon_source.install()
