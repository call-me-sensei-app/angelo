# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What `angelo -r` writes on Linux starts Angelo from any install folder, and `angelo --unregister` takes it all back.

The menu entry's Exec key runs the package's `angelo` launcher (which picks the bundled or the system TBB library), not the bare
binary, and quotes the folder by the Desktop Entry Specification, so a name with a space, a quote, `$` or `%` still
starts the app; TryExec hides the entry once the folder is gone. Unregistering removes the `.blend` type package
`xdg-mime install` put in mime/packages (its old check looked elsewhere and never matched) and Angelo's default in
mimeapps.list, keeping any other application listed there."""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/modules/_bpy_internal/platform"))
freedesktop = importlib.import_module("freedesktop")
from host_test_policy import environment_skip  # noqa: E402

# Upstream's registration script runs on Linux: a test that writes this host's own paths into an entry, or runs a
# stand-in program by its #! line, needs POSIX paths and execution.
POSIX = unittest.skipUnless(os.name == "posix", environment_skip(
    "the registration writes POSIX paths into desktop entries and runs programs by their #! line"))


def unescape_exec(value):
    """The Exec value back to its arguments, as a launcher reads it: the string escapes first, then the Exec key's
    quoting (inside double quotes a backslash escapes ``"``, a backtick, ``$`` and itself), then ``%%`` as ``%``."""
    text, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            text.append({"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(value[i + 1], value[i + 1]))
            i += 2
        else:
            text.append(value[i])
            i += 1
    args, arg, quoted, i, line = [], None, False, 0, "".join(text)
    while i < len(line):
        c = line[i]
        if quoted and c == "\\" and i + 1 < len(line) and line[i + 1] in '"`$\\':
            arg, i = (arg or "") + line[i + 1], i + 2
            continue
        if c == '"':
            quoted, arg = not quoted, arg or ""
        elif c == " " and not quoted:
            if arg is not None:
                args.append(arg)
            arg = None
        else:
            arg = (arg or "") + c
        i += 1
    if arg is not None:
        args.append(arg)
    return [a.replace("%%", "%") for a in args]


class ExecQuotingTests(unittest.TestCase):
    def test_a_plain_path_is_left_as_it_is(self):
        self.assertEqual(freedesktop.desktop_exec_argument("/home/me/Angelo-2.2.0-linux-x64/angelo"),
                         "/home/me/Angelo-2.2.0-linux-x64/angelo")

    def test_every_reserved_character_round_trips(self):
        for path in ("/home/me/My Apps/angelo", "/home/me/a$b/angelo", '/home/me/say "hi"/angelo',
                     "/home/me/back\\slash/angelo", "/home/me/100%/angelo", "/home/me/it's/angelo",
                     "/home/me/(x) & y; z`/angelo"):
            with self.subTest(path=path):
                value = freedesktop.desktop_exec_argument(path) + " %f"
                self.assertEqual(unescape_exec(value), [path, "%f"])


class DesktopFileTests(unittest.TestCase):
    @POSIX
    def test_the_entry_starts_the_launcher_from_a_folder_with_a_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp, "My Apps", "Angelo-2.2.0-linux-x64")
            app.mkdir(parents=True)
            (app / "angelo").write_text("#!/bin/sh\n")
            (app / "blender").write_text("")
            (app / "angelo.desktop").write_bytes((ROOT / "release/freedesktop/blender.desktop").read_bytes())
            data = Path(tmp, "data")
            saved = (freedesktop.BLENDER_BIN, freedesktop.BLENDER_DIR, freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE)
            try:
                freedesktop.BLENDER_BIN, freedesktop.BLENDER_DIR = str(app / "blender"), str(app)
                freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE = str(data), False
                self.assertIsNone(freedesktop.handle_desktop_file(True, False))
                entry = (data / "applications/angelo.desktop").read_text(encoding="utf-8")
                lines = dict(line.split("=", 1) for line in entry.splitlines() if "=" in line and not line.startswith("["))
                self.assertEqual(unescape_exec(lines["Exec"]), [str(app / "angelo"), "%f"])
                self.assertEqual(lines["TryExec"], str(app / "angelo"))
                self.assertNotIn("Exec=blender", entry)
                self.assertIsNone(freedesktop.handle_desktop_file(False, False))   # unregistering leaves nothing
                self.assertFalse((data / "applications/angelo.desktop").exists())
            finally:
                freedesktop.BLENDER_BIN, freedesktop.BLENDER_DIR, freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE = saved


class UnregisterTests(unittest.TestCase):
    def test_the_default_goes_and_other_applications_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "mimeapps.list")
            path.write_text("[Default Applications]\napplication/x-blender=angelo.desktop\ntext/plain=gedit.desktop\n\n"
                            "[Added Associations]\napplication/x-blender=blender.desktop;angelo.desktop;\n")
            self.assertTrue(freedesktop.mimeapps_remove(str(path), "angelo.desktop", "application/x-blender"))
            self.assertEqual(path.read_text(), "[Default Applications]\ntext/plain=gedit.desktop\n\n"
                                               "[Added Associations]\napplication/x-blender=blender.desktop;\n")
            self.assertFalse(freedesktop.mimeapps_remove(str(path), "angelo.desktop", "application/x-blender"))
            self.assertFalse(freedesktop.mimeapps_remove(str(Path(tmp, "absent.list")), "angelo.desktop", "application/x-blender"))

    @POSIX
    def test_the_type_package_is_uninstalled_from_where_xdg_mime_put_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, calls = Path(tmp, "data"), Path(tmp, "calls.txt")
            package = data / "mime/packages/angelo-x-blender.xml"
            package.parent.mkdir(parents=True)
            package.write_text("<mime-info/>")
            fake = Path(tmp, "xdg-mime")
            fake.write_text('#!/bin/sh\necho "$@" >> "%s"\n' % calls)
            fake.chmod(0o755)
            saved = (freedesktop.XDG_MIME_PROG, freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE)
            try:
                freedesktop.XDG_MIME_PROG, freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE = str(fake), str(data), False
                self.assertIsNone(freedesktop.handle_mime_association_xml(False, False))
            finally:
                freedesktop.XDG_MIME_PROG, freedesktop.XDG_DATA_HOME, freedesktop.VERBOSE = saved
            self.assertEqual(calls.read_text().split(), ["uninstall", "--mode", "user", str(package)])


if __name__ == "__main__":
    unittest.main()
