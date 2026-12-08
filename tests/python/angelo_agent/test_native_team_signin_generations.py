# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sign-in ids against older builds' generations, pending sign-ins, in-doubt store calls and stale refusals.

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". Design v2 review MUSTs 1-3 and SHOULDs 1-7
(review-team-signin-id-design-v2-claude.md) and Codex r1 of 589aab4903f (MUSTs 1, 2, 4, 5, 6): an older build's Sign
Out or sign-in moves the generation without a tombstone; a newer sign-in whose save failed must not stop the older one
renewing; a refusal of one sign-in's request never ends another installed since; a store call in doubt in another
process reserves the slots; a superseded sign-in's own grant key goes; a fixed grant key is attributed by evidence
only. Held-out cases: a live sign-in renews through all of them. Two cases also pass on the pre-sign-in-id code
(rel10): an older build's Sign Out read as one, and the older sign-in renewing through a newer one's failed save;
they guard the v2 heal and state paths against those regressions (the kept-token variant in
test_native_team_token_late is the red one for the latter).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import team_grants, team_lock, team_signins  # noqa: E402
from angelo_agent.team_access_share import fingerprint  # noqa: E402
from angelo_agent.team_errors import SignInRequired, TeamError  # noqa: E402
from angelo_agent.team_lock import Holder  # noqa: E402
from angelo_agent.team_store_fence import INDOUBT_LOCK  # noqa: E402
from test_native_team_account import wait_for  # noqa: E402
from test_native_team_credential_ownership import Shared  # noqa: E402
from test_native_team_signin_ids import SignInIdCase, entry_of  # noqa: E402


def older_build_record(window):
    return importlib.import_module("team_refresh_marks_v210").RefreshRecord(window._record.path.parent,
                                                                           window.console_url)


class OlderBuildSignOutTests(SignInIdCase):
    """Design v2 review MUST 3 / v2.1 review MUSTs 3-4: an older build's Sign Out writes no tombstone. This build reads
    its generation change as that build does (no inference from slot contents, no tombstone, no revoke): its windows
    sign out, and none writes the sign-in back, unsaved holders included."""

    def older_build_signs_out(self, window, shared):
        with team_lock.held(self.folder.name):   # As v2.1.0's Sign Out: a new generation, the three items deleted.
            older_build_record(window).bump()
            shared.store.token = shared.access.token = shared.grants.token = None

    def test_a_window_of_this_build_ends_too_and_never_writes_the_sign_in_back(self):
        shared = Shared()
        window = self.signed_in(shared)
        sid = window._sid
        self.older_build_signs_out(window, shared)
        with self.assertRaises(SignInRequired):
            window.access_token(stale=window._access)
        self.drained(window)
        self.assertEqual(window.view().status, "signed_out")
        self.assertIsNone(shared.store.token, "the signed-out sign-in was written back")
        self.assertIsNone(entry_of(window)["signins"][sid]["ended"], "inferred a tombstone from slot contents")
        self.assertEqual(self.console.revoked, {}, "revoked on an inference")

    def test_an_unsaved_holder_never_writes_its_token_back_after_it(self):
        shared = Shared()
        window = self.signed_in(shared)
        window._stored.vault.failing, window._stored.vault.kind = True, "approval"
        window.access_token(stale=window._access)   # Rotated; the save fails: unsaved, held.
        self.assertTrue(window._unsaved)
        window._stored.vault.failing = False
        self.older_build_signs_out(window, shared)
        window._task_save(window._epoch)   # The minute's retry.
        self.assertIsNone(shared.store.token, "an unsaved token was restored after the older build's Sign Out")
        self.assertFalse(window._unsaved)
        self.assertEqual(self.console.revoked, {}, "revoked on an inference")

    def test_while_a_store_call_is_in_doubt_elsewhere_it_waits_instead(self):
        shared = Shared()
        window = self.signed_in(shared)
        other = Holder(self.folder.name, INDOUBT_LOCK % 999999)   # Another process's hung store call.
        self.assertTrue(other.take())
        self.addCleanup(other.release)
        self.older_build_signs_out(window, shared)
        with self.assertRaises(TeamError) as caught:
            window.access_token(stale=window._access)
        self.assertNotIsInstance(caught.exception, SignInRequired, "read an empty slot as a sign-out while in doubt")
        self.assertIsNone(shared.store.token, "nothing is stored while another process's store call is in doubt")


