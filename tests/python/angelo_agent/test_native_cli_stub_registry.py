# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No suite finds the machine's own provider CLI: every registered CLI is the suite's (``cli_stubs``).

The class: a suite's stub folder named only the CLIs it played (claude, codex), so a provider registered later (Google's
Antigravity CLI, ``agy``) was found where the machine had installed it, and a folder a suite adds once its script runs
is too late for the add-on's start-up discovery. On Mac 1 the window suites ran ``codesign`` on ``~/.local/bin/agy``
and the welcome offered a third CLI (2.2.0 restamp of d6c1755433d, 2026-12-02). Pinned here, with no Blender:

* ``cli_stubs`` reads the same registry the add-on searches with (``cli_runtime.RUNTIMES``);
* the runner puts a folder of ABSENT files for every registered CLI first on each non-LIVE suite's PATH, before Angelo
  starts, and a LIVE suite keeps the person's CLIs;
* every stub builder's folder holds every registered name, and Angelo's own resolver finds each one there ahead of a
  host install later on PATH;
* an ABSENT file reads as "not installed" and starts no program: refused by provenance before a signature check, or,
  started, an exec format error (``authentication`` reports that as "Native runtime unavailable");
* the writer never follows a link to a person's install;
* every test that sets PATH (assignment, ``update``, ``putenv`` or a child's environment mapping) keeps the inherited
  PATH or builds its folder with ``cli_stubs``. Scope: the files the runner starts (the manifest's suites) and the
  stand-ins they put on PATH; host tests and benches that start other children are not suites.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import errno
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
import cli_stubs  # noqa: E402
import fake_provider_cli  # noqa: E402
import hosted_codex_stand_in  # noqa: E402
import run_native_suites as runner  # noqa: E402
import native_suite_manifest as manifest  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import antigravity_cli, cli_runtime, gemini_subscription  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402

# What the runner starts (the manifest's suites) and the stand-ins they put on PATH: the files whose PATH is a suite's.
STAND_INS = {"cli_stubs.py", "fake_provider_cli.py", "hosted_codex_stand_in.py", "hosted_worker_chat.py",
             "hosted_rail_turns.py"}
# Files that set PATH without keeping the inherited one or calling cli_stubs, each with the reason no host CLI answers.
PATH_EXCEPTIONS = {
    "test_blender_runtime_symlink.py": "isolate_search replaces every search location in-process (PATH, the fixed "
                                       "folders, the ChatGPT app's Codex, the login shell, Windows' saved PATH) so a "
                                       "miss the suite checks stays a miss; start-up ran with the runner's folder",
    "bench_addon_pin.py": "a git child's environment (reading the checkout's head), never an Angelo",
}
# Calls that build a stub folder the cli_stubs way: cli_stubs itself or a builder that ends in cli_stubs.complete.
BUILDER_CALLS = {"cli_stubs.complete", "cli_stubs.inert", "cli_stubs.runner_folder", "cli_stubs.child_folder",
                 "fake_provider_cli.install",
                 "stand_in.install", "hosted_codex_stand_in.install", "stand_in.take_over",
                 "hosted_codex_stand_in.take_over"}
POSIX = os.name != "nt"


def dotted(node):
    """``a.b.c`` of a Name/Attribute chain, else ""."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def is_path_key(node):
    return isinstance(node, ast.Constant) and node.value == "PATH"


def path_values(tree):
    """``(line, value)`` for every PATH a module sets: ``x["PATH"] = v`` (os.environ, a child's env mapping),
    ``x.update(PATH=v)`` / ``x.update({"PATH": v})``, ``putenv("PATH", v)``, ``dict(PATH=v)``, and a ``{"PATH": v}``
    environment: one beside a HOME, passed as ``env=``, or bound to a name with "env" in it (a script namespace that
    happens to hold a PATH key is none of these)."""
    found, parents = [], {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Subscript) and is_path_key(target.slice):
                    found.append((node.lineno, node.value if isinstance(node, ast.Assign) else None))
        elif isinstance(node, ast.Call):
            name = dotted(node.func)
            for keyword in node.keywords:
                if keyword.arg == "PATH" and (name.endswith("update") or name == "dict"):
                    found.append((node.lineno, keyword.value))
            if name.endswith("update"):
                for argument in node.args:
                    if isinstance(argument, ast.Dict):
                        found += [(node.lineno, value) for key, value in zip(argument.keys, argument.values)
                                  if is_path_key(key)]
            if name.endswith("putenv") and node.args and is_path_key(node.args[0]):
                found.append((node.lineno, node.args[1] if len(node.args) > 1 else None))
        elif isinstance(node, ast.Dict) and any(is_path_key(key) for key in node.keys):
            keys = {key.value for key in node.keys if isinstance(key, ast.Constant)}
            parent = parents.get(node)
            bound = [t.id for t in getattr(parent, "targets", ()) if isinstance(t, ast.Name)]
            if ("HOME" in keys or (isinstance(parent, ast.keyword) and parent.arg == "env")
                    or any("env" in name.lower() for name in bound)):
                found += [(node.lineno, value) for key, value in zip(node.keys, node.values) if is_path_key(key)]
    return found


def keeps_inherited(value):
    """The new PATH reads the old one whole (``environ.get("PATH")``, ``environ["PATH"]``), so the runner's ABSENT
    folder, its first entry, stays; one that splits it and slices entries off does not."""
    if value is None or not any(is_path_key(n) for n in ast.walk(value)):
        return False
    return not any(isinstance(n, ast.Subscript) and isinstance(n.value, ast.Call)
                   and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == "split"
                   for n in ast.walk(value))


def builds_stubs(tree):
    """The module calls a stub builder (``BUILDER_CALLS``); a name in a comment or a string doesn't count."""
    return any(isinstance(n, ast.Call) and dotted(n.func) in BUILDER_CALLS for n in ast.walk(tree))


def built_names(tree):
    """Names every binding of which calls a stub builder (``folder = cli_stubs.complete(...)``): one rebound to
    anything else (``folder = "/usr/bin"``) anywhere in the module is not credited."""
    bindings = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            built = any(isinstance(n, ast.Call) and dotted(n.func) in BUILDER_CALLS for n in ast.walk(node.value))
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bindings.setdefault(target.id, []).append(built)
    return {name for name, built in bindings.items() if all(built)}


def unkept_paths(tree):
    """Lines that set a PATH which drops the inherited one and holds no stub folder: each value is judged on its own
    (a builder called elsewhere in the module doesn't excuse it)."""
    built = built_names(tree)

    def holds_stubs(value):
        return value is not None and any(
            (isinstance(n, ast.Call) and dotted(n.func) in BUILDER_CALLS) or (isinstance(n, ast.Name) and n.id in built)
            for n in ast.walk(value))
    return [line for line, value in path_values(tree) if not keeps_inherited(value) and not holds_stubs(value)]


def local_imports(tree, local):
    names = set()
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
        names |= {module for module in modules if module in local and not module.startswith("test_")}
    return names


def launched_files():
    """What the runner starts (the manifest's suites), the stand-ins they put on PATH, and every module of this folder
    a suite imports, directly or through another such module (a helper that builds a child's environment)."""
    local = {path.stem for path in HERE.glob("*.py")}
    files = {suite.script for suite in manifest.SUITES} | STAND_INS
    queue = sorted(files)
    while queue:
        name = queue.pop()
        try:
            tree = ast.parse((HERE / name).read_text(encoding="utf-8"))
        except (FileNotFoundError, SyntaxError):
            continue
        for module in local_imports(tree, local):
            if module + ".py" not in files:
                files.add(module + ".py")
                queue.append(module + ".py")
    return files


class Registry(unittest.TestCase):
    def test_stubs_read_the_add_on_registry(self):
        self.assertEqual(cli_stubs.registered(), tuple(cli_runtime.RUNTIMES))
        self.assertEqual(cli_stubs.registered_in_source(), tuple(cli_runtime.RUNTIMES))
        self.assertIn("agy", cli_stubs.registered())   # The provider that leaked on 2026-12-02.

    def test_mistakes_are_refused_before_anything_is_written(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                cli_stubs.complete(folder, ("claude", "not-a-provider"))
            with self.assertRaises(ValueError):
                cli_stubs.inert(folder, ("claude", "not-a-provider"))
            if POSIX:
                with self.assertRaises(ValueError):   # Declared as played, but nothing runnable is there.
                    cli_stubs.complete(folder, ("claude",))
            self.assertEqual(os.listdir(folder), [])


@unittest.skipUnless(POSIX, environment_skip("Stub folders are macOS and Linux only (cli_stubs: Windows' search "
                                             "has its own rules, not covered yet)"))
class Builders(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="angelo-cli-stubs-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        # A binary under an empty prefix: no bundled registry beside it, whatever this machine has installed.
        self.no_app = self.folder / "no-app/bin/blender"
        # A host install of every registered CLI, later on PATH than any stub folder: what the person has.
        self.host = self.folder / "host-bin"
        self.host.mkdir()
        for name in cli_stubs.registered():
            path = self.host / name
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o755)

    def resolved(self, folder):
        """Angelo's own resolver (``cli_runtime.find_executable``) for every registered CLI, ``folder`` first on PATH
        and the host install after it; fixed folders and the login shell are the host's too."""
        found = {}
        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(folder), str(self.host)))}), \
                patch.object(cli_runtime, "known_directories", lambda environ=None, home=None: [str(self.host)]), \
                patch.object(cli_runtime, "login_shell_path", lambda timeout=None: str(self.host)), \
                patch.object(cli_runtime.agent_runtime, "executable", lambda *a, **k: None):
            for name in cli_stubs.registered():
                found[name] = Path(cli_runtime._find_executable(name))
        return found

    def assert_shadows_the_host(self, folder):
        for name, path in self.resolved(folder).items():
            self.assertEqual(path.parent, Path(folder), "%s resolved outside the suite's folder: %s" % (name, path))

    def test_runner_puts_every_registered_cli_absent_first(self):
        suites = manifest.by_name()
        window = suites["test_blender_first_run"]
        live = next(s for s in manifest.SUITES if s.kind == manifest.LIVE and not s.live_env)
        base = {"PATH": str(self.host), "HOME": str(self.folder / "person")}
        env = runner.build_environment(window, self.folder / "suite", self.no_app, base,
                                       self.folder / "suite.log")
        first = Path(env["PATH"].split(os.pathsep)[0])
        self.assertEqual(first.name, cli_stubs.FOLDER)
        self.assertEqual(sorted(os.listdir(first)), sorted(cli_stubs.registered()))
        self.assertEqual(env["PATH"].split(os.pathsep)[1:], [str(self.host)])   # The rest as the caller had it.
        self.assert_shadows_the_host(first)
        live_env = runner.build_environment(live, self.folder / "live", self.no_app, base,
                                            self.folder / "live.log")
        self.assertNotIn(cli_stubs.FOLDER, live_env.get("PATH", ""))   # A LIVE suite runs the person's CLIs.

    def test_runner_covers_the_launched_apps_registry(self):
        """An app whose bundled add-on registers a CLI the checkout doesn't: that name is ABSENT too."""
        binary = self.folder / "app/bin/blender"
        source = binary.parent / "5.3/scripts/addons_core/angelo_agent/cli_runtime.py"
        source.parent.mkdir(parents=True)
        binary.write_text("")
        source.write_text("RUNTIMES = {%s, 'newcli': {}}\n" % ", ".join("%r: {}" % n for n in cli_stubs.registered()))
        folder = cli_stubs.runner_folder(self.folder / "profile", binary)
        self.assertEqual(sorted(os.listdir(folder)), sorted([*cli_stubs.registered(), "newcli"]))
        source.write_text("RUNTIMES = broken(\n")
        with self.assertRaises(SyntaxError):   # A bundle registry that can't be read refuses the run.
            cli_stubs.runner_folder(self.folder / "profile2", binary)

    def test_runner_folder_is_one_path_entry(self):
        folder = cli_stubs.runner_folder(self.folder / ("qa" + os.pathsep + "round2"))
        self.assertNotIn(os.pathsep, str(folder))
        self.assertEqual(sorted(os.listdir(folder)), sorted(cli_stubs.registered()))
        shutil.rmtree(folder)

    def test_runner_keeps_the_default_search_without_a_path(self):
        suite = manifest.by_name()["test_blender_first_run"]
        env = runner.build_environment(suite, self.folder / "suite", self.no_app, {}, self.folder / "s.log")
        self.assertEqual(env["PATH"].split(os.pathsep)[1:], os.defpath.split(os.pathsep))

    def test_no_writer_follows_a_link(self):
        """A reused folder that is itself a link, a played wrapper's name linked to an install, a declared stand-in
        that is a link to one: refused or replaced, and the person's install is never written."""
        before = {name: (self.host / name).read_bytes() for name in cli_stubs.registered()}
        linked = self.folder / "linked-folder"
        linked.symlink_to(self.host, target_is_directory=True)
        with self.assertRaises(ValueError):
            cli_stubs.complete(linked, ())
        with self.assertRaises(ValueError):
            fake_provider_cli.install(linked)
        reused = self.folder / "reused-bin"
        reused.mkdir()
        for name in cli_stubs.registered():
            (reused / name).symlink_to(self.host / name)
        fake_provider_cli.install(reused)
        hosted_codex_stand_in.install(reused, windows=False)
        self.assertFalse(any((reused / name).is_symlink() for name in cli_stubs.registered()))
        declared = self.folder / "declared"
        declared.mkdir()
        (declared / "codex").symlink_to(self.host / "codex")
        with self.assertRaises(ValueError):
            cli_stubs.complete(declared, ("codex",))
        self.assertEqual({name: (self.host / name).read_bytes() for name in cli_stubs.registered()}, before)

    def test_names_folders_and_registries_that_could_escape_are_refused(self):
        bad = self.folder / "bad-registry/5.3/scripts/addons_core/angelo_agent/cli_runtime.py"
        bad.parent.mkdir(parents=True)
        (self.folder / "bad-registry/blender").write_text("")
        bad.write_text("RUNTIMES = {%r: {}}\n" % str(self.host / "codex"))   # An absolute key escapes dir_fd.
        with self.assertRaises(ValueError):
            cli_stubs.runner_folder(self.folder / "p", self.folder / "bad-registry/blender")
        for name in ("..", "a/b", "", str(self.host / "codex")):
            with self.assertRaises(ValueError):
                cli_stubs.write_program(self.folder / "w", name, "x")
        outside = self.folder / "outside"
        (outside / "bin").mkdir(parents=True)
        (outside / "bin/codex").write_text("person's")
        (self.folder / "suite").mkdir()
        (self.folder / "suite/qa").symlink_to(outside, target_is_directory=True)   # A linked folder on the way.
        with self.assertRaises(ValueError):
            fake_provider_cli.install(self.folder / "suite/qa/bin")
        self.assertEqual((outside / "bin/codex").read_text(), "person's")
        with self.assertRaises(ValueError):   # A suite's own folder that PATH would split.
            fake_provider_cli.install(self.folder / ("qa" + os.pathsep + "x") / "bin")
        with self.assertRaises(ValueError):   # The suites import the app's add-on, whose registry isn't found.
            cli_stubs.runner_folder(self.folder / "p2", self.no_app, require_bundle=True)

    def test_a_childs_environment_keeps_the_runners_folder(self):
        runners = cli_stubs.runner_folder(self.folder / "runner")
        with patch.dict(os.environ, {cli_stubs.ENV: str(runners)}):
            self.assertEqual(cli_stubs.child_folder(self.folder / "child"), runners)
        with patch.dict(os.environ, {cli_stubs.ENV: ""}):
            own = cli_stubs.child_folder(self.folder / "child")
        self.assertEqual(sorted(os.listdir(own)), sorted(cli_stubs.registered()))
        suite = manifest.by_name()["test_blender_first_run"]
        env = runner.build_environment(suite, self.folder / "s", self.no_app, {"PATH": ""}, self.folder / "l")
        self.assertEqual(env["PATH"], env[cli_stubs.ENV])   # An empty PATH stays the folder alone.

    def test_no_provider_launch_can_start_the_hosts_cli(self):
        """The 2026-12-02 incident on the F4 candidate: a suite's press landed on Connect Gemini, whose sign-in ran the
        host's agy (--version, then ``agy acp`` and a real browser sign-in). With the runner's folder first on PATH and
        the host install behind it (on PATH, in the fixed folders and the login shell), every Gemini start (sign-in,
        status, launch: all ``antigravity_signin.inputs``) refuses before any process, and every registered name
        resolves to an ABSENT file that cannot run."""
        from angelo_agent import antigravity_signin
        # What a start imports on first use, imported before subprocess is patched: a module that subclasses
        # subprocess.Popen (pdf_process_limits) would otherwise be built on the stand-in, alone or in a suite.
        from angelo_agent import antigravity_cli, antigravity_provider, runtime_launch  # noqa: F401
        folder = cli_stubs.runner_folder(self.folder / "runner", self.no_app)
        launches = []

        def refuse(*args, **kwargs):
            launches.append(args[0] if args else kwargs.get("args"))
            raise AssertionError("a process started: %r" % (launches[-1],))

        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(folder), str(self.host)))}), \
                patch.object(cli_runtime, "known_directories", lambda environ=None, home=None: [str(self.host)]), \
                patch.object(cli_runtime, "login_shell_path", lambda timeout=None: str(self.host)), \
                patch.object(cli_runtime.agent_runtime, "executable", lambda *a, **k: None), \
                patch("subprocess.Popen", refuse), patch("subprocess.run", refuse):
            with self.assertRaises(RpcError):
                antigravity_signin.inputs()
            self.assertFalse(gemini_subscription.installation_present())
            for name in cli_stubs.registered():
                self.assertEqual(Path(cli_runtime._find_executable(name)).parent, folder, name)
        self.assertEqual(launches, [])
        for name in cli_stubs.registered():
            with self.assertRaises(OSError) as raised:
                subprocess.run([str(folder / name), "--version"], capture_output=True, timeout=10)
            self.assertEqual(raised.exception.errno, errno.ENOEXEC, name)

    def test_no_connect_row_can_offer_the_hosts_cli(self):
        """Before any Connect row can render, start-up's discovery (``refresh_installed``, run by the add-on at
        registration) answers "not installed" under the runner's folder, so an eligible person is never offered
        Connect Gemini (the F4 incident's press landed on that row): the welcome's rows read
        ``first_run.runtime_available``, which offers Gemini only once a discovery has found its CLI. Discovery resolves
        into the runner's folder and starts nothing: no signature check (macOS ``codesign``), no launch."""
        from angelo_agent import first_run
        folder = cli_stubs.runner_folder(self.folder / "runner", self.no_app)
        launches, found = [], []
        real_find = cli_runtime.find_executable

        def record(*args, **kwargs):
            launches.append(args[0] if args else kwargs.get("args"))
            raise AssertionError("a process started")

        def finding(*args, **kwargs):
            found.append(real_find(*args, **kwargs))
            return found[-1]

        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(folder), str(self.host)))}), \
                patch.object(cli_runtime, "known_directories", lambda environ=None, home=None: [str(self.host)]), \
                patch.object(cli_runtime, "login_shell_path", lambda timeout=None: str(self.host)), \
                patch.object(antigravity_cli, "find_executable", finding), \
                patch.object(gemini_subscription, "eligibility", lambda *a, **k: None), \
                patch.object(gemini_subscription, "_installed", None), \
                patch.object(gemini_subscription, "_account_directory", None), \
                patch("subprocess.Popen", record), patch("subprocess.run", record):
            self.assertFalse(first_run.runtime_available(gemini_subscription.MODE, None))   # Before any discovery.
            self.assertFalse(gemini_subscription.refresh_installed())
            self.assertFalse(first_run.runtime_available(gemini_subscription.MODE, None))
        self.assertEqual([Path(path).parent for path in found], [folder])   # The ABSENT agy, never the host's.
        self.assertEqual(launches, [])

    def test_fake_provider_cli_folder(self):
        folder = fake_provider_cli.install(self.folder / "bin")
        self.assertEqual(sorted(os.listdir(folder)), sorted(cli_stubs.registered()))
        for played in ("claude", "codex"):
            self.assertIn("fake_provider_cli.py", (folder / played).read_text())
        self.assert_shadows_the_host(folder)

    def test_hosted_stand_in_folder(self):
        folder = hosted_codex_stand_in.install(self.folder / "bin", windows=False)
        self.assertEqual(sorted(os.listdir(folder)), sorted(cli_stubs.registered()))
        self.assertIn("hosted_codex_stand_in.py", (folder / "codex").read_text())
        self.assert_shadows_the_host(folder)

    def test_inert_offline_folder(self):
        folder = cli_stubs.inert(self.folder / "offline-bin", ("codex", "claude"))
        self.assertEqual(sorted(os.listdir(folder)), sorted(cli_stubs.registered()))
        self.assertEqual((folder / "claude").read_text(), "#!/bin/sh\nexit 1\n")
        self.assert_shadows_the_host(folder)

    def test_writer_never_follows_a_link_to_an_install(self):
        """A reused folder whose entry links to the person's install: the link goes, the install is untouched."""
        install = self.host / "agy"
        before = install.read_bytes(), install.stat().st_mode
        folder = self.folder / "reused"
        folder.mkdir()
        for name in cli_stubs.registered():
            (folder / name).symlink_to(self.host / name)
        cli_stubs.inert(folder, ("codex",))
        cli_stubs.complete(folder, ("codex",))
        self.assertEqual((install.read_bytes(), install.stat().st_mode), before)
        for name in cli_stubs.registered():
            self.assertFalse((folder / name).is_symlink(), name)
            self.assertEqual((self.host / name).read_text(), "#!/bin/sh\nexit 0\n")

    def test_absent_reads_not_installed_and_starts_nothing(self):
        """Refused by provenance before any signature check (macOS ``codesign``); started anyway, an exec format
        error, which the sign-in check reports as "Native runtime unavailable" (a CLI that is not installed)."""
        folder = cli_stubs.runner_folder(self.folder)

        def no_signature(path):
            raise AssertionError("signature check of an ABSENT stub: it would start %s" % path)

        for platform in ("darwin", "linux"):
            with self.assertRaises(RpcError):
                antigravity_cli.require_provenance(str(folder / "agy"), platform=platform, signature=no_signature)
        launches = []

        def refuse(*args, **kwargs):
            launches.append(args[0] if args else kwargs.get("args"))
            raise AssertionError("a process started")

        with patch.dict(os.environ, {"PATH": str(folder)}), \
                patch.object(cli_runtime, "known_directories", lambda environ=None, home=None: []), \
                patch.object(cli_runtime, "login_shell_path", lambda timeout=None: ""), \
                patch("subprocess.Popen", refuse), patch("subprocess.run", refuse):
            self.assertFalse(gemini_subscription.installation_present())
        self.assertEqual(launches, [])
        for name in cli_stubs.registered():
            with self.assertRaises(OSError) as raised:
                subprocess.run([str(folder / name), "auth", "status"], capture_output=True, timeout=10)
            self.assertEqual(raised.exception.errno, errno.ENOEXEC, name)


