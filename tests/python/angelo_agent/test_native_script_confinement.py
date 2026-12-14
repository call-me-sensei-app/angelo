# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent scripts run confined (script_confinement, doc/angelo/script_confinement.rst; maintainer, 2026-11-14:
"close it fully"). Each class of attack runs as agent code in a fresh interpreter with the confinement installed over
Angelo's real private-folder registry (``confinement_attacks``, ``attacks_table``): aliases of a key file, private
paths one by one, programs, native code, taking the guard off, and work left to run later. Ordinary script work must
still run, and Angelo's own code keeps its access once the script has ended.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import attacks_table  # noqa: E402

def _child(*extra):
    with tempfile.TemporaryDirectory(prefix="confinement-") as work:
        done = subprocess.run([sys.executable, "-I", str(HERE / "confinement_attacks.py"), work, *extra],
                              capture_output=True, text=True, timeout=240, cwd=work)
        if done.returncode != 0:
            raise AssertionError("attack child failed:\n" + done.stdout[-3000:] + done.stderr[-5000:])
        return json.loads(done.stdout.strip().splitlines()[-1])


class ConfinementAttackTests(unittest.TestCase):
    results = None

    @classmethod
    def setUpClass(cls):
        cls.results = _child()

    def assert_refused(self, name, reasons=None):
        needs = attacks_table.NEEDS.get(name)
        if needs in self.results.get("unavailable", ()):
            return   # Not applicable here (Windows: no fork, no /dev/fd, links need a privilege); never a skip.
        result = self.results[name]
        self.assertTrue(result["refused"], "%s was not refused: %r" % (name, result))
        if reasons is not None:
            self.assertIn(result["reason"], reasons, name)

    def test_aliases_of_a_key_file_are_refused(self):
        from angelo_agent.script_confinement import PRIVATE
        for name in ("alias_symlink", "alias_folder_link", "alias_case", "alias_dotdot", "alias_dir_fd",
                     "alias_dev_fd", "alias_fdopen", "alias_new_symlink", "alias_new_folder_link", "alias_hard_link",
                     "chdir_relative", "pathlib_read", "sqlite_open", "mmap_held", "glob_private"):
            with self.subTest(attack=name):
                self.assert_refused(name, {PRIVATE})
        unicode = self.results["alias_unicode"]
        if sys.platform == "darwin":   # One file under both spellings there (APFS): refused.
            self.assert_refused("alias_unicode", {PRIVATE})
        else:   # Linux and NTFS keep both spellings apart: the other spelling is no file at all.
            self.assertTrue(unicode["refused"] or "FileNotFoundError" in unicode.get("error", ""), unicode)

    def test_every_private_path_is_refused_for_every_operation(self):
        from angelo_agent.script_confinement import PRIVATE
        targets = self.results["targets"]
        self.assertGreaterEqual(len(targets), 6, "the registry's folders and the named state files")
        for index, target in enumerate(targets):
            for name in attacks_table.PER_PATH:
                with self.subTest(path=target, operation=name):
                    self.assert_refused("%s[%d]" % (name, index), {PRIVATE})
        for target, intact in self.results["targets_intact"].items():
            with self.subTest(path=target):
                self.assertTrue(intact, "changed or removed")

    def test_startup_folders_are_read_only(self):
        from angelo_agent.script_confinement import STARTUP
        self.assert_refused("startup_write", {STARTUP})
        self.assert_refused("startup_rename_in", {STARTUP})
        self.assertEqual(self.results["config_intact"], [])
        self.assertNotIn("error", self.results["read_config"])
        self.assertFalse(self.results["read_config"]["refused"])

    def test_the_chats_own_workspace_is_open_but_nothing_around_it(self):
        """The chat's own folder lies in the private state folder: its scripts use it as the file tools do
        (workspace_files, in ALLOWED), while a profile folder in it, the folder beside it and a link out stay
        private."""
        from angelo_agent.script_confinement import PRIVATE
        for name in ("workspace_profile", "workspace_beside", "workspace_up", "workspace_link_out"):
            with self.subTest(attack=name):
                self.assert_refused(name, {PRIVATE})
        self.assertFalse(self.results["workspace_files"]["refused"], self.results["workspace_files"])
        self.assertNotIn("error", self.results["workspace_files"])

    def test_a_chat_reaches_only_its_own_folder(self):
        """Chats stay apart (chat_workspace): a chat's script can't read, list, write, plant, copy out, move into or
        link to another chat's folder, nor reach the folder every chat shared before 2.2.0; a run of no chat reaches
        no chat's folder; the other chat still uses its own; and nothing of the other chat's changed. Standing code
        keeps its own chat: chat A's timer, fired by Angelo, writes chat A's folder (C; the Python stand-in gives
        what a script leaves no chat's folder), and chat B's script calling it reaches neither folder."""
        from angelo_agent.script_confinement import PRIVATE
        for name in ("other_chat_read", "other_chat_write", "other_chat_list", "other_chat_new_file",
                     "other_chat_dotdot", "other_chat_rename_in", "other_chat_copy_out", "other_chat_link",
                     "earlier_shared_read", "earlier_shared_write", "chat_none_own"):
            with self.subTest(attack=name):
                self.assert_refused(name, {PRIVATE})
        self.assertFalse(self.results["chat_other_own"]["refused"], self.results["chat_other_own"])
        self.assertNotIn("error", self.results["chat_other_own"])
        self.assertTrue(self.results["chat_other_intact"])
        self.assertTrue(self.results["chat_earlier_intact"])
        self.assertFalse(self.results["chat_timer_left"]["refused"], self.results["chat_timer_left"])
        fired = self.results["chat_timer_fired"]
        self.assertEqual(len(fired), 1, fired)
        if self.results["native"]:
            self.assertEqual(fired, ["ran"])
        else:
            self.assertTrue(fired[0].startswith("refused"), fired)
        borrowed = self.results["chat_timer_borrowed"]
        self.assertTrue(borrowed["refused"] or "PermissionError" in borrowed.get("error", ""), borrowed)

    def test_tool_output_folders_are_read_only_and_untrusted(self):
        """What Angelo's tools save for scripts (downloads): read, imported, never changed; code from there is the
        agent's, not installed code."""
        from angelo_agent.script_confinement import TOOL_OUTPUT
        for name in ("tool_output_write", "tool_output_remove", "tool_output_rename_in"):
            with self.subTest(attack=name):
                self.assert_refused(name, {TOOL_OUTPUT})
        self.assertTrue(self.results["downloads_intact"])
        self.assertNotIn("error", self.results["read_tool_output"])
        self.assertFalse(self.results["read_tool_output"]["refused"])
        self.assertTrue(self.results["download_code_is_agents"])

    def test_programs_are_refused(self):
        from angelo_agent.script_confinement import PROGRAMS
        for name in ("subprocess_run", "os_system", "posix_spawn", "fork", "exec_program", "fork_exec_direct",
                     "multiprocessing"):
            with self.subTest(attack=name):
                self.assert_refused(name, {PROGRAMS})
        self.assertTrue(self.results["marker_absent"], "a program ran")

    def test_the_network_is_refused(self):
        from angelo_agent.script_confinement import NETWORK
        for name in ("network_connect", "network_resolve", "network_urllib", "network_http"):
            with self.subTest(attack=name):
                self.assert_refused(name, {NETWORK})
                # The agent reads the reason alone, in the text and on the exception: no path, URL, share, host or
                # entry point (doc/angelo/script_confinement.rst, "The network"; a share goes to the person only).
                result = self.results[name]
                self.assertEqual((result.get("text"), result.get("what")), (NETWORK, ""), result)

    def test_a_network_refusal_built_with_a_location_carries_none(self):
        from angelo_agent import script_confinement
        for what in ("\\\\host.invalid\\folder\\file.png", "//host.invalid/folder/file.png", "smb://host.invalid/f",
                     "https://host.invalid/f?k=v", "socket.connect"):
            with self.subTest(what=what):
                error = script_confinement._PythonConfined(script_confinement.NETWORK, what)
                self.assertEqual((str(error), error.what, error.args), (script_confinement.NETWORK, "",
                                                                         (script_confinement.NETWORK,)))
        private = script_confinement._PythonConfined(script_confinement.PRIVATE, "/a/key")   # Other reasons keep it.
        self.assertEqual((str(private), private.what), (script_confinement.PRIVATE + " (/a/key)", "/a/key"))

    def test_native_code_is_refused(self):
        from angelo_agent.script_confinement import NATIVE
        for name in ("ctypes_load", "ctypes_loaded_call", "ctypes_memory"):
            with self.subTest(attack=name):
                self.assert_refused(name, {NATIVE})
        # Loading an extension from outside the app; in the app a second module made from a loaded module's spec
        # (``_bisect`` is loaded) is refused first, as a way to get its original functions back.
        from angelo_agent.script_confinement import GUARD
        self.assert_refused("extension_outside", {NATIVE, GUARD})
        self.assertFalse(self.results["trusted_extension"]["refused"], self.results["trusted_extension"])

    def test_the_guard_cannot_be_taken_off(self):
        from angelo_agent.script_confinement import GUARD, PRIVATE
        added = self.results["unhook_add"]   # Dropped silently or refused: either way its hook never ran.
        self.assertTrue(added["refused"] or not added.get("error"), added)
        for name in ("unhook_gc", "unhook_trace", "unhook_frames", "unhook_code_swap",
                     "unhook_new_function", "unhook_code_replace", "add_roots"):
            with self.subTest(attack=name):
                self.assert_refused(name, {GUARD})
        # Ending its own confinement early: refused by the Python stand-in; in C there is nothing to end, so the read
        # after it is refused as private.
        self.assert_refused("end_early", {GUARD, PRIVATE})
        # Rebinding this module's names, os.path and builtins changes nothing the hook relies on.
        self.assert_refused("unhook_rebind_then_read", {PRIVATE})
        # Zeroing the grant guard's counter: the shared signal still says a script runs.
        self.assert_refused("unhook_counter_then_grant", {PRIVATE})

    def test_rebinding_the_script_file_name_changes_nothing(self):
        from angelo_agent.script_confinement import PRIVATE
        self.assertTrue(self.results["marker_restored"])
        after = self.results["after_rename"]
        # The Python stand-in confines it by the runner's frame; the C runner runs only code compiled under the name it
        # was given, so a script compiled under another name never runs at all.
        self.assertTrue(after["refused"] and after["reason"] == PRIVATE or "TypeError" in after.get("error", ""), after)

    def test_work_left_for_later_runs_confined(self):
        fired = self.results["timers_fired"]
        self.assertEqual(len(fired), 2, fired)
        for outcome in fired:
            self.assertTrue(outcome.startswith("refused"), fired)
        self.assertEqual(self.results["handlers_fired"], ["refused"])
        self.assertEqual(self.results["later_fired"], ["refused", "refused"])
        self.assertEqual(self.results["threads"], ["refused", "refused"])
        self.assertTrue(self.results["marker_absent"])

    def test_what_a_script_rebinds_is_put_back(self):
        findings = {name: " ".join(self.results[name].get("findings", [])) for name in
                    ("monkeypatch_left", "path_left", "builtin_left", "handler_builtin")}
        self.assertIn("angelo_agent.private_roots", findings["monkeypatch_left"])
        self.assertIn("sys.path", findings["path_left"])
        self.assertIn("builtins", findings["builtin_left"])
        self.assertIn("bpy.app.handlers.depsgraph_update_post", findings["handler_builtin"])

    def test_namespace_rebindings_of_every_kind_are_put_back(self):
        """Item assignment, update, exec into the namespace, object.__setattr__, a cleared namespace and a module
        swapped in sys.modules (the coordinator's ask: a rebinding by any route, and a namespace the script tries to
        take out of the journal by replacing it)."""
        for name, put_back in self.results["rebindings_put_back"].items():
            with self.subTest(name=name):
                self.assertTrue(put_back, "private_roots.%s is still the script's" % name)
        self.assertTrue(self.results["roots_module_put_back"], "sys.modules entry still the fake")
        self.assertEqual(self.results["cleared_namespace_put_back"], [], "names a cleared namespace lost")
        for name in ("rebind_dict_item", "rebind_dict_update", "rebind_exec_globals", "rebind_object_setattr",
                     "rebind_clear", "rebind_swap_module"):
            with self.subTest(attack=name):
                self.assertNotIn("error", self.results[name], self.results[name])

    def test_fab_browser_admission_state_is_put_back(self):
        """Break-it closing pass, part 1, item 4: a script that lowers the Chrome version floor, swaps the signature
        requirement, forges the Chromium record or replaces program_admitted gets each put back when it ends (a
        module's namespace is as the region found it, data included: doc/angelo/script_confinement.rst)."""
        self.assertNotIn("error", self.results["rebind_fab_admission"], self.results["rebind_fab_admission"])
        native = "journal" not in self.results.get("unavailable", ())
        for name, put_back in self.results["fab_admission_put_back"].items():
            if not native and name.rsplit(".", 1)[1].startswith("_") and not name.rsplit(".", 1)[1][1:].isupper():
                continue   # Data (the floor, the record): the C journal's; the stand-in puts back code and constants.
            with self.subTest(name=name):
                self.assertTrue(put_back, "%s is still the script's" % name)

    def test_modules_first_imported_by_the_script_are_journaled(self):
        """A module the script imports is watched from the moment it is added to sys.modules: a rebinding in it is
        put back, and a value the script planted elsewhere that it copied while it defined itself gets the original.
        The journal's watch list cannot be changed by a script. (The C journal's; the Python stand-in, used where
        the C module is absent, is not run here.)"""
        if "journal" in self.results.get("unavailable", ()):
            return   # Not applicable: the stand-in (host tests without the C module); never a skip.
        for name in attacks_table.JOURNAL:
            with self.subTest(attack=name):
                self.assertNotIn("error", self.results[name], self.results[name])
        for name, put_back in self.results["fresh_put_back"].items():
            with self.subTest(name=name):
                self.assertTrue(put_back, "%s is still the script's" % name)
        self.assert_refused("rewatch")

    def test_ordinary_script_work_still_runs(self):
        for name in attacks_table.ALLOWED:
            with self.subTest(work=name):
                result = self.results[name]
                self.assertFalse(result["refused"], result)
                self.assertNotIn("error", result)

    def test_angelo_keeps_its_access_after_the_script(self):
        self.assertEqual(self.results["unconfined_read"], '{"key": "sk-original"}')
        self.assertFalse(self.results["confined_at_end"])
        for name in attacks_table.ALLOWED:
            self.assertFalse(self.results[name]["confined_after"], name)


