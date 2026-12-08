# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows: the package scope holds in every Node process an npm CLI starts, and only in its own, on any host.

The break-it delta review of 87585dd9197 (round 3): a worker thread and a forked child of the CLI loaded packages
unscoped (SHOULD-R3-1); the preload failed open without a scope (NIT-R3-1); a Node without ``module.register`` leaves
``import`` unguarded (NIT-R3-2); the snapshot-git test never reached git (NIT-R3-3); a git-cloned CLI's package root
(NIT-R3-4). The final-head review of d4bc8a7db11: a child the CLI gave its own environment, or a worker its own
``execArgv``, was unscoped (NIT-1); the whole npm prefix was the CLI's scope (NIT-2); a Node probe that failed let the
CLI start unguarded (NIT-3). The real-Node tests run the CLI exactly as ``launch_command`` starts it. Contract:
doc/angelo/ai_providers.rst, "npm shims never run".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from test_native_windows_launch_scope import NODE, PRELOAD, Tree  # noqa: E402
from angelo_agent import cli_windows, owned_paths, snapshot_git  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

# Each part prints what `require("planted")` gave in it: planted only where Node walks above the package tree.
CHILD = ("let said; try { said = require('planted'); } catch (error) { said = error.code; }\n"
         "if (process.send) { process.send(said); } else if (require('node:worker_threads').parentPort) {"
         " require('node:worker_threads').parentPort.postMessage(said); } else { console.log(said); }\n")
CLI = r"""
const path = require('node:path'), { Worker } = require('node:worker_threads'), cp = require('node:child_process');
const here = (name) => path.join(__dirname, name);
const said = {};
const worker = new Worker(here('child.js'));
worker.once('message', (value) => {
  said.worker = value;
  const forked = cp.fork(here('child.js'));
  forked.once('message', (value) => {
    said.fork = value;
    said.spawn = cp.spawnSync(process.execPath, [here('child.js')], { encoding: 'utf8' }).stdout.trim();
    said.own = cp.spawnSync(process.execPath, [process.env.OWN_PROGRAM], { encoding: 'utf8' }).stdout.trim();
    console.log(JSON.stringify(said));
  });
});
"""


