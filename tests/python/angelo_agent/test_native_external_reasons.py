# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every reason the External AI apps card shows is Angelo's own translated words, never an operating system's or
another program's (UI audit 2.2.0, MW-4b: "(Access is denied.)" stayed English in German and Arabic; same class as
PE-12 and FR-1).

Read from the sources, so a new failure site can't slip English in: Connect's ``SetupError`` reasons are translated
templates, the listener's ``{reason}`` fields come from ``display_text.os_reason`` or ``console_detail``, and C's start
refusals are said by their cause. The operating system's own words go to the system console only.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast  # noqa: E402
import contextlib  # noqa: E402
import errno  # noqa: E402
import io  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from angelo_agent import (cli_runtime, cli_windows, display_text, external_setup, external_setup_text,  # noqa: E402
                          owned_paths)
from angelo_agent.protocol import RpcError  # noqa: E402

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
TRANSLATED = {"Text", "os_reason", "console_detail", "own_words", "skipped_text", "refused_start"}


def calls(module, name):
    tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)
            and getattr(node.func, "id", getattr(node.func, "attr", None)) == name]


def made_by(node):
    """The name of the call that made ``node`` (``Text``, ``os_reason``...), the left side of an ``or``, else None."""
    if isinstance(node, ast.BoolOp):
        return made_by(node.values[0]) if all(made_by(value) for value in node.values) else None
    if isinstance(node, ast.IfExp):
        return made_by(node.body) if made_by(node.body) and made_by(node.orelse) else None
    if isinstance(node, ast.Call):
        return getattr(node.func, "id", getattr(node.func, "attr", None))
    if isinstance(node, ast.Subscript):   # error.args[0], checked as a Text where it is passed on.
        return "args"
    return None


class SourceTests(unittest.TestCase):
    def test_every_setup_error_carries_translated_words(self):
        raised = calls("external_setup.py", "SetupError")
        self.assertGreaterEqual(len(raised), 10)
        for node in raised:
            with self.subTest(line=node.lineno):
                self.assertIn(made_by(node.args[0]), TRANSLATED | {"args"}, ast.unparse(node))

    def test_every_listener_reason_is_angelos_own_words(self):
        for module in ("external_cli.py", "external_host.py"):
            for node in calls(module, "Text"):
                for keyword in node.keywords:
                    if keyword.arg in ("reason", "error", "details"):
                        with self.subTest(module=module, line=node.lineno):
                            self.assertIn(made_by(keyword.value), TRANSLATED, ast.unparse(node))

    def test_a_whole_sentence_reason_follows_a_full_stop_never_a_colon(self):
        """NIT-3 (review of b62dfc4c7b7): "Cannot create the local CLI pipe: That didn't work because of..." """
        from angelo_agent import external_cli, external_host
        for module, owner in (("external_cli.py", external_cli), ("external_host.py", external_host)):
            for node in calls(module, "Text"):
                fields = {keyword.arg: made_by(keyword.value) for keyword in node.keywords}
                if not node.args or not isinstance(node.args[0], ast.Name) or "reason" not in fields:
                    continue
                template = getattr(owner, node.args[0].id)
                with self.subTest(module=module, line=node.lineno, template=template):
                    if fields["reason"] == "os_reason":
                        self.assertRegex(template, r"\. \{reason\}")
                    if fields["reason"] == "console_detail":
                        self.assertNotRegex(template, r"\. \{reason\}")   # A clause: the details are in...
        reason = display_text.os_reason(OSError(1234, "x"))
        self.assertTrue(str(reason)[:1].isupper() and str(reason).endswith("."))   # Whole sentence: the premise.


