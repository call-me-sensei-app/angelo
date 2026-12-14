# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only regressions for the native suite manifest and runner; Blender is never launched.

Process tests use a tiny fake "binary" (a host Python script) to exercise real
launch, isolation, timeout and signal handling.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import account_fixtures  # (made-up sign-ins, provider_accounts)
from host_test_policy import environment_skip
import host_waits
import native_suite_checks as checks
import native_suite_manifest as manifest
import native_suite_paths
import native_suite_process
import run_native_suites as runner
from angelo_agent import product_env  # The runner put the add-on directory on sys.path.

SUITES = manifest.by_name()
WINDOWS_ATTACHMENT = "test_blender_team_attachment_windows"
SECRETS = {"OPENAI_API_KEY": "sk-fixture", "ANTHROPIC_API_KEY": "fixture", "CODEX_HOME": "/real/.codex",
           "ANGELO_ENGINE_SURFACE": "BASE", "ANGELO_QA_KEEP_OPEN": "1", "PYTHONPATH": "/real/site",
           "BLENDER_USER_CONFIG": "/real/blender/config", "ANGELO_QA_LIVE_CODEX": "1"}
REAL_HOME = "/Users/real-user-fixture"
# A Windows caller's system and profile variables (fixture values; os.environ spells them in upper case).
WINDOWS_ENV = {"SYSTEMROOT": "C:\\Windows", "WINDIR": "C:\\Windows", "COMSPEC": "C:\\Windows\\system32\\cmd.exe",
               "PATHEXT": ".COM;.EXE;.BAT;.CMD", "PROGRAMFILES(X86)": "C:\\Program Files (x86)",
               "PROGRAMDATA": "C:\\ProgramData", "PROCESSOR_ARCHITECTURE": "AMD64", "NUMBER_OF_PROCESSORS": "8",
               "USERNAME": "real-user-fixture", "USERPROFILE": "C:\\Users\\real-user-fixture",
               "APPDATA": "C:\\Users\\real-user-fixture\\AppData\\Roaming",
               "LOCALAPPDATA": "C:\\Users\\real-user-fixture\\AppData\\Local",
               "HOMEDRIVE": "C:", "HOMEPATH": "\\Users\\real-user-fixture"}
FAKE_BINARY = """#!{python}
import json, os, signal, subprocess, sys, time
from pathlib import Path
behavior = Path(sys.argv[sys.argv.index("--python") + 1]).stem
qa = Path(os.environ["ANGELO_QA_DIR"])
(qa / "env.json").write_text(json.dumps(dict(os.environ)))
if behavior == "fake_sleep":
    time.sleep(60)
if behavior == "fake_sleep_group":
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pgid = os.getpgrp() if hasattr(os, "getpgrp") else None
    tmp = qa / "pid.json.tmp"
    tmp.write_text(json.dumps({{"pid": os.getpid(), "pgid": pgid, "grandchild_pid": grandchild.pid}}))
    os.replace(tmp, qa / "pid.json")
    time.sleep(60)
if behavior.startswith("fake_timed_"):
    started = time.monotonic_ns()
    time.sleep(0.2)
    ended = time.monotonic_ns()
    (qa / "window.json").write_text(json.dumps({{"started": started, "ended": ended}}))
if behavior == "fake_signal":   # Windows has no signals: an unhandled exception's NTSTATUS exit instead.
    os._exit(-1073741819) if os.name == "nt" else os.kill(os.getpid(), signal.SIGTERM)
(qa / "report.json").write_text(json.dumps({{"success": behavior != "fake_quit_failed", "checks": {{"a": True}}}}))
if behavior == "fake_assert":
    print("BLI_assert failed: source/x.cc:1, f(), at 'false'", file=sys.stderr, flush=True)
print("FAKE_OK", flush=True)
if behavior == "fake_exit_crash":   # Everything reported and said; then the process dies on its way out.
    os._exit(-1073741819) if os.name == "nt" else os.kill(os.getpid(), signal.SIGTERM)
"""


def fake_suite(name, **values):
    values.setdefault("report", manifest.Report("report.json"))
    return manifest.Suite(name + ".py", values.pop("kind", manifest.BACKGROUND), "fixture", **values)


# A suite's variables that name no folder of its own (flags, the binary under test, the timeout scale).
NOT_FOLDERS = ("ANGELO_DISABLE_DEFAULT_CHAT", "ANGELO_EXPECTED_BINARY", "ANGELO_DISABLE_KEYCHAIN",
               "ANGELO_DISABLE_INTRO", "ANGELO_DISABLE_HERO", "ANGELO_AGENT_RUNTIME", "ANGELO_JOURNAL_VERIFY",
               "ANGELO_JOURNAL_TOUCHES", "ANGELO_STRICT_CHANGE_REPORTS", runner.qa_waits.SCALE_ENV,
               runner.qa_waits.FACTOR_ENV)


class ManifestTests(unittest.TestCase):
    def test_every_native_suite_is_classified_exactly_once(self):
        scripts = [suite.script for suite in manifest.SUITES]
        self.assertEqual(len(scripts), len(set(scripts)))
        self.assertEqual(sorted(scripts), sorted(path.name for path in HERE.glob("test_blender_*.py")))

    def test_no_stale_entries(self):
        for name in [s.script for s in manifest.SUITES] + list(manifest.EXCLUDED) + list(manifest.HELPERS):
            with self.subTest(name=name):
                self.assertTrue((HERE / name).is_file())

    def test_every_other_python_entry_point_is_classified(self):
        suites, excluded, helpers = {s.script for s in manifest.SUITES}, set(manifest.EXCLUDED), manifest.HELPERS
        self.assertFalse(suites & excluded or suites & helpers or excluded & helpers)
        for path in HERE.glob("*.py"):
            if not path.name.startswith("test_native_"):
                with self.subTest(file=path.name):
                    self.assertIn(path.name, suites | excluded | helpers)
        for path in list(HERE.glob("benchmark_*.py")) + list(HERE.glob("stress_*.py")):
            self.assertIn(path.name, excluded)

    def test_flags_are_consistent_with_class(self):
        for suite in manifest.SUITES:
            with self.subTest(suite=suite.name):
                self.assertIn(suite.kind, manifest.CLASSES)
                self.assertTrue(suite.report is not None or suite.marker, "needs a receipt or marker")
                self.assertGreater(suite.timeout, 0)
                self.assertEqual(suite.window is None, suite.kind != manifest.LIVE)
                self.assertFalse(suite.event_simulate and suite.real_input, "simulated events need the isolation")
                if suite.kind == manifest.BACKGROUND:
                    # event_simulate is allowed as its own declaration (the runner passes the flag; the suite
                    # asserts it is on: native_suite_harness); nothing else of a window's.
                    self.assertFalse(suite.default_chat or suite.first_launch or suite.real_input)
                    if suite.host_launcher:  # A background host driver starts only background app processes.
                        self.assertIn('"--background"', (HERE / suite.script).read_text(encoding="utf-8"))
                else:
                    self.assertFalse(suite.gui_superset)
                if suite.kind != manifest.LIVE:
                    self.assertFalse(suite.live_env)
                for argument in suite.host_args:
                    argument.format(binary="b", qa="q")
        self.assertEqual({s.name for s in manifest.SUITES if s.kind == manifest.LIVE},
                         {"test_blender_api_tls", "test_blender_chat_usage_live", "test_blender_cross_provider_live",
                          "test_blender_keychain_live", "test_blender_credential_manager_live",
                          "test_blender_secret_service_live", "test_blender_shared_sessions",
                          # Need Angelo's installed motion runtime (ANGELO_MOTION_DIR; Kimodo also an NVIDIA GPU), 2.2.0.
                          "test_blender_motion_job_gpu", "test_blender_motion_between_live",
                          "test_blender_motion_poses_gpu", "test_blender_motion_setup_live",
                          "test_blender_gemini_subscription_live"})

    def test_manifest_matches_each_suites_own_guards_and_receipts(self):
        for suite in manifest.SUITES:
            source = (HERE / suite.script).read_text(encoding="utf-8")
            guards = [line for line in source.splitlines() if line.lstrip().startswith("assert ")]
            with self.subTest(suite=suite.name):
                if any("not bpy.app.background" in line for line in guards):
                    self.assertTrue(suite.needs_window or suite.host_launcher)
                elif any("bpy.app.background" in line or '"--background" in' in line for line in guards):
                    self.assertFalse(suite.needs_window)
                if "event_simulate(" in source or any("--enable-event-simulate" in line for line in guards):
                    self.assertTrue(suite.event_simulate or suite.host_launcher)
                pops_default_chat = re.search(r"product_env\.clear\(['\"]DISABLE_DEFAULT_CHAT", source)
                self.assertEqual(bool(pops_default_chat), suite.default_chat)
                if suite.first_launch:   # It starts with Angelo's startup on: the first frames are the real ones.
                    self.assertTrue(suite.default_chat)
                    self.assertNotRegex(source, r"product_env\.clear\(['\"]DISABLE_INTRO")
                    self.assertNotIn("bpy.ops.wm.splash(", source, "Blender's startup splash is never reopened")
                requires_nested_state = re.search(r"is_relative_to\(OUT\b", source)
                self.assertEqual(bool(requires_nested_state), suite.state_in_qa)
                if suite.report is not None:
                    self.assertIn(suite.report.env or Path(suite.report.path).name, source)
                if suite.marker:
                    self.assertIn(suite.marker, source)
                for value in suite.live_env + suite.options_env + tuple(a for a in suite.extra_args if not a.startswith("--")):
                    self.assertIn(value, source)
                if 'system_resource("SCRIPTS")' in source:
                    self.assertEqual(suite.notes, manifest.INSTALLED_HOST)

    def test_every_receipt_writes_the_field_the_runner_reads(self):
        """release-105 fix round: two headless fixtures wrote "passed" and every check passed, yet the runner read
        "success" and failed them as success=None. Each suite whose receipt the runner reads by a field writes that
        field: a script that writes its own receipt (a json.dump or write_text(json.dumps( in it) in its own text or
        a script it runs (runpy);
        one that leaves the receipt to helpers it imports from this folder, in those helpers."""
        def sources(script):
            text = (HERE / script).read_text(encoding="utf-8")
            run = {name for name in re.findall(r"[\"'](\w+)\.py[\"']", text) if (HERE / (name + ".py")).is_file()}
            if not re.search(r"write_text\(\s*json\.dumps\(|\bjson\.dump\(", text):   # Receipt left to helpers.
                names = re.findall(r"^\s*(?:from\s+(\w+)\s+import|import\s+(\w+))", text, re.M)
                run |= {name for pair in names for name in pair if name and (HERE / (name + ".py")).is_file()}
            return [text] + [(HERE / (name + ".py")).read_text(encoding="utf-8") for name in sorted(run)]
        for suite in manifest.SUITES:
            if suite.report is None or suite.report.success_key is None:
                continue
            key = suite.report.success_key
            with self.subTest(suite=suite.name):
                self.assertTrue(any(re.search(r"[\"']%s[\"']\s*[:\]]|\b%s\s*=" % (key, key), text)
                                    for text in sources(suite.script)),
                                "%s's receipt never writes %r, the field the runner reads" % (suite.script, key))

    def test_a_receipt_without_the_field_says_so(self):
        spec = manifest.Report("report.json")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            path.write_text(json.dumps({"checks": {"a": True}, "passed": True}))
            reasons = checks.validate_report(spec, path, started_at=0)
        self.assertEqual(reasons, ["report has no 'success' field (it has checks, passed): the suite must write it"])

    def test_host_driver_output_matches_its_report_path(self):
        drivers = [suite for suite in manifest.SUITES if suite.host_launcher]
        self.assertEqual({s.name for s in drivers}, {"test_blender_crash_handler", "test_blender_memory_project_resume",
                                                 "test_blender_crash_continue_gui",   # 2.1.0: two launches, a SIGKILL.
                                                 "test_blender_external_cli", "test_blender_external_mcp",
                                                     "test_blender_keychain_live", "test_blender_legacy_migration",
                                                     "test_blender_credential_manager_live",
                                                     "test_blender_secret_service_live",
                                                     "test_blender_app_identity", "test_blender_perf_ratchet",
                                                     "test_blender_settings_import", "test_blender_prefs_and_quit",
                                                     "test_blender_first_launch_frames", "test_blender_godot_link_e2e", "test_blender_godot_link_busy",
                                                     "test_blender_godot_physics_e2e",
                                                     "test_blender_gpu_startup_fallback",
                                                     "test_blender_rna_none_pointer_params",
                                                     "test_blender_redo_packed_linked_tracking"})
        for suite in drivers:
            with self.subTest(suite=suite.name):
                out = suite.host_args[suite.host_args.index("--out") + 1]
                self.assertEqual(Path(out.format(qa="q")).name, Path(suite.report.path).parent.name)

    def test_platform_applicability_is_explained_and_matches_each_suites_code(self):
        for suite in manifest.SUITES:
            with self.subTest(suite=suite.name):
                self.assertEqual(bool(suite.platforms), bool(suite.platform_reason))
                self.assertLessEqual(set(suite.platforms), {"darwin", "linux", "win32"})
                source = (HERE / suite.script).read_text(encoding="utf-8")
                if "import fake_provider_cli" in source:  # POSIX shell-wrapper stand-ins.
                    self.assertFalse(suite.runs_on("win32"))
                # macOS bundle or counters, unless the suite has its own Windows branch.
                if ("Info.plist" in source or "proc_pid_rusage" in source) and "win32" not in source:
                    self.assertEqual(suite.platforms, ("darwin",))
        self.assertEqual({s.name for s in manifest.SUITES if s.platforms == ("darwin",)},
                         {"test_blender_angelo_startup",
                       "test_blender_keychain_live",
                          "test_blender_perf_ratchet", "test_blender_undo_unlinked_pointers",
                          "test_blender_godot_link_e2e", "test_blender_godot_link_busy", "test_blender_godot_link_gui",
                          "test_blender_engine_suggest_gui",
                          "test_blender_godot_physics_e2e", "test_blender_change_chip_details",
                          "test_blender_signin_reconnect"})
        self.assertEqual({s.name for s in manifest.SUITES if not s.runs_on("win32")} - {
            s.name for s in manifest.SUITES if s.platforms == ("darwin",)},
            {"test_blender_canvas_states", "test_blender_chat_cards", "test_blender_engine_fix_gui",
             "test_blender_engine_export_gui", "test_blender_fbx_e2e_gui",
             "test_blender_chat_start_states", "test_blender_chat_waiting",
             "test_blender_codex_turn_errors", "test_blender_approval_wait", "test_blender_approval_title",
             "test_blender_download_card",
             "test_blender_connect_hero", "test_blender_connect_surfaces", "test_blender_overlay_input_gui", "test_blender_director_navigation", "test_blender_everyday_turns", "test_blender_first_run",
             "test_blender_goal_gui", "test_blender_markup_director_gui", "test_blender_plan_gui",
             "test_blender_plan_card_states_gui", "test_blender_first_key_gui", "test_blender_chat_tab_reach_gui",
             "test_blender_plan_progress", "test_blender_prefs_and_quit", "test_blender_reply_stream",
             "test_blender_script_stream", "test_blender_select_through_director_gui", "test_blender_settings_import",
             "test_blender_agent_ux_director_gui", "test_blender_crash_continue_gui",   # 2.1.0: stand-in CLIs.
             "test_blender_context_folder_script_gui", "test_blender_context_folders_gui",
             "test_blender_decal_pictures_gui",
             "test_blender_steering", "test_blender_steering_codex",
             "test_blender_uv_checker_director_gui", "test_blender_engine_skeleton_gui", "test_blender_loops_menu",
             "test_blender_clip_export_director_gui",   # Stand-in provider CLIs (POSIX shell wrappers).
             "test_blender_rig_auto_markers_gui",   # Stand-in provider CLIs (POSIX shell wrappers).
             "test_blender_fab_profile_retirement",   # POSIX Fab registry (Windows keeps file IDs).
             "test_blender_rig_auto_markers_life_gui",   # The same stand-in provider CLIs.
             "test_blender_splat_export_director_gui",
             "test_blender_update_restart_settle", "test_blender_update_restart_save_as_gui",
             "test_blender_retopology_director_gui",
             "test_blender_team_chat", "test_blender_translation",
             "test_blender_team_states",   # 2.2.0: the stand-in CLIs (POSIX shell wrappers).
             "test_blender_covered_approve",   # 2.1.0: the stand-in claude CLI.
             "test_blender_chat_welcome_fit_gui",   # 2.2.0: the stand-in claude CLI (uiux CW-5).
             "test_blender_model_default_label_gui",   # 2.2.0 CM-1: the stand-in claude CLI.
             "test_blender_attachment_file_gui",   # 2.2.0: the stand-in claude CLI.
             "test_blender_chat_approval_gate",   # 2.2.0 Codex MUST 3: the stand-in claude CLI.
             "test_blender_turn_recovery",
             # 2.2.0, Linux ships: POSIX crash signals, the Linux keyring. (The CLI and MCP run on Windows too since
             # 2.2.0's named pipe: every platform.)
             "test_blender_crash_handler", "test_blender_secret_service_live"})

    def test_output_roots_resolve_through_the_short_temp_root(self):
        roots = {s.name: s.output_root for s in manifest.SUITES if s.output_root}
        self.assertEqual(roots, {"test_blender_external_cli": manifest.SHORT_TEMP_ROOT,
                                 "test_blender_external_mcp": manifest.SHORT_TEMP_ROOT,
                                 "test_blender_memory_project_resume": manifest.SHORT_TEMP_ROOT,
                                 "test_blender_crash_continue_gui": manifest.SHORT_TEMP_ROOT})
        for name in roots:
            self.assertEqual(runner.required_output_root(SUITES[name]), native_suite_paths.short_temp_root())
            source = (HERE / SUITES[name].script).read_text(encoding="utf-8")
            self.assertIn("native_suite_paths.fresh_fixture_root(args.out)", source)
        self.assertIsNone(runner.required_output_root(SUITES["test_blender_native"]))
        self.assertEqual(runner.default_output_root(), native_suite_paths.short_temp_root())

    def test_a_suite_that_starts_an_engine_editor_runs_alone(self):
        # The process table is the machine's, not a suite's: every Angelo beside it would detect the editor.
        for suite in manifest.SUITES:
            source = (HERE / suite.script).read_text(encoding="utf-8")
            if set(suite.options_env) & set(manifest.ENGINE_EDITOR_OPTIONS) or any(
                    option in source for option in manifest.ENGINE_EDITOR_OPTIONS):
                with self.subTest(suite=suite.name):
                    self.assertTrue(suite.serial, "starts an engine editor every Angelo on the machine detects")

    def test_self_launched_windows_never_take_focus(self):
        # Host drivers start their own GUI processes, so the runner cannot add the flag: they take it from
        # gui_launch.window_flags, which test_native_gui_launch_focus.py requires of every launcher.
        for name in ("test_blender_memory_project_resume.py", "test_blender_external_cli.py", "eval_live_agent.py",
                     "test_blender_legacy_migration.py"):
            with self.subTest(script=name):
                self.assertIn("gui_launch.window_flags(", (HERE / name).read_text(encoding="utf-8"))