def trees():
    """The modules of this folder that could match either scan, parsed once: ``(path, text, tree)``. Only a file
    naming ``PATH``, or a quoted registered CLI name with a ``for`` loop, is parsed (most of the ~1,600 never are)."""
    if not _TREES:
        quoted = ["'%s'" % name for name in cli_stubs.registered()] + ['"%s"' % name for name in cli_stubs.registered()]
        for path in sorted(HERE.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "PATH" in text or ("for " in text and any(name in text for name in quoted)):
                _TREES.append((path, text, ast.parse(text)))
    return _TREES


_TREES = []


def names_in(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def literal_stub_loops(tree, registered):
    """Line numbers of ``for NAME in (<literal registered names>)`` loops that write a file whose path is built from
    NAME (directly, or through a variable assigned from it): a stub folder that misses the next registered CLI."""
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.For) and isinstance(node.iter, (ast.Tuple, ast.List))
                and isinstance(node.target, ast.Name)):
            continue
        literal = {e.value for e in node.iter.elts if isinstance(e, ast.Constant)}
        if not literal or not literal <= registered:
            continue
        derived = {node.target.id}
        for inner in ast.walk(node):
            if isinstance(inner, ast.Assign) and names_in(inner.value) & derived:
                derived |= {t.id for t in inner.targets if isinstance(t, ast.Name)}
        for inner in ast.walk(node):
            if (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute)
                    and inner.func.attr in ("write_text", "write_bytes", "symlink_to", "chmod")
                    and names_in(inner.func.value) & derived):
                found.append(node.lineno)
                break
    return found


