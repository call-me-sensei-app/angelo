# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extension repository synchronization hides its Windows console without losing CTRL_BREAK cancellation."""

import suite_isolation  # noqa: F401  No account, network, or extension repository is used.

import __future__
import ast
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[3] / "scripts/addons_core/bl_pkg/bl_extension_utils.py"


class _FakeStartupInfo:
    def __init__(self):
        self.dwFlags = 0
        self.wShowWindow = 0


def _run_command_output(platform):
    node = next(node for node in ast.parse(SOURCE.read_text(encoding="utf-8")).body
                if isinstance(node, ast.FunctionDef) and node.name == "command_output_from_json_0")
    process = Mock()
    process.stdout.read.return_value = b""
    process.poll.return_value = 0
    process.__enter__ = Mock(return_value=process)
    process.__exit__ = Mock(return_value=False)
    spawn = Mock(return_value=process)
    fake_subprocess = SimpleNamespace(
        Popen=spawn, PIPE=subprocess.PIPE, STARTUPINFO=_FakeStartupInfo,
        STARTF_USESHOWWINDOW=0x00000001, SW_HIDE=0, CREATE_NEW_PROCESS_GROUP=0x00000200,
    )
    namespace = {
        "subprocess": fake_subprocess, "sys": SimpleNamespace(platform=platform),
        "blender_ext_cmd": lambda args: ["python", *args, "blender_ext.py"],
        "file_handle_make_non_blocking": lambda stdout: None,
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), "exec",
                 flags=__future__.annotations.compiler_flag), namespace)
    output = list(namespace["command_output_from_json_0"](["sync"], False, python_args=["-I"]))
    return output, spawn.call_args.kwargs, fake_subprocess


class BackgroundConsoleTests(unittest.TestCase):
    def test_windows_extension_sync_keeps_a_hidden_process_group(self):
        output, options, fake = _run_command_output("win32")
        self.assertEqual(output, [])
        self.assertEqual(options["creationflags"], fake.CREATE_NEW_PROCESS_GROUP)
        startup = options.get("startupinfo")
        self.assertIsNotNone(startup)
        self.assertTrue(startup.dwFlags & fake.STARTF_USESHOWWINDOW)
        self.assertEqual(startup.wShowWindow, fake.SW_HIDE)

    def test_non_windows_extension_sync_leaves_startupinfo_unset(self):
        output, options, _fake = _run_command_output("darwin")
        self.assertEqual(output, [])
        self.assertEqual(options["creationflags"], 0)
        self.assertIsNone(options.get("startupinfo"))


if __name__ == "__main__":
    unittest.main()
