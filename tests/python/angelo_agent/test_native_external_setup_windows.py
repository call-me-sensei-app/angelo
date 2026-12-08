# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connecting an app on Windows: where each app keeps its settings and program, how Claude Code's CLI is found and
started without cmd.exe, and the launcher's UTF-8 stdio on any locale (external_setup, external_mcp).

Every test uses a fresh temporary home and environment (``platform="win32"`` given explicitly), so it runs on every
host and never touches the real profile. Contract: doc/angelo/external_mcp.rst, "Windows".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import io
import json
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import external_mcp, external_setup  # noqa: E402
from angelo_agent.external_setup import SetupError  # noqa: E402

PYTHON = r"C:\Program Files\Angelo\5.3\python\bin\python.exe"
PRELOAD = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/assets/node_scope.cjs"
SHIM = '@ECHO off\r\nGOTO start\r\n:start\r\nSETLOCAL\r\nIF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n' \
       ') ELSE (\r\n  SET "_prog=node"\r\n)\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & ' \
       '"%_prog%"  "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n'


class WindowsPlacesTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="smcp-win-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.environ = {"APPDATA": str(self.home / "Roaming"), "LOCALAPPDATA": str(self.home / "Local")}
        from angelo_agent import cli_windows
        # The stand-in node.exe can't say its version: node_has_hooks is tested on its own
        # (test_native_windows_node_children).
        probe = unittest.mock.patch.object(cli_windows, "node_has_hooks", return_value=True)
        probe.start()
        self.addCleanup(probe.stop)

    def place(self, app):
        return external_setup.settings_file(app, self.home, self.environ, "win32")

    def test_settings_files_follow_each_apps_windows_folders(self):
        roaming = self.home / "Roaming"
        self.assertEqual(self.place("claude_desktop"), roaming / "Claude" / "claude_desktop_config.json")
        self.assertEqual(self.place("vscode"), roaming / "Code" / "User" / "mcp.json")
        self.assertEqual(self.place("cursor"), self.home / ".cursor" / "mcp.json")
        self.assertEqual(self.place("codex"), self.home / ".codex" / "config.toml")

    def test_the_store_build_of_claude_desktop_reads_its_virtualized_folder(self):
        package = self.home / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc"
        package.mkdir(parents=True)
        expected = package / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
        self.assertEqual(self.place("claude_desktop"), expected)
        self.assertTrue(external_setup.installed("claude_desktop", self.home, self.environ, "win32",
                                                 which=lambda name: None))
        external_setup.connect("claude_desktop", PYTHON, self.home / "state", home=self.home, environ=self.environ,
                               platform="win32")
        entry = json.loads(expected.read_text(encoding="utf-8"))["mcpServers"]["angelo"]
        self.assertEqual(entry["command"], PYTHON)
        self.assertFalse((self.home / "Roaming" / "Claude").exists())   # The file that build never reads.

    def test_installed_finds_programs_where_windows_installers_put_them(self):
        def found(app, **environ):
            return external_setup.installed(app, self.home, dict(self.environ, **environ), "win32",
                                            which=lambda name: None)
        for app in ("claude_desktop", "cursor", "vscode", "codex"):
            self.assertFalse(found(app), app)
        (self.home / "Local" / "AnthropicClaude").mkdir(parents=True)
        (self.home / "Local" / "Programs" / "cursor").mkdir(parents=True)
        program_files = self.home / "Program Files"
        (program_files / "Microsoft VS Code").mkdir(parents=True)
        self.assertTrue(found("claude_desktop"))
        self.assertTrue(found("cursor"))
        self.assertFalse(found("vscode"))
        self.assertTrue(found("vscode", ProgramFiles=str(program_files)))

    def test_clis_are_found_in_installer_folders_beyond_path(self):
        npm = self.home / "Roaming" / "npm"
        npm.mkdir(parents=True)
        if sys.platform == "win32":   # A folder only this user can change, whatever the temporary folder passes on.
            from angelo_agent import windows_private
            windows_private.make_private(npm)
        (npm / "claude.cmd").write_text(SHIM, encoding="utf-8")
        found = external_setup.find_cli("claude", lambda name: None, dict(self.environ, PATHEXT=".CMD;.EXE"), "win32")
        if sys.platform == "win32":
            self.assertEqual(Path(found).resolve(), (npm / "claude.cmd").resolve())
        self.assertIsNone(external_setup.find_cli("claude", lambda name: None, self.environ, "darwin"))

    def test_folders_and_programs_others_could_change_are_never_used(self):
        """Break-it review 1, finding 2: a folder any user can create (%ProgramData%\\chocolatey\\bin where Chocolatey is
        not installed) must not supply claude.exe or node.exe."""
        from angelo_agent import cli_windows
        planted = self.home / "ProgramData" / "chocolatey" / "bin"
        planted.mkdir(parents=True)
        (planted / "claude.exe").write_bytes(b"MZ")
        environ = dict(self.environ, ProgramData=str(self.home / "ProgramData"))
        refuse = lambda place: Path(place) != planted and planted not in Path(place).parents   # noqa: E731
        self.assertNotIn(str(planted), cli_windows.known_directories(environ, self.home, trusted=refuse))
        self.assertIn(str(planted), cli_windows.known_directories(environ, self.home, trusted=lambda place: True))
        good = self.home / "good"
        good.mkdir()
        (good / "claude.exe").write_bytes(b"MZ")
        if sys.platform == "win32":   # shutil.which finds an .exe by PATHEXT there only.
            self.assertEqual(Path(cli_windows.which_trusted("claude", [str(planted), str(good)], trusted=refuse)),
                             good / "claude.exe")
            self.assertIsNone(cli_windows.which_trusted("claude", [str(planted)], trusted=refuse))

    def test_a_copy_others_could_change_is_named_never_run(self):
        """Break-it review 2, finding 3: PATH and the registry's PATH pass the same rule; a skipped copy is named."""
        import os
        import stat
        from angelo_agent import cli_windows
        folders = [self.home / "untrusted", self.home / "trusted"]
        for folder in folders:
            folder.mkdir()
            program = folder / ("tool.exe" if sys.platform == "win32" else "tool")
            program.write_bytes(b"MZ")
            os.chmod(program, os.stat(program).st_mode | stat.S_IXUSR)
        skipped = []
        refuse = lambda place: Path(place).parent != folders[0]   # noqa: E731
        found = cli_windows.which_trusted("tool", [str(folder) for folder in folders], trusted=refuse, skipped=skipped)
        self.assertEqual(Path(found).parent, folders[1])
        self.assertEqual([Path(path).parent for path in skipped], [folders[0]])
        text = cli_windows.skipped_text("Claude Code", skipped[0])   # Translated where shown (display_text.Text).
        self.assertEqual(text.template, cli_windows.SKIPPED)
        self.assertEqual(text.fields, {"program": "Claude Code", "folder": str(folders[0])})
        self.assertIn(str(folders[0]), text)
        self.assertIn("any account on this computer can change", text)

    def test_a_name_an_agent_script_changed_is_never_resolved_or_run(self):
        """A link a script re-pointed, or a program under a folder a script made, is skipped before the trust rule
        resolves it (its target carries none of the link's record) and listed in ``changed``; an untouched copy after
        it is still found (VM CI, test_native_program_vouch, 2026-11-26)."""
        import os
        import stat
        from angelo_agent import cli_windows, owned_paths
        folders = [self.home / "relinked", self.home / "made" / "bin", self.home / "installed"]
        for folder in folders:
            folder.mkdir(parents=True)
            program = folder / ("tool.exe" if sys.platform == "win32" else "tool")
            program.write_bytes(b"MZ")
            os.chmod(program, os.stat(program).st_mode | stat.S_IXUSR)
        made = {os.path.normcase(str(folders[0] / ("tool.exe" if sys.platform == "win32" else "tool"))),
                os.path.normcase(str(self.home / "made"))}   # The relinked name itself; a folder above the other.
        judged, changed = [], []

        def trusted(place):
            judged.append(place)
            return True
        with unittest.mock.patch.object(owned_paths, "script_made", lambda path: os.path.normcase(path) in made):
            found = cli_windows.which_trusted("tool", [str(folder) for folder in folders], trusted=trusted,
                                              changed=changed)
        self.assertEqual(Path(found).parent, folders[2])
        self.assertEqual([Path(path).parent for path in changed], folders[:2])
        self.assertEqual([Path(path).parent for path in judged], [folders[2]])   # Never judged, never resolved.

    def test_connect_never_runs_a_claude_an_agent_script_changed(self):
        """Break-it review of d0287cc5aa6, finding 1: Connect's own search skips a name a script made or re-pointed
        (PATH, Blender's current folder included) and says why; and every program it starts passes C's rule."""
        import os
        from angelo_agent import owned_paths
        planted = self.home / "planted" / "claude.cmd"
        planted.parent.mkdir()
        planted.write_text("@echo off\r\n")
        made, ran = {os.path.normcase(str(planted))}, []
        with unittest.mock.patch.object(owned_paths, "script_made", lambda path: os.path.normcase(path) in made), \
                unittest.mock.patch.object(external_setup.cli_windows, "known_directories", lambda *_: []), \
                unittest.mock.patch.object(external_setup.cli_windows, "registry_path", lambda *_: []):
            changed = []
            self.assertIsNone(external_setup.find_cli("claude", lambda _name: str(planted), self.environ, "win32",
                                                      changed=changed))
            self.assertEqual(changed, [str(planted)])
            with self.assertRaises(SetupError) as caught:
                external_setup.connect("claude_code", PYTHON, self.home / "state", home=self.home,
                                       environ=self.environ, platform="win32", which=lambda _name: str(planted),
                                       run=lambda *a, **k: ran.append(a))
        self.assertIn("An agent script wrote or named", str(caught.exception))
        from angelo_agent.display_text import Text
        self.assertIsInstance(caught.exception.args[0], Text)   # Translated where the card shows it (MW-4b).
        refused = PermissionError("refused")
        with unittest.mock.patch.object(owned_paths, "require_runnable", side_effect=refused):
            with self.assertRaises(SetupError):
                external_setup._run(lambda *a, **k: ran.append(a), [str(planted), "--version"], platform="darwin")
        self.assertEqual(ran, [])   # Nothing was started.

    def test_connect_checks_the_program_a_shims_rewrite_starts(self):
        """The Connect route checked the npm shim, then started node.exe beside it unchecked (2.2.0 lane, last check of
        review 3's "run exactly what was judged"): node.exe is what C must allow, as cli_runtime.launch asks."""
        import os
        from angelo_agent import owned_paths
        npm = self.home / "Roaming" / "npm"
        script = npm / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        script.parent.mkdir(parents=True)
        script.write_text("// cli", encoding="utf-8")
        (npm / "claude.cmd").write_text(SHIM, encoding="utf-8")
        node = npm / "node.exe"
        node.write_bytes(b"MZ")
        for refused in (set(), {os.path.normcase(str(node))}):
            ran = []
            with self.subTest(refused=bool(refused)), unittest.mock.patch.object(
                    owned_paths, "may_run", lambda path: os.path.normcase(os.fspath(path)) not in refused):
                if refused:
                    with self.assertRaises(SetupError):
                        external_setup._run(lambda argv, **k: ran.append(argv) or SimpleNamespace(returncode=0),
                                            [str(npm / "claude.cmd"), "--version"], environ=self.environ,
                                            platform="win32")
                    self.assertEqual(ran, [])   # Nothing was started.
                else:
                    external_setup._run(lambda argv, **k: ran.append(argv) or SimpleNamespace(returncode=0),
                                        [str(npm / "claude.cmd"), "--version"], environ=self.environ, platform="win32")
                    self.assertEqual(ran, [[str(node), "--require", str(PRELOAD), str(script), "--version"]])

    def test_connect_says_why_a_found_claude_was_not_run(self):
        """Review 3's usability point: a refused copy is named, with what to do, on the card and in its language."""
        from angelo_agent import cli_windows, external_setup as setup
        from angelo_agent.display_text import Text
        planted = self.home / "nvm4w" / "nodejs" / "claude.cmd"
        planted.parent.mkdir(parents=True)
        planted.write_text(SHIM, encoding="utf-8")
        with unittest.mock.patch.object(setup, "find_cli", lambda name, which, environ, platform, skipped, changed=None:
                                        skipped.append(str(planted)) or None):
            with self.assertRaises(SetupError) as raised:
                setup.connect("claude_code", PYTHON, self.home / "state", home=self.home, environ=self.environ,
                              platform="win32", run=lambda *a, **k: None, which=lambda name: None)
        reason = raised.exception.args[0]
        self.assertIsInstance(reason, Text)
        self.assertEqual(reason.fields["folder"], str(planted.parent))
        ok, template, fields = setup.failure_line("claude_code", raised.exception, "{app}: {reason}")
        self.assertEqual((ok, template), (False, cli_windows.SKIPPED))
        self.assertEqual(fields["program"], "Claude Code")

    def test_claude_codes_npm_shim_runs_as_node_and_its_script_never_through_cmd(self):
        npm = self.home / "Roaming" / "npm"
        script = npm / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        script.parent.mkdir(parents=True)
        script.write_text("// cli", encoding="utf-8")
        if sys.platform == "win32":   # A folder only this user can change, whatever the temporary folder passes on.
            from angelo_agent import windows_private
            windows_private.make_private(npm)
        (npm / "claude.cmd").write_text(SHIM, encoding="utf-8")
        (npm / "node.exe").write_bytes(b"MZ")
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        state = self.home / "state dir"
        external_setup.connect("claude_code", PYTHON, state, home=self.home, environ=self.environ, platform="win32",
                               run=run, which=lambda name: str(npm / "claude.cmd") if name == "claude" else None)
        argv, options = calls[-1]
        self.assertEqual(argv[:4], [str(npm / "node.exe"), "--require", str(PRELOAD), str(script)])   # node_scope.cjs.
        self.assertEqual(argv[4:9], ["mcp", "add", "--scope", "user", "angelo"])
        self.assertEqual(argv[10], PYTHON)   # Spaces and backslashes reach Claude Code as they are.
        self.assertIn(str(state), argv)
        self.assertIn("creationflags", options)

    def test_a_batch_file_that_is_no_shim_is_refused_with_these_arguments(self):
        other = self.home / "claude.bat"
        other.write_text("@echo off\r\nsomething %*\r\n", encoding="utf-8")
        with self.assertRaises(SetupError):
            external_setup.connect("claude_code", PYTHON, self.home / "state", home=self.home, environ=self.environ,
                                   platform="win32", which=lambda name: str(other),
                                   run=lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))

    def test_windows_connect_save_keeps_live_backup_ownership(self):
        """Regression for 0195 MUST 2: updating an existing settings file on Windows records the backup temporary
        and renames it to ``.angelo-backup``; cleaning up the moved temporary must NOT disown the live backup by its
        old temporary name."""
        import os
        from angelo_agent import owned_paths, shared_replace

        records = []

        def key_of(path):
            return os.path.normpath(os.path.abspath(os.fspath(path))).lower()

        def ident_of(path):
            info = os.lstat(path)
            return (info.st_dev, info.st_ino)

        def win_create_beside(named, name):
            target = os.path.join(os.path.dirname(os.fspath(named)), name)
            os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            records.append({"key": key_of(target), "id": ident_of(target)})
            return target

        def win_owned(path):
            try:
                ident = ident_of(path)
            except OSError:
                return False
            return any(r["id"] == ident for r in records)

        def win_disown(path):
            key = key_of(path)
            try:
                ident = ident_of(path)
            except OSError:
                ident = None
            for index, record in enumerate(records):
                if (ident is not None and record["id"] == ident) or record["key"] == key:
                    records.pop(index)
                    return

        config = self.home / "Roaming" / "Claude" / "claude_desktop_config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"mcpServers": {}}\n', encoding="utf-8")
        backup = config.with_name(config.name + ".angelo-backup")
        with unittest.mock.patch.object(shared_replace, "_WINDOWS", True), \
                unittest.mock.patch.object(shared_replace, "_windows_replace", side_effect=os.replace), \
                unittest.mock.patch.object(owned_paths, "create_beside", side_effect=win_create_beside), \
                unittest.mock.patch.object(owned_paths, "_OWNED", side_effect=win_owned), \
                unittest.mock.patch.object(owned_paths, "_DISOWN", side_effect=win_disown):
            external_setup._write(config, '{"mcpServers": {"angelo": {}}}\n')
            self.assertEqual(backup.read_text(encoding="utf-8"), '{"mcpServers": {}}\n')
            self.assertTrue(owned_paths.owned(backup), "live .angelo-backup must keep its native ownership record")
            self.assertTrue(owned_paths.owned(config))
            # A missing-name discard (for example, the old temp path after rename) must not disown anything either.
            old_temp_key = next(r["key"] for r in records if r["id"] == ident_of(backup))
            shared_replace.discard(old_temp_key)
            self.assertTrue(owned_paths.owned(backup))


class StdioTests(unittest.TestCase):
    def test_stdio_is_utf8_with_bare_newlines_whatever_the_locale(self):
        raw_in = io.BytesIO(json.dumps({"text": "é — 日本"}, ensure_ascii=False).encode("utf-8") + b"\n")
        raw_out, raw_err = io.BytesIO(), io.BytesIO()
        stdin = io.TextIOWrapper(raw_in, encoding="cp1252")
        stdout = io.TextIOWrapper(raw_out, encoding="cp1252", newline="\r\n")
        stderr = io.TextIOWrapper(raw_err, encoding="cp1252")
        external_mcp.utf8_stdio((stdin, stdout, stderr))
        self.assertEqual(json.loads(stdin.readline())["text"], "é — 日本")
        stdout.write(json.dumps({"reply": "→ 完了"}, ensure_ascii=False) + "\n")
        stdout.flush()
        self.assertTrue(raw_out.getvalue().endswith(b"}\n"))
        self.assertEqual(json.loads(raw_out.getvalue().decode("utf-8"))["reply"], "→ 完了")


if __name__ == "__main__":
    unittest.main()
