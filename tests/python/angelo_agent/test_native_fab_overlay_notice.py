# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab panel's problems as Angelo's notice, each with its one action (UI/UX audit FB-2..FB-4).

Modeled views only; the notice's drawing is stubbed (its own suite draws it), so this checks which notice, which
action, that its hits join the overlay's (the consent regions), and that waiting for the person shows no spinner.
"""
import suite_isolation  # noqa: F401

import json
import unittest
from unittest.mock import patch

import team_library_fixtures  # noqa: F401
from angelo_agent import fab_browser_presence, fab_overlay_notice as notice, fab_ui

GENERATION = '0123456789abcdef0123456789abcdef'


def view(**fields):
    return dict(dict(generation=GENERATION, request_id=3, status='disconnected', reason_code=None,
                     can_connect=True), **fields)


class NoticeTests(unittest.TestCase):
    def setUp(self):
        # A kept sign-in unless a case says otherwise: an earlier Host's close sets the hint from its own store.
        for patcher in (patch.object(fab_browser_presence, 'missing', return_value=False),
                        patch.object(fab_ui, '_NO_KEPT_SIGN_IN', [])):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_which_notice_and_its_one_action(self):
        expected = fab_ui.epoch(view())
        self.assertIsNotNone(expected)
        cases = [
            (view(), None, []),
            (view(status='sign_in_required'), 'SIGN_IN_REQUIRED',
             [('fab_connect', fab_ui.connection_request('fab_connect', expected), 'Check Sign-in', 'primary')]),
            (view(status='error', reason_code='ACCOUNT_UNVERIFIED', expired_sign_in=True), 'ACCOUNT_UNVERIFIED',
             [('fab_signin', expected, 'Sign in to Fab', 'primary')]),
            (view(status='connected', reason_code='ACCOUNT_UNVERIFIED'), 'ACCOUNT_UNVERIFIED', []),
            (view(status='error', reason_code='TIMEOUT'), 'TIMEOUT',
             [('fab_connect', fab_ui.connection_request('fab_connect', expected), 'Try Again', 'primary')]),
            (view(status='error', reason_code='TIMEOUT', can_connect=False), 'TIMEOUT', []),
            # The sign-in window closed before Check Sign-in: said as such, and one click signs in again.
            (view(status='error', reason_code='SIGN_IN_WINDOW_CLOSED'), 'SIGN_IN_WINDOW_CLOSED',
             [('fab_connect', fab_ui.connection_request('fab_connect', expected), 'Sign in to Fab', 'primary')]),
            (view(status='cleanup_required', reason_code='CLEANUP_REQUIRED', can_connect=False), 'CLEANUP_REQUIRED', []),
        ]
        for current, code, actions in cases:
            with self.subTest(view=current):
                self.assertEqual(notice.code(current, {}), code)
                self.assertEqual(notice.actions(current, code), actions)

    def test_no_browser_is_said_before_any_search(self):
        with patch.object(fab_browser_presence, 'missing', return_value=True):
            self.assertEqual(notice.code(view(), {}), 'BROWSER_REQUIRED')
            self.assertEqual(notice.actions(view(), 'BROWSER_REQUIRED'),
                             [('fab_get_browser', 'chrome', 'Get Google Chrome', 'primary'),
                              ('fab_copy_browser_link', 'chrome', 'Copy', 'secondary')])

    def test_a_failed_open_is_retried_by_search_and_by_its_notice(self):
        """Review SHOULD: after an open timeout the host offered can_connect, the copy said to search again, but the
        Library's Search gate refused and the notice had no action."""
        failed = view(status='error', reason_code='TIMEOUT')
        self.assertTrue(fab_ui.can_start(failed))
        from angelo_agent import library_host
        with patch.object(fab_ui, 'snapshot', return_value=failed), \
                patch.object(library_host, 'fab_connect', return_value=7) as connect:
            self.assertTrue(fab_ui.search(None, 'rock', fab_ui.epoch(failed)))
        connect.assert_called_once()
        self.assertEqual(fab_ui._PENDING, ['rock'])
        fab_ui._PENDING.clear()
        for held in (view(status='error', reason_code='TIMEOUT', can_connect=False),
                     view(status='cleanup_required', can_connect=False),
                     view(status='error', reason_code='ACCOUNT_UNVERIFIED', can_search=True)):
            with self.subTest(view=held):
                self.assertFalse(fab_ui._retry_view(held))

    def test_enter_that_cannot_open_a_sign_in_says_a_click_is_needed(self):
        """Review SHOULD: Enter on a disconnected search reached fab_connect outside a click's grant, and the refusal
        went unreported. A sign-in still opens only from a click; the notice says so, with the button that does."""
        idle = view()
        from angelo_agent import library_host
        self.addCleanup(fab_ui._CLICK.clear)
        with patch.object(fab_ui, 'snapshot', return_value=idle), \
                patch.object(library_host, 'fab_connect', return_value=-1):
            self.assertFalse(fab_ui.search(None, 'rock', fab_ui.epoch(idle)))
        self.assertEqual(notice.code(idle, {}), 'CONNECT_CLICK_REQUIRED')
        self.assertEqual(notice.actions(idle, 'CONNECT_CLICK_REQUIRED'),
                         [('fab_connect', fab_ui.connection_request('fab_connect', fab_ui.epoch(idle)),
                           'Connect Fab', 'primary')])
        self.assertIsNone(notice.code(view(request_id=4), {}), 'a later view no longer says it')
        with patch.object(fab_ui, 'snapshot', return_value=idle), \
                patch.object(library_host, 'fab_connect', return_value=8):
            self.assertTrue(fab_ui.search(None, 'rock', fab_ui.epoch(idle)))
        fab_ui._PENDING.clear()
        self.assertIsNone(notice.code(idle, {}), 'a click that connected clears it')

    def test_a_failed_open_for_a_missing_browser_clears_once_one_is_installed(self):
        """Review SHOULD: installing Chrome left BROWSER_REQUIRED latched; presence was read only while disconnected."""
        failed = view(status='error', reason_code='BROWSER_REQUIRED')
        with patch.object(fab_browser_presence, 'missing', return_value=True):
            self.assertEqual(notice.code(failed, {}), 'BROWSER_REQUIRED')
        with patch.object(fab_browser_presence, 'missing', return_value=None):
            self.assertEqual(notice.code(failed, {}), 'BROWSER_REQUIRED', 'unknown is never "found"')
        self.assertIsNone(notice.code(failed, {}))
        self.assertTrue(fab_ui.can_start(failed))

    def test_acquisition_in_details_has_no_second_message(self):
        self.assertIsNone(notice.code(view(reason_code='ACQUISITION_REQUIRED'), {'fab_detail': True}))

    def test_every_notice_has_a_specific_title_or_the_generic_one(self):
        for reason, (kind, title) in notice.NOTICES.items():
            with self.subTest(reason=reason):
                self.assertIn(kind, ('info', 'warn', 'error'))
                self.assertNotEqual(title, notice.GENERIC)

    def test_the_actions_hits_join_the_overlay_and_the_results_space_shrinks(self):
        class Paint:
            s, canvas = 1.0, object()
        state = {'hits': []}
        rects = {'grid': (10.0, 20.0, 400.0, 300.0)}
        hit = ((20.0, 250.0, 120.0, 28.0), 'fab_connect', 'request')
        with patch.object(notice.ui_kit_status, 'notice', return_value=(90.0, [hit])) as drawn:
            adjusted = notice.draw(Paint(), state, rects, view(status='sign_in_required'))
        self.assertEqual(state['hits'], [hit])
        self.assertEqual(adjusted['grid'], (10.0, 20.0, 400.0, 300.0 - 102.0))
        self.assertEqual(drawn.call_args.kwargs['kind'], 'info')
        self.assertEqual(drawn.call_args.args[2:4], (320.0, 400.0))   # Drawn from the top of the results space.

    def test_waiting_for_the_person_is_not_a_spinner(self):
        self.assertIsNone(fab_ui.working(view(status='sign_in_required')))
        self.assertEqual(fab_ui.working(view(status='connecting')), 'Connecting to Fab…')
        json.dumps(notice.NOTICES)   # Plain data: closed codes and message ids only.


if __name__ == '__main__':
    unittest.main()
