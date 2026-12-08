# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The POSIX Fab owner suites (profile store, manual close and transition, diagnostics) on macOS and Linux.

Linux runs the same BrowserProcess, ProfileStore and manual-close owners as macOS (fab_browser_platform). These suites'
stand-in process facts are macOS-shaped (``ps`` text, a ``.app`` program), so on Linux each suite selects macOS's
process-fact readers, window owner, Chrome arguments, native profile holds and a stand-in macOS Chrome for its
duration; Linux's own /proc, parentage and X11 readers
are tested by test_native_fab_linux_owners.py and test_native_fab_linux_x11.py. Windows has its own owners.
"""
import sys
import unittest
from unittest.mock import patch

import host_test_policy

MACOS_CHROME = '/Applications/Fixture.app/Contents/MacOS/Chrome'   # The suites' stand-in macOS Chrome.
POSIX = sys.platform == 'darwin' or sys.platform.startswith('linux')
SKIP = host_test_policy.environment_skip('the POSIX Fab owners (fcntl); Windows runs test_native_fab_windows_*')


def module_fixture():
    """``(setUpModule, tearDownModule)`` for a POSIX owner suite."""
    patches = []

    def set_up():
        if sys.platform.startswith('linux'):
            from angelo_agent import fab_browser_ownership, fab_browser_manual_window, fab_browser_process, owned_paths
            patches.extend([patch.object(fab_browser_ownership, '_linux', return_value=False),
                            patch.object(owned_paths, 'FAB_NATIVE_HOLDS', True),
                            patch.object(fab_browser_manual_window, '_linux_owner', return_value=False),
                            patch.object(fab_browser_process, '_linux_arguments_apply', return_value=False),
                            patch.object(fab_browser_process, 'chrome_program', return_value=MACOS_CHROME)])
            for item in patches:
                item.start()

    def tear_down():
        while patches:
            patches.pop().stop()
    return set_up, tear_down


def require_posix():
    if not POSIX:
        raise unittest.SkipTest(SKIP)
