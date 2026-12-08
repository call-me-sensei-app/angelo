# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Numbered printf directives are read by number and type on every platform (``BLI_string_positional``).

2.2.0 review MUST 2: the Arabic catalogue is stored in visual order, so a sentence's printf directives stand last-first
and C read the retopology report's int as a double. The Arabic build numbers them (``i18n.catalogs.visual_text``);
POSIX ``vsnprintf`` reads "%2$d" but the Microsoft C runtime does not, so Blender's printing functions format through
``BLI_vsnprintf_positional``. Here the formatter is compiled on its own with the host's C++ compiler (skipped without
one) and run on ``positional_printf_cases.cc``; the routing is pinned in the source.

``ShippedEntriesTests`` formats every numbered entry the Arabic catalogues ship (the retopology report's four fields,
Tension's two counts) with a distinct value per argument and compares the line with the one each argument's own
directive gives, with the host compiler and, on Windows, with MSVC (2.2.0 review, d615f87b0be, SHOULD 5: the C runtime
that has no numbered directives of its own).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import format_tokens  # noqa: E402
from i18n import catalogs, languages, po, positional  # noqa: E402
BLENLIB = ROOT / "source/blender/blenlib"
COMPILER = next((shutil.which(name) for name in ("c++", "g++", "clang++", "g++-14") if shutil.which(name)), None)
# Every function that formats a translated printf template, each through the positional formatter.
ROUTED = {"source/blender/blenlib/intern/string.cc": 6, "source/blender/blenlib/intern/string_utf8.cc": 2,
          "source/blender/blenkernel/intern/modifier.cc": 2, "source/blender/blenloader/intern/readfile.cc": 1}


def msvc():
    """The command prefix that runs MSVC's ``cl`` on Windows (from PATH, else the newest Visual Studio), or None."""
    if os.name != "nt":
        return None
    if shutil.which("cl"):
        return []
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                   "Microsoft Visual Studio/Installer/vswhere.exe")
    if not vswhere.exists():
        return None
    found = subprocess.run([str(vswhere), "-latest", "-products", "*", "-property", "installationPath"],
                           capture_output=True, text=True).stdout.strip()
    vcvars = Path(found, "VC/Auxiliary/Build/vcvars64.bat") if found else None
    return ["cmd", "/c", str(vcvars), "&&"] if vcvars and vcvars.exists() else None


def compile_and_run(folder, source, msvc_prefix=None):
    binary = Path(folder) / (source.stem + (".exe" if os.name == "nt" else ""))
    sources = [str(BLENLIB / "intern/string_positional.cc"), str(source)]
    if msvc_prefix is None:
        command = [COMPILER, "-std=c++17", "-Wall", "-Werror", "-I", str(BLENLIB), *sources, "-o", str(binary)]
    else:
        command = msvc_prefix + ["cl", "/nologo", "/std:c++17", "/EHsc", "/I", str(BLENLIB), *sources,
                                 "/Fe" + str(binary), "/Fo" + folder + "\\"]
    subprocess.run(command, check=True, capture_output=True, cwd=folder)
    run = subprocess.run([str(binary)], capture_output=True, timeout=60)
    return run.returncode, run.stdout.decode("utf-8").replace("\r\n", "\n"), run.stderr


class FormatterTests(unittest.TestCase):
    def _check_cases(self, msvc_prefix=None):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(__file__).with_name("positional_printf_cases.cc").resolve()
            code, stdout, stderr = compile_and_run(folder, source, msvc_prefix)
            self.assertEqual(0, code, (stdout, stderr))
            self.assertEqual("OK\n", stdout)

    @unittest.skipUnless(COMPILER, "[environment] no C++ compiler on this host")
    def test_the_cases_pass_compiled_on_their_own(self):
        self._check_cases()

    @unittest.skipUnless(os.name == "nt", "[environment] MSVC runs on Windows only")
    def test_the_cases_pass_with_msvc(self):
        prefix = msvc()
        self.assertIsNotNone(prefix, "no MSVC: neither cl on PATH nor a Visual Studio found by vswhere")
        self._check_cases(prefix)


def _c_string(text):
    """``text`` as a C string literal in plain ASCII (octal escapes never run into the next character)."""
    return '"' + "".join(chr(byte) if 32 <= byte < 127 and chr(byte) not in '"\\?' else "\\%03o" % byte
                         for byte in text.encode("utf-8")) + '"'


