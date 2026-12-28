# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A live trial imports the add-on it is meant to: the checkout's when that is the app's bundled one, the app's own
when the run went ahead on a mismatch (``eval_addon_source``; doc/angelo/oneshot_tests.rst, "Pinned run
worktrees").

Evidence for the class: the session always put the checkout's ``scripts/addons_core`` first and enabled the add-on
from there, so a run on ``--allow-addon-mismatch`` (whose text says it tests "the app as it is") ran the checkout's
Python on an older app: A/B "before" arms that were the change under test (2026-11-27: 20 saved trials, four lanes).
The A arm is a stand-in folder layout here; the session's own lines are read as written.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eval_addon_source as source  # noqa: E402


def _path_judgements(tree):
    """Lines where a module's ``__file__`` is compared with, or tested to lie under, the checkout: ``ROOT``, an
    ``addons_core`` path, or a name assigned from either (``ADDON_ROOT = ROOT / "scripts/addons_core"``, followed
    through chains of such names): a check that rejects the app's byte-identical startup copy of the add-on."""
    def checkout(node, names):
        return any((isinstance(part, ast.Name) and part.id in names)
                   or (isinstance(part, ast.Constant) and isinstance(part.value, str) and "addons_core" in part.value)
                   for part in ast.walk(node))

    names, grew = {"ROOT"}, True
    while grew:   # Names assigned from the checkout, wherever they are assigned (module, function, split assignments).
        grew = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and checkout(node.value, names):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for part in ast.walk(target):
                        if isinstance(part, ast.Name) and part.id not in names:
                            names.add(part.id)
                            grew = True
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Compare) or (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                                                  and node.func.attr in ("is_relative_to", "startswith"))):
            continue
        content = any(isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute)
                      and part.func.attr in ("read_bytes", "read_text") for part in ast.walk(node))
        if not content and any(isinstance(part, ast.Attribute) and part.attr == "__file__" for part in ast.walk(node)) \
                and checkout(node, names):   # Comparing the files' bytes is the right check (gui_web_preview).
            lines.append(node.lineno)
    return lines

class SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="eval-addon-"))
        self.harness = self.root / "tests" / "python" / "angelo_agent"
        self.checkout_addon = self.root / "scripts" / "addons_core" / "angelo_agent" / "__init__.py"
        self.app_addon = self.root / "Angelo.app" / "5.3" / "scripts" / "addons_core" / "angelo_agent" / "__init__.py"
        for path in (self.harness / "x.py", self.checkout_addon, self.app_addon):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")

    def test_a_mismatched_run_imports_the_apps_own_add_on(self):
        self.assertEqual(source.choose(True), source.CHECKOUT)
        self.assertEqual(source.choose(False), source.APP)
        paths = source.session_paths(self.harness, source.APP)
        self.assertNotIn(str(self.root / "scripts" / "addons_core"), paths)
        self.assertEqual(paths, [str(self.harness)])

    def test_a_matching_run_imports_the_checkout_first(self):
        paths = source.session_paths(self.harness, source.CHECKOUT)
        self.assertEqual(paths[0], str(self.root / "scripts" / "addons_core"))

    def test_an_a_arm_that_loaded_any_other_add_on_is_stopped(self):
        # The A arm: asked for the app's own add-on. Loading the checkout's (the old behaviour) is a reason to stop.
        self.assertIn("imported this checkout's", source.loaded_problem(self.checkout_addon, source.APP, self.root))
        self.assertIsNone(source.loaded_problem(self.app_addon, source.APP, self.root))
        self.assertIn("imported another", source.loaded_problem(self.app_addon, source.CHECKOUT, self.root))
        self.assertIsNone(source.loaded_problem(self.checkout_addon, source.CHECKOUT, self.root))
        self.assertIn("unknown", source.loaded_problem(self.app_addon, "both", self.root))


