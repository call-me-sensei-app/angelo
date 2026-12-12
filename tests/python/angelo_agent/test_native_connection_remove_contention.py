# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Removing a connection stays possible while another Angelo window or worker holds a chat's file.

``Controller.invalidate_runtime`` clears runtime state in memory and persists it; when another Angelo process
holds the chat's lease (``JournalLeased``) or a worker owns it (``JournalHosted``), the invalidation must
defer the write via ``_save_owed`` instead of raising out of Preferences > AI Providers.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import errno
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.session_journal import JournalHosted  # noqa: E402
from angelo_agent.session_lease import JournalLeased  # noqa: E402


class RemovalContentionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.controller = Controller(temporary.name)
        self.addCleanup(self.controller.close)

    def test_invalidate_runtime_defers_save_on_lease_or_hosted_refusal(self):
        for error in (JournalLeased("held by another window"), JournalHosted("held by worker")):
            with self.subTest(error=type(error).__name__):
                self.controller._save_owed = False
                with mock.patch.object(self.controller, "save", side_effect=error):
                    self.controller.invalidate_runtime()
                self.assertTrue(self.controller._save_owed)

    def test_invalidate_runtime_still_propagates_other_io_errors(self):
        self.controller._save_owed = False
        with mock.patch.object(self.controller, "save", side_effect=OSError(errno.EIO, "disk failure")):
            with self.assertRaises(OSError):
                self.controller.invalidate_runtime()
        self.assertFalse(self.controller._save_owed)


if __name__ == "__main__":
    unittest.main()
