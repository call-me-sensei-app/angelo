# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Sign Out's authority from the moment it is written, and credentials handed out only for a live sign-in.

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". Codex r4 of the sign-in id work
(review-team-signin-id-r4-112844799bf.md), MUSTs 1, 3, 5, 6: Sign Out from a window that waits for another one's
unsaved token; a Sign Out written but not folded yet already stops every older sign-in's bearer; a browser sign-in
accepted before a Sign Out never commits after it; a replaced sign-in's cached key goes at once; why a sign-in ended
elsewhere is read from its tombstone; a replaced sign-in's tombstone stays while its successor lives. Held-out: a
sign-in made after the Sign Out is untouched by it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import team_signins  # noqa: E402
from angelo_agent.team_errors import SignInRequired  # noqa: E402
from angelo_agent.team_refresh_marks import RecordError  # noqa: E402
from test_native_team_account import wait_for  # noqa: E402
from test_native_team_credential_ownership import Shared  # noqa: E402
from test_native_team_signin_ids import SignInIdCase  # noqa: E402


class SignOutAuthorityTests(SignInIdCase):
    def test_a_sign_out_written_and_not_folded_stops_every_older_bearer(self):
        shared = Shared()
        window = self.signed_in(shared)
        other = self.window(shared)   # Any window: it writes the operation and dies before folding it.
        other._write_ended("", True, "abandoned-op")
        with self.assertRaises(SignInRequired):
            window.access_token()   # Even its cached, unexpired bearer.
        self.assertEqual(window.view().ended, "signed_out")

    def test_a_waiting_window_signs_the_computer_out(self):
        shared = Shared()
        first = self.signed_in(shared)
        waiting = self.window(shared)
        waiting._update(status="offline")   # Waits for another window's unsaved token: no token, no id.
        waiting.sign_out()
        self.drained(waiting)
        self.assertEqual(shared.items()[:2], (None, None))
        with self.assertRaises(SignInRequired):
            first.access_token(stale=first._access)

    def test_a_browser_sign_in_accepted_before_a_sign_out_never_commits_after_it(self):
        shared = Shared()
        first = self.signed_in(shared)
        newer = self.window(shared)
        held = mock.patch.object(newer, "_new_sign_in", side_effect=RecordError("io"))   # Its first commit can't be
        held.start()                                                                      # recorded yet.
        self.sign_in(newer)
        wait_for(lambda: newer.view().status == "signed_in")
        self.assertTrue(newer._pending_gen, "still uncommitted")
        self.clock.advance(5)
        first.sign_out()
        self.drained(first)
        held.stop()
        newer._task_save(newer._epoch)   # The commit path itself decides (the rule under test).
        self.assertIsNone(shared.store.token, "a sign-in made before the Sign Out was stored after it")
        self.assertEqual(newer.view().ended, "signed_out")

    def test_held_out_a_sign_in_after_the_sign_out_is_untouched(self):
        shared = Shared()
        first = self.signed_in(shared)
        first.sign_out()
        self.drained(first)
        self.clock.advance(5)
        later = self.signed_in(shared)
        later.access_token(stale=later._access)
        self.assertEqual(later.view().status, "signed_in")
        self.assertIsNotNone(shared.store.token)


class EndedElsewhereTests(SignInIdCase):
    def test_the_minute_check_drops_a_replaced_sign_ins_key_at_once(self):
        shared = Shared()
        older = self.signed_in(shared)
        with older._lock:
            owner = (older.view().org_id, older.view().user_id)
            older._grants.install(owner, "agk_" + "k" * 30, self.clock.time() + 3600)
        self.signed_in(shared)   # Replaces it.
        older._task_ended(older._epoch)
        self.assertEqual(older.grant_key(), "", "a replaced sign-in's key was still handed out")

    def test_the_console_ending_it_elsewhere_reads_as_a_loss(self):
        shared = Shared()
        first = self.signed_in(shared)
        second = self.window(shared)
        second.restore()
        wait_for(lambda: second.view().status == "signed_in")
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            first.access_token(stale=first._access)
        self.drained(first)
        second._task_ended(second._epoch)
        self.assertEqual(second.view().status, "signed_out", "the ending elsewhere wasn't seen")
        self.assertEqual(second.view().ended, "console", "a loss reported as a deliberate sign-out")


class SuccessorWaitTests(unittest.TestCase):
    def test_a_replaced_tombstone_stays_while_its_successor_lives(self):
        entry = team_signins.sanitize({"gen": "g1", "spent": {}})
        older = team_signins.create(entry, "g1", 1.0)
        team_signins.confirm(entry, "refresh", older, 1.0)
        newer = team_signins.create(entry, "g1", 2.0)
        team_signins.confirm(entry, "refresh", newer, 2.0)   # Replaces the older one.
        value = entry["signins"][older]
        value["named_gone"] = True
        team_signins.collect(entry, set(), 1000.0)
        self.assertIn(older, entry["signins"], "its windows' wait for the successor would end")
        team_signins.end(entry, newer, 1001.0)
        team_signins.collect(entry, set(), 2000.0)
        self.assertNotIn(older, entry["signins"])


if __name__ == "__main__":
    unittest.main()