class WiringTests(unittest.TestCase):
    """The session and the launcher use the source, as written."""

    def test_the_session_never_puts_the_checkouts_add_on_first_by_itself(self):
        text = (HERE / "eval_live_agent_session.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        literals = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                    and isinstance(node.value, str)]
        self.assertFalse([value for value in literals if "addons_core" in value],
                         "the session must take its sys.path from eval_addon_source.session_paths")
        self.assertIn("addon_source.session_paths(HERE, ADDON_SOURCE)", text)
        enable = text.index('addon_utils.enable("angelo_agent"')
        check = text.index("addon_source.loaded_problem(")
        first_use = text.index("from angelo_agent import")
        self.assertLess(enable, check)
        self.assertLess(check, first_use, "the imported add-on is checked before the trial uses it")

    def test_the_launcher_names_the_source_from_the_trials_stamp(self):
        text = (HERE / "eval_live_agent.py").read_text(encoding="utf-8")
        self.assertIn('addon_pin.SOURCE_ENV: pinned["imports"]}', text)
        self.assertIn("addon=pinned,", text)   # The trial's report records the add-on it imported.
        pin = (HERE / "bench_addon_pin.py").read_text(encoding="utf-8")
        self.assertIn('return dict(pinned, imports=imports(compared["matches"]))', pin)
        self.assertIn("return named or addon_source.choose(matches)", pin)   # A named source wins, else the flag's.


NAMES, RUN_TRIAL, NO_ADDON, APP_OWN, STOCK, CHILD, NOT_AN_APP = (
    "names the source", "through eval_live_agent.run_trial", "its app script never imports angelo_agent",
    "its app script imports only the app's own add-on", "starts stock Blender only",
    "an app's own child: inherits that process's environment", "starts no app (another program's --python)")
# Every file that starts an app with ``--python``, how its app scripts get their add-on, and the scripts it starts
# (beside this test). A new launcher fails test_every_launcher_is_classified until it is listed here.
LAUNCHERS = {
    "eval_live_agent.py": (NAMES, ["eval_live_agent_session.py"]),
    "scenario_dry_run.py": (RUN_TRIAL, ["scenario_dry_run_session.py"]),
    "parallel_dry_run.py": (RUN_TRIAL, ["parallel_dry_run_session.py"]),
    "scenario_plan_replay.py": (RUN_TRIAL, ["scenario_plan_replay_session.py"]),
    "parallel_live_trial.py": (NAMES, ["parallel_live_session.py"]),
    "run_native_suites.py": (NAMES, []),
    "render_region_probe.py": (NAMES, ["test_blender_render_region_pixels.py"]),
    "stress_blender_world_redo.py": (NAMES, ["stress_blender_world_redo.py"]),
    "bench_external_mcp_latency.py": (APP_OWN, ["bench_external_mcp_latency.py"]),
    "check_external_mcp_clients.py": (APP_OWN, ["check_external_mcp_clients.py"]),
    "check_mcp_discovery.py": (APP_OWN, ["check_mcp_discovery.py"]),
    "chat_clipboard_desktop.py": (APP_OWN, ["chat_clipboard_desktop.py"]),
    # Its one checkout insert is the host-side MCP client's (it compares the tool list): the app phase never runs it.
    "check_external_agent_live.py": (APP_OWN, []),
    "kill_recovery_driver.py": (APP_OWN, ["blender_kill_recovery.py"]),
    "update_carry_over_gate.py": (APP_OWN, ["update_carry_over_phases.py"]),
    "update_e2e_macos.py": (APP_OWN, ["update_e2e_driver.py"]),
    "update_e2e_windows.py": (APP_OWN, ["update_e2e_driver.py"]),
    "update_e2e_linux.py": (APP_OWN, ["update_e2e_driver.py"]),
    "bench_floor_launch.py": (NO_ADDON, ["floor_launch_probe.py"]),
    "bench_gpu.py": (NO_ADDON, ["bench_gpu.py"]),
    "bench_uv_checker.py": (NO_ADDON, ["bench_uv_checker_draw.py"]),
    "bench_shader_compile.py": (NO_ADDON, ["bench_shader_compile.py"]),
    "qa_machine.py": (NO_ADDON, ["qa_reference_workload.py"]),
    "scenario_capture_split.py": (NO_ADDON, ["scenario_capture_worker.py"]),
    "scenario_references.py": (NO_ADDON, ["scenario_capture_boot.py"]),
    "update_lines_shipped_client.py": (NO_ADDON, []),
    "bench_mcp_trial.py": (STOCK, []),
    "child_blender.py": (CHILD, []),
    "escapes_provenance.py": (CHILD, []),
    "packed_undo_children.py": (CHILD, []),
    "final_runs_mcp.py": (NOT_AN_APP, []),
    # Its in-app phase puts the app's own scripts/addons_core first (the bundled Resources), never the checkout's.
    "check_app_policy_live.py": (APP_OWN, ["check_app_policy_live.py"]),
    "scripts/angelo/release_launch_checks.py": (APP_OWN, []),
    "scripts/angelo/run_v400_regression_suite.py": (NAMES, []),
}
# Files whose checkout insert runs on the host, never in the app they start (read before exempting another).
HOST_SIDE = {
    "eval_addon_source.py": "defines the source",
    "check_external_agent_live.py": "the insert is the host MCP client's (it compares the tool list); its app phase "
                                    "imports the app's own add-on",
    "update_carry_over_gate.py": "the insert is the host gate's; 'import bpy' is in the text of the phases script, "
                                 "which imports the app's own add-on",
}
_INSERT = re.compile(r'(parents\[[23]\]|\bROOT\b|\broot\b|HERE\.parents\[2\])\s*/\s*"scripts(/addons_core"|"\s*/\s*"addons_core")')
REPO = HERE.parents[2]


def _launchers():
    found = {path.name for path in HERE.glob("*.py") if not path.name.startswith("test_")
             and '"--python"' in path.read_text(encoding="utf-8", errors="replace")}
    found |= {"scripts/angelo/" + path.name for path in (REPO / "scripts/angelo").glob("*.py")
              if '"--python"' in path.read_text(encoding="utf-8", errors="replace")}
    found |= {path.name for path in HERE.glob("*.py") if not path.name.startswith("test_")
              and "eval_live_agent.run_trial(" in path.read_text(encoding="utf-8", errors="replace")}
    return found


class LauncherTests(unittest.TestCase):
    """The whole class: every process a launcher starts inside an app imports the add-on it is meant to."""

    def test_every_launcher_is_classified(self):
        self.assertEqual(sorted(_launchers() - set(LAUNCHERS)), [], "classify each new launcher in LAUNCHERS")
        self.assertEqual(sorted(set(LAUNCHERS) - _launchers()), [], "a listed launcher no longer starts an app")

    def test_each_launcher_does_what_its_class_says(self):
        for name, (kind, scripts) in LAUNCHERS.items():
            text = (REPO / name if "/" in name else HERE / name).read_text(encoding="utf-8")
            with self.subTest(launcher=name):
                if kind == NAMES:
                    self.assertTrue(any(word in text for word in (
                        "addon_source.child_env(", "addon_source.ENV", "addon_pin.SOURCE_ENV")), name)
                elif kind == RUN_TRIAL:
                    self.assertIn("eval_live_agent.run_trial(", text)
                elif kind == CHILD:
                    self.assertIn("bpy.app.binary_path", text)
                for script in scripts:
                    body = (HERE / script).read_text(encoding="utf-8")
                    if kind == NO_ADDON:
                        self.assertNotRegex(body, r"(from|import) angelo_agent", script)
                    elif kind == APP_OWN:
                        self.assertIsNone(_INSERT.search(body), "%s puts the checkout's add-on first" % script)

    def test_every_app_script_that_puts_the_checkouts_add_on_first_follows_the_named_source(self):
        # Under --factory-startup nothing has imported angelo_agent when a --python script runs, so a script that
        # puts the checkout's scripts/addons_core first imports the checkout's unless it honours the named source:
        # suite_isolation (installs eval_addon_source's finder) or eval_addon_source itself.
        unguarded = []
        for path in sorted(HERE.glob("*.py")):
            body = path.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"^import bpy\b", body, re.M) or not _INSERT.search(body) or path.name in HOST_SIDE:
                continue
            if "import suite_isolation" not in body and "eval_addon_source.install()" not in body \
                    and "addon_source.session_paths(" not in body:
                unguarded.append(path.name)
        self.assertEqual(unguarded, [])
        for name, reason in HOST_SIDE.items():   # Still true of each: its checkout insert is not the app's.
            with self.subTest(exempt=name):
                self.assertTrue((HERE / name).is_file() and reason)

    def test_no_app_script_judges_the_add_on_by_its_path_under_the_checkout(self):
        # ``install`` adopts the app's startup copy of angelo_agent when it is the checkout's files byte for byte, so a
        # suite that asserts a module's ``__file__`` lies under the checkout fails on correct code (Mac 1 GUI run of
        # b6edc4dae33, 2026-11-30: 22 suites, among them view_wait, reply_stream, hidden_wait and essentials). The
        # origin check is ``verified_module_origin(module, require_checkout_match=True)``, which compares bytes.
        offenders = []
        for path in sorted(HERE.glob("*.py")):
            if path.name.startswith("test_native_") or path.name == "eval_addon_source.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), str(path))
            offenders += ["%s:%d" % (path.name, line) for line in _path_judgements(tree)]
        self.assertEqual(offenders, [], "judge the loaded add-on with verified_module_origin(..., "
                                        "require_checkout_match=True), never by its path")

    def test_the_path_judgement_scan_catches_each_spelling(self):
        # Held-out spellings the scan was not developed on, and the legitimate uses it must leave alone.
        bad = ('str(ROOT) in host.__file__', 'Path(m.__file__).resolve().is_relative_to(ROOT)',
               'Path(a.__file__).parent == (ROOT / "scripts/addons_core/angelo_agent")',
               'm.__file__.startswith(str(ROOT))', 'Path(m.__file__).is_relative_to(CHECKOUT / "addons_core")')
        good = ('Path(__file__).resolve().parents[3] == ROOT', 'Path(m.__file__).parent == package',
                'path.is_relative_to(ROOT)',
                # The bundle's own folder is no checkout (stock_asset_undo, eval_addon_source.from_app_bundle).
                'BUNDLE = bpy.utils.system_resource("SCRIPTS")\nPath(m.__file__).is_relative_to(BUNDLE)',
                'mine = ROOT / "scripts/addons_core/angelo_agent/x.py"\nPath(m.__file__).read_bytes() == mine.read_bytes()')
        # Held out: the checkout reached through names, as live_genai_smoke did (review of a8e4be4adc2, MUST 9).
        bad += ('ADDON_ROOT = ROOT / "scripts/addons_core"\nPath(m.__file__).resolve().is_relative_to(ADDON_ROOT)',
                'A = ROOT\nB = A / "scripts"\nC = B\nm.__file__.startswith(str(C))',
                'def f():\n    here: Path = ROOT / "x"\n    return Path(m.__file__).parent == here')
        for expression in bad:
            self.assertTrue(_path_judgements(ast.parse(expression)), expression)
        for expression in good:
            self.assertFalse(_path_judgements(ast.parse(expression)), expression)

    def test_suite_isolation_installs_the_source_in_every_app_process(self):
        text = (HERE / "suite_isolation.py").read_text(encoding="utf-8")
        self.assertIn("eval_addon_source.install()", text)

    def test_nothing_is_guessed_on_a_mismatch(self):
        from unittest import mock
        import native_addon_guard as guard
        app = Path("/apps/Angelo")
        with mock.patch.object(guard, "bundled_scripts", return_value=Path("/apps/5.3/scripts")), \
                mock.patch.object(guard, "check", return_value={"matches": False}) as check:
            with self.assertRaises(SystemExit) as stopped:   # Unnamed: stop and say how to name it.
                source.source_for(app, environ={})
            self.assertIn("%s=app" % source.ENV, str(stopped.exception))
            self.assertIn("%s=checkout" % source.ENV, str(stopped.exception))
            check.reset_mock()
            for named in (source.APP, source.CHECKOUT):   # Named: that one, with no comparison.
                self.assertEqual(source.child_env({source.ENV: named}, app)[source.ENV], named)
            check.assert_not_called()
            with self.assertRaises(SystemExit):
                source.source_for(app, environ={source.ENV: "both"})
            check.return_value = {"matches": True}
            self.assertEqual(source.export(app, environ := {}), source.CHECKOUT)
            self.assertEqual(environ, {source.ENV: source.CHECKOUT})
        with mock.patch.object(guard, "bundled_scripts", return_value=None):   # Stock Blender: never imports it.
            self.assertEqual(source.source_for(app, environ={}), source.CHECKOUT)

    def test_each_mismatch_warning_says_which_add_on_runs(self):
        import native_addon_guard as guard
        import run_native_suites
        result = {"source": {"folder": "/checkout", "digest": "a"}, "app": {"folder": "/app", "digest": "b"},
                  "differing": ["angelo_agent/x.py: differs"], "matches": False}
        self.assertIn("this checkout's add-on runs on that app's binary", guard.warning(result, source.CHECKOUT))
        self.assertIn("the app's own bundled add-on runs", guard.warning(result, source.APP))
        self.assertIn("ANGELO_EVAL_ADDON=app", guard.refusal(result, guard.SUITES_OVERRIDE))
        suites = Path(run_native_suites.__file__).read_text(encoding="utf-8")
        self.assertIn("addon_guard.warning(bundled, imports)", suites)
        self.assertIn("addon_source.ENV: imports", suites)
        self.assertIn("guard.warning(compared, imports(False))", (HERE / "bench_addon_pin.py").read_text())

    def test_the_finder_imports_the_named_folder_whatever_sys_path_says(self):
        import importlib
        folder = Path(tempfile.mkdtemp(prefix="addon-src-"))
        (folder / "addons_core" / "angelo_agent").mkdir(parents=True)
        (folder / "addons_core" / "angelo_agent" / "__init__.py").write_text("WHERE = 'app'\n")
        decoy = Path(tempfile.mkdtemp(prefix="addon-decoy-")) / "angelo_agent"
        decoy.mkdir()
        (decoy / "__init__.py").write_text("WHERE = 'checkout'\n")
        saved_modules, saved_path, saved_meta = sys.modules.pop("angelo_agent", None), list(sys.path), list(sys.meta_path)
        try:
            sys.path.insert(0, str(decoy.parent))
            source.install({source.ENV: source.APP}, app_scripts=folder)
            self.assertEqual(importlib.import_module("angelo_agent").WHERE, "app")
        finally:
            sys.modules.pop("angelo_agent", None)
            if saved_modules is not None:
                sys.modules["angelo_agent"] = saved_modules
            sys.path[:], sys.meta_path[:] = saved_path, saved_meta

    def test_angelos_own_startup_import_of_the_matching_app_add_on_is_followed_never_mixed(self):
        # mcp-org-policies' native4 proof (pool210-d, build4): Angelo's system startup module
        # (scripts/startup/angelo_addon_servers.py) imports the app's angelo_agent in every process, so every native
        # suite stopped with "imported ... before the checkout add-on was chosen" although the two were the same files.
        import types
        from unittest import mock
        import native_addon_guard
        folder = Path(tempfile.mkdtemp(prefix="addon-app-"))
        (folder / "addons_core" / "angelo_agent").mkdir(parents=True)
        init = folder / "addons_core" / "angelo_agent" / "__init__.py"
        init.write_text("")
        loaded = types.SimpleNamespace(__file__=str(init))
        saved_modules, saved_meta = sys.modules.get("angelo_agent"), list(sys.meta_path)
        try:
            sys.modules["angelo_agent"] = loaded
            for matches in (True, False):
                with self.subTest(matches=matches), \
                        mock.patch.object(native_addon_guard, "check", lambda binary, root, scripts=None:
                                          {"matches": matches and Path(scripts) == folder}):
                    environ = {source.ENV: source.CHECKOUT}
                    if matches:
                        self.assertEqual(source.install(environ, app_scripts=folder, binary="/app/Angelo"),
                                         folder / "addons_core")
                        self.assertEqual(environ[source.ENV], source.APP, "its children follow the same copy")
                    else:
                        with self.assertRaises(SystemExit):
                            source.install(environ, app_scripts=folder, binary="/app/Angelo")
            elsewhere = types.SimpleNamespace(__file__=str(Path(tempfile.mkdtemp(prefix="addon-other-")) / "x.py"))
            sys.modules["angelo_agent"] = elsewhere
            with mock.patch.object(native_addon_guard, "check", lambda binary, root, scripts=None: {"matches": True}), \
                    self.assertRaises(SystemExit):
                source.install({source.ENV: source.CHECKOUT}, app_scripts=folder, binary="/app/Angelo")
        finally:
            sys.modules.pop("angelo_agent", None)
            if saved_modules is not None:
                sys.modules["angelo_agent"] = saved_modules
            sys.meta_path[:] = saved_meta