class Sources(unittest.TestCase):
    def test_every_path_a_test_sets_keeps_the_absent_folder(self):
        dropped, launched = [], launched_files()
        for path, _, tree in trees():
            if path.name not in launched or path.name in PATH_EXCEPTIONS:
                continue
            dropped += ["%s:%d" % (path.name, line) for line in unkept_paths(tree)]
        self.assertEqual(dropped, [], "these set a PATH that drops the inherited one (and with it the runner's ABSENT "
                                      "folder) without building a cli_stubs folder, so a registered provider CLI is "
                                      "found where the machine installed it")

    def test_the_scan_covers_the_suites_and_their_helpers(self):
        files = launched_files()
        self.assertGreater(len(files), 300)
        self.assertTrue({"test_blender_crash_handler.py", "fake_provider_cli.py", "qa_boot.py"} <= files)

    def test_exceptions_still_set_path(self):
        for name, reason in PATH_EXCEPTIONS.items():
            self.assertTrue(path_values(ast.parse((HERE / name).read_text(encoding="utf-8"))), "%s: %s" % (name, reason))

    def test_path_scan_sees_every_form(self):
        dropping = ['os.environ["PATH"] = "/usr/bin"', 'env["PATH"] = "/usr/bin"', 'os.environ.update(PATH="/bin")',
                    'env.update({"PATH": "/bin"})', 'os.putenv("PATH", "/bin")', 'run(cmd, env={"PATH": "/bin", "HOME": home})',
                    'run(cmd, env=dict(PATH="/bin"))']
        dropping += ['run(cmd, env={"PATH": "/bin"})', 'child_env = {"PATH": "/bin"}',
                     'f = cli_stubs.complete(x, ())\nf = "/usr/bin"\nos.environ["PATH"] = f',
                     'os.environ["PATH"] = os.pathsep.join(os.environ["PATH"].split(os.pathsep)[1:])',
                     'f = cli_stubs.complete(x, ())\nos.environ["PATH"] = "/bin"']
        for source in dropping:
            self.assertTrue(unkept_paths(ast.parse(source)), source)
        self.assertEqual(unkept_paths(ast.parse('namespace = {"bpy": bpy, "PATH": "x"}')), [])
        keeping = ['os.environ["PATH"] = str(BIN) + os.pathsep + os.environ.get("PATH", "")',
                   'env["PATH"] = folder + ":" + env["PATH"]']
        for source in keeping:
            self.assertEqual(unkept_paths(ast.parse(source)), [], source)
        # A builder named only in a comment or a string is not a stub folder.
        self.assertTrue(unkept_paths(ast.parse('# cli_stubs.complete(x, ())\nx = "fake_provider_cli.install("\n'
                                               'os.environ["PATH"] = "/bin"')))
        self.assertEqual(unkept_paths(ast.parse('os.environ["PATH"] = str(cli_stubs.complete(f, ()))')), [])
        self.assertEqual(unkept_paths(ast.parse('f = cli_stubs.complete(x, ())\nenv["PATH"] = str(f) + ":/bin"')), [])

    def test_no_literal_provider_stub_loop(self):
        """A stub folder written by a loop over literal provider names misses the next registered one: use
        ``cli_stubs.inert`` / ``cli_stubs.complete`` (the 2026-12-02 leak's shape: ``for name in ('codex', 'claude')``)."""
        registered, offenders = set(cli_stubs.registered()), []
        for path, _, tree in trees():
            if path.name not in ("cli_stubs.py", "fake_provider_cli.py", Path(__file__).name):
                offenders += ["%s:%d" % (path.name, line) for line in literal_stub_loops(tree, registered)]
        self.assertEqual(offenders, [])

    def test_loop_scan_sees_the_leak_shape_and_not_other_loops(self):
        registered = set(cli_stubs.registered())
        leak = ("for name in ('codex', 'claude'):\n    path = BIN / name\n    path.write_text('x')\n"
                "    path.chmod(0o700)\n")
        other = ("for runtime in ('claude', 'codex'):\n    reference = Path(folder, 'hero.jpg')\n"
                 "    reference.write_bytes(b'x')\n")
        self.assertEqual(literal_stub_loops(ast.parse(leak), registered), [1])
        self.assertEqual(literal_stub_loops(ast.parse(other), registered), [])


if __name__ == "__main__":
    unittest.main()
