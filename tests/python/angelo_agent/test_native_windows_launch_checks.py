# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows: every program a launch starts is judged where it lies, as the program found is, on any host.

The break-it delta review of 68aabaf8d8d (2.2.0, MCP on Windows): C's start check (``may_run``) defends against agent
scripts only, so what an npm shim derives (node.exe beside it, its .exe or nested shim, its script, NODE_PATH) must pass
the place rule another account is judged by (``windows_private.program_place``), a program's own folder must let no
other account add to it, no lookup may search Angelo's current folder, and every launch route checks what it starts.
Contract: doc/angelo/ai_providers.rst, "Windows".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest import mock  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
from angelo_agent import cli_runtime, cli_windows, owned_paths, windows_private  # noqa: E402
from angelo_agent.display_text import Text  # noqa: E402
from test_native_windows_cli import EXE_SHIM, NPM_SHIM  # noqa: E402

CMD = "C:\\Windows\\System32\\cmd.exe"
ME, USERS, CREATOR = "S-1-5-21-1-2-3-1001", "S-1-5-32-545", "S-1-3-0"
FULL = 0x001F01FF
ADD_ONLY = 0x0002 | 0x0004 | 0x0010 | 0x0100   # ProgramData's default for Users: add files and folders, attributes.


class Files(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-launch-checks-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def file(self, relative, text=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def refusing(self, *paths):
        """``program_place`` refusing ``paths`` (another account could add to or change them), trusting the rest."""
        refused = {os.path.normcase(os.fspath(path)) for path in paths}
        return mock.patch.object(windows_private, "program_place",
                                 lambda path: None if os.path.normcase(os.fspath(path)) in refused else os.fspath(path))


class ShimPartsTests(Files):
    """MUST-1: what a shim derives runs only where another account can't have put it."""

    def setUp(self):
        super().setUp()
        # The stand-in node.exe can't say its version: node_has_hooks is tested on its own
        # (test_native_windows_node_children).
        probe = mock.patch.object(cli_windows, "node_has_hooks", return_value=True)
        probe.start()
        self.addCleanup(probe.stop)

    def test_node_beside_a_shim_is_judged_and_a_refused_one_is_never_replaced_by_another(self):
        shim = self.file("npm/codex.cmd", NPM_SHIM)
        script = self.file("npm/node_modules/@openai/codex/bin/codex.js")
        node = self.file("npm/node.exe")
        asked = []
        with self.refusing():
            self.assertEqual(cli_windows.launch_command([str(shim)], lambda: asked.append(1), {})[0],
                             [str(node), "--require", str(cli_windows.PRELOAD), str(script)])
        with self.refusing(node), self.assertRaises(cli_windows.PlaceRefused) as caught:
            cli_windows.launch_command([str(shim)], lambda: asked.append(1) or "C:\\nodejs\\node.exe", {})
        self.assertEqual(asked, [])   # npm itself would run that node.exe, so no other one is looked for.
        self.assertIsInstance(caught.exception.args[0], Text)
        self.assertEqual(caught.exception.args[0].fields, {"program": "Node.js", "folder": str(node.parent)})

    def test_a_shims_exe_nested_shim_script_and_node_path_are_judged(self):
        exe = self.file("npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
        shim = self.file("npm/claude.cmd", EXE_SHIM)
        outer = self.file("yarn/claude.cmd", '@"%~dp0\\..\\npm\\claude.cmd"   %*\r\n')
        node_shim = self.file("npm/codex.cmd", NPM_SHIM)
        script = self.file("npm/node_modules/@openai/codex/bin/codex.js")
        for refused, command in ((exe, shim), (shim, outer), (script, node_shim)):
            with self.subTest(refused=refused.name), self.refusing(refused), \
                    self.assertRaises(cli_windows.PlaceRefused):
                cli_windows.launch_command([str(command)], lambda: "node.exe", {})
        modules = self.root / "pnpm-store" / "node_modules"
        modules.mkdir(parents=True)
        with self.refusing():
            self.assertEqual(cli_windows._require_shim_parts(["node.exe", str(script)], {"NODE_PATH": str(modules)}),
                             {"NODE_PATH": str(modules)})
        with self.refusing(modules):   # Another account could change it: left out, never loaded (SHOULD-1).
            self.assertEqual(cli_windows._require_shim_parts(["node.exe", str(script)], {"NODE_PATH": str(modules)}),
                             {"NODE_PATH": ""})

    def test_the_program_a_shim_starts_is_refused_when_a_script_changed_it(self):
        script = self.file("npm/node_modules/x/cli.js")
        node = self.file("npm/node.exe")
        made = {os.path.normcase(str(node))}
        with mock.patch.object(owned_paths, "script_made", lambda path: os.path.normcase(path) in made):
            with self.assertRaises(PermissionError) as caught:
                cli_windows._require_shim_parts([str(node), str(script)], {})
        self.assertEqual(caught.exception.run_refusal, owned_paths.RUN_AGENT_CHANGE)

    def test_vouching_a_shim_vouches_what_it_starts(self):
        shim = self.file("npm/codex.cmd", NPM_SHIM)
        script = self.file("npm/node_modules/@openai/codex/bin/codex.js")
        node = self.file("npm/node.exe")
        vouched = []
        with self.refusing(), \
                mock.patch.object(owned_paths, "vouch_program", lambda path: vouched.append(os.fspath(path))):
            cli_windows.vouch_found(str(shim), windows=True)
        self.assertEqual(vouched, [str(shim), str(node), str(script)])
        vouched.clear()
        with self.refusing(node), \
                mock.patch.object(owned_paths, "vouch_program", lambda path: vouched.append(os.fspath(path))):
            cli_windows.vouch_found(str(shim), windows=True)   # A refused part is never vouched; the launch refuses it.
        self.assertEqual(vouched, [str(shim)])


class OwnFolderTests(Files):
    """MUST-1's class: a program's own folder must let no other account add to it (DLLs, node.exe, node_modules)."""

    def place(self, program, lists):
        default = (ME, [(0, 0x03, FULL, ME)])
        with mock.patch.object(windows_private, "WINDOWS", True), \
                mock.patch.object(windows_private.file_owner, "_windows_own", return_value=(ME,)), \
                mock.patch.object(windows_private.file_owner, "_windows_owner",
                                  lambda path: lists.get(os.path.normcase(os.fspath(path)), default)[0]), \
                mock.patch.object(windows_private, "entries",
                                  lambda path: lists.get(os.path.normcase(os.fspath(path)), default)[1]):
            return windows_private.program_place(program)

    def test_a_folder_others_may_add_to_is_no_place_to_run_from(self):
        program = self.file("ProgramData/npm/claude.exe")
        folder = os.path.normcase(str(program.parent))
        self.assertEqual(self.place(program, {}), str(program))
        open_to_add = {folder: (ME, [(0, 0x03, FULL, ME), (0, 0x02, ADD_ONLY, USERS)])}   # (CI): subfolders too.
        self.assertIsNone(self.place(program, open_to_add))
        passed_on_only = {folder: (ME, [(0, 0x03, FULL, ME), (0, 0x0B, FULL, CREATOR), (0, 0x0B, ADD_ONLY, USERS)])}
        self.assertEqual(self.place(program, passed_on_only), str(program))   # Inherit-only: judged where it lands.
        above = os.path.normcase(str(program.parent.parent))
        self.assertEqual(self.place(program, {above: (ME, [(0, 0x00, ADD_ONLY, USERS)])}), str(program))  # C:\ too.

    def test_a_folder_place_keeps_its_own_rule(self):
        folder = self.root / "tools"
        folder.mkdir()
        self.assertEqual(self.place(folder, {}), str(folder))
        self.assertIsNone(self.place(folder, {os.path.normcase(str(folder)): (ME, [(0, 0, ADD_ONLY, USERS)])}))


class CurrentFolderTests(Files):
    """SHOULD-1: a lookup searches exactly the folders it names, never Angelo's current folder."""

    def test_each_folder_is_searched_by_itself_and_relative_ones_never(self):
        tools = self.root / "tools"
        tools.mkdir()
        asked = []

        def which(name, mode=None, path=None):
            asked.append((name, path))
            return None
        with mock.patch.object(shutil, "which", which):
            cli_windows.which_trusted("node.exe", [".", "relative\\bin", str(tools)], trusted=lambda path: True)
        self.assertEqual(asked, [(os.path.join(str(tools), "node.exe"), None)])

    def test_the_process_never_searches_its_current_folder_for_programs(self):
        environ, elsewhere = {}, {}
        cli_windows.no_current_folder_search(environ, windows=True)
        cli_windows.no_current_folder_search(elsewhere, windows=False)
        self.assertEqual((environ, elsewhere), ({"NoDefaultCurrentDirectoryInExePath": "1"}, {}))
        source = (HERE.parents[2] / "scripts/addons_core/angelo_agent/__init__.py").read_text(encoding="utf-8")
        register = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == "register")
        # Before anything else runs: only the declarations and the two imports that reach the guard come first
        # (W-25 sweep review: any other import could search for programs as it loads).
        before = []
        for node in register.body:
            if ast.unparse(node) == "no_current_folder_search()":
                break
            before.append(ast.unparse(node))
        allowed = {"import os, bpy", "from .cli_windows import no_current_folder_search"}
        self.assertTrue(all(line.startswith("global ") or line in allowed for line in before), before)
        self.assertIn("from .cli_windows import no_current_folder_search", before)

    def test_the_batch_route_runs_systems_cmd_with_no_delayed_expansion_and_no_current_folder(self):
        batch = self.file("tools/claude.cmd", "@echo off\r\nC:\\tools\\real-claude.exe %*\r\n")
        with mock.patch.dict(os.environ, {"SystemRoot": "C:\\Windows"}):
            line, extra = cli_windows.launch_command([str(batch), "--version"], None,
                                                     {"ComSpec": "C:\\Users\\x\\powershell.exe"})
        self.assertEqual(line, '"%s" /d /v:off /s /c ""%s" --version"' % (CMD, batch))
        self.assertEqual(extra, {"NoDefaultCurrentDirectoryInExePath": "1"})
        self.assertEqual(cli_windows.started_programs(line), [CMD, str(batch)])


class LaunchRouteTests(Files):
    """SHOULD-2: launch and run_cli check exactly what they start, and start nothing C refuses."""

    def route(self, refused):
        batch = self.file("tools/claude.cmd", "@echo off\r\nC:\\tools\\real-claude.exe %*\r\n")
        asked, started = [], []
        windows = lambda command, env, windows=None: real(command, env, windows=True)   # As on Windows.
        real = cli_runtime.runtime_command
        with mock.patch.object(cli_runtime, "runtime_command", windows), \
                mock.patch.dict(os.environ, {"SystemRoot": "C:\\Windows"}), \
                mock.patch.object(cli_runtime.agent_runtime, "check_start", lambda *a, **k: None), \
                mock.patch.object(windows_private, "program_place", os.fspath), \
                mock.patch.object(owned_paths, "may_run", lambda path: asked.append(path) or path not in refused), \
                mock.patch.object(cli_runtime.child_process, "run",
                                  lambda argv, **k: started.append(argv) or SimpleNamespace(returncode=0)), \
                mock.patch.object(cli_runtime.child_process, "popen", lambda argv, **k: started.append(argv)):
            for call in (cli_runtime.run_cli, cli_runtime.launch):
                try:
                    call([str(batch), "--version"], env={})
                except PermissionError:
                    started.append("refused")
        return batch, asked, started

    def test_a_plain_batch_cli_is_checked_as_the_shell_and_the_batch_file(self):
        batch, asked, started = self.route(refused=())
        self.assertEqual(asked, [CMD, str(batch)] * 2)
        self.assertEqual(len(started), 2)
        self.assertTrue(all(isinstance(argv, str) and argv.startswith('"%s"' % CMD) for argv in started))

    def test_nothing_starts_when_c_refuses_the_shell(self):
        _batch, _asked, started = self.route(refused=(CMD,))
        self.assertEqual(started, ["refused", "refused"])


class ScriptRecordTests(unittest.TestCase):
    """NIT 2: C's change record refuses a program even before this session's first script ran."""

    def test_a_program_a_script_wrote_in_any_session_is_never_started(self):
        with mock.patch.object(owned_paths, "may_run", lambda path: True), \
                mock.patch.object(owned_paths, "script_made", lambda path: path == "C:\\npm\\node.exe"):
            with self.assertRaises(PermissionError) as caught:
                owned_paths.require_runnable("C:\\npm\\node.exe")
            self.assertEqual(caught.exception.run_refusal, owned_paths.RUN_AGENT_CHANGE)
            self.assertEqual(owned_paths.require_runnable("C:\\npm\\other.exe"), "C:\\npm\\other.exe")


class KeyProgramTests(unittest.TestCase):
    """NIT 5: a managed policy's key program on Windows is an absolute .exe, never a batch file or a bare name."""

    def test_only_an_absolute_exe_is_a_key_program_on_windows(self):
        from angelo_agent import endpoint_keys
        for program, ok in (("C:\\sso\\key.exe", True), ("C:\\sso\\key.cmd", False), ("key.exe", False),
                            ("key", False), ("\\\\server\\share\\key.exe", True), ("C:key.exe", False)):
            with self.subTest(program=program):
                self.assertEqual(endpoint_keys.windows_program(program), ok)


if __name__ == "__main__":
    unittest.main()