class StartupLoadedTests(unittest.TestCase):
    """A launch without --factory-startup (a first launch) enables the add-on at startup, before any --python script
    chooses a source: first_launch_frames on release f674a359160 stopped with "imported ... before the checkout
    add-on was chosen" on an app whose bundled add-on WAS the checkout's (2026-11-28). The startup's copy serves a
    checkout run only when it is the checkout's file for file; any other already-loaded copy stops the process."""

    def setUp(self):
        import types
        from unittest import mock
        self.mock = mock
        self.app = Path(tempfile.mkdtemp(prefix="startup-app-"))
        self.scripts = self.app / "5.3" / "scripts"
        (self.scripts / "addons_core" / "angelo_agent").mkdir(parents=True)
        self.loaded = types.ModuleType("angelo_agent")
        self.loaded.__file__ = str(self.scripts / "addons_core" / "angelo_agent" / "__init__.py")
        saved_module, saved_meta = sys.modules.get("angelo_agent"), list(sys.meta_path)
        sys.modules["angelo_agent"] = self.loaded

        def restore():
            sys.modules.pop("angelo_agent", None)
            if saved_module is not None:
                sys.modules["angelo_agent"] = saved_module
            sys.meta_path[:] = saved_meta
        self.addCleanup(restore)

    def install(self, source_name, matches):
        import native_addon_guard as guard
        with self.mock.patch.object(guard, "bundled_scripts", return_value=self.scripts), \
                self.mock.patch.object(guard, "check", return_value={"matches": matches}):
            return source.install({source.ENV: source_name}, app_scripts=self.scripts, binary=str(self.app / "Angelo"))

    def test_the_startups_copy_serves_a_checkout_run_when_it_is_the_checkouts_code(self):
        # Both sides resolved: a macOS temporary folder is reached through the /var -> /private/var link.
        self.assertEqual(self.install(source.CHECKOUT, True).resolve(), (self.scripts / "addons_core").resolve())

    def test_a_different_startup_copy_stops_the_process_with_the_reason(self):
        with self.assertRaises(SystemExit) as stopped:
            self.install(source.CHECKOUT, False)
        self.assertIn("by the app's own startup", str(stopped.exception))
        self.assertIn(source.ENV + "=app", str(stopped.exception))

    def test_an_app_run_keeps_the_startups_copy_and_refuses_a_checkout_copy(self):
        self.assertEqual(self.install(source.APP, False), (self.scripts / "addons_core"))   # its own folder
        self.loaded.__file__ = str(source.CHECKOUT_ROOT / "scripts" / "addons_core" / "angelo_agent" / "__init__.py")
        with self.assertRaises(SystemExit) as stopped:
            self.install(source.APP, True)
        self.assertNotIn("startup", str(stopped.exception))   # not the app's startup: an earlier script's import

    def test_a_copy_from_a_third_place_is_never_called_the_startups(self):
        self.loaded.__file__ = str(Path(tempfile.mkdtemp(prefix="third-")) / "angelo_agent" / "__init__.py")
        with self.assertRaises(SystemExit) as stopped:
            self.install(source.CHECKOUT, True)
        self.assertIn("before the checkout add-on was chosen", str(stopped.exception))
        self.assertNotIn("startup", str(stopped.exception))

    def test_only_the_apps_own_bundled_folder_counts_as_the_startups_copy(self):
        import native_addon_guard as guard
        elsewhere = Path(tempfile.mkdtemp(prefix="startup-other-")) / "angelo_agent" / "__init__.py"
        with self.mock.patch.object(guard, "bundled_scripts", return_value=self.scripts), \
                self.mock.patch.object(guard, "check", return_value={"matches": True}):
            self.assertFalse(source.startup_twin(str(elsewhere), str(self.app / "Angelo")))
            self.assertTrue(source.startup_twin(self.loaded.__file__, str(self.app / "Angelo")))

    def test_exact_candidate_module_checks_bundle_bytes_in_app_mode(self):
        import os
        from types import ModuleType, SimpleNamespace

        import native_addon_guard as guard

        director = ModuleType("angelo_agent.director")
        director.__file__ = str(Path(self.loaded.__file__).with_name("director.py"))
        bpy = SimpleNamespace(app=SimpleNamespace(binary_path=str(self.app / "Angelo")),
                              utils=SimpleNamespace(system_resource=lambda _kind: self.scripts))
        with (self.mock.patch.dict(sys.modules, {"bpy": bpy, director.__name__: director}),
              self.mock.patch.dict(os.environ, {source.ENV: source.APP}),
              self.mock.patch.object(guard, "check") as compare):
            compare.return_value = {"matches": False, "app": str(self.app), "differing": ["director.py"]}
            self.assertEqual(source.verified_module_origin(director)["source"], source.APP)
            with self.assertRaises(AssertionError):
                source.verified_module_origin(director, require_checkout_match=True)
            compare.return_value = {"matches": True}
            self.assertEqual(source.verified_module_origin(director, require_checkout_match=True)["source"], source.APP)

    def test_the_checkouts_own_folder_is_its_proof_on_any_binary(self):
        # The 2026-12-01 audit (#311): a checkout run on another binary (--allow-addon-mismatch, a stock Blender)
        # imports this checkout's own files; demanding a byte-identical bundle there refused a supported mode. Only
        # the bundled copy standing in for the checkout is compared, or a caller that asks for it.
        import os
        from types import ModuleType, SimpleNamespace

        import native_addon_guard as guard

        package = source.CHECKOUT_ROOT / "scripts" / "addons_core" / "angelo_agent"
        self.loaded.__file__ = str(package / "__init__.py")
        director = ModuleType("angelo_agent.director")
        director.__file__ = str(package / "director.py")
        bpy = SimpleNamespace(app=SimpleNamespace(binary_path=str(self.app / "Angelo")),
                              utils=SimpleNamespace(system_resource=lambda _kind: self.scripts))
        with (self.mock.patch.dict(sys.modules, {"bpy": bpy, director.__name__: director}),
              self.mock.patch.dict(os.environ, {source.ENV: source.CHECKOUT}),
              self.mock.patch.object(guard, "check") as compare):
            compare.return_value = {"matches": False, "app": str(self.app), "differing": ["director.py"]}
            for strict in (False, True):
                origin = source.verified_module_origin(director, require_checkout_match=strict)
                self.assertEqual((origin["source"], origin["folder"]), (source.CHECKOUT, "checkout"))
            compare.assert_not_called()
            with self.assertRaises(AssertionError):   # Asked for explicitly, the bundle must match.
                source.verified_module_origin(director, require_bundle_match=True)


if __name__ == "__main__":
    unittest.main()
