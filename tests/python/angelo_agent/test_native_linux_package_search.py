# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every bundled ELF file finds the libraries the package holds through its own search path, and every bundled Python
extension imports alone (linux_package.py ``reach_siblings``, linux_package_checks.py ``elf_problems`` and
``python_import_problems``).

Blender's precompiled Python extensions search only the package's ``lib`` folder (``harvest_rpath_python``), so
MaterialX's renderers, which need ``PyMaterialXGenShader`` beside them, loaded only after another import had loaded it
(2.2.0, the OCIO walker; upstream 5.3's libraries and stock Blender 5.2 on macOS are the same). The build gives such
files ``$ORIGIN``; the package check fails on a library the search path does not reach, and imports each extension in
a fresh process. Proven on a Linux build by lane D (the 5ddbdddfe8f install: 24 unreached needs, 6 of 90 modules not
importing alone, none after).
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_native_linux_package import POSIX_ONLY, linux_package, linux_package_checks, make_elf, write  # noqa: E402


def tree(files):
    scratch = tempfile.TemporaryDirectory()
    for name, data in files.items():
        write(Path(scratch.name) / name, data, 0o755)
    return scratch


EXTENSION = "5.3/python/lib/python3.13/site-packages/Pkg/"


class SearchReachesWhatThePackageHolds(unittest.TestCase):
    def problems(self, files):
        with tree(files) as top:
            return [problem for problem in linux_package_checks.elf_problems(top) if "does not reach" in problem]

    def test_a_sibling_the_search_path_skips_is_a_problem(self):
        problems = self.problems({EXTENSION + "Render.so": make_elf(needed=["GenShader.so"],
                                                                    runpath="$ORIGIN/../../../../../../lib"),
                                  EXTENSION + "GenShader.so": make_elf()})
        self.assertEqual(len(problems), 1)
        self.assertIn("needs GenShader.so", problems[0])

    def test_origin_reaches_it_and_lib_reaches_the_rest(self):
        self.assertEqual(self.problems({EXTENSION + "Render.so": make_elf(needed=["GenShader.so", "libcore.so"],
                                                                          runpath="$ORIGIN:$ORIGIN/../../../../../../lib"),
                                        EXTENSION + "GenShader.so": make_elf(),
                                        "lib/libcore.so": make_elf()}), [])

    def test_system_libraries_are_not_the_packages_to_reach(self):
        self.assertEqual(self.problems({"lib/a.so": make_elf(needed=["libc.so.6"], runpath="$ORIGIN")}), [])


@POSIX_ONLY
class ReachSiblings(unittest.TestCase):
    def patchelf(self, folder):
        tool = Path(folder) / "patchelf"
        tool.write_text('#!/bin/sh\nprintf "%s|" "$@" >> "${0%/*}/calls.txt"\necho >> "${0%/*}/calls.txt"\n')
        tool.chmod(0o755)
        return tool

    def test_only_a_file_needing_a_sibling_without_origin_gets_it_first(self):
        with tree({EXTENSION + "Render.so": make_elf(needed=["GenShader.so"], runpath="$ORIGIN/../lib"),
                   EXTENSION + "GenShader.so": make_elf(needed=["libc.so.6"], runpath="$ORIGIN/../lib"),
                   EXTENSION + "Kept.so": make_elf(needed=["GenShader.so"], runpath="$ORIGIN:$ORIGIN/../lib")}) as top, \
                tempfile.TemporaryDirectory() as tools:
            changed = linux_package.reach_siblings(top, str(self.patchelf(tools)))
            calls = (Path(tools) / "calls.txt").read_text().splitlines()
        self.assertEqual(changed, [EXTENSION + "Render.so"])
        self.assertEqual(calls, ["--set-rpath|$ORIGIN:$ORIGIN/../lib|%s|" % os.path.join(top, EXTENSION + "Render.so")])

    def test_without_patchelf_the_package_is_refused_rather_than_shipped_broken(self):
        with tree({EXTENSION + "Render.so": make_elf(needed=["GenShader.so"], runpath="$ORIGIN/../lib"),
                   EXTENSION + "GenShader.so": make_elf()}) as top:
            with self.assertRaises(linux_package.PackageError):
                linux_package.reach_siblings(top, "/nonexistent/patchelf")

    def test_the_build_gives_origin_where_patchelf_is(self):
        root = Path(__file__).resolve().parents[3]
        script = (root / "scripts/angelo/build_release_linux.sh").read_text(encoding="utf-8")
        self.assertIn('linux_package.py" reach-siblings "$INSTALL"', script)
        self.assertIn("patchelf", (root / "build_files/build_environment/linux/linux_rocky8_setup.sh").read_text())


class ExtensionImports(unittest.TestCase):
    def test_every_extension_module_is_named_as_python_imports_it(self):
        with tree({EXTENSION + "PyRender.cpython-313-x86_64-linux-gnu.so": b"",
                   "5.3/python/lib/python3.13/site-packages/top_level.so": b"",
                   EXTENSION + "tests/skipped.so": b"",
                   EXTENSION + "not-a-name.so": b""}) as top:
            names = sorted(name for name, _path in linux_package_checks.extension_modules(top))
        self.assertEqual(names, ["Pkg.PyRender", "top_level"])

    def test_imports_run_only_when_programs_may_run(self):
        with tree({EXTENSION + "PyRender.so": b""}) as top:
            self.assertEqual(linux_package_checks.python_import_problems(top, runner=None), [])

    def test_the_package_check_includes_them(self):
        source = Path(linux_package_checks.__file__).read_text(encoding="utf-8")
        self.assertIn('"python_imports": python_import_problems(top, runner)', source)


if __name__ == "__main__":
    unittest.main()
