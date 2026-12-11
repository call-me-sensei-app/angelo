# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit coverage of fixed startup-list construction in ``script_confinement_startup.os_startup``.

Checks the entries returned by ``os_startup()`` (with the Windows known-folder lookup mocked), including
Windows per-user PowerShell profile folders under default and redirected Documents paths.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from host_test_policy import environment_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import script_confinement_startup as startup  # noqa: E402


class FixedStartupPlaces(unittest.TestCase):
    def test_powershell_profiles_in_documents_are_held_on_windows(self):
        with patch.object(startup, "_windows_documents", return_value=None):
            found = startup.os_startup(environ={"APPDATA": "A"}, platform="win32", home="H")
        for name in ("PowerShell", "WindowsPowerShell"):
            self.assertIn(os.path.join("H", "Documents", name), found)

    def test_a_redirected_documents_folder_is_followed(self):
        redirected = os.path.join("D", "OneDrive", "Documents")
        with patch.object(startup, "_windows_documents", return_value=redirected):
            found = startup.os_startup(environ={"APPDATA": "A"}, platform="win32", home="H")
        for name in ("PowerShell", "WindowsPowerShell"):
            self.assertIn(os.path.join(redirected, name), found)
            self.assertIn(os.path.join("H", "Documents", name), found)

    def test_other_platforms_keep_powershell_under_the_hidden_config_folder(self):
        for platform in ("linux", "darwin"):
            found = startup.os_startup(environ={}, platform=platform, home="H")
            self.assertFalse([path for path in found if "PowerShell" in path], platform)

    def test_the_known_folder_is_none_off_windows(self):
        if sys.platform == "win32":
            self.skipTest(environment_skip("This checks the fallback off Windows."))
        self.assertIsNone(startup._windows_documents())


if __name__ == "__main__":
    unittest.main()
