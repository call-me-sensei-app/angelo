# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extension repository synchronization hides its Windows console without losing CTRL_BREAK cancellation."""
import suite_isolation  # noqa: F401  No account, network, or extension repository is used.

import ast
import __future__
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from host_test_policy import environment_skip

SOURCE = Path(__file__).resolve().parents[3] / 'scripts/addons_core/bl_pkg/bl_extension_utils.py'


class BackgroundConsoleTests(unittest.TestCase):
    def test_windows_extension_sync_keeps_a_hidden_process_group(self):
        if sys.platform != 'win32':
            self.skipTest(environment_skip('Windows-only console startup settings'))
        node = next(node for node in ast.parse(SOURCE.read_text(encoding='utf-8')).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'command_output_from_json_0')
        process = Mock()
        process.stdout.read.return_value = b''
        process.poll.return_value = 0
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)
        spawn = Mock(return_value=process)
        fake_subprocess = SimpleNamespace(
            Popen=spawn, PIPE=subprocess.PIPE, STARTUPINFO=subprocess.STARTUPINFO,
            STARTF_USESHOWWINDOW=subprocess.STARTF_USESHOWWINDOW, SW_HIDE=subprocess.SW_HIDE,
            CREATE_NEW_PROCESS_GROUP=subprocess.CREATE_NEW_PROCESS_GROUP)
        namespace = {'subprocess': fake_subprocess, 'sys': sys,
                     'blender_ext_cmd': lambda args: ['python', *args, 'blender_ext.py'],
                     'file_handle_make_non_blocking': lambda stdout: None}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), 'exec',
                     flags=__future__.annotations.compiler_flag), namespace)
        self.assertEqual(list(namespace['command_output_from_json_0'](['sync'], False, python_args=['-I'])), [])
        options = spawn.call_args.kwargs
        self.assertEqual(options['creationflags'], subprocess.CREATE_NEW_PROCESS_GROUP)
        startup = options.get('startupinfo')
        self.assertIsNotNone(startup)
        self.assertTrue(startup.dwFlags & subprocess.STARTF_USESHOWWINDOW)
        self.assertEqual(startup.wShowWindow, subprocess.SW_HIDE)


if __name__ == '__main__':
    unittest.main()