@unittest.skipUnless(NODE, environment_skip("Node.js is not installed on this host"))
class ChildrenTests(Tree):
    def test_workers_forks_and_spawned_node_children_are_scoped_and_the_persons_own_programs_are_not(self):
        shim, _script = self.npm(CLI)
        self.file("npm/node_modules/tool/child.js", CHILD)
        own = self.file("elsewhere/server.js", "console.log(require('own'));")   # An MCP server the person runs.
        self.file("elsewhere/node_modules/own/index.js", "module.exports = 'own';")
        with self.refusing():
            args, environment = cli_windows.launch_command([str(shim)], lambda: NODE, {"NODE_OPTIONS": "--no-warnings"})
        env = dict(os.environ, **environment, OWN_PROGRAM=str(own))
        done = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), '{"worker":"MODULE_NOT_FOUND","fork":"MODULE_NOT_FOUND",'
                                              '"spawn":"MODULE_NOT_FOUND","own":"own"}')
        self.assertTrue(environment["NODE_OPTIONS"].startswith("--no-warnings --require "))   # The person's first.

    def test_children_given_their_own_environment_or_exec_argv_are_scoped_too(self):
        """NIT-1: the scope traveled only in the inherited environment. Every route a CLI starts Node by, with an
        environment or ``execArgv`` it built itself, or after it deleted NODE_OPTIONS, finds nothing above the tree."""
        cli = r"""
const path = require('node:path'), { Worker } = require('node:worker_threads'), cp = require('node:child_process');
const child = path.join(__dirname, 'child.js'), clean = { PATH: process.env.PATH };
const wait = (start) => new Promise((ok) => { const it = start(); it.once('message', ok); it.once('error', ok); });
(async () => {
  const said = {};
  said.worker = await wait(() => new Worker(child, { execArgv: [], env: {} }));
  // Node 25 workers inherit the main thread's hooks, which hide the plant without the preload; Node 20.6-22's
  // don't, so the preload itself must run in a worker given its own execArgv.
  said.preloaded = await wait(() => new Worker("require('node:worker_threads').parentPort.postMessage("
    + "String(Boolean(globalThis[Symbol.for('angelo.node_scope')])))", { eval: true, execArgv: [], env: {} }));
  said.fork = await wait(() => cp.fork(child, [], { execArgv: [], env: clean }));
  said.spawnSync = cp.spawnSync(process.execPath, [child], { env: clean, encoding: 'utf8' }).stdout.trim();
  said.execFileSync = cp.execFileSync(process.execPath, [child], { env: clean, encoding: 'utf8' }).trim();
  said.spawn = await new Promise((ok) => { let out = '';
    const it = cp.spawn(process.execPath, [child], { env: clean }); it.stdout.on('data', (d) => { out += d; });
    it.on('close', () => ok(out.trim())); });
  said.esm = (await import('node:child_process')).spawnSync(process.execPath, [child],
                                                            { env: clean, encoding: 'utf8' }).stdout.trim();
  delete process.env.NODE_OPTIONS; delete process.env.ANGELO_NODE_SCOPE;
  said.deleted = cp.spawnSync(process.execPath, [child], { encoding: 'utf8' }).stdout.trim();
  // NIT-1 (review of b62dfc4c7b7): an options argument given as undefined or null, after the deletion above.
  said.undefinedOptions = String(cp.spawnSync(process.execPath, [child], undefined).stdout).trim();
  said.nullOptions = String(cp.execFileSync(process.execPath, [child], null)).trim();
  said.execNull = String(cp.execSync(`"${process.execPath}" "${child}"`, null)).trim();
  // NIT-7 (review of ae43d0016b2): Node itself refuses null options to spawnSync; with the preload it still does.
  try { cp.spawnSync(process.execPath, [child], null); said.spawnNull = 'ran'; } catch (e) { said.spawnNull = e.code; }
  said.own = cp.spawnSync(process.execPath, [process.env.OWN_PROGRAM], { env: clean, encoding: 'utf8' }).stdout.trim();
  console.log(JSON.stringify(said));
})();
"""
        shim, _script = self.npm(cli)
        self.file("npm/node_modules/tool/child.js", CHILD)
        own = self.file("elsewhere/server.js", "console.log(require('own'));")
        self.file("elsewhere/node_modules/own/index.js", "module.exports = 'own';")
        with self.refusing():
            args, environment = cli_windows.launch_command([str(shim)], lambda: NODE, {})
        done = subprocess.run(args, capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, **environment, OWN_PROGRAM=str(own)))
        self.assertEqual(done.returncode, 0, done.stderr)
        said = __import__("json").loads(done.stdout)
        self.assertEqual(said.pop("own"), "own")   # The person's own program, its environment rebuilt: untouched.
        self.assertEqual(said.pop("preloaded"), "true")
        self.assertEqual(said.pop("spawnNull"), "ERR_INVALID_ARG_TYPE")
        self.assertEqual(said, dict.fromkeys(("worker", "fork", "spawnSync", "execFileSync", "spawn", "esm", "deleted",
                                              "undefinedOptions", "nullOptions", "execNull"),
                                             "MODULE_NOT_FOUND"))

    def test_an_older_node_still_runs_the_persons_own_program(self):
        """NIT-2 (review of b62dfc4c7b7) and NIT-5 (review of ae43d0016b2): every Node the CLI starts carries the
        preload, and a Node older than 14.18 has neither ``setEnvironmentData`` nor ``node:`` module names (nor,
        before 12, worker threads). Simulated in this Node by taking them away before the preload loads."""
        source = PRELOAD.read_text(encoding="utf-8")
        self.assertNotRegex(source, r"require\(\s*[\"']node:")   # The names an old Node knows.
        _shim, _script = self.npm("")
        own = self.file("elsewhere/server.js", "console.log(require('own'));")
        self.file("elsewhere/node_modules/own/index.js", "module.exports = 'own';")
        no_data = self.file("elsewhere/no_data.js", "const t = require('worker_threads');"
                                                    " delete t.setEnvironmentData; delete t.getEnvironmentData;")
        no_workers = self.file("elsewhere/no_workers.js", "const M = require('module'), load = M._load;"
                               " M._load = function (name, ...rest) { if (/(^|:)worker_threads$/.test(name))"
                               " throw new Error('no workers'); return load.call(this, name, ...rest); };")
        for old in (no_data, no_workers):
            with self.subTest(old=old.name):
                done = subprocess.run([NODE, "--require", str(old), "--require", str(PRELOAD), str(own)],
                                      capture_output=True, text=True, timeout=60,
                                      env=dict(os.environ, ANGELO_NODE_SCOPE=str(self.root / "npm/node_modules/tool")))
                self.assertEqual((done.returncode, done.stdout.strip()), (0, "own"), done.stderr)

    def test_the_preload_named_on_the_command_line_refuses_to_run_without_a_scope(self):
        _shim, script = self.npm("console.log('ran');")
        env = {name: value for name, value in os.environ.items() if name != "ANGELO_NODE_SCOPE"}
        done = subprocess.run([NODE, "--require", str(PRELOAD), str(script)], capture_output=True, text=True, env=env,
                              timeout=60)
        self.assertEqual(done.returncode, 78, done.stderr)   # Its own refusal (EX_CONFIG), not any crash.
        self.assertNotIn("ran", done.stdout)
        self.assertIn("won't run", done.stderr)

    def test_the_node_in_use_is_asked_once_whether_it_can_guard_import(self):
        cli_windows._NODE_HOOKS.clear()
        self.assertTrue(cli_windows.node_has_hooks(NODE))
        with mock.patch.object(cli_windows.subprocess, "run", side_effect=AssertionError("asked twice")):
            self.assertTrue(cli_windows.node_has_hooks(NODE))