class OlderBuildSignInTests(SignInIdCase):
    def test_an_older_builds_sign_in_is_a_legacy_sign_in_and_ends_nothing(self):
        shared = Shared()
        window = self.signed_in(shared)
        sid = window._sid
        with team_lock.held(self.folder.name):
            older_build_record(window).bump()   # v2.1.0 signs in: a new generation and its own token.
        with window._process_lock():
            legacy = window._reconcile("token-of-an-older-builds-sign-in")
            entry = window._record.entry()
        self.assertTrue(legacy and legacy != sid)
        self.assertTrue(entry["signins"][legacy]["legacy"])
        self.assertIsNone(entry["signins"][sid]["ended"], "inferred an ending from slot contents")
        self.assertEqual(team_signins.state(entry, sid), team_signins.REPLACED, "its windows move to the stored one")

    def test_a_rotation_landing_after_this_builds_sign_out_is_spent_and_swept(self):
        shared = Shared()
        window = self.signed_in(shared)
        window.sign_out()
        self.drained(window)
        shared.store.token = "an-older-builds-late-rotation"   # Under the generation the Sign Out wrote.
        later = self.restored(shared)
        with self.assertRaises((SignInRequired, TeamError)):
            later.access_token()
        self.assertIsNone(shared.store.token)
        self.assertIn(fingerprint("an-older-builds-late-rotation"), entry_of(later)["spent"])


class PendingSignInTests(SignInIdCase):
    """Design v2 review MUST 2 / confirmed-use r1 MUST 2: a newer sign-in whose save failed costs the older nothing."""

    def test_the_older_sign_in_keeps_renewing_through_the_newer_ones_failed_save_and_quit(self):
        shared = Shared()
        older = self.signed_in(shared)
        newer = self.window(shared)
        newer._stored.vault.failing, newer._stored.vault.kind = True, "approval"
        self.sign_in(newer)
        self.assertTrue(newer._unsaved)
        older.access_token(stale=older._access)
        self.assertEqual(older.view().status, "signed_in")
        newer.close()   # Quits unsaved.
        older.access_token(stale=older._access)
        self.assertEqual(older.view().status, "signed_in")
        self.assertEqual(shared.store.token, older._refresh_token)


class ComputerWideSignOutTests(SignInIdCase):
    """Design v2.1 review MUST 1: Sign Out ends every sign-in id here, current and pending, from either window."""

    def two_sign_ins(self, shared):
        older = self.signed_in(shared)
        newer = self.window(shared)
        newer._stored.vault.failing, newer._stored.vault.kind = True, "approval"
        self.sign_in(newer)
        self.assertTrue(newer._unsaved)
        return older, newer

    def test_sign_out_in_the_new_sign_ins_window_ends_the_older_one_too(self):
        shared = Shared()
        older, newer = self.two_sign_ins(shared)
        newer.sign_out()   # Its own store fails: the older window's next renewal sweeps instead.
        self.drained(newer)
        with self.assertRaises(SignInRequired):
            older.access_token(stale=older._access)
        self.drained(older)
        self.assertEqual(older.view().status, "signed_out")
        self.assertIsNone(shared.store.token, "the computer stayed signed in after Sign Out")

    def test_sign_out_in_the_older_window_ends_the_pending_one_too(self):
        shared = Shared()
        older, newer = self.two_sign_ins(shared)
        older.sign_out()
        self.drained(older)
        newer._stored.vault.failing = False
        newer._task_save(newer._epoch)   # The minute's retry must not sign the computer in again.
        self.assertIsNone(shared.store.token)
        self.assertFalse(newer._unsaved)


class LandedPendingTests(SignInIdCase):
    """Design v2.1 review MUST 2: a pending sign-in's item that landed without a confirmation is its confirmation."""

    def test_the_older_sign_in_never_writes_over_a_landed_unconfirmed_new_one(self):
        shared = Shared()
        older = self.signed_in(shared)
        older._stored.vault.failing, older._stored.vault.kind = True, "approval"
        older.access_token(stale=older._access)   # The older window holds an unsaved rotation.
        self.assertTrue(older._unsaved)
        older._stored.vault.failing = False
        newer = self.window(shared)
        newer._confirm = lambda sid: None   # Its confirmation write fails (or it is killed before it).
        self.sign_in(newer)
        wait_for(lambda: not newer._pending_gen and not newer._unsaved)
        landed = shared.store.token
        older._task_save(older._epoch)
        self.assertEqual(shared.store.token, landed, "the new sign-in's landed item was overwritten")
        self.assertFalse(older._unsaved)
        older.access_token(stale=older._access)
        self.assertEqual(older._sid, newer._sid, "the older window moved to the new sign-in")