def _values(english):
    """A distinct value per printf argument of ``english``, as C source and as the Python value."""
    values = []
    for index, kind in enumerate(format_tokens.printf_arguments(english), 1):
        if kind == "int":
            values.append((str(101 * index), 101 * index))
        elif kind == "double":
            values.append(("%d.3125" % (1000 * index), 1000 * index + 0.3125))   # No rounding tie.
        else:
            values.append((_c_string("v%dx" % index), "v%dx" % index))
    return values


def _expected(visual, values):
    """``visual`` with each printf directive replaced by its own argument, formatted by its own spec."""
    out, last = [], 0
    for match in positional.NATIVE.finditer(visual):
        argument = match["arg"]
        out.append(visual[last:match.start()])
        out.append(("%" + match["spec"]) % values[int(argument) - 1][1] if argument else "%")
        last = match.end()
    return "".join(out) + visual[last:]


def shipped():
    """``(msgid, visual msgstr)`` of every numbered entry the Arabic catalogues ship."""
    arabic = next(language for language in languages.LANGUAGES if language.code == "ar")
    return [(entry.id, entry.str) for path in (catalogs.build_catalog_path(arabic), ROOT / "locale/po/ar.po")
            for entry in po.read(str(path))[1] if entry.str and not entry.obsolete and positional.numbered(entry.str)]


class ShippedEntriesTests(unittest.TestCase):
    def _program(self, folder):
        lines = ['#include "BLI_string_positional.hh"', "#include <cstdio>",
                 "static void show(const char *fmt, ...)", "{", "  char b[4096];", "  va_list args;",
                 "  va_start(args, fmt);", "  BLI_vsnprintf_positional(b, sizeof(b), fmt, args);", "  va_end(args);",
                 '  fputs(b, stdout);', '  fputs("\\036", stdout);', "}", "int main()", "{"]
        for english, visual in shipped():
            lines.append("  {")
            arguments = []
            for index, (value, python_value) in enumerate(_values(english), 1):
                if isinstance(python_value, str):
                    lines.append(f"    char name{index}[] = {value};")
                    value = f"static_cast<const char *>(name{index})"
                arguments.append(value)
            lines += [f"    show({_c_string(visual)}, {', '.join(arguments)});", "  }"]
        lines += ["  return 0;", "}"]
        source = Path(folder) / "shipped.cc"
        source.write_text("\n".join(lines) + "\n", encoding="ascii")
        return source

    def _check(self, run):
        expected = [_expected(visual, _values(english)) for english, visual in shipped()]
        self.assertGreaterEqual(len(expected), 12)   # Retopology (4 fields), Tension (2 x %d) among them.
        # Records, not lines: three end in "\n". The Windows C runtime writes "\n" to a text-mode stdout as "\r\n";
        # no shipped message holds a "\r" of its own (checked).
        self.assertFalse(any("\r" in visual for _, visual in shipped()))
        code, stdout, stderr = run
        self.assertEqual(0, code, (stdout, stderr))
        self.assertEqual("".join(record + "\x1e" for record in expected), stdout)

    def _check_compiler(self, msvc_prefix=None):
        with tempfile.TemporaryDirectory() as folder:
            self._check(compile_and_run(folder, self._program(folder), msvc_prefix))

    @unittest.skipUnless(COMPILER, "[environment] no C++ compiler on this host")
    def test_each_shipped_entry_reads_its_own_arguments(self):
        self._check_compiler()

    @unittest.skipUnless(os.name == "nt", "[environment] MSVC runs on Windows only")
    def test_each_shipped_entry_reads_its_own_arguments_with_msvc(self):
        """On Windows a missing MSVC fails rather than skips: Blender's Windows build needs it, and a skip here would
        pass the one platform this proof is for."""
        prefix = msvc()
        self.assertIsNotNone(prefix, "no MSVC: neither cl on PATH nor a Visual Studio found by vswhere")
        self._check_compiler(prefix)


class RoutingTests(unittest.TestCase):
    def test_every_printing_function_formats_through_it(self):
        for path, count in ROUTED.items():
            source = (ROOT / path).read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertEqual(0, len(re.findall(r"(?<![\w])vsnprintf\(", source)), "a call to the C library's own")
                self.assertEqual(count, source.count("BLI_vsnprintf_positional("))

    def test_no_raw_printf_formats_a_translated_template(self):
        """A translated template passed straight to the C library would read numbered directives on POSIX only."""
        found = []
        for path in (ROOT / "source/blender").rglob("*.c*"):
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in re.finditer(r"(?<![\w])v?s?n?printf\([^;]*\b(?:IFACE_|TIP_|RPT_|DATA_|CTX_\w+_)\(", text):
                found.append(f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, match.start()) + 1}")
        self.assertEqual([], found)


if __name__ == "__main__":
    unittest.main()
