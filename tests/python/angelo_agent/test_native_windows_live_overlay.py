# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A test app's overlay holds exactly what a person's install holds, on Windows and macOS, read on any host.

Two misses of a guessed rule: a new startup module was left out as "not shipped" (2026-11-27, combined card
captures), then the fix ("a new file under a scripts folder the install has") copied release tooling into the app
under test, since ``scripts\\angelo`` exists in an install for its five runtime commands (break-it delta3 SHOULD-3).
The rule is now read from CMake's install rule (``scripts/angelo/install_rule.py``) and checked here on real paths;
the Windows driver lists only those, both PowerShell overlays copy every listed file, and the macOS overlay uses the
same rule.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import subprocess  # noqa: E402
import sys  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import install_rule  # noqa: E402

SHIPS = ("scripts/angelo/angelo_mcp.py", "scripts/angelo/angelo_cli.py", "scripts/startup/new_module.py",
         "scripts/modules/new_module.py", "scripts/addons_core/angelo_agent/new.py",
         "scripts/addons_core/angelo_agent/headless_window_pipe.py", "scripts/addons_core/io_scene_gltf2/x.py")
NEVER = ("scripts/angelo/i18n/sources.py", "scripts/angelo/kit.ps1", "scripts/angelo/windows_mcp_hidden.ps1",
         "scripts/angelo/gcp_windows_mcp_live.sh", "scripts/angelo/install_rule.py", "scripts/angelo/new/tool.py",
         "scripts/addons_core/bl_pkg/tests/test_x.py", "scripts/addons_core/bl_pkg/Makefile",
         "scripts/addons_core/bl_pkg/example_extension/__init__.py", "scripts/site/sitecustomize.py",
         "scripts/modules/x/__pycache__/a.cpython-313.pyc", "scripts/.github/x.yml", "source/creator/x.cc",
         "scripts")


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.rule = install_rule.Rule()

    def test_what_ships_and_what_never_does(self):
        for path in SHIPS:
            with self.subTest(path=path):
                self.assertTrue(self.rule.ships(path))
        for path in NEVER:
            with self.subTest(path=path):
                self.assertFalse(self.rule.ships(path))

    def test_the_runtime_commands_are_cmakes_list(self):
        from test_native_bundle_contents import RUNTIME
        self.assertEqual(self.rule.runtime, RUNTIME)
        for name in RUNTIME:
            self.assertTrue(self.rule.ships("scripts/angelo/" + name))

    def test_every_file_under_scripts_angelo_but_the_runtime_stays_out(self):
        import own_checkout   # This tree's own files: never a repository around it; skipped (counted) without Git.
        own_checkout.needed(self, ROOT)
        done = own_checkout.git(ROOT, "ls-files", "scripts/angelo", capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        listed = done.stdout.split()
        shipped = sorted(path for path in listed if self.rule.ships(path))
        self.assertEqual(shipped, sorted("scripts/angelo/" + name for name in self.rule.runtime))

    def test_a_rule_it_can_not_read_fails_loudly(self):
        with self.assertRaises(ValueError):
            install_rule.Rule("  install(\n    DIRECTORY ${CMAKE_SOURCE_DIR}/scripts\n  )\n")

    def test_cmake_shapes_are_read_as_cmake_reads_them_or_refused(self):
        """Break-it delta4 NIT-F: comments, trailing comments and several names on a line read as CMake reads them;
        a variable or a glob in a path pattern, which this can't match as CMake does, is refused, never misread."""
        text = install_rule.CMAKE.read_text(encoding="utf-8")
        site = '    PATTERN "site" EXCLUDE'
        same = {"a commented-out exclude": text.replace(site, site + '\n    # PATTERN "startup" EXCLUDE'),
                "a trailing comment": text.replace("    angelo_cli.py\n", "    angelo_cli.py  # the CLI\n"),
                "two names on a line": text.replace("    angelo_cli.py\n    angelo_headless.py\n",
                                                    "    angelo_cli.py angelo_headless.py\n")}
        for case, mutated in same.items():
            with self.subTest(case=case):
                rule = install_rule.Rule(mutated)
                self.assertEqual(rule.runtime, self.rule.runtime)
                self.assertTrue(rule.ships("scripts/startup/a.py"))
        for case in (site + '\n    PATTERN "modules/*_test.py" EXCLUDE', site + '\n    REGEX "${X}" EXCLUDE'):
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    install_rule.Rule(text.replace(site, case))

    def test_excludes_match_without_case_as_on_windows_and_macos(self):
        self.assertFalse(self.rule.ships("scripts/Site/x.py"))
        self.assertFalse(self.rule.ships("scripts/modules/x/__PYCACHE__/a.pyc"))
        self.assertFalse(self.rule.ships("scripts/angelo/Angelo_MCP.py"), "the runtime commands by their own names")

    def test_the_command_lists_only_what_ships(self):
        done = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/angelo/install_rule.py"), "ships"],
                              input="\n".join(SHIPS + NEVER) + "\n", capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.split(), list(SHIPS))


class OverlayUseTests(unittest.TestCase):
    def test_the_windows_driver_lists_only_what_ships(self):
        driver = (ROOT / "scripts/angelo/gcp_windows_mcp_live.sh").read_text(encoding="utf-8")
        overlay = driver[driver.index("CHANGED=$("):driver.index("CATALOGS=")]
        self.assertEqual(overlay.count('"$overlay_inputs/scripts/angelo/install_rule.py" ships'), 2)

    def test_both_powershell_overlays_copy_every_listed_file(self):
        for name in ("windows_mcp_live.ps1", "windows_mcp_hidden.ps1"):
            with self.subTest(script=name):
                ps1 = (ROOT / "scripts/angelo" / name).read_text(encoding="utf-8")
                loop = ps1[ps1.index('Join-Path $SourceDir ("scripts\\" + $relative)'):ps1.index("$deleted = @()")]
                self.assertNotIn("continue", loop, "no rule of its own: the driver's list is what ships")
                self.assertNotIn("$top", loop)
                self.assertIn("Copy-Item -LiteralPath $from", loop)

    def test_a_rename_removes_the_old_copy(self):
        """Break-it delta4 NIT-G: git reports a rename as R, so its old path never reached the removals."""
        driver = (ROOT / "scripts/angelo/gcp_windows_mcp_live.sh").read_text(encoding="utf-8")
        self.assertEqual(len([line for line in driver.splitlines() if "git diff --name-only" in line
                              and "--no-renames" not in line]), 0)
        overlay = (ROOT / "scripts/angelo/overlay_test_app.py").read_text(encoding="utf-8")
        self.assertIn('"--no-renames"', overlay)

    def test_the_macos_overlay_uses_the_same_rule(self):
        overlay = (ROOT / "scripts/angelo/overlay_test_app.py").read_text(encoding="utf-8")
        self.assertIn("from install_rule import Rule", overlay)
        self.assertEqual(overlay.count("rule.ships("), 2, "copies and removals alike")


if __name__ == "__main__":
    unittest.main()