class EndingReasonTests(SignInIdCase):
    """Review of team rel10, MUSTs 1-2: why a sign-in ended is read from its tombstone, for the sign-in of the token a
    window holds (a restore has no id yet): a Sign Out is a sign-out; the console ending it, or a lost answer, is a
    loss (as in 2.1/2.2), never "signed out"."""

    def restoring_window(self, shared, token):
        window = self.window(shared)
        with window._lock:   # Mid-restore: it read the stored token, has no sign-in id, hasn't renewed yet.
            window._refresh_token, window._shared_sign_in = token, True
        window._update(status="restoring")
        return window

    def test_a_sign_in_the_console_ended_elsewhere_reads_as_a_loss_during_restore(self):
        shared = Shared()
        first = self.signed_in(shared)
        waiting = self.restoring_window(shared, shared.store.token)
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            first.access_token(stale=first._access)
        self.drained(first)
        with self.assertRaises(SignInRequired) as caught:
            waiting.access_token()
        self.assertNotEqual(caught.exception.ended, "signed_out", "a loss reported as a deliberate sign-out")
        self.assertNotEqual(waiting.view().ended, "signed_out")

    def test_held_out_a_sign_out_elsewhere_reads_as_a_sign_out_during_restore(self):
        shared = Shared()
        first = self.signed_in(shared)
        waiting = self.restoring_window(shared, shared.store.token)
        first.sign_out()
        self.drained(first)
        with self.assertRaises(SignInRequired):
            waiting.access_token()
        self.assertEqual(waiting.view().ended, "signed_out")


class ReplacedWindowTests(SignInIdCase):
    """Confirming review of the v2.2 code, MUSTs 2-3: a window on a replaced sign-in reads a Sign Out of its successor
    as a sign-out (the replacement chain), and its quit never writes over the successor's landed item."""

    def test_a_sign_out_of_the_successor_reads_as_a_sign_out_in_the_replaced_window(self):
        shared = Shared()
        older = self.signed_in(shared)
        newer = self.signed_in(shared)   # Replaces the older one.
        newer.sign_out()
        self.drained(newer)
        with self.assertRaises(SignInRequired):
            older.access_token(stale=older._access)
        self.assertEqual(older.view().ended, "signed_out", "a Sign Out elsewhere read as a loss")

    def test_quitting_never_writes_over_a_landed_unconfirmed_new_sign_in(self):
        shared = Shared()
        older = self.signed_in(shared)
        older._stored.vault.failing, older._stored.vault.kind = True, "approval"
        older.access_token(stale=older._access)   # An unsaved rotation of the older sign-in.
        self.assertTrue(older._unsaved)
        older._stored.vault.failing = False
        newer = self.window(shared)
        newer._confirm = lambda sid: None   # Its item lands; its confirmation never does.
        self.sign_in(newer)
        wait_for(lambda: not newer._pending_gen and not newer._unsaved)
        landed = shared.store.token
        older.close()   # Quit: its last save attempt.
        self.assertEqual(shared.store.token, landed, "the quit save wrote over the new sign-in")


class RefusalScopeTests(SignInIdCase):
    """Codex r1 MUST 1: a refusal of one sign-in's request never ends a sign-in installed since."""

    def test_a_late_refusal_for_another_sign_in_ends_nothing(self):
        shared = Shared()
        window = self.signed_in(shared)
        epoch, old = window._epoch, window._sid
        with window._lock:
            window._sid = "a-sign-in-adopted-since"
        window._end(epoch, "refused", erase=False, sid=old)
        self.assertEqual(window.view().status, "signed_in")


class GrantKeyOwnershipTests(SignInIdCase):
    """Design v2 review SHOULDs 1-2, Codex r1 MUST 5: grant keys by evidence, a superseded sign-in's own key goes."""

    def key(self, window, label):
        owner = (window.view().org_id, window.view().user_id)
        return team_grants.encode("agk_" + label.ljust(24, "x"), self.clock.time() + 3600, owner)

    def test_a_fixed_key_goes_with_a_sign_out(self):
        shared = Shared()
        window = self.signed_in(shared)
        shared.grants.token = self.key(window, "issued-after-the-sign-in")
        window.sign_out()
        self.drained(window)
        self.assertIsNone(shared.grants.token)

    def test_a_fixed_key_survives_any_ending_but_a_sign_out(self):
        """Codex r2 MUST 8: nothing proves whose a fixed key is (an older build writes it), so only Sign Out, which
        is computer-wide in every build, erases it; a sign-in the console ended leaves it (the gateway refuses it)."""
        shared = Shared()
        window = self.signed_in(shared)
        shared.grants.token = before = self.key(window, "an-older-builds-key")
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            window.access_token(stale=window._access)
        self.drained(window)
        self.assertEqual(shared.grants.token, before)

    def test_a_replaced_sign_ins_own_key_item_is_swept(self):
        shared = Shared()
        older = self.signed_in(shared)
        mine = shared.grants.named(older._sid)
        mine.token = self.key(older, "older-sign-ins-key")
        newer = self.signed_in(shared)   # Confirms the refresh slot: the older one is replaced.
        newer.access_token(stale=newer._access)   # Its next renewal sweeps.
        self.drained(newer)
        self.assertIsNone(mine.token, "a superseded sign-in's key outlived it")
        self.assertEqual(newer.view().status, "signed_in")


if __name__ == "__main__":
    unittest.main()
