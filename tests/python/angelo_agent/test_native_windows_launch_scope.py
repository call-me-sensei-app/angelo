# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows: what an npm CLI loads stays in the package tree Angelo judged, and Git is found as a CLI is, on any host.

The break-it delta review of c3d6a15188e (round 2): Node resolves a bare package name through every ancestor's
``node_modules`` up to the drive's root, and a default ``C:\\`` lets any user create ``C:\\node_modules`` (SHOULD-R2-1);
pnpm's shims name NODE_PATH folders that need not exist (SHOULD-R2-2); Git Bash and the snapshot ``git`` came from PATH
unjudged (SHOULD-R2-3); Connect's own PATH search, inherit-only entries on a package's subfolders and a relative
Executable (NITs). The preload's own tests run the real Node when one is installed. Contract:
doc/angelo/ai_providers.rst, "Windows".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
from angelo_agent import cli_runtime, cli_windows, external_setup, owned_paths, snapshot_git, windows_private  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from test_native_windows_cli import NPM_SHIM  # noqa: E402

NODE = shutil.which("node")
PRELOAD = HERE.parents[2] / "scripts/addons_core/angelo_agent/assets/node_scope.cjs"


def pnpm_shim(script, node_path):
    """A shim exactly as pnpm 9.15's ``@zkochan/cmd-shim`` writes it (``generateCmdShim``, prog ``node``)."""
    return ('@SETLOCAL\r\n@IF NOT DEFINED NODE_PATH (\r\n  @SET "NODE_PATH=%s"\r\n) ELSE (\r\n'
            '  @SET "NODE_PATH=%s;%%NODE_PATH%%"\r\n)\r\n@IF EXIST "%%~dp0\\node.exe" (\r\n'
            '  "%%~dp0\\node.exe"  "%%~dp0\\%s" %%*\r\n) ELSE (\r\n  @SET PATHEXT=%%PATHEXT:;.JS;=;%%\r\n'
            '  node  "%%~dp0\\%s" %%*\r\n)\r\n') % (node_path, node_path, script, script)


class Tree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-launch-scope-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def file(self, relative, text=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)   # Found by the real shutil.which on any host.
        return path

    def refusing(self, *paths):
        """``program_place`` refusing ``paths`` and, as the real one does, any path that doesn't exist."""
        refused = {os.path.normcase(os.fspath(path)) for path in paths}
        return mock.patch.object(windows_private, "program_place", lambda path: None if (
            os.path.normcase(os.fspath(path)) in refused or not os.path.exists(path)) else os.fspath(path))

    def npm(self, cli_text):
        """``<root>/npm``: a global prefix with a shim and its package, and a package planted above it."""
        shim = self.file("npm/tool.cmd", NPM_SHIM.replace("@openai\\codex\\bin\\codex.js", "tool\\cli.js"))
        script = self.file("npm/node_modules/tool/cli.js", cli_text)
        self.file("npm/node_modules/tool/node_modules/inside/index.js", "module.exports = 'inside';")
        self.file("node_modules/planted/index.js", "module.exports = 'planted';")   # As C:\node_modules could be.
        self.file("node_modules/planted/index.mjs", "export default 'planted';")
        self.file("node_modules/planted/package.json",
                  '{"name": "planted", "exports": {"import": "./index.mjs", "require": "./index.js"}}')
        return shim, script


class LaunchScopeTests(Tree):
    """SHOULD-R2-1: node runs the script with Angelo's preload, scoped to the package tree, which is judged."""

    def test_a_shims_node_starts_with_the_preload_and_the_judged_package_tree(self):
        shim, script = self.npm("")
        with self.refusing():
            args, environment = cli_windows.launch_command([str(shim), "--version"], lambda: "node.exe", {})
        self.assertEqual(args, ["node.exe", "--require", str(PRELOAD), str(script), "--version"])
        self.assertEqual(environment["ANGELO_NODE_SCOPE"], str(self.root / "npm/node_modules/tool"))   # Its own tree.
        with self.refusing(self.root / "npm/node_modules/tool"), self.assertRaises(cli_windows.PlaceRefused):
            cli_windows.launch_command([str(shim)], lambda: "node.exe", {})   # Judged as a folder (NIT-R2-2).
        with self.refusing(PRELOAD), self.assertRaises(cli_windows.PlaceRefused):
            cli_windows.launch_command([str(shim)], lambda: "node.exe", {})


