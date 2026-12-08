# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows build machine's PowerShell scripts, read on any host before they reach the machine.

The release stage parses every ``scripts/angelo/*.ps1`` with PowerShell's own parser and stops when one fails;
host CI has no PowerShell. One mistake has cost a whole machine run: ``"... $commit: run ..."`` inside a
double-quoted string, which PowerShell reads as a drive-qualified variable and refuses ("Variable reference is not
valid. ':' was not followed by a valid variable name character"). ``${commit}:`` is the spelling that works.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/angelo"
# A variable followed by a colon that does not start a scope or drive name ($env:, $script:, ${name}: are fine).
DRIVE_QUALIFIED = re.compile(r"\$(?!env:|script:|global:|local:|private:|using:|function:|variable:)"
                             r"[A-Za-z_][A-Za-z0-9_]*:(?![A-Za-z0-9_\\{])")
DOUBLE_QUOTED = re.compile(r'"(?:[^"`]|`.)*"')
# PowerShell names ignore case: ``$removed = @()`` in a script whose parameter is ``$Removed`` empties the parameter
# (windows_mcp_live.ps1 on gate-opus-a, 2026-11-26: the files a commit deleted were never removed).
PARAMETER = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
# A fresh empty local (``@()``, ``""``, ``$null``, ``@{}``): reading metadata into the same names on purpose is not one.
ASSIGNED = re.compile(r"(?m)^\s*\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:@\(\)|\"\"|''|\$null|@\{\})(?:\s*;|\s*#|\s*$)")


def script_parameters(text):
    """The names a script's own ``param(`` block (at the start of a line, before any function) declares."""
    match = re.search(r"(?ms)^param\((.*?)^\)", text)
    if not match:
        return set()
    declared = re.sub(r'"(?:[^"`]|`.)*"|#[^\n]*', "", match.group(1))   # Strings and comments name no parameter.
    return {name for name in PARAMETER.findall(declared)}


def case_shadows(text):
    """A fresh empty local under a parameter's name in another case: the same variable, taken for another."""
    parameters = {name.lower(): name for name in script_parameters(text)}
    return sorted({name for name in ASSIGNED.findall(text)
                   if name.lower() in parameters and name != parameters[name.lower()]})


class PowerShellTests(unittest.TestCase):
    def test_no_variable_is_followed_by_a_bare_colon_in_a_string(self):
        scripts = sorted(SCRIPTS.glob("*.ps1"))
        self.assertTrue(scripts)
        found = []
        for script in scripts:
            for number, line in enumerate(script.read_text(encoding="utf-8").splitlines(), 1):
                found += ["%s:%d %s" % (script.name, number, text) for text in DOUBLE_QUOTED.findall(line)
                          if DRIVE_QUALIFIED.search(text)]
        self.assertEqual(found, [], "write ${name}: inside a double-quoted string")

    def test_the_pattern_catches_the_mistake_and_allows_the_fix(self):
        self.assertTrue(DRIVE_QUALIFIED.search('"not $commit: run it"'))
        for fine in ('"not ${commit}: run it"', '"$env:TEMP"', '"$script:buildOk"', '"$($a.b): x"', '"C:\\x"'):
            self.assertFalse(DRIVE_QUALIFIED.search(fine), fine)

    def test_no_script_reassigns_a_parameter_under_another_case(self):
        found = {script.name: case_shadows(script.read_text(encoding="utf-8")) for script in sorted(SCRIPTS.glob("*.ps1"))}
        self.assertEqual({name: names for name, names in found.items() if names}, {},
                         "PowerShell names ignore case: name the local variable differently")

    def test_a_case_shadow_is_found_and_a_deliberate_reassignment_is_not(self):
        script = 'param(\n    [string]$Removed = "x",   # $Note in a comment\n    [string]$Connections\n)\n'
        self.assertEqual(case_shadows(script + "    $removed = @()\n"), ["removed"])
        self.assertEqual(case_shadows(script + "    $removed = $null   # x\n"), ["removed"])
        self.assertEqual(case_shadows(script + "$connections = Get-Meta x\n$deleted = @()\n$x -eq $removed\n"), [])

    def test_every_live_script_that_downloads_an_msi_empties_and_removes_its_folder(self):
        """MSIs never pile up on a test machine's disk (2.2.0 final-head review NIT-4): each script that downloads into
        the shared MSI folder empties it first and removes it after the run, whatever happened."""
        users = [script for script in sorted(SCRIPTS.glob("*.ps1"))
                 if "mcpwin-msi" in script.read_text(encoding="utf-8")]
        self.assertGreaterEqual(len(users), 2)
        for script in users:
            text = script.read_text(encoding="utf-8")
            with self.subTest(script=script.name):
                made = text.index("New-Item -ItemType Directory -Force $msiDir")
                self.assertIn("Remove-Item -Recurse -Force $msiDir", text[:made], "emptied before the download")
                after = text[text.index("} finally {"):]
                self.assertIn("Remove-Item -Recurse -Force $msiDir", after, "removed after the run")

    def test_every_live_overlay_ships_only_what_the_app_installs(self):
        """Every script that overlays a commit onto an installed app copies what its driver lists, and the driver lists
        only what CMake's install rule installs (install_rule.py; test_native_windows_live_overlay checks real paths):
        no overlay guesses "ships" from the install's folders (break-it delta3 SHOULD-3)."""
        overlays = [script for script in sorted(SCRIPTS.glob("*.ps1"))   # Copies a commit's scripts onto an install.
                    if 'Join-Path $SourceDir ("scripts\\" + $relative)' in script.read_text(encoding="utf-8")]
        self.assertGreaterEqual(len(overlays), 2)
        for script in overlays:
            with self.subTest(script=script.name):
                self.assertNotIn("Join-Path $scripts $top", script.read_text(encoding="utf-8"))
        driver = (SCRIPTS / "gcp_windows_mcp_live.sh").read_text(encoding="utf-8")
        classify = 'python3 -I "$overlay_inputs/scripts/angelo/install_rule.py" ships'
        self.assertEqual(driver.count(classify), 2, "additions and deletions use the same staged rule")
        self.assertLess(driver.index('git cat-file blob "$live_commit:$file"'), driver.index(classify))

    def test_the_library_folder_reaches_cmake_with_forward_slashes(self):
        # CMake writes LIBDIR into generated code (cmake_install.cmake), where C:\angelo reads as the escape \a and
        # INSTALL fails after the whole build.
        build = (SCRIPTS / "build_release_windows.ps1").read_text(encoding="utf-8")
        passed = [line.strip() for line in build.splitlines() if "-DLIBDIR=" in line]
        self.assertEqual(passed, ["\"`\"-DLIBDIR=$(ConvertTo-CMakePath $LibDir)`\"\","])
        toolchain = (SCRIPTS / "windows_release_toolchain.ps1").read_text(encoding="utf-8")
        helper = toolchain[toolchain.index("function ConvertTo-CMakePath"):].splitlines()[0]
        self.assertIn(".Replace('\\', '/')", helper)   # the one writer of CMake's paths (test_native_gpu_sdk_pins.py)


if __name__ == "__main__":
    unittest.main()