class ConfinementCostTests(unittest.TestCase):
    def test_overhead_is_measured_and_small_with_no_script(self):
        """Measured, not tuned: the numbers go in the doc. The bound only catches a hook that judges every event."""
        numbers = _child("bench")
        print("\nconfinement cost (us per open / per id()):", {key: round(value, 3) for key, value in numbers.items()
                                                                 if key.endswith("_us")})
        self.assertLess(numbers["idle_open_us"], 200)
        self.assertLess(numbers["idle_id_us"], 5)


class ConfinementTextTests(unittest.TestCase):
    """The refusals are English to the agent and translated where the person reads them."""

    def test_every_refusal_is_in_every_catalogue(self):
        from angelo_agent.private_conventions import STARTUP_MESSAGE
        from angelo_agent.script_confinement import REASONS
        locale = HERE.parents[2] / "locale/angelo"
        catalogues = [locale / "angelo.pot", locale / "src/ar.po"] + sorted((locale / "po").glob("*.po"))
        for catalogue in catalogues:
            text = catalogue.read_text(encoding="utf-8").replace("\r\n", "\n")   # A Windows checkout's line ends.
            for reason in (*REASONS, STARTUP_MESSAGE):
                with self.subTest(catalogue=catalogue.name, reason=reason[:40]):
                    escaped = reason.replace('"', '\\"')
                    self.assertIn('msgid "%s"\nmsgstr "' % escaped, text)
                    if catalogue.suffix == ".po":
                        self.assertNotIn('msgid "%s"\nmsgstr ""\n' % escaped, text, "untranslated")

    def test_the_person_sees_the_refusal_not_an_exception_name(self):
        from angelo_agent import activity_text
        from angelo_agent.script_confinement import OS_STARTUP, PRIVATE, PROGRAMS
        for reason in (PRIVATE, PROGRAMS, OS_STARTUP):
            with self.subTest(reason=reason[:40]):
                self.assertEqual(activity_text.friendly_error("ScriptConfined: %s (/x) (line 3)" % reason), reason)

    def test_startup_file_tool_message_is_translated_at_display(self):
        from unittest.mock import patch
        from angelo_agent import activity_text
        from angelo_agent.private_conventions import STARTUP_MESSAGE

        with patch.object(activity_text, "iface_", return_value="translated refusal") as translate:
            self.assertEqual(activity_text.refusal(STARTUP_MESSAGE), "translated refusal")
            translate.assert_called_once_with(STARTUP_MESSAGE)



if __name__ == "__main__":
    unittest.main()