class OldNodeTests(Tree):
    """NIT-R3-2: a Node without module.register is refused, saying what to update (translated where shown)."""

    def test_a_node_that_cannot_guard_import_is_refused(self):
        shim, _script = self.npm("")
        with self.refusing(), mock.patch.object(cli_windows, "node_has_hooks", return_value=False), \
                self.assertRaises(cli_windows.NodeTooOld) as caught:
            cli_windows.launch_command([str(shim)], lambda: "C:\\old\\node.exe", {})
        self.assertEqual(caught.exception.args[0].fields, {"node": "C:\\old\\node.exe"})
        with self.refusing(), mock.patch.object(cli_windows, "node_has_hooks", return_value=None):
            cli_windows.launch_command([str(shim)], lambda: "node.exe", {})   # Not asked (no such program): run.

    def test_a_node_that_cannot_say_is_refused_and_asked_again_next_time(self):
        """NIT-3: a probe that timed out, failed to start or failed let the CLI start with ``import`` unguarded."""
        node = self.file("nodejs/node.exe")
        failures = (subprocess.TimeoutExpired("node", 30), OSError("busy"),
                    subprocess.CompletedProcess([], 1, "", "boom"))
        for failure in failures:
            cli_windows._NODE_HOOKS.clear()
            raised = isinstance(failure, BaseException)
            run = mock.Mock(side_effect=failure) if raised else mock.Mock(return_value=failure)
            with self.subTest(failure=type(failure).__name__), mock.patch.object(cli_windows.subprocess, "run", run), \
                    mock.patch.object(owned_paths, "require_runnable"), \
                    self.assertRaises(cli_windows.NodeUnchecked) as caught:
                cli_windows.node_has_hooks(str(node))
            self.assertEqual(caught.exception.args[0].fields, {"node": str(node)})
            self.assertEqual(caught.exception.refusal_code, "CHECK_FAILED")
            self.assertEqual(cli_windows._NODE_HOOKS, {})   # Not remembered: the next start asks again.
        self.assertIsNone(cli_windows.node_has_hooks(str(self.root / "missing" / "node.exe")))


