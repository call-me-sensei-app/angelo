# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a Linux install stands in the apps menu (linux_apps_menu): offered when absent or stale, left alone when the
entry starts this install or another install that is still there, refreshed at startup only when stale, and never on
macOS, Windows or a sandboxed package."""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE.parents[2] / "scripts/modules"))   # _bpy_internal.platform.freedesktop
from angelo_agent import linux_apps_menu as menu  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

# The tests that write this host's own paths into an entry run where those paths are POSIX, as on Linux.
POSIX_PATHS = unittest.skipUnless(os.name == "posix", environment_skip(
    "a desktop entry holds POSIX paths: a Windows temp path's backslashes are escapes there"))


class AppsMenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = {"XDG_DATA_HOME": str(root / "data")}
        self.app = root / "My Apps" / "Angelo-2.2.0-linux-x64"
        self.app.mkdir(parents=True)
        (self.app / "blender").write_text("")
        (self.app / "angelo").write_text("#!/bin/sh\n")
        (self.app / "angelo").chmod(0o755)   # executable, as the package ships it
        self.binary = str(self.app / "blender")

    def tearDown(self):
        self.tmp.cleanup()

    def entry(self, text):
        path = Path(menu.entry_path(self.env))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def state(self, platform="linux", **env):
        return menu.state(self.binary, platform, {**self.env, **env})

    def test_no_entry_is_offered(self):
        self.assertEqual(self.state(), "absent")
        self.assertTrue(menu.offer(self.binary, "linux", self.env))

    @POSIX_PATHS
    def test_an_entry_for_this_install_is_here_with_tryexec_or_a_quoted_exec(self):
        self.entry('[Desktop Entry]\nTryExec=%s\nExec="%s" %%f\n' % (self.app / "angelo", self.app / "angelo"))
        self.assertEqual(self.state(), "here")
        self.entry('[Desktop Entry]\nExec="%s" %%f\n' % (self.app / "angelo"))   # written before TryExec existed
        self.assertEqual(self.state(), "here")
        self.assertFalse(menu.offer(self.binary, "linux", self.env))

    @POSIX_PATHS
    def test_another_install_that_is_still_there_is_left_alone(self):
        other = Path(self.tmp.name, "Angelo-2.1.0-linux-x64")
        other.mkdir()
        (other / "angelo").write_text("")
        self.entry("[Desktop Entry]\nTryExec=%s\nExec=%s %%f\n" % (other / "angelo", other / "angelo"))
        self.assertEqual(self.state(), "elsewhere")
        calls = []
        self.assertFalse(menu.refresh_stale(self.binary, "linux", self.env, popen=lambda *a, **k: calls.append(a)))
        self.assertEqual(calls, [])

    def test_an_entry_whose_folder_is_gone_is_stale_and_refreshed_at_startup(self):
        self.entry('[Desktop Entry]\nTryExec=/home/me/Old Folder/angelo\nExec="/home/me/Old Folder/angelo" %f\n')
        self.assertEqual(self.state(), "stale")
        self.assertTrue(menu.offer(self.binary, "linux", self.env))
        calls = []
        self.assertTrue(menu.refresh_stale(self.binary, "linux", self.env,
                                           popen=lambda cmd, **kw: calls.append((cmd, kw)) or object()))
        (cmd, kw), = calls
        self.assertEqual(cmd[-2:], [self.binary, "--action=register"])
        self.assertTrue(cmd[2].endswith(os.path.join("platform", "freedesktop.py")), cmd)
        self.assertTrue(kw["start_new_session"], "in the background: a launch never waits for xdg-mime")

    @POSIX_PATHS
    def test_an_unquoted_old_entry_with_a_space_reads_as_its_first_word(self):
        # 2.2.0 betas before 4532021762b wrote Exec unquoted: GLib hid that entry, so it is stale and gets refreshed.
        self.entry("[Desktop Entry]\nExec=%s %%f\n" % (self.app / "blender"))
        self.assertEqual(menu.entry_target(menu.entry_path(self.env)), str(Path(self.tmp.name, "My")))
        self.assertEqual(self.state(), "stale")

    def test_never_offered_off_linux_or_in_a_sandboxed_package(self):
        for platform, env in (("darwin", {}), ("win32", {}), ("linux", {"SNAP": "/snap/angelo/1"}),
                              ("linux", {"FLATPAK_ID": "studio.angelo.Angelo"})):
            self.assertEqual(self.state(platform, **env), "unsupported", (platform, env))
            self.assertFalse(menu.offer(self.binary, platform, {**self.env, **env}))

    def test_a_start_failure_leaves_preferences_as_the_way(self):
        def refuse(*args, **kwargs):
            raise OSError("no python")
        self.assertIsNone(menu.register_async(self.binary, popen=refuse))


if __name__ == "__main__":
    unittest.main()