class SelectionTests(unittest.TestCase):
    def select(self, **options):
        options.setdefault("platform", "darwin")  # Nearly every suite applies there; CI runs on Linux.
        selected, skipped = runner.select_suites(manifest.SUITES, **options)
        self.assertEqual(sorted(s.name for s in selected + [s for s, _ in skipped]), sorted(SUITES))
        return {s.name for s in selected}, dict((s.name, reason) for s, reason in skipped)

    def test_default_runs_background_only(self):
        selected, skipped = self.select()
        self.assertEqual(selected, {s.name for s in manifest.SUITES if s.kind == manifest.BACKGROUND})
        self.assertIn("--gui", skipped["test_blender_sculpt"])

    def test_opengl_suites_are_skipped_never_passed_where_the_machine_has_none(self):
        needing = {suite.name for suite in manifest.SUITES if suite.needs_opengl}
        self.assertTrue(needing)
        selected, skipped = runner.select_suites(manifest.SUITES, platform="win32", no_opengl=True)
        reasons = {suite.name: reason for suite, reason in skipped}
        self.assertFalse(needing & {suite.name for suite in selected})
        for name in needing:
            self.assertIn("needs a working OpenGL", reasons[name])
        selected, _ = runner.select_suites(manifest.SUITES, platform="win32")
        self.assertTrue(needing <= {suite.name for suite in selected})

    def test_gui_adds_window_suites_but_never_live(self):
        selected, _ = self.select(gui=True, includes=["*"])
        # On macOS (the default here) every suite but the ones that need a second GPU backend applies.
        self.assertEqual(selected, {s.name for s in manifest.SUITES if s.kind != manifest.LIVE and s.runs_on("darwin")})
        # The suites macOS cannot run: a second GPU backend, Windows Credential Manager and the Linux keyring (live
        # suites), the share notice and the Windows attachment receipt.
        self.assertEqual({s.name for s in manifest.SUITES if not s.runs_on("darwin")},
                         {"test_blender_gpu_startup_fallback", "test_blender_credential_manager_live",
                          "test_blender_secret_service_live", "test_blender_share_notice_director_gui",
                          WINDOWS_ATTACHMENT})

    def test_live_requires_allow_live_and_exact_include(self):
        live = "test_blender_cross_provider_live"
        for options in ({"includes": [live]}, {"allow_live": True}, {"allow_live": True, "includes": ["*"]},
                        {"allow_live": True, "includes": ["*live*"]}, {"allow_live": True, "gui": True}):
            with self.subTest(options=options):
                selected, skipped = self.select(**options)
                self.assertFalse(selected & {s.name for s in manifest.SUITES if s.kind == manifest.LIVE})
        for name in (live, live + ".py"):
            selected, _ = self.select(allow_live=True, includes=[name])
            self.assertEqual(selected, {live})

    def test_other_platforms_skip_suites_their_code_cannot_run(self):
        for platform in ("win32", "linux", "darwin"):
            with self.subTest(platform=platform):
                selected, skipped = self.select(gui=True, platform=platform)
                for suite in manifest.SUITES:
                    if not suite.runs_on(platform):
                        self.assertNotIn(suite.name, selected)
                        self.assertIn("not applicable on " + platform, skipped[suite.name])
                        self.assertIn(suite.platform_reason, skipped[suite.name])
                self.assertEqual(selected, {s.name for s in manifest.SUITES
                                            if s.kind != manifest.LIVE and s.runs_on(platform)})
        _, skipped = self.select(platform="win32")
        self.assertIn("runs on darwin", skipped["test_blender_perf_ratchet"])
        self.assertIn("not applicable", skipped["test_blender_keychain_live"])  # Before the LIVE gate.

    def test_windows_attachment_and_team_library_are_independently_selectable(self):
        ordinary = "test_blender_team_library"
        for platform in ("win32", "linux", "darwin"):
            self.assertEqual(self.select(gui=True, includes=[ordinary], platform=platform)[0], {ordinary})
            selected, skipped = self.select(gui=True, includes=[WINDOWS_ATTACHMENT], platform=platform)
            if platform == "win32":
                self.assertEqual(selected, {WINDOWS_ATTACHMENT})
            else:
                self.assertFalse(selected)
                self.assertIn("runs on win32", skipped[WINDOWS_ATTACHMENT])

    def test_include_and_exclude_globs(self):
        selected, skipped = self.select(gui=True, includes=["*sculpt*"], excludes=["*fixes"])
        self.assertTrue(selected and all("sculpt" in n and not n.endswith("fixes") for n in selected))
        self.assertEqual(skipped["test_blender_sculpt_safety_fixes"], "excluded")
        self.assertEqual(skipped["test_blender_native"], "not included")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-runner-test-")
        self.addCleanup(self.temp.cleanup)
        self.run_dir = Path(self.temp.name).resolve()
        self.binary = self.run_dir / "Angelo"
        self.base = dict(SECRETS, HOME=REAL_HOME, PATH="/usr/bin:/bin", TMPDIR="/real/tmp",
                         ANGELO_DISABLE_DEFAULT_CHAT="0", LANG="en_US.UTF-8",
                         SENSEI_CONNECTIONS_DIR="/real/accounts", SENSEI_DISABLE_DEFAULT_CHAT="1",
                         TOONLAB_STATE_DIR="/real/state", TOONLAB_QA_DIR="/real/qa", **WINDOWS_ENV)

    def plan(self, name, **options):
        return runner.plan_suite(SUITES[name], self.run_dir, self.binary, self.base, **options)

    def test_current_billed_owner_reaches_only_the_host_driver(self):
        guard = runner.load_guard
        lock = self.run_dir / "billed.lock"
        lock.mkdir()
        (lock / "owner").write_text("slot-12345-1\n")
        self.base.update({guard.LOCK_ENV: str(lock), guard.TOKEN_ENV: "slot-12345-1"})
        driver = "test_blender_redo_packed_linked_tracking"
        active = self.plan(driver)["env"]
        self.assertEqual(active[guard.TOKEN_ENV], "slot-12345-1")
        self.assertEqual(active[guard.LOCK_ENV], str(lock))
        self.assertNotIn(guard.TOKEN_ENV, self.plan("test_blender_native")["env"])
        (lock / "owner").write_text("different-slot-12346-1\n")
        suite = SUITES[driver]
        other = self.run_dir / "unrelated-slot"
        stale = runner.build_environment(suite, other, self.binary, self.base, other / "suite.log")
        self.assertNotIn(guard.TOKEN_ENV, stale)
        self.assertNotIn(guard.LOCK_ENV, stale)

    def test_windows_attachment_evidence_uses_the_planned_receipt_and_fault_opt_in(self):
        spec = SUITES[WINDOWS_ATTACHMENT].report
        option, fault_checks = spec.opt_in_checks
        self.base.update({option: "1", "ANGELO_QA_TEAM_ATTACHMENT": "1"})
        ordinary = self.plan("test_blender_team_library", platform="win32")
        windows = self.plan(WINDOWS_ATTACHMENT, platform="win32")
        for plan in (ordinary, windows):
            self.assertNotIn("ANGELO_QA_TEAM_ATTACHMENT", plan["env"])
        self.assertNotIn(option, ordinary["env"])
        self.assertEqual(windows["env"][option], "1")

        started = time.time()
        observed = dict.fromkeys(spec.required_checks, True)
        faults = {"mode": "0", "status": "not_requested", "hooks": dict.fromkeys(spec.one_file_fault_hooks, False)}
        receipt = dict(spec.expected_fields, success=True, phase="complete", checks=observed,
                       one_file_fault_injection=faults)
        ordinary["report"].write_text(json.dumps(receipt), encoding="utf-8")
        self.assertIn("report missing:", " ".join(runner.evidence(windows, started)))

        windows["report"].write_text(json.dumps(receipt), encoding="utf-8")
        self.assertIn(fault_checks[0], " ".join(runner.evidence(windows, started)))
        regular = dict(windows, env={**windows["env"], option: "0"})
        self.assertEqual(runner.evidence(regular, started), [])

        observed.update(dict.fromkeys(fault_checks, True))
        faults.update(mode="1", status="executed", hooks=dict.fromkeys(spec.one_file_fault_hooks, True))
        windows["report"].write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(runner.evidence(windows, started), [])
        self.assertIn("one_file_fault_injection.mode", " ".join(runner.evidence(regular, started)))
        for case in ("rollback_delivery", "rollback_before_main", "rollback_after_main", "rollback_throw"):
            name = "team_rollback_cancels_preview_before_handoff_" + case
            with self.subTest(check=name):
                del observed[name]
                windows["report"].write_text(json.dumps(receipt), encoding="utf-8")
                self.assertIn("missing required checks (1): " + name, runner.evidence(windows, started))
                for value in (False, 1):
                    observed[name] = value
                    windows["report"].write_text(json.dumps(receipt), encoding="utf-8")
                    self.assertIn("failed checks: " + name, runner.evidence(windows, started))
                observed[name] = True
        windows["report"].write_text(json.dumps(receipt), encoding="utf-8")
        os.utime(windows["report"], (started - 60, started - 60))
        self.assertIn("report is older", " ".join(runner.evidence(windows, started)))

    def test_fixture_waits_get_the_runner_timeout_scale(self):
        scale_env = runner.qa_waits.SCALE_ENV
        self.base[scale_env] = "9"  # Only the runner's own --timeout-scale reaches a suite.
        self.assertEqual("1.0", self.plan("test_blender_sculpt_checkpoint_bundle")["env"][scale_env])
        plan = self.plan("test_blender_sculpt_checkpoint_external", timeout_scale=2.5)
        self.assertEqual(2.5, runner.qa_waits.timeout_scale(plan["env"]))
        self.assertEqual(SUITES["test_blender_sculpt_checkpoint_external"].timeout * 2.5, plan["timeout"])

    def test_a_slower_machine_gets_a_longer_kill_timeout(self):
        """The kill timeout is calibrated on the reference Mac like every absolute limit (qa_waits.machine_limit):
        a machine measured 3x slower gets 3x, and a faster one never less (script_renames timed out at 1x on
        Devin's VM and passed at 3x)."""
        for name, options, factor in (("test_blender_script_renames", {"machine_factor": 3.0}, 3.0),
                                      ("test_blender_script_booleans", {"machine_factor": 3.0, "timeout_scale": 2.0}, 6.0),
                                      ("test_blender_native", {"machine_factor": 0.5}, 1.0)):
            with self.subTest(suite=name, **options):   # One plan per suite: each has its own folder in the run.
                base = SUITES[name].timeout + SUITES[name].kernel_load_cap
                self.assertEqual(base * factor, self.plan(name, **options)["timeout"])

    def test_supervisor_owner_marker_reaches_native_and_worker_without_widening_credentials(self):
        from angelo_agent.worker_process import worker_environment
        suite = "test_blender_concurrent_edit"
        directory = self.run_dir / "owner-environment"
        def environment():
            return runner.build_environment(SUITES[suite], directory, self.binary, self.base, directory / "suite.log")
        baseline = environment()
        for marker in ("a" * 32, "", "a" * 31, "a" * 33, "A" * 32, "g" * 32, "a" * 31 + "\n", 12):
            with self.subTest(marker=marker):
                self.base["ANGELO_QA_PROCESS_OWNER"] = marker
                self.base["ANTHROPIC_API_KEY"] = "not-a-real-key"
                self.base["CODEX_HOME"] = "must-not-pass"
                env = environment()
                child = worker_environment(env, self.run_dir / "worker-private")
                if marker == "a" * 32:
                    self.assertEqual(env["ANGELO_QA_PROCESS_OWNER"], marker)
                    self.assertEqual(child["ANGELO_QA_PROCESS_OWNER"], marker)
                else:
                    self.assertNotIn("ANGELO_QA_PROCESS_OWNER", env)
                    self.assertNotIn("ANGELO_QA_PROCESS_OWNER", child)
                    self.assertEqual(env, baseline)
                self.assertNotIn("ANTHROPIC_API_KEY", env)
                self.assertNotIn("ANTHROPIC_API_KEY", child)
                self.assertEqual(env["CODEX_HOME"], str(Path(env["HOME"]) / ".codex"))   # Never the caller's.
                self.assertEqual(env["ANGELO_AGENT_RUNTIME"], "off")
        self.base["ANGELO_QA_PROCESS_OWNER"] = "a" * 32
        self.assertEqual(self.plan(suite)["env"]["ANGELO_QA_PROCESS_OWNER"], "a" * 32)

    def test_only_a_suites_own_options_come_from_the_caller(self):
        with_options = [suite for suite in manifest.SUITES if suite.options_env]
        expected = {
            "test_blender_ptcache_ownerless": ("ANGELO_PTCACHE_CASE",),
            "test_blender_concurrent_edit": ("ANGELO_CONCURRENT_EDIT_MODE",),
            "test_blender_complete_checks": ("ANGELO_COMPLETE_PHASE", "ANGELO_QA_CONCURRENT_NATIVE_JOBS",
                                             "ANGELO_CAPTURE_LARGE_RESULT", "ANGELO_COMPLETE_TRIALS",
                                             "ANGELO_COMPLETE_JOURNAL"),
            "test_blender_translation": ("ANGELO_L10N_LOCALES", "ANGELO_L10N_PSEUDO"),
            "test_blender_sculpt_checkpoint_bundle": ("ANGELO_SCULPT_CHECKPOINT_VARIANT",),
            "test_blender_settings_import": ("ANGELO_QA_STOCK_BLENDER",),
            "test_blender_script_stream": ("ANGELO_SCRIPT_STREAM_TIMING",),
            "test_blender_job_desktop": ("ANGELO_WINDOWS_JOB_DESKTOP",),
            "test_blender_chat_usage": ("ANGELO_QA_USAGE_SKIP",),
            "test_blender_media_drop": ("ANGELO_QA_NO_OPENGL",),
            "test_blender_external_mcp": ("ANGELO_QA_EXTERNAL_LOOKS",),   # The card's looks (external_mcp_looks).
            "test_blender_studio_assets": ("ANGELO_QA_NO_OPENGL",),
            "test_blender_studio_workflows": ("ANGELO_QA_CHARACTER", "ANGELO_QA_SHEET", "ANGELO_QA_PARTS",
                                              "ANGELO_QA_GROUNDING"),
            "test_blender_route_parity": ("ANGELO_ROUTE_PARITY_RECORD",),
            "test_blender_rig_auto_motion": ("ANGELO_QA_HAND_PREVIEW",),
            "test_blender_rig_auto_body_motion": ("ANGELO_QA_BODY_PREVIEW",),
            "test_blender_rig_auto_toes": ("ANGELO_QA_TOE_PREVIEW",),
            "test_blender_essentials": ("ANGELO_QA_ESSENTIALS_ONLINE",),
            "test_blender_fab_formats": ("ANGELO_QA_FAB_SAMPLES",),
            "test_blender_godot_link_e2e": ("ANGELO_QA_GODOT",),
            "test_blender_view_warm": ("ANGELO_QA_GPU_RENDERER",),   # Its hardware_gpu input (native_suite_inputs).
            "test_blender_compile_ahead_window": ("ANGELO_QA_WINDOW_CAPTURE",),   # Its window_capture input.
            "test_blender_godot_link_busy": ("ANGELO_QA_GODOT",),
            "test_blender_render_region_perf": ("ANGELO_RR_BENCH_VARIANT", "ANGELO_RR_BENCH_REPS"),
            "test_blender_godot_link_gui": ("ANGELO_QA_GODOT",),
            "test_blender_engine_suggest_gui": ("ANGELO_QA_GODOT",),
            "test_blender_godot_physics_e2e": ("ANGELO_QA_GODOT", "ANGELO_QA_PHYSICS_ASSETS"),
            "test_blender_chat_waiting": ("ANGELO_QA_WAIT_EXTRA_SHARE",),   # Its loop-rate check's positive control.
            "test_blender_attachment_file_gui": ("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE",),
            WINDOWS_ATTACHMENT: ("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE",),
            "test_blender_render_kernels": ("ANGELO_RENDER_KERNELS_FORCE_RECOMPILE",),   # Its reuse check's fail-first.
            "test_blender_undo_unrecorded_change": ("ANGELO_UNDO_CASES", "ANGELO_UNDO_HEAVY_OBJECTS"),   # Per case.
            "test_blender_gemini_subscription_live": ("ANGELO_POLICY_FILE",),   # Its policy phase's managed key.
            "test_blender_look_card_scenes": ("ANGELO_QA_NEGATIVE",),   # keystroke_undo: its Undo check's control.
            "test_blender_runtime_fingerprints": ("ANGELO_QA_ADDRESS_BASELINE",),
            "test_blender_anim_layers_heldout": ("ANGELO_QA_ANIMATION_FILES",),   # Its animation_files input.
            "test_blender_game_rig_legacy_source": ("ANGELO_QA_ANIMATION_FILES",),   # Its legacy_action_file input.
            "test_blender_settings_owners": ("ANGELO_SETTINGS_OWNERS_CASE",),
            "test_blender_settings_workspace_undo_gui": ("ANGELO_WORKSPACE_UNDO_CASE",),
        }
        self.assertEqual(expected, {suite.name: suite.options_env for suite in with_options})
        supplied = dict(ANGELO_SCULPT_CHECKPOINT_VARIANT="dyntopo", ANGELO_L10N_LOCALES="en_US",
                        ANGELO_COMPLETE_PHASE="capture", ANGELO_PTCACHE_CASE="external",
                        ANGELO_QA_ADDRESS_BASELINE="1", ANGELO_SETTINGS_OWNERS_CASE="save_as_undo",
                        ANGELO_WORKSPACE_UNDO_CASE="duplicate_skin",
                        ANGELO_QA_HAND_PREVIEW="all", ANGELO_QA_BODY_PREVIEW="1", ANGELO_QA_TOE_PREVIEW="render",
                        ANGELO_UNDECLARED_OPTION="must not reach a child")
        values = {**self.base, **supplied}
        for suite in (*with_options, SUITES["test_blender_struct_lifetime"]):
            env = runner.plan_suite(suite, self.run_dir, self.binary, values)["env"]
            self.assertEqual({key: env[key] for key in supplied if key in env},
                             {key: supplied[key] for key in expected.get(suite.name, ()) if key in supplied}, suite.name)

    def test_a_deep_macos_run_moves_only_the_socket_folder_out_of_the_suites(self):
        """Break-it delta review N4: the check below meets the short socket folder only where this host's temp folder
        is deep (macOS); a darwin plan under a deep run directory meets it on every host."""
        deep = Path(self.run_dir, *(["d" * 40] * 4))
        suite = next(suite for suite in manifest.SUITES if suite.kind != manifest.LIVE)
        plan = runner.plan_suite(suite, deep, self.binary, self.base, platform="darwin")
        self.assertIsNotNone(plan["runtime"])
        outside = {key: value for key, value in plan["env"].items() if key != "PYTHONPYCACHEPREFIX"
                   and os.path.isabs(value) and not Path(value).is_relative_to(plan["directory"])
                   and not Path(value).is_relative_to(plan["profile"]) and key not in runner.INHERITED_ENV
                   and key not in NOT_FOLDERS}
        self.assertEqual(outside, {"ANGELO_CLI_RUNTIME_DIR": str(plan["runtime"])}, "one key leaves the folder")
        self.assertTrue(Path(plan["runtime"]).is_relative_to(native_suite_paths.short_temp_root()))

    def test_every_suite_environment_is_isolated(self):
        allowed = set(runner.INHERITED_ENV)
        for suite in manifest.SUITES:
            if suite.kind == manifest.LIVE:
                continue
            with self.subTest(suite=suite.name):
                plan = self.plan(suite.name)
                env, directory = plan["env"], plan["directory"]
                if os.name != "nt":
                    self.assertEqual(Path(env["ANGELO_CONNECTIONS_DIR"]).stat().st_mode & 0o777, 0o700)
                for key, value in SECRETS.items():
                    self.assertNotEqual(env.get(key), value, key)
                # One bytecode folder for the run's suites, beside the run directory: compiled sources only.
                self.assertEqual(env.pop("PYTHONPYCACHEPREFIX"), str(self.run_dir.parent / runner.PYCACHE_FOLDER))
                # A deep run directory moves the CLI socket to a short folder of the suite's own, named for its
                # directory and removed after it (native_suite_paths.suite_cli_runtime): outside the directory by
                # design. Whether it is set depends on how deep this host's temp folder is, so both shapes hold.
                runtime = env.pop("ANGELO_CLI_RUNTIME_DIR", None)
                self.assertEqual(runtime, str(plan["runtime"]) if plan["runtime"] else None)
                if runtime:
                    self.assertEqual(Path(runtime), native_suite_paths.cli_runtime_directory(
                        Path(env["TMPDIR"]) / ("angelo-%d" % os.geteuid()), directory))
                    self.assertTrue(Path(runtime).is_relative_to(native_suite_paths.short_temp_root()), runtime)
                for key, value in env.items():
                    if key not in allowed and key not in NOT_FOLDERS:
                        self.assertTrue(Path(value).is_relative_to(directory)   # Or its profile (HOME, TMP).
                                        or Path(value).is_relative_to(plan["profile"]), (key, value))
                    self.assertNotIn(REAL_HOME, value)
                for key in ("HOME", "TMPDIR", "BLENDER_USER_RESOURCES", "BLENDER_USER_CONFIG", "ANGELO_STATE_DIR",
                            "ANGELO_CONNECTIONS_DIR", "ANGELO_LIBRARY_DIR", "ANGELO_QA_DIR"):
                    self.assertTrue(Path(env[key]).is_dir(), key)
                self.assertEqual(env["CFFIXED_USER_HOME"], env["HOME"])  # Cocoa's home too (crash prompts).
                # Both runtimes' profiles in the private home, marked so the suite's own entry keeps it.
                self.assertEqual((env["CODEX_HOME"], env["CLAUDE_CONFIG_DIR"]),
                                 (str(Path(env["HOME"]) / ".codex"), str(Path(env["HOME"]) / ".claude")))
                self.assertEqual(env[runner.isolation.MARKER], env["HOME"])
                with mock.patch.object(runner.isolation, "homes", return_value={Path(REAL_HOME)}):
                    self.assertTrue(runner.isolation.satisfied(env), "suite_isolation relaunches no runner suite")
                self.assertEqual(env["ANGELO_QA_LOG"], str(plan["log"]))
                self.assertEqual(env.get("ANGELO_DISABLE_DEFAULT_CHAT"), None if suite.default_chat else "1")
                self.assertEqual(env.get("ANGELO_DISABLE_KEYCHAIN"), "1")
                self.assertEqual(env.get("ANGELO_DISABLE_INTRO"), None if suite.first_launch else "1")
                self.assertEqual(env.get("ANGELO_DISABLE_HERO"), "1")
                self.assertEqual(env.get("ANGELO_AGENT_RUNTIME"), "off", "Stand-in CLIs, never a bundled runtime")
                self.assertEqual(env.get("ANGELO_JOURNAL_VERIFY"), "1", "every save reads its journal back")
                self.assertEqual(env.get("ANGELO_JOURNAL_TOUCHES"), "1", "a row changed untouched fails the save")
                self.assertEqual(env.get("ANGELO_STRICT_CHANGE_REPORTS"), "1", "a drifting change report fails")
                # A caller's deprecated spelling must not leak a real profile or setting in.
                self.assertEqual([key for key in env if key.startswith(product_env.LEGACY_PREFIXES)], [])
                if not suite.output_root:
                    self.assertEqual(plan["preconditions"], [])

    def test_windows_profile_is_private_and_system_variables_are_kept(self):
        env, home = self.plan("test_blender_native")["env"], None
        home = Path(env["HOME"])
        self.assertEqual(env["USERPROFILE"], str(home))
        for key in ("APPDATA", "LOCALAPPDATA"):
            self.assertTrue(Path(env[key]).is_dir() and Path(env[key]).is_relative_to(home), key)
        for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES(X86)", "PROGRAMDATA",
                    "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "USERNAME"):
            self.assertEqual(env[key], WINDOWS_ENV[key], key)
        for key in ("HOMEDRIVE", "HOMEPATH"):
            self.assertNotIn(key, env)
        self.assertEqual((env["TMP"], env["TEMP"]), (env["TMPDIR"], env["TMPDIR"]))

    def test_state_in_qa_nests_state_accounts_and_user_resources(self):
        plan = self.plan("test_blender_eval_live_agent_dryrun")
        for key in ("ANGELO_STATE_DIR", "ANGELO_CONNECTIONS_DIR", "ANGELO_LIBRARY_DIR", "BLENDER_USER_CONFIG",
                    "BLENDER_USER_RESOURCES"):
            self.assertTrue(Path(plan["env"][key]).is_relative_to(plan["qa"]), key)
        self.assertFalse(Path(plan["env"]["HOME"]).is_relative_to(plan["qa"]))
        plan = self.plan("test_blender_native")
        self.assertFalse(Path(plan["env"]["ANGELO_STATE_DIR"]).is_relative_to(plan["qa"]))

    def test_report_path_overrides_point_into_the_qa_directory(self):
        plan = self.plan("test_blender_ordered_recovery")
        self.assertEqual(plan["env"]["ANGELO_ORDERED_RECOVERY_REPORT"], str(plan["qa"] / "ordered-recovery.json"))
        self.assertEqual(plan["env"]["ANGELO_RUNTIME_QA_DIR"], str(plan["qa"]))

    def eval_account(self):
        """The caller's evaluation-account Codex profile (a fixture sign-in with the evaluation account's made-up claims), opted in."""
        profile = Path(self.temp.name) / "bench" / "eval-account" / "codex-profile" / "477256f3-ae52-456f-bbd3-429db527d2ef"
        account_fixtures.codex_sign_in(profile)
        # The opt-in names the expected ChatGPT account (the fixture's), as connection_opt_in writes it.
        self.base["ANGELO_TEST_REAL_PROVIDERS"] = ("eval-profile:" + str(profile) + runner.isolation.ACCOUNT_FIELD
                                                   + account_fixtures.CODEX_EXPECTED)
        return profile

    def test_live_suites_use_caller_profile_and_opt_in_only(self):
        self.base.update(ANGELO_QA_LIVE_BOTH="1", ANGELO_QA_CLAUDE_STATE_DIR="/real/claude",
                         ANGELO_QA_CLAUDE_CONNECTION_ID="00000000-0000-0000-0000-000000000001",
                         ANGELO_DISABLE_KEYCHAIN="0", SENSEI_DISABLE_KEYCHAIN="0", TOONLAB_DISABLE_KEYCHAIN="0")
        profile = self.eval_account()
        plan = self.plan("test_blender_cross_provider_live")
        self.assertEqual(plan["env"]["HOME"], REAL_HOME)
        # Its Codex sign-in is the evaluation-account profile only; Claude's default profile is an empty private folder.
        self.assertEqual(plan["env"]["CODEX_HOME"], str(profile))
        self.assertTrue(Path(plan["env"]["CLAUDE_CONFIG_DIR"]).is_relative_to(plan["profile"]))
        self.assertEqual(plan["env"]["ANGELO_TEST_REAL_PROVIDERS"], self.base["ANGELO_TEST_REAL_PROVIDERS"])
        self.assertNotIn("CFFIXED_USER_HOME", plan["env"])
        for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH"):
            self.assertEqual(plan["env"][key], WINDOWS_ENV[key], key)  # Windows CLI logins live there.
        # The caller's real HOME is used, but its login Keychain never is.
        self.assertEqual(plan["env"]["ANGELO_DISABLE_KEYCHAIN"], "1")
        self.assertNotIn("SENSEI_DISABLE_KEYCHAIN", plan["env"])
        self.assertNotIn("TOONLAB_DISABLE_KEYCHAIN", plan["env"])
        self.assertEqual(plan["env"]["ANGELO_QA_LIVE_BOTH"], "1")
        self.assertNotIn("OPENAI_API_KEY", plan["env"])
        self.assertNotIn("ANGELO_QA_LIVE_CODEX", plan["env"])
        self.assertNotIn("ANGELO_JOURNAL_VERIFY", plan["env"], "a LIVE suite saves as the product does")
        self.assertNotIn("ANGELO_JOURNAL_TOUCHES", plan["env"], "a LIVE suite saves as the product does")
        self.assertNotIn("ANGELO_STRICT_CHANGE_REPORTS", plan["env"], "a LIVE suite reads reports as shipped")
        self.assertTrue(Path(plan["env"]["ANGELO_CONNECTIONS_DIR"]).is_relative_to(plan["directory"]))
        self.assertEqual(plan["preconditions"], [])
        self.assertEqual(self.plan("test_blender_shared_sessions")["preconditions"], [])
        del self.base["ANGELO_QA_LIVE_CODEX"]
        self.run_dir = self.run_dir / "second"
        self.assertIn("ANGELO_QA_LIVE_CODEX", self.plan("test_blender_shared_sessions")["preconditions"][0])

    def test_a_billing_live_suite_needs_the_eval_account_opt_in_never_the_callers_own_login(self):
        self.base["ANGELO_QA_LIVE_CODEX"] = "1"
        plan = self.plan("test_blender_shared_sessions")
        self.assertIn("ANGELO_TEST_REAL_PROVIDERS", " ".join(plan["preconditions"]))
        self.assertNotEqual(plan["env"]["HOME"], REAL_HOME, "no opt-in: the private home")
        self.assertEqual(plan["env"]["ANGELO_AGENT_RUNTIME"], "off")
        person = Path(self.temp.name) / "person"
        (person / ".codex").mkdir(parents=True)
        (person / ".codex" / "auth.json").write_text("{}")
        self.base.update(HOME=str(person), ANGELO_TEST_REAL_PROVIDERS="eval-profile:" + str(person / ".codex"))
        for name in ("test_blender_shared_sessions", "test_blender_cross_provider_live", "test_blender_chat_usage_live"):
            with self.subTest(name=name):
                self.run_dir = self.run_dir / ("refused-" + name)
                plan = self.plan(name)
                self.assertTrue(any("never the person's own" in reason for reason in plan["preconditions"]),
                                plan["preconditions"])
                self.assertNotIn("ANGELO_TEST_REAL_PROVIDERS", plan["env"])
                self.assertFalse(Path(plan["env"]["CODEX_HOME"]).is_relative_to(person))
        self.base["SENSEI_TEST_REAL_PROVIDERS"] = self.base.pop("ANGELO_TEST_REAL_PROVIDERS")
        self.run_dir = self.run_dir / "deprecated"
        self.assertIn("ANGELO_TEST_REAL_PROVIDERS", " ".join(self.plan("test_blender_shared_sessions")["preconditions"]),
                      "only the exact name opts in")

    def test_live_suites_without_a_home_opt_in_are_isolated_and_the_keychain_suite_keeps_only_its_home(self):
        self.base["ANGELO_QA_LIVE_KEYCHAIN"] = "1"
        tls = self.plan("test_blender_api_tls")["env"]
        self.assertNotEqual(tls["HOME"], REAL_HOME)
        self.assertEqual(tls["ANGELO_AGENT_RUNTIME"], "off")
        self.run_dir = self.run_dir / "keychain"
        keychain = self.plan("test_blender_keychain_live")
        env = keychain["env"]
        self.assertEqual(env["HOME"], REAL_HOME)
        self.assertTrue(Path(env["CODEX_HOME"]).is_relative_to(keychain["profile"]))
        self.assertTrue(Path(env["CLAUDE_CONFIG_DIR"]).is_relative_to(keychain["profile"]))
        self.assertEqual((env["ANGELO_AGENT_RUNTIME"], env["ANGELO_DISABLE_KEYCHAIN"]), ("off", "1"))
        with mock.patch.object(runner.isolation, "homes", return_value={Path(REAL_HOME)}):
            self.assertTrue(runner.isolation.satisfied(env))

    def test_live_suites_run_the_bundled_agent_runtime_or_the_callers(self):
        self.base.update(ANGELO_QA_LIVE_BOTH="1", ANGELO_QA_CLAUDE_STATE_DIR="/real/claude",
                         ANGELO_QA_CLAUDE_CONNECTION_ID="00000000-0000-0000-0000-000000000001")
        self.eval_account()
        self.assertNotIn("ANGELO_AGENT_RUNTIME", self.plan("test_blender_cross_provider_live")["env"])
        self.base["SENSEI_AGENT_RUNTIME"] = "/opt/sensei/codex"  # Never a spelling of this newer variable.
        self.run_dir = self.run_dir / "legacy"
        self.assertNotIn("ANGELO_AGENT_RUNTIME", self.plan("test_blender_cross_provider_live")["env"])
        self.base["ANGELO_AGENT_RUNTIME"] = "/opt/agent-runtime/codex"
        self.run_dir = self.run_dir / "caller"
        env = self.plan("test_blender_cross_provider_live")["env"]
        self.assertEqual(env["ANGELO_AGENT_RUNTIME"], "/opt/agent-runtime/codex")
        self.assertNotIn("SENSEI_AGENT_RUNTIME", env)
        self.assertEqual(self.plan("test_blender_native")["env"]["ANGELO_AGENT_RUNTIME"], "off")

    def test_live_opt_in_accepts_a_deprecated_spelling_under_its_angelo_name(self):
        self.base.update(TOONLAB_QA_LIVE_BOTH="1", TOONLAB_QA_CLAUDE_STATE_DIR="/real/claude",
                         ANGELO_QA_CLAUDE_CONNECTION_ID="00000000-0000-0000-0000-000000000001")
        self.eval_account()
        plan = self.plan("test_blender_cross_provider_live")
        self.assertEqual(plan["preconditions"], [])
        self.assertEqual(plan["env"]["ANGELO_QA_LIVE_BOTH"], "1")
        self.assertEqual(plan["env"]["ANGELO_QA_CLAUDE_STATE_DIR"], "/real/claude")
        self.assertNotIn("TOONLAB_QA_LIVE_BOTH", plan["env"])

    def test_background_command(self):
        # A plain background suite: no harness (native_suite_harness), event simulation, extra or host arguments or
        # variants, whichever the manifest lists first.
        suite = next(s for s in SUITES.values() if s.kind == manifest.BACKGROUND and not s.harness
                     and not s.event_simulate and not s.extra_args and not s.host_args and not s.variants)
        command = self.plan(suite.name)["command"]
        self.assertEqual(command[:6], [str(self.binary), "--factory-startup", "--disable-autoexec",
                                       "--python-exit-code", "1", "--background"])
        self.assertNotIn("--no-window-focus", command)
        self.assertEqual(command[-2:], ["--python", str(HERE / suite.script)])
        self.assertNotIn("--enable-event-simulate", command)

    def test_gui_commands(self):
        command = self.plan("test_blender_studio")["command"]
        self.assertNotIn("--background", command)
        self.assertIn("--enable-event-simulate", command)
        self.assertIn("--no-window-focus", command)
        command = self.plan("test_blender_sculpt_undo_accounting")["command"]
        self.assertEqual(command[-6:], ["--log", "undo,undo.sculpt", "--log-level", "debug", "--python",
                                        str(HERE / "test_blender_sculpt_undo_accounting.py")])

    def test_a_variant_adds_its_own_blender_arguments(self):
        for name, size in (("test_blender_plus_menu_fold@w1440", "1440x875"), ("test_blender_plus_menu_fold@w1280",
                                                                               "1280x775")):
            run = next(r for r in manifest.expand([SUITES["test_blender_plus_menu_fold"]]) if r.name == name)
            plan = runner.plan_suite(run, self.run_dir, self.binary, self.base)
            w, h = size.split("x")
            command = plan["command"]
            self.assertEqual(command[-7:-1], ["--window-geometry", "0", "0", w, h, "--python"])
            self.assertIn("--no-window-focus", command)   # With the shared flags, as every window launch.
            self.assertEqual(plan["env"]["ANGELO_PLUS_MENU_WINDOW"], size)

    def test_every_window_suite_is_isolated_from_outside_input_unless_it_needs_real_input(self):
        # Outside input once started playback and lost a live-eval dry run (event simulation drops the
        # machine's real keyboard and mouse events).
        for name, suite in SUITES.items():
            if suite.host_launcher or not suite.needs_window:
                continue
            with self.subTest(suite=name):
                self.assertIn("--enable-event-simulate", self.plan(name)["command"])
        self.assertIn("--enable-event-simulate", self.plan("test_blender_native_programs", gui=True)["command"])
        real = dataclasses.replace(SUITES["test_blender_sculpt_undo_accounting"], real_input=True)
        command = runner.build_command(real, self.binary, True, self.run_dir / "qa")
        self.assertNotIn("--enable-event-simulate", command)
        self.assertIn("--no-window-focus", command)

    def test_gui_superset_runs_in_a_window_only_with_gui(self):
        self.assertIn("--background", self.plan("test_blender_native_programs")["command"])
        self.run_dir = self.run_dir / "gui"
        plan = self.plan("test_blender_native_programs", gui=True)
        self.assertTrue(plan["window"])
        self.assertNotIn("--background", plan["command"])

    def test_host_driver_command_and_output_root(self):
        suite = SUITES["test_blender_memory_project_resume"]
        plan = runner.plan_suite(dataclasses.replace(suite, output_root=str(self.run_dir)), self.run_dir,
                                 self.binary, self.base)
        self.assertEqual(plan["command"], [sys.executable, str(HERE / suite.script),
                                           "--binary", str(self.binary), "--out", str(plan["qa"] / "fixture")])
        self.assertEqual(plan["report"], plan["qa"] / "fixture/memory-project-resume.json")
        self.assertEqual(plan["preconditions"], [])
        elsewhere = str(self.run_dir / "elsewhere")
        plan = runner.plan_suite(dataclasses.replace(suite, output_root=elsewhere), self.run_dir / "second",
                                 self.binary, self.base)
        self.assertEqual(plan["preconditions"], ["needs --output under " + elsewhere])
        # The manifest's own value resolves to this platform's short temp root at run time.
        with mock.patch.object(native_suite_paths, "short_temp_root", return_value=self.run_dir):
            plan = runner.plan_suite(suite, self.run_dir / "third", self.binary, self.base)
        self.assertEqual(plan["preconditions"], [])
        with mock.patch.object(native_suite_paths, "short_temp_root", return_value=Path(elsewhere)):
            plan = runner.plan_suite(suite, self.run_dir / "fourth", self.binary, self.base)
        self.assertEqual(plan["preconditions"], ["needs --output under " + elsewhere])


class TempRootTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-paths-test-")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def test_short_temp_root_is_private_tmp_on_macos_tmp_on_linux_and_the_temp_folder_on_windows(self):
        temp = Path(tempfile.gettempdir()).resolve()
        self.assertEqual(native_suite_paths.short_temp_root("win32"), temp)
        # Linux: /tmp whatever TMPDIR says (the runner gives each suite a deep one; a socket path must stay short).
        deep = self.folder / ("deep" * 20)
        deep.mkdir()
        with mock.patch.object(native_suite_paths, "POSIX_SHORT_ROOT", self.folder), \
                mock.patch.dict(os.environ, {"TMPDIR": str(deep)}), mock.patch.object(tempfile, "tempdir", None):
            self.assertEqual(native_suite_paths.short_temp_root("linux"), self.folder)
        with mock.patch.object(native_suite_paths, "POSIX_SHORT_ROOT", self.folder / "missing"):
            self.assertEqual(native_suite_paths.short_temp_root("linux"), temp)
        with mock.patch.object(native_suite_paths, "MACOS_SHORT_ROOT", self.folder):
            self.assertEqual(native_suite_paths.short_temp_root("darwin"), self.folder)
        with mock.patch.object(native_suite_paths, "MACOS_SHORT_ROOT", self.folder / "missing"):
            self.assertEqual(native_suite_paths.short_temp_root("darwin"), temp)

    def test_fixture_roots_must_be_new_and_disposable(self):
        root = self.folder / "fixture"
        with mock.patch.object(native_suite_paths, "short_temp_root", return_value=self.folder):
            self.assertEqual(native_suite_paths.fresh_fixture_root(str(root), environ={}), root)
            for refused in (self.folder, self.folder.parent / "elsewhere-fixture"):
                with self.subTest(refused=refused), self.assertRaisesRegex(ValueError, "fresh disposable"):
                    native_suite_paths.fresh_fixture_root(str(refused), environ={})
        # Outside macOS the runner's private TMPDIR is not above its QA folder: ANGELO_QA_DIR is accepted.
        qa = self.folder / "run/suite/qa"
        qa.mkdir(parents=True)
        tmp = self.folder / "run/suite/tmp"
        with mock.patch.object(native_suite_paths, "short_temp_root", return_value=tmp):
            self.assertEqual(native_suite_paths.fresh_fixture_root(str(qa / "fixture"), {"ANGELO_QA_DIR": str(qa)}),
                             qa / "fixture")
            with self.assertRaises(ValueError):
                native_suite_paths.fresh_fixture_root(str(qa / "fixture"), {})
        # macOS keeps exactly /private/tmp: the runner's QA folder is always inside it.
        with mock.patch.object(native_suite_paths, "MACOS_SHORT_ROOT", tmp), \
                mock.patch.object(native_suite_paths, "short_temp_root", return_value=tmp), \
                self.assertRaises(ValueError):
            native_suite_paths.fresh_fixture_root(str(qa / "fixture"), {"ANGELO_QA_DIR": str(qa)})