@unittest.skipUnless(NODE, environment_skip("Node.js is not installed on this host"))
class PreloadTests(Tree):
    """The preload in the real Node: nothing outside the scope loads, by require or import; inside, all does."""

    PROBE = ("let said = []; for (const name of ['inside', 'planted']) { try { said.push(name + '=' + require(name)); }"
             " catch (error) { said.push(name + ':' + error.code); } } console.log(said.join(' '));")
    IMPORT = ("const said = []; for (const name of ['planted']) { try { said.push(name + '=' + (await import(name))"
              ".default); } catch (error) { said.push(name + ':' + error.code); } } console.log(said.join(' '));")

    def run_node(self, script, scope):
        env = dict(os.environ, ANGELO_NODE_SCOPE=scope)
        command = [NODE, "--require", str(PRELOAD), str(script)] if scope else [NODE, str(script)]
        done = subprocess.run(command, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def test_require_finds_nothing_above_the_package_tree(self):
        _shim, script = self.npm(self.PROBE)
        self.assertEqual(self.run_node(script, ""), "inside=inside planted=planted")   # Node's own walk, unscoped.
        self.assertEqual(self.run_node(script, str(self.root / "npm")), "inside=inside planted:MODULE_NOT_FOUND")

    def test_import_finds_nothing_above_the_package_tree(self):
        script = self.file("npm/node_modules/tool/cli.mjs", self.IMPORT)
        self.npm("")
        self.assertEqual(self.run_node(script, ""), "planted=planted")
        self.assertEqual(self.run_node(script, str(self.root / "npm")), "planted:ERR_MODULE_NOT_FOUND")

    def test_the_cli_runs_as_launch_command_starts_it(self):
        shim, _script = self.npm(self.PROBE + " console.log(typeof process.env.ANGELO_NODE_SCOPE);")   # Kept: R3-1.
        with self.refusing():
            args, environment = cli_windows.launch_command([str(shim)], lambda: NODE, {})
        done = subprocess.run(args, capture_output=True, text=True, env=dict(os.environ, **environment), timeout=60)
        self.assertEqual(done.stdout.split(), ["inside=inside", "planted:MODULE_NOT_FOUND", "string"], done.stderr)


class NodePathTests(Tree):
    """SHOULD-R2-2: a NODE_PATH folder that doesn't exist is judged by the nearest folder that does."""

    def test_pnpm_names_folders_that_need_not_exist(self):
        store = self.root / "pnpm/global/5/.pnpm/tool@1.0.0/node_modules"   # pnpm's global store, beside node_modules.
        script = self.file("pnpm/global/5/.pnpm/tool@1.0.0/node_modules/tool/cli.js")
        missing = [store / "tool" / "node_modules", store.parent.parent / "node_modules"]   # Normal: never made.
        node_path = ";".join(str(folder) for folder in [*missing, store])
        shim = self.file("pnpm/tool.cmd", pnpm_shim(os.path.relpath(script, self.root / "pnpm").replace("/", "\\"),
                                                     node_path))
        with self.refusing():
            args, environment = cli_windows.launch_command([str(shim)], lambda: "node.exe", {})
        self.assertEqual(args[-1], str(script))
        if os.name == "nt":
            self.assertEqual(environment["NODE_PATH"], node_path)
        # As a real pnpm 9.15 global install names them (2026-11-26): every folder up to the drive's root, where any
        # user may make C:\\node_modules. A missing one whose nearest folder others may add to is dropped, not refused.
        rooted = self.root / "node_modules"   # Missing; its nearest existing folder (the "drive root") is open.
        with self.refusing(self.root):
            environment = cli_windows._require_shim_parts(
                ["node.exe", str(script)], {"NODE_PATH": ";".join([str(missing[0]), str(store), str(rooted)])})
        self.assertEqual(environment["NODE_PATH"], ";".join([str(missing[0]), str(store)]))
        with self.refusing(store):   # One that holds packages, judged itself: left out, never refusing the launch.
            environment = cli_windows._require_shim_parts(["node.exe", str(script)], {"NODE_PATH": str(store)})
        self.assertEqual(environment["NODE_PATH"], "")

    def test_an_existing_open_node_modules_is_left_out_and_the_cli_still_runs(self):
        """The final-head review of d4bc8a7db11, SHOULD-1: a ``C:\\node_modules`` any standard account made (or a
        stray ``npm install`` in ``C:\\`` left open) refused every pnpm-installed CLI. It is left out of NODE_PATH;
        Node never reads it, and the preload keeps the CLI to its own tree."""
        _shim, script = self.npm(PreloadTests.PROBE)
        planted = self.root / "node_modules"   # Exists, holds a package, and another account could change it.
        with self.refusing(planted):
            environment = cli_windows._require_shim_parts(["node.exe", str(script)], {"NODE_PATH": str(planted)})
            self.assertEqual(environment, {"NODE_PATH": ""})
            if not NODE:
                return
            args, environment = cli_windows._scoped([NODE, str(script)], environment, {})
        self.assertNotIn(str(planted), environment["ANGELO_NODE_SCOPE"].split(";"))
        done = subprocess.run(args, capture_output=True, text=True, env=dict(os.environ, **environment), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "inside=inside planted:MODULE_NOT_FOUND")


class GitTests(Tree):
    """SHOULD-R2-3: Git Bash and the snapshot git are found and judged as a CLI is, and git starts only as C allows."""

    def test_git_bash_comes_from_a_judged_git_and_is_judged_itself(self):
        bash = self.file("Program Files/Git/bin/bash.exe")
        git = self.file("Program Files/Git/cmd/git.exe")
        planted = self.file("Python39/Scripts/git.exe")
        self.file("Python39/Scripts/bash.exe")
        path = os.pathsep.join([str(planted.parent), str(git.parent)])
        with self.refusing(planted, planted.parent / "bash.exe"):
            self.assertEqual(cli_windows.git_bash({"PATH": path}), str(bash))   # The planted pair is never used.
        with self.refusing(bash):
            self.assertIsNone(cli_windows.git_bash({"PATH": str(git.parent)}))
        with self.refusing():
            self.assertEqual(cli_windows.git_bash({"CLAUDE_CODE_GIT_BASH_PATH": str(planted)}), str(planted))  # Theirs.

    def test_the_snapshot_git_is_found_judged_and_started_only_as_c_allows(self):
        git = self.file("Program Files/Git/cmd/git.exe")
        planted = self.file("Python39/Scripts/git.exe")
        environ = {"PATH": os.pathsep.join([str(planted.parent), str(git.parent)])}
        with self.refusing(planted):
            self.assertEqual(cli_windows.find_git(environ), str(git))
            self.assertEqual(snapshot_git.find_git(windows=True, environ=environ), str(git))
        ran = []
        with mock.patch.object(snapshot_git, "find_git", return_value=str(git)), \
                mock.patch.object(snapshot_git, "_run", lambda *a, **k: ran.append(a)), \
                mock.patch.object(owned_paths, "require_runnable", side_effect=PermissionError("refused")):
            self.assertEqual(snapshot_git.committed_project_times([str(self.root / "a.blend")]), {})
        self.assertEqual(ran, [])


class ConnectPathTests(Tree):
    """NIT-R2-1: Connect's own PATH search (no stand-in) searches each PATH folder by itself."""

    def test_connects_default_search_names_each_path_folder(self):
        tools = self.root / "tools"
        # As installed: on Windows a program the search finds has a PATHEXT extension (shutil.which never matches a
        # bare name there when it checks X_OK, as Python 3.12+ does), elsewhere it is the bare executable. Its case
        # on disk matches no PATHEXT spelling below: the search reports the folder's own entry whatever PATHEXT's
        # order and case (VM CI win-3, 2026-11-28: claude.EXE was reported for claude.exe).
        claude = self.file("tools/claude.Exe" if os.name == "nt" else "tools/claude")
        claude.chmod(0o755)
        real = cli_windows.which_trusted
        for pathext in (".COM;.EXE;.BAT;.CMD", ".exe", ".CMD;.BAT;.EXE", ".com;.Exe;.cmd"):
            seen = []

            def recording(name, directories, **options):
                seen.append(list(directories))
                return real(name, directories, **options)
            environ = {"PATH": os.pathsep.join([".", str(tools)]), "PATHEXT": pathext}
            with self.subTest(pathext=pathext), self.refusing(), mock.patch.dict(os.environ, environ), \
                    mock.patch.object(cli_windows, "which_trusted", recording), \
                    mock.patch.object(cli_windows, "known_directories", return_value=[]), \
                    mock.patch.object(cli_windows, "registry_path", return_value=[]):
                found = external_setup.find_cli("claude", None, {}, "win32")
                self.assertEqual(found, str(claude))
                self.assertEqual(seen[0], [".", str(tools)])   # which_trusted skips the relative one itself.

    def test_a_found_name_is_spelled_as_on_disk(self):
        """Windows compares names whatever their case; the name reported is the folder's own entry (any host)."""
        program = self.file("tools/claude.exe")
        spelled = os.path.join(str(program.parent), "claude.EXE")
        self.assertEqual(cli_windows.on_disk_name(spelled, windows=True), str(program))
        self.assertEqual(cli_windows.on_disk_name(str(program), windows=True), str(program))
        self.assertEqual(cli_windows.on_disk_name(spelled, windows=False), spelled)   # Elsewhere names are exact.
        missing = os.path.join(str(self.root), "none", "claude.EXE")
        self.assertEqual(cli_windows.on_disk_name(missing, windows=True), missing)


class ExecutableTests(Tree):
    """NIT-R2-4: the Executable chosen in Preferences is used only as an absolute path."""

    def test_a_relative_executable_is_never_used(self):
        chosen = self.file("chosen/claude.exe")
        environ = {"PATH": "", "LOCALAPPDATA": str(self.root / "none")}
        with self.refusing(), mock.patch.object(cli_windows, "known_directories", return_value=[]), \
                mock.patch.object(cli_windows, "git_bash", return_value="C:\\Git\\bin\\bash.exe"), \
                mock.patch.object(cli_runtime, "_process_path", return_value=""):
            self.assertEqual(cli_runtime._find_windows("claude", str(chosen), environ, lambda: []), str(chosen))
            cwd = os.getcwd()
            os.chdir(chosen.parent)
            self.addCleanup(os.chdir, cwd)
            with self.assertRaises(RpcError):
                cli_runtime._find_windows("claude", "claude.exe", environ, lambda: [])


if __name__ == "__main__":
    unittest.main()
