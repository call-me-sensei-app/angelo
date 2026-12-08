# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On macOS, every Mach-O file that loads a library beside it through ``@rpath`` gets ``@loader_path`` before it is
signed (macos_reach_siblings.py, run by build_release_macos.sh), and the release signer refuses a bundle where one is
missing (sign_notarize_macos.py ``bundle_problems``).

Blender's precompiled Python extensions have only ``@loader_path/<relative>../lib``, so MaterialX's renderers, which load
``@rpath/PyMaterialXGenShader...`` from their own folder, imported only after that sibling (stock Blender 5.2 too).
Proven by lane D on a clone of a built Angelo.app: 7 of 91 modules not importing alone before, 9 files repaired, all 91
after, the signature valid, and the signer's check 29 problems before and none after.
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import macho  # noqa: E402
import macos_reach_siblings  # noqa: E402
import sign_notarize_macos  # noqa: E402
from test_native_sign_notarize_macos import mach_o  # noqa: E402

PKG = "Contents/Resources/5.3/python/lib/python3.13/site-packages/MaterialX/"
LIB = "@loader_path/../../../../../../lib"


def bundle(files):
    scratch = tempfile.TemporaryDirectory()
    for name, data in files.items():
        path = Path(scratch.name, "Angelo.app", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return scratch


class Calls:
    def __init__(self):
        self.commands = []

    def __call__(self, command, **_options):
        self.commands.append(command)


class ReachSiblings(unittest.TestCase):
    def test_a_sibling_loaded_through_rpath_with_no_loader_path_is_found(self):
        with bundle({PKG + "Render.so": mach_o(dylibs=["@rpath/GenShader.so", "@rpath/libcore.dylib"], rpaths=[LIB]),
                     PKG + "GenShader.so": mach_o()}) as scratch:
            path = Path(scratch, "Angelo.app", PKG + "Render.so")
            self.assertEqual(macos_reach_siblings.unreached_siblings(path, macho.read(path)), ["GenShader.so"])

    def test_loader_path_reaches_it_and_files_without_siblings_are_left_alone(self):
        with bundle({PKG + "Render.so": mach_o(dylibs=["@rpath/GenShader.so"], rpaths=[LIB, "@loader_path"]),
                     PKG + "GenShader.so": mach_o(dylibs=["@rpath/libcore.dylib"], rpaths=[LIB])}) as scratch:
            for name in ("Render.so", "GenShader.so"):
                path = Path(scratch, "Angelo.app", PKG + name)
                self.assertEqual(macos_reach_siblings.unreached_siblings(path, macho.read(path)), [], name)

    def test_each_changed_file_gets_loader_path_then_an_ad_hoc_signature(self):
        with bundle({PKG + "Render.so": mach_o(dylibs=["@rpath/GenShader.so"], rpaths=[LIB]),
                     PKG + "GenShader.so": mach_o()}) as scratch:
            calls = Calls()
            app = Path(scratch, "Angelo.app")
            self.assertEqual(macos_reach_siblings.reach_siblings(app, calls), [PKG + "Render.so"])
        target = str(app / (PKG + "Render.so"))
        self.assertEqual(calls.commands, [["install_name_tool", "-add_rpath", "@loader_path", target],
                                          ["codesign", "--force", "--sign", "-", target]])


class SignerRefusesIt(unittest.TestCase):
    def test_the_release_signer_names_an_unreached_sibling(self):
        with bundle({PKG + "Render.so": mach_o(dylibs=["@rpath/GenShader.so"], rpaths=[LIB]),
                     PKG + "GenShader.so": mach_o()}) as scratch:
            app = Path(scratch, "Angelo.app")
            problems = sign_notarize_macos.bundle_problems(app, *sign_notarize_macos.inventory(app))
        self.assertEqual(len(problems), 1)
        self.assertIn("@rpath/GenShader.so", problems[0])


class TheBuildRunsIt(unittest.TestCase):
    def test_before_any_signature_and_then_each_module_imports_alone(self):
        script = (ROOT / "scripts/angelo/build_release_macos.sh").read_text(encoding="utf-8")
        reach = script.index('macos_reach_siblings.py" "$BUILD/bin/Angelo.app"')
        self.assertLess(reach, script.index('python_import_each.py"'))
        self.assertLess(reach, script.index('dev_codesign.sh"'))


if __name__ == "__main__":
    unittest.main()