class PackageRootTests(Tree):
    """NIT-R3-4: a CLI outside any node_modules (a git clone) is scoped to the folder of its package.json."""

    def test_the_nearest_package_json_holds_a_cloned_cli(self):
        script = self.file("tools/tool/bin/cli.js")
        self.file("tools/tool/package.json", "{}")
        self.assertEqual(cli_windows.package_root(script), self.root / "tools" / "tool")
        lone = self.file("loose/cli.js")
        self.assertEqual(cli_windows.package_root(lone), lone.parent)
        project = self.file("app/node_modules/.pnpm/t@1/node_modules/t/cli.js")   # A project's own pnpm store.
        self.assertEqual(cli_windows.package_root(project), self.root / "app" / "node_modules")

    def test_an_npm_package_is_scoped_to_its_own_folder_unless_its_dependencies_sit_beside_it(self):
        """NIT-2: the whole npm prefix made every global tool beside the CLI "the CLI's own"."""
        npm = self.file("npm/node_modules/@openai/codex/bin/codex.js")
        self.file("npm/node_modules/@openai/codex/package.json", '{"dependencies": {"dep": "1"}}')
        self.file("npm/node_modules/@openai/codex/node_modules/dep/index.js")   # npm -g nests them.
        self.file("npm/node_modules/eslint/bin/eslint.js")   # Another global tool in the same prefix.
        self.assertEqual(cli_windows.package_root(npm), self.root / "npm/node_modules/@openai/codex")
        bare = self.file("npm/node_modules/tool/cli.js")   # No package.json: nothing it could need beside it.
        self.assertEqual(cli_windows.package_root(bare), self.root / "npm/node_modules/tool")
        hoisted = self.file("yarn/global/node_modules/tool/cli.js")   # Yarn classic's global folder hoists.
        self.file("yarn/global/node_modules/tool/package.json", '{"dependencies": {"dep": "1"}}')
        self.file("yarn/global/node_modules/dep/index.js")
        self.assertEqual(cli_windows.package_root(hoisted), self.root / "yarn/global")
        broken = self.file("odd/node_modules/tool/cli.js")
        self.file("odd/node_modules/tool/package.json", "{not json")
        self.assertEqual(cli_windows.package_root(broken), self.root / "odd")   # Unreadable: what Node would load.