class ProcessTreeTests(unittest.TestCase):
    def test_windows_kills_the_whole_tree_by_pid(self):
        process = mock.Mock(pid=4242)
        with mock.patch.object(runner.subprocess, "run") as run:
            runner._kill(process, platform="win32")
        self.assertEqual(run.call_args.args[0], ["taskkill", "/T", "/F", "/PID", "4242"])
        process.kill.assert_called_once_with()
        with mock.patch.object(runner.subprocess, "run", side_effect=FileNotFoundError("taskkill")):
            runner._kill(process, platform="win32")  # No taskkill: the suite's own process still dies.
        self.assertEqual(process.kill.call_count, 2)

    def test_suites_get_their_own_process_group(self):
        self.assertEqual(runner._session_options("darwin"), {"start_new_session": True})
        self.assertEqual(runner._session_options("linux"), {"start_new_session": True})
        self.assertEqual(runner._session_options("win32"), {"creationflags": 0x200})  # CREATE_NEW_PROCESS_GROUP

    def test_child_stays_in_running_until_exited_if_cleanup_is_interrupted(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                **runner._session_options())

        def cleanup():
            if proc.poll() is None:
                runner._kill(proc)
                proc.wait(timeout=host_waits.CAP_S)
            with native_suite_process._running_lock:
                native_suite_process._running.discard(proc)

        self.addCleanup(cleanup)
        real_wait = proc.wait

        def interrupt_wait(timeout=None):
            proc.wait = real_wait
            raise KeyboardInterrupt

        proc.wait = interrupt_wait
        with mock.patch.object(native_suite_process, "_kill", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                runner._wait(proc, 60.0)
        self.assertIsNone(proc.poll(), "child has not exited yet because _kill was interrupted")
        self.assertIn(proc, runner._running, "live child must stay registered in _running until it has exited")
        runner.kill_running()
        self.assertIsNotNone(proc.poll(), "kill_running() must kill and reap every still-live process")
        self.assertNotIn(proc, runner._running)

    def test_timing_note_counts_only_launched_serial_suites(self):
        def row(name, status, serial=False):
            return {"name": name, "class": "background", "mode": "background", "serial": serial,
                    "status": status, "duration_seconds": 0.0 if status in ("refused", "error") else 1.0,
                    "exit_code": None if status in ("refused", "error") else 0, "reasons": []}

        refused_only = runner.summarize(
            [row("p1", "passed"), row("s1", "refused", serial=True), row("s2", "error", serial=True)],
            [], {"jobs": 8, "output": "out"},
        )
        self.assertEqual(refused_only["timing_note"], "Durations measured with up to 8 suites running concurrently.")
        self.assertNotIn("ran alone", refused_only["timing_note"])

        mixed = runner.summarize(
            [row("p1", "passed"), row("s1", "passed", serial=True), row("s2", "timeout", serial=True),
             row("s3", "refused", serial=True), row("s4", "error", serial=True)],
            [], {"jobs": 8, "output": "out"},
        )
        self.assertIn("2 serial suite(s) ran alone.", mixed["timing_note"])


class LogScannerTests(unittest.TestCase):
    def kinds(self, text):
        return [finding["kind"] for finding in checks.scan_log(text)]

    def test_native_failure_markers(self):
        samples = {
            "BLI_assert failed: source/a.cc:10, f(), at 'x'": "native_assertion",
            "partial stdout lineBLI_assert failed: source/a.cc:10, f(), at 'x'": "native_assertion",
            "Code marked as unreachable has been executed. Please report this as a bug.": "native_assertion",
            "Assertion failed: (x), function f, file a.c, line 3.": "native_assertion",
            "Angelo: a.c:3: int f(): Assertion `x' failed.": "native_assertion",
            "Error: Not freed memory blocks: 3, total unfreed memory 0.001 MB": "allocator_leak",
            "Freeing memory after the leak detector has run. This can happen": "allocator_leak",
            "Memoryblock Foo: end corrupt": "allocator_error",
            "Malloc returns null: len=1 in x, total 2": "allocator_error",
            "Writing: /tmp/run/tmp/angelo.crash.txt": "crash",
            "Fatal Python error: Segmentation fault": "crash",
            "ERROR: Python context internal state bug. this should not happen!": "python_context_state",
        }
        for line, kind in samples.items():
            with self.subTest(line=line):
                self.assertEqual(self.kinds("Blender 5.2.2\n" + line + "\nBlender quit\n"), [kind])

    def test_clean_and_embedded_text_is_not_a_failure(self):
        clean = ('Blender 5.2.2 LTS\nANGELO_X {"error": "Traceback (most recent call last):\\n  File"}\n'
                 "No Assertion failed: here\nreport Memoryblock mention\nBlender quit\n")
        self.assertEqual(self.kinds(clean), [])

    def test_line_initial_tracebacks_are_failures(self):
        def block(exception):
            return ('Traceback (most recent call last):\n  File "x.py", line 1, in <module>\n    f()\n'
                    + exception + "\n")
        timer = block("RuntimeError: timer failed")
        self.assertEqual(checks.scan_log("Blender 5.2.2\n" + timer + "Blender quit\n"),
                         [{"kind": "python_traceback", "line": "RuntimeError: timer failed"}])
        chained = (block("KeyError: 'a'") + "\nDuring handling of the above exception, another exception occurred:\n\n"
                   + timer)
        self.assertEqual(checks.traceback_exceptions(chained), ["KeyError: 'a'", "RuntimeError: timer failed"])
        self.assertEqual(checks.traceback_exceptions("Traceback (most recent call last):\n  File"),
                         ["<truncated traceback>"])

    def test_deliberate_operator_reports_are_not_failures(self):
        self.assertEqual(self.kinds("Error: Injected transcript failure at pre_notice\nWarning: Unwrap failed\n"), [])

    def test_crash_logs_are_found_anywhere_in_the_suite_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            crash = Path(directory) / "qa/runtime-temp/angelo.crash.txt"
            crash.parent.mkdir(parents=True)
            self.assertEqual(checks.find_crash_logs(directory), [])
            crash.write_text("# backtrace")
            self.assertEqual(checks.find_crash_logs(directory), [str(crash)])

    def test_a_crash_logs_tail_reaches_the_suite_log_and_the_summary(self):
        # A remote run brings back only the suite's log (Windows build VM, media_drop on 19d51292ee1): the crash log's
        # end goes there and into the summary, the runner's home folder shown as "~".
        from native_suite_summary import human_summary
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(Path, "home", return_value=Path(directory)):
            crash = Path(directory) / "tmp/angelo.crash.txt"   # Under the home folder, as with a suite's own HOME.
            crash.parent.mkdir(parents=True)
            home = directory
            crash.write_text("\n".join(["line %d" % i for i in range(100)] + ["at %s/build/blender.exe" % home]))
            log = Path(directory) / "suite.log"
            log.write_text("the suite's own output\n")
            tails = {}
            reasons = checks.crash_logs(directory, log, 0, tails)
            written = log.read_text()
        shown = os.path.join("~", "tmp", "angelo.crash.txt")   # The found path, home scrubbed: native separators.
        tail = tails[shown].splitlines()
        self.assertEqual(len(tail), checks.CRASH_TAIL)
        self.assertEqual((tail[0], tail[-1]), ("line 41", "at ~/build/blender.exe"))
        self.assertNotIn(home, written)
        self.assertTrue(written.startswith("the suite's own output\n") and "line 99" in written
                        and "line 40" not in written)
        self.assertEqual(reasons, ["crash log written: %s (the suite's own process exited 0: a process it started "
                                   "crashed)" % shown])
        self.assertTrue(all(reason.startswith("crash") for reason in reasons), "still a crash for the status")
        result = {"status": "crashed", "duration_seconds": 1.0, "mode": "background", "name": "suite",
                  "reasons": reasons, "crash_logs": tails}
        text = human_summary({"suites": [result], "counts": {"error": 0, "timeout": 0, "crashed": 1, "failed": 0,
                                                             "passed": 0, "skipped": 0},
                              "success": False, "output": "out"})
        self.assertIn("           | at ~/build/blender.exe", text)

    def test_a_crash_of_the_suites_own_process_is_not_called_a_childs(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "angelo.crash.txt").write_text("# backtrace")
            self.assertEqual(checks.crash_logs(directory, None, 0xC0000005, {}),
                             ["crash log written: %s" % checks.scrub_home(str(Path(directory) / "angelo.crash.txt"))])

    def test_exit_status_classification(self):
        self.assertEqual(checks.describe_exit(0), (None, None))
        self.assertEqual(checks.describe_exit(1), ("failed", "exit status 1"))
        self.assertEqual(checks.describe_exit(-11), ("crashed", "terminated by SIGSEGV"))
        # Windows: an access violation ends the process with its NTSTATUS code, not a signal.
        self.assertEqual(checks.describe_exit(0xC0000005), ("crashed", "terminated by NTSTATUS 0xC0000005"))
        self.assertEqual(checks.describe_exit(255), ("failed", "exit status 255"))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-report-test-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "report.json"
        self.started = time.time()

    def reasons(self, value, spec=manifest.Report("report.json"), raw=None, *, env=None):
        self.path.write_text(raw if raw is not None else json.dumps(value))
        return checks.validate_report(spec, self.path, self.started, env=env)

    def test_passing_reports(self):
        self.assertEqual(self.reasons({"success": True, "checks": {"a": True}, "paid_requests": 0, "error": None}), [])
        self.assertEqual(self.reasons({"completed": True, "checks": {}}, manifest.Report("r", "completed")), [])
        self.assertEqual(self.reasons({"checks": [{"name": "a", "passed": True}]}, manifest.Report("r", None)), [])
        phased = manifest.Report("r", require_complete_phase=True)
        self.assertEqual(self.reasons({"success": True, "phase": "complete"}, phased), [])

    def test_failing_reports_fail_closed(self):
        failing = [{"success": False}, {}, {"success": "true"}, {"success": 1},
                   {"success": True, "checks": {"a": False}},
                   {"success": True, "checks": {"a": 1}}, {"success": True, "paid_requests": 1},
                   {"success": True, "paid_requests": False}, {"success": True, "billable_requests": 2},
                   {"success": True, "provider_started": True}, {"success": True, "failures": {"case": "trace"}},
                   {"success": True, "error": "Traceback\nValueError: x"}, []]
        for value in failing:
            with self.subTest(value=value):
                self.assertTrue(self.reasons(value))
        self.assertTrue(self.reasons(None, raw="{"))
        phased = manifest.Report("r", require_complete_phase=True)
        self.assertTrue(self.reasons({"success": True, "phase": "boot"}, phased))
        for value in ({"checks": {}}, {"passed": 3}, {"checks": [{"name": "a", "passed": False}]}):
            self.assertTrue(self.reasons(value, manifest.Report("r", None)))

    def test_missing_and_stale_reports(self):
        self.assertIn("missing", checks.validate_report(manifest.Report("r"), self.path, self.started)[0])
        self.reasons({"success": True})
        os.utime(self.path, (self.started - 60, self.started - 60))
        self.assertIn("older", checks.validate_report(manifest.Report("r"), self.path, self.started)[0])

    def test_windows_attachment_receipt_requires_identity_and_positive_checks(self):
        spec = SUITES[WINDOWS_ATTACHMENT].report
        ordinary = SUITES["test_blender_team_library"].report
        generic = {"success": True, "phase": "complete", "checks": {"fixtures_exported": True}}
        self.assertNotEqual(spec.path, ordinary.path)
        self.assertFalse(self.reasons(generic, ordinary))
        self.assertTrue(self.reasons(generic, spec))
        observed = dict.fromkeys(spec.required_checks, True)
        faults = {"mode": "0", "status": "not_requested", "hooks": dict.fromkeys(spec.one_file_fault_hooks, False)}
        witness = {"success": True, "phase": "complete", "suite": WINDOWS_ATTACHMENT,
                   "platform": "win32", "checks": observed, "one_file_fault_injection": faults}
        self.assertFalse(self.reasons(witness, spec))
        for value in (dict(witness, suite="test_blender_team_library"), dict(witness, platform="linux"),
                      dict(witness, checks=[{"name": name, "passed": True} for name in observed])):
            self.assertTrue(self.reasons(value, spec))
        for name in spec.required_checks:
            with self.subTest(check=name):
                del observed[name]
                self.assertIn(name, " ".join(self.reasons(witness, spec)))
                observed[name] = 1  # JSON true is required.
                self.assertIn(name, " ".join(self.reasons(witness, spec)))
                observed[name] = True

    def test_windows_attachment_receipt_requires_mode_status_and_typed_hooks(self):
        spec = SUITES[WINDOWS_ATTACHMENT].report
        option, fault_checks = spec.opt_in_checks
        field = "one_file_fault_injection"
        self.assertEqual(len(spec.one_file_fault_hooks), 5)
        for mode, status in (("0", "not_requested"), ("1", "executed")):
            env = {option: mode}
            names = spec.required_checks + (fault_checks if mode == "1" else ())
            base = dict(spec.expected_fields, success=True, phase="complete", checks=dict.fromkeys(names, True))
            # A GTest binary can opt out and still report its real hook availability.
            hooks = dict.fromkeys(spec.one_file_fault_hooks, True)
            faults = {"mode": mode, "status": status, "hooks": hooks}
            receipt = dict(base, one_file_fault_injection=faults)
            self.assertEqual(self.reasons(receipt, spec, env=env), [])
            self.assertIn(field, " ".join(self.reasons(base, spec, env=env)))
            self.assertIn(field, " ".join(self.reasons(dict(base, one_file_fault_injection=[]), spec, env=env)))

            invalid_fields = {
                "mode": (None, int(mode), "1" if mode == "0" else "0"),
                "status": (None, True, "pending", "executed" if mode == "0" else "not_requested"),
                "hooks": (None, [], "true", {}, dict(hooks, unexpected=True)),
            }
            for key, values in invalid_fields.items():
                missing = dict(faults)
                del missing[key]
                self.assertIn(field + "." + key,
                              " ".join(self.reasons(dict(base, one_file_fault_injection=missing), spec, env=env)))
                for value in values:
                    with self.subTest(mode=mode, field=key, value=value):
                        broken = dict(faults, **{key: value})
                        invalid = dict(base, one_file_fault_injection=broken)
                        self.assertIn(field + "." + key, " ".join(self.reasons(invalid, spec, env=env)))

            for name in hooks:
                missing = dict(hooks)
                del missing[name]
                invalid = dict(base, one_file_fault_injection=dict(faults, hooks=missing))
                self.assertIn(name, " ".join(self.reasons(invalid, spec, env=env)))
                values = (None, 1, "true", False) if mode == "1" else (None, 1, "true")
                for value in values:
                    with self.subTest(mode=mode, hook=name, value=value):
                        broken = dict(faults, hooks=dict(hooks, **{name: value}))
                        invalid = dict(base, one_file_fault_injection=broken)
                        self.assertIn(name, " ".join(self.reasons(invalid, spec, env=env)))

            self.assertIn(option, " ".join(self.reasons(receipt, spec, env={option: "2"})))


class ProcessTests(unittest.TestCase):
    def setUp(self):
        # As shallow as the runner's default output (the temp folder itself): a suite's %LOCALAPPDATA% sits four
        # folders below it, and below a person's AppData\Local\Temp a deeper fixture is refused as too deep for
        # Windows paths (native_suite_paths.windows_depth_refusal) before any suite starts.
        self.temp = tempfile.TemporaryDirectory(prefix="nst-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.binary = self.root / "Angelo"
        self.binary.write_text(FAKE_BINARY.format(python=sys.executable))
        self.binary.chmod(0o755)
        if os.name == "nt":   # No shebang: a batch file starts the fixture (the runner kills its tree with taskkill).
            script, self.binary = self.binary.with_suffix(".py"), self.root / "Angelo.cmd"
            (self.root / "Angelo").rename(script)
            self.binary.write_text('@"%s" "%s" %%*\r\n' % (sys.executable, script), newline="")
        self.base = dict(SECRETS, HOME=REAL_HOME, PATH=os.environ.get("PATH", "/usr/bin:/bin"))
        self.addCleanup(setattr, runner, "source_revision", runner.source_revision)
        runner.source_revision = lambda: "fixture"

    def main(self, suites, *extra, launch=subprocess.Popen):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            # A fixture executable bundles no add-on; the guard has its own tests (test_native_addon_guard).
            code = runner.main(["--binary", str(self.binary), "--output", str(self.root)] + list(extra),
                               suites=suites, base_env=self.base, launch=launch,
                               addon_check=lambda binary, root: {"matches": True})
        runs = list(self.root.glob("angelo-native-suites-*"))
        summary = json.loads((runs[0] / "summary.json").read_text()) if runs else None
        return code, summary, output.getvalue()

    def test_a_suite_that_reported_success_and_then_died_on_its_way_out_is_crashed(self):
        """A suite may end with work in flight on purpose (test_blender_compile_ahead quits with pipeline builds
        pending): its report and its marker are written by then, so only the exit status can say the quit crashed."""
        code, summary, _output = self.main((fake_suite("fake_exit_crash", marker="FAKE_OK"),))
        item, = summary["suites"]
        self.assertEqual((code, summary["success"], item["status"]), (1, False, "crashed"), item["reasons"])
        self.assertIn("NTSTATUS 0xC0000005" if os.name == "nt" else "SIGTERM", " ".join(item["reasons"]))

    def test_outcomes_are_classified_from_real_processes(self):
        suites = (fake_suite("fake_pass", marker="FAKE_OK"), fake_suite("fake_assert"),
                  fake_suite("fake_quit_failed"), fake_suite("fake_signal"), fake_suite("fake_sleep", timeout=1),
                  fake_suite("fake_marker", report=None, marker="NEVER_PRINTED"))
        code, summary, output = self.main(suites, "--jobs", "3")
        status = {item["name"]: item for item in summary["suites"]}
        self.assertEqual(code, 1)
        self.assertFalse(summary["success"])
        self.assertEqual(status["fake_pass"]["status"], "passed", status["fake_pass"]["reasons"])
        self.assertIn("native_assertion", status["fake_assert"]["reasons"][0])
        self.assertEqual(status["fake_quit_failed"]["status"], "failed")
        self.assertEqual(status["fake_signal"]["status"], "crashed")
        self.assertIn("NTSTATUS 0xC0000005" if os.name == "nt" else "SIGTERM", status["fake_signal"]["reasons"][0])
        self.assertEqual(status["fake_sleep"]["status"], "timeout")
        self.assertLess(status["fake_sleep"]["duration_seconds"], 30)
        self.assertIn("NEVER_PRINTED", status["fake_marker"]["reasons"][-1])
        self.assertIn("Durations measured with up to 3", summary["timing_note"])
        self.assertIn("FAILED", output)
        self.assertTrue((Path(summary["output"]) / "summary.txt").is_file())

    def test_child_receives_only_isolated_environment(self):
        code, summary, output = self.main((fake_suite("fake_pass"),))
        self.assertEqual(code, 0, output)
        self.assertTrue(summary["success"])
        child = json.loads((Path(summary["suites"][0]["qa_dir"]) / "env.json").read_text())
        directory = Path(summary["output"]) / "fake_pass"
        self.assertTrue(Path(child["HOME"]).resolve().is_relative_to(runner.profile_folder(
            Path(summary["output"]), fake_suite("fake_pass"))))   # Beside it: never as deep as its name.
        self.assertTrue(Path(child["BLENDER_USER_CONFIG"]).resolve().is_relative_to(directory))
        for key, value in SECRETS.items():
            self.assertNotEqual(child.get(key), value, key)

    def test_usage_errors_exit_two(self):
        self.assertEqual(self.main((fake_suite("fake_pass"),), "--include", "nothing")[0], 2)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(runner.main(["--binary", "relative/Angelo"], suites=(), base_env={}), 2)

    def _windows(self, summary):
        return {item["name"]: json.loads((Path(item["qa_dir"]) / "window.json").read_text())
                for item in summary["suites"]}

    def _overlaps(self, first, second):
        return first["started"] < second["ended"] and second["started"] < first["ended"]

    def test_serial_suites_never_overlap_with_parallel_or_other_serial_suites(self):
        suites = (
            fake_suite("fake_timed_serial_1", serial=True),
            fake_suite("fake_timed_par_1"),
            fake_suite("fake_timed_par_2"),
            fake_suite("fake_timed_par_3"),
            fake_suite("fake_timed_par_4"),
            fake_suite("fake_timed_serial_2", serial=True),
            fake_suite("fake_timed_par_5"),
            fake_suite("fake_timed_par_6"),
            fake_suite("fake_timed_serial_3", serial=True),
        )
        code, summary, output = self.main(suites, "--jobs", "4")
        self.assertEqual((code, summary["success"]), (0, True), output)
        self.assertEqual([item["name"] for item in summary["suites"]], [suite.name for suite in suites])
        self.assertEqual({item["name"]: item["serial"] for item in summary["suites"]},
                         {suite.name: suite.serial for suite in suites})
        self.assertIn("3 serial suite(s) ran alone.", summary["timing_note"])
        self.assertIn("(3 serial alone)", output)
        windows = self._windows(summary)
        parallel = [windows[suite.name] for suite in suites if not suite.serial]
        serial = [windows[suite.name] for suite in suites if suite.serial]
        self.assertTrue(any(self._overlaps(a, b) for index, a in enumerate(parallel) for b in parallel[index + 1:]),
                        "non-serial suites must still run concurrently under --jobs 4")
        self.assertLessEqual(max(item["ended"] for item in parallel), min(item["started"] for item in serial),
                             "every parallel suite must end before any serial suite starts")
        for index, current in enumerate(serial):
            for other_name, other in windows.items():
                if other is not current:
                    self.assertFalse(self._overlaps(current, other),
                                     "serial suite #%d overlapped with %s" % (index + 1, other_name))
        for earlier, later in zip(serial, serial[1:]):
            self.assertLessEqual(earlier["ended"], later["started"])

    def test_serial_variants_run_alone_under_jobs_8(self):
        variants = (manifest.Variant("a", ()), manifest.Variant("b", ()))
        suites = (
            fake_suite("fake_timed_var", serial=True, variants=variants),
            fake_suite("fake_timed_p1"),
            fake_suite("fake_timed_p2"),
            fake_suite("fake_timed_p3"),
            fake_suite("fake_timed_p4"),
        )
        code, summary, output = self.main(suites, "--jobs", "8")
        self.assertEqual((code, summary["success"]), (0, True), output)
        by_name = {item["name"]: item for item in summary["suites"]}
        self.assertTrue(by_name["fake_timed_var@a"]["serial"] and by_name["fake_timed_var@b"]["serial"])
        self.assertIn("2 serial suite(s) ran alone.", summary["timing_note"])
        windows = self._windows(summary)
        parallel = [windows["fake_timed_p%d" % i] for i in range(1, 5)]
        serial = [windows["fake_timed_var@a"], windows["fake_timed_var@b"]]
        self.assertTrue(any(self._overlaps(a, b) for index, a in enumerate(parallel) for b in parallel[index + 1:]),
                        "non-serial suites must still run concurrently under --jobs 8")
        self.assertLessEqual(max(item["ended"] for item in parallel), min(item["started"] for item in serial))
        self.assertLessEqual(serial[0]["ended"], serial[1]["started"])

    @contextlib.contextmanager
    def _synced_headroom_harness(self, suites, parallel_names, *, on_wait=None):
        """In-process fake suites synchronized by a barrier; stubs ``_kill`` so fakes can never reach OS kill calls,
        and aborts the barrier on kill/cancellation so waiting peer threads unwind immediately."""
        barrier = threading.Barrier(len(parallel_names), timeout=host_waits.CAP_S)
        lock = threading.Lock()
        active, peers_seen = set(), {suite.name: set() for suite in suites}
        max_parallel_started, killed, launched = [0], [], []
        real_abort = barrier.abort
        abort_sources, broken_by_abort, tearing_down = [], [], [False]

        def tracked_abort(source="external"):
            with lock:
                was_broken = barrier.broken
                real_abort()
                if not tearing_down[0]:
                    abort_sources.append(source)
                    if not was_broken and barrier.broken:
                        broken_by_abort.append(source)

        barrier.abort = tracked_abort

        class SyncedFakeProcess:
            def __init__(self, name, qa_dir, local_appdata):
                self.pid = None  # Never a real OS PID; cannot address an OS process group or tree.
                self.name, self.qa_dir, self.local_appdata = name, Path(qa_dir), Path(local_appdata)
                self.returncode = None

            def poll(self):
                with lock:
                    return self.returncode

            def kill(self):
                with lock:
                    if self.returncode is None:
                        self.returncode = -signal.SIGKILL if hasattr(signal, "SIGKILL") else -9
                barrier.abort("kill")

            def wait(self, timeout=None):
                with lock:
                    if self.returncode is not None:
                        return self.returncode
                started = time.monotonic_ns()
                with lock:
                    active.add(self.name)
                    peers = active - {self.name}
                    peers_seen[self.name].update(peers)
                    for peer in peers:
                        peers_seen[peer].add(self.name)
                    if self.name != "fake_timed_serial" and started > max_parallel_started[0]:
                        max_parallel_started[0] = started
                try:
                    if on_wait is not None:
                        on_wait(self, barrier)
                    with lock:
                        if self.returncode is not None:
                            return self.returncode
                    if self.name != "fake_timed_serial":
                        barrier.wait(timeout=host_waits.CAP_S)
                        while time.monotonic_ns() <= max_parallel_started[0]:
                            pass
                    else:
                        while time.monotonic_ns() <= started:
                            pass
                    ended = time.monotonic_ns()
                finally:
                    with lock:
                        peers_seen[self.name].update(active - {self.name})
                        active.discard(self.name)
                with lock:
                    if self.returncode is not None:
                        return self.returncode
                (self.qa_dir / "window.json").write_text(json.dumps({"started": started, "ended": ended}))
                (self.qa_dir / "report.json").write_text(json.dumps({"success": True, "checks": {"a": True}}))
                with lock:
                    if self.returncode is None:
                        self.returncode = 0
                    return self.returncode

        real_kill = native_suite_process._kill

        def fake_kill(process, platform=None):
            if isinstance(process, SyncedFakeProcess):
                with lock:
                    killed.append(process.name)
                process.kill()
                return
            real_kill(process, platform=platform)

        def fake_launch(command, *, env, **_kwargs):
            name = Path(command[command.index("--python") + 1]).stem
            proc = SyncedFakeProcess(name, env["ANGELO_QA_DIR"], env["LOCALAPPDATA"])
            with lock:
                launched.append(proc)
            return proc

        with mock.patch.object(native_suite_process, "_kill", side_effect=fake_kill), \
                mock.patch.object(runner, "_kill", side_effect=fake_kill):
            try:
                yield {"launch": fake_launch, "barrier": barrier, "peers_seen": peers_seen,
                       "killed": killed, "launched": launched,
                       "abort_sources": abort_sources, "broken_by_abort": broken_by_abort}
            finally:
                with lock:
                    tearing_down[0] = True
                real_abort()
                for proc in list(launched):
                    proc.kill()
                with native_suite_process._running_lock:
                    for proc in list(launched):
                        native_suite_process._running.discard(proc)

    def test_headroom_timing_suites_stay_parallel_while_serial_runs_alone(self):
        headroom = manifest.TimingHeadroom(10.0, 1.0, 2.0, "op_s", "s")
        suites = (
            fake_suite("fake_timed_serial", serial=True),
            fake_suite("fake_timed_headroom_1", timing_headroom=headroom),
            fake_suite("fake_timed_headroom_2", timing_headroom=headroom),
            fake_suite("fake_timed_plain_1"),
            fake_suite("fake_timed_plain_2"),
        )
        parallel_names = ("fake_timed_headroom_1", "fake_timed_headroom_2",
                          "fake_timed_plain_1", "fake_timed_plain_2")
        with self._synced_headroom_harness(suites, parallel_names) as harness:
            code, summary, output = self.main(suites, "--jobs", "8", "--machine-factor", "off",
                                              launch=harness["launch"])
            peers_seen = harness["peers_seen"]
            self.assertTrue(all(proc.pid is None for proc in harness["launched"]))
        self.assertEqual((code, summary["success"]), (0, True), output)
        by_name = {item["name"]: item for item in summary["suites"]}
        self.assertTrue(by_name["fake_timed_serial"]["serial"])
        self.assertFalse(by_name["fake_timed_headroom_1"]["serial"])
        self.assertFalse(by_name["fake_timed_headroom_2"]["serial"])
        self.assertIn("1 serial suite(s) ran alone.", summary["timing_note"])
        windows = self._windows(summary)
        for name in ("fake_timed_headroom_1", "fake_timed_headroom_2"):
            self.assertTrue(peers_seen[name], "%s ran without any concurrent peer" % name)
            self.assertTrue(
                any(self._overlaps(windows[name], windows[peer]) for peer in parallel_names if peer != name),
                "%s must overlap at least one peer under --jobs 8" % name,
            )
        self.assertEqual(peers_seen["fake_timed_serial"], set(), "serial suite must never overlap a peer")
        for peer in parallel_names:
            self.assertFalse(self._overlaps(windows["fake_timed_serial"], windows[peer]), peer)
        self.assertLessEqual(max(windows[name]["ended"] for name in parallel_names),
                             windows["fake_timed_serial"]["started"])

    def test_fake_headroom_processes_never_reach_real_kill_on_cancel_or_broken_barrier(self):
        headroom = manifest.TimingHeadroom(10.0, 1.0, 2.0, "op_s", "s")
        suites = (
            fake_suite("fake_timed_serial", serial=True),
            fake_suite("fake_timed_headroom_1", timing_headroom=headroom),
            fake_suite("fake_timed_headroom_2", timing_headroom=headroom),
            fake_suite("fake_timed_plain_1"),
            fake_suite("fake_timed_plain_2"),
        )
        parallel_names = ("fake_timed_headroom_1", "fake_timed_headroom_2",
                          "fake_timed_plain_1", "fake_timed_plain_2")
        real_subprocess_run = subprocess.run
        base_root = self.root
        temp_root = Path(tempfile.gettempdir()).resolve()
        typical_windows_temp = PureWindowsPath(r"C:\Users\Alice\AppData\Local\Temp")

        def wait_for_peers(proc, barrier):
            if proc.name == "fake_timed_headroom_1":
                host_waits.until(lambda: barrier.n_waiting == len(parallel_names) - 1,
                                 what="parallel fake peers to reach barrier")

        def trigger_interrupt(proc, barrier):
            if proc.name == "fake_timed_headroom_1":
                wait_for_peers(proc, barrier)
                raise KeyboardInterrupt

        def trigger_broken_barrier(proc, barrier):
            if proc.name == "fake_timed_headroom_1":
                wait_for_peers(proc, barrier)
                barrier.abort()

        def trigger_kill_running(proc, barrier):
            if proc.name == "fake_timed_headroom_1":
                wait_for_peers(proc, barrier)
                runner.kill_running()

        cases = (
            ("keyboard_interrupt", trigger_interrupt),
            ("broken_barrier", trigger_broken_barrier),
            ("kill_running_releases_barrier", trigger_kill_running),
        )
        for case_name, trigger in cases:
            with self.subTest(case=case_name):
                real_kill_calls, os_kill_calls = [], []

                def forbid_real_kill(process, platform=None):
                    real_kill_calls.append((type(process).__name__, getattr(process, "pid", None)))
                    raise AssertionError("fake process %r reached real _kill()" % (process,))

                def forbid_killpg(pgid, sig):
                    os_kill_calls.append(("killpg", pgid, sig))
                    raise AssertionError("fake process reached os.killpg(%r, %r)" % (pgid, sig))

                def forbid_taskkill(cmd, *args, **kwargs):
                    if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).lower() == "taskkill":
                        os_kill_calls.append(("taskkill", tuple(cmd)))
                        raise AssertionError("fake process reached taskkill: %r" % (cmd,))
                    return real_subprocess_run(cmd, *args, **kwargs)

                # Give each subtest its own fresh temp dir at the same depth as setUp()'s fixture root (never a
                # nested subdirectory named after the subtest, which pushes %LOCALAPPDATA% past Windows' 259-char
                # path guard while keeping native_suite_paths.windows_depth_refusal enabled).
                with tempfile.TemporaryDirectory(prefix="nst-") as case_dir:
                    self.root = Path(case_dir).resolve()
                    try:
                        self.assertEqual(self.root.parent, base_root.parent,
                                         "subtest temp dir must match the original fixture root depth")
                        with contextlib.ExitStack() as stack:
                            stack.enter_context(mock.patch.object(native_suite_process, "_kill",
                                                                  side_effect=forbid_real_kill))
                            stack.enter_context(mock.patch.object(runner, "_kill", side_effect=forbid_real_kill))
                            stack.enter_context(mock.patch.object(native_suite_process.subprocess, "run",
                                                                  side_effect=forbid_taskkill))
                            if hasattr(os, "killpg"):
                                stack.enter_context(mock.patch.object(os, "killpg", side_effect=forbid_killpg))
                            harness = stack.enter_context(
                                self._synced_headroom_harness(suites, parallel_names, on_wait=trigger)
                            )
                            if case_name == "keyboard_interrupt":
                                code, summary, output = self.main(suites, "--jobs", "8", "--machine-factor", "off",
                                                                  launch=harness["launch"])
                                self.assertEqual(code, 130, output)
                                self.assertTrue(summary["interrupted"], summary)
                            else:
                                with self.assertRaises(threading.BrokenBarrierError):
                                    self.main(suites, "--jobs", "8", "--machine-factor", "off",
                                              launch=harness["launch"])
                            # Verify BEFORE harness teardown that the barrier was explicitly broken by abort()
                            # (never by the 60 s timeout expiring) and that fake cleanup invoked barrier.abort().
                            self.assertTrue(harness["barrier"].broken, "cancellation/failure must abort the barrier")
                            expected_breaker = "external" if case_name == "broken_barrier" else "kill"
                            self.assertEqual(harness["broken_by_abort"], [expected_breaker],
                                             "barrier must be broken by explicit abort(), not timeout expiry")
                            self.assertEqual(set(harness["killed"]), set(parallel_names))
                            self.assertEqual(harness["abort_sources"].count("kill"), len(harness["killed"]),
                                             "fake cleanup must explicitly call barrier.abort() before teardown")
                            self.assertEqual([p.name for p in harness["launched"] if p.name == "fake_timed_serial"], [])
                            for proc in harness["launched"]:
                                self.assertIsNotNone(proc.poll())
                                self.assertNotIn(proc, native_suite_process._running)
                            # Verify computed Windows path length for all planned suites under a typical Windows
                            # temp root stays within the 259-char guard (+ 131-char Angelo reserve).
                            run_dir, = self.root.glob("angelo-native-suites-*")
                            planned_locals = [
                                (runner.isolated_paths(run_dir / suite.name, suite.state_in_qa,
                                                       runner.profile_folder(run_dir, suite))["home"]
                                 / "AppData/Local").resolve()
                                for suite in suites
                            ]
                            self.assertTrue(all(proc.local_appdata.resolve() in planned_locals
                                                for proc in harness["launched"]))
                            deepest_win_local = max(
                                (str(typical_windows_temp.joinpath(*path.relative_to(temp_root).parts))
                                 for path in planned_locals),
                                key=len,
                            )
                            self.assertIsNone(
                                native_suite_paths.windows_depth_refusal(deepest_win_local, platform="win32"),
                                deepest_win_local,
                            )
                            self.assertLessEqual(
                                len(deepest_win_local) + native_suite_paths.ANGELO_DATA_DEPTH,
                                native_suite_paths.WINDOWS_PATH_LIMIT,
                                deepest_win_local,
                            )
                        self.assertEqual(real_kill_calls, [])
                        self.assertEqual(os_kill_calls, [])
                    finally:
                        self.root = base_root

    @staticmethod
    def _pid_exists(pid):
        """Whether ``pid`` is alive (answers Windows first via ``process_alive``; POSIX signal 0 has the known limit
        that zombies respond too, so grandchild exit checks assume a reaping init/subreaper)."""
        if os.name == "nt":
            from angelo_agent import engine_link_protocol
            return engine_link_protocol.process_alive(pid)
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _cleanup_pid(self, pid, pgid=None):
        if os.name == "nt":
            return
        if pgid and pgid != os.getpgrp():
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pgid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)

    def _wait_pid_json(self, root, suite_name):
        def find():
            for path in root.glob("angelo-native-suites-*/%s/qa/pid.json" % suite_name):
                try:
                    return json.loads(path.read_text(encoding="utf-8")), path.parents[2]
                except (OSError, ValueError):
                    return None
            return None
        return host_waits.until(find, what="%s pid.json" % suite_name)

    def test_keyboard_interrupt_during_serial_suite_kills_and_reaps_child_before_returning(self):
        launched = []

        def interrupting_launch(command, **kwargs):
            proc = subprocess.Popen(command, **kwargs)
            launched.append(proc)
            qa_dir = Path(kwargs["env"]["ANGELO_QA_DIR"])
            real_wait = proc.wait

            def wait_then_interrupt(timeout=None):
                host_waits.until(lambda: (qa_dir / "pid.json").is_file(), what="serial child pid.json")
                proc.wait = real_wait
                raise KeyboardInterrupt

            proc.wait = wait_then_interrupt
            return proc

        def cleanup():
            for proc in launched:
                if proc.poll() is None:
                    runner._kill(proc)
                    proc.wait(timeout=host_waits.CAP_S)
                with native_suite_process._running_lock:
                    native_suite_process._running.discard(proc)

        self.addCleanup(cleanup)
        code, summary, output = self.main((fake_suite("fake_sleep_group", serial=True),),
                                          "--jobs", "8", "--machine-factor", "off", launch=interrupting_launch)
        self.assertEqual(len(launched), 1, output)
        proc = launched[0]
        info, _run_dir = self._wait_pid_json(self.root, "fake_sleep_group")
        self.addCleanup(self._cleanup_pid, info["pid"], info["pgid"])
        self.addCleanup(self._cleanup_pid, info["grandchild_pid"])
        self.assertEqual(code, 130, output)
        self.assertTrue(summary["interrupted"], summary)
        self.assertIsNotNone(proc.returncode, "serial child must already be reaped before poll() is called")
        self.assertIsNotNone(proc.poll(), "serial child must be killed and reaped before main() returns")
        self.assertNotIn(proc, runner._running)
        if os.name != "nt":
            with self.assertRaises(ChildProcessError):
                os.waitpid(info["pid"], os.WNOHANG)
            with self.assertRaises(ProcessLookupError):
                os.kill(info["pid"], 0)
            # Known limit: kill(pid, 0) succeeds on a zombie, so grandchild exit checks assume a reaping init/subreaper.
            host_waits.until(lambda: not self._pid_exists(info["grandchild_pid"]),
                             what="serial child process group to exit")

    @unittest.skipIf(os.name == "nt", environment_skip("POSIX SIGINT and process groups only"))
    def test_sigint_kills_child_and_process_group_for_serial_and_parallel_suites(self):
        driver = (
            "import sys\n"
            "sys.path.insert(0, %r)\n"
            "import native_suite_manifest as manifest, run_native_suites as runner\n"
            "runner.source_revision = lambda: 'fixture'\n"
            "suite = manifest.Suite('fake_sleep_group.py', manifest.BACKGROUND, 'fixture', "
            "manifest.Report('report.json'), serial=%r)\n"
            "code = runner.main(['--binary', %r, '--output', %r, '--jobs', '8', '--machine-factor', 'off'], "
            "suites=(suite,), base_env={'PATH': %r}, addon_check=lambda b, r: {'matches': True})\n"
            "sys.exit(code)\n"
        )
        for serial in (True, False):
            with self.subTest(serial=serial):
                sub_root = self.root / ("sigint-serial" if serial else "sigint-parallel")
                sub_root.mkdir()
                code_str = driver % (str(HERE), serial, str(self.binary), str(sub_root), self.base["PATH"])
                runner_proc = subprocess.Popen(
                    [sys.executable, "-c", code_str],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                )
                self.addCleanup(lambda p=runner_proc: (p.kill(), p.wait(timeout=host_waits.CAP_S))
                                if p.poll() is None else None)
                info, run_dir = self._wait_pid_json(sub_root, "fake_sleep_group")
                child_pid, child_pgid, grandchild_pid = info["pid"], info["pgid"], info["grandchild_pid"]
                self.addCleanup(self._cleanup_pid, child_pid, child_pgid)
                self.addCleanup(self._cleanup_pid, grandchild_pid)
                self.assertEqual(child_pgid, child_pid, "suite child must run in its own Unix process group")
                self.assertNotEqual(child_pgid, runner_proc.pid)
                self.assertTrue(self._pid_exists(child_pid))
                runner_proc.send_signal(signal.SIGINT)
                out, _ = runner_proc.communicate(timeout=host_waits.CAP_S)
                self.assertEqual(runner_proc.returncode, 130, out)
                summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
                self.assertTrue(summary["interrupted"], summary)
                with self.assertRaises(ProcessLookupError,
                                       msg="suite child pid %d stayed alive after exit 130 (serial=%s)"
                                           % (child_pid, serial)):
                    os.kill(child_pid, 0)
                host_waits.until(lambda: not self._pid_exists(grandchild_pid),
                                 what="grandchild pid %d exit (serial=%s)" % (grandchild_pid, serial))


def setUpModule():   # Billed starts here check the fixture evaluation account, named as a kit names the real one.
    account_fixtures.name_account_2()


def tearDownModule():
    account_fixtures.unname_account_2()


if __name__ == "__main__":
    unittest.main()
