# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every other Angelo process starts as the executable C checked, with the environment the person's launch gave this
one (app_launch.py), never through the shell launcher (break-it-linux-launch-path MUST-1, MUST-2).

On Linux the package's executable is ``blender`` and the person starts the ``angelo`` launcher beside it, which runs
``blender-launcher`` (the package's lib folder first on LD_LIBRARY_PATH, a newer system TBB preloaded); the executable
drops that preload for what it starts and keeps it in ANGELO_LAUNCH_LD_PRELOAD (creator.cc), and
``app_launch.child_environment`` gives it back to another Angelo. The launchers themselves look their tools up in the
system's folders first, so a program planted in a folder of the person's PATH never runs in a launch.
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import app_launch  # noqa: E402
from angelo_agent.app_launch import child_environment, launcher  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from own_binary import is_angelo  # noqa: E402

POSIX = unittest.skipUnless(os.name == "posix" and shutil.which("sh"), environment_skip("the launchers are POSIX sh"))
# A library the system installed: a root-only file every Linux host has (the shell, by what it resolves to).
SYSTEM_FILE = os.path.realpath(shutil.which("sh") or "/bin/sh")
ROOT_ONLY = unittest.skipUnless(sys.platform.startswith("linux") and app_launch._root_only(SYSTEM_FILE),
                                environment_skip("needs a root-owned system file"))
PRELOAD = {app_launch.LAUNCH_PRELOAD: SYSTEM_FILE, app_launch.RESTORE_PRELOAD: "/opt/mine.so"}
# LD_PRELOAD holds POSIX paths separated by colons: a Windows host's temporary path (a drive letter's colon) cannot be
# one, so the tests that put this host's own files into it run where the rule applies (the rule is Linux's).
POSIX_PATHS = unittest.skipUnless(os.name == "posix", environment_skip("LD_PRELOAD entries are POSIX paths"))


def package(root, launcher_mode=0o755):
    """A package-shaped folder: the shipped launchers and a stand-in executable that records how it was started."""
    app = Path(root) / "Angelo-2.2.0-linux-x64"
    (app / "lib").mkdir(parents=True)
    for name in ("angelo", "blender-launcher"):
        shutil.copy(ROOT / "release/bin" / name, app / name)
        (app / name).chmod(0o755)
    (app / "angelo").chmod(launcher_mode)
    blender = app / "blender"
    blender.write_text('#!/bin/sh\nprintf "%s\\n" "$$" "$LD_LIBRARY_PATH" "$PATH" "$@" > "${0%/*}/started.txt"\n'
                       'printf "%s" "${ANGELO_LAUNCH_LD_PRELOAD-unset}" > "${0%/*}/record.txt"\n')
    blender.chmod(0o755)
    return app


class ChildEnvironment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = package(self.tmp.name)
        self.binary = str(self.app / "blender")
        # As child_environment joins it (os.path), so the Linux rule reads the same on every host.
        self.lib = os.path.join(os.path.dirname(self.binary), "lib")

    @ROOT_ONLY
    def test_linux_puts_the_package_lib_first_and_the_launchers_preload_back(self):
        env = child_environment({"LD_LIBRARY_PATH": "/elsewhere:%s" % self.lib, "LD_PRELOAD": "/opt/mine.so",
                                 "HOME": "/h"}, self.binary, "linux", PRELOAD)
        self.assertEqual(env["LD_LIBRARY_PATH"], "%s:/elsewhere" % self.lib)   # first, once
        self.assertEqual(env["LD_PRELOAD"], SYSTEM_FILE)
        self.assertEqual(env["BLENDER_RESTORE_LD_PRELOAD"], "/opt/mine.so")   # what the child gives its children
        self.assertEqual(env["HOME"], "/h")

    def test_a_cleaned_environment_gets_them_too_and_no_preload_leaves_ld_preload_alone(self):
        env = child_environment({"HOME": "/h"}, self.binary, "linux", {})
        self.assertEqual(env, {"HOME": "/h", "LD_LIBRARY_PATH": self.lib})
        self.assertNotIn("LD_PRELOAD", child_environment({"HOME": "/h"}, "/build/bin/blender", "linux", {}))

    def test_macos_and_windows_leave_the_environment_as_given(self):
        for platform in ("darwin", "win32"):
            self.assertIsNone(child_environment(None, self.binary, platform, PRELOAD))
            self.assertEqual(child_environment({"A": "1"}, self.binary, platform, PRELOAD), {"A": "1"})

    @POSIX_PATHS
    def test_no_python_value_decides_the_preload_only_the_guarded_environ_at_each_start(self):
        # r2 review MUST-1: a module-level cache was data a confined script could add a key to.
        self.assertFalse([name for name, value in vars(app_launch).items()
                          if not name.startswith("__") and isinstance(value, (dict, list, set))])
        bundled = self.app / "lib" / "libtbb.so.12"
        bundled.write_bytes(b"\x7fELF")
        with mock.patch.dict(os.environ, {app_launch.LAUNCH_PRELOAD: str(bundled)}):
            self.assertEqual(child_environment({}, self.binary, "linux")["LD_PRELOAD"], str(bundled))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(app_launch.LAUNCH_PRELOAD, None)
            self.assertNotIn("LD_PRELOAD", child_environment({}, self.binary, "linux"))
        # The environment a caller built never supplies it.
        self.assertNotIn("LD_PRELOAD", child_environment({app_launch.LAUNCH_PRELOAD: str(bundled)}, self.binary,
                                                         "linux", {}))

    @POSIX_PATHS
    def test_only_a_library_the_package_or_the_system_installed_is_preloaded(self):
        bundled = self.app / "lib" / "libtbb.so.12"
        bundled.write_bytes(b"\x7fELF")
        planted = Path(self.tmp.name) / "workspace" / "x.so"   # a folder the person (and a script) can write
        planted.parent.mkdir()
        planted.write_bytes(b"\x7fELF")
        lib = str(self.app / "lib")
        self.assertTrue(app_launch.installed_library(str(bundled), lib))
        self.assertFalse(app_launch.installed_library(str(planted), lib))
        self.assertFalse(app_launch.installed_library("libtbb.so.12", lib))           # not a path ld.so judged
        self.assertFalse(app_launch.installed_library(str(self.app / "lib/absent.so"), lib))
        link = self.app / "lib" / "libtbb.so"   # a link in the package's lib pointing out of it is judged by its target
        link.symlink_to(planted)
        self.assertFalse(app_launch.installed_library(str(link), lib))
        environ = {app_launch.LAUNCH_PRELOAD: "%s:%s %s" % (planted, bundled, link),
                   app_launch.RESTORE_PRELOAD: "/opt/mine.so"}
        self.assertEqual(app_launch.launch_preload(lib, environ), (str(bundled), "/opt/mine.so"))
        env = child_environment({}, self.binary, "linux", {app_launch.LAUNCH_PRELOAD: str(planted)})
        self.assertNotIn("LD_PRELOAD", env)
        self.assertNotIn(app_launch.RESTORE_PRELOAD, env)

    @ROOT_ONLY
    def test_a_system_library_counts_only_in_root_only_folders(self):
        self.assertTrue(app_launch._root_only(SYSTEM_FILE))
        self.assertFalse(app_launch._root_only(self.tmp.name))
        self.assertTrue(app_launch.installed_library(SYSTEM_FILE, str(self.app / "lib")))

    @POSIX_PATHS
    def test_a_library_an_agent_script_wrote_or_named_never_loads(self):
        from angelo_agent import owned_paths
        bundled = self.app / "lib" / "libtbb.so.12"
        bundled.write_bytes(b"\x7fELF")
        environ = {app_launch.LAUNCH_PRELOAD: str(bundled), app_launch.RESTORE_PRELOAD: str(bundled)}
        with mock.patch.object(owned_paths, "script_made", lambda path: True):
            self.assertEqual(app_launch.launch_preload(str(self.app / "lib"), environ), ("", ""))
            self.assertNotIn("LD_PRELOAD", child_environment({}, self.binary, "linux", environ))

    def test_with_nothing_installed_to_preload_the_given_preload_is_judged_as_the_restore_value(self):
        # r4 review NIT-C: env's own LD_PRELOAD passes only without what an agent script wrote or named.
        from angelo_agent import owned_paths
        given = {"LD_PRELOAD": "/opt/mine.so:/workspace/x.so", "HOME": "/h"}
        with mock.patch.object(owned_paths, "script_made", lambda path: path.endswith("x.so")):
            self.assertEqual(child_environment(dict(given), self.binary, "linux", {})["LD_PRELOAD"], "/opt/mine.so")
            only = child_environment({"LD_PRELOAD": "/workspace/x.so"}, self.binary, "linux", {})
        self.assertNotIn("LD_PRELOAD", only)
        self.assertEqual(child_environment(dict(given), self.binary, "linux", {})["LD_PRELOAD"], given["LD_PRELOAD"])

    def test_cleaned_environments_never_carry_the_record(self):
        # NIT-7: the record reaches only another Angelo (child_environment); an allow-listed child drops it.
        from angelo_agent import essential_environment
        with mock.patch.dict(os.environ, {app_launch.LAUNCH_PRELOAD: SYSTEM_FILE}):
            self.assertNotIn(app_launch.LAUNCH_PRELOAD, essential_environment.environment((), None, "linux"))


class Launcher(unittest.TestCase):
    """What a program outside Angelo starts (the apps menu, Godot): the launcher by what it is, never C's verdict."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_the_executable_launcher_beside_the_executable(self):
        app = package(self.tmp.name)
        self.assertEqual(launcher(app / "blender", "linux"), str(app / "angelo"))
        self.assertEqual(launcher(app / "angelo", "linux"), str(app / "angelo"))
        for platform in ("darwin", "win32"):
            self.assertEqual(launcher(app / "blender", platform), str(app / "blender"))

    def test_a_development_build_has_none(self):
        bare = Path(self.tmp.name) / "build" / "bin"
        bare.mkdir(parents=True)
        (bare / "blender").write_text("")
        self.assertEqual(launcher(bare / "blender", "linux"), str(bare / "blender"))

    @unittest.skipUnless(os.name == "posix", environment_skip("a file's execute permission is a POSIX mode"))
    def test_one_that_is_not_executable_or_a_link_is_not_the_launcher(self):
        app = package(self.tmp.name, launcher_mode=0o644)
        self.assertEqual(launcher(app / "blender", "linux"), str(app / "blender"))
        (app / "angelo").unlink()
        (app / "angelo").symlink_to(app / "blender-launcher")
        self.assertEqual(launcher(app / "blender", "linux"), str(app / "blender"))


class ShippedLaunchers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    @POSIX
    def test_the_launchers_start_the_executable_with_the_package_environment(self):
        """release/bin/angelo and blender-launcher, as shipped: the arguments arrive, the package's lib folder is first
        on LD_LIBRARY_PATH, the person's PATH reaches the app, and exec keeps the pid."""
        app = package(self.tmp.name)
        env = dict(os.environ, LD_LIBRARY_PATH="/elsewhere/lib")
        child = subprocess.Popen([str(app / "angelo"), "--background", "a b"], env=env)
        self.assertEqual(child.wait(timeout=30), 0)
        pid, library_path, path, *arguments = (app / "started.txt").read_text().splitlines()
        self.assertEqual(arguments, ["--background", "a b"])
        self.assertEqual(library_path.split(":")[0], str((app / "lib").resolve()))
        self.assertEqual(path, env["PATH"])
        self.assertEqual(int(pid), child.pid)

    @POSIX
    def test_a_tool_planted_on_the_persons_path_never_runs(self):
        """~/.local/bin is first on Ubuntu's PATH and a script can write it: the launchers' own tools are the
        system's (break-it-linux-launch-path MUST-2 c)."""
        app = package(self.tmp.name)
        planted = Path(self.tmp.name) / "bin"
        planted.mkdir()
        witness = Path(self.tmp.name) / "ran.txt"
        for name in ("dirname", "readlink", "basename", "sed", "grep", "sort", "tail", "true"):
            (planted / name).write_text('#!/bin/sh\necho %s >> "%s"\nexit 1\n' % (name, witness))
            (planted / name).chmod(0o755)
        env = dict(os.environ, PATH="%s:%s" % (planted, os.environ.get("PATH", "/usr/bin:/bin")))
        self.assertEqual(subprocess.run([str(app / "angelo"), "x"], env=env, timeout=30).returncode, 0)
        self.assertFalse(witness.exists(), witness.read_text() if witness.exists() else "")
        self.assertEqual((app / "started.txt").read_text().splitlines()[2], env["PATH"])   # the person's PATH back


    @POSIX
    def test_a_launch_never_inherits_a_preload_record(self):
        """A shell started from Angelo carries its record; a launch from it records its own (creator.cc records only
        when none is inherited, so the launcher clears it)."""
        app = package(self.tmp.name)
        env = dict(os.environ, **{app_launch.LAUNCH_PRELOAD: "/stale/libtbb.so.12"})
        self.assertEqual(subprocess.run([str(app / "angelo")], env=env, timeout=30).returncode, 0)
        self.assertEqual((app / "record.txt").read_text(), "unset")


class CreatorRecordsOnce(unittest.TestCase):
    """creator.cc records the launcher's preload only when no record is inherited: an Angelo started from another one
    with any environment (a third-party add-on's subprocess, a suite's re-run) has the restored LD_PRELOAD, and
    recording that would erase the preload for everything it starts."""

    def test_the_record_is_guarded_by_its_absence(self):
        source = (ROOT / "source/creator/creator.cc").read_text(encoding="utf-8")
        body = source[source.index("static void restore_ld_preload()"):]
        body = body[:body.index("\n}\n")]
        guard = body.index('BLI_getenv("ANGELO_LAUNCH_LD_PRELOAD") == nullptr')
        self.assertLess(guard, body.index('BLI_setenv("ANGELO_LAUNCH_LD_PRELOAD"'))
        self.assertLess(body.index('BLI_setenv("ANGELO_LAUNCH_LD_PRELOAD"'), body.index('BLI_setenv("LD_PRELOAD"'))


class SuitesKnowAngelo(unittest.TestCase):
    """The GUI and background suites' check (own_binary.is_angelo): Angelo, never a stale Blender beside it."""

    def test_each_platforms_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = package(tmp)
            self.assertTrue(is_angelo(app / "blender", "linux"))
            self.assertTrue(is_angelo("/Applications/Angelo.app/Contents/MacOS/Angelo", "darwin"))
            self.assertTrue(is_angelo(r"C:\Program Files\Angelo\Angelo.exe", "win32"))
            self.assertFalse(is_angelo("/Applications/Blender.app/Contents/MacOS/Blender", "darwin"))
            (app / "angelo").unlink()
            self.assertFalse(is_angelo(app / "blender", "linux"))   # a bare Blender build


if __name__ == "__main__":
    unittest.main()