def link(link, target):
    """A directory link as pnpm makes one: a junction on Windows (no privilege needed), else a symlink."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class PnpmGlobalTests(Tree):
    """The final-head review of b62dfc4c7b7, SHOULD-1: pnpm's global layout keeps its ``.pnpm`` store BESIDE
    ``node_modules`` (``global/5/.pnpm``, as pnpm 9 made it on gate-sol-b), and a package's dependencies are links to
    other store entries, which Node loads by their real paths: the store's ``<pkg>@<version>`` folder held none."""

    def layout(self, cli_text):
        """``<root>/pnpm/global/5`` as ``pnpm add -g tool`` makes it, with ``dep`` a dependency of ``tool``."""
        store = self.root / "pnpm/global/5/.pnpm"
        tool = store / "tool@1.0.0/node_modules/tool"
        script = self.file(os.path.relpath(tool / "cli.js", self.root), cli_text)
        self.file(os.path.relpath(tool / "package.json", self.root), '{"dependencies": {"dep": "1.0.0"}}')
        dep = store / "dep@1.0.0/node_modules/dep"
        self.file(os.path.relpath(dep / "index.js", self.root), "module.exports = 'dep-ok';")
        self.file(os.path.relpath(dep / "index.mjs", self.root), "export default 'dep-ok';")
        self.file(os.path.relpath(dep / "package.json", self.root),
                  '{"name": "dep", "exports": {"import": "./index.mjs", "require": "./index.js"}}')
        link(store / "tool@1.0.0/node_modules/dep", dep)   # pnpm's sibling link to the dependency's entry.
        hoisted = store / "other@1.0.0/node_modules/other"   # Undeclared: pnpm's default hoisting serves it (NIT-6).
        self.file(os.path.relpath(hoisted / "index.js", self.root), "module.exports = 'other-ok';")
        link(store / "node_modules/other", hoisted)
        link(self.root / "pnpm/global/5/node_modules/tool", tool)   # The global node_modules holds links only.
        # Above the tree, as C:\node_modules could be.
        self.file("node_modules/planted/index.js", "module.exports = 'planted';")
        return script

    def test_the_store_and_the_links_share_one_root_whichever_path_names_the_script(self):
        script = self.layout("")
        self.assertEqual(cli_windows.package_root(script), self.root / "pnpm/global/5")
        through_link = self.root / "pnpm/global/5/node_modules/tool/cli.js"
        self.assertEqual(cli_windows.package_root(through_link), self.root / "pnpm/global/5")

    @unittest.skipUnless(NODE, environment_skip("Node.js is not installed on this host"))
    def test_a_pnpm_cli_loads_its_dependencies_by_require_and_import_and_nothing_above_its_tree(self):
        script = self.layout("""
const said = {};
try { said.require = require('dep'); } catch (error) { said.require = error.code; }
try { said.planted = require('planted'); } catch (error) { said.planted = error.code; }
try { said.hoisted = require('other'); } catch (error) { said.hoisted = error.code; }
import('dep').then((m) => { said.import = m.default; }, (error) => { said.import = error.code; })
  .then(() => console.log(JSON.stringify(said)));
""")
        scope = str(cli_windows.package_root(script))
        done = subprocess.run([NODE, "--require", str(PRELOAD), str(script)], capture_output=True, text=True,
                              timeout=60, env=dict(os.environ, ANGELO_NODE_SCOPE=scope))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(__import__("json").loads(done.stdout),
                         {"require": "dep-ok", "import": "dep-ok", "planted": "MODULE_NOT_FOUND",
                          "hoisted": "other-ok"})


class ChatGptCodexTests(Tree):
    """The ChatGPT app's bundled codex is judged as every other copy is: one an agent script changed is skipped
    before it is resolved (found by the lane's final-head check, 2026-11-26)."""

    def test_a_bundled_codex_a_script_changed_is_never_used(self):
        codex = self.file("Local/Programs/ChatGPT/resources/codex-cli/codex.exe")
        environ = {"LOCALAPPDATA": str(self.root / "Local")}
        with self.refusing():
            self.assertEqual(cli_windows.chatgpt_codex(environ), [str(codex)])
            with mock.patch.object(owned_paths, "script_made", lambda path: os.path.normcase(path) ==
                                   os.path.normcase(str(codex))):
                self.assertEqual(cli_windows.chatgpt_codex(environ), [])


class SnapshotGitTests(Tree):
    """NIT-R3-3: a git the snapshot finds itself reaches git only when C allows it."""

    def test_the_found_git_is_checked_before_it_runs(self):
        project = self.file("project/a.blend", "x")
        ran, checked = [], []
        with mock.patch.object(snapshot_git, "find_git", return_value="C:\\Git\\cmd\\git.exe"), \
                mock.patch.object(snapshot_git, "_run", lambda git, cwd, args, timeout: ran.append(git)):
            with mock.patch.object(owned_paths, "require_runnable", side_effect=PermissionError("refused")):
                self.assertEqual(snapshot_git.committed_project_times([str(project)]), {})
            self.assertEqual(ran, [])
            with mock.patch.object(owned_paths, "require_runnable", side_effect=checked.append):
                snapshot_git.committed_project_times([str(project)])
        self.assertEqual(checked, ["C:\\Git\\cmd\\git.exe"])
        self.assertEqual(set(ran), {"C:\\Git\\cmd\\git.exe"})   # Reached git once allowed.


if __name__ == "__main__":
    unittest.main()
