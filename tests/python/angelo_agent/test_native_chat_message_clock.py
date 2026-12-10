# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check chat timestamps at the host clock, persisted rows and rendered reply."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import suite_isolation  # noqa: F401
from host_test_policy import environment_skip

ADDONS = Path(__file__).resolve().parents[3] / 'scripts' / 'addons_core'
sys.path.insert(0, str(ADDONS))
from angelo_agent import chat_pending, chat_replies, session_journal, ui_formats  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402


class ClockTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', environment_skip('Windows TZ override'))
    def test_labels_and_groups_follow_windows_not_process_tz(self):
        script = '''
import datetime as d, sys
sys.path.insert(0, sys.argv[1])
from angelo_agent import conversations_layout, ui_formats
utc=d.timezone.utc
epoch=d.datetime(2026,12,9,3,55,tzinfo=utc).timestamp()
now=d.datetime(2026,12,9,18,tzinfo=utc).timestamp()
print(ui_formats.format_when(epoch,epoch))
print(ui_formats.format_when(epoch,now))
print(conversations_layout.group(epoch,now))
'''
        def clock(tz=None):
            env = {**os.environ, 'PYTHONUTF8': '1'}
            env.pop('TZ', None)
            if tz is not None:
                env['TZ'] = tz
            result = subprocess.run([sys.executable, '-c', script, str(ADDONS)], env=env,
                                    capture_output=True, text=True, check=True)
            return result.stdout.splitlines()
        self.assertEqual(clock('UTC0'), clock(), 'UI time and date groups must not depend on the process TZ')

    def test_old_rows_have_no_invented_time(self):
        for row in ({'text': 'Old'}, {'sent_at': None}, {'sent_at': True}, {'sent_at': 'today'}, {'sent_at': 0},
                    {'sent_at': float('inf')}):
            self.assertEqual(ui_formats.message_time(row), '')


class TranscriptTests(unittest.TestCase):
    def test_send_reply_and_steer_timestamps_survive_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = Controller(directory)
            try:
                with patch('angelo_agent.controller.time.time', return_value=1765000000.1):
                    controller.emit('message', {'role': 'user', 'text': 'External request', 'request_kind': 'external_task'})
                with patch('angelo_agent.controller.time.time', return_value=1765000040.2):
                    controller.emit('message_complete', {'item': 'answer', 'text': 'Completed'})
                controller.pump_events()
                with patch('angelo_agent.chat_pending.time.time', return_value=1765000050.3):
                    chat_pending.show_steer(controller, {'id': 7, 'text': 'One more check'})
                controller.save()
                rows = session_journal.read(controller.store.path)[0]['messages']
                self.assertEqual([r.get('sent_at') for r in rows if r['role'] in {'user', 'assistant'}],
                                 [1765000000.1, 1765000040.2, 1765000050.3])
            finally:
                controller.close()

    def test_reply_draws_timestamp_without_stealing_copy_hit(self):
        drawn = []
        view = SimpleNamespace(text=lambda *args: drawn.append(args), elide=lambda text, width, size: text)
        state = {'hits': [], 'hover_message': 'row'}
        message = {'_reply_ops': (), '_message_time': 'Today 11:55', 'text': 'response'}
        with patch.object(chat_replies, '_view', return_value=view):
            chat_replies.draw(state, message, 'row', 150, 50, 360, 14, 22, (0, 250))
        self.assertTrue(any(row[0] == 'Today 11:55' for row in drawn))
        self.assertTrue(any(hit[1:] == ('copy', 'response') for hit in state['hits']))


if __name__ == '__main__':
    unittest.main()