class ReasonTests(unittest.TestCase):
    def test_an_os_error_is_said_by_its_number_and_its_own_words_go_to_the_console(self):
        console = io.StringIO()
        with contextlib.redirect_stderr(console):
            known = display_text.os_reason(PermissionError(errno.EACCES, "Access is denied."))
            unknown = display_text.os_reason(OSError(1234, "Das Gerät ist nicht bereit."))
        self.assertEqual(known.template, display_text.FILE_REASONS[errno.EACCES])
        self.assertEqual(unknown.template, display_text.FAILED)
        self.assertNotIn("Access is denied", known + unknown)
        self.assertIn("Access is denied.", console.getvalue())
        self.assertIn("Das Gerät ist nicht bereit.", console.getvalue())

    def test_cs_refusal_to_start_a_program_is_said_by_its_cause(self):
        path = "C:\\Users\\me\\npm\\claude.cmd"
        for cause, template in ((owned_paths.RUN_AGENT_CHANGE, external_setup_text.AGENT_CHANGED),
                                (owned_paths.RUN_CHANGED, external_setup_text.RUN_CHANGED),
                                (owned_paths.RUN_UNKNOWN, external_setup_text.RUN_UNKNOWN)):
            error = PermissionError("English words")
            error.run_refusal, error.program_path = cause, path
            said = external_setup_text.refused_start(error, "elsewhere")
            self.assertEqual((said.template, said.fields), (template, {"path": path}))
        self.assertIsNone(external_setup_text.refused_start(PermissionError("other"), path))
        refusal = owned_paths.agent_change_refusal(path)
        self.assertEqual(refusal.program_path, path)   # The path rides on the error for a caller's own words.
        # Never as ``filename``: an OSError's str() then reads "[Errno None] None: '<path>'" (2.2.0 VM CI, Linux).
        self.assertIsNone(refusal.filename)
        self.assertTrue(str(refusal).startswith("Angelo starts only installed programs"), str(refusal))

    def test_a_program_that_was_not_found_is_judged_never_a_type_error(self):
        """2.2.0 VM CI (Windows): a PDF reader whose interpreter was not found passed None, and the agent-change check
        reached os.path.realpath(None) (TypeError) before may_run, so the caller's own refusal never ran."""
        for missing in (None, 3):
            with mock.patch.object(owned_paths, "_SCRIPT_MADE", None), mock.patch.object(owned_paths, "_MAY_RUN", None):
                self.assertIs(missing, owned_paths.require_runnable(missing))   # No native guard: as before.
            with mock.patch.object(owned_paths, "_SCRIPT_MADE", lambda path: False), \
                    mock.patch.object(owned_paths, "_MAY_RUN", lambda path: True):
                with self.assertRaises(PermissionError) as refused:   # The guard: a non-path is never started.
                    owned_paths.require_runnable(missing)
            self.assertEqual(missing, refused.exception.program_path)
            self.assertIsNone(refused.exception.filename)

    def test_a_batch_file_angelo_wont_start_says_what_to_choose_instead_on_every_surface(self):
        """Final-head review of b62dfc4c7b7, NIT-3: the refusal was English text, so Connect showed only "an
        unexpected problem" and its advice (choose the CLI's .exe) reached the console alone."""
        path = "C:\\tools\\claude.cmd"
        error = cli_windows.UnsafeBatchArguments(path)
        self.assertEqual((error.args[0].template, error.args[0].fields, error.program_path),
                         (cli_windows.BATCH_UNSAFE, {"path": path}, path))
        with mock.patch.object(cli_windows, "vouch_found"), mock.patch.object(owned_paths, "require_runnable"), \
                mock.patch.object(cli_windows, "launch_command", side_effect=error), \
                self.assertRaises(external_setup.SetupError) as connect:
            external_setup._run(mock.Mock(), [path, "a&b"], platform="win32", environ={})
        self.assertIs(connect.exception.args[0], error.args[0])   # Connect: the card's coral alert, translated.
        with mock.patch.object(cli_runtime.agent_runtime, "check_start"), \
                mock.patch.object(cli_windows, "launch_command", side_effect=error), \
                self.assertRaises(RpcError) as chat:
            cli_runtime.runtime_command([path, "a&b"], {}, windows=True)
        self.assertIs(chat.exception.args[0], error.args[0])   # A chat's error row (display_text.error_notice).
        self.assertEqual(display_text.error_notice(chat.exception)["i18n"], [cli_windows.BATCH_UNSAFE, {"path": path}])


if __name__ == "__main__":
    unittest.main()
